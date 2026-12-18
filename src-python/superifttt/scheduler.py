"""Scheduler: convierte disparadores en llamadas a RuleEngine.submit().

Tipos de disparador (rules.trigger_type):
    cron        {"expr": "0 8 * * 1-5"}                       hora local
    interval    {"seconds": 300}                              mínimo 10 s
    file_watch  {"path": "C:\\Facturas", "patterns": ["*.pdf"], "events": ["created"],
                 "recursive": false, "debounce_ms": 1000}
    hotkey      {"accelerator": "ctrl+alt+f"}                 lo registra Rust
    startup     {"delay_s": 30}                               al arrancar el motor
    manual      {}                                            solo "Ejecutar ahora"

SUPUESTOS:
  S-07  Sin "catch-up": si el PC estaba apagado o suspendido, las ejecuciones
        cron perdidas no se recuperan (ventana de gracia MISFIRE_GRACE_S).
  S-08  Los cambios de hora (DST, NTP) se absorben porque el sueño se trocea
        en tramos de MAX_SLEEP_CHUNK_S y se recalcula contra el reloj.
"""

from __future__ import annotations

import asyncio
import fnmatch
import logging
import os
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from croniter import croniter
from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

log = logging.getLogger("superifttt.scheduler")

MISFIRE_GRACE_S = 60
MAX_SLEEP_CHUNK_S = 30
MIN_INTERVAL_S = 10
TRIGGER_TYPES = ("cron", "interval", "file_watch", "hotkey", "startup", "manual")


@dataclass(frozen=True)
class TriggerEvent:
    type: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    fired_at_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    manual: bool = False


FireFn = Callable[[str, TriggerEvent], Awaitable[Any]]


_KEY_RE = re.compile(r"^([a-z0-9]|f([1-9]|1[0-9]|2[0-4]))$")
# Atajos que una regla NO puede capturar: se registran para TODO el sistema, así que
# «ctrl+c» dejaría al usuario sin copiar en ninguna aplicación.
RESERVED_ACCELERATORS = frozenset({
    *(f"ctrl+{k}" for k in "acvxzyspfnowtrhgbiu"),
    *(f"ctrl+shift+{k}" for k in "nstz"),
    "alt+f4", "ctrl+f4", "ctrl+alt+space",  # cerrar ventana; atajo propio de la app
    *(f"super+{k}" for k in "deilrstuvx"),
    "ctrl+alt+delete",
})


def normalize_accelerator(raw: str) -> str:
    """'Alt+Ctrl+F' → 'ctrl+alt+f'. Mismo formato que acepta Shortcut::from_str.

    Exige Ctrl, Alt o Win (Mayús sola rompería escribir mayúsculas), una sola tecla
    (letra, número o F1–F24) y que no sea un atajo reservado del sistema o de la app."""
    order = ["ctrl", "alt", "shift", "super"]
    aliases = {"control": "ctrl", "cmd": "super", "meta": "super", "win": "super",
               "commandorcontrol": "ctrl", "option": "alt"}
    parts = [aliases.get(p.strip().lower(), p.strip().lower()) for p in raw.split("+") if p.strip()]
    mods = sorted({p for p in parts if p in order}, key=order.index)
    keys = [p for p in parts if p not in order]
    if len(keys) != 1 or not (set(mods) & {"ctrl", "alt", "super"}):
        raise ValueError("el atajo necesita Ctrl, Alt o Win y exactamente una tecla")
    if not _KEY_RE.match(keys[0]):
        raise ValueError("tecla no admitida: usa una letra, un número o F1–F24")
    accel = "+".join([*mods, keys[0]])
    if accel in RESERVED_ACCELERATORS:
        raise ValueError(f"{accel} está reservado (Windows u otras aplicaciones lo usan)")
    return accel


