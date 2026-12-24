"""Portable bundle: identity + memory move between computers intact, or not at all."""
import io
import json
import os
import tarfile

import pytest

from src.services.uat_store import UATStore
from src.swarm import RuntimeConfig, ScriptedClient, SwarmRuntime
from src.swarm.portable import (
    BundleRefused,
    export_bundle,
    import_bundle,
    ledger_summary,
    main,
    verify_bundle,
)
from tests.test_swarm_runtime import script


def _institution(tmp_path):
    """A ledger with decided, blocked and never-started work, plus out_dir state."""
    ledger, out = str(tmp_path / "a" / "ledger.jsonl"), str(tmp_path / "a" / "out")
    rt = SwarmRuntime(UATStore(ledger), [ScriptedClient("local", script(fail_on="Grant Briefs"))],
                      RuntimeConfig(out_dir=out))
    rt.run_cycle("p1", "focus")
    store = UATStore(ledger)                              # a mission someone opened, not finished
    store.execute("open_mission", {"mission_id": "p2:pending", "venture_id": "v", "owner": "Logos",
                                   "reviewer": "Veritas", "bounded_outcome": "o",
                                   "active_bottleneck": "b", "acceptance_criteria": "c",
                                   "deadline": "2027-01-01T00:00:00+00:00"})
    os.makedirs(os.path.join(out, "knowledge"), exist_ok=True)
    with open(os.path.join(out, "knowledge", "notes.jsonl"), "w") as fh:
        fh.write('{"fact": "kept"}\n')
    return ledger, out


@pytest.mark.uat_eval("EVAL-RECOVERY-001")
def test_export_import_on_a_fresh_dir_keeps_status_and_pending(tmp_path):
    ledger, out = _institution(tmp_path)
    bundle = str(tmp_path / "bundle.tar.gz")
    m = export_bundle(ledger, out, bundle, identity={"name": "UNIIMENTE-UAT"})
    assert m["authority"]["execution_authority"] is False
    assert m["identity"]["constitution"]["present"] and len(m["identity"]["constitution"]["sha256"]) == 64
    assert any(p["mission_id"] == "p2:pending" for p in m["pending_missions"])
    assert "state/knowledge/notes.jsonl" in m["files"]
    assert any(k.startswith("state/railscout-outbox/") for k in m["files"])

    ledger2, out2 = str(tmp_path / "b" / "ledger.jsonl"), str(tmp_path / "b" / "out")
    report = import_bundle(bundle, ledger2, out2)
    assert report["ok"] and report["execution_authority"] is False
    before, after = UATStore(ledger).execute("status", {}), UATStore(ledger2).execute("status", {})
    assert before == after
    assert ledger_summary(ledger2)["pending_missions"] == ledger_summary(ledger)["pending_missions"]
    assert open(os.path.join(out2, "knowledge", "notes.jsonl")).read() == '{"fact": "kept"}\n'
    # the moved institution resumes: scout cached, decided missions skipped, nothing repaid
    client = ScriptedClient("local", script(fail_on="Grant Briefs"))
    SwarmRuntime(UATStore(ledger2), [client], RuntimeConfig(out_dir=out2)).run_cycle("p1", "focus")
    assert client.calls == []


def test_import_refuses_a_non_empty_destination(tmp_path):
    ledger, out = _institution(tmp_path)
    bundle = str(tmp_path / "bundle.tar.gz")
    export_bundle(ledger, out, bundle, identity={"name": "x"})
    with pytest.raises(BundleRefused, match="not empty"):
        import_bundle(bundle, ledger, str(tmp_path / "fresh"))
    os.makedirs(tmp_path / "busy")
    (tmp_path / "busy" / "f").write_text("x")
    with pytest.raises(BundleRefused, match="not empty"):
        import_bundle(bundle, str(tmp_path / "n" / "l.jsonl"), str(tmp_path / "busy"))


def _rewrite(src, dst, mutate):
    with tarfile.open(src, "r:gz") as tin, tarfile.open(dst, "w:gz") as tout:
        for m in tin.getmembers():
            data = tin.extractfile(m).read() if m.isreg() else b""
            m, data = mutate(m, data)
            if m is not None:
                m.size = len(data)
                tout.addfile(m, io.BytesIO(data))


def test_tampered_bundle_is_refused_and_nothing_written(tmp_path):
    ledger, out = _institution(tmp_path)
    bundle, bad = str(tmp_path / "b.tar.gz"), str(tmp_path / "bad.tar.gz")
    export_bundle(ledger, out, bundle, identity={"name": "x"})

    def tamper(m, data):
        if m.name == "ledger/ledger.jsonl":
            assert b'"VALIDATE"' in data
            data = data.replace(b'"VALIDATE"', b'"KILL"')        # rewrite history
        return m, data
    _rewrite(bundle, bad, tamper)
    with pytest.raises(BundleRefused, match="hash mismatch"):
        verify_bundle(bad)
    dest = tmp_path / "dest"
    with pytest.raises(BundleRefused):
        import_bundle(bad, str(dest / "l.jsonl"), str(dest / "out"))
    assert not (dest / "l.jsonl").exists() and not (dest / "out").exists()


