"""U-31..U-38: manifiesto de plugin (contrato v1 = v2), registro y scheduler."""
import asyncio
import time
from pathlib import Path

import pytest
from superifttt.plugin_base import ParamsValidationError, Permission, PluginManifest
from superifttt.plugin_registry import PluginRegistry
from superifttt.plugins import BUILTIN_PLUGINS
from superifttt.scheduler import Scheduler, TriggerEvent, normalize_accelerator

BASE = dict(id="mi_plugin", version="1.2.3", name={"es": "x"}, description={"es": "x"},
            permissions=frozenset({Permission.NET_HTTP}), params_schema={"type": "object", "properties": {}})


@pytest.mark.parametrize("bad", [
    {"id": "Mal-ID"}, {"version": "1.0"}, {"api_version": 2}, {"name": {"en": "x"}},
    {"params_schema": {"type": "array"}}, {"default_timeout_s": 900, "max_timeout_s": 600},
    {"params_schema": {"type": "object", "properties": {"p": {"type": "integer", "x-secret": True}}}},
])
def test_manifest_rejects(bad):
    with pytest.raises(ValueError):
        PluginManifest(**{**BASE, **bad})


@pytest.mark.parametrize("cls", BUILTIN_PLUGINS)
def test_builtin_manifests_roundtrip_like_v2_zip(cls):
    """El cargador v2 leerá manifest.json con from_dict: los internos deben sobrevivir el viaje."""
    d = cls.manifest.to_dict()
    d["permissions"] = list(d["permissions"])
    assert PluginManifest.from_dict(d) == cls.manifest


def test_from_dict_rejects_unknown_keys():
    d = PluginManifest(**BASE).to_dict()
    with pytest.raises(ValueError, match="desconocidas"):
        PluginManifest.from_dict({**d, "sandbox": False})


def test_registry_rejects_duplicates_and_undeclared_grants():
    reg = PluginRegistry.builtin()
    cls = BUILTIN_PLUGINS[0]
    with pytest.raises(ValueError):
        reg.register(cls(), source="external", granted=cls.manifest.permissions)
    with pytest.raises(ValueError, match="no declarados"):
        PluginRegistry().register(cls(), source="external", granted=frozenset(Permission))


def test_params_validation_lists_paths():
    from superifttt.plugins.ocr import OcrPlugin
    with pytest.raises(ParamsValidationError) as e:
        OcrPlugin().validate_params({"lang": "fra"})
    assert any("image_path" in m for m in e.value.errors) and any(m.startswith("lang") for m in e.value.errors)


@pytest.mark.parametrize(("raw", "norm"), [
    ("Alt+Ctrl+F", "ctrl+alt+f"), ("CommandOrControl+Shift+1", "ctrl+shift+1"), ("win+k", "super+k"),
])
def test_accelerator_normalization(raw, norm):
    assert normalize_accelerator(raw) == norm


@pytest.mark.parametrize("bad", ["F", "ctrl+alt", "ctrl+a+b"])
def test_accelerator_invalid(bad):
    with pytest.raises(ValueError):
        normalize_accelerator(bad)


class Fired:
    def __init__(self):
        self.events: list[tuple[str, TriggerEvent]] = []

    async def __call__(self, rid, ev):
        self.events.append((rid, ev))


async def test_hotkey_routing_and_removal():
    fired = Fired()
    s = Scheduler(fired)
    await s.start([("r1", "hotkey", {"accelerator": "Ctrl+Alt+F"}), ("r2", "hotkey", {"accelerator": "ctrl+alt+f"}),
                   ("r3", "manual", {})])
    assert s.hotkey_accelerators() == ["ctrl+alt+f"]
    assert await s.fire_hotkey("Alt+Ctrl+F") == 2
    await s.remove("r1")
    await s.remove("r2")
    assert s.hotkey_accelerators() == []
    await s.stop()


async def test_interval_fires(monkeypatch):
    import superifttt.scheduler as sch
    monkeypatch.setattr(sch, "MIN_INTERVAL_S", 1)
    fired = Fired()
    s = Scheduler(fired)
    await s.start([("r1", "interval", {"seconds": 1})])
    await asyncio.sleep(2.3)
    await s.stop()
    assert len(fired.events) == 2 and fired.events[0][1].type == "interval"


async def test_file_watch_debounces(tmp_path: Path):
    fired = Fired()
    s = Scheduler(fired)
    await s.start([("r1", "file_watch", {"path": str(tmp_path), "events": ["created", "modified"]})])
    await asyncio.sleep(0.3)
    f = tmp_path / "factura.pdf"
    for i in range(5):  # escrituras rápidas = un único disparo
        f.write_text(str(i))
        time.sleep(0.02)
    for _ in range(60):
        await asyncio.sleep(0.1)
        if fired.events:
            await asyncio.sleep(1.5)
            break
    await s.stop()
    paths = [e.payload["file"]["path"] for _, e in fired.events]
    assert paths.count(str(f)) == 1, paths
