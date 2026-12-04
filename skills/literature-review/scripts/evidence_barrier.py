"""Transactional evidence barrier -- run once by the Evidence stage.

Order: manifest validation -> SEP/IEP context acquisition -> report -> stamp.
Accuracy gate: fails CLOSED. run_barrier() mutates nothing -- it returns the
report plus every domain's final stamped content and the full texts it
stamped from, built in memory; execute() then writes the full texts, then
atomically the report, then each bib, re-pointing that
domain's accepted cleaning ledger as soon as its bib lands. A crash before
the write phase leaves every file untouched; a crash mid-write leaves a
prefix of domains stamped and re-pointed with exit 1 (documented residual
-- the pipeline blocks on a nonzero exit (`pipeline.py` decide, Evidence), and unstamped files read as
all-EVIDENCE-NONE downstream).
Per-domain problems degrade (status: "degraded") and can only demote the
affected entries. All maps are per-domain: same-key entries in different
domains never share attestations.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import enrich_bibliography as eb
from enrich_bibliography import add_field_to_entry
import resolve_context as rc
import stamp_evidence as se
import bib_fields  # noqa: E402
import web_evidence as wv
import year_suffix as ys
import abstract_usability as au

# The same sys.path dance year_suffix.py does, and self-sufficient on
# purpose: reaching bib_identity only because year_suffix happened to import
# it first would break the moment that import changed. It is the ONE owner of
# the same-work grouping rule, shared with generate_bibliography's Check-stage
# advisory -- a local re-implementation in either is the drift failure mode
# the shared placement exists to prevent.
_hooks_dir = Path(__file__).resolve().parent.parent.parent.parent / "hooks"
sys.path.insert(0, str(_hooks_dir))
from bib_identity import (  # noqa: E402
    first_author_surname, same_work_key, same_work_year)
from ledger_binding import (  # noqa: E402
    BINDING_SCHEMA_VERSION, ENRICHMENT_SCHEMA_VERSION,
    bib_file_sha256, bib_text_sha256, binding_holds,
)

sys.path.pop(0)

try:
    import venue_vetting as vv
except Exception:  # optional pass -- never block the accuracy gate
    vv = None

# The CrossRef publication-status pass (`status_notice`, PL-39). Optional
# like venue vetting: a broken import costs the field, never the gate.
try:
    import status_notice as sn
except Exception:
    sn = None

# The full-text library (EVIDENCE-FULLTEXT). Guarded like venue_vetting: the
# tier is an UPGRADE, so a broken import must cost the tier (reported as
# `pass_error`), never the accuracy gate.
try:
    import fulltext as ft
except Exception:
    ft = None


# The cleaning ledger's version is a FLOOR (see ledger_binding): below the
# binding there is no content check, so accepting an older one would be a
# downgrade path straight past it. The enrichment ledger is pinned to the one
# version its producer writes.
_CLEANING_VERSIONS = frozenset({BINDING_SCHEMA_VERSION})
_ENRICHMENT_VERSIONS = frozenset({ENRICHMENT_SCHEMA_VERSION})


def _load_ledger(path: Path, expected_bib_name: str, kind: str,
                 bib_path: Path):
    """(state, payload, reason): present / missing / malformed.

    `reason` is None when the ledger loads, and otherwise names WHICH check
    refused it. The state stays coarse because nothing branches on it, but an
    operator reading the report has to tell "regenerate this ledger" from
    "the bib changed after cleaning" from "this platform cannot read the bib
    back", and a bare "malformed" cannot.

    `bib_path` is REQUIRED, not defaulted: a caller that forgot it would
    silently demote every entry in the review, and a loud TypeError in
    development beats a quiet mass-demotion in production.

    Never raises on bad DATA. A programming error here may.
    """
    if not path.exists():
        return "missing", None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as e:
        return "malformed", None, f"unreadable: {type(e).__name__}"
    if not isinstance(data, dict):
        return "malformed", None, "not a JSON object"
    # TYPE first, then membership. `in` compares with `==`, and JSON `true`
    # and `1.0` both equal the int 1 -- so a ledger whose version is a bool
    # or a float used to read as a valid version-1 ledger. `type(v) is int`,
    # NOT isinstance: bool subclasses int, so isinstance admits `true`.
    # Each kind is pinned to the versions ITS OWN producer writes. A shared
    # accepted set let an enrichment ledger declare 2 or 3 -- versions its
    # writer has never emitted -- and be read under version-1 semantics,
    # which is accepting an attestation schema nothing implements.
    version = data.get("schema_version")
    accepted = (_CLEANING_VERSIONS if kind == "cleaning"
                else _ENRICHMENT_VERSIONS)
    if type(version) is not int or version not in accepted:
        return "malformed", None, f"schema_version {version!r} not in {sorted(accepted)}"
    if data.get("bib_file") != expected_bib_name:
        return "malformed", None, "bib_file names a different bib"
    # Binding by NAME (just above) cannot tell a current ledger from one a
    # failed unlink left behind. From schema 3 the ledger also carries a hash
    # of the bib it attests, so a survivor is unusable however it survived.
    # Rejection reuses "malformed" -- the same state the bib_file mismatch on
    # the line above already returns for the same reason -- so a caller needs
    # no new case and the entry demotes.
    #
    # The CLEANING ledger must declare the binding: producer and consumer
    # shipped together, so a v1/v2 cleaning ledger is either a pre-upgrade
    # survivor (the very stale shape this binding exists to refuse, and the
    # one it cannot see) or hand-written. Accepting it would leave a
    # downgrade path straight past the binding -- measured: a v2 ledger
    # bought EVIDENCE-EXISTENCE with no hash at all.
    #
    # The ENRICHMENT ledger is exempt, and the exemption is why this floor is
    # kind-scoped rather than version-scoped. It is written
    # BEFORE the cleaner rewrites the bib, so any hash it took would always be of a superseded text.
    # Scoping by kind also means a future enrichment-schema bump cannot
    # silently opt that ledger into a contract it can never satisfy.
    if kind == "cleaning":
        declared = data.get("bib_sha256")
        if not binding_holds(declared, bib_path):
            actual = bib_file_sha256(bib_path)
            if actual is None:
                return "malformed", None, "bib could not be read back as UTF-8"
            if declared is None:
                return "malformed", None, "no bib_sha256 (cleaner could not bind)"
            return "malformed", None, "bib_sha256 does not match the bib (stale)"
    entries = data.get("entries")
    if not isinstance(entries, dict):
        return "malformed", None, "entries is not an object"
    if kind == "cleaning":
        for v in entries.values():
            if not isinstance(v, dict) or v.get("verified_identifier") not in (
                    "doi", "publisher", None):
                return "malformed", None, "an entry has a bad verified_identifier"
    return "present", data, None


def _parseable_bib(path: Path) -> bool:
    from pybtex.database import parse_file
    from pybtex.scanner import PybtexError
    try:
        parse_file(str(path), bib_format="bibtex")
        return True
    except (PybtexError, OSError, UnicodeDecodeError):
        return False


def _keywords_has_evidence_web(keywords: str | None) -> bool:
    """True iff "evidence-web" appears as an EXACT comma-separated keyword
    token (casefolded), not merely as a substring -- a naive `in` check
    false-positives on a hypothetical keyword like
    "pre-EVIDENCE-WEB-candidate"."""
    return any(
        t.strip().casefold() == "evidence-web"
        for t in (keywords or "").split(",")
    )


_ABSTRACT_FIELD_RE = re.compile(r'\babstract\s*=', re.IGNORECASE)


def _heal_splice_is_well_formed(chunk: str) -> bool:
    """Defense-in-depth check run after a heal splice:
    the splice must have produced EXACTLY ONE `abstract =` field, AND the
    resulting single-entry chunk must be pybtex-parseable.

    Neither check alone suffices. A duplicate field -- the exact review
    finding 1 shape, a stale nested-brace field the locator couldn't bound
    left behind alongside a newly INSERTED one -- is not guaranteed to
    raise in pybtex, so the count is the guaranteed catch for that case.
    Conversely a restored value that itself contains an unbalanced brace
    produces a single (correctly-counted) but unparseable field, which
    only the pybtex check catches. Fail-closed: any exception from pybtex
    counts as NOT well-formed. (Accepted residual: a restored abstract
    whose prose happens to literally contain the substring "abstract ="
    would trip the count and spuriously drop a good heal -- fail-closed is
    the right default here.)
    """
    if len(_ABSTRACT_FIELD_RE.findall(chunk)) != 1:
        return False
    from pybtex.database import parse_string
    try:
        parse_string(chunk, bib_format="bibtex")
    except Exception:
        return False
    return True


def _heal_abstract(fields: dict, ledger_entry: dict, debug: bool = False,
                   ids: dict | None = None, id_only: bool = False):
    """Restore an attested abstract after a post-attestation mutation.

    A/B root cause 2 (2026-07-25, domain 5): a researcher re-emitted its
    bib after enrichment and mutated 7 attested abstracts. Re-fetch by the
    entry's identifiers; the gate is HASH EQUALITY with the ledger value,
    so which API returns the text is irrelevant to integrity. Hash-exact
    on purpose, unlike corroboration's typography fold: the heal WRITES the
    fetched text, which must hash to the ledger value. Accepted residual: a
    pre-filled abstract attested through the fold (straight quotes, the
    source curly) and then mutated cannot be healed and stays unattested.
    Returns the restored text or None. Never raises (fail-closed: no heal,
    entry proceeds unattested exactly as before this feature). The resolver
    stub below assumes resolve_abstract_for_entry reads only
    entry['fields'] (true today) -- if it ever reads key/raw, resolution
    degrades to a failed heal, never a crash.

    `id_only` (PL-70; the caller's `_id_only`: a DOI-less entry with a
    verified id, or whose abstract came by id): the heal fetches by `ids`
    alone, live and identity-checked (`eb.abstract_by_id_live`), and with
    no `ids` (the id route disabled) it does not heal. Never the title
    chain: the id route exists to avoid it.
    """
    if not isinstance(ledger_entry, dict):
        return None
    target = ledger_entry.get("abstract_sha256")
    source = (ledger_entry.get("abstract_source") or "").strip().lower()
    if not target or not source:
        return None
    entry = {"key": "", "fields": fields, "raw": ""}
    try:
        if id_only:
            if not ids:
                return None
            fetched = eb.abstract_by_id_live(
                fields, ids,
                os.environ.get("S2_API_KEY", ""),
                os.environ.get("OPENALEX_EMAIL", ""),
                os.environ.get("CORE_API_KEY", ""),
                debug,
            )
        elif source == "ndpr":
            fetched, _ = eb.resolve_ndpr_abstract(
                fields.get("title", ""), eb.get_ndpr_surname(entry), debug)
        else:
            fetched, _ = eb.resolve_abstract_for_entry(
                entry,
                os.environ.get("S2_API_KEY", ""),
                os.environ.get("OPENALEX_EMAIL", ""),
                os.environ.get("CORE_API_KEY", ""),
                debug,
            )
    except Exception:
        return None
    if fetched and se.abstract_hash(fetched) == target:
        return fetched
    return None


# Four corroboration outcomes this file owns, on top of the four
# enrich_bibliography.corroborate_abstract returns. None is evidence: like
# every non-corroborated outcome they leave the entry unattested.
#
# ABSTRACT_UNUSABLE: the live fetch CORROBORATED the text, but it fails
# `abstract_usability` -- a stub, a page scrape, an opening extract or word
# salad -- so it cannot support the tier. The bucket carries the rule's
# `reason`. The screen runs AFTER the fetch, not before: a fabricated text
# is often short, and screening first would report it `unusable` instead of
# `mismatch`, hiding the forgery signal. So `unusable` always means "the
# source really serves this text"; any other outcome keeps its own name.
#
# PROBE_UNAVAILABLE: `compute_tier` could never grant this claim, or the
# CLAIMED source cannot be asked at all in THIS environment -- decided
# before any request. The tradeoff is real and worth stating in the
# direction it actually runs: the corroborator accepts ANY source's matching
# text, so a DOI-bearing candidate whose claimed source is unaskable could
# still have been corroborated by a fallback, and pre-classifying gives that
# up. What it buys is the meaning of `source_empty` -- "a source was probed
# and authoritatively has no abstract", the reading the corroboration rate
# depends on -- which a fallback sweep launched from an unaskable claim would
# blur,
# since all three of corroborated / mismatch / source_empty are reachable
# that way. The give-up is small in honest runs: enrichment only writes
# `abstract_source = core` when a key was configured and `= s2` when a DOI
# resolved, so an unaskable claim means the environment or the entry changed
# after enrichment.
#
# PROBE_ERROR: an exception escaped the corroborator itself. Its probes are
# individually wrapped, but the shared client/limiter setup around them is
# not, and a plumbing failure there must not fail the whole barrier and
# take down the review -- same fail-closed-but-survivable treatment
# `_heal_abstract` gives its own fetch, for the same reason.
#
# CORROBORATION_DEADLINE: the pass ran out of budget or tripped its
# consecutive probe-error breaker before reaching this candidate, which was
# therefore never probed. (A dead SOURCE no longer stops the pass: see
# enrich_bibliography.SourceHealth.) PENDING, not disproven -- exactly like
# `transport_failed`: the barrier re-derives every attestation on every run,
# so a re-run restores the tier, and an outage can only lower tiers.
PROBE_UNAVAILABLE = "probe_unavailable"
ABSTRACT_UNUSABLE = "unusable"
PROBE_ERROR = "probe_error"
CORROBORATION_DEADLINE = "corroboration_deadline"

# The corroboration sweep's two bounds, mirroring venue_vetting's pair for
# the same reason it has them. The pipeline's detached worker runs the
# barrier with no Bash limit; on a call-bound host (the worker dies with its
# `next` call) --until bounds every pass instead (see UNTIL_TAIL_SECONDS).
# Its siblings are bounded at 600 s (resolve_context's article fetches) and
# 120 s (venue vetting). Corroboration is the one that scales with the
# number of ENTRIES, and a re-run does NOT restore what it skips (each run
# strands the same tail), hence the run-wide ceiling below.
#
# Both bounds are checked BEFORE a probe, so they bound the LOOP, not the
# pass: one in-flight `corroborate_abstract` call can still run past the
# deadline for as long as its own per-source timeouts and single retry
# allow (up to four sources). Worst-case wall time is therefore the
# deadline plus one full corroboration, not the deadline alone -- the same
# caveat venue_vetting states about REQUEST_TIMEOUT.
CORROBORATION_MAX_CONSECUTIVE_ERRORS = 3
# Used only when no run start is given (a standalone budget, as in tests);
# the barrier always passes one and uses the run-wide ceiling below.
CORROBORATION_PASS_DEADLINE_SECONDS = 180.0
# The barrier's pass runs until this long after the barrier STARTED (PL-31;
# raised from 300 s to 1,200 s by PL-55, since the detached worker runs the
# barrier with no Bash limit, and a call-bound host bounds it by --until),
# replacing the 180 s window above. The run clock also counts the work before
# the first probe (parsing, heals), which the old lazy clock did not, so a
# review with slow pre-work probes for less than 180 s; the 180 s window
# stranded a large review's last domains,
# and a re-run stranded the same tail. The probes are rate-bound (about 0.7
# candidates per second, Semantic Scholar's interval dominating), so a long
# pass is slow, not stuck: a 266-entry bib at 0.2 candidates per second, as
# measured in one slow run (2026-11-30), needs about 1,300 s, and the old
# 300 s ceiling cut 163 of its 266 candidates. The ceiling leaves venue
# vetting (its deadline plus one request timeout) and the full-text pass room
# before FULLTEXT_RUN_CEILING_SECONDS; a test pins that sum.
CORROBORATION_RUN_CEILING_SECONDS = 1200.0

# With --until (a call-bound host, PL-55: the worker dies with the Bash call
# that started it), every network pass also ends by a share of that time,
# and a pass cut short fails closed (a lower tier, never a partial result).
# The passes before the tail (article fetch, heals, corroboration) end
# UNTIL_TAIL_SECONDS before it. The tail passes then end, in their order, at
# their own shares: status/venue 120 s before (its in-flight request may take
# 30 s more), web existence 75 s before, full text 30 s before, leaving the
# writes 30 s before --until, which is itself 30 s before the call ends.
UNTIL_TAIL_SECONDS = 270.0
UNTIL_METADATA_SECONDS = 120.0
UNTIL_WEB_SECONDS = 75.0
UNTIL_FULLTEXT_SECONDS = 30.0
UNTIL_FETCH_SHARE = 0.4


def _until_monotonic(until: float | None) -> float | None:
    """--until (epoch seconds) on the monotonic clock the passes use."""
    if until is None:
        return None
    return time.monotonic() + (until - time.time())


def _before(stop: float | None, share: float) -> float | None:
    """The monotonic time a pass must end by under --until, or None."""
    return None if stop is None else stop - share


class _CorroborationBudget:
    """Wall-clock deadline + consecutive-error breaker for one barrier run.

    With `run_start` (the barrier always passes it), the window ends
    CORROBORATION_RUN_CEILING_SECONDS after the barrier started (PL-31): a
    hard stop that keeps the later passes inside the Bash limit, however
    late the first probe comes. Without it, the window is deadline_seconds
    from the first probe, and that clock starts LAZILY, on the first probe this pass is actually asked
    to allow, rather than at construction. State the bound exactly, because
    it is narrower than it looks: corroboration and the heal fetches share
    one per-entry loop, so the lazy start shields only the work that PRECEDES
    the first probe (heals over earlier entries, the parse and ledger reads).
    Every heal after that point runs inside the window and does count against
    the window, which can stop the pass on candidates a quiet run would have
    probed. That direction is fail-closed -- those candidates bucket
    `corroboration_deadline`, carry a lower tier, and are re-derived on the
    next run -- so it is accepted rather than fixed with a second clock.

    "Error" means `probe_error`: an exception escaped the corroborator's
    own plumbing, which no single source explains. A `transport_failed`
    candidate neither counts nor resets (PL-55): outages are per SOURCE and
    live in `self.sources`, the sweep's enrich_bibliography.SourceHealth,
    which stops a dead source's probes and leaves every other source
    asked. Counting them here too would let one dead source stop the pass
    for all, which is what cost wf-t2-run1 202 of 220 candidates. A
    corroboration, a mismatch or an authoritative empty is an ANSWER: it
    tells the barrier something true about the entry, so it resets the
    streak exactly as a successful lookup does in venue_vetting. Both
    bounds are sticky: once the pass stops probing it stays stopped, so the
    outcome cannot flip back and forth entry by entry within one run.

    A SKIPPED candidate is neither, and deliberately does not touch the
    streak (the same thing venue_vetting says about cache hits): the free
    bound and the environment pre-classification return before `record` is
    ever called, because the streak counts consecutive non-answers from the
    network, not "candidates since the last network success". Resetting on a
    skip would let a run of unprobeable claims hide a live outage.

    An unrecognized token neither counts nor resets, for the same reason
    `_corroboration_summary` keeps an `other` bucket: the outcome set is not
    trusted to stay fixed, and a token this class has never seen is no
    evidence either way about the network.
    """

    def __init__(self, deadline_seconds=None, max_consecutive_errors=None,
                 run_start=None, stop_at=None):
        # Read the module constants at CONSTRUCTION, not import, so a test
        # (or a future caller) can monkeypatch them.
        self.deadline_seconds = (CORROBORATION_PASS_DEADLINE_SECONDS
                                 if deadline_seconds is None
                                 else deadline_seconds)
        self.max_consecutive_errors = (CORROBORATION_MAX_CONSECUTIVE_ERRORS
                                       if max_consecutive_errors is None
                                       else max_consecutive_errors)
        self.run_start = run_start
        self.stop_at = stop_at      # --until's share for this pass (monotonic), or None
        self._deadline = None
        self.consecutive_errors = 0
        self.stopped = False
        self.sources = eb.SourceHealth()

    def allows_probe(self) -> bool:
        if self.stopped:
            return False
        if self._deadline is None:
            # With a run start, the window ends at the run-wide ceiling
            # (PL-31): later than the old 180 s for a large review, and a hard
            # stop for a late first probe, so the passes after this one still
            # fit the Bash limit. Read the constant at call time.
            if self.run_start is not None:
                self._deadline = self.run_start + CORROBORATION_RUN_CEILING_SECONDS
            else:
                self._deadline = time.monotonic() + self.deadline_seconds
            if self.stop_at is not None:
                self._deadline = min(self._deadline, self.stop_at)
            if time.monotonic() >= self._deadline:
                self.stopped = True
                return False
            return True
        if time.monotonic() >= self._deadline:
            self.stopped = True
            return False
        return True

    def deadline(self):
        """The window's end (time.monotonic), once a probe was allowed."""
        return self._deadline

    def record(self, outcome: str) -> None:
        if outcome == PROBE_ERROR:
            self.consecutive_errors += 1
            if self.consecutive_errors >= self.max_consecutive_errors:
                self.stopped = True
        elif outcome in (eb.CORROBORATED, eb.MISMATCH, eb.SOURCE_EMPTY,
                         eb.ID_NAMES_ANOTHER_WORK):
            self.consecutive_errors = 0


