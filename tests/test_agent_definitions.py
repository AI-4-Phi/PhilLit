"""In plugin mode, agents and skills run from the user's workspace: relative
repo paths like `../docs/conventions.md` resolve against the workspace's parent
directory, not the plugin root. Shared-doc references must use $PHILLIT_ROOT
(bridged into the session by the SessionStart bootstrap).

Review finding (2026-07-13): SKILL.md was fixed to the $PHILLIT_ROOT form
during the plugin conversion; the agent files were not.
"""

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent


def test_no_relative_docs_paths_in_agents_or_skills():
    files = list((REPO_ROOT / "agents").glob("*.md")) + list(
        (REPO_ROOT / "skills").rglob("SKILL.md")
    )
    assert files, "expected agent/skill definitions to exist"
    offenders = []
    for path in files:
        for i, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), 1
        ):
            if "../docs/" in line:
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{i}")
    assert not offenders, (
        "relative ../docs/ paths do not resolve from a plugin workspace "
        "(use $PHILLIT_ROOT/docs/...):\n" + "\n".join(offenders)
    )


def test_writer_tier_rules_carry_b2_edits():
    """Adjudication 2026-07-28 + decision b2 2026-08-01: CONTEXT
    attribution was followed 1 of 4 times, and EXISTENCE-tier
    over-characterization needed a title-derivable clarifier plus
    calibration examples from the adjudicated run."""
    path = REPO_ROOT / "agents" / "synthesis-writer.md"
    text = path.read_text(encoding="utf-8")
    assert "title-derivable" in text
    assert "every sentence" in text.lower()
    assert "Calibration examples" in text
    assert "Sequoiah-Grayson" in text          # CONTEXT exemplar present
    assert "announces in its title" in text     # EXISTENCE exemplar present
    assert "data creators" in text             # negative exemplar present

    planner_path = REPO_ROOT / "agents" / "synthesis-planner.md"
    planner_text = planner_path.read_text(encoding="utf-8")
    assert "title-derivable" in planner_text   # mirrors the writer's carve-out


def test_writer_knows_the_venue_status_rule():
    """A bare "venue_status" in text
    substring is vacuous -- it would pass even if the flag were rewritten as
    a quality signal. Pin the two phrases that make it a visibility-not-
    quality caveat with a real floor on when the field means nothing."""
    text = (REPO_ROOT / "agents" / "synthesis-writer.md").read_text(encoding="utf-8")
    assert "venue_status" in text
    assert "low-visibility" in text
    assert "visibility, not" in text
    assert "absence of the field means nothing" in text


def test_planner_knows_the_venue_status_rule():
    """The writer rule is pinned by four
    assertions, but the planner's venue
    sentence -- added by Task 5 fix round 2 -- was pinned by nothing and
    could be deleted with a green suite. Pin the load-bearing phrases, not
    the bare field name: a "venue_status" substring alone would survive the
    directive being rewritten into a quality judgement (same vacuity the
    writer test's docstring warns about)."""
    text = (REPO_ROOT / "agents" / "synthesis-planner.md").read_text(encoding="utf-8")
    assert "venue_status" in text
    assert "low-visibility" in text
    assert "anchor of a section" in text
    assert "sole support" in text
    # The flag restricts PROMINENCE, never eligibility -- eligibility is the
    # evidence tier's job, and conflating the two would silently drop work.
    assert "still outline-eligible" in text


def test_writer_knows_the_year_suffix_rule():
    """A bare "year_suffix" substring is vacuous -- the venue-vetting review
    caught
    this exact pattern for venue_status (see test_writer_knows_the_venue_
    status_rule below). Pin the load-bearing phrases so the test fails if the
    citation directive itself were stripped out, not just if the field name
    disappeared."""
    text = (REPO_ROOT / "agents" / "synthesis-writer.md").read_text(encoding="utf-8")
    assert "year_suffix" in text
    assert "the letter is part of the citation" in text
    assert "never invent one" in text
    # The old "the renderer cannot emit yet" caveat must be gone.
    assert "cannot emit yet" not in text


