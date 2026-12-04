#!/usr/bin/env python3
"""
Resolve paper abstracts from multiple sources.

This script attempts to find a paper's actual abstract using a fallback chain:
1. Semantic Scholar (by S2 ID, or by DOI via DOI:{doi} endpoint)
2. OpenAlex (if DOI provided)
3. CORE API (by DOI or title+author)

A work's own database id (PL-70) is looked up on its own, with no fallback and
with the record's identity returned for the caller to check: `probe_by_id` and
`resolve_abstract_by_id` below.

Usage:
    # By DOI (tries S2 first via DOI:{doi}, then OpenAlex, then CORE)
    python get_abstract.py --doi "10.1111/nous.12191"

    # By S2 ID (tries Semantic Scholar first by ID)
    python get_abstract.py --s2-id "abc123def"

    # By title and author (uses CORE)
    python get_abstract.py --title "Freedom of the Will" --author "Frankfurt" --year 1971

Output:
    JSON object with abstract and source attribution:
    {
        "status": "success|not_found",
        "abstract": "...",
        "abstract_source": "s2|openalex|core",
        "query": {"doi": "...", ...}
    }

Exit Codes:
    0: Success (abstract found) or not_found (no abstract available)
    2: Configuration error
    3: API error
"""

import argparse
import json
import os
import sys
from typing import Optional

import requests
from dotenv import find_dotenv, load_dotenv

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from rate_limiter import (
    ExponentialBackoff,
    get_limiter,
    openalex_budget_exhausted,
    openalex_headers,
    openalex_params,
    parse_retry_after,
)
# Abstracts are the field most likely to carry non-ASCII and the field agents
# most often copy as text -- so this emitter goes through the shared unescaped
# dumper too. output.dumps owns the ensure_ascii decision; see its docstring.
import output
from search_cache import cache_key, get_cache, put_cache

SOURCE = "get_abstract"

# Probe status vocabulary. A source that ANSWERED and has no abstract for
# this identity is PROBE_EMPTY; a source we never got an answer out of is
# PROBE_TRANSPORT. The text-or-None public functions below cannot express
# that difference, which is why corroboration reads the probes instead:
# "no abstract here" is evidence about the work, "the request failed" is
# evidence about the network.
PROBE_OK = "ok"
PROBE_EMPTY = "empty"
PROBE_TRANSPORT = "transport"
# Lookups by database id (probe_by_id) add one answer: the source answered
# that it has no such record. Never cached, and never read as "could not ask".
PROBE_NOT_FOUND = "not_found"


def log_progress(message: str) -> None:
    """Emit progress to stderr (visible to user, doesn't break JSON output)."""
    print(f"[get_abstract.py] {message}", file=sys.stderr, flush=True)


def output_result(status: str, query: dict, abstract: Optional[str] = None,
                  abstract_source: Optional[str] = None) -> None:
    """Output result and exit."""
    result = {
        "status": status,
        "query": query,
        "abstract": abstract,
        "abstract_source": abstract_source,
    }
    print(output.dumps(result))
    sys.exit(0)


def output_error(query: dict, error_type: str, message: str, exit_code: int = 2) -> None:
    """Output error result."""
    print(output.dumps({
        "status": "error",
        "query": query,
        "abstract": None,
        "abstract_source": None,
        "error": {"type": error_type, "message": message}
    }))
    sys.exit(exit_code)


# =============================================================================
# Source 1: Semantic Scholar
# =============================================================================

def get_abstract_from_s2(
    s2_id: Optional[str] = None,
    api_key: Optional[str] = None,
    limiter=None,
    backoff: ExponentialBackoff = None,
    debug: bool = False,
    doi: Optional[str] = None
) -> Optional[str]:
    """Try to get abstract from Semantic Scholar by paper ID or DOI.

    When s2_id is provided, uses it directly. Otherwise falls back to DOI:{doi}.

    The text-or-None view of probe_s2 -- every request, retry and log line
    lives there, so the two can never drift.
    """
    status, abstract = probe_s2(
        s2_id=s2_id, api_key=api_key, limiter=limiter,
        backoff=backoff, debug=debug, doi=doi
    )
    return abstract if status == PROBE_OK else None


