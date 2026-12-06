"""The review pipeline's state machine.

This module owns the stage order, the attempt limits and the fix loop of a
literature review run as a workflow. Its core is ``decide(state, facts)``, a
pure function: it reads the run state and the facts gathered from records and
reports, and answers what to do next. It runs no command, reads no file and
writes nothing.

The state keys ``decide`` reads (it never writes them; the worker and ``next``
maintain them):

- ``attempts``: ``{unit: int}``, how many times each agent unit was issued.
  Unit names: ``plan``, ``find-<n>``, ``annotate-<n>``, ``describe-<k>``,
  ``outline``, ``write-<n>``, ``assemble-<round>``. Broadening ``find-<n>``
  resets ``annotate-<n>``'s count (``issue_units``): its earlier attempts
  annotated another verified file; so does a merge that changes another
  domain's slice (the worker drops that stale record).
- ``describe_batches``: ``{k: {ids, manifest_sha256, attempts,
  report_failures}}`` and ``describe_id_attempts``: ``{content id: int}``,
  read through ``Facts.describe_plan`` (``research_describe.plan_batches``),
  not here. New batches are numbered after the highest ``k``.
- ``broadened``: ``[unit, ...]``, the ``find-<n>`` units already given their
  broadened attempt.
- ``fix_round``: assembler rounds issued so far. Reissuing the unit of the
  same round does not count as a new round.
- ``fix_round_floor``: the rounds spent before the review was last continued
  after a block (``init_run``); the loop's limits count rounds above it, so
  each continuation of a blocked review gets up to ``MAX_FIX_ROUNDS`` more.
  A run that was only interrupted keeps its floor.
- ``blocking_history``: ``[[finding, ...], ...]``. Entry 0 is S0, the blocking
  set after the first check; entry r is the blocking set after round r.
  ``decide`` takes Sr from ``Facts.blocking`` and compares it with entries
  r-1 and r-2 by index; a missing entry means "not stuck" (``MAX_FIX_ROUNDS``
  still bounds the loop).
- ``done``: absent or ``None`` while the run goes on; else
  ``{"status": "published" | "blocked", "reason": ...}``. A stored block is
  terminal: it carries failures that ``Facts`` cannot see (the worker restart
  cap, a crashed build, references or deliver step, a split that wrote
  nothing, a publish refusal). A new ``start`` must clear it to resume.
  ``"continuable": False`` marks a publish refusal a new start meets again
  (``pipeline_finish.restart_clears``): the summary then gives the way out
  instead of saying that starting again continues the review.

Every key may be missing; ``decide`` reads them with defaults.

Rules, first match wins:

1. Published, or a stored ``done``: done (or blocked with the stored reason).
2. Plan: issue the planner until it has a valid record; 2 attempts.
3. Research, in this order: the finder (``find-<n>``, an agent, per
   domain), Verify (the ``verify`` step), Merge (the ``merge`` step, every
   domain's verified works at once: ``works.json`` and one slice per
   domain), the annotator (``annotate-<n>``, an agent, per domain), the
   describer (``describe-<k>``, an agent per batch of kept web works with an
   accepted capture, none for a review without any: first the ids that block,
   then the batches to reissue from their manifest and the new batches, all
   in one decision), the bib step (``bib``) and ``links``.
   Each agent group issues every domain without a current record in one
   decision; 2 attempts each, and a domain is exhausted only after the
   others have been tried. ``verify`` runs while a domain's ``verify-<n>``
   is not current (it returns ok while domains are pending; the worker runs
   it again only after progress and otherwise ends the call), ``merge``
   while its record is not current over today's domains, ``bib`` while a
   domain's ``bib-<n>`` is not, ``links`` while its record is not. Then
   every thin domain (a bib with fewer than ``THIN_BIB_ENTRIES``
   entries) gets one broadened finder attempt, which raises its limit by
   one; the pipeline keeps the earlier round's files as ``.r<k>`` copies and
   Verify and the bib step union the rounds. A thin domain already
   broadened is accepted, unless its bib has no entry at all: that blocks.
   What a broaden makes stale: ``verify-<n>`` and ``merge`` always; an
   ``annotate-<m>`` only when the bytes of its slice change (an effective
   broaden changes the slice of every domain that holds a work whose merged
   projection changed), and a describe batch only through new content ids.
   A broaden that finds nothing new leaves ``works.json`` and every slice
   byte-identical, so no annotator and no describer runs again; the domain's
   ``bib-<n>`` is stale anyway (it binds the find rounds, and its note's
   NOTABLE_GAPS carries their gaps), so the bib step rebuilds it and
   ``links`` and the steps after it run again.
4. Evidence: gap texts once, the barrier (a nonzero exit blocks), overrides.
5. Outline: like Plan. Its record, and each ``write-<n>``'s, is current
   only while its ``keys_digest`` is today's (a key rename or a work's
   importance changing under its key stales them: either changes what the
   planner's and the writers' views hold, ``pipeline_views``);
   the outline's also only while its ``shared_digest`` (of the shared works
   its brief was issued with, saved in ``outline_shared_sha256``) is today's.
6. Write: like Research without the thin rule; a second attempt carries the
   support-lines note.
7. Build: once, by its flag.
8. Check: references, then the check, then the fix loop. Round 1 always
   happens, also when S0 is empty; an assembler round without a valid report
   is reissued once, then blocks; the loop is clean when Sr is empty and
   blocked when r - floor = ``MAX_FIX_ROUNDS`` or r - floor >= 2 and
   Sr == S(r-1) == S(r-2), where floor is ``fix_round_floor``.
9. Deliver: split, clean-up, DOCX/PDF, summary, then publish. Once any
   Deliver flag is set, or a deliver-intent exists whose manifest still
   verifies (Deliver has started: the split may already have changed the
   files although its flag was never saved), the run never goes back to
   Build or Check: delivered files have moved, so the check facts no longer
   describe the checked text.
   Publish itself re-verifies the delivered files against the deliver-intent
   manifest.

Around ``decide`` sit the parts that touch the disk:

- ``init_run`` makes a new run the review's owner (the latest start wins).
- ``run_worker`` is the body of ``pipeline.py worker``: a detached process
  that holds the worker lock, gathers the facts, asks ``decide`` and runs the
  deterministic steps until an agent stage, the ready-to-publish point or a
  block. It never publishes. When its call has an end time and the next
  ``run`` step enters a phase the script shows (``SHOWN_PHASES``) other than
  the stored one, it stores the phase and ends the call first (journal
  ``yield`` with ``why="phase"``), so the ``wait`` reply names the phase
  before the stretch runs (PL-66).
- ``cmd_next`` is ``pipeline.py next``: it answers the workflow script with
  the current action, ``wait``, ``done`` or ``superseded``, starts the worker
  when there is work for it, and runs Publish itself for the owner.
- ``issue_units`` and ``complete_unit`` are the two ends of an agent unit.
- The commands the front-door skill runs in the main session: ``anchor``
  (one named work's PDF, recorded in ``request.json``), ``start`` (prints the
  workflow's args), ``outcome`` (what is on disk), ``abandon``, and the
  synchronous revision mode, ``revision-check`` and ``revision-publish``,
  which never involve a worker or the workflow.

State keys beyond those ``decide`` reads (all in ``state.json``): ``owner``
(the run id), ``name``, ``workspace``, ``started_at``, ``phase``,
``action`` (``{id, kind, phase, protocol, units, attempts: {unit: attempt
id}, agents, settled}`` while an agent group is out; an action without
``protocol`` 2 is never adopted), ``next_id`` (the last action id),
``issued`` (``{unit: int}``, never reset: attempt ids are
``f"{unit}-{issued[unit]}"``, so a late report of an older attempt never
matches), ``flags`` (``build_done``, ``split_done``, ``cleanup_done``,
``rendered_done``), ``step_counts`` (``refs``, ``check``: numbered raw
streams), ``checked_rounds`` (``refs``, ``check``: the number of accepted
assembler rounds when each last ran, so both run again after every round),
``ready_to_publish``, ``worker_active``, ``worker_restarts``,
``last_next_at``, ``research_version`` (3: researched with Merge,
annotations v3 and Describe for web works only;
``pipeline_steps.retire_pre_merge_units`` moves an older review, before
Deliver, onto it at the worker's start, re-running it from Merge on) and
``retiring`` (set while that runs).

Lock order: the worker lock first, then the state lock; the publish lock
first, then the state lock. ``ensure_worker`` takes the state lock itself, so
nothing calls it while holding that lock. Publish, ``start``, ``abandon``
and the two revision commands all hold the publish lock, so none of them
writes into the review while a publish runs.

Residuals, accepted:

- Agent outputs have no attempt-scoped staging folder: each unit writes
  its files at their final paths. An agent of a superseded run that is
  still alive can therefore write its output late. Records are hash-bound,
  so the unit is redone and Publish cannot pass a stale check, and
  ``workdir.py publish`` refuses when a file changes during its copy; but
  in in-place mode a write by such an agent AFTER publish is possible and
  is not prevented.
- A broaden can be lost: ``issue_units`` saves ``broadened`` (and the
  reset annotate count) before ``_keep_round`` copies the round and the
  record is dropped, so a crash between the two leaves the domain marked
  broadened with its first round uncopied. The window is the one every
  issue already has between saving its counters and moving files aside.
- A superseded worker finishes the step it is in before it notices; a new
  worker cannot start until the old one releases the worker lock.
- The workflow script accepts a ``done`` it did not get from Python (a
  fabricated one); ``pipeline.py outcome`` reports from disk.
- ``workdir.py publish`` can go on after the ``next`` that started it was
  killed. That is covered by reconciling the ``publishing`` outcome file
  (``pipeline_finish.settle_publishing``) before any reply or retry, not by
  moving the publish lock into ``workdir.py``.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

_HERE = Path(__file__).resolve().parent
_HOOKS = _HERE.parent.parent.parent / "hooks"
for _p in (str(_HERE), str(_HOOKS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pipeline_briefs as briefs  # noqa: E402
import pipeline_finish  # noqa: E402
import pipeline_parse  # noqa: E402
import pipeline_steps  # noqa: E402
import pipeline_store  # noqa: E402
import pipeline_views as views  # noqa: E402
import pipeline_worker  # noqa: E402
from assemble_review import _valid_title as title_rule  # noqa: E402
from pipeline_store import PIPELINE_DIR, Store, StoreError, manifest, sha256_file  # noqa: E402

_RESEARCH = str(_HERE.parent.parent / "philosophy-research" / "scripts")
sys.path.insert(0, _RESEARCH)
import cache_root  # noqa: E402 - the one owner of PHILLIT_CACHE_DIR

sys.path.remove(_RESEARCH)

MAX_ATTEMPTS = 2            # per agent unit
THIN_BIB_ENTRIES = 5        # a domain bib with fewer entries gets one more, broadened, attempt
MAX_FIX_ROUNDS = 3
PHASES = ("Plan", "Research", "Evidence", "Outline", "Write", "Build", "Check",
          "Deliver", "Publish")   # the pipeline's stages; the workflow shows six (Build, Deliver, Publish run inside the worker)
SHOWN_PHASES = ("Plan", "Research", "Evidence", "Outline", "Write", "Check")  # the script's PHASE_TITLES (a test pins it)

DECISION_KINDS = ("agents", "run", "publish", "blocked", "done")
RUN_STEPS = ("verify", "merge", "bib", "links", "gaps", "barrier", "overrides", "build",
             "refs", "check", "split", "cleanup", "render", "summary")
# The agent action's protocol: an action without it was issued by the
# per-domain Research (annotations v1), and its reports are never adopted.
PROTOCOL = 2
NOTE_KINDS = ("retry", "broaden", "support_lines")


@dataclass(frozen=True)
class DescribePlan:
    """What Describe needs now (``research_describe.plan_batches``): batches to
    issue again from their manifest, new batches (sorted ids), and the ids
    that block the review with their batch. ``error``: the plan could not be
    computed (it blocks)."""
    reissue: tuple[int, ...] = ()
    new: tuple[tuple[str, ...], ...] = ()
    blocked: tuple[tuple[str, int], ...] = ()
    error: str | None = None


@dataclass(frozen=True)
class Facts:
    plan_ok: bool                      # current plan record: valid report + plan.json agreeing with the Markdown
    domains: tuple[int, ...]           # domain numbers from plan.json; () while plan_ok is False
    find_ok: frozenset[int]            # domains whose find-<n> record is current
    verify_ok: frozenset[int]          # domains whose verify-<n> is current (pipeline_steps.verify_current)
    annotate_ok: frozenset[int]        # domains whose annotate-<n> record is current
    research_ok: frozenset[int]        # domains whose bib-<n> is current (barrier exemptions included)
    research_thin: frozenset[int]      # subset of research_ok whose bib has fewer than THIN_BIB_ENTRIES entries
    research_empty: frozenset[int]     # subset of research_thin whose bib has no entry
    gaps_done: bool
    barrier: str                       # "none" | "ok" | "blocked"   (blocked = barrier exited nonzero)
    barrier_reason: str | None
    overrides_done: bool
    outline_ok: bool
    sections: tuple[int, ...]          # section numbers from outline.json; () while outline_ok is False
    write_ok: frozenset[int]
    build_done: bool                   # the flag, not a hash test
    refs_current: bool                 # references generated after the last edit of review or merged bib
    check: str                         # "none" | "stale" | "clean" | "blocking" | "crashed"
    blocking: frozenset[str]           # blocking finding texts of the current check
    assemble_ok_rounds: int            # number of assembler rounds that ended with a valid report
    split_done: bool
    cleanup_done: bool
    rendered_done: bool
    summary_done: bool
    published: bool
    deliver_started: bool = False      # a deliver-intent exists and its manifest still verifies
    merge_ok: bool = False             # the merge record is current, over today's domain count
    links_ok: bool = False             # the links record is current (every bib current, today's digests)
    describe_plan: DescribePlan | None = None   # computed once every annotate is current; None: nothing to do


@dataclass(frozen=True)
class Decision:
    kind: str                          # one of DECISION_KINDS
    phase: str | None = None           # one of PHASES
    units: tuple[str, ...] = ()        # for "agents": unit names
    step: str | None = None            # for "run": one of RUN_STEPS
    reason: str | None = None          # for "blocked": one sentence
    notes: tuple[tuple[str, str], ...] = ()   # for "agents": (unit, note kind) pairs
    batches: tuple[tuple[int, tuple[str, ...]], ...] = ()   # for "agents": new describe batches (k, ids)


def _agents(phase, units, notes=()):
    return Decision(kind="agents", phase=phase, units=tuple(units), notes=tuple(notes))


def _run(phase, step):
    return Decision(kind="run", phase=phase, step=step)


def _blocked(phase, reason):
    return Decision(kind="blocked", phase=phase, reason=reason)


def _attempts(state, unit):
    attempts = state.get("attempts") or {}
    try:
        return int(attempts.get(unit, 0) or 0)
    except (TypeError, ValueError):
        return 0


def _single(state, phase, unit, ok):
    """Plan and Outline: one unit, MAX_ATTEMPTS attempts."""
    if ok:
        return None
    n = _attempts(state, unit)
    if n >= MAX_ATTEMPTS:
        return _blocked(phase, f"The {unit} agent gave no valid report after {n} attempts.")
    return _agents(phase, [unit], [(unit, "retry")] if n >= 1 else [])


def _fan_out(state, phase, prefix, numbers, ok, *, retry_note, broadened=frozenset()):
    """Research and Write: issue every missing unit that has attempts left."""
    issue, notes, exhausted = [], [], []
    for n in sorted(set(numbers)):
        if n in ok:
            continue
        unit = f"{prefix}-{n}"
        limit = MAX_ATTEMPTS + (1 if unit in broadened else 0)
        done = _attempts(state, unit)
        if done >= limit:
            exhausted.append((unit, done))
            continue
        issue.append(unit)
        if done >= 1:
            notes.append((unit, retry_note))
        if unit in broadened:
            notes.append((unit, "broaden"))
    if issue:
        return _agents(phase, issue, notes)
    if exhausted:
        unit, done = exhausted[0]
        more = f" (and {len(exhausted) - 1} more)" if len(exhausted) > 1 else ""
        return _blocked(phase, f"The {unit} agent{more} gave no valid report after {done} attempts.")
    return None


def _describe(state, plan: DescribePlan | None):
    """Describe: blocked ids first (an id without a valid description after
    every attempt blocks the review, naming the id and its batch), then
    every batch to reissue and every new batch, in one decision. New
    batches are numbered after the highest batch in
    ``state["describe_batches"]``."""
    if plan is None:
        return None
    if plan.error:
        why = " ".join(str(plan.error).split()).rstrip(".")
        return _blocked("Research", f"Describe could not be planned: {why}.")
    if plan.blocked:
        cid, k = plan.blocked[0]
        more = f" (and {len(plan.blocked) - 1} more)" if len(plan.blocked) > 1 else ""
        return _blocked("Research", f"Describe: work {cid} in batch {k}{more} has no valid "
                                    f"description after {MAX_ATTEMPTS} attempts.")
    batches = state.get("describe_batches") if isinstance(state.get("describe_batches"), dict) \
        else {}
    units, notes = [], []
    for k in plan.reissue:
        unit = f"describe-{k}"
        units.append(unit)
        b = batches.get(str(k))
        if isinstance(b, dict) and _int(b.get("attempts")) >= 1:
            notes.append((unit, "retry"))
    top = max((_int(k) for k in batches), default=0)
    new = []
    for ids in plan.new:
        top += 1
        units.append(f"describe-{top}")
        new.append((top, tuple(ids)))
    if not units:
        return None
    return Decision(kind="agents", phase="Research", units=tuple(units), notes=tuple(notes),
                    batches=tuple(new))


def _as_set(entry):
    try:
        return frozenset(str(x) for x in entry)
    except TypeError:
        return None


def _check_loop(state, facts):
    if not facts.refs_current:
        return _run("Check", "refs")
    if facts.check in ("none", "stale"):
        return _run("Check", "check")
    if facts.check == "crashed":
        return _blocked("Check", "A checker crashed, so the review cannot be shown to pass its checks.")
    if facts.check not in ("clean", "blocking"):
        return _blocked("Check", f"The check reported an unknown status {facts.check!r}.")
    if facts.check == "blocking" and not facts.blocking:
        # Only a clean check leaves the loop: a failed check with nothing to
        # fix is no pass, and no assembler round can make it one.
        return _blocked("Check", "The check failed without reporting a finding.")

    blocking = frozenset(facts.blocking) if facts.check == "blocking" else frozenset()
    try:
        r = int(state.get("fix_round", 0) or 0)
    except (TypeError, ValueError):
        r = 0
    if r <= 0:
        return _agents("Check", ["assemble-1"])

    unit = f"assemble-{r}"
    if facts.assemble_ok_rounds < r:
        n = _attempts(state, unit)
        if n >= MAX_ATTEMPTS:
            return _blocked("Check", f"The {unit} agent gave no valid report after {n} attempts.")
        return _agents("Check", [unit], [(unit, "retry")] if n >= 1 else [])

    if facts.check == "clean":
        return None
    count = len(blocking)
    floor = _int(state.get("fix_round_floor"))
    if not 0 <= floor <= r:
        floor = 0      # an inconsistent floor grants nothing: the loop must still end
    if r - floor >= MAX_FIX_ROUNDS:
        rounds = f"{r} fix rounds" if not floor else f"{r - floor} more fix rounds ({r} in all)"
        return _blocked("Check", f"{count} blocking finding(s) remain after {rounds}.")
    if r - floor >= 2:
        history = state.get("blocking_history") or []
        if isinstance(history, list) and len(history) > r - 1:
            prev1, prev2 = _as_set(history[r - 1]), _as_set(history[r - 2])
            if prev1 is not None and blocking == prev1 == prev2:
                return _blocked("Check", f"{count} blocking finding(s) were left unchanged by "
                                         f"{r} fix rounds in a row.")
    return _agents("Check", [f"assemble-{r + 1}"])


def decide(state: dict, facts: Facts) -> Decision:
    """Answer what the run does next. Pure: reads ``state`` and ``facts`` only."""
    state = state if isinstance(state, dict) else {}

    # 1. Terminal
    if facts.published:
        return Decision(kind="done", phase="Publish")
    done = state.get("done")
    if isinstance(done, dict) and done:
        if done.get("status") == "published":
            return Decision(kind="done", phase="Publish")
        reason = done.get("reason") or "The run was blocked and has not been started again."
        return Decision(kind="blocked", phase=done.get("phase") if done.get("phase") in PHASES else None,
                        reason=str(reason))

    delivering = (facts.split_done or facts.cleanup_done or facts.rendered_done
                  or facts.deliver_started)
    if not delivering:
        # 2. Plan
        d = _single(state, "Plan", "plan", facts.plan_ok)
        if d:
            return d
        if not facts.domains:
            return _blocked("Plan", "The plan lists no domains.")

        # 3. Research: find, verify, merge, annotate, describe, bib, links
        broadened = frozenset(state.get("broadened") or ())
        domains = set(facts.domains)
        d = _fan_out(state, "Research", "find", facts.domains, facts.find_ok,
                     retry_note="retry", broadened=broadened)
        if d:
            return d
        if domains - set(facts.verify_ok):
            return _run("Research", "verify")
        if not facts.merge_ok:
            return _run("Research", "merge")
        d = _fan_out(state, "Research", "annotate", facts.domains, facts.annotate_ok,
                     retry_note="retry")
        if d:
            return d
        d = _describe(state, facts.describe_plan)
        if d:
            return d
        if domains - set(facts.research_ok):
            return _run("Research", "bib")
        if not facts.links_ok:
            return _run("Research", "links")
        thin = sorted(n for n in set(facts.research_thin) if n in facts.research_ok
                      and n in domains)
        fresh = [f"find-{n}" for n in thin if f"find-{n}" not in broadened]
        if fresh:
            return _agents("Research", fresh, [(u, "broaden") for u in fresh])
        empty = [n for n in thin if n in facts.research_empty]
        if empty:
            return _blocked("Research", f"Domain {empty[0]}: no work was kept after the "
                                        "broaden attempt.")

        # 4. Evidence
        if not facts.gaps_done:
            return _run("Evidence", "gaps")
        if facts.barrier == "blocked":
            return _blocked("Evidence", facts.barrier_reason
                            or "The evidence barrier exited nonzero.")
        if facts.barrier != "ok":
            return _run("Evidence", "barrier")
        if not facts.overrides_done:
            return _run("Evidence", "overrides")

        # 5. Outline
        d = _single(state, "Outline", "outline", facts.outline_ok)
        if d:
            return d
        if not facts.sections:
            return _blocked("Outline", "The outline lists no sections.")

        # 6. Write
        d = _fan_out(state, "Write", "write", facts.sections, facts.write_ok,
                     retry_note="support_lines")
        if d:
            return d

        # 7. Build
        if not facts.build_done:
            return _run("Build", "build")

        # 8. Check loop
        d = _check_loop(state, facts)
        if d:
            return d

    # 9. Deliver and Publish
    if not facts.split_done:
        return _run("Deliver", "split")
    if not facts.cleanup_done:
        return _run("Deliver", "cleanup")
    if not facts.rendered_done:
        return _run("Deliver", "render")
    if not facts.summary_done:
        return _run("Deliver", "summary")
    return Decision(kind="publish", phase="Publish")


# =============================================================== the review
#
# Everything below reads or writes the review folder W. Paths are relative
# to W unless a name says otherwise.

REQUEST_PATH = f"{PIPELINE_DIR}/request.json"
STALE_DIR = f"{PIPELINE_DIR}/stale"
WORKER_LOG = f"{PIPELINE_DIR}/steps/worker.log"
PLAN_MD = "lit-review-plan.md"
OUTLINE_MD = views.OUTLINE_MD
PROGRESS = "task-progress.md"
# How long one ``next`` call waits for the worker, and the step runner's Bash
# timeout, which must outlast it. One value sets both (``start`` prints the
# timeout in the workflow's args), so they cannot drift apart.
#
# The wait must cover the longest stretch the worker runs without an agent
# (measured 41-139 s for Evidence): in Claude Code's Linux sandbox (bwrap, one
# PID namespace per Bash call) the detached worker dies when the Bash call
# that started it returns, so a stretch longer than one call is killed and
# restarted until the restarts run out. 480 s plus the margin stays inside
# the Bash tool's standard 600 s maximum; a host that needs more sets
# PHILLIT_NEXT_WAIT and raises BASH_MAX_TIMEOUT_MS to match. The margin
# leaves room for the publish that runs inside a ``next`` call.
NEXT_WAIT = 480.0
NEXT_WAIT_ENV = "PHILLIT_NEXT_WAIT"
NEXT_WAIT_RANGE = (30, 7200)
# How hard the literature finders work: PHILLIT_FINDER_EFFORT, one of
# FINDER_EFFORTS; unset or empty is FINDER_EFFORT_DEFAULT. ``start`` stores it
# in ``launch``, every finder's agents action carries it (so the agent
# definition's own effort never reaches a finder), and ``issue_units`` records
# each level a finder was issued at in ``finder_efforts`` for the summary.
FINDER_EFFORT_ENV = "PHILLIT_FINDER_EFFORT"
FINDER_EFFORTS = briefs.FINDER_EFFORTS
FINDER_EFFORT_DEFAULT = briefs.FINDER_EFFORT_DEFAULT
STEP_TIMEOUT_MARGIN = 80
# The Bash tool's largest timeout: BASH_MAX_TIMEOUT_MS, else Claude Code's
# standard 600 s. ``start`` refuses a wait whose timeout would exceed it. The
# Bash tool reads the variable from Claude Code's environment only; ``start``
# also sees the workspace .env, so a value set only there passes this check
# and still does not raise the Bash tool's limit (the docs say where it goes).
BASH_MAX_ENV = "BASH_MAX_TIMEOUT_MS"
BASH_MAX_DEFAULT_MS = 600_000
# Call-bound hosts (PL-55). Where the worker dies with the Bash call that
# started it (Claude Code's Linux sandbox), a step must not start unless it
# fits the rest of the call, and the long steps bound their network passes by
# the call's end. ``call_bound`` decides: PHILLIT_CALL_BOUND=1/0 forces it;
# unset, it holds on Linux when the CLI marked the command sandboxed
# (``SANDBOX_RUNTIME=1``, set by Claude Code 2.1.333 for every sandboxed
# Bash command). Not call-bound, nothing below applies.
CALL_BOUND_ENV = "PHILLIT_CALL_BOUND"
# Seconds of the call a step needs left to start, measured over 11 local run
# journals (2026-12-01): barrier max 393 s, gaps max 139 s, every other step
# 6 s or less. Verify and bib measured on one call-bound box run
# (2026-12-03, 7 domains): Verify max 130 s per domain (1.5-2.7 s per new
# work, so 180 s covers about 65 works at the slow rate), bib max 82 s per
# domain (58 entries). Verify stops near ``until`` (one lookup may still
# start) and resumes from its checkpoint; the bib step starts no further
# domain near ``until`` (BIB_UNTIL_MARGIN). Merge and links measured on one
# call-bound box run (2026-12-05, 6 domains, about 300 works): 1.7 s and
# 1.1 s, so STEP_FLOOR_DEFAULT covers them.
STEP_FLOOR = {"gaps": 180.0, "barrier": 420.0, "verify": 180.0, "bib": 120.0}
STEP_FLOOR_DEFAULT = 30.0
# With a longer wait the barrier asks for more: its tail
# (evidence_barrier.UNTIL_TAIL_SECONDS, 270 s) plus UNTIL_MARGIN plus 300 s
# of article fetch, heals and corroboration, but never more than a fresh
# call leaves (the wait minus 60 s). So at a 900 s wait a barrier after a
# long gap pass yields to a fresh call instead of running with a fifth of
# the window. A test ties this to the barrier's tail.
BARRIER_FULL_FLOOR = 600.0


def step_floor(step: str, wait: float) -> float:
    """Seconds of the call ``step`` needs left to start (call-bound only)."""
    if step == "barrier":
        return max(STEP_FLOOR["barrier"], min(BARRIER_FULL_FLOOR, wait - 60.0))
    return STEP_FLOOR.get(step, STEP_FLOOR_DEFAULT)
# The long steps get ``--until`` = the call's end minus this.
UNTIL_MARGIN = 30.0
# The least wait ``start`` accepts on a call-bound host: the barrier's floor
# plus 60 s for the call's own work before the step (start-up, spawn,
# gathering the facts), so the barrier fits a fresh call.
CALL_BOUND_MIN_WAIT = 480
# A step that yielded this many calls in a row runs anyway, bounded by
# --until: a call whose own overhead always leaves less than the floor must
# not stall the review on endless yields.
MAX_YIELDS = 2
# ... but only with at least this much of the call left (UNTIL_MARGIN plus a
# minute for parsing and the writes); with less, the run blocks and says to
# raise the wait, since a step started then would be killed mid-way.
ESCALATE_MIN_SECONDS = 90.0
EXHAUSTED_REASON = ("the pipeline worker failed 3 times; see "
                    "intermediate_files/pipeline/steps/")
SUPERSEDED = {"action": "superseded"}
NOTE_TEXT = {"retry": briefs.RETRY_NOTE, "broaden": briefs.BROADEN_NOTE,
             "support_lines": briefs.SUPPORT_LINES_NOTE}
# A new start retries these deterministic steps when their record failed:
# otherwise a barrier that exited nonzero, or a checker that crashed, would
# block the review for good although the cause (a key, a tool) was fixed.
# References and the check are retried after any result that is not "ok".
RETRY_ON_START = {"barrier": ("blocked", "crashed")}
RETRY_UNLESS_OK = ("refs", "check")


class _Superseded(Exception):
    """Another run owns the review now: the worker stops without writing."""


def _now() -> str:
    return pipeline_store._utc_now()


def _posix(path) -> str:
    return Path(path).resolve().as_posix()


def _read_json(path: Path):
    try:
        return pipeline_store.loads_json(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_text_atomic(path: Path, text: str) -> None:
    briefs._atomic_write_text(Path(path), text)


def _write_json_atomic(path: Path, obj) -> None:
    _write_text_atomic(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def _record(ctx, unit: str) -> dict | None:
    try:
        rec = ctx.store.read_record(unit)
    except StoreError:
        return None
    return rec if isinstance(rec, dict) else None


def _result(rec: dict | None) -> dict:
    res = (rec or {}).get("result")
    return res if isinstance(res, dict) else {}


def _int(value, default=0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def request(ctx) -> dict:
    data = _read_json(ctx.workdir / REQUEST_PATH)
    return data if isinstance(data, dict) else {}


def review_title(ctx) -> str:
    """The title Build gives the review's frontmatter: the plan's H1, else the
    request topic, else the review name -- the first that passes
    assemble_review's title rule (the one rule; never a second copy). The
    topic is the user's whole prompt and can run to thousands of characters,
    which the rule drops."""
    try:
        md = (ctx.workdir / PLAN_MD).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        md = ""
    for candidate in (briefs.plan_title(md), request(ctx).get("topic")):
        if isinstance(candidate, str):
            valid = title_rule(candidate, lambda _reason: None)
            if valid is not None:
                return valid
    return ctx.name     # workdir.py's NAME_RE: 1-64 ASCII characters, always a valid title


def plan_data(ctx) -> dict:
    data = _read_json(briefs.plan_json_path(ctx.store))
    return data if isinstance(data, dict) else {}


def outline_data(ctx) -> dict:
    data = _read_json(briefs.outline_json_path(ctx.store))
    return data if isinstance(data, dict) else {}


def _plan_domain(ctx, n: int) -> dict:
    for d in plan_data(ctx).get("domains") or []:
        if isinstance(d, dict) and d.get("n") == n:
            return d
    raise KeyError(f"plan.json has no domain {n}")


def _outline_section(ctx, n: int) -> dict:
    for s in outline_data(ctx).get("sections") or []:
        if isinstance(s, dict) and s.get("n") == n:
            return s
    raise KeyError(f"outline.json has no section {n}")


def _override_lines(ctx) -> list[str]:
    path = ctx.workdir / pipeline_steps.OVERRIDES_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    return [line for line in text.split("\n") if line.strip()]


def _override_keys(lines: list[str]) -> set[str]:
    keys = set()
    for line in lines:
        if line.startswith(pipeline_steps.OVERRIDE_PREFIX):
            head = line[len(pipeline_steps.OVERRIDE_PREFIX):].partition(" (")[0]
            keys.update(k.strip() for k in head.split(",") if k.strip())
    return keys


# ----------------------------------------------------------------- units


def _report_rel(unit: str) -> str:
    return f"{briefs.REPORTS_DIR}/{unit}.json"


def _brief_rel(unit: str) -> str:
    return f"{briefs.BRIEF_OUT_DIR}/{unit}.md"


def _plan_fields(ctx, n, req):
    pdfs = []
    for a in req.get("anchors") or []:
        res = a.get("result") if isinstance(a, dict) else None
        slug = res.get("slug") if isinstance(res, dict) and res.get("status") == "ok" else None
        if slug:
            pdf = ctx.workdir / pipeline_steps.FULLTEXT_DIR / f"{slug}.pdf"
            if pdf.is_file():
                pdfs.append(_posix(pdf))
    return {"topic": req.get("topic") or "", "anchor_pdfs": ", ".join(pdfs) or "none",
            "output_path": _posix(ctx.workdir / PLAN_MD),
            "plan_json_path": _posix(briefs.plan_json_path(ctx.store))}


RESEARCH_DIR = "intermediate_files/research"
JSON_DIR = "intermediate_files/json"


def _candidates_rel(n) -> str:
    return f"{RESEARCH_DIR}/candidates-{n}.json"


def _slugs_rel(n) -> str:
    return f"{RESEARCH_DIR}/slugs-{n}.json"


def _verified_rel(n) -> str:
    return f"{RESEARCH_DIR}/verified-{n}.json"


def _annotations_rel(n) -> str:
    return f"{RESEARCH_DIR}/annotations-{n}.json"


def _captures_rel(n) -> str:
    return f"{RESEARCH_DIR}/captures-{n}"


def _domain_fields(ctx, n, req):
    d = _plan_domain(ctx, n)
    questions = "\n".join(f"- {q}" for q in d.get("key_questions") or []) or "- (none given)"
    return {"domain_n": str(n), "domain_name": d["name"], "focus": d["focus"],
            "key_questions": questions, "topic": req.get("topic") or "",
            "other_domains": briefs.other_domains_text(plan_data(ctx), n)}


def _finder_fields(ctx, n, req):
    return {**_domain_fields(ctx, n, req),
            "candidates_path": _posix(ctx.workdir / _candidates_rel(n))}


def _slice_rel(n) -> str:
    return f"{RESEARCH_DIR}/works-{n}.json"      # research_merge.slice_rel


def _annotator_fields(ctx, n, req):
    return {**_domain_fields(ctx, n, req),
            "works_path": _posix(ctx.workdir / _slice_rel(n)),
            "annotations_path": _posix(ctx.workdir / _annotations_rel(n))}


def _rd():
    """``research_describe``, imported on first use (it pulls in the bib
    builder, which most ``next`` calls never need)."""
    import research_describe  # noqa: PLC0415

    return research_describe


def _describer_fields(ctx, k, req):
    rd = _rd()
    return {"batch": str(k), "manifest_path": _posix(ctx.workdir / rd.manifest_rel(k)),
            "output_path": _posix(ctx.workdir / rd.output_rel(k))}


def _manifest_captures(w: Path, k) -> list[str]:
    """The capture of every web work batch k's manifest names (a describe
    record's inputs)."""
    data = _read_json(Path(w) / _rd().manifest_rel(k))
    out = []
    for e in (data.get("works") if isinstance(data, dict) else None) or []:
        web = e.get("web") if isinstance(e, dict) else None
        rel = web.get("capture_path") if isinstance(web, dict) else None
        if isinstance(rel, str) and rel and rel not in out:
            out.append(rel)
    return out


