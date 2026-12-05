"""The pipeline store: state file, short lock, records with hashes, journal.

Everything lives under ``<workdir>/intermediate_files/pipeline/`` except the
lock files, which live in ``lock_dir()`` outside the review folder:
``workdir.py publish`` copies and then deletes the whole folder, so a lock
inside it would be copied, hashed and (on Windows) block the delete.

A record is the only proof that a unit of work finished. It holds the sha256
of every input and output file; ``is_current`` is True only while every one of
those files still has the recorded bytes ("missing" counts as a hash, so a
recorded-absent file must stay absent).

No subprocess and no stage knowledge here. Standard library only (plus the
standard-library ``cache_root`` from the philosophy-research scripts); no
environment is read at import time (``lock_dir`` resolves the root per call).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

# The one owner of the cache root (PHILLIT_CACHE_DIR, else ~/.cache/phillit).
_research = str(Path(__file__).resolve().parent.parent.parent / "philosophy-research" / "scripts")
sys.path.insert(0, _research)
from cache_root import cache_root  # noqa: E402

sys.path.remove(_research)

PIPELINE_DIR = "intermediate_files/pipeline"

# Test hook: when set, lock_dir() returns this directory instead of the one
# under the cache root (tests/conftest.py points it at tmp_path).
LOCK_DIR: Path | None = None

MISSING = "missing"

_UNIT_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_POLL = 0.05


class StoreError(Exception):
    """The store's files are unreadable, a name is invalid, or a lock timed out."""


def lock_dir() -> Path:
    """Directory for the pipeline's lock files, created on use."""
    d = LOCK_DIR if LOCK_DIR is not None else cache_root() / "pipeline-locks"
    d.mkdir(parents=True, exist_ok=True)
    return d


def lock_key(workdir: Path) -> str:
    """The lock-file stem for a review folder: sha256 of its resolved path."""
    return hashlib.sha256(str(Path(workdir).resolve()).encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    """Hex sha256 of a regular file's bytes; "missing" when there is none."""
    path = Path(path)
    if not path.is_file():
        return MISSING
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest(workdir: Path, rel_paths: Iterable[str]) -> dict[str, str]:
    """Map each workdir-relative path to its sha256_file."""
    workdir = Path(workdir)
    return {rel: sha256_file(workdir / rel) for rel in rel_paths}


def _atomic_write_json(path: Path, obj) -> None:
    """Write JSON to a temp file in the same directory, then os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def loads_json(text: str):
    """Parse JSON text that an agent may have written: the one owner of that
    parse (PL-94). ``strict=False`` admits a raw control character, such as a
    paragraph break, inside a string; it decodes to the same character an
    escape gives, so every check after the parse sees what it would see with
    an escaped newline. Machine-written JSON (``json.dumps``) never holds one,
    so this reads it unchanged."""
    return json.loads(text, strict=False)


def _read_json_object(path: Path, what: str) -> dict | None:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        obj = json.loads(text)
    except ValueError as exc:
        raise StoreError(f"{what} is not valid JSON: {path.as_posix()}: {exc}") from exc
    if not isinstance(obj, dict):
        raise StoreError(f"{what} is not a JSON object: {path.as_posix()}")
    return obj


@contextlib.contextmanager
def _exclusive_lock(lock_path: Path, timeout: float) -> Iterator[None]:
    """Hold an exclusive OS lock on lock_path; StoreError after timeout seconds."""
    fh = open(lock_path, "a+b")
    try:
        deadline = time.monotonic() + timeout
        if sys.platform == "win32":
            import msvcrt

            while True:
                fh.seek(0)
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise StoreError(f"lock timeout: {lock_path.as_posix()}") from None
                    time.sleep(_POLL)
            try:
                yield
            finally:
                fh.seek(0)
                with contextlib.suppress(OSError):
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            while True:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise StoreError(f"lock timeout: {lock_path.as_posix()}") from None
                    time.sleep(_POLL)
            try:
                yield
            finally:
                with contextlib.suppress(OSError):
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    finally:
        fh.close()


class Store:
    """State, records and journal of one review folder."""

    def __init__(self, workdir: Path):
        self.workdir = Path(workdir)
        self.root = self.workdir / PIPELINE_DIR

    # --- paths ---------------------------------------------------------------

    @property
    def state_path(self) -> Path:
        return self.root / "state.json"

    @property
    def journal_path(self) -> Path:
        return self.root / "journal.jsonl"

    def record_path(self, unit: str) -> Path:
        if not isinstance(unit, str) or not _UNIT_RE.match(unit):
            raise StoreError(f"invalid unit name: {unit!r}")
        return self.root / "records" / f"{unit}.json"

    # --- lock ----------------------------------------------------------------

    def state_lock(self, timeout: float = 30.0):
        """Exclusive cross-process lock on lock_dir()/<key>.state.lock."""
        return _exclusive_lock(lock_dir() / f"{lock_key(self.workdir)}.state.lock", timeout)

    # --- state ---------------------------------------------------------------

    def load_state(self) -> dict:
        obj = _read_json_object(self.state_path, "state file")
        return {} if obj is None else obj

    def save_state(self, state: dict) -> None:
        _atomic_write_json(self.state_path, state)

    # --- records -------------------------------------------------------------

    def write_record(self, unit: str, *, inputs: dict[str, str],
                     outputs: dict[str, str], result: dict) -> None:
        path = self.record_path(unit)
        _atomic_write_json(path, {
            "unit": unit,
            "inputs": dict(inputs),
            "outputs": dict(outputs),
            "result": result,
            "at": _utc_now(),
        })

    def read_record(self, unit: str) -> dict | None:
        """The record, or None when absent; StoreError when unreadable."""
        return _read_json_object(self.record_path(unit), "record")

    def drop_record(self, unit: str) -> None:
        with contextlib.suppress(FileNotFoundError):
            self.record_path(unit).unlink()

    def is_current(self, unit: str) -> bool:
        """A record exists AND every recorded hash still matches the disk."""
        try:
            rec = self.read_record(unit)
        except StoreError:
            return False
        if rec is None:
            return False
        for key in ("inputs", "outputs"):
            hashes = rec.get(key)
            if not isinstance(hashes, dict):
                return False
            for rel, digest in hashes.items():
                if sha256_file(self.workdir / rel) != digest:
                    return False
        return True

    # --- journal -------------------------------------------------------------

    def journal(self, event: str, **fields) -> None:
        """Append one JSON line with "event" and a UTC "at"."""
        entry = {"event": event, **fields}
        entry["at"] = _utc_now()
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.journal_path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(line)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
