"""Dobles de prueba compartidos: plugins falsos, eventos, licencia, servicios y arnés del motor."""
from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from superifttt.db import Database
from superifttt.plugin_base import ActionPlugin, ExecutionContext, Permission, PluginManifest, Result
from superifttt.redaction import Redactor
from superifttt.rule_engine import RuleEngine

TERMINAL = {"success", "failed", "timeout", "skipped", "cancelled"}


def _manifest(pid: str, *, props: dict[str, Any] | None = None, timeout: int = 5, **kw: Any) -> PluginManifest:
    return PluginManifest(
        id=pid, version="1.0.0", name={"es": pid}, description={"es": pid},
        permissions=frozenset({Permission.NET_HTTP}),
        params_schema={"type": "object", "properties": props or {}},
        default_timeout_s=timeout, max_timeout_s=max(timeout, 10), **kw,
    )


class EchoPlugin(ActionPlugin):
    """Devuelve lo que recibe. Guarda el último (params, secrets) para inspección."""
    manifest = _manifest("echo", props={
        "msg": {"type": "string"},
        "password": {"type": "string", "x-secret": True},
    })
    seen: list[tuple[dict[str, Any], dict[str, str]]] = []

    def execute(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        EchoPlugin.seen.append((dict(params), dict(ctx.secrets)))
        if "password" in ctx.secrets:
            ctx.log.info("conectando con %s", ctx.secrets["password"])  # debe salir redactado
        return Result.success({"msg": params.get("msg"), "len": len(str(params.get("msg", "")))})


class FlakyPlugin(ActionPlugin):
    """Falla de forma reintentable las primeras `fail_times` llamadas."""
    manifest = _manifest("flaky")
    fail_times = 2
    calls = 0

    def execute(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        FlakyPlugin.calls += 1
        if FlakyPlugin.calls <= FlakyPlugin.fail_times:
            return Result.failure("red caída", code="NET", retryable=True)
        return Result.success({"attempt": ctx.attempt})


class SlowPlugin(ActionPlugin):
    """Duerme de forma cooperativa; registra el máximo de ejecuciones simultáneas."""
    manifest = _manifest("slow", props={"s": {"type": "number"}}, timeout=1)
    lock = threading.Lock()
    running = 0
    peak = 0

    def execute(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        with SlowPlugin.lock:
            SlowPlugin.running += 1
            SlowPlugin.peak = max(SlowPlugin.peak, SlowPlugin.running)
        try:
            end = time.monotonic() + float(params.get("s", 0.2))
            while time.monotonic() < end:
                ctx.check_cancelled()
                time.sleep(0.01)
            return Result.success()
        finally:
            with SlowPlugin.lock:
                SlowPlugin.running -= 1


class BoomPlugin(ActionPlugin):
    manifest = _manifest("boom")

    def execute(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        raise RuntimeError("explota")


class Events:
    def __init__(self) -> None:
        self.updates: list[dict[str, Any]] = []

    def execution_update(self, payload: dict[str, Any]) -> None:
        self.updates.append(payload)


class License:
    def __init__(self) -> None:
        self.block: str | None = None

    def execution_block_reason(self, executions_today: int) -> str | None:
        return self.block


class Services:
    def __init__(self, tmp: Path) -> None:
        self.data_dir = tmp
        self.resources_dir = tmp
        self.tesseract: Path = tmp / "tesseract.exe"
        self.notified: list[tuple[str, str]] = []
        self.python: Path | None = None

    def notify(self, title: str, body: str) -> None:
        self.notified.append((title, body))

    def tesseract_exe(self) -> Path:
        return self.tesseract

    def python_exe(self) -> Path | None:
        return self.python



class EngineHarness:
    def __init__(self, db: Database, engine: RuleEngine, events: Events, license: License,
                 redactor: Redactor) -> None:
        self.db, self.engine, self.events, self.license, self.redactor = db, engine, events, license, redactor

    def add_rule(self, actions: list[dict[str, Any]], *, conditions: dict[str, Any] | None = None,
                 policy: dict[str, Any] | None = None, refs: set[str] | None = None) -> str:
        defn: dict[str, Any] = {"schema": 1, "trigger": {"type": "manual", "config": {}}, "actions": actions}
        if conditions:
            defn["conditions"] = conditions
        if policy:
            defn["policy"] = policy
        for r in refs or set():
            self.db.secret_refs.upsert(r, "smtp", r, "memory")
        rec = self.db.rules.save(rule_id=None, name="test", description="", definition=defn,
                                 expected_revision=None, secret_refs=refs or set())
        self.db.rules.set_enabled(rec["id"], True)
        return rec["id"]

    async def wait(self, exec_id: int, timeout: float = 10) -> dict[str, Any]:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            rec = self.db.executions.get(exec_id)
            if rec and rec["status"] in TERMINAL:
                return rec
            await asyncio.sleep(0.02)
        raise AssertionError(f"ejecución {exec_id} no terminó")


def make_ctx(services: Services, permissions: frozenset[Permission], *, secrets: Mapping[str, str] | None = None,
             timeout: float = 10, trigger: Mapping[str, Any] | None = None,
             cancel: threading.Event | None = None) -> ExecutionContext:
    """Contexto real (no simulado) para llamar a un plugin directamente, sin el motor."""
    import logging

    red = Redactor()
    for v in (secrets or {}).values():
        red.register(v)
    return ExecutionContext(
        rule_id="r-test", execution_id=1, step_key="a1", attempt=1, trigger=dict(trigger or {}), steps={},
        secrets=dict(secrets or {}), log=logging.LoggerAdapter(logging.getLogger("test.plugin"), {}),
        cancel_event=cancel or threading.Event(), deadline=time.monotonic() + timeout,
        permissions=permissions, services=services, _mark_sensitive=red.register,
    )
