"""Tests for pipeline_briefs.py: brief templates, report schemas, side files."""

import copy
import json
import re
import string
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "skills" / "literature-review" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROOT / "hooks"))
import pipeline_briefs as pb  # noqa: E402
import pipeline_store as ps  # noqa: E402

BRIEFS = ROOT / "skills" / "literature-review" / "briefs"

FORBIDDEN = ("phillit:", "phillit-run", "PHILLIT_ROOT", "hooks.json",
             "fast_gate", "SessionStart", ".claude-plugin")

# The exact placeholders each template expects (Task 8 builds these fields).
PLACEHOLDERS = {
    "planner": {"workdir", "topic", "anchor_pdfs", "output_path",
                "plan_json_path", "report_path", "attempt_note", "attempt"},
    "finder": {"workdir", "domain_n", "domain_name", "focus", "key_questions", "topic",
               "other_domains", "candidates_path", "report_path", "attempt_note",
               "attempt"},
    "annotator": {"workdir", "domain_n", "domain_name", "focus", "key_questions", "topic",
                  "other_domains", "works_path", "annotations_path", "report_path",
                  "attempt_note", "attempt"},
    "describer": {"workdir", "manifest_path", "manifest_sha256", "output_path", "batch",
                  "report_path", "attempt_note", "attempt"},
    "synthesis-planner": {"workdir", "topic", "target_length_line", "shared_works",
                          "bib_files", "plan_path", "override_lines",
                          "output_path", "outline_json_path", "report_path",
                          "attempt_note", "attempt"},
    "writer": {"workdir", "section_heading", "outline_path", "bib_files",
               "override_lines", "output_path", "report_path",
               "attempt_note", "attempt"},
    "assembler": {"workdir", "round", "round_note", "review_path", "bib_path",
                  "findings_path", "conventions_path", "waivable_kinds",
                  "report_path", "attempt"},
}
OPTIONAL = {"attempt_note", "round_note"}

PART_HEADINGS = ["## Objective", "## Inputs", "## Output", "## Boundaries"]


@pytest.fixture
def workdir(tmp_path):
    w = tmp_path / "review"
    w.mkdir()
    return w


@pytest.fixture
def store(workdir):
    return ps.Store(workdir)


def full_fields(role, workdir):
    """A complete field set; values carry braces to prove they are not parsed."""
    base = {name: f"<{name} {{x}}>" for name in PLACEHOLDERS[role]
            if name != "workdir"}
    return base


def template_names(role):
    text = (BRIEFS / f"{role}.md").read_text(encoding="utf-8")
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


# --- templates -----------------------------------------------------------------


@pytest.mark.parametrize("role", pb.ROLES)
def test_template_exists_with_expected_placeholders(role):
    assert template_names(role) == PLACEHOLDERS[role]


@pytest.mark.parametrize("role", pb.ROLES)
def test_template_renders_with_full_fields(role, workdir):
    text = pb.render_brief(role, workdir=workdir, fields=full_fields(role, workdir))
    assert workdir.resolve().as_posix() in text
    # values are inserted verbatim, braces and all
    assert "{x}" in text
    # no unfilled placeholder is left behind
    for name in PLACEHOLDERS[role]:
        assert "{" + name + "}" not in text
    # doubled braces of the JSON examples came out single
    assert "{{" not in text and "}}" not in text


@pytest.mark.parametrize("role", pb.ROLES)
def test_template_raises_on_each_missing_required_field(role, workdir):
    fields = full_fields(role, workdir)
    required = PLACEHOLDERS[role] - OPTIONAL - {"workdir"}
    assert required
    for name in sorted(required):
        partial = {k: v for k, v in fields.items() if k != name}
        with pytest.raises(KeyError):
            pb.render_brief(role, workdir=workdir, fields=partial)


@pytest.mark.parametrize("role", pb.ROLES)
def test_optional_fields_default_to_empty(role, workdir):
    fields = {k: v for k, v in full_fields(role, workdir).items()
              if k not in OPTIONAL}
    text = pb.render_brief(role, workdir=workdir, fields=fields)
    assert "{attempt_note}" not in text and "{round_note}" not in text


