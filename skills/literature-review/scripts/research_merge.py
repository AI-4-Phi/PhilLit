"""Merge: one record and one citekey per work, across every domain (PL-43
Part 2, PL-77).

Merge runs after every domain's Verify. It reads `research/verified-N.json`
for every domain and writes `research/works.json` (every work of the review)
and one slice `research/works-N.json` per domain (what that domain's Annotate
reads). It decides nothing about identity itself:

* **Grouping and pick are dedupe's.** Every verified record is rendered by
  `bib_build.entry_text` (`render`) under the synthetic key `m<n>x<local>`,
  with Verify's abstract as an `abstract` field, and the chunks go to
  `dedupe_bib.dedupe_entries` in canonical order: domain ascending, then
  verified order. The synthetic keys are unique, so dedupe's same-key pass is
  inert (the per-domain keys are `derive_key` strings, and a match on them is
  the PL-77 bug); its DOI, page and title/year/surname passes group. A
  same-key refusal would be a bug and fails Merge.
* **Pages** (PL-91). Merge switches on dedupe's page pass and gives it each
  web record's page (`page_urls`): its own URLs (the record's and its
  capture's `url`) and its capture's `final_url`, read through
  `load_capture` (an unreadable capture gives the record's own URL only),
  each `web_evidence.normalize_url`ed. dedupe decides the join
  (`dedupe_by_page`: linked URLs, one exact title, no two DOIs). An API
  record's `url` is no page: chapters of one book can share their
  publisher's URL. A page work cites `work_url`, a URL every member's
  capture supports where one exists, so each domain's own capture still
  earns EVIDENCE-WEB; its `fields.url` and `web.url` are that URL, the one
  departure from the pick's values.
* **A work is a survivor of `DedupeOutcome.survivor_of`.** Its `pick` is the
  survivor's record: `outcome`, `detail`, `entry_type`, `raw`, `web` (the
  capture) and `source_id` are the pick's. Its `fields`, `field_sources` and
  abstract are the pick's, plus what the page and title passes unioned in: the events
  are replayed in order, and a `page` or `title` event copies each of dedupe's
  `_SUBSTANTIVE_FIELDS` the winner lacks from the loser (the value and its
  field source; for `abstract`, the loser's text, hash and source). Values
  are the verified records' own, never text read back from BibTeX; the
  replay is then checked against dedupe's survivor text (same field names,
  same values), and a difference fails Merge.
* **`disagreements`** lists, per field, every member's value where two
  members of one work carry different non-empty values (`null` for a member
  without the field). The bib `fields` are compared, and the entry type,
  recorded under the name `entry_type`; the abstract is not.
* **`source_id`** is `research_verify._source_id(source, raw record)` of the
  pick's own `source` (Verify writes it on every API record), read from the
  pick's raw envelope through `load_raw`. No `source` (a web work, an old
  record), no loader or an unreadable raw gives `null`: PL-70's id route
  fails closed.
* **`content_id`** is `research_describe.content_id` of the work record, or
  `null` when the work has no description basis (`load_capture` reads a web
  work's capture; without it a web work has none). Merge fails when two
  different payloads share one id (`research_describe.ids_unique`).

**Keys** (`allocate_keys`, `validate_keys`). `base = derive_key(fields,
set())` of the work's merged fields. A base held by one work (compared
case-insensitively; web works count) is its key. Every work sharing a base
gets `suffixed_key(base, identity)` (6 hex digits). A web work's key is
always suffixed. The identity is `DOI | title key | year | surname key | URL
| members`, joined by `|`: the normalised DOI, the four parts of
`research_describe.work_part` (the content id's own work identity), and the
members as `domain:local`, sorted. The members part separates two web
records with one URL that dedupe kept apart (no title, or two titles), also
within one domain. A residual collision of the whole set (equal hashes, equal
identities, or a suffixed key equal to another base) gives every collider 12
hex digits; a collision after that raises `KeyCollision` naming both
identities, which blocks the review.

**Drops** (PL-90). A record `render` refuses (`Unrenderable`: a value with
unbalanced braces, a bad field name) is no work and in no slice; it is
listed in works.json's `drops` (`[{"domain", "key", "pointers", "reason"}]`,
in canonical order), so one bad fetched field never blocks the review. A
malformed record or file still fails Merge.

**works.json** (`{"version": 1, "merge_version": 4, "works": [...],
"drops": [...]}`, works sorted by key) holds per work: `key`, `content_id`, `members` (`[{"domain",
"local"}]`, sorted), `pick` (`{"domain", "local"}`), `outcome`,
`detail`, `entry_type`, `fields`, `field_sources`, `abstract`,
`abstract_sha256`, `abstract_source`, `capture_sha256`, `cited_by`,
`cited_by_as_of`, `highly_cited`, `web` (`{"url",
"capture_path", "meta", "missing"}` or null; `capture_path` is relative to
the review folder, `research/captures-M/<name>` of the pick's domain M),
`raw` (the pick's `{source: raw path}`), `source_id` (`{"source", "id"}` or
null), `disagreements` and `dedupe_events` (`[{"pass", "winner", "loser",
"reason"}]`, winner and loser as members).

**Citation counts** (`flag_highly_cited`). Verify's records carry `cited_by`
and `cited_by_as_of` (a count and the UTC day it was read, or `null`). A work
takes the largest count among its members and that member's date (equal
counts: the latest date). `highly_cited` is set on works.json only: a work is
highly cited when its count is at least `HIGHLY_CITED_MIN_COUNT` and its
rate, count over max(1, year of its own date - its year), is at least the
`HIGHLY_CITED_PERCENTILE`th percentile rate (nearest rank, ties included) of
the cohort of works that have a count, a date and a four-digit year. A work
outside the cohort is not highly cited. No slice, key or identity reads a
count: the annotator never sees one.

**A slice** `works-N.json` (`{"version": 1, "domain": N, "records": [...]}`)
holds one record per verified record of domain N Merge did not drop, in
verified order:
`{"key": <the domain-local key>, "outcome", "detail", "entry_type", "fields",
"abstract", "abstract_sha256", "capture_sha256", "web", "pointers"}`, and for
a web work `"missing"`. `key` and `pointers` are the record's own. **A slice
never names another domain**: `detail`, and for a web work the
capture (`web.capture_path` under `captures-N`, `capture_sha256`), are
those of domain N's own member of the work (its first in verified order;
every web member of N was fetched by Verify-N). The rest is the work's
merged projection (`outcome`, `entry_type`, `fields`, the abstract, and the
web `url`, `meta` and `missing`), so every domain holding a work shows it
the same text. `web` is `{"url", "capture_path", "meta"}` or null; it is
null also when N's own member is not a web record (it has no capture under
`captures-N`). No members, no other domain's key, no citekey: a rename never
changes a slice, and a new member changes a holder's slice only when it
changes the projection (a new pick, a unioned field). Two records of one
domain that dedupe joins give two slice records with one projection.

**links** (`links`, `display_of`; the `links` step writes `research/links.json`,
`{"version": 1, "works": [{"key", "title", "first_author", "year",
"domains"}]}`, sorted by key). A work is a link when two or more domains'
FINAL bibs hold its key: Merge's `members` say which domains held the work,
the bib step's final keys say which kept it. A work one domain dropped (at
Annotate, in the bib step or at validation) is no link. The display values
are read from the final bib entries after every fill (`display_of`), never
from `works.json`.

Files are written atomically and deterministically (sorted keys, two-space
indent, UTF-8, a trailing newline); the same verified files give the same
bytes in any input order.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import math
import re
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path, PurePosixPath

_HERE = Path(__file__).resolve().parent
_HOOKS = _HERE.parent.parent.parent / "hooks"
for _p in (str(_HERE), str(_HOOKS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bib_build  # noqa: E402
import bib_fields  # noqa: E402
import dedupe_bib  # noqa: E402
import research_describe  # noqa: E402
import research_verify  # noqa: E402
import web_evidence  # noqa: E402
from bib_identity import first_author_prose_surname, normalize_doi  # noqa: E402
from generate_bibliography import clean_bibtex_str  # noqa: E402

MERGE_VERSION = 4
HIGHLY_CITED_MIN_COUNT = 20
HIGHLY_CITED_PERCENTILE = 85
WORKS_VERSION = 1
RESEARCH_DIR = research_verify.RESEARCH_DIR
WORKS_REL = f"{RESEARCH_DIR}/works.json"
LINKS_VERSION = 1
LINKS_REL = f"{RESEARCH_DIR}/links.json"

# The one owner of identity and merge priority: an alias, not a copy.
_dedupe = dedupe_bib.dedupe_entries

Loader = Callable[[str], "dict | None"]


class MergeError(Exception):
    """A verified record Merge cannot take (a record `render` refuses, a
    malformed file), or a dedupe result Merge cannot account for."""

    def __init__(self, n: int | None, key: str | None, why: str):
        self.n, self.key, self.why = n, key, why
        where = f"domain {n}" if n is not None else "Merge"
        if key is not None:
            where += f" record {key!r}"
        super().__init__(f"{where}: {why}")


class Unrenderable(MergeError):
    """A verified record `bib_build.entry_text` refuses (a value with
    unbalanced braces, a bad field name): Merge drops it (PL-90)."""


class KeyCollision(Exception):
    """Two works whose citekeys still collide after 12 hex digits."""

    def __init__(self, a_identity: str, b_identity: str):
        self.a_identity, self.b_identity = a_identity, b_identity
        super().__init__(f"citekey collision after 12 hex digits between "
                         f"{a_identity!r} and {b_identity!r}")


def slice_rel(n: int) -> str:
    return f"{RESEARCH_DIR}/works-{n}.json"


def synthetic_key(n: int, local: str) -> str:
    return f"m{n}x{local}"


# ------------------------------------------------------------------ records


def _render_fields(rec: dict) -> dict:
    fields = {k: v for k, v in (rec.get("fields") or {}).items() if k != "abstract"}
    if rec.get("abstract"):
        fields["abstract"] = rec["abstract"]
    return fields


def render(n: int, rec) -> str:
    """The record as one BibTeX entry under its synthetic key, with Verify's
    abstract as `abstract`. Raises Unrenderable naming the record when
    `bib_build.entry_text` refuses it, MergeError when it is malformed."""
    if not isinstance(rec, dict) or not isinstance(rec.get("key"), str) \
            or not isinstance(rec.get("fields"), dict):
        raise MergeError(n, rec.get("key") if isinstance(rec, dict) else None,
                         "not a verified record")
    try:
        return bib_build.entry_text(rec.get("entry_type") or "misc",
                                    synthetic_key(n, rec["key"]), _render_fields(rec))
    except ValueError as exc:
        raise Unrenderable(n, rec["key"], f"cannot be rendered: {exc}") from exc


def _capture_path(n: int, rec: dict) -> str:
    name = (rec.get("web") or {}).get("capture")
    if not isinstance(name, str) or not name or "/" in name or "\\" in name \
            or name.startswith("."):
        raise MergeError(n, rec.get("key"), f"bad capture name {name!r}")
    return f"{research_verify.captures_dir_rel(n)}/{name}"


def _raw_path(n: int, rec: dict, rel) -> str:
    prefix = PurePosixPath(research_verify.raw_dir_rel(n))
    if not isinstance(rel, str) or "\\" in rel:
        raise MergeError(n, rec.get("key"), f"bad raw path {rel!r}")
    p = PurePosixPath(rel)
    if p.is_absolute() or ".." in p.parts or p.parent != prefix:
        raise MergeError(n, rec.get("key"), f"raw path outside {prefix}: {rel!r}")
    return p.as_posix()


def _records(n: int, data) -> list[dict]:
    if not isinstance(data, dict) or not isinstance(data.get("records"), list):
        raise MergeError(n, None, "not a verified file")
    return data["records"]


def _norm(value) -> str:
    """A value as `entry_text` writes it (newline runs to a space, stripped)."""
    return bib_build._NEWLINE_RUN_RE.sub(" ", str(value) if value is not None else "").strip()


# ------------------------------------------------------------------- keys


def work_identity(work: dict) -> str:
    """`DOI | title key | year | surname key | URL | members` of a work: the
    normalised DOI, `research_describe.work_part` (one owner of the rest),
    and the members as `domain:local`, sorted."""
    fields = work.get("fields") or {}
    part = research_describe.work_part(work)
    members = ",".join(f"{d}:{loc}" for d, loc in sorted(
        (m["domain"], m["local"]) for m in work.get("members") or []))
    return "|".join([normalize_doi(fields.get("doi") or ""), part["title_key"],
                     part["year"], part["surname_key"], part["url"], members])


def validate_keys(keys) -> None:
    """`keys`: `(key, identity)` pairs. Raises KeyCollision naming both
    identities when two keys are equal compared case-insensitively."""
    seen: dict[str, str] = {}
    for key, ident in keys:
        low = key.lower()
        if low in seen:
            raise KeyCollision(seen[low], ident)
        seen[low] = ident


def allocate_keys(works: list[dict]) -> list[str]:
    """Each work's citekey, in the order of `works` (see the module
    docstring). Raises KeyCollision."""
    bases = [bib_build.derive_key(w.get("fields") or {}, set()) for w in works]
    idents = [work_identity(w) for w in works]
    held: dict[str, int] = {}
    for b in bases:
        held[b.lower()] = held.get(b.lower(), 0) + 1
    keys = [bib_build.suffixed_key(b, i) if (w.get("web") or held[b.lower()] > 1) else b
            for w, b, i in zip(works, bases, idents)]
    count: dict[str, int] = {}
    for k in keys:
        count[k.lower()] = count.get(k.lower(), 0) + 1
    keys = [bib_build.suffixed_key(b, i, digits=12) if count[k.lower()] > 1 else k
            for k, b, i in zip(keys, bases, idents)]
    validate_keys(list(zip(keys, idents)))
    return keys


# ------------------------------------------------------------------ merge


def _source_id(rec: dict, n: int, load_raw: Loader | None) -> dict | None:
    source = rec.get("source")
    raw = rec.get("raw") or {}
    if not isinstance(source, str) or load_raw is None or source not in raw:
        return None
    try:
        env = load_raw(_raw_path(n, rec, raw[source]))
        record = env["results"][0]
    except MergeError:
        raise
    except Exception:
        return None
    if not isinstance(record, dict):
        return None
    ident = research_verify._source_id(source, record)
    return {"source": source, "id": ident} if ident else None


def _replay(members: dict, events) -> dict:
    """Per input synthetic key, the fields, field sources and abstract its
    entry carries after dedupe's events, replayed in order (only the title
    pass unions, `_union_substantive_fields_text`'s rule)."""
    acc = {}
    for syn, (_n, rec) in members.items():
        fields = {k: v for k, v in (rec.get("fields") or {}).items() if k != "abstract"}
        acc[syn] = {"fields": fields, "sources": dict(rec.get("field_sources") or {}),
                    "abstract": (rec.get("abstract") or None, rec.get("abstract_sha256"),
                                 rec.get("abstract_source"))}
    for pass_, winner, loser, _reason in events:
        if pass_ not in ("page", "title"):
            continue
        w, lo = acc[winner[1]], acc[loser[1]]
        for f in dedupe_bib._SUBSTANTIVE_FIELDS:
            if f == "abstract":
                if not w["abstract"][0] and lo["abstract"][0]:
                    w["abstract"] = lo["abstract"]
                continue
            if not _norm(w["fields"].get(f)) and _norm(lo["fields"].get(f)):
                w["fields"][f] = lo["fields"][f]
                if f in lo["sources"]:
                    w["sources"][f] = lo["sources"][f]
                else:
                    w["sources"].pop(f, None)
    return acc


