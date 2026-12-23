"""Thesis-fit ranking tests.

The scorer ranks; it never decides. Missing evidence is "unassessed", not
zero and not one; the control layer is read from what the offer sells, not
the domain it sits in; and a KILL stays a KILL however well it fits.
"""
import copy

from src.services.uat_governor import govern
from src.services.uat_thesis import CRITERIA, classify_control_layer, rank, score

SRC = [{"url": "https://a.example/1"}, {"url": "https://b.example/2"}]


def _opp(name, **kw):
    base = {"name": name, "evidence": SRC, "red_team": [
                {"lens": "market", "refuted": False}, {"lens": "operations", "refuted": False}],
            "offer": {"title": "Deadline audit", "deliverable": "a credentialing deadline audit",
                      "price_usd": 500, "unit_cost_usd": 50, "delivery_days": 7,
                      "expansion_paths": ["monthly monitoring"], "differentiation": "speed"},
            "finance": {"max_loss_usd": 0, "expected_paid_commitments_14d": 0.7},
            "legal": {"flags": []}, "actions": [],
            "scout": {"recurring_paid_problem": "payer recredentialing deadlines are missed"}}
    base.update(kw)
    return base


def _dossier(*opps):
    return {"policy": {"loss_cap_usd": 500}, "opportunities": list(opps)}


def test_missing_is_unassessed_not_zero_not_one():
    s = score({"name": "bare"})
    assert s["thesis_fit"] is None and s["coverage"] == 0.0
    assert set(s["unassessed"]) == set(CRITERIA)
    for c in s["criteria"].values():
        assert c["score"] is None and c["status"] == "unassessed" and c["evidence_field"] is None


def test_each_assessed_criterion_names_its_evidence_field():
    s = score(_opp("x"))
    for name, c in s["criteria"].items():
        if c["status"] == "assessed":
            assert c["evidence_field"], name
            assert 0.0 <= c["score"] <= 1.0
    assert s["criteria"]["capital_light"]["evidence_field"] == "finance.max_loss_usd"
    assert s["criteria"]["capital_light"]["score"] == 1.0
    um = s["criteria"]["unit_economics"]
    assert "unassessed: recurring, churn" in um["basis"]
    assert s["criteria"]["participant_strength"]["status"] == "unassessed"


def test_explicit_thesis_fields_win_over_text():
    o = _opp("x", thesis={"trapped_value_usd_per_year": 1e9, "startup_capital_usd": 0,
                          "recurring": True, "monthly_churn": 0.0,
                          "participants_strengthened": True, "founder_minutes_per_unit": 0,
                          "control_layer": "source-of-truth",
                          "compounding_mechanism": "every verification enriches the record"})
    s = score(o)
    assert s["coverage"] == 1.0 and s["unassessed"] == []
    assert s["criteria"]["trapped_value"]["score"] == 1.0
    assert s["criteria"]["trapped_value"]["evidence_field"] == "thesis.trapped_value_usd_per_year"
    assert s["control_layer"]["control_layer"] == "source-of-truth"


def test_control_layer_by_form_not_domain():
    audit = classify_control_layer(_opp("x"))
    assert audit["control_layer"] == "service"
    assert audit["adjacent_rail"]["rail"] == "eligibility/credentialing"
    rail = classify_control_layer(_opp("y", offer={
        "title": "Credential verification API",
        "deliverable": "primary source verification results payers accept"}))
    assert rail["control_layer"] == "eligibility/credentialing"
    assert rail["adjacent_rail"] is None
    for title, layer in (("Provider registry", "source-of-truth"),
                         ("Escrow for contractor payouts", "settlement"),
                         ("Referral routing layer", "routing"),
                         ("Clinic staffing marketplace", "marketplace"),
                         ("Scheduling SaaS", "software"),
                         ("Compliance toolkit", "product"),
                         ("Something unusual", "service")):
        got = classify_control_layer({"offer": {"title": title, "deliverable": ""}})
        assert got["control_layer"] == layer, title
    assert classify_control_layer({})["status"] == "unassessed"


def test_rank_never_overrides_the_governor():
    great = _opp("great-but-dead", red_team=[{"lens": "market", "refuted": True,
                                              "severity": "critical"}],
                 thesis={"trapped_value_usd_per_year": 1e9, "control_layer": "settlement",
                         "participants_strengthened": True, "recurring": True,
                         "monthly_churn": 0.01, "founder_minutes_per_unit": 0})
    plain = _opp("plain-go")
    dossier = _dossier(great, plain)
    gov = govern(copy.deepcopy(dossier))
    before = {d["name"]: d["decision"] for d in gov["decisions"]}
    rows = rank(gov, dossier)
    assert [r["name"] for r in rows] == ["plain-go", "great-but-dead"]
    dead = rows[1]
    assert dead["decision"] == "KILL" and dead["gate_overridden"] is False
    assert dead["thesis_fit"] > rows[0]["thesis_fit"]
    assert "do not revive" in dead["note"]
    assert {d["name"]: d["decision"] for d in gov["decisions"]} == before
    assert all(r["execution_authority"] is False for r in rows)


def test_within_a_gate_fit_orders_and_unassessed_goes_last():
    rail = _opp("rail", offer=dict(_opp("r")["offer"], title="Credential verification API",
                                   deliverable="attestation payers accept"))
    service = _opp("service", offer=dict(_opp("s")["offer"], title="Permit audit", deliverable="a permit audit"))
    dossier = _dossier(service, rail)
    gov = govern(copy.deepcopy(dossier))
    assert gov["counts"]["GO"] == 2
    rows = rank(gov, dossier)
    assert [r["name"] for r in rows] == ["rail", "service"]
    assert [r["rank"] for r in rows] == [1, 2]
    gov["decisions"].append({"name": "ghost", "decision": "GO", "decision_verb": "VALIDATE"})
    assert rank(gov, dossier)[-1]["name"] == "ghost"          # nothing assessed: last in gate


def test_deterministic():
    dossier = _dossier(_opp("a"), _opp("b", finance={"max_loss_usd": 400}))
    gov = govern(copy.deepcopy(dossier))
    assert rank(gov, dossier) == rank(gov, dossier)