def probe_s2(
    s2_id: Optional[str] = None,
    api_key: Optional[str] = None,
    limiter=None,
    backoff: ExponentialBackoff = None,
    debug: bool = False,
    doi: Optional[str] = None
) -> tuple[str, Optional[str]]:
    """Semantic Scholar abstract lookup, reporting WHY there is no text.

    Returns (status, abstract): (PROBE_OK, text) when S2 served an
    abstract; (PROBE_EMPTY, None) when S2 answered and has none for this
    identity (200-without-abstract, 404, or no identifier to ask with);
    (PROBE_TRANSPORT, None) when we never got an answer -- HTTP error,
    timeout, connection failure, exhausted rate-limit retries, or a body
    that is not a JSON object.

    Malformation is classified at RESPONSE-SHAPE level only. A residual
    per-field type error (a JSON object with a field of the wrong type)
    still propagates, exactly as before this function existed;
    enrich_bibliography.corroborate_abstract wraps every probe call and
    classifies such an escape as transport.
    """
    if s2_id:
        identifier = s2_id
    elif doi:
        # Clean DOI prefix
        clean_doi = doi
        if clean_doi.startswith("https://doi.org/"):
            clean_doi = clean_doi[16:]
        elif clean_doi.startswith("http://doi.org/"):
            clean_doi = clean_doi[15:]
        identifier = f"DOI:{clean_doi}"
    else:
        return PROBE_EMPTY, None

    log_progress(f"Trying Semantic Scholar: {identifier}")

    url = f"https://api.semanticscholar.org/graph/v1/paper/{identifier}"
    params = {"fields": "abstract"}

    headers = {}
    if api_key:
        headers["x-api-key"] = api_key

    for attempt in range(backoff.max_attempts):
        limiter.wait()

        if debug:
            print(f"DEBUG: GET {url}", file=sys.stderr)

        try:
            response = requests.get(url, params=params, headers=headers, timeout=30)
            limiter.record()

            if response.status_code == 200:
                data = response.json()
                if not isinstance(data, dict):
                    log_progress("S2: malformed response body (not a JSON object)")
                    return PROBE_TRANSPORT, None
                abstract = data.get("abstract")
                if abstract:
                    log_progress(f"Found abstract from S2 ({len(abstract)} chars)")
                    return PROBE_OK, abstract
                log_progress("S2: Paper found but no abstract")
                return PROBE_EMPTY, None

            elif response.status_code == 404:
                log_progress("S2: Paper not found")
                return PROBE_EMPTY, None

            elif response.status_code == 429:
                retry_after = parse_retry_after(response.headers.get("Retry-After"))
                if not backoff.wait(attempt, retry_after=retry_after):
                    log_progress("S2: Rate limit exceeded, giving up")
                    return PROBE_TRANSPORT, None
                continue

            else:
                log_progress(f"S2: API error {response.status_code}")
                return PROBE_TRANSPORT, None

        except requests.exceptions.RequestException as e:
            if attempt < backoff.max_attempts - 1:
                backoff.wait(attempt)
                continue
            log_progress(f"S2: Network error: {e}")
            return PROBE_TRANSPORT, None

    return PROBE_TRANSPORT, None


# =============================================================================
# Source 2: OpenAlex
# =============================================================================

def reconstruct_abstract(inverted_index: dict) -> str:
    """Reconstruct abstract from OpenAlex inverted index format."""
    if not inverted_index:
        return None

    words = []
    for word, positions in inverted_index.items():
        for pos in positions:
            words.append((pos, word))

    words.sort(key=lambda x: x[0])
    return " ".join(word for _, word in words)


def get_abstract_from_openalex(
    doi: str,
    email: Optional[str],
    limiter,
    backoff: ExponentialBackoff,
    debug: bool = False
) -> Optional[str]:
    """Try to get abstract from OpenAlex by DOI.

    The text-or-None view of probe_openalex; see it for the status
    vocabulary and for where the request behavior lives.
    """
    status, abstract = probe_openalex(doi, email, limiter, backoff, debug)
    return abstract if status == PROBE_OK else None


