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
by two payloads that differ (Merge calls it and fails on any).

`DESCRIBE_CONTRACT` is bumped by any change to the describer agent's prompt or
its brief (a test pins both files' hash to it, so a prompt fix re-describes
every work).

**Batches** (the deterministic machinery around the describer agent; the
pipeline wires it). `needed` maps the content id of every work that needs a
description to its work. Batch k is registered in state as `{"ids",
"manifest_sha256": null}` and carries `"attempts"` and `"report_failures"`
counts once issued.

* Its manifest `research/describe/batch-<k>.json` (`manifest`, `write_manifest`,
  `issue_manifest`) is written once, from the payloads of ids still needed,
  sorted by id, and never rewritten once issued: a retry reads it back (its
  hash must equal the one saved in state). A file a killed issue left behind
  (no hash in state) is adopted when it has the bytes the work map gives, and
  rewritten otherwise: nothing was issued from it.
* The agent writes `research/describe-<k>.out.json` = `{"version": 1, "batch",
  "manifest_sha256", "works": [{"id", "abstained", "note", "web_span",
  "fill"}]}`; `check_descriptions` / `validate_descriptions` check it against
  the manifest. A `basis_sha256` the agent still writes is tolerated and never
  read (PL-95): `accept` stamps the manifest entry's own. Report-level errors (the wrong version, batch or
  hash, an id outside the manifest or listed twice) fail the whole attempt;
  per-work errors (the note, spans, fills, the work's capture no
  longer hashing to the manifest, no description at all) fail only that id.
* `accept` re-hashes the manifest on disk against the hash saved in state (the
  agent-typed hash is only cross-checked) and writes every valid description to
  the content-addressed index `research/describe/index/<id>.json` when absent:
  the first acceptance wins, and the index is the store (`described` reads only
  the index). The batch's out file is transport only.
* **Counters** (`charge_attempt`). Every attempt costs its batch one of
  `MAX_ATTEMPTS` (`attempts`). An attempt whose report fails as a whole (no
  output included) adds one to the batch's `report_failures` and charges no
  id; each invalid description charges its id one
  (`state["describe_id_attempts"]`).
* `plan_batches` decides per call. A live id (needed and not yet described)
  belongs to the highest-numbered batch listing it. A batch with no live id
  neither runs nor blocks. A live id with `MAX_ATTEMPTS` failures blocks. A
  never-issued batch (no manifest hash) is issued only while every one of its
  ids is still needed and in no later batch; otherwise it is abandoned and its
  live ids are rebatched. An exhausted batch (`MAX_ATTEMPTS` attempts) blocks
  its live ids only when every id of it is still needed and it had
  `MAX_ATTEMPTS` whole-report failures (no valid report after two
  attempts); otherwise (an orphan, or a valid report among its attempts) its
  live ids are rebatched. Any other batch with a live id is reissued from its
  manifest. Rebatched and never-batched
  live ids form new batches of `BATCH_SIZE`, sorted by id.

The index, manifest and out files are written by the one worker that holds the
review's lock: "write when absent" is an existence check, then an atomic write.

Imports are light (no network module).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