def test_writer_and_planner_know_the_same_work_group_rule():
    """A bare "same_work_group" substring is vacuous, the same vacuity the
    venue_status and year_suffix pins warn about. Pin the load-bearing
    directive on both sides: the field's whole purpose is that the members
    are ONE work, so a rewrite that lost "one work" while keeping the field
    name would leave the Reiman defect exactly where it was."""
    writer = (REPO_ROOT / "agents" / "synthesis-writer.md").read_text(
        encoding="utf-8")
    assert "same_work_group" in writer
    assert "treat them as ONE work" in writer
    assert "the work ONCE" in writer
    # The escape hatch stays available -- the annotation is advisory, and a
    # writer that inspects and finds two real works must be able to cite both.
    assert "genuinely distinct" in writer

    planner = (REPO_ROOT / "agents" / "synthesis-planner.md").read_text(
        encoding="utf-8")
    assert "same_work_group" in planner
    assert "single position, never as two" in planner


def test_conventions_has_no_stale_suffix_caveat():
    text = (REPO_ROOT / "docs" / "conventions.md").read_text(encoding="utf-8")
    assert "year_suffix" in text
    for stale in ("does not yet emit", "cannot emit yet", "not yet emit"):
        assert stale not in text, f"stale renderer caveat still present: {stale}"


def test_planner_never_converts_evidence_bar_into_gap_claim():
    """Observed in production (2026-08-19): the planner converted
    EVIDENCE-NONE bars into
    "a gap the reviewed literature leaves unaddressed" while an
    abstract-attested source bearing on the same question sat unused in the
    corpus; the claim shipped 3x in the final text. The old prose seeded it:
    "note the gap if the work would have been important". Pin the
    replacement convention's load-bearing phrases (a bare "gap" substring
    would be vacuous), and pin the seeding phrase OUT."""
    text = (REPO_ROOT / "agents" / "synthesis-planner.md").read_text(
        encoding="utf-8")
    assert "never a claim about the literature" in text
    assert "verified substitute" in text
    assert "omit the topic silently" in text
    # The permission floor for a genuine absence claim: no relevant entry
    # at ANY tier -- not "no citable entry".
    assert "at any tier" in text
    # The seeding phrase must be gone.
    assert "note the gap if the work would have been important" not in text


def test_writer_never_asserts_unplanned_literature_gap():
    """Same production run: the writer transcribed the planned gap claim
    twice, stripped the disclosing parenthetical, and ADDED a third
    unplanned instance in the Conclusion. The planner convention cannot
    reach that third instance -- pin a writer-side guard that makes
    negative-existence claims outline-licensed only."""
    text = (REPO_ROOT / "agents" / "synthesis-writer.md").read_text(
        encoding="utf-8")
    assert "only where the outline explicitly plans" in text
    assert "not evidence of absence" in text


def test_gap_claims_are_scoped_to_the_works_reviewed():
    """PL-50 round 3: the bibliography is the output of a bounded search, so a
    planned absence claim speaks of the works reviewed here, never of the
    literature at large, in the planner's plan and in the writer's prose."""
    planner = (REPO_ROOT / "agents" / "synthesis-planner.md").read_text(encoding="utf-8")
    para = planner.split("Unlike a barred question, an absence claim", 1)[1].split("\n\n", 1)[0]
    assert "Plan it as a claim about the works reviewed here, not about the literature at large" in para
    assert "among the works reviewed here, none addresses X" in para
    assert '("the literature does not address X") may be planned' not in planner
    writer = (REPO_ROOT / "agents" / "synthesis-writer.md").read_text(encoding="utf-8")
    gap = writer.split("**Do not introduce an unplanned literature-gap claim.**", 1)[1].split("\n\n", 1)[0]
    assert "a claim about the works reviewed here, not about the literature at large" in gap
    assert "keep it so scoped even where the outline words it more broadly" in gap


