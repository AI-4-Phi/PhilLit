"""Briefs and reports of the review pipeline.

``pipeline.py`` hands each agent a short dispatch prompt that points at a brief
file; the agent does its work and writes a report file last. This module owns
both ends of that exchange:

* the brief templates (``skills/literature-review/briefs/<role>.md``) and the
  functions that fill and write them;
* the report schemas, one per role, and the checks that decide whether a
  report is valid (an agent's report is its completion marker: no valid
  report means the attempt failed, whatever else is on disk);
* the planners' JSON side files and their agreement with the Markdown they
  sit beside.

Layout, inside the review folder W::

    W/intermediate_files/briefs/<unit>.md
    W/intermediate_files/pipeline/reports/<unit>.json
    W/intermediate_files/pipeline/plan.json, outline.json

Standard library only; no environment is read; no subprocess.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Callable

from pipeline_store import PIPELINE_DIR, loads_json

BRIEFS_DIR = Path(__file__).resolve().parent.parent / "briefs"
BRIEF_OUT_DIR = "intermediate_files/briefs"
REPORTS_DIR = PIPELINE_DIR + "/reports"

ROLES = ("planner", "finder", "annotator", "describer", "synthesis-planner", "writer",
         "assembler")

# Fields a template may use without the caller supplying them.
OPTIONAL_FIELDS = {"attempt_note": "", "round_note": ""}

# Sentences the state machine puts in ``attempt_note`` when it re-issues a unit.
RETRY_NOTE = ("An earlier attempt at this task ended without a valid report. "
              "Its files were set aside, so do the whole task again and write "
              "the report last.")
# Added to RETRY_NOTE when the pipeline refused the earlier attempt's report
# (a ``unit_rejected`` journal line): the reason, made one bounded line.
REFUSAL_NOTE = "The pipeline's reason for refusing the earlier attempt: {reason}"
REFUSAL_REASON_MAX = 600


def refusal_note(reason: str) -> str:
    """``REFUSAL_NOTE`` for ``reason``: control characters and line breaks
    become spaces, runs of white space one space, and the text is cut at
    ``REFUSAL_REASON_MAX`` characters. A reason is code-authored, but it may
    quote a value an agent wrote (a heading, a bib name, an attempt id), so
    it is always made one bounded line."""
    text = " ".join("".join(ch if ch.isprintable() else " " for ch in reason).split())
    if len(text) > REFUSAL_REASON_MAX:
        text = text[:REFUSAL_REASON_MAX - 3].rstrip() + "..."
    return REFUSAL_NOTE.format(reason=text)


BROADEN_NOTE = ("An earlier round of this domain kept fewer than five works. The "
                "pipeline keeps that round's candidates, slug file and report and "
                "adds this round to them, so search more widely within the domain's "
                "focus (other search terms, sources and citation chains) and write a "
                "new candidates file, slug file and report for this round. Never "
                "rewrite or copy the earlier round's files. The earlier round's "
                "candidates point into its search outputs and captures, so give "
                "every search output and capture of this round a label that "
                "starts with r2 (s2_N_r2q1.json, web-r2q1), never a label the "
                "earlier round may have used.")
SUPPORT_LINES_NOTE = ("An earlier attempt at this section did not list its "
                      "support lines. Its file was set aside, so write the "
                      "section again, and list one support line for every "
                      "claim in the report.")

_UNIT_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

# Headings of an outline that are not sections of the review.
_NOT_SECTIONS = {"writer conventions", "notes for synthesis writer"}


# --- paths ---------------------------------------------------------------------


def _posix(path) -> str:
    """Absolute path with forward slashes."""
    return Path(path).resolve().as_posix()


def _check_unit(unit: str) -> None:
    if not isinstance(unit, str) or not _UNIT_RE.match(unit):
        raise ValueError(f"invalid unit name: {unit!r}")


def report_path(store, unit: str) -> Path:
    """Where the agent of ``unit`` writes its report."""
    _check_unit(unit)
    return store.workdir / REPORTS_DIR / f"{unit}.json"


def plan_json_path(store) -> Path:
    return store.workdir / PIPELINE_DIR / "plan.json"


def outline_json_path(store) -> Path:
    return store.workdir / PIPELINE_DIR / "outline.json"


# --- briefs --------------------------------------------------------------------


def _template(role: str) -> str:
    if role not in ROLES:
        raise ValueError(f"unknown role: {role!r}")
    return (BRIEFS_DIR / f"{role}.md").read_text(encoding="utf-8")


def render_brief(role: str, *, workdir: Path, fields: dict) -> str:
    """Fill the role's template. A missing required field raises KeyError.

    ``workdir`` fills ``{workdir}``. Values are inserted as given, so braces
    in a topic or a heading are safe: only the template is parsed.
    """
    mapping = dict(OPTIONAL_FIELDS)
    mapping.update(fields)
    mapping["workdir"] = _posix(workdir)
    return _template(role).format_map(mapping)


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def write_brief(store, unit: str, role: str, fields: dict) -> str:
    """Write ``W/intermediate_files/briefs/<unit>.md``; return its absolute path.

    ``report_path`` is filled in from the unit unless the caller gives one.
    """
    _check_unit(unit)
    fields = dict(fields)
    fields.setdefault("report_path", _posix(report_path(store, unit)))
    text = render_brief(role, workdir=store.workdir, fields=fields)
    path = store.workdir / BRIEF_OUT_DIR / f"{unit}.md"
    _atomic_write_text(path, text)
    return _posix(path)


def dispatch_prompt(role: str, brief_path: str) -> str:
    """The one-line prompt an agent is started with."""
    if role not in ROLES:
        raise ValueError(f"unknown role: {role!r}")
    return f"Read your brief at `{brief_path}` and carry it out."


# --- small helpers for the callers' fields -----------------------------------------


def override_block(lines: list[str]) -> str:
    """The tier-override lines, unchanged, one per line; a sentence when none."""
    if not lines:
        return "There are no tier override lines for this review."
    return "\n".join(lines)


def target_length_line(target: str | None) -> str:
    """"Target length: X" when the request stated one, else an empty string."""
    if target is None or not target.strip():
        return ""
    return f"Target length: {target.strip()}"


def shared_works_block(links: dict) -> str:
    """The works two or more domains' bibliographies hold, for the outline
    planner: one line per work in key order (the brief changes with its
    bytes, so the order is fixed): citekey, first author, year, title and the
    bibliography files that hold it. A file that holds the work only under
    another key (``outline_links``' ``files``) says which:
    ``literature-domain-2.bib (as `L`)``. A sentence when there are none."""
    works = [w for w in (links or {}).get("works") or [] if isinstance(w, dict)]
    if not works:
        return "No work is held by more than one domain's bibliography."
    lines = []
    for w in sorted(works, key=lambda w: (str(w.get("key")).lower(), str(w.get("key")))):
        # "(as `L`)" only for a file that does not hold the key itself.
        entries = [f for f in w.get("files") or [] if isinstance(f, dict)]
        plain = {f.get("domain") for f in entries if f.get("key") == w["key"]}
        as_keys: dict[int, list[str]] = {}
        for f in entries:
            if f.get("domain") not in plain:
                as_keys.setdefault(f.get("domain"), []).append(f"`{f.get('key')}`")
        files = ", ".join(
            f"literature-domain-{n}.bib"
            + (f" (as {', '.join(sorted(as_keys[n]))})" if n in as_keys else "")
            for n in sorted(w.get("domains") or []))
        lines.append(f"- `{w['key']}`: {w.get('first_author') or 'unknown author'} "
                     f"({w.get('year') or 'n.d.'}), {w.get('title') or 'untitled'}. "
                     f"In {files}.")
    return "\n".join(lines)


def other_domains_text(plan_data: dict, n: int) -> str:
    """One line per domain other than ``n``: its number, name and focus."""
    lines = [f"Domain {d['n']}: {d['name']}. Focus: {d['focus']}"
             for d in plan_data.get("domains", []) if d.get("n") != n]
    return "\n".join(lines) if lines else "There are no other domains in this plan."


# --- report schemas --------------------------------------------------------------------


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _str_ok(v) -> str | None:
    return None if isinstance(v, str) and v.strip() else "must be a non-empty string"


def _count_ok(v) -> str | None:
    return None if _is_int(v) and v >= 0 else "must be a whole number, 0 or more"


def _positive_ok(v) -> str | None:
    return None if _is_int(v) and v >= 1 else "must be a whole number, 1 or more"


def _str_list_ok(v) -> str | None:
    if not isinstance(v, list):
        return "must be a list"
    if not all(isinstance(x, str) and x.strip() for x in v):
        return "must hold only non-empty strings"
    return None


def _reason_list_ok(v) -> str | None:
    if not isinstance(v, list):
        return "must be a list"
    for x in v:
        if not (isinstance(x, dict) and _str_ok(x.get("finding")) is None
                and _str_ok(x.get("reason")) is None):
            return 'must hold objects with a "finding" and a "reason", both non-empty'
    return None


def _listed_ok(v) -> str | None:
    if not isinstance(v, dict):
        return "must be an object"
    for k, n in v.items():
        if not (isinstance(k, str) and k.strip() and _is_int(n) and n >= 0):
            return "must map each search output file to a whole number, 0 or more"
    return None


def _retracted_ok(v) -> str | None:
    if not isinstance(v, list):
        return "must be a list"
    for x in v:
        if not (isinstance(x, dict) and _str_ok(x.get("sentence")) is None
                and isinstance(x.get("states_status"), bool)):
            return 'must hold objects with a "sentence" and a boolean "states_status"'
    return None


# role -> (key -> checker); every key is required. Every role's report also
# carries "attempt", the attempt id its brief gave (R11): a late report from
# an older attempt of the same unit is never accepted.
_SCHEMAS: dict[str, dict[str, Callable]] = {
    "finder": {"candidates_path": _str_ok, "sources": _count_ok,
               "source_issues": _str_list_ok, "gaps": _str_list_ok,
               "listed_per_search": _listed_ok, "search_date": _str_ok,
               "search_sources": _str_list_ok},
    "annotator": {"annotations_path": _str_ok, "kept": _count_ok, "dropped": _count_ok},
    # The describer's manifest_sha256 is checked against the hash the pipeline
    # saved at issue. It reports no counts (PL-87): the output file is read.
    "describer": {"output_path": _str_ok, "manifest_sha256": _str_ok},
    "planner": {"plan_path": _str_ok, "domains": _positive_ok},
    "synthesis-planner": {"outline_path": _str_ok, "sections": _positive_ok},
    "writer": {"section_path": _str_ok, "claims_checked": _count_ok,
               "support_lines": _str_list_ok, "unsupported_cut": _str_list_ok,
               "narrowed": _str_list_ok},
    "assembler": {"fixed": _str_list_ok, "left": _reason_list_ok,
                  "waived": _reason_list_ok, "bib_edits": _str_list_ok,
                  "retracted_status": _retracted_ok},
}
for _schema in _SCHEMAS.values():
    _schema["attempt"] = _str_ok

# role -> the report field naming the file the unit was asked to write.
_PATH_FIELD = {"finder": "candidates_path", "annotator": "annotations_path",
               "describer": "output_path", "planner": "plan_path",
               "synthesis-planner": "outline_path", "writer": "section_path"}


def _support_line_errors(lines: list) -> list[str]:
    """Each support line reads `<citekey> | <field> | "<words>"`."""
    errors = []
    for i, line in enumerate(lines, 1):
        parts = [p.strip() for p in line.split("|", 2)]
        if len(parts) != 3 or not all(parts):
            errors.append(f'support_lines[{i}] must read: <citekey> | <field> | "<words>"')
    return errors


def _same_file(a: str, b: str) -> bool:
    try:
        return Path(a).resolve() == Path(b).resolve()
    except (OSError, ValueError):
        return False


def validate_report(role: str, data: object, *,
                    expected_output: str | None = None,
                    expected_attempt: str | None = None) -> list[str]:
    """Errors in an agent's report; an empty list means it is valid.

    With ``expected_output``, the report's path field must name that same
    file: a schema-valid report that points at another unit's file is invalid.
    The assembler's report has no path field. With ``expected_attempt``, the
    report's ``attempt`` must equal it exactly. Extra keys are ignored.
    """
    if role not in _SCHEMAS:
        raise ValueError(f"unknown role: {role!r}")
    if not isinstance(data, dict):
        return ["report is not a JSON object"]
    errors = []
    for key, check in _SCHEMAS[role].items():
        if key not in data:
            errors.append(f"missing key: {key}")
            continue
        problem = check(data[key])
        if problem:
            errors.append(f"{key} {problem}")
    if errors:
        return errors
    if role == "writer":
        lines = data["support_lines"]
        errors.extend(_support_line_errors(lines))
        # More lines than claims is more evidence, not less (PL-64: a writer
        # listed 38 lines for 36 claims, then 43 for 41, and the exact check
        # blocked the review). Fewer lines than claims means claims without
        # a line, which is a check not shown.
        if data["claims_checked"] > len(lines):
            errors.append(
                f"claims_checked is {data['claims_checked']} but support_lines "
                f"has only {len(lines)} lines: every checked claim needs its "
                "line, and a count alone is not a source check")
    field = _PATH_FIELD.get(role)
    if field and expected_output is not None:
        if not _same_file(data[field], expected_output):
            errors.append(f"{field} names {data[field]!r}, not the file this "
                          f"unit was asked to write ({expected_output})")
    if expected_attempt is not None and data["attempt"] != expected_attempt:
        errors.append(f"attempt is {data['attempt']!r}, not this attempt's id "
                      f"({expected_attempt}): the report is from another attempt")
    return errors


def load_report(store, unit: str) -> tuple[object, str | None]:
    """(parsed JSON, None), or (None, why) when the file is missing or unparsable."""
    path = report_path(store, unit)
    try:
        return loads_json(path.read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, "no report file"
    except (OSError, ValueError) as exc:
        return None, f"the report file is unreadable: {exc}"


def read_report(store, unit: str, role: str, *,
                expected_output: str | None = None,
                expected_attempt: str | None = None) -> dict | None:
    """The unit's report when it exists, parses and is valid; otherwise None."""
    data, _why = load_report(store, unit)
    if data is None:
        return None
    if validate_report(role, data, expected_output=expected_output,
                       expected_attempt=expected_attempt):
        return None
    return data


# --- planner side files ---------------------------------------------------------------------


def _markdown_lines(markdown: str):
    """Lines of the Markdown outside fenced code blocks."""
    fence = None
    for line in markdown.splitlines():
        m = re.match(r"^\s*(`{3,}|~{3,})", line)
        if m:
            marker = m.group(1)[0]
            if fence is None:
                fence = marker
            elif fence == marker:
                fence = None
            continue
        if fence is None:
            yield line.rstrip()


_PLAN_H1_RE = re.compile(r"^#\s+(?:Literature\s+Review\s+Plan\s*:)?\s*(.*?)\s*$")


def plan_title(markdown: str) -> str | None:
    """The review title the planner wrote: the plan's first H1 outside code
    fences, without the template's ``Literature Review Plan:`` prefix; None
    when the plan has no H1 or an empty one. Unvalidated: the caller applies
    assemble_review's title rule."""
    for line in _markdown_lines(markdown):
        if line.startswith("# "):
            m = _PLAN_H1_RE.match(line)
            title = (m.group(1) if m else "") or None
            if title and re.fullmatch(r"Literature\s+Review\s+Plan", title, re.IGNORECASE):
                return None     # the template's prefix alone names no review
            return title
    return None


_DOMAIN_RE = re.compile(r"^###\s+Domain\s+(\d+)\s*:\s*(.+?)\s*$")


def validate_plan(data: object, markdown: str) -> list[str]:
    """The plan's JSON side file against ``lit-review-plan.md``. A domain's
    name must not forge a label of the note (``research_bib.forged_label_errors``)."""
    from research_bib import comment_safe, forged_label_errors  # noqa: PLC0415
    if not isinstance(data, dict) or not isinstance(data.get("domains"), list):
        return ['plan.json must be an object with a "domains" list']
    errors = []
    for i, d in enumerate(data["domains"], 1):
        if not isinstance(d, dict):
            errors.append(f"domains[{i}] is not an object")
            continue
        if not _is_int(d.get("n")):
            errors.append(f"domains[{i}].n must be a whole number")
        for key in ("name", "focus"):
            if _str_ok(d.get(key)) is not None:
                errors.append(f"domains[{i}].{key} must be a non-empty string")
        if _str_list_ok(d.get("key_questions")) is not None:
            errors.append(f"domains[{i}].key_questions must be a list of strings")
    if errors:
        return errors
    heads = []
    for line in _markdown_lines(markdown):
        m = _DOMAIN_RE.match(line)
        if m:
            heads.append((int(m.group(1)), m.group(2)))
    if not heads:
        return ["the plan has no '### Domain <n>: <name>' headings"]
    domains = data["domains"]
    if len(domains) != len(heads):
        return [f"plan.json lists {len(domains)} domains, "
                f"the plan has {len(heads)}"]
    for i, (d, (n, name)) in enumerate(zip(domains, heads), 1):
        if d["n"] != n or d["n"] != i:
            errors.append(f"domain {i}: plan.json has n={d['n']}, the plan has "
                          f"Domain {n} (numbers must run 1, 2, 3 in order)")
        if d["name"].strip() != name:
            errors.append(f"domain {n}: plan.json names it {d['name']!r}, "
                          f"the plan names it {name!r}")
        # The name reaches a shared work's note as `Domain n (<name>):`.
        errors += [f"domain {n}: its name {e}" for e in forged_label_errors(comment_safe(d["name"].strip()))]
    return errors


def outline_blocks(markdown: str) -> list[tuple[str, list[str]]]:
    """The outline's sections as ``(heading, lines)``, in order: each ``## ``
    line outside fenced code, then its lines to the next such line. The
    ``Writer Conventions`` and ``Notes for Synthesis Writer`` blocks end the
    section before them and are no sections themselves."""
    blocks: list[tuple[str, list[str]]] = []
    current: list[str] | None = None
    for line in _markdown_lines(markdown):
        if line.startswith("## "):
            if line[3:].strip().lower() in _NOT_SECTIONS:
                current = None
            else:
                current = []
                blocks.append((line.strip(), current))
            continue
        if current is not None:
            current.append(line)
    return blocks


def validate_outline(data: object, markdown: str, domain_bibs: set[str], *,
                     required_bibs: set[str] | None = None) -> list[str]:
    """The outline's JSON side file against ``synthesis-outline.md``.

    Headings are the full ``## `` lines, compared verbatim and in order. The
    ``Writer Conventions`` and ``Notes for Synthesis Writer`` blocks are not
    sections. Each section's ``works`` is a list of strings, and each
    ``bib_files`` entry is the name of one of the review's domain bibs
    (``domain_bibs``, ``literature-domain-<n>.bib``) exactly: an entry that
    names none would leave the section's view without a domain. A section's
    ``bib_files`` may be empty (it then draws only on the works it names),
    but every bib of ``required_bibs`` (default ``domain_bibs``; the caller
    passes the bibs that hold a work) must be in some section's
    ``bib_files``: a domain no section lists reaches no writer. A
    ``works`` key no domain bib holds is no error: the views leave it out
    (``pipeline_views.section_works``) and the outline record lists it
    (``unknown_outline_works``), since a refusal would cost a whole planner
    run for a slip that changes no other part of the outline.
    """
    if not isinstance(data, dict) or not isinstance(data.get("sections"), list):
        return ['outline.json must be an object with a "sections" list']
    errors = []
    for i, s in enumerate(data["sections"], 1):
        if not isinstance(s, dict):
            errors.append(f"sections[{i}] is not an object")
            continue
        if not _is_int(s.get("n")):
            errors.append(f"sections[{i}].n must be a whole number")
        if _str_ok(s.get("heading")) is not None:
            errors.append(f"sections[{i}].heading must be a non-empty string")
        if _str_list_ok(s.get("bib_files")) is not None:
            errors.append(f"sections[{i}].bib_files must be a list of strings")
        else:
            accepted = ", ".join(sorted(domain_bibs)) or "none"
            errors += [f"sections[{i}].bib_files names {b!r}, which is no domain bibliography: "
                       f"write each as literature-domain-<n>.bib, one of {accepted}"
                       for b in s["bib_files"] if b not in domain_bibs]
        works = s.get("works")
        if not isinstance(works, list) or not all(isinstance(k, str) for k in works):
            errors.append(f"sections[{i}].works must be a list of citekeys")
    if errors:
        return errors
    listed = {b for s in data["sections"] for b in s["bib_files"]}
    missing = sorted((domain_bibs if required_bibs is None else required_bibs) - listed)
    if missing:
        errors.append(f"no section's bib_files names {', '.join(missing)}: list each in "
                      "the `bib_files` of at least one section (a section that treats "
                      "its works or positions)")
    heads = [head for head, _lines in outline_blocks(markdown)]
    if not heads:
        return ["the outline has no '## ' section headings"]
    sections = data["sections"]
    if len(sections) != len(heads):
        return [f"outline.json lists {len(sections)} sections, "
                f"the outline has {len(heads)}"]
    for i, (s, head) in enumerate(zip(sections, heads), 1):
        if s["n"] != i:
            errors.append(f"section {i}: outline.json has n={s['n']} "
                          "(numbers must run 1, 2, 3 in order)")
        if s["heading"].strip() != head:
            errors.append(f"section {i}: outline.json has heading "
                          f"{s['heading']!r}, the outline has {head!r}")
    return errors


def unknown_outline_works(data: dict, known_keys: set[str]) -> list[dict]:
    """Per section of an accepted side file (``validate_outline`` passed),
    the ``works`` keys no domain bib holds: ``{"n", "heading", "keys"}``,
    only for a section with any, each key once, in file order."""
    out = []
    for s in data["sections"]:
        keys = list(dict.fromkeys(k for k in s["works"] if k not in known_keys))
        if keys:
            out.append({"n": s["n"], "heading": s["heading"], "keys": keys})
    return out


# The literature finders' effort levels (PHILLIT_FINDER_EFFORT, PL-72); here
# because both pipeline.py (dispatch) and pipeline_summary.py (report) read them.
FINDER_EFFORTS = ("low", "medium", "high", "xhigh", "max")
FINDER_EFFORT_DEFAULT = "medium"
