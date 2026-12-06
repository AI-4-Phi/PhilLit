"""Unit tests for the agent units of pipeline.py: issue_units, complete_unit,
gather_facts and init_run, on review folders built in tmp."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from pipeline_harness import (  # noqa: E402
    JSON_DIR, NAME, PIPE, RESEARCH, FakeSteps, annotator, assembler, default_agents, describer,
    fake_ctx, finder, fin, journal, pb, pl, planner, ps, report, state, synthesis_planner, write,
    write_json, writer,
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


def found(ctx, units=("find-1", "find-2"), **kw):
    a = issue(ctx, list(units))
    for unit in units:
        finder(ctx.workdir, unit, a["attempts"][unit], **kw)
        assert pl.complete_unit(ctx, unit, a["attempts"][unit]), rejections(ctx.workdir)
    return a


def annotated(ctx, units=("annotate-1", "annotate-2"), **kw):
    a = issue(ctx, list(units))
    for unit in units:
        annotator(ctx.workdir, unit, a["attempts"][unit], **kw)
        assert pl.complete_unit(ctx, unit, a["attempts"][unit]), rejections(ctx.workdir)
    return a


def described(ctx, domains=2, agent=describer):
    """Issue what Describe needs now (decide's own rule over the plan the facts
    compute) and complete every batch with ``agent``; returns the action."""
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        d = pl._describe(s, pl.describe_plan(ctx, s, tuple(range(1, domains + 1))))
        if d is None or d.kind != "agents":
            return d
        action = pl.issue_units(ctx, s, d)
        s["action"] = action
        ctx.store.save_state(s)
    for unit in action["units"]:
        agent(ctx.workdir, unit, action["attempts"][unit])
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        for unit in action["units"]:
            pl.complete_unit(ctx, unit, action["attempts"][unit], state=s, action=action)
        s.pop("action", None)
        ctx.store.save_state(s)
    return action


def researched(ctx, domains=2, steps=None):
    """Plan, then every Research unit of every domain, through the fakes."""
    steps = steps or FakeSteps()
    planned(ctx, domains)
    found(ctx, [f"find-{n}" for n in range(1, domains + 1)])
    steps.table()["verify"](ctx, {"n_domains": domains})
    steps.table()["merge"](ctx, {"n_domains": domains})
    annotated(ctx, [f"annotate-{n}" for n in range(1, domains + 1)])
    described(ctx, domains)
    steps.table()["bib"](ctx, {"n_domains": domains})
    steps.table()["links"](ctx, {"n_domains": domains})
    return steps


def outlined(ctx):
    a = issue(ctx, ["outline"], "Outline")
    synthesis_planner(ctx.workdir, a["attempts"]["outline"])
    assert pl.complete_unit(ctx, "outline", a["attempts"]["outline"])


# ---------------------------------------------------------------- the table


def test_unit_spec_names():
    assert pl.unit_spec("plan")[1] is None
    assert pl.unit_spec("find-3") == (pl.UNITS["find"], 3)
    assert pl.unit_spec("annotate-3") == (pl.UNITS["annotate"], 3)
    assert pl.unit_spec("assemble-2")[0].agent == "review-assembler"
    for bad in ("plan-1", "find", "write-x", "critic-1", "outline-2", "research-1"):
        with pytest.raises(ValueError):
            pl.unit_spec(bad)


def test_agents_named_without_a_plugin_prefix():
    assert {s.agent for s in pl.UNITS.values()} == {
        "literature-review-planner", "literature-finder", "literature-annotator",
        "literature-describer", "synthesis-planner", "synthesis-writer", "review-assembler"}


def test_pipeline_has_no_forbidden_literal():
    for name in ("pipeline.py", "pipeline_views.py"):
        text = (Path(pl.__file__).parent / name).read_text(encoding="utf-8")
        assert not [f for f in FORBIDDEN if f in text], name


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
    a = issue(ctx, ["find-1", "find-2", "find-3"])
    assert a["id"] == 2
    brief = (w / "intermediate_files" / "briefs" / "find-2.md").read_text(encoding="utf-8")
    assert "Domain 2: Topic 2" in brief and "Focus: Focus 2" in brief and "- Question 2?" in brief
    assert "Domain 1: Topic 1. Focus: Focus 1" in brief and "Domain 3: Topic 3" in brief
    assert "Domain 2: Topic 2. Focus" not in brief
    out = (w / RESEARCH / "candidates-2.json").resolve().as_posix()
    assert f"Your candidates file, to `{out}`" in brief and '"attempt": "find-2-1"' in brief
    assert f"Working directory: `{w.resolve().as_posix()}`" in brief
    prompt = a["agents"][1]["prompt"]
    assert prompt == f"Read your brief at `{(w / 'intermediate_files/briefs/find-2.md').resolve().as_posix()}` and carry it out."
    assert [x["agent"] for x in a["agents"]] == ["literature-finder"] * 3
    assert [x["label"] for x in a["agents"]] == [f"Domain {n}: Topic {n}" for n in (1, 2, 3)]


def test_annotate_brief_names_the_works_slice_and_annotations_files(rv):
    w, ws, run, ctx = rv
    planned(ctx)
    a = issue(ctx, ["annotate-2"])
    brief = (w / "intermediate_files" / "briefs" / "annotate-2.md").read_text(encoding="utf-8")
    assert f"`{(w / RESEARCH / 'works-2.json').resolve().as_posix()}`" in brief
    assert "verified-2.json" not in brief
    assert f"to `{(w / RESEARCH / 'annotations-2.json').resolve().as_posix()}`" in brief
    assert a["agents"][0]["agent"] == "literature-annotator"
    assert a["agents"][0]["label"] == "Domain 2: Topic 2 (notes)"


def test_outline_brief_carries_target_length_bibs_and_overrides(rv):
    w, ws, run, ctx = rv
    researched(ctx)
    write(w / "tier-overrides.md", 'Tier override (user request): k1 (EVIDENCE-NONE)\n')
    issue(ctx, ["outline"], "Outline")
    brief = (w / "intermediate_files" / "briefs" / "outline.md").read_text(encoding="utf-8")
    assert "Target length: 4000 words" in brief
    views = ("intermediate_files/views/outline-domain-1.bib, "
             "intermediate_files/views/outline-domain-2.bib, intermediate_files/views/low-works.md")
    assert views in brief
    for rel in views.split(", "):                  # written before the unit is announced
        assert (w / rel).is_file()
    assert "Tier override (user request): k1 (EVIDENCE-NONE)" in brief
    assert "No work is held by more than one domain's bibliography." in brief


def test_the_outline_brief_is_not_written_before_links(rv):
    """decide issues the outline only after links; were it asked earlier, the
    brief would lack the shared works, so the issue refuses."""
    w, ws, run, ctx = rv
    planned(ctx)
    with pytest.raises(RuntimeError, match="current links"):
        issue(ctx, ["outline"], "Outline")


def test_the_writer_reads_one_section_view_with_the_override_work(rv):
    w, ws, run, ctx = rv
    steps = FakeSteps()
    steps.importance = {"author1x22020work": "Low", "author1x32020work": "Low"}
    researched(ctx, steps=steps)
    write(w / "tier-overrides.md",
          'Tier override (user request): author2x3_2020, author2x32020work (no tier)\n')
    a = issue(ctx, ["outline"], "Outline")
    synthesis_planner(w, a["attempts"]["outline"], works={1: ["author1x22020work"], 2: []})
    assert pl.complete_unit(ctx, "outline", a["attempts"]["outline"]), rejections(w)
    issue(ctx, ["write-1"], "Write")
    brief = (w / "intermediate_files" / "briefs" / "write-1.md").read_text(encoding="utf-8")
    view_path = (w / "intermediate_files/views/section-1.bib").resolve().as_posix()
    assert f"Bibliography file to read: {view_path}" in brief
    assert "literature-domain-" not in brief.split("## Output", 1)[0]
    assert "Section heading, to be copied exactly: `## Section 1: Theme 1`" in brief
    assert "Tier override (user request): author2x3_2020" in brief
    view = (w / "intermediate_files" / "views" / "section-1.bib").read_text(encoding="utf-8")
    keys = [e["key"] for e in st_entries(w / "intermediate_files" / "views" / "section-1.bib")]
    assert "author1x22020work" in keys                  # a named Low work
    assert "author1x32020work" not in keys              # an unnamed Low work
    assert "author1x12020work" in keys                  # a High work of its domain
    # Of domain 2, only the override work (the brief's override key list
    # names it under both keys; the domain bib holds one).
    assert [k for k in keys if k.startswith("author2x")] == ["author2x32020work"]
    assert "@book{author1x12020work," in view


def st_entries(path):
    import pipeline_steps as st  # noqa: PLC0415
    return st.read_bib_entries(path)


def test_an_outline_naming_a_work_no_bib_holds_is_accepted_with_the_key_dropped(rv):
    """The harness case: the outline unit from issue to accepted record; a
    works key no domain bib holds is dropped, kept in the record and left
    out of the section's view."""
    w, ws, run, ctx = rv
    researched(ctx)
    a = issue(ctx, ["outline"], "Outline")
    synthesis_planner(w, a["attempts"]["outline"], works={1: ["ghost2001x", "author1x12020work"],
                                                          2: ["author2x12020work"]})
    assert pl.complete_unit(ctx, "outline", a["attempts"]["outline"]), rejections(w)
    rec = ctx.store.read_record("outline")
    assert rec["result"]["works_dropped"] == [
        {"n": 1, "heading": "## Section 1: Theme 1", "keys": ["ghost2001x"]}]
    assert pl.gather_facts(ctx, state(w)).outline_ok
    issue(ctx, ["write-1"], "Write")
    view = (w / "intermediate_files" / "views" / "section-1.bib").read_text(encoding="utf-8")
    assert "ghost2001x" not in view and "author1x12020work" in view


