"""Genera src/lib/api/mock-plugins.json a partir de los manifiestos REALES del motor.

El modo mock de la UI (pnpm dev:mock, capturas, pruebas UI) usa así exactamente
los mismos formularios que verá el usuario. tests/python/unit/test_plugins.py
falla si este archivo queda desactualizado.

    python scripts/gen_mock_plugins.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src" / "lib" / "api" / "mock-plugins.json"
sys.path.insert(0, str(ROOT / "src-python"))


def render() -> str:
    from superifttt.plugin_registry import PluginRegistry

    plugins = [{"id": m.id, "version": m.version, "source": "builtin", "enabled": True, "manifest": m.to_dict()}
               for m in PluginRegistry.builtin().manifests()]
    return json.dumps(plugins, ensure_ascii=False, indent=1) + "\n"


if __name__ == "__main__":
    OUT.write_text(render(), encoding="utf-8")
    print(f"escrito {OUT.relative_to(ROOT)}")  # noqa: T201 — script de línea de órdenes
