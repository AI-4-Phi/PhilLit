"""Tests for pipeline_parse.py: pure parsers of the wrapped scripts' output.

Fixtures live in tests/fixtures/pipeline/ as `<case>.out.txt` (stdout) and
`<case>.err.txt` (stderr, absent when empty). Paths are replaced by /tmp/w.

Real captures (the script was run; the input was a staged copy of a finished
review, or a tiny hand-written input where noted): `workdir_*` (all six),
`assemble_clean`, `assemble_empty_section`*, `assemble_missing_section`*,
`assemble_usage`, `headings_changed`, `headings_noop`*, `headings_missing`*,
`dedupe_clean`, `dedupe_year_conflict`*, `dedupe_usage`, `dedupe_missing_input`*,
`bibliography_clean`, `bibliography_nothing_cited`*, `bibliography_annotated_refused`,
`bibliography_usage`, `lint_warnings_only`, `lint_clean`*, `lint_citation_error`*,
`lint_markdown_errors`*, `lint_skipped_no_references`*, `lint_unreadable`*, `lint_usage`,
`check_evidence_clean`, `check_evidence_multiline`*, `check_evidence_override`*,
`check_evidence_overrides_unreadable`*, `check_evidence_usage`, `quotes_clean`,
`quotes_fail`*, `quotes_unreadable`*, `quotes_usage`, `split_ok`,
`split_already_split`, `split_not_a_file`, `build_pdf_ok` (* = tiny input).

Every other case is hand-made from the shapes `interfaces.md` documents. The
network scripts (`acquire_fulltext.py`, `evidence_barrier.py`, `verify_paper.py`)
are never run here; their JSON is assembled from the past run's
`evidence_report.json` and `fulltext_acquisition.json` where those hold the data.
"""

import ast
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parent.parent / "skills" / "literature-review" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import pipeline_parse as pp  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "pipeline"


def fx(case: str) -> tuple[str, str]:
    out_p, err_p = FIXTURES / f"{case}.out.txt", FIXTURES / f"{case}.err.txt"
    assert out_p.exists() or err_p.exists(), f"no fixture {case}"
    return (
        out_p.read_text(encoding="utf-8") if out_p.exists() else "",
        err_p.read_text(encoding="utf-8") if err_p.exists() else "",
    )


def run(parser, case: str, rc: int) -> dict:
    out, err = fx(case)
    return parser(rc, out, err)


ALL_PARSERS = [
    pp.parse_workdir, pp.parse_acquire_one, pp.parse_gaps, pp.parse_barrier, pp.parse_assemble,
    pp.parse_headings, pp.parse_dedupe, pp.parse_bibliography, pp.parse_lint, pp.parse_check_evidence,
    pp.parse_quotes, pp.parse_split, pp.parse_build_pdf, pp.parse_verify_paper,
]


def lines_of(res: dict, kind: str) -> list[str]:
    return res["lines"].get(kind, [])


# ------------------------------------------------------------ the contract


@pytest.mark.parametrize("parser", ALL_PARSERS, ids=lambda p: p.__name__)
class TestSafety:
    """Garbage in is "crashed" out, never "ok", whatever the exit code."""

    GARBAGE = [
        "",
        "   \n\n",
        "garbage",
        "\x00\x01\x02 not output",
        "{",
        "[1, 2, 3]",
        "null",
        "{}",
        "Traceback (most recent call last):\n  File \"x.py\", line 1\nKeyError: 'x'\n",
        "é中文 \U0001f600",
        "CHECK-SUMMARY: {}\nQUOTES-SUMMARY: {}",
    ]

    @pytest.mark.parametrize("rc", [0, 1, 2, 3, 4, 7, 127, -9])
    @pytest.mark.parametrize("text", GARBAGE)
    def test_garbage_stdout_is_never_ok(self, parser, rc, text):
        if parser is pp.parse_lint and rc == 0 and not text.strip():
            pytest.skip("an empty lint output is the pass signal")
        assert parser(rc, text, "")["status"] == "crashed"

    @pytest.mark.parametrize("rc", [0, 1, 2, 3, 4, 7, 127, -9])
    @pytest.mark.parametrize("text", GARBAGE)
    def test_garbage_stderr_is_never_ok(self, parser, rc, text):
        if parser is pp.parse_lint and rc == 0:
            pytest.skip("pymarkdown's own stderr passes through the linter at exit 0")
        assert parser(rc, "", text)["status"] == "crashed"

    def test_not_text_is_crashed(self, parser):
        for bad in (None, 1, b"bytes", ["x"]):
            assert parser(0, bad, "")["status"] == "crashed"
            assert parser(0, "", bad)["status"] == "crashed"

    def test_bad_return_code_is_crashed(self, parser):
        for bad in (None, "0", 0.0, True):
            assert parser(bad, "", "")["status"] == "crashed"

    def test_unknown_exit_code_is_crashed(self, parser):
        for rc in (5, 99, 126, 127, -1):
            assert parser(rc, "", "")["status"] == "crashed"

    def test_result_shape(self, parser):
        res = parser(0, "garbage", "")
        assert set(res) >= {"status", "reason", "lines"}
        assert res["status"] in pp.STATUSES
        assert isinstance(res["reason"], str) and res["reason"]
        assert isinstance(res["lines"], dict)

    def test_crlf_input_does_not_break(self, parser):
        assert parser(0, "x\r\ny\r\n", "")["status"] == "crashed"


def test_headings_garbage_stderr_alone_is_crashed():
    assert pp.parse_headings(0, "", "something odd")["status"] == "crashed"
    assert pp.parse_headings(0, "stray stdout", "No heading changes needed.")["status"] == "crashed"
    assert pp.parse_headings(0, "", "")["status"] == "crashed"