def _capture(n: int, rec: dict, load_capture: Loader | None) -> dict | None:
    if load_capture is None:
        return None
    try:
        cap = load_capture(_capture_path(n, rec))
    except Exception:
        return None
    return cap if isinstance(cap, dict) else None


def _norm_urls(*urls) -> frozenset:
    out = {web_evidence.normalize_url(u) for u in urls if isinstance(u, str) and u.strip()}
    out.discard("")
    return frozenset(out)


def page_urls(n: int, rec: dict, load_capture: Loader | None = None) -> tuple:
    """A web record's page for dedupe's page pass, `(own, final)`: its own
    URL and its capture's `url`, and its capture's `final_url`, each
    `web_evidence.normalize_url`ed, empty ones left out. An unreadable
    capture gives the record's own URL only."""
    cap = _capture(n, rec, load_capture) or {}
    return (_norm_urls((rec.get("web") or {}).get("url"), cap.get("url")),
            _norm_urls(cap.get("final_url")))


def work_url(group: list, members: dict, pick: str, load_capture: Loader | None) -> str | None:
    """The URL a page work cites: the pick's own while every web member's
    capture supports it (its `url` or `final_url` normalises to it, the
    evidence barrier's test), else the first URL, in member order, that
    every web member's capture supports, else the pick's own (a domain
    whose capture does not support it then earns no EVIDENCE-WEB: fail
    closed). Only a member's OWN address (its record's URL or its capture's
    `url`) is a candidate: a `final_url` alone is where fetches ended, and a
    login page two fetches redirect to is no work's address. A capture
    Merge cannot read supports only its record's URL. Identity is settled
    before: this picks a citation for a group dedupe already joined, by
    page or by title."""
    def supports(syn: str) -> frozenset:
        n, rec = members[syn]
        cap = _capture(n, rec, load_capture)
        if cap is None:
            return _norm_urls((rec.get("web") or {}).get("url"))
        return _norm_urls(cap.get("url"), cap.get("final_url"))

    web_members = [s for s in group if members[s][1].get("web")]
    own = (members[pick][1].get("web") or {}).get("url")
    if len(web_members) < 2:
        return own
    def own_of(syn: str) -> frozenset:
        n, rec = members[syn]
        cap = _capture(n, rec, load_capture) or {}
        return _norm_urls((rec.get("web") or {}).get("url"), cap.get("url"))

    common = frozenset.intersection(*(supports(s) for s in web_members))
    common &= frozenset().union(*(own_of(s) for s in web_members))
    if web_evidence.normalize_url(own or "") in common:
        return own
    for syn in [pick] + web_members:
        n, rec = members[syn]
        cap = _capture(n, rec, load_capture) or {}
        for raw in ((rec.get("web") or {}).get("url"), cap.get("url")):
            if isinstance(raw, str) and raw.strip() and web_evidence.normalize_url(raw) in common:
                return raw
    return own