def _capture_files(w: Path, n) -> list[str]:
    """Every file in ``research/captures-<n>/``: a find record binds them
    as outputs, though a reissue never moves them aside (an earlier round's
    web pointers name them)."""
    base = Path(w) / _captures_rel(n)
    if not base.is_dir():
        return []
    return sorted(f"{_captures_rel(n)}/{p.name}" for p in base.iterdir() if p.is_file())


def _slice_captures(w: Path, n) -> list[str]:
    """The capture of every web record domain n's works slice names (an
    annotate record's inputs)."""
    data = _read_json(Path(w) / _slice_rel(n))
    out = []
    for rec in (data.get("records") if isinstance(data, dict) else None) or []:
        web = rec.get("web") if isinstance(rec, dict) else None
        rel = web.get("capture_path") if isinstance(web, dict) else None
        if isinstance(rel, str) and rel and rel not in out:
            out.append(rel)
    return out


def shared_works_text(ctx, domains=None) -> str | None:
    """The outline brief's list of shared works (``outline_links``, what
    Build will make of the domain bibs), or None while ``links`` is not
    current or its file is missing (not ready)."""
    if domains is None:
        domains = [d["n"] for d in plan_data(ctx).get("domains") or []
                   if isinstance(d, dict) and isinstance(d.get("n"), int)]
    try:
        if not domains or not pipeline_steps.links_current(
                ctx, len(domains), current=lambda m: bib_current(ctx, m)):
            return None
        return briefs.shared_works_block(pipeline_steps.outline_links(ctx))
    except Exception:  # noqa: BLE001 - a links file that cannot be read is not ready
        return None


