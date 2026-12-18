"""Registro de plugins.

v1: PluginRegistry.builtin() — lista explícita BUILTIN_PLUGINS (Nuitka ve los
    imports estáticos; no hay descubrimiento de archivos sueltos).
v2: superifttt/plugin_loader_zip.py → ZipPluginLoader verifica firma Ed25519 y
    manifiesto y llama a register(..., source="external", granted=<aprobados>).
    Este archivo no cambia.
"""

from __future__ import annotations

from superifttt.plugin_base import ActionPlugin, Permission, PluginManifest


class PluginRegistry:
    def __init__(self) -> None:
        self._plugins: dict[str, ActionPlugin] = {}
        self._granted: dict[str, frozenset[Permission]] = {}
        self._source: dict[str, str] = {}

    @classmethod
    def builtin(cls) -> PluginRegistry:
        from superifttt.plugins import BUILTIN_PLUGINS

        reg = cls()
        for plugin_cls in BUILTIN_PLUGINS:
            reg.register(plugin_cls(), source="builtin", granted=plugin_cls.manifest.permissions)
        return reg

    def register(self, plugin: ActionPlugin, *, source: str, granted: frozenset[Permission]) -> None:
        pid = plugin.manifest.id
        if pid in self._plugins:
            raise ValueError(f"plugin duplicado: {pid}")
        extra = granted - plugin.manifest.permissions
        if extra:
            raise ValueError(f"{pid}: permisos concedidos no declarados {sorted(p.value for p in extra)}")
        self._plugins[pid] = plugin
        self._granted[pid] = granted
        self._source[pid] = source

    def get(self, plugin_id: str) -> ActionPlugin:
        return self._plugins[plugin_id]  # KeyError si no existe

    def granted(self, plugin_id: str) -> frozenset[Permission]:
        return self._granted.get(plugin_id, frozenset())

    def manifests(self) -> list[PluginManifest]:
        return [p.manifest for p in self._plugins.values()]
