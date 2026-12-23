"""Supervisor: the UAT swarm as a persistent, restartable service.

    python -m src.swarm.supervisor --focus "..." --once           # one cycle (timer/launchd)
    python -m src.swarm.supervisor --focus "..." --interval 604800 # long-running loop

What it adds around SwarmRuntime, without changing the runtime:

  single instance   an fcntl lock on <state-dir>/supervisor.lock; a second
                    instance exits with code 3 and touches nothing
  kill switch       UAT_SWARM_PAUSED=1: no cycle starts (exit 0, recorded)
  resource guard    refuses to start when free disk under the state dir is
                    below --min-free-mb (exit 4); records peak RSS per cycle
  heartbeat         <state-dir>/supervisor-heartbeat.json, refreshed at every
                    model call, so a watchdog can tell "slow" from "hung"
  durable state     <state-dir>/supervisor-state.json, written atomically
                    (temp file, fsync, rename, fsync dir)
  resume            a cycle that did not finish (crash, kill -9, power loss,
                    budget or call ceiling, model outage, SIGTERM) keeps its
                    run id; the next start resumes that run id. The runtime's
                    own idempotency then applies: the scout result is cached
                    and every mission already in the ledger is skipped, so
                    finished work is never paid for twice
  crash recovery    a mission a dead process left RUNNING with no decision is
                    finished by the runtime on resume (reported as resuming);
                    one stuck before RUNNING, which the runtime cannot finish,
                    is moved to BLOCKED so the ledger never claims work that
                    is still running; RailScout keeps it as UNREVIEWED
  graceful stop     SIGTERM/SIGINT set a stop flag. It is checked before every
                    model call: the next call raises BudgetExceeded("stop
                    requested"), which the runtime already handles by blocking
                    the in-flight mission, writing the brief and RailScout
                    outbox, and returning. So shutdown waits at most one model
                    call (bounded by the client timeout), the ledger stays
                    consistent, and the run id is kept for resume. In loop
                    mode the flag also ends the wait between cycles.

Exit codes: 0 ok / paused / stopped by signal with state saved, 1 crashed
(state saved as "crashed"; restart resumes), 2 cycle incomplete (budget,
model outage; resumes next start), 3 another instance holds the lock,
4 resource guard refused.

Authority: none. The supervisor schedules research and drafts; everything
consequential stays in the human decision queue (execution_authority False).
"""

from __future__ import annotations

import argparse
import fcntl
import importlib
import json
import os
import resource
import shutil
import signal
import sys
import tempfile
import threading
from datetime import datetime, timezone

from src.services.uat_missions import TRANSITIONS
from src.services.uat_store import UATStore

from .model import ModelError
from .runtime import BudgetExceeded, RuntimeConfig, SwarmPaused, SwarmRuntime

STATE = "supervisor-state.json"
HEARTBEAT = "supervisor-heartbeat.json"
LOCK = "supervisor.lock"
EXIT_OK, EXIT_CRASH, EXIT_INCOMPLETE, EXIT_LOCKED, EXIT_RESOURCES = 0, 1, 2, 3, 4
PRE_DECISION = ("PROPOSED", "SCOPED", "AUTHORIZED", "READY", "RUNNING")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def atomic_write_json(path: str, data: dict) -> None:
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True, default=str)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        dfd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return {}


def peak_rss_kb() -> int:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss       # KiB on Linux, bytes on macOS


class InstanceLock:
    def __init__(self, path: str) -> None:
        self.path, self.fh = path, None

    def acquire(self) -> bool:
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        self.fh = open(self.path, "a+", encoding="utf-8")
        try:
            fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.fh.close()
            self.fh = None
            return False
        self.fh.seek(0)
        self.fh.truncate()
        self.fh.write(str(os.getpid()))
        self.fh.flush()
        return True

    def release(self) -> None:
        if self.fh:
            fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()
            self.fh = None


class _Guarded:
    """Wraps the runtime's client: honours the stop flag and beats the heart before each call."""

    def __init__(self, client, supervisor: "Supervisor") -> None:
        self.client, self.sup = client, supervisor
        self.lineage = client.lineage
        self.lineages = getattr(client, "lineages", (client.lineage,))

    @property
    def last_served_lineage(self):
        return getattr(self.client, "last_served_lineage", None)

    def complete(self, system, task, schema, web):
        if self.sup.stop_requested.is_set():
            raise BudgetExceeded("stop requested (SIGTERM/SIGINT); state saved for resume")
        self.sup.calls += 1
        self.sup.beat("model_call")
        return self.client.complete(system, task, schema, web)