def probe_openalex(
    doi: str,
    email: Optional[str],
    limiter,
    backoff: ExponentialBackoff,
    debug: bool = False
) -> tuple[str, Optional[str]]:
    """OpenAlex abstract lookup, reporting WHY there is no text.

    Status vocabulary as in probe_s2. Daily-budget exhaustion is
    PROBE_TRANSPORT, not PROBE_EMPTY: a quota wall is a non-answer about
    the work, and reading it as "OpenAlex has no abstract" would let a
    quota outage look like evidence.
    """
    log_progress(f"Trying OpenAlex: {doi}")

    # Clean DOI
    if doi.startswith("https://doi.org/"):
        doi = doi[16:]
    elif doi.startswith("http://doi.org/"):
        doi = doi[15:]

    url = f"https://api.openalex.org/works/doi:{doi}"
    params = openalex_params(email)
    headers = openalex_headers()

    for attempt in range(backoff.max_attempts):
        limiter.wait()

        if debug:
            print(f"DEBUG: GET {url}", file=sys.stderr)

        try:
            response = requests.get(url, params=params, headers=headers, timeout=30)
            limiter.record()

            if response.status_code == 200:
                data = response.json()
                if not isinstance(data, dict):
                    log_progress("OpenAlex: malformed response body (not a JSON object)")
                    return PROBE_TRANSPORT, None
                inverted_index = data.get("abstract_inverted_index")
                if inverted_index:
                    if not isinstance(inverted_index, dict):
                        log_progress("OpenAlex: malformed abstract_inverted_index")
                        return PROBE_TRANSPORT, None
                    abstract = reconstruct_abstract(inverted_index)
                    if abstract:
                        log_progress(f"Found abstract from OpenAlex ({len(abstract)} chars)")
                        return PROBE_OK, abstract
                log_progress("OpenAlex: Paper found but no abstract")
                return PROBE_EMPTY, None

            elif response.status_code == 404:
                log_progress("OpenAlex: Paper not found")
                return PROBE_EMPTY, None

            elif response.status_code == 429:
                if openalex_budget_exhausted(response):
                    # Budget exhaustion resets at midnight UTC, so every retry
                    # is dead time: ExponentialBackoff clamps Retry-After to
                    # max_delay (60 s) but still burns 4 of them per call.
                    log_progress(
                        "OpenAlex: daily budget exhausted (resets midnight UTC); "
                        "set OPENALEX_API_KEY for 10x headroom - skipping OpenAlex"
                    )
                    return PROBE_TRANSPORT, None
                retry_after = parse_retry_after(response.headers.get("Retry-After"))
                if not backoff.wait(attempt, retry_after=retry_after):
                    log_progress("OpenAlex: Rate limit exceeded, giving up")
                    return PROBE_TRANSPORT, None
                continue

            else:
                log_progress(f"OpenAlex: API error {response.status_code}")
                return PROBE_TRANSPORT, None

        except requests.exceptions.RequestException as e:
            if attempt < backoff.max_attempts - 1:
                backoff.wait(attempt)
                continue
            log_progress(f"OpenAlex: Network error: {e}")
            return PROBE_TRANSPORT, None

    return PROBE_TRANSPORT, None


# =============================================================================
# Source 3: CORE
# =============================================================================

def get_abstract_from_core(
    doi: Optional[str] = None,
    title: Optional[str] = None,
    author: Optional[str] = None,
    year: Optional[int] = None,
    api_key: Optional[str] = None,
    limiter=None,
    backoff: ExponentialBackoff = None,
    debug: bool = False
) -> Optional[str]:
    """Try to get abstract from CORE by DOI or title+author.

    The text-or-None view of probe_core; see it for the status vocabulary
    and for where the request behavior lives.
    """
    status, abstract = probe_core(
        doi=doi, title=title, author=author, year=year, api_key=api_key,
        limiter=limiter, backoff=backoff, debug=debug
    )
    return abstract if status == PROBE_OK else None


