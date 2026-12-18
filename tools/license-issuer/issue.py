"""Emite una licencia para el código de equipo que muestra la app (Ajustes → Licencia).

El JWT va a stdout; el resumen a stderr. Formato de claims: docstring de superifttt/licensing.py.
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import uuid
from pathlib import Path

import jwt
from cryptography.hazmat.primitives.serialization import load_pem_private_key

ISSUER = "superifttt-licensing"
AUDIENCE = "superifttt-local"
# SUPUESTO S-17: planes comerciales provisionales (0 = sin límite)
PLANS: dict[str, dict[str, int]] = {
    "basic": {"max_rules": 25, "max_plugins": 4, "max_executions_per_day": 2_000},
    "pro": {"max_rules": 200, "max_plugins": 0, "max_executions_per_day": 20_000},
    "business": {"max_rules": 0, "max_plugins": 0, "max_executions_per_day": 0},
}


def decode_machine_code(code: str) -> dict[str, str]:
    code = code.strip()
    data = json.loads(base64.urlsafe_b64decode(code + "=" * (-len(code) % 4)))
    if data.get("v") != 1 or not isinstance(data.get("mid"), dict) or not data["mid"]:
        raise ValueError("código de equipo no reconocido")
    return {str(k): str(v) for k, v in data["mid"].items()}


def build_token(private_pem: bytes, *, mid: dict[str, str], customer: str, customer_id: str,
                plan: str, days: int, overrides: dict[str, int] | None = None, now: int | None = None) -> str:
    if plan not in PLANS:
        raise ValueError(f"plan desconocido: {plan}")
    now = int(time.time()) if now is None else now
    claims = {
        "iss": ISSUER, "aud": AUDIENCE, "sub": customer_id, "lid": str(uuid.uuid4()),
        "name": customer, "plan": plan, "iat": now, "exp": now + days * 86_400,
        "lim": {**PLANS[plan], **(overrides or {})}, "mid": mid,
    }
    return jwt.encode(claims, load_pem_private_key(private_pem, None), algorithm="EdDSA")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", type=Path, required=True)
    ap.add_argument("--machine-code", required=True)
    ap.add_argument("--customer", required=True)
    ap.add_argument("--customer-id", required=True)
    ap.add_argument("--plan", choices=sorted(PLANS), required=True)
    ap.add_argument("--days", type=int, default=365)
    ap.add_argument("--limit", action="append", default=[], metavar="CLAVE=N")
    a = ap.parse_args()
    overrides = {k: int(v) for k, v in (x.split("=", 1) for x in a.limit)}
    token = build_token(a.key.read_bytes(), mid=decode_machine_code(a.machine_code), customer=a.customer,
                        customer_id=a.customer_id, plan=a.plan, days=a.days, overrides=overrides)
    sys.stdout.write(token + "\n")
    sys.stderr.write(f"licencia {a.plan} para {a.customer} ({a.customer_id}), {a.days} días\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