def _outline_fields(ctx, n, req):
    """The outline brief's fields; writes the planner's views first
    (``pipeline_views.write_planner_view``), from today's domain bibs."""
    shared = shared_works_text(ctx)
    if shared is None:
        # decide issues the outline only after links (Research precedes it).
        raise RuntimeError("the outline brief needs current links")
    return {"topic": req.get("topic") or "",
            "shared_works": shared,
            "target_length_line": briefs.target_length_line(req.get("target_length")),
            "bib_files": ", ".join(views.write_planner_view(ctx.workdir, _domain_numbers(ctx))),
            "plan_path": _posix(ctx.workdir / PLAN_MD),
            "override_lines": briefs.override_block(_override_lines(ctx)),
            "output_path": _posix(ctx.workdir / OUTLINE_MD),
            "outline_json_path": _posix(briefs.outline_json_path(ctx.store))}


def _writer_fields(ctx, n, req):
    """The writer brief's fields; writes the section's view first
    (``pipeline_views.write_section_view``: its domains' High and Medium
    works, the works the outline names for it and every override work)."""
    section = _outline_section(ctx, n)
    lines = _override_lines(ctx)
    return {"section_heading": section["heading"].strip(),
            "outline_path": _posix(ctx.workdir / OUTLINE_MD),
            "bib_files": _posix(ctx.workdir / views.write_section_view(
                ctx.workdir, _domain_numbers(ctx), section, _override_keys(lines))),
            "override_lines": briefs.override_block(lines),
            "output_path": _posix(ctx.workdir / f"synthesis-section-{n}.md")}


def _round_note(ctx, r: int) -> str:
    if r <= 1:
        return ""
    prev = accepted_report(ctx, f"assemble-{r - 1}")
    if prev is None:
        return ""
    note = (f"Round {r - 1} reported {len(prev['fixed'])} fix(es) and left "
            f"{len(prev['left'])} finding(s). The findings file lists what still blocks "
            f"after that round; a finding you leave again goes in `left` again, with its reason.")
    if prev["left"]:
        note += "\n\nLeft in round " + str(r - 1) + ":\n" + "\n".join(
            f"- {x['finding']} (reason: {x['reason']})" for x in prev["left"])
    return note


def _assembler_fields(ctx, n, req):
    root = ctx.scripts.parent.parent.parent
    return {"round": str(n), "round_note": _round_note(ctx, n),
            "review_path": _posix(ctx.workdir / f"literature-review-{ctx.name}.md"),
            "bib_path": _posix(ctx.workdir / f"literature-{ctx.name}.bib"),
            "findings_path": _posix(ctx.workdir / pipeline_steps.FINDINGS_PATH),
            "conventions_path": _posix(root / "docs" / "conventions.md"),
            "waivable_kinds": pipeline_steps.WAIVABLE_KINDS}


@dataclass(frozen=True)
class UnitSpec:
    role: str
    agent: str
    phase: str
    owned: Callable[[int | None], list[str]]        # files the unit writes, rel to W
    output: Callable[[int | None], str | None]      # its expected output, rel to W
    inputs: Callable[[int | None], list[str]]       # files its record binds besides its outputs
    fields: Callable                                # (ctx, n, request) -> brief fields
    label: Callable                                 # (ctx, n) -> dispatch label
    # Files the record binds beyond ``owned`` and ``inputs``, found at
    # completion: (W, n) -> rel paths. Never moved aside on a reissue.
    bound_outputs: Callable = lambda w, n: []
    bound_inputs: Callable = lambda w, n: []


def _heading_text(ctx, n):
    try:
        return _outline_section(ctx, n)["heading"].strip().lstrip("#").strip()
    except KeyError:
        return f"section {n}"


def _domain_name(ctx, n):
    try:
        return _plan_domain(ctx, n)["name"]
    except KeyError:
        return f"domain {n}"


# The labels are an interface: phillit-service builds its live progress view
# from them ("Domain n: <name>", "Write section n: <heading>", "Fix round n").
# Tell the service before changing their shape.
UNITS: dict[str, UnitSpec] = {
    "plan": UnitSpec(
        role="planner", agent="literature-review-planner", phase="Plan",
        owned=lambda n: [PLAN_MD, f"{PIPELINE_DIR}/plan.json", _report_rel("plan")],
        output=lambda n: PLAN_MD,
        inputs=lambda n: [_brief_rel("plan")],
        fields=_plan_fields, label=lambda ctx, n: "Plan the review's domains"),
    "find": UnitSpec(
        role="finder", agent="literature-finder", phase="Research",
        owned=lambda n: [_candidates_rel(n), _slugs_rel(n), _report_rel(f"find-{n}")],
        output=lambda n: _candidates_rel(n),
        inputs=lambda n: [_brief_rel(f"find-{n}"), f"{PIPELINE_DIR}/plan.json"],
        fields=_finder_fields, label=lambda ctx, n: f"Domain {n}: {_domain_name(ctx, n)}",
        bound_outputs=_capture_files),
    "annotate": UnitSpec(
        role="annotator", agent="literature-annotator", phase="Research",
        owned=lambda n: [_annotations_rel(n), _report_rel(f"annotate-{n}")],
        output=lambda n: _annotations_rel(n),
        inputs=lambda n: [_brief_rel(f"annotate-{n}"), _slice_rel(n)],
        fields=_annotator_fields,
        label=lambda ctx, n: f"Domain {n}: {_domain_name(ctx, n)} (notes)",
        bound_inputs=_slice_captures),
    "describe": UnitSpec(
        role="describer", agent="literature-describer", phase="Research",
        owned=lambda k: [_rd().output_rel(k), _report_rel(f"describe-{k}")],
        output=lambda k: _rd().output_rel(k),
        inputs=lambda k: [_brief_rel(f"describe-{k}"), _rd().manifest_rel(k)],
        fields=_describer_fields,
        label=lambda ctx, k: f"Describe works: batch {k}",
        bound_inputs=_manifest_captures),
    "outline": UnitSpec(
        role="synthesis-planner", agent="synthesis-planner", phase="Outline",
        owned=lambda n: [OUTLINE_MD, f"{PIPELINE_DIR}/outline.json", _report_rel("outline")],
        output=lambda n: OUTLINE_MD,
        inputs=lambda n: [_brief_rel("outline")],
        fields=_outline_fields, label=lambda ctx, n: "Plan synthesis structure"),
    "write": UnitSpec(
        role="writer", agent="synthesis-writer", phase="Write",
        owned=lambda n: [f"synthesis-section-{n}.md", _report_rel(f"write-{n}")],
        output=lambda n: f"synthesis-section-{n}.md",
        inputs=lambda n: [_brief_rel(f"write-{n}"), f"{PIPELINE_DIR}/outline.json", OUTLINE_MD],
        fields=_writer_fields,
        label=lambda ctx, n: f"Write section {n}: {_heading_text(ctx, n)}"),
    "assemble": UnitSpec(
        role="assembler", agent="review-assembler", phase="Check",
        owned=lambda n: [_report_rel(f"assemble-{n}")],
        output=lambda n: None,
        inputs=lambda n: [],
        fields=_assembler_fields, label=lambda ctx, n: f"Fix round {n}"),
}


def unit_spec(unit: str) -> tuple[UnitSpec, int | None]:
    prefix, _, num = unit.partition("-")
    spec = UNITS.get(prefix)
    if spec is None or (prefix in ("plan", "outline")) != (num == ""):
        raise ValueError(f"unknown unit: {unit!r}")
    if num and not num.isdigit():
        raise ValueError(f"unknown unit: {unit!r}")
    return spec, (int(num) if num else None)


def _expected_output(ctx, spec: UnitSpec, n) -> str | None:
    rel = spec.output(n)
    return _posix(ctx.workdir / rel) if rel else None


def accepted_report(ctx, unit: str) -> dict | None:
    """The report of a unit that ``complete_unit`` accepted (it has a record),
    validated again against the attempt the record names."""
    rec = _record(ctx, unit)
    if rec is None:
        return None
    spec, n = unit_spec(unit)
    return briefs.read_report(ctx.store, unit, spec.role,
                              expected_output=_expected_output(ctx, spec, n),
                              expected_attempt=_result(rec).get("attempt"))


def _move_aside(ctx, unit: str, attempt: str) -> list[str]:
    """Move every owned file of ``unit`` that exists to
    ``stale/<attempt>/<rel>``, where ``attempt`` is the attempt about to be
    issued. Returns the moved paths."""
    spec, n = unit_spec(unit)
    moved = []
    for rel in spec.owned(n):
        src = ctx.workdir / rel
        if not src.is_file():
            continue
        dst = ctx.workdir / STALE_DIR / attempt / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, dst)
        moved.append(rel)
    return moved


_ROUND_RE = re.compile(r"^candidates-(\d+)\.r(\d+)\.json$")


def _round_copies(ctx, n: int) -> list[tuple[str, str]]:
    """(source, copy) pairs that keep find-<n>'s accepted round before a
    broaden: candidates, slug file and report under the next free ``.r<k>``
    (``research_verify.round_files``, ``research_bib.slug_round_rels`` and
    ``report_round_rels`` read them). The copies are the pipeline's: never
    owned by a unit, never moved aside."""
    base = ctx.workdir / RESEARCH_DIR
    taken = [int(m.group(2)) for p in (base.iterdir() if base.is_dir() else ())
             if (m := _ROUND_RE.match(p.name)) and int(m.group(1)) == n]
    k = max(taken, default=0) + 1
    return [(_candidates_rel(n), f"{RESEARCH_DIR}/candidates-{n}.r{k}.json"),
            (_slugs_rel(n), f"{RESEARCH_DIR}/slugs-{n}.r{k}.json"),
            (_report_rel(f"find-{n}"), f"{RESEARCH_DIR}/find-{n}.r{k}.report.json")]


def _keep_round(ctx, unit: str) -> list[str]:
    """Copy the accepted round of ``unit`` (a find unit about to be
    broadened) to its ``.r<k>`` names, byte for byte; returns the copies.
    Only a current record is a round: a find without one has nothing the
    later rounds could build on."""
    _, n = unit_spec(unit)
    if not _unit_current(ctx, unit):
        ctx.store.journal("round_not_kept", unit=unit, why="no current record")
        return []
    made = []
    for src, dst in _round_copies(ctx, n):
        data = (ctx.workdir / src).read_bytes()
        pipeline_steps._write_bytes_atomic(ctx.workdir / dst, data)
        made.append(dst)
    ctx.store.journal("round_kept", unit=unit, copies=made)
    return made


def issue_units(ctx, state: dict, decision: Decision) -> dict | None:
    """Issue ``decision.units``. First every counter is advanced (attempts,
    issued, broadened, fix_round, next_id) and every new describe batch
    registered (``decision.batches``: ``describe_batches[k] = {ids,
    manifest_sha256: None, attempts: 0, report_failures: 0}``), and the
    state SAVED, so a crash later in the issue never reuses an attempt id;
    then, per unit, its record is dropped, its owned files are moved aside
    and its brief is written. A describe unit first gets its manifest
    (``research_describe.issue_manifest``: written once, adopted or read
    back) and the manifest's hash is saved in state before the brief is
    written; a manifest that cannot be issued (``ManifestError``, an id no
    longer derivable) charges the batch one whole-report failure and the
    unit is left out. A find unit broadened for the first time first has its
    accepted round copied to the ``.r<k>`` names (``_keep_round``), and its
    domain's annotate count starts again. The caller holds the state lock.
    Mutates ``state`` and returns the action (``protocol`` 2), which the
    caller stores, or None when every unit was left out."""
    notes: dict[str, list[str]] = {}
    for unit, kind in decision.notes:
        notes.setdefault(unit, []).append(kind)
    req = request(ctx)
    attempts = state.setdefault("attempts", {})
    issued = state.setdefault("issued", {})
    broadened = state.setdefault("broadened", [])
    new_batches = {int(k): list(ids) for k, ids in decision.batches}
    out_attempts: dict[str, str] = {}
    first_broaden: set[str] = set()
    for unit in decision.units:
        spec, n = unit_spec(unit)
        attempts[unit] = _int(attempts.get(unit)) + 1
        issued[unit] = max(_int(issued.get(unit)), 0) + 1
        out_attempts[unit] = f"{unit}-{issued[unit]}"
        if spec.role == "finder":
            used = state.get("finder_efforts")
            used = used if isinstance(used, list) else []
            effort = stored_finder_effort(state)
            state["finder_efforts"] = used if effort in used else [*used, effort]
        if "broaden" in notes.get(unit, []) and unit not in broadened:
            broadened.append(unit)
            first_broaden.add(unit)
            if spec.role == "finder":
                attempts[f"annotate-{n}"] = 0
        if spec.role == "assembler":
            state["fix_round"] = max(_int(state.get("fix_round")), n)
        if spec.role == "describer" and n in new_batches:
            batches = state.setdefault("describe_batches", {})
            batches.setdefault(str(n), {"ids": new_batches[n], "manifest_sha256": None,
                                        "attempts": 0, "report_failures": 0})
    action_id = _int(state.get("next_id")) + 1
    state["next_id"] = action_id
    ctx.store.save_state(state)

    agents, units = [], []
    needed: dict | None = None
    for unit in decision.units:
        spec, n = unit_spec(unit)
        attempt = out_attempts[unit]
        kinds = notes.get(unit, [])
        if unit in first_broaden and spec.role == "finder":
            _keep_round(ctx, unit)
        ctx.store.drop_record(unit)
        moved = _move_aside(ctx, unit, attempt)
        fields = dict(spec.fields(ctx, n, req))
        if spec.role == "describer":
            if needed is None:
                needed = _describe_needed(ctx)
            sha = _issue_manifest(ctx, state, n, needed)
            if sha is None:
                continue
            fields["manifest_sha256"] = sha
        fields["attempt"] = attempt
        if spec.role == "synthesis-planner":
            state["outline_shared_sha256"] = {attempt: shared_digest(fields["shared_works"])}
        note = " ".join(NOTE_TEXT[k] for k in kinds if k in NOTE_TEXT)
        if "retry" in kinds and issued[unit] > 1:
            reason = _rejection_reason(ctx, unit, f"{unit}-{issued[unit] - 1}")
            if reason:
                note = f"{note} {briefs.refusal_note(reason)}"
        if spec.role == "assembler":
            fields["round_note"] = " ".join(x for x in (note, fields.get("round_note", "")) if x)
        else:
            fields["attempt_note"] = note
        brief = briefs.write_brief(ctx.store, unit, spec.role, fields)
        prompt = briefs.dispatch_prompt(spec.role, brief)
        entry = {"agent": spec.agent, "label": spec.label(ctx, n), "prompt": prompt}
        if spec.role == "finder":
            entry["effort"] = stored_finder_effort(state)
        agents.append(entry)
        units.append(unit)
        ctx.store.journal("issue", unit=unit, attempt=attempt, notes=kinds, moved=moved)
    if not agents:
        return None
    return {"id": action_id, "kind": "agents", "phase": decision.phase, "protocol": PROTOCOL,
            "units": units, "attempts": {u: out_attempts[u] for u in units},
            "agents": agents, "settled": False}


def _rejection_reason(ctx, unit: str, attempt: str) -> str | None:
    """The reason of the last ``unit_rejected`` journal line of ``unit``'s
    attempt ``attempt``; None when that attempt was not refused (it was
    never completed) or the journal cannot be read."""
    try:
        lines = ctx.store.journal_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if (isinstance(e, dict) and e.get("event") == "unit_rejected"
                and e.get("unit") == unit and e.get("attempt") == attempt
                and isinstance(e.get("reason"), str) and e["reason"].strip()):
            return e["reason"]
    return None


def _describe_needed(ctx) -> dict:
    """``{content id: work}`` Describe must describe now; {} when it cannot
    be read (every manifest then fails to issue and is charged)."""
    domains = [d["n"] for d in plan_data(ctx).get("domains") or []
               if isinstance(d, dict) and isinstance(d.get("n"), int)]
    try:
        return pipeline_steps.describe_needed(ctx, len(domains))
    except Exception as exc:  # noqa: BLE001 - charged per batch, never a crash
        ctx.store.journal("describe_needed_failed", error=f"{type(exc).__name__}: {exc}")
        return {}


def _charge_describe(state: dict, k: int, why: str | None, acceptance=None) -> None:
    """Charge batch k one attempt (``research_describe.charge_attempt``): a
    whole-report failure with ``why``, else ``acceptance``'s per-id failures."""
    rd = _rd()
    batches = state.setdefault("describe_batches", {})
    batch = batches.get(str(k))
    if not isinstance(batch, dict):
        return
    if acceptance is None:
        acceptance = rd.Acceptance([], {}, [why or "the attempt failed"])
    ids = state.get("describe_id_attempts")
    batch, ids = rd.charge_attempt(batch, ids if isinstance(ids, dict) else {}, acceptance)
    batches[str(k)] = batch
    state["describe_id_attempts"] = ids