def test_unknown_role_is_a_value_error(workdir):
    with pytest.raises(ValueError):
        pb.render_brief("critic", workdir=workdir, fields={})


@pytest.mark.parametrize("role", pb.ROLES)
def test_five_parts_in_order(role):
    text = (BRIEFS / f"{role}.md").read_text(encoding="utf-8")
    # the opening line (before the first heading) says unattended + whole task
    opening = text.split("## Objective")[0]
    assert "unattended" in opening.lower()
    assert "whole task" in opening.lower()
    assert re.findall(r"^## .*$", text, re.M) == PART_HEADINGS
    positions = [text.index(h) for h in PART_HEADINGS]
    assert positions == sorted(positions)


@pytest.mark.parametrize("role", pb.ROLES)
def test_report_instruction_and_working_directory(role):
    text = (BRIEFS / f"{role}.md").read_text(encoding="utf-8")
    assert "Working directory: `{workdir}`" in text
    out = text.split("## Output")[1].split("## Boundaries")[0]
    assert "{report_path}" in out
    assert "last" in out.lower()
    assert "exactly this JSON shape" in out


@pytest.mark.parametrize("role", pb.ROLES)
def test_no_forbidden_literals_no_shouting_ascii_only(role):
    text = (BRIEFS / f"{role}.md").read_text(encoding="utf-8")
    for lit in FORBIDDEN:
        assert lit not in text, (role, lit)
    assert "CRITICAL" not in text
    assert not re.search(r"\b(?:NEVER|MUST|ALWAYS|REQUIRED)\b", text), role
    text.encode("ascii")


@pytest.mark.parametrize("role", pb.ROLES)
def test_no_template_prescribes_a_year_citekey_or_letter(role):
    text = (BRIEFS / f"{role}.md").read_text(encoding="utf-8")
    # no concrete citekey like smith2019 or year like (Smith 2019)
    assert not re.search(r"\b[a-z]+(?:19|20)\d\d[a-z]?\b", text), role
    assert not re.search(r"\((?:[A-Z][a-z]+ )+(?:19|20)\d\d[a-z]?\)", text), role


@pytest.mark.parametrize("role", ["finder", "annotator"])
def test_domain_templates_name_the_other_domains(role):
    assert "{other_domains}" in (BRIEFS / f"{role}.md").read_text(encoding="utf-8")


def test_the_broaden_note_asks_for_a_new_round_and_keeps_the_earlier_one():
    assert "new candidates file" in pb.BROADEN_NOTE
    assert "Never rewrite or copy the earlier round's files" in pb.BROADEN_NOTE
    assert "starts with r2" in pb.BROADEN_NOTE


def test_writer_template_carries_overrides_and_licence_rules():
    text = (BRIEFS / "writer.md").read_text(encoding="utf-8")
    assert "{override_lines}" in text
    assert "Nothing else licenses content" in text
    assert "never licenses a quotation" in text


def test_writer_and_planner_templates_name_the_views():
    writer = (BRIEFS / "writer.md").read_text(encoding="utf-8")
    assert "Bibliography file to read: {bib_files}" in writer
    assert "A work that is not an entry of your bibliography file is never cited" in writer
    planner = (BRIEFS / "synthesis-planner.md").read_text(encoding="utf-8")
    assert "Bibliography views, relative to the working directory: {bib_files}" in planner
    assert '"works": ["<citekey>"]' in planner
    assert "read its full entry there" in planner
    assert "It leaves out a `works` key no domain bibliography holds, and reports it." in planner
    assert "each written exactly `literature-domain-<n>.bib` (never a view's name" in planner
    assert "whose `bib_files` names anything but a domain bibliography" in planner


def test_assembler_template_carries_bib_edits_waivers_findings():
    text = (BRIEFS / "assembler.md").read_text(encoding="utf-8")
    assert "{findings_path}" in text and "{waivable_kinds}" in text
    for kind in ("[COLLISION]", "[LETTER]", "ERROR citation", "workflow language",
                 "gendered pronoun", "FAIL verbatim", "FAIL bracket",
                 "FAIL ellipsis", "FAIL licence-lost", "FIX page",
                 "FAIL unclosed-quote", "WARN uncited-fulltext", "WARN uncited",
                 "WARN cap", "retracted-cited", "year conflict",
                 "same_work_group", "Letterless year", "Reprint-form straddle"):
        assert kind in text, kind
    assert "three" in text.lower() and "bib" in text.lower()
    assert "never be waived" in text