def _check_against_text(n: int, local: str, state: dict, text: str) -> None:
    want = {k: _norm(v) for k, v in state["fields"].items() if _norm(v)}
    if state["abstract"][0]:
        want["abstract"] = _norm(state["abstract"][0])
    got = bib_fields.parse_entry_fields(text)
    if got != want:
        diff = sorted(k for k in set(got) | set(want) if got.get(k) != want.get(k))
        raise MergeError(n, local, "the merged fields differ from dedupe's survivor in "
                                   + ", ".join(diff))


def _disagreements(group: list, members: dict) -> list[dict]:
    names = sorted({f for syn in group for f in (members[syn][1].get("fields") or {})})
    out = []
    for f in names:
        values = [(members[syn][0], members[syn][1]["key"],
                   _norm((members[syn][1].get("fields") or {}).get(f)) or None)
                  for syn in group]
        if len({v for _, _, v in values if v}) > 1:
            out.append({"field": f, "values": [
                {"domain": d, "local": k,
                 "value": (members[syn][1].get("fields") or {}).get(f) if v else None}
                for (d, k, v), syn in zip(values, group)]})
    types = [(members[syn][0], members[syn][1]["key"],
              members[syn][1].get("entry_type") or "misc") for syn in group]
    if len({t for _, _, t in types}) > 1:
        out.append({"field": "entry_type", "values": [
            {"domain": d, "local": k, "value": t} for d, k, t in types]})
    return out


