#!/usr/bin/env python3
"""Pure parsers for the output of the scripts the review pipeline wraps.

One function per script. Each takes `(returncode, stdout, stderr)` (the three
things a finished subprocess leaves behind) and returns a dict. No I/O, no
subprocess, no environment: a parser is a function of its three arguments.

The result always carries:

    status   "ok"         the script did its job and nothing needs the caller.
             "needs_fix"  the script ran and reported findings that a person
                          or an agent must act on (lint errors, a quotation
                          that fails, a year conflict, a work not found).
             "refused"    the script declined on purpose (a refusal JSON, an
                          already split bib, the annotated bib).
             "crashed"    anything else: an exit code the script does not
                          use, JSON that does not parse, a required summary
                          line that is absent, a marker the parser does not
                          know, output that contradicts the exit code.
    reason   None for "ok"; a short text for every other status.
    lines    a dict of lists of VERBATIM report lines by kind (a record that
             spans several physical lines, such as a `CHECK` line, is one
             string with embedded newlines). Empty lists are omitted.

plus the parsed fields of the script. The central safety property: a parser
never answers "ok" for output it does not understand. Unknown exit code,
unparsable required JSON, a missing required summary line, an unknown record
kind, and counts that disagree with the lines all give "crashed".

Where a script prints its own `status` word (`acquire_fulltext.py`,
`evidence_barrier.py`, ...), the parser returns it as `outcome`; `status` is
always the pipeline's four-valued verdict.

Exit codes and streams differ from script to script; `interfaces.md` section
1 and section 8 items 10-18 of the PL-13 notes hold the per-script table.
"""

from __future__ import annotations

import functools
import json
import re

STATUSES = ("ok", "needs_fix", "crashed", "refused")

# ----------------------------------------------------------------- helpers


def _result(status: str, reason: str | None = None, lines: dict | None = None, **fields) -> dict:
    """Assemble a result; `lines` keeps only non-empty lists."""
    kept = {k: list(v) for k, v in (lines or {}).items() if v}
    out = {"status": status, "reason": reason, "lines": kept}
    out.update(fields)
    return out


def _crashed(reason: str, lines: dict | None = None, **fields) -> dict:
    return _result("crashed", reason, lines, **fields)


def _guarded(fn):
    """Normalise the arguments and turn any parser fault into "crashed"."""

    @functools.wraps(fn)
    def wrapper(returncode, stdout, stderr):
        try:
            if isinstance(returncode, bool) or not isinstance(returncode, int):
                return _crashed("return code is not an integer")
            if not isinstance(stdout, str) or not isinstance(stderr, str):
                return _crashed("script output is not text")
            result = fn(returncode, stdout.replace("\r\n", "\n"), stderr.replace("\r\n", "\n"))
        except Exception as exc:  # a parser must never raise into the pipeline
            return _crashed(f"parser fault: {type(exc).__name__}: {exc}")
        if not isinstance(result, dict) or result.get("status") not in STATUSES:
            return _crashed("parser returned no valid status")
        return result

    return wrapper


def _nonblank(text: str) -> list[str]:
    return [ln for ln in text.split("\n") if ln.strip()]


def _json_value(text: str):
    """The whole text as one JSON value, or None."""
    stripped = text.strip()
    if not stripped:
        return None
    try:
        return json.loads(stripped)
    except ValueError:
        return None


def _json_dict(text: str) -> dict | None:
    value = _json_value(text)
    return value if isinstance(value, dict) else None


def _clip(text: str, limit: int = 300) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _why(returncode: int, out: str, err: str) -> str:
    """A short reason for a failed run: the JSON `error`, else the last stderr line, else stdout."""
    data = _json_dict(out)
    if data is not None and isinstance(data.get("error"), str) and data["error"].strip():
        return _clip(data["error"])
    for stream in (err, out):
        rows = _nonblank(stream)
        if rows:
            return _clip(rows[-1])
    return f"exit code {returncode} with no output"


class _UnknownOutput(Exception):
    """Output the parser has no rule for."""


def _records(text: str, start: re.Pattern) -> list[str]:
    """Group `text` into records: a record starts at a line matching `start`
    and runs to the next such line. Blank text before the first record is
    ignored; any other text there is unknown output. Trailing newlines of a
    record are dropped."""
    records: list[list[str]] = []
    for line in text.split("\n"):
        if start.match(line):
            records.append([line])
        elif records:
            records[-1].append(line)
        elif line.strip():
            raise _UnknownOutput(_clip(line, 120))
    return ["\n".join(r).rstrip("\n") for r in records]


def _int_fields(data: dict, names) -> bool:
    return all(isinstance(data.get(n), int) and not isinstance(data.get(n), bool) for n in names)


# ------------------------------------------------------------ workdir.py


@_guarded
def parse_workdir(rc, out, err) -> dict:
    """`workdir.py`: the whole stdout is one JSON object.

    rc 0 with an `error` key is a `resolve` answer about the review (refused);
    rc 2 with an `error` key is a `Refusal`. rc 2 without JSON is argparse.
    """
    data = _json_dict(out)
    if rc in (0, 2):
        if not data:
            return _crashed(f"exit {rc} with stdout that is not a non-empty JSON object: {_why(rc, out, err)}")
        if "error" in data:
            error = data["error"] if isinstance(data["error"], str) else json.dumps(data["error"])
            return _result("refused", _clip(error), {"error": [error]}, data=data, error=error)
        if rc == 2:
            return _crashed("exit 2 with JSON that carries no error", data=data)
        return _result("ok", data=data, error=None)
    if rc == 1:
        return _crashed(_why(rc, out, err))
    return _crashed(f"unknown exit code {rc}: {_why(rc, out, err)}")


