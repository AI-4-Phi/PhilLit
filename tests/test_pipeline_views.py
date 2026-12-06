"""pipeline_views: the files the synthesis planner and each writer read,
built by code from the stamped domain bibs (PL-98, design D4)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "skills" / "literature-review" / "scripts"
for _p in (str(SCRIPTS), str(ROOT / "hooks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bib_build  # noqa: E402
import pipeline_views as pv  # noqa: E402
import research_bib as rb  # noqa: E402
from stamp_evidence import entry_header, split_entries  # noqa: E402


def entry(key, author, year, title, level, tier="EVIDENCE-ABSTRACT", **extra):
    fields = {"author": author, "title": title, "journal": "Mind", "year": year,
              "keywords": f"luck, {level}" + (f", {tier}" if tier else ""), **extra}
    return bib_build.entry_text("article", key, fields)


def block(domain, positions):
    sections = {"DOMAIN_OVERVIEW": f"Overview of {domain}.",
                "KEY_POSITIONS": rb.key_positions_text(positions)}
    return rb.comment_block(domain=domain, search_date="2026-12-01", papers_found="3",
                            search_sources="s2", sections=sections)


def bib(*parts):
    return parts[0] + "".join("\n" + p for p in parts[1:])


D1 = bib(block("1. Free will", [("Compatibilism", "Freedom fits.", ["frankfurt1971freedom",
                                                                    "smith2020"], None)]),
         entry("frankfurt1971freedom", "Frankfurt, Harry", "1971", "Freedom of the Will", "High"),
         entry("kane1999libertarian", "Kane, Robert", "1999", "Libertarian Choice", "Medium"),
         entry("smith2020", "Smith, Ann", "2020", "A Low Work", "Low", tier="EVIDENCE-EXISTENCE"),
         entry("smith2020virtue", "Smith, Ann", "2020", "Virtue", "Low"),
         entry("shared2010luck", "Jones, Bo", "2010", "Shared Luck", "Low"))
D2 = bib(block("2. Moral luck", [("Luck skepticism", "Luck undermines.", ["shared2010luck"],
                                   None)]),
         entry("nagel1979luck", "Nagel, Thomas", "1979", "Moral Luck", "High"),
         entry("williams1981luck", "Williams, Bernard", "1981", "Moral Luck Again", "Low"),
         entry("shared2010luck", "Jones, Bo", "2010", "Shared Luck", "Low"))


@pytest.fixture
def w(tmp_path):
    (tmp_path / "literature-domain-1.bib").write_text(D1, encoding="utf-8")
    (tmp_path / "literature-domain-2.bib").write_text(D2, encoding="utf-8")
    return tmp_path


def chunks_by_key(text):
    out = {}
    for chunk in split_entries(text):
        head = entry_header(chunk.strip())
        if head:
            out[head[1]] = chunk.strip()
    return out


def keys_of(text):
    return list(chunks_by_key(text))


OUTLINE = """# Outline

## Writer Conventions

smith2020, nagel1979luck: one work

---

## Introduction

Frame with frankfurt1971freedom.

## Section 1: Luck

Discuss williams1981luck (from domain 2), and `smith2020`. Not smith2020virtue.

## Notes for Synthesis Writer