class Supervisor:
    def __init__(self, *, ledger_path: str, state_dir: str, focus: str, clients_factory,
                 config: RuntimeConfig, min_free_mb: float = 1024.0, max_resume_attempts: int = 3,
                 clock=_now) -> None:
        self.ledger_path, self.state_dir, self.focus = ledger_path, state_dir, focus
        self.clients_factory, self.config = clients_factory, config
        self.min_free_mb, self.max_resume_attempts = min_free_mb, max_resume_attempts
        self.clock = clock
        self.stop_requested = threading.Event()
        self.calls = 0
        self.run_id: str | None = None
        self.state_path = os.path.join(state_dir, STATE)
        self.heartbeat_path = os.path.join(state_dir, HEARTBEAT)

    # -- files ------------------------------------------------------------------------
    def state(self) -> dict:
        return read_json(self.state_path)

    def save(self, **changes) -> dict:
        st = self.state()
        st.update(changes, updated_at=self.clock().isoformat(), pid=os.getpid())
        atomic_write_json(self.state_path, st)
        return st

    def beat(self, phase: str) -> None:
        atomic_write_json(self.heartbeat_path, {
            "pid": os.getpid(), "at": self.clock().isoformat(), "phase": phase,
            "run_id": self.run_id, "model_calls": self.calls, "peak_rss_kb": peak_rss_kb()})

    # -- guards -----------------------------------------------------------------------
    def resources_ok(self) -> tuple[bool, dict]:
        os.makedirs(self.state_dir, exist_ok=True)
        free_mb = shutil.disk_usage(self.state_dir).free / (1024 * 1024)
        info = {"free_disk_mb": round(free_mb, 1), "min_free_mb": self.min_free_mb,
                "peak_rss_kb": peak_rss_kb(), "cpus": os.cpu_count()}
        return free_mb >= self.min_free_mb, info

    @staticmethod
    def paused() -> bool:
        return os.getenv("UAT_SWARM_PAUSED", "").strip() not in ("", "0", "false")

    # -- recovery ---------------------------------------------------------------------
    def recover(self, store: UATStore, run_id: str) -> tuple[list[str], list[str]]:
        """Missions a dead process left mid-flight: (blocked, resuming).

        RUNNING missions are left for the runtime, which finishes them on
        resume; earlier states cannot be finished, so they are blocked."""
        moved, resuming = [], []
        for m in list(store.record.missions.values()):
            if not m.mission_id.startswith(f"{run_id}:") or m.decision is not None:
                continue
            if m.state not in PRE_DECISION:
                continue
            if m.state == "RUNNING":
                resuming.append(m.mission_id)
                continue
            if m.state == "PROPOSED":
                store.execute("transition", {"mission_id": m.mission_id, "state": "SCOPED",
                                             "by": "Logos"})
            if "BLOCKED" in TRANSITIONS[store.record.missions[m.mission_id].state]:
                store.execute("transition", {"mission_id": m.mission_id, "state": "BLOCKED",
                                             "by": "Logos"})
                moved.append(m.mission_id)
        return moved, resuming

    def choose_run_id(self) -> tuple[str, bool]:
        st = self.state()
        if st.get("status") in ("running", "crashed", "incomplete") and st.get("run_id"):
            if int(st.get("attempts", 0)) < self.max_resume_attempts:
                return st["run_id"], True
            self.save(status="abandoned", abandoned_run_id=st["run_id"])
        return self.clock().strftime("cycle-%Y%m%d-%H%M%S"), False

    # -- one cycle --------------------------------------------------------------------
    def tick(self) -> int:
        if self.paused():
            self.save(last_event="paused: UAT_SWARM_PAUSED is set; no cycle started")
            return EXIT_OK
        ok, res = self.resources_ok()
        if not ok:
            self.save(last_event=f"refused: free disk {res['free_disk_mb']} MB < {self.min_free_mb} MB",
                      resources=res)
            return EXIT_RESOURCES
        run_id, resuming = self.choose_run_id()
        self.run_id = run_id
        prior = self.state()
        attempts = int(prior.get("attempts", 0)) + 1 if resuming else 1
        store = UATStore(self.ledger_path)
        recovered, finishing = self.recover(store, run_id) if resuming else ([], [])
        self.save(run_id=run_id, status="running", attempts=attempts, focus=self.focus,
                  started_at=self.clock().isoformat(), resumed=resuming,
                  recovered_interrupted_missions=recovered,
                  resuming_interrupted_missions=finishing, resources=res)
        self.beat("cycle_start")
        clients = [_Guarded(c, self) for c in self.clients_factory()]
        runtime = SwarmRuntime(store, clients, self.config)
        try:
            result = runtime.run_cycle(run_id, self.focus)
        except SwarmPaused as exc:
            self.save(status="incomplete", last_event=f"paused mid-start: {exc}")
            return EXIT_OK
        except (BudgetExceeded, ModelError) as exc:      # e.g. scout could not run
            self.save(status="incomplete", last_event=f"cycle stopped before missions: {exc}",
                      peak_rss_kb=peak_rss_kb())
            self.beat("cycle_incomplete")
            return EXIT_OK if self.stop_requested.is_set() else EXIT_INCOMPLETE
        except BaseException as exc:
            self.save(status="crashed", last_event=f"crashed: {type(exc).__name__}: {exc}",
                      peak_rss_kb=peak_rss_kb())
            self.beat("crashed")
            raise
        summary = {k: result.get(k) for k in ("missions", "ranked_go", "blocked", "stopped",
                                              "spent_usd", "brief_path", "kept_ideas")}
        complete = not result.get("stopped")
        history = (prior.get("history") or [])[-19:] + [{
            "run_id": run_id, "at": self.clock().isoformat(), "complete": complete,
            "stopped": result.get("stopped"), "missions": len(result.get("missions") or []),
            "model_calls": self.calls, "peak_rss_kb": peak_rss_kb()}]
        self.save(status="complete" if complete else "incomplete", last_result=summary,
                  last_event="cycle complete" if complete else f"stopped: {result['stopped']}",
                  peak_rss_kb=peak_rss_kb(), history=history,
                  execution_authority=False)
        self.beat("cycle_end")
        if complete:
            return EXIT_OK
        return EXIT_OK if self.stop_requested.is_set() else EXIT_INCOMPLETE

    def loop(self, interval_seconds: float) -> int:
        code = EXIT_OK
        while not self.stop_requested.is_set():
            code = self.tick()
            if code in (EXIT_RESOURCES,) or self.stop_requested.is_set():
                break
            self.beat("sleeping")
            self.stop_requested.wait(interval_seconds)
        return code