# ---------------------------------------------------- acquire_fulltext.py

_ACQUIRE_OUTCOMES = ("acquired", "exists", "not_found", "rejected", "refused")


@_guarded
def parse_acquire_one(rc, out, err) -> dict:
    """`acquire_fulltext.py WORKDIR ...` for one work (multi-line JSON).

    `outcome` is the script's status: acquired and exists are "ok"; not_found
    and rejected are "needs_fix" (the caller asks for a PDF or uses the
    `suggestions`); refused is "refused". rc 1 (crash, watchdog) and rc 2
    (usage error and every `--gap-entry` refusal, text on stderr only) are
    "crashed". `hosted` is the skill's hosted-run test: a `tried` row whose
    source is `service` and whose outcome is not `disabled`.
    """
    if rc != 0:
        return _crashed(_why(rc, out, err) if rc in (1, 2) else f"unknown exit code {rc}: {_why(rc, out, err)}")
    data = _json_dict(out)
    if data is None:
        return _crashed("stdout is not one JSON object")
    outcome = data.get("status")
    if outcome not in _ACQUIRE_OUTCOMES:
        return _crashed(f"unknown status {outcome!r}")
    tried = data.get("tried")
    if not isinstance(tried, list) or not all(isinstance(t, dict) for t in tried):
        return _crashed("`tried` is missing or malformed")
    suggestions = data.get("suggestions", [])
    if not isinstance(suggestions, list):
        return _crashed("`suggestions` is malformed")
    suggestions_error = data.get("suggestions_error")
    if suggestions_error is not None and not isinstance(suggestions_error, str):
        return _crashed("`suggestions_error` is malformed")
    hosted = any(t.get("source") == "service" and t.get("outcome") != "disabled" for t in tried)
    fields = {
        "outcome": outcome, "slug": data.get("slug"), "source": data.get("source"), "tried": tried,
        "suggestions": suggestions, "suggestions_error": suggestions_error, "hosted": hosted,
    }
    if outcome in ("acquired", "exists"):
        return _result("ok", **fields)
    if outcome == "refused":
        detail = "; ".join(str(t.get("detail") or t.get("outcome")) for t in tried if t.get("outcome") == "refused")
        return _result("refused", detail or "refused", **fields)
    return _result("needs_fix", outcome, **fields)


@_guarded
def parse_gaps(rc, out, err) -> dict:
    """`acquire_fulltext.py WORKDIR --gaps --domains N`: one JSON line.

    "ok" for `done` and `done_with_errors` (the skill reports the errors and
    goes on to the barrier); rc 1 or output that is not that JSON is
    "crashed", with `hard_limit` set when the error says the pass was stopped.
    """
    if rc != 0:
        reason = _why(rc, out, err) if rc in (1, 2) else f"unknown exit code {rc}: {_why(rc, out, err)}"
        return _crashed(reason, hard_limit=reason.startswith("hard_limit"))
    data = _json_dict(out)
    if data is None:
        return _crashed("stdout is not one JSON object")
    outcome = data.get("status")
    if outcome not in ("done", "done_with_errors"):
        return _crashed(f"unknown status {outcome!r}")
    if not (isinstance(data.get("counts"), dict) and isinstance(data.get("errors"), list)
            and isinstance(data.get("warnings"), list) and isinstance(data.get("report"), str)
            and _int_fields(data, ("candidates", "suggested"))):
        return _crashed("the gap-pass line lacks a required field")
    errors = [f"{e.get('entry')}: {e.get('reason')}" if isinstance(e, dict) else str(e) for e in data["errors"]]
    warnings = [str(w) for w in data["warnings"]]
    return _result(
        "ok", None, {"warning": warnings, "error": errors},
        outcome=outcome, candidates=data["candidates"], counts=data["counts"], suggested=data["suggested"],
        report=data["report"], warnings=warnings, errors=data["errors"], hard_limit=False,
    )


# ------------------------------------------------------ evidence_barrier.py


@_guarded
def parse_barrier(rc, out, err) -> dict:
    """`evidence_barrier.py REVIEW_DIR --domains N`: one JSON line.

    "ok" only for rc 0 with status `complete` or `degraded` (and the summary's
    core fields present). Everything else, `failed` included, is "crashed";
    its `reason` is the summary's `error` line verbatim.
    """
    data = _json_dict(out)
    if rc not in (0, 1):
        return _crashed(f"unknown exit code {rc}: {_why(rc, out, err)}")
    if data is None:
        return _crashed(f"exit {rc} with stdout that is not one JSON object: {_why(rc, out, err)}")
    outcome = data.get("status")
    error = data.get("error") if isinstance(data.get("error"), str) else None
    if rc == 1 or outcome not in ("complete", "degraded"):
        reason = error or f"barrier status {outcome!r} with exit code {rc}"
        return _crashed(reason, {"error": [error] if error else []}, outcome=outcome, summary=data)
    if data.get("self_check_failed"):
        return _crashed("the barrier's self-check failed", outcome=outcome, summary=data)
    if not (isinstance(data.get("stamped"), int) and isinstance(data.get("tiers"), dict)
            and isinstance(data.get("report"), str)):
        return _crashed("the barrier summary lacks stamped, tiers or report", outcome=outcome, summary=data)
    degraded_by = data.get("degraded_by", [])
    if not isinstance(degraded_by, list) or not all(isinstance(x, str) for x in degraded_by):
        return _crashed("`degraded_by` is malformed", summary=data)
    if outcome == "degraded" and not degraded_by:
        return _crashed("status degraded without degraded_by", summary=data)
    return _result(
        "ok", None, {"degraded_by": degraded_by},
        outcome=outcome, stamped=data["stamped"], tiers=data["tiers"], degraded_by=degraded_by,
        report=data["report"], summary=data,
    )