# --- write_brief / dispatch_prompt ---------------------------------------------


def test_write_brief_writes_file_and_returns_forward_slash_path(store, workdir):
    fields = full_fields("planner", workdir)
    del fields["report_path"]
    path = pb.write_brief(store, "plan", "planner", fields)
    p = Path(path)
    assert p.is_absolute() and "\\" not in path
    assert p == (workdir / "intermediate_files" / "briefs" / "plan.md").resolve()
    text = p.read_text(encoding="utf-8")
    assert pb.report_path(store, "plan").as_posix() in text


def test_write_brief_leaves_no_temp_file(store, workdir):
    fields = full_fields("planner", workdir)
    pb.write_brief(store, "plan", "planner", fields)
    names = [p.name for p in (workdir / "intermediate_files" / "briefs").iterdir()]
    assert names == ["plan.md"]


def test_write_brief_rejects_bad_unit(store, workdir):
    with pytest.raises(ValueError):
        pb.write_brief(store, "../x", "planner", full_fields("planner", workdir))


def test_report_path_layout(store, workdir):
    assert pb.report_path(store, "find-2") == (
        workdir / "intermediate_files" / "pipeline" / "reports" / "find-2.json")
    assert pb.plan_json_path(store) == (
        workdir / "intermediate_files" / "pipeline" / "plan.json")
    assert pb.outline_json_path(store) == (
        workdir / "intermediate_files" / "pipeline" / "outline.json")


@pytest.mark.parametrize("role", pb.ROLES)
def test_dispatch_prompt_points_at_the_brief_only(role):
    prompt = pb.dispatch_prompt(role, "/w/b.md")
    assert prompt == "Read your brief at `/w/b.md` and carry it out."


def test_dispatch_prompt_rejects_an_unknown_role():
    with pytest.raises(ValueError):
        pb.dispatch_prompt("researcher", "/w/b.md")


# --- report schemas -------------------------------------------------------------

REPORTS = {
    "finder": {"attempt": "find-1-1",
               "candidates_path": "/w/intermediate_files/research/candidates-1.json",
               "sources": 12, "source_issues": ["arXiv: partial (rate limited)"],
               "gaps": ["Stage 4: no chaining seeds"],
               "listed_per_search": {"intermediate_files/json/s2_1_main.json": 12,
                                     "intermediate_files/json/core_1_main.json": 0},
               "search_date": "2026-12-01", "search_sources": ["SEP", "Semantic Scholar"]},
    "annotator": {"attempt": "annotate-1-1",
                  "annotations_path": "/w/intermediate_files/research/annotations-1.json",
                  "kept": 9, "dropped": 3},
    "describer": {"attempt": "describe-1-1",
                  "output_path": "/w/intermediate_files/research/describe-1.out.json",
                  "manifest_sha256": "a" * 64},
    "planner": {"attempt": "plan-1", "plan_path": "/w/lit-review-plan.md", "domains": 4},
    "synthesis-planner": {"attempt": "outline-1", "outline_path": "/w/synthesis-outline.md",
                          "sections": 5},
    "writer": {"attempt": "write-2-1", "section_path": "/w/synthesis-section-2.md", "claims_checked": 2,
               "support_lines": ['a | abstract | "words one"',
                                 'b | title | "words | two"'],
               "unsupported_cut": ["c - a claim"], "narrowed": []},
    "assembler": {"attempt": "assemble-1-1", "fixed": ["year of x"],
                  "left": [{"finding": "f", "reason": "r"}],
                  "waived": [{"finding": "g", "reason": "r"}],
                  "bib_edits": ["x: year 2017 -> 2018"],
                  "retracted_status": [{"sentence": "s", "states_status": True}]},
}


