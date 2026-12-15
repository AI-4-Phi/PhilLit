"""Flag entries published in venues OpenAlex barely records.

The rule (validated 2026-08-05 against 9 predatory-shape candidates found by a
free name scan of all 928 corpus venues, and 48 legitimate philosophy venues
chosen to stress it -- open-access, non-Anglophone, area-specialist, new):

    flag iff the venue RESOLVES in OpenAlex
            AND is_core is false
            AND is_in_doaj is false
            AND h_index < 15,

evaluated over the HIGHEST-h same-named source. Result: 4/9 candidates
flagged, 0/48 false positives. The two bounds are separate measurements:
zero false positives holds all the way from T=5 to T=19, while recall
reaches its 4/9 maximum only at T=14 and stays there through T=19. So
T=14..19 is the band with BOTH, and T=15 sits at that band's CONSERVATIVE
end, one step in from the recall floor, not at its midpoint. (T=14 is the
recall floor, not where false positives start -- calling 14..19 "the
FP-free plateau" mislabels which bound is which.)

Three properties are load-bearing and must not be "simplified" away:

- `is_core` ALONE is prohibited: it misfires on 7 of the 120 most-frequent
  corpus venues, every one legitimate (Journal of Moral Philosophy, Political
  Theory, Phronesis, Kantian Review, ...).
- DOAJ is useless as a NEGATIVE signal (Mind, Nous and Philosophical Review
  are all `is_in_doaj: false`) but sound as a POSITIVE rescue -- it is what
  saves Norsk Filosofisk Tidsskrift at h=11.
- Unresolved is never flagged. Absence of evidence is not evidence, and a
  false discredit costs more than a miss.

`vet_venues` never raises. That guarantee is scoped to `vet_venues`, which
enforces it in its own body rather than relying on its leaves: the leaf
helpers (`normalize_venue_name`, `record_from_hits`, `select_best_hit`)
assume well-typed input and DO raise on input `vet_venues` never hands
them. Only one such shape is reachable from real data -- two same-named
OpenAlex sources where one reports a stringly-typed `h_index`, which makes
`select_best_hit` raise a TypeError -- and `lookup_venue`'s blanket except
catches it, so it degrades to outcome "error" and counts toward
MAX_CONSECUTIVE_ERRORS like any other failed lookup.

A missing OPENALEX_API_KEY, a PHILLIT_VET_VENUES of off/0/false/no (or an
unrecognized value, which reads as off-with-explanation, never as on), or an
empty name list produces no flags at all (status "skipped" for the first
two, a no-op "complete" pass for the last). The flag decouples two operator
decisions: a key can be supplied purely for the 10x daily budget without
also switching vetting on. Vetting never runs unkeyed, even under an
explicit PHILLIT_VET_VENUES=1 -- an unkeyed pass would spend the whole
unauthenticated search budget.

A pass that hits a transport error, exhausts its OpenAlex
budget, or trips one of the two bounds (MAX_CONSECUTIVE_ERRORS,
PASS_DEADLINE_SECONDS) KEEPS every verdict it did resolve and reports itself
as "partial" rather than discarding them -- an independently resolved
verdict from earlier in the pass is still evidence-backed even though the
pass as a whole did not finish.

Two documented limits:

- Venue names are matched by normalized full name only. Abbreviations and
  BibTeX macros (`J. Philos.`, `journal = jphil`) do not resolve and are
  simply never flagged. PhilLit's own producers always write braced full
  venue names (docs/conventions.md), so this bites only on hand-imported
  bibliographies.
- The name fold strips non-ASCII letters. The same fold runs on both sides
  of the comparison (the bib field, and OpenAlex's display_name /
  alternate_titles), but symmetry of the FUNCTION is not symmetry of the
  RESULT: it only follows that accented names still match when both sides
  spell the accent the same way. That holds for raw Unicode
  (`Nous` with a circumflex -> `no s` on both sides, MATCH) and fails for
  LaTeX-escaped accents, which is how BibTeX usually carries them. The
  escape's punctuation folds to a SPACE, so the two sides diverge by a
  whole token, not by a character (verified 2026-08-06):

      bib `Cr{\\'i}tica`  -> `cr i tica`  vs  OpenAlex `Critica` -> `cr tica`
      bib `No\\^us`       -> `no us`      vs  OpenAlex `Nous`    -> `no s`
      bib `{\\'E}thique`  -> `e thique`   vs  OpenAlex `Ethique` -> `thique`

  Such venues simply never resolve, so they are never flagged: a known
  RECALL gap inside the declared fail-open envelope, NOT a false-flag path.
  Eight distinct journal values in the local review corpus are of this
  shape. Unescaping LaTeX accents before the fold would be a feature, not
  a fix, and is deliberately out of scope here. A wholly non-Latin name
  folds to empty and is skipped, also fail-open.
"""
from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent.parent / "philosophy-research" / "scripts")
)

