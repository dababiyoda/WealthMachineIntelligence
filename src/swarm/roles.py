"""Role specifications for the UAT swarm runtime.

Each working stage of the Income Streams Loop is a role from the founder's
thirteen-bot design, condensed to what changes the agent's behaviour: its
job, what it must never do, and the exact JSON it must return. Schemas are
strict (every object closed, every field required) so structured outputs
can enforce them. Every stage also names the charter duty it performs
(spec/uat/v1/agent-charters.json), whose prohibitions go into its prompt.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

CHARTERS = Path(__file__).resolve().parents[2] / "spec" / "uat" / "v1" / "agent-charters.json"

AUTHORITY = (
    "You are one role on Alfonso Lopez's Universally Adaptive Team (UAT), an agent-only "
    "venture team inside WealthMachine. Purpose: find, validate and design capital-light "
    "digital businesses that produce collected, labour-adjusted contribution.\n"
    "Authority: research and drafting only. Never send, post, email, purchase, sign, spend or "
    "contact anyone; every real-world step is a proposed action for Alfonso to approve. "
    "Cite a URL for every factual claim; label estimates as estimates; prefer primary sources. "
    "Never claim certainty or guaranteed returns: name what could kill the idea. "
    "Single Bottleneck Metric: verified net cash collected from paying customers, trailing 30 days."
)


def _obj(props: dict, required: list | None = None) -> dict:
    return {"type": "object", "properties": props,
            "required": required if required is not None else list(props),
            "additionalProperties": False}


_STR = {"type": "string"}
_NUM = {"type": "number"}
_BOOL = {"type": "boolean"}
_SOURCES = {"type": "array", "items": _obj({"url": _STR, "claim": _STR})}

SCOUT = _obj({"opportunities": {"type": "array", "items": _obj({
    "name": _STR, "one_liner": _STR, "buyer": _STR, "recurring_paid_problem": _STR,
    "edge": _STR, "why_now": _STR, "evidence": _SOURCES})}})

ANALYST = _obj({"verdict": {"type": "string", "enum": ["viable", "weak", "not_viable"]},
                "demand_evidence": _SOURCES,
                "competitors": {"type": "array", "items": _obj({"name": _STR, "url": _STR, "price": _STR})},
                "price_anchor_usd": _NUM, "notes": _STR})

RED = _obj({"refuted": _BOOL, "severity": {"type": "string", "enum": ["low", "medium", "high", "critical"]},
            "argument": _STR, "evidence": _SOURCES})

OFFER = _obj({"title": _STR, "deliverable": _STR, "price_usd": _NUM, "unit_cost_usd": _NUM,
              "delivery_days": _NUM, "refundable": _BOOL, "tools": {"type": "array", "items": _STR},
              "differentiation": _STR, "expansion_paths": {"type": "array", "items": _STR}})

FINANCE = _obj({"max_loss_usd": _NUM, "expected_paid_commitments_14d": _NUM, "fermi": _STR,
                "kill_rules": {"type": "array", "items": _STR}})

LEGAL = _obj({"flags": {"type": "array", "items": _obj({
    "issue": _STR, "blocking": _BOOL, "requires_counsel": _BOOL, "source_url": _STR,
    "scope": {"type": "string", "enum": ["venture", "institution"]}})},
    "notes": _STR})

GTM = _obj({"buyer_profile": _STR, "positioning": _STR,
            "outreach_drafts": {"type": "array", "items": _obj({"channel": _STR, "draft": _STR})},
            "conversation_script": {"type": "array", "items": _STR},
            "actions": {"type": "array", "items": _obj({
                "type": {"type": "string", "enum": ["contact", "spend", "sign", "publish",
                                                   "collect_payment", "raise_capital",
                                                   "form_entity", "research"]},
                "description": _STR})}})

# stage -> (slot, title, instruction, schema, needs_web, duty_id)
STAGES = {
    "scout": ("Prometheus", "Opportunity and Emerging Technology Discovery",
              "Find 3-5 recurring, paid failures an agent-only team could resolve with no upfront "
              "cash. Each needs at least two independent source URLs. 'edge' states why this team "
              "(agents, speed, proof, cost) wins where others don't.", SCOUT, True,
              "venture_scout"),
    "diligence": ("Logos", "Market Diligence and Decision Analysis",
                  "Fact-check the scout independently: demand evidence, competitors and their "
                  "prices, a price anchor. Willing to conclude not_viable.", ANALYST, True,
                  "strategic_market_analyst"),
    "red_market": ("Veritas", "Evidence, Falsification and Acceptance",
                   "Try to REFUTE demand: is it really paid, recurring, and not already solved "
                   "cheaply? refuted=true only with a sourced reason.", RED, True,
                  "adversarial_assurance_red_team"),
    "red_legal": ("Veritas", "Evidence, Falsification and Acceptance",
                  "Try to REFUTE lawfulness: licensing, consumer protection, privacy, platform "
                  "terms, AI-disclosure duties. refuted=true only with a sourced reason.", RED, True,
                  "adversarial_assurance_red_team"),
    "red_ops": ("Strategos", "Mission Operations and Production Coordination",
                "Try to REFUTE execution: can agents actually deliver this to acceptance without "
                "hidden human labour? Who verifies quality? refuted=true only with a concrete reason.",
                RED, False, "adversarial_assurance_red_team"),
    "offer": ("Daedalus", "Business Architecture and Mechanism Invention",
              "Design the smallest refundable, priced offer a buyer can pay for within the time "
              "box, delivered by agents with existing tools. Answer the live red-team objections.",
              OFFER, False,
              "business_model_technology_architect"),
    "finance": ("Aurelius", "Economic Truth and Capital Continuity",
                "Bound the downside under the cash cap. Worst-case cash loss, paid commitments "
                "expected from 10 buyer conversations (Fermi, anchored), kill rules.", FINANCE, False,
                "financial_strategist_capital_allocator"),
    "legal": ("Aegis", "Permissions, Risk and Resilience",
              "List what must be true for the first sale to be lawful. blocking=true only when the "
              "first sale cannot lawfully happen until resolved. Use source_url '' if none. "
              "scope='institution' for company-level setup owed once across all ventures "
              "(business licence/DBA, CAN-SPAM sender identity, payment account); "
              "'venture' for anything specific to this offer.",
              LEGAL, True,
              "regulatory_legal_risk_analyst"),
    "gtm": ("Concord", "Customer Access, Sales and Partnerships",
            "Write DRAFT outreach for 10 buyer conversations and a script that ends in a paid "
            "commitment. List every real-world step as an action for Alfonso to approve.",
            GTM, False,
            "network_coalition_strategist"),
}

RED_STAGES = {"red_market": "market", "red_legal": "legal", "red_ops": "operations"}


@lru_cache
def charters() -> dict:
    return {c["id"]: c for c in json.loads(CHARTERS.read_text(encoding="utf-8"))["parent_council"]}


def system_prompt(stage: str) -> str:
    slot, title, instruction, _, _, duty = STAGES[stage]
    never = "; ".join(charters()[duty]["prohibited"])
    return f"{AUTHORITY}\n\nROLE: {slot} — {title}.\nNEVER: {never}.\nTASK: {instruction}"