@pytest.mark.parametrize("role", pb.ROLES)
def test_valid_report_has_no_errors(role):
    assert pb.validate_report(role, REPORTS[role]) == []


@pytest.mark.parametrize("role", pb.ROLES)
def test_empty_lists_are_valid(role):
    data = copy.deepcopy(REPORTS[role])
    for k, v in data.items():
        if isinstance(v, list) and role != "writer" and k != "attempt":
            data[k] = []
    if role == "writer":
        data.update(claims_checked=0, support_lines=[], unsupported_cut=[], narrowed=[])
    assert pb.validate_report(role, data) == []


@pytest.mark.parametrize("role", pb.ROLES)
def test_each_missing_key_is_reported(role):
    for key in REPORTS[role]:
        data = {k: v for k, v in REPORTS[role].items() if k != key}
        errors = pb.validate_report(role, data)
        assert any(key in e for e in errors), (role, key, errors)


@pytest.mark.parametrize("role", pb.ROLES)
def test_non_object_is_invalid(role):
    for bad in (None, [], "x", 3):
        assert pb.validate_report(role, bad)


def test_unknown_role_in_validate_report():
    with pytest.raises(ValueError):
        pb.validate_report("critic", {})


@pytest.mark.parametrize("key, bad", [
    ("sources", "12"), ("sources", True), ("sources", -1),
    ("source_issues", "none"), ("source_issues", [1]), ("gaps", [""]),
    ("candidates_path", ""), ("search_date", ""), ("search_sources", "S2"),
    ("listed_per_search", ["intermediate_files/json/s2_1_main.json"]),
    ("listed_per_search", {"intermediate_files/json/s2_1_main.json": -1}),
    ("listed_per_search", {"intermediate_files/json/s2_1_main.json": "12"}),
    ("listed_per_search", {"": 3}),
])
def test_wrong_finder_types_are_reported(key, bad):
    r = copy.deepcopy(REPORTS["finder"])
    r[key] = bad
    assert pb.validate_report("finder", r)


@pytest.mark.parametrize("key, bad", [("kept", -1), ("dropped", "3"), ("kept", True),
                                      ("annotations_path", "")])
def test_wrong_annotator_types_are_reported(key, bad):
    r = copy.deepcopy(REPORTS["annotator"])
    r[key] = bad
    assert pb.validate_report("annotator", r)


def test_planner_and_outline_reports_need_at_least_one():
    assert pb.validate_report("planner", {"attempt": "plan-1", "plan_path": "/p", "domains": 0})
    assert pb.validate_report("synthesis-planner",
                              {"attempt": "outline-1", "outline_path": "/p", "sections": 0})


@pytest.mark.parametrize("role", pb.ROLES)
def test_attempt_is_required_and_must_be_a_non_empty_string(role):
    data = copy.deepcopy(REPORTS[role])
    del data["attempt"]
    assert any("attempt" in e for e in pb.validate_report(role, data))
    for bad in ("", "  ", 3, None, ["x"]):
        data["attempt"] = bad
        assert any("attempt" in e for e in pb.validate_report(role, data)), bad


@pytest.mark.parametrize("role", pb.ROLES)
def test_expected_attempt_rejects_another_attempts_report(role):
    data = REPORTS[role]
    assert pb.validate_report(role, data, expected_attempt=data["attempt"]) == []
    errors = pb.validate_report(role, data, expected_attempt=data["attempt"] + "0")
    assert errors and any("attempt" in e for e in errors)
    # an older attempt of the same unit
    older = dict(data, attempt="x-1")
    assert pb.validate_report(role, older, expected_attempt="x-2")


@pytest.mark.parametrize("role", pb.ROLES)
def test_template_report_shape_carries_the_attempt_and_says_to_copy_it(role):
    text = (BRIEFS / f"{role}.md").read_text(encoding="utf-8")
    out = text.split("## Output")[1].split("## Boundaries")[0]
    assert '"attempt": "{attempt}"' in out
    assert "Copy the attempt id `{attempt}` into `attempt` unchanged" in out


