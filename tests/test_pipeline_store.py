"""Tests for pipeline_store.py: state file, short lock, records, journal."""

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parent.parent / "skills" / "literature-review" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import pipeline_store as ps  # noqa: E402


@pytest.fixture
def workdir(tmp_path):
    w = tmp_path / "review"
    w.mkdir()
    return w


@pytest.fixture
def store(workdir):
    return ps.Store(workdir)


def _pipeline(workdir):
    return workdir / ps.PIPELINE_DIR


# --- hashing -----------------------------------------------------------------

def test_sha256_file_hashes_bytes_and_reports_missing(tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(b"abc")
    assert ps.sha256_file(f) == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )
    assert ps.sha256_file(tmp_path / "nope.txt") == "missing"


def test_manifest_maps_relative_paths_to_hashes(workdir):
    (workdir / "sub").mkdir()
    (workdir / "sub" / "x.md").write_text("x", encoding="utf-8")
    m = ps.manifest(workdir, ["sub/x.md", "gone.bib"])
    assert m == {"sub/x.md": ps.sha256_file(workdir / "sub" / "x.md"), "gone.bib": "missing"}


# --- state -------------------------------------------------------------------

def test_load_state_is_empty_when_absent(store):
    assert store.load_state() == {}


def test_state_round_trips(store, workdir):
    state = {"run_id": "r1", "cursor": "plan", "counters": {"restarts": 0}, "t": "é"}
    store.save_state(state)
    assert store.load_state() == state
    assert (_pipeline(workdir) / "state.json").is_file()


def test_save_state_leaves_no_temp_file(store, workdir):
    store.save_state({"a": 1})
    store.save_state({"a": 2})
    assert sorted(p.name for p in _pipeline(workdir).iterdir()) == ["state.json"]


def test_crash_during_save_never_replaces_state(store, workdir, monkeypatch):
    store.save_state({"a": 1})

    def boom(obj, fh, **kw):
        fh.write('{"a": 2, "partial')
        raise OSError("disk full")

    monkeypatch.setattr(ps.json, "dump", boom)
    with pytest.raises(OSError):
        store.save_state({"a": 2})
    monkeypatch.undo()
    assert store.load_state() == {"a": 1}
    assert sorted(p.name for p in _pipeline(workdir).iterdir()) == ["state.json"]


def test_leftover_partial_temp_file_is_ignored(store, workdir):
    store.save_state({"a": 1})
    (_pipeline(workdir) / ".state.json.tmp-crashed").write_text('{"a": 9', encoding="utf-8")
    assert store.load_state() == {"a": 1}


def test_load_state_raises_store_error_on_garbage(store, workdir):
    _pipeline(workdir).mkdir(parents=True)
    (_pipeline(workdir) / "state.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ps.StoreError):
        store.load_state()


def test_load_state_raises_store_error_on_non_object(store, workdir):
    _pipeline(workdir).mkdir(parents=True)
    (_pipeline(workdir) / "state.json").write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ps.StoreError):
        store.load_state()


# --- records -----------------------------------------------------------------

def _make_files(workdir):
    (workdir / "in.md").write_text("input", encoding="utf-8")
    (workdir / "out.bib").write_text("output", encoding="utf-8")
    return ps.manifest(workdir, ["in.md"]), ps.manifest(workdir, ["out.bib"])


def test_record_round_trip_and_drop(store, workdir):
    inputs, outputs = _make_files(workdir)
    store.write_record("research-1", inputs=inputs, outputs=outputs, result={"ok": True})
    rec = store.read_record("research-1")
    assert rec["inputs"] == inputs and rec["outputs"] == outputs
    assert rec["result"] == {"ok": True}
    store.drop_record("research-1")
    assert store.read_record("research-1") is None
    store.drop_record("research-1")  # dropping an absent record is fine


def test_is_current_false_without_record(store):
    assert store.is_current("plan") is False


def test_is_current_true_when_nothing_changed(store, workdir):
    inputs, outputs = _make_files(workdir)
    store.write_record("check", inputs=inputs, outputs=outputs, result={})
    assert store.is_current("check") is True


def test_is_current_false_after_input_bytes_change(store, workdir):
    inputs, outputs = _make_files(workdir)
    store.write_record("check", inputs=inputs, outputs=outputs, result={})
    (workdir / "in.md").write_text("input!", encoding="utf-8")
    assert store.is_current("check") is False


def test_is_current_false_after_output_deleted(store, workdir):
    inputs, outputs = _make_files(workdir)
    store.write_record("check", inputs=inputs, outputs=outputs, result={})
    (workdir / "out.bib").unlink()
    assert store.is_current("check") is False


