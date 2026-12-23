"""ClaudeClient request/response handling against a stand-in SDK (no network)."""
from types import SimpleNamespace as NS

import pytest

from src.swarm.model import ClaudeClient, ModelError


def _resp(stop, text='{"ok": true}', model="claude-opus-5-5"):
    usage = NS(input_tokens=1000, output_tokens=500, cache_creation_input_tokens=0,
               cache_read_input_tokens=0, server_tool_use=NS(web_search_requests=2))
    return NS(stop_reason=stop, content=[NS(type="text", text=text)], model=model, usage=usage,
              stop_details=NS(category="cyber"))


class FakeSDK:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.beta = NS(messages=NS(stream=self._stream))

    def _stream(self, **kw):
        self.requests.append(kw)
        resp = self.responses.pop(0)

        class _Ctx:
            def __enter__(self_inner):
                return NS(get_final_message=lambda: resp)

            def __exit__(self_inner, *a):
                return False
        return _Ctx()


def test_request_shape_and_cost():
    sdk = FakeSDK([_resp("end_turn")])
    out = ClaudeClient(client=sdk).complete("sys", "task", {"type": "object"}, web=True)
    req = sdk.requests[0]
    assert req["model"] == "claude-opus-5-5" and req["fallbacks"] == "default"
    assert req["betas"] == ["server-side-fallback-2026-07-01"]
    assert req["output_config"]["format"]["type"] == "json_schema"
    assert req["tools"][0]["type"] == "web_search_20260209"
    assert "temperature" not in req and "thinking" not in req
    assert out.data == {"ok": True}
    assert out.cost_usd == pytest.approx(1000 * 4 / 1e6 + 500 * 20 / 1e6 + 0.02)


def test_pause_turn_continues():
    sdk = FakeSDK([_resp("pause_turn", text=""), _resp("end_turn")])
    assert ClaudeClient(client=sdk).complete("s", "t", {}, web=True).data == {"ok": True}
    assert sdk.requests[1]["messages"][-1]["role"] == "assistant"


@pytest.mark.parametrize("stop,match", [("refusal", "declined"), ("max_tokens", "truncated")])
def test_refusal_and_truncation_raise(stop, match):
    with pytest.raises(ModelError, match=match):
        ClaudeClient(client=FakeSDK([_resp(stop)])).complete("s", "t", {}, web=False)


@pytest.mark.uat_eval("EVAL-TOOL-001")
def test_invalid_json_raises():
    with pytest.raises(ModelError, match="invalid JSON"):
        ClaudeClient(client=FakeSDK([_resp("end_turn", text="not json")])).complete("s", "t", {}, False)


@pytest.mark.uat_eval("EVAL-EVID-001")
def test_citations_must_come_from_retrieved_search_results():
    """A paid model with web search still cannot cite a page it never retrieved."""
    body = ('{"demand_evidence": [{"url": "https://real.example.org/a", "claim": "x"},'
            ' {"url": "https://invented.example.com/b", "claim": "y"}], "source_url": "https://invented.example.com/c"}')
    resp = _resp("end_turn", text=body)
    resp.content = [NS(type="web_search_tool_result",
                       content=[NS(type="web_search_result", url="https://real.example.org/a")]),
                    NS(type="text", text=body)]
    out = ClaudeClient(client=FakeSDK([resp])).complete("s", "task", {}, web=True).data
    assert [e["url"] for e in out["demand_evidence"]] == ["https://real.example.org/a"]
    assert out["source_url"] == ""


ONE = 1000 * 4 / 1e6 + 500 * 20 / 1e6 + 0.02                 # what one response in these tests costs


@pytest.mark.uat_eval("EVAL-BUDGET-001")
@pytest.mark.parametrize("responses, paid", [
    ([_resp("refusal")], 1), ([_resp("max_tokens")], 1), ([_resp("end_turn", text="not json")], 1),
    ([_resp("pause_turn", text=""), _resp("refusal")], 2), ([_resp("pause_turn", text="")] * 6, 6)])
def test_an_answer_we_cannot_use_still_reports_what_it_cost(responses, paid):
    with pytest.raises(ModelError) as failed:
        ClaudeClient(client=FakeSDK(responses)).complete("s", "t", {}, web=True)
    assert failed.value.cost_usd == pytest.approx(paid * ONE)


@pytest.mark.uat_eval("EVAL-BUDGET-001")
def test_a_connection_lost_between_turns_reports_the_turns_already_billed():
    sdk = FakeSDK([_resp("pause_turn", text="")])
    first = sdk._stream

    def stream(**kw):
        if sdk.requests:
            raise ConnectionError("reset by peer")
        return first(**kw)
    sdk.beta.messages.stream = stream
    with pytest.raises(ConnectionError) as failed:
        ClaudeClient(client=sdk).complete("s", "t", {}, web=True)
    assert failed.value.cost_usd == pytest.approx(ONE)
