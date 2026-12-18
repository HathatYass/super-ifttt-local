"""Punto de entrada del sidecar.

Modos de mantenimiento: --self-test | --purge-secrets (ver maintenance.py).

    superifttt-engine.exe --parent-pid 1234 --data-dir "%APPDATA%\\SuperIFTTT"
        --resources-dir "C:\\Program Files\\Super IFTTT Local"

Códigos de salida:
    0   cierre normal
    3   el proceso padre (Tauri) desapareció
    78  error fatal de configuración/migración (Rust NO reintenta)
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

from superifttt.rpc_transport import claim_stdout

EXIT_OK = 0
EXIT_PARENT_GONE = 3
EXIT_FATAL_CONFIG = 78


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="superifttt-engine")
    p.add_argument("--parent-pid", type=int, required=True)
    p.add_argument("--data-dir", type=Path, required=True)
    p.add_argument("--resources-dir", type=Path, required=True)
    p.add_argument("--log-level", default=None, choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    raw = sys.argv[1:] if argv is None else argv
    if "--self-test" in raw or "--purge-secrets" in raw:
        from superifttt import maintenance

        if "--self-test" in raw:
            sys.exit(maintenance.self_test())
        p = argparse.ArgumentParser(prog="superifttt-engine")
        p.add_argument("--purge-secrets", action="store_true")
        p.add_argument("--data-dir", type=Path, required=True)
        sys.exit(maintenance.purge_secrets(p.parse_args(raw).data_dir))

    # PRIMERO: reservar stdout para JSON-RPC y redirigir fd 1 a stderr,
    # antes de cualquier import que pueda escribir en stdout.
    rpc_out = claim_stdout()
    args = parse_args(argv)

    from superifttt.tls import use_system_trust_store

    use_system_trust_store()  # antes de crear cualquier conexión HTTPS/SMTP
    from superifttt.orchestrator import FatalStartupError, Orchestrator

    try:
        code = asyncio.run(Orchestrator(args, rpc_out).run())
    except FatalStartupError:
        logging.getLogger("superifttt").exception("error fatal al arrancar")
        code = EXIT_FATAL_CONFIG
    # Salida inmediata: el hilo lector sigue bloqueado en stdin.readline() y
    # el apagado normal del intérprete abortaría al intentar cerrarlo.
    logging.shutdown()
    rpc_out.flush()
    os._exit(code)


if __name__ == "__main__":
    main()
