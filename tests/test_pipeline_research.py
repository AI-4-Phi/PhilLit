"""Research v2 in the pipeline (PL-43 Part 2): what each change stales, the
describer's kill windows, and the migration of reviews researched by the
per-domain protocol. Review folders built in tmp through the harness."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import pipeline_steps as st  # noqa: E402
import research_merge as rm  # noqa: E402
from pipeline_harness import (  # noqa: E402
    NAME,
    PIPE,
    RESEARCH,
    WEB_SPAN,
    FakeSteps,
    annotator,
    default_agents,
    describer,
    fake_ctx,
    finder,
    journal,
    pl,
    ps,
    rd,
    state,
    synthesis_planner,
    write_json,
    writer,
)
from test_pipeline_units import (  # noqa: E402
    annotated,
    described,
    found,
    issue,
    outlined,
    planned,
    rejections,
    researched,
)


@pytest.fixture
def rv(tmp_path):
    ws = tmp_path / "ws"
    w = ws / "reviews" / NAME
    w.mkdir(parents=True)
    run = pl.init_run(w, ws, NAME, topic="Cognitive autonomy and AI", target_length="4000 words")
    return w, ws, run, fake_ctx(w, ws)


def facts(ctx):
    return pl.gather_facts(ctx, state(ctx.workdir))


def indexed(w) -> set[str]:
    d = w / RESEARCH / "describe" / "index"
    return {p.stem for p in d.glob("*.json")} if d.is_dir() else set()


def broaden(ctx, n, steps, works=None):
    """Domain n's broadened find, then Verify and Merge: a second round of
    ``works`` new works, or (None) a round that points at the first round's
    records again."""
    a = issue(ctx, [f"find-{n}"], notes=[(f"find-{n}", "broaden")])
    attempt = a["attempts"][f"find-{n}"]
    if works is None:
        w = ctx.workdir
        first = json.loads((w / RESEARCH / f"candidates-{n}.r1.json").read_text(encoding="utf-8"))
        finder(w, f"find-{n}", attempt, works=0)
        write_json(w / RESEARCH / f"candidates-{n}.json", first)
        rpath = w / PIPE / "reports" / f"find-{n}.json"
        rep_ = json.loads(rpath.read_text(encoding="utf-8"))
        out = first["candidates"][0]["file"]
        rep_["sources"] = len(first["candidates"])
        rep_["listed_per_search"] = {out: len(first["candidates"])}
        write_json(rpath, rep_)
    else:
        finder(ctx.workdir, f"find-{n}", attempt, works=works)
    assert pl.complete_unit(ctx, f"find-{n}", a["attempts"][f"find-{n}"]), \
        rejections(ctx.workdir)
    steps.table()["verify"](ctx, {"n_domains": 2})
    assert steps.table()["merge"](ctx, {"n_domains": 2})["status"] == "ok"


def written(ctx):
    outlined(ctx)
    a = issue(ctx, ["write-1", "write-2"], "Write")
    for unit in ("write-1", "write-2"):
        writer(ctx.workdir, unit, a["attempts"][unit])
        assert pl.complete_unit(ctx, unit, a["attempts"][unit]), rejections(ctx.workdir)


# ----------------------------------------------------------- staleness


def test_effective_broaden_stale_set(rv):
    """New verified works in domain 2: merge, annotate-2, every bib and links
    go stale, annotate-1 (its slice unchanged) stays, and Describe gets the
    new web works only."""
    w, _ws, _run, ctx = rv
    steps = researched(ctx)
    before = indexed(w)
    slice1 = (w / rm.slice_rel(1)).read_bytes()
    steps.web.add((2, 7))                              # the new web work Describe gets
    broaden(ctx, 2, steps, works=8)
    f = facts(ctx)
    assert f.merge_ok and (w / rm.slice_rel(1)).read_bytes() == slice1
    assert f.annotate_ok == {1}                       # annotate-2's slice changed
    assert f.research_ok == set() and not f.links_ok   # works.json changed: every bib
    annotated(ctx, ["annotate-2"])
    plan = facts(ctx).describe_plan
    new = {cid for batch in plan.new for cid in batch}
    assert new and not (new & before) and not plan.reissue
    described(ctx)
    assert indexed(w) == before | new


def test_noop_broaden_stale_set(rv):
    """A broaden that finds the same works (works.json byte-identical): no
    annotator or describer runs again. This checks the agent units, with the
    harness's bib fake, which binds only works.json and the annotations; the
    real bib step also binds the find rounds, so it rebuilds that domain's
    bib (test_research_bib: test_a_noop_broaden_restales_only_its_own_bib_in_the_real_step)."""
    w, _ws, _run, ctx = rv
    steps = researched(ctx)
    works = (w / rm.WORKS_REL).read_bytes()
    kept = {u: ctx.store.read_record(u) for u in ("annotate-1", "annotate-2", "bib-1",
                                                  "bib-2", "links", "describe-1")}
    broaden(ctx, 2, steps)
    assert (w / rm.WORKS_REL).read_bytes() == works
    f = facts(ctx)
    assert f.merge_ok and f.annotate_ok == {1, 2}
    assert f.describe_plan == pl.DescribePlan()
    assert f.research_ok == {1, 2} and f.links_ok
    assert {u: ctx.store.read_record(u) for u in kept} == kept
    assert pl.decide(state(w), f) == pl.Decision(kind="run", phase="Evidence", step="gaps")


def _rename(ctx, n, old, new):
    """bib-<n> rebuilt with its final key ``old`` renamed ``new`` and nothing
    else changed (a pure key rename): the bib file and the record."""
    w = ctx.workdir
    bib = w / f"literature-domain-{n}.bib"
    text = bib.read_text(encoding="utf-8")
    assert text.count(f"{{{old},") == 1
    bib.write_text(text.replace(f"{{{old},", f"{{{new},"), encoding="utf-8")
    rec = ctx.store.read_record(f"bib-{n}")
    res = dict(rec["result"])
    res["final_keys"] = {local: (new if key == old else key)
                         for local, key in res["final_keys"].items()}
    res["importance"] = {(new if key == old else key): level
                         for key, level in res["importance"].items()}
    ctx.store.write_record(f"bib-{n}", inputs=rec["inputs"],
                           outputs=ps.manifest(w, list(rec["outputs"])), result=res)


def test_shared_rename_leaves_research_agents_current_and_stales_outline(rv):
    w, _ws, _run, ctx = rv
    steps = FakeSteps(same={(2, 1): (1, 1)})           # domain 2's first work is domain 1's
    researched(ctx, steps=steps)
    links = json.loads((w / rm.LINKS_REL).read_text(encoding="utf-8"))["works"]
    [shared] = links
    assert shared["domains"] == [1, 2]
    written(ctx)
    f = facts(ctx)
    assert f.outline_ok and f.write_ok == {1, 2}
    index = indexed(w)
    for n in (1, 2):
        _rename(ctx, n, shared["key"], shared["key"] + "renamed")
    f = facts(ctx)
    assert f.annotate_ok == {1, 2} and f.describe_plan == pl.DescribePlan()
    assert indexed(w) == index
    assert not f.links_ok and not f.outline_ok
    steps.table()["links"](ctx, {"n_domains": 2})
    f = facts(ctx)
    assert f.links_ok and not f.outline_ok and f.write_ok == set()
    # The reissued outline brief lists the shared work under its new key.
    issue(ctx, ["outline"], "Outline")
    brief = (w / "intermediate_files" / "briefs" / "outline.md").read_text(encoding="utf-8")
    assert f"`{shared['key']}renamed`" in brief


def test_outline_binds_the_exact_digest_of_its_shared_works(rv):
    """The outline is current only while the digest of the shared works its
    brief was issued with equals today's: no substring test."""
    _w, _ws, _run, ctx = rv
    researched(ctx, steps=FakeSteps(same={(2, 1): (1, 1)}))
    written(ctx)
    shared = pl.shared_works_text(ctx)
    rec = ctx.store.read_record("outline")
    assert rec["result"]["shared_digest"] == pl.shared_digest(shared)
    assert facts(ctx).outline_ok
    ctx.store.write_record("outline", inputs=rec["inputs"], outputs=rec["outputs"],
                           result={**rec["result"], "shared_digest": pl.shared_digest(shared[:-1])})
    assert not facts(ctx).outline_ok