# ----------------------------------------------------------------- workdir


class TestWorkdir:
    def test_status_idle(self):
        res = run(pp.parse_workdir, "workdir_status_idle", 0)
        assert res["status"] == "ok"
        assert res["data"] == {"active": False, "abandoned": [], "stranded": []}

    def test_init(self):
        res = run(pp.parse_workdir, "workdir_init", 0)
        assert res["status"] == "ok"
        assert res["data"]["name"] == "demo-review" and res["data"]["mode"] == "inplace"

    def test_resolve_ok(self):
        res = run(pp.parse_workdir, "workdir_resolve", 0)
        assert res["status"] == "ok" and list(res["data"]) == ["workdir"]

    def test_refusal_rc2_keeps_the_json(self):
        res = run(pp.parse_workdir, "workdir_init_refused", 2)
        assert res["status"] == "refused"
        assert "already active" in res["reason"]
        assert res["data"]["active"] == {"name": "demo-review", "mode": "inplace"}
        assert lines_of(res, "error") == [res["data"]["error"]]

    def test_resolve_error_at_rc0_is_a_refusal(self):
        res = run(pp.parse_workdir, "workdir_resolve_none", 0)
        assert res["status"] == "refused"
        assert res["reason"] == "no active review"

    def test_usage_error_rc2_is_crashed(self):
        res = run(pp.parse_workdir, "workdir_usage", 2)
        assert res["status"] == "crashed"
        assert "invalid choice" in res["reason"]

    def test_crash_rc1_uses_the_json_error(self):
        out = json.dumps({"error": "workdir.py crashed: OSError: boom"})
        res = pp.parse_workdir(1, out, "")
        assert res["status"] == "crashed" and res["reason"] == "workdir.py crashed: OSError: boom"

    def test_rc0_that_is_not_an_object_is_crashed(self):
        assert pp.parse_workdir(0, "[1]", "")["status"] == "crashed"

    def test_rc2_json_without_error_is_crashed(self):
        assert pp.parse_workdir(2, '{"name": "x"}', "")["status"] == "crashed"


# ------------------------------------------------------------ acquire_fulltext


class TestAcquireOne:
    def test_acquired(self):
        res = run(pp.parse_acquire_one, "acquire_acquired", 0)
        assert res["status"] == "ok" and res["outcome"] == "acquired"
        assert res["slug"].startswith("t-marchal-2026") and res["source"] == "openalex"
        assert res["hosted"] is False and res["suggestions"] == []

    def test_exists(self):
        res = run(pp.parse_acquire_one, "acquire_exists", 0)
        assert (res["status"], res["outcome"]) == ("ok", "exists")

    def test_not_found_with_suggestions(self):
        res = run(pp.parse_acquire_one, "acquire_not_found", 0)
        assert (res["status"], res["outcome"]) == ("needs_fix", "not_found")
        assert res["suggestions"] == [
            {"url": "https://example.org/paper.pdf", "host": "example.org",
             "title": res["suggestions"][0]["title"]}]
        assert res["suggestions_error"] is None

    def test_not_found_with_suggestions_error(self):
        res = run(pp.parse_acquire_one, "acquire_not_found_suggestions_error", 0)
        assert res["status"] == "needs_fix"
        assert res["suggestions"] == [] and res["suggestions_error"] == "brave: rate limited"

    def test_rejected(self):
        res = run(pp.parse_acquire_one, "acquire_rejected", 0)
        assert (res["status"], res["outcome"]) == ("needs_fix", "rejected")

    def test_refused(self):
        res = run(pp.parse_acquire_one, "acquire_refused", 0)
        assert (res["status"], res["outcome"]) == ("refused", "refused")
        assert res["reason"] == "slug_collision"

    def test_hosted_run_test(self):
        assert run(pp.parse_acquire_one, "acquire_hosted", 0)["hosted"] is True
        assert run(pp.parse_acquire_one, "acquire_hosted_disabled", 0)["hosted"] is False

    def test_crash_json(self):
        res = run(pp.parse_acquire_one, "acquire_crash", 1)
        assert res["status"] == "crashed" and res["reason"] == "KeyError: 'doi'"

    def test_gap_entry_refusal_is_rc2_text_only(self):
        res = run(pp.parse_acquire_one, "acquire_gap_entry_refusal", 2)
        assert res["status"] == "crashed"
        assert "no gap-pass report" in res["reason"]

    def test_unknown_status_is_crashed(self):
        out = json.dumps({"status": "mystery", "tried": []})
        assert pp.parse_acquire_one(0, out, "")["status"] == "crashed"

    def test_missing_tried_is_crashed(self):
        assert pp.parse_acquire_one(0, json.dumps({"status": "acquired"}), "")["status"] == "crashed"

    def test_json_error_at_rc0_is_crashed(self):
        assert pp.parse_acquire_one(0, json.dumps({"error": "x"}), "")["status"] == "crashed"


