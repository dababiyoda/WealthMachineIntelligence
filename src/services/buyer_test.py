"""The buyer conversations, scored by a rule fixed before the first one.

docs/governance/BUYER_TEST_PACKAGE.md explains the test. The unit is a completed
conversation, not a message sent, so a dead email channel cannot be mistaken for
missing demand. A firm counts when it can point to at least $1,000 it lost or
paid over the problem in the last twelve months. Opinions and interest count for
nothing.

    after 8:   0-1 stop    2 hold four more    3 or more proceed
    after 12:  0-3 stop                        4 or more proceed

This records and scores. It contacts nobody and grants nothing.
"""
from __future__ import annotations

from math import comb

FIRST, FULL, MIN_USD, MAX_MONTHS = 8, 12, 1000, 12


def qualifies(c: dict) -> bool:
    usd, months = c.get("usd_lost_or_paid"), c.get("months_ago")
    real = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    return real(usd) and real(months) and usd >= MIN_USD and 0 <= months <= MAX_MONTHS and bool(c.get("evidence_note"))


def verdict(hits: int, n: int) -> str:
    if n < FIRST:
        return "continue"
    if n < FULL:                          # the first look is taken once, at eight
        return "stop" if hits <= 1 else "proceed" if hits >= 3 else "continue"
    return "proceed" if hits >= 4 else "stop"


def score(conversations: list[dict], authorization_ref: str | None, rehearsal: bool = False) -> dict:
    """Score in the order held. Raises rather than score records that do not belong."""
    done = [c for c in conversations if c.get("completed")]
    if len({c["firm"] for c in done}) != len(done):
        raise ValueError("one firm, one conversation")
    if any(bool(c.get("synthetic")) != rehearsal for c in done):
        raise ValueError("synthetic and real conversations may not be scored together or as each other")
    if not rehearsal and not (authorization_ref and str(authorization_ref).strip()):
        raise ValueError("real conversations need the founder's authorization reference")
    hits = result = n = 0
    for n, c in enumerate(done, 1):
        hits += qualifies(c)
        result = verdict(hits, n) if n in (FIRST, FULL) else "continue"
        if result != "continue":
            break
    if n < len(done):
        raise ValueError(f"the rule ended the test at conversation {n}; {len(done) - n} later ones cannot reopen it")
    return {"held": n, "qualified": hits, "verdict": result or "continue", "rehearsal": rehearsal,
            "evidence_grade": "E0" if rehearsal else "E1" if result != "proceed" else "E2",
            "is_buyer_evidence": False}   # a problem confirmed is not a sale


def chance_of_proceeding(rate: float) -> float:
    """Exact probability that the rule says proceed when `rate` of firms qualify."""
    p = lambda k, n: comb(n, k) * rate ** k * (1 - rate) ** (n - k)
    return sum(p(k, FIRST) for k in range(3, FIRST + 1)) + p(2, FIRST) * sum(p(k, FULL - FIRST) for k in range(2, 5))