def test_nonshared_rename_stales_outline_and_writes(rv):
    w, _ws, _run, ctx = rv
    steps = researched(ctx)
    written(ctx)
    brief = (w / "intermediate_files" / "briefs" / "outline.md").read_text(encoding="utf-8")
    key = next(iter(ctx.store.read_record("bib-1")["result"]["final_keys"].values()))
    _rename(ctx, 1, key, key + "renamed")
    steps.table()["links"](ctx, {"n_domains": 2})
    f = facts(ctx)
    assert f.links_ok and f.annotate_ok == {1, 2}
    assert not f.outline_ok and f.write_ok == set()
    # Nothing shared: the outline's brief lists the same (no) shared works;
    # the keys it was planned against changed.
    issue(ctx, ["outline"], "Outline")
    again = (w / "intermediate_files" / "briefs" / "outline.md").read_text(encoding="utf-8")
    line = "No work is held by more than one domain's bibliography."
    assert line in brief and line in again


def _settle_and_run(ctx, run, steps):
    """Drop the hand-issued action, run the worker once; the units it issues."""
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s.pop("action", None)
        ctx.store.save_state(s)
    pl.run_worker(ctx, run, steps=steps.table())
    action = state(ctx.workdir).get("action") or {}
    return tuple(action.get("units") or ())


def _play_settled(ctx):
    w = ctx.workdir
    agents = default_agents()
    s = state(w)
    for unit in s["action"]["units"]:
        agents[unit.split("-")[0]](w, unit, s["action"]["attempts"][unit])
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s["action"]["settled"] = True
        ctx.store.save_state(s)


def test_a_rating_change_under_unchanged_keys_reissues_the_outline_and_writers(rv):
    """A work moves out of the views (High to Low, as a re-annotation or the
    citation flag after a re-verify can do) while every key stays: the
    worker issues the outline again, then the writers."""
    w, _ws, run, ctx = rv
    steps = researched(ctx)
    written(ctx)
    finals = sorted(ctx.store.read_record("bib-1")["result"]["final_keys"].values())
    key = finals[1]
    keys_before = st.generation_digests(ctx, [1, 2])
    steps.importance = {key: "Low"}
    ctx.store.drop_record("bib-1")                     # the bib step rebuilds domain 1
    assert _settle_and_run(ctx, run, steps) == ("outline",)
    assert ctx.store.read_record("bib-1")["result"]["importance"][key] == "Low"
    assert sorted(ctx.store.read_record("bib-1")["result"]["final_keys"].values()) == finals
    assert st.generation_digests(ctx, [1, 2])["keys_digest"] != keys_before["keys_digest"]
    low = (w / "intermediate_files" / "views" / "low-works.md").read_text(encoding="utf-8")
    assert f"- {key} |" in low
    _play_settled(ctx)
    pl.run_worker(ctx, run, steps=steps.table())
    assert tuple(state(w)["action"]["units"]) == ("write-1", "write-2")


