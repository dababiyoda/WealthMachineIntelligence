"""Numbers the specification leaves open, in one place.

None of them comes from the spec or from the Kernel. Each is a WMI choice, there to be
argued with. `None` means nobody has chosen yet, and whatever depends on it is refused.
"""
from __future__ import annotations

# -- what model calls may cost ----------------------------------------------------------
RUN_USD = 0.0                    # the founder has authorised no spending; a paid route needs an explicit budget
RUN_CALLS = 60                   # one run: a scout and about eight calls for each of four ideas, with room to retry
RUN_TOKENS = 1_500_000
RUN_SECONDS = 6 * 3600           # of model time, summed over calls
RUNS_PER_DAY = 4                 # what everything together, and any one vendor, may use in a day

BUDGET_SCOPES = ("run", "venture", "agent", "vendor", "portfolio")


def budget_caps(run_usd: float = RUN_USD, run_calls: int = RUN_CALLS, tighter: dict | None = None) -> dict:
    """Caps by scope and measure. One venture, or one agent, may use in a day what one run may.

    `tighter` lowers caps, for example {"venture": {"calls": 15}}. It cannot raise one."""
    run = {"usd": run_usd, "calls": run_calls, "tokens": RUN_TOKENS, "seconds": RUN_SECONDS}
    caps = {s: {m: c * RUNS_PER_DAY if s in ("vendor", "portfolio") else c for m, c in run.items()}
            for s in BUDGET_SCOPES}
    for scope, limits in (tighter or {}).items():
        for measure, cap in limits.items():
            if caps.get(scope, {}).get(measure) is None:
                raise ValueError(f"no such cap: {measure} per {scope}")
            caps[scope][measure] = min(cap, caps[scope][measure])
    return caps
