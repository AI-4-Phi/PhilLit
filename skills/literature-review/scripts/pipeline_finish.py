"""The review pipeline's last steps: the summary, Publish and the outcome.

- ``step_summary`` writes ``intermediate_files/run-report.json`` and
  ``intermediate_files/run-summary.md`` (atomic) and the record ``summary``.
  It is safe on every exit path and any number of times, and it never
  recreates a review folder that is gone.
- ``publish_ready`` lists why Publish may not run (R5): the check behind
  the deliver-intent must still be clean and the same check, the delivered
  files must still be the checked ones, the DOCX/PDF built from the review
  and unchanged, every Deliver flag set, no worker running, and a ready
  summary on disk.
- ``step_publish`` writes the outcome file ``{"status": "publishing"}``,
  runs ``workdir.py publish``, and rewrites the outcome file with the result.
  After ``workdir.py publish`` has started it writes nothing inside the review
  folder: in local mode publish deletes the folder, and a write would
  recreate it outside the workspace; in either mode the delivered review must
  stay as published. So it uses its own runner, not ``ctx.run``, whose real
  form saves the raw streams under ``steps/`` after the command returns; the
  streams go into the outcome file instead. The caller must not write the
  state, the journal or a record afterwards either.
- ``reconcile_outcome`` is what ``pipeline.py outcome`` prints: what is on
  disk, read only, also when the review folder no longer exists.
- ``settle_publishing`` rewrites an outcome file left at ``publishing``
  (published when the destination holds the delivered review, else, under
  the publish lock, an interrupted refusal), so no command replies from, or
  retries over, an unreconciled publish.

The outcome file lives outside the review folder, at
``<workspace>/.phillit/outcomes/<name>.json``.

State keys read: ``flags`` (``{"split_done": bool, "cleanup_done": bool,
"rendered_done": bool}``, R4), ``done`` (``{"status": "blocked" |
"published", "reason": str}``), ``last_next_at`` (UTC, as
``pipeline_store`` writes timestamps: ``%Y-%m-%dT%H:%M:%S.%fZ``; a number is
read as seconds since the epoch), ``action`` (``{"kind": "agents" | ...,
"phase": str}``: the current action of ``next``).

Standard library plus the repo's modules; nothing is read from the
environment at import time.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import pipeline_parse  # noqa: E402
import pipeline_summary  # noqa: E402
from pipeline_store import Store, StoreError, sha256_file  # noqa: E402

RUN_REPORT_PATH = "intermediate_files/run-report.json"
RUN_SUMMARY_PATH = "intermediate_files/run-summary.md"
RUN_DIGEST_PATH = "intermediate_files/run-digest.md"
OUTCOMES_DIR = ".phillit/outcomes"
DELIVER_FLAGS = ("split_done", "cleanup_done", "rendered_done")
STOPPED_AFTER_SECONDS = 600.0

StepResult = dict   # pipeline_steps.StepResult: {"status", "blocking", "lines"}


def _step(status: str, blocking=(), lines=None) -> StepResult:
    return {"status": status, "blocking": list(blocking), "lines": dict(lines or {})}


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _review_rel(ctx) -> str:
    return f"literature-review-{ctx.name}.md"


def _rec(ctx, unit: str) -> dict | None:
    try:
        rec = ctx.store.read_record(unit)
    except StoreError:
        return None
    if not isinstance(rec, dict):
        return None
    return rec


# -------------------------------------------------------------------- summary


def step_summary(ctx, *, outcome: str, reason: str | None) -> StepResult:
    """Write the run report, the run summary and its digest, and the record ``summary``
    (its result holds the outcome and the reason). A review folder that does
    not exist is left alone: ``crashed``, nothing written."""
    if not Path(ctx.workdir).is_dir():
        return _step("crashed", [f"the review folder does not exist: {Path(ctx.workdir).as_posix()}"])
    report, markdown = pipeline_summary.compose_summary(ctx, outcome=outcome, reason=reason)
    _atomic_write_text(ctx.workdir / RUN_REPORT_PATH,
                       json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    _atomic_write_text(ctx.workdir / RUN_SUMMARY_PATH, markdown)
    _atomic_write_text(ctx.workdir / RUN_DIGEST_PATH,
                       pipeline_summary.render_digest(report, RUN_SUMMARY_PATH))
    outputs = {rel: sha256_file(ctx.workdir / rel)
               for rel in (RUN_REPORT_PATH, RUN_SUMMARY_PATH, RUN_DIGEST_PATH)}
    ctx.store.write_record("summary", inputs={}, outputs=outputs,
                           result={"outcome": outcome, "reason": reason, "step_status": "ok",
                                   "blocking": [], "summary_path": RUN_SUMMARY_PATH})
    ctx.store.journal("end", unit="summary", status="ok", outcome=outcome)
    return _step("ok", lines={"summary": [RUN_SUMMARY_PATH]})


# -------------------------------------------------------------------- outcome


def outcome_path(workspace: Path, name: str) -> Path:
    return Path(workspace) / OUTCOMES_DIR / f"{name}.json"


def write_outcome(workspace: Path, name: str, data: dict) -> None:
    _atomic_write_text(outcome_path(workspace, name),
                       json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def read_outcome(workspace: Path, name: str) -> dict | None:
    try:
        data = json.loads(outcome_path(workspace, name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# -------------------------------------------------------------------- publish


CHECKER_CHANGED = ("the plugin's checks changed after this review passed them (the plugin was "
                   "updated while the review was being delivered), so the current checks "
                   "never read the delivered text")
# The Publish refusals a new start can clear: ``decide`` runs the missing
# Deliver step or the ready summary again, and a worker or an unreadable state
# is transient. Every other refusal names a delivered file, a record or the
# checker code, which nothing after Deliver's start revisits (``decide`` never
# goes back to Check once Deliver has started), so a new start meets it again.
RESTART_CLEARS = ("the state file is unreadable", "Deliver is not finished",
                  "a pipeline worker is running", "no summary record for a ready run")


def restart_clears(reasons) -> bool:
    """True when starting the review again can clear every one of ``reasons``
    (``publish_ready``'s); False when any of them is a dead end."""
    return all(any(str(r).startswith(p) for p in RESTART_CLEARS) for r in reasons)


def publish_ready(ctx) -> list[str]:
    """[] when Publish may run; else every reason it may not.

    The check is re-validated here, not trusted from Deliver: a ``check``
    record must exist, be ok with no blocking finding, be the very record the
    deliver-intent was written from (its identity), and today's checker code
    must be the code the intent recorded. Every checked file must hold its
    checked bytes at its one expected location (``checked_mismatches``).
    The ``render`` record must be ok, built from the current review, and
    every DOCX/PDF it lists must still have its recorded hash.

    A revision (``state["revision"]`` set, R8) has no split and no clean-up:
    those two flags are not asked for, and a checked file counts only at the
    path the revision's check read (nothing was relocated)."""
    import pipeline_steps  # noqa: PLC0415 (lazy: it imports the heavy bib modules)

    reasons: list[str] = []
    try:
        state = ctx.store.load_state()
    except StoreError as exc:
        state = {}
        reasons.append(f"the state file is unreadable: {exc}")
    revision = isinstance(state.get("revision"), dict)
    review_hash = sha256_file(ctx.workdir / _review_rel(ctx))

    intent = _rec(ctx, "deliver-intent")
    if intent is None:
        reasons.append("no deliver-intent record: Deliver has not started from a clean check")
    else:
        checked = intent.get("inputs") if isinstance(intent.get("inputs"), dict) else {}
        for bad in pipeline_steps.checked_mismatches(ctx, checked, revision):
            reasons.append(f"{bad} changed after the clean check")
        res = intent.get("result") if isinstance(intent.get("result"), dict) else {}
        if res.get("review_sha256") != review_hash:
            reasons.append(f"{_review_rel(ctx)} differs from the text the clean check read")
        check = _rec(ctx, "check")
        cres = check.get("result") if isinstance((check or {}).get("result"), dict) else {}
        if check is None:
            reasons.append("no check record: nothing shows the delivered text was checked")
        elif cres.get("step_status") != "ok" or cres.get("blocking"):
            reasons.append("the check record is not clean")
        elif pipeline_steps.check_identity(check) != res.get("check_sha256"):
            reasons.append("the check record is not the clean check Deliver started from")
        if pipeline_steps.checker_digest(ctx) != res.get("checker_digest"):
            reasons.append(CHECKER_CHANGED)

    render = _rec(ctx, "render")
    rres = render.get("result") if isinstance((render or {}).get("result"), dict) else {}
    if render is None:
        reasons.append("no render record: the DOCX/PDF step has not run")
    elif rres.get("step_status") != "ok":
        reasons.append("the DOCX/PDF step did not end ok")
    else:
        if rres.get("built_from") != review_hash:
            reasons.append("the DOCX/PDF were not built from the current review")
        outputs = render.get("outputs") if isinstance(render.get("outputs"), dict) else None
        if outputs is None:
            reasons.append("the render record lists no outputs")
        else:
            for rel, digest in sorted(outputs.items()):
                if sha256_file(ctx.workdir / rel) != digest:
                    reasons.append(f"{rel} changed after it was built")

    flags = state.get("flags") if isinstance(state.get("flags"), dict) else {}
    for flag in DELIVER_FLAGS:
        if revision and flag in ("split_done", "cleanup_done"):
            continue
        if not flags.get(flag):
            reasons.append(f"Deliver is not finished: {flag} is not set")

    from pipeline_worker import worker_running  # noqa: PLC0415
    if worker_running(ctx.workdir):
        reasons.append("a pipeline worker is running for this review")

    if not summary_is_ready(ctx):
        reasons.append("no summary record for a ready run")
    return reasons


def summary_is_ready(ctx) -> bool:
    """The one test for "the ready summary is written": a ``summary`` record
    whose outcome is ``ready`` and the summary file on disk. A summary written
    on a blocked or stopped path does not count, so a resumed run writes the
    ready one again (``decide``'s ``summary_done`` must use this test)."""
    summary = _rec(ctx, "summary")
    res = (summary or {}).get("result")
    return (isinstance(res, dict) and res.get("outcome") == "ready"
            and (ctx.workdir / RUN_SUMMARY_PATH).is_file())


def run_publish(ctx) -> tuple[int, str, str]:
    """``workdir.py publish`` with cwd = the workspace and the environment
    unchanged; the streams are returned, never saved inside the review."""
    proc = subprocess.run(
        [sys.executable, str(Path(ctx.scripts) / "workdir.py"), "publish"],
        cwd=str(ctx.workspace), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return (proc.returncode, proc.stdout.decode("utf-8", errors="replace"),
            proc.stderr.decode("utf-8", errors="replace"))


def _destination(name: str) -> str:
    return f"reviews/{name}/"


def step_publish(ctx, *, run: Callable[[object], tuple[int, str, str]] | None = None) -> StepResult:
    """Publish the review if ``publish_ready`` allows it (else ``blocked``
    with its reasons, nothing published). ``run`` replaces ``run_publish``
    in tests."""
    reasons = publish_ready(ctx)
    if reasons:
        ctx.store.journal("publish_refused", unit="publish", reasons=reasons)
        return _step("blocked", reasons, {"blocking": reasons})

    write_outcome(ctx.workspace, ctx.name, {
        "status": "publishing", "name": ctx.name,
        "summary": RUN_SUMMARY_PATH, "workdir": Path(ctx.workdir).as_posix()})
    # From here on nothing is written inside ctx.workdir.
    rc, out, err = (run or run_publish)(ctx)
    parsed = pipeline_parse.parse_workdir(rc, out, err)
    data = parsed.get("data") if isinstance(parsed.get("data"), dict) else None
    published = parsed["status"] == "ok" and data is not None and data.get("state") == "published"
    status = "published" if published else "refused"
    write_outcome(ctx.workspace, ctx.name, {
        "status": status, "name": ctx.name,
        "publish": data if data is not None else {"error": parsed.get("reason")},
        "returncode": rc, "stdout": out, "stderr": err,
        "destination": _destination(ctx.name),
        "summary": f"reviews/{ctx.name}/{RUN_SUMMARY_PATH}" if published
        else RUN_SUMMARY_PATH,
        "workdir": Path(ctx.workdir).as_posix()})
    if published:
        return _step("ok", lines={"publish": [json.dumps(data, ensure_ascii=True)]})
    why = (data or {}).get("error") or parsed.get("reason") or f"workdir.py publish exit {rc}"
    return _step("blocked", [str(why)], {"blocking": [str(why)]})


# ------------------------------------------------------------------ reconcile


def _delivered(dest: Path) -> bool:
    """workdir.py's own delivered test: the destination marker says
    ``published``, or an in-place publish left ``.completed-review``. A review
    file alone proves nothing (an interrupted copy leaves one)."""
    import workdir  # noqa: PLC0415 (lazy: it sets up its own imports)
    return workdir._delivered(dest)


INTERRUPTED_REASON = "publish did not complete; starting the review again continues it"


def settle_publishing(workspace: Path, name: str, *, lock_held: bool) -> str:
    """Reconcile an outcome file left at ``publishing`` (a kill during or
    right after ``workdir.py publish``) before anything replies or retries.
    Returns "none" (the file is not at publishing), "published" (the
    destination holds the delivered review: the file is rewritten as
    published, so no second publish ever starts), "interrupted" (not
    delivered, and the caller holds the publish lock, so no publish is in
    flight: the file is rewritten as a refusal marked ``interrupted``, which
    a new start clears), or "busy" (not delivered and the caller does not
    hold the lock: a publish may be running; nothing is written). Writes
    only the outcome file, which lives outside the review folder."""
    workspace = Path(workspace)
    outcome = read_outcome(workspace, name)
    if (outcome or {}).get("status") != "publishing":
        return "none"
    dest = workspace / "reviews" / name
    if dest.is_dir() and _delivered(dest):
        write_outcome(workspace, name, {
            **outcome, "status": "published", "destination": _destination(name),
            "summary": f"reviews/{name}/{RUN_SUMMARY_PATH}",
            "reconciled": "publish completed; its result was not recorded"})
        return "published"
    if not lock_held:
        return "busy"
    write_outcome(workspace, name, {**outcome, "status": "refused", "interrupted": True,
                                    "publish": {"error": INTERRUPTED_REASON}})
    return "interrupted"


def _parse_time(value) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
            try:
                return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc).timestamp()
            except ValueError:
                continue
    return None


def _summary_in(folder: Path | None, rel: str = RUN_SUMMARY_PATH) -> str | None:
    if folder is None:
        return None
    path = Path(folder) / rel
    if not path.is_file():
        return None
    if rel == RUN_DIGEST_PATH:
        # The digest is shown in place of the full report, so it counts only
        # when the summary record binds these bytes: a digest left from an
        # earlier summary, or written by a summary step that died before its
        # record, is not reported, and the skill shows the full report.
        try:
            rec = Store(Path(folder)).read_record("summary")
        except StoreError:
            return None
        outputs = (rec or {}).get("outputs") if isinstance(rec, dict) else None
        if not (isinstance(outputs, dict) and outputs.get(rel) == sha256_file(path)
                and outputs.get(RUN_SUMMARY_PATH) == sha256_file(Path(folder) / RUN_SUMMARY_PATH)):
            return None
    return path.as_posix()


def reconcile_outcome(workspace: Path, name: str, workdir: Path | None, *,
                      now: float | None = None) -> dict:
    """What is on disk for review ``name``: ``{"status": "published" |
    "not_published" | "blocked" | "running" | "waiting" | "stopped" |
    "unknown", "reason", "summary_path", "digest_path", ...}``. Read only.
    ``summary_path`` and ``digest_path`` are absolute paths: the summary's
    whenever its file exists, the digest's only when the summary record binds
    it and the summary beside it."""
    workspace = Path(workspace)
    dest = workspace / "reviews" / name
    workdir = Path(workdir) if workdir is not None else None
    have_workdir = workdir is not None and workdir.is_dir()
    now = datetime.now(timezone.utc).timestamp() if now is None else now

    def out(status: str, reason: str | None, **extra) -> dict:
        def find(rel: str) -> str | None:
            if status == "published":
                return _summary_in(dest, rel)
            here = _summary_in(workdir, rel) if have_workdir else None
            # A run that is not published never shows a digest from the
            # destination: that one describes a delivery, not this run.
            return here if (here or rel == RUN_DIGEST_PATH) else _summary_in(dest, rel)
        return {"status": status, "name": name, "reason": reason,
                "summary_path": find(RUN_SUMMARY_PATH), "digest_path": find(RUN_DIGEST_PATH),
                "destination": dest.as_posix(), **extra}

    outcome = read_outcome(workspace, name)
    if outcome is not None:
        status = outcome.get("status")
        publish = outcome.get("publish")
        if status == "published":
            return out("published", None, publish=publish)
        if status == "publishing":
            if dest.is_dir() and _delivered(dest):
                return out("published", "publish completed; its result was not recorded")
            return out("not_published", "publish did not complete; starting the review again "
                       "continues it")
        if status == "refused":
            if dest.is_dir() and _delivered(dest):
                return out("published", "the review was already delivered", publish=publish)
            if outcome.get("interrupted"):
                return out("not_published", INTERRUPTED_REASON)
            error = (publish or {}).get("error") if isinstance(publish, dict) else None
            return out("blocked", f"workdir.py publish refused: {error}", publish=publish)

    if not have_workdir:
        if dest.is_dir() and _delivered(dest):
            return out("published", None)
        return out("unknown", "no outcome file and no review folder")

    try:
        state = Store(workdir).load_state()
    except StoreError as exc:
        return out("unknown", f"the state file is unreadable: {exc}")
    done = state.get("done") if isinstance(state.get("done"), dict) else None
    if done and done.get("status") == "blocked":
        if done.get("continuable") is False:
            return out("blocked", str(done.get("reason") or "blocked"), continuable=False)
        return out("blocked", str(done.get("reason") or "blocked"))
    if done and done.get("status") == "published":
        if dest.is_dir() and _delivered(dest):
            return out("published", None)

    from pipeline_worker import worker_running  # noqa: PLC0415
    if worker_running(workdir):
        return out("running", "the pipeline worker is running")
    last = _parse_time(state.get("last_next_at"))
    action = state.get("action") if isinstance(state.get("action"), dict) else {}
    if last is not None and now - last <= STOPPED_AFTER_SECONDS:
        what = "waiting for agents" if action.get("kind") == "agents" else "waiting for the workflow"
        return out("waiting", what, phase=action.get("phase"))
    return out("stopped", "no worker is running and the workflow has not asked for its "
               f"next step for over {int(STOPPED_AFTER_SECONDS // 60)} minutes; "
               + pipeline_summary.CONTINUE_SENTENCE)