def probe_core(
    doi: Optional[str] = None,
    title: Optional[str] = None,
    author: Optional[str] = None,
    year: Optional[int] = None,
    api_key: Optional[str] = None,
    limiter=None,
    backoff: ExponentialBackoff = None,
    debug: bool = False
) -> tuple[str, Optional[str]]:
    """CORE abstract lookup, reporting WHY there is no text.

    Status vocabulary as in probe_s2. PROBE_EMPTY covers "searched and
    nothing usable came back" -- including results whose abstract is too
    short or whose title does not match -- because that is CORE answering
    about this identity.
    """
    if doi:
        log_progress(f"Trying CORE: DOI {doi}")
        # Clean DOI
        if doi.startswith("https://doi.org/"):
            doi = doi[16:]
        elif doi.startswith("http://doi.org/"):
            doi = doi[15:]
        query = f'doi:"{doi}"'
    elif title:
        log_progress(f"Trying CORE: title '{title}'")
        query_parts = [f'title:"{title}"']
        if author:
            query_parts.append(f'authors:"{author}"')
        query = " AND ".join(query_parts)
    else:
        return PROBE_EMPTY, None

    url = "https://api.core.ac.uk/v3/search/works"
    params = {"q": query, "limit": 5}

    headers = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    for attempt in range(backoff.max_attempts):
        limiter.wait()

        if debug:
            print(f"DEBUG: GET {url} q={query}", file=sys.stderr)

        try:
            response = requests.get(url, params=params, headers=headers, timeout=30)
            limiter.record()

            if response.status_code == 200:
                data = response.json()
                if not isinstance(data, dict):
                    log_progress("CORE: malformed response body (not a JSON object)")
                    return PROBE_TRANSPORT, None
                results = data.get("results", [])
                if not isinstance(results, list):
                    log_progress("CORE: malformed results (not a list)")
                    return PROBE_TRANSPORT, None

                for work in results:
                    if not isinstance(work, dict):
                        log_progress("CORE: malformed result entry (not a JSON object)")
                        return PROBE_TRANSPORT, None
                    abstract = work.get("abstract")
                    if abstract and len(abstract) > 50:  # Filter out very short "abstracts"
                        # If searching by title, verify it's a reasonable match
                        if title:
                            work_title = work.get("title", "").lower()
                            search_title = title.lower()
                            # Basic title matching
                            if search_title[:30] in work_title or work_title[:30] in search_title:
                                log_progress(f"Found abstract from CORE ({len(abstract)} chars)")
                                return PROBE_OK, abstract
                        else:
                            log_progress(f"Found abstract from CORE ({len(abstract)} chars)")
                            return PROBE_OK, abstract

                log_progress("CORE: No abstract found")
                return PROBE_EMPTY, None

            elif response.status_code == 429:
                retry_after = parse_retry_after(response.headers.get("Retry-After"))
                if not backoff.wait(attempt, retry_after=retry_after):
                    log_progress("CORE: Rate limit exceeded, giving up")
                    return PROBE_TRANSPORT, None
                continue

            else:
                log_progress(f"CORE: API error {response.status_code}")
                return PROBE_TRANSPORT, None

        except requests.exceptions.RequestException as e:
            if attempt < backoff.max_attempts - 1:
                backoff.wait(attempt)
                continue
            log_progress(f"CORE: Network error: {e}")
            return PROBE_TRANSPORT, None

    return PROBE_TRANSPORT, None


# =============================================================================
# Lookups by database id (PL-70)
# =============================================================================

# CORE serves stubs as abstracts; the title route's floor, kept here too.
_CORE_MIN_ABSTRACT = 50


