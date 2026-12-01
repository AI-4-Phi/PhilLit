"""Pins the prose contract of the review folder: the agents work in the
pasted [workdir], the skill touches the pointer only through workdir.py, and
the front-door skill keeps every branch of `workdir.py status`, the three
`init` guards, the Write-tool probe and the anchor rules."""
import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
SKILL_DIR = ROOT / "skills" / "literature-review"
SKILL = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
REVISING = (SKILL_DIR / "references" / "revising.md").read_text(encoding="utf-8")
RESEARCHER = (ROOT / "agents" / "domain-literature-researcher.md").read_text(encoding="utf-8")
AGENTS = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "agents").glob("*.md")}


def _section(text, start, end=None):
    tail = text[text.index(start):]
    return tail[:tail.index(end)] if end else tail


def _bullet(text, start):
    """The one bullet that starts with `start`."""
    return text[text.index(start):].split("\n- ")[0]


STATUS = _section(SKILL, "## 2. Find the review", "## 3.")
INIT = _section(SKILL, "## 3. Create the review", "## 4.")
ANCHORS = _section(SKILL, "## 4. Named works", "## 5.")


# --------------------------------------------------------------- the agents

def test_researcher_review_dir_is_the_pasted_workdir():
    assert RESEARCHER.count('REVIEW_DIR="[workdir]"') == 10
    assert "$PWD/reviews" not in RESEARCHER
    assert "outside the working directory" in RESEARCHER


def test_no_agent_example_names_a_reviews_path():
    for name, text in AGENTS.items():
        assert "reviews/project-name" not in text, name


def test_researcher_strips_the_backticks():
    assert "the path between the backticks, without the backticks" in RESEARCHER


# ------------------------------------------------- the pointer and workdir.py

def test_the_pointer_is_owned_by_workdir_py():
    for block in re.findall(r"```bash\n(.*?)```", SKILL, flags=re.S):
        assert ".active-review" not in block
        assert "reviews/[name]" not in block
    for sub in ("status", "init", "activate", "demote", "publish", "publish --abandon"):
        assert f"workdir.py {sub}" in SKILL, sub
    assert "workdir.py revise <delivered-name>" in REVISING and "--as <new-name>" in REVISING


def test_every_status_branch_is_named_in_order_before_the_active_one():
    flags = ['"committed": true', '"missing": true', '"delivered": true', '"elsewhere": true',
             '"unproven": true', '"interrupted_demote": true']
    positions = [STATUS.index(f) for f in flags]
    assert positions == sorted(positions)
    active = STATUS.index('`"active": true` with a `workdir` and none of the flags above')
    assert positions[-1] < active < STATUS.index('`"active": false`')
    assert "An `error`, a nonzero exit, or output that is not one JSON object" in STATUS


def test_committed_runs_only_publish_and_reports_by_state():
    committed = _bullet(STATUS, '`"committed": true`')
    assert "Run only `workdir.py publish`, and nothing before it" in committed
    assert "`published`" in committed and "`abandoned`" in committed
    assert "never copy, move or delete review files by hand" in committed


def test_stuck_states_stop():
    for flag in ('`"missing": true`', '`"elsewhere": true`', '`"unproven": true`'):
        assert ": stop." in _bullet(STATUS, flag), flag
    missing = _bullet(STATUS, '`"missing": true`')
    assert "never start the review again under this pointer" in missing
    assert "`workdir.py publish --abandon`, which only clears the pointer" in missing
    elsewhere = _bullet(STATUS, '`"elsewhere": true`')
    assert "`workdir_exists`" in elsewhere and "`workdir.py activate <name>` re-attaches" in elsewhere
    assert "Never treat it as a fresh review" in elsewhere
    unproven = _bullet(STATUS, '`"unproven": true`')
    assert "`error` verbatim" in unproven
    assert unproven.count("deletes `reviews/.active-review` by hand") == 1
    assert "may list it as abandoned or stranded, or not at all" in unproven


def test_delivered_and_interrupted_demote():
    delivered = _bullet(STATUS, '`"delivered": true`')
    assert "`workdir.py publish --abandon`" in delivered and "run `status` again" in delivered
    demote = _bullet(STATUS, '`"interrupted_demote": true`')
    assert "`workdir.py demote`" in demote and "step 4" in demote


def test_an_active_review_is_continued_at_the_start_step():
    active = _bullet(STATUS, '`"active": true` with a `workdir`')
    assert "going to step 5" in active and "records decide" in active
    assert "references/revising.md" in active and ".phillit-revision" in active