def _issue_manifest(ctx, state: dict, k: int, needed: dict) -> str | None:
    """Batch k's manifest written (or read back) and its hash SAVED in state;
    None when it cannot be issued: the attempt is charged as a whole-report
    failure (the issue counted it) and the batch is left out."""
    rd = _rd()
    batch = (state.get("describe_batches") or {}).get(str(k))
    try:
        if not isinstance(batch, dict):
            raise rd.ManifestError(f"batch {k} is not registered")
        _obj, sha = rd.issue_manifest(ctx.workdir, k, batch, needed)
    except (rd.ManifestError, KeyError, ValueError, OSError) as exc:
        why = f"{type(exc).__name__}: {exc}"
        _charge_describe(state, k, f"the manifest could not be issued: {why}")
        ctx.store.save_state(state)
        ctx.store.journal("describe_manifest_failed", unit=f"describe-{k}", error=why)
        return None
    batch["manifest_sha256"] = sha
    ctx.store.save_state(state)
    return sha


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ""


def _semantic_errors(ctx, unit: str, spec: UnitSpec, n, data: dict, result: dict) -> list[str]:
    w = ctx.workdir
    if spec.role == "planner":
        try:
            md = (w / PLAN_MD).read_text(encoding="utf-8")
        except OSError:
            return [f"{PLAN_MD} is missing"]
        return briefs.validate_plan(_read_json(briefs.plan_json_path(ctx.store)), md)
    if spec.role == "synthesis-planner":
        try:
            md = (w / OUTLINE_MD).read_text(encoding="utf-8")
        except OSError:
            return [f"{OUTLINE_MD} is missing"]
        result["keys_digest"] = keys_digest(ctx)
        domains = _domain_numbers(ctx)
        data = _read_json(briefs.outline_json_path(ctx.store))
        errors = briefs.validate_outline(
            data, md, views.domain_bib_names(w, domains),
            required_bibs=views.domain_bib_names_with_works(w, domains))
        if not errors:
            # A works key no domain bib holds is dropped, not refused.
            result["works_dropped"] = briefs.unknown_outline_works(
                data, views.known_keys(w, domains))
        return errors
    if spec.role == "finder":
        return _finder_errors(ctx, n, data, result)
    if spec.role == "annotator":
        rb = pipeline_steps._research_bib(ctx)
        ann = _read_json(w / _annotations_rel(n))
        if ann is None:
            return [f"{_annotations_rel(n)} is missing or not JSON"]
        slice_ = _read_json(w / _slice_rel(n))
        if not isinstance(slice_, dict):
            return [f"{_slice_rel(n)} is missing or not JSON"]
        errors = rb.validate_domain_annotations(ann, slice_)
        if errors:
            return errors
        works = ann["works"]
        result["annotations_version"] = rb.ANNOTATIONS_VERSION
        result["kept"] = sum(1 for x in works if x["decision"] == "keep")
        result["dropped"] = len(works) - result["kept"]
        return []
    if spec.role == "writer":
        path = w / spec.output(n)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return [f"{spec.output(n)} is missing"]
        try:
            heading = _outline_section(ctx, n)["heading"].strip()
        except (KeyError, AttributeError):
            return [f"outline.json has no heading for section {n}"]
        if _first_line(text) != heading:
            return [f"{spec.output(n)} does not start with the outline's heading {heading!r}"]
        from lint_md import extract_citations  # noqa: PLC0415
        if extract_citations(text) and not data["support_lines"]:
            return ["the section cites works but the report lists no support line"]
        result["citations"] = len(extract_citations(text))
        result["keys_digest"] = keys_digest(ctx)
        return []
    return []


def _domain_numbers(ctx) -> list[int]:
    return [d["n"] for d in plan_data(ctx).get("domains") or []
            if isinstance(d, dict) and isinstance(d.get("n"), int)]


def keys_digest(ctx) -> str | None:
    """Today's ``keys_digest`` over every domain's ``bib-<n>`` record
    (``pipeline_steps.generation_digests``), or None while one is missing.
    The outline and every section bind it: a key rename, or a rating change
    under unchanged keys, stales them."""
    domains = _domain_numbers(ctx)
    if not domains:
        return None
    try:
        digests = pipeline_steps.generation_digests(ctx, domains)
    except StoreError:
        return None
    return digests["keys_digest"] if digests else None


def _finder_errors(ctx, n: int, data: dict, result: dict) -> list[str]:
    """The finder's files: the candidates file's shape (every API pointer's
    ``file`` a present file under ``intermediate_files/json/``, every web
    pointer's capture present in ``research/captures-<n>/``), every file
    ``listed_per_search`` names present under ``intermediate_files/json/``,
    and the slug file's shape (``research_bib.check_slugs``)."""
    w = ctx.workdir
    rv = pipeline_steps._research_verify(ctx)
    rb = pipeline_steps._research_bib(ctx)
    rel = _candidates_rel(n)
    cand = _read_json(w / rel)
    if not isinstance(cand, dict) or not isinstance(cand.get("candidates"), list):
        return [f"{rel} is missing or not a candidates file (an object with a candidates list)"]
    errors = []
    if cand.get("version") != 1:
        errors.append(f"{rel}: version is not 1")
    if cand.get("domain") != n:
        errors.append(f"{rel}: domain is not {n}")
    for i, c in enumerate(cand["candidates"]):
        where = f"{rel}: candidates[{i}]"
        if not isinstance(c, dict):
            errors.append(f"{where} is not an object")
        elif c.get("stage") == "web":
            name = rv._capture_name(c.get("capture"))
            if not isinstance(c.get("url"), str) or not c["url"].strip():
                errors.append(f"{where} is a web candidate without a url")
            if name is None:
                errors.append(f"{where}: capture must be a file name in {_captures_rel(n)}/")
            elif not (w / _captures_rel(n) / name).is_file():
                errors.append(f"{where}: capture {_captures_rel(n)}/{name} is missing")
        else:
            file_rel = rv._json_rel(c.get("file"))
            if file_rel is None:
                errors.append(f"{where}: file must be a path under {JSON_DIR}/")
            elif not (w / file_rel).is_file():
                errors.append(f"{where}: file {file_rel} is missing")
            rec = c.get("record")
            if isinstance(rec, bool) or not isinstance(rec, (int, str)) or rec == "":
                errors.append(f"{where}: record must be an index or an identifier")
    for out in data["listed_per_search"]:
        out_rel = rv._json_rel(out)
        if out_rel is None:
            errors.append(f"listed_per_search names {out!r}, not a path under {JSON_DIR}/")
        elif not (w / out_rel).is_file():
            errors.append(f"listed_per_search names {out_rel}, which is missing")
    errors += rb.check_slugs(w / _slugs_rel(n))
    result["candidates"] = len(cand["candidates"])
    return errors


def complete_unit(ctx, unit: str, attempt: str | None, *, state: dict | None = None,
                  action: dict | None = None) -> bool:
    """Accept an agent unit's attempt (R11): a valid report for this attempt
    and the expected output, plus the role's semantic checks. Only then is
    the record written, binding the unit's inputs and its owned outputs (an
    assembler's: its report) by hash. The owned files are hashed before the
    report is read and again after the checks; a difference fails the
    attempt, so the record binds exactly the bytes that were validated. A
    rejection writes a journal line saying why and nothing else, except for
    a describe unit (``_complete_describe``), which charges its batch on
    every outcome and needs the run ``state`` (the caller's, under its
    lock). ``action``: the action the attempt belongs to; one without
    ``protocol`` 2 (issued by the per-domain Research) is never adopted.

    The inputs are hashed here, at completion, not at issue. That is sound
    because no step runs while an attempt is out: the one worker per review
    (an OS lock) returns without deciding while an ``agents`` action is
    unsettled, and completes its units before ``decide`` can run a step
    such as ``merge`` that rewrites a slice. So an input that differs from
    the attempt's is a hand edit, outside the supported pipeline. (The
    synthesis planner's shared-works digest is saved at issue for another
    reason: the outline stays current only while the shared works its brief
    listed are today's.)"""
    def reject(why: str) -> bool:
        ctx.store.journal("unit_rejected", unit=unit, attempt=attempt, reason=why)
        return False

    if action is not None and action.get("protocol") != PROTOCOL:
        return reject("the action was issued by an older pipeline protocol")

    try:
        spec, n = unit_spec(unit)
    except ValueError:
        # A unit of an older pipeline (a research-<n> action still out when
        # the review was continued after the switch to find and annotate):
        # its unit no longer exists, so its stage runs again.
        return reject("the unit is not one this pipeline knows")
    if not attempt:
        return reject("the action names no attempt id for this unit")
    if spec.role == "describer":
        if state is None:
            return reject("a describe unit is completed only with the run state")
        return _complete_describe(ctx, unit, spec, n, attempt, state, reject)

    def bound():
        return [*spec.owned(n), *spec.bound_outputs(ctx.workdir, n)]

    owned = manifest(ctx.workdir, bound())      # the bytes that are validated
    data, why = briefs.load_report(ctx.store, unit)
    if data is None:
        return reject(why or "no report")
    errors = briefs.validate_report(spec.role, data,
                                    expected_output=_expected_output(ctx, spec, n),
                                    expected_attempt=attempt)
    if errors:
        return reject("; ".join(errors))
    result = {"attempt": attempt, "role": spec.role, "step_status": "ok"}
    errors = _semantic_errors(ctx, unit, spec, n, data, result)
    if errors:
        return reject("; ".join(errors))
    if spec.role == "synthesis-planner":
        # The digest of the shared works the brief of THIS attempt carried
        # (saved at issue): the outline is current while it is today's.
        issued = (state if state is not None else ctx.store.load_state()).get(
            "outline_shared_sha256")
        result["shared_digest"] = issued.get(attempt) if isinstance(issued, dict) else None
    if manifest(ctx.workdir, bound()) != owned:
        return reject("an output of the unit changed while it was being validated")
    inputs = list(dict.fromkeys([*spec.inputs(n), *spec.bound_inputs(ctx.workdir, n)]))
    ctx.store.write_record(unit, inputs=manifest(ctx.workdir, inputs),
                           outputs=owned, result=result)
    ctx.store.journal("unit_complete", unit=unit, attempt=attempt, status="ok")
    return True


def _complete_describe(ctx, unit: str, spec: UnitSpec, k: int, attempt: str, state: dict,
                       reject) -> bool:
    """Batch k's attempt: the report (schema, this attempt, the output path,
    the manifest hash saved at issue), the output file's own counts of
    described and abstained works (recorded; the agent reports none, PL-87), then
    ``research_describe.accept`` (it re-hashes the manifest on
    disk and indexes every valid description), then the record. Every
    outcome charges the batch (``charge_attempt``): a failure before
    ``accept``, a missing report or output included, is a whole-report
    failure; ``accept`` charges each invalid description's id."""
    rd = _rd()
    batch = (state.get("describe_batches") or {}).get(str(k))
    if not isinstance(batch, dict):
        return reject(f"batch {k} is not registered")

    def fail(why: str) -> bool:
        _charge_describe(state, k, why)
        return reject(why)

    def bound():
        return list(spec.owned(k))

    owned = manifest(ctx.workdir, bound())
    data, why = briefs.load_report(ctx.store, unit)
    if data is None:
        return fail(why or "no report")
    errors = briefs.validate_report(spec.role, data,
                                    expected_output=_expected_output(ctx, spec, k),
                                    expected_attempt=attempt)
    if errors:
        return fail("; ".join(errors))
    saved = batch.get("manifest_sha256")
    if not saved:
        return fail("the batch's manifest hash was never saved")
    if data["manifest_sha256"] != saved:
        return fail(f"the report's manifest_sha256 is not the issued manifest's ({saved})")
    desc = _read_json(ctx.workdir / spec.output(k))
    if not isinstance(desc, dict) or not isinstance(desc.get("works"), list):
        return fail(f"{spec.output(k)} is missing or not a describer output")
    flags = [d.get("abstained") for d in desc["works"] if isinstance(d, dict)]
    counts = (sum(1 for f in flags if f is False), sum(1 for f in flags if f is True))
    acceptance = rd.accept(ctx.workdir, desc, k, attempt, manifest_sha256=saved)
    _charge_describe(state, k, None, acceptance)
    if acceptance.errors:
        return reject("; ".join(acceptance.errors))
    if manifest(ctx.workdir, bound()) != owned:
        return reject("an output of the unit changed while it was being validated")
    inputs = list(dict.fromkeys([*spec.inputs(k), *spec.bound_inputs(ctx.workdir, k)]))
    ctx.store.write_record(unit, inputs=manifest(ctx.workdir, inputs), outputs=owned,
                           result={"attempt": attempt, "role": spec.role, "step_status": "ok",
                                   "manifest_sha256": saved, "counted": list(counts),
                                   "accepted": len(acceptance.accepted),
                                   "failed": sorted(acceptance.failed)})
    ctx.store.journal("unit_complete", unit=unit, attempt=attempt, status="ok",
                      accepted=len(acceptance.accepted), failed=sorted(acceptance.failed))
    return True


# ----------------------------------------------------------------- facts


def _barrier_plan(ctx) -> dict:
    """``{bib: [(before, after), ...]}`` from the barrier's write plan, or {}:
    the hashes each barrier run announced just before its bib writes."""
    data = _read_json(ctx.workdir / pipeline_steps.BARRIER_PLAN_PATH)
    bibs = data.get("bibs") if isinstance(data, dict) and data.get("version") == 2 else None
    out = {}
    for rel, chain in (bibs or {}).items() if isinstance(bibs, dict) else ():
        if isinstance(chain, list):
            out[rel] = [(p[0], p[1]) for p in chain
                        if isinstance(p, list) and len(p) == 2
                        and isinstance(p[0], str) and isinstance(p[1], str)]
    return out


def _planned_from(chain, start: str, end: str) -> bool:
    """Does the plan's chain of barrier writes lead from ``start`` to ``end``
    (one or more announced writes, along any branch)?"""
    seen, frontier = set(), [start]
    while frontier:
        cur = frontier.pop()
        for b, a in chain:
            if b == cur and a not in seen:
                if a == end:
                    return True
                seen.add(a)
                frontier.append(a)
    return False


# The files the barrier rewrites by design (it runs after Research): the
# domain bibs it stamps and the cleaning ledgers it re-points at them.
_BARRIER_BIB = "literature-domain-"
_BARRIER_LEDGER = "intermediate_files/json/cleaning_ledger-literature-domain-"


def _unit_current(ctx, unit: str, barrier_outputs: dict | None = None,
                  planned: dict | None = None) -> bool:
    """The unit has a record and every bound file still has its hash. A
    domain bib and its cleaning ledger also count as current at the hash
    the barrier left them at: the barrier stamps the bibs and re-points the
    ledgers by design (it runs after Research). A bib also counts at the
    hash the barrier's write plan announced for it, coming from the hash
    this record bound (``planned``): a worker killed between the barrier's
    bib writes and its record must not cost a new bib step. The plan names
    no ledger, so a kill after a ledger's re-point but before the record
    runs the bib step again (deterministic; no agent is issued)."""
    rec = _record(ctx, unit)
    if rec is None or not isinstance(rec.get("inputs"), dict) \
            or not isinstance(rec.get("outputs"), dict):
        return False
    for rel, digest in rec["inputs"].items():
        if sha256_file(ctx.workdir / rel) != digest:
            return False
    for rel, digest in rec["outputs"].items():
        now = sha256_file(ctx.workdir / rel)
        if now == digest:
            continue
        if barrier_outputs and rel.startswith((_BARRIER_BIB, _BARRIER_LEDGER)) \
                and barrier_outputs.get(rel) == now:
            continue
        if planned and rel.startswith(_BARRIER_BIB) \
                and _planned_from(planned.get(rel) or [], digest, now):
            continue
        return False
    return True


def _barrier_outputs(ctx) -> dict | None:
    rec = _record(ctx, "barrier")
    out = rec.get("outputs") if rec else None
    return out if isinstance(out, dict) else None


def bib_current(ctx, n: int, barrier_outputs: dict | None = None,
                planned: dict | None = None) -> bool:
    """``bib-<n>`` is current with the barrier's exemptions and of today's
    ``pipeline_steps.BIB_VERSION``: the one rule for ``gather_facts``, the
    bib step (``step_bib(current=...)``) and the links step, so no step
    rebuilds a bib the facts count as done, nor the reverse. With no maps
    given they are read now."""
    if barrier_outputs is None:
        barrier_outputs = _barrier_outputs(ctx)
    if planned is None:
        planned = _barrier_plan(ctx)
    return (_unit_current(ctx, f"bib-{n}", barrier_outputs, planned)
            and pipeline_steps.bib_version_ok(_record(ctx, f"bib-{n}")))


def annotate_current(ctx, n: int) -> bool:
    """``annotate-<n>`` is current and holds annotations of today's
    ``research_bib.ANNOTATIONS_VERSION``: the one rule for
    ``gather_facts`` and the bib step (``step_bib(annotated=...)``)."""
    rb = pipeline_steps._research_bib(ctx)
    return (_unit_current(ctx, f"annotate-{n}")
            and _result(_record(ctx, f"annotate-{n}")).get("annotations_version")
            == rb.ANNOTATIONS_VERSION)


def describe_plan(ctx, state: dict, domains) -> DescribePlan:
    """What Describe needs now: ``research_describe.plan_batches`` over the
    works that need a description (``pipeline_steps.describe_needed``), the
    index, ``state["describe_batches"]`` and ``state["describe_id_attempts"]``.
    Any failure to compute it is the plan's ``error`` (it blocks)."""
    rd = _rd()
    try:
        need = pipeline_steps.describe_needed(ctx, len(domains))
        have = rd.described(ctx.workdir, need)
        batches = state.get("describe_batches") if isinstance(
            state.get("describe_batches"), dict) else {}
        ids = state.get("describe_id_attempts") if isinstance(
            state.get("describe_id_attempts"), dict) else {}
        plan = rd.plan_batches(batches, ids, set(need) - set(have), set(need))
    except Exception as exc:  # noqa: BLE001 - fail closed: the plan blocks
        return DescribePlan(error=f"{type(exc).__name__}: {exc}")
    return DescribePlan(reissue=tuple(int(k) for k in plan.reissue),
                        new=tuple(tuple(ids) for ids in plan.new),
                        blocked=tuple((cid, int(k)) for cid, k in plan.blocked_batch.items()))


