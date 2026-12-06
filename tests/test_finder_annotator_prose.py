"""The finder and annotator agents and their briefs (PL-43, part 1).

The two agents replace the domain researcher: the finder writes pointers,
Verify and the bib step own every bibliographic field, the annotator writes
the notes. These tests pin the prose contract the pipeline's checks rely on.
"""

import argparse
import importlib
import json
import re
import string
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "skills" / "literature-review" / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "philosophy-research" / "scripts"))
import research_bib  # noqa: E402

AGENTS = ROOT / "agents"
BRIEFS = ROOT / "skills" / "literature-review" / "briefs"

FORBIDDEN = ("phillit:", "phillit-run", "PHILLIT_ROOT", "hooks.json",
             "fast_gate", "SessionStart", ".claude-plugin")

COMMON = {"workdir", "domain_n", "domain_name", "focus", "key_questions", "topic",
          "other_domains", "attempt_note", "attempt", "report_path"}
PLACEHOLDERS = {
    "finder": COMMON | {"candidates_path"},
    "annotator": COMMON | {"works_path", "annotations_path"},
    "describer": {"workdir", "attempt_note", "attempt", "report_path", "manifest_path",
                  "manifest_sha256", "output_path", "batch"},
}


def _agent(name):
    return (AGENTS / f"{name}.md").read_text(encoding="utf-8")


def _frontmatter(name):
    head = _agent(name).split("\n---\n", 1)[0]
    assert head.startswith("---\n")
    fields = {}
    for line in head.splitlines()[1:]:
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


# --- frontmatter ------------------------------------------------------------


def test_finder_frontmatter_lists_its_tools_with_the_verbatim_fetchers():
    import web_evidence
    fields = _frontmatter("literature-finder")
    tools = {t.strip() for t in fields["tools"].split(",")}
    # The verbatim fetchers by name: a user without those MCP servers simply
    # lacks them (an absent MCP tool in a tools line is skipped, measured).
    assert web_evidence.VERBATIM_FETCHERS <= tools
    assert {"Bash", "Read", "Write", "WebSearch", "ToolSearch"} <= tools
    # No background or orchestration tools: the finder runs in the foreground.
    assert not tools & {"Monitor", "TaskStop", "Agent", "Workflow"}
    assert fields["model"] == "sonnet"
    assert fields["effort"] == "medium"


def test_annotator_frontmatter_has_no_bash():
    fields = _frontmatter("literature-annotator")
    assert {t.strip() for t in fields["tools"].split(",")} == {"Read", "Write", "Edit", "Glob", "Grep"}
    assert fields["model"] == "sonnet"
    assert fields["effort"] == "medium"


@pytest.mark.parametrize("name", ["literature-finder", "literature-annotator"])
def test_agents_read_a_brief_and_write_a_report(name):
    text = _agent(name)
    assert text.count("## Your brief and your report") == 1
    assert "report is the only sign" in text


# --- the finder ---------------------------------------------------------------


def test_every_finder_stage_is_required_with_a_checklist_row_and_a_report_line():
    text = _agent("literature-finder")
    headings = re.findall(r"^### Stage (\d+): .+$", text, flags=re.M)
    assert headings == ["1", "2", "3", "4", "5"]
    for n in headings:
        heading = re.search(rf"^### Stage {n}: .+$", text, flags=re.M).group(0)
        assert heading.endswith("(REQUIRED)"), heading
        assert f"- [ ] Stage {n} ran" in text, n
        section = text.split(heading, 1)[1].split("\n### ", 1)[0].split("\n## ", 1)[0]
        assert "Report line:" in section, n
        assert "Failure exit" in section, n


def test_finder_writes_no_bibtex_and_runs_no_crossref_or_enrichment():
    text = _agent("literature-finder")
    for literal in ("@article", "verify_paper.py", "enrich_bibliography.py"):
        assert literal not in text, literal
    assert "run_in_background" in text


def test_finder_states_the_file_contracts():
    text = _agent("literature-finder")
    assert '--output "$JSON_DIR/<source>_<N>_<label>.json"' in text
    assert "research/slugs-N.json" in text
    assert '--capture-dir "$RESEARCH_DIR/captures-N"' in text
    # A verbatim fetcher's text goes through --stdin with the tool named;
    # WebFetch output never does.
    assert "--stdin --fetched-with mcp__fetch__fetch" in text
    assert "Never pipe WebFetch output" in text
    for name in ("mcp__fetch__fetch", "mcp__fetch-doc__fetch_document"):
        assert name in text
    # The candidate pointer and the stages Verify knows.
    assert '"file": "intermediate_files/json/' in text
    for stage in ("sep", "philpapers", "academic", "chaining", "web"):
        assert f"`{stage}`" in text, stage
    # A bibliography-only work is searched for, not pointed at.
    assert "search for it and point at the search hit" in text
    # Every report field.
    for key in ("attempt", "candidates_path", "sources", "source_issues", "gaps",
                "listed_per_search", "search_date", "search_sources"):
        assert f'"{key}"' in text, key


