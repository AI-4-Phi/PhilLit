#!/usr/bin/env python3
"""
Cached single-record lookups for the Verify step.

Library only (no CLI): each function fetches ONE record, or a few candidate
records for a title, from one bibliographic source, through the same script
function the command-line tool uses (same URL, rate limiter, key handling and
record format), and caches the answer in the search cache (7-day TTL).

Contract, the same for every function:

    a record dict        the source has it (the script's own dict shape)
    None                 a DEFINITIVE not-found: HTTP 404, a LookupError the
                         script raised, or an empty answer with no sign of
                         trouble on the way. Cached, so asking again is free.
    raise LookupRejected(source, detail)
                         the source rejected the request (HTTP 400, "Invalid
                         query"): a not-found that keeps its reason. Cached
                         like None.
    raise LookupUnavailable(source, detail)
                         anything else: a timeout, a dropped connection, a 5xx,
                         a 429 that outlived the backoff, a missing or invalid
                         key (401/403), an unexpected exception. NEVER cached:
                         the next call asks the source again.

"Not found" and "could not ask" must never be confused: Verify turns the first
into a finding and the second into "unverified, try again".

`fresh_negatives()` makes a cached not-found a miss for the length of its
block (a user re-checking after a fix); outside it nothing changes.

Circuit breaker: inside `circuit_breaker()` (Verify enters it once per step
call), a source that raised LookupUnavailable is not asked again; a later
cache MISS for it raises LookupUnavailable at once, without a request or a
backoff. Cache hits keep serving. Outside the context nothing is remembered,
so a long-lived worker never carries an outage into its next call.

Two traps the classification handles:

* KeyError and IndexError are LookupError subclasses. A malformed response that
  raises one is "unavailable", not "not found": only a plain LookupError counts.
* search_core.search_by_doi, s2_search.relevance_search and
  search_openalex.search_works swallow 429s and network errors after their
  retries and return what they have so far, usually nothing. An empty answer
  is therefore trusted only if the backoff was never used (_Backoff.stressed);
  OpenAlex also reports its failures in its error list.

API keys and the contact address are read from os.environ at CALL time, never
at import: the CLI that imports this module loads the workspace .env in its
own main(), after imports have run.
"""

import contextlib
import os
import re
import sys
from typing import Any, Callable, Optional

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import s2_citations  # noqa: E402
import s2_search  # noqa: E402
import search_core  # noqa: E402
import search_openalex  # noqa: E402
import verify_paper  # noqa: E402
from rate_limiter import ExponentialBackoff, get_limiter  # noqa: E402
from search_cache import cache_key, get_cache, put_cache  # noqa: E402

MAX_CANDIDATES = 5  # per source, for title_search


class LookupUnavailable(Exception):
    """The source could not be asked (or did not answer): not a not-found."""

    def __init__(self, source: str, detail: str):
        super().__init__(f"{source}: {detail}")
        self.source = source
        self.detail = detail


class LookupRejected(Exception):
    """The source rejected the request (HTTP 400): not found, with a reason."""

    def __init__(self, source: str, detail: str):
        super().__init__(f"{source}: {detail}")
        self.source = source
        self.detail = detail


# source -> detail of the outage, while a circuit_breaker() is open.
_BREAKER: Optional[dict] = None
# True inside fresh_negatives(): a cached not-found is asked again.
_FRESH = False


@contextlib.contextmanager
def circuit_breaker():
    """Remember, for the length of the block, which sources were unavailable;
    a nested block shares the outer one's memory."""
    global _BREAKER
    outer = _BREAKER
    if outer is None:
        _BREAKER = {}
    try:
        yield _BREAKER
    finally:
        _BREAKER = outer


@contextlib.contextmanager
def fresh_negatives():
    """For the length of the block, a cached not-found (None, an empty list or a rejected
    request) counts as a cache miss, so the source is asked again; a cached
    record still serves, and the new answer replaces the stored one. For a
    user re-checking a citation after fixing it. Off by default."""
    global _FRESH
    outer = _FRESH
    _FRESH = True
    try:
        yield
    finally:
        _FRESH = outer