def _heal_bucket(source: str, outcome: str, reason: str | None = None) -> dict:
    """A heal-path corroboration bucket, in one place because it is written
    from four sites (restored, unhealed, unusable, and the output loop's
    correction when the splice is dropped) and they must not drift apart.

    `via: heal` marks the population: candidacy FAILED for these entries, so
    they are not part of the candidate rate -- their own
    fetch, hash-gated against the ledger, is what stands in for a probe.

    Both `source` and `claimed` carry the LEDGER's source, and neither is
    the resolver that answered: `_heal_abstract` discards that (integrity
    comes from the hash, not the messenger), so it is genuinely unrecorded
    rather than omitted here. `claimed` is the ledger's rather than the
    bib's for the same reason -- on an UNHEALED entry the bib's own
    `abstract_source` may say something else entirely, and it is the ledger
    record that this bucket is reporting on.
    """
    bucket = {"outcome": outcome, "source": source, "claimed": source,
              "via": "heal"}
    if reason is not None:
        bucket["reason"] = reason
    return bucket


def _claimed_source_unprobeable(fields: dict, claimed: str,
                                ids: dict | None = None) -> bool:
    """Can the claimed abstract source be asked about THIS entry, here?

    With `ids` (PL-70: a DOI-less entry's verified id; see `_id_route`)
    the only question is whether that id can be asked: the claim must be
    the id's source (enrichment writes exactly that), and a CORE id needs
    a key (`get_abstract.probe_by_id` sends no keyless request). Without
    `ids`, the shapes below.

    Every shape where the answer is a flat no, each read off
    `_probe_candidate`'s own preconditions rather than guessed at:

    * `core` with no API key -- resolution skips keyless CORE rather than
      burn futile unauthenticated attempts, so the probe
      returns "empty" without a request. Tested with the RAW truthiness of
      the environment value, deliberately not stripped: `_probe_candidate`
      gates on `if not core_api_key`, so a whitespace-only key is probed
      there and must be probed here too. Parity with the probe is the whole
      point of this predicate -- a check that disagrees with it in either
      direction is a bug, and the disagreement this avoids would demote an
      entry the probe would have answered for. The key is only HALF the
      precondition: `_probe_candidate` gates on `not (doi or title)` too,
      so a KEYED workspace still cannot ask CORE about an entry carrying
      neither identifier -- the same parity-with-the-probe reading, and
      near-unreachable for the same broken-upstream reason as the ndpr
      shape below. Read through `eb.get_doi` and the stripped title, the
      expressions the probe itself uses.
    * `s2` or `openalex` with no DOI -- a bib entry carries no Semantic
      Scholar or OpenAlex id, so the DOI is the only identifier either
      probe has (`_probe_candidate` gates both on `if not doi`). Read
      through `eb.get_doi`, the same extractor the corroborator uses, for
      that same parity reason: mislabeling a PROBEABLE entry unprobeable
      would demote an honest attestation, the one error direction that
      costs a tier. Both need a field the entry's own enrichment must have
      had (both resolvers are DOI-gated), i.e. a later deletion.
    * `ndpr` with no title or no author or editor surname -- NDPR
      resolution is a title search over review essays, accepted only when
      the review's header names the author or editor; `_probe_candidate`
      gates on the stripped title and `eb.get_ndpr_surname`, so the same
      expressions are used here (parity again). NOT the same
      zero-network shape as s2/openalex whenever a DOI survives: those
      probes gate on DOI, so a title-less ndpr claim with a DOI would
      still reach a full corroboration's DOI-gated s2/openalex fallbacks
      (and a keyed core) and could be corroborated through one of them.
      Pre-classifying it here forecloses that fallback path -- accepted
      for the same reason as the s2/openalex foreclosure below: the
      contract is "can the CLAIMED source be asked", not "is there any
      answer at all". Zero-network only when the entry also lacks a DOI
      and a CORE key, and near-unreachable regardless, since a title-less
      entry is broken upstream.

    Pre-classification forecloses the fallback probes a full corroboration
    would still run for these claims (e.g. core-by-title for a DOI-less s2
    claim when a CORE key is set) -- accepted: this predicate's contract
    is "can the CLAIMED source be asked", and streak integrity (a
    zero-network SOURCE_EMPTY resets the consecutive-transport streak,
    hiding a live outage) outweighs a rare fallback corroboration.
    """
    if ids is not None:
        return (claimed != ids.get("source")
                or (claimed == "core" and not os.environ.get("CORE_API_KEY", "")))
    if claimed == "core":
        return (not os.environ.get("CORE_API_KEY", "")
                or not (eb.get_doi({"fields": fields})
                        or (fields.get("title") or "").strip()))
    if claimed in ("s2", "openalex"):
        return not eb.get_doi({"fields": fields})
    if claimed == "ndpr":
        return (not (fields.get("title") or "").strip()
                or not eb.get_ndpr_surname({"fields": fields}))
    return False


# The cleaner's abstention for an entry whose DOI's record is another work.
DOI_NAMES_ANOTHER_TITLE = "doi_names_another_title"


def _corroboration_fields(fields: dict, att) -> dict:
    """The fields corroboration may use: without the DOI when the cleaner
    found that the DOI's record is another work (`DOI_NAMES_ANOTHER_TITLE`),
    so no abstract is attested by that DOI (s2 and openalex are then
    unprobeable; CORE goes by title)."""
    if att.cleaning_abstained == DOI_NAMES_ANOTHER_TITLE:
        return {k: v for k, v in fields.items() if k != "doi"}
    return fields


def _corroborate_candidate(fields: dict, budget: "_CorroborationBudget",
                           debug: bool = False, ids: dict | None = None,
                           id_only: bool = False) -> dict:
    """One candidate's corroboration bucket, as the report records it.

    Ledger equality only makes an entry a CANDIDATE: the ledger
    is agent-written, so the three-line forgery -- fabricate an abstract,
    write `abstract_source`, write the fabricated text's own sha256 --
    satisfies it by construction. The tier needs a live fetch that still
    serves the same text.

    `source` is who ANSWERED (integrity-irrelevant: the gate is hash
    equality, so any source's matching text is equally good evidence),
    `claimed` is what the bib said. Both are recorded on every bucket
    because their DIFFERENCE is what makes the corroboration rate readable --
    a mismatch off a source the entry never claimed reads very differently
    from one off the source it did. On a NON-corroborated outcome nobody
    answered, so `source` falls back to `claimed`: on those buckets it
    records the claim, not an answerer (attribution imprecision only -- no
    outcome is decided by it).

    Three gates run BEFORE any request, in cost order. The free bound comes
    first: a claim outside `se.ATTESTED_ABSTRACT_SOURCES` can never reach
    TIER_ABSTRACT whatever a fetch says (compute_tier requires membership),
    so probing it spends a fetch on a decision already made. Then the
    environment pre-classification, then the pass budget -- so an entry
    skipped for a reason of its own is labelled with that reason rather
    than with the budget's. The usability screen runs on a CORROBORATED
    answer only (see ABSTRACT_UNUSABLE for why not before the fetch).

    `id_only` (PL-70, `_id_only`): the entry is corroborated by its
    verified database id `ids` and nothing else -- with the id route
    disabled for it (`ids` None) it is PROBE_UNAVAILABLE with a `reason`,
    never a title search. The bucket then names the id (`by_id`).
    """
    claimed = (fields.get("abstract_source") or "").strip().lower()
    extra = {}
    if id_only:
        if ids is None:
            return {"outcome": PROBE_UNAVAILABLE, "source": claimed,
                    "claimed": claimed, "reason": "id route disabled"}
        extra = {"by_id": f"{ids['source']}:{ids['id']}"}
    if id_only and claimed in se.ATTESTED_ABSTRACT_SOURCES:
        if claimed != ids["source"]:
            return {"outcome": PROBE_UNAVAILABLE, "source": claimed, "claimed": claimed,
                    "reason": "claimed source is not the id's source", **extra}
        if claimed == "core" and not os.environ.get("CORE_API_KEY", ""):
            return {"outcome": PROBE_UNAVAILABLE, "source": claimed, "claimed": claimed,
                    "reason": "no CORE key for the id", **extra}
    if (claimed not in se.ATTESTED_ABSTRACT_SOURCES
            or _claimed_source_unprobeable(fields, claimed, ids if id_only else None)):
        return {"outcome": PROBE_UNAVAILABLE, "source": claimed,
                "claimed": claimed, **extra}
    if not budget.allows_probe():
        return {"outcome": CORROBORATION_DEADLINE, "source": claimed,
                "claimed": claimed, **extra}
    try:
        outcome, matched = eb.corroborate_abstract(
            fields,
            os.environ.get("S2_API_KEY", ""),
            os.environ.get("OPENALEX_EMAIL", ""),
            os.environ.get("CORE_API_KEY", ""),
            debug,
            health=budget.sources,
            stop_at=budget.deadline(),
            **({"ids": ids} if id_only else {}),
        )
    except Exception:
        budget.record(PROBE_ERROR)
        return {"outcome": PROBE_ERROR, "source": claimed, "claimed": claimed, **extra}
    budget.record(outcome)
    if outcome == eb.CORROBORATED:
        reason = au.unusable_reason(fields.get("abstract") or "", fields)
        if reason is not None:
            return {"outcome": ABSTRACT_UNUSABLE, "reason": reason,
                    "source": matched or claimed, "claimed": claimed, **extra}
    return {"outcome": outcome, "source": matched or claimed,
            "claimed": claimed, **extra}


def _id_route(review_dir: Path, domains: dict) -> tuple[dict, dict]:
    """The verified database ids the id route may use (PL-70), per domain:
    `({i: {citekey: {"source", "id"}}}, report)`.

    The expected ids are recomputed from Merge's `works.json`
    (`research_bib.expected_ids`, by the works' keys, which the bib step
    writes verbatim); domain i's sidecar (`research_bib.source_ids_rel`,
    read by `bib_build.read_source_ids`) must list a key with exactly that
    id for it to be used. A sidecar that disagrees on a key (stale: written
    under another works.json), a key works.json has no single id for (two
    works fold to it), an unreadable or malformed works.json or sidecar:
    the id route is off for those keys, and `report` says why. Never
    raises. Neither file present (a review before PL-70) gives no ids and
    a quiet report: today's checks, nothing degraded. Any other failure
    (a bug, a shape nothing here expects) is logged and gives no ids."""
    try:
        return _id_route_inner(review_dir, domains)
    except Exception as e:  # noqa: BLE001 - the id route never fails the barrier
        return ({i: {} for i in domains},
                {"works": f"error: {type(e).__name__}: {e}"})


