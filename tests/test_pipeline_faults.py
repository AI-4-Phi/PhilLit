"""Whole-review fault tests for the pipeline (plan task 8c, R4, R5, R11).

Each test runs a review from an empty folder to its end state through
``cmd_next`` with the harness's fake agents and the in-process worker. The
deterministic steps are the REAL ones (``pipeline.default_steps``: real
parsers, records, ``evaluate_blocking``, staleness, Deliver and the real
``publish_ready`` gate); only the subprocesses are replaced, by
``ScriptSim``, which answers with captured fixture output and does to the
folder what each script does. ``workdir.py publish`` is a local-mode
stand-in (``RealPublish``) except in the genuine-publish test, which runs the
real one in place.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from pipeline_harness import (  # noqa: E402
    NAME, PIPE, SCRIPTS, TOPIC, RealPublish, RealSteps, ScriptSim, answer, assembler,
    default_agents, fin, fixture, inline_ensure, journal, pb, pl, planner, play, ps, real_ctx,
    st, state, writer,
)
import pipeline_summary as sm  # noqa: E402


@pytest.fixture(autouse=True)
def no_tools(monkeypatch):
    """No pandoc, no lualatex: Render records what it did not build."""
    monkeypatch.setattr(st.shutil, "which", lambda name: None)


class Review:
    """A local-mode review (W outside the workspace) run by the real steps."""

    def __init__(self, root: Path, label: str = "a"):
        self.ws = root / label / "ws"
        self.ws.mkdir(parents=True)
        self.w = root / label / "local" / NAME
        self.w.mkdir(parents=True)
        self.run = pl.init_run(self.w, self.ws, NAME, topic=TOPIC)
        self.sim = ScriptSim(self.w)
        self.steps = RealSteps()
        self.publish = RealPublish()
        self.ensure = inline_ensure(self.w, self.ws, self.steps,
                                    ctx_factory=lambda: real_ctx(self.w, self.ws, self.sim))

    @property
    def dest(self) -> Path:
        return self.ws / "reviews" / NAME

    def next(self, settled, run=None):
        return pl.cmd_next(self.w, run or self.run, settled, ensure=self.ensure,
                           publish=self.publish, timeout=2.0, poll=0.01)

    def drive(self, agents, run=None, turns=40):
        replies, settled = [], 0
        for _ in range(turns):
            r = self.next(settled, run)
            replies.append(r)
            if r["action"] == "agents":
                settled = play(self.w, agents)
            elif r["action"] in ("done", "superseded"):
                return replies
        raise AssertionError(f"no end after {turns} turns: {replies[-3:]}")

    def restart(self):
        self.run = pl.init_run(self.w, self.ws, NAME)
        return self.run

    def summary(self, published=False) -> str:
        folder = self.dest if published else self.w
        return (folder / fin.RUN_SUMMARY_PATH).read_text(encoding="utf-8")


def labels(replies):
    return [a["label"] for r in replies for a in r.get("agents", [])]


def fix_rounds(replies):
    return [x for x in labels(replies) if x.startswith("Fix round")]


def edit_review(w: Path, line: str) -> None:
    """Add a line to the review's prose, before its References section."""
    p = w / f"literature-review-{NAME}.md"
    head, sep, tail = p.read_text(encoding="utf-8").partition("\n## References\n")
    p.write_text(f"{head.rstrip()}\n\n{line}\n{sep}{tail}", encoding="utf-8")


def fixing_assembler(marker="FIXED", fixed=()):
    def agent(w, unit, attempt):
        edit_review(w, marker)
        assembler(w, unit, attempt, fixed=list(fixed))
    return agent


def marked(marker, when_marked, otherwise):
    return lambda text: when_marked(text) if marker in text else otherwise(text)


def assert_not_published(r: Review):
    assert r.publish.runs == 0
    assert not r.dest.exists()
    assert fin.read_outcome(r.ws, NAME) is None


def assert_published_once(r: Review):
    assert r.publish.runs == 1
    assert r.dest.is_dir() and not r.w.exists()
    assert fin.read_outcome(r.ws, NAME)["status"] == "published"
    assert r.sim.count("split_delivery.py") == 1


# ------------------------------------------------------------ 1. quotes FAIL


