"""HTTP-layer negative controls and durable diagnostic receipts."""
import json
from pathlib import Path

import pytest

from src.services.bridge_state import close_bridge_state, get_bridge_state
from tests.test_signed_bridge import (
    _body,
    _signed_headers,
)
from tests.test_signed_bridge import (
    client as signed_client_fixture,
)


@pytest.fixture(name="client")
def shared_client(monkeypatch):
    yield from signed_client_fixture.__wrapped__(monkeypatch)


def kinds():
    return [event.type for event in get_bridge_state().spine.replay("bridge.http.")]


def test_route_transplant_is_rejected(client):
    body = _body("transplant")
    response = client.post("/api/ventures/evaluate", content=body, headers=_signed_headers(body))
    assert response.status_code == 401
    assert "bridge.http.signature_rejected" in kinds()


def test_response_retains_request_trace(client):
    body = _body("trace-retained")
    response = client.post("/api/opportunities/intake", content=body,
                           headers=_signed_headers(body, idempotency="trace-key"))
    assert response.status_code == 200
    assert response.headers["X-Trace-Id"] == "trace-key"
    assert {"bridge.http.request_accepted", "bridge.http.assessment_created",
            "bridge.http.response_signed"}.issubset(kinds())


def test_idempotency_survives_restart_and_exact_context_conflicts(client):
    body = _body("durable-http-context")
    def headers(**kwargs):
        return _signed_headers(body, idempotency="durable-key", **kwargs)
    first = client.post("/api/opportunities/intake", content=body, headers=headers())
    assert first.status_code == 200
    close_bridge_state()
    again = client.post("/api/opportunities/intake", content=body, headers=headers())
    assert again.status_code == 200
    assert first.json() == again.json()
    # Alias has the same logical operation but a different exact HTTP intent.
    conflict = client.post("/api/ventures/evaluate", content=body,
                           headers=headers(path="/api/ventures/evaluate"))
    assert conflict.status_code == 409
    assert "bridge.http.idempotent_replay_returned" in kinds()
    assert "bridge.http.idempotency_conflict" in kinds()


def test_duplicate_signature_header_is_rejected(client):
    body = _body("duplicate-header")
    headers = list(_signed_headers(body).items())
    headers.append(("X-Signature", "0" * 64))
    response = client.post("/api/opportunities/intake", content=body, headers=headers)
    assert response.status_code == 401


def test_nonce_replay_and_contract_rejections_leave_hash_only_receipts(client):
    body = _body("recorded-replay", core_thesis="sensitive-example-payload")
    headers = _signed_headers(body)
    assert client.post("/api/opportunities/intake", content=body, headers=headers).status_code == 200
    assert client.post("/api/opportunities/intake", content=body, headers=headers).status_code == 401
    invalid = b"not json; sensitive-example-payload"
    assert client.post("/api/opportunities/intake", content=invalid,
                       headers=_signed_headers(invalid, idempotency="bad-body")).status_code == 422
    events = get_bridge_state().spine.replay("bridge.http.")
    assert "bridge.http.replay_rejected" in [e.type for e in events]
    assert "bridge.http.contract_rejected" in [e.type for e in events]
    assert "sensitive-example-payload" not in json.dumps([e.payload for e in events])


def test_receipt_failure_never_runs_assessment(client, monkeypatch):
    from src.api.routes import opportunities
    from src.services.opportunity_intake import get_intake_service
    async def forbidden(*args):
        pytest.fail("assessment ran after missing admission receipt")
    monkeypatch.setattr(get_intake_service(), "evaluate_packet_async", forbidden)
    def unavailable(*args, **kwargs):
        raise OSError("synthetic receipt storage unavailable")
    monkeypatch.setattr(opportunities, "record_bridge_receipt", unavailable)
    body = _body("missing-receipt")
    response = client.post("/api/opportunities/intake", content=body, headers=_signed_headers(body))
    assert response.status_code == 503
    assert "receipt unavailable" in response.text


def test_cross_repository_http_parity():
    import os
    producer = os.getenv("DALEOBANKS_SOURCE")
    if not producer:
        pytest.skip("DALEOBANKS_SOURCE required for cross-repository parity")
    root = Path(__file__).resolve().parents[1]
    assert (root / "src/services/bridge_http.py").read_bytes() == (Path(producer) / "services/bridge_http.py").read_bytes()
    assert (root / "contracts/bridge-http-v1.json").read_bytes() == (Path(producer) / "contracts/bridge-http-v1.json").read_bytes()
