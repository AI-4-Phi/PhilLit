"""CLI tests for pipeline.py's start, anchor, outcome and abandon commands.

Subprocess tests run ``[sys.executable, pipeline.py, ...]`` with cwd = a tmp
workspace and HOME in tmp (the lock folder is derived from HOME in the
child), in the style of tests/test_workdir_commands.py. The commands that
would reach the network or another script (``anchor``'s acquire_fulltext.py,
``abandon``'s workdir.py) are tested in-process with an injected runner; one
subprocess call each covers their argument parsing.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from pipeline_harness import NAME, PIPE, ROOT, fin, journal, pl, ps, pw, state  # noqa: E402

SCRIPT = Path(pl.__file__).resolve()
FIX = Path(__file__).parent / "fixtures" / "pipeline"
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX HOME and shell")


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A HOME for the child; this process's lock folder is the child's."""
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setattr(ps, "LOCK_DIR", h / ".cache" / "phillit" / "pipeline-locks")
    monkeypatch.setenv("PHILLIT_CACHE_DIR", str(h / ".cache" / "phillit"))
    return h


@pytest.fixture
def ws(tmp_path):
    w = tmp_path / "ws"
    (w / "reviews" / NAME).mkdir(parents=True)
    return w


def cli(cwd: Path, home: Path, *args, env_extra=None):
    env = {**os.environ, "HOME": str(home), **(env_extra or {})}
    env.pop("PHILLIT_WORKDIR", None)
    return subprocess.run([sys.executable, str(SCRIPT), *[str(a) for a in args]],
                          cwd=str(cwd), env=env, capture_output=True, text=True, timeout=120)


def one_line(proc) -> dict:
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.split("\n")
    assert len(lines) == 2 and lines[1] == "", proc.stdout      # exactly one line
    assert proc.stdout.isascii()
    data = json.loads(lines[0])
    assert lines[0] == json.dumps(data, ensure_ascii=True, separators=(",", ":"))
    return data


WRAPPER = 'bash "/opt/plug in/bin/run"'
START = ("--wrapper", WRAPPER, "--agent-prefix", "plug:", "--skill-name", "plug:literature-review")


# ---------------------------------------------------------------------- start


def test_start_prints_the_workflow_args(ws, home):
    w = ws / "reviews" / NAME
    data = one_line(cli(ws, home, "start", w, "--topic", "Cognitive autonomy", *START))
    assert set(data) == {"workdir", "workspace", "name", "run", "agent_prefix", "skill_name",
                         "next_command", "step_timeout_ms"}
    assert data["step_timeout_ms"] == int((pl.NEXT_WAIT + pl.STEP_TIMEOUT_MARGIN) * 1000)
    assert data["step_timeout_ms"] < 600_000           # inside the Bash tool's standard maximum
    assert state(w)["launch"]["next_wait"] == pl.NEXT_WAIT
    assert data["workdir"] == w.resolve().as_posix()
    assert data["workspace"] == ws.resolve().as_posix()
    assert data["name"] == NAME
    assert data["agent_prefix"] == "plug:" and data["skill_name"] == "plug:literature-review"
    assert data["next_command"].startswith(WRAPPER + " ")
    assert data["next_command"].endswith(" --settled ")
    assert state(w)["owner"] == data["run"]
    req = json.loads((w / PIPE / "request.json").read_text(encoding="utf-8"))
    assert req["topic"] == "Cognitive autonomy"


@posix_only
def test_next_command_round_trips_through_the_shell(tmp_path, home):
    ws = tmp_path / "ws it's $HOME é"
    w = ws / "reviews" / "rev 'q' $x é"
    w.mkdir(parents=True)
    wrapper = shlex.quote(sys.executable)
    data = one_line(cli(ws, home, "start", w, "--topic", "t", "--wrapper", wrapper,
                        "--agent-prefix", "", "--skill-name", "s"))
    command = data["next_command"] + "0"
    argv = shlex.split(command)
    assert argv == [sys.executable, "skills/literature-review/scripts/pipeline.py", "next",
                    w.resolve().as_posix(), "--run", data["run"], "--settled", "0"]
    # the shell runs it from the plugin root, as the wrapper does
    env = {**os.environ, "HOME": str(home)}
    proc = subprocess.run(["bash", "-c", command], cwd=str(ROOT), env=env,
                          capture_output=True, text=True, timeout=120)
    reply = one_line(proc)
    assert reply["action"] == "agents" and reply["phase"] == "Plan"
    assert pw.wait_for(lambda: not pw.worker_running(w), timeout=30, poll=0.05)


