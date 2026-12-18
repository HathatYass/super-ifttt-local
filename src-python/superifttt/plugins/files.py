"""Archivos: copiar, mover, renombrar, borrar (a la Papelera), listar y comprobar.

Decisiones:
- Borrar en Windows envía a la Papelera de reciclaje por defecto (se puede deshacer).
  Borrado permanente solo si la regla lo pide (`to_recycle_bin: false`).
- Conflictos de nombre: `on_conflict` = error | replace | rename («factura (2).pdf»).
- Archivo bloqueado por otro programa (Excel, el antivirus, un escáner que aún
  escribe) → error reintentable FILES_LOCKED: los reintentos de la regla lo resuelven.
- Todas las rutas pasan por check_path (sin rutas internas de la app ni del sistema).
"""

from __future__ import annotations

import ctypes
import fnmatch
import os
import shutil
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from superifttt.plugin_base import ActionPlugin, ExecutionContext, Permission, PluginManifest, Result
from superifttt.plugins._common import IS_WINDOWS, UnsafePath, check_path

MAX_LIST = 1000
OPERATIONS = ["copy", "move", "rename", "delete", "list", "exists"]


def _stat_out(p: Path) -> dict[str, Any]:
    st = p.stat()
    return {
        "path": str(p), "name": p.name, "folder": str(p.parent), "extension": p.suffix.lower(),
        "size": st.st_size, "is_dir": p.is_dir(),
        "modified": datetime.fromtimestamp(st.st_mtime, UTC).isoformat(timespec="seconds"),
    }


def _free_name(target: Path) -> Path:
    """«informe.pdf» → «informe (2).pdf», «informe (3).pdf»… (como el Explorador)."""
    stem, suffix = target.stem, target.suffix
    for n in range(2, 10_000):
        cand = target.with_name(f"{stem} ({n}){suffix}")
        if not cand.exists():
            return cand
    raise FileExistsError(str(target))


def _recycle(path: Path) -> None:
    """SHFileOperationW con FOF_ALLOWUNDO: va a la Papelera, sin diálogos."""

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [  # noqa: RUF012 — estructura ctypes
            ("hwnd", ctypes.c_void_p), ("wFunc", ctypes.c_uint), ("pFrom", ctypes.c_wchar_p),
            ("pTo", ctypes.c_wchar_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", ctypes.c_int),
            ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_wchar_p),
        ]

    fo_delete, fof_silent, fof_noconfirmation, fof_allowundo, fof_noerrorui = 3, 0x4, 0x10, 0x40, 0x400
    op = SHFILEOPSTRUCTW()
    op.wFunc = fo_delete
    op.pFrom = str(path) + "\0"  # lista terminada en doble NUL (ctypes añade el segundo)
    op.fFlags = fof_silent | fof_noconfirmation | fof_allowundo | fof_noerrorui
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))  # type: ignore[attr-defined]
    if rc != 0 or op.fAnyOperationsAborted:
        # 0x20/32 = ERROR_SHARING_VIOLATION: el archivo está abierto en otro programa.
        if rc in (5, 32, 0x20):
            raise PermissionError(f"Papelera: código {rc}")
        raise OSError(f"no se pudo enviar a la Papelera (código {rc})")