def test_an_outline_naming_a_planner_view_in_bib_files_is_refused(rv):
    """The harness case: a bib_files entry that names no domain bib is refused
    with the accepted form, never dropped from the section's view."""
    w, ws, run, ctx = rv
    researched(ctx)
    a = issue(ctx, ["outline"], "Outline")
    synthesis_planner(w, a["attempts"]["outline"], works={1: [], 2: []})
    path = w / PIPE / "outline.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["sections"][0]["bib_files"] = ["intermediate_files/views/outline-domain-1.bib"]
    write_json(path, data)
    assert not pl.complete_unit(ctx, "outline", a["attempts"]["outline"])
    assert any("write each as literature-domain-<n>.bib" in why
               for unit, why in rejections(w) if unit == "outline")


def test_a_refused_outlines_reason_reaches_the_retry_brief(rv):
    """An outline that leaves a domain out is refused, and the retry brief
    carries the refusal's reason as one line after the retry note."""
    w, ws, run, ctx = rv
    researched(ctx)
    a = issue(ctx, ["outline"], "Outline")
    synthesis_planner(w, a["attempts"]["outline"], domains=1)
    assert not pl.complete_unit(ctx, "outline", a["attempts"]["outline"])
    a2 = issue(ctx, ["outline"], "Outline", notes=[("outline", "retry")])
    assert a2["attempts"] == {"outline": "outline-2"}
    brief = (w / "intermediate_files" / "briefs" / "outline.md").read_text(encoding="utf-8")
    line = next(x for x in brief.splitlines() if pb.RETRY_NOTE in x)
    assert ("The pipeline's reason for refusing the earlier attempt: no section's "
            "bib_files names literature-domain-2.bib") in line
    # A retry of an attempt that was never refused carries the note alone.
    issue(ctx, ["outline"], "Outline", notes=[("outline", "retry")])
    brief = (w / "intermediate_files" / "briefs" / "outline.md").read_text(encoding="utf-8")
    assert pb.RETRY_NOTE in brief and "reason for refusing" not in brief