def test_assembler_nested_shapes():
    r = copy.deepcopy(REPORTS["assembler"])
    r["left"] = ["just a string"]
    assert pb.validate_report("assembler", r)
    r = copy.deepcopy(REPORTS["assembler"])
    r["left"] = [{"finding": "f"}]
    assert pb.validate_report("assembler", r)
    r = copy.deepcopy(REPORTS["assembler"])
    r["waived"] = [{"finding": "f", "reason": ""}]
    assert pb.validate_report("assembler", r)
    r = copy.deepcopy(REPORTS["assembler"])
    r["retracted_status"] = [{"sentence": "s", "states_status": "yes"}]
    assert pb.validate_report("assembler", r)


def test_writer_count_alone_is_not_a_source_check():
    r = copy.deepcopy(REPORTS["writer"])
    r["support_lines"] = []
    assert pb.validate_report("writer", r)           # 2 claimed, 0 lines
    r = copy.deepcopy(REPORTS["writer"])
    r["claims_checked"] = 5
    assert pb.validate_report("writer", r)           # more claims than lines
    r = copy.deepcopy(REPORTS["writer"])
    r["support_lines"] = ["no separators here", 'a | b | "c"']
    assert pb.validate_report("writer", r)           # not in the line shape
    r = copy.deepcopy(REPORTS["writer"])
    r["support_lines"] = ['a |  | "c"', 'a | b | "c"']
    assert pb.validate_report("writer", r)           # empty field


@pytest.mark.parametrize("role,field", [
    ("finder", "candidates_path"), ("annotator", "annotations_path"),
    ("describer", "output_path"), ("planner", "plan_path"),
    ("synthesis-planner", "outline_path"), ("writer", "section_path")])
def test_expected_output_must_match_the_path_field(role, field, tmp_path):
    expected = tmp_path / "out.file"
    data = copy.deepcopy(REPORTS[role])
    data[field] = str(expected)
    assert pb.validate_report(role, data, expected_output=str(expected)) == []
    # same file spelled differently still matches (resolved comparison)
    spelled = tmp_path / "sub" / ".." / "out.file"
    data[field] = str(spelled)
    assert pb.validate_report(role, data, expected_output=str(expected)) == []
    # another unit's file does not
    data[field] = str(tmp_path / "other.file")
    errors = pb.validate_report(role, data, expected_output=str(expected))
    assert errors and any(field in e for e in errors)


def test_expected_output_ignored_for_assembler():
    assert pb.validate_report("assembler", REPORTS["assembler"],
                              expected_output="/anything") == []


def test_read_report(store, workdir):
    unit = "find-1"
    assert pb.read_report(store, unit, "finder") is None
    path = pb.report_path(store, unit)
    path.parent.mkdir(parents=True)
    path.write_text("not json", encoding="utf-8")
    assert pb.read_report(store, unit, "finder") is None
    path.write_text(json.dumps({"candidates_path": "x"}), encoding="utf-8")
    assert pb.read_report(store, unit, "finder") is None
    good = REPORTS["finder"]
    path.write_text(json.dumps(good), encoding="utf-8")
    assert pb.read_report(store, unit, "finder") == good
    # expected output given: a report pointing at another unit's file is invalid
    assert pb.read_report(store, unit, "finder",
                          expected_output="/w/intermediate_files/research/candidates-9.json") is None
    assert pb.read_report(store, unit, "finder",
                          expected_output=good["candidates_path"]) == good
    # expected attempt given: a late report of an older attempt is invalid
    assert pb.read_report(store, unit, "finder", expected_attempt="find-1-2") is None
    assert pb.read_report(store, unit, "finder",
                          expected_attempt=good["attempt"]) == good


def test_load_report_says_why(store):
    data, why = pb.load_report(store, "plan")
    assert data is None and why == "no report file"
    path = pb.report_path(store, "plan")
    path.parent.mkdir(parents=True)
    path.write_text("{", encoding="utf-8")
    data, why = pb.load_report(store, "plan")
    assert data is None and "unreadable" in why


# --- side files -------------------------------------------------------------------

PLAN_MD = """# Plan

## Literature Review Domains

### Domain 1: Epistemic Autonomy

**Focus**: a

### Domain 2: Testimony and Trust (Foundations)

**Focus**: b

```
### Domain 3: Inside a fence
```

## Coverage Rationale
"""


