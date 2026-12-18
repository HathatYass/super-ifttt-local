"""U-04..U-06: validación de definiciones al guardar."""
from superifttt.rule_engine import validate_definition


def _defn(**over):
    d = {"schema": 1, "trigger": {"type": "manual", "config": {}},
         "actions": [{"id": "a1", "plugin": "echo", "params": {"msg": "hola"}}]}
    d.update(over)
    return d


def test_valid(registry):
    assert validate_definition(_defn(), registry) == []


def test_structure_errors_have_paths(registry):
    errs = validate_definition(_defn(actions=[]), registry)
    assert errs and errs[0].startswith("actions")
    assert validate_definition(_defn(extra=1), registry)


def test_unknown_plugin_and_duplicate_ids(registry):
    errs = validate_definition(_defn(actions=[
        {"id": "a1", "plugin": "nope_plugin", "params": {}},
        {"id": "a1", "plugin": "echo", "params": {}},
    ]), registry)
    assert any("duplicados" in e for e in errs)
    assert any("actions/a1: plugin desconocido" in e for e in errs)


def test_plaintext_secret_rejected(registry):
    errs = validate_definition(_defn(actions=[
        {"id": "a1", "plugin": "echo", "params": {"password": "hunter22"}}]), registry)
    assert errs == ["actions/a1/password: debe ser una referencia secret://"]


def test_secret_ref_outside_secret_field_rejected(registry):
    errs = validate_definition(_defn(actions=[
        {"id": "a1", "plugin": "echo", "params": {"msg": "secret://smtp/oficina"}}]), registry)
    assert errs == ["actions/a1/msg: secret:// solo en campos secretos"]


def test_secret_ref_accepted(registry):
    assert validate_definition(_defn(actions=[
        {"id": "a1", "plugin": "echo", "params": {"password": "secret://smtp/oficina"}}]), registry) == []


def test_trigger_semantics(registry):
    assert validate_definition(_defn(trigger={"type": "cron", "config": {"expr": "nope"}}), registry)
    assert validate_definition(_defn(trigger={"type": "interval", "config": {"seconds": 5}}), registry)
    assert validate_definition(_defn(trigger={"type": "hotkey", "config": {"accelerator": "F"}}), registry)
    assert validate_definition(_defn(trigger={"type": "cron", "config": {"expr": "0 9 * * 1-5"}}), registry) == []


def test_pure_template_skips_type_check_at_save(registry):
    # "{{trigger.size}}" puede ser número en ejecución: no se tipa al guardar
    assert validate_definition(_defn(actions=[
        {"id": "a1", "plugin": "slow", "params": {"s": "{{trigger.size}}"}}]), registry) == []


def test_malformed_secret_ref_rejected_at_save(registry):
    errs = validate_definition(_defn(actions=[
        {"id": "a1", "plugin": "echo", "params": {"password": "secret://SMTP/Oficina"}}]), registry)
    assert errs == ["actions/a1/password: debe ser una referencia secret://"]
