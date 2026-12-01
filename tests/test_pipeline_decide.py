"""Tests for pipeline.decide: the pure stage function, with hand-built facts."""

import copy
import dataclasses
import random
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parent.parent / "skills" / "literature-review" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import pipeline as pl  # noqa: E402
from pipeline import Decision, Facts, decide  # noqa: E402

KINDS = {"agents", "run", "publish", "blocked", "done"}


def nothing_done(**over) -> Facts:
    base = dict(
        plan_ok=False, domains=(), research_ok=frozenset(), research_thin=frozenset(),
        gaps_done=False, barrier="none", barrier_reason=None, overrides_done=False,
        outline_ok=False, sections=(), write_ok=frozenset(), build_done=False,
        refs_current=False, check="none", blocking=frozenset(), assemble_ok_rounds=0,
        split_done=False, cleanup_done=False, rendered_done=False, summary_done=False,
        published=False,
    )
    base.update(over)
    return Facts(**base)


def through_write(**over) -> Facts:
    """Everything up to and including Write is done; 3 domains, 2 sections."""
    base = dict(
        plan_ok=True, domains=(1, 2, 3), research_ok=frozenset({1, 2, 3}),
        gaps_done=True, barrier="ok", overrides_done=True,
        outline_ok=True, sections=(1, 2), write_ok=frozenset({1, 2}),
    )
    base.update(over)
    return nothing_done(**base)


def checked(**over) -> Facts:
    """Built, references current, check clean."""
    base = dict(build_done=True, refs_current=True, check="clean")
    base.update(over)
    return through_write(**base)


def st(**over) -> dict:
    s = {"attempts": {}, "broadened": [], "fix_round": 0, "blocking_history": []}
    s.update(over)
    return s


def agents(phase, units, notes=()):
    return Decision(kind="agents", phase=phase, units=tuple(units), notes=tuple(notes))


def run(phase, step):
    return Decision(kind="run", phase=phase, step=step)


# --- constants and shapes -----------------------------------------------------

def test_constants():
    assert pl.MAX_ATTEMPTS == 2
    assert pl.THIN_BIB_ENTRIES == 5
    assert pl.MAX_FIX_ROUNDS == 3
    assert pl.PHASES == ("Plan", "Research", "Evidence", "Outline", "Write",
                         "Build", "Check", "Deliver", "Publish")


def test_dataclasses_are_frozen():
    f = nothing_done()
    with pytest.raises(dataclasses.FrozenInstanceError):
        f.plan_ok = True  # type: ignore[misc]
    d = Decision(kind="done")
    with pytest.raises(dataclasses.FrozenInstanceError):
        d.kind = "run"  # type: ignore[misc]


# --- the happy path -----------------------------------------------------------

def test_happy_path_sequence():
    steps = [
        (st(), nothing_done(), agents("Plan", ["plan"])),
        (st(attempts={"plan": 1}), nothing_done(plan_ok=True, domains=(1, 2)),
         agents("Research", ["research-1", "research-2"])),
        (st(attempts={"plan": 1, "research-1": 1, "research-2": 1}),
         nothing_done(plan_ok=True, domains=(1, 2), research_ok=frozenset({1, 2})),
         run("Evidence", "gaps")),
    ]
    f = nothing_done(plan_ok=True, domains=(1, 2), research_ok=frozenset({1, 2}), gaps_done=True)
    steps.append((st(), f, run("Evidence", "barrier")))
    f = dataclasses.replace(f, barrier="ok")
    steps.append((st(), f, run("Evidence", "overrides")))
    f = dataclasses.replace(f, overrides_done=True)
    steps.append((st(), f, agents("Outline", ["outline"])))
    f = dataclasses.replace(f, outline_ok=True, sections=(1, 2, 3))
    steps.append((st(), f, agents("Write", ["write-1", "write-2", "write-3"])))
    f = dataclasses.replace(f, write_ok=frozenset({1, 2, 3}))
    steps.append((st(), f, run("Build", "build")))
    f = dataclasses.replace(f, build_done=True)
    steps.append((st(), f, run("Check", "refs")))
    f = dataclasses.replace(f, refs_current=True)
    steps.append((st(), f, run("Check", "check")))
    f = dataclasses.replace(f, check="clean")
    steps.append((st(), f, agents("Check", ["assemble-1"])))
    s1 = st(fix_round=1, attempts={"assemble-1": 1}, blocking_history=[[], []])
    f = dataclasses.replace(f, assemble_ok_rounds=1)
    steps.append((s1, f, run("Deliver", "split")))
    f = dataclasses.replace(f, split_done=True)
    steps.append((s1, f, run("Deliver", "cleanup")))
    f = dataclasses.replace(f, cleanup_done=True)
    steps.append((s1, f, run("Deliver", "render")))
    f = dataclasses.replace(f, rendered_done=True)
    steps.append((s1, f, run("Deliver", "summary")))
    f = dataclasses.replace(f, summary_done=True)
    steps.append((s1, f, Decision(kind="publish", phase="Publish")))
    f = dataclasses.replace(f, published=True)
    steps.append((s1, f, Decision(kind="done", phase="Publish")))
    for state, facts, expected in steps:
        assert decide(state, facts) == expected