def test_the_refusal_note_is_one_bounded_line():
    note = pb.refusal_note("bad heading '## A\nB'\t" + "x" * 2000)
    assert "\n" not in note and "\t" not in note and "## A B'" in note
    assert len(note) <= len(pb.REFUSAL_NOTE) + pb.REFUSAL_REASON_MAX and note.endswith("...")


def test_an_outline_may_leave_out_a_domain_whose_bib_holds_no_work(rv):
    """The completion wires required_bibs: an empty domain bib on disk is
    not demanded, while its name stays a legal bib_files entry."""
    w, ws, run, ctx = rv
    researched(ctx)
    a = issue(ctx, ["outline"], "Outline")
    synthesis_planner(w, a["attempts"]["outline"], domains=1)
    assert not pl.complete_unit(ctx, "outline", a["attempts"]["outline"])
    # The same domain bib with no entry (written here, after the issue,
    # because the brief needs current links).
    write(w / "literature-domain-2.bib", "")
    assert pl.complete_unit(ctx, "outline", a["attempts"]["outline"]), rejections(w)


def test_the_section_view_is_rewritten_at_every_issue(rv):
    w, ws, run, ctx = rv
    steps = researched(ctx)
    outlined(ctx)
    issue(ctx, ["write-1"], "Write")
    path = w / "intermediate_files" / "views" / "section-1.bib"
    assert "@book{author1x22020work," in path.read_text(encoding="utf-8")
    steps.importance = {"author1x22020work": "Low"}
    ctx.store.drop_record("bib-1")
    steps.table()["bib"](ctx, {"n_domains": 2})
    issue(ctx, ["write-1"], "Write", notes=[("write-1", "retry")])
    assert "@book{author1x22020work," not in path.read_text(encoding="utf-8")


def test_a_write_record_binds_the_outline_markdown(rv):
    w, ws, run, ctx = rv
    researched(ctx)
    outlined(ctx)
    a = issue(ctx, ["write-1"], "Write")
    writer(w, "write-1", a["attempts"]["write-1"])
    assert pl.complete_unit(ctx, "write-1", a["attempts"]["write-1"]), rejections(w)
    assert pl._unit_current(ctx, "write-1")
    md = w / "synthesis-outline.md"
    md.write_text(md.read_text(encoding="utf-8") + "\nAlso author2x12020.\n", encoding="utf-8")
    assert not pl._unit_current(ctx, "write-1")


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
    a = issue(ctx, ["find-1"])
    finder(w, "find-1", a["attempts"]["find-1"])
    write(w / RESEARCH / "captures-1" / "page.json", "{}")
    write(w / RESEARCH / "candidates-2.json", "other domain\n")
    a2 = issue(ctx, ["find-1"], notes=[("find-1", "retry")])
    stale = w / PIPE / "stale" / a2["attempts"]["find-1"]
    owned = [f"{RESEARCH}/candidates-1.json", f"{RESEARCH}/slugs-1.json",
             f"{PIPE}/reports/find-1.json"]
    for rel in owned:
        assert (stale / rel).is_file() and not (w / rel).exists()
    # The captures and the search outputs stay: an earlier round points at them.
    assert (w / RESEARCH / "captures-1" / "page.json").is_file()
    assert (w / JSON_DIR / "s2_1_find-1-1.json").is_file()
    assert (w / RESEARCH / "candidates-2.json").read_text(encoding="utf-8") == "other domain\n"
    moved = [e["moved"] for e in journal(w) if e["event"] == "issue" and e["unit"] == "find-1"]
    assert moved[-1] == owned
    assert not list((w / RESEARCH).glob("*.r1.*"))       # a retry keeps no round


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
    a = issue(ctx, ["find-1", "find-2"])
    finder(w, "find-2", a["attempts"]["find-2"])
    data = json.loads((w / PIPE / "reports" / "find-2.json").read_text(encoding="utf-8"))
    report(w, "find-1", dict(data, attempt=a["attempts"]["find-1"]))
    assert not pl.complete_unit(ctx, "find-1", a["attempts"]["find-1"])
    assert "not the file this unit was asked to write" in rejections(w)[-1][1]
    assert pl.complete_unit(ctx, "find-2", a["attempts"]["find-2"])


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


