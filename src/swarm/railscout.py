"""Every idea gets an accountable disposition, delivered to RailScout.

RailScout is UNIIMENTE's research and refinement organ, not a disposal
destination. Every scouted idea, accepted or not, becomes one
`uat.idea_disposition.v1` message (docs/RAILSCOUT_LOOP_CONTRACT.md): the
verdict, the reasons, the conditions under which it deserves another cycle,
the research questions, the UAT seed, a Kernel-valid OpportunityPacket and
its provenance. Accepted ideas go too, so their mechanisms are kept.

Message ids are deterministic per (run, idea) and files are written
atomically, so redelivery is safe and the receiver deduplicates.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from adapters.contract_validation import validate_contract

from src.services.kernel_contracts import packet_id, sha_ref

CREATED_BY = "spiffe://uniimente.internal/wealthmachine/uat"


def _packet(run: str, decision: dict, opp: dict, full: dict, now: datetime) -> dict:
    scout = full.get("scout") or {}
    offer = full.get("offer") or {}
    finance = full.get("finance") or {}
    red = full.get("red") or []
    buyer = scout.get("buyer") or "unidentified buyer"
    reasons = decision.get("reasons") or ["no reason recorded"]
    risks = [r.get("argument", "")[:400] for r in red if r.get("refuted")] + reasons
    packet = {
        "packet_id": packet_id(run, decision["name"]),
        "schema_version": "1.0",
        "created_by": CREATED_BY,
        "created_at": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "observed_failure": scout.get("recurring_paid_problem") or decision["name"],
        "affected_actors": [buyer],
        "pain_owner": buyer,
        "budget_owner": buyer,
        "governing_bottleneck": reasons[0][:1000],
        "missing_proof": "; ".join(reasons)[:2000],
        "smallest_intervention": offer.get("title") or "not yet designed",
        "cheapest_decisive_test": ("; ".join(finance.get("kill_rules", []))
                                   or "find one paying buyer under the cash cap")[:1000],
        "possible_business_form": "Service",
        "capital_requirement_usd": 0,
        "key_risks": [r for r in risks if r][:10] or ["unassessed"],
        "wedge_to_control_path": scout.get("edge") or scout.get("access_edge") or "unstated",
        "evidence_refs": sorted({sha_ref(e["url"]) for e in opp.get("evidence", []) if e.get("url")}),
    }
    return validate_contract(packet, "opportunity-packet")


DISPOSITION = {"GO": "ACCEPTED", "KILL": "REJECTED", "HOLD_FOR_COUNSEL": "DEFERRED",
               "REWORK": "RECONFIGURE", "BLOCKED": "BLOCKED", "UNREVIEWED": "UNREVIEWED",
               "SUPPRESSED": "SUPPRESSED"}

_RECONSIDER = (
    ("sources <", "at least two independent sources confirm the demand"),
    ("no adversarial review", "every lens has been argued against by an independent reviewer"),
    ("no legal review", "the lawfulness of a first sale has been reviewed"),
    ("not stated", "the missing figure is worked out and written down"),
    ("red team refuted", "new evidence answers the red-team refutations"),
    ("critical refutation", "the critical refutation is answered by evidence"),
    ("gross margin", "unit cost falls or price rises enough to clear the margin floor"),
    ("no price", "a priced offer is designed"),
    ("exceeds cap", "the worst-case loss fits inside the cash cap"),
    ("time box", "first delivery fits inside the time box"),
    ("legal:", "counsel clears the legal flag"),
    ("passive capital", "securities counsel approves an exemption"),
    ("model declined", "a model or reviewer completes the failed stage"),
    ("blocked", "the blocked stage completes"),
    ("capacity", "the cycle has capacity to review it"),
    ("cycle stopped", "budget or call capacity is available"),
    ("negative evidence", "its recorded reconsideration condition is met"),
)


def reconsider_when(reasons: list[str]) -> list[str]:
    out = []
    for r in reasons:
        low = r.lower()
        hit = next((c for k, c in _RECONSIDER if k in low), f"this no longer holds: {r}")
        if hit not in out:
            out.append(hit)
    return out


def _write_atomic(path: str, data) -> None:
    tmp = f"{path}.tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _seed(name: str, scout: dict, opp: dict) -> dict:
    keys = ("one_liner", "buyer", "recurring_paid_problem", "edge", "why_now", "lineage")
    seed = {"name": scout.get("name") or name, **{k: scout[k] for k in keys if k in scout}}
    seen, evidence = set(), []
    for e in list(scout.get("evidence", [])) + list(opp.get("evidence", [])):
        if e.get("url") and e["url"] not in seen:
            seen.add(e["url"])
            evidence.append({"url": e["url"], "claim": e.get("claim", "")})
    seed["evidence"] = evidence
    return seed


def handoff(run: str, gov: dict, dossier: dict, full: list, out_dir: str,
            now: datetime | None = None, mission_prefix: str | None = None) -> dict:
    """Write one disposition message per idea, whatever its outcome; return the index."""
    now = now or datetime.now(timezone.utc)
    by_name = {f["name"]: f for f in full}
    opps = {o["name"]: o for o in dossier["opportunities"]}
    outbox = os.path.join(out_dir, "railscout-outbox", run)
    os.makedirs(outbox, exist_ok=True)
    index = []
    for d in gov["decisions"]:
        disposition = DISPOSITION.get(d["decision"], d["decision"])
        f, opp = by_name.get(d["name"], {}), opps.get(d["name"], {})
        packet = _packet(run, d, opp, f, now)
        scout = f.get("scout") or {}
        reasons = list(d.get("reasons") or [])
        message = {
            "message_type": "uat.idea_disposition.v1",
            "message_id": packet["packet_id"], "packet_id": packet["packet_id"],
            "idea": d["name"], "disposition": disposition, "verdict": d["decision_verb"],
            "reasons": reasons,
            "reconsider_when": [] if disposition == "ACCEPTED" else reconsider_when(reasons),
            "research_questions": ([f"Resolve or route around: {r}" for r in reasons]
                                   + ["Find the strongest existing competitor and its price.",
                                      "Find one buyer segment for whom this blocker does not apply."])
            if disposition != "ACCEPTED" else
            ["Which mechanism made this pass, and where else does it transfer?"],
            "opportunity": _seed(d["name"], scout, opp),
            "packet": packet,
            "provenance": {"organ": "wealthmachine/uat", "run": run,
                           "mission_id": f"{mission_prefix or run}:{d['name']}",
                           "created_at": packet["created_at"],
                           "lineage": (scout.get("lineage") or {}).get("parent_message_id")},
            "data_class": "internal", "retention_days": 365,
            "route": "RailScout refinery -> UAT next cycle", "execution_authority": False,
        }
        path = os.path.join(outbox, f"{d['name']}.json")
        _write_atomic(path, message)
        index.append({"idea": d["name"], "disposition": disposition, "verdict": d["decision_verb"],
                      "message_id": packet["packet_id"], "packet_id": packet["packet_id"],
                      "path": path})
    _write_atomic(os.path.join(outbox, "index.json"), index)
    return {"outbox": outbox, "kept": index, "execution_authority": False}