def test_a_quotation_fail_never_fixed_blocks_after_two_rounds(tmp_path):
    r = Review(tmp_path)
    r.sim.quotes = answer("quotes_fail", 1)
    replies = r.drive(default_agents())
    assert fix_rounds(replies) == ["Fix round 1", "Fix round 2"]
    done = replies[-1]
    assert done["action"] == "done" and done["status"] == "blocked"
    assert "unchanged by 2 fix rounds" in done["reason"]
    assert_not_published(r)
    assert r.sim.count("split_delivery.py") == 0
    md = r.summary()
    planted = [x for x in fixture("quotes_fail")[0].splitlines() if x.startswith("FAIL ")]
    assert len(planted) == 2
    for line in planted:
        assert line in md
    assert done["reason"] in md

    # the user corrects the quotation by hand; a new start re-checks the
    # changed text and publishes without another fix round
    r.sim.quotes = marked("CORRECTED", answer("quotes_clean"), answer("quotes_fail", 1))
    edit_review(r.w, "CORRECTED")
    replies = r.drive(default_agents(), run=r.restart())
    assert fix_rounds(replies) == []
    assert replies[-1]["status"] == "published"
    assert_published_once(r)


# --------------------------------------------------------- 2. lint citation


def test_a_lint_citation_error_never_fixed_blocks(tmp_path):
    r = Review(tmp_path)
    r.sim.lint = answer("lint_citation_error", 1)
    replies = r.drive(default_agents())
    assert replies[-1]["status"] == "blocked"
    assert fix_rounds(replies) == ["Fix round 1", "Fix round 2"]
    assert_not_published(r)
    planted = fixture("lint_citation_error")[0].strip()
    assert planted.startswith("ERROR citation: ") and planted in r.summary()


def test_a_lint_citation_error_fixed_in_round_one_publishes(tmp_path):
    r = Review(tmp_path)
    planted = fixture("lint_citation_error")[0].strip()
    r.sim.lint = marked("FIXED", lambda t: (0, "", ""), answer("lint_citation_error", 1))
    replies = r.drive(default_agents(assemble=fixing_assembler(fixed=[planted])))
    assert fix_rounds(replies) == ["Fix round 1"]
    assert replies[-1]["status"] == "published"
    assert_published_once(r)
    s = json.loads((r.dest / PIPE / "state.json").read_text(encoding="utf-8"))
    assert s["blocking_history"] == [[planted], []]
    assert "FIXED" in (r.dest / f"literature-review-{NAME}.md").read_text(encoding="utf-8")


# ------------------------------------------------------ 3. skipped citation


def test_a_skipped_citation_check_blocks_as_a_checker_crash(tmp_path):
    r = Review(tmp_path)
    r.sim.lint = answer("lint_skipped_no_references", 0)
    replies = r.drive(default_agents())
    done = replies[-1]
    assert done["status"] == "blocked" and "checker crashed" in done["reason"]
    assert fix_rounds(replies) == []                   # a crash is not the assembler's
    assert_not_published(r)
    planted = fixture("lint_skipped_no_references")[0].strip()
    assert planted.startswith("citation-check: ") and planted in r.summary()
    assert ps.Store(r.w).read_record("check")["result"]["step_status"] == "crashed"

    # the cause is gone (the checker works again): a new start re-runs the
    # check, since a crashed check record is dropped on start
    r.sim.lint = lambda text: (0, "", "")
    replies = r.drive(default_agents(), run=r.restart())
    assert replies[-1]["status"] == "published"
    assert_published_once(r)


# -------------------------------------------------- 4. edits after the check


def test_an_edit_after_the_clean_check_runs_the_check_again(tmp_path):
    r = Review(tmp_path)
    edited = []

    def check(real, ctx, a):
        res = real(ctx, a)
        if res["status"] == "ok" and a["round"] >= 1 and not edited:
            edit_review(ctx.workdir, "A LATE EDIT.")    # e.g. a late agent write
            edited.append(1)
        return res

    r.steps.wrap["check"] = check
    replies = r.drive(default_agents())
    assert edited and replies[-1]["status"] == "published"
    assert r.steps.calls.count("check") == 3            # S0, round 1, and again
    assert r.steps.calls.count("refs") == 3
    assert_published_once(r)
    published = (r.dest / f"literature-review-{NAME}.md").read_text(encoding="utf-8")
    assert "A LATE EDIT." in published


