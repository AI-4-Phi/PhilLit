"""Tests for pipeline_worker.py: the detached worker, its OS lock, restarts."""

import contextlib
import os
import signal
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parent.parent / "skills" / "literature-review" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import pipeline_store as ps  # noqa: E402
import pipeline_worker as pw  # noqa: E402

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process semantics")

HELPER = textwrap.dedent('''\
    """Test worker: take the worker lock, record pid and sid, sleep until a stop file."""
    import os, sys, time
    from pathlib import Path
    sys.path.insert(0, {scripts!r})
    import pipeline_store
    import pipeline_worker
    pipeline_store.LOCK_DIR = Path(os.environ["PIPELINE_TEST_LOCK_DIR"])
    workdir, spawns, stop = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    with open(spawns, "a", encoding="utf-8") as fh:
        fh.write(f"{{os.getpid()}} {{os.getsid(0)}}\\n")
    with pipeline_worker.hold_worker_lock(workdir):
        while not stop.exists():
            time.sleep(0.02)
''')


def _spawned(spawns: Path) -> list[tuple[int, int]]:
    if not spawns.exists():
        return []
    rows = [line.split() for line in spawns.read_text(encoding="utf-8").splitlines() if line]
    return [(int(pid), int(sid)) for pid, sid in rows]


@pytest.fixture
def workdir(tmp_path):
    w = tmp_path / "review"
    w.mkdir()
    return w


@pytest.fixture
def store(workdir):
    return ps.Store(workdir)


@pytest.fixture
def worker(tmp_path, workdir):
    """argv/env for the helper worker; kills every spawned child at teardown."""
    script = tmp_path / "helper_worker.py"
    script.write_text(HELPER.format(scripts=str(SCRIPTS)), encoding="utf-8")
    spawns = tmp_path / "spawns.txt"
    stop = tmp_path / "stop"
    env = {**os.environ, "PIPELINE_TEST_LOCK_DIR": str(ps.lock_dir())}
    argv = [sys.executable, str(script), str(workdir), str(spawns), str(stop)]

    class W:
        pass

    w = W()
    w.argv, w.env, w.spawns, w.stop, w.cwd = argv, env, spawns, stop, tmp_path
    yield w
    stop.touch()
    for pid, _sid in _spawned(spawns):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(pid, signal.SIGKILL)
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGKILL)
    for pid, _sid in _spawned(spawns):
        with contextlib.suppress(ChildProcessError, OSError):
            os.waitpid(pid, 0)


def _ensure(w, workdir, store, **kw):
    return pw.ensure_worker(workdir, w.argv, cwd=w.cwd, store=store, env=w.env, **kw)


def _stop_and_wait(w, workdir):
    w.stop.touch()
    assert pw.wait_for(lambda: not pw.worker_running(workdir), timeout=15, poll=0.05)
    w.stop.unlink()


# --- lock basics (in-process) ---------------------------------------------------


def test_worker_lock_path_is_outside_workdir(workdir):
    p = pw.worker_lock_path(workdir)
    assert p.parent == ps.lock_dir()
    assert p.name == f"{ps.lock_key(workdir)}.worker.lock"


def test_lock_free_when_nobody_holds_it(workdir):
    assert pw.worker_running(workdir) is False


def test_hold_worker_lock_marks_running_and_excludes_a_second_holder(workdir):
    with pw.hold_worker_lock(workdir):
        assert pw.worker_running(workdir) is True
        with pytest.raises(pw.AlreadyRunning):
            with pw.hold_worker_lock(workdir):
                pass
    assert pw.worker_running(workdir) is False


def test_probe_does_not_take_the_lock_from_a_later_holder(workdir):
    assert pw.worker_running(workdir) is False
    with pw.hold_worker_lock(workdir):
        pass


# --- wait_for -----------------------------------------------------------------


def test_wait_for_times_out_false():
    t0 = time.monotonic()
    assert pw.wait_for(lambda: False, timeout=0.3, poll=0.05) is False
    assert time.monotonic() - t0 >= 0.3


