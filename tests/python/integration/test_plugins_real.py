"""I-20..I-45: los plugins del MVP contra el sistema real (archivos, SQLite, procesos, SMTP con TLS).

Lo específico de Windows (Papelera, PowerShell, .bat, cp850) se prueba en el job
`windows` de CI (tests/python/windows/), que ejecuta este mismo archivo allí.
"""
from __future__ import annotations

import json
import os
import sqlite3
import ssl
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest
from superifttt.plugin_base import Permission
from superifttt.plugin_registry import PluginRegistry
from superifttt.plugins.email_smtp import EmailSmtpPlugin
from superifttt.plugins.files import FilesPlugin
from superifttt.plugins.run_script import RunScriptPlugin
from superifttt.plugins.sqlite_query import SqliteQueryPlugin
from superifttt.redaction import Redactor
from superifttt.rule_engine import RuleEngine
from superifttt.scheduler import TriggerEvent

from fakes import EngineHarness, Events, License, Services, make_ctx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from smtp_fake import FakeSmtp  # noqa: E402

ALL = frozenset(Permission)
WIN = sys.platform == "win32"
EV = TriggerEvent(type="manual", payload={"file": {"name": "fac-001.pdf"}}, manual=True)


@pytest.fixture
def services(tmp_path: Path) -> Services:
    s = Services(tmp_path / "appdata")
    s.data_dir.mkdir()
    s.resources_dir = tmp_path / "install"
    s.resources_dir.mkdir()
    return s


@pytest.fixture
def work(tmp_path: Path) -> Path:
    w = tmp_path / "Facturas Compartidas"  # con espacio, como en la vida real
    w.mkdir()
    return w


def run(plugin, services, params, **kw):
    plugin.validate_params(params)
    return plugin.execute(make_ctx(services, ALL, **kw), params)


# ─────────────────────────────── files ───────────────────────────────

def test_copy_into_folder_renames_on_conflict_like_explorer(services, work):
    (work / "fac.pdf").write_text("1")
    dest = work / "archivo"
    dest.mkdir()
    (dest / "fac.pdf").write_text("viejo")
    r = run(FilesPlugin(), services, {"operation": "copy", "source": str(work / "fac.pdf"),
                                      "destination": str(dest) + os.sep})
    assert r.ok and r.output["name"] == "fac (2).pdf" and (dest / "fac.pdf").read_text() == "viejo"


def test_copy_conflict_error_and_replace(services, work):
    (work / "a.txt").write_text("nuevo")
    (work / "b.txt").write_text("viejo")
    base = {"operation": "copy", "source": str(work / "a.txt"), "destination": str(work / "b.txt")}
    r = run(FilesPlugin(), services, {**base, "on_conflict": "error"})
    assert not r.ok and r.error_code == "FILES_EXISTS"
    r = run(FilesPlugin(), services, {**base, "on_conflict": "replace"})
    assert r.ok and (work / "b.txt").read_text() == "nuevo"


def test_move_creates_missing_folders_and_outputs_new_path(services, work):
    (work / "a.txt").write_text("x")
    target = work / "2026" / "enero" / "a.txt"
    r = run(FilesPlugin(), services, {"operation": "move", "source": str(work / "a.txt"),
                                      "destination": str(target)})
    assert r.ok and r.output["path"] == str(target) and not (work / "a.txt").exists()


def test_rename_and_list_with_case_insensitive_pattern(services, work):
    (work / "a.txt").write_text("x")
    for n in ("uno.PDF", "dos.pdf", "tres.doc"):
        (work / n).write_text("x")
    r = run(FilesPlugin(), services, {"operation": "rename", "source": str(work / "a.txt"),
                                      "new_name": "renombrado.txt"})
    assert r.ok and (work / "renombrado.txt").exists()
    r = run(FilesPlugin(), services, {"operation": "list", "source": str(work), "pattern": "*.pdf"})
    names = sorted(f["name"] for f in r.output["files"])
    assert names == (["dos.pdf", "uno.PDF"] if WIN else ["dos.pdf"])


