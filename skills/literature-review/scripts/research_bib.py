"""The bib step's pure part: a domain's bib from Verify's records and
Annotate's notes (PL-43).

`build_domain_bib` reads `research/verified-N.json`, `research/annotations-N.json`,
every Find round's report and slug file, the domain name in `plan.json`, the
provisional captures and Verify's raw records, and returns the bib text, the
files to materialise and the recorded drops. It writes nothing:
`pipeline_steps.step_bib` writes, validates, enriches, cleans and records.

The accuracy rules it keeps:

* **Fields come from Verify's records** (built by `bib_build`); for a web work
  from the capture's `meta` (`bib_build.web_fields`). Annotate may FILL a
  field the metadata lacks (a field named in the record's `missing`), never
  override one: a fill for a present field is the drop `metadata conflict`
  with both values, and a filled value must appear in the capture text under
  `web_evidence`'s span fold, else the drop `fill not in capture`. A web work
  still without a title is the drop `missing title`.
* **An entry that would fail `bib_validator` for its data is a recorded
  drop**, never a crash (and so is one the cleaner leaves invalid: the step
  passes it back in `exclude`): a field `bib_validator.REQUIRED_FIELDS` requires
  that the entry lacks (`missing required field: <name>`; @book takes author
  OR editor, as `check_required_fields` does), a LaTeX diacritic escape in
  a fetched value, or entry text pybtex cannot parse, such as a name with too
  many commas (`entry fails validation: ...`). So a whole-file validation
  failure after these drops is a code bug.
* **Final keys are derived here**, over the kept works in verified order:
  `bib_build.derive_key` within the domain; a web work's is
  `suffixed_key(derive_key(fields, taken), f"{url}|{N}")`, so the same URL in
  two domains gets two keys, two `web_captures/<key>.json` files, and either
  domain's order of arrival gives the same keys.
* Annotate's text is checked by `validate_annotations` (also Task 7's semantic
  check) for everything that would make the bib unwritable: unbalanced braces,
  LaTeX escapes, `,` in a tag, `||` in a span, and an overview that does not
  round-trip through `research_notes.parse_block` and
  `bib_comments.comment_defects`. Find's `gaps`, `search_date` and
  `search_sources` are written one line each and neutralised
  (`comment_safe`): Find's report check owns them, this is the backstop.

**The shared build** (`build_shared_bib`, Part 2; not yet called by the
step) reads Merge's `works.json`, every slice and v2 annotations file
(`validate_domain_annotations`) and Describe's index instead: a work several
domains keep is one entry with one key, the merged fields and one note
(`note_text`), the same text in every keeping domain's bib.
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
from bib_comments import comment_defects  # noqa: E402
from bib_validator import REQUIRED_FIELDS, check_latex_escapes  # noqa: E402
from web_evidence import CAPTURE_DIR, SPAN_DELIM  # noqa: E402
from web_evidence import _fold as span_fold  # noqa: E402

RESEARCH_DIR = "intermediate_files/research"
JSON_DIR = "intermediate_files/json"
REPORTS_DIR = "intermediate_files/pipeline/reports"
PLAN_JSON = "intermediate_files/pipeline/plan.json"

ANNOTATIONS_VERSION = 1
DECISIONS = ("keep", "drop")
IMPORTANCE = ("High", "Medium", "Low")
FORBIDDEN_TAG_PARTS = ("EVIDENCE-", "INCOMPLETE", "METADATA_CLEANED")
_TOP_KEYS = {"version", "domain", "works", "overview"}
_WORK_KEYS = {"key", "decision", "reason", "note", "importance", "tags", "web_span",
              "fill", "basis_sha256"}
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


def verified_rel(n: int) -> str:
    return f"{RESEARCH_DIR}/verified-{n}.json"


def annotations_rel(n: int) -> str:
    return f"{RESEARCH_DIR}/annotations-{n}.json"


def slug_file_rel(n: int) -> str:
    return f"{JSON_DIR}/encyclopedia_entries-domain-{n}.json"


def enrichment_ledger_rel(n: int) -> str:
    return f"{JSON_DIR}/enrichment_ledger-literature-domain-{n}.json"


def cleaning_ledger_rel(n: int) -> str:
    return f"{JSON_DIR}/cleaning_ledger-literature-domain-{n}.json"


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
        return json.loads((Path(workdir) / rel).read_text(encoding="utf-8"))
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
        data = json.loads(p.read_text(encoding="utf-8"))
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


def _overview_errors(overview: dict) -> list[str]:
    """The overview must round-trip through the notes grammar unchanged."""
    errs = []
    for label in research_notes.IN_LABELS:
        errs += text_errors(overview[label], f"overview {label}")
        if "@" in overview[label]:
            errs.append(f"overview {label} contains an `@` (it would end the notes block)")
    if errs:
        return errs
    block = comment_block(domain="x", search_date="x", papers_found="0", search_sources="x",
                          sections=overview)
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
    want = [(lb, overview[lb].strip()) for lb in research_notes.IN_LABELS
            if overview[lb].strip()]
    if notes.sections != want:
        errs.append("the overview cannot be written into the notes block: a line in it "
                    "reads as a label or a rule")
    return errs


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
        errs += text_errors(t, f"{where}: tag {t!r}")
    return errs


def _overview_field_errors(overview) -> list[str]:
    labels = set(research_notes.IN_LABELS)
    if not isinstance(overview, dict) or set(overview) != labels \
            or not all(isinstance(overview[lb], str) for lb in labels):
        return ["overview must hold exactly the labels "
                + ", ".join(research_notes.IN_LABELS) + ", each a string"]
    return _overview_errors(overview)


def _expected_basis(rec: dict) -> set:
    vals = {rec.get("abstract_sha256"), rec.get("capture_sha256")} - {None}
    return vals or {None}


def _str_list(v) -> bool:
    return isinstance(v, list) and all(isinstance(s, str) and s.strip() for s in v)


def fill_errors(fill: dict, where: str) -> list[str]:
    """The fill grammar of a web work's missing fields: keys from
    `_FILL_KEYS`, `title` and `date` non-empty strings, `authors` a non-empty
    list of names, and no text the bib cannot hold. Annotate's check and
    Describe's (`research_describe`) share it."""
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


