"""The review pipeline's state machine.

This module owns the stage order, the attempt limits and the fix loop of a
literature review run as a workflow. Its core is ``decide(state, facts)``, a
pure function: it reads the run state and the facts gathered from records and
reports, and answers what to do next. It runs no command, reads no file and
writes nothing.

The state keys ``decide`` reads (it never writes them; the worker and ``next``
maintain them):

- ``attempts``: ``{unit: int}``, how many times each agent unit was issued.
  Unit names: ``plan``, ``research-<n>``, ``outline``, ``write-<n>``,
  ``assemble-<round>``.
- ``broadened``: ``[unit, ...]``, the research units already given their
  broadened attempt.
- ``fix_round``: assembler rounds issued so far, 0 to ``MAX_FIX_ROUNDS``.
  Reissuing the unit of the same round does not count as a new round.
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

Every key may be missing; ``decide`` reads them with defaults.

Rules, first match wins:

1. Published, or a stored ``done``: done (or blocked with the stored reason).
2. Plan: issue the planner until it has a valid record; 2 attempts.
3. Research: issue every domain without a valid record in one decision;
   2 attempts each. A domain is exhausted only after the others have been
   tried. Then every thin domain (fewer than ``THIN_BIB_ENTRIES`` entries)
   gets one broadened attempt, which raises its limit by one; a thin domain
   already broadened is accepted.
4. Evidence: gap texts once, the barrier (a nonzero exit blocks), overrides.
5. Outline: like Plan.
6. Write: like Research without the thin rule; a second attempt carries the
   support-lines note.
7. Build: once, by its flag.
8. Check: references, then the check, then the fix loop. Round 1 always
   happens, also when S0 is empty; an assembler round without a valid report
   is reissued once, then blocks; the loop is clean when Sr is empty and
   blocked when r = ``MAX_FIX_ROUNDS`` or r >= 2 and Sr == S(r-1) == S(r-2).
9. Deliver: split, clean-up, DOCX/PDF, summary, then publish. Once any
   Deliver flag is set the run never goes back to Build or Check: delivered
   files have moved, so the check facts no longer describe the checked text.
   Publish itself re-verifies the delivered files against the deliver-intent
   manifest.

Residual, accepted: an agent of a superseded run can still write its output
file late. The hash in the record then no longer matches, the unit is redone,
and Publish cannot pass a stale check.
"""

from __future__ import annotations

from dataclasses import dataclass

MAX_ATTEMPTS = 2            # per agent unit
THIN_BIB_ENTRIES = 5        # a domain bib with fewer entries gets one more, broadened, attempt
MAX_FIX_ROUNDS = 3
PHASES = ("Plan", "Research", "Evidence", "Outline", "Write", "Build", "Check",
          "Deliver", "Publish")   # titles shown in the progress view

DECISION_KINDS = ("agents", "run", "publish", "blocked", "done")
RUN_STEPS = ("gaps", "barrier", "overrides", "build", "refs", "check", "split",
             "cleanup", "render", "summary")
NOTE_KINDS = ("retry", "broaden", "support_lines")


@dataclass(frozen=True)
class Facts:
    plan_ok: bool                      # current plan record: valid report + plan.json agreeing with the Markdown
    domains: tuple[int, ...]           # domain numbers from plan.json; () while plan_ok is False
    research_ok: frozenset[int]        # domains with a current, valid record
    research_thin: frozenset[int]      # subset of research_ok whose bib has fewer than THIN_BIB_ENTRIES entries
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


@dataclass(frozen=True)
class Decision:
    kind: str                          # one of DECISION_KINDS
    phase: str | None = None           # one of PHASES
    units: tuple[str, ...] = ()        # for "agents": unit names
    step: str | None = None            # for "run": one of RUN_STEPS
    reason: str | None = None          # for "blocked": one sentence
    notes: tuple[tuple[str, str], ...] = ()   # for "agents": (unit, note kind) pairs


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

    if not blocking:
        return None
    count = len(blocking)
    if r >= MAX_FIX_ROUNDS:
        return _blocked("Check", f"{count} blocking finding(s) remain after {r} fix rounds.")
    if r >= 2:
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

    delivering = facts.split_done or facts.cleanup_done or facts.rendered_done
    if not delivering:
        # 2. Plan
        d = _single(state, "Plan", "plan", facts.plan_ok)
        if d:
            return d
        if not facts.domains:
            return _blocked("Plan", "The plan lists no domains.")

        # 3. Research
        broadened = frozenset(state.get("broadened") or ())
        d = _fan_out(state, "Research", "research", facts.domains, facts.research_ok,
                     retry_note="retry", broadened=broadened)
        if d:
            return d
        thin = sorted(n for n in set(facts.research_thin)
                      if n in facts.research_ok and n in set(facts.domains)
                      and f"research-{n}" not in broadened)
        if thin:
            units = [f"research-{n}" for n in thin]
            return _agents("Research", units, [(u, "broaden") for u in units])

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
