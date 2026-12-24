"""UAT governor — the deterministic gate for the all-agent master-plan workflow.

The Universally Adaptive Team's eight roles run as agents
(`.claude/workflows/uat-income-loop.js`). Agents research, argue and draft;
they never decide their own fate. This module does, from the dossier the
agents produce, with rules fixed in advance
(docs/MASTER_PLAN_EFFECT_COMPILATION.md):

    fewer than two independent publishers -> KILL
    red team: >=2 refutations, or any
      critical refutation                 -> KILL
    worst-case loss above the loss cap    -> REWORK
    delivery longer than the time box     -> REWORK
    gross margin below the floor          -> REWORK
    blocking legal flag / passive capital -> HOLD_FOR_COUNSEL
    institution-scope prerequisite        -> listed once for Alfonso, not a
                                             per-venture hold (e.g. business
                                             licence, CAN-SPAM sender identity)
    claim a desk test already refuted     -> REWORK
    a figure not stated or impossible     -> REWORK (never read as zero)
    a review that did not happen          -> REWORK (never read as clean)
    otherwise                             -> GO (to Alfonso's decision queue)

Single Bottleneck Metric: verified net cash collected from paying customers
of network-sourced offers, trailing 30 days. Every GO is ranked by its
projected contribution to it per dollar of worst-case loss.

Hard invariants:
  - execution_authority is hardcoded False: a GO is a proposal, not a launch
  - every consequential action (contact, spend, sign, publish, collect,
    raise capital, form entity) lands in the human decision queue
  - raising money from people who will not work in the venture always
    holds for counsel (Howey investment-contract exposure)
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import replace
from datetime import datetime, timezone

SBM = ("verified net cash collected from paying customers of "
       "network-sourced offers, trailing 30 days")

from src.services.desk_evidence import refuted as refuted_claims
from src.services.kernel_contracts import governor_assessment
from src.services.uat_evidence import independent_sites
from src.services.uat_policy import ACTION_CLASS, GRANTED_ACTIONS, Policy

# One action policy (uat_policy.py): everything from external contact up.
CONSEQUENTIAL_ACTIONS = GRANTED_ACTIONS

GO, REWORK, KILL, HOLD = "GO", "REWORK", "KILL", "HOLD_FOR_COUNSEL"

# Direction & Capital's decision vocabulary (uat_missions.DECISIONS). A gate
# pass earns only VALIDATE — the cheapest buyer test — never COMMIT, which
# needs accepted external evidence.
DECISION_VERB = {GO: "VALIDATE", REWORK: "RECONFIGURE", KILL: "KILL", HOLD: "PARK"}


class GovernorRefusal(ValueError):
    """The dossier or policy is inadmissible. Fails closed."""


def _num(opp: dict, *path) -> float | None:
    """A stated, finite, non-negative figure, or None. None is unknown, never zero."""
    node = opp
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    try:
        value = float(node) if not isinstance(node, bool) else math.nan
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value >= 0 else None


# Three ways an idea dies, each examined by someone who tried to kill it.
LENSES = {"market": {"market"}, "legal": {"legal"}, "execution": {"operations", "people"}}


def assess(opp: dict, policy: Policy) -> dict:
    """Return one opportunity's decision with named reasons."""
    name = str(opp.get("name") or opp.get("id") or "unnamed")
    kill, rework, hold = [], [], []

    sources = independent_sites(opp.get("evidence"))
    if len(sources) < policy.min_sources:
        kill.append(f"unverified: {len(sources)} independent sources < {policy.min_sources}")

    reviews = [r for r in opp.get("red_team") or [] if isinstance(r, dict)]
    refuted = [r for r in reviews if r.get("refuted")]
    critical = [r for r in refuted if r.get("severity") == "critical"]
    if len(refuted) >= 2:
        kill.append(f"red team refuted {len(refuted)} lenses: "
                    + ", ".join(str(r.get("lens")) for r in refuted))
    elif critical:
        kill.append(f"critical refutation: {critical[0].get('lens')}")
    examined = {r.get("lens") for r in reviews if isinstance(r.get("refuted"), bool)}
    unexamined = [k for k, names in LENSES.items() if not names & examined]
    if unexamined:
        rework.append("no adversarial review of: " + ", ".join(unexamined))

    price, unit_cost = _num(opp, "offer", "price_usd"), _num(opp, "offer", "unit_cost_usd")
    margin = (price - unit_cost) / price if price and unit_cost is not None else 0.0
    if not price:
        rework.append("offer has no price; a free offer cannot move the SBM")
    elif unit_cost is None:
        rework.append("unit cost is not stated, so the margin is unknown")
    elif margin < policy.min_gross_margin:
        rework.append(f"gross margin {margin:.0%} < floor {policy.min_gross_margin:.0%}")

    max_loss = _num(opp, "finance", "max_loss_usd")
    if max_loss is None:
        rework.append("worst-case loss is not stated")
    elif max_loss > policy.loss_cap_usd:
        rework.append(f"worst-case loss ${max_loss:,.0f} exceeds cap ${policy.loss_cap_usd:,.0f}")

    delivery = _num(opp, "offer", "delivery_days")
    if delivery is None:
        rework.append("time to first delivery is not stated")
    elif delivery > policy.timebox_days:
        rework.append(f"first delivery {delivery:g}d exceeds {policy.timebox_days}d time box")

    offer = opp.get("offer") if isinstance(opp.get("offer"), dict) else {}
    rework += refuted_claims(opp.get("name"), opp.get("thesis"), *(v for v in offer.values() if isinstance(v, str)))

    prerequisites, questions, legal = [], [], opp.get("legal") if isinstance(opp.get("legal"), dict) else {}
    if not isinstance(legal.get("flags"), list):
        rework.append("no legal review on record")
    for flag in legal.get("flags") or []:
        if not flag.get("blocking"):
            if flag.get("requires_counsel"):          # not a reason to stop; still not to be lost
                questions.append(str(flag.get("issue")))
            continue
        if flag.get("scope") == "institution":
            prerequisites.append(str(flag.get("issue")))
        else:
            hold.append(f"legal: {flag.get('issue')}")

    queue = []
    for action in opp.get("actions", []):
        kind = action.get("type")
        if kind in CONSEQUENTIAL_ACTIONS or kind not in ACTION_CLASS:   # unknown is not harmless
            queue.append({"opportunity": name, "type": kind,
                          "description": action.get("description", ""),
                          "requires_human_approval": True})
        if kind == "raise_capital" and action.get("passive_investors", True):
            hold.append("passive capital: securities counsel and an exemption required")

    if kill:
        decision, reasons = KILL, kill
    elif hold:
        decision, reasons = HOLD, hold + rework
    elif rework:
        decision, reasons = REWORK, rework
    else:
        decision, reasons = GO, ["all gates passed; awaiting Alfonso's decision"]

    expected_paid = _num(opp, "finance", "expected_paid_commitments_14d") or 0.0
    projected_net = round((price - unit_cost) * expected_paid, 2) if price and unit_cost is not None else 0.0
    leverage = projected_net / max(max_loss, 1.0) if max_loss is not None else 0.0
    if opp.get("network_edge"):
        leverage *= 1.5                    # trusted access is the wedge the plan rests on

    return {"name": name, "decision": decision, "decision_verb": DECISION_VERB[decision],
            "reasons": reasons,
            "gross_margin": round(margin, 3), "projected_net_30d_usd": projected_net,
            "max_loss_usd": max_loss,
            "network_edge": bool(opp.get("network_edge")),
            "leverage": round(leverage, 3),
            "human_queue": queue if decision in (GO, HOLD) else [],
            "founder_prerequisites": prerequisites, "counsel_questions": questions}