def plan_data():
    return {"domains": [
        {"n": 1, "name": "Epistemic Autonomy", "focus": "a", "key_questions": ["q"]},
        {"n": 2, "name": "Testimony and Trust (Foundations)", "focus": "b",
         "key_questions": []},
    ]}


def test_validate_plan_agrees():
    assert pb.validate_plan(plan_data(), PLAN_MD) == []


def test_validate_plan_count_mismatch():
    d = plan_data()
    d["domains"].append({"n": 3, "name": "Extra", "focus": "c", "key_questions": []})
    errors = pb.validate_plan(d, PLAN_MD)
    assert errors and any("3" in e and "2" in e for e in errors)
    d = plan_data()
    del d["domains"][1]
    assert pb.validate_plan(d, PLAN_MD)


def test_validate_plan_renamed_domain():
    d = plan_data()
    d["domains"][1]["name"] = "Testimony and Trust"
    errors = pb.validate_plan(d, PLAN_MD)
    assert errors and any("Testimony" in e for e in errors)


def test_validate_plan_numbering_and_shape():
    d = plan_data()
    d["domains"][1]["n"] = 3
    assert pb.validate_plan(d, PLAN_MD)
    d = plan_data()
    d["domains"][0]["key_questions"] = "q"
    assert pb.validate_plan(d, PLAN_MD)
    d = plan_data()
    del d["domains"][0]["focus"]
    assert pb.validate_plan(d, PLAN_MD)
    assert pb.validate_plan({"domains": "x"}, PLAN_MD)
    assert pb.validate_plan([], PLAN_MD)
    assert pb.validate_plan(None, PLAN_MD)


@pytest.mark.parametrize("name", ["Trust RELEVANCE: high", "POSITION: sceptics",
                                  "Testimony, see Domain 1 (Autonomy)",
                                  # the note carries comment_safe(name): a brace
                                  # becomes "(", a whitespace run one space
                                  "Trust Domain 1 {x}", "X Domain  1 (Y",
                                  "X CORE  ARGUMENT: y"])
def test_validate_plan_refuses_a_name_that_forges_a_note_label(name):
    """A domain's name reaches every note as `Domain n (<name>):`, so a name
    holding a label of the note is refused at plan acceptance, where the
    planner can retry."""
    d = plan_data()
    d["domains"][1]["name"] = name
    md = PLAN_MD.replace("Testimony and Trust (Foundations)", name)
    errors = pb.validate_plan(d, md)
    assert len(errors) == 1 and errors[0].startswith("domain 2: its name holds ")


def test_validate_plan_markdown_without_domains():
    assert pb.validate_plan({"domains": []}, "# nothing here\n")


OUTLINE_MD = """# Literature Review Outline

## Writer Conventions

x

---

## Introduction

text

## Section 1: What Autonomy Requires: Independence

text
```
## Not a heading
```

## Conclusion

## Notes for Synthesis Writer
"""


KNOWN = {"smith2020virtue", "jones2019trust"}
BIBS = {"literature-domain-1.bib", "literature-domain-2.bib"}


def outline_data():
    return {"sections": [
        {"n": 1, "heading": "## Introduction", "bib_files": ["literature-domain-1.bib"],
         "works": ["smith2020virtue"]},
        {"n": 2, "heading": "## Section 1: What Autonomy Requires: Independence",
         "bib_files": ["literature-domain-1.bib", "literature-domain-2.bib"],
         "works": ["smith2020virtue", "jones2019trust"]},
        {"n": 3, "heading": "## Conclusion", "bib_files": [], "works": []},
    ]}


def test_validate_outline_agrees():
    assert pb.validate_outline(outline_data(), OUTLINE_MD, BIBS) == []


def test_validate_outline_count_mismatch():
    d = outline_data()
    d["sections"].pop()
    errors = pb.validate_outline(d, OUTLINE_MD, BIBS)
    assert errors and any("3" in e and "2" in e for e in errors)
    d = outline_data()
    d["sections"].append({"n": 4, "heading": "## Extra", "bib_files": [], "works": []})
    assert pb.validate_outline(d, OUTLINE_MD, BIBS)