def test_planner_plans_content_only_from_the_licensed_field():
    """PL-50 round 3: the planner must not plan note-derived content the
    writer may not write."""
    planner = (REPO_ROOT / "agents" / "synthesis-planner.md").read_text(encoding="utf-8")
    assert "Plan what a work argues or found only from the field its tier licenses" in planner
    assert "A note's CORE ARGUMENT guides relevance and placement only" in planner


def test_writer_reproduces_outline_headings_even_with_planning_language():
    """PL-50 round 3: the reader-facing rule must not license rewriting an
    outline heading, which the assembler matches verbatim."""
    writer = (REPO_ROOT / "agents" / "synthesis-writer.md").read_text(encoding="utf-8")
    out = _section(writer, "## Output Format", "## Writing Guidelines")
    assert "Reproduce the outline's headings exactly even where one seems to carry planning language" in out
    assert "not the outline's headings" in out
    assert "including its headings" not in writer
    assert "including any heading you add" in writer


def test_finder_carve_out_names_every_primary_excluded_host():
    """Prose-vs-policy pin (the encyclopedia-host exclusion shipped with
    manual verification only): the
    finder's carve-out block must name each of the four primary excluded
    hosts literally, not just gesture at "encyclopedia hosts". A rename or a
    dropped host in web_evidence.EXCLUDED_HOST_HINTS with no matching prose
    update must fail this, and vice versa if the prose silently drops one.
    The two SEP mirror hostnames are deliberately NOT required literally --
    the prose covers them generically via "or its mirrors"."""
    text = (REPO_ROOT / "agents" / "literature-finder.md").read_text(encoding="utf-8")
    for host in ("plato.stanford.edu", "iep.utm.edu", "ndpr.nd.edu",
                 "philpapers.org"):
        assert host in text, f"finder prose does not name {host}"
    assert "mirrors" in text


def _section(text, start_heading, end_heading):
    """The prose between two Markdown headings, both anchored at line start."""
    pattern = (r"(?ms)^" + re.escape(start_heading) + r".*?(?=^" + re.escape(end_heading) + r")")
    m = re.search(pattern, text)
    assert m, f"section {start_heading!r} not found before {end_heading!r}"
    return m.group(0)


def test_writer_prose_makes_the_source_check_required():
    """A writer characterized an EVIDENCE-ABSTRACT work with content from its
    note (2026-10-06, moral luck: "Sand (2020) quotes Rescher at length...",
    absent from Sand's abstract). The note rule was stated but no step
    checked it. Pin the REQUIRED stage, the case that leaked (what one work
    says about another), the failure exit, the checklist row and the report
    fields."""
    text = (REPO_ROOT / "agents" / "synthesis-writer.md").read_text(encoding="utf-8")
    stage = _section(text, "## Source Check (REQUIRED)", "## Writing Principles")
    assert "every sentence that says what a cited work" in stage
    assert "what one work says about another" in stage
    assert "<citekey> | <licensed field> |" in stage        # evidence, not a self-report
    assert "under the web-span drop rule" in stage          # WEB keeps its drop rule
    assert "character for character" in stage               # exact quotes, not paraphrase
    assert "only in A's voice" in stage
    # The support lines and the cuts travel in the report file the brief names.
    assert "your report's `support_lines`" in stage
    assert "`unsupported_cut`" in stage and "`narrowed`" in stage
    checklist = _section(text, "## Quality Standards", "## Notes")
    assert "**Source check**" in checklist