def validate_trigger(trigger_type: str, config: Mapping[str, Any]) -> None:
    """Validación semántica (la estructural la hace el JSON Schema de la regla)."""
    if trigger_type not in TRIGGER_TYPES:
        raise ValueError(f"tipo de disparador desconocido: {trigger_type}")
    if trigger_type == "cron" and not croniter.is_valid(str(config.get("expr", ""))):
        raise ValueError("expresión cron inválida")
    if trigger_type == "interval" and int(config.get("seconds", 0)) < MIN_INTERVAL_S:
        raise ValueError(f"el intervalo mínimo es {MIN_INTERVAL_S} s")
    if trigger_type == "file_watch" and not str(config.get("path", "")).strip():
        raise ValueError("file_watch requiere 'path'")
    if trigger_type == "hotkey":
        normalize_accelerator(str(config.get("accelerator", "")))


# ───────────────────────────── fuentes ─────────────────────────────


class TriggerSource(ABC):
    def __init__(self, rule_id: str, config: Mapping[str, Any], fire: FireFn) -> None:
        self.rule_id = rule_id
        self.config = config
        self._fire = fire

    @abstractmethod
    async def start(self) -> None: ...

    async def stop(self) -> None:  # noqa: B027 — opcional
        pass

    async def emit(self, type_: str, payload: Mapping[str, Any]) -> None:
        try:
            await self._fire(self.rule_id, TriggerEvent(type=type_, payload=payload))
        except Exception:
            log.exception("error al disparar la regla %s", self.rule_id, extra={"rule_id": self.rule_id})


class _LoopSource(TriggerSource):
    """Fuente basada en una tarea asyncio propia."""

    _task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=f"{type(self).__name__}:{self.rule_id}")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    @abstractmethod
    async def _run(self) -> None: ...


class CronSource(_LoopSource):
    async def _run(self) -> None:
        expr = str(self.config["expr"])
        it = croniter(expr, datetime.now().astimezone())
        while True:
            due: datetime = it.get_next(datetime)
            while (delay := (due - datetime.now().astimezone()).total_seconds()) > 0:
                await asyncio.sleep(min(delay, MAX_SLEEP_CHUNK_S))
            lateness = -delay
            if lateness > MISFIRE_GRACE_S:
                log.info("cron %s omitido (retraso %.0f s)", expr, lateness, extra={"rule_id": self.rule_id})
                it = croniter(expr, datetime.now().astimezone())
                continue
            await self.emit("cron", {"expr": expr, "scheduled_for": due.isoformat()})


class IntervalSource(_LoopSource):
    async def _run(self) -> None:
        seconds = max(MIN_INTERVAL_S, int(self.config["seconds"]))
        next_at = time.monotonic() + seconds
        while True:
            await asyncio.sleep(max(0.0, next_at - time.monotonic()))
            next_at += seconds
            if next_at < time.monotonic():  # tras suspensión: no ráfagas
                next_at = time.monotonic() + seconds
            await self.emit("interval", {"seconds": seconds})


class StartupSource(_LoopSource):
    async def _run(self) -> None:
        await asyncio.sleep(max(0, int(self.config.get("delay_s", 30))))
        await self.emit("startup", {})


class PassiveSource(TriggerSource):
    """hotkey y manual: no generan eventos por sí mismas."""

    async def start(self) -> None:
        pass


class _FsHandler(FileSystemEventHandler):
    def __init__(self, source: FileWatchSource) -> None:
        self._s = source

    def on_any_event(self, event: FileSystemEvent) -> None:  # hilo de watchdog
        if event.is_directory:
            return
        etype = event.event_type
        if etype not in self._s.events:
            return
        raw = event.dest_path if etype == "moved" and event.dest_path else event.src_path
        path = os.fsdecode(raw)
        name = os.path.basename(path)
        if self._s.patterns and not any(fnmatch.fnmatch(name, p) for p in self._s.patterns):
            return
        self._s.loop.call_soon_threadsafe(self._s.debounce, path, etype)