def shared_digest(text: str) -> str:
    """sha256 of the outline brief's shared-works text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _outline_current(ctx, shared: str | None, digest: str | None) -> bool:
    """The outline record is current, binds today's ``keys_digest`` and was
    planned from today's list of shared works ``shared`` (its
    ``shared_digest``, saved when its brief was issued: the brief changes
    with the reconciled links, though a key may not)."""
    if not _unit_current(ctx, "outline") or shared is None:
        return False
    res = _result(_record(ctx, "outline"))
    if digest is None or res.get("keys_digest") != digest:
        return False
    return res.get("shared_digest") == shared_digest(shared)


def _intent_verifies(ctx) -> bool:
    return pipeline_steps.intent_verifies(ctx)


def _ok_record(ctx, unit: str) -> bool:
    return _result(_record(ctx, unit)).get("step_status") == "ok"


def assemble_ok_rounds(ctx) -> int:
    """Consecutive assembler rounds from 1 whose record is current: a report
    changed after it was accepted no longer counts."""
    r = 0
    while _unit_current(ctx, f"assemble-{r + 1}"):
        r += 1
    return r


def _barrier_fact(ctx, rec: dict | None, domains) -> tuple[str, str | None]:
    if rec is None:
        return "none", None
    res = _result(rec)
    status = res.get("step_status")
    if status != "ok":
        blocking = res.get("blocking") or []
        return "blocked", (str(blocking[0]) if blocking else f"the evidence barrier {status}")
    outputs = rec.get("outputs") if isinstance(rec.get("outputs"), dict) else {}
    for n in domains:
        rel = f"literature-domain-{n}.bib"
        if outputs.get(rel) != sha256_file(ctx.workdir / rel):
            return "none", None    # a domain bib changed after the barrier: run it again
    # The id route's inputs (PL-70): works.json or a source-ids sidecar
    # changed after the barrier. A record from before they were bound does
    # not list them and is not run again for them: its bibs predate the
    # sidecars, and a rebuilt bib reruns the barrier anyway.
    inputs = rec.get("inputs") if isinstance(rec.get("inputs"), dict) else {}
    for rel in pipeline_steps.barrier_id_inputs(ctx, len(domains)):
        if rel in inputs and inputs[rel] != sha256_file(ctx.workdir / rel):
            return "none", None
    return "ok", None


def _check_fact(ctx, rounds_ok: bool) -> tuple[str, frozenset]:
    rec = _record(ctx, "check")
    if rec is None:
        return "none", frozenset()
    res = _result(rec)
    if (not rounds_ok or res.get("checker_digest") != pipeline_steps.checker_digest(ctx)
            or rec.get("inputs") != pipeline_steps.check_inputs(ctx)):
        return "stale", frozenset()
    status = res.get("step_status")
    blocking = frozenset(str(b) for b in res.get("blocking") or [])
    if status == "ok":
        return ("blocking", blocking) if blocking else ("clean", frozenset())
    if status == "blocked":
        return "blocking", blocking
    return str(status), blocking


def gather_facts(ctx, state: dict) -> Facts:
    """The facts ``decide`` reads, from records, reports, flags and files.
    Agent units count by currency; gaps and overrides by an "ok" record;
    Build by its flag (R12); the check by currency and by having run after
    the last accepted assembler round."""
    flags = state.get("flags") if isinstance(state.get("flags"), dict) else {}
    plan_ok = _unit_current(ctx, "plan")
    domains = tuple(d["n"] for d in plan_data(ctx).get("domains") or []
                    if isinstance(d, dict) and isinstance(d.get("n"), int)) if plan_ok else ()
    deliver_started = _intent_verifies(ctx)
    # Once Deliver has begun decide never reads Research, Outline or Write
    # again, and their files may have moved (or, in a review researched by
    # the per-domain protocol, never existed): those facts are not computed.
    delivering = pipeline_steps.deliver_begun(ctx, state)
    barrier_rec = _record(ctx, "barrier")
    barrier_out = barrier_rec.get("outputs") if barrier_rec and isinstance(
        barrier_rec.get("outputs"), dict) else None
    research_ok, thin, empty = set(), set(), set()
    planned = _barrier_plan(ctx)
    find_ok = {n for n in domains if _unit_current(ctx, f"find-{n}")}
    verify_ok = {n for n in domains if pipeline_steps.verify_current(ctx, n)}
    merge_ok = bool(domains) and not delivering and pipeline_steps.merge_current(
        ctx, len(domains))
    annotate_ok = {n for n in domains if annotate_current(ctx, n)}
    plan_d = None
    if merge_ok and set(domains) <= annotate_ok:
        plan_d = describe_plan(ctx, state, domains)
    for n in domains:
        if bib_current(ctx, n, barrier_out, planned):
            research_ok.add(n)
            entries = _int(_result(_record(ctx, f"bib-{n}")).get("entries"), THIN_BIB_ENTRIES)
            if entries < THIN_BIB_ENTRIES:
                thin.add(n)
            if entries <= 0:
                empty.add(n)
    links_ok = bool(domains) and not delivering and set(domains) <= research_ok \
        and pipeline_steps.links_current(
            ctx, len(domains), current=lambda m: bib_current(ctx, m, barrier_out, planned))
    # The outline brief's shared works: links counts as done only while they
    # can be listed (else the links step runs again, and blocks if it is
    # asked for twice), so the outline is never issued without them.
    shared = shared_works_text(ctx, domains) if links_ok else None
    links_ok = links_ok and shared is not None
    barrier, barrier_reason = _barrier_fact(ctx, barrier_rec, domains)
    digest = None if delivering else keys_digest(ctx)
    outline_ok = not delivering and _outline_current(ctx, shared, digest)
    sections = tuple(s["n"] for s in outline_data(ctx).get("sections") or []
                     if isinstance(s, dict) and isinstance(s.get("n"), int)) if outline_ok else ()
    write_ok = {n for n in sections if _unit_current(ctx, f"write-{n}")
                and _result(_record(ctx, f"write-{n}")).get("keys_digest") == digest}
    k = assemble_ok_rounds(ctx)
    checked = state.get("checked_rounds") if isinstance(state.get("checked_rounds"), dict) else {}
    refs_current = (_ok_record(ctx, "refs") and ctx.store.is_current("refs")
                    and _int(checked.get("refs"), -1) >= k)
    check, blocking = _check_fact(ctx, _int(checked.get("check"), -1) >= k)
    outcome = None
    workspace = state.get("workspace")
    if workspace and state.get("name"):
        outcome = pipeline_finish.read_outcome(Path(workspace), state["name"])
    return Facts(
        plan_ok=plan_ok, domains=domains, find_ok=frozenset(find_ok),
        verify_ok=frozenset(verify_ok), annotate_ok=frozenset(annotate_ok),
        research_ok=frozenset(research_ok), research_thin=frozenset(thin),
        research_empty=frozenset(empty), gaps_done=_ok_record(ctx, "gaps"),
        barrier=barrier, barrier_reason=barrier_reason,
        overrides_done=_ok_record(ctx, "overrides"), outline_ok=outline_ok,
        sections=sections, write_ok=frozenset(write_ok),
        build_done=bool(flags.get("build_done")), refs_current=refs_current,
        check=check, blocking=blocking, assemble_ok_rounds=k,
        split_done=bool(flags.get("split_done")), cleanup_done=bool(flags.get("cleanup_done")),
        rendered_done=bool(flags.get("rendered_done")),
        summary_done=pipeline_finish.summary_is_ready(ctx),
        published=(outcome or {}).get("status") == "published",
        deliver_started=deliver_started, merge_ok=merge_ok, links_ok=links_ok,
        describe_plan=plan_d)


# ---------------------------------------------------------------- steps


def default_steps() -> dict[str, Callable]:
    """Step name -> ``(ctx, args) -> StepResult``. Tests replace entries."""
    st, fin = pipeline_steps, pipeline_finish
    return {
        "verify": lambda ctx, a: st.step_verify(ctx, a["n_domains"], until=a.get("until")),
        "merge": lambda ctx, a: st.step_merge(ctx, a["n_domains"]),
        "bib": lambda ctx, a: st.step_bib(ctx, a["n_domains"], until=a.get("until"),
                                          current=lambda n: bib_current(ctx, n),
                                          annotated=lambda n: annotate_current(ctx, n)),
        "links": lambda ctx, a: st.step_links(ctx, a["n_domains"],
                                              current=lambda n: bib_current(ctx, n)),
        "gaps": lambda ctx, a: st.step_gaps(ctx, a["n_domains"], until=a.get("until")),
        "barrier": lambda ctx, a: st.step_barrier(ctx, a["n_domains"], until=a.get("until")),
        "overrides": lambda ctx, a: st.step_overrides(ctx),
        "build": lambda ctx, a: st.step_build(ctx, a["title"]),
        "refs": lambda ctx, a: st.step_refs(ctx, a["n"]),
        "check": lambda ctx, a: st.step_check(ctx, a["n"], a["waivers"], a["assembler_reports"]),
        "split": lambda ctx, a: st.step_split(ctx),
        "cleanup": lambda ctx, a: st.step_cleanup(ctx),
        "render": lambda ctx, a: st.step_render(ctx),
        "summary": lambda ctx, a: fin.step_summary(ctx, outcome="ready", reason=None),
    }


FLAG_OF_STEP = {"build": "build_done", "split": "split_done", "cleanup": "cleanup_done",
                "render": "rendered_done"}
# Steps whose failure ``decide`` cannot see: the worker stores it in done.
_BLOCK_ON_FAILURE = ("verify", "merge", "bib", "links", "overrides", "build", "refs", "split",
                     "cleanup", "render", "summary")


def _step_args(ctx, state: dict, facts: Facts, step: str) -> dict:
    ends = _call_ends_at(state)
    args: dict = {"n_domains": len(facts.domains), "title": review_title(ctx),
                  "round": facts.assemble_ok_rounds,
                  "until": (ends - UNTIL_MARGIN
                            if ends is not None and call_bound() else None)}
    if step in ("refs", "check"):
        counts = state.setdefault("step_counts", {})
        counts[step] = _int(counts.get(step)) + 1
        args["n"] = counts[step]
    if step == "check":
        reports = [r for r in (accepted_report(ctx, f"assemble-{i}")
                               for i in range(1, facts.assemble_ok_rounds + 1)) if r]
        args["assembler_reports"] = reports
        args["waivers"] = [w for r in reports for w in r.get("waived") or []]
    return args


def _apply_step(state: dict, step: str, res: dict, args: dict) -> None:
    status = (res or {}).get("status")
    blocking = [str(b) for b in (res or {}).get("blocking") or []]
    flags = state.setdefault("flags", {})
    checked = state.setdefault("checked_rounds", {})
    if step in ("refs", "check"):
        checked[step] = args["round"]
    if step == "check":
        history = list(state.get("blocking_history") or [])[: args["round"]]
        history += [None] * (args["round"] - len(history))
        history.append(sorted(blocking))
        state["blocking_history"] = history
    if status == "ok":
        if step in FLAG_OF_STEP:
            flags[FLAG_OF_STEP[step]] = True
    elif step in _BLOCK_ON_FAILURE:
        why = "; ".join(blocking) or f"{status or 'no status'}"
        state["done"] = {"status": "blocked", "reason": f"The {step} step failed: {why}",
                         "phase": state.get("phase")}


def _guarded(ctx, run_id: str):
    """``ctx`` whose ``run`` and ``run_tool`` re-read the owner after every
    command (R3): a superseded worker stops before its step writes a record."""
    def owned():
        try:
            owner = ctx.store.load_state().get("owner")
        except StoreError:
            owner = None
        if owner != run_id:
            raise _Superseded()

    def wrap(fn):
        if fn is None:
            return None

        def run(step, argv):
            out = fn(step, argv)
            owned()
            return out
        return run
    return dataclasses.replace(ctx, run=wrap(ctx.run), run_tool=wrap(ctx.run_tool))


def write_progress(ctx, state: dict) -> None:
    """Rewrite ``task-progress.md`` from the journal: topic, started, last
    updated, one line per finished unit or step. After the clean-up it lives
    in ``intermediate_files/`` and is never recreated at the top level."""
    flags = state.get("flags") if isinstance(state.get("flags"), dict) else {}
    rel = f"{pipeline_steps.INTERMEDIATE}/{PROGRESS}" if flags.get("cleanup_done") else PROGRESS
    done = []
    try:
        lines = ctx.store.journal_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("event") in ("unit_complete", "stage_end"):
            what = e.get("unit") or e.get("step")
            done.append(f"- [x] {e.get('at')} {what}: {e.get('status')}")
    topic = (request(ctx).get("topic") or ctx.name).replace("\n", " ")
    current = state.get("phase") or "Plan"
    if isinstance(state.get("done"), dict):
        current = f"{current}: blocked: {state['done'].get('reason')}"
    elif state.get("ready_to_publish"):
        current = "Publish: ready"
    text = "\n".join([
        "# Literature Review Progress Tracker", "",
        f"**Research Topic**: {topic}",
        f"**Started**: {state.get('started_at') or ''}",
        f"**Last Updated**: {_now()}", "",
        "## Completed Tasks", "", *(done or ["- none yet"]), "",
        "## Current Task", "", current, ""])
    _write_text_atomic(ctx.workdir / rel, text)


# ---------------------------------------------------------------- worker


def run_worker(ctx, run_id: str, *, steps: dict | None = None) -> None:
    """The body of ``pipeline.py worker``. Takes the worker lock FIRST, then
    works under short state locks until an agent stage, the ready-to-publish
    point, a block or the end. Exits without writing when another run owns
    the review. Never publishes."""
    table = default_steps()
    table.update(steps or {})
    try:
        with pipeline_worker.hold_worker_lock(ctx.workdir):
            # A review researched by an older Research protocol moves onto
            # today's first (it takes the state lock itself).
            pipeline_steps.retire_pre_merge_units(ctx)
            _worker_loop(ctx, run_id, table)
    except (pipeline_worker.AlreadyRunning, _Superseded):
        return


def _stale_intent(ctx, state: dict) -> str | None:
    """A deliver-intent whose manifest no longer verifies while no Deliver
    flag is set: the files changed after the check. If the split has not
    touched the folder (no merged-bib backup), the intent is dropped and the
    run falls back to Check, which is then stale. If it has, re-checking
    would read the split's track record as if it were the merged bib, so the
    run blocks: the returned reason."""
    flags = state.get("flags") if isinstance(state.get("flags"), dict) else {}
    if any(flags.get(f) for f in pipeline_finish.DELIVER_FLAGS):
        return None
    intent = pipeline_steps._intent(ctx)
    if intent is None:
        return None
    bad = pipeline_steps.checked_mismatches(ctx, intent["inputs"])
    if not bad:
        return None
    backup = pipeline_steps.relocated(ctx, pipeline_steps._merged_rel(ctx))
    if (ctx.workdir / backup).is_file():
        return ("Deliver had begun the split when checked files changed ("
                + ", ".join(bad) + "), so the delivered text cannot be shown to be the checked one.")
    ctx.store.drop_record(pipeline_steps.INTENT_UNIT)
    ctx.store.journal("intent_dropped", changed=bad)
    return None


def _same_step_again(ctx, d: Decision, last_run: str | None) -> str | None:
    """The worker's no-loop guard, for a run decision naming the step this
    worker ran last: None (run it), "yield" or "block". Verify and the bib
    step write an ok summary record also while work is left, so their
    records say more: a verify that resolved candidates (``progress`` > 0)
    runs again, one that resolved none yields the call; a bib step that
    left domains ``pending`` (it stopped near ``until``) yields the call,
    and any other second bib step in a row blocks (the first one finished
    every domain it could). Merge and links block when asked for twice in
    a row: each computes all it can in one run, so an ok record that left
    it not current would otherwise loop. Any other step runs again only
    after an ok record."""
    if d.kind != "run" or d.step != last_run:
        return None
    if not _ok_record(ctx, d.step):
        return "block"
    if d.step == "verify":
        return None if _int(_result(_record(ctx, "verify")).get("progress")) > 0 else "yield"
    if d.step == "bib":
        return "yield" if _result(_record(ctx, "bib")).get("pending") else "block"
    if d.step in ("merge", "links"):
        return "block"
    return None


def _worker_loop(ctx, run_id: str, steps: dict) -> None:
    store = ctx.store
    gctx = _guarded(ctx, run_id)
    last_run: str | None = None       # the run step this worker ran last
    left_out: tuple | None = None     # units of the last issue that issued none
    while True:
        with store.state_lock():
            state = store.load_state()
            if state.get("owner") != run_id:
                return
            action = state.get("action")
            if isinstance(action, dict) and action.get("kind") == "agents":
                if not action.get("settled"):
                    # The agents of this action are still out: never issue
                    # them twice (a restart or a stray spawn lands here).
                    if state.get("worker_active"):
                        state["worker_active"] = False
                        store.save_state(state)
                    return
            if not state.get("worker_active"):
                # Saved before anything below can crash: a worker that dies
                # from here on is counted as a restart (MAX_RESTARTS).
                state["worker_active"] = True
                store.save_state(state)
            if isinstance(action, dict) and action.get("kind") == "agents":
                attempts = action.get("attempts") if isinstance(action.get("attempts"), dict) else {}
                for unit in action.get("units") or []:
                    complete_unit(ctx, unit, attempts.get(unit), state=state, action=action)
                state.pop("action", None)
            stale = _stale_intent(ctx, state)
            facts = gather_facts(ctx, state)
            d = _blocked("Deliver", stale) if stale else decide(state, facts)
            again = _same_step_again(ctx, d, last_run)
            if again == "yield":
                # Verify resolved nothing while a domain is pending (a source
                # is down), or the bib step stopped near the call's end: end
                # this call; the next one runs it again (step_verify counts
                # the stalls; the bib step counts none).
                state["worker_active"] = False
                ends = _call_ends_at(state)
                if ends is not None:
                    state["yielded_at"] = ends
                store.journal("yield", step=d.step,
                              why="no progress" if d.step == "verify" else "until")
                store.save_state(state)
                write_progress(ctx, state)
                return
            if again == "block":
                # The same step again, and it left no ok record (or, for
                # the bib step, an ok record that changed nothing): never loop.
                d = _blocked(d.phase, f"The {d.step} step did not complete and was "
                                      "not run a second time.")
            ends = _call_ends_at(state)
            if (d.kind == "run" and d.phase in SHOWN_PHASES and d.phase != state.get("phase")
                    and ends is not None):
                # PL-66: a stretch of steps entering a phase the script shows
                # runs inside one step-runner call, still labelled with the
                # phase before. End this call with the new phase stored: its
                # `wait` reply names it, the script shows it, and the next
                # call runs the stretch. Only the first step of the stretch
                # is held back; a resumed call finds the phase already set
                # and runs on. No step has run, so no yield streak changes.
                state["phase"] = d.phase
                state["worker_active"] = False
                state["yielded_at"] = ends
                store.journal("yield", step=d.step, why="phase", phase=d.phase)
                store.save_state(state)
                write_progress(ctx, state)
                return
            if d.phase:
                state["phase"] = d.phase
            if d.kind == "agents":
                action = issue_units(ctx, state, d)
                if action is None:
                    # Every unit was left out (a describe manifest that could
                    # not be issued, charged to its batch): decide again. The
                    # same units left out twice in a row never loop.
                    store.save_state(state)
                    if left_out != d.units:
                        left_out = d.units
                        continue
                    d = _blocked(d.phase, f"No unit of {', '.join(d.units)} could be issued "
                                          "twice in a row; the journal says why.")
                else:
                    state["action"] = action
                    state["worker_active"] = False
                    store.save_state(state)
                    write_progress(ctx, state)
                    return
            if d.kind == "publish":
                state["ready_to_publish"] = True
                state["worker_active"] = False
                store.journal("ready")
                store.save_state(state)
                write_progress(ctx, state)
                return
            if d.kind == "blocked":
                done = state.get("done") if isinstance(state.get("done"), dict) else {}
                state["done"] = {"status": "blocked", "reason": d.reason,
                                 "phase": done.get("phase") or d.phase}
                state["worker_active"] = False
                store.save_state(state)
                pipeline_finish.step_summary(ctx, outcome="blocked", reason=d.reason)
                store.journal("blocked", reason=d.reason)
                write_progress(ctx, state)
                return
            if d.kind != "run":
                state["worker_active"] = False
                store.save_state(state)
                return
            ends = _call_ends_at(state)
            if ends is not None and call_bound():
                left = ends - time.time()
                streak = state.get("yield_streak") if isinstance(state.get("yield_streak"), dict) else {}
                short = left < step_floor(d.step, stored_next_wait(state))
                if short and _int(streak.get(d.step)) >= MAX_YIELDS and left < ESCALATE_MIN_SECONDS:
                    d = _blocked(d.phase, f"The {d.step} step needs more time per pipeline "
                                          f"call than this computer allows ({int(left)} s "
                                          f"left after {MAX_YIELDS} fresh calls). Host setting: "
                                          f"raise {NEXT_WAIT_ENV} and the Bash tool's timeout "
                                          "to match.")
                    state["done"] = {"status": "blocked", "reason": d.reason, "phase": d.phase}
                    state["worker_active"] = False
                    store.save_state(state)
                    pipeline_finish.step_summary(ctx, outcome="blocked", reason=d.reason)
                    store.journal("blocked", reason=d.reason)
                    write_progress(ctx, state)
                    return
                if short and _int(streak.get(d.step)) < MAX_YIELDS:
                    # Yield: this step would not fit the rest of the call, and
                    # a worker killed mid-step counts as a restart. A clean
                    # exit with worker_active cleared is none; the next call
                    # starts a fresh worker with its whole wait ahead.
                    state["worker_active"] = False
                    state["yielded_at"] = ends
                    state["yield_streak"] = {d.step: _int(streak.get(d.step)) + 1}
                    store.journal("yield", step=d.step, left=round(left, 1))
                    store.save_state(state)
                    write_progress(ctx, state)
                    return
            state.pop("yield_streak", None)
            step = last_run = d.step
            args = _step_args(ctx, state, facts, step)
            store.journal("stage", step=step, phase=d.phase)
            store.save_state(state)
        res = steps[step](gctx, args)
        with store.state_lock():
            state = store.load_state()
            if state.get("owner") != run_id:
                return
            _apply_step(state, step, res, args)
            if step == "bib" and _result(_record(ctx, "bib")).get("recorded"):
                # New domain bibs: a review continued after Build (one
                # started before the switch to find and annotate) builds
                # again from them.
                state.setdefault("flags", {}).pop("build_done", None)
            if step == "merge" and (res or {}).get("status") == "ok":
                # A new merge changes the slice of every domain whose works'
                # projection changed (a broaden elsewhere): that annotator's
                # task is new, so its attempt limit starts again.
                _reset_stale_annotate(ctx, state)
            store.journal("stage_end", step=step, status=(res or {}).get("status"))
            store.save_state(state)
            write_progress(ctx, state)


def _reset_stale_annotate(ctx, state: dict) -> None:
    attempts = state.get("attempts") if isinstance(state.get("attempts"), dict) else {}
    for unit in [u for u in attempts if re.fullmatch(r"annotate-[0-9]+", u)]:
        if _record(ctx, unit) is not None and not _unit_current(ctx, unit):
            ctx.store.drop_record(unit)
            attempts[unit] = 0
            ctx.store.journal("annotate_reset", unit=unit, why="stale after merge")


# ----------------------------------------------------------------- start


class PublishInProgress(StoreError):
    """Another process holds this review's publish lock: a publish (or an
    abandon, or a revision's check or publish) is in progress."""


