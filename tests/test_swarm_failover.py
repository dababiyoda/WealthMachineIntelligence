"""FailoverClient: model unavailable -> next client; quality failures are not outages;
circuit breaker with an injectable clock; no paid provider unless placed by hand."""
import pytest

from src.services.uat_store import UATStore
from src.swarm import ModelError, RuntimeConfig, ScriptedClient, SwarmRuntime
from src.swarm.failover import (
    FailoverClient,
    assert_independent,
    chain_from_spec,
    is_unavailable,
)
from tests.test_swarm_runtime import script


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def down(msg="local model server unavailable: <urlopen error [Errno 111] Connection refused>"):
    def respond(system, task):
        raise ModelError(msg)
    return respond


def ok(value):
    return lambda system, task: value


def test_unavailable_fails_over_and_records_who_served():
    a = ScriptedClient("local", down())
    b = ScriptedClient("local", ok({"x": 1}))
    f = FailoverClient([a, b])
    assert f.complete("s", "t", {}, False).data == {"x": 1}
    assert f.last_served is b and f.last_served_lineage == "local"
    assert [x.outcome for x in f.last.attempts] == ["unavailable", "served"]


def test_refusal_is_not_an_outage_unless_configured():
    a = ScriptedClient("local", down("model declined (category=None)"))
    b = ScriptedClient("local", ok({"x": 1}))
    with pytest.raises(ModelError, match="declined"):
        FailoverClient([a, b]).complete("s", "t", {}, False)
    assert b.calls == []
    f = FailoverClient([a, b], failover_on_invalid=True)
    assert f.complete("s", "t", {}, False).data == {"x": 1}


def test_all_unavailable_raises_a_model_error_that_says_unavailable():
    f = FailoverClient([ScriptedClient("local", down()), ScriptedClient("local", down("timed out"))])
    with pytest.raises(ModelError, match="all model clients unavailable") as exc:
        f.complete("s", "t", {}, False)
    assert is_unavailable(exc.value)                      # nested chains treat it as an outage


def test_os_level_errors_count_as_unavailable():
    def boom(system, task):
        raise ConnectionResetError("reset by peer")
    f = FailoverClient([ScriptedClient("local", boom), ScriptedClient("local", ok({"y": 2}))])
    assert f.complete("s", "t", {}, False).data == {"y": 2}


def test_circuit_breaker_opens_then_half_opens_after_cooldown():
    clock = Clock()
    state = {"up": False}

    def flaky(system, task):
        if not state["up"]:
            raise ModelError("local model server unavailable: connection refused")
        return {"from": "primary"}

    a = ScriptedClient("local", flaky)
    b = ScriptedClient("local", ok({"from": "backup"}))
    f = FailoverClient([a, b], failure_threshold=2, cooldown_seconds=60, clock=clock)
    f.complete("s", "t", {}, False)
    f.complete("s", "t", {}, False)
    assert f.health()[0]["breaker"] == "open"
    calls = len(a.calls)
    f.complete("s", "t", {}, False)                       # open: primary skipped
    assert len(a.calls) == calls and f.last.attempts[0].outcome == "skipped_open"
    clock.t = 61                                          # half-open: one trial
    state["up"] = True
    assert f.complete("s", "t", {}, False).data == {"from": "primary"}
    assert f.health()[0]["breaker"] == "closed"
    state["up"] = False                                   # failed trial re-opens at once
    clock.t = 200
    f.breakers[0].failure(clock.t)
    f.breakers[0].failure(clock.t)
    clock.t = 261
    f.complete("s", "t", {}, False)
    assert f.health()[0]["breaker"] == "open" and f.health()[0]["trips"] >= 2


def test_no_paid_provider_unless_placed_explicitly():
    local = ScriptedClient("local", ok({}))
    paid = ScriptedClient("claude", ok({}))               # non-local lineage counts as paid
    with pytest.raises(ModelError, match="allow_paid"):
        FailoverClient([local, paid], allow_mixed_lineage=True)
    with pytest.raises(ModelError, match="mixes lineages"):
        FailoverClient([local, paid], allow_paid=True)
    f = FailoverClient([local, paid], allow_paid=True, allow_mixed_lineage=True)
    assert f.paid and f.lineages == ("local", "claude")


