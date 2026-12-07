"""The review pipeline's run summary: built by rule from records and reports.

``compose_summary(ctx, outcome=..., reason=...)`` reads the records under
``intermediate_files/pipeline/records/``, the agents' reports under
``intermediate_files/pipeline/reports/``, the planners' side files, the
request, the state and the files the steps wrote, and returns the run report
(a dict, written as ``run-report.json``) and the Markdown of
``run-summary.md``. No model composes it, and it runs no command and writes
nothing (``pipeline_finish.step_summary`` writes the files).
``render_digest(report, summary_rel)`` is the short digest the user is shown
(``run-digest.md``): one line per kind of problem the full report holds.

Rules:

- Every line that comes from a script or an agent report appears verbatim, in
  its own fenced block (a fence longer than any backtick run in the line), so
  a ``CHECK`` record that spans several physical lines, or odd spacing, keeps
  every byte. Annotations go outside the fence.
- A section with nothing to report is omitted.
- A blocked or stopped summary opens with the reason and the sentence
  ``CONTINUE_SENTENCE``. The opening lines for named works below
  ``EVIDENCE-ABSTRACT`` come next (first, in a ready summary).
- An agent unit that used every attempt without a valid report is described
  by the journal's last ``unit_rejected`` reason for it, verbatim, when there
  is one, else as ``AGENT_FAILED``; the summary never guesses why.
- Paths that Deliver moves are read where they are now: the original path,
  else ``pipeline_steps.relocated`` (imported lazily, with the same mapping
  as a fallback).

Shapes read beyond the records of ``pipeline_steps`` (contracts for the
state machine and the CLI): ``state["attempts"]`` ``{unit: int}``,
``state["broadened"]`` ``[unit]``, ``state["worker_restarts"]`` int,
``state["fix_round"]`` int; ``request.json`` ``named_works`` (as
``step_overrides`` reads them) and ``anchors``: a list of ``{"title",
"author", "year", "doi", "result"}``, where ``result`` is
``pipeline_parse.parse_acquire_one``'s dict for that anchor;
``research/verified-<n>.json`` ``drops`` (``{pointers, outcome, detail}``)
and its ``records`` with outcome ``conflict`` (``key``, ``raw``, ``detail``),
``research/annotations-<n>.json`` ``works`` (``decision``, ``reason``),
``research/works.json`` (Merge: ``drops`` (``{domain, key, reason}``),
``works`` with ``members``, ``outcome``,
``detail``, ``raw``, ``disagreements`` and what ``research_describe.content_id``
reads, which the summary recomputes), the ``bib-<n>`` records' ``final_keys``, ``aliases``,
``drops``, ``text_drops`` (the annotator's comments, position members and
relation lines the bib step left out) and ``flag_raised`` (the keys the
citation flag raised to High; both absent in an older review's records;
their bib keys shown under Build's survivor),
the ``outline`` record's ``works_dropped`` (``{n, heading, keys}``: the
keys of a section's ``works`` no domain bib held; absent in an older
record), ``research/annotations-<n>.json`` ``positions`` (``{name, works}``,
local keys; absent in an older shape) against the works each section names
(``pipeline_views.section_works``, with the domain bibs' ``same_work_group``),
the ``build`` record's ``key_remaps`` and ``key_refused``, the
``merge`` record's ``error``, the describe index
(``research_describe.described``), ``state["describe_batches"]`` and
``state["describe_id_attempts"]``, and the find rounds'
``research/find-<n>.r<k>.report.json`` copies. A review researched per
domain (no ``works.json``: ``_research``'s ``per_domain``) has no
per-candidate dispositions; it says so in one line (``PER_DOMAIN_NOTE``)
and reads its CrossRef conflicts from Verify's records.

Every candidate (a Verify pointer) of a domain gets exactly one disposition
(``_trace``): ``verify_drop``, ``merge_drop`` (a record Merge could not
render: ``works.json``'s ``drops``), ``domain_drop`` (its work has no member the
domain kept), ``bib_drop`` (the bib step or the cleaner dropped the work),
``merged`` (an alias of the kept work, ``bib-<n>``'s ``aliases``),
``build_remap`` (Build joined the work into another), ``build_refused``
(Build kept it under another key) or ``kept``; ``pending`` while the
records that decide it are not there yet, ``untraced`` when they are there
and do not say. Each is read from the record that holds the decision.

Standard library plus the repo's modules; nothing is read from the
environment.
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_HOOKS = _HERE.parent.parent.parent / "hooks"
for _p in (str(_HERE), str(_HOOKS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pipeline_briefs  # noqa: E402
from pipeline_store import PIPELINE_DIR, StoreError, loads_json  # noqa: E402

CONTINUE_SENTENCE = "Starting the review again continues it."
# For a block a new start meets again (``state["done"]["continuable"]`` is
# False: a Publish refusal ``pipeline_finish.restart_clears`` cannot clear).
DEAD_END_SENTENCE = ("Starting the review again does not continue it: Publish would refuse "
                     "again. Abandon this review to keep its files (they move to reviews/), "
                     "then start a new review.")
AGENT_FAILED = "agent failed; cause unknown; starting the review again continues it"
AGENT_REJECTED = "agent failed; its last report was rejected: "
NAMED_WORK_RISK = ("the review did not verify what it argues, so any conclusion "
                   "that depends on it needs your check against the text.")
OVERRIDE_TAG = " [user-requested override]"
PDF_CHARS_POINTER = "The Markdown and DOCX files keep the characters the PDF lacks."
NOT_BUILT_NOTE = "A missing or failed DOCX or PDF build does not fail the review; the Markdown is the review."
PER_DOMAIN_NOTE = (
    "This review was researched per domain, before Merge: per-candidate "
    "dispositions are unavailable, so only Verify's drops are listed here.")
SUGGESTIONS_NOTE = (
    "These links are unchecked search results; any of them may be a review, a CV "
    "or another work. A checked copy of a work helps later reviews (in the "
    "service, an upload joins the shared repository; locally, add it to Zotero "
    "or the PDF folder).")

OUTCOMES = ("ready", "blocked", "stopped")
MAX_ATTEMPTS = 2   # pipeline.MAX_ATTEMPTS; not imported to keep this module free of the state machine

REQUEST_PATH = f"{PIPELINE_DIR}/request.json"
OVERRIDES_PATH = "tier-overrides.md"
STEPS_DIR = f"{PIPELINE_DIR}/steps"

ROLE_OF_PREFIX = {"plan": "planner", "find": "finder", "annotate": "annotator",
                  "describe": "describer", "outline": "synthesis-planner",
                  "write": "writer", "assemble": "assembler"}
_UNIT_RE = re.compile(r"^(plan|outline|find|annotate|describe|write|assemble)(?:-(\d+))?$")
RESEARCH_DIR = "intermediate_files/research"
WORKS_PATH = f"{RESEARCH_DIR}/works.json"
# bib-<n>'s drops of these stages; its "annotate" drops are the annotator's
# decisions, read from the annotations file.
_BIB_DROP_STAGES = ("bib", "clean")
_DOMAIN_BIB_RE = re.compile(r"literature-domain-(\d+)\.bib$")
_TICKS_RE = re.compile(r"`+")


# ------------------------------------------------------------------ reading


def _read_json(path: Path):
    try:
        return loads_json(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _record(ctx, unit: str) -> dict | None:
    try:
        rec = ctx.store.read_record(unit)
    except StoreError:
        return None
    return rec if isinstance(rec, dict) else None


def _result(ctx, unit: str) -> dict | None:
    rec = _record(ctx, unit)
    res = rec.get("result") if rec else None
    return res if isinstance(res, dict) else None


def _report(ctx, unit: str) -> dict | None:
    """The unit's report, only when the unit was accepted (a record exists)
    and the report is valid: a report the worker did not accept is no
    agent's word."""
    m = _UNIT_RE.match(unit)
    if not m or _record(ctx, unit) is None:
        return None
    return pipeline_briefs.read_report(ctx.store, unit, ROLE_OF_PREFIX[m.group(1)])


def _fallback_relocated(ctx, rel: str) -> str:
    name = Path(rel).name
    if rel == f"literature-{ctx.name}.bib":
        return f"intermediate_files/literature-{ctx.name}-merged.bib"
    if "/" not in rel and (rel == OVERRIDES_PATH or (name.startswith("literature-domain-")
                                                     and name.endswith(".bib"))):
        return f"intermediate_files/{name}"
    return rel


def relocated_rel(ctx, rel: str) -> str:
    """Where Deliver puts ``rel`` (task 7a's ``relocated``, or the same
    mapping when that function is not there)."""
    try:
        from pipeline_steps import relocated  # noqa: PLC0415 (lazy: built by task 7a)
    except ImportError:
        return _fallback_relocated(ctx, rel)
    return relocated(ctx, rel)


def locate(ctx, rel: str) -> Path:
    """The delivered location of ``rel`` when a file is there, else ``rel``.
    The delivered location first: after the split, the merged bib's original
    path holds the track record, a different file."""
    moved = ctx.workdir / relocated_rel(ctx, rel)
    return moved if moved.is_file() else ctx.workdir / rel


def _read_text(path: Path) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return None


# ------------------------------------------------------------ text helpers


