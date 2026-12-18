"""U-26..U-30: redactor, referencias secret://, resolvers."""
import logging
import sys

import pytest
from superifttt.redaction import MASK, RedactionFilter, Redactor
from superifttt.secret_resolver import (
    InMemoryResolver,
    LinuxSecretServiceResolver,
    MacOSKeychainResolver,
    SecretNotFound,
    SecretRef,
    get_secret_resolver,
    is_secret_ref,
)


def test_redacts_registered_values_longest_first():
    r = Redactor()
    r.register("abcd")
    r.register("abcdef-token")
    assert r.redact("x abcdef-token y abcd") == f"x {MASK} y {MASK}"


def test_short_values_not_registered():
    r = Redactor()
    r.register("ab")
    assert r.redact("ab") == "ab"


def test_redact_obj_by_key_and_value():
    r = Redactor()
    r.register("v4lor-secreto")
    out = r.redact_obj({"Authorization": "Bearer x", "api_key": "k", "body": ["hay v4lor-secreto"],
                        "password": "", "n": 3})
    assert out == {"Authorization": MASK, "api_key": MASK, "body": [f"hay {MASK}"], "password": "", "n": 3}


def test_logging_filter_redacts_args_and_message(caplog):
    r = Redactor()
    r.register("pw-123456")
    caplog.handler.addFilter(RedactionFilter(r))
    logging.getLogger("t").warning("login con %s", "pw-123456")
    logging.getLogger("t").warning("directo pw-123456")
    assert "pw-123456" not in caplog.text and caplog.text.count(MASK) == 2


@pytest.mark.parametrize(("raw", "ok"), [
    ("secret://smtp/oficina", True), ("secret://http/api.v2", True),
    ("secret://SMTP/x", False), ("secret://smtp/", False), ("secret:/smtp/x", False),
    ("secret://smtp/a/b", False), ("secret://smtp/" + "a" * 65, False),
])
def test_secret_ref_grammar(raw, ok):
    assert is_secret_ref(raw) is raw.startswith("secret://")  # prefijo: detecta refs mal formadas
    if ok:
        assert str(SecretRef.parse(raw)) == raw
    else:
        with pytest.raises(ValueError):
            SecretRef.parse(raw)


def test_memory_resolver_and_factory(monkeypatch):
    r = InMemoryResolver()
    ref = SecretRef.parse("secret://smtp/x")
    r.set(ref, "v")
    assert r.get(ref) == "v" and r.exists(ref)
    r.delete(ref)
    with pytest.raises(SecretNotFound):
        r.get(ref)
    monkeypatch.setenv("SUPERIFTTT_SECRETS", "memory")
    assert isinstance(get_secret_resolver(), InMemoryResolver)


@pytest.mark.skipif(sys.platform == "win32", reason="stubs no-Windows")
@pytest.mark.parametrize("cls", [MacOSKeychainResolver, LinuxSecretServiceResolver])
def test_non_windows_stubs_fail_loudly(cls):
    from superifttt.secret_resolver import SecretBackendUnavailable
    with pytest.raises((SecretBackendUnavailable, NotImplementedError)):
        cls().get(SecretRef.parse("secret://smtp/x"))
