"""The review pipeline's deterministic steps: one function per step.

Each step runs the scripts it wraps through ``ctx.run`` (a subprocess with
cwd = the workspace root and the environment unchanged; tests inject a fake),
parses their output with ``pipeline_parse``, and writes one record through
``ctx.store``. A record's ``inputs`` are the files the step read and its
``outputs`` the files it wrote, both relative to the review folder. A file the
step rewrites (the barrier's domain bibs and cleaning ledgers) is listed under
``outputs`` only, hashed after the run: listed under both, with its old and
its new hash, the record could never be current.

Every step journals ``begin`` / ``end`` with ``unit`` (``end`` also carries
``status``) and returns a ``StepResult``: ``status`` ok | blocked | crashed,
``blocking`` (texts, verbatim where a script supplied them) and ``lines``
(report lines by kind, for the summary). The record's ``result`` is the
parser's dict plus ``step_status`` and whatever the summary needs, so a
record also exists for a step that blocked: completion is a record whose
``result.step_status`` is "ok".

The first part holds the Evidence stage: gap texts, the evidence barrier and
the tier overrides, with ``match_named_work``, the deterministic form of
the tier-override rule ported from the skill-driven review.

The second part holds Build (assemble, normalize headings, dedupe; key remaps
applied to the override file; the CrossRef year of every year conflict), the
References step and Check (lint, the telemetry checker, the quotation gate).
``evaluate_blocking`` is the one owner of what blocks; ``findings.json`` is
the assembler's work list; ``check_is_clean_and_current`` is the gate Deliver
and Publish ask. A check counts only for the bytes it read: its record holds
the manifest ``check_inputs`` gave before the checkers ran, and the
``checker_digest`` of the code that judged them.

The third part holds Deliver as three steps (split, clean-up, render). The
split first binds the delivery to the clean check in the ``deliver-intent``
record; ``relocated`` says where each checked file lives afterwards, which
is how a resumed Deliver and Publish verify the checked bytes.

Standard library plus the repo's own modules; no environment is read at
import time.
"""

from __future__ import annotations

import errno
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, TypedDict

