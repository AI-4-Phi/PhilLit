"""Build BibTeX entries from API records: the one owner of that job (PL-43).

Verify (`research_verify`) and the bib step (`research_bib`) call this module;
nothing else builds an entry from a fetched record. Pure: no network, no file
I/O, no environment reads.

The accuracy rule this module exists to keep: **every field comes from a
fetched record, and a field no record carries stays absent.** Nothing here
infers a field, an author or a year. Where a choice is open, the module
takes the one that writes fewer fields.

Records are first reduced by `normalize` to one shape, and every other
function takes normalized records. That shape has the eight keys
`title, authors, editors, year, doi, venue, publisher, source`, which are
always present (`None` or `[]` when the record lacks them), plus four more
that `build_fields` and the reissue rule need: `volume, number, pages,
bibtex_type` (`bibtex_type` is CrossRef's `suggested_bibtex_type`, `None` for
every other source), and `series` and `year_basis` (CrossRef) and `date` (web).

Identity comparison uses `bib_identity`'s keys only, bound here as aliases:
`title_key`, `year_key`, `first_author_surname` (editor fallback included),
`ascii_variants`, `normalize_journal` (the publisher fold of the reissue
rule), `titles_differ_by_subtitle` and `normalize_doi` / `DOI_SHAPE`.

Choices that are deliberate (each keeps fewer fields or fewer matches):

* `venue` is a JOURNAL-shaped container only. OpenAlex's `source.name` counts
  only when `source.type == "journal"`: its primary source is often a
  repository (PhilPapers, arXiv) or a book series, which would otherwise
  become an @article's `journal`. S2's venue is dropped for arXiv and when
  `publicationTypes` names neither `JournalArticle` nor `Review`.
* Authors and editors come from ONE record, as a unit (CrossRef when it has
  any names, else the source). S2 and OpenAlex list an edited volume's
  editors as authors; filling `author` from them would turn CrossRef's
  edited book into an authored one.
* Container, volume, number and pages come from one record too (CrossRef
  when matched, else the source), so they describe one volume. `publisher`
  and `series` come from CrossRef only (OpenAlex's is a host-organization
  proxy), and never on an @article.
* No `url` and no `abstract` on an API entry: the abstract is Verify's own
  field and enrichment attests it; a `url` would pull the entry into the
  web-evidence gate. Web entries get `url` from `web_fields`. `date` and
  `urldate` are never written: `bib_validator` reports `date` as BibLaTeX,
  and the barrier owns `urldate`.

The year rules are the researcher's, as code: CrossRef's year for a matched
work, except the REISSUE rule -- a @book whose CrossRef year is later than a
year another record attests for the same title and the same publisher takes
the earlier year (a paperback reissue). A chapter (@incollection,
@inproceedings) keeps its book's year: back-dating it to the original
article would contradict the `booktitle` beside it (a REPRINTED chapter,
whose source year is earlier than its book's, therefore matches and keeps
the book's year). Years ONE apart, or any gap when CrossRef's DOI is the
source record's own, with title and surname agreeing, are an online-first
pair. For years one apart the later year is the citation year, because
CrossRef's earliest date is the online one -- unless CrossRef's `year_basis`
is in `metadata_cleaner`'s version-of-record set (bound here as
`VERSION_OF_RECORD_BASES`): then CrossRef's year is the citation year. A wider
gap (same DOI) follows the same rule: the later source year unless CrossRef's
year has a version-of-record basis. CrossRef titles and containers are read with HTML
tags stripped and entities decoded (a double-escaped no-break space too).
Surnames agree under `_same_surname`, which also folds one name written two
ways (`El Kassar` / `Kassar`, `Al-Anezi` / `Alanezi`, `Mızrak` / `Mizrak`).
With titles equal under `title_key`, authors also agree under
`authors_agree_same_title`: a compound surname cut to its last word
(`Gonzales Rose` / `Rose`) with agreeing given names, or the same people in
another order. `_same_surname` itself stays strict, since
`doi_names_two_works` binds it for DOI merges (PL-80). A matched work whose
CrossRef authors are family-only takes the source's list when every braced
name passes `braced_person` (`{Kristie Dotson}`, not `{World Health
Organization}`) and the two lists name the same people (`same_roster`; PL-83).
Every written value, from any source, goes through one escaping path (`_written`): `& % #` LaTeX-escaped,
except in `doi` and `url`.
"""
from __future__ import annotations

import functools
import hashlib
import html
import itertools
import json
import os
import re
import string
import sys
import unicodedata
from pathlib import Path

from pybtex.database import Person

_hook_dir = Path(__file__).resolve().parent.parent.parent.parent / "hooks"
sys.path.insert(0, str(_hook_dir))
from bib_identity import (DOI_SHAPE, ascii_variants,  # noqa: E402
                          first_author_surname, is_review_notice_doi, normalize_doi,
                          normalize_journal, split_author_list, title_key,
                          titles_differ_by_subtitle, year_key)
# The CrossRef date fields whose year IS the citation year: the cleaner's own
# set (an alias, not a copy), so the two can never disagree on a year.
from metadata_cleaner import \
    _VERSION_OF_RECORD_BASES as VERSION_OF_RECORD_BASES  # noqa: E402
# The validator's own escape table decodes what it would refuse (PL-89).
from bib_validator import decode_latex_escapes  # noqa: E402

sys.path.pop(0)

OUTCOMES = ("matched", "source_only", "conflict", "no_match",
            "insufficient_identity")

SOURCES = ("s2", "openalex", "core", "crossref", "web")

# Types whose container is a booktitle; they keep their book's year.
_CHAPTER_TYPES = ("incollection", "inproceedings")
# Types that carry a publisher (from CrossRef only).
_PUBLISHER_TYPES = ("book", "incollection", "inproceedings", "techreport",
                    "phdthesis")
# S2 publication types under which its venue is a journal.
_S2_JOURNAL_TYPES = {"JournalArticle", "Review"}
# Repositories, never a journal (compared under title_key).
_REPOSITORY_VENUES = {"arxiv", "arxiv org"}

