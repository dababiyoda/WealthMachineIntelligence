"""The buyer conversations, scored by a rule fixed before the first one.

docs/governance/BUYER_TEST_PACKAGE.md explains the test. The unit is a completed
conversation, not a message sent, so a dead email channel cannot be mistaken for
missing demand. A firm counts when it can point to at least $1,000 it lost or
paid over the problem in the last twelve months. Opinions and interest count for
nothing.

    after 8:   0-1 stop    2 hold four more    3 or more proceed
    after 12:  0-3 stop                        4 or more proceed

This records and scores. It contacts nobody and grants nothing. It cannot see an
entry deleted from the file or a time written down wrong: that rests on the founder.

    python -m src.services.buyer_test template > runs/buyer-test.json   # one entry per firm; runs/ stays off git
    python -m src.services.buyer_test score runs/buyer-test.json

Once the rule has ended a real test, `score` also prints the record to add to
desk_tests.json in a reviewed change. From then on a stop lowers later verdicts
on the same claim. The record holds counts only: no firm, person or note.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime
from math import comb

FIRST, FULL, MIN_USD, MAX_MONTHS = 8, 12, 1000, 12
ANSWERS = ("usd_lost_or_paid", "months_ago", "evidence_note", "who_fixed_it", "uses_today", "pays_today_usd_month",
           "minutes_per_provider_month")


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


def _when(c: dict) -> datetime:
    try:
        return datetime.strptime(str(c.get("held_at")), "%Y-%m-%dT%H:%M")
    except ValueError:
        raise ValueError("held_at must be a local date and time such as 2027-01-08T14:30") from None


def score(conversations: list[dict], authorization_ref: str | None, rehearsal: bool = False) -> dict:
    """Score in the order held. Raises rather than score records that do not belong."""
    done = [c for c in conversations if c.get("completed")]
    if any(c.get(k) for k in ANSWERS for c in conversations if not c.get("completed")):
        raise ValueError("a conversation with answers is completed; it may not be left out")
    if len({str(c["firm"]).strip().casefold() for c in done}) != len(done) or not all(str(c["firm"]).strip() for c in done):
        raise ValueError("one firm, one conversation, each with a code")
    times = [_when(c) for c in done]
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError("conversations must be listed in the order they were held")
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
    return {"held": n, "not_completed": sum(bool(c.get("held_at")) and not c.get("completed") for c in conversations),
            "qualified": hits, "verdict": result or "continue", "rehearsal": rehearsal,
            "evidence_grade": "E0" if rehearsal else "E1" if result != "proceed" else "E2",
            "is_buyer_evidence": False}   # a problem confirmed is not a sale


def chance_of_proceeding(rate: float) -> float:
    """Exact probability that the rule says proceed when `rate` of firms qualify."""
    p = lambda k, n: comb(n, k) * rate ** k * (1 - rate) ** (n - k)
    return sum(p(k, FIRST) for k in range(3, FIRST + 1)) + p(2, FIRST) * sum(p(k, FULL - FIRST) for k in range(2, 5))


CLOCKS = ("caqh", "payer", "licence", "medicare", "other")


def template() -> dict:
    blank = {"firm": "", "held_at": "", "completed": False, "synthetic": False, "usd_lost_or_paid": 0,
             "months_ago": None, "evidence_note": "", "clock": "|".join(CLOCKS), "who_fixed_it": "",
             "uses_today": "", "pays_today_usd_month": None, "minutes_per_provider_month": None}
    return {"authorization_ref": "", "conversations": [{**blank, "firm": f"F{i}"} for i in range(1, FIRST + 1)]}


def registry_record(conversations: list[dict], result: dict) -> dict | None:
    """What a finished real test leaves behind. None while it is open, and never from a rehearsal."""
    if result["rehearsal"] or result["verdict"] == "continue":
        return None
    done = [c for c in conversations if c.get("completed")]
    stop, last = result["verdict"] == "stop", max(_when(c) for c in done).date().isoformat()
    clocks = Counter(c["clock"] if c.get("clock") in CLOCKS else "other" for c in done if qualifies(c))
    return {
        "id": f"BT-{last}-credentialing-lapses", "status": "refuted" if stop else "supported",
        "claim": "Credentialing, enrollment and licence lapses cost billing firms enough to pay to prevent them.",
        "matches": [["credentialing", "revalidation", "provider enrollment", "caqh"]],
        "finding": f"{result['qualified']} of {result['held']} firms could document ${MIN_USD:,} or more lost or paid "
                   f"in the last {MAX_MONTHS} months.",
        "measured": {"held": result["held"], "qualified": result["qualified"],
                     "not_completed": result["not_completed"], "by_clock": dict(sorted(clocks.items()))},
        "threshold": "Fixed before the first conversation: 8 firms, 0-1 stop, 3 proceed; 12 firms, 4 proceed.",
        "sources": ["private founder notes, authorization on file"], "observed_on": last,
        "scope": "Billing and credentialing firms reached by the founder.",
        "limits": ["Firms reached through introductions are not a random sample.", "A documented cost is not a sale."],
        "reopen_when": "A new authorized test, or a buyer who pays." if stop else "A paid pilot is refused or fails."}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("command", choices=("template", "score"))
    p.add_argument("path", nargs="?")
    a = p.parse_args(argv)
    if a.command == "template":
        print(json.dumps(template(), indent=2))
        return 0
    if not a.path:
        p.error("score needs the file to read")
    with open(a.path, encoding="utf-8") as fh:
        notes = json.load(fh)
    try:
        result = score(notes["conversations"], notes.get("authorization_ref"))
    except ValueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({**result, "registry_record": registry_record(notes["conversations"], result)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
