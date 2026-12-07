#!/usr/bin/env python3
"""Deduplicate BibTeX entries by citation key and DOI, keeping highest importance.

Also handles:
- Preferring entries with abstract over entries without
- Preserving abstract_source field
- Removing INCOMPLETE flag when merged entry has abstract
- Reporting a YEAR disagreement between two copies of one work (the merge
  goes ahead; the survivor's year is named) - see _comparison_year
- Refusing a DOI merge of two entries whose title AND first author both
  differ (`_two_works`, printed as `[DEDUPE-DOI-REFUSED]`): a database
  record can carry another work's DOI
- Refusing a same-key merge of two works from two sources whose titles
  differ (`same_key_two_works`, printed as `[DEDUPE-KEY-REFUSED]`; PL-77):
  the incoming one is re-keyed, a narrow backstop
"""

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from pybtex.database import parse_string

# Import identity/matching helpers from bib_identity (single source of truth)
_hook_dir = Path(__file__).resolve().parent.parent.parent.parent / "hooks"
sys.path.insert(0, str(_hook_dir))
from bib_identity import (title_dois_keep_apart, fallback_key,  # noqa: E402,F401
                          group_roster, is_preprint_doi, normalize_doi, same_work_year,
                          surname_roster, title_key, titles_differ_by_subtitle)
from bib_comments import is_verbatim_block  # noqa: E402
from cleaning_marker import has_marker, marker_removed_fields  # noqa: E402

sys.path.pop(0)

# Sibling module, same insert/pop idiom so a file-path load also works.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bib_fields  # noqa: E402
# The shared-DOI two-works rule (an alias; bib_build owns it), and the
# identity suffix of a re-keyed work.
from bib_build import (INSTITUTION_WORDS, doi_names_two_works,  # noqa: E402
                       same_person_same_title, suffixed_key)
# The References step's LaTeX decoder, so a brace or `\emph` variant of one
# title is one title to the same-key backstop.
from generate_bibliography import clean_bibtex_str  # noqa: E402

sys.path.pop(0)

# Alias, not a copy - pinned by tests/test_dedupe_bib.py.
_normalize_title = title_key

IMPORTANCE_ORDER = {'High': 3, 'Medium': 2, 'Low': 1}


def _print_err(line: str) -> None:
    """The default `err` sink: one line to the CURRENT sys.stderr, looked up
    at call time (a default of sys.stderr itself would bind at import, past
    any later redirect)."""
    print(line, file=sys.stderr)


def check_intra_entry_duplicates(content: str, out: Callable[[str], None] = print) -> list[str]:
    """Warn about duplicate field names within BibTeX entries.

    Lightweight safety-net check for the Build stage. Does not crash or
    fix — just prints warnings so a reader notices if upstream validation
    was bypassed.

    Uses brace-depth tracking to avoid false positives from multi-line field
    values that happen to contain 'word = text' patterns.

    Returns list of warning strings (empty if clean).
    """
    warnings = []
    lines = content.split('\n')

    current_key = None
    fields_seen: dict[str, int] = {}
    brace_depth = 0
    in_comment = False

    for line_num, line in enumerate(lines, 1):
        entry_match = re.match(r'@(\w+)\{', line, re.IGNORECASE)
        if entry_match and brace_depth == 0:
            entry_type = entry_match.group(1).lower()
            if entry_type == 'comment':
                in_comment = True
                brace_depth += line.count('{') - line.count('}')
                continue
            rest = line[entry_match.end():]
            key_match = re.match(r'([^,]+),', rest)
            if key_match:
                current_key = key_match.group(1).strip()
                fields_seen = {}
                brace_depth = line.count('{') - line.count('}')
            continue

        if in_comment:
            brace_depth += line.count('{') - line.count('}')
            if brace_depth <= 0:
                in_comment = False
                brace_depth = 0
            continue

        if current_key is None:
            continue

        if brace_depth == 1:
            field_match = re.match(r'\s*(\w+)\s*=\s*', line)
            if field_match:
                field_name = field_match.group(1).lower()
                if field_name in fields_seen:
                    msg = (
                        f"  [WARN] '{current_key}': duplicate field '{field_name}' "
                        f"(lines {fields_seen[field_name]} and {line_num})"
                    )
                    warnings.append(msg)
                    out(msg)
                else:
                    fields_seen[field_name] = line_num

        brace_depth += line.count('{') - line.count('}')

        if brace_depth <= 0:
            current_key = None
            fields_seen = {}
            brace_depth = 0

    return warnings


def _field(entry: str, name: str):
    """The FIRST field called `name` in the raw entry text, located by the
    shared scanner (bib_fields) -- braced at any depth, quoted, or bare; a
    field-shaped substring inside another value is never matched. Replaces
    the private one-level regex family this file carried for keywords,
    abstract and year_suffix. One difference from those regexes: a BARE value
    (`keywords = High`) is returned as its macro name, unexpanded, where the
    regexes skipped it -- the engine writes braced or quoted values, so this
    only reaches an agent-written @string macro."""
    return next((f for f in bib_fields.iter_fields(entry)
                 if f.name.lower() == name), None)


def _extract_keywords_value(entry: str) -> str:
    """Extract the value of the keywords field from a BibTeX entry."""
    f = _field(entry, "keywords")
    return f.value if f is not None else ''


def _comparison_year(entry: str) -> str:
    """The entry's year on the same_work_year axis ("2010a" and "2010--2011"
    compare as "2010"; a malformed or missing year is "" and never
    conflicts). Two copies of one work can disagree here: measured
    2026-09-10, `posner2010executive` (domain 2) and `posner2011executive`
    (domain 4) shared a DOI, the planner's canonical key and the prose said
    2011, and a first-wins DOI merge would have shipped only the 2010 copy -
    generate_bibliography matches on surname+year, so the citation then
    resolves to nothing and lint fails late with an unhelpful message. This
    script has no authority over which year is right, and the merge itself
    is a standing decision (tests pin that two copies of one DOI collapse
    even across a year difference), so the disagreement is REPORTED on
    stderr - both keys, both years, the survivor - for the review-assembler to
    adjudicate (the Check stage blocks on it until it does), never decided here."""
    f = _field(entry, "year")
    return same_work_year(f.value) if f is not None else ""


def _year_conflict_line(tag: str, existing: tuple, incoming: tuple,
                        survivor_key: str, merged: str, doi: str | None = None) -> str | None:
    """The stderr line for a year disagreement between two copies of one
    work, or None when there is none. `existing`/`incoming` are
    (key, comparison_year, source_bib_name). Both copies, both years, both
    source bibs and the survivor are named, so the review-assembler can fix the
    wrong domain bib without opening anything else. Printed to stderr like
    the [SUFFIX] conflict beside it (the merge lines themselves go to
    stdout): it is a warning about the merge, not part of its record."""
    (k1, y1, f1), (k2, y2, f2) = existing, incoming
    if not (y1 and y2 and y1 != y2):
        return None
    via = f" share DOI {doi}" if doi else " share one citation key"
    return (f"  [{tag}] year conflict: '{k1}' ({y1}, {f1}) and '{k2}' ({y2}, {f2}){via} - "
            f"the survivor '{survivor_key}' keeps {_comparison_year(merged)}, chosen by "
            f"abstract and importance, not by year; check it against the prose (and "
            f"CrossRef) and fix the wrong year before generating the bibliography")


def _extract_year_suffix_value(entry: str) -> str:
    """Extract the value of the year_suffix field from a BibTeX entry, or
    '' if the entry carries none."""
    f = _field(entry, "year_suffix")
    return f.value.strip() if f is not None else ''


def _extract_fulltext_file_value(entry: str) -> str:
    """The barrier-stamped `fulltext_file` value, or '' if absent."""
    f = _field(entry, "fulltext_file")
    return f.value.strip() if f is not None else ''


def _entry_key(entry_text: str) -> str:
    """Citation key parsed from a raw entry's opening line, or '' if
    unparseable. Diagnostic use only (the [SUFFIX] conflict message).

    Deliberately NOT folded onto stamp_evidence.entry_header, the shared
    version: that one keys on `[^,\\s]+`, so it rejects a whitespace-bearing
    key this one accepts, and adopting it would add a cross-module import
    to dedupe_bib for a message string. The divergence costs at most a
    degraded conflict message ("'' and 'smith2020thin'"), never a merge
    decision."""
    m = re.match(r'@\w+\{([^,]+),', entry_text)
    return m.group(1).strip() if m else ''


def _rewrite_keywords(entry: str, transform) -> str:
    """Apply `transform(value) -> value` to the keywords field's value,
    preserving its original delimiter form (braces or quotes)."""
    f = _field(entry, "keywords")
    if f is None:
        return entry
    new = transform(f.value)
    quoted = entry[f.value_start] == '"'
    rendered = f'keywords = "{new}"' if quoted else f"keywords = {{{new}}}"
    return entry[:f.name_start] + rendered + entry[f.value_end:]