class TestGaps:
    def test_done(self):
        res = run(pp.parse_gaps, "gaps_done", 0)
        assert res["status"] == "ok" and res["outcome"] == "done"
        assert res["candidates"] == 9 and res["counts"] == {"acquired": 4, "not_found": 5}
        assert res["suggested"] == 3 and res["errors"] == [] and res["warnings"] == []
        assert res["report"] == "intermediate_files/json/fulltext_acquisition.json"
        assert res["hard_limit"] is False

    def test_done_with_errors_is_still_ok_with_the_lines(self):
        res = run(pp.parse_gaps, "gaps_done_with_errors", 0)
        assert res["status"] == "ok" and res["outcome"] == "done_with_errors"
        assert lines_of(res, "error") == ["1/marchal2026architecting: OSError: disk full"]
        assert lines_of(res, "warning") == ["suggestions: 2 not asked (cap or time), 1 failed"]

    def test_hard_limit(self):
        res = run(pp.parse_gaps, "gaps_hard_limit", 1)
        assert res["status"] == "crashed" and res["hard_limit"] is True
        assert res["reason"].startswith("hard_limit: stopped after 570 s")

    def test_crash(self):
        res = run(pp.parse_gaps, "gaps_crash", 1)
        assert res["status"] == "crashed" and res["hard_limit"] is False

    def test_output_that_is_not_the_json_line(self):
        assert run(pp.parse_gaps, "gaps_not_json", 0)["status"] == "crashed"

    def test_missing_field_is_crashed(self):
        out = json.dumps({"status": "done", "candidates": 1})
        assert pp.parse_gaps(0, out, "")["status"] == "crashed"

    def test_unknown_status_is_crashed(self):
        out, _ = fx("gaps_done")
        bad = json.loads(out) | {"status": "partial"}
        assert pp.parse_gaps(0, json.dumps(bad), "")["status"] == "crashed"


# ------------------------------------------------------------------- barrier


class TestBarrier:
    def test_complete(self):
        res = run(pp.parse_barrier, "barrier_complete", 0)
        assert res["status"] == "ok" and res["outcome"] == "complete"
        assert res["stamped"] == sum(res["tiers"].values()) == 144
        assert res["tiers"]["EVIDENCE-ABSTRACT"] == 135
        assert res["degraded_by"] == []
        assert res["report"].endswith("/intermediate_files/json/evidence_report.json")

    def test_degraded_quotes_its_causes_verbatim(self):
        res = run(pp.parse_barrier, "barrier_degraded", 0)
        assert res["status"] == "ok" and res["outcome"] == "degraded"
        assert lines_of(res, "degraded_by") == [
            "domain 3: cleaning_ledger missing",
            "encyclopedia articles failed to fetch: sep:trust, iep:autonomy",
        ]

    def test_failed_reason_is_the_error_line(self):
        res = run(pp.parse_barrier, "barrier_failed", 1)
        assert res["status"] == "crashed"
        assert res["reason"].startswith("no domain bib files found: literature-domain-1.bib")
        assert lines_of(res, "error") == [res["reason"]]

    def test_write_phase_oserror(self):
        res = run(pp.parse_barrier, "barrier_write_failed", 1)
        assert res["status"] == "crashed" and "No space left" in res["reason"]

    def test_self_check_failure(self):
        res = run(pp.parse_barrier, "barrier_self_check", 1)
        assert res["status"] == "crashed" and res["reason"].startswith("self-check:")

    def test_traceback_without_json(self):
        res = run(pp.parse_barrier, "barrier_traceback", 1)
        assert res["status"] == "crashed" and "boom" in res["reason"]

    def test_complete_json_with_exit_one_is_crashed(self):
        assert run(pp.parse_barrier, "barrier_complete_exit_one", 1)["status"] == "crashed"

    def test_unknown_status_is_crashed(self):
        assert run(pp.parse_barrier, "barrier_unknown_status", 0)["status"] == "crashed"

    def test_complete_without_core_fields_is_crashed(self):
        assert run(pp.parse_barrier, "barrier_missing_fields", 0)["status"] == "crashed"

    def test_failed_json_at_exit_zero_is_crashed(self):
        out, _ = fx("barrier_failed")
        assert pp.parse_barrier(0, out, "")["status"] == "crashed"

    def test_degraded_without_causes_is_crashed(self):
        out, _ = fx("barrier_complete")
        bad = json.loads(out) | {"status": "degraded"}
        assert pp.parse_barrier(0, json.dumps(bad), "")["status"] == "crashed"

    def test_self_check_failed_field_blocks_even_when_complete(self):
        out, _ = fx("barrier_complete")
        bad = json.loads(out) | {"self_check_failed": {"x.bib": ["k"]}}
        assert pp.parse_barrier(0, json.dumps(bad), "")["status"] == "crashed"


# ------------------------------------------------------------------ assemble


class TestAssemble:
    def test_clean(self):
        res = run(pp.parse_assemble, "assemble_clean", 0)
        assert res["status"] == "ok"
        assert res["output"] == "literature-review-cognitive-autonomy-ai.md"
        assert [s["name"] for s in res["sections"]] == [f"synthesis-section-{i}.md" for i in range(1, 9)]
        assert res["sections"][0] == {"name": "synthesis-section-1.md", "bytes": 4834}
        assert res["total_bytes"] == 72847 and res["warnings"] == []
        assert lines_of(res, "section")[0] == "  - synthesis-section-1.md (4,834 bytes)"

    def test_empty_section_and_dropped_date_need_a_fix(self):
        res = run(pp.parse_assemble, "assemble_empty_section", 0)
        assert res["status"] == "needs_fix"
        assert lines_of(res, "warning") == [
            "invalid date dropped from frontmatter (need YYYY-MM-DD, got 10 chars)",
            "Empty section: synthesis-section-2.md",
        ]
        assert len(res["sections"]) == 1 and res["total_bytes"] == 23

    def test_missing_section_file(self):
        res = run(pp.parse_assemble, "assemble_missing_section", 1)
        assert res["status"] == "crashed" and res["reason"].startswith("Error: Section files not found")

    def test_usage_error(self):
        assert run(pp.parse_assemble, "assemble_usage", 2)["status"] == "crashed"

    def test_total_that_does_not_add_up_is_crashed(self):
        out, _ = fx("assemble_clean")
        assert pp.parse_assemble(0, out.replace("Total: 72,847", "Total: 72,000"), "")["status"] == "crashed"

    def test_section_count_mismatch_is_crashed(self):
        out, _ = fx("assemble_clean")
        assert pp.parse_assemble(0, out.replace("Assembled 8", "Assembled 7"), "")["status"] == "crashed"

    def test_missing_total_is_crashed(self):
        out, _ = fx("assemble_clean")
        cut = "\n".join(out.split("\n")[:-2])
        assert pp.parse_assemble(0, cut, "")["status"] == "crashed"

    def test_unknown_trailing_text_is_crashed(self):
        out, _ = fx("assemble_clean")
        assert pp.parse_assemble(0, out + "Surprise: something\n", "")["status"] == "crashed"


