"""The architecture comparison: a fair ruler before anyone reads numbers off it."""
import hashlib
import json

import pytest

from src.swarm import cognition
from src.swarm.cognition import ARCHITECTURES, Cache, cases, score
from src.swarm.model import ModelError

HELD_OUT = "60c473c511a238f551d0883319a7bc918d28b6a71ab7dd1c44466b2c986c44a3"


class Model:
    def __init__(self, answer):
        self.answer, self.calls = answer, 0

    def complete(self, system, task, schema, web):
        self.calls += 1
        return type("C", (), {"data": self.answer(schema)})()


def test_the_held_out_cases_are_the_ones_committed_before_the_run():
    scen = cases("test", 30)
    assert hashlib.sha256(json.dumps(scen, sort_keys=True).encode()).hexdigest() == HELD_OUT
    assert not {c["id"] for c in scen} & {c["id"] for c in cases("dev", 30)}
    assert {c["truth"] for c in scen} == {"GO", "REWORK", "HOLD_FOR_COUNSEL", "KILL"}


def test_an_always_go_reader_is_punished_for_it(tmp_path):
    r = score(cases("test", 30), Cache(str(tmp_path / "c.jsonl")), ("none",))["none"]
    assert r["false_go"] == 20 and r["accuracy"] == round(10 / 30, 3) and r["calls_per_case"] == 0


def test_a_failed_call_counts_as_wrong_and_a_second_run_pays_nothing(tmp_path):
    def broken(_schema):
        raise ModelError("cut off")
    path, scen, model = str(tmp_path / "c.jsonl"), cases("dev", 3), Model(broken)
    first = score(scen, Cache(path, model), ("direct",))["direct"]
    assert first["failed"] == 3 and first["accuracy"] == 0 and model.calls == 3
    assert score(scen, Cache(path), ("direct",))["direct"] == first       # read back, no model attached


@pytest.mark.parametrize("name", [n for n in ARCHITECTURES if n != "none"])
def test_an_unanswered_case_is_left_out_not_guessed(tmp_path, name):
    assert score(cases("dev", 2), Cache(str(tmp_path / "c.jsonl")), (name,))[name]["n"] == 0


def test_costs_make_a_wrong_go_the_worst_mistake():
    assert max(cognition.COST.values()) == cognition.COST[("KILL", "GO")] == cognition.COST[("HOLD_FOR_COUNSEL", "GO")]


def answer(sources, price=240):
    return {**{k: True for k in cognition.READ["properties"]}, "sources": sources, "confidence": 0.9, "price_usd": price}


def test_a_vote_counts_what_was_said_not_how_it_was_written(monkeypatch):
    replies = iter([answer(["A"]), answer(["A", "B"]), answer(["B", "A"], 240.0)])
    seen = {}
    monkeypatch.setattr(cognition, "_judge", lambda merged: seen.update(merged) or {"decision": "GO"})
    cognition.vote(cases("dev", 1)[0], lambda *_: next(replies))
    assert sorted(seen["sources"]) == ["A", "B"]


def test_an_answer_used_twice_is_paid_for_once(tmp_path, monkeypatch):
    monkeypatch.setattr(cognition, "_judge", lambda merged: {"decision": "GO", "confidence": 0.9})
    r = score(cases("dev", 1), Cache(str(tmp_path / "c.jsonl"), Model(lambda _s: answer(["A"]))), ("escalate",))
    assert r["escalate"]["calls_per_case"] == 2


def test_a_lost_server_stops_the_run_and_blames_no_architecture(tmp_path):
    def gone(_schema):
        raise ModelError("local model server unavailable: connection refused")
    path = tmp_path / "c.jsonl"
    with pytest.raises(SystemExit, match="server lost"):
        score(cases("dev", 1), Cache(str(path), Model(gone)), ("direct",))
    assert not path.exists()


def test_one_file_holds_one_model(tmp_path):
    path, scen = str(tmp_path / "c.jsonl"), cases("dev", 1)
    score(scen, Cache(path, Model(lambda _s: {"decision": "GO", "confidence": 1}), "first"), ("direct",))
    with pytest.raises(SystemExit, match="another model"):
        score(scen, Cache(path, None, "second"), ("direct",))