def parse_importance(entry: str) -> str:
    """Extract importance level from keywords field."""
    keywords = _extract_keywords_value(entry)
    for level in ['High', 'Medium', 'Low']:
        if level in keywords:
            return level
    return 'Low'


def _rated(entry: str) -> bool:
    """Does the entry carry an importance rating? parse_importance reads a
    missing one as Low, which is right for merge priority but not for a
    report (PL-105)."""
    tokens = {t.strip() for t in _extract_keywords_value(entry).split(",")}
    return bool(tokens & {"High", "Medium", "Low"})


def upgrade_importance(entry: str, new_importance: str) -> str:
    """Replace importance level in keywords field."""
    current = parse_importance(entry)
    if current == new_importance:
        return entry
    def _swap(value: str) -> str:
        for level in ['High', 'Medium', 'Low']:
            if level in value:
                return value.replace(level, new_importance, 1)
        return value
    return _rewrite_keywords(entry, _swap)


def extract_doi(entry: str) -> str | None:
    """Extract and normalize DOI from a BibTeX entry.

    Normalization is bib_identity.normalize_doi, shared with metadata_cleaner,
    generate_bibliography and stamp_evidence - an inline
    prefix list here used to miss `doi:` and bare `doi.org/`, so the same DOI
    keyed two different ways across the pipeline.
    """
    f = _field(entry, "doi")
    if f is None or not f.value.strip():
        return None
    return normalize_doi(f.value.strip())


def _doi_kind(entry: str) -> str | None:
    """"preprint" (`bib_identity.is_preprint_doi`), "published" (any other
    DOI) or None (no DOI): merge_entries' rule 1."""
    doi = extract_doi(entry)
    if not doi:
        return None
    return "preprint" if is_preprint_doi(doi) else "published"


def has_abstract(entry: str) -> bool:
    """Check if entry has a non-empty abstract field."""
    f = _field(entry, "abstract")
    if f is None:
        return False
    return len(f.value.strip()) > 10  # Filter out trivial abstracts


def has_incomplete_flag(entry: str) -> bool:
    """Check if entry has INCOMPLETE in keywords."""
    keywords = _extract_keywords_value(entry)
    return 'INCOMPLETE' in keywords


def remove_incomplete_flag(entry: str) -> str:
    """Remove INCOMPLETE and no-abstract flags from keywords field only."""
    def _strip_tokens(value: str) -> str:
        value = re.sub(r',?\s*INCOMPLETE\s*,?', ',', value)
        value = re.sub(r',?\s*no-abstract\s*,?', ',', value)
        value = re.sub(r',\s*,', ',', value)
        return value.strip(', ')
    return _rewrite_keywords(entry, _strip_tokens)


def _has_verified_fulltext(entry: str) -> bool:
    """The barrier stamped this copy EVIDENCE-FULLTEXT and it names its text
    (see merge_entries, rule 0)."""
    tokens = {t.strip() for t in _extract_keywords_value(entry).split(",")}
    return "EVIDENCE-FULLTEXT" in tokens and bool(_extract_fulltext_file_value(entry))


def merge_entries(entry1: str, entry2: str, *,
                  err: Callable[[str], None] = _print_err) -> tuple[str, str, int]:
    """
    Merge duplicate entries, preferring one with abstract and higher importance.

    Priority:
    0. Entry with a verified full text (if only one has it; PL-58)
    1. Entry with a publisher's DOI over one with a preprint's DOI
       (`bib_identity.is_preprint_doi`; PL-102): the published version is
       the one a review cites
    2. Entry with abstract (if only one has it)
    3. Entry with higher importance (if both have or lack abstract)

    Rule 0 exists because an EVIDENCE-FULLTEXT grant is bound to the
    identity the barrier verified (DOI, title, authors, year): a survivor
    with another identity -- the arXiv copy of a book chapter, or a DOI where
    the full-text copy had none -- cannot keep it, and the re-stamp reports
    `[FULLTEXT-LOST] ...: identity changed`. The abstract rule alone lost
    two full texts that way in one run (ai-and-the-future-state, 2026-11-30).
    "Verified full text" is the barrier's own stamp: the EVIDENCE-FULLTEXT
    token in keywords AND a `fulltext_file` field. The field alone is not
    enough, since a merge chain copies it up onto an earlier survivor that
    was never verified against that text. Nothing here grants the tier: the
    re-stamp re-verifies it. The losing copy's abstract is not carried: the
    writers read the domain bibs before Build, and the tier, not the
    abstract, decides what prose may claim.

    Returns:
        Tuple of (merged_entry, merge_reason, winner) where winner is 1 or 2.
    """
    has_abstract_1 = has_abstract(entry1)
    has_abstract_2 = has_abstract(entry2)
    importance_1 = parse_importance(entry1)
    importance_2 = parse_importance(entry2)
    fulltext_1 = _has_verified_fulltext(entry1)
    fulltext_2 = _has_verified_fulltext(entry2)

    reason = ""
    winner = 1

    if fulltext_1 != fulltext_2:
        winner = 1 if fulltext_1 else 2
        base = entry1 if fulltext_1 else entry2
        other = importance_2 if fulltext_1 else importance_1
        mine = importance_1 if fulltext_1 else importance_2
        reason = "kept entry with verified full text"
        if IMPORTANCE_ORDER.get(other, 0) > IMPORTANCE_ORDER.get(mine, 0):
            base = upgrade_importance(base, other)
            reason += f", upgraded to {other}"
    elif {_doi_kind(entry1), _doi_kind(entry2)} == {"preprint", "published"}:
        winner = 1 if _doi_kind(entry1) == "published" else 2
        base = entry1 if winner == 1 else entry2
        mine, other = (importance_1, importance_2) if winner == 1 else (importance_2, importance_1)
        reason = "kept the published version over the preprint"
        if IMPORTANCE_ORDER.get(other, 0) > IMPORTANCE_ORDER.get(mine, 0):
            base = upgrade_importance(base, other)
            reason += f", upgraded to {other}"
    elif has_abstract_2 and not has_abstract_1:
        base = entry2
        winner = 2
        reason = "preferred entry with abstract"
        if IMPORTANCE_ORDER.get(importance_1, 0) > IMPORTANCE_ORDER.get(importance_2, 0):
            base = upgrade_importance(base, importance_1)
            reason += f", upgraded to {importance_1}"
    elif has_abstract_1 and not has_abstract_2:
        base = entry1
        winner = 1
        reason = "kept entry with abstract"
        if IMPORTANCE_ORDER.get(importance_2, 0) > IMPORTANCE_ORDER.get(importance_1, 0):
            base = upgrade_importance(base, importance_2)
            reason += f", upgraded to {importance_2}"
    else:
        # Both have abstract or neither has it — use importance
        if IMPORTANCE_ORDER.get(importance_2, 0) > IMPORTANCE_ORDER.get(importance_1, 0):
            base = entry2
            winner = 2
            reason = f"upgraded importance to {importance_2}"
        else:
            base = entry1
            winner = 1
            # Before the annotator runs (Merge), no entry carries a rating.
            reason = f"kept existing ({importance_1 if _rated(entry1) else 'not rated'})"

    # A field the LOSER's cleaner verdict removed must not ship
    # via the winner's unchecked copy - strip it and record the verdict.
    # Deliberate decision (strip-always): the
    # loser's positive evidence of unverifiability outweighs the winner's
    # silence - entry text cannot distinguish "cleaned, field survived
    # verified" from "never cleaned" (a marker exists only when changes were
    # made), and a marker records field NAMES only. Rendered References
    # degrade gracefully without these fields (the title pass handles a
    # missing booktitle).
    loser = entry2 if winner == 1 else entry1
    loser_removed = set(marker_removed_fields(_extract_keywords_value(loser)))
    if loser_removed:
        base, failed = _remove_fields_text(base, loser_removed)
        if failed:
            err("  [DEDUPE] warning: could not strip cleaner-flagged "
                + ", ".join(sorted(failed))
                + " (malformed entry); the field ships UNVETTED")
        applied = loser_removed - failed
        if applied:
            base = _fold_removals_into_marker(base, applied)
            reason += f", dropped cleaner-flagged {', '.join(sorted(applied))}"

    # Remove INCOMPLETE flag if merged entry has abstract
    if has_abstract(base) and has_incomplete_flag(base):
        base = remove_incomplete_flag(base)
        reason += ", removed INCOMPLETE flag"

    # Carry the Chicago letter forward. Unlike venue_status,
    # losing year_suffix here means the rendered References stops matching
    # prose that already cites the lettered form ("2010a"). Every duplicate
    # copy normally carries the same letter (the barrier assigns it once,
    # over the union of every domain bib), but a per-entry stamping
    # failure, a legacy/hand-edited bib, an entry added after the barrier,
    # or an identity disagreement between the barrier and dedupe can break
    # that. Read the winner's suffix from `base` (not the raw winner text):
    # base is what actually ships, and a prior step in this function (the
    # loser-flagged-field strip above) could in principle have already
    # removed it. Resolved pairwise so a merge CHAIN (3+ domain copies
    # folded in one pair at a time) composes correctly: `base` already
    # carries whatever an earlier step in the chain decided, so a later
    # disagreement is caught against that, not silently overwritten. WHICH
    # letter survives such a chain does depend on merge order (i.e. on the
    # literature-domain-*.bib glob order) - measured over all six orderings
    # of a 3-copy disagreement; the conflict is reported in every one of
    # them, so the ambiguity is never silent.
    loser_text = entry2 if winner == 1 else entry1
    winner_suffix = _extract_year_suffix_value(base)
    loser_suffix = _extract_year_suffix_value(loser_text)
    if winner_suffix and loser_suffix and winner_suffix != loser_suffix:
        winner_key = _entry_key(entry1 if winner == 1 else entry2)
        loser_key = _entry_key(loser_text)
        err(
            f"  [SUFFIX] conflict: '{winner_key}' and '{loser_key}' carry "
            f"'{winner_suffix}' and '{loser_suffix}' - keeping "
            f"'{winner_suffix}', not picking one")
    elif not winner_suffix and loser_suffix:
        # No `blocked` guard here, unlike _union_substantive_fields_text
        # beside it: "year_suffix" is outside metadata_cleaner's
        # CLEANABLE_FIELDS, and the cleaner only ever removes a field in
        # that set, so no cleaner verdict can name it and this copy-up
        # cannot resurrect a removed field. Extending CLEANABLE_FIELDS to
        # cover year_suffix would make that guard necessary here.
        base = _insert_field_text(base, "year_suffix", loser_suffix)
        reason += f", copied year_suffix '{loser_suffix}' from loser"

    # Carry the barrier's `fulltext_file` the same way, so all three merge
    # passes get it: the field names the text an EVIDENCE-FULLTEXT stamp was
    # granted from, and the re-stamp (restamp_merged) and check_quotes.py
    # both need it on the survivor. Winner lacks it -> take the loser's;
    # both carry different values -> keep the winner's and say so. Nothing
    # here grants the tier: the re-stamp re-verifies the named text's hash
    # and the merged identity before it does.
    winner_ft = _extract_fulltext_file_value(base)
    loser_ft = _extract_fulltext_file_value(loser_text)
    if winner_ft and loser_ft and winner_ft != loser_ft:
        err(
            f"  [FULLTEXT] conflict: '{_entry_key(entry1 if winner == 1 else entry2)}' "
            f"and '{_entry_key(loser_text)}' name '{winner_ft}' and '{loser_ft}' - "
            f"keeping '{winner_ft}'")
    elif not winner_ft and loser_ft:
        base = _insert_field_text(base, "fulltext_file", loser_ft)
        reason += ", copied fulltext_file from loser"

    # The barrier's `status_notice` (PL-39) is NOT carried: it was derived
    # for the survivor's own DOI and identity, so the survivor keeps its own
    # field as is and a loser's is dropped -- copying one up could put a
    # retraction on a different record. A loser whose field differed is
    # named, so the dropped status fact is never silent.
    winner_sn = (_field(base, "status_notice").value.strip()
                 if _field(base, "status_notice") is not None else "")
    loser_sn = (_field(loser_text, "status_notice").value.strip()
                if _field(loser_text, "status_notice") is not None else "")
    if loser_sn and loser_sn != winner_sn:
        err(
            f"  [STATUS] '{_entry_key(entry1 if winner == 1 else entry2)}' keeps "
            f"status_notice '{winner_sn or 'none'}'; dropped '{loser_sn or 'none'}' "
            f"from '{_entry_key(loser_text)}'")

    return base, reason, winner