def govern(dossier: dict, now: datetime | None = None, limits: Policy | None = None) -> dict:
    """Decide every opportunity in an agent-produced dossier.

    `limits` are the operator's; without them the founder's standing policy holds.
    The dossier's own `policy` can only be stricter.

    Each decision also leaves as a Kernel VentureAssessment (audit C4), which
    is the only form of a verdict other organs should read."""
    if not isinstance(dossier, dict) or not isinstance(dossier.get("opportunities"), list):
        raise GovernorRefusal("dossier requires an 'opportunities' list")
    limits = limits or Policy()
    try:
        policy = replace(limits, **(dossier.get("policy") or {}))
    except TypeError as exc:
        raise GovernorRefusal(f"invalid policy: {exc}") from exc
    problems = limits.validate() or policy.validate()
    if problems:
        raise GovernorRefusal(f"invalid policy: {problems}")
    looser = policy.looser_than(limits)
    if looser:
        raise GovernorRefusal(f"a dossier may not relax the limits in force: {looser}")

    assessed_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    results = []
    for opp in dossier["opportunities"]:
        verdict = assess(opp, policy)
        verdict["kernel_assessment"] = governor_assessment(opp, verdict, assessed_at)
        results.append(verdict)
    ranked = sorted((r for r in results if r["decision"] == GO),
                    key=lambda r: r["leverage"], reverse=True)
    return {
        "sbm": SBM,
        "policy": policy.__dict__,
        "ranked_go": [r["name"] for r in ranked],
        "decisions": results,
        "human_decision_queue": [q for r in results for q in r["human_queue"]],
        # company-level setup owed once by Alfonso before any send or charge
        "founder_prerequisites": sorted({p for r in results for p in r["founder_prerequisites"]}),
        "counts": {d: sum(r["decision"] == d for r in results)
                   for d in (GO, REWORK, KILL, HOLD)},
        "requires_human_approval": True,   # hardcoded
        "execution_authority": False,      # hardcoded: the governor never launches
    }


def add_limit_options(parser: argparse.ArgumentParser) -> None:
    """The operator's limits. A dossier that wants wider ones is refused until the operator says so here."""
    parser.add_argument("--loss-cap-usd", type=float, default=Policy.loss_cap_usd)
    parser.add_argument("--timebox-days", type=int, default=Policy.timebox_days)
    parser.add_argument("--min-gross-margin", type=float, default=Policy.min_gross_margin)


def limits_from(ns: argparse.Namespace) -> Policy:
    return Policy(loss_cap_usd=ns.loss_cap_usd, timebox_days=ns.timebox_days,
                  min_gross_margin=ns.min_gross_margin)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="uat_governor", description=__doc__.splitlines()[0])
    parser.add_argument("dossier")
    add_limit_options(parser)
    ns = parser.parse_args(argv[1:])
    with open(ns.dossier, encoding="utf-8") as fh:
        dossier = json.load(fh)
    try:
        print(json.dumps(govern(dossier, limits=limits_from(ns)), indent=2))
    except GovernorRefusal as exc:
        print(json.dumps({"refused": str(exc), "execution_authority": False}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
