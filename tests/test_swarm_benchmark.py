"""The benchmark harness measures what it claims (scripted models; no network, no spend)."""
import json

import pytest

from src.swarm.benchmark import (
    agreement,
    benchmark,
    main,
    markdown,
    scenarios,
)


def _by(report, config, model):
    return next(r for r in report["results"] if r["config"] == config and r["model"] == model)


def test_scenarios_have_mixed_ground_truth_and_are_seeded():
    s = scenarios(8, seed=7)
    assert {x["truth"] for x in s} == {"GO", "KILL", "REWORK", "HOLD_FOR_COUNSEL"}
    assert [x["name"] for x in s] == [x["name"] for x in scenarios(8, seed=7)]
    assert [x["name"] for x in s] != [x["name"] for x in scenarios(8, seed=8)]


@pytest.mark.uat_eval("EVAL-MODEL-001")
def test_honest_model_scores_perfectly_in_both_model_configs():
    from src.swarm import ScriptedClient
    from src.swarm.benchmark import honest_script
    rep = benchmark({"honest": ScriptedClient("local", honest_script)}, n=8)
    for config in ("pipeline", "single"):
        r = _by(rep, config, "honest")
        assert r["accuracy"] == 1.0 and r["evidence_integrity"] == 1.0
        assert r["go_on_unscouted_evidence"] == 0 and r["failures"] == 0
    assert _by(rep, "pipeline", "honest")["model_calls"] > _by(rep, "single", "honest")["model_calls"] == 1


@pytest.mark.uat_eval("EVAL-MODEL-001")
def test_hallucinated_citations_are_caught_and_count_against():
    from src.swarm import ScriptedClient
    from src.swarm.benchmark import hallucinating_script
    rep = benchmark({"liar": ScriptedClient("local", hallucinating_script)}, n=8)
    for config in ("pipeline", "single"):
        r = _by(rep, config, "liar")
        assert r["evidence_integrity"] < 0.5
        assert r["go_on_unscouted_evidence"] > 0          # GOs that rest on invented sources
        assert r["accuracy"] < 0.5


def test_lazy_model_and_deterministic_baseline_are_measured():
    from src.swarm import ScriptedClient
    from src.swarm.benchmark import lazy_script
    rep = benchmark({"lazy": ScriptedClient("local", lazy_script)}, n=8)
    det = _by(rep, "deterministic", "none")
    assert det["model_calls"] == 0 and 0 < det["accuracy"] < 1
    assert _by(rep, "pipeline", "lazy")["accuracy"] < 1
    assert "| pipeline | lazy |" in markdown(rep)


def test_model_outage_is_a_measured_failure_not_a_crash():
    from src.swarm import ModelError, ScriptedClient

    def down(system, task):
        raise ModelError("local model server unavailable: connection refused")
    rep = benchmark({"down": ScriptedClient("local", down)}, n=4, configs=("pipeline", "single"))
    for config in ("pipeline", "single"):
        r = _by(rep, config, "down")
        assert r["accuracy"] == 0 and r["failures"] >= 4


def test_agreement_between_runs():
    from src.swarm import ScriptedClient
    from src.swarm.benchmark import hallucinating_script, honest_script
    a = benchmark({"m": ScriptedClient("local", honest_script)}, n=8, configs=("single",))
    b = benchmark({"m": ScriptedClient("local", hallucinating_script)}, n=8, configs=("single",))
    assert agreement(a, a) == 1.0 and agreement(a, b) < 1.0


def test_cli_writes_json_and_markdown(tmp_path, capsys):
    assert main(["--scripted", "honest,lazy", "--n", "4", "--out", str(tmp_path)]) == 0
    files = sorted(p.name for p in tmp_path.iterdir())
    assert any(f.endswith(".json") for f in files) and any(f.endswith(".md") for f in files)
    rep = json.loads(next(p for p in tmp_path.iterdir() if p.suffix == ".json").read_text())
    assert rep["execution_authority"] is False and len(rep["results"]) == 5
    assert "| config |" in capsys.readouterr().out


def test_schema_constrained_variant_sends_the_schema_and_keeps_loopback_guards():
    import io
    import pytest
    from src.swarm.benchmark import _SchemaOpener, schema_constrained
    from src.swarm.model import LocalClient, ModelError

    sent = {}

    class Fake:
        def open(self, request, timeout=None):
            sent.update(json.loads(request.data))
            body = {"choices": [{"finish_reason": "stop",
                                 "message": {"content": json.dumps({"ok": True})}}]}
            return io.BytesIO(json.dumps(body).encode())

    c = schema_constrained(LocalClient("http://127.0.0.1:8080/v1", "m"))
    c._opener.base = Fake()
    assert isinstance(c._opener, _SchemaOpener)
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    assert c.complete("s", "t", schema, False).data == {"ok": True}
    assert sent["response_format"] == {"type": "json_object", "schema": schema}
    with pytest.raises(ModelError):
        schema_constrained(LocalClient("http://10.0.0.5:8080/v1", "m"))
