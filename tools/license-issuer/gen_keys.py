"""Genera el par Ed25519 de licencias. Ejecutar UNA vez; la privada va a un gestor de secretos."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    priv_p, pub_p = a.out / "license_private.pem", a.out / "license_public.pem"
    if priv_p.exists() and not a.force:
        sys.stderr.write(f"{priv_p} ya existe: rotar la clave invalida TODAS las licencias emitidas (usa --force)\n")
        return 1
    a.out.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    priv_p.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
    pub_p.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,
                                                    serialization.PublicFormat.SubjectPublicKeyInfo))
    sys.stderr.write(f"creadas {priv_p} y {pub_p}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