from search_cache import cache_key, get_cache, put_cache  # noqa: E402

import requests  # noqa: E402
from rate_limiter import (  # noqa: E402
    get_limiter,
    openalex_budget_exhausted,
    openalex_headers,
    openalex_key_unusable,
    openalex_params,
)

VENUE_STATUS_FIELD = "venue_status"
STATUS_LOW_VISIBILITY = "low-visibility"

H_INDEX_THRESHOLD = 15
# Venue standing moves on a scale of years, and a name lookup costs 10 OpenAlex
# credits, so the cache is deliberately long-lived (measured: a review touches
# ~40-80 distinct journals).
CACHE_TTL_SECONDS = 180 * 24 * 3600
# Bounds the spend of a single run: 80 lookups = 800 of a keyed 10,000/day.
# Overflow is REPORTED, never silent. PHILLIT_VET_MAX_LOOKUPS overrides it
# (`_max_lookups`): a host whose every review starts with a cold cache (one
# cache per tenant) reaches 80 on a large review.
MAX_LOOKUPS_PER_RUN = 80
# 80 cold names at a 30s timeout is 40 minutes inside the workflow's slowest
# step -- both bounds stop a pass early rather than let it run that long.
MAX_CONSECUTIVE_ERRORS = 3
# The deadline is checked before each lookup's rate-limiter wait AND again
# after it, right before the request, so it bounds the LOOP, not the pass:
# one in-flight request can still take up to REQUEST_TIMEOUT (30s, defined
# below) after the deadline is hit. Worst-case wall time for a pass is
# therefore PASS_DEADLINE_SECONDS + REQUEST_TIMEOUT, not PASS_DEADLINE_SECONDS
# alone. The barrier runs ONE metadata window of this length for two passes
# (status_notice, then venue vetting): it passes vet_venues an absolute
# `deadline`, and the at-most-one late request is then either service's.
PASS_DEADLINE_SECONDS = 120.0
# A stale CLEAR verdict costs a miss (tolerable); a stale FLAG keeps
# discrediting a venue that has since joined DOAJ, gone core, or grown past
# the threshold -- so flagged records get a much shorter TTL than clear ones.
FLAGGED_CACHE_TTL_SECONDS = 45 * 24 * 3600
RECORD_SCHEMA_VERSION = 1