PUBLISH_BUSY = "a publish of this review is in progress"
START_PUBLISH_WAIT = 2.0


def _publish_lock(workdir: Path) -> Path:
    return pipeline_store.lock_dir() / f"{pipeline_store.lock_key(Path(workdir))}.publish.lock"


@contextlib.contextmanager
def _publish_lock_held(workdir: Path, timeout: float = 0.0):
    """Hold the review's publish lock for the block; PublishInProgress if
    another process holds it after ``timeout`` seconds. Lock order: the
    publish lock first, then the state lock, everywhere."""
    entered = False
    try:
        with pipeline_store._exclusive_lock(_publish_lock(workdir), timeout):
            entered = True
            yield
    except StoreError as exc:
        if entered:
            raise
        raise PublishInProgress(PUBLISH_BUSY) from exc


def _pointer_path(workdir: Path) -> Path:
    """Outside W: where ``next`` finds the workspace and name once publish
    has deleted W."""
    return pipeline_store.lock_dir() / f"{pipeline_store.lock_key(Path(workdir))}.review.json"


def init_run(workdir, workspace, name: str, *, topic: str | None = None,
             target_length: str | None = None, launch: dict | None = None) -> str:
    """Make a new run the owner of the review and return its id.

    Creates or merges ``request.json``; clears ``done`` (a blocked review can
    be continued, and its fix loop gets up to ``MAX_FIX_ROUNDS`` more rounds:
    ``fix_round_floor``) and the worker's restart count; keeps records, flags
    and fix rounds. An agent action still out is marked settled, so the new run's
    worker accepts what finished and re-issues only the rest under new
    attempt ids. Attempt counts of units without a record start again; so
    do those of units whose record is no longer current, whose record is
    dropped (not once Deliver has started: the clean-up moves the units'
    files by design, and the summary still reads their records). A
    failed barrier, or a refs or check record that is not ok, is dropped, so the step
    runs again. ``ready_to_publish`` is cleared: the new run's worker
    recomputes it. A ``publishing`` outcome file is reconciled first
    (``settle_publishing``: published when delivered, else interrupted); a
    ``refused`` one is then removed, so the publish is tried again.
    ``launch`` (``{wrapper, agent_prefix, skill_name, next_wait, finder_effort}``, from ``start``) is
    stored, so a later ``start`` can rebuild the step-runner's command
    without them.

    Everything happens under the publish lock, taken before the first
    write: ``PublishInProgress`` when a publish holds it."""
    workdir, workspace = Path(workdir), Path(workspace)
    with _publish_lock_held(workdir, START_PUBLISH_WAIT):
        return _init_run_locked(workdir, workspace, name, topic=topic,
                                target_length=target_length, launch=launch)


def _init_run_locked(workdir: Path, workspace: Path, name: str, *, topic, target_length,
                     launch) -> str:
    store = Store(workdir)
    pipeline_finish.settle_publishing(workspace, name, lock_held=True)
    with store.state_lock():
        state = store.load_state()
        req = _read_json(workdir / REQUEST_PATH)
        req = req if isinstance(req, dict) else {}
        if topic is not None:
            req["topic"] = topic
        if target_length is not None:
            req["target_length"] = target_length
        for key, default in (("topic", None), ("target_length", None),
                             ("named_works", []), ("anchors", [])):
            req.setdefault(key, default)
        _write_json_atomic(workdir / REQUEST_PATH, req)

        if not state.get("owner"):
            # A new review: researched by today's Research from the start.
            state.setdefault("research_version", pipeline_steps.RESEARCH_VERSION)
        if pipeline_steps.research_current(state):
            # A retirement killed after setting the version (its last save).
            state.pop("retiring", None)
        # Describe's counters start again, like every agent unit's limit: a
        # continued review gives a batch that blocked two more attempts.
        if isinstance(state.get("describe_batches"), dict):
            for b in state["describe_batches"].values():
                if isinstance(b, dict):
                    b["attempts"] = 0
                    b["report_failures"] = 0
        state.pop("describe_id_attempts", None)
        run = f"{time.time_ns():x}"
        # last_next_at counts from the start too: `outcome` reads a review
        # whose workflow has not called `next` for STOPPED_AFTER_SECONDS as
        # stopped, and one asked right after `start` has not waited at all.
        state.update(owner=run, name=name, workspace=workspace.resolve().as_posix(),
                     worker_restarts=0, worker_active=False, last_next_at=_now())
        if isinstance(state.get("done"), dict) and state["done"].get("status") == "blocked":
            # Continuing a blocked review continues its fix loop (the summary
            # says so): the limits count the rounds from here.
            state["fix_round_floor"] = _int(state.get("fix_round"))
        state.pop("done", None)
        state.pop("ready_to_publish", None)
        # Verify's stall count starts again: a source that was down may be back.
        state.pop("verify_stalls", None)
        if launch is not None:
            state["launch"] = dict(launch)
        state.setdefault("started_at", _now())
        action = state.get("action")
        if isinstance(action, dict) and action.get("kind") == "agents" and not action.get("settled"):
            action["settled"] = True
            store.journal("settled_by_start", id=action.get("id"))
        ctx = pipeline_steps.Ctx(workdir=workdir, workspace=workspace, name=name, store=store,
                                 scripts=_HERE, run=None)
        attempts = state.get("attempts") if isinstance(state.get("attempts"), dict) else {}
        flags = state.get("flags") if isinstance(state.get("flags"), dict) else {}
        delivering = (any(flags.get(f) for f in pipeline_finish.DELIVER_FLAGS)
                      or _record(ctx, pipeline_steps.INTENT_UNIT) is not None)
        barrier_rec = _record(ctx, "barrier")
        barrier_out = barrier_rec.get("outputs") if barrier_rec and isinstance(
            barrier_rec.get("outputs"), dict) else None
        planned = _barrier_plan(ctx)
        for unit in list(attempts):
            if _record(ctx, unit) is None:
                attempts[unit] = 0
            elif not delivering and not _unit_current(ctx, unit, barrier_out, planned):
                # A stale record is redone: drop it, and the limit starts again.
                store.drop_record(unit)
                attempts[unit] = 0
                store.journal("dropped_on_start", unit=unit, why="stale")
        for unit, bad in RETRY_ON_START.items():
            if _result(_record(ctx, unit)).get("step_status") in bad:
                store.drop_record(unit)
                store.journal("dropped_on_start", unit=unit)
        for unit in RETRY_UNLESS_OK:
            if _record(ctx, unit) is not None and not _ok_record(ctx, unit):
                store.drop_record(unit)
                store.journal("dropped_on_start", unit=unit)
        outcome = pipeline_finish.read_outcome(workspace, name)
        if (outcome or {}).get("status") == "refused":
            with contextlib.suppress(OSError):
                pipeline_finish.outcome_path(workspace, name).unlink()
        _write_json_atomic(_pointer_path(workdir), {
            "workspace": workspace.resolve().as_posix(), "name": name,
            "workdir": workdir.resolve().as_posix()})
        store.journal("start", run=run)
        store.save_state(state)
    return run


# ----------------------------------------------------------------- next


def _dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":"))


def _agents_reply(action: dict) -> dict:
    return {"action": "agents", "id": action.get("id"), "phase": action.get("phase"),
            "agents": [{"agent": a.get("agent"), "label": a.get("label"), "prompt": a.get("prompt"),
                        **({"effort": a["effort"]} if "effort" in a else {})}
                       for a in action.get("agents") or []]}


def _summary_path(folder: Path) -> str | None:
    path = Path(folder) / pipeline_finish.RUN_SUMMARY_PATH
    return path.as_posix() if path.is_file() else None


def _done_reply(action_id, status: str, summary_path, reason) -> dict:
    return {"action": "done", "id": _int(action_id), "status": status,
            "summary_path": summary_path, "reason": reason}


def _from_outcome(workspace: Path, name: str, workdir: Path, action_id, *,
                  lock_held: bool = False) -> dict | None:
    """A final outcome file (published or refused) as a ``done`` reply.

    An outcome left at ``publishing`` is reconciled first
    (``pipeline_finish.settle_publishing``): delivered means published. Not
    delivered: under the publish lock (``lock_held``, or taken here without
    waiting) the publish did not complete, which blocks until a new start;
    while another process holds the lock a publish is in flight, and the
    reply is ``wait``. Writes only the outcome file, outside W."""
    settled = pipeline_finish.settle_publishing(workspace, name, lock_held=lock_held)
    if settled == "busy":
        try:
            with _publish_lock_held(workdir):
                settled = pipeline_finish.settle_publishing(workspace, name, lock_held=True)
        except PublishInProgress:
            return {"action": "wait", "id": _int(action_id), "phase": "Publish"}
    oc = pipeline_finish.read_outcome(workspace, name)
    status = (oc or {}).get("status")
    if status == "published":
        return _done_reply(action_id, "published",
                           _summary_path(workspace / "reviews" / name), None)
    if status == "refused":
        if oc.get("interrupted"):
            return _done_reply(action_id, "blocked", _summary_path(workdir),
                               pipeline_finish.INTERRUPTED_REASON)
        pub = oc.get("publish") if isinstance(oc.get("publish"), dict) else {}
        return _done_reply(action_id, "blocked", _summary_path(workdir),
                           f"workdir.py publish refused: {pub.get('error')}")
    return None


def _gone_reply(workdir: Path) -> dict:
    """W no longer exists (publish deleted it, or it was removed): answer
    from the outcome file without recreating anything."""
    ptr = _read_json(_pointer_path(workdir))
    if isinstance(ptr, dict) and ptr.get("workspace") and ptr.get("name"):
        reply = _from_outcome(Path(ptr["workspace"]), ptr["name"], workdir, 0)
        if reply is not None:
            return reply
    return _done_reply(0, "blocked", None, "the review folder no longer exists; "
                       "pipeline.py outcome reports what is on disk")


def _ctx_for(workdir: Path, state: dict):
    return pipeline_steps.make_ctx(workdir, Path(state.get("workspace") or "."),
                                   state.get("name") or workdir.name)


def _answer(store: Store, workdir: Path, run_id: str, settled: int | None):
    """One pass under the state lock: (reply, None) or (None, what to do
    next: "worker" | "publish"), plus the state as read."""
    with store.state_lock():
        state = store.load_state()
        if state.get("owner") != run_id:
            return SUPERSEDED, None, state
        last_id = _int(state.get("next_id"))
        if state.get("workspace") and state.get("name"):
            reply = _from_outcome(Path(state["workspace"]), state["name"], workdir, last_id)
            if reply is not None:
                return reply, None, state     # after publish: write nothing
        state["last_next_at"] = _now()
        done = state.get("done")
        if isinstance(done, dict) and done:
            store.save_state(state)
            return (_done_reply(last_id, str(done.get("status") or "blocked"),
                                _summary_path(workdir), done.get("reason")), None, state)
        action = state.get("action")
        if isinstance(action, dict) and action.get("kind") == "agents" and not action.get("settled"):
            if settled is not None and settled == _int(action.get("id"), -1):
                action["settled"] = True
                store.journal("settled", id=action.get("id"))
                store.save_state(state)
                return None, "worker", state
            store.save_state(state)
            return _agents_reply(action), None, state
        if state.get("ready_to_publish") and not pipeline_worker.worker_running(workdir):
            store.save_state(state)
            return None, "publish", state
        store.save_state(state)
        return None, "worker", state


def _wait_reply(state: dict) -> dict:
    return {"action": "wait", "id": _int(state.get("next_id")),
            "phase": state.get("phase") or PHASES[0]}


def _copy_mismatch(ctx) -> bool:
    oc = pipeline_finish.read_outcome(ctx.workspace, ctx.name) or {}
    pub = oc.get("publish") if isinstance(oc.get("publish"), dict) else {}
    return oc.get("status") == "refused" and any(
        k in pub for k in ("changed_during_copy", "mismatched", "extra"))