def test_start_takes_the_wait_from_the_environment(ws, home):
    w = ws / "reviews" / NAME
    data = one_line(cli(ws, home, "start", w, "--topic", "t", *START,
                        env_extra={"PHILLIT_NEXT_WAIT": "1500",
                                   "BASH_MAX_TIMEOUT_MS": "1600000"}))
    assert data["step_timeout_ms"] == (1500 + pl.STEP_TIMEOUT_MARGIN) * 1000
    assert state(w)["launch"]["next_wait"] == 1500
    assert pl.stored_next_wait(state(w)) == 1500


@pytest.mark.parametrize("bad", ["abc", "-5", "10", "99999", "1.5", "\u00b2", "\u0663\u0660\u0660"])
def test_start_refuses_a_wait_out_of_range(ws, home, bad):
    w = ws / "reviews" / NAME
    data = one_line(cli(ws, home, "start", w, "--topic", "t", *START,
                        env_extra={"PHILLIT_NEXT_WAIT": bad}))
    assert data["status"] == "refused" and "PHILLIT_NEXT_WAIT" in data["error"]
    assert "owner" not in state(w)


def test_start_refuses_a_wait_above_the_bash_maximum(ws, home):
    """The default Bash maximum is 600 s: a wait of 600 s needs 680 s."""
    w = ws / "reviews" / NAME
    env = {"PHILLIT_NEXT_WAIT": "600"}
    data = one_line(cli(ws, home, "start", w, "--topic", "t", *START, env_extra=env))
    assert data["status"] == "refused" and "BASH_MAX_TIMEOUT_MS" in data["error"]
    data = one_line(cli(ws, home, "start", w, "--topic", "t", *START,
                        env_extra={**env, "BASH_MAX_TIMEOUT_MS": "680000"}))
    assert data["step_timeout_ms"] == 680000


@posix_only
def test_start_refuses_an_unwritable_cache_root(ws, home, tmp_path, monkeypatch):
    """The service's first failure: a read-only folder for the locks."""
    if os.geteuid() == 0:
        pytest.skip("root writes through read-only folders")
    ro = tmp_path / "ro"
    ro.mkdir()
    ro.chmod(0o500)
    monkeypatch.setattr(ps, "LOCK_DIR", None)
    try:
        w = ws / "reviews" / NAME
        data = one_line(cli(ws, home, "start", w, "--topic", "t", *START,
                            env_extra={"PHILLIT_CACHE_DIR": str(ro / "cache")}))
        assert data["status"] == "refused" and "PHILLIT_CACHE_DIR" in data["error"]
        assert "owner" not in state(w)
    finally:
        ro.chmod(0o700)


def test_start_refuses_a_relative_cache_root(ws, home):
    w = ws / "reviews" / NAME
    data = one_line(cli(ws, home, "start", w, "--topic", "t", *START,
                        env_extra={"PHILLIT_CACHE_DIR": "rel/cache"}))
    assert data["status"] == "refused" and "absolute" in data["error"]


def test_a_refused_start_leaves_an_active_run_alone(ws, home):
    w = ws / "reviews" / NAME
    first = one_line(cli(ws, home, "start", w, "--topic", "t", *START))
    before = state(w)
    data = one_line(cli(ws, home, "start", w, env_extra={"PHILLIT_NEXT_WAIT": "abc"}))
    assert data["status"] == "refused"
    assert state(w)["owner"] == first["run"] and state(w)["launch"] == before["launch"]


def test_start_uses_the_cache_root_for_its_locks(ws, tmp_path, monkeypatch):
    """A read-only home: the host names the cache root (phillit-service)."""
    root = tmp_path / "root"
    monkeypatch.setattr(ps, "LOCK_DIR", root / "pipeline-locks")
    home = tmp_path / "ro-home"
    home.mkdir()
    home.chmod(0o500)
    try:
        w = ws / "reviews" / NAME
        data = one_line(cli(ws, home, "start", w, "--topic", "t", *START,
                            env_extra={"PHILLIT_CACHE_DIR": str(root)}))
        assert data["run"]
        assert list((root / "pipeline-locks").glob("*.review.json"))
    finally:
        home.chmod(0o700)