def _cands(w, n=1):
    path = w / RESEARCH / f"candidates-{n}.json"
    return path, json.loads(path.read_text(encoding="utf-8"))


def _break_file_pointer(w):
    path, data = _cands(w)
    data["candidates"][0]["file"] = "elsewhere/s2.json"
    write_json(path, data)


def _break_missing_output(w):
    path, data = _cands(w)
    data["candidates"][0]["file"] = f"{JSON_DIR}/s2_1_gone.json"
    write_json(path, data)


def _break_web_capture(w):
    path, data = _cands(w)
    data["candidates"].append({"stage": "web", "url": "https://x.org/p", "capture": "p.json",
                               "why": "x"})
    write_json(path, data)


def _break_listed(w):
    rep = w / PIPE / "reports" / "find-1.json"
    data = json.loads(rep.read_text(encoding="utf-8"))
    data["listed_per_search"][f"{JSON_DIR}/s2_1_empty.json"] = 0
    write_json(rep, data)


def _break_slugs(w):
    write_json(w / RESEARCH / "slugs-1.json", {"sep_entries": ["ok"]})


def _break_shape(w):
    write_json(w / RESEARCH / "candidates-1.json", {"version": 1, "domain": 1})


@pytest.mark.parametrize("damage, why", [
    (_break_file_pointer, "file must be a path under intermediate_files/json/"),
    (_break_missing_output, "file intermediate_files/json/s2_1_gone.json is missing"),
    (_break_web_capture, "capture intermediate_files/research/captures-1/p.json is missing"),
    (_break_listed, "listed_per_search names intermediate_files/json/s2_1_empty.json, which is missing"),
    (_break_slugs, "malformed encyclopedia slug file"),
    (_break_shape, "not a candidates file"),
])
def test_a_finder_attempt_must_leave_its_files(rv, damage, why):
    w, ws, run, ctx = rv
    planned(ctx)
    a = issue(ctx, ["find-1"])
    finder(w, "find-1", a["attempts"]["find-1"])
    damage(w)
    assert not pl.complete_unit(ctx, "find-1", a["attempts"]["find-1"])
    assert why in rejections(w)[-1][1]


def test_a_find_record_binds_its_files_and_the_captures(rv):
    w, ws, run, ctx = rv
    planned(ctx)
    a = issue(ctx, ["find-1"])
    finder(w, "find-1", a["attempts"]["find-1"], works=3)
    path, data = _cands(w)
    data["candidates"].append({"stage": "web", "url": "https://x.org/p", "capture": "p.json",
                               "why": "x"})
    write_json(path, data)
    write(w / RESEARCH / "captures-1" / "p.json", "{}")
    assert pl.complete_unit(ctx, "find-1", a["attempts"]["find-1"])
    rec = ps.Store(w).read_record("find-1")
    assert rec["result"]["candidates"] == 4 and rec["result"]["attempt"] == "find-1-1"
    assert set(rec["outputs"]) == {f"{RESEARCH}/candidates-1.json", f"{RESEARCH}/slugs-1.json",
                                   f"{PIPE}/reports/find-1.json", f"{RESEARCH}/captures-1/p.json"}
    assert set(rec["inputs"]) == {"intermediate_files/briefs/find-1.md", f"{PIPE}/plan.json"}
    (w / RESEARCH / "captures-1" / "p.json").write_text("{ }", encoding="utf-8")
    assert not pl.gather_facts(ctx, state(w)).find_ok


