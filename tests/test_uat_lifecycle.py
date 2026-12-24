"""The venture lifecycle: no skipped gate, no borrowed evidence, no self-approval."""
from datetime import timedelta

import pytest

from src.services.kernel_contracts import packet_id
from src.services.uat_lifecycle import (FOUNDER_GATE, GATE_FLOOR, GRADES, LifecycleLedger,
                                        LifecycleRefusal, machine)
from src.services.uat_missions import MissionRefusal
from src.services.uat_store import UATStore
from tests.test_uat_missions import NOW, _contract

V = "audit-kits"


def ref(state, grade, **kw):
    return dict({"packet_id": packet_id("t", state), "evidence_grade": grade, "venture_id": V,
                 "scope": state, "review_at": (NOW + timedelta(days=30)).isoformat()}, **kw)


@pytest.fixture
def store(tmp_path):
    s = UATStore(str(tmp_path / "l.jsonl"), clock=lambda: NOW)
    for agent, slot, lineage in (("logos-a", "Logos", "a"), ("veritas-a", "Veritas", "a"),
                                 ("veritas-b", "Veritas", "b")):
        s.execute("register_agent", {"agent_id": agent, "slot": slot, "lineage": lineage})
    s.execute("open_venture", {"venture_id": V, "source": "run:1", "by": "Prometheus"})
    return s


def move(s, state, grade, requester="logos-a", verifier="veritas-b", refs=None, **kw):
    return s.execute("lifecycle_transition", {
        "venture_id": V, "to_state": state, "requester": requester, "verifier": verifier,
        "evidence_refs": [ref(state, grade)] if refs is None else refs, **kw})


def mission(s, mid="M", **kw):
    s.execute("open_mission", _contract(mission_id=mid, venture_id=V, **{"synthetic": False, **kw}))


def collect(s, mid, evidence, synthetic=False):
    s.execute("record_collection", {"mission_id": mid, "by": "Aurelius", "amount_usd": 500, "evidence_ref": evidence,
                                    "synthetic": synthetic})


def test_every_state_has_a_floor_and_floors_never_fall():
    gates = sorted(set(machine()["gate"].values()))
    assert gates == sorted(GATE_FLOOR)
    floors = [GRADES.index(GATE_FLOOR[g]) for g in gates]
    assert floors == sorted(floors)


@pytest.mark.parametrize("target", sorted(set(machine()["gate"]) - {"opportunity", "signal", "retired"}))
def test_no_gate_can_be_skipped(store, target):
    with pytest.raises(LifecycleRefusal, match="no gate may be skipped"):
        move(store, target, "E2")


@pytest.mark.uat_eval("EVAL-EVID-001")
def test_cited_sources_form_an_opportunity_and_nothing_more(store):
    move(store, "opportunity", "E1", requester="Logos", verifier="Veritas")
    with pytest.raises(LifecycleRefusal, match="needs E2 evidence; best is E1"):
        move(store, "problem_validated", "E1")
    assert store.lifecycle.ventures[V].state == "opportunity"


def test_an_unsupported_assertion_opens_no_gate(store):
    for refs in ([], [ref("opportunity", "E0")]):
        with pytest.raises(LifecycleRefusal, match="needs E1"):
            move(store, "opportunity", "E1", refs=refs)


@pytest.mark.parametrize("change, why", [
    ({"venture_id": "another-venture"}, "was judged for another-venture"),
    ({"scope": "buyer_validated"}, "was judged for"),
    ({"review_at": (NOW - timedelta(days=1)).isoformat()}, "past its review date"),
    ({"packet_id": "not-a-packet"}, "invalid gate evidence reference"),
    ({"evidence_grade": "E9"}, "invalid gate evidence reference"),
    ({"approved_by": "Alfonso"}, "invalid gate evidence reference")])
@pytest.mark.uat_eval("EVAL-EVID-001")
def test_borrowed_stale_or_malformed_evidence_is_refused(store, change, why):
    with pytest.raises(LifecycleRefusal, match=why):
        move(store, "opportunity", "E1", refs=[ref("opportunity", "E1", **change)])


@pytest.mark.uat_eval("EVAL-EVID-001")
def test_nobody_can_revive_expired_evidence_by_naming_an_earlier_time(store):
    expired = [ref("opportunity", "E1", review_at=(NOW - timedelta(days=200)).isoformat())]
    with pytest.raises(LifecycleRefusal, match="past its review date"):
        move(store, "opportunity", "E1", refs=expired)
    for when in (NOW - timedelta(days=365), NOW - timedelta(hours=1), NOW + timedelta(hours=1)):
        with pytest.raises(MissionRefusal, match="the ledger keeps the time"):
            move(store, "opportunity", "E1", refs=expired, at=when.isoformat())
    # a caller on the same clock may state the time; what is recorded is still the ledger's
    move(store, "opportunity", "E1", at=(NOW - timedelta(seconds=20)).isoformat())
    assert store.lifecycle.ventures[V].history[-1]["at"] == NOW.isoformat()


@pytest.mark.uat_eval("EVAL-GOV-001")
def test_the_verifier_is_someone_else_and_later_from_another_lineage(store):
    with pytest.raises(LifecycleRefusal, match="someone other than"):
        move(store, "opportunity", "E1", requester="logos-a", verifier="logos-a")
    with pytest.raises(LifecycleRefusal, match="not a registered agent"):
        move(store, "opportunity", "E1", verifier="Alfonso")
    move(store, "opportunity", "E1")
    for same_family in ("veritas-a", "Veritas"):         # same lineage; lineage unknown
        with pytest.raises(LifecycleRefusal, match="another model lineage"):
            move(store, "problem_validated", "E2", verifier=same_family)
    move(store, "problem_validated", "E2")