def validate_annotations(ann, verified) -> list[str]:
    """Every reason Annotate's file does not fit Verify's records, or [].

    Keys equal the verified record keys exactly, each once; `decision` keep or
    drop; a non-empty `reason`; a kept work has a non-empty `note`, an
    `importance`, and `basis_sha256` equal to its record's `abstract_sha256`
    or `capture_sha256` (null when both are null); no unknown keys; no tag
    containing `EVIDENCE-`, `INCOMPLETE` or `METADATA_CLEANED`, or a comma; a
    kept web work has a non-empty `web_span` (and a non-web work none); a
    `fill` only on a web work, of `title` / `date` (strings) and `authors` (a
    list of strings); `overview` holds exactly the five `IN_LABELS`, each a
    string that the notes block carries unchanged; no text the bib cannot
    hold. A fill for a field the metadata has is NOT an error: the bib step
    records the drop `metadata conflict`."""
    if not isinstance(ann, dict):
        return ["the annotations file is not a JSON object"]
    errs: list[str] = []
    unknown = sorted(set(ann) - _TOP_KEYS)
    if unknown:
        errs.append(f"unknown top-level keys: {', '.join(unknown)}")
    if ann.get("version") != ANNOTATIONS_VERSION:
        errs.append(f"version is not {ANNOTATIONS_VERSION}")
    if isinstance(verified, dict) and "domain" in verified and ann.get("domain") != verified["domain"]:
        errs.append(f"domain is not {verified['domain']}")
    records = {r["key"]: r for r in (verified or {}).get("records") or []
               if isinstance(r, dict) and isinstance(r.get("key"), str)}
    works = ann.get("works")
    if not isinstance(works, list):
        errs.append("works is not a list")
        works = []
    seen: set[str] = set()
    for i, w in enumerate(works):
        where = f"works[{i}]"
        if not isinstance(w, dict):
            errs.append(f"{where} is not an object")
            continue
        key = w.get("key")
        if isinstance(key, str):
            where = f"work {key}"
        bad = sorted(set(w) - _WORK_KEYS)
        if bad:
            errs.append(f"{where}: unknown keys: {', '.join(bad)}")
        if not isinstance(key, str) or key not in records:
            errs.append(f"{where}: key {key!r} is not a verified record's key")
            rec = None
        else:
            if key in seen:
                errs.append(f"{where}: listed twice")
            seen.add(key)
            rec = records[key]
        decision = w.get("decision")
        if decision not in DECISIONS:
            errs.append(f"{where}: decision is not keep or drop: {decision!r}")
        if not isinstance(w.get("reason"), str) or not w["reason"].strip():
            errs.append(f"{where}: reason is empty")
        is_web = bool(rec and rec.get("web"))
        errs += _tag_errors(w.get("tags", []), where)
        spans = w.get("web_span", [])
        if not isinstance(spans, list) or not all(isinstance(s, str) and s.strip() for s in spans):
            errs.append(f"{where}: web_span is not a list of non-empty strings")
            spans = []
        if spans and rec is not None and not is_web:
            errs.append(f"{where}: web_span on a work that is not a web work")
        for s in spans:
            if SPAN_DELIM in s:
                errs.append(f"{where}: a web_span contains {SPAN_DELIM!r}")
            errs += text_errors(s, f"{where}: web_span")
        fill = w.get("fill", {})
        if not isinstance(fill, dict):
            errs.append(f"{where}: fill is not an object")
            fill = {}
        if fill and rec is not None and not is_web:
            errs.append(f"{where}: fill on a work that is not a web work")
        errs += fill_errors(fill, where)
        if decision == "keep":
            note = w.get("note")
            if not isinstance(note, str) or not note.strip():
                errs.append(f"{where}: a kept work has no note")
            else:
                errs += text_errors(note, f"{where}: note")
            if w.get("importance") not in IMPORTANCE:
                errs.append(f"{where}: importance is not High, Medium or Low")
            if "basis_sha256" not in w:
                errs.append(f"{where}: a kept work has no basis_sha256")
            elif w["basis_sha256"] is not None and not isinstance(w["basis_sha256"], str):
                errs.append(f"{where}: basis_sha256 is not a string or null")
            elif rec is not None and w["basis_sha256"] not in _expected_basis(rec):
                want = " or ".join(sorted(str(x) for x in _expected_basis(rec)))
                errs.append(f"{where}: basis_sha256 is not its record's ({want})")
            if is_web and not spans:
                errs.append(f"{where}: a kept web work has no web_span")
    for key in records:
        if key not in seen:
            errs.append(f"work {key}: missing (every verified record needs a decision)")
    return errs + _overview_field_errors(ann.get("overview"))