def _publish(workdir: Path, state: dict, publish: Callable | None, run_id: str) -> dict:
    """Publish for the owner, under the publish lock, so two ``next`` calls
    cannot both publish and no ``start``, ``abandon`` or revision command
    runs meanwhile. Under that lock the outcome file is reconciled and the
    state re-read under the state lock: only the current owner, ready to
    publish, not done and with no worker running, goes on (else
    ``superseded`` or the current answer). Nothing is written into W
    afterwards."""
    ctx = _ctx_for(workdir, state)
    last_id = _int(state.get("next_id"))
    run = publish or pipeline_finish.step_publish
    store = Store(workdir)
    try:
        with _publish_lock_held(workdir):
            reply = _from_outcome(ctx.workspace, ctx.name, workdir, last_id, lock_held=True)
            if reply is not None:
                return reply
            with store.state_lock():
                s = store.load_state()
                if s.get("owner") != run_id:
                    return SUPERSEDED
                done = s.get("done")
                if isinstance(done, dict) and done:
                    return _done_reply(s.get("next_id"), str(done.get("status") or "blocked"),
                                       _summary_path(workdir), done.get("reason"))
                if not s.get("ready_to_publish") or pipeline_worker.worker_running(workdir):
                    return _wait_reply(s)
            res = run(ctx)
            if res.get("status") != "ok" and _copy_mismatch(ctx):
                res = run(ctx)
    except StoreError:
        return _wait_reply(state)
    if res.get("status") == "ok":
        return _done_reply(last_id, "published",
                           _summary_path(ctx.workspace / "reviews" / ctx.name), None)
    reason = "; ".join(str(b) for b in res.get("blocking") or []) or "publish refused"
    if workdir.is_dir() and pipeline_finish.read_outcome(ctx.workspace, ctx.name) is None:
        # Refused before workdir.py ran (publish_ready): W is untouched, so
        # the block is stored and the summary rewritten as blocked.
        with store.state_lock():
            s = store.load_state()
            if s.get("owner") == state.get("owner"):
                s["done"] = {"status": "blocked", "reason": f"Publish refused: {reason}",
                             "phase": "Publish"}
                if not pipeline_finish.restart_clears(res.get("blocking") or []):
                    # A new start meets the same refusal: the summary must
                    # not promise that it continues the review (PL-60).
                    s["done"]["continuable"] = False
                s["ready_to_publish"] = False
                store.save_state(s)
                pipeline_finish.step_summary(ctx, outcome="blocked",
                                             reason=f"Publish refused: {reason}")
                reason = f"Publish refused: {reason}"
    return _done_reply(last_id, "blocked",
                       _summary_path(workdir) if workdir.is_dir() else None, reason)


def _exhausted(store: Store, workdir: Path, run_id: str) -> dict:
    with store.state_lock():
        state = store.load_state()
        if state.get("owner") != run_id:
            return SUPERSEDED
        state["done"] = {"status": "blocked", "reason": EXHAUSTED_REASON,
                         "phase": state.get("phase")}
        state["worker_active"] = False
        store.save_state(state)
        pipeline_finish.step_summary(_ctx_for(workdir, state), outcome="blocked",
                                     reason=EXHAUSTED_REASON)
        store.journal("blocked", reason=EXHAUSTED_REASON)
        return _done_reply(state.get("next_id"), "blocked", _summary_path(workdir),
                           EXHAUSTED_REASON)


def _mark_failed_start(store: Store, run_id: str) -> None:
    """A worker that died before it could say so: count the next spawn as a
    restart."""
    with store.state_lock():
        state = store.load_state()
        if state.get("owner") == run_id and not state.get("worker_active"):
            state["worker_active"] = True
            store.journal("worker_failed_to_start")
            store.save_state(state)


def worker_argv(workdir: Path, run_id: str) -> list[str]:
    return [sys.executable, str(Path(__file__).resolve()), "worker", str(workdir),
            "--run", run_id]


def cmd_next(workdir, run_id: str, settled: int | None, *, ensure: Callable | None = None,
             publish: Callable | None = None, timeout: float | None = None,
             poll: float = 1.0, env: dict | None = None) -> dict:
    """``pipeline.py next``: the five rules of the spec, R3, R11 and R13.

    ``ensure`` replaces ``pipeline_worker.ensure_worker`` and ``publish``
    replaces ``pipeline_finish.step_publish`` in tests; ``timeout`` is how
    long one call waits for the worker to reach the next action or the end
    (default: the wait ``start`` stored, see NEXT_WAIT)."""
    workdir = Path(workdir)
    if not workdir.is_dir():
        return _gone_reply(workdir)
    store = Store(workdir)
    ensure = ensure or pipeline_worker.ensure_worker

    reply, todo, state = _answer(store, workdir, run_id, settled)
    if reply is not None:
        return reply
    if todo == "publish":
        return _publish(workdir, state, publish, run_id)
    if timeout is None:
        timeout = stored_next_wait(state)
    # The wait counts from the call's start, so the spawn below is inside it.
    deadline = time.monotonic() + timeout
    # When this call ends, for a call-bound worker's floors and --until
    # (PL-55). Written before any spawn, so the worker reads this call's end.
    ends = time.time() + timeout
    with store.state_lock():
        s0 = store.load_state()
        if s0.get("owner") == run_id:
            s0["call_ends_at"] = ends
            store.save_state(s0)

    def yielded(s: dict) -> bool:
        """The worker yielded for this call: it needs a fresh call."""
        return s.get("yielded_at") == ends

    def may_spawn(s: dict) -> bool:
        """Asked by ensure_worker under the state lock, before it spawns or
        opens the worker log: still this run's, with work for a worker, and
        no publish has begun."""
        if s.get("owner") != run_id or s.get("ready_to_publish") or s.get("done"):
            return False
        if yielded(s):
            return False
        if not workdir.is_dir():
            return False
        oc = pipeline_finish.read_outcome(Path(s.get("workspace") or "."), s.get("name") or "")
        return (oc or {}).get("status") != "publishing"

    def start():
        cwd = Path(state.get("workspace") or ".")
        r = ensure(workdir, worker_argv(workdir, run_id), cwd=cwd, store=store, env=env,
                   log_path=workdir / WORKER_LOG, may_spawn=may_spawn)
        if r == "exhausted":
            return _exhausted(store, workdir, run_id)
        if r == "failed":
            _mark_failed_start(store, run_id)
        return r if r == "refused" else None

    out = start()
    if isinstance(out, dict):
        return out
    before = (_int(state.get("next_id")), bool(state.get("ready_to_publish")))

    def progressed() -> bool:
        try:
            s = store.load_state()
        except StoreError:
            return False
        action = s.get("action")
        if s.get("ready_to_publish") and not pipeline_worker.worker_running(workdir):
            return True
        return (s.get("owner") != run_id or bool(s.get("done")) or yielded(s)
                or (_int(s.get("next_id")), bool(s.get("ready_to_publish"))) != before
                or (isinstance(action, dict) and not action.get("settled")))

    while out != "refused" and not progressed() and time.monotonic() < deadline:
        if not pipeline_worker.worker_running(workdir) and not progressed():
            out = start()
            if isinstance(out, dict):
                return out
            if out == "refused":
                break
        time.sleep(max(0.0, min(poll, deadline - time.monotonic())))

    if not workdir.is_dir():
        return _gone_reply(workdir)
    reply, todo, state = _answer(store, workdir, run_id, None)
    if reply is not None:
        return reply
    # A publish found after the wait goes to the next call, which starts it at
    # once with its whole Bash timeout ahead: here only the margin is left.
    return _wait_reply(state)


# -------------------------------------------------------------- commands
#
# The commands the front-door skill runs in the main session: anchor, start,
# outcome, abandon, revision-check and revision-publish. Each returns one
# dict, which main() prints as one JSON line; a refusal is
# {"status": "refused", "error": ...}.

PLUGIN_ROOT = _HERE.parent.parent.parent
ABANDON_WAIT = 120.0
REVISION_MARK = f"{pipeline_steps.INTERMEDIATE}/.phillit-revision"


def _refused(error: str, **extra) -> dict:
    return {"status": "refused", "error": error, **extra}


def next_wait_setting() -> tuple[float | None, str | None]:
    """The ``next`` wait in seconds: ``$PHILLIT_NEXT_WAIT`` (whole seconds in
    NEXT_WAIT_RANGE), else NEXT_WAIT. Read per call, after ``.env`` loads.
    Returns (seconds, None), or (None, error) for a value out of range."""
    raw = os.environ.get(NEXT_WAIT_ENV, "").strip()
    if not raw:
        return NEXT_WAIT, None
    lo, hi = NEXT_WAIT_RANGE
    if not (raw.isascii() and raw.isdigit()) or not lo <= int(raw) <= hi:
        return None, (f"{NEXT_WAIT_ENV} must be a whole number of seconds from {lo} "
                      f"to {hi}, not {raw!r}")
    return float(int(raw)), None


def finder_effort_setting() -> tuple[str | None, str | None]:
    """The finders' effort level: ``$PHILLIT_FINDER_EFFORT`` (one of
    FINDER_EFFORTS, any case), else FINDER_EFFORT_DEFAULT. Read per call, after
    ``.env`` loads. Returns (level, None), or (None, error) for another value."""
    raw = os.environ.get(FINDER_EFFORT_ENV, "").strip().lower()
    if not raw:
        return FINDER_EFFORT_DEFAULT, None
    if raw not in FINDER_EFFORTS:
        return None, (f"{FINDER_EFFORT_ENV} must be one of {', '.join(FINDER_EFFORTS)}, "
                      f"not {os.environ.get(FINDER_EFFORT_ENV, '').strip()!r}")
    return raw, None


def stored_finder_effort(state: dict) -> str:
    """The effort ``start`` stored for this review's finders, else the default."""
    launch = state.get("launch") if isinstance(state.get("launch"), dict) else {}
    value = launch.get("finder_effort")
    return value if value in FINDER_EFFORTS else FINDER_EFFORT_DEFAULT


def step_timeout_ms(wait: float) -> int:
    """The step runner's Bash timeout for a ``next`` wait of ``wait`` seconds."""
    return int((wait + STEP_TIMEOUT_MARGIN) * 1000)


def bash_max_ms() -> int:
    """The Bash tool's largest timeout, as the session sets it."""
    raw = os.environ.get(BASH_MAX_ENV, "").strip()
    ok = raw.isascii() and raw.isdigit() and int(raw) > 0
    return int(raw) if ok else BASH_MAX_DEFAULT_MS


def call_bound_mode(env=None) -> tuple[bool, str]:
    """(call-bound?, why), for ``call_bound`` and for ``start``'s output."""
    env = os.environ if env is None else env
    raw = (env.get(CALL_BOUND_ENV) or "").strip()
    if raw in ("0", "1"):
        return raw == "1", f"{CALL_BOUND_ENV}={raw}"
    if sys.platform.startswith("linux") and env.get("SANDBOX_RUNTIME") == "1":
        return True, "Linux with SANDBOX_RUNTIME=1"
    return False, f"{CALL_BOUND_ENV} unset and no Linux sandbox"


def call_bound(env=None) -> bool:
    """Does the worker die with the Bash call that started it? See
    CALL_BOUND_ENV. Read per call, after ``.env`` loads."""
    return call_bound_mode(env)[0]


def _call_ends_at(state: dict) -> float | None:
    value = state.get("call_ends_at")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def stored_next_wait(state: dict) -> float:
    """The wait ``start`` stored for this review, else NEXT_WAIT."""
    launch = state.get("launch") if isinstance(state.get("launch"), dict) else {}
    value = launch.get("next_wait")
    lo, hi = NEXT_WAIT_RANGE
    if isinstance(value, (int, float)) and not isinstance(value, bool) and lo <= value <= hi:
        return float(value)
    return NEXT_WAIT


def run_script(argv: list, cwd) -> tuple[int, str, str]:
    """A bundled script as a subprocess: ``[sys.executable, *argv]`` with
    cwd = the workspace and the environment unchanged; both streams are
    captured and returned, never saved inside the review."""
    proc = subprocess.run([sys.executable, *[str(a) for a in argv]], cwd=str(cwd),
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)
    return (proc.returncode, proc.stdout.decode("utf-8", errors="replace"),
            proc.stderr.decode("utf-8", errors="replace"))


def _work_key(item: dict) -> tuple:
    return tuple(str(item.get(k) or "").strip().casefold() for k in ("title", "author", "year"))


def _same_work_parts(unresolved: dict, resolved: dict) -> bool:
    """Every part the unresolved record gives (title, author, year) agrees,
    case- and space-insensitively, with the resolved one."""
    given = [k for k in ("title", "author", "year") if str(unresolved.get(k) or "").strip()]
    fold = lambda v: " ".join(str(v or "").split()).casefold()  # noqa: E731
    return bool(given) and all(fold(unresolved.get(k)) == fold(resolved.get(k)) for k in given)


def _upsert(items, key: tuple, new: dict) -> list:
    out = [x for x in (items if isinstance(items, list) else []) if isinstance(x, dict)]
    for x in out:
        if _work_key(x) == key:
            x.update(new)
            return out
    out.append(new)
    return out


def cmd_anchor(workdir, *, title: str | None, author: str | None, year: str | None,
               doi: str | None = None, description: str | None = None,
               quote_requested: bool = False, pdf: str | None = None,
               unresolved: bool = False, workspace=None,
               runner: Callable | None = None) -> dict:
    """``pipeline.py anchor``: run ``acquire_fulltext.py`` for one named work
    (cwd = the workspace) and record the work in ``request.json``
    (``named_works``, keyed by title, author and year) with the result
    (``anchors``). Returns the parser's dict: ``status`` ok | needs_fix |
    refused | crashed, the script's own status as ``outcome``, and ``slug``,
    ``suggestions``, ``suggestions_error``, ``tried``, ``hosted``. A crash
    adds the exit code and both streams verbatim: full texts are an upgrade,
    the review does not depend on them.

    ``unresolved``: a named work the skill could not resolve. It is recorded
    with the request's own title, or author and year (``"resolved": false``),
    and no PDF is sought, so the Evidence stage's override step still looks
    for it in the domain bibs, as the skill-driven review did for every named work.
    Returns ``{"status": "ok", "outcome": "recorded"}``.

    The script runs without the state lock (it can take minutes); the lock is
    taken only to merge ``request.json``. Nothing is written into the folder
    before the skill's first Write (``task-progress.md``), which ``workdir.py
    demote`` needs."""
    w = Path(workdir)
    if not w.is_dir():
        return _refused(f"the review folder does not exist: {w.as_posix()}")
    if not ((w / PROGRESS).is_file() or (w / pipeline_steps.INTERMEDIATE / PROGRESS).is_file()
            or (w / REQUEST_PATH).is_file()):
        return _refused(f"{PROGRESS} is not written yet: write it first (the Write-tool "
                        "check), then acquire the anchors")
    title, author = (title or "").strip() or None, (author or "").strip() or None
    year = str(year).strip() if year is not None and str(year).strip() else None
    if unresolved:
        if not (title or (author and year)):
            return _refused("an unresolved named work needs --title, or --author and --year")
        if pdf or doi:
            return _refused("--pdf and --doi need a resolved work: with a DOI, resolve it "
                            "and pass --title, --author and --year")
    elif not (title and author and year):
        return _refused("anchor needs --title, --author and --year; for a work that "
                        "could not be resolved, pass --unresolved with what the request gives")
    ws = Path(workspace) if workspace is not None else Path.cwd()
    if unresolved:
        named = {"title": title, "author": author, "year": year, "doi": None,
                 "description": description or None,
                 "quote_requested": bool(quote_requested), "resolved": False}
        store = Store(w)
        with store.state_lock():
            req = _read_json(w / REQUEST_PATH)
            req = req if isinstance(req, dict) else {}
            req["named_works"] = _upsert(req.get("named_works"), _work_key(named), named)
            for k in ("topic", "target_length"):
                req.setdefault(k, None)
            _write_json_atomic(w / REQUEST_PATH, req)
        return {"status": "ok", "outcome": "recorded"}
    argv = [str(_HERE / "acquire_fulltext.py"), str(w)]
    if doi:
        argv += ["--doi", doi]
    argv += ["--title", title, "--author", author, "--year", str(year)]
    if pdf:
        argv += ["--pdf", str(pdf)]
    rc, out, err = (runner or run_script)(argv, ws)
    result = pipeline_parse.parse_acquire_one(rc, out, err)
    if result.get("status") == "crashed":
        result = {**result, "returncode": rc, "stdout": out, "stderr": err}

    named = {"title": title, "author": author, "year": str(year), "doi": doi or None,
             "description": description or None, "quote_requested": bool(quote_requested)}
    key = _work_key(named)
    store = Store(w)
    with store.state_lock():
        req = _read_json(w / REQUEST_PATH)
        req = req if isinstance(req, dict) else {}
        old = next((x for x in req.get("named_works") or []
                    if isinstance(x, dict) and _work_key(x) == key), None)
        if old is not None:        # a second call (with --pdf) keeps what the first said
            named["doi"] = named["doi"] or old.get("doi")
            named["description"] = named["description"] or old.get("description")
            named["quote_requested"] = named["quote_requested"] or bool(old.get("quote_requested"))
        # A work recorded earlier as unresolved and now resolved is one work:
        # drop the unresolved record whose given parts agree with this one.
        stale = [x for x in req.get("named_works") or [] if isinstance(x, dict)
                 and x.get("resolved") is False and _same_work_parts(x, named)]
        for x in stale:
            named["description"] = named["description"] or x.get("description")
            named["quote_requested"] = named["quote_requested"] or bool(x.get("quote_requested"))
        req["named_works"] = _upsert([x for x in req.get("named_works") or [] if x not in stale],
                                     key, named)
        req["anchors"] = _upsert(req.get("anchors"), key, {
            "title": title, "author": author, "year": str(year), "doi": named["doi"],
            "result": result})
        for k in ("topic", "target_length"):
            req.setdefault(k, None)
        _write_json_atomic(w / REQUEST_PATH, req)
    return result


