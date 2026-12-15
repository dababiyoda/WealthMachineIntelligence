"""UAT swarm runtime: the Income Streams Loop, run by real agents, on the record.

One cycle:

    scout (Prometheus) -> per opportunity, as a mission in the ledger:
      diligence (Logos) -> red team (Veritas / Aegis / Strategos, routed to a
      different model lineage than the producer where one exists) -> offer
      (Daedalus) -> finance (Aurelius) + legal (Aegis) -> drafts (Concord)
      -> deterministic governor -> independent review -> decision verb
    -> every stage recorded as a graded outcome; a founder brief written;
    every idea that is not a GO (including ones the cycle could not reach)
    kept as a RailScout packet for the Idea Refinery.

Runtime guards (pre-AG0; not a production claim):
  * kill switch   UAT_SWARM_PAUSED=1 refuses to start a cycle
  * budget        a per-cycle USD ceiling; the next call is refused once spent
  * isolation     a stage failure (refusal, truncation, bad JSON) blocks that
                  mission only; the cycle continues
  * idempotency   missions already in the ledger are skipped; the scout
                  result is cached per run, so a rerun resumes instead of
                  repaying
  * authority     no stage can send, spend, sign or publish; every
                  consequential step lands in the human decision queue
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from src.services.uat_governor import govern
from src.services.uat_missions import TRANSITIONS
from src.services.uat_store import UATStore

from .capabilities import CapabilityRegistry
from .feedback import Knowledge, consume_returns
from .model import ModelClient, ModelError
from .railscout import handoff
from .rehearsal import RehearsalConfig, RehearsalRefusal, rehearse
from .roles import RED_STAGES, STAGES, system_prompt

GO = "GO"


class SwarmPaused(RuntimeError):
    """The kill switch is set."""


class BudgetExceeded(RuntimeError):
    """The cycle's spending ceiling is reached."""


@dataclass
class RuntimeConfig:
    cash_cap_usd: float = 0.0            # Alfonso's standing grant: $0 new spending
    timebox_days: int = 30
    min_gross_margin: float = 0.6
    max_opportunities: int = 4
    cycle_budget_usd: float = 25.0       # model + search spend per cycle
    max_model_calls: int = 60            # local inference is free of fees, not of resources
    out_dir: str = "runs/uat"
    railscout_returns_dir: str | None = None   # RailScout refinements to learn from
    rehearse: bool = True          # synthetic commercial rehearsal for VALIDATE decisions


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:60] or "unnamed"