def test_is_current_respects_recorded_missing_input(store, workdir):
    _, outputs = _make_files(workdir)
    inputs = ps.manifest(workdir, ["tier-overrides.md"])
    store.write_record("check", inputs=inputs, outputs=outputs, result={})
    assert store.is_current("check") is True
    (workdir / "tier-overrides.md").write_text("new", encoding="utf-8")
    assert store.is_current("check") is False


def test_is_current_false_on_corrupt_record(store, workdir):
    inputs, outputs = _make_files(workdir)
    store.write_record("check", inputs=inputs, outputs=outputs, result={})
    (_pipeline(workdir) / "records" / "check.json").write_text("{", encoding="utf-8")
    assert store.is_current("check") is False
    with pytest.raises(ps.StoreError):
        store.read_record("check")


def test_write_record_is_atomic(store, workdir, monkeypatch):
    inputs, outputs = _make_files(workdir)
    store.write_record("build", inputs=inputs, outputs=outputs, result={"n": 1})

    def boom(src, dst):
        raise OSError("crash before replace")

    monkeypatch.setattr(ps.os, "replace", boom)
    with pytest.raises(OSError):
        store.write_record("build", inputs=inputs, outputs=outputs, result={"n": 2})
    monkeypatch.undo()
    assert store.read_record("build")["result"] == {"n": 1}
    assert sorted(p.name for p in (_pipeline(workdir) / "records").iterdir()) == ["build.json"]


@pytest.mark.parametrize("bad", ["", "../x", "a/b", "a\\b", ".hidden", "A B"])
def test_unit_names_are_validated(store, bad):
    with pytest.raises(ps.StoreError):
        store.write_record(bad, inputs={}, outputs={}, result={})


# --- journal -----------------------------------------------------------------

def test_journal_appends_json_lines_with_event_and_utc_time(store, workdir):
    store.journal("started", run="r1")
    store.journal("anomaly", detail="café")
    lines = (_pipeline(workdir) / "journal.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    first, second = (json.loads(x) for x in lines)
    assert first["event"] == "started" and first["run"] == "r1"
    assert first["at"].endswith("Z")
    assert second["detail"] == "café"


# --- lock dir ----------------------------------------------------------------

def test_lock_dir_honours_monkeypatched_home(tmp_path, monkeypatch):
    monkeypatch.setattr(ps, "LOCK_DIR", None)
    monkeypatch.delenv("PHILLIT_CACHE_DIR", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    d = ps.lock_dir()
    assert d == home / ".cache" / "phillit" / "pipeline-locks"
    assert d.is_dir()


def test_lock_dir_follows_the_cache_root(tmp_path, monkeypatch):
    """A host whose home is read-only names the root (phillit-service's
    sandbox, where only the workspace is writable)."""
    monkeypatch.setattr(ps, "LOCK_DIR", None)
    monkeypatch.setenv("PHILLIT_CACHE_DIR", str(tmp_path / "root"))
    d = ps.lock_dir()
    assert d == tmp_path / "root" / "pipeline-locks"
    assert d.is_dir()


def test_conftest_redirects_lock_dir_to_tmp_path(tmp_path):
    assert ps.lock_dir().is_relative_to(tmp_path)


def test_lock_key_is_sha256_of_resolved_path(workdir):
    import hashlib

    assert ps.lock_key(workdir) == hashlib.sha256(
        str(workdir.resolve()).encode("utf-8")
    ).hexdigest()


# --- state lock --------------------------------------------------------------

_TRY_LOCK = textwrap.dedent(
    """
    import sys
    from pathlib import Path
    sys.path.insert(0, sys.argv[1])
    import pipeline_store as ps
    ps.LOCK_DIR = Path(sys.argv[3])
    try:
        with ps.Store(Path(sys.argv[2])).state_lock(timeout=float(sys.argv[4])):
            print("acquired")
    except ps.StoreError:
        print("timeout")
    """
)


def _try_lock_in_subprocess(workdir, timeout):
    r = subprocess.run(
        [sys.executable, "-c", _TRY_LOCK, str(SCRIPTS), str(workdir), str(ps.lock_dir()), str(timeout)],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_state_lock_excludes_a_second_holder(store, workdir):
    with store.state_lock():
        assert _try_lock_in_subprocess(workdir, 0.5) == "timeout"
    assert _try_lock_in_subprocess(workdir, 5) == "acquired"


def test_state_lock_file_lives_outside_workdir(store, workdir):
    with store.state_lock():
        pass
    assert (ps.lock_dir() / f"{ps.lock_key(workdir)}.state.lock").exists()
    assert not any(p.suffix == ".lock" for p in workdir.rglob("*"))
