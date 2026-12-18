"""I-01..I-09: el motor como proceso hijo — protocolo, ciclo de vida, códigos de salida."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from procs import Engine

SECRET = "tok-SUPER-secreto-123"


def test_ready_and_stdout_is_pure_jsonrpc(engine):
    assert engine.call("system.ping")["result"]["ok"] is True
    for line in engine.raw_lines:
        assert json.loads(line)["jsonrpc"] == "2.0"


def test_protocol_errors(engine):
    assert engine.call("nope.method")["error"]["code"] == -32601
    engine.send_raw(b"{esto no es json\n")
    assert engine.wait_for(lambda m: m.get("id") is None and "error" in m)["error"]["code"] == -32700
    assert engine.call("rules.get", {"id": "no-es-uuid"})["error"]["code"] in (-32001, -32602, -32004)
    assert engine.call("system.ping")["result"]["ok"]  # sigue vivo


def test_full_flow_secret_never_leaves_engine(engine, echo_server, tmp_path):
    engine.call("secrets.set", {"ref": "secret://http/api", "kind": "http", "label": "API", "value": SECRET})
    defn = {"schema": 1, "trigger": {"type": "manual", "config": {}},
            "actions": [{"id": "a1", "plugin": "http_request",
                         "params": {"method": "GET", "url": echo_server.url + "/x",
                                    "bearer_token": "secret://http/api"}}]}
    bad = {**defn, "actions": [{**defn["actions"][0], "params": {**defn["actions"][0]["params"],
                                                                 "bearer_token": "en-claro"}}]}
    err = engine.call("rules.save", {"name": "Mala", "definition": bad})["error"]
    assert err["code"] == -32001 and "bearer_token" in json.dumps(err["data"])

    rule = engine.call("rules.save", {"name": "HTTP", "definition": defn})["result"]
    eid = engine.call("rules.run_now", {"id": rule["id"]})["result"]["execution_id"]
    engine.wait_for(lambda m: m.get("method") == "execution.update"
                    and m["params"]["execution_id"] == eid and m["params"]["status"] == "success")
    ex = engine.call("executions.get", {"id": eid})["result"]
    assert ex["status"] == "success"
    assert ex["steps"][0]["output"]["json"]["auth"] == "Bearer [REDACTADO]"  # el servidor SÍ lo recibió
    time.sleep(0.5)  # LogPump vacía cada 250 ms
    engine.call("logs.query", {"limit": 500})
    assert SECRET not in b"".join(engine.raw_lines).decode()
    engine.call("system.shutdown")
    engine.p.wait(10)
    import sqlite3
    dump = "\n".join(sqlite3.connect(tmp_path / "superifttt.db").iterdump())
    assert SECRET not in dump and "secret://http/api" in dump


def test_optimistic_concurrency_conflict(engine):
    defn = {"schema": 1, "trigger": {"type": "manual", "config": {}},
            "actions": [{"id": "a1", "plugin": "http_request", "params": {"method": "GET", "url": "http://x"}}]}
    r = engine.call("rules.save", {"name": "A", "definition": defn})["result"]
    ok = engine.call("rules.save", {"id": r["id"], "expected_revision": r["revision"], "name": "B", "definition": defn})
    assert ok["result"]["revision"] == r["revision"] + 1
    stale = engine.call("rules.save", {"id": r["id"], "expected_revision": r["revision"], "name": "C",
                                       "definition": defn})
    assert stale["error"]["code"] == -32009


def test_graceful_shutdown_exit_0(engine):
    assert engine.call("system.shutdown")["result"]
    assert engine.p.wait(10) == 0


def test_stdin_eof_exit_3(engine):
    engine.p.stdin.close()
    assert engine.p.wait(10) == 3


def test_invalid_config_exit_78(tmp_path):
    (tmp_path / "config.yaml").write_text("clave_que_no_existe: 1\n")
    e = Engine(tmp_path)
    assert e.p.wait(10) == 78
    assert e.raw_lines == []  # ni una línea basura en stdout


def test_watchdog_parent_death_exit_3(tmp_path):
    """Lanza el motor desde un intermediario que muere: el watchdog debe cerrar el motor solo."""
    if sys.platform == "win32":  # en Windows lo cubre el E2E (Job Object + HANDLE)
        return
    src = Path(__file__).resolve().parents[3] / "src-python"
    script = (f'exec 3<&0; "{sys.executable}" -m superifttt --parent-pid $$ --data-dir "{tmp_path}" '
              f'--resources-dir "{tmp_path}" <&3 2>"{tmp_path}/err.log" & echo $!')
    sh = subprocess.Popen(["sh", "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          env={**os.environ, "SUPERIFTTT_SECRETS": "memory", "PYTHONPATH": str(src)})
    pid = int(sh.stdout.readline())
    sh.wait(5)  # el "padre" ($$) ya ha muerto; stdin sigue abierto (lo tenemos nosotros)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.2)
    else:
        os.kill(pid, 9)
        raise AssertionError("motor huérfano: el watchdog no actuó")
    assert "parent_exited" in (tmp_path / "err.log").read_text()


def test_restart_recovers_orphans_and_survives_corrupt_rule(tmp_path):
    import sqlite3
    e = Engine(tmp_path)
    e.ready()
    e.call("system.shutdown")
    e.p.wait(10)
    db = sqlite3.connect(tmp_path / "superifttt.db")
    db.execute("INSERT INTO rules (id, name, description, enabled, trigger_type, definition_json, created_at, "
               "updated_at) VALUES ('00000000-0000-4000-8000-000000000001','x','',1,'manual','{}',0,0)")
    db.execute("INSERT INTO executions (rule_id, rule_revision, trigger_type, trigger_payload_json, status, "
               "queued_at) VALUES ('00000000-0000-4000-8000-000000000001',1,'manual','{}','running',0)")
    db.commit()
    db.close()
    e2 = Engine(tmp_path)
    e2.ready()
    db = sqlite3.connect(tmp_path / "superifttt.db")
    row = db.execute("SELECT status, error_code FROM executions").fetchone()
    enabled = db.execute("SELECT enabled FROM rules").fetchone()[0]
    assert e2.call("system.ping")["result"]["ok"]
    e2.close()
    assert row == ("cancelled", "ENGINE_RESTART")
    assert enabled == 0  # la regla dañada se desactiva en vez de tumbar el motor


def test_license_status_reports_usage_and_settings_stay_writable(engine):
    st = engine.call("license.status")["result"]
    assert st["mode"] == "trial"
    assert st["usage"] == {"rules": 0, "plugins": 0, "executions_today": 0}
    defn = {"schema": 1, "trigger": {"type": "manual", "config": {}},
            "actions": [{"id": "a1", "plugin": "http_request", "params": {"method": "GET", "url": "http://x"}}]}
    rule = engine.call("rules.save", {"name": "A", "definition": defn})["result"]
    engine.call("rules.set_enabled", {"id": rule["id"], "enabled": True})
    usage = engine.call("license.status")["result"]["usage"]
    assert usage["rules"] == 1 and usage["plugins"] == 1
    # Ajustes de UI no son "escritura de automatizaciones": permitidos incluso en solo lectura.
    from superifttt.orchestrator import Orchestrator
    assert "settings.set" not in Orchestrator.WRITE_METHODS
    res = engine.call("settings.set", {"key": "ui_theme", "value": "hacker"})["result"]
    assert res["settings"]["ui_theme"] == "hacker"
    for key, bad in (("ui_theme", "rosa"), ("logs_retention_days", 0), ("engine_max_concurrency", True),
                     ("trial_started_at", 0)):
        assert engine.call("settings.set", {"key": key, "value": bad})["error"]["code"] == -32602, key


def test_hardening_watch_own_folder_and_short_secret_rejected(engine, tmp_path):
    """I-10: vigilar la carpeta de datos crearía un bucle; una contraseña de <4 caracteres
    no podría ocultarse en los registros."""
    defn = {"schema": 1, "trigger": {"type": "file_watch", "config": {"path": str(tmp_path / "logs")}},
            "actions": [{"id": "a1", "plugin": "notify", "params": {"title": "t", "body": "b"}}]}
    err = engine.call("rules.save", {"name": "Bucle", "definition": defn})["error"]
    assert "propia aplicación" in json.dumps(err["data"], ensure_ascii=False)
    other = tmp_path.parent / f"{tmp_path.name}-fuera"
    other.mkdir()
    defn["trigger"]["config"]["path"] = str(other)
    assert "result" in engine.call("rules.save", {"name": "Bien", "definition": defn})
    err = engine.call("secrets.set", {"ref": "secret://x/corta", "kind": "generic", "label": "x", "value": "abc"})
    assert err["error"]["code"] == -32602


def test_review_risk_flags_only_new_or_changed_destructive_steps(engine, tmp_path):
    """I-11: base de la confirmación nativa que pide Rust al guardar."""
    script = {"id": "a1", "plugin": "run_script", "params": {"script_path": str(tmp_path / "x.ps1")}}
    copy = {"id": "a2", "plugin": "files", "params": {"operation": "copy", "source": str(tmp_path / "a"),
                                                      "destination": str(tmp_path / "b")}}
    defn = {"schema": 1, "trigger": {"type": "manual", "config": {}}, "actions": [script, copy]}
    risky = engine.call("rules.review_risk", {"definition": defn})["result"]["risky"]
    assert [r["id"] for r in risky] == ["a1"] and "x.ps1" in risky[0]["summary"]
    rule = engine.call("rules.save", {"name": "S", "definition": defn})["result"]
    # Sin cambios en el paso peligroso: no se vuelve a preguntar.
    assert engine.call("rules.review_risk", {"id": rule["id"], "definition": defn})["result"]["risky"] == []
    copy["params"]["on_conflict"] = "replace"  # ahora sobrescribe
    risky = engine.call("rules.review_risk", {"id": rule["id"], "definition": defn})["result"]["risky"]
    assert [r["id"] for r in risky] == ["a2"]