def test_finder_names_verbatim_fetchers_the_barrier_accepts():
    import web_evidence
    text = _agent("literature-finder")
    for name in web_evidence.VERBATIM_FETCHERS:
        assert name in text


# --- the annotator ------------------------------------------------------------


def test_annotator_names_every_overview_label_and_copies_no_hash():
    text = _agent("literature-annotator")
    for label in research_bib.OVERVIEW_LABELS:
        assert f"`{label}`" in text, label
    assert "Write no `KEY_POSITIONS`" in text      # code renders it from the groups
    # PL-93: the pipeline knows each work's text; the annotator copies no hash.
    assert "basis_sha256" not in text and "basis_sha256" not in _brief("annotator")


def test_annotator_states_the_validation_rules():
    text = _agent("literature-annotator")
    for marker in research_bib.FORBIDDEN_TAG_PARTS:
        assert marker in text, marker
    for value in research_bib.IMPORTANCE:
        assert f"`{value}`" in text, value
    for name in research_bib.CATCH_ALL_NAMES:
        assert f"`{name.capitalize()}`" in text, name
    # The labels the pipeline writes are forbidden in the annotator's texts.
    for label in ("`RELEVANCE:`", "`POSITION:`", "`COMMENT:`", "`CORE ARGUMENT:`",
                  "`Domain <n> (`"):
        assert label in text, label
    assert f"at most {research_bib.COMMENT_MAX_CHARS} characters" in text
    assert "No kept work has a `note`, `web_span`, `fill`, `relevance` or `position`" in text
    assert "A doubt about metadata is always a drop" in text
    assert "verified file" not in text


def test_annotator_states_its_role_and_never_describes():
    text = _agent("literature-annotator")
    brief = _brief("annotator")
    assert "You never describe a work" in text and "Never describe a work" in brief
    # The D3 criteria, verbatim from the design.
    for line in (
        "**High, the review should cite it.** One of: it states or defends a position a "
        "key question of the domain turns on, or is the main objection to one; it is the "
        "origin or standard reference of a position; it addresses the user's research "
        "idea directly; it has a high citation count for its age.",
        "**Medium, cite where a section needs it.** It develops, applies, tests or answers "
        "a High work, or is a recent work that moves the debate.",
        "**Low, bibliography only.** It bears on the domain but adds no position or "
        "evidence a High or Medium work does not carry.",
        "Guide: 10-20 High works per domain, before the citation-count criterion adds its own.",
        "High is a priority, not a mandate",
        "The evidence tier is not a criterion."):
        assert line in text, line
    # The slice signals, the comment rule and the old texts gone.
    assert "`stage` is `sep`" in text and "unverified hint" in text
    assert "only when this work's own abstract or capture names the other work's author" in text
    assert "`[key]`" in text and "`[key]`" in brief
    assert "one key per bracket, the key of a work you keep" in text
    assert "one key per bracket" in brief and "no other square brackets" in brief
    assert "Omit the `comment` key" in text and "Omit `relation` when there is none" in text
    assert "No `@` and no square bracket in a group's name or summary" in text
    # a relation line names works, worded as the annotator's analysis; the
    # author-named rule binds comments only
    rel = ("worded as your analysis, never as what one named work says about another, "
           "and attributes nothing to a page")
    assert rel in text.split("## Before you write the report", 1)[1]
    assert "attributes nothing to a named work" not in text
    assert "In a comment, state a relation between two works only when" in brief
    assert "Use each name once" in text
    assert "a run of ten or more `=`" in text
    sample = ("The works in this group and [pritchard2005epistemic] divide over whether "
              "competence alone suffices for knowledge.")
    assert text.count(sample) == 2                          # the body and the example
    assert "oppose [" not in text
    assert "by author and year" in text
    # the example's relation line is the annotator's analysis of its group, and
    # names a work with a text of its own, never a web page's "reading"
    assert '"relation": "The works in this group and [pritchard2005epistemic] divide' in text
    block = text.split("## The annotations file", 1)[1].split("```json\n", 1)[1].split("\n```", 1)[0]
    ann = json.loads(block)
    named = {k for g in ann["positions"] for k in research_bib.tokens(g.get("relation") or "")}
    assert named and not any(k.startswith("web") for k in named), named
    for gone in ("`relevance`:", "`position`:", "relevance and its position",
                 "same abstract or capture"):
        assert gone not in text and gone not in brief, gone


