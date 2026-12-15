"""Portable identity + institutional memory for the UAT runtime.

A bundle is one tar.gz that carries everything a new computer needs to
continue as the same institution, and nothing that grants authority:

    manifest.json          format, identity, constitution hash, sha256 + size
                           of every file, pending missions, status digest,
                           authority invariants
    ledger/ledger.jsonl    the append-only control + swarm ledger
    state/...              the out_dir: scout caches, mission artifacts,
                           briefs, RailScout outbox/returns/acks, supervisor
                           state, knowledge-store files if present

    python -m src.swarm.portable export --db runs/uat/ledger.jsonl --out runs/uat \
        --name UNIIMENTE-UAT bundle.tar.gz
    python -m src.swarm.portable verify bundle.tar.gz
    python -m src.swarm.portable import bundle.tar.gz --db /data/uat/ledger.jsonl --out /data/uat

Import verifies every hash, refuses unsafe members (absolute paths, `..`,
links, devices), refuses a non-empty destination, replays the ledger with
UATStore and checks the replayed status and pending missions against the
manifest before anything is moved into place.

Authority is not portable. The manifest records execution_authority False;
effect grants found in the ledger are history, not live permission, and the
importing host must be re-authorised by a person. Secrets are never
bundled: files whose names look like credentials are refused at export.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from src.services.uat_missions import TRANSITIONS
from src.services.uat_store import UATStore

FORMAT = "uniimente-portable-bundle/1"
MANIFEST = "manifest.json"
LEDGER_ARC = "ledger/ledger.jsonl"
STATE_ARC = "state"
CONSTITUTION = Path(__file__).resolve().parents[2] / "docs" / "governance" / "uat-intents.json"
TERMINAL_STATES = frozenset(s for s, nxt in TRANSITIONS.items() if not nxt)   # CLOSED
SKIP_NAMES = frozenset({"supervisor.lock"})
SECRET_HINTS = (".env", "credentials", "secret", ".pem", ".key", "id_rsa", "token")
MAX_MEMBER_BYTES = 512 * 1024 * 1024


class BundleRefused(RuntimeError):
    """The bundle or destination is unsafe or does not match its manifest. Nothing was written."""


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def ledger_summary(ledger_path: str) -> dict:
    """Replay the ledger and summarise what a successor must continue."""
    store = UATStore(ledger_path)
    status = store.execute("status", {})["result"]
    pending = sorted(
        ({"mission_id": m.mission_id, "state": m.state, "decision": m.decision}
         for m in store.record.missions.values() if m.state not in TERMINAL_STATES),
        key=lambda m: m["mission_id"])
    events = 0
    effects = 0
    if os.path.exists(ledger_path):
        with open(ledger_path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    events += 1
                    effects += json.loads(line).get("op") == "authorize_effect"
    return {"status": status, "status_sha256": hashlib.sha256(_canonical(status).encode()).hexdigest(),
            "pending_missions": pending, "ledger_events": events,
            "historical_effect_grants": effects}


def constitution_ref(path: Path = CONSTITUTION) -> dict:
    if not path.exists():
        return {"path": str(path), "sha256": None, "present": False}
    return {"path": "docs/governance/uat-intents.json", "sha256": _sha256_file(str(path)),
            "present": True}


def _walk(out_dir: str, ledger_path: str) -> list[tuple[str, str]]:
    files = []
    ledger_abs = os.path.abspath(ledger_path)
    if not os.path.isdir(out_dir):
        return files
    for root, dirs, names in os.walk(out_dir):
        dirs.sort()
        for name in sorted(names):
            full = os.path.join(root, name)
            rel = os.path.relpath(full, out_dir)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            if os.path.abspath(full) == ledger_abs or name in SKIP_NAMES or name.endswith(".tmp"):
                continue
            if any(h in name.lower() for h in SECRET_HINTS):
                raise BundleRefused(f"refusing to bundle a file that looks like a secret: {rel}")
            files.append((full, f"{STATE_ARC}/{Path(rel).as_posix()}"))
    return files


def export_bundle(ledger_path: str, out_dir: str, dest_tar: str, *, identity: dict,
                  extra_paths: dict | None = None, now: datetime | None = None) -> dict:
    """Write a verified, self-describing bundle; return its manifest."""
    if not os.path.exists(ledger_path):
        raise BundleRefused(f"no ledger at {ledger_path}")
    if not isinstance(identity, dict) or not identity.get("name"):
        raise BundleRefused("identity must be a dict with at least a 'name'")
    summary = ledger_summary(ledger_path)
    members = [(ledger_path, LEDGER_ARC)] + _walk(out_dir, ledger_path)
    for arc, src in sorted((extra_paths or {}).items()):
        if os.path.isdir(src):
            for full, rel in _walk(src, ledger_path):
                members.append((full, f"extra/{arc}/{rel[len(STATE_ARC) + 1:]}"))
        elif os.path.isfile(src):
            members.append((src, f"extra/{arc}"))
    files = {arc: {"sha256": _sha256_file(src), "size": os.path.getsize(src)} for src, arc in members}
    now = now or datetime.now(timezone.utc)
    manifest = {
        "format": FORMAT,
        "created_at": now.isoformat(),
        "identity": dict(identity, constitution=constitution_ref()),
        "files": files,
        "ledger": {"path": LEDGER_ARC, "events": summary["ledger_events"],
                   "status_sha256": summary["status_sha256"]},
        "pending_missions": summary["pending_missions"],
        "authority": {"execution_authority": False, "requires_human_approval": True,
                      "historical_effect_grants": summary["historical_effect_grants"],
                      "note": "grants in the ledger are history; the importing host must be "
                              "re-authorised by a person. No secrets are bundled."},
    }
    os.makedirs(os.path.dirname(os.path.abspath(dest_tar)), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(dest_tar)), suffix=".tmp")
    os.close(fd)
    try:
        with tarfile.open(tmp, "w:gz") as tar:
            data = json.dumps(manifest, indent=2, sort_keys=True).encode()
            info = tarfile.TarInfo(MANIFEST)
            info.size, info.mtime, info.mode = len(data), int(now.timestamp()), 0o644
            tar.addfile(info, io.BytesIO(data))
            for src, arc in members:
                info = tar.gettarinfo(src, arcname=arc)
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                info.mode = 0o644
                with open(src, "rb") as fh:
                    tar.addfile(info, fh)
        os.replace(tmp, dest_tar)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return manifest


def _safe_name(name: str) -> bool:
    p = Path(name)
    return (bool(name) and not name.startswith(("/", "\\")) and not p.is_absolute()
            and ".." not in p.parts and "\\" not in name and ":" not in p.parts[0])


def verify_bundle(tar_path: str) -> dict:
    """Check structure and every hash without writing anything. Raises BundleRefused."""
    try:
        tar = tarfile.open(tar_path, "r:gz")
    except (tarfile.TarError, OSError) as exc:
        raise BundleRefused(f"not a readable tar.gz: {exc}") from exc
    with tar:
        seen, manifest = {}, None
        for m in tar.getmembers():
            if not _safe_name(m.name):
                raise BundleRefused(f"unsafe member path: {m.name!r}")
            if m.isdir():
                continue
            if not m.isreg():
                raise BundleRefused(f"non-regular member refused (link/device): {m.name!r}")
            if m.size > MAX_MEMBER_BYTES:
                raise BundleRefused(f"member too large: {m.name!r}")
            if m.name in seen or (m.name == MANIFEST and manifest is not None):
                raise BundleRefused(f"duplicate member: {m.name!r}")
            fh = tar.extractfile(m)
            data = fh.read() if fh else b""
            if m.name == MANIFEST:
                try:
                    manifest = json.loads(data)
                except ValueError as exc:
                    raise BundleRefused(f"manifest is not JSON: {exc}") from exc
                continue
            seen[m.name] = (hashlib.sha256(data).hexdigest(), len(data))
    if manifest is None or manifest.get("format") != FORMAT:
        raise BundleRefused("missing or unknown manifest")
    files = manifest.get("files") or {}
    if set(files) != set(seen):
        raise BundleRefused(f"members differ from manifest: extra={sorted(set(seen) - set(files))} "
                            f"missing={sorted(set(files) - set(seen))}")
    for name, meta in files.items():
        if not _safe_name(name) or (meta.get("sha256"), meta.get("size")) != seen[name]:
            raise BundleRefused(f"hash mismatch: {name}")
    if LEDGER_ARC not in files:
        raise BundleRefused("bundle has no ledger")
    if (manifest.get("authority") or {}).get("execution_authority") is not False:
        raise BundleRefused("manifest must record execution_authority False")
    return manifest


def _nonempty(path: str) -> bool:
    if os.path.isdir(path):
        return any(os.scandir(path))
    return os.path.exists(path) and os.path.getsize(path) > 0


def import_bundle(tar_path: str, ledger_path: str, out_dir: str) -> dict:
    """Verify, replay, then move into place. Refuses on any mismatch; writes nothing then."""
    manifest = verify_bundle(tar_path)
    if _nonempty(ledger_path):
        raise BundleRefused(f"destination ledger {ledger_path} is not empty; refusing to overwrite")
    if _nonempty(out_dir):
        raise BundleRefused(f"destination {out_dir} is not empty; refusing to overwrite")
    parent = os.path.dirname(os.path.abspath(out_dir)) or "."
    os.makedirs(parent, exist_ok=True)
    staging = tempfile.mkdtemp(prefix=".bundle-import-", dir=parent)
    try:
        with tarfile.open(tar_path, "r:gz") as tar:
            for m in tar.getmembers():
                if not m.isreg() or m.name == MANIFEST:
                    continue
                target = os.path.join(staging, *Path(m.name).parts)
                if not os.path.abspath(target).startswith(os.path.abspath(staging) + os.sep):
                    raise BundleRefused(f"unsafe member path: {m.name!r}")
                os.makedirs(os.path.dirname(target), exist_ok=True)
                data = tar.extractfile(m).read()
                if hashlib.sha256(data).hexdigest() != manifest["files"][m.name]["sha256"]:
                    raise BundleRefused(f"hash mismatch on extract: {m.name}")
                with open(target, "wb") as fh:
                    fh.write(data)
        staged_ledger = os.path.join(staging, *Path(LEDGER_ARC).parts)
        try:
            summary = ledger_summary(staged_ledger)
        except Exception as exc:                          # replay is the integrity proof
            raise BundleRefused(f"ledger does not replay: {exc}") from exc
        if summary["status_sha256"] != manifest["ledger"]["status_sha256"]:
            raise BundleRefused("replayed status differs from the manifest")
        if summary["pending_missions"] != manifest["pending_missions"]:
            raise BundleRefused("replayed pending missions differ from the manifest")
        if summary["ledger_events"] != manifest["ledger"]["events"]:
            raise BundleRefused("ledger event count differs from the manifest")
        os.makedirs(os.path.dirname(os.path.abspath(ledger_path)), exist_ok=True)
        shutil.move(staged_ledger, ledger_path)
        staged_state = os.path.join(staging, STATE_ARC)
        if os.path.isdir(out_dir):
            os.rmdir(out_dir)                             # empty, checked above
        if os.path.isdir(staged_state):
            shutil.move(staged_state, out_dir)
        else:
            os.makedirs(out_dir, exist_ok=True)
        extra = os.path.join(staging, "extra")
        if os.path.isdir(extra):
            shutil.move(extra, os.path.join(out_dir, "_bundle_extra"))
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return {"ok": True, "identity": manifest["identity"], "files": len(manifest["files"]),
            "ledger_events": summary["ledger_events"], "status_sha256": summary["status_sha256"],
            "pending_missions": summary["pending_missions"],
            "constitution_matches_this_checkout":
                manifest["identity"].get("constitution", {}).get("sha256")
                == constitution_ref().get("sha256"),
            "execution_authority": False}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m src.swarm.portable")
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("bundle")
    e.add_argument("--db", default=os.getenv("UAT_LEDGER_PATH", "runs/uat/ledger.jsonl"))
    e.add_argument("--out", default=os.getenv("UAT_OUT_DIR", "runs/uat"))
    e.add_argument("--name", default=os.getenv("UAT_INSTITUTION_NAME", "UNIIMENTE-UAT"))
    v = sub.add_parser("verify")
    v.add_argument("bundle")
    i = sub.add_parser("import")
    i.add_argument("bundle")
    i.add_argument("--db", required=True)
    i.add_argument("--out", required=True)
    ns = p.parse_args(argv)
    try:
        if ns.cmd == "export":
            m = export_bundle(ns.db, ns.out, ns.bundle, identity={"name": ns.name})
            out = {"ok": True, "bundle": ns.bundle, "files": len(m["files"]),
                   "pending_missions": m["pending_missions"], "execution_authority": False}
        elif ns.cmd == "verify":
            m = verify_bundle(ns.bundle)
            out = {"ok": True, "identity": m["identity"], "files": len(m["files"]),
                   "pending_missions": m["pending_missions"], "execution_authority": False}
        else:
            out = import_bundle(ns.bundle, ns.db, ns.out)
    except BundleRefused as exc:
        print(json.dumps({"ok": False, "refused": str(exc), "execution_authority": False}))
        return 1
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