def test_start_twice_supersedes_the_first_run(ws, home):
    w = ws / "reviews" / NAME
    first = one_line(cli(ws, home, "start", w, "--topic", "t", *START))
    second = one_line(cli(ws, home, "start", w))         # a resume: stored topic and launch
    assert second["run"] != first["run"]
    assert second["next_command"].replace(second["run"], "R") == \
        first["next_command"].replace(first["run"], "R")
    assert state(w)["owner"] == second["run"]
    old = pl.cmd_next(w, first["run"], 0, ensure=lambda *a, **k: "running", timeout=0.1,
                      poll=0.01)
    assert old == {"action": "superseded"}


def test_start_keeps_the_stored_topic_on_a_resume(ws, home):
    w = ws / "reviews" / NAME
    one_line(cli(ws, home, "start", w, "--topic", "First topic", "--target-length", "5000 words",
                 *START))
    one_line(cli(ws, home, "start", w, *START))
    req = json.loads((w / PIPE / "request.json").read_text(encoding="utf-8"))
    assert req["topic"] == "First topic" and req["target_length"] == "5000 words"


@pytest.mark.parametrize("case", ["missing", "newline", "no_topic", "no_wrapper"])
def test_start_refusals(ws, home, case):
    w = ws / "reviews" / NAME
    args = {"missing": ["start", ws / "reviews" / "nope", "--topic", "t", *START],
            "newline": ["start", f"{w}\nx", "--topic", "t", *START],
            "no_topic": ["start", w, *START],
            "no_wrapper": ["start", w, "--topic", "t", "--agent-prefix", "", "--skill-name", "s"],
            }[case]
    data = one_line(cli(ws, home, *args))
    assert data["status"] == "refused" and data["error"]
    assert not (w / PIPE / "state.json").exists()


@pytest.mark.parametrize("args", [
    [],
    ["start"],
    ["start", "W", "--wrapper"],
    ["anchor"],
    ["outcome"],
    ["abandon"],
    ["revision-check", "W"],
    ["no-such-command"],
])
def test_unusable_arguments_exit_2(ws, home, args):
    proc = cli(ws, home, *args)
    assert proc.returncode == 2
    assert proc.stdout == ""


@posix_only
def test_env_is_loaded_from_the_cwd(ws, tmp_path):
    """.env beats the process environment: here it moves the cache root, so
    the pointer file lands under the .env's root."""
    envroot = tmp_path / "envroot"
    (ws / ".env").write_text(f"PHILLIT_CACHE_DIR={envroot}\n", encoding="utf-8")
    shell_root = tmp_path / "shellroot"
    home = tmp_path / "home"
    home.mkdir()
    w = ws / "reviews" / NAME
    data = one_line(cli(ws, home, "start", w, "--topic", "t", *START,
                        env_extra={"PHILLIT_CACHE_DIR": str(shell_root)}))
    pointers = list((envroot / "pipeline-locks").glob("*.review.json"))
    assert len(pointers) == 1
    assert json.loads(pointers[0].read_text(encoding="utf-8"))["workdir"] == data["workdir"]
    assert not shell_root.exists()


# --------------------------------------------------------------------- anchor


class AcquireStub:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, argv, cwd):
        self.calls.append((list(argv), Path(cwd)))
        return self.answers.pop(0)


@pytest.fixture
def probed(ws):
    """The skill has written task-progress.md (its Write probe)."""
    w = ws / "reviews" / NAME
    (w / "task-progress.md").write_text("# Progress\n", encoding="utf-8")
    return w


def request(w):
    return json.loads((w / PIPE / "request.json").read_text(encoding="utf-8"))


def test_anchor_runs_acquire_and_records_the_work(ws, probed):
    stub = AcquireStub([(0, fx("acquire_not_found.out.txt"), "")])
    out = pl.cmd_anchor(probed, title="The Extended Mind", author="Clark", year="1998",
                        doi="10.1093/analys/58.1.7", description="the parity paper",
                        quote_requested=True, workspace=ws, runner=stub)
    argv, cwd = stub.calls[0]
    assert Path(argv[0]).name == "acquire_fulltext.py"
    assert argv[1:] == [str(probed), "--doi", "10.1093/analys/58.1.7", "--title",
                        "The Extended Mind", "--author", "Clark", "--year", "1998"]
    assert cwd == ws
    assert out["status"] == "needs_fix" and out["outcome"] == "not_found"
    assert {"slug", "suggestions", "suggestions_error", "tried"} <= set(out)
    req = request(probed)
    assert req["named_works"] == [{"title": "The Extended Mind", "author": "Clark",
                                   "year": "1998", "doi": "10.1093/analys/58.1.7",
                                   "description": "the parity paper", "quote_requested": True}]
    assert len(req["anchors"]) == 1 and req["anchors"][0]["result"] == out
    assert req["anchors"][0]["title"] == "The Extended Mind"


