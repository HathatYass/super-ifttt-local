"""Redacción automática de secretos en logs, historial y mensajes JSON-RPC.

Dos mecanismos:
  1. Valores: todo secreto resuelto se registra aquí y se sustituye por MASK
     allí donde aparezca (mensajes, datos, salidas de pasos).
  2. Claves: en estructuras, los valores de claves sensibles (password, token…)
     se enmascaran aunque el valor no esté registrado.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import threading
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, quote_plus

MASK = "[REDACTADO]"
MIN_SECRET_LEN = 4
SENSITIVE_KEY_RE = re.compile(r"(pass(word)?|secret|token|api[_-]?key|authorization|cookie)", re.I)


class Redactor:
    def __init__(self) -> None:
        self._values: set[str] = set()
        self._pattern: re.Pattern[str] | None = None
        self._lock = threading.Lock()

    def register(self, value: str) -> None:
        if not isinstance(value, str) or len(value) < MIN_SECRET_LEN:
            return
        with self._lock:
            if value in self._values:
                return
            # Formas en que el valor puede aparecer en un error o una respuesta HTTP:
            # tal cual, en URL, en base64 (Basic auth) y escapado dentro de JSON.
            b = value.encode()
            forms = {value, quote(value, safe=""), quote_plus(value), json.dumps(value)[1:-1],
                     base64.b64encode(b).decode().rstrip("=")}
            self._values.update(f for f in forms if len(f) >= MIN_SECRET_LEN)
            # Más largos primero: evita dejar restos de un secreto que contiene a otro.
            alts = sorted(self._values, key=len, reverse=True)
            self._pattern = re.compile("|".join(re.escape(v) for v in alts))

    def redact(self, text: str) -> str:
        pattern = self._pattern
        if pattern is None or not text:
            return text
        return pattern.sub(MASK, text)

    def redact_obj(self, obj: Any, _depth: int = 0) -> Any:
        if _depth > 32:
            return MASK
        if isinstance(obj, str):
            return self.redact(obj)
        if isinstance(obj, Mapping):
            return {
                k: (MASK if isinstance(k, str) and SENSITIVE_KEY_RE.search(k) and v not in (None, "")
                    else self.redact_obj(v, _depth + 1))
                for k, v in obj.items()
            }
        if isinstance(obj, (list, tuple)):
            return [self.redact_obj(v, _depth + 1) for v in obj]
        return obj


class RedactionFilter(logging.Filter):
    """Se instala en CADA handler (los filtros de logger no se heredan)."""

    def __init__(self, redactor: Redactor) -> None:
        super().__init__()
        self._r = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self._r.redact(record.getMessage())
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = self._r.redact(record.exc_text)
        data = getattr(record, "data", None)
        if data is not None:
            record.data = self._r.redact_obj(data)
        return True
