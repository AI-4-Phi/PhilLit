#!/usr/bin/env python3
"""PreToolUse hook: block tool-writes to the enrichment/cleaning ledgers, to
the pipeline's own records (see "The pipeline's records" below), to
Describe's store (see "Describe's store") and to the views (see "The
views").

The ledgers drive the evidence tier: a cleaning-ledger record is what
attests `EVIDENCE-EXISTENCE`, and an enrichment-ledger record
(`abstract_source` + `abstract_sha256`) is what makes an entry a CANDIDATE
for `EVIDENCE-ABSTRACT` -- but THE BARRIER'S grant of that tier also
requires a live corroboration fetch, so a forged enrichment record no
longer earns it there. The Build stage's re-stamp is a separate trust step: it reads
`evidence_report.json`, itself workspace content, so a forged REPORT (schema
version 2 or later, with `abstract_attested` set and a matching hash) still
re-grants the tier on merge -- the report's schema-version gate rules out
stale vintage, not forged provenance. Both ledgers are plain JSON files
inside the workspace,
which made them agent-writable -- forge a record next to a fabricated
abstract and enrichment's prior-ledger fast path skips the fetch that would
have refused attestation (`enrich_bibliography.py` says as much in
`_load_prior_ledger`'s docstring), which is still the whole story for
the existence tier and still buys candidacy for the abstract one.

**Scope, stated exactly** (looser wording overstates what this buys): this
denies ledger writes made through Claude Code's
native file-editing tools. It is NOT a security boundary. A deliberate
forger keeps a complete bypass -- `Bash` is allowed broadly by design, so
`cat > ledger.json`, a heredoc or `python -c` writes the file without ever
reaching a PreToolUse gate. Distinguishing `cat ledger.json` from
`cat > ledger.json` needs real shell parsing, which is the
enumerated-Bash-pattern approach this project records as having failed four
times, and an agent deliberate enough to fabricate an abstract, a source
marker and a matching SHA-256 is not stopped by losing its easiest route. The
value here is against accidental edits and tool-default behaviour, plus the
incidence reduction that comes from closing the cheap path. Symlink/hardlink
aliases and check-then-open races are in the same accepted bucket: creating
one needs Bash. Full residual list, and the real closure -- barrier-side live
corroboration, now shipped for the abstract tier, never for the
existence tier.

Nothing in the supported pipeline is affected: the designated writers
`enrich_bibliography._update_enrichment_ledger` and
`metadata_cleaner.write_cleaning_ledger` both write from inside Python
(tmp + os.replace), which no hook sees, and no skill or agent prompt mentions
a ledger at all (audited 2026-08-05). Two legitimate operations ARE denied,
deliberately: a developer hand-editing a ledger while debugging, and a file
elsewhere that happens to carry a ledger filename. Recovery goes through the
owning script or `git checkout` -- the latter being a sanctioned non-script
writer, which is why this file avoids claiming "the scripts are the only
writers".

Matching is on the BASENAME only, and that is a deliberate trade against the
review's suggestion to require the `intermediate_files/json/` authority path:
a relative `file_path` written from inside that directory carries no such
prefix, so path-anchoring would open a one-word bypass. Over-blocking a
same-named file elsewhere is the cheaper error.

**The pipeline's records.** The same gate denies native file-tool writes to the
state the review pipeline keeps under `intermediate_files/pipeline/`: everything
below `records/` (one hash-bound record per finished unit), `state.json`,
`journal.jsonl` and `barrier_writes.json` (the barrier's write plan). A record is what tells the pipeline a unit is done, so an agent
that wrote one by hand would mark work as finished that never ran. Agents
write `reports/`, `plan.json` and `outline.json` in that folder, and those stay
allowed. The match is on the path's segments (`intermediate_files`, `pipeline`,
then `records/...` or the one file name), after Windows separators are turned
into `/` and `.` and `..` segments are resolved, case-insensitively. It has the
same scope as the ledger rule: file tools only, `Bash` bypasses it, and a
relative path that omits `intermediate_files/pipeline/` is not matched.

**Describe's store.** The same gate denies native file-tool writes to
`intermediate_files/research/describe/index/` (the content-addressed index of
accepted descriptions: an entry there is a description the pipeline counts as
done) and to the batch manifests `intermediate_files/research/describe/batch-<k>.json`
(the evidence each describer reads, bound by hash). The describer writes
`research/describe-<k>.out.json` and its report, which stay allowed. The match
is on segments, as for the records, with the same scope.

**The views.** The same gate denies native file-tool writes to anything below
`intermediate_files/views/`: the synthesis planner's and each writer's
bibliography files, which code writes when it issues the unit
(`pipeline_views`). A writer that edited its view could add a work to the file
it cites from. The match is on segments, as for the records, with the same
scope. Its `hooks.json` needle is `files/views`, which holds a separator: a
Windows path reaches the hook JSON-escaped (`files\\views`) and skips the
gate. Accepted: the views are not attested state (no record binds them), and
a needle without a separator (`views`) would also match every path under
`reviews/` and start uv on nearly every write.

Reads tool input JSON from stdin (Claude Code hook protocol); exits 0 with
hookSpecificOutput JSON on stdout.

Failure direction: this is an *accuracy* gate, so per CLAUDE.md's gate-failure
policy it fails CLOSED and never silently -- unparseable stdin is denied with
a reason saying the gate could not evaluate the call, rather than allowed
without a word (the review caught that an earlier draft advertised "fail open
but loud" while actually failing open *silently*: the hooks.json `|| echo`
fallback only fires on a nonzero exit, i.e. a uv/process failure, never on a
parse failure).

That deny-on-unparseable is proportionate only because of a WIRING DEPENDENCY,
not an invariant of this file: `hooks.json` reaches this gate exclusively
through `fast_gate.sh` with the `_ledger-`, `pipeline`, `describe` or
`files/views` needle, so a payload that gets here at all already mentioned a
ledger, the pipeline, Describe or the views. If a future wiring change ever points a
matcher straight at this script, every unparseable payload on that matcher
becomes a hard deny -- keep the needle prefilter, or revisit this branch. A well-formed payload with no usable `file_path` is not a
failure -- it is a non-candidate -- and is allowed; but if the raw stdin still
contains a ledger-shaped filename in that case (a payload-schema change would
look like this), it is denied rather than waved through.
"""