def test_other_bib_text_under_unchanged_keys_and_ratings_stales_no_outline(rv):
    w, _ws, run, ctx = rv
    steps = researched(ctx)
    written(ctx)
    bib = w / "literature-domain-1.bib"
    bib.write_text(bib.read_text(encoding="utf-8").replace("{Press}", "{Other Press}"),
                   encoding="utf-8")
    rec = ctx.store.read_record("bib-1")
    ctx.store.write_record("bib-1", inputs=rec["inputs"],
                           outputs=ps.manifest(w, list(rec["outputs"])), result=rec["result"])
    links_before = steps.calls.count("links")
    units = _settle_and_run(ctx, run, steps)
    assert "outline" not in units and not any(u.startswith("write-") for u in units)
    assert steps.calls.count("links") > links_before


# --------------------------------------------------- describe kill windows


def _annotated_review(ctx, steps=None):
    steps = steps or FakeSteps()
    planned(ctx)
    found(ctx)
    steps.table()["verify"](ctx, {"n_domains": 2})
    steps.table()["merge"](ctx, {"n_domains": 2})
    annotated(ctx)
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s.pop("action", None)            # the annotators' action is settled
        ctx.store.save_state(s)
    return steps


def _plan(ctx):
    return facts(ctx).describe_plan


def _issue_describe(ctx):
    """Issue what decide names for Describe; returns the action."""
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        d = pl.decide(s, pl.gather_facts(ctx, s))
        assert d.kind == "agents" and all(u.startswith("describe-") for u in d.units), d
        action = pl.issue_units(ctx, s, d)
        s["action"] = action
        ctx.store.save_state(s)
    return action


def _complete(ctx, action):
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        ok = {u: pl.complete_unit(ctx, u, action["attempts"][u], state=s, action=action)
              for u in action["units"]}
        s.pop("action", None)
        ctx.store.save_state(s)
    return ok


def test_a_web_works_describe_unit_runs_from_issue_to_accepted_record(rv):
    """The harness's web works (the sixth record of each domain) are the only
    works Describe gets: a batch of them, a manifest of captures, an index
    entry with the span the describer copied from the capture."""
    w, _ws, _run, ctx = rv
    _annotated_review(ctx)
    [ids] = _plan(ctx).new
    assert len(ids) == 2
    action = _issue_describe(ctx)
    manifest = json.loads((w / rd.manifest_rel(1)).read_text(encoding="utf-8"))
    assert [e["id"] for e in manifest["works"]] == sorted(ids)
    for e in manifest["works"]:
        assert "abstract" not in e and e["web"]["capture_path"].startswith(f"{RESEARCH}/captures-")
        assert e["basis_sha256"] == e["web"]["capture_sha256"]
    brief = (w / "intermediate_files" / "briefs" / "describe-1.md").read_text(encoding="utf-8")
    assert "abstract" not in brief.lower()
    describer(w, "describe-1", action["attempts"]["describe-1"])
    assert _complete(ctx, action) == {"describe-1": True}
    assert indexed(w) == set(ids)
    for cid in ids:
        entry = rd.described(w, {cid})[cid]
        assert entry["web_span"] == [WEB_SPAN] and entry["abstained"] is False
        assert entry["basis_sha256"] in {e["basis_sha256"] for e in manifest["works"]}
    assert _plan(ctx) == pl.DescribePlan()


def test_a_review_of_works_with_abstracts_runs_no_describer(rv):
    w, _ws, _run, ctx = rv
    steps = _annotated_review(ctx, FakeSteps(web=()))
    assert _plan(ctx) == pl.DescribePlan() and not (w / rd.DESCRIBE_DIR).exists()
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        d = pl.decide(s, pl.gather_facts(ctx, s))
        assert not (d.kind == "agents" and any(u.startswith("describe-") for u in d.units)), d
    steps.table()["bib"](ctx, {"n_domains": 2})
    steps.table()["links"](ctx, {"n_domains": 2})
    f = facts(ctx)
    assert f.research_ok == {1, 2} and f.links_ok and f.describe_plan == pl.DescribePlan()


def test_kill_after_registration_before_manifest(rv):
    """The batch is registered and saved, then the issue dies: the next
    decision reissues it, and the issue writes its manifest then."""
    w, _ws, _run, ctx = rv
    _annotated_review(ctx)
    [ids] = _plan(ctx).new
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s["describe_batches"] = {"1": {"ids": list(ids), "manifest_sha256": None,
                                       "attempts": 0, "report_failures": 0}}
        ctx.store.save_state(s)
    assert not (w / rd.manifest_rel(1)).exists()
    assert _plan(ctx) == pl.DescribePlan(reissue=(1,))
    action = _issue_describe(ctx)
    assert action["units"] == ["describe-1"]
    saved = state(w)["describe_batches"]["1"]["manifest_sha256"]
    assert saved == ps.sha256_file(w / rd.manifest_rel(1))
    describer(w, "describe-1", action["attempts"]["describe-1"])
    assert _complete(ctx, action) == {"describe-1": True}
    assert _plan(ctx) == pl.DescribePlan()


def test_kill_after_manifest_before_hash_saved(rv):
    """The manifest reached the disk, the hash did not reach state: the issue
    adopts a file with the right bytes and rewrites one with other bytes."""
    w, _ws, _run, ctx = rv
    _annotated_review(ctx)
    [ids] = _plan(ctx).new
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s["describe_batches"] = {"1": {"ids": list(ids), "manifest_sha256": None,
                                       "attempts": 0, "report_failures": 0}}
        ctx.store.save_state(s)
    need = st.describe_needed(ctx, 2)
    obj = rd.manifest(need, list(ids), 1)
    path = w / rd.manifest_rel(1)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(rd.manifest_bytes(obj))
    good = ps.sha256_file(path)
    _issue_describe(ctx)
    assert state(w)["describe_batches"]["1"]["manifest_sha256"] == good
    # Other bytes left by a killed issue are rewritten (nothing was issued from them).
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s.pop("action", None)
        s["describe_batches"]["1"]["manifest_sha256"] = None
        ctx.store.save_state(s)
    path.write_text('{"half": ', encoding="utf-8")
    _issue_describe(ctx)
    assert ps.sha256_file(path) == good
    assert state(w)["describe_batches"]["1"]["manifest_sha256"] == good