def test_writer_collects_licensed_passages_before_drafting():
    """PL-50: quote-first grounding. The writer copies each cited work's
    licensed passages word for word before drafting and drafts only from
    them; the Source Check stays as the second pass. Pin the REQUIRED stage,
    its place before the Source Check, the list written out in a message
    (observable in transcripts) but in no file, the field's authority over
    the list, the no-permission-to-quote rule, the permission to cut, and
    the checklist row."""
    text = (REPO_ROOT / "agents" / "synthesis-writer.md").read_text(encoding="utf-8")
    stage = _section(text, "## Licensed Passages First (REQUIRED)", "## Source Check (REQUIRED)")
    assert "before you draft" in stage.lower()
    assert "character for character" in stage
    assert ("Write the list in one or more messages (one per subsection is fine) "
            "before your first Write of the section file") in stage
    # A text-only message must not end the writer's turn (PL-50 round 3).
    assert "keep working in the same turn: the list is a step, not your deliverable" in stage
    assert "contributes only its title line" in stage
    assert "A discretionary citation is one the outline does not name" in stage
    assert "use the field's words, not the list's" in stage
    assert "correct the list" not in stage
    assert "It goes into no file and adds no field to your report" in stage
    assert "draft only claims those passages support" in stage
    assert "correct behaviour, not a failure" in stage
    assert "its support lines come from this list" in stage
    # The field, not the list, is the authority.
    assert "where the list and the field disagree, the field governs" in stage
    # Copying a passage is not permission to quote it.
    assert "gives no permission to quote it in the review" in stage
    # The WEB drop rule applies before a note passage is copied.
    assert "apply the web-span drop rule before you copy a passage" in stage
    checklist = _section(text, "## Quality Standards", "## Notes")
    assert "**Passages first** (REQUIRED)" in checklist
    # PL-50 round 3: the EXISTENCE example states exactly what the title says.
    assert 'announces in its title that \\"raw data\\" is an oxymoron.' in text
    assert "conceals the interpretive" not in text
    assert "never quotation in the review" in text
    assert "every entry at this tier passed the fetch gate" in text
    assert "for a web source that passed the fetch gate" not in text
    assert "or in the work's own `title` (for title-derived characterization)" in text
    assert "**Author pronouns** (REQUIRED)" in checklist
    report = _section(text, "## Your brief and your report", "## Process")
    assert "check its counts and claims against the files you wrote" in report
    assert "check support against the licensed inputs" in report


def test_fulltext_tier_reaches_every_prompt_that_must_act_on_it():
    """EVIDENCE-FULLTEXT: steps a Sonnet agent
    reads as optional unless they are marked REQUIRED and carry their exact
    command. Each pin names a failure that would silently drop the tier or
    the quotation gate."""
    # The skill's part: anchor PDFs are acquired by `pipeline.py anchor` with
    # the full identity, never a DOI alone (a PDF that does not print its DOI
    # is matched by title and surname). Gap texts, the barrier and the
    # quotation gate run inside the pipeline (pipeline.py stages Evidence and
    # Check), so the skill no longer carries their commands.
    skill_dir = REPO_ROOT / "skills" / "literature-review"
    skill = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    anchors = _section(skill, "## 4. Named works", "## 5. Start the workflow")
    assert ('pipeline.py anchor "[workdir]" --title "<full title>" --author "<surname>" '
            '--year <year> --doi "<DOI>"') in anchors
    assert '--pdf "<path>"' in anchors
    revising = (skill_dir / "references" / "revising.md").read_text(encoding="utf-8")
    assert "the quotation gate" in revising and "revision-publish" in revising

    writer = (REPO_ROOT / "agents" / "synthesis-writer.md").read_text(encoding="utf-8")
    assert "| `EVIDENCE-FULLTEXT` |" in writer
    assert "`fulltext_file` (`EVIDENCE-FULLTEXT`" in writer          # Source Check field
    assert "`[[sheet N]]` page gets no locator" in writer
    planner = (REPO_ROOT / "agents" / "synthesis-planner.md").read_text(encoding="utf-8")
    assert "`EVIDENCE-FULLTEXT`, `EVIDENCE-ABSTRACT`" in planner
    assert "(`FULLTEXT`, `ABSTRACT`, `CONTEXT`, `WEB`)" in planner