class _Backoff(ExponentialBackoff):
    """ExponentialBackoff that remembers it was used.

    The scripts call backoff.wait() on every 429, 5xx and network error, and
    only then. A search that comes back empty after wait() was called did not
    find nothing; it failed quietly.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.stressed = False

    def wait(self, attempt: int, retry_after: Optional[float] = None) -> bool:
        self.stressed = True
        return super().wait(attempt, retry_after=retry_after)


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _detail(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {str(exc)[:200]}"


REJECTED_DETAIL = "rejected request (400)"
# The scripts' shapes of an HTTP 400: "<Source> API error: 400" (RuntimeError)
# and search_openalex / search_core's ValueError("Invalid query: ...").
# Their ValueError("Invalid or missing ... API key") (401/403) stays
# unavailable.
_REJECTED_400 = re.compile(r"\bAPI error: 400\b")


def _is_rejected(exc: BaseException) -> bool:
    if isinstance(exc, requests.exceptions.HTTPError):
        return getattr(exc.response, "status_code", None) == 400
    if not isinstance(exc, (RuntimeError, ValueError)):
        return False
    msg = str(exc)
    return bool(_REJECTED_400.search(msg)) or (
        isinstance(exc, ValueError) and msg.startswith("Invalid query"))


def _run(source: str, fetch: Callable[[], Any]) -> Any:
    """Run fetch(); a plain LookupError is None, an HTTP 400 LookupRejected,
    any other failure unavailable."""
    try:
        return fetch()
    except (LookupUnavailable, LookupRejected):
        raise
    except LookupError as exc:
        if type(exc) is LookupError:
            return None
        raise LookupUnavailable(source, _detail(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - every other failure is "unavailable"
        if _is_rejected(exc):
            raise LookupRejected(source, REJECTED_DETAIL) from exc
        raise LookupUnavailable(source, _detail(exc)) from exc


def _cached(name: str, source: str, args: dict, fetch: Callable[[], Any]) -> Any:
    """Serve from the search cache, else fetch and cache. Failures raise.
    An unreadable cache entry is a miss (get_cache removes it)."""
    key = cache_key(f"lookup_{name}", **args)
    try:
        hit = get_cache(key)
    except Exception:  # noqa: BLE001 - a broken cache must never block a lookup
        hit = None
    # The envelope lets a cached None (not-found) differ from a cache miss.
    if isinstance(hit, dict) and "value" in hit and not (_FRESH and hit["value"] in (None, [])):
        return hit["value"]
    if isinstance(hit, dict) and isinstance(hit.get("rejected"), str) and not _FRESH:
        raise LookupRejected(source, hit["rejected"])
    if _BREAKER is not None and source in _BREAKER:
        raise LookupUnavailable(source, f"{_BREAKER[source]} (unavailable earlier in this call)")
    try:
        value = _run(source, fetch)
    except LookupRejected as exc:
        put_cache(key, {"rejected": exc.detail})
        raise
    except LookupUnavailable as exc:
        if _BREAKER is not None:
            _BREAKER.setdefault(exc.source, exc.detail)
        raise
    put_cache(key, {"value": value})
    return value


_DOI_PREFIX = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi\.org/|doi:)\s*", re.I)


def _clean_doi(doi: str) -> str:
    return _DOI_PREFIX.sub("", doi.strip())


def _year_int(year: Optional[str]) -> Optional[int]:
    year = (year or "").strip()
    return int(year) if re.fullmatch(r"\d{4}", year) else None


def _year_window(year: Optional[str]) -> Optional[str]:
    """+/-1 year, the window CrossRef matching uses (print vs online-first)."""
    y = _year_int(year)
    return f"{y - 1}-{y + 1}" if y is not None else None


# ---------------------------------------------------------------------------
# Single records
# ---------------------------------------------------------------------------

def s2_record(paper_id: str) -> Optional[dict]:
    """Semantic Scholar record by paperId, ARXIV:<id> or DOI:<doi>."""
    paper_id = paper_id.strip()

    def fetch():
        key = _env("S2_API_KEY")
        limiter = get_limiter("semantic_scholar", authenticated=bool(key))
        backoff = _Backoff(max_attempts=5) if key else _Backoff(max_attempts=7, base_delay=2.0)
        return s2_citations.get_paper_details(paper_id, key or None, limiter, backoff)

    return _cached("s2_record", "s2", {"paper_id": paper_id}, fetch)


def openalex_record(work_id_or_doi: str) -> Optional[dict]:
    """OpenAlex record by work id (W...) or DOI (bare, doi: or doi.org URL)."""
    # _clean_doi leaves W ids and openalex.org URLs unchanged.
    work_id_or_doi = _clean_doi(work_id_or_doi)

    def fetch():
        return search_openalex.get_work_by_id(
            work_id_or_doi, _env("OPENALEX_EMAIL") or None,
            get_limiter("openalex"), _Backoff(max_attempts=5))

    return _cached("openalex_record", "openalex",
                   {"work_id_or_doi": work_id_or_doi}, fetch)


def _core_get_by_id(core_id: str, api_key: str, limiter, backoff) -> dict:
    """GET /v3/works/{id}: search_core has no by-id function."""
    url = f"{search_core.CORE_BASE_URL}/works/{core_id}"
    headers = {"Authorization": f"Bearer {api_key}"}
    for attempt in range(backoff.max_attempts):
        limiter.wait()
        try:
            response = requests.get(url, headers=headers, timeout=30)
            limiter.record()
        except requests.exceptions.RequestException as exc:
            if attempt < backoff.max_attempts - 1:
                backoff.wait(attempt)
                continue
            raise RuntimeError(f"Network error: {exc}") from exc
        status = response.status_code
        if status == 200:
            return search_core.format_work(response.json())
        if status == 404:
            raise LookupError(f"CORE work not found: {core_id}")
        if status == 429 or status >= 500:
            if not backoff.wait(attempt):
                raise RuntimeError(f"CORE API error after retries: {status}")
            continue
        if status in (401, 403):
            raise ValueError("Invalid or missing CORE API key")
        raise RuntimeError(f"CORE API error: {status}")
    raise RuntimeError("Max retries exceeded")


def core_record(id_or_doi: str) -> Optional[dict]:
    """CORE record by DOI (a search) or by CORE id (a GET of /v3/works/{id}).

    Needs CORE_API_KEY: without it the unauthenticated tier only rate-limits,
    so the lookup reports unavailable rather than guess.
    """
    ident = _clean_doi(id_or_doi)

    def fetch():
        key = _env("CORE_API_KEY")
        if not key:
            raise LookupUnavailable("core", "no CORE_API_KEY")
        limiter = get_limiter("core")
        backoff = _Backoff(max_attempts=5)
        if ident.startswith("10."):
            record = search_core.search_by_doi(ident, key, limiter, backoff)
            if record is None and backoff.stressed:
                raise LookupUnavailable(
                    "core", "empty result after rate-limit or network errors")
            return record
        return _core_get_by_id(ident, key, limiter, backoff)

    return _cached("core_record", "core", {"id_or_doi": ident}, fetch)


def crossref_by_doi(doi: str) -> Optional[dict]:
    """CrossRef record by DOI."""
    doi = _clean_doi(doi)

    def fetch():
        return verify_paper.verify_by_doi(
            doi, get_limiter("crossref"), _Backoff(max_attempts=5),
            _env("CROSSREF_MAILTO"))

    return _cached("crossref_by_doi", "crossref", {"doi": doi}, fetch)


def crossref_search(title: str, author: Optional[str] = None,
                    year: Optional[str] = None) -> Optional[dict]:
    """CrossRef's best bibliographic match (score, author and year checked by
    verify_paper.search_by_metadata), or None when it accepts none: None
    means "no acceptable match", not "no such work" (CrossRef may hold the
    work under a title, author or year the checks reject)."""
    def fetch():
        return verify_paper.search_by_metadata(
            title, author, _year_int(year), get_limiter("crossref"),
            _Backoff(max_attempts=5), _env("CROSSREF_MAILTO"))

    return _cached("crossref_search", "crossref",
                   {"title": title, "author": author, "year": year}, fetch)


# ---------------------------------------------------------------------------
# Title search
# ---------------------------------------------------------------------------

def s2_title_search(title: str, year: Optional[str] = None) -> list[dict]:
    """Up to five Semantic Scholar relevance hits for a title (year +/-1)."""
    def fetch():
        key = _env("S2_API_KEY")
        limiter = get_limiter("semantic_scholar", authenticated=bool(key))
        backoff = _Backoff(max_attempts=5) if key else _Backoff(max_attempts=7, base_delay=2.0)
        results = s2_search.relevance_search(
            title, MAX_CANDIDATES, _year_window(year), None, None,
            key or None, limiter, backoff)
        if not results and backoff.stressed:
            raise LookupUnavailable(
                "s2", "empty result after rate-limit or network errors")
        return list(results[:MAX_CANDIDATES])

    return _cached("s2_title_search", "s2", {"title": title, "year": year}, fetch)


def openalex_title_search(title: str, year: Optional[str] = None) -> list[dict]:
    """Up to five OpenAlex search hits for a title (year +/-1)."""
    def fetch():
        results, errors = search_openalex.search_works(
            title, MAX_CANDIDATES, _year_window(year), None, False, None, None,
            _env("OPENALEX_EMAIL") or None, get_limiter("openalex"),
            _Backoff(max_attempts=5))
        if not results and errors:
            kinds = ", ".join(str(e.get("type", "error")) for e in errors)
            raise LookupUnavailable("openalex", f"search failed ({kinds})")
        return list(results[:MAX_CANDIDATES])

    return _cached("openalex_title_search", "openalex",
                   {"title": title, "year": year}, fetch)


def title_search(title: str, year: Optional[str] = None,
                 author: Optional[str] = None, *,
                 skipped: Optional[list] = None,
                 rejected: Optional[list] = None) -> list[tuple[str, dict]]:
    """Candidate records for a title: [(source, record), ...].

    Order: CrossRef (its one accepted match), then up to five Semantic Scholar
    hits, then up to five OpenAlex hits. Each source is cached on its own.
    A source that cannot be asked is skipped while others answered; if nothing
    was found and any source was unavailable, the first unavailability is
    raised, because an empty list would wrongly read as "no such work".
    A CrossRef outage is skipped when other sources answered, so callers that
    must know whether CrossRef itself had the work (source_only) query
    crossref_search separately.
    [] means every source answered and none had a candidate.
    `skipped`, when given, receives the LookupUnavailable of every source
    skipped this way: hits from the sources that answered cannot tell "no
    such work" or "ambiguous" apart from "the source with the work was down",
    so Verify treats such a result as unavailable unless the hits settle it.
    A source that rejected the request (LookupRejected) answered "none"; its
    exception goes to `rejected`, when given.
    """
    def crossref():
        record = crossref_search(title, author, year)
        return [record] if record else []

    attempts = (
        ("crossref", crossref),
        ("s2", lambda: s2_title_search(title, year)),
        ("openalex", lambda: openalex_title_search(title, year)),
    )
    found: list[tuple[str, dict]] = []
    unavailable: list[LookupUnavailable] = []
    for source, ask in attempts:
        try:
            found.extend((source, record) for record in ask())
        except LookupUnavailable as exc:
            unavailable.append(exc)
        except LookupRejected as exc:
            if rejected is not None:
                rejected.append(exc)
    if not found and unavailable:
        raise unavailable[0]
    if skipped is not None:
        skipped.extend(unavailable)
    return found