@pytest.mark.uat_eval("EVAL-RECOVERY-001")
def test_consistent_forgery_still_fails_replay_check(tmp_path):
    """Re-hashing a doctored ledger into the manifest does not pass: the manifest's
    status digest and pending missions are checked against a real replay."""
    ledger, out = _institution(tmp_path)
    bundle, bad = str(tmp_path / "b.tar.gz"), str(tmp_path / "bad.tar.gz")
    export_bundle(ledger, out, bundle, identity={"name": "x"})
    import hashlib
    with tarfile.open(bundle, "r:gz") as t:
        manifest = json.loads(t.extractfile("manifest.json").read())
        lines = t.extractfile("ledger/ledger.jsonl").read().splitlines(keepends=True)
    forged = b"".join(lines[:-1])                         # drop the last event
    manifest["files"]["ledger/ledger.jsonl"] = {"sha256": hashlib.sha256(forged).hexdigest(),
                                                "size": len(forged)}

    def swap(m, data):
        if m.name == "ledger/ledger.jsonl":
            return m, forged
        if m.name == "manifest.json":
            return m, json.dumps(manifest).encode()
        return m, data
    _rewrite(bundle, bad, swap)
    verify_bundle(bad)                                    # hashes are self-consistent ...
    with pytest.raises(BundleRefused, match="differ"):    # ... but the replay is not
        import_bundle(bad, str(tmp_path / "d" / "l.jsonl"), str(tmp_path / "d" / "out"))


@pytest.mark.parametrize("name", ["../escape.txt", "/etc/passwd-copy", "state/../../x"])
def test_path_traversal_is_refused(tmp_path, name):
    ledger, out = _institution(tmp_path)
    bundle, bad = str(tmp_path / "b.tar.gz"), str(tmp_path / "bad.tar.gz")
    export_bundle(ledger, out, bundle, identity={"name": "x"})

    def add_evil(m, data):
        if m.name == "manifest.json":
            mani = json.loads(data)
            mani["files"][name] = {"sha256": "0" * 64, "size": 1}
            return m, json.dumps(mani).encode()
        return m, data
    _rewrite(bundle, bad, add_evil)
    # append the hostile member itself
    with tarfile.open(bad, "r:gz") as t:
        members = [(m, t.extractfile(m).read()) for m in t.getmembers()]
    with tarfile.open(bad, "w:gz") as t:
        for m, data in members:
            t.addfile(m, io.BytesIO(data))
        evil = tarfile.TarInfo(name)
        evil.size = 1
        t.addfile(evil, io.BytesIO(b"x"))
    with pytest.raises(BundleRefused, match="unsafe"):
        verify_bundle(bad)
    with pytest.raises(BundleRefused):
        import_bundle(bad, str(tmp_path / "d" / "l.jsonl"), str(tmp_path / "d" / "out"))
    assert not (tmp_path / "escape.txt").exists()


def test_symlink_member_is_refused(tmp_path):
    ledger, out = _institution(tmp_path)
    bundle, bad = str(tmp_path / "b.tar.gz"), str(tmp_path / "bad.tar.gz")
    export_bundle(ledger, out, bundle, identity={"name": "x"})
    with tarfile.open(bundle, "r:gz") as t:
        members = [(m, t.extractfile(m).read()) for m in t.getmembers()]
    with tarfile.open(bad, "w:gz") as t:
        for m, data in members:
            t.addfile(m, io.BytesIO(data))
        link = tarfile.TarInfo("state/link")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        t.addfile(link)
    with pytest.raises(BundleRefused, match="non-regular"):
        verify_bundle(bad)


@pytest.mark.uat_eval("EVAL-EGRESS-001")
def test_secrets_are_never_bundled(tmp_path):
    ledger, out = _institution(tmp_path)
    (tmp_path / "a" / "out" / ".env").write_text("ANTHROPIC_API_KEY=x")
    with pytest.raises(BundleRefused, match="secret"):
        export_bundle(ledger, out, str(tmp_path / "b.tar.gz"), identity={"name": "x"})


def test_cli_round_trip(tmp_path, capsys):
    ledger, out = _institution(tmp_path)
    bundle = str(tmp_path / "b.tar.gz")
    assert main(["export", bundle, "--db", ledger, "--out", out]) == 0
    assert main(["verify", bundle]) == 0
    assert main(["import", bundle, "--db", str(tmp_path / "c" / "l.jsonl"),
                 "--out", str(tmp_path / "c" / "out")]) == 0
    assert UATStore(str(tmp_path / "c" / "l.jsonl")).execute("status", {}) == \
        UATStore(ledger).execute("status", {})
