"""split_delivery: the three deliverables of Deliver: split. The binding decisions
this exercises live in split_delivery.py's module docstring."""
import sys
from pathlib import Path

import pytest
from pybtex.database import parse_string

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "skills" / "literature-review" / "scripts"
sys.path.insert(0, str(ROOT / "hooks"))
sys.path.insert(0, str(SCRIPTS))
import fault_lines as fl  # noqa: E402
import split_delivery as sd  # noqa: E402

DEFS = {"FL1.1": "One principle or three?", "FL1.4": "Continuity or rupture with the classical tradition?"}

ENTRY = """@article{waldron2020separation,
  same_work_group = {waldron2013separation, waldron2020separation},
  abstract_source = {s2},
  abstract = {The rationale of the separation of powers.},
  author = {Waldron, Jeremy},
  title = {Separation of powers in thought and practice?},
  journal = {Revista de Direito Administrativo},
  year = {2020},
  year_suffix = {a},
  url = {https://example.org/w},
  urldate = {2026-09-10},
  venue_status = {low-visibility},
  fulltext_file = {intermediate_files/fulltext/doi-10.12660_rda.v279.2020.82914-0123456789ab.txt},
  iep_context = {An IEP passage.},
  doi = {10.12660/rda.v279.2020.82914},
  note = {
  CORE ARGUMENT: the thesis on which FL1.1 turns.

  POSITION: disaggregation; see FL1.1, FL1.4.
  },
  keywords = {separation-of-powers, XCONST, FLOW, High-modernism, FL1.1, FL1.4, AI-RELEVANT, NO-DOI, INCOMPLETE, High, EVIDENCE-ABSTRACT, METADATA\\_CLEANED: journal}
}
"""


def _entries(text):
    return parse_string(text, "bibtex").entries


def test_annotated_keywords_keep_topics_and_drop_every_verdict():
    kw = ("separation-of-powers, XCONST, FLOW, High-modernism, FL1.1, AI-RELEVANT, "
          "ROUTING-DISPUTE, NO-DOI, Medium, INCOMPLETE, no-abstract, EVIDENCE-NONE, "
          "METADATA\\_CLEANED: journal")
    assert sd.annotated_keywords(kw) == "separation-of-powers, XCONST, FLOW, High-modernism"


def test_track_keywords_keep_verdicts_and_drop_only_phase3_tokens():
    kw = "a-topic, FL1.1, AI-RELEVANT, INCOMPLETE, no-abstract, High, EVIDENCE-NONE, METADATA\\_CLEANED: journal"
    assert sd.track_keywords(kw) == "a-topic, FL1.1, AI-RELEVANT, High, EVIDENCE-NONE, METADATA\\_CLEANED: journal"


def test_track_record_drops_notes_and_keeps_every_verdict():
    out = sd.track_record_entry(ENTRY)
    e = _entries(out)["waldron2020separation"].fields
    assert "note" not in e and "CORE ARGUMENT" not in out
    for kept in ("same_work_group", "abstract_source", "year_suffix", "venue_status",
                 "urldate", "iep_context", "fulltext_file"):
        assert kept in e
    kw = e["keywords"]
    for token in ("FL1.1", "AI-RELEVANT", "EVIDENCE-ABSTRACT", "METADATA\\_CLEANED: journal"):
        assert token in kw
    assert ", High," in kw and "INCOMPLETE" not in kw


def test_annotated_substitutes_notes_strips_verdicts_and_the_nine_engine_fields():
    out = sd.annotated_entry(ENTRY, DEFS)
    e = _entries(out)["waldron2020separation"].fields
    assert "the “one principle or three?” fault line turns" in e["note"]
    assert not fl.tags_in(out)
    assert e["keywords"] == "separation-of-powers, XCONST, FLOW, High-modernism"
    for gone in ("same_work_group", "abstract_source", "year_suffix", "venue_status", "urldate",
                 "fulltext_file"):
        assert gone not in e
    assert e["iep_context"] == "An IEP passage."          # not one of the nine (decided)
    assert e["url"] == "https://example.org/w" and e["abstract"].startswith("The rationale")


