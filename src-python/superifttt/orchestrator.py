"""Orquestador: arranque, bucle principal, servidor JSON-RPC y dispatch.

Métodos JSON-RPC (Rust → motor). Los marcados [W] modifican estado y se
rechazan con APP_READ_ONLY si la licencia está en modo de solo lectura.

    system.ping | system.shutdown | system.info
    engine.set_paused
    rules.list | rules.get | rules.save [W] | rules.delete [W] | rules.set_enabled [W] | rules.run_now
    executions.list | executions.get
    logs.query
    plugins.list
    settings.get | settings.set [W]
    license.status | license.activate | license.machine_code
    secrets.list | secrets.set [W] | secrets.delete [W]
    hotkeys.list | trigger.hotkey

Notificaciones (motor → Rust):
    engine.ready | log.batch | execution.update | license.changed | hotkeys.changed | ui.notify
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import logging.handlers
import os
import queue
import sys
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

import yaml

from superifttt import __version__
from superifttt import db as dbmod
from superifttt.licensing import LicenseError, LicenseManager
from superifttt.parent_watchdog import ParentWatchdog
from superifttt.plugin_registry import PluginRegistry
from superifttt.redaction import MIN_SECRET_LEN, RedactionFilter, Redactor
from superifttt.rpc_transport import (
    APP_CONFLICT,
    APP_LICENSE_LIMIT,
    APP_NOT_FOUND,
    APP_READ_ONLY,
    APP_VALIDATION,
    INVALID_PARAMS,
    METHOD_NOT_FOUND,
    RpcError,
    RpcTransport,
)
from superifttt.rule_engine import CompiledRule, RuleEngine, validate_definition
from superifttt.scheduler import Scheduler, TriggerEvent
from superifttt.secret_resolver import (
    SECRET_REF_RE,
    SecretNotFound,
    SecretRef,
    get_secret_resolver,
    is_secret_ref,
)

log = logging.getLogger("superifttt.orchestrator")

LICENSE_TICK_S = 60
PURGE_EVERY_S = 6 * 3600
UUID_RE = r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"


class FatalStartupError(RuntimeError):
    pass


# ─────────────────────────────── config YAML ───────────────────────────────
# config.yaml = ajustes TÉCNICOS de administrador (no se editan desde la UI).
# settings (SQLite) = preferencias de usuario y estado de licencia.

DEFAULT_CONFIG: dict[str, Any] = {
    "log_level": "INFO",
    "log_file_max_mb": 5,
    "log_file_backups": 5,
    "tesseract_path": None,  # None → {resources}\tesseract\tesseract.exe
    "max_concurrency_hard_cap": 32,
    "python_path": None,  # None → lanzador py.exe (solo scripts .py del plugin run_script)
}


def load_config(path: Path) -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if path.exists():
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as e:
            raise FatalStartupError(f"config.yaml inválido: {e}") from e
        unknown = set(data) - set(DEFAULT_CONFIG)
        if unknown:
            raise FatalStartupError(f"claves desconocidas en config.yaml: {sorted(unknown)}")
        cfg.update(data)
    else:
        path.write_text(yaml.safe_dump(DEFAULT_CONFIG, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return cfg


@dataclass(frozen=True)
class AppPaths:
    data_dir: Path
    resources_dir: Path

    @property
    def db_file(self) -> Path:
        return self.data_dir / "superifttt.db"

    @property
    def config_file(self) -> Path:
        return self.data_dir / "config.yaml"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"


class HostServices:
    """Implementación de PluginServices."""

    def __init__(self, paths: AppPaths, config: dict[str, Any], notify: Callable[[str, str], None]) -> None:
        self.data_dir = paths.data_dir
        self.resources_dir = paths.resources_dir
        self._config = config
        self._notify = notify

    def notify(self, title: str, body: str) -> None:
        self._notify(title, body)

    def tesseract_exe(self) -> Path:
        if self._config.get("tesseract_path"):
            return Path(self._config["tesseract_path"])
        name = "tesseract.exe" if sys.platform == "win32" else "tesseract"
        return self.resources_dir / "tesseract" / name

    def python_exe(self) -> Path | None:
        return Path(self._config["python_path"]) if self._config.get("python_path") else None


# ─────────────────────────────── logging ───────────────────────────────


class LogPump(logging.Handler):
    """Agrupa registros cada 250 ms → tabla logs (conexión propia) + notificación log.batch."""

    FLUSH_S = 0.25
    MAX_BATCH = 500

    def __init__(self, db_path: Path, notify: Callable[[str, dict[str, Any]], None],
                 redactor: Redactor) -> None:
        super().__init__(level=logging.INFO)
        self._q: queue.Queue[logging.LogRecord] = queue.Queue(maxsize=20_000)
        self._db_path = db_path
        self._notify = notify
        self._redactor = redactor
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="log-pump", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._q.put_nowait(record)
        except queue.Full:
            pass  # nunca bloquear al motor por los logs

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        super().close()

    def _run(self) -> None:
        conn = dbmod.connect(self._db_path)
        while not self._stop.is_set() or not self._q.empty():
            time.sleep(self.FLUSH_S)
            batch: list[logging.LogRecord] = []
            while len(batch) < self.MAX_BATCH:
                try:
                    batch.append(self._q.get_nowait())
                except queue.Empty:
                    break
            if not batch:
                continue
            events = [self._to_event(r) for r in batch]
            try:
                dbmod.insert_logs(conn, [
                    (e["ts"], e["level"], e["source"], e["rule_id"], e["execution_id"], e["message"],
                     None if e["data"] is None else dbmod._dumps(e["data"]))
                    for e in events
                ])
            except Exception:  # noqa: BLE001
                sys.stderr.write("log-pump: fallo al escribir logs en SQLite\n")
            self._notify("log.batch", {"events": events})
        conn.close()

    def _to_event(self, r: logging.LogRecord) -> dict[str, Any]:
        name = r.name.removeprefix("superifttt.")
        source = "plugin:" + name.removeprefix("plugin.") if name.startswith("plugin.") else name
        return {
            "ts": int(r.created * 1000),
            "level": r.levelno,
            "source": source,
            "rule_id": getattr(r, "rule_id", None),
            "execution_id": getattr(r, "execution_id", None),
            "message": r.getMessage(),  # ya redactado por RedactionFilter
            "data": self._redactor.redact_obj(getattr(r, "data", None)),
        }


def configure_logging(paths: AppPaths, config: dict[str, Any], level: str, redactor: Redactor) -> None:
    paths.logs_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("superifttt")
    root.setLevel(level)
    root.propagate = False
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    file_h = logging.handlers.RotatingFileHandler(
        paths.logs_dir / "engine.log", maxBytes=int(config["log_file_max_mb"]) * 1024 * 1024,
        backupCount=int(config["log_file_backups"]), encoding="utf-8")
    file_h.setFormatter(fmt)
    # stderr (lo recoge Rust): solo avisos y errores
    err_h = logging.StreamHandler(sys.stderr)
    err_h.setLevel(logging.WARNING)
    err_h.setFormatter(fmt)
    for h in (file_h, err_h):
        h.addFilter(RedactionFilter(redactor))
        root.addHandler(h)


# ─────────────────────────────── orquestador ───────────────────────────────

Handler = Callable[[dict[str, Any]], Awaitable[Any]]


class Orchestrator:
    # settings.set NO está aquí: con la licencia caducada el usuario debe poder cambiar
    # tema, idioma y autoarranque (lo que se bloquea es crear/editar automatizaciones).
    WRITE_METHODS = frozenset({"rules.save", "rules.delete", "rules.set_enabled",
                               "secrets.set", "secrets.delete"})

    def __init__(self, args: argparse.Namespace, rpc_out: BinaryIO) -> None:
        self.args = args
        self.rpc_out = rpc_out
        self.paths = AppPaths(Path(args.data_dir), Path(args.resources_dir))
        self.paths.data_dir.mkdir(parents=True, exist_ok=True)
        self.config = load_config(self.paths.config_file)
        self.redactor = Redactor()
        configure_logging(self.paths, self.config, args.log_level or self.config["log_level"], self.redactor)
        self._shutdown = asyncio.Event()
        self._exit_code = 0
        self.transport: RpcTransport | None = None
        self.methods: dict[str, Handler] = {
            "system.ping": self.m_ping,
            "system.shutdown": self.m_shutdown,
            "system.info": self.m_info,
            "engine.set_paused": self.m_set_paused,
            "rules.list": self.m_rules_list,
            "rules.get": self.m_rules_get,
            "rules.save": self.m_rules_save,
            "rules.review_risk": self.m_rules_review_risk,
            "rules.delete": self.m_rules_delete,
            "rules.set_enabled": self.m_rules_set_enabled,
            "rules.run_now": self.m_rules_run_now,
            "executions.list": self.m_executions_list,
            "executions.get": self.m_executions_get,
            "logs.query": self.m_logs_query,
            "plugins.list": self.m_plugins_list,
            "settings.get": self.m_settings_get,
            "settings.set": self.m_settings_set,
            "license.status": self.m_license_status,
            "license.activate": self.m_license_activate,
            "license.machine_code": self.m_license_machine_code,
            "secrets.list": self.m_secrets_list,
            "secrets.set": self.m_secrets_set,
            "secrets.delete": self.m_secrets_delete,
            "hotkeys.list": self.m_hotkeys_list,
            "trigger.hotkey": self.m_trigger_hotkey,
        }

    # ─────────────────────────── ciclo de vida ───────────────────────────
    async def run(self) -> int:
        loop = asyncio.get_running_loop()
        self.transport = RpcTransport(loop, self.rpc_out, self.dispatch, self._on_stdin_eof,
                                      self.redactor.redact_obj)
        try:
            self.db = dbmod.Database(self.paths.db_file)
            schema = self.db.migrate()
        except (dbmod.MigrationError, OSError) as e:
            raise FatalStartupError(str(e)) from e

        pump = LogPump(self.paths.db_file, self.transport.notify, self.redactor)
        pump.addFilter(RedactionFilter(self.redactor))
        logging.getLogger("superifttt").addHandler(pump)
        pump.start()

        orphans = self.db.executions.recover_orphans()
        if orphans:
            log.warning("%d ejecuciones interrumpidas por un cierre anterior", orphans)

        self.secrets = get_secret_resolver()
        self.license = LicenseManager(self.db.settings)
        self.license.evaluate()
        self.plugins = PluginRegistry.builtin()
        self.db.plugins.sync_builtin([m.to_dict() for m in self.plugins.manifests()])

        max_conc = min(int(self.db.settings.get("engine_max_concurrency", 8)),
                       int(self.config["max_concurrency_hard_cap"]))
        services = HostServices(self.paths, self.config,
                                lambda t, b: self.transport.notify("ui.notify", {"title": t, "body": b}))
        self.engine = RuleEngine(self.db, self.plugins, self.secrets, self.redactor, self.license,
                                 events=self, services=services, max_concurrency=max_conc)
        self.scheduler = Scheduler(self.engine.submit)
        await self.scheduler.start([])
        await self._schedule_enabled_rules()

        self.watchdog = ParentWatchdog(self.args.parent_pid, self._on_parent_lost)
        self.watchdog.start()
        self.transport.start_reader()
        background = [asyncio.create_task(self._license_loop()), asyncio.create_task(self._purge_loop())]

        self.transport.notify("engine.ready", {"version": __version__, "schema_version": schema,
                                               "license": self.license.status.to_dict()})
        log.info("motor listo (v%s, esquema %d)", __version__, schema)

        await self._shutdown.wait()

        log.info("cerrando motor…")
        for t in background:
            t.cancel()
        await self.scheduler.stop()
        await self.engine.drain(timeout=5)
        self.watchdog.stop()
        pump.close()
        self.db.close()
        return self._exit_code

    async def _schedule_enabled_rules(self) -> None:
        """Una regla dañada (BD editada a mano, migración futura fallida) se desactiva y se
        registra; nunca impide arrancar el motor (evita el bucle de reinicios del supervisor)."""
        for rec in self.db.rules.list_enabled():
            try:
                rule = CompiledRule.from_record(rec)
                await self.scheduler.upsert(rule.id, rule.trigger_type, rule.trigger_config, enabled=True)
            except Exception as e:  # noqa: BLE001 — aislar cualquier fallo por regla
                self.db.rules.set_enabled(rec["id"], False)
                log.error("regla «%s» desactivada al arrancar: definición inválida (%s)",
                          rec.get("name"), type(e).__name__, extra={"rule_id": rec["id"]})

    def request_shutdown(self, code: int = 0) -> None:
        self._exit_code = code
        self._shutdown.set()

    def _on_stdin_eof(self) -> None:
        log.warning("stdin cerrado por el proceso padre")
        self.request_shutdown(3)

    def _on_parent_lost(self, reason: str) -> None:  # desde el hilo del watchdog
        self.transport._loop.call_soon_threadsafe(self.request_shutdown, 3)  # type: ignore[union-attr]

    async def _license_loop(self) -> None:
        while True:
            await asyncio.sleep(LICENSE_TICK_S)
            try:
                before = self.license.status
                after = self.license.tick()
                if after != before:
                    self.transport.notify("license.changed", self._license_payload())  # type: ignore[union-attr]
            except Exception:
                # Un fallo puntual no debe parar la vigilancia de la licencia para siempre.
                log.exception("fallo comprobando la licencia")

    async def _purge_loop(self) -> None:
        while True:
            try:
                days = min(max(int(self.db.settings.get("logs_retention_days", 30)), 1), 365)
                cutoff = dbmod.now_ms() - days * 86_400_000
                n_logs = self.db.logs.purge_older_than(cutoff)
                n_execs = self.db.executions.purge_older_than(cutoff)
                if n_logs or n_execs:
                    log.info("retención %d días: purgados %d registros y %d ejecuciones", days, n_logs, n_execs)
            except Exception:
                log.exception("fallo purgando el historial")  # p. ej. base de datos bloqueada; se reintenta
            await asyncio.sleep(PURGE_EVERY_S)

    # EngineEvents
    def execution_update(self, payload: dict[str, Any]) -> None:
        self.transport.notify("execution.update", payload)  # type: ignore[union-attr]

    # ─────────────────────────────── dispatch ───────────────────────────────
    async def dispatch(self, method: str, params: dict[str, Any]) -> Any:
        handler = self.methods.get(method)
        if handler is None:
            raise RpcError(METHOD_NOT_FOUND, f"método desconocido: {method}")
        if method in self.WRITE_METHODS and self.license.status.read_only:
            raise RpcError(APP_READ_ONLY, "la aplicación está en modo de solo lectura",
                           {"license": self.license.status.to_dict()})
        return await handler(params)

    # ───────────────────────────── helpers ─────────────────────────────
    @staticmethod
    def _str(p: dict[str, Any], key: str, *, pattern: str | None = None, max_len: int = 1000,
             optional: bool = False) -> str | None:
        import re

        v = p.get(key)
        if v is None and optional:
            return None
        if not isinstance(v, str) or not v or len(v) > max_len or (pattern and not re.match(pattern, v)):
            raise RpcError(INVALID_PARAMS, f"parámetro inválido: {key}")
        return v

    def _rule_or_404(self, rule_id: str) -> dict[str, Any]:
        rec = self.db.rules.get(rule_id)
        if rec is None:
            raise RpcError(APP_NOT_FOUND, "regla no encontrada")
        return rec

    async def _reschedule(self, rec: dict[str, Any]) -> None:
        r = CompiledRule.from_record(rec)
        await self.scheduler.upsert(r.id, r.trigger_type, r.trigger_config, enabled=r.enabled)
        if r.trigger_type == "hotkey":
            self.transport.notify("hotkeys.changed", {})  # type: ignore[union-attr]

    # ───────────────────────────── system ─────────────────────────────
    async def m_ping(self, p: dict[str, Any]) -> dict[str, Any]:
        self.watchdog.beat()
        return {"ok": True, "ts": dbmod.now_ms()}

    async def m_shutdown(self, p: dict[str, Any]) -> dict[str, Any]:
        asyncio.get_running_loop().call_soon(self.request_shutdown, 0)
        return {"ok": True}

    async def m_info(self, p: dict[str, Any]) -> dict[str, Any]:
        return {"version": __version__, "data_dir": str(self.paths.data_dir), "paused": self.engine.paused}

    async def m_set_paused(self, p: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(p.get("paused"), bool):
            raise RpcError(INVALID_PARAMS, "paused debe ser booleano")
        self.engine.paused = p["paused"]
        log.info("reglas %s", "pausadas" if p["paused"] else "reanudadas")
        return {"paused": self.engine.paused}

    # ───────────────────────────── rules ─────────────────────────────
    async def m_rules_list(self, p: dict[str, Any]) -> dict[str, Any]:
        return {"rules": self.db.rules.list()}

    async def m_rules_get(self, p: dict[str, Any]) -> dict[str, Any]:
        return self._rule_or_404(self._str(p, "id", pattern=UUID_RE))  # type: ignore[arg-type]

    async def m_rules_save(self, p: dict[str, Any]) -> dict[str, Any]:
        rule_id = self._str(p, "id", pattern=UUID_RE, optional=True)
        name = self._str(p, "name", max_len=120)
        description = p.get("description") or ""
        definition = p.get("definition")
        if not isinstance(definition, dict) or not isinstance(description, str):
            raise RpcError(INVALID_PARAMS, "definition/description inválidos")
        errors = validate_definition(definition, self.plugins)
        errors += self._watch_path_errors(definition)
        if errors:
            raise RpcError(APP_VALIDATION, "la regla no es válida", {"errors": errors[:50]})

        existing = self.db.rules.get(rule_id) if rule_id else None
        if rule_id and existing is None:
            raise RpcError(APP_NOT_FOUND, "regla no encontrada")
        active_after = self.db.rules.count_active() + (0 if existing else 1)
        plugins_after = len(self.db.rules.distinct_plugins(definition if (existing or {}).get("enabled") else None,
                                                           exclude_id=rule_id))
        if reason := self.license.rule_block_reason(active_after, plugins_after):
            raise RpcError(APP_LICENSE_LIMIT, reason)

        refs = {v for a in definition["actions"] for v in a["params"].values() if is_secret_ref(v)}
        missing = [r for r in refs if not self.db.secret_refs.exists(r)]
        if missing:
            raise RpcError(APP_VALIDATION, "secretos no definidos", {"errors": missing})
        try:
            rec = self.db.rules.save(rule_id=rule_id, name=name, description=description,  # type: ignore[arg-type]
                                     definition=definition, expected_revision=p.get("expected_revision"),
                                     secret_refs=refs)
        except dbmod.ConflictError as e:
            raise RpcError(APP_CONFLICT, str(e)) from e
        except dbmod.sqlite3.IntegrityError as e:
            raise RpcError(APP_VALIDATION, "ya existe una regla con ese nombre") from e
        await self._reschedule(rec)
        log.info("regla «%s» guardada (rev %d)", rec["name"], rec["revision"], extra={"rule_id": rec["id"]})
        return rec

    async def m_rules_delete(self, p: dict[str, Any]) -> dict[str, Any]:
        rule_id = self._str(p, "id", pattern=UUID_RE)
        rec = self._rule_or_404(rule_id)  # type: ignore[arg-type]
        self.db.rules.soft_delete(rec["id"])
        await self.scheduler.remove(rec["id"])
        if rec["trigger_type"] == "hotkey":
            self.transport.notify("hotkeys.changed", {})  # type: ignore[union-attr]
        log.info("regla «%s» eliminada", rec["name"], extra={"rule_id": rec["id"]})
        return {"deleted": True}

    async def m_rules_set_enabled(self, p: dict[str, Any]) -> dict[str, Any]:
        rule_id = self._str(p, "id", pattern=UUID_RE)
        if not isinstance(p.get("enabled"), bool):
            raise RpcError(INVALID_PARAMS, "enabled debe ser booleano")
        rec = self._rule_or_404(rule_id)  # type: ignore[arg-type]
        if p["enabled"]:
            plugins_after = len(self.db.rules.distinct_plugins(rec["definition"], exclude_id=rec["id"]))
            if reason := self.license.rule_block_reason(self.db.rules.count_active(), plugins_after):
                raise RpcError(APP_LICENSE_LIMIT, reason)
        self.db.rules.set_enabled(rec["id"], p["enabled"])
        rec = self._rule_or_404(rec["id"])
        await self._reschedule(rec)
        return rec

    async def m_rules_run_now(self, p: dict[str, Any]) -> dict[str, Any]:
        rule_id = self._str(p, "id", pattern=UUID_RE)
        self._rule_or_404(rule_id)  # type: ignore[arg-type]
        exec_id = await self.engine.submit(rule_id, TriggerEvent(type="manual", payload={}, manual=True))  # type: ignore[arg-type]
        return {"execution_id": exec_id}

    # ───────────────────────── historial / logs ─────────────────────────
    async def m_executions_list(self, p: dict[str, Any]) -> dict[str, Any]:
        limit = int(p.get("limit") or 100)
        return {"executions": self.db.executions.list(
            rule_id=self._str(p, "rule_id", pattern=UUID_RE, optional=True),
            status=p.get("status"), before_id=p.get("before_id"), limit=max(1, min(limit, 500)))}

    async def m_executions_get(self, p: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(p.get("id"), int):
            raise RpcError(INVALID_PARAMS, "id debe ser entero")
        rec = self.db.executions.get(p["id"])
        if rec is None:
            raise RpcError(APP_NOT_FOUND, "ejecución no encontrada")
        return rec

    async def m_logs_query(self, p: dict[str, Any]) -> dict[str, Any]:
        return {"logs": self.db.logs.query(
            since_ms=p.get("since_ms"), until_ms=p.get("until_ms"), min_level=p.get("min_level"),
            rule_id=p.get("rule_id"), execution_id=p.get("execution_id"), text=p.get("text"),
            limit=max(1, min(int(p.get("limit") or 500), 2000)))}

    async def m_plugins_list(self, p: dict[str, Any]) -> dict[str, Any]:
        return {"plugins": self.db.plugins.list()}

    # ───────────────────────────── settings ─────────────────────────────
    async def m_settings_get(self, p: dict[str, Any]) -> dict[str, Any]:
        return {"settings": self.db.settings.public()}

    async def m_settings_set(self, p: dict[str, Any]) -> dict[str, Any]:
        # Rust ya filtró la clave y el valor; aquí se repite la lista blanca.
        key, value = p.get("key"), p.get("value")
        checks: dict[str, Callable[[Any], bool]] = {
            "ui_theme": lambda v: v in ("office", "hacker"),
            "ui_language": lambda v: v in ("es", "en"),
            "engine_max_concurrency": lambda v: type(v) is int and 1 <= v <= 32,
            "logs_retention_days": lambda v: type(v) is int and 1 <= v <= 365,
            "app_autostart": lambda v: type(v) is bool,
        }
        if key not in checks:
            raise RpcError(INVALID_PARAMS, "clave no permitida")
        if not checks[key](value):
            raise RpcError(INVALID_PARAMS, f"valor no válido para {key}")
        self.db.settings.set(key, value)
        return {"settings": self.db.settings.public()}

    # ───────────────────────────── licencia ─────────────────────────────
    def _license_payload(self) -> dict[str, Any]:
        """Estado + consumo frente a los límites del plan (pantalla Licencia)."""
        return {**self.license.status.to_dict(), "usage": {
            "rules": self.db.rules.count_active(),
            "plugins": len(self.db.rules.distinct_plugins()),
            "executions_today": self.db.usage.get_today(),
        }}

    async def m_license_status(self, p: dict[str, Any]) -> dict[str, Any]:
        return self._license_payload()

    async def m_license_activate(self, p: dict[str, Any]) -> dict[str, Any]:
        token = self._str(p, "token", max_len=8192)
        try:
            self.license.activate(token)  # type: ignore[arg-type]
        except LicenseError as e:
            raise RpcError(APP_VALIDATION, str(e)) from e
        self.transport.notify("license.changed", self._license_payload())  # type: ignore[union-attr]
        return self._license_payload()

    async def m_license_machine_code(self, p: dict[str, Any]) -> dict[str, Any]:
        code = await asyncio.to_thread(self.license.machine_code)  # CIM puede tardar ~1 s
        return {"machine_code": code}

    # ───────────────────────────── secretos ─────────────────────────────
    async def m_secrets_list(self, p: dict[str, Any]) -> dict[str, Any]:
        return {"secrets": self.db.secret_refs.list()}  # nunca valores

    async def m_rules_review_risk(self, p: dict[str, Any]) -> dict[str, Any]:
        """Pasos con acciones destructivas (borrar/mover archivos, ejecutar scripts…) que son
        nuevos o han cambiado respecto a la versión guardada. El núcleo Rust lo consulta antes
        de rules.save y pide confirmación con un diálogo nativo que la interfaz web no puede
        saltarse."""
        rule_id = self._str(p, "id", pattern=UUID_RE, optional=True)
        definition = p.get("definition")
        if not isinstance(definition, dict):
            raise RpcError(INVALID_PARAMS, "definition inválida")
        existing = self.db.rules.get(rule_id) if rule_id else None
        old_steps = {}
        if existing:
            old_steps = {json.dumps(a, sort_keys=True) for a in (existing.get("definition") or {}).get("actions", [])
                         if isinstance(a, dict)}
        risky = []
        for a in definition.get("actions") or []:
            if not isinstance(a, dict):
                continue
            try:
                manifest = self.plugins.get(str(a.get("plugin"))).manifest
            except KeyError:
                continue
            if self._is_risky(manifest, a.get("params") or {}) and json.dumps(a, sort_keys=True) not in old_steps:
                risky.append({"id": str(a.get("id", ""))[:40], "plugin": manifest.id,
                              "name": manifest.name.get("es") or manifest.id,
                              "summary": self._risk_summary(manifest.id, a.get("params") or {})})
        return {"risky": risky[:20]}

    @staticmethod
    def _is_risky(manifest: Any, params: dict[str, Any]) -> bool:
        if manifest.id == "files":  # copiar sin sobrescribir, listar o comprobar no destruye nada
            return params.get("operation") in ("move", "rename", "delete") or params.get("on_conflict") == "replace"
        if manifest.id == "sqlite_query":
            return params.get("mode") == "write"
        return bool(manifest.destructive)

    @staticmethod
    def _risk_summary(plugin_id: str, params: dict[str, Any]) -> str:
        def s(k: str) -> str:
            return str(params.get(k, ""))[:200]
        if plugin_id == "run_script":
            return f"ejecuta {s('script_path')}"
        if plugin_id == "files":
            return f"{s('operation')} {s('source')}" + (f" → {s('destination')}" if params.get("destination") else "")
        if plugin_id == "sqlite_query":
            return f"{s('mode') or 'read'} en {s('db_path')}"
        return ""

    def _watch_path_errors(self, definition: dict[str, Any]) -> list[str]:
        """Vigilar la carpeta de datos o la de instalación crearía bucles (cada escritura de la
        base de datos o del registro dispararía la regla) y expondría archivos internos."""
        trig = definition.get("trigger") or {}
        if trig.get("type") != "file_watch":
            return []
        raw = str((trig.get("config") or {}).get("path", ""))
        try:
            watched = Path(os.path.realpath(raw))
        except (OSError, ValueError):
            return ["trigger/config/path: ruta no válida"]
        if not watched.is_absolute():
            return ["trigger/config/path: debe ser una ruta completa (p. ej. C:\\Facturas)"]
        for internal in (self.paths.data_dir, self.paths.resources_dir):
            inner = Path(os.path.realpath(internal))
            recursive = bool((trig.get("config") or {}).get("recursive", False))
            if watched == inner or inner in watched.parents or (recursive and watched in inner.parents):
                return ["trigger/config/path: no se puede vigilar la carpeta de la propia aplicación"]
        return []

    async def m_secrets_set(self, p: dict[str, Any]) -> dict[str, Any]:
        raw_ref = self._str(p, "ref", pattern=SECRET_REF_RE.pattern, max_len=110)
        value = p.get("value")
        if not isinstance(value, str) or len(value) < MIN_SECRET_LEN or len(value) > 8192:
            # Por debajo de MIN_SECRET_LEN el Redactor no podría ocultarlo en los registros.
            raise RpcError(INVALID_PARAMS, f"la contraseña debe tener entre {MIN_SECRET_LEN} y 8192 caracteres")
        ref = SecretRef.parse(raw_ref)  # type: ignore[arg-type]
        self.redactor.register(value)
        await asyncio.to_thread(self.secrets.set, ref, value)
        self.db.secret_refs.upsert(str(ref), self._str(p, "kind", max_len=16), self._str(p, "label", max_len=80),  # type: ignore[arg-type]
                                   self.secrets.backend_id)
        log.info("secreto %s guardado", ref)
        return {"ref": str(ref)}

    async def m_secrets_delete(self, p: dict[str, Any]) -> dict[str, Any]:
        ref = SecretRef.parse(self._str(p, "ref", pattern=SECRET_REF_RE.pattern, max_len=110))  # type: ignore[arg-type]
        users = self.db.secret_refs.used_by(str(ref))
        if users:
            raise RpcError(APP_VALIDATION, "el secreto está en uso", {"rule_ids": users})
        try:
            await asyncio.to_thread(self.secrets.delete, ref)
        except SecretNotFound:
            pass
        self.db.secret_refs.delete(str(ref))
        return {"deleted": True}

    # ───────────────────────────── atajos ─────────────────────────────
    async def m_hotkeys_list(self, p: dict[str, Any]) -> dict[str, Any]:
        return {"accelerators": self.scheduler.hotkey_accelerators()}

    async def m_trigger_hotkey(self, p: dict[str, Any]) -> dict[str, Any]:
        n = await self.scheduler.fire_hotkey(self._str(p, "accelerator", max_len=64))  # type: ignore[arg-type]
        return {"fired": n}