def normalize_venue_name(name) -> str:
    """Fold a venue name to its comparison key.

    Same normalization on both sides of the match (bib field and OpenAlex
    display_name / alternate_titles), so `Politics, Philosophy & Economics`
    and `Politics Philosophy and Economics` are one venue.
    """
    s = (name or "").lower().replace("&", "and")
    s = re.sub(r"^(the)\s+", "", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _h_of(hit: dict) -> int:
    return ((hit or {}).get("summary_stats") or {}).get("h_index") or 0


def select_best_hit(hits: list[dict]) -> dict | None:
    """The highest-h source among same-named ones (two `Phronesis` exist)."""
    if not hits:
        return None
    return max(hits, key=_h_of)


def record_from_hits(hits: list[dict]) -> dict:
    """The cacheable EVIDENCE record -- never a verdict.

    Caching the facts rather than the boolean means a future threshold change
    costs no OpenAlex credits.
    """
    best = select_best_hit(hits)
    if best is None:
        return {"schema_version": RECORD_SCHEMA_VERSION, "resolved": False,
                "fetched_at": time.time()}
    h_index = (best.get("summary_stats") or {}).get("h_index")
    is_core = best.get("is_core")
    is_in_doaj = best.get("is_in_doaj")
    return {
        "schema_version": RECORD_SCHEMA_VERSION,
        "resolved": True,
        "matched_name": best.get("display_name"),
        # Stored RAW but type-checked: None means "OpenAlex reports no
        # value", which is not the same fact as False/0 and must not be
        # flagged (see is_flagged). A wrong-typed field (defensive -- a real
        # API should never send one) is coerced to None here rather than
        # stored malformed: storing it raw-and-broken would make the record
        # fail _valid_record_shape on every future cache read, forcing an
        # expensive re-lookup forever instead of a stable cache hit.
        "h_index": h_index if _is_int_or_none(h_index) else None,
        "is_core": is_core if _is_bool_or_none(is_core) else None,
        "is_in_doaj": is_in_doaj if _is_bool_or_none(is_in_doaj) else None,
        "works_count": best.get("works_count"),
        "fetched_at": time.time(),
    }


def is_flagged(record: dict | None, threshold: int = H_INDEX_THRESHOLD) -> bool:
    """The three-signal rule. Anything unknown or malformed reads as NOT
    flagged -- never raises, whatever shape `record` is.

    A resolved source with NO h-index is not flagged: every venue in the
    validation set had one, so a missing value is unmeasured rather than low,
    and this rule's whole design point is that a false discredit costs more
    than a miss. `is_core`/`is_in_doaj` must be the exact boolean `False` (a
    missing key, `None`, or a truthy-but-wrong-typed value like the string
    `"false"` all read as "unknown", not "no") and `h_index` must be a real
    int, not a bool (Python's `isinstance(True, int)` is True) and not a
    numeric string.
    """
    if not isinstance(record, dict) or not record.get("resolved"):
        return False
    h_index = record.get("h_index")
    return (
        record.get("is_core") is False
        and record.get("is_in_doaj") is False
        and isinstance(h_index, int)
        and not isinstance(h_index, bool)
        and h_index < threshold
    )


def _cache_key_for(name: str) -> str:
    return cache_key(source="venue", name=normalize_venue_name(name))


def _is_bool_or_none(value) -> bool:
    return value is None or isinstance(value, bool)


def _is_int_or_none(value) -> bool:
    return value is None or (isinstance(value, int) and not isinstance(value, bool))


def _valid_record_shape(record) -> bool:
    """Validate the cached record's SHAPE, not just its schema_version.

    A record that survived a schema-version match but has a malformed field
    (a string h_index, a stringly-typed is_core, ...) must still read as a
    cache miss -- schema_version alone does not guarantee the field types
    is_flagged() depends on.
    """
    if not isinstance(record, dict):
        return False
    if record.get("schema_version") != RECORD_SCHEMA_VERSION:
        return False
    resolved = record.get("resolved")
    if not isinstance(resolved, bool):
        return False
    if resolved:
        if not _is_int_or_none(record.get("h_index")):
            return False
        if not _is_bool_or_none(record.get("is_core")):
            return False
        if not _is_bool_or_none(record.get("is_in_doaj")):
            return False
    return True


def _flagged_record_expired(record: dict) -> bool:
    """Asymmetric TTL for a FLAGGED record: checked against the record's own
    `fetched_at`, not the cache file's mtime. A missing/malformed fetched_at
    is treated as expired -- fail toward re-checking, never toward keeping a
    stale discredit.
    """
    fetched_at = record.get("fetched_at")
    if not isinstance(fetched_at, (int, float)) or isinstance(fetched_at, bool):
        return True
    return (time.time() - fetched_at) > FLAGGED_CACHE_TTL_SECONDS


def cache_get(name: str) -> dict | None:
    record = get_cache(_cache_key_for(name), ttl=CACHE_TTL_SECONDS)
    if not _valid_record_shape(record):
        return None  # missing/malformed shape -- re-look-up rather than misread
    if is_flagged(record) and _flagged_record_expired(record):
        return None  # a stale FLAG is re-checked; a stale CLEAR is not
    return record


def cache_put(name: str, record: dict) -> None:
    # Defensive backstop: record_from_hits already type-checks its own
    # output, but never persist a record cache_get would reject anyway --
    # writing one would be pure waste (and could clobber a still-good older
    # entry) without ever producing a cache hit on read.
    if not _valid_record_shape(record):
        return
    put_cache(_cache_key_for(name), record)


OPENALEX_SOURCES_URL = "https://api.openalex.org/sources"
REQUEST_TIMEOUT = 30


def _sanitize_for_filter(name: str) -> str:
    """Make a raw venue name safe to interpolate into an OpenAlex `filter=`
    clause -- a DIFFERENT grammar than the free-text `search=` parameter the
    2026-08-05 measurement validated "query the raw name" against.

    A comma is the AND-separator between filter clauses, so
    `display_name.search:Politics, Philosophy & Economics` parses as two
    clauses (the second malformed) rather than one search string. Bib
    fields also carry LaTeX escapes/braces (`Politics, Philosophy \\&
    Economics`), which have no place in a query string either. Strips
    `{`, `}`, `\\`, turns commas into spaces, and collapses whitespace --
    otherwise leaves the string raw (case, `&`, and other punctuation
    survive), since OpenAlex's own search is not sensitive to those the way
    an exact match is.
    """
    s = re.sub(r"[{}\\]", "", name or "")
    s = s.replace(",", " ")
    return re.sub(r"\s+", " ", s).strip()


def lookup_venue(name: str, params: dict, headers: dict,
                 deadline: float | None = None) -> tuple[dict | None, str]:
    """One OpenAlex `sources` query. Returns (record|None, outcome).

    outcome: "ok" (record is authoritative, resolved or not),
             "budget_exhausted" (caller must stop -- Retry-After is the
             seconds to midnight UTC, so retrying burns the rest of the day),
             "auth_error" (caller must stop -- the key is missing or invalid,
             so every remaining lookup would fail identically),
             "error" (transport/HTTP; caller treats the venue as unknown),
             "deadline" (the rate-limiter wait crossed `deadline`; no
             request was sent).

    ONE attempt, deliberately: this is a plumbing pass whose failure mode is
    "no flag", so a backoff loop would buy nothing and cost the barrier time.
    """
    try:
        if deadline is None:
            get_limiter("openalex").wait()
        else:
            # Bounded by the time left (PL-39): a slot past the deadline is
            # never waited for.
            left = deadline - time.monotonic()
            if left <= 0 or get_limiter("openalex").wait(max_seconds=left) is None:
                return None, "deadline"
            if time.monotonic() >= deadline:
                return None, "deadline"
        response = requests.get(
            OPENALEX_SOURCES_URL,
            params={**params,
                    "filter": f"display_name.search:{_sanitize_for_filter(name)}",
                    "per_page": 200},
            headers=headers,
            timeout=REQUEST_TIMEOUT,
        )
        if openalex_budget_exhausted(response):
            return None, "budget_exhausted"
        if response.status_code in (401, 403):
            # Observed 2026-08-06 against the real API with a stale key:
            # HTTP 401, {"error":"Invalid or missing API key","message":
            # "API key not found"}. Bucketing it as a generic "error" made
            # the pass burn three lookups and then report "stopped after 3
            # consecutive lookup errors", which points the reader at
            # OpenAlex's availability instead of at their own key.
            return None, "auth_error"
        if response.status_code != 200:
            return None, "error"
        target = normalize_venue_name(name)
        hits = []
        for source in (response.json().get("results") or []):
            names = [source.get("display_name") or ""] + list(
                source.get("alternate_titles") or [])
            # `display_name.search` is a FUZZY filter -- a search for "Ratio"
            # returns "Ratio Juris" too. Only exact normalized matches count.
            if any(normalize_venue_name(n) == target for n in names):
                hits.append(source)
        return record_from_hits(hits), "ok"
    except Exception:
        return None, "error"


_ON_TOKENS = ("1", "true", "yes", "on")
_OFF_TOKENS = ("0", "false", "no", "off")


def _vetting_mode() -> str:
    """PHILLIT_VET_VENUES parsed strictly: 'auto' (unset or whitespace),
    'on' (1/true/yes/on), 'off' (0/false/no/off), else 'invalid'.

    Unknown values are NOT enable-intent: the flag's primary use is
    declining vetting while keeping a key for the 10x search budget, so a
    typo like 'flase' must fail toward skip-with-reason, never toward
    silently running the check the user meant to switch off.
    """
    value = os.environ.get("PHILLIT_VET_VENUES", "").strip().lower()
    if not value:
        return "auto"
    if value in _ON_TOKENS:
        return "on"
    if value in _OFF_TOKENS:
        return "off"
    return "invalid"


def _max_lookups() -> int:
    """The run's lookup cap: PHILLIT_VET_MAX_LOOKUPS when it is a positive
    integer, else MAX_LOOKUPS_PER_RUN. Read per call, never at import (the
    caller loads .env in main()). The deadline still bounds the pass."""
    value = os.environ.get("PHILLIT_VET_MAX_LOOKUPS", "").strip()
    try:
        cap = int(value) if value.isascii() and value.isdigit() else 0
    except ValueError:          # past Python's int-string digit limit
        cap = 0
    return cap if cap > 0 else MAX_LOOKUPS_PER_RUN


def vet_venues(names, deadline: float | None = None) -> dict:
    """Resolve every distinct venue name and apply the rule. Never raises.

    Gated on PHILLIT_VET_VENUES (default when unset: run iff OPENALEX_API_KEY
    is set) and on the key itself: vetting runs AFTER the Research stage's searches, so
    spending the unauthenticated $0.10/day budget here would starve the next
    review's searches -- which is why even an explicit PHILLIT_VET_VENUES=1
    does not run unkeyed. A free key raises the budget to $1/day.

    Queries OpenAlex with the RAW venue name (per normalized key, the first
    raw spelling seen after sorting the raw inputs, so the choice is
    deterministic) -- the validated measurement queried raw names, and
    stripping punctuation before the query changes what OpenAlex's fuzzy
    search ranks. The cache key and the exact-match target stay normalized
    regardless of which raw spelling was queried.

    `deadline` is an absolute time.monotonic() value; the barrier passes the
    one it shares with the status pass. Standalone, the pass makes its own,
    PASS_DEADLINE_SECONDS from when the lookups start.
    """
    result = {"status": "complete", "reason": None, "looked_up": 0,
              "cache_hits": 0, "skipped_cap": 0, "flagged": [],
              "evidence": {}, "verdicts": {}, "lookup_errors": 0,
              "errors": [], "capped": [], "unresolved": 0, "resolved": 0}
    # "Never raises" is enforced here, not just at the leaf functions: a
    # truncated cache file (EOFError), an unpicklable payload
    # (ImportError/AttributeError -- search_cache.get_cache only catches
    # OSError/PickleError), or bad input (e.g. a non-iterable `names`) would
    # otherwise propagate out of vet_venues into the evidence barrier. `stage`
    # names where things were when an unexpected exception hit, so the
    # reason says more than "something broke". Whatever verdicts were
    # resolved before the exception are kept -- result is mutated in place
    # throughout, and the except clause only touches status/reason.
    stage = "normalizing names"
    try:
        raw_by_key: dict[str, str] = {}
        for raw in sorted(n for n in (names or []) if isinstance(n, str) and n.strip()):
            key = normalize_venue_name(raw)
            if key:
                raw_by_key.setdefault(key, raw)
        distinct = sorted(raw_by_key)
        if not distinct:
            # Deliberately BEFORE the flag gates: an empty pass stays the
            # legacy no-op "complete"; config feedback for a bad flag value
            # is check_setup's job (it fires regardless of venue count).
            return result

        stage = "resolving OpenAlex params"
        mode = _vetting_mode()
        if mode == "off":
            result["status"] = "skipped"
            result["reason"] = "venue vetting disabled by PHILLIT_VET_VENUES"
            return result
        if mode == "invalid":
            result["status"] = "skipped"
            result["reason"] = ("unrecognized PHILLIT_VET_VENUES value -- expected "
                                "1/true/yes/on, 0/false/no/off, or unset; venue vetting skipped")
            return result
        params = openalex_params(os.environ.get("OPENALEX_EMAIL", ""))
        headers = openalex_headers()
        if not headers:
            result["status"] = "skipped"
            if openalex_key_unusable():
                result["reason"] = (
                    "OPENALEX_API_KEY is set but contains characters that cannot "
                    "travel in an HTTP header -- treating it as unset; venue vetting skipped")
            elif mode == "on":
                result["reason"] = (
                    "PHILLIT_VET_VENUES requests vetting but it still needs "
                    "OPENALEX_API_KEY -- an unkeyed pass would spend the whole "
                    "unauthenticated search budget (free key: openalex.org/settings/api)")
            else:
                result["reason"] = ("no OPENALEX_API_KEY -- venue vetting needs the free key "
                                    "so it does not spend the unauthenticated search budget")
            return result

        if deadline is None:
            deadline = time.monotonic() + PASS_DEADLINE_SECONDS
        consecutive_errors = 0
        max_lookups = _max_lookups()

        stage = "vetting venues"
        for venue in distinct:
            record = cache_get(venue)
            if record is not None:
                result["cache_hits"] += 1
                # Deliberately does not touch consecutive_errors: the streak
                # counts consecutive NETWORK errors, not "iterations since a
                # network success" -- a cache hit is neither.
            else:
                # Cache hits do not count against the cap or the deadline --
                # only a real network lookup does.
                if result["looked_up"] >= max_lookups:
                    result["skipped_cap"] += 1
                    result["capped"].append(venue)
                    if result["reason"] is None:
                        result["reason"] = f"lookup cap ({max_lookups}) reached"
                    continue
                outcome = None
                if time.monotonic() < deadline:
                    record, outcome = lookup_venue(raw_by_key[venue], params, headers,
                                                   deadline=deadline)
                if outcome in (None, "deadline"):
                    result["skipped_cap"] += 1
                    result["capped"].append(venue)
                    if result["reason"] is None:
                        result["reason"] = (
                            f"pass deadline ({PASS_DEADLINE_SECONDS}s) exceeded "
                            f"after {result['looked_up']} lookups")
                    continue
                result["looked_up"] += 1  # a real request was made, win or lose
                if outcome == "budget_exhausted":
                    result["status"] = "budget_exhausted"
                    result["reason"] = "OpenAlex daily budget exhausted mid-pass"
                    break
                if outcome == "auth_error":
                    # Same shape as budget exhaustion: a rejected key rejects
                    # every remaining lookup, so grinding through the rest of
                    # the list buys nothing. Status stays one of the
                    # complete/partial/skipped tokens -- the distinctness lives
                    # in the reason, which the run summary shows.
                    result["status"] = "partial"
                    result["reason"] = (
                        "OpenAlex rejected the API key (HTTP 401/403) -- "
                        "OPENALEX_API_KEY is missing or invalid, not an outage; "
                        "a fresh free key comes from openalex.org/settings/api")
                    break
                if outcome != "ok" or record is None:
                    result["lookup_errors"] += 1
                    result["errors"].append(venue)
                    consecutive_errors += 1
                    if consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                        result["status"] = "partial"
                        result["reason"] = (
                            f"stopped after {MAX_CONSECUTIVE_ERRORS} consecutive lookup errors")
                        break
                    continue  # unknown venue -- no verdict, no flag
                consecutive_errors = 0  # a successful lookup resets the streak
                cache_put(venue, record)
            flagged = is_flagged(record)
            result["verdicts"][venue] = flagged
            if record.get("resolved"):
                result["resolved"] += 1
            else:
                result["unresolved"] += 1
            if flagged:
                result["flagged"].append(venue)
                result["evidence"][venue] = record
    except Exception as exc:
        result["status"] = "partial"
        # type(exc).__name__ only -- never str(exc): the exception text can
        # carry arbitrary content from an untrusted payload (a pickle blob,
        # an OpenAlex response), including non-ASCII this repo forbids in
        # output.
        result["reason"] = f"unexpected error while {stage}: {type(exc).__name__}"
    finally:
        result["flagged"].sort()
        if result["status"] == "complete" and (result["lookup_errors"] or result["skipped_cap"]):
            result["status"] = "partial"
            # A non-"complete" status must always EXPLAIN itself: the run
            # summary shows `reason` for a "partial" pass, so a
            # null reason there is a silent degradation, which the
            # fail-open-but-never-silent policy forbids. The cap and deadline
            # paths already set one; scattered lookup errors that never reach
            # MAX_CONSECUTIVE_ERRORS did not -- and that is the likeliest
            # partial in production (one flaky 500 among 40 venues).
            # Only fills a null reason: a reason set upstream (cap, deadline)
            # is more specific than this summary and must not be clobbered.
            if result["reason"] is None:
                causes = []
                if result["lookup_errors"]:
                    causes.append(f"{result['lookup_errors']} lookup error(s)")
                if result["skipped_cap"]:
                    causes.append(f"{result['skipped_cap']} name(s) not looked up")
                result["reason"] = "; ".join(causes)
    return result