class FilesPlugin(ActionPlugin):
    manifest = PluginManifest(
        id="files",
        version="1.0.0",
        name={"es": "Archivos y carpetas", "en": "Files and folders"},
        description={"es": "Copia, mueve, renombra, borra (a la Papelera) o lista archivos.",
                     "en": "Copy, move, rename, delete (to Recycle Bin) or list files."},
        permissions=frozenset({Permission.FS_READ, Permission.FS_WRITE}),
        default_timeout_s=120,
        max_timeout_s=1800,
        destructive=True,
        params_schema={
            "type": "object",
            "required": ["operation", "source"],
            "additionalProperties": False,
            "properties": {
                "operation": {"enum": OPERATIONS, "title": "Operación", "default": "copy",
                              "x-enum-labels": {"copy": "Copiar", "move": "Mover", "rename": "Renombrar",
                                                "delete": "Borrar", "list": "Listar carpeta",
                                                "exists": "Comprobar si existe"}},
                "source": {"type": "string", "title": "Origen", "minLength": 3, "maxLength": 4096,
                           "x-widget": "file"},
                "destination": {"type": "string", "title": "Destino (carpeta o archivo)", "maxLength": 4096,
                                "x-widget": "folder"},
                "new_name": {"type": "string", "title": "Nombre nuevo", "maxLength": 255,
                             "pattern": "^[^\\\\/:*?\"<>|]+$"},
                "on_conflict": {"enum": ["rename", "replace", "error"], "title": "Si ya existe",
                                "default": "rename",
                                "x-enum-labels": {"rename": "Guardar con otro nombre «(2)»",
                                                  "replace": "Reemplazar", "error": "Fallar"}},
                "pattern": {"type": "string", "title": "Filtro (p. ej. *.pdf)", "maxLength": 200, "default": "*"},
                "recursive": {"type": "boolean", "title": "Incluir subcarpetas", "default": False},
                "to_recycle_bin": {"type": "boolean", "title": "Enviar a la Papelera", "default": True},
            },
            "allOf": [
                {"if": {"properties": {"operation": {"enum": ["copy", "move"]}}},
                 "then": {"required": ["destination"]}},
                {"if": {"properties": {"operation": {"const": "rename"}}},
                 "then": {"required": ["new_name"]}},
            ],
        },
        output_schema={"type": "object", "properties": {
            "path": {"type": "string"}, "name": {"type": "string"}, "size": {"type": "integer"},
            "files": {"type": "array"}, "count": {"type": "integer"}, "exists": {"type": "boolean"}}},
    )

    def execute(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        op = params["operation"]
        ctx.require(Permission.FS_READ)
        if op not in ("list", "exists"):
            ctx.require(Permission.FS_WRITE)
        try:
            return getattr(self, f"_op_{op}")(ctx, params)
        except UnsafePath as e:
            return Result.failure(str(e), code="FILES_PATH")
        except FileNotFoundError as e:
            return Result.failure(f"no existe: {e.filename or e}", code="FILES_NOT_FOUND")
        except FileExistsError as e:
            return Result.failure(f"ya existe: {e.filename or e}", code="FILES_EXISTS")
        except PermissionError as e:
            # En Windows casi siempre es «abierto en otro programa»: reintentable.
            return Result.failure(f"acceso denegado o archivo en uso: {e.filename or e}",
                                  code="FILES_LOCKED", retryable=True)
        except OSError as e:
            return Result.failure(f"{type(e).__name__}: {e}", code="FILES_OS_ERROR")

    # ------------------------------------------------------------ operaciones
    def _target(self, ctx: ExecutionContext, src: Path, params: Mapping[str, Any]) -> Path:
        raw = params["destination"]
        dest = check_path(ctx, raw, write=True, field="destination", allow_root=True)
        # Destino terminado en separador o carpeta existente → dentro de ella con el mismo nombre.
        if raw.rstrip().endswith(("\\", "/")) or dest.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
            dest = dest / src.name
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
        return self._resolve_conflict(dest, params)

    @staticmethod
    def _resolve_conflict(dest: Path, params: Mapping[str, Any]) -> Path:
        if not dest.exists():
            return dest
        mode = params.get("on_conflict", "rename")
        if mode == "error":
            raise FileExistsError(str(dest))
        if mode == "rename":
            return _free_name(dest)
        if dest.is_dir():
            raise FileExistsError(f"{dest} es una carpeta: no se reemplaza")
        return dest  # replace

    def _op_copy(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        src = check_path(ctx, params["source"], write=False, field="source")
        if not src.exists():
            raise FileNotFoundError(str(src))
        dest = self._target(ctx, src, params)
        if src.is_dir():
            if dest.exists():
                raise FileExistsError(str(dest))
            shutil.copytree(src, dest)
        else:
            shutil.copy2(src, dest)
        return Result.success(_stat_out(dest))

    def _op_move(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        src = check_path(ctx, params["source"], write=True, field="source")
        if not src.exists():
            raise FileNotFoundError(str(src))
        dest = self._target(ctx, src, params)
        if dest.exists() and dest.is_file():
            dest.unlink()  # on_conflict=replace; os.replace no cruza unidades
        shutil.move(str(src), str(dest))
        return Result.success(_stat_out(dest))

    def _op_rename(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        src = check_path(ctx, params["source"], write=True, field="source")
        if not src.exists():
            raise FileNotFoundError(str(src))
        dest = self._resolve_conflict(src.with_name(params["new_name"].strip()), params)
        if dest == src:
            return Result.success(_stat_out(src))
        os.replace(src, dest)
        return Result.success(_stat_out(dest))

    def _op_delete(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        src = check_path(ctx, params["source"], write=True, field="source")
        if not src.exists():
            raise FileNotFoundError(str(src))
        is_dir = src.is_dir()
        if is_dir and not params.get("recursive"):
            return Result.failure("es una carpeta: activa «Incluir subcarpetas» para borrarla",
                                  code="FILES_IS_DIR")
        recycle = params.get("to_recycle_bin", True)
        if recycle and IS_WINDOWS:
            _recycle(src)
        elif recycle:
            return Result.failure("la Papelera solo está disponible en Windows", code="FILES_NO_RECYCLE")
        elif is_dir:
            shutil.rmtree(src)
        else:
            src.unlink()
        ctx.log.info("borrado %s (%s)", src, "Papelera" if recycle else "permanente")
        return Result.success({"path": str(src), "name": src.name, "recycled": bool(recycle)})

    def _op_list(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        folder = check_path(ctx, params["source"], write=False, field="source", allow_root=True)
        if not folder.is_dir():
            raise FileNotFoundError(str(folder))
        pattern = params.get("pattern") or "*"
        walker = folder.rglob("*") if params.get("recursive") else folder.iterdir()
        files: list[dict[str, Any]] = []
        truncated = False
        for p in walker:
            ctx.check_cancelled()
            # fnmatch.fnmatch usa normcase: en Windows *.PDF y *.pdf coinciden.
            if not p.is_file() or not fnmatch.fnmatch(p.name, pattern):
                continue
            if len(files) >= MAX_LIST:
                truncated = True
                break
            try:
                files.append(_stat_out(p))
            except OSError:
                continue  # desaparecido entre el listado y el stat
        files.sort(key=lambda f: f["path"].lower())
        first = files[0] if files else {}
        return Result.success({"files": files, "count": len(files), "truncated": truncated,
                               "path": first.get("path", ""), "name": first.get("name", "")})

    def _op_exists(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        p = check_path(ctx, params["source"], write=False, field="source", allow_root=True)
        out: dict[str, Any] = {"exists": p.exists(), "path": str(p), "name": p.name}
        if out["exists"]:
            out.update(_stat_out(p))
        return Result.success(out)