def test_output_without_report_fails_the_attempt(rv):
    w, _ws, _run, ctx = rv
    _annotated_review(ctx)
    action = _issue_describe(ctx)
    describer(w, "describe-1", action["attempts"]["describe-1"])
    (w / PIPE / "reports" / "describe-1.json").unlink()
    assert _complete(ctx, action) == {"describe-1": False}
    assert rejections(w)[-1] == ("describe-1", "no report file")
    b = state(w)["describe_batches"]["1"]
    assert b["attempts"] == 1 and b["report_failures"] == 1
    assert indexed(w) == set()
    assert ps.Store(w).read_record("describe-1") is None
    assert _plan(ctx) == pl.DescribePlan(reissue=(1,))


@pytest.mark.parametrize("counts", [None, (0, 99)])
def test_a_report_needs_no_counts_and_old_counts_are_ignored(rv, counts):
    """PL-87: the describer reports no counts; a report from an older
    brief that still carries them (wrong ones here) is accepted on the
    output's per-work checks, and nothing compares them."""
    w, _ws, _run, ctx = rv
    _annotated_review(ctx)
    action = _issue_describe(ctx)
    describer(w, "describe-1", action["attempts"]["describe-1"])
    rpath = w / PIPE / "reports" / "describe-1.json"
    rep = json.loads(rpath.read_text(encoding="utf-8"))
    assert "described" not in rep and "abstained" not in rep
    if counts:
        rep["described"], rep["abstained"] = counts
        rpath.write_text(json.dumps(rep), encoding="utf-8")
    assert _complete(ctx, action) == {"describe-1": True}
    assert not [e for e in journal(w) if e.get("event") == "describe_count_mismatch"]
    rec = ps.Store(w).read_record("describe-1")
    assert len(indexed(w)) == sum(rec["result"]["counted"])
    assert _plan(ctx) == pl.DescribePlan()


def test_invalid_report_restart_second_attempt(rv):
    """A report that names another output path fails attempt 1; the
    second attempt reads the same manifest, carries the retry note and is
    accepted."""
    w, _ws, _run, ctx = rv
    _annotated_review(ctx)
    action = _issue_describe(ctx)
    describer(w, "describe-1", action["attempts"]["describe-1"])
    rpath = w / PIPE / "reports" / "describe-1.json"
    rep = json.loads(rpath.read_text(encoding="utf-8"))
    rep["output_path"] = str(w / "elsewhere.json")
    rpath.write_text(json.dumps(rep), encoding="utf-8")
    assert _complete(ctx, action) == {"describe-1": False}
    assert "output_path" in rejections(w)[-1][1]
    manifest = (w / rd.manifest_rel(1)).read_bytes()
    action = _issue_describe(ctx)
    assert action["attempts"] == {"describe-1": "describe-1-2"}
    brief = (w / "intermediate_files" / "briefs" / "describe-1.md").read_text(encoding="utf-8")
    assert pl.briefs.RETRY_NOTE in brief
    assert (w / rd.manifest_rel(1)).read_bytes() == manifest
    describer(w, "describe-1", "describe-1-2")
    assert _complete(ctx, action) == {"describe-1": True}
    rec = ps.Store(w).read_record("describe-1")
    assert rec["result"]["attempt"] == "describe-1-2" and rec["result"]["failed"] == []
    assert rd.manifest_rel(1) in rec["inputs"]
    assert _plan(ctx) == pl.DescribePlan()


def test_late_old_attempt_report_rejected(rv):
    w, _ws, _run, ctx = rv
    _annotated_review(ctx)
    first = _issue_describe(ctx)
    # Attempt 1 wrote its output and died before its report.
    describer(w, "describe-1", "describe-1-1")
    (w / PIPE / "reports" / "describe-1.json").unlink()
    assert _complete(ctx, first) == {"describe-1": False}
    out = w / rd.output_rel(1)
    second = _issue_describe(ctx)
    # The reissue set attempt 1's output aside: attempt 2 cannot pass it off
    # as its own by writing only a report.
    assert not out.exists()
    assert (w / PIPE / "stale" / "describe-1-2" / rd.output_rel(1)).is_file()
    sha = state(w)["describe_batches"]["1"]["manifest_sha256"]
    write_json(w / PIPE / "reports" / "describe-1.json", {
        "attempt": "describe-1-2", "output_path": str(out), "manifest_sha256": sha})
    assert _complete(ctx, second) == {"describe-1": False}
    assert "missing" in rejections(w)[-1][1]
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s["describe_batches"]["1"]["attempts"] = 1
        ctx.store.save_state(s)
    second = _issue_describe(ctx)
    # Attempt 1's agent finishes late: its report names its own attempt.
    describer(w, "describe-1", "describe-1-1")
    assert _complete(ctx, second) == {"describe-1": False}
    assert "attempt" in rejections(w)[-1][1]
    assert indexed(w) == set()
    # A report for this attempt that names another manifest is refused too.
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s["describe_batches"]["1"]["attempts"] = 1
        ctx.store.save_state(s)
    third = _issue_describe(ctx)
    describer(w, "describe-1", third["attempts"]["describe-1"], manifest_sha="0" * 64)
    assert _complete(ctx, third) == {"describe-1": False}
    assert "manifest_sha256" in rejections(w)[-1][1]
    assert state(w)["describe_batches"]["1"]["attempts"] == 2


