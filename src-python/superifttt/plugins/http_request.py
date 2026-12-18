from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import requests

from superifttt.plugin_base import ActionPlugin, ExecutionContext, Permission, PluginManifest, Result

MAX_BODY_BYTES = 5 * 1024 * 1024
MAX_TEXT_OUT = 64 * 1024


class HttpRequestPlugin(ActionPlugin):
    manifest = PluginManifest(
        id="http_request",
        version="1.0.0",
        name={"es": "Petición HTTP", "en": "HTTP request"},
        description={"es": "Llama a una URL (API, webhook saliente).", "en": "Calls a URL."},
        permissions=frozenset({Permission.NET_HTTP}),
        default_timeout_s=30,
        max_timeout_s=300,
        params_schema={
            "type": "object",
            "required": ["method", "url"],
            "additionalProperties": False,
            "properties": {
                "method": {"enum": ["GET", "POST", "PUT", "PATCH", "DELETE"], "title": "Método", "default": "GET"},
                "url": {"type": "string", "title": "URL", "pattern": "^https?://", "maxLength": 2048,
                        "x-template": "path-only"},
                "headers": {"type": "object", "additionalProperties": {"type": "string"}, "maxProperties": 30,
                            "title": "Cabeceras"},
                "json_body": {"title": "Cuerpo JSON"},
                "text_body": {"type": "string", "maxLength": 1048576, "title": "Cuerpo de texto", "x-multiline": True},
                "bearer_token": {"type": "string", "x-secret": True, "title": "Token (secreto)"},
            },
        },
        output_schema={"type": "object", "properties": {"status": {"type": "integer"}, "text": {"type": "string"},
                                                         "json": {}}},
    )

    def execute(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        ctx.require(Permission.NET_HTTP)
        headers = dict(params.get("headers") or {})
        if token := ctx.secrets.get("bearer_token"):
            headers["Authorization"] = f"Bearer {token}"
        try:
            with requests.request(
                params["method"], params["url"], headers=headers,
                json=params.get("json_body"), data=params.get("text_body"),
                timeout=(min(10.0, ctx.remaining_s()), ctx.remaining_s()),
                stream=True, allow_redirects=True,
            ) as resp:
                body = bytearray()
                for chunk in resp.iter_content(65536):
                    ctx.check_cancelled()
                    body += chunk
                    if len(body) > MAX_BODY_BYTES:
                        return Result.failure("respuesta mayor de 5 MB", code="HTTP_TOO_LARGE")
                text = body.decode(resp.encoding or "utf-8", errors="replace")
                out: dict[str, Any] = {"status": resp.status_code, "text": text[:MAX_TEXT_OUT]}
                if "json" in resp.headers.get("Content-Type", ""):
                    try:
                        out["json"] = json.loads(text)
                    except ValueError:
                        pass
        except (requests.ConnectionError, requests.Timeout) as e:
            return Result.failure(f"red: {type(e).__name__}", code="HTTP_NETWORK", retryable=True)

        if resp.status_code == 429 or resp.status_code >= 500:
            return Result.failure(f"HTTP {resp.status_code}", code="HTTP_RETRYABLE", retryable=True)
        if resp.status_code >= 400:
            return Result.failure(f"HTTP {resp.status_code}", code="HTTP_CLIENT_ERROR")
        return Result.success(out)
