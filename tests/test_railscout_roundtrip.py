"""The real round trip: UAT -> RailScout's own runtime -> UAT.

Uses the RailScout package itself, not a fixture of it. It runs when that
package is importable (installed, or RAILSCOUT_SOURCE points at a checkout)
and is skipped otherwise, so WMI's CI does not depend on an unmerged repo.
"""
import json
import os
import sys

import pytest

src = os.environ.get("RAILSCOUT_SOURCE")
if src:
    sys.path.insert(0, src)
railscout = pytest.importorskip("railscout")

from src.services.uat_store import UATStore  # noqa: E402
from src.swarm import RuntimeConfig, ScriptedClient, SwarmRuntime  # noqa: E402
from src.swarm.feedback import delivery_status  # noqa: E402
from tests.test_swarm_feedback import A, B, C, honest, idea  # noqa: E402


def test_rejected_idea_returns_stronger_and_changes_the_next_decision(tmp_path):
    out, state = str(tmp_path / "out"), str(tmp_path / "railscout")
    outbox = os.path.join(out, "railscout-outbox")
    return_acks = os.path.join(out, "railscout-return-acks")
    store = UATStore(str(tmp_path / "ledger.jsonl"))
    ideas = [idea("Audit Prep", A), idea("Audit Evidence Pool", B, C)]

    def runtime():
        return SwarmRuntime(store, [ScriptedClient("local", honest(ideas))],
                            RuntimeConfig(out_dir=out, railscout_returns_dir=os.path.join(state, "returns")))

    runtime().run_cycle("r1", "f")
    assert store.record.missions["r1:audit-prep"].decision == "KILL"

    first = railscout.cycle(outbox, state, return_ack_dir=return_acks)
    assert len(first["ingest"]["accepted"]) == 2 and first["execution_authority"] is False
    assert delivery_status(out, os.path.join(state, "acks"))["awaiting"] == []   # every message acked, hashes agree
    issued = first["refine"]["issued"]
    assert [i["strengthened"] for i in issued] == [True]

    second = runtime().run_cycle("r2", "f")
    assert second["railscout_feedback"]["accepted"][0]["seeded"]
    assert store.record.missions["r2:audit-prep"].decision == "VALIDATE"

    closing = railscout.cycle(outbox, state, return_ack_dir=return_acks)
    assert closing["return_acks"]["recorded"] == [issued[0]["refinement_id"]]
    assert closing["return_acks"]["sha_mismatch"] == []

    again = railscout.cycle(outbox, state, return_ack_dir=return_acks)      # redelivery is idempotent
    assert again["refine"]["issued"] == [] and again["return_acks"]["recorded"] == []