# -------------------------------------------------------- assemble_review.py

_ASSEMBLED = re.compile(r"^Assembled (\d+) sections into (.+)$")
_SECTION = re.compile(r"^  - (.+) \(([\d,]+) bytes\)$")
_TOTAL = re.compile(r"^Total: ([\d,]+) bytes$")


@_guarded
def parse_assemble(rc, out, err) -> dict:
    """`assemble_review.py OUTPUT --title T SECTION...`: summary on stdout.

    Any warning (an empty section, a dropped title or date) is "needs_fix":
    the review exists but is not what was asked for.
    """
    if rc != 0:
        return _crashed(_why(rc, out, err) if rc in (1, 2) else f"unknown exit code {rc}: {_why(rc, out, err)}")
    rows = out.split("\n")
    while rows and not rows[-1].strip():
        rows.pop()
    if not rows:
        return _crashed("empty stdout: no assembly summary")
    m = _ASSEMBLED.match(rows[0])
    if not m:
        return _crashed(f"no `Assembled N sections` line: {_clip(rows[0], 120)}")
    count, name = int(m.group(1)), m.group(2)
    sections, section_lines = [], []
    i = 1
    while i < len(rows) and _SECTION.match(rows[i]):
        s = _SECTION.match(rows[i])
        sections.append({"name": s.group(1), "bytes": int(s.group(2).replace(",", ""))})
        section_lines.append(rows[i])
        i += 1
    if i >= len(rows) or not _TOTAL.match(rows[i]):
        return _crashed("no `Total:` line after the section lines")
    total = int(_TOTAL.match(rows[i]).group(1).replace(",", ""))
    i += 1
    warnings: list[str] = []
    if i < len(rows):
        rest = [r for r in rows[i:] if r.strip()]
        if not rest or rest[0] != "Warnings:":
            return _crashed(f"unknown text after the total: {_clip(rest[0], 120) if rest else ''}")
        for r in rest[1:]:
            if not r.startswith("  - "):
                return _crashed(f"unknown line among the warnings: {_clip(r, 120)}")
            warnings.append(r[4:])
    if len(sections) != count or count == 0:
        return _crashed(f"the summary says {count} sections but lists {len(sections)}")
    if sum(s["bytes"] for s in sections) != total:
        return _crashed("section bytes do not add up to the total")
    lines = {"section": section_lines, "warning": warnings}
    fields = {"output": name, "sections": sections, "total_bytes": total, "warnings": warnings}
    if warnings:
        return _result("needs_fix", f"{len(warnings)} assembler warning(s): {_clip('; '.join(warnings))}", lines, **fields)
    return _result("ok", None, lines, **fields)


# ---------------------------------------------------- normalize_headings.py

_HEADINGS_CHANGED = re.compile(r"^Normalized (\d+) heading\(s\) in (.+):$")
_HEADING_CHANGE = re.compile(r"^  L(\d+): '(.*)' -> '(.*)'$")


@_guarded
def parse_headings(rc, out, err) -> dict:
    """`normalize_headings.py FILE`: stderr only, no error channel.

    A missing file is rc 1. Nothing the script prints can mean "heading
    error"; that comes from `lint_md.py`.
    """
    if rc != 0:
        return _crashed(_why(rc, out, err) if rc == 1 else f"unknown exit code {rc}: {_why(rc, out, err)}")
    if out.strip():
        return _crashed(f"unexpected stdout: {_clip(out, 120)}")
    rows = _nonblank(err)
    if rows == ["No heading changes needed."]:
        return _result("ok", changed=0, changes=[])
    if not rows:
        return _crashed("no report on stderr")
    m = _HEADINGS_CHANGED.match(rows[0])
    if not m:
        return _crashed(f"unknown report: {_clip(rows[0], 120)}")
    changes = []
    for r in rows[1:]:
        c = _HEADING_CHANGE.match(r)
        if not c:
            return _crashed(f"unknown line in the heading report: {_clip(r, 120)}")
        changes.append({"line": int(c.group(1)), "old": c.group(2), "new": c.group(3)})
    if len(changes) != int(m.group(1)):
        return _crashed(f"the report says {m.group(1)} changes but lists {len(changes)}")
    return _result("ok", None, {"heading": rows[1:]}, changed=len(changes), changes=changes)


# --------------------------------------------------------------- dedupe_bib.py

_KEY_REMAP = re.compile(r"^\[KEY-REMAP\] (\S+) -> (\S+)$")
_FULLTEXT_LOST = re.compile(r"^\[FULLTEXT-LOST\] ([^:\s]+): (.*)$")
_DEDUPE_REMOVED = re.compile(r"^  Removed (\d+) duplicate entries$")
_KEY_REFUSED = re.compile(r"^  \[DEDUPE-KEY-REFUSED\] '([^']+)' names two works: '([^']+)' kept as '([^']+)'$")
_COLUMN0_MARKER = re.compile(r"^\[[A-Z][A-Z-]*\]")