def cmd_start(workdir, *, topic: str | None = None, target_length: str | None = None,
              wrapper: str | None = None, agent_prefix: str | None = None,
              skill_name: str | None = None, workspace=None) -> dict:
    """``pipeline.py start``: make a new run the review's owner (the latest
    start wins) and return the workflow's args. The name is the folder's
    basename, as ``workdir.py`` makes it (local and in place); the workspace
    is the cwd unless given. ``next_command`` is the step-runner's command,
    every part but the wrapper quoted for the shell, ending in
    ``--settled `` (the script appends the last action id). The wrapper,
    agent prefix and skill name are stored; a later start may omit them, and
    may omit the topic, which a fresh review must give."""
    raw = str(workdir)
    if "\n" in raw or "\r" in raw:
        return _refused("the review folder's path contains a line break, which the "
                        "step-runner's command cannot carry")
    w = Path(workdir)
    if not w.is_dir():
        return _refused(f"the review folder does not exist: {w.as_posix()}")
    w = w.resolve()
    if "\n" in str(w) or "\r" in str(w):
        return _refused("the review folder's path contains a line break, which the "
                        "step-runner's command cannot carry")
    ws = (Path(workspace) if workspace is not None else Path.cwd()).resolve()
    try:
        state = Store(w).load_state()
    except StoreError as exc:
        return _refused(f"the pipeline state is unreadable: {exc}")
    stored = state.get("launch") if isinstance(state.get("launch"), dict) else {}
    launch = {"wrapper": wrapper if wrapper is not None else stored.get("wrapper"),
              "agent_prefix": agent_prefix if agent_prefix is not None else stored.get("agent_prefix"),
              "skill_name": skill_name if skill_name is not None else stored.get("skill_name")}
    missing = ["--" + k.replace("_", "-") for k, v in launch.items() if not isinstance(v, str)]
    if missing:
        return _refused("start needs " + ", ".join(missing) + " (no earlier start stored them)")
    if not launch["wrapper"].strip():
        return _refused("--wrapper is empty")
    wait, wait_error = next_wait_setting()
    if wait_error:
        return _refused(wait_error)
    effort, effort_error = finder_effort_setting()
    if effort_error:
        return _refused(effort_error)
    bound, bound_why = call_bound_mode()
    if bound and wait < CALL_BOUND_MIN_WAIT:
        return _refused(f"{NEXT_WAIT_ENV}={int(wait)} is below {CALL_BOUND_MIN_WAIT} s: on a "
                        "host where the worker ends with each call, the evidence barrier "
                        "needs a call that long")
    if step_timeout_ms(wait) > bash_max_ms():
        return _refused(f"{NEXT_WAIT_ENV}={int(wait)} needs a Bash timeout of "
                        f"{step_timeout_ms(wait)} ms, above the Bash tool's maximum of "
                        f"{bash_max_ms()} ms; raise {BASH_MAX_ENV} to match in Claude "
                        f"Code's own environment (the shell or settings.json env, not .env)")
    root = cache_root.configured_root()
    if root is not None and not root.is_absolute():
        return _refused(f"{cache_root.ENV_VAR} must be an absolute path, not {str(root)!r}")
    try:
        pipeline_store.lock_dir()
    except OSError as exc:
        return _refused(f"PhilLit's cache folder cannot be written ({exc}); set "
                        f"{cache_root.ENV_VAR} to an absolute path the session can write")
    launch["next_wait"] = wait
    launch["finder_effort"] = effort
    req = _read_json(w / REQUEST_PATH)
    stored_topic = req.get("topic") if isinstance(req, dict) else None
    topic = topic if isinstance(topic, str) and topic.strip() else None
    if topic is None and not (isinstance(stored_topic, str) and stored_topic.strip()):
        return _refused("a new review needs --topic")

    try:
        run = init_run(w, ws, w.name, topic=topic, target_length=target_length, launch=launch)
    except PublishInProgress:
        return _refused(f"{PUBLISH_BUSY}; run pipeline.py outcome to see how it ended")
    # Which mode the run took, and why, so a host's run shows it without
    # reading the environment (PL-55).
    Store(w).journal("call_mode", call_bound=bound, why=bound_why, next_wait=wait,
                        finder_effort=effort)
    script = Path(__file__).resolve().relative_to(PLUGIN_ROOT).as_posix()
    next_command = " ".join([launch["wrapper"], shlex.quote(script), "next",
                             shlex.quote(w.as_posix()), "--run", shlex.quote(run),
                             "--settled", ""])
    return {"workdir": w.as_posix(), "workspace": ws.as_posix(), "name": w.name, "run": run,
            "agent_prefix": launch["agent_prefix"], "skill_name": launch["skill_name"],
            "next_command": next_command,
            "step_timeout_ms": step_timeout_ms(wait)}


def find_workdir(workspace: Path, name: str) -> Path | None:
    """The review folder ``start`` recorded for (workspace, name), from the
    pointer files outside the folders; one that still exists first."""
    ws = Path(workspace).resolve().as_posix()
    found = []
    for ptr in sorted(pipeline_store.lock_dir().glob("*.review.json")):
        data = _read_json(ptr)
        if (isinstance(data, dict) and data.get("workspace") == ws and data.get("name") == name
                and isinstance(data.get("workdir"), str)):
            found.append(Path(data["workdir"]))
    for w in found:
        if w.is_dir():
            return w
    return found[0] if found else None


def cmd_outcome(name: str, workspace=None, *, now: float | None = None) -> dict:
    """``pipeline.py outcome``: ``pipeline_finish.reconcile_outcome`` for the
    review, read from disk. A ``stopped`` or ``blocked`` review gets a
    summary with that outcome first when it has none, or only the ready one
    (which says the review is about to be published), so the path the answer
    names exists and says what happened; a resumed run writes the ready one
    again. Nothing is written in any other case."""
    ws = (Path(workspace) if workspace is not None else Path.cwd()).resolve()
    w = find_workdir(ws, name)
    out = pipeline_finish.reconcile_outcome(ws, name, w, now=now)
    if (out.get("status") in ("stopped", "blocked") and w is not None and w.is_dir()
            and not pipeline_worker.worker_running(w)):
        ctx = pipeline_steps.make_ctx(w, ws, name)
        if out.get("summary_path") is None or pipeline_finish.summary_is_ready(ctx):
            pipeline_finish.step_summary(ctx, outcome=out["status"], reason=out.get("reason"))
            out = pipeline_finish.reconcile_outcome(ws, name, w, now=now)
    return out


def cmd_abandon(workdir, *, workspace=None, wait: float = ABANDON_WAIT, poll: float = 1.0,
                runner: Callable | None = None) -> dict:
    """``pipeline.py abandon``: set the review aside with ``workdir.py
    publish --abandon``. The publish lock is taken first and held to the end
    (refused while a publish holds it; a ``publishing`` outcome is
    reconciled, and a review that was published is not abandoned). Then the
    run is superseded (a new owner id), so the workflow still driving it
    gets ``superseded`` and cannot start another worker, and a running
    worker stops at its next owner check; then up to ``wait`` seconds for
    the worker to end (refused if it does not), and the call. Nothing is
    written into the folder after it."""
    w = Path(workdir)
    if not w.is_dir():
        return _refused(f"the review folder does not exist: {w.as_posix()}")
    store = Store(w)
    try:
        with _publish_lock_held(w):
            return _abandon_locked(w, store, workspace, wait, poll, runner)
    except PublishInProgress:
        return _refused(PUBLISH_BUSY)
    except StoreError as exc:
        return _refused(f"the pipeline state is unreadable or locked: {exc}")


def _abandon_locked(w: Path, store: Store, workspace, wait: float, poll: float,
                    runner: Callable | None) -> dict:
    ws = Path(workspace) if workspace is not None else None
    state = store.load_state()
    if ws is None and state.get("workspace"):
        ws = Path(state["workspace"])
    ws = (ws or Path.cwd()).resolve()
    name = state.get("name") or w.name
    if pipeline_finish.settle_publishing(ws, name, lock_held=True) == "published" or (
            pipeline_finish.read_outcome(ws, name) or {}).get("status") == "published":
        return _refused("the review was published; there is nothing to abandon")
    with store.state_lock():
        state = store.load_state()
        if state:
            previous = state.get("owner")
            state["owner"] = f"abandon-{time.time_ns():x}"
            state["worker_active"] = False
            store.journal("abandon", previous_owner=previous)
            store.save_state(state)
    if not pipeline_worker.wait_for(lambda: not pipeline_worker.worker_running(w),
                                    timeout=wait, poll=poll):
        return _refused("a pipeline worker is still running for this review; it stops at its "
                        "next step, so run abandon again in a minute")
    rc, out, err = (runner or run_script)(
        [str(_HERE / "workdir.py"), "publish", "--abandon"], ws)
    parsed = pipeline_parse.parse_workdir(rc, out, err)
    if parsed.get("status") == "crashed":
        parsed = {**parsed, "returncode": rc, "stdout": out, "stderr": err}
    return parsed


def _revision_source(w: Path) -> str | None:
    data = _read_json(w / REVISION_MARK)
    of = data.get("revised_from") if isinstance(data, dict) else None
    return of if isinstance(of, str) and of.strip() else None


def cmd_revision_check(workdir, *, note: str, workspace=None,
                       make: Callable | None = None) -> dict:
    """``pipeline.py revision-check`` (R8, R12): References and the check of
    a revised review, synchronously, in revision mode (the track-record bib,
    ``intermediate_files/tier-overrides.md``, the domain bibs under
    ``intermediate_files/``). Stores ``state["revision"]``.

    ``workdir.py revise`` copies the delivered review's whole
    ``intermediate_files/pipeline/``, so the state starts as the old run's:
    its owner, flags, ``done`` and ``ready_to_publish`` are reset here, and
    the old deliver-intent, render and summary records are dropped. The old
    run's accepted assembler reports still count, so a year conflict or a
    waiver the old review settled stays settled. ``make`` replaces
    ``pipeline_steps.make_ctx`` in tests.

    The whole command holds the publish lock, taken before its first write:
    refused while a publish holds it."""
    w = Path(workdir)
    if not w.is_dir():
        return _refused(f"the review folder does not exist: {w.as_posix()}")
    if not isinstance(note, str) or not note.strip():
        return _refused("--note is empty: say what the revision changes and why")
    w = w.resolve()
    ws = (Path(workspace) if workspace is not None else Path.cwd()).resolve()
    try:
        with _publish_lock_held(w):
            return _revision_check_locked(w, ws, note, make)
    except PublishInProgress:
        return _refused(PUBLISH_BUSY)


def _revision_check_locked(w: Path, ws: Path, note: str, make: Callable | None) -> dict:
    name = w.name
    if pipeline_worker.worker_running(w):
        return _refused("a pipeline worker is running for this review")
    pipeline_finish.settle_publishing(ws, name, lock_held=True)
    store = Store(w)
    try:
        with store.state_lock():
            state = store.load_state()
            state.update(owner=f"revision-{time.time_ns():x}", name=name,
                         workspace=ws.as_posix(), worker_active=False, flags={},
                         revision={"of": _revision_source(w), "note": note})
            for key in ("done", "ready_to_publish", "action"):
                state.pop(key, None)
            counts = state.setdefault("step_counts", {})
            for step in ("refs", "check"):
                counts[step] = _int(counts.get(step)) + 1
            for unit in (pipeline_steps.INTENT_UNIT, "render", "summary"):
                store.drop_record(unit)
            store.journal("revision_check", of=state["revision"]["of"])
            store.save_state(state)
    except StoreError as exc:
        return _refused(f"the pipeline state is unreadable or locked: {exc}")
    ctx = (make or pipeline_steps.make_ctx)(w, ws, name)
    k = assemble_ok_rounds(ctx)
    reports = [r for r in (accepted_report(ctx, f"assemble-{i}") for i in range(1, k + 1)) if r]
    waivers = [x for r in reports for x in r.get("waived") or []]
    refs = pipeline_steps.step_refs(ctx, counts["refs"], revision=True)
    check = pipeline_steps.step_check(ctx, counts["check"], waivers, reports, revision=True)
    status = {"ok": "clean", "blocked": "needs_fix"}.get(check["status"], "crashed")
    if refs["status"] != "ok":
        status = "crashed"
    return {"status": status, "findings_path": _posix(w / pipeline_steps.FINDINGS_PATH),
            "blocking": list(check["blocking"])}


def cmd_revision_publish(workdir, *, workspace=None, make: Callable | None = None,
                         publish_run: Callable | None = None) -> dict:
    """``pipeline.py revision-publish`` (R8, R13): under the publish lock,
    taken before anything is written (refused while a publish holds it),
    refuses unless the revision's check is clean and current, checked again
    immediately before the ``deliver-intent`` record is written from that
    check (no split: nothing moves); then
    DOCX/PDF, the ready summary (with its ``Revision of`` line), the
    ``rendered_done`` flag, and the gated ``step_publish``. Nothing is written
    after the publish starts. Returns ``reconcile_outcome``'s answer, or a
    refusal. ``publish_run`` replaces the ``workdir.py publish`` runner in
    tests."""
    w = Path(workdir)
    if not w.is_dir():
        return _refused(f"the review folder does not exist: {w.as_posix()}")
    w = w.resolve()
    name = w.name
    store = Store(w)
    try:
        state = store.load_state()
    except StoreError as exc:
        return _refused(f"the pipeline state is unreadable: {exc}")
    if not isinstance(state.get("revision"), dict):
        return _refused("no revision check has run: run revision-check first")
    ws = (Path(workspace) if workspace is not None
          else Path(state.get("workspace") or Path.cwd())).resolve()
    ctx = (make or pipeline_steps.make_ctx)(w, ws, name)
    try:
        with _publish_lock_held(w):
            if pipeline_worker.worker_running(w):
                return _refused("a pipeline worker is running for this review")
            if pipeline_finish.settle_publishing(ws, name, lock_held=True) == "published":
                return pipeline_finish.reconcile_outcome(ws, name, w)
            if not pipeline_steps.check_is_clean_and_current(ctx, revision=True):
                return _refused("the revision's check is not clean and current: fix what "
                                "revision-check reported and run it again")
            pipeline_steps.write_intent(ctx, store.read_record("check"))
            render = pipeline_steps.step_render(ctx)
            if render["status"] != "ok":
                return _refused("DOCX/PDF step refused: " + "; ".join(render["blocking"]),
                                blocking=list(render["blocking"]))
            with store.state_lock():
                s = store.load_state()
                s.setdefault("flags", {})["rendered_done"] = True
                store.journal("revision_ready")
                store.save_state(s)
            pipeline_finish.step_summary(ctx, outcome="ready", reason=None)
            res = pipeline_finish.step_publish(ctx, run=publish_run)
    except StoreError:
        return _refused(PUBLISH_BUSY)
    if res.get("status") == "ok":
        return pipeline_finish.reconcile_outcome(ws, name, w)
    blocking = [str(b) for b in res.get("blocking") or []]
    return _refused("Publish refused: " + ("; ".join(blocking) or "no reason given"),
                    blocking=blocking)


# ------------------------------------------------------------------- CLI


def _worker_main(workdir: Path, run_id: str) -> int:
    store = Store(workdir)
    try:
        state = store.load_state()
    except StoreError:
        return 2
    if state.get("owner") != run_id or not state.get("workspace"):
        return 0
    run_worker(_ctx_for(workdir, state), run_id)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="The review pipeline's state machine.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("anchor", help="acquire one named work's PDF and record the work")
    p.add_argument("workdir")
    p.add_argument("--title", default=None, help="the work's full title")
    p.add_argument("--author", default=None, help="the first author's full surname")
    p.add_argument("--year", default=None)
    p.add_argument("--unresolved", action="store_true",
                   help="a named work that could not be resolved: record the request's "
                        "own title, or author and year, and seek no PDF")
    p.add_argument("--doi", default=None)
    p.add_argument("--description", default=None,
                   help="the request's own words about the work, if it describes it")
    p.add_argument("--quote-requested", action="store_true",
                   help="the request asks to quote this work")
    p.add_argument("--pdf", default=None, help="a copy of the work the user gave")

    p = sub.add_parser("start", help="make a new run the review's owner; print the workflow args")
    p.add_argument("workdir")
    p.add_argument("--topic", default=None, help="the research topic (required for a new review)")
    p.add_argument("--target-length", default=None)
    p.add_argument("--wrapper", default=None,
                   help="the command line that runs a bundled script (stored for later starts)")
    p.add_argument("--agent-prefix", default=None, help="prefix of the agents' type names")
    p.add_argument("--skill-name", default=None, help="the skill that starts a review")
    p.add_argument("--workspace", default=None, help="default: the current directory")

    p = sub.add_parser("next", help="the workflow script's next action")
    p.add_argument("workdir")
    p.add_argument("--run", required=True)
    p.add_argument("--settled", type=int, default=0)

    p = sub.add_parser("worker", help="internal: the detached worker")
    p.add_argument("workdir")
    p.add_argument("--run", required=True)

    p = sub.add_parser("outcome", help="what is on disk for a review")
    p.add_argument("--name", required=True)
    p.add_argument("--workspace", default=None, help="default: the current directory")

    p = sub.add_parser("abandon", help="set a review aside once its worker has ended")
    p.add_argument("workdir")
    p.add_argument("--wait", type=float, default=ABANDON_WAIT,
                   help="seconds to wait for the worker to end (default 120)")

    p = sub.add_parser("revision-check", help="References and checks of a revised review")
    p.add_argument("workdir")
    p.add_argument("--note", required=True, help="what the revision changes and why")
    p.add_argument("--workspace", default=None, help="default: the current directory")

    p = sub.add_parser("revision-publish", help="DOCX/PDF, summary and publish of a revision")
    p.add_argument("workdir")
    p.add_argument("--workspace", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    from dotenv import find_dotenv, load_dotenv  # noqa: PLC0415
    load_dotenv(find_dotenv(usecwd=True), override=True)
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "worker":
        return _worker_main(Path(args.workdir), args.run)
    try:
        if args.command == "next":
            result = cmd_next(Path(args.workdir), args.run, args.settled)
        elif args.command == "anchor":
            result = cmd_anchor(args.workdir, title=args.title, author=args.author,
                                year=args.year, doi=args.doi, description=args.description,
                                quote_requested=args.quote_requested, pdf=args.pdf,
                                unresolved=args.unresolved)
        elif args.command == "start":
            result = cmd_start(args.workdir, topic=args.topic, target_length=args.target_length,
                               wrapper=args.wrapper, agent_prefix=args.agent_prefix,
                               skill_name=args.skill_name, workspace=args.workspace)
        elif args.command == "outcome":
            result = cmd_outcome(args.name, args.workspace)
        elif args.command == "abandon":
            result = cmd_abandon(args.workdir, wait=args.wait)
        elif args.command == "revision-check":
            result = cmd_revision_check(args.workdir, note=args.note, workspace=args.workspace)
        else:
            result = cmd_revision_publish(args.workdir, workspace=args.workspace)
    except Exception as exc:  # still one JSON line; exit 1 reads as a crash
        print(_dumps({"status": "crashed",
                      "error": f"pipeline.py crashed: {type(exc).__name__}: {exc}"}))
        return 1
    print(_dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
