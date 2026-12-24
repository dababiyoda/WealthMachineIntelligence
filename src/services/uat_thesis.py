"""UAT thesis fit — rank governed opportunities against the founder's seven criteria.

The governor (uat_governor.py) decides GO / REWORK / KILL / HOLD from fixed
gates. This module only RANKS: it never changes a decision, never revives a
KILL and never grants authority. It scores each dossier opportunity on the
founder's search criteria:

    trapped_value          large recurring economic value trapped behind
                           broken systems
    capital_light          minimal startup capital and overhead
    unit_economics         high margins, recurring revenue, low churn,
                           strong demand
    compounding_advantage  a structural advantage that compounds
    control_point          a chance to become the accepted source of truth,
                           eligibility mechanism, default routing layer or
                           settlement infrastructure
    participant_strength   the model gets stronger by making participants
                           stronger
    delegation             progressive delegation: the founder is not the
                           operational bottleneck

Each criterion is 0..1 with the evidence field it used and a basis. A
missing field is ``"unassessed"`` with score ``None``: missing is not zero
and not one, and the composite averages assessed criteria only, reporting
coverage beside it. Explicit numbers in an optional ``thesis`` block on the
opportunity win over inference from offer / finance / legal / scout text;
text-only inference is capped and labelled as such.

``control_layer`` classifies what the offer SELLS — service | product |
software | marketplace | eligibility/credentialing | routing | settlement |
source-of-truth — by the form of the deliverable, not the domain it sits in.
An audit about credentialing is a service; owning the verification an
institution relies on is eligibility. When the domain touches a rail the
offer does not own, ``adjacent_rail`` says so.

Deterministic: same inputs, same output. execution_authority is False.
"""

from __future__ import annotations

import math

CRITERIA = ("trapped_value", "capital_light", "unit_economics", "compounding_advantage",
            "control_point", "participant_strength", "delegation")

CONTROL_LAYERS = ("service", "product", "software", "marketplace", "eligibility/credentialing",
                  "routing", "settlement", "source-of-truth")

# How much of the transaction each layer governs (a stated prior, not data).
CONTROL_WEIGHT = {"service": 0.1, "product": 0.25, "software": 0.35, "marketplace": 0.55,
                  "routing": 0.75, "eligibility/credentialing": 0.8, "settlement": 0.85,
                  "source-of-truth": 0.9}

# Form markers, checked against what is sold (offer title + deliverable), in
# precedence order. Strong phrases only for the control layers, so a domain
# word ("credentialing") alone never promotes a service to a rail.
FORM_MARKERS = (
    ("source-of-truth", ("source of truth", "system of record", "registry", "canonical record",
                         "database of record", "directory of record")),
    ("settlement", ("settlement", "escrow", "clearing", "payout rail", "payment rail",
                    "remittance")),
    ("routing", ("default routing", "routing layer", "dispatch", "referral routing",
                 "intake routing", "matching engine")),
    ("eligibility/credentialing", ("eligibility check", "eligibility api", "verification api",
                                   "credential verification", "primary source verification",
                                   "attestation", "issue credential", "issues credentials",
                                   "verified credential", "certification body")),
    ("marketplace", ("marketplace", "two-sided", "exchange between")),
    ("software", ("saas", "software", " api", "platform", "dashboard", "app ", "automation tool",
                  "subscription tool")),
    ("service", ("audit", "done-for-you", "done for you", "consult", "service", "review",
                 "prep", "managed", "coaching", "setup", "cleanup", "filing")),
    ("product", ("kit", "template", "report", "course", "toolkit", "guide", "playbook")),
)

# Domain words that mean the transaction has a rail someone could own.
RAIL_DOMAINS = (
    ("eligibility/credentialing", ("credential", "eligibility", "license", "licensure",
                                   "accredit", "certif", "enrollment", "revalidation")),
    ("settlement", ("payment", "claims", "billing", "invoice", "payout", "reimburse")),
    ("routing", ("referral", "intake", "scheduling", "dispatch", "lead")),
    ("source-of-truth", ("directory", "roster", "provider data", "registry", "records")),
)

PARTICIPANT_TERMS = ("member", "participant", "portable", "share", "referral", "partner",
                     "network", "co-op", "cooperative", "reputation", "track record")

GATE_ORDER = {"GO": 0, "REWORK": 1, "HOLD_FOR_COUNSEL": 2, "KILL": 3}


def _get(d, *path):
    node = d
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def _num(value):
    if isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _clamp(x: float) -> float:
    return round(max(0.0, min(1.0, x)), 3)


def _crit(score, field, basis) -> dict:
    if score is None:
        return {"score": None, "status": "unassessed", "evidence_field": None, "basis": basis}
    return {"score": _clamp(score), "status": "assessed", "evidence_field": field, "basis": basis}


def _text(opp: dict, *paths) -> str:
    parts = []
    for path in paths:
        v = _get(opp, *path)
        if isinstance(v, str):
            parts.append(v)
        elif isinstance(v, list):
            parts.extend(str(x) for x in v if isinstance(x, str))
    return " ".join(parts).lower()


