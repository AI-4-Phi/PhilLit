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
        tags = w.get("tags", [])
        if not isinstance(tags, list) or not all(isinstance(t, str) and t.strip() for t in tags):
            errs.append(f"{where}: tags is not a list of non-empty strings")
            tags = []
        for t in tags:
            if any(part in t for part in FORBIDDEN_TAG_PARTS):
                errs.append(f"{where}: tag {t!r} names a pipeline marker "
                            f"({', '.join(FORBIDDEN_TAG_PARTS)})")
            if "," in t:
                errs.append(f"{where}: tag {t!r} contains a comma")
            errs += text_errors(t, f"{where}: tag {t!r}")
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
    overview = ann.get("overview")
    labels = set(research_notes.IN_LABELS)
    if not isinstance(overview, dict) or set(overview) != labels \
            or not all(isinstance(overview[lb], str) for lb in labels):
        errs.append("overview must hold exactly the labels "
                    + ", ".join(research_notes.IN_LABELS) + ", each a string")
    else:
        errs += _overview_errors(overview)
    return errs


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
