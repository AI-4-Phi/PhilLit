"""Protocol and flow tests for ``pipeline.py next`` and the worker loop.

The worker runs in-process (inline, or in a thread) through an
``ensure_worker`` substitute, with fake agents and fake deterministic steps
(``tests/pipeline_harness.py``); a few tests start the REAL detached worker
to prove the wiring, on stages that run no script.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from pipeline_harness import (  # noqa: E402
    NAME, PIPE, FakeSteps, default_agents, fake_ctx, inline_ensure, journal, pl, play, ps,
    pw, fin, pb, state,
)

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process semantics")


@pytest.fixture
def review(tmp_path):
    """A local-mode review: W outside the workspace, as workdir.py makes it."""
    ws = tmp_path / "ws"
    ws.mkdir()
    w = tmp_path / "local" / NAME
    w.mkdir(parents=True)
    run = pl.init_run(w, ws, NAME, topic="Cognitive autonomy and AI")
    return w, ws, run


class FakePublish:
    """Copies W to reviews/<name>/, deletes W and writes the outcome file,
    as a local-mode publish does."""

    def __init__(self):
        self.calls = 0

    def __call__(self, ctx):
        self.calls += 1
        dest = ctx.workspace / "reviews" / ctx.name
        shutil.copytree(ctx.workdir, dest)
        shutil.rmtree(ctx.workdir)
        fin.write_outcome(ctx.workspace, ctx.name, {"status": "published", "name": ctx.name})
        return {"status": "ok", "blocking": [], "lines": {}}


def nxt(w, run, settled, ensure, publish=None, timeout=2.0):
    return pl.cmd_next(w, run, settled, ensure=ensure, publish=publish, timeout=timeout,
                       poll=0.01)


def drive(w, run, ensure, agents, publish=None, turns=40):
    replies, settled = [], 0
    for _ in range(turns):
        r = nxt(w, run, settled, ensure, publish)
        replies.append(r)
        if r["action"] == "agents":
            settled = play(w, agents)
        elif r["action"] in ("done", "superseded"):
            break
    return replies


def summary_of(replies):
    return [(r["action"], r.get("phase"), [a["label"] for a in r.get("agents", [])])
            for r in replies]


# ------------------------------------------------------------- happy path


def test_happy_path_from_empty_folder_to_published(review):
    w, ws, run = review
    steps = FakeSteps()
    publish = FakePublish()
    ensure = inline_ensure(w, ws, steps)
    replies = drive(w, run, ensure, default_agents(), publish)

    assert summary_of(replies) == [
        ("agents", "Plan", ["Plan the review's domains"]),
        ("agents", "Research", ["Domain 1: Topic 1", "Domain 2: Topic 2"]),
        ("agents", "Research", ["Domain 1: Topic 1 (notes)", "Domain 2: Topic 2 (notes)"]),
        ("agents", "Research", ["Describe works: batch 1"]),
        ("wait", "Evidence", []),    # PL-66: the worker names the phase before it runs
        ("agents", "Outline", ["Plan synthesis structure"]),
        ("agents", "Write", ["Write section 1: Section 1: Theme 1",
                             "Write section 2: Section 2: Theme 2"]),
        ("wait", "Check", []),
        ("agents", "Check", ["Fix round 1"]),
        ("wait", "Publish", []),     # ready after the wait: the publish is the next call's
        ("done", None, []),
    ]
    assert [r["id"] for r in replies] == [1, 2, 3, 4, 4, 5, 6, 6, 7, 7, 7]
    done = replies[-1]
    assert done["status"] == "published" and done["reason"] is None
    assert done["summary_path"] == (ws / "reviews" / NAME / fin.RUN_SUMMARY_PATH).as_posix()
    assert steps.calls == ["verify", "merge", "bib", "links", "gaps", "barrier", "overrides",
                           "build", "refs", "check", "refs", "check", "split", "cleanup",
                           "render", "summary"]
    assert publish.calls == 1
    # agents were started with the brief only
    assert [a["agent"] for a in replies[1]["agents"]] == ["literature-finder"] * 2
    assert [a["agent"] for a in replies[2]["agents"]] == ["literature-annotator"] * 2
    assert [a["agent"] for a in replies[3]["agents"]] == ["literature-describer"]
    brief = (w / "intermediate_files" / "briefs" / "find-1.md").resolve().as_posix()
    assert replies[1]["agents"][0]["prompt"] == f"Read your brief at `{brief}` and carry it out."
    # the published copy holds the final state: ready, fix round 1, no block
    final = json.loads((ws / "reviews" / NAME / PIPE / "state.json").read_text(encoding="utf-8"))
    assert final["ready_to_publish"] is True and "done" not in final
    assert final["fix_round"] == 1 and final["blocking_history"] == [[], []]
    assert final["flags"] == {"build_done": True, "split_done": True,
                              "cleanup_done": True, "rendered_done": True}
    assert final["step_counts"] == {"refs": 2, "check": 2}


def test_after_publish_nothing_is_written_into_the_workdir(review):
    w, ws, run = review
    publish = FakePublish()
    ensure = inline_ensure(w, ws, FakeSteps())
    replies = drive(w, run, ensure, default_agents(), publish)
    assert replies[-1]["status"] == "published" and not w.exists()
    # a lost reply: the script asks again, twice, and with a stale settled
    for settled in (5, 5, 0):
        again = nxt(w, run, settled, ensure, publish)
        assert again["action"] == "done" and again["status"] == "published"
        assert not w.exists()
    assert publish.calls == 1


def test_inplace_publish_answers_from_the_outcome_without_writing(tmp_path):
    """In place, W survives publish: a repeated next writes nothing into it."""
    ws = tmp_path / "ws"
    w = ws / "reviews" / NAME
    w.mkdir(parents=True)
    run = pl.init_run(w, ws, NAME, topic="t")
    ensure = inline_ensure(w, ws, FakeSteps())

    def publish(ctx):
        fin.write_outcome(ctx.workspace, ctx.name, {"status": "published"})
        return {"status": "ok", "blocking": [], "lines": {}}

    replies = drive(w, run, ensure, default_agents(), publish)
    assert replies[-1]["status"] == "published"
    before = {p: p.stat().st_mtime_ns for p in w.rglob("*") if p.is_file()}
    again = nxt(w, run, 5, ensure, publish)
    assert again["action"] == "done" and again["status"] == "published"
    after = {p: p.stat().st_mtime_ns for p in w.rglob("*") if p.is_file()}
    assert after == before


# --------------------------------------------------------- the five rules


def _to_research(review):
    w, ws, run = review
    ensure = inline_ensure(w, ws, FakeSteps())
    r1 = nxt(w, run, 0, ensure)
    play(w, default_agents())
    r2 = nxt(w, run, r1["id"], ensure)
    assert r2["action"] == "agents" and r2["phase"] == "Research"
    return w, ws, run, ensure, r2


def test_unsettled_action_is_returned_again_byte_identical(review):
    w, ws, run, ensure, r2 = _to_research(review)
    line = pl._dumps(r2)
    for _ in range(3):
        assert pl._dumps(nxt(w, run, 1, ensure)) == line     # a lost reply
    assert state(w)["attempts"] == {"plan": 1, "find-1": 1, "find-2": 1}


def test_repeated_settled_returns_the_same_next_action_without_reissuing(review):
    w, ws, run, ensure, r2 = _to_research(review)
    play(w, default_agents())
    r3 = nxt(w, run, r2["id"], ensure)
    assert r3["action"] == "agents" and r3["phase"] == "Research"
    assert [a["agent"] for a in r3["agents"]] == ["literature-annotator"] * 2
    issued = state(w)["issued"]
    for _ in range(2):
        again = nxt(w, run, r2["id"], ensure)                 # the same --settled again
        assert pl._dumps(again) == pl._dumps(r3)
    assert state(w)["issued"] == issued
    assert len(ensure.starts) == 3


@pytest.mark.parametrize("settled", [1, 0, 99, -4])
def test_stale_or_invented_settled_changes_nothing(review, settled):
    w, ws, run, ensure, r2 = _to_research(review)
    before = state(w)
    reply = nxt(w, run, settled, ensure)
    assert pl._dumps(reply) == pl._dumps(r2)
    after = state(w)
    before.pop("last_next_at"), after.pop("last_next_at")
    assert after == before
    assert len(ensure.starts) == 2


def test_two_next_calls_at_once_advance_the_state_once(review):
    w, ws, run = review
    steps = FakeSteps()
    threads = []
    ensure = inline_ensure(w, ws, steps, background=True, threads=threads)
    r1 = nxt(w, run, 0, ensure)
    for t in threads:
        t.join(10)
    play(w, default_agents())
    out = []
    barrier = threading.Barrier(2)

    def call():
        barrier.wait()
        out.append(nxt(w, run, r1["id"], ensure, timeout=10))

    callers = [threading.Thread(target=call) for _ in range(2)]
    for t in callers:
        t.start()
    for t in callers:
        t.join(20)
    for t in threads:
        t.join(10)
    assert len(out) == 2
    assert pl._dumps(out[0]) == pl._dumps(out[1])
    assert out[0]["action"] == "agents" and out[0]["id"] == 2
    s = state(w)
    assert s["next_id"] == 2
    assert s["issued"] == {"plan": 1, "find-1": 1, "find-2": 1}
    assert [e["unit"] for e in journal(w) if e["event"] == "unit_complete"] == ["plan"]


def test_wait_while_the_worker_runs_a_long_step(review):
    w, ws, run = review
    gate = threading.Event()
    steps = FakeSteps()
    table = steps.table()
    slow = table["gaps"]

    def gaps(ctx, a):
        gate.wait(10)
        return slow(ctx, a)

    class Steps(FakeSteps):
        def table(self):
            t = dict(table)
            t["gaps"] = gaps
            return t

    threads = []
    ensure = inline_ensure(w, ws, Steps(), background=True, threads=threads)
    agents = default_agents()
    r = nxt(w, run, 0, ensure)
    for t in threads:
        t.join(10)
    play(w, agents)
    for _ in range(3):                                   # find, annotate, then describe
        r = nxt(w, run, r["id"], ensure)
        for t in threads:
            t.join(10)
        play(w, agents)
    entering = nxt(w, run, r["id"], ensure, timeout=10)         # PL-66: the phase yield
    for t in threads:
        t.join(10)
    assert entering == {"action": "wait", "id": 4, "phase": "Evidence"}
    waiting = nxt(w, run, r["id"], ensure, timeout=0.3)
    assert waiting == {"action": "wait", "id": 4, "phase": "Evidence"}
    assert pw.worker_running(w)
    again = nxt(w, run, 4, ensure, timeout=0.2)                # settled again while it runs
    assert again == waiting
    gate.set()
    r = nxt(w, run, 4, ensure, timeout=10)
    assert r["action"] == "agents" and r["phase"] == "Outline" and r["id"] == 5
    for t in threads:
        t.join(10)


def test_a_second_start_supersedes_the_first_run(review):
    w, ws, run = review
    ensure = inline_ensure(w, ws, FakeSteps())
    r1 = nxt(w, run, 0, ensure)
    new = pl.init_run(w, ws, NAME)
    assert new != run
    assert nxt(w, run, r1["id"], ensure) == {"action": "superseded"}
    # the old run's call wrote nothing: the action is the new run's to settle
    assert state(w)["owner"] == new
    # init_run settled the action that was out: the new worker accepts it
    play(w, default_agents())
    r = nxt(w, new, 0, ensure)
    assert r["action"] == "agents" and r["phase"] == "Research"


def test_a_superseded_worker_mid_step_exits_without_writing(review):
    w, ws, run = review
    entered, release = threading.Event(), threading.Event()
    steps = FakeSteps()
    table = steps.table()

    def gaps(ctx, a):
        entered.set()
        release.wait(10)
        ctx.run("gaps", ["acquire_fulltext.py"])         # the guard re-reads the owner here
        ctx.store.write_record("gaps", inputs={}, outputs={}, result={"step_status": "ok"})
        return {"status": "ok", "blocking": [], "lines": {}}

    class Steps(FakeSteps):
        def table(self):
            return dict(table, gaps=gaps)

    threads = []
    ensure = inline_ensure(w, ws, Steps(), background=True, threads=threads)
    agents = default_agents()
    r = nxt(w, run, 0, ensure)
    for t in threads:
        t.join(10)
    play(w, agents)
    for _ in range(3):                                   # find, annotate, then describe
        r = nxt(w, run, r["id"], ensure)
        for t in threads:
            t.join(10)
        play(w, agents)
    assert nxt(w, run, r["id"], ensure, timeout=10)["action"] == "wait"      # PL-66: phase yield
    for t in threads:
        t.join(10)
    assert nxt(w, run, r["id"], ensure, timeout=0.2)["action"] == "wait"
    assert entered.wait(5)
    new = pl.init_run(w, ws, NAME)
    s_before = state(w)
    j_before = len(journal(w))
    # the new run waits while the old worker still holds the lock
    assert nxt(w, new, 0, ensure, timeout=0.2)["action"] == "wait"
    release.set()
    for t in threads:
        t.join(10)
    assert ps.Store(w).read_record("gaps") is None
    s_after = state(w)
    for s in (s_before, s_after):
        s.pop("last_next_at", None)
        s.pop("call_ends_at", None)      # each `next` call records its own end
    assert s_after == s_before
    assert not [e for e in journal(w)[j_before:] if e["event"] in ("stage_end", "end")]
    # the new run continues and runs the step itself
    r = nxt(w, new, 0, ensure, timeout=10)
    for t in threads:
        t.join(10)
    assert ps.Store(w).read_record("gaps") is not None


def test_the_worker_never_publishes(review):
    w, ws, run = review
    publish = FakePublish()
    steps = FakeSteps()
    ctx = fake_ctx(w, ws)
    agents = default_agents()
    for _ in range(10):                                   # drive the worker alone
        pl.run_worker(ctx, run, steps=steps.table())
        s = state(w)
        if s.get("ready_to_publish"):
            break
        play(w, agents)
        with ps.Store(w).state_lock():
            s = state(w)
            s["action"]["settled"] = True
            ps.Store(w).save_state(s)
    assert state(w)["ready_to_publish"] is True and publish.calls == 0
    pl.run_worker(ctx, run, steps=steps.table())          # a stray worker run
    assert publish.calls == 0 and w.exists()
    done = nxt(w, run, 0, inline_ensure(w, ws, steps), publish)
    assert done["status"] == "published" and publish.calls == 1


# ------------------------------------------------------------- limits


def test_a_unit_without_a_report_is_reissued_once_then_blocks(review):
    w, ws, run = review
    agents = default_agents(outline=lambda w, u, a: None)      # the synthesis planner dies
    ensure = inline_ensure(w, ws, FakeSteps())
    replies = drive(w, run, ensure, agents)
    assert [r.get("phase") for r in replies] == ["Plan", "Research", "Research", "Research",
                                                 "Evidence", "Outline", "Outline", None]
    brief2 = (w / "intermediate_files" / "briefs" / "outline.md").read_text(encoding="utf-8")
    assert pb.RETRY_NOTE in brief2
    done = replies[-1]
    assert done["action"] == "done" and done["status"] == "blocked"
    assert "outline" in done["reason"] and "2 attempts" in done["reason"]
    assert done["summary_path"] == (w / fin.RUN_SUMMARY_PATH).as_posix()
    md = (w / fin.RUN_SUMMARY_PATH).read_text(encoding="utf-8")
    assert done["reason"] in md
    rejected = [e for e in journal(w) if e["event"] == "unit_rejected"]
    assert [(e["unit"], e["attempt"], e["reason"]) for e in rejected] == [
        ("outline", "outline-1", "no report file"), ("outline", "outline-2", "no report file")]
    # a stored block answers done again, and the worker is not started
    starts = len(ensure.starts)
    assert nxt(w, run, 99, ensure)["status"] == "blocked"
    assert len(ensure.starts) == starts


def test_a_blocked_review_continues_after_a_new_start(review):
    w, ws, run = review
    ensure = inline_ensure(w, ws, FakeSteps())
    drive(w, run, ensure, default_agents(outline=lambda w, u, a: None))
    new = pl.init_run(w, ws, NAME)
    assert "done" not in state(w)
    r = nxt(w, new, 0, ensure)
    assert r["action"] == "agents" and r["phase"] == "Outline"
    assert state(w)["issued"]["outline"] == 3            # a fresh attempt id
    assert state(w)["attempts"]["outline"] == 1          # the limit starts again


def test_a_thin_bib_gets_one_broadened_find(review):
    w, ws, run = review
    calls = []

    def thin(w, u, a):
        calls.append(a)
        from pipeline_harness import finder
        finder(w, u, a, works=3 if u == "find-2" else 6)

    steps = FakeSteps()
    replies = drive(w, run, inline_ensure(w, ws, steps), default_agents(find=thin),
                    FakePublish())
    labels = [(r.get("phase"), [a["label"] for a in r.get("agents", [])]) for r in replies]
    assert labels[:8] == [
        ("Plan", ["Plan the review's domains"]),
        ("Research", ["Domain 1: Topic 1", "Domain 2: Topic 2"]),
        ("Research", ["Domain 1: Topic 1 (notes)", "Domain 2: Topic 2 (notes)"]),
        ("Research", ["Describe works: batch 1"]),
        ("Research", ["Domain 2: Topic 2"]),                   # the broadened find
        ("Research", ["Domain 2: Topic 2 (notes)"]),           # the union, annotated afresh
        ("Research", ["Describe works: batch 2"]),             # only the new works
        ("Evidence", [])]
    assert calls == ["find-1-1", "find-2-1", "find-2-2"]
    assert replies[-1]["status"] == "published"
    final = state_from_published(ws)
    assert final["broadened"] == ["find-2"]
    assert final["issued"]["annotate-2"] == 2 and final["attempts"]["annotate-2"] == 1
    assert steps.calls[:8] == ["verify", "merge", "bib", "links", "verify", "merge", "bib", "links"]
    pub = ws / "reviews" / NAME
    # the first round was kept under .r1; its owned files went aside
    stale = pub / PIPE / "stale" / "find-2-2"
    assert sorted(p.relative_to(stale).as_posix() for p in stale.rglob("*") if p.is_file()) == [
        "intermediate_files/pipeline/reports/find-2.json",
        "intermediate_files/research/candidates-2.json", "intermediate_files/research/slugs-2.json"]
    research = pub / "intermediate_files" / "research"
    assert (research / "candidates-2.r1.json").read_bytes() == \
        (stale / "intermediate_files/research/candidates-2.json").read_bytes()
    assert (research / "find-2.r1.report.json").is_file() and (research / "slugs-2.r1.json").is_file()
    verified = json.loads((research / "verified-2.json").read_text(encoding="utf-8"))
    assert len(verified["records"]) == 6                       # 3 + 3, both rounds
    brief = pub / "intermediate_files" / "briefs" / "find-2.md"
    assert pb.BROADEN_NOTE in brief.read_text(encoding="utf-8")


def test_a_domain_left_without_a_work_after_the_broaden_blocks(review):
    w, ws, run = review

    def drop_all(w, u, a):
        from pipeline_harness import annotator
        if u == "annotate-2":
            v = json.loads((w / "intermediate_files/research/verified-2.json")
                           .read_text(encoding="utf-8"))
            annotator(w, u, a, drop={r["key"] for r in v["records"]})
        else:
            annotator(w, u, a)

    replies = drive(w, run, inline_ensure(w, ws, FakeSteps()), default_agents(annotate=drop_all))
    done = replies[-1]
    assert done["status"] == "blocked"
    assert done["reason"] == "Domain 2: no work was kept after the broaden attempt."
    assert state(w)["broadened"] == ["find-2"]


def state_from_published(ws):
    return json.loads((ws / "reviews" / NAME / PIPE / "state.json").read_text(encoding="utf-8"))


def test_a_never_fixing_assembler_gets_exactly_two_rounds(review):
    w, ws, run = review
    steps = FakeSteps(blocking=["ERROR citation: (Nobody 2020) does not resolve"])
    replies = drive(w, run, inline_ensure(w, ws, steps), default_agents(), FakePublish())
    labels = [a["label"] for r in replies for a in r.get("agents", [])]
    assert [x for x in labels if x.startswith("Fix round")] == ["Fix round 1", "Fix round 2"]
    done = replies[-1]
    assert done["status"] == "blocked" and "unchanged by 2 fix rounds" in done["reason"]
    s = state(w)
    assert s["fix_round"] == 2
    f = ["ERROR citation: (Nobody 2020) does not resolve"]
    assert s["blocking_history"] == [f, f, f]
    assert steps.calls[-6:] == ["refs", "check", "refs", "check", "refs", "check"]
    assert "split" not in steps.calls
    assert (w / fin.RUN_SUMMARY_PATH).is_file()


def test_an_assembler_that_fixes_ends_the_loop_clean(review):
    w, ws, run = review
    steps = FakeSteps(blocking=["FAIL verbatim: x"])

    def fix(w, u, a):
        review_md = w / f"literature-review-{NAME}.md"
        review_md.write_text(review_md.read_text(encoding="utf-8") + "\nFIXED\n", encoding="utf-8")
        from pipeline_harness import assembler
        assembler(w, u, a, fixed=["FAIL verbatim: x"])

    replies = drive(w, run, inline_ensure(w, ws, steps), default_agents(assemble=fix),
                    FakePublish())
    assert replies[-1]["status"] == "published"
    assert state_from_published(ws)["blocking_history"] == [["FAIL verbatim: x"], []]


def test_task_progress_is_written_by_the_worker_and_moves_with_the_cleanup(review):
    w, ws, run = review
    ensure = inline_ensure(w, ws, FakeSteps())
    r = nxt(w, run, 0, ensure)
    progress = w / "task-progress.md"
    assert progress.is_file()
    assert "Cognitive autonomy and AI" in progress.read_text(encoding="utf-8")
    play(w, default_agents())
    nxt(w, run, r["id"], ensure)
    assert "plan: ok" in progress.read_text(encoding="utf-8")
    replies = drive(w, run, ensure, default_agents(), FakePublish())
    dest = ws / "reviews" / NAME
    assert not (dest / "task-progress.md").exists()
    text = (dest / "intermediate_files" / "task-progress.md").read_text(encoding="utf-8")
    assert "cleanup: ok" in text and "render: ok" in text and "Publish: ready" in text
    assert replies[-1]["status"] == "published"


def test_restart_exhaustion_blocks_with_a_summary(review):
    w, ws, run = review
    with ps.Store(w).state_lock():
        s = state(w)
        s.update(worker_active=True, worker_restarts=pw.MAX_RESTARTS)
        ps.Store(w).save_state(s)
    done = pl.cmd_next(w, run, 0, ensure=pw.ensure_worker, timeout=1, poll=0.01)
    assert done["action"] == "done" and done["status"] == "blocked"
    assert done["reason"] == pl.EXHAUSTED_REASON
    assert pl.EXHAUSTED_REASON in (w / fin.RUN_SUMMARY_PATH).read_text(encoding="utf-8")
    assert state(w)["done"]["reason"] == pl.EXHAUSTED_REASON


def test_a_failed_spawn_counts_toward_the_restart_limit(review):
    w, ws, run = review
    calls = []

    def ensure(workdir, argv, *, cwd, store, env=None, log_path=None, may_spawn=None):
        calls.append(1)
        return pw.ensure_worker(workdir, [sys.executable, "-c", "raise SystemExit(3)"],
                                cwd=cwd, store=store, may_spawn=may_spawn)

    done = pl.cmd_next(w, run, 0, ensure=ensure, timeout=10, poll=0.01)
    assert done["status"] == "blocked" and done["reason"] == pl.EXHAUSTED_REASON
    assert len(calls) == pw.MAX_RESTARTS + 2           # the first start, 3 restarts, refused


class _Thread:
    """What ensure_worker sees of a spawned child: poll() is None while the
    in-process worker runs, then 1 (it crashed)."""

    def __init__(self, t):
        self.t = t

    def poll(self):
        return None if self.t.is_alive() else 1


def test_a_worker_crashing_on_every_call_ends_in_the_restart_cap(review, monkeypatch):
    """complete_unit raises every time: each worker dies before it can say
    so. Every crash still counts, so repeated next calls end in the
    restart-cap block with a summary, not in an endless respawn."""
    w, ws, run = review
    steps, threads, crashes = FakeSteps(), [], []

    def crashing(ctx, unit, attempt, **kw):
        raise RuntimeError("complete_unit crashed")

    def spawn(argv, *, cwd, env, log_path):
        run_id = argv[argv.index("--run") + 1]

        def body():
            try:
                pl.run_worker(fake_ctx(w, ws), run_id, steps=steps.table())
            except RuntimeError as exc:
                crashes.append(str(exc))
        t = threading.Thread(target=body, daemon=True)
        threads.append(t)
        t.start()
        return _Thread(t)

    monkeypatch.setattr(pw, "_spawn", spawn)
    monkeypatch.setattr(pl, "complete_unit", crashing)
    r = pl.cmd_next(w, run, 0, ensure=pw.ensure_worker, timeout=5, poll=0.01)
    assert r["action"] == "agents" and r["phase"] == "Plan"
    play(w, default_agents())
    settled, replies = r["id"], []
    for _ in range(6):
        replies.append(pl.cmd_next(w, run, settled, ensure=pw.ensure_worker, timeout=5,
                                   poll=0.01))
        if replies[-1]["action"] == "done":
            break
    for t in threads:
        t.join(10)
    done = replies[-1]
    assert done["action"] == "done" and done["status"] == "blocked"
    assert done["reason"] == pl.EXHAUSTED_REASON
    assert len(threads) == 2 + pw.MAX_RESTARTS        # the plan, the first crash, 3 restarts
    assert len(crashes) == 1 + pw.MAX_RESTARTS
    assert pl.EXHAUSTED_REASON in (w / fin.RUN_SUMMARY_PATH).read_text(encoding="utf-8")


@pytest.mark.parametrize("step", ["overrides", "summary"])
def test_a_failed_overrides_or_summary_step_blocks(review, step):
    w, ws, run = review
    steps = FakeSteps(fail={step: {"status": "crashed", "blocking": [f"{step} broke"],
                                   "lines": {}}})
    replies = drive(w, run, inline_ensure(w, ws, steps), default_agents(), FakePublish())
    done = replies[-1]
    assert done["status"] == "blocked" and f"The {step} step failed: {step} broke" in done["reason"]
    assert steps.calls.count(step) == 1


def test_a_step_that_leaves_no_ok_record_is_not_run_again_by_the_worker(review):
    """The gap step is built never to block; should one return without an ok
    record anyway, the worker does not run it in a tight loop."""
    w, ws, run = review
    steps = FakeSteps(fail={"gaps": {"status": "crashed", "blocking": [], "lines": {}}})
    replies = drive(w, run, inline_ensure(w, ws, steps), default_agents())
    done = replies[-1]
    assert done["status"] == "blocked"
    assert done["reason"] == "The gaps step did not complete and was not run a second time."
    assert steps.calls == ["verify", "merge", "bib", "links", "gaps"]
    assert (w / fin.RUN_SUMMARY_PATH).is_file()


def test_a_crashed_build_blocks_and_writes_the_summary(review):
    w, ws, run = review
    steps = FakeSteps(fail={"build": {"status": "crashed", "blocking": ["dedupe_bib.py crashed: x"],
                                      "lines": {}}})
    replies = drive(w, run, inline_ensure(w, ws, steps), default_agents())
    done = replies[-1]
    assert done["status"] == "blocked" and "dedupe_bib.py crashed: x" in done["reason"]
    assert "build_done" not in state(w).get("flags", {})
    assert (w / fin.RUN_SUMMARY_PATH).is_file()


def test_a_copy_mismatch_refusal_is_retried_once(review):
    w, ws, run = review
    tries = []

    def publish(ctx):
        tries.append(1)
        if len(tries) == 1:
            fin.write_outcome(ctx.workspace, ctx.name, {"status": "refused", "publish": {
                "error": "the copy does not match", "changed_during_copy": ["x"],
                "mismatched": [], "extra": []}})
            return {"status": "blocked", "blocking": ["the copy does not match"], "lines": {}}
        fin.write_outcome(ctx.workspace, ctx.name, {"status": "published"})
        return {"status": "ok", "blocking": [], "lines": {}}

    replies = drive(w, run, inline_ensure(w, ws, FakeSteps()), default_agents(), publish)
    assert replies[-1]["status"] == "published" and len(tries) == 2


def test_a_second_refusal_is_reported_and_not_retried_again(review):
    w, ws, run = review
    tries = []

    def publish(ctx):
        tries.append(1)
        fin.write_outcome(ctx.workspace, ctx.name, {"status": "refused", "publish": {
            "error": "the copy does not match", "changed_during_copy": ["x"]}})
        return {"status": "blocked", "blocking": ["the copy does not match"], "lines": {}}

    ensure = inline_ensure(w, ws, FakeSteps())
    replies = drive(w, run, ensure, default_agents(), publish)
    assert replies[-1]["status"] == "blocked"
    assert replies[-1]["reason"] == "the copy does not match" and len(tries) == 2
    again = nxt(w, run, 5, ensure, publish)
    assert again["status"] == "blocked" and "refused" in again["reason"] and len(tries) == 2


def test_a_publish_ready_refusal_stores_the_block_and_a_blocked_summary(review):
    w, ws, run = review
    tries = []

    def publish(ctx):                       # refuses before workdir.py runs
        tries.append(1)
        return {"status": "blocked", "blocking": ["literature-domain-1.bib changed after the "
                                                  "clean check"], "lines": {}}

    ensure = inline_ensure(w, ws, FakeSteps())
    replies = drive(w, run, ensure, default_agents(), publish)
    done = replies[-1]
    assert done["status"] == "blocked" and "changed after the clean check" in done["reason"]
    assert state(w)["done"]["status"] == "blocked"
    rec = ps.Store(w).read_record("summary")
    assert rec["result"]["outcome"] == "blocked"
    again = nxt(w, run, 5, ensure, publish)
    assert again["status"] == "blocked" and len(tries) == 1


# --------------------------------------------- publish and ownership (F)


def _to_ready(review):
    """Drive the review to ready_to_publish without publishing it."""
    w, ws, run = review
    steps = FakeSteps()
    for _ in range(12):                                 # the worker alone, settling by hand
        pl.run_worker(fake_ctx(w, ws), run, steps=steps.table())
        if state(w).get("ready_to_publish"):
            break
        play(w, default_agents())
        with ps.Store(w).state_lock():
            s = state(w)
            s["action"]["settled"] = True
            ps.Store(w).save_state(s)
    assert state(w).get("ready_to_publish") and not pw.worker_running(w)
    return inline_ensure(w, ws, steps)


@pytest.mark.parametrize("change, expected", [
    ({"owner": "someone-else"}, {"action": "superseded"}),
    ({"ready_to_publish": False}, "wait"),
    ({"done": {"status": "blocked", "reason": "Stopped by hand."}}, "done"),
])
def test_publish_rechecks_ownership_under_the_publish_lock(review, monkeypatch, change,
                                                           expected):
    """Between the answer that said "publish" and the publish lock, the run
    lost its claim: nothing is published."""
    w, ws, run = review
    ensure = _to_ready(review)
    real = fin.settle_publishing

    def meanwhile(workspace, name, *, lock_held):
        if lock_held:                                  # inside the publish lock
            with ps.Store(w).state_lock():
                s = state(w)
                s.update(change)
                ps.Store(w).save_state(s)
        return real(workspace, name, lock_held=lock_held)

    monkeypatch.setattr(fin, "settle_publishing", meanwhile)
    publish = FakePublish()
    r = nxt(w, run, 0, ensure, publish)
    assert publish.calls == 0 and w.exists()
    if isinstance(expected, dict):
        assert r == expected
    else:
        assert r["action"] == expected


def test_no_worker_is_spawned_for_a_run_that_lost_ownership(review):
    """The owner changes between the answer and the spawn: ensure_worker
    asks may_spawn under the state lock, spawns nothing and opens no log."""
    w, ws, run = review
    spawned = []

    def ensure(workdir, argv, *, cwd, store, env=None, log_path=None, may_spawn=None):
        with store.state_lock():
            s = store.load_state()
            s["owner"] = "a-newer-start"
            store.save_state(s)
        return pw.ensure_worker(workdir, argv, cwd=cwd, store=store, env=env,
                                log_path=log_path, may_spawn=may_spawn)

    import pipeline_worker
    real_spawn = pipeline_worker._spawn
    pipeline_worker._spawn = lambda *a, **k: spawned.append(a) or real_spawn(*a, **k)
    try:
        r = pl.cmd_next(w, run, 0, ensure=ensure, timeout=1, poll=0.01)
    finally:
        pipeline_worker._spawn = real_spawn
    assert r == {"action": "superseded"}
    assert spawned == [] and not (w / pl.WORKER_LOG).exists()


def test_no_worker_is_spawned_into_a_folder_that_is_gone(review):
    w, ws, run = review
    import shutil

    def ensure(workdir, argv, *, cwd, store, env=None, log_path=None, may_spawn=None):
        shutil.rmtree(w)                               # publish deleted it meanwhile
        return pw.ensure_worker(workdir, argv, cwd=cwd, store=store, env=env,
                                log_path=log_path, may_spawn=may_spawn)

    r = pl.cmd_next(w, run, 0, ensure=ensure, timeout=1, poll=0.01)
    assert r["action"] == "done" and not w.exists()


def test_no_worker_is_spawned_while_the_outcome_says_publishing(review):
    """A publish begins between the answer and the spawn: may_spawn sees the
    publishing outcome under the state lock, and nothing is spawned."""
    w, ws, run = review
    spawned = []

    def ensure(workdir, argv, *, cwd, store, env=None, log_path=None, may_spawn=None):
        fin.write_outcome(ws, NAME, {"status": "publishing", "name": NAME})
        return pw.ensure_worker(workdir, argv, cwd=cwd, store=store, env=env,
                                log_path=log_path, may_spawn=may_spawn)

    import pipeline_worker
    real_spawn = pipeline_worker._spawn
    pipeline_worker._spawn = lambda *a, **k: spawned.append(a) or real_spawn(*a, **k)
    try:
        with ps._exclusive_lock(pl._publish_lock(w), 0):      # that publish is in flight
            r = pl.cmd_next(w, run, 0, ensure=ensure, timeout=0.5, poll=0.01)
    finally:
        pipeline_worker._spawn = real_spawn
    assert spawned == [] and not (w / pl.WORKER_LOG).exists()
    assert r["action"] == "wait" and r["phase"] == "Publish"
    assert fin.read_outcome(ws, NAME) == {"status": "publishing", "name": NAME}


def _mark_delivered(dest):
    import workdir as wd
    (dest / wd.META_REL).parent.mkdir(parents=True, exist_ok=True)
    (dest / wd.META_REL).write_text(json.dumps({"format": 1, "review_id": "r", "name": NAME,
                                                "state": "published"}), encoding="utf-8")


def test_a_kill_right_after_a_local_publish_reads_published(review):
    """workdir.py publish delivered the review and deleted W; the parent
    next was killed before it rewrote the outcome file."""
    w, ws, run = review
    ensure = _to_ready(review)
    import shutil
    shutil.copytree(w, ws / "reviews" / NAME)
    _mark_delivered(ws / "reviews" / NAME)
    shutil.rmtree(w)
    fin.write_outcome(ws, NAME, {"status": "publishing", "name": NAME})
    publish = FakePublish()
    r = nxt(w, run, 5, ensure, publish)
    assert r["action"] == "done" and r["status"] == "published", r
    assert publish.calls == 0 and not w.exists()
    assert fin.read_outcome(ws, NAME)["status"] == "published"


def test_a_publishing_outcome_with_the_review_delivered_is_published_not_retried(tmp_path):
    """In place, W survives: next must not start a second workdir.py publish."""
    ws = tmp_path / "ws"
    w = ws / "reviews" / NAME
    w.mkdir(parents=True)
    run = pl.init_run(w, ws, NAME, topic="t")
    ensure = _to_ready((w, ws, run))
    fin.write_outcome(ws, NAME, {"status": "publishing", "name": NAME})
    _mark_delivered(w)
    publish = FakePublish()
    r = nxt(w, run, 0, ensure, publish)
    assert r["action"] == "done" and r["status"] == "published"
    assert publish.calls == 0
    assert fin.read_outcome(ws, NAME)["status"] == "published"


def test_an_interrupted_publish_blocks_until_a_new_start_retries_it(review):
    w, ws, run = review
    ensure = _to_ready(review)
    fin.write_outcome(ws, NAME, {"status": "publishing", "name": NAME})
    publish = FakePublish()
    r = nxt(w, run, 0, ensure, publish)
    assert r["action"] == "done" and r["status"] == "blocked"
    assert r["reason"] == fin.INTERRUPTED_REASON and publish.calls == 0
    assert fin.reconcile_outcome(ws, NAME, w)["status"] == "not_published"
    new = pl.init_run(w, ws, NAME)
    assert fin.read_outcome(ws, NAME) is None
    r = nxt(w, new, 0, ensure, publish)
    assert r["action"] == "wait" and publish.calls == 0     # the worker made it ready again
    r = nxt(w, new, 0, ensure, publish)
    assert r["action"] == "done" and r["status"] == "published" and publish.calls == 1


def test_a_missing_workdir_is_not_recreated(tmp_path):
    w = tmp_path / "gone"
    r = pl.cmd_next(w, "abc", 0, ensure=lambda *a, **k: "started", timeout=0.1, poll=0.01)
    assert r["action"] == "done" and r["status"] == "blocked"
    assert not w.exists()


# --------------------------------------------------- the real detached worker


@pytest.fixture
def real_home(tmp_path, monkeypatch):
    """The child cannot see a monkeypatched LOCK_DIR: give it a HOME and a
    cache root whose lock folder is the parent's."""
    home = tmp_path / "home"
    monkeypatch.setattr(ps, "LOCK_DIR", home / ".cache" / "phillit" / "pipeline-locks")
    return {**os.environ, "HOME": str(home), "PHILLIT_CACHE_DIR": str(home / ".cache" / "phillit")}


