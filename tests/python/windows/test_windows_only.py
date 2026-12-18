"""W-01..W-08: comprobaciones que SOLO tienen sentido en Windows real (job `windows` de CI).

Credential Manager, hardware para machine_id, Tesseract incluido, archivos bloqueados
por otro proceso, Papelera, PowerShell con acentos y página OEM de la consola.
"""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

if sys.platform != "win32":
    pytest.skip("solo Windows", allow_module_level=True)

from superifttt.licensing import collect_machine_components
from superifttt.plugin_base import Permission
from superifttt.plugins._common import system32
from superifttt.plugins.files import FilesPlugin
from superifttt.plugins.ocr import OcrPlugin
from superifttt.plugins.run_script import RunScriptPlugin
from superifttt.secret_resolver import SecretNotFound, SecretRef, WindowsCredentialResolver, get_secret_resolver

from fakes import Services, make_ctx

ROOT = Path(__file__).resolve().parents[3]
VENDOR_TESS = ROOT / "vendor" / "tesseract" / "tesseract.exe"
ALL = frozenset(Permission)


@pytest.fixture
def services(tmp_path: Path) -> Services:
    s = Services(tmp_path / "appdata")
    s.data_dir.mkdir()
    s.resources_dir = tmp_path / "install"
    s.resources_dir.mkdir()
    s.tesseract = VENDOR_TESS
    return s


def test_w01_credential_manager_roundtrip():
    r = get_secret_resolver()
    assert isinstance(r, WindowsCredentialResolver)
    ref = SecretRef.parse(f"secret://generic/ci-{uuid.uuid4().hex[:8]}")
    r.set(ref, "Valor con ñ y € 🔑")
    try:
        assert r.get(ref) == "Valor con ñ y € 🔑"
        assert r.exists(ref)
    finally:
        r.delete(ref)
    with pytest.raises(SecretNotFound):
        r.get(ref)


def test_w02_machine_id_has_enough_stable_components():
    a, b = collect_machine_components(), collect_machine_components()
    assert a == b, "machine_id inestable entre dos lecturas"
    # La licencia exige 3 de 4: con menos de 3 componentes legibles nunca podría activarse.
    assert len(a) >= 3, f"solo {sorted(a)} legibles en este equipo"


def test_w03_locked_file_is_retryable(services, tmp_path):
    src = tmp_path / "en-uso.xlsx"
    src.write_text("x")
    with open(src, "rb"):  # Python abre sin FILE_SHARE_DELETE: como Excel con el libro abierto
        r = FilesPlugin().execute(make_ctx(services, ALL), {
            "operation": "move", "source": str(src), "destination": str(tmp_path / "otra" / "a.xlsx")})
    assert r.error_code == "FILES_LOCKED" and r.retryable, r


def test_w04_recycle_bin_moves_folder(services, tmp_path):
    d = tmp_path / "carpeta con ñ"
    d.mkdir()
    (d / "a.txt").write_text("x")
    r = FilesPlugin().execute(make_ctx(services, ALL), {"operation": "delete", "source": str(d),
                                                        "recursive": True})
    assert r.ok and r.output["recycled"] and not d.exists()


def test_w05_powershell_utf8_and_exit_code(services, tmp_path):
    ps = tmp_path / "acentos.ps1"
    # BOM: PowerShell 5.1 lee los .ps1 sin BOM como ANSI.
    ps.write_text('[Console]::OutputEncoding=[Text.Encoding]::UTF8; Write-Output "Gestoría Núñez"; exit 2',
                  encoding="utf-8-sig")
    r = RunScriptPlugin().execute(make_ctx(services, ALL), {"script_path": str(ps), "fail_on_error": False})
    assert r.output["exit_code"] == 2 and r.output["stdout"].strip() == "Gestoría Núñez", r


def test_w06_batch_output_in_oem_codepage_is_readable(services, tmp_path):
    bat = tmp_path / "oem.bat"
    bat.write_bytes("@echo off\r\necho Año contable\r\n".encode("cp850"))
    r = RunScriptPlugin().execute(make_ctx(services, ALL), {"script_path": str(bat)})
    assert r.ok and "contable" in r.output["stdout"], r


def test_w07_system_binaries_by_absolute_path():
    for exe in ("cmd.exe", "taskkill.exe", "WindowsPowerShell\\v1.0\\powershell.exe"):
        assert (system32() / exe).is_file()


@pytest.mark.skipif(not VENDOR_TESS.exists(), reason="ejecuta scripts/fetch_vendor.ps1 antes")
def test_w08_bundled_tesseract_reads_spanish(services, tmp_path):
    img = tmp_path / "factura.png"
    ps = (
        "Add-Type -AssemblyName System.Drawing;"
        "$b=New-Object Drawing.Bitmap 900,160; $g=[Drawing.Graphics]::FromImage($b);"
        "$g.Clear([Drawing.Color]::White);"
        "$f=New-Object Drawing.Font('Arial',40);"
        "$g.DrawString('FACTURA Nº 2026-017',$f,[Drawing.Brushes]::Black,20,40);"
        f"$b.Save('{img}',[Drawing.Imaging.ImageFormat]::Png)"
    )
    subprocess.run([str(system32() / "WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile", "-Command", ps],
                   check=True, capture_output=True, timeout=60)
    r = OcrPlugin().execute(make_ctx(services, ALL, timeout=60), {"image_path": str(img), "lang": "spa"})
    assert r.ok, r
    assert "FACTURA" in r.output["text"] and "2026" in r.output["text"], r.output
    assert os.environ.get("TESSDATA_PREFIX") is None  # el plugin no contamina el entorno del motor


def test_w09_trial_marker_round_trip_in_registry():
    import winreg

    from superifttt.licensing import WindowsTrialMarker

    class TestMarker(WindowsTrialMarker):
        KEY = r"Software\SuperIFTTT-Pruebas"

    m = TestMarker()
    try:
        assert m.get() is None
        m.set(1_767_225_600_000)
        assert m.get() == 1_767_225_600_000
    finally:
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, TestMarker.KEY)
        except OSError:
            pass
