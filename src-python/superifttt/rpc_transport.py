"""JSON-RPC 2.0 sobre stdin/stdout. NDJSON: un mensaje por línea, UTF-8.

- Un hilo lector bloqueante lee stdin (en Windows, asyncio no lee pipes de
  stdin de forma fiable) y entrega cada línea al event loop.
- Las escrituras a stdout van serializadas con un lock: se puede notificar
  desde cualquier hilo (p. ej. el bombeo de logs).
- TODO lo que sale se pasa por el Redactor: defensa en profundidad contra
  fugas de secretos aunque un handler se equivoque.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
from collections.abc import Awaitable, Callable
from typing import Any, BinaryIO

log = logging.getLogger("superifttt.rpc")

MAX_LINE_BYTES = 4 * 1024 * 1024

# Códigos estándar JSON-RPC
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
# Códigos de aplicación (-32000 … -32099). Espejo en commands.rs.
APP_VALIDATION = -32001
APP_NOT_FOUND = -32004
APP_CONFLICT = -32009
APP_LICENSE_LIMIT = -32010
APP_READ_ONLY = -32011


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def claim_stdout() -> BinaryIO:
    """Reserva el stdout real para el protocolo y apunta el fd 1 a stderr.

    Tras esto, un print() perdido, una extensión C o un subproceso que herede
    el fd 1 escriben en stderr y no pueden corromper el canal JSON-RPC.
    """
    rpc_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return os.fdopen(rpc_fd, "wb", buffering=0)


RequestHandler = Callable[[str, dict[str, Any]], Awaitable[Any]]


class RpcTransport:
    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        out: BinaryIO,
        on_request: RequestHandler,
        on_eof: Callable[[], None],
        redact: Callable[[Any], Any],
    ) -> None:
        self._loop = loop
        self._out = out
        self._on_request = on_request
        self._on_eof = on_eof
        self._redact = redact
        self._write_lock = threading.Lock()
        self._tasks: set[asyncio.Task[None]] = set()

    # ---------------------------------------------------------------- lectura
    def start_reader(self) -> None:
        threading.Thread(target=self._reader, name="rpc-stdin", daemon=True).start()

    def _reader(self) -> None:
        stdin = sys.stdin.buffer
        while True:
            line = stdin.readline(MAX_LINE_BYTES + 1)
            if not line:
                self._loop.call_soon_threadsafe(self._on_eof)
                return
            if len(line) > MAX_LINE_BYTES and not line.endswith(b"\n"):
                # Descartar el resto de la línea gigante
                while (chunk := stdin.readline(MAX_LINE_BYTES)) and not chunk.endswith(b"\n"):
                    pass
                self._send_error(None, INVALID_REQUEST, "mensaje demasiado grande")
                continue
            self._loop.call_soon_threadsafe(self._dispatch_line, line)

    def _dispatch_line(self, line: bytes) -> None:
        try:
            msg = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._send_error(None, PARSE_ERROR, "JSON inválido")
            return
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            self._send_error(msg.get("id") if isinstance(msg, dict) else None, INVALID_REQUEST, "petición inválida")
            return
        task = self._loop.create_task(self._handle(msg))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _handle(self, msg: dict[str, Any]) -> None:
        req_id = msg.get("id")
        params = msg.get("params", {})
        if params is None:
            params = {}
        try:
            if not isinstance(params, dict):
                raise RpcError(INVALID_PARAMS, "params debe ser un objeto")
            result = await self._on_request(msg["method"], params)
            if req_id is not None:
                self._send({"jsonrpc": "2.0", "id": req_id, "result": result})
        except RpcError as e:
            self._send_error(req_id, e.code, e.message, e.data)
        except Exception:
            log.exception("error no controlado en %s", msg["method"])
            # Sin detalles internos hacia la UI: están en el log del motor.
            self._send_error(req_id, INTERNAL_ERROR, "error interno del motor")

    # -------------------------------------------------------------- escritura
    def notify(self, method: str, params: dict[str, Any]) -> None:
        """Notificación motor → Rust. Thread-safe."""
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _send_error(self, req_id: Any, code: int, message: str, data: Any = None) -> None:
        err: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        self._send({"jsonrpc": "2.0", "id": req_id, "error": err})

    def _send(self, obj: dict[str, Any]) -> None:
        data = json.dumps(self._redact(obj), ensure_ascii=False, separators=(",", ":"), default=str)
        payload = data.encode("utf-8") + b"\n"  # json.dumps nunca emite \n literal
        with self._write_lock:
            try:
                self._out.write(payload)
            except (BrokenPipeError, OSError):
                # El padre cerró el pipe: el watchdog/EOF gestionan el cierre.
                pass
