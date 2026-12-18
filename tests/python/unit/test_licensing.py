"""U-17..U-25: licencias Ed25519 offline, machine_id tolerante, gracia por reloj atrasado."""
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from superifttt.licensing import DAY_MS, GRACE_UPTIME_S, LicenseError, LicenseManager, LicenseMode, required_matches

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools" / "license-issuer"))
from issue import build_token, decode_machine_code  # noqa: E402

T0 = 1_780_000_000_000  # ms
MID = {"guid": "g1", "cpu": "c1", "board": "b1", "disk": "d1"}


class Store(dict):
    def get(self, k, d=None):
        return super().get(k, d)

    def set(self, k, v):
        self[k] = v

    def delete(self, k):
        self.pop(k, None)


class Clock:
    def __init__(self):
        self.ms, self.mono = T0, 0.0

    def __call__(self):
        return self.ms


@pytest.fixture(scope="module")
def keys():
    k = Ed25519PrivateKey.generate()
    priv = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                           serialization.NoEncryption())
    pub = k.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    return priv, pub


class MemMarker:
    def __init__(self):
        self.v = None

    def get(self):
        return self.v

    def set(self, ms):
        self.v = ms


@pytest.fixture
def env(keys):
    clock, store = Clock(), Store()
    comps = dict(MID)

    def mk():
        return LicenseManager(store, public_key_pem=keys[1], clock_ms=clock,
                              monotonic=lambda: clock.mono, components_provider=lambda: dict(comps),
                              trial_marker=marker)
    marker = MemMarker()
    return clock, store, comps, mk