def test_every_annotator_stage_is_required_with_a_checklist_row():
    text = _agent("literature-annotator")
    checklist = text.split("## Before you write the report", 1)[1]
    for n in (1, 2, 3, 4):
        assert f"## Stage {n}:" in text and "(REQUIRED" in text.split(f"## Stage {n}:", 1)[1] \
            .split("\n", 1)[0], n
        assert f"- [ ] Stage {n}:" in checklist, n


def test_annotator_example_validates_against_a_matching_works_slice():
    """A filled-in copy of the worked example passes validate_domain_annotations."""
    text = _agent("literature-annotator")
    block = text.split("## The annotations file", 1)[1].split("```json\n", 1)[1].split("\n```", 1)[0]
    ann = json.loads(block)
    abstract_sha, capture_sha = "a" * 64, "c" * 64
    api = {"abstract_sha256": abstract_sha, "capture_sha256": None, "web": None}
    slice_ = {"version": 1, "domain": 3, "records": [
        dict(api, key="sosa2007virtue"),
        dict(api, key="greco2010achieving"),
        dict(api, key="pritchard2005epistemic"),
        {"key": "webpositionpaper3f2a1c", "abstract_sha256": None,
         "capture_sha256": capture_sha,
         "web": {"url": "https://example.org/post", "capture_path": "web_captures/x.json",
                 "meta": {"title": "Position paper", "authors": ["A Group"], "date": None}}},
        dict(api, key="smith2019ethics"),
    ]}
    for k, v in list(ann["overview"].items()):
        if v == "...":
            ann["overview"][k] = "Text."
    assert research_bib.validate_domain_annotations(ann, slice_) == []
    assert ann["version"] == research_bib.ANNOTATIONS_VERSION
    for key in research_bib._WORK_KEYS - {"basis_sha256"}:     # tolerated, never asked
        assert f'"{key}"' in block, key
    for key in research_bib._POSITION_KEYS | research_bib._POSITION_OPTIONAL:
        assert f'"{key}"' in block, key


def test_describer_states_its_rules():
    text = _agent("literature-describer")
    for label in ("`RELEVANCE:`", "`POSITION:`", "`CORE ARGUMENT:`", "`Domain <n> (`"):
        assert label in text, label
    assert "Abstain where the text does not state the argument" in text
    assert "`missing`" in text and "`||`" in text and "web_span" in text
    assert "6 to 40 words" in text
    # PL-95: the describer copies no hash; the pipeline stamps the manifest's.
    assert "basis_sha256" not in text and "basis_sha256" not in _brief("describer")
    # The describer is not told the topic: it describes the work, not its use.
    assert "{topic}" not in _brief("describer")


def test_describer_example_has_the_out_file_shape():
    import research_describe
    text = _agent("literature-describer")
    block = text.split("## The output file", 1)[1].split("```json\n", 1)[1].split("\n```", 1)[0]
    out = json.loads(block)
    assert out["version"] == research_describe.OUTPUT_VERSION
    assert set(out) == {"version", "batch", "manifest_sha256", "works"}
    for d in out["works"]:
        assert set(d) == {"id", "abstained", "note", "web_span", "fill"}
        if d["abstained"]:
            assert d["note"] is None and d["web_span"] == [] and d["fill"] == {}


# --- the briefs ---------------------------------------------------------------