def test_anchor_again_with_a_pdf_updates_the_same_work(ws, probed, tmp_path):
    pdf = tmp_path / "copy.pdf"
    pdf.write_bytes(b"%PDF")
    stub = AcquireStub([(0, fx("acquire_not_found.out.txt"), ""),
                        (0, fx("acquire_acquired.out.txt"), "")])
    pl.cmd_anchor(probed, title="T", author="A", year="2020", workspace=ws, runner=stub)
    out = pl.cmd_anchor(probed, title="T", author="A", year="2020", pdf=str(pdf),
                        workspace=ws, runner=stub)
    assert "--doi" not in stub.calls[0][0]
    assert stub.calls[1][0][-2:] == ["--pdf", str(pdf)]
    assert out["status"] == "ok" and out["outcome"] == "acquired"
    req = request(probed)
    assert len(req["named_works"]) == 1 and len(req["anchors"]) == 1
    assert req["anchors"][0]["result"]["outcome"] == "acquired"


def test_anchor_crash_is_reported_verbatim(ws, probed):
    stub = AcquireStub([(1, fx("acquire_crash.out.txt"), "Traceback: boom\n")])
    out = pl.cmd_anchor(probed, title="T", author="A", year="2020", workspace=ws, runner=stub)
    assert out["status"] == "crashed"
    assert out["returncode"] == 1
    assert out["stdout"] == fx("acquire_crash.out.txt") and out["stderr"] == "Traceback: boom\n"
    assert request(probed)["anchors"][0]["result"]["status"] == "crashed"


def test_anchor_refuses_before_the_write_probe(ws):
    w = ws / "reviews" / NAME
    stub = AcquireStub([])
    out = pl.cmd_anchor(w, title="T", author="A", year="2020", workspace=ws, runner=stub)
    assert out["status"] == "refused" and "task-progress.md" in out["error"]
    assert stub.calls == [] and list(w.iterdir()) == []


def test_anchor_records_survive_start(ws, probed, home):
    stub = AcquireStub([(0, fx("acquire_exists.out.txt"), "")])
    pl.cmd_anchor(probed, title="T", author="A", year="2020", workspace=ws, runner=stub)
    one_line(cli(ws, home, "start", probed, "--topic", "t", *START))
    req = request(probed)
    assert req["topic"] == "t" and len(req["anchors"]) == 1 and len(req["named_works"]) == 1


def test_anchor_unresolved_records_the_request_words_and_acquires_nothing(ws, probed):
    """A named work the skill cannot resolve is still recorded, with the
    request's own title or author and year, so the override step can find it
    in the domain bibs as the skill-driven review did; no PDF is acquired."""
    stub = AcquireStub([])
    out = pl.cmd_anchor(probed, title="Moral Luck", author=None, year=None, unresolved=True,
                        description="the classic paper", workspace=ws, runner=stub)
    assert out == {"status": "ok", "outcome": "recorded"}
    assert stub.calls == []
    req = request(probed)
    assert req["named_works"] == [{"title": "Moral Luck", "author": None, "year": None,
                                   "doi": None, "description": "the classic paper",
                                   "quote_requested": False, "resolved": False}]
    assert req.get("anchors", []) == []


def test_anchor_unresolved_needs_a_title_or_author_and_year(ws, probed):
    out = pl.cmd_anchor(probed, title=None, author="Williams", year=None, unresolved=True,
                        workspace=ws, runner=AcquireStub([]))
    assert out["status"] == "refused" and "title" in out["error"]
    ok = pl.cmd_anchor(probed, title=None, author="Williams", year="1976", unresolved=True,
                       workspace=ws, runner=AcquireStub([]))
    assert ok["status"] == "ok"


