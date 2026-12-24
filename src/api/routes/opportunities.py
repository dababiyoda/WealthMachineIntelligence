"""Authenticated WMI adapter: exact bytes, durable claims, no external effects.

Protocol v2, Kernel boundary dependency. Synthetic localhost composition only
until live Kernel-mediated admission/routing is reviewed. A mode flag is not
authority; real founder commands and arbitrary direct-organ operation are refused.
"""
import json
import logging
import os
from typing import Annotated

from adapters.bridge_transport import BridgeSecurityError, body_digest
from adapters.contract_validation import strict_json, validate_contract
from events.bridge_state import OperationConflict
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from provenance.ledger import ReconciliationRequired

from src.api.auth import get_current_user
from src.services.bridge_http import (
    build_http_headers,
    logical_request_digest,
    verify_http_headers,
)
from src.services.bridge_state import get_bridge_state, record_bridge_receipt
from src.services.opportunity_intake import get_intake_service

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(get_current_user)])


def _receipt(kind, payload):
    try:
        return record_bridge_receipt(kind, payload)
    except Exception as exc:
        logger.exception("bridge receipt unavailable; admission/result remains refused")
        raise HTTPException(503, "bridge receipt unavailable; request refused") from exc


def _scope(request):
    if (os.getenv('UNIIMENTE_BRIDGE_MODE') != 'synthetic-localhost'
            or not request.client or request.client.host not in ('127.0.0.1', '::1', 'testclient')):
        raise HTTPException(503, 'Kernel-mediated live routing not configured; direct organ bypass refused')


def _response(payload, transport, request_hash, request, operation='opportunity.evaluate'):
    body = json.dumps(payload, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode()
    headers = build_http_headers(body, method=request.method, path=request.url.path,
        trace_id=transport['trace_id'], identity='wealthmachine', schema_version=payload['schema_version'],
        idempotency_key=transport['idempotency_key'], recipient=transport['identity'],
        operation=operation, direction='response', status='200', request_digest=request_hash)
    _receipt("response_signed", {"trace_id": transport["trace_id"],
        "request_sha256": request_hash, "response_sha256": body_digest(body),
        "assessment_id": payload["id"]})
    return Response(content=body, media_type='application/json', headers=headers)


async def _admit(request, principal, operation):
    _scope(request)
    raw = await request.body()
    receipt = {"body_sha256": body_digest(raw), "method": request.method,
        "path": request.url.path,
        "trace_ref": body_digest(request.headers.get("X-Trace-Id", "").encode()),
        "key_ref": body_digest(request.headers.get("X-Idempotency-Key", "").encode())}
    try:
        signed_names = {name for name in request.headers if name.lower().startswith("x-")}
        if any(len(request.headers.getlist(name)) != 1 for name in signed_names):
            raise BridgeSecurityError("ambiguous duplicate header")
        if request.url.query:
            raise BridgeSecurityError("bridge query parameters are not supported")
        transport = verify_http_headers(dict(request.headers), raw,
            method=request.method, path=request.url.path, nonce_cache=get_bridge_state(),
            require_signature=True, expected_recipient='wealthmachine',
            expected_operation=operation, principal=principal['user_id'])
    except BridgeSecurityError as exc:
        try:
            event = "replay_rejected" if "replay" in str(exc) else "signature_rejected"
            _receipt(event, {**receipt, "reason": str(exc)})
        except Exception:
            logger.exception("bridge rejection receipt unavailable; admission remains refused")
            raise HTTPException(503, "bridge receipt unavailable; request refused") from exc
        raise HTTPException(401, str(exc)) from exc
    except (ValueError, RuntimeError, OSError) as exc:
        logger.exception("bridge admission state unavailable; request refused")
        raise HTTPException(503, "bridge state unavailable; request refused") from exc
    _receipt("request_accepted", {**receipt, "trace_id": transport["trace_id"]})
    return raw, transport


async def _evaluate(request, principal):
    raw, transport = await _admit(request, principal, 'opportunity.evaluate')
    state = get_bridge_state()
    try:
        payload = strict_json(raw)
        validate_contract(payload, 'wire-opportunity-packet')
        if payload['schema_version'] != transport['schema_version']:
            raise ValueError('body/header contract version mismatch')
        identity, claim = state.begin(caller=principal['user_id'], operation='opportunity.evaluate',
            key=transport['idempotency_key'], body_digest=logical_request_digest(raw,
                method=request.method, path=request.url.path, trace_id=transport['trace_id']))
    except OperationConflict as exc:
        _receipt("idempotency_conflict", {"body_sha256": body_digest(raw),
            "trace_id": transport["trace_id"]})
        raise HTTPException(409, str(exc)) from exc
    except ReconciliationRequired as exc:
        raise HTTPException(409, 'reconciliation_required: persistence acknowledgment uncertain') from exc
    except OSError as exc:
        raise HTTPException(503, 'durable admission unavailable; no work invoked') from exc
    except ValueError as exc:
        _receipt("contract_rejected", {"body_sha256": body_digest(raw),
            "trace_id": transport["trace_id"], "error_type": type(exc).__name__})
        raise HTTPException(422, str(exc)) from exc
    if claim['state'] == 'completed':
        _receipt("idempotent_replay_returned", {"trace_id": transport["trace_id"],
            "body_sha256": body_digest(raw), "assessment_id": claim["result"]["id"]})
        return _response(claim['result'], transport, body_digest(raw), request)
    if claim['state'] != 'claimed':
        raise HTTPException(409, claim['state'])
    try:
        assessment = await get_intake_service().evaluate_packet_async(payload)
        # Produce the version actually requested, not an unnegotiated upgrade.
        assessment['schema_version'] = payload['schema_version']
        validate_contract(assessment, 'wire-venture-assessment')
        state.finish(identity, assessment)
        _receipt("assessment_created", {"trace_id": transport["trace_id"],
            "body_sha256": body_digest(raw), "assessment_id": assessment["id"]})
    except Exception as exc:
        state.abandon(identity)
        raise HTTPException(409, 'reconciliation_required: retained claim, no blind retry') from exc
    return _response(assessment, transport, body_digest(raw), request)


@router.post('/opportunities/intake')
async def intake_opportunity(request: Request, principal: Annotated[dict, Depends(get_current_user)]):
    return await _evaluate(request, principal)


@router.post('/ventures/evaluate')
async def evaluate_venture(request: Request, principal: Annotated[dict, Depends(get_current_user)]):
    return await _evaluate(request, principal)


@router.get('/ventures/{assessment_id}/assessment')
async def get_assessment(assessment_id: str, request: Request, principal: Annotated[dict, Depends(get_current_user)]):
    operation = 'assessment.get:' + assessment_id
    raw, transport = await _admit(request, principal, operation)
    assessment = get_bridge_state().result(assessment_id, caller=principal['user_id'])
    if assessment is None:
        raise HTTPException(404, 'Assessment not found')
    return _response(assessment, transport, body_digest(raw), request, operation)
