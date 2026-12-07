"""Tests for pipeline_summary.py: the run summary is built by rule from the
records and reports of a review folder. Records and reports are written by
hand in the shapes pipeline_steps.py and the agents write, with real script
lines taken from tests/fixtures/pipeline/."""

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "skills" / "literature-review" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROOT / "hooks"))
import pipeline_parse as pp  # noqa: E402
import pipeline_steps as st  # noqa: E402
import pipeline_summary as sm  # noqa: E402
import research_describe as rd  # noqa: E402
from pipeline_store import Store  # noqa: E402
from pybtex.database import parse_string  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "pipeline"
GOLDEN = FIX / "summary" / "expected-ready.md"
NAME = "demo"
PIPE = "intermediate_files/pipeline"
RES = "intermediate_files/research"


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def no_run(step, argv):  # the summary runs no command
    raise AssertionError(f"summary ran {step}")


def make_ctx(tmp_path: Path):
    workspace = tmp_path / "ws"
    workdir = workspace / "reviews" / NAME
    (workdir / PIPE).mkdir(parents=True)
    (workspace / ".phillit").mkdir()
    return st.Ctx(workdir=workdir, workspace=workspace, name=NAME, store=Store(workdir),
                  scripts=SCRIPTS, run=no_run)


def write(ctx, rel: str, text: str) -> Path:
    path = ctx.workdir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def write_json(ctx, rel: str, obj) -> Path:
    return write(ctx, rel, json.dumps(obj, indent=2))


def record(ctx, unit: str, result: dict, inputs=None, outputs=None):
    ctx.store.write_record(unit, inputs=inputs or {}, outputs=outputs or {}, result=result)


def report(ctx, unit: str, data: dict):
    write_json(ctx, f"{PIPE}/reports/{unit}.json", data)


# ------------------------------------------------------------ real lines

CHECK_OUT = fx("check_evidence_multiline.out.txt")
CHECK_PARSED = pp.parse_check_evidence(0, CHECK_OUT, "")
assert CHECK_PARSED["status"] == "ok"
MULTILINE_CHECK = CHECK_PARSED["lines"]["check"][0]
assert "\n" in MULTILINE_CHECK
ODD_SPACING_CHECK = "CHECK none-cited: lange2026epistemic   (EVIDENCE-NONE):  two  spaces [user-requested override]"
QUOTES_OUT = fx("quotes_multiline_record.out.txt")
QUOTES_SUMMARY = [ln for ln in QUOTES_OUT.split("\n") if ln.startswith("QUOTES-SUMMARY: ")][0]
WARN_CAP = 'WARN cap: kosmyna2025brain quotes 140 words in total [lines 9, 12]'
WARN_UNCITED_FT = 'WARN uncited-fulltext: "testing helps" [line 5] is in the full text of goldman2001experts at p. 12'
FULLTEXT_LOST = fx("dedupe_fulltext_lost.out.txt").split("\n")[0]
KEY_REMAP = ("lange2026deference", "lange2026epistemic")
YEAR_CONFLICT_FIXED = fx("dedupe_year_conflict.err.txt").split("\n")[1].strip()
YEAR_CONFLICT_LEFT = ("[DEDUPE] year conflict: 'risko2016cognitive' (2016, a.bib) and "
                      "'risko2016offloading' (2017, b.bib) share one citation key - the survivor "
                      "'risko2016cognitive' keeps 2016, chosen by abstract and importance, not by "
                      "year; check it against the prose (and CrossRef) and fix the wrong year "
                      "before generating the bibliography")
COLLISION = [ln.strip() for ln in fx("bibliography_collisions.err.txt").split("\n")
             if "[COLLISION] ambiguous: lee2025impact, lee2025hidden share" in ln][0]
COLLISION_RESOLVED = "[COLLISION] dropped lee2025other: shares surname/year with lee2025impact and no citation instance supports it"
LETTER = "[LETTER] cited lee2025impact as 2025b but not lee2025hidden (2025a)"
SPLIT_NOTICE = fx("split_notice.out.txt").split("\n")[0]
PDF_WARN = fx("build_pdf_missing_characters.out.txt").split("\n")[1]
GAPS_LINE = fx("gaps_done_with_errors.out.txt").strip()
GAPS_PARSED = pp.parse_gaps(0, GAPS_LINE, "")
BARRIER_LINE = fx("barrier_degraded.out.txt").strip()
BARRIER_PARSED = pp.parse_barrier(0, BARRIER_LINE, "")
MD_WAIVER = "literature-review-demo.md:41:1: MD013: Line length [Expected: 80; Actual: 212]"

OVERRIDE_LANGE = ('Tier override (user request): lange2026deference (EVIDENCE-EXISTENCE); '
                  "user's description: \"the paper on deference to 'expert' machines\"")
OVERRIDE_RISKO = "Tier override (user request): risko2016cognitive (EVIDENCE-NONE)"

MERGED_BIB = """@article{lange2026epistemic,
  author = {Lange, Anna},
  title = {Epistemic Deference to Machines},
  journal = {Synthese},
  year = {2026},
  doi = {10.1007/978-3-032-01377-4_9},
  keywords = {EVIDENCE-EXISTENCE}
}

@article{risko2016cognitive,
  author = {Risko, Evan F. and Gilbert, Sam J.},
  title = {Cognitive Offloading},
  journal = {Trends in Cognitive Sciences},
  year = {2016},
  keywords = {EVIDENCE-NONE}
}

@article{goldman2001experts,
  author = {Goldman, Alvin I.},
  title = {Experts: Which Ones Should You Trust?},
  journal = {Philosophy and Phenomenological Research},
  year = {2001},
  keywords = {EVIDENCE-ABSTRACT}
}
"""

REVIEW = """---
title: Demo
---

## Introduction

Lange (2026) argues that deference to machines can be rational. Goldman (2001)
asks which experts to trust.

## References

Goldman, Alvin I. 2001. "Experts: Which Ones Should You Trust?"
"""

DOMAIN_2_BIB = """@comment{
====================================================================
DOMAIN: Machine testimony
SEARCH_DATE: 2026-11-20
PAPERS_FOUND: 4 total (High: 2, Medium: 1, Low: 1)
SEARCH_SOURCES: SEP, IEP, PhilPapers, Semantic Scholar, OpenAlex
====================================================================

DOMAIN_OVERVIEW:
Overview text.

NOTABLE_GAPS:
Stage 1 fetch failed: testimony (status: 503)
Little work on  machine testimony in law.

SYNTHESIS_GUIDANCE:
Guidance.
====================================================================
}

@article{lange2026epistemic,
  author = {Lange, Anna},
  title = {Epistemic Deference to Machines},
  journal = {Synthese},
  year = {2026}
}
"""


# The content id of each fixture work with a description basis, by basis name
# (filled by ``work``): the real ``research_describe.content_id``, which the
# summary recomputes.
_IDS: dict = {}
_CAPTURE = {"provenance": "agent", "fetched_with": "mcp__fetch__fetch", "text": "page text"}


def cid(name: str) -> str:
    return _IDS[name]


def ptr(n: int, i: int) -> dict:
    return {"file": f"intermediate_files/json/s2_{n}_main.json", "record": i}


def work(key, members, *, fields=None, basis=None, web=None, disagreements=(), outcome="matched"):
    """A Merge work; ``basis`` names a web work's capture (its hash stands in
    for the text; ``build_research`` writes the file), which gives the work a
    description basis and its content id."""
    w = _work(key, members, fields=fields, web=web, disagreements=disagreements,
              outcome=outcome)
    if basis:
        w["capture_sha256"] = hashlib.sha256(basis.encode("utf-8")).hexdigest()
        w["web"] = {"url": f"https://example.org/{key}", "capture_path": f"{RES}/captures-1/{key}.json",
                    "meta": {}, "missing": []}
        w["content_id"] = _IDS[basis] = rd.content_id(w, load_capture=lambda p: _CAPTURE)
    return w


def _work(key, members, *, fields, web, disagreements, outcome):
    return {"key": key, "content_id": None,
            "members": [{"domain": d, "local": loc} for d, loc in members],
            "pick": {"domain": members[0][0], "local": members[0][1]},
            "outcome": outcome, "detail": "identity agrees", "entry_type": "article",
            "fields": fields or {}, "field_sources": {}, "abstract": None,
            "abstract_sha256": None, "abstract_source": None, "capture_sha256": None,
            "web": web, "raw": {}, "source_id": None, "disagreements": list(disagreements),
            "dedupe_events": []}


def f(author, title, year):
    return {"author": author, "title": title, "year": year}


def index_entry(ctx, content_id: str, *, abstained: bool):
    write_json(ctx, f"{RES}/describe/index/{content_id}.json", {
        "version": 1, "id": content_id, "abstained": abstained,
        "note": None if abstained else "The work argues something.", "web_span": [], "fill": {},
        "basis_sha256": "b" * 64, "batch": 1, "attempt": "describe-1-1",
        "manifest_sha256": "c" * 64})


