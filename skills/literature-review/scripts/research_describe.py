"""Describe's contract: the content id of a work description, and which works
need one (PL-43 Part 2).

Describe is an agent step that writes the short, shared description of a work
(its core argument, and for a web work the fills and the span). The agent never
names a citekey: it names a CONTENT ID, an exact lookup into code-written
inputs. This module owns that id and the one predicate that decides whether a
work needs a description.

**The work dict.** A "work" is a record of Merge's `works.json`:
`{key, content_id, members, pick, outcome, detail, entry_type, fields,
field_sources, abstract, abstract_sha256, abstract_source, capture_sha256, web,
raw, source_id, disagreements, dedupe_events}`. The keys read:

* `fields` -- the work's bib fields (`title`, `year`, `author`, `editor`, `url`),
  as `bib_build` wrote them.
* `web` -- `None` for a non-web work; for a web work `{"url", "capture_path",
  "meta", "missing"}`. `missing` lists the field names the capture metadata
  lacks, which Describe may fill (a non-web work has none: its fillable fields
  are `[]`). The capture itself is not in the record: a caller passes
  `load_capture(capture_path) -> dict | None` (the review folder's loader).
* `abstract_sha256` -- the sha256 of the abstract's text, or `None`.
* `capture_sha256` -- the sha256 of a web work's capture text, or `None`.

Anything else on the dict (key, an earlier `content_id`, members, raws, field
sources) is ignored, so a rename or a moved file never changes an id. A web
work fails CLOSED: with no loader, a loader that returns None or raises, or a
capture `web_evidence.capture_provenance` refuses, it has no basis.

**The content id** is the full sha256 hex of the canonical JSON (sorted keys,
compact separators, `ensure_ascii=False`, UTF-8 bytes) of

    {"contract": DESCRIBE_CONTRACT,
     "work": {"title_key", "year", "surname_key", "url"},
     "basis": {"kind": "abstract" | "capture", "sha256"},
     "fillable": sorted web["missing"] (a web work), else []}

The work part holds rename-independent identity only: a preprint and its
published version with one abstract, or two mirrors serving one page, differ in
year or url and so get two ids. `title_key` and the surname key come from
`bib_identity` (`title_key`; `title_key` of `first_author_surname`, the pair
`fallback_key` builds), never a local rule. `ids_unique` refuses a digest shared
by two payloads that differ.

`DESCRIBE_CONTRACT` is bumped by any change to the describer agent's prompt or
its brief (a test pins both files' hash to it, so a prompt fix re-describes
every work).

Imports are light (no network module).
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_HOOKS = _HERE.parent.parent.parent / "hooks"
for _p in (str(_HERE), str(_HOOKS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from bib_identity import first_author_surname  # noqa: E402
from bib_identity import title_key as _title_key  # noqa: E402
from bib_identity import year_key as _year_key  # noqa: E402
from web_evidence import capture_provenance  # noqa: E402

DESCRIBE_CONTRACT = 1

# Written by code as a work's description when it has none to give. Plain text:
# one line, no braces, backslashes, pipes or percent signs (the bib step writes
# it into a `note`).
NO_TEXT_WORK_PART = (
    "No abstract or usable page text was available for this work, so its "
    "argument is not described."
)
NO_ARGUMENT_WORK_PART = (
    "The available text does not state the work's argument."
)


Loader = Callable[[str], "dict | None"]


def _is_web(work: dict) -> bool:
    return work.get("web") is not None


def _loaded_capture(work: dict, load_capture: Loader | None) -> dict | None:
    """The web work's capture dict, or None (fail closed)."""
    if load_capture is None:
        return None
    path = work["web"].get("capture_path")
    if not path:
        return None
    try:
        capture = load_capture(path)
    except Exception:
        return None
    return capture if isinstance(capture, dict) else None


def description_basis(work: dict, *, load_capture: Loader | None = None
                      ) -> tuple[str, str] | None:
    """`(kind, sha256)` of the text Describe reads, or None when the work has
    none. A web work's basis is its capture (`capture_sha256`), and only when
    the loaded capture passes `web_evidence.capture_provenance` (a verbatim
    fetcher, a 2xx scripted fetch); any other work's is its abstract."""
    if _is_web(work):
        digest = work.get("capture_sha256")
        capture = _loaded_capture(work, load_capture) if digest else None
        if capture is None or capture_provenance(capture) is not None:
            return None
        return ("capture", digest)
    digest = work.get("abstract_sha256")
    return ("abstract", digest) if digest else None


def needs_description(work: dict, kept_by: set[int], *,
                      load_capture: Loader | None = None) -> bool:
    """True when some domain kept the work and it has a usable basis. The one
    predicate `needed` and `build_shared_bib` both ask."""
    return bool(kept_by) and description_basis(
        work, load_capture=load_capture) is not None


def work_part(work: dict) -> dict:
    """The rename-independent identity of a work: `title_key`, `year`
    (`year_key`), `surname_key` (`title_key` of the first author's surname)
    and `url` (the web URL, else the `url` field). The content id's work part,
    and the core of Merge's key identity."""
    fields = work.get("fields") or {}
    year = fields.get("year")
    url = (work["web"].get("url") if _is_web(work)
           else fields.get("url"))
    return {
        "title_key": _title_key(fields.get("title") or ""),
        "year": _year_key(year) if year else "",
        "surname_key": _title_key(
            first_author_surname(fields.get("author"), fields.get("editor"))),
        "url": url or "",
    }


def _payload(work: dict, load_capture: Loader | None = None) -> dict:
    basis = description_basis(work, load_capture=load_capture)
    if basis is None:
        raise ValueError("a work without a description basis has no content id")
    fillable = (work["web"].get("missing") or []) if _is_web(work) else []
    return {
        "contract": DESCRIBE_CONTRACT,
        "work": work_part(work),
        "basis": {"kind": basis[0], "sha256": basis[1]},
        "fillable": sorted(fillable),
    }


def _canonical(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def _digest(payload: dict) -> str:
    return hashlib.sha256(_canonical(payload)).hexdigest()


def content_id(work: dict, *, load_capture: Loader | None = None) -> str:
    """The work's content id (full hex). Raises ValueError for a work with no
    description basis: ask `needs_description` first."""
    return _digest(_payload(work, load_capture))


def ids_unique(works, *, load_capture: Loader | None = None) -> list[str]:
    """Errors for a digest shared by two works whose payloads differ (a sha256
    collision, or a payload the digest does not separate). Works without a
    basis have no id and are skipped; equal payloads share an id by design."""
    seen: dict[str, bytes] = {}
    errors: list[str] = []
    for work in works:
        if description_basis(work, load_capture=load_capture) is None:
            continue
        payload = _payload(work, load_capture)
        digest, raw = _digest(payload), _canonical(payload)
        if digest in seen and seen[digest] != raw:
            errors.append(f"content id {digest} is shared by two different works")
        seen.setdefault(digest, raw)
    return errors