def test_published_is_done():
    assert decide(st(), nothing_done(published=True)).kind == "done"


def test_decide_does_not_mutate_state():
    state = st(attempts={"plan": 1, "research-1": 2}, broadened=["research-2"],
               fix_round=2, blocking_history=[["a"], ["a"]], done=None)
    before = copy.deepcopy(state)
    decide(state, through_write(research_ok=frozenset({2, 3})))
    decide(state, checked(check="blocking", blocking=frozenset({"a"}), assemble_ok_rounds=2))
    assert state == before


def test_empty_state_dict_is_accepted():
    assert decide({}, nothing_done()) == agents("Plan", ["plan"])


# --- state["done"] -------------------------------------------------------------

def test_stored_block_is_terminal():
    d = decide(st(done={"status": "blocked", "reason": "Worker crashed 3 times."}),
               through_write())
    assert d.kind == "blocked"
    assert d.reason == "Worker crashed 3 times."


def test_stored_block_without_reason_still_blocks():
    d = decide(st(done={"status": "blocked"}), through_write())
    assert d.kind == "blocked" and d.reason


def test_stored_published_is_done():
    assert decide(st(done={"status": "published"}), through_write()).kind == "done"


def test_published_wins_over_stored_block():
    d = decide(st(done={"status": "blocked", "reason": "x"}), nothing_done(published=True))
    assert d.kind == "done"


# --- Plan -----------------------------------------------------------------------

def test_plan_retry_then_block():
    assert decide(st(attempts={"plan": 1}), nothing_done()) == agents(
        "Plan", ["plan"], [("plan", "retry")])
    d = decide(st(attempts={"plan": 2}), nothing_done())
    assert d.kind == "blocked" and d.phase == "Plan" and "plan" in d.reason


def test_plan_without_domains_blocks():
    d = decide(st(), nothing_done(plan_ok=True, domains=()))
    assert d.kind == "blocked" and d.phase == "Plan"


# --- Research ---------------------------------------------------------------------

def test_research_issues_only_missing_domains():
    f = nothing_done(plan_ok=True, domains=(1, 2, 3, 4), research_ok=frozenset({2, 4}))
    assert decide(st(), f) == agents("Research", ["research-1", "research-3"])


def test_research_retry_note_on_second_attempt_only():
    f = nothing_done(plan_ok=True, domains=(1, 2, 3))
    d = decide(st(attempts={"research-2": 1}), f)
    assert d == agents("Research", ["research-1", "research-2", "research-3"],
                       [("research-2", "retry")])


def test_research_units_sorted():
    f = nothing_done(plan_ok=True, domains=(3, 1, 10, 2))
    assert decide(st(), f).units == ("research-1", "research-2", "research-3", "research-10")


def test_research_block_after_two_attempts():
    f = nothing_done(plan_ok=True, domains=(1, 2), research_ok=frozenset({1}))
    d = decide(st(attempts={"research-2": 2}), f)
    assert d.kind == "blocked" and d.phase == "Research" and "research-2" in d.reason


def test_research_exhausted_unit_waits_for_others_first():
    f = nothing_done(plan_ok=True, domains=(1, 2))
    d = decide(st(attempts={"research-1": 2, "research-2": 1}), f)
    assert d == agents("Research", ["research-2"], [("research-2", "retry")])


