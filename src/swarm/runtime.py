"""UAT swarm runtime: the Income Streams Loop, run by real agents, on the record.

One cycle:

    scout (Prometheus) -> per opportunity, as a mission in the ledger:
      diligence (Logos) -> red team (Veritas / Aegis / Strategos, routed to a
      different model lineage than the producer where one exists) -> offer
      (Daedalus) -> finance (Aurelius) + legal (Aegis) -> deterministic governor
      -> drafts (Concord), only for an offer that passed -> independent review
      -> decision verb
    -> every stage recorded as a graded outcome; a founder brief written;
    every idea that is not a GO (including ones the cycle could not reach)
    kept as a RailScout packet for the Idea Refinery.

Runtime guards (pre-AG0; not a production claim):
  * stops         read before every model call and ledger write (uat_stops.py)
  * budget        every call reserves its worst case on disk before it is made
                  (uat_budget.py); without a budget only free calls are made
  * posture       nothing is spent on a venture that is held, paused or quarantined
  * isolation     a stage failure (refusal, truncation, bad JSON) blocks that
                  mission only; the cycle continues
  * idempotency   missions already in the ledger are skipped; the scout and
                  every finished stage are cached, so a rerun resumes instead
                  of repaying
  * authority     no stage can send, spend, sign or publish; every
                  consequential step lands in the human decision queue
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from src.services.kernel_contracts import packet_id, schema_validator
from src.services.uat_budget import Budget, BudgetExceeded
from src.services.uat_governor import govern
from src.services.uat_limits import RUN_CALLS, RUN_USD, budget_caps
from src.services.uat_missions import TRANSITIONS
from src.services.uat_policy import Policy
from src.services.uat_refusal import Refusal
from src.services.uat_stops import Stopped as SwarmPaused
from src.services.uat_store import UATStore

from .capabilities import CapabilityRegistry, slugify
from .failover import worst_case
from .feedback import Knowledge, consume_returns
from .model import ModelClient, ModelError, tokens_used
from .railscout import handoff
from .rehearsal import RehearsalConfig, RehearsalRefusal, rehearse
from .roles import RED_STAGES, STAGES, system_prompt

GO = "GO"


class StopRequested(RuntimeError):
    """The process was asked to end. The cycle closes its books; the mission keeps its place."""


@dataclass
class RuntimeConfig:
    cash_cap_usd: float = Policy.loss_cap_usd      # one policy source: uat_policy.Policy
    timebox_days: int = Policy.timebox_days
    min_gross_margin: float = Policy.min_gross_margin
    max_opportunities: int = 4
    cycle_budget_usd: float = RUN_USD    # model + search spend per cycle, over all its attempts
    max_model_calls: int = RUN_CALLS     # local inference is free of fees, not of resources
    tighter_caps: dict = field(default_factory=lambda: json.loads(os.getenv("UAT_TIGHTER_CAPS", "{}")))
    out_dir: str = "runs/uat"
    railscout_returns_dir: str | None = None   # RailScout refinements to learn from
    rehearse: bool = True          # synthetic commercial rehearsal for VALIDATE decisions


def _lineages(client) -> tuple:
    return tuple(getattr(client, "lineages", None) or (client.lineage,))


_slug = slugify


def _read_json(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _write_json(path: str, data: dict) -> None:
    tmp = f"{path}.tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


class SwarmRuntime:
    def __init__(self, store: UATStore, clients: list[ModelClient],
                 config: RuntimeConfig | None = None) -> None:
        if not clients:
            raise ValueError("at least one model client is required")
        self.store = store
        self.clients = {c.lineage: c for c in clients}
        self.config = config or RuntimeConfig()
        self.spent_usd = 0.0
        self.run_id = ""
        self.halt = lambda: ""               # why the process should end now, if it should
        self.budget = Budget(store.path + ".budget.jsonl", store.now)
        self.caps = budget_caps(self.config.cycle_budget_usd, self.config.max_model_calls,
                                self.config.tighter_caps)
        self._ensure_agents()

    # -- setup ----------------------------------------------------------------
    def _ensure_agents(self) -> None:
        slots = {spec[0] for spec in STAGES.values()}
        for slot in sorted(slots):
            for lineage in dict.fromkeys(lin for c in self.clients.values() for lin in _lineages(c)):
                agent_id = f"{slot.lower()}-{lineage}"
                if agent_id not in self.store.swarm.agents:
                    self.store.execute("register_agent", {"agent_id": agent_id, "slot": slot,
                                                          "lineage": lineage, "principal": "UAT"})

    # -- one agent call --------------------------------------------------------
    def _call(self, stage: str, key: str, task: str, now: datetime,
              avoid_lineage: str | None = None) -> tuple[str, dict, float]:
        """Ask one model one question: the only place in the swarm where that happens."""
        slot, _, _, schema, web, _ = STAGES[stage]
        stops, mission = self.store.stops, self.store.record.missions.get(key)
        venture = mission.venture_id if mission else ""
        team = [a.agent_id for a in self.store.swarm.agents.values() if a.slot == slot]
        halted = {a: math.inf for a in team if stops.why(agents=(a,))}
        if halted and len(halted) == len(team):
            stops.check(agents=(team[0],))
        agent_id = self.store.swarm.route(f"{key}:{stage}", stage, slot, now, halted)["agent_id"]
        lineage = self.store.swarm.agents[agent_id].lineage
        clients = {n: c for n, c in self.clients.items() if not stops.why(tool=n)} or self.clients
        client = clients.get(lineage) or next(
            (c for c in clients.values() if lineage in _lineages(c)), None)
        if client is None:                               # best record belongs to a model not running now
            client = next(iter(clients.values()))
        if avoid_lineage and avoid_lineage in _lineages(client):
            client = next((c for c in clients.values()   # cross-lineage review when possible
                           if avoid_lineage not in _lineages(c)), client)
        why = self.halt()
        if why:
            raise StopRequested(why)
        system, agent_id, day = system_prompt(stage), f"{slot.lower()}-{client.lineage}", now.date().isoformat()
        worst = {"calls": 1, **worst_case(client, system, task, schema, web)}
        stops.check(venture=venture, agents=(agent_id, slot), tool=client.lineage, spends=worst["usd"] > 0)
        call = f"{self.run_id}/{key}:{stage}/{uuid.uuid4().hex[:12]}"
        self.budget.reserve(call, {
            "run": self.run_id, **({"venture": f"{day}/{venture}"} if venture else {}),
            "agent": f"{day}/{agent_id}", "vendor": f"{day}/{client.lineage}", "portfolio": day}, worst, self.caps)
        started, cost, usage = time.monotonic(), None, {}
        try:
            completion = client.complete(system, task, schema, web)
            cost, usage = completion.cost_usd, completion.raw_usage
        except Exception as exc:
            cost = getattr(exc, "cost_usd", 0.0)
            raise
        finally:                                         # an answer that cannot be used was still paid for
            if cost is not None:
                self.spent_usd += cost
                self.budget.settle(call, {"usd": cost, "tokens": tokens_used(usage),
                                          "seconds": time.monotonic() - started})
        wrong = next(schema_validator(schema).iter_errors(completion.data), None)
        if wrong:                                        # no route is trusted to have enforced it
            where = "/".join(map(str, wrong.path)) or "answer"
            raise ModelError(f"{stage}: {where} does not match its schema ({wrong.validator})")
        # Credit whoever actually answered: a failover chain may have switched lineage.
        served = getattr(client, "last_served_lineage", None) or client.lineage
        return f"{slot.lower()}-{served}", completion.data, completion.cost_usd

    # -- the cycle ---------------------------------------------------------------
    def run_cycle(self, run_id: str, focus: str, now: datetime | None = None) -> dict:
        self.store.stops.check()
        self.run_id = self.store.correlation = run_id
        now = now or self.store.now()
        os.makedirs(self.config.out_dir, exist_ok=True)

        feedback = (consume_returns(self.config.out_dir, self.config.railscout_returns_dir, now)
                    if self.config.railscout_returns_dir else None)
        knowledge = Knowledge(self.config.out_dir)
        seeds = self._seeds(run_id, knowledge)
        scouted, scout_agent, scout_cost = self._scout(run_id, focus, now, knowledge)
        seeded = {_slug(o["name"]) for o in seeds}
        suppressed, opportunities = [], list(seeds)
        for opp in scouted:
            if _slug(opp["name"]) in seeded:
                continue                                 # the refined version replaces it
            prior = knowledge.known_dead_end(opp, run_id)
            if prior:
                suppressed.append((opp, prior))
            else:
                opportunities.append(opp)
        # Written last, with the result. A finished run answers from it. Otherwise decided missions
        # are read back from the answers already paid for, and whatever is left is done.
        complete = os.path.join(self.config.out_dir, f"{_slug(run_id)}-complete.json")
        todo = {f"{run_id}:{_slug(o['name'])}": o for o in reversed(opportunities[: self.config.max_opportunities])}
        if os.path.exists(complete) and all(m in self.store.record.missions for m in todo):
            return {**_read_json(complete), "spent_usd": 0.0, "railscout_feedback": feedback}
        results, blocked, stopped = [], [], None
        for mission_id, opp in reversed(todo.items()):   # one mission per name, the first one wins
            existing = self.store.record.missions.get(mission_id)
            if existing is not None and (existing.state == "BLOCKED" or existing.decision and not (
                    self._saved_verdict(mission_id) and os.path.exists(self._paid_path(mission_id)))):
                continue                                 # resume: already decided or blocked
            venture = self.store.lifecycle.ventures.get(_slug(opp["name"]))
            if venture and venture.posture != "active" and not (existing and existing.decision):
                blocked.append({"mission_id": mission_id, "reason": f"{venture.venture_id} is {venture.posture}; "
                                "nothing is spent on it until someone else releases it"})
                continue
            try:
                results.append(self._mission(mission_id, opp, focus, now))
            except (BudgetExceeded, StopRequested, SwarmPaused) as exc:
                # The mission keeps its place: the next start finishes it from the stages it has.
                if getattr(exc, "whole", False):
                    raise                                # a stop on everything: not even the books are closed
                stopped = str(exc)
                if isinstance(exc, SwarmPaused) or getattr(exc, "scope", "") in ("venture", "agent"):
                    continue                             # only this one; the others may go on
                break
            except (ModelError, Refusal) as exc:
                blocked.append({"mission_id": mission_id, "reason": str(exc)})
                self._block(mission_id, str(exc))

        rehearsals = self._rehearse(results, now)
        any_go = any(r["decision"] == GO for r in results)
        if scout_agent and not any(o.mission_id == f"{run_id}:scout" for o in self.store.swarm.outcomes):
            self._outcome(scout_agent, f"{run_id}:scout", "scout", any_go, scout_cost)
        kept = self._keep_ideas(run_id, opportunities, results, blocked, stopped, now, suppressed)
        knowledge.remember_rejections(kept["kept"])
        knowledge.mark_seeds_used([o["lineage"]["refinement_id"] for o in seeds], run_id)
        brief = self._write_brief(run_id, focus, results, blocked, stopped, kept)
        out = {"run_id": run_id, "missions": [r["mission_id"] for r in results],
                "ranked_go": [r["mission_id"] for r in
                              sorted((r for r in results if r["decision"] == GO),
                                     key=lambda r: r["leverage"], reverse=True)],
                "blocked": blocked, "stopped": stopped, "spent_usd": round(self.spent_usd, 4),
                "brief_path": brief, "railscout_outbox": kept["outbox"],
                "kept_ideas": len(kept["kept"]),
                "rehearsals": rehearsals,
                "seeded": [f"{run_id}:{_slug(o['name'])}" for o in seeds],
                "suppressed": [_slug(o["name"]) for o, _ in suppressed],
                "railscout_feedback": feedback, "execution_authority": False}
        if not stopped:
            _write_json(complete, out)
        return out

    def _seeds(self, run_id: str, knowledge: Knowledge) -> list[dict]:
        """RailScout's strengthened ideas for this run, fixed at first start so a resume reuses them."""
        cache = os.path.join(self.config.out_dir, f"{_slug(run_id)}-seeds.json")
        if os.path.exists(cache):
            with open(cache, encoding="utf-8") as fh:
                return json.load(fh)
        seeds = [s["opportunity"] for s in knowledge.pending_seeds()]
        _write_json(cache, seeds)
        return seeds

    def _rehearse(self, results: list, now: datetime) -> list:
        """Commercial rehearsal for every VALIDATE decision: simulated buyers,
        test-mode payments, reconciliation and SOPs retained as capabilities.
        Synthetic by construction; it never sends, charges or earns COMMIT.
        The rehearsal id is tied to the mission, so a resumed cycle cannot
        rehearse twice, and a refusal is reported without blocking the idea."""
        if not self.config.rehearse:
            return []
        registry = CapabilityRegistry(os.path.join(self.config.out_dir, "capabilities.jsonl"),
                                      self.config.out_dir)
        done = []
        for r in results:
            if r["decision"] != GO:
                continue
            rid = f"rehearsal:{r['mission_id']}"
            earlier = self.store.record.missions.get(rid)
            if earlier is not None:
                out = _read_json(os.path.join(self.config.out_dir, "rehearsals", slugify(rid), "rehearsal.json"))
                done.append({"mission_id": r["mission_id"], "rehearsal_id": rid,
                             **({"reconciled": out["reconciliation"]["matched"],
                                 "reused_capabilities": out["reused_capabilities"]} if out
                                else {"interrupted": earlier.state})})    # said, not silently skipped
                continue
            try:
                out = rehearse(self.store, r, config=RehearsalConfig(out_dir=self.config.out_dir),
                               registry=registry, mission_id=rid, now=now)
                done.append({"mission_id": r["mission_id"], "rehearsal_id": rid,
                             "reconciled": out["reconciliation"]["matched"],
                             "reused_capabilities": out["reused_capabilities"]})
            except RehearsalRefusal as exc:
                done.append({"mission_id": r["mission_id"], "rehearsal_id": rid, "refused": str(exc)})
        return done

    def _keep_ideas(self, run_id: str, opportunities: list, results: list, blocked: list,
                    stopped: str | None, now: datetime, suppressed: list = ()) -> dict:
        """Hand every non-GO idea to the RailScout outbox, in scout order.

        Covers ideas decided this run, ideas decided by an earlier run of the
        same cycle (read back from their saved governor verdict), and ideas
        the cycle never finished: blocked, cut off by the budget or call
        ceiling, or beyond max_opportunities. Nothing scouted is dropped.
        """
        decided = {r["mission_id"]: r for r in results}
        why_blocked = {b["mission_id"]: b["reason"] for b in blocked}
        decisions, opps, full = [], [], []
        for opp in opportunities:
            name = _slug(opp["name"])
            mission_id = f"{run_id}:{name}"
            verdict = decided.get(mission_id) or self._saved_verdict(mission_id)
            if verdict is None:
                earlier = self.store.record.missions.get(mission_id)
                was_blocked = earlier is not None and earlier.state == "BLOCKED"
                reason = (why_blocked.get(mission_id)
                          or ("blocked in an earlier run of this cycle" if was_blocked else None)
                          or (f"cycle stopped before review: {stopped}" if stopped else None)
                          or "scouted but not yet validated (cycle capacity)")
                kind = "BLOCKED" if mission_id in why_blocked or was_blocked else "UNREVIEWED"
                verdict = {"decision": kind, "decision_verb": kind, "reasons": [reason]}
            r = decided.get(mission_id) or {}
            decisions.append({"name": name, "decision": verdict["decision"],
                              "decision_verb": verdict["decision_verb"],
                              "reasons": list(verdict.get("reasons") or [])})
            opps.append({"name": name, "evidence": opp.get("evidence", [])
                         + [{"url": u} for u in r.get("evidence", [])]})
            full.append({"name": name, "scout": opp, "offer": r.get("offer"),
                         "finance": r.get("finance")})
        for opp, prior in suppressed:
            name = _slug(opp["name"])
            decisions.append({"name": name, "decision": "SUPPRESSED", "decision_verb": "SUPPRESSED",
                              "reasons": [f"known negative evidence ({prior['message_id']}) and no new "
                                          f"source: {'; '.join(prior['reasons'])}"]})
            opps.append({"name": name, "evidence": opp.get("evidence", [])})
            full.append({"name": name, "scout": opp})
        return handoff(_slug(run_id), {"decisions": decisions}, {"opportunities": opps},
                       full, self.config.out_dir, now, mission_prefix=run_id)

    def _saved_verdict(self, mission_id: str) -> dict | None:
        path = os.path.join(self.config.out_dir, _slug(mission_id), "governor.json")
        if not os.path.exists(path):
            return None
        verdict = _read_json(path)
        return verdict if verdict.get("name") == mission_id else None

    def _scout(self, run_id: str, focus: str, now: datetime, knowledge: Knowledge | None = None):
        cache = os.path.join(self.config.out_dir, f"{_slug(run_id)}-scout.json")
        if os.path.exists(cache):
            with open(cache, encoding="utf-8") as fh:
                data = json.load(fh)
            served = data.get("served") or {}
            return data["opportunities"], served.get("agent"), served.get("cost", 0.0)
        task = (f"FOCUS: {focus}\nCash cap: ${self.config.cash_cap_usd:.0f}. "
                f"Time box to first paid delivery: {self.config.timebox_days} days.")
        if knowledge and knowledge.negative:
            dead = "; ".join(f"{k} ({'; '.join(v['reasons'])[:120]})"
                             for k, v in sorted(knowledge.negative.items())[:20])
            task += f"\nKnown dead ends (propose again only with new evidence): {dead}"
        if knowledge and knowledge.mechanisms:
            mech = "; ".join(m.get("name", "") for m in list(knowledge.mechanisms.values())[:20])
            task += f"\nMechanisms retained from earlier cycles: {mech}"

        agent, data, cost = self._call("scout", run_id, task, now)
        _write_json(cache, {**data, "served": {"agent": agent, "cost": cost}})   # all of it or none: a restart reads this
        return data["opportunities"], agent, cost

    def _mission(self, mission_id: str, opp: dict, focus: str, now: datetime) -> dict:
        ex, opening = self.store.execute, ("PROPOSED", "SCOPED", "AUTHORIZED", "READY", "RUNNING")
        m = self.store.record.missions.get(mission_id)   # cut off mid-flight: finish it, don't reopen
        if m is None:
            ex("open_mission", {
                "mission_id": mission_id, "venture_id": _slug(opp["name"]), "owner": "Logos",
                "reviewer": "Veritas", "bounded_outcome": f"decision-ready dossier: {opp['name']}",
                "active_bottleneck": "first paid commitment",
                "acceptance_criteria": "governor gates pass with >=2 independent sources",
                "deadline": (now + timedelta(days=self.config.timebox_days)).isoformat(),
                "origin_group": "Opportunity Foundry"})
            m = self.store.record.missions[mission_id]
        if m.state in opening:
            for state in opening[opening.index(m.state) + 1:]:
                ex("transition", {"mission_id": mission_id, "state": state, "by": "Logos"})
        if not m.claimed_by:
            ex("claim", {"mission_id": mission_id, "bot": "Logos", "artifact_version": 0})
        return self._finish(mission_id, opp, focus, now)

    def _finish(self, mission_id: str, opp: dict, focus: str, now: datetime) -> dict:
        ex = self.store.execute
        brief = json.dumps(opp)
        outputs, agents, costs = {}, {}, {}
        m = self.store.record.missions[mission_id]
        judged = self._saved_verdict(mission_id) if m.state != "RUNNING" else None
        if not m.decision:
            self._open_venture(opp, mission_id)
        paid_path = self._paid_path(mission_id)
        paid = _read_json(paid_path)

        def run(stage: str, task: str, avoid: str | None = None):
            # An interrupted mission re-asks the same question; reuse the answer already paid for.
            asked = hashlib.sha256(f"{system_prompt(stage)}\0{task}".encode()).hexdigest()
            done = paid.get(stage)
            if done and (judged or done["asked"] == asked):
                agent, data, cost = done["agent"], done["data"], done["cost"]
            else:
                agent, data, cost = self._call(stage, mission_id, task, now, avoid)
                self._save(mission_id, stage, data)
                paid[stage] = {"asked": asked, "agent": agent, "data": data, "cost": cost}
                _write_json(paid_path, paid)
            outputs[stage], agents[stage], costs[stage] = data, agent, cost
            return data

        analyst = run("diligence", f"Opportunity: {brief}")
        producer_lineage = self.store.swarm.agents[agents["diligence"]].lineage
        red = []
        for stage, lens in RED_STAGES.items():
            r = run(stage, f"Opportunity: {brief}\nDiligence: {json.dumps(analyst)}", producer_lineage)
            red.append(dict(r, lens=lens))
        refuted = [r for r in red if r["refuted"]]
        dead = (analyst["verdict"] == "not_viable" or len(refuted) >= 2
                or any(r["severity"] == "critical" for r in refuted))
        if not dead:
            ctx = f"Opportunity: {brief}\nDiligence: {json.dumps(analyst)}\nRed team: {json.dumps(red)}"
            offer = run("offer", f"{ctx}\nTime box: {self.config.timebox_days} days.")
            run("finance", f"{ctx}\nOffer: {json.dumps(offer)}\nCash cap: ${self.config.cash_cap_usd:.0f}.")
            # Audit C2: the legal red team must not also produce the legal clearance.
            known = self.store.swarm.agents.get(agents["red_legal"])
            red_legal_lineage = known.lineage if known else agents["red_legal"].split("-", 1)[1]
            run("legal", f"{ctx}\nOffer: {json.dumps(offer)}", red_legal_lineage)

        if analyst["verdict"] == "not_viable":
            red.append({"lens": "diligence", "refuted": True, "severity": "critical",
                        "argument": analyst["notes"], "evidence": []})
        limits = Policy(loss_cap_usd=self.config.cash_cap_usd, timebox_days=self.config.timebox_days,
                        min_gross_margin=self.config.min_gross_margin)
        case = {"name": mission_id, "thesis": f"{opp['name']}. {opp.get('one_liner', '')}", "network_edge": False,
                "packet_id": self._packet_id(mission_id, opp),
                "evidence": opp.get("evidence", []) + analyst.get("demand_evidence", []),
                "red_team": red, "offer": outputs.get("offer", {}), "finance": outputs.get("finance", {}),
                "legal": outputs.get("legal", {}), "actions": []}
        verdict = judged or govern({"opportunities": [case]}, now, limits)["decisions"][0]
        if verdict["decision"] == GO:                    # nobody drafts outreach for an offer that did not pass
            drafts = run("gtm", f"Offer: {json.dumps(outputs['offer'])}\nBuyer: {opp.get('buyer', '')}")
            if not judged:                               # a verdict given is not reopened
                case["actions"] = drafts["actions"]
                verdict = govern({"opportunities": [case]}, now, limits)["decisions"][0]
        if not judged:
            self._save(mission_id, "governor", verdict)
            ex("transition", {"mission_id": mission_id, "state": "REVIEW", "by": "Logos"})
        urls = [e["url"] for e in case["evidence"]]
        if m.state == "REVIEW":
            ex("review", {"mission_id": mission_id, "reviewer": "Veritas",
                          "claims": [{"claim": f"demand for {opp['name']}", "evidence": urls}],
                          "criteria_met": verdict["decision"] == GO,
                          "repair": "; ".join(verdict["reasons"])})
        if not m.decision:
            ex("decide", {"mission_id": mission_id, "verb": verdict["decision_verb"], "by": "Hegemony",
                          "rationale": "; ".join(verdict["reasons"])})
        self._advance_venture(mission_id, opp, verdict, now)

        for stage, agent in agents.items():
            if stage in RED_STAGES:
                lens_call = outputs[stage]["refuted"]
                accepted = lens_call == (verdict["decision"] == "KILL")
            else:
                accepted = verdict["decision"] == GO
            if not any(o.mission_id == mission_id and o.stage == stage for o in self.store.swarm.outcomes):
                self._outcome(agent, mission_id, stage, accepted, costs[stage])
        return {"mission_id": mission_id, "name": opp["name"], **verdict,
                "offer": outputs.get("offer"), "finance": outputs.get("finance"),
                "gtm": outputs.get("gtm"), "evidence": urls}

    # -- the venture the mission serves -------------------------------------------
    @staticmethod
    def _packet_id(mission_id: str, opp: dict) -> str:
        """The id of the OpportunityPacket the outbox will carry for this idea."""
        name = _slug(opp["name"])
        return packet_id(_slug(mission_id[: -len(name) - 1]), name)

    def _open_venture(self, opp: dict, mission_id: str) -> None:
        venture = self.store.lifecycle.ventures.get(_slug(opp["name"]))
        if venture is None or venture.state == "retired":
            self.store.execute("open_venture", {"venture_id": _slug(opp["name"]), "by": "Prometheus",
                                                "source": mission_id})

    def _advance_venture(self, mission_id: str, opp: dict, verdict: dict, now: datetime) -> None:
        """A model's cited sources are E1: they can form an opportunity and nothing more.
        A venture held for counsel stays held however often it is rerun; a person releases it."""
        venture = self.store.lifecycle.ventures[_slug(opp["name"])]
        vid, why = venture.venture_id, "; ".join(verdict["reasons"])
        if verdict["decision"] == GO and venture.state == "signal" and venture.posture == "active":
            self.store.execute("lifecycle_transition", {
                "venture_id": vid, "to_state": "opportunity", "requester": "Logos",
                "verifier": "Veritas", "evidence_refs": [{
                    "packet_id": self._packet_id(mission_id, opp), "evidence_grade": "E1",
                    "venture_id": vid, "scope": "opportunity",
                    "review_at": (now + timedelta(days=90)).isoformat()}]})
        elif verdict["decision"] == "KILL" and venture.state != "retired" and not self._reopened(venture, mission_id):
            self.store.execute("retire_venture", {"venture_id": vid, "by": "Hegemony", "reason": why})
        elif verdict["decision"] == "HOLD_FOR_COUNSEL" and venture.posture == "active" and not any(
                h["event"] == "posture" and h["by"] == "Hegemony" and h["reason"] == f"{mission_id}: {why}"
                for h in venture.history):               # one hold per mission: a release by a person stands
            self.store.execute("set_posture", {"venture_id": vid, "posture": "held",
                                               "by": "Hegemony", "reason": f"{mission_id}: {why}"})

    def _reopened(self, venture, mission_id: str) -> bool:
        """The idea came back through a later mission, so this older verdict no longer retires it."""
        order = list(self.store.record.missions)
        source = next((h["source"] for h in reversed(venture.history)
                       if h["event"] in ("opened", "reopened")), None)
        return source in order and order.index(source) > order.index(mission_id)

    def _paid_path(self, mission_id: str) -> str:
        return os.path.join(self.config.out_dir, _slug(mission_id), "paid-stages.json")

    # -- bookkeeping -------------------------------------------------------------
    def _save(self, mission_id: str, stage: str, data: dict) -> None:
        path = os.path.join(self.config.out_dir, _slug(mission_id), f"{stage}.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _write_json(path, data)
        self.store.execute("save_artifact", {"mission_id": mission_id, "bot": "Logos",
                                             "artifact_ref": path})

    def _outcome(self, agent_id: str, mission_id: str, stage: str, accepted: bool, cost: float) -> None:
        self.store.execute("record_outcome", {
            "agent_id": agent_id, "mission_id": mission_id, "stage": stage,
            "accepted": accepted, "grade": "deterministic", "reviewer_id": "check:governor",
            "cost_usd": round(cost, 6)})

    def _block(self, mission_id: str, reason: str) -> None:
        m = self.store.record.missions.get(mission_id)
        if m and "BLOCKED" in TRANSITIONS[m.state]:
            self.store.execute("transition", {"mission_id": mission_id, "state": "BLOCKED",
                                              "by": "Logos"})

    def _write_brief(self, run_id: str, focus: str, results: list, blocked: list,
                     stopped: str | None, kept: dict | None = None) -> str:
        go = sorted((r for r in results if r["decision"] == GO), key=lambda r: r["leverage"], reverse=True)
        used = self.budget.spent("run", run_id)
        lines = [f"# UAT cycle {run_id}", "", f"Focus: {focus}",
                 f"Spend this cycle: ${used.get('usd', 0):.2f} of ${self.config.cycle_budget_usd:.2f}, "
                 f"{used.get('calls', 0):.0f} of {self.config.max_model_calls} model calls (all attempts)",
                 "Authority: research and drafts only. Nothing was sent, spent, signed or published.", ""]
        lines += ["## VALIDATE (bounded buyer test, awaiting Alfonso)", ""]
        for r in go:
            o = r.get("offer") or {}
            lines += [f"### {r['name']}", f"- Offer: {o.get('title', '')} at ${o.get('price_usd', 0):,.0f}",
                      f"- Deliverable: {o.get('deliverable', '')}",
                      f"- Worst-case loss: ${r['max_loss_usd'] or 0:,.0f}; projected net 30d: ${r['projected_net_30d_usd']:,.0f}",
                      f"- Kill rules: {'; '.join((r.get('finance') or {}).get('kill_rules', []))}",
                      f"- Evidence: {', '.join(r['evidence'][:5])}", ""]
        if not go:
            lines += ["None this cycle.", ""]
        lines += ["## Human decision queue", ""]
        queue = [q for r in results for q in r["human_queue"]]
        lines += [f"- [{q['type']}] {q['opportunity']}: {q['description']}" for q in queue] or ["- (empty)"]
        asked = [f"- {r['name']}: {q}" for r in results for q in r["counsel_questions"]]
        if asked:
            lines += ["", "## Questions for counsel (none of these held an idea)", "", *asked]
        lines += ["", "## RECONFIGURE / PARK / KILL", ""]
        lines += [f"- {r['decision_verb']} {r['name']}: {'; '.join(r['reasons'])}"
                  for r in results if r["decision"] != GO] or ["- (none)"]
        if blocked or stopped:
            lines += ["", "## Blocked", ""] + [f"- {b['mission_id']}: {b['reason']}" for b in blocked]
            if stopped:
                lines.append(f"- cycle stopped: {stopped}")
        if kept is not None:
            lines += ["", "## Kept for RailScout (Idea Refinery)", "",
                      f"Outbox: {kept['outbox']} (delivery to RailScout needs founder approval)", ""]
            lines += [f"- {k['verdict']} {k['idea']}" for k in kept["kept"]] or ["- (none)"]
        path = os.path.join(self.config.out_dir, f"{_slug(run_id)}-brief.md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        return path