def test_delete_permanent_and_folder_guard(services, work):
    (work / "a.txt").write_text("x")
    sub = work / "sub"
    sub.mkdir()
    r = run(FilesPlugin(), services, {"operation": "delete", "source": str(sub), "to_recycle_bin": False})
    assert r.error_code == "FILES_IS_DIR" and sub.exists()
    r = run(FilesPlugin(), services, {"operation": "delete", "source": str(work / "a.txt"),
                                      "to_recycle_bin": False})
    assert r.ok and not (work / "a.txt").exists()


@pytest.mark.skipif(not WIN, reason="Papelera de reciclaje: solo Windows")
def test_delete_to_recycle_bin_on_windows(services, work):
    (work / "a.txt").write_text("x")
    r = run(FilesPlugin(), services, {"operation": "delete", "source": str(work / "a.txt")})
    assert r.ok and r.output["recycled"] and not (work / "a.txt").exists()


@pytest.mark.skipif(WIN, reason="en Windows sí hay Papelera")
def test_recycle_bin_unavailable_elsewhere_is_explicit(services, work):
    (work / "a.txt").write_text("x")
    r = run(FilesPlugin(), services, {"operation": "delete", "source": str(work / "a.txt")})
    assert r.error_code == "FILES_NO_RECYCLE" and (work / "a.txt").exists()


def test_files_cannot_touch_app_data(services):
    (services.data_dir / "superifttt.db").write_text("x")
    r = run(FilesPlugin(), services, {"operation": "delete", "source": str(services.data_dir / "superifttt.db"),
                                      "to_recycle_bin": False})
    assert r.error_code == "FILES_PATH" and (services.data_dir / "superifttt.db").exists()


def test_missing_source(services, work):
    r = run(FilesPlugin(), services, {"operation": "copy", "source": str(work / "no.txt"),
                                      "destination": str(work / "b.txt")})
    assert r.error_code == "FILES_NOT_FOUND"


# ─────────────────────────────── sqlite ───────────────────────────────

@pytest.fixture
def client_db(work: Path) -> Path:
    p = work / "gestion.sqlite"
    c = sqlite3.connect(p)
    c.executescript("CREATE TABLE facturas(id INTEGER PRIMARY KEY, cliente TEXT, total REAL, pdf BLOB);"
                    "INSERT INTO facturas(cliente,total,pdf) VALUES ('López',121.0,x'00ff'),('Pérez',60.5,NULL);")
    c.commit()
    c.close()
    return p


def test_sqlite_read_with_parameters(services, client_db):
    r = run(SqliteQueryPlugin(), services, {"db_path": str(client_db),
                                            "sql": "SELECT cliente, total, pdf FROM facturas WHERE total > ?",
                                            "parameters": [100]})
    assert r.ok and r.output["row_count"] == 1
    assert r.output["first"] == {"cliente": "López", "total": 121.0, "pdf": "<2 bytes>"}


def test_sqlite_read_mode_refuses_writes(services, client_db):
    r = run(SqliteQueryPlugin(), services, {"db_path": str(client_db), "sql": "DELETE FROM facturas"})
    assert not r.ok and r.error_code == "SQLITE_READONLY"
    assert sqlite3.connect(client_db).execute("SELECT count(*) FROM facturas").fetchone()[0] == 2


def test_sqlite_write_mode(services, client_db):
    r = run(SqliteQueryPlugin(), services, {"db_path": str(client_db), "mode": "write",
                                            "sql": "UPDATE facturas SET total = total * 2 WHERE cliente = ?",
                                            "parameters": ["Pérez"]})
    assert r.ok and r.output["rows_affected"] == 1


@pytest.mark.parametrize(("sql", "code"), [
    ("SELECT 1; DROP TABLE facturas", "SQLITE_SQL"),
    ("ATTACH DATABASE 'otra.db' AS o", "SQLITE_DENIED"),
    ("SELECT * FROM no_existe", "SQLITE_SQL"),
])
def test_sqlite_rejections(services, client_db, sql, code):
    r = run(SqliteQueryPlugin(), services, {"db_path": str(client_db), "sql": sql, "mode": "write"})
    assert r.error_code == code, r
    assert not (client_db.parent / "otra.db").exists()


