"""Modos de mantenimiento del ejecutable (sin JSON-RPC, sin padre):

    superifttt-engine.exe --self-test
        Lo ejecuta scripts/build_engine.ps1 sobre el binario de Nuitka. Detecta
        módulos o datos que Nuitka no incluyó (metaschemas de jsonschema,
        certificados, migraciones, plugins) ANTES de empaquetar.

    superifttt-engine.exe --purge-secrets --data-dir "%APPDATA%\\SuperIFTTT"
        Lo ejecuta el desinstalador si el usuario elige borrar sus datos: elimina
        del Administrador de credenciales todos los secretos de secrets_refs.
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path


def self_test() -> int:
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, fn) -> None:  # noqa: ANN001
        try:
            fn()
            checks.append((name, True, ""))
        except Exception as e:  # noqa: BLE001
            checks.append((name, False, f"{type(e).__name__}: {e}"))

    def migrations() -> None:
        from superifttt.db import Database

        with tempfile.TemporaryDirectory() as d:
            db = Database(Path(d) / "t.db")
            assert db.migrate() >= 1
            db.close()

    def plugins() -> None:
        from superifttt.plugin_registry import PluginRegistry

        ids = {m.id for m in PluginRegistry.builtin().manifests()}
        expected = {"files", "http_request", "email_smtp", "notify", "run_script", "sqlite_query", "ocr"}
        assert ids == expected, f"faltan {sorted(expected - ids)}"

    def rule_schema() -> None:
        from superifttt.rule_engine import _RULE_VALIDATOR

        assert not list(_RULE_VALIDATOR.iter_errors(
            {"schema": 1, "trigger": {"type": "manual", "config": {}},
             "actions": [{"id": "a1", "plugin": "ocr", "params": {}}]}))

    def tls() -> None:
        import certifi

        assert Path(certifi.where()).is_file()
        from superifttt.tls import use_system_trust_store

        assert use_system_trust_store(), "truststore no se pudo cargar"

    def windows() -> None:
        """Lo que los plugins dan por hecho en Windows (solo se comprueba allí)."""
        if sys.platform != "win32":
            return
        import ctypes

        from superifttt.plugins._common import system32

        for exe in ("cmd.exe", "taskkill.exe", r"WindowsPowerShell\v1.0\powershell.exe"):
            assert (system32() / exe).is_file(), f"no existe {exe}"
        assert ctypes.windll.shell32.SHFileOperationW  # Papelera (plugin files)
        assert ctypes.windll.kernel32.GetOEMCP() > 0  # salida de scripts en cp850
        import keyring.backends.Windows  # noqa: F401 — Credential Manager

    def crypto() -> None:
        import jwt
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        k = Ed25519PrivateKey.generate()
        tok = jwt.encode({"a": 1}, k, algorithm="EdDSA")
        assert jwt.decode(tok, k.public_key(), algorithms=["EdDSA"])["a"] == 1

    def scheduler() -> None:
        import watchdog.observers  # noqa: F401
        import yaml  # noqa: F401
        from croniter import croniter

        assert croniter.is_valid("0 9 * * 1-5")

    for name, fn in [("migraciones", migrations), ("plugins", plugins), ("esquema de reglas", rule_schema),
                     ("certificados TLS", tls), ("Ed25519/JWT", crypto), ("scheduler", scheduler),
                     ("Windows", windows)]:
        check(name, fn)
    for name, ok, err in checks:
        sys.stderr.write(f"[{'OK' if ok else 'FALLO'}] {name}{'' if ok else ' — ' + err}\n")
    return 0 if all(ok for _, ok, _ in checks) else 1


def purge_secrets(data_dir: Path) -> int:
    from superifttt.secret_resolver import SecretNotFound, SecretRef, get_secret_resolver

    db_file = data_dir / "superifttt.db"
    if not db_file.exists():
        return 0
    conn = sqlite3.connect(db_file)
    refs = [r[0] for r in conn.execute("SELECT ref FROM secrets_refs")]
    conn.close()
    resolver = get_secret_resolver()
    failed = 0
    for raw in refs:
        try:
            resolver.delete(SecretRef.parse(raw))
        except SecretNotFound:
            pass
        except Exception:  # noqa: BLE001
            failed += 1
    sys.stderr.write(f"secretos eliminados: {len(refs) - failed}/{len(refs)}\n")
    return 0 if failed == 0 else 1
