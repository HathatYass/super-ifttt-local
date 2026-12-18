"""U-01..U-03: árbol de condiciones (sin eval) y plantillas {{ruta}}."""
import pytest
from superifttt.rule_engine import MAX_CONDITION_DEPTH, evaluate, render

DATA = {"trigger": {"name": "Factura_0042.PDF", "size": 2048, "tags": ["a", "b"], "empty": ""},
        "now": {"ms": 1}, "steps": {"a1": {"output": {"text": "IBAN ES12", "n": 3}}}}


@pytest.mark.parametrize(("op", "field", "value", "expected"), [
    ("eq", "trigger.size", 2048, True),
    ("ne", "trigger.size", 1, True),
    ("gt", "trigger.size", 1000, True),
    ("lte", "trigger.size", "2048", True),          # numérico aunque llegue como texto
    ("gt", "trigger.name", 5, False),               # no numérico → falso, nunca excepción
    ("contains", "trigger.name", "0042", True),
    ("not_contains", "trigger.name", "xyz", True),
    ("starts_with", "trigger.name", "Factura", True),
    ("ends_with", "trigger.name", ".pdf", True),    # extensiones: sin distinguir mayúsculas
    ("matches", "trigger.name", r"_\d{4}\.", True),
    ("matches", "trigger.name", "a" * 201, False),  # patrón demasiado largo → falso
    ("in", "trigger.size", [1, 2048], True),
    ("exists", "trigger.size", None, True),
    ("exists", "trigger.nope", None, False),
    ("is_empty", "trigger.empty", None, True),
    ("eq", "trigger.nope", None, False),            # campo ausente nunca es igual a nada
    ("eq", "trigger.tags.1", "b", True),            # índices de lista
])
def test_leaf_operators(op, field, value, expected):
    assert evaluate({"field": field, "op": op, "value": value}, DATA) is expected


def test_tree_all_any_not():
    tree = {"all": [
        {"field": "trigger.name", "op": "ends_with", "value": ".pdf"},
        {"any": [{"field": "trigger.size", "op": "lt", "value": 10},
                 {"not": {"field": "trigger.tags", "op": "is_empty"}}]},
    ]}
    assert evaluate(tree, DATA) is True
    assert evaluate({"not": tree}, DATA) is False


def test_empty_conditions_pass():
    assert evaluate(None, DATA) is True
    assert evaluate({}, DATA) is True
    assert evaluate({"all": []}, DATA) is True
    assert evaluate({"any": []}, DATA) is False


def test_depth_limit():
    node = {"field": "trigger.size", "op": "exists"}
    for _ in range(MAX_CONDITION_DEPTH + 2):
        node = {"not": node}
    with pytest.raises(ValueError):
        evaluate(node, DATA)


def test_template_pure_keeps_type_and_mixed_is_string():
    assert render("{{trigger.size}}", DATA) == 2048
    assert render("{{ steps.a1.output.text }}", DATA) == "IBAN ES12"
    assert render("Tam: {{trigger.size}} B", DATA) == "Tam: 2048 B"
    assert render("{{trigger.nope}}", DATA) is None
    assert render("x{{trigger.nope}}y", DATA) == "xy"
    assert render({"a": ["{{steps.a1.output.n}}"]}, DATA) == {"a": [3]}


def test_template_never_renders_secret_refs_nor_code():
    assert render("secret://smtp/oficina", DATA) == "secret://smtp/oficina"
    assert render("{{__class__}}", DATA) is None
    assert render("{{trigger.name.__class__}}", DATA) is None