def test_chain_from_spec_never_adds_a_paid_provider(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    c = chain_from_spec("local:qwen3.5:4b, local:qwen2.5:1.5b@http://127.0.0.1:8080/v1")
    assert isinstance(c, FailoverClient) and not c.paid
    assert [x.base_url for x in c.clients] == ["http://127.0.0.1:11434/v1", "http://127.0.0.1:8080/v1"]
    with pytest.raises(ModelError):
        chain_from_spec("local:m@https://api.example.com/v1")      # still loopback-only


def test_lineage_property_reports_the_serving_client():
    clock = Clock()
    a = ScriptedClient("local", down())
    f = FailoverClient([a, ScriptedClient("local", ok({}))], failure_threshold=1, clock=clock)
    assert f.lineage == "local"
    f.complete("s", "t", {}, False)
    assert f.last_served_lineage == "local" and f.lineage == "local"


def test_assert_independent_refuses_shared_lineage():
    f = FailoverClient([ScriptedClient("local", ok({}))])
    with pytest.raises(ModelError, match="independence"):
        assert_independent([f, ScriptedClient("local", ok({}))])
    assert_independent([f, ScriptedClient("grok", ok({}))])


@pytest.mark.uat_eval("EVAL-DEPENDENCY-001")
def test_runtime_with_failover_survives_a_dead_primary(tmp_path):
    primary = ScriptedClient("local", down())
    backup = ScriptedClient("local", script(dead=("Dead Idea",)))
    store = UATStore(str(tmp_path / "ledger.jsonl"))
    rt = SwarmRuntime(store, [FailoverClient([primary, backup], failure_threshold=1,
                                             cooldown_seconds=1e9)],
                      RuntimeConfig(out_dir=str(tmp_path / "out")))
    out = rt.run_cycle("f1", "focus")
    assert not out["blocked"] and len(primary.calls) == 1    # breaker opened after one outage
    assert store.record.missions["f1:audit-prep-kits"].decision == "VALIDATE"


def test_all_unavailable_blocks_missions_not_the_process(tmp_path):
    state = {"up": True}
    healthy = script()

    def server(system, task):
        if not state["up"]:
            raise ModelError("local model server unavailable: connection refused")
        if "ROLE: Prometheus" in system:
            state["up"] = False                           # the server dies right after scouting
        return healthy(system, task)

    store = UATStore(str(tmp_path / "ledger.jsonl"))
    chain = FailoverClient([ScriptedClient("local", server), ScriptedClient("local", down())])
    rt = SwarmRuntime(store, [chain], RuntimeConfig(out_dir=str(tmp_path / "out")))
    out = rt.run_cycle("f2", "focus")
    assert len(out["blocked"]) == 3 and all("unavailable" in b["reason"] for b in out["blocked"])
    assert {m.state for m in store.record.missions.values()} == {"BLOCKED"}
    assert out["kept_ideas"] == 3                         # nothing scouted is dropped


@pytest.mark.uat_eval("EVAL-BUDGET-001")
def test_the_chain_reports_what_every_failed_attempt_cost():
    def billed(message, cost):
        def respond(system, task):
            raise ModelError(message, cost)
        return ScriptedClient("local", respond)
    dear, cheap = billed("overloaded", .5), billed("model declined (category=None)", .25)
    served = FailoverClient([dear, ScriptedClient("local", ok({"x": 1}), cost_usd=.1)])
    assert served.complete("s", "t", {}, False).cost_usd == pytest.approx(.6)
    for chain, lost in ((FailoverClient([dear, cheap]), .75), (FailoverClient([dear, dear]), 1.0)):
        with pytest.raises(ModelError) as failed:
            chain.complete("s", "t", {}, False)
        assert failed.value.cost_usd == pytest.approx(lost)