def test_a_quoted_note_is_substituted_and_re_emitted_braced():
    entry = '@book{k1,\n  title = {T},\n  year = {2020},\n  note = "POSITION: see FL1.1.",\n}\n'
    out = sd.annotated_entry(entry, DEFS)
    assert 'note = {POSITION: see the “one principle or three?” fault line.}' in out
    assert "k1" in _entries(out)


def test_a_keywords_field_that_empties_is_removed():
    entry = "@book{k1,\n  title = {T},\n  year = {2020},\n  keywords = {FL1.1, High, EVIDENCE-EXISTENCE}\n}\n"
    out = sd.annotated_entry(entry, DEFS)
    assert "keywords" not in out and "k1" in _entries(out)
    only_phase3 = "@book{k2,\n  title = {T},\n  year = {2020},\n  keywords = {INCOMPLETE}\n}\n"
    assert "keywords" not in sd.track_record_entry(only_phase3)


def test_undefined_tags_in_note_and_keywords_are_all_named():
    entry = "@book{k1,\n  title = {T},\n  year = {2020},\n  note = {see FL7.7},\n  keywords = {x, FL8.8}\n}\n"
    with pytest.raises(fl.UndefinedFaultLine) as exc:
        sd.annotated_entry(entry, DEFS)
    assert exc.value.tags == ["FL7.7", "FL8.8"]


def test_an_entry_without_notes_or_keywords_passes_through():
    entry = "@book{k1,\n  title = {T},\n  year = {2020}\n}\n"
    assert sd.track_record_entry(entry) == entry
    assert sd.annotated_entry(entry, DEFS) == entry


import json
import subprocess

RULE = "=" * 68
COMMENT = f"""@comment{{
{RULE}
DOMAIN: 1 -- Anatomy
SEARCH_DATE: 2026-09-10
{RULE}

DOMAIN_OVERVIEW:
The move is DISAGGREGATION.

SYNTHESIS_GUIDANCE:
Do not present FL1.1 as settled.
{RULE}
}}
"""
OTHER_COMMENT = "@comment{jabref-meta: databaseType:bibtex;}\n"
OVERFLOW = "@comment{\nKEY_POSITIONS:\n- more analysis\n}\n"
STRING = "@string{rda = {Revista de Direito Administrativo}}\n"
PLAN = "- **FL1.1 — One principle or three?** Waldron.\n- **FL1.4 — Continuity or rupture with the classical tradition?** x.\n"


def _review(tmp_path, bib_text, plan_text=PLAN):
    bib = tmp_path / "literature-sop.bib"
    bib.write_text(bib_text, encoding="utf-8")
    plan = tmp_path / "lit-review-plan.md"
    plan.write_text(plan_text, encoding="utf-8")
    return bib, plan


def _cli(bib, plan=None):
    cmd = [sys.executable, str(SCRIPTS / "split_delivery.py"), str(bib)]
    if plan is not None:
        cmd += ["--plan", str(plan)]
    return subprocess.run(cmd, capture_output=True, cwd=bib.parent)


def _out(r):
    return r.stdout.decode("ascii")          # raises if any byte is not ASCII


def _summary(r):
    return json.loads(_out(r).strip().splitlines()[-1])


def test_the_split_writes_three_files_by_purpose(tmp_path):
    bib, plan = _review(tmp_path, STRING + "\n" + COMMENT + "\n" + OTHER_COMMENT + "\n" + ENTRY)
    r = _cli(bib, plan)
    assert r.returncode == 0, r.stdout + r.stderr
    s = _summary(r)
    assert s["entries"] == 1 and s["domains"] == 1 and s["errors"] == []
    assert s["written"] == ["literature-sop.bib", "literature-sop-annotated.bib",
                            "research-notes-sop.md"]

    track = bib.read_text(encoding="utf-8")
    annotated = (tmp_path / "literature-sop-annotated.bib").read_text(encoding="utf-8")
    notes = (tmp_path / "research-notes-sop.md").read_text(encoding="utf-8")

    for text in (track, annotated):
        assert "@comment" not in text.lower()          # no comment of any kind
        assert "@string{rda" in text                   # macros stay
        assert "waldron2020separation" in parse_string(text, "bibtex").entries
    assert "EVIDENCE-ABSTRACT" in track and "EVIDENCE-" not in annotated
    assert "CORE ARGUMENT" not in track and "CORE ARGUMENT" in annotated
    assert "## 1 -- Anatomy" in notes
    assert "Do not present the “one principle or three?” fault line as settled." in notes


