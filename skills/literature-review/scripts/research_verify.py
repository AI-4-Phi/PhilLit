"""Verify: turn a finder's candidate pointers into verified records (PL-43).

The finder agent writes `intermediate_files/research/candidates-N.json`, a
list of POINTERS: a search output file under `intermediate_files/json/` and
the record's id in it, or for a web work a URL and a `fetch_web.py` capture
under `research/captures-N/`. Verify fetches every record itself and builds
every field with `bib_build`. The accuracy rule: **no bibliographic field
comes from a file in the review folder**; the pointed record is read only for
a HINT (which work to look up), and a web capture's `meta` is the one
exception, for web works only, and only from a capture whose text is the
page's own (`web_evidence.capture_provenance`: a verbatim fetcher, or a
script fetch with a 2xx status); any other is the drop `unverified page
text`.

Per API candidate (the lookup policy):

* Hint: `paperId`, `arxivId` / `arxiv_id`, `openalex_id`, `core_id`, `doi`,
  else `title` + `year` + first-author surname. An integer `record` is an
  index into the top-level `results`; a string is an identifier, searched in
  `results` and then in each result's `citations` / `references` (where
  `s2_citations.py` nests its chained works). In an SEP/IEP fetch output
  (`results[0].bibliography`), `record` is the line's index (or its exact
  `raw` text) and a parsed line (`confidence == "high"`) gives a title hint;
  an unparsed line (every IEP line) is an `insufficient_identity` drop.
* Source record, first that answers: `paperId` or arXiv id -> `s2_record`;
  `openalex_id` -> `openalex_record`; `core_id` -> `core_record`; a DOI ->
  `openalex_record(doi)`, then `s2_record("DOI:"+doi)`; a title ->
  `title_search`. A record fetched by the hint's DOI counts only when its
  title is the hint's and its first author does not disagree
  (`_is_hinted_work`): a database record can carry another work's DOI, whose
  owner is not the pointed work. A `None` (definitive not-found) or a rejected request
  (HTTP 400, `LookupRejected`) moves to the next, and so does an unavailable
  source; nothing found is `no_match` (detail "rejected request (400)" when
  a source rejected it), but only when no source of the chain was
  unavailable: then the candidate stays pending.
* A PhilPapers search title that starts with its authors ("Name, Title" or
  "Name, Name & Name, Title"; `_name_list`) that ends in `no_match` is
  searched again as the Title alone by the first author's surname; a hit of
  that search counts only when one of its authors has one of the Names'
  surnames (sources order authors differently), and its title may differ
  from the Title by small words ("and", "in", "of", ...), a leading chapter
  number or a trailing "(or ...)"/"(and ...)" (`_retry_title_match`). Its
  hits are one work only when they name the same people (`_same_people`).
  The drop's detail names the retry. Residuals: a name-like title part is
  read as an author ("Jane Smith, Moral Luck & Free Will, An Essay" is
  "An Essay" by Smith, Luck and Will; no real case seen), and an exact-title
  hit by a named author outranks a near-title one.
* Title-search hits: only hits whose title equals the hint's under
  `title_key` (or differs by a subtitle) count, and none whose first-author
  surname disagrees with the hint's; they rank by title, then year, then
  first-author surname. The top hits must describe ONE work (same title
  key, no two different years, surnames, DOIs, or ids of one source), else
  the drop `insufficient_identity` "ambiguous title". Among them S2 is
  preferred, then OpenAlex, then CrossRef, then a hit with a DOI.
* CrossRef: `crossref_by_doi` when the fetched record or the hint has a DOI,
  else `crossref_search(title, surname, year)` of the fetched record (never
  `title_search`, which hides a CrossRef outage). `source_only` therefore
  means CrossRef answered and had nothing, or nothing comparable.
* A review notice's DOI (`bib_identity.is_review_notice_doi`: a CHOICE
  notice that S2 attaches to the reviewed book) is no DOI: not the hint's,
  not the source record's (`bib_build.normalize`), and a CrossRef record at
  one or in "Choice Reviews Online", however found, is no CrossRef record. The book is then looked up by
  its title, or kept on its own record.
* Others: `openalex_record(doi)` when the source is not OpenAlex, a DOI is
  known and CrossRef calls the work a @book; it feeds only the reissue rule.
  Best-effort: unavailable, the outcome is decided without it (noted in the
  detail; a `conflict` is then kept with that note), unless that outcome
  would be a drop, which then waits for it.
* `bib_build.identity_outcome` decides; `matched`, `source_only` and
  `conflict` are records (`KEPT_OUTCOMES`), the rest drops. A `conflict` is
  kept on its own record, without CrossRef's fields: built from the source
  record alone, with that record's own DOI unless CrossRef's record at it
  has another title or another first author (`_owns_doi`), never a DOI only the hint or
  CrossRef named, no CrossRef or OpenAlex raw, and grouped by
  title/year/surname (its DOI may be another work's). The run summary lists
  it under "Not confirmed by CrossRef". The insufficiency test runs BEFORE
  CrossRef, so an outage never delays a certain drop.

**An outage never drops a work.** `LookupUnavailable` anywhere in a
candidate's chain, when no source had the work, leaves it unresolved
(status `partial`, the source named in `unavailable`); it is retried on the
next call. Every lookup of a call runs inside
`record_lookup.circuit_breaker()`: a source found unavailable is not asked
again in that call. Resolved candidates are
checkpointed in `research/verify-N.checkpoint.json`, keyed by the sha256 of
the hint and `VERIFY_VERSION`; unresolved ones are not. A checkpointed
result holds the identity DECISION (outcome, detail), not only records:
**bump `VERIFY_VERSION` whenever `bib_build`'s identity rules change.** Candidates that need
no lookup (web works, bad pointers) are re-read every call.

**Keys and files.** Results carry no key. When every candidate is resolved,
the works are assembled in pointer order (broaden rounds first, then the
current file; first-seen pointer wins), grouped by the fetched work's
identity (the built DOI, never one only the hint named, else the source's
id, else title/year/surname), so two pointers to one work share a record. Two
records sharing a DOI whose titles and first authors both disagree
(`bib_build.doi_names_two_works`) are two works and are not grouped, and
neither keeps that disputed DOI, or an abstract found by it, unless CrossRef
matched it, and a work kept through one pointer
takes every pointer to it. A record names its own source (`source`: the
API its source record came from, never a CrossRef or OpenAlex record fetched
to check it), which Merge's `source_id` reads; a web record has none.
Keys are `derive_key` within the domain; a web work's is
`suffixed_key("web", url)`. Raw API records are written as single-record
envelopes (`{"status", "source", "query", "results": [rec], ...}`, the
shape `metadata_cleaner` indexes) under `research/raw-N/`, stale files there
are removed, and only then is `verified-N.json` written. The
pipeline's record comes after both, so a kill at any point leaves no record.

Abstract text (for Annotate's choosing only): the source record's own
abstract when `abstract_usability` accepts it, else
`get_abstract.resolve_abstract` with that screen, else the source's own text.
A resolver outage (`_ABSTRACT_OUTAGES`) leaves the abstract missing and marks
the checkpointed result `abstract_outage`; each later call asks again (an
abstract never holds a domain back), until one retry meets an outage, after
which that call retries no other.
`capture_sha256` is the capture file's sha256 (`pipeline_store.sha256_file`).

**Citation count.** An API record carries `cited_by` and `cited_by_as_of`
(`citation_count`: the largest of S2's `citationCount` and OpenAlex's
`cited_by_count` over the record's raws, no new request) and a web record has
`None` for both. The date is the UTC day the candidate was resolved: it is
stored in the checkpointed result (`looked_up`), so a record not resolved
again keeps its day, and the same checkpoints give the same bytes. Merge
reads both; the annotator never sees them.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
from pathlib import Path, PurePosixPath
from typing import Callable

_HERE = Path(__file__).resolve().parent
_RESEARCH = _HERE.parent.parent / "philosophy-research" / "scripts"
_HOOKS = _HERE.parent.parent.parent / "hooks"
for _p in (str(_HERE), str(_RESEARCH), str(_HOOKS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bib_build  # noqa: E402
import requests  # noqa: E402
import record_lookup  # noqa: E402
from abstract_usability import unusable_reason  # noqa: E402
from bib_identity import (DOI_SHAPE, first_author_surname,  # noqa: E402
                          is_review_notice_doi, normalize_doi, title_key,
                          titles_differ_by_subtitle)
from pipeline_store import loads_json, sha256_file  # noqa: E402
from web_evidence import capture_provenance  # noqa: E402
from record_lookup import LookupRejected, LookupUnavailable  # noqa: E402

VERIFY_VERSION = 21
# Stop starting new candidates this long before `until` (one candidate's
# lookups). The first candidate of a call always runs, so a call that makes
# no progress has met an outage, not a short call.
VERIFY_UNTIL_MARGIN = 20.0

RESEARCH_DIR = "intermediate_files/research"
# The identity outcomes Verify keeps as records; the rest are drops.
KEPT_OUTCOMES = ("matched", "source_only", "conflict")
JSON_DIR = "intermediate_files/json"

_ROUND_RE = re.compile(r"^candidates-(\d+)\.r(\d+)\.json$")
_YEAR4 = re.compile(r"^[0-9]{4}$")

# fetch_web.py capture record keys (build_record_from_response,
# build_stdin_record).
_CAPTURE_KEYS = {"url", "final_url", "retrieved_at", "http_status", "content_type",
                 "provenance", "title", "meta", "text", "fetched_with"}
_META_KEYS = {"title", "authors", "date"}
_SOURCE_PREF = {"s2": 0, "openalex": 1, "core": 2, "crossref": 3}


# The drop of a web work whose capture is not the page's own text
# (web_evidence.capture_provenance).
UNVERIFIED_PAGE_TEXT = "unverified page text"


class VerifyError(Exception):
    """A finder file Verify cannot read: a crash, not a drop."""


# --------------------------------------------------------------------- paths


def candidates_rel(n: int) -> str:
    return f"{RESEARCH_DIR}/candidates-{n}.json"


def verified_rel(n: int) -> str:
    return f"{RESEARCH_DIR}/verified-{n}.json"


def checkpoint_rel(n: int) -> str:
    return f"{RESEARCH_DIR}/verify-{n}.checkpoint.json"


def raw_dir_rel(n: int) -> str:
    return f"{RESEARCH_DIR}/raw-{n}"


def captures_dir_rel(n: int) -> str:
    return f"{RESEARCH_DIR}/captures-{n}"


def round_files(workdir: Path, n: int) -> list[str]:
    """Every candidates file of domain n: the broaden rounds `.r<k>` by k,
    then the current file last."""
    base = Path(workdir) / RESEARCH_DIR
    rounds = []
    if base.is_dir():
        for p in base.iterdir():
            m = _ROUND_RE.match(p.name)
            if m and int(m.group(1)) == n and p.is_file():
                rounds.append((int(m.group(2)), p.name))
    return [f"{RESEARCH_DIR}/{name}" for _, name in sorted(rounds)] + [candidates_rel(n)]


# ---------------------------------------------------------------- small I/O


def _atomic_write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_json(path: Path):
    return loads_json(Path(path).read_text(encoding="utf-8"))


def _sha(obj) -> str:
    text = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _text_sha(text: str | None) -> str | None:
    return hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None


# ----------------------------------------------------------------- pointers


def _json_rel(file) -> str | None:
    """`file` as a clean relative path under intermediate_files/json/, or None."""
    if not isinstance(file, str) or not file or "\\" in file:
        return None
    p = PurePosixPath(file)
    if p.is_absolute() or ".." in p.parts or len(p.parts) < 3:
        return None
    if tuple(p.parts[:2]) != tuple(JSON_DIR.split("/")):
        return None
    return p.as_posix()


def _capture_name(name) -> str | None:
    if not isinstance(name, str) or not name or name in (".", ".."):
        return None
    if "/" in name or "\\" in name or name.startswith("."):
        return None
    return name


def _pointer_key(c) -> str:
    if isinstance(c, dict) and c.get("stage") == "web":
        return _sha(["web", c.get("url"), c.get("capture")])
    if isinstance(c, dict) and "file" in c and "record" in c:
        return _sha(["api", c.get("file"), c.get("record")])
    return _sha(["bad", c])


def load_candidates(workdir: Path, n: int) -> list[tuple[str, object]]:
    """[(pointer key, pointer)] over every round, first-seen pointer kept.
    Raises VerifyError when a candidates file is missing or not the shape."""
    seen: dict[str, object] = {}
    for rel in round_files(workdir, n):
        path = Path(workdir) / rel
        try:
            data = _read_json(path)
        except (OSError, ValueError) as exc:
            raise VerifyError(f"{rel}: {type(exc).__name__}: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("candidates"), list):
            raise VerifyError(f"{rel}: not a candidates file (no candidates list)")
        for c in data["candidates"]:
            seen.setdefault(_pointer_key(c), c)
    return list(seen.items())


def domain_inputs(workdir: Path, n: int) -> list[str]:
    """What a verify-N record binds: every candidates file, every pointed
    search output (existing or not: a recorded-missing file must stay
    missing) and every file in research/captures-N/."""
    workdir = Path(workdir)
    rels = list(round_files(workdir, n))
    pointed: set[str] = set()
    for rel in rels:
        try:
            data = _read_json(workdir / rel)
        except (OSError, ValueError):
            continue
        for c in (data.get("candidates") if isinstance(data, dict) else None) or []:
            if isinstance(c, dict) and c.get("stage") != "web":
                r = _json_rel(c.get("file"))
                if r:
                    pointed.add(r)
    caps = workdir / captures_dir_rel(n)
    captured = sorted(f"{captures_dir_rel(n)}/{p.name}" for p in caps.iterdir()
                      if p.is_file()) if caps.is_dir() else []
    return rels + sorted(pointed) + captured


# --------------------------------------------------------------------- hints


def _year_str(value) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    s = str(value).strip()
    if re.fullmatch(r"[0-9]{4}\.0+", s):
        s = s.split(".")[0]
    return s if _YEAR4.match(s) else None


def _doi(value) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    d = normalize_doi(value.strip())
    return d if DOI_SHAPE.fullmatch(d) else None


def _first_surname(authors) -> str | None:
    if isinstance(authors, str):
        authors = [authors]
    for a in authors or []:
        if isinstance(a, dict):
            if a.get("family"):
                return str(a["family"]).strip() or None
            a = a.get("name")
        if isinstance(a, str) and a.strip():
            return first_author_surname(a.strip(), "") or None
    return None


def _str_id(value) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _hint_from_record(rec: dict) -> dict:
    hint = {
        "paperId": _str_id(rec.get("paperId")),
        "arxiv": _str_id(rec.get("arxivId")) or _str_id(rec.get("arxiv_id")),
        "openalex_id": _str_id(rec.get("openalex_id")),
        "core_id": _str_id(str(rec["core_id"]) if rec.get("core_id") not in (None, "") else None),
        "doi": _doi(rec.get("doi")),
        "title": _str_id(rec.get("title")) if isinstance(rec.get("title"), str) else None,
        "year": _year_str(rec.get("year") if rec.get("year") is not None
                          else rec.get("publication_year")),
        "author": _first_surname(rec.get("authors")),
    }
    return {k: v for k, v in hint.items() if v}


_ID_FIELDS = ("paperId", "openalex_id", "core_id", "arxivId", "arxiv_id", "id", "url")


# s2_citations.py nests the chained works under its one result.
_NESTED_LISTS = ("citations", "references")


def _locate(results: list, ref):
    """The pointed record: a top-level index, or the first record one of
    whose identifiers (or DOI) equals `ref`, searched in the top-level
    results first and then in each result's `citations` and `references`
    lists (an `s2_citations.py` output, whose chained works a finder points
    at by paperId)."""
    if isinstance(ref, bool):
        return None
    if isinstance(ref, int):
        return results[ref] if 0 <= ref < len(results) else None
    if not isinstance(ref, str) or not ref.strip():
        return None
    ref = ref.strip()
    ref_doi = _doi(ref)

    def match(rec) -> bool:
        if not isinstance(rec, dict):
            return False
        for f in _ID_FIELDS:
            v = rec.get(f)
            if v is not None and str(v).strip() == ref:
                return True
        return bool(ref_doi and _doi(rec.get("doi")) == ref_doi)

    for rec in results:
        if match(rec):
            return rec
    for rec in results:
        if not isinstance(rec, dict):
            continue
        for name in _NESTED_LISTS:
            for sub in rec.get(name) or []:
                if match(sub):
                    return sub
    return None


def api_hint(workdir: Path, pointer: dict) -> tuple[dict | None, str | None]:
    """(hint, None), or (None, why) for a pointer that names no work."""
    rel = _json_rel(pointer.get("file"))
    if rel is None:
        return None, f"the pointer's file is not under {JSON_DIR}/: {pointer.get('file')!r}"
    try:
        data = _read_json(Path(workdir) / rel)
    except (OSError, ValueError) as exc:
        return None, f"the pointed file cannot be read: {rel} ({type(exc).__name__})"
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        return None, f"the pointed file has no results list: {rel}"
    ref = pointer.get("record")
    first = results[0] if results and isinstance(results[0], dict) else None
    if first is not None and isinstance(first.get("bibliography"), list):
        bib = first["bibliography"]
        line = None
        if isinstance(ref, int) and not isinstance(ref, bool) and 0 <= ref < len(bib):
            line = bib[ref]
        elif isinstance(ref, str):
            line = next((b for b in bib if isinstance(b, dict) and b.get("raw") == ref), None)
        if not isinstance(line, dict):
            return None, f"the pointed bibliography line is not in {rel}: {ref!r}"
        parsed = line.get("parsed")
        if line.get("confidence") != "high" or not isinstance(parsed, dict) \
                or not isinstance(parsed.get("title"), str) or not parsed["title"].strip():
            return None, f"the bibliography line has no parsed title: {str(line.get('raw'))[:200]!r}"
        hint = {"title": parsed["title"].strip(), "year": _year_str(parsed.get("year")),
                "author": _first_surname(parsed.get("authors"))}
        return {k: v for k, v in hint.items() if v}, None
    rec = _locate(results, ref)
    if not isinstance(rec, dict):
        return None, f"the pointed record is not in {rel}: {ref!r}"
    hint = _hint_from_record(rec)
    if not any(hint.get(k) for k in ("paperId", "arxiv", "openalex_id", "core_id", "doi", "title")):
        return None, "the pointed record names no identifier and no title"
    if data.get("source") == PHILPAPERS_SOURCE:
        # Only a PhilPapers hit gets the "Name, Title" retry (`_fetch_source`).
        hint["philpapers"] = True
    return hint, None


# ------------------------------------------------------------- the lookups


# The search envelope's source of a PhilPapers hit (brave_search.PHILPAPERS_CONFIG).
PHILPAPERS_SOURCE = "philpapers_via_brave"


def _surname_of(norm: dict) -> str:
    return first_author_surname(" and ".join(norm.get("authors") or []),
                                " and ".join(norm.get("editors") or []))


# One surname rule for identity and for title-search hits (an alias).
_same_surname = bib_build._same_surname

_DIGIT = re.compile(r"[0-9]")


_PARTICLES = frozenset({"de", "van", "von", "der", "den", "di", "da", "du", "del",
                        "della", "le", "la"})
_EDS = re.compile(r"\s*\((?:eds?\.?)\)\s*$")


def _is_name(text: str) -> bool:
    """2-4 words, no digit, the first and last capitalized, any between
    capitalized or a surname particle ("Claes H. de Vreese")."""
    words = text.split()
    if not 2 <= len(words) <= 4 or _DIGIT.search(text):
        return False
    return (words[0][0].isupper() and words[-1][0].isupper()
            and all(w[0].isupper() or w in _PARTICLES for w in words))


def _name_list(title: str) -> tuple[str, list[str]] | None:
    """A PhilPapers search title that starts with its authors (measured:
    "Alessandra Tanesini, Intellectual Autonomy and Its Vices"; "Pii Telakivi,
    Tomi Kokkonen, Raul Hakli & Pekka Mäkelä, AI-Extended Moral Agency?"):
    (Title, the authors' names in order), else None. The authors are names
    (`_is_name`) joined by ", ", the last two by " & " (an "(eds.)" after the
    last allowed); without an " & ", one name before the first comma."""
    segs = (title or "").split(", ")
    if len(segs) < 2:
        return None
    for i, seg in enumerate(segs[:-1]):
        if " & " in seg:
            a, _, b = seg.partition(" & ")
            b = _EDS.sub("", b)
            if all(map(_is_name, segs[:i])) and _is_name(a) and _is_name(b):
                rest = ", ".join(segs[i + 1:]).strip()
                names = [n.strip() for n in segs[:i]] + [a.strip(), b.strip()]
                return (rest, names) if rest else None
            break
        if not _is_name(seg):
            break
    name = _EDS.sub("", segs[0])
    rest = ", ".join(segs[1:]).strip()
    if not rest or not _is_name(name):
        return None
    return rest, [name.strip()]


def _name_title(title: str) -> tuple[str, str] | None:
    """(Title, the first author's surname) of a "Name, Title" PhilPapers
    search title (`_name_list`), else None."""
    split = _name_list(title)
    if split is None:
        return None
    surname = first_author_surname(split[1][0], "")
    return (split[0], surname) if surname else None


def _surnames(norm: dict) -> list[str]:
    """Every author's surname, or the editors' when the record has no
    author (an edited volume; as `_surname_of` falls back)."""
    names = norm.get("authors") or norm.get("editors") or []
    # A braced name is an organization, not a person (measured: CrossRef
    # lists "{Philosophy Documentation Center}" beside Luzzi, whom S2 and
    # OpenAlex list alone).
    people = [n for n in names if isinstance(n, str)
              and not (n.strip().startswith("{") and n.strip().endswith("}"))]
    out = [first_author_surname(n, "") for n in people]
    return [s for s in out if s]


def _matched(xs: list[str], ys: list[str]) -> int:
    """How many of `xs` pair off with distinct members of `ys` under
    `_same_surname` (two Lees in one list need two Lees in the other)."""
    free = list(ys)
    n = 0
    for x in xs:
        for i, y in enumerate(free):
            if _same_surname(x, y):
                del free[i]
                n += 1
                break
    return n


def _shared_names(norm: dict, surnames) -> int:
    """How many of `surnames` are among the record's authors (`_surnames`),
    each matched to a different author. PhilPapers can list the authors in
    another order than the record (measured: Matheson & Joly Chock, Joly
    Chock first in OpenAlex) or a name reversed ("Carel Havi" for Havi
    Carel, whose co-author Kidd the record shares)."""
    return _matched(list(surnames), _surnames(norm))


def _shares_author(norm: dict, surnames) -> bool:
    return _shared_names(norm, surnames) > 0


def _people(norm: dict) -> list[str]:
    """The record's people as full names: its authors, or its editors when
    it has none, braced names (organizations) left out (as `_surnames`)."""
    names = norm.get("authors") or norm.get("editors") or []
    return [n for n in names if isinstance(n, str) and n.strip()
            and not (n.strip().startswith("{") and n.strip().endswith("}"))]


def _same_people(na: dict, nb: dict) -> bool:
    """Do two records of one title (equal under `title_key`, as `_one_work`
    checks first) name the same people, in any order? As many people on
    each, paired one to one (`bib_build.same_roster`: compound surnames
    folded where the given names agree; PL-80)."""
    return bib_build.same_roster(_people(na), _people(nb))


def _source_id(source: str, raw: dict) -> str | None:
    field = {"s2": "paperId", "openalex": "openalex_id", "core": "core_id"}.get(source)
    if field is None:
        return None
    v = raw.get(field)
    return str(v).strip() if v not in (None, "") else None


# Words that name a body, never a person (dropping a real co-author from a
# roster would join two works): bib_build's set, an alias, not a copy.
_INSTITUTION_WORDS = bib_build.INSTITUTION_WORDS


def _humans(norm: dict) -> list[str]:
    """`_people` without names of three or more words that carry an
    institution word ("Southwestern Philosophical Society"): OpenAlex lists
    such a body as a co-author."""
    def body(p: str) -> bool:
        words = re.findall(r"[a-z]+", p.lower())
        return len(words) >= 3 and bool(_INSTITUTION_WORDS & set(words))
    return [p for p in _people(norm) if not body(p)]


def _one_work(a: tuple, b: tuple, any_author: bool = False) -> bool:
    """Do two title-search hits describe one work? With `any_author` (the
    "Name, Title" retry), the records must name the same people, in any
    order (`_same_people`), instead of sharing a first author. Two hits that
    carry one DOI may differ in year, and in the retry by institution
    co-authors, when two sources report it; two DOIs are two works."""
    (sa, ra, na), (sb, rb, nb) = a, b
    if title_key(na.get("title") or "") != title_key(nb.get("title") or ""):
        return False
    da, db = (na.get("doi") or "").lower(), (nb.get("doi") or "").lower()
    if da and db and da != db:
        return False
    # One DOI from two sources forgives what the sources measurably disagree
    # on for one work: the year (online-first against print: CrossRef dated
    # Elling's paper 2022, S2 and OpenAlex 2021; Kidd et al. 2025 against
    # 2022) and, in the retry, an institution listed as a co-author (OpenAlex
    # adds "Southwestern Philosophical Society" to McWilliams's roster). It
    # forgives nothing else: a provider can copy a book's DOI onto its
    # chapter or a target's onto a reply, so the human roster, the first
    # author's surname and the same-source id still bind. Accepted residual,
    # since a year cap loses real works: a same-title work of another year
    # whose first author has the same surname (given names and co-authors
    # unchecked outside the retry) and which one provider gives this work's
    # DOI passes: a book's chapter, a review or a symposium precis indexed
    # under the book's exact title.
    same_doi = bool(da) and da == db and sa != sb
    if na.get("year") and nb.get("year") and na["year"] != nb["year"] and not same_doi:
        return False
    if any_author:
        # The retry's hits are one work only when they name the same people
        # (in any order), whether or not their first authors agree: a solo
        # paper and a co-authored one of one title are two works.
        if not _same_people(na, nb) and not (
                same_doi and _humans(na)
                and bib_build.same_roster(_humans(na), _humans(nb))):
            return False
    else:
        su_a, su_b = _surname_of(na), _surname_of(nb)
        if (su_a and su_b and not _same_surname(su_a, su_b)
                and not bib_build.authors_agree_same_title(na, nb)):
            return False
    if sa == sb:
        ia, ib = _source_id(sa, ra), _source_id(sb, rb)
        if ia != ib or ia is None:
            return False
    return True


# Small words a PhilPapers search title adds, drops or swaps against the
# record (measured, run 3: "Filter bubbles, Echo Chambers, and Online
# Communities" for "Filter bubbles, echo chambers, online communities";
# "Authenticity in" for "Authenticity and").
_SMALL_WORDS = frozenset({"a", "an", "the", "and", "or", "in", "of", "on", "for",
                          "to", "with", "by", "at", "from"})


def _near_title_key(title: str) -> tuple:
    return tuple(w for w in title_key(title).split() if w not in _SMALL_WORDS)


# A record title's extras that a PhilPapers search title lacks (measured,
# phillit-service run 8aee228e74da405c): a chapter number ("14 On Silence:
# Student Refrainment from Speech") and a trailing parenthetical
# ("Testimonial Injustice Without Credibility Deficit (or Excess)").
# A chapter number has one or two digits: "2019 Presidential Address" keeps
# its year. A trailing parenthetical is dropped only when it continues the
# title ("(or Excess)", "(and Its Limits)"); one that names another genre,
# part or version ("(Correction)", "(Book Review)", "(Part II)") marks
# another work by the same people and stays.
_LEADING_NUMBER = re.compile(r"^\d{1,2}\s+(?=\S)")
_TRAILING_PAREN = re.compile(r"\s*\(((?:or|and)\s[^()]*)\)\s*$", re.IGNORECASE)


def _drop_paren(title: str) -> str:
    m = _TRAILING_PAREN.search(title)
    return title[:m.start()] if m else title


def _retry_title_match(record_title: str, want: str) -> bool:
    """The retry's near match: the titles agree once small words are dropped
    (`_near_title_key`), after the record title loses a leading chapter
    number, a trailing parenthetical, or both."""
    w = _near_title_key(want)
    if not w:
        return False
    plain = _LEADING_NUMBER.sub("", record_title)
    forms = (record_title, plain, _drop_paren(record_title), _drop_paren(plain))
    return any(_near_title_key(f) == w for f in forms)


def choose_hit(hits: list, hint: dict, near: bool = False):
    """(source, record) of the one work the hits name, or (None, (outcome,
    detail)). With `near`, a title that equals the wanted one once small
    words are dropped (`_retry_title_match`) also counts, ranked below an exact
    or subtitle match; only the "Name, Title" retry asks for it. Its hint
    carries `names`, the surnames of the PhilPapers authors: a hit then needs
    one author among them (`_shares_author`), not the first author, and two
    hits whose first authors differ can still be one work."""
    want = hint.get("title") or ""
    scored = []
    for source, rec in hits:
        if source not in _SOURCE_PREF or not isinstance(rec, dict):
            continue
        norm = bib_build.normalize(source, rec)
        t = norm.get("title") or ""
        if not title_key(t):
            continue
        if title_key(t) == title_key(want):
            t_rank = 2
        elif titles_differ_by_subtitle(want, t):
            t_rank = 1
        elif near and _retry_title_match(t, want):
            t_rank = 0
        else:
            continue
        y_rank = int(bool(hint.get("year")) and norm.get("year") == hint.get("year"))
        sur = _surname_of(norm)
        if near and hint.get("names"):
            shared = _shared_names(norm, hint["names"])
            if not shared:
                continue
            # A hit that names more of the PhilPapers authors ranks higher.
            scored.append(((t_rank, y_rank, shared), (source, rec, norm)))
            continue
        if _latin(hint.get("author")) and _latin(sur) and not _same_surname(sur, hint["author"]):
            # Another author's work of the same title: a sole exact-title hit
            # by Nagel must not stand in for Williams's (names in two scripts
            # cannot be compared, `_latin`). The year only ranks: a pointer's
            # year can be a reprint's.
            continue
        s_rank = int(bool(hint.get("author")) and bool(sur) and _same_surname(sur, hint["author"]))
        scored.append(((t_rank, y_rank, s_rank), (source, rec, norm)))
    if not scored:
        return None, ("no_match", f"no title-search hit has the title {want!r}")
    best = max(s for s, _ in scored)
    top = [h for s, h in scored if s == best]
    for i in range(len(top)):
        for j in range(i + 1, len(top)):
            if not _one_work(top[i], top[j], any_author=near and bool(hint.get("names"))):
                return None, ("insufficient_identity",
                              f"ambiguous title: {len(top)} hits for {want!r} "
                              "describe different works")
    top.sort(key=lambda h: (_SOURCE_PREF[h[0]], 0 if h[2].get("doi") else 1))
    return (top[0][0], top[0][1]), None


def _fetch_source(hint: dict, L) -> tuple[str | None, dict | None, tuple | None]:
    """(source, record, None) or (None, None, (outcome, detail)).

    Each source of the chain is asked in turn; one that is unavailable is
    passed over for the next, so one source's outage (an exhausted OpenAlex
    budget) never holds back a work another source has. When no source has
    the work and any was unavailable, the first outage is raised: "no such
    work" from the sources that answered proves nothing while one was down.
    A rejected request (HTTP 400) counts as that source's "not found"."""
    chain: list[tuple[str, Callable[[], dict | None]]] = []
    if hint.get("paperId"):
        chain.append(("s2", lambda: L.s2_record(hint["paperId"])))
    if hint.get("arxiv"):
        chain.append(("s2", lambda: L.s2_record("ARXIV:" + hint["arxiv"])))
    if hint.get("openalex_id"):
        chain.append(("openalex", lambda: L.openalex_record(hint["openalex_id"])))
    if hint.get("core_id"):
        chain.append(("core", lambda: L.core_record(hint["core_id"])))
    if hint.get("doi"):
        chain.append(("openalex", lambda: L.openalex_record(hint["doi"])))
        chain.append(("s2", lambda: L.s2_record("DOI:" + hint["doi"])))
    # A record fetched by the source's own id is the pointed work. One fetched
    # by the hint's DOI is that DOI's owner, which a database record can name
    # wrongly (S2's Chen 2026 carrying Jiang 2025's DOI): it counts only when
    # its title is the hint's; otherwise the title search decides.
    by_doi = len(chain) - (2 if hint.get("doi") else 0)
    down: list[LookupUnavailable] = []
    rejected: list[LookupRejected] = []
    for i, (source, ask) in enumerate(chain):
        try:
            rec = ask()
        except LookupUnavailable as exc:
            down.append(exc)
            continue
        except LookupRejected as exc:
            rejected.append(exc)
            continue
        if isinstance(rec, dict) and rec:
            if i >= by_doi and not _is_hinted_work(hint, bib_build.normalize(source, rec)):
                continue
            return source, rec, None
    if hint.get("title"):
        skipped: list = []
        hits = L.title_search(hint["title"], hint.get("year"), hint.get("author"),
                              skipped=skipped, rejected=rejected)
        chosen, why = choose_hit(hits or [], hint)
        if chosen is not None:
            return chosen[0], chosen[1], None
        split = (_name_list(hint["title"])
                 if why[0] == "no_match" and hint.get("philpapers") else None)
        names = [s for s in (first_author_surname(n, "") for n in split[1]) if s] \
            if split is not None else []
        if names and not (down or skipped):
            # "Name, Title": the title alone, searched by the first Name's
            # surname. A hit counts only when one of its authors has one of
            # the Names' surnames.
            alt = {**hint, "title": split[0], "author": names[0], "names": names}
            hits = L.title_search(alt["title"], alt.get("year"), alt["author"],
                                  skipped=skipped, rejected=rejected)
            hits = [(src, rec) for src, rec in hits or [] if isinstance(rec, dict)
                    and src in _SOURCE_PREF
                    and _shares_author(bib_build.normalize(src, rec), names)]
            # (choose_hit checks the shared author again, for a direct caller.)
            chosen, alt_why = choose_hit(hits, alt, near=True)
            if chosen is not None:
                return chosen[0], chosen[1], None
            if alt_why[0] != "no_match":
                why = (alt_why[0], f"{alt_why[1]} (retried {split[0]!r} by "
                                   f"{', '.join(names)})")
            else:
                why = (why[0], f"{why[1]}; retried {split[0]!r} by "
                               f"{', '.join(names)}: no hit with that title and author")
        if down or skipped:
            # "No such work" or "ambiguous" from the sources that answered
            # proves nothing while one source was down: an unreachable API is
            # never an identity outcome.
            raise (down or skipped)[0]
        if rejected and why[0] == "no_match":
            return None, None, ("no_match", record_lookup.REJECTED_DETAIL)
        return None, None, why
    if down:
        raise down[0]
    if rejected:
        return None, None, ("no_match", record_lookup.REJECTED_DETAIL)
    ids = ", ".join(f"{k} {hint[k]}" for k in ("paperId", "arxiv", "openalex_id", "core_id", "doi")
                    if hint.get(k))
    return None, None, ("no_match", f"no source has the work ({ids})")


def _identity(source: str, raw: dict, norm: dict, doi: str | None,
              outcome: str | None = None) -> str:
    """A fetched work's grouping key: its DOI, else the source's id, else
    title/year/surname. A kept `conflict` takes the last always: its DOI
    may be another work's, and two sources' records of it share no id."""
    if outcome == "conflict":
        return "work:" + "|".join([title_key(norm.get("title") or ""), norm.get("year") or "",
                                   title_key(_surname_of(norm))])
    if doi:
        return "doi:" + doi.lower()
    sid = _source_id(source, raw)
    if sid:
        return f"{source}:{sid}"
    return "work:" + "|".join([title_key(norm.get("title") or ""), norm.get("year") or "",
                               title_key(_surname_of(norm))])


def _default_resolve_abstract(*, doi, s2_id, title, author, year, accept):
    import get_abstract  # noqa: PLC0415 - network module, loaded only when used

    return get_abstract.resolve_abstract(
        doi=doi, s2_id=s2_id, title=title, author=author,
        year=int(year) if year else None,
        s2_api_key=os.environ.get("S2_API_KEY") or None,
        openalex_email=os.environ.get("OPENALEX_EMAIL") or None,
        core_api_key=os.environ.get("CORE_API_KEY") or None,
        accept=accept)


# The failures of an abstract lookup that mean "could not ask", not "none".
_ABSTRACT_OUTAGES = (LookupUnavailable, requests.exceptions.RequestException,
                     OSError, TimeoutError)


def _abstract(source: str, raw: dict, fields: dict, doi, L) -> tuple[str | None, str | None, bool]:
    """(text, where from, outage) for Annotate's choosing; never a drop.
    A LaTeX diacritic escape in the text is decoded to its letter
    (`bib_build.decode_latex_escapes`, PL-89): the bib step's validation
    refuses one, and the barrier's comparison decodes the live text too.
    `outage`: the resolver could not be asked; the text is then missing for
    now and a later call asks again. A text with unbalanced braces is never
    kept: no bib field can hold it (`bib_build.entry_text` refuses it), and
    Merge renders every record."""
    own = raw.get("abstract") if isinstance(raw.get("abstract"), str) else None
    own = own.strip() if own and own.strip() and bib_build._balanced(own) else None
    own = bib_build.decode_latex_escapes(own) if own else None
    if own and unusable_reason(own, fields) is None:
        return own, source, False
    resolve = getattr(L, "resolve_abstract", None) or _default_resolve_abstract
    try:
        text, where = resolve(doi=doi, s2_id=raw.get("paperId") if source == "s2" else None,
                              title=fields.get("title"),
                              author=first_author_surname(fields.get("author") or "",
                                                          fields.get("editor") or "") or None,
                              year=fields.get("year"),
                              accept=lambda t: bib_build._balanced(t)
                              and unusable_reason(t, fields) is None)
    except _ABSTRACT_OUTAGES:
        return None, None, True
    if isinstance(text, str) and text.strip() and bib_build._balanced(text):
        return bib_build.decode_latex_escapes(text.strip()), where, False
    return (own, source, False) if own else (None, None, False)


def citation_count(raws: dict) -> int | None:
    """The largest citation count in a record's raws (S2 `citationCount`,
    OpenAlex `cited_by_count`), or None when none is an int >= 0."""
    counts = []
    for field, raw in (("citationCount", raws.get("s2")),
                       ("cited_by_count", raws.get("openalex"))):
        value = raw.get(field) if isinstance(raw, dict) else None
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            counts.append(value)
    return max(counts) if counts else None


def _utc_today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def resolve_candidate(hint: dict, L) -> dict:
    """The checkpointable result of one hint. Raises LookupUnavailable.

    A kept `conflict` keeps its source record's own DOI only when CrossRef's
    record at that DOI has the same title and no other first author
    (`_owns_doi`): such a conflict (a year) names the same paper, so a PDF or
    an abstract found by that DOI is its own. Another title or another first
    author there means the DOI may name another work, and it is removed. Residual: a source record
    whose title is garbled loses its DOI, and with it the DOI-corroborated
    abstract tier."""
    if is_review_notice_doi(hint.get("doi")):
        # A review notice's DOI would fetch the notice, not the work.
        hint = {k: v for k, v in hint.items() if k != "doi"}
    source, raw, why = _fetch_source(hint, L)
    if source is None:
        return {"kind": "drop", "outcome": why[0], "detail": why[1],
                "identity": "hint:" + _sha(hint)}
    src = bib_build.normalize(source, raw)
    outcome, detail = bib_build.identity_outcome(src, None)
    doi = src.get("doi") or hint.get("doi")
    if outcome == "insufficient_identity":
        return {"kind": "drop", "outcome": outcome, "detail": detail,
                "identity": _identity(source, raw, src, doi)}
    try:
        if doi:
            cr_raw = L.crossref_by_doi(doi)
        else:
            cr_raw = L.crossref_search(src["title"], _surname_of(src) or None, src.get("year"))
    except LookupRejected:
        cr_raw = None           # a rejected request is CrossRef's "not found"
    if isinstance(cr_raw, dict) and (is_review_notice_doi(cr_raw.get("doi"))
                                     or _REVIEW_NOTICE_VENUE == title_key(
                                         str(cr_raw.get("container_title") or ""))):
        cr_raw = None           # a review notice of the work, never the work
    cr = bib_build.normalize("crossref", cr_raw) if isinstance(cr_raw, dict) and cr_raw else None
    # A DOI learned only from CrossRef's title search names the work only
    # if CrossRef matches: the OpenAlex record fetched by it is kept then only.
    # The OpenAlex record feeds only the reissue rule, which reads it only
    # when CrossRef calls the work a @book: it is asked for then only, and
    # best-effort (an exhausted OpenAlex budget must not hold Research back).
    others_doi = doi or (cr or {}).get("doi")
    oa_raw = None
    others_down: LookupUnavailable | None = None
    if source != "openalex" and others_doi and cr is not None and cr.get("bibtex_type") == "book":
        try:
            oa_raw = L.openalex_record(others_doi)
        except LookupUnavailable as exc:
            others_down = exc
        except LookupRejected:
            oa_raw = None
    others = [bib_build.normalize("openalex", oa_raw)] if isinstance(oa_raw, dict) and oa_raw else []
    outcome, detail = bib_build.identity_outcome(src, cr, others)
    if outcome not in KEPT_OUTCOMES:
        if others_down is not None:
            # Without OpenAlex the reissue rule could not be attested: the
            # drop might be the outage's, and an outage is never a drop.
            raise others_down
        return {"kind": "drop", "outcome": outcome, "detail": detail,
                "identity": _identity(source, raw, src, doi)}
    if others_down is not None:
        detail = (f"{detail}; OpenAlex unavailable ({others_down.detail}): "
                  "the reissue year was not checked against it")
    matched = outcome == "matched"
    conflict = outcome == "conflict"
    raws = {source: raw}
    if matched:
        raws["crossref"] = cr_raw
    if oa_raw is not None and others and not conflict and (matched or doi):
        # A conflict takes nothing fetched by a DOI it does not own.
        raws["openalex"] = oa_raw
    res = {"kind": "record", "outcome": outcome, "detail": detail, "source": source,
           "raws": raws}
    if conflict and src.get("doi") and doi == src["doi"] and cr is not None \
            and not _owns_doi(src, cr):
        # CrossRef's record for the source's own DOI (asked by it, whatever
        # DOI string it returns: an alias resolves to its canonical DOI) is
        # another title, or the same title by another first author (a generic
        # "Introduction"): that DOI may name another work (`_built`).
        res["doi_names_another_work"] = True
        res["detail"] = f"{detail}; the source's DOI {src['doi']} is not kept"
    _type, fields, _origin = _built(res)
    # A conflict's DOI is only its source record's own (`_built`).
    # A DOI only the hint named drives nothing: `_built` left it out, and by it
    # another work's abstract could be found.
    id_doi = (cr.get("doi") if matched else None) or fields.get("doi")
    text, where, outage = _abstract(source, raw, fields, id_doi, L)
    return {**res, "abstract": text, "abstract_source": where,
            "abstract_outage": outage,
            "identity": _identity(source, raw, src, id_doi, outcome)}


# CHOICE's notices sit in this container, whatever DOI spelling reached us.
_REVIEW_NOTICE_VENUE = title_key("Choice Reviews Online")


def _is_hinted_work(hint: dict, norm: dict) -> bool:
    """Is a record fetched by the hint's DOI the hinted work? Its title must
    be the hint's (`_near_title`) and its first author must not disagree
    (a generic "Introduction" by another author is another work)."""
    if hint.get("title") and not _near_title(hint["title"], norm.get("title") or ""):
        return False
    sur = _surname_of(norm)
    return not (_latin(hint.get("author")) and _latin(sur)
                and not _same_surname(sur, hint["author"]))


def _owns_doi(src: dict, cr: dict) -> bool:
    """Does a conflict's source record own the DOI CrossRef answered for?
    Only when the titles agree (`_same_title`) and the first-author surnames
    do not disagree: then only the year differs (online-first, a typo).
    Another first author under one title may be another work, whose
    abstract or PDF the DOI would fetch. Surnames in two scripts ("Deng",
    "邓", measured) cannot be compared and do not disagree. With titles
    equal under `title_key`, authors also agree under
    `bib_build.authors_agree_same_title` (a compound surname, the same
    people in another order; PL-80)."""
    t_s, t_c = src.get("title") or "", cr.get("title") or ""
    if not _same_title(t_s, t_c):
        return False
    a, b = _surname_of(src), _surname_of(cr)
    if not (_latin(a) and _latin(b)):
        return True
    if title_key(t_s) != title_key(t_c):
        return _same_surname(a, b)
    return _same_surname(a, b) or bib_build.authors_agree_same_title(src, cr)


def _latin(name: str | None) -> bool:
    """Is every letter of a name Latin ("J. 邓" is not)? Diacritics and
    Latin letters NFKD does not split (ø, ł, ß) count as Latin."""
    letters = [c for c in name or "" if c.isalpha()]
    return bool(letters) and all("LATIN" in unicodedata.name(c, "") for c in letters)


def _near_title(a: str, b: str) -> bool:
    """`_same_title`, or equal once small words are dropped."""
    return _same_title(a, b) or (bool(_near_title_key(a)) and _near_title_key(a) == _near_title_key(b))


def _same_title(a: str, b: str) -> bool:
    return bool(title_key(a)) and (title_key(a) == title_key(b)
                                   or titles_differ_by_subtitle(a, b))


def _built(res: dict) -> tuple[str, dict, dict]:
    """build_fields of a record result. A `conflict` is built from its
    source record alone, with none of CrossRef's fields: its own DOI, if it
    has one, unless CrossRef's record at that DOI has another title or first author
    (`doi_names_another_work`); never a DOI only the hint or CrossRef named."""
    source = res["source"]
    src = bib_build.normalize(source, res["raws"][source])
    cr_raw = res["raws"].get("crossref")
    cr = bib_build.normalize("crossref", cr_raw) if cr_raw else None
    oa_raw = res["raws"].get("openalex") if source != "openalex" else None
    others = [bib_build.normalize("openalex", oa_raw)] if oa_raw else []
    if res.get("outcome") == "conflict":
        entry_type, fields, origin = bib_build.build_fields(src, None, [])
        if res.get("doi_names_another_work"):
            fields = {k: v for k, v in fields.items() if k != "doi"}
            origin = {k: v for k, v in origin.items() if k != "doi"}
        return entry_type, fields, origin
    return bib_build.build_fields(src, cr, others)


def retry_abstract(res: dict, L) -> dict:
    """A record result whose abstract lookup met an outage, asked again."""
    _type, fields, _origin = _built(res)
    raw = res["raws"][res["source"]]
    text, where, outage = _abstract(res["source"], raw, fields, fields.get("doi"), L)
    return {**res, "abstract": text, "abstract_source": where, "abstract_outage": outage}


# ---------------------------------------------------------------------- web


def check_capture_schema(capture, url: str | None = None) -> list[str]:
    """Why `capture` is not a `fetch_web.py` capture record of `url`, or []."""
    if not isinstance(capture, dict):
        return ["not a JSON object"]
    errs = []
    if capture.get("error"):
        errs.append(f"records a fetch error: {capture.get('error')}")
    unknown = sorted(set(capture) - _CAPTURE_KEYS - {"error"})
    if unknown:
        errs.append(f"unknown keys: {', '.join(unknown)}")

    def want(key, ok, what):
        if key not in capture or not ok(capture[key]):
            errs.append(f"{key} is not {what}")

    is_str = lambda v: isinstance(v, str)  # noqa: E731
    str_or_none = lambda v: v is None or isinstance(v, str)  # noqa: E731
    want("url", lambda v: is_str(v) and v.strip(), "a URL")
    want("final_url", is_str, "a string")
    want("retrieved_at", is_str, "a string")
    want("content_type", str_or_none, "a string or null")
    want("title", str_or_none, "a string or null")
    want("text", is_str, "a string")
    prov = capture.get("provenance")
    if prov not in ("script", "agent"):
        errs.append(f"provenance is not script or agent: {prov!r}")
    status = capture.get("http_status")
    if prov == "script":
        if not (isinstance(status, int) and not isinstance(status, bool)):
            errs.append("http_status is not an integer")
        if "meta" not in capture:
            errs.append("a script capture has no meta")
    elif "http_status" not in capture or status is not None:
        errs.append("an agent capture's http_status is not null")
    if "fetched_with" in capture and not is_str(capture["fetched_with"]):
        errs.append("fetched_with is not a string")
    if "meta" in capture:
        meta = capture["meta"]
        if not isinstance(meta, dict) or set(meta) != _META_KEYS:
            errs.append("meta is not {title, authors, date}")
        else:
            if not str_or_none(meta["title"]) or not str_or_none(meta["date"]):
                errs.append("meta title or date is not a string or null")
            if not isinstance(meta["authors"], list) or not all(is_str(a) for a in meta["authors"]):
                errs.append("meta authors is not a list of strings")
    if url is not None and capture.get("url") != url:
        errs.append(f"url {capture.get('url')!r} is not the candidate's {url!r}")
    return errs


def _web_result(workdir: Path, n: int, pointer: dict) -> dict:
    url = pointer.get("url")
    name = _capture_name(pointer.get("capture"))
    ident = "url:" + str(url)
    if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
        return {"kind": "drop", "outcome": "insufficient_identity",
                "detail": f"the web candidate has no http(s) URL: {url!r}", "identity": ident}
    if name is None:
        return {"kind": "drop", "outcome": "insufficient_identity",
                "detail": f"the capture is not a file name: {pointer.get('capture')!r}",
                "identity": ident}
    rel = f"{captures_dir_rel(n)}/{name}"
    path = Path(workdir) / rel
    try:
        capture = _read_json(path)
    except (OSError, ValueError) as exc:
        return {"kind": "drop", "outcome": "insufficient_identity",
                "detail": f"not a fetch_web capture: {rel} cannot be read ({type(exc).__name__})",
                "identity": ident}
    if isinstance(capture, dict) and capture.get("error"):
        return {"kind": "drop", "outcome": "insufficient_identity",
                "detail": f"not a fetch_web capture: it records a fetch error "
                          f"({capture.get('error')})",
                "identity": ident}
    errs = check_capture_schema(capture, url)
    if errs:
        return {"kind": "drop", "outcome": "insufficient_identity",
                "detail": "not a fetch_web capture: " + "; ".join(errs), "identity": ident}
    problem = capture_provenance(capture)
    if problem is not None:
        # Not the page's own words (a summarising fetcher, an error page):
        # nothing of it, the meta or a later fill, may describe the work.
        return {"kind": "drop", "outcome": UNVERIFIED_PAGE_TEXT, "detail": problem[1],
                "identity": ident}
    meta = capture.get("meta") or {"title": None, "authors": [], "date": None}
    return {"kind": "web", "url": url, "capture": name, "meta": meta,
            "capture_sha256": sha256_file(path), "identity": ident}


# ----------------------------------------------------------------- the domain


def _local_result(workdir: Path, n: int, pointer) -> tuple[dict | None, dict | None]:
    """(final result, None) for a candidate that needs no lookup, else
    (None, hint)."""
    if isinstance(pointer, dict) and pointer.get("stage") == "web":
        return _web_result(workdir, n, pointer), None
    if not isinstance(pointer, dict) or not isinstance(pointer.get("file"), str) \
            or "record" not in pointer:
        return {"kind": "drop", "outcome": "insufficient_identity",
                "detail": "malformed candidate (needs file and record, or stage web)",
                "identity": "bad:" + _sha(pointer)}, None
    hint, why = api_hint(workdir, pointer)
    if hint is None:
        return {"kind": "drop", "outcome": "insufficient_identity", "detail": why,
                "identity": "ptr:" + _pointer_key(pointer)}, None
    return None, hint


def _load_checkpoint(workdir: Path, n: int) -> dict:
    try:
        data = _read_json(Path(workdir) / checkpoint_rel(n))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("verify_version") != VERIFY_VERSION \
            or not isinstance(data.get("results"), dict):
        return {}
    return data["results"]


def _save_checkpoint(workdir: Path, n: int, results: dict) -> None:
    _atomic_write_json(Path(workdir) / checkpoint_rel(n),
                       {"verify_version": VERIFY_VERSION, "domain": n, "results": results})


def _envelope(source: str, query, rec: dict) -> dict:
    return {"status": "success", "source": source, "query": query, "results": [rec],
            "count": 1, "errors": []}


def _title_surname(res: dict) -> tuple[str, str]:
    _type, fields, _origin = _built(res)
    return (fields.get("title") or "",
            first_author_surname(fields.get("author") or "", fields.get("editor") or "") or "")


def assemble(workdir: Path, n: int, pointers: list, results: dict) -> tuple[dict, dict]:
    """(verified file object, {raw rel path: envelope}) from every result."""
    groups: dict[str, list] = {}
    order: list[str] = []
    # Two works can share a DOI (a database record carrying another work's):
    # a DOI's records split into subgroups, a record joining the first whose
    # members it names no second work with (`doi_names_two_works`). A DOI
    # with two subgroups is disputed: no record but a CrossRef-matched one
    # keeps it, nor an abstract that may have been found by it.
    subgroups: dict[str, list[tuple[str, list]]] = {}
    disputed: set[str] = set()
    for pkey, pointer in pointers:
        res = results[pkey]
        ident = res["identity"]
        if ident.startswith("doi:") and res["kind"] == "record":
            work = _title_surname(res)
            subs = subgroups.setdefault(ident, [])
            for sub_ident, works in subs:
                if not any(bib_build.doi_names_two_works(w[0], w[1], work[0], work[1])
                           for w in works):
                    works.append(work)
                    ident = sub_ident
                    break
            else:
                if subs:
                    disputed.add(ident)
                    ident = f"{ident}#{len(subs)}"
                subs.append((ident, [work]))
        if ident not in groups:
            groups[ident] = []
            order.append(ident)
        groups[ident].append((pointer, res))
    records, drops, raws = [], [], {}
    taken: set[str] = set()
    for ident in order:
        members = groups[ident]
        ptrs = [p for p, _ in members]
        keep = next((r for _, r in members if r["kind"] in ("record", "web")), None)
        if keep is None:
            first = members[0][1]
            drops.append({"pointers": ptrs, "outcome": first["outcome"],
                          "detail": first["detail"]})
            continue
        if keep["kind"] == "web":
            fields = bib_build.web_fields(keep["meta"], {}, url=keep["url"])
            key = bib_build.suffixed_key("web", keep["url"])
            salt = 0
            while key.lower() in {k.lower() for k in taken}:
                salt += 1
                key = bib_build.suffixed_key("web", f"{keep['url']}|{salt}")
            taken.add(key)
            meta = keep["meta"]
            missing = [k for k in ("title", "authors", "date") if not meta.get(k)]
            records.append({
                "key": key, "outcome": "source_only", "detail": "web capture metadata",
                "entry_type": "misc", "fields": fields,
                "field_sources": {k: "web" for k in fields},
                "abstract": None, "abstract_sha256": None, "abstract_source": None,
                "capture_sha256": keep["capture_sha256"], "pointers": ptrs,
                "web": {"url": keep["url"], "capture": keep["capture"], "meta": meta},
                "missing": missing, "raw": {}, "cited_by": None, "cited_by_as_of": None})
            continue
        entry_type, fields, origin = _built(keep)
        detail, text = keep["detail"], keep.get("abstract")
        if ident.split("#")[0] in disputed and keep["outcome"] != "matched":
            fields.pop("doi", None)
            origin.pop("doi", None)
            text = None
            detail = (f"{detail}; another work in this domain carries its DOI: "
                      "the DOI and its abstract are not kept")
        key = bib_build.derive_key(fields, taken)
        taken.add(key)
        cited_by = citation_count(keep["raws"])
        raw_paths = {}
        for name, rec in keep["raws"].items():
            rel = f"{raw_dir_rel(n)}/{key}-{name}.json"
            raws[rel] = _envelope(name, _source_id(name, rec) or rec.get("doi") or key, rec)
            raw_paths[name] = rel
        records.append({
            "key": key, "source": keep["source"], "outcome": keep["outcome"],
            "detail": detail, "entry_type": entry_type, "fields": fields, "field_sources": origin,
            "abstract": text, "abstract_sha256": _text_sha(text),
            "abstract_source": keep.get("abstract_source") if text else None,
            "capture_sha256": None,
            "pointers": ptrs, "web": None, "raw": raw_paths,
            "cited_by": cited_by,
            "cited_by_as_of": keep.get("looked_up") if cited_by is not None else None})
    verified = {"version": 1, "domain": n, "records": records, "drops": drops}
    return verified, raws


def _write_raw_files(workdir: Path, n: int, raws: dict) -> None:
    base = Path(workdir) / raw_dir_rel(n)
    base.mkdir(parents=True, exist_ok=True)
    for rel, obj in raws.items():
        _atomic_write_json(Path(workdir) / rel, obj)
    keep = {PurePosixPath(rel).name for rel in raws}
    for p in base.iterdir():
        if p.is_file() and p.name not in keep:
            p.unlink()


def _write_verified(workdir: Path, n: int, verified: dict) -> None:
    _atomic_write_json(Path(workdir) / verified_rel(n), verified)


def verify_domain(workdir: Path, n: int, *, until: float | None,
                  lookups=record_lookup, clock: Callable[[], float] = time.time,
                  today: Callable[[], str] = _utc_today,
                  allow_first: bool = True, call: dict | None = None) -> dict:
    """Verify domain n. Returns {"status": "ok" | "partial", "new",
    "unavailable", "pending", "failed", "attempted", "outputs"}: `new`
    counts candidates resolved by a lookup in this call (records and drops),
    `failed` the candidates whose lookup met an outage in this call (a
    candidate left pending only by `until` is not one), `attempted` whether
    any lookup was started, `outputs` the files a complete run wrote
    (verified file and raw files; [] when partial).
    `allow_first`: the first lookup runs even past `until` (the caller
    passes False once an earlier domain of the same call has run one).
    `call`: state shared by the domains of one step call; once an abstract
    retry meets an outage, no other abstract is retried in that call.
    `today`: the UTC day (`YYYY-MM-DD`) a candidate resolved in this call is
    dated with (`cited_by_as_of`).
    Lookups run inside `record_lookup.circuit_breaker()`: a source found
    unavailable is not asked again in the same block.
    Raises VerifyError for an unreadable candidates file."""
    with record_lookup.circuit_breaker():
        return _verify_domain(Path(workdir), n, until=until, lookups=lookups, clock=clock,
                              today=today, allow_first=allow_first,
                              call={} if call is None else call)


def _verify_domain(workdir: Path, n: int, *, until, lookups, clock, today, allow_first,
                   call: dict) -> dict:
    pointers = load_candidates(workdir, n)
    ckpt = _load_checkpoint(workdir, n)
    results: dict[str, dict] = {}
    failed: set[str] = set()          # hints unavailable in this call
    unavailable: set[str] = set()
    new = pending = 0
    started = not allow_first
    attempted = False

    def out_of_time() -> bool:
        return started and until is not None and clock() > until - VERIFY_UNTIL_MARGIN

    for pkey, pointer in pointers:
        final, hint = _local_result(workdir, n, pointer)
        if final is not None:
            results[pkey] = final
            continue
        hkey = _sha({"hint": hint, "verify_version": VERIFY_VERSION})
        if hkey in ckpt:
            res = ckpt[hkey]
            if res.get("abstract_outage") and not call.get("abstract_down") \
                    and not out_of_time():
                started = attempted = True
                res = retry_abstract(res, lookups)
                if res.get("abstract_outage"):
                    call["abstract_down"] = True
                ckpt[hkey] = res
                _save_checkpoint(workdir, n, ckpt)
            results[pkey] = res
            continue
        if hkey in failed:
            pending += 1
            continue
        if out_of_time():
            pending += 1
            continue
        started = attempted = True
        try:
            res = resolve_candidate(hint, lookups)
        except LookupUnavailable as exc:
            unavailable.add(exc.source)
            failed.add(hkey)
            pending += 1
            continue
        if res["kind"] == "record":
            res = {**res, "looked_up": today()}
        ckpt[hkey] = res
        _save_checkpoint(workdir, n, ckpt)
        new += 1
        results[pkey] = res
    if pending:
        return {"status": "partial", "new": new, "unavailable": sorted(unavailable),
                "pending": pending, "failed": len(failed), "attempted": attempted,
                "outputs": []}
    verified, raws = assemble(workdir, n, pointers, results)
    _write_raw_files(workdir, n, raws)
    _write_verified(workdir, n, verified)
    return {"status": "ok", "new": new, "unavailable": [], "pending": 0, "failed": 0,
            "attempted": attempted, "outputs": [verified_rel(n), *sorted(raws)],
            "records": len(verified["records"]), "drops": len(verified["drops"])}