def test_thin_domain_broadened_once_then_accepted():
    f = nothing_done(plan_ok=True, domains=(1, 2, 3), research_ok=frozenset({1, 2, 3}),
                     research_thin=frozenset({1, 3}))
    d = decide(st(attempts={"research-1": 1, "research-2": 1, "research-3": 2}), f)
    assert d == agents("Research", ["research-1", "research-3"],
                       [("research-1", "broaden"), ("research-3", "broaden")])
    # after the broadened run, still thin: accepted
    s = st(attempts={"research-1": 2, "research-2": 1, "research-3": 3},
           broadened=["research-1", "research-3"])
    assert decide(s, f) == run("Evidence", "gaps")


def test_missing_domains_come_before_broadening():
    f = nothing_done(plan_ok=True, domains=(1, 2), research_ok=frozenset({1}),
                     research_thin=frozenset({1}))
    assert decide(st(attempts={"research-1": 1}), f) == agents("Research", ["research-2"])


def test_broadened_domain_that_fails_gets_one_retry():
    f = nothing_done(plan_ok=True, domains=(1,))
    s = st(attempts={"research-1": 2}, broadened=["research-1"])
    assert decide(s, f) == agents("Research", ["research-1"],
                                  [("research-1", "retry"), ("research-1", "broaden")])
    s = st(attempts={"research-1": 3}, broadened=["research-1"])
    assert decide(s, f).kind == "blocked"


def test_thin_ignored_when_not_in_research_ok():
    f = nothing_done(plan_ok=True, domains=(1,), research_ok=frozenset({1}),
                     research_thin=frozenset({1, 7}))
    assert decide(st(), f) == agents("Research", ["research-1"], [("research-1", "broaden")])


# --- Evidence ---------------------------------------------------------------------

def _researched(**over):
    base = dict(plan_ok=True, domains=(1,), research_ok=frozenset({1}))
    base.update(over)
    return nothing_done(**base)


def test_evidence_order():
    assert decide(st(), _researched()) == run("Evidence", "gaps")
    assert decide(st(), _researched(gaps_done=True)) == run("Evidence", "barrier")
    assert decide(st(), _researched(gaps_done=True, barrier="ok")) == run("Evidence", "overrides")
    assert decide(st(), _researched(gaps_done=True, barrier="ok", overrides_done=True)) == \
        agents("Outline", ["outline"])


def test_barrier_blocked():
    d = decide(st(), _researched(gaps_done=True, barrier="blocked",
                                 barrier_reason="error: OpenAlex unreachable"))
    assert d.kind == "blocked" and d.phase == "Evidence"
    assert d.reason == "error: OpenAlex unreachable"


def test_barrier_blocked_without_reason():
    d = decide(st(), _researched(gaps_done=True, barrier="blocked"))
    assert d.kind == "blocked" and d.reason


# --- Outline and Write ---------------------------------------------------------------

def _evidenced(**over):
    base = dict(gaps_done=True, barrier="ok", overrides_done=True)
    base.update(over)
    return _researched(**base)


def test_outline_retry_then_block():
    assert decide(st(attempts={"outline": 1}), _evidenced()) == agents(
        "Outline", ["outline"], [("outline", "retry")])
    d = decide(st(attempts={"outline": 2}), _evidenced())
    assert d.kind == "blocked" and d.phase == "Outline" and "outline" in d.reason


def test_outline_without_sections_blocks():
    d = decide(st(), _evidenced(outline_ok=True, sections=()))
    assert d.kind == "blocked" and d.phase == "Outline"


def test_write_issues_only_missing_with_support_lines_note():
    f = _evidenced(outline_ok=True, sections=(1, 2, 3), write_ok=frozenset({1}))
    d = decide(st(attempts={"write-1": 1, "write-2": 1}), f)
    assert d == agents("Write", ["write-2", "write-3"], [("write-2", "support_lines")])


def test_write_block_after_two_attempts():
    f = _evidenced(outline_ok=True, sections=(1, 2), write_ok=frozenset({1}))
    d = decide(st(attempts={"write-2": 2}), f)
    assert d.kind == "blocked" and d.phase == "Write" and "write-2" in d.reason


def test_write_has_no_thin_rule():
    f = through_write(research_thin=frozenset({1}), research_ok=frozenset({1, 2, 3}))
    # research_thin with research-1 broadened already: goes on to Build
    assert decide(st(broadened=["research-1"]), f) == run("Build", "build")


# --- Build -------------------------------------------------------------------------

def test_build_runs_once():
    assert decide(st(), through_write()) == run("Build", "build")
    assert decide(st(), through_write(build_done=True)) == run("Check", "refs")