def _factory_from(spec: str | None, provider: str | None, model: str | None):
    if spec:                                          # "package.module:callable" -> list of clients
        mod, _, fn = spec.partition(":")
        return getattr(importlib.import_module(mod), fn)

    def default():
        chain = os.getenv("UAT_MODEL_CHAIN", "").strip()
        if chain:
            from .failover import chain_from_spec
            return [chain_from_spec(chain)]
        from .model import client_from_env
        return [client_from_env(provider, model)]
    return default


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m src.swarm.supervisor")
    p.add_argument("--focus", default=os.getenv("UAT_FOCUS", ""))
    p.add_argument("--db", default=os.getenv("UAT_LEDGER_PATH", "runs/uat/ledger.jsonl"))
    p.add_argument("--state-dir", default=os.getenv("UAT_OUT_DIR", "runs/uat"))
    p.add_argument("--once", action="store_true")
    p.add_argument("--interval", type=float, default=float(os.getenv("UAT_INTERVAL_SECONDS",
                                                                     "604800")))
    p.add_argument("--budget", type=float, default=float(os.getenv("UAT_CYCLE_BUDGET_USD", "25")))
    p.add_argument("--max-calls", type=int, default=int(os.getenv("UAT_MAX_MODEL_CALLS", "60")))
    p.add_argument("--max-opps", type=int, default=4)
    p.add_argument("--min-free-mb", type=float, default=float(os.getenv("UAT_MIN_FREE_MB", "1024")))
    p.add_argument("--provider", default=os.getenv("UAT_MODEL_PROVIDER", "local"),
                   choices=["local", "anthropic"])
    p.add_argument("--model", default=os.getenv("UAT_MODEL"))
    p.add_argument("--client-factory", default=os.getenv("UAT_CLIENT_FACTORY"),
                   help="module:callable returning a list of ModelClients (tests, custom chains)")
    ns = p.parse_args(argv)
    if not ns.focus:
        p.error("--focus (or UAT_FOCUS) is required")

    lock = InstanceLock(os.path.join(ns.state_dir, LOCK))
    if not lock.acquire():
        print(json.dumps({"ok": False, "refused": "another supervisor instance holds the lock"}))
        return EXIT_LOCKED
    sup = Supervisor(ledger_path=ns.db, state_dir=ns.state_dir, focus=ns.focus,
                     clients_factory=_factory_from(ns.client_factory, ns.provider, ns.model),
                     config=RuntimeConfig(max_opportunities=ns.max_opps,
                                          cycle_budget_usd=ns.budget, max_model_calls=ns.max_calls,
                                          out_dir=ns.state_dir),
                     min_free_mb=ns.min_free_mb)

    def on_signal(signum, _frame):
        sup.stop_requested.set()
    previous = {s: signal.signal(s, on_signal) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        code = sup.tick() if ns.once else sup.loop(ns.interval)
        if sup.stop_requested.is_set():
            sup.save(last_signal="stop requested; exited cleanly with state saved")
    except Exception as exc:                           # crash: state already saved as "crashed"
        print(json.dumps({"ok": False, "crashed": f"{type(exc).__name__}: {exc}"}))
        return EXIT_CRASH
    finally:
        for s, h in previous.items():
            signal.signal(s, h)
        lock.release()
    st = sup.state()
    print(json.dumps({"ok": code == EXIT_OK, "code": code, "run_id": st.get("run_id"),
                      "status": st.get("status"), "event": st.get("last_event"),
                      "execution_authority": False}))
    return code


if __name__ == "__main__":
    sys.exit(main())
