"""Licencias offline: JWT EdDSA (Ed25519), machine_id tolerante, prueba de 14 días.

Claims del JWT (emitido por la herramienta interna tools/license-issuer, NO distribuida):
    iss  "superifttt-licensing"          aud "superifttt-local"
    sub  id de cliente                   lid id de licencia (revocación manual futura)
    name razón social                    plan "basic" | "pro" | ...
    iat, exp                             (segundos Unix)
    lim  {"max_rules": 25, "max_plugins": 7, "max_executions_per_day": 2000}
    mid  {"guid": h, "cpu": h, "board": h, "disk": h}   hashes de componentes

Estados:
    TRIAL           sin JWT, ≤14 días                       ejecuta, edita
    LICENSED        JWT válido en esta máquina                ejecuta, edita
    GRACE_READONLY  reloj retrasado >24 h respecto a lo visto  ejecuta, NO edita (7 días de uso)
    LOCKED          gracia agotada sin corregir el reloj       no ejecuta, no edita
    EXPIRED         prueba o licencia caducada                 no ejecuta, no edita
    INVALID         firma mala u otra máquina                  no ejecuta, no edita
(activar licencia siempre está permitido)

SUPUESTOS:
  S-03  "Desviación del reloj" offline solo es detectable hacia ATRÁS: se compara
        con la mayor marca de tiempo ya vista (license_last_seen_at). Un salto
        hacia delante es indistinguible de "PC apagado varios días".
  S-04  Los 7 días de gracia se miden en tiempo de USO acumulado con reloj
        monotónico (license_grace_uptime_s), no con el reloj de pared manipulado.
  S-05  Durante la gracia, la caducidad se evalúa con max(ahora, last_seen):
        atrasar el reloj no alarga la prueba ni la licencia.
  S-06  max_plugins = nº de plugins DISTINTOS usados por reglas activas.
  Es una protección contra uso casual, no contra cracking (binario Nuitka).
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any, Protocol

import jwt

log = logging.getLogger("superifttt.license")

# scripts/build_engine.ps1 genera superifttt/_license_key.py con la clave pública de
# producción (scripts/keys/license_public.pem). La PRIVADA nunca entra en el repo ni en el build.
try:
    from superifttt._license_key import PUBLIC_KEY_PEM
except ImportError:  # desarrollo: sin clave → cualquier JWT se rechaza como INVALID
    PUBLIC_KEY_PEM = b"-----BEGIN PUBLIC KEY-----\nSIN_CLAVE_EN_DESARROLLO\n-----END PUBLIC KEY-----\n"
ISSUER = "superifttt-licensing"
AUDIENCE = "superifttt-local"
TRIAL_DAYS = 14
CLOCK_TOLERANCE_MS = 24 * 3600 * 1000
GRACE_UPTIME_S = 7 * 24 * 3600
DAY_MS = 86_400_000


class LicenseMode(StrEnum):
    TRIAL = "trial"
    LICENSED = "licensed"
    GRACE_READONLY = "grace_readonly"
    LOCKED = "locked"
    EXPIRED = "expired"
    INVALID = "invalid"


_CAN_EXECUTE = {LicenseMode.TRIAL, LicenseMode.LICENSED, LicenseMode.GRACE_READONLY}
_CAN_EDIT = {LicenseMode.TRIAL, LicenseMode.LICENSED}


@dataclass(frozen=True)
class PlanLimits:
    max_rules: int
    max_plugins: int
    max_executions_per_day: int

    @classmethod
    def from_claim(cls, lim: Mapping[str, Any]) -> PlanLimits:
        return cls(int(lim["max_rules"]), int(lim["max_plugins"]), int(lim["max_executions_per_day"]))


TRIAL_LIMITS = PlanLimits(max_rules=10, max_plugins=7, max_executions_per_day=500)
NO_LIMITS = PlanLimits(0, 0, 0)


@dataclass(frozen=True)
class LicenseStatus:
    mode: LicenseMode
    plan: str
    limits: PlanLimits
    customer: str | None = None
    expires_at_ms: int | None = None
    trial_days_left: int | None = None
    grace_remaining_s: int | None = None
    reason: str | None = None

    @property
    def can_execute(self) -> bool:
        return self.mode in _CAN_EXECUTE

    @property
    def read_only(self) -> bool:
        return self.mode not in _CAN_EDIT

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["mode"] = self.mode.value
        d["can_execute"] = self.can_execute
        d["read_only"] = self.read_only
        return d


class LicenseError(Exception):
    pass


# ─────────────────────────────── machine_id ───────────────────────────────

_JUNK = {"", "none", "null", "0", "00000000", "default string", "to be filled by o.e.m.",
         "system serial number", "not applicable", "not specified"}


def _hash_component(name: str, raw: str) -> str:
    norm = " ".join(raw.strip().lower().split())
    return hashlib.sha256(f"superifttt:mid:v1:{name}:{norm}".encode()).hexdigest()[:32]


def _raw_components_windows() -> dict[str, str]:
    import winreg

    out: dict[str, str] = {}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            out["guid"] = str(winreg.QueryValueEx(k, "MachineGuid")[0])
    except OSError:
        log.warning("no se pudo leer MachineGuid")
    # SUPUESTO S-09: disco = DiskDrive con Index 0 (normalmente el del sistema).
    ps = (
        "$c=(Get-CimInstance Win32_Processor|Select-Object -First 1).ProcessorId;"
        "$b=(Get-CimInstance Win32_BaseBoard).SerialNumber;"
        "$d=(Get-CimInstance Win32_DiskDrive|Where-Object{$_.Index -eq 0}).SerialNumber;"
        "@{cpu=$c;board=$b;disk=$d}|ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(  # noqa: S603
            [os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0",
                          "powershell.exe"), "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, timeout=20, creationflags=0x08000000,  # CREATE_NO_WINDOW
        )
        data = json.loads(proc.stdout or "{}")
        out.update({k: str(v) for k, v in data.items() if v})
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        log.warning("no se pudieron leer los componentes de hardware vía CIM")
    return out


def _raw_components_posix() -> dict[str, str]:
    """Stub para macOS/Linux futuros."""
    out: dict[str, str] = {}
    for name, path in (("guid", "/etc/machine-id"), ("board", "/sys/class/dmi/id/board_serial")):
        try:
            with open(path) as f:
                out[name] = f.read().strip()
        except OSError:
            pass
    return out


def collect_machine_components() -> dict[str, str]:
    raw = _raw_components_windows() if sys.platform == "win32" else _raw_components_posix()
    return {k: _hash_component(k, v) for k, v in raw.items() if v.strip().lower() not in _JUNK}


def required_matches(claimed: int) -> int:
    """Tolerancia: 4 componentes → 3 deben coincidir; 3 → 2; ≤2 → todos."""
    return claimed if claimed <= 2 else claimed - 1


# ─────────────────────────────── gestor ───────────────────────────────


class SettingsStore(Protocol):
    def get(self, key: str, default: Any = None) -> Any: ...
    def set(self, key: str, value: Any) -> None: ...
    def delete(self, key: str) -> None: ...


class TrialMarker(Protocol):
    """Segunda copia de la fecha de inicio de la prueba, fuera de la base de datos."""
    def get(self) -> int | None: ...
    def set(self, started_ms: int) -> None: ...


class NullTrialMarker:
    def get(self) -> int | None:
        return None

    def set(self, started_ms: int) -> None:
        pass


class WindowsTrialMarker:
    """HKCU → Software → SuperIFTTT → TrialStartedAt (REG_QWORD). El desinstalador NO lo borra:
    reinstalar o borrar %APPDATA% no reinicia los 14 días. Es una barrera para el usuario
    normal, no contra alguien que edite el registro (S-10)."""
    KEY = r"Software\SuperIFTTT"
    VALUE = "TrialStartedAt"

    def get(self) -> int | None:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY) as k:
                v, kind = winreg.QueryValueEx(k, self.VALUE)
        except OSError:
            return None
        return int(v) if kind == winreg.REG_QWORD and int(v) > 0 else None

    def set(self, started_ms: int) -> None:
        import winreg
        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.KEY) as k:
                winreg.SetValueEx(k, self.VALUE, 0, winreg.REG_QWORD, int(started_ms))
        except OSError:
            log.warning("no se pudo guardar la copia de la fecha de prueba en el registro")


def _is_compiled() -> bool:
    return "__compiled__" in globals()  # Nuitka lo define en los módulos compilados


def default_trial_marker() -> TrialMarker:
    # Las pruebas desde el código fuente pueden desactivarlo para no tocar el registro real;
    # el ejecutable que se entrega al cliente ignora la variable.
    if os.environ.get("SUPERIFTTT_TEST_NO_TRIAL_MARKER") == "1" and not _is_compiled():
        return NullTrialMarker()
    return WindowsTrialMarker() if sys.platform == "win32" else NullTrialMarker()


class LicenseManager:
    def __init__(
        self,
        settings: SettingsStore,
        *,
        public_key_pem: bytes = PUBLIC_KEY_PEM,
        clock_ms: Callable[[], int] = lambda: int(time.time() * 1000),
        monotonic: Callable[[], float] = time.monotonic,
        components_provider: Callable[[], dict[str, str]] = collect_machine_components,
        trial_marker: TrialMarker | None = None,
    ) -> None:
        self._settings = settings
        self._trial_marker = trial_marker if trial_marker is not None else default_trial_marker()
        self._pem = public_key_pem
        self._clock_ms = clock_ms
        self._monotonic = monotonic
        self._components_provider = components_provider
        self._components: dict[str, str] | None = None
        self._last_mono = monotonic()
        self.status = LicenseStatus(LicenseMode.TRIAL, "trial", TRIAL_LIMITS)

    # ---------------------------------------------------------------- API
    def evaluate(self) -> LicenseStatus:
        now = self._clock_ms()
        last_seen = int(self._settings.get("license_last_seen_at", 0) or 0)
        rolled_back = last_seen > 0 and now < last_seen - CLOCK_TOLERANCE_MS
        effective_now = max(now, last_seen)
        base = self._evaluate_base(effective_now)

        if rolled_back:
            if self._settings.get("license_grace_started_at") is None:
                self._settings.set("license_grace_started_at", now)
                self._settings.set("license_grace_uptime_s", 0)
                log.warning("reloj del sistema retrasado >24 h: modo de solo lectura")
            used = int(self._settings.get("license_grace_uptime_s", 0))
            remaining = GRACE_UPTIME_S - used
            if base.mode in _CAN_EXECUTE:
                mode = LicenseMode.GRACE_READONLY if remaining > 0 else LicenseMode.LOCKED
                base = LicenseStatus(mode, base.plan, base.limits, base.customer, base.expires_at_ms,
                                     base.trial_days_left, max(0, remaining), "clock_rollback")
        else:
            if self._settings.get("license_grace_started_at") is not None:
                self._settings.delete("license_grace_started_at")
                self._settings.delete("license_grace_uptime_s")
            self._settings.set("license_last_seen_at", max(now, last_seen))
            self._settings.set("license_checked_at", now)

        self.status = base
        return base

    def tick(self) -> LicenseStatus:
        """Cada 60 s desde el orquestador. Acumula uptime de gracia y re-evalúa."""
        mono = self._monotonic()
        delta = max(0.0, mono - self._last_mono)
        self._last_mono = mono
        if self._settings.get("license_grace_started_at") is not None:
            used = int(self._settings.get("license_grace_uptime_s", 0))
            self._settings.set("license_grace_uptime_s", used + int(delta))
        return self.evaluate()

    def activate(self, token: str) -> LicenseStatus:
        claims = self._decode(token)  # lanza LicenseError
        if not self._machine_matches(claims["mid"]):
            raise LicenseError("la licencia corresponde a otro equipo")
        if claims["exp"] * 1000 <= self._clock_ms():
            raise LicenseError("la licencia ha caducado")
        self._settings.set("license_jwt", token)
        log.info("licencia activada: plan %s, cliente %s", claims["plan"], claims["sub"])
        return self.evaluate()

    def machine_code(self) -> str:
        """Código que el cliente envía al vendedor. Solo hashes, nada en claro."""
        payload = json.dumps({"v": 1, "mid": self._local_components()}, separators=(",", ":"))
        return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")

    def execution_block_reason(self, executions_today: int) -> str | None:
        st = self.status
        if not st.can_execute:
            return "LICENSE_" + st.mode.value.upper()
        if st.limits.max_executions_per_day and executions_today >= st.limits.max_executions_per_day:
            return "LICENSE_DAILY_LIMIT"
        return None

    def rule_block_reason(self, active_rules_after: int, distinct_plugins_after: int) -> str | None:
        st = self.status
        if st.read_only:
            return "solo lectura: " + (st.reason or st.mode.value)
        if st.limits.max_rules and active_rules_after > st.limits.max_rules:
            return f"el plan permite {st.limits.max_rules} reglas"
        if st.limits.max_plugins and distinct_plugins_after > st.limits.max_plugins:
            return f"el plan permite {st.limits.max_plugins} tipos de acción"
        return None

    # ------------------------------------------------------------ internos
    def _evaluate_base(self, now_ms: int) -> LicenseStatus:
        token = self._settings.get("license_jwt")
        if token:
            try:
                claims = self._decode(token)
            except LicenseError as e:
                return LicenseStatus(LicenseMode.INVALID, "none", NO_LIMITS, reason=str(e))
            limits = PlanLimits.from_claim(claims["lim"])
            exp_ms = int(claims["exp"]) * 1000
            if not self._machine_matches(claims["mid"]):
                return LicenseStatus(LicenseMode.INVALID, claims["plan"], limits, claims.get("name"),
                                     exp_ms, reason="other_machine")
            if exp_ms <= now_ms:
                return LicenseStatus(LicenseMode.EXPIRED, claims["plan"], limits, claims.get("name"),
                                     exp_ms, reason="license_expired")
            return LicenseStatus(LicenseMode.LICENSED, claims["plan"], limits, claims.get("name"), exp_ms)

        started = self._trial_started_at(now_ms)
        end = int(started) + TRIAL_DAYS * DAY_MS
        days_left = max(0, -(-(end - now_ms) // DAY_MS))  # techo
        if now_ms >= end:
            return LicenseStatus(LicenseMode.EXPIRED, "trial", TRIAL_LIMITS, expires_at_ms=end,
                                 trial_days_left=0, reason="trial_expired")
        return LicenseStatus(LicenseMode.TRIAL, "trial", TRIAL_LIMITS, expires_at_ms=end,
                             trial_days_left=days_left)

    def _trial_started_at(self, now_ms: int) -> int:
        """La fecha más antigua entre la base de datos y el registro (S-10): borrar uno de
        los dos no reinicia la prueba, y ambas copias se reparan solas."""
        in_db = self._settings.get("trial_started_at")
        candidates = [int(v) for v in (in_db, self._trial_marker.get()) if v is not None and int(v) > 0]
        started = min(candidates) if candidates else now_ms
        if in_db is None or int(in_db) != started:
            self._settings.set("trial_started_at", started)
        if self._trial_marker.get() != started:
            self._trial_marker.set(started)
        return started

    def _decode(self, token: str) -> dict[str, Any]:
        try:
            from cryptography.hazmat.primitives.serialization import load_pem_public_key

            key = load_pem_public_key(self._pem)
            return jwt.decode(
                token, key=key, algorithms=["EdDSA"], audience=AUDIENCE, issuer=ISSUER,
                # exp se comprueba aquí con el reloj efectivo (S-05), no en PyJWT
                options={"require": ["exp", "iat", "sub", "lid", "plan", "lim", "mid"], "verify_exp": False},
            )
        except (jwt.InvalidTokenError, ValueError, TypeError) as e:
            raise LicenseError(f"licencia no válida: {type(e).__name__}") from e

    def _local_components(self) -> dict[str, str]:
        if self._components is None:
            self._components = self._components_provider()
        return self._components

    def _machine_matches(self, claimed: Mapping[str, str]) -> bool:
        local = self._local_components()
        hits = sum(1 for k, h in claimed.items() if local.get(k) == h)
        return len(claimed) > 0 and hits >= required_matches(len(claimed))
