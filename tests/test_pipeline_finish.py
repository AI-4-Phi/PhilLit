"""Tests for pipeline_finish.py: the summary step, the Publish gate and
protocol, the outcome file and its reconciliation with what is on disk."""

import dataclasses
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "skills" / "literature-review" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import pipeline_finish as fin  # noqa: E402
import pipeline_steps as st  # noqa: E402
import pipeline_worker  # noqa: E402
import workdir as wd  # noqa: E402
from pipeline_store import sha256_file  # noqa: E402
from test_pipeline_summary import NAME, build_rich, make_ctx, record, write  # noqa: E402

PUBLISHED = {"mode": "local", "state": "published", "published_to": "reviews/demo",
             "files": 42, "bytes": 1234, "leftover": ["/tmp/x/demo"],
             "unproven": ["a local folder whose ownership could not be proven"]}


def ready(tmp_path):
    """A delivered review that may be published."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    review = f"literature-review-{NAME}.md"
    checked = {rel: sha256_file(ctx.workdir / to)
               for rel, to in ((review, review),
                               ("literature-domain-1.bib", "intermediate_files/literature-domain-1.bib"),
                               (f"literature-{NAME}.bib", f"intermediate_files/literature-{NAME}-merged.bib"))}
    review_hash = sha256_file(ctx.workdir / review)
    check = ctx.store.read_record("check")
    assert check["result"]["step_status"] == "ok" and check["result"]["blocking"] == []
    ctx.store.write_record("deliver-intent", inputs=checked, outputs={},
                           result={"review": review, "review_sha256": review_hash,
                                   "checker_digest": st.checker_digest(ctx),
                                   "check_sha256": st.check_identity(check)})
    docx = write(ctx, f"literature-review-{NAME}.docx", "docx bytes")
    ctx.store.write_record("render", inputs={},
                           outputs={docx.name: sha256_file(docx)},
                           result={"step_status": "ok", "built_from": review_hash, "lines": {}})
    assert fin.step_summary(ctx, outcome="ready", reason=None)["status"] == "ok"
    return ctx


# --------------------------------------------------------------- summary


def test_step_summary_writes_both_files_and_a_record(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    res = fin.step_summary(ctx, outcome="blocked", reason="r1")
    assert res["status"] == "ok"
    md = (ctx.workdir / fin.RUN_SUMMARY_PATH).read_text(encoding="utf-8")
    assert md.split("\n\n")[1] == "Blocked: r1"
    report = json.loads((ctx.workdir / fin.RUN_REPORT_PATH).read_text(encoding="utf-8"))
    assert report["outcome"] == "blocked" and report["reason"] == "r1"
    rec = ctx.store.read_record("summary")
    assert rec["result"]["outcome"] == "blocked"
    assert rec["outputs"][fin.RUN_SUMMARY_PATH] == sha256_file(ctx.workdir / fin.RUN_SUMMARY_PATH)
    digest = (ctx.workdir / fin.RUN_DIGEST_PATH).read_text(encoding="utf-8")
    assert digest.splitlines()[0].startswith("Blocked: r1 ")
    assert digest.splitlines()[-1] == f"Full report: {fin.RUN_SUMMARY_PATH}"
    assert rec["outputs"][fin.RUN_DIGEST_PATH] == sha256_file(ctx.workdir / fin.RUN_DIGEST_PATH)
    # any number of times; no temp file left
    assert fin.step_summary(ctx, outcome="ready", reason=None)["status"] == "ok"
    assert ctx.store.read_record("summary")["result"]["outcome"] == "ready"
    leftovers = [p.name for p in (ctx.workdir / "intermediate_files").iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


def test_step_summary_never_recreates_a_missing_folder(tmp_path):
    ctx = make_ctx(tmp_path)
    import shutil
    shutil.rmtree(ctx.workdir)
    res = fin.step_summary(ctx, outcome="stopped", reason="r")
    assert res["status"] == "crashed"
    assert not ctx.workdir.exists()


# --------------------------------------------------------- publish_ready


def test_publish_ready_passes_after_a_normal_deliver(tmp_path):
    assert fin.publish_ready(ready(tmp_path)) == []


def test_publish_ready_no_deliver_intent(tmp_path):
    ctx = ready(tmp_path)
    ctx.store.drop_record("deliver-intent")
    assert fin.publish_ready(ctx) == [
        "no deliver-intent record: Deliver has not started from a clean check"]


def test_publish_ready_checked_file_changed(tmp_path):
    ctx = ready(tmp_path)
    p = ctx.workdir / "intermediate_files" / "literature-domain-1.bib"
    p.write_text(p.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert fin.publish_ready(ctx) == ["literature-domain-1.bib changed after the clean check"]


def test_publish_ready_original_path_still_accepted(tmp_path):
    """A checked file not moved yet (or one Deliver does not move) is read
    at its original path."""
    ctx = ready(tmp_path)
    src = ctx.workdir / "intermediate_files" / "literature-domain-1.bib"
    (ctx.workdir / "literature-domain-1.bib").write_bytes(src.read_bytes())
    src.unlink()
    assert fin.publish_ready(ctx) == []


def test_publish_ready_one_expected_location_per_checked_file(tmp_path):
    """The relocated copy differs while the original still holds the checked
    bytes: the file at the relocated path is the one delivered, so refused."""
    ctx = ready(tmp_path)
    moved = ctx.workdir / "intermediate_files" / "literature-domain-1.bib"
    (ctx.workdir / "literature-domain-1.bib").write_bytes(moved.read_bytes())
    moved.write_text(moved.read_text(encoding="utf-8") + "% other\n", encoding="utf-8")
    assert fin.publish_ready(ctx) == ["literature-domain-1.bib changed after the clean check"]


def _add_checked(ctx, rel, digest):
    rec = ctx.store.read_record("deliver-intent")
    ctx.store.write_record("deliver-intent", inputs=dict(rec["inputs"], **{rel: digest}),
                           outputs={}, result=rec["result"])


def test_publish_ready_recorded_missing_must_be_missing_at_both_paths(tmp_path):
    ctx = ready(tmp_path)
    _add_checked(ctx, "literature-domain-3.bib", "missing")
    assert fin.publish_ready(ctx) == []
    write(ctx, "intermediate_files/literature-domain-3.bib", "@book{late, title={L}}\n")
    assert fin.publish_ready(ctx) == ["literature-domain-3.bib changed after the clean check"]
    (ctx.workdir / "intermediate_files" / "literature-domain-3.bib").unlink()
    write(ctx, "literature-domain-3.bib", "@book{late, title={L}}\n")
    assert fin.publish_ready(ctx) == ["literature-domain-3.bib changed after the clean check"]


def test_publish_ready_needs_a_check_record(tmp_path):
    ctx = ready(tmp_path)
    ctx.store.drop_record("check")
    assert fin.publish_ready(ctx) == [
        "no check record: nothing shows the delivered text was checked"]


@pytest.mark.parametrize("result", [
    {"step_status": "blocked", "blocking": ["FAIL q"]},
    {"step_status": "ok", "blocking": ["FAIL q"]},
    {"step_status": "crashed", "blocking": []},
])
def test_publish_ready_needs_a_clean_check(tmp_path, result):
    ctx = ready(tmp_path)
    rec = ctx.store.read_record("check")
    ctx.store.write_record("check", inputs=rec["inputs"], outputs={},
                           result=dict(rec["result"], **result))
    assert fin.publish_ready(ctx) == ["the check record is not clean"]


def test_publish_ready_needs_the_same_check(tmp_path):
    """A clean check that is not the one the deliver-intent was written
    from (here: a later round) is refused."""
    ctx = ready(tmp_path)
    rec = ctx.store.read_record("check")
    ctx.store.write_record("check", inputs=rec["inputs"], outputs={},
                           result=dict(rec["result"], round=rec["result"]["round"] + 1))
    assert fin.publish_ready(ctx) == [
        "the check record is not the clean check Deliver started from"]


def test_publish_ready_refuses_when_the_checker_code_changed(tmp_path):
    ctx = ready(tmp_path)
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in st.CHECKER_FILES:
        (scripts / name).write_bytes((SCRIPTS / name).read_bytes())
    ctx.scripts = scripts
    assert fin.publish_ready(ctx) == []
    lint = scripts / "lint_md.py"
    lint.write_text(lint.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    assert fin.publish_ready(ctx) == [fin.CHECKER_CHANGED]
    assert not fin.restart_clears(fin.publish_ready(ctx))


def test_publish_ready_needs_an_ok_render_record(tmp_path):
    ctx = ready(tmp_path)
    rec = ctx.store.read_record("render")
    ctx.store.write_record("render", inputs={}, outputs=rec["outputs"],
                           result=dict(rec["result"], step_status="blocked"))
    assert fin.publish_ready(ctx) == ["the DOCX/PDF step did not end ok"]
    ctx.store.drop_record("render")
    assert fin.publish_ready(ctx) == ["no render record: the DOCX/PDF step has not run"]


@pytest.mark.parametrize("how", ["replaced", "truncated", "deleted"])
def test_publish_ready_refuses_a_changed_rendered_file(tmp_path, how):
    ctx = ready(tmp_path)
    docx = ctx.workdir / f"literature-review-{NAME}.docx"
    if how == "replaced":
        docx.write_text("other docx", encoding="utf-8")
    elif how == "truncated":
        docx.write_bytes(docx.read_bytes()[:3])
    else:
        docx.unlink()
    assert fin.publish_ready(ctx) == [f"{docx.name} changed after it was built"]


def test_publish_ready_review_changed(tmp_path):
    ctx = ready(tmp_path)
    review = ctx.workdir / f"literature-review-{NAME}.md"
    review.write_text(review.read_text(encoding="utf-8") + "x", encoding="utf-8")
    reasons = fin.publish_ready(ctx)
    assert f"literature-review-{NAME}.md changed after the clean check" in reasons
    assert f"literature-review-{NAME}.md differs from the text the clean check read" in reasons
    assert "the DOCX/PDF were not built from the current review" in reasons


def test_publish_ready_render_from_other_text(tmp_path):
    ctx = ready(tmp_path)
    ctx.store.write_record("render", inputs={}, outputs={},
                           result={"step_status": "ok", "built_from": "0" * 64})
    assert fin.publish_ready(ctx) == ["the DOCX/PDF were not built from the current review"]


@pytest.mark.parametrize("flag", fin.DELIVER_FLAGS)
def test_publish_ready_flag_missing(tmp_path, flag):
    ctx = ready(tmp_path)
    state = ctx.store.load_state()
    state["flags"][flag] = False
    ctx.store.save_state(state)
    assert fin.publish_ready(ctx) == [f"Deliver is not finished: {flag} is not set"]


def test_publish_ready_worker_running(tmp_path, monkeypatch):
    ctx = ready(tmp_path)
    monkeypatch.setattr(pipeline_worker, "worker_running", lambda w: True)
    assert fin.publish_ready(ctx) == ["a pipeline worker is running for this review"]


def test_publish_ready_no_summary(tmp_path):
    ctx = ready(tmp_path)
    ctx.store.drop_record("summary")
    assert fin.publish_ready(ctx) == ["no summary record for a ready run"]


def test_publish_ready_blocked_summary_is_not_enough(tmp_path):
    ctx = ready(tmp_path)
    assert fin.summary_is_ready(ctx) is True
    fin.step_summary(ctx, outcome="blocked", reason="r")
    assert fin.summary_is_ready(ctx) is False
    assert fin.publish_ready(ctx) == ["no summary record for a ready run"]
    fin.step_summary(ctx, outcome="ready", reason=None)
    assert fin.summary_is_ready(ctx) is True


# ----------------------------------------------------------- step_publish


class FakePublish:
    """Stands in for workdir.py publish: notes the outcome file at call time,
    deletes the local folder like a local-mode publish, writes the marker."""

    def __init__(self, ctx, rc=0, payload=None, delete=True):
        self.ctx, self.rc, self.payload, self.delete = ctx, rc, payload or PUBLISHED, delete
        self.seen = None

    def __call__(self, ctx):
        import shutil
        self.seen = fin.read_outcome(ctx.workspace, ctx.name)
        if self.delete:
            dest = ctx.workspace / "reviews" / f"{ctx.name}-dest"
            shutil.copytree(ctx.workdir, dest)
            shutil.rmtree(ctx.workdir)
        return self.rc, json.dumps(self.payload, indent=2), ""


def local_ctx(tmp_path):
    """ready() with the folder outside reviews/ (local mode)."""
    ctx = ready(tmp_path)
    local = tmp_path / "state" / NAME
    local.parent.mkdir()
    ctx.workdir.rename(local)
    ctx.workdir = local
    ctx.store = type(ctx.store)(local)
    return ctx


def test_publish_writes_publishing_first_then_the_result(tmp_path):
    ctx = local_ctx(tmp_path)
    fake = FakePublish(ctx)
    res = fin.step_publish(ctx, run=fake)
    assert res["status"] == "ok"
    assert fake.seen["status"] == "publishing"
    assert fake.seen["summary"] == fin.RUN_SUMMARY_PATH
    out = fin.read_outcome(ctx.workspace, NAME)
    assert out["status"] == "published"
    assert out["publish"] == PUBLISHED           # leftover and unproven verbatim
    assert out["destination"] == f"reviews/{NAME}/"
    assert out["summary"] == f"reviews/{NAME}/intermediate_files/run-summary.md"
    assert fin.outcome_path(ctx.workspace, NAME) == ctx.workspace / ".phillit" / "outcomes" / f"{NAME}.json"


def test_publish_never_recreates_the_deleted_folder(tmp_path):
    ctx = local_ctx(tmp_path)
    fin.step_publish(ctx, run=FakePublish(ctx))
    assert not ctx.workdir.exists()


def test_publish_real_runner_writes_nothing_into_the_folder(tmp_path):
    """The default runner, against a stand-in workdir.py that deletes the
    folder: nothing recreates it (ctx.run's stream files would)."""
    ctx = local_ctx(tmp_path)
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in st.CHECKER_FILES:           # the same checker code: the same digest
        (scripts / name).write_bytes((SCRIPTS / name).read_bytes())
    (scripts / "workdir.py").write_text(
        "import json, shutil, sys, os\n"
        f"shutil.rmtree({str(ctx.workdir)!r})\n"
        "assert sys.argv[1:] == ['publish'], sys.argv\n"
        f"assert os.getcwd() == {str(ctx.workspace.resolve())!r}, os.getcwd()\n"
        f"print(json.dumps({PUBLISHED!r}, indent=2))\n", encoding="utf-8")
    ctx.scripts = scripts
    res = fin.step_publish(ctx)
    assert res["status"] == "ok", res
    assert not ctx.workdir.exists()
    assert fin.read_outcome(ctx.workspace, NAME)["publish"] == PUBLISHED


def test_publish_refusal_passes_through_verbatim(tmp_path):
    ctx = local_ctx(tmp_path)
    refusal = {"error": "the copy does not match the source; nothing was committed",
               "changed_during_copy": ["literature-review-demo.md"], "mismatched": [], "extra": []}
    res = fin.step_publish(ctx, run=FakePublish(ctx, rc=2, payload=refusal, delete=False))
    assert res["status"] == "blocked"
    assert res["blocking"] == [refusal["error"]]
    out = fin.read_outcome(ctx.workspace, NAME)
    assert out["status"] == "refused"
    assert out["publish"] == refusal
    assert out["summary"] == fin.RUN_SUMMARY_PATH


def test_publish_refused_by_the_gate_runs_nothing(tmp_path):
    ctx = local_ctx(tmp_path)
    ctx.store.drop_record("deliver-intent")
    fake = FakePublish(ctx)
    res = fin.step_publish(ctx, run=fake)
    assert res["status"] == "blocked"
    assert fake.seen is None
    assert fin.read_outcome(ctx.workspace, NAME) is None
    assert ctx.workdir.exists()


# -------------------------------------------------------------- reconcile

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc).timestamp()


