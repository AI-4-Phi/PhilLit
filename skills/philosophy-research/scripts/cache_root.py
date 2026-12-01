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

Read per call, never at import: ``main()`` loads ``.env`` after the imports.
Standard library only.
"""

from __future__ import annotations

import os
from pathlib import Path

ENV_VAR = "PHILLIT_CACHE_DIR"


def cache_root() -> Path:
    """The cache root: ``$PHILLIT_CACHE_DIR`` if set and non-empty, else
    ``~/.cache/phillit``. Not created here; each user creates its subfolder."""
    raw = os.environ.get(ENV_VAR, "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".cache" / "phillit"