# --- Check loop ----------------------------------------------------------------------

def test_refs_before_check():
    assert decide(st(), through_write(build_done=True, check="clean")) == run("Check", "refs")
    assert decide(st(), through_write(build_done=True, refs_current=True, check="stale")) == \
        run("Check", "check")


def test_crashed_check_blocks():
    d = decide(st(), checked(check="crashed", blocking=frozenset({"x"})))
    assert d.kind == "blocked" and d.phase == "Check"


def test_round_one_issued_with_empty_blocking_set():
    assert decide(st(), checked()) == agents("Check", ["assemble-1"])


def test_round_one_issued_with_blocking_set():
    f = checked(check="blocking", blocking=frozenset({"FAIL q1"}))
    assert decide(st(blocking_history=[["FAIL q1"]]), f) == agents("Check", ["assemble-1"])


def test_clean_after_round_one_goes_to_split():
    s = st(fix_round=1, attempts={"assemble-1": 1}, blocking_history=[["FAIL q1"], []])
    assert decide(s, checked(assemble_ok_rounds=1)) == run("Deliver", "split")


def test_never_fixing_assembler_gets_exactly_two_rounds():
    X = frozenset({"FAIL q1", "ERROR citation x"})
    f = checked(check="blocking", blocking=X)
    # S0 = X, round 1 issued
    assert decide(st(blocking_history=[sorted(X)]), f) == agents("Check", ["assemble-1"])
    # round 1 done, S1 = X: round 2
    s = st(fix_round=1, attempts={"assemble-1": 1}, blocking_history=[sorted(X)] * 2)
    assert decide(s, dataclasses.replace(f, assemble_ok_rounds=1)) == \
        agents("Check", ["assemble-2"])
    # round 2 done, S2 = X: blocked
    s = st(fix_round=2, attempts={"assemble-1": 1, "assemble-2": 1},
           blocking_history=[sorted(X)] * 3)
    d = decide(s, dataclasses.replace(f, assemble_ok_rounds=2))
    assert d.kind == "blocked" and d.phase == "Check" and "2" in d.reason


def test_stuck_compares_as_sets():
    X = frozenset({"a", "b"})
    s = st(fix_round=2, blocking_history=[["a", "b"], ["b", "a", "a"], ["b", "a"]])
    d = decide(s, checked(check="blocking", blocking=X, assemble_ok_rounds=2))
    assert d.kind == "blocked"


def test_progress_in_round_two_allows_round_three():
    f = checked(check="blocking", blocking=frozenset({"a"}), assemble_ok_rounds=2)
    s = st(fix_round=2, blocking_history=[["a", "b"], ["a", "b"], ["a"]])
    assert decide(s, f) == agents("Check", ["assemble-3"])
    # S0 != S1 == S2 is not stuck either
    s = st(fix_round=2, blocking_history=[["a", "b"], ["a"], ["a"]])
    assert decide(s, f) == agents("Check", ["assemble-3"])


def test_blocked_at_round_three_with_findings_left():
    f = checked(check="blocking", blocking=frozenset({"a"}), assemble_ok_rounds=3)
    s = st(fix_round=3, blocking_history=[["a", "b", "c"], ["a", "b"], ["a", "c"], ["a"]])
    d = decide(s, f)
    assert d.kind == "blocked" and d.phase == "Check" and "1" in d.reason


def test_a_continued_block_gets_more_fix_rounds():
    """A start after the fix loop blocked sets fix_round_floor to the rounds
    already spent; the cap and the unchanged-rounds rule count from there,
    so starting the review again does continue it."""
    f = checked(check="blocking", blocking=frozenset({"a"}), assemble_ok_rounds=3)
    s = st(fix_round=3, fix_round_floor=3,
           blocking_history=[["a", "b"], ["a"], ["a"], ["a"]])
    assert decide(s, f) == agents("Check", ["assemble-4"])


def test_the_continued_loop_blocks_after_its_own_rounds():
    f = checked(check="blocking", blocking=frozenset({"a"}), assemble_ok_rounds=6)
    s = st(fix_round=6, fix_round_floor=3,
           blocking_history=[["a"], ["a"], ["a"], ["a"], ["b"], ["c"], ["a"]])
    d = decide(s, f)
    assert d.kind == "blocked" and "after 3 more fix rounds (6 in all)" in d.reason