@_guarded
def parse_dedupe(rc, out, err) -> dict:
    """`dedupe_bib.py OUTPUT.bib --evidence-report R INPUT.bib...`.

    stdout: `[KEY-REMAP]` and `[FULLTEXT-LOST]` markers at column 0, the
    `[DEDUPE*]` detail lines, and a required `Removed n duplicate entries` or
    `No duplicates found` line. A `[DEDUPE-KEY-REFUSED]` line (one key, two
    works, PL-77) gives `key_refused`, source-qualified `[source, key,
    new_key]` triples; a malformed one is "crashed". stderr: `year conflict`
    lines (the one "needs_fix": the survivor's year must be checked), the
    `[SUFFIX]`, `[FULLTEXT]` and `[STATUS]` conflict lines, dropped-chunk
    warnings.
    An unreadable evidence report (every entry re-stamps EVIDENCE-NONE) is
    "crashed"; a missing `--evidence-report` is only flagged.
    """
    if rc != 0:
        return _crashed(_why(rc, out, err) if rc == 1 else f"unknown exit code {rc}: {_why(rc, out, err)}")
    lines: dict[str, list[str]] = {}
    remaps: list[tuple[str, str]] = []
    lost_keys: list[str] = []
    refused: list[list[str]] = []
    removed: int | None = None
    for row in out.split("\n"):
        if not row.strip():
            continue
        if row.startswith("[KEY-REMAP]"):
            m = _KEY_REMAP.match(row)
            if not m:
                return _crashed(f"malformed [KEY-REMAP] line: {_clip(row, 120)}")
            lines.setdefault("key_remap", []).append(row)
            remaps.append((m.group(1), m.group(2)))
        elif row.startswith("[FULLTEXT-LOST]"):
            m = _FULLTEXT_LOST.match(row)
            if not m:
                return _crashed(f"malformed [FULLTEXT-LOST] line: {_clip(row, 120)}")
            lines.setdefault("fulltext_lost", []).append(row)
            lost_keys.append(m.group(1))
        elif row.startswith("  [DEDUPE-KEY-REFUSED]"):
            m = _KEY_REFUSED.match(row)
            if not m:
                return _crashed(f"malformed [DEDUPE-KEY-REFUSED] line: {_clip(row, 120)}")
            lines.setdefault("key_refused", []).append(row)
            refused.append([m.group(2), m.group(1), m.group(3)])
        elif row.startswith("  [DEDUPE"):
            lines.setdefault("duplicate", []).append(row)
        elif _DEDUPE_REMOVED.match(row):
            removed = int(_DEDUPE_REMOVED.match(row).group(1))
        elif row == "  No duplicates found":
            removed = 0
        elif _COLUMN0_MARKER.match(row):
            return _crashed(f"unknown marker: {_clip(row, 120)}")
        else:
            lines.setdefault("other", []).append(row)
    if removed is None:
        return _crashed("no `Removed n duplicate entries` or `No duplicates found` line")
    no_report = False
    for row in err.split("\n"):
        if not row.strip():
            continue
        if "] year conflict: " in row:
            lines.setdefault("year_conflict", []).append(row)
        elif row.startswith("  [SUFFIX] conflict"):
            lines.setdefault("suffix_conflict", []).append(row)
        elif row.startswith("  [FULLTEXT] conflict"):
            lines.setdefault("fulltext_conflict", []).append(row)
        elif row.startswith("  [STATUS] "):
            lines.setdefault("status_conflict", []).append(row)
        elif row.startswith("WARNING: ") and "dropped a chunk" in row:
            lines.setdefault("dropped_chunk", []).append(row)
        elif row.startswith("[DEDUPE] warning: evidence report unreadable"):
            return _crashed(_clip(row), lines)
        elif row.startswith("[DEDUPE] warning: no --evidence-report"):
            no_report = True
            lines.setdefault("warning", []).append(row)
        else:
            lines.setdefault("stderr", []).append(row)
    fields = {"removed": removed, "key_remaps": remaps, "fulltext_lost_keys": lost_keys,
              "key_refused": refused, "no_evidence_report": no_report}
    if lines.get("year_conflict"):
        return _result("needs_fix", f"{len(lines['year_conflict'])} year conflict(s): check each survivor's year", lines, **fields)
    return _result("ok", None, lines, **fields)


# ------------------------------------------------------ generate_bibliography.py

_BIB_MATCHED = re.compile(r"^Matched (\d+)/(\d+) BibTeX entries as cited$")
_BIB_WROTE = re.compile(r"^Wrote ## References \((\d+) entries\) to (.+)$")
_BIB_NOTHING = "Warning: No cited entries found. No references generated."
_BRACKET_MARKER = re.compile(r"^\s*\[[A-Z][A-Z-]*\]")


