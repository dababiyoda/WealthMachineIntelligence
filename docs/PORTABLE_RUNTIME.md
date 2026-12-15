# Portable runtime: the UAT swarm as a persistent body that can move

**Effect wanted.** The swarm keeps its identity, its institutional memory, its pending missions and its constitutional limits when the model or the computer under it changes. A cheap machine can run it today. A better one can take over later without a migration project. Hardware never blocks the portable parts.

**What this is not.** It adds no authority. Every result still carries `execution_authority: False`, and every consequential step still lands in the human decision queue. Moving a bundle to a new computer moves records. It does not move permission.

| Piece | Code | What it guarantees |
|---|---|---|
| Model failover | `src/swarm/failover.py` | An outage moves work to the next model in an explicit chain. A paid provider is used only if placed in the chain by hand. |
| Identity + memory bundle | `src/swarm/portable.py` | One tar.gz holds the ledger, the out_dir state, a manifest of hashes, the constitution hash, pending missions and the authority invariants. Import verifies everything before writing. |
| Supervisor | `src/swarm/supervisor.py` | Runs one instance only. Resumes after a crash without repaying finished work. Stops gracefully on SIGTERM and keeps a heartbeat. Honours the kill switch and a disk guard. |
| Install + schedule | `deploy/` | `install.sh` sets up a venv, a non-secret config, and a systemd user timer or a launchd job. It enables nothing without `--enable`. |
| Benchmark | `src/swarm/benchmark.py` | Measures the full pipeline against a single-call baseline and a no-model baseline, on scenarios with known answers. |

## Failure modes and what happens

| Event | Behaviour | Test |
|---|---|---|
| Model server down | `FailoverClient` tries the next client. After N consecutive outages the breaker opens, and it half-opens after a cooldown (injectable clock). | `test_swarm_failover.py::test_unavailable_fails_over…`, `…circuit_breaker…` |
| Every model down mid-cycle | It raises `ModelError("all model clients unavailable…")`. The runtime BLOCKS each mission instead of crashing, and RailScout keeps every idea as UNREVIEWED. | `…all_unavailable_blocks_missions_not_the_process` |
| Model down during scout | Supervisor exit 2, state `incomplete`. The next start resumes the same run id. | `test_swarm_supervisor.py::test_model_outage_during_scout…` |
| Refusal or invalid output | Treated as a quality failure, not an outage. The mission is BLOCKED and there is no failover unless `failover_on_invalid=True`. | `…refusal_is_not_an_outage…` |
| Process crash mid-cycle | State stays `running` or `crashed`. On restart the same run id resumes: the scout result is cached and decided missions are skipped. The interrupted mission is moved to BLOCKED, so the ledger never claims work that is still running. | `…crash_mid_cycle_then_restart…`, `…hard_kill_then_restart_in_a_real_process` (real `os._exit`) |
| Budget or call ceiling reached | The runtime blocks the in-flight mission and the cycle returns `stopped`. The supervisor marks it `incomplete`, and the next start (new runtime, budget reset) finishes the remaining missions. | `…budget_exhausted_stops_cleanly_then_resumes…` |
| Computer restart | The systemd timer has `Persistent=true`, so a missed Monday run fires at boot. launchd runs a missed job on wake, but not after power-off. Either way the supervisor resumes the unfinished run id. A new process reading the same ledger reports identical status. | `…restart_reads_identical_status` |
| SIGTERM / SIGINT | A stop flag is checked before every model call. The next call raises `BudgetExceeded("stop requested")`, which the runtime already handles: it blocks the in-flight mission, writes the brief and outbox, and returns. Exit 0 with state saved. Shutdown waits at most one model call, so `TimeoutStopSec=330`. | `…sigterm_exits_cleanly_with_state_saved` |
| Second instance | `fcntl` lock on `supervisor.lock`. Exit 3, nothing touched. | `…second_instance_refused` |
| Low disk | Refuses to start below `--min-free-mb`. Exit 4. | `…resource_guard_refuses_low_disk` |
| Kill switch | `UAT_SWARM_PAUSED=1`: no cycle starts, exit 0, recorded in state. | `…kill_switch_respected` |
| Move to another computer | `export` → `import` on an empty destination gives identical `status` and pending missions. The moved institution resumes with zero repaid calls. | `test_swarm_portable.py::test_export_import…` |
| Tampered bundle | A hash mismatch is refused. A self-consistent forgery (ledger re-hashed into the manifest) still fails the replay check. Nothing is written in either case. | `…tampered…`, `…consistent_forgery…` |
| Hostile archive | Absolute paths, `..`, symlinks and devices are refused, and files that look like secrets are never exported. | `…path_traversal…`, `…symlink…`, `…secrets…` |

## Commands

