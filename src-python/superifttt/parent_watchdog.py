"""Watchdog: el motor no puede sobrevivir a Tauri.

Tres señales independientes de que el padre ha muerto o está colgado:
  1. EOF en stdin (lo detecta RpcTransport).
  2. El PID padre ya no existe. En Windows se abre un HANDLE al proceso al
     arrancar y se espera sobre él: inmune a reutilización de PID.
  3. No llega `system.ping` en HEARTBEAT_TIMEOUT_S (Rust hace ping cada 5 s).

Al dispararse pide cierre ordenado y arma un temporizador duro (os._exit)
por si el cierre ordenado se cuelga.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections.abc import Callable

log = logging.getLogger("superifttt.watchdog")

POLL_INTERVAL_S = 2.0
HEARTBEAT_TIMEOUT_S = 30.0
HARD_EXIT_AFTER_S = 8.0
EXIT_PARENT_GONE = 3


class _ParentProbe:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self._handle = None
        if sys.platform == "win32":
            import ctypes

            synchronize = 0x00100000
            self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._handle = self._k32.OpenProcess(synchronize, False, pid)

    def alive(self) -> bool:
        if sys.platform == "win32":
            if not self._handle:
                return False
            wait_timeout = 0x00000102
            return self._k32.WaitForSingleObject(self._handle, 0) == wait_timeout
        # POSIX: si nos han re-parentado, el padre murió.
        return os.getppid() == self.pid


class ParentWatchdog(threading.Thread):
    def __init__(self, parent_pid: int, on_parent_lost: Callable[[str], None]) -> None:
        super().__init__(name="parent-watchdog", daemon=True)
        self._probe = _ParentProbe(parent_pid)
        self._on_parent_lost = on_parent_lost
        self._last_beat = time.monotonic()
        self._stop = threading.Event()

    def beat(self) -> None:
        self._last_beat = time.monotonic()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        while not self._stop.wait(POLL_INTERVAL_S):
            if not self._probe.alive():
                self._trip("parent_exited")
                return
            if time.monotonic() - self._last_beat > HEARTBEAT_TIMEOUT_S:
                self._trip("heartbeat_timeout")
                return

    def _trip(self, reason: str) -> None:
        log.error("watchdog: %s — cerrando el motor", reason)
        hard = threading.Timer(HARD_EXIT_AFTER_S, os._exit, args=(EXIT_PARENT_GONE,))
        hard.daemon = True
        hard.start()
        self._on_parent_lost(reason)
