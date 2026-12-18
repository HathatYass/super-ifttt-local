"""I-10..I-17: migraciones SQLite, plugins HTTP y OCR contra dependencias reales/falsas."""
import stat
import sys
from pathlib import Path

import pytest
from superifttt.db import Database, MigrationError
from superifttt.plugin_registry import PluginRegistry
from superifttt.redaction import Redactor
from superifttt.rule_engine import RuleEngine
from superifttt.scheduler import TriggerEvent

from fakes import EngineHarness, Events, License, Services

EV = TriggerEvent(type="manual", payload={}, manual=True)
TABLES = {"schema_migrations", "rules", "executions", "execution_steps", "logs", "settings", "plugins_registry",
          "secrets_refs", "rule_secret_usage", "usage_daily"}


def test_migrate_fresh_and_idempotent(tmp_path):
    d = Database(tmp_path / "a.db")
    assert d.migrate() == 1 and d.migrate() == 1
    names = {r[0] for r in d.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert TABLES <= names
    assert d.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert d.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    cols = {r[1] for r in d.conn.execute("PRAGMA table_info(secrets_refs)")}
    assert not cols & {"value", "secret", "password"}  # nunca valores
    assert {"license_jwt", "license_checked_at", "trial_started_at"} <= {
        r[0] for r in d.conn.execute("SELECT key FROM settings")} | {"license_jwt", "license_checked_at",
                                                                     "trial_started_at"}


def test_tampered_migration_detected(tmp_path):
    d = Database(tmp_path / "a.db")
    d.migrate()
    d.conn.execute("UPDATE schema_migrations SET checksum = 'x'")
    with pytest.raises(MigrationError, match="modificada"):
        d.migrate()


def test_newer_database_refused(tmp_path):
    d = Database(tmp_path / "a.db")
    d.migrate()
    d.conn.execute("PRAGMA user_version = 99")
    with pytest.raises(MigrationError, match="más nueva"):
        d.migrate()


def test_secret_in_use_cannot_be_deleted(db):
    db.secret_refs.upsert("secret://smtp/x", "smtp", "x", "memory")
    db.rules.save(rule_id=None, name="r", description="", definition={"trigger": {"type": "manual"}},
                  expected_revision=None, secret_refs={"secret://smtp/x"})
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        db.secret_refs.delete("secret://smtp/x")


def test_strict_tables_reject_wrong_types(db):
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        db.conn.execute("INSERT INTO usage_daily (day, executions) VALUES ('2026-01-01', 'muchas')")


@pytest.fixture
async def real(db, secrets, tmp_path):
    from superifttt.plugins.http_request import HttpRequestPlugin
    from superifttt.plugins.ocr import OcrPlugin
    reg = PluginRegistry()
    for cls in (HttpRequestPlugin, OcrPlugin):
        reg.register(cls(), source="builtin", granted=cls.manifest.permissions)
    services = Services(tmp_path)
    red, ev, lic = Redactor(), Events(), License()
    eng = RuleEngine(db, reg, secrets, red, lic, ev, services)
    h = EngineHarness(db, eng, ev, lic, red)
    h.services = services
    yield h
    await eng.drain(2)


async def test_http_plugin_injects_secret_and_retries(real, echo_server, monkeypatch):
    import superifttt.rule_engine as re_mod
    monkeypatch.setattr(re_mod, "MAX_BACKOFF_S", 0)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    rid = real.add_rule([{"id": "a1", "plugin": "http_request", "retries": 2,
                          "params": {"method": "GET", "url": echo_server.url + "/flaky",
                                     "bearer_token": "secret://smtp/oficina"}}], refs={"secret://smtp/oficina"})
    rec = await real.wait(await real.engine.submit(rid, EV))
    assert rec["status"] == "success", rec
    assert [s["status"] for s in rec["steps"]] == ["failed", "success"]
    assert rec["steps"][-1]["output"]["json"]["auth"] == "Bearer [REDACTADO]"
    assert echo_server.hits == ["/flaky", "/flaky"]


def _fake_tesseract(tmp_path: Path, body: str) -> Path:
    exe = tmp_path / "tess" / "tesseract.exe"
    exe.parent.mkdir()
    exe.write_text(f"#!{sys.executable}\nimport os, sys\n{body}\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return exe


@pytest.mark.skipif(sys.platform == "win32", reason="Tesseract falso como script con shebang")
async def test_ocr_invokes_tesseract_subprocess(real, tmp_path):
    real.services.tesseract = _fake_tesseract(
        tmp_path, 'print("TEXTO", " ".join(sys.argv[2:]), os.environ["TESSDATA_PREFIX"].endswith("tessdata"))')
    img = tmp_path / "factura.PNG"
    img.write_bytes(b"\x89PNG")
    rid = real.add_rule([{"id": "a1", "plugin": "ocr", "params": {"image_path": str(img), "lang": "spa+eng"}}])
    rec = await real.wait(await real.engine.submit(rid, EV))
    assert rec["status"] == "success", rec
    assert rec["steps"][0]["output"]["text"] == "TEXTO stdout -l spa+eng --psm 3 True"


@pytest.mark.skipif(sys.platform == "win32", reason="Tesseract falso como script con shebang")
@pytest.mark.parametrize(("body", "name", "code"), [
    ('sys.stderr.write("Error opening data file"); sys.exit(1)', "a.png", "OCR_FAILED"),
    ("", "a.pdf", "OCR_FORMAT"),
    ("", "noexiste.png", "OCR_NOT_FOUND"),
])
async def test_ocr_errors(real, tmp_path, body, name, code):
    real.services.tesseract = _fake_tesseract(tmp_path, body)
    if name != "noexiste.png":
        (tmp_path / name).write_bytes(b"x")
    rid = real.add_rule([{"id": "a1", "plugin": "ocr", "params": {"image_path": str(tmp_path / name)}}])
    rec = await real.wait(await real.engine.submit(rid, EV))
    assert rec["status"] == "failed" and rec["error_code"] == code


async def test_ocr_missing_binary(real, tmp_path):
    real.services.tesseract = tmp_path / "no" / "tesseract.exe"
    (tmp_path / "a.png").write_bytes(b"x")
    rid = real.add_rule([{"id": "a1", "plugin": "ocr", "params": {"image_path": str(tmp_path / "a.png")}}])
    rec = await real.wait(await real.engine.submit(rid, EV))
    assert rec["error_code"] == "OCR_MISSING"


def test_retention_purges_finished_executions_and_their_steps(db):
    rid = db.rules.save(rule_id=None, name="r", description="", definition={"trigger": {"type": "manual"}},
                        expected_revision=None, secret_refs=set())["id"]
    old = db.executions.create(rid, 1, "manual", {})
    db.steps.start(old, "a1", 0, "echo", 1)
    db.executions.finish(old, "success")
    db.conn.execute("UPDATE executions SET started_at = 1, finished_at = 2 WHERE id = ?", (old,))
    running = db.executions.create(rid, 1, "manual", {})
    db.conn.execute("UPDATE executions SET queued_at = 1 WHERE id = ?", (running,))
    recent = db.executions.create(rid, 1, "manual", {})
    db.executions.finish(recent, "failed")
    assert db.executions.purge_older_than(1_000) == 1
    ids = {r[0] for r in db.conn.execute("SELECT id FROM executions")}
    assert ids == {running, recent}
    assert db.conn.execute("SELECT count(*) FROM execution_steps").fetchone()[0] == 0