def test_an_annotator_attempt_is_checked_against_the_works_slice(rv):
    w, ws, run, ctx = rv
    planned(ctx, 1)
    found(ctx, ["find-1"])
    FakeSteps().table()["verify"](ctx, {"n_domains": 1})
    FakeSteps().table()["merge"](ctx, {"n_domains": 1})
    a = issue(ctx, ["annotate-1"])
    annotator(w, "annotate-1", a["attempts"]["annotate-1"])
    path = w / RESEARCH / "annotations-1.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    good = json.loads(json.dumps(data))
    data["works"].pop()                     # a record of the slice gets no decision
    write_json(path, data)
    assert not pl.complete_unit(ctx, "annotate-1", a["attempts"]["annotate-1"])
    assert "missing (every record needs a decision)" in rejections(w)[-1][1]
    good["works"][1] = {"key": good["works"][1]["key"], "decision": "drop", "reason": "a review"}
    write_json(path, good)
    assert pl.complete_unit(ctx, "annotate-1", a["attempts"]["annotate-1"])
    rec = ps.Store(w).read_record("annotate-1")
    assert rec["result"]["kept"] == 5 and rec["result"]["dropped"] == 1
    assert rec["result"]["annotations_version"] == 3
    assert set(rec["inputs"]) == {"intermediate_files/briefs/annotate-1.md",
                                  f"{RESEARCH}/works-1.json",
                                  f"{RESEARCH}/captures-1/web6.json"}   # the slice's web work
    assert pl.annotate_current(ctx, 1)
    accepted = json.loads(path.read_text(encoding="utf-8"))
    assert "[" in accepted["works"][0]["comment"] and accepted["positions"][0]["works"]
    # A v2 file (relevance and position per work, KEY_POSITIONS written) is refused.
    v2 = json.loads(json.dumps(good))
    v2["version"] = 2
    v2.pop("positions")
    v2["overview"]["KEY_POSITIONS"] = "- A: 1 works - b."
    v2["works"][0] = {k: v for k, v in v2["works"][0].items() if k != "comment"} | {
        "relevance": "It bears on it.", "position": "A view."}
    a = issue(ctx, ["annotate-1"])
    write_json(path, v2)
    report(w, "annotate-1", {"attempt": a["attempts"]["annotate-1"],
                             "annotations_path": str(path), "kept": 5, "dropped": 1})
    assert not pl.complete_unit(ctx, "annotate-1", a["attempts"]["annotate-1"])
    assert "version is not 3" in rejections(w)[-1][1]
    # A v3 structure error (a catch-all group) is refused; a content slip (a
    # bracket naming no work of the slice) is not: the bib step drops it.
    slip = json.loads(json.dumps(good))
    slip["works"][0]["comment"] = "Answers [nobody2000x]."
    assert pl.pipeline_steps._research_bib(ctx).validate_domain_annotations(
        slip, json.loads((w / RESEARCH / "works-1.json").read_text(encoding="utf-8"))) == []
    bad = json.loads(json.dumps(good))
    bad["positions"][0]["name"] = "Other"
    a = issue(ctx, ["annotate-1"])
    write_json(path, bad)
    report(w, "annotate-1", {"attempt": a["attempts"]["annotate-1"],
                             "annotations_path": str(path), "kept": 5, "dropped": 1})
    assert not pl.complete_unit(ctx, "annotate-1", a["attempts"]["annotate-1"])
    assert "catch-all" in rejections(w)[-1][1]
    # A square bracket in a group's name or summary is refused: delivery
    # writes both as they stand. The fixed file is then accepted.
    for part in ("name", "summary"):
        bad = json.loads(json.dumps(good))
        bad["positions"][0][part] = "Views of [nobody2000x]"
        a = issue(ctx, ["annotate-1"])
        write_json(path, bad)
        report(w, "annotate-1", {"attempt": a["attempts"]["annotate-1"],
                                 "annotations_path": str(path), "kept": 5, "dropped": 1})
        assert not pl.complete_unit(ctx, "annotate-1", a["attempts"]["annotate-1"])
        assert f"{part} contains a square bracket" in rejections(w)[-1][1]
    a = issue(ctx, ["annotate-1"])
    write_json(path, good)
    report(w, "annotate-1", {"attempt": a["attempts"]["annotate-1"],
                             "annotations_path": str(path), "kept": 5, "dropped": 1})
    assert pl.complete_unit(ctx, "annotate-1", a["attempts"]["annotate-1"])


def test_an_annotation_without_a_basis_is_accepted_and_stales_with_its_slice(rv):
    """PL-93 and PL-94: an annotations file with no basis_sha256 and a raw
    paragraph break inside a string passes acceptance; a later change of a
    work's text in the slice, keys unchanged, makes it stale."""
    w, ws, run, ctx = rv
    planned(ctx, 1)
    found(ctx, ["find-1"])
    FakeSteps().table()["verify"](ctx, {"n_domains": 1})
    FakeSteps().table()["merge"](ctx, {"n_domains": 1})
    a = issue(ctx, ["annotate-1"])
    annotator(w, "annotate-1", a["attempts"]["annotate-1"])
    path = w / RESEARCH / "annotations-1.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for x in data["works"]:
        x.pop("basis_sha256", None)
    data["overview"]["DOMAIN_OVERVIEW"] = "First paragraph.@@Second paragraph."
    # A raw (unescaped) paragraph break inside the string, as the box run saw.
    path.write_text(json.dumps(data, indent=2).replace("@@", "\n\n"), encoding="utf-8")
    assert "First paragraph.\n\nSecond" in path.read_text(encoding="utf-8")
    assert pl.complete_unit(ctx, "annotate-1", a["attempts"]["annotate-1"]), rejections(w)
    assert pl.annotate_current(ctx, 1)
    slice_path = w / RESEARCH / "works-1.json"
    sl = json.loads(slice_path.read_text(encoding="utf-8"))
    sl["records"][0]["abstract"] = "Another text."
    sl["records"][0]["abstract_sha256"] = "e" * 64
    write_json(slice_path, sl)
    assert not pl.annotate_current(ctx, 1)


