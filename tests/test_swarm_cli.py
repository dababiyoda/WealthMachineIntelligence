"""Command-line tests for `python -m src.swarm` (scripted models; no network, no spend)."""
import json

import pytest

from src.swarm import ScriptedClient, model
from src.swarm import __main__ as cli
from src.swarm.model import LocalClient, ModelError, client_from_env
from tests.test_swarm_runtime import REVIEWED, SRC, script


def _main(capsys, *argv):
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def test_status_on_an_empty_ledger(tmp_path, capsys):
    code, out = _main(capsys, "--db", str(tmp_path / "l.jsonl"), "status")
    assert code == 0 and isinstance(out, dict)


def test_run_uses_the_chosen_client_and_keeps_ideas(tmp_path, capsys, monkeypatch):
    seen = {}

    def fake(provider, name):
        seen.update(provider=provider, model=name)
        return ScriptedClient("local", script(dead=("Dead Idea",)))

    monkeypatch.setattr(model, "client_from_env", fake)
    code, out = _main(capsys, "--db", str(tmp_path / "l.jsonl"), "run", "--focus", "clinics",
                      "--run-id", "cli1", "--out", str(tmp_path / "out"), "--model", "qwen3.5:4b")
    assert code == 0 and seen == {"provider": "local", "model": "qwen3.5:4b"}
    assert len(out["missions"]) == 3 and out["kept_ideas"] == 3
    assert out["execution_authority"] is False
    code, status = _main(capsys, "--db", str(tmp_path / "l.jsonl"), "status")
    assert code == 0 and "cli1:dead-idea" in json.dumps(status)


def test_run_stops_cleanly_on_a_refused_route(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com/v1")
    code, out = _main(capsys, "--db", str(tmp_path / "l.jsonl"), "run", "--focus", "f",
                      "--out", str(tmp_path / "out"))
    assert code == 2 and out["ok"] is False and "loopback" in out["stopped"]


def test_run_honours_the_kill_switch(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("UAT_SWARM_PAUSED", "1")
    monkeypatch.setattr(model, "client_from_env", lambda p, m: ScriptedClient("local", script()))
    code, out = _main(capsys, "--db", str(tmp_path / "l.jsonl"), "run", "--focus", "f",
                      "--out", str(tmp_path / "out"))
    assert code == 2 and "PAUSED" in out["stopped"]


def test_ingest_command_writes_brief_with_offer_and_queue(tmp_path, capsys):
    dossier = {"policy": {"loss_cap_usd": 0}, "opportunities": [
        {"name": "x", "network_edge": False, "evidence": SRC, "red_team": REVIEWED,
         "offer": {"title": "Kit", "price_usd": 500, "unit_cost_usd": 50, "delivery_days": 7},
         "finance": {"max_loss_usd": 0, "expected_paid_commitments_14d": 1},
         "legal": {"flags": []}, "actions": [{"type": "contact", "description": "email 10 clinics"}]},
        {"name": "thin", "network_edge": False, "evidence": SRC[:1], "red_team": [],
         "offer": {}, "finance": {}, "legal": {"flags": []}, "actions": []}]}
    wf = tmp_path / "wf.json"
    wf.write_text(json.dumps({"run_label": "WF 1", "dossier": dossier,
                              "full": [{"name": "x", "scout": {"buyer": "clinics"},
                                        "offer": dossier["opportunities"][0]["offer"]}]}))
    code, out = _main(capsys, "--db", str(tmp_path / "l.jsonl"), "ingest", str(wf),
                      "--out", str(tmp_path / "out"))
    assert code == 0 and out["execution_authority"] is False
    assert {m["mission_id"] for m in out["ingested"]} == {"wf-1:x", "wf-1:thin"}
    brief = open(out["brief_path"]).read()
    assert "**x**: Kit at $500" in brief and "email 10 clinics" in brief
    assert "(not designed)" in brief                            # the thin idea had no offer
    assert out["kept_ideas"] == 2                               # every idea has a disposition


def test_ingest_takes_wider_limits_from_the_operator_and_never_from_the_file(tmp_path, capsys):
    wf = tmp_path / "wide-dossier.json"
    wf.write_text(json.dumps({"policy": {"loss_cap_usd": 400}, "opportunities": [
        {"name": "x", "network_edge": False, "evidence": SRC, "red_team": REVIEWED,
         "offer": {"title": "Kit", "price_usd": 500, "unit_cost_usd": 50, "delivery_days": 7},
         "finance": {"max_loss_usd": 300, "expected_paid_commitments_14d": 1},
         "legal": {"flags": []}, "actions": []}]}))
    args = ("--db", str(tmp_path / "l.jsonl"), "ingest", str(wf), "--out", str(tmp_path / "out"))
    code, out = _main(capsys, *args)
    assert code == 2 and out["ok"] is False and "may not relax" in out["refused"]
    assert not (tmp_path / "l.jsonl").exists() and not (tmp_path / "out").exists()     # nothing recorded
    code, out = _main(capsys, *args, "--loss-cap-usd", "400")
    assert code == 0 and out["ingested"] == [{"mission_id": "wide:x", "decision": "VALIDATE"}]


# -- model route guards -----------------------------------------------------------

@pytest.mark.parametrize("kwargs,match", [
    ({"timeout_seconds": 0}, "timeout"),
    ({"timeout_seconds": float("inf")}, "timeout"),
    ({"max_tokens": 0}, "max_tokens"),
    ({"model": " "}, "model name"),
])
def test_local_client_rejects_bad_settings(kwargs, match):
    with pytest.raises(ModelError, match=match):
        LocalClient(**kwargs)


def test_local_client_rejects_non_ip_hosts_and_oversized_input():
    with pytest.raises(ModelError, match="loopback"):
        LocalClient("http://ollama.internal:11434/v1")
    with pytest.raises(ModelError, match="512 KiB"):
        LocalClient().complete("s", "x" * (600 * 1024), {"required": []}, web=False)


def test_local_client_rejects_oversized_response():
    class Big:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            return b"x" * n

    class Opener:
        def open(self, request, timeout):
            return Big()

    with pytest.raises(ModelError, match="2 MiB"):
        LocalClient(opener=Opener()).complete("s", "t", {"required": []}, web=False)


def test_env_settings_and_model_override(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "llama3.2:3b")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "30")
    monkeypatch.setenv("LLM_MAX_TOKENS", "1024")
    client = client_from_env("local")
    assert (client.model, client.timeout_seconds, client.max_tokens) == ("llama3.2:3b", 30.0, 1024)
    override = client_from_env("local", "qwen3.5:4b")
    assert override.model == "qwen3.5:4b" and override.timeout_seconds == 30.0
    with pytest.raises(ModelError):
        client_from_env("local", "gpt-oss:120b-cloud")      # an override cannot pick a cloud model


def test_railscout_status_command(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(model, "client_from_env", lambda p, m: ScriptedClient("local", script()))
    _main(capsys, "--db", str(tmp_path / "l.jsonl"), "run", "--focus", "f", "--run-id", "s1",
          "--out", str(tmp_path / "out"), "--railscout-returns", str(tmp_path / "returns"))
    (tmp_path / "acks").mkdir()
    code, out = _main(capsys, "railscout-status", "--acks", str(tmp_path / "acks"),
                      "--out", str(tmp_path / "out"))
    assert code == 0 and out["delivery"]["sent"] == 3 and out["delivery"]["acknowledged"] == 0
    assert out["execution_authority"] is False
