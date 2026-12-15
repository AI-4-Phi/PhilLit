#!/usr/bin/env python3
"""Check citations against the bibliographic databases (PL-45).

Two modes, one backend:

    check_citations.py cite --title T [--author NAME] [--year Y] [--doi D] [--venue V]
    check_citations.py cite --json FILE|-      (a list of such objects, or one)
    check_citations.py bib FILE [--fallback] [--no-cache] [--max-seconds S] [--output OUT]

Output: one JSON object (`output.dumps`). With `--output` the full report
goes to OUT (atomically; refused when OUT is the input) and stdout carries
a summary. Exit 0 whenever the check ran, whatever the verdicts; 1 when a
.bib file has an entry that cannot be read and none that can; 2 for a usage error or a file that cannot
be read or decoded.

**Lookups** go only through `record_lookup` (`crossref_by_doi`,
`crossref_search`, `s2_title_search`, `openalex_title_search`), inside one
`record_lookup.circuit_breaker()` per run: None is "not found at that
source"; LookupUnavailable is "could not ask" and LookupRejected "refused"
(`rejected`), neither ever an answer or a negative: with a needed source
not answering, the verdict is `could_not_check`, never `not_found`.
A cited DOI is looked up first; then, when no DOI was given or its record
does not settle identity, a title search WITHOUT the cited year (a wrong
year must not hide the right work), with the cited first-author surname.
When CrossRef's one best match is the cited work but more than a year from
the cited year (a reprint can outrank the original), CrossRef is asked once
more within the cited year +/-1. `cite` also asks Semantic Scholar and
OpenAlex by title; `bib` asks only CrossRef unless `--fallback`. Each
lookup's outcome is kept: a correction that depends on a lookup that did
not answer is withheld (a cited DOI not looked up, or refused, is
`unchecked`; a version found far from the cited year while the year-window
retry did not answer is `could_not_check`). When the retry answered and
found nothing nearer, the far record may be a reprint or a later version:
its year, venue and DOI are `unchecked`.

**Identity, then a field audit.** Identity: the titles agree under
`title_key` (or differ only by a subtitle, `titles_differ_by_subtitle`) AND
the first persons are one person (`bib_build._same_first_author`; never a
substring match): author to author, editor to editor only for an edited
volume that names no author (`_role`); an editor never stands in for an
author. Year is not part of identity. One resolver (`resolve`) reads the
identity hits, for the title path and the DOI-of-another-work path alike:
a hit of another kind of publication than the cited one (article, chapter,
volume; `_kind_conflict`, whatever the years), or carrying such a hit's
DOI, never stands for it (only such hits: `inconclusive`, perhaps a
reprint); several hits with different DOIs whose publication years are
more than one apart or unknown are different works unless exactly the ones
within a year of the cited year agree (else `inconclusive`); then an exact
title before a subtitle-only one, then one in the cited venue, CrossRef, the
nearest year. One year
helper (`_pub_year`) serves ranking, retry, competition and audit; a
CrossRef year from its `created` date is no publication year. Once identity
holds, each field is `same`, `differs` (`{field, cited, record, source}`)
or `unchecked` (missing on one side, or not settled, with a note): title (a
subtitle-only difference is `unchecked`), first author, the author list
(count and surnames, when the citation gives the whole list; only against a
CrossRef record, since S2 and OpenAlex can list contributors), year, venue
(journal, booktitle or publisher by entry type; `venue_key` compares
journals; a publisher counts only when equal under `normalize_journal`,
else it is `unchecked` with a note, since CrossRef runs places and imprints
into its publisher names; a venue that differs is a correction only on the
cited DOI's own record, since a record found by title may be a reprint) and
DOI (compared only against a CrossRef record; a cited DOI CrossRef does not
register, such as a DataCite DOI, is `unchecked`; a cited value that is not
a DOI is corrected). A year one apart is `unchecked`, noted as possibly
online-first against print. A volume's year that differs from the record
(`_is_volume`: a volume cited, a volume found for a generic `@misc` or
untyped citation, or a chapter cited with an edition) is `unchecked`, never
a correction: one record says nothing about the cited edition, and its DOI
is then not compared either. A cited `edition`, which no record states,
leaves the year and the DOI `unchecked`.

**A DOI's record** whose title contradicts the citation (or that differs
only by a subtitle, or is a one-word title, and names another first author)
is `doi_other_work`. One with the citation's exact title but another first
author, or the citation's title and first author but another kind of
publication, settles nothing: the cited title and author are searched; the
cited work found makes the DOI `doi_other_work`, with the found record's
audit and its DOI as `doi_correction`. Not found, the first author is
corrected from the DOI's record only when that record also agrees exactly
on year and venue (else `inconclusive`). A record with the title but no
first person to compare stays a candidate: `inconclusive`, never
`not_found`.

**Verdicts**: `confirmed`, `corrections`, `doi_other_work`, `not_found`
(no acceptable match in the sources that answered, named; never "does not
exist"), `inconclusive`, `could_not_check` (no identity and a needed source
unavailable or refusing, named in `unavailable` and `rejected`), and in `bib` mode `skipped` (no title; `@online`, or a
`@misc` with a url and no doi or eprint; an eprint-only arXiv entry, marked
by `archiveprefix`/`eprinttype` or an arXiv identifier; an entry without
its own title and author that uses `crossref`) and `unchecked_time` (not
reached, or not finished, within `--max-seconds`: the deadline is checked
before every lookup after an entry's first).

**Parsing** (`bib`): entries come from `enrich_bibliography.
parse_bibtex_entries` (fields through `bib_fields`); `@string`, `@preamble`
and `@comment` are never entries (`bib_comments.is_verbatim_block`); a file
of nothing else is a valid, empty bibliography. An audited field whose
value is a bare macro name is `unchecked`, never searched as text.
`bib_validator`'s encoding, syntax and duplicate-key checks are reported as `parse_errors`; its pipeline-hygiene checks are not run, since
they reject ordinary reference-manager exports.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
from pathlib import Path
from typing import Callable

_HERE = Path(__file__).resolve().parent
_LITREV = _HERE.parent.parent / "literature-review" / "scripts"
_HOOKS = _HERE.parent.parent.parent / "hooks"
for _p in (str(_HERE), str(_LITREV), str(_HOOKS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bib_build  # noqa: E402
import bib_fields  # noqa: E402
import bib_validator  # noqa: E402
import record_lookup  # noqa: E402
from bib_comments import is_verbatim_block  # noqa: E402
from bib_identity import (DOI_SHAPE, is_review_notice_doi, normalize_doi,  # noqa: E402
                          first_author_surname, normalize_journal,  # noqa: E402
                          split_author_list, title_key, titles_differ_by_subtitle,
                          venue_key)
from enrich_bibliography import parse_bibtex_entries  # noqa: E402
from generate_bibliography import clean_bibtex_str  # noqa: E402
from output import dumps  # noqa: E402
from record_lookup import LookupRejected, LookupUnavailable  # noqa: E402

# The lookups main() uses; tests replace it.
LOOKUPS = record_lookup

DEFAULT_MAX_SECONDS = 480
SOURCE_NAMES = {"crossref": "CrossRef", "s2": "Semantic Scholar", "openalex": "OpenAlex"}
VERDICTS = ("confirmed", "corrections", "doi_other_work", "not_found", "inconclusive",
            "could_not_check", "skipped", "unchecked_time")
_CHAPTER_TYPES = ("incollection", "inproceedings", "inbook", "inreference")
_VOLUME_TYPES = ("book", "collection", "mvbook", "mvcollection", "proceedings",
                 "mvproceedings", "reference", "mvreference")
_NOT_ENTRIES = ("comment", "string", "preamble")
_ET_AL = ("others", "et al.", "et al")
# The fields the audit reads: a macro anywhere else (`month = jan`) is no loss.
_AUDITED = frozenset({"title", "author", "editor", "year", "date", "doi", "journal",
                      "journaltitle", "booktitle", "publisher", "edition"})
_ARXIV_ID = re.compile(r"(arxiv:)?(\d{4}\.\d{4,5}|[a-z][a-z.-]*/\d{7})(v\d+)?", re.IGNORECASE)


# ------------------------------------------------------------ cited records

# LaTeX accent commands `clean_bibtex_str`'s table misses in their braced
# argument form (`\"{o}`, `{\v{c}}`, `\'{i}`), as combining marks.
_ACCENTS = {"'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303",
            "=": "\u0304", ".": "\u0307", "u": "\u0306", "v": "\u030c", "H": "\u030b",
            "c": "\u0327", "k": "\u0328", "r": "\u030a"}
_ACCENT_RE = re.compile(r"""\\(['`^"~=.]|[uvHckr](?![A-Za-z]))\s*\{\s*\\?([A-Za-z])\s*\}""")


def latex_text(value) -> str:
    """A BibTeX value as text: accent commands as letters, braces gone
    (`clean_bibtex_str`, after composing the braced-argument accents it
    misses), whitespace collapsed."""
    if not isinstance(value, str):
        return ""
    s = _ACCENT_RE.sub(
        lambda m: unicodedata.normalize("NFC", m.group(2) + _ACCENTS[m.group(1)]),
        value)
    return " ".join(clean_bibtex_str(s).split())


def _name_text(name: str) -> str:
    """One name decoded; a wholly braced name (a body) stays braced."""
    name = name.strip()
    if name.startswith("{") and name.endswith("}") and bib_build._balanced(name[1:-1]):
        inner = name[1:-1]
        # `{\"{O}}` is an accented letter; `{{\"{O}}sterreichisches Institut}`
        # a body whose first letter is accented.
        if (inner.startswith("\\") or inner.startswith("{\\")) and " " not in latex_text(inner):
            return latex_text(name)
        return "{" + latex_text(inner) + "}"
    return latex_text(name)


def _names(field) -> tuple[list[str], bool]:
    """(decoded names, complete): `and others` cuts the list short."""
    names = [_name_text(n) for n in split_author_list(field or "")]
    return _cut_et_al([n for n in names if n])


def _cut_et_al(names: list[str]) -> tuple[list[str], bool]:
    if names and names[-1].strip().lower() in _ET_AL:
        return names[:-1], False
    return names, True


def _year(value) -> str | None:
    if value is None:
        return None
    return bib_build._year(str(value)) or bib_build._first_year(str(value))


def _doi(value) -> str | None:
    """The cited DOI, normalized, or None when it is not DOI-shaped. Unlike
    `bib_build._doi`, a review notice's DOI stays the cited DOI: it is what
    the bib says, and the check reports it (`REVIEW_NOTICE`)."""
    d = normalize_doi(" ".join(str(value).split())) if value else ""
    return d if DOI_SHAPE.fullmatch(d) else None


def _blank_cited() -> dict:
    return {"title": None, "authors": [], "editors": [], "authors_complete": False,
            "year": None, "doi": None, "doi_raw": None, "venue": None, "publisher": None,
            "edition": None, "entry_type": None, "unresolved": []}


def cited_from_input(item: dict) -> dict:
    """A citation given as `{title, author, authors, year, doi, venue}`:
    `author` is the first author (the full name as cited, or a surname),
    `authors` the whole list (a trailing "et al." makes it incomplete)."""
    c = _blank_cited()
    c["title"] = latex_text(item.get("title")) or None
    authors = item.get("authors")
    if isinstance(authors, list):
        c["authors"], c["authors_complete"] = _cut_et_al(
            [_name_text(a) for a in authors if isinstance(a, str) and a.strip()])
    if not c["authors"]:
        c["authors_complete"] = False
        if isinstance(item.get("author"), str) and item["author"].strip():
            c["authors"] = _names(item["author"])[0][:1]
    c["year"] = _year(item.get("year"))
    if item.get("doi"):
        c["doi_raw"] = str(item["doi"]).strip()
        c["doi"] = _doi(c["doi_raw"])
    c["venue"] = latex_text(item.get("venue")) or None
    return c


def _macro(field: bib_fields.Field, raw: str) -> bool:
    """Does the field's value hold a bare macro name, alone or concatenated
    (`{Proc.} # conf`)? Digits alone are a number (`year = 2016`), not a
    macro. Pieces are read by `bib_fields`' own piece reader."""
    span = raw[field.value_start:field.value_end]
    i = 0
    while i < len(span):
        ch = span[i]
        if ch.isspace() or ch == "#":
            i += 1
            continue
        try:
            piece = bib_fields._read_piece(span, i)
        except Exception:  # noqa: BLE001 - an unclosed piece: not a macro question
            return False
        if piece is None:
            return False
        if ch not in "{\"" and not piece[0].isdigit():
            return True
        i = piece[1]
    return False


def cited_from_entry(entry: dict) -> dict:
    """A parsed bib entry (`parse_bibtex_entries`' shape) as a citation."""
    raw = entry.get("raw") or ""
    macros = {f.name.lower() for f in bib_fields.iter_fields(raw) if _macro(f, raw)}
    fields = {k: v for k, v in (entry.get("fields") or {}).items() if k not in macros}
    c = _blank_cited()
    c["unresolved"] = sorted(macros & _AUDITED)
    c["entry_type"] = (entry.get("entry_type") or "").lower() or None
    c["title"] = latex_text(fields.get("title")) or None
    c["authors"], c["authors_complete"] = _names(fields.get("author"))
    c["editors"], _ = _names(fields.get("editor"))
    if not c["authors"]:
        c["authors_complete"] = False
    c["year"] = _year(fields.get("year")) or _year(fields.get("date"))
    if fields.get("doi"):
        c["doi_raw"] = fields["doi"].strip()
        c["doi"] = _doi(c["doi_raw"])
    if c["entry_type"] in _CHAPTER_TYPES:
        c["venue"] = latex_text(fields.get("booktitle")) or None
    elif c["entry_type"] == "book":
        c["venue"] = None
    else:
        c["venue"] = latex_text(fields.get("journal") or fields.get("journaltitle")) or None
    c["publisher"] = latex_text(fields.get("publisher")) or None
    c["edition"] = latex_text(fields.get("edition")) or None
    return c


def skip_reason(entry: dict, cited: dict) -> str | None:
    """Why a bib entry is not checked, or None."""
    fields = entry.get("fields") or {}
    etype = cited["entry_type"]
    if etype == "online":
        return "a web page (@online): CrossRef cannot judge it"
    if etype == "misc" and (fields.get("url") or "http" in (fields.get("howpublished") or "")) \
            and not fields.get("doi") and not fields.get("eprint"):
        return "a web page (@misc with a url and no DOI): CrossRef cannot judge it"
    eprint = (fields.get("eprint") or "").strip()
    arxiv = ((fields.get("archiveprefix") or fields.get("eprinttype") or "").strip().lower()
             == "arxiv" or _ARXIV_ID.fullmatch(eprint))
    if eprint and arxiv and not fields.get("doi") and not (
            fields.get("journal") or fields.get("journaltitle") or fields.get("booktitle")):
        return "an arXiv preprint (eprint, no DOI): arXiv preprints are not in CrossRef"
    if fields.get("crossref") and not (cited["title"] and cited["authors"]):
        return ("inherits its title or author through crossref = {...}: "
                "check the parent entry")
    if not cited["title"]:
        if "title" in cited["unresolved"]:
            return "the title is a macro (@string), which is not expanded"
        return "no title"
    return None


# ------------------------------------------------------------------ identity


def _role(c: dict) -> str | None:
    """Whose names identify the work: its authors; its editors only for an
    edited volume that names no author. An editor never stands in for an
    author, nor an author for an editor."""
    if c["authors"]:
        return "authors"
    if c["editors"] and c["entry_type"] in _VOLUME_TYPES:
        return "editors"
    return None


def _first_cited(c: dict) -> str | None:
    role = _role(c)
    return c[role][0] if role else None


def _first_record(c: dict, rec: dict) -> str | None:
    """The record's first person in the citation's role (`_role`)."""
    people = rec.get(_role(c) or "authors") or []
    return people[0] if people else None


def _titles_agree(c: dict, rec: dict) -> bool:
    t_c, t_r = c["title"] or "", rec.get("title") or ""
    return bool(title_key(t_c) and title_key(t_r)) and (
        title_key(t_c) == title_key(t_r) or titles_differ_by_subtitle(t_c, t_r))


def compare_identity(c: dict, rec: dict) -> str:
    """`same`, `title_differs`, `author_differs` (titles agree), or
    `unknown` (a title or a first author missing on one side)."""
    t_c, t_r = c["title"] or "", rec.get("title") or ""
    if not title_key(t_c) or not title_key(t_r):
        return "unknown"
    if title_key(t_c) != title_key(t_r) and not titles_differ_by_subtitle(t_c, t_r):
        return "title_differs"
    p_c, p_r = _first_cited(c), _first_record(c, rec)
    if not p_c or not p_r:
        return "unknown"
    return "same" if bib_build._same_first_author(p_c, p_r) else "author_differs"


# --------------------------------------------------------------------- audit


def _surname(name: str) -> str:
    return first_author_surname(name, "") or name


def _pub_year(rec: dict) -> str | None:
    """The record's publication year: none for a CrossRef year taken from
    its registration (`created`) date. The one year ranking, the retry, the
    competition and the audit read."""
    if rec.get("year_basis") == "created":
        return None
    return rec.get("year") or None


def _is_volume(c: dict, rec: dict) -> bool:
    """Can the record be another edition or printing of the cited work: a
    volume cited, a volume found for a generic citation, or a chapter cited
    with an edition?"""
    etype = c["entry_type"]
    return (etype in _VOLUME_TYPES
            or (etype in (None, "misc", "unpublished")
                and rec.get("bibtex_type") in _VOLUME_TYPES)
            or (etype in _CHAPTER_TYPES and bool(c["edition"])))


def _withhold(a: dict, fields, note: str) -> None:
    """Move `fields` of an audit to `unchecked`, with a note."""
    a["same"] = [f for f in a["same"] if f not in fields]
    a["differs"] = [d for d in a["differs"] if d["field"] not in fields]
    a["unchecked"] += [f for f in fields if f not in a["unchecked"]]
    a["notes"].append(note)


def audit(c: dict, rec: dict, source: str, doi_doubt: str | None = None,
          by_doi: bool = False) -> dict:
    """The field audit of a citation against a record already known to be
    the cited work. `doi_doubt` says why the cited DOI was not settled (its
    lookup was down or rejected, it is not registered, or its record could
    not be compared): a DOI that differs is then `unchecked`, never a
    correction. `by_doi`: the record is the cited DOI's own, so a venue that
    differs is a correction; a record found by title may be a reprint, so
    its venue is `unchecked`."""
    same, differs, unchecked, notes = [], [], [], []

    def diff(name, cited, record, note=None):
        d = {"field": name, "cited": cited, "record": record, "source": source}
        if note:
            d["note"] = note
        differs.append(d)

    t_c, t_r = c["title"] or "", rec.get("title") or ""
    if title_key(t_c) == title_key(t_r):
        same.append("title")
    else:
        unchecked.append("title")
        notes.append(f"the record's title {t_r!r} differs from the cited one only by a "
                     "subtitle, so the title was not compared")

    p_c, p_r = _first_cited(c), _first_record(c, rec)
    if not p_c or not p_r:
        unchecked.append("first_author")
    elif bib_build._same_first_author(p_c, p_r):
        same.append("first_author")
    else:
        diff("first_author", p_c, p_r)

    rec_authors = rec.get("authors") or []
    if not c["authors"] or not rec_authors:
        unchecked.append("authors")
    elif source != "crossref":
        unchecked.append("authors")
        notes.append(f"author list from {SOURCE_NAMES.get(source, source)}, not compared: "
                     "these databases can list contributors who are not authors")
    elif not c["authors_complete"]:
        if len(c["authors"]) > 1 and (len(c["authors"]) > len(rec_authors) or not all(
                bib_build._same_surname(_surname(a), _surname(b))
                for a, b in zip(c["authors"], rec_authors))):
            diff("authors", "; ".join(c["authors"]) + " et al.", "; ".join(rec_authors))
        else:
            unchecked.append("authors")
    elif len(c["authors"]) != len(rec_authors) or not all(
            bib_build._same_surname(_surname(a), _surname(b))
            for a, b in zip(c["authors"], rec_authors)):
        diff("authors", "; ".join(c["authors"]), "; ".join(rec_authors))
    else:
        same.append("authors")

    y_c, y_r = c["year"], _pub_year(rec)
    edition = (f"the citation names edition {c['edition']}, which the record does not "
               "state, so the year and the DOI were not compared" if c["edition"] else None)
    doi_doubt = doi_doubt or edition
    if edition:
        unchecked.append("year")
        notes.append(edition)
    elif rec.get("year") and not y_r:
        unchecked.append("year")
        notes.append("CrossRef's year comes from its registration date only, "
                     "not a publication date")
    elif not y_c or not y_r:
        unchecked.append("year")
    elif y_c == y_r:
        same.append("year")
    elif _is_volume(c, rec):
        # One record of a book says nothing about the cited edition.
        unchecked.append("year")
        doi_doubt = doi_doubt or ("the record's DOI may belong to another printing or "
                                  "edition, so the DOI was not compared")
        why = (f"the record's year {y_r} is later than the cited {y_c}: the record may be a "
               "later printing or edition, and the cited year may be the first edition's"
               if int(y_c) < int(y_r) else
               f"the record's year {y_r} is earlier than the cited {y_c}: the cited year may "
               "be a later printing's or edition's")
        notes.append(why)
    elif abs(int(y_c) - int(y_r)) == 1:
        basis = rec.get("year_basis")
        unchecked.append("year")
        notes.append(f"the record's year {y_r} is one year from the cited {y_c}: they may be "
                     "the online-first and the print year of one publication, so the year "
                     "was not compared" + (f" (the record's year is its {basis} date)"
                                           if basis else ""))
    else:
        diff("year", y_c, y_r)

    _audit_venue(c, rec, same, unchecked, diff, notes, by_doi)

    d_c, d_r = c["doi"], (rec.get("doi") or "").lower() or None
    if not d_r or not c["doi_raw"]:
        unchecked.append("doi")
    elif source != "crossref":
        unchecked.append("doi")
        notes.append(f"DOI from {SOURCE_NAMES.get(source, source)}, not compared: only "
                     "CrossRef's DOIs are compared (these databases can give a preprint's "
                     "or another version's DOI)")
    elif d_c and d_c.lower() == d_r:
        same.append("doi")
    elif doi_doubt:
        unchecked.append("doi")
        notes.append(doi_doubt)
    elif not d_c:
        diff("doi", c["doi_raw"], d_r, "the cited value is not a DOI")
    else:
        diff("doi", d_c, d_r)
    return {"same": same, "differs": differs, "unchecked": unchecked, "notes": notes}


def _audit_venue(c, rec, same, unchecked, diff, notes, by_doi=False):
    etype = c["entry_type"]
    if etype == "book" or (etype is None and c["publisher"]):
        cited, record = c["publisher"], rec.get("publisher")
        name, key = "publisher", normalize_journal
    else:
        cited, record = c["venue"], rec.get("venue")
        name = "booktitle" if etype in _CHAPTER_TYPES else ("journal" if etype else "venue")
        key = venue_key
        if etype is None and rec.get("bibtex_type") == "book":
            record, key = rec.get("publisher"), normalize_journal
    unresolved = {"publisher": "publisher", "booktitle": "booktitle"}.get(name)
    if unresolved in c["unresolved"] or (name == "journal" and (
            "journal" in c["unresolved"] or "journaltitle" in c["unresolved"])):
        unchecked.append("venue")
        return
    if not cited or not record:
        unchecked.append("venue")
    elif key(cited) and key(cited) == key(record):
        same.append("venue")
    elif key is normalize_journal:
        # CrossRef's publisher is its member's name, often with a place or an
        # imprint run into it ("Oxford University PressOxford"): a different
        # spelling is no evidence of a wrong publisher.
        unchecked.append("venue")
        notes.append(f"the record names the publisher {record!r}; publisher names are "
                     "not compared beyond an exact match")
    elif not by_doi:
        unchecked.append("venue")
        notes.append(f"the record names the {name} {record!r}: found by title, it may be "
                     "a reprint in another venue, so the venue was not compared")
    else:
        diff("venue", cited, record, f"compared as {name}")


# -------------------------------------------------------------- one citation


def _summary(rec: dict, source: str) -> dict:
    return {"source": source, "title": rec.get("title"),
            "authors": (rec.get("authors") or rec.get("editors") or [])[:10],
            "year": rec.get("year"), "venue": rec.get("venue"),
            "publisher": rec.get("publisher"), "doi": rec.get("doi"),
            "type": rec.get("bibtex_type")}


def _norm(source: str, raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    return bib_build.normalize(source, raw)


def _doi_of(rec: dict) -> str:
    return (rec.get("doi") or "").lower()


class _OutOfTime(Exception):
    """The deadline passed before an entry's next lookup."""


def _competing(hits: list) -> bool:
    """Two hits with different DOIs that are not one publication: their
    publication years more than one apart, or either unknown (a missing year
    is no evidence that they are one version)."""
    for i, (_, a) in enumerate(hits):
        for _, b in hits[i + 1:]:
            if not (_doi_of(a) and _doi_of(b)) or _doi_of(a) == _doi_of(b):
                continue
            ya, yb = _pub_year(a), _pub_year(b)
            if not (ya and yb) or abs(int(ya) - int(yb)) > 1:
                return True
    return False


_SOURCE_RANK = {"crossref": 0, "s2": 1, "openalex": 2}


def _names_of(sources) -> str:
    names = [SOURCE_NAMES.get(s, s) for s in sorted(sources, key=lambda s: _SOURCE_RANK.get(s, 9))]
    return ", ".join(names)


def _version(rec: dict, source: str) -> str:
    return f"{rec.get('year') or 'no year'}, {rec.get('doi') or SOURCE_NAMES.get(source, source)}"


def check_one(c: dict, *, lookups=record_lookup, fallback: bool = True,
              out_of_time: Callable[[], bool] | None = None) -> dict:
    """The verdict for one citation (`cited_from_input` / `cited_from_entry`).
    `out_of_time` is asked before every lookup after the first; True raises
    `_OutOfTime`."""
    answered: set = set()
    unavailable: dict = {}
    rejected: set = set()
    notes: list = []
    last: dict = {"asked": 0, "status": None}
    base = {"cited": {"title": c["title"], "first_author": _first_cited(c), "year": c["year"],
                      "doi": c["doi_raw"], "venue": c["venue"] or c["publisher"]}}

    def ask(fn: Callable, source: str):
        """fn(), with None for a not-found, a rejected request or an outage;
        `last["status"]` tells them apart. A rejected request is no answer:
        the source is `rejected`, never `answered`."""
        if last["asked"] and out_of_time is not None and out_of_time():
            raise _OutOfTime
        last["asked"] += 1
        try:
            value = fn()
        except LookupUnavailable as exc:
            unavailable.setdefault(exc.source or source, exc.detail)
            last["status"] = "down"
            return None
        except LookupRejected:
            rejected.add(source)
            notes.append(f"{SOURCE_NAMES.get(source, source)} rejected the request")
            last["status"] = "rejected"
            return None
        answered.add(source)
        last["status"] = "ok"
        return value

    def finish(verdict, detail, **extra):
        out = {**base, "verdict": verdict, "detail": detail,
               "notes": list(dict.fromkeys(notes)),
               "sources_answered": sorted(answered, key=lambda s: _SOURCE_RANK.get(s, 9)),
               "unavailable": sorted(unavailable),
               "rejected": sorted(rejected, key=lambda s: _SOURCE_RANK.get(s, 9))}
        out.update(extra)
        return out

    def unasked() -> set:
        """The sources that could not be asked or refused a request."""
        return set(unavailable) | rejected

    def found(rec, source, how, doi_doubt=None, by_doi=False, version_doubt=None):
        a = audit(c, rec, source, doi_doubt, by_doi)
        if version_doubt:
            _withhold(a, ("year", "venue", "doi"), version_doubt)
        verdict = "corrections" if a["differs"] else "confirmed"
        notes.extend(a["notes"])
        detail = (f"identified in {SOURCE_NAMES.get(source, source)} {how}"
                  + ("; " + "; ".join(f"{d['field']}: cited {d['cited']!r}, record "
                                       f"{d['record']!r}" for d in a["differs"])
                     if a["differs"] else ""))
        return finish(verdict, detail, source=source, record=_summary(rec, source),
                      same=a["same"], differs=a["differs"], unchecked=a["unchecked"])

    def doi_other(detail, s=None, r=None):
        """`doi_other_work`; with the cited work's record found, its audit
        (the DOI aside) and, when the audit compared it, its DOI."""
        extra = {"record": _summary(doi_rec, "crossref")}
        if r is not None:
            a = audit(c, r, s)
            if far(r):
                _withhold(a, ("year", "venue", "doi"), FAR_NOTE)
            notes.extend(a["notes"])
            extra.update(found=_summary(r, s), same=[f for f in a["same"] if f != "doi"],
                         differs=[d for d in a["differs"] if d["field"] != "doi"],
                         unchecked=[f for f in a["unchecked"] if f != "doi"])
            if any(d["field"] == "doi" for d in a["differs"]):
                extra["doi_correction"] = _doi_of(r)
                detail += f"; the cited work was found with the DOI {_doi_of(r)}"
        return finish("doi_other_work", detail, **extra)

    def resolve(hits, bad_dois):
        """The identity hits read as one publication: ("ok", source, record),
        ("other_kind", source, record) when every hit is another kind of
        publication than the cited one, or ("competing", hits). A hit of
        another kind, or carrying such a hit's DOI (S2 and OpenAlex name no
        type), never stands for the cited publication."""
        bad = set(bad_dois) | {_doi_of(r) for _, r in hits if _kind_conflict(c, r)}
        bad.discard("")
        fit = [(s, r) for s, r in hits if not _kind_conflict(c, r) and _doi_of(r) not in bad]
        if not fit:
            return ("other_kind",) + _pick(hits, c)
        others = [h for h in hits if h not in fit]
        if _competing(fit):
            close = [h for h in fit if _near_year(h[1], c)]
            if not close or _competing(close):
                return ("competing", fit)
            others += [h for h in fit if h not in close]
            fit = close
        if others:
            notes.append("other versions with this title and first author: "
                         + "; ".join(dict.fromkeys(_version(r, s) for s, r in others)))
        return ("ok",) + _pick(fit, c)

    # The cited DOI's record: settled (audited at once), or `doi_state`
    # "other" (another work), "author" (this exact title by another first
    # author), "kind" (this title and first author, another kind of
    # publication), "unsettled" (this title, no first person to compare) or
    # "down" (not asked); the title search decides the rest.
    doi_state, doi_rec, bad_dois = None, None, set()
    if c["doi"] and is_review_notice_doi(c["doi"]) \
            and "choice" not in title_key(c["venue"] or "").split():
        # Cited for a work that is not the notice itself: the notice's
        # record has no author, so the title search decides as before.
        notes.append(REVIEW_NOTICE.format(c["doi"]))
    if c["doi"]:
        rec = _norm("crossref", ask(lambda: lookups.crossref_by_doi(c["doi"]), "crossref"))
        if last["status"] in ("down", "rejected"):
            doi_state = last["status"]
        elif rec is None:
            doi_state = "unregistered"
            notes.append(UNREGISTERED.format(c["doi"]))
        else:
            rel = compare_identity(c, rec)
            key_c = title_key(c["title"] or "")
            exact = key_c == title_key(rec.get("title") or "") and len(key_c.split()) >= 2
            if rel == "same" and not _kind_conflict(c, rec):
                return found(rec, "crossref", "by the cited DOI", by_doi=True)
            if rel == "same":
                doi_state, doi_rec = "kind", rec
                bad_dois.add(c["doi"].lower())
            elif rel == "author_differs" and exact:
                doi_state, doi_rec = "author", rec
            elif rel in ("title_differs", "author_differs"):
                doi_state, doi_rec = "other", rec
            else:
                if _titles_agree(c, rec):
                    doi_state, doi_rec = "unsettled", rec
                notes.append("the DOI's CrossRef record lacks a title or first author "
                             "to compare, so the title was searched")
    elif c["doi_raw"]:
        notes.append(f"the doi field {c['doi_raw']!r} is not a DOI")

    if not c["title"]:
        return finish("inconclusive", "no title to search by")

    surname = first_author_surname(_first_cited(c) or "", "") or None
    candidates: list = []
    retry_status = None
    first = _norm("crossref", ask(lambda: lookups.crossref_search(c["title"], surname, None),
                                  "crossref"))
    if first is not None:
        candidates.append(("crossref", first))
        y1 = _pub_year(first)
        if (c["year"] and y1 and abs(int(y1) - int(c["year"])) > 1
                and compare_identity(c, first) == "same"):
            # CrossRef answers with its one best match: a reprint or a later
            # edition can outrank the cited version. Ask once more within the
            # cited year +/-1; the first answer stays a candidate.
            rec2 = _norm("crossref", ask(
                lambda: lookups.crossref_search(c["title"], surname, c["year"]), "crossref"))
            retry_status = last["status"]
            if rec2 is not None and (_doi_of(rec2) != _doi_of(first)
                                     or rec2.get("year") != first.get("year")):
                candidates.append(("crossref", rec2))
    if fallback:
        for source, fn in (("s2", lookups.s2_title_search),
                           ("openalex", lookups.openalex_title_search)):
            hits = ask(lambda fn=fn: fn(c["title"], None), source)
            if isinstance(hits, list):
                candidates.extend((source, _norm(source, h)) for h in hits if isinstance(h, dict))
    candidates = [(s, r) for s, r in candidates if r is not None]

    def far(r) -> bool:
        """Was the year-window retry asked, and is `r` still more than a
        year from the cited year?"""
        return retry_status is not None and _year_gap(r, c) > 1

    def retry_unanswered(r) -> bool:
        return far(r) and retry_status != "ok"

    rels = [(s, r, compare_identity(c, r)) for s, r in candidates]
    hits = [(s, r) for s, r, rel in rels if rel == "same"]
    res = resolve(hits, bad_dois) if hits else None
    if doi_rec is not None and doi_state != "other":
        rels.append(("crossref", doi_rec, "unknown"))

    if doi_state in ("other", "author", "kind"):
        who = _first_record(c, doi_rec)
        detail = (f"the DOI {c['doi']} is registered to "
                  + {"other": "another work", "author": "a work of this title by another "
                     "first author", "kind": "another publication with this title and first "
                     f"author, a {doi_rec.get('bibtex_type')}"}[doi_state]
                  + f": {doi_rec.get('title')!r}" + (f" by {who}" if who else "")
                  + (f" ({doi_rec.get('year')})" if doi_rec.get("year") else ""))
        if res and res[0] == "ok" and not (retry_unanswered(res[2])):
            _, s, r = res
            if _doi_of(r) == c["doi"].lower():
                return finish("inconclusive", "the databases disagree about the record of the "
                              "cited DOI", candidates=[_summary(doi_rec, "crossref"),
                                                       _summary(r, s)])
            return doi_other(detail, s, r)
        if doi_state == "other":
            return doi_other(detail)
        if unasked():
            return finish("could_not_check", f"{detail}; the cited work could not be looked "
                          f"for, since {_names_of(unasked())} could not be asked; run the "
                          "check again later", candidates=[_summary(doi_rec, "crossref")])
        if doi_state == "author" and not res:
            a = audit(c, doi_rec, "crossref")
            if "year" in a["same"] and "venue" in a["same"] and not far(doi_rec):
                # No work of the cited author has this title, and the DOI's
                # record agrees on title, year and venue: the first author
                # is the citation's error.
                return found(doi_rec, "crossref", "by the cited DOI, its exact title, year "
                             "and venue (no work of this title by the cited first author "
                             "was found)", by_doi=True)
        return finish("inconclusive", detail + "; the cited publication was not established",
                      candidates=[_summary(doi_rec, "crossref")]
                      + [_summary(r, s) for s, r in hits])

    if res:
        if res[0] == "competing":
            return finish("inconclusive", "several different works match the title and "
                          "first author", candidates=[_summary(r, s) for s, r in res[1]])
        _, s, r = res
        if res[0] == "other_kind":
            return finish("inconclusive", f"the record found is a "
                          f"{r.get('bibtex_type') or 'publication of another kind'} of "
                          f"{r.get('year')} (perhaps a reprint), not the cited "
                          f"{c['entry_type']}", candidates=[_summary(r, s) for s, r in hits])
        if retry_unanswered(r):
            return finish("could_not_check", "CrossRef could not be asked for a version in "
                          "the cited year, so the version found may be a reprint or a later "
                          "edition; run the check again later", candidates=[_summary(r, s)])
        doubt = {"down": "the cited DOI could not be looked up in CrossRef, so it was not "
                         "compared",
                 "rejected": "CrossRef rejected the lookup of the cited DOI, so it was not "
                             "compared",
                 "unregistered": UNREGISTERED.format(c["doi"]),
                 "unsettled": "the cited DOI's CrossRef record has this title but no first "
                              "author to compare, so the DOI was not compared"}.get(doi_state)
        return found(r, s, "by title and first author", doubt,
                     version_doubt=FAR_NOTE if far(r) else None)

    if unasked():
        return finish("could_not_check", f"could not ask {_names_of(unasked())}"
                      + (f" ({_names_of(rejected)} rejected the request)" if rejected else "")
                      + "; run the check again later",
                      candidates=[_summary(r, s) for s, r, rel in rels if rel != "title_differs"])
    near = [(s, r, rel) for s, r, rel in rels if rel in ("author_differs", "unknown")]
    if near:
        why = ("the first author differs" if any(rel == "author_differs" for *_, rel in near)
               else "a first author is missing, and a title alone does not establish identity")
        return finish("inconclusive", f"a record with this title was found, but {why}",
                      candidates=[_summary(r, s) for s, r, _ in near])
    if fallback:
        detail = f"no acceptable match in {_names_of(answered)}"
    else:
        detail = "not in CrossRef (no acceptable match there; other databases were not asked)"
    return finish("not_found", detail)


REVIEW_NOTICE = ("the cited DOI {} is a CHOICE review notice's; unless the entry is "
                 "that review, it is not the work's own DOI")
UNREGISTERED = ("the cited DOI {} is not registered with CrossRef, not compared (it may be "
                "another agency's, such as DataCite's)")
FAR_NOTE = ("CrossRef has no version of this work within a year of the cited year: the "
            "record found may be a reprint or a later version, so its year, venue and DOI "
            "were not compared")


def _year_gap(rec: dict, c: dict) -> int:
    y = _pub_year(rec)
    if not (y and c["year"]):
        return 9999
    return abs(int(y) - int(c["year"]))


def _near_year(rec: dict, c: dict) -> bool:
    return _year_gap(rec, c) <= 1


def _pick(hits: list, c: dict):
    """An exact title before a subtitle-only one (S2 lists a book's
    "Frontmatter" as a title), then one in the cited venue, then CrossRef, then the hit nearest the cited
    year, then source order."""
    key_c = title_key(c["title"] or "")
    venue_c = venue_key(c["venue"]) if c["venue"] else None
    return min(hits, key=lambda h: (title_key(h[1].get("title") or "") != key_c,
                                    not venue_c or venue_key(h[1].get("venue") or "") != venue_c,
                                    h[0] != "crossref", _year_gap(h[1], c),
                                    _SOURCE_RANK.get(h[0], 9)))


_KIND = {"article": "article", "incollection": "chapter", "inproceedings": "chapter",
         "inbook": "chapter", **{t: "volume" for t in _VOLUME_TYPES}}


def _kind_conflict(c: dict, rec: dict) -> bool:
    """Is the record another kind of publication than the cited one (an
    article, a chapter, a volume), whatever the years: an article cited, its
    reprint as a chapter found? Only when both types are known; S2 and
    OpenAlex records carry none."""
    a, b = _KIND.get(c["entry_type"] or ""), _KIND.get(rec.get("bibtex_type") or "")
    return bool(a and b and a != b)


# ------------------------------------------------------------------ the runs


def _counts(results: list) -> dict:
    out = {v: 0 for v in VERDICTS}
    for r in results:
        out[r["verdict"]] = out.get(r["verdict"], 0) + 1
    return {k: v for k, v in out.items() if v}


def check_cites(items: list, *, lookups=record_lookup, max_seconds: float = DEFAULT_MAX_SECONDS,
                clock: Callable[[], float] = time.time) -> dict:
    results = []
    start = clock()
    with record_lookup.circuit_breaker():
        for i, item in enumerate(items):
            c = cited_from_input(item)
            label = item.get("id", i + 1)
            late = lambda: clock() - start > max_seconds  # noqa: E731
            if results and late():
                results.append({"id": label, "verdict": "unchecked_time",
                                "detail": "not reached within --max-seconds; run again"})
                continue
            try:
                results.append({"id": label, **check_one(c, lookups=lookups, fallback=True,
                                                         out_of_time=late)})
            except _OutOfTime:
                results.append({"id": label, "verdict": "unchecked_time",
                                "detail": "not finished within --max-seconds; run again"})
    return {"mode": "cite", "results": results, "counts": _counts(results),
            "unchecked_time": [r["id"] for r in results if r["verdict"] == "unchecked_time"]}


def _line_of(text: str, raw: str, start: int) -> tuple[int, int]:
    at = text.find(raw, start)
    if at < 0:
        return 0, start
    return text.count("\n", 0, at) + 1, at + len(raw)


def check_bib(path, *, lookups=record_lookup, fallback: bool = False,
              max_seconds: float = DEFAULT_MAX_SECONDS,
              clock: Callable[[], float] = time.time) -> tuple[dict, int]:
    """(report, exit code) for a .bib file."""
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        return {"mode": "bib", "file": str(path), "error": f"cannot read the file: {exc}"}, 2
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        errs = bib_validator.check_utf8_encoding(path)
        return {"mode": "bib", "file": str(path),
                "error": "the file is not valid UTF-8: " + "; ".join(errs)}, 2
    parse_errors = bib_validator.check_bibtex_syntax(path) + bib_validator.check_duplicate_keys(text)
    entries = [e for e in parse_bibtex_entries(text)
               if not is_verbatim_block(e.get("raw") or "") and e["entry_type"] not in _NOT_ENTRIES]
    report = {"mode": "bib", "file": str(path), "entries": len(entries),
              "parse_errors": parse_errors, "fallback": fallback}
    if not entries:
        # A file of @string / @comment / @preamble blocks only is a valid,
        # empty bibliography; any other `@` is an entry that could not be read.
        if any("@" in chunk and not is_verbatim_block(chunk)
               for chunk in re.split(r"\n(?=@)", text)):
            report["error"] = "no BibTeX entry could be read from the file"
            return report, 1
        report.update(results=[], counts={}, duplicate_keys=[], unchecked_time=[])
        return report, 0
    seen: dict = {}
    for e in entries:
        seen[e["key"]] = seen.get(e["key"], 0) + 1
    report["duplicate_keys"] = sorted(k for k, n in seen.items() if n > 1)

    results = []
    start = clock()
    pos = 0
    cut = False
    late = lambda: clock() - start > max_seconds  # noqa: E731
    with record_lookup.circuit_breaker():
        for e in entries:
            line, pos = _line_of(text, e["raw"], pos)
            head = {"key": e["key"], "line": line, "entry_type": e["entry_type"]}
            if cut or late():
                cut = True
                results.append({**head, "verdict": "unchecked_time",
                                "detail": "not reached within --max-seconds; run the "
                                          "check again (answers already looked up are "
                                          "cached)"})
                continue
            c = cited_from_entry(e)
            why = skip_reason(e, c)
            if why:
                results.append({**head, "verdict": "skipped", "detail": why})
                continue
            try:
                r = check_one(c, lookups=lookups, fallback=fallback, out_of_time=late)
            except _OutOfTime:
                cut = True
                results.append({**head, "verdict": "unchecked_time",
                                "detail": "not finished within --max-seconds; run the check "
                                          "again"})
                continue
            if c["unresolved"]:
                r["notes"].append("macro values not expanded, so unchecked: "
                                  + ", ".join(c["unresolved"]))
            results.append({**head, **r})
    report["results"] = results
    report["counts"] = _counts(results)
    report["unchecked_time"] = [r["key"] for r in results if r["verdict"] == "unchecked_time"]
    return report, 0


# ----------------------------------------------------------------------- CLI


def _same_path(a: Path, b: Path) -> bool:
    try:
        if a.exists() and b.exists():
            return os.path.samefile(a, b)
        return a.resolve() == b.resolve()
    except OSError:
        return False


def _write_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _fail(message: str, code: int = 2):
    print(dumps({"status": "error", "error": message}))
    sys.exit(code)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Check citations against CrossRef "
                                "(and Semantic Scholar and OpenAlex).")
    sub = p.add_subparsers(dest="mode", required=True)
    c = sub.add_parser("cite", help="check one citation, or a JSON list of them")
    c.add_argument("--title")
    c.add_argument("--author", help="the first author's name as cited (full name, or a surname)")
    c.add_argument("--year")
    c.add_argument("--doi")
    c.add_argument("--venue")
    c.add_argument("--json", dest="json_file",
                   help="a JSON file ('-' for stdin): one object or a list of objects with title, "
                        "author (first author) or authors (the whole list), year, doi, venue")
    b = sub.add_parser("bib", help="check every entry of a .bib file")
    b.add_argument("file")
    b.add_argument("--fallback", action="store_true",
                   help="also ask Semantic Scholar and OpenAlex when CrossRef has no match")
    for sp in (c, b):
        sp.add_argument("--output", help="write the full report here (atomically)")
        sp.add_argument("--max-seconds", type=float, default=DEFAULT_MAX_SECONDS)
        sp.add_argument("--no-cache", action="store_true",
                        help="ask again where the lookup cache holds a not-found")
    return p


def main(argv=None) -> None:
    from dotenv import find_dotenv, load_dotenv
    load_dotenv(find_dotenv(usecwd=True), override=True)
    args = _parser().parse_args(argv)
    inputs: list[Path] = []
    if args.mode == "cite":
        if args.json_file:
            try:
                if args.json_file == "-":
                    items = json.loads(sys.stdin.read())
                else:
                    inputs.append(Path(args.json_file))
                    items = json.loads(Path(args.json_file).read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                _fail(f"cannot read {args.json_file}: {exc}")
            items = items if isinstance(items, list) else [items]
        else:
            items = [{"title": args.title, "author": args.author, "year": args.year,
                      "doi": args.doi, "venue": args.venue}]
        for i, item in enumerate(items, 1):
            if not isinstance(item, dict) or not str(item.get("title") or "").strip():
                _fail(f"citation {i} has no title")
    else:
        inputs.append(Path(args.file))
    out_path = Path(args.output) if args.output else None
    if out_path is not None and any(_same_path(out_path, p) for p in inputs):
        _fail("--output names the input file; choose another path")

    def run():
        if args.mode == "cite":
            return check_cites(items, lookups=LOOKUPS, max_seconds=args.max_seconds), 0
        return check_bib(args.file, lookups=LOOKUPS, fallback=args.fallback,
                         max_seconds=args.max_seconds)

    if args.no_cache:
        with record_lookup.fresh_negatives():
            report, code = run()
    else:
        report, code = run()
    report["status"] = "error" if code else "ok"
    if out_path is not None and code != 2:
        _write_atomic(out_path, report)
        summary = {"status": report["status"], "output": str(out_path),
                   "counts": report.get("counts", {}),
                   "parse_errors": len(report.get("parse_errors", [])),
                   "unchecked_time": len(report.get("unchecked_time", []))}
        if report.get("error"):
            summary["error"] = report["error"]
        print(dumps(summary))
    else:
        print(dumps(report))
    sys.exit(code)


if __name__ == "__main__":
    main()