def test_sqlite_never_opens_the_app_database(services):
    own = services.data_dir / "superifttt.db"
    sqlite3.connect(own).close()
    r = run(SqliteQueryPlugin(), services, {"db_path": str(own), "sql": "SELECT * FROM settings"})
    assert r.error_code == "SQLITE_PATH"


def test_sqlite_locked_database_is_retryable(services, client_db):
    blocker = sqlite3.connect(client_db, isolation_level=None)
    blocker.execute("BEGIN EXCLUSIVE")
    try:
        r = run(SqliteQueryPlugin(), services, {"db_path": str(client_db), "mode": "write",
                                                "sql": "DELETE FROM facturas"}, timeout=1.5)
        assert r.error_code == "SQLITE_BUSY" and r.retryable
    finally:
        blocker.execute("ROLLBACK")
        blocker.close()


def test_sqlite_long_query_is_interrupted_on_cancel(services, client_db):
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    t0 = time.monotonic()
    r = run(SqliteQueryPlugin(), services, {
        "db_path": str(client_db),
        "sql": "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n) SELECT count(*) FROM n"},
        cancel=cancel)
    assert r.error_code == "SQLITE_TIMEOUT" and time.monotonic() - t0 < 5


# ─────────────────────────────── run_script ───────────────────────────────

@pytest.fixture
def py_services(services: Services) -> Services:
    services.python = Path(sys.executable)  # en el cliente: python_path de config.yaml o py.exe
    return services


def _script(work: Path, name: str, body: str) -> Path:
    p = work / name
    p.write_text(textwrap.dedent(body), encoding="utf-8")
    return p


def test_python_script_gets_args_env_and_json_output(py_services, work):
    s = _script(work, "informe.py", """
        import json, os, sys
        print(json.dumps({"args": sys.argv[1:], "rule": os.environ["SUPERIFTTT_RULE_ID"],
                          "trigger": json.loads(os.environ["SUPERIFTTT_TRIGGER"]), "cwd": os.getcwd(),
                          "acentos": "año ñandú"}))
    """)
    r = run(RunScriptPlugin(), py_services, {"script_path": str(s), "arguments": "Enero 2026\n--rápido"},
            trigger={"file": {"name": "fac.pdf"}})
    assert r.ok, r
    out = r.output["json"]
    assert out["args"] == ["Enero 2026", "--rápido"] and out["rule"] == "r-test"
    assert out["trigger"] == {"file": {"name": "fac.pdf"}} and out["acentos"] == "año ñandú"
    assert Path(out["cwd"]).resolve() == work.resolve()


def test_nonzero_exit_fails_with_stderr(py_services, work):
    s = _script(work, "mal.py", "import sys; sys.stderr.write('falta el archivo'); sys.exit(3)")
    r = run(RunScriptPlugin(), py_services, {"script_path": str(s)})
    assert r.error_code == "RUN_EXIT_CODE" and "falta el archivo" in r.error and "3" in r.error
    r = run(RunScriptPlugin(), py_services, {"script_path": str(s), "fail_on_error": False})
    assert r.ok and r.output["exit_code"] == 3


def test_timeout_kills_the_whole_process_tree(py_services, work):
    marker = work / "nieto-vivo.txt"
    # La ruta va por argv y con repr: en Windows contiene «\\U…», que dentro de código Python
    # sería un escape inválido.
    s = _script(work, "cuelga.py", f"""
        import subprocess, sys, time
        MARKER = {str(marker)!r}
        # Un hijo que sobreviviría si solo se matara al intérprete.
        subprocess.Popen([sys.executable, "-c",
            "import sys, time, pathlib; time.sleep(3); pathlib.Path(sys.argv[1]).write_text('vivo')", MARKER])
        time.sleep(60)
    """)
    t0 = time.monotonic()
    r = run(RunScriptPlugin(), py_services, {"script_path": str(s)}, timeout=1.0)
    assert r.error_code == "RUN_TIMEOUT" and time.monotonic() - t0 < 10
    time.sleep(3.5)
    assert not marker.exists(), "el proceso nieto siguió vivo"