_YEAR_RE = re.compile(r"[0-9]{4}")
_FIRST_YEAR_RE = re.compile(r"(?<![0-9])[0-9]{4}(?![0-9])")
_AND_WORD_RE = re.compile(r"\band\b", re.IGNORECASE)
_KEY_RE = re.compile(r"""[^\s,{}()="#%'~\\]+""")
_TYPE_RE = re.compile(r"[A-Za-z]+")
_FIELD_NAME_RE = re.compile(r"[a-z][a-z0-9_-]*")
_NEWLINE_RUN_RE = re.compile(r"\s*[\r\n]+\s*")

# Field order of `entry_text`; the rest follow alphabetically.
FIELD_ORDER = ("author", "editor", "title", "journal", "booktitle", "year",
               "volume", "number", "pages", "publisher", "doi", "url",
               "urldate", "note", "keywords")


# --- small value helpers ---------------------------------------------------------

def _text(value) -> str | None:
    """A non-empty whitespace-collapsed string, or None."""
    if value is None or isinstance(value, (dict, list)):
        return None
    s = " ".join(str(value).split())
    return s or None


def _year(value) -> str | None:
    """A four-ASCII-digit year, or None. Anything else is no year."""
    if value is None:
        return None
    y = year_key(value)
    return y if _YEAR_RE.fullmatch(y) else None


def _first_year(date) -> str | None:
    """The first four-digit run of a free-text date, or None."""
    s = _text(date)
    if not s:
        return None
    m = _FIRST_YEAR_RE.search(s)
    return m.group(0) if m else None


def _doi(value) -> str | None:
    """A normalized DOI, or None. A review notice's DOI is no DOI here
    (`is_review_notice_doi`): a source that attaches one to a book would
    give the book the notice's identity, CrossRef record and fields."""
    s = _text(value)
    if not s:
        return None
    d = normalize_doi(s)
    return d if DOI_SHAPE.fullmatch(d) and not is_review_notice_doi(d) else None


def _protect(name: str) -> str:
    """Brace a name containing the word `and`, so the author list's own
    separator cannot split it. A name already wholly braced is left alone."""
    if _AND_WORD_RE.search(name) and not (name.startswith("{") and name.endswith("}")):
        return "{" + name + "}"
    return name


def _names(raw) -> list[str]:
    out = []
    for item in raw or []:
        if isinstance(item, dict):
            item = item.get("name")
        s = _text(item)
        if s:
            out.append(_protect(s))
    return out


def _crossref_names(raw) -> list[str]:
    """CrossRef's {family, given} as `Family, Given`. A family-only name of
    several words is an organization (`extract_author_names` puts one there)
    and is braced whole."""
    out = []
    for p in raw or []:
        if not isinstance(p, dict):
            continue
        family, given = _text(p.get("family")), _text(p.get("given"))
        if not family:
            continue
        if given:
            out.append(_protect(f"{family}, {given}"))
        elif " " in family:
            out.append("{" + family + "}" if not family.startswith("{") else family)
        else:
            out.append(family)
    return out


# A tag-shaped run only (`<i>`, `</sub>`, `<span class="x">`), so a title
# with a bare `<` or `>` keeps it.
_HTML_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9:-]*(?:\s[^<>]*)?/?>")
# LaTeX specials an entity can decode to; already-escaped ones are kept.
_LATEX_SPECIAL_RE = re.compile(r"(?<!\\)([&%#])")


# A no-break space entity left after one decoding: CrossRef serves some
# titles double-escaped (measured: `...Study Design&amp;nbsp;`, 10.2139/ssrn.4898213).
_NBSP_ENTITY_RE = re.compile(r"&(?:nbsp|#160|#x0*a0);", re.IGNORECASE)


def _from_html(value) -> str | None:
    """CrossRef's title markup as plain text: tags stripped, entities
    decoded (`<i>Foo</i> &amp; Bar` -> `Foo & Bar`), and a no-break space
    entity still left after that (a double-escaped `&amp;nbsp;`) read as a
    space. Escaping happens once, for every source, when a field is written
    (`_written`)."""
    s = _text(value)
    if not s:
        return None
    return _text(_NBSP_ENTITY_RE.sub(" ", html.unescape(_HTML_TAG_RE.sub("", s))))


# Identifiers are written verbatim: a `%` or `#` in a DOI or URL is part of it.
_VERBATIM_FIELDS = ("doi", "url")


def _written(name: str, value) -> str | None:
    """The one escaping path for every value this module writes, whatever
    its source: a LaTeX diacritic escape a source served decoded to its
    Unicode letter (`decode_latex_escapes`: the bib step's validation
    refuses one, PL-89), and `&`, `%`, `#` LaTeX-escaped unless already
    escaped (so it is idempotent), except in `_VERBATIM_FIELDS`. None for an
    empty or brace-unbalanced value: such a field is left out. title_key
    folds the escape away, so identity comparison is unaffected."""
    value = _text(value)
    if not value or not _balanced(value):
        return None
    if name in _VERBATIM_FIELDS:
        return value
    return _LATEX_SPECIAL_RE.sub(r"\\\1", decode_latex_escapes(value))


def _balanced(value: str) -> bool:
    depth = 0
    for ch in value:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _pages(first, last) -> str | None:
    f, l_ = _text(first), _text(last)
    if f and l_:
        return f"{f}--{l_}"
    return f


# --- normalize ---------------------------------------------------------------------

def _blank(source: str) -> dict:
    return {"title": None, "authors": [], "editors": [], "year": None,
            "doi": None, "venue": None, "publisher": None, "source": source,
            "volume": None, "number": None, "pages": None, "bibtex_type": None}