def test_an_edit_after_deliver_makes_publish_refuse(tmp_path):
    r = Review(tmp_path)

    def summary(real, ctx, a):
        res = real(ctx, a)
        edit_review(ctx.workdir, "AN EDIT AFTER DELIVER.")
        return res

    r.steps.wrap["summary"] = summary
    replies = r.drive(default_agents())
    done = replies[-1]
    assert done["status"] == "blocked" and done["reason"].startswith("Publish refused: ")
    planted = f"literature-review-{NAME}.md differs from the text the clean check read"
    assert planted in done["reason"]
    assert r.publish.calls == 1
    assert_not_published(r)
    assert planted in r.summary()
    assert ps.Store(r.w).read_record("summary")["result"]["outcome"] == "blocked"
    # a new start meets the same refusal, so nothing promises it continues (PL-60)
    assert ps.Store(r.w).load_state()["done"]["continuable"] is False
    assert sm.DEAD_END_SENTENCE in r.summary() and sm.CONTINUE_SENTENCE not in r.summary()

    # Deliver has moved the files, so nothing re-checks the text: a new start
    # refuses again and still publishes nothing
    replies = r.drive(default_agents(), run=r.restart())
    assert replies[-1]["status"] == "blocked" and planted in replies[-1]["reason"]
    assert_not_published(r)
    assert ps.Store(r.w).load_state()["done"]["continuable"] is False
    assert sm.DEAD_END_SENTENCE in r.summary() and sm.CONTINUE_SENTENCE not in r.summary()


# ------------------------------------------------------- 5., 6. writer units


def test_a_section_without_a_report_is_reissued_once_then_blocks(tmp_path):
    r = Review(tmp_path)

    def write(w, unit, attempt):
        writer(w, unit, attempt)
        if unit == "write-1":                           # killed before its report
            (w / PIPE / "reports" / "write-1.json").unlink()

    replies = r.drive(default_agents(write=write))
    writes = [x for x in labels(replies) if x.startswith("Write section")]
    assert writes == ["Write section 1: Section 1: Theme 1",
                      "Write section 2: Section 2: Theme 2",
                      "Write section 1: Section 1: Theme 1"]
    done = replies[-1]
    assert done["status"] == "blocked"
    assert done["reason"] == "The write-1 agent gave no valid report after 2 attempts."
    assert_not_published(r)
    assert done["reason"] in r.summary()
    rejected = [(e["attempt"], e["reason"]) for e in journal(r.w) if e["event"] == "unit_rejected"]
    assert rejected == [("write-1-1", "no report file"), ("write-1-2", "no report file")]
    # the first attempt's plausible section was set aside before the retry
    assert (r.w / PIPE / "stale" / "write-1-2" / "synthesis-section-1.md").is_file()
    assert r.steps.calls == ["verify", "merge", "bib", "links", "gaps", "barrier", "overrides"]


def test_a_writer_without_support_lines_is_reissued_with_the_note_then_blocks(tmp_path):
    r = Review(tmp_path)

    def write(w, unit, attempt):
        writer(w, unit, attempt, support=unit != "write-2")

    replies = r.drive(default_agents(write=write))
    assert [x for x in labels(replies) if x.startswith("Write")][-1] == \
        "Write section 2: Section 2: Theme 2"
    brief = (r.w / "intermediate_files" / "briefs" / "write-2.md").read_text(encoding="utf-8")
    assert pb.SUPPORT_LINES_NOTE in brief
    done = replies[-1]
    assert done["status"] == "blocked" and "write-2" in done["reason"]
    assert_not_published(r)
    md = r.summary()
    assert done["reason"] in md
    reasons = {e["reason"] for e in journal(r.w) if e["event"] == "unit_rejected"}
    assert reasons == {"the section cites works but the report lists no support line"}


# --------------------------------------------------------------- 7., 8. kills


SKIP = ("intermediate_files/pipeline", "intermediate_files/briefs")
VOLATILE = ("intermediate_files/task-progress.md", fin.RUN_SUMMARY_PATH,
            fin.RUN_REPORT_PATH)