@posix_only
def test_real_worker_issues_the_plan_then_the_research(review, real_home):
    w, ws, run = review
    r1 = pl.cmd_next(w, run, 0, env=real_home, timeout=30, poll=0.05)
    assert r1["action"] == "agents" and r1["phase"] == "Plan" and r1["id"] == 1
    assert pw.wait_for(lambda: not pw.worker_running(w), timeout=15, poll=0.05)
    assert (w / "intermediate_files" / "briefs" / "plan.md").is_file()
    play(w, default_agents())
    r2 = pl.cmd_next(w, run, 1, env=real_home, timeout=30, poll=0.05)
    assert r2["action"] == "agents" and r2["phase"] == "Research"
    assert pw.wait_for(lambda: not pw.worker_running(w), timeout=15, poll=0.05)
    assert (w / pl.WORKER_LOG).is_file()
    assert state(w)["worker_restarts"] == 0


@posix_only
def test_real_worker_of_a_superseded_run_writes_nothing(review, real_home):
    w, ws, run = review
    new = pl.init_run(w, ws, NAME)
    before = state(w)
    argv = pl.worker_argv(w, run)                         # the OLD run's worker
    proc = subprocess.run(argv, cwd=str(ws), env=real_home, timeout=60,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.returncode == 0, proc.stderr
    assert state(w) == before and not (w / "intermediate_files" / "briefs").exists()
    r = pl.cmd_next(w, new, 0, env=real_home, timeout=30, poll=0.05)
    assert r["action"] == "agents" and r["phase"] == "Plan"
    assert pw.wait_for(lambda: not pw.worker_running(w), timeout=15, poll=0.05)


@posix_only
def test_cli_next_prints_one_compact_json_line(review, real_home):
    w, ws, run = review
    script = Path(pl.__file__)
    proc = subprocess.run([sys.executable, str(script), "next", str(w), "--run", "nope",
                           "--settled", "0"], cwd=str(ws), env=real_home, timeout=60,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == '{"action":"superseded"}\n'


# ------------------------------------------- PL-55: call-bound hosts

def _research_settled(review, ensure, agents):
    """Drive the review until the describers have run: the next call runs the
    bib and links steps and then reaches the Evidence phase."""
    w, ws, run = review
    r = nxt(w, run, 0, ensure)                      # plan
    settled = play(w, agents)
    r = nxt(w, run, settled, ensure)                # find
    settled = play(w, agents)
    r = nxt(w, run, settled, ensure, timeout=1000.0)   # verify and merge fit; annotate
    settled = play(w, agents)
    r = nxt(w, run, settled, ensure, timeout=1000.0)   # describe
    return r, play(w, agents)


def _to_evidence(review, ensure, agents):
    """Drive the review until the worker has entered Evidence (the phase yield
    PL-66 ends that call); the next call runs the Evidence steps."""
    w, ws, run = review
    r, settled = _research_settled(review, ensure, agents)
    r = nxt(w, run, settled, ensure, timeout=1000.0)
    assert r["action"] == "wait" and r["phase"] == "Evidence"
    return r, settled


def test_call_bound_mode_follows_the_override_and_the_sandbox(monkeypatch):
    monkeypatch.setattr(pl.sys, "platform", "linux")
    assert pl.call_bound({"SANDBOX_RUNTIME": "1"}) is True
    assert pl.call_bound({}) is False
    assert pl.call_bound({"SANDBOX_RUNTIME": "1", "PHILLIT_CALL_BOUND": "0"}) is False
    monkeypatch.setattr(pl.sys, "platform", "darwin")
    assert pl.call_bound({"SANDBOX_RUNTIME": "1"}) is False
    assert pl.call_bound({"PHILLIT_CALL_BOUND": "1"}) is True


def test_a_call_bound_worker_yields_before_a_step_that_cannot_fit(review, monkeypatch):
    """The barrier needs STEP_FLOOR['barrier'] seconds of the call: with a
    short call the worker yields instead of starting it, the yield is no
    restart, and `next` answers `wait` at once instead of waiting out the
    call or respawning the worker."""
    monkeypatch.setenv("PHILLIT_CALL_BOUND", "1")
    w, ws, run = review
    steps = FakeSteps()
    ensure = inline_ensure(w, ws, steps)
    agents = default_agents()
    r, settled = _to_evidence(review, ensure, agents)
    import time as _t
    t0 = _t.monotonic()
    r = nxt(w, run, settled, ensure, timeout=300.0)  # gaps fits, the barrier does not
    assert _t.monotonic() - t0 < 30
    assert r["action"] == "wait" and r["phase"] == "Evidence"
    assert "barrier" not in steps.calls and "gaps" in steps.calls
    s = state(w)
    assert s["worker_active"] is False and s.get("worker_restarts", 0) == 0
    assert s["yielded_at"] == s["call_ends_at"]
    assert [e for e in journal(w) if e["event"] == "yield"][-1]["step"] == "barrier"
    # A call long enough for the barrier runs it, with --until in its args.
    r = nxt(w, run, r["id"], ensure, timeout=1000.0)
    assert "barrier" in steps.calls
    assert r["action"] == "agents" and r["phase"] == "Outline"
    assert state(w).get("worker_restarts", 0) == 0


def test_a_worker_that_is_not_call_bound_never_yields(review, monkeypatch):
    monkeypatch.setenv("PHILLIT_CALL_BOUND", "0")
    w, ws, run = review
    steps = FakeSteps()
    ensure = inline_ensure(w, ws, steps)
    agents = default_agents()
    r, settled = _to_evidence(review, ensure, agents)
    r = nxt(w, run, settled, ensure, timeout=5.0)
    assert "barrier" in steps.calls
    assert not [e for e in journal(w) if e["event"] == "yield" and e.get("why") != "phase"]


def test_step_args_carry_until_only_when_call_bound(review, monkeypatch):
    w, ws, run = review
    ctx = fake_ctx(w, ws)
    st_ = {"call_ends_at": 1_000_000.0}
    facts = pl.gather_facts(ctx, state(w))
    monkeypatch.setenv("PHILLIT_CALL_BOUND", "1")
    assert pl._step_args(ctx, st_, facts, "barrier")["until"] == 1_000_000.0 - pl.UNTIL_MARGIN
    monkeypatch.setenv("PHILLIT_CALL_BOUND", "0")
    assert pl._step_args(ctx, st_, facts, "barrier")["until"] is None


def test_a_bib_at_the_barriers_planned_hash_keeps_its_bib_unit_current(review):
    """PL-55 / the service's finding: a worker killed after the barrier wrote
    a domain bib but before its record must not cost a new bib step."""
    w, ws, run = review
    ctx = fake_ctx(w, ws)
    bib = w / "literature-domain-1.bib"
    bib.write_text("@article{a,\n  title = {T}\n}\n", encoding="utf-8")
    h0 = ps.sha256_file(bib)
    ctx.store.write_record("bib-1", inputs={}, outputs={"literature-domain-1.bib": h0},
                           result={})
    bib.write_text("@article{a,\n  title = {T},\n  keywords = {EVIDENCE-NONE}\n}\n",
                   encoding="utf-8")
    h1 = ps.sha256_file(bib)
    assert not pl._unit_current(ctx, "bib-1", None, pl._barrier_plan(ctx))
    plan = w / "intermediate_files" / "pipeline" / "barrier_writes.json"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(json.dumps({"version": 2, "bibs": {
        "literature-domain-1.bib": [[h0, h1]]}}), encoding="utf-8")
    assert pl._unit_current(ctx, "bib-1", None, pl._barrier_plan(ctx))
    plan.write_text(json.dumps({"version": 2, "bibs": {
        "literature-domain-1.bib": [["other", h1]]}}), encoding="utf-8")
    assert not pl._unit_current(ctx, "bib-1", None, pl._barrier_plan(ctx))
    # a second barrier run killed mid-write: h0 -> h1 -> h2 still links
    plan.write_text(json.dumps({"version": 2, "bibs": {
        "literature-domain-1.bib": [[h0, h1], [h1, "h2"]]}}), encoding="utf-8")
    assert pl._planned_from(pl._barrier_plan(ctx)["literature-domain-1.bib"], h0, "h2")
    assert not pl._planned_from([["a", "b"], ["b", "a"]], "a", "c")   # a cycle ends
    assert pl._planned_from([("A", "B"), ("A", "C"), ("B", "D")], "A", "D")   # any branch



def test_a_step_that_yielded_twice_runs_anyway(review, monkeypatch):
    """A call whose own overhead always leaves less than the floor must not
    stall the review: after MAX_YIELDS yields in a row the step runs,
    bounded by --until."""
    monkeypatch.setenv("PHILLIT_CALL_BOUND", "1")
    w, ws, run = review
    steps = FakeSteps()
    ensure = inline_ensure(w, ws, steps)
    agents = default_agents()
    r, settled = _to_evidence(review, ensure, agents)
    for _ in range(pl.MAX_YIELDS):
        r = nxt(w, run, settled, ensure, timeout=300.0)
        assert r["action"] == "wait" and "barrier" not in steps.calls
    r = nxt(w, run, settled, ensure, timeout=300.0)
    assert "barrier" in steps.calls
    assert "yield_streak" not in state(w)


def test_until_reaches_the_scripts_argv(review):
    """The real steps put --until on the gaps and barrier command lines."""
    w, ws, run = review
    from pipeline_harness import ScriptSim  # noqa: PLC0415
    import pipeline_steps as st  # noqa: PLC0415
    runner = ScriptSim(w)
    ctx = st.Ctx(workdir=w, workspace=ws, name=NAME, store=ps.Store(w),
                 scripts=Path(st.__file__).parent, run=runner)
    st.step_gaps(ctx, 1, until=1234.5)
    st.step_barrier(ctx, 1, until=1234.5)
    for argv in runner.argvs[:2]:
        assert argv[-2:] == ["--until", "1234.500"]
    st.step_gaps(ctx, 1)
    assert "--until" not in runner.argvs[-1]



def test_escalation_blocks_when_even_a_fresh_call_leaves_too_little(review, monkeypatch):
    """After MAX_YIELDS yields, a step with less than ESCALATE_MIN_SECONDS of
    the call left is not started (it would be killed mid-way): the run
    blocks and says to raise the wait."""
    monkeypatch.setenv("PHILLIT_CALL_BOUND", "1")
    w, ws, run = review
    steps = FakeSteps()
    ensure = inline_ensure(w, ws, steps)
    agents = default_agents()
    r, settled = _to_evidence(review, ensure, agents)
    r = nxt(w, run, settled, ensure, timeout=300.0)          # gaps runs, barrier yields
    for _ in range(pl.MAX_YIELDS):
        r = nxt(w, run, settled, ensure, timeout=60.0)
    assert r["action"] == "done" and "barrier" not in steps.calls
    assert "PHILLIT_NEXT_WAIT" in state(w)["done"]["reason"]



def test_the_barrier_floor_leaves_corroboration_time_after_the_tail():
    """The service's triage: the floor and the barrier's tail live in two
    files; at a long wait the floor must leave 300 s before the tail."""
    sys.path.insert(0, str(Path(pl.__file__).parent))
    import evidence_barrier as eb  # noqa: PLC0415
    assert pl.BARRIER_FULL_FLOOR >= eb.UNTIL_TAIL_SECONDS + pl.UNTIL_MARGIN + 300
    assert pl.step_floor("barrier", 900) == pl.BARRIER_FULL_FLOOR
    assert pl.step_floor("barrier", 480) == pl.STEP_FLOOR["barrier"]
    assert pl.step_floor("render", 900) == pl.STEP_FLOOR_DEFAULT


# ------------------------------------------- Research: verify and bib in the worker


class _PendingVerify(FakeSteps):
    """Verify whose runs report ``progress`` in turn, domains pending, until
    the last value: that run verifies every domain."""

    def __init__(self, progress, **kw):
        super().__init__(**kw)
        self.progress = list(progress)        # progress of each run; the last one finishes

    def _verify(self, ctx, a):
        if len(self.progress) > 1:
            p = self.progress.pop(0)
            ctx.store.write_record("verify", inputs={}, outputs={}, result={
                "step_status": "ok", "blocking": [], "progress": p, "pending": [1, 2]})
            return {"status": "ok", "blocking": [], "lines": {}}
        return super()._verify(ctx, a)


def test_a_verify_that_resolved_nothing_ends_the_call(review):
    """With a source down, Verify returns ok with domains pending and no
    progress: the worker does not run it again at once but yields the call;
    the next call runs it again."""
    w, ws, run = review
    steps = _PendingVerify([0, 1])
    ensure = inline_ensure(w, ws, steps)
    agents = default_agents()
    r = nxt(w, run, 0, ensure)
    settled = play(w, agents)
    r = nxt(w, run, settled, ensure)                # find
    settled = play(w, agents)
    r = nxt(w, run, settled, ensure, timeout=5.0)
    assert r == {"action": "wait", "id": 2, "phase": "Research"}
    assert steps.calls == ["verify"]                 # once; the repeat yields instead
    s = state(w)
    assert s["yielded_at"] == s["call_ends_at"] and s.get("worker_restarts", 0) == 0
    assert [e["why"] for e in journal(w) if e["event"] == "yield"] == ["no progress"]
    r = nxt(w, run, settled, ensure, timeout=5.0)    # the next call: Verify finishes
    assert steps.calls == ["verify", "verify", "merge"]
    assert r["action"] == "agents" and [a["agent"] for a in r["agents"]] == \
        ["literature-annotator"] * 2


def test_a_verify_that_made_progress_runs_again_in_the_same_call(review):
    w, ws, run = review
    steps = _PendingVerify([3, 2, 0])
    ensure = inline_ensure(w, ws, steps)
    agents = default_agents()
    r = nxt(w, run, 0, ensure)
    settled = play(w, agents)
    r = nxt(w, run, settled, ensure)                # find
    settled = play(w, agents)
    r = nxt(w, run, settled, ensure, timeout=5.0)
    assert r["action"] == "agents" and r["phase"] == "Research"
    assert steps.calls == ["verify"] * 3 + ["merge"]
    assert not [e for e in journal(w) if e["event"] == "yield"]


def test_a_verify_that_blocks_itself_stores_its_reason(review):
    w, ws, run = review
    why = "Verify made no progress in 3 calls; unavailable: semantic_scholar"
    steps = FakeSteps(fail={"verify": {"status": "blocked", "blocking": [why], "lines": {}}})
    replies = drive(w, run, inline_ensure(w, ws, steps), default_agents())
    assert replies[-1]["status"] == "blocked"
    assert replies[-1]["reason"] == f"The verify step failed: {why}"
    assert steps.calls == ["verify"]


def test_a_bib_step_that_leaves_a_domain_stale_is_not_run_twice(review):
    """A bib step that returns ok while a domain is still not current (it
    could not record it) blocks instead of looping."""
    w, ws, run = review

    class Steps(FakeSteps):
        def _bib(self, ctx, a):
            ctx.store.write_record("bib", inputs={}, outputs={},
                                   result={"step_status": "ok", "blocking": [], "recorded": []})
            return {"status": "ok", "blocking": [], "lines": {}}

    steps = Steps()
    replies = drive(w, run, inline_ensure(w, ws, steps), default_agents())
    assert replies[-1]["reason"] == "The bib step did not complete and was not run a second time."
    assert steps.calls == ["verify", "merge", "bib"]


def test_a_bib_step_stopped_near_the_calls_end_yields_and_continues(review):
    """The bib step left a domain pending (it reached ``until``): the
    worker ends the call without a block or a stall, and the next call
    builds the rest."""
    w, ws, run = review

    class Steps(FakeSteps):
        first = True

        def _bib(self, ctx, a):
            if self.first:
                self.first = False
                ctx.store.write_record("bib", inputs={}, outputs={}, result={
                    "step_status": "ok", "blocking": [], "recorded": [], "pending": [1, 2]})
                return {"status": "ok", "blocking": [], "lines": {}}
            return super()._bib(ctx, a)

    steps = Steps()
    ensure = inline_ensure(w, ws, steps)
    agents = default_agents()
    settled = 0
    for _ in range(4):                                # plan, find, annotate, describe
        nxt(w, run, settled, ensure)
        settled = play(w, agents)
    r = nxt(w, run, settled, ensure, timeout=5.0)
    assert r["action"] == "wait" and r["phase"] == "Research"
    assert [e["why"] for e in journal(w) if e["event"] == "yield"] == ["until"]
    r = nxt(w, run, settled, ensure, timeout=5.0)     # bib finishes; PL-66: Evidence is named
    assert r["action"] == "wait" and r["phase"] == "Evidence"
    assert "done" not in state(w) and not state(w).get("verify_stalls")
    r = nxt(w, run, settled, ensure, timeout=5.0)
    assert r["action"] == "agents" and r["phase"] == "Outline"
    assert steps.calls[:7] == ["verify", "merge", "bib", "bib", "links", "gaps", "barrier"]


def test_new_domain_bibs_reset_the_build_flag(review):
    """A review started before the switch and continued after Build: its
    build flag is set, Research runs again, and the new bibs are built."""
    w, ws, run = review
    steps = FakeSteps()
    ensure = inline_ensure(w, ws, steps)
    agents = default_agents()
    settled = 0
    for _ in range(4):                                # plan, find, annotate, describe
        nxt(w, run, settled, ensure)
        settled = play(w, agents)
    with ps.Store(w).state_lock():
        s = state(w)
        s.setdefault("flags", {})["build_done"] = True
        ps.Store(w).save_state(s)
    replies = drive(w, run, ensure, agents, FakePublish())
    assert replies[-1]["status"] == "published"
    assert "build" in steps.calls


def test_the_bib_step_gets_the_calls_until(review, monkeypatch):
    w, ws, run = review
    seen = {}

    def fake_bib(ctx, n, **kw):
        seen.update(kw, n=n)
        return {"status": "ok", "blocking": [], "lines": {}}

    monkeypatch.setattr(pl.pipeline_steps, "step_bib", fake_bib)
    pl.default_steps()["bib"](fake_ctx(w, ws), {"n_domains": 2, "until": 123.0})
    assert seen["n"] == 2 and seen["until"] == 123.0 and callable(seen["current"])
    assert pl.STEP_FLOOR["bib"] == 120.0 and pl.step_floor("bib", 480.0) == 120.0


# ------------------------------------- PL-66: a shown phase is named before it runs


def _phase_yields(w):
    return [e for e in journal(w) if e["event"] == "yield" and e.get("why") == "phase"]


def test_entering_evidence_ends_the_call_with_its_phase(review):
    """The worker that reaches the first Evidence step ends the call before it
    runs, with the phase already stored: the wait reply names Evidence, so the
    script shows it before the step-runner call that runs the stretch."""
    w, ws, run = review
    steps = FakeSteps()
    ensure = inline_ensure(w, ws, steps)
    agents = default_agents()
    r, settled = _research_settled(review, ensure, agents)
    r = nxt(w, run, settled, ensure, timeout=60.0)
    assert r["action"] == "wait" and r["phase"] == "Evidence"
    assert steps.calls == ["verify", "merge", "bib", "links"]   # nothing of Evidence ran
    s = state(w)
    assert s["phase"] == "Evidence" and s["worker_active"] is False
    assert s["yielded_at"] == s["call_ends_at"] and "yield_streak" not in s
    assert s.get("worker_restarts", 0) == 0
    [e] = _phase_yields(w)
    assert e["phase"] == "Evidence"
    # the next call runs the stretch with its whole wait ahead
    r = nxt(w, run, r["id"], ensure, timeout=60.0)
    assert "gaps" in steps.calls and "barrier" in steps.calls
    assert r["action"] == "agents" and r["phase"] == "Outline"
    assert len(_phase_yields(w)) == 1


def test_one_yield_per_shown_phase_transition(review):
    """A whole fake review: the phase yields are exactly the shown phases a
    worker enters through a `run` decision, Evidence and Check."""
    w, ws, run = review
    ensure = inline_ensure(w, ws, FakeSteps())
    replies = drive(w, run, ensure, default_agents(), FakePublish())
    assert replies[-1]["status"] == "published"
    published = ws / "reviews" / NAME / PIPE / "journal.jsonl"
    lines = [json.loads(x) for x in published.read_text(encoding="utf-8").splitlines() if x]
    phase_yields = [e for e in lines if e["event"] == "yield" and e.get("why") == "phase"]
    assert [e["phase"] for e in phase_yields] == ["Evidence", "Check"]
    waits = [(r.get("phase")) for r in replies if r["action"] == "wait"]
    assert waits[:2] == ["Evidence", "Check"]


def test_resumed_call_in_the_same_phase_does_not_yield(review, monkeypatch):
    """Once the phase is stored, later calls of the same phase (a call the
    floor cut short, a restart) run on: one phase yield in all."""
    monkeypatch.setenv("PHILLIT_CALL_BOUND", "1")
    w, ws, run = review
    steps = FakeSteps()
    ensure = inline_ensure(w, ws, steps)
    agents = default_agents()
    r, settled = _research_settled(review, ensure, agents)
    r = nxt(w, run, settled, ensure, timeout=1000.0)       # the phase yield
    assert r["action"] == "wait" and r["phase"] == "Evidence"
    r = nxt(w, run, r["id"], ensure, timeout=300.0)        # gaps; the barrier floors
    assert r["action"] == "wait" and "gaps" in steps.calls and "barrier" not in steps.calls
    r = nxt(w, run, r["id"], ensure, timeout=1000.0)       # resumed in Evidence
    assert r["action"] == "agents" and r["phase"] == "Outline" and "barrier" in steps.calls
    assert len(_phase_yields(w)) == 1


def test_near_deadline_transition_yields_once_not_twice(review, monkeypatch):
    """With the call-bound floor in force and a call too short for the first
    Evidence step, the one call yields once, for the phase; the step floor's
    yield (and its streak) belongs to the next call."""
    monkeypatch.setenv("PHILLIT_CALL_BOUND", "1")
    w, ws, run = review
    steps = FakeSteps()
    ensure = inline_ensure(w, ws, steps)
    agents = default_agents()
    r, settled = _research_settled(review, ensure, agents)
    r = nxt(w, run, settled, ensure, timeout=300.0)       # bib fits, gaps starts Evidence
    assert r["action"] == "wait" and r["phase"] == "Evidence"
    yields = [e for e in journal(w) if e["event"] == "yield"]
    assert [e.get("why") for e in yields] == ["phase"]
    assert "yield_streak" not in state(w) and "gaps" not in steps.calls
    r = nxt(w, run, r["id"], ensure, timeout=300.0)       # gaps fits; the barrier floors
    assert r["action"] == "wait" and "gaps" in steps.calls and "barrier" not in steps.calls
    yields = [e for e in journal(w) if e["event"] == "yield"]
    assert [e.get("why") for e in yields] == ["phase", None]
    assert state(w)["yield_streak"] == {"barrier": 1}


def test_untimed_worker_does_not_yield(review):
    """A worker whose call has no end time (only tests start one) runs on
    through a phase change."""
    w, ws, run = review
    steps = FakeSteps()
    ensure = inline_ensure(w, ws, steps)
    agents = default_agents()
    r, settled = _research_settled(review, ensure, agents)
    store = ps.Store(w)
    with store.state_lock():
        s = state(w)
        s.pop("call_ends_at", None)
        s["action"]["settled"] = True            # what `next` records for its caller
        store.save_state(s)
    pl.run_worker(fake_ctx(w, ws), run, steps=steps.table())
    assert "gaps" in steps.calls and "barrier" in steps.calls
    assert not _phase_yields(w)
    assert state(w)["phase"] == "Outline"


def test_shown_phases_equal_the_script_titles():
    """The worker's shown phases are the script's PHASE_TITLES, in order."""
    text = (Path(pl.__file__).parent.parent.parent.parent / "workflows"
            / "review-pipeline.js").read_text(encoding="utf-8")
    import re  # noqa: PLC0415
    listed = re.search(r"const PHASE_TITLES = \[([^\]]*)\]", text).group(1)
    assert tuple(re.findall(r"'([^']+)'", listed)) == pl.SHOWN_PHASES
    assert set(pl.SHOWN_PHASES) <= set(pl.PHASES)
