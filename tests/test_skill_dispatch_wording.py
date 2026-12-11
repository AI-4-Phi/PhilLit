"""Pins how the front-door skill starts the review workflow and what it no
longer says.

The orchestration lives in code (`pipeline.py` and
`workflows/review-pipeline.js`). The skill's one dispatch is the Workflow
call, with the args `pipeline.py start` printed passed unchanged; after it
the turn ends, and the completion is handled by `pipeline.py outcome`. A
prose path that also ran phases, dispatched agents or ran pipeline-internal
scripts would be a second copy of the orchestration, so its vocabulary is
pinned absent. The skill body must survive context compaction (its first
5,000 tokens), hence the word ceiling.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
SKILL_DIR = ROOT / "skills" / "literature-review"
TEXT = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
REVISING = (SKILL_DIR / "references" / "revising.md").read_text(encoding="utf-8")
BODY = TEXT.split("\n---\n", 1)[1]
FRONTMATTER = TEXT.split("\n---\n", 1)[0]
START = TEXT[TEXT.index("## 5. Start the workflow"):TEXT.index("## 6.")]
DONE = TEXT[TEXT.index("## 6. When the workflow ends"):TEXT.index("## Abandoning")]


def test_frontmatter():
    assert "name: literature-review" in FRONTMATTER
    assert "allowed-tools: Bash, Read, Write, Grep, Glob, Edit" in FRONTMATTER
    description = re.search(r"^description: (.*)$", FRONTMATTER, re.M).group(1)
    assert "Use when the user asks for a literature review" in description
    # The description states the outcome and the trigger, never the procedure.
    for step in ("phase", "workflow", "pipeline", "domain", "agent"):
        assert step not in description.lower(), step


def test_the_body_stays_under_the_compaction_budget():
    assert len(BODY.split()) < 3000


def test_the_questions_rule_comes_first_and_names_the_hosted_test():
    questions = TEXT[TEXT.index("## Questions"):TEXT.index("## 1. Checks")]
    assert TEXT.index("## Questions") < TEXT.index("## 1. Checks")
    assert "A run that may ask nothing asks nothing" in questions
    assert '`"hosted": true`' in questions
    # The phrase the headless-run docs put in the prompt.
    assert '"Ask no questions"' in questions
    assert "at most these three questions" in questions
    assert "Everything after step 5 runs without questions" in questions


def test_docs_headless_prompt_uses_the_phrase_the_skill_recognizes():
    claude_md = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    prompt = re.search(r'-p "/phillit:literature-review <topic> -- ([^"]*)"', claude_md)
    assert prompt, "headless-run prompt missing from CLAUDE.md"
    assert prompt.group(1).rstrip(".") in TEXT


def test_checks_name_the_floor_the_workflow_tool_and_the_allow_rule():
    checks = TEXT[TEXT.index("## 1. Checks"):TEXT.index("## 2.")]
    assert "check_setup.py --json`" in checks
    assert "Environment verification failed. Cannot proceed with literature review." in checks
    assert "2.1.332" in checks and '"Dynamic workflows" in `/config`' in checks
    assert "`Workflow(phillit:review-pipeline)`" in checks
    assert "`/phillit:setup`" in checks and "`.phillit/` marker" in checks
    assert "`CLAUDE.local.md`" in checks


def test_start_then_the_workflow_call_with_args_unchanged():
    assert ('pipeline.py start "[workdir]" --topic "<research idea>" '
            '--wrapper "bash \\"$PHILLIT_ROOT/bin/phillit-run\\"" --agent-prefix "phillit:" '
            '--skill-name "phillit:literature-review"') in START
    assert "the name `phillit:review-pipeline`" in START
    assert "passed unchanged" in START
    assert "carries an `error`" in START and "`/workflows`" in START
    assert "leave out `--topic` and `--target-length`" in START
    assert 'Add `--target-length "<length>"` only when the request states a length' in START


def test_the_turn_ends_only_after_the_workflow_call():
    # Ending the turn anywhere else ends a headless run before the workflow
    # starts; after the Workflow call it is what lets the completion arrive.
    mentions = [m.start() for m in re.finditer(r"\bend(?:s|ing)?\s+the\s+turn\b", TEXT, re.I)]
    assert len(mentions) == 1
    assert START.index("end the turn") > START.index("the name `phillit:review-pipeline`")
    assert "Do not poll or wait with tool calls" in START


def test_the_completion_runs_outcome_and_shows_the_digest_whole():
    assert "`pipeline.py outcome --name [name]`" in DONE
    assert "with the Bash tool, not through an agent" in DONE
    assert "reproduce its content in full, without shortening, merging or rewording any line" in DONE
    assert "If it names a `digest_path`" in DONE
    assert "give the `summary_path` as the full report" in DONE
    assert "Show the full report only when the user asks for it" in DONE
    assert "reproduce that file the same way and give its path" in DONE
    for status in ("`published`", "`blocked` or `stopped`", "`running`", "`waiting`",
                   "`not_published`", "`unknown`"):
        assert status in DONE, status
    assert DONE.count("starting the skill again continues the review") == 2
    assert 'with `"continuable": false`, say instead that starting again would meet' in DONE
    assert "`leftover`" in DONE and "`unproven`" in DONE
    assert "do not press `p` in `/workflows` to resume it" in DONE
    assert "do not make that call: tell the user to start the skill again" in DONE


def test_a_quotation_of_an_override_work_is_declined_by_the_summary_not_the_skill():
    """PL-54: the run summary states the decline by rule; the skill, which
    shows the digest verbatim, no longer says it itself."""
    sys.path.insert(0, str(ROOT / "skills" / "literature-review" / "scripts"))
    import pipeline_summary
    assert "never licenses quotation" in pipeline_summary.QUOTE_DECLINED
    assert "never licenses quotation" not in DONE


def test_removed_concepts_are_gone():
    for text in (TEXT, REVISING):
        for gone in ("Human-in-the-Loop", "Full Autopilot", "run_in_background",
                     "task-notification", "task notification", "Async agent launched",
                     "subagent_type", "Phase 1", "Phase 6", "CRITICAL", "NEVER", "ALWAYS",
                     "Status Updates", "Resuming from Phase"):
            assert gone not in text, gone


def test_no_pipeline_internal_script_is_run_from_prose():
    # These run inside the pipeline's worker, which owns their order and
    # gates; a model told to run them would be a second orchestrator.
    for text in (TEXT, REVISING):
        for script in ("evidence_barrier.py", "acquire_fulltext.py", "assemble_review.py",
                       "normalize_headings.py", "dedupe_bib.py", "generate_bibliography.py",
                       "lint_md.py", "check_evidence.py", "check_quotes.py",
                       "split_delivery.py", "build_pdf.py", "enrich_bibliography.py",
                       "pipeline.py next", "pipeline.py worker"):
            assert script not in text, script


def test_the_revision_reference_is_vendorable():
    # A new file under skills/ carries none of the plugin-only literals that
    # phillit-service's re-vendor gate rejects.
    for literal in ("phillit:", "phillit-run", "PHILLIT_ROOT", "hooks.json", "fast_gate",
                    "SessionStart", ".claude-plugin"):
        assert literal not in REVISING, literal
    assert "references/revising.md" in TEXT