# ------------------------------------------------- annotations v2 (Part 2)

ANNOTATIONS_V2 = 2
_WORK_KEYS_V2 = {"key", "decision", "reason", "relevance", "position", "importance", "tags",
                 "basis_sha256"}
# research_notes' label grammar, the one owner of what reads as a label line
# (an alias, not a copy): `CORE ARGUMENT:`, `RELEVANCE:`, `SEP (2020):`.
_LABEL_LINE = research_notes._LABEL_RE


# The labels code writes into a note (`note_text`). Agent text that holds
# one anywhere would forge a part of the note: the bib folds the note onto
# one line, so a line-start test alone protects nothing.
FORGEABLE_LABELS = ("RELEVANCE:", "POSITION:", "CORE ARGUMENT:")
_DOMAIN_HEADER = re.compile(r"Domain \d+ \(")


def forged_label_errors(text: str) -> list[str]:
    """Why `text` would forge a label of the note, or []: it holds, anywhere
    and case-sensitively, `RELEVANCE:`, `POSITION:`, `CORE ARGUMENT:` or a
    domain header `Domain <digits> (`. The one owner of this rule
    (Annotate's and Describe's checks, and the shared build's backstop)."""
    found = [lb for lb in FORGEABLE_LABELS if lb in text]
    m = _DOMAIN_HEADER.search(text)
    if m:
        found.append(m.group(0))
    if not found:
        return []
    return [f"holds {', '.join(repr(f) for f in found)}, which code writes as a label of "
            f"the note; write it without that text"]


