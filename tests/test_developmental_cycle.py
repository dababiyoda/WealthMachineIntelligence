"""The founder's required demonstration (2026-12-15), as one executable cycle.

discover -> evaluate competing strategies -> preserve every disposition ->
refine a rejected idea through RailScout -> commercial rehearsal ->
verify (reconcile) -> retain capability -> survive interruption ->
use what was learned to improve the next cycle.

Everything is consequence-inert: scripted models, test-mode payments,
simulated buyers, no sends. RailScout's own runtime is used when it is
importable (RAILSCOUT_SOURCE); otherwise its v1 return is built by the
contract fixture, so this runs in WMI's CI either way.
"""
import json
import os
import sys

import pytest

from src.services.uat_store import UATStore
from src.swarm import RuntimeConfig, ScriptedClient, SwarmRuntime
from src.swarm.capabilities import CapabilityRegistry
from src.swarm.feedback import Knowledge
from tests.test_swarm_feedback import A, B, C, _put, honest, idea, refinement

if os.environ.get("RAILSCOUT_SOURCE"):
    sys.path.insert(0, os.environ["RAILSCOUT_SOURCE"])
try:
    import railscout
except ImportError:                                   # pragma: no cover - depends on the checkout
    railscout = None


def _index(out, run):
    with open(os.path.join(out, "railscout-outbox", run, "index.json")) as fh:
        return {e["idea"]: e for e in json.load(fh)}


def test_full_developmental_cycle(tmp_path):
    out, state = str(tmp_path / "out"), str(tmp_path / "railscout")
    returns = os.path.join(state, "returns")
    ledger = str(tmp_path / "ledger.jsonl")
    ideas = [idea("Audit Prep", A), idea("Audit Evidence Pool", B, C)]
    inner, calls = honest(ideas), {"n": 0}

    def power_cut_on_call_12(system, task):
        calls["n"] += 1
        if calls["n"] == 12:
            raise KeyboardInterrupt("power cut")
        return inner(system, task)

    def runtime(fn=inner):
        return SwarmRuntime(UATStore(ledger), [ScriptedClient("local", fn)],
                            RuntimeConfig(out_dir=out, railscout_returns_dir=returns))

    # 1-3. Discover and evaluate two competing strategies; the cycle is cut off mid-mission.
    with pytest.raises(KeyboardInterrupt):
        runtime(power_cut_on_call_12).run_cycle("r1", "clinic compliance")
    assert UATStore(ledger).record.missions["r1:audit-evidence-pool"].state == "RUNNING"

    # 4. Survive interruption: a fresh process resumes the same cycle and finishes it.
    r1 = runtime().run_cycle("r1", "clinic compliance")
    missions = UATStore(ledger).record.missions
    assert missions["r1:audit-prep"].decision == "KILL"
    assert missions["r1:audit-evidence-pool"].decision == "VALIDATE"
    dispositions = {k: v["disposition"] for k, v in _index(out, "r1").items()}
    assert dispositions == {"audit-prep": "REJECTED", "audit-evidence-pool": "ACCEPTED"}  # every idea kept

    # 5. Commercial rehearsal of the winner: test-mode money, reconciled, never COMMIT.
    [reh] = r1["rehearsals"]
    assert reh["reconciled"] is True
    assert missions[reh["rehearsal_id"]].decision != "COMMIT"

    # 6. Capability retained as reusable SOPs.
    registry = CapabilityRegistry(os.path.join(out, "capabilities.jsonl"), out)
    retained = registry.summary()
    assert retained and json.dumps(retained)

    # 7. Refine the rejected idea through RailScout.
    if railscout is not None:
        railscout.cycle(os.path.join(out, "railscout-outbox"), state,
                        return_ack_dir=os.path.join(out, "railscout-return-acks"))
    else:
        with open(os.path.join(out, "railscout-outbox", "r1", "audit-prep.json")) as fh:
            _put(returns, refinement(json.load(fh), [B]))

    # 8. The next cycle is better: the refined idea passes, and the rehearsal reuses SOPs.
    r2 = runtime().run_cycle("r2", "clinic compliance")
    missions = UATStore(ledger).record.missions
    assert r2["seeded"] == ["r2:audit-prep"]
    assert missions["r2:audit-prep"].decision == "VALIDATE"
    reused = [r for r in r2["rehearsals"] if r["reused_capabilities"]]
    assert reused, "the second rehearsal should reuse capabilities retained by the first"
    assert Knowledge(out).pending_seeds() == []                 # the seed was used once
    assert r2["spent_usd"] == 0