def test_a_manifest_changed_after_issue_fails_the_attempt(rv):
    w, _ws, _run, ctx = rv
    _annotated_review(ctx)
    action = _issue_describe(ctx)
    describer(w, "describe-1", action["attempts"]["describe-1"])
    path = w / rd.manifest_rel(1)
    path.write_bytes(path.read_bytes() + b" ")
    assert _complete(ctx, action) == {"describe-1": False}
    assert indexed(w) == set()
    assert state(w)["describe_batches"]["1"]["report_failures"] == 1


def test_a_batch_whose_manifest_cannot_be_issued_twice_blocks_not_loops(rv, monkeypatch):
    w, _ws, run, ctx = rv
    _annotated_review(ctx)

    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(rd, "issue_manifest", broken)
    pl.run_worker(ctx, run, steps=FakeSteps().table())
    done = state(w)["done"]
    assert done["status"] == "blocked" and "describe-1" in done["reason"]
    failed = [e for e in journal(w) if e["event"] == "describe_manifest_failed"]
    assert len(failed) == 2 and "disk full" in failed[0]["error"]


# ------------------------------------------------------------- migration


def _per_domain_review(ctx):
    """A review researched by the per-domain protocol and written: records
    of every stage, a v1 annotate record, no research_version."""
    w = ctx.workdir
    researched(ctx)
    written(ctx)
    store = ctx.store
    for n in (1, 2):
        rec = store.read_record(f"annotate-{n}")
        store.write_record(f"annotate-{n}", inputs=rec["inputs"], outputs=rec["outputs"],
                           result={k: v for k, v in rec["result"].items()
                                   if k != "annotations_version"})
    for unit in ("gaps", "barrier", "refs", "check", "assemble-1"):
        store.write_record(unit, inputs={}, outputs={}, result={"step_status": "ok"})
    with store.state_lock():
        s = store.load_state()
        s.pop("research_version", None)
        s["broadened"] = ["find-2"]
        s["attempts"].update({"find-2": 2, "annotate-1": 1, "write-1": 1, "assemble-1": 1})
        s["flags"] = {"build_done": True}
        if isinstance(s.get("action"), dict):
            s["action"]["settled"] = True                      # its agents are back
        s.update(fix_round=1, blocking_history=[["a"]], step_counts={"refs": 1},
                 phase="Check")
        store.save_state(s)
    return w


RETIRED = {"annotate-1", "annotate-2", "describe-1", "bib-1", "bib-2", "bib", "links", "gaps",
           "barrier", "outline", "write-1", "write-2", "refs", "check", "assemble-1"}


def test_retirement_interrupted_midway_completes(rv, monkeypatch):
    w, _ws, _run, ctx = rv
    _per_domain_review(ctx)
    real = ps.Store.drop_record
    calls = []

    def dies(self, unit):
        calls.append(unit)
        if len(calls) == 3:
            raise KeyboardInterrupt("killed")
        return real(self, unit)

    monkeypatch.setattr(ps.Store, "drop_record", dies)
    with pytest.raises(KeyboardInterrupt):
        st.retire_pre_merge_units(ctx)
    s = state(w)
    assert s["retiring"] is True and "research_version" not in s and s["phase"] == "Research"
    monkeypatch.setattr(ps.Store, "drop_record", real)
    dropped = st.retire_pre_merge_units(ctx)
    assert set(dropped) == RETIRED - set(calls[:2])
    s = state(w)
    assert s["research_version"] == st.RESEARCH_VERSION and "retiring" not in s
    assert not any(ps.Store(w).read_record(u) for u in RETIRED)
    assert st.retire_pre_merge_units(ctx) is None          # once


def test_a_leftover_retiring_flag_is_popped_after_the_version(rv):
    w, ws, _run, ctx = rv
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s["retiring"] = True
        ctx.store.save_state(s)
    assert s["research_version"] == st.RESEARCH_VERSION
    pl.init_run(w, ws, NAME)
    assert "retiring" not in state(w)


def test_part1_review_resumes_from_merge_with_broaden_history(rv):
    w, ws, _run, ctx = rv
    _per_domain_review(ctx)
    run2 = pl.init_run(w, ws, NAME)
    steps = FakeSteps()
    pl.run_worker(fake_ctx(w, ws), run2, steps=steps.table())
    s = state(w)
    assert s["research_version"] == st.RESEARCH_VERSION
    assert s["action"]["units"] == ["annotate-1", "annotate-2"] and s["phase"] == "Research"
    assert s["broadened"] == ["find-2"] and s["attempts"]["find-2"] == 2
    assert s["attempts"]["annotate-1"] == 1                   # issued afresh after the reset
    assert "fix_round" not in s and "blocking_history" not in s and "step_counts" not in s
    assert not s["flags"].get("build_done")
    for unit in ("plan", "find-1", "find-2", "verify-1", "verify-2", "merge"):
        assert ps.Store(w).read_record(unit) is not None, unit
    [e] = [e for e in journal(w) if e["event"] == "pre_merge_units_retired"]
    assert set(e["dropped"]) == RETIRED
    # Driven on, it reaches published.
    agents = default_agents()
    for _ in range(12):
        s = state(w)
        if s.get("ready_to_publish") or s.get("done"):
            break
        for unit in s["action"]["units"]:
            agents[unit.split("-")[0]](w, unit, s["action"]["attempts"][unit])
        with ps.Store(w).state_lock():
            s = state(w)
            s["action"]["settled"] = True
            ps.Store(w).save_state(s)
        pl.run_worker(fake_ctx(w, ws), run2, steps=steps.table())
    assert state(w)["ready_to_publish"] is True