def _count_of(rec: dict) -> tuple[int | None, str | None]:
    count, as_of = rec.get("cited_by"), rec.get("cited_by_as_of")
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        return None, None
    return count, as_of if isinstance(as_of, str) else None


def _group_count(group: list, members: dict) -> tuple[int | None, str | None]:
    """The largest count of a work's members with that member's date (equal
    counts: the latest date)."""
    best: tuple[int, str] | None = None
    for syn in group:
        count, as_of = _count_of(members[syn][1])
        if count is not None and (best is None or (count, as_of or "") > best):
            best = (count, as_of or "")
    return (best[0], best[1] or None) if best else (None, None)


def _rate(work: dict) -> Fraction | None:
    """The work's citations per year of age at its own lookup, or None when
    it has no count, no lookup date or no four-digit year."""
    count, as_of = work.get("cited_by"), work.get("cited_by_as_of")
    year = str((work.get("fields") or {}).get("year") or "").strip()
    if count is None or not as_of or not re.fullmatch(r"\d{4}", year) \
            or not re.match(r"\d{4}", as_of):
        return None
    return Fraction(count, max(1, int(as_of[:4]) - int(year)))


def flag_highly_cited(works: list[dict]) -> None:
    """Set `highly_cited` on every work, in place (see "Citation counts")."""
    rates = [_rate(w) for w in works]
    cohort = sorted(r for r in rates if r is not None)
    threshold = (cohort[math.ceil(HIGHLY_CITED_PERCENTILE * len(cohort) / 100) - 1]
                 if cohort else None)
    for work, rate in zip(works, rates):
        work["highly_cited"] = (rate is not None and work["cited_by"] >= HIGHLY_CITED_MIN_COUNT
                                and rate >= threshold)


