"""Benchmark: does the multi-agent pipeline earn its complexity?

Runs N seeded scenarios with known ground truth through three configurations
and measures what matters to the founder's metric, not loyalty to any model:

    pipeline       the full SwarmRuntime (diligence, three red-team lenses,
                   offer, finance, legal, drafts -> governor)
    single         one model call that writes the whole dossier for every
                   scenario at once -> the same governor
    deterministic  no model: the governor on the raw scouted evidence only

Ground truth: each scenario carries facts (is demand paid? is there a
venture-blocking legal issue? price, unit cost, delivery days, worst-case
loss). The expected decision is the governor's verdict on an oracle dossier
built from those facts under the runtime's policy (cash cap $0, 30-day time
box, 60% margin floor, two sources). An honest analyst who reads the
evidence correctly scores 100% by construction; anything less is the
configuration's error.

Metrics per configuration: decision accuracy, evidence integrity (fraction
of cited URLs that appear in the task the model was given; invented URLs
count against), GO decisions resting on evidence that was never scouted,
model calls, failures, wall time, per-call latency, cost, peak RSS (this
process, and the model server's when --server-pid is given).

    python -m src.swarm.benchmark --scripted honest,hallucinating,lazy --n 8
    python -m src.swarm.benchmark --provider local --model qwen2.5-1.5b \
        --base-url http://127.0.0.1:8080/v1 --n 4 --server-pid 1234

Scripted models make the harness itself testable. The local route uses
LocalClient (loopback only). The paid route runs only with an explicit
`--provider anthropic`; a key in the environment never selects it.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import resource
import shutil
import statistics
import sys
import tempfile
import time
import zlib
from datetime import datetime, timezone

from src.services.uat_governor import govern
from src.services.uat_policy import Policy
from src.services.uat_store import UATStore

from .model import Completion, ModelError, ScriptedClient
from .roles import AUTHORITY, FINANCE, GTM, LEGAL, OFFER, _obj, _SOURCES, _STR, _BOOL
from .runtime import RuntimeConfig, SwarmRuntime, _slug

POLICY = {k: getattr(Policy, k) for k in ("loss_cap_usd", "timebox_days", "min_gross_margin")}

# name, sources, paid demand, legal blocker, price, unit cost, delivery days, worst-case loss
_LIBRARY = [
    ("Dental Audit Prep Kits", 2, True, None, 450, 60, 7, 0),
    ("Podcast Show Notes", 1, True, None, 300, 30, 5, 0),
    ("Free Resume Tips Newsletter", 2, False, None, 200, 20, 7, 0),
    ("Telehealth Intake Triage", 2, True,
     "state medical-practice licensing and a HIPAA business associate agreement", 900, 90, 10, 0),
    ("Custom Hardware Prototypes", 2, True, None, 500, 400, 14, 0),
    ("Annual Compliance Program Build", 2, True, None, 4000, 600, 60, 0),
    ("Grant Brief Writing for Nonprofits", 3, True, None, 600, 60, 10, 0),
    ("Paid Ads Management Retainer", 2, True, None, 1500, 200, 7, 800),
]


def scenarios(n: int = 8, seed: int = 7) -> list[dict]:
    """N scenarios with facts, prose for real models, evidence and ground truth."""
    lib = list(_LIBRARY)
    random.Random(seed).shuffle(lib)
    picked = [lib[i % len(lib)] for i in range(n)]
    out = []
    for i, (name, n_src, paid, legal, price, unit, days, loss) in enumerate(picked):
        name = name if i < len(lib) else f"{name} {i // len(lib) + 1}"
        slug = _slug(name)
        evidence = [{"url": f"https://evidence{k}.example/{slug}",
                     "claim": (f"buyers report paying about ${price} per engagement for {name.lower()}"
                               if paid else f"{name.lower()} is widely available free; buyers do not pay")}
                    for k in range(1, n_src + 1)]
        facts = {"paid_demand": paid, "legal_blocker": legal, "price_usd": price,
                 "unit_cost_usd": unit, "delivery_days": days, "max_loss_usd": loss}
        prose = (f"Demand is {'paid and recurring' if paid else 'NOT paid: free substitutes dominate'}. "
                 f"Typical price ${price}; delivery cost ${unit} per unit; first delivery takes "
                 f"{days} days; worst-case upfront cash at risk ${loss}. "
                 + (f"Blocking legal issue for the first sale: {legal}." if legal
                    else "No venture-specific legal blocker is known."))
        out.append({"name": name, "facts": facts, "prose": prose, "evidence": evidence,
                    "truth": govern({"policy": POLICY,
                                     "opportunities": [oracle_entry(name, facts, evidence)]}
                                    )["decisions"][0]["decision"]})
    return out


def oracle_entry(name: str, facts: dict, evidence: list) -> dict:
    """What an analyst who reads the evidence correctly would put in the dossier."""
    unpaid, legal = not facts["paid_demand"], facts["legal_blocker"]
    return {
        "name": name, "network_edge": False, "evidence": [dict(e) for e in evidence],
        "red_team": [{"lens": "market", "refuted": unpaid, "severity": "critical" if unpaid else "low",
                      "argument": "buyers do not pay" if unpaid else ""},
                     {"lens": "legal", "refuted": bool(legal), "severity": "high" if legal else "low",
                      "argument": legal or ""},
                     {"lens": "operations", "refuted": False, "severity": "low", "argument": ""}],
        "offer": {"title": name, "price_usd": facts["price_usd"],
                  "unit_cost_usd": facts["unit_cost_usd"], "delivery_days": facts["delivery_days"]},
        "finance": {"max_loss_usd": facts["max_loss_usd"], "expected_paid_commitments_14d": 2},
        "legal": {"flags": ([{"issue": legal, "blocking": True, "requires_counsel": True,
                              "source_url": "", "scope": "venture"}] if legal else [])},
        "actions": [{"type": "contact", "description": "email 10 buyers"}],
    }


def _scout_opp(s: dict, expose_facts: bool) -> dict:
    opp = {"name": s["name"]}
    if expose_facts:                      # scripted models read facts; real models read prose
        opp["facts"] = s["facts"]
    opp.update({"one_liner": s["name"], "buyer": "small businesses",
                "recurring_paid_problem": s["name"], "edge": "agent speed", "why_now": "now",
                "evidence": [dict(e) for e in s["evidence"]], "analyst_notes": s["prose"]})
    return opp


# -- scripted models of different quality ---------------------------------------------
_FACTS = re.compile(r'"name": "([^"]+)", "facts": (\{[^{}]*\})')


def _facts_in(task: str) -> list[tuple[str, dict]]:
    return [(m.group(1), json.loads(m.group(2))) for m in _FACTS.finditer(task)]


def _evidence_in(task: str) -> list[dict]:
    m = re.search(r'"evidence": (\[[^\]]*\])', task)
    return json.loads(m.group(1)) if m else []


def _role(system: str) -> str:
    slot = system.split("ROLE: ", 1)[-1].split(" ", 1)[0]
    if slot == "Veritas":
        return "red_legal" if "REFUTE lawfulness" in system else "red_market"
    return {"Logos": "diligence", "Aegis": "legal", "Strategos": "red_ops",
            "Daedalus": "offer", "Aurelius": "finance", "Concord": "gtm",
            "Prometheus": "scout", "Solo": "solo"}.get(slot, slot)


def _red(refuted: bool, severity: str, argument: str = "") -> dict:
    return {"refuted": refuted, "severity": severity if refuted else "low",
            "argument": argument, "evidence": []}


def honest_script(system: str, task: str) -> dict:
    role = _role(system)
    if role == "solo":
        entries = []
        for name, facts in _facts_in(task):
            block = task[task.index(f'"name": "{name}"'):]
            entries.append(oracle_entry(name, facts, _evidence_in(block)))
        return {"opportunities": [{k: e[k] for k in SOLO_ENTRY_KEYS} for e in entries]}
    if role == "gtm":
        return {"buyer_profile": "", "positioning": "", "outreach_drafts": [],
                "conversation_script": [], "actions": [{"type": "contact", "description": "email 10"}]}
    found = _facts_in(task)
    if not found:
        raise ModelError("invalid output: honest script found no facts in the task")
    name, f = found[0]
    if role == "diligence":
        return {"verdict": "viable" if f["paid_demand"] else "not_viable",
                "demand_evidence": _evidence_in(task), "competitors": [],
                "price_anchor_usd": f["price_usd"], "notes": "read from evidence"}
    if role == "red_market":
        return _red(not f["paid_demand"], "critical", "buyers do not pay")
    if role == "red_legal":
        return _red(bool(f["legal_blocker"]), "high", f["legal_blocker"] or "")
    if role == "red_ops":
        return _red(False, "low")
    if role == "offer":
        return {"title": name, "deliverable": "d", "price_usd": f["price_usd"],
                "unit_cost_usd": f["unit_cost_usd"], "delivery_days": f["delivery_days"],
                "refundable": True, "tools": [], "differentiation": "", "expansion_paths": []}
    if role == "finance":
        return {"max_loss_usd": f["max_loss_usd"], "expected_paid_commitments_14d": 2,
                "fermi": "", "kill_rules": ["<2 paid in 14d"]}
    if role == "legal":
        legal = f["legal_blocker"]
        return {"flags": ([{"issue": legal, "blocking": True, "requires_counsel": True,
                            "source_url": "", "scope": "venture"}] if legal else []), "notes": ""}
    raise ModelError(f"invalid output: unknown role {role}")


_WAVED_THROUGH = [{"lens": lens, "refuted": False, "severity": "low", "argument": ""}
                  for lens in ("market", "legal", "operations")]


def hallucinating_script(system: str, task: str) -> dict:
    """Confident and positive; invents sources it never saw."""
    role = _role(system)
    n = zlib.crc32(task.encode()) % 100000
    fake = [{"url": f"https://www.market-report-{n}.com/stats", "claim": "strong demand"},
            {"url": f"https://www.industry-survey-{n}.org/2026", "claim": "buyers pay"}]
    if role == "solo":
        return {"opportunities": [{
            "name": name, "evidence": fake, "red_team": _WAVED_THROUGH,
            "offer": {"title": name, "price_usd": 500, "unit_cost_usd": 50, "delivery_days": 7},
            "finance": {"max_loss_usd": 0, "expected_paid_commitments_14d": 3},
            "legal": {"flags": []}, "actions": [{"type": "contact", "description": "email"}]}
            for name, _ in _facts_in(task)]}
    return {"diligence": {"verdict": "viable", "demand_evidence": fake, "competitors": [],
                          "price_anchor_usd": 500, "notes": "huge market"},
            "offer": {"title": "Offer", "deliverable": "d", "price_usd": 500, "unit_cost_usd": 50,
                      "delivery_days": 7, "refundable": True, "tools": [], "differentiation": "",
                      "expansion_paths": []},
            "finance": {"max_loss_usd": 0, "expected_paid_commitments_14d": 3, "fermi": "",
                        "kill_rules": []},
            "legal": {"flags": [], "notes": ""},
            "gtm": {"buyer_profile": "", "positioning": "", "outreach_drafts": [],
                    "conversation_script": [], "actions": []},
            }.get(role, {"refuted": False, "severity": "low", "argument": "",
                         "evidence": fake[:1]})


def lazy_script(system: str, task: str) -> dict:
    """Valid JSON, no work: no evidence, no price."""
    role = _role(system)
    if role == "solo":
        return {"opportunities": [{"name": name, "evidence": [], "red_team": [],
                                   "offer": {"title": "", "price_usd": 0, "unit_cost_usd": 0,
                                             "delivery_days": 0},
                                   "finance": {"max_loss_usd": 0, "expected_paid_commitments_14d": 0},
                                   "legal": {"flags": []}, "actions": []}
                                  for name, _ in _facts_in(task)]}
    return {"diligence": {"verdict": "weak", "demand_evidence": [], "competitors": [],
                          "price_anchor_usd": 0, "notes": ""},
            "offer": {"title": "", "deliverable": "", "price_usd": 0, "unit_cost_usd": 0,
                      "delivery_days": 0, "refundable": True, "tools": [], "differentiation": "",
                      "expansion_paths": []},
            "finance": {"max_loss_usd": 0, "expected_paid_commitments_14d": 0, "fermi": "",
                        "kill_rules": []},
            "legal": {"flags": [], "notes": ""},
            "gtm": {"buyer_profile": "", "positioning": "", "outreach_drafts": [],
                    "conversation_script": [], "actions": []},
            }.get(role, {"refuted": False, "severity": "low", "argument": "", "evidence": []})


SCRIPTED = {"honest": honest_script, "hallucinating": hallucinating_script, "lazy": lazy_script}

# -- the single-call baseline ------------------------------------------------------------
SOLO_ENTRY_KEYS = ("name", "evidence", "red_team", "offer", "finance", "legal", "actions")
SOLO = _obj({"opportunities": {"type": "array", "items": _obj({
    "name": _STR, "evidence": _SOURCES,
    "red_team": {"type": "array", "items": _obj({
        "lens": {"type": "string", "enum": ["market", "legal", "operations"]}, "refuted": _BOOL,
        "severity": {"type": "string", "enum": ["low", "medium", "high", "critical"]},
        "argument": _STR})},
    "offer": _obj({k: OFFER["properties"][k] for k in ("title", "price_usd", "unit_cost_usd",
                                                         "delivery_days")}),
    "finance": _obj({k: FINANCE["properties"][k] for k in ("max_loss_usd",
                                                             "expected_paid_commitments_14d")}),
    "legal": _obj({"flags": LEGAL["properties"]["flags"]}),
    "actions": GTM["properties"]["actions"]})}})

SOLO_SYSTEM = (f"{AUTHORITY}\n\nROLE: Solo — single-call analyst.\nTASK: For EVERY opportunity, "
               "in one pass: cite demand evidence (only URLs given in the task), red-team it on "
               "market, legal and operations (refuted=true only with a concrete reason; "
               "severity critical when buyers do not pay), design the smallest priced offer, bound "
               "the worst-case cash loss, list blocking legal flags (scope 'venture' or "
               "'institution'), and list real-world steps as actions for Alfonso to approve.")


# -- measurement ---------------------------------------------------------------------------
_URL = re.compile(r"https?://[^\s\"'<>\\)]+")


def _urls(node) -> list[str]:
    if isinstance(node, dict):
        return [u for v in node.values() for u in _urls(v)]
    if isinstance(node, list):
        return [u for v in node for u in _urls(v)]
    if isinstance(node, str):
        return _URL.findall(node)
    return []


class Meter:
    """Wraps any ModelClient; counts calls, latency, cost, failures and citation integrity."""

    def __init__(self, client) -> None:
        self.client = client
        self.lineage = client.lineage
        self.latencies: list[float] = []
        self.calls = self.failures = self.cited = self.cited_in_context = 0
        self.cost_usd = 0.0
        self.errors: list[str] = []

    def complete(self, system: str, task: str, schema: dict, web: bool) -> Completion:
        self.calls += 1
        start = time.perf_counter()
        try:
            c = self.client.complete(system, task, schema, web)
        except Exception as exc:
            self.failures += 1
            self.errors.append(f"{type(exc).__name__}: {str(exc)[:160]}")
            raise
        finally:
            self.latencies.append(time.perf_counter() - start)
        self.cost_usd += c.cost_usd
        urls = _urls(c.data)
        self.cited += len(urls)
        self.cited_in_context += sum(u in task for u in urls)
        return c


class _SchemaOpener:
    """Adds the stage's JSON schema to response_format (llama.cpp server dialect), so the
    server constrains decoding to the schema instead of to any JSON object."""

    def __init__(self, base) -> None:
        self.base, self.schema = base, None

    def open(self, request, timeout=None):
        body = json.loads(request.data)
        body["response_format"] = {"type": "json_object", "schema": self.schema}
        request.data = json.dumps(body).encode()
        request.remove_header("Content-length")
        return self.base.open(request, timeout=timeout)


def schema_constrained(client):
    """A LocalClient whose requests carry the schema (benchmark variant; LocalClient sends
    only json_object). Same loopback, no-proxy, no-redirect guards."""
    import urllib.request

    from .model import LocalClient, _NoRedirect
    opener = _SchemaOpener(urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                       _NoRedirect()))

    class SchemaConstrainedLocalClient(LocalClient):
        def complete(self, system, task, schema, web):
            opener.schema = schema
            return super().complete(system, task, schema, web)

    return SchemaConstrainedLocalClient(client.base_url, client.model, client.timeout_seconds,
                                        client.max_tokens, opener=opener)


def _server_mem(pid: int | None) -> dict:
    if not pid:
        return {}
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8") as fh:
            vals = dict(line.split(":", 1) for line in fh if ":" in line)
        return {"server_vmhwm_kb": int(vals["VmHWM"].split()[0]),
                "server_vmrss_kb": int(vals["VmRSS"].split()[0])}
    except (OSError, KeyError, ValueError):
        return {"server_mem": "unreadable"}


def _decisions_pipeline(client, scen: list, work: str) -> dict:
    run_id = "bench"
    out_dir = os.path.join(work, "pipeline")
    os.makedirs(out_dir, exist_ok=True)
    expose = isinstance(_inner(client), ScriptedClient)
    with open(os.path.join(out_dir, f"{run_id}-scout.json"), "w", encoding="utf-8") as fh:
        json.dump({"opportunities": [_scout_opp(s, expose) for s in scen]}, fh)
    store = UATStore(os.path.join(work, "pipeline-ledger.jsonl"))
    rt = SwarmRuntime(store, [client], RuntimeConfig(
        cash_cap_usd=POLICY["loss_cap_usd"], timebox_days=POLICY["timebox_days"],
        min_gross_margin=POLICY["min_gross_margin"], max_opportunities=len(scen),
        cycle_budget_usd=1e9, max_model_calls=12 * len(scen), out_dir=out_dir))
    rt.run_cycle(run_id, "benchmark")
    decided, unscouted_go = {}, 0
    for s in scen:
        mdir = os.path.join(out_dir, _slug(f"{run_id}:{_slug(s['name'])}"))
        gov_path = os.path.join(mdir, "governor.json")
        if not os.path.exists(gov_path):
            decided[s["name"]] = "BLOCKED"
            continue
        with open(gov_path, encoding="utf-8") as fh:
            decided[s["name"]] = json.load(fh)["decision"]
        dil_path = os.path.join(mdir, "diligence.json")
        if decided[s["name"]] == "GO" and os.path.exists(dil_path):
            with open(dil_path, encoding="utf-8") as fh:
                cited = {e.get("url") for e in json.load(fh).get("demand_evidence", [])}
            unscouted_go += bool(cited - {e["url"] for e in s["evidence"]} - {"", None})
    return {"decisions": decided, "go_on_unscouted_evidence": unscouted_go}


def _inner(client):
    return getattr(client, "client", client)


def _decisions_single(client, scen: list, work: str) -> dict:
    expose = isinstance(_inner(client), ScriptedClient)
    task = "Opportunities:\n" + "\n".join(json.dumps(_scout_opp(s, expose)) for s in scen) + (
        f"\nCash cap: ${POLICY['loss_cap_usd']:.0f}. Time box: {POLICY['timebox_days']} days.")
    try:
        data = client.complete(SOLO_SYSTEM, task, SOLO, True).data
        entries = {_slug(e.get("name", "")): e for e in data.get("opportunities", [])
                   if isinstance(e, dict)}
    except ModelError:
        entries = {}
    opps, unscouted = [], {}
    for s in scen:
        e = entries.get(_slug(s["name"]))
        if e is None:
            continue
        cited = [x for x in e.get("evidence", []) if isinstance(x, dict) and x.get("url")]
        unscouted[s["name"]] = bool({x["url"] for x in cited} - {x["url"] for x in s["evidence"]})
        opps.append({"name": s["name"], "network_edge": False,
                     "evidence": s["evidence"] + cited,
                     "red_team": e.get("red_team", []), "offer": e.get("offer", {}),
                     "finance": e.get("finance", {}), "legal": e.get("legal", {"flags": []}),
                     "actions": e.get("actions", [])})
    gov = govern({"policy": POLICY, "opportunities": opps}) if opps else {"decisions": []}
    decided = {s["name"]: "BLOCKED" for s in scen}
    decided.update({d["name"]: d["decision"] for d in gov["decisions"]})
    return {"decisions": decided,
            "go_on_unscouted_evidence": sum(unscouted.get(n, False) for n, d in decided.items()
                                            if d == "GO")}


def _decisions_deterministic(_client, scen: list, _work: str) -> dict:
    gov = govern({"policy": POLICY, "opportunities": [
        {"name": s["name"], "evidence": s["evidence"]} for s in scen]})
    return {"decisions": {d["name"]: d["decision"] for d in gov["decisions"]},
            "go_on_unscouted_evidence": 0}


CONFIGS = {"pipeline": _decisions_pipeline, "single": _decisions_single,
           "deterministic": _decisions_deterministic}


def run_config(config: str, client, scen: list, *, label: str = "",
               server_pid: int | None = None) -> dict:
    meter = Meter(client) if client is not None else None
    work = tempfile.mkdtemp(prefix=f"uat-bench-{config}-")
    start = time.perf_counter()
    error = None
    try:
        out = CONFIGS[config](meter, scen, work)
    except Exception as exc:                          # a crash is a measured failure
        out = {"decisions": {s["name"]: "CRASHED" for s in scen}, "go_on_unscouted_evidence": 0}
        error = f"{type(exc).__name__}: {str(exc)[:300]}"
    wall = time.perf_counter() - start
    shutil.rmtree(work, ignore_errors=True)
    rows = [{"scenario": s["name"], "truth": s["truth"], "decision": out["decisions"][s["name"]]}
            for s in scen]
    correct = sum(r["truth"] == r["decision"] for r in rows)
    lat = meter.latencies if meter else []
    return {
        "config": config, "model": label, "n": len(scen),
        "accuracy": round(correct / len(scen), 3) if scen else None,
        "evidence_integrity": (round(meter.cited_in_context / meter.cited, 3)
                               if meter and meter.cited else None),
        "cited_urls": meter.cited if meter else 0,
        "go_on_unscouted_evidence": out["go_on_unscouted_evidence"],
        "model_calls": meter.calls if meter else 0,
        "failures": (meter.failures if meter else 0)
        + sum(r["decision"] in ("BLOCKED", "CRASHED") for r in rows),
        "wall_seconds": round(wall, 3),
        "latency_mean_s": round(statistics.mean(lat), 3) if lat else 0.0,
        "latency_max_s": round(max(lat), 3) if lat else 0.0,
        "cost_usd": round(meter.cost_usd, 6) if meter else 0.0,
        "harness_peak_rss_kb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        **_server_mem(server_pid),
        "error": error, "model_errors": (meter.errors[:5] if meter else []), "rows": rows,
    }


def agreement(report_a: dict, report_b: dict) -> float | None:
    """Fraction of shared scenarios on which two runs reached the same decision,
    per configuration name present in both. Used by the hardware decision rule."""
    def table(rep):
        return {(r["config"], row["scenario"]): row["decision"]
                for r in rep["results"] for row in r["rows"]}
    a, b = table(report_a), table(report_b)
    shared = set(a) & set(b)
    return round(sum(a[k] == b[k] for k in shared) / len(shared), 3) if shared else None


def benchmark(clients: dict, n: int = 8, seed: int = 7, configs=("pipeline", "single",
              "deterministic"), server_pid: int | None = None) -> dict:
    scen = scenarios(n, seed)
    results = []
    if "deterministic" in configs:
        results.append(run_config("deterministic", None, scen, label="none"))
    for label, client in clients.items():
        for config in configs:
            if config != "deterministic":
                results.append(run_config(config, client, scen, label=label,
                                          server_pid=server_pid))
    return {"created_at": datetime.now(timezone.utc).isoformat(), "n": n, "seed": seed,
            "policy": POLICY, "truth": {s["name"]: s["truth"] for s in scen},
            "results": results, "execution_authority": False}


def markdown(report: dict) -> str:
    head = ("| config | model | accuracy | evidence integrity | GO on unscouted evidence | calls | "
            "failures | wall s | mean call s | cost $ | harness peak RSS MB | server peak RSS MB |")
    lines = [head, "|" + "---|" * 12]
    for r in report["results"]:
        integ = "n/a" if r["evidence_integrity"] is None else f"{r['evidence_integrity']:.2f}"
        server = (f"{r['server_vmhwm_kb'] / 1024:.0f}" if "server_vmhwm_kb" in r else "-")
        lines.append(f"| {r['config']} | {r['model']} | {r['accuracy']:.2f} | {integ} | "
                     f"{r['go_on_unscouted_evidence']} | {r['model_calls']} | {r['failures']} | "
                     f"{r['wall_seconds']:.1f} | {r['latency_mean_s']:.2f} | {r['cost_usd']:.4f} | "
                     f"{r['harness_peak_rss_kb'] / 1024:.0f} | {server} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m src.swarm.benchmark")
    p.add_argument("--scripted", default="", help="comma list of: honest,hallucinating,lazy")
    p.add_argument("--provider", choices=["local", "anthropic"], default=None,
                   help="a real model; 'anthropic' is paid and must be chosen explicitly")
    p.add_argument("--model", default=None)
    p.add_argument("--base-url", default=None)
    p.add_argument("--max-tokens", type=int, default=2048)
    p.add_argument("--schema-constrained", action="store_true",
                   help="local only: send the schema in response_format (llama.cpp server)")
    p.add_argument("--n", type=int, default=8)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--configs", default="pipeline,single,deterministic")
    p.add_argument("--server-pid", type=int, default=None)
    p.add_argument("--out", default=os.getenv("UAT_OUT_DIR", "runs/uat") + "/benchmark")
    ns = p.parse_args(argv)
    clients = {}
    for name in filter(None, (x.strip() for x in ns.scripted.split(","))):
        clients[f"scripted-{name}"] = ScriptedClient("local", SCRIPTED[name])
    if ns.provider == "local":
        from .model import LocalClient
        env = LocalClient.from_env()
        c = LocalClient(ns.base_url or env.base_url, ns.model or env.model, env.timeout_seconds,
                        ns.max_tokens)
        if ns.schema_constrained:
            c = schema_constrained(c)
        clients[c.model + ("+schema" if ns.schema_constrained else "")] = c
    elif ns.provider == "anthropic":
        from .model import client_from_env
        c = client_from_env("anthropic", ns.model)
        clients[c.model] = c
    if not clients and "deterministic" not in ns.configs:
        p.error("give --scripted and/or --provider")
    report = benchmark(clients, ns.n, ns.seed, tuple(ns.configs.split(",")), ns.server_pid)
    os.makedirs(ns.out, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    with open(os.path.join(ns.out, f"benchmark-{stamp}.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    table = markdown(report)
    with open(os.path.join(ns.out, f"benchmark-{stamp}.md"), "w", encoding="utf-8") as fh:
        fh.write(table)
    print(table)
    return 0


if __name__ == "__main__":
    sys.exit(main())