def _id_route_inner(review_dir: Path, domains: dict) -> tuple[dict, dict]:
    """`_id_route`'s body, unguarded."""
    ids: dict = {i: {} for i in domains}
    report: dict = {"works": "missing"}
    try:
        import bib_build
        import research_bib as rbib
        from research_merge import WORKS_REL
    except Exception as e:  # noqa: BLE001 - an import that fails is no id route
        report["works"] = f"unavailable: {type(e).__name__}"
        return ids, report
    expected = None
    works_path = review_dir / WORKS_REL
    if works_path.exists():
        try:
            expected = rbib.expected_ids(json.loads(works_path.read_text(encoding="utf-8")))
            report["works"] = "ok"
        except (OSError, UnicodeDecodeError, ValueError) as e:
            report["works"] = f"malformed: {type(e).__name__}"
    for i, d in domains.items():
        dom: dict = {"sidecar": "missing", "ids": 0, "disabled": {}}
        path = review_dir / rbib.source_ids_rel(i)
        side = {}
        if path.exists():
            try:
                side = bib_build.read_source_ids(path)
                dom["sidecar"] = "present"
            except ValueError as e:
                dom["sidecar"] = "malformed"
                dom["reason"] = str(e)
        for key, rec in sorted(side.items()):
            if expected is None:
                dom["disabled"][key] = "works.json is missing or unreadable"
            elif key not in expected:
                dom["disabled"][key] = "works.json has no single id for this key"
            elif expected[key] != rec:
                dom["disabled"][key] = "the sidecar disagrees with works.json"
            else:
                ids[i][key] = rec
        dom["ids"] = len(ids[i])
        report[d["bib_name"]] = dom
    return ids, report


def _id_only(fields: dict, ledger_entry, ids: dict | None) -> bool:
    """Is this entry checked by its verified id and nothing else? Yes when
    it has no DOI of its own (`eb.get_doi`, enrichment's `source_id_for`
    rule) and either the id route offers it an id or its abstract came by
    id (the enrichment ledger's `id_lookup`). The ledger only ever narrows
    the routes here, never supplies the id."""
    if eb.get_doi({"fields": fields}):
        return False
    return ids is not None or (isinstance(ledger_entry, dict)
                               and isinstance(ledger_entry.get("id_lookup"), dict))


def _corroboration_summary(report: dict) -> dict:
    """Operator-facing counts over the corroboration buckets.

    Heal-path buckets (`via: heal`) are excluded: they are a different
    population (candidacy FAILED there) already summarized by
    `report["healed"]`, and folding them in would inflate the corroborated
    count the corroboration rate reads. `candidates` is the sum of the rest
    by
    construction, and `other` exists so a token added later cannot go
    silently uncounted -- the key set is fixed either way, since a consumer
    must not have to guess which keys a given run will print.
    """
    counts = {k: 0 for k in (eb.CORROBORATED, eb.MISMATCH, eb.SOURCE_EMPTY,
                             eb.TRANSPORT_FAILED, eb.ID_NAMES_ANOTHER_WORK,
                             PROBE_UNAVAILABLE,
                             ABSTRACT_UNUSABLE, PROBE_ERROR,
                             CORROBORATION_DEADLINE)}
    counts["other"] = 0
    total = 0
    for per_bib in (report.get("abstract_corroboration") or {}).values():
        for bucket in (per_bib or {}).values():
            if not isinstance(bucket, dict) or bucket.get("via") == "heal":
                continue
            total += 1
            outcome = bucket.get("outcome")
            counts["other" if outcome not in counts else outcome] += 1
    return {"candidates": total, **counts}


_DERIVED_FIELDS = frozenset({"venue_status", "year_suffix", "urldate",
                             "archiveurl", "same_work_group", "fulltext_file",
                             "status_notice"})


def _strip_derived_fields(entry_text: str) -> str:
    """Remove every pre-existing derived field.

    The barrier OWNS all seven (venue_status, year_suffix, urldate,
    archiveurl, same_work_group, fulltext_file and status_notice): each is
    re-derived from scratch on every run -- venue_status from OpenAlex,
    year_suffix from the current union of every domain bibliography, urldate
    from the capture's retrieved_at, archiveurl from the archive lookup,
    same_work_group from the current union's title/surname grouping,
    fulltext_file from this run's full-text pass and status_notice from
    CrossRef -- so a value already in the file is
    either stale or hand-written, and both must go before this run decides.
    Without this, a flag or letter survives a later run that had no API key,
    or whose domain set changed -- a false discredit or a wrong letter that
    no later pass can clear.

    Located structurally (bib_fields.iter_fields), so the field is found in
    any delimiter (braced at any depth, quoted, bare) and any position (on
    the header line, mid-line after another field, trailing). The regex this
    replaced reached only a one-level braced or quoted value that OPENED its
    line, and could not be widened because a looser anchor could begin a
    match INSIDE an abstract; a structural locator cannot, which is what made
    the three documented residuals closable. The residual-neutralisation
    pass downstream (see the year_suffix splice) remains as a guard against a
    future change that separates the strip from the parse -- NOT as a
    backstop for the scanner, since its detection reads through the same
    scanner and would miss whatever this strip missed.
    """
    for f in reversed([f for f in bib_fields.iter_fields(entry_text)
                       if f.name.lower() in _DERIVED_FIELDS]):
        entry_text = bib_fields.remove_field(entry_text, f)
    return entry_text


# What the barrier writes OVER a `year_suffix` value it did not derive and
# `_strip_derived_fields` could not reach. Deliberately NON-EMPTY: both merge
# policies that carry the field through the Build and Check stages (dedupe_bib.merge_entries and
# generate_bibliography._carry_year_suffix) read an empty value as "winner
# missing" and COPY A LOSER'S LETTER BACK UP into it, which would silently
# undo the neutralisation in files this barrier no longer controls. A
# non-empty token lands in their "both non-empty and unequal" branch instead:
# the winner's value is preserved and the disagreement is announced. Every
# downstream reader of the field requires a single ASCII a-z letter
# (generate_bibliography._entry_suffix, check_evidence's same guard), so this
# reads as "no letter" to all of them while staying self-documenting in a
# delivered .bib.
SUFFIX_UNTRUSTED = "unassigned"

_SUFFIX_FIELD_RE = re.compile(r"\byear_suffix\s*=", re.IGNORECASE)


_VENUE_FIELD_RE = re.compile(r"\bvenue_status\s*=", re.IGNORECASE)

# The web gate's two derived fields take the same splice verification as
# venue_status/year_suffix (2026-08-16, from the service's whole-branch
# review of the web-evidence intake): _strip_derived_fields only reaches a
# field
# that OPENS its line, so a compact hand-written urldate/archiveurl survives
# the strip and the very next splice inserts a DUPLICATE field pybtex
# rejects — losing an access date is survivable; an unparseable bib is not.
_URLDATE_FIELD_RE = re.compile(r"\burldate\s*=", re.IGNORECASE)
_ARCHIVEURL_FIELD_RE = re.compile(r"\barchiveurl\s*=", re.IGNORECASE)

# same_work_group is spliced with the same verified-took pattern as
# venue_status; a compact pre-existing value survives the strip and is
# accepted exactly like venue_status's documented residual. Unanchored on
# purpose, mirroring _VENUE_FIELD_RE's shape: _derived_field_took's
# pre/post-count logic is what handles a prose-literal false match, so do not
# "fix" this with a line anchor.
_SAME_WORK_FIELD_RE = re.compile(r"\bsame_work_group\s*=", re.IGNORECASE)

# fulltext_file: the same verified-took splice (a presence COUNTER, which
# _derived_field_took pairs with a field parse; not a field locator).
_FULLTEXT_FIELD_RE = re.compile(r"\bfulltext_file\s*=", re.IGNORECASE)

# status_notice: the same verified-took splice (a presence COUNTER).
_STATUS_NOTICE_FIELD_RE = re.compile(r"\bstatus_notice\s*=", re.IGNORECASE)


def _derived_field_took(chunk: str, pre_splice: str, field: str, intended: str,
                        field_re: re.Pattern) -> bool:
    """Did a derived-field splice actually land, and is the result still a bib
    the real parser accepts? The shared core behind both derived fields.

    Three conditions, and each has its own failure it exists to catch:

    1. **The text changed.** `_stamp_optional_field` swallows any exception
       from `add_field_to_entry` and returns the text UNCHANGED -- deliberately,
       so an optional pass can never fail the barrier. But an unchanged chunk
       still parses and still holds exactly one field, so the other two checks
       alone say True and the caller reports a stamp that is not on disk.
    2. **The field now carries THIS run's value**, by a field PARSE rather than
       a substring test -- an abstract containing the literal text
       `venue_status = {low-visibility}` must not be mistaken for the field.
    3. **Exactly one instance, and pybtex accepts the chunk.** Both the strip
       and `add_field_to_entry` now locate fields structurally, so the shape
       that used to produce a duplicate (`@article{k,venue_status={x},`, no
       whitespace before the name, unreachable by the old regex strip and
       the old `(\\s+)<field>\\s*=` locator alike) is stripped and, if
       re-added, replaced in place. The check stays as the gate's own proof:
       a duplicate field makes pybtex raise `DuplicateField`, which would
       hand dedupe_bib an unparseable bibliography and take down the Build
       stage and everything after it. Losing a flag is survivable; emitting a bib the real parser
       rejects is not.
    """
    if chunk is pre_splice:
        return False
    if se.parse_entry_fields(chunk).get(field) != intended:
        return False
    if len(field_re.findall(chunk)) != 1:
        return False
    from pybtex.database import parse_string
    try:
        parse_string(chunk, bib_format="bibtex")
    except Exception:
        return False
    return True


def _splice_took(chunk: str, pre_splice: str, intended: str) -> bool:
    """Did the splice actually replace the stale value, AND stay well-formed?

    Both halves are required, and the first was missing until an external
    review found it (2026-08-06).
    `_stamp_optional_field` swallows any exception from `add_field_to_entry`
    and returns the text UNCHANGED -- deliberately, so an optional pass can
    never fail the barrier. But an unchanged chunk still holds exactly one
    `year_suffix =` and still parses, so the well-formedness check alone says
    True and the caller reports the entry as `residual_neutralized`. Nothing
    was neutralized: the stale letter survives into the delivered bib while
    the report claims it was cleaned.

    That is the "never silently" policy violated on the error path, and it is
    a live drop hazard downstream -- two surviving stale letters read as a
    structurally complete group in the Check stage, so `fully_lettered` is true and a
    prose `Johnson (2024a)` drops the other work, with the barrier having
    reported the hazard as fixed.

    So: confirm the field now actually carries the value this run intended,
    by a FIELD PARSE rather than a substring test (the same reason detection
    upstream parses rather than scans -- an abstract containing the literal
    text `year_suffix = {a}` must not be mistaken for the field).

    Only ever called when a residual was detected, i.e. only when a duplicate
    is possible: with no pre-existing field the splice always inserts exactly
    one, so an unconditional pybtex parse per lettered entry would buy nothing.
    """
    return _derived_field_took(chunk, pre_splice, "year_suffix", intended,
                               _SUFFIX_FIELD_RE)


def _venue_splice_took(chunk: str, pre_splice: str, status: str) -> bool:
    """The same question for `venue_status`, which had no answer at all until
    2026-08-11.

    The `year_suffix` half of this bug was fixed on 2026-08-06 (`78dd470`);
    this half was recorded and left open. It is the milder of the two -- a lost
    `venue_status` costs a caveat rather than dropping a cited work -- but it
    was a SILENT loss, which the gate-failure policy forbids in either
    direction, and condition 3 of `_derived_field_took` makes a duplicate
    field reachable here too.
    """
    return _derived_field_took(chunk, pre_splice, vv.VENUE_STATUS_FIELD, status,
                               _VENUE_FIELD_RE)


def _same_work_groups(parsed: dict) -> tuple[dict, list]:
    """Advisory same-work grouping across ALL domains of one review:
    entries sharing (title_key, first-author surname fold) with >=2
    distinct years. This is NOT dedup identity -- year stays part of
    dedup's key, and this pass exists precisely because a coherent
    reprint year defeats that key by design (the Reiman defect). DOIs are
    deliberately ignored: a reprint carries its own DOI, and the
    annotation is an advisory to the writer, not a merge.

    Reads the POST-STRIP chunks in `parsed`, which is what makes a
    hand-written same_work_group unable to influence this run's grouping --
    keep the call downstream of the strip if it ever moves.

    SEMANTICS ARE BARRIER-TIME: the stamped field snapshots the grouping
    as of the Evidence stage, which is when its audience (the synthesis writer,
    reading the pre-dedup domain bibs) consumes it. In the DELIVERED bib
    a member key may later be merged away by the Build stage's DOI pass; the
    delivered field is audit data about what the barrier saw, and the
    live Check-stage channel (generate_bibliography's [SAME-WORK] advisory)
    recomputes from the final entries instead of trusting this field.

    Returns ((domain_index, key) -> comma-joined sorted member keys,
    report group list).
    """
    groups: dict[tuple, list] = {}
    for i, chunks in parsed.items():
        for chunk in chunks:
            header = se.entry_header(chunk)
            if not header:
                continue
            _etype, key = header
            fields = se.parse_entry_fields(chunk)
            gkey = same_work_key(fields.get("title") or "",
                                 ys.first_surname_raw(fields))
            year = same_work_year(fields.get("year"))
            if gkey is None or not year:
                continue
            groups.setdefault(gkey, []).append((i, key, year))
    value_map: dict = {}
    report_groups: list = []
    for (nt, ns), members in sorted(groups.items()):
        years = {y for _i, _k, y in members}
        if len(members) < 2 or len(years) < 2:
            continue
        distinct_keys = sorted({k for _i, k, _y in members})
        joined = ", ".join(distinct_keys)
        # STAMP GATE, two conditions:
        # (1) >=2 distinct keys -- two domains routinely hold the SAME
        #     citekey for one overlapping paper; with divergent years that
        #     is a year-consistency problem, not a reprint pair, and a
        #     self-referential `same_work_group = {key}` would only
        #     confuse the writer.
        # (2) every key internally year-consistent -- if one citekey
        #     carries TWO comparison years (A/1984 and A/2017), the writer
        #     cannot even tell the two A records apart by key, so a stamp
        #     would certify confusion rather than resolve it. Such a group
        #     is reported with key_year_conflict and left unstamped.
        years_by_key: dict[str, set] = {}
        for _i, k, y in members:
            years_by_key.setdefault(k, set()).add(y)
        conflicted = sorted(k for k, ys_ in years_by_key.items()
                            if len(ys_) > 1)
        if len(distinct_keys) >= 2 and not conflicted:
            for i, key, _y in members:
                value_map[(i, key)] = joined
        report_groups.append({
            "title_key": nt,
            "surname_key": ns,
            "key_year_conflict": conflicted,
            "members": [{"domain": i, "key": k, "year": y}
                        for i, k, y in members],
        })
    return value_map, report_groups


def _stamp_optional_field(entry_text: str, field: str, value: str) -> str:
    """Add an OPTIONAL engine-derived field, or return the text unchanged.

    Optional passes (venue_status) must not be able to fail the
    barrier, and that has to include their own splice, not just their network
    calls -- a regression here would otherwise turn a reviewable run into
    status "failed". Losing the field costs a caveat; losing the run costs the
    review.
    """
    try:
        return add_field_to_entry(entry_text, field, value)
    except Exception:
        return entry_text