def test_wait_for_true_when_predicate_turns_true():
    t0 = time.monotonic()
    assert pw.wait_for(lambda: time.monotonic() - t0 > 0.2, timeout=5, poll=0.05) is True
    assert time.monotonic() - t0 < 4


# --- spawning -----------------------------------------------------------------


@posix_only
def test_started_then_running_then_lock_free_after_exit(worker, workdir, store):
    assert _ensure(worker, workdir, store) == "started"
    assert pw.worker_running(workdir) is True
    assert _ensure(worker, workdir, store) == "running"
    assert len(_spawned(worker.spawns)) == 1
    worker.stop.touch()
    assert pw.wait_for(lambda: not pw.worker_running(workdir), timeout=15, poll=0.05)


@posix_only
def test_kill_9_frees_the_lock_without_cleanup(worker, workdir, store):
    assert _ensure(worker, workdir, store) == "started"
    [(pid, _sid)] = _spawned(worker.spawns)
    os.kill(pid, signal.SIGKILL)
    assert pw.wait_for(lambda: not pw.worker_running(workdir), timeout=15, poll=0.05)


@posix_only
def test_worker_runs_in_its_own_session(worker, workdir, store):
    assert _ensure(worker, workdir, store) == "started"
    [(pid, sid)] = _spawned(worker.spawns)
    assert sid == pid
    assert sid != os.getsid(0)


@posix_only
def test_log_path_receives_child_output(worker, workdir, store, tmp_path):
    log = tmp_path / "logs" / "worker.log"
    argv = [sys.executable, "-c", "import sys; print('hello-out'); print('hello-err', file=sys.stderr)"]
    pw.ensure_worker(workdir, argv, cwd=tmp_path, store=store, env=worker.env, log_path=log)
    assert pw.wait_for(lambda: log.exists() and "hello-err" in log.read_text(encoding="utf-8"),
                       timeout=15, poll=0.05)
    text = log.read_text(encoding="utf-8")
    assert "hello-out" in text and "hello-err" in text


@posix_only
def test_child_that_fails_before_locking_is_failed(workdir, store, tmp_path, worker):
    argv = [sys.executable, "-c", "import sys; sys.exit(3)"]
    t0 = time.monotonic()
    assert pw.ensure_worker(workdir, argv, cwd=tmp_path, store=store, env=worker.env) == "failed"
    assert time.monotonic() - t0 < 10


@posix_only
def test_child_that_exits_cleanly_before_being_seen_is_started(workdir, store, tmp_path, worker):
    argv = [sys.executable, "-c", "pass"]
    assert pw.ensure_worker(workdir, argv, cwd=tmp_path, store=store, env=worker.env) == "started"


@posix_only
def test_eight_concurrent_callers_spawn_exactly_one_child(worker, workdir):
    n = 8
    barrier = threading.Barrier(n)
    results, errors = [], []

    def call():
        try:
            barrier.wait()
            results.append(_ensure(worker, workdir, ps.Store(workdir)))
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=call) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert not errors
    assert sorted(results) == ["running"] * 7 + ["started"]
    assert len(_spawned(worker.spawns)) == 1


@posix_only
def test_restart_counter_and_exhaustion(worker, workdir, store):
    store.save_state({"worker_active": True})
    for i in range(1, pw.MAX_RESTARTS + 1):
        assert _ensure(worker, workdir, store) == "started"
        assert store.load_state()["worker_restarts"] == i
        _stop_and_wait(worker, workdir)
    before = store.state_path.read_bytes()
    assert _ensure(worker, workdir, store) == "exhausted"
    assert store.state_path.read_bytes() == before
    assert len(_spawned(worker.spawns)) == pw.MAX_RESTARTS
    assert pw.worker_running(workdir) is False


@posix_only
def test_no_restart_counted_when_no_run_was_active(worker, workdir, store):
    store.save_state({"worker_active": False})
    assert _ensure(worker, workdir, store) == "started"
    assert store.load_state().get("worker_restarts", 0) == 0
    _stop_and_wait(worker, workdir)