def test_a_dropped_comment_that_held_analysis_is_noticed(tmp_path):
    bib, plan = _review(tmp_path, COMMENT + "\n" + OVERFLOW + "\n" + ENTRY)
    r = _cli(bib, plan)
    assert r.returncode == 0
    assert "SPLIT-NOTICE:" in _out(r) and "KEY_POSITIONS" not in bib.read_text(encoding="utf-8")


def test_an_unknown_label_withholds_only_that_domains_notes(tmp_path):
    bad = (COMMENT.replace("1 -- Anatomy", "2 -- Grey")
           .replace("SYNTHESIS_GUIDANCE:", "SCOPE NOTE:").replace("FL1.1", "FL9.9"))
    bib, plan = _review(tmp_path, COMMENT + "\n" + bad + "\n" + ENTRY)
    r = _cli(bib, plan)
    assert r.returncode == 0
    out = _out(r)
    assert "SPLIT-ERROR:" not in out
    assert "SPLIT-NOTICE:" in out and "'2 -- Grey'" in out and "SCOPE NOTE" in out
    assert ("the research blocks are kept in "
            "intermediate_files/literature-sop-merged.bib") in out
    s = _summary(r)
    assert s["written"] == ["literature-sop.bib", "literature-sop-annotated.bib",
                            "research-notes-sop.md"]
    assert s["domains"] == 2 and s["withheld_domains"] == 1
    notes = (tmp_path / "research-notes-sop.md").read_text(encoding="utf-8")
    assert "## 1 -- Anatomy" in notes and "## 2 -- Grey" in notes
    assert "Notes withheld" in notes and "FL9.9" not in notes   # the withheld text never ships


def test_an_undefined_tag_in_delivered_notes_withholds_the_file(tmp_path):
    bib, plan = _review(tmp_path, COMMENT.replace("FL1.1", "FL9.9") + "\n" + ENTRY)
    stale = tmp_path / "research-notes-sop.md"
    stale.write_text("an older run's notes", encoding="utf-8")
    r = _cli(bib, plan)
    assert r.returncode == 2
    out = _out(r)
    assert "SPLIT-ERROR: research-notes-sop.md not written" in out and "FL9.9" in out
    assert _summary(r)["written"] == ["literature-sop.bib", "literature-sop-annotated.bib"]
    assert not stale.exists()                   # no stale file beside fresh ones


def test_an_undefined_tag_withholds_only_the_annotated_bib(tmp_path):
    bib, plan = _review(tmp_path, ENTRY.replace("FL1.4", "FL9.9"))
    r = _cli(bib, plan)
    assert r.returncode == 2 and "FL9.9" in _out(r)
    assert not (tmp_path / "literature-sop-annotated.bib").exists()
    assert "CORE ARGUMENT" not in bib.read_text(encoding="utf-8")   # track record written
    assert (tmp_path / "research-notes-sop.md").exists()


def test_a_track_record_that_would_not_parse_is_not_written(tmp_path):
    broken = ENTRY.replace("  doi =", "  doi = {x},\n  doi =")      # duplicate field
    bib, plan = _review(tmp_path, broken)
    before = bib.read_text(encoding="utf-8")
    r = _cli(bib, plan)
    assert r.returncode == 2 and "does not parse" in _out(r)
    assert bib.read_text(encoding="utf-8") == before
    assert not (tmp_path / "literature-sop-annotated.bib").exists()


