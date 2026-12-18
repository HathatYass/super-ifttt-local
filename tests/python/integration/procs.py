"""Motor como PROCESO real hablando JSON-RPC por stdio, y servidor HTTP local."""
from __future__ import annotations

import http.server
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

SRC = Path(__file__).resolve().parents[3] / "src-python"


class Engine:
    def __init__(self, data_dir: Path, parent_pid: int | None = None, extra_env: dict[str, str] | None = None,
                 popen_prefix: list[str] | None = None) -> None:
        env = {**os.environ, "SUPERIFTTT_SECRETS": "memory", "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1",
               "PYTHONPATH": str(SRC), **(extra_env or {})}
        cmd = [sys.executable, "-m", "superifttt", "--parent-pid", str(parent_pid or os.getpid()),
               "--data-dir", str(data_dir), "--resources-dir", str(data_dir)]
        self.p = subprocess.Popen((popen_prefix or []) + cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, env=env)
        self.raw_lines: list[bytes] = []
        self.msgs: list[dict[str, Any]] = []
        self._next = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.p.stdout
        for line in self.p.stdout:
            self.raw_lines.append(line)
            self.msgs.append(json.loads(line))  # si stdout lleva algo no-JSON, revienta aquí

    def send_raw(self, data: bytes) -> None:
        assert self.p.stdin
        self.p.stdin.write(data)
        self.p.stdin.flush()

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 10) -> dict[str, Any]:
        self._next += 1
        i = self._next
        req = {"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}
        self.send_raw((json.dumps(req) + "\n").encode())
        return self.wait_for(lambda m: m.get("id") == i, timeout)

    def wait_for(self, pred, timeout: float = 15) -> dict[str, Any]:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for m in list(self.msgs):
                if pred(m):
                    return m
            if self.p.poll() is not None and not any(pred(m) for m in self.msgs):
                raise AssertionError(f"el motor salió con {self.p.returncode}: {self.stderr()[-800:]}")
            time.sleep(0.02)
        raise TimeoutError

    def ready(self) -> dict[str, Any]:
        return self.wait_for(lambda m: m.get("method") == "engine.ready")["params"]

    def stderr(self) -> str:
        if self.p.poll() is None:
            return ""
        assert self.p.stderr
        return self.p.stderr.read().decode(errors="replace")

    def close(self) -> None:
        if self.p.poll() is None:
            self.p.kill()
            self.p.wait(5)


class EchoServer:
    """HTTP local: devuelve la cabecera Authorization; /flaky da 503 la primera vez."""

    def __init__(self) -> None:
        self.hits: list[str] = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                outer.hits.append(self.path)
                if self.path == "/flaky" and outer.hits.count("/flaky") == 1:
                    self.send_response(503)
                    self.end_headers()
                    return
                body = json.dumps({"auth": self.headers.get("Authorization"), "path": self.path}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a: Any) -> None:
                pass

        self.srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