def tree(root: Path) -> list[str]:
    out = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if any(rel == s or rel.startswith(s + "/") for s in SKIP):
            continue
        out.append(rel + "/" if p.is_dir() else rel)
    return out


def contents(root: Path) -> dict[str, bytes]:
    return {rel: (root / rel).read_bytes() for rel in tree(root)
            if not rel.endswith("/") and rel not in VOLATILE}


@pytest.fixture
def reference(tmp_path):
    """An uninterrupted run of the same review."""
    ref = Review(tmp_path, "reference")
    assert ref.drive(default_agents())[-1]["status"] == "published"
    return ref


def assert_same_delivery(r: Review, ref: Review):
    assert tree(r.dest) == tree(ref.dest)
    assert contents(r.dest) == contents(ref.dest)
    assert not (r.dest / "task-progress.md").exists()


def test_a_worker_killed_during_the_cleanup_delivers_once(tmp_path, reference, monkeypatch):
    r = Review(tmp_path)
    real_move, moves = st._move, []

    def dying_move(src, dst):
        moves.append(src)
        if len(moves) == 3:
            raise SystemExit("killed")                  # half-way through the moves
        real_move(src, dst)

    monkeypatch.setattr(st, "_move", dying_move)
    with pytest.raises(SystemExit):
        r.drive(default_agents())
    monkeypatch.setattr(st, "_move", real_move)
    s = state(r.w)
    assert s["flags"].get("split_done") and not s["flags"].get("cleanup_done")
    assert (r.w / "intermediate_files" / "lit-review-plan.md").is_file()   # moved before the kill
    assert (r.w / "synthesis-section-1.md").is_file()                      # not yet moved

    replies = r.drive(default_agents(), run=r.restart())
    assert replies[-1]["status"] == "published"
    assert_published_once(r)
    assert r.steps.calls.count("cleanup") == 2 and r.steps.calls.count("split") == 1
    assert_same_delivery(r, reference)


def test_a_worker_killed_before_the_build_record_runs_build_again(tmp_path, reference,
                                                                    monkeypatch):
    r = Review(tmp_path)
    real_write = ps.Store.write_record
    killed = []

    def dying_write(self, unit, **kw):
        if unit == "build" and not killed:
            killed.append(1)
            raise SystemExit("killed")                  # dedupe has finished
        return real_write(self, unit, **kw)

    monkeypatch.setattr(ps.Store, "write_record", dying_write)
    with pytest.raises(SystemExit):
        r.drive(default_agents())
    assert killed and r.sim.count("dedupe_bib.py") == 1
    assert ps.Store(r.w).read_record("build") is None
    assert not state(r.w)["flags"].get("build_done")
    assert (r.w / f"literature-{NAME}.bib").is_file()   # dedupe's output is on disk

    replies = r.drive(default_agents(), run=r.restart())
    assert replies[-1]["status"] == "published"
    assert r.sim.count("assemble_review.py") == 2 and r.sim.count("dedupe_bib.py") == 2
    assert_published_once(r)
    assert_same_delivery(r, reference)


def test_a_worker_killed_after_the_split_before_its_flag_delivers_once(tmp_path):
    """The split has rewritten the bib (the track record differs from the
    merged bib) but its flag was never saved. Deliver has started: a fresh
    start must not re-check the track record as if it were the merged bib,
    but resume the split."""
    ref = Review(tmp_path, "reference")
    ref.sim.track_suffix = b"% track record\n"
    assert ref.drive(default_agents())[-1]["status"] == "published"

    r = Review(tmp_path)
    r.sim.track_suffix = b"% track record\n"

    def split(real, ctx, a):
        res = real(ctx, a)
        assert res["status"] == "ok"
        raise SystemExit("killed")                       # before the flag is saved

    r.steps.wrap["split"] = split
    with pytest.raises(SystemExit):
        r.drive(default_agents())
    assert not state(r.w)["flags"].get("split_done")
    assert (r.w / f"literature-{NAME}.bib").read_bytes().endswith(b"% track record\n")
    del r.steps.wrap["split"]
    checks = r.steps.calls.count("check")

    replies = r.drive(default_agents(), run=r.restart())
    assert replies[-1]["status"] == "published", replies[-1]
    assert r.steps.calls.count("check") == checks            # nothing re-checked
    assert r.publish.runs == 1 and fin.read_outcome(r.ws, NAME)["status"] == "published"
    # the first split, then the recovery: "already split", restore, split again
    assert r.sim.count("split_delivery.py") == 3
    assert_same_delivery(r, ref)


