"""The workflow script workflows/review-pipeline.js.

The script is a thin executor: it asks the pipeline's `next` command (through
the step-runner agent) what to do, starts the agents it is told to start, and
settles each action by its id. Everything is tested against a stateful fake of
the step-runner (tests/js/run_workflow_stub.mjs), which records the `--settled`
value of each call. The behavioural tests need node and skip without it; the
literal checks run in plain Python.
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "workflows" / "review-pipeline.js"
STUB = Path(__file__).parent / "js" / "run_workflow_stub.mjs"
sys.path.insert(0, str(Path(__file__).parent))
from pipeline_harness import pl  # noqa: E402

PREFIX = "phillit:"  # a prefix the test passes in as data, as pipeline.py would
ARGS = {
    "workdir": "/ws/review",
    "run": "abc123",
    "next_command": "bash /plugin/bin/run pipeline.py next /ws/review --run abc123 --settled ",
    "agent_prefix": PREFIX,
    "skill_name": "literature-review",
    "step_timeout_ms": 560000,
}

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def run(scenario):
    proc = subprocess.run(
        ["node", str(STUB), str(SCRIPT)],
        input=json.dumps(scenario), capture_output=True, text=True, encoding="utf-8",
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def agents_action(id_, n=2, phase="Research"):
    return {
        "action": "agents", "id": id_, "phase": phase,
        "agents": [
            {"agent": "literature-finder", "label": f"Domain {i}: Topic {i}",
             "prompt": f"Read your brief at `/ws/brief-{i}.md` and carry it out."}
            for i in range(1, n + 1)
        ],
    }


def done(status="published"):
    return {"action": "done", "id": 99, "status": status, "summary_path": "/ws/s.md"}


def fan_out_calls(t):
    return [c for c in t["calls"] if not c["opts"]["agentType"].endswith("step-runner")]


# --- Python-only checks --------------------------------------------------------

FORBIDDEN = ("phillit:", "phillit-run", "PHILLIT_ROOT", "hooks.json", "fast_gate",
             "SessionStart", ".claude-plugin", "Date.now", "Math.random", "import(",
             "require(")


def test_script_contains_no_forbidden_literal():
    text = SCRIPT.read_text(encoding="utf-8")
    for literal in FORBIDDEN:
        assert literal not in text, literal
    assert not re.search(r"^\s*import\s", text, re.M)
    assert "new Date" not in text


def test_meta_is_the_first_statement_and_a_pure_literal():
    text = SCRIPT.read_text(encoding="utf-8")
    assert text.startswith("export const meta = {")
    block = text[:text.index("\n}\n") + 3]
    assert "name: 'review-pipeline'" in block
    titles = re.findall(r"title: '([^']+)'", block)
    # Only the stages in which something shows; Build, Deliver and Publish run
    # inside the pipeline's worker and would be empty groups.
    assert titles == ["Plan", "Research", "Evidence", "Outline", "Write", "Check"]
    # A pure literal: no call, no template string, no spread, no reference.
    assert "(" not in block.replace("description: '", "").split("phases")[1]
    assert "`" not in block and "..." not in block
    description = re.search(r"description: '([^']*)'", block).group(1)
    assert "literature review" in description and "skill" in description


def test_the_body_repeats_the_phase_titles_and_never_reads_meta():
    text = SCRIPT.read_text(encoding="utf-8")
    block, body = text[:text.index("\n}\n") + 3], text[text.index("\n}\n") + 3:]
    titles = re.findall(r"title: '([^']+)'", block)
    listed = re.search(r"const PHASE_TITLES = \[([^\]]*)\]", body).group(1)
    assert re.findall(r"'([^']+)'", listed) == titles
    stages = re.search(r"const PIPELINE_STAGES = \[([^\]]*)\]", body).group(1)
    assert tuple(re.findall(r"'([^']+)'", stages)) == pl.PHASES
    code = "\n".join(line for line in body.splitlines() if not line.strip().startswith("//"))
    assert not re.search(r"\bmeta\b", code)


# --- behaviour against the stub ------------------------------------------------


@needs_node
@pytest.mark.parametrize("scenario", [
    {"hasArgs": False},
    {"args": {k: v for k, v in ARGS.items() if k != "next_command"}},
    {"args": {k: v for k, v in ARGS.items() if k != "run"}},
    {"args": {**ARGS, "workdir": ""}},
    {"args": {**ARGS, "agent_prefix": None}},
    {"args": {k: v for k, v in ARGS.items() if k != "step_timeout_ms"}},
    {"args": {**ARGS, "step_timeout_ms": 0}},
    {"args": {**ARGS, "step_timeout_ms": "560000"}},
    {"args": {**ARGS, "step_timeout_ms": 1.5}},
])
def test_bare_start_is_blocked_and_runs_nothing(scenario):
    t = run(scenario)
    assert t["result"]["status"] == "blocked"
    assert t["result"]["reason"].startswith("Start a review with the ")
    assert t["calls"] == []


@needs_node
def test_bare_start_names_the_skill_from_args_when_it_has_one():
    t = run({"args": {"skill_name": "phillit:literature-review"}})
    assert t["result"]["reason"] == "Start a review with the phillit:literature-review skill."
    assert run({"hasArgs": False})["result"]["reason"] == (
        "Start a review with the literature-review skill.")


@needs_node
def test_empty_agent_prefix_is_accepted():
    t = run({"args": {**ARGS, "agent_prefix": ""}, "replies": [done()]})
    assert t["result"]["status"] == "published"
    assert t["calls"][0]["opts"]["agentType"] == "step-runner"


@needs_node
def test_agents_action_dispatches_each_entry_once_with_prefix_and_prompt_unchanged():
    action = agents_action(1)
    t = run({"args": ARGS, "replies": [action, done()]})
    fan = fan_out_calls(t)
    assert len(fan) == 2
    for call, entry in zip(fan, action["agents"]):
        assert call["opts"]["agentType"] == PREFIX + "literature-finder"
        assert call["prompt"] == entry["prompt"]
        assert call["opts"]["label"] == entry["label"]
        assert call["opts"]["phase"] == "Research"
    assert t["phases"] == ["Research"]
    assert t["result"]["status"] == "published"


@needs_node
def test_step_runner_prompt_and_options():
    t = run({"args": ARGS, "replies": [done()]})
    call = t["calls"][0]
    assert call["opts"]["agentType"] == PREFIX + "step-runner"
    assert call["opts"]["label"] == "Ask the pipeline for the next step"
    assert call["opts"]["phase"] == "Plan"
    assert call["opts"]["schema"]["required"] == ["line"]
    assert call["prompt"] == (
        'Run this command with the Bash tool in the foreground with timeout 560000, '
        'and return its stdout line unchanged in "line":\n' + ARGS["next_command"] + "0")


@needs_node
def test_next_call_settles_the_id_of_the_action_it_dispatched():
    t = run({"args": ARGS, "replies": [agents_action(7), agents_action(8), done()]})
    assert t["settled"] == ["0", "7", "8"]


@needs_node
def test_a_repeated_agents_id_is_not_dispatched_twice():
    t = run({"args": ARGS, "replies": [agents_action(3), agents_action(3), done()]})
    assert len(fan_out_calls(t)) == 2
    assert t["settled"] == ["0", "3", "3"]  # settled again, in case the first reply was lost


@needs_node
def test_a_throwing_agent_does_not_end_the_run_and_the_action_is_settled():
    t = run({"args": ARGS, "throwingLabels": ["domain 1"],
             "replies": [agents_action(5), done("blocked")]})
    assert len(fan_out_calls(t)) == 2
    assert t["settled"] == ["0", "5"]
    assert t["result"]["status"] == "blocked"


@needs_node
def test_one_unparsable_reply_is_retried_with_the_same_command():
    t = run({"args": ARGS, "replies": ["not json", done()]})
    assert t["result"]["status"] == "published"
    assert t["settled"] == ["0", "0"]


@needs_node
def test_one_thrown_step_runner_is_retried():
    t = run({"args": ARGS, "replies": [{"throw": "boom"}, done()]})
    assert t["result"]["status"] == "published"


@needs_node
@pytest.mark.parametrize("bad", [
    ["not json", "{also not json"],
    ["[1, 2]", "42"],                                   # valid JSON, not an object
    [{"throw": "a"}, {"throw": "b"}],
    [{"noLine": True}, {"noLine": True}],
    [{"action": "teleport", "id": 1}, {"action": "teleport", "id": 1}],   # unknown action
    [{"id": 1}, {"id": 1}],                             # no action
    [{"action": "agents", "id": "1", "phase": "Plan", "agents": []},
     {"action": "agents", "id": "1", "phase": "Plan", "agents": []}],     # unusable agents reply
])
def test_two_failed_replies_in_a_row_return_stopped(bad):
    t = run({"args": ARGS, "replies": bad + [done()], "whenExhausted": "error"})
    assert t["result"]["status"] == "stopped"
    assert t["result"]["reason"]
    assert len(t["calls"]) == 2


@needs_node
def test_a_failure_then_a_good_reply_then_a_failure_is_not_a_streak():
    t = run({"args": ARGS, "replies": ["x", {"action": "wait", "id": 1}, "y", done()]})
    assert t["result"]["status"] == "published"


@needs_node
def test_wait_loops_and_settles_its_own_integer_id():
    t = run({"args": ARGS, "replies": [{"action": "wait", "id": 4}, {"action": "wait"},
                                       {"action": "wait", "id": 4}, done()]})
    assert t["result"]["status"] == "published"
    assert t["settled"] == ["0", "4", "4", "4"]
    assert fan_out_calls(t) == []


@needs_node
def test_action_is_compared_case_insensitively():
    t = run({"args": ARGS, "replies": [{"action": "WAIT", "id": 1}, {"action": "Done", "id": 2,
                                                                      "status": "published"}]})
    assert t["result"] == {"action": "Done", "id": 2, "status": "published"}


@needs_node
@pytest.mark.parametrize("action", ["done", "superseded"])
def test_done_and_superseded_return_the_reply(action):
    reply = {"action": action, "id": 12, "status": "blocked", "summary_path": "/ws/s.md",
             "reason": "r"}
    t = run({"args": ARGS, "replies": [reply]})
    assert t["result"] == reply
    assert len(t["calls"]) == 1


@needs_node
def test_the_turn_cap_returns_stopped():
    t = run({"args": ARGS, "replies": []})  # the fake answers wait forever
    assert t["result"] == {"status": "stopped", "reason": "turn limit"}
    assert len(t["calls"]) == 400
    assert set(t["settled"][1:]) == {"1"}


@needs_node
def test_phase_follows_the_agents_action():
    t = run({"args": ARGS, "replies": [agents_action(1, 1, "Research"),
                                       agents_action(2, 1, "Write"), done()]})
    assert t["phases"] == ["Research", "Write"]
    assert [c["opts"]["phase"] for c in t["calls"] if c["opts"]["label"] == "Ask the pipeline for the next step"] == [
        "Plan", "Research", "Write"]


@needs_node
def test_an_agents_reply_with_an_unknown_phase_is_a_failed_reply():
    bad = agents_action(3, phase="Teleport")
    t = run({"args": ARGS, "replies": [bad, bad, done()], "whenExhausted": "error"})
    assert t["result"]["status"] == "stopped" and "unknown phase" in t["result"]["reason"]
    assert fan_out_calls(t) == [] and t["phases"] == []


@needs_node
def test_one_unknown_phase_is_retried_and_the_run_goes_on():
    t = run({"args": ARGS, "replies": [agents_action(3, phase="Teleport"), agents_action(3),
                                       done()]})
    assert t["result"]["status"] == "published"
    assert len(fan_out_calls(t)) == 2 and t["settled"] == ["0", "0", "3"]


@needs_node
def test_a_throwing_phase_still_starts_the_agents_and_settles_the_id():
    t = run({"args": ARGS, "throwingPhase": True, "replies": [agents_action(4), done()]})
    assert len(fan_out_calls(t)) == 2
    assert t["settled"] == ["0", "4"] and t["result"]["status"] == "published"


@needs_node
def test_a_fan_out_that_throws_all_the_way_out_still_settles_the_id():
    """parallel() throws and the log line about it throws too: the error
    leaves startAgents, and the id is settled all the same."""
    t = run({"args": ARGS, "throwingParallel": True, "throwingLogMatching": "fan-out",
             "replies": [agents_action(6), done()]})
    assert t["settled"] == ["0", "6"] and t["result"]["status"] == "published"
    assert any(x.startswith("starting the agents failed") for x in t["logs"])


@needs_node
def test_a_progress_line_per_new_stage_and_one_at_the_end():
    wait_ev = {"action": "wait", "id": 1, "phase": "Evidence"}
    t = run({"args": ARGS, "replies": [agents_action(1, 1, "Research"), wait_ev, wait_ev,
                                       agents_action(2, 1, "Outline"), done()]})
    stages = [x for x in t["logs"] if x.startswith("Stage: ") or x.startswith("The pipeline")]
    assert stages == ["Stage: Research", "Stage: Evidence", "Stage: Outline",
                      "The pipeline finished: published"]


@needs_node
def test_a_log_that_throws_never_ends_the_run():
    t = run({"args": ARGS, "replies": [agents_action(1, 1, "Research"), done()],
             "throwingLogMatching": "Stage: "})
    assert t["result"]["status"] == "published"


@needs_node
def test_wait_with_a_new_phase_shows_it():
    """A wait that names a shown phase other than the current one shows it
    before the next step-runner call runs under it."""
    wait_ev = {"action": "wait", "id": 1, "phase": "Evidence"}
    t = run({"args": ARGS, "replies": [agents_action(1, 1, "Research"), wait_ev, wait_ev,
                                       done()]})
    assert t["phases"] == ["Research", "Evidence"]
    labelled = [c["opts"]["phase"] for c in t["calls"]
                if c["opts"]["label"] == "Ask the pipeline for the next step"]
    assert labelled == ["Plan", "Research", "Evidence", "Evidence"]


@needs_node
def test_wait_with_the_same_phase_calls_no_phase():
    wait_re = {"action": "wait", "id": 1, "phase": "Research"}
    t = run({"args": ARGS, "replies": [agents_action(1, 1, "Research"), wait_re, done()]})
    assert t["phases"] == ["Research"]
    # a phase the script does not show (Build) and a missing phase call none
    t = run({"args": ARGS, "replies": [{"action": "wait", "id": 1, "phase": "Build"},
                                       {"action": "wait", "id": 1}, done()]})
    assert t["phases"] == []


@needs_node
def test_a_throwing_phase_on_a_wait_does_not_end_the_run():
    wait_ev = {"action": "wait", "id": 1, "phase": "Evidence"}
    t = run({"args": ARGS, "throwingPhase": True, "replies": [wait_ev, done()]})
    assert t["result"]["status"] == "published"
    assert any("could not be shown" in x for x in t["logs"])


@needs_node
def test_effort_reaches_the_agent_options_only_when_allowed():
    entries = [("max", True), ("medium", True), ("low", True), ("xhigh", True), ("high", True),
               ("ultra", False), ("", False), (None, False), (3, False), ("HIGH", False)]
    action = agents_action(1, 1)
    action["agents"] = [{**action["agents"][0], "label": f"Domain {i}", "effort": e}
                        for i, (e, _) in enumerate(entries)]
    action["agents"].append({**action["agents"][0], "label": "no effort"})
    action["agents"][-1].pop("effort")
    t = run({"args": ARGS, "replies": [action, done()]})
    assert t["result"]["status"] == "published"
    calls = {c["opts"]["label"]: c["opts"] for c in fan_out_calls(t)}
    for i, (e, allowed) in enumerate(entries):
        opts = calls[f"Domain {i}"]
        assert (opts.get("effort") == e) if allowed else ("effort" not in opts), (e, opts)
    assert "effort" not in calls["no effort"]