def _red(opp: dict, lens: str):
    for r in opp.get("red_team", []) or []:
        if isinstance(r, dict) and r.get("lens") == lens:
            return r
    return None


# -- control layer ------------------------------------------------------------
def classify_control_layer(opp: dict) -> dict:
    """What the offer sells, by deliverable form; and any adjacent rail it does not own."""
    explicit = _get(opp, "thesis", "control_layer")
    sold = _text(opp, ("offer", "title"), ("offer", "deliverable"))
    domain = " ".join([sold, _text(opp, ("name",), ("scout", "one_liner"),
                                   ("scout", "recurring_paid_problem"), ("scout", "buyer"),
                                   ("offer", "differentiation"))])
    if explicit in CONTROL_LAYERS:
        layer, field, basis = explicit, "thesis.control_layer", "stated explicitly"
    elif sold.strip():
        layer, field, basis = None, "offer.title+offer.deliverable", ""
        padded = f" {sold} "
        for name, markers in FORM_MARKERS:
            hit = next((m for m in markers if m in padded), None)
            if hit:
                layer, basis = name, f"form marker '{hit.strip()}'"
                break
        if layer is None:
            layer, basis = "service", "no form marker; defaulted to service"
    else:
        return {"control_layer": None, "status": "unassessed", "evidence_field": None,
                "basis": "no offer title/deliverable and no thesis.control_layer",
                "adjacent_rail": None}
    adjacent = None
    for rail, words in RAIL_DOMAINS:
        hit = next((w for w in words if w in domain), None)
        if hit and CONTROL_WEIGHT[rail] > CONTROL_WEIGHT[layer]:
            adjacent = {"rail": rail, "domain_word": hit,
                        "note": f"the domain touches {rail}; the offer sells a {layer}, "
                                "not the rail itself"}
            break
    return {"control_layer": layer, "status": "assessed", "evidence_field": field,
            "basis": basis, "adjacent_rail": adjacent}


# -- the seven criteria --------------------------------------------------------
def _trapped_value(opp):
    v = _num(_get(opp, "thesis", "trapped_value_usd_per_year"))
    if v is not None and v > 0:
        return _crit((math.log10(v) - 5) / 4, "thesis.trapped_value_usd_per_year",
                     f"${v:,.0f}/yr on a log scale ($100k=0, $1B=1)")
    problem = _get(opp, "scout", "recurring_paid_problem")
    if isinstance(problem, str) and problem.strip():
        market = _red(opp, "market")
        if market and market.get("refuted"):
            return _crit(0.2, "scout.recurring_paid_problem",
                         "stated problem; market red team refuted it (text only)")
        return _crit(0.5, "scout.recurring_paid_problem",
                     "stated recurring problem, unquantified (text only, capped at 0.5)")
    return _crit(None, None, "no thesis.trapped_value_usd_per_year or scout.recurring_paid_problem")


def _capital_light(opp):
    v = _num(_get(opp, "thesis", "startup_capital_usd"))
    if v is not None and v >= 0:
        return _crit(1 / (1 + v / 500), "thesis.startup_capital_usd", f"${v:,.0f} startup capital")
    v = _num(_get(opp, "finance", "max_loss_usd"))
    if v is not None and v >= 0:
        return _crit(1 / (1 + v / 500), "finance.max_loss_usd", f"worst-case loss ${v:,.0f}")
    return _crit(None, None, "no thesis.startup_capital_usd or finance.max_loss_usd")


def _unit_economics(opp):
    subs, used, missing = [], [], []
    price, cost = _num(_get(opp, "offer", "price_usd")), _num(_get(opp, "offer", "unit_cost_usd"))
    if price and price > 0 and cost is not None:
        subs.append((price - cost) / price)
        used.append("offer.price_usd/unit_cost_usd")
    else:
        missing.append("margin")
    recurring = _get(opp, "thesis", "recurring")
    if isinstance(recurring, bool):
        subs.append(1.0 if recurring else 0.2)
        used.append("thesis.recurring")
    else:
        missing.append("recurring")
    churn = _num(_get(opp, "thesis", "monthly_churn"))
    if churn is not None and churn >= 0:
        subs.append(1 - min(1.0, churn / 0.10))      # 10%/month churn scores zero
        used.append("thesis.monthly_churn")
    else:
        missing.append("churn")
    demand = _num(_get(opp, "finance", "expected_paid_commitments_14d"))
    if demand is not None and demand >= 0:
        subs.append(min(1.0, demand / 3))            # 3 paid of 10 conversations scores one
        used.append("finance.expected_paid_commitments_14d")
    else:
        missing.append("demand")
    if not subs:
        return _crit(None, None, "no margin, recurrence, churn or demand field")
    basis = f"mean of {len(subs)}/4 sub-signals"
    if missing:
        basis += f"; unassessed: {', '.join(missing)}"
    return _crit(sum(subs) / len(subs), "+".join(used), basis)