Total: nagel1979luck.
"""


# ------------------------------------------------------------- tokens


def test_importance_and_tier_are_whole_tokens():
    assert pv.importance_of({"keywords": "luck, High, EVIDENCE-WEB"}) == "High"
    assert pv.importance_of({"keywords": "Highlights, luck"}) is None
    assert pv.importance_of({"keywords": "  Low "}) == "Low"
    assert pv.importance_of({}) is None
    assert pv.tier_of({"keywords": "luck, Medium, EVIDENCE-WEB"}) == "EVIDENCE-WEB"
    assert pv.tier_of({"keywords": "EVIDENCE-WEBX, Medium"}) is None


# -------------------------------------------------------- planner view


def test_planner_view_holds_high_and_medium_entries_unchanged(w):
    views = pv.planner_view(w)
    assert set(views) == {"intermediate_files/views/outline-domain-1.bib",
                          "intermediate_files/views/outline-domain-2.bib",
                          "intermediate_files/views/low-works.md"}
    d1 = views["intermediate_files/views/outline-domain-1.bib"]
    assert keys_of(d1) == ["frankfurt1971freedom", "kane1999libertarian"]
    source = chunks_by_key(D1)
    for key, text in chunks_by_key(d1).items():
        assert text == source[key]                       # entry bytes unchanged
    assert block("1. Free will", [("Compatibilism", "Freedom fits.",
                                   ["frankfurt1971freedom", "smith2020"], None)]).strip() in d1
    assert keys_of(views["intermediate_files/views/outline-domain-2.bib"]) == ["nagel1979luck"]


def test_low_works_lists_each_low_work_once_with_its_domains(w):
    low = pv.planner_view(w)["intermediate_files/views/low-works.md"]
    lines = [x for x in low.splitlines() if x.startswith("- ")]
    assert ("- smith2020 | Smith 2020 | A Low Work | EVIDENCE-EXISTENCE | "
            "Domain 1: Compatibilism | full entry in literature-domain-1.bib") in lines
    assert ("- shared2010luck | Jones 2010 | Shared Luck | EVIDENCE-ABSTRACT | "
            "Domain 1: - | Domain 2: Luck skepticism | full entry in literature-domain-1.bib") in lines
    assert len(lines) == 4 and sum(x.startswith("- shared2010luck ") for x in lines) == 1


def test_every_entry_is_in_exactly_one_planner_place(w):
    views = pv.planner_view(w)
    low = views["intermediate_files/views/low-works.md"]
    for n, text in ((1, D1), (2, D2)):
        full = set(keys_of(views[f"intermediate_files/views/outline-domain-{n}.bib"]))
        for key in keys_of(text):
            listed = re.search(rf"^- {re.escape(key)} \|.*Domain {n}:", low, re.M) is not None
            assert (key in full) != listed, (n, key)


def test_an_entry_without_an_importance_token_is_shown_in_full(w):
    path = w / "literature-domain-2.bib"
    path.write_text(D2 + "\n" + bib_build.entry_text(
        "article", "bare2000x", {"author": "Bare, Al", "title": "Bare", "journal": "Mind",
                                 "year": "2000"}), encoding="utf-8")
    views = pv.planner_view(w)
    assert "bare2000x" in keys_of(views["intermediate_files/views/outline-domain-2.bib"])
    assert "bare2000x" not in views["intermediate_files/views/low-works.md"]


def test_no_low_work_says_so(tmp_path):
    (tmp_path / "literature-domain-1.bib").write_text(
        bib(block("1. A", []), entry("a2000x", "A, B", "2000", "T", "High")), encoding="utf-8")
    low = pv.planner_view(tmp_path)["intermediate_files/views/low-works.md"]
    assert "No work is rated Low." in low


# ---------------------------------------------------------- section works


def test_section_works_adds_exact_tokens_of_its_own_part(w):
    known = set(keys_of(D1)) | set(keys_of(D2))
    sec = {"n": 2, "heading": "## Section 1: Luck", "works": ["kane1999libertarian"]}
    got = pv.section_works(sec, OUTLINE, known)
    assert got == ["kane1999libertarian", "williams1981luck", "smith2020", "smith2020virtue"]
    intro = {"n": 1, "heading": "## Introduction", "works": []}
    # Writer Conventions and the closing notes assign nothing.
    assert pv.section_works(intro, OUTLINE, known) == ["frankfurt1971freedom"]


def test_a_key_is_not_matched_inside_a_longer_key():
    known = {"smith2020", "smith2020virtue"}
    md = "## A\n\nSee smith2020virtue only.\n"
    assert pv.section_works({"n": 1, "heading": "## A", "works": []}, md, known) == [
        "smith2020virtue"]


@pytest.mark.parametrize("text", ["smith2020.", "smith2020,", "`smith2020`", "[smith2020]",
                                  "(smith2020)", "smith2020;"])
def test_a_key_next_to_punctuation_is_matched(text):
    md = f"## A\n\nSee {text} now.\n"
    assert pv.section_works({"n": 1, "heading": "## A", "works": []}, md, {"smith2020"}) == [
        "smith2020"]


def test_a_fenced_heading_is_no_section_boundary():
    md = "## A\n\n```\n## B\n```\nsmith2020\n\n## C\n\njones2010\n"
    known = {"smith2020", "jones2010"}
    assert pv.section_works({"n": 1, "heading": "## A", "works": []}, md, known) == ["smith2020"]
    assert pv.section_works({"n": 2, "heading": "## C", "works": []}, md, known) == ["jones2010"]


# ----------------------------------------------------------- section view


def _outline(w, text=OUTLINE):
    (w / "synthesis-outline.md").write_text(text, encoding="utf-8")


def test_section_view_holds_its_domains_named_works_and_overrides(w):
    _outline(w)
    sec = {"n": 2, "heading": "## Section 1: Luck", "bib_files": ["literature-domain-1.bib"],
           "works": ["kane1999libertarian"]}
    text = pv.section_view(w, sec, {"nagel1979luck"})
    keys = keys_of(text)
    # Domain 1's High and Medium works, then the named works (a Low work of
    # domain 2, outside the section's files, included), then the override.
    assert keys[:2] == ["frankfurt1971freedom", "kane1999libertarian"]
    assert {"williams1981luck", "smith2020", "smith2020virtue", "nagel1979luck"} <= set(keys)
    assert "shared2010luck" not in keys                 # an unnamed Low work stays out
    assert len(keys) == len(set(keys))
    assert "DOMAIN: 1. Free will" in text and "DOMAIN: 2. Moral luck" not in text
    sources = {**chunks_by_key(D2), **chunks_by_key(D1)}
    for key, chunk in chunks_by_key(text).items():
        assert chunk == sources[key]


def test_an_override_key_is_in_every_section_view(w):
    _outline(w)
    for sec in ({"n": 1, "heading": "## Introduction", "bib_files": [], "works": []},
                {"n": 2, "heading": "## Section 1: Luck",
                 "bib_files": ["literature-domain-2.bib"], "works": []}):
        assert "shared2010luck" in keys_of(pv.section_view(w, sec, {"shared2010luck"}))


def test_section_view_adds_every_member_of_a_same_work_group(w):
    path = w / "literature-domain-2.bib"
    path.write_text(D2 + "\n" + entry("reprint2015luck", "Nagel, Thomas", "2015", "Moral Luck",
                                      "Low", same_work_group="nagel1979luck, reprint2015luck"),
                    encoding="utf-8")
    text = path.read_text(encoding="utf-8").replace(
        "@article{nagel1979luck,",
        "@article{nagel1979luck,\n  same_work_group = {nagel1979luck, reprint2015luck},")
    path.write_text(text, encoding="utf-8")
    _outline(w)
    sec = {"n": 1, "heading": "## Introduction", "bib_files": ["literature-domain-2.bib"],
           "works": []}
    assert "reprint2015luck" in keys_of(pv.section_view(w, sec, set()))


def test_writing_again_after_a_bib_change_rewrites_the_view(w):
    _outline(w)
    sec = {"n": 1, "heading": "## Introduction", "bib_files": ["literature-domain-1.bib"],
           "works": []}
    rel = pv.write_section_view(w, sec, set())
    assert rel == "intermediate_files/views/section-1.bib"
    assert "kane1999libertarian" in keys_of((w / rel).read_text(encoding="utf-8"))
    path = w / "literature-domain-1.bib"
    path.write_text(path.read_text(encoding="utf-8").replace("luck, Medium", "luck, Low"),
                    encoding="utf-8")
    pv.write_section_view(w, sec, set())
    assert "kane1999libertarian" not in keys_of((w / rel).read_text(encoding="utf-8"))
    rels = pv.write_planner_view(w)
    low = (w / "intermediate_files/views/low-works.md").read_text(encoding="utf-8")
    assert "- kane1999libertarian |" in low and set(rels) == set(pv.planner_view(w))


def test_known_keys_are_every_domain_bibs_keys(w):
    assert pv.known_keys(w) == set(keys_of(D1)) | set(keys_of(D2))


def test_the_importance_levels_are_research_bibs():
    assert pv.IMPORTANCE == rb.IMPORTANCE


def test_the_first_importance_token_counts_as_the_barrier_keeps_it():
    from stamp_evidence import stamp_keywords  # noqa: PLC0415
    value = "luck, Medium, High"
    assert pv.importance_of({"keywords": value}) == "Medium"
    assert stamp_keywords(value, "EVIDENCE-WEB") == "luck, Medium, EVIDENCE-WEB"


def test_a_bar_in_a_title_does_not_split_a_low_line(tmp_path):
    (tmp_path / "literature-domain-1.bib").write_text(
        bib(block("1. A", []), entry("a2000x", "A, B", "2000", "Either | Or", "Low")),
        encoding="utf-8")
    low = pv.planner_view(tmp_path)["intermediate_files/views/low-works.md"]
    line = next(x for x in low.splitlines() if x.startswith("- a2000x"))
    assert line.count(" | ") == 5 and "Either / Or" in line