class FileWatchSource(TriggerSource):
    def __init__(self, rule_id: str, config: Mapping[str, Any], fire: FireFn, observer: Any) -> None:
        super().__init__(rule_id, config, fire)
        self.loop = asyncio.get_running_loop()
        self.patterns: list[str] = list(config.get("patterns") or [])
        self.events: set[str] = set(config.get("events") or ["created"])
        self._debounce_s = int(config.get("debounce_ms", 1000)) / 1000
        self._observer = observer
        self._watch: Any = None
        self._timers: dict[str, asyncio.TimerHandle] = {}

    async def start(self) -> None:
        path = Path(str(self.config["path"]))
        if not path.is_dir():
            log.warning("carpeta vigilada inexistente: %s", path, extra={"rule_id": self.rule_id})
            return
        self._watch = self._observer.schedule(
            _FsHandler(self), str(path), recursive=bool(self.config.get("recursive", False))
        )

    async def stop(self) -> None:
        for h in self._timers.values():
            h.cancel()
        if self._watch is not None:
            self._observer.unschedule(self._watch)

    def debounce(self, path: str, etype: str) -> None:  # hilo del loop
        if (h := self._timers.pop(path, None)) is not None:
            h.cancel()
        self._timers[path] = self.loop.call_later(
            self._debounce_s, lambda: asyncio.ensure_future(self._fire_file(path, etype))
        )

    async def _fire_file(self, path: str, etype: str) -> None:
        self._timers.pop(path, None)
        p = Path(path)
        await self.emit(
            "file_watch",
            {"file": {"path": str(p), "name": p.name, "stem": p.stem, "ext": p.suffix.lower(),
                      "dir": str(p.parent), "event": etype}},
        )


# ───────────────────────────── scheduler ─────────────────────────────


class Scheduler:
    def __init__(self, fire: FireFn) -> None:
        self._fire = fire
        self._sources: dict[str, TriggerSource] = {}
        self._hotkeys: dict[str, set[str]] = {}  # acelerador → rule_ids
        self._observer: Any = None

    async def start(self, rules: list[tuple[str, str, Mapping[str, Any]]]) -> None:
        """rules: [(rule_id, trigger_type, trigger_config)] de reglas activas."""
        self._observer = Observer()
        self._observer.daemon = True
        self._observer.start()
        for rule_id, ttype, cfg in rules:
            await self.upsert(rule_id, ttype, cfg, enabled=True)

    async def upsert(self, rule_id: str, ttype: str, cfg: Mapping[str, Any], *, enabled: bool) -> None:
        await self.remove(rule_id)
        if not enabled:
            return
        source: TriggerSource
        match ttype:
            case "cron":
                source = CronSource(rule_id, cfg, self._fire)
            case "interval":
                source = IntervalSource(rule_id, cfg, self._fire)
            case "startup":
                source = StartupSource(rule_id, cfg, self._fire)
            case "file_watch":
                source = FileWatchSource(rule_id, cfg, self._fire, self._observer)
            case "hotkey":
                source = PassiveSource(rule_id, cfg, self._fire)
                accel = normalize_accelerator(str(cfg["accelerator"]))
                self._hotkeys.setdefault(accel, set()).add(rule_id)
            case "manual":
                source = PassiveSource(rule_id, cfg, self._fire)
            case _:
                raise ValueError(f"tipo de disparador desconocido: {ttype}")
        await source.start()
        self._sources[rule_id] = source

    async def remove(self, rule_id: str) -> None:
        if (src := self._sources.pop(rule_id, None)) is not None:
            await src.stop()
        for accel in [a for a, ids in self._hotkeys.items() if rule_id in ids]:
            self._hotkeys[accel].discard(rule_id)
            if not self._hotkeys[accel]:
                del self._hotkeys[accel]

    def hotkey_accelerators(self) -> list[str]:
        return sorted(self._hotkeys)

    async def fire_hotkey(self, accelerator: str) -> int:
        ids = self._hotkeys.get(normalize_accelerator(accelerator), set())
        for rule_id in sorted(ids):
            await self._fire(rule_id, TriggerEvent(type="hotkey", payload={"accelerator": accelerator}))
        return len(ids)

    async def stop(self) -> None:
        for rule_id in list(self._sources):
            await self.remove(rule_id)
        if self._observer is not None:
            self._observer.stop()
            self._observer.join(timeout=2)