class SwarmRuntime:
    def __init__(self, store: UATStore, clients: list[ModelClient],
                 config: RuntimeConfig | None = None) -> None:
        if not clients:
            raise ValueError("at least one model client is required")
        self.store = store
        self.clients = {c.lineage: c for c in clients}
        self.config = config or RuntimeConfig()
        self.spent_usd = 0.0
        self.model_calls = 0
        self._ensure_agents()

    # -- setup ----------------------------------------------------------------
    def _ensure_agents(self) -> None:
        slots = {spec[0] for spec in STAGES.values()}
        for slot in sorted(slots):
            for lineage in self.clients:
                agent_id = f"{slot.lower()}-{lineage}"
                if agent_id not in self.store.swarm.agents:
                    self.store.execute("register_agent", {"agent_id": agent_id, "slot": slot,
                                                          "lineage": lineage, "principal": "UAT"})

    # -- one agent call --------------------------------------------------------
    def _call(self, stage: str, key: str, task: str, now: datetime,
              avoid_lineage: str | None = None) -> tuple[str, dict, float]:
        if self.spent_usd >= self.config.cycle_budget_usd:
            raise BudgetExceeded(f"cycle budget ${self.config.cycle_budget_usd:.2f} reached")
        if self.model_calls >= self.config.max_model_calls:
            raise BudgetExceeded(f"cycle ceiling of {self.config.max_model_calls} model calls reached")
        self.model_calls += 1
        slot, _, _, schema, web = STAGES[stage]
        agent_id = self.store.swarm.route(f"{key}:{stage}", stage, slot, now)["agent_id"]
        lineage = self.store.swarm.agents[agent_id].lineage
        if avoid_lineage and lineage == avoid_lineage:
            others = [lin for lin in self.clients if lin != avoid_lineage]
            if others:                                   # cross-lineage review when possible
                lineage, agent_id = others[0], f"{slot.lower()}-{others[0]}"
        completion = self.clients[lineage].complete(system_prompt(stage), task, schema, web)
        self.spent_usd += completion.cost_usd
        return agent_id, completion.data, completion.cost_usd

    # -- the cycle ---------------------------------------------------------------
    def run_cycle(self, run_id: str, focus: str, now: datetime | None = None) -> dict:
        if os.getenv("UAT_SWARM_PAUSED", "").strip() not in ("", "0", "false"):
            raise SwarmPaused("UAT_SWARM_PAUSED is set; no cycle started")
        now = now or datetime.now(timezone.utc)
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
        results, blocked, stopped = [], [], None
        for opp in opportunities[: self.config.max_opportunities]:
            mission_id = f"{run_id}:{_slug(opp['name'])}"
            existing = self.store.record.missions.get(mission_id)
            if existing is not None and (existing.decision or existing.state != "RUNNING"):
                continue                                 # resume: already decided or blocked
            try:
                results.append(self._mission(mission_id, opp, focus, now))
            except BudgetExceeded as exc:
                stopped = str(exc)
                self._block(mission_id, stopped)
                break
            except ModelError as exc:
                blocked.append({"mission_id": mission_id, "reason": str(exc)})
                self._block(mission_id, str(exc))

        rehearsals = self._rehearse(results, now)
        any_go = any(r["decision"] == GO for r in results)
        if scout_agent:
            self._outcome(scout_agent, f"{run_id}:scout", "scout", any_go, scout_cost, now)
        kept = self._keep_ideas(run_id, opportunities, results, blocked, stopped, now, suppressed)
        knowledge.remember_rejections(kept["kept"])
        knowledge.mark_seeds_used([o["lineage"]["refinement_id"] for o in seeds], run_id)
        brief = self._write_brief(run_id, focus, results, blocked, stopped, kept)
        return {"run_id": run_id, "missions": [r["mission_id"] for r in results],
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

    def _seeds(self, run_id: str, knowledge: Knowledge) -> list[dict]:
        """RailScout's strengthened ideas for this run, fixed at first start so a resume reuses them."""
        cache = os.path.join(self.config.out_dir, f"{_slug(run_id)}-seeds.json")
        if os.path.exists(cache):
            with open(cache, encoding="utf-8") as fh:
                return json.load(fh)
        seeds = [s["opportunity"] for s in knowledge.pending_seeds()]
        with open(cache, "w", encoding="utf-8") as fh:
            json.dump(seeds, fh, indent=2)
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
            if rid in self.store.record.missions:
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
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    def _scout(self, run_id: str, focus: str, now: datetime, knowledge: Knowledge | None = None):
        cache = os.path.join(self.config.out_dir, f"{_slug(run_id)}-scout.json")
        if os.path.exists(cache):
            with open(cache, encoding="utf-8") as fh:
                return json.load(fh)["opportunities"], None, 0.0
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
        with open(cache, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        return data["opportunities"], agent, cost

    def _mission(self, mission_id: str, opp: dict, focus: str, now: datetime) -> dict:
        ex = self.store.execute
        if mission_id in self.store.record.missions:     # cut off mid-flight: finish it, don't reopen
            return self._finish(mission_id, opp, focus, now)
        ex("open_mission", {
            "mission_id": mission_id, "venture_id": _slug(opp["name"]), "owner": "Logos",
            "reviewer": "Veritas", "bounded_outcome": f"decision-ready dossier: {opp['name']}",
            "active_bottleneck": "first paid commitment",
            "acceptance_criteria": "governor gates pass with >=2 independent sources",
            "deadline": (now + timedelta(days=self.config.timebox_days)).isoformat(),
            "origin_group": "Opportunity Foundry"})
        for state in ("SCOPED", "AUTHORIZED", "READY", "RUNNING"):
            ex("transition", {"mission_id": mission_id, "state": state, "by": "Logos"})
        ex("claim", {"mission_id": mission_id, "bot": "Logos", "artifact_version": 0})
        return self._finish(mission_id, opp, focus, now)

    def _finish(self, mission_id: str, opp: dict, focus: str, now: datetime) -> dict:
        ex = self.store.execute
        brief = json.dumps(opp)
        outputs, agents, costs = {}, {}, {}

        def run(stage: str, task: str, avoid: str | None = None):
            agent, data, cost = self._call(stage, mission_id, task, now, avoid)
            outputs[stage], agents[stage], costs[stage] = data, agent, cost
            self._save(mission_id, stage, data)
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
            run("gtm", f"Offer: {json.dumps(offer)}\nBuyer: {opp.get('buyer', '')}")

        if analyst["verdict"] == "not_viable":
            red.append({"lens": "diligence", "refuted": True, "severity": "critical",
                        "argument": analyst["notes"], "evidence": []})
        dossier = {"policy": {"loss_cap_usd": self.config.cash_cap_usd,
                              "timebox_days": self.config.timebox_days,
                              "min_gross_margin": self.config.min_gross_margin},
                   "opportunities": [{
                       "name": mission_id, "network_edge": False,
                       "evidence": opp.get("evidence", []) + analyst.get("demand_evidence", []),
                       "red_team": red, "offer": outputs.get("offer", {}),
                       "finance": outputs.get("finance", {}),
                       "legal": outputs.get("legal", {"flags": []}),
                       "actions": outputs.get("gtm", {}).get("actions", [])}]}
        verdict = govern(dossier)["decisions"][0]
        self._save(mission_id, "governor", verdict)

        ex("transition", {"mission_id": mission_id, "state": "REVIEW", "by": "Logos"})
        urls = [e["url"] for e in dossier["opportunities"][0]["evidence"]]
        ex("review", {"mission_id": mission_id, "reviewer": "Veritas",
                      "claims": [{"claim": f"demand for {opp['name']}", "evidence": urls}],
                      "criteria_met": verdict["decision"] == GO,
                      "repair": "; ".join(verdict["reasons"])})
        ex("decide", {"mission_id": mission_id, "verb": verdict["decision_verb"], "by": "Hegemony",
                      "rationale": "; ".join(verdict["reasons"])})

        for stage, agent in agents.items():
            if stage in RED_STAGES:
                lens_call = outputs[stage]["refuted"]
                accepted = lens_call == (verdict["decision"] == "KILL")
            else:
                accepted = verdict["decision"] == GO
            self._outcome(agent, mission_id, stage, accepted, costs[stage], now)
        return {"mission_id": mission_id, "name": opp["name"], **verdict,
                "offer": outputs.get("offer"), "finance": outputs.get("finance"),
                "gtm": outputs.get("gtm"), "evidence": urls}

    # -- bookkeeping -------------------------------------------------------------
    def _save(self, mission_id: str, stage: str, data: dict) -> None:
        path = os.path.join(self.config.out_dir, _slug(mission_id), f"{stage}.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        self.store.execute("save_artifact", {"mission_id": mission_id, "bot": "Logos",
                                             "artifact_ref": path})

    def _outcome(self, agent_id: str, mission_id: str, stage: str, accepted: bool,
                 cost: float, now: datetime) -> None:
        self.store.execute("record_outcome", {
            "agent_id": agent_id, "mission_id": mission_id, "stage": stage,
            "accepted": accepted, "grade": "deterministic", "reviewer_id": "check:governor",
            "at": now.isoformat(), "cost_usd": round(cost, 6)})

    def _block(self, mission_id: str, reason: str) -> None:
        m = self.store.record.missions.get(mission_id)
        if m and "BLOCKED" in TRANSITIONS[m.state]:
            self.store.execute("transition", {"mission_id": mission_id, "state": "BLOCKED",
                                              "by": "Logos"})

    def _write_brief(self, run_id: str, focus: str, results: list, blocked: list,
                     stopped: str | None, kept: dict | None = None) -> str:
        go = sorted((r for r in results if r["decision"] == GO), key=lambda r: r["leverage"], reverse=True)
        lines = [f"# UAT cycle {run_id}", "", f"Focus: {focus}",
                 f"Spend this cycle: ${self.spent_usd:.2f} of ${self.config.cycle_budget_usd:.2f}",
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