# ------------------------------------------------------------------- headings


class TestHeadings:
    def test_changed(self):
        res = run(pp.parse_headings, "headings_changed", 0)
        assert res["status"] == "ok" and res["changed"] == 15 == len(res["changes"])
        assert res["changes"][0] == {"line": 54, "old": "### Old problem, old tools", "new": "### 2.1 Old problem, old tools"}
        assert lines_of(res, "heading")[0] == "  L54: '### Old problem, old tools' -> '### 2.1 Old problem, old tools'"
        assert len(lines_of(res, "heading")) == 15

    def test_noop(self):
        res = run(pp.parse_headings, "headings_noop", 0)
        assert res["status"] == "ok" and res["changed"] == 0 and res["lines"] == {}

    def test_missing_file(self):
        res = run(pp.parse_headings, "headings_missing", 1)
        assert res["status"] == "crashed" and res["reason"].startswith("Error: File not found")

    def test_count_mismatch_is_crashed(self):
        _, err = fx("headings_changed")
        assert pp.parse_headings(0, "", err.replace("Normalized 15", "Normalized 14"))["status"] == "crashed"

    def test_unknown_line_is_crashed(self):
        _, err = fx("headings_changed")
        assert pp.parse_headings(0, "", err + "Surprise\n")["status"] == "crashed"


# --------------------------------------------------------------------- dedupe


class TestDedupe:
    def test_clean_run_with_remaps(self):
        res = run(pp.parse_dedupe, "dedupe_clean", 0)
        assert res["status"] == "ok" and res["removed"] == 16
        assert lines_of(res, "key_remap") == [
            "[KEY-REMAP] chlebowski2026mind -> chlebowski2026toomuch",
            "[KEY-REMAP] klein2025extended -> klein2025hollowed",
            "[KEY-REMAP] lange2026deference -> lange2026epistemic",
            "[KEY-REMAP] sahebi2025aimc -> sahebi2025aimediated",
            "[KEY-REMAP] suazo2026between -> galdames2026between",
        ]
        assert res["key_remaps"][0] == ("chlebowski2026mind", "chlebowski2026toomuch")
        assert len(res["key_remaps"]) == 5
        assert lines_of(res, "duplicate")[0] == "  [DEDUPE] Duplicate 'marchal2026architecting' - preferred entry with abstract, copied fulltext_file from loser"
        assert "year_conflict" not in res["lines"]

    def test_no_duplicates(self):
        res = run(pp.parse_dedupe, "dedupe_no_duplicates", 0)
        assert res["status"] == "ok" and res["removed"] == 0 and res["key_remaps"] == []

    def test_year_conflict_needs_a_fix(self):
        res = run(pp.parse_dedupe, "dedupe_year_conflict", 0)
        assert res["status"] == "needs_fix"
        assert len(lines_of(res, "year_conflict")) == 1
        assert lines_of(res, "year_conflict")[0].startswith("  [DEDUPE-DOI] year conflict: 'smith2019deep' (2019, a.bib)")
        assert lines_of(res, "key_remap") == ["[KEY-REMAP] smith2020deep -> smith2019deep"]
        assert res["no_evidence_report"] is True
        assert res["removed"] == 1

    def test_fulltext_lost_verbatim(self):
        res = run(pp.parse_dedupe, "dedupe_fulltext_lost", 0)
        assert res["status"] == "ok"
        assert lines_of(res, "fulltext_lost") == [
            "[FULLTEXT-LOST] ghosh2026experimental: the merged entry is another work's identity (from literature-domain-7.bib:ghosh2026experimental)"]
        assert res["fulltext_lost_keys"] == ["ghosh2026experimental"]

    def test_conflict_lines_and_dropped_chunk_are_reported_not_blocking(self):
        res = run(pp.parse_dedupe, "dedupe_conflicts_and_dropped_chunk", 0)
        assert res["status"] == "ok"
        assert len(lines_of(res, "suffix_conflict")) == 1
        assert len(lines_of(res, "fulltext_conflict")) == 1
        assert len(lines_of(res, "status_conflict")) == 1
        assert lines_of(res, "dropped_chunk") == [
            "WARNING: literature-domain-3.bib: dropped a chunk with no `@type{key,` header: 'stray text'"]

    def test_unreadable_evidence_report_is_crashed(self):
        res = run(pp.parse_dedupe, "dedupe_report_unreadable", 0)
        assert res["status"] == "crashed" and "evidence report unreadable" in res["reason"]

    def test_usage_error_is_rc1(self):
        res = run(pp.parse_dedupe, "dedupe_usage", 1)
        assert res["status"] == "crashed"

    def test_missing_input_is_on_stdout(self):
        res = run(pp.parse_dedupe, "dedupe_missing_input", 1)
        assert res["status"] == "crashed" and res["reason"].startswith("Error: Input file not found")

    def test_unknown_column_zero_marker_is_crashed(self):
        assert run(pp.parse_dedupe, "dedupe_unknown_marker", 0)["status"] == "crashed"

    def test_missing_summary_line_is_crashed(self):
        assert run(pp.parse_dedupe, "dedupe_no_summary", 0)["status"] == "crashed"

    def test_malformed_remap_is_crashed(self):
        assert pp.parse_dedupe(0, "[KEY-REMAP] only-one-key\n\n  No duplicates found\n", "")["status"] == "crashed"