def _brief(role):
    return (BRIEFS / f"{role}.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("role", sorted(PLACEHOLDERS))
def test_brief_carries_no_plugin_internals(role):
    text = _brief(role)
    for literal in FORBIDDEN:
        assert literal not in text, literal


@pytest.mark.parametrize("role", sorted(PLACEHOLDERS))
def test_brief_formats_with_exactly_its_placeholders(role):
    text = _brief(role)
    names = {name for _, name, _, _ in string.Formatter().parse(text) if name}
    assert names == PLACEHOLDERS[role]
    values = {name: f"<{name} {{x}}>" for name in names}
    out = text.format_map(values)
    assert "{x}" in out
    for name in names:
        assert "{" + name + "}" not in out
    assert "{{" not in out and "}}" not in out
    for heading in ("## Objective", "## Inputs", "## Output", "## Boundaries"):
        assert heading in out


@pytest.mark.parametrize("role", sorted(PLACEHOLDERS))
def test_brief_raises_on_a_missing_placeholder(role):
    text = _brief(role)
    for name in sorted(PLACEHOLDERS[role]):
        values = {n: "v" for n in PLACEHOLDERS[role] if n != name}
        with pytest.raises(KeyError):
            text.format_map(values)


# --- the encyclopedia and PhilPapers scripts take --output ---------------------


class _Parsed(Exception):
    pass


@pytest.mark.parametrize("module_name", ["search_sep", "search_iep", "search_philpapers"])
def test_search_script_accepts_output(module_name, monkeypatch):
    module = importlib.import_module(module_name)
    # main() loads the workspace .env before argparse; keep it (and the
    # network) out of the test.
    monkeypatch.setattr(module, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(module, "find_dotenv", lambda *a, **k: "")
    seen = {}
    real = argparse.ArgumentParser.parse_args

    def parse_args(self, args=None, namespace=None):
        ns = real(self, args, namespace)
        seen["output"] = ns.output
        raise _Parsed

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parse_args)
    monkeypatch.setattr(sys, "argv", [f"{module_name}.py", "virtue", "--output", "x.json"])
    with pytest.raises(_Parsed):
        module.main()
    assert seen["output"] == "x.json"


# --- search discipline carried over from the domain researcher ----------------
# These rules were pinned on the researcher's prose; the finder carries them
# in its own words. Whitespace is flattened, so a re-wrap cannot fail them.


def _flat(text):
    return " ".join(text.split())


def _between(text, start, end):
    tail = text[text.index(start):]
    return tail[:tail.index(end)]


FINDER = _agent("literature-finder")
FLAT = _flat(FINDER)


def test_finder_captures_output_with_the_flag_never_a_redirect():
    assert "Capture results with `--output`**, never with `>` and never with `2>&1`" in FLAT


def test_finder_forbids_probing_and_no_script_bash_calls():
    assert "Do not probe it: no `echo`, no `ls`." in FLAT
    assert "make no Bash call that runs no script" in FLAT
    assert "Never set `run_in_background`" in FLAT


def test_finder_stage4_has_an_evidenced_line_for_every_case():
    stage4 = _flat(_between(FINDER, "### Stage 4: Citation chaining (REQUIRED)",
                            "### Stage 5:"))
    for line in ("Stage 4: <N> candidates inspected, <K> seeds chained",
                 "Stage 4: one seed available (candidates inspected: <N>)",
                 "Stage 4 skipped: no resolvable seeds (S2 status:",
                 "Stage 4 attempted: chaining incomplete"):
        assert line in stage4, line


def test_finder_stage4_inventories_its_holdings_before_any_case():
    stage4 = _flat(_between(FINDER, "### Stage 4: Citation chaining (REQUIRED)",
                            "### Stage 5:"))
    assert "First inventory your holdings" in stage4
    assert "Count distinct works" in stage4
    assert "do not discard one as tangential" in stage4
    assert "a hit whose `paperId` is `null` is not a seed" in stage4
    assert stage4.index("First inventory your holdings") < stage4.index("two or more usable seeds")


def test_finder_stage1_double_fetch_failure_has_an_evidenced_line():
    stage1 = _flat(_between(FINDER, "### Stage 1", "### Stage 2"))
    assert "Stage 1 fetch failed: <slug> (status:" in stage1
    assert "keep the slug listed" in stage1
    assert "never another slug's status" in stage1
    checklist = _flat(FINDER[FINDER.index("## Before you write the report"):])
    assert "Stage 1 fetch failed" in checklist


def test_every_finder_output_path_goes_through_its_dir_variable():
    """Every `--output` writes under "$JSON_DIR/" and every capture under
    "$RESEARCH_DIR/": one form only, so no example teaches a second one."""
    outputs = re.findall(r'--output\s+(\S+)', FINDER)
    assert outputs
    for value in outputs:
        assert value.startswith('"$JSON_DIR/'), value
    captures = re.findall(r'--capture-dir\s+(\S+)', FINDER)
    assert captures and all(c.startswith('"$RESEARCH_DIR/captures-N"') for c in captures)
    # No bash block spells the long json path instead of the variable.
    for block in re.findall(r"```bash\n(.*?)```", FINDER, re.S):
        for line in block.splitlines():
            if "intermediate_files/json/" in line:
                assert line.startswith("JSON_DIR="), line


def test_annotator_keeps_a_work_without_text_on_its_metadata_only():
    text = _agent("literature-annotator")
    rule = ("A work without an abstract or usable text may be kept and rated on its verified "
            "metadata, but state nothing about its argument from memory: write it no comment, "
            "and put it in a position only when its title or venue alone places it; otherwise "
            "leave it ungrouped.")
    assert rule in text
    assert "and the works kept without an abstract" not in text


def test_annotator_says_which_mistakes_cost_the_text_and_which_the_file():
    text = _agent("literature-annotator")
    assert ("A slip in what a comment, a relation line or a group's members name (a key, a "
            "bracket, an author the text does not show) costs only that text: the pipeline "
            "leaves it out and reports it.") in text
    assert "a comment longer than 300 characters or on more than one line" in text
    checklist = text.split("## Before you write the report", 1)[1]
    assert "no name contains `: <n> works - `" in checklist
    assert "a work without an abstract or usable text has no comment" in checklist
    assert "holds no `RELEVANCE:`, `POSITION:`, `COMMENT:`, `CORE ARGUMENT:` or `Domain <n> (`" \
        in checklist
    assert "A broken structure refuses the whole file, and the task runs again:" in text