def _label_line_errors(text: str, what: str) -> list[str]:
    """A line (any line break, leading whitespace ignored) that starts with
    ALL-CAPS words and a colon would read as one of the note's labels."""
    for line in text.splitlines():
        m = _LABEL_LINE.match(line.strip())
        if m:
            return [f"{what} has a line that reads as a label ({m.group(1)}:); code writes "
                    f"the labels, so write no line that starts with ALL-CAPS words and a colon"]
    return []


def validate_domain_annotations(ann, slice_) -> list[str]:
    """Every reason Annotate's v2 file does not fit its slice `works-N.json`,
    or [].

    As `validate_annotations`, against the slice's records, with `relevance`
    and `position` (non-empty strings, for a kept work) in place of `note`,
    and no `web_span` or `fill` (Describe writes those). Neither text may
    hold a line that reads as a label: code writes `RELEVANCE:` and
    `POSITION:`."""
    if not isinstance(ann, dict):
        return ["the annotations file is not a JSON object"]
    errs: list[str] = []
    unknown = sorted(set(ann) - _TOP_KEYS)
    if unknown:
        errs.append(f"unknown top-level keys: {', '.join(unknown)}")
    if ann.get("version") != ANNOTATIONS_V2:
        errs.append(f"version is not {ANNOTATIONS_V2}")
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
    for i, w in enumerate(works):
        where = f"works[{i}]"
        if not isinstance(w, dict):
            errs.append(f"{where} is not an object")
            continue
        key = w.get("key")
        if isinstance(key, str):
            where = f"work {key}"
        bad = sorted(set(w) - _WORK_KEYS_V2)
        if bad:
            errs.append(f"{where}: unknown keys: {', '.join(bad)}")
        rec = None
        if not isinstance(key, str) or key not in records:
            errs.append(f"{where}: key {key!r} is not a record key of the works file")
        else:
            if key in seen:
                errs.append(f"{where}: listed twice")
            seen.add(key)
            rec = records[key]
        decision = w.get("decision")
        if decision not in DECISIONS:
            errs.append(f"{where}: decision is not keep or drop: {decision!r}")
        if not isinstance(w.get("reason"), str) or not w["reason"].strip():
            errs.append(f"{where}: reason is empty")
        errs += _tag_errors(w.get("tags", []), where)
        if decision != "keep":
            continue
        for name in ("relevance", "position"):
            text = w.get(name)
            if not isinstance(text, str) or not text.strip():
                errs.append(f"{where}: a kept work has no {name}")
            else:
                errs += text_errors(text, f"{where}: {name}")
                errs += _label_line_errors(text, f"{where}: {name}")
                errs += [f"{where}: {name} {e}" for e in forged_label_errors(text)]
        if w.get("importance") not in IMPORTANCE:
            errs.append(f"{where}: importance is not High, Medium or Low")
        if "basis_sha256" not in w:
            errs.append(f"{where}: a kept work has no basis_sha256")
        elif w["basis_sha256"] is not None and not isinstance(w["basis_sha256"], str):
            errs.append(f"{where}: basis_sha256 is not a string or null")
        elif rec is not None and w["basis_sha256"] not in _expected_basis(rec):
            want = " or ".join(sorted(str(x) for x in _expected_basis(rec)))
            errs.append(f"{where}: basis_sha256 is not its record's ({want})")
    for key in records:
        if key not in seen:
            errs.append(f"work {key}: missing (every record needs a decision)")
    return errs + _overview_field_errors(ann.get("overview"))