def _att_blob(att: se.EntryAttestation, enrich_entry, context_value,
              web_url: str | None = None, fulltext: dict | None = None):
    """The attestation as the report records it -- and therefore as
    dedupe_bib.py rebuilds it when it re-stamps merged entries.

    `web_url` is the VALUE BINDING for the web gate, and it is why the flag
    cannot be persisted as a bare boolean: dedupe's rule is that one
    contributor's boolean must never authorize another contributor's field
    value, so the re-stamp has to be able to confirm the merged entry still
    carries the same URL this gate passed for.

    `fulltext` (this entry's full-text plan, only when the tier landed) is
    the same kind of binding for EVIDENCE-FULLTEXT: the slug the field must
    name, the text's hash, and the entry's identity as verified
    (`fulltext.entry_identity`), which dedupe and check_quotes.py compare
    with `fulltext.identity_matches`.
    """
    fulltext = fulltext if att.fulltext_verified else None
    return {
        "abstract_attested": att.abstract_attested,
        "abstract_source": (enrich_entry or {}).get("abstract_source"),
        "abstract_sha256": (enrich_entry or {}).get("abstract_sha256"),
        "context_written": att.context_written,
        "context_field": None if context_value is None else context_value[0],
        "context_sha256": None if context_value is None else se.abstract_hash(context_value[1]),
        "api_matched": att.api_matched,
        "verified_identifier": att.verified_identifier,
        "verified_identifier_value": att.verified_identifier_value,
        "breaker_tripped": att.breaker_tripped,
        "cleaning_abstained": att.cleaning_abstained,
        "web_gate_passed": att.web_gate_passed,
        "web_url": web_url,
        "fulltext_verified": att.fulltext_verified,
        "fulltext_slug": fulltext["slug"] if fulltext else None,
        "fulltext_text_sha256": fulltext["text_sha256"] if fulltext else None,
        "fulltext_identity": fulltext["identity"] if fulltext else None,
    }


# The full-text pass's time bound. Read at CALL time so a test can patch them.
# The pass gets at most FULLTEXT_PASS_SECONDS, and never past
# FULLTEXT_RUN_CEILING_SECONDS since the run started, nor past --until's
# share (UNTIL_FULLTEXT_SECONDS). The bound covers the WHOLE pass
# (indexing, binding, extraction, per-entry checks; see _fulltext_pass);
# what it cuts off lands in the `deadline` bucket, and, like corroboration's
# deadline, a re-run restores it.
FULLTEXT_PASS_SECONDS = 60.0
FULLTEXT_RUN_CEILING_SECONDS = 1440.0


def _empty_fulltext_report(status: str = "complete") -> dict:
    """The report section's full key set, shared by the complete and error
    paths so a consumer never has to guess which keys a run printed."""
    return {"status": status, "stamped": {}, "rejected": {}, "deadline": [],
            "unbound_records": [], "pass_seconds": 0.0}


def _fulltext_pass(review_dir: Path, domains: dict, parsed: dict, atts: dict,
                   run_start: float, stop_at: float | None = None):
    """EVIDENCE-FULLTEXT planning. Reads the
    store, writes nothing. Returns (plan, texts, report):

    plan: (i, key) -> {"slug", "text_sha256", "identity"} for every entry
      that passed; texts: slug -> (rendered text, PageMap | None).

    Binding is across all domains. A DOI record binds an entry whose CURRENT
    `doi` field, normalized, equals the cleaning ledger's verified DOI
    (api_matched, breaker not tripped) and the record's DOI. A no-DOI record
    binds an entry with no verified DOI whose same_work_key and
    same_work_year equal the record's (raw values, as acquisition writes
    them). An entry bound to more than one valid record gets nothing
    (`ambiguous_records`). Each bound record is read once (its bytes
    re-hashed against the sidecar, closing the gap after validate_record)
    and extracted once; `identity_ok` then runs per ENTRY against the
    entry's own fields, and `confirm_pages` per entry against its `pages`.
    Entries sharing a slug whose page maps differ all get the map None (no
    `[[page N]]` markers). A per-record failure withholds that record only.

    Reasons in `rejected`: the index
    reasons from `fulltext.validate_record` (bad_slug, sidecar_unreadable,
    pdf_missing, pdf_hash_mismatch -- the last two also at read time),
    `extract_failed:<why>` (`:error` for an unexpected exception),
    `identity_failed`, `ambiguous_records`, `no_work_key` (an entry with no
    title or no first-author/editor surname: `identity_ok` could pass it on
    the DOI alone, but `fulltext.identity_matches` -- dedupe and
    check_quotes.py -- can never re-verify it, so the stamp would always be
    revoked downstream with a misleading reason), and, from the stamping
    loop, `splice_failed`.

    The DEADLINE bounds the whole pass -- indexing, binding, extraction and
    the per-entry checks -- each loop checking before its next unit of work.
    Whatever it stops short of lands in `deadline` as SLUGS: stems not yet
    indexed; every valid record when binding was cut short (a partial
    binding could miss an ambiguity or a differing page map); records not
    yet extracted; and a slug any of whose bound entries was not checked
    (its passed siblings are withheld too, for the same page-map reason).
    `unbound_records` names, from the sidecar identity, each valid record no
    entry bound to (only when binding completed), so a requested work whose
    record failed to bind -- e.g. its year changed -- is nameable.
    """
    pass_start = time.monotonic()
    report = _empty_fulltext_report()
    rejected = report["rejected"]
    budget = min(FULLTEXT_PASS_SECONDS,
                 FULLTEXT_RUN_CEILING_SECONDS - (pass_start - run_start))
    if stop_at is not None:          # --until's share (PL-55)
        budget = min(budget, stop_at - pass_start)
    deadline = pass_start + budget
    deadline_slugs: set = set()

    def out_of_time():
        return time.monotonic() >= deadline

    def reject(reason, item):
        rejected.setdefault(reason, []).append(item)

    if ft is None:
        raise RuntimeError("fulltext library unavailable")
    store = review_dir / ft.STORE_REL
    stems = set()
    if store.is_dir():
        for p in store.iterdir():
            if p.suffix in (".json", ".pdf") and p.is_file():
                stems.add(p.name[: -len(p.suffix)])
    records = {}
    for stem in sorted(stems):
        if out_of_time():
            deadline_slugs.add(stem)
            continue
        rec = ft.validate_record(store, stem)
        if isinstance(rec, str):
            reject(rec, stem)
        else:
            records[stem] = rec

    # The record side of each binding rule.
    doi_records: dict = {}      # normalized DOI -> [slug]
    title_records: dict = {}    # (work_key tuple, year) -> [slug]
    for slug, rec in records.items():
        ident = rec.identity
        doi = se.normalize_doi(ident.get("doi") or "")
        if doi:
            doi_records.setdefault(doi, []).append(slug)
            continue
        wk = same_work_key(ident.get("title") or "", ident.get("surname") or "")
        year = same_work_year(ident.get("year"))
        if wk is not None and year:
            title_records.setdefault((wk, year), []).append(slug)

    bound: dict = {}      # (i, key) -> (slug, verified doi or None, fields, qual)
    candidates_of = set()
    binding_complete = True
    for i, d in domains.items():
        for chunk in parsed[i]:
            if out_of_time():
                binding_complete = False
                break
            header = se.entry_header(chunk)
            if not header:
                continue
            key = header[1]
            qual = f"{d['bib_name']}:{key}"
            fields = se.parse_entry_fields(chunk)
            att = atts[i].get(key) or se.EntryAttestation()
            field_doi = se.normalize_doi(fields.get("doi") or "")
            verified_doi = (field_doi if (
                att.api_matched and not att.breaker_tripped
                and att.verified_identifier == "doi"
                and att.verified_identifier_value
                and field_doi and field_doi == att.verified_identifier_value)
                else None)
            if verified_doi:
                hits = list(doi_records.get(verified_doi, []))
            else:
                ident = ft.entry_identity(fields)
                wk = tuple(ident["work_key"]) if ident["work_key"] else None
                hits = (list(title_records.get((wk, ident["year"]), []))
                        if wk is not None and ident["year"] else [])
            candidates_of.update(hits)
            if len(hits) > 1:
                reject("ambiguous_records", qual)
            elif hits:
                bound[(i, key)] = (hits[0], verified_doi, fields, qual)
        if not binding_complete:
            break
    if binding_complete:
        report["unbound_records"] = [
            {"slug": slug,
             "title": records[slug].identity.get("title"),
             "surname": records[slug].identity.get("surname"),
             "year": records[slug].identity.get("year"),
             "doi": records[slug].identity.get("doi")}
            for slug in sorted(set(records) - candidates_of)]
    else:
        deadline_slugs.update(records)
        bound = {}
    used_slugs = {b[0] for b in bound.values()}

    # Per bound record: read, re-hash, extract -- once per slug, in slug order.
    pages_of: dict = {}
    for slug in sorted(used_slugs):
        if out_of_time():
            deadline_slugs.add(slug)
            continue
        rec = records[slug]
        try:
            data = rec.pdf_path.read_bytes()
            if hashlib.sha256(data).hexdigest() != rec.pdf_sha256:
                reject("pdf_hash_mismatch", slug)
                continue
            pages_of[slug] = ft.extract_pages(data)
        except ft.FulltextError as exc:
            reject(f"extract_failed:{exc.reason}", slug)
        except OSError:
            reject("pdf_missing", slug)
        except Exception:
            reject("extract_failed:error", slug)

    # Per bound entry: the identity check against the ENTRY, then its pages.
    passed: dict = {}     # (i, key) -> (slug, PageMap | None, identity)
    for ik in sorted(bound):
        slug, verified_doi, fields, qual = bound[ik]
        if slug not in pages_of:
            continue
        if out_of_time():
            deadline_slugs.add(slug)
            continue
        pages = pages_of[slug]
        if ft.entry_identity(fields)["work_key"] is None:
            # See `no_work_key` in the docstring.
            reject("no_work_key", qual)
            continue
        try:
            ok, _why = ft.identity_ok(pages, {
                "doi": verified_doi,
                "title": fields.get("title") or "",
                "surname": first_author_surname(fields.get("author") or "",
                                                fields.get("editor") or ""),
                "year": fields.get("year") or ""})
            if not ok:
                reject("identity_failed", qual)
                continue
            page_map = ft.confirm_pages(pages, fields.get("pages"))
            passed[ik] = (slug, page_map, ft.entry_identity(fields))
        except Exception:
            reject("extract_failed:error", qual)
    # A slug with an entry the deadline cut off stamps none of its entries:
    # its page-map decision would rest on a partial set.
    passed = {ik: v for ik, v in passed.items() if v[0] not in deadline_slugs}
    report["deadline"] = sorted(deadline_slugs)

    maps_by_slug: dict = {}
    for slug, page_map, _ident in passed.values():
        maps_by_slug.setdefault(slug, []).append(page_map)
    texts: dict = {}
    for slug, maps in maps_by_slug.items():
        page_map = maps[0] if all(m == maps[0] for m in maps) else None
        try:
            texts[slug] = (ft.render_text(pages_of[slug], page_map), page_map)
        except Exception:
            reject("extract_failed:error", slug)
    plan = {}
    for ik, (slug, _m, ident) in passed.items():
        if slug in texts:
            plan[ik] = {"slug": slug,
                        "text_sha256": ft.text_sha256(texts[slug][0]),
                        "identity": ident}
    report["pass_seconds"] = round(time.monotonic() - pass_start, 3)
    return plan, texts, report


def _status_pass(domains, parsed, atts, context_values, healed, deadline):
    """The CrossRef status lookup over every entry: ((i, key) -> field
    value, report). Gated on the tier known HERE, before the web and
    full-text passes (they run after the metadata phase, which the PL-31
    budget order fixes): an entry only those passes promote counts as
    not_requested:evidence-none. Never raises: an optional pass."""
    if sn is None:
        return {}, {"status": "skipped", "reason": "status_notice module unavailable",
                    "entries": {}, "stamped": {}}
    labels = {}
    try:
        entries = {}
        for i, d in domains.items():
            for chunk in parsed[i]:
                header = se.entry_header(chunk)
                if not header:
                    continue
                etype, key = header
                fields = dict(se.parse_entry_fields(chunk))
                cv = context_values.get((i, key))
                if cv:
                    fields[cv[0]] = cv[1]
                h = healed.get((i, key))
                if h:
                    fields["abstract"], fields["abstract_source"] = h
                att = atts[i].get(key) or se.EntryAttestation()
                label = f"{d['bib_name']}:{key}"
                labels[label] = (i, key)
                entries[label] = {
                    "fields": fields, "entry_type": etype,
                    "evidence_none": se.compute_tier(etype, fields, att) == se.TIER_NONE}
        values, report = sn.lookup_status(entries, deadline)
        # Round-trip for the same reason venue vetting does: a stray value
        # must demote to the error path here, not escape execute()'s dump.
        report = json.loads(json.dumps(report))
        return {labels[k]: v for k, v in values.items() if k in labels}, report
    except Exception as exc:
        report = sn.empty_report()
        report["status"] = "partial"
        report["reason"] = f"status pass failed: {type(exc).__name__}"
        return {}, report


def _status_summary(rep) -> dict:
    rep = rep if isinstance(rep, dict) else {}
    out = {"status": rep.get("status", "not-run")}
    if rep.get("reason"):
        out["reason"] = rep["reason"]
    out["stamped"] = rep.get("stamped") or {}
    for k in ("looked_up", "not_found", "identity_mismatch", "errors", "deadline",
              "malformed", "splice_failed", "arxiv_skipped", "reverse_unchecked",
              "unresolved", "late_promotion", "identity_unverifiable", "dropped_demoted",
              "notice_rescinded", "notice_unverified", "preprint_arxiv"):
        out[k] = rep.get(k, 0)
    if rep.get("note"):
        out["note"] = rep["note"]
    out["unmapped_types"] = rep.get("unmapped_types") or {}
    out["ignored_types"] = rep.get("ignored_types") or {}
    out["sources"] = rep.get("sources") or {}
    # Only the entries that need a look; the full map is in the report.
    out["entries"] = {k: v for k, v in (rep.get("entries") or {}).items()
                      if v not in ("stamped", "checked_none")
                      and not v.startswith(("not_requested:no-doi",
                                            "not_requested:evidence-none"))}
    return out