def _fence(text: str) -> str:
    """``text`` byte for byte inside a fence longer than any backtick run."""
    longest = max((len(m.group(0)) for m in _TICKS_RE.finditer(text)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}\n{text}\n{ticks}"


def _plain(raw) -> str:
    """Raw BibTeX as plain text (``M{\\"u}ller`` as Müller)."""
    if raw is None:
        return ""
    from generate_bibliography import clean_bibtex_str  # noqa: PLC0415
    return clean_bibtex_str(str(raw)).strip()


def _label(work: dict) -> str:
    who = " ".join(str(x) for x in (work.get("author"), work.get("year")) if x)
    title = work.get("title") or ""
    if who and title:
        return f'{who}, "{title}"'
    return who or f'"{title}"'


def _override_keys(line: str) -> list[str]:
    from pipeline_steps import OVERRIDE_PREFIX  # noqa: PLC0415
    head = line[len(OVERRIDE_PREFIX):].partition(" (")[0]
    return [k.strip() for k in head.split(",") if k.strip()]


# ------------------------------------------------------------- References


def cited_keys(review_text: str, bib_data) -> set[str]:
    """The citekeys the References matcher finds cited in ``review_text``:
    ``generate_bibliography.find_cited_entries`` over the whole bib, so two
    works by one author in one year are told apart exactly as References
    tells them apart. Its stderr chatter is discarded."""
    from generate_bibliography import find_cited_entries  # noqa: PLC0415
    with contextlib.redirect_stderr(io.StringIO()):
        return {key for key, _entry in find_cited_entries(review_text, bib_data)}


def load_bib(path: Path):
    """The bib parsed with pybtex (as generate_bibliography parses it), or
    None when it is missing or does not parse."""
    from pybtex.database import parse_file  # noqa: PLC0415
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return parse_file(str(path), bib_format="bibtex")
    except Exception:  # noqa: BLE001 (an unparsable bib is no bib)
        return None


def review_cites(review_text: str, entry, bib_data) -> bool:
    """True when the review cites the work: any of its citekeys (``entry`` is
    a key, a list of keys, or a dict with ``key`` or ``keys``) is among the
    keys the References matcher finds cited against ``bib_data``. The bib is
    required: whether "Smith (2020)" cites one of two Smith 2020 works
    depends on the other one."""
    if isinstance(entry, str):
        keys = {entry}
    elif isinstance(entry, dict):
        keys = set(entry.get("keys") or []) | ({entry["key"]} if entry.get("key") else set())
    else:
        keys = set(entry)
    return bool(keys & cited_keys(review_text, bib_data))


# ------------------------------------------------------------- gathering


def _units(state: dict, prefix: str) -> list[str]:
    found = set()
    for unit in (state.get("attempts") or {}):
        m = _UNIT_RE.match(str(unit))
        if m and m.group(1) == prefix:
            found.add(unit)
    return sorted(found, key=lambda u: int(u.rsplit("-", 1)[1]) if "-" in u else 0)


def _attempts(state: dict, unit: str) -> int:
    try:
        return int((state.get("attempts") or {}).get(unit, 0) or 0)
    except (TypeError, ValueError):
        return 0


def _plan_domains(ctx) -> list[dict]:
    data = _read_json(pipeline_briefs.plan_json_path(ctx.store))
    domains = data.get("domains") if isinstance(data, dict) else None
    return [d for d in domains or [] if isinstance(d, dict) and isinstance(d.get("n"), int)]


def _outline_sections(ctx) -> list[dict]:
    data = _read_json(pipeline_briefs.outline_json_path(ctx.store))
    sections = data.get("sections") if isinstance(data, dict) else None
    return [s for s in sections or [] if isinstance(s, dict) and isinstance(s.get("n"), int)]


def _notable_gaps(ctx, n: int) -> str | None:
    """The NOTABLE_GAPS text of domain ``n``'s research block, verbatim as
    the research-notes grammar reads it; None when there is none."""
    from research_notes import is_research_block, parse_or_withhold  # noqa: PLC0415
    from stamp_evidence import split_entries  # noqa: PLC0415
    text = _read_text(locate(ctx, f"literature-domain-{n}.bib"))
    if text is None:
        return None
    for chunk in split_entries(text):
        if is_research_block(chunk):
            notes = parse_or_withhold(chunk)
            if notes.withheld is not None:
                return None
            for label, body in notes.sections:
                if label == "NOTABLE_GAPS":
                    return body
    return None


QUOTE_DECLINED = ("The request asked to quote this work. The review does not quote it: a "
                  "tier override admits a work whose text the review has not verified, "
                  "and never licenses quotation.")


def _named_works(ctx, remaps: list) -> dict:
    """Override lines (surviving keys, the user's words) and unidentified works."""
    res = _result(ctx, "overrides") or {}
    works = [w for w in res.get("works") or [] if isinstance(w, dict)]
    out = {"below_abstract": [], "overrides": [], "not_identified": []}
    from pipeline_steps import apply_key_remaps  # noqa: PLC0415
    for w in works:
        label = _label(w)
        if w.get("status") != "matched":
            what = "no work matches" if w.get("status") == "none" else "several works match"
            out["not_identified"].append({"work": label, "why": what})
            continue
        line = w.get("line")
        if not (w.get("line_written") and isinstance(line, str)):
            continue
        final_line = apply_key_remaps(line, remaps)[0] if remaps else line
        # A tier override never licenses quotation (PL-54): the decline is
        # stated here, by rule, not left to the front-door skill.
        entry = {"work": label, "line": final_line, "keys": _override_keys(final_line),
                 "tier": w.get("tier") or "no tier", "cited": None,
                 "quote_declined": w.get("quote_requested") is True}
        out["overrides"].append(entry)
        if w.get("below_abstract"):
            out["below_abstract"].append(entry)
    if out["overrides"]:
        review = _read_text(ctx.workdir / f"literature-review-{ctx.name}.md")
        bib_path = locate(ctx, f"literature-{ctx.name}.bib")
        bib = load_bib(bib_path) if review is not None and bib_path.is_file() else None
        if review is not None and bib is not None:
            cited = cited_keys(review, bib)
            for entry in out["overrides"]:
                entry["cited"] = bool(set(entry["keys"]) & cited)
    return out


def _anchors(ctx, barrier: dict | None) -> dict:
    request = _read_json(ctx.workdir / REQUEST_PATH)
    anchors = request.get("anchors") if isinstance(request, dict) else None
    out = {"without_pdf": [], "unbound": []}
    for a in anchors or []:
        if not isinstance(a, dict):
            continue
        res = a.get("result") if isinstance(a.get("result"), dict) else {}
        outcome = res.get("outcome")
        if outcome in ("acquired", "exists"):
            continue
        why = outcome or res.get("status") or "no result"
        if res.get("status") in ("crashed", "refused") and res.get("reason"):
            why = f"{why}: {res['reason']}"
        out["without_pdf"].append({
            "work": _label(a), "why": why,
            "suggestions": [s for s in res.get("suggestions") or [] if isinstance(s, dict)],
            "suggestions_error": res.get("suggestions_error")})
    extract = ((barrier or {}).get("report_extract") or {}).get("fulltext") or {}
    for u in extract.get("unbound_records") or []:
        if isinstance(u, dict):
            out["unbound"].append({k: u.get(k) for k in ("slug", "title", "surname", "year", "doi")})
    return out


def _assembler_rounds(ctx, state: dict) -> list[tuple[int, dict]]:
    rounds = []
    units = set(_units(state, "assemble"))
    for path in sorted((ctx.workdir / pipeline_briefs.REPORTS_DIR).glob("assemble-*.json")):
        units.add(path.stem)
    for unit in units:
        m = _UNIT_RE.match(unit)
        if not m or not m.group(2):
            continue
        report = _report(ctx, unit)
        if report is not None:
            rounds.append((int(m.group(2)), report))
    return sorted(rounds, key=lambda x: x[0])


def _same(a, b) -> bool:
    return isinstance(a, str) and isinstance(b, str) and a.strip() == b.strip()


def _year_conflicts(build: dict | None, rounds: list, blocking: list[str]) -> list[dict]:
    out = []
    for c in (build or {}).get("year_conflicts") or []:
        if not isinstance(c, dict):
            continue
        finding = c.get("finding") or ""
        ended = None
        for r, rep in rounds:
            if any(_same(f, finding) for f in rep.get("fixed") or []):
                ended = {"how": "fixed", "round": r}
            for x in rep.get("left") or []:
                if isinstance(x, dict) and _same(x.get("finding"), finding) \
                        and isinstance(x.get("reason"), str) and x["reason"].strip():
                    ended = {"how": "left", "round": r, "reason": x["reason"]}
        if ended is None:
            ended = {"how": "still blocking" if any(finding.strip() in b for b in blocking)
                     else "not listed by the assembler"}
        out.append({"finding": finding, "key": c.get("key"), "doi": c.get("doi"),
                    "crossref_year": c.get("crossref_year"), "ended": ended})
    return out


def _quotes_summary_line(ctx, check: dict) -> str | None:
    """The last run's QUOTES-SUMMARY line, verbatim from its raw stdout."""
    n = check.get("round")
    text = _read_text(ctx.workdir / STEPS_DIR / f"quotes-{n}.out") if n is not None else None
    for line in reversed((text or "").split("\n")):
        if line.startswith("QUOTES-SUMMARY: "):
            return line.rstrip("\r")
    return None


def _last_rejections(ctx, state: dict) -> dict:
    """``{unit: reason}``: the journal's ``unit_rejected`` reason for each
    unit's LAST attempt (``f"{unit}-{issued[unit]}"``; PL-64: a failed
    writer read "cause unknown" while the journal named the exact reason).
    A rejection of an earlier attempt, perhaps of an earlier run, is not
    this failure's cause, so it is not used. Unreadable lines are skipped."""
    issued = state.get("issued") if isinstance(state.get("issued"), dict) else {}
    last = {u: f"{u}-{n}" for u, n in issued.items() if isinstance(n, int)}
    out: dict = {}
    try:
        text = ctx.store.journal_path.read_text(encoding="utf-8")
    except (OSError, AttributeError):
        return out
    for line in text.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if (isinstance(ev, dict) and ev.get("event") == "unit_rejected"
                and isinstance(ev.get("unit"), str) and isinstance(ev.get("reason"), str)
                and ev.get("attempt") == last.get(ev["unit"])):
            out[ev["unit"]] = ev["reason"]
    return out


def _describe_blocking_batches(ctx, state: dict) -> set[int] | None:
    """The describe batches whose ids ``research_describe.plan_batches``
    blocks today (as ``pipeline.describe_plan`` computes it), or None when
    that cannot be computed."""
    import pipeline_steps  # noqa: PLC0415
    import research_describe as rd  # noqa: PLC0415
    try:
        need = pipeline_steps.describe_needed(ctx, len(_plan_domains(ctx)))
        have = rd.described(ctx.workdir, need)
        batches = state.get("describe_batches") if isinstance(
            state.get("describe_batches"), dict) else {}
        ids = state.get("describe_id_attempts") if isinstance(
            state.get("describe_id_attempts"), dict) else {}
        plan = rd.plan_batches(batches, ids, set(need) - set(have), set(need))
    except Exception:  # noqa: BLE001 - the unit then reads as failed
        return None
    return {int(k) for k in plan.blocked_batch.values()}


def _finder_effort(state: dict) -> str:
    """The effort levels the finders were issued at (``finder_efforts``, in
    issue order, joined with "and"). A state without that record (a review
    started before it existed) falls back to the stored setting; any value
    outside FINDER_EFFORTS reads as the default, as dispatch reads it."""
    allowed = pipeline_briefs.FINDER_EFFORTS
    used = state.get("finder_efforts")
    used = [v for v in used if v in allowed] if isinstance(used, list) else []
    if used:
        return " and ".join(dict.fromkeys(used))
    launch = state.get("launch") if isinstance(state.get("launch"), dict) else {}
    value = launch.get("finder_effort")
    return value if value in allowed else pipeline_briefs.FINDER_EFFORT_DEFAULT


def _agents(ctx, state: dict) -> dict:
    """Agent units by role. A unit that used every attempt without a record
    failed; a describe batch counts as failed only while ``plan_batches``
    blocks one of its ids (otherwise its live ids were rebatched, or it was
    orphaned: no failure)."""
    rejections = _last_rejections(ctx, state)
    blocking_batches: set[int] | None = None
    roles: dict = {}
    failed, unfinished = [], []
    broadened = set(state.get("broadened") or [])
    for unit in sorted(state.get("attempts") or {}):
        m = _UNIT_RE.match(str(unit))
        if not m:
            continue
        role = ROLE_OF_PREFIX[m.group(1)]
        n = _attempts(state, unit)
        accepted = _record(ctx, unit) is not None
        roles.setdefault(role, {"units": 0, "attempts": 0, "retried": []})
        roles[role]["units"] += 1
        roles[role]["attempts"] += n
        if n > 1:
            roles[role]["retried"].append({"unit": unit, "attempts": n, "accepted": accepted})
        if not accepted:
            limit = MAX_ATTEMPTS + (1 if unit in broadened else 0)
            if n >= limit and m.group(1) == "describe":
                if blocking_batches is None:
                    blocking_batches = _describe_blocking_batches(ctx, state)
                if blocking_batches is not None and int(m.group(2)) not in blocking_batches:
                    continue
            (failed if n >= limit else unfinished).append(
                {"unit": unit, "attempts": n, "rejected": rejections.get(unit)})
    try:
        restarts = int(state.get("worker_restarts", 0) or 0)
    except (TypeError, ValueError):
        restarts = 0
    return {"roles": roles, "failed": failed, "unfinished": unfinished,
            "broadened": sorted(broadened), "worker_restarts": restarts}


def _earlier_find_reports(ctx, n: int) -> list[dict]:
    """The reports of find-<n>'s earlier rounds (the pipeline's ``.r<k>``
    copies of accepted reports), in round order."""
    base = ctx.workdir / RESEARCH_DIR
    pat = re.compile(rf"^find-{n}\.r(\d+)\.report\.json$")
    found = []
    for p in (base.iterdir() if base.is_dir() else ()):
        m = pat.match(p.name)
        data = _read_json(p) if m else None
        if isinstance(data, dict):
            found.append((int(m.group(1)), data))
    return [d for _, d in sorted(found, key=lambda x: x[0])]


def _one_pointer(p) -> str:
    """One Verify pointer as the finder wrote it."""
    if isinstance(p, dict) and p.get("stage") == "web":
        return str(p.get("url"))
    if isinstance(p, dict):
        return f"{p.get('file')} record {p.get('record')}"
    return str(p)


def _pointer_texts(pointers) -> list[str]:
    return [_one_pointer(p) for p in pointers] if isinstance(pointers, list) else []


def _pointer_text(pointers) -> str:
    """Verify's pointers of a dropped work, as the finder wrote them."""
    return "; ".join(_pointer_texts(pointers)) or "no pointer"


def _domain_names(ctx) -> dict[int, str]:
    return {d["n"]: str(d.get("name") or f"domain {d['n']}") for d in _plan_domains(ctx)}


def _work_label(work: dict) -> str:
    """`Author year, "Title"` of a Merge work, as running text
    (``research_merge.display_of``, the one owner of that reading)."""
    from research_merge import display_of  # noqa: PLC0415
    shown = display_of(work.get("fields") or {})
    who = " ".join(x for x in (shown["first_author"], shown["year"]) if x)
    if who and shown["title"]:
        return f'{who}, "{shown["title"]}"'
    return who or f'"{shown["title"]}"'


def _research(ctx, domains: list[dict], state: dict) -> dict:
    """What the traces and the cross-domain sections read: Merge's works (None
    while ``works.json`` is missing or unreadable), who holds each member,
    every domain's annotations by local key, and the names. ``per_domain``:
    the review was researched by the per-domain protocol (no ``works.json``,
    no ``merge`` record, a state with no ``research_version``, and a
    ``bib-<n>`` record: a review whose Deliver began before the upgrade,
    which ``pipeline_steps.retire_pre_merge_units`` leaves alone). A later
    protocol's review always has a version, whichever one it is."""
    data = _read_json(locate(ctx, WORKS_PATH))
    works = [w for w in (data.get("works") if isinstance(data, dict) else None) or []
             if isinstance(w, dict) and isinstance(w.get("key"), str)] \
        if isinstance(data, dict) else None
    merge_drops = {(x.get("domain"), x.get("key")): x
                   for x in ((data.get("drops") if isinstance(data, dict) else None) or [])
                   if isinstance(x, dict)}
    of_member: dict = {}
    for w in works or []:
        for m in w.get("members") or []:
            if isinstance(m, dict):
                of_member[(m.get("domain"), m.get("local"))] = w
    anns: dict = {}
    for d in domains:
        ann = _read_json(locate(ctx, f"{RESEARCH_DIR}/annotations-{d['n']}.json"))
        if isinstance(ann, dict) and isinstance(ann.get("works"), list):
            anns[d["n"]] = {w["key"]: w for w in ann["works"]
                            if isinstance(w, dict) and isinstance(w.get("key"), str)}
    per_domain = (works is None and _record(ctx, "merge") is None
                  and state.get("research_version") is None
                  and any(_record(ctx, f"bib-{d['n']}") is not None for d in domains))
    return {"works": works, "of_member": of_member, "merge_drops": merge_drops,
            "anns": anns, "per_domain": per_domain,
            "names": {d["n"]: str(d.get("name") or f"domain {d['n']}") for d in domains}}


def _refused_domain(source) -> int | None:
    m = _DOMAIN_BIB_RE.search(str(source))
    return int(m.group(1)) if m else None


def _after_build(key: str, n: int, remaps: dict, refused: list) -> dict | None:
    """What Build did to domain ``n``'s entry ``key``, or None when it stayed
    as it was: ``{"disposition": "build_remap", "to": survivor}`` or
    ``{"disposition": "build_refused", "to": new key}``."""
    if key in remaps:
        return {"disposition": "build_remap", "to": remaps[key]}
    for r in refused:
        if isinstance(r, (list, tuple)) and len(r) == 3 and r[1] == key \
                and _refused_domain(r[0]) in (None, n):
            return {"disposition": "build_refused", "to": r[2]}
    return None


def _trace_record(n: int, rec: dict, bib: dict | None, res: dict, remaps: dict,
                  refused: list) -> dict:
    """The one disposition of a verified record's pointers."""
    local = rec.get("key")
    row = {"pointers": _pointer_texts(rec.get("pointers")), "key": local}
    work = res["of_member"].get((n, local)) if res["works"] is not None else None
    ann = res["anns"].get(n)
    if res["works"] is not None and (n, local) in res["merge_drops"]:
        return {**row, "disposition": "merge_drop",
                "reason": res["merge_drops"][(n, local)].get("reason")}
    if res["works"] is None or ann is None:
        return {**row, "disposition": "pending"}
    if work is None or local not in ann:
        return {**row, "disposition": "untraced",
                "reason": "no recorded decision for this record"}
    mine = [m["local"] for m in work.get("members") or []
            if isinstance(m, dict) and m.get("domain") == n]
    if not any(ann.get(loc, {}).get("decision") == "keep" for loc in mine):
        return {**row, "disposition": "domain_drop", "reason": ann[local].get("reason")}
    if bib is None:
        return {**row, "disposition": "pending"}
    finals = bib.get("final_keys") if isinstance(bib.get("final_keys"), dict) else {}
    aliases = bib.get("aliases") if isinstance(bib.get("aliases"), dict) else {}
    if local in finals or local in aliases:
        final = finals.get(local) or aliases[local]
        built = _after_build(final, n, remaps, refused)
        if local in aliases:
            row = {**row, "disposition": "merged", "work": final}
            return {**row, "then": built} if built else row
        if built:
            return {**row, **built, "work": final}
        return {**row, "disposition": "kept", "work": final}
    for d in bib.get("drops") or []:
        if isinstance(d, dict) and d.get("stage") in _BIB_DROP_STAGES and d.get("key") in mine:
            return {**row, "disposition": "bib_drop", "reason": d.get("reason"),
                    "detail": d.get("detail")}
    return {**row, "disposition": "untraced", "reason": "no recorded decision for this record"}


def _trace(ctx, n: int, bib: dict | None, res: dict, remaps: dict, refused: list) -> list[dict]:
    """Every candidate of domain ``n`` with its one disposition (module
    docstring): one row per Verify drop and per verified record."""
    verified = _read_json(locate(ctx, f"{RESEARCH_DIR}/verified-{n}.json"))
    verified = verified if isinstance(verified, dict) else {}
    rows = []
    for x in verified.get("drops") or []:
        if isinstance(x, dict):
            rows.append({"pointers": _pointer_texts(x.get("pointers")), "key": None,
                         "disposition": "verify_drop", "reason": x.get("outcome"),
                         "detail": x.get("detail")})
    for rec in verified.get("records") or []:
        if isinstance(rec, dict) and isinstance(rec.get("key"), str):
            rows.append(_trace_record(n, rec, bib, res, remaps, refused))
    return rows


def _row_text(row: dict) -> str:
    where = f" ({'; '.join(row['pointers'])})" if row["pointers"] else ""
    detail = f" ({row['detail']})" if row.get("detail") else ""
    d = row["disposition"]
    if d == "verify_drop":
        return f"{'; '.join(row['pointers']) or 'no pointer'}: {row['reason']}{detail}"
    if d in ("merge_drop", "domain_drop", "bib_drop", "untraced"):
        return f"{row['key']}{where}: {row['reason']}{detail}"
    if d == "merged":
        text = f"{row['key']}{where}: merged into kept work {row['work']}"
        then = row.get("then")
        if then:
            text += f", which Build {_BUILD_WORDS[then['disposition']]} {then['to']}"
        return text
    return f"{row['key']}{where}: {row['work']} {_BUILD_WORDS[d]} {row['to']}"


_BUILD_WORDS = {"build_remap": "was joined into", "build_refused": "was kept under the key"}


def _not_kept(rows: list[dict]) -> dict:
    """Domain n's candidates not kept, by disposition, each with its reason:
    Verify's drops, the annotator's (a domain drop), the bib step's, the
    works Build joined into another; and the candidates merged into a kept
    work."""
    def pick(*names):
        return [_row_text(r) for r in rows if r["disposition"] in names]
    return {"verify": pick("verify_drop"), "merge": pick("merge_drop"),
            "annotate": pick("domain_drop"),
            "bib": pick("bib_drop"), "build": pick("build_remap"),
            "merged": pick("merged"), "untraced": pick("untraced")}


def _bib_texts(ctx, domains: list[dict], remap: dict) -> tuple[list[dict], list[str]]:
    """(the annotator's text the bib step left out, the keys the citation
    flag raised to High), from the ``bib-<n>`` records' ``text_drops`` and
    ``flag_raised`` (absent in an older review's records), in domain order.
    A bib key Build joined into another (``remap``: removed -> survivor) is
    shown as the survivor, the key the delivered bibliography holds. A
    shared work's drop is in every keeping domain's record: each is listed
    once."""
    from research_bib import NAMED_ARE_BIB_KEYS  # noqa: PLC0415
    drops: list[dict] = []
    seen: set[str] = set()
    raised: list[str] = []
    for d in domains:
        bib = _result(ctx, f"bib-{d['n']}") or {}
        for x in bib.get("text_drops") or []:
            if not isinstance(x, dict):
                continue
            x = dict(x)
            if x.get("kind") == "comment":
                if isinstance(x.get("key"), str):
                    x["key"] = remap.get(x["key"], x["key"])
                if x.get("reason") in NAMED_ARE_BIB_KEYS and isinstance(x.get("named"), list):
                    x["named"] = [remap.get(k, k) if isinstance(k, str) else k
                                  for k in x["named"]]
            sig = json.dumps(x, sort_keys=True)
            if sig not in seen:
                seen.add(sig)
                drops.append(x)
        for k in bib.get("flag_raised") or []:
            if isinstance(k, str):
                k = remap.get(k, k)
                if k not in raised:
                    raised.append(k)
    return drops, raised


def _not_confirmed(ctx, n: int, bib: dict | None, res: dict) -> list[dict]:
    """Domain n's works Merge kept although CrossRef did not confirm them
    (``outcome`` ``conflict`` in ``works.json``, the pick's own outcome):
    {key, source, detail}. With a bib record, the works in the bib (every
    final key of ``final_keys`` and ``aliases``); without one, the works n
    kept in its annotations. A review researched per domain has no
    ``works.json``: ``_not_confirmed_per_domain``."""
    if res["per_domain"]:
        return _not_confirmed_per_domain(ctx, n, bib)
    finals = (bib or {}).get("final_keys")
    if isinstance(finals, dict):
        aliases = bib.get("aliases") if isinstance(bib.get("aliases"), dict) else {}
        held = {*finals.values(), *aliases.values()}
    else:
        held = {w["key"] for w in res["works"] or [] if n in _keeping(w, res)}
    out = []
    for w in res["works"] or []:
        if w["key"] in held and w.get("outcome") == "conflict":
            raw = w.get("raw") if isinstance(w.get("raw"), dict) else {}
            out.append({"key": w["key"], "source": ", ".join(sorted(raw)) or None,
                        "detail": w.get("detail")})
    return out


def _not_confirmed_per_domain(ctx, n: int, bib: dict | None) -> list[dict]:
    """The per-domain protocol's reading: Verify's records with outcome
    ``conflict`` in ``verified-<n>.json``; with a bib record only those in
    the bib, by their final key (``final_keys``), without one every such
    record by Verify's key."""
    verified = _read_json(locate(ctx, f"{RESEARCH_DIR}/verified-{n}.json"))
    finals = (bib or {}).get("final_keys")
    out = []
    for r in (verified.get("records") if isinstance(verified, dict) else None) or []:
        if not isinstance(r, dict) or r.get("outcome") != "conflict":
            continue
        key = r.get("key")
        if isinstance(finals, dict):
            if key not in finals:
                continue
            key = finals[key]
        raw = r.get("raw") if isinstance(r.get("raw"), dict) else {}
        out.append({"key": key, "source": ", ".join(sorted(raw)) or None,
                    "detail": r.get("detail")})
    return out


def _members(work: dict) -> list[tuple[int, str]]:
    return sorted((m["domain"], m["local"]) for m in work.get("members") or []
                  if isinstance(m, dict) and isinstance(m.get("domain"), int)
                  and isinstance(m.get("local"), str))


def _keeping(work: dict, res: dict) -> list[int]:
    """The domains one of whose members of ``work`` the annotator kept."""
    return sorted({n for n, loc in _members(work)
                   if res["anns"].get(n, {}).get(loc, {}).get("decision") == "keep"})


def _shared_works(res: dict) -> list[dict]:
    """Works more than one domain found (Merge's ``members`` span two or more
    domains): who kept each and who dropped it, with the dropping domain's
    own reason (its first member's, in local-key order)."""
    out = []
    for work in res["works"] or []:
        holders = sorted({n for n, _loc in _members(work)})
        if len(holders) < 2:
            continue
        kept = _keeping(work, res)
        dropped = []
        for n in holders:
            if n in kept or n not in res["anns"]:
                continue
            loc = next(loc for m, loc in _members(work) if m == n)
            dropped.append({"n": n, "reason": res["anns"][n].get(loc, {}).get("reason")})
        out.append({"key": work["key"], "work": _work_label(work),
                    "domains": [{"n": n, "name": res["names"].get(n)} for n in holders],
                    "kept_by": kept, "dropped_by": dropped})
    return out


def _disagreements(res: dict) -> list[dict]:
    """Merge's ``disagreements``: per work and field, every member's value."""
    out = []
    for work in res["works"] or []:
        for dis in work.get("disagreements") or []:
            if isinstance(dis, dict):
                out.append({"key": work["key"], "work": _work_label(work),
                            "field": dis.get("field"),
                            "values": [{"domain": v.get("domain"), "local": v.get("local"),
                                        "value": v.get("value")}
                                       for v in dis.get("values") or [] if isinstance(v, dict)]})
    return out


def _not_described(ctx, state: dict, res: dict) -> dict:
    """The web works some domain kept whose bib note has no description of
    their argument, by reason. Only a web work is ever described
    (``research_describe.needs_description``), so a work with an abstract is
    not listed. A web work with no accepted capture (a page without verbatim
    text) has none; one with a capture is read under today's content id,
    recomputed as Build does (Merge's ``content_id`` goes stale when the
    describe contract changes): described, abstained (the index's
    ``abstained``) or, with its id missing from the index after its batch or
    the id used every attempt, a failed batch."""
    out = {"no_verbatim_page": [], "abstained": [], "failed_batch": []}
    if not res["works"]:
        return out
    import research_describe as rd  # noqa: PLC0415
    from research_bib import _json_loader  # noqa: PLC0415
    load = _json_loader(ctx.workdir)
    held = []
    for work in res["works"] or []:
        if not work.get("web"):
            continue
        kept = _keeping(work, res)
        if not kept:
            continue
        item = {"key": work["key"], "work": _work_label(work),
                "domains": [res["names"].get(n, str(n)) for n in kept]}
        if rd.needs_description(work, set(kept), load_capture=load):
            held.append((rd.content_id(work, load_capture=load), item))
        else:
            out["no_verbatim_page"].append(item)
    index = rd.described(ctx.workdir, [cid for cid, _ in held])
    batches = state.get("describe_batches") if isinstance(state.get("describe_batches"), dict) else {}
    id_attempts = state.get("describe_id_attempts") \
        if isinstance(state.get("describe_id_attempts"), dict) else {}
    owner = rd.batch_of(batches)
    for cid, item in held:
        if cid in index:
            if index[cid].get("abstained"):
                out["abstained"].append(item)
            continue
        k = owner.get(cid)
        batch = batches.get(str(k)) if k is not None else None
        tries = id_attempts.get(cid, 0)
        spent = isinstance(batch, dict) and (batch.get("attempts") or 0) >= rd.MAX_ATTEMPTS
        if tries >= rd.MAX_ATTEMPTS or spent:
            out["failed_batch"].append({**item, "batch": k, "attempts": max(
                tries, (batch or {}).get("attempts") or 0)})
    return out


def _build_joined(res: dict, remaps: dict) -> list[dict]:
    """Each pair of works Build joined (Build's ``key_remaps``) that Merge
    kept apart, with the work each key names in ``works.json``."""
    by_key = {w["key"]: w for w in res["works"] or []}
    out = []
    for removed, survivor in sorted(remaps.items()):
        out.append({"removed": removed, "survivor": survivor,
                    "removed_work": _work_label(by_key[removed]) if removed in by_key else None,
                    "survivor_work": _work_label(by_key[survivor]) if survivor in by_key else None})
    return out


def _merge_errors(ctx) -> list[str]:
    """Why the merge step failed, from its record: the reason names the
    record ``render`` refused, or the two works whose keys collide."""
    rec = _result(ctx, "merge") or {}
    if rec.get("step_status") in (None, "ok"):
        return []
    reason = rec.get("error") or next(iter(rec.get("blocking") or []), None)
    return [reason or f"the merge step ended {rec.get('step_status')}"]


def _domain(ctx, d: dict, res: dict, remaps: dict, refused: list) -> dict:
    """One domain's research: the finder's report (sources and issues of
    every round), the bib step's entry count, every candidate's disposition
    and the candidates not kept. ``accepted``: the finder's report and an
    ok bib step (the domain's bibliography is built); ``researched``: that,
    or the finder's report and an accepted annotator (PL-86: a review that
    stops between Annotate and the bib step did research every domain)."""
    n = d["n"]
    rep = _report(ctx, f"find-{n}")
    bib = _result(ctx, f"bib-{n}")
    accepted = rep is not None and bib is not None and bib.get("step_status") == "ok"
    researched = accepted or (rep is not None and _record(ctx, f"annotate-{n}") is not None)
    issues: list[str] = []
    for r in [*_earlier_find_reports(ctx, n), *([rep] if rep else [])]:
        for issue in r.get("source_issues") or []:
            if isinstance(issue, str) and issue not in issues:
                issues.append(issue)
    rows = _trace(ctx, n, bib, res, remaps, refused)
    entry = {"n": n, "name": d.get("name"), "accepted": accepted, "researched": researched,
             "candidates": rep.get("sources") if rep else None,
             "sources": bib.get("entries") if accepted else None,
             "source_issues": issues if rep else [], "notable_gaps": None,
             "dispositions": rows, "not_kept": _not_kept(rows),
             "not_confirmed": _not_confirmed(ctx, n, bib, res)}
    if accepted and not entry["source_issues"]:
        entry["notable_gaps"] = _notable_gaps(ctx, n)
    return entry


def _positions_unplanned(ctx, plan_domains: list[dict], res: dict) -> list[dict]:
    """The position groups no section plans a work of: ``{domain, position,
    works}``, where ``works`` counts the group's members the domain kept and
    its bib holds (as ``research_bib._clean_groups`` counts them: a member
    already in an earlier group stays there), each by its final key
    (``bib-<n>``'s ``final_keys`` and ``aliases``). A section plans the works
    the views give its writer by name (``pipeline_views.section_works``: its
    ``works`` a domain bib holds, plus the citekeys in its part of
    ``synthesis-outline.md``); a member also counts as planned when a
    ``same_work_group`` partner of it is planned. A group with no planned
    member is listed; a group with no counted member is left out, as
    KEY_POSITIONS leaves it out. [] before an outline is accepted, and for
    annotations without ``positions``. A report only: it blocks nothing."""
    if _record(ctx, "outline") is None:
        return []
    import pipeline_views  # noqa: PLC0415
    bibs = {d["n"]: _result(ctx, f"bib-{d['n']}") or {} for d in plan_domains}
    known = {w["key"] for w in res["works"] or []}
    for bib in bibs.values():
        for field in ("final_keys", "aliases"):
            if isinstance(bib.get(field), dict):
                known |= {k for k in bib[field].values() if isinstance(k, str)}
    md = _read_text(locate(ctx, pipeline_views.OUTLINE_MD)) or ""
    planned = {k for s in _outline_sections(ctx)
               for k in pipeline_views.section_works(s, md, known)}
    partners: dict[str, set[str]] = {}
    for d in plan_domains:
        for key, group in pipeline_views.same_work_partners(
                locate(ctx, f"literature-domain-{d['n']}.bib")).items():
            partners.setdefault(key, set()).update(group)
    out = []
    for d in plan_domains:
        n = d["n"]
        ann = _read_json(locate(ctx, f"{RESEARCH_DIR}/annotations-{n}.json"))
        positions = ann.get("positions") if isinstance(ann, dict) else None
        if not isinstance(positions, list):
            continue
        kept = {k for k, w in (res["anns"].get(n) or {}).items() if w.get("decision") == "keep"}
        bib = bibs[n]
        finals = bib.get("final_keys") if isinstance(bib.get("final_keys"), dict) else None
        aliases = bib.get("aliases") if isinstance(bib.get("aliases"), dict) else {}
        placed: set[str] = set()
        for g in positions:
            if not (isinstance(g, dict) and isinstance(g.get("name"), str)
                    and isinstance(g.get("works"), list)):
                continue
            works: set[str] = set()
            for loc in g["works"]:
                if not isinstance(loc, str) or loc not in kept or loc in placed:
                    continue
                if finals is None:
                    work = res["of_member"].get((n, loc))
                    final = work["key"] if work else loc
                else:
                    final = finals.get(loc) or aliases.get(loc)
                if final:
                    placed.add(loc)
                    works.add(final)
            reach = set(works).union(*(partners.get(k, set()) for k in works))
            if works and not reach & planned:
                out.append({"domain": n, "position": g["name"].strip(), "works": len(works)})
    return out


def gather(ctx, *, outcome: str, reason: str | None) -> dict:
    """Everything the summary shows, as data (the run report)."""
    try:
        state = ctx.store.load_state()
    except StoreError:
        state = {}
    build = _result(ctx, "build")
    remaps = [list(r) for r in (build or {}).get("key_remaps") or []]
    barrier = _result(ctx, "barrier")
    gaps = _result(ctx, "gaps")
    check = _result(ctx, "check")
    refs = _result(ctx, "refs")
    blocking = list((check or {}).get("blocking") or [])
    rounds = _assembler_rounds(ctx, state)

    plan_domains = _plan_domains(ctx)
    res = _research(ctx, plan_domains, state)
    remap_table = {r[0]: r[1] for r in remaps if len(r) == 2}
    refused = [list(r) for r in (build or {}).get("key_refused") or []]
    domains = [_domain(ctx, d, res, remap_table, refused) for d in plan_domains]
    text_drops, flag_raised = _bib_texts(ctx, plan_domains, remap_table)
    outline_dropped = [x for x in (_result(ctx, "outline") or {}).get("works_dropped") or []
                       if isinstance(x, dict) and isinstance(x.get("keys"), list)]
    positions_unplanned = _positions_unplanned(ctx, plan_domains, res)

    sections = []
    for s in _outline_sections(ctx):
        rep = _report(ctx, f"write-{s['n']}")
        sections.append({"n": s["n"], "heading": s.get("heading"), "source_checked": rep is not None,
                         "claims_checked": rep.get("claims_checked") if rep else None,
                         "unsupported_cut": list(rep.get("unsupported_cut") or []) if rep else [],
                         "narrowed": list(rep.get("narrowed") or []) if rep else []})

    evidence = (check or {}).get("evidence") or {}
    quotes = (check or {}).get("quotes") or {}
    final_round = rounds[-1] if rounds else None
    split = _result(ctx, "split")
    render = _result(ctx, "render")

    revision = state.get("revision") if isinstance(state.get("revision"), dict) else None
    report = {
        "name": ctx.name,
        "outcome": outcome,
        "reason": reason,
        "continuable": not (outcome == "blocked" and isinstance(state.get("done"), dict)
                            and state["done"].get("continuable") is False),
        "revision": None if revision is None else {"of": revision.get("of"),
                                                   "note": revision.get("note")},
        "finder_effort": _finder_effort(state),
        "named_works": _named_works(ctx, remaps),
        "anchors": _anchors(ctx, barrier),
        "gaps": None if gaps is None else {
            "status": gaps.get("status"), "outcome": gaps.get("outcome"),
            "counts": gaps.get("counts"), "suggested": gaps.get("suggested"),
            "warnings": list((gaps.get("lines") or {}).get("warning") or []),
            "errors": list((gaps.get("lines") or {}).get("error") or []),
            "crash": list((gaps.get("lines") or {}).get("crash") or []),
            "hard_limit": bool(gaps.get("hard_limit")),
            "suggestions": [s for s in gaps.get("suggestions") or [] if isinstance(s, dict)]},
        "barrier": None if barrier is None else {
            "step_status": barrier.get("step_status"),
            "outcome": barrier.get("outcome"),
            "error": list((barrier.get("lines") or {}).get("error") or [])
            or ([barrier["reason"]] if barrier.get("step_status") != "ok" and barrier.get("reason") else []),
            "degraded_by": list(barrier.get("degraded_by") or []),
            "summary": barrier.get("summary") if isinstance(barrier.get("summary"), dict) else {},
            "report_extract": barrier.get("report_extract") or {}},
        "domains": domains,
        "research_per_domain": res["per_domain"],
        "merge_errors": _merge_errors(ctx),
        "shared_works": _shared_works(res),
        "merge_disagreements": _disagreements(res),
        "not_described": _not_described(ctx, state, res),
        "text_drops": text_drops,
        "flag_raised": flag_raised,
        "outline_works_dropped": outline_dropped,
        "positions_unplanned": positions_unplanned,
        "build_joined": _build_joined(res, remap_table),
        "key_refusals": [list(r) for r in refused],
        "sections": sections,
        "build": None if build is None else {
            "step_status": build.get("step_status"),
            "blocking": list(build.get("blocking") or []) if build.get("step_status") != "ok" else [],
            "fulltext_lost": list(build.get("fulltext_lost") or []),
            "overrides_changed": list(build.get("overrides_changed") or []),
            "heading_errors": list(build.get("heading_errors") or []),
            "assemble_warnings": list(build.get("assemble_warnings") or []),
            "key_remaps": remaps},
        "year_conflicts": _year_conflicts(build, rounds, blocking),
        "check": None if check is None else {
            "round": check.get("round"), "step_status": check.get("step_status"),
            "blocking": blocking,
            "check_lines": list((evidence.get("lines") or {}).get("check") or []),
            "evidence_warnings": list((evidence.get("lines") or {}).get("warning") or []),
            "quotes_summary": _quotes_summary_line(ctx, check),
            "quotes_counts": quotes.get("counts"),
            "quotes_warnings": [w for w in (quotes.get("lines") or {}).get("warn") or []
                                if w.startswith(("WARN uncited-fulltext:", "WARN cap:"))],
            "waivers_applied": list(check.get("waivers_applied") or [])},
        "references": None if refs is None else {
            "letter": list((refs.get("lines") or {}).get("letter") or []),
            "collision": [c for c in (refs.get("lines") or {}).get("collision") or []
                          if " ambiguous: " in c]},
        "fix_rounds": [{"round": r, "waived": list(rep.get("waived") or []),
                        "bib_edits": list(rep.get("bib_edits") or [])} for r, rep in rounds],
        "final_round": None if final_round is None else {
            "round": final_round[0], "left": list(final_round[1].get("left") or []),
            "retracted_not_stated": [x.get("sentence") for x in final_round[1].get("retracted_status") or []
                                     if isinstance(x, dict) and x.get("states_status") is False]},
        "delivery": {
            "split_errors": list((split or {}).get("split_errors") or []),
            "split_notices": list((split or {}).get("split_notices") or []),
            "not_built": list((render or {}).get("not_built") or []),
            "pdf_missing_characters": list((render or {}).get("pdf_missing_characters") or [])},
        "agents": _agents(ctx, state),
    }
    report["counts"] = {
        "domains": len(domains),
        "domains_accepted": sum(1 for d in domains if d["accepted"]),
        "domains_researched": sum(1 for d in domains if d["researched"]),
        "sources": sum(d["sources"] or 0 for d in domains),
        "source_issues": sum(len(d["source_issues"]) for d in domains),
        "not_kept": {k: sum(len(d["not_kept"][k]) for d in domains)
                     for k in ("verify", "merge", "annotate", "bib", "build")},
        "merged": sum(len(d["not_kept"]["merged"]) for d in domains),
        "untraced": sum(len(d["not_kept"]["untraced"]) for d in domains),
        "merge_errors": len(report["merge_errors"]),
        "shared_works": len(report["shared_works"]),
        "merge_disagreements": len(report["merge_disagreements"]),
        "not_described": {k: len(v) for k, v in report["not_described"].items()},
        "build_joined": len(report["build_joined"]),
        "key_refusals": len(report["key_refusals"]),
        "text_drops": len(text_drops),
        "flag_raised": len(flag_raised),
        "outline_works_dropped": sum(len(x["keys"]) for x in outline_dropped),
        "positions_unplanned": len(positions_unplanned),
        "not_confirmed": sum(len(d["not_confirmed"]) for d in domains),
        "sections": len(sections),
        "sections_source_checked": sum(1 for s in sections if s["source_checked"]),
        "fix_rounds": len(rounds),
        "check_lines": len(report["check"]["check_lines"]) if report["check"] else 0,
        "blocking": len(blocking),
        "year_conflicts": len(report["year_conflicts"]),
    }
    return report


# -------------------------------------------------------------- rendering


def _section(title: str, parts: list[str]) -> str | None:
    parts = [p for p in parts if p]
    return f"## {title}\n\n" + "\n\n".join(parts) if parts else None


def _md_named(data: dict) -> list[str]:
    nw = data["named_works"]
    parts = []
    for o in nw["overrides"]:
        if o["cited"] is None:
            cited = "Cited in the review: unknown (the review or its bibliography is not there)."
        elif o["cited"]:
            cited = "Cited in the review: yes."
        else:
            cited = "Cited in the review: no. The work is not included in the review."
        part = f"Tier override for {o['work']}:\n\n{_fence(o['line'])}\n\n{cited}"
        if o.get("quote_declined"):
            part += f"\n\n{QUOTE_DECLINED}"
        parts.append(part)
    for w in nw["not_identified"]:
        parts.append(f"{w['work']}: the named work could not be identified ({w['why']}), "
                     "so it has no override.")
    return parts


def _md_links(suggestions: list[dict]) -> str:
    rows = []
    for s in suggestions:
        title = f": {s.get('title')}" if s.get("title") else ""
        host = f" ({s.get('host')})" if s.get("host") else ""
        rows.append(f"- {s.get('url')}{host}{title}")
    return "\n".join(rows)


def _md_anchors(data: dict) -> list[str]:
    a = data["anchors"]
    parts = []
    for w in a["without_pdf"]:
        text = f"{w['work']}: no PDF ({w['why']})."
        if w["suggestions"]:
            text += "\n\n" + _md_links(w["suggestions"])
        elif w.get("suggestions_error"):
            text += f" The link search failed: {w['suggestions_error']}"
        else:
            text += " No links were offered."
        parts.append(text)
    if any(w["suggestions"] for w in a["without_pdf"]):
        parts.append(SUGGESTIONS_NOTE)
    for u in a["unbound"]:
        parts.append(f'{_plain(u.get("surname"))} {u.get("year") or ""}, "{_plain(u.get("title"))}": '
                     "the stored PDF could not be bound to its bib entry (the usual cause is a "
                     "year the metadata cleaner changed), so the review did not use its text.")
    return parts


def _md_gaps(data: dict) -> list[str]:
    g = data["gaps"]
    if g is None:
        return []
    parts = []
    if g["crash"]:
        parts.append("The gap-text pass did not finish normally; its output:")
        parts.extend(_fence(x) for x in g["crash"])
        if g["hard_limit"]:
            parts.append("The pass was stopped; the PDFs it stored before then still count.")
    else:
        counts = ", ".join(f"{k} {v}" for k, v in (g["counts"] or {}).items())
        parts.append(f"Gap texts: {counts or 'none'}; {g['suggested']} suggested.")
    if g["errors"]:
        parts.append("Errors:")
        parts.extend(_fence(x) for x in g["errors"])
    if g["warnings"]:
        parts.append("Warnings:")
        parts.extend(_fence(x) for x in g["warnings"])
    if g["suggestions"]:
        rows = []
        for s in g["suggestions"]:
            rows.append(f'{_plain(s.get("surname"))} {s.get("year") or ""}, "{_plain(s.get("title"))}":'
                        f"\n\n{_md_links([x for x in s.get('suggestions') or [] if isinstance(x, dict)])}")
        parts.append("Works without a text for which links were found:")
        parts.extend(rows)
        parts.append(SUGGESTIONS_NOTE + " This review was finished without them.")
    return parts


_SOURCE_NAMES = {"s2": ("Semantic Scholar", "S2_API_KEY"), "core": ("CORE", "CORE_API_KEY"),
                 "openalex": ("OpenAlex", None), "ndpr": ("NDPR", None)}


def _abstract_cut_sentence(ac: dict, stopped=()) -> str | None:
    """The sentences for an abstract check cut short, shared by the full
    report and the digest. ``stopped`` is the barrier summary's
    ``abstract_sources_stopped``: the sources the check stopped asking after
    their own run of transport failures. The advice to check a key or an
    outage goes with a stopped source only; a single failed probe is noise,
    and advising on it misled a run whose keys were fine."""
    parts = []
    names = [str(x) for x in stopped or () if isinstance(x, str)]
    if names:
        shown = [_SOURCE_NAMES.get(n, (n, None))[0] for n in names]
        keys = [k for n in names for k in [_SOURCE_NAMES.get(n, (n, None))[1]] if k]
        failed = ac.get("transport_failed") or 0
        text = (f"The abstract check stopped asking {' and '.join(shown)} after repeated "
                f"connection failures; {failed} entries no other source could confirm stay "
                "citable, without claims about what they argue.")
        status = " and ".join(f"{n}'s status" for n in shown)
        text += (f" For whoever runs PhilLit: check {' and '.join(keys)} and {status} before "
                 "the next review." if keys else
                 f" For whoever runs PhilLit: check {status} before the next review.")
        parts.append(text)
    deadline = ac.get("corroboration_deadline") or 0
    errors = ac.get("probe_error") or 0
    if deadline and errors:
        parts.append(f"{deadline} entries were not checked after the abstract check's own "
                     f"plumbing failed {errors} times (see the barrier's step output): those "
                     "works stay citable, without claims about what they argue.")
    elif deadline:
        parts.append(f"{deadline} entries did not fit the abstract check's time bound: those "
                     "works stay citable, without claims about what they argue.")
    return " ".join(parts) or None


def _md_barrier(data: dict) -> list[str]:
    b = data["barrier"]
    if b is None:
        return []
    parts = []
    if b["step_status"] != "ok":
        parts.append("The evidence barrier failed:")
        parts.extend(_fence(x) for x in b["error"])
    if b["degraded_by"]:
        parts.append("The barrier ran degraded, because of:")
        parts.extend(_fence(x) for x in b["degraded_by"])
    s, ex = b["summary"], b["report_extract"]
    vv = s.get("venue_vetting") if isinstance(s.get("venue_vetting"), dict) else None
    if vv and vv.get("status") != "complete":
        why_obj = ex.get("venue_vetting") or {}
        why = why_obj.get("reason") or why_obj.get("error") or "no reason given"
        text = f"Venue check: {vv.get('status')} ({why})."
        if vv.get("status") == "skipped":
            text += " OPENALEX_API_KEY is optional; obtaining one is free."
        parts.append(text)
    sn = s.get("status_notice") if isinstance(s.get("status_notice"), dict) else None
    if sn and sn.get("status") != "complete":
        why = (ex.get("status_notice") or {}).get("reason") or sn.get("reason") or "no reason given"
        parts.append(f"Publication-status lookup: {sn.get('status')} ({why}).")
    ac = s.get("abstract_corroboration") if isinstance(s.get("abstract_corroboration"), dict) else None
    if ac:
        parts.append("Abstract check: " + ", ".join(f"{k} {v}" for k, v in ac.items()) + ".")
        sentence = _abstract_cut_sentence(ac, s.get("abstract_sources_stopped") or ())
        if sentence:
            parts.append(sentence)
    ft = s.get("fulltext") if isinstance(s.get("fulltext"), dict) else None
    if ft:
        bits = []
        if ft.get("status") == "error":
            err = (ex.get("fulltext") or {}).get("error")
            bits.append(f"status error ({err}); no entry earned EVIDENCE-FULLTEXT this run"
                        if err else "status error; no entry earned EVIDENCE-FULLTEXT this run")
        rejected = ft.get("rejected") or {}
        if isinstance(rejected, dict) and any(rejected.values()):
            bits.append("rejected: " + ", ".join(f"{k} {v}" for k, v in rejected.items() if v))
        if ft.get("deadline"):
            bits.append(f"{ft['deadline']} PDFs not reached before the deadline")
        if ft.get("unbound_records"):
            bits.append(f"{ft['unbound_records']} stored PDFs matched no entry")
        if bits:
            parts.append("Full-text pass: " + "; ".join(bits) + ".")
    return parts


def _md_sources(data: dict) -> list[str]:
    parts = []
    for d in data["domains"]:
        for issue in d["source_issues"]:
            parts.append(_fence(f"Domain {d['name']}: {issue}"))
    for d in data["domains"]:
        if d["accepted"] and not d["source_issues"] and d["notable_gaps"]:
            parts.append(f"Domain {d['name']} reported no source issues; its NOTABLE_GAPS "
                         f"text:\n\n{_fence(d['notable_gaps'])}")
    return parts


_NOT_KEPT = (("verify", "dropped by Verify"), ("merge", "dropped by Merge"),
             ("annotate", "dropped by the annotator"),
             ("bib", "dropped by the bib step"), ("build", "joined into another work by Build"))
_MERGED_WORDS = "merged into a kept work (kept in that work's entry; the candidate has no entry of its own)"


def _md_not_kept(data: dict) -> list[str]:
    parts = [PER_DOMAIN_NOTE] if data.get("research_per_domain") else []
    for d in data["domains"]:
        nk = d["not_kept"]
        for key, words in _NOT_KEPT:
            if nk[key]:
                parts.append(f"Domain {d['name']}, {words}:")
                parts.extend(_fence(x) for x in nk[key])
        if nk["merged"]:
            parts.append(f"Domain {d['name']}, {_MERGED_WORDS}:")
            parts.extend(_fence(x) for x in nk["merged"])
        if nk["untraced"]:
            parts.append(f"Domain {d['name']}, candidates no record accounts for (a broken "
                         "record: report it):")
            parts.extend(_fence(x) for x in nk["untraced"])
    return parts


def _domain_list(names) -> str:
    return ", ".join(str(x) for x in names) or "no domain"


def _md_merge_errors(data: dict) -> list[str]:
    parts = []
    if data["merge_errors"]:
        parts.append("The merge step failed, so no domain was annotated from merged works:")
        parts.extend(_fence(x) for x in data["merge_errors"])
    return parts


def _md_shared(data: dict) -> list[str]:
    parts = []
    names = {d["n"]: d["name"] for d in data["domains"]}
    for w in data["shared_works"]:
        found = _domain_list(f"{d['name'] or names.get(d['n'])}" for d in w["domains"])
        kept = _domain_list(names.get(n, n) for n in w["kept_by"])
        parts.append(_fence(f"{w['key']} ({w['work']})"))
        text = f"Found by {found}; kept by {kept}."
        if w["dropped_by"]:
            text += " Dropped by " + _domain_list(names.get(x["n"], x["n"])
                                                  for x in w["dropped_by"]) + ", with the reason:"
            parts.append(text)
            parts.extend(_fence(f"Domain {names.get(x['n'], x['n'])}: {x['reason']}")
                         for x in w["dropped_by"])
        else:
            parts.append(text)
    return parts


def _md_disagreements(data: dict) -> list[str]:
    parts = []
    names = {d["n"]: d["name"] for d in data["domains"]}
    for x in data["merge_disagreements"]:
        parts.append(f"{x['key']} ({x['work']}): the records Merge joined differ in {x['field']}. "
                     "The work's entry takes the value of the record Merge picked:")
        rows = [f"domain {names.get(v['domain'], v['domain'])}, {v['local']}: "
                f"{'(none)' if v['value'] is None else v['value']}" for v in x["values"]]
        parts.append(_fence("\n".join(rows)))
    return parts


_NOT_DESCRIBED = (
    ("no_verbatim_page", "The page has no usable verbatim text, so the entry describes no "
                         "argument and has no fills or span:"),
    ("abstained", "The describer abstained, because the text does not state the argument:"),
    ("failed_batch", "The describer gave no valid description (the review was blocked):"))


def _md_not_described(data: dict) -> list[str]:
    parts = []
    for key, words in _NOT_DESCRIBED:
        items = data["not_described"][key]
        if items:
            parts.append(words)
            rows = []
            for x in items:
                tail = f"; batch {x['batch']}, {x['attempts']} failed attempt(s)" \
                    if key == "failed_batch" else ""
                rows.append(f"{x['key']} ({x['work']}), kept by {_domain_list(x['domains'])}{tail}")
            parts.append(_fence("\n".join(rows)))
    return parts


def _text_drop_line(x: dict, names: dict) -> str:
    where = f"Domain {names.get(x.get('domain'), x.get('domain'))}"
    named = ", ".join(str(k) for k in x.get("named") or [])
    if x.get("kind") == "comment":
        what = f"comment on {x.get('key')}" + (f" (it names {named})" if named else "")
    elif x.get("kind") == "member":
        what = f"member {named} of position '{x.get('position')}'"
    else:
        what = f"relation line of position '{x.get('position')}'" \
            + (f" (it names {named})" if named else "")
    return f"{where}, {what}: {x.get('reason')}"


def _md_text_drops(data: dict) -> list[str]:
    if not data["text_drops"]:
        return []
    names = {d["n"]: d["name"] for d in data["domains"]}
    return [("The bib step left out these comments, position members and relation lines "
             "the annotator wrote, each for the reason given:"),
            *(_fence(_text_drop_line(x, names)) for x in data["text_drops"])]


def _md_outline_dropped(data: dict) -> list[str]:
    if not data["outline_works_dropped"]:
        return []
    return [("The synthesis planner named these works in a section's works list, but no "
             "domain bibliography holds them, so no writer received them:"),
            _fence("\n".join(f"Section {x.get('n')} ({x.get('heading')}): "
                              + ", ".join(str(k) for k in x["keys"])
                              for x in data["outline_works_dropped"]))]


def _md_positions_unplanned(data: dict) -> list[str]:
    if not data.get("positions_unplanned"):
        return []
    names = {d["n"]: d["name"] for d in data["domains"]}
    return [("No section of the outline plans a work of these positions (domain, position, "
             "number of works); the planner may have listed them as left out in its notes:"),
            _fence("\n".join(f"Domain {x['domain']} ({names.get(x['domain'])}): {x['position']}, "
                              + _n(x["works"], "work")
                              for x in data["positions_unplanned"]))]


def _md_flag_raised(data: dict) -> list[str]:
    if not data["flag_raised"]:
        return []
    return [("Kept works raised to High because their citation count is high for their "
             "age (the annotator had rated them lower):"),
            _fence("\n".join(data["flag_raised"]))]


def _md_build_joined(data: dict) -> list[str]:
    parts = []
    for x in data["build_joined"]:
        def one(key, label):
            return f"{key} ({label})" if label else key
        parts.append("Build joined these two works; Merge had kept them apart. The survivor's "
                     "note wins:")
        parts.append(_fence(f"{one(x['removed'], x['removed_work'])} -> "
                            f"{one(x['survivor'], x['survivor_work'])}"))
    return parts


def _md_key_refusals(data: dict) -> list[str]:
    from pipeline_steps import key_refused_finding  # noqa: PLC0415
    return [_fence(key_refused_finding(*r)) for r in data["key_refusals"] if len(r) == 3]


def _md_not_confirmed(data: dict) -> list[str]:
    parts = []
    for d in data["domains"]:
        if d["not_confirmed"]:
            parts.append(f"Domain {d['name']}, kept on the work's own database record, without "
                         "CrossRef's fields (key, source: how CrossRef's record disagreed):")
            parts.extend(_fence(f"{w['key']} ({w['source']}): {w['detail']}")
                         for w in d["not_confirmed"])
    return parts


def _md_sections(data: dict) -> list[str]:
    parts = []
    for s in data["sections"]:
        name = f"Section {s['n']} ({s['heading']})"
        if not s["source_checked"]:
            parts.append(f"{name}: not source-checked (its writer gave no valid report).")
            continue
        if s["unsupported_cut"]:
            parts.append(f"{name}, unsupported and cut:")
            parts.extend(_fence(x) for x in s["unsupported_cut"])
        if s["narrowed"]:
            parts.append(f"{name}, narrowed:")
            parts.extend(_fence(x) for x in s["narrowed"])
    return parts


def _md_build(data: dict) -> list[str]:
    b = data["build"]
    if b is None:
        return []
    parts = []
    if b["blocking"]:
        parts.append("The build step failed:")
        parts.extend(_fence(x) for x in b["blocking"])
    for title, key in (("Full texts lost in the merge:", "fulltext_lost"),
                       ("Override lines that gained a surviving key:", "overrides_changed"),
                       ("Heading errors:", "heading_errors"),
                       ("Assembly warnings:", "assemble_warnings")):
        if b[key]:
            parts.append(title)
            parts.extend(_fence(x) for x in b[key])
    return parts


def _md_years(data: dict) -> list[str]:
    parts = []
    for c in data["year_conflicts"]:
        y = c["crossref_year"] if c["crossref_year"] is not None else "no year"
        e = c["ended"]
        if e["how"] == "fixed":
            end = f"Ended: fixed in fix round {e['round']}."
        elif e["how"] == "left":
            end = f"Ended: left in fix round {e['round']}, with the reason:\n\n{_fence(e['reason'])}"
        else:
            end = f"Ended: {e['how']}."
        parts.append(f"{_fence(c['finding'])}\n\nCrossRef (may be the online-first year): {y}.\n\n{end}")
    return parts


def _md_checks(data: dict) -> list[str]:
    c = data["check"]
    if c is None:
        return []
    parts = [f"Final check: round {c['round']}."]
    if c["blocking"]:
        parts.append("Blocking findings:")
        parts.extend(_fence(x) for x in c["blocking"])
    if c["check_lines"]:
        parts.append("CHECK lines of the last run:")
        for line in c["check_lines"]:
            block = _fence(line)
            if line.endswith(OVERRIDE_TAG):
                block += "\n\nThe user asked for this work."
            parts.append(block)
    if c["evidence_warnings"]:
        parts.extend(_fence(x) for x in c["evidence_warnings"])
    fr = data["final_round"]
    if fr and fr["retracted_not_stated"]:
        parts.append("Sentences citing a retracted or withdrawn work whose passage does not "
                     "state the status:")
        parts.extend(_fence(x) for x in fr["retracted_not_stated"] if isinstance(x, str))
    if c["quotes_summary"]:
        parts.append(_fence(c["quotes_summary"]))
    parts.extend(_fence(x) for x in c["quotes_warnings"])
    refs = data["references"]
    if refs:
        if refs["letter"]:
            parts.append("Year-letter lines from References:")
            parts.extend(_fence(x) for x in refs["letter"])
        if refs["collision"]:
            parts.append("Unresolved citation collisions:")
            parts.extend(_fence(x) for x in refs["collision"])
    return parts


def _md_rounds(data: dict) -> list[str]:
    parts = []
    for r in data["fix_rounds"]:
        rows = []
        for w in r["waived"]:
            if isinstance(w, dict):
                rows.append(f"Waived:\n\n{_fence(str(w.get('finding')))}\n\nReason:\n\n"
                            f"{_fence(str(w.get('reason')))}")
        for edit in r["bib_edits"]:
            rows.append(f"Bib edit:\n\n{_fence(str(edit))}")
        if rows:
            parts.append(f"### Fix round {r['round']}\n\n" + "\n\n".join(rows))
    fr = data["final_round"]
    if fr and fr["left"]:
        rows = []
        for x in fr["left"]:
            if isinstance(x, dict):
                rows.append(f"{_fence(str(x.get('finding')))}\n\nReason:\n\n{_fence(str(x.get('reason')))}")
        if rows:
            parts.append(f"### Left by the final round ({fr['round']})\n\n" + "\n\n".join(rows))
    return parts


def _md_delivery(data: dict) -> list[str]:
    d = data["delivery"]
    parts = [_fence(x) for x in (*d["split_errors"], *d["split_notices"])]
    if d["not_built"]:
        parts.extend(_fence(x) for x in d["not_built"])
        parts.append(NOT_BUILT_NOTE)
    if d["pdf_missing_characters"]:
        parts.extend(_fence(x) for x in d["pdf_missing_characters"])
        parts.append(PDF_CHARS_POINTER)
    return parts


def _md_agents(data: dict) -> list[str]:
    a = data["agents"]
    parts = []
    for row in a["failed"]:
        if row.get("rejected"):
            parts.append(f"{row['unit']}: {AGENT_REJECTED}(attempts: {row['attempts']}); "
                         f"{CONTINUE_SENTENCE}")
            parts.append(_fence(row["rejected"]))
        else:
            parts.append(f"{row['unit']}: {AGENT_FAILED} (attempts: {row['attempts']}).")
    for row in a["unfinished"]:
        parts.append(f"{row['unit']}: no valid report yet (attempts: {row['attempts']}).")
    for role in sorted(a["roles"]):
        r = a["roles"][role]
        line = f"{role}: {r['units']} unit(s), {r['attempts']} attempt(s)"
        retried = [f"{x['unit']} took {x['attempts']} attempts" for x in r["retried"] if x["accepted"]]
        parts.append(line + (f"; {', '.join(retried)}" if retried else "") + ".")
    if a["broadened"]:
        parts.append("Domains given a broadened attempt: " + ", ".join(a["broadened"]) + ".")
    if a["worker_restarts"]:
        parts.append(f"The pipeline worker was restarted {a['worker_restarts']} time(s).")
    return parts


def _next_sentence(data: dict) -> str:
    """What starting the review again does, for a blocked or stopped run."""
    return CONTINUE_SENTENCE if data.get("continuable", True) else DEAD_END_SENTENCE


def render_markdown(data: dict) -> str:
    outcome, reason = data["outcome"], data["reason"]
    blocks = [f"# Run summary: {data['name']}"]
    rev = data.get("revision")
    if rev:
        source = rev.get("of") or "a delivered review (its name was not recorded)"
        blocks.append(f"Revision of {source}: {rev.get('note') or ''}".rstrip())
    if outcome in ("blocked", "stopped"):
        word = "Blocked" if outcome == "blocked" else "Stopped"
        blocks.append(f"{word}: {reason or 'no reason was recorded'}\n\n{_next_sentence(data)}")
    for o in data["named_works"]["below_abstract"]:
        blocks.append(f"{o['work']} ({', '.join(o['keys'])}, {o['tier']}): {NAMED_WORK_RISK}")
    if outcome == "ready":
        blocks.append("The review passed its checks. This summary was written just before "
                      "the review was published.")
    blocks.append(f"Literature finders ran at effort {data.get('finder_effort') or 'medium'}.")
    for title, fn in (("Named works", _md_named), ("Anchors", _md_anchors),
                      ("Gap texts", _md_gaps), ("Evidence barrier", _md_barrier),
                      ("Merge errors", _md_merge_errors), ("Shared works", _md_shared),
                      ("Merge disagreements", _md_disagreements),
                      ("Source issues during literature search", _md_sources),
                      ("Candidates not kept", _md_not_kept),
                      ("Not described", _md_not_described),
                      ("Annotator text left out", _md_text_drops),
                      ("Raised to High by citation count", _md_flag_raised),
                      ("Not confirmed by CrossRef", _md_not_confirmed),
                      ("Outline works left out", _md_outline_dropped),
                      ("Positions no section plans", _md_positions_unplanned),
                      ("Sections", _md_sections), ("Build", _md_build),
                      ("Build joined works Merge kept apart", _md_build_joined),
                      ("Key refusals", _md_key_refusals),
                      ("Year conflicts", _md_years), ("Checks", _md_checks),
                      ("Fix rounds", _md_rounds), ("Delivery", _md_delivery),
                      ("Agents", _md_agents)):
        sec = _section(title, fn(data))
        if sec:
            blocks.append(sec)
    return "\n\n".join(blocks) + "\n"


# ------------------------------------------------------------------ digest

# Plain names for the evidence tiers, in the order the digest lists them.
_TIER_WORDS = (("EVIDENCE-FULLTEXT", "full text"), ("EVIDENCE-ABSTRACT", "abstract"),
               ("EVIDENCE-WEB", "web page"), ("EVIDENCE-CONTEXT", "encyclopedia context"),
               ("EVIDENCE-EXISTENCE", "existence only"), ("EVIDENCE-NONE", "none"))


def _n(count: int, one: str, many: str | None = None) -> str:
    return f"{count} {one if count == 1 else (many or one + 's')}"


def render_digest(data: dict, summary_rel: str) -> str:
    """The short digest the user is shown at the end: a fixed-rule
    view of the run report. It names every kind of problem the full report
    holds as one line with a count and the full report's section, and never
    a problem the report does not hold; the opening lines (outcome, reason,
    named works below EVIDENCE-ABSTRACT) are the full report's own. The last
    line points to ``summary_rel``."""
    outcome, reason = data["outcome"], data["reason"]
    lines = []
    rev = data.get("revision")
    if rev:
        source = rev.get("of") or "a delivered review (its name was not recorded)"
        lines.append(f"Revision of {source}: {rev.get('note') or ''}".rstrip())
    if outcome in ("blocked", "stopped"):
        word = "Blocked" if outcome == "blocked" else "Stopped"
        lines.append(f"{word}: {reason or 'no reason was recorded'} {_next_sentence(data)}")
    else:
        lines.append("The review passed its checks.")
    for o in data["named_works"]["below_abstract"]:
        lines.append(f"{o['work']} ({', '.join(o['keys'])}, {o['tier']}): {NAMED_WORK_RISK}")
    if data.get("finder_effort") not in (None, "medium"):
        lines.append(f"Literature finders ran at effort {data['finder_effort']} "
                     "(see the full report).")

    c = data["counts"]
    researched = c.get("domains_researched", c["domains_accepted"])
    built = ""
    if researched > c["domains_accepted"]:
        built = (f", {_n(c['domains_accepted'], 'bibliography', 'bibliographies')} "
                 "built")
    lines.append(f"Coverage: {researched} of {_n(c['domains'], 'domain')} researched"
                 f"{built}, {_n(c['sources'], 'source')}; {c['sections_source_checked']} "
                 f"of {_n(c['sections'], 'section')} source-checked.")
    b = data["barrier"] or {}
    summary = b.get("summary") or {}
    tiers = summary.get("tiers") if isinstance(summary.get("tiers"), dict) else {}
    if tiers:
        known = dict(_TIER_WORDS)
        bits = [f"{tiers[k]} {w}" for k, w in _TIER_WORDS if tiers.get(k)]
        bits += [f"{v} {k}" for k, v in tiers.items() if k not in known and v]
        lines.append("Evidence per bibliography entry: " + ", ".join(bits) + ".")
    if data["barrier"] is None:
        if outcome != "ready":
            lines.append("The evidence barrier has not run.")
    elif b.get("step_status") != "ok":
        lines.append("The evidence barrier failed (see Evidence barrier).")
    elif b.get("degraded_by"):
        lines.append("The evidence barrier ran degraded (see Evidence barrier).")
    ac = summary.get("abstract_corroboration")
    sentence = (_abstract_cut_sentence(ac, summary.get("abstract_sources_stopped") or ())
                if isinstance(ac, dict) else None)
    if sentence:
        lines.append(sentence)
    elif isinstance(ac, dict) and ((ac.get("transport_failed") or 0) + (ac.get("probe_error") or 0)):
        lines.append(f"The abstract check had {ac.get('transport_failed') or 0} transport failures "
                     f"and {ac.get('probe_error') or 0} probe errors (see Evidence barrier).")
    for key, label in (("venue_vetting", "Venue check"), ("status_notice", "Publication-status lookup")):
        part = summary.get(key)
        if isinstance(part, dict) and part.get("status") not in (None, "complete"):
            lines.append(f"{label}: {part.get('status')} (see Evidence barrier).")
    ft = summary.get("fulltext")
    if isinstance(ft, dict) and (ft.get("status") == "error" or ft.get("deadline")
                                 or ft.get("unbound_records")
                                 or any((ft.get("rejected") or {}).values())):
        lines.append("The full-text pass reported problems (see Evidence barrier).")

    if c["sections_source_checked"] < c["sections"]:
        lines.append(f"{_n(c['sections'] - c['sections_source_checked'], 'section')} not "
                     "source-checked (see Sections).")
    if researched < c["domains"]:
        lines.append(f"{_n(c['domains'] - researched, 'domain')} without accepted "
                     "research (see Agents).")
    named = data["named_works"]
    for w in named["not_identified"]:
        lines.append(f"{w['work']}: the named work could not be identified ({w['why']}), "
                     "so it has no override (see Named works).")
    for o in named["overrides"]:
        cited = {True: "cited", False: "not cited, so not included",
                 None: "citation unknown"}[o["cited"]]
        lines.append(f"{o['work']}: admitted by a tier override ({o['tier']}); {cited} "
                     "(see Named works).")
        if o.get("quote_declined"):
            lines.append(f"{o['work']}: {QUOTE_DECLINED}")
    anchors = data["anchors"]
    if anchors["without_pdf"] or anchors["unbound"]:
        lines.append(f"{_n(len(anchors['without_pdf']) + len(anchors['unbound']), 'anchor work')} "
                     "without a usable PDF (see Anchors).")
    g = data["gaps"]
    if g is not None:
        if g["crash"] or g["errors"]:
            lines.append("The gap-text pass reported errors (see Gap texts).")
        missing = (g["counts"] or {}).get("not_found") or 0
        if missing:
            text = f"{_n(missing, 'work')} without a full text found"
            if g["suggestions"]:
                text += f"; links for {len(g['suggestions'])} are in the full report (see Gap texts)"
            lines.append(text + ".")
    if c["source_issues"]:
        lines.append(f"{_n(c['source_issues'], 'search-source issue')} during the literature "
                     "search (see Source issues during literature search).")
    if c["merge_errors"]:
        lines.append("The merge step failed (see Merge errors).")
    if data.get("research_per_domain"):
        lines.append(PER_DOMAIN_NOTE)
    nk = c["not_kept"]
    if any(nk.values()):
        bits = [f"{nk[k]} {w}" for k, w in _NOT_KEPT if nk[k]]
        lines.append(f"{_n(sum(nk.values()), 'candidate')} not kept: " + ", ".join(bits)
                     + " (see Candidates not kept).")
    if c["merged"]:
        lines.append(f"{_n(c['merged'], 'candidate')} merged into a kept work "
                     "(see Candidates not kept).")
    if c["untraced"]:
        lines.append(f"{_n(c['untraced'], 'candidate')} with no traceable disposition, which "
                     "means a record is broken (see Candidates not kept).")
    if c["shared_works"]:
        lines.append(f"{_n(c['shared_works'], 'work')} found by more than one domain "
                     "(see Shared works).")
    if c["merge_disagreements"]:
        lines.append(f"{_n(c['merge_disagreements'], 'field')} where the records of a merged "
                     "work disagree (see Merge disagreements).")
    nd = c["not_described"]
    if any(nd.values()):
        words = {"no_verbatim_page": "page without verbatim text",
                 "abstained": "abstained by the describer", "failed_batch": "failed batch"}
        lines.append(f"Argument not described for {_n(sum(nd.values()), 'kept work')}: " + ", ".join(f"{nd[k]} {words[k]}" for k in words if nd[k])
                     + " (see Not described).")
    if c["not_confirmed"]:
        lines.append(f"{_n(c['not_confirmed'], 'kept work')} not confirmed by CrossRef "
                     "(see Not confirmed by CrossRef).")
    if c["text_drops"]:
        lines.append(f"{_n(c['text_drops'], 'comment or position line', 'comments or position lines')} "
                     "of the annotator left out (see Annotator text left out).")
    if c.get("outline_works_dropped"):
        lines.append(f"{_n(c['outline_works_dropped'], 'work')} the outline named but no "
                     "domain bibliography holds were left out (see Outline works left out).")
    if c.get("positions_unplanned"):
        lines.append(f"{_n(c['positions_unplanned'], 'position')} no section plans a work of "
                     "(see Positions no section plans).")
    if c["flag_raised"]:
        lines.append(f"{_n(c['flag_raised'], 'work')} raised to High by citation count "
                     "(see Raised to High by citation count).")
    cut = sum(len(s["unsupported_cut"]) for s in data["sections"])
    narrowed = sum(len(s["narrowed"]) for s in data["sections"])
    if cut or narrowed:
        bits = [b for b in (cut and f"cut {_n(cut, 'unsupported claim')}",
                            narrowed and f"narrowed {_n(narrowed, 'claim')}") if b]
        lines.append("Writers " + " and ".join(bits) + " (see Sections).")
    build = data["build"] or {}
    if c["build_joined"]:
        lines.append(f"{_n(c['build_joined'], 'pair')} of works Build joined that Merge kept "
                     "apart (see Build joined works Merge kept apart).")
    if c["key_refusals"]:
        lines.append(f"{_n(c['key_refusals'], 'key refusal')} (see Key refusals).")
    if build.get("fulltext_lost"):
        lines.append(f"{_n(len(build['fulltext_lost']), 'work')} lost the full-text tier in the "
                     "merge (see Build).")
    if build.get("assemble_warnings") or build.get("heading_errors"):
        lines.append("Assembly warnings (see Build).")
    if data["year_conflicts"]:
        lines.append(f"{_n(len(data['year_conflicts']), 'year conflict')} (see Year conflicts).")
    refs = data["references"] or {}
    ref_lines = len(refs.get("letter") or []) + len(refs.get("collision") or [])
    if ref_lines:
        lines.append(f"{_n(ref_lines, 'reference-list line')} to check (see Checks).")
    check = data["check"] or {}
    if check.get("blocking"):
        lines.append(f"{_n(len(check['blocking']), 'blocking finding')} (see Checks).")
    fr = data["final_round"] or {}
    retracted = [x for x in fr.get("retracted_not_stated") or [] if isinstance(x, str)]
    if retracted:
        verb = "cites" if len(retracted) == 1 else "cite"
        lines.append(f"{_n(len(retracted), 'sentence')} {verb} a retracted or withdrawn work "
                     "without stating it (see Checks).")
    if check.get("check_lines"):
        lines.append(f"{_n(len(check['check_lines']), 'advisory CHECK line')} (see Checks).")
    warnings = len(check.get("evidence_warnings") or []) + len(check.get("quotes_warnings") or [])
    if warnings:
        lines.append(f"{_n(warnings, 'check warning')} (see Checks).")
    waived = sum(len(r["waived"]) for r in data["fix_rounds"])
    edits = sum(len(r["bib_edits"]) for r in data["fix_rounds"])
    left = len(fr.get("left") or [])
    if waived or edits or left:
        bits = [b for b in (waived and f"waived {_n(waived, 'lint finding')}",
                            edits and f"edited the bibliography {_n(edits, 'time')}",
                            left and f"left {_n(left, 'finding')} with a reason") if b]
        lines.append("The assembler " + ", ".join(bits) + " (see Fix rounds).")
    d = data["delivery"]
    if d["not_built"] or d["split_errors"] or d["pdf_missing_characters"]:
        lines.append("Delivery problems (see Delivery).")
    elif d["split_notices"]:
        lines.append("Delivery notes (see Delivery).")
    agents = data["agents"]
    if agents.get("failed") or agents.get("unfinished"):
        lines.append("Some agents gave no valid report (see Agents).")
    lines.append(f"Full report: {summary_rel}")
    return "\n".join(lines) + "\n"


def compose_summary(ctx, *, outcome: str, reason: str | None) -> tuple[dict, str]:
    """(run report, Markdown) for ``outcome`` ready | blocked | stopped."""
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown outcome: {outcome!r}")
    data = gather(ctx, outcome=outcome, reason=reason)
    return data, render_markdown(data)