import json
import posixpath
import re
import sys

# The two names evidence_barrier._load_ledger opens:
#   intermediate_files/json/enrichment_ledger-<bibstem>.json
#   intermediate_files/json/cleaning_ledger-<bibstem>.json
_LEDGER_PREFIXES = ("enrichment_ledger-", "cleaning_ledger-")
# Raw-stdin backstop, used only when no file_path could be extracted.
_LEDGER_ANYWHERE_RE = re.compile(
    r"(?:enrichment|cleaning)_ledger-[^\"'\\/\s]*\.json", re.IGNORECASE
)

# Raw-stdin backstop for the records folder (separators may be JSON-escaped).
_RECORDS_ANYWHERE_RE = re.compile(
    r"intermediate_files(?:\\\\|\\|/)+pipeline(?:\\\\|\\|/)+"
    r"(?:records|state\.json|journal\.jsonl|barrier_writes\.json)",
    re.IGNORECASE,
)

# Raw-stdin backstop for Describe's store (separators may be JSON-escaped).
_DESCRIBE_ANYWHERE_RE = re.compile(
    r"intermediate_files(?:\\\\|\\|/)+research(?:\\\\|\\|/)+describe(?:\\\\|\\|/)+"
    r"(?:index|batch-[^\"'\\/\s]*\.json)",
    re.IGNORECASE,
)

# Raw-stdin backstop for the views (separators may be JSON-escaped).
_VIEWS_ANYWHERE_RE = re.compile(
    r"intermediate_files(?:\\\\|\\|/)+views(?:\\\\|\\|/)+", re.IGNORECASE)

_VIEWS_REASON = (
    "PhilLit: refusing to write {name} through a file tool. The files under "
    "intermediate_files/views/ are the synthesis planner's and the writers' "
    "bibliography files, written only by the review pipeline when it issues "
    "the task. Read them; write only the files your brief names."
)

_DESCRIBE_REASON = (
    "PhilLit: refusing to write {name} through a file tool. Describe's index "
    "(intermediate_files/research/describe/index/) and its batch manifests "
    "(intermediate_files/research/describe/batch-<k>.json) are written only by "
    "the review pipeline: an index entry is a description the pipeline counts "
    "as done, and a manifest is the evidence a describer reads. The describer "
    "writes only its output file and its report."
)

_RECORDS_REASON = (
    "PhilLit: refusing to write {name} through a file tool. Files under "
    "intermediate_files/pipeline/records/, and the pipeline's state.json, "
    "journal.jsonl and barrier_writes.json, are written only by the review "
    "pipeline and its scripts: a record "
    "is what marks a unit as finished. Agents write only the report file their "
    "brief names (and plan.json or outline.json when the brief says so)."
)

_REASON = (
    "PhilLit: refusing to write {name} through a file tool. The enrichment and "
    "cleaning ledgers are the evidence-tier attestation authority, and the "
    "supported pipeline writes them only from inside "
    "enrich_bibliography.py / metadata_cleaner.py. To change a ledger, re-run "
    "the script that owns it; to restore one, use git. A hand-written "
    "attestation would grant a citability tier no fetch ever corroborated."
)

_UNEVALUABLE_REASON = (
    "PhilLit: refusing this call because the ledger write-protection gate "
    "could not evaluate it (unreadable hook payload). This gate protects the "
    "evidence-tier attestation ledgers, so it fails closed rather than "
    "allowing an unexaminable write. Re-run the call; if this repeats, the "
    "hook payload format has changed and hooks/block_ledger_write.py needs "
    "updating."
)


def _deny(reason: str) -> None:
    json.dump(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        },
        sys.stdout,
    )


