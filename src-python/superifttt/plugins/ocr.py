"""OCR con Tesseract como SUBPROCESO (decisión cerrada: no embebido en Nuitka).

Instalado por Inno Setup en {app}\\tesseract\\ con tessdata spa + eng.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from superifttt.plugin_base import ActionPlugin, ExecutionContext, Permission, PluginManifest, Result

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}
# SUPUESTO S-11: PDF escaneado → v1 (requiere rasterizar con pdftoppm/pdfium antes de Tesseract).


class OcrPlugin(ActionPlugin):
    manifest = PluginManifest(
        id="ocr",
        version="1.0.0",
        name={"es": "Leer texto de imagen (OCR)", "en": "Read text from image (OCR)"},
        description={"es": "Extrae texto con Tesseract (español/inglés).", "en": "Extracts text."},
        permissions=frozenset({Permission.FS_READ, Permission.PROC_EXEC}),
        default_timeout_s=120,
        max_timeout_s=600,
        params_schema={
            "type": "object",
            "required": ["image_path"],
            "additionalProperties": False,
            "properties": {
                "image_path": {"type": "string", "minLength": 3, "title": "Imagen", "x-widget": "file"},
                "lang": {"enum": ["spa", "eng", "spa+eng"], "default": "spa", "title": "Idioma",
                         "x-enum-labels": {"spa": "Español", "eng": "Inglés", "spa+eng": "Español e inglés"}},
                "psm": {"type": "integer", "minimum": 0, "maximum": 13, "default": 3, "title": "Modo de página"},
            },
        },
        output_schema={"type": "object", "properties": {"text": {"type": "string"}, "chars": {"type": "integer"}}},
    )

    def execute(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        ctx.require(Permission.FS_READ, Permission.PROC_EXEC)
        image = Path(params["image_path"])
        if image.suffix.lower() not in IMAGE_EXTS:
            return Result.failure(f"formato no soportado: {image.suffix}", code="OCR_FORMAT")
        if not image.is_file():
            return Result.failure("la imagen no existe", code="OCR_NOT_FOUND")

        exe = ctx.services.tesseract_exe()
        env = {**os.environ, "TESSDATA_PREFIX": str(exe.parent / "tessdata")}
        try:
            proc = subprocess.run(  # noqa: S603 — ejecutable fijo, argumentos en lista
                [str(exe), str(image), "stdout", "-l", params.get("lang", "spa"),
                 "--psm", str(params.get("psm", 3))],
                capture_output=True, timeout=max(1.0, ctx.remaining_s()), env=env,
                creationflags=_NO_WINDOW, stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            return Result.failure("Tesseract superó el tiempo", code="OCR_TIMEOUT", retryable=True)
        except FileNotFoundError:
            return Result.failure("Tesseract no está instalado", code="OCR_MISSING")
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace")[-500:]
            return Result.failure(f"Tesseract terminó con {proc.returncode}: {err}", code="OCR_FAILED")
        text = proc.stdout.decode("utf-8", errors="replace").strip()
        return Result.success({"text": text, "chars": len(text)})
