"""Capability retention: what a rehearsal or cycle leaves behind for the next one.

Every validated operation should make the next business easier. This module
is the record of that: an append-only JSON-lines registry of capabilities
(SOPs, templates, procedures) written as Markdown files under
``<out_dir>/capabilities/<slug>/``, each with

    sha256         the exact bytes retained; a file edited outside the
                   registry no longer matches and is excluded from reuse
    provenance     the mission id that produced it
    verification   "rehearsed" (consequence-inert rehearsal) or
                   "externally_verified" (a real, non-synthetic outcome
                   confirmed by an outside actor). A rehearsal never counts
                   as external verification.
    tags           what the capability is about; reuse(query) matches on
                   tag overlap

Appends hold an exclusive lock and fsync; files are written to a temporary
name and renamed into place, so a crash never leaves a half-written SOP
registered. The registry is replayed on open. Each version of an SOP is a
new file (``<kind>.v<n>.md``): nothing retained is overwritten.

Nothing here sends, spends or publishes: execution_authority is False.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
from datetime import UTC, datetime

from src.services.journal import append_lines, cut_unfinished_line

SOP_KINDS = ("offer_template", "delivery_checklist", "objection_log", "pricing_assumptions",
             "reconciliation_procedure")
VERIFICATION = ("rehearsed", "externally_verified")


class CapabilityRefusal(ValueError):
    """The registry refuses an inadmissible record. Fails closed."""


def slugify(text: str) -> str:
    """At most 60 characters. A longer text keeps a hash, so two long names never share a slug."""
    s = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return (s if len(s) <= 60 else f"{s[:51]}-{hashlib.sha256(s.encode()).hexdigest()[:8]}") or "unnamed"


def tags_from_text(*texts: str) -> set[str]:
    """Deterministic tag set: lowercase words of length >= 4, minus filler."""
    stop = {"with", "from", "that", "this", "your", "their", "into", "only", "will", "have",
            "each", "every", "than", "then", "they", "them", "what", "when", "were", "been",
            "over", "under", "about", "after", "before", "unnamed", "rehearsal"}
    words = set()
    for t in texts:
        for w in re.findall(r"[a-z0-9]+", str(t or "").lower()):
            if len(w) >= 4 and w not in stop and not w.isdigit():
                words.add(w)
    return words


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class CapabilityRegistry:
    """Append-only, replayable registry of retained capabilities."""

    execution_authority = False

    def __init__(self, path: str, out_dir: str | None = None) -> None:
        self.path = path
        self.out_dir = out_dir or os.path.dirname(os.path.abspath(path))
        self.capabilities: dict[str, dict] = {}
        self.reuses: list[dict] = []
        self._lost = ""                     # set when a write failed: memory and file may differ
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                for n, line in enumerate(fh, 1):
                    if line.strip() and line.endswith("\n"):    # an unfinished append was never acknowledged
                        try:
                            self._apply(json.loads(line))
                        except (CapabilityRefusal, KeyError, ValueError) as exc:
                            raise RuntimeError(f"capability registry corrupt at line {n}: {exc}") \
                                from exc

    # -- event log ------------------------------------------------------------
    def _apply(self, event: dict) -> dict:
        op = event["op"]
        if op == "retain":
            cap = dict(event["capability"])
            if cap["capability_id"] in self.capabilities:
                raise CapabilityRefusal(f"duplicate capability {cap['capability_id']}")
            self.capabilities[cap["capability_id"]] = cap
            return cap
        if op == "reuse":
            for cid in event["capability_ids"]:
                if cid not in self.capabilities:
                    raise CapabilityRefusal(f"reuse of unknown capability {cid}")
            self.reuses.append(dict(event))
            return event
        if op == "verify":
            cap = self.capabilities[event["capability_id"]]
            cap["verification"] = "externally_verified"
            cap.setdefault("verifications", []).append(
                {"verifier": event["verifier"], "evidence_ref": event["evidence_ref"],
                 "at": event["at"]})
            return cap
        raise CapabilityRefusal(f"unknown registry op {op!r}")

    def _append(self, event: dict) -> dict:
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(self.path, "ab", buffering=0) as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                if self._lost:
                    raise RuntimeError(f"an earlier write failed ({self._lost}); reopen the registry")
                cut_unfinished_line(self.path)
                result = self._apply(event)          # refuses before anything is written
                try:
                    append_lines(fh, [json.dumps(event, sort_keys=True)])
                except OSError as exc:
                    self._lost = str(exc)
                    raise
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)
        return result

    # -- writes ---------------------------------------------------------------
    def retain(self, slug: str, kind: str, content: str, *, tags, mission_id: str,
               source: str = "rehearsal", now: datetime | None = None) -> dict:
        """Write one SOP file and register it as 'rehearsed'."""
        if kind not in SOP_KINDS:
            raise CapabilityRefusal(f"kind must be one of {SOP_KINDS}")
        if not mission_id:
            raise CapabilityRefusal("no provenance, no capability: name the mission")
        if not content.strip():
            raise CapabilityRefusal("an empty SOP is not a capability")
        slug = slugify(slug)
        version = 1 + sum(1 for c in self.capabilities.values()
                          if c["slug"] == slug and c["kind"] == kind)
        rel = os.path.join("capabilities", slug, f"{kind}.v{version}.md")
        full = os.path.join(self.out_dir, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        data = content.encode("utf-8")
        tmp = f"{full}.tmp-{os.getpid()}"
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, full)
        at = (now or datetime.now(UTC)).isoformat()
        cap = {"capability_id": f"cap:{slug}:{kind}:v{version}", "slug": slug, "kind": kind,
               "version": version, "path": rel, "sha256": _sha(data),
               "tags": sorted({str(t).lower() for t in tags}), "provenance": mission_id,
               "source": source, "verification": "rehearsed", "created_at": at}
        return self._append({"op": "retain", "capability": cap, "at": at})

    def record_reuse(self, mission_id: str, capability_ids: list[str], query,
                     now: datetime | None = None) -> dict:
        if not capability_ids:
            raise CapabilityRefusal("nothing to record: no capability was reused")
        at = (now or datetime.now(UTC)).isoformat()
        return self._append({"op": "reuse", "mission_id": mission_id,
                             "capability_ids": list(capability_ids),
                             "query": sorted(self._query(query)), "at": at})

    def mark_externally_verified(self, capability_id: str, *, verifier: str, evidence_ref: str,
                                 synthetic: bool, now: datetime | None = None) -> dict:
        """Only a real outcome confirmed by an outside actor verifies a capability."""
        if capability_id not in self.capabilities:
            raise CapabilityRefusal(f"unknown capability {capability_id}")
        if synthetic:
            raise CapabilityRefusal("a rehearsal never counts as external verification")
        if not str(verifier).startswith("external:"):
            raise CapabilityRefusal("external verification needs an 'external:<actor>' verifier")
        if not evidence_ref or "synthetic" in evidence_ref or "rehearsal" in evidence_ref:
            raise CapabilityRefusal("external verification needs real, non-synthetic evidence")
        at = (now or datetime.now(UTC)).isoformat()
        return self._append({"op": "verify", "capability_id": capability_id,
                             "verifier": verifier, "evidence_ref": evidence_ref, "at": at})

    # -- reads ----------------------------------------------------------------
    @staticmethod
    def _query(query) -> set[str]:
        if isinstance(query, str):
            return tags_from_text(query)
        return {str(q).lower() for q in query}

    def intact(self, cap: dict) -> bool:
        full = os.path.join(self.out_dir, cap["path"])
        if not os.path.exists(full):
            return False
        with open(full, "rb") as fh:
            return _sha(fh.read()) == cap["sha256"]

    def read(self, capability_id: str) -> str:
        cap = self.capabilities[capability_id]
        if not self.intact(cap):
            raise CapabilityRefusal(f"{capability_id} no longer matches its sha256")
        with open(os.path.join(self.out_dir, cap["path"]), encoding="utf-8") as fh:
            return fh.read()

    def reuse(self, query, *, mission_id: str | None = None, min_overlap: int = 2,
              now: datetime | None = None) -> list[dict]:
        """Latest intact version of every capability whose tags overlap the query.

        Ranked by overlap, then externally verified before rehearsed, then id.
        With ``mission_id`` the reuse is recorded against that mission.
        """
        q = self._query(query)
        latest: dict[tuple, dict] = {}
        for cap in self.capabilities.values():
            key = (cap["slug"], cap["kind"])
            if key not in latest or cap["version"] > latest[key]["version"]:
                latest[key] = cap
        hits = []
        for cap in latest.values():
            overlap = q & set(cap["tags"])
            if len(overlap) >= min_overlap and self.intact(cap):
                hits.append(dict(cap, overlap=sorted(overlap)))
        hits.sort(key=lambda c: (-len(c["overlap"]), c["verification"] != "externally_verified",
                                 c["capability_id"]))
        if mission_id and hits:
            self.record_reuse(mission_id, [c["capability_id"] for c in hits], q, now)
        return hits

    def reuses_of(self, capability_id: str) -> list[dict]:
        return [r for r in self.reuses if capability_id in r["capability_ids"]]

    def summary(self) -> dict:
        return {"capabilities": len(self.capabilities), "reuse_events": len(self.reuses),
                "externally_verified": sum(c["verification"] == "externally_verified"
                                           for c in self.capabilities.values()),
                "execution_authority": False}
