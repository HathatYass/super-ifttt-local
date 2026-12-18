"""U-07..U-16: motor de reglas — ejecución, secretos, reintentos, timeouts, concurrencia."""
import asyncio
import logging

import pytest
import superifttt.rule_engine as re_mod
from superifttt.redaction import MASK, RedactionFilter
from superifttt.scheduler import TriggerEvent

from fakes import EchoPlugin, FlakyPlugin, SlowPlugin

EV = TriggerEvent(type="manual", payload={"file": "a.pdf"}, manual=True)


async def test_success_with_template_from_trigger_and_previous_step(harness):
    rid = harness.add_rule([
        {"id": "a1", "plugin": "echo", "params": {"msg": "fichero {{trigger.file}}"}},
        {"id": "a2", "plugin": "echo", "params": {"msg": "{{steps.a1.output.msg}}!"}},
    ])
    rec = await harness.wait(await harness.engine.submit(rid, EV))
    assert rec["status"] == "success"
    assert [s["output"]["msg"] for s in rec["steps"]] == ["fichero a.pdf", "fichero a.pdf!"]
    statuses = [u["status"] for u in harness.events.updates]
    assert statuses == ["running", "success"]


async def test_conditions_false_is_skipped_without_running_steps(harness):
    rid = harness.add_rule([{"id": "a1", "plugin": "echo", "params": {}}],
                           conditions={"field": "trigger.file", "op": "ends_with", "value": ".xlsx"})
    rec = await harness.wait(await harness.engine.submit(rid, EV))
    assert (rec["status"], rec["skip_reason"], rec["steps"]) == ("skipped", "CONDITIONS_FALSE", [])


async def test_secret_resolved_into_ctx_and_never_in_params_logs_or_db(harness, caplog):
    flt = RedactionFilter(harness.redactor)
    caplog.handler.addFilter(flt)
    rid = harness.add_rule([{"id": "a1", "plugin": "echo",
                             "params": {"msg": "x", "password": "secret://smtp/oficina"}}],
                           refs={"secret://smtp/oficina"})
    with caplog.at_level(logging.INFO):
        rec = await harness.wait(await harness.engine.submit(rid, EV))
    assert rec["status"] == "success"
    params, secrets = EchoPlugin.seen[0]
    assert "password" not in params                       # el plugin no ve la referencia
    assert secrets == {"password": "S3cr3t-Valor!"}       # recibe el valor en ctx.secrets
    assert "S3cr3t-Valor!" not in caplog.text and MASK in caplog.text
    dump = "\n".join(harness.db.conn.iterdump())
    assert "S3cr3t-Valor!" not in dump
    assert harness.db.conn.execute(
        "SELECT last_used_at FROM secrets_refs WHERE ref='secret://smtp/oficina'").fetchone()[0]


async def test_missing_secret_fails_step_cleanly(harness):
    rid = harness.add_rule([{"id": "a1", "plugin": "echo", "params": {"password": "secret://smtp/nope"}}],
                           refs={"secret://smtp/nope"})
    rec = await harness.wait(await harness.engine.submit(rid, EV))
    assert rec["status"] == "failed" and rec["error_code"] == "SECRET_MISSING"
    assert EchoPlugin.seen == []


async def test_retries_with_backoff_until_success(harness, monkeypatch):
    monkeypatch.setattr(re_mod, "MAX_BACKOFF_S", 0)
    rid = harness.add_rule([{"id": "a1", "plugin": "flaky", "params": {}, "retries": 3}])
    rec = await harness.wait(await harness.engine.submit(rid, EV))
    assert rec["status"] == "success"
    assert [s["attempt"] for s in rec["steps"]] == [1, 2, 3]
    assert [s["status"] for s in rec["steps"]] == ["failed", "failed", "success"]


async def test_retries_exhausted(harness, monkeypatch):
    monkeypatch.setattr(re_mod, "MAX_BACKOFF_S", 0)
    FlakyPlugin.fail_times = 99
    rid = harness.add_rule([{"id": "a1", "plugin": "flaky", "params": {}, "retries": 1}])
    rec = await harness.wait(await harness.engine.submit(rid, EV))
    assert rec["status"] == "failed" and rec["error_code"] == "NET" and len(rec["steps"]) == 2


