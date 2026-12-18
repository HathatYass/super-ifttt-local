"""Fixtures compartidas: BD temporal, registro de plugins falsos, motor completo sin Windows."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
# Las pruebas no tocan la copia real de la fecha de prueba en HKCU (la heredan los procesos hijos).
os.environ["SUPERIFTTT_TEST_NO_TRIAL_MARKER"] = "1"

from superifttt.db import Database  # noqa: E402
from superifttt.plugin_registry import PluginRegistry  # noqa: E402
from superifttt.redaction import Redactor  # noqa: E402
from superifttt.rule_engine import RuleEngine  # noqa: E402
from superifttt.secret_resolver import InMemoryResolver, SecretRef  # noqa: E402

from fakes import BoomPlugin, EchoPlugin, EngineHarness, Events, FlakyPlugin, License, Services, SlowPlugin  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_plugins() -> None:
    EchoPlugin.seen = []
    FlakyPlugin.calls, FlakyPlugin.fail_times = 0, 2
    SlowPlugin.running = SlowPlugin.peak = 0


@pytest.fixture
def db(tmp_path: Path) -> Database:
    d = Database(tmp_path / "t.db")
    d.migrate()
    yield d
    d.close()


@pytest.fixture
def registry() -> PluginRegistry:
    reg = PluginRegistry()
    for cls in (EchoPlugin, FlakyPlugin, SlowPlugin, BoomPlugin):
        reg.register(cls(), source="test", granted=cls.manifest.permissions)
    return reg


@pytest.fixture
def secrets() -> InMemoryResolver:
    r = InMemoryResolver()
    r.set(SecretRef.parse("secret://smtp/oficina"), "S3cr3t-Valor!")
    return r


@pytest.fixture
async def harness(db: Database, registry: PluginRegistry, secrets: InMemoryResolver, tmp_path: Path):
    events, lic, red = Events(), License(), Redactor()
    engine = RuleEngine(db, registry, secrets, red, lic, events, Services(tmp_path), max_concurrency=4)
    yield EngineHarness(db, engine, events, lic, red)
    await engine.drain(2)