def merge_works(verified: dict, *, load_capture: Loader | None = None,
                load_raw: Loader | None = None) -> tuple[dict, dict]:
    """`(works.json object, {n: slice object})` from `{n: verified file
    object}`. Pure apart from the two loaders (review-relative path -> dict
    or None). Raises MergeError and KeyCollision."""
    members: dict[str, tuple[int, dict]] = {}
    chunks: list[tuple[str, str]] = []
    pages: dict[tuple, tuple] = {}
    drops: list[dict] = []
    dropped: set[tuple[int, str]] = set()
    for n in sorted(verified):
        for rec in _records(n, verified[n]):
            try:
                text = render(n, rec)
            except Unrenderable as exc:
                drops.append({"domain": n, "key": rec["key"],
                              "pointers": rec.get("pointers") or [], "reason": exc.why})
                dropped.add((n, rec["key"]))
                continue
            syn = synthetic_key(n, rec["key"])
            if syn in members:
                raise MergeError(n, rec["key"], "a second record under one key")
            if rec.get("web"):
                _capture_path(n, rec)
                pages[(f"domain-{n}", syn)] = page_urls(n, rec, load_capture)
            members[syn] = (n, rec)
            chunks.append((f"domain-{n}", text))
    lines: list[str] = []
    outcome = _dedupe(chunks, pages=pages, out=lines.append, err=lines.append)
    if outcome.refused:
        (src, syn), _new = outcome.refused[0]
        n, rec = members[syn]
        raise MergeError(n, rec["key"], "dedupe refused a same-key merge of unique keys")
    groups: dict[str, list[str]] = {}
    for syn, (n, rec) in members.items():
        surv = outcome.survivor_of.get((f"domain-{n}", syn))
        if surv is None or surv[1] not in members:
            raise MergeError(n, rec["key"], "dedupe kept no survivor for the record")
        groups.setdefault(surv[1], []).append(syn)
    text_of = {ident[1]: outcome.seen[k] for k, ident in outcome.origin.items()}
    acc = _replay(members, outcome.events)

    def member(syn: str) -> dict:
        n, rec = members[syn]
        return {"domain": n, "local": rec["key"]}

    works: list[dict] = []
    for pick_syn, group in groups.items():
        group.sort(key=lambda s: (members[s][0], members[s][1]["key"]))
        n, rec = members[pick_syn]
        state = acc[pick_syn]
        if pick_syn not in text_of:
            raise MergeError(n, rec["key"], "dedupe kept no text for the survivor")
        _check_against_text(n, rec["key"], state, text_of[pick_syn])
        web = None
        in_group = set(group)
        if rec.get("web"):
            # Every web record renders its url (`render`); a work whose
            # fields lack it would cite an address its text never had.
            if not state["fields"].get("url"):
                raise MergeError(n, rec["key"], "a web work's fields carry no url")
            url = work_url(group, members, pick_syn, load_capture)
            if url and state["fields"]["url"] != url:
                state["fields"]["url"] = url
            web = {"url": url, "capture_path": _capture_path(n, rec),
                   "meta": rec["web"].get("meta"), "missing": list(rec.get("missing") or [])}
        events = [{"pass": p, "winner": member(w[1]), "loser": member(lo[1]), "reason": r}
                  for p, w, lo, r in outcome.events if w[1] in in_group]
        raw = dict(rec.get("raw") or {})
        for rel in raw.values():
            _raw_path(n, rec, rel)
        abstract, abstract_sha, abstract_source = state["abstract"]
        cited_by, cited_by_as_of = _group_count(group, members)
        work = {
            "key": None, "content_id": None,
            "members": [member(s) for s in group], "pick": member(pick_syn),
            "outcome": rec.get("outcome"), "detail": rec.get("detail"),
            "entry_type": rec.get("entry_type") or "misc",
            "fields": state["fields"], "field_sources": state["sources"],
            "abstract": abstract, "abstract_sha256": abstract_sha if abstract else None,
            "abstract_source": abstract_source if abstract else None,
            "capture_sha256": rec.get("capture_sha256"), "web": web, "raw": raw,
            "cited_by": cited_by, "cited_by_as_of": cited_by_as_of, "highly_cited": False,
            "source_id": _source_id(rec, n, load_raw),
            "disagreements": _disagreements(group, members) if len(group) > 1 else [],
            "dedupe_events": events,
        }
        if research_describe.description_basis(work, load_capture=load_capture) is not None:
            work["content_id"] = research_describe.content_id(work, load_capture=load_capture)
        works.append(work)
    # Each content id names one description payload: a digest two different
    # payloads share would give two works one description.
    collisions = research_describe.ids_unique(works, load_capture=load_capture)
    if collisions:
        raise MergeError(None, None, "; ".join(collisions))
    for work, key in zip(works, allocate_keys(works)):
        work["key"] = key
    works.sort(key=lambda w: (w["key"].lower(), w["key"]))
    flag_highly_cited(works)
    of_member = {(m["domain"], m["local"]): w for w in works for m in w["members"]}
    slices: dict[int, dict] = {}
    for n in sorted(verified):
        recs = [r for r in _records(n, verified[n]) if (n, r["key"]) not in dropped]
        own: dict[str, dict] = {}                 # work key -> N's first member
        for rec in recs:
            own.setdefault(of_member[(n, rec["key"])]["key"], rec)
        out_recs = []
        for rec in recs:
            w = of_member[(n, rec["key"])]
            mine = own[w["key"]]
            slice_web = None
            if w["web"] and mine.get("web"):
                slice_web = {"url": w["web"]["url"], "capture_path": _capture_path(n, mine),
                             "meta": w["web"]["meta"]}
            out = {"key": rec["key"], "outcome": w["outcome"], "detail": mine.get("detail"),
                   "entry_type": w["entry_type"], "fields": w["fields"],
                   "abstract": w["abstract"], "abstract_sha256": w["abstract_sha256"],
                   "capture_sha256": mine.get("capture_sha256") if slice_web else None,
                   "web": slice_web, "pointers": rec.get("pointers") or []}
            if slice_web:
                out["missing"] = w["web"]["missing"]
            out_recs.append(out)
        slices[n] = {"version": WORKS_VERSION, "domain": n, "records": out_recs}
    return ({"version": WORKS_VERSION, "merge_version": MERGE_VERSION, "works": works,
             "drops": drops}, slices)