# Substantive fields a survivor UNIONs in from a loser.
# Keep byte-identical to generate_bibliography._SUBSTANTIVE_FIELDS (the two
# scripts do not import each other by design; pinned by
# tests/test_dedupe_bib.py::TestSubstantiveFieldsIncludeContext).
#
# Two barrier-stamped fields are deliberately NOT here, for opposite reasons.
# venue_status: _union_substantive_fields_text copies any listed field the
# winner lacks with no coupling to which field justifies which, so listing it
# would let a flagged loser's verdict travel onto a survivor whose journal is
# a different venue entirely (merge_entries picks the winner on
# abstract-presence and importance, never on this tuple). year_suffix: its
# job is NOT done once the writers have read the domain bibs -- losing it in
# a merge breaks a rendered References that prose already cites by letter
# ("2010a") -- so merge_entries carries it forward with its own explicit
# policy (unanimous -> keep; winner missing, loser has it -> copy up; they
# disagree -> warn and change nothing) rather than through this union.
_SUBSTANTIVE_FIELDS = (
    "journal", "booktitle", "volume", "number", "pages",
    "publisher", "doi", "url", "abstract", "sep_context", "iep_context",
)


# What one version of a work may give another: never its venue, numbers,
# pages, DOI or URL (PL-102).
_VERSION_FREE_FIELDS = ("abstract", "sep_context", "iep_context")


def _roster(entry_text: str) -> tuple[str, ...]:
    """`bib_identity.surname_roster` of one raw entry."""
    author, editor = _field(entry_text, "author"), _field(entry_text, "editor")
    return surname_roster(author.value if author else "", editor.value if editor else "")


def _absorb(merged_from: dict, survivor_id: tuple, loser_id: tuple) -> None:
    """Transfer the loser's accumulated contributors to the survivor,
    transitively: everything the loser had absorbed now belongs to the
    survivor, plus the loser itself. Entry ids are (bib_filename, key)."""
    if loser_id == survivor_id:
        return
    absorbed = merged_from.pop(loser_id, set())
    merged_from.setdefault(survivor_id, set())
    merged_from[survivor_id] |= absorbed | {loser_id}


def _entry_fields(entry_text: str) -> dict:
    """Parse an entry's fields with pybtex (robust to quoted values and nested
    braces). Returns a lowercase-keyed field->value dict, or {} on parse
    failure."""
    try:
        db = parse_string(entry_text, "bibtex")
    except Exception:
        return {}
    for _key, entry in db.entries.items():
        return {name.lower(): val for name, val in entry.fields.items()}
    return {}


def _assignment_start_re(field: str) -> re.Pattern:
    """Textual `field = ` finder, case-insensitive, word-bounded so `author`
    doesn't match inside `coauthor`. Used only on the tail of an entry the
    structural scan could not trust (_remove_fields_text), where "is the
    name mentioned at all" is the most that can honestly be asked."""
    # Identifier boundary in bib_fields' terms (a name may start with `-`,
    # where `\b` would see no boundary after whitespace).
    return re.compile(r"""(?<![^\s"#%'(),={}])""" + re.escape(field) + r'\s*=\s*',
                      re.IGNORECASE)


def _remove_fields_text(entry_text: str, fields: set[str]) -> tuple[str, set[str]]:
    """Surgically remove `fields` from a raw BibTeX entry - no pybtex
    round-trip. A full parse + reserialize reinterprets a single-braced
    corporate author (`author = {National Research Council}`) as a person
    name and rewrites it on output (`author = "Council, National Research"`)
    - the first place this file would WRITE a reinterpreted name back into
    shipped text. Nothing but the removed field is touched.

    Fields are located structurally (bib_fields): a field-name-shaped
    substring inside ANOTHER field's value (`abstract = {We discuss pages =
    12}`) is not a field and cannot be mistaken for one. Until 2026-09-03 the
    locator was a textual `\\bpages\\s*=` search that could not tell the two
    apart, and the remover REFUSED whenever such a string was still findable
    after a removal - shipping the flagged field, loudly, rather than risk
    cutting into an abstract. That trade-off protected against a confusion
    the structural locator does not have, so it was unpinned.

    Returns (new_text, failed): `failed` is the subset of `fields` whose
    assignment IS present but cannot be removed safely, so the field ships
    (loudly, see merge_entries) rather than be guessed at:
      * a `name =` for it sits at or past the point the scan stopped
        trusting the text (an unclosed value or block) - checked whether or
        not a trusted occurrence was also found, so the marker never claims
        a removal while another assignment of the name stands; or
      * it is written with no readable value at all (`pages = ,`); or
      * its value's closing brace is the entry's own closer (`pages =
        {1,\\n}`) - removing it would leave unparseable text.
    A field entirely absent from the entry is not a failure; it is simply
    skipped (nothing ships either way).

    Balanced braces are AUTHORITATIVE, here as for pybtex and the renderer:
    `pages = {1--10,\\n  journal = {Mind}},` is one pages value that happens
    to contain "journal = {Mind}", and removing pages removes it whole.
    Two textual guards from the old remover are gone. One reverted whenever
    a KNOWN neighbour's `name =` string vanished - it was reacting to text
    inside the removed value, not to a field, and a heuristic replacement
    (refuse on a line-initial assignment inside the value) proved both too
    narrow (a same-line swallow escaped it) and too broad (wrapped prose
    tripped it). The other refused whenever a `name =` string for the field
    was still findable ANYWHERE afterwards, conflating prose inside another
    value (`abstract = {We discuss pages = 12}`) with an assignment and
    shipping a flagged field for no protective reason. Unpinned 2026-09-03."""
    out = entry_text
    failed: set[str] = set()
    for f in fields:
        name = f.lower()
        present, stop, unreadable = bib_fields.scan(out)
        in_tail = stop is not None and _assignment_start_re(f).search(out, stop)
        no_value = any(n.lower() == name for n, _i in unreadable)
        matches = [x for x in present if x.name.lower() == name]
        if in_tail or no_value or any(_swallows_entry_closer(out, m) for m in matches):
            failed.add(f)   # present in some form, not safely removable
            continue
        for m in reversed(matches):   # absent -> no matches -> no-op
            out = bib_fields.remove_field(out, m)
    return out.strip(), failed