@_guarded
def parse_bibliography(rc, out, err) -> dict:
    """`generate_bibliography.py REVIEW.md LITERATURE.bib`: stderr only.

    "ok" needs the `Wrote ## References (n entries)` line, unless nothing is
    cited (rc 0, `Warning: No cited entries found`; then `nothing_cited` is
    true and no References were written). An ambiguous `[COLLISION]` is
    "needs_fix". `[SAME-WORK]`, `[LETTER]` and the other advisory markers are
    reported in `lines` only. A `WARNING [SUFFIX-MISSING]` line (the wrong bib
    was used; year letters are lost) is "crashed", as are exit 1 and a
    count that disagrees. rc 2 is the refused annotated bib.
    """
    if rc == 2:
        row = next((r for r in _nonblank(err) if r.startswith("Error: ") and "annotated" in r), None)
        if row is None:
            return _crashed(f"exit 2 without the annotated-bib refusal: {_why(rc, out, err)}")
        return _result("refused", _clip(row), {"error": [row]})
    if rc != 0:
        return _crashed(_why(rc, out, err) if rc == 1 else f"unknown exit code {rc}: {_why(rc, out, err)}")
    if out.strip():
        return _crashed(f"unexpected stdout: {_clip(out, 120)}")
    lines: dict[str, list[str]] = {}
    matched = total = wrote = None
    cited: list[str] = []
    nothing = False
    for row in err.split("\n"):
        if not row.strip():
            continue
        m = _BIB_MATCHED.match(row)
        w = _BIB_WROTE.match(row)
        if m:
            matched, total = int(m.group(1)), int(m.group(2))
        elif w:
            wrote = int(w.group(1))
        elif row == _BIB_NOTHING:
            nothing = True
        elif row.startswith("  + "):
            cited.append(row[4:])
        elif row.startswith("  [COLLISION] "):
            lines.setdefault("collision", []).append(row)
            if " ambiguous: " in row:
                lines.setdefault("collision_ambiguous", []).append(row)
        elif row.startswith("  [LETTER] "):
            lines.setdefault("letter", []).append(row)
        elif row.startswith("  [SAME-WORK] ") or row.startswith("  [LETTER-ERROR] "):
            key = "advisory_failed" if "advisory failed" in row else ("same_work" if "SAME-WORK" in row else "letter")
            lines.setdefault(key, []).append(row)
        elif row.startswith("  [TITLE] "):
            lines.setdefault("title", []).append(row)
        elif row.startswith("  [DEDUP] "):
            lines.setdefault("dedup", []).append(row)
        elif row.startswith("  [SUFFIX] "):
            lines.setdefault("suffix", []).append(row)
        elif row.startswith("WARNING [SUFFIX-MISSING]"):
            lines.setdefault("suffix_missing", []).append(row)
        elif _BRACKET_MARKER.match(row):
            return _crashed(f"unknown marker: {_clip(row, 120)}", lines)
        else:
            lines.setdefault("other", []).append(row)
    if lines.get("suffix_missing"):
        return _crashed("year letters would be lost: the wrong bib was used", lines)
    if matched is None:
        return _crashed("no `Matched n/m BibTeX entries as cited` line", lines)
    fields = {"matched": matched, "entries": total, "cited": cited, "references": wrote or 0, "nothing_cited": False}
    if wrote is None:
        if nothing and matched == 0:
            fields["nothing_cited"] = True
            return _result("ok", None, lines, **fields)
        return _crashed("no `Wrote ## References` line", lines, **fields)
    if nothing:
        return _crashed("both `Wrote` and `No cited entries` lines", lines, **fields)
    if wrote != matched:
        return _crashed(f"matched {matched} entries but wrote {wrote}", lines, **fields)
    if lines.get("collision_ambiguous"):
        return _result("needs_fix", f"{len(lines['collision_ambiguous'])} ambiguous citation(s)", lines, **fields)
    return _result("ok", None, lines, **fields)


# ------------------------------------------------------------------ lint_md.py

_LINT_MD = re.compile(r"^(.+):(\d+):(\d+): (MD\d+): ")
_LINT_SKIPPED = re.compile(r"^citation-check: .*skipped$")


@_guarded
def parse_lint(rc, out, err) -> dict:
    """`lint_md.py FILE.md`.

    A clean, checked file prints nothing at all: exit 0 with no finding is the
    pass signal. `citation-check: ... skipped` means the citation check did
    not run and is "crashed" (`citation_check_skipped` true). Exit 1 with an
    `ERROR citation` or pymarkdown `MDnnn` finding is "needs_fix"; exit 1
    with none, any other exit code, and an unknown line are "crashed".
    `WARN` lines never block.
    """
    lines: dict[str, list[str]] = {}
    skipped = None
    for row in out.split("\n"):
        if not row.strip():
            continue
        if _LINT_SKIPPED.match(row):
            skipped = row
            lines.setdefault("skipped", []).append(row)
        elif row.startswith("ERROR citation: "):
            lines.setdefault("error", []).append(row)
            lines.setdefault("citation_error", []).append(row)
        elif _LINT_MD.match(row):
            lines.setdefault("error", []).append(row)
            lines.setdefault("markdown_error", []).append(row)
        elif row.startswith("  -> Fix: "):
            lines.setdefault("hint", []).append(row)
        elif row.startswith("WARN "):
            lines.setdefault("warning", []).append(row)
        else:
            lines.setdefault("unknown", []).append(row)
    for row in err.split("\n"):
        if row.strip():
            lines.setdefault("stderr", []).append(row)
    flags = {"citation_check_skipped": skipped is not None}
    errors = lines.get("error", [])
    if rc not in (0, 1):
        return _crashed(f"unknown exit code {rc}: {_why(rc, out, err)}", lines, **flags)
    if skipped is not None:
        return _crashed(skipped, lines, **flags)
    if lines.get("unknown"):
        return _crashed(f"unknown output: {_clip(lines['unknown'][0], 120)}", lines, **flags)
    if rc == 0:
        if errors:
            return _crashed("exit 0 with error lines", lines, **flags)
        return _result("ok", None, lines, **flags)
    if not errors:
        return _crashed(f"exit 1 with no finding: {_why(rc, out, err)}", lines, **flags)
    return _result("needs_fix", f"{len(errors)} lint error(s)", lines, **flags)


# ---------------------------------------------------------- check_evidence.py

_CHECK_START = re.compile(r"^CHECK(?:-SUMMARY: | )")
_CHECK_KIND = re.compile(r"^CHECK ([a-z]+(?:-[a-z]+)*): ")
_CHECK_KINDS = {
    "unstamped-cited": "unstamped", "none-cited": "none_cited", "reporting-verb": "reporting_verb",
    "status-claim": "status_claim", "retracted-cited": "retracted_cited", "status-link": "status_link",
}
_CHECK_OVERRIDE_TAG = " [user-requested override]"