def test_an_annotate_record_binds_the_captures_its_web_records_name(rv):
    w, ws, run, ctx = rv
    planned(ctx, 1)
    write_json(w / RESEARCH / "works-1.json", {"version": 1, "domain": 1, "records": [
        {"key": "webx", "web": {"url": "https://x.org/p",
                                "capture_path": f"{RESEARCH}/captures-1/p.json", "meta": {}},
         "abstract_sha256": None, "capture_sha256": "c" * 64}]})
    write(w / RESEARCH / "captures-1" / "p.json", "{}")
    write(w / RESEARCH / "captures-1" / "unrelated.json", "{}")
    a = issue(ctx, ["annotate-1"])
    apath = w / RESEARCH / "annotations-1.json"
    write_json(apath, {"version": 3, "domain": 1, "overview": {
        "DOMAIN_OVERVIEW": "O.", "NOTABLE_GAPS": "G.",
        "SYNTHESIS_GUIDANCE": "S.", "RELEVANCE_TO_PROJECT": "R."}, "positions": [],
        "works": [{"key": "webx", "decision": "keep", "reason": "r",
                   "importance": "Low", "tags": [], "basis_sha256": "c" * 64}]})
    report(w, "annotate-1", {"attempt": a["attempts"]["annotate-1"],
                             "annotations_path": str(apath), "kept": 1, "dropped": 0})
    assert pl.complete_unit(ctx, "annotate-1", a["attempts"]["annotate-1"]), rejections(w)
    rec = ps.Store(w).read_record("annotate-1")
    assert f"{RESEARCH}/captures-1/p.json" in rec["inputs"]
    assert f"{RESEARCH}/captures-1/unrelated.json" not in rec["inputs"]


@pytest.mark.parametrize("kw,ok,why", [
    ({}, True, None),
    ({"cite": False, "support": False}, True, None),
    ({"support": False}, False, "no support line"),
    ({"heading": "## Section 1: Another Theme"}, False, "does not start with the outline's heading"),
])
def test_writer_completion(rv, kw, ok, why):
    w, ws, run, ctx = rv
    researched(ctx)
    outlined(ctx)
    a = issue(ctx, ["write-1"], "Write")
    writer(w, "write-1", a["attempts"]["write-1"], **kw)
    assert pl.complete_unit(ctx, "write-1", a["attempts"]["write-1"]) is ok
    if why:
        assert why in rejections(w)[-1][1]


def test_a_half_written_section_without_a_report_is_not_accepted(rv):
    w, ws, run, ctx = rv
    researched(ctx)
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
    a = issue(ctx, ["find-1"])
    finder(w, "find-1", a["attempts"]["find-1"])
    write(w / RESEARCH / "captures-1" / "p.json", "{}")
    real = pl._semantic_errors

    def late_write(ctx_, unit, spec, n, data, result):
        out = real(ctx_, unit, spec, n, data, result)
        cap = w / RESEARCH / "captures-1" / "p.json"       # a bound output, not an owned one
        cap.write_text("{ }", encoding="utf-8")
        return out

    monkeypatch.setattr(pl, "_semantic_errors", late_write)
    assert not pl.complete_unit(ctx, "find-1", a["attempts"]["find-1"])
    assert rejections(w)[-1] == ("find-1",
                                 "an output of the unit changed while it was being validated")
    assert ps.Store(w).read_record("find-1") is None


def test_issue_saves_the_counters_before_it_moves_files_or_writes_briefs(rv, monkeypatch):
    w, ws, run, ctx = rv
    planned(ctx)

    def crash(*a, **k):
        raise RuntimeError("killed mid-issue")

    monkeypatch.setattr(pl.briefs, "write_brief", crash)
    with pytest.raises(RuntimeError):
        issue(ctx, ["find-1", "find-2"])
    s = state(w)
    assert s["issued"] == {"plan": 1, "find-1": 1, "find-2": 1}
    assert s["attempts"]["find-1"] == 1 and s["next_id"] == 2
    monkeypatch.undo()
    a = issue(ctx, ["find-1", "find-2"])
    assert a["attempts"] == {"find-1": "find-1-2", "find-2": "find-2-2"}
    assert a["id"] == 3


# ----------------------------------------------------------- gather_facts