# ----------------------------------------------------------------- bibliography


class TestBibliography:
    def test_clean(self):
        res = run(pp.parse_bibliography, "bibliography_clean", 0)
        assert res["status"] == "ok"
        assert res["matched"] == res["references"] == 118 and res["entries"] == 128
        assert len(res["cited"]) == 118 and res["cited"][0] == "alonbarkat2023human"
        assert res["nothing_cited"] is False and res["lines"] == {}

    def test_a_refused_doi_merge_is_information_not_a_failure(self):
        out, err = fx("bibliography_clean")
        err += ("  [DEDUP] refused: chen2026supporting and jiang2025aibased share DOI "
                "10.1/jiang but title and first author differ: kept both\n")
        res = pp.parse_bibliography(0, out, err)
        assert res["status"] == "ok"
        assert lines_of(res, "dedup")[-1].startswith("  [DEDUP] refused: chen2026supporting")

    def test_nothing_cited_is_ok_and_flagged(self):
        res = run(pp.parse_bibliography, "bibliography_nothing_cited", 0)
        assert res["status"] == "ok" and res["nothing_cited"] is True and res["references"] == 0

    def test_collisions_and_advisories(self):
        res = run(pp.parse_bibliography, "bibliography_collisions", 0)
        assert res["status"] == "needs_fix"
        assert len(lines_of(res, "collision")) == 4
        assert len(lines_of(res, "collision_ambiguous")) == 2
        assert lines_of(res, "collision_ambiguous")[1] == "  [COLLISION] ambiguous: instance 'Lee 2025' (surname-year) matches lee2025impact, lee2025hidden"
        assert lines_of(res, "letter") == [
            "  [LETTER] cited smith2024a (2024a) but not smith2024b (2024b): the year letters no longer run a, b, ... - left as is; report this line in the final summary"]
        assert len(lines_of(res, "same_work")) == 1
        assert lines_of(res, "advisory_failed") == ["  [SAME-WORK] advisory failed: boom"]
        assert lines_of(res, "title") == ["  [TITLE] added lee2025title: the prose cites its title"]
        assert res["references"] == 5

    def test_letter_and_same_work_alone_do_not_block(self):
        err = ("Matched 1/2 BibTeX entries as cited\n"
               "  [LETTER] cited a (2024a) but not b (2024b): the year letters no longer run a, b, ... - left as is; report this line in the final summary\n"
               "  [SAME-WORK] 'k1' (1785), 'k2' (1997) share title and first author across years - likely ONE work cited as two\n"
               "  + a\nWrote ## References (1 entries) to /tmp/w/r.md\n")
        res = pp.parse_bibliography(0, "", err)
        assert res["status"] == "ok"
        assert len(lines_of(res, "letter")) == 1 and len(lines_of(res, "same_work")) == 1

    def test_annotated_bib_is_refused(self):
        res = run(pp.parse_bibliography, "bibliography_annotated_refused", 2)
        assert res["status"] == "refused"
        assert res["reason"].startswith("Error: literature-cognitive-autonomy-ai-annotated.bib is the delivery-split")

    def test_usage_error(self):
        assert run(pp.parse_bibliography, "bibliography_usage", 1)["status"] == "crashed"

    def test_missing_wrote_line_is_crashed(self):
        assert run(pp.parse_bibliography, "bibliography_no_wrote_line", 0)["status"] == "crashed"

    def test_count_mismatch_is_crashed(self):
        assert run(pp.parse_bibliography, "bibliography_count_mismatch", 0)["status"] == "crashed"

    def test_suffix_missing_is_crashed(self):
        res = run(pp.parse_bibliography, "bibliography_suffix_missing", 0)
        assert res["status"] == "crashed"
        assert lines_of(res, "suffix_missing")[0].startswith("WARNING [SUFFIX-MISSING]")

    def test_unknown_marker_is_crashed(self):
        err = "Matched 1/1 BibTeX entries as cited\n  [NEW-MARKER] hello\n  + a\nWrote ## References (1 entries) to x\n"
        assert pp.parse_bibliography(0, "", err)["status"] == "crashed"

    def test_exit_zero_with_nothing_is_crashed(self):
        assert pp.parse_bibliography(0, "", "")["status"] == "crashed"


# ------------------------------------------------------------------------- lint