@_guarded
def parse_check_evidence(rc, out, err) -> dict:
    """`check_evidence.py REVIEW.md MERGED.bib [--overrides FILE]`.

    The `CHECK` lines are telemetry for the final summary, never blockers:
    "ok" whenever the run is complete. A `CHECK` line can span several
    physical lines (it holds a sentence of the review), so a record runs from
    a line starting `CHECK ` to the next one. Required: exit 0 and a last
    `CHECK-SUMMARY:` JSON whose six counts equal the lines of each kind.
    `lines` is keyed by the summary's names, plus `check` (all) and
    `override` (the ones ending ` [user-requested override]`).
    `overrides_unreadable` is true when stderr says the overrides file could
    not be read (no override tagging happened).
    """
    if rc != 0:
        return _crashed(_why(rc, out, err) if rc == 1 else f"unknown exit code {rc}: {_why(rc, out, err)}")
    try:
        records = _records(out, _CHECK_START)
    except _UnknownOutput as exc:
        return _crashed(f"unknown output before the first CHECK line: {exc}")
    if not records or not records[-1].startswith("CHECK-SUMMARY: "):
        return _crashed("no CHECK-SUMMARY line at the end")
    summary_row = records[-1]
    if "\n" in summary_row:
        return _crashed("text after the CHECK-SUMMARY line")
    counts = _json_dict(summary_row[len("CHECK-SUMMARY: "):])
    names = tuple(_CHECK_KINDS.values())
    if counts is None or not _int_fields(counts, names):
        return _crashed("CHECK-SUMMARY is not the expected JSON")
    lines: dict[str, list[str]] = {}
    for rec in records[:-1]:
        if rec.startswith("CHECK-SUMMARY: "):
            return _crashed("a second CHECK-SUMMARY line")
        k = _CHECK_KIND.match(rec)
        if not k or k.group(1) not in _CHECK_KINDS:
            return _crashed(f"unknown CHECK kind: {_clip(rec.split(chr(10))[0], 120)}")
        lines.setdefault(_CHECK_KINDS[k.group(1)], []).append(rec)
        lines.setdefault("check", []).append(rec)
        if rec.endswith(_CHECK_OVERRIDE_TAG):
            lines.setdefault("override", []).append(rec)
    for name in names:
        if len(lines.get(name, [])) != counts[name]:
            return _crashed(f"CHECK-SUMMARY says {counts[name]} {name} but {len(lines.get(name, []))} lines were printed", lines)
    unreadable = any("overrides file not readable" in r for r in err.split("\n"))
    if unreadable:
        lines["warning"] = [r for r in err.split("\n") if "overrides file not readable" in r]
    return _result(
        "ok", None, lines,
        counts={n: counts[n] for n in names}, total=sum(counts[n] for n in names), overrides_unreadable=unreadable,
    )


# ------------------------------------------------------------- check_quotes.py

_QUOTE_START = re.compile(r"^(?:FAIL|FIX|WARN) |^QUOTES-SUMMARY: ")
_QUOTE_KIND = re.compile(r"^(FAIL|FIX|WARN) ([a-z]+(?:-[a-z]+)*): ")
_QUOTE_KINDS = {
    ("FAIL", "unclosed-quote"): "fail_unclosed_quote", ("FAIL", "licence-lost"): "fail_licence_lost",
    ("FAIL", "verbatim"): "fail_verbatim", ("FAIL", "bracket"): "fail_bracket", ("FAIL", "ellipsis"): "fail_ellipsis",
    ("FIX", "page"): "fix_page",
    ("WARN", "cap"): "warn_cap", ("WARN", "uncited"): "warn_uncited", ("WARN", "uncited-fulltext"): "warn_uncited_fulltext",
}
_QUOTE_SUMMARY_KEYS = (
    "spans", "titles_skipped", "fulltext_attributed", "fail_unclosed_quote", "fail_licence_lost", "fail_verbatim",
    "fail_bracket", "fail_ellipsis", "fix_page", "warn_cap", "warn_uncited", "warn_uncited_fulltext", "watched",
)


@_guarded
def parse_quotes(rc, out, err) -> dict:
    """`check_quotes.py REVIEW.md MERGED.bib --workdir W --evidence-report R`.

    Gate rule: exit in {0, 1} and a `QUOTES-SUMMARY:` last line. Exit 2 (usage,
    unreadable input, crash) or no summary is "crashed". "needs_fix" while any
    `fail_*` or `fix_page` count is nonzero; `WARN` lines are advisory. Exit 1
    must come with a nonzero `fail_*` count, exit 0 with none, and the
    blocking counts must equal the `FAIL`/`FIX` lines printed. `lines` has
    `fail`, `fix`, `warn`.
    """
    if rc not in (0, 1):
        return _crashed(_why(rc, out, err) if rc == 2 else f"unknown exit code {rc}: {_why(rc, out, err)}")
    try:
        records = _records(out, _QUOTE_START)
    except _UnknownOutput as exc:
        return _crashed(f"unknown output before the first record: {exc}")
    if not records or not records[-1].startswith("QUOTES-SUMMARY: "):
        return _crashed("no QUOTES-SUMMARY line at the end")
    if "\n" in records[-1]:
        return _crashed("text after the QUOTES-SUMMARY line")
    counts = _json_dict(records[-1][len("QUOTES-SUMMARY: "):])
    if counts is None or not _int_fields(counts, _QUOTE_SUMMARY_KEYS):
        return _crashed("QUOTES-SUMMARY is not the expected JSON")
    lines: dict[str, list[str]] = {}
    seen = {name: 0 for name in _QUOTE_KINDS.values()}
    for rec in records[:-1]:
        if rec.startswith("QUOTES-SUMMARY: "):
            return _crashed("a second QUOTES-SUMMARY line")
        k = _QUOTE_KIND.match(rec)
        name = _QUOTE_KINDS.get((k.group(1), k.group(2))) if k else None
        if name is None:
            return _crashed(f"unknown record: {_clip(rec.split(chr(10))[0], 120)}")
        seen[name] += 1
        lines.setdefault({"FAIL": "fail", "FIX": "fix", "WARN": "warn"}[k.group(1)], []).append(rec)
    blocking = [n for n in _QUOTE_SUMMARY_KEYS if n.startswith("fail_") or n == "fix_page"]
    for name in blocking:
        if seen[name] != counts[name]:
            return _crashed(f"QUOTES-SUMMARY says {counts[name]} {name} but {seen[name]} lines were printed", lines)
    fails = sum(counts[n] for n in blocking if n.startswith("fail_"))
    if rc == 1 and fails == 0:
        return _crashed("exit 1 with no FAIL count", lines)
    if rc == 0 and fails:
        return _crashed("exit 0 with FAIL lines", lines)
    fields = {"counts": {n: counts[n] for n in _QUOTE_SUMMARY_KEYS}, "fail_total": fails, "fix_total": counts["fix_page"]}
    if fails or counts["fix_page"]:
        return _result("needs_fix", f"{fails} FAIL and {counts['fix_page']} FIX line(s)", lines, **fields)
    return _result("ok", None, lines, **fields)