def run_barrier(review_dir: Path, n_domains: int, debug: bool = False,
                until: float | None = None):
    """Pure planning pass: returns (report, outputs, text_outputs) with NO
    file mutation, on every path.

    outputs: {bib_path: final_stamped_content} -- only parseable, present
    domains appear in it. text_outputs: {slug: (rendered text, page map)}
    for every full text at least one entry was stamped EVIDENCE-FULLTEXT
    from; empty when the run failed.
    """
    run_start = time.monotonic()
    stop = _until_monotonic(until)
    ijson = review_dir / "intermediate_files" / "json"
    report = {
        # 2 (was 1): the abstract attestation in this report is
        # corroboration-gated. The Build stage's re-stamp keys on this
        # version -- a version-1 report predates the gate, so its
        # `abstract_attested` flags carry only ledger-equality vintage and
        # must not be trusted to re-grant EVIDENCE-ABSTRACT there.
        "schema_version": 2, "status": "complete", "domains": {},
        "articles": {"fetched": [], "failed": []}, "acquisition": {},
        "attestations": {}, "stamps": {},
        "demoted_would_be_existence_v4": [],
        # Entries whose cleaner abstention attests existence -- the refusal
        # must stay visible however the tier lands.
        "cleaning_abstained": [],
        "healed": {},
        # One bucket per CANDIDATE (ledger equality held) plus one
        # per heal, recording what a live fetch said. Every entry that
        # reaches EVIDENCE-ABSTRACT has a `corroborated` bucket here; every
        # other outcome is a visible, re-derivable demotion.
        "abstract_corroboration": {},
        # PL-70: which DOI-less entries may be checked by their verified
        # database id, and why any listed id is not used (`_id_route`).
        "id_route": {},
    }
    degraded = False
    degraded_by = []   # why, in the run summary (a bare "degraded" hid it)
    domains = {}
    slug_paths = []
    for i in range(1, n_domains + 1):
        bib_name = f"literature-domain-{i}.bib"
        bib = review_dir / bib_name
        c_state, c_data, c_why = _load_ledger(
            ijson / f"cleaning_ledger-literature-domain-{i}.json", bib_name,
            "cleaning", bib)
        e_state, e_data, e_why = _load_ledger(
            ijson / f"enrichment_ledger-literature-domain-{i}.json", bib_name,
            "enrichment", bib)
        slug_paths.append(ijson / f"encyclopedia_entries-domain-{i}.json")
        if not bib.exists():
            b_state = "missing"
        elif not _parseable_bib(bib):
            b_state = "malformed"  # excluded from outputs -- never corrupt it
        else:
            b_state = "present"
        report["domains"][str(i)] = {
            "bib": b_state, "cleaning_ledger": c_state, "enrichment_ledger": e_state,
        }
        # WHY a ledger was refused, for the reader of the report: a bare `malformed`
        # cannot say whether to regenerate the ledger, look for a changed
        # bib, or suspect the platform. Present only when there is something
        # to say, so a healthy domain stays terse.
        if c_why:
            report["domains"][str(i)]["cleaning_ledger_reason"] = c_why
        if e_why:
            report["domains"][str(i)]["enrichment_ledger_reason"] = e_why
        if b_state != "present" or c_state != "present" or e_state != "present":
            degraded = True
            degraded_by += [f"domain {i}: {name} {state}" for name, state in
                            (("bib", b_state), ("cleaning_ledger", c_state),
                             ("enrichment_ledger", e_state)) if state != "present"]
        if b_state == "present":
            domains[i] = {"bib": bib, "bib_name": bib_name,
                          "cleaning": c_data, "enrichment": e_data}

    slug_states, slug_union = rc.load_slug_files(slug_paths)
    for i in range(1, n_domains + 1):
        s = slug_states[str(slug_paths[i - 1])]
        report["domains"][str(i)]["slug_file"] = s
        if s in ("missing", "malformed"):
            degraded = True
            degraded_by.append(f"domain {i}: slug_file {s}")

    if not domains:
        report["status"] = "failed"
        # .get(): this is the failure path, and it must explain, not crash.
        bib_states = [report["domains"].get(str(i), {}).get("bib", "unknown")
                      for i in range(1, n_domains + 1)]
        unusable = [
            f"literature-domain-{i}.bib"
            + ("" if state == "missing" else f" ({state})")
            for i, state in enumerate(bib_states, start=1)]
        report["error"] = ("no domain bib files found: "
                           + ", ".join(unusable) + " are missing or unusable")
        return report, {}, {}

    fetch_deadline = None
    if stop is not None:
        # At most UNTIL_FETCH_SHARE of the window before the tail: a slow
        # SEP/IEP fetch must not leave corroboration, the tier that matters
        # more, no time at all.
        window = _before(stop, UNTIL_TAIL_SECONDS) - time.monotonic()
        fetch_deadline = max(0.0, min(rc.PASS_DEADLINE_SECONDS, UNTIL_FETCH_SHARE * window))
    if fetch_deadline is None:
        articles, failed = rc.fetch_articles(slug_union, debug=debug)
    else:
        articles, failed = rc.fetch_articles(slug_union, debug=debug,
                                             deadline_seconds=fetch_deadline)
    report["articles"]["fetched"] = sorted(articles)
    report["articles"]["failed"] = failed
    if failed:
        degraded = True
        degraded_by.append("encyclopedia articles failed to fetch: " + ", ".join(sorted(failed)))

    # Per-domain parse + attestations (KEYED PER DOMAIN -- never bare keys).
    parsed = {}        # i -> list[chunk]
    atts = {}          # i -> {key: EntryAttestation}
    needs_context = {} # "bib_name::key" -> {"entry_type", "fields"}
    healed = {}         # (i, key) -> (restored_text, canonical_source)
    # (i, key) of every entry a live fetch corroborated this run -- either
    # directly or via a heal. The output loop below re-derives ledger
    # equality per chunk (fail-closed against a splice that did not land)
    # and conjoins THIS set, so no path can attest an abstract that no fetch
    # backed.
    corroborated = set()
    # One budget per RUN, shared across domains: the bound exists to keep
    # the whole barrier inside its 600 s sizing (see the bounds above), and a
    # per-domain budget would multiply by the domain count and bound nothing.
    corroboration_budget = _CorroborationBudget(
        run_start=run_start, stop_at=_before(stop, UNTIL_TAIL_SECONDS))
    route_ids, report["id_route"] = _id_route(review_dir, domains)
    for i, d in domains.items():
        chunks = [rc.strip_context_fields(_strip_derived_fields(c))
                  if se.entry_header(c) else c
                  for c in se.split_entries(d["bib"].read_text(encoding="utf-8"))]
        # A status_notice licenses a status sentence in the prose, so one the
        # barrier did not derive must never reach a writer: if the strip
        # ever missed one, fail the run rather than ship it.
        for c in chunks:
            if se.entry_header(c) and "status_notice" in se.parse_entry_fields(c):
                raise RuntimeError(
                    f"status_notice survived the strip in {d['bib_name']}:"
                    f"{se.entry_header(c)[1]}")
        parsed[i] = chunks
        atts[i] = {}
        c_entries = (d["cleaning"] or {}).get("entries", {})
        breaker = bool((d["cleaning"] or {}).get("breaker_tripped"))
        e_entries = {
            k: v
            for k, v in ((d["enrichment"] or {}).get("entries", {}) or {}).items()
            if isinstance(v, dict)
        }
        report["acquisition"].setdefault(d["bib_name"], {})
        for chunk in chunks:
            header = se.entry_header(chunk)
            if not header:
                continue
            etype, key = header
            fields = se.parse_entry_fields(chunk)
            cl = c_entries.get(key) or {}
            att = se.EntryAttestation(
                api_matched=bool(cl.get("api_matched")),
                verified_identifier=cl.get("verified_identifier"),
                verified_identifier_value=cl.get("verified_identifier_value"),
                breaker_tripped=breaker,
                cleaning_abstained=cl.get("cleaning_abstained"),
            )
            e_rec = e_entries.get(key)
            # PL-70: the bib's own DOI decides the route, as in enrichment
            # (never the corroboration view, which may drop a DOI that
            # names another work: that entry keeps today's DOI rule).
            ids = (None if eb.get_doi({"fields": fields})
                   else route_ids.get(i, {}).get(key))
            by_id = ({"ids": ids, "id_only": True}
                     if _id_only(fields, e_rec, ids) else {})
            # Ledger equality is CANDIDACY, not attestation.
            candidate = se.attest_abstract(fields, e_rec)
            if candidate:
                bucket = _corroborate_candidate(
                    _corroboration_fields(fields, att), corroboration_budget, debug=debug,
                    **by_id)
                report["abstract_corroboration"].setdefault(
                    d["bib_name"], {})[key] = bucket
                if bucket["outcome"] == eb.CORROBORATED:
                    att.abstract_attested = True
                    corroborated.add((i, key))
            elif e_rec and e_rec.get("abstract_sha256"):
                # Keyed on CANDIDACY, exactly as before -- NOT on the
                # post-corroboration flag. A candidate that fails
                # corroboration could never be healed anyway: candidacy
                # already equated the bib's abstract hash with the ledger's,
                # so the heal's own gate (fetched hash == LEDGER hash) is the
                # very comparison corroboration just failed (corroboration
                # now folds typography, but a hash match implies a fold
                # match, so a fold failure still implies a hash failure).
                # Entering the
                # heal path there would only spend a redundant fetch: a
                # hash match there would itself be live corroboration, not
                # an attestation the gate had refused sneaking through, so
                # the only real cost is re-deriving the same no.
                heal_stop = _before(stop, UNTIL_TAIL_SECONDS)
                if heal_stop is not None and time.monotonic() >= heal_stop:
                    # --until: no heal starts this late; the entry stays
                    # unhealed (fail-closed), and the report says why.
                    report.setdefault("heal_deadline", {}).setdefault(
                        d["bib_name"], []).append(key)
                    restored = None
                else:
                    restored = _heal_abstract(fields, e_rec, debug=debug, **by_id)
                src = ((e_rec.get("abstract_source") or "").strip().lower())
                # A heal restores the LEDGER's text, which no screen has
                # seen yet. Unusable verified text is still restored -- it is
                # what the source serves, which a mutated field is not -- but
                # earns no tier: no attestation, no corroborated mark.
                reason = (au.unusable_reason(restored, fields)
                          if restored is not None else None)
                if reason is not None:
                    healed[(i, key)] = (restored, src)
                    report["healed"].setdefault(d["bib_name"], {})[key] = {
                        "outcome": ABSTRACT_UNUSABLE, "reason": reason,
                        "source": src}
                    report["abstract_corroboration"].setdefault(
                        d["bib_name"], {})[key] = _heal_bucket(
                            src, ABSTRACT_UNUSABLE, reason)
                elif restored is not None:
                    # The FIELD must carry the ledger's source -- that is
                    # what attest_abstract compares against. Which resolver
                    # actually served the text is integrity-irrelevant
                    # (hash-gated) and is not recorded in the bib.
                    att.abstract_attested = True
                    corroborated.add((i, key))
                    healed[(i, key)] = (restored, src)
                    report["healed"].setdefault(d["bib_name"], {})[key] = {
                        "outcome": "restored", "source": src}
                    # A heal IS a corroboration, by construction: the fetched
                    # text had to hash-equal the ledger value, and that text
                    # is what gets written into the bib. No second fetch.
                    report["abstract_corroboration"].setdefault(
                        d["bib_name"], {})[key] = _heal_bucket(
                            src, eb.CORROBORATED)
                else:
                    report["healed"].setdefault(d["bib_name"], {})[key] = {
                        "outcome": "unhealed", "source": src}
                    report["abstract_corroboration"].setdefault(
                        d["bib_name"], {})[key] = _heal_bucket(
                            src, "unhealed")
            atts[i][key] = att
            if att.abstract_attested:
                report["acquisition"][d["bib_name"]][key] = {"outcome": "not-needed"}
            else:
                needs_context[f"{d['bib_name']}::{key}"] = {
                    "entry_type": etype, "fields": fields}

    acq = rc.acquire_context(needs_context, articles)
    context_values = {}  # (i, key) -> (field, value)
    by_name = {d["bib_name"]: i for i, d in domains.items()}
    for qual_key, res in acq.items():
        bib_name, key = qual_key.split("::", 1)
        i = by_name[bib_name]
        report["acquisition"][bib_name][key] = {
            k: v for k, v in res.items() if k != "value"}
        if res["outcome"] == "matched":
            atts[i][key].context_written = True
            context_values[(i, key)] = (res["field"], res["value"])

    # The metadata phase: ONE window of vv.PASS_DEADLINE_SECONDS for two
    # passes, the CrossRef status lookup first and venue vetting second, both
    # given the same ABSOLUTE deadline. A slow status pass therefore shrinks
    # venue vetting's share instead of adding a window, and the PL-31 budget
    # (one pass deadline plus one request timeout) still holds: each pass
    # rechecks the deadline after its rate-limiter wait, so at most one
    # request of either service runs past it.
    metadata_deadline = time.monotonic() + (
        vv.PASS_DEADLINE_SECONDS if vv is not None else 120.0)
    if stop is not None:
        metadata_deadline = min(metadata_deadline, _before(stop, UNTIL_METADATA_SECONDS))
    # Per source, what the corroboration probes met (PL-55): which source
    # stopped answering, and how long each source's probes took, so a slow
    # or dead source is named rather than guessed from bucket counts.
    report["abstract_sources"] = corroboration_budget.sources.report()
    status_values, status_report = _status_pass(
        domains, parsed, atts, context_values, healed, metadata_deadline)
    report["status_notice"] = status_report

    # Venue vetting. A PLUMBING pass inside a fail-closed gate --
    # it must never turn a reviewable run into a failed one, so everything is
    # wrapped and every failure means "no flags".
    venue_flags = {}   # (i, key) -> status token
    try:
        if vv is None:
            raise RuntimeError("venue_vetting unavailable")
        venue_names = {}   # (i, key) -> raw journal name
        for i, d in domains.items():
            for chunk in parsed[i]:
                header = se.entry_header(chunk)
                if not header:
                    continue
                journal = (se.parse_entry_fields(chunk).get("journal") or "").strip()
                if journal:
                    venue_names[(i, header[1])] = journal
        venue_report = vv.vet_venues(sorted(set(venue_names.values())),
                                     deadline=metadata_deadline)
        for ik, journal in venue_names.items():
            if venue_report["verdicts"].get(vv.normalize_venue_name(journal)):
                venue_flags[ik] = vv.STATUS_LOW_VISIBILITY
        # Inside the try, not after it: if venue_names is empty (no journal
        # field anywhere), the loop above never touches venue_report, so a
        # malformed (non-dict) return would otherwise reach an unguarded
        # subscript below and fail the whole barrier. Keeping this assignment
        # inside the safety boundary means ANY exception here -- however it
        # arises -- lands in the
        # except clause below instead.
        # Named "flagged_entries", not "stamped": this counts entries the
        # RULE decided to flag, not fields actually spliced into a bib --
        # _stamp_optional_field can still swallow an individual splice
        # failure below, and this count must not claim a stamp that does
        # not exist on disk. Since 2026-08-11 the stamps ARE counted too, in
        # `stamped_entries`, with failures named in `splice_failed`: honest
        # about not being a stamp count was never the same as reporting the
        # gap, and a silent loss is what the gate policy forbids.
        # Not bare "flagged": vet_venues's own return
        # already uses that key for its LIST of flagged venue names (see
        # venue_vetting.py's `result["flagged"]`) -- reusing it here would
        # silently overwrite that list with this int. "flagged_entries"
        # also matches the name execute() already prints in its summary.
        venue_report["flagged_entries"] = len(venue_flags)
        # report gets json.dumps'd whole in execute(), gated only on
        # OSError there -- a non-serializable value anywhere in vet_venues's
        # return (a stray object, NaN survives dict shape checks but a
        # custom type would not) would otherwise escape execute() as an
        # uncaught TypeError: no stdout summary, no report written, and the
        # bibs never written either, since they are gated on the report
        # write succeeding. Round-tripping here, still inside the try,
        # demotes that all the way down to the already-tested "error" path.
        venue_report = json.loads(json.dumps(venue_report))
    except Exception as exc:
        venue_flags = {}
        venue_report = {"status": "error", "error": repr(exc), "flagged_entries": 0}
    report["venue_vetting"] = venue_report

    # Web-source evidence. A PLUMBING pass inside a fail-closed gate,
    # wrapped like venue vetting -- but with TWO boundaries, and the difference
    # is load-bearing. The OUTER try is for pass-level catastrophes (the JSON
    # round-trip below). The INNER one, per entry, is for DATA problems: without
    # it, one malformed URL would revoke promotion from every other web entry in
    # the review; an entry-level failure must degrade to no-promotion, never
    # to a pass-level one.
    #
    # Promote-only by construction: every path either sets a gate flag or
    # leaves the entry exactly where it already was, and each non-promotion
    # lands in a NAMED bucket rather than nowhere.
    web_gates = {}    # (i, key) -> {"urldate": str, "archiveurl": str | None}
    web_report = {"status": "complete",
                  "gate_passed": {"script": 0, "agent": 0},
                  "no_capture": [], "no_existence": [],
                  "fetch_error": [], "capture_rejected": {},
                  "no_url": [], "entry_error": [],
                  "excluded_host": [],
                  # Diagnostic overlay, not an outcome bucket: entries listed
                  # here ALSO land in excluded_host. Means a PRIOR pass had
                  # promoted them (the exclusion shipped after v0.4.1
                  # populations did) -- same overlay pattern as wayback_failed.
                  "excluded_host_demoted": [],
                  # Diagnostic overlay, not an outcome bucket: entries listed
                  # here ALSO land in their outcome. Distinguishes "the
                  # availability API failed/throttled" from "no snapshot
                  # exists" (live acceptance, 2026-08-15). Test-covered but
                  # never yet reached by production data -- so do not describe
                  # this bucket as validated by a live run.
                  "wayback_failed": [],
                  # Scope bucket, not an outcome: an abstract-bearing @misc is
                  # owned by the abstract attestation channel and may promote
                  # THERE, so it is deliberately absent from the summary's
                  # not_promoted count -- but it must land somewhere, or the
                  # every-non-promotion-lands-in-a-named-bucket claim above is
                  # false for this class (decided 2026-08-18).
                  "misc_with_abstract": [],
                  # --until (PL-55): entries whose existence check would have
                  # started too late. Fail-closed: they do not pass the gate.
                  "deadline": []}
    web_stop = _before(stop, UNTIL_WEB_SECONDS)
    try:
        for i, d in domains.items():
            for chunk in parsed[i]:
                header = se.entry_header(chunk)
                if not header:
                    continue
                etype, key = header
                fields = se.parse_entry_fields(chunk)
                # Scope: @misc only -- a url on an @article is decoration and
                # out of scope. The abstract narrowing below is a deliberate
                # NARROWING of the original rule ("a @misc entry carrying a
                # URL", with no abstract condition), decided on its merits
                # 2026-08-18: an abstract-bearing entry already has its own
                # attestation channel.
                if etype.lower() != "misc":
                    continue
                if fields.get("abstract"):
                    web_report["misc_with_abstract"].append(
                        f"{d['bib_name']}:{key}")
                    continue
                qual = f"{d['bib_name']}:{key}"
                try:
                    url = wv.extract_url(fields)
                    if not url:
                        web_report["no_url"].append(qual)
                        continue
                    ex_host = wv.excluded_host(url)
                    if ex_host:
                        # Scope, not failure: encyclopedia/index hosts never
                        # earn EVIDENCE-WEB (web_evidence owns the list), so
                        # no capture is read and no network probe runs --
                        # placed HERE so the existence probe cannot GET a
                        # crawl-delayed host even when an agent hand-wrote a
                        # capture for it.
                        web_report["excluded_host"].append(qual)
                        # A prior pass may have promoted this entry (the
                        # exclusion shipped after v0.4.1 populations did):
                        # signal the demotion so a re-run is auditable.
                        if _keywords_has_evidence_web(fields.get("keywords")):
                            web_report["excluded_host_demoted"].append(qual)
                        continue
                    # Capture FIRST, before any network. Two reasons, and the
                    # second is why this reverses the original ordering:
                    #   1. An entry with no capture cannot pass the gate, so
                    #      probing its URL buys nothing -- and the one motive
                    #      for looking anyway (delivery wants the snapshot)
                    #      does not apply, since archiveurl is only spliced
                    #      onto entries that DO pass.
                    #   2. It keeps the barrier network-free for reviews with no
                    #      captures at all, which is every workspace predating
                    #      the web-evidence gate and every test that drives
                    #      the real execute().
                    # The bucket is therefore `no_capture`, not
                    # `exists_no_capture`: with this order we have not checked
                    # existence, and claiming it would be a lie.
                    capture = wv.load_capture(review_dir, key)
                    if capture is None:
                        web_report["no_capture"].append(qual)
                        continue
                    # The capture's own URLs can betray a redirect onto an
                    # excluded host even when the bib URL is allowed -- a
                    # redirector must not smuggle SEP content past the
                    # exclusion, and the probe below must not run for it.
                    cap_host = (wv.excluded_host(capture.get("url") or "")
                                or wv.excluded_host(capture.get("final_url") or ""))
                    if cap_host:
                        web_report["excluded_host"].append(qual)
                        if _keywords_has_evidence_web(fields.get("keywords")):
                            web_report["excluded_host_demoted"].append(qual)
                        continue
                    if web_stop is not None and time.monotonic() >= web_stop:
                        web_report["deadline"].append(qual)
                        continue
                    ex = wv.evaluate_existence(url)
                    if ex.get("wayback_error"):
                        web_report["wayback_failed"].append(qual)
                    if not ex["exists"]:
                        web_report["no_existence"].append(qual)
                        continue
                    passed, reason = wv.check_capture(
                        capture, url, fields.get("title") or "",
                        fields.get("web_span") or "")
                    if reason == "fetch_error":
                        # The tool ran and failed: a reachability problem, not
                        # a compliance one. Kept apart on purpose.
                        web_report["fetch_error"].append(qual)
                        continue
                    if not passed:
                        web_report["capture_rejected"].setdefault(
                            reason, []).append(qual)
                        continue
                    prov = capture.get("provenance") or "script"
                    web_report["gate_passed"][prov] = \
                        web_report["gate_passed"].get(prov, 0) + 1
                    web_gates[(i, key)] = {
                        "urldate": (capture.get("retrieved_at") or "")[:10],
                        "archiveurl": ex["archiveurl"],
                    }
                except Exception as exc:
                    web_report["entry_error"].append(f"{qual}: {exc!r}")
                    continue
        # Round-tripped inside the try for the same reason venue vetting is: a
        # non-serializable value would otherwise escape execute() as an
        # uncaught TypeError, and the bibs are gated on the report write.
        web_report = json.loads(json.dumps(web_report))
    except Exception as exc:
        web_gates = {}
        web_report = {"status": "error", "error": repr(exc),
                      "gate_passed": {"script": 0, "agent": 0},
                      "no_capture": [], "no_existence": [],
                      "fetch_error": [], "capture_rejected": {},
                      "no_url": [], "entry_error": [],
                      "excluded_host": [], "excluded_host_demoted": [],
                      "wayback_failed": [], "misc_with_abstract": [], "deadline": []}
    report["web_sources"] = web_report

    # EVIDENCE-FULLTEXT. An UPGRADE pass: a per-record
    # failure withholds that record (named in `rejected`); a pass-level
    # exception withholds every FULLTEXT stamp (`pass_error`) and leaves the
    # run's status alone -- losing the tier is safe and visible. Round-tripped
    # through JSON inside the try for the reason the web pass is.
    try:
        fulltext_plan, fulltext_texts, fulltext_report = _fulltext_pass(
            review_dir, domains, parsed, atts, run_start,
            stop_at=_before(stop, UNTIL_FULLTEXT_SECONDS))
        fulltext_report = json.loads(json.dumps(fulltext_report))
    except Exception as exc:
        fulltext_plan, fulltext_texts = {}, {}
        fulltext_report = _empty_fulltext_report("error")
        fulltext_report["error"] = repr(exc)[:200]
        fulltext_report["rejected"]["pass_error"] = [repr(exc)[:200]]
    report["fulltext"] = fulltext_report
    # By reference, after the round-trip, like the web pair below: the
    # stamping loop appends to these.
    fulltext_stamped = fulltext_report["stamped"]
    fulltext_rejected = fulltext_report["rejected"]
    fulltext_slugs_stamped = set()

    # A `year_suffix` that survived _strip_derived_fields. The
    # stripper only matches a field OPENING its line, an accepted limit
    # documented there and adjudicated for `venue_status` as "document, don't
    # widen" -- a stale FLAG is a metadata problem. For `year_suffix` it is a
    # correctness one, because the value is ACTED ON: if every member of a
    # Check-stage collision group happens to retain a distinct stale letter,
    # generate_bibliography's `fully_lettered` gate becomes true on values
    # this barrier never derived, and a cited work is dropped. Measured on
    # the real execute(): two DIFFERENT people sharing a surname and a year
    # (the case F deliberately refuses to letter) keep compact stale `a` and
    # `b` all the way into the output bib.
    #
    # Detection is by se.parse_entry_fields -- a FIELD parse, not a substring
    # scan (an abstract containing the literal text `year_suffix = {a}` is
    # not detected). The strip now locates fields the same structural way,
    # so in parseable text it reaches every shape and this pass finds
    # nothing. It stays as a guard against a future change that separates
    # the strip from the parse (tests exercise it by disabling the strip);
    # it is NOT a backstop for the scanner, which both sides share -- a
    # value the scanner mis-bounds slips past both, which is harmless, since
    # nothing that is not a single a-z letter reads as a letter downstream.
    #
    # OUTSIDE the assignment try/except below, deliberately: nested inside
    # it, an assignment exception would hide the residual -- precisely the
    # silence this detection exists to end.
    residual_suffix = set()   # (i, key) with an untrusted value on entry
    for i, d in domains.items():
        for chunk in parsed[i]:
            header = se.entry_header(chunk)
            if not header:
                continue
            if (se.parse_entry_fields(chunk).get("year_suffix") or "").strip():
                residual_suffix.add((i, header[1]))

    # Chicago a/b letters, assigned ONCE over the union of every
    # domain so the same work carries the same letter in every copy. Pure
    # computation, but wrapped like the venue pass: a failure here must cost
    # the letters this run would have ASSIGNED, never the run.
    #
    # Note what that does NOT say. A failure here cannot cost a letter
    # ALREADY IN THE FILE that the stripper could not reach -- an earlier
    # version of this comment claimed assignment failure "must cost letters"
    # flatly, which is false in exactly that case. Those are handled by the
    # residual pass above and the neutralisation below, both of which run on
    # the error path too (`suffix_map` is empty there, so every residual
    # entry is neutralised rather than overwritten with a fresh letter).
    suffix_map = {}   # (i, key) -> letter
    try:
        suffix_inputs = []
        for i, d in domains.items():
            for chunk in parsed[i]:
                header = se.entry_header(chunk)
                if not header:
                    continue
                fields = se.parse_entry_fields(chunk)
                suffix_inputs.append({
                    "id": (i, header[1]),
                    "key": header[1],
                    "author": fields.get("author", ""),
                    "editor": fields.get("editor", ""),
                    "year": fields.get("year", ""),
                    "title": fields.get("title", ""),
                    "doi": fields.get("doi", ""),
                })
        assignment = ys.assign_suffixes(suffix_inputs)
        suffix_map = assignment["suffixes"]
        # groups/overflow/suppressed/conflicts are ALREADY plain, JSON-serializable
        # structures (lists of dicts / lists of repr() strings) -- pass them
        # through unchanged. An earlier revision wrapped overflow in
        # `[list(x) for x in ...]`, which on a list of DICTS returns each
        # dict's KEY NAMES ("authors", "year", "works") instead of its
        # values, discarding exactly the information a human needs to act on
        # an overflow group ("this a/b run is >26 same-author-same-year
        # works and got no letters at all -- who, what year, how many"). The
        # whole point of the >26 rule is that this must be reported, not
        # silent (year_suffix.py's own docstring for the coherence check
        # says the same of `conflicts`), so all four reach the report
        # as-is.
        #
        # `suppressed` is the same class of report as `overflow`: a group the
        # assigner deliberately left unlettered -- because a conflicting-DOI
        # pair, an identity conflict, or a copy the usability filter dropped
        # would otherwise letter it only in part. Whole-group suppression is
        # the right call (a half-lettered group breaks the module's own
        # invariant and would let generate_bibliography drop a cited work),
        # but it is invisible to an operator unless it is reported: the bib
        # simply comes back with no letters and nothing says why.
        # `suppressed` and `suppressed_singletons` are one partition, not a
        # list and a filtered view of it: a suppressed group whose work count
        # is 1 could never have been lettered anyway (Chicago disambiguation
        # starts at two works), so reporting it alongside the real ones buried
        # 8 actionable records under 98 non-actionable ones on the real corpus.
        # Both are carried, because "nothing the assigner declined is
        # invisible" is the point of these keys -- a consumer that wants
        # everything unions them.
        suffix_report = {"status": "complete", "assigned": len(suffix_map),
                         "groups": assignment["groups"],
                         "overflow": assignment["overflow"],
                         "suppressed": assignment["suppressed"],
                         "suppressed_singletons":
                             assignment["suppressed_singletons"],
                         "conflicts": assignment["conflicts"]}
    except Exception as exc:
        suffix_map = {}
        # Every list key the complete branch emits must exist here too --
        # a consumer that reads report["year_suffixes"]["suppressed"] would
        # otherwise KeyError on the error path only, which is exactly the
        # path that gets the least testing.
        suffix_report = {"status": "error", "error": repr(exc), "assigned": 0,
                         "groups": [], "overflow": [], "suppressed": [],
                         "suppressed_singletons": [], "conflicts": []}
    report["year_suffixes"] = suffix_report
    # Filled in by the chunk loop below and reported on BOTH branches: these
    # two keys are attached to the dict `suffix_report` already is, so the
    # error path carries them exactly like the complete path.
    residual_neutralized: list = []
    residual_unresolved: list = []
    suffix_report["residual_neutralized"] = residual_neutralized
    suffix_report["residual_unresolved"] = residual_unresolved

    # Same by-reference trick as the two lists above, for the same two reasons:
    # the venue splice happens inside the stamping loop, long after
    # venue_report was built and attached, so the report must hold the SAME
    # list objects the loop appends to; and attaching here means the vetting
    # ERROR path carries these keys too rather than only the complete path.
    # `stamped_entries` is what `flagged_entries` deliberately is not -- a
    # count of fields that actually reached the bib.
    venue_stamped: list = []
    venue_splice_failed: list = []
    venue_report["stamped_entries"] = venue_stamped
    venue_report["splice_failed"] = venue_splice_failed

    # Same by-reference attach for the web gate's two derived fields. It must
    # happen HERE, after the web pass's json round-trip (and after its error
    # path rebuilt the dict), or the stamping loop would append to list
    # objects the report no longer holds. Attached unconditionally so the
    # ERROR path carries the keys too — a consumer must not have to guess.
    web_stamped: list = []
    web_splice_failed: list = []
    web_report["stamped_entries"] = web_stamped
    web_report["splice_failed"] = web_splice_failed

    # The advisory reprint annotation. Computed from `parsed` (post-strip,
    # see _same_work_groups) and attached by reference like the two pairs
    # above, since the splice itself happens in the stamping loop below.
    # ADVISORY PLUMBING FAILS OPEN, NEVER SILENTLY: this compute is not part
    # of the accuracy gate itself, so an exception here must not take down
    # the barrier -- but it must not vanish either, hence compute_failed
    # below, which the printed summary surfaces.
    try:
        same_work_map, sw_groups = _same_work_groups(parsed)
    except Exception as e:
        same_work_map, sw_groups = {}, []
        report.setdefault("same_work", {})["compute_failed"] = repr(e)[:200]
    same_work_stamped: list = []
    same_work_splice_failed: list = []
    report["same_work"] = {**report.get("same_work", {}),
                           "groups": sw_groups,
                           "stamped_entries": same_work_stamped,
                           "splice_failed": same_work_splice_failed}

    # Build final content in memory: context fields + stamp, then bookkeeping.
    outputs = {}
    for i, d in domains.items():
        bib_name = d["bib_name"]
        e_entries = {
            k: v
            for k, v in ((d["enrichment"] or {}).get("entries", {}) or {}).items()
            if isinstance(v, dict)
        }
        report["attestations"][bib_name] = {}
        report["stamps"][bib_name] = {}
        final_chunks = []
        for chunk in parsed[i]:
            header = se.entry_header(chunk)
            if not header:
                final_chunks.append(chunk)
                continue
            etype, key = header
            cv = context_values.get((i, key))
            if cv:
                chunk = add_field_to_entry(chunk, cv[0], cv[1])
            h = healed.get((i, key))
            if h:
                pre_heal_chunk = chunk
                chunk = add_field_to_entry(chunk, "abstract", h[0])
                chunk = add_field_to_entry(chunk, "abstract_source", h[1])
                if not _heal_splice_is_well_formed(chunk):
                    # The splice did not land cleanly -- never emit a bib
                    # the real parser rejects (or a hidden duplicate
                    # field). Drop the heal: revert to the pre-splice
                    # chunk, let the entry demote via the re-derivation
                    # below, and correct the report so it never claims a
                    # restore that did not land.
                    chunk = pre_heal_chunk
                    report["healed"][bib_name][key] = {
                        "outcome": "unhealed", "source": h[1]}
                    # Correct the corroboration bucket too, or the report
                    # contradicts itself -- "corroborated" beside an
                    # "unhealed" heal and a demoted stamp -- and the
                    # corroborated count is inflated by restorations that
                    # never reached the bib.
                    report["abstract_corroboration"].setdefault(
                        bib_name, {})[key] = _heal_bucket(h[1], "unhealed")
            fields = se.parse_entry_fields(chunk)
            att = atts[i].get(key) or se.EntryAttestation()
            # Re-derive from the final text: the stamp must never trust a
            # flag set in the attestation loop if the corresponding splice
            # did not land in THIS chunk (fail-closed against index skew).
            # BOTH conjuncts are load-bearing, and neither implies the other:
            # ledger equality proves the text in THIS chunk is the attested
            # one, and the corroboration set proves a live fetch backed it
            # this run. Dropping the second re-grants the tier to every
            # forged ledger record the gate above just refused.
            # The usability screen is the third conjunct, on the FINAL text
            # for the same reason: whatever the attestation loop decided,
            # this stamp never puts the tier on text the screen refuses.
            # Should it be the conjunct that decides, the bucket says so:
            # a withheld tier is never silent.
            attested = bool(
                se.attest_abstract(fields, e_entries.get(key))
                and (i, key) in corroborated)
            reason = (au.unusable_reason(fields.get("abstract") or "", fields)
                      if attested else None)
            if reason is not None:
                per_bib = report["abstract_corroboration"].setdefault(bib_name, {})
                per_bib[key] = {**(per_bib.get(key) or {}),
                                "outcome": ABSTRACT_UNUSABLE, "reason": reason}
            att.abstract_attested = attested and reason is None
            # Re-derived per chunk for the same fail-closed reason as the line
            # above: the flag is keyed (i, key), so an index skew must never
            # promote a neighbouring entry.
            att.web_gate_passed = (i, key) in web_gates
            ftp = fulltext_plan.get((i, key))
            att.fulltext_verified = ftp is not None
            tier = se.compute_tier(etype, fields, att)
            if ftp is not None:
                # FIRST of the post-tier splices, so a failed one can still
                # recompute the tier (from the same pre-splice fields: tier
                # invariance under splices stays structural).
                ft_value = f"{ft.STORE_REL}/{ftp['slug']}.txt"
                pre_ft = chunk
                chunk = _stamp_optional_field(chunk, "fulltext_file", ft_value)
                if _derived_field_took(chunk, pre_ft, "fulltext_file",
                                       ft_value, _FULLTEXT_FIELD_RE):
                    fulltext_stamped.setdefault(bib_name, []).append(key)
                    fulltext_slugs_stamped.add(ftp["slug"])
                else:
                    # Revert (a duplicate field would cost the Build stage and all after it)
                    # and withhold the tier: a FULLTEXT entry without its
                    # field names no text a writer could read.
                    chunk = pre_ft
                    att.fulltext_verified = False
                    tier = se.compute_tier(etype, fields, att)
                    fulltext_rejected.setdefault("splice_failed", []).append(
                        f"{bib_name}:{key}")
            # venue_status is spliced AFTER tier is computed, not before: it
            # is the only field splice upstream of compute_tier, and tier
            # invariance must be structural, not incidental on
            # compute_tier happening not to read this field. Splicing here
            # means it can no longer matter even if that ever changes.
            status = venue_flags.get((i, key))
            if status:
                # vv is never None here: `status` is truthy only if
                # venue_flags was populated, which happens only past the
                # `if vv is None: raise` guard. (_DERIVED_FIELD_RE above
                # must keep the literal -- it is built at import time, when
                # vv may legitimately be None.)
                pre_venue = chunk
                chunk = _stamp_optional_field(chunk, vv.VENUE_STATUS_FIELD, status)
                if _venue_splice_took(chunk, pre_venue, status):
                    venue_stamped.append(f"{bib_name}:{key}")
                else:
                    # Revert, then report. Reverting matters because one of the
                    # ways the splice fails is a DUPLICATE field, which pybtex
                    # rejects outright -- keeping that chunk would cost the Build
                    # stage and all after it rather than one caveat. Reporting matters because
                    # the alternative is the silent loss this fix exists to end.
                    chunk = pre_venue
                    venue_splice_failed.append(f"{bib_name}:{key}")
            sw_value = same_work_map.get((i, key))
            if sw_value:
                # Spliced AFTER compute_tier like venue_status: tier
                # invariance under field splices stays structural.
                pre_sw = chunk
                chunk = _stamp_optional_field(chunk, "same_work_group", sw_value)
                if _derived_field_took(chunk, pre_sw, "same_work_group",
                                       sw_value, _SAME_WORK_FIELD_RE):
                    same_work_stamped.append(f"{bib_name}:{key}")
                else:
                    # Revert, then report -- a duplicate field would cost
                    # the Build stage and all after it; a silent loss is what the gate
                    # policy forbids.
                    chunk = pre_sw
                    same_work_splice_failed.append(f"{bib_name}:{key}")
            sn_label = f"{bib_name}:{key}"
            if (tier != se.TIER_NONE and isinstance(status_report.get("entries"), dict)
                    and status_report["entries"].get(sn_label) == "not_requested:evidence-none"):
                # Promoted past EVIDENCE-NONE by a pass that runs after the
                # metadata phase (web, full text): never looked up, and the
                # report must say so rather than call it evidence-none (P7).
                status_report["entries"][sn_label] = "not_checked:late-promotion"
                sn.settle(status_report)
            sn_value = status_values.get((i, key))
            if sn_value:
                # Spliced AFTER compute_tier like venue_status, and gated on
                # the FINAL tier: the lookup was gated on the tier known at
                # the metadata phase, and a demotion since then must not
                # carry a status fact onto an EVIDENCE-NONE entry.
                label = f"{bib_name}:{key}"
                if tier == se.TIER_NONE:
                    status_report["entries"][label] = "dropped:demoted"
                    sn.settle(status_report)
                else:
                    pre_sn = chunk
                    chunk = _stamp_optional_field(chunk, "status_notice", sn_value)
                    took = _derived_field_took(chunk, pre_sn, "status_notice",
                                               sn_value, _STATUS_NOTICE_FIELD_RE)
                    if not took:
                        # Revert, then report: a duplicate field would cost
                        # the Build stage and all after it; a silent loss is what the gate
                        # policy forbids.
                        chunk = pre_sn
                    sn.record_stamp(status_report, label, sn_value, took)
            gate = web_gates.get((i, key))
            if gate:
                # Spliced AFTER compute_tier for the same reason venue_status
                # is: tier invariance under field splices stays structural
                # rather than depending on compute_tier not reading them.
                # Each splice is verified and reverted independently, like
                # its venue/year_suffix siblings — a failed urldate must not
                # cost the archiveurl, and vice versa.
                for wfield, wvalue, wre in (
                        ("urldate", gate["urldate"], _URLDATE_FIELD_RE),
                        ("archiveurl", gate["archiveurl"], _ARCHIVEURL_FIELD_RE)):
                    if not wvalue:
                        continue
                    pre_web = chunk
                    chunk = _stamp_optional_field(chunk, wfield, wvalue)
                    if _derived_field_took(chunk, pre_web, wfield, wvalue, wre):
                        web_stamped.append(f"{bib_name}:{key}:{wfield}")
                    else:
                        # Revert, then report — same two reasons as the venue
                        # path: a duplicate field would cost the Build stage
                        # and all after it, and a silent loss is what the
                        # gate policy forbids.
                        chunk = pre_web
                        web_splice_failed.append(f"{bib_name}:{key}:{wfield}")
            letter = suffix_map.get((i, key))
            stale = (i, key) in residual_suffix
            if letter or stale:
                # One splice, two jobs. With a letter this run is the
                # ordinary stamp, and it OVERWRITES a residual in place
                # (add_field_to_entry locates the field structurally) -- so
                # an entry the assigner letters is already safe. Without
                # one, the splice is the REFUSAL: the barrier owns this
                # field, it did not derive this value and the strip did not
                # remove it, so it overwrites it with its own decision for
                # this entry, which is "no letter".
                #
                # Note the refusal is NOT "suppress this run's letters".
                # That option was measured and is strictly worse: it removes
                # the very overwrite that cleans residuals off the entries
                # the assigner does letter, leaving MORE untrusted values
                # standing than doing nothing.
                pre_splice = chunk
                intended = letter or SUFFIX_UNTRUSTED
                chunk = _stamp_optional_field(chunk, ys.SUFFIX_FIELD, intended)
                if stale and not _splice_took(chunk, pre_splice, intended):
                    # Never emit a bib the real parser rejects, and never
                    # claim a neutralization that did not happen. Revert, and
                    # report: this is the one shape that stays a live drop
                    # hazard, so it must reach an operator.
                    chunk = pre_splice
                    residual_unresolved.append(f"{bib_name}:{key}")
                elif stale:
                    residual_neutralized.append(f"{bib_name}:{key}")
            final_chunks.append(se.stamp_entry_text(chunk, tier))
            report["stamps"][bib_name][key] = tier
            report["attestations"][bib_name][key] = _att_blob(
                att, e_entries.get(key), cv,
                web_url=(wv.normalize_url(wv.extract_url(fields) or "") or None)
                if att.web_gate_passed else None,
                fulltext=ftp)
            qual = f"{bib_name}:{key}"
            if att.cleaning_abstained:
                report["cleaning_abstained"].append(qual)
            if tier == se.TIER_NONE:
                if (not att.api_matched or att.breaker_tripped) and (
                    fields.get("doi")
                    or (fields.get("publisher") and etype.lower() in se.CONTAINER_TYPES)
                ):
                    report["demoted_would_be_existence_v4"].append(qual)
        outputs[d["bib"]] = "\n".join(final_chunks)
    report["status"] = "degraded" if degraded else "complete"
    if degraded:
        report["degraded_by"] = degraded_by
    text_outputs = {slug: fulltext_texts[slug]
                    for slug in sorted(fulltext_slugs_stamped)}
    return report, outputs, text_outputs