def normalize(source_name: str, record: dict) -> dict:
    """One record in the common shape (module docstring). `source_name` is
    one of `SOURCES`; the record is the output of S2 `format_paper`, OpenAlex
    `format_work`, CORE `format_work`, CrossRef `format_result`, or a web
    capture's `meta` ({title, authors, date})."""
    if source_name not in SOURCES:
        raise ValueError(f"unknown source: {source_name!r}")
    rec = record or {}
    out = _blank(source_name)
    out["title"] = _text(rec.get("title"))
    if source_name == "s2":
        out["authors"] = _names(rec.get("authors"))
        out["year"] = _year(rec.get("year"))
        out["doi"] = _doi(rec.get("doi"))
        journal = rec.get("journal") if isinstance(rec.get("journal"), dict) else {}
        venue = _text(journal.get("name")) or _text(rec.get("venue"))
        types = rec.get("publicationTypes") or []
        if venue and title_key(venue) in _REPOSITORY_VENUES:
            venue = None
        if venue and types and not (_S2_JOURNAL_TYPES & set(types)):
            venue = None
        out["venue"] = venue
        out["volume"] = _text(journal.get("volume"))
        out["pages"] = _text(journal.get("pages"))
    elif source_name == "openalex":
        out["authors"] = _names(rec.get("authors"))
        out["year"] = _year(rec.get("publication_year"))
        out["doi"] = _doi(rec.get("doi"))
        src = rec.get("source") if isinstance(rec.get("source"), dict) else {}
        if src.get("type") == "journal":
            out["venue"] = _text(src.get("name"))
        out["publisher"] = _text(src.get("publisher"))
        biblio = rec.get("biblio") if isinstance(rec.get("biblio"), dict) else {}
        out["volume"] = _text(biblio.get("volume"))
        out["number"] = _text(biblio.get("issue"))
        out["pages"] = _pages(biblio.get("first_page"), biblio.get("last_page"))
    elif source_name == "core":
        out["authors"] = _names(rec.get("authors"))
        out["year"] = _year(rec.get("year"))
        out["doi"] = _doi(rec.get("doi"))
        out["venue"] = _text(rec.get("journal"))
        out["publisher"] = _text(rec.get("publisher"))
    elif source_name == "crossref":
        out["authors"] = _crossref_names(rec.get("authors"))
        out["editors"] = _crossref_names(rec.get("editors"))
        out["year"] = _year(rec.get("year"))
        out["doi"] = _doi(rec.get("doi"))
        out["title"] = _from_html(rec.get("title"))
        out["venue"] = _from_html(rec.get("container_title"))
        out["publisher"] = _text(rec.get("publisher"))
        out["volume"] = _text(rec.get("volume"))
        out["number"] = _text(rec.get("issue"))
        out["pages"] = _text(rec.get("page"))
        out["bibtex_type"] = _text(rec.get("suggested_bibtex_type"))
        out["series"] = _text(rec.get("series"))
        out["year_basis"] = _text(rec.get("year_basis"))
    else:  # web
        out["authors"] = _names(rec.get("authors"))
        out["date"] = _text(rec.get("date"))
        out["year"] = _first_year(rec.get("date"))
    # A source's LaTeX diacritic escapes are their letters here, as `_written`
    # writes them: a live record compared with a written entry
    # (`record_is_entry`) must not disagree on `G{\"o}del` / `Gödel`.
    for name in ("title", "venue", "publisher", "series"):
        if isinstance(out.get(name), str):
            out[name] = decode_latex_escapes(out[name])
    for name in ("authors", "editors"):
        if out.get(name):
            out[name] = [decode_latex_escapes(x) for x in out[name]]
    return out


# --- identity -------------------------------------------------------------------------

def _surname(rec: dict) -> str:
    return first_author_surname(" and ".join(rec.get("authors") or []),
                                " and ".join(rec.get("editors") or []))


def _surname_words(name: str) -> list[str]:
    """A surname's words for `_same_surname`: dotless `ı` read as `i`,
    accents dropped, then `title_key`'s fold."""
    s = unicodedata.normalize("NFKD", (name or "").replace("ı", "i"))
    return title_key("".join(c for c in s if not unicodedata.combining(c))).split()


# Leading surname particles one record may keep and another drop
# (`El Kassar` / `Kassar`), as `title_key` words.
_SURNAME_PARTICLES = frozenset({
    "el", "al", "de", "del", "della", "di", "da", "du", "des", "van", "von",
    "der", "den", "la", "le", "bin", "ibn", "ben", "abu", "mac", "o"})


def _same_surname(a: str, b: str) -> bool:
    """Do two first-author surnames name one person? Equal under `title_key`
    or `ascii_variants`, or one name written two ways: equal once spaces,
    hyphens and apostrophes are dropped (`Alanezi` / `Al-Anezi`), equal once
    one's leading particles (`_SURNAME_PARTICLES`) are dropped (`Kassar` /
    `El Kassar`; not `Smith` / `Jones Smith`), or equal with dotless `ı`
    read as `i` (`Mızrak` / `Mizrak`). Local to this module: `bib_identity`'s folds are
    unchanged. A name that folds to no words (a CJK name) agrees only by
    the first two tests, so `Deng` / `邓` disagree."""
    ka, kb = title_key(a), title_key(b)
    if ka and ka == kb:
        return True
    if ascii_variants(a) & ascii_variants(b):
        return True
    wa, wb = _surname_words(a), _surname_words(b)
    if not wa or not wb:
        return False
    if "".join(wa) == "".join(wb):
        return True
    short, long_ = sorted((wa, wb), key=len)
    extra = len(long_) - len(short)
    return (extra > 0 and long_[extra:] == short
            and all(w in _SURNAME_PARTICLES for w in long_[:extra]))


@functools.lru_cache(maxsize=4096)
def _person_words(name: str) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    """(surname words, given-name words) of one full name, as
    `_surname_words` folds them; None when pybtex cannot parse it. A wholly
    braced name (CrossRef's family-only `{Kristie Dotson}`) is all surname."""
    try:
        p = Person(name)
    except Exception:
        return None
    given = " ".join(p.first_names + p.middle_names)
    return (tuple(_surname_words(first_author_surname(name, ""))),
            tuple(_surname_words(given)))


# Name suffixes pybtex reads as a surname when no comma sets them apart
# (`John Smith Jr.` has the surname `Jr.`).
_LINEAGE = frozenset({"jr", "sr", "ii", "iii", "iv"})


def _given_agree(ga, gb) -> bool:
    """Given names that do not disagree, word by word as far as both go:
    each pair equal, or one a Latin initial of the other (`M` / `Manuel`;
    not a one-character CJK name)."""
    def one(x: str, y: str) -> bool:
        return x == y or any(len(u) == 1 and u.isascii() and v.startswith(u)
                             for u, v in ((x, y), (y, x)))
    return all(one(x, y) for x, y in zip(ga, gb))