class TestLint:
    def test_clean_prints_nothing(self):
        res = run(pp.parse_lint, "lint_clean", 0)
        assert res["status"] == "ok" and res["lines"] == {} and res["citation_check_skipped"] is False

    def test_warnings_do_not_block(self):
        res = run(pp.parse_lint, "lint_warnings_only", 0)
        assert res["status"] == "ok"
        assert len(lines_of(res, "warning")) == 7
        assert lines_of(res, "warning")[0].startswith("WARN prose-quality: line 12: gendered pronoun")
        assert "error" not in res["lines"]

    def test_citation_error(self):
        res = run(pp.parse_lint, "lint_citation_error", 1)
        assert res["status"] == "needs_fix"
        assert lines_of(res, "error") == [
            "ERROR citation: line 7: citation 'Nobody (1999)' does not resolve to any References entry (ERROR)"]

    def test_error_and_warning_lines_of_every_shape(self):
        res = run(pp.parse_lint, "lint_error_and_warnings", 1)
        assert res["status"] == "needs_fix"
        assert len(lines_of(res, "error")) == 2 and len(lines_of(res, "warning")) == 2

    def test_pymarkdown_findings(self):
        res = run(pp.parse_lint, "lint_markdown_errors_checked", 1)
        assert res["status"] == "needs_fix"
        assert len(lines_of(res, "error")) == 2 == len(lines_of(res, "markdown_error"))
        assert lines_of(res, "error")[0].startswith("/tmp/w/review.md:3:1: MD022: Headings should be surrounded")
        assert lines_of(res, "hint") == ["  -> Fix: Headings need blank lines above and below",
                                         "  -> Fix: Remove extra blank lines"]

    def test_findings_with_a_skipped_citation_check_are_crashed(self):
        # the real capture: pymarkdown findings on a file with no ## References
        res = run(pp.parse_lint, "lint_markdown_errors", 1)
        assert res["status"] == "crashed" and res["citation_check_skipped"] is True
        assert len(lines_of(res, "markdown_error")) == 3

    def test_skipped_citation_check_is_crashed_even_at_exit_zero(self):
        res = run(pp.parse_lint, "lint_skipped_no_references", 0)
        assert res["status"] == "crashed" and res["citation_check_skipped"] is True
        assert res["reason"] == "citation-check: no ## References section; skipped"

    def test_unreadable_file_is_crashed(self):
        res = run(pp.parse_lint, "lint_unreadable", 1)
        assert res["status"] == "crashed" and res["citation_check_skipped"] is True

    def test_usage_error(self):
        assert run(pp.parse_lint, "lint_usage", 1)["status"] == "crashed"

    def test_exit_one_with_no_finding_is_crashed(self):
        res = run(pp.parse_lint, "lint_rc1_no_findings", 1)
        assert res["status"] == "crashed" and "no finding" in res["reason"]

    def test_unknown_line_is_crashed(self):
        assert run(pp.parse_lint, "lint_unknown_line", 0)["status"] == "crashed"

    def test_error_line_at_exit_zero_is_crashed(self):
        out, _ = fx("lint_citation_error")
        assert pp.parse_lint(0, out, "")["status"] == "crashed"

    def test_other_exit_code_is_crashed(self):
        out, _ = fx("lint_citation_error")
        assert pp.parse_lint(3, out, "")["status"] == "crashed"


# ---------------------------------------------------------------- check_evidence


class TestCheckEvidence:
    def test_clean_run_with_status_claims(self):
        res = run(pp.parse_check_evidence, "check_evidence_clean", 0)
        assert res["status"] == "ok"
        assert res["counts"] == {"unstamped": 0, "none_cited": 0, "reporting_verb": 0, "status_claim": 4,
                                 "retracted_cited": 0, "status_link": 0}
        assert res["total"] == 4 and len(lines_of(res, "status_claim")) == 4 == len(lines_of(res, "check"))
        assert lines_of(res, "status_claim")[0].startswith("CHECK status-claim: kosmyna2025brain (preprint): It is the closest entry")
        assert res["overrides_unreadable"] is False

    def test_multiline_check_is_one_record(self):
        res = run(pp.parse_check_evidence, "check_evidence_multiline", 0)
        assert res["status"] == "ok"
        assert res["counts"]["reporting_verb"] == 3 and res["counts"]["none_cited"] == 2
        first = lines_of(res, "check")[0]
        assert first == ("CHECK reporting-verb: goldman2001experts (EVIDENCE-EXISTENCE): ---\ntitle: T\n---\n\n"
                         "## Introduction\n\nGoldman (2001) argues that experts differ.")
        assert first in lines_of(res, "reporting_verb")
        assert len(lines_of(res, "check")) == 5
        assert lines_of(res, "none_cited") == ["CHECK none-cited: nitchals2026designing",
                                               "CHECK none-cited: stankovic2025comment"]

    def test_override_tag_is_kept_verbatim(self):
        res = run(pp.parse_check_evidence, "check_evidence_override", 0)
        assert res["status"] == "ok"
        assert len(lines_of(res, "override")) == 1
        assert lines_of(res, "override")[0].endswith("differ. [user-requested override]")
        assert lines_of(res, "override")[0] in lines_of(res, "check")

    def test_unreadable_overrides_file_is_flagged(self):
        res = run(pp.parse_check_evidence, "check_evidence_overrides_unreadable", 0)
        assert res["status"] == "ok" and res["overrides_unreadable"] is True
        assert lines_of(res, "warning")[0].startswith("WARNING: check_evidence: overrides file not readable")

    def test_usage_error_is_rc1_with_text_on_stdout(self):
        res = run(pp.parse_check_evidence, "check_evidence_usage", 1)
        assert res["status"] == "crashed"

    def test_missing_summary_is_crashed(self):
        assert run(pp.parse_check_evidence, "check_evidence_no_summary", 0)["status"] == "crashed"

    def test_summary_that_disagrees_with_the_lines_is_crashed(self):
        assert run(pp.parse_check_evidence, "check_evidence_count_mismatch", 0)["status"] == "crashed"

    def test_unknown_check_kind_is_crashed(self):
        res = run(pp.parse_check_evidence, "check_evidence_unknown_kind", 0)
        assert res["status"] == "crashed" and "brand-new-check" in res["reason"]

    def test_empty_stdout_is_crashed(self):
        assert pp.parse_check_evidence(0, "", "")["status"] == "crashed"

    def test_text_before_the_first_record_is_crashed(self):
        out, _ = fx("check_evidence_clean")
        assert pp.parse_check_evidence(0, "stray\n" + out, "")["status"] == "crashed"

    def test_text_after_the_summary_is_crashed(self):
        out, _ = fx("check_evidence_clean")
        assert pp.parse_check_evidence(0, out + "stray\n", "")["status"] == "crashed"


# ----------------------------------------------------------------------- quotes


