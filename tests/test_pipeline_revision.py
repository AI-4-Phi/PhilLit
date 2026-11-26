"""End-to-end tests of the pipeline's revision mode (R8, R12, R13):
``revision-check`` and ``revision-publish`` on a revised review.

The delivered review is made the real way: a whole review run in place by
the pipeline (real steps, ScriptSim in place of the wrapped scripts, the
real ``workdir.py init`` and ``publish``), then the real ``workdir.py
revise``, which copies the delivered review's ``intermediate_files/``,
pipeline records and state included. The original run settles a year
conflict in its first fix round, so the revision's check must not block on
it again.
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
    NAME, PIPE, SCRIPTS, TOPIC, RealSteps, ScriptSim, answer, assembler, default_agents, fin,
    fixture, inline_ensure, pl, play, ps, real_ctx, st, state,
)

NEW = f"{NAME}-r2"
NOTE = "Tighten the second section's claims about deference."


def workdir_cli(ws: Path, *args) -> dict:
    proc = subprocess.run([sys.executable, str(SCRIPTS / "workdir.py"), *args], cwd=str(ws),
                          env=dict(os.environ), capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


def year_settling_assembler(w, unit, attempt):
    data = json.loads((w / st.FINDINGS_PATH).read_text(encoding="utf-8"))
    left = [{"finding": f["finding"], "reason": "2019 is the issue year"}
            for f in data["blocking"] if f["source"] == "year"]
    assembler(w, unit, attempt, left=left)


@pytest.fixture(params=["workflow", "legacy"])
def revised(request, tmp_path, monkeypatch):
    """(workspace, the revision's folder): a review delivered in place, then
    ``workdir.py revise``. "legacy": a review delivered by the skill before
    the workflow, which has no ``pipeline/`` folder, no briefs and no
    ``tier-overrides.md``."""
    monkeypatch.setattr(st.shutil, "which", lambda name: None)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PHILLIT_WORKDIR", "inplace")
    ws = tmp_path / "ws"
    ws.mkdir()
    w = Path(workdir_cli(ws, "init", NAME)["workdir"])
    (w / "task-progress.md").write_text("# Progress\n", encoding="utf-8")
    run = pl.init_run(w, ws, NAME, topic=TOPIC)
    sim = ScriptSim(w)
    sim.dedupe_answer = fixture("dedupe_year_conflict")
    ensure = inline_ensure(w, ws, RealSteps(), ctx_factory=lambda: real_ctx(w, ws, sim))
    agents = default_agents(assemble=year_settling_assembler)
    reply, settled = None, 0
    for _ in range(40):
        reply = pl.cmd_next(w, run, settled, ensure=ensure, timeout=2.0, poll=0.01)
        if reply["action"] == "agents":
            settled = play(w, agents)
        elif reply["action"] == "done":
            break
    assert reply["status"] == "published", reply
    if request.param == "legacy":
        import shutil
        for rel in ("intermediate_files/pipeline", "intermediate_files/briefs"):
            shutil.rmtree(w / rel)
        for rel in ("intermediate_files/tier-overrides.md", fin.RUN_SUMMARY_PATH,
                    fin.RUN_REPORT_PATH):
            (w / rel).unlink()
    out = workdir_cli(ws, "revise", NAME)
    assert out["revised_from"] == NAME and out["name"] == NEW
    w2 = Path(out["workdir"])
    if request.param == "workflow":
        # what revise carried over: the old run's state and records
        assert state(w2)["flags"]["rendered_done"] is True
        assert ps.Store(w2).read_record("deliver-intent") is not None
    else:
        assert not (w2 / PIPE).exists()
    return ws, w2


def sim_for(w2: Path) -> ScriptSim:
    return ScriptSim(w2, NEW)


def maker(sim: ScriptSim):
    return lambda w, ws, name: real_ctx(w, ws, sim, name)


def edit_prose(w2: Path, line: str) -> None:
    p = w2 / f"literature-review-{NEW}.md"
    head, sep, tail = p.read_text(encoding="utf-8").partition("\n## References\n")
    p.write_text(f"{head.rstrip()}\n\n{line}\n{sep}{tail}", encoding="utf-8")


def test_a_clean_revision_is_published_with_its_revision_line(revised):
    ws, w2 = revised
    edit_prose(w2, "A sentence the revision adds.")
    sim = sim_for(w2)
    out = pl.cmd_revision_check(w2, note=NOTE, workspace=ws, make=maker(sim))
    assert out == {"status": "clean", "blocking": [],
                   "findings_path": (w2 / st.FINDINGS_PATH).resolve().as_posix()}
    s = state(w2)
    assert s["revision"] == {"of": NAME, "note": NOTE}
    assert s["flags"] == {} and s["name"] == NEW
    assert ps.Store(w2).read_record("deliver-intent") is None
    # the checks ran on the revision's paths
    evidence = next(a for a in sim.argvs if Path(a[0]).name == "check_evidence.py")
    overrides = Path(evidence[evidence.index("--overrides") + 1])
    assert overrides == w2.resolve() / "intermediate_files" / "tier-overrides.md"
    rec = ps.Store(w2).read_record("check")
    assert "intermediate_files/tier-overrides.md" in rec["inputs"]
    assert "intermediate_files/literature-domain-1.bib" in rec["inputs"]
    assert "tier-overrides.md" not in rec["inputs"]
    assert sim.count("assemble_review.py") == sim.count("dedupe_bib.py") == 0
    assert sim.count("split_delivery.py") == 0

    res = pl.cmd_revision_publish(w2, workspace=ws, make=maker(sim))
    assert res["status"] == "published", res
    assert (w2 / "intermediate_files" / ".completed-review").is_file()
    md = Path(res["summary_path"]).read_text(encoding="utf-8")
    assert f"Revision of {NAME}: {NOTE}" in md.split("\n\n")[1]
    assert sim.count("split_delivery.py") == 0
    delivered = (ws / "reviews" / NEW / f"literature-review-{NEW}.md").read_text(encoding="utf-8")
    assert "A sentence the revision adds." in delivered


def test_a_blocking_finding_needs_a_fix_and_publish_refuses(revised):
    ws, w2 = revised
    sim = sim_for(w2)
    sim.quotes = answer("quotes_fail", 1)
    out = pl.cmd_revision_check(w2, note=NOTE, workspace=ws, make=maker(sim))
    assert out["status"] == "needs_fix"
    planted = [x for x in fixture("quotes_fail")[0].splitlines() if x.startswith("FAIL ")]
    assert out["blocking"] == planted
    findings = json.loads(Path(out["findings_path"]).read_text(encoding="utf-8"))
    assert [f["finding"] for f in findings["blocking"]] == planted
    res = pl.cmd_revision_publish(w2, workspace=ws, make=maker(sim))
    assert res["status"] == "refused" and "not clean and current" in res["error"]
    assert fin.read_outcome(ws, NEW) is None
    assert not (w2 / "intermediate_files" / ".completed-review").exists()


def test_an_edit_after_the_clean_check_makes_publish_refuse(revised):
    ws, w2 = revised
    sim = sim_for(w2)
    assert pl.cmd_revision_check(w2, note=NOTE, workspace=ws, make=maker(sim))["status"] == "clean"
    edit_prose(w2, "An edit nobody checked.")
    res = pl.cmd_revision_publish(w2, workspace=ws, make=maker(sim))
    assert res["status"] == "refused"
    assert fin.read_outcome(ws, NEW) is None
    assert ps.Store(w2).read_record("deliver-intent") is None
    # checking again makes it publishable
    assert pl.cmd_revision_check(w2, note=NOTE, workspace=ws, make=maker(sim))["status"] == "clean"
    assert pl.cmd_revision_publish(w2, workspace=ws, make=maker(sim))["status"] == "published"


def test_revision_publish_refuses_without_a_revision_check(revised):
    ws, w2 = revised
    res = pl.cmd_revision_publish(w2, workspace=ws, make=maker(sim_for(w2)))
    assert res["status"] == "refused" and "revision-check" in res["error"]


def test_revision_check_refuses_an_empty_note(revised):
    ws, w2 = revised
    res = pl.cmd_revision_check(w2, note="  ", workspace=ws, make=maker(sim_for(w2)))
    assert res["status"] == "refused"
    assert "revision" not in state(w2)


def test_revision_commands_refuse_while_a_publish_holds_the_lock(revised):
    ws, w2 = revised
    sim = sim_for(w2)
    before = state(w2)
    with ps._exclusive_lock(pl._publish_lock(w2), 0):
        out = pl.cmd_revision_check(w2, note=NOTE, workspace=ws, make=maker(sim))
        assert out == {"status": "refused", "error": pl.PUBLISH_BUSY}
        assert state(w2) == before and sim.calls == []
    assert pl.cmd_revision_check(w2, note=NOTE, workspace=ws, make=maker(sim))["status"] == "clean"
    with ps._exclusive_lock(pl._publish_lock(w2), 0):
        res = pl.cmd_revision_publish(w2, workspace=ws, make=maker(sim))
    assert res["status"] == "refused" and res["error"] == pl.PUBLISH_BUSY
    assert ps.Store(w2).read_record("deliver-intent") is None


def test_revision_publish_checks_again_under_the_lock(revised, monkeypatch):
    """An edit that lands after the last check but before the publish lock
    is taken is caught: the check is validated while the lock is held,
    immediately before the intent is written."""
    ws, w2 = revised
    sim = sim_for(w2)
    assert pl.cmd_revision_check(w2, note=NOTE, workspace=ws, make=maker(sim))["status"] == "clean"
    real = pl._publish_lock_held

    import contextlib

    @contextlib.contextmanager
    def late_edit(workdir, timeout=0.0):
        with real(workdir, timeout):
            edit_prose(w2, "An edit that raced the publish.")
            yield

    monkeypatch.setattr(pl, "_publish_lock_held", late_edit)
    res = pl.cmd_revision_publish(w2, workspace=ws, make=maker(sim))
    assert res["status"] == "refused" and "not clean and current" in res["error"]
    assert ps.Store(w2).read_record("deliver-intent") is None
    assert fin.read_outcome(ws, NEW) is None