def test_research_facts_follow_each_unit(rv):
    w, ws, run, ctx = rv
    steps = FakeSteps()
    planned(ctx)
    found(ctx)
    f = pl.gather_facts(ctx, state(w))
    assert f.find_ok == {1, 2} and not f.verify_ok and not f.annotate_ok and not f.research_ok
    steps.table()["verify"](ctx, {"n_domains": 2})
    f = pl.gather_facts(ctx, state(w))
    assert f.verify_ok == {1, 2} and not f.merge_ok
    steps.table()["merge"](ctx, {"n_domains": 2})
    f = pl.gather_facts(ctx, state(w))
    assert f.merge_ok and f.describe_plan is None          # no plan before every annotate
    annotated(ctx)
    f = pl.gather_facts(ctx, state(w))
    assert f.annotate_ok == {1, 2} and f.describe_plan.new and not f.describe_plan.blocked
    described(ctx)
    f = pl.gather_facts(ctx, state(w))
    assert f.describe_plan == pl.DescribePlan() and not f.research_ok
    steps.table()["bib"](ctx, {"n_domains": 2})
    f = pl.gather_facts(ctx, state(w))
    assert f.research_ok == {1, 2} and not f.research_thin and not f.research_empty
    assert not f.links_ok
    steps.table()["links"](ctx, {"n_domains": 2})
    assert pl.gather_facts(ctx, state(w)).links_ok


def test_thin_and_empty_domains_come_from_the_bib_record(rv):
    w, ws, run, ctx = rv
    planned(ctx)
    a = issue(ctx, ["find-1", "find-2"])
    finder(w, "find-1", a["attempts"]["find-1"], works=3)
    finder(w, "find-2", a["attempts"]["find-2"], works=2)
    for u in ("find-1", "find-2"):
        assert pl.complete_unit(ctx, u, a["attempts"][u])
    FakeSteps().table()["verify"](ctx, {"n_domains": 2})
    FakeSteps().table()["merge"](ctx, {"n_domains": 2})
    a = issue(ctx, ["annotate-1", "annotate-2"])
    annotator(w, "annotate-1", a["attempts"]["annotate-1"])
    annotator(w, "annotate-2", a["attempts"]["annotate-2"], drop=("author2x12020", "author2x22020"))
    for u in ("annotate-1", "annotate-2"):
        assert pl.complete_unit(ctx, u, a["attempts"][u])
    described(ctx)
    FakeSteps().table()["bib"](ctx, {"n_domains": 2})
    f = pl.gather_facts(ctx, state(w))
    assert f.research_thin == {1, 2} and f.research_empty == {2}


def test_research_stays_done_after_the_barrier_stamps_the_bibs_and_ledgers(rv):
    w, ws, run, ctx = rv
    researched(ctx)
    f = pl.gather_facts(ctx, state(w))
    assert f.research_ok == {1, 2} and f.barrier == "none"
    before = {n: ps.Store(w).read_record(f"bib-{n}") for n in (1, 2)}
    FakeSteps().table()["barrier"](ctx, {"n_domains": 2})
    ledger = w / JSON_DIR / "cleaning_ledger-literature-domain-1.json"
    assert ps.sha256_file(ledger) != before[1]["outputs"][
        f"{JSON_DIR}/cleaning_ledger-literature-domain-1.json"]      # the barrier re-pointed it
    f = pl.gather_facts(ctx, state(w))
    assert f.research_ok == {1, 2} and f.barrier == "ok"
    assert all(pl.bib_current(ctx, n) for n in (1, 2))


def test_the_real_bib_step_does_not_rebuild_a_bib_the_barrier_stamped(rv):
    """step_bib with the pipeline's currency: after the barrier stamped the
    bib and re-pointed the ledger, the domain is done and nothing runs."""
    w, ws, run, ctx = rv
    researched(ctx)
    FakeSteps().table()["barrier"](ctx, {"n_domains": 2})
    calls = []
    bctx = fake_ctx(w, ws, calls=calls)
    res = pl.default_steps()["bib"](bctx, {"n_domains": 2})
    assert res["status"] == "ok" and calls == []
    assert ps.Store(w).read_record("bib")["result"]["recorded"] == []