def same_person_same_title(a: str, b: str) -> bool:
    """Do two full names of two records whose titles are ALREADY equal under
    `title_key` name one person? Surnames equal under `_same_surname` with
    given names that do not disagree (`_given_agree`); or a compound family
    name that one source cuts to its last word (S2 `Jasmine B. Gonzales
    Rose`, CrossRef `Gonzales Rose, Jasmine B.`; PL-80). A compound pair
    needs evidence. When the compound side has given names, the other's
    must agree with them (`_given_agree`), and any given names the other
    has beyond them must be the compound's extra words (S2 puts `Gonzales`
    among the given names). When it has none (CrossRef's family-only
    `{Kristie Dotson}`), its extra words must be the other's first given
    names. An extra word of one letter is an elided particle, not a compound
    (`D'Angelo` / `Angelo`), unless the family-only name is exactly the
    other's whole name with a given name longer than an initial
    (`{Timothy R. Levine}` / `Timothy R. Levine`); a suffix that is a
    lineage (`Jr.`) proves nothing. So `Anna Smith` / `Carla Jones Smith`, `John Michael Smith` /
    `Jones Smith, John` and `{Carnegie Hall}` / `Anna Hall` disagree. A name
    pybtex cannot parse agrees with nothing here. Never without the title
    check; `_same_surname` itself stays strict."""
    pa, pb = _person_words(a), _person_words(b)
    if pa is None or pb is None:
        return False
    (sa, ga), (sb, gb) = pa, pb
    if not sa or not sb:
        return False
    if _same_surname(first_author_surname(a, ""), first_author_surname(b, "")):
        return _given_agree(ga, gb)
    if len(sa) == len(sb):
        return False
    (sl, gl, long_name), (ss, gs, _) = sorted(((*pa, a), (*pb, b)), key=lambda t: -len(t[0]))
    extra = sl[:len(sl) - len(ss)]
    if sl[-len(ss):] != ss or ss[-1] in _LINEAGE:
        return False
    initial = any(len(w) < 2 for w in extra)
    if not gl:
        if initial:
            # A family-only name that is the other's whole name, middle
            # initial included (`{Timothy R. Levine}` / `Timothy R.
            # Levine`; PL-82), with a given name longer than an initial:
            # `{D'Angelo}` / `D. Angelo` still disagree, and so does
            # `{John D'Angelo}` / `John D. Angelo`: the braced name must split
            # into its words at spaces, not at an apostrophe.
            return (gs == extra and any(len(w) >= 2 for w in extra)
                    and len(long_name.strip("{} ").split()) == len(sl))
        return gs[:len(extra)] == extra
    if initial or not gs:
        return False
    if len(gs) > len(gl):
        # The short form's surplus given names must be the compound's
        # extra words (`Jasmine B. Gonzales` / `Jasmine B.` + `Gonzales`).
        if gs[len(gs) - len(extra):] != extra or len(gs) - len(extra) < 1:
            return False
        gs = gs[:len(gs) - len(extra)]
        if len(gs) > len(gl):
            return False
    return _given_agree(gl, gs)


def same_roster(names_a: list[str], names_b: list[str]) -> bool:
    """Do two author lists of one title (equal under `title_key`) name the
    same people in any order? As many names on each, paired one to one
    under `same_person_same_title` (a full matching, not a greedy one:
    `Rose` must not take the `Gonzales Rose` another name needs)."""
    if not names_a or len(names_a) != len(names_b):
        return False
    owner: dict[int, int] = {}

    def place(i: int, seen: set) -> bool:
        for j, nb in enumerate(names_b):
            if j in seen or not same_person_same_title(names_a[i], nb):
                continue
            seen.add(j)
            if j not in owner or place(owner[j], seen):
                owner[j] = i
                return True
        return False

    return all(place(i, set()) for i in range(len(names_a)))


def authors_agree_same_title(a: dict, b: dict) -> bool:
    """For two records whose titles are ALREADY equal under `title_key`: do
    their authors agree beyond `_same_surname` of the first? The first
    authors are one person (`same_person_same_title`), or the two lists
    name the same two or more people in another order (`same_roster`;
    OpenAlex: Joly Chock, Matheson; CrossRef: Matheson, Joly Chock). Never
    for a one-word title ("Introduction", "Reply"), and author lists only:
    an editors-only record stays on `_same_surname` (PL-80)."""
    if len(title_key(a.get("title") or "").split()) < 2:
        return False
    la, lb = a.get("authors") or [], b.get("authors") or []
    if not la or not lb:
        return False
    return (same_person_same_title(la[0], lb[0])
            or (len(la) >= 2 and same_roster(la, lb)))


# Words that name a body, never a person: "Center", "Council", "School" and
# "College" are left out because they are also surnames. The one owner;
# Verify's roster rule binds it as an alias.
INSTITUTION_WORDS = frozenset({
    "society", "university", "association", "institute", "academy",
    "department", "organization", "organisation", "committee", "foundation"})


def braced_person(name: str) -> bool:
    """Is a wholly braced CrossRef author (family-only) taken for a person?
    Two or three words, none an institution word: `{Kristie Dotson}` yes,
    `{World Health Organization}` and `{Plato}` no. Accepted residual
    (PL-83): a short body with no institution word (`{Google DeepMind}`)
    reads as a person when the source also names it as one."""
    if not (name.startswith("{") and name.endswith("}")) or set("{}") & set(name[1:-1]):
        return False
    words = re.findall(r"[^\W\d_]+", name[1:-1].lower())
    return 2 <= len(words) <= 3 and not INSTITUTION_WORDS & set(words)


def _unbrace_people(source: dict, crossref: dict, authors: list[str]) -> list[str]:
    """CrossRef's author list with each family-only person (`braced_person`:
    `{Kristie Dotson}`) replaced by the one source name that matches it, so
    it prints and sorts as `Dotson, Kristie` (PL-83). Only under a non-empty
    equal title key, when the two lists name the same people (`same_roster`:
    equal length, one to one) and each braced slot has exactly one match.
    CrossRef's order and its other names stay. The list itself when
    nothing is replaced."""
    braced = [i for i, a in enumerate(authors) if a.startswith("{") and a.endswith("}")]
    src = source.get("authors") or []
    key = title_key(source.get("title") or "")
    if (not braced or not all(braced_person(authors[i]) for i in braced)
            or not key or key != title_key(crossref.get("title") or "")
            or not same_roster(src, authors)):
        return authors
    out = list(authors)
    for i in braced:
        hits = [s for s in src if same_person_same_title(s, authors[i])]
        if len(hits) != 1:
            return authors
        out[i] = hits[0]
    return out


