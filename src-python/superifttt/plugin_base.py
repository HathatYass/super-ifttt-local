"""Contrato de plugins de acción. IDÉNTICO en v1 (internos) y v2 (externos .zip).

v1: los plugins son clases de `superifttt.plugins`, compiladas con Nuitka y
    registradas por PluginRegistry.builtin().
v2: un .zip firmado contiene `manifest.json` (mismo esquema que
    PluginManifest.to_dict()) + `plugin.py` con `class Plugin(ActionPlugin)`.
    El cargador v2 SOLO añade: verificación de firma Ed25519, comparación
    manifest.json == Plugin.manifest y aprobación de permisos por el usuario.

Contrato:  execute(ctx: ExecutionContext, params: dict) -> Result
  - síncrono; se ejecuta en un hilo del pool del motor;
  - recibe params YA renderizados y validados contra manifest.params_schema;
  - los campos marcados "x-secret" NO llegan en params: llegan resueltos en
    ctx.secrets[<campo>]. El plugin nunca ve la referencia secret://;
  - debe respetar ctx.remaining_s() y consultar ctx.check_cancelled() en bucles;
  - devuelve Result; una excepción se convierte en Result.failure.

AVISO (decisión explícita): los permisos del manifiesto se aplican en la API
de ctx (ctx.require / servicios), NO son un sandbox. En v1 todo el código es
nuestro. En v2 los plugins externos se ejecutarán en un proceso hijo con el
MISMO contrato (ctx serializable) — ver docs/DISENO_1-4.md, supuesto S-12.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, ClassVar, Protocol

from jsonschema import Draft202012Validator

API_VERSION = 1

_ID_RE = re.compile(r"^[a-z][a-z0-9_]{2,40}$")
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")


class Permission(StrEnum):
    FS_READ = "fs.read"
    FS_WRITE = "fs.write"
    NET_HTTP = "net.http"
    NET_SMTP = "net.smtp"
    PROC_EXEC = "proc.exec"
    DB_SQLITE = "db.sqlite"
    UI_NOTIFY = "ui.notify"
    SCREEN_CAPTURE = "screen.capture"


class PluginError(Exception):
    pass


class PermissionDenied(PluginError):
    pass


class PluginCancelled(PluginError):
    pass


class ParamsValidationError(PluginError):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


# ─────────────────────────────── manifiesto ───────────────────────────────


@dataclass(frozen=True)
class PluginManifest:
    id: str
    version: str
    name: Mapping[str, str]  # {"es": "...", "en": "..."}
    description: Mapping[str, str]
    permissions: frozenset[Permission]
    params_schema: Mapping[str, Any]  # JSON Schema 2020-12; secretos con "x-secret": true
    output_schema: Mapping[str, Any] = field(default_factory=dict)
    api_version: int = API_VERSION
    default_timeout_s: int = 60
    max_timeout_s: int = 600
    retry_on_exception: bool = False
    destructive: bool = False  # la UI pide confirmación al guardar una regla que lo use

    def __post_init__(self) -> None:
        if not _ID_RE.match(self.id):
            raise ValueError(f"manifest.id inválido: {self.id!r}")
        if not _SEMVER_RE.match(self.version):
            raise ValueError(f"manifest.version no es semver: {self.version!r}")
        if self.api_version != API_VERSION:
            raise ValueError(f"api_version {self.api_version} no soportada (motor: {API_VERSION})")
        if not (1 <= self.default_timeout_s <= self.max_timeout_s <= 3600):
            raise ValueError("timeouts fuera de rango")
        if "es" not in self.name:
            raise ValueError("manifest.name requiere al menos 'es'")
        if self.params_schema.get("type") != "object":
            raise ValueError("params_schema debe ser type=object")
        Draft202012Validator.check_schema(dict(self.params_schema))
        for fname in self.secret_fields():
            if self.params_schema["properties"][fname].get("type") != "string":
                raise ValueError(f"campo secreto {fname} debe ser string")

    def secret_fields(self) -> tuple[str, ...]:
        props = self.params_schema.get("properties", {})
        return tuple(k for k, s in props.items() if isinstance(s, Mapping) and s.get("x-secret"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "api_version": self.api_version,
            "name": dict(self.name),
            "description": dict(self.description),
            "permissions": sorted(p.value for p in self.permissions),
            "params_schema": self.params_schema,
            "output_schema": self.output_schema,
            "default_timeout_s": self.default_timeout_s,
            "max_timeout_s": self.max_timeout_s,
            "retry_on_exception": self.retry_on_exception,
            "destructive": self.destructive,
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> PluginManifest:
        """Usado por el cargador v2 (manifest.json). Claves desconocidas = error."""
        allowed = set(cls.__dataclass_fields__)
        unknown = set(d) - allowed
        if unknown:
            raise ValueError(f"claves desconocidas en manifest: {sorted(unknown)}")
        data = dict(d)
        data["permissions"] = frozenset(Permission(p) for p in d.get("permissions", []))
        return cls(**data)


# ─────────────────────────────── resultado ───────────────────────────────


@dataclass(frozen=True)
class Result:
    ok: bool
    output: Mapping[str, Any] = field(default_factory=dict)
    error: str | None = None
    error_code: str | None = None
    retryable: bool = False

    @classmethod
    def success(cls, output: Mapping[str, Any] | None = None) -> Result:
        return cls(ok=True, output=dict(output or {}))

    @classmethod
    def failure(cls, error: str, *, code: str = "PLUGIN_ERROR", retryable: bool = False) -> Result:
        return cls(ok=False, error=error, error_code=code, retryable=retryable)


# ─────────────────────────────── contexto ───────────────────────────────


class PluginServices(Protocol):
    """Servicios del host que un plugin puede pedir (a través de ctx)."""

    data_dir: Path
    resources_dir: Path

    def notify(self, title: str, body: str) -> None: ...
    def tesseract_exe(self) -> Path: ...
    def python_exe(self) -> Path | None: ...  # python_path de config.yaml (run_script .py), o None


@dataclass(frozen=True)
class ExecutionContext:
    rule_id: str
    execution_id: int
    step_key: str
    attempt: int
    trigger: Mapping[str, Any]  # payload del disparador (solo lectura)
    steps: Mapping[str, Any]  # salidas de pasos anteriores: steps["a1"]["output"]
    secrets: Mapping[str, str]  # valores YA resueltos, indexados por nombre de campo
    log: logging.LoggerAdapter[logging.Logger]
    cancel_event: threading.Event
    deadline: float  # time.monotonic()
    permissions: frozenset[Permission]
    services: PluginServices
    _mark_sensitive: Callable[[str], None]

    def remaining_s(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set() or self.remaining_s() <= 0:
            raise PluginCancelled("ejecución cancelada o tiempo agotado")

    def require(self, *perms: Permission) -> None:
        missing = [p for p in perms if p not in self.permissions]
        if missing:
            raise PermissionDenied(f"permisos no concedidos: {[p.value for p in missing]}")

    def mark_sensitive(self, value: str) -> None:
        """Registrar valores derivados de secretos (p. ej. base64(user:pass))
        para que el redactor también los oculte en logs."""
        self._mark_sensitive(value)

    def notify(self, title: str, body: str) -> None:
        self.require(Permission.UI_NOTIFY)
        self.services.notify(title, body)


# ─────────────────────────────── plugin ───────────────────────────────


class ActionPlugin(ABC):
    manifest: ClassVar[PluginManifest]

    def __init__(self) -> None:
        self._validator = Draft202012Validator(dict(self.manifest.params_schema))

    def validate_params(self, params: Mapping[str, Any]) -> None:
        errors = sorted(self._validator.iter_errors(dict(params)), key=lambda e: list(e.path))
        if errors:
            raise ParamsValidationError(
                [f"{'/'.join(map(str, e.path)) or '(raíz)'}: {e.message}" for e in errors]
            )

    @abstractmethod
    def execute(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result: ...

    def test(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        """Botón «Probar» del editor. Por defecto ejecuta en seco: nada."""
        return Result.success({"tested": False})