def test_an_unsettled_v1_action_defers_retirement_until_it_settles(rv):
    """A v1 annotate action still out: nothing is retired and no annotator is
    issued while it is out; once it settles, retirement runs and its report
    is never adopted."""
    w, _ws, run, ctx = rv
    _per_domain_review(ctx)
    a = {"id": 7, "kind": "agents", "phase": "Research", "units": ["annotate-1"],
         "attempts": {"annotate-1": "a1-old"}, "agents": [], "settled": False}
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s["action"] = a
        s["owner"] = run
        ctx.store.save_state(s)
    records = sorted(p.name for p in (w / PIPE / "records").glob("*.json"))
    assert st.retire_pre_merge_units(ctx) is None
    pl.run_worker(fake_ctx(w, w.parent.parent), run, steps=FakeSteps().table())
    s = state(w)
    assert s["action"] == a and "research_version" not in s and "retiring" not in s
    assert sorted(p.name for p in (w / PIPE / "records").glob("*.json")) == records
    assert not [e for e in journal(w) if e["event"] == "pre_merge_units_retired"]
    annotator(w, "annotate-1", "a1-old")
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s["action"]["settled"] = True
        ctx.store.save_state(s)
    pl.run_worker(fake_ctx(w, w.parent.parent), run, steps=FakeSteps().table())
    s = state(w)
    assert s["research_version"] == st.RESEARCH_VERSION
    assert [e for e in journal(w) if e["event"] == "pre_merge_units_retired"]
    rec = ps.Store(w).read_record("annotate-1")
    assert rec is None or rec["result"].get("attempt") != "a1-old"


def test_v1_action_report_not_adopted(rv):
    """An annotate action out when the review was retired: its report is
    never adopted, whether retirement clears the action (an old review) or
    the protocol check refuses it (an action without protocol 2)."""
    w, ws, _run, ctx = rv
    planned(ctx)
    found(ctx)
    FakeSteps().table()["verify"](ctx, {"n_domains": 2})
    FakeSteps().table()["merge"](ctx, {"n_domains": 2})
    for version in (None, 2):
        a = issue(ctx, ["annotate-1"])
        annotator(w, "annotate-1", a["attempts"]["annotate-1"])
        with ctx.store.state_lock():
            s = ctx.store.load_state()
            del s["action"]["protocol"]
            s["action"]["settled"] = True
            if version is None:
                s.pop("research_version", None)
            ctx.store.save_state(s)
        run2 = pl.init_run(w, ws, NAME)
        pl.run_worker(fake_ctx(w, ws), run2, steps=FakeSteps().table())
        assert ps.Store(w).read_record("annotate-1") is None, version
    assert rejections(w)[-1] == ("annotate-1",
                                 "the action was issued by an older pipeline protocol")


def test_deliver_started_resumes_without_works_links_or_ids(rv):
    """A review whose Deliver had begun before the switch is not retired: its
    Research files may be gone, and it publishes from its records."""
    w, ws, run, ctx = rv
    steps = FakeSteps()
    agents = default_agents()
    for _ in range(12):
        pl.run_worker(ctx, run, steps=steps.table())
        s = state(w)
        if s.get("ready_to_publish"):
            break
        for unit in s["action"]["units"]:
            agents[unit.split("-")[0]](w, unit, s["action"]["attempts"][unit])
        with ps.Store(w).state_lock():
            s = state(w)
            s["action"]["settled"] = True
            ps.Store(w).save_state(s)
    assert state(w)["flags"].get("split_done")
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s.pop("research_version", None)
        s.pop("ready_to_publish", None)
        s["flags"].pop("rendered_done", None)
        ctx.store.save_state(s)
    for rel in (rm.WORKS_REL, rm.LINKS_REL):
        (w / rel).unlink()
    for p in (w / RESEARCH / "describe" / "index").glob("*.json"):
        p.unlink()
    records = sorted(p.name for p in (w / PIPE / "records").glob("*.json"))
    assert st.retire_pre_merge_units(ctx) is None
    run2 = pl.init_run(w, ws, NAME)
    pl.run_worker(fake_ctx(w, ws), run2, steps=steps.table())
    s = state(w)
    assert "done" not in s and s["ready_to_publish"] is True
    assert "research_version" not in s
    kept = sorted(p.name for p in (w / PIPE / "records").glob("*.json"))
    assert set(records) <= set(kept)



# ------------------------------------------------- Research v2 -> v3


def _drive(w, ws, run, steps, until=lambda s: bool(s.get("ready_to_publish")), rounds=14):
    """Run the worker and the default agents until ``until(state)``."""
    agents = default_agents()
    for _ in range(rounds):
        pl.run_worker(fake_ctx(w, ws), run, steps=steps.table())
        s = state(w)
        if until(s) or s.get("done"):
            return s
        for unit in s["action"]["units"]:
            agents[unit.split("-")[0]](w, unit, s["action"]["attempts"][unit])
        with ps.Store(w).state_lock():
            s = state(w)
            s["action"]["settled"] = True
            ps.Store(w).save_state(s)
    return state(w)