def test_re_running_on_a_split_bib_is_refused(tmp_path):
    bib, plan = _review(tmp_path, COMMENT + "\n" + ENTRY)
    assert _cli(bib, plan).returncode == 0
    annotated = (tmp_path / "literature-sop-annotated.bib").read_text(encoding="utf-8")
    r = _cli(bib, plan)
    assert r.returncode == 2 and "re-run step 3" in _out(r)
    assert (tmp_path / "literature-sop-annotated.bib").read_text(encoding="utf-8") == annotated


def test_a_bib_with_no_notes_and_no_siblings_still_splits(tmp_path):
    bib, plan = _review(tmp_path, "@book{k1,\n  title = {T},\n  year = {2020}\n}\n")
    r = _cli(bib, plan)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "No per-domain research notes" in (tmp_path / "research-notes-sop.md").read_text(encoding="utf-8")


def test_a_moved_plan_is_found_in_intermediate_files(tmp_path):
    bib, plan = _review(tmp_path, ENTRY)
    (tmp_path / "intermediate_files").mkdir()
    plan.rename(tmp_path / "intermediate_files" / plan.name)
    r = _cli(bib, plan)                          # the old top-level path
    assert r.returncode == 0, r.stdout + r.stderr
    annotated = (tmp_path / "literature-sop-annotated.bib").read_text(encoding="utf-8")
    assert ("the “continuity or rupture with the classical tradition?” fault line"
            in annotated)                        # the moved plan's FL1.4 definition was used


def test_a_named_plan_that_does_not_exist_is_an_error(tmp_path):
    bib, _ = _review(tmp_path, ENTRY)
    r = _cli(bib, tmp_path / "missing-plan.md")
    assert r.returncode == 1 and "SPLIT-ERROR:" in _out(r)
    assert not (tmp_path / "literature-sop-annotated.bib").exists()


def test_a_non_utf8_input_is_a_clean_error(tmp_path):
    bib = tmp_path / "literature-sop.bib"
    bib.write_bytes("@book{k1,\n  title = {Müller},\n}\n".encode("cp1252"))
    r = _cli(bib)
    assert r.returncode == 1 and "SPLIT-ERROR:" in _out(r)


def test_report_lines_stay_ascii_for_a_non_ascii_label(tmp_path):
    bad = (COMMENT.replace("1 -- Anatomy", "1 -- Études")
           .replace("SYNTHESIS_GUIDANCE:", f"{RULE}\nÉTUDE ANNEXE\n"))
    bib, plan = _review(tmp_path, bad + "\n" + ENTRY)
    r = _cli(bib, plan)
    assert r.returncode == 0
    out = _out(r)                                # _out() proves all-ASCII
    assert "\\xc9tudes" in out                   # the title, escaped
    assert "TUDE ANNEXE" not in out              # unlabelled text is never quoted


def test_a_run_that_withholds_both_siblings_still_blocks_a_note_less_rerun(tmp_path):
    bib, plan = _review(tmp_path, COMMENT + "\n" + ENTRY)
    original = bib.read_text(encoding="utf-8")
    r = _cli(bib)                                # no --plan: every FLn.n is undefined
    assert r.returncode == 2
    out = _out(r)
    assert out.count("SPLIT-ERROR:") >= 2        # both siblings withheld

    backup = tmp_path / "intermediate_files" / "literature-sop-merged.bib"
    assert backup.exists() and backup.read_text(encoding="utf-8") == original

    r2 = _cli(bib, plan)                         # now with the right plan
    assert r2.returncode == 2
    out2 = _out(r2)
    assert "re-run step 3" in out2 and backup.name in out2
    assert not (tmp_path / "literature-sop-annotated.bib").exists()
    assert not (tmp_path / "research-notes-sop.md").exists()


def test_a_stray_non_entry_chunk_passes_through_uncounted(tmp_path):
    bib, plan = _review(tmp_path, "% header\n" + ENTRY)
    r = _cli(bib, plan)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _summary(r)["entries"] == 1