def _swallows_entry_closer(text: str, field) -> bool:
    """Does nothing but whitespace follow the value -- i.e. its closing brace
    is the last thing in the text, the position a well-formed entry's own
    closer holds (`pages = {1,\\n}`)? Removing such a field would leave
    `@article{x,` -- the one shape where reading balanced braces as
    authoritative produces UNPARSEABLE output. A well-formed entry's last
    non-blank character is its closer, not a value's, so this never fires on
    one; it can only fire on text pybtex already rejects."""
    return field.value_end >= len(text.rstrip())


def _fold_removals_into_marker(entry_text: str, removed: set[str]) -> str:
    """Extend the entry's METADATA_CLEANED marker with `removed` names so the
    verdict travels with the merged entry. Creates the marker (and a keywords
    field) when absent."""
    if not removed:
        return entry_text
    current = _extract_keywords_value(entry_text)
    already = marker_removed_fields(current)
    to_add = sorted(set(removed) - set(already))
    if not to_add:
        return entry_text
    if has_marker(current):
        # Append names to the existing marker's change list (marker is
        # always the keywords tail - MARKER_STRIP_RE contract).
        new_value = current.rstrip() + ", " + ", ".join(to_add)
        return _rewrite_keywords(entry_text, lambda _v: new_value)
    marker = "METADATA_CLEANED: " + ", ".join(to_add)
    if current:
        return _rewrite_keywords(
            entry_text, lambda v: v.rstrip().rstrip(",") + ", " + marker)
    # No keywords field at all: insert one.
    return _insert_field_text(entry_text, "keywords", marker)


def _title_year_surname(entry_text: str) -> tuple[str, str, str] | None:
    """(title, year, first-author surname) of one raw entry, or None when
    pybtex cannot read it. The surname is pybtex's own name split (prelast +
    last), which generate_bibliography also uses; editors stand in for
    authors."""
    try:
        db = parse_string(entry_text, "bibtex")
    except Exception:
        return None
    entry = None
    for _key, e in db.entries.items():
        entry = e
        break
    if entry is None:
        return None
    persons = entry.persons.get("author", []) or entry.persons.get("editor", [])
    surname = ""
    if persons:
        surname = " ".join(persons[0].prelast_names + persons[0].last_names)
    return (entry.fields.get("title", "") or "", entry.fields.get("year", "") or "", surname)


def _fallback_key(entry_text: str) -> tuple[str, str, str] | None:
    """Title-axis dedup key: (normalized_title, year, first-author surname),
    built by bib_identity.fallback_key."""
    parts = _title_year_surname(entry_text)
    return fallback_key(*parts) if parts else None


def _two_works(a_text: str, b_text: str) -> bool:
    """Do two raw entries sharing a DOI describe two works
    (`bib_build.doi_names_two_works`)?"""
    a, b = _title_year_surname(a_text), _title_year_surname(b_text)
    if a is None or b is None:
        return False
    return doi_names_two_works(a[0], a[2], b[0], b[2])


def same_key_two_works(a_text: str, b_text: str) -> bool:
    """Do two raw entries under ONE citation key describe two works? Only
    when both titles are present and, decoded from LaTeX
    (`clean_bibtex_str`), agree neither under `title_key` nor under
    `titles_differ_by_subtitle`, and the two do not carry one DOI. One key
    already implies one surname, year and first title word
    (`bib_build.derive_key`), so the title is the one axis left; an
    unreadable entry or a missing title is no evidence of two works (False:
    the merge goes ahead, as before). A NARROW backstop (PL-77): two
    editions with one title still merge.

    The two guards past the title rule are measured: over the 46 local
    reviews (2026-12-04) the raw-title rule refused 26 cross-domain pairs,
    23 of them one work (`{P}sychology` against `Psychology`, an `\\emph`
    title, one shared DOI); decoded and DOI-guarded it refuses 3, each two
    works. A shared DOI with one surname is one work under the DOI pass's
    own rule too (`doi_names_two_works`)."""
    a, b = _title_year_surname(a_text), _title_year_surname(b_text)
    if a is None or b is None:
        return False
    ta, tb = clean_bibtex_str(a[0]), clean_bibtex_str(b[0])
    if not (title_key(ta) and title_key(tb)):
        return False
    doi_a, doi_b = extract_doi(a_text), extract_doi(b_text)
    if doi_a and doi_a == doi_b:
        return False
    return not (title_key(ta) == title_key(tb) or titles_differ_by_subtitle(ta, tb))


# The one `@type{key,` header pattern (the core's split and `_rekey`).
_HEADER_RE = re.compile(r'@(\w+)\{([^,]+),')
# The re-key's suffix lengths: the identity suffix, then the residual one.
_SPLIT_DIGITS = (6, 12)


def _rekey(entry_text: str, key: str) -> str:
    """The entry with its `@type{key,` header (the first one) naming `key`."""
    return _HEADER_RE.sub(lambda m: f"@{m.group(1)}{{{key},", entry_text, count=1)


def _split_key(key: str, entry_text: str, seen: dict) -> str:
    """The key a refused same-key copy takes: `suffixed_key(key,
    title_key(title))`, 6 hex digits, then 12 while that key is occupied
    (compared case-insensitively, as BibTeX compares keys). Both occupied
    raises ValueError: the run fails closed rather than guess."""
    parts = _title_year_surname(entry_text)
    salt = title_key(parts[0] if parts else "")
    taken = {k.lower() for k in seen}
    for digits in _SPLIT_DIGITS:
        new = suffixed_key(key, salt, digits=digits)
        if new.lower() not in taken:
            return new
    raise ValueError(f"dedupe: no free key to split '{key}' ({new} is taken)")


def _insert_field_text(entry_text: str, field: str, value: str) -> str:
    """Insert `field = {value},` immediately after the entry's opening line
    (`@type{key,`). The opening line is never inside a field value, so a
    multi-line value can't swallow the insertion."""
    lines = entry_text.split("\n")
    for i, line in enumerate(lines):
        if re.match(r'\s*@\w+\s*\{', line):
            indent = "  "
            for j in range(i + 1, len(lines)):
                body = lines[j].strip()
                if body and not body.startswith("}"):
                    m = re.match(r'^(\s*)', lines[j])
                    if m and m.group(1):
                        indent = m.group(1)
                    break
            stripped = lines[i].rstrip()
            if not stripped.endswith(","):
                stripped += ","
            lines[i] = stripped
            lines.insert(i + 1, f"{indent}{field} = {{{value}}},")
            return "\n".join(lines)
    return entry_text


def _union_substantive_fields_text(winner_text: str, loser_text: str,
                                   fields=None) -> str:
    """Union the loser's substantive fields into the winner's text: insert
    every field in `fields` (default _SUBSTANTIVE_FIELDS) the loser has and
    the winner lacks. A preprint and its published version share only
    _VERSION_FREE_FIELDS: the preprint's venue, pages or URL would make a
    hybrid citation (PL-102).
    Field extraction uses pybtex so quoted/nested-brace values are
    handled."""
    winner_fields = _entry_fields(winner_text)
    loser_fields = _entry_fields(loser_text)
    blocked = set(marker_removed_fields(_extract_keywords_value(winner_text))) \
        | set(marker_removed_fields(_extract_keywords_value(loser_text)))
    out = winner_text
    for f in (_SUBSTANTIVE_FIELDS if fields is None else fields):
        if f in blocked:
            continue
        w = (winner_fields.get(f) or "").strip()
        l = (loser_fields.get(f) or "").strip()
        if not w and l:
            out = _insert_field_text(out, f, loser_fields[f])
            winner_fields[f] = loser_fields[f]
    return out