# ------------------------------------------------------------------- build


@dataclass
class BuildResult:
    text: str
    final_keys: dict[str, str]          # provisional key -> final key (kept works)
    drops: list[dict]
    captures: dict[str, Path]           # rel output path -> provisional capture file
    raw: dict[str, Path]                # rel output path -> Verify's raw file
    inputs: list[str] = field(default_factory=list)
    kept: list[dict] = field(default_factory=list)   # {key, provisional, basis_sha256, abstract, web}
    # The shared build only: a domain's other local keys of one kept work ->
    # its final key (`final_keys` holds one local key per entry).
    aliases: dict[str, str] = field(default_factory=dict)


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


def _entry_fields(rec: dict, work: dict) -> dict:
    fields = dict(rec.get("fields") or {})
    fields["note"] = work["note"].strip()
    fields["keywords"] = ", ".join([t.strip() for t in work.get("tags") or []]
                                   + [work["importance"]])
    if rec.get("web"):
        fields["web_span"] = f" {SPAN_DELIM} ".join(s.strip() for s in work["web_span"])
    return fields


def _final_key(fields: dict, taken: set[str], salt: str | None) -> str:
    """derive_key within the domain; a web work's with its URL-and-domain
    suffix, re-derived past a suffix that collides case-insensitively."""
    lowered = {k.lower() for k in taken}
    if salt is None:
        return bib_build.derive_key(fields, taken)
    avoid = set(taken)
    while True:
        base = bib_build.derive_key(fields, avoid)
        key = bib_build.suffixed_key(base, salt)
        if key.lower() not in lowered:
            return key
        avoid.add(base)


def _raw_rel(rel, n: int) -> str:
    """A record's raw path, checked to be one of Verify's files for domain n."""
    if not isinstance(rel, str) or "\\" in rel:
        raise BibStepError(f"bad raw path: {rel!r}")
    p = PurePosixPath(rel)
    prefix = PurePosixPath(f"{RESEARCH_DIR}/raw-{n}")
    if p.is_absolute() or ".." in p.parts or p.parent != prefix:
        raise BibStepError(f"raw path outside {prefix}: {rel!r}")
    return p.as_posix()