def build_research(ctx):
    """Merge, Annotate, Describe and the bib step of two domains, with one
    candidate for every disposition and one work for every section."""
    smith = work("smith2019deep", [(1, "smith1"), (1, "smith1b"), (2, "smith2")],
                 fields=f("Smith, Ann", "Deep Trust", "2019"), basis="smith",
                 disagreements=[{"field": "year", "values": [
                     {"domain": 1, "local": "smith1", "value": "2019"},
                     {"domain": 1, "local": "smith1b", "value": "2019"},
                     {"domain": 2, "local": "smith2", "value": "2020"}]}])
    lange1 = work("lange2026deference", [(1, "lange1")], basis="lange1",
                  fields=f("Lange, Anna", "Epistemic Deference", "2026"))
    lange2 = work("lange2026epistemic", [(2, "lange2")], basis="lange2",
                  fields=f("Lange, Anna", "Epistemic Deference to Machines", "2026"))
    review = work("book2020review", [(1, "k1")], fields=f("Doe, Jane", "A Book Review", "2020"))
    gone = work("gone2021post", [(1, "webx")], fields=f("Roe, Rick", "Gone", "2021"),
                web={"url": "https://example.org/gone", "capture_path": "c.json",
                     "meta": {}, "missing": []})
    muller = work("muller2020trust", [(2, "muller2")], fields=f("M{\\\"u}ller, Max", "Trust", "2020"))
    wang = work("wang2022failed", [(2, "wang2")], basis="wang",
                fields=f("Wang, Wei", "A Failed Batch", "2022"))
    works = [smith, lange1, lange2, review, gone, muller, wang]
    for w in works:
        if w["capture_sha256"]:
            write_json(ctx, w["web"]["capture_path"], _CAPTURE)
    write_json(ctx, f"{RES}/works.json", {"version": 1, "merge_version": 1, "works": works})
    record(ctx, "merge", {"step_status": "ok", "blocking": [], "merge_version": 1, "domains": 2,
                          "works": 7, "shared": 1, "disagreements": 1})
    write_json(ctx, f"{RES}/verified-1.json", {"version": 1, "domain": 1, "drops": [
        {"pointers": [ptr(1, 3)], "outcome": "no_match", "detail": "no source found the work"},
        {"pointers": [{"stage": "web", "url": "https://example.org/post", "capture": "p.json"}],
         "outcome": "insufficient_identity", "detail": None}], "records": [
        {"key": "smith1", "pointers": [ptr(1, 4)], "outcome": "matched"},
        {"key": "smith1b", "pointers": [ptr(1, 5)], "outcome": "matched"},
        {"key": "k1", "pointers": [ptr(1, 7)], "outcome": "matched"},
        {"key": "webx", "pointers": [{"stage": "web", "url": "https://example.org/gone",
                                       "capture": "g.json"}], "outcome": "matched"},
        {"key": "lange1", "pointers": [ptr(1, 9)], "outcome": "matched"}]})
    write_json(ctx, f"{RES}/verified-2.json", {"version": 1, "domain": 2, "drops": [], "records": [
        {"key": "smith2", "pointers": [ptr(2, 1)], "outcome": "matched"},
        {"key": "lange2", "pointers": [ptr(2, 2), ptr(2, 3)], "outcome": "matched"},
        {"key": "muller2", "pointers": [ptr(2, 4)], "outcome": "matched"},
        {"key": "wang2", "pointers": [ptr(2, 5)], "outcome": "matched"}]})
    keep = {"decision": "keep", "reason": "on topic"}
    write_json(ctx, f"{RES}/annotations-1.json", {"version": 2, "domain": 1, "works": [
        {"key": "smith1", **keep}, {"key": "smith1b", "decision": "drop", "reason": "same as smith1"},
        {"key": "k1", "decision": "drop", "reason": "a book review, not the book"},
        {"key": "webx", **keep}, {"key": "lange1", **keep}]})
    write_json(ctx, f"{RES}/annotations-2.json", {"version": 2, "domain": 2, "works": [
        {"key": "smith2", "decision": "drop", "reason": "off the domain's question"},
        {"key": "lange2", **keep}, {"key": "muller2", **keep}, {"key": "wang2", **keep}]})
    write_json(ctx, f"{RES}/describe/batch-1.json", {"version": 1, "batch": 1, "works": []})
    index_entry(ctx, cid("smith"), abstained=False)
    index_entry(ctx, cid("lange1"), abstained=True)
    index_entry(ctx, cid("lange2"), abstained=False)
    return {"smith": smith}


# The bib step's text drops (research_bib.BuildResult.text_drops): a shared
# work's comment drop is in every keeping domain's record.
SHARED_DROP = {"domain": 1, "kind": "comment", "key": "smith2019deep",
               "named": ["nobody1"], "reason": "names a work the domain did not keep"}
MEMBER_DROP = {"domain": 1, "kind": "member", "position": "Trust as reliance",
               "named": ["k1"], "reason": "not a kept work of the domain"}
RELATION_DROP = {"domain": 2, "kind": "relation", "position": "Machine `testimony`",
                 "named": ["[sic]"], "reason": "holds a bracket that is not a key of the "
                                               "domain's works"}


def build_rich(ctx, *, delivered=True):
    """A review folder after Deliver with something to report in every
    section of the summary."""
    w = ctx.workdir
    moved = "intermediate_files/" if delivered else ""
    write_json(ctx, f"{PIPE}/plan.json", {"domains": [
        {"n": 1, "name": "Epistemic trust", "focus": "f", "key_questions": []},
        {"n": 2, "name": "Machine testimony", "focus": "f", "key_questions": []}]})
    write_json(ctx, f"{PIPE}/outline.json", {"sections": [
        {"n": 1, "heading": "Introduction", "bib_files": []},
        {"n": 2, "heading": "Trust in machines", "bib_files": []}]})
    write_json(ctx, f"{PIPE}/request.json", {
        "topic": "trust in machines", "target_length": None,
        "named_works": [{"title": "Epistemic Deference to Machines", "author": "Lange",
                         "year": "2026", "doi": None, "description": None}],
        "anchors": [
            {"title": "Cognitive Offloading", "author": "Risko", "year": "2016", "doi": None,
             "result": pp.parse_acquire_one(0, fx("acquire_not_found.out.txt"), "")},
            {"title": "Experts", "author": "Goldman", "year": "2001", "doi": None,
             "result": pp.parse_acquire_one(0, fx("acquire_acquired.out.txt"), "")}]})
    record(ctx, "plan", {})
    record(ctx, "outline", {})
    write(ctx, f"{moved}literature-domain-1.bib", "@article{a, title={A}, year={2020}}\n")
    write(ctx, f"{moved}literature-domain-2.bib", DOMAIN_2_BIB)
    write(ctx, f"literature-review-{NAME}.md", REVIEW)
    if delivered:
        write(ctx, f"intermediate_files/literature-{NAME}-merged.bib", MERGED_BIB)
        write(ctx, f"literature-{NAME}.bib", "@comment{track record}\n")
    else:
        write(ctx, f"literature-{NAME}.bib", MERGED_BIB)

    record(ctx, "overrides", {"step_status": "ok", "blocking": [], "works": [
        {"title": "Epistemic Deference to Machines", "author": "Lange", "year": "2026",
         "doi": None, "description": "the paper on deference to 'expert' machines",
         "keys": ["lange2026deference"], "tier": "EVIDENCE-EXISTENCE", "status": "matched",
         "matched_by": "title", "line_written": True, "line": OVERRIDE_LANGE,
         "below_abstract": True},
        {"title": "Cognitive Offloading", "author": "Risko", "year": "2016", "doi": None,
         "description": None, "keys": ["risko2016cognitive"], "tier": "EVIDENCE-NONE",
         "status": "matched", "matched_by": "title", "line_written": True,
         "line": OVERRIDE_RISKO, "below_abstract": True},
        {"title": "Machines and Minds", "author": "Clark", "year": "2003", "doi": None,
         "description": None, "keys": [], "tier": None, "status": "ambiguous",
         "matched_by": "author_year", "line_written": False, "line": None,
         "below_abstract": False}]})
    gaps = dict(GAPS_PARSED, step_status="ok", blocking=[], suggestions=[
        {"domain": 1, "key": "muller2020trust", "surname": "M{\\\"u}ller", "year": "2020",
         "title": "{Trust} and {AI}", "suggestions": [
             {"url": "https://example.org/muller.pdf", "host": "example.org",
              "title": "Trust and AI (PDF)"}]}])
    record(ctx, "gaps", gaps)
    summary = json.loads(BARRIER_LINE)
    summary["venue_vetting"]["status"] = "skipped"
    summary["status_notice"] = {"status": "partial", "reason": "3 entries were not checked"}
    summary["abstract_corroboration"].update(probe_error=0, corroboration_deadline=2)
    summary["fulltext"] = {"status": "complete", "stamped": 4,
                           "rejected": {"identity_mismatch": 1}, "deadline": 0,
                           "unbound_records": 1}
    record(ctx, "barrier", dict(BARRIER_PARSED, step_status="ok", blocking=[], summary=summary,
                                report_extract={
                                    "venue_vetting": {"status": "skipped",
                                                      "reason": "no OPENALEX_API_KEY",
                                                      "error": None},
                                    "status_notice": {"status": "partial",
                                                      "reason": "3 entries were not checked"},
                                    "fulltext": {"status": "complete", "error": None,
                                                 "rejected": {}, "deadline": [],
                                                 "unbound_records": [
                                                     {"slug": "risko-2016", "title": "Cognitive {O}ffloading",
                                                      "surname": "Risko", "year": "2016", "doi": None}]}}))
    for n, entries, issues in ((1, 12, ["Semantic Scholar: HTTP 429 after 3 retries"]),
                               (2, 4, [])):
        unit = f"find-{n}"
        record(ctx, unit, {})
        report(ctx, unit, {"attempt": f"{unit}-1",
                           "candidates_path": str(w / f"{RES}/candidates-{n}.json"),
                           "sources": entries + 3, "source_issues": issues, "gaps": [],
                           "listed_per_search": {}, "search_date": "2026-12-01",
                           "search_sources": ["S2"]})
        record(ctx, f"annotate-{n}", {})
    record(ctx, "describe-1", {})
    build_research(ctx)
    drops_1 = [{"key": "k1", "pointers": [ptr(1, 7)], "stage": "annotate",
                "reason": "a book review, not the book"},
               {"key": "webx", "pointers": [], "stage": "bib",
                "reason": "fill not in capture", "detail": "title 'Gone'"}]
    record(ctx, "bib-1", {"step_status": "ok", "entries": 12, "drops": drops_1,
                          "final_keys": {"smith1": "smith2019deep", "lange1": "lange2026deference"},
                          "aliases": {"smith1b": "smith2019deep"},
                          "text_drops": [SHARED_DROP, MEMBER_DROP],
                          "flag_raised": ["smith2019deep"]})
    record(ctx, "bib-2", {"step_status": "ok", "entries": 4,
                          "drops": [{"key": "smith2", "pointers": [ptr(2, 1)], "stage": "annotate",
                                     "reason": "off the domain's question"}],
                          "final_keys": {"lange2": "lange2026epistemic",
                                         "muller2": "muller2020trust", "wang2": "wang2022failed"},
                          "aliases": {}, "text_drops": [SHARED_DROP, RELATION_DROP],
                          "flag_raised": ["muller2020trust"]})
    # an earlier find round of domain 1 (the broaden's copy) adds its issue
    write_json(ctx, f"{RES}/find-1.r1.report.json", {"source_issues": ["CORE:  no API key set"]})
    record(ctx, "write-1", {})
    report(ctx, "write-1", {"attempt": "write-1-1", "section_path": str(w / "synthesis-section-1.md"),
                            "claims_checked": 1,
                            "support_lines": ['goldman2001experts | abstract | "which experts"'],
                            "unsupported_cut": ["Goldman (2001) shows experts agree - no support in the abstract"],
                            "narrowed": ["Lange (2026) proves -> argues - the tier licenses existence only"]})
    record(ctx, "write-2", {})
    report(ctx, "write-2", {"attempt": "write-2-2", "section_path": str(w / "synthesis-section-2.md"),
                            "claims_checked": 0, "support_lines": [], "unsupported_cut": [],
                            "narrowed": []})
    record(ctx, "build", {
        "step_status": "ok", "blocking": [], "title": "Demo", "heading_errors": [],
        "fulltext_lost": [FULLTEXT_LOST], "key_remaps": [list(KEY_REMAP)],
        "key_refused": [["intermediate_files/literature-domain-2.bib", "muller2020trust",
                         "muller2020trusta"]],
        "overrides_changed": [OVERRIDE_LANGE.replace("lange2026deference", "lange2026deference, lange2026epistemic")],
        "assemble_warnings": [],
        "year_conflicts": [
            {"finding": YEAR_CONFLICT_FIXED, "key": "smith2019deep", "years": ["2019", "2020"],
             "doi": "10.1000/example.1", "crossref_year": 2020, "crossref_status": "ok"},
            {"finding": YEAR_CONFLICT_LEFT, "key": "risko2016cognitive", "years": ["2016", "2017"],
             "doi": None, "crossref_year": None, "crossref_status": "no doi"}]})
    record(ctx, "refs", {"step_status": "ok", "blocking": [], "round": 3, "status": "needs_fix",
                         "lines": {"collision": [COLLISION, COLLISION_RESOLVED], "letter": [LETTER]}})
    evidence = {"status": "ok", "lines": {"check": [MULTILINE_CHECK, ODD_SPACING_CHECK],
                                          "override": [ODD_SPACING_CHECK]}}
    quotes = {"status": "ok", "lines": {"warn": [WARN_UNCITED_FT, WARN_CAP,
                                                 'WARN uncited: "a scare quote" [line 3]']},
              "counts": {}}
    record(ctx, "check", {"round": 3, "step_status": "ok", "blocking": [], "lint": {"status": "ok"},
                          "evidence": evidence, "quotes": quotes, "advisory": [],
                          "waivers_applied": [{"finding": MD_WAIVER, "reason": "a DOI URL in References"}]})
    write(ctx, f"{PIPE}/steps/quotes-3.out", WARN_CAP + "\n" + QUOTES_SUMMARY + "\n")
    for r, rep in ((1, {"fixed": [YEAR_CONFLICT_FIXED], "left": [],
                        "waived": [{"finding": MD_WAIVER, "reason": "a DOI URL in References"}],
                        "bib_edits": ["smith2019deep: year 2019 -> 2020 (CrossRef)"],
                        "retracted_status": []}),
                   (2, {"fixed": [], "left": [{"finding": YEAR_CONFLICT_LEFT,
                                               "reason": "the prose cites the 2016 original"}],
                        "waived": [], "bib_edits": ["added @misc gdpr2016 for (GDPR 2016)"],
                        "retracted_status": []}),
                   (3, {"fixed": [], "left": [{"finding": COLLISION,
                                               "reason": "the prose cites both works"}],
                        "waived": [], "bib_edits": [],
                        "retracted_status": [
                            {"sentence": "Smith (2019) found an effect.", "states_status": False},
                            {"sentence": "Jones (2018), since retracted, found one.", "states_status": True}]})):
        unit = f"assemble-{r}"
        record(ctx, unit, {})
        report(ctx, unit, dict(rep, attempt=f"{unit}-1"))
    record(ctx, "split", {"step_status": "ok", "blocking": [], "split_errors": [],
                          "split_notices": [SPLIT_NOTICE], "written": []})
    record(ctx, "render", {"step_status": "ok", "blocking": [], "built_from": "x",
                           "built": [f"literature-review-{NAME}.docx", f"literature-review-{NAME}.pdf"],
                           "not_built": [], "pdf_missing_characters": [PDF_WARN]})
    ctx.store.save_state({
        "attempts": {"plan": 1, "find-1": 2, "find-2": 1, "annotate-1": 1, "annotate-2": 1,
                     "describe-1": 2, "outline": 1, "write-1": 1, "write-2": 2, "assemble-1": 1,
                     "assemble-2": 1, "assemble-3": 1},
        "describe_batches": {"1": {"ids": [cid("wang")], "manifest_sha256": "c" * 64,
                                   "attempts": 2, "report_failures": 0}},
        "describe_id_attempts": {cid("wang"): 2},
        "broadened": ["find-1"], "worker_restarts": 1, "fix_round": 3,
        "flags": {"split_done": True, "cleanup_done": True, "rendered_done": True}})