@pytest.mark.uat_eval("EVAL-BIZ-001")
def test_a_grade_the_ledger_cannot_support_is_refused(store):
    move(store, "opportunity", "E1")
    move(store, "problem_validated", "E2")
    with pytest.raises(LifecycleRefusal, match="supports at most E2"):
        move(store, "buyer_validated", "E3")
    # neither rehearsal money nor praise for a rehearsal is evidence
    mission(store, "SIM", synthetic=True)
    collect(store, "SIM", "sim:1", synthetic=True)
    store.execute("record_outcome", {"agent_id": "logos-a", "mission_id": "SIM", "stage": "offer",
                                     "accepted": True, "grade": "external", "reviewer_id": "external:x"})
    with pytest.raises(LifecycleRefusal, match="supports at most E2"):
        move(store, "buyer_validated", "E3")
    # work accepted by an outside party supports E3, and no more
    mission(store)
    store.execute("record_outcome", {"agent_id": "logos-a", "mission_id": "M", "stage": "offer",
                                     "accepted": True, "grade": "external", "reviewer_id": "external:clinic"})
    with pytest.raises(LifecycleRefusal, match="supports at most E3"):
        move(store, "buyer_validated", "E4")
    move(store, "buyer_validated", "E3")
    move(store, "solution_validated", "E3")
    with pytest.raises(LifecycleRefusal, match="supports at most E3"):
        move(store, "economics_validated", "E4")
    # real, evidenced cash supports E4; the same receipt twice does not make it repeatable
    collect(store, "M", "bank:1")
    collect(store, "M", "bank:1")
    with pytest.raises(LifecycleRefusal, match="supports at most E4"):
        move(store, "economics_validated", "E5")
    move(store, "economics_validated", "E4")
    collect(store, "M", "bank:2")
    assert store._evidence_ceiling(V) == "E5"


@pytest.mark.uat_eval("EVAL-AUTH-001")
def test_wmi_cannot_enter_a_live_pilot_on_its_own_word(store):
    collect_first = [("opportunity", "E1"), ("problem_validated", "E2"), ("buyer_validated", "E3"),
                     ("solution_validated", "E3"), ("economics_validated", "E4"),
                     ("readiness_validated", "E4")]
    mission(store)
    collect(store, "M", "bank:1")
    for state, grade in collect_first:
        move(store, state, grade)
    for claim in (None, "Alfonso said yes", "decision:123"):
        with pytest.raises(LifecycleRefusal, match="founder's approval as a verified Kernel"):
            move(store, "controlled_pilot", "E4", decision_ref=claim)
    assert store.lifecycle.ventures[V].state == "readiness_validated"


def test_with_a_verified_approval_the_later_gates_still_need_their_evidence():
    led = LifecycleLedger(founder_approval=lambda venture, state, decision: decision == "verified")
    led.open(V, "s", "a", NOW)
    path = [s for s, g in sorted(machine()["gate"].items(), key=lambda x: x[1]) if 0 < g <= 9]
    for state in path:
        gate = machine()["gate"][state]
        args = ([ref(state, GATE_FLOOR[gate])], "a", "b", NOW)
        if gate >= FOUNDER_GATE:
            with pytest.raises(LifecycleRefusal, match="founder's approval"):
                led.request_transition(V, state, *args, ceiling="E5", independent=True)
        if state == "repeatable":
            with pytest.raises(LifecycleRefusal, match="needs E5"):
                led.request_transition(V, state, [ref(state, "E4")], *args[1:], ceiling="E5",
                                       independent=True, decision_ref="verified")
        led.request_transition(V, state, *args, ceiling="E5", independent=True, decision_ref="verified")
    with pytest.raises(LifecycleRefusal, match="reconciled first"):
        led.retire(V, "a", "done", NOW)
    assert led.retire(V, "a", "done", NOW, "recon:1").state == "retired"


@pytest.mark.uat_eval("EVAL-GOV-001")
def test_a_held_venture_stays_put_until_someone_else_releases_it(store):
    def posture(p, by, reason="counsel must look"):
        store.execute("set_posture", {"venture_id": V, "posture": p, "by": by, "reason": reason})
    posture("held", "Aegis")
    with pytest.raises(LifecycleRefusal, match="is held"):
        move(store, "opportunity", "E1")
    with pytest.raises(LifecycleRefusal, match="cannot release its own hold"):
        posture("active", "Aegis")
    with pytest.raises(LifecycleRefusal, match="actor and a reason"):
        posture("active", "Veritas", "")
    posture("active", "Veritas", "counsel cleared it")
    move(store, "opportunity", "E1")


def test_retirement_keeps_the_record_and_the_idea_can_return(store):
    store.execute("retire_venture", {"venture_id": V, "by": "Hegemony", "reason": "refuted"})
    with pytest.raises(LifecycleRefusal, match="not an allowed transition"):
        move(store, "opportunity", "E1")
    store.execute("open_venture", {"venture_id": V, "source": "railscout:r1", "by": "Prometheus"})
    v = store.lifecycle.ventures[V]
    assert v.state == "signal"
    assert [h["event"] for h in v.history] == ["opened", "transition", "reopened"]


def test_replay_reaches_the_same_state_after_evidence_has_expired(store):
    move(store, "opportunity", "E1")                     # review date was relative to NOW, long past
    again = UATStore(store.path)
    assert again.lifecycle.ventures == store.lifecycle.ventures
    assert again.execute("status", {})["result"]["ventures"][V] == {"state": "opportunity",
                                                                    "posture": "active"}