```bash
# install (Linux: systemd --user; macOS: launchd). Nothing runs until --enable.
deploy/install.sh
deploy/install.sh --enable          # weekly, Monday 08:41 America/New_York

# one supervised cycle by hand, or a long-running loop
python -m src.swarm.supervisor --focus "..." --once
python -m src.swarm.supervisor --focus "..." --interval 604800

# explicit failover chain (a paid entry only if you write it)
export UAT_MODEL_CHAIN="local:qwen3.5:4b, local:qwen2.5:1.5b@http://127.0.0.1:8080/v1"

# move the institution
python -m src.swarm.portable export bundle.tar.gz --db $UAT_LEDGER_PATH --out $UAT_OUT_DIR
python -m src.swarm.portable verify bundle.tar.gz
python -m src.swarm.portable import bundle.tar.gz --db /new/ledger.jsonl --out /new/state
```

Supervisor exit codes:
- **0:** ok, paused, or stopped by a signal with state saved.
- **1:** crashed. State is saved and a restart resumes.
- **2:** incomplete (budget or outage). It resumes next start.
- **3:** locked by another instance.
- **4:** refused for low disk.

## Bundle contents

- **`manifest.json`:**
  - format `uniimente-portable-bundle/1`
  - identity: name, plus the constitution `docs/governance/uat-intents.json` and its sha256
  - sha256 and size of every file
  - ledger event count and replayed-status digest
  - pending missions: every mission not in a terminal state (`CLOSED`)
  - `authority.execution_authority = false`, and a count of historical effect grants. These are history; the importing host must be re-authorised by a person.
- **`ledger/ledger.jsonl`:** the append-only ledger.
- **`state/…`:** everything under out_dir: scout caches, mission artifacts, briefs, RailScout outbox/returns/acks, supervisor state, and any knowledge-store files placed there.
- **`extra/…`:** anything passed as `extra_paths`.

The lock file and temp files are skipped. Names that look like credentials make the export refuse.

On import, the archive is checked first, then everything is staged in a temp directory and the ledger is replayed through `UATStore`. Files are moved into place only when the digest, pending missions and event count match. The report says whether the bundle's constitution hash matches this checkout's. A mismatch is reported, not silently accepted.

## Lineage semantics (failover and red-team independence)

- **What the runtime reads.** `SwarmRuntime` reads `client.lineage` once, at construction. It uses it to key its client table and name agents. Red-team stages are routed to a different lineage than the producer, and only cross-lineage review earns independent-grade credit.
- **`FailoverClient.lineage`.** This is a property. It returns the lineage of the client that served the last call, or, before any call, the first client with a closed breaker. `lineages` lists the whole chain, and `last_served` / `last_served_lineage` name the client that answered.
- **Mixed-lineage chains.** These are refused unless `allow_mixed_lineage=True`. Without the runtime hook below, the ledger would credit one lineage's work to another and could overstate independence.
- **Overlap between clients.** `assert_independent(clients)` refuses two runtime clients whose chains share a lineage.

## Hooks the runtime would need (not applied; `runtime.py` is being edited elsewhere)

The supervisor works with `runtime.py` unchanged. Three small hooks would close the remaining gaps.

1. **Resume interrupted missions instead of leaving them BLOCKED.**
   - Today `run_cycle` skips any mission already in the ledger.
   - In `run_cycle`, replace `if mission_id in self.store.record.missions: continue` with "skip only when `missions[mission_id].decision` is set". Re-open a BLOCKED mission via `transition → RUNNING` instead of calling `open_mission`.
   - In `_mission.run()`, load `out_dir/<mission>/<stage>.json` when it exists instead of calling the model again. Stages already completed would then not be repaid.
   - Without this hook, an interrupted mission is kept honestly as BLOCKED/UNREVIEWED for RailScout, but it is not finished.
2. **Honest attribution under mixed failover.**
   - In `_call`, after `completion = …`, add:
     ```python
     served = getattr(self.clients[lineage], "last_served_lineage", None)
     if served and served != lineage:
         agent_id = f"{slot.lower()}-{served}"  # register on first use
     ```
   - Needed only for chains built with `allow_mixed_lineage=True`.
3. **Evidence integrity for clients that cannot browse.**
   - The benchmark shows that a model which invents URLs gets ideas past the governor's two-source rule (see `HARDWARE_RECOMMENDATION.md`).
   - `LocalClient` already strips unseen URLs. A runtime-level `_drop_unseen_sources(completion.data, task)` applied to any client with `web=False` would extend that to every lineage.
   - For web-enabled paid clients, a URL-fetch verifier is the real fix.

`__main__.py` needs no change: the supervisor is its own entry point. Optionally, `run --chain "<spec>"` could call `failover.chain_from_spec`.