def test_writer_and_planner_know_the_status_notice_rule():
    """PL-39: status facts reach the prose only from the barrier's
    `status_notice`, in fixed wording, never from a note."""
    writer = (REPO_ROOT / "agents" / "synthesis-writer.md").read_text(encoding="utf-8")
    assert "## Publication Status (REQUIRED)" in writer
    assert "this article" not in writer and "the article has been" not in writer
    for wording in ('"a correction notice for this work has been published (https://doi.org/<doi>)"',
                    '"this work has been retracted (https://doi.org/<doi>)"',
                    '"this work has been partially retracted (https://doi.org/<doi>)"',
                    '"this work has been withdrawn (https://doi.org/<doi>)"',
                    '"an expression of concern has been issued about this work (https://doi.org/<doi>)"'):
        assert wording in writer
    # The stamp does not record who acted (sources include retraction-watch).
    assert "the publisher has" not in writer
    assert "publishers retract in place" in writer
    assert 'never "retracted" alone' in writer
    assert "never \"not peer reviewed\"" in writer
    assert "Never state a status from a note" in writer
    # PL-50 round 3: a retracted work carries no claim, mirroring the planner.
    status = _section(writer, "## Publication Status (REQUIRED)", "## Licensed Passages First (REQUIRED)")
    assert "only where the review discusses that status, and never rest a claim on it" in status
    assert "whether its findings stand or are wrong" in status
    assert "or that its findings are wrong" not in status
    assert "**Publication status**" in writer.split("## Quality Standards", 1)[1]
    planner = (REPO_ROOT / "agents" / "synthesis-planner.md").read_text(encoding="utf-8")
    assert "**Handling `status_notice`**" in planner
    assert "notes license no status fact" in planner
    rule = planner.split("**Handling `status_notice`**", 1)[1].split("\n\n", 1)[0]
    for item in ("`retraction`", "`partial_retraction`", "`withdrawal`"):
        assert item in rule.split("as support", 1)[0]


def test_planner_reads_the_views_and_names_every_planned_work():
    """PL-98 D4: the planner reads code-built views (High and Medium in full,
    Low as one line each), plans from High first without a quota, and names
    every planned work by citekey in its section and in the side file's
    `works`: the writer's file is built from that list."""
    planner = (REPO_ROOT / "agents" / "synthesis-planner.md").read_text(encoding="utf-8")
    assert "`outline-domain-<n>.bib`" in planner and "`low-works.md`" in planner
    assert "read its full entry in the domain bibliography the line names" in planner
    assert "High is a priority, not a mandate" in planner
    assert "**Name every work you plan by citekey (REQUIRED).**" in planner
    assert "list it in that section's `works`" in planner
    assert "A section's writer receives exactly" in planner
    assert "(each written exactly `literature-domain-<n>.bib`, never a view's name)" in planner
    assert "assigns no work to any section" in planner
    assert "Every planned work named by citekey in its section and listed in that section's `works` (REQUIRED)" \
        in planner.split("### Quality Checks", 1)[1]
    assert "**Works**: smith2020virtue, jones2019trust" in planner     # the example line
    assert "license nothing" in planner
    for quota in ("50-80", "40-65", "Total Papers", "RELEVANCE"):
        assert quota not in planner, quota


def test_writer_reads_one_file_and_the_note_parts_license_nothing():
    writer = (REPO_ROOT / "agents" / "synthesis-writer.md").read_text(encoding="utf-8")
    assert "Choose works only from the one BibTeX file your brief names" in writer
    assert "A work that is not an entry of your bibliography file is never cited" in writer
    assert "`POSITION:` and `COMMENT:` are navigation: they license nothing at any tier" in writer
    assert ("its `POSITION:` and `COMMENT:` parts and the KEY_POSITIONS block license "
            "nothing at any tier") in writer
    assert "RELEVANCE" not in writer and "paper counts" not in writer


_NOTE_LAYOUT = ("`CORE ARGUMENT: <description>` (web works only), `POSITION: <position name>` "
                "and `COMMENT: <one sentence>`. A work several domains keep reads "
                "`CORE ARGUMENT: <description>` (web works only), then "
                "`Domain <n> (<name>): POSITION: ... COMMENT: ...` for each keeping domain "
                "that has either.")