def test_a_block_without_a_header_rule_is_named_so_in_the_notice(tmp_path):
    bare = "@comment{\nDOMAIN: 2 -- Bare\nDOMAIN_OVERVIEW:\nx\n}\n"
    bib, plan = _review(tmp_path, COMMENT + "\n" + bare + "\n" + ENTRY)
    r = _cli(bib, plan)
    assert r.returncode == 0 and "'2 -- Bare' were withheld: the block had no ==== header" in _out(r)


def test_fulltext_file_is_an_engine_field():
    """EVIDENCE-FULLTEXT's barrier-stamped pointer is workflow plumbing: it
    names a file under the review's intermediate_files, meaningless in a
    reference manager."""
    assert "fulltext_file" in sd.ENGINE_FIELDS
    assert len(sd.ENGINE_FIELDS) == 9



STATUS_ENTRY = ENTRY.replace(
    "  doi = {10.12660/rda.v279.2020.82914},\n",
    "  doi = {10.12660/rda.v279.2020.82914},\n"
    "  status_notice = {correction 10.1000/notice},\n")


def test_status_notice_is_kept_in_both_bibs():
    """PL-39: the field is a licensed fact for readers, not engine
    bookkeeping, so neither delivered bib strips it."""
    assert "status_notice" not in sd.ENGINE_FIELDS
    for out in (sd.track_record_entry(STATUS_ENTRY), sd.annotated_entry(STATUS_ENTRY, DEFS)):
        e = _entries(out)["waldron2020separation"].fields
        assert e["status_notice"] == "correction 10.1000/notice"


# ------------------------------------------------ key tokens (annotations v3)
#
# A v3 note names other works as `[key]` tokens in its COMMENT: parts, and the
# KEY_POSITIONS section lists each position's works by key. Delivery prints a
# token without brackets when the delivered bibliography holds its key (after
# Build's remap), and removes the comment, relation line or Works key when it
# does not, with a notice.

import re  # noqa: E402

V3_COMMENT = f"""@comment{{
{RULE}
DOMAIN: Free will
SEARCH_DATE: 2026-12-01
PAPERS_FOUND: 3 total (High: 1, Medium: 1, Low: 1)
SEARCH_SOURCES: S2
{RULE}

DOMAIN_OVERVIEW:
Compatibilists and libertarians disagree.

KEY_POSITIONS:
- Compatibilism: 3 works - Freedom fits determinism.
  Works: kane1999libertarian, gone2000missing, old2001removed
  Relation: The works here answer [kane1999libertarian].
- Libertarianism: 1 work - Choice is undetermined.
  Works: gone2000missing
- Skepticism: 1 work - Nobody is free.
  Works: jones2011luck
  Relation: The works here reject [gone2000missing].

NOTABLE_GAPS:

SYNTHESIS_GUIDANCE:

RELEVANCE_TO_PROJECT:

{RULE}
}}
"""


def v3_entry(key, note=None):
    note_line = f"  note = {{{note}}},\n" if note is not None else ""
    return (f"@article{{{key},\n  author = {{Kane, Robert}},\n  title = {{T {key}}},\n"
            f"  year = {{1999}},\n{note_line}  keywords = {{High, EVIDENCE-ABSTRACT}}\n}}\n")


def _remap_cli(bib, plan, remaps=(), refused=()):
    cmd = [sys.executable, str(SCRIPTS / "split_delivery.py"), str(bib), "--plan", str(plan)]
    for old, new in remaps:
        cmd += ["--remap", old, new]
    for key in refused:
        cmd += ["--refused", key]
    return subprocess.run(cmd, capture_output=True, cwd=bib.parent)


def _note(tmp_path, key):
    text = (tmp_path / "literature-sop-annotated.bib").read_text(encoding="utf-8")
    fields = _entries(text)[key].fields
    return fields.get("note")


_TOKEN = re.compile(r"\[[^\[\]\s]+\]")


def _no_token_delivered(tmp_path):
    for name in ("literature-sop.bib", "literature-sop-annotated.bib", "research-notes-sop.md"):
        p = tmp_path / name
        if p.exists():
            assert not _TOKEN.search(p.read_text(encoding="utf-8")), name