def build_domain_bib(workdir: Path, n: int, exclude: dict | None = None) -> BuildResult:
    """Domain n's bib text and the files to materialise; writes nothing.
    `exclude`: provisional key -> the validator's errors, for kept works whose
    CLEANED entry failed validation in an earlier pass (the drop
    `cleaned entry fails validation`). Raises BibStepError on inputs it
    cannot build from (annotations that fail `validate_annotations`
    included)."""
    exclude = exclude or {}
    workdir = Path(workdir)
    verified = _read_json(workdir, verified_rel(n))
    ann = _read_json(workdir, annotations_rel(n))
    if not isinstance(verified, dict) or not isinstance(verified.get("records"), list):
        raise BibStepError(f"{verified_rel(n)}: not a verified file")
    errs = validate_annotations(ann, verified)
    if errs:
        raise BibStepError(f"{annotations_rel(n)}: " + "; ".join(errs))
    name = comment_safe(_domain_name(workdir, n))
    date, sources, gaps, report_rels = _find_reports(workdir, n)
    slug_rels = slug_round_rels(workdir, n)
    slug_union(workdir, n)              # every round's slug file must pass check_slugs
    inputs = [verified_rel(n), annotations_rel(n), PLAN_JSON, *report_rels, *slug_rels]
    works = {w["key"]: w for w in ann["works"]}
    taken: set[str] = set()
    entries: list[str] = []
    drops: list[dict] = []
    final_keys: dict[str, str] = {}
    captures: dict[str, Path] = {}
    raw: dict[str, Path] = {}
    kept: list[dict] = []
    for rec in verified["records"]:
        prov = rec["key"]
        work = works[prov]
        base_drop = {"key": prov, "pointers": rec.get("pointers") or []}
        cap_path = None
        if rec.get("web"):
            cap_name = rec["web"].get("capture")
            if not isinstance(cap_name, str) or "/" in cap_name or "\\" in cap_name \
                    or cap_name.startswith("."):
                raise BibStepError(f"record {prov}: bad capture name {cap_name!r}")
            cap_rel = f"{RESEARCH_DIR}/captures-{n}/{cap_name}"
            inputs.append(cap_rel)
            cap_path = workdir / cap_rel
        for src, rel in sorted((rec.get("raw") or {}).items()):
            inputs.append(_raw_rel(rel, n))
        if work["decision"] == "drop":
            drops.append({**base_drop, "stage": "annotate", "reason": work["reason"].strip()})
            continue
        if prov in exclude:
            drops.append({**base_drop, "stage": "clean",
                          "reason": "cleaned entry fails validation",
                          "detail": exclude[prov]})
            continue
        entry_type = rec.get("entry_type") or "misc"
        if cap_path is not None:
            try:
                data = cap_path.read_bytes()
            except OSError as exc:
                raise BibStepError(f"record {prov}: capture unreadable: {exc}") from exc
            if _sha_bytes(data) != rec.get("capture_sha256"):
                raise BibStepError(f"record {prov}: the capture changed after Verify")
            capture = json.loads(data.decode("utf-8"))
            web, why = _web_entry(rec, work, capture)
            if web is None:
                drops.append({**base_drop, "stage": "bib", **why})
                continue
            rec = {**rec, "fields": web}
        fields = _entry_fields(rec, work)
        missing = _missing_required(entry_type, fields)
        if missing:
            drops.append({**base_drop, "stage": "bib",
                          "reason": f"missing required field: {missing[0]}",
                          "missing": missing})
            continue
        salt = f"{rec['web']['url']}|{n}" if rec.get("web") else None
        key = _final_key(fields, taken, salt)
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
        taken.add(key)
        final_keys[prov] = key
        entries.append(text)
        if cap_path is not None:
            captures[capture_out_rel(key)] = cap_path
        for src, rel in sorted((rec.get("raw") or {}).items()):
            if src not in RAW_PREFIX:
                raise BibStepError(f"record {prov}: unknown raw source {src!r}")
            raw[raw_out_rel(n, key, src)] = workdir / _raw_rel(rel, n)
        kept.append({"key": key, "provisional": prov, "basis_sha256": work.get("basis_sha256"),
                     "abstract": rec.get("abstract"),
                     "abstract_sha256": rec.get("abstract_sha256"),
                     "web": bool(rec.get("web")), "importance": work["importance"]})
    counts = {lvl: sum(1 for k in kept if k["importance"] == lvl) for lvl in IMPORTANCE}
    papers = (f"{len(kept)} total (High: {counts['High']}, Medium: {counts['Medium']}, "
              f"Low: {counts['Low']})")
    sections = dict(ann["overview"])
    gap_lines = "\n".join(f"- {g}" for g in gaps)
    own = sections.get("NOTABLE_GAPS", "").strip()
    sections["NOTABLE_GAPS"] = "\n".join(p for p in (own, gap_lines) if p)
    block = comment_block(domain=name, search_date=date or "unknown", papers_found=papers,
                          search_sources=", ".join(sources) or "none", sections=sections)
    text = block + "".join("\n" + e for e in entries)
    seen_inputs: list[str] = []
    for rel in inputs:
        if rel not in seen_inputs:
            seen_inputs.append(rel)
    return BuildResult(text=text, final_keys=final_keys, drops=drops, captures=captures,
                       raw=raw, inputs=seen_inputs, kept=kept)


