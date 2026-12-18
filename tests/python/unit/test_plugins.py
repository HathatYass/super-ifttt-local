"""U-40..U-60: plugins internos — manifiestos, política de rutas y órdenes de Windows (sin ejecutar nada)."""
from __future__ import annotations

import json
import sys
from pathlib import Path, PureWindowsPath

import pytest
from superifttt.plugin_base import Permission, PermissionDenied
from superifttt.plugin_registry import PluginRegistry
from superifttt.plugins._common import UnsafePath, check_path, split_addresses, split_lines, tail_text
from superifttt.plugins.email_smtp import EmailSmtpPlugin
from superifttt.plugins.notify import NotifyPlugin
from superifttt.plugins.run_script import ScriptRejected, build_command

from fakes import Services, make_ctx

ROOT = Path(__file__).resolve().parents[3]
ALL = frozenset(Permission)


@pytest.fixture
def services(tmp_path: Path) -> Services:
    s = Services(tmp_path / "appdata")
    s.data_dir.mkdir()
    s.resources_dir = tmp_path / "install"
    s.resources_dir.mkdir()
    return s


def test_builtin_registry_has_the_seven_mvp_plugins():
    ids = {m.id for m in PluginRegistry.builtin().manifests()}
    assert ids == {"files", "http_request", "email_smtp", "notify", "run_script", "sqlite_query", "ocr"}