# ----------------------------------------------------------------- golden


def test_golden_ready_summary(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    expected = GOLDEN.read_text(encoding="utf-8")
    assert md == expected
    assert data["counts"]["domains"] == 2 and data["counts"]["sources"] == 16
    assert data["outcome"] == "ready"
    json.dumps(data)   # the run report is JSON


def test_golden_covers_every_listed_item(tmp_path):
    """The rich case carries one instance of every item of the spec's list."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    _data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    for needle in (sm.NAMED_WORK_RISK, "Cited in the review: yes.", "Cited in the review: no.",
                   "could not be identified", "no PDF (not_found)", "stored PDF could not be bound",
                   "Gap texts: acquired 4, not_found 5; 3 suggested.", "OSError: disk full",
                   "suggestions: 2 not asked", "https://example.org/muller.pdf", "Müller",
                   "helps later reviews", "Venue check: skipped (no OPENALEX_API_KEY)",
                   "Publication-status lookup: partial", "domain 3: cleaning_ledger missing",
                   "stay citable", "Full-text pass:", "Domain Epistemic trust: CORE:  no API key set",
                   "Little work on  machine testimony", "unsupported and cut", "narrowed",
                   FULLTEXT_LOST, YEAR_CONFLICT_FIXED, "CrossRef (may be the online-first year): 2020.",
                   "Ended: fixed in fix round 1.", "Ended: left in fix round 2",
                   MULTILINE_CHECK, ODD_SPACING_CHECK, "The user asked for this work.",
                   QUOTES_SUMMARY, WARN_CAP, WARN_UNCITED_FT, LETTER, COLLISION, SPLIT_NOTICE,
                   PDF_WARN, sm.PDF_CHARS_POINTER, MD_WAIVER, "smith2019deep: year 2019 -> 2020",
                   "added @misc gdpr2016", "the prose cites both works", "Smith (2019) found an effect.",
                   "writer: 2 unit(s)", "write-2 took 2 attempts", "restarted 1 time(s)"):
        assert needle in md, needle
    assert COLLISION_RESOLVED not in md
    assert 'WARN uncited: "a scare quote"' not in md
    assert "Jones (2018), since retracted" not in md


def test_candidates_not_kept_lists_each_stage_once_with_its_reason(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    nk = data["domains"][0]["not_kept"]
    assert nk["verify"] == [
        "intermediate_files/json/s2_1_main.json record 3: no_match (no source found the work)",
        "https://example.org/post: insufficient_identity"]
    # the annotator's drop comes from its file, never a second time from bib-<n>
    assert nk["annotate"] == [
        "k1 (intermediate_files/json/s2_1_main.json record 7): a book review, not the book"]
    assert nk["bib"] == [
        "webx (https://example.org/gone): fill not in capture (title 'Gone')"]
    assert nk["merged"] == [
        "smith1b (intermediate_files/json/s2_1_main.json record 5): merged into kept work "
        "smith2019deep"]
    assert nk["build"] == [
        "lange1 (intermediate_files/json/s2_1_main.json record 9): lange2026deference was "
        "joined into lange2026epistemic"]
    assert data["domains"][1]["not_kept"]["annotate"] == [
        "smith2 (intermediate_files/json/s2_2_main.json record 1): off the domain's question"]
    assert data["counts"]["not_kept"] == {"verify": 2, "merge": 0, "annotate": 2, "bib": 1,
                                          "build": 1}
    assert data["counts"]["merged"] == 1
    assert data["domains"][0]["candidates"] == 15 and data["domains"][0]["sources"] == 12
    digest = sm.render_digest(data, "run-summary.md")
    assert ("6 candidates not kept: 2 dropped by Verify, 2 dropped by the annotator, "
            "1 dropped by the bib step, 1 joined into another work by Build "
            "(see Candidates not kept).") in digest
    assert "1 candidate merged into a kept work (see Candidates not kept)." in digest
    assert "## Candidates not kept" in md


def test_every_pointer_has_one_disposition(tmp_path):
    """Each candidate of the rich case, kept or not, leaves exactly one trace,
    and the one shows the record that decided it."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    rows = [r for d in data["domains"] for r in d["dispositions"]]
    pointers = [p for r in rows for p in r["pointers"]]
    fed = []       # every pointer the fixture's verified files hold
    for n in (1, 2):
        v = json.loads((ctx.workdir / RES / f"verified-{n}.json").read_text(encoding="utf-8"))
        for x in [*v["drops"], *v["records"]]:
            fed += [sm._one_pointer(p) for p in x["pointers"]]
    assert sorted(pointers) == sorted(fed) and len(set(fed)) == len(fed) == 12
    by = {(r["key"] or r["pointers"][0]): r["disposition"] for r in rows}
    assert by == {
        "intermediate_files/json/s2_1_main.json record 3": "verify_drop",
        "https://example.org/post": "verify_drop",
        "smith1": "kept", "smith1b": "merged", "k1": "domain_drop", "webx": "bib_drop",
        "lange1": "build_remap", "smith2": "domain_drop", "lange2": "kept",
        "muller2": "build_refused", "wang2": "kept"}
    assert not [r for r in rows if r["disposition"] in ("pending", "untraced")]
    assert [r["to"] for r in rows if r["disposition"] in ("build_remap", "build_refused")] == [
        "lange2026epistemic", "muller2020trusta"]


def test_a_dropped_sibling_of_a_kept_member_is_merged_not_dropped(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    row = next(r for r in data["domains"][0]["dispositions"] if r["key"] == "smith1b")
    assert row["disposition"] == "merged" and row["work"] == "smith2019deep"


def test_a_work_dropped_by_the_bib_step_traces_every_member(tmp_path):
    """The bib step records one drop for a work (its first kept member); every
    other member of the work in that domain traces to it."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    ctx.store.write_record("bib-1", inputs={}, outputs={}, result={
        "step_status": "ok", "entries": 0, "final_keys": {}, "aliases": {},
        "drops": [{"key": "smith1", "pointers": [], "stage": "clean",
                   "reason": "cleaned entry fails validation", "detail": "a bad field"}]})
    data, _md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    rows = {r["key"]: r for r in data["domains"][0]["dispositions"] if r["key"]}
    assert rows["smith1"]["disposition"] == rows["smith1b"]["disposition"] == "bib_drop"
    assert rows["smith1b"]["reason"] == "cleaned entry fails validation"


def test_candidates_wait_for_the_records_that_decide_them(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    ctx.store.drop_record("bib-1")
    data, _md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    rows = {r["key"]: r["disposition"] for r in data["domains"][0]["dispositions"] if r["key"]}
    assert rows["smith1"] == rows["lange1"] == "pending"
    assert rows["k1"] == "domain_drop"      # the annotation alone decides it
    (ctx.workdir / RES / "works.json").unlink()
    data, _md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    assert {r["disposition"] for r in data["domains"][0]["dispositions"] if r["key"]} == {"pending"}


def test_shared_works_name_who_found_kept_and_dropped_each(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    [w] = data["shared_works"]
    assert w["key"] == "smith2019deep" and w["kept_by"] == [1]
    assert [d["name"] for d in w["domains"]] == ["Epistemic trust", "Machine testimony"]
    assert w["dropped_by"] == [{"n": 2, "reason": "off the domain's question"}]
    section = md.split("## Shared works", 1)[1].split("\n## ", 1)[0]
    assert '```\nsmith2019deep (Smith 2019, "Deep Trust")\n```\n\nFound by Epistemic trust, ' \
           "Machine testimony; kept by Epistemic trust. Dropped by Machine testimony, with " \
           "the reason:" in section
    assert "```\nDomain Machine testimony: off the domain's question\n```" in section
    assert ("1 work found by more than one domain (see Shared works)."
            in sm.render_digest(data, "x"))


def test_a_record_merge_dropped_is_traced_to_merge(tmp_path):
    """PL-90: a verified record Merge could not render is in works.json's
    drops and no work; its candidate is dropped by Merge, not untraced."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    ptr = {"file": "intermediate_files/json/s2_1_main.json", "record": 11}
    v = json.loads((ctx.workdir / RES / "verified-1.json").read_text(encoding="utf-8"))
    v["records"].append({"key": "brace1", "pointers": [ptr], "fields": {}})
    write_json(ctx, f"{RES}/verified-1.json", v)
    works = json.loads((ctx.workdir / RES / "works.json").read_text(encoding="utf-8"))
    works["drops"] = [{"domain": 1, "key": "brace1", "pointers": [ptr],
                       "reason": "cannot be rendered: unbalanced braces in title: 'A {b'"}]
    write_json(ctx, f"{RES}/works.json", works)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    rows = {r["key"]: r for r in data["domains"][0]["dispositions"] if r["key"]}
    assert rows["brace1"]["disposition"] == "merge_drop"
    assert data["domains"][0]["not_kept"]["merge"] == [
        "brace1 (intermediate_files/json/s2_1_main.json record 11): cannot be rendered: "
        "unbalanced braces in title: 'A {b'"]
    assert data["counts"]["not_kept"]["merge"] == 1 and data["counts"]["untraced"] == 0
    assert "1 dropped by Merge" in sm.render_digest(data, "x")
    assert "Domain " in md and "dropped by Merge:" in md


def test_a_work_one_domain_found_is_no_shared_work(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    works = json.loads((ctx.workdir / RES / "works.json").read_text(encoding="utf-8"))
    works["works"] = [w for w in works["works"] if w["key"] != "smith2019deep"]
    write_json(ctx, f"{RES}/works.json", works)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["shared_works"] == [] and "## Shared works" not in md


def test_merge_disagreements_show_every_members_value(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    [x] = data["merge_disagreements"]
    assert x["field"] == "year" and [v["value"] for v in x["values"]] == ["2019", "2019", "2020"]
    assert ("```\ndomain Epistemic trust, smith1: 2019\ndomain Epistemic trust, smith1b: 2019\n"
            "domain Machine testimony, smith2: 2020\n```") in md
    assert ("1 field where the records of a merged work disagree (see Merge disagreements)."
            in sm.render_digest(data, "x"))


def test_not_described_splits_into_three_reasons_and_lists_web_works_only(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    nd = data["not_described"]
    assert {k: [x["key"] for x in v] for k, v in nd.items()} == {
        "no_verbatim_page": ["gone2021post"],
        "abstained": ["lange2026deference"], "failed_batch": ["wang2022failed"]}
    assert nd["failed_batch"][0]["batch"] == 1 and nd["failed_batch"][0]["attempts"] == 2
    section = md.split("## Not described", 1)[1].split("\n## ", 1)[0]
    for key in ("gone2021post", "lange2026deference", "wang2022failed"):
        assert f"\n{key} (" in section
    # a kept work with an abstract or no text at all is no web work: not listed
    for key in ("muller2020trust", "smith2019deep", "lange2026epistemic"):
        assert key not in section
    assert ("Argument not described for 3 kept works: 1 page without verbatim text, "
            "1 abstained by the describer, 1 failed batch (see Not described)."
            in sm.render_digest(data, "x"))


def test_a_batch_still_in_progress_is_not_a_failure(tmp_path):
    """A needed id missing from the index counts as failed only once its
    batch or the id used every attempt."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    ctx.store.save_state({"describe_batches": {"1": {"ids": [cid("wang")], "attempts": 1,
                                                     "manifest_sha256": "c" * 64}}})
    data, _md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    assert data["not_described"]["failed_batch"] == []


def test_a_failed_batch_never_shows_zero_attempts(tmp_path):
    """The batch's own attempts count when no id was charged (a batch whose
    reports failed as a whole)."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    ctx.store.save_state({"describe_batches": {"1": {"ids": [cid("wang")], "attempts": 2,
                                                     "manifest_sha256": "c" * 64}}})
    data, md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    assert data["not_described"]["failed_batch"][0]["attempts"] == 2
    assert "batch 1, 2 failed attempt(s)" in md


