"""Unit tests for the agent units of pipeline.py: issue_units, complete_unit,
gather_facts and init_run, on review folders built in tmp."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from pipeline_harness import (  # noqa: E402
    NAME, PIPE, FakeSteps, assembler, default_agents, fake_ctx, fin, journal, pb, pl, planner,
    ps, report, researcher, state, synthesis_planner, write, writer,
)

FORBIDDEN = ("phillit:", "phillit-run", "PHILLIT_ROOT", "hooks.json",
             "fast_gate", "SessionStart", ".claude-plugin")


@pytest.fixture
def rv(tmp_path):
    ws = tmp_path / "ws"
    w = ws / "reviews" / NAME
    w.mkdir(parents=True)
    run = pl.init_run(w, ws, NAME, topic="Cognitive autonomy and AI", target_length="4000 words")
    return w, ws, run, fake_ctx(w, ws)


def issue(ctx, units, phase="Research", notes=()):
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        action = pl.issue_units(ctx, s, pl.Decision(kind="agents", phase=phase, units=tuple(units),
                                                    notes=tuple(notes)))
        s["action"] = action
        ctx.store.save_state(s)
    return action


def rejections(w):
    return [(e["unit"], e["reason"]) for e in journal(w) if e["event"] == "unit_rejected"]


def planned(ctx, domains=2):
    a = issue(ctx, ["plan"], "Plan")
    planner(ctx.workdir, a["attempts"]["plan"], domains=domains)
    assert pl.complete_unit(ctx, "plan", a["attempts"]["plan"])


def outlined(ctx):
    a = issue(ctx, ["outline"], "Outline")
    synthesis_planner(ctx.workdir, a["attempts"]["outline"])
    assert pl.complete_unit(ctx, "outline", a["attempts"]["outline"])


# ---------------------------------------------------------------- the table


def test_unit_spec_names():
    assert pl.unit_spec("plan")[1] is None
    assert pl.unit_spec("research-3") == (pl.UNITS["research"], 3)
    assert pl.unit_spec("assemble-2")[0].agent == "review-assembler"
    for bad in ("plan-1", "research", "write-x", "critic-1", "outline-2"):
        with pytest.raises(ValueError):
            pl.unit_spec(bad)


def test_agents_named_without_a_plugin_prefix():
    assert {s.agent for s in pl.UNITS.values()} == {
        "literature-review-planner", "domain-literature-researcher", "synthesis-planner",
        "synthesis-writer", "review-assembler"}


def test_pipeline_has_no_forbidden_literal():
    text = Path(pl.__file__).read_text(encoding="utf-8")
    assert not [f for f in FORBIDDEN if f in text]


# ------------------------------------------------------------ issue_units


def test_issue_writes_briefs_with_the_attempt_and_fills_every_field(rv):
    w, ws, run, ctx = rv
    a = issue(ctx, ["plan"], "Plan")
    assert a["id"] == 1 and a["attempts"] == {"plan": "plan-1"} and a["settled"] is False
    brief = (w / "intermediate_files" / "briefs" / "plan.md").read_text(encoding="utf-8")
    assert '"attempt": "plan-1"' in brief and "Cognitive autonomy and AI" in brief
    assert "Anchor PDFs, for scoping only: none" in brief
    planner(w, "plan-1", domains=3)
    assert pl.complete_unit(ctx, "plan", "plan-1")
    a = issue(ctx, ["research-1", "research-2", "research-3"])
    assert a["id"] == 2
    brief = (w / "intermediate_files" / "briefs" / "research-2.md").read_text(encoding="utf-8")
    assert "Domain 2: Topic 2" in brief and "Focus: Focus 2" in brief and "- Question 2?" in brief
    assert "Domain 1: Topic 1. Focus: Focus 1" in brief and "Domain 3: Topic 3" in brief
    assert "Domain 2: Topic 2. Focus" not in brief
    out = (w / "literature-domain-2.bib").resolve().as_posix()
    assert f"Write output to: `{out}`" in brief
    assert a["agents"][1]["prompt"].endswith(f"Write output to: `{out}`")


def test_outline_brief_carries_target_length_bibs_and_overrides(rv):
    w, ws, run, ctx = rv
    planned(ctx)
    write(w / "tier-overrides.md", 'Tier override (user request): k1 (EVIDENCE-NONE)\n')
    issue(ctx, ["outline"], "Outline")
    brief = (w / "intermediate_files" / "briefs" / "outline.md").read_text(encoding="utf-8")
    assert "Target length: 4000 words" in brief
    assert "literature-domain-1.bib, literature-domain-2.bib" in brief
    assert "Tier override (user request): k1 (EVIDENCE-NONE)" in brief


def test_writer_bibs_include_the_bib_that_holds_an_override_key(rv):
    w, ws, run, ctx = rv
    planned(ctx)
    for n in (1, 2):
        researcher(w, f"research-{n}", "x")
    write(w / "tier-overrides.md",
          'Tier override (user request): author2x3_2020, author2x32020 (no tier)\n')
    outlined(ctx)                       # section 1 lists only domain 1
    issue(ctx, ["write-1"], "Write")
    brief = (w / "intermediate_files" / "briefs" / "write-1.md").read_text(encoding="utf-8")
    assert "Bibliography files to read: literature-domain-1.bib, literature-domain-2.bib" in brief
    assert "Section heading, to be copied exactly: `## Section 1: Theme 1`" in brief
    assert "Tier override (user request): author2x3_2020" in brief


def test_retry_note_and_fresh_attempt_id_on_reissue(rv):
    w, ws, run, ctx = rv
    issue(ctx, ["plan"], "Plan")
    a2 = issue(ctx, ["plan"], "Plan", notes=[("plan", "retry")])
    assert a2["attempts"] == {"plan": "plan-2"} and a2["id"] == 2
    brief = (w / "intermediate_files" / "briefs" / "plan.md").read_text(encoding="utf-8")
    assert pb.RETRY_NOTE in brief and '"attempt": "plan-2"' in brief
    s = state(w)
    assert s["attempts"]["plan"] == 2 and s["issued"]["plan"] == 2


def test_stale_owned_files_are_moved_aside_before_reissue(rv):
    w, ws, run, ctx = rv
    planned(ctx)
    a = issue(ctx, ["research-1"])
    researcher(w, "research-1", a["attempts"]["research-1"])
    write(w / "literature-domain-2.bib", "other domain\n")
    a2 = issue(ctx, ["research-1"], notes=[("research-1", "retry")])
    stale = w / PIPE / "stale" / a2["attempts"]["research-1"]
    assert (stale / "literature-domain-1.bib").is_file()
    assert (stale / PIPE / "reports" / "research-1.json").is_file()
    assert not (w / "literature-domain-1.bib").exists()
    assert (w / "literature-domain-2.bib").read_text(encoding="utf-8") == "other domain\n"
    moved = [e["moved"] for e in journal(w) if e["event"] == "issue" and e["unit"] == "research-1"]
    assert moved[-1] == ["literature-domain-1.bib", f"{PIPE}/reports/research-1.json"]


def test_the_assembler_reissue_moves_only_its_report(rv):
    w, ws, run, ctx = rv
    review, bib = w / f"literature-review-{NAME}.md", w / f"literature-{NAME}.bib"
    write(review, "# R\n")
    write(bib, "@book{x}\n")
    a = issue(ctx, ["assemble-1"], "Check")
    assembler(w, "assemble-1", a["attempts"]["assemble-1"])
    a2 = issue(ctx, ["assemble-1"], "Check", notes=[("assemble-1", "retry")])
    stale = w / PIPE / "stale" / a2["attempts"]["assemble-1"]
    assert [p.name for p in stale.rglob("*") if p.is_file()] == ["assemble-1.json"]
    assert review.read_text(encoding="utf-8") == "# R\n" and bib.is_file()
    brief = (w / "intermediate_files" / "briefs" / "assemble-1.md").read_text(encoding="utf-8")
    assert pb.RETRY_NOTE in brief and "This is round 1." in brief
    assert state(w)["fix_round"] == 1


def test_assembler_round_note_names_the_previous_rounds_left_findings(rv):
    w, ws, run, ctx = rv
    a = issue(ctx, ["assemble-1"], "Check")
    assembler(w, "assemble-1", a["attempts"]["assemble-1"],
              left=[{"finding": "[LETTER] cited x but not y", "reason": "rule"}])
    assert pl.complete_unit(ctx, "assemble-1", a["attempts"]["assemble-1"])
    issue(ctx, ["assemble-2"], "Check")
    brief = (w / "intermediate_files" / "briefs" / "assemble-2.md").read_text(encoding="utf-8")
    assert "This is round 2." in brief
    assert "- [LETTER] cited x but not y (reason: rule)" in brief
    assert state(w)["fix_round"] == 2


# ----------------------------------------------------------- complete_unit


def test_a_report_with_another_attempts_id_is_rejected(rv):
    w, ws, run, ctx = rv
    issue(ctx, ["plan"], "Plan")
    a2 = issue(ctx, ["plan"], "Plan")
    planner(w, "plan-1")                             # a late report of the first attempt
    assert not pl.complete_unit(ctx, "plan", a2["attempts"]["plan"])
    assert ps.Store(w).read_record("plan") is None
    assert "another attempt" in rejections(w)[-1][1]


def test_a_report_pointing_at_another_units_file_is_rejected(rv):
    w, ws, run, ctx = rv
    planned(ctx)
    a = issue(ctx, ["research-1", "research-2"])
    researcher(w, "research-2", a["attempts"]["research-2"])
    data = json.loads((w / PIPE / "reports" / "research-2.json").read_text(encoding="utf-8"))
    report(w, "research-1", dict(data, attempt=a["attempts"]["research-1"]))
    assert not pl.complete_unit(ctx, "research-1", a["attempts"]["research-1"])
    assert "not the file this unit was asked to write" in rejections(w)[-1][1]
    assert pl.complete_unit(ctx, "research-2", a["attempts"]["research-2"])


def test_a_plan_whose_side_file_disagrees_is_rejected(rv):
    w, ws, run, ctx = rv
    a = issue(ctx, ["plan"], "Plan")
    planner(w, a["attempts"]["plan"])
    pj = w / PIPE / "plan.json"
    data = json.loads(pj.read_text(encoding="utf-8"))
    data["domains"][1]["name"] = "Renamed"
    pj.write_text(json.dumps(data), encoding="utf-8")
    assert not pl.complete_unit(ctx, "plan", a["attempts"]["plan"])
    assert "Renamed" in rejections(w)[-1][1]


@pytest.mark.parametrize("bib,why", [
    ("", "no entries"),
    ("@book{k,\n  title = {T}\n", "does not validate"),
    (None, "missing"),
])
def test_a_research_bib_must_validate_and_have_entries(rv, bib, why):
    w, ws, run, ctx = rv
    planned(ctx)
    a = issue(ctx, ["research-1"])
    researcher(w, "research-1", a["attempts"]["research-1"])
    path = w / "literature-domain-1.bib"
    if bib is None:
        path.unlink()
    else:
        path.write_text(bib, encoding="utf-8")
    assert not pl.complete_unit(ctx, "research-1", a["attempts"]["research-1"])
    assert why in rejections(w)[-1][1]


def test_a_research_record_counts_entries(rv):
    w, ws, run, ctx = rv
    planned(ctx)
    a = issue(ctx, ["research-1"])
    researcher(w, "research-1", a["attempts"]["research-1"], entries=3)
    assert pl.complete_unit(ctx, "research-1", a["attempts"]["research-1"])
    rec = ps.Store(w).read_record("research-1")
    assert rec["result"]["entries"] == 3 and rec["result"]["attempt"] == "research-1-1"
    assert set(rec["outputs"]) == {"literature-domain-1.bib", f"{PIPE}/reports/research-1.json"}
    assert set(rec["inputs"]) == {"intermediate_files/briefs/research-1.md", f"{PIPE}/plan.json"}


@pytest.mark.parametrize("kw,ok,why", [
    ({}, True, None),
    ({"cite": False, "support": False}, True, None),
    ({"support": False}, False, "no support line"),
    ({"heading": "## Section 1: Another Theme"}, False, "does not start with the outline's heading"),
])
def test_writer_completion(rv, kw, ok, why):
    w, ws, run, ctx = rv
    planned(ctx)
    outlined(ctx)
    a = issue(ctx, ["write-1"], "Write")
    writer(w, "write-1", a["attempts"]["write-1"], **kw)
    assert pl.complete_unit(ctx, "write-1", a["attempts"]["write-1"]) is ok
    if why:
        assert why in rejections(w)[-1][1]


def test_a_half_written_section_without_a_report_is_not_accepted(rv):
    w, ws, run, ctx = rv
    planned(ctx)
    outlined(ctx)
    a = issue(ctx, ["write-1"], "Write")
    write(w / "synthesis-section-1.md", "## Section 1: Theme 1\n\nHalf a sent")
    assert not pl.complete_unit(ctx, "write-1", a["attempts"]["write-1"])
    assert rejections(w)[-1] == ("write-1", "no report file")


def test_an_assembler_record_binds_its_report_only(rv):
    w, ws, run, ctx = rv
    a = issue(ctx, ["assemble-1"], "Check")
    assembler(w, "assemble-1", a["attempts"]["assemble-1"])
    assert pl.complete_unit(ctx, "assemble-1", a["attempts"]["assemble-1"])
    rec = ps.Store(w).read_record("assemble-1")
    rel = f"{PIPE}/reports/assemble-1.json"
    assert rec["inputs"] == {} and rec["outputs"] == {rel: ps.sha256_file(w / rel)}
    assert pl.accepted_report(ctx, "assemble-1")["attempt"] == "assemble-1-1"


def test_an_assembler_round_counts_only_while_its_report_is_current(rv):
    w, ws, run, ctx = rv
    for r in (1, 2):
        a = issue(ctx, [f"assemble-{r}"], "Check")
        assembler(w, f"assemble-{r}", a["attempts"][f"assemble-{r}"])
        assert pl.complete_unit(ctx, f"assemble-{r}", a["attempts"][f"assemble-{r}"])
    assert pl.assemble_ok_rounds(ctx) == 2
    path = w / PIPE / "reports" / "assemble-1.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(dict(data, fixed=["something else"])), encoding="utf-8")
    assert pl.assemble_ok_rounds(ctx) == 0          # consecutive from round 1


def test_an_output_changed_during_validation_fails_the_attempt(rv, monkeypatch):
    w, ws, run, ctx = rv
    planned(ctx)
    a = issue(ctx, ["research-1"])
    researcher(w, "research-1", a["attempts"]["research-1"])
    real = pl._semantic_errors

    def late_write(ctx_, unit, spec, n, data, result):
        out = real(ctx_, unit, spec, n, data, result)
        bib = w / "literature-domain-1.bib"
        bib.write_text(bib.read_text(encoding="utf-8") + "\n% late\n", encoding="utf-8")
        return out

    monkeypatch.setattr(pl, "_semantic_errors", late_write)
    assert not pl.complete_unit(ctx, "research-1", a["attempts"]["research-1"])
    assert rejections(w)[-1] == ("research-1",
                                 "an output of the unit changed while it was being validated")
    assert ps.Store(w).read_record("research-1") is None


def test_issue_saves_the_counters_before_it_moves_files_or_writes_briefs(rv, monkeypatch):
    w, ws, run, ctx = rv
    planned(ctx)

    def crash(*a, **k):
        raise RuntimeError("killed mid-issue")

    monkeypatch.setattr(pl.briefs, "write_brief", crash)
    with pytest.raises(RuntimeError):
        issue(ctx, ["research-1", "research-2"])
    s = state(w)
    assert s["issued"] == {"plan": 1, "research-1": 1, "research-2": 1}
    assert s["attempts"]["research-1"] == 1 and s["next_id"] == 2
    monkeypatch.undo()
    a = issue(ctx, ["research-1", "research-2"])
    assert a["attempts"] == {"research-1": "research-1-2", "research-2": "research-2-2"}
    assert a["id"] == 3


# ----------------------------------------------------------- gather_facts


def _researched(ctx):
    planned(ctx)
    a = issue(ctx, ["research-1", "research-2"])
    for unit in a["units"]:
        researcher(ctx.workdir, unit, a["attempts"][unit])
        assert pl.complete_unit(ctx, unit, a["attempts"][unit])


def test_research_stays_done_after_the_barrier_stamps_the_bibs(rv):
    w, ws, run, ctx = rv
    _researched(ctx)
    f = pl.gather_facts(ctx, state(w))
    assert f.research_ok == {1, 2} and f.barrier == "none"
    FakeSteps().table()["barrier"](ctx, {"n_domains": 2})
    f = pl.gather_facts(ctx, state(w))
    assert f.research_ok == {1, 2} and f.barrier == "ok"


def test_a_late_write_to_a_bib_redoes_the_unit_and_the_barrier(rv):
    w, ws, run, ctx = rv
    _researched(ctx)
    FakeSteps().table()["barrier"](ctx, {"n_domains": 2})
    bib = w / "literature-domain-2.bib"
    bib.write_text(bib.read_text(encoding="utf-8") + "\n% late\n", encoding="utf-8")
    f = pl.gather_facts(ctx, state(w))
    assert f.research_ok == {1} and f.barrier == "none"


def test_a_failed_barrier_blocks_with_its_line(rv):
    w, ws, run, ctx = rv
    _researched(ctx)
    ps.Store(w).write_record("barrier", inputs={}, outputs={}, result={
        "step_status": "blocked", "blocking": ['"error": "S2 unreachable"']})
    f = pl.gather_facts(ctx, state(w))
    assert f.barrier == "blocked" and f.barrier_reason == '"error": "S2 unreachable"'
    assert pl.decide(state(w), pl.gather_facts(ctx, state(w))).kind == "run"   # gaps first


def test_the_check_is_stale_after_an_assembler_round_until_it_runs_again(rv):
    w, ws, run, ctx = rv
    write(w / f"literature-review-{NAME}.md", "# R\n")
    write(w / f"literature-{NAME}.bib", "")
    steps = FakeSteps().table()
    steps["refs"](ctx, {"n": 1})
    steps["check"](ctx, {"n": 1})
    with ps.Store(w).state_lock():
        s = state(w)
        s["checked_rounds"] = {"refs": 0, "check": 0}
        ps.Store(w).save_state(s)
    f = pl.gather_facts(ctx, state(w))
    assert f.refs_current and f.check == "clean" and f.assemble_ok_rounds == 0
    a = issue(ctx, ["assemble-1"], "Check")
    assembler(w, "assemble-1", a["attempts"]["assemble-1"])      # edits nothing
    assert pl.complete_unit(ctx, "assemble-1", a["attempts"]["assemble-1"])
    f = pl.gather_facts(ctx, state(w))
    assert f.assemble_ok_rounds == 1 and not f.refs_current and f.check == "stale"


def test_one_byte_of_the_review_makes_the_check_stale(rv):
    w, ws, run, ctx = rv
    review = w / f"literature-review-{NAME}.md"
    write(review, "# R\n")
    FakeSteps().table()["check"](ctx, {"n": 1})
    with ps.Store(w).state_lock():
        s = state(w)
        s["checked_rounds"] = {"check": 0}
        ps.Store(w).save_state(s)
    assert pl.gather_facts(ctx, state(w)).check == "clean"
    review.write_text("# R!\n", encoding="utf-8")
    assert pl.gather_facts(ctx, state(w)).check == "stale"


def test_summary_done_and_published_come_from_disk(rv):
    w, ws, run, ctx = rv
    f = pl.gather_facts(ctx, state(w))
    assert not f.summary_done and not f.published
    fin.step_summary(ctx, outcome="blocked", reason="x")
    assert not pl.gather_facts(ctx, state(w)).summary_done     # a blocked summary does not count
    fin.step_summary(ctx, outcome="ready", reason=None)
    assert pl.gather_facts(ctx, state(w)).summary_done
    fin.write_outcome(ws, NAME, {"status": "published"})
    assert pl.gather_facts(ctx, state(w)).published


# --------------------------------------------------------------- init_run


def test_init_run_creates_and_merges_the_request(rv):
    w, ws, run, ctx = rv
    req = json.loads((w / PIPE / "request.json").read_text(encoding="utf-8"))
    assert req == {"topic": "Cognitive autonomy and AI", "target_length": "4000 words",
                   "named_works": [], "anchors": []}
    req["named_works"] = [{"title": "T"}]
    (w / PIPE / "request.json").write_text(json.dumps(req), encoding="utf-8")
    run2 = pl.init_run(w, ws, NAME)
    req = json.loads((w / PIPE / "request.json").read_text(encoding="utf-8"))
    assert req["topic"] == "Cognitive autonomy and AI" and req["named_works"] == [{"title": "T"}]
    s = state(w)
    assert s["owner"] == run2 != run and int(run2, 16) > 0
    assert s["workspace"] == ws.resolve().as_posix() and s["name"] == NAME


def test_init_run_after_a_block_grants_more_fix_rounds(rv):
    """Continuing a blocked review moves the fix-round floor to the rounds
    spent; a run that was only interrupted keeps its count."""
    w, ws, run, ctx = rv
    store = ps.Store(w)
    with store.state_lock():
        s = state(w)
        s.update(fix_round=2)
        store.save_state(s)
    pl.init_run(w, ws, NAME)
    assert state(w).get("fix_round_floor", 0) == 0
    with store.state_lock():
        s = state(w)
        s.update(done={"status": "blocked", "reason": "1 blocking finding(s) remain after 3 fix rounds."},
                 fix_round=3)
        store.save_state(s)
    pl.init_run(w, ws, NAME)
    s = state(w)
    assert s["fix_round"] == 3 and s["fix_round_floor"] == 3


def test_init_run_keeps_records_and_flags_and_retries_failed_steps(rv):
    w, ws, run, ctx = rv
    planned(ctx)
    store = ps.Store(w)
    store.write_record("barrier", inputs={}, outputs={}, result={"step_status": "blocked"})
    store.write_record("check", inputs={}, outputs={}, result={"step_status": "blocked"})
    store.write_record("refs", inputs={}, outputs={}, result={"step_status": "crashed"})
    with store.state_lock():
        s = state(w)
        s.update(done={"status": "blocked", "reason": "r"}, flags={"build_done": True},
                 worker_restarts=3, worker_active=True, fix_round=2,
                 attempts={"plan": 1, "outline": 2})
        store.save_state(s)
    fin.write_outcome(ws, NAME, {"status": "refused"})
    pl.init_run(w, ws, NAME)
    s = state(w)
    assert "done" not in s and s["flags"] == {"build_done": True} and s["fix_round"] == 2
    assert s["worker_restarts"] == 0 and s["worker_active"] is False
    assert s["attempts"] == {"plan": 1, "outline": 0}
    assert store.read_record("plan") is not None
    assert store.read_record("barrier") is None and store.read_record("refs") is None
    assert store.read_record("check") is None      # any check that is not ok runs again
    assert fin.read_outcome(ws, NAME) is None


def test_init_run_keeps_ok_refs_and_check_records(rv):
    w, ws, run, ctx = rv
    store = ps.Store(w)
    store.write_record("check", inputs={}, outputs={}, result={"step_status": "ok"})
    store.write_record("refs", inputs={}, outputs={}, result={"step_status": "ok"})
    pl.init_run(w, ws, NAME)
    assert store.read_record("check") is not None and store.read_record("refs") is not None


def test_a_refs_record_that_is_not_ok_is_never_current(rv):
    w, ws, run, ctx = rv
    write(w / f"literature-review-{NAME}.md", "# R\n")
    write(w / f"literature-{NAME}.bib", "")
    FakeSteps().table()["refs"](ctx, {"n": 1})
    with ps.Store(w).state_lock():
        s = state(w)
        s["checked_rounds"] = {"refs": 0}
        ps.Store(w).save_state(s)
    assert pl.gather_facts(ctx, state(w)).refs_current
    rec = ps.Store(w).read_record("refs")
    ps.Store(w).write_record("refs", inputs=rec["inputs"], outputs=rec["outputs"],
                             result=dict(rec["result"], step_status="crashed"))
    assert not pl.gather_facts(ctx, state(w)).refs_current


def test_init_run_resets_the_attempts_of_a_stale_unit_and_drops_its_record(rv):
    w, ws, run, ctx = rv
    planned(ctx)
    a = issue(ctx, ["research-1", "research-2"])
    for unit in a["units"]:
        researcher(w, unit, a["attempts"][unit])
        assert pl.complete_unit(ctx, unit, a["attempts"][unit])
    bib = w / "literature-domain-2.bib"
    bib.write_text(bib.read_text(encoding="utf-8") + "\n% late\n", encoding="utf-8")
    with ps.Store(w).state_lock():
        s = state(w)
        s["attempts"] = {"plan": 1, "research-1": 2, "research-2": 2}
        ps.Store(w).save_state(s)
    pl.init_run(w, ws, NAME)
    assert state(w)["attempts"] == {"plan": 1, "research-1": 2, "research-2": 0}
    assert ps.Store(w).read_record("research-2") is None
    assert ps.Store(w).read_record("research-1") is not None


def test_init_run_keeps_stale_unit_records_once_deliver_has_started(rv):
    w, ws, run, ctx = rv
    planned(ctx)
    (w / "lit-review-plan.md").unlink()                  # the clean-up moved it
    with ps.Store(w).state_lock():
        s = state(w)
        s["flags"] = {"build_done": True, "split_done": True}
        ps.Store(w).save_state(s)
    pl.init_run(w, ws, NAME)
    assert ps.Store(w).read_record("plan") is not None
    assert state(w)["attempts"]["plan"] == 1


def _mark_delivered(dest):
    import workdir as wd
    (dest / wd.META_REL).parent.mkdir(parents=True, exist_ok=True)
    (dest / wd.META_REL).write_text(json.dumps({"format": 1, "review_id": "r", "name": NAME,
                                                "state": "published"}), encoding="utf-8")


def test_init_run_reconciles_a_publishing_outcome_of_a_delivered_review(rv):
    w, ws, run, ctx = rv
    fin.write_outcome(ws, NAME, {"status": "publishing"})
    _mark_delivered(ws / "reviews" / NAME)             # in place: W is the destination
    pl.init_run(w, ws, NAME)
    assert fin.read_outcome(ws, NAME)["status"] == "published"


def test_init_run_clears_a_publishing_outcome_that_never_completed(rv):
    """Nothing was delivered and no publish holds the lock: the publish did
    not complete, and the new run tries it again."""
    w, ws, run, ctx = rv
    fin.write_outcome(ws, NAME, {"status": "publishing"})
    pl.init_run(w, ws, NAME)
    assert fin.read_outcome(ws, NAME) is None


def test_init_run_clears_ready_to_publish(rv):
    w, ws, run, ctx = rv
    with ps.Store(w).state_lock():
        s = state(w)
        s["ready_to_publish"] = True
        ps.Store(w).save_state(s)
    pl.init_run(w, ws, NAME)
    assert "ready_to_publish" not in state(w)


def test_init_run_refuses_while_a_publish_holds_the_lock(rv, monkeypatch):
    w, ws, run, ctx = rv
    monkeypatch.setattr(pl, "START_PUBLISH_WAIT", 0.05)
    before = state(w)
    request_before = (w / PIPE / "request.json").read_bytes()
    with ps._exclusive_lock(pl._publish_lock(w), 0):
        with pytest.raises(pl.PublishInProgress):
            pl.init_run(w, ws, NAME, topic="another topic")
    assert state(w) == before
    assert (w / PIPE / "request.json").read_bytes() == request_before


def test_init_run_settles_an_action_that_was_out(rv):
    w, ws, run, ctx = rv
    planned(ctx)
    a = issue(ctx, ["research-1", "research-2"])
    researcher(w, "research-1", a["attempts"]["research-1"])        # one finished, one died
    run2 = pl.init_run(w, ws, NAME)
    assert state(w)["action"]["settled"] is True
    pl.run_worker(fake_ctx(w, ws), run2, steps=FakeSteps().table())
    s = state(w)
    assert s["action"]["units"] == ["research-2"]
    assert s["action"]["attempts"] == {"research-2": "research-2-2"}
    assert s["attempts"]["research-2"] == 1                         # the lost attempt did not count
    assert ps.Store(w).read_record("research-1") is not None


def test_a_worker_never_reissues_an_action_that_is_still_out(rv):
    w, ws, run, ctx = rv
    issue(ctx, ["plan"], "Plan")
    before = state(w)
    pl.run_worker(ctx, run, steps=FakeSteps().table())
    assert state(w) == before


def test_the_full_flow_with_default_agents_reaches_ready(rv):
    """The worker alone, settling by hand: every stage, in order."""
    w, ws, run, ctx = rv
    steps = FakeSteps()
    agents = default_agents()
    issued = []
    for _ in range(12):
        pl.run_worker(ctx, run, steps=steps.table())
        s = state(w)
        if s.get("ready_to_publish") or s.get("done"):
            break
        issued.append(tuple(s["action"]["units"]))
        for unit in s["action"]["units"]:
            agents[unit.split("-")[0]](w, unit, s["action"]["attempts"][unit])
        with ps.Store(w).state_lock():
            s = state(w)
            s["action"]["settled"] = True
            ps.Store(w).save_state(s)
    assert issued == [("plan",), ("research-1", "research-2"), ("outline",),
                      ("write-1", "write-2"), ("assemble-1",)]
    assert state(w)["ready_to_publish"] is True
