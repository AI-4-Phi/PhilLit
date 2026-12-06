"""Tests for hooks/fast_gate.sh — the cheap shell pre-filter in front of the
per-call uv-backed gates (PreToolUse/PostToolUse).

The gate must:
- no-op (exit 0, no uv) outside a PhilLit workspace,
- no-op (exit 0, no uv) when stdin lacks the needle,
- pipe the captured stdin into the Python gate via phillit-run on a hit,
- propagate the wrapper's exit status so hooks.json's || echo fallback fires,
- fail open but LOUD on mis-wired arguments.
"""
import json
import os
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).parent.parent


def _plugin_root(tmp_path):
    """Minimal plugin copy: fast_gate.sh + phillit-run + a stub gate script."""
    root = tmp_path / "plugin"
    (root / "bin").mkdir(parents=True)
    (root / "hooks").mkdir()
    for rel in ("hooks/fast_gate.sh", "bin/phillit-run"):
        (root / rel).write_text((REPO / rel).read_text(encoding="utf-8"), encoding="utf-8")
    (root / "hooks" / "h.py").write_text("print('ran')", encoding="utf-8")
    return root


def _fake_uv(tmp_path):
    """A stub `uv` that prints how it was called instead of running anything."""
    d = tmp_path / "fakebin"
    d.mkdir()
    fake = d / "uv"
    fake.write_text(
        '#!/usr/bin/env bash\n'
        'echo "ARGS=$*"\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    return fake


def _run(root, args, env_extra, stdin=""):
    return subprocess.run(
        ["bash", str(root / "hooks" / "fast_gate.sh"), *args],
        input=stdin, capture_output=True, text=True,
        env={**os.environ, **env_extra},
    )


def test_noops_without_marker(tmp_path):
    root = _plugin_root(tmp_path)
    proj = tmp_path / "someproject"
    proj.mkdir()
    # Broken uv proves uv is never touched: a hit would fail loudly.
    result = _run(root, [".bib", "hooks/h.py"],
                  {"CLAUDE_PROJECT_DIR": str(proj), "PHILLIT_UV": "/nonexistent/uv",
                   "HOME": str(tmp_path)},
                  stdin='{"tool_input": {"file_path": "x.bib"}}')
    assert result.returncode == 0
    assert result.stdout.strip() == ""


def test_noops_on_needle_miss(tmp_path):
    root = _plugin_root(tmp_path)
    proj = tmp_path / "workspace"
    (proj / ".phillit").mkdir(parents=True)
    result = _run(root, [".bib", "hooks/h.py"],
                  {"CLAUDE_PROJECT_DIR": str(proj), "PHILLIT_UV": "/nonexistent/uv",
                   "HOME": str(tmp_path)},
                  stdin='{"tool_input": {"file_path": "notes.md", "content": "plain text"}}')
    assert result.returncode == 0
    assert result.stdout.strip() == ""


def test_invokes_gate_on_needle_hit(tmp_path):
    root = _plugin_root(tmp_path)
    fake = _fake_uv(tmp_path)
    proj = tmp_path / "workspace"
    (proj / ".phillit").mkdir(parents=True)
    result = _run(root, [".bib", "hooks/h.py"],
                  {"CLAUDE_PROJECT_DIR": str(proj), "PHILLIT_UV": str(fake),
                   "HOME": str(tmp_path)},
                  stdin='{"tool_input": {"file_path": "refs.bib"}}')
    assert result.returncode == 0, result.stderr
    assert "ARGS=run --locked --no-dev --project" in result.stdout
    assert result.stdout.rstrip().endswith("/hooks/h.py")


def test_forwards_stdin_to_gate(tmp_path):
    # The Python gates read the hook JSON from stdin; the pre-filter consumes
    # stdin for the needle test, so it must re-pipe the captured input.
    root = _plugin_root(tmp_path)
    (root / "hooks" / "h.py").write_text(
        "import sys; sys.stdout.write('GOT:' + sys.stdin.read())", encoding="utf-8")
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    (fakebin / "uv").write_text(
        "#!/usr/bin/env bash\nshift 5  # drop: run --locked --no-dev --project <ROOT>\nexec python3 \"$@\"\n",
        encoding="utf-8")
    (fakebin / "uv").chmod(0o755)
    proj = tmp_path / "workspace"
    (proj / ".phillit").mkdir(parents=True)
    payload = '{"tool_input": {"file_path": "refs.bib", "content": "@article{x,"}}'
    result = _run(root, [".bib", "hooks/h.py"],
                  {"CLAUDE_PROJECT_DIR": str(proj), "PHILLIT_UV": str(fakebin / "uv"),
                   "HOME": str(tmp_path)},
                  stdin=payload)
    assert result.returncode == 0, result.stderr
    assert f"GOT:{payload}" in result.stdout


def test_needle_matches_case_insensitively(tmp_path):
    # macOS and Windows filesystems are case-insensitive, so "REFS.BIB" and
    # "ENRICHMENT_LEDGER-x.JSON" name the same files as their lowercase
    # spellings -- a case-sensitive pre-filter would skip the gate entirely.
    # Widening the pre-filter is always safe: more calls reach the Python
    # gate, which
    # decides properly.
    root = _plugin_root(tmp_path)
    fake = _fake_uv(tmp_path)
    proj = tmp_path / "workspace"
    (proj / ".phillit").mkdir(parents=True)
    for needle, path in ((".bib", "REFS.BIB"),
                         ("_ledger-", "json/ENRICHMENT_LEDGER-b.JSON")):
        result = _run(root, [needle, "hooks/h.py"],
                      {"CLAUDE_PROJECT_DIR": str(proj), "PHILLIT_UV": str(fake),
                       "HOME": str(tmp_path)},
                      stdin='{"tool_input": {"file_path": "%s"}}' % path)
        assert result.returncode == 0, result.stderr
        assert "ARGS=run --locked" in result.stdout, (needle, path)


def test_ledger_needle_reaches_the_real_gate_end_to_end(tmp_path):
    # The unit tests exercise block_ledger_write.py directly; this pins the
    # whole chain (marker -> needle -> phillit-run -> gate) for both the deny
    # and the content-mention-only allow, which is where a prefilter
    # over-approximation could otherwise leak a false block.
    root = _plugin_root(tmp_path)
    (root / "hooks" / "block_ledger_write.py").write_text(
        (REPO / "hooks" / "block_ledger_write.py").read_text(encoding="utf-8"),
        encoding="utf-8")
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    (fakebin / "uv").write_text(
        "#!/usr/bin/env bash\nshift 5\nexec python3 \"$@\"\n", encoding="utf-8")
    (fakebin / "uv").chmod(0o755)
    proj = tmp_path / "workspace"
    (proj / ".phillit").mkdir(parents=True)
    env = {"CLAUDE_PROJECT_DIR": str(proj), "PHILLIT_UV": str(fakebin / "uv"),
           "HOME": str(tmp_path)}

    denied = _run(root, ["_ledger-", "hooks/block_ledger_write.py"], env,
                  stdin='{"tool_name": "Write", "tool_input": {"file_path":'
                        ' "reviews/x/intermediate_files/json/'
                        'enrichment_ledger-literature-domain-1.json"}}')
    assert denied.returncode == 0, denied.stderr
    assert '"permissionDecision": "deny"' in denied.stdout

    allowed = _run(root, ["_ledger-", "hooks/block_ledger_write.py"], env,
                   stdin='{"tool_name": "Write", "tool_input": {"file_path":'
                         ' "docs/notes.md", "content":'
                         ' "see enrichment_ledger-b.json"}}')
    assert allowed.returncode == 0, allowed.stderr
    assert allowed.stdout.strip() == "{}"


def _real_ledger_gate(tmp_path):
    """A plugin root holding the real ledger/records gate, a uv shim that runs it
    with python3, and a marked workspace; returns (root, env)."""
    root = _plugin_root(tmp_path)
    (root / "hooks" / "block_ledger_write.py").write_text(
        (REPO / "hooks" / "block_ledger_write.py").read_text(encoding="utf-8"),
        encoding="utf-8")
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    (fakebin / "uv").write_text(
        "#!/usr/bin/env bash\nshift 5\nexec python3 \"$@\"\n", encoding="utf-8")
    (fakebin / "uv").chmod(0o755)
    proj = tmp_path / "workspace"
    (proj / ".phillit").mkdir(parents=True)
    return root, {"CLAUDE_PROJECT_DIR": str(proj), "PHILLIT_UV": str(fakebin / "uv"),
                  "HOME": str(tmp_path)}


def _gate_needles():
    """The needles hooks.json wires for block_ledger_write.py, read from the
    file so the two cannot drift apart."""
    hooks = json.loads((REPO / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    return {re.search(r'fast_gate\.sh" (\S+) hooks/block_ledger_write\.py', h["command"]).group(1)
            for entry in hooks["hooks"]["PreToolUse"] for h in entry["hooks"]
            if "block_ledger_write.py" in h["command"]}


def _pipeline_needles():
    """The needle for the records gate: the one that the records folder's
    path contains."""
    return {n for n in _gate_needles() - {"_ledger-"}
            if n.lower() in "intermediate_files/pipeline/records"}


def _needles_reaching(path: str) -> set:
    """The wired needles a path's own text contains (case-insensitively, as
    fast_gate.sh matches)."""
    return {n for n in _gate_needles() if n.lower() in path.lower()}


def test_pipeline_needle_reaches_the_real_gate_end_to_end(tmp_path):
    # Marker -> needle -> phillit-run -> gate, for a records write (deny, with
    # a Windows path and a mixed-case path too), for the files agents DO write
    # (allow), and for a mere content mention of the folder (allow).
    root, env = _real_ledger_gate(tmp_path)
    needles = _pipeline_needles()
    assert len(needles) == 1
    needle = needles.pop()

    def call(path, content=""):
        payload = json.dumps({"tool_name": "Write",
                              "tool_input": {"file_path": path, "content": content}})
        out = _run(root, [needle, "hooks/block_ledger_write.py"], env, stdin=payload)
        assert out.returncode == 0, out.stderr
        return out.stdout.strip()

    base = "/ws/reviews/x/intermediate_files/pipeline/"
    assert '"permissionDecision": "deny"' in call(base + "records/research-1.json")
    assert '"permissionDecision": "deny"' in call(base + "state.json")
    assert '"permissionDecision": "deny"' in call(base + "journal.jsonl")
    assert '"permissionDecision": "deny"' in call(
        "C:\\ws\\reviews\\x\\intermediate_files\\pipeline\\records\\plan.json")
    assert '"permissionDecision": "deny"' in call(
        "/WS/Reviews/X/Intermediate_Files/PIPELINE/Records/plan.json")
    assert call(base + "reports/plan.json") == "{}"
    assert call(base + "plan.json") == "{}"
    assert call(base + "outline.json") == "{}"
    assert call("/ws/notes.md", content="see intermediate_files/pipeline/records") == "{}"


def test_pipeline_needle_matches_case_insensitively_and_with_windows_paths(tmp_path):
    root = _plugin_root(tmp_path)
    fake = _fake_uv(tmp_path)
    proj = tmp_path / "workspace"
    (proj / ".phillit").mkdir(parents=True)
    needle = _pipeline_needles().pop()
    for path in (r"C:\ws\x\intermediate_files\pipeline\state.json",
                 "/ws/x/INTERMEDIATE_FILES/PIPELINE/state.json"):
        result = _run(root, [needle, "hooks/h.py"],
                      {"CLAUDE_PROJECT_DIR": str(proj), "PHILLIT_UV": str(fake),
                       "HOME": str(tmp_path)},
                      stdin=json.dumps({"tool_input": {"file_path": path}}))
        assert result.returncode == 0, result.stderr
        assert "ARGS=run --locked" in result.stdout, path


def test_describe_store_paths_reach_the_real_gate_end_to_end(tmp_path):
    # Every path the gate protects under research/describe/ carries a wired
    # needle (Windows and mixed-case spellings too), and the gate behind it
    # denies the store and allows the describer's own output file.
    root, env = _real_ledger_gate(tmp_path)

    def call(path, content=""):
        payload = json.dumps({"tool_name": "Write",
                              "tool_input": {"file_path": path, "content": content}})
        needles = _needles_reaching(payload)
        assert needles, path
        outs = set()
        for needle in needles:
            out = _run(root, [needle, "hooks/block_ledger_write.py"], env, stdin=payload)
            assert out.returncode == 0, out.stderr
            outs.add(out.stdout.strip())
        assert len(outs) == 1, outs
        return outs.pop()

    base = "/ws/reviews/x/intermediate_files/research/describe/"
    for path in (base + "index/" + "a" * 64 + ".json", base + "batch-1.json",
                 "C:\\ws\\x\\intermediate_files\\research\\describe\\index\\a.json",
                 "/WS/X/Intermediate_Files/RESEARCH/Describe/Batch-2.json"):
        assert '"permissionDecision": "deny"' in call(path), path
    assert call("/ws/reviews/x/intermediate_files/research/describe-1.out.json") == "{}"


def test_propagates_uv_failure_for_fail_open_fallback(tmp_path):
    # Gate-failure policy: plumbing fails open + loud. The nonzero exit must
    # reach hooks.json so its `|| echo systemMessage` fallback fires.
    root = _plugin_root(tmp_path)
    proj = tmp_path / "workspace"
    (proj / ".phillit").mkdir(parents=True)
    result = _run(root, [".bib", "hooks/h.py"],
                  {"CLAUDE_PROJECT_DIR": str(proj), "PHILLIT_UV": "/nonexistent/uv",
                   "HOME": str(tmp_path)},
                  stdin='{"tool_input": {"file_path": "refs.bib"}}')
    assert result.returncode != 0


def test_wrong_args_fail_open_loud(tmp_path):
    root = _plugin_root(tmp_path)
    proj = tmp_path / "workspace"
    (proj / ".phillit").mkdir(parents=True)
    result = _run(root, [".bib"],  # missing the script argument
                  {"CLAUDE_PROJECT_DIR": str(proj), "HOME": str(tmp_path)},
                  stdin='{"tool_input": {"file_path": "refs.bib"}}')
    assert result.returncode == 0
    assert "systemMessage" in result.stdout


def test_fast_gate_is_executable():
    assert os.access(REPO / "hooks" / "fast_gate.sh", os.X_OK)


def test_view_paths_reach_the_real_gate_end_to_end(tmp_path):
    # A view path carries the wired views needle (any case), and the gate
    # behind it denies it. A Windows path (backslashes, JSON-escaped) carries
    # no needle: accepted, the views are not attested state.
    root, env = _real_ledger_gate(tmp_path)
    views = {n for n in _gate_needles() if n.lower() in "intermediate_files/views/x"}
    assert views == {"files/views"}

    def call(path):
        payload = json.dumps({"tool_name": "Write",
                              "tool_input": {"file_path": path, "content": ""}})
        assert "files/views" in _needles_reaching(path), path
        out = _run(root, ["files/views", "hooks/block_ledger_write.py"], env, stdin=payload)
        assert out.returncode == 0, out.stderr
        return out.stdout.strip()

    for path in ("/ws/reviews/x/intermediate_files/views/section-1.bib",
                 "/WS/X/Intermediate_Files/Views/low-works.md"):
        assert '"permissionDecision": "deny"' in call(path), path
    assert "files/views" not in _needles_reaching("/ws/reviews/x/synthesis-section-1.md")