def doi_names_two_works(title_a: str, surname_a: str, title_b: str, surname_b: str) -> bool:
    """Do two entries sharing a DOI describe two works? Only when both
    titles and both first-author surnames are present and BOTH disagree:
    the titles under `title_key` and the subtitle rule, the surnames under
    `_same_surname`. A database record can carry another work's DOI
    (measured, PL-43: S2's Chen 2026 with CrossRef's DOI of Jiang 2025), and
    a merge on it would make every citation of one cite the other. A reply
    titled as its target plus a subtitle ("Moral Luck: A Reply", also with
    an em dash or "--") passes the title axis: an accepted residual. The one
    owner of this rule; the DOI merges of `dedupe_bib` and
    `generate_bibliography` bind it as an alias."""
    if not (title_key(title_a) and title_key(title_b)
            and title_key(surname_a) and title_key(surname_b)):
        return False
    titles_agree = (title_key(title_a) == title_key(title_b)
                    or titles_differ_by_subtitle(title_a, title_b))
    return not titles_agree and not _same_surname(surname_a, surname_b)


def _same_publisher(a: dict, b: dict) -> bool:
    pa, pb = normalize_journal(a.get("publisher") or ""), normalize_journal(b.get("publisher") or "")
    return bool(pa) and pa == pb


def _reissue(other: dict, crossref: dict) -> bool:
    """Is `other`'s year the earlier year of the same book that CrossRef
    reports as a reissue? CrossRef's type must be @book, the other year
    earlier, publisher present on both and equal, title keys equal."""
    if crossref.get("bibtex_type") != "book":
        return False
    yo, yc = other.get("year"), crossref.get("year")
    if not (yo and yc and int(yo) < int(yc)):
        return False
    tk = title_key(crossref.get("title") or "")
    return bool(tk) and tk == title_key(other.get("title") or "") and _same_publisher(other, crossref)


def _crossref_surname(source: dict, crossref: dict) -> str:
    """CrossRef's side of the surname axis. Its authors when it has any.
    Its editors only when the source also has no authors, or when CrossRef
    calls the work a @book (S2 and OpenAlex list an edited volume's editors
    as its authors). A chapter in an edited volume whose CrossRef record
    names only the book's editors has no comparable surname: "" skips it."""
    if crossref.get("authors"):
        return first_author_surname(" and ".join(crossref["authors"]), "")
    if crossref.get("editors") and (not source.get("authors")
                                    or crossref.get("bibtex_type") == "book"):
        return first_author_surname("", " and ".join(crossref["editors"]))
    return ""


def _compound_under_one_doi(source: dict, crossref: dict) -> bool:
    """A first-author surname the source cut from a compound (S2 `F. D. de
    Sio`, CrossRef `Santoni de Sio, Filippo`; PL-103), where the given names
    are no evidence (S2's `D.` is a wrong initial). Accepted only on
    evidence of its own: the source record's own DOI is CrossRef's, the
    years are equal, the author lists are as long, every author after the
    first is one person (`same_person_same_title`), and the source's surname
    is a strict tail of CrossRef's, word by word (never the reverse). A head (`Rose` / `Rose
    Gonzales`) stays a conflict, and so does a one-word title, as for
    `authors_agree_same_title`. The caller checks that the titles are equal
    under `title_key`."""
    if len(title_key(source.get("title") or "").split()) < 2:
        return False
    doi_s = normalize_doi(source.get("doi") or "")
    if not doi_s or doi_s != normalize_doi(crossref.get("doi") or ""):
        return False
    if not source.get("year") or source.get("year") != crossref.get("year"):
        return False
    la, lc = source.get("authors") or [], crossref.get("authors") or []
    if not la or len(la) != len(lc):
        return False
    if not all(same_person_same_title(a, c) for a, c in zip(la[1:], lc[1:])):
        return False
    # The SOURCE's surname is the cut one: the other way round, CrossRef's
    # shorter name would replace the source's full one.
    short = _surname_words(_surname(source))
    long_ = _surname_words(first_author_surname(" and ".join(lc), ""))
    if not short or len(short) >= len(long_):
        return False
    return long_[-len(short):] == short


def _year_relation(source: dict, crossref: dict, others, title_ok: bool,
                   sur_ok: bool | None) -> str | None:
    """How the source year relates to CrossRef's when they differ, or None
    when no rule accepts the difference. `reissue`: a @book whose earlier
    year the source, or a record in `others` carrying the source's year,
    attests with the same publisher and title. `reprint`: a chapter
    (CrossRef's book is later than the source's year) whose title and
    surname agree. `online-first`: years one apart, or any gap when the
    source record's own DOI is CrossRef's, title and surname agreeing."""
    y_s, y_c = source["year"], crossref["year"]
    if _reissue(source, crossref) or any(
            o.get("year") == y_s and _reissue(o, crossref) for o in others or ()):
        return "reissue"
    if not (title_ok and sur_ok):
        return None
    if crossref.get("bibtex_type") in _CHAPTER_TYPES + ("inbook",) and int(y_s) < int(y_c):
        return "reprint"
    if abs(int(y_s) - int(y_c)) == 1:
        return "online-first"
    if source.get("doi") and source["doi"].lower() == (crossref.get("doi") or "").lower():
        # CrossRef reached by the source record's own DOI: one work, whatever
        # the gap between its online and its print year.
        return "online-first"
    return None


