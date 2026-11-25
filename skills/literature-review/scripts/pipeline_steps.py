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
today's tier-override rule (SKILL.md Phase 4, step 1).

The second part holds Build (assemble, normalize headings, dedupe; key remaps
applied to the override file; the CrossRef year of every year conflict), the
References step and Check (lint, the telemetry checker, the quotation gate).
``evaluate_blocking`` is the one owner of what blocks; ``findings.json`` is
the assembler's work list; ``check_is_clean_and_current`` is the gate Deliver
and Publish ask. A check counts only for the bytes it read: its record holds
the manifest ``check_inputs`` gave before the checkers ran, and the
``checker_digest`` of the code that judged them.

Standard library plus the repo's own modules; no environment is read at
import time.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, TypedDict

_HERE = Path(__file__).resolve().parent
_HOOKS = _HERE.parent.parent.parent / "hooks"
for _p in (str(_HERE), str(_HOOKS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pipeline_parse  # noqa: E402
from bib_comments import is_verbatim_block  # noqa: E402
from bib_identity import (  # noqa: E402
    first_author_surname,
    normalize_doi,
    same_work_year,
    title_key,
)
from generate_bibliography import clean_bibtex_str  # noqa: E402
from pipeline_store import PIPELINE_DIR, Store, manifest  # noqa: E402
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
FULLTEXT_DIR = "intermediate_files/fulltext"

# Tiers at which a named work needs no override (SKILL.md Phase 4, step 1).
STRONG_TIERS = frozenset({"EVIDENCE-FULLTEXT", "EVIDENCE-ABSTRACT",
                          "EVIDENCE-CONTEXT", "EVIDENCE-WEB"})
OVERRIDE_PREFIX = "Tier override (user request):"

_STEP_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_DOMAIN_BIB_RE = re.compile(r"^literature-domain-(\d+)\.bib$")


class StepResult(TypedDict):
    status: str          # ok | blocked | crashed
    blocking: list[str]
    lines: dict


@dataclass
class Ctx:
    """What every step gets: the review folder, the workspace (the cwd of
    every wrapped script), the review name, the store, the scripts folder,
    and ``run(step, argv) -> (rc, stdout, stderr)``."""
    workdir: Path
    workspace: Path
    name: str
    store: Store
    scripts: Path
    run: Callable[[str, list[str]], tuple[int, str, str]]


def make_ctx(workdir: Path, workspace: Path, name: str) -> Ctx:
    """The real context: ``run`` executes ``[sys.executable, *argv]``."""
    workdir = Path(workdir)
    workspace = Path(workspace)

    def run(step: str, argv: list[str]) -> tuple[int, str, str]:
        if not isinstance(step, str) or not _STEP_RE.match(step):
            raise ValueError(f"invalid step name: {step!r}")
        proc = subprocess.run(
            [sys.executable, *[str(a) for a in argv]],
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

    return Ctx(workdir=workdir, workspace=workspace, name=name, store=Store(workdir),
               scripts=_HERE, run=run)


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
        data = json.loads(path.read_text(encoding="utf-8"))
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


# ----------------------------------------------------------------------- gaps


def step_gaps(ctx: Ctx, n_domains: int) -> StepResult:
    """``acquire_fulltext.py W --gaps --domains N``. Never blocks: a crash or a
    hard-limit stop is recorded with its verbatim output and the run goes on
    to the barrier, as today's skill does."""
    unit = "gaps"
    ctx.store.journal("begin", unit=unit)
    bibs = _domain_bibs(n_domains)
    inputs = manifest(ctx.workdir, bibs)
    argv = [str(ctx.scripts / "acquire_fulltext.py"), str(ctx.workdir),
            "--gaps", "--domains", str(n_domains)]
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
        result["suggestions"] = [
            {k: e.get(k) for k in ("domain", "key", "surname", "year", "title", "suggestions")}
            for e in report.get("entries") or []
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


def step_barrier(ctx: Ctx, n_domains: int) -> StepResult:
    """``evidence_barrier.py W --domains N``. A nonzero exit blocks, with the
    summary's ``error`` line verbatim; exit 0 with output the parser does not
    accept is a crash, which blocks too; ``degraded`` passes with
    ``degraded_by``."""
    unit = "barrier"
    ctx.store.journal("begin", unit=unit)
    n = range(1, n_domains + 1)
    read_only = [
        *[f"intermediate_files/json/enrichment_ledger-literature-domain-{i}.json" for i in n],
        *[f"intermediate_files/json/encyclopedia_entries-domain-{i}.json" for i in n],
        *_rel_glob(ctx.workdir, "intermediate_files/web_captures", ("*.json",)),
        *_rel_glob(ctx.workdir, FULLTEXT_DIR, ("*.pdf", "*.json")),
    ]
    inputs = manifest(ctx.workdir, read_only)
    argv = [str(ctx.scripts / "evidence_barrier.py"), str(ctx.workdir),
            "--domains", str(n_domains)]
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


def _tier_of(fields: dict) -> str | None:
    """The entry's tier: the last known ``EVIDENCE-*`` token of ``keywords``."""
    tier = None
    for token in (fields.get("keywords") or "").split(","):
        token = token.strip()
        if token in TIER_RANK:
            tier = token
    return tier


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
    """Today's rule: the full title (case and punctuation ignored) or the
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
            "line_written": line is not None, "line": line,
            # SKILL.md's own test for this flag: no member at FULLTEXT,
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
WAIVABLE_LINT_RE = re.compile(r"^(?!ERROR )[^\n]+?:\d+:\d+: MD\d{3}: ")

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

YEAR_UNVERIFIED_HEADING = "year conflict not verified against CrossRef"

# ------------------------------------------------------------------ remedies
# Today's instructions (SKILL.md Phase 6 steps 2-6), rephrased for the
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
_R_YEAR_UNVERIFIED = (
    "CrossRef gave no year for this work (or it has no DOI), so its year could not "
    "be checked automatically. Check the survivor's year against the prose and the "
    "entries and fix the wrong one in the merged bib (list the edit under bib_edits), "
    "then list this line under fixed; or, if the year is right, list it under left "
    "with your reason.")


def _r_year_known(conflict: dict) -> str:
    y, key = conflict["crossref_year"], conflict.get("key")
    return (f"CrossRef gives {y} for DOI {conflict.get('doi')}. Set the year field of the "
            f"surviving entry '{key}' in the merged bib to {y} (edit only that field), "
            "make the prose cite that year, and list the edit under bib_edits. This "
            "finding clears only when the merged bib's year equals CrossRef's; listing "
            "it under left does not clear it.")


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


def _domain_bib_rels(workdir: Path) -> list[str]:
    """Every top-level ``literature-domain-*.bib``: a plain glob, so an oddly
    named new bib still enters the check's manifest."""
    return sorted(p.name for p in Path(workdir).glob(_DOMAIN_GLOB) if p.is_file())


def check_inputs(ctx: Ctx) -> dict[str, str]:
    """Path -> sha256 of every file a check reads (R5): the review, the merged
    bib, every domain bib, the override file, the evidence report and every
    full-text ``.txt``. Compared as a whole dict, so a new, deleted or
    changed file all make a check stale."""
    rels = [_review_rel(ctx), _merged_rel(ctx), *_domain_bib_rels(ctx.workdir),
            OVERRIDES_PATH, EVIDENCE_REPORT_PATH,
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


def _merged_years(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    return {e["key"]: e["fields"].get("year", "") for e in read_bib_entries(path)}


# ---------------------------------------------------------------------- build


def apply_key_remaps(text: str, remaps: list) -> tuple[str, list[str]]:
    """Add each remap's survivor to an override line that lists the removed
    key and not the survivor (SKILL.md Phase 6 step 3). The survivor joins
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
    blocks on. Year conflicts are recorded for Check to judge."""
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


def step_refs(ctx: Ctx, n: int) -> StepResult:
    """``generate_bibliography.py`` on the review and the merged bib (round
    ``n``; raw streams under ``refs-<n>``). Collisions are findings for
    Check, not a failure of this step; a crash or a refusal is ``crashed``."""
    unit = "refs"
    ctx.store.journal("begin", unit=unit, round=n)
    review, merged = _review_rel(ctx), _merged_rel(ctx)
    inputs = manifest(ctx.workdir, [merged])
    rc, out, err = ctx.run(f"refs-{n}", [str(ctx.scripts / "generate_bibliography.py"),
                                         str(ctx.workdir / review), str(ctx.workdir / merged)])
    parsed = pipeline_parse.parse_bibliography(rc, out, err)
    result = dict(parsed)
    result.update(returncode=rc, round=n, step_name=f"refs-{n}")
    if parsed["status"] in ("ok", "needs_fix"):
        step = StepResult(status="ok", blocking=[], lines=dict(parsed["lines"]))
    else:
        reason = f"generate_bibliography.py {parsed['status']}: {parsed.get('reason')}"
        step = StepResult(status="crashed", blocking=[reason], lines=dict(parsed["lines"]))
    return _finish(ctx, unit, inputs=inputs, outputs_rel=[review], result=result, step=step)


# --------------------------------------------------------------------- check


def _same(a, b) -> bool:
    return isinstance(a, str) and isinstance(b, str) and a.strip() == b.strip()


def _findings(*, lint: dict, evidence: dict, quotes: dict, build: dict | None,
              refs: dict | None, merged_years: dict, waivers: list,
              assembler_reports: list) -> tuple[list[dict], list[dict], list[dict]]:
    """(blocking, advisory, waivers applied), each finding
    ``{"source", "finding", "remedy"}``."""
    blocking: list[dict] = []
    advisory: list[dict] = []
    applied: list[dict] = []

    def add(bucket, source, finding, remedy=""):
        if not any(f["source"] == source and f["finding"] == finding for f in bucket):
            bucket.append({"source": source, "finding": finding, "remedy": remedy})

    lint_lines = lint.get("lines") or {}
    valid_waivers = [w for w in waivers or [] if isinstance(w, dict)
                     and isinstance(w.get("reason"), str) and w["reason"].strip()
                     and isinstance(w.get("finding"), str)]
    for line in lint_lines.get("markdown_error", []):
        waiver = next((w for w in valid_waivers if WAIVABLE_LINT_RE.match(line)
                       and _same(w["finding"], line)), None)
        if waiver is not None:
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
        fixed = [f for r in assembler_reports or [] if isinstance(r, dict)
                 for f in r.get("fixed") or [] if isinstance(f, str)]
        left = [x for r in assembler_reports or [] if isinstance(r, dict)
                for x in r.get("left") or [] if isinstance(x, dict)
                and isinstance(x.get("reason"), str) and x["reason"].strip()]
        for c in build.get("year_conflicts") or []:
            finding = c.get("finding", "")
            if c.get("crossref_year") is not None:
                have = same_work_year(merged_years.get(c.get("key") or "", ""))
                if have != str(c["crossref_year"]):
                    add(blocking, "year", finding, _r_year_known(c))
            elif any(_same(f, finding) for f in fixed) or any(
                    _same(x.get("finding"), finding) for x in left):
                add(advisory, "year", f"{YEAR_UNVERIFIED_HEADING}: {finding}", "")
            else:
                add(blocking, "year", finding, _R_YEAR_UNVERIFIED)
    return blocking, advisory, applied


def evaluate_blocking(*, lint: dict, evidence: dict, quotes: dict, build: dict | None,
                      refs: dict | None, merged_years: dict[str, str], waivers: list[dict],
                      assembler_reports: list[dict]) -> tuple[list[str], list[str]]:
    """(blocking, advisory) finding texts; pure. The rules (R6): an unwaived
    lint error (a waiver counts only for an MDnnn line, matched verbatim, with
    a reason), any ``ERROR citation``, a skipped citation check, a quotation
    ``FAIL`` or ``FIX``, a crashed checker or References step, a Build crash
    or heading error, and a year conflict: one with a CrossRef year blocks
    while the merged bib's year for the survivor differs from it; one without
    clears only when an assembler report lists it under ``fixed`` or under
    ``left`` with a reason, and is then advisory. ``CHECK``, ``WARN``,
    ``[COLLISION]``, ``[LETTER]``, ``[SAME-WORK]`` and ``[FULLTEXT-LOST]``
    lines never block."""
    blocking, advisory, _applied = _findings(
        lint=lint, evidence=evidence, quotes=quotes, build=build, refs=refs,
        merged_years=merged_years, waivers=waivers, assembler_reports=assembler_reports)
    return [f["finding"] for f in blocking], [f["finding"] for f in advisory]


def _record_result(ctx: Ctx, unit: str) -> dict | None:
    try:
        rec = ctx.store.read_record(unit)
    except Exception:  # an unreadable record is no record
        return None
    result = rec.get("result") if isinstance(rec, dict) else None
    return result if isinstance(result, dict) else None


def step_check(ctx: Ctx, n: int, waivers: list[dict],
               assembler_reports: list[dict]) -> StepResult:
    """Lint, the telemetry checker and the quotation gate on the review and
    the merged bib (round ``n``: raw streams ``lint-<n>``, ``evidence-<n>``,
    ``quotes-<n>``). The record's ``inputs`` is ``check_inputs`` taken before
    the checkers ran; an input that changes while they run is a crash. Writes
    ``findings.json``, the assembler's work list."""
    unit = "check"
    ctx.store.journal("begin", unit=unit, round=n)
    w = ctx.workdir
    review, merged = _review_rel(ctx), _merged_rel(ctx)
    inputs = check_inputs(ctx)
    digest = checker_digest(ctx)
    result: dict = {"round": n, "checker_digest": digest, "lint": None, "evidence": None,
                    "quotes": None, "advisory": [], "waivers_applied": []}

    missing = [rel for rel in (review, merged, EVIDENCE_REPORT_PATH) if inputs[rel] == "missing"]
    if not _domain_bib_rels(w):
        missing.append(_DOMAIN_GLOB)
    if missing:
        blocking = [{"source": "checker", "finding": f"required input missing: {rel}",
                     "remedy": _R_CHECKER} for rel in missing]
        return _close_check(ctx, n, inputs, result, blocking, [], "crashed")

    rc, out, err = ctx.run(f"lint-{n}", [str(ctx.scripts / "lint_md.py"), str(w / review)])
    lint = {**pipeline_parse.parse_lint(rc, out, err), "returncode": rc}
    rc, out, err = ctx.run(f"evidence-{n}", [
        str(ctx.scripts / "check_evidence.py"), str(w / review), str(w / merged),
        "--overrides", str(w / OVERRIDES_PATH)])
    evidence = {**pipeline_parse.parse_check_evidence(rc, out, err), "returncode": rc}
    rc, out, err = ctx.run(f"quotes-{n}", [
        str(ctx.scripts / "check_quotes.py"), str(w / review), str(w / merged),
        "--workdir", str(w), "--evidence-report", str(w / EVIDENCE_REPORT_PATH)])
    quotes = {**pipeline_parse.parse_quotes(rc, out, err), "returncode": rc}
    result.update(lint=lint, evidence=evidence, quotes=quotes)

    blocking, advisory, applied = _findings(
        lint=lint, evidence=evidence, quotes=quotes, build=_record_result(ctx, "build"),
        refs=_record_result(ctx, "refs"), merged_years=_merged_years(w / merged),
        waivers=waivers, assembler_reports=assembler_reports)
    result["waivers_applied"] = applied
    crashed = any(p["status"] == "crashed" for p in (lint, evidence, quotes))
    if check_inputs(ctx) != inputs:
        crashed = True
        blocking.append({"source": "checker", "finding": "an input of the check changed "
                         "while the checkers ran", "remedy": _R_CHECKER})
    status = "crashed" if crashed else ("blocked" if blocking else "ok")
    return _close_check(ctx, n, inputs, result, blocking, advisory, status)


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


def check_is_clean_and_current(ctx: Ctx) -> bool:
    """The check record exists, ran clean with no blocking finding, was judged
    by today's checker code, and ``check_inputs`` recomputed now equals its
    manifest exactly (R5)."""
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
    return rec.get("inputs") == check_inputs(ctx)
