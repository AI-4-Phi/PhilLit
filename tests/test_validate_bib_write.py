"""Tests for validate_bib_write.py - BibTeX validation hook.

Pins the Claude Code hook protocol contract:
- PreToolUse(Write): deny via hookSpecificOutput.permissionDecision +
  permissionDecisionReason (exit 0); allow via plain {}.
- PostToolUse(Edit): block via top-level {"decision": "block", "reason"} (exit 0).
The hook must never crash and never exit non-zero on malformed input.
"""

import json
import subprocess
import sys
from pathlib import Path

HOOK = Path(__file__).parent.parent / "hooks" / "validate_bib_write.py"

VALID_BIB = """@article{frankfurt1971freedom,
  author = {Frankfurt, Harry G.},
  title = {Freedom of the Will and the Concept of a Person},
  journal = {The Journal of Philosophy},
  year = {1971},
  note = {CORE ARGUMENT: Identifies persons with second-order volitions.}
}
"""

# Missing required field `journal` for @article -> check_required_fields error
INVALID_BIB = """@article{wolf1990freedom,
  author = {Wolf, Susan},
  title = {Freedom Within Reason},
  year = {1990}
}
"""


def run_hook(stdin_text: str) -> tuple[dict, int]:
    """Run the hook with stdin text; return (parsed stdout JSON, exit code)."""
    proc = subprocess.run(
        [sys.executable, str(HOOK)],
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.stdout.strip(), f"hook produced no stdout; stderr: {proc.stderr}"
    return json.loads(proc.stdout), proc.returncode


def write_payload(file_path: str, content: str) -> str:
    return json.dumps(
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Write",
            "tool_input": {"file_path": file_path, "content": content},
        }
    )


class TestPreToolUseWrite:
    def test_valid_bib_allows_with_empty_object(self):
        out, code = run_hook(write_payload("reviews/x/literature.bib", VALID_BIB))
        assert out == {}
        assert code == 0

    def test_invalid_bib_denies_with_reason(self):
        out, code = run_hook(write_payload("reviews/x/literature.bib", INVALID_BIB))
        assert code == 0
        hso = out["hookSpecificOutput"]
        assert hso["hookEventName"] == "PreToolUse"
        assert hso["permissionDecision"] == "deny"
        assert "journal" in hso["permissionDecisionReason"]
        # The old, non-protocol field must be gone
        assert "denyReason" not in hso

    def test_non_bib_file_allows(self):
        out, code = run_hook(write_payload("reviews/x/notes.md", "# not bibtex"))
        assert out == {}
        assert code == 0

    def test_empty_content_allows(self):
        out, code = run_hook(write_payload("reviews/x/literature.bib", ""))
        assert out == {}
        assert code == 0

    def test_non_write_tool_allows(self):
        payload = json.dumps(
            {
                "hook_event_name": "PreToolUse",
                "tool_name": "Bash",
                "tool_input": {"command": "ls"},
            }
        )
        out, code = run_hook(payload)
        assert out == {}
        assert code == 0

    def test_malformed_stdin_allows(self):
        out, code = run_hook("this is not json")
        assert out == {}
        assert code == 0

    def test_non_string_file_path_allows(self):
        payload = json.dumps(
            {
                "hook_event_name": "PreToolUse",
                "tool_name": "Write",
                "tool_input": {"file_path": 123, "content": "x"},
            }
        )
        out, code = run_hook(payload)
        assert out == {}
        assert code == 0

    def test_non_string_content_allows(self):
        payload = json.dumps(
            {
                "hook_event_name": "PreToolUse",
                "tool_name": "Write",
                "tool_input": {"file_path": "reviews/x/d1.bib", "content": 123},
            }
        )
        out, code = run_hook(payload)
        assert out == {}
        assert code == 0


def edit_payload(file_path: str) -> str:
    return json.dumps(
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "Edit",
            "tool_input": {
                "file_path": file_path,
                "old_string": "x",
                "new_string": "y",
            },
        }
    )


class TestPostToolUseEdit:
    def test_edit_valid_bib_file_allows(self, tmp_path):
        bib = tmp_path / "literature-domain-1.bib"
        bib.write_text(VALID_BIB, encoding="utf-8")
        out, code = run_hook(edit_payload(str(bib)))
        assert out == {}
        assert code == 0

    def test_edit_invalid_bib_file_blocks_with_reason(self, tmp_path):
        bib = tmp_path / "literature-domain-1.bib"
        bib.write_text(INVALID_BIB, encoding="utf-8")
        out, code = run_hook(edit_payload(str(bib)))
        assert code == 0
        assert out["decision"] == "block"
        assert "journal" in out["reason"]

    def test_edit_missing_file_allows(self, tmp_path):
        out, code = run_hook(edit_payload(str(tmp_path / "nope.bib")))
        assert out == {}
        assert code == 0

    def test_edit_non_bib_file_allows(self, tmp_path):
        md = tmp_path / "notes.md"
        md.write_text("# notes", encoding="utf-8")
        out, code = run_hook(edit_payload(str(md)))
        assert out == {}
        assert code == 0


class TestNoSlugPairing:
    def test_a_domain_bib_without_a_slug_file_is_validated_only(self, tmp_path):
        # The slug-file pairing gate is gone: the bib step writes every
        # domain bib, and the finder's slug file is checked by the pipeline
        # (research_bib.check_slugs).
        review = tmp_path / "reviews" / "topic"
        review.mkdir(parents=True)
        content = ("@misc{k2020a,\n  author = {A, B},\n  title = {T},\n"
                   "  year = {2020},\n  note = {n},\n}\n")
        out, code = run_hook(write_payload(str(review / "literature-domain-1.bib"), content))
        assert out == {}
        assert code == 0


class TestCommentBodyGate:
    def test_entry_inside_a_comment_block_is_denied_at_write_time(self):
        # pybtex accepts this shape (the block ends at `@misc`, k2 becomes an
        # entry, NOTABLE_GAPS is dropped), so only the textual check 4c can
        # deny it - and the Write is the earliest point to do so.
        content = ("@comment{\nDOMAIN_OVERVIEW: blah\n"
                   "@misc{k2, title={y}, year={2001}}\n"
                   "NOTABLE_GAPS: lost\n}\n\n" + VALID_BIB)
        out, code = run_hook(write_payload("reviews/x/literature.bib", content))
        assert code == 0
        hso = out["hookSpecificOutput"]
        assert hso["permissionDecision"] == "deny"
        assert "@misc" in hso["permissionDecisionReason"]
        assert "line 3" in hso["permissionDecisionReason"]
