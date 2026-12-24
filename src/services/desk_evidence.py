"""What free tests on public records already settled, applied to the next verdict.

`src/services/desk_tests.json` holds the records. Each one tests a claim before
anyone is contacted. This module carries the refuted ones into two places: the
assessment the Kernel receives (`opportunity_intake`) and the UAT governor.

A record can only lower a verdict: go becomes needs_more_evidence, GO becomes
REWORK. It cannot kill, because the match is on wording and may be wrong. It
stops applying when a newer record replaces it in the file, which is a reviewed
change; nothing in a packet or a dossier can switch it off. The file's digest is
part of the reason, so a replayed verdict shows which knowledge it rested on.
"""
from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).with_name("desk_tests.json")      # beside the code: the image ships src/ only
STATUSES = ("refuted", "supported", "inconclusive")
_TEXT = ("id", "claim", "finding", "threshold", "scope", "observed_on", "reopen_when")


@lru_cache(maxsize=4)
def load(path: Path = PATH) -> tuple[tuple[dict, ...], str]:
    """The records and the digest of the file. A malformed file stops the caller."""
    raw = Path(path).read_bytes()
    records = json.loads(raw)["records"]
    for r in records:
        if (r.get("status") not in STATUSES or any(not str(r.get(k, "")).strip() for k in _TEXT)
                or not r.get("sources") or not r.get("limits")
                or not r.get("matches") or not all(r["matches"])):
            raise ValueError(f"desk test {r.get('id')!r} is incomplete")
    if len({r["id"] for r in records}) != len(records):
        raise ValueError("desk test ids must be unique")
    return tuple(records), hashlib.sha256(raw).hexdigest()


def refuted(*texts, path: Path = PATH) -> list[str]:
    """One reason per refuted claim that these texts repeat."""
    plain = lambda t: re.sub(r"[\s_-]+", " ", str(t)).lower()       # a slug says the same as its words
    text = plain(" ".join(str(t) for t in texts if t))
    records, digest = load(path)
    return [f"desk test {r['id']} already refuted this claim: {r['finding']} "
            f"Reopen when: {r['reopen_when']} (registry {digest[:12]})"
            for r in records if r["status"] == "refuted"
            and all(any(plain(term) in text for term in group) for group in r["matches"])]


def cap_assessment(packet: dict, go_no_go: str) -> tuple[str, list[str]]:
    reasons = refuted(packet.get("possible_offer"), packet.get("core_thesis"))
    return ("needs_more_evidence" if reasons and go_no_go == "go" else go_no_go), reasons


load()        # a damaged registry stops startup, not a request that has already been claimed