def _join(seen: dict[str, str], existing_key: str, key: str, pass_: str, why: str, *,
          origin: dict[str, tuple] | None, merged_from: dict[tuple, set] | None,
          remaps: dict[str, str] | None, events: list | None,
          out: Callable[[str], None], err: Callable[[str], None]) -> tuple[str, str]:
    """Join two entries of `seen` (`existing_key` came first): merge_entries
    picks the winner (abstract-preference, then importance), the winner
    UNIONs in every substantive field the loser had and it lacked
    (merge_entries alone is winner-take-all), and the loser leaves `seen`;
    the survivor keeps its place. Records the remap, the `(pass_, winner,
    loser, reason)` event and the absorption, as far as the trackers are
    given. Returns `(survivor key, loser key)`. The title and page passes'
    one merge step."""
    merged, reason, winner = merge_entries(seen[existing_key], seen[key], err=err)
    survivor, loser = (key, existing_key) if winner == 2 else (existing_key, key)
    version_pair = {_doi_kind(seen[survivor]), _doi_kind(seen[loser])} == {"preprint", "published"}
    merged = _union_substantive_fields_text(
        merged, seen[loser], _VERSION_FREE_FIELDS if version_pair else _SUBSTANTIVE_FIELDS)
    out(f"  [DEDUPE-{pass_.upper()}] '{key}' and '{existing_key}' {why} - "
        f"keeping '{survivor}' ({reason})")
    del seen[loser]
    seen[survivor] = merged
    if remaps is not None:
        remaps[loser] = survivor
    if events is not None and origin is not None:
        events.append((pass_, origin[survivor], origin[loser], reason))
    if origin is not None and merged_from is not None:
        _absorb(merged_from, origin[survivor], origin.pop(loser))
    return survivor, loser


def _page_title(entry_text: str) -> str:
    """The page pass's title key: `title_key` of the LaTeX-decoded title,
    or "" when it is missing or unreadable."""
    parts = _title_year_surname(entry_text)
    return title_key(clean_bibtex_str(parts[0])) if parts else ""


def _named_first_author(entry_text: str) -> str | None:
    """The first author of a page entry when it is a named person: given and
    family names, unbraced, no institution word (`Jane Smith`, not `OpenAI`,
    `{Google DeepMind}` or `OpenAI Team`'s one-word family). Else None."""
    try:
        db = parse_string(entry_text, "bibtex")
    except Exception:
        return None
    for _key, e in db.entries.items():
        persons = e.persons.get("author", [])
        if not persons:
            return None
        p = persons[0]
        name = str(p)
        if not (p.first_names and p.last_names) or "{" in name:
            return None
        if INSTITUTION_WORDS & set(re.findall(r"[^\W\d_]+", name.lower())):
            return None
        return name
    return None


def _pages_link(a: tuple, b: tuple) -> bool:
    """Do two pages `(own, final)` name one address? Their own URLs meet, or
    one's own URL is where the other's fetch ended (a redirect to a URL a
    record was found at). Two final URLs alone never link: a dead link, a
    paywall or a consent wall sends many documents to one landing page."""
    return bool(a[0] & b[0] or a[0] & b[1] or a[1] & b[0])