def test_anchor_resolved_still_needs_all_three(ws, probed):
    out = pl.cmd_anchor(probed, title="T", author="A", year=None, workspace=ws,
                        runner=AcquireStub([]))
    assert out["status"] == "refused" and "--unresolved" in out["error"]


def test_anchor_cli_unresolved(ws, home):
    w = ws / "reviews" / NAME
    data = one_line(cli(ws, home, "anchor", w, "--unresolved", "--author", "Williams",
                        "--year", "1976"))
    assert data["status"] == "refused" and "task-progress.md" in data["error"]


def test_anchor_cli_parses_its_arguments(ws, home):
    """No task-progress.md: the command refuses after parsing, before any
    script runs."""
    w = ws / "reviews" / NAME
    data = one_line(cli(ws, home, "anchor", w, "--title", "T", "--author", "A", "--year", "2020",
                        "--doi", "10.1/x", "--description", "d", "--quote-requested",
                        "--pdf", ws / "x.pdf"))
    assert data["status"] == "refused"


# -------------------------------------------------------------------- outcome


def test_outcome_without_a_review_is_unknown(ws, home):
    data = one_line(cli(ws, home, "outcome", "--name", NAME))
    assert data["status"] == "unknown" and data["name"] == NAME


def test_outcome_finds_the_review_and_writes_a_stopped_summary(ws, home):
    w = ws / "reviews" / NAME
    one_line(cli(ws, home, "start", w, "--topic", "t", *START))
    with ps.Store(w).state_lock():
        s = state(w)
        s["last_next_at"] = "2020-01-01T00:00:00.000000Z"
        ps.Store(w).save_state(s)
    assert not (w / fin.RUN_SUMMARY_PATH).exists()
    data = one_line(cli(ws, home, "outcome", "--name", NAME, "--workspace", ws))
    assert data["status"] == "stopped"
    assert data["summary_path"] == (w / fin.RUN_SUMMARY_PATH).resolve().as_posix()
    md = (w / fin.RUN_SUMMARY_PATH).read_text(encoding="utf-8")
    assert md.startswith(f"# Run summary: {NAME}\n\nStopped: ")
    # a second call keeps the summary it wrote
    before = (w / fin.RUN_SUMMARY_PATH).stat().st_mtime_ns
    assert one_line(cli(ws, home, "outcome", "--name", NAME))["status"] == "stopped"
    assert (w / fin.RUN_SUMMARY_PATH).stat().st_mtime_ns == before


def test_outcome_of_a_waiting_review_writes_no_summary(ws, home):
    w = ws / "reviews" / NAME
    one_line(cli(ws, home, "start", w, "--topic", "t", *START))
    with ps.Store(w).state_lock():
        s = state(w)
        s["last_next_at"] = ps._utc_now()
        ps.Store(w).save_state(s)
    assert pl.cmd_outcome(NAME, ws)["status"] == "waiting"
    assert not (w / fin.RUN_SUMMARY_PATH).exists()


def test_outcome_right_after_start_is_waiting_not_stopped(ws, home):
    """`start` counts as the workflow's last word: an `outcome` asked before
    the first `next` must not report a stop."""
    w = ws / "reviews" / NAME
    one_line(cli(ws, home, "start", w, "--topic", "t", *START))
    assert pl.cmd_outcome(NAME, ws)["status"] == "waiting"


def test_outcome_of_a_blocked_review_writes_a_blocked_summary(ws, home):
    w = ws / "reviews" / NAME
    pl.init_run(w, ws, NAME, topic="t")
    with ps.Store(w).state_lock():
        s = state(w)
        s["done"] = {"status": "blocked", "reason": "Planted reason."}
        ps.Store(w).save_state(s)
    out = pl.cmd_outcome(NAME, ws)
    assert out["status"] == "blocked" and out["reason"] == "Planted reason."
    md = Path(out["summary_path"]).read_text(encoding="utf-8")
    assert "Blocked: Planted reason." in md


# -------------------------------------------------------------------- abandon


class AbandonStub:
    """workdir.py publish --abandon in local mode: copy marker, delete W."""

    def __init__(self, w, rc=0):
        self.w, self.rc, self.calls = w, rc, []

    def __call__(self, argv, cwd):
        self.calls.append((list(argv), Path(cwd)))
        if self.rc:
            return self.rc, json.dumps({"error": "no active review; nothing to publish"}), ""
        import shutil
        shutil.rmtree(self.w)
        return 0, json.dumps({"mode": "local", "state": "abandoned",
                              "published_to": f"reviews/{NAME}/", "files": 3, "bytes": 9}), ""