_FORGED_LABELS = ("`RELEVANCE:`, `POSITION:`, `COMMENT:`, `CORE ARGUMENT:` or "
                  "`Domain <n> (`")
_PROMPT_SET = [REPO_ROOT / "agents" / f"{n}.md" for n in (
    "literature-review-planner", "literature-finder", "literature-annotator",
    "literature-describer", "synthesis-planner", "synthesis-writer", "step-runner",
    "review-assembler")] + [
    REPO_ROOT / "skills" / "literature-review" / "briefs" / f"{n}.md" for n in (
        "planner", "finder", "annotator", "describer", "synthesis-planner", "writer",
        "assembler")] + [
    REPO_ROOT / "skills" / "literature-review" / "SKILL.md",
    REPO_ROOT / "skills" / "literature-review" / "references" / "revising.md"]


def test_the_planner_writer_and_assembler_state_one_note_layout():
    for name in ("synthesis-planner", "synthesis-writer", "review-assembler"):
        text = (REPO_ROOT / "agents" / f"{name}.md").read_text(encoding="utf-8")
        assert _NOTE_LAYOUT in text, name


def test_the_assembler_reads_the_note_parts_as_the_writer_does():
    text = (REPO_ROOT / "agents" / "review-assembler.md").read_text(encoding="utf-8")
    web = next(line for line in text.splitlines() if line.startswith("- `EVIDENCE-WEB`"))
    assert "`CORE ARGUMENT:` part" in web
    assert ("`POSITION:`, `COMMENT:` and the KEY_POSITIONS block license nothing at any "
            "tier") in text
    assert "RELEVANCE" not in text


def test_no_prompt_or_brief_describes_the_old_note():
    """Across the eight agents, seven briefs, the skill and its revision
    procedure: `RELEVANCE` appears only as the overview label
    `RELEVANCE_TO_PROJECT` or in the one list of labels agent text may not
    hold, and that list has one wording everywhere it is stated."""
    for path in _PROMPT_SET:
        text = path.read_text(encoding="utf-8")
        rest = text.replace(_FORGED_LABELS, "").replace("RELEVANCE_TO_PROJECT", "")
        assert "RELEVANCE" not in rest, path.name
        assert "`RELEVANCE:`" not in text or _FORGED_LABELS in text, path.name
        for old in ("write the notes", "writes the notes", "argument once",
                    "describes every work", "Total Papers"):
            assert old not in text, (path.name, old)
    for rel in ("agents/literature-annotator.md", "agents/literature-describer.md",
                "skills/literature-review/briefs/planner.md"):
        assert _FORGED_LABELS in (REPO_ROOT / rel).read_text(encoding="utf-8"), rel


def test_the_review_planner_says_code_writes_the_notes():
    text = (REPO_ROOT / "agents" / "literature-review-planner.md").read_text(encoding="utf-8")
    assert "code writes each work's note" in text


def test_the_writer_brief_licenses_the_note_only_at_the_web_tier():
    brief = (REPO_ROOT / "skills" / "literature-review" / "briefs" / "writer.md").read_text(
        encoding="utf-8")
    assert "`note` only for an `EVIDENCE-WEB` work, and only its `CORE ARGUMENT:` part" in brief