_HERE = Path(__file__).resolve().parent
_HOOKS = _HERE.parent.parent.parent / "hooks"
for _p in (str(_HERE), str(_HOOKS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import dedupe_bib  # noqa: E402
import pipeline_parse  # noqa: E402
import pipeline_views  # noqa: E402
from bib_comments import is_verbatim_block  # noqa: E402
from bib_identity import (  # noqa: E402
    first_author_surname,
    normalize_doi,
    same_work_year,
    title_key,
)
from generate_bibliography import clean_bibtex_str  # noqa: E402
from pipeline_store import (  # noqa: E402
    MISSING,
    PIPELINE_DIR,
    Store,
    StoreError,
    loads_json,
    manifest,
    sha256_file,
)
from stamp_evidence import (  # noqa: E402
    TIER_RANK,
    entry_header,
    parse_entry_fields,
    split_entries,
)

REQUEST_PATH = f"{PIPELINE_DIR}/request.json"
OVERRIDES_PATH = "tier-overrides.md"
GAP_REPORT_PATH = "intermediate_files/json/fulltext_acquisition.json"
EVIDENCE_REPORT_PATH = "intermediate_files/json/evidence_report.json"
# The barrier writes it just before its bib writes (evidence_barrier._write_plan).
BARRIER_PLAN_PATH = "intermediate_files/pipeline/barrier_writes.json"
FULLTEXT_DIR = "intermediate_files/fulltext"

# Tiers at which a named work needs no override (the rule ported from the skill-driven review).
STRONG_TIERS = frozenset({"EVIDENCE-FULLTEXT", "EVIDENCE-ABSTRACT",
                          "EVIDENCE-CONTEXT", "EVIDENCE-WEB"})
OVERRIDE_PREFIX = "Tier override (user request):"

_STEP_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_DOMAIN_BIB_RE = re.compile(r"^literature-domain-(\d+)\.bib$")


class StepResult(TypedDict):
    status: str          # ok | blocked | crashed
    blocking: list[str]
    lines: dict


Runner = Callable[[str, list[str]], tuple[int, str, str]]


@dataclass
class Ctx:
    """What every step gets: the review folder, the workspace (the cwd of
    every wrapped script), the review name, the store, the scripts folder,
    ``run(step, argv) -> (rc, stdout, stderr)`` for a bundled Python script
    (argv starts with the script) and ``run_tool(step, argv)`` for an
    external program (argv starts with the executable; Render's pandoc).
    A context built without ``run_tool`` cannot run one: the step raises."""
    workdir: Path
    workspace: Path
    name: str
    store: Store
    scripts: Path
    run: Runner
    run_tool: Runner | None = None


def _runner(workdir: Path, workspace: Path, prefix: list[str]) -> Runner:
    """``(step, argv) -> (rc, out, err)``: runs ``[*prefix, *argv]`` with cwd
    = the workspace and the environment unchanged, and saves the raw streams
    to ``steps/<step>.{out,err}``."""

    def run(step: str, argv: list[str]) -> tuple[int, str, str]:
        if not isinstance(step, str) or not _STEP_RE.match(step):
            raise ValueError(f"invalid step name: {step!r}")
        proc = subprocess.run(
            [*prefix, *[str(a) for a in argv]],
            cwd=str(workspace), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        out = proc.stdout.decode("utf-8", errors="replace")
        err = proc.stderr.decode("utf-8", errors="replace")
        steps = workdir / PIPELINE_DIR / "steps"
        steps.mkdir(parents=True, exist_ok=True)
        for suffix, text in ((".out", out), (".err", err)):
            with open(steps / f"{step}{suffix}", "w", encoding="utf-8", newline="") as fh:
                fh.write(text)
        return proc.returncode, out, err

    return run


def make_ctx(workdir: Path, workspace: Path, name: str) -> Ctx:
    """The real context: ``run`` executes ``[sys.executable, *argv]``,
    ``run_tool`` executes ``argv`` as given."""
    workdir = Path(workdir)
    workspace = Path(workspace)
    return Ctx(workdir=workdir, workspace=workspace, name=name, store=Store(workdir),
               scripts=_HERE, run=_runner(workdir, workspace, [sys.executable]),
               run_tool=_runner(workdir, workspace, []))


# --------------------------------------------------------------------- helpers


def _domain_bibs(n_domains: int) -> list[str]:
    return [f"literature-domain-{i}.bib" for i in range(1, n_domains + 1)]


def _rel_glob(workdir: Path, folder: str, patterns: tuple[str, ...]) -> list[str]:
    base = workdir / folder
    if not base.is_dir():
        return []
    found = {p.relative_to(workdir).as_posix()
             for pat in patterns for p in base.glob(pat) if p.is_file()}
    return sorted(found)


def _read_json_dict(path: Path) -> dict | None:
    try:
        data = loads_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _finish(ctx: Ctx, unit: str, *, inputs: dict, outputs_rel: list[str], result: dict,
            step: StepResult) -> StepResult:
    """Write the record (outputs hashed now) and the closing journal line."""
    result = dict(result)
    result["step_status"] = step["status"]
    result["blocking"] = list(step["blocking"])
    ctx.store.write_record(unit, inputs=inputs, outputs=manifest(ctx.workdir, outputs_rel),
                           result=result)
    ctx.store.journal("end", unit=unit, status=step["status"])
    return step


def _verbatim(rc: int, out: str, err: str) -> str:
    """A failed command's own output, unclipped, for the summary."""
    parts = [s.strip() for s in (out, err) if s.strip()]
    return "\n".join(parts) if parts else f"exit code {rc} with no output"


# --------------------------------------------------------------------- verify

VERIFY_STALL_LIMIT = 3
# A stall counts only this long after the previous counted one, so an outage
# that fails fast still gets time to clear before the step blocks.
VERIFY_STALL_MIN_INTERVAL = 120.0


def _research_verify(ctx: Ctx):
    """``research_verify``, imported on first use from ``ctx.scripts`` (it
    pulls in the network lookups, which no other step needs)."""
    scripts = str(Path(ctx.scripts))
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import research_verify  # noqa: PLC0415

    return research_verify


def verify_current(ctx: Ctx, n: int) -> bool:
    """``verify-<n>`` is current: its record's files have their hashes, it
    finished ok, and it was made by today's ``VERIFY_VERSION`` (which lives
    in the result: an ``inputs`` entry is hashed as a path)."""
    rv = _research_verify(ctx)
    unit = f"verify-{n}"
    if not ctx.store.is_current(unit):
        return False
    res = (ctx.store.read_record(unit) or {}).get("result") or {}
    return res.get("step_status") == "ok" and res.get("verify_version") == rv.VERIFY_VERSION


def _verify_one(ctx: Ctx, rv, n: int, until, lookups, allow_first: bool, call: dict,
                crashes: list, pending: list, recorded: list) -> dict | None:
    """One domain of ``step_verify``: verify it and write ``verify-<n>`` when
    it finished with its inputs unchanged. Returns verify_domain's answer, or
    None when it raised (the crash is appended)."""
    before = manifest(ctx.workdir, rv.domain_inputs(ctx.workdir, n))
    try:
        out = rv.verify_domain(ctx.workdir, n, until=until,
                               lookups=lookups if lookups is not None else rv.record_lookup,
                               allow_first=allow_first, call=call)
    except Exception as exc:  # noqa: BLE001 - recorded, never a silent pass
        crashes.append(f"Verify crashed on domain {n}: {type(exc).__name__}: {exc}")
        return None
    after = manifest(ctx.workdir, rv.domain_inputs(ctx.workdir, n))
    if out.get("status") != "ok" or out.get("unavailable") or after != before:
        pending.append(n)
        return out
    ctx.store.write_record(
        f"verify-{n}", inputs=after, outputs=manifest(ctx.workdir, out["outputs"]),
        result={"step_status": "ok", "blocking": [],
                "verify_version": rv.VERIFY_VERSION, "new": out.get("new"),
                "records": out.get("records"), "drops": out.get("drops")})
    ctx.store.journal("end", unit=f"verify-{n}", status="ok")
    recorded.append(n)
    return out


def step_verify(ctx: Ctx, n_domains: int, *, until: float | None = None,
                lookups=None, clock: Callable[[], float] = time.time) -> StepResult:
    """Verify every domain whose ``find-<n>`` is current and whose
    ``verify-<n>`` is not (``research_verify.verify_domain``, in process).

    A domain that resolved every candidate, with no source unavailable and
    its inputs unchanged during the run, gets the record ``verify-<n>``
    (inputs: every candidates round, every pointed search output, the
    captures; outputs: the verified file and its raw files; ``result``
    carries ``verify_version``). A domain left ``partial`` (an outage, or
    ``until``) gets none and is retried on the next call, from its
    checkpoint. The summary record ``verify`` is written on every call, ok
    while domains are pending, so the worker can call the step again;
    ``result.progress`` counts the candidates resolved by a lookup.
    ``state["verify_stalls"]`` counts consecutive pipeline calls (at most one
    per ``call_ends_at``, and at least ``VERIFY_STALL_MIN_INTERVAL`` seconds
    after the previous counted one) with a pending domain, no progress, and
    a lookup that met an outage (a call that only retried abstracts and ran
    out of time is not a stall); at ``VERIFY_STALL_LIMIT`` the step blocks.
    Past ``until`` only the first domain with work starts a lookup. The
    whole call runs inside one ``record_lookup.circuit_breaker()``: after
    one outage of a source, its further lookups in the call fail at once,
    so an outage costs one backoff per call, not one per candidate. A domain
    whose verify raised is ``crashed`` and has no record."""
    unit = "verify"
    ctx.store.journal("begin", unit=unit)
    rv = _research_verify(ctx)
    progress = 0
    pending: list[int] = []
    recorded: list[int] = []
    unavailable: set[str] = set()
    crashes: list[str] = []
    attempted = False
    failed = 0
    call: dict = {}
    with rv.record_lookup.circuit_breaker():
        for n in range(1, n_domains + 1):
            if not ctx.store.is_current(f"find-{n}") or verify_current(ctx, n):
                continue
            out = _verify_one(ctx, rv, n, until, lookups, not attempted, call,
                              crashes, pending, recorded)
            if out is None:
                continue
            attempted = attempted or bool(out.get("attempted"))
            progress += int(out.get("new") or 0)
            failed += int(out.get("failed") or 0)
            unavailable.update(out.get("unavailable") or [])
    with ctx.store.state_lock():
        state = ctx.store.load_state()
        stalls = int(state.get("verify_stalls") or 0)
        call = state.get("call_ends_at")
        last_at = state.get("verify_stall_at")
        now = clock()
        if not (pending and progress == 0 and failed and not crashes):
            stalls = 0
            state.pop("verify_stall_at", None)
        elif (call is None or call != state.get("verify_stall_call")) and (
                not isinstance(last_at, (int, float))
                or now - last_at >= VERIFY_STALL_MIN_INTERVAL):
            # At most one stall per pipeline call (``call_ends_at`` is
            # written once per ``next``), and none sooner than the interval
            # after the last: a worker that runs the step again, or calls
            # that fail fast, must not use up the limit in seconds.
            stalls += 1
            state["verify_stall_call"] = call
            state["verify_stall_at"] = now
        state["verify_stalls"] = stalls
        ctx.store.save_state(state)
    lines: dict = {}
    if crashes:
        lines["crash"] = list(crashes)
        step = StepResult(status="crashed", blocking=list(crashes), lines=lines)
    elif stalls >= VERIFY_STALL_LIMIT:
        names = ", ".join(sorted(unavailable)) or "none"
        reason = (f"Verify made no progress in {VERIFY_STALL_LIMIT} calls; "
                  f"unavailable: {names}")
        step = StepResult(status="blocked", blocking=[reason], lines=lines)
    else:
        step = StepResult(status="ok", blocking=[], lines=lines)
    result = {"progress": progress, "pending": pending, "recorded": recorded,
              "unavailable": sorted(unavailable), "verify_stalls": stalls}
    return _finish(ctx, unit, inputs={}, outputs_rel=[], result=result, step=step)


# ---------------------------------------------------------------------- merge


def _research_merge(ctx: Ctx):
    """``research_merge``, imported on first use from ``ctx.scripts``."""
    scripts = str(Path(ctx.scripts))
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import research_merge  # noqa: PLC0415

    return research_merge


def _research_describe(ctx: Ctx):
    """``research_describe``, imported on first use from ``ctx.scripts``."""
    scripts = str(Path(ctx.scripts))
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import research_describe  # noqa: PLC0415

    return research_describe


def describe_needed(ctx: Ctx, n_domains: int) -> dict:
    """``{content id: work}`` of every work Describe must describe
    (``research_describe.needed`` over ``works.json`` and every domain's
    annotations file). Raises when ``works.json`` is unreadable."""
    rd, rm, rb = _research_describe(ctx), _research_merge(ctx), _research_bib(ctx)
    w = ctx.workdir
    works = _read_json_dict(w / rm.WORKS_REL)
    if works is None:
        raise ValueError(f"{rm.WORKS_REL} is missing or not JSON")
    anns = {n: _read_json_dict(w / rb.annotations_rel(n)) for n in range(1, n_domains + 1)}
    return rd.needed(works, anns, load_capture=rb._json_loader(w))


def merge_current(ctx: Ctx, n_domains: int | None = None) -> bool:
    """``merge`` is current: its record's files have their hashes, it
    finished ok, it was made by today's ``MERGE_VERSION`` and, with
    ``n_domains``, over that many domains (the record binds only the
    verified files it read, so a domain added later would not stale it)."""
    rm = _research_merge(ctx)
    if not ctx.store.is_current("merge"):
        return False
    try:
        res = (ctx.store.read_record("merge") or {}).get("result") or {}
    except StoreError:
        return False
    if n_domains is not None and res.get("domains") != n_domains:
        return False
    return res.get("step_status") == "ok" and res.get("merge_version") == rm.MERGE_VERSION


def step_merge(ctx: Ctx, n_domains: int) -> StepResult:
    """Merge every domain's verified works (``research_merge.write_merge``,
    in process): ``works.json`` and one slice per domain. The record
    ``merge`` binds every file Merge read (the verified files, and the
    captures and raw files they name) and the files it wrote; ``result``
    carries ``merge_version``, ``domains`` (the domain count) and the
    counts ``works``, ``shared``, ``disagreements`` and ``drops`` (the
    records ``render`` refused, listed in ``works.json``'s ``drops``: PL-90).
    The files are written before the record, so a kill
    between them leaves no record, and the rerun writes the same bytes. A
    ``MergeError`` (a malformed verified file or record, named) or ``KeyCollision``
    is ``crashed`` with that reason, recorded with no outputs; so is an
    input that changed during the run, and any other exception (``merge
    failed: <type>: <message>``)."""
    unit = "merge"
    ctx.store.journal("begin", unit=unit)
    rm = _research_merge(ctx)
    before = manifest(ctx.workdir, rm.merge_inputs(ctx.workdir, n_domains))
    result: dict = {"merge_version": rm.MERGE_VERSION, "domains": n_domains}
    try:
        out = rm.write_merge(ctx.workdir, n_domains)
    except Exception as exc:     # fail closed: any failure is a recorded crash
        if isinstance(exc, (rm.MergeError, rm.KeyCollision)):
            reason = f"Merge failed: {exc}"
        else:
            reason = f"merge failed: {type(exc).__name__}: {exc}"
        step = StepResult(status="crashed", blocking=[reason], lines={"crash": [reason]})
        return _finish(ctx, unit, inputs=before, outputs_rel=[],
                       result={**result, "error": reason}, step=step)
    after = manifest(ctx.workdir, out["inputs"])
    if after != before:
        reason = "Merge failed: its inputs changed during the run"
        step = StepResult(status="crashed", blocking=[reason], lines={"crash": [reason]})
        return _finish(ctx, unit, inputs=after, outputs_rel=[],
                       result={**result, "error": reason}, step=step)
    result.update(works=out["works"], shared=out["shared"],
                  disagreements=out["disagreements"], drops=out["drops"])
    step = StepResult(status="ok", blocking=[], lines={})
    return _finish(ctx, unit, inputs=after, outputs_rel=out["outputs"], result=result,
                   step=step)


# ------------------------------------------------------------------------ bib


def _research_bib(ctx: Ctx):
    """``research_bib``, imported on first use from ``ctx.scripts``."""
    scripts = str(Path(ctx.scripts))
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import research_bib  # noqa: PLC0415

    return research_bib


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    try:
        with open(tmp, "wb") as fh:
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


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def bib_check(ctx: Ctx, n: int, final_keys) -> list[str]:
    """Why ``literature-domain-<n>.bib`` is not a finished domain bib, or []:
    ``bib_validator.validate_bib`` reports nothing, it holds exactly one
    research ``@comment`` block that ``research_notes.parse_or_withhold``
    does not withhold, and its entry keys are exactly ``final_keys``."""
    rb = _research_bib(ctx)
    from bib_validator import validate_bib  # noqa: PLC0415

    path = ctx.workdir / rb.bib_rel(n)
    res = validate_bib(path)
    if not res.get("valid"):
        return [f"bib_validator: {e}" for e in res.get("errors") or ["invalid"]]
    text = path.read_text(encoding="utf-8")
    blocks = [c for c in split_entries(text) if rb.research_notes.is_research_block(c)]
    if len(blocks) != 1:
        return [f"{len(blocks)} research @comment blocks, not one"]
    notes = rb.research_notes.parse_or_withhold(blocks[0])
    if notes.withheld is not None:
        return [f"the notes block would be withheld: {notes.withheld.reader_summary()}"]
    keys = [e["key"] for e in read_bib_entries(path)]
    if sorted(keys) != sorted(final_keys):
        return [f"the bib's keys {sorted(keys)} are not the kept works' {sorted(final_keys)}"]
    return []


def _ledger_errors(ctx: Ctx, n: int) -> list[str]:
    """Both ledgers exist, name this bib, and the cleaning ledger is bound
    to the bib's current text."""
    rb = _research_bib(ctx)
    from ledger_binding import (BINDING_SCHEMA_VERSION,  # noqa: PLC0415
                                ENRICHMENT_SCHEMA_VERSION, binding_holds)

    errs = []
    bib = ctx.workdir / rb.bib_rel(n)
    for rel, version in ((rb.enrichment_ledger_rel(n), ENRICHMENT_SCHEMA_VERSION),
                         (rb.cleaning_ledger_rel(n), BINDING_SCHEMA_VERSION)):
        data = _read_json_dict(ctx.workdir / rel)
        if data is None:
            errs.append(f"{rel} was not written")
            continue
        if data.get("schema_version") != version or data.get("bib_file") != bib.name \
                or not isinstance(data.get("entries"), dict):
            errs.append(f"{rel} is not a ledger of {bib.name} (schema {version})")
        elif version == BINDING_SCHEMA_VERSION and not binding_holds(data.get("bib_sha256"), bib):
            errs.append(f"{rel} is not bound to the bib's text")
    return errs


# The shared build (PL-43 Part 2). A bib-<n> record of another version was
# built from one domain's annotations (1), without the source-ids sidecar
# (2, before PL-70) or without each key's importance (3) and is never current.
BIB_VERSION = 4


def bib_version_ok(rec: dict | None) -> bool:
    return ((rec or {}).get("result") or {}).get("bib_version") == BIB_VERSION


def bib_current(ctx: Ctx, n: int) -> bool:
    """``bib-<n>`` is current by the store's plain rule and of today's
    ``BIB_VERSION`` (a step that runs before the barrier; the pipeline's own
    currency rule also accepts the hashes the barrier leaves)."""
    if not ctx.store.is_current(f"bib-{n}"):
        return False
    try:
        return bib_version_ok(ctx.store.read_record(f"bib-{n}"))
    except StoreError:
        return False


# A cleaned entry can fail validation (an editor-only @book whose publisher a
# contradicting record strips is demoted to a @misc without an author): such
# an entry is dropped and the bib rebuilt, at most this many times.
BIB_CLEAN_PASSES = 3


def _entry_error_keys(errs: list[str], finals) -> set[str] | None:
    """The final keys a post-clean ``bib_check`` names, or None when an error
    is not one entry's ``bib_validator`` error (then it is a code bug)."""
    keys: set[str] = set()
    for e in errs:
        if not e.startswith("bib_validator: "):
            return None
        key = e[len("bib_validator: "):].split(":", 1)[0].strip()
        if key not in finals:
            return None
        keys.add(key)
    return keys


def _finder_search_outputs(ctx: Ctx, n: int) -> set[str]:
    """Domain n's search outputs: every file a candidate of any round points
    at, and every file a find report of any round lists."""
    rb = _research_bib(ctx)
    rv = _research_verify(ctx)
    w = ctx.workdir
    out = {rel for rel in rv.domain_inputs(w, n) if rel.startswith(rb.JSON_DIR + "/")}
    for rel in rb.report_round_rels(w, n):
        listed = (_read_json_dict(w / rel) or {}).get("listed_per_search")
        if isinstance(listed, dict):
            out.update(r for r in map(rv._json_rel, listed) if r)
    return out


def _published_capture(rel) -> bool:
    return isinstance(rel, str) and rel.startswith("intermediate_files/web_captures/")


def _bib_pass(ctx: Ctx, n: int, built, pointed: set, previous: list[str],
              generation: str, others: list) -> tuple:
    """One write-enrich-clean pass over ``built``. Returns (enrich, clean,
    post-clean errors). Raises on everything but entry errors after the
    cleaner. ``generation`` is the hash of ``works.json`` the build read and
    ``others`` the other domains' ``bib-<m>`` records: a published capture
    is shared by every domain that keeps its work, so it is written by
    ``research_bib.publish_capture`` (one generation's writers must agree)
    and never deleted here (the links step deletes the captures no current
    bib lists)."""
    rb = _research_bib(ctx)
    w = ctx.workdir
    # Materialise: the slug file, the final captures, the cleaner's raw files.
    slug_text = json.dumps(rb.slug_union(w, n), ensure_ascii=False, indent=2) + "\n"
    _write_bytes_atomic(w / rb.slug_file_rel(n), slug_text.encode("utf-8"))
    made = sorted([*built.captures, *built.raw])
    for rel, src in built.captures.items():
        rb.publish_capture(w, Path(rel).stem, src, generation, others)
    for rel, src in built.raw.items():
        data = Path(src).read_bytes()
        if sha256_file(w / rel) != hashlib.sha256(data).hexdigest():
            _write_bytes_atomic(w / rel, data)
    for rel in previous:
        if isinstance(rel, str) and rel not in made and rel not in pointed \
                and not _published_capture(rel):
            _unlink(w / rel)
    # A run killed after materialising left raw files no record lists: any
    # file of the cleaner's raw names for this domain that this run did not
    # make goes, unless it is one of the finder's search outputs (pointed at
    # by a candidate of any round, or listed in a find report).
    keep = set(made) | set(pointed) | _finder_search_outputs(ctx, n)
    for prefix in sorted(set(rb.RAW_PREFIX.values())):
        for path in sorted((w / rb.JSON_DIR).glob(f"{prefix}_{n}_*.json")):
            if path.is_file() and f"{rb.JSON_DIR}/{path.name}" not in keep:
                _unlink(path)
    # The bib is rebuilt from scratch: no ledger of an earlier run may survive
    # into this one (enrichment merges a prior ledger's records).
    _unlink(w / rb.enrichment_ledger_rel(n))
    _unlink(w / rb.cleaning_ledger_rel(n))
    bib = w / rb.bib_rel(n)
    _write_bytes_atomic(bib, built.text.encode("utf-8"))
    finals = sorted(built.final_keys.values())
    errs = bib_check(ctx, n, finals)
    if errs:
        raise rb.BibStepError("the built bib fails validation: " + "; ".join(errs))

    # PL-70: each kept work's own database id (Merge's works.json, the
    # pick's), for enrichment's id route; the barrier checks it again.
    rm = _research_merge(ctx)
    expected = rb.expected_ids(json.loads((w / rm.WORKS_REL).read_text(encoding="utf-8")))
    source_ids = w / rb.source_ids_rel(n)
    rb.bib_build.write_source_ids(source_ids, {k: expected[k] for k in finals if k in expected})
    rc, out, err = ctx.run(f"enrich-{n}", [str(ctx.scripts / "enrich_bibliography.py"), str(bib),
                                          "--source-ids", str(source_ids)])
    enrich = pipeline_parse.parse_enrich(rc, out, err)
    if enrich["status"] != "ok":
        raise rb.BibStepError(f"enrich_bibliography.py: {enrich.get('reason')}")
    if _read_json_dict(w / rb.enrichment_ledger_rel(n)) is None:
        raise rb.BibStepError("enrich_bibliography.py wrote no ledger (it refused the bib)")

    cleaner = Path(ctx.scripts).parent.parent.parent / "hooks" / "metadata_cleaner.py"
    rc, out, err = ctx.run(f"clean-{n}", [str(cleaner), str(bib), str(w), str(w / rb.JSON_DIR)])
    clean = pipeline_parse.parse_clean(rc, out, err)
    if clean["status"] != "ok":
        raise rb.BibStepError(f"metadata_cleaner.py: {clean.get('reason')}")
    ledger_errs = _ledger_errors(ctx, n)
    if ledger_errs:
        raise rb.BibStepError("the cleaned bib's ledgers: " + "; ".join(ledger_errs))
    return enrich, clean, bib_check(ctx, n, finals)


def _bib_domain(ctx: Ctx, n: int) -> dict:
    """Build (``research_bib.build_shared_bib``: Merge's works, every
    domain's annotations, Describe's index), write, validate, enrich,
    clean and validate domain n's bib; write ``bib-<n>`` (``bib_version``
    ``BIB_VERSION``, with the build's ``aliases``, its ``text_drops``, each
    final key's importance (``importance``, the token its entry carries) and the
    keys whose importance the citation flag raised, ``flag_raised``). An entry the cleaner leaves invalid is
    dropped and the bib rebuilt without it (``BIB_CLEAN_PASSES``). Raises on
    any other failure (no record then)."""
    rb = _research_bib(ctx)
    rm = _research_merge(ctx)
    w = ctx.workdir
    before = manifest(w, rb.bib_inputs_shared(w, n))
    generation = before.get(rm.WORKS_REL)
    if not generation or generation == MISSING:
        raise rb.BibStepError(f"{rm.WORKS_REL} is missing")
    others = []
    for m in sorted(rb._domain_names(w)):
        if m != n:
            rec = ctx.store.read_record(f"bib-{m}")
            if rec is not None:
                others.append(rec)
    verify_rec = ctx.store.read_record(f"verify-{n}") or {}
    pointed = set((verify_rec.get("inputs") or {}))
    old = ctx.store.read_record(f"bib-{n}") or {}
    previous = list((old.get("result") or {}).get("materialised") or [])
    excluded: dict[str, str] = {}
    for _ in range(BIB_CLEAN_PASSES):
        built = rb.build_shared_bib(w, n, exclude=excluded)
        if manifest(w, built.inputs) != before:
            raise rb.BibStepError("an input changed while the bib was built")
        for rel in [*built.raw, *built.captures, rb.slug_file_rel(n)]:
            if rel in pointed or rel in before:
                raise rb.BibStepError(f"{rel} is one of Verify's inputs; it cannot be written")
        enrich, clean, errs = _bib_pass(ctx, n, built, pointed, previous, generation, others)
        previous = sorted(set(previous) | set(built.captures) | set(built.raw))
        if not errs:
            break
        finals = set(built.final_keys.values())
        bad = _entry_error_keys(errs, finals)
        if not bad:
            raise rb.BibStepError("the cleaned bib fails validation: " + "; ".join(errs))
        for prov, final in built.final_keys.items():
            if final in bad:
                excluded[prov] = "; ".join(e[len("bib_validator: "):] for e in errs
                                           if e[len("bib_validator: "):].startswith(final + ":"))
    else:
        raise rb.BibStepError(f"the cleaned bib still fails validation after "
                              f"{BIB_CLEAN_PASSES} passes: " + "; ".join(errs))

    made = sorted([*built.captures, *built.raw])
    outputs = [rb.bib_rel(n), rb.enrichment_ledger_rel(n), rb.cleaning_ledger_rel(n),
               rb.slug_file_rel(n), rb.source_ids_rel(n), *made]
    result = {"step_status": "ok", "blocking": [], "bib_version": BIB_VERSION,
              "entries": len(built.final_keys),
              "final_keys": built.final_keys, "aliases": built.aliases, "drops": built.drops,
              "materialised": made,
              "text_drops": built.text_drops,
              "importance": {k["key"]: k["importance"] for k in built.kept},
              "flag_raised": [k["key"] for k in built.kept if k["flag_raised"]],
              "enrichment": {k: enrich[k] for k in ("total", "enriched", "incomplete",
                                                    "incomplete_keys")},
              "cleaner": clean["summary"]}
    ctx.store.write_record(f"bib-{n}", inputs=before, outputs=manifest(w, outputs),
                           result=result)
    ctx.store.journal("end", unit=f"bib-{n}", status="ok")
    retire_pre_split_units(ctx)
    return result


def retire_pre_split_units(ctx: Ctx) -> list[str]:
    """A review started before Research was split into find, verify,
    annotate and bib keeps its ``research-<n>`` records. Its outline and
    sections cite the old bibs' keys, and their records bind only their
    briefs, so they would stay current on the new bibs: once a new
    ``bib-<n>`` is recorded, the outline, every ``write-<n>`` and the
    ``research-<n>`` records are dropped in one journalled act (so it
    happens once), their attempt counts are cleared, and Outline and Write
    run again (the worker also clears ``build_done`` after new bibs).
    Returns the dropped units."""
    records = ctx.store.root / "records"
    if not records.is_dir():
        return []
    names = sorted(p.stem for p in records.glob("*.json") if p.is_file())
    legacy = [u for u in names if re.fullmatch(r"research-[0-9]+", u)]
    if not legacy:
        return []
    dropped = [u for u in names if u == "outline" or re.fullmatch(r"write-[0-9]+", u)]
    for unit in [*dropped, *legacy]:
        ctx.store.drop_record(unit)
    with ctx.store.state_lock():
        # The redone units start their attempt limit again.
        state = ctx.store.load_state()
        attempts = state.get("attempts")
        if isinstance(attempts, dict):
            for unit in dropped:
                attempts.pop(unit, None)
            ctx.store.save_state(state)
    ctx.store.journal("pre_split_units_retired", dropped=dropped, legacy=legacy,
                      reason="new domain bibs: the outline and sections cite the old keys")
    return [*dropped, *legacy]


# Research's protocol: Merge, v3 annotations (positions and comments),
# Describe for web works only, the shared bib build and links. A review
# whose state names an older version (none: the per-domain protocol; 2:
# annotations v2 and Describe for every work) re-runs Research.
RESEARCH_VERSION = 3
# The records an older review must redo: the annotations, the descriptions,
# the bibs and links, and everything downstream of them.
_RETIRED_STEPS = frozenset({"bib", "links", "gaps", "barrier", "overrides", "outline", "refs",
                            "check"})
_RETIRED_UNIT_RE = re.compile(r"^(annotate|describe|bib|write|assemble)-[0-9]+$")
_RETIRED_STATE = ("fix_round", "fix_round_floor", "blocking_history", "checked_rounds",
                  "step_counts", "yield_streak", "yielded_at", "action", "describe_batches",
                  "describe_id_attempts")


def research_current(state: dict) -> bool:
    """The review is researched by today's protocol (``RESEARCH_VERSION``) or a
    newer one."""
    version = state.get("research_version")
    return isinstance(version, int) and not isinstance(version, bool) \
        and version >= RESEARCH_VERSION


def _retired(unit: str) -> bool:
    return unit in _RETIRED_STEPS or bool(_RETIRED_UNIT_RE.match(unit))


def intent_verifies(ctx: Ctx) -> bool:
    """A deliver-intent exists and every checked file still holds its
    checked bytes at its one expected location."""
    intent = _intent(ctx)
    return intent is not None and not checked_mismatches(ctx, intent["inputs"])


def deliver_begun(ctx: Ctx, state: dict) -> bool:
    """Deliver has begun: a Deliver flag is set or a deliver-intent verifies.
    The one rule for ``gather_facts`` and ``retire_pre_merge_units``."""
    import pipeline_finish  # noqa: PLC0415 (lazy: pipeline_finish imports the summary)

    flags = state.get("flags") if isinstance(state.get("flags"), dict) else {}
    return any(flags.get(f) for f in pipeline_finish.DELIVER_FLAGS) or intent_verifies(ctx)


def retire_pre_merge_units(ctx: Ctx) -> list[str] | None:
    """Move a review researched by an older Research protocol (the per-domain
    one, or Research v2) onto today's (``RESEARCH_VERSION``), once
    (``state["research_version"]``, older than today's or missing). Takes
    the state lock itself: call it with the lock free (the worker's start).

    A review whose Deliver has begun is left alone: its delivered files
    have moved, and ``decide`` never goes back from Deliver; it finishes on
    its old files (the delivery code still reads a note with
    ``RELEVANCE:``). A review with an agents action still out waits: it is
    retired at a worker start after the action settles. Otherwise, in
    this order, each step saved: ``retiring`` is set and the phase reset to
    Research; the records of ``annotate-*``, ``describe-*``, ``bib-*``,
    ``bib``, ``links``, ``gaps``, ``barrier``, ``overrides``, ``outline``,
    ``write-*``, ``refs``, ``check`` and ``assemble-*`` are dropped;
    ``build_done``, the fix loop's state, the step counts, the yields, an
    agent action still out (its reports are never adopted: the worker
    completes an action's units only after this ran), Describe's batch
    state (``describe_batches``, ``describe_id_attempts``) and the retired
    units' attempt counts are cleared; then the version is set; then
    ``retiring`` is popped. The find, verify and merge records, their
    attempts, ``broadened`` and ``issued`` are kept, so the review resumes
    from Merge with its broaden history; Verify and Merge run again where
    their own versions (``verify_version``, ``merge_version``) changed.
    Interrupted, it runs again (idempotent); a ``retiring`` left after the
    version was set is popped here and by ``init_run``. Returns the dropped
    units, or None when nothing was retired."""
    store = ctx.store
    with store.state_lock():
        state = store.load_state()
        if research_current(state):
            if state.pop("retiring", None) is not None:
                store.save_state(state)
            return None
        if deliver_begun(ctx, state):
            return None
        action = state.get("action")
        if isinstance(action, dict) and action.get("kind") == "agents" \
                and not action.get("settled"):
            # Its agents are still out: retire once they settle. Retirement
            # then pops the action, so their late reports are never adopted.
            return None
        state["retiring"] = True
        state["phase"] = "Research"
        store.save_state(state)
        records = store.root / "records"
        names = sorted(p.stem for p in records.glob("*.json") if p.is_file()) \
            if records.is_dir() else []
        dropped = [u for u in names if _retired(u)]
        for unit in dropped:
            store.drop_record(unit)
        flags = state.get("flags")
        if isinstance(flags, dict):
            flags.pop("build_done", None)
        for key in _RETIRED_STATE:
            state.pop(key, None)
        attempts = state.get("attempts")
        if isinstance(attempts, dict):
            for unit in list(attempts):
                if _retired(unit):
                    attempts.pop(unit)
        store.save_state(state)
        state["research_version"] = RESEARCH_VERSION
        store.save_state(state)
        state.pop("retiring", None)
        store.save_state(state)
        store.journal("pre_merge_units_retired", dropped=dropped,
                      reason=f"Research v{RESEARCH_VERSION}: the review re-runs from Merge on")
    return dropped


# The bib step starts no domain after the first past ``until`` minus this:
# one domain's enrichment and cleaning. Provisional, unmeasured (Task 9's
# box run sets it).
BIB_UNTIL_MARGIN = 60.0


def step_bib(ctx: Ctx, n_domains: int, *, current: Callable[[int], bool] | None = None,
             annotated: Callable[[int], bool] | None = None,
             until: float | None = None, clock: Callable[[], float] = time.time
             ) -> StepResult:
    """The bib step: once EVERY domain's ``annotate-<n>`` is current
    (``annotated``, default the store's plain rule; the pipeline passes its
    own, so the step and the facts agree), per domain whose ``bib-<n>`` is
    not (``current``, default ``bib_current``), the ONE writer of every file
    the barrier and Build read for that domain:

    1. ``research_bib.build_shared_bib`` (kept works under Merge's keys, the
       shared notes, drops; it reads every domain's annotations, hence the
       all-domains rule);
    2. writes the slug file, ``web_captures/<key>.json``
       (``research_bib.publish_capture``; never deleted here) and the
       cleaner's ``json/<source>_<n>_<key>.json`` raw files (byte copies,
       replaced atomically when they differ; raw files the previous
       ``bib-<n>`` made and this run does not are removed), removes both
       ledgers, writes the bib;
    3. validates it (``bib_check``), runs ``enrich_bibliography.py`` and
       ``metadata_cleaner.py`` through ``ctx.run`` exactly as the
       researcher's stop hook did, and validates again, the ledgers included;
    4. writes ``bib-<n>`` (inputs: what it read, hashed before the build;
       outputs: everything it wrote).

    Any failure is ``crashed`` for that domain and leaves no ``bib-<n>``: the
    rerun starts again from the inputs. With ``until`` (a call-bound
    worker), the first domain with work always runs and no later one starts
    past ``until - BIB_UNTIL_MARGIN``: those stay ``pending`` for the next
    call (the step is still ok). The summary record ``bib`` is written on
    every call."""
    unit = "bib"
    ctx.store.journal("begin", unit=unit)
    done = current or (lambda n: bib_current(ctx, n))
    ready = annotated or (lambda n: ctx.store.is_current(f"annotate-{n}"))
    recorded: list[int] = []
    pending: list[int] = []
    crashes: list[str] = []
    started = False
    every = all(ready(m) for m in range(1, n_domains + 1))
    for n in range(1, n_domains + 1):
        if not every or done(n):
            continue
        if started and until is not None and clock() > until - BIB_UNTIL_MARGIN:
            pending.append(n)
            continue
        started = True
        ctx.store.journal("begin", unit=f"bib-{n}")
        try:
            _bib_domain(ctx, n)
        except Exception as exc:  # noqa: BLE001 - recorded, never a silent pass
            crashes.append(f"The bib step crashed on domain {n}: {type(exc).__name__}: {exc}")
            ctx.store.journal("end", unit=f"bib-{n}", status="crashed")
            continue
        recorded.append(n)
    lines: dict = {}
    if crashes:
        lines["crash"] = list(crashes)
        step = StepResult(status="crashed", blocking=list(crashes), lines=lines)
    else:
        step = StepResult(status="ok", blocking=[], lines=lines)
    return _finish(ctx, unit, inputs={}, outputs_rel=[],
                   result={"recorded": recorded, "pending": pending}, step=step)


# ---------------------------------------------------------------------- links


def _digest(obj) -> str:
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def generation_digests(ctx: Ctx, domains) -> dict | None:
    """``{"bib_digest", "keys_digest"}`` of the ``bib-<n>`` records of
    ``domains`` (domain order), or None when a record is missing or malformed.
    The one helper that `links`, ``outline`` and ``write-<n>`` read, so their
    currency rules agree.

    ``bib_digest`` is the sha256 over each record's recorded OUTPUT hash of
    its domain bib, never over the bytes on disk: the evidence barrier stamps
    fields into the bibs after the bib step, and that must not stale a
    record that depends on the bib step's work. ``keys_digest`` is the sha256
    over each record's ``(n, sorted [final key, importance])``, both from the
    record (``importance``: the token the bib step wrote into the key's
    entry): a pure key rename or a rating change under unchanged keys changes
    it, while other bib text under unchanged keys and ratings does not. A
    record whose ``importance`` lacks a final key is malformed."""
    rb = _research_bib(ctx)
    bibs, keys = [], []
    for n in domains:
        try:
            rec = ctx.store.read_record(f"bib-{n}")
        except StoreError:
            return None
        if rec is None:
            return None
        out = (rec.get("outputs") or {}).get(rb.bib_rel(n))
        final = (rec.get("result") or {}).get("final_keys")
        level = (rec.get("result") or {}).get("importance")
        if not isinstance(out, str) or out == MISSING or not isinstance(final, dict) \
                or not all(isinstance(v, str) for v in final.values()) \
                or not isinstance(level, dict) \
                or not all(isinstance(level.get(v), str) for v in final.values()):
            return None
        bibs.append([n, out])
        keys.append([n, sorted([k, level[k]] for k in final.values())])
    return {"bib_digest": _digest(bibs), "keys_digest": _digest(keys)}


def _works_generation(ctx: Ctx) -> str | None:
    """The generation: the ``merge`` record's hash of ``works.json``."""
    rm = _research_merge(ctx)
    try:
        rec = ctx.store.read_record("merge")
    except StoreError:
        return None
    digest = ((rec or {}).get("outputs") or {}).get(rm.WORKS_REL)
    return digest if isinstance(digest, str) and digest != MISSING else None


def _bib_blockers(ctx: Ctx, n_domains: int,
                  current: Callable[[int], bool] | None) -> list[str]:
    """Why ``links`` may not be computed (or counted current) now: ``merge``
    is not current, or some ``bib-<n>`` has no ok record, is not current
    (``current``: the caller's currency rule, which also accepts the hashes
    the barrier leaves; default the store's plain rule) or does not bind the
    works file of the ``merge`` record (the generation)."""
    rm = _research_merge(ctx)
    if not merge_current(ctx, n_domains):
        return ["merge is not current"]
    generation = _works_generation(ctx)
    done = current or (lambda n: bib_current(ctx, n))
    out = []
    for n in range(1, n_domains + 1):
        try:
            rec = ctx.store.read_record(f"bib-{n}")
        except StoreError:
            rec = None
        if rec is None or (rec.get("result") or {}).get("step_status") != "ok" or not done(n):
            out.append(f"bib-{n} is not current")
        elif (rec.get("inputs") or {}).get(rm.WORKS_REL) != generation:
            out.append(f"bib-{n} does not bind the current works file")
    return out


def links_current(ctx: Ctx, n_domains: int, *,
                  current: Callable[[int], bool] | None = None) -> bool:
    """``links`` is current: its record's files have their hashes, it
    finished ok, every ``bib-<n>`` is current (never otherwise: a stale bib
    makes it stale at once), and its ``bib_digest`` and ``keys_digest`` are
    today's. ``current``: see ``_bib_blockers``."""
    if _bib_blockers(ctx, n_domains, current) or not ctx.store.is_current("links"):
        return False
    try:
        res = (ctx.store.read_record("links") or {}).get("result") or {}
    except StoreError:
        return False
    digests = generation_digests(ctx, range(1, n_domains + 1))
    return (digests is not None and res.get("step_status") == "ok"
            and res.get("bib_digest") == digests["bib_digest"]
            and res.get("keys_digest") == digests["keys_digest"])


def step_links(ctx: Ctx, n_domains: int, *,
               current: Callable[[int], bool] | None = None) -> StepResult:
    """The works two or more domains kept (``research_merge.links``): writes
    ``research/links.json`` and, once every ``bib-<n>`` of the generation is
    current, deletes the published captures no ``bib-<n>`` lists
    (``research_bib.stale_captures``). The record ``links`` binds
    ``works.json`` and every ``annotations-<n>.json`` (inputs) and
    ``links.json`` (output); ``result`` carries ``bib_digest``,
    ``keys_digest`` (``generation_digests``) and the deleted captures.

    A precondition, not a computation: while ``merge`` or any ``bib-<n>`` is
    not current (``_bib_blockers``) the step is ``blocked`` and writes no
    file and no record. Any other failure, ``outline_links`` over the new
    file included, is ``crashed``, recorded with no outputs."""
    blockers = _bib_blockers(ctx, n_domains, current)
    if blockers:
        reason = "links is not computed while a bib is stale: " + "; ".join(blockers)
        return StepResult(status="blocked", blocking=[reason], lines={})
    unit = "links"
    ctx.store.journal("begin", unit=unit)
    rm, rb = _research_merge(ctx), _research_bib(ctx)
    w = ctx.workdir
    domains = list(range(1, n_domains + 1))
    in_rels = [rm.WORKS_REL, *(rb.annotations_rel(n) for n in domains)]
    before = manifest(w, in_rels)

    def crashed(reason: str) -> StepResult:
        step = StepResult(status="crashed", blocking=[reason], lines={"crash": [reason]})
        return _finish(ctx, unit, inputs=before, outputs_rel=[],
                       result={"error": reason}, step=step)

    try:
        works = (_read_json_dict(w / rm.WORKS_REL) or {}).get("works")
        if not isinstance(works, list):
            return crashed(f"links failed: {rm.WORKS_REL} is not a works file")
        records, finals, display, bib_fields_of = [], {}, {}, {}
        for n in domains:
            rec = ctx.store.read_record(f"bib-{n}") or {}
            records.append(rec)
            finals[n] = sorted(set(rec["result"]["final_keys"].values()))
            bib_fields_of[n] = {e["key"]: e["fields"]
                                for e in read_bib_entries(w / rb.bib_rel(n))}
        count: dict[str, int] = {}
        for keys in finals.values():
            for key in keys:
                count[key] = count.get(key, 0) + 1
        for n in domains:           # display values only for the keys held twice
            for key in finals[n]:
                if count[key] > 1 and key not in display:
                    display[key] = rm.display_of(bib_fields_of[n][key])
        obj = rm.links(works, finals, display)
        digests = generation_digests(ctx, domains)
        if digests is None:
            return crashed("links failed: a bib record lost its digests")
        if manifest(w, in_rels) != before:
            return crashed("links failed: its inputs changed during the run")
        rm.write_atomic(w / rm.LINKS_REL, rm.dumps(obj))
        # The outline brief is built from Build's dry dedupe over these bibs
        # (``outline_links``): a failure there fails this step, with its
        # reason, rather than the outline's issue later.
        outline_links(ctx)
        stale = rb.stale_captures(w, records)
        for rel in stale:
            _unlink(w / rel)
    except Exception as exc:     # fail closed: any failure is a recorded crash
        return crashed(f"links failed: {type(exc).__name__}: {exc}")
    result = {"links": len(obj["works"]), "deleted_captures": stale, **digests}
    return _finish(ctx, unit, inputs=before, outputs_rel=[rm.LINKS_REL], result=result,
                   step=StepResult(status="ok", blocking=[], lines={}))


def outline_links(ctx: Ctx) -> dict:
    """The links the Outline planner is shown: what Build will make of the
    domain bibs, so the planner is never shown a key Build removes. Build's dedupe (``dedupe_bib.dedupe_entries``)
    runs dry over the same files in the same order and under the same source
    names as ``step_build``, with no evidence report (the re-stamp comes
    after every merge, so it decides none). Each survivor S is listed when
    two or more domains hold it: a holder is every domain whose
    ``literature-domain-<n>.bib`` holds any key whose survivor is S. That
    includes a survivor that joined two keys each held in one domain, and
    leaves out a work Merge shared that Build leaves in one domain. So the
    result reports Build's truth, not ``links.json``'s.

    An item is ``{"key": S, "title", "first_author", "year", "domains":
    [n, ...], "files": [{"domain", "key"}, ...]}``: the display values come
    from the merged survivor text, and ``files`` names, per file, the key
    that file holds (it differs from S in a file that holds a remapped
    key). A key that dedupe REFUSED to merge (it names two works) is dropped
    whole, with the copy it was split from: the planner cannot cite it
    without naming the wrong work. Chains of remaps are followed by dedupe's
    own ``survivor_of``.

    ``links.json`` must exist (the links step ran) and is otherwise not read.
    Raises ValueError when it is missing or malformed. Sorted by key."""
    rm = _research_merge(ctx)
    w = ctx.workdir
    data = _read_json_dict(w / rm.LINKS_REL)
    if data is None or not isinstance(data.get("works"), list):
        raise ValueError(f"{rm.LINKS_REL} is missing or not a links file")
    chunks = [(Path(rel).name, (w / rel).read_text(encoding="utf-8"))
              for rel in _domain_bib_rels(w)]

    def silent(_line: str) -> None:
        return None

    outcome = dedupe_bib.dedupe_entries(chunks, out=silent, err=silent)
    seen_key = {ident: key for key, ident in outcome.origin.items()}
    # A refusal means one key names two works: citing it names the wrong one
    # for some domain, so the whole key goes, and the key the second work
    # was re-keyed to (which no bib file holds).
    refused = {ident[1] for ident, _new in outcome.refused} | {
        new for _ident, new in outcome.refused}
    held: dict[tuple, set] = {}
    for (source, key), survivor in outcome.survivor_of.items():
        m = _DOMAIN_BIB_RE.match(source)
        if m:
            held.setdefault(survivor, set()).add((int(m.group(1)), key))
    rm_display = rm.display_of
    out = []
    for survivor, files in held.items():
        key = seen_key.get(survivor)
        domains = sorted({n for n, _k in files})
        if key is None or key in refused or len(domains) < 2:
            continue
        shown = rm_display(parse_entry_fields(outcome.seen[key]))
        out.append({"key": key, **shown, "domains": domains,
                    "files": [{"domain": n, "key": k} for n, k in sorted(files)]})
    out.sort(key=lambda item: (item["key"].lower(), item["key"]))
    return {"version": data.get("version", rm.LINKS_VERSION), "works": out}


# ----------------------------------------------------------------------- gaps


def _until_args(until: float | None) -> list[str]:
    """``--until EPOCH`` for a call-bound worker (pipeline.py, PL-55)."""
    return [] if until is None else ["--until", f"{until:.3f}"]


def step_gaps(ctx: Ctx, n_domains: int, until: float | None = None) -> StepResult:
    """``acquire_fulltext.py W --gaps --domains N``. Never blocks: a crash or a
    hard-limit stop is recorded with its verbatim output and the run goes on
    to the barrier, as the skill-driven review did."""
    unit = "gaps"
    ctx.store.journal("begin", unit=unit)
    bibs = _domain_bibs(n_domains)
    inputs = manifest(ctx.workdir, bibs)
    argv = [str(ctx.scripts / "acquire_fulltext.py"), str(ctx.workdir),
            "--gaps", "--domains", str(n_domains), *_until_args(until)]
    rc, out, err = ctx.run(unit, argv)
    parsed = pipeline_parse.parse_gaps(rc, out, err)
    lines = dict(parsed.get("lines") or {})
    result = dict(parsed)
    result.update(returncode=rc, stdout=out, stderr=err)
    if parsed["status"] != "ok":
        lines["crash"] = [_verbatim(rc, out, err)]
        result["suggestions"] = []
    else:
        report = _read_json_dict(ctx.workdir / GAP_REPORT_PATH) or {}
        entries = report.get("entries")
        result["suggestions"] = [
            {k: e.get(k) for k in ("domain", "key", "surname", "year", "title", "suggestions")}
            for e in (entries if isinstance(entries, list) else [])
            if isinstance(e, dict) and isinstance(e.get("suggestions"), list) and e["suggestions"]
        ]
    outputs = [GAP_REPORT_PATH, *_rel_glob(ctx.workdir, FULLTEXT_DIR, ("*.pdf", "*.json"))]
    return _finish(ctx, unit, inputs=inputs, outputs_rel=outputs, result=result,
                   step=StepResult(status="ok", blocking=[], lines=lines))


# -------------------------------------------------------------------- barrier


def _report_extract(report: dict | None) -> dict:
    """What the summary reads from evidence_report.json (the printed summary
    carries the venue check's status but not why)."""
    if not report:
        return {}
    out: dict = {}
    vv = report.get("venue_vetting")
    if isinstance(vv, dict):
        out["venue_vetting"] = {"status": vv.get("status"), "reason": vv.get("reason"),
                                "error": vv.get("error")}
    sn = report.get("status_notice")
    if isinstance(sn, dict):
        out["status_notice"] = {"status": sn.get("status"), "reason": sn.get("reason")}
    ft = report.get("fulltext")
    if isinstance(ft, dict):
        out["fulltext"] = {k: ft.get(k) for k in
                           ("status", "error", "rejected", "deadline", "unbound_records")}
    return out


def barrier_id_inputs(ctx: Ctx, n_domains: int) -> list[str]:
    """The files the barrier's id route reads (PL-70): ``works.json`` and
    each domain's source-ids sidecar. The pipeline's barrier fact compares
    these recorded hashes too (``pipeline._barrier_fact``)."""
    rb, rm = _research_bib(ctx), _research_merge(ctx)
    return [rm.WORKS_REL, *[rb.source_ids_rel(i) for i in range(1, n_domains + 1)]]


def step_barrier(ctx: Ctx, n_domains: int, until: float | None = None) -> StepResult:
    """``evidence_barrier.py W --domains N``. A nonzero exit blocks, with the
    summary's ``error`` line verbatim; exit 0 with output the parser does not
    accept is a crash, which blocks too; ``degraded`` passes with
    ``degraded_by``. Its inputs include ``works.json`` and every domain's
    source-ids sidecar (``barrier_id_inputs``): the barrier's id route reads
    both, and a change to either after it ran runs it again."""
    unit = "barrier"
    ctx.store.journal("begin", unit=unit)
    n = range(1, n_domains + 1)
    read_only = [
        *[f"intermediate_files/json/enrichment_ledger-literature-domain-{i}.json" for i in n],
        *[f"intermediate_files/json/encyclopedia_entries-domain-{i}.json" for i in n],
        *barrier_id_inputs(ctx, n_domains),
        *_rel_glob(ctx.workdir, "intermediate_files/web_captures", ("*.json",)),
        *_rel_glob(ctx.workdir, FULLTEXT_DIR, ("*.pdf", "*.json")),
    ]
    inputs = manifest(ctx.workdir, read_only)
    argv = [str(ctx.scripts / "evidence_barrier.py"), str(ctx.workdir),
            "--domains", str(n_domains), *_until_args(until)]
    rc, out, err = ctx.run(unit, argv)
    parsed = pipeline_parse.parse_barrier(rc, out, err)
    lines = dict(parsed.get("lines") or {})
    result = dict(parsed)
    result.update(returncode=rc, stderr=err)
    result["report_extract"] = _report_extract(_read_json_dict(ctx.workdir / EVIDENCE_REPORT_PATH))
    if parsed["status"] == "ok":
        step = StepResult(status="ok", blocking=[], lines=lines)
    else:
        reason = (lines.get("error") or [parsed.get("reason") or _verbatim(rc, out, err)])[0]
        step = StepResult(status="blocked" if rc != 0 else "crashed", blocking=[reason],
                          lines=lines)
    outputs = [
        *_domain_bibs(n_domains),
        *[f"intermediate_files/json/cleaning_ledger-literature-domain-{i}.json" for i in n],
        EVIDENCE_REPORT_PATH,
        *_rel_glob(ctx.workdir, FULLTEXT_DIR, ("*.txt",)),
    ]
    return _finish(ctx, unit, inputs=inputs, outputs_rel=outputs, result=result, step=step)


# ------------------------------------------------------------ named works


def read_bib_entries(path: Path) -> list[dict]:
    """``{"key", "bib", "fields"}`` per entry of a bib file; ``@comment``,
    ``@string`` and ``@preamble`` blocks are skipped first."""
    path = Path(path)
    text = path.read_text(encoding="utf-8", errors="replace")
    entries = []
    for chunk in split_entries(text):
        if is_verbatim_block(chunk):
            continue
        header = entry_header(chunk)
        if header is None:
            continue
        entries.append({"key": header[1], "bib": path.name, "fields": parse_entry_fields(chunk)})
    return entries


def _folds(raw: str | None) -> set[str]:
    """Case-, punctuation- and accent-free keys of a raw BibTeX value, as it
    stands and with its LaTeX escapes decoded."""
    raw = raw or ""
    return {k for k in (title_key(raw), title_key(clean_bibtex_str(raw))) if k}


_tier_of = pipeline_views.tier_of     # the entry's tier: one owner


def _surname_matches(named_author: str, surname_keys: set[str]) -> bool:
    """A named author ("Risko", "Evan F. Risko", "Risko, Evan") names an
    entry whose first-author surname fold it equals or ends with."""
    text = (named_author or "").strip()
    if "," in text:
        text = text.split(",", 1)[0]
    nk = title_key(text)
    if not nk:
        return False
    return any(nk == sk or nk.endswith(" " + sk) for sk in surname_keys)


def _works(entries: list[dict]) -> list[int]:
    """Union-find root per entry: one work is one entry, one citekey across
    domain files, entries sharing a DOI, or one ``same_work_group``."""
    parent = list(range(len(entries)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[max(ri, rj)] = min(ri, rj)

    by_key: dict[str, int] = {}
    by_doi: dict[str, int] = {}
    for i, e in enumerate(entries):
        if e["key"] in by_key:
            union(i, by_key[e["key"]])
        by_key.setdefault(e["key"], i)
        doi = normalize_doi(e["fields"].get("doi") or "")
        if doi:
            if doi in by_doi:
                union(i, by_doi[doi])
            by_doi.setdefault(doi, i)
    for i, e in enumerate(entries):
        for member in (e["fields"].get("same_work_group") or "").split(","):
            member = member.strip()
            if member in by_key:
                union(i, by_key[member])
    return [find(i) for i in range(len(entries))]


def match_named_work(named: dict, entries: list[dict]) -> dict:
    """The rule: the full title (case and punctuation ignored) or the
    author's surname and the year must match exactly one work; a partial
    title is no match. The title decides when it matches anything; author and
    year are tried only when it matches nothing. The request's DOI is not a
    criterion. The work's tier is its highest-tier member's (None when no
    member carries a tier token).

    Returns ``{"keys": [...], "tier": str | None,
    "status": "matched" | "none" | "ambiguous", "matched_by": "title" |
    "author_year" | None}``; keys and tier are filled only when matched.
    """
    roots = _works(entries)
    named_title = title_key(named.get("title") or "")
    named_year = same_work_year(named.get("year"))

    by_title = set()
    by_author_year = set()
    for i, e in enumerate(entries):
        f = e["fields"]
        if named_title and named_title in _folds(f.get("title")):
            by_title.add(roots[i])
        if named_year and same_work_year(f.get("year")) == named_year:
            surname = first_author_surname(f.get("author"), f.get("editor"))
            if _surname_matches(named.get("author") or "", _folds(surname)):
                by_author_year.add(roots[i])

    if by_title:
        found, how = by_title, "title"
    elif by_author_year:
        found, how = by_author_year, "author_year"
    else:
        return {"keys": [], "tier": None, "status": "none", "matched_by": None}
    if len(found) > 1:
        return {"keys": [], "tier": None, "status": "ambiguous", "matched_by": how}
    root = next(iter(found))
    members = [e for i, e in enumerate(entries) if roots[i] == root]
    tiers = [t for t in (_tier_of(e["fields"]) for e in members) if t]
    tier = max(tiers, key=lambda t: TIER_RANK[t]) if tiers else None
    keys = sorted({e["key"] for e in members})
    return {"keys": keys, "tier": tier, "status": "matched", "matched_by": how}


def _description_part(description: str | None) -> str:
    text = (description or "").strip()
    if not text:
        return ""
    text = re.sub(r"[ \t]*(?:\r\n|\r|\n)+[ \t]*", " ", text)
    for quote in ('"', "“", "”", "„"):
        text = text.replace(quote, "'")
    return f'; user\'s description: "{text}"'


def override_line(work: dict, named: dict) -> str | None:
    """The override line for a matched work below the bar, else None."""
    if work.get("status") != "matched" or work.get("tier") in STRONG_TIERS:
        return None
    tier = work.get("tier") or "no tier"
    return (f"{OVERRIDE_PREFIX} {', '.join(work['keys'])} ({tier})"
            f"{_description_part(named.get('description'))}")


def _named_label(named: dict) -> str:
    who = " ".join(str(x) for x in (named.get("author"), named.get("year")) if x)
    title = named.get("title") or ""
    return f'{who}, "{title}"' if who and title else (who or f'"{title}"')


def _top_level_domain_bibs(workdir: Path) -> list[str]:
    found = []
    for p in workdir.glob("literature-domain-*.bib"):
        m = _DOMAIN_BIB_RE.match(p.name)
        if m and p.is_file():
            found.append((int(m.group(1)), p.name))
    return [name for _n, name in sorted(found)]


# ------------------------------------------------------------------ overrides


def step_overrides(ctx: Ctx) -> StepResult:
    """Match every named work of the request against the domain bibs and
    rewrite ``W/tier-overrides.md`` with exactly this request's lines (an
    empty file when there are none). Never blocks."""
    unit = "overrides"
    ctx.store.journal("begin", unit=unit)
    lines: dict = {}
    bibs = _top_level_domain_bibs(ctx.workdir)
    inputs = manifest(ctx.workdir, [REQUEST_PATH, *bibs])

    named_works: list = []
    request_path = ctx.workdir / REQUEST_PATH
    if request_path.is_file():
        request = _read_json_dict(request_path)
        raw = None if request is None else request.get("named_works") or []
        if not isinstance(raw, list):
            lines["error"] = [f"{REQUEST_PATH} is unreadable; no named work was matched"]
        else:
            named_works = [w for w in raw if isinstance(w, dict)]
            if len(named_works) != len(raw):
                lines.setdefault("error", []).append(
                    f"{REQUEST_PATH}: a named work that is not an object was skipped")

    entries: list[dict] = []
    for bib in bibs:
        entries.extend(read_bib_entries(ctx.workdir / bib))

    works = []
    written = []
    for named in named_works:
        work = match_named_work(named, entries)
        line = override_line(work, named)
        label = _named_label(named)
        if line is not None:
            written.append(line)
            lines.setdefault("below_abstract", []).append(
                f"{label}: {', '.join(work['keys'])} ({work['tier'] or 'no tier'})")
        if work["status"] != "matched":
            what = "no work matches" if work["status"] == "none" else "several works match"
            lines.setdefault("not_identified", []).append(f"{label}: {what}")
        works.append({
            "title": named.get("title"), "author": named.get("author"),
            "year": named.get("year"), "doi": named.get("doi"),
            "description": named.get("description"),
            **work,
            "quote_requested": named.get("quote_requested") is True,
            "line_written": line is not None, "line": line,
            # The test for this flag: no member at FULLTEXT,
            # ABSTRACT, CONTEXT or WEB. For a matched work that is exactly
            # "a line was written".
            "below_abstract": line is not None,
        })
    if written:
        lines["override"] = list(written)

    with open(ctx.workdir / OVERRIDES_PATH, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("".join(f"{line}\n" for line in written))

    result = {"works": works, "lines": lines, "bibs": bibs}
    return _finish(ctx, unit, inputs=inputs, outputs_rel=[OVERRIDES_PATH], result=result,
                   step=StepResult(status="ok", blocking=[], lines=lines))


# =========================================================== build, refs, check

FINDINGS_PATH = f"{PIPELINE_DIR}/findings.json"
WAIVABLE_KINDS = "lint errors carrying a pymarkdown rule id (MDnnn)"

# A pymarkdown finding line: `<file>:<line>:<col>: MDnnn: <message>`. Exactly
# three digits; a line the parser filed as `ERROR citation` never qualifies,
# whatever its quoted text holds (evaluate_blocking also requires the line to
# be among lint's markdown errors).
# The one grammar of a waivable lint line; group 1 is what a waiver matches on.
_WAIVABLE_LINT = r"^(?!ERROR )[^\n]+?:\d+:\d+: (MD\d{3}: [^\n]*)$"
WAIVABLE_LINT_RE = re.compile(_WAIVABLE_LINT)


def waiver_key(line: str) -> str | None:
    """What a lint waiver matches on: an MDnnn line without its path and
    line:col (``MD022: Headings ... [Expected: 1; Actual: 0; Below] (...)``),
    whitespace-trimmed; None for a line no waiver can cover."""
    if not isinstance(line, str):
        return None
    m = WAIVABLE_LINT_RE.match(line.strip())
    return m.group(1).strip() if m else None

# The files whose code decides a check's verdict (R5).
CHECKER_FILES = ("lint_md.py", "check_evidence.py", "check_quotes.py",
                 "generate_bibliography.py", "pipeline_steps.py", "pipeline_parse.py")

_SECTION_GLOB = "synthesis-section-*.md"
_DOMAIN_GLOB = "literature-domain-*.bib"
_VERIFY_PAPER = Path("philosophy-research") / "scripts" / "verify_paper.py"

# dedupe_bib.py's year-conflict line (interfaces.md 1.6), both endings.
_YEAR_CONFLICT_RE = re.compile(
    r"^\s*\[(?:DEDUPE|DEDUPE-DOI)\] year conflict: "
    r"'(?P<k1>[^']+)' \((?P<y1>[^,()]*), [^()]*\) and "
    r"'(?P<k2>[^']+)' \((?P<y2>[^,()]*), [^()]*\)"
    r"(?: share DOI (?P<doi>\S+)| share one citation key)"
    r" - the survivor '(?P<key>[^']+)' keeps ")

# A year conflict's CrossRef year is information for the assembler, never
# the test of a fix: CrossRef's year for a DOI can be the online-first year,
# which is not the citation year (R12; docs/conventions.md).
CROSSREF_YEAR_LABEL = "CrossRef (may be the online-first year)"


def year_conflict_outcome(finding: str, how: str) -> str:
    """The advisory line of a cleared year conflict; ``how`` is "fixed" or
    "left: <reason>"."""
    return f"year conflict: {finding} - {how}"

# ------------------------------------------------------------------ remedies
# The fix instructions of the skill-driven review, rephrased for the
# review-assembler, which has Read, Edit, Write, Grep and Glob and no shell.

_R_LINT_MD = (
    "A Markdown error from the linter; the rule id (MDnnn), line and column are in "
    "the finding. Fix the Markdown there. The References section is in scope: if the "
    "line is a false positive caused by bibliography formatting (italic journal "
    "names, DOI URLs), you may waive it instead: list it under waived with the "
    "finding copied exactly and your reason. Only MDnnn lines can be waived.")
_R_CITE_UNRESOLVED = (
    "A cited work has no References entry: the References step dropped it. Fix the "
    "divergence between the author spelling in the prose and in the merged bib (or "
    "fix the bib entry); the References are regenerated after your edits. Never "
    "delete the citation to silence the check. A primary or legal source (statute, "
    "regulation, treaty, report) needs a bib entry like any other work: add a @misc "
    "entry for it to the merged bib and list it under bib_edits; never remove the "
    "citation.")
_R_CITE_LETTER = (
    "The author has several works that year. Add the letter of the work the claim "
    "is about, judged from the sentence and the entries' titles. Never drop the "
    "citation to silence the check.")
_R_CITE_REPRINT = (
    "The bib is correct as is; do NOT edit it. Fix the prose: cite the one year whose "
    "edition the claim relies on and give the original date in words instead of the "
    "second year (\"Reiman ([1984] 2017)\" becomes \"Reiman (2017), originally "
    "published 1984\").")
_R_CITE_OTHER = (
    "Read which case the line describes before touching anything. Never delete the "
    "citation to silence the check.")
_R_CITE_SKIPPED = (
    "The citation check never ran: the review has no exact `## References` heading "
    "(or the file could not be read). This is not a pass. Make sure the References "
    "section's heading reads exactly `## References`; never write References lines "
    "by hand, since the References step regenerates them.")
_R_CHECKER = (
    "A checker did not run to completion, so its findings are unknown. This is not "
    "something to fix in the review: do not edit the review or the bib for it.")
_R_BUILD = (
    "The build step did not complete. Do not edit around it; the run reports it.")
_R_KEY_REFUSED = (
    "Build kept apart two different works that were given this one key (the same "
    "author and year), so the bibliography now holds both, under the two keys "
    "named. Read every passage that cites this author and year and make sure the "
    "prose names the work it means (its title, where the year alone cannot tell "
    "them apart). Then list this finding under fixed, or under left with your reason.")
_R_HEADING = (
    "The heading normalizer did not run. Read the review and check its heading "
    "structure: `## Section N: Title` for body sections, `### N.M Title` for "
    "subsections; Introduction and Conclusion stay unnumbered.")
_R_QUOTE_TEXT = (
    "The quoted words are not in the work's text, or are in a form the gate refuses. "
    "Correct the quotation against the text the entry's fulltext_file names (find "
    "the passage with Grep), or cut the quotation.")
_R_QUOTE_LICENCE = (
    "The work no longer has a verified full text (the line says why). Cut the "
    "quotation, and check the sentences around it against what the work's tier now "
    "licenses.")
_R_QUOTE_PAGE = (
    "Drop the page locator or correct it to the page the text gives; never cut the "
    "quotation for it. A roman-numeral or otherwise unrecognized locator: drop it.")
_R_QUOTE_UNCLOSED = (
    "Close the quotation mark where the quotation ends, or remove it; the gate then "
    "checks the quotation.")
_R_QUOTE_UNCITED_FT = (
    "The quoted words are also in the full text of the work the line names (several "
    "works when it names several), at the place it gives. Decide which work, if any, "
    "the words quote. A named work: cite only that work. A work the line does not "
    "name (a named work may itself quote it): cite that work instead. None (the "
    "review's own question or phrase, a match by chance): leave it. If the same line "
    "came back after an earlier round cited the work, the citation is not in the "
    "quotation's sentence or the next one in its paragraph: move it there.")
_R_QUOTE_UNCITED = (
    "Decide whether the words quote a work. If they do, add its citation. A question, "
    "a scare quote or the review's own phrase stays as it is.")
_R_QUOTE_CAP = "Shorten the quotation where you can. It does not block."
_R_WORKFLOW = (
    "Read the sentence. One that is about the literature and only shares a word "
    "(\"the orchestrator of the plot, on Aristotle's account\") stays as it is. "
    "Otherwise rewrite it for the reader, keeping any disclosure in a reader-facing "
    "form (\"this review did not verify that account\").")
_R_PRONOUN = (
    "If the pronoun refers to a cited author and no text the review was given uses "
    "it for that author, replace it with the surname or \"they\". A pronoun for anyone "
    "else (a hypothetical agent, a character) stays.")
_R_COLLISION = (
    "Works share an author surname and year and the prose does not say which one it "
    "cites. Read the sentences that cite that author and year, and the titles and "
    "authors of the entries the line names. If the prose cites only one of them, make "
    "the citation name it unambiguously: the full author list, the year letter, or "
    "\"et al.\" for three or more authors. If the prose really cites every work the "
    "line names, leave it and list the line under left with your reason. Never delete "
    "a References line by hand: the References step brings it back.")
_R_LETTER = (
    "Do not change the letter in the prose, the bib or the References: the next "
    "References run would undo a prose change and keep the wrong work. The line goes "
    "into the summary verbatim.")
_R_SAME_WORK = (
    "Leave same_work_group pairs alone; do not merge them in the bib. The prose "
    "should treat the entries as one work or distinguish the editions explicitly.")
_R_RETRACTED = (
    "Confirm that each listed sentence, or the passage around it, states the work's "
    "status, and report every sentence under retracted_status.")


def _r_year(conflict: dict) -> str:
    y = conflict.get("crossref_year")
    key = conflict.get("key") or "(see the finding)"
    crossref = (f"{CROSSREF_YEAR_LABEL}: {y} for DOI {conflict.get('doi')}" if y is not None
                else f"{CROSSREF_YEAR_LABEL}: no year (the work has no DOI, or CrossRef "
                     "gave none)")
    return ("Two merged entries carry different years. Decide the citation year of the "
            f"surviving entry '{key}' from the entries, the prose and the source. "
            f"{crossref}; that year is information, not the answer, since a CrossRef "
            "year can be the online-first year rather than the citation year. If the "
            "merged bib's year is wrong, fix its year field (edit only that field), make "
            "the prose cite that year, list the edit under bib_edits and this line under "
            "fixed. If the year is right, list this line under left with your reason. "
            "The finding blocks until you do one of the two.")


def _citation_remedy(line: str) -> str:
    if "does not resolve" in line:
        return _R_CITE_UNRESOLVED
    if "without its letter" in line:
        return _R_CITE_LETTER
    if "reprint form" in line:
        return _R_CITE_REPRINT
    return _R_CITE_OTHER


def _quote_remedy(line: str) -> str:
    for prefix, remedy in (("FAIL verbatim", _R_QUOTE_TEXT), ("FAIL bracket", _R_QUOTE_TEXT),
                           ("FAIL ellipsis", _R_QUOTE_TEXT),
                           ("FAIL licence-lost", _R_QUOTE_LICENCE),
                           ("FAIL unclosed-quote", _R_QUOTE_UNCLOSED),
                           ("FIX page", _R_QUOTE_PAGE),
                           ("WARN uncited-fulltext", _R_QUOTE_UNCITED_FT),
                           ("WARN uncited", _R_QUOTE_UNCITED), ("WARN cap", _R_QUOTE_CAP)):
        if line.startswith(prefix + ":"):
            return remedy
    return ""


def _lint_warn_remedy(line: str) -> str:
    if "workflow language in review prose" in line:
        return _R_WORKFLOW
    if "gendered pronoun" in line:
        return _R_PRONOUN
    return ""


# ------------------------------------------------------------- paths, digest


def _review_rel(ctx: Ctx) -> str:
    return f"literature-review-{ctx.name}.md"


def _merged_rel(ctx: Ctx) -> str:
    return f"literature-{ctx.name}.bib"


def _domain_bib_rels(workdir: Path, revision: bool = False) -> list[str]:
    """Every ``literature-domain-*.bib`` at the top level (in a revision:
    under ``intermediate_files/``, where Deliver put them), relative to the
    folder: a plain glob, so an oddly named new bib still enters the check's
    manifest."""
    base = Path(workdir) / INTERMEDIATE if revision else Path(workdir)
    prefix = f"{INTERMEDIATE}/" if revision else ""
    return sorted(prefix + p.name for p in base.glob(_DOMAIN_GLOB) if p.is_file())


def _overrides_rel(revision: bool = False) -> str:
    return f"{INTERMEDIATE}/{OVERRIDES_PATH}" if revision else OVERRIDES_PATH


def check_inputs(ctx: Ctx, revision: bool = False) -> dict[str, str]:
    """Path -> sha256 of every file a check reads (R5): the review, the merged
    bib, every domain bib, the override file, the evidence report and every
    full-text ``.txt``. Compared as a whole dict, so a new, deleted or
    changed file all make a check stale.

    ``revision``: the check of a revised, delivered review (R8, R12). The bib
    at ``literature-<name>.bib`` is then the track record, and the domain
    bibs and ``tier-overrides.md`` are read under ``intermediate_files/``;
    nothing else changes."""
    rels = [_review_rel(ctx), _merged_rel(ctx), *_domain_bib_rels(ctx.workdir, revision),
            _overrides_rel(revision), EVIDENCE_REPORT_PATH,
            *_rel_glob(ctx.workdir, FULLTEXT_DIR, ("*.txt",))]
    return manifest(ctx.workdir, rels)


def checker_digest(ctx: Ctx) -> str:
    """sha256 over the names and bytes of the code that judges a check."""
    h = hashlib.sha256()
    for name in CHECKER_FILES:
        path = Path(ctx.scripts) / name
        try:
            data = path.read_bytes()
        except OSError:
            data = None
        h.update(name.encode("utf-8") + b"\0")
        if data is None:
            h.update(b"missing\0")
        else:
            h.update(str(len(data)).encode("ascii") + b"\0" + data)
    return h.hexdigest()


def _write_json_atomic(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    tmp.replace(path)


# ---------------------------------------------------------------------- build


def apply_key_remaps(text: str, remaps: list) -> tuple[str, list[str]]:
    """Add each remap's survivor to an override line that lists the removed
    key and not the survivor. The survivor joins
    the key list, before the tier's `` (``; every other line is unchanged.
    Returns the new text and the lines that changed (new form)."""
    out_lines = []
    changed = []
    for line in text.split("\n"):
        if line.startswith(OVERRIDE_PREFIX):
            body = line[len(OVERRIDE_PREFIX):]
            head, sep, tail = body.partition(" (")
            keys = [k.strip() for k in head.split(",") if k.strip()]
            new_keys = list(keys)
            for removed, survivor in remaps:
                if removed in new_keys and survivor not in new_keys:
                    new_keys.append(survivor)
            if new_keys != keys:
                line = f"{OVERRIDE_PREFIX} {', '.join(new_keys)}{sep}{tail}"
                changed.append(line)
        out_lines.append(line)
    return "\n".join(out_lines), changed


def _parse_year_conflict(line: str) -> dict:
    m = _YEAR_CONFLICT_RE.match(line)
    if not m:   # fail closed: an unparsed conflict can only clear by hand
        return {"finding": line.strip(), "key": None, "years": [], "doi": None}
    return {"finding": line.strip(), "key": m.group("key"),
            "years": [m.group("y1"), m.group("y2")], "doi": m.group("doi")}


def step_build(ctx: Ctx, title: str) -> StepResult:
    """Assemble the review, normalize its headings, dedupe the domain bibs into
    the merged bib (with the evidence report), add each ``[KEY-REMAP]``
    survivor to ``tier-overrides.md``, and ask CrossRef (``verify_paper.py
    --doi``) for the year of every year conflict. Whether Build may run at
    all is the caller's ``build_done`` flag (R4), not this function's.

    A crash of the assembler or of dedupe is ``crashed``. A heading
    normalizer that fails is recorded under ``heading_errors``, which Check
    blocks on. Year conflicts and refused same-key merges (``key_refused``,
    ``[source, key, new_key]``) are recorded for Check to judge."""
    unit = "build"
    ctx.store.journal("begin", unit=unit)
    w = ctx.workdir
    review, merged = _review_rel(ctx), _merged_rel(ctx)
    sections = sorted(p.name for p in w.glob(_SECTION_GLOB) if p.is_file())
    bibs = _domain_bib_rels(w)
    inputs = manifest(w, [*sections, *bibs, EVIDENCE_REPORT_PATH])
    outputs = [review, merged, OVERRIDES_PATH]
    result: dict = {"title": title, "sections": sections, "domain_bibs": bibs,
                    "heading_errors": [], "year_conflicts": [], "key_remaps": [],
                    "key_refused": [],
                    "overrides_changed": [], "fulltext_lost": [], "assemble_warnings": []}

    def crashed(script: str, parsed: dict) -> StepResult:
        reason = f"{script} crashed: {parsed.get('reason')}"
        return _finish(ctx, unit, inputs=inputs, outputs_rel=outputs, result=result,
                       step=StepResult(status="crashed", blocking=[reason],
                                       lines={"crash": [reason]}))

    rc, out, err = ctx.run("build-assemble", [
        str(ctx.scripts / "assemble_review.py"), str(w / review), "--title", title,
        *[str(w / s) for s in sections]])
    assemble = pipeline_parse.parse_assemble(rc, out, err)
    result["assemble"] = {**assemble, "returncode": rc}
    if assemble["status"] not in ("ok", "needs_fix"):
        return crashed("assemble_review.py", assemble)
    result["assemble_warnings"] = list(assemble["lines"].get("warning", []))

    rc, out, err = ctx.run("build-headings", [
        str(ctx.scripts / "normalize_headings.py"), str(w / review)])
    headings = pipeline_parse.parse_headings(rc, out, err)
    result["headings"] = {**headings, "returncode": rc}
    if headings["status"] != "ok":
        result["heading_errors"] = [f"normalize_headings.py crashed: {headings.get('reason')}"]

    rc, out, err = ctx.run("build-dedupe", [
        str(ctx.scripts / "dedupe_bib.py"), str(w / merged),
        "--evidence-report", str(w / EVIDENCE_REPORT_PATH), *[str(w / b) for b in bibs]])
    dedupe = pipeline_parse.parse_dedupe(rc, out, err)
    result["dedupe"] = {**dedupe, "returncode": rc}
    if dedupe["status"] not in ("ok", "needs_fix"):
        return crashed("dedupe_bib.py", dedupe)
    result["fulltext_lost"] = list(dedupe["lines"].get("fulltext_lost", []))
    remaps = [list(r) for r in dedupe.get("key_remaps") or []]
    result["key_remaps"] = remaps
    # [source, key, new_key] per refused same-key merge (PL-77); Check
    # blocks every citation of either key.
    result["key_refused"] = [list(r) for r in dedupe.get("key_refused") or []]

    overrides = w / OVERRIDES_PATH
    if remaps and overrides.is_file():
        text = overrides.read_text(encoding="utf-8")
        new_text, changed = apply_key_remaps(text, remaps)
        if changed:
            with open(overrides, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(new_text)
        result["overrides_changed"] = changed

    merged_dois = {}
    if (w / merged).is_file():
        merged_dois = {e["key"]: normalize_doi(e["fields"].get("doi") or "")
                       for e in read_bib_entries(w / merged)}
    verify = ctx.scripts.parent.parent / _VERIFY_PAPER
    for i, line in enumerate(dedupe["lines"].get("year_conflict", []), 1):
        conflict = _parse_year_conflict(line)
        doi = normalize_doi(conflict["doi"] or "") or merged_dois.get(conflict["key"] or "") or None
        conflict["doi"] = doi
        conflict["crossref_year"] = None
        conflict["crossref_status"] = "no doi"
        if doi:
            rc, out, err = ctx.run(f"build-verify-{i}", [str(verify), "--doi", doi])
            parsed = pipeline_parse.parse_verify_paper(rc, out, err)
            conflict["crossref_status"] = parsed["status"]
            if parsed["status"] == "ok" and parsed.get("year") is not None:
                conflict["crossref_year"] = parsed["year"]
        result["year_conflicts"].append(conflict)

    return _finish(ctx, unit, inputs=inputs, outputs_rel=outputs, result=result,
                   step=StepResult(status="ok", blocking=[], lines={
                       "fulltext_lost": result["fulltext_lost"],
                       "assemble_warning": result["assemble_warnings"]}))


# ----------------------------------------------------------------------- refs


def step_refs(ctx: Ctx, n: int, revision: bool = False) -> StepResult:
    """``generate_bibliography.py`` on the review and the merged bib (round
    ``n``; raw streams under ``refs-<n>``). Collisions are findings for
    Check, not a failure of this step; a crash or a refusal is ``crashed``.
    In a revision the bib at the same path is the track record, which the
    script reads as well (interfaces.md 8.17): only the record says so."""
    unit = "refs"
    ctx.store.journal("begin", unit=unit, round=n)
    review, merged = _review_rel(ctx), _merged_rel(ctx)
    inputs = manifest(ctx.workdir, [merged])
    rc, out, err = ctx.run(f"refs-{n}", [str(ctx.scripts / "generate_bibliography.py"),
                                         str(ctx.workdir / review), str(ctx.workdir / merged)])
    parsed = pipeline_parse.parse_bibliography(rc, out, err)
    result = dict(parsed)
    result.update(returncode=rc, round=n, step_name=f"refs-{n}", revision=revision)
    if parsed["status"] in ("ok", "needs_fix"):
        step = StepResult(status="ok", blocking=[], lines=dict(parsed["lines"]))
    else:
        reason = f"generate_bibliography.py {parsed['status']}: {parsed.get('reason')}"
        step = StepResult(status="crashed", blocking=[reason], lines=dict(parsed["lines"]))
    return _finish(ctx, unit, inputs=inputs, outputs_rel=[review], result=result, step=step)


# --------------------------------------------------------------------- check


def _same(a, b) -> bool:
    return isinstance(a, str) and isinstance(b, str) and a.strip() == b.strip()


def _year_outcome(finding: str, assembler_reports: list) -> str | None:
    """How the assembler ended a year conflict: "fixed" or "left: <reason>"
    from the LATEST report that lists it (under ``fixed``, or under ``left``
    with a non-empty reason; ``fixed`` first within one report); None when
    no report does."""
    outcome = None
    for r in assembler_reports or []:
        if not isinstance(r, dict):
            continue
        if any(isinstance(f, str) and _same(f, finding) for f in r.get("fixed") or []):
            outcome = "fixed"
            continue
        for x in r.get("left") or []:
            if (isinstance(x, dict) and _same(x.get("finding"), finding)
                    and isinstance(x.get("reason"), str) and x["reason"].strip()):
                outcome = f"left: {x['reason'].strip()}"
                break
    return outcome


def key_refused_finding(source: str, key: str, new: str) -> str:
    """The Check finding for one refused same-key merge (PL-77)."""
    return (f"key {key} named two works ({source} kept as {new}); "
            f"cite one of `{key}`, `{new}`")


def _final_key(key: str, remaps: list) -> str:
    """Where ``key`` ended after Build's remaps (chains followed)."""
    table = {r[0]: r[1] for r in remaps or [] if isinstance(r, (list, tuple)) and len(r) == 2}
    hops = 0
    while key in table and hops <= len(table):
        key, hops = table[key], hops + 1
    return key


def _findings(*, lint: dict, evidence: dict, quotes: dict, build: dict | None,
              refs: dict | None, waivers: list,
              assembler_reports: list,
              cited: set | None = None) -> tuple[list[dict], list[dict], list[dict]]:
    """(blocking, advisory, waivers applied), each finding
    ``{"source", "finding", "remedy"}`` (a year conflict also carries
    ``crossref_year`` and ``crossref_label``). ``cited`` is the set of keys
    the review cites against the merged bib, None when unknown."""
    blocking: list[dict] = []
    advisory: list[dict] = []
    applied: list[dict] = []

    def add(bucket, source, finding, remedy="", **extra):
        if not any(f["source"] == source and f["finding"] == finding for f in bucket):
            bucket.append({"source": source, "finding": finding, "remedy": remedy, **extra})

    lint_lines = lint.get("lines") or {}
    valid_waivers = [w for w in waivers or [] if isinstance(w, dict)
                     and isinstance(w.get("reason"), str) and w["reason"].strip()
                     and isinstance(w.get("finding"), str)]
    # A waiver matches on the rule and its message, never on the path or
    # the line:col: a later edit shifts lines, and a revision renames
    # the review. Each waiver covers one line, so a further problem of the
    # same kind still blocks. Accepted residual: once a waived line is fixed,
    # its waiver can cover a new line with the same rule and message. MDnnn
    # lines are Markdown formatting only; citation errors and quotation
    # findings are never waivable, so no accuracy gate depends on this.
    # The same line waived again in a later round is one waiver, not two.
    unused, seen = [], set()
    for w in valid_waivers:
        if waiver_key(w["finding"]) is not None and w["finding"].strip() not in seen:
            seen.add(w["finding"].strip())
            unused.append(w)
    for line in lint_lines.get("markdown_error", []):
        key = waiver_key(line)
        waiver = next((w for w in unused if key is not None
                       and waiver_key(w["finding"]) == key), None)
        if waiver is not None:
            unused.remove(waiver)
            applied.append({"finding": line, "reason": waiver["reason"]})
        else:
            add(blocking, "lint", line, _R_LINT_MD)
    for line in lint_lines.get("citation_error", []):
        add(blocking, "citation", line, _citation_remedy(line))
    if lint.get("citation_check_skipped"):
        for line in lint_lines.get("skipped", []) or ["citation-check: skipped"]:
            add(blocking, "citation", line, _R_CITE_SKIPPED)
    elif lint.get("status") == "crashed":
        add(blocking, "checker", f"lint_md.py crashed: {lint.get('reason')}", _R_CHECKER)
    for line in lint_lines.get("warning", []):
        add(advisory, "lint", line, _lint_warn_remedy(line))

    if evidence.get("status") == "crashed":
        add(blocking, "checker", f"check_evidence.py crashed: {evidence.get('reason')}",
            _R_CHECKER)
    ev_lines = evidence.get("lines") or {}
    for line in ev_lines.get("check", []):
        add(advisory, "evidence", line,
            _R_RETRACTED if line.startswith("CHECK retracted-cited:") else "")
    for line in ev_lines.get("warning", []):
        add(advisory, "evidence", line, "")

    q_lines = quotes.get("lines") or {}
    for line in [*q_lines.get("fail", []), *q_lines.get("fix", [])]:
        add(blocking, "quotes", line, _quote_remedy(line))
    if quotes.get("status") == "crashed":
        add(blocking, "checker", f"check_quotes.py crashed: {quotes.get('reason')}", _R_CHECKER)
    for line in q_lines.get("warn", []):
        add(advisory, "quotes", line, _quote_remedy(line))

    if refs is not None:
        if refs.get("status") not in ("ok", "needs_fix"):
            add(blocking, "checker",
                f"generate_bibliography.py {refs.get('status')}: {refs.get('reason')}",
                _R_CHECKER)
        r_lines = refs.get("lines") or {}
        for line in r_lines.get("collision", []):
            add(advisory, "references", line, _R_COLLISION if " ambiguous: " in line else "")
        for line in r_lines.get("letter", []):
            add(advisory, "references", line, _R_LETTER)
        for line in r_lines.get("same_work", []):
            add(advisory, "references", line, _R_SAME_WORK)
        for line in r_lines.get("advisory_failed", []):
            add(advisory, "references", line, "")

    if build is not None:
        if build.get("step_status", "ok") != "ok":
            for text in build.get("blocking") or [f"build {build.get('step_status')}"]:
                add(blocking, "build", text, _R_BUILD)
        for text in build.get("heading_errors") or []:
            add(blocking, "build", text, _R_HEADING)
        for line in build.get("fulltext_lost") or []:
            add(advisory, "build", line, "")
        for line in build.get("assemble_warnings") or []:
            add(advisory, "build", line, "")
        for c in build.get("year_conflicts") or []:
            finding = c.get("finding", "")
            how = _year_outcome(finding, assembler_reports)
            if how is None:
                add(blocking, "year", finding, _r_year(c),
                    crossref_year=c.get("crossref_year"), crossref_label=CROSSREF_YEAR_LABEL)
            else:
                add(advisory, "year", year_conflict_outcome(finding, how), "",
                    crossref_year=c.get("crossref_year"), crossref_label=CROSSREF_YEAR_LABEL)
        # A split key never resolves silently (PL-77): a citation of either
        # key, or of where a later merge took either, blocks until an
        # assembler report lists the finding (as a year conflict clears).
        # Citations that could not be read count as cited (fail closed).
        remaps = build.get("key_remaps") or []
        for r in build.get("key_refused") or []:
            if not (isinstance(r, (list, tuple)) and len(r) == 3):
                add(blocking, "key", f"unreadable key_refused record: {r!r}", _R_BUILD)
                continue
            source, key, new = r
            keys = {key, new, _final_key(key, remaps), _final_key(new, remaps)}
            if cited is not None and not keys & cited:
                continue
            finding = key_refused_finding(source, key, new)
            how = _year_outcome(finding, assembler_reports)
            if how is None:
                add(blocking, "key", finding, _R_KEY_REFUSED)
            else:
                add(advisory, "key", f"{finding} - {how}", "")
    return blocking, advisory, applied


def evaluate_blocking(*, lint: dict, evidence: dict, quotes: dict, build: dict | None,
                      refs: dict | None, waivers: list[dict],
                      assembler_reports: list[dict],
                      cited: set | None = None) -> tuple[list[str], list[str]]:
    """(blocking, advisory) finding texts; pure. The rules (R6, R12): an
    unwaived lint error (a waiver counts only for an MDnnn line, with a
    reason, matched on ``waiver_key``: rule and message, not path or
    position; one waiver per line), any ``ERROR citation``, a skipped citation
    check, a quotation ``FAIL`` or ``FIX``, a crashed checker or References
    step, a Build crash or heading error, and a year conflict until an
    assembler report lists it under ``fixed`` or under ``left`` with a
    reason; it then goes to the advisory list as ``year_conflict_outcome``.
    A year conflict never depends on the merged bib's year or on CrossRef's.
    A refused same-key merge (Build's ``key_refused``) blocks when the review
    cites either key (``cited``; None, unknown, counts as cited), and clears
    the same way a year conflict does.
    ``CHECK``, ``WARN``, ``[COLLISION]``, ``[LETTER]``, ``[SAME-WORK]`` and
    ``[FULLTEXT-LOST]`` lines never block."""
    blocking, advisory, _applied = _findings(
        lint=lint, evidence=evidence, quotes=quotes, build=build, refs=refs,
        waivers=waivers, assembler_reports=assembler_reports, cited=cited)
    return [f["finding"] for f in blocking], [f["finding"] for f in advisory]


def _record_result(ctx: Ctx, unit: str) -> dict | None:
    try:
        rec = ctx.store.read_record(unit)
    except Exception:  # an unreadable record is no record
        return None
    result = rec.get("result") if isinstance(rec, dict) else None
    return result if isinstance(result, dict) else None


def step_check(ctx: Ctx, n: int, waivers: list[dict],
               assembler_reports: list[dict], revision: bool = False) -> StepResult:
    """Lint, the telemetry checker and the quotation gate on the review and
    the merged bib (round ``n``: raw streams ``lint-<n>``, ``evidence-<n>``,
    ``quotes-<n>``). The record's ``inputs`` is ``check_inputs`` taken before
    the checkers ran; an input that changes while they run is a crash. Writes
    ``findings.json``, the assembler's work list. ``revision``: the paths of
    ``check_inputs(ctx, revision=True)``."""
    unit = "check"
    ctx.store.journal("begin", unit=unit, round=n)
    w = ctx.workdir
    review, merged = _review_rel(ctx), _merged_rel(ctx)
    inputs = check_inputs(ctx, revision)
    digest = checker_digest(ctx)
    result: dict = {"round": n, "checker_digest": digest, "lint": None, "evidence": None,
                    "quotes": None, "advisory": [], "waivers_applied": [], "revision": revision}

    missing = [rel for rel in (review, merged, EVIDENCE_REPORT_PATH) if inputs[rel] == "missing"]
    if not _domain_bib_rels(w, revision):
        missing.append(f"{INTERMEDIATE}/{_DOMAIN_GLOB}" if revision else _DOMAIN_GLOB)
    if missing:
        blocking = [{"source": "checker", "finding": f"required input missing: {rel}",
                     "remedy": _R_CHECKER} for rel in missing]
        return _close_check(ctx, n, inputs, result, blocking, [], "crashed")

    rc, out, err = ctx.run(f"lint-{n}", [str(ctx.scripts / "lint_md.py"), str(w / review)])
    lint = {**pipeline_parse.parse_lint(rc, out, err), "returncode": rc}
    rc, out, err = ctx.run(f"evidence-{n}", [
        str(ctx.scripts / "check_evidence.py"), str(w / review), str(w / merged),
        "--overrides", str(w / _overrides_rel(revision))])
    evidence = {**pipeline_parse.parse_check_evidence(rc, out, err), "returncode": rc}
    rc, out, err = ctx.run(f"quotes-{n}", [
        str(ctx.scripts / "check_quotes.py"), str(w / review), str(w / merged),
        "--workdir", str(w), "--evidence-report", str(w / EVIDENCE_REPORT_PATH)])
    quotes = {**pipeline_parse.parse_quotes(rc, out, err), "returncode": rc}
    result.update(lint=lint, evidence=evidence, quotes=quotes)

    build = _record_result(ctx, "build")
    blocking, advisory, applied = _findings(
        lint=lint, evidence=evidence, quotes=quotes, build=build,
        refs=_record_result(ctx, "refs"),
        waivers=waivers, assembler_reports=assembler_reports,
        cited=_cited_keys(w / review, w / merged) if (build or {}).get("key_refused") else None)
    result["waivers_applied"] = applied
    crashed = any(p["status"] == "crashed" for p in (lint, evidence, quotes))
    if check_inputs(ctx, revision) != inputs:
        crashed = True
        blocking.append({"source": "checker", "finding": "an input of the check changed "
                         "while the checkers ran", "remedy": _R_CHECKER})
    status = "crashed" if crashed else ("blocked" if blocking else "ok")
    return _close_check(ctx, n, inputs, result, blocking, advisory, status)


def _cited_keys(review: Path, merged: Path) -> set | None:
    """The keys the review cites against the merged bib, as References
    matches them (``pipeline_summary.cited_keys``), read from the bytes this
    check reads; None on ANY read, decode, parse or matcher failure (the
    caller then counts every key as cited)."""
    import pipeline_summary  # noqa: PLC0415 (it imports this module lazily)
    try:
        text = review.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    bib = pipeline_summary.load_bib(merged)
    if bib is None:
        return None
    try:
        return pipeline_summary.cited_keys(text, bib)
    except Exception:  # noqa: BLE001 (any matcher failure: every key counts as cited)
        return None


def _close_check(ctx: Ctx, n: int, inputs: dict, result: dict, blocking: list[dict],
                 advisory: list[dict], status: str) -> StepResult:
    _write_json_atomic(ctx.workdir / FINDINGS_PATH, {
        "round": n, "blocking": blocking, "advisory": advisory,
        "waivable_kinds": WAIVABLE_KINDS})
    texts = [f["finding"] for f in blocking]
    result = dict(result, advisory=[f["finding"] for f in advisory],
                  findings_path=FINDINGS_PATH)
    result["step_status"] = status
    result["blocking"] = texts
    ctx.store.write_record("check", inputs=inputs, outputs={}, result=result)
    ctx.store.journal("end", unit="check", status=status)
    return StepResult(status=status, blocking=texts,
                      lines={"blocking": texts, "advisory": result["advisory"]})


def check_is_clean_and_current(ctx: Ctx, revision: bool = False) -> bool:
    """The check record exists, ran clean with no blocking finding, was judged
    by today's checker code, and ``check_inputs`` recomputed now equals its
    manifest exactly (R5). ``revision``: with the revision's paths."""
    try:
        rec = ctx.store.read_record("check")
    except Exception:
        return False
    if not isinstance(rec, dict) or not isinstance(rec.get("result"), dict):
        return False
    res = rec["result"]
    if res.get("step_status") != "ok" or res.get("blocking"):
        return False
    if res.get("checker_digest") != checker_digest(ctx):
        return False
    return rec.get("inputs") == check_inputs(ctx, revision)


# ==================================================================== deliver
#
# Deliver is three steps (R12): split, clean-up, render. Each is safe to run
# again when the caller's flag (split_done, cleanup_done, rendered_done) was
# not set, and none sets a flag itself (R4). The review Markdown never
# changes: each step hashes it before and after and blocks on a difference.

INTENT_UNIT = "deliver-intent"
INTERMEDIATE = "intermediate_files"

# Stray API results at the workspace root, by targeted prefix (never a bare
# *.json).
STRAY_JSON_PATTERNS = (
    "philpapers_*.json", "pp_*.json", "s2_*.json", "openalex_*.json", "stage3_*.json",
    "arxiv_*.json", "core_*.json", "sep_*.json", "iep_*.json", "cites_*.json",
    "recommendations_*.json", "verify_*.json", "encyclopedia_entries-*.json")
STRAY_BIB_PATTERN = "literature-domain-*.bib"
INTERMEDIATE_FILES = ("lit-review-plan.md", "task-progress.md", "synthesis-outline.md")
INTERMEDIATE_PATTERNS = ("synthesis-section-*.md", "literature-domain-*.bib")
# The safety net's keep list: the skill-driven review's, plus the PDF (interfaces.md 8.7).
KEEP_PATTERNS = ("literature-review-*.md", "literature-review-*.docx",
                 "literature-review-*.pdf", "literature-*.bib", "research-notes-*.md",
                 INTERMEDIATE)
# Empty directories at the workspace root that are never removed.
KEEP_EMPTY_DIRS = frozenset({"reviews", "tests", "docs"})


def relocated(ctx: Ctx, rel_path: str) -> str:
    """Where a file checked before Deliver lives after Deliver, relative to
    the review folder (R5): the review stays; the merged bib is the split's
    backup ``intermediate_files/literature-<name>-merged.bib``; a domain bib
    and ``tier-overrides.md`` move into ``intermediate_files/``; a path
    already under ``intermediate_files/`` (the evidence report, the full
    texts) stays."""
    rel = Path(rel_path).as_posix()
    if rel == _merged_rel(ctx):
        return f"{INTERMEDIATE}/literature-{ctx.name}-merged.bib"
    if "/" not in rel and (rel == OVERRIDES_PATH or fnmatch.fnmatchcase(rel, _DOMAIN_GLOB)):
        return f"{INTERMEDIATE}/{rel}"
    return rel


def _review_hash(ctx: Ctx) -> str:
    return sha256_file(ctx.workdir / _review_rel(ctx))


def _next_step_name(ctx: Ctx, base: str) -> str:
    """``<base>-<k>`` with k one past the highest saved run: a Deliver step
    that runs again never overwrites its earlier raw streams (R11)."""
    steps = ctx.workdir / PIPELINE_DIR / "steps"
    pat = re.compile(rf"^{re.escape(base)}-(\d+)\.(?:out|err)$")
    k = 0
    if steps.is_dir():
        for p in steps.iterdir():
            m = pat.match(p.name)
            if m:
                k = max(k, int(m.group(1)))
    return f"{base}-{k + 1}"


def _intent(ctx: Ctx) -> dict | None:
    try:
        rec = ctx.store.read_record(INTENT_UNIT)
    except Exception:  # an unreadable intent is no intent
        return None
    if (isinstance(rec, dict) and isinstance(rec.get("inputs"), dict)
            and isinstance(rec.get("result"), dict)):
        return rec
    return None


def check_identity(rec: dict) -> str:
    """sha256 of a check record's whole content (canonical JSON): the
    deliver-intent names the one check it was written from."""
    text = json.dumps(rec, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_intent(ctx: Ctx, check: dict) -> None:
    """The ``deliver-intent`` record from a clean, current check record:
    inputs = the check's manifest, verbatim; result = the review path and
    hash, today's ``checker_digest`` and the check record's identity, which
    Publish verifies again."""
    review = _review_rel(ctx)
    ctx.store.write_record(INTENT_UNIT, inputs=dict(check["inputs"]), outputs={}, result={
        "review": review, "review_sha256": check["inputs"][review],
        "checker_digest": checker_digest(ctx), "check_sha256": check_identity(check)})


def checked_mismatches(ctx: Ctx, inputs: dict, revision: bool = False) -> list[str]:
    """Entries of a checked manifest whose bytes are not where they must be.
    One expected location per entry: when a file exists at the ``relocated``
    path, that file must hold the checked bytes; only when nothing is there
    may the original path hold them. An entry recorded as missing must be
    missing at both. ``revision``: nothing was relocated, so only the
    original path counts (a revised folder still holds the old merged-bib
    backup, which is not the track record that was checked)."""
    bad = []
    for rel, digest in sorted(inputs.items()):
        where = rel if revision else relocated(ctx, rel)
        moved = sha256_file(ctx.workdir / where) if where != rel else MISSING
        if moved != MISSING:
            if moved != digest:
                bad.append(rel)
        elif sha256_file(ctx.workdir / rel) != digest:
            bad.append(rel)
    return bad


def _intent_mismatches(ctx: Ctx, intent: dict) -> list[str]:
    return checked_mismatches(ctx, intent["inputs"])


def _deliver_finish(ctx: Ctx, unit: str, *, before: str, outputs: dict, result: dict,
                    status: str, blocking: list[str], lines: dict) -> StepResult:
    """Record and journal a Deliver step; a review whose hash changed during
    the step blocks it, whatever else happened."""
    after = _review_hash(ctx)
    blocking = list(blocking)
    if after != before:
        status = "blocked"
        blocking.append(f"the review {_review_rel(ctx)} changed during {unit}")
    result = dict(result, review_sha256_before=before, review_sha256_after=after,
                  step_status=status, blocking=blocking)
    ctx.store.write_record(unit, inputs={_review_rel(ctx): before}, outputs=outputs,
                           result=result)
    ctx.store.journal("end", unit=unit, status=status)
    return StepResult(status=status, blocking=blocking, lines=lines)


# ---------------------------------------------------------------------- split


def step_split(ctx: Ctx) -> StepResult:
    """``split_delivery.py <merged bib> --plan <plan>``, with the ``build``
    record's ``key_remaps`` (``--remap``) and refused keys (``--refused``),
    through which the split delivers the key tokens of notes and
    KEY_POSITIONS.

    Bound to a clean check first. When the check is clean and current now,
    the record ``deliver-intent`` is (re)written (``write_intent``). When
    it is not (a resumed Deliver: files may have moved, so the check cannot
    be current), an existing intent must still hold under
    ``checked_mismatches``: one expected location per entry. Otherwise the
    step blocks and runs nothing.

    An "already split" refusal (the split ran before) is recovered once:
    the saved merged bib, if it holds the checked bytes, is copied back over
    ``literature-<name>.bib`` and the split runs again. Exit 1 (nothing
    written) blocks; ``SPLIT-ERROR`` / ``SPLIT-NOTICE`` lines are kept
    verbatim and do not block; any other unreadable answer is a crash."""
    unit = "split"
    ctx.store.journal("begin", unit=unit)
    w = ctx.workdir
    review, merged = _review_rel(ctx), _merged_rel(ctx)
    before = _review_hash(ctx)
    backup = relocated(ctx, merged)
    result: dict = {"review": review, "intent": None, "recovered_already_split": False,
                    "runs": [], "split_errors": [], "split_notices": [], "written": []}

    def refuse(reason: str) -> StepResult:
        return _deliver_finish(ctx, unit, before=before, outputs={}, result=result,
                               status="blocked", blocking=[reason], lines={})

    if check_is_clean_and_current(ctx):
        write_intent(ctx, ctx.store.read_record("check"))
        result["intent"] = "written"
    else:
        intent = _intent(ctx)
        if intent is None:
            return refuse("Deliver refused: the check is not clean and current")
        bad = _intent_mismatches(ctx, intent)
        if bad:
            return refuse("Deliver refused: checked files no longer hold the checked bytes: "
                          + ", ".join(bad))
        result["intent"] = "verified"
    checked_merged = _intent(ctx)["inputs"].get(merged)

    argv = [str(ctx.scripts / "split_delivery.py"), str(w / merged),
            "--plan", str(w / "lit-review-plan.md")]
    build = (ctx.store.read_record("build") or {}).get("result") or {}
    for r in build.get("key_remaps") or []:
        if isinstance(r, list) and len(r) == 2:
            argv += ["--remap", str(r[0]), str(r[1])]
    for r in build.get("key_refused") or []:
        if isinstance(r, list) and len(r) == 3:
            argv += ["--refused", str(r[1])]

    def split_once() -> dict:
        name = _next_step_name(ctx, unit)
        rc, out, err = ctx.run(name, argv)
        parsed = pipeline_parse.parse_split(rc, out, err)
        result["runs"].append({"step": name, "returncode": rc, "status": parsed["status"],
                               "reason": parsed.get("reason")})
        return {**parsed, "returncode": rc}

    parsed = split_once()
    if parsed["status"] == "refused" and parsed.get("already_split"):
        if checked_merged is None or sha256_file(w / backup) != checked_merged:
            return refuse(f"the bib was already split and {backup} does not hold the "
                          "checked merged bib: " + (parsed.get("reason") or ""))
        shutil.copyfile(w / backup, w / merged)
        result["recovered_already_split"] = True
        parsed = split_once()

    lines = parsed.get("lines") or {}
    result["split_errors"] = list(lines.get("error") or [])
    result["split_notices"] = list(lines.get("notice") or [])
    result["written"] = list(parsed.get("written") or [])
    result["summary"] = parsed.get("summary")
    out_lines = {"split_error": result["split_errors"], "split_notice": result["split_notices"]}
    outputs = manifest(w, [merged, f"literature-{ctx.name}-annotated.bib",
                           f"research-notes-{ctx.name}.md", backup])

    if parsed["status"] == "refused" and parsed.get("already_split"):
        status, blocking = "blocked", [parsed.get("reason") or "already split"]
    elif parsed["status"] == "crashed" and parsed["returncode"] == 1:
        status = "blocked"
        blocking = [result["split_errors"][0] if result["split_errors"]
                    else f"split_delivery.py wrote nothing: {parsed.get('reason')}"]
    elif parsed["status"] == "crashed":
        status, blocking = "crashed", [f"split_delivery.py crashed: {parsed.get('reason')}"]
    else:   # ok, or refused with a file withheld: deliver what was written
        status, blocking = "ok", []
    return _deliver_finish(ctx, unit, before=before, outputs=outputs, result=result,
                           status=status, blocking=blocking, lines=out_lines)


# -------------------------------------------------------------------- cleanup


def _move(src: Path, dst: Path) -> None:
    """Move one entry. A rename where possible; across file systems (a stray
    from the workspace into a local review folder) a copy under a temporary
    name, renamed into place, then the source removed, so a kill never
    leaves a partial file at ``dst``."""
    try:
        os.rename(src, dst)
        return
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
    if src.is_dir():
        shutil.move(str(src), str(dst))
        return
    tmp = dst.with_name(f".{dst.name}.part")
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)
    os.unlink(src)


def _matches(name: str, patterns) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def step_cleanup(ctx: Ctx) -> StepResult:
    """The clean-up of the skill-driven review, as Python. In order: the review folder's top-level
    ``*.json`` into ``intermediate_files/json/``; ``lit-review-plan.md``
    first, then ``task-progress.md``, ``synthesis-outline.md``, the section
    files and the domain bibs into ``intermediate_files/``; the stray API
    results and domain bibs at the WORKSPACE root into the folder's
    ``intermediate_files/json/`` and ``intermediate_files/``; the safety net
    (every top-level entry not on the keep list, dot-entries excepted as the
    shell glob did); then the empty stray directories at the workspace root.

    Every move is guarded: a source that is gone is skipped, a destination
    that exists is never overwritten (the source stays, and is listed under
    ``skipped``). Nothing moves out of ``intermediate_files/``; symlinks at
    the workspace root stay. Runs no command; safe to repeat; never blocks
    (except when the review's hash changed, which it cannot here)."""
    unit = "cleanup"
    ctx.store.journal("begin", unit=unit)
    w, ws = ctx.workdir, ctx.workspace
    before = _review_hash(ctx)
    inter = w / INTERMEDIATE
    jdir = inter / "json"
    jdir.mkdir(parents=True, exist_ok=True)
    moved: list[dict] = []
    skipped: list[dict] = []

    def label(p: Path) -> str:
        try:
            return p.relative_to(w).as_posix()
        except ValueError:
            return p.as_posix()

    def move(src: Path, dst_dir: Path) -> None:
        dst = dst_dir / src.name
        if not os.path.lexists(src):
            return
        if os.path.lexists(dst):
            skipped.append({"from": label(src), "to": label(dst),
                            "why": "destination exists"})
            return
        _move(src, dst)
        moved.append({"from": label(src), "to": label(dst)})

    def entries(root: Path) -> list[Path]:
        try:
            return sorted(root.iterdir(), key=lambda p: p.name)
        except OSError:
            return []

    # 1. the folder's top-level JSON
    for p in entries(w):
        if fnmatch.fnmatchcase(p.name, "*.json") and p.is_file():
            move(p, jdir)
    # 2. the folder's intermediate files, the plan first
    for name in INTERMEDIATE_FILES:
        if (w / name).is_file():
            move(w / name, inter)
    for pattern in INTERMEDIATE_PATTERNS:
        for p in entries(w):
            if fnmatch.fnmatchcase(p.name, pattern) and p.is_file():
                move(p, inter)
    # 3. strays at the workspace root (after the folder's own files, so a
    #    stray never takes the place of the review's own file)
    if ws.resolve() != w.resolve():
        for p in entries(ws):
            if p.is_symlink() or not p.is_file():
                continue
            if _matches(p.name, STRAY_JSON_PATTERNS):
                move(p, jdir)
            elif fnmatch.fnmatchcase(p.name, STRAY_BIB_PATTERN):
                move(p, inter)
    # 4. the safety net
    for p in entries(w):
        if p.name.startswith(".") or _matches(p.name, KEEP_PATTERNS):
            continue
        move(p, inter)
    # 5. empty stray directories at the workspace root
    removed: list[str] = []
    for p in entries(ws):
        if (p.name.startswith(".") or p.name in KEEP_EMPTY_DIRS or p.is_symlink()
                or not p.is_dir()):
            continue
        if p.resolve() == w.resolve() or w.resolve().is_relative_to(p.resolve()):
            continue
        try:
            if any(p.iterdir()):
                continue
            os.rmdir(p)
        except OSError:
            continue
        removed.append(p.name)

    result = {"moved": moved, "skipped": skipped, "removed_dirs": removed}
    return _deliver_finish(ctx, unit, before=before, outputs={}, result=result,
                           status="ok", blocking=[],
                           lines={"skipped": [f"{s['from']} -> {s['to']}: {s['why']}"
                                              for s in skipped]})


# --------------------------------------------------------------------- render


def _last_line(*texts: str) -> str:
    for text in texts:
        rows = [r.strip() for r in text.splitlines() if r.strip()]
        if rows:
            return rows[-1]
    return "no output"


def step_render(ctx: Ctx) -> StepResult:
    """DOCX with pandoc (the arguments of the skill-driven review) when
    ``shutil.which("pandoc")`` finds it, through ``ctx.run_tool``; the PDF
    with ``build_pdf.py`` when pandoc and lualatex both exist. A missing tool
    or a failed build never blocks: the result names what was built and why
    the rest was not, and keeps any ``WARN pdf-missing-characters`` line
    verbatim. A DOCX or PDF left by an earlier render is removed first, so
    the files on disk are exactly the ones this run built.

    Refuses (blocked, nothing run) without a ``deliver-intent`` or when the
    review's hash is not the checked one. Records outputs = the manifest of
    the files built and ``built_from`` = the review's hash at build time."""
    unit = "render"
    ctx.store.journal("begin", unit=unit)
    w = ctx.workdir
    review = w / _review_rel(ctx)
    docx_rel = f"literature-review-{ctx.name}.docx"
    pdf_rel = f"literature-review-{ctx.name}.pdf"
    before = _review_hash(ctx)
    result: dict = {"built_from": before, "built": [], "not_built": [],
                    "pdf_missing_characters": [], "docx": None, "pdf": None}

    intent = _intent(ctx)
    if intent is None or intent["result"].get("review_sha256") != before:
        why = ("no deliver-intent record" if intent is None
               else "the review is not the checked text")
        return _deliver_finish(ctx, unit, before=before, outputs={}, result=result,
                               status="blocked", blocking=[f"Render refused: {why}"], lines={})

    for rel in (docx_rel, pdf_rel):
        if (w / rel).is_file():
            os.unlink(w / rel)

    pandoc = shutil.which("pandoc")
    lualatex = shutil.which("lualatex") if pandoc else None
    if pandoc is None:
        result["not_built"].append("DOCX and PDF not built: pandoc is not installed")
    else:
        if ctx.run_tool is None:
            raise RuntimeError("step_render needs ctx.run_tool to run pandoc")
        name = _next_step_name(ctx, "render-docx")
        rc, out, err = ctx.run_tool(name, [
            pandoc, str(review), "--from", "markdown", "--to", "docx",
            "--output", str(w / docx_rel), "--citeproc",
            f"--bibliography={w / _merged_rel(ctx)}"])
        result["docx"] = {"step": name, "returncode": rc}
        if rc == 0 and (w / docx_rel).is_file():
            result["built"].append(docx_rel)
        else:
            result["not_built"].append(
                f"DOCX not built: pandoc exited {rc}: {_last_line(err, out)}")

        if lualatex is None:
            result["not_built"].append("PDF not built: lualatex is not installed")
        else:
            name = _next_step_name(ctx, "render-pdf")
            rc, out, err = ctx.run(name, [str(ctx.scripts / "build_pdf.py"), str(review),
                                          str(w / pdf_rel)])
            parsed = pipeline_parse.parse_build_pdf(rc, out, err)
            result["pdf"] = {**parsed, "step": name, "returncode": rc}
            result["pdf_missing_characters"] = list(
                (parsed.get("lines") or {}).get("pdf_missing_characters") or [])
            if parsed["status"] == "ok" and parsed.get("pdf_built") and (w / pdf_rel).is_file():
                result["built"].append(pdf_rel)
            elif parsed["status"] == "ok":
                result["not_built"].append(f"PDF not built: {parsed.get('failure')}")
            else:
                result["not_built"].append(
                    f"PDF not built: build_pdf.py crashed: {parsed.get('reason')}")

    return _deliver_finish(ctx, unit, before=before, outputs=manifest(w, result["built"]),
                           result=result, status="ok", blocking=[], lines={
                               "built": list(result["built"]),
                               "not_built": list(result["not_built"]),
                               "pdf_missing_characters": list(result["pdf_missing_characters"])})