def _as_v2(ctx):
    """The review as Research v2 left it: version 2, Verify's and Merge's
    records of their older versions, Describe's batch state."""
    store = ctx.store
    for unit in ("verify-1", "verify-2", "merge"):
        rec = store.read_record(unit)
        if rec is not None:
            key = "merge_version" if unit == "merge" else "verify_version"
            store.write_record(unit, inputs=rec["inputs"], outputs=rec["outputs"],
                               result={**rec["result"], key: rec["result"][key] - 1})
    with store.state_lock():
        s = store.load_state()
        s["research_version"] = 2
        s.setdefault("describe_batches", {}).setdefault(
            "9", {"ids": ["x" * 64], "manifest_sha256": "f" * 64, "attempts": 1,
                  "report_failures": 0})
        s["describe_id_attempts"] = {"x" * 64: 1}
        if isinstance(s.get("action"), dict):
            s["action"]["settled"] = True
        store.save_state(s)


V2_RETIRED_STATE = ("describe_batches", "describe_id_attempts", "fix_round", "step_counts")


@pytest.mark.parametrize("stage", ["annotation", "outline", "build"])
def test_a_v2_review_reruns_research_from_verify_and_merge(rv, stage):
    """A review researched by Research v2 and stopped at annotation, after the
    outline or after Build: its annotate, describe, bib, links and later
    records and Describe's batch state go; Verify and Merge are stale by
    their own versions; driven on, it reaches published."""
    w, ws, _run, ctx = rv
    steps = FakeSteps()
    if stage == "annotation":
        planned(ctx)
        found(ctx)
        steps.table()["verify"](ctx, {"n_domains": 2})
        steps.table()["merge"](ctx, {"n_domains": 2})
        annotated(ctx)
    else:
        researched(ctx, steps=steps)
        if stage == "outline":
            outlined(ctx)
        else:
            written(ctx)
            steps.table()["build"](ctx, {"title": "T"})
            for unit in ("gaps", "barrier", "refs", "check", "assemble-1"):
                ctx.store.write_record(unit, inputs={}, outputs={}, result={"step_status": "ok"})
            with ctx.store.state_lock():
                s = ctx.store.load_state()
                s["flags"] = {"build_done": True}
                s.update(fix_round=1, step_counts={"refs": 1}, phase="Check")
                ctx.store.save_state(s)
    _as_v2(ctx)
    before = {p.stem for p in (w / PIPE / "records").glob("*.json")}
    dropped = set(st.retire_pre_merge_units(ctx))
    assert dropped == {u for u in before if u.split("-")[0] in (
        "annotate", "describe", "bib", "links", "gaps", "barrier", "overrides", "outline",
        "write", "refs", "check", "assemble")}
    assert {"annotate-1", "annotate-2"} <= dropped
    if stage != "annotation":
        assert {"describe-1", "links", "bib-1", "bib-2"} <= dropped
    s = state(w)
    assert s["research_version"] == st.RESEARCH_VERSION == 3 and s["phase"] == "Research"
    assert not any(k in s for k in V2_RETIRED_STATE)
    assert not s.get("flags", {}).get("build_done")
    for unit in ("plan", "find-1", "find-2", "verify-1", "verify-2", "merge"):
        assert ps.Store(w).read_record(unit) is not None, unit
    assert st.retire_pre_merge_units(ctx) is None                   # once
    run2 = pl.init_run(w, ws, NAME)
    s = _drive(w, ws, run2, steps)
    assert s.get("ready_to_publish") is True, s.get("done")
    assert steps.calls.count("verify") >= 1 and "merge" in steps.calls
    assert st.verify_current(ctx, 1) and st.merge_current(ctx, 2)
    [e] = [e for e in journal(w) if e["event"] == "pre_merge_units_retired"]
    assert set(e["dropped"]) == dropped


def test_a_v2_review_past_deliver_finishes_on_its_old_files(rv):
    """A v2 review whose Deliver had begun (its split flag): nothing is
    retired, and it reaches the publish point on its records."""
    w, ws, run, ctx = rv
    steps = FakeSteps()
    s = _drive(w, ws, run, steps, until=lambda s: bool(s.get("flags", {}).get("split_done")))
    assert s["flags"].get("split_done")                             # Deliver has begun
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s["research_version"] = 2
        s.pop("ready_to_publish", None)
        s["flags"].pop("rendered_done", None)
        ctx.store.save_state(s)
    records = sorted(p.name for p in (w / PIPE / "records").glob("*.json"))
    assert st.retire_pre_merge_units(ctx) is None
    run2 = pl.init_run(w, ws, NAME)
    s = _drive(w, ws, run2, steps)
    assert "done" not in s and s["ready_to_publish"] is True
    assert s["research_version"] == 2
    assert set(records) <= {p.name for p in (w / PIPE / "records").glob("*.json")}
    assert not [e for e in journal(w) if e["event"] == "pre_merge_units_retired"]


def test_a_v2_review_with_a_deliver_intent_and_no_flag_is_not_retired(rv, monkeypatch):
    """Deliver has begun when a deliver-intent verifies, before any Deliver
    flag was saved (the split may already have moved files): nothing is
    retired."""
    w, _ws, _run, ctx = rv
    researched(ctx)
    outlined(ctx)
    _as_v2(ctx)
    assert not state(w).get("flags", {}).get("split_done")
    records = sorted(p.name for p in (w / PIPE / "records").glob("*.json"))
    monkeypatch.setattr(st, "intent_verifies", lambda _ctx: True)
    assert st.retire_pre_merge_units(ctx) is None
    assert state(w)["research_version"] == 2
    assert sorted(p.name for p in (w / PIPE / "records").glob("*.json")) == records