_HERE = Path(__file__).resolve().parent
_HOOKS = _HERE.parent.parent.parent / "hooks"
for _p in (str(_HERE), str(_HOOKS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from bib_identity import first_author_surname  # noqa: E402
from bib_identity import title_key as _title_key  # noqa: E402
from bib_identity import year_key as _year_key  # noqa: E402
from web_evidence import capture_provenance  # noqa: E402
from pipeline_store import sha256_file  # noqa: E402
from research_bib import RESEARCH_DIR  # noqa: E402
from research_bib import _FILL_KEYS as FILL_KEYS  # noqa: E402
from research_bib import fill_errors, forged_label_errors, text_errors  # noqa: E402
from web_evidence import MAX_SPANS, SPAN_DELIM, span_shape_error  # noqa: E402

DESCRIBE_CONTRACT = 3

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


# ================================================================ batches

BATCH_SIZE = 30
MAX_ATTEMPTS = 2
MANIFEST_VERSION = 1
OUTPUT_VERSION = 1
INDEX_VERSION = 1
DESCRIBE_DIR = f"{RESEARCH_DIR}/describe"

_ID_RE = re.compile(r"^[0-9a-f]{64}$")
_OUT_KEYS = {"version", "batch", "manifest_sha256", "works"}
_DESC_KEYS = {"id", "abstained", "note", "web_span", "fill"}
# `basis_sha256` is tolerated and never read (PL-95): a hand-copied hash failed
# whole annotator domains (PL-93), and the manifest, code-written and bound by
# its own hash, already holds each work's basis, which `accept` stamps.
_DESC_TOLERATED = {"basis_sha256"}


class ManifestError(Exception):
    """A batch manifest that cannot be issued as it is: other bytes than the
    ones written or saved, or a file lost after issue."""


def manifest_rel(k: int) -> str:
    return f"{DESCRIBE_DIR}/batch-{int(k)}.json"


def output_rel(k: int) -> str:
    return f"{RESEARCH_DIR}/describe-{int(k)}.out.json"


def index_rel(cid: str) -> str:
    if not isinstance(cid, str) or not _ID_RE.match(cid):
        raise ValueError(f"not a content id: {cid!r}")
    return f"{DESCRIBE_DIR}/index/{cid}.json"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _dumps(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)
            + "\n").encode("utf-8")


manifest_bytes = _dumps


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ------------------------------------------------------------------ needed


def _works_list(works) -> list[dict]:
    if isinstance(works, dict):
        return list(works.get("works") or [])
    return list(works or [])


def _kept_locals(annotations) -> set[tuple[int, str]]:
    """`(domain, local key)` of every work some domain's annotation keeps."""
    kept: set[tuple[int, str]] = set()
    for m, ann in (annotations or {}).items():
        for w in (ann or {}).get("works") or []:
            if isinstance(w, dict) and w.get("decision") == "keep" \
                    and isinstance(w.get("key"), str):
                kept.add((int(m), w["key"]))
    return kept


def kept_by(work: dict, kept: set[tuple[int, str]]) -> set[int]:
    """The domains whose annotation keeps one of the work's members."""
    return {int(m["domain"]) for m in work.get("members") or []
            if (int(m["domain"]), m["local"]) in kept}


def needed(works, annotations, *, load_capture: Loader | None = None
           ) -> dict[str, dict]:
    """`{content id: work}` of every work of `works.json` (the object or its
    list) that `needs_description`: some domain's annotation (`{M:
    annotations-M object}`, keyed by the slice-local key) keeps one of its
    members, and it has a basis. Two works with equal payloads share an id;
    the first in works order is mapped."""
    kept = _kept_locals(annotations)
    out: dict[str, dict] = {}
    for work in _works_list(works):
        if needs_description(work, kept_by(work, kept), load_capture=load_capture):
            out.setdefault(content_id(work, load_capture=load_capture), work)
    return out


# ------------------------------------------------------------------ plan


@dataclass(frozen=True)
class BatchPlan:
    reissue: list[int]
    new: list[list[str]]
    blocked: list[str]
    blocked_batch: dict[str, int] = field(default_factory=dict)


def batch_of(batches: dict) -> dict[str, int]:
    """Each id's current batch: the highest-numbered batch listing it."""
    owner: dict[str, int] = {}
    for k in sorted(batches, key=int):
        for cid in batches[k].get("ids") or []:
            owner[cid] = int(k)
    return owner


def plan_batches(batches: dict, id_attempts: dict, missing: set, needed: set
                 ) -> BatchPlan:
    """Which batches to (re)issue, which new batches to register and which
    ids block the review (module docstring, Batches). `batches` is
    `state["describe_batches"]` (`{k: {"ids", "manifest_sha256",
    "attempts"}}`), `id_attempts` `state["describe_id_attempts"]`, `missing`
    the ids not in the index, `needed` the ids `needed` gives today."""
    needed, missing = set(needed), set(missing)
    live = needed & missing
    owner = batch_of(batches)
    reissue: list[int] = []
    pool: list[str] = []
    blocked: dict[str, int] = {}
    for k in sorted(batches, key=int):
        kk, b = int(k), batches[k]
        ids = list(b.get("ids") or [])
        mine = [c for c in ids if c in live and owner[c] == kk]
        if not mine:
            continue
        for c in mine:
            if id_attempts.get(c, 0) >= MAX_ATTEMPTS:
                blocked[c] = kk
        rest = [c for c in mine if c not in blocked]
        orphaned = any(c not in needed for c in ids)
        if b.get("manifest_sha256") is None:
            if orphaned or any(owner[c] != kk for c in ids):
                pool += rest
            elif rest:
                reissue.append(kk)
        elif b.get("attempts", 0) >= MAX_ATTEMPTS:
            if not orphaned and b.get("report_failures", 0) >= MAX_ATTEMPTS:
                for c in rest:
                    blocked[c] = kk
            else:
                pool += rest
        elif rest:
            reissue.append(kk)
    pool += [c for c in live if c not in owner]
    pool = sorted(set(pool))
    new = [pool[i:i + BATCH_SIZE] for i in range(0, len(pool), BATCH_SIZE)]
    return BatchPlan(reissue=reissue, new=new, blocked=sorted(blocked),
                     blocked_batch=dict(sorted(blocked.items())))


# ------------------------------------------------------------------ manifests


def _basis_sha(work: dict) -> str | None:
    return work.get("capture_sha256") if _is_web(work) else work.get("abstract_sha256")


def manifest(works_by_id: dict, ids, k: int) -> dict:
    """Batch k's manifest: the payload of each id, sorted by id. Raises
    KeyError for an id the work map lacks (no longer derivable)."""
    entries = []
    for cid in sorted(set(ids)):
        work = works_by_id[cid]
        web = None
        if _is_web(work):
            web = {"url": work["web"].get("url"),
                   "capture_path": work["web"].get("capture_path"),
                   "capture_sha256": work.get("capture_sha256"),
                   "meta": work["web"].get("meta"),
                   "missing": sorted(work["web"].get("missing") or [])}
        entries.append({"id": cid, "entry_type": work.get("entry_type"),
                        "fields": work.get("fields") or {},
                        "abstract": work.get("abstract"),
                        "basis_sha256": _basis_sha(work), "web": web})
    return {"version": MANIFEST_VERSION, "batch": int(k), "works": entries}


def write_manifest(workdir, k: int, obj: dict) -> str:
    """Write batch k's manifest when absent and return its sha256. An
    existing file of equal bytes is adopted; other bytes raise
    ManifestError (a manifest is never rewritten)."""
    path = Path(workdir) / manifest_rel(k)
    data = manifest_bytes(obj)
    if path.exists():
        if path.read_bytes() != data:
            raise ManifestError(f"{manifest_rel(k)} exists with other bytes")
        return sha256_bytes(data)
    _write_atomic(path, data)
    return sha256_bytes(data)


def _read_manifest(workdir, k: int) -> tuple[dict, str] | None:
    path = Path(workdir) / manifest_rel(k)
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    try:
        obj = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ManifestError(f"{manifest_rel(k)} is not JSON") from exc
    if not isinstance(obj, dict) or obj.get("version") != MANIFEST_VERSION \
            or obj.get("batch") != int(k) or not isinstance(obj.get("works"), list):
        raise ManifestError(f"{manifest_rel(k)} is not batch {k}'s manifest")
    return obj, sha256_bytes(data)


def issue_manifest(workdir, k: int, batch: dict, works_by_id: dict
                   ) -> tuple[dict, str]:
    """`(manifest, sha256)` to issue batch k with. A batch whose hash is in
    state is reissued from the file on disk, which must still hash to it (a
    retry never reads the work map). A never-issued batch's manifest is
    built from `works_by_id`: a file a killed issue left behind is adopted
    when its bytes are equal and rewritten when they are not (nothing was
    issued from it, so nothing binds it). Raises ManifestError (and KeyError
    for an id no longer derivable: `plan_batches` abandons such a batch
    first). The caller charges a ManifestError as a whole-report failure."""
    saved = batch.get("manifest_sha256")
    if saved is not None:
        found = _read_manifest(workdir, k)
        if found is None:
            raise ManifestError(f"{manifest_rel(k)} was lost after issue")
        if found[1] != saved:
            raise ManifestError(f"{manifest_rel(k)} changed since issue")
        return found
    obj = manifest(works_by_id, batch.get("ids") or [], k)
    data = manifest_bytes(obj)
    path = Path(workdir) / manifest_rel(k)
    try:
        same = path.read_bytes() == data
    except FileNotFoundError:
        same = False
    if not same:
        _write_atomic(path, data)
    return obj, sha256_bytes(data)


# ------------------------------------------------------------------ validation


def _capture_error(workdir, web: dict) -> str | None:
    rel = web.get("capture_path")
    want = web.get("capture_sha256")
    if not isinstance(rel, str) or not rel or not want:
        return "its capture is not named in the manifest"
    pure = PurePosixPath(rel)
    if pure.is_absolute() or ".." in pure.parts:
        return f"its capture path {rel!r} leaves the review folder"
    if workdir is None or sha256_file(Path(workdir) / rel) != want:
        return f"its capture {rel} no longer hashes to the manifest's capture_sha256"
    return None


def _span_errors(spans, where: str) -> list[str]:
    errs = []
    for s in spans:
        shape = span_shape_error(s)
        if shape:
            errs.append(f"{where}: {shape}")
        errs += text_errors(s, f"{where}: web_span")
    if len(spans) > MAX_SPANS:
        errs.append(f"{where}: at most {MAX_SPANS} web_span entries")
    return errs


def _desc_errors(d: dict, entry: dict, where: str, workdir) -> list[str]:
    errs: list[str] = []
    bad = sorted(set(d) - _DESC_KEYS - _DESC_TOLERATED)
    if bad:
        errs.append(f"{where}: unknown keys: {', '.join(bad)}")
    lacking = sorted(_DESC_KEYS - set(d))
    if lacking:
        errs.append(f"{where}: lacks {', '.join(lacking)}")
    abstained = d.get("abstained")
    if not isinstance(abstained, bool):
        errs.append(f"{where}: abstained is not true or false")
    note = d.get("note")
    if abstained is False:
        if not isinstance(note, str) or not note.strip():
            errs.append(f"{where}: a description that does not abstain has no note")
        else:
            errs += text_errors(note, f"{where}: note")
            errs += [f"{where}: note {e}" for e in forged_label_errors(note)]
    elif note is not None and not isinstance(note, str):
        errs.append(f"{where}: note is not a string or null")
    web = entry.get("web")
    spans = d.get("web_span", [])
    if not isinstance(spans, list) or not all(isinstance(s, str) and s.strip()
                                              for s in spans):
        errs.append(f"{where}: web_span is not a list of non-empty strings")
        spans = []
    fill = d.get("fill", {})
    if not isinstance(fill, dict):
        errs.append(f"{where}: fill is not an object")
        fill = {}
    if abstained is True:
        if spans:
            errs.append(f"{where}: an abstaining description has a web_span")
        if fill:
            errs.append(f"{where}: an abstaining description has a fill")
    if web is None:
        if spans:
            errs.append(f"{where}: web_span on a work that is not a web work")
        if fill:
            errs.append(f"{where}: fill on a work that is not a web work")
        return errs
    if not spans and abstained is False:
        errs.append(f"{where}: a web work's description has no web_span")
    errs += _span_errors(spans, where)
    errs += fill_errors(fill, where)
    fillable = set(web.get("missing") or [])
    for k in fill:
        if k in FILL_KEYS and k not in fillable:
            errs.append(f"{where}: fill {k} is not a missing field of the work "
                        f"(fillable: {', '.join(sorted(fillable)) or 'none'})")
    cap = _capture_error(workdir, web)
    if cap:
        errs.append(f"{where}: {cap}")
    return errs


def check_descriptions(desc, manifest_obj: dict, *, workdir,
                       manifest_sha256: str | None = None
                       ) -> tuple[list[str], dict[str, list[str]]]:
    """`(report errors, {id: errors})` of a describer out file against its
    manifest. A report error fails the whole attempt; an id's errors fail
    that description only. `manifest_sha256` is the hash the description
    must bind (default: the manifest's canonical bytes). `workdir` is the
    review folder each web work's capture is re-hashed in."""
    want_sha = manifest_sha256 or sha256_bytes(manifest_bytes(manifest_obj))
    if not isinstance(desc, dict):
        return ["the describer's output is not a JSON object"], {}
    report: list[str] = []
    unknown = sorted(set(desc) - _OUT_KEYS)
    if unknown:
        report.append(f"unknown top-level keys: {', '.join(unknown)}")
    if desc.get("version") != OUTPUT_VERSION:
        report.append(f"version is not {OUTPUT_VERSION}")
    if desc.get("batch") != manifest_obj.get("batch"):
        report.append(f"batch is not {manifest_obj.get('batch')}")
    if desc.get("manifest_sha256") != want_sha:
        report.append(f"manifest_sha256 is not the issued manifest's ({want_sha})")
    works = desc.get("works")
    if not isinstance(works, list):
        return report + ["works is not a list"], {}
    entries = {e["id"]: e for e in manifest_obj.get("works") or []}
    seen: dict[str, dict] = {}
    for i, d in enumerate(works):
        if not isinstance(d, dict):
            report.append(f"works[{i}] is not an object")
            continue
        cid = d.get("id")
        if not isinstance(cid, str) or cid not in entries:
            report.append(f"works[{i}]: id {cid!r} is not in the manifest")
        elif cid in seen:
            report.append(f"id {cid} is listed twice")
        else:
            seen[cid] = d
    per_id: dict[str, list[str]] = {}
    for cid in sorted(entries):
        if cid not in seen:
            per_id[cid] = [f"id {cid}: no description"]
            continue
        errs = _desc_errors(seen[cid], entries[cid], f"id {cid}", workdir)
        if errs:
            per_id[cid] = errs
    return report, per_id


def validate_descriptions(desc, manifest_obj: dict, *, workdir,
                          manifest_sha256: str | None = None) -> list[str]:
    """Every reason the out file does not fit its manifest, or []."""
    report, per_id = check_descriptions(desc, manifest_obj, workdir=workdir,
                                        manifest_sha256=manifest_sha256)
    return report + [e for cid in sorted(per_id) for e in per_id[cid]]


# ------------------------------------------------------------------ index


@dataclass(frozen=True)
class Acceptance:
    accepted: list[str]
    failed: dict[str, list[str]]
    errors: list[str]


def _read_index(workdir, cid: str) -> dict | None:
    try:
        obj = json.loads((Path(workdir) / index_rel(cid)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(obj, dict) or obj.get("version") != INDEX_VERSION \
            or obj.get("id") != cid or not isinstance(obj.get("abstained"), bool):
        return None
    return obj


def accept(workdir, desc, k: int, attempt: str, *, manifest_sha256: str
           ) -> Acceptance:
    """Accept batch k's out file per work. `manifest_sha256` is the hash
    saved in state: the manifest on disk must still hash to it, else the
    attempt fails as a whole. Every valid description is written to the
    index unless its id is indexed already (the first acceptance wins)."""
    try:
        found = _read_manifest(workdir, k)
    except ManifestError as exc:
        return Acceptance([], {}, [str(exc)])
    if found is None:
        return Acceptance([], {}, [f"{manifest_rel(k)} is missing"])
    man, disk_sha = found
    if disk_sha != manifest_sha256:
        return Acceptance([], {}, [f"{manifest_rel(k)} changed since issue"])
    report, per_id = check_descriptions(desc, man, workdir=workdir,
                                        manifest_sha256=manifest_sha256)
    if report:
        return Acceptance([], {}, report)
    accepted: list[str] = []
    by_id = {d["id"]: d for d in desc["works"]}
    for entry in man["works"]:
        cid = entry["id"]
        if cid in per_id:
            continue
        if _read_index(workdir, cid) is None:
            d = by_id[cid]
            abstained = d["abstained"]
            _write_atomic(Path(workdir) / index_rel(cid), _dumps({
                "version": INDEX_VERSION, "id": cid, "abstained": abstained,
                "note": None if abstained else d["note"].strip(),
                "web_span": [s.strip() for s in d["web_span"]],
                "fill": d["fill"], "basis_sha256": entry["basis_sha256"],
                "batch": int(k), "attempt": attempt,
                "manifest_sha256": manifest_sha256}))
        accepted.append(cid)
    return Acceptance(accepted, per_id, [])


def index_accepted(workdir, desc, k: int, attempt: str, *,
                   manifest_sha256: str) -> list[str]:
    """`accept`, returning the ids accepted (indexed now or before)."""
    return accept(workdir, desc, k, attempt, manifest_sha256=manifest_sha256).accepted


def charge_attempt(batch: dict, id_attempts: dict, acceptance: Acceptance
                   ) -> tuple[dict, dict]:
    """`(batch, id_attempts)` after one attempt: the batch's `attempts` + 1,
    and + 1 for each id whose description failed. A report that fails as a
    whole (`acceptance.errors`; no output, a changed manifest) charges no id
    and adds one to the batch's `report_failures`."""
    batch = dict(batch, attempts=batch.get("attempts", 0) + 1)
    if acceptance.errors:
        batch["report_failures"] = batch.get("report_failures", 0) + 1
    counts = dict(id_attempts)
    for cid in acceptance.failed:
        counts[cid] = counts.get(cid, 0) + 1
    return batch, counts


def described(workdir, needed_ids) -> dict[str, dict]:
    """`{id: index entry}` for each needed id the index holds. Reads the index
    only; a file that is unreadable or names another id counts as absent."""
    out: dict[str, dict] = {}
    for cid in sorted(set(needed_ids)):
        if not isinstance(cid, str) or not _ID_RE.match(cid):
            continue
        entry = _read_index(workdir, cid)
        if entry is not None:
            out[cid] = entry
    return out