def _compounding(opp):
    stated = _get(opp, "thesis", "compounding_mechanism")
    if isinstance(stated, str) and stated.strip():
        return _crit(0.7, "thesis.compounding_mechanism", "mechanism stated (text, capped at 0.7)")
    paths = _get(opp, "offer", "expansion_paths")
    diff = _get(opp, "offer", "differentiation")
    if isinstance(paths, list) or isinstance(diff, str):
        n = len(paths) if isinstance(paths, list) else 0
        score = 0.15 * min(n, 3) + (0.15 if isinstance(diff, str) and diff.strip() else 0.0)
        return _crit(score, "offer.expansion_paths+offer.differentiation",
                     f"{n} expansion paths (text only, capped at 0.6)")
    return _crit(None, None, "no thesis.compounding_mechanism or offer expansion fields")


def _control_point(opp, layer: dict):
    if layer["status"] != "assessed":
        return _crit(None, None, layer["basis"])
    return _crit(CONTROL_WEIGHT[layer["control_layer"]], layer["evidence_field"],
                 f"control layer '{layer['control_layer']}' ({layer['basis']})")


def _participant(opp, layer: dict):
    stated = _get(opp, "thesis", "participants_strengthened")
    if isinstance(stated, bool):
        return _crit(1.0 if stated else 0.0, "thesis.participants_strengthened", "stated")
    if isinstance(stated, str) and stated.strip():
        return _crit(0.7, "thesis.participants_strengthened", "mechanism stated (text, capped)")
    text = _text(opp, ("offer", "differentiation"), ("offer", "expansion_paths"),
                 ("scout", "edge"))
    hit = next((t for t in PARTICIPANT_TERMS if t in text), None)
    if hit and layer.get("control_layer") in ("marketplace", "eligibility/credentialing",
                                              "routing", "settlement", "source-of-truth"):
        return _crit(0.5, "offer.differentiation+scout.edge",
                     f"participant term '{hit}' on a {layer['control_layer']} layer (text only)")
    return _crit(None, None, "no thesis.participants_strengthened and no participant mechanism")


def _delegation(opp, decision: dict | None):
    minutes = _num(_get(opp, "thesis", "founder_minutes_per_unit"))
    if minutes is not None and minutes >= 0:
        return _crit(1 / (1 + minutes / 30), "thesis.founder_minutes_per_unit",
                     f"{minutes:g} founder minutes per delivered unit")
    ops = _red(opp, "operations")
    if ops is not None:
        if ops.get("refuted"):
            return _crit(0.2, "red_team[operations]",
                         "operations red team refuted agent-only delivery")
        return _crit(0.6, "red_team[operations]",
                     "operations red team could not refute agent-only delivery (capped at 0.6)")
    return _crit(None, None, "no thesis.founder_minutes_per_unit or operations red team")


def score(opp: dict, decision: dict | None = None) -> dict:
    """Thesis fit for one dossier opportunity. Never touches the decision."""
    layer = classify_control_layer(opp)
    crits = {"trapped_value": _trapped_value(opp), "capital_light": _capital_light(opp),
             "unit_economics": _unit_economics(opp), "compounding_advantage": _compounding(opp),
             "control_point": _control_point(opp, layer),
             "participant_strength": _participant(opp, layer),
             "delegation": _delegation(opp, decision)}
    assessed = [c["score"] for c in crits.values() if c["score"] is not None]
    return {"criteria": crits, "control_layer": layer,
            "thesis_fit": round(sum(assessed) / len(assessed), 3) if assessed else None,
            "coverage": round(len(assessed) / len(CRITERIA), 3),
            "unassessed": [k for k, c in crits.items() if c["score"] is None]}


def rank(gov_result: dict, dossier: dict) -> list[dict]:
    """Rank governed opportunities: gate first, thesis fit second.

    Order: GO, REWORK, HOLD_FOR_COUNSEL, KILL; within a gate, by thesis fit
    (unassessed last), then coverage, then name. A KILL stays a KILL however
    well it fits.
    """
    opps = {str(o.get("name") or o.get("id") or "unnamed"): o
            for o in (dossier or {}).get("opportunities", []) if isinstance(o, dict)}
    rows = []
    for d in gov_result.get("decisions", []):
        opp = opps.get(d["name"], {})
        s = score(opp, d)
        note = None
        if d["decision"] == "KILL" and (s["thesis_fit"] or 0) >= 0.6:
            note = "strong thesis fit but killed by a gate; keep for RailScout, do not revive"
        rows.append({"name": d["name"], "decision": d["decision"],
                     "decision_verb": d["decision_verb"], "gate_overridden": False,
                     **s, "note": note})
    rows.sort(key=lambda r: (GATE_ORDER.get(r["decision"], 9),
                             -(r["thesis_fit"] if r["thesis_fit"] is not None else -1),
                             -r["coverage"], r["name"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
        r["execution_authority"] = False
    return rows