class TestQuotes:
    def test_clean_with_warnings(self):
        res = run(pp.parse_quotes, "quotes_clean", 0)
        assert res["status"] == "ok"
        assert len(lines_of(res, "warn")) == 6 and "fail" not in res["lines"] and "fix" not in res["lines"]
        assert lines_of(res, "warn")[4] == (
            'WARN uncited-fulltext: kosmyna2025brain (sheet 2, sheet 146): '
            '"systematically scaled down with the amount of external support," [line 126]')
        assert res["counts"]["warn_uncited"] == 5 and res["counts"]["watched"] == 4
        assert res["fail_total"] == 0

    def test_fail_lines(self):
        res = run(pp.parse_quotes, "quotes_fail", 1)
        assert res["status"] == "needs_fix"
        assert lines_of(res, "fail") == [
            'FAIL unclosed-quote: "unclosed quote starts here and never ends." [line 7]',
            'FAIL verbatim: kosmyna2025brain: "connectivity was entirely invented here" [line 7]',
        ]
        assert res["fail_total"] == 2

    def test_licence_bracket_ellipsis(self):
        res = run(pp.parse_quotes, "quotes_licence_lost", 1)
        assert res["status"] == "needs_fix" and len(lines_of(res, "fail")) == 3

    def test_fix_page_blocks_even_at_exit_zero(self):
        res = run(pp.parse_quotes, "quotes_fix_page", 0)
        assert res["status"] == "needs_fix"
        assert lines_of(res, "fix") == ['FIX page: Kosmyna et al. 2025: the text gives page 12, not 14: "scaled down" [line 40]']
        assert lines_of(res, "warn") == ["WARN cap: kosmyna2025brain: 150 words quoted from this work (cap 150)"]

    def test_multiline_record(self):
        res = run(pp.parse_quotes, "quotes_multiline_record", 0)
        assert res["status"] == "ok"
        assert lines_of(res, "warn") == ['WARN uncited: "a quotation that spans\ntwo physical lines" [line 5]']

    def test_exit_two_is_crashed_without_a_summary(self):
        res = run(pp.parse_quotes, "quotes_unreadable", 2)
        assert res["status"] == "crashed" and res["reason"].startswith("check_quotes: unreadable input")
        res = run(pp.parse_quotes, "quotes_crash", 2)
        assert res["status"] == "crashed" and "KeyError" in res["reason"]
        assert run(pp.parse_quotes, "quotes_usage", 2)["status"] == "crashed"

    def test_exit_two_is_crashed_even_with_a_summary_line(self):
        out, _ = fx("quotes_clean")
        assert pp.parse_quotes(2, out, "")["status"] == "crashed"

    def test_no_summary_is_crashed(self):
        assert run(pp.parse_quotes, "quotes_no_summary", 0)["status"] == "crashed"
        assert run(pp.parse_quotes, "quotes_no_summary", 1)["status"] == "crashed"

    def test_fail_line_at_exit_zero_is_crashed(self):
        assert run(pp.parse_quotes, "quotes_fail_but_exit_zero", 0)["status"] == "crashed"

    def test_exit_one_without_fail_count_is_crashed(self):
        out, _ = fx("quotes_clean")
        assert pp.parse_quotes(1, out, "")["status"] == "crashed"

    def test_blocking_count_that_disagrees_with_the_lines_is_crashed(self):
        out, _ = fx("quotes_fail")
        assert pp.parse_quotes(1, out.replace('"fail_verbatim": 1', '"fail_verbatim": 2'), "")["status"] == "crashed"

    def test_unknown_record_is_crashed(self):
        out, _ = fx("quotes_clean")
        assert pp.parse_quotes(0, 'FAIL surprise: x [line 1]\n' + out, "")["status"] == "crashed"

    def test_summary_missing_a_key_is_crashed(self):
        assert pp.parse_quotes(0, 'QUOTES-SUMMARY: {"spans": 1}\n', "")["status"] == "crashed"


# ------------------------------------------------------------------------ split


class TestSplit:
    def test_ok(self):
        res = run(pp.parse_split, "split_ok", 0)
        assert res["status"] == "ok" and res["already_split"] is False
        assert res["written"] == ["literature-cognitive-autonomy-ai.bib", "literature-cognitive-autonomy-ai-annotated.bib",
                                  "research-notes-cognitive-autonomy-ai.md"]
        assert res["summary"]["entries"] == 128 and res["summary"]["research_blocks"] == 7
        assert res["lines"] == {}

    def test_notice_is_reported_not_blocking(self):
        res = run(pp.parse_split, "split_notice", 0)
        assert res["status"] == "ok"
        assert lines_of(res, "notice") == ["SPLIT-NOTICE: dropped a comment block without a DOMAIN: header that held analysis"]

    def test_already_split_is_refused_and_flagged(self):
        res = run(pp.parse_split, "split_already_split", 2)
        assert res["status"] == "refused" and res["already_split"] is True
        assert lines_of(res, "error")[0].startswith(
            "SPLIT-ERROR: literature-cognitive-autonomy-ai.bib has no notes and no research blocks, and ")
        assert "it was already split" in lines_of(res, "error")[0]

    def test_withheld_file_is_refused_with_the_summary(self):
        res = run(pp.parse_split, "split_withheld", 2)
        assert res["status"] == "refused" and res["already_split"] is False
        assert res["written"] == ["literature-demo.bib", "literature-demo-annotated.bib"]
        assert len(lines_of(res, "error")) == 1 and len(lines_of(res, "notice")) == 1

    def test_exit_one_is_crashed_with_the_error_line(self):
        res = run(pp.parse_split, "split_not_a_file", 1)
        assert res["status"] == "crashed" and res["reason"] == "SPLIT-ERROR: not a file: /tmp/w/nonexistent.bib"
        assert run(pp.parse_split, "split_plan_missing", 1)["status"] == "crashed"
        assert run(pp.parse_split, "split_cannot_read", 1)["status"] == "crashed"

    def test_missing_json_summary_is_crashed(self):
        assert run(pp.parse_split, "split_no_json", 0)["status"] == "crashed"

    def test_error_lines_at_exit_zero_are_crashed(self):
        assert run(pp.parse_split, "split_errors_exit_zero", 0)["status"] == "crashed"

    def test_exit_two_with_no_error_is_crashed(self):
        out, _ = fx("split_ok")
        assert pp.parse_split(2, out, "")["status"] == "crashed"

    def test_unknown_line_is_crashed(self):
        out, _ = fx("split_ok")
        assert pp.parse_split(0, "Surprise\n" + out, "")["status"] == "crashed"

    def test_lines_disagreeing_with_the_summary_are_crashed(self):
        out, _ = fx("split_notice")
        assert pp.parse_split(0, out.split("\n", 1)[1], "")["status"] == "crashed"