def test_inactive_names_the_abandoned_question_and_the_activate_refusal():
    inactive = _bullet(STATUS, '`"active": false`')
    assert "`workdir.py activate <name>`" in inactive
    assert "A run that asks nothing starts fresh" in inactive
    assert "If `activate` refuses, report it verbatim" in inactive
    assert "try again once sync has finished; otherwise stop" in inactive
    assert "`stranded`" in inactive


# -------------------------------------------------------------------- init

def test_init_has_the_three_guards():
    assert "`workdir.py init <short-name>`" in INIT
    for guard in ("**Name taken**", "**Completed review**", "**Concurrent review**"):
        assert guard in INIT, guard
    assert "`suggested_name`" in _bullet(INIT, "**Name taken**")
    completed = _bullet(INIT, "**Completed review**")
    assert '`"existing_review": true`' in completed and "`workdir.py publish --abandon`" in completed
    concurrent = _bullet(INIT, "**Concurrent review**")
    assert "`pipeline.py abandon <its workdir>`" in concurrent
    assert "A run that asks nothing resumes it" in concurrent
    assert "Any other refusal, nonzero exit or non-JSON output from `init` or `demote`" in INIT


def test_the_write_probe_and_demote():
    assert "`[workdir]/task-progress.md` with the Write tool, never a Bash redirect" in INIT
    assert "`workdir.py demote`" in INIT
    assert '`"mode": "local"` and the Write is denied' in INIT
    assert '`"mode": "inplace"` and the Write is denied' in INIT


def test_a_live_review_is_abandoned_through_the_pipeline():
    tail = _section(SKILL, "## Abandoning and revising")
    assert '`pipeline.py abandon "[workdir]"`' in tail
    assert "never `workdir.py publish --abandon` on a review that has run" in tail


# ----------------------------------------------------------------- anchors

def test_the_anchor_test_and_its_exclusions():
    assert "naming it by its full title or by author and year" in ANCHORS
    assert "only mentions" in ANCHORS and "author alone" in ANCHORS
    assert "If the request names none, go to step 5" in ANCHORS


def test_anchors_are_resolved_then_recorded():
    assert '`verify_paper.py --title "<title>" --author "<surname>"`' in ANCHORS
    assert "s2_search.py" in ANCHORS and "search_openalex.py" in ANCHORS
    assert "particles included (`van Fraassen`" in ANCHORS
    assert ('`pipeline.py anchor "[workdir]" --title "<full title>" --author "<surname>" '
            '--year <year> --doi "<DOI>"`') in ANCHORS
    assert "`--description" in ANCHORS and "`--quote-requested`" in ANCHORS
    assert '`pipeline.py anchor "[workdir]" --unresolved`' in ANCHORS
    assert "still looks for it in the bibliographies, and seeks no PDF" in ANCHORS


def test_every_anchor_outcome_is_handled():
    assert "Read its `outcome`" in ANCHORS
    for outcome in ("`acquired` or `exists`", "`not_found`", "`rejected`", "`refused`"):
        assert outcome in ANCHORS, outcome
    assert 'No `outcome`, with `"status": "crashed"`' in ANCHORS
    assert 'No `outcome`, with `"status": "refused"`' in ANCHORS


def test_the_pdf_question_is_one_batched_question():
    assert "ask one batched question for all of them" in ANCHORS
    assert "`suggestions_error`" in ANCHORS and "Never say no links were found" in ANCHORS
    assert "A run that asks nothing skips the question" in ANCHORS


def test_suggestions_are_never_followed_and_pdf_takes_only_a_given_path():
    assert "Never follow, fetch or download a suggestion" in ANCHORS
    assert "Pass to `--pdf` only a path the user gave in answer to this question" in ANCHORS
    assert '`--pdf "<path>"`' in ANCHORS
    assert "a second `rejected` means it is not this work" in ANCHORS


# --------------------------------------------------------------- revision

def test_revision_runs_the_two_pipeline_commands():
    assert '`pipeline.py revision-check "[workdir]" --note "<what changes and why>"`' in REVISING
    assert '`pipeline.py revision-publish "[workdir]"`' in REVISING
    assert "`needs_fix`" in REVISING and "`findings_path`" in REVISING
    assert "**Precondition**: no review is active" in REVISING
    assert "cannot add works" in REVISING
    assert "name the delivered review this one revises and what changed" in REVISING


def test_revision_resume_finds_its_note_in_the_state():
    resume = _section(REVISING, "## Resuming an interrupted revision")
    assert "intermediate_files/pipeline/state.json" in resume
    assert "`revision.of` equals the `revised_from`" in resume
    assert "in a run that asks nothing, stop and say so" in resume
