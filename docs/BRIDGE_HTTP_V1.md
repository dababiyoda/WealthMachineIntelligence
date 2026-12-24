# Exact HTTP bridge context, protocol version 1

## Problem and controlling risk

The adopted core v2 transport already authenticates byte payloads and persists nonce and operation claims. The DALEOBANKS caller and WMI receiver on `main` did not bind the HTTP method/path, did not round-trip or check the trace, and accepted poorly formed logical keys. A valid message could therefore be transplanted to the evaluate alias, and a signed response from a different trace could be accepted. Application-level rejection and receipt diagnostics were incomplete.

The residual fix is a small mandatory HTTP envelope around the existing pinned transport. It does not replace the durable state implementation, change the dependency pin, or enable live transport.

## Enforced contract

Both repositories carry byte-identical `bridge_http.py` modules and `contracts/bridge-http-v1.json`. Local hash tests refuse silent edits; the WMI cross-repository test additionally compares both files when `DALEOBANKS_SOURCE` is supplied.

The existing core signature still binds sender, recipient, operation, schema, direction, status, request digest, trace, nonce, timestamp and exact body. The additional HMAC-SHA256 envelope binds:

- `X-Protocol-Version: daleobanks-wmi-http/1`;
- `X-Signature-Version: hmac-sha256/1`;
- the actual HTTP method and exact path;
- timestamp and nonce;
- `X-Body-SHA256`;
- the idempotency key and trace;
- the existing core signature.

`X-HTTP-Context-Signature` must verify before core verification can consume durable freshness. Keys must have at least 32 UTF-8 bytes; operators still need to provision high-entropy secrets. These changes do not provision or alter any credential. Shared-key possession is not isolated identity, and a signed message grants no authority. The existing verified JWT admission and sender-to-subject binding remain required.

Nonce, trace and idempotency fields must contain 1–128 ASCII letters, digits, period, underscore, colon or hyphen and begin with a letter/digit. Duplicate signed headers, missing version/signature, altered bytes, unknown versions, malformed fields, mismatched response traces/statuses and timestamp violations fail closed. `BRIDGE_HTTP_MAX_SKEW_SECONDS` may narrow the accepted window to 1–300 seconds; invalid settings deny admission. Query strings are unsupported.

## Persistence and receipts

The logical request digest covers stable intent: HTTP protocol, method, path, trace and body digest. It excludes timestamp/nonce so an intentional retry can carry fresh transport freshness while retaining one exact logical operation. Identical key and digest return the original complete assessment, including ID, creation time and dissent. A changed route, trace or payload conflicts. A crashed/incomplete claim stays `reconciliation_required`; it is never blindly retried.

WMI records authenticated intake, signature/replay rejection, contract rejection, idempotent replay, conflict, assessment creation and signed response through the existing durable event spine. DALEOBANKS records request preparation/signing, transport failure, authentication/rejection, contract failure and accepted assessment. Diagnostic events use hashes, IDs and error categories, never secrets or complete payloads. WMI's existing operation store retains the canonical assessment as the durable result. Receipt failure blocks assessment invocation or response acceptance and is logged for operator diagnosis.

## Compatibility and authorization boundaries

HTTP clients must upgrade together. Old core-v2-only HTTP messages are refused by the new receiver, and old responses are refused by the new caller. Existing operation records are preserved. Reusing a pre-upgrade key now produces a digest conflict that needs reconciliation; no migration rewrites historical intent or resets it to permission.

HTTP mode remains restricted to explicit `synthetic-localhost` operation. Remote production routing and real identity/key provisioning remain unproven and blocked. Credential-free offline mock mode is unchanged. No CapabilityGrant, arming authority, external social action, spending or deployment capability is created.

These changes are independent of open DALEOBANKS PR #96 and WMI PR #44 dependency-pin upgrades; neither was adopted. Earlier transport mirror PRs #71/#74 and #31/#32 modify implementations already replaced by the adopted shared core and are not bases for this patch.

## Verification

All test exchanges use synthetic credentials and localhost or intercepted HTTP. No production account was contacted.

| Scope | Exact command | Result |
|---|---|---|
| DALEOBANKS full suite | `python -m pytest -q` | 412 passed, 9 warnings |
| DALEOBANKS TypeScript | `npm run check` | exit 0 |
| DALEOBANKS build | `npm run build` | exit 0; 3,587 modules; existing large-bundle and Browserslist warnings |
| DALEOBANKS smoke | import `app`, assert health/safety/results routes and `get_config().LIVE is False` | passed |
| WMI full suite | `DALEOBANKS_SOURCE=<paired DALEOBANKS checkout> python -m pytest -q` | 160 passed, 501 warnings |
| WMI schema parity | `python -m pytest -q tests/test_kernel_contract_parity.py` | 9 passed |
| WMI import | import `src.api.main`, assert intake/evaluate/get-assessment OpenAPI routes | passed |
| WMI whole-repository lint | `ruff check .` | exit 1; 511 inherited findings, versus 524 before this patch |
| WMI changed bridge modules and fixtures | `ruff check` with the changed Python paths | exit 0 |
| Both working trees | `git diff --check` | exit 0 |

The tests include actual packaged WMI application startup, the real DALEOBANKS producer, process restart, durable idempotency and response replay, schema validation and the existing negative controls. They establish synthetic boundary behavior, not production readiness, factual truth, delivery guarantees, isolated HMAC identities or real outcomes.

## Rollback and next gate

Leave the paired drafts unmerged to retain the adopted state. After separately approved adoption, stop HTTP traffic before reverting both paired changes together; preserve all ledgers and reconcile existing claims. Do not delete durable state to restore apparent readiness. No runtime configuration or production data was migrated by this work.

Next gate: independent review of the paired diffs and deliberate coordination of any future authorized adoption. Actual live HTTP integration needs a separate reviewed route and credential plan. No merge, deployment, live activation or external experiment is authorized by these drafts.
