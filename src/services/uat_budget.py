"""What calls may cost, held on disk, across processes and restarts.

A call reserves its worst case first and settles at what it turned out to cost. Both are
events in one chained file beside the ledger, written under that file's lock, so two
processes cannot each spend the last dollar, and a restart does not bring a fresh
allowance. A call that never came back keeps its reservation: it may have been billed.

Every reservation is checked against five caps at once: the run's, and for the day those of
the venture, the agent, the vendor and everything together. A cap nobody set refuses.

These limits only subtract. They grant nothing, and they are not the Kernel's: whatever
goes around this module goes around them.
"""
from __future__ import annotations

import math

from .journal import Journal
from .uat_refusal import Refusal


class BudgetExceeded(Refusal):
    """A cap would be passed. `scope` says whose: a venture's cap stops that venture only."""

    def __init__(self, message: str, scope: str = "run") -> None:
        super().__init__("budget_exceeded", message)
        self.scope = scope


def _amount(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


class Budget:
    def __init__(self, path: str, clock=None) -> None:
        self.used: dict[str, dict[str, float]] = {}      # "run:c1" -> measure -> spent or held
        self.held: dict[str, dict] = {}                  # reservation -> what it holds, until it settles
        self.overruns: list[dict] = []                   # calls that cost more than their worst case
        self._settled: set[str] = set()
        self._journal = Journal(path, self._apply, clock, "budget")

    def _apply(self, op: str, a: dict) -> None:
        if op == "budget.reserved":
            if a["key"] in self.held or a["key"] in self._settled:
                raise ValueError(f"{a['key']} was already reserved")
            self.held[a["key"]] = a
            change = a["amounts"]
        elif op == "spend.executed":
            held = self.held.pop(a["key"])
            self._settled.add(a["key"])
            change = {m: a["amounts"][m] - v for m, v in held["amounts"].items()}
            if change.get("usd", 0) > 1e-9:
                self.overruns.append({"key": a["key"], "over_usd": round(change["usd"], 6)})
            a = held
        else:
            raise ValueError(f"unknown entry {op!r}")
        for scope in a["scopes"]:
            used = self.used.setdefault(scope, {})
            for measure, amount in change.items():
                used[measure] = used.get(measure, 0.0) + amount

    def reserve(self, key: str, scopes: dict[str, str], amounts: dict[str, float], caps: dict) -> None:
        """Hold `amounts` against every scope, or refuse. The same key is the same reservation."""

        def judge(a: dict, _now) -> dict:
            for kind, who in scopes.items():
                used = self.used.get(f"{kind}:{who}", {})
                for measure, amount in amounts.items():
                    cap, so_far = caps.get(kind, {}).get(measure), used.get(measure, 0.0)
                    if not _amount(cap):
                        raise BudgetExceeded(f"no usable cap is set for {measure} per {kind}, and an unset cap refuses", kind)
                    if not _amount(amount):
                        raise BudgetExceeded(f"what this may cost in {measure} is not known", kind)
                    if so_far + amount > cap + 1e-9 or so_far and so_far >= cap - 1e-9:
                        raise BudgetExceeded(f"{kind} budget: this may use {amount:,.6g} {measure}, and "
                                             f"{so_far:,.6g} of {cap:,.6g} is already used or held", kind)
            return a

        if key not in self.held:
            self._journal.write("budget.reserved", {
                "key": key, "scopes": [f"{k}:{w}" for k, w in scopes.items()], "amounts": dict(amounts)}, judge)

    def settle(self, key: str, amounts: dict[str, float]) -> None:
        """What the call really used. What is not reported counts as the worst case that was held."""
        held = self.held[key]["amounts"]
        self._journal.write("spend.executed", {"key": key, "amounts": {
            m: amounts[m] if _amount(amounts.get(m)) else v for m, v in held.items()}})

    def spent(self, kind: str, who: str) -> dict[str, float]:
        return dict(self.used.get(f"{kind}:{who}", {}))
