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

This first part holds the Evidence stage: gap texts, the evidence barrier and
the tier overrides, with ``match_named_work``, the deterministic form of
today's tier-override rule (SKILL.md Phase 4, step 1).

Standard library plus the repo's own modules; no environment is read at
import time.
"""

from __future__ import annotations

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