def test_an_intent_that_no_longer_verifies_before_the_split_falls_back_to_check(tmp_path):
    """Killed after the intent was written, before the split ran; then the
    review was edited. Nothing was split, so the intent is dropped and the
    check runs again on the edited text."""
    r = Review(tmp_path)

    def split(real, ctx, a):
        st.write_intent(ctx, ctx.store.read_record("check"))
        raise SystemExit("killed")

    r.steps.wrap["split"] = split
    with pytest.raises(SystemExit):
        r.drive(default_agents())
    del r.steps.wrap["split"]
    edit_review(r.w, "AN EDIT BEFORE THE SPLIT.")
    checks = r.steps.calls.count("check")
    replies = r.drive(default_agents(), run=r.restart())
    assert replies[-1]["status"] == "published", replies[-1]
    assert r.steps.calls.count("check") == checks + 1
    assert any(e["event"] == "intent_dropped" for e in journal(r.w if r.w.exists() else r.dest))
    assert "AN EDIT BEFORE THE SPLIT." in (r.dest / f"literature-review-{NAME}.md").read_text(
        encoding="utf-8")


def test_an_intent_that_no_longer_verifies_after_the_split_began_blocks(tmp_path):
    r = Review(tmp_path)

    def split(real, ctx, a):
        real(ctx, a)
        raise SystemExit("killed")

    r.steps.wrap["split"] = split
    with pytest.raises(SystemExit):
        r.drive(default_agents())
    del r.steps.wrap["split"]
    edit_review(r.w, "AN EDIT AFTER THE SPLIT.")
    replies = r.drive(default_agents(), run=r.restart())
    done = replies[-1]
    assert done["status"] == "blocked" and "Deliver had begun the split" in done["reason"]
    assert_not_published(r)


# --------------------------------------------------------- 9. fabricated done


def test_a_fabricated_done_is_not_a_publish(tmp_path):
    r = Review(tmp_path)
    agents = default_agents()
    reply, settled = None, 0
    for _ in range(7):    # Plan, Find, Annotate, Describe, (Evidence named), Outline, Write
        reply = r.next(settled)
        if reply["action"] == "agents":
            settled = play(r.w, agents)
    assert reply["phase"] == "Write"
    # the workflow script now returns {"action": "done", "status": "published"}
    # without Python having said so: the outcome reads the disk instead
    out = pl.cmd_outcome(NAME, r.ws)
    assert out["status"] == "waiting" and out["status"] != "published"
    assert_not_published(r)
    # and once nothing has asked for a while, it is stopped, with a summary
    with ps.Store(r.w).state_lock():
        s = state(r.w)
        s["last_next_at"] = "2020-01-01T00:00:00.000000Z"
        ps.Store(r.w).save_state(s)
    out = pl.cmd_outcome(NAME, r.ws)
    assert out["status"] == "stopped"
    assert Path(out["summary_path"]).read_text(encoding="utf-8").startswith(
        f"# Run summary: {NAME}\n\nStopped: ")
    assert_not_published(r)