def test_mock_manifests_are_in_sync_with_engine():
    """La UI en modo mock usa los manifiestos reales: regenerar con scripts/gen_mock_plugins.py."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import gen_mock_plugins

    current = (ROOT / "src" / "lib" / "api" / "mock-plugins.json").read_text(encoding="utf-8")
    assert json.loads(current) == json.loads(gen_mock_plugins.render()), "ejecuta scripts/gen_mock_plugins.py"


@pytest.mark.parametrize("pid", ["email_smtp", "run_script", "http_request"])
def test_secret_fields_are_declared_and_never_plain(pid):
    m = PluginRegistry.builtin().get(pid).manifest
    assert m.secret_fields(), "debe tener un campo x-secret"


def test_every_string_field_has_a_title_for_the_editor():
    for m in PluginRegistry.builtin().manifests():
        for k, s in m.params_schema["properties"].items():
            assert s.get("title"), f"{m.id}.{k} sin título (el editor mostraría la clave técnica)"


def test_destructive_plugins_flagged():
    reg = PluginRegistry.builtin()
    assert reg.get("files").manifest.destructive and reg.get("run_script").manifest.destructive
    assert not reg.get("notify").manifest.destructive


def test_files_schema_requires_destination_for_copy_and_name_for_rename():
    p = PluginRegistry.builtin().get("files")
    with pytest.raises(Exception, match="destination"):
        p.validate_params({"operation": "copy", "source": "C:\\a.txt"})
    with pytest.raises(Exception, match="new_name"):
        p.validate_params({"operation": "rename", "source": "C:\\a.txt"})
    with pytest.raises(Exception, match="new_name"):
        p.validate_params({"operation": "rename", "source": "C:\\a.txt", "new_name": "..\\b.txt"})
    p.validate_params({"operation": "list", "source": "C:\\Facturas"})


# ───────────────────────── política de rutas ─────────────────────────

@pytest.mark.parametrize(("raw", "msg"), [
    ("", "vacía"),
    ("relativa\\x.txt", "absoluta"),
    ("C:carpeta\\x.txt", "absoluta"),
    ("\\sin\\unidad.txt", "absoluta"),
    ("\\\\.\\PhysicalDrive0", "dispositivo"),
    ("C:\\Facturas\\CON", "reservado"),
    ("C:\\Facturas\\nul.txt", "reservado"),
    ("C:\\", "raíz"),
])
def test_windows_path_policy_rejects(services, raw, msg):
    ctx = make_ctx(services, ALL)
    with pytest.raises(UnsafePath, match=msg):
        check_path(ctx, raw, write=True, field="source", win=True)


# En Windows real, check_path resuelve la ruta (realpath): un servidor UNC inventado
# provocaría una búsqueda en la red. Ese caso solo se comprueba fuera de Windows.
@pytest.mark.parametrize("raw", ["C:\\Facturas\\2026\\a.pdf", "D:\\Backup\\",
                                 *([] if sys.platform == "win32" else ["\\\\servidor\\compartido\\a.pdf"])])
def test_windows_path_policy_accepts(services, raw):
    ctx = make_ctx(services, ALL)
    assert check_path(ctx, raw, write=False, field="source", win=True)


def test_drive_root_allowed_only_when_requested(services):
    ctx = make_ctx(services, ALL)
    assert check_path(ctx, "C:\\", write=False, field="source", allow_root=True, win=True)


def test_app_data_and_install_dirs_are_off_limits(services):
    ctx = make_ctx(services, ALL)
    for protected in (services.data_dir / "superifttt.db", services.resources_dir / "engine" / "x.exe"):
        with pytest.raises(UnsafePath, match="interna"):
            check_path(ctx, str(protected), write=False, field="source")


def test_symlink_into_app_data_is_resolved_and_blocked(services, tmp_path):
    link = tmp_path / "atajo"
    try:
        link.symlink_to(services.data_dir, target_is_directory=True)
    except OSError:
        pytest.skip("crear enlaces simbólicos requiere modo desarrollador en Windows")
    with pytest.raises(UnsafePath, match="interna"):
        check_path(make_ctx(services, ALL), str(link / "superifttt.db"), write=True, field="source")


# ───────────────────────── run_script: órdenes de Windows ─────────────────────────

S = PureWindowsPath


def test_ps1_uses_absolute_powershell_with_bypass(monkeypatch):
    monkeypatch.setenv("SystemRoot", "C:\\Windows")
    cmd = build_command(S("C:\\Scripts\\copia.ps1"), ["-Dias", "7"], win=True)
    assert isinstance(cmd, list)
    assert cmd[0].replace("/", "\\").endswith("System32\\WindowsPowerShell\\v1.0\\powershell.exe")
    assert cmd[0].startswith("C:\\Windows")
    assert cmd[1:8] == ["-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                        "C:\\Scripts\\copia.ps1"]
    assert cmd[8:] == ["-Dias", "7"]


def test_bat_is_quoted_for_cmd_and_disables_autorun(monkeypatch):
    monkeypatch.setenv("SystemRoot", "C:\\Windows")
    cmd = build_command(S("C:\\Mis Scripts\\cierre.bat"), ["Enero 2026", "x"], win=True)
    assert isinstance(cmd, str)
    assert cmd.endswith('cmd.exe" /d /s /c ""C:\\Mis Scripts\\cierre.bat" "Enero 2026" "x""')


@pytest.mark.parametrize("arg", ["a & del *", "100%", "a|b", "x^y", "(a)", "!v!", 'com"illa', "a>b"])
def test_bat_rejects_cmd_metacharacters(arg):
    with pytest.raises(ScriptRejected):
        build_command(S("C:\\s\\a.bat"), [arg], win=True)


def test_bat_rejects_metacharacters_in_path():
    with pytest.raises(ScriptRejected):
        build_command(S("C:\\100%\\a.cmd"), [], win=True)


def test_py_without_python_is_a_clear_error():
    with pytest.raises(ScriptRejected, match="Python"):
        build_command(S("C:\\s\\a.py"), [], win=True, python=None)
    assert build_command(S("C:\\s\\a.py"), ["1"], win=True, python=["C:\\Windows\\py.exe", "-3"]) == [
        "C:\\Windows\\py.exe", "-3", "C:\\s\\a.py", "1"]


@pytest.mark.parametrize("name", ["a.exe", "a.vbs", "a.js", "a", "a.sh"])
def test_unsupported_script_types_on_windows(name):
    with pytest.raises(ScriptRejected, match="no soportado"):
        build_command(S(f"C:\\s\\{name}"), [], win=True)


def test_windows_args_cannot_contain_quotes_or_newlines():
    with pytest.raises(ScriptRejected, match="comillas"):
        build_command(S("C:\\s\\a.ps1"), ['a"b'], win=True)


# ───────────────────────── textos ─────────────────────────

def test_output_decoding_falls_back_from_utf8():
    assert tail_text("Configuración".encode()) == "Configuración"
    # cp850 (consola española): «ó» = 0xA2. No es UTF-8 válido → no se pierde el texto.
    assert "Configuraci" in tail_text("Configuración".encode("cp850"))


def test_tail_keeps_the_end():
    assert tail_text(b"a" * 10 + b"FIN", limit=3) == "FIN"


def test_address_and_line_splitting():
    assert split_addresses("a@x.es; b@x.es,c@x.es\n d@x.es ") == ["a@x.es", "b@x.es", "c@x.es", "d@x.es"]
    assert split_lines("  uno \n\n dos\r\n") == ["uno", "dos"]


# ───────────────────────── notify / email (sin red) ─────────────────────────

def test_notify_clips_to_toast_limits_and_requires_permission(services):
    ctx = make_ctx(services, frozenset({Permission.UI_NOTIFY}))
    res = NotifyPlugin().execute(ctx, {"title": "T" * 100, "body": "línea 1\nlínea 2 " + "x" * 400})
    assert res.ok and len(res.output["title"]) == 64 and res.output["title"].endswith("…")
    assert "\n" not in res.output["body"] and len(res.output["body"]) == 256
    assert services.notified == [(res.output["title"], res.output["body"])]
    with pytest.raises(PermissionDenied):
        NotifyPlugin().execute(make_ctx(services, frozenset()), {"title": "x"})


def test_email_message_headers_cannot_be_injected(services):
    ctx = make_ctx(services, ALL)
    msg, rcpts = EmailSmtpPlugin().build_message(ctx, {
        "host": "smtp.x.es", "from_addr": "avisos@x.es", "from_name": "Oficina López",
        "to": "a@x.es; b@x.es", "cc": "c@x.es", "bcc": "oculto@x.es",
        "subject": "Factura\r\nBcc: victima@evil.com", "body": "Hola"})
    assert rcpts == ["a@x.es", "b@x.es", "c@x.es", "oculto@x.es"]
    raw = msg.as_string()
    assert "victima" not in raw.split("\n\n", 1)[0].replace("Subject: Factura Bcc: victima@evil.com", "")
    assert "oculto@x.es" not in raw  # CCO nunca en las cabeceras
    assert msg["Subject"] == "Factura Bcc: victima@evil.com"


def test_email_rejects_invalid_addresses_and_missing_attachments(services, tmp_path):
    p, ctx = EmailSmtpPlugin(), make_ctx(services, ALL)
    base = {"host": "smtp.x.es", "from_addr": "avisos@x.es", "subject": "s"}
    with pytest.raises(ValueError, match="no válidas"):
        p.build_message(ctx, {**base, "to": "sin-arroba"})
    with pytest.raises(FileNotFoundError):
        p.build_message(ctx, {**base, "to": "a@x.es", "attachments": str(tmp_path / "no.pdf")})
    with pytest.raises(UnsafePath):
        p.build_message(ctx, {**base, "to": "a@x.es", "attachments": str(services.data_dir / "superifttt.db")})


def test_enum_labels_cover_every_value():
    for m in PluginRegistry.builtin().manifests():
        for k, s in m.params_schema["properties"].items():
            if "x-enum-labels" in s:
                assert set(s["x-enum-labels"]) == {str(v) for v in s["enum"]}, f"{m.id}.{k}"
