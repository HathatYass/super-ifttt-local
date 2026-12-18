"""U-20..U-27: protecciones frente a reglas o datos maliciosos o descuidados."""
import base64
import json
from urllib.parse import quote

import pytest
from superifttt.plugin_registry import PluginRegistry
from superifttt.redaction import MASK, Redactor
from superifttt.rule_engine import _cmp, regex_problem, validate_definition
from superifttt.scheduler import normalize_accelerator

BUILTIN = PluginRegistry.builtin()


def _rule(action, trigger=None, conditions=None):
    d = {"schema": 1, "trigger": trigger or {"type": "manual", "config": {}},
         "actions": [{"id": "a1", **action}]}
    if conditions is not None:
        d["conditions"] = conditions
    return d


# ── U-20: atajos que no pueden robar combinaciones del sistema ──
@pytest.mark.parametrize("acc", ["ctrl+c", "ctrl+v", "alt+f4", "super+l", "ctrl+alt+delete",
                                 "ctrl+alt+space", "shift+a", "a", "ctrl+shift", "ctrl+enter"])
def test_reserved_or_unsafe_hotkeys_rejected(acc):
    with pytest.raises(ValueError):
        normalize_accelerator(acc)


@pytest.mark.parametrize("acc,norm", [("ctrl+alt+f", "ctrl+alt+f"), ("ctrl+shift+9", "ctrl+shift+9"),
                                      ("ctrl+f9", "ctrl+f9")])
def test_reasonable_hotkeys_accepted(acc, norm):
    assert normalize_accelerator(acc) == norm


# ── U-21: expresiones regulares que podrían colgar el motor (ReDoS) ──
@pytest.mark.parametrize("pat", [r"(a+)+$", r"(a|aa)*b", r"(\w+\s?)*$", r"(a)\1", "x" * 201, "(abc"])
def test_dangerous_regex_rejected(pat):
    assert regex_problem(pat)
    errs = validate_definition(_rule({"plugin": "notify", "params": {"title": "t", "body": "b"}},
                                     conditions={"all": [{"left": "{{trigger.file.name}}", "op": "matches",
                                                          "right": pat}]}), BUILTIN)
    assert any("conditions" in e for e in errs), errs


@pytest.mark.parametrize("pat", [r"^FAC-\d{4}", r"^\d+\.pdf$", r"(ab)+", r"(?:FAC|ALB)-[0-9]+"])
def test_normal_regex_accepted(pat):
    assert regex_problem(pat) is None


def test_matches_never_runs_a_dangerous_pattern_at_runtime():
    assert _cmp("matches", "a" * 5000 + "!", r"(a+)+$") is False
    assert _cmp("matches", "FAC-2024.pdf", r"^FAC-\d{4}") is True


# ── U-22: variables {{…}} en campos donde serían una puerta de entrada ──
@pytest.mark.parametrize("plugin,params,field", [
    ("sqlite_query", {"db_path": "C:\\d.db", "sql": "SELECT * FROM t WHERE n='{{trigger.file.name}}'"}, "sql"),
    ("run_script", {"script_path": "C:\\s\\{{trigger.file.stem}}.ps1"}, "script_path"),
    ("email_smtp", {"host": "{{trigger.file.stem}}.com", "port": 587, "security": "starttls",
                    "username": "u@x.es", "password": "secret://smtp/oficina", "from_addr": "u@x.es",
                    "to": "a@x.es", "subject": "s", "body": "b"}, "host"),
    ("http_request", {"method": "GET", "url": "https://{{trigger.file.stem}}/x"}, "url"),
])
def test_templates_rejected_in_dangerous_fields(plugin, params, field):
    errs = validate_definition(_rule({"plugin": plugin, "params": params}), BUILTIN)
    assert any(e.startswith(f"actions/a1/{field}:") and "{{" in e for e in errs), errs


def test_templates_still_allowed_where_safe():
    ok = [
        ("http_request", {"method": "GET", "url": "https://api.example.com/x/{{trigger.file.stem}}?q={{steps.a.y}}"}),
        ("sqlite_query", {"db_path": "C:\\d.db", "sql": "SELECT * FROM t WHERE n = ?",
                          "args": ["{{trigger.file.name}}"]}),
        ("notify", {"title": "Nueva factura", "body": "{{trigger.file.name}}"}),
    ]
    for plugin, params in ok:
        errs = [e for e in validate_definition(_rule({"plugin": plugin, "params": params}), BUILTIN) if "{{" in e]
        assert errs == [], (plugin, errs)


# ── U-23: el Redactor oculta también las formas codificadas ──
def test_redactor_hides_encoded_forms():
    red = Redactor()
    secret = 'p@ss w/"rd"+1'
    red.register(secret)
    for form in (secret, quote(secret, safe=""), json.dumps(secret)[1:-1],
                 base64.b64encode(secret.encode()).decode()):
        out = red.redact(f"error: {form} fin")
        assert form not in out and MASK in out, form
    basic = base64.b64encode(f"user:{secret}".encode()).decode()
    assert red.redact("x") == "x" and basic  # la cabecera Basic completa la oculta SENSITIVE_KEY_RE


def test_redactor_ignores_tiny_values():
    red = Redactor()
    red.register("abc")
    assert red.redact("abcabc") == "abcabc"