# ------------------------------------------------------------------ links


def _one_line(text) -> str:
    return " ".join(clean_bibtex_str(text or "").split())


def display_of(fields: dict) -> dict:
    """`{"title", "first_author", "year"}` of one final bib entry's fields
    (`bib_fields.parse_entry_fields` of the entry), as running text: braces
    and LaTeX accents resolved, whitespace collapsed. The first author is the
    prose surname of the author list (the editors' for an edited volume)."""
    who = (fields.get("author") or "").strip() or (fields.get("editor") or "").strip()
    return {"title": _one_line(fields.get("title")),
            "first_author": _one_line(first_author_prose_surname(who)),
            "year": _one_line(fields.get("year"))}


def links(works: list[dict], finals: dict, display: dict) -> dict:
    """The links object: every work of `works` (`works.json`'s list) whose
    key two or more domains' final bibs hold. `finals`: domain -> the keys of
    its final bib; `display`: key -> `display_of` of the final entry. Sorted
    by key; a link without display values is a bug and raises ValueError."""
    held: dict[str, set[int]] = {}
    for n, keys in finals.items():
        for key in keys:
            held.setdefault(key, set()).add(n)
    out = []
    for work in works:
        key = work["key"]
        domains = sorted(held.get(key, ()))
        if len(domains) < 2:
            continue
        shown = display.get(key)
        if not isinstance(shown, dict):
            raise ValueError(f"link {key!r} has no display values")
        out.append({"key": key, "title": shown["title"],
                    "first_author": shown["first_author"], "year": shown["year"],
                    "domains": domains})
    out.sort(key=lambda w: (w["key"].lower(), w["key"]))
    return {"version": LINKS_VERSION, "works": out}