def test_a_v3_note_keeps_position_and_comment_and_prints_keys_bare(tmp_path):
    note = ("Domain 1 (Free will): POSITION: Compatibilism COMMENT: Replies to "
            "[kane1999libertarian] on FL1.1. Domain 2 (Moral luck): COMMENT: Fits the "
            "luck question.")
    bib, plan = _review(tmp_path, v3_entry("kane1999libertarian")
                        + "\n" + v3_entry("smith2010luck", note))
    r = _remap_cli(bib, plan)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "SPLIT-NOTICE" not in _out(r)
    assert _note(tmp_path, "smith2010luck") == (
        "Domain 1 (Free will): POSITION: Compatibilism COMMENT: Replies to "
        "kane1999libertarian on the “one principle or three?” fault line. "
        "Domain 2 (Moral luck): COMMENT: Fits the luck question.")
    _no_token_delivered(tmp_path)


def test_entries_without_a_note_split_with_a_v3_block(tmp_path):
    bib, plan = _review(tmp_path, V3_COMMENT + "\n" + v3_entry("kane1999libertarian")
                        + "\n" + v3_entry("smith2010luck"))
    r = _remap_cli(bib, plan, remaps=[("old2001removed", "smith2010luck")])
    assert r.returncode == 0, r.stdout + r.stderr
    assert _summary(r)["errors"] == []
    assert _note(tmp_path, "smith2010luck") is None


def test_a_comment_naming_a_remapped_key_shows_the_new_key(tmp_path):
    note = "POSITION: Compatibilism COMMENT: Replies to [old2001removed]."
    bib, plan = _review(tmp_path, v3_entry("kane1999libertarian", note)
                        + "\n" + v3_entry("smith2010luck"))
    r = _remap_cli(bib, plan, remaps=[("old2001removed", "smith2010luck")])
    assert r.returncode == 0, r.stdout + r.stderr
    assert _note(tmp_path, "kane1999libertarian") == (
        "POSITION: Compatibilism COMMENT: Replies to smith2010luck.")
    _no_token_delivered(tmp_path)


def test_a_comment_naming_an_absent_work_is_removed_with_a_notice(tmp_path):
    note = ("Domain 1 (Free will): POSITION: Compatibilism COMMENT: Replies to "
            "[gone2000missing]. Domain 2 (Moral luck): COMMENT: Answers [gone2000missing] "
            "and [kane1999libertarian].")
    bib, plan = _review(tmp_path, v3_entry("kane1999libertarian")
                        + "\n" + v3_entry("smith2010luck", note))
    r = _remap_cli(bib, plan)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _note(tmp_path, "smith2010luck") == "Domain 1 (Free will): POSITION: Compatibilism"
    out = _out(r)
    assert out.count("SPLIT-NOTICE:") == 2
    assert ("SPLIT-NOTICE: literature-sop-annotated.bib: removed a comment from the note of "
            "smith2010luck: it names gone2000missing, which the bibliography does not hold") in out
    assert _summary(r)["notices"] and _summary(r)["errors"] == []
    _no_token_delivered(tmp_path)


def test_an_undefined_tag_only_in_a_removed_comment_withholds_nothing(tmp_path):
    """The fault-line scan reads the note as delivered: a tag in a comment
    that delivery removes is never written, so it withholds no file."""
    note = "POSITION: Compatibilism COMMENT: Replies to [gone2000missing] on FL9.9."
    bib, plan = _review(tmp_path, v3_entry("kane1999libertarian")
                        + "\n" + v3_entry("smith2010luck", note))
    r = _remap_cli(bib, plan)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _summary(r)["errors"] == []
    assert _note(tmp_path, "smith2010luck") == "POSITION: Compatibilism"
    assert "removed a comment from the note of smith2010luck" in _out(r)


def test_a_withheld_entry_leaves_no_removal_notice():
    """An entry that raises UndefinedFaultLine is never written, so the
    removal its note delivery made is not noticed."""
    note = ("POSITION: Compatibilism COMMENT: Replies to [gone2000missing]. "
            "Domain 2 (Moral luck): COMMENT: Fits FL9.9.")
    notices = []
    with pytest.raises(fl.UndefinedFaultLine):
        sd.annotated_entry(v3_entry("smith2010luck", note), DEFS,
                           sd.KeyMap({"smith2010luck"}), notices, "x.bib")
    assert notices == []