def token(keys, mid=MID, days=365, plan="basic", now=T0 // 1000):
    return build_token(keys[0], mid=mid, customer="Gestoría López SL", customer_id="C-1",
                       plan=plan, days=days, now=now)


def test_trial_counts_down_then_expires(env):
    clock, store, _, mk = env
    st = mk().evaluate()
    assert st.mode is LicenseMode.TRIAL and st.trial_days_left == 14 and store["trial_started_at"] == T0
    clock.ms = T0 + 13 * DAY_MS + 1
    assert mk().evaluate().trial_days_left == 1
    clock.ms = T0 + 14 * DAY_MS
    st = mk().evaluate()
    assert st.mode is LicenseMode.EXPIRED and not st.can_execute and st.read_only


def test_activate_valid_license(env, keys):
    _, store, _, mk = env
    m = mk()
    st = m.activate(token(keys))
    assert st.mode is LicenseMode.LICENSED and st.plan == "basic" and st.limits.max_rules == 25
    assert store["license_jwt"] and "license_checked_at" in store


def test_machine_code_roundtrip_with_issuer(env, keys):
    _, _, _, mk = env
    m = mk()
    assert decode_machine_code(m.machine_code()) == MID
    assert m.activate(token(keys, mid=decode_machine_code(m.machine_code()))).mode is LicenseMode.LICENSED


def test_tolerates_one_component_change_not_two(env, keys):
    _, store, comps, mk = env
    mk().activate(token(keys))
    comps["disk"] = "nuevo-disco"
    assert mk().evaluate().mode is LicenseMode.LICENSED
    comps["board"] = "nueva-placa"
    st = mk().evaluate()
    assert st.mode is LicenseMode.INVALID and st.reason == "other_machine"


@pytest.mark.parametrize(("n", "need"), [(1, 1), (2, 2), (3, 2), (4, 3)])
def test_required_matches(n, need):
    assert required_matches(n) == need


def test_other_machine_rejected_on_activate(env, keys):
    with pytest.raises(LicenseError, match="otro equipo"):
        env[3]().activate(token(keys, mid={"guid": "x", "cpu": "y", "board": "z", "disk": "w"}))


def test_forged_and_wrong_key_rejected(env, keys):
    _, store, _, mk = env
    other = Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    forged = build_token(other, mid=MID, customer="x", customer_id="x", plan="business", days=9999, now=T0 // 1000)
    with pytest.raises(LicenseError):
        mk().activate(forged)
    good = token(keys)
    head, body, sig = good.split(".")
    with pytest.raises(LicenseError):
        mk().activate(".".join([head, body[:-2] + ("A" if body[-2] != "A" else "B") + body[-1], sig]))
    store["license_jwt"] = forged
    assert mk().evaluate().mode is LicenseMode.INVALID


def test_expired_license(env, keys):
    clock, _, _, mk = env
    mk().activate(token(keys, days=30))
    clock.ms = T0 + 31 * DAY_MS
    assert mk().evaluate().mode is LicenseMode.EXPIRED


def test_clock_rollback_enters_readonly_grace_then_locks(env, keys):
    clock, store, _, mk = env
    m = mk()
    m.activate(token(keys, days=30))
    clock.ms = T0 + 10 * DAY_MS
    m.evaluate()                                    # last_seen = día 10
    clock.ms = T0 + 2 * DAY_MS                      # reloj atrasado 8 días
    st = m.evaluate()
    assert st.mode is LicenseMode.GRACE_READONLY and st.can_execute and st.read_only
    assert st.reason == "clock_rollback" and st.grace_remaining_s == GRACE_UPTIME_S
    # 7 días de USO (monotónico), no de reloj de pared
    clock.mono += GRACE_UPTIME_S + 1
    st = m.tick()
    assert st.mode is LicenseMode.LOCKED and not st.can_execute


def test_small_backward_drift_is_tolerated(env, keys):
    clock, _, _, mk = env
    m = mk()
    m.evaluate()
    clock.ms = T0 - 23 * 3600 * 1000
    assert m.evaluate().mode is LicenseMode.TRIAL


def test_rollback_does_not_extend_trial(env):
    clock, _, _, mk = env
    m = mk()
    m.evaluate()
    clock.ms = T0 + 15 * DAY_MS
    m.evaluate()                                    # caducada; last_seen = día 15
    clock.ms = T0 + 1 * DAY_MS                      # intenta "volver" al día 1
    assert m.evaluate().mode is LicenseMode.EXPIRED  # max(now, last_seen) (S-05)


def test_fixing_clock_exits_grace(env, keys):
    clock, store, _, mk = env
    m = mk()
    m.evaluate()
    clock.ms = T0 - 3 * DAY_MS
    assert m.evaluate().mode is LicenseMode.GRACE_READONLY
    clock.ms = T0 + 1000
    assert m.evaluate().mode is LicenseMode.TRIAL and "license_grace_started_at" not in store


def test_plan_limits_gate(env, keys):
    _, _, _, mk = env
    m = mk()
    m.activate(token(keys))                          # basic: 25 reglas, 4 plugins, 2000/día
    assert m.rule_block_reason(25, 4) is None
    assert "25 reglas" in m.rule_block_reason(26, 1)
    assert "4 tipos" in m.rule_block_reason(1, 5)
    assert m.execution_block_reason(1999) is None
    assert m.execution_block_reason(2000) == "LICENSE_DAILY_LIMIT"


def test_business_plan_unlimited(env, keys):
    m = env[3]()
    m.activate(token(keys, plan="business"))
    assert m.rule_block_reason(10_000, 500) is None and m.execution_block_reason(10**9) is None


def test_trial_survives_deleting_the_database(env):
    """S-10: la fecha vive también en el registro; gana la más antigua."""
    clock, store, comps, mk = env
    mk().evaluate()
    clock.ms += 15 * 86_400_000
    store.clear()  # el usuario borra %APPDATA%\\SuperIFTTT
    st = mk().evaluate()
    assert st.mode is LicenseMode.EXPIRED and st.reason == "trial_expired"
    assert store["trial_started_at"] == T0  # la base de datos se repara sola


def test_trial_marker_repaired_from_database(env, keys):
    clock, store, comps, _ = env
    store["trial_started_at"] = T0
    m = MemMarker()
    LicenseManager(store, public_key_pem=keys[1], clock_ms=clock, monotonic=lambda: clock.mono,
                   components_provider=lambda: dict(MID), trial_marker=m).evaluate()
    assert m.v == T0