# -------------------------------------------------------------------- I/O


def dumps(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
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


def _loader(workdir: Path) -> Loader:
    def load(rel: str) -> dict | None:
        try:
            data = json.loads((workdir / rel).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None
    return load


def _read_verified(workdir: Path, n_domains: int) -> dict:
    verified = {}
    for n in range(1, n_domains + 1):
        rel = research_verify.verified_rel(n)
        try:
            verified[n] = json.loads((workdir / rel).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise MergeError(n, None, f"{rel} cannot be read ({type(exc).__name__})") from exc
    return verified


def merge_inputs(workdir: Path, n_domains: int) -> list[str]:
    """Every file Merge reads: the verified files and, of each readable one,
    every capture and raw file its records name. Never raises."""
    workdir = Path(workdir)
    rels: list[str] = []
    for n in range(1, n_domains + 1):
        rel = research_verify.verified_rel(n)
        rels.append(rel)
        try:
            data = json.loads((workdir / rel).read_text(encoding="utf-8"))
            records = _records(n, data)
        except (OSError, ValueError, MergeError):
            continue
        for rec in records:
            if not isinstance(rec, dict):
                continue
            try:
                if rec.get("web"):
                    rels.append(_capture_path(n, rec))
                for raw in (rec.get("raw") or {}).values():
                    rels.append(_raw_path(n, rec, raw))
            except MergeError:
                continue
    return list(dict.fromkeys(rels))


def write_merge(workdir: Path, n_domains: int) -> dict:
    """Read every domain's verified file, merge, and write `works.json` and
    every slice atomically. Returns `{"inputs", "outputs", "works", "shared",
    "disagreements", "drops"}` (`drops`: how many records Merge dropped). Raises MergeError and KeyCollision (nothing written)."""
    workdir = Path(workdir)
    load = _loader(workdir)
    works, slices = merge_works(_read_verified(workdir, n_domains),
                                load_capture=load, load_raw=load)
    outputs = [WORKS_REL]
    write_atomic(workdir / WORKS_REL, dumps(works))
    for n in sorted(slices):
        write_atomic(workdir / slice_rel(n), dumps(slices[n]))
        outputs.append(slice_rel(n))
    ws = works["works"]
    return {"inputs": merge_inputs(workdir, n_domains), "outputs": outputs,
            "works": len(ws),
            "shared": sum(1 for w in ws if len({m["domain"] for m in w["members"]}) > 1),
            "disagreements": sum(len(w["disagreements"]) for w in ws),
            "drops": len(works["drops"])}