def test_script_secret_is_passed_in_env_only(py_services, work):
    s = _script(work, "token.py", "import os; print('len', len(os.environ['SUPERIFTTT_SECRET']))")
    r = run(RunScriptPlugin(), py_services, {"script_path": str(s)}, secrets={"secret": "S3cr3t-Valor!"})
    assert r.ok and r.output["stdout"].strip() == "len 13"


def test_huge_output_is_tailed_not_buffered(py_services, work):
    s = _script(work, "verborrea.py", "import sys\nfor i in range(400000): print('linea', i)\nprint('FIN')")
    r = run(RunScriptPlugin(), py_services, {"script_path": str(s)})
    assert r.ok and len(r.output["stdout"]) <= 64 * 1024 and r.output["stdout"].rstrip().endswith("FIN")


def test_python_missing_is_clear(services, work):
    s = _script(work, "a.py", "print(1)")
    services.python = work / "no-existe" / "python.exe"
    r = run(RunScriptPlugin(), services, {"script_path": str(s)})
    assert r.error_code == "RUN_NO_PYTHON"


@pytest.mark.skipif(not WIN, reason="PowerShell y cmd.exe: solo Windows")
def test_powershell_and_batch_on_windows(services, work):
    ps = _script(work, "hola.ps1", 'param($Nombre) Write-Output "Hola $Nombre"; exit 0')
    r = run(RunScriptPlugin(), services, {"script_path": str(ps), "arguments": "Gestoría López"})
    assert r.ok and r.output["stdout"].strip() == "Hola Gestoría López", r
    bat = _script(work, "eco.bat", "@echo off\r\necho %~1\r\nexit /b 4\r\n")
    r = run(RunScriptPlugin(), services, {"script_path": str(bat), "arguments": "Año 2026",
                                          "fail_on_error": False})
    assert r.output["exit_code"] == 4 and "2026" in r.output["stdout"], r


# ─────────────────────────────── email ───────────────────────────────

@pytest.fixture
def smtp(tmp_path: Path, monkeypatch):
    srv = FakeSmtp(tmp_path)
    monkeypatch.setattr(ssl, "create_default_context", lambda *a, **k: srv.client_context())
    yield srv
    srv.close()


def _mail(smtp: FakeSmtp, **over):
    return {"host": "localhost", "port": smtp.port, "security": "starttls", "username": "avisos@x.es",
            "from_addr": "avisos@x.es", "from_name": "Gestoría López", "to": "conta@x.es; jefe@x.es",
            "bcc": "archivo@x.es", "subject": "Factura ñ", "body": "Adjunta.", **over}


def test_email_sent_over_starttls_with_attachment(services, smtp, work):
    (work / "fac.pdf").write_bytes(b"%PDF-1.4 prueba")
    r = run(EmailSmtpPlugin(), services, _mail(smtp, attachments=str(work / "fac.pdf")),
            secrets={"password": "S3cr3t-Valor!"})
    assert r.ok, r
    assert r.output["recipients"] == 3
    msg = smtp.messages[0]
    assert sorted(msg["rcpt"]) == ["archivo@x.es", "conta@x.es", "jefe@x.es"]
    data = msg["data"]
    assert b"fac.pdf" in data and b"archivo@x.es" not in data  # CCO no viaja en cabeceras
    # La contraseña nunca viaja ni se registra en claro (AUTH va dentro de TLS).
    assert not any("S3cr3t" in t for t in smtp.transcript)


def test_email_wrong_password_is_not_retryable(services, smtp):
    r = run(EmailSmtpPlugin(), services, _mail(smtp), secrets={"password": "mala"})
    assert r.error_code == "SMTP_AUTH" and not r.retryable