def test_unchanged_rounds_count_only_after_the_floor():
    f = checked(check="blocking", blocking=frozenset({"a"}), assemble_ok_rounds=4)
    s = st(fix_round=4, fix_round_floor=3,
           blocking_history=[["a"], ["a"], ["a"], ["a"], ["a"]])
    assert decide(s, f) == agents("Check", ["assemble-5"])
    s = st(fix_round=5, fix_round_floor=3,
           blocking_history=[["a"], ["a"], ["a"], ["a"], ["a"], ["a"]])
    f5 = checked(check="blocking", blocking=frozenset({"a"}), assemble_ok_rounds=5)
    d = decide(s, f5)
    assert d.kind == "blocked" and "unchanged" in d.reason


def test_clean_after_round_three_goes_to_split():
    s = st(fix_round=3, blocking_history=[["a"], ["a"], ["b"], []])
    assert decide(s, checked(assemble_ok_rounds=3)) == run("Deliver", "split")


def test_assembler_without_valid_report_reissued_once_then_blocked():
    f = checked(check="blocking", blocking=frozenset({"a"}), assemble_ok_rounds=0)
    s = st(fix_round=1, attempts={"assemble-1": 1}, blocking_history=[["a"], ["a"]])
    assert decide(s, f) == agents("Check", ["assemble-1"], [("assemble-1", "retry")])
    s = st(fix_round=1, attempts={"assemble-1": 2}, blocking_history=[["a"], ["a"]])
    d = decide(s, f)
    assert d.kind == "blocked" and "assemble-1" in d.reason


def test_assembler_missing_report_blocks_even_when_clean():
    s = st(fix_round=1, attempts={"assemble-1": 2})
    d = decide(s, checked(assemble_ok_rounds=0))
    assert d.kind == "blocked" and "assemble-1" in d.reason


def test_stale_check_after_assembler_reruns_refs_then_check():
    s = st(fix_round=1, attempts={"assemble-1": 1}, blocking_history=[["a"]])
    f = checked(refs_current=False, check="stale", blocking=frozenset(), assemble_ok_rounds=1)
    assert decide(s, f) == run("Check", "refs")
    f = dataclasses.replace(f, refs_current=True)
    assert decide(s, f) == run("Check", "check")


def test_missing_history_is_not_stuck():
    f = checked(check="blocking", blocking=frozenset({"a"}), assemble_ok_rounds=2)
    assert decide(st(fix_round=2, blocking_history=[]), f) == agents("Check", ["assemble-3"])


@pytest.mark.parametrize("r", [0, 1, 3])
def test_a_blocking_check_without_findings_never_reaches_deliver(r):
    """Only a clean check leaves the Check loop: "blocking" with an empty
    finding set is a terminal block, at every round."""
    s = st(fix_round=r, attempts={f"assemble-{i}": 1 for i in range(1, r + 1)},
           blocking_history=[[]] * (r + 1))
    d = decide(s, checked(check="blocking", blocking=frozenset(), assemble_ok_rounds=r))
    assert d == Decision(kind="blocked", phase="Check",
                         reason="The check failed without reporting a finding.")


def test_fix_round_above_limit_blocks():
    f = checked(check="blocking", blocking=frozenset({"a"}), assemble_ok_rounds=5)
    assert decide(st(fix_round=5), f).kind == "blocked"


# --- Deliver and Publish ---------------------------------------------------------------

def _clean_after_round_one(**over):
    return checked(assemble_ok_rounds=1, **over)


S1 = st(fix_round=1, attempts={"assemble-1": 1}, blocking_history=[[], []])


def test_deliver_order():
    assert decide(S1, _clean_after_round_one()) == run("Deliver", "split")
    assert decide(S1, _clean_after_round_one(split_done=True)) == run("Deliver", "cleanup")
    assert decide(S1, _clean_after_round_one(split_done=True, cleanup_done=True)) == \
        run("Deliver", "render")
    assert decide(S1, _clean_after_round_one(split_done=True, cleanup_done=True,
                                             rendered_done=True)) == run("Deliver", "summary")


def test_deliver_never_returns_to_check():
    f = _clean_after_round_one(split_done=True, refs_current=False, check="stale")
    assert decide(S1, f) == run("Deliver", "cleanup")
    f = _clean_after_round_one(split_done=True, cleanup_done=True, rendered_done=True,
                               refs_current=False, check="none")
    assert decide(S1, f) == run("Deliver", "summary")