@pytest.fixture
def started(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    w = tmp_path / "local" / NAME
    w.mkdir(parents=True)
    run = pl.init_run(w, ws, NAME, topic="t")
    return w, ws, run


def test_abandon_supersedes_the_run_and_calls_publish_abandon(started):
    w, ws, run = started
    stub = AbandonStub(w)
    out = pl.cmd_abandon(w, wait=1, poll=0.01, runner=stub)
    argv, cwd = stub.calls[0]
    assert Path(argv[0]).name == "workdir.py" and argv[1:] == ["publish", "--abandon"]
    assert cwd == ws.resolve()
    assert out["status"] == "ok" and out["data"]["state"] == "abandoned"
    assert not w.exists()                               # nothing recreated it
    assert pl.cmd_next(w, run, 0, ensure=lambda *a, **k: "started", timeout=0.1,
                       poll=0.01)["status"] == "blocked"


def test_abandon_waits_for_the_worker_to_end(started):
    w, ws, run = started
    held, release = threading.Event(), threading.Event()

    def worker():
        with pw.hold_worker_lock(w):
            held.set()
            release.wait(10)

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    assert held.wait(5)
    threading.Timer(0.3, release.set).start()
    stub = AbandonStub(w)
    t0 = time.monotonic()
    out = pl.cmd_abandon(w, wait=10, poll=0.02, runner=stub)
    t.join(5)
    assert time.monotonic() - t0 >= 0.25
    assert out["status"] == "ok" and len(stub.calls) == 1


def test_abandon_refuses_while_a_worker_runs(started):
    w, ws, run = started
    held, release = threading.Event(), threading.Event()

    def worker():
        with pw.hold_worker_lock(w):
            held.set()
            release.wait(10)

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    assert held.wait(5)
    stub = AbandonStub(w)
    try:
        out = pl.cmd_abandon(w, wait=0.2, poll=0.02, runner=stub)
    finally:
        release.set()
        t.join(5)
    assert out["status"] == "refused" and "worker" in out["error"]
    assert stub.calls == []
    # the run was superseded all the same: its workflow can no longer drive it
    assert pl.cmd_next(w, run, 0, ensure=lambda *a, **k: "started", timeout=0.1,
                       poll=0.01) == {"action": "superseded"}


def test_abandon_reports_a_refusal_verbatim(started):
    w, ws, run = started
    out = pl.cmd_abandon(w, wait=1, poll=0.01, runner=AbandonStub(w, rc=2))
    assert out["status"] == "refused" and out["error"] == "no active review; nothing to publish"
    assert w.is_dir()


def test_abandon_refuses_while_a_publish_holds_the_lock(started):
    w, ws, run = started
    before = state(w)
    stub = AbandonStub(w)
    with ps._exclusive_lock(pl._publish_lock(w), 0):
        out = pl.cmd_abandon(w, wait=1, poll=0.01, runner=stub)
    assert out["status"] == "refused" and out["error"] == pl.PUBLISH_BUSY
    assert stub.calls == [] and state(w) == before      # nothing written, still owned


def test_abandon_refuses_a_review_that_was_published(started):
    w, ws, run = started
    import workdir as wd
    dest = ws / "reviews" / NAME
    (dest / wd.META_REL).parent.mkdir(parents=True)
    (dest / wd.META_REL).write_text(json.dumps({"format": 1, "review_id": "r", "name": NAME,
                                                "state": "published"}), encoding="utf-8")
    fin.write_outcome(ws, NAME, {"status": "publishing", "name": NAME})
    stub = AbandonStub(w)
    out = pl.cmd_abandon(w, wait=1, poll=0.01, runner=stub)
    assert out["status"] == "refused" and "published" in out["error"]
    assert stub.calls == []
    assert fin.read_outcome(ws, NAME)["status"] == "published"


def test_start_refuses_while_a_publish_holds_the_lock(ws, home, monkeypatch):
    monkeypatch.setattr(pl, "START_PUBLISH_WAIT", 0.05)
    w = ws / "reviews" / NAME
    with ps._exclusive_lock(pl._publish_lock(w), 0):
        out = pl.cmd_start(w, topic="t", wrapper="run", agent_prefix="", skill_name="s",
                           workspace=ws)
    assert out["status"] == "refused" and out["error"].startswith(pl.PUBLISH_BUSY)
    assert state(w) == {}


def test_abandon_cli_refuses_a_missing_folder(ws, home):
    data = one_line(cli(ws, home, "abandon", ws / "nope"))
    assert data["status"] == "refused"


@pytest.mark.parametrize("args", [["revision-check", "NOPE", "--note", "n"],
                                  ["revision-publish", "NOPE"]])
def test_revision_commands_print_one_line(ws, home, args):
    args = [ws / "nope" if a == "NOPE" else a for a in args]
    data = one_line(cli(ws, home, *args))
    assert data["status"] == "refused" and "does not exist" in data["error"]


def test_outcome_replaces_a_ready_summary_when_the_run_stopped(ws, home):
    w = ws / "reviews" / NAME
    pl.init_run(w, ws, NAME, topic="t")
    with ps.Store(w).state_lock():
        s = state(w)
        s["last_next_at"] = "2020-01-01T00:00:00.000000Z"
        ps.Store(w).save_state(s)
    ctx = pl.pipeline_steps.make_ctx(w, ws, NAME)
    fin.step_summary(ctx, outcome="ready", reason=None)
    assert fin.summary_is_ready(ctx)
    out = pl.cmd_outcome(NAME, ws)
    assert out["status"] == "stopped"
    assert "Stopped: " in Path(out["summary_path"]).read_text(encoding="utf-8")
    assert not fin.summary_is_ready(ctx)


def test_anchor_unresolved_refuses_a_doi(ws, probed):
    out = pl.cmd_anchor(probed, title="T", author=None, year=None, doi="10.1/x", unresolved=True,
                        workspace=ws, runner=AcquireStub([]))
    assert out["status"] == "refused" and "--doi" in out["error"]


def test_a_resolved_anchor_replaces_the_unresolved_record_of_the_same_work(ws, probed):
    pl.cmd_anchor(probed, title="Moral Luck", author=None, year=None, unresolved=True,
                  quote_requested=True, description="the classic", workspace=ws,
                  runner=AcquireStub([]))
    stub = AcquireStub([(0, fx("acquire_exists.out.txt"), "")])
    pl.cmd_anchor(probed, title="Moral luck", author="Williams", year="1976", workspace=ws,
                  runner=stub)
    works = request(probed)["named_works"]
    assert len(works) == 1 and works[0]["author"] == "Williams"
    assert works[0]["quote_requested"] is True and works[0]["description"] == "the classic"


def test_an_unrelated_unresolved_record_stays(ws, probed):
    pl.cmd_anchor(probed, title=None, author="Nagel", year="1979", unresolved=True,
                  workspace=ws, runner=AcquireStub([]))
    pl.cmd_anchor(probed, title="Moral Luck", author="Williams", year="1976", workspace=ws,
                  runner=AcquireStub([(0, fx("acquire_exists.out.txt"), "")]))
    assert len(request(probed)["named_works"]) == 2


def test_anchor_cli_records_an_unresolved_work(ws, home, probed):
    data = one_line(cli(ws, home, "anchor", probed, "--unresolved", "--author", "Williams",
                        "--year", "1976"))
    assert data == {"status": "ok", "outcome": "recorded"}


# ----------------------------------------------------------- the next wait


@pytest.mark.parametrize("launch, expected", [
    ({"next_wait": 900}, 900.0),
    ({"next_wait": 900.0}, 900.0),
    ({}, None),
    ({"next_wait": True}, None),
    ({"next_wait": "900"}, None),
    ({"next_wait": 5}, None),
    ({"next_wait": 10**6}, None),
])
def test_stored_next_wait_falls_back_to_the_default(launch, expected):
    got = pl.stored_next_wait({"launch": launch})
    assert got == (pl.NEXT_WAIT if expected is None else expected)
    assert pl.stored_next_wait({}) == pl.NEXT_WAIT


def test_next_waits_as_long_as_start_stored(ws, home, monkeypatch):
    """With no timeout given, next waits the wait start stored, not the
    default: a worker that makes no progress holds the call that long."""
    monkeypatch.setattr(pl, "NEXT_WAIT_RANGE", (0, 7200))
    w = ws / "reviews" / NAME
    data = one_line(cli(ws, home, "start", w, "--topic", "t", *START))
    st = state(w)
    st["launch"]["next_wait"] = 0.6
    ps.Store(w).save_state(st)
    monkeypatch.setattr(pl.pipeline_worker, "worker_running", lambda workdir: True)
    began = time.monotonic()
    reply = pl.cmd_next(w, data["run"], 0, ensure=lambda *a, **k: "running", poll=0.01)
    elapsed = time.monotonic() - began
    assert reply["action"] == "wait"
    assert 0.6 <= elapsed < 0.6 + 2.0, elapsed


def test_start_journals_the_call_mode(ws, home, monkeypatch):
    """PL-55: a host's run shows whether it took the call-bound mode, and why."""
    w = ws / "reviews" / NAME
    monkeypatch.setenv("PHILLIT_CALL_BOUND", "0")
    pl.cmd_start(w, topic="t", wrapper="bash x", agent_prefix="p:", skill_name="p:s")
    ev = [e for e in journal(w) if e["event"] == "call_mode"][-1]
    assert ev["call_bound"] is False and ev["why"] == "PHILLIT_CALL_BOUND=0"
    assert ev["next_wait"] == pl.NEXT_WAIT


def test_a_call_bound_start_refuses_a_short_wait(ws, home, monkeypatch):
    w = ws / "reviews" / NAME
    monkeypatch.setenv("PHILLIT_CALL_BOUND", "1")
    monkeypatch.setenv("PHILLIT_NEXT_WAIT", "300")
    out = pl.cmd_start(w, topic="t", wrapper="bash x", agent_prefix="p:", skill_name="p:s")
    assert out["status"] == "refused" and str(pl.CALL_BOUND_MIN_WAIT) in out["error"]


# --- the finders' effort level (PL-72) ---------------------------------------


def test_finder_effort_defaults_to_medium_and_accepts_every_level_in_any_case(monkeypatch):
    assert pl.finder_effort_setting() == ("medium", None)
    monkeypatch.setenv("PHILLIT_FINDER_EFFORT", "   ")
    assert pl.finder_effort_setting() == ("medium", None)
    for level in ("low", "medium", "high", "xhigh", "max"):
        for raw in (level, level.upper(), f" {level.capitalize()} "):
            monkeypatch.setenv("PHILLIT_FINDER_EFFORT", raw)
            assert pl.finder_effort_setting() == (level, None)


@pytest.mark.parametrize("bad", ["ultra", "5", "extra high", "med\u0131um"])
def test_finder_effort_names_the_allowed_values_for_a_bad_one(monkeypatch, bad):
    monkeypatch.setenv("PHILLIT_FINDER_EFFORT", bad)
    value, error = pl.finder_effort_setting()
    assert value is None and "PHILLIT_FINDER_EFFORT" in error
    assert "low, medium, high, xhigh, max" in error


def test_start_stores_the_finder_effort_and_journals_it(ws, home):
    w = ws / "reviews" / NAME
    one_line(cli(ws, home, "start", w, "--topic", "t", *START,
                 env_extra={"PHILLIT_FINDER_EFFORT": "HIGH"}))
    assert state(w)["launch"]["finder_effort"] == "high"
    assert pl.stored_finder_effort(state(w)) == "high"
    mode = [json.loads(line) for line in
            (w / "intermediate_files" / "pipeline" / "journal.jsonl").read_text(
                encoding="utf-8").splitlines()]
    assert [e["finder_effort"] for e in mode if e["event"] == "call_mode"] == ["high"]
    # a continued review takes the current setting
    one_line(cli(ws, home, "start", w, env_extra={}))
    assert state(w)["launch"]["finder_effort"] == "medium"


def test_start_refuses_a_bad_finder_effort(ws, home):
    w = ws / "reviews" / NAME
    data = one_line(cli(ws, home, "start", w, "--topic", "t", *START,
                        env_extra={"PHILLIT_FINDER_EFFORT": "ultra"}))
    assert data["status"] == "refused" and "low, medium, high, xhigh, max" in data["error"]
    assert "owner" not in state(w)


def test_stored_finder_effort_falls_back_to_medium():
    assert pl.stored_finder_effort({}) == "medium"
    assert pl.stored_finder_effort({"launch": {"finder_effort": "ultra"}}) == "medium"
    assert pl.stored_finder_effort({"launch": "x"}) == "medium"