# --------------------------------------------------------------------- build_pdf


class TestBuildPdf:
    def test_ok(self):
        res = run(pp.parse_build_pdf, "build_pdf_ok", 0)
        assert res["status"] == "ok" and res["pdf_built"] is True
        assert res["pdf"] == "literature-review-cognitive-autonomy-ai.pdf" and res["font"] == "STIX Two Text"
        assert res["lines"] == {}

    def test_missing_characters_line_verbatim(self):
        res = run(pp.parse_build_pdf, "build_pdf_missing_characters", 0)
        assert res["status"] == "ok"
        assert lines_of(res, "pdf_missing_characters") == [
            "WARN pdf-missing-characters: the PDF lacks U+0263 x3, U+2A7D x1; none of the fonts tried has them"]

    def test_a_failed_build_never_blocks(self):
        res = run(pp.parse_build_pdf, "build_pdf_failed", 1)
        assert res["status"] == "ok" and res["pdf_built"] is False
        assert lines_of(res, "pdf_failed") == ["PDF build failed with every font; no PDF written"]
        assert res["failure"] == "PDF build failed with every font; no PDF written"

    def test_write_failure_names_both_lines(self):
        res = run(pp.parse_build_pdf, "build_pdf_cannot_write", 1)
        assert res["status"] == "ok" and res["pdf_built"] is False
        assert len(lines_of(res, "pdf_failed")) == 2

    def test_usage_error_is_crashed(self):
        assert run(pp.parse_build_pdf, "build_pdf_usage", 2)["status"] == "crashed"

    def test_exit_zero_without_the_converted_line_is_crashed(self):
        assert pp.parse_build_pdf(0, "", "")["status"] == "crashed"
        assert pp.parse_build_pdf(0, "Something else\n", "")["status"] == "crashed"

    def test_exit_one_with_unknown_output_is_crashed(self):
        assert pp.parse_build_pdf(1, "boom\n", "")["status"] == "crashed"
        assert pp.parse_build_pdf(1, "", "")["status"] == "crashed"


# ------------------------------------------------------------------ verify_paper


class TestVerifyPaper:
    def test_found(self):
        res = run(pp.parse_verify_paper, "verify_found", 0)
        assert res["status"] == "ok" and res["outcome"] == "found"
        assert res["year"] == 2025 and res["doi"] == "10.1007/s11229-025-04963-2"
        assert res["title"] == "AI-mediated testimony" and res["authors"] == [{"family": "Sahebi", "given": "S."}]

    def test_not_found_needs_a_fix(self):
        res = run(pp.parse_verify_paper, "verify_not_found", 1)
        assert (res["status"], res["outcome"]) == ("needs_fix", "not_found")
        assert res["reason"] == "DOI not found"

    def test_config_error(self):
        res = run(pp.parse_verify_paper, "verify_config_error", 2)
        assert res["status"] == "crashed" and res["outcome"] == "config_error"

    def test_rate_limit_is_crashed_but_recoverable(self):
        res = run(pp.parse_verify_paper, "verify_rate_limit", 3)
        assert res["status"] == "crashed" and res["recoverable"] is True and res["outcome"] == "rate_limit"

    def test_write_failure_rc4_is_crashed(self):
        out, _ = fx("verify_found")
        assert pp.parse_verify_paper(4, out, "")["status"] == "crashed"

    def test_success_with_no_result_is_crashed(self):
        assert run(pp.parse_verify_paper, "verify_success_no_results", 0)["status"] == "crashed"

    def test_unverified_result_is_crashed(self):
        out, _ = fx("verify_found")
        bad = json.loads(out)
        bad["results"][0]["verified"] = False
        assert pp.parse_verify_paper(0, json.dumps(bad), "")["status"] == "crashed"

    def test_error_json_at_exit_zero_is_crashed(self):
        out, _ = fx("verify_not_found")
        assert pp.parse_verify_paper(0, out, "")["status"] == "crashed"

    def test_exit_one_with_success_json_is_crashed(self):
        out, _ = fx("verify_found")
        assert pp.parse_verify_paper(1, out, "")["status"] == "crashed"


# ---------------------------------------------------------------------- fixtures


def test_fixtures_hold_no_home_directory_paths():
    for path in sorted(p for p in FIXTURES.rglob("*") if p.is_file()):
        text = path.read_text(encoding="utf-8")
        assert "/Users/" not in text and "/home/" not in text and "private/tmp" not in text, path.name


def test_no_parser_does_io():
    tree = ast.parse((SCRIPTS / "pipeline_parse.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in {"open", "print", "input", "exec", "eval"}, node.func.id
    assert imported <= {"__future__", "functools", "json", "re"}, imported