def is_ledger_path(file_path) -> bool:
    """True when file_path's basename is one of the two ledger filenames.

    Tolerates Windows separators (Claude Code reports native paths and Git
    Bash is supported -- CLAUDE.md, Cross-Platform), matches case-insensitively
    because macOS/Windows filesystems do, and strips a trailing separator so it
    cannot be a one-character bypass.
    """
    if not isinstance(file_path, str) or not file_path.strip():
        return False
    basename = posixpath.basename(file_path.replace("\\", "/").rstrip("/")).lower()
    return basename.startswith(_LEDGER_PREFIXES) and basename.endswith(".json")


def is_pipeline_record_path(file_path) -> bool:
    """True when file_path is pipeline state that only the pipeline writes.

    That is anything below `intermediate_files/pipeline/records/`, and the
    files `intermediate_files/pipeline/state.json`, `.../journal.jsonl` and
    `.../barrier_writes.json` (the barrier's write plan, which can make a
    changed domain bib count as current).
    Backslashes become `/`, `.` and `..` segments are resolved before the
    segments are compared, and the comparison ignores case, so a Windows path,
    `pipeline/../pipeline/records/x.json` and `PIPELINE/Records/x.json` do not
    slip through. `reports/`, `plan.json` and `outline.json` are not matched:
    agents write those.
    """
    if not isinstance(file_path, str) or not file_path.strip():
        return False
    normalized = posixpath.normpath(file_path.replace("\\", "/"))
    parts = [p for p in normalized.lower().split("/") if p]
    for i in range(len(parts) - 2):
        if parts[i] != "intermediate_files" or parts[i + 1] != "pipeline":
            continue
        rest = parts[i + 2:]
        if rest[0] == "records":
            return True
        if len(rest) == 1 and rest[0] in ("state.json", "journal.jsonl",
                                          "barrier_writes.json"):
            return True
    return False


def is_describe_store_path(file_path) -> bool:
    """True when file_path is Describe's index or one of its batch manifests.

    That is `intermediate_files/research/describe/index` and anything below
    it, and a file `intermediate_files/research/describe/batch-<k>.json`.
    Normalized as in `is_pipeline_record_path` (separators, `.`/`..`, case).
    The describer's own `research/describe-<k>.out.json` is not matched.
    """
    if not isinstance(file_path, str) or not file_path.strip():
        return False
    normalized = posixpath.normpath(file_path.replace("\\", "/"))
    parts = [p for p in normalized.lower().split("/") if p]
    for i in range(len(parts) - 3):
        if parts[i:i + 3] != ["intermediate_files", "research", "describe"]:
            continue
        rest = parts[i + 3:]
        if rest[0] == "index":
            return True
        if len(rest) == 1 and rest[0].startswith("batch-") and rest[0].endswith(".json"):
            return True
    return False


def is_views_path(file_path) -> bool:
    """True when file_path is below `intermediate_files/views/`. Normalized as
    in `is_pipeline_record_path` (separators, `.`/`..`, case)."""
    if not isinstance(file_path, str) or not file_path.strip():
        return False
    normalized = posixpath.normpath(file_path.replace("\\", "/"))
    parts = [p for p in normalized.lower().split("/") if p]
    return any(parts[i:i + 2] == ["intermediate_files", "views"]
               for i in range(len(parts) - 2))


def main() -> None:
    raw = sys.stdin.read()
    try:
        hook_input = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        # Accuracy gate: fail CLOSED and never silently. fast_gate.sh only
        # started us because the payload carried the needle, so an
        # unexaminable call here is a candidate we must not wave through.
        _deny(_UNEVALUABLE_REASON)
        return

    tool_input = hook_input.get("tool_input") if isinstance(hook_input, dict) else None
    file_path = tool_input.get("file_path") if isinstance(tool_input, dict) else None

    if file_path is None:
        # No usable file_path: normally a non-candidate payload shape, so
        # allow. But a schema change would look exactly like this, and then a
        # real ledger write would sail through -- so consult the raw text
        # before allowing. A genuine file write always carries a file_path and
        # never reaches this branch, so a document merely *mentioning* a
        # ledger filename is unaffected.
        if (_LEDGER_ANYWHERE_RE.search(raw) or _RECORDS_ANYWHERE_RE.search(raw)
                or _DESCRIBE_ANYWHERE_RE.search(raw) or _VIEWS_ANYWHERE_RE.search(raw)):
            _deny(_UNEVALUABLE_REASON)
        else:
            json.dump({}, sys.stdout)
        return

    if is_ledger_path(file_path):
        _deny(_REASON.format(
            name=posixpath.basename(str(file_path).replace("\\", "/").rstrip("/"))
        ))
    elif is_pipeline_record_path(file_path):
        _deny(_RECORDS_REASON.format(
            name=posixpath.basename(str(file_path).replace("\\", "/").rstrip("/"))
        ))
    elif is_describe_store_path(file_path):
        _deny(_DESCRIBE_REASON.format(
            name=posixpath.basename(str(file_path).replace("\\", "/").rstrip("/"))
        ))
    elif is_views_path(file_path):
        _deny(_VIEWS_REASON.format(
            name=posixpath.basename(str(file_path).replace("\\", "/").rstrip("/"))
        ))
    else:
        json.dump({}, sys.stdout)


if __name__ == "__main__":
    main()