def test_a_late_report_of_a_v2_annotate_attempt_is_not_adopted(rv):
    """A v2 annotate action still out at the upgrade: retirement waits for it
    to settle, then drops the action, so its report is never adopted."""
    w, ws, run, ctx = rv
    planned(ctx)
    found(ctx)
    FakeSteps().table()["verify"](ctx, {"n_domains": 2})
    FakeSteps().table()["merge"](ctx, {"n_domains": 2})
    a = issue(ctx, ["annotate-1", "annotate-2"])
    _as_v2(ctx)
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s["action"]["settled"] = False
        s["owner"] = run
        ctx.store.save_state(s)
    assert st.retire_pre_merge_units(ctx) is None                   # its agents are out
    for unit in ("annotate-1", "annotate-2"):
        annotator(w, unit, a["attempts"][unit])                     # the late reports
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s["action"]["settled"] = True
        ctx.store.save_state(s)
    pl.run_worker(fake_ctx(w, ws), run, steps=FakeSteps().table())
    s = state(w)
    assert s["research_version"] == st.RESEARCH_VERSION
    for unit in ("annotate-1", "annotate-2"):
        rec = ps.Store(w).read_record(unit)
        assert rec is None or rec["result"].get("attempt") != a["attempts"][unit]
    assert not [e for e in journal(w) if e["event"] == "unit_complete"
                and e.get("attempt") in a["attempts"].values()]


# ------------------------------------------------- the planner's brief


def test_planner_brief_end_to_end_lists_reconciled_shared_works(rv):
    """Through the worker: a work two domains keep reaches the outline brief
    once, under its key, with both bibliography files; a work one domain
    drops after Merge joined it does not."""
    w, _ws, run, ctx = rv
    steps = FakeSteps(same={(2, 1): (1, 1), (2, 2): (1, 2)})
    agents = default_agents()

    def annotate(w_, unit, attempt):
        # Domain 2 drops the second shared work: links reconcile it away.
        annotator(w_, unit, attempt, drop=("author2x22020",) if unit == "annotate-2" else ())

    agents["annotate"] = annotate
    for _ in range(8):
        pl.run_worker(ctx, run, steps=steps.table())
        s = state(w)
        if s["action"]["units"] == ["outline"]:
            break
        for unit in s["action"]["units"]:
            agents[unit.split("-")[0]](w, unit, s["action"]["attempts"][unit])
        with ps.Store(w).state_lock():
            s = state(w)
            s["action"]["settled"] = True
            ps.Store(w).save_state(s)
    assert state(w)["action"]["units"] == ["outline"]
    works = json.loads((w / rm.WORKS_REL).read_text(encoding="utf-8"))["works"]
    joined = [x for x in works if len({m["domain"] for m in x["members"]}) == 2]
    assert len(joined) == 2                                   # Merge joined both
    [linked] = json.loads((w / rm.LINKS_REL).read_text(encoding="utf-8"))["works"]
    assert linked["domains"] == [1, 2]
    brief = (w / "intermediate_files" / "briefs" / "outline.md").read_text(encoding="utf-8")
    assert brief.count("In literature-domain-1.bib, literature-domain-2.bib.") == 1
    assert f"- `{linked['key']}`: " in brief
    dropped = next(x["key"] for x in joined if x["key"] != linked["key"])
    assert f"`{dropped}`" not in brief
    synthesis_planner(w, state(w)["action"]["attempts"]["outline"])


def test_outline_links_failing_blocks_with_its_reason_not_a_crash(rv, monkeypatch):
    """Build's dry dedupe for the outline brief fails while the links step
    runs: the links step fails with that reason and the review blocks; the
    worker never reaches an outline brief it cannot write."""
    w, _ws, run, ctx = rv
    steps = FakeSteps()
    planned(ctx)
    found(ctx)
    steps.table()["verify"](ctx, {"n_domains": 2})
    steps.table()["merge"](ctx, {"n_domains": 2})
    annotated(ctx)
    described(ctx)
    steps.table()["bib"](ctx, {"n_domains": 2})
    with ctx.store.state_lock():
        s = ctx.store.load_state()
        s.pop("action", None)
        ctx.store.save_state(s)

    def refuses(_ctx):
        raise ValueError("dedupe refused the domain bibs")

    monkeypatch.setattr(st, "outline_links", refuses)
    pl.run_worker(ctx, run, steps=steps.table())
    done = state(w)["done"]
    assert done["status"] == "blocked" and "dedupe refused the domain bibs" in done["reason"]
    assert "outline" not in state(w).get("issued", {})


@pytest.mark.parametrize("edit, why", [
    (lambda ann: ann["overview"].update(NOTABLE_GAPS="Thin. COMMENT: forged."),
     "overview NOTABLE_GAPS holds 'COMMENT:'"),
    (lambda ann: ann["positions"][0].update(name="Views: 3 works - trick"),
     "does not read back unchanged"),
])
def test_an_annotate_unit_with_a_forged_overview_label_or_a_split_name_is_refused(rv, edit, why):
    """The harness case: the annotate unit from issue to record. An overview
    that holds a label code writes, or a position name its KEY_POSITIONS
    line would split, is refused; the same file without it is accepted."""
    w, ws, _run, ctx = rv
    planned(ctx)
    found(ctx)
    FakeSteps().table()["verify"](ctx, {"n_domains": 2})
    FakeSteps().table()["merge"](ctx, {"n_domains": 2})
    a = issue(ctx, ["annotate-1"])
    attempt = a["attempts"]["annotate-1"]
    annotator(w, "annotate-1", attempt)
    path = w / "intermediate_files" / "research" / "annotations-1.json"
    good = json.loads(path.read_text(encoding="utf-8"))
    bad = json.loads(json.dumps(good))
    edit(bad)
    path.write_text(json.dumps(bad), encoding="utf-8")
    assert not pl.complete_unit(ctx, "annotate-1", attempt)
    assert why in rejections(w)[-1][1]
    path.write_text(json.dumps(good), encoding="utf-8")
    assert pl.complete_unit(ctx, "annotate-1", attempt), rejections(w)