# In the pipeline's folder, which the file-tool gate guards
# (hooks/block_ledger_write.py): the plan can make a changed bib count as current.
BARRIER_PLAN_REL = "intermediate_files/pipeline/barrier_writes.json"
PLAN_CHAIN_MAX = 20


def _file_sha256(path: Path) -> str:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return "missing"


def _write_plan(ijson: Path, outputs: dict) -> None:
    """Before the bib writes: each domain bib's hash now and the hash it is
    about to have (PL-55). A worker killed between the writes and the
    pipeline's barrier record leaves stamped bibs with no record; without
    this, the restarted pipeline reads those research units as stale and
    issues the researchers again. With it, a bib at its planned hash, coming
    from the hash its research record bound, still counts as current, and
    the barrier simply runs again. The "after" hash is of the bytes
    `_atomic_write` will write: text mode turns each newline into
    os.linesep.

    Each bib keeps the chain of (before, after) pairs of every barrier run in
    this review folder (the last PLAN_CHAIN_MAX), so a kill during a LATER
    barrier run still links the research record's hash, through the earlier
    stamps, to what is on disk.

    Accepted residual: a kill between one bib's write and its ledger
    re-point leaves that ledger bound to the old text, so the next run
    rejects it and that domain runs degraded. The window is one file write
    long, and on a call-bound host the writes start at least 30 s before
    the call ends (UNTIL_FULLTEXT_SECONDS)."""
    path = ijson.parent.parent / BARRIER_PLAN_REL
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    old_bibs = old.get("bibs") if isinstance(old, dict) and old.get("version") == 2 else {}
    bibs = {k: [p for p in v if isinstance(p, list) and len(p) == 2]
            for k, v in (old_bibs or {}).items() if isinstance(v, list)}
    for out_path, content in outputs.items():
        pair = [_file_sha256(out_path),
                hashlib.sha256(content.replace("\n", os.linesep).encode("utf-8")).hexdigest()]
        chain = [p for p in bibs.get(Path(out_path).name, []) if p != pair] + [pair]
        bibs[Path(out_path).name] = chain[-PLAN_CHAIN_MAX:]
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, json.dumps({"version": 2, "bibs": bibs}))


