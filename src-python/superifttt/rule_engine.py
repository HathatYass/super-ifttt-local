"""Motor de reglas: Disparador → Condiciones → Acciones.

Definición de regla (rules.definition_json, esquema v1):
{
  "schema": 1,
  "trigger":    {"type": "file_watch", "config": {...}},
  "conditions": {"all": [ {"field": "trigger.file.ext", "op": "eq", "value": ".pdf"},
                          {"any": [ ... ]}, {"not": {...}} ]},
  "actions": [
    {"id": "a1", "plugin": "ocr", "params": {"image_path": "{{trigger.file.path}}"},
     "timeout_s": 120, "retries": 2, "retry_backoff_s": 5, "continue_on_error": false},
    {"id": "a2", "plugin": "email_smtp",
     "params": {"to": "conta@pyme.es", "body": "{{steps.a1.output.text}}",
                "password": "secret://smtp/oficina"}}
  ],
  "policy": {"concurrency": "skip" | "queue" | "parallel", "max_parallel": 1, "timeout_s": 900}
}

Decisiones:
  - Condiciones = árbol all/any/not de comparaciones; SIN eval() ni Jinja.
  - Plantillas = sustitución {{ruta}} sobre {trigger, steps, now}; nada más.
  - Concurrencia: semáforo global (engine_max_concurrency) + política por regla.
  - Reintentos solo si Result.retryable; backoff exponencial con jitter, tope 300 s.
  - Timeout por paso (asyncio.wait_for sobre el hilo) + timeout global de la regla.
    LIMITACIÓN: un hilo Python no se puede matar; tras el timeout se activa
    ctx.cancel_event y el hilo termina cuando el plugin coopera. Los plugins que
    lanzan subprocesos (script, OCR) usan subprocess con timeout → sí se matan.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import threading
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Any, Protocol

from jsonschema import Draft202012Validator

from superifttt.plugin_base import (
    ActionPlugin,
    ExecutionContext,
    ParamsValidationError,
    PluginCancelled,
    PluginServices,
    Result,
)
from superifttt.redaction import Redactor
from superifttt.scheduler import TRIGGER_TYPES, TriggerEvent, validate_trigger
from superifttt.secret_resolver import (
    SECRET_REF_RE,
    SecretBackendUnavailable,
    SecretNotFound,
    SecretRef,
    SecretResolver,
    is_secret_ref,
)

log = logging.getLogger("superifttt.engine")

MAX_STEPS = 20
MAX_RETRIES = 5
MAX_BACKOFF_S = 300
MAX_CONDITION_DEPTH = 8
MAX_OUTPUT_BYTES = 64 * 1024

_LEAF = {
    "type": "object",
    "required": ["field", "op"],
    "additionalProperties": False,
    "properties": {
        "field": {"type": "string", "pattern": r"^(trigger|now)(\.[A-Za-z0-9_\-]+)*$"},
        "op": {"enum": ["eq", "ne", "gt", "gte", "lt", "lte", "contains", "not_contains",
                        "starts_with", "ends_with", "matches", "in", "exists", "is_empty"]},
        "value": {},
    },
}
RULE_DEFINITION_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["schema", "trigger", "actions"],
    "additionalProperties": False,
    "properties": {
        "schema": {"const": 1},
        "trigger": {
            "type": "object", "required": ["type", "config"], "additionalProperties": False,
            "properties": {"type": {"enum": list(TRIGGER_TYPES)}, "config": {"type": "object"}},
        },
        "conditions": {"$ref": "#/$defs/node"},
        "actions": {
            "type": "array", "minItems": 1, "maxItems": MAX_STEPS,
            "items": {
                "type": "object", "required": ["id", "plugin", "params"], "additionalProperties": False,
                "properties": {
                    "id": {"type": "string", "pattern": r"^[a-z][a-z0-9_]{0,31}$"},
                    "plugin": {"type": "string", "pattern": r"^[a-z][a-z0-9_]{2,40}$"},
                    "params": {"type": "object"},
                    "timeout_s": {"type": "integer", "minimum": 1, "maximum": 3600},
                    "retries": {"type": "integer", "minimum": 0, "maximum": MAX_RETRIES},
                    "retry_backoff_s": {"type": "integer", "minimum": 1, "maximum": MAX_BACKOFF_S},
                    "continue_on_error": {"type": "boolean"},
                },
            },
        },
        "policy": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "concurrency": {"enum": ["skip", "queue", "parallel"]},
                "max_parallel": {"type": "integer", "minimum": 1, "maximum": 8},
                "timeout_s": {"type": "integer", "minimum": 1, "maximum": 86400},
            },
        },
    },
    "$defs": {
        "node": {
            "oneOf": [
                {"type": "object", "required": ["all"], "additionalProperties": False,
                 "properties": {"all": {"type": "array", "items": {"$ref": "#/$defs/node"}}}},
                {"type": "object", "required": ["any"], "additionalProperties": False,
                 "properties": {"any": {"type": "array", "items": {"$ref": "#/$defs/node"}}}},
                {"type": "object", "required": ["not"], "additionalProperties": False,
                 "properties": {"not": {"$ref": "#/$defs/node"}}},
                _LEAF,
            ]
        }
    },
}
_RULE_VALIDATOR = Draft202012Validator(RULE_DEFINITION_SCHEMA)


class RuleValidationError(ValueError):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


# ───────────────────────────── modelo compilado ─────────────────────────────


@dataclass(frozen=True)
class StepSpec:
    key: str
    plugin: str
    params: Mapping[str, Any]
    timeout_s: int | None
    retries: int
    retry_backoff_s: int
    continue_on_error: bool


@dataclass(frozen=True)
class RulePolicy:
    concurrency: str = "skip"
    max_parallel: int = 1
    timeout_s: int = 900


@dataclass(frozen=True)
class CompiledRule:
    id: str
    revision: int
    name: str
    enabled: bool
    trigger_type: str
    trigger_config: Mapping[str, Any]
    conditions: Mapping[str, Any] | None
    steps: tuple[StepSpec, ...]
    policy: RulePolicy

    @classmethod
    def from_record(cls, rec: Mapping[str, Any]) -> CompiledRule:
        d = rec["definition"]
        return cls(
            id=rec["id"],
            revision=rec["revision"],
            name=rec["name"],
            enabled=bool(rec["enabled"]),
            trigger_type=d["trigger"]["type"],
            trigger_config=d["trigger"]["config"],
            conditions=d.get("conditions"),
            steps=tuple(
                StepSpec(
                    key=a["id"], plugin=a["plugin"], params=a["params"],
                    timeout_s=a.get("timeout_s"), retries=a.get("retries", 0),
                    retry_backoff_s=a.get("retry_backoff_s", 5),
                    continue_on_error=a.get("continue_on_error", False),
                )
                for a in d["actions"]
            ),
            policy=RulePolicy(**d.get("policy", {})),
        )


def validate_definition(defn: Mapping[str, Any], plugins: PluginLookup) -> list[str]:
    """Devuelve la lista de errores (vacía = válida). Usado por rules.save."""
    errors = [f"{'/'.join(map(str, e.path)) or '(raíz)'}: {e.message}"
              for e in _RULE_VALIDATOR.iter_errors(dict(defn))]
    if errors:
        return errors
    try:
        validate_trigger(defn["trigger"]["type"], defn["trigger"]["config"])
    except (ValueError, KeyError) as e:
        errors.append(f"trigger: {e}")
    errors += _condition_errors(defn.get("conditions"))
    keys = [a["id"] for a in defn["actions"]]
    if len(keys) != len(set(keys)):
        errors.append("actions: ids de paso duplicados")
    for a in defn["actions"]:
        try:
            plugin = plugins.get(a["plugin"])
        except KeyError:
            errors.append(f"actions/{a['id']}: plugin desconocido {a['plugin']!r}")
            continue
        secret_fields = set(plugin.manifest.secret_fields())
        for k, v in a["params"].items():
            if k in secret_fields and not (v in (None, "") or (isinstance(v, str) and SECRET_REF_RE.match(v))):
                errors.append(f"actions/{a['id']}/{k}: debe ser una referencia secret://")
            elif k not in secret_fields and _contains_secret_ref(v):
                errors.append(f"actions/{a['id']}/{k}: secret:// solo en campos secretos")
        errors += _template_policy_errors(a, plugin.manifest.params_schema.get("properties", {}))
        # Las plantillas se validan en ejecución; aquí solo la forma con refs.
        try:
            plugin.validate_params(_placeholder_templates(a["params"]))
        except ParamsValidationError as e:
            errors.extend(f"actions/{a['id']}/{m}" for m in e.errors)
    return errors


def _has_template(v: Any) -> bool:
    return isinstance(v, str) and "{{" in v


def _template_policy_errors(action: Mapping[str, Any], props: Mapping[str, Any]) -> list[str]:
    """Campos donde un dato del disparador (p. ej. el nombre de un archivo que cualquiera puede
    dejar en una carpeta compartida) sería peligroso:
      x-no-template            → SQL (inyección), ruta del script (ejecutar otro), servidor SMTP
                                 (la contraseña iría a otro servidor);
      x-template: "path-only"  → URL: plantillas solo tras el dominio, para que un token no
                                 pueda enviarse a otro servidor."""
    errs: list[str] = []
    for k, v in action["params"].items():
        spec = props.get(k) or {}
        if spec.get("x-no-template") and _has_template(v):
            errs.append(f"actions/{action['id']}/{k}: este campo no admite variables {{{{…}}}}")
        elif spec.get("x-template") == "path-only" and _has_template(v):
            if _has_template(_url_origin(str(v))):
                errs.append(f"actions/{action['id']}/{k}: las variables {{{{…}}}} solo pueden ir después del dominio")
    return errs


def _url_origin(url: str) -> str:
    """'https://host:8080/a/{{x}}' → 'https://host:8080'. Todo lo anterior a la ruta."""
    scheme, sep, rest = url.partition("://")
    if not sep:
        return url
    end = min((i for i in (rest.find("/"), rest.find("?"), rest.find("#")) if i >= 0), default=len(rest))
    return f"{scheme}://{rest[:end]}"


def _contains_secret_ref(v: Any) -> bool:
    if isinstance(v, str):
        return is_secret_ref(v)
    if isinstance(v, Mapping):
        return any(_contains_secret_ref(x) for x in v.values())
    if isinstance(v, list):
        return any(_contains_secret_ref(x) for x in v)
    return False


def _placeholder_templates(v: Any) -> Any:
    """Para validar en guardado: un valor que es solo '{{x}}' no se puede tipar aún."""
    if isinstance(v, Mapping):
        return {k: _placeholder_templates(x) for k, x in v.items() if not _is_pure_template(x)}
    if isinstance(v, list):
        return [_placeholder_templates(x) for x in v]
    return v


# ───────────────────────────── condiciones ─────────────────────────────

_MISSING = object()


def resolve_path(data: Mapping[str, Any], path: str) -> Any:
    cur: Any = data
    for part in path.split("."):
        if isinstance(cur, Mapping) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return _MISSING
    return cur


# Python no tiene límite de tiempo para expresiones regulares: un patrón como (a+)+$ puede
# colgar el motor (catastrophic backtracking). Se rechazan al guardar los patrones con
# cuantificadores anidados o referencias hacia atrás, y el texto evaluado se recorta.
MAX_REGEX_LEN = 200
MAX_REGEX_SUBJECT = 2000
# Grupo que se repite (+, *, {n,}) y que dentro tiene cuantificadores o alternativas.
_NESTED_QUANT_RE = re.compile(r"\((?:[^()\\]|\\.)*[+*}|](?:[^()\\]|\\.)*\)\s*[+*{]")
_BACKREF_RE = re.compile(r"\\[1-9]|\(\?P=")


def regex_problem(pattern: Any) -> str | None:
    """Motivo por el que un patrón no es aceptable, o None si es seguro."""
    if not isinstance(pattern, str) or not pattern:
        return "patrón vacío"
    if len(pattern) > MAX_REGEX_LEN:
        return f"patrón de más de {MAX_REGEX_LEN} caracteres"
    try:
        re.compile(pattern)
    except re.error as e:
        return f"expresión regular inválida: {e.msg}"
    if _NESTED_QUANT_RE.search(pattern) or _BACKREF_RE.search(pattern):
        return ("patrón demasiado costoso: un grupo repetido no puede contener otras repeticiones, "
                "alternativas «|» ni referencias \\1")
    return None


def _condition_errors(node: Any, path: str = "conditions") -> list[str]:
    if not isinstance(node, Mapping):
        return []
    errs: list[str] = []
    for key in ("all", "any"):
        for i, child in enumerate(node.get(key) or []):
            errs += _condition_errors(child, f"{path}/{key}/{i}")
    if "not" in node:
        errs += _condition_errors(node["not"], f"{path}/not")
    if node.get("op") == "matches" and (problem := regex_problem(node.get("value"))):
        errs.append(f"{path}/value: {problem}")
    return errs


def _cmp(op: str, left: Any, right: Any) -> bool:
    if op == "exists":
        return left is not _MISSING
    if left is _MISSING:
        return False
    match op:
        case "eq":
            return left == right
        case "ne":
            return left != right
        case "gt" | "gte" | "lt" | "lte":
            try:
                lf, rf = float(left), float(right)
            except (TypeError, ValueError):
                return False
            return {"gt": lf > rf, "gte": lf >= rf, "lt": lf < rf, "lte": lf <= rf}[op]
        case "contains":
            return str(right) in str(left)
        case "not_contains":
            return str(right) not in str(left)
        case "starts_with":
            return str(left).startswith(str(right))
        case "ends_with":
            return str(left).lower().endswith(str(right).lower())
        case "matches":
            if regex_problem(right):  # reglas antiguas o editadas a mano: nunca se evalúa un patrón peligroso
                return False
            return re.search(str(right), str(left)[:MAX_REGEX_SUBJECT]) is not None
        case "in":
            return isinstance(right, list) and left in right
        case "is_empty":
            return left in (None, "", [], {})
    raise ValueError(f"operador desconocido: {op}")


def evaluate(node: Mapping[str, Any] | None, data: Mapping[str, Any], _depth: int = 0) -> bool:
    if not node:
        return True
    if _depth > MAX_CONDITION_DEPTH:
        raise ValueError("condiciones demasiado anidadas")
    if "all" in node:
        return all(evaluate(n, data, _depth + 1) for n in node["all"])
    if "any" in node:
        return any(evaluate(n, data, _depth + 1) for n in node["any"])
    if "not" in node:
        return not evaluate(node["not"], data, _depth + 1)
    return _cmp(node["op"], resolve_path(data, node["field"]), node.get("value"))


# ───────────────────────────── plantillas ─────────────────────────────

_TPL_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.\-]+)\s*\}\}")


def _is_pure_template(v: Any) -> bool:
    return isinstance(v, str) and _TPL_RE.fullmatch(v.strip()) is not None


def render(value: Any, data: Mapping[str, Any]) -> Any:
    if isinstance(value, str):
        if is_secret_ref(value):
            return value  # nunca se plantillan referencias
        if m := _TPL_RE.fullmatch(value.strip()):
            v = resolve_path(data, m[1])  # conserva el tipo (int, list…)
            return None if v is _MISSING else v
        return _TPL_RE.sub(lambda m: "" if (v := resolve_path(data, m[1])) is _MISSING else str(v), value)
    if isinstance(value, Mapping):
        return {k: render(v, data) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, data) for v in value]
    return value


# ───────────────────────────── dependencias ─────────────────────────────


class PluginLookup(Protocol):
    def get(self, plugin_id: str) -> ActionPlugin: ...
    def granted(self, plugin_id: str) -> frozenset[Any]: ...


class EngineEvents(Protocol):
    def execution_update(self, payload: dict[str, Any]) -> None: ...


class LicenseGate(Protocol):
    def execution_block_reason(self, executions_today: int) -> str | None: ...


class _StepFailed(Exception):
    def __init__(self, result: Result) -> None:
        super().__init__(result.error)
        self.result = result


@dataclass
class _RuleGate:
    running: int = 0
    lock: asyncio.Lock | None = None
    sem: asyncio.Semaphore | None = None


# ───────────────────────────── motor ─────────────────────────────


class RuleEngine:
    def __init__(
        self,
        db: Any,  # superifttt.db.Database
        plugins: PluginLookup,
        secrets: SecretResolver,
        redactor: Redactor,
        license_gate: LicenseGate,
        events: EngineEvents,
        services: PluginServices,
        max_concurrency: int = 8,
    ) -> None:
        self._db = db
        self._plugins = plugins
        self._secrets = secrets
        self._redactor = redactor
        self._license = license_gate
        self._events = events
        self._services = services
        self._global_sem = asyncio.Semaphore(max_concurrency)
        # Holgura sobre el semáforo: hilos "zombis" tras un timeout no cooperativo.
        self._executor = ThreadPoolExecutor(max_concurrency + 4, thread_name_prefix="action")
        self._gates: dict[str, _RuleGate] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self.paused = False

    # ------------------------------------------------------------- entrada
    async def submit(self, rule_id: str, event: TriggerEvent) -> int | None:
        """Punto de entrada del scheduler y de rules.run_now. Devuelve execution_id."""
        if self.paused and not event.manual:
            return None
        rec = self._db.rules.get(rule_id)
        if rec is None or (not rec["enabled"] and not event.manual):
            return None
        rule = CompiledRule.from_record(rec)
        gate = self._gate(rule)

        skip_reason = self._license.execution_block_reason(self._db.usage.get_today())
        if skip_reason is None and rule.policy.concurrency == "skip" and gate.running > 0:
            skip_reason = "ALREADY_RUNNING"

        exec_id = self._db.executions.create(rule.id, rule.revision, event.type,
                                             self._redactor.redact_obj(dict(event.payload)))
        if skip_reason:
            self._finish(rule.id, exec_id, "skipped", skip_reason=skip_reason)
            return exec_id

        gate.running += 1  # se reserva YA, para que "skip" vea la ejecución en cola
        task = asyncio.create_task(self._run(rule, gate, event, exec_id), name=f"exec:{exec_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return exec_id

    def _gate(self, rule: CompiledRule) -> _RuleGate:
        g = self._gates.setdefault(rule.id, _RuleGate())
        if rule.policy.concurrency == "queue" and g.lock is None:
            g.lock = asyncio.Lock()
        if rule.policy.concurrency == "parallel" and g.sem is None:
            g.sem = asyncio.Semaphore(rule.policy.max_parallel)
        return g

    # ------------------------------------------------------------ ejecución
    async def _run(self, rule: CompiledRule, gate: _RuleGate, event: TriggerEvent, exec_id: int) -> None:
        extra = {"rule_id": rule.id, "execution_id": exec_id}
        rule_gate = gate.lock or gate.sem or _NullAsyncCtx()
        try:
            async with rule_gate, self._global_sem:
                self._db.executions.mark_running(exec_id)
                self._db.usage.increment_today()
                self._emit(rule.id, exec_id, "running")
                data: dict[str, Any] = {
                    "trigger": dict(event.payload),
                    "now": {"iso": datetime.now().astimezone().isoformat(), "ms": int(time.time() * 1000)},
                    "steps": {},
                }
                async with asyncio.timeout(rule.policy.timeout_s):
                    if not evaluate(rule.conditions, data):
                        self._finish(rule.id, exec_id, "skipped", skip_reason="CONDITIONS_FALSE")
                        return
                    for idx, step in enumerate(rule.steps):
                        result = await self._run_step(rule, exec_id, idx, step, data)
                        data["steps"][step.key] = {"ok": result.ok, "output": dict(result.output),
                                                   "error": result.error}
                        if not result.ok and not step.continue_on_error:
                            raise _StepFailed(result)
                self._finish(rule.id, exec_id, "success")
                log.info("regla «%s» completada", rule.name, extra=extra)
        except TimeoutError:
            self._finish(rule.id, exec_id, "timeout", error_code="RULE_TIMEOUT",
                         error_message=f"superado el límite de {rule.policy.timeout_s} s")
        except _StepFailed as e:
            self._finish(rule.id, exec_id, "failed", error_code=e.result.error_code,
                         error_message=e.result.error)
        except asyncio.CancelledError:
            self._finish(rule.id, exec_id, "cancelled", error_code="ENGINE_SHUTDOWN")
            raise
        except Exception as e:
            log.exception("fallo interno ejecutando la regla", extra=extra)
            self._finish(rule.id, exec_id, "failed", error_code="INTERNAL", error_message=type(e).__name__)
        finally:
            gate.running -= 1

    async def _run_step(self, rule: CompiledRule, exec_id: int, idx: int, step: StepSpec,
                        data: Mapping[str, Any]) -> Result:
        extra = {"rule_id": rule.id, "execution_id": exec_id}
        try:
            plugin = self._plugins.get(step.plugin)
        except KeyError:
            return Result.failure(f"plugin no disponible: {step.plugin}", code="PLUGIN_MISSING")

        manifest = plugin.manifest
        timeout = min(step.timeout_s or manifest.default_timeout_s, manifest.max_timeout_s)
        props = manifest.params_schema.get("properties", {})
        rendered = {k: (v if (props.get(k) or {}).get("x-no-template") else render(v, data))
                    for k, v in step.params.items()}
        if (bad := _template_policy_errors({"id": step.key, "params": step.params}, props)):
            return Result.failure("; ".join(bad), code="INVALID_PARAMS")
        try:
            plugin.validate_params(rendered)
            params, secrets = self._resolve_secrets(manifest.secret_fields(), rendered)
        except ParamsValidationError as e:
            return Result.failure(f"parámetros inválidos: {e}", code="INVALID_PARAMS")
        except SecretNotFound as e:
            return Result.failure(f"secreto no encontrado: {e}", code="SECRET_MISSING")
        except SecretBackendUnavailable as e:
            return Result.failure(str(e), code="SECRET_BACKEND")

        loop = asyncio.get_running_loop()
        attempt = 0
        while True:
            attempt += 1
            step_id = self._db.steps.start(exec_id, step.key, idx, step.plugin, attempt)
            cancel = threading.Event()
            ctx = ExecutionContext(
                rule_id=rule.id, execution_id=exec_id, step_key=step.key, attempt=attempt,
                trigger=MappingProxyType(dict(data["trigger"])),
                steps=MappingProxyType(dict(data["steps"])),
                secrets=MappingProxyType(secrets),
                log=logging.LoggerAdapter(logging.getLogger(f"superifttt.plugin.{step.plugin}"), extra),
                cancel_event=cancel,
                deadline=time.monotonic() + timeout,
                permissions=self._plugins.granted(step.plugin),
                services=self._services,
                _mark_sensitive=self._redactor.register,
            )
            try:
                result = await asyncio.wait_for(
                    loop.run_in_executor(self._executor, _safe_execute, plugin, ctx, params), timeout
                )
            except TimeoutError:
                cancel.set()
                result = Result.failure(f"tiempo agotado ({timeout} s)", code="STEP_TIMEOUT", retryable=True)
            except asyncio.CancelledError:
                cancel.set()
                self._db.steps.finish(step_id, "cancelled", None, "CANCELLED", None)
                raise
            if result.error_code == "CANCELLED" and not cancel.is_set():
                # El plugin vio su plazo agotado antes que wait_for: es un timeout (reintentable),
                # no una cancelación del usuario o del cierre del motor.
                result = Result.failure(f"tiempo agotado ({timeout} s)", code="STEP_TIMEOUT", retryable=True)

            status = "success" if result.ok else ("timeout" if result.error_code == "STEP_TIMEOUT" else "failed")
            self._db.steps.finish(
                step_id, status, self._redactor.redact_obj(dict(result.output)),
                result.error_code, self._redactor.redact(result.error or "") or None,
            )
            if result.ok or not result.retryable or attempt > step.retries:
                return result
            delay = min(step.retry_backoff_s * 2 ** (attempt - 1), MAX_BACKOFF_S)
            delay *= random.uniform(0.8, 1.2)  # noqa: S311 — jitter, no criptografía
            log.warning("paso %s: reintento %d/%d en %.0f s", step.key, attempt, step.retries, delay,
                        extra=extra)
            await asyncio.sleep(delay)

    def _resolve_secrets(self, secret_fields: tuple[str, ...],
                         params: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
        """Quita los campos secretos de params y devuelve sus valores aparte."""
        clean = dict(params)
        resolved: dict[str, str] = {}
        for fname in secret_fields:
            ref_raw = clean.pop(fname, None)
            if not ref_raw:
                continue
            ref = SecretRef.parse(ref_raw)
            value = self._secrets.get(ref)
            self._redactor.register(value)
            self._db.secret_refs.touch(str(ref))
            resolved[fname] = value
        return clean, resolved

    # -------------------------------------------------------------- utilidades
    def _finish(self, rule_id: str, exec_id: int, status: str, *, skip_reason: str | None = None,
                error_code: str | None = None, error_message: str | None = None) -> None:
        if error_message:
            error_message = self._redactor.redact(error_message)[:2000]
        self._db.executions.finish(exec_id, status, skip_reason=skip_reason,
                                   error_code=error_code, error_message=error_message)
        self._db.rules.touch_last_run(rule_id, status)
        self._emit(rule_id, exec_id, status, error_code or skip_reason)

    def _emit(self, rule_id: str, exec_id: int, status: str, code: str | None = None) -> None:
        self._events.execution_update({"execution_id": exec_id, "rule_id": rule_id, "status": status,
                                       "code": code, "ts": int(time.time() * 1000)})

    async def drain(self, timeout: float = 5.0) -> None:
        if self._tasks:
            _, pending = await asyncio.wait(self._tasks, timeout=timeout)
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        self._executor.shutdown(wait=False, cancel_futures=True)


def _safe_execute(plugin: ActionPlugin, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
    """Se ejecuta en el hilo del pool. Nunca lanza."""
    try:
        result = plugin.execute(ctx, params)
    except PluginCancelled as e:
        return Result.failure(str(e), code="CANCELLED")
    except Exception as e:  # el plugin no debe tumbar el motor
        ctx.log.exception("excepción en plugin")
        return Result.failure(f"{type(e).__name__}: {e}", code="PLUGIN_EXCEPTION",
                              retryable=plugin.manifest.retry_on_exception)
    if not isinstance(result, Result):
        return Result.failure("el plugin no devolvió Result", code="PLUGIN_CONTRACT")
    return result


class _NullAsyncCtx:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *exc: object) -> None:
        return None
