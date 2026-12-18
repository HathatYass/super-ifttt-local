"""Notificación de Windows (toast). El motor no la muestra: envía `ui.notify` a la
capa Rust, que usa tauri-plugin-notification con el AppUserModelID del instalador
(así el toast sale con el nombre y el icono de Super IFTTT, no «PowerShell»)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from superifttt.plugin_base import ActionPlugin, ExecutionContext, Permission, PluginManifest, Result

# Límites de un toast de Windows (más texto se corta sin aviso): se recorta aquí
# para que el historial muestre exactamente lo que vio el usuario.
MAX_TITLE = 64
MAX_BODY = 256


def _clip(text: str, n: int) -> str:
    text = " ".join(str(text).split())  # sin saltos de línea ni espacios repetidos
    return text if len(text) <= n else text[: n - 1] + "…"


class NotifyPlugin(ActionPlugin):
    manifest = PluginManifest(
        id="notify",
        version="1.0.0",
        name={"es": "Mostrar notificación", "en": "Show notification"},
        description={"es": "Muestra un aviso de Windows en la esquina de la pantalla.",
                     "en": "Shows a Windows notification."},
        permissions=frozenset({Permission.UI_NOTIFY}),
        default_timeout_s=10,
        max_timeout_s=30,
        params_schema={
            "type": "object",
            "required": ["title"],
            "additionalProperties": False,
            "properties": {
                "title": {"type": "string", "title": "Título", "minLength": 1, "maxLength": 500},
                "body": {"type": "string", "title": "Texto", "maxLength": 4000, "x-multiline": True},
            },
        },
        output_schema={"type": "object", "properties": {"title": {"type": "string"}, "body": {"type": "string"}}},
    )

    def execute(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        title = _clip(params["title"], MAX_TITLE)
        body = _clip(params.get("body") or "", MAX_BODY)
        if not title:
            return Result.failure("el título está vacío", code="NOTIFY_EMPTY")
        ctx.notify(title, body)  # exige ui.notify
        return Result.success({"title": title, "body": body})

    def test(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        return self.execute(ctx, params)