def test_validate_outline_reworded_heading():
    d = outline_data()
    d["sections"][1]["heading"] = "## Section 1: What Autonomy Needs: Independence"
    errors = pb.validate_outline(d, OUTLINE_MD, BIBS)
    assert errors and any("Autonomy" in e for e in errors)


def test_validate_outline_order_and_numbering():
    d = outline_data()
    d["sections"][1], d["sections"][2] = d["sections"][2], d["sections"][1]
    assert pb.validate_outline(d, OUTLINE_MD, BIBS)
    d = outline_data()
    d["sections"][2]["n"] = 7
    assert pb.validate_outline(d, OUTLINE_MD, BIBS)


def test_validate_outline_heading_needs_its_prefix():
    d = outline_data()
    d["sections"][0]["heading"] = "Introduction"
    assert pb.validate_outline(d, OUTLINE_MD, BIBS)


def test_validate_outline_refuses_a_domain_no_section_lists():
    """A domain bib no section's bib_files names reaches no writer: refused,
    with one error that names it and tells the planner what to do."""
    d = outline_data()
    d["sections"][1]["bib_files"] = ["literature-domain-1.bib"]
    errors = pb.validate_outline(d, OUTLINE_MD, BIBS)
    assert len(errors) == 1
    assert "literature-domain-2.bib" in errors[0]
    assert "list each in the `bib_files` of at least one section" in errors[0]
    # A domain whose bib holds no work is not demanded.
    assert pb.validate_outline(d, OUTLINE_MD, BIBS,
                               required_bibs={"literature-domain-1.bib"}) == []
    # An empty bib_files stays legal for a section, as long as each domain is listed.
    assert pb.validate_outline(outline_data(), OUTLINE_MD, BIBS) == []


def test_validate_outline_shape():
    d = outline_data()
    d["sections"][0]["bib_files"] = "literature-domain-1.bib"
    assert pb.validate_outline(d, OUTLINE_MD, BIBS)
    d = outline_data()
    del d["sections"][0]["bib_files"]
    assert pb.validate_outline(d, OUTLINE_MD, BIBS)
    assert pb.validate_outline({"sections": "x"}, OUTLINE_MD, BIBS)
    assert pb.validate_outline(None, OUTLINE_MD, BIBS)
    assert pb.validate_outline({"sections": []}, "# no sections\n", BIBS)


def test_validate_outline_needs_each_sections_works():
    d = outline_data()
    del d["sections"][2]["works"]
    assert pb.validate_outline(d, OUTLINE_MD, BIBS) == [
        "sections[3].works must be a list of citekeys"]
    d = outline_data()
    d["sections"][0]["works"] = "smith2020virtue"
    assert pb.validate_outline(d, OUTLINE_MD, BIBS)
    d = outline_data()
    d["sections"][0]["works"] = [7]
    assert pb.validate_outline(d, OUTLINE_MD, BIBS)


def test_validate_outline_drops_a_key_no_bib_holds():
    d = outline_data()
    d["sections"][1]["works"].append("ghost2001x")
    assert pb.validate_outline(d, OUTLINE_MD, BIBS) == []
    assert pb.unknown_outline_works(d, KNOWN) == [
        {"n": 2, "heading": "## Section 1: What Autonomy Requires: Independence",
         "keys": ["ghost2001x"]}]
    assert pb.unknown_outline_works(outline_data(), KNOWN) == []


@pytest.mark.parametrize("name", ["outline-domain-1.bib", "literature-domain-3.bib",
                                  "intermediate_files/views/outline-domain-1.bib",
                                  "../literature-domain-1.bib", "domain-1.bib"])
def test_validate_outline_refuses_a_bib_file_that_names_no_domain_bib(name):
    d = outline_data()
    d["sections"][1]["bib_files"].append(name)
    assert pb.validate_outline(d, OUTLINE_MD, BIBS) == [
        f"sections[2].bib_files names {name!r}, which is no domain bibliography: "
        "write each as literature-domain-<n>.bib, one of " 
        "literature-domain-1.bib, literature-domain-2.bib"]