def test_email_refuses_server_without_starttls(services, tmp_path, monkeypatch):
    srv = FakeSmtp(tmp_path, offer_starttls=False)
    monkeypatch.setattr(ssl, "create_default_context", lambda *a, **k: srv.client_context())
    try:
        r = run(EmailSmtpPlugin(), services, _mail(srv), secrets={"password": "S3cr3t-Valor!"})
        assert r.error_code == "SMTP_TLS"
        assert not any(t.startswith("AUTH") for t in srv.transcript)
    finally:
        srv.close()


def test_email_untrusted_certificate_is_rejected(services, tmp_path):
    srv = FakeSmtp(tmp_path)  # sin monkeypatch: el certificado autofirmado no es de confianza
    try:
        r = run(EmailSmtpPlugin(), services, _mail(srv), secrets={"password": "S3cr3t-Valor!"})
        assert r.error_code == "SMTP_TLS" and "certificado" in r.error
    finally:
        srv.close()


def test_email_partial_refusal_reports_refused(services, smtp):
    r = run(EmailSmtpPlugin(), services, _mail(smtp, to="conta@x.es; rechazado@x.es", bcc=""),
            secrets={"password": "S3cr3t-Valor!"})
    assert r.ok and r.output["recipients"] == 1 and r.output["refused"] == ["rechazado@x.es"]


def test_email_connection_refused_is_retryable(services):
    r = run(EmailSmtpPlugin(), services, {"host": "localhost", "port": 1, "from_addr": "a@x.es",
                                          "to": "b@x.es", "subject": "s"})
    assert r.error_code == "SMTP_NETWORK" and r.retryable


def test_email_test_button_logs_in_without_sending(services, smtp):
    r = EmailSmtpPlugin().test(make_ctx(services, ALL, secrets={"password": "S3cr3t-Valor!"}), _mail(smtp))
    assert r.ok and r.output == {"tested": True} and smtp.messages == []


# ─────────────────────── a través del motor (redacción) ───────────────────────

@pytest.fixture
async def engine_h(db, secrets, services):
    reg = PluginRegistry.builtin()
    red, ev, lic = Redactor(), Events(), License()
    services.python = Path(sys.executable)
    eng = RuleEngine(db, reg, secrets, red, lic, ev, services)
    h = EngineHarness(db, eng, ev, lic, red)
    yield h
    await eng.drain(2)


async def test_secret_echoed_by_a_script_is_redacted_in_history(engine_h, work):
    s = _script(work, "filtra.py", "import os; print('clave:', os.environ['SUPERIFTTT_SECRET'])")
    rid = engine_h.add_rule([{"id": "a1", "plugin": "run_script",
                              "params": {"script_path": str(s), "secret": "secret://smtp/oficina"}}],
                            refs={"secret://smtp/oficina"})
    rec = await engine_h.wait(await engine_h.engine.submit(rid, EV))
    assert rec["status"] == "success", rec
    stored = json.dumps(rec, ensure_ascii=False)
    assert "S3cr3t-Valor!" not in stored and "[REDACTADO]" in stored


async def test_chained_rule_list_then_copy_then_notify(engine_h, work, services):
    (work / "entrada").mkdir()
    (work / "entrada" / "FAC-1.pdf").write_text("x")
    rid = engine_h.add_rule([
        {"id": "a1", "plugin": "files", "params": {"operation": "list", "source": str(work / "entrada"),
                                                   "pattern": "FAC-*.pdf"}},
        {"id": "a2", "plugin": "files", "params": {"operation": "copy", "source": "{{steps.a1.output.path}}",
                                                   "destination": str(work / "contabilidad") + os.sep}},
        {"id": "a3", "plugin": "notify", "params": {"title": "Copiada {{steps.a2.output.name}}"}},
    ])
    rec = await engine_h.wait(await engine_h.engine.submit(rid, EV))
    assert rec["status"] == "success", rec
    assert (work / "contabilidad" / "FAC-1.pdf").exists()
    assert services.notified == [("Copiada FAC-1.pdf", "")]