def test_a_late_write_to_a_bib_or_ledger_redoes_the_bib_and_the_barrier(rv):
    w, ws, run, ctx = rv
    researched(ctx)
    FakeSteps().table()["barrier"](ctx, {"n_domains": 2})
    bib = w / "literature-domain-2.bib"
    bib.write_text(bib.read_text(encoding="utf-8") + "\n% late\n", encoding="utf-8")
    f = pl.gather_facts(ctx, state(w))
    assert f.research_ok == {1} and f.barrier == "none"
    ledger = w / JSON_DIR / "cleaning_ledger-literature-domain-1.json"
    ledger.write_text(ledger.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert pl.gather_facts(ctx, state(w)).research_ok == set()


def test_a_failed_barrier_blocks_with_its_line(rv):
    w, ws, run, ctx = rv
    researched(ctx)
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
    found(ctx)
    cands = w / RESEARCH / "candidates-2.json"
    cands.write_text(cands.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with ps.Store(w).state_lock():
        s = state(w)
        s["attempts"] = {"plan": 1, "find-1": 2, "find-2": 2}
        s["verify_stalls"] = 2
        ps.Store(w).save_state(s)
    pl.init_run(w, ws, NAME)
    assert state(w)["attempts"] == {"plan": 1, "find-1": 2, "find-2": 0}
    assert "verify_stalls" not in state(w)        # a new start gives Verify its calls again
    assert ps.Store(w).read_record("find-2") is None
    assert ps.Store(w).read_record("find-1") is not None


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
    a = issue(ctx, ["find-1", "find-2"])
    finder(w, "find-1", a["attempts"]["find-1"])        # one finished, one died
    run2 = pl.init_run(w, ws, NAME)
    assert state(w)["action"]["settled"] is True
    pl.run_worker(fake_ctx(w, ws), run2, steps=FakeSteps().table())
    s = state(w)
    assert s["action"]["units"] == ["find-2"]
    assert s["action"]["attempts"] == {"find-2": "find-2-2"}
    assert s["attempts"]["find-2"] == 1                         # the lost attempt did not count
    assert ps.Store(w).read_record("find-1") is not None


def test_a_review_started_before_the_switch_runs_research_again(rv):
    """A review whose researcher action was out when this pipeline took
    over: the old units are rejected, their records ignored, and Research
    starts with the finders."""
    w, ws, run, ctx = rv
    planned(ctx)
    store = ps.Store(w)
    for n in (1, 2):
        write(w / f"literature-domain-{n}.bib", "@book{old,\n  title = {T}\n}\n")
        store.write_record(f"research-{n}", inputs={}, outputs={}, result={"entries": 6})
    with store.state_lock():
        s = state(w)
        s["attempts"].update({"research-1": 1, "research-2": 1})
        s["issued"].update({"research-1": 1, "research-2": 1})
        s["broadened"] = ["research-2"]
        s["action"] = {"id": 9, "kind": "agents", "phase": "Research",
                       "units": ["research-1", "research-2"],
                       "attempts": {"research-1": "research-1-1", "research-2": "research-2-1"},
                       "agents": [], "settled": False}
        s["next_id"] = 9
        store.save_state(s)
    run2 = pl.init_run(w, ws, NAME)
    pl.run_worker(fake_ctx(w, ws), run2, steps=FakeSteps().table())
    s = state(w)
    assert "done" not in s
    assert s["action"]["units"] == ["find-1", "find-2"] and s["phase"] == "Research"
    # The action predates protocol 2: none of its reports is adopted.
    assert [r for r in rejections(w) if r[0].startswith("research-")] == [
        ("research-1", "the action was issued by an older pipeline protocol"),
        ("research-2", "the action was issued by an older pipeline protocol")]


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
    assert issued == [("plan",), ("find-1", "find-2"), ("annotate-1", "annotate-2"),
                      ("describe-1",), ("outline",), ("write-1", "write-2"), ("assemble-1",)]
    assert [c for c in steps.calls if c in ("verify", "merge", "bib", "links")] == [
        "verify", "merge", "bib", "links"]
    assert state(w)["ready_to_publish"] is True


# --- the finders' effort level (PL-72) ---------------------------------------


def test_finder_entries_carry_the_stored_effort_and_other_roles_none(rv):
    w, ws, run, ctx = rv
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s["launch"] = {"finder_effort": "xhigh"}
        ctx.store.save_state(s)
    a = issue(ctx, ["plan"], "Plan")
    assert all("effort" not in x for x in a["agents"])
    planner(w, a["attempts"]["plan"], domains=2)
    assert pl.complete_unit(ctx, "plan", a["attempts"]["plan"])
    a = issue(ctx, ["find-1", "find-2"])
    assert [x["effort"] for x in a["agents"]] == ["xhigh", "xhigh"]
    for unit in ("find-1", "find-2"):
        finder(w, unit, a["attempts"][unit])
        assert pl.complete_unit(ctx, unit, a["attempts"][unit])
    assert ctx.store.load_state()["finder_efforts"] == ["xhigh"]
    a = issue(ctx, ["annotate-1"])
    assert "effort" not in a["agents"][0]
    assert ctx.store.load_state()["finder_efforts"] == ["xhigh"]


def test_finder_efforts_records_each_level_a_finder_was_issued_at(rv):
    # A continued review's start may change the setting: the summary must
    # name every level a finder ran at, not only the last setting.
    w, ws, run, ctx = rv
    planned(ctx)
    issue(ctx, ["find-1"])
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s["launch"] = {"finder_effort": "high"}
        ctx.store.save_state(s)
    a = issue(ctx, ["find-2"])
    assert a["agents"][0]["effort"] == "high"
    assert ctx.store.load_state()["finder_efforts"] == ["medium", "high"]


def test_finder_entries_default_to_medium_without_a_stored_value(rv):
    w, ws, run, ctx = rv
    planned(ctx)
    a = issue(ctx, ["find-1"])
    assert a["agents"][0]["effort"] == "medium"


def test_agents_reply_passes_effort_through_only_when_present():
    reply = pl._agents_reply({"id": 1, "phase": "Research", "agents": [
        {"agent": "literature-finder", "label": "a", "prompt": "p", "effort": "high"},
        {"agent": "literature-annotator", "label": "b", "prompt": "q"}]})
    assert reply["agents"][0]["effort"] == "high"
    assert "effort" not in reply["agents"][1]