def test_a_genuine_publish_reads_published(tmp_path, monkeypatch):
    """The real gate and the real workdir.py publish, in place."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PHILLIT_WORKDIR", "inplace")
    ws = tmp_path / "ws"
    ws.mkdir()
    proc = subprocess.run([sys.executable, str(SCRIPTS / "workdir.py"), "init", NAME],
                          cwd=str(ws), env=dict(os.environ), capture_output=True, text=True,
                          timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    w = Path(json.loads(proc.stdout)["workdir"])
    assert w.resolve() == (ws / "reviews" / NAME).resolve()
    (w / "task-progress.md").write_text("# Progress\n", encoding="utf-8")   # the skill's write
    run = pl.init_run(w, ws, NAME, topic=TOPIC)
    sim = ScriptSim(w)
    ensure = inline_ensure(w, ws, RealSteps(), ctx_factory=lambda: real_ctx(w, ws, sim))
    replies, settled = [], 0
    for _ in range(40):
        reply = pl.cmd_next(w, run, settled, ensure=ensure, timeout=2.0, poll=0.01)
        replies.append(reply)
        if reply["action"] == "agents":
            settled = play(w, default_agents())
        elif reply["action"] == "done":
            break
    assert replies[-1]["status"] == "published", replies[-1]
    out = pl.cmd_outcome(NAME, ws)
    assert out["status"] == "published"
    assert out["summary_path"] == (w / fin.RUN_SUMMARY_PATH).resolve().as_posix()
    assert (w / "intermediate_files" / ".completed-review").is_file()
    assert out["publish"]["state"] == "published"


# ------------------------------------------------- 10. a superseded agent


def test_a_late_report_of_a_superseded_run_is_not_accepted(tmp_path):
    r = Review(tmp_path)
    old_run = r.run
    r1 = r.next(0)
    assert r1["phase"] == "Plan" and state(r.w)["action"]["attempts"] == {"plan": "plan-1"}
    new_run = r.restart()                             # the planner of plan-1 is still out
    r2 = r.next(0, new_run)
    assert r2["phase"] == "Plan" and state(r.w)["action"]["attempts"] == {"plan": "plan-2"}
    # the old agent finishes late: a schema-valid report with its own attempt id
    planner(r.w, "plan-1")
    r3 = r.next(r2["id"], new_run)
    assert r3["phase"] == "Plan" and state(r.w)["action"]["attempts"] == {"plan": "plan-3"}
    rejected = [e for e in journal(r.w) if e["event"] == "unit_rejected"]
    assert rejected[-1]["attempt"] == "plan-2" and "plan-1" in rejected[-1]["reason"]
    assert ps.Store(r.w).read_record("plan") is None
    assert r.next(r1["id"], old_run) == {"action": "superseded"}
    # the current attempt's agent does its work and the review goes on
    play(r.w, default_agents())
    replies = r.drive(default_agents(), run=new_run)
    assert replies[-1]["status"] == "published"
    assert_published_once(r)


# ------------------------------------------------------ 11. a year conflict


def year_finding(w: Path) -> str:
    data = json.loads((w / st.FINDINGS_PATH).read_text(encoding="utf-8"))
    found = [f["finding"] for f in data["blocking"] if f["source"] == "year"]
    assert len(found) == 1
    return found[0]


@pytest.mark.parametrize("how", ["left", "fixed"])
def test_a_year_conflict_blocks_until_the_assembler_ends_it(tmp_path, how):
    r = Review(tmp_path)
    r.sim.dedupe_answer = fixture("dedupe_year_conflict")
    planted = next(x.strip() for x in fixture("dedupe_year_conflict")[1].splitlines()
                   if "year conflict" in x)

    def assemble(w, unit, attempt):
        finding = year_finding(w)
        assert finding == planted
        if unit == "assemble-1":                         # round 1 says nothing about it
            assembler(w, unit, attempt)
        elif how == "left":
            assembler(w, unit, attempt, left=[{"finding": finding,
                                               "reason": "2019 is the issue year"}])
        else:
            assembler(w, unit, attempt, fixed=[finding])

    replies = r.drive(default_agents(assemble=assemble))
    assert fix_rounds(replies) == ["Fix round 1", "Fix round 2"]
    assert replies[-1]["status"] == "published"
    assert_published_once(r)
    md = r.summary(published=True)
    assert planted in md
    ended = ("Ended: left in fix round 2, with the reason" if how == "left"
             else "Ended: fixed in fix round 2.")
    assert ended in md
    assert r.sim.count("verify_paper.py") == 1


def test_a_year_conflict_nobody_ends_blocks(tmp_path):
    r = Review(tmp_path)
    r.sim.dedupe_answer = fixture("dedupe_year_conflict")
    replies = r.drive(default_agents())
    assert fix_rounds(replies) == ["Fix round 1", "Fix round 2"]
    assert replies[-1]["status"] == "blocked"
    assert_not_published(r)
    planted = next(x.strip() for x in fixture("dedupe_year_conflict")[1].splitlines()
                   if "year conflict" in x)
    md = r.summary()
    assert planted in md and "Ended: still blocking." in md