# ------------------------------------------------------------- split_delivery.py

_SPLIT_KEYS = ("written", "errors", "notices")


@_guarded
def parse_split(rc, out, err) -> dict:
    """`split_delivery.py MERGED.bib [--plan P] [--remap OLD NEW]... [--refused K]...`:
    everything on stdout.

    `SPLIT-ERROR:` / `SPLIT-NOTICE:` lines, then one JSON line (absent on the
    exit-1 and already-split paths). rc 0: JSON with no errors, "ok" (notices
    are reported, not blocking). rc 2 is "refused": a file withheld (JSON with
    `errors`), or the bib was already split (`already_split` true, no JSON).
    rc 1 (nothing written) and anything inconsistent is "crashed".
    """
    errors: list[str] = []
    notices: list[str] = []
    summary = None
    for row in out.split("\n"):
        if not row.strip():
            continue
        if row.startswith("SPLIT-ERROR: "):
            errors.append(row)
        elif row.startswith("SPLIT-NOTICE: "):
            notices.append(row)
        elif row.lstrip().startswith("{") and summary is None:
            summary = _json_dict(row)
            if summary is None:
                return _crashed("the summary line is not JSON", {"error": errors, "notice": notices})
        else:
            return _crashed(f"unknown output: {_clip(row, 120)}", {"error": errors, "notice": notices})
    lines = {"error": errors, "notice": notices}
    if rc == 1:
        return _crashed(errors[0] if errors else _why(rc, out, err), lines)
    if rc not in (0, 2):
        return _crashed(f"unknown exit code {rc}: {_why(rc, out, err)}", lines)
    if summary is None:
        if rc == 2 and len(errors) == 1 and "already split" in errors[0]:
            return _result("refused", _clip(errors[0]), lines, already_split=True, written=[])
        return _crashed("no JSON summary line", lines)
    if not (isinstance(summary.get("written"), list) and isinstance(summary.get("errors"), list)
            and isinstance(summary.get("notices"), list)):
        return _crashed("the summary lacks written, errors or notices", lines)
    if len(summary["errors"]) != len(errors) or len(summary["notices"]) != len(notices):
        return _crashed("the SPLIT-ERROR/SPLIT-NOTICE lines disagree with the summary", lines)
    fields = {"already_split": False, "written": summary["written"], "summary": summary}
    if rc == 0:
        if errors:
            return _crashed("exit 0 with SPLIT-ERROR lines", lines)
        return _result("ok", None, lines, **fields)
    if not errors:
        return _crashed("exit 2 with no SPLIT-ERROR line", lines)
    return _result("refused", _clip(errors[0]), lines, **fields)


# ------------------------------------------------------------------ build_pdf.py

_PDF_BUILT = re.compile(r"^Converted to PDF: (.+) \(font: (.+)\)$")
_PDF_FAILED = ("PDF build failed with every font", "PDF build: could not write ")


@_guarded
def parse_build_pdf(rc, out, err) -> dict:
    """`build_pdf.py REVIEW.md REVIEW.pdf`.

    A failed build is not a failed review, so the documented failures (exit 1
    with `PDF build failed with every font` or `could not write`) answer "ok"
    with `pdf_built` false and the line in `lines["pdf_failed"]`; the caller
    names it in the summary. `WARN pdf-missing-characters` lines go to
    `lines["pdf_missing_characters"]`. Anything else, including exit 0
    without the `Converted to PDF` line, is "crashed".
    """
    rows = _nonblank(out)
    if rc == 1:
        failed = [r for r in rows if r.startswith(_PDF_FAILED)]
        if failed and len(failed) == len(rows) and not err.strip():
            return _result("ok", None, {"pdf_failed": failed}, pdf_built=False, font=None, failure=failed[-1])
        return _crashed(f"exit 1 with unknown output: {_why(rc, out, err)}")
    if rc != 0:
        return _crashed(_why(rc, out, err) if rc == 2 else f"unknown exit code {rc}: {_why(rc, out, err)}")
    built = None
    missing_lines: list[str] = []
    for row in rows:
        m = _PDF_BUILT.match(row)
        if m and built is None:
            built = m
        elif row.startswith("WARN pdf-missing-characters: "):
            missing_lines.append(row)
        else:
            return _crashed(f"unknown output: {_clip(row, 120)}", {"pdf_missing_characters": missing_lines})
    if built is None:
        return _crashed("no `Converted to PDF` line")
    return _result(
        "ok", None, {"pdf_missing_characters": missing_lines},
        pdf_built=True, pdf=built.group(1), font=built.group(2), failure=None,
    )


# ------------------------------------------------------------- verify_paper.py