def test_publish_only_after_summary():
    f = _clean_after_round_one(split_done=True, cleanup_done=True, rendered_done=True)
    assert decide(S1, f).kind == "run"
    f = dataclasses.replace(f, summary_done=True)
    assert decide(S1, f) == Decision(kind="publish", phase="Publish")


# --- the reason sentence ----------------------------------------------------------------

def test_every_blocked_reason_is_one_sentence():
    cases = [
        (st(attempts={"plan": 2}), nothing_done()),
        (st(attempts={"research-1": 2}), nothing_done(plan_ok=True, domains=(1,))),
        (st(), _researched(gaps_done=True, barrier="blocked")),
        (st(), checked(check="crashed")),
        (st(fix_round=3), checked(check="blocking", blocking=frozenset({"a"}),
                                  assemble_ok_rounds=3)),
    ]
    for s, f in cases:
        d = decide(s, f)
        assert d.kind == "blocked"
        assert d.reason and d.reason.endswith(".") and "\n" not in d.reason


# --- property test --------------------------------------------------------------------

def _random_facts(rng):
    def ints():
        return tuple(sorted(rng.sample(range(0, 9), rng.randint(0, 5))))

    def subset():
        return frozenset(rng.sample(range(0, 9), rng.randint(0, 5)))

    def b():
        return rng.random() < 0.5

    return Facts(
        plan_ok=b(), domains=ints(), research_ok=subset(), research_thin=subset(),
        gaps_done=b(), barrier=rng.choice(["none", "ok", "blocked"]),
        barrier_reason=rng.choice([None, "", "error: x"]), overrides_done=b(),
        outline_ok=b(), sections=ints(), write_ok=subset(), build_done=b(),
        refs_current=b(), check=rng.choice(["none", "stale", "clean", "blocking", "crashed"]),
        blocking=frozenset(rng.sample(["a", "b", "c"], rng.randint(0, 3))),
        assemble_ok_rounds=rng.randint(0, 5), split_done=b(), cleanup_done=b(),
        rendered_done=b(), summary_done=b(), published=rng.random() < 0.1,
    )


def _random_state(rng):
    if rng.random() < 0.1:
        return {}
    units = ["plan", "outline"] + [f"research-{i}" for i in range(9)] + \
        [f"write-{i}" for i in range(9)] + [f"assemble-{i}" for i in range(1, 6)]
    s = {
        "attempts": {u: rng.randint(0, 4) for u in rng.sample(units, rng.randint(0, 8))},
        "broadened": rng.sample([f"research-{i}" for i in range(9)], rng.randint(0, 3)),
        "fix_round": rng.randint(0, 5),
        "blocking_history": [rng.sample(["a", "b", "c"], rng.randint(0, 3))
                             for _ in range(rng.randint(0, 6))],
    }
    r = rng.random()
    if r < 0.05:
        s["done"] = {"status": "blocked", "reason": "x."}
    elif r < 0.08:
        s["done"] = {"status": "published"}
    elif r < 0.1:
        s["done"] = None
    for key in list(s):
        if rng.random() < 0.1:
            del s[key]
    return s


def test_property_decide_never_raises():
    rng = random.Random(20261125)
    for _ in range(600):
        facts = _random_facts(rng)
        state = _random_state(rng)
        before = copy.deepcopy(state)
        d = decide(state, facts)
        assert isinstance(d, Decision)
        assert d.kind in KINDS
        assert state == before
        assert d.phase is None or d.phase in pl.PHASES
        if d.kind == "agents":
            assert d.units and d.step is None
            assert all(u in d.units for u, _ in d.notes)
            assert all(k in {"retry", "broaden", "support_lines"} for _, k in d.notes)
        if d.kind == "run":
            assert d.step in {"gaps", "barrier", "overrides", "build", "refs", "check",
                              "split", "cleanup", "render", "summary"}
        if d.kind == "blocked":
            assert d.reason


def test_an_inconsistent_floor_grants_no_rounds():
    """A floor above the round count (corrupt state) must not keep the loop
    open for ever: it counts as 0."""
    f = checked(check="blocking", blocking=frozenset({"a"}), assemble_ok_rounds=4)
    s = st(fix_round=4, fix_round_floor=100, blocking_history=[["a"], ["b"], ["c"], ["d"], ["a"]])
    d = decide(s, f)
    assert d.kind == "blocked" and "after 4 fix rounds" in d.reason