def test_a_withheld_annotated_bib_leaves_no_removal_notices(tmp_path):
    bib, plan = _review(tmp_path, v3_entry("kane1999libertarian", "COMMENT: On FL9.9.")
                        + "\n" + v3_entry("smith2010luck", "COMMENT: Replies to [gone2000missing]."))
    r = _remap_cli(bib, plan)
    assert "FL9.9" in _out(r)
    assert "removed a comment" not in _out(r)


def test_a_note_left_empty_is_removed(tmp_path):
    note = "COMMENT: Replies to [gone2000missing]."
    bib, plan = _review(tmp_path, v3_entry("smith2010luck", note))
    r = _remap_cli(bib, plan)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _note(tmp_path, "smith2010luck") is None
    assert "SPLIT-NOTICE:" in _out(r)


def test_a_comment_naming_a_refused_key_or_its_own_entry_is_removed(tmp_path):
    a = "COMMENT: Replies to [kane1999libertarian]."
    b = "POSITION: P COMMENT: Extends [old2001removed]."
    bib, plan = _review(tmp_path, v3_entry("kane1999libertarian")
                        + "\n" + v3_entry("smith2010luck", a)
                        + "\n" + v3_entry("jones2011luck", b))
    r = _remap_cli(bib, plan, remaps=[("old2001removed", "jones2011luck")],
                   refused=["kane1999libertarian"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert _note(tmp_path, "smith2010luck") is None
    assert _note(tmp_path, "jones2011luck") == "POSITION: P"
    out = _out(r)
    assert "names kane1999libertarian, which names two works" in out
    assert "names jones2011luck, which is the entry itself" in out


def test_works_and_relation_lines_are_sanitised_in_the_research_notes(tmp_path):
    bib, plan = _review(tmp_path, V3_COMMENT + "\n" + v3_entry("kane1999libertarian")
                        + "\n" + v3_entry("smith2010luck") + "\n" + v3_entry("jones2011luck"))
    r = _remap_cli(bib, plan, remaps=[("old2001removed", "smith2010luck")])
    assert r.returncode == 0, r.stdout + r.stderr
    notes = (tmp_path / "research-notes-sop.md").read_text(encoding="utf-8")
    assert ("- Compatibilism: 2 works - Freedom fits determinism.\n"
            "  Works: kane1999libertarian, smith2010luck\n"
            "  Relation: The works here answer kane1999libertarian.\n"
            "- Skepticism: 1 work - Nobody is free.\n"
            "  Works: jones2011luck\n") in notes
    assert "Libertarianism" not in notes and "reject" not in notes
    out = _out(r)
    assert out.count("SPLIT-NOTICE:") == 3
    assert "removed gone2000missing from the works of position 'Compatibilism'" in out
    assert "removed position 'Libertarianism'" in out
    assert "removed the relation line of position 'Skepticism'" in out
    _no_token_delivered(tmp_path)


OLD_NOTE = ("CORE ARGUMENT: The author [sic] argues X. RELEVANCE: Central [see FL1.1]. "
            "POSITION: Compatibilism [main].")
OLD_KEY_POSITIONS = COMMENT.replace(
    "SYNTHESIS_GUIDANCE:",
    "KEY_POSITIONS:\n- Compatibilism [main]: 4 papers - see [Kane 1999].\n"
    "  Works: [not, a, list]\n\nSYNTHESIS_GUIDANCE:")


def test_an_old_format_review_is_delivered_unchanged(tmp_path):
    """A review delivered on the v2 note layout: RELEVANCE notes and prose
    KEY_POSITIONS keep every bracket; nothing is removed."""
    bib, plan = _review(tmp_path, OLD_KEY_POSITIONS + "\n" + v3_entry("smith2010luck", OLD_NOTE))
    r = _remap_cli(bib, plan, remaps=[("x", "smith2010luck")])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "SPLIT-NOTICE" not in _out(r)
    assert _note(tmp_path, "smith2010luck") == OLD_NOTE.replace(
        "FL1.1", "the “one principle or three?” fault line")
    notes = (tmp_path / "research-notes-sop.md").read_text(encoding="utf-8")
    assert ("- Compatibilism [main]: 4 papers - see [Kane 1999].\n"
            "  Works: [not, a, list]") in notes


def test_a_track_record_entry_carries_no_note_and_so_no_key_token():
    out = sd.track_record_entry(v3_entry("smith2010luck", "COMMENT: Replies to [kane1999libertarian]."))
    assert "note" not in _entries(out)["smith2010luck"].fields and "[" not in out


OVERVIEW_TOKENS = V3_COMMENT.replace(
    "Compatibilists and libertarians disagree.",
    "Compatibilists [kane1999libertarian] and [old2001removed] disagree with "
    "[gone2000missing] [sic] [1] [Kane 1999] [ibid] [smithndvirtue] [oldndx].").replace(
    "NOTABLE_GAPS:\n", "NOTABLE_GAPS:\nNobody answers [kane1999libertarian].\n")


def test_a_bracketed_key_in_an_overview_section_is_printed_bare(tmp_path):
    """A delivered key prints as itself, a remapped key as its survivor, any
    other key-shaped token (lowercase, a digit) without its brackets; other
    bracket text is left alone. One notice for the file."""
    bib, plan = _review(tmp_path, OVERVIEW_TOKENS + "\n" + v3_entry("kane1999libertarian")
                        + "\n" + v3_entry("smith2010luck") + "\n" + v3_entry("smithndvirtue"))
    r = _remap_cli(bib, plan, remaps=[("old2001removed", "smith2010luck"),
                                      ("oldndx", "smithndvirtue")])
    assert r.returncode == 0, r.stdout + r.stderr
    notes = (tmp_path / "research-notes-sop.md").read_text(encoding="utf-8")
    assert ("Compatibilists kane1999libertarian and smith2010luck disagree with "
            "gone2000missing [sic] [1] [Kane 1999] [ibid] smithndvirtue smithndvirtue.") in notes
    assert "Nobody answers kane1999libertarian." in notes
    out = _out(r)
    assert out.count("SPLIT-NOTICE: research-notes-sop.md: printed 6 bracketed citekeys in "
                     "the domain notes without brackets") == 1
    assert out.count("SPLIT-NOTICE: research-notes-sop.md: printed") == 1
    assert not re.search(r"\[[a-z][a-z0-9]*[0-9][a-z0-9]*\]", notes)


def test_two_positions_collapsed_into_one_delivered_key_list_it_once(tmp_path):
    block = V3_COMMENT.replace(
        "  Works: kane1999libertarian, gone2000missing, old2001removed\n",
        "  Works: kane1999libertarian, old2001removed\n").replace(
        "- Libertarianism: 1 work - Choice is undetermined.\n  Works: gone2000missing\n",
        "- Libertarianism: 1 work - Choice is undetermined.\n  Works: older1990x\n"
        "- Dualism: 2 works - Two minds.\n  Works: older1990x, smith2010luck\n")
    bib, plan = _review(tmp_path, block + "\n" + v3_entry("kane1999libertarian")
                        + "\n" + v3_entry("smith2010luck"))
    r = _remap_cli(bib, plan, remaps=[("old2001removed", "kane1999libertarian"),
                                      ("older1990x", "kane1999libertarian")])
    assert r.returncode == 0, r.stdout + r.stderr
    notes = (tmp_path / "research-notes-sop.md").read_text(encoding="utf-8")
    assert "- Compatibilism: 1 work - Freedom fits determinism.\n" \
           "  Works: kane1999libertarian\n" in notes
    assert "Libertarianism" not in notes
    assert "- Dualism: 1 work - Two minds.\n  Works: smith2010luck\n" in notes
    out = _out(r)
    assert ("removed position 'Libertarianism' in domain 'Free will': its works are listed "
            "under an earlier position") in out