def _atomic_write(path: Path, content: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(str(tmp), str(path))


def _repoint_binding(ledger_path: Path, authored: str) -> str | None:
    """Re-point a cleaning ledger's `bib_sha256` at the bib THIS RUN just
    stamped. Returns a warning string on failure, None on success.

    Why this exists: the barrier stamps tiers into the very bib the ledger
    binds to, so its own write moves the bib out from under the binding. Left
    alone, a second run rejects every ledger and demotes every entry it
    granted -- measured as EVIDENCE-EXISTENCE on run 1 and EVIDENCE-NONE on
    run 2, against a barrier that was idempotent before the binding landed.

    This does NOT launder staleness. It runs only for a ledger this run
    already ACCEPTED -- its binding matched the pre-stamp text, so the
    attestation is current -- and it re-points only to text the barrier
    itself just wrote. Anything else that edits the bib still fails the
    binding on the next run, which is the whole point.

    The cleaner still OWNS the ledger: the attestation is untouched, and
    stamping cannot change which entries matched an API record -- an
    invariant `_self_check` enforces before anything is written. Only the
    field that tracks the barrier's own edit moves.

    `authored` is the text the barrier GENERATED, not a read-back of the
    file. Reading the file back would bind whatever happens to be on disk at
    that moment, so anything editing the bib between the write and this call
    would be signed as the barrier's own work -- laundering unverified text
    into a trusted attestation. Hashing the authored string costs nothing in
    portability: `write_text`/`read_text` translate newlines symmetrically,
    so the two digests are identical even where the disk holds CRLF
    (verified).
    """
    try:
        data = json.loads(ledger_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return f"{ledger_path.name}: not an object"
        digest = bib_text_sha256(authored)
        if data.get("bib_sha256") == digest:
            return None  # already current -- keeps repeated runs idempotent
        data["bib_sha256"] = digest
        _atomic_write(ledger_path, json.dumps(data, indent=2))
        return None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        return f"{ledger_path.name}: {type(e).__name__}: {e}"


_LANDED_HEALS = frozenset({"restored", ABSTRACT_UNUSABLE})  # both splice the text


def _projection(text: str, exempt_abstract: set) -> dict:
    """What the barrier must never change: every chunk with the barrier's own
    fields set aside. Those are the derived fields, the encyclopedia context
    fields, the keyword tokens the stamper owns (both sides go through
    `stamp_keywords(v, None)`, so its reordering and dropping cancel out),
    and `abstract`/`abstract_source` on the keys in `exempt_abstract` (heals
    that landed; `_self_check` verifies those separately). Fields are read
    with the shared scanner, never a regex. Keyed by entry key, plus the
    entry order and the non-entry chunks."""
    owned = _DERIVED_FIELDS | rc._CONTEXT_FIELDS
    proj = {"<non-entry chunks>": [], "<entry order>": []}
    for chunk in se.split_entries(text):
        if not chunk.strip():
            continue
        header = se.entry_header(chunk)
        if header is None:
            proj["<non-entry chunks>"].append(chunk.strip())
            continue
        etype, key = header
        proj["<entry order>"].append(key)
        skip = owned | ({"abstract", "abstract_source"} if key in exempt_abstract else set())
        fields = []
        for f in bib_fields.iter_fields(chunk):
            name = f.name.lower()
            if name in skip:
                continue
            value = f.value
            if name == "keywords":
                value = se.stamp_keywords(value, None)
                if not value:
                    continue
            fields.append((name, value))
        proj.setdefault(key, []).append((etype.lower(), sorted(fields)))
    return proj


def _self_check(before: str, after: str, heals: dict) -> list[str]:
    """The keys (or "<entry order>", "<non-entry chunks>") the barrier's
    output changed outside what it owns: empty when stamping touched only
    its own fields. This is what makes the re-point safe: `_repoint_binding`
    binds the barrier's own text as trusted, so a renderer bug that altered
    a key, title, year or author, dropped, added or reordered an entry, or
    duplicated a field (pybtex rejects the file) would otherwise be trusted
    by the next run.

    `heals` is this bib's `report["healed"]`, each record carrying the
    enrichment ledger's `abstract_sha256` and `abstract_source` for that key
    (execute adds them: a heal restores exactly the text the ledger attests,
    from the source it names). Only a heal that landed exempts the abstract,
    and then the output must leave it alone or carry that text and source.
    A heal whose splice did not land leaves the input's abstract, which the
    barrier did not change; the tier is re-derived from the final text, so
    it earns no ABSTRACT stamp.

    This proves NON-INTERFERENCE: the output differs from the input only in
    fields the barrier owns. It does not prove those fields are right; the
    stamps are re-derived per chunk from the final text."""
    landed = {k: h for k, h in heals.items()
              if isinstance(h, dict) and h.get("outcome") in _LANDED_HEALS}
    a, b = _projection(before, set(landed)), _projection(after, set(landed))
    changed = {k for k in set(a) | set(b) if a.get(k) != b.get(k)}

    def abstracts(text):
        out = {}
        for chunk in se.split_entries(text):
            header = se.entry_header(chunk)
            if header is not None and header[1] in landed:
                f = {x.name.lower(): x.value for x in bib_fields.iter_fields(chunk)}
                out[header[1]] = (f.get("abstract") or "",
                                  (f.get("abstract_source") or "").strip().lower())
        return out

    old, new = abstracts(before), abstracts(after)
    for key, h in landed.items():
        # Either left alone (a splice that did not land) or exactly the
        # attested text with the recorded source - nothing else.
        if key in new and new[key] != old.get(key) and (
                se.abstract_hash(new[key][0]) != h.get("abstract_sha256")
                or new[key][1] != (h.get("abstract_source") or "").strip().lower()):
            changed.add(key)
    for chunk in se.split_entries(after):
        header = se.entry_header(chunk)
        names = [f.name.lower() for f in bib_fields.iter_fields(chunk)] if header else []
        if len(names) != len(set(names)):
            changed.add(header[1])
    return sorted(changed)


def _accepted_ledger_for(review_dir: Path, ijson: Path, report: dict,
                         bib_path: Path) -> Path | None:
    """The cleaning ledger to re-point for `bib_path`, or None.

    None whenever this run did not ACCEPT that ledger: one reported anything
    but `present` was not trusted and must stay unusable, or re-pointing
    would launder exactly the staleness the binding exists to catch.
    """
    for i, dom in (report.get("domains") or {}).items():
        if review_dir / f"literature-domain-{i}.bib" != bib_path:
            continue
        if dom.get("cleaning_ledger") != "present":
            return None
        return ijson / f"cleaning_ledger-literature-domain-{i}.json"
    return None


def _write_fulltext_texts(review_dir: Path, text_outputs: dict) -> None:
    """Write each stamped full text (atomic, UTF-8, `\\n` newlines), only when
    the stored content differs -- compared through `fulltext.read_text`, the
    one way every verifier reads it. An OSError propagates: execute() fails
    the run on it, like any other write failure."""
    if not text_outputs:
        return
    store = review_dir / ft.STORE_REL
    store.mkdir(parents=True, exist_ok=True)
    for slug in sorted(text_outputs):
        text = text_outputs[slug][0]
        path = store / f"{slug}.txt"
        try:
            current = ft.read_text(path)
        except (OSError, UnicodeDecodeError):
            current = None
        if current != text:
            ft.write_text_atomic(path, text)


def execute(review_dir: Path, n_domains: int, debug: bool = False,
            until: float | None = None) -> int:
    ijson = review_dir / "intermediate_files" / "json"
    ijson.mkdir(parents=True, exist_ok=True)
    report_path = ijson / "evidence_report.json"
    outputs = {}
    text_outputs = {}
    try:
        report, outputs, text_outputs = run_barrier(review_dir, n_domains, debug=debug,
                                                    until=until)
    except Exception as exc:  # crash = run-level failure; nothing was written
        report = {"schema_version": 2, "status": "failed", "error": repr(exc)}
    try:
        if report["status"] != "failed":
            # Self-check every output BEFORE anything is written: a failure
            # is run-level, like a crash, so no bib is stamped and no
            # binding is re-pointed (see _self_check).
            healed = report.get("healed") or {}
            changed = {}
            for path, content in outputs.items():
                heals = healed.get(path.name) or {}
                if heals:
                    try:   # unreadable: no hash, so the heal fails the check (closed)
                        ledger = json.loads((ijson / f"enrichment_ledger-{path.stem}.json")
                                            .read_text(encoding="utf-8"))
                    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                        ledger = {}
                    attested = (ledger.get("entries") if isinstance(ledger, dict) else None) or {}
                    heals = {k: {**h,
                                 "abstract_sha256": (attested.get(k) or {}).get("abstract_sha256"),
                                 "abstract_source": (attested.get(k) or {}).get("abstract_source")}
                             for k, h in heals.items() if isinstance(h, dict)}
                keys = _self_check(path.read_text(encoding="utf-8"), content, heals)
                if keys:
                    changed[path.name] = keys
            if changed:
                report = {"schema_version": 2, "status": "failed",
                          "error": "self-check: the barrier's output changed "
                                   "fields it does not own; nothing was written",
                          "self_check_failed": changed}
        if report["status"] != "failed":
            # Texts BEFORE the report: a failure here leaves the previous
            # report and bibs consistent with each other (their hash checks
            # on a rewritten text then fail closed, loudly, until a run
            # succeeds), and fails this run with nothing else written.
            _write_fulltext_texts(review_dir, text_outputs)
        _atomic_write(report_path, json.dumps(report, indent=2))
        if report["status"] != "failed":
            repoint_warnings = []
            _write_plan(ijson, outputs)
            for path, content in outputs.items():  # report first, bibs second
                _atomic_write(path, content)
                # Per domain, immediately after ITS bib lands -- not after the
                # whole batch. Batching would strand an earlier domain when a
                # later write fails: stamped, bound to its pre-stamp text,
                # rejected by the next run, and -- since a rejected ledger is
                # never re-pointed -- unrepairable by re-run.
                #
                # Only after the write succeeds: a binding pointing at text
                # that was never written would be worse than a stale one.
                ledger = _accepted_ledger_for(review_dir, ijson, report, path)
                if ledger is not None:
                    w = _repoint_binding(ledger, content)
                    if w:
                        repoint_warnings.append(w)
            if repoint_warnings:
                # A plumbing failure, not an accuracy one -- this run already
                # succeeded. But it is never silent: the NEXT run degrades,
                # and this line is the only warning an operator gets first.
                report["binding_repoint_failed"] = repoint_warnings
                _atomic_write(report_path, json.dumps(report, indent=2))
    except OSError as exc:
        print(json.dumps({"status": "failed", "error": repr(exc)}))
        return 1
    tiers = {}
    for per_bib in (report.get("stamps") or {}).values():
        for t in per_bib.values():
            tiers[t] = tiers.get(t, 0) + 1
    same_work_summary = {
        "groups": len((report.get("same_work") or {}).get("groups") or []),
        "stamped_entries": len(
            (report.get("same_work") or {}).get("stamped_entries") or []),
        "splice_failed": len(
            (report.get("same_work") or {}).get("splice_failed") or []),
    }
    # Only present when _same_work_groups raised (see the try/except above):
    # a crashed advisory compute must be as loud in the run summary as
    # any other same_work finding, never a silent zero-groups line.
    if (report.get("same_work") or {}).get("compute_failed") is not None:
        same_work_summary["compute_failed"] = report["same_work"]["compute_failed"]
    print(json.dumps({
        "status": report["status"],
        **({"self_check_failed": report["self_check_failed"]}
           if "self_check_failed" in report else {}),
        **({"degraded_by": report["degraded_by"]}
           if report["status"] == "degraded" and "degraded_by" in report else {}),
        # A failed run says WHY in the summary itself: the pipeline takes the
        # block reason from this `error` line (`pipeline_parse.parse_barrier`).
        **({"error": report.get("error", "unknown failure (see the report)"),
            **({"domains": report["domains"]} if report.get("domains") else {})}
           if report["status"] == "failed" else {}),
        "stamped": sum(len(v) for v in (report.get("stamps") or {}).values()),
        "tiers": tiers,
        # Replaces the flat web_sources_none count: that number could not
        # distinguish "nobody ran the fetch tool" from "the hosts were down"
        # from "the notes' spans were not on the page", which are three
        # different things for an operator to do something about.
        "web_sources": {
            "status": (report.get("web_sources") or {}).get("status", "not-run"),
            "gate_passed": (report.get("web_sources") or {}).get(
                "gate_passed", {"script": 0, "agent": 0}),
            "not_promoted": sum(
                len(v) for k, v in (report.get("web_sources") or {}).items()
                if k in ("no_capture", "no_existence", "no_url",
                         "fetch_error", "entry_error", "excluded_host", "deadline")
            ) + sum(len(v) for v in ((report.get("web_sources") or {})
                                     .get("capture_rejected") or {}).values()),
            # Printed for the same reason venue_vetting's pair is: the
            # DIFFERENCE between what the gate decided and what reached the
            # bib is the finding, and a swallowed splice used to be invisible.
            "stamped_entries": len(
                (report.get("web_sources") or {}).get("stamped_entries") or []),
            "splice_failed": len(
                (report.get("web_sources") or {}).get("splice_failed") or []),
        },
        "cleaning_abstained": len(report.get("cleaning_abstained") or []),
        # EVIDENCE-FULLTEXT: what was stamped, and why the rest was not.
        "fulltext": {
            "status": (report.get("fulltext") or {}).get("status", "not-run"),
            "stamped": sum(len(v) for v in ((report.get("fulltext") or {})
                                            .get("stamped") or {}).values()),
            "rejected": {k: len(v) for k, v in ((report.get("fulltext") or {})
                                                .get("rejected") or {}).items()},
            "deadline": len((report.get("fulltext") or {}).get("deadline") or []),
            "unbound_records": len(
                (report.get("fulltext") or {}).get("unbound_records") or []),
        },
        # Printed for the same reason the two pairs below are: the DIFFERENCE
        # between candidates and corroborated is the finding. Every
        # non-corroborated outcome demotes an entry the ledger vouched for,
        # and a demotion nobody can see is exactly what the gate policy
        # forbids -- the report names the entries, this line makes the rate
        # visible without opening it.
        "abstract_corroboration": _corroboration_summary(report),
        # The sources the corroboration sweep stopped asking (PL-55), each
        # after its own run of transport failures; per-source detail is in
        # the report's `abstract_sources`.
        "abstract_sources_stopped": sorted(
            s for s, v in (report.get("abstract_sources") or {}).items()
            if isinstance(v, dict) and v.get("stopped")),
        # The status pass (PL-39): what reached the bib, by item category,
        # and why the rest was not checked. `reason` whenever not complete.
        "status_notice": _status_summary(report.get("status_notice")),
        "venue_vetting": {
            "status": (report.get("venue_vetting") or {}).get("status", "not-run"),
            "flagged_entries": (report.get("venue_vetting") or {}).get("flagged_entries", 0),
            # Printed beside flagged_entries because the DIFFERENCE is the
            # finding: flagged is what the rule decided, stamped is what
            # reached the bib, and a gap between them used to be invisible.
            "stamped_entries": len(
                (report.get("venue_vetting") or {}).get("stamped_entries") or []),
            "splice_failed": len(
                (report.get("venue_vetting") or {}).get("splice_failed") or []),
        },
        # The printed summary is the line the pipeline's run summary shows (`pipeline_summary.py`): the report
        # JSON is opened only when a line here flags something. A same_work
        # splice failure means the reprint annotation silently did not reach
        # that entry -- the writer never sees it, and cites one essay as two
        # positions, which is the whole defect this pass exists to prevent.
        # Same closure already made for year_suffix (2026-08-06),
        # venue_status (2026-08-11) and the web pair (2026-08-16).
        #
        # `groups` beside the pair for the same reason venue prints
        # flagged_entries: the DIFFERENCE is the finding. A group the stamp
        # gate deliberately declined (one distinct citekey, or a key carrying
        # two comparison years) reaches neither stamped_entries nor
        # splice_failed, so without this count it is a detection an operator
        # cannot see at all.
        "same_work": same_work_summary,
        # A bare assigned-count cannot distinguish "no same-author-same-year
        # groups existed" from "a group existed and deliberately got no
        # letters", which is the one case an operator needs to look at. The
        # counts map 1:1 onto the report keys that name the groups.
        #
        # `status` first, and for the same reason the venue summary beside it
        # carries one: WITHOUT it, an assignment that RAISED prints exactly
        # the zeros a quiet run prints, so the loudest failure this pass has
        # is the one an operator cannot see. The gate policy forbids a silent
        # failure whichever direction the gate fails in, and this pass fails
        # open by design (letters are lost, the run survives) -- which makes
        # the printed line the only place the loss surfaces at all.
        "year_suffixes": {
            "status": (report.get("year_suffixes") or {}).get("status", "not-run"),
            "assigned": (report.get("year_suffixes") or {}).get("assigned", 0),
            "overflow": len((report.get("year_suffixes") or {}).get("overflow") or []),
            "suppressed": len((report.get("year_suffixes") or {}).get("suppressed") or []),
            # The one residual shape the barrier could NOT neutralise, and
            # therefore the one a reader has to act on: a stale letter
            # this run neither derived nor could overwrite is still on disk
            # and can still license a Check-stage drop. The neutralised ones need
            # no action and stay in the report only.
            "residual_unresolved": len(
                (report.get("year_suffixes") or {}).get("residual_unresolved") or []),
        },
        "report": str(report_path),
    }))
    return 1 if report["status"] == "failed" else 0


def main() -> int:
    from dotenv import find_dotenv, load_dotenv
    load_dotenv(find_dotenv(usecwd=True), override=True)
    ap = argparse.ArgumentParser(description="Evidence barrier (the Evidence stage)")
    ap.add_argument("review_dir")
    ap.add_argument("--domains", type=int, required=True)
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--until", type=float, metavar="EPOCH",
                    help="End every network pass by a share of this time (epoch "
                         "seconds): the end of the pipeline's call on a host where "
                         "the worker dies with it")
    args = ap.parse_args()
    return execute(Path(args.review_dir), args.domains, debug=args.debug,
                   until=args.until)


if __name__ == "__main__":
    sys.exit(main())