def identity_outcome(source: dict, crossref: dict | None,
                     others=()) -> tuple[str, str]:
    """(outcome, detail) for a normalized source record against CrossRef's.

    `insufficient_identity` when the source has no title, or neither a year
    nor a first author (a title alone is never enough). `source_only` when
    `crossref` is None, or when CrossRef shares only the title, or no title,
    with the source: the work is kept without CrossRef's fields.

    Otherwise each axis is compared where both records carry it. The title
    must agree under `title_key`, after HTML is stripped from CrossRef's.
    A pair that differs only by a subtitle (`titles_differ_by_subtitle`)
    agrees only when the year and the surname were both compared and both
    agree. The surname is compared per `_crossref_surname`, under
    `_same_surname`, or, with titles equal under `title_key`,
    `authors_agree_same_title` (a compound surname, authors in another
    order) or `_compound_under_one_doi` (a compound the source cut, with a
    wrong initial, under the source's own DOI). The year agrees
    when equal, or under `_year_relation` (reissue, reprint, online-first),
    where `others` may attest a reissue's publisher and earlier year. Any
    compared axis that disagrees is `conflict`, naming both values."""
    name_s = source.get("source") or "source"
    if not source.get("title"):
        return "insufficient_identity", "the fetched record has no title"
    sur_s = _surname(source)
    if not source.get("year") and not sur_s:
        return "insufficient_identity", "the fetched record has no year and no first author"
    if crossref is None:
        return "source_only", "no CrossRef record"
    t_s, t_c = source["title"], crossref.get("title") or ""
    if not title_key(t_c):
        return "source_only", "the CrossRef record has no title to compare"

    diffs, notes = [], []
    title_eq = title_key(t_s) == title_key(t_c)
    subtitle = not title_eq and titles_differ_by_subtitle(t_s, t_c)

    sur_ok = None
    sur_c = _crossref_surname(source, crossref)
    if sur_s and sur_c:
        sur_ok = _same_surname(sur_s, sur_c) or (
            title_eq and authors_agree_same_title(source, crossref))
        if not sur_ok and title_eq and _compound_under_one_doi(source, crossref):
            sur_ok = True
            notes.append(f"compound surname: {name_s} {sur_s}, crossref {sur_c}, one DOI")
        if not sur_ok:
            diffs.append(f"first author: {name_s} {sur_s} vs crossref {sur_c}")

    year_ok = None
    y_s, y_c = source.get("year"), crossref.get("year")
    if y_s and y_c:
        year_ok = y_s == y_c
        if not year_ok:
            relation = _year_relation(source, crossref, others,
                                      title_eq or subtitle, sur_ok)
            year_ok = relation is not None
            if year_ok:
                notes.append(f"{relation}: {name_s} {y_s}, crossref {y_c}")
            elif title_eq and sur_ok is None and not diffs:
                # Title agrees, years differ, and no surname to tell a
                # reprint or online-first pair from another work: keep the
                # work on its own record, without CrossRef's fields.
                return ("source_only", f"year: {name_s} {y_s} vs crossref {y_c}, "
                        "and no comparable first author")
            else:
                diffs.append(f"year: {name_s} {y_s} vs crossref {y_c}")

    if not title_eq and not subtitle:
        diffs.insert(0, f"title: {name_s} {t_s!r} vs crossref {t_c!r}")
    elif subtitle and not (year_ok and sur_ok):
        diffs.insert(0, f"title: {name_s} {t_s!r} vs crossref {t_c!r} (subtitle only; "
                        "needs year and first author to agree)")
    if diffs:
        return "conflict", "; ".join(diffs)
    if year_ok is None and sur_ok is None:
        return "source_only", "only the title is comparable with CrossRef"
    if subtitle:
        notes.append("titles differ only by a subtitle")
    return "matched", "; ".join(["identity agrees"] + notes)


# --- the record fetched by id is this entry (PL-70) -----------------------------------

def _entry_record(entry: dict) -> dict:
    """A bib entry (`{"entry_type", "fields"}`, the shape
    `enrich_bibliography.parse_bibtex_entries` yields; `entry_type` may be
    absent) in the common record shape, for the comparisons above."""
    fields = entry.get("fields") or {}
    return {"title": _text(fields.get("title")),
            "authors": split_author_list(fields.get("author")),
            "editors": split_author_list(fields.get("editor")),
            "year": _year(fields.get("year")),
            "publisher": _text(fields.get("publisher")),
            "bibtex_type": (entry.get("entry_type") or "").lower() or None}


def _first_person(rec: dict) -> str | None:
    """The record's first author, or its first editor when it has no author."""
    people = [p for p in (rec.get("authors") or rec.get("editors") or []) if p and p.strip()]
    return people[0] if people else None


def _same_first_author(a: str, b: str) -> bool:
    """`same_person_same_title` when both names carry given names, else the
    surnames under `_same_surname`."""
    pa, pb = _person_words(a), _person_words(b)
    if pa and pb and pa[1] and pb[1]:
        return same_person_same_title(a, b)
    return _same_surname(first_author_surname(a, ""), first_author_surname(b, ""))


def record_is_entry(live: dict, entry: dict) -> bool | None:
    """Is `live`, a record fetched by a database id (`normalize`'s shape), the
    work this bib `entry` describes? The identity check that stands between
    an id lookup and an abstract (PL-70); the id is the pick's own, which is
    the primary control, and this catches a database that now serves another
    record at it.

    Composed from the primitives above, with no comparator of its own: the
    titles agree under `title_key` or `titles_differ_by_subtitle`; the first
    authors (`_first_person`: authors, else editors) by `_same_first_author`;
    the years are equal, or the record's is the earlier year of a reissue
    (`_reissue`, with the entry as the later book). `True` when all agree;
    `False` when the title or any compared axis disagrees; `None` (abstain,
    no grant) when a title, a year or a first author is missing on either
    side. A title that disagrees is `False` before anything is missing.

    Accepted residual: another edition of the same work, in the same year,
    by the same first author, passes; so does the same work in another
    container (the container is not compared).
    """
    rec = _entry_record(entry)
    t_live, t_entry = live.get("title") or "", rec["title"] or ""
    if not title_key(t_live) or not title_key(t_entry):
        return None
    if title_key(t_live) != title_key(t_entry) and not titles_differ_by_subtitle(t_live, t_entry):
        return False
    p_live, p_entry = _first_person(live), _first_person(rec)
    y_live, y_entry = live.get("year"), rec["year"]
    if not (p_live and p_entry and y_live and y_entry):
        return None
    year_ok = y_live == y_entry or _reissue(live, rec)
    return bool(year_ok and _same_first_author(p_live, p_entry))


# --- the source-ids sidecar (PL-70) ------------------------------------------------------

