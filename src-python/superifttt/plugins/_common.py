"""Utilidades compartidas por los plugins internos: rutas seguras, procesos, textos.

Todo lo específico de Windows vive aquí para que los plugins se lean igual en
cualquier SO y para poder probar la lógica en Linux con `win=True`.
"""

from __future__ import annotations

import ctypes
import os
import re
import sys
from collections.abc import Iterable
from pathlib import Path, PureWindowsPath

from superifttt.plugin_base import ExecutionContext, PluginError

IS_WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
MAX_TEXT_OUT = 64 * 1024

_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.IGNORECASE)


class UnsafePath(PluginError):
    """Ruta rechazada por la política de rutas (código *_PATH en el Result)."""


def system32() -> Path:
    """Directorio de sistema por ruta ABSOLUTA: nunca se busca un .exe en PATH
    (otro programa con el mismo nombre podría suplantarlo)."""
    return Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"


def windows_protected_roots() -> list[Path]:
    env = os.environ
    roots = [env.get("SystemRoot", r"C:\Windows"), env.get("ProgramFiles", r"C:\Program Files"),
             env.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
             os.path.join(env.get("ProgramData", r"C:\ProgramData"), "Microsoft")]
    return [Path(r) for r in roots if r]


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
    except ValueError:
        return False
    return True


def _norm(p: Path) -> Path:
    # En Windows las rutas no distinguen mayúsculas: comparar en minúsculas.
    return Path(os.path.normcase(str(p)))


def check_path(ctx: ExecutionContext, raw: str, *, write: bool, field: str,
               allow_root: bool = False, win: bool = IS_WINDOWS) -> Path:
    """Valida y normaliza una ruta de usuario. Política (decisión explícita):

    - absoluta (C:\\… o \\\\servidor\\recurso\\…); nada relativo al directorio del motor;
    - sin espacio de nombres de dispositivo (\\\\.\\, \\\\?\\GLOBALROOT) ni nombres reservados (CON, NUL…);
    - nunca dentro de los datos de la app (%APPDATA%\\SuperIFTTT) ni de la instalación,
      para que una regla no pueda borrar la base de datos, la licencia o el propio motor;
    - escritura prohibida en Windows, Program Files y ProgramData\\Microsoft;
    - la raíz de una unidad solo se acepta donde `allow_root` (p. ej. listar).
    """
    text = (raw or "").strip()
    if not text:
        raise UnsafePath(f"{field}: ruta vacía")
    if "\x00" in text:
        raise UnsafePath(f"{field}: carácter nulo")
    if win:
        wp = PureWindowsPath(text)
        if text.startswith(("\\\\.\\", "//./")) or text.upper().startswith("\\\\?\\GLOBALROOT"):
            raise UnsafePath(f"{field}: rutas de dispositivo no permitidas")
        if not (wp.drive and wp.root):  # "C:carpeta" o "\carpeta" son relativas a algo implícito
            raise UnsafePath(f"{field}: la ruta debe ser absoluta (C:\\… o \\\\servidor\\…)")
        if any(_RESERVED.match(part) for part in wp.parts[1:]):
            raise UnsafePath(f"{field}: nombre reservado de Windows")
    elif not os.path.isabs(text):
        raise UnsafePath(f"{field}: la ruta debe ser absoluta")

    path = Path(os.path.realpath(text)) if not win or IS_WINDOWS else Path(text)
    is_root = path.parent == path or (win and PureWindowsPath(str(path)).parent == PureWindowsPath(str(path)))
    if is_root and not allow_root:
        raise UnsafePath(f"{field}: no se permite operar sobre la raíz de una unidad")

    n = _norm(path)
    services = ctx.services
    for protected in (services.data_dir, services.resources_dir):
        if _is_within(n, _norm(Path(os.path.realpath(protected)))):
            raise UnsafePath(f"{field}: carpeta interna de Super IFTTT")
    if write and win:
        for protected in windows_protected_roots():
            if _is_within(n, _norm(protected)):
                raise UnsafePath(f"{field}: carpeta del sistema protegida ({protected})")
    return path


def tail_text(data: bytes, limit: int = MAX_TEXT_OUT) -> str:
    """Decodifica la salida de un proceso. Los scripts de consola en Windows
    escriben en la página de códigos OEM (cp850 en España) cuando se redirigen:
    si no es UTF-8 válido, se decodifica con la OEM del sistema."""
    chunk = data[-limit:]
    try:
        return chunk.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if IS_WINDOWS:
        try:
            cp = ctypes.windll.kernel32.GetOEMCP()  # type: ignore[attr-defined]
            return chunk.decode(f"cp{cp}", errors="replace")
        except (AttributeError, LookupError, OSError):
            pass
    return chunk.decode("cp1252", errors="replace")


def split_lines(value: str | None) -> list[str]:
    """Campos multilínea «uno por línea» (destinatarios, adjuntos, argumentos)."""
    return [ln.strip() for ln in (value or "").splitlines() if ln.strip()]


def split_addresses(value: str | None) -> list[str]:
    """Outlook separa con «;», la mayoría con «,»: se aceptan ambos y saltos de línea."""
    return [a.strip() for a in re.split(r"[;,\n]", value or "") if a.strip()]


def first_missing(paths: Iterable[Path]) -> Path | None:
    return next((p for p in paths if not p.exists()), None)
