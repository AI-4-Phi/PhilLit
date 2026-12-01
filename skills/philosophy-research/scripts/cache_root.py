"""The one owner of PhilLit's cache folder: ``cache_root()``.

Every folder PhilLit keeps outside a review (pipeline locks and review
pointers, the search cache, the rate-limit locks, the PDF index) lives under
this root. ``PHILLIT_CACHE_DIR`` names it; unset or empty, it is
``~/.cache/phillit``, per user, because a world-shared temp folder breaks
multi-user hosts and invites name-squatting.

A host whose home folder is read-only (phillit-service runs every Bash call
in a sandbox where only the workspace is writable) sets the variable in the
session environment, so that every process of a review resolves the same
folder: a split lock folder would let two pipeline workers run at once.

A relative value is ignored (the default holds): it would name a different
folder from each working folder, and so split the locks. ``pipeline.py start``
refuses one, so the mistake shows. Read per call, never at import: ``main()``
loads ``.env`` after the imports. Standard library only.
"""

from __future__ import annotations

import os
from pathlib import Path

ENV_VAR = "PHILLIT_CACHE_DIR"


def configured_root() -> Path | None:
    """``$PHILLIT_CACHE_DIR`` as given (``~`` expanded), or None when unset or
    blank. May be relative: ``cache_root`` ignores that, ``start`` refuses it."""
    raw = os.environ.get(ENV_VAR, "").strip()
    return Path(raw).expanduser() if raw else None


def cache_root() -> Path:
    """The cache root: ``$PHILLIT_CACHE_DIR`` if set to an absolute path, else
    ``~/.cache/phillit``. Not created here; each user creates its subfolder."""
    given = configured_root()
    if given is not None and given.is_absolute():
        return given
    return Path.home() / ".cache" / "phillit"
