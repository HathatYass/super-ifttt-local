"""Fixtures de integración."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from procs import EchoServer, Engine  # noqa: E402


@pytest.fixture
def engine(tmp_path: Path):
    e = Engine(tmp_path)
    e.ready()
    yield e
    e.close()


@pytest.fixture
def echo_server():
    s = EchoServer()
    yield s
    s.srv.shutdown()