def test_the_planner_reads_a_low_entry_by_key_and_scopes_its_rules_to_low_works():
    planner = (REPO_ROOT / "agents" / "synthesis-planner.md").read_text(encoding="utf-8")
    brief = (REPO_ROOT / "skills" / "literature-review" / "briefs" /
             "synthesis-planner.md").read_text(encoding="utf-8")
    for text in (planner, brief):
        assert "Grep the key in that domain bibliography" in text
        assert "never Read a whole `literature-domain-<n>.bib`" in text
    override = planner.split("**Tier override", 1)[1].split("\n\n", 1)[0]
    substitute = planner.split("**Route to a verified substitute first**", 1)[1].split("\n", 1)[0]
    absence = planner.split("Unlike a barred question", 1)[1].split("\n\n", 1)[0]
    for part in (override, substitute, absence):
        assert "`low-works.md`" in part, part[:60]
    assert "Total Literature Base" not in planner
    assert "(each also named in its section)" not in planner
    assert "[must-cite classics, by citekey; name each in its section too]" in planner
    assert ("[key works of the last 5 years, by citekey; name each in its section too]"
            in planner)
    # A key no view holds and low-works.md does not list: Grep it across the
    # domain bibliographies.
    assert ("When no `low-works.md` line names the key, Grep it across the domain "
            "bibliographies (`literature-domain-*.bib`") in planner


def test_the_planner_checks_the_full_bibs_before_an_absence_claim():
    planner = (REPO_ROOT / "agents" / "synthesis-planner.md").read_text(encoding="utf-8")
    brief = (REPO_ROOT / "skills" / "literature-review" / "briefs" /
             "synthesis-planner.md").read_text(encoding="utf-8")
    stage = planner.split("**Check an absence claim against the full bibliographies (REQUIRED).**",
                          1)[1].split("\n\n", 1)[0]
    assert "Grep every `literature-domain-<n>.bib` for the terms of X" in stage
    assert "abstracts included" in stage and "`offset` and `limit`" in stage
    assert "With any relevant hit, or when you are unsure, do not plan the claim." in stage
    assert "Example:" in stage
    checks = planner.split("### Quality Checks", 1)[1]
    assert "Every absence claim checked by Grep against the full domain bibliographies (REQUIRED)" \
        in checks
    assert "the Grep hits of an absence check" in brief
    assert "refuses an outline" in brief and "names a key no domain bibliography holds" not in brief
    assert "leaves out a `works` key no domain bibliography holds" in brief