def dedupe_by_page(
    seen: dict[str, str],
    origin: dict[str, tuple],
    merged_from: dict[tuple, set],
    remaps: dict[str, str],
    pages: dict[tuple, tuple],
    *,
    events: list,
    out: Callable[[str], None] = print,
    err: Callable[[str], None] = _print_err,
) -> list[str]:
    """The page pass (PL-91): one web page under two keys. The title pass
    cannot join it: a web page often has no year and no author, so it has
    no fallback key.

    `pages` maps an input identity to its page, `(own, final)`: two sets of
    comparison URLs, the caller's (Merge: the record's URL and its
    capture's `url`, and the capture's `final_url`, each
    `web_evidence.normalize_url`ed). Only an entry whose OWN identity is a
    page takes part: one that absorbed a page in an earlier pass is not
    one (its title may be another record's).

    Two entries link when their pages link (`_pages_link`) and their title
    keys are equal and non-empty (exactly: a subtitle could bridge two works
    through a shorter title). The pass takes the connected groups of that
    relation over all eligible entries at once, so the input order decides
    no membership. A group is joined only when it is settled: every two of
    its entries link directly (a third record cannot chain two others, say
    one fetched at the login page two redirects end on), and its entries
    carry at most one DOI, at most one year and no two named first authors
    who are not one person (`_named_first_author`), and one own address (a
    record's URL or its capture's `url`) is in every entry's page. Any other group is joined
    not at all (`[DEDUPE-PAGE-AMBIGUOUS]`). A settled group is joined entry
    by entry in `seen` order, merge_entries picking each winner (`_join`).
    Mutates `seen` in place; returns removed keys."""
    eligible: list[tuple[str, tuple, str]] = []
    for key in seen:
        page = pages.get(origin[key])
        title = _page_title(seen[key])
        if page is not None and title and (page[0] or page[1]):
            eligible.append((key, page, title))
    parent = list(range(len(eligible)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, (_k, pa, ta) in enumerate(eligible):
        for j in range(i + 1, len(eligible)):
            _kb, pb, tb = eligible[j]
            if ta == tb and _pages_link(pa, pb):
                parent[find(j)] = find(i)
    page_of = {key: page for key, page, _t in eligible}
    comps: dict[int, list[str]] = {}
    for i, (key, _p, _t) in enumerate(eligible):
        comps.setdefault(find(i), []).append(key)
    dupes: list[str] = []
    for keys in comps.values():
        if len(keys) < 2:
            continue
        dois = {d for d in (extract_doi(seen[k]) for k in keys) if d}
        years = {y for y in (_comparison_year(seen[k]) for k in keys) if y}
        clique = all(_pages_link(page_of[a], page_of[b])
                     for i, a in enumerate(keys) for b in keys[i + 1:])
        # One address every page reached that some record was found at: a
        # ring of redirects (a->b, b->c, c->a) links every pair yet names
        # no URL the joined work could cite.
        shared = (frozenset.intersection(*(page_of[k][0] | page_of[k][1] for k in keys))
                  & frozenset().union(*(page_of[k][0] for k in keys)))
        # Two named people as first authors are two works (two "Editor's
        # Note" captures of one /latest URL); an organisation or a one-word
        # name is too noisy to veto on.
        people = [p for p in (_named_first_author(seen[k]) for k in keys) if p]
        two_people = any(not same_person_same_title(a, b)
                         for i, a in enumerate(people) for b in people[i + 1:])
        if len(dois) > 1 or len(years) > 1 or two_people or not clique or not shared:
            why = ("two DOIs" if len(dois) > 1 else "two years" if len(years) > 1
                   else "two named first authors" if two_people
                   else "a pair that links only through another" if not clique
                   else "no own address every page shares")
            out("  [DEDUPE-PAGE-AMBIGUOUS] " + ", ".join(f"'{k}'" for k in keys)
                + f" link as one page but carry {why}: joined none")
            continue
        survivor = keys[0]
        for key in keys[1:]:
            survivor, loser = _join(seen, survivor, key, "page", "are one page",
                                    origin=origin, merged_from=merged_from, remaps=remaps,
                                    events=events, out=out, err=err)
            dupes.append(loser)
    return dupes


def dedupe_by_title_key(
    seen: dict[str, str],
    origin: dict[str, tuple] | None = None,
    merged_from: dict[tuple, set] | None = None,
    remaps: dict[str, str] | None = None,
    *,
    events: list | None = None,
    out: Callable[[str], None] = print,
    err: Callable[[str], None] = _print_err,
) -> list[str]:
    """Third dedup pass: catch same-work duplicates that share no DOI, keyed on
    (normalized_title, year, first-author surname). Winner via merge_entries()
    (abstract-preference, then importance); the survivor then UNIONs in any
    substantive field the loser had and it lacked (merge_entries alone is
    winner-take-all). DOI identity is tracked per GROUP:
    a merge is refused when the two groups' DOI sets name two works
    (`bib_identity.title_dois_keep_apart`): a preprint and its published
    version, one DOI of each kind and one roster of surnames, join (PL-102).
    ACCEPTED RESIDUAL: the pass streams, so a preprint beside TWO publisher
    copies of one title, year and roster joins whichever comes first; three
    such works in one year have not been seen.
    (The DOI pass's `_two_works` guard has no twin here: entries merged by
    title key already share their title and first-author surname.)
    Given names are not compared: two people who share a surname, a title
    and a year are one work (docs/known-limitations.md, accepted).
    Mutates `seen` in place; returns removed keys.

    When `origin`/`merged_from` are given (see deduplicate_bib), contributor
    tracking is maintained across merges: the removed key's provenance is
    absorbed transitively into the survivor's. When `remaps` is given, each
    merge records `removed key -> surviving key` in it (see format_key_remaps).
    When `events` and `origin` are given, each merge appends
    `("title", winner identity, loser identity, reason)` (see DedupeOutcome);
    `events` without `origin` raises ValueError, since an event names
    identities only `origin` holds.
    """
    if events is not None and origin is None:
        raise ValueError("dedupe_by_title_key: events needs origin (events name identities)")
    seen_titles: dict[tuple, str] = {}
    group_dois: dict[str, set] = {}
    group_rosters: dict[str, set] = {}   # every member's surname roster
    title_dupes: list[str] = []
    for key, entry in list(seen.items()):
        if key not in seen:  # already removed as a loser earlier this pass
            continue
        fkey = _fallback_key(entry)
        if fkey is None:
            continue
        doi = extract_doi(entry)
        new_dois = {doi} if doi else set()
        if fkey in seen_titles:
            existing_key = seen_titles[fkey]
            existing_dois = group_dois.get(existing_key, set())
            # DOI sets that name two works (title_dois_keep_apart): keep both.
            existing_rosters = group_rosters.get(existing_key, set())
            if title_dois_keep_apart(new_dois, _roster(entry), existing_dois,
                                     group_roster(existing_rosters)):
                continue
            survivor, loser = _join(seen, existing_key, key, "title", "share title-key",
                                    origin=origin, merged_from=merged_from, remaps=remaps,
                                    events=events, out=out, err=err)
            seen_titles[fkey] = survivor
            group_dois.pop(loser, None)
            group_dois[survivor] = existing_dois | new_dois
            group_rosters.pop(loser, None)
            group_rosters[survivor] = existing_rosters | {_roster(entry)}
            title_dupes.append(loser)
        else:
            seen_titles[fkey] = key
            group_dois[key] = new_dois
            group_rosters[key] = {_roster(entry)}
    return title_dupes


def format_key_remaps(remaps: dict[str, str]) -> list[str]:
    """One `[KEY-REMAP] <removed> -> <survivor>` line per removed key, sorted.

    `remaps` maps each key removed by a DOI or title merge to the key that
    absorbed it. Chains are resolved transitively (a->b then b->c yields
    a->c and b->c), so a reader holding ANY removed key finds the key that is
    actually in the output. Empty when nothing was remapped.
    """
    lines = []
    for removed in sorted(remaps):
        final = remaps[removed]
        hops = 0
        while final in remaps and hops <= len(remaps):  # hops: cycle backstop
            final = remaps[final]
            hops += 1
        lines.append(f"[KEY-REMAP] {removed} -> {final}")
    return lines


@dataclass
class DedupeOutcome:
    """Everything one dedupe run decided, before anything is written.

    `comments` are the verbatim blocks, in input order; `seen` maps each
    surviving key to its merged (and, given a report, re-stamped) text, in
    output order. An entry's IDENTITY is `(source, key)` -- a key is unique
    only within one source. `origin` maps a surviving key to the identity
    whose text survived under it; `merged_from` maps a surviving identity to
    every identity absorbed into it. `remaps` maps a key removed by a DOI or
    title merge to the key that absorbed it (one hop; format_key_remaps
    resolves chains). `duplicates` lists removed keys, same-key copies
    included, in pass order.

    `survivor_of` maps EVERY input identity to its final survivor's identity,
    transitively (A absorbed into B, B into C: A and B both map to C); a
    survivor maps to itself. Verbatim blocks and headerless chunks have no
    identity and are not in it; two same-key entries of one source share one
    identity. `events` lists every merge in the order it happened, as
    `(pass, winner, loser, reason)`: `pass` is "key", "doi", "page" or "title",
    `winner`/`loser` are identities and `reason` is merge_entries' reason. A
    refused merge is no event.

    `refused` lists every refused same-key merge (PL-77) in order, as
    `(identity, new_key)`: the incoming copy's identity, which keeps its
    ORIGINAL key (attestations and captures are found by it), and the key it
    was re-keyed to in `seen`. Its `origin[new_key]` is that identity (or a
    later same-work copy that won the merge into it). A refused copy is
    neither a duplicate nor a remap.
    """
    comments: list[str]
    seen: dict[str, str]
    origin: dict[str, tuple]
    merged_from: dict[tuple, set]
    remaps: dict[str, str]
    duplicates: list[str]
    survivor_of: dict[tuple, tuple]
    events: list[tuple[str, tuple, tuple, str]]
    refused: list[tuple[tuple, str]]


def dedupe_entries(
    chunks: Iterable[tuple[str, str]],
    *,
    evidence_report: Path | None = None,
    pages: dict[tuple, tuple] | None = None,
    out: Callable[[str], None] = print,
    err: Callable[[str], None] = _print_err,
) -> DedupeOutcome:
    """The one owner of identity and merge priority: deduplicate BibTeX text.
    It writes no file, and reads none except, when `evidence_report` is
    given, the report and the files that report names (captures, stored
    full texts; see restamp_merged).

    `chunks` is `(source, text)` pairs in order; `text` is read exactly as
    one input .bib file is (intra-entry check, split at `\\n@`), so a pair
    may hold a whole file or a single entry. `source` names the input (a
    bib's file name) and is half of every identity.

    Passes, in order:
    - same citation key: prefers the entry with abstract, upgrades
      importance, removes the INCOMPLETE flag (merge_entries). A narrow
      backstop (PL-77): a copy from ANOTHER source whose title differs
      (`same_key_two_works`) is not merged but re-keyed (`_split_key`) and
      recorded in `refused`; every later copy under the key is compared
      against each survivor under it and merges into the first that is the
      same work (A, B, B gives two entries). Two editions with one title
      still merge. Within one source a key is unique by contract, and a
      refusal needs two identities, so a same-source pair merges as before;
    - DOI: the same paper under different keys, unless the two entries'
      title AND first author differ (`_two_works`, refused). Two survivors
      of one split key never share a DOI (an equal DOI is one work to
      `same_key_two_works`), so this pass cannot join them again;
    - page, only when `pages` is given (dedupe_by_page, PL-91): one web
      page under two keys, by its URLs and its exact title, with the DOI
      veto. Merge gives it; the
      Build and links dedupes do not, and by then the bib step has filled
      the year and author the title pass needs;
    - title/year/first-author surname (dedupe_by_title_key), for the same
      work with no shared DOI.

    When `evidence_report` is given, every surviving entry's EVIDENCE-*
    token is re-stamped from the report's attestations, re-verified against
    the MERGED field values (see restamp_merged).

    Every line goes to `out` (what the CLI prints to stdout) or `err`
    (stderr), never anywhere else, so a caller can run it silently.
    """
    seen: dict[str, str] = {}  # key -> entry_text
    comments: list[str] = []
    duplicates: list[str] = []
    events: list[tuple[str, tuple, tuple, str]] = []
    # Contributor tracking for the attestation-aware re-stamp. An entry's
    # identity is (source_bib_filename, key) — citation keys are only unique
    # within one file (shared contract). `origin` maps each current seen-key
    # to the identity of the entry occupying it; `merged_from` maps a
    # surviving identity to every identity absorbed into it (transitive).
    origin: dict[str, tuple] = {}
    merged_from: dict[tuple, set] = {}
    remaps: dict[str, str] = {}  # removed key -> surviving key (DOI + title merges)
    refused: list[tuple[tuple, str]] = []
    # input key -> the seen keys holding a survivor under it (itself first).
    holders: dict[str, list[str]] = {}

    for source, content in chunks:
        # Safety-net: warn about duplicate fields within entries
        check_intra_entry_duplicates(content, out=out)

        # Split into entries (handles @comment, @article, @book, etc.)
        entries = re.split(r'\n(?=@)', content)

        for entry in entries:
            if not entry.strip():
                continue

            # A block pybtex would drop (@comment, @string, @preamble) is
            # carried verbatim - decided BEFORE the header regex, whose
            # `[^,]+` would otherwise read a comma-bearing overview as a key.
            if is_verbatim_block(entry):
                comments.append(entry)
                continue

            # Extract citation key
            match = _HEADER_RE.match(entry)
            if not match:
                err(f"WARNING: {source}: dropped a chunk with no "
                    f"`@type{{key,` header: {entry.strip()[:80]!r}")
                continue

            entry_type = match.group(1).lower()
            key = match.group(2).strip()

            if key in holders:
                target = next((k for k in holders[key]
                               if origin[k][0] == source
                               or not same_key_two_works(seen[k], entry)), None)
                if target is None:
                    new = _split_key(key, entry, seen)
                    seen[new] = _rekey(entry, new)
                    origin[new] = (source, key)
                    holders[key].append(new)
                    holders[new] = [new]
                    refused.append(((source, key), new))
                    out(f"  [DEDUPE-KEY-REFUSED] '{key}' names two works: "
                        f"'{source}' kept as '{new}'")
                    continue
                duplicates.append(key)
                existing = (target, _comparison_year(seen[target]), origin[target][0])
                incoming = (key, _comparison_year(entry), source)
                merged, reason, winner = merge_entries(seen[target], entry, err=err)
                conflict = _year_conflict_line("DEDUPE", existing, incoming, target, merged)
                if conflict:
                    err(conflict)
                incoming_id = (source, key)
                if winner == 2:
                    survivor_id, loser_id = incoming_id, origin[target]
                else:
                    survivor_id, loser_id = origin[target], incoming_id
                events.append(("key", survivor_id, loser_id, reason))
                origin[target] = survivor_id
                _absorb(merged_from, survivor_id, loser_id)
                # The winner's text carries the winner's own header: a
                # re-keyed survivor keeps its new key.
                seen[target] = merged if target == key else _rekey(merged, target)
                out(f"  [DEDUPE] Duplicate '{target}' - {reason}")
            else:
                seen[key] = entry
                origin[key] = (source, key)
                holders[key] = [key]

    # Second pass: DOI-based deduplication (catches same paper with different keys)
    seen_dois: dict[str, str] = {}  # normalized_doi -> key
    doi_dupes: list[str] = []
    for key, entry in list(seen.items()):
        doi = extract_doi(entry)
        if doi is None:
            continue
        if doi in seen_dois:
            existing_key = seen_dois[doi]
            existing_entry = seen[existing_key]
            if _two_works(existing_entry, entry):
                out(f"  [DEDUPE-DOI-REFUSED] '{key}' and '{existing_key}' share DOI {doi} "
                    "but title and first author differ: kept both")
                continue
            merged, reason, winner = merge_entries(existing_entry, entry, err=err)
            conflict = _year_conflict_line(
                "DEDUPE-DOI",
                (existing_key, _comparison_year(existing_entry), origin[existing_key][0]),
                (key, _comparison_year(entry), origin[key][0]),
                key if winner == 2 else existing_key, merged, doi=doi)
            if conflict:
                err(conflict)
            if winner == 2:
                # New entry won — replace
                out(f"  [DEDUPE-DOI] '{key}' and '{existing_key}' share DOI {doi} - keeping '{key}' ({reason})")
                events.append(("doi", origin[key], origin[existing_key], reason))
                del seen[existing_key]
                seen[key] = merged
                seen_dois[doi] = key
                doi_dupes.append(existing_key)
                remaps[existing_key] = key
                _absorb(merged_from, origin[key], origin.pop(existing_key))
            else:
                # Existing entry won
                out(f"  [DEDUPE-DOI] '{key}' and '{existing_key}' share DOI {doi} - keeping '{existing_key}' ({reason})")
                events.append(("doi", origin[existing_key], origin[key], reason))
                seen[existing_key] = merged
                del seen[key]
                doi_dupes.append(key)
                remaps[key] = existing_key
                _absorb(merged_from, origin[existing_key], origin.pop(key))
        else:
            seen_dois[doi] = key

    duplicates.extend(doi_dupes)

    if pages is not None:
        duplicates.extend(dedupe_by_page(seen, origin, merged_from, remaps, pages,
                                         events=events, out=out, err=err))

    # Last pass: title-key deduplication (catches the same work with no shared
    # DOI — e.g. after a cleaner stripped DOIs from both copies).
    title_dupes = dedupe_by_title_key(seen, origin, merged_from, remaps,
                                      events=events, out=out, err=err)
    duplicates.extend(title_dupes)

    # Attestation-aware re-stamp of the merged entries (before writing).
    if evidence_report is not None:
        restamp_merged(seen, origin, merged_from, evidence_report, out=out, err=err)

    # Every input identity -> its survivor's. _absorb keeps merged_from
    # transitive, so one level per survivor covers every chain.
    survivor_of: dict[tuple, tuple] = {}
    for key in seen:
        me = origin[key]
        survivor_of[me] = me
        for member in merged_from.get(me, ()):
            survivor_of[member] = me

    return DedupeOutcome(
        comments=comments, seen=seen, origin=origin, merged_from=merged_from,
        remaps=remaps, duplicates=duplicates, survivor_of=survivor_of,
        events=events, refused=refused)


def render_bib(outcome: DedupeOutcome) -> str:
    """The output .bib text: every verbatim block, then every survivor, each
    right-stripped and followed by a blank line."""
    parts = [comment.rstrip() + '\n\n' for comment in outcome.comments]
    parts += [entry.rstrip() + '\n\n' for entry in outcome.seen.values()]
    return ''.join(parts)


def deduplicate_bib(
    input_files: list[Path],
    output_file: Path,
    evidence_report: Path | None = None,
) -> list[str]:
    """Deduplicate BibTeX entries across files: read each input, run
    dedupe_entries, write `output_file`, then print the [KEY-REMAP] lines.

    Returns list of duplicate keys that were removed.
    """
    # A generator, so each file is read when the core reaches it, as before.
    chunks = ((bib_file.name, bib_file.read_text(encoding='utf-8'))
              for bib_file in input_files)
    outcome = dedupe_entries(chunks, evidence_report=evidence_report)

    # Write output
    with output_file.open('w', encoding='utf-8') as f:
        f.write(render_bib(outcome))

    for line in format_key_remaps(outcome.remaps):
        print(line)

    return outcome.duplicates


def restamp_merged(
    seen: dict[str, str],
    origin: dict[str, tuple],
    merged_from: dict[tuple, set],
    report_path: Path,
    *,
    out: Callable[[str], None] = print,
    err: Callable[[str], None] = _print_err,
) -> None:
    """Re-stamp every surviving entry's EVIDENCE-* token after dedup.

    For each entry, take the highest tier computable over the MERGED fields
    under any contributing (bib_file, key)'s attestation — where each
    attestation is first RE-VERIFIED against the merged values: a bare boolean
    from one contributor must never authorize another contributor's (possibly
    fabricated) field value. Abstract and
    context attestations re-check the value hash; the identifier attestation
    is value-bound inside compute_tier. Every failure path demotes (an entry
    whose attestation no longer matches computes EVIDENCE-NONE).
    """
    script_dir = str(Path(__file__).parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    import stamp_evidence as se
    import web_evidence as wv
    try:   # the FULLTEXT re-verification; unavailable -> no FULLTEXT grant
        import fulltext as ft
    except Exception:
        ft = None

    # The supported pipeline puts the report at
    # <review_dir>/intermediate_files/json/evidence_report.json, which is how
    # the captures directory (a sibling under intermediate_files/) is found
    # for the web re-check below. Underivable -> the re-check degrades to the
    # URL-only binding, never to a crash.
    review_dir = next(
        (p.parent for p in Path(report_path).resolve().parents
         if p.name == "intermediate_files"),
        None,
    )
    capture_cache: dict = {}
    text_hash_cache: dict = {}

    def _read_stored_text(slug):
        """The stored text, read the one way every verifier reads it
        (fulltext.read_text: text mode, UTF-8, universal newlines, never raw
        bytes), or None when unreadable. Never cached: only the PL-33
        same-work re-check needs the text, and a review can hold hundreds."""
        try:
            return ft.read_text(review_dir / ft.STORE_REL / f"{slug}.txt")
        except (OSError, UnicodeDecodeError, ValueError):
            return None

    def _text_hash(slug):
        """sha256 of the stored text (fulltext.file_text_sha256), or None
        when unreadable. Only the hash is cached."""
        if slug not in text_hash_cache:
            text = _read_stored_text(slug)
            text_hash_cache[slug] = None if text is None else ft.text_sha256(text)
        return text_hash_cache[slug]

    def _fulltext_check(blob, fields):
        """(claimed, ok, reason) for the blob's EVIDENCE-FULLTEXT attestation
        against the MERGED fields. `claimed` is False when the blob carries
        none. The grant is the full conjunction: the barrier's flag `is
        True`; the merged `fulltext_file` names the blob slug's text; that
        text's hash equals the blob's; and the merged identity still is the
        one the barrier verified (fulltext.identity_matches). A merge that
        changes the author list or year, changes or drops a DOI, or changes
        the title other than by a subtitle drops it. A survivor that only
        gained a DOI or differs by a subtitle (PL-33, the same work under one
        key) keeps it when identity_matches re-runs the identity check on the
        stored text against the merged entry and it passes."""
        if not blob or blob.get("fulltext_verified") is not True:
            return False, False, None
        if ft is None:
            return True, False, "fulltext library unavailable"
        slug = blob.get("fulltext_slug")
        if not isinstance(slug, str) or not ft.SLUG_RE.match(slug):
            return True, False, "no valid fulltext_slug in the report"
        if (fields.get("fulltext_file") or "").strip() != f"{ft.STORE_REL}/{slug}.txt":
            return True, False, f"fulltext_file does not name {slug}.txt"
        if review_dir is None:
            return True, False, "text store not locatable from the report path"
        actual = _text_hash(slug)
        if actual is None:
            return True, False, f"{slug}.txt missing or unreadable"
        if actual != blob.get("fulltext_text_sha256"):
            return True, False, f"{slug}.txt changed since the barrier (hash differs)"
        identity = blob.get("fulltext_identity")
        if ft.identity_matches(identity, fields):
            return True, True, None
        # The same-work re-check reads the text, and checks again that it is
        # the text the hash above vouched for.
        text = _read_stored_text(slug)
        if (text is None or ft.text_sha256(text) != actual
                or not ft.identity_matches(identity, fields, text=text)):
            return True, False, "identity changed in the merge (DOI, title, author or year)"
        return True, True, None

    def _capture(citekey):
        if citekey not in capture_cache:
            capture_cache[citekey] = (
                wv.load_capture(review_dir, citekey)
                if review_dir is not None else None)
        return capture_cache[citekey]

    try:
        report = json.loads(Path(report_path).read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        err(
            f"[DEDUPE] warning: evidence report unreadable at {report_path}; "
            "all entries re-stamp EVIDENCE-NONE"
        )
        report = {}
    if not isinstance(report, dict):
        report = {}
    atts = report.get("attestations", {})
    if not isinstance(atts, dict):
        atts = {}
    # REPORT VINTAGE, not report provenance. `abstract_attested` means
    # "corroborated by a live fetch" only from schema_version 2 on (item
    # 15); in a version-1 report it means "the enrichment ledger matched",
    # which is precisely what the gate stopped accepting. Carrying such a
    # flag across a Build-only re-run would re-grant EVIDENCE-ABSTRACT on
    # ledger equality alone -- the same shape as the pre-exclusion
    # web_gate_passed blob the excluded_host re-check below refuses, and
    # fail-closed for the same reason. `isinstance(True, int)` is True but
    # `True >= 2` is not, so a bool cannot pass; a string cannot either.
    version = report.get("schema_version")
    abstract_vintage_ok = isinstance(version, int) and version >= 2

    def _blob(entry_id):
        """Attestation dict for (bib_file, key), or None. Malformed report
        structure (non-dict at either level) reads as no attestation —
        demote-only, never a crash."""
        bib_file, key = entry_id
        inner = atts.get(bib_file)
        if not isinstance(inner, dict):
            return None
        blob = inner.get(key)
        return blob if isinstance(blob, dict) else None

    def _reverified_att(blob, fields, contrib_key):
        """Rebuild an EntryAttestation valid for the MERGED fields."""
        if not blob:
            return se.EntryAttestation()
        _claimed, fulltext_ok, _why = _fulltext_check(blob, fields)
        # Conjoins the barrier's own boolean, exactly like the context and
        # web re-verifications below -- the hash re-check alone is NOT
        # equivalent to it. Ledger equality stopped being attestation when
        # the barrier put a live corroboration fetch in front of the ABSTRACT
        # tier: recomputing from source+hash here would hand
        # EVIDENCE-ABSTRACT straight back to every entry the gate refused,
        # in the delivered bibliography. The hash re-check still has to run
        # on top, for its original reason: one contributor's boolean must
        # never authorize another contributor's text.
        abstract_ok = (
            abstract_vintage_ok
            # `is True`, not bool(): the flag decides a tier, and the STRING
            # "false" is truthy, so a report that serialized the boolean as
            # text would re-grant exactly what it denies.
            and blob.get("abstract_attested") is True
            and se.attest_abstract(fields, {
                "abstract_source": blob.get("abstract_source"),
                "abstract_sha256": blob.get("abstract_sha256"),
            }))
        cf = blob.get("context_field")
        context_ok = bool(
            blob.get("context_written") and cf and fields.get(cf)
            and se.abstract_hash(fields[cf]) == blob.get("context_sha256")
        )
        # The web gate is VALUE-BOUND here, like the abstract and context
        # hashes above and for the same reason: a bare boolean from one
        # contributor must never authorize another contributor's URL. Without
        # this re-verification the flag could not be carried across the merge at
        # all -- and without carrying it, EVERY web entry re-stamps
        # EVIDENCE-NONE here, silently making a cited source uncitable in
        # the Build stage after the writer already cited it. The excluded_host check
        # closes a third grant site: a Build-only re-run against a
        # PRE-exclusion evidence_report.json can carry a blob with
        # web_gate_passed True for a now-excluded host (e.g. SEP); that must
        # not re-stamp EVIDENCE-WEB just because the URL matches.
        web_url = blob.get("web_url")
        web_ok = bool(
            blob.get("web_gate_passed") and web_url
            and wv.normalize_url(wv.extract_url(fields) or "") == web_url
            and not wv.excluded_host(web_url)
        )
        # URL equality alone cannot re-bind the gate to MERGED content: a
        # merge can pair this contributor's attestation with the OTHER
        # contributor's web_span (same normalized URL -- the population the
        # duplicate-across-domains dedupe exists for), shipping spans never
        # containment-checked against any capture. So when the contributor's
        # capture is on disk, re-run the full capture check over the merged
        # values (pure string work, no network -- existence was probed at the
        # barrier). A missing capture degrades to the URL-only binding above:
        # absence can never promote anything the barrier did not already
        # pass, and legacy invocations without the intermediate_files layout
        # keep their behavior. An error-record capture fails check_capture,
        # which is correct: fetch_web never overwrites a good capture with a
        # failure record, so error + gate-passed blob is an inconsistency.
        if web_ok:
            capture = _capture(contrib_key)
            if capture is not None:
                if (wv.excluded_host(capture.get("url") or "")
                        or wv.excluded_host(capture.get("final_url") or "")):
                    web_ok = False
                else:
                    web_ok, _ = wv.check_capture(
                        capture, wv.extract_url(fields) or "",
                        fields.get("title") or "",
                        fields.get("web_span") or "")
        return se.EntryAttestation(
            abstract_attested=abstract_ok,
            context_written=context_ok,
            api_matched=bool(blob.get("api_matched")),
            verified_identifier=blob.get("verified_identifier"),
            verified_identifier_value=blob.get("verified_identifier_value"),
            breaker_tripped=bool(blob.get("breaker_tripped")),
            web_gate_passed=web_ok,
            fulltext_verified=fulltext_ok,
        )

    for key, entry in seen.items():
        header = se.entry_header(entry)
        if not header:
            continue
        etype, _ = header
        fields = se.parse_entry_fields(entry)
        me = origin[key]
        contributing = {me} | merged_from.get(me, set())
        best = max(
            (se.compute_tier(etype, fields,
                             _reverified_att(_blob(c), fields, c[1]))
             for c in sorted(contributing)),
            key=lambda t: se.TIER_RANK[t],
        )
        seen[key] = se.stamp_entry_text(entry, best)
        # A FULLTEXT attestation that does not survive is never silent:
        # the pipeline's run summary shows these lines verbatim. Only when the
        # merged entry lost the tier -- a contributor whose text the survivor
        # does not name is no loss while another contributor's grant holds.
        if best != se.TIER_FULLTEXT:
            for c in sorted(contributing):
                claimed, ok, why = _fulltext_check(_blob(c), fields)
                if claimed and not ok:
                    via = "" if c == me else f" (from {c[0]}:{c[1]})"
                    out(f"[FULLTEXT-LOST] {key}: {why}{via}")


def main():
    parser = argparse.ArgumentParser(
        description="Deduplicate BibTeX entries across files.",
    )
    parser.add_argument("output", type=Path, help="output .bib file")
    parser.add_argument("inputs", nargs="+", type=Path, help="input .bib files")
    parser.add_argument(
        "--evidence-report", type=Path, default=None,
        help="evidence_report.json for attestation-aware tier re-stamping",
    )
    try:
        args = parser.parse_args()
    except SystemExit as exc:
        if exc.code not in (0, None):  # keep --help exiting 0
            print("Usage: dedupe_bib.py output.bib input1.bib [input2.bib ...] [--evidence-report report.json]")
            sys.exit(1)
        raise

    # Validate input files exist
    for f in args.inputs:
        if not f.exists():
            print(f"Error: Input file not found: {f}")
            sys.exit(1)

    if args.evidence_report is None:
        print("[DEDUPE] warning: no --evidence-report; tier tokens not re-stamped",
              file=sys.stderr)

    duplicates = deduplicate_bib(args.inputs, args.output,
                                 evidence_report=args.evidence_report)

    if duplicates:
        print(f"\n  Removed {len(duplicates)} duplicate entries")
    else:
        print("\n  No duplicates found")


if __name__ == '__main__':
    main()
