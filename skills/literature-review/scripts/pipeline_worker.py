"""The detached pipeline worker: its OS file lock, its start, its restarts.

One worker process per review folder runs the deterministic stages. It holds
an exclusive OS file lock (``lock_dir()/<key>.worker.lock``) for its whole
lifetime, and the operating system drops that lock when the process ends, by
any exit including ``kill -9``. So there is no pid file, no heartbeat and no
takeover logic: "a worker is running" means exactly "someone holds the lock".
The lock lives outside the review folder for the reason given in
``pipeline_store`` (``publish`` copies and deletes the folder).

``ensure_worker`` runs under the store's state lock, so two callers at once
start one worker and count one start. It counts a restart whenever it spawns
while the state says a worker run was in progress (``worker_active``, which
the worker itself sets and clears) and refuses to spawn past
``MAX_RESTARTS``.

Lock order for the worker: take the worker lock first, the state lock
second. ``ensure_worker`` holds the state lock while it waits for the child
to take the worker lock, so a child that wanted the state lock first would
stall the start for the whole wait.

Standard library only; no environment is read at import time.
"""

from __future__ import annotations

import contextlib
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Iterator

import pipeline_store

MAX_RESTARTS = 3

# How long ensure_worker waits for the spawned child to take the lock.
SPAWN_WAIT = 15.0
# How long hold_worker_lock retries before AlreadyRunning: a worker_running
# probe holds the lock for an instant, and must not make a starting worker
# give up.
ACQUIRE_GRACE = 1.0
_POLL = 0.05

# Spawned children this process still owns. Keeping the Popen objects alive
# stops Popen.__del__ from warning that a (deliberately detached) child is
# still running; finished ones are reaped on the next spawn.
_CHILDREN: list[subprocess.Popen] = []


class AlreadyRunning(Exception):
    """Another process holds the worker lock of this review folder."""


def worker_lock_path(workdir: Path) -> Path:
    """The worker's lock file: lock_dir()/<lock_key>.worker.lock."""
    return pipeline_store.lock_dir() / f"{pipeline_store.lock_key(Path(workdir))}.worker.lock"


def _try_lock(path: Path):
    """Take an exclusive non-blocking lock on path; the open handle, or None."""
    fh = open(path, "a+b")
    try:
        if sys.platform == "win32":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def _unlock(fh) -> None:
    try:
        if sys.platform == "win32":
            import msvcrt

            fh.seek(0)
            with contextlib.suppress(OSError):
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            with contextlib.suppress(OSError):
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    finally:
        fh.close()


def worker_running(workdir: Path) -> bool:
    """True iff another holder has the worker lock (probe, then release)."""
    fh = _try_lock(worker_lock_path(workdir))
    if fh is None:
        return True
    _unlock(fh)
    return False


@contextlib.contextmanager
def hold_worker_lock(workdir: Path) -> Iterator[None]:
    """Hold the worker lock for the block; AlreadyRunning if another holds it."""
    path = worker_lock_path(workdir)
    deadline = time.monotonic() + ACQUIRE_GRACE
    while True:
        fh = _try_lock(path)
        if fh is not None:
            break
        if time.monotonic() >= deadline:
            raise AlreadyRunning(f"worker lock held: {path.as_posix()}")
        time.sleep(_POLL)
    try:
        yield
    finally:
        _unlock(fh)


def wait_for(predicate: Callable[[], bool], timeout: float = 120.0,
             poll: float = 1.0) -> bool:
    """Poll predicate until it is true (True) or timeout seconds pass (False)."""
    deadline = time.monotonic() + timeout
    while True:
        if predicate():
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(poll, remaining))


def _spawn(argv: list[str], *, cwd: Path, env: dict | None,
           log_path: Path | None) -> subprocess.Popen:
    """Start argv detached from the caller's session and console."""
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
    else:
        kwargs["start_new_session"] = True
    log = None
    if log_path is not None:
        log_path = Path(log_path)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log = open(log_path, "ab")
    try:
        out = log if log is not None else subprocess.DEVNULL
        proc = subprocess.Popen(
            list(argv), cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
            stdout=out, stderr=out, close_fds=True, **kwargs,
        )
    finally:
        if log is not None:
            log.close()
    _CHILDREN[:] = [p for p in _CHILDREN if p.poll() is None]
    _CHILDREN.append(proc)
    return proc


def ensure_worker(workdir: Path, argv: list[str], *, cwd: Path, store,
                  env: dict | None = None, log_path: Path | None = None,
                  may_spawn: Callable[[dict], bool] | None = None) -> str:
    """Make sure one worker runs for workdir.

    Returns "running" (one already holds the lock), "started" (spawned and
    seen holding the lock, or exited with status 0 before it was seen: a
    worker with nothing to do finishes within one poll), "failed" (the child
    exited nonzero, or did not take the lock within SPAWN_WAIT seconds),
    "exhausted" (a restart is due and MAX_RESTARTS were already used; nothing
    is spawned and the state is not changed) or "refused" (``may_spawn``,
    asked with the state read under the state lock, said no; nothing is
    spawned, no log is opened and the state is not changed).

    The restart count is saved before the spawn, so a crash between the two
    cannot lose a restart.
    """
    workdir = Path(workdir)
    with store.state_lock():
        if worker_running(workdir):
            return "running"
        state = store.load_state()
        if may_spawn is not None and not may_spawn(state):
            return "refused"
        if state.get("worker_active") is True:
            restarts = int(state.get("worker_restarts", 0) or 0) + 1
            if restarts > MAX_RESTARTS:
                return "exhausted"
            state["worker_restarts"] = restarts
            store.save_state(state)
        proc = _spawn(argv, cwd=cwd, env=env, log_path=log_path)
        deadline = time.monotonic() + SPAWN_WAIT
        while True:
            if worker_running(workdir):
                return "started"
            rc = proc.poll()
            if rc is not None:
                # Exited before a probe saw it holding the lock: status 0
                # means it ran (or had nothing to do) and finished.
                return "started" if rc == 0 else "failed"
            if time.monotonic() >= deadline:
                return "failed"
            time.sleep(_POLL)