def _get_json_by_id(label: str, url: str, params: dict, headers: dict,
                    limiter, backoff: ExponentialBackoff, debug: bool,
                    budget_exhausted=None) -> tuple[str, Optional[dict]]:
    """One GET of a record by id, with the probes' retry rules: (PROBE_OK,
    body) on a 200 JSON object, (PROBE_NOT_FOUND, None) on a 404,
    (PROBE_TRANSPORT, None) on everything else (HTTP error, 401/403,
    exhausted retries, network failure, a body that is not a JSON object).
    `budget_exhausted(response)` marks a quota 429 that no retry can cure."""
    for attempt in range(backoff.max_attempts):
        limiter.wait()
        if debug:
            print(f"DEBUG: GET {url}", file=sys.stderr)
        try:
            response = requests.get(url, params=params, headers=headers, timeout=30)
            limiter.record()
            if response.status_code == 200:
                data = response.json()
                if not isinstance(data, dict):
                    log_progress(f"{label}: malformed response body (not a JSON object)")
                    return PROBE_TRANSPORT, None
                return PROBE_OK, data
            if response.status_code == 404:
                log_progress(f"{label}: record not found")
                return PROBE_NOT_FOUND, None
            if response.status_code == 429:
                if budget_exhausted is not None and budget_exhausted(response):
                    log_progress(f"{label}: daily budget exhausted - skipping")
                    return PROBE_TRANSPORT, None
                retry_after = parse_retry_after(response.headers.get("Retry-After"))
                if not backoff.wait(attempt, retry_after=retry_after):
                    log_progress(f"{label}: rate limit exceeded, giving up")
                    return PROBE_TRANSPORT, None
                continue
            log_progress(f"{label}: API error {response.status_code}")
            return PROBE_TRANSPORT, None
        except requests.exceptions.RequestException as e:
            if attempt < backoff.max_attempts - 1:
                backoff.wait(attempt)
                continue
            log_progress(f"{label}: network error: {e}")
            return PROBE_TRANSPORT, None
    return PROBE_TRANSPORT, None


