# tests/test_hooks_json.py
import json
from pathlib import Path

HOOKS = json.loads(
    (Path(__file__).parent.parent / "hooks" / "hooks.json").read_text(encoding="utf-8")
)["hooks"]


def _commands(event):
    return [h["command"] for entry in HOOKS.get(event, []) for h in entry["hooks"]]


def _matchers_for(event, script):
    return [
        entry.get("matcher")
        for entry in HOOKS.get(event, [])
        if any(script in h["command"] for h in entry["hooks"])
    ]


def test_sessionstart_runs_bootstrap_only():
    cmds = _commands("SessionStart")
    assert any("setup-environment.sh" in c for c in cmds)
    assert not any("check-updates" in c for c in cmds)  # removed


def test_intrusive_hooks_are_gated_by_fast_gate():
    # Per-call gates route through hooks/fast_gate.sh: marker check + needle
    # pre-filter keep uv (and a possible cold venv build) off the fast path.
    pre = _commands("PreToolUse") + _commands("PostToolUse")
    bib = [c for c in pre if "validate_bib_write.py" in c]
    bash = [c for c in pre if "block_background_bash.py" in c]
    assert bib and bash
    for c in bib + bash:
        assert "fast_gate.sh" in c
        assert "${CLAUDE_PLUGIN_ROOT}" in c
    for c in bib:
        assert '" .bib ' in c        # needle argument precedes the script
    for c in bash:
        assert '" run_in_background ' in c


def test_no_dispatch_gate_is_wired():
    # Agents now start inside the workflow, which a PreToolUse gate on the
    # Agent/Task tools never sees; the foreground-dispatch hook is gone.
    matchers = {e.get("matcher") for e in HOOKS["PreToolUse"]}
    assert not matchers & {"Agent", "Task", "Workflow"}
    assert not any("block_subagent_background_dispatch" in c for c in _commands("PreToolUse"))
    assert not any("subagent_type" in c for c in _commands("PreToolUse"))


def test_ledger_write_gate_wired_for_every_file_editing_tool():
    # The ledgers are the evidence-tier attestation authority, so a
    # tool-write to one must be BLOCKED -- which requires PreToolUse (a
    # PostToolUse hook cannot stop the write). Every file-editing tool needs
    # its own matcher: hook matchers dispatch by TOOL NAME, so unlike a
    # permission rule -- where Edit(path) covers Write/Edit/NotebookEdit -- an
    # "Edit" matcher does not also receive NotebookEdit events (external
    # review, 2026-08-05). Edit had no PreToolUse hook at all before this gate.
    matchers = set(_matchers_for("PreToolUse", "block_ledger_write.py"))
    assert matchers == {"Write", "Edit", "NotebookEdit"}
    cmds = [c for c in _commands("PreToolUse") if "block_ledger_write.py" in c]
    # Three tools, each wired twice: once per needle (a ledger name, or the
    # pipeline folder whose records agents must not write).
    assert len(cmds) == 6
    for c in cmds:
        assert "fast_gate.sh" in c
        assert "${CLAUDE_PLUGIN_ROOT}" in c
    for needle in ('" _ledger- ', '" pipeline '):  # needle argument precedes the script
        with_needle = [c for c in cmds if needle in c]
        assert len(with_needle) == 3, needle
    for matcher in ("Write", "Edit", "NotebookEdit"):
        per_tool = [e for e in HOOKS["PreToolUse"] if e.get("matcher") == matcher
                    and any("block_ledger_write.py" in h["command"] for h in e["hooks"])]
        assert len(per_tool) == 2, matcher
    # It must not be wired as PostToolUse, where it could not block.
    assert not _matchers_for("PostToolUse", "block_ledger_write.py")


def test_plumbing_hooks_fail_open_with_visible_message():
    # Gate-failure policy (CLAUDE.md): plumbing gates fail OPEN and loud. uv
    # exits 2 when the cold venv build fails (e.g. offline); propagated from a
    # PreToolUse hook, exit 2 hard-blocks the tool call and bricks the
    # workspace. Every gate command needs an || echo fallback that surfaces
    # the failure as a systemMessage instead.
    for c in _commands("PreToolUse") + _commands("PostToolUse"):
        if "fast_gate.sh" in c or "phillit-run" in c:
            assert "|| echo" in c, f"no fail-open fallback: {c}"
            assert "systemMessage" in c, f"fallback is silent: {c}"


def test_subagentstop_routes_to_bib_hook():
    # No matcher: the hook fires for all SubagentStop events and self-scopes internally
    # (.phillit marker + tolerant agent_type + an active review that workdir.py resolve
    # locates). Robust to plugin namespacing: a matcher made only of letters, hyphens
    # and "|" is read by Claude Code as a list of exact names, so a bare
    # "domain-literature-researcher" would never match the type
    # "phillit:domain-literature-researcher" and would switch the gate off.
    entries = HOOKS["SubagentStop"]
    assert len(entries) == 1
    assert "matcher" not in entries[0]
    assert "subagent_stop_bib.sh" in entries[0]["hooks"][0]["command"]