def test_untraced_candidates_are_named_only_when_there_are_some(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["counts"]["untraced"] == 0 and "no traceable disposition" not in sm.render_digest(data, "x")
    ctx.store.write_record("bib-1", inputs={}, outputs={}, result={
        "step_status": "ok", "entries": 1, "final_keys": {}, "aliases": {}, "drops": []})
    data, md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    assert data["counts"]["untraced"] == 4
    assert ("4 candidates with no traceable disposition, which means a record is broken "
            "(see Candidates not kept).") in sm.render_digest(data, "x")
    assert "candidates no record accounts for" in md


def test_a_work_nobody_kept_needs_no_description(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    ann = json.loads((ctx.workdir / RES / "annotations-2.json").read_text(encoding="utf-8"))
    for w in ann["works"]:
        if w["key"] == "wang2":
            w.update(decision="drop", reason="off topic")
    write_json(ctx, f"{RES}/annotations-2.json", ann)
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["not_described"]["failed_batch"] == []


def test_build_joined_works_name_both_keys_and_works(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["build_joined"] == [{
        "removed": "lange2026deference", "survivor": "lange2026epistemic",
        "removed_work": 'Lange 2026, "Epistemic Deference"',
        "survivor_work": 'Lange 2026, "Epistemic Deference to Machines"'}]
    assert ("Build joined these two works; Merge had kept them apart. The survivor's note "
            'wins:\n\n```\nlange2026deference (Lange 2026, "Epistemic Deference") -> '
            'lange2026epistemic (Lange 2026, "Epistemic Deference to Machines")\n```') in md
    assert ("1 pair of works Build joined that Merge kept apart "
            "(see Build joined works Merge kept apart)." in sm.render_digest(data, "x"))


def test_key_refusals_use_the_checks_finding_text(tmp_path):
    import pipeline_steps  # noqa: PLC0415
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    [r] = data["key_refusals"]
    finding = pipeline_steps.key_refused_finding(*r)
    assert f"## Key refusals\n\n```\n{finding}\n```" in md
    assert "1 key refusal (see Key refusals)." in sm.render_digest(data, "x")


def test_merge_errors_name_the_refused_record(tmp_path):
    ctx = make_ctx(tmp_path)
    reason = "Merge failed: domain 2 record 'wang2': cannot be rendered: bad entry type"
    ctx.store.write_record("merge", inputs={}, outputs={}, result={
        "step_status": "crashed", "blocking": [reason], "merge_version": 1, "domains": 2,
        "error": reason})
    data, md = sm.compose_summary(ctx, outcome="blocked", reason=reason)
    assert data["merge_errors"] == [reason]
    assert f"## Merge errors\n\nThe merge step failed, so no domain was annotated from merged works:\n\n```\n{reason}\n```" in md
    assert "The merge step failed (see Merge errors)." in sm.render_digest(data, "x")


def test_a_good_merge_has_no_errors_section(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["merge_errors"] == [] and "## Merge errors" not in md


def test_describe_batches_are_agent_units(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["agents"]["roles"]["describer"] == {"units": 1, "attempts": 2, "retried": [
        {"unit": "describe-1", "attempts": 2, "accepted": True}]}
    assert "describer: 1 unit(s), 2 attempt(s); describe-1 took 2 attempts." in md


def test_a_domain_without_a_bib_record_is_not_researched(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    ctx.store.drop_record("bib-2")
    data, _md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    assert [d["accepted"] for d in data["domains"]] == [True, False]
    assert data["counts"]["domains_accepted"] == 1 and data["counts"]["sources"] == 12


def test_named_work_lines_open_a_ready_summary(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    _data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    blocks = md.split("\n\n")
    assert blocks[0] == f"# Run summary: {NAME}"
    assert blocks[1].startswith('Lange 2026, "Epistemic Deference to Machines" '
                                "(lange2026deference, lange2026epistemic, EVIDENCE-EXISTENCE): ")
    assert blocks[2].startswith('Risko 2016, "Cognitive Offloading" (risko2016cognitive, EVIDENCE-NONE): ')


def test_override_named_by_surviving_key(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    lange = data["named_works"]["overrides"][0]
    assert lange["keys"] == ["lange2026deference", "lange2026epistemic"]
    assert lange["cited"] is True
    assert data["named_works"]["overrides"][1]["cited"] is False


def test_paths_before_deliver(tmp_path):
    """A blocked run before Deliver reads the files at their original paths."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx, delivered=False)
    data, md = sm.compose_summary(ctx, outcome="blocked", reason="a checker crashed")
    assert data["named_works"]["overrides"][0]["cited"] is True
    assert "Little work on  machine testimony" in md


# -------------------------------------------------------- verbatim, empty


def test_verbatim_lines_survive_byte_for_byte(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    _data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert f"```\n{MULTILINE_CHECK}\n```" in md
    assert f"```\n{ODD_SPACING_CHECK}\n```" in md


def test_fence_outgrows_backticks_in_the_line():
    line = "CHECK none-cited: x (EVIDENCE-NONE): uses ```code``` here"
    fenced = sm._fence(line)
    assert fenced == f"````\n{line}\n````"


def test_empty_sections_are_omitted(tmp_path):
    ctx = make_ctx(tmp_path)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert md == (f"# Run summary: {NAME}\n\nThe review passed its checks. This summary was "
                  "written just before the review was published.\n\n"
                  "Literature finders ran at effort medium.\n")
    assert "## " not in md
    assert data["counts"]["domains"] == 0


def test_clean_check_has_only_its_round_line(tmp_path):
    ctx = make_ctx(tmp_path)
    record(ctx, "check", {"round": 1, "step_status": "ok", "blocking": [],
                          "evidence": {"status": "ok", "lines": {}},
                          "quotes": {"status": "ok", "lines": {}}, "waivers_applied": []})
    _data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert "## Checks\n\nFinal check: round 1." in md
    for absent in ("## Named works", "## Fix rounds", "## Delivery", "## Agents"):
        assert absent not in md


# -------------------------------------------------------- blocked, stopped


@pytest.mark.parametrize("outcome,word", [("blocked", "Blocked"), ("stopped", "Stopped")])
def test_blocked_and_stopped_open_with_reason(tmp_path, outcome, word):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    reason = "2 blocking finding(s) remain after 3 fix rounds."
    _data, md = sm.compose_summary(ctx, outcome=outcome, reason=reason)
    blocks = md.split("\n\n")
    assert blocks[1] == f"{word}: {reason}"
    assert blocks[2] == sm.CONTINUE_SENTENCE == "Starting the review again continues it."
    assert blocks[3].startswith("Lange 2026")
    assert "The review passed its checks" not in md


def test_blocked_summary_lists_blocking_findings_and_failed_agents(tmp_path):
    ctx = make_ctx(tmp_path)
    record(ctx, "check", {"round": 3, "step_status": "blocked",
                          "blocking": ['FAIL verbatim: kosmyna2025brain: "invented" [line 7]'],
                          "evidence": {"status": "ok", "lines": {}},
                          "quotes": {"status": "needs_fix", "lines": {}}, "waivers_applied": []})
    write_json(ctx, f"{PIPE}/outline.json", {"sections": [{"n": 1, "heading": "Intro", "bib_files": []}]})
    ctx.store.save_state({"attempts": {"write-1": 2, "find-3": 1}})
    _data, md = sm.compose_summary(ctx, outcome="blocked", reason="the write-1 agent gave no valid report")
    assert 'Blocking findings:\n\n```\nFAIL verbatim: kosmyna2025brain: "invented" [line 7]\n```' in md
    assert f"write-1: {sm.AGENT_FAILED} (attempts: 2)." in md
    assert "find-3: no valid report yet (attempts: 1)." in md
    assert "Section 1 (Intro): not source-checked" in md


def test_unaccepted_report_is_not_read(tmp_path):
    """A valid report without a record is no accepted work."""
    ctx = make_ctx(tmp_path)
    write_json(ctx, f"{PIPE}/plan.json", {"domains": [{"n": 1, "name": "D", "focus": "f",
                                                        "key_questions": []}]})
    report(ctx, "find-1", {"attempt": "find-1-1", "candidates_path": "x.json", "sources": 3,
                           "source_issues": ["S2: invented issue"], "gaps": [],
                           "listed_per_search": {}, "search_date": "d", "search_sources": []})
    _data, md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    assert "invented issue" not in md


def test_unknown_outcome_raises(tmp_path):
    with pytest.raises(ValueError):
        sm.compose_summary(make_ctx(tmp_path), outcome="done", reason=None)


# ------------------------------------------------------------ review_cites

TWO_SMITHS = """@article{smith2020trust, author={Smith, Ann and Jones, Bob}, title={Trust in Machines}, journal={J}, year={2020}}
@article{smith2020doubt, author={Smith, Ann and Brown, Cy}, title={Doubt in Machines}, journal={J}, year={2020}}
@article{lee2019other, author={Lee, Dee}, title={Other Things}, journal={J}, year={2019}}
"""


def test_review_cites_cited_and_uncited():
    bib = parse_string(TWO_SMITHS, "bibtex")
    review = "## Introduction\n\nLee (2019) says something.\n"
    assert sm.review_cites(review, "lee2019other", bib) is True
    assert sm.review_cites(review, "smith2020trust", bib) is False
    assert sm.review_cites(review, {"keys": ["x", "lee2019other"]}, bib) is True


def test_review_cites_two_works_same_author_and_year():
    bib = parse_string(TWO_SMITHS, "bibtex")
    review = "## Introduction\n\nSmith and Jones (2020) argue that trust matters.\n"
    assert sm.review_cites(review, "smith2020trust", bib) is True
    assert sm.review_cites(review, "smith2020doubt", bib) is False


def test_review_cites_ignores_the_references_section():
    bib = parse_string(TWO_SMITHS, "bibtex")
    review = ("## Introduction\n\nNothing cited.\n\n## References\n\n"
              "Lee, Dee. 2019. \"Other Things.\" *J*.\n")
    assert sm.review_cites(review, "lee2019other", bib) is False


def test_delivery_names_what_was_not_built_and_split_errors(tmp_path):
    ctx = make_ctx(tmp_path)
    error = fx("split_withheld.out.txt").split("\n")[0]
    assert error.startswith("SPLIT-ERROR: ")
    record(ctx, "split", {"step_status": "ok", "blocking": [], "split_errors": [error],
                          "split_notices": [], "written": []})
    record(ctx, "render", {"step_status": "ok", "blocking": [], "built_from": "x", "built": [],
                           "not_built": ["DOCX and PDF not built: pandoc is not installed"],
                           "pdf_missing_characters": []})
    _data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert (f"## Delivery\n\n```\n{error}\n```\n\n```\nDOCX and PDF not built: pandoc is "
            f"not installed\n```\n\n{sm.NOT_BUILT_NOTE}") in md
    assert sm.PDF_CHARS_POINTER not in md


# ------------------------------------------------------------------ digest


def test_digest_is_short_and_points_to_the_full_report(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    lines = sm.render_digest(data, "intermediate_files/run-summary.md").splitlines()
    assert lines[0] == "The review passed its checks."
    assert lines[1].startswith("Lange 2026") and lines[1].endswith(sm.NAMED_WORK_RISK)
    assert lines[-1] == "Full report: intermediate_files/run-summary.md"
    assert len(lines) <= 40    # the rich case holds every kind of problem at once
    assert all(len(x) < 400 for x in lines)


def test_digest_names_each_problem_kind_of_the_rich_case(tmp_path):
    """Every kind of problem the rich case's full report holds shows up as a
    line, with the full report's section to look in."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    digest = sm.render_digest(data, "x")
    import pipeline_briefs  # noqa: PLC0415  (its fence-aware line reader)
    headings = [ln[3:] for ln in pipeline_briefs._markdown_lines(md) if ln.startswith("## ")]
    assert headings      # the rich case renders sections
    for section in headings:
        if section == "Agents":
            continue     # asserted below: only failures are problems
        assert f"(see {section})" in digest, section
    # Agents: retries that ended accepted are no problem; failures are
    assert ("(see Agents)" in digest) == bool(data["agents"]["failed"] or data["agents"]["unfinished"])


def test_every_digest_pointer_names_a_section_of_the_full_report(tmp_path):
    """The reverse of the test above: a "(see X)" whose section X the full
    report does not have sends the reader nowhere ("1 reference-list line to
    check (see Build)", while those lines are under Checks; PL-105)."""
    import re as _re  # noqa: PLC0415
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    digest = sm.render_digest(data, "x")
    import pipeline_briefs  # noqa: PLC0415
    headings = {ln[3:] for ln in pipeline_briefs._markdown_lines(md) if ln.startswith("## ")}
    pointers = set(_re.findall(r"\(see ([^)]+)\)", digest))
    assert pointers and pointers <= headings, pointers - headings
    # The reference-list lines are rendered under Checks (_md_checks), and the
    # Build section may be absent when they are not.
    ref_line = [ln for ln in digest.splitlines() if "reference-list line" in ln]
    assert ref_line and ref_line[0].endswith("(see Checks).")
    assert "Year-letter lines from References:" in md.split("## Checks", 1)[1]


def test_digest_blocked_opens_with_reason_and_continue_sentence(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, _md = sm.compose_summary(ctx, outcome="blocked", reason="2 blocking findings remain.")
    first = sm.render_digest(data, "x").splitlines()[0]
    assert first == f"Blocked: 2 blocking findings remain. {sm.CONTINUE_SENTENCE}"


def test_a_dead_end_block_names_the_way_out_instead_of_a_restart(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    reason = "Publish refused: the plugin's checks changed"
    ctx.store.save_state({**ctx.store.load_state(), "done": {
        "status": "blocked", "reason": reason, "phase": "Publish", "continuable": False}})
    data, md = sm.compose_summary(ctx, outcome="blocked", reason=reason)
    assert data["continuable"] is False
    assert md.split("\n\n")[2] == sm.DEAD_END_SENTENCE
    assert sm.CONTINUE_SENTENCE not in md
    first = sm.render_digest(data, "x").splitlines()[0]
    assert first == f"Blocked: {reason} {sm.DEAD_END_SENTENCE}"


def test_a_stopped_run_is_always_continuable(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    ctx.store.save_state({**ctx.store.load_state(), "done": {
        "status": "blocked", "reason": "r", "continuable": False}})
    data, md = sm.compose_summary(ctx, outcome="stopped", reason="r")
    assert data["continuable"] is True and sm.CONTINUE_SENTENCE in md


def test_digest_abstract_cut_sentence_is_the_full_reports(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    data["barrier"]["summary"]["abstract_corroboration"] = {
        "candidates": 266, "corroborated": 101, "corroboration_deadline": 163,
        "transport_failed": 1, "probe_error": 0}
    digest = sm.render_digest(data, "x")
    md = sm.render_markdown(data)
    sentence = sm._abstract_cut_sentence(data["barrier"]["summary"]["abstract_corroboration"])
    # PL-55: one failed probe is noise, so no credentials advice.
    assert sentence.startswith("163 entries did not fit the abstract check's time bound")
    assert "S2_API_KEY" not in sentence
    assert sentence in digest and sentence in md


def test_a_stopped_source_is_named_with_its_key(tmp_path):
    """PL-55: the advice to check a key goes with a source the check stopped
    asking, named, and with that source's key only."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    summary = data["barrier"]["summary"]
    summary["abstract_corroboration"] = {
        "candidates": 220, "corroborated": 150, "corroboration_deadline": 0,
        "transport_failed": 40, "probe_error": 0}
    summary["abstract_sources_stopped"] = ["core"]
    digest = sm.render_digest(data, "x")
    md = sm.render_markdown(data)
    sentence = sm._abstract_cut_sentence(summary["abstract_corroboration"], ["core"])
    assert sentence.startswith("The abstract check stopped asking CORE")
    assert "CORE_API_KEY" in sentence and "S2_API_KEY" not in sentence
    assert "40 entries" in sentence
    assert sentence in digest and sentence in md


def test_digest_tiers_in_plain_words(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    data["barrier"]["summary"]["tiers"] = {"EVIDENCE-EXISTENCE": 178, "EVIDENCE-FULLTEXT": 19,
                                           "EVIDENCE-ABSTRACT": 101, "EVIDENCE-NONE": 0}
    assert ("Evidence per bibliography entry: 19 full text, 101 abstract, 178 existence only."
            in sm.render_digest(data, "x"))


def test_digest_names_retracted_sentences_and_assembler_rounds(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    data["final_round"] = {"round": 2, "left": [{"finding": "f", "reason": "r"}],
                           "retracted_not_stated": ["Smith (2020) shows X."]}
    data["fix_rounds"] = [{"round": 1, "waived": [{"finding": "x", "reason": "y"}],
                           "bib_edits": ["e1", "e2"]}]
    digest = sm.render_digest(data, "x")
    assert "1 sentence cites a retracted or withdrawn work without stating it (see Checks)." in digest
    assert ("The assembler waived 1 lint finding, edited the bibliography 2 times, "
            "left 1 finding with a reason (see Fix rounds).") in digest


def test_digest_names_each_unidentified_and_overridden_work(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    digest = sm.render_digest(data, "x")
    for w in data["named_works"]["not_identified"]:
        assert f"{w['work']}: the named work could not be identified" in digest
    for o in data["named_works"]["overrides"]:
        assert f"{o['work']}: admitted by a tier override" in digest
    assert data["named_works"]["not_identified"] and data["named_works"]["overrides"]


def test_digest_names_unchecked_sections_and_unresearched_domains_alone(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    data["counts"].update(sections=8, sections_source_checked=7, domains=8, domains_accepted=6,
                          domains_researched=6)
    digest = sm.render_digest(data, "x")
    assert "1 section not source-checked (see Sections)." in digest
    assert "2 domains without accepted research (see Agents)." in digest


def test_digest_without_a_barrier_record_says_so_when_not_ready(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, _md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    data["barrier"] = None
    assert "The evidence barrier has not run." in sm.render_digest(data, "x")


def test_digest_names_probe_failures_without_a_time_cut(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    data["barrier"]["summary"]["abstract_corroboration"] = {
        "candidates": 10, "corroborated": 5, "corroboration_deadline": 0,
        "transport_failed": 5, "probe_error": 0}
    assert ("The abstract check had 5 transport failures and 0 probe errors "
            "(see Evidence barrier).") in sm.render_digest(data, "x")


def test_digest_cut_and_narrowed_wording(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    for sec in data["sections"]:
        sec["unsupported_cut"], sec["narrowed"] = [], []
    data["sections"][0]["narrowed"] = ["a", "b", "c"]
    digest = sm.render_digest(data, "x")
    assert "Writers narrowed 3 claims (see Sections)." in digest and "cut 0" not in digest


def test_a_failed_agent_shows_its_last_rejection_reason(tmp_path):
    """PL-64: the journal's unit_rejected reason is the cause, so the summary
    shows it verbatim instead of "cause unknown"."""
    ctx = make_ctx(tmp_path)
    write_json(ctx, f"{PIPE}/outline.json", {"sections": [{"n": 4, "heading": "H", "bib_files": []}]})
    ctx.store.save_state({"attempts": {"write-4": 2}, "issued": {"write-4": 2}})
    ctx.store.journal("unit_rejected", unit="write-4", attempt="write-4-1", reason="first reason")
    ctx.store.journal("unit_rejected", unit="write-4", attempt="write-4-2",
                      reason="claims_checked is 41 but support_lines has only 40 lines")
    _data, md = sm.compose_summary(ctx, outcome="blocked", reason="write-4 failed")
    assert f"write-4: {sm.AGENT_REJECTED}(attempts: 2); {sm.CONTINUE_SENTENCE}" in md
    assert "```\nclaims_checked is 41 but support_lines has only 40 lines\n```" in md
    assert "first reason" not in md
    assert sm.AGENT_FAILED not in md


def test_a_rejection_of_an_earlier_attempt_is_not_the_cause(tmp_path):
    """The last attempt failed without a rejection line (no report at all):
    an earlier attempt's reason is not this failure's cause."""
    ctx = make_ctx(tmp_path)
    write_json(ctx, f"{PIPE}/outline.json", {"sections": [{"n": 4, "heading": "H", "bib_files": []}]})
    ctx.store.save_state({"attempts": {"write-4": 2}, "issued": {"write-4": 3}})
    ctx.store.journal("unit_rejected", unit="write-4", attempt="write-4-2", reason="old reason")
    _data, md = sm.compose_summary(ctx, outcome="blocked", reason="write-4 failed")
    assert "old reason" not in md
    assert f"write-4: {sm.AGENT_FAILED} (attempts: 2)." in md



def test_a_probe_error_stop_is_not_called_a_time_bound():
    """Kimi round 2: three plumbing exceptions stop the pass; the summary says
    so instead of blaming the time bound."""
    s = sm._abstract_cut_sentence({"corroboration_deadline": 5, "probe_error": 3})
    assert "plumbing failed 3 times" in s and "time bound" not in s


def _kept_conflicts(ctx):
    """Merge's works for domain 1: two CrossRef conflicts (the annotator
    dropped one, so only the other is in the bib), a conflict reached only
    through an alias (its pick is the second member), and a matched work one
    of whose Verify records is a conflict (the pick's outcome decides)."""
    def w(key, members, outcome, pick=None, raw=None, detail=None):
        x = work(key, members, outcome=outcome)
        x["raw"] = raw or {"s2": "x"}
        x["detail"] = detail
        if pick:
            x["pick"] = {"domain": 1, "local": pick}
        return x
    write_json(ctx, f"{RES}/works.json", {"version": 1, "merge_version": 1, "works": [
        w("chen2026supportinga", [(1, "chen1")], "conflict",
          detail="title: s2 'Supporting or Replacing' vs crossref 'AI-based cognitive "
                 "offloading'; first author: s2 Chen vs crossref Jiang"),
        w("deng2024trust", [(1, "deng1")], "conflict", raw={"s2": "y"}, detail="first author"),
        w("park2025alias", [(1, "park1"), (1, "park1b")], "conflict", pick="park1b",
          raw={"openalex": "p"}, detail="title: openalex vs crossref"),
        w("smith2019deep", [(1, "smith1"), (1, "smith1b")], "matched", detail="identity agrees")]})
    write_json(ctx, f"{RES}/verified-1.json", {"version": 1, "domain": 1, "drops": [], "records": [
        {"key": "chen1", "outcome": "conflict", "pointers": []},
        {"key": "deng1", "outcome": "conflict", "pointers": []},
        {"key": "park1", "outcome": "matched", "pointers": []},
        {"key": "park1b", "outcome": "conflict", "pointers": []},
        {"key": "smith1", "outcome": "matched", "pointers": []},
        {"key": "smith1b", "outcome": "conflict", "pointers": []}]})
    write_json(ctx, f"{RES}/annotations-1.json", {"version": 2, "domain": 1, "works": [
        {"key": k, "decision": "keep" if k != "deng1" else "drop", "reason": "r"}
        for k in ("chen1", "deng1", "park1", "park1b", "smith1", "smith1b")]})
    ctx.store.write_record("bib-1", inputs={}, outputs={}, result={
        "step_status": "ok", "entries": 3, "drops": [],
        "final_keys": {"chen1": "chen2026supportinga", "park1": "park2025alias",
                       "smith1": "smith2019deep"},
        "aliases": {"park1b": "park2025alias", "smith1b": "smith2019deep"}})


def test_works_not_confirmed_by_crossref_are_listed_and_counted(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    _kept_conflicts(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["domains"][0]["not_confirmed"] == [
        {"key": "chen2026supportinga", "source": "s2",
         "detail": "title: s2 'Supporting or Replacing' vs crossref 'AI-based cognitive "
                   "offloading'; first author: s2 Chen vs crossref Jiang"},
        {"key": "park2025alias", "source": "openalex", "detail": "title: openalex vs crossref"}]
    assert data["domains"][1]["not_confirmed"] == []
    assert data["counts"]["not_confirmed"] == 2
    assert "## Not confirmed by CrossRef" in md
    section = md.split("## Not confirmed by CrossRef", 1)[1].split("\n## ", 1)[0]
    assert "chen2026supportinga (s2): title: s2 'Supporting or Replacing'" in section
    assert "deng2024trust" not in section and "smith2019deep" not in section
    digest = sm.render_digest(data, "run-summary.md")
    assert "2 kept works not confirmed by CrossRef (see Not confirmed by CrossRef)." in digest


def test_a_conflict_record_that_is_not_the_pick_is_not_listed(tmp_path):
    """smith1b's own Verify record is a conflict, but the work's outcome (the
    pick's) is matched: the slice and the bib show the pick's."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    _kept_conflicts(ctx)
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert "smith2019deep" not in [x["key"] for x in data["domains"][0]["not_confirmed"]]


def test_a_conflict_pick_reached_through_an_alias_is_listed(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    _kept_conflicts(ctx)
    bib = ctx.store.read_record("bib-1")["result"]
    bib["final_keys"].pop("park1")      # only the alias leads to the work
    ctx.store.write_record("bib-1", inputs={}, outputs={}, result=bib)
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    keys = [x["key"] for x in data["domains"][0]["not_confirmed"]]
    assert keys.count("park2025alias") == 1


def test_without_a_bib_record_the_works_the_domain_kept_are_checked(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    _kept_conflicts(ctx)
    ctx.store.drop_record("bib-1")
    data, _md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    assert [x["key"] for x in data["domains"][0]["not_confirmed"]] == [
        "chen2026supportinga", "park2025alias"]     # deng1 was dropped by the annotator


def test_no_kept_conflict_no_section(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["counts"]["not_confirmed"] == 0
    assert "Not confirmed by CrossRef" not in md
    assert "not confirmed by CrossRef" not in sm.render_digest(data, "run-summary.md")


# --------------------------------------------- describe: today's content ids


def test_not_described_recomputes_the_content_id(tmp_path):
    """Merge's ``content_id`` goes stale when the describe contract changes;
    the summary reads the index under the id Build would use."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    works = json.loads((ctx.workdir / RES / "works.json").read_text(encoding="utf-8"))
    for w in works["works"]:
        if w["key"] == "lange2026deference":
            w["content_id"] = "f" * 64          # Merge's id under an older contract
    write_json(ctx, f"{RES}/works.json", works)
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert [x["key"] for x in data["not_described"]["abstained"]] == ["lange2026deference"]


def test_a_describe_batch_whose_ids_were_rebatched_is_not_a_failed_agent(tmp_path):
    """describe-1 used both attempts without a record, but one of them gave a
    valid report, so its live id was rebatched: the batch blocks nothing."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    ctx.store.drop_record("describe-1")
    state = ctx.store.load_state()
    state["describe_id_attempts"] = {}
    ctx.store.save_state(state)
    data, _md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    assert "describe-1" not in [x["unit"] for x in data["agents"]["failed"]]


def test_a_describe_batch_that_blocks_an_id_is_a_failed_agent(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    ctx.store.drop_record("describe-1")     # wang's id used both attempts: it blocks
    data, _md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    assert "describe-1" in [x["unit"] for x in data["agents"]["failed"]]


def test_an_orphaned_describe_batch_is_not_a_failed_agent(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    ctx.store.drop_record("describe-1")
    state = ctx.store.load_state()
    state["describe_batches"]["1"].update(ids=[cid("wang"), "e" * 64], report_failures=2)
    state["describe_id_attempts"] = {}
    ctx.store.save_state(state)
    data, _md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    assert "describe-1" not in [x["unit"] for x in data["agents"]["failed"]]
    state["describe_batches"]["1"]["ids"] = [cid("wang")]          # not orphaned: blocks
    ctx.store.save_state(state)
    data, _md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    assert "describe-1" in [x["unit"] for x in data["agents"]["failed"]]


# ------------------------------------- a review researched per domain (0.7.2)


def _per_domain_review(ctx):
    """A review researched by the per-domain protocol and resumed after
    Deliver began: no works.json, no merge record, no research_version;
    Verify's conflict records and the bib records' final keys are there."""
    build_rich(ctx)
    (ctx.workdir / RES / "works.json").unlink()
    ctx.store.drop_record("merge")
    write_json(ctx, f"{RES}/verified-1.json", {"version": 1, "domain": 1, "drops": [
        {"pointers": [ptr(1, 3)], "outcome": "no_match", "detail": "no source found the work"}],
        "records": [
            {"key": "chen1", "outcome": "conflict", "raw": {"s2": "x"}, "pointers": [],
             "detail": "first author: s2 Chen vs crossref Jiang"},
            {"key": "deng1", "outcome": "conflict", "raw": {"s2": "y"}, "pointers": [],
             "detail": "title"},
            {"key": "smith1", "outcome": "matched", "pointers": []}]})
    bib = ctx.store.read_record("bib-1")["result"]
    bib["final_keys"] = {"chen1": "chen2026supporting", "smith1": "smith2019deep"}
    bib.pop("aliases", None)
    ctx.store.write_record("bib-1", inputs={}, outputs={}, result=bib)


def test_a_review_researched_per_domain_lists_its_crossref_conflicts(tmp_path):
    ctx = make_ctx(tmp_path)
    _per_domain_review(ctx)
    assert "research_version" not in ctx.store.load_state()
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["domains"][0]["not_confirmed"] == [
        {"key": "chen2026supporting", "source": "s2",
         "detail": "first author: s2 Chen vs crossref Jiang"}]      # deng1 is not in the bib
    assert data["research_per_domain"] is True
    assert "chen2026supporting (s2): first author" in md
    assert sm.PER_DOMAIN_NOTE in md
    assert md.count(sm.PER_DOMAIN_NOTE) == 1
    assert sm.PER_DOMAIN_NOTE in sm.render_digest(data, "run-summary.md")


def test_a_research_v2_review_without_works_json_is_not_per_domain(tmp_path):
    ctx = make_ctx(tmp_path)
    _per_domain_review(ctx)
    state = ctx.store.load_state()
    state["research_version"] = 2
    ctx.store.save_state(state)
    data, md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    assert data["research_per_domain"] is False and sm.PER_DOMAIN_NOTE not in md
    assert data["domains"][0]["not_confirmed"] == []


def test_a_review_stopped_before_the_bib_step_says_so_not_unresearched(tmp_path):
    """PL-86: every finder and annotator accepted, no bib step yet (a block
    in Describe): the digest counts the domains researched and the
    bibliographies built, not 'no research'."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    ctx.store.drop_record("bib-1")
    ctx.store.drop_record("bib-2")
    data, _md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    c = data["counts"]
    assert c["domains_accepted"] == 0 and c["domains_researched"] == c["domains"] == 2
    digest = sm.render_digest(data, "x")
    assert "Coverage: 2 of 2 domains researched, 0 bibliographies built, 0 sources;" in digest
    assert "without accepted research" not in digest
    # An annotator without an accepted record is unresearched still.
    ctx.store.drop_record("annotate-2")
    data, _md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    digest = sm.render_digest(data, "x")
    assert "Coverage: 1 of 2 domains researched, 0 bibliographies built," in digest
    assert "1 domain without accepted research (see Agents)." in digest


def test_one_bibliography_built_of_two_researched_domains(tmp_path):
    """The partial state: one bib built, both domains annotated."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    ctx.store.drop_record("bib-2")
    data, _md = sm.compose_summary(ctx, outcome="blocked", reason="r")
    c = data["counts"]
    assert (c["domains_researched"], c["domains_accepted"]) == (2, 1)
    digest = sm.render_digest(data, "x")
    assert ("Coverage: 2 of 2 domains researched, 1 bibliography built, "
            f"{sm._n(c['sources'], 'source')};") in digest


def test_a_string_false_is_no_quote_request(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    rec = ctx.store.read_record("overrides")
    rec["result"]["works"][0]["quote_requested"] = "false"
    ctx.store.write_record("overrides", inputs={}, outputs={}, result=rec["result"])
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert not any(o["quote_declined"] for o in data["named_works"]["overrides"])


def test_a_quote_request_for_an_override_work_is_declined_by_rule(tmp_path):
    """PL-54: not left to the front-door skill's final message."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    rec = ctx.store.read_record("overrides")
    rec["result"]["works"][0]["quote_requested"] = True
    ctx.store.write_record("overrides", inputs={}, outputs={}, result=rec["result"])
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    lange, risko = data["named_works"]["overrides"]
    assert lange["quote_declined"] is True and risko["quote_declined"] is False
    digest = sm.render_digest(data, "x")
    assert f"{lange['work']}: {sm.QUOTE_DECLINED}" in digest
    assert f"{risko['work']}: {sm.QUOTE_DECLINED}" not in digest
    assert sm.QUOTE_DECLINED in md


# --------------------------------------------------- finder effort (PL-72)


def test_summary_states_the_finder_effort_and_the_digest_only_when_not_medium(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["finder_effort"] == "medium"
    assert "Literature finders ran at effort medium." in md
    assert "finders" not in sm.render_digest(data, "x")
    ctx.store.save_state({**ctx.store.load_state(), "launch": {"finder_effort": "high"}})
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["finder_effort"] == "high"
    assert "Literature finders ran at effort high." in md
    assert "Literature finders ran at effort high (see the full report)." in sm.render_digest(data, "x")


def test_summary_finder_effort_reads_what_dispatch_used(tmp_path):
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    base = ctx.store.load_state()
    # An invalid stored value is dispatched as medium, so it reads as medium.
    ctx.store.save_state({**base, "launch": {"finder_effort": "ultra"}})
    assert sm.compose_summary(ctx, outcome="ready", reason=None)[0]["finder_effort"] == "medium"
    # The levels finders were issued at win over the last start's setting.
    ctx.store.save_state({**base, "launch": {"finder_effort": "low"},
                          "finder_efforts": ["medium", "high", "bogus"]})
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["finder_effort"] == "medium and high"
    assert "Literature finders ran at effort medium and high." in md
    assert "effort medium and high (see the full report)" in sm.render_digest(data, "x")


# ------------------------------------- annotator text left out, flag raises


def test_text_drops_and_flag_raises_are_reported_once_each(tmp_path):
    """The bib records' ``text_drops`` (a shared work's drop is in every
    keeping domain's record: listed once) and ``flag_raised`` keys reach the
    run report, the summary and the digest."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["text_drops"] == [SHARED_DROP, MEMBER_DROP, RELATION_DROP]
    assert data["flag_raised"] == ["smith2019deep", "muller2020trust"]
    assert data["counts"]["text_drops"] == 3 and data["counts"]["flag_raised"] == 2
    assert "## Annotator text left out" in md
    assert ("Domain Epistemic trust, comment on smith2019deep (it names nobody1): names a "
            "work the domain did not keep") in md
    assert ("Domain Epistemic trust, member k1 of position 'Trust as reliance': not a kept "
            "work of the domain") in md
    assert "```\nDomain Machine testimony, relation line of position 'Machine `testimony`'" in md
    assert "## Raised to High by citation count" in md
    assert "smith2019deep\nmuller2020trust" in md
    digest = sm.render_digest(data, "x")
    assert ("3 comments or position lines of the annotator left out "
            "(see Annotator text left out).") in digest
    assert "2 works raised to High by citation count (see Raised to High by citation count)." \
        in digest


def test_text_drops_and_flag_raises_show_the_delivered_key(tmp_path):
    """Where Build joined a work into another, the bib step's key is shown as
    the key the delivered bibliography holds. Slice-local keys and bracket
    texts in ``named`` are not bib keys and stay as written."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    old, new = KEY_REMAP
    rec = ctx.store.read_record("bib-1")
    result = dict(rec["result"])
    result["text_drops"] = [
        {"domain": 1, "kind": "comment", "key": old, "named": [old],
         "reason": "names the work itself"},
        {"domain": 1, "kind": "comment", "key": "smith2019deep", "named": [old],
         "reason": "the named work's first author is not in the work's text"},
        {"domain": 1, "kind": "comment", "key": old, "named": [old],
         "reason": "names a work the domain did not keep"}]
    result["flag_raised"] = [old, new]
    ctx.store.write_record("bib-1", inputs={}, outputs={}, result=result)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["text_drops"][:3] == [
        {"domain": 1, "kind": "comment", "key": new, "named": [new],
         "reason": "names the work itself"},
        {"domain": 1, "kind": "comment", "key": "smith2019deep", "named": [new],
         "reason": "the named work's first author is not in the work's text"},
        {"domain": 1, "kind": "comment", "key": new, "named": [old],
         "reason": "names a work the domain did not keep"}]
    assert data["flag_raised"][0] == new and old not in data["flag_raised"]


def test_the_summary_takes_the_drop_reasons_from_research_bib():
    import research_bib as rb
    assert rb.NAMED_ARE_BIB_KEYS == (rb.REASON_NAMES_ITSELF, rb.REASON_AUTHOR_NOT_IN_TEXT)
    source = Path(sm.__file__).read_text(encoding="utf-8")
    assert rb.REASON_NAMES_ITSELF not in source and rb.REASON_AUTHOR_NOT_IN_TEXT not in source


def test_records_without_text_drops_or_flag_raises_report_none(tmp_path):
    """A bib record of Research v2 has neither key: nothing is reported."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    for n in (1, 2):
        rec = ctx.store.read_record(f"bib-{n}")
        result = {k: v for k, v in rec["result"].items() if k not in ("text_drops", "flag_raised")}
        ctx.store.write_record(f"bib-{n}", inputs={}, outputs={}, result=result)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["text_drops"] == [] and data["flag_raised"] == []
    assert data["counts"]["text_drops"] == data["counts"]["flag_raised"] == 0
    assert "Annotator text left out" not in md and "citation count" not in md


def test_outline_works_no_bib_holds_are_reported(tmp_path):
    """The outline record's ``works_dropped`` (keys of a section's ``works``
    that no domain bib holds) reach the run report, the summary and the
    digest; an older outline record without the field reports none."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["outline_works_dropped"] == [] and data["counts"]["outline_works_dropped"] == 0
    assert "Outline works left out" not in md
    dropped = [{"n": 2, "heading": "## Section 1: Trust", "keys": ["ghost2001x", "ghost2002y"]}]
    ctx.store.write_record("outline", inputs={}, outputs={}, result={"works_dropped": dropped})
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["outline_works_dropped"] == dropped
    assert data["counts"]["outline_works_dropped"] == 2
    assert "## Outline works left out" in md
    assert "Section 2 (## Section 1: Trust): ghost2001x, ghost2002y" in md
    assert ("2 works the outline named but no domain bibliography holds were left out "
            "(see Outline works left out).") in sm.render_digest(data, "x")


def test_positions_no_section_plans_are_reported(tmp_path):
    """Each annotation position none of whose works (local keys, mapped to
    the bib's final keys; members the domain kept and the bib built, a
    member of an earlier group counted there) is in a section's ``works``
    reaches the run report, the summary and the digest. Annotations without
    ``positions`` report none, and so does a run without an accepted
    outline."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["positions_unplanned"] == [] and data["counts"]["positions_unplanned"] == 0
    assert "Positions no section plans" not in md

    def pos(name, works):
        return {"name": name, "summary": "s.", "works": works}
    for n, positions in ((1, [pos("Trust as reliance", ["smith1", "k1"]),
                              pos("Web only", ["webx"]),
                              pos("Deference", ["lange1", "smith1"])]),
                         (2, [pos("Machine testimony", ["muller2", "wang2"]),
                              pos("Epistemic deference", ["lange2"])])):
        path = ctx.workdir / RES / f"annotations-{n}.json"
        ann = json.loads(path.read_text(encoding="utf-8"))
        ann["positions"] = positions
        write_json(ctx, f"{RES}/annotations-{n}.json", ann)
    write_json(ctx, f"{PIPE}/outline.json", {"sections": [
        {"n": 1, "heading": "Introduction", "bib_files": [],
         "works": ["smith2019deep", "ghost2001x", "lange1"]},
        {"n": 2, "heading": "Trust in machines", "bib_files": [],
         "works": ["lange2026epistemic"]}]})
    ctx.store.write_record("outline", inputs={}, outputs={}, result={"works_dropped": [
        {"n": 1, "heading": "Introduction", "keys": ["ghost2001x"]}]})
    data, md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["positions_unplanned"] == [
        {"domain": 1, "position": "Deference", "works": 1},
        {"domain": 2, "position": "Machine testimony", "works": 2}]
    assert data["counts"]["positions_unplanned"] == 2
    assert "## Positions no section plans" in md
    assert "Domain 1 (Epistemic trust): Deference, 1 work" in md
    assert "Domain 2 (Machine testimony): Machine testimony, 2 works" in md
    assert ("2 positions no section plans a work of (see Positions no section plans)."
            in sm.render_digest(data, "x"))

    ctx.store.drop_record("outline")
    data, md = sm.compose_summary(ctx, outcome="blocked", reason="stopped early")
    assert data["positions_unplanned"] == []
    assert "Positions no section plans" not in md


def test_a_position_is_planned_by_the_outline_markdown_and_a_same_work_partner(tmp_path):
    """A section plans what the views give its writer by name: its works
    and the citekeys in its part of the outline Markdown. A member counts
    as planned when a same_work_group partner is planned, and an alias
    member counts by its final key."""
    ctx = make_ctx(tmp_path)
    build_rich(ctx)

    def pos(name, works):
        return {"name": name, "summary": "s.", "works": works}
    path = ctx.workdir / RES / "annotations-1.json"
    ann = json.loads(path.read_text(encoding="utf-8"))
    for w in ann["works"]:
        if w["key"] == "smith1b":
            w.update({"decision": "keep", "reason": "on topic"})
    ann["positions"] = [pos("Alias group", ["smith1b"]), pos("Deference", ["lange1"])]
    write_json(ctx, f"{RES}/annotations-1.json", ann)
    path = ctx.workdir / RES / "annotations-2.json"
    ann = json.loads(path.read_text(encoding="utf-8"))
    ann["positions"] = [pos("Machine testimony", ["muller2"]), pos("Failed", ["wang2"]),
                        pos("Epistemic", ["lange2"])]
    write_json(ctx, f"{RES}/annotations-2.json", ann)
    sm.locate(ctx, "literature-domain-2.bib").write_text(
        "@article{lange2026epistemic, title={E}, year={2026},\n"
        "  same_work_group = {lange2026deference, lange2026epistemic}}\n", encoding="utf-8")
    write(ctx, "synthesis-outline.md",
          "# Outline\n\n## Introduction\n\nWe start from muller2020trust.\n\n"
          "## Trust in machines\n\nNotes.\n\n## Notes for Synthesis Writer\n\nwang2022failed\n")
    write_json(ctx, f"{PIPE}/outline.json", {"sections": [
        {"n": 1, "heading": "## Introduction", "bib_files": [], "works": []},
        {"n": 2, "heading": "## Trust in machines", "bib_files": [],
         "works": ["lange2026deference"]}]})
    data, _md = sm.compose_summary(ctx, outcome="ready", reason=None)
    assert data["positions_unplanned"] == [
        {"domain": 1, "position": "Alias group", "works": 1},
        {"domain": 2, "position": "Failed", "works": 1}]