def _normalizer():
    """`bib_build.normalize`, from the literature-review scripts (the record
    shape the identity check reads, one owner). Imported on use: no other
    path of this module needs it."""
    here = os.path.dirname(os.path.abspath(__file__))
    scripts = os.path.join(os.path.dirname(os.path.dirname(here)),
                           "literature-review", "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import bib_build
    return bib_build.normalize


def probe_by_id(
    source: str,
    id_: str,
    ctx: dict,
    *,
    keys: dict,
) -> tuple[str, Optional[str], Optional[dict]]:
    """A record by its own database id, with its abstract and its identity:
    (status, text, meta), `meta` being `bib_build.normalize`'s record
    (title, authors, year, ...), so the caller can decide whether this is the
    work it wants (`bib_build.record_is_entry`); nothing here does.

    `source` is `s2` (paperId), `openalex` (W id) or `core`; `ctx` is
    `build_source_context`'s; `keys` carries `s2_api_key`, `openalex_email`
    and `core_api_key`. Statuses: PROBE_OK (text and meta); PROBE_EMPTY (the
    record exists and has no usable abstract; meta is returned); PROBE_NOT_FOUND
    (404, or no id to ask with); PROBE_TRANSPORT (we could not ask or did not
    get an answer: an outage, a quota wall, a malformed body, CORE without a
    key). A non-answer is never a not-found. Never raises, except a
    ValueError for an unknown source.
    """
    if source not in ("s2", "openalex", "core"):
        raise ValueError(f"unknown source: {source!r}")
    id_ = (id_ or "").strip()
    if not id_:
        return PROBE_NOT_FOUND, None, None
    from urllib.parse import quote
    ident = quote(id_, safe="")
    s2_key = keys.get("s2_api_key")
    try:
        if source == "s2":
            import s2_formatters
            log_progress(f"Trying Semantic Scholar by id: {id_}")
            headers = {"x-api-key": s2_key} if s2_key else {}
            status, data = _get_json_by_id(
                "S2", f"{s2_formatters.S2_BASE_URL}/paper/{ident}",
                {"fields": s2_formatters.S2_PAPER_FIELDS}, headers,
                ctx["s2_limiter"], ctx["s2_backoff"], False)
            record = s2_formatters.format_paper(data, include_extended=False) if data else None
            text = (record or {}).get("abstract")
        elif source == "openalex":
            import search_openalex
            log_progress(f"Trying OpenAlex by id: {id_}")
            status, data = _get_json_by_id(
                "OpenAlex", f"https://api.openalex.org/works/{ident}",
                openalex_params(keys.get("openalex_email")), openalex_headers(),
                ctx["openalex_limiter"], ctx["other_backoff"], False,
                budget_exhausted=openalex_budget_exhausted)
            record = search_openalex.format_work(data) if data else None
            text = (record or {}).get("abstract")
        else:
            core_key = keys.get("core_api_key")
            if not core_key:
                log_progress("CORE: no API key - cannot look up by id")
                return PROBE_TRANSPORT, None, None
            import search_core
            log_progress(f"Trying CORE by id: {id_}")
            status, data = _get_json_by_id(
                "CORE", f"{search_core.CORE_BASE_URL}/works/{ident}", {},
                {"Authorization": f"Bearer {core_key}"},
                ctx["core_limiter"], ctx["other_backoff"], False)
            record = search_core.format_work(data) if data else None
            text = (record or {}).get("abstract")
            if isinstance(text, str) and len(text) <= _CORE_MIN_ABSTRACT:
                text = None
        if status != PROBE_OK:
            return status, None, None
        meta = _normalizer()(source, record)
        if isinstance(text, str) and text.strip():
            return PROBE_OK, text, meta
        return PROBE_EMPTY, None, meta
    except Exception as e:  # noqa: BLE001 - a response of the wrong shape is a non-answer
        log_progress(f"{source}: unreadable record: {type(e).__name__}")
        return PROBE_TRANSPORT, None, None


# =============================================================================
# Main Resolution Logic
# =============================================================================

def build_source_context(s2_api_key: Optional[str] = None) -> dict:
    """Rate limiters and retry budgets for the three API sources.

    One owner of the tuning: resolve_abstract and
    enrich_bibliography.corroborate_abstract both build their clients
    here, so a change to a limiter or a retry budget cannot land on one
    path and silently miss the other.
    """
    # Fewer retries than main S2 scripts: abstract resolution has fallback sources
    if s2_api_key:
        s2_backoff = ExponentialBackoff(max_attempts=3, base_delay=1.0)
    else:
        s2_backoff = ExponentialBackoff(max_attempts=5, base_delay=2.0)
    return {
        # Auth-aware for S2
        "s2_limiter": get_limiter("semantic_scholar", authenticated=bool(s2_api_key)),
        "openalex_limiter": get_limiter("openalex"),
        "core_limiter": get_limiter("core"),
        "s2_backoff": s2_backoff,
        "other_backoff": ExponentialBackoff(max_attempts=3, base_delay=1.0),
    }


def _abstract_key(*, doi=None, s2_id=None, openalex_id=None, core_id=None,
                  title=None, author=None, year=None, screened=False,
                  core=False, route=None) -> str:
    """The abstract cache's key (version 2: all three database ids; the
    entry is `[text, source, meta]`). `route` names a lookup that is not the
    fallback chain, so the two never share an entry."""
    extra = {"route": route} if route else {}
    return cache_key("abstract", v=2, doi=(doi or "").strip().lower() or None,
                     s2_id=s2_id, openalex_id=openalex_id, core_id=core_id,
                     title=title, author=author, year=str(year) if year else None,
                     screened=screened, core=core, **extra)


def _cached_found(hit) -> Optional[tuple]:
    """(text, source, meta) of a cache entry that holds a found text, else None."""
    if (isinstance(hit, list) and len(hit) == 3 and isinstance(hit[0], str) and hit[0]
            and (hit[2] is None or isinstance(hit[2], dict))):
        return hit[0], hit[1], hit[2]
    return None


def resolve_abstract(
    doi: Optional[str] = None,
    s2_id: Optional[str] = None,
    title: Optional[str] = None,
    author: Optional[str] = None,
    year: Optional[int] = None,
    s2_api_key: Optional[str] = None,
    openalex_email: Optional[str] = None,
    core_api_key: Optional[str] = None,
    debug: bool = False,
    accept=None,
    openalex_id: Optional[str] = None,
    core_id: Optional[str] = None,
) -> tuple[Optional[str], Optional[str]]:
    """`_resolve_abstract_live`, with a found abstract cached (search_cache,
    7-day TTL) under the query's identifiers.

    Verify and enrichment ask for the same works; without the cache, the bib
    step re-fetched every abstract Verify had just fetched (12 minutes for a
    200-entry domain), and a call-bound worker killed mid-enrichment started
    the domain over with nothing kept. Only a found text is cached: "no
    abstract", a text the screen failed, and outages are asked again; a cached
    text is screened again on every hit. This is discovery, not
    attestation: the evidence barrier's corroboration re-fetches each source
    live through the probe functions, never through this cache.

    The cache key (version 2) carries all three database ids and the entry is
    `[text, source, meta]` (meta is None on this chain; `resolve_abstract_by_id`
    fills it). An `openalex_id` or `core_id` makes the chain ask that source by
    id; the identity of what comes back is NOT checked here.
    """
    key = _abstract_key(doi=doi, s2_id=s2_id, openalex_id=openalex_id, core_id=core_id,
                        title=title, author=author, year=year,
                        screened=accept is not None, core=bool(core_api_key))
    hit = _cached_found(get_cache(key))
    if hit is not None and (accept is None or accept(hit[0])):
        return hit[0], hit[1]
    abstract, source = _resolve_abstract_live(
        doi=doi, s2_id=s2_id, title=title, author=author, year=year,
        s2_api_key=s2_api_key, openalex_email=openalex_email,
        core_api_key=core_api_key, debug=debug, accept=accept,
        openalex_id=openalex_id, core_id=core_id)
    if abstract and (accept is None or accept(abstract)):
        # A text the screen failed (the fallback) is not kept: next time the
        # sources are asked again.
        put_cache(key, [abstract, source, None])
    return abstract, source


def resolve_abstract_by_id(
    source: str,
    id_: str,
    *,
    s2_api_key: Optional[str] = None,
    openalex_email: Optional[str] = None,
    core_api_key: Optional[str] = None,
) -> tuple[str, Optional[str], Optional[dict]]:
    """`probe_by_id` of one database id and nothing else (no DOI or title
    route), with a found text cached under that id: (status, text, meta).

    Only a found text and its record are kept, as `[text, source, meta]`; a
    record without an abstract, a 404 and an outage are asked again, so a
    source that is down is never remembered as having no such record. A hit
    carries the record it was found with, so the caller decides identity for
    the entry at hand on cached and live results alike. A probe that raises
    is a non-answer (PROBE_TRANSPORT).
    """
    ids = {"s2_id": id_ if source == "s2" else None,
           "openalex_id": id_ if source == "openalex" else None,
           "core_id": id_ if source == "core" else None}
    key = _abstract_key(core=bool(core_api_key), route="id", **ids)
    hit = _cached_found(get_cache(key))
    if hit is not None and hit[1] == source and hit[2] is not None:
        return PROBE_OK, hit[0], hit[2]
    try:
        status, text, meta = probe_by_id(
            source, id_, build_source_context(s2_api_key),
            keys={"s2_api_key": s2_api_key, "openalex_email": openalex_email,
                  "core_api_key": core_api_key})
    except ValueError:
        raise
    except Exception as e:  # noqa: BLE001 - never raises into a sweep
        log_progress(f"{source}: id lookup failed: {type(e).__name__}")
        return PROBE_TRANSPORT, None, None
    if status == PROBE_OK and text and meta is not None:
        put_cache(key, [text, source, meta])
    return status, text, meta


def _resolve_abstract_live(
    doi: Optional[str] = None,
    s2_id: Optional[str] = None,
    title: Optional[str] = None,
    author: Optional[str] = None,
    year: Optional[int] = None,
    s2_api_key: Optional[str] = None,
    openalex_email: Optional[str] = None,
    core_api_key: Optional[str] = None,
    debug: bool = False,
    accept=None,
    openalex_id: Optional[str] = None,
    core_id: Optional[str] = None,
) -> tuple[Optional[str], Optional[str]]:
    """
    Try to resolve abstract from multiple sources.

    `accept`, if given, is a test a source's text must pass to win: a text
    that fails it sends the search on to the next source (enrichment passes
    the usability screen, so a stub at one source does not hide a real
    abstract at another). When no text passes, the first text found is
    returned, so nothing is lost; the evidence barrier still screens it.

    Returns:
        Tuple of (abstract, source) where source is "s2", "openalex", or "core"
        Returns (None, None) if no abstract found
    """
    first: tuple[Optional[str], Optional[str]] = (None, None)

    def take(abstract, source):
        nonlocal first
        if not abstract:
            return False
        if accept is None or accept(abstract):
            return True
        if first == (None, None):
            first = (abstract, source)
        if debug:
            log_progress(f"  {source} abstract unusable -- trying the next source")
        return False

    ctx = build_source_context(s2_api_key)
    s2_limiter = ctx["s2_limiter"]
    openalex_limiter = ctx["openalex_limiter"]
    core_limiter = ctx["core_limiter"]
    s2_backoff = ctx["s2_backoff"]
    other_backoff = ctx["other_backoff"]

    # Source 1: Semantic Scholar (by S2 ID or DOI)
    if s2_id or doi:
        abstract = get_abstract_from_s2(
            s2_id=s2_id, api_key=s2_api_key, limiter=s2_limiter,
            backoff=s2_backoff, debug=debug, doi=doi
        )
        if take(abstract, "s2"):
            return abstract, "s2"

    keys = {"s2_api_key": s2_api_key, "openalex_email": openalex_email,
            "core_api_key": core_api_key}

    # Source 2: OpenAlex (by its own id, else by DOI)
    if openalex_id:
        status, abstract, _meta = probe_by_id("openalex", openalex_id, ctx, keys=keys)
        if take(abstract, "openalex"):
            return abstract, "openalex"
    elif doi:
        abstract = get_abstract_from_openalex(doi, openalex_email, openalex_limiter, other_backoff, debug)
        if take(abstract, "openalex"):
            return abstract, "openalex"

    # Source 3: CORE (by DOI or title+author) — only when a CORE key was
    # resolved (from the environment OR an explicit --core-api-key). Without a
    # key the unauthenticated tier only rate-limits, so skip rather than burn
    # futile "Trying CORE" attempts. Gate on the resolved param,
    # not os.environ, so an explicit key with CORE_API_KEY unset in the
    # environment still works (mirrors search_core.py, which gates on
    # args.api_key).
    if core_api_key:
        if core_id:
            status, abstract, _meta = probe_by_id("core", core_id, ctx, keys=keys)
        else:
            abstract = get_abstract_from_core(
                doi=doi, title=title, author=author, year=year,
                api_key=core_api_key, limiter=core_limiter, backoff=other_backoff, debug=debug
            )
        if take(abstract, "core"):
            return abstract, "core"
    elif debug:
        log_progress("Skipping CORE (no CORE_API_KEY configured)")

    return first


def main():
    load_dotenv(find_dotenv(usecwd=True), override=True)  # must run before argparse defaults read os.environ
    parser = argparse.ArgumentParser(
        description="Resolve paper abstract from multiple sources"
    )
    parser.add_argument(
        "--doi",
        help="Paper DOI"
    )
    parser.add_argument(
        "--s2-id",
        help="Semantic Scholar paper ID"
    )
    parser.add_argument(
        "--title",
        help="Paper title (for CORE search)"
    )
    parser.add_argument(
        "--author",
        help="Author name (use with --title)"
    )
    parser.add_argument(
        "--year",
        type=int,
        help="Publication year (use with --title)"
    )
    parser.add_argument(
        "--s2-api-key",
        default=os.environ.get("S2_API_KEY", ""),
        help="Semantic Scholar API key"
    )
    parser.add_argument(
        "--openalex-email",
        default=os.environ.get("OPENALEX_EMAIL", ""),
        help="Email for OpenAlex polite pool"
    )
    parser.add_argument(
        "--core-api-key",
        default=os.environ.get("CORE_API_KEY", ""),
        help="CORE API key (optional)"
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Print debug information"
    )

    args = parser.parse_args()

    # Build query dict for output
    query = {}
    if args.doi:
        query["doi"] = args.doi
    if args.s2_id:
        query["s2_id"] = args.s2_id
    if args.title:
        query["title"] = args.title
    if args.author:
        query["author"] = args.author
    if args.year:
        query["year"] = args.year

    # Validate: need at least one identifier
    if not args.doi and not args.s2_id and not args.title:
        output_error(
            query,
            "config_error",
            "Must provide --doi, --s2-id, or --title",
            exit_code=2
        )

    try:
        abstract, source = resolve_abstract(
            doi=args.doi,
            s2_id=args.s2_id,
            title=args.title,
            author=args.author,
            year=args.year,
            s2_api_key=args.s2_api_key,
            openalex_email=args.openalex_email,
            core_api_key=args.core_api_key,
            debug=args.debug
        )

        if abstract:
            output_result("success", query, abstract, source)
        else:
            log_progress("No abstract found from any source")
            output_result("not_found", query)

    except Exception as e:
        output_error(query, "api_error", str(e), exit_code=3)


if __name__ == "__main__":
    main()
