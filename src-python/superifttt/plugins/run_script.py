"""Ejecutar un script del cliente: PowerShell (.ps1), lotes (.bat/.cmd) o Python (.py).

Decisiones (Windows):
- Intérpretes por ruta ABSOLUTA (System32), nunca buscados en PATH.
- PowerShell 5.1 de Windows con -NoProfile -NonInteractive -ExecutionPolicy Bypass:
  la política de ejecución del equipo no debe romper una regla que el usuario creó.
- .bat/.cmd: cmd.exe re-interpreta la línea de comandos (CVE «BatBadBut»). Los
  argumentos con metacaracteres de cmd ( " % ! ^ & | < > ( ) ) se RECHAZAN en lugar
  de intentar escaparlos.
- .py: el cliente no tiene por qué tener Python. Se usa `python_path` de config.yaml
  o el lanzador py.exe; si no hay ninguno, error claro RUN_NO_PYTHON.
- Sin ventana (CREATE_NO_WINDOW), stdin vacío (un `pause` o `Read-Host` no cuelgan).
- Tiempo agotado o cancelación → se mata el ÁRBOL de procesos (taskkill /T), no solo
  el intérprete. Además el motor vive en un Job Object con KILL_ON_JOB_CLOSE: si el
  motor muere, Windows mata también los scripts.
- Salida a archivos temporales (no a tuberías): un script muy hablador no puede
  bloquear ni agotar la memoria del motor. Se guardan los últimos 64 KB.
- Salida en la página OEM (cp850) si el script no escribe UTF-8: ver tail_text.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from superifttt.plugin_base import ActionPlugin, ExecutionContext, Permission, PluginManifest, Result
from superifttt.plugins._common import (
    CREATE_NEW_PROCESS_GROUP,
    CREATE_NO_WINDOW,
    IS_WINDOWS,
    UnsafePath,
    check_path,
    split_lines,
    system32,
    tail_text,
)

WIN_EXTS = {".ps1", ".bat", ".cmd", ".py"}
POSIX_EXTS = {".sh", ".py"}
CMD_META = set('"%!^&|<>()\r\n')
MAX_ENV_TRIGGER = 30_000  # límite de Windows: 32 767 caracteres por variable


class ScriptRejected(ValueError):
    pass


def find_python(configured: Path | None, *, win: bool = IS_WINDOWS) -> list[str] | None:
    if configured:
        return [str(configured)] if Path(configured).is_file() else None
    if win:
        candidates = [Path(os.environ.get("SystemRoot", r"C:\Windows")) / "py.exe",
                      Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python" / "Launcher" / "py.exe"]
        for c in candidates:
            if c.is_file():
                return [str(c), "-3"]
        return None
    found = shutil.which("python3")
    return [found] if found else None


def build_command(script: Path, args: list[str], *, win: bool = IS_WINDOWS,
                  python: list[str] | None = None) -> list[str] | str:
    """Devuelve la orden a lanzar. Función pura: se prueba en Linux con win=True."""
    ext = script.suffix.lower()
    allowed = WIN_EXTS if win else POSIX_EXTS
    if ext not in allowed:
        raise ScriptRejected(f"tipo de script no soportado: {ext or '(sin extensión)'} "
                             f"(admitidos: {', '.join(sorted(allowed))})")
    if win and any('"' in a or "\n" in a or "\r" in a for a in args):
        raise ScriptRejected("los argumentos no pueden contener comillas dobles ni saltos de línea")
    if ext == ".py":
        if not python:
            raise ScriptRejected("no se encontró Python: instala Python o indica python_path en config.yaml")
        return [*python, str(script), *args]
    if ext == ".ps1":
        ps = system32() / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        return [str(ps), "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-File", str(script), *args]
    if ext in (".bat", ".cmd"):
        for value in (str(script), *args):
            if CMD_META & set(value):
                raise ScriptRejected("en scripts .bat/.cmd no se admiten los caracteres \" % ! ^ & | < > ( ) "
                                     f"en la ruta ni en los argumentos: {value!r}")
        quoted = " ".join(f'"{v}"' for v in (str(script), *args))
        # /d: sin AutoRun del registro · /s /c "…": cmd quita solo el primer y último par de comillas.
        return f'"{system32() / "cmd.exe"}" /d /s /c "{quoted}"'
    return ["/bin/sh", str(script), *args]  # .sh (Linux/macOS, futuro)


def kill_tree(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    if IS_WINDOWS:
        subprocess.run(  # noqa: S603 — ruta absoluta, PID numérico
            [str(system32() / "taskkill.exe"), "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW, check=False,
        )
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        proc.kill()
        proc.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass


class RunScriptPlugin(ActionPlugin):
    manifest = PluginManifest(
        id="run_script",
        version="1.0.0",
        name={"es": "Ejecutar script", "en": "Run script"},
        description={"es": "Ejecuta un script de PowerShell, .bat/.cmd o Python con tiempo límite.",
                     "en": "Runs a PowerShell, batch or Python script with a time limit."},
        permissions=frozenset({Permission.PROC_EXEC, Permission.FS_READ}),
        default_timeout_s=300,
        max_timeout_s=3600,
        destructive=True,  # puede hacer cualquier cosa: la UI pide confirmación al guardar
        params_schema={
            "type": "object",
            "required": ["script_path"],
            "additionalProperties": False,
            "properties": {
                "script_path": {"type": "string", "title": "Script (.ps1, .bat, .cmd, .py)", "minLength": 3,
                                "maxLength": 4096, "x-widget": "file", "x-no-template": True},
                "arguments": {"type": "string", "title": "Argumentos (uno por línea)", "maxLength": 30000,
                              "x-multiline": True},
                "working_dir": {"type": "string", "title": "Carpeta de trabajo", "maxLength": 4096,
                                "x-widget": "folder"},
                "fail_on_error": {"type": "boolean", "title": "Fallar si el código de salida no es 0",
                                  "default": True},
                "secret": {"type": "string", "x-secret": True,
                           "title": "Secreto en SUPERIFTTT_SECRET (opcional)"},
            },
        },
        output_schema={"type": "object", "properties": {
            "exit_code": {"type": "integer"}, "stdout": {"type": "string"}, "stderr": {"type": "string"},
            "json": {}, "duration_ms": {"type": "integer"}}},
    )

    def execute(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        ctx.require(Permission.PROC_EXEC, Permission.FS_READ)
        try:
            script = check_path(ctx, params["script_path"], write=False, field="script_path")
            if not script.is_file():
                return Result.failure(f"el script no existe: {script}", code="RUN_NOT_FOUND")
            cwd = (check_path(ctx, params["working_dir"], write=False, field="working_dir", allow_root=True)
                   if params.get("working_dir") else script.parent)
            if not cwd.is_dir():
                return Result.failure(f"la carpeta de trabajo no existe: {cwd}", code="RUN_NOT_FOUND")
            python = find_python(ctx.services.python_exe()) if script.suffix.lower() == ".py" else None
            cmd = build_command(script, split_lines(params.get("arguments")), python=python)
        except UnsafePath as e:
            return Result.failure(str(e), code="RUN_PATH")
        except ScriptRejected as e:
            code = "RUN_NO_PYTHON" if "Python" in str(e) else "RUN_REJECTED"
            return Result.failure(str(e), code=code)

        env = self._env(ctx)
        started = time.monotonic()
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            try:
                proc = subprocess.Popen(  # noqa: S603 — intérprete absoluto; ver build_command
                    cmd, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                    creationflags=(CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP) if IS_WINDOWS else 0,
                    start_new_session=not IS_WINDOWS,
                )
            except OSError as e:
                return Result.failure(f"no se pudo lanzar: {e}", code="RUN_START")
            ctx.log.info("script %s lanzado (pid %d)", script.name, proc.pid)
            cancelled = False
            while proc.poll() is None:
                if ctx.cancel_event.is_set() or ctx.remaining_s() <= 0:
                    cancelled = True
                    kill_tree(proc)
                    break
                try:
                    proc.wait(timeout=0.25)
                except subprocess.TimeoutExpired:
                    continue
            duration_ms = int((time.monotonic() - started) * 1000)
            stdout, stderr = (self._read(f) for f in (out, err))

        if cancelled:
            return Result.failure(f"el script superó el tiempo o se canceló ({duration_ms // 1000} s); "
                                  "se cerró con todos sus procesos", code="RUN_TIMEOUT")
        output: dict[str, Any] = {"exit_code": proc.returncode, "stdout": stdout, "stderr": stderr,
                                  "duration_ms": duration_ms}
        try:
            if stdout.strip()[:1] in ("{", "["):
                output["json"] = json.loads(stdout)
        except ValueError:
            pass
        if proc.returncode != 0 and params.get("fail_on_error", True):
            detail = (stderr or stdout).strip()[-500:]
            return Result.failure(f"código de salida {proc.returncode}: {detail}", code="RUN_EXIT_CODE")
        return Result.success(output)

    @staticmethod
    def _read(f: Any) -> str:
        f.flush()
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - 64 * 1024))
        return tail_text(f.read())

    @staticmethod
    def _env(ctx: ExecutionContext) -> dict[str, str]:
        env = dict(os.environ)
        trigger = json.dumps(dict(ctx.trigger), ensure_ascii=False, default=str)
        env.update({
            "SUPERIFTTT_RULE_ID": ctx.rule_id,
            "SUPERIFTTT_EXECUTION_ID": str(ctx.execution_id),
            "SUPERIFTTT_TRIGGER": trigger if len(trigger) <= MAX_ENV_TRIGGER else "{}",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
        })
        if secret := ctx.secrets.get("secret"):
            env["SUPERIFTTT_SECRET"] = secret
        else:
            env.pop("SUPERIFTTT_SECRET", None)
        if getattr(sys, "frozen", False) or "__compiled__" in globals():
            # Variables del runtime de Nuitka/Python del motor: que no contaminen el Python del cliente.
            for k in ("PYTHONHOME", "PYTHONPATH"):
                env.pop(k, None)
        return env
