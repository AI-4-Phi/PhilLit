"""The bib step's pure part: a domain's bib from Merge's works, every
domain's annotations and Describe's index (PL-43).

`build_shared_bib` reads Merge's `research/works.json`, every domain's slice
`research/works-M.json` and v3 annotations `research/annotations-M.json`
(`validate_domain_annotations`), Describe's index, every Find round's report
and slug file of the domain, the domain names in `plan.json`, the pick's
provisional capture and Verify's raw records, and returns the bib text, the
files to materialise and the recorded drops. It writes nothing:
`pipeline_steps.step_bib` writes, validates, enriches, cleans and records.
A work several domains keep is one entry with one key (Merge's), the merged
fields and one note (`note_text`), the same text in every keeping domain's
bib. The note holds a web work's description and each keeping domain's
position group and comment; a comment or a group's relation line names
other works only as `[key]` tokens, which the build writes as Merge's keys
(`resolve_tokens`). The notes block's KEY_POSITIONS is code's, rendered from
the domain's groups (`key_positions_text`).

The accuracy rules it keeps:

* **Fields come from Merge's merged record** (built by `bib_build` from
  Verify's records); for a web work from the capture's `meta`
  (`bib_build.web_fields`). Describe may FILL a field the metadata lacks (a
  field named in the work's `missing`), never override one: a fill for a
  present field is the drop `metadata conflict` with both values, and a
  filled value must appear in the capture text under `web_evidence`'s span
  fold, else the drop `fill not in capture` (`_web_entry`). A web work still
  without a title is the drop `missing title`.
* **An entry that would fail `bib_validator` for its data is a recorded
  drop**, never a crash (and so is one the cleaner leaves invalid: the step
  passes it back in `exclude`): a field `bib_validator.REQUIRED_FIELDS` requires
  that the entry lacks (`missing required field: <name>`; @book takes author
  OR editor, as `check_required_fields` does), a LaTeX diacritic escape in
  a fetched value, or entry text pybtex cannot parse, such as a name with too
  many commas (`entry fails validation: ...`). So a whole-file validation
  failure after these drops is a code bug.
* **Keys are Merge's**, review-wide (`research_merge.allocate_keys`); no
  agent names one.
* Annotate's text is checked by `validate_domain_annotations` (also the
  pipeline's semantic check of the annotator) for everything that would make
  the bib unwritable: unbalanced braces, LaTeX escapes, `,` in a tag, a
  forged label (`forged_label_errors`), and an overview (with the rendered
  KEY_POSITIONS) that does not round-trip through
  `research_notes.parse_block` and `bib_comments.comment_defects`. Find's `gaps`, `search_date` and
  `search_sources` are written one line each and neutralised
  (`comment_safe`): Find's report check owns them, this is the backstop.

`publish_capture` and `stale_captures` own the generation rule for shared
`web_captures/<key>.json` files.

`check_slugs` is the slug-file shape rule (the finder's report check and
the bib step use it).

Imports are light (no network module).
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

_HERE = Path(__file__).resolve().parent
_HOOKS = _HERE.parent.parent.parent / "hooks"
for _p in (str(_HERE), str(_HOOKS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bib_build  # noqa: E402
from pybtex.database import parse_string  # noqa: E402
import research_notes  # noqa: E402
from pipeline_store import loads_json  # noqa: E402
from bib_comments import comment_defects  # noqa: E402
from bib_identity import first_author_prose_surname as prose_surname  # noqa: E402
from bib_validator import REQUIRED_FIELDS, check_latex_escapes  # noqa: E402
from web_evidence import CAPTURE_DIR, SPAN_DELIM  # noqa: E402
from web_evidence import _fold as span_fold  # noqa: E402

RESEARCH_DIR = "intermediate_files/research"
JSON_DIR = "intermediate_files/json"
REPORTS_DIR = "intermediate_files/pipeline/reports"
PLAN_JSON = "intermediate_files/pipeline/plan.json"

DECISIONS = ("keep", "drop")
IMPORTANCE = ("High", "Medium", "Low")
FORBIDDEN_TAG_PARTS = ("EVIDENCE-", "INCOMPLETE", "METADATA_CLEANED")
_TOP_KEYS = {"version", "domain", "works", "positions", "overview"}
COMMENT_MAX_CHARS = 300
# A position group's name that groups nothing in particular (compared
# stripped and case-folded): a work that fits no position stays ungrouped.
CATCH_ALL_NAMES = ("other", "miscellaneous", "various", "general")
# The overview texts the annotator writes; code writes KEY_POSITIONS.
OVERVIEW_LABELS = tuple(lb for lb in research_notes.IN_LABELS if lb != "KEY_POSITIONS")
_FILL_KEYS = ("title", "authors", "date")
# Verify's raw source name -> the cleaner's file-name prefix
# (metadata_cleaner.detect_api_source reads the envelope's `source` first).
RAW_PREFIX = {"crossref": "verify", "s2": "s2", "openalex": "openalex", "core": "core"}

_SLUG_RE = re.compile(r"^slugs-(\d+)(?:\.r(\d+))?\.json$")
_REPORT_RE = re.compile(r"^find-(\d+)\.r(\d+)\.report\.json$")
_RULE = "=" * 68


class BibStepError(Exception):
    """Inputs the bib step cannot build from: a crash, never a drop."""


# --------------------------------------------------------------------- paths


def bib_rel(n: int) -> str:
    return f"literature-domain-{n}.bib"


def annotations_rel(n: int) -> str:
    return f"{RESEARCH_DIR}/annotations-{n}.json"


def slug_file_rel(n: int) -> str:
    return f"{JSON_DIR}/encyclopedia_entries-domain-{n}.json"


def enrichment_ledger_rel(n: int) -> str:
    return f"{JSON_DIR}/enrichment_ledger-literature-domain-{n}.json"


def cleaning_ledger_rel(n: int) -> str:
    return f"{JSON_DIR}/cleaning_ledger-literature-domain-{n}.json"


def source_ids_rel(n: int) -> str:
    """The source-ids sidecar `bib-<n>` writes (`bib_build.write_source_ids`)
    and passes to enrichment's `--source-ids`; the barrier reads it too."""
    return f"{JSON_DIR}/source_ids-domain-{n}.json"


def capture_out_rel(key: str) -> str:
    return f"intermediate_files/{CAPTURE_DIR}/{key}.json"


def raw_out_rel(n: int, key: str, source: str) -> str:
    return f"{JSON_DIR}/{RAW_PREFIX[source]}_{n}_{key}.json"


def _rounds(workdir: Path, pattern: re.Pattern, n: int) -> list[tuple[int, str]]:
    base = Path(workdir) / RESEARCH_DIR
    found = []
    if base.is_dir():
        for p in base.iterdir():
            m = pattern.match(p.name)
            if m and p.is_file() and int(m.group(1)) == n and m.group(2) is not None:
                found.append((int(m.group(2)), f"{RESEARCH_DIR}/{p.name}"))
    return sorted(found)


def slug_round_rels(workdir: Path, n: int) -> list[str]:
    """Every round's slug file: the broaden rounds `.r<k>` by k, then the current one."""
    return [rel for _, rel in _rounds(workdir, _SLUG_RE, n)] + [f"{RESEARCH_DIR}/slugs-{n}.json"]


def report_round_rels(workdir: Path, n: int) -> list[str]:
    """Every round's Find report: `.r<k>` copies by k, then the unit's report."""
    return ([rel for _, rel in _rounds(workdir, _REPORT_RE, n)]
            + [f"{REPORTS_DIR}/find-{n}.json"])