SOURCE_IDS_VERSION = 1
SOURCE_ID_SOURCES = ("s2", "openalex", "core")


def _checked_source_ids(entries) -> dict:
    """`entries` as `{citekey: {"source", "id"}}`, or ValueError. A source is
    one of `SOURCE_ID_SOURCES`; an id is a non-empty string."""
    if not isinstance(entries, dict):
        raise ValueError("source ids: entries is not an object")
    out = {}
    for key, rec in entries.items():
        if not (isinstance(key, str) and key and isinstance(rec, dict)
                and rec.get("source") in SOURCE_ID_SOURCES
                and isinstance(rec.get("id"), str) and rec["id"].strip()):
            raise ValueError(f"source ids: bad entry for {key!r}")
        out[key] = {"source": rec["source"], "id": rec["id"].strip()}
    return out


def read_source_ids(path) -> dict:
    """The `--source-ids` file `bib-N` writes
    (`json/source_ids-domain-N.json`): `{"version": 1, "entries": {<citekey>:
    {"source": "s2"|"openalex"|"core", "id": "<id>"}}}`, read as
    `{citekey: {"source", "id"}}`. The one reader. A missing, unreadable or
    malformed file, a version other than 1 or any bad entry is a ValueError:
    a sidecar that is only half believed would send an entry to the title
    search the id route exists to avoid."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise ValueError(f"source ids: cannot read {path.name}: {type(e).__name__}") from e
    if not isinstance(data, dict):
        raise ValueError("source ids: not a JSON object")
    version = data.get("version")
    if type(version) is not int or version != SOURCE_IDS_VERSION:
        raise ValueError(f"source ids: version {version!r} is not {SOURCE_IDS_VERSION}")
    return _checked_source_ids(data.get("entries"))


def write_source_ids(path, entries: dict) -> None:
    """Write the `--source-ids` file, atomically (the reader's twin).
    `entries` is `{citekey: {"source", "id"}}`; a bad one is a ValueError and
    nothing is written."""
    checked = _checked_source_ids(entries)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"version": SOURCE_IDS_VERSION, "entries": checked},
                              indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(str(tmp), str(path))


# --- fields --------------------------------------------------------------------------

def _fuller_title(source: dict, crossref: dict) -> tuple[str | None, str]:
    t_c, t_s = crossref.get("title"), source.get("title")
    if t_c and t_s and titles_differ_by_subtitle(t_s, t_c):
        if len(title_key(t_s).split()) > len(title_key(t_c).split()):
            return t_s, source["source"]
        return t_c, "crossref"
    if t_c:
        return t_c, "crossref"
    return t_s, source["source"]


def build_fields(source: dict, crossref: dict | None,
                 others: list[dict]) -> tuple[str, dict[str, str], dict[str, str]]:
    """(entry type, fields, field -> source name) for a kept work, from
    normalized records: `crossref` when the outcome was `matched`, else None;
    `others` are further records of the same work (e.g. OpenAlex by DOI),
    read only for the reissue year. See the module docstring for the rules."""
    fields: dict[str, str] = {}
    origin: dict[str, str] = {}

    def put(name, value, src):
        value = _written(name, value)
        if value:
            fields[name] = value
            origin[name] = src

    primary = crossref or source
    p_name = primary["source"]

    if crossref is not None and crossref.get("bibtex_type"):
        entry_type = crossref["bibtex_type"]
    elif source.get("source") == "web":
        entry_type = "misc"
    elif source.get("venue"):
        entry_type = "article"
    else:
        entry_type = "misc"

    # People, as a unit from one record.
    people = next((r for r in ([crossref] if crossref else []) + [source]
                   if r.get("authors") or r.get("editors")), None)
    if (people is crossref and crossref is not None and entry_type in _CHAPTER_TYPES
            and not crossref.get("authors") and source.get("authors")):
        # A chapter whose CrossRef record names only the book's editors: the
        # chapter's authors are the source's, the editors stay CrossRef's.
        # Two roles from two records, not one list filled from another.
        put("author", " and ".join(source["authors"]), source["source"])
        put("editor", " and ".join(crossref["editors"]), "crossref")
    elif people is not None:
        authors, editors = people.get("authors") or [], people.get("editors") or []
        who = people["source"]
        if people is crossref:
            named = _unbrace_people(source, crossref, authors)
            if named is not authors:
                # Every name from the source, or a mix of the two records.
                kept = sum(a == b for a, b in zip(named, authors))
                who = source["source"] if kept == 0 else f"crossref+{source['source']}"
                authors = named
        if authors:
            put("author", " and ".join(authors), who)
            if editors and entry_type in _CHAPTER_TYPES:
                put("editor", " and ".join(editors), people["source"])
        elif editors:
            put("editor", " and ".join(editors), people["source"])

    if crossref is not None:
        title, t_src = _fuller_title(source, crossref)
        put("title", title, t_src)
    else:
        put("title", source.get("title"), source["source"])

    if entry_type == "article":
        put("journal", primary.get("venue"), p_name)
    elif entry_type in _CHAPTER_TYPES:
        put("booktitle", primary.get("venue"), p_name)

    year, y_src = primary.get("year"), p_name
    if not year and crossref is not None:
        year, y_src = source.get("year"), source["source"]
    reissued = False
    if entry_type == "book" and crossref is not None:
        for rec in [source] + list(others or []):
            if rec is crossref or rec.get("source") == "crossref":
                continue
            if _reissue(rec, crossref) and (not year or int(rec["year"]) < int(year)):
                year, y_src, reissued = rec["year"], rec["source"], True
    same_doi = bool(crossref is not None and source.get("doi")
                    and source["doi"].lower() == (crossref.get("doi") or "").lower())
    if (crossref is not None and not reissued and year and source.get("year")
            and (int(source["year"]) == int(year) + 1
                 or (same_doi and int(source["year"]) > int(year)))
            and crossref.get("year_basis") not in VERSION_OF_RECORD_BASES):
        # Online-first: years one apart (any gap on the source's own DOI,
        # the source year the later), and CrossRef's year comes from no
        # version-of-record date (`created`, or no `year_basis`): the later
        # year is the print year. A version-of-record year is the citation
        # year by the cleaner's rule (metadata_cleaner._year_is_overwritable),
        # which would otherwise rewrite the later year back.
        # A chapter's book year is already the later one (reprint rule).
        year, y_src = source["year"], source["source"]
    put("year", year, y_src)

    if entry_type in ("article",) + _CHAPTER_TYPES:
        put("volume", primary.get("volume"), p_name)
        put("number", primary.get("number"), p_name)
        put("pages", primary.get("pages"), p_name)
    elif entry_type == "book":
        put("volume", primary.get("volume"), p_name)

    if crossref is not None and entry_type in _PUBLISHER_TYPES:
        put("publisher", crossref.get("publisher"), "crossref")
        if entry_type in ("book",) + _CHAPTER_TYPES:
            put("series", crossref.get("series"), "crossref")

    if crossref is not None and crossref.get("doi"):
        put("doi", crossref["doi"], "crossref")
    else:
        put("doi", source.get("doi"), source["source"])

    return entry_type, fields, origin


# --- keys -------------------------------------------------------------------------------

def _fold(text: str) -> str:
    """casefold, NFKD, drop combining marks; non-[a-z0-9] become spaces."""
    s = unicodedata.normalize("NFKD", (text or "").casefold())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return "".join(c if c in string.ascii_lowercase or c in string.digits else " "
                   for c in s)


def _suffixes():
    for size in itertools.count(1):
        for combo in itertools.product(string.ascii_lowercase, repeat=size):
            yield "".join(combo)


def derive_key(fields: dict, taken: set[str]) -> str:
    """Citekey: ASCII-folded first-author surname (else first editor, else
    nothing), the year (else `nd`), the first title word of four or more
    letters (else the first word, else `untitled`); then `a`, `b`, ... `z`,
    `aa`, ... until it is not in `taken` (compared case-insensitively).
    `taken` is not changed. A surname that folds to nothing (a non-Latin
    script) stays empty: never a placeholder."""
    surname = first_author_surname(fields.get("author") or "", fields.get("editor") or "")
    part_a = _fold(surname).replace(" ", "")
    y = (fields.get("year") or "").strip()
    part_y = y if _YEAR_RE.fullmatch(y) else "nd"
    words = _fold(fields.get("title") or "").split()
    word = next((w for w in words if len(w) >= 4 and w.isalpha()),
                words[0] if words else "untitled")
    base = part_a + part_y + word
    lowered = {k.lower() for k in taken}
    if base not in lowered:
        return base
    return next(base + s for s in _suffixes() if base + s not in lowered)


def suffixed_key(key: str, salt: str, *, digits: int = 6) -> str:
    """`key` + the first `digits` (default 6) hex digits of sha256(salt). A
    web work's final key is `suffixed_key(derive_key(fields, taken),
    f"{url}|{domain}")`; 12 digits separate a residual collision."""
    return key + hashlib.sha256(salt.encode("utf-8")).hexdigest()[:digits]


# --- web --------------------------------------------------------------------------------

def _split_author_string(raw) -> list:
    """One page author value that holds several names. Some pages put every
    author in one tag, comma-joined (measured: deepmind.google, nine names),
    which BibTeX reads as one name with too many commas. Split on `;`; on
    `,` when there are two or more commas, or one comma between two
    multi-word names (`Jane Doe, John Roe`). One inverted name
    (`Doe, Jane`) stays whole. A non-string passes through for `_names`."""
    if not isinstance(raw, str):
        return [raw]
    if ";" in raw:
        parts = raw.split(";")
    elif raw.count(",") >= 2:
        parts = raw.split(",")
    elif raw.count(",") == 1 and all(" " in p.strip() for p in raw.split(",")):
        parts = raw.split(",")
    else:
        return [raw]
    return [p.strip() for p in parts if p.strip()]


def web_fields(meta: dict, fills: dict, *, url: str | None = None) -> dict:
    """Fields of a web work: `title`, `author` (names joined with ` and `),
    `year` (the first four-digit year of the date) and `url`. A fill supplies
    a field the capture's `meta` lacks and never overrides one it has (a fill
    for a present field is the bib step's `metadata conflict` drop). No
    `date` (bib_validator reports it as BibLaTeX) and no `urldate` (the
    barrier owns it)."""
    meta, fills = meta or {}, fills or {}
    out: dict[str, str] = {}

    def put(name, value):
        value = _written(name, value)
        if value:
            out[name] = value

    put("title", meta.get("title") or fills.get("title"))
    authors = meta.get("authors") or fills.get("authors") or []
    if isinstance(authors, str):
        authors = [authors]
    authors = [part for a in authors for part in _split_author_string(a)]
    put("author", " and ".join(_names(authors)))
    put("year", _first_year(meta.get("date")) or _first_year(fills.get("date")))
    put("url", url)
    return out


# --- entry text ---------------------------------------------------------------------------

def entry_text(entry_type: str, key: str, fields: dict) -> str:
    """One BibTeX entry, every value braced and verbatim (no escaping, as
    every writer in the pipeline does), in `FIELD_ORDER` and then the other
    fields alphabetically. Empty values are left out; a newline in a value
    becomes a space, since every splitter chunks a bib at `\\n@`. Raises
    ValueError on an unbalanced value, a bad key, type or field name -- the
    strict gate would refuse such text."""
    if not _TYPE_RE.fullmatch(entry_type or ""):
        raise ValueError(f"bad entry type: {entry_type!r}")
    if not _KEY_RE.fullmatch(key or ""):
        raise ValueError(f"bad citekey: {key!r}")
    items = []
    for name, value in fields.items():
        if not _FIELD_NAME_RE.fullmatch(name or ""):
            raise ValueError(f"bad field name: {name!r}")
        value = _NEWLINE_RUN_RE.sub(" ", str(value) if value is not None else "").strip()
        if not value:
            continue
        if not _balanced(value):
            raise ValueError(f"unbalanced braces in {name}: {value!r}")
        items.append((name, value))
    rank = {n: i for i, n in enumerate(FIELD_ORDER)}
    items.sort(key=lambda nv: (rank.get(nv[0], len(FIELD_ORDER)), nv[0]))
    body = ",\n".join(f"  {name} = {{{value}}}" for name, value in items)
    return f"@{entry_type}{{{key},\n{body}\n}}\n"