def test_validate_outline_keeps_a_section_with_no_domain():
    d = outline_data()
    assert d["sections"][2]["bib_files"] == []
    assert pb.validate_outline(d, OUTLINE_MD, BIBS) == []


def test_outline_blocks_skip_the_non_sections_and_fenced_headings():
    blocks = pb.outline_blocks(OUTLINE_MD)
    assert [h for h, _ in blocks] == [
        "## Introduction", "## Section 1: What Autonomy Requires: Independence", "## Conclusion"]
    assert "## Not a heading" not in "\n".join(blocks[1][1])
    assert blocks[2][1] == [""]


# --- helpers ------------------------------------------------------------------------


def test_override_block():
    assert "no tier override" in pb.override_block([]).lower()
    lines = ['Tier override (user request): a (no tier)',
             'Tier override (user request): b, c (EVIDENCE-NONE)']
    assert pb.override_block(lines) == "\n".join(lines)


def test_target_length_line():
    assert pb.target_length_line(None) == ""
    assert pb.target_length_line("  ") == ""
    assert pb.target_length_line("6000 words") == "Target length: 6000 words"


def test_shared_works_block():
    assert "No work is held" in pb.shared_works_block({"version": 1, "works": []})
    links = {"version": 1, "works": [
        {"key": "zed2001b", "title": "Second {Title}", "first_author": "Zed", "year": "2001",
         "domains": [3, 1]},
        {"key": "Alpha1999a", "title": "First Title", "first_author": "Alpha", "year": "1999",
         "domains": [1, 2]}]}
    text = pb.shared_works_block(links)
    assert text == (
        "- `Alpha1999a`: Alpha (1999), First Title. In literature-domain-1.bib, "
        "literature-domain-2.bib.\n"
        "- `zed2001b`: Zed (2001), Second {Title}. In literature-domain-1.bib, "
        "literature-domain-3.bib.")
    # A file that holds the work under another key says so; missing display
    # values fall back.
    text2 = pb.shared_works_block({"works": [
        {"key": "s", "title": "", "first_author": "", "year": "", "domains": [1, 2, 3],
         "files": [{"domain": 1, "key": "s"}, {"domain": 2, "key": "l"},
                   {"domain": 2, "key": "m"}, {"domain": 3, "key": "s"}]}]})
    assert text2 == ("- `s`: unknown author (n.d.), untitled. In literature-domain-1.bib, "
                     "literature-domain-2.bib (as `l`, `m`), literature-domain-3.bib.")
    # A file that holds the key itself is printed plainly, whatever else it holds.
    text3 = pb.shared_works_block({"works": [
        {"key": "s", "title": "T", "first_author": "A", "year": "2000", "domains": [1, 2],
         "files": [{"domain": 1, "key": "s"}, {"domain": 1, "key": "l"},
                   {"domain": 2, "key": "l"}]}]})
    assert text3 == "- `s`: A (2000), T. In literature-domain-1.bib, literature-domain-2.bib (as `l`)."
    # Key order, not input order: the brief's bytes stay put.
    links["works"].reverse()
    assert pb.shared_works_block(links) == text
    assert pb.shared_works_block({}) == pb.shared_works_block({"works": []})


def test_other_domains_text_excludes_the_domain_itself():
    text = pb.other_domains_text(plan_data(), 1)
    assert "Testimony and Trust (Foundations)" in text
    assert "Epistemic Autonomy" not in text
    assert "Domain 2" in text
    assert "no other" in pb.other_domains_text({"domains": [plan_data()["domains"][0]]}, 1).lower()


def test_retry_notes_are_plain_sentences():
    for note in (pb.RETRY_NOTE, pb.BROADEN_NOTE, pb.SUPPORT_LINES_NOTE):
        assert note.endswith(".") and "\n" not in note
        assert "CRITICAL" not in note


def test_more_support_lines_than_claims_is_accepted():
    """PL-64: 38 lines for 36 claims is more evidence, not a missing check."""
    r = copy.deepcopy(REPORTS["writer"])
    r["claims_checked"] = 1                         # 2 lines, 1 claim
    assert pb.validate_report("writer", r) == []