def test_the_writer_cites_only_entries_of_its_file():
    for rel in ("agents/synthesis-writer.md", "skills/literature-review/briefs/writer.md"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert ("A work that is not an entry of your bibliography file is never cited, also when "
                "a positions block or the outline mentions it.") in text, rel


def test_the_writer_knows_its_file_holds_same_work_group_partners():
    writer = (REPO_ROOT / "agents" / "synthesis-writer.md").read_text(encoding="utf-8")
    brief = (REPO_ROOT / "skills" / "literature-review" / "briefs" / "writer.md").read_text(
        encoding="utf-8")
    for text in (writer, brief):
        assert ("every work a tier override names, and the other entries of a "
                "`same_work_group` it holds") in text


def test_the_describer_matches_the_writers_web_rule():
    for rel in ("agents/literature-describer.md", "skills/literature-review/briefs/describer.md"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "description alone" not in text and "adds its own part" not in text, rel
        assert "may add a position or a comment" in text, rel


# --- the workflow's agents: frontmatter and the brief/report contract -------------

_INTERNAL = "Internal to the PhilLit review workflow. Not for direct use."
_FRONTMATTER = {
    "literature-review-planner": ("opus", "medium"),
    "literature-finder": ("sonnet", "medium"),
    "literature-annotator": ("sonnet", "medium"),
    "literature-describer": ("sonnet", "medium"),
    "synthesis-planner": ("opus", "medium"),
    "synthesis-writer": ("sonnet", "high"),
    "step-runner": ("haiku", "medium"),
    "review-assembler": ("sonnet", "medium"),
}


def _frontmatter(name):
    text = (REPO_ROOT / "agents" / f"{name}.md").read_text(encoding="utf-8")
    head = text.split("\n---\n", 1)[0]
    assert head.startswith("---\n")
    fields = {}
    for line in head.splitlines()[1:]:
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


def test_every_agent_sets_model_and_effort_and_says_it_is_internal():
    for name, (model, effort) in _FRONTMATTER.items():
        fields = _frontmatter(name)
        assert fields["name"] == name
        assert fields["model"] == model, name
        assert fields["effort"] == effort, name
        assert fields["description"].startswith(_INTERNAL), name
        # permissionMode is ignored for plugin agents, so it must not appear.
        assert "permissionMode" not in fields, name


def test_the_agent_directory_holds_exactly_the_eight_agents():
    names = {p.stem for p in (REPO_ROOT / "agents").glob("*.md")}
    assert names == set(_FRONTMATTER)


def test_step_runner_and_assembler_tools():
    assert _frontmatter("step-runner")["tools"] == "Bash"
    assert _frontmatter("step-runner")["maxTurns"] == "6"
    tools = {t.strip() for t in _frontmatter("review-assembler")["tools"].split(",")}
    assert tools == {"Read", "Edit", "Write", "Grep"}  # no Bash; Write for the report


def test_workflow_agents_read_a_brief_and_write_a_report():
    for name in ("literature-review-planner", "literature-finder", "literature-annotator",
                 "literature-describer", "synthesis-planner", "synthesis-writer"):
        text = (REPO_ROOT / "agents" / f"{name}.md").read_text(encoding="utf-8")
        assert text.count("## Your brief and your report") == 1, name
        for gone in ("## Input from Orchestrator", "## Status Updates",
                     "## Communication with Orchestrator"):
            assert gone not in text, (name, gone)
    step = (REPO_ROOT / "agents" / "step-runner.md").read_text(encoding="utf-8")
    assert "never set `run_in_background`" in step.lower()
    assembler = (REPO_ROOT / "agents" / "review-assembler.md").read_text(encoding="utf-8")
    assert "write the report file the brief names last" in assembler.lower()


def test_describer_tools_read_and_write_only():
    tools = {t.strip() for t in _frontmatter("literature-describer")["tools"].split(",")}
    assert tools == {"Read", "Write", "Glob", "Grep"}  # no Edit, no Bash


# The describer prompt's hash per DESCRIBE_CONTRACT: a description indexed
# under a contract was written by exactly this prompt. Changing the agent or
# its brief re-describes every work, so it needs a contract bump (and a new
# line here); line endings are normalised so a CRLF checkout agrees.
_DESCRIBER_PROMPT_SHA256 = {
    1: "151f2169d9e8f202b1c5d1cd80d1d6ec0ffe15035aa058f54fa8332e09aa73b4",
    2: "9369f84fa908b1cd08920f97a1a5a14262c7aeca9681b26cd6b3bb0da2c1a568",
    3: "9d0b40c2ffa8f822baea73b2cd379ce9884b70a57304573e53fcba673248fe89",
    4: "5603f2a4356aa07088cf81082d19356995ec8ee9fddefd16ba96b40a5338206d",
    5: "0462a0d9cf1f0a3492a46fccce6d98bc019eb53839f5c515b28898fabc0f6850",
    6: "7b678bb09822983eb65bd0a4ca4091393a04e67a6c9fc08210f3aab7348d9964",
}


def test_contract_pins_the_describer_prompt_hash():
    import hashlib
    sys.path.insert(0, str(REPO_ROOT / "skills" / "literature-review" / "scripts"))
    import research_describe

    h = hashlib.sha256()
    for rel in ("agents/literature-describer.md", "skills/literature-review/briefs/describer.md"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8").replace("\r\n", "\n")
        h.update(text.encode("utf-8"))
    assert _DESCRIBER_PROMPT_SHA256[research_describe.DESCRIBE_CONTRACT] == h.hexdigest(), (
        "the describer's prompt changed: bump research_describe.DESCRIBE_CONTRACT and pin "
        "the new hash")


def test_new_agents_carry_no_plugin_internals():
    for name in ("step-runner", "review-assembler", "literature-describer"):
        text = (REPO_ROOT / "agents" / f"{name}.md").read_text(encoding="utf-8")
        for literal in ("phillit:", "phillit-run", "PHILLIT_ROOT", "hooks.json",
                        "fast_gate", "SessionStart", ".claude-plugin"):
            assert literal not in text, (name, literal)