def _read_json(workdir: Path, rel: str):
    try:
        return loads_json((Path(workdir) / rel).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BibStepError(f"{rel}: {type(exc).__name__}: {exc}") from exc


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ----------------------------------------------------------------- slug file


_SLUG_SHAPE = ('{"sep_entries": [...], "iep_entries": [...]} listing the slugs of '
               "every SEP/IEP entry you discovered - empty lists ONLY if you truly "
               "found none")


def _slug_list(v) -> bool:
    return isinstance(v, list) and all(isinstance(s, str) and s.strip() for s in v)


def _slug_data_ok(data) -> bool:
    return (isinstance(data, dict) and _slug_list(data.get("sep_entries"))
            and _slug_list(data.get("iep_entries")))


def check_slugs(path) -> list[str]:
    """Why the encyclopedia slug file at `path` is missing or malformed, or [].

    The shape is checked, not just existence: parseable JSON, an object with
    the two lists `sep_entries` and `iep_entries`, every element a non-empty
    string. Empty lists pass (the sanctioned "looked, found nothing")."""
    p = Path(path)
    if not p.is_file():
        return [f"missing encyclopedia slug file {p.as_posix()}: write it as {_SLUG_SHAPE}"]
    try:
        data = loads_json(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not _slug_data_ok(data):
        return [f"malformed encyclopedia slug file {p.as_posix()}: rewrite it as "
                f"{_SLUG_SHAPE} (every element a nonempty string)"]
    return []


def slug_union(workdir: Path, n: int) -> dict:
    """Every round's slugs, order kept, duplicates removed."""
    out = {"sep_entries": [], "iep_entries": []}
    for rel in slug_round_rels(workdir, n):
        errs = check_slugs(Path(workdir) / rel)
        if errs:
            raise BibStepError(errs[0])
        data = _read_json(workdir, rel)
        for k in out:
            for s in data[k]:
                if s not in out[k]:
                    out[k].append(s)
    return out


# ------------------------------------------------------------- written text


def _balanced(text: str) -> bool:
    depth = 0
    for ch in text:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def text_errors(text: str, what: str) -> list[str]:
    """Why `text` cannot go into a bib field value: unbalanced braces (the
    entry writer refuses them) or a LaTeX diacritic escape (`bib_validator`
    reports one)."""
    errs = []
    if not _balanced(text):
        errs.append(f"{what} has unbalanced braces")
    if check_latex_escapes("", text):
        errs.append(f"{what} contains a LaTeX diacritic escape (write the Unicode letter)")
    return errs


def comment_safe(text) -> str:
    """One line of Find text made safe for the notes block: whitespace
    collapsed, `@` and braces replaced (they would end or unbalance the
    block), backslashes replaced (no LaTeX escape)."""
    s = " ".join(str(text if text is not None else "").split())
    return (s.replace("@", "(at)").replace("{", "(").replace("}", ")")
            .replace("\\", "/"))


def comment_block(*, domain: str, search_date: str, papers_found: str,
                  search_sources: str, sections: dict) -> str:
    """The `@comment` block in `research_notes`' grammar: the four header
    labels, then the five IN labels in `IN_LABELS` order."""
    lines = ["@comment{", _RULE, f"DOMAIN: {domain}", f"SEARCH_DATE: {search_date}",
             f"PAPERS_FOUND: {papers_found}", f"SEARCH_SOURCES: {search_sources}", _RULE, ""]
    for label in research_notes.IN_LABELS:
        lines.append(f"{label}:")
        body = (sections.get(label) or "").strip("\n")
        if body.strip():
            lines.append(body)
        lines.append("")
    lines += [_RULE, "}"]
    return "\n".join(lines) + "\n"


def _overview_errors(overview: dict, key_positions: str = "") -> list[str]:
    """The overview, with `key_positions` (the rendered KEY_POSITIONS text)
    in its place, must round-trip through the notes grammar unchanged, and
    no section of it may hold a label code writes (`forged_label_errors`)."""
    errs = []
    for label in OVERVIEW_LABELS:
        errs += text_errors(overview[label], f"overview {label}")
        if "@" in overview[label]:
            errs.append(f"overview {label} contains an `@` (it would end the notes block)")
        errs += [f"overview {label} {e}" for e in forged_label_errors(overview[label])]
    if errs:
        return errs
    sections = {**overview, "KEY_POSITIONS": key_positions}
    block = comment_block(domain="x", search_date="x", papers_found="0", search_sources="x",
                          sections=sections)
    defects = comment_defects(block)
    if defects:
        errs.append("the overview cannot be written into the notes block: " + "; ".join(defects))
        return errs
    try:
        notes = research_notes.parse_block(block)
    except research_notes.UnknownLabel as exc:
        errs.append("the overview cannot be written into the notes block: it "
                    + exc.reader_summary()
                    + " (no line may start with an ALL-CAPS word and a colon, "
                      "and no line may be a run of `=`)")
        return errs
    want = [(lb, sections[lb].strip()) for lb in research_notes.IN_LABELS
            if sections[lb].strip()]
    if notes.sections != want:
        errs.append("the overview cannot be written into the notes block: a line in it "
                    "reads as a label or a rule")
    return errs


def key_positions_text(groups) -> str:
    """The KEY_POSITIONS text code writes: per group `(name, summary, keys,
    relation or None)` the line `- <name>: <n> works - <summary>` (`1 work`
    for one), then
    `  Works: <keys, comma-separated>` and, when there is one,
    `  Relation: <relation>`. The indented lines never read as labels of the
    notes block (`research_notes` reads a label only at column 0)."""
    lines: list[str] = []
    for name, summary, keys, relation in groups:
        count = f"{len(keys)} work" + ("" if len(keys) == 1 else "s")
        lines.append(f"- {name.strip()}: {count} - {summary.strip()}")
        lines.append("  Works: " + ", ".join(keys))
        if relation:
            lines.append(f"  Relation: {relation.strip()}")
    return "\n".join(lines)


# --------------------------------------------------------------- annotations


def _tag_errors(tags, where: str) -> list[str]:
    """A work's `tags`: a list of non-empty strings, none naming a pipeline
    marker, holding a comma, or text the bib cannot hold."""
    errs: list[str] = []
    if not isinstance(tags, list) or not all(isinstance(t, str) and t.strip() for t in tags):
        return [f"{where}: tags is not a list of non-empty strings"]
    for t in tags:
        if any(part in t for part in FORBIDDEN_TAG_PARTS):
            errs.append(f"{where}: tag {t!r} names a pipeline marker "
                        f"({', '.join(FORBIDDEN_TAG_PARTS)})")
        if "," in t:
            errs.append(f"{where}: tag {t!r} contains a comma")
        if t.strip().casefold() in {v.casefold() for v in IMPORTANCE}:
            errs.append(f"{where}: tag {t!r} is an importance level (the pipeline writes "
                        f"the importance itself)")
        errs += text_errors(t, f"{where}: tag {t!r}")
    return errs


def _overview_shape_errors(overview) -> list[str]:
    labels = set(OVERVIEW_LABELS)
    if not isinstance(overview, dict) or set(overview) != labels \
            or not all(isinstance(overview[lb], str) for lb in labels):
        return ["overview must hold exactly the labels "
                + ", ".join(OVERVIEW_LABELS) + ", each a string (code writes KEY_POSITIONS "
                "from positions)"]
    return []


def _str_list(v) -> bool:
    return isinstance(v, list) and all(isinstance(s, str) and s.strip() for s in v)


def fill_errors(fill: dict, where: str) -> list[str]:
    """The fill grammar of a web work's missing fields: keys from
    `_FILL_KEYS`, `title` and `date` non-empty strings, `authors` a non-empty
    list of names, and no text the bib cannot hold. Describe's check
    (`research_describe`) uses it."""
    errs: list[str] = []
    for k, v in fill.items():
        if k not in _FILL_KEYS:
            errs.append(f"{where}: fill has unknown field {k!r}")
        elif k == "authors":
            if not _str_list(v) or not v:
                errs.append(f"{where}: fill authors is not a list of names")
            else:
                for a in v:
                    errs += text_errors(a, f"{where}: fill author")
        elif not isinstance(v, str) or not v.strip():
            errs.append(f"{where}: fill {k} is not a non-empty string")
        else:
            errs += text_errors(v, f"{where}: fill {k}")
    return errs


# ---------------------------------------------------------- annotations

ANNOTATIONS_VERSION = 3
# `basis_sha256` is tolerated and never read (PL-93): the annotate record binds
# the slice it read, which already names each work's text.
_WORK_KEYS = {"key", "decision", "reason", "importance", "tags", "comment", "basis_sha256"}
_POSITION_KEYS = {"name", "summary", "works"}
_POSITION_OPTIONAL = {"relation"}
# A work named in a comment or a relation line: `[<slice-local key>]` (local
# keys hold no `]`).
_TOKEN_RE = re.compile(r"\[([^\[\]]*)\]")


# The labels code writes into a note (`note_text`), and `RELEVANCE:`, which
# agent text must not hold either. Agent text that holds one anywhere would
# forge a part of the note: the bib folds the note onto one line, so a
# line-start test alone protects nothing.
FORGEABLE_LABELS = ("RELEVANCE:", "POSITION:", "CORE ARGUMENT:", "COMMENT:")
_DOMAIN_HEADER = re.compile(r"Domain \d+ \(")


def forged_label_errors(text: str) -> list[str]:
    """Why `text` would forge a label of the note, or []: it holds, anywhere
    and case-sensitively, `RELEVANCE:`, `POSITION:`, `CORE ARGUMENT:`,
    `COMMENT:` or a domain header `Domain <digits> (`. The one owner of this
    rule (Annotate's and Describe's checks and plan acceptance's check of the
    domain names)."""
    found = [lb for lb in FORGEABLE_LABELS if lb in text]
    m = _DOMAIN_HEADER.search(text)
    if m:
        found.append(m.group(0))
    if not found:
        return []
    return [f"holds {', '.join(repr(f) for f in found)}, which code writes as a label of "
            f"the note; write it without that text"]


def tokens(text: str) -> list[str]:
    """The keys a comment or relation line names, `[key]` each, in order."""
    return _TOKEN_RE.findall(text)


def bracket_slips(text: str) -> list[str]:
    """The brackets of `text` that make no `[key]` token, each once, in
    order: a nested bracket (the outer span, `[[key]]`), an unmatched `]`,
    and an unmatched `[` (from it to the end of the text)."""
    out: list[str] = []
    depth, start, nested = 0, 0, False
    for i, ch in enumerate(text):
        if ch == "[":
            if depth == 0:
                start, nested = i, False
            else:
                nested = True
            depth += 1
        elif ch == "]":
            if depth == 0:
                out.append("]")
                continue
            depth -= 1
            if depth == 0 and nested:
                out.append(text[start:i + 1])
    if depth:
        out.append(text[start:])
    return list(dict.fromkeys(out))


def _absent(value) -> bool:
    """A `comment` or `relation` that is null or blank counts as absent."""
    return value is None or (isinstance(value, str) and not value.strip())


def _line_errors(value, what: str) -> list[str]:
    """A comment or a position's name, summary or relation: one non-empty
    line a note and the notes block can hold. Code writes each mid-line,
    after a label or a bullet, so no line-start label test applies; a label
    code writes is refused anywhere (`forged_label_errors`)."""
    if not isinstance(value, str) or not value.strip():
        return [f"{what} is not a non-empty string"]
    if len(value.strip().splitlines()) != 1:
        return [f"{what} is not one line"]
    errs = text_errors(value, what)
    errs += [f"{what} {e}" for e in forged_label_errors(value)]
    return errs


def _comment_errors(comment, where: str) -> list[str]:
    """A comment's shape: absent (null or blank), or one line of at most
    `COMMENT_MAX_CHARS`. Its brackets are the build's (`_resolve_comment`):
    content, never a validation error."""
    if _absent(comment):
        return []
    errs = _line_errors(comment, f"{where}: comment")
    if isinstance(comment, str) and len(comment) > COMMENT_MAX_CHARS:
        errs.append(f"{where}: comment is longer than {COMMENT_MAX_CHARS} characters")
    return errs


def _position_errors(positions) -> tuple[list[str], list]:
    """(errors, the groups as `(name, summary, works, relation or None)`) of
    `positions`: a list of objects with exactly `name`, `summary`, `works`
    and optionally `relation`; `name` and `summary` one line each (no `@`,
    no square bracket: delivery resolves no token there), `relation` absent
    or one line (no `@`); no catch-all or repeated name;
    `works` a list of strings; the group's KEY_POSITIONS line reads back
    through `parse_key_positions` as the same name and summary. Which
    members count is the build's
    (`_clean_groups`): a member that is not a kept work, a repeat and a work
    already in another group are content, never a validation error."""
    if not isinstance(positions, list):
        return ["positions is not a list (write [] when the domain has no groups)"], []
    errs: list[str] = []
    groups = []
    names: set[str] = set()
    for i, g in enumerate(positions):
        where = f"positions[{i}]"
        if not isinstance(g, dict):
            errs.append(f"{where} is not an object")
            continue
        name = g.get("name")
        if isinstance(name, str) and name.strip():
            where = f"position {name.strip()!r}"
        if not (_POSITION_KEYS <= set(g) <= _POSITION_KEYS | _POSITION_OPTIONAL):
            errs.append(f"{where}: must have exactly the keys name, summary and works, "
                        f"and optionally relation")
        own: list[str] = []
        relation = g.get("relation")
        texts = [(name, "name"), (g.get("summary"), "summary")]
        if not _absent(relation):
            texts.append((relation, "relation"))
        for value, label in texts:
            own += _line_errors(value, f"{where}: {label}")
            if isinstance(value, str) and "@" in value:
                own.append(f"{where}: {label} contains an `@` (it would end the notes block)")
            if label != "relation" and isinstance(value, str) and ("[" in value or "]" in value):
                own.append(f"{where}: {label} contains a square bracket; name and summary "
                           f"name no work")
        if isinstance(name, str) and name.strip():
            fold = name.strip().casefold()
            if fold in CATCH_ALL_NAMES:
                own.append(f"{where}: {name.strip()!r} is a catch-all name; leave a work "
                           f"that fits no position ungrouped")
            if fold in names:
                own.append(f"{where}: the name is used twice")
            names.add(fold)
        members = g.get("works")
        if not isinstance(members, list) or not all(isinstance(m, str) for m in members):
            own.append(f"{where}: works is not a list of keys")
        errs += own
        if not own:
            group = (name.strip(), g["summary"].strip(), list(members),
                     None if _absent(relation) else relation.strip())
            # The line code writes must read back as this group: a name such
            # as `A: 3 works - x` would split at its own `: 3 works - `.
            back = parse_key_positions(key_positions_text([(*group[:2], ["key0"], group[3])]))
            if back != [[group[0], group[1], ["key0"], group[3]]]:
                errs.append(f"{where}: the name or summary does not read back unchanged from "
                            f"its KEY_POSITIONS line; write the name without `: <n> works - `")
                continue
            groups.append(group)
    return errs, groups


def validate_domain_annotations(ann, slice_) -> list[str]:
    """Every reason Annotate's v3 file does not fit its slice `works-N.json`,
    or []. Never raises: an agent writes the file, so any shape is an error.

    Keys equal the slice's record keys exactly, each once; `decision` keep or
    drop; a non-empty `reason`; a kept work has an `importance`; no unknown
    keys (so no `relevance`, `position`, `note`, `web_span` or `fill`); no tag
    containing `EVIDENCE-`, `INCOMPLETE` or `METADATA_CLEANED`, a comma, or an
    importance level. An optional `comment` (`_comment_errors`) is one line
    of at most `COMMENT_MAX_CHARS`. `positions` (`_position_errors`) groups
    works; `overview` holds exactly `OVERVIEW_LABELS`, and with KEY_POSITIONS
    rendered from the groups it must round-trip through the notes block. No
    text the bib cannot hold, and no text that holds a label code writes
    (`forged_label_errors`).

    Only STRUCTURE fails the file. What a comment or a relation line names
    and which works a group holds are content: a slip there is left out at
    build with a `text_drops` record (`build_shared_bib`), never an error,
    since an attempt that fails twice blocks the review and these texts are
    navigation only."""
    if not isinstance(ann, dict):
        return ["the annotations file is not a JSON object"]
    errs: list[str] = []
    unknown = sorted(str(k) for k in set(ann) - _TOP_KEYS)
    if unknown:
        errs.append(f"unknown top-level keys: {', '.join(unknown)}")
    if ann.get("version") != ANNOTATIONS_VERSION:
        errs.append(f"version is not {ANNOTATIONS_VERSION}")
    if isinstance(slice_, dict) and "domain" in slice_ and ann.get("domain") != slice_["domain"]:
        errs.append(f"domain is not {slice_['domain']}")
    records = {r["key"]: r for r in ((slice_ or {}).get("records") or []
                                     if isinstance(slice_, dict) else [])
               if isinstance(r, dict) and isinstance(r.get("key"), str)}
    works = ann.get("works")
    if not isinstance(works, list):
        errs.append("works is not a list")
        works = []
    seen: set[str] = set()
    kept: set[str] = set()
    for i, w in enumerate(works):
        where = f"works[{i}]"
        if not isinstance(w, dict):
            errs.append(f"{where} is not an object")
            continue
        key = w.get("key")
        if isinstance(key, str):
            where = f"work {key}"
        bad = sorted(str(k) for k in set(w) - _WORK_KEYS)
        if bad:
            errs.append(f"{where}: unknown keys: {', '.join(bad)}")
        if not isinstance(key, str) or key not in records:
            errs.append(f"{where}: key {key!r} is not a record key of the works file")
        else:
            if key in seen:
                errs.append(f"{where}: listed twice")
            seen.add(key)
        decision = w.get("decision")
        if decision not in DECISIONS:
            errs.append(f"{where}: decision is not keep or drop: {decision!r}")
        if not isinstance(w.get("reason"), str) or not w["reason"].strip():
            errs.append(f"{where}: reason is empty")
        errs += _tag_errors(w.get("tags", []), where)
        if "comment" in w:
            errs += _comment_errors(w["comment"], where)
        if decision != "keep":
            continue
        if isinstance(key, str) and key in records:
            kept.add(key)
        if w.get("importance") not in IMPORTANCE:
            errs.append(f"{where}: importance is not High, Medium or Low")
    for key in records:
        if key not in seen:
            errs.append(f"work {key}: missing (every record needs a decision)")
    pos_errs, groups = _position_errors(ann.get("positions"))
    errs += pos_errs
    overview = ann.get("overview")
    shape = _overview_shape_errors(overview)
    if shape:
        return errs + shape
    if pos_errs:
        groups = []                     # the overview is still checked on its own
    # The build writes Merge keys in `Works:`; placeholders stand for them.
    shown = []
    for name, summary, members, relation in groups:
        count = len({m for m in members if m in kept})
        if count:
            shown.append((name, summary, [f"key{i}" for i in range(count)], relation))
    return errs + _overview_errors(overview, key_positions_text(shown))


# ------------------------------------------------------------------- build


@dataclass
class BuildResult:
    text: str
    final_keys: dict[str, str]          # provisional key -> final key (kept works)
    drops: list[dict]
    captures: dict[str, Path]           # rel output path -> provisional capture file
    raw: dict[str, Path]                # rel output path -> Verify's raw file
    inputs: list[str] = field(default_factory=list)
    # {key, provisional, importance, flag_raised}
    kept: list[dict] = field(default_factory=list)
    # The shared build only: a domain's other local keys of one kept work ->
    # its final key (`final_keys` holds one local key per entry).
    aliases: dict[str, str] = field(default_factory=dict)
    # Comments, position members and relation lines left out
    # (`build_shared_bib`): {"domain", "kind": "comment" | "member" |
    # "relation", "key" (comment) | "position" (member, relation), "named",
    # "reason"}.
    text_drops: list[dict] = field(default_factory=list)


def _domain_name(workdir: Path, n: int) -> str:
    plan = _read_json(workdir, PLAN_JSON)
    for d in (plan.get("domains") if isinstance(plan, dict) else None) or []:
        if isinstance(d, dict) and d.get("n") == n and isinstance(d.get("name"), str) \
                and d["name"].strip():
            return d["name"].strip()
    raise BibStepError(f"{PLAN_JSON} names no domain {n}")


def _find_reports(workdir: Path, n: int) -> tuple[str, list[str], list[str], list[str]]:
    """(the latest round's search_date, sources union, gaps union, rels)."""
    rels = report_round_rels(workdir, n)
    date, sources, gaps = "", [], []
    for rel in rels:
        rep = _read_json(workdir, rel)
        if not isinstance(rep, dict):
            raise BibStepError(f"{rel}: not a JSON object")
        for name, dest in (("search_sources", sources), ("gaps", gaps)):
            vals = rep.get(name, [])
            if not isinstance(vals, list) or not all(isinstance(v, str) for v in vals):
                raise BibStepError(f"{rel}: {name} is not a list of strings")
            for v in vals:
                v = comment_safe(v)
                if v and v not in dest:
                    dest.append(v)
        if isinstance(rep.get("search_date"), str):
            date = comment_safe(rep["search_date"])
    return date, sources, gaps, rels


def _parse_error(text: str) -> str | None:
    """The pybtex error one entry's text raises, else None: the validator's
    syntax check parses the whole file, so an entry it cannot parse (a name
    with too many commas) would block the domain instead of being a drop."""
    try:
        parse_string(text, "bibtex")
    except Exception as exc:  # pybtex raises several unrelated types
        return f"{type(exc).__name__}: {exc}"
    return None


def _missing_required(entry_type: str, fields: dict) -> list[str]:
    """The fields `bib_validator.check_required_fields` would report missing
    (its table; @book's author-or-editor rule is that function's own)."""
    required = REQUIRED_FIELDS.get(entry_type.lower())
    if required is None:
        return []
    present = {k for k, v in fields.items() if str(v).strip()}
    if entry_type.lower() == "book":
        missing = sorted(required - present - {"author"})
        if "author" not in present and "editor" not in present:
            missing.insert(0, "author or editor")
        return missing
    return sorted(required - present)


def _web_entry(rec: dict, work: dict, capture: dict) -> tuple[dict | None, dict | None]:
    """(fields, None) or (None, drop details) for a kept web work."""
    meta = rec["web"].get("meta") or {}
    fill = work.get("fill") or {}
    text = span_fold(capture.get("text") or "")
    for k in _FILL_KEYS:
        if k not in fill:
            continue
        have = meta.get(k)
        if have:
            return None, {"reason": "metadata conflict", "field": k, "metadata": have,
                          "fill": fill[k]}
        values = fill[k] if k == "authors" else [fill[k]]
        for v in values:
            if span_fold(v) not in text:
                return None, {"reason": "fill not in capture", "field": k, "fill": v}
    fields = bib_build.web_fields(meta, fill, url=rec["web"]["url"])
    if not fields.get("title"):
        return None, {"reason": "missing title"}
    return fields, None


def _raw_rel(rel, n: int) -> str:
    """A record's raw path, checked to be one of Verify's files for domain n."""
    if not isinstance(rel, str) or "\\" in rel:
        raise BibStepError(f"bad raw path: {rel!r}")
    p = PurePosixPath(rel)
    prefix = PurePosixPath(f"{RESEARCH_DIR}/raw-{n}")
    if p.is_absolute() or ".." in p.parts or p.parent != prefix:
        raise BibStepError(f"raw path outside {prefix}: {rel!r}")
    return p.as_posix()


# ------------------------------------------------------------ shared build
#
# After Merge, a work several domains keep is ONE entry, written with the
# same text into every keeping domain's bib: the review-wide key Merge gave
# it, the merged fields, and one note -- the web work's description, then
# each keeping domain's position group and comment.
# `research_describe` and `research_merge` import this module, so both are
# imported inside the functions that use them, never at the top.


def note_text(work_part: str | None,
              parts: list[tuple[int, str, str | None, str | None]]) -> str:
    """The bib note of a work, or "" when there is nothing to write (the
    entry then has no `note`). `parts`: `(domain, domain name, position
    name, comment)` of every keeping domain, any order. One keeping domain:
    `CORE ARGUMENT: <work part>`, `POSITION: <name>`, `COMMENT: <text>`, one
    per line, each only when present. Several: `CORE ARGUMENT: <work part>`
    first when present, then per domain in ascending order that has a
    position or a comment `Domain <n> (<name>):` and its lines, the blocks
    apart by a blank line. (The bib writer folds each newline run into a
    space.)"""
    parts = sorted(parts, key=lambda p: p[0])
    if not parts:
        raise ValueError("a note needs at least one keeping domain")

    def lines(position, comment) -> list[str]:
        out = []
        if position and position.strip():
            out.append(f"POSITION: {position.strip()}")
        if comment and comment.strip():
            out.append(f"COMMENT: {comment.strip()}")
        return out

    head = [f"CORE ARGUMENT: {work_part.strip()}"] if work_part and work_part.strip() else []
    if len(parts) == 1:
        return "\n".join(head + lines(parts[0][2], parts[0][3]))
    blocks = ["\n".join(head)] if head else []
    for m, name, position, comment in parts:
        own = lines(position, comment)
        if own:
            blocks.append("\n".join([f"Domain {m} ({name}):", *own]))
    return "\n\n".join(blocks)


def resolve_tokens(text: str, domain: int, kept_keys: dict[str, str]
                   ) -> tuple[str | None, list[str]]:
    """`text` (a comment or a relation line of `domain`) with each `[local]`
    token written as `[<Merge key>]`, brackets kept, and the Merge keys it
    names (in order, once each); or `(None, the tokens)` when any token names
    a work `domain` did not keep (`kept_keys`: `domain`'s local keys of the
    works it keeps -> Merge's key, `_kept_keys`); or `(None, the slips)`
    when a bracket makes no token (`bracket_slips`: `[[key]]`, an unmatched
    `[` or `]`).

    A bracketed key is Merge's key. Resolution reads only the source
    domain's annotations and `works.json`, so a shared work's text resolves
    the same in every keeping domain's bib. A named work dropped later (the
    bib step's own validation, Build's dedupe) or renamed by Build is
    handled at delivery; until then the planner and writers may read a token
    for a work their files do not hold: it is navigation text and licenses
    nothing."""
    slips = bracket_slips(text)
    if slips:
        return None, slips
    found = tokens(text)
    missing = [t for t in dict.fromkeys(found) if t not in kept_keys]
    if missing:
        return None, missing
    resolved = _TOKEN_RE.sub(lambda m: f"[{kept_keys[m.group(1)]}]", text)
    return resolved, list(dict.fromkeys(kept_keys[t] for t in found))



# ------------------------------------------------------------- delivery

# A part of a note `note_text` writes, located in the folded note.
_NOTE_PART_RE = re.compile(r"CORE ARGUMENT:|POSITION:|COMMENT:|Domain \d+ \(.*?\):")
_POSITION_LINE_RE = re.compile(r"^- (.*?): (\d+) works? - (.*)$")


def _deliver_text(text: str, resolve) -> tuple[str | None, list[str], list[str]]:
    """(`text` with each token printed bare under its delivered key, or None
    when a token names no delivered work; the tokens it could not deliver;
    the delivered keys it names)."""
    found = tokens(text)
    keys = {t: resolve(t) for t in dict.fromkeys(found)}
    bad = [t for t, k in keys.items() if k is None]
    if bad:
        return None, bad, []
    return _TOKEN_RE.sub(lambda m: keys[m.group(1)], text), [], list(dict.fromkeys(keys.values()))


def deliver_note(note: str, own: str, resolve) -> tuple[str, list[dict]]:
    """The delivered form of entry `own`'s note (`note_text`'s layout, folded
    or not): each `COMMENT:` part's tokens printed bare under the key
    `resolve(token)` gives, or the part removed when one gives None or names
    `own`; a `Domain <n> (...)` header left with no part is removed too, so ""
    means the note is empty. Other parts are never touched: a description or
    an older layout (`RELEVANCE:`) may hold brackets that are no tokens.
    Returns the note and one `{"named": [...], "reason"}` per removed part,
    reason `absent` (the bibliography does not hold the named keys) or
    `itself`."""
    marks = list(_NOTE_PART_RE.finditer(note))
    if not any(m.group(0) == "COMMENT:" for m in marks):
        return note, []
    head = note[:marks[0].start()]
    parts = [(m.group(0), note[m.start():(marks[i + 1].start() if i + 1 < len(marks)
                                          else len(note))])
             for i, m in enumerate(marks)]
    removed: list[dict] = []
    kept: list[tuple[str, str]] = []
    for label, text in parts:
        if label == "COMMENT:":
            new, bad, keys = _deliver_text(text, resolve)
            if new is None:
                removed.append({"named": bad, "reason": "absent"})
                continue
            if own in keys:
                removed.append({"named": [own], "reason": "itself"})
                continue
            text = new
        kept.append((label, text))
    shown = [(label, text) for i, (label, text) in enumerate(kept)
             if not (label.startswith("Domain ")
                     and (i + 1 == len(kept) or kept[i + 1][0].startswith("Domain ")))]
    return (head + "".join(t for _, t in shown)).strip(), removed


def parse_key_positions(text: str) -> list[list] | None:
    """The groups `[name, summary, keys, relation or None]` of a
    KEY_POSITIONS section `key_positions_text` wrote, or None for a section
    in any other shape (an older review's prose)."""
    groups: list[list] = []
    for line in text.split("\n"):
        m = _POSITION_LINE_RE.match(line)
        if m:
            groups.append([m.group(1), m.group(3), None, None])
        elif groups and line.startswith("  Works: ") and groups[-1][2] is None:
            groups[-1][2] = [k.strip() for k in line[len("  Works: "):].split(",")]
        elif groups and line.startswith("  Relation: ") and groups[-1][3] is None \
                and groups[-1][2] is not None:
            groups[-1][3] = line[len("  Relation: "):]
        else:
            return None
    if not groups or any(g[2] is None for g in groups):
        return None
    return groups


def deliver_key_positions(text: str, resolve) -> tuple[str, list[dict]]:
    """The delivered form of a KEY_POSITIONS section `key_positions_text`
    wrote: each `Works:` key under `resolve(key)`, a key it gives None for
    removed, a delivered key listed under the first position that names it
    only (the build puts a work in one position, so a repeat is two works
    Build joined), a position left without works removed whole, and a
    `Relation:` line printed with bare keys or removed when a token names no
    delivered work. A section in any other shape (an older review's prose)
    is returned unchanged. Returns the text and one `{"kind": "work" |
    "position" | "joined" | "relation", "position", "named"}` per removal (a
    removed position's keys are named in its one record; `joined`: a
    position whose every delivered key an earlier position lists)."""
    groups = parse_key_positions(text)
    if groups is None:
        return text, []
    removed: list[dict] = []
    shown = []
    placed: set[str] = set()
    for name, summary, keys, relation in groups:
        out: list[str] = []
        gone: list[str] = []
        joined = False
        for k in keys:
            final = resolve(k)
            if final is None:
                gone.append(k)
            elif final in placed:
                joined = True
            elif final not in out:
                out.append(final)
        placed.update(out)
        if not out:
            removed.append({"kind": "joined" if joined and not gone else "position",
                            "position": name, "named": gone})
            continue
        removed += [{"kind": "work", "position": name, "named": [k]} for k in gone]
        if relation is not None:
            new, bad, _keys = _deliver_text(relation, resolve)
            if new is None:
                removed.append({"kind": "relation", "position": name, "named": bad})
            relation = new
        shown.append((name, summary, out, relation))
    return key_positions_text(shown), removed


# One bracketed token in an overview section, and the key shape a token
# without a delivered key must have to lose its brackets: lowercase ASCII, a
# letter first, at least one digit (`[smith2020virtue]`; never `[sic]`, `[1]`).
_OVERVIEW_TOKEN_RE = re.compile(r"\[([^\[\]\s]+)\]")
_OVERVIEW_KEY_RE = re.compile(r"[a-z][a-z0-9_]*[0-9][a-z0-9_]*")


def deliver_overview(text: str, resolve) -> tuple[str, int]:
    """An overview section (any notes section but KEY_POSITIONS) as
    delivered, and how many brackets it unwrapped. The overview names works
    by author and year, and the build resolves no token in it. A one-token
    `[x]` is printed bare as `resolve(x)` when that names a delivered work
    (a key without a year, `[smithndvirtue]`, included); otherwise, when `x`
    is key-shaped (lowercase ASCII, a letter first, a digit in it), as `x`.
    Every other bracket text (`[sic]`, `[1]`, `[Kane 1999]`) is left alone.
    A key without a digit that names no delivered work stays bracketed
    (accepted: it names nothing the reader can look up either way)."""
    count = 0

    def bare(m: re.Match) -> str:
        nonlocal count
        token = m.group(1)
        final = resolve(token)
        if final is None and not _OVERVIEW_KEY_RE.fullmatch(token):
            return m.group(0)
        count += 1
        return final or token

    return _OVERVIEW_TOKEN_RE.sub(bare, text), count


def _names_author(text: str, work: dict) -> bool:
    """True when the first author's surname of `work` (as running text names
    it, `bib_identity.first_author_prose_surname`, braces stripped) occurs in
    `text` as a whole word, case-insensitively. No surname never matches."""
    fields = work.get("fields") if isinstance(work, dict) else None
    author = (fields or {}).get("author")
    surname = prose_surname(author if isinstance(author, str) else None)
    surname = surname.replace("{", "").replace("}", "").strip()
    if not surname:
        return False
    return re.search(rf"(?<!\w){re.escape(surname)}(?!\w)", text or "",
                     re.IGNORECASE) is not None


def _domain_names(workdir: Path) -> dict[int, str]:
    """Every domain of the plan, number -> name made safe for one line."""
    plan = _read_json(workdir, PLAN_JSON)
    out: dict[int, str] = {}
    for d in (plan.get("domains") if isinstance(plan, dict) else None) or []:
        if isinstance(d, dict) and isinstance(d.get("n"), int) \
                and isinstance(d.get("name"), str) and d["name"].strip():
            out[d["n"]] = comment_safe(d["name"].strip())
    return out


def _json_loader(workdir: Path):
    def load(rel: str) -> dict | None:
        try:
            data = loads_json((Path(workdir) / rel).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None
    return load


def _kept_annotations(anns: dict) -> dict[tuple[int, str], dict]:
    """`(domain, local key)` -> the annotation of every kept record."""
    kept: dict[tuple[int, str], dict] = {}
    for m, ann in anns.items():
        for w in ((ann or {}).get("works") or []) if isinstance(ann, dict) else []:
            if isinstance(w, dict) and w.get("decision") == "keep" \
                    and isinstance(w.get("key"), str):
                kept[(m, w["key"])] = w
    return kept


def _held(works_obj, slice_, n: int) -> tuple[list[dict], dict[str, list[str]]]:
    """The works domain n holds, in the slice's record order, and per work
    key n's local keys in slice order."""
    of_member: dict[tuple[int, str], dict] = {}
    for w in (works_obj.get("works") if isinstance(works_obj, dict) else None) or []:
        if isinstance(w, dict):
            for m in w.get("members") or []:
                if isinstance(m, dict):
                    of_member[(m.get("domain"), m.get("local"))] = w
    held: list[dict] = []
    locals_of: dict[str, list[str]] = {}
    for rec in (slice_.get("records") if isinstance(slice_, dict) else None) or []:
        local = rec.get("key") if isinstance(rec, dict) else None
        work = of_member.get((n, local))
        if work is None:
            raise BibStepError(f"domain {n} record {local!r} is in no work of the works file")
        if work["key"] not in locals_of:
            held.append(work)
            locals_of[work["key"]] = []
        locals_of[work["key"]].append(local)
    return held, locals_of


def _kept_by(work: dict, kept: dict) -> dict[int, list[dict]]:
    """Per keeping domain (ascending), its kept members' annotations in
    local-key order (a domain keeps a work when it keeps any of its
    members)."""
    out: dict[int, list[dict]] = {}
    for m, local in sorted((mem["domain"], mem["local"]) for mem in work.get("members") or []):
        if (m, local) in kept:
            out.setdefault(m, []).append(kept[(m, local)])
    return out


def _kept_keys(works_obj, kept: dict) -> dict[int, dict[str, str]]:
    """Per domain, its local keys of every work it keeps (any of its members
    kept) -> the work's Merge key: what `resolve_tokens` resolves against.
    From `works.json` members and the annotations alone."""
    out: dict[int, dict[str, str]] = {}
    for w in works_obj.get("works") or []:
        locals_of: dict[int, list[str]] = {}
        for mem in w.get("members") or []:
            locals_of.setdefault(mem["domain"], []).append(mem["local"])
        for m, locs in locals_of.items():
            if any((m, loc) in kept for loc in locs):
                for loc in locs:
                    out.setdefault(m, {})[loc] = w["key"]
    return out


def _clean_groups(ann: dict, m: int, kept: dict) -> tuple[list[tuple], list[dict]]:
    """Domain m's position groups as `(name, summary, members, relation or
    None)`, file order, and the member drops. A member counts when it is a
    local key m kept (`kept`: `_kept_annotations`); a repeat within a group
    is skipped silently, whatever became of its first mention; a work
    already in an earlier group stays there.
    Each member left out is a `text_drops` record of kind `member`. A group
    may end up empty (the caller leaves it out)."""
    groups, drops = [], []
    placed: set[str] = set()
    for g in ann.get("positions") or []:
        name = g["name"].strip()
        members: list[str] = []
        seen: set[str] = set()
        for loc in g["works"]:
            if loc in seen:
                continue
            seen.add(loc)
            if (m, loc) not in kept:
                why = "not a kept work of the domain"
            elif loc in placed:
                why = "already in another position"
            else:
                members.append(loc)
                placed.add(loc)
                continue
            drops.append({"domain": m, "kind": "member", "position": name,
                          "named": [loc], "reason": why})
        relation = g.get("relation")
        groups.append((name, g["summary"].strip(), members,
                       None if _absent(relation) else relation.strip()))
    return groups, drops


def _shared_inputs(workdir: Path, n: int, domains: list[int], works_obj, slices: dict,
                   anns: dict) -> tuple[list[str], dict[str, str]]:
    """(the files the shared build of domain n reads, {work key: content
    id} of every held work n keeps that needs a description). One function
    for `build_shared_bib` and `bib_inputs_shared`, so the two lists agree."""
    import research_describe as rd  # noqa: PLC0415 - research_describe imports this module
    from research_merge import WORKS_REL, slice_rel  # noqa: PLC0415

    workdir = Path(workdir)
    rels = [WORKS_REL, *(slice_rel(m) for m in domains),
            *(annotations_rel(m) for m in domains), PLAN_JSON,
            *report_round_rels(workdir, n), *slug_round_rels(workdir, n)]
    need: dict[str, str] = {}
    held, _ = _held(works_obj, slices.get(n), n)
    kept = _kept_annotations(anns)
    load = _json_loader(workdir)
    for work in held:
        web = work.get("web")
        if isinstance(web, dict) and isinstance(web.get("capture_path"), str):
            rels.append(web["capture_path"])
        raw = work.get("raw")
        for _src, rel in sorted(raw.items()) if isinstance(raw, dict) else ():
            if isinstance(rel, str):
                rels.append(rel)
        by = _kept_by(work, kept)
        if n in by and rd.needs_description(work, set(by), load_capture=load):
            cid = rd.content_id(work, load_capture=load)
            need[work["key"]] = cid
            rels.append(rd.index_rel(cid))
    return list(dict.fromkeys(rels)), need


def bib_inputs_shared(workdir: Path, n: int) -> list[str]:
    """The files `build_shared_bib` reads, listed without building (the
    before-hash of the step's record). Never raises: what cannot be read
    lists only what is known."""
    from research_merge import WORKS_REL, slice_rel  # noqa: PLC0415

    workdir = Path(workdir)
    load = _json_loader(workdir)
    plan = load(PLAN_JSON) or {}
    domains = sorted(d["n"] for d in plan.get("domains") or []
                     if isinstance(d, dict) and isinstance(d.get("n"), int))
    slices = {m: load(slice_rel(m)) for m in domains}
    anns = {m: load(annotations_rel(m)) for m in domains}
    try:
        return _shared_inputs(workdir, n, domains, load(WORKS_REL), slices, anns)[0]
    except (BibStepError, KeyError, TypeError, ValueError, OSError):
        # A listing never raises on malformed inputs; the build reports them.
        return [WORKS_REL, *(slice_rel(m) for m in domains),
                *(annotations_rel(m) for m in domains), PLAN_JSON,
                *report_round_rels(workdir, n), *slug_round_rels(workdir, n)]


def _works_errors(works_obj) -> list[str]:
    if not isinstance(works_obj, dict) or not isinstance(works_obj.get("works"), list):
        return ["not a works file"]
    errs = []
    for i, w in enumerate(works_obj["works"]):
        if not (isinstance(w, dict) and isinstance(w.get("key"), str)
                and isinstance(w.get("members"), list) and isinstance(w.get("fields"), dict)
                and isinstance(w.get("pick"), dict) and isinstance(w.get("raw"), dict)
                and (w.get("web") is None or isinstance(w.get("web"), dict))
                and all(isinstance(m, dict) and isinstance(m.get("domain"), int)
                        and isinstance(m.get("local"), str) for m in w["members"])):
            errs.append(f"works[{i}] is not a work record")
    return errs


def expected_ids(works_obj) -> dict[str, dict]:
    """Each work's own database id from Merge's `works.json`, by the work's
    `key` (the final citekey `build_shared_bib` writes verbatim):
    `{key: {"source", "id"}}` (PL-70). The one source of truth for the id
    route: the bib step writes its sidecar from it, and the barrier uses a
    sidecar's id only where it equals this. A work without a usable
    `source_id` has none; a key two works share (compared case-folded, as
    BibTeX keys are) has none, since which id is the entry's cannot be told.
    Raises ValueError when `works_obj` is not a works file."""
    works = works_obj.get("works") if isinstance(works_obj, dict) else None
    if not isinstance(works, list):
        raise ValueError("not a works file")
    seen: dict[str, int] = {}
    for w in works:
        if isinstance(w, dict) and isinstance(w.get("key"), str):
            fold = w["key"].casefold()
            seen[fold] = seen.get(fold, 0) + 1
    out: dict[str, dict] = {}
    for w in works:
        if not (isinstance(w, dict) and isinstance(w.get("key"), str) and w["key"]):
            continue
        sid = w.get("source_id")
        if seen[w["key"].casefold()] != 1 or not isinstance(sid, dict):
            continue
        if sid.get("source") in bib_build.SOURCE_ID_SOURCES \
                and isinstance(sid.get("id"), str) and sid["id"].strip():
            out[w["key"]] = {"source": sid["source"], "id": sid["id"].strip()}
    return out


def _capture_rel(work: dict) -> str:
    """The pick's provisional capture, checked to be one of Verify's files
    for the pick's domain."""
    rel = work["web"].get("capture_path")
    m = work["pick"].get("domain")
    prefix = PurePosixPath(f"{RESEARCH_DIR}/captures-{m}")
    if not isinstance(rel, str) or "\\" in rel:
        raise BibStepError(f"work {work['key']}: bad capture path {rel!r}")
    p = PurePosixPath(rel)
    if p.is_absolute() or ".." in p.parts or p.parent != prefix or p.name.startswith("."):
        raise BibStepError(f"work {work['key']}: capture outside {prefix}: {rel!r}")
    return p.as_posix()


def _work_part(work: dict, cid: str | None, entry: dict | None
               ) -> tuple[str | None, dict | None]:
    """(the note's work part or None, the description used or None)."""
    import research_describe as rd  # noqa: PLC0415

    if cid is None:
        return None, None
    if entry is None:
        raise BibStepError(f"work {work['key']}: no description in the index for content id "
                           f"{cid} ({rd.index_rel(cid)}); Describe has not described it")
    want = work.get("capture_sha256")
    if entry.get("basis_sha256") != want:
        raise BibStepError(f"work {work['key']}: the description of {cid} was written from "
                           f"another text ({entry.get('basis_sha256')}, not {want})")
    if entry["abstained"]:
        return rd.NO_ARGUMENT_WORK_PART, entry
    note = entry.get("note")
    if not isinstance(note, str) or not note.strip() or text_errors(note, "note"):
        raise BibStepError(f"work {work['key']}: the indexed description {cid} has no "
                           f"note the bib can hold")
    forged = forged_label_errors(note)
    if forged:
        raise BibStepError(f"work {work['key']}: the indexed description {cid} note "
                           + forged[0])
    return note.strip(), entry


def build_shared_bib(workdir: Path, n: int, exclude: dict | None = None) -> BuildResult:
    """Domain n's bib from Merge's `works.json`, every domain's slice and v3
    annotations, and Describe's index; writes nothing.

    Each work n keeps (any of n's members kept) is one entry under the key
    Merge gave it, with the merged fields, `keywords` = the union of every
    keeping domain's tags (domain order) and the importance: the highest any
    keeping domain gave, raised to High when Merge flagged the work
    `highly_cited` (`kept[i]["flag_raised"]` says the flag did it). Its
    `note` is `note_text` of the work part and, per keeping domain, the
    position group of its first grouped kept member and the comment of its
    first kept member with one (local-key order); no `note` when that is "".
    The work part is the indexed description, `NO_ARGUMENT_WORK_PART` when it
    abstained, and None when the work needs none
    (`research_describe.needs_description`); a needed description missing
    from the index raises.

    A comment's tokens go through `resolve_tokens` with its own domain's
    kept keys. A comment is left out when it holds a bracket that is no key
    of its domain's slice, names a work its domain did not keep, names the
    work itself, or names a work whose first author's surname
    (`_names_author`) the commenting work's abstract (its capture's text
    for a web work) does not hold. Each left-out text is a `text_drops`
    record, written with the entry, so every keeping domain's build records
    the same drops for a shared work.

    Groups are each domain's `_clean_groups` (a member that is not a kept
    work, or already in an earlier group, is left out; n's member drops are
    recorded). KEY_POSITIONS in the notes block is code's
    (`key_positions_text`): n's groups with the final keys of their members
    that reached this bib (a group with none left is left out) and the
    relation line resolved like a comment (an unresolved one is left out
    with a record; no surname check).

    A web work's fields, fills and drops are `_web_entry`'s, from the pick's
    capture; its `web_span` is the description's, and a web work without
    usable text gets neither fill nor span. Raws and the capture are the
    pick's, materialised under n's cleaner names and the work's key. So every
    keeping domain writes the same entry text and the same drops for a work.

    `final_keys` maps one local key per entry (the first kept member);
    `aliases` maps n's other local keys of that work. `exclude`: local key ->
    the validator's errors; a work any of whose n's local keys is excluded is
    the drop `cleaned entry fails validation`. Raises BibStepError on inputs it
    cannot build from."""
    import research_describe as rd  # noqa: PLC0415
    from research_merge import WORKS_REL, slice_rel  # noqa: PLC0415

    exclude = exclude or {}
    workdir = Path(workdir)
    names = _domain_names(workdir)
    if n not in names:
        raise BibStepError(f"{PLAN_JSON} names no domain {n}")
    domains = sorted(names)
    works_obj = _read_json(workdir, WORKS_REL)
    errs = _works_errors(works_obj)
    if errs:
        raise BibStepError(f"{WORKS_REL}: " + "; ".join(errs))
    slices = {m: _read_json(workdir, slice_rel(m)) for m in domains}
    anns = {m: _read_json(workdir, annotations_rel(m)) for m in domains}
    for m in domains:
        errs = validate_domain_annotations(anns[m], slices[m])
        if errs:
            raise BibStepError(f"{annotations_rel(m)}: " + "; ".join(errs))
    date, sources, gaps, _report_rels = _find_reports(workdir, n)
    slug_union(workdir, n)              # every round's slug file must pass check_slugs
    inputs, need = _shared_inputs(workdir, n, domains, works_obj, slices, anns)
    held, locals_of = _held(works_obj, slices[n], n)
    kept_ann = _kept_annotations(anns)
    kept_keys = _kept_keys(works_obj, kept_ann)
    works_by_key = {w["key"]: w for w in works_obj["works"]}
    records_of = {m: {r["key"] for r in (slices[m].get("records") or [])
                      if isinstance(r, dict) and isinstance(r.get("key"), str)}
                  for m in domains}
    clean = {m: _clean_groups(anns[m], m, kept_ann) for m in domains}
    group_of = {m: {loc: name for name, _s, members, _r in clean[m][0] for loc in members}
                for m in domains}
    text_drops: list[dict] = list(clean[n][1])
    slice_recs = {r["key"]: r for r in slices[n]["records"]}
    index = rd.described(workdir, need.values())
    entries: list[str] = []
    drops: list[dict] = []
    final_keys: dict[str, str] = {}
    aliases: dict[str, str] = {}
    captures: dict[str, Path] = {}
    raw: dict[str, Path] = {}
    kept: list[dict] = []
    for work in held:
        key = work["key"]
        pick_n = work["pick"].get("domain")
        raws = {src: _raw_rel(rel, pick_n) for src, rel in sorted(work["raw"].items())}
        cap_rel = _capture_rel(work) if work.get("web") else None
        mine = locals_of[key]
        by = _kept_by(work, kept_ann)
        kept_mine = sorted(loc for loc in mine if (n, loc) in kept_ann)
        if not kept_mine:
            ann_n = {w["key"]: w for w in anns[n]["works"]}
            for loc in mine:
                drops.append({"key": loc, "pointers": slice_recs[loc].get("pointers") or [],
                              "stage": "annotate", "reason": ann_n[loc]["reason"].strip()})
            continue
        rep = kept_mine[0]
        base_drop = {"key": rep, "pointers": slice_recs[rep].get("pointers") or []}
        excluded = next((loc for loc in mine if loc in exclude), None)
        if excluded is not None:
            drops.append({**base_drop, "stage": "clean",
                          "reason": "cleaned entry fails validation",
                          "detail": exclude[excluded]})
            continue
        cid = need.get(key)
        work_part, desc = _work_part(work, cid, index.get(cid) if cid else None)
        use = desc if desc is not None and not desc["abstained"] else {}
        spans = [s.strip() for s in use.get("web_span") or []]
        fields = {k: v for k, v in work["fields"].items() if k != "abstract"}
        entry_type = work.get("entry_type") or "misc"
        capture = None
        if cap_rel is not None:
            try:
                data = (workdir / cap_rel).read_bytes()
            except OSError as exc:
                raise BibStepError(f"work {key}: capture unreadable: {exc}") from exc
            if _sha_bytes(data) != work.get("capture_sha256"):
                raise BibStepError(f"work {key}: the capture changed after Merge")
            capture = json.loads(data.decode("utf-8"))
            web, why = _web_entry({"web": work["web"]}, {"fill": use.get("fill") or {}},
                                  capture)
            if web is None:
                drops.append({**base_drop, "stage": "bib", **why})
                continue
            fields = web
        else:
            spans = []
        own_text = (capture.get("text") if isinstance(capture, dict) else work.get("abstract"))
        parts, work_drops = [], []
        for m in by:
            position = next((group_of[m][a["key"]] for a in by[m] if a["key"] in group_of[m]),
                            None)
            comment = None
            said = next((a["comment"] for a in by[m] if isinstance(a.get("comment"), str)
                         and a["comment"].strip()), None)
            if said is not None:
                comment, why, named = _resolve_comment(said, m, key, kept_keys.get(m, {}),
                                                       works_by_key, own_text, records_of[m])
                if why:
                    work_drops.append({"domain": m, "kind": "comment", "key": key,
                                       "named": named, "reason": why})
            parts.append((m, names.get(m, str(m)), position, comment))
        anns_all = [a for m in by for a in by[m]]
        given = min((a["importance"] for a in anns_all), key=IMPORTANCE.index)
        flag_raised = work.get("highly_cited") is True and given != "High"
        importance = "High" if flag_raised else given
        tags: list[str] = []
        for a in anns_all:
            for t in a.get("tags") or []:
                if t.strip() not in tags:
                    tags.append(t.strip())
        note = note_text(work_part, parts)
        if note:
            fields["note"] = note
        fields["keywords"] = ", ".join(tags + [importance])
        if spans:
            fields["web_span"] = f" {SPAN_DELIM} ".join(spans)
        missing = _missing_required(entry_type, fields)
        if missing:
            drops.append({**base_drop, "stage": "bib",
                          "reason": f"missing required field: {missing[0]}",
                          "missing": missing})
            continue
        try:
            text = bib_build.entry_text(entry_type, key, fields)
        except ValueError as exc:
            drops.append({**base_drop, "stage": "bib",
                          "reason": f"entry fails validation: {exc}"})
            continue
        escapes = check_latex_escapes("", text)
        if escapes:
            drops.append({**base_drop, "stage": "bib",
                          "reason": f"entry fails validation: {escapes[0]}"})
            continue
        parse_error = _parse_error(text)
        if parse_error:
            drops.append({**base_drop, "stage": "bib",
                          "reason": f"entry fails validation: {parse_error}"})
            continue
        final_keys[rep] = key
        for loc in mine:
            if loc != rep:
                aliases[loc] = key
        entries.append(text)
        if cap_rel is not None:
            captures[capture_out_rel(key)] = workdir / cap_rel
        for src, rel in raws.items():
            if src not in RAW_PREFIX:
                raise BibStepError(f"work {key}: unknown raw source {src!r}")
            raw[raw_out_rel(n, key, src)] = workdir / rel
        text_drops += work_drops
        kept.append({"key": key, "provisional": rep, "importance": importance,
                     "flag_raised": flag_raised})
    counts = {lvl: sum(1 for k in kept if k["importance"] == lvl) for lvl in IMPORTANCE}
    papers = (f"{len(kept)} total (High: {counts['High']}, Medium: {counts['Medium']}, "
              f"Low: {counts['Low']})")
    sections = dict(anns[n]["overview"])
    sections["KEY_POSITIONS"] = _key_positions(clean[n][0], n, kept_keys.get(n, {}),
                                               set(final_keys.values()), records_of[n],
                                               text_drops)
    gap_lines = "\n".join(f"- {g}" for g in gaps)
    own = sections.get("NOTABLE_GAPS", "").strip()
    sections["NOTABLE_GAPS"] = "\n".join(p for p in (own, gap_lines) if p)
    block = comment_block(domain=names[n], search_date=date or "unknown", papers_found=papers,
                          search_sources=", ".join(sources) or "none", sections=sections)
    text = block + "".join("\n" + e for e in entries)
    return BuildResult(text=text, final_keys=final_keys, drops=drops, captures=captures,
                       raw=raw, inputs=inputs, kept=kept, aliases=aliases,
                       text_drops=text_drops)


# Text-drop reasons. Under these two, `named` holds Merge keys; under the
# others it holds slice-local keys or bracket texts (`pipeline_summary`
# maps only bib keys through Build's remaps).
REASON_NAMES_ITSELF = "names the work itself"
REASON_AUTHOR_NOT_IN_TEXT = "the named work's first author is not in the work's text"
NAMED_ARE_BIB_KEYS = (REASON_NAMES_ITSELF, REASON_AUTHOR_NOT_IN_TEXT)


def _unresolved_reason(named: list[str], records: set[str]) -> str:
    """Why a text with unresolved brackets is left out: a bracket that is no
    record key of the domain's slice (`[sic]`, `[1]`, a mistyped key, a
    `bracket_slips` slip), else a work the domain did not keep."""
    if any(t not in records or "[" in t or "]" in t for t in named):
        return "holds a bracket that is not a key of the domain's works"
    return "names a work the domain did not keep"


def _resolve_comment(comment: str, m: int, key: str, kept_keys: dict[str, str],
                     works_by_key: dict, own_text, records: set[str]
                     ) -> tuple[str | None, str | None, list[str]]:
    """(the comment to write, None, its named keys) or (None, why it is left
    out, the keys it names: local tokens when unresolved, else Merge keys)."""
    text, named = resolve_tokens(comment, m, kept_keys)
    if text is None:
        return None, _unresolved_reason(named, records), named
    if key in named:
        return None, REASON_NAMES_ITSELF, named
    if not all(_names_author(own_text or "", works_by_key.get(k)) for k in named):
        return None, REASON_AUTHOR_NOT_IN_TEXT, named
    return text, None, named


def _key_positions(groups: list[tuple], n: int, kept_keys: dict[str, str], built: set[str],
                   records: set[str], text_drops: list[dict]) -> str:
    """Domain n's KEY_POSITIONS text (`key_positions_text`) from its clean
    groups (`_clean_groups`): each with the final keys of its members that
    reached the bib, once each; a group with none left is left out; an
    unresolved relation is left out and recorded in `text_drops`."""
    shown = []
    for name, summary, members, relation in groups:
        keys = list(dict.fromkeys(kept_keys[loc] for loc in members
                                  if kept_keys.get(loc) in built))
        if not keys:
            continue
        if relation is not None:
            resolved, named = resolve_tokens(relation, n, kept_keys)
            if resolved is None:
                text_drops.append({"domain": n, "kind": "relation", "position": name,
                                   "named": named,
                                   "reason": _unresolved_reason(named, records)})
            relation = resolved
        shown.append((name, summary, keys, relation))
    return key_positions_text(shown)


# ------------------------------------------------------- shared captures


def publish_capture(workdir: Path, key: str, src, generation: str, records) -> None:
    """Write `web_captures/<key>.json` from `src`, the pick's provisional
    capture (never a `web_captures/` file, so deleting a published capture
    never removes a source). `generation` is the hash of `works.json` the
    caller builds from; `records` the other `bib-M` records. A record of the
    same generation (its bound `works.json` hash) that lists other bytes for
    the file raises BibStepError: one generation's writers must agree. A
    record of another generation does not bind: the file is replaced. The
    write is atomic and skipped when the file already holds the bytes."""
    from research_merge import WORKS_REL, write_atomic  # noqa: PLC0415

    workdir = Path(workdir)
    published = (workdir / "intermediate_files" / CAPTURE_DIR).resolve()
    src = Path(src)
    if published == src.resolve().parent or published in src.resolve().parents:
        raise BibStepError(f"{src}: a capture is published from Verify's file, never "
                           f"from a web_captures file")
    data = src.read_bytes()
    digest = _sha_bytes(data)
    rel = capture_out_rel(key)
    for rec in records or ():
        if not isinstance(rec, dict):
            continue
        if (rec.get("inputs") or {}).get(WORKS_REL) != generation:
            continue
        listed = (rec.get("outputs") or {}).get(rel)
        if listed is not None and listed != digest:
            raise BibStepError(f"{rel}: a bib record of this generation lists other bytes "
                               f"({listed}, not {digest})")
    target = workdir / rel
    try:
        if _sha_bytes(target.read_bytes()) == digest:
            return
    except OSError:
        pass
    write_atomic(target, data)


def stale_captures(workdir: Path, current_records) -> list[str]:
    """The published captures (`web_captures/*.json`, review-relative) that
    no record of `current_records` lists among its outputs, sorted. Deletes
    nothing."""
    listed: set[str] = set()
    for rec in current_records or ():
        if isinstance(rec, dict) and isinstance(rec.get("outputs"), dict):
            listed.update(rec["outputs"])
    base = Path(workdir) / "intermediate_files" / CAPTURE_DIR
    found = sorted(f"intermediate_files/{CAPTURE_DIR}/{p.name}"
                   for p in base.glob("*.json") if p.is_file()) if base.is_dir() else []
    return [rel for rel in found if rel not in listed]