def at(seconds_ago: float) -> str:
    return datetime.fromtimestamp(NOW - seconds_ago, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def mark_delivered(dest: Path, state="published"):
    write_marker = dest / wd.META_REL
    write_marker.parent.mkdir(parents=True, exist_ok=True)
    write_marker.write_text(json.dumps({"format": 1, "review_id": "r", "name": NAME,
                                        "state": state}), encoding="utf-8")


def test_reconcile_published(tmp_path):
    ctx = local_ctx(tmp_path)
    fin.step_publish(ctx, run=FakePublish(ctx))
    dest = ctx.workspace / "reviews" / NAME
    (dest / "intermediate_files").mkdir(parents=True)
    (dest / fin.RUN_SUMMARY_PATH).write_text("s", encoding="utf-8")
    out = fin.reconcile_outcome(ctx.workspace, NAME, ctx.workdir, now=NOW)
    assert out["status"] == "published"
    assert out["publish"] == PUBLISHED
    assert out["summary_path"] == (dest / fin.RUN_SUMMARY_PATH).as_posix()
    assert out["digest_path"] is None    # a review summarized before digests existed
    (dest / fin.RUN_DIGEST_PATH).write_text("d", encoding="utf-8")
    out = fin.reconcile_outcome(ctx.workspace, NAME, ctx.workdir, now=NOW)
    assert out["digest_path"] is None    # no summary record binds it


def test_reconcile_killed_right_after_publish_returned(tmp_path):
    """The outcome file still says publishing, but the destination is a
    delivered review: published."""
    ctx = local_ctx(tmp_path)
    fin.write_outcome(ctx.workspace, NAME, {"status": "publishing", "name": NAME})
    dest = ctx.workspace / "reviews" / NAME
    mark_delivered(dest)
    out = fin.reconcile_outcome(ctx.workspace, NAME, None, now=NOW)
    assert out["status"] == "published"


def test_reconcile_publishing_in_place_completed(tmp_path):
    ctx = ready(tmp_path)     # in place: the folder is reviews/<name>/
    fin.write_outcome(ctx.workspace, NAME, {"status": "publishing", "name": NAME})
    (ctx.workdir / wd.COMPLETED_REL).write_text("reviews/demo\n", encoding="utf-8")
    out = fin.reconcile_outcome(ctx.workspace, NAME, ctx.workdir, now=NOW)
    assert out["status"] == "published"


def test_reconcile_publishing_not_complete(tmp_path):
    """An interrupted copy leaves the review file in the destination with an
    active marker: that is not a publish."""
    ctx = local_ctx(tmp_path)
    fin.write_outcome(ctx.workspace, NAME, {"status": "publishing", "name": NAME})
    dest = ctx.workspace / "reviews" / NAME
    mark_delivered(dest, state="active")
    write(type("C", (), {"workdir": dest})(), f"literature-review-{NAME}.md", "copied")
    out = fin.reconcile_outcome(ctx.workspace, NAME, ctx.workdir, now=NOW)
    assert out["status"] == "not_published"
    assert "starting the review again continues it" in out["reason"]
    assert out["summary_path"] == (ctx.workdir / fin.RUN_SUMMARY_PATH).as_posix()


def test_reconcile_refused(tmp_path):
    ctx = local_ctx(tmp_path)
    fin.write_outcome(ctx.workspace, NAME, {"status": "refused", "publish": {
        "error": "reviews/demo/ belongs to another review", "destination": "reviews/demo"}})
    out = fin.reconcile_outcome(ctx.workspace, NAME, ctx.workdir, now=NOW)
    assert out["status"] == "blocked"
    assert out["reason"] == "workdir.py publish refused: reviews/demo/ belongs to another review"


def test_reconcile_blocked(tmp_path):
    ctx = make_ctx(tmp_path)
    ctx.store.save_state({"done": {"status": "blocked", "reason": "3 fix rounds"}})
    fin.step_summary(ctx, outcome="blocked", reason="3 fix rounds")
    out = fin.reconcile_outcome(ctx.workspace, NAME, ctx.workdir, now=NOW)
    assert out["status"] == "blocked" and out["reason"] == "3 fix rounds"
    assert out["summary_path"] == (ctx.workdir / fin.RUN_SUMMARY_PATH).as_posix()


def test_reconcile_names_a_block_a_new_start_cannot_clear(tmp_path):
    ctx = make_ctx(tmp_path)
    ctx.store.save_state({"done": {"status": "blocked", "reason": "Publish refused: x",
                                   "continuable": False}})
    out = fin.reconcile_outcome(ctx.workspace, NAME, ctx.workdir, now=NOW)
    assert out["status"] == "blocked" and out["continuable"] is False


def test_reconcile_a_continuable_block_has_no_continuable_key(tmp_path):
    ctx = make_ctx(tmp_path)
    ctx.store.save_state({"done": {"status": "blocked", "reason": "3 fix rounds"}})
    assert "continuable" not in fin.reconcile_outcome(ctx.workspace, NAME, ctx.workdir, now=NOW)


@pytest.mark.parametrize("reasons,clears", [
    ([], True),
    (["a pipeline worker is running for this review"], True),
    (["Deliver is not finished: rendered_done is not set"], True),
    (["no summary record for a ready run"], True),
    (["the state file is unreadable: boom"], True),
    ([fin.CHECKER_CHANGED], False),
    (["literature-review-demo.md differs from the text the clean check read"], False),
    (["no deliver-intent record: Deliver has not started from a clean check"], False),
    (["literature-review-demo.docx changed after it was built"], False),
    (["a pipeline worker is running for this review", fin.CHECKER_CHANGED], False),
])
def test_restart_clears_only_the_refusals_a_new_start_revisits(reasons, clears):
    assert fin.restart_clears(reasons) is clears


def test_reconcile_running(tmp_path, monkeypatch):
    ctx = make_ctx(tmp_path)
    ctx.store.save_state({"last_next_at": at(3600)})
    monkeypatch.setattr(pipeline_worker, "worker_running", lambda w: True)
    assert fin.reconcile_outcome(ctx.workspace, NAME, ctx.workdir, now=NOW)["status"] == "running"


def test_reconcile_waiting_for_agents(tmp_path):
    ctx = make_ctx(tmp_path)
    ctx.store.save_state({"last_next_at": at(120), "action": {"kind": "agents", "phase": "Write"}})
    out = fin.reconcile_outcome(ctx.workspace, NAME, ctx.workdir, now=NOW)
    assert out["status"] == "waiting" and out["reason"] == "waiting for agents"
    assert out["phase"] == "Write"
    assert out["summary_path"] is None


def test_reconcile_stopped(tmp_path):
    ctx = make_ctx(tmp_path)
    ctx.store.save_state({"last_next_at": at(601), "action": {"kind": "agents"}})
    out = fin.reconcile_outcome(ctx.workspace, NAME, ctx.workdir, now=NOW)
    assert out["status"] == "stopped"
    assert out["reason"].endswith("Starting the review again continues it.")
    ctx.store.save_state({})   # never called next at all
    assert fin.reconcile_outcome(ctx.workspace, NAME, ctx.workdir, now=NOW)["status"] == "stopped"


def test_reconcile_unknown(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    out = fin.reconcile_outcome(ws, NAME, tmp_path / "gone", now=NOW)
    assert out["status"] == "unknown" and out["summary_path"] is None


def test_reconcile_delivered_without_outcome_file(tmp_path):
    ws = tmp_path / "ws"
    mark_delivered(ws / "reviews" / NAME)
    assert fin.reconcile_outcome(ws, NAME, None, now=NOW)["status"] == "published"


def test_a_digest_the_summary_record_does_not_bind_is_not_reported(tmp_path):
    """A digest left from an earlier summary, or one written by a summary
    step that died before its record, must not be shown as the result."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    fin.step_summary(ctx, outcome="ready", reason=None)
    out = fin.reconcile_outcome(ctx.workspace, NAME, ctx.workdir, now=NOW)
    assert out["digest_path"] == (ctx.workdir / fin.RUN_DIGEST_PATH).as_posix()
    (ctx.workdir / fin.RUN_DIGEST_PATH).write_text("stale\n", encoding="utf-8")
    out = fin.reconcile_outcome(ctx.workspace, NAME, ctx.workdir, now=NOW)
    assert out["digest_path"] is None and out["summary_path"] is not None
    fin.step_summary(ctx, outcome="ready", reason=None)
    (ctx.workdir / fin.RUN_SUMMARY_PATH).write_text("newer summary\n", encoding="utf-8")
    out = fin.reconcile_outcome(ctx.workspace, NAME, ctx.workdir, now=NOW)
    assert out["digest_path"] is None


def test_a_run_not_published_never_shows_the_destinations_digest(tmp_path):
    """A blocked local run whose destination holds a bound digest (an earlier
    delivery under the same name) shows its own full report, not that digest."""
    ctx = local_ctx(tmp_path)
    dest = ctx.workspace / "reviews" / NAME
    shutil.copytree(ctx.workdir, dest)
    other = dataclasses.replace(ctx, workdir=dest, store=type(ctx.store)(dest))
    fin.step_summary(other, outcome="ready", reason=None)
    assert fin._summary_in(dest, fin.RUN_DIGEST_PATH) is not None
    fin.step_summary(ctx, outcome="blocked", reason="r")
    (ctx.workdir / fin.RUN_DIGEST_PATH).unlink()
    out = fin.reconcile_outcome(ctx.workspace, NAME, ctx.workdir, now=NOW)
    assert out["status"] != "published"
    assert out["digest_path"] is None
    assert out["summary_path"] == (ctx.workdir / fin.RUN_SUMMARY_PATH).as_posix()