@_guarded
def parse_verify_paper(rc, out, err) -> dict:
    """`verify_paper.py --doi D` (or title): one JSON object on stdout.

    rc 0 with a verified result: "ok" with `year`, `doi`, `title`, `authors`
    (the CrossRef author dicts). rc 1 (not found, or a title mismatch) is
    "needs_fix" with `outcome` the first error type; rc 2 (config), rc 3 (API
    error or rate limit; `recoverable` says whether a retry may help) and rc 4
    are "crashed".
    """
    data = _json_dict(out)
    if rc not in (0, 1, 2, 3, 4):
        return _crashed(f"unknown exit code {rc}: {_why(rc, out, err)}")
    if data is None:
        return _crashed(f"exit {rc} with stdout that is not one JSON object: {_why(rc, out, err)}")
    errors = data.get("errors") if isinstance(data.get("errors"), list) else []
    first = errors[0] if errors and isinstance(errors[0], dict) else {}
    kind = first.get("type") if isinstance(first.get("type"), str) else None
    message = first.get("message") if isinstance(first.get("message"), str) else None
    recoverable = bool(first.get("recoverable"))
    if rc == 0:
        results = data.get("results")
        if data.get("status") != "success" or not isinstance(results, list) or not results or not isinstance(results[0], dict):
            return _crashed("exit 0 without a result")
        res = results[0]
        if res.get("verified") is not True:
            return _crashed("the result is not marked verified")
        year = res.get("year")
        if year is not None and (isinstance(year, bool) or not isinstance(year, int)):
            return _crashed("the result's year is not an integer")
        authors = res.get("authors") if isinstance(res.get("authors"), list) else []
        return _result(
            "ok", year=year, doi=res.get("doi"), title=res.get("title"), authors=authors,
            result=res, outcome="found", recoverable=False,
        )
    if rc == 1:
        if data.get("status") != "error" or kind is None:
            return _crashed("exit 1 without an error entry")
        reason = message or kind
        return _result("needs_fix", _clip(reason), outcome=kind, recoverable=recoverable)
    return _crashed(_clip(message or kind or f"exit code {rc}"), outcome=kind, recoverable=recoverable)


# ------------------------------------------------- enrich_bibliography.py

_ENRICH_COUNT_RE = re.compile(
    r"^\s*(Total entries|Already had abstract|Enriched|Marked INCOMPLETE): (\d+)\s*$")
_ENRICH_INCOMPLETE_RE = re.compile(r"^\s*INCOMPLETE entries: (.*)$")


@_guarded
def parse_enrich(rc, out, err) -> dict:
    """`enrich_bibliography.py BIB`: rc 0 and an `Enrichment complete:` block
    with its four counts is "ok" (`total`, `already`, `enriched`,
    `incomplete`, `incomplete_keys`). Anything else is "crashed". The script
    also exits 0 when it refused to write (a validation or parse failure is
    advisory there), so the caller checks the ledger it must have written."""
    if rc != 0:
        return _crashed(f"exit code {rc}: {_why(rc, out, err)}")
    rows = _nonblank(out)
    if "Enrichment complete:" not in [r.strip() for r in rows]:
        return _crashed("no 'Enrichment complete:' line")
    counts: dict = {}
    keys: list[str] = []
    for row in rows:
        m = _ENRICH_COUNT_RE.match(row)
        if m:
            counts[m.group(1)] = int(m.group(2))
            continue
        m = _ENRICH_INCOMPLETE_RE.match(row)
        if m:
            keys = [k.strip() for k in m.group(1).split(",") if k.strip()]
    names = ("Total entries", "Already had abstract", "Enriched", "Marked INCOMPLETE")
    if any(n not in counts for n in names):
        return _crashed("the enrichment summary lacks a count")
    if counts["Marked INCOMPLETE"] and len(keys) != counts["Marked INCOMPLETE"]:
        return _crashed("the INCOMPLETE keys do not match the count")
    return _result("ok", total=counts["Total entries"], already=counts["Already had abstract"],
                   enriched=counts["Enriched"], incomplete=counts["Marked INCOMPLETE"],
                   incomplete_keys=keys)


# ---------------------------------------------------- metadata_cleaner.py

_CLEAN_SUMMARY = ("total_fields_removed", "entries_cleaned", "entries_total", "matched_entries",
                  "unmatched_entries", "types_downgraded", "years_corrected")


@_guarded
def parse_clean(rc, out, err) -> dict:
    """`metadata_cleaner.py BIB DIR...`: one JSON object on stdout. rc 0 with
    `success: true` and its integer counts is "ok", with `summary` (the
    counts, `applied_year_corrections`, `cleaned_entries`, `warnings`,
    `breaker_tripped`, `index_starved`). rc 2 or `success: false` is
    "crashed" with the cleaner's own errors as the reason."""
    data = _json_dict(out)
    if data is None:
        return _crashed(f"exit {rc} with stdout that is not one JSON object: {_why(rc, out, err)}")
    errors = [e for e in data.get("errors") or [] if isinstance(e, str)] \
        if isinstance(data.get("errors"), list) else []
    if rc != 0 or data.get("success") is not True:
        why = "; ".join(errors) or f"exit code {rc}"
        return _crashed(_clip(why, 1000), errors=errors)
    if not _int_fields(data, _CLEAN_SUMMARY):
        return _crashed("the cleaner's summary lacks a count")
    summary = {k: data[k] for k in _CLEAN_SUMMARY}
    for k in ("applied_year_corrections", "warnings"):
        summary[k] = data.get(k) if isinstance(data.get(k), list) else []
    summary["cleaned_entries"] = data.get("cleaned_entries") \
        if isinstance(data.get("cleaned_entries"), dict) else {}
    summary["breaker_tripped"] = data.get("breaker_tripped") is True
    summary["index_starved"] = data.get("index_starved") is True
    return _result("ok", summary=summary)