async def test_continue_on_error_and_plugin_exception_isolated(harness):
    rid = harness.add_rule([
        {"id": "a1", "plugin": "boom", "params": {}, "continue_on_error": True},
        {"id": "a2", "plugin": "echo", "params": {"msg": "a1 ok={{steps.a1.ok}}"}},
    ])
    rec = await harness.wait(await harness.engine.submit(rid, EV))
    assert rec["status"] == "success"
    assert rec["steps"][0]["error_code"] == "PLUGIN_EXCEPTION"
    assert rec["steps"][1]["output"]["msg"] == "a1 ok=False"


async def test_step_timeout_cancels_cooperatively(harness):
    rid = harness.add_rule([{"id": "a1", "plugin": "slow", "params": {"s": 5}, "timeout_s": 1}])
    rec = await harness.wait(await harness.engine.submit(rid, EV))
    assert rec["status"] == "failed" and rec["error_code"] == "STEP_TIMEOUT"
    await asyncio.sleep(0.1)
    assert SlowPlugin.running == 0  # el hilo vio cancel_event y salió


async def test_rule_timeout(harness):
    rid = harness.add_rule([{"id": f"a{i}", "plugin": "slow", "params": {"s": 0.6}} for i in range(3)],
                           policy={"timeout_s": 1})
    rec = await harness.wait(await harness.engine.submit(rid, EV))
    assert rec["status"] == "timeout" and rec["error_code"] == "RULE_TIMEOUT"


async def test_concurrency_skip(harness):
    rid = harness.add_rule([{"id": "a1", "plugin": "slow", "params": {"s": 0.3}}], policy={"concurrency": "skip"})
    e1 = await harness.engine.submit(rid, EV)
    e2 = await harness.engine.submit(rid, EV)
    assert (await harness.wait(e2))["skip_reason"] == "ALREADY_RUNNING"
    assert (await harness.wait(e1))["status"] == "success"


async def test_concurrency_queue_serializes(harness):
    rid = harness.add_rule([{"id": "a1", "plugin": "slow", "params": {"s": 0.15}}], policy={"concurrency": "queue"})
    ids = [await harness.engine.submit(rid, EV) for _ in range(3)]
    for i in ids:
        assert (await harness.wait(i))["status"] == "success"
    assert SlowPlugin.peak == 1


async def test_concurrency_parallel_respects_max_parallel(harness):
    rid = harness.add_rule([{"id": "a1", "plugin": "slow", "params": {"s": 0.3}}],
                           policy={"concurrency": "parallel", "max_parallel": 2})
    ids = [await harness.engine.submit(rid, EV) for _ in range(4)]
    for i in ids:
        assert (await harness.wait(i))["status"] == "success"
    assert SlowPlugin.peak == 2


async def test_license_block_and_pause(harness):
    rid = harness.add_rule([{"id": "a1", "plugin": "echo", "params": {}}])
    harness.license.block = "LICENSE_DAILY_LIMIT"
    rec = await harness.wait(await harness.engine.submit(rid, EV))
    assert (rec["status"], rec["skip_reason"]) == ("skipped", "LICENSE_DAILY_LIMIT")
    harness.license.block = None
    harness.engine.paused = True
    assert await harness.engine.submit(rid, TriggerEvent(type="cron")) is None  # automático: ignorado
    assert await harness.engine.submit(rid, EV) is not None                     # manual: sí


async def test_disabled_rule_ignored_unless_manual(harness):
    rid = harness.add_rule([{"id": "a1", "plugin": "echo", "params": {}}])
    harness.db.rules.set_enabled(rid, False)
    assert await harness.engine.submit(rid, TriggerEvent(type="cron")) is None


async def test_usage_counter_increments(harness):
    rid = harness.add_rule([{"id": "a1", "plugin": "echo", "params": {}}])
    for _ in range(2):
        await harness.wait(await harness.engine.submit(rid, EV))
    assert harness.db.usage.get_today() == 2


async def test_drain_cancels_running(harness):
    rid = harness.add_rule([{"id": "a1", "plugin": "slow", "params": {"s": 0.9}}])
    eid = await harness.engine.submit(rid, EV)
    await asyncio.sleep(0.1)
    await harness.engine.drain(timeout=0.05)
    rec = harness.db.executions.get(eid)
    assert rec["status"] == "cancelled" and rec["error_code"] == "ENGINE_SHUTDOWN"


@pytest.mark.parametrize("bad", [None, 42])
def test_safe_execute_contract(bad, registry):
    from superifttt.plugin_base import ActionPlugin
    from superifttt.rule_engine import _safe_execute

    class Bad(ActionPlugin):
        manifest = registry.get("echo").manifest

        def execute(self, ctx, params):
            return bad

    assert _safe_execute(Bad(), None, {}).error_code == "PLUGIN_CONTRACT"