def bib_inputs(workdir: Path, n: int) -> list[str]:
    """The files `build_domain_bib` reads, listed without building (the
    before-hash of the step's record): the fixed files, and every capture and
    raw file the verified file names."""
    workdir = Path(workdir)
    rels = [verified_rel(n), annotations_rel(n), PLAN_JSON,
            *report_round_rels(workdir, n), *slug_round_rels(workdir, n)]
    try:
        verified = json.loads((workdir / verified_rel(n)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return rels
    for rec in (verified.get("records") if isinstance(verified, dict) else None) or []:
        if not isinstance(rec, dict):
            continue
        web = rec.get("web")
        if isinstance(web, dict) and isinstance(web.get("capture"), str):
            rels.append(f"{RESEARCH_DIR}/captures-{n}/{web['capture']}")
        for _src, rel in sorted((rec.get("raw") or {}).items()) if isinstance(rec.get("raw"), dict) else ():
            if isinstance(rel, str):
                rels.append(rel)
    out: list[str] = []
    for rel in rels:
        if rel not in out:
            out.append(rel)
    return out


# ---------------------------------------------------- shared build (Part 2)
#
# After Merge, a work several domains keep is ONE entry, written with the
# same text into every keeping domain's bib: the review-wide key Merge gave
# it, the merged fields, and one note -- the work part Describe wrote (or a
# fixed part code writes), then each keeping domain's relevance and position.
# `research_describe` and `research_merge` import this module, so both are
# imported inside the functions that use them, never at the top.


def note_text(work_part: str, parts: list[tuple[int, str, dict]]) -> str:
    """The bib note of a work. `parts`: `(domain, domain name, annotation)`
    of every keeping domain, any order. One keeping domain:
    `CORE ARGUMENT: <work part>\\nRELEVANCE: <r>\\nPOSITION: <p>`; several:
    the work part, then `\\n\\nDomain <n> (<name>):\\nRELEVANCE: <r>\\nPOSITION:
    <p>` per domain in ascending order. (The bib writer folds each newline
    run into a space.)"""
    parts = sorted(parts, key=lambda p: p[0])
    if not parts:
        raise ValueError("a note needs at least one keeping domain")
    wp = work_part.strip()

    def rp(a: dict) -> str:
        return f"RELEVANCE: {a['relevance'].strip()}\nPOSITION: {a['position'].strip()}"

    if len(parts) == 1:
        return f"CORE ARGUMENT: {wp}\n{rp(parts[0][2])}"
    return wp + "".join(f"\n\nDomain {m} ({name}):\n{rp(a)}" for m, name, a in parts)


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
            data = json.loads((Path(workdir) / rel).read_text(encoding="utf-8"))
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
    local-key order (ruling R7a: a domain keeps a work when it keeps any of
    its members)."""
    out: dict[int, list[dict]] = {}
    for m, local in sorted((mem["domain"], mem["local"]) for mem in work.get("members") or []):
        if (m, local) in kept:
            out.setdefault(m, []).append(kept[(m, local)])
    return out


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


def _work_part(work: dict, cid: str | None, entry: dict | None) -> tuple[str, dict | None]:
    """(the note's work part, the description used or None)."""
    import research_describe as rd  # noqa: PLC0415

    if cid is None:
        return rd.NO_TEXT_WORK_PART, None
    if entry is None:
        raise BibStepError(f"work {work['key']}: no description in the index for content id "
                           f"{cid} ({rd.index_rel(cid)}); Describe has not described it")
    want = work.get("capture_sha256") if work.get("web") else work.get("abstract_sha256")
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
    """Domain n's bib from Merge's `works.json`, every domain's slice and v2
    annotations, and Describe's index; writes nothing.

    Each work n keeps (any of n's members kept, ruling R7a) is one entry under
    the key Merge gave it, with the merged fields, `keywords` = the union of
    every keeping domain's tags (domain order) and the highest importance any
    gave, and `note_text` of the work part and every keeping domain's
    relevance and position (a domain's first kept member in local-key order).
    The work part is the indexed description, `NO_ARGUMENT_WORK_PART` when
    it abstained, and `NO_TEXT_WORK_PART` when the work needs none
    (`research_describe.needs_description`); a needed description missing
    from the index raises (ruling R7c). A web work's fields, fills and drops
    are `_web_entry`'s, from the pick's capture; its `web_span` is the
    description's, and a web work without usable text gets neither fill nor
    span. Raws and the capture are the pick's, materialised under n's
    cleaner names and the work's key. So every keeping domain writes the
    same entry text and the same drops for a work.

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
        parts = [(m, names.get(m, str(m)), by[m][0]) for m in by]
        for m, _name, a in parts:
            for name in ("relevance", "position"):
                forged = forged_label_errors(a[name])
                if forged:
                    raise BibStepError(f"work {key}: domain {m}'s {name} " + forged[0])
        anns_all = [a for m in by for a in by[m]]
        importance = min((a["importance"] for a in anns_all), key=IMPORTANCE.index)
        tags: list[str] = []
        for a in anns_all:
            for t in a.get("tags") or []:
                if t.strip() not in tags:
                    tags.append(t.strip())
        fields["note"] = note_text(work_part, parts)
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
        kept.append({"key": key, "provisional": rep,
                     "basis_sha256": desc.get("basis_sha256") if desc else None,
                     "abstract": work.get("abstract"),
                     "abstract_sha256": work.get("abstract_sha256"),
                     "web": bool(work.get("web")), "importance": importance})
    counts = {lvl: sum(1 for k in kept if k["importance"] == lvl) for lvl in IMPORTANCE}
    papers = (f"{len(kept)} total (High: {counts['High']}, Medium: {counts['Medium']}, "
              f"Low: {counts['Low']})")
    sections = dict(anns[n]["overview"])
    gap_lines = "\n".join(f"- {g}" for g in gaps)
    own = sections.get("NOTABLE_GAPS", "").strip()
    sections["NOTABLE_GAPS"] = "\n".join(p for p in (own, gap_lines) if p)
    block = comment_block(domain=names[n], search_date=date or "unknown", papers_found=papers,
                          search_sources=", ".join(sources) or "none", sections=sections)
    text = block + "".join("\n" + e for e in entries)
    return BuildResult(text=text, final_keys=final_keys, drops=drops, captures=captures,
                       raw=raw, inputs=inputs, kept=kept, aliases=aliases)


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


# ---------------------------------------------------------- basis changes


def basis_changes(kept: list[dict], ledger_entries: dict, bib_abstracts: dict) -> list[dict]:
    """Kept works whose note basis is not the abstract enrichment attested.

    The note's basis is Verify's abstract (its plain sha256); the ledger holds
    `stamp_evidence.abstract_hash` of the attested text, so Verify's text is
    hashed the same way before comparing. A work whose basis is its capture
    (a web work) is not compared. `bib_abstracts`: final key -> whether the
    final bib entry holds an abstract (a ledger record for an entry without
    one attests nothing)."""
    from stamp_evidence import abstract_hash  # noqa: PLC0415

    out = []
    for k in kept:
        if k["web"]:
            continue
        rec = ledger_entries.get(k["key"]) if isinstance(ledger_entries, dict) else None
        attested = (rec.get("abstract_sha256") if isinstance(rec, dict) else None) \
            if bib_abstracts.get(k["key"]) else None
        basis = k["basis_sha256"]
        if basis is None:
            if attested:
                out.append({"key": k["key"], "reason": "an abstract is attested but the "
                            "note was written without one"})
            continue
        if not attested:
            out.append({"key": k["key"], "reason": "no attested abstract"})
        elif not k.get("abstract") or abstract_hash(k["abstract"]) != attested:
            out.append({"key": k["key"], "reason": "the attested abstract differs from "
                        "the one the note was written from"})
    return out
