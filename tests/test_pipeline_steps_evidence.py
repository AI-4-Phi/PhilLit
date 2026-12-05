"""Tests for the evidence steps of pipeline_steps.py: gap texts, the barrier,
the tier overrides, and the deterministic named-work matcher."""

import json
import os
import shutil
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "skills" / "literature-review" / "scripts"
HOOKS = ROOT / "hooks"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HOOKS))
import bib_comments  # noqa: E402
import bib_identity  # noqa: E402
import check_evidence  # noqa: E402
import generate_bibliography  # noqa: E402
import pipeline_steps as st  # noqa: E402
import pipeline_store as ps  # noqa: E402
import stamp_evidence  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "pipeline"
OVR = FIX / "overrides"


def _fixture(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


# --------------------------------------------------------------------- helpers


class FakeRun:
    """An injected Ctx.run: answers from a table and may touch files."""

    def __init__(self, answers, effects=None):
        self.answers = answers          # step -> (rc, out, err)
        self.effects = effects or {}    # step -> callable()
        self.calls = []

    def __call__(self, step, argv):
        self.calls.append((step, list(argv)))
        if step in self.effects:
            self.effects[step]()
        return self.answers[step]


@pytest.fixture
def workdir(tmp_path):
    w = tmp_path / "ws" / "reviews" / "topic"
    w.mkdir(parents=True)
    return w


def _ctx(workdir, run):
    return st.Ctx(workdir=workdir, workspace=workdir.parent.parent, name="topic",
                  store=ps.Store(workdir), scripts=SCRIPTS, run=run)


def _copy_bibs(workdir, src=OVR):
    for bib in sorted(src.glob("literature-domain-*.bib")):
        shutil.copyfile(bib, workdir / bib.name)


def _journal(workdir):
    path = workdir / ps.PIPELINE_DIR / "journal.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _entries():
    out = []
    for bib in sorted(OVR.glob("literature-domain-*.bib")):
        out.extend(st.read_bib_entries(bib))
    return out


def _named(title="", author="", year="", doi=None, description=None):
    return {"title": title, "author": author, "year": year, "doi": doi,
            "description": description}


def _write_request(workdir, named_works):
    path = workdir / "intermediate_files" / "pipeline" / "request.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"topic": "t", "target_length": None,
                                "named_works": named_works, "anchors": []}),
                    encoding="utf-8")


# ------------------------------------------------------------- shared aliases


def test_aliases_are_the_shared_objects():
    assert st.clean_bibtex_str is generate_bibliography.clean_bibtex_str
    assert st.title_key is bib_identity.title_key
    assert st.first_author_surname is bib_identity.first_author_surname
    assert st.same_work_year is bib_identity.same_work_year
    assert st.normalize_doi is bib_identity.normalize_doi
    assert st.is_verbatim_block is bib_comments.is_verbatim_block
    assert st.parse_entry_fields is stamp_evidence.parse_entry_fields
    assert st.TIER_RANK is stamp_evidence.TIER_RANK


# ------------------------------------------------------------------- make_ctx


def test_make_ctx_run_saves_both_streams_and_passes_cwd_and_env(tmp_path, monkeypatch):
    workspace = tmp_path / "ws"
    workdir = workspace / "reviews" / "r"
    workdir.mkdir(parents=True)
    script = tmp_path / "probe.py"
    script.write_text(textwrap.dedent("""\
        import os, sys
        print(os.getcwd())
        print(os.environ.get("PIPELINE_STEPS_PROBE", "unset"))
        print("to stderr \\u00e9", file=sys.stderr)
        sys.exit(3)
        """), encoding="utf-8")
    monkeypatch.setenv("PIPELINE_STEPS_PROBE", "passed-through")
    ctx = st.make_ctx(workdir, workspace, "r")
    assert ctx.scripts == SCRIPTS
    assert ctx.store.workdir == workdir
    rc, out, err = ctx.run("probe", [str(script)])
    assert rc == 3
    lines = out.splitlines()
    assert Path(lines[0]).resolve() == workspace.resolve()
    assert lines[1] == "passed-through"
    assert err.strip() == "to stderr é"
    steps = workdir / ps.PIPELINE_DIR / "steps"
    assert (steps / "probe.out").read_bytes().decode("utf-8") == out
    assert (steps / "probe.err").read_bytes().decode("utf-8") == err


def test_make_ctx_run_rejects_a_step_name_that_is_a_path(tmp_path):
    ctx = st.make_ctx(tmp_path, tmp_path, "r")
    with pytest.raises(ValueError):
        ctx.run("../escape", [])


# ----------------------------------------------------------------------- gaps


def test_gaps_ok_records_counts_and_suggestions(workdir):
    _copy_bibs(workdir)
    report = workdir / "intermediate_files" / "json" / "fulltext_acquisition.json"

    def write_report():
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({"entries": [
            {"domain": 1, "key": "risko2016cognitive", "surname": "Risko", "year": "2016",
             "title": "Cognitive Offloading", "suggestions": [
                 {"url": "https://example.org/a.pdf", "host": "example.org", "title": "A"}]},
            {"domain": 2, "key": "x", "surname": "X", "year": "2000", "title": "T",
             "suggestions": []},
        ]}), encoding="utf-8")
        (workdir / "intermediate_files" / "fulltext").mkdir(parents=True, exist_ok=True)
        (workdir / "intermediate_files" / "fulltext" / "risko-2016.pdf").write_bytes(b"%PDF")

    run = FakeRun({"gaps": (0, _fixture("gaps_done_with_errors.out.txt"), "")},
                  {"gaps": write_report})
    res = st.step_gaps(_ctx(workdir, run), 3)
    assert res["status"] == "ok" and res["blocking"] == []
    assert run.calls == [("gaps", [str(SCRIPTS / "acquire_fulltext.py"), str(workdir),
                                   "--gaps", "--domains", "3"])]
    assert res["lines"]["error"] == ["1/marchal2026architecting: OSError: disk full"]
    rec = ps.Store(workdir).read_record("gaps")
    assert rec["result"]["counts"] == {"acquired": 4, "not_found": 5}
    assert rec["result"]["suggested"] == 3
    assert [s["key"] for s in rec["result"]["suggestions"]] == ["risko2016cognitive"]
    assert set(rec["inputs"]) == {f"literature-domain-{i}.bib" for i in (1, 2, 3)}
    assert "intermediate_files/json/fulltext_acquisition.json" in rec["outputs"]
    assert "intermediate_files/fulltext/risko-2016.pdf" in rec["outputs"]
    assert ps.Store(workdir).is_current("gaps")
    events = [(e["event"], e["unit"]) for e in _journal(workdir)]
    assert events == [("begin", "gaps"), ("end", "gaps")]


@pytest.mark.parametrize("fixture, hard", [("gaps_crash.out.txt", False),
                                           ("gaps_hard_limit.out.txt", True)])
def test_crashed_gap_pass_does_not_block(workdir, fixture, hard):
    out = _fixture(fixture)
    run = FakeRun({"gaps": (1, out, "warning: something\n")})
    res = st.step_gaps(_ctx(workdir, run), 2)
    assert res["status"] == "ok" and res["blocking"] == []
    assert res["lines"]["crash"] == [out.strip() + "\nwarning: something"]
    rec = ps.Store(workdir).read_record("gaps")
    assert rec["result"]["status"] == "crashed"
    assert rec["result"]["stdout"] == out
    assert rec["result"]["stderr"] == "warning: something\n"
    assert rec["result"]["hard_limit"] is hard
    assert rec["result"]["step_status"] == "ok"


@pytest.mark.parametrize("entries", [5, "x", {"a": 1}, None])
def test_an_odd_gap_report_still_writes_an_ok_record(workdir, entries):
    """The gap pass never blocks: a report whose entries are not a list is
    read as no suggestion, and the ok record is written."""
    report = workdir / "intermediate_files" / "json" / "fulltext_acquisition.json"

    def write_report():
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({"entries": entries}), encoding="utf-8")

    run = FakeRun({"gaps": (0, _fixture("gaps_done_with_errors.out.txt"), "")},
                  {"gaps": write_report})
    res = st.step_gaps(_ctx(workdir, run), 1)
    assert res["status"] == "ok"
    rec = ps.Store(workdir).read_record("gaps")
    assert rec["result"]["step_status"] == "ok" and rec["result"]["suggestions"] == []


def test_gap_pass_with_non_json_output_is_reported_verbatim(workdir):
    out = _fixture("gaps_not_json.out.txt")
    run = FakeRun({"gaps": (0, out, "")})
    res = st.step_gaps(_ctx(workdir, run), 1)
    assert res["status"] == "ok"
    assert res["lines"]["crash"] == [out.strip()]


# -------------------------------------------------------------------- barrier


def test_barrier_nonzero_blocks_with_the_error_line_verbatim(workdir):
    out = _fixture("barrier_failed.out.txt")
    run = FakeRun({"barrier": (1, out, "")})
    res = st.step_barrier(_ctx(workdir, run), 2)
    assert res["status"] == "blocked"
    assert res["blocking"] == [json.loads(out)["error"]]
    assert run.calls == [("barrier", [str(SCRIPTS / "evidence_barrier.py"), str(workdir),
                                      "--domains", "2"])]
    rec = ps.Store(workdir).read_record("barrier")
    assert rec["result"]["step_status"] == "blocked"
    assert [(e["event"], e["unit"]) for e in _journal(workdir)] == [
        ("begin", "barrier"), ("end", "barrier")]


def test_barrier_traceback_blocks_with_a_reason(workdir):
    run = FakeRun({"barrier": (1, "", _fixture("barrier_traceback.err.txt"))})
    res = st.step_barrier(_ctx(workdir, run), 1)
    assert res["status"] == "blocked"
    assert len(res["blocking"]) == 1 and res["blocking"][0]


def test_barrier_exit_zero_with_unknown_output_is_a_crash_that_blocks(workdir):
    run = FakeRun({"barrier": (0, _fixture("barrier_unknown_status.out.txt"), "")})
    res = st.step_barrier(_ctx(workdir, run), 1)
    assert res["status"] == "crashed"
    assert res["blocking"]


def test_barrier_degraded_passes_with_degraded_by(workdir):
    _copy_bibs(workdir)
    bib = workdir / "literature-domain-1.bib"
    before = ps.sha256_file(bib)
    out = _fixture("barrier_degraded.out.txt")
    report = workdir / "intermediate_files" / "json" / "evidence_report.json"

    def stamp():
        bib.write_text(bib.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({
            "status": "degraded",
            "venue_vetting": {"status": "error", "error": "RuntimeError('x')"},
            "status_notice": {"status": "partial", "reason": "2 entries not checked"},
            "fulltext": {"status": "complete", "rejected": {}, "deadline": [],
                         "unbound_records": [{"slug": "s", "title": "T", "surname": "S",
                                              "year": "2001", "doi": None}]},
        }), encoding="utf-8")

    run = FakeRun({"barrier": (0, out, "")}, {"barrier": stamp})
    res = st.step_barrier(_ctx(workdir, run), 3)
    assert res["status"] == "ok" and res["blocking"] == []
    assert res["lines"]["degraded_by"] == json.loads(out)["degraded_by"]
    rec = ps.Store(workdir).read_record("barrier")
    assert rec["result"]["degraded_by"] == json.loads(out)["degraded_by"]
    # The bibs the barrier rewrote are outputs hashed AFTER it ran, never inputs.
    assert rec["outputs"]["literature-domain-1.bib"] == ps.sha256_file(bib) != before
    assert not any(k.endswith(".bib") for k in rec["inputs"])
    assert "intermediate_files/json/evidence_report.json" in rec["outputs"]
    assert ps.Store(workdir).is_current("barrier")
    extract = rec["result"]["report_extract"]
    assert extract["venue_vetting"] == {"status": "error", "reason": None,
                                        "error": "RuntimeError('x')"}
    assert extract["status_notice"] == {"status": "partial", "reason": "2 entries not checked"}
    assert extract["fulltext"]["unbound_records"][0]["title"] == "T"


def test_barrier_complete_without_report_file_still_passes(workdir):
    run = FakeRun({"barrier": (0, _fixture("barrier_complete.out.txt"), "")})
    res = st.step_barrier(_ctx(workdir, run), 1)
    assert res["status"] == "ok"
    rec = ps.Store(workdir).read_record("barrier")
    assert rec["result"]["report_extract"] == {}


def test_ids_file_changed_after_barrier_reruns_it(workdir):
    """PL-70: works.json and every source-ids sidecar are barrier inputs,
    and the pipeline's barrier fact runs the barrier again when either
    changes after it ran (a domain bib change alone was the old trigger)."""
    import pipeline as pl
    _copy_bibs(workdir)
    j = workdir / "intermediate_files" / "json"
    j.mkdir(parents=True, exist_ok=True)
    side = j / "source_ids-domain-1.json"
    side.write_text('{"version": 1, "entries": {}}\n', encoding="utf-8")
    works = workdir / "intermediate_files" / "research" / "works.json"
    works.parent.mkdir(parents=True, exist_ok=True)
    works.write_text('{"version": 1, "works": []}\n', encoding="utf-8")
    run = FakeRun({"barrier": (0, _fixture("barrier_complete.out.txt"), "")})
    ctx = _ctx(workdir, run)
    assert st.step_barrier(ctx, 1)["status"] == "ok"
    rec = ps.Store(workdir).read_record("barrier")
    for rel in ("intermediate_files/json/source_ids-domain-1.json",
                "intermediate_files/research/works.json"):
        assert rel in rec["inputs"]
    assert pl._barrier_fact(ctx, rec, (1,)) == ("ok", None)
    side.write_text('{"version": 1, "entries": {"k": {"source": "s2", "id": "x"}}}\n',
                    encoding="utf-8")
    assert pl._barrier_fact(ctx, rec, (1,)) == ("none", None)
    side.write_text('{"version": 1, "entries": {}}\n', encoding="utf-8")
    assert pl._barrier_fact(ctx, rec, (1,)) == ("ok", None)
    works.write_text('{"version": 1, "works": [{"key": "k"}]}\n', encoding="utf-8")
    assert pl._barrier_fact(ctx, rec, (1,)) == ("none", None)


def test_a_barrier_record_from_before_the_id_route_is_not_run_again_for_it(workdir):
    """A record that never bound the id files (a review mid-flight at the
    upgrade) stays current: no surprise rerun of a finished barrier."""
    import pipeline as pl
    _copy_bibs(workdir)
    run = FakeRun({"barrier": (0, _fixture("barrier_complete.out.txt"), "")})
    ctx = _ctx(workdir, run)
    assert st.step_barrier(ctx, 1)["status"] == "ok"
    rec = ps.Store(workdir).read_record("barrier")
    rec["inputs"] = {k: v for k, v in rec["inputs"].items()
                     if "source_ids" not in k and "works.json" not in k}
    assert pl._barrier_fact(ctx, rec, (1,)) == ("ok", None)
    side = workdir / "intermediate_files" / "json" / "source_ids-domain-1.json"
    side.parent.mkdir(parents=True, exist_ok=True)
    side.write_text('{"version": 1, "entries": {}}\n', encoding="utf-8")
    assert pl._barrier_fact(ctx, rec, (1,)) == ("ok", None)


# ------------------------------------------------------------ match_named_work


def test_exact_title_ignoring_case_and_punctuation():
    m = st.match_named_work(_named(title="COGNITIVE  offloading.", author="Nobody",
                                   year="1900"), _entries())
    assert m["status"] == "matched"
    assert m["keys"] == ["risko2016cognitive"]
    assert m["tier"] == "EVIDENCE-EXISTENCE"
    assert m["matched_by"] == "title"


def test_author_and_year():
    m = st.match_named_work(_named(title="A Different Title", author="Risko", year="2016"),
                            _entries())
    assert (m["status"], m["keys"], m["matched_by"]) == (
        "matched", ["risko2016cognitive"], "author_year")


@pytest.mark.parametrize("author", ["Evan F. Risko", "Risko, Evan"])
def test_author_given_as_a_full_name(author):
    m = st.match_named_work(_named(title="x", author=author, year="2016"), _entries())
    assert m["keys"] == ["risko2016cognitive"]


def test_partial_title_is_no_match():
    m = st.match_named_work(_named(title="Cognitive", author="Nobody", year="1900"),
                            _entries())
    assert m == {"keys": [], "tier": None, "status": "none", "matched_by": None}


def test_two_works_with_the_same_author_and_year_are_ambiguous():
    m = st.match_named_work(_named(title="x", author="Lewis", year="1986"), _entries())
    assert m["status"] == "ambiguous"
    assert m["keys"] == []


def test_one_work_under_two_citekeys_with_one_doi():
    m = st.match_named_work(_named(
        title="Extended mind and cognitive enhancement: moral aspects of cognitive artifacts",
        author="Heersmink", year="2017"), _entries())
    assert m["status"] == "matched"
    assert m["keys"] == ["heersmink2017extended", "heersmink2017moral"]
    assert m["tier"] == "EVIDENCE-EXISTENCE"


def test_one_citekey_in_two_domain_files_is_one_work():
    m = st.match_named_work(_named(title="Technology, Autonomy and Manipulation"), _entries())
    assert (m["status"], m["keys"], m["tier"]) == (
        "matched", ["susser2019technology"], "EVIDENCE-ABSTRACT")


def test_same_work_group_takes_the_highest_tier_member():
    m = st.match_named_work(_named(title="Freedom and Resentment"), _entries())
    assert m["keys"] == ["strawson1962freedom", "strawson2008freedom"]
    assert m["tier"] == "EVIDENCE-CONTEXT"
    m = st.match_named_work(_named(title="x", author="Frankfurt", year="1988"), _entries())
    assert m["keys"] == ["frankfurt1971freedom", "frankfurt1988freedom"]
    assert m["tier"] == "EVIDENCE-EXISTENCE"


def test_latex_escapes_are_decoded_before_comparing():
    m = st.match_named_work(_named(
        title="Über formal unentscheidbare Sätze der Principia Mathematica und verwandter "
              "Systeme I"), _entries())
    assert m["keys"] == ["godel1931formal"]
    m = st.match_named_work(_named(title="x", author="Gödel", year="1931"), _entries())
    assert m["keys"] == ["godel1931formal"]


def test_empty_named_fields_match_nothing():
    m = st.match_named_work(_named(), _entries())
    assert m["status"] == "none"


def test_entry_without_tier_token_has_no_tier():
    m = st.match_named_work(_named(title="x", author="Stankovic", year="2025"), _entries())
    assert (m["status"], m["tier"]) == ("matched", None)


def test_doi_of_the_request_is_not_a_criterion():
    m = st.match_named_work(_named(title="x", author="Nobody", year="1900",
                                   doi="10.1016/j.tics.2016.07.002"), _entries())
    assert m["status"] == "none"


def test_override_lines():
    named = _named(title="x", author="Frankfurt", year="1971",
                   description='the "hierarchical"\nview of the will')
    work = st.match_named_work(named, _entries())
    line = st.override_line(work, named)
    assert line == ("Tier override (user request): frankfurt1971freedom, frankfurt1988freedom "
                    "(EVIDENCE-EXISTENCE); user's description: \"the 'hierarchical' "
                    "view of the will\"")
    named = _named(title="x", author="Stankovic", year="2025", description="  ")
    work = st.match_named_work(named, _entries())
    assert st.override_line(work, named) == (
        "Tier override (user request): stankovic2025comment (no tier)")
    assert check_evidence.parse_override_keys(line) == {"frankfurt1971freedom",
                                                        "frankfurt1988freedom"}


def test_strong_tier_writes_no_line():
    named = _named(title="Cognitive Offloading")
    assert st.override_line(st.match_named_work(named, _entries()), named) is not None
    named = _named(title="Freedom and Resentment")
    assert st.override_line(st.match_named_work(named, _entries()), named) is None


def test_read_bib_entries_skips_comment_blocks():
    keys = [e["key"] for e in st.read_bib_entries(OVR / "literature-domain-1.bib")]
    assert "comment" not in keys and keys[0] == "carter2020intellectual"
    assert all(e["bib"] == "literature-domain-1.bib" for e in
               st.read_bib_entries(OVR / "literature-domain-1.bib"))


# ------------------------------------------------------------------ overrides


def test_overrides_without_request_file_writes_an_empty_file(workdir):
    _copy_bibs(workdir)
    (workdir / "tier-overrides.md").write_text("Tier override (user request): old (x)\n",
                                               encoding="utf-8")
    res = st.step_overrides(_ctx(workdir, FakeRun({})))
    assert res["status"] == "ok" and res["blocking"] == []
    assert (workdir / "tier-overrides.md").read_bytes() == b""
    rec = ps.Store(workdir).read_record("overrides")
    assert rec["result"]["works"] == []
    assert rec["outputs"] == {"tier-overrides.md": ps.sha256_file(workdir / "tier-overrides.md")}
    assert "intermediate_files/pipeline/request.json" in rec["inputs"]
    assert [(e["event"], e["unit"]) for e in _journal(workdir)] == [
        ("begin", "overrides"), ("end", "overrides")]


def test_overrides_equal_the_frozen_file_of_the_past_run(workdir):
    # The past run (cognitive-autonomy-ai, 2026-11-19) named no works; its
    # tier-overrides.md is empty. No past run with a non-empty file exists.
    _copy_bibs(workdir, OVR / "past-run")
    _write_request(workdir, [])
    st.step_overrides(_ctx(workdir, FakeRun({})))
    assert (workdir / "tier-overrides.md").read_bytes() == \
        (OVR / "past-run" / "tier-overrides.md").read_bytes()


def test_overrides_write_one_line_per_work_below_the_bar(workdir):
    _copy_bibs(workdir)
    _write_request(workdir, [
        _named(title="Cognitive Offloading", author="Risko", year="2016",
               description='on "offloading"'),
        _named(title="Freedom and Resentment", author="Strawson", year="1962"),
        _named(title="x", author="Lewis", year="1986"),
        _named(title="Nothing Like This", author="Nobody", year="1900"),
    ])
    res = st.step_overrides(_ctx(workdir, FakeRun({})))
    assert res["status"] == "ok"
    expected = ("Tier override (user request): risko2016cognitive (EVIDENCE-EXISTENCE); "
                "user's description: \"on 'offloading'\"\n")
    assert (workdir / "tier-overrides.md").read_bytes() == expected.encode("utf-8")
    works = ps.Store(workdir).read_record("overrides")["result"]["works"]
    assert [(w["status"], w["line_written"], w["below_abstract"]) for w in works] == [
        ("matched", True, True), ("matched", False, False),
        ("ambiguous", False, False), ("none", False, False)]
    assert works[0]["keys"] == ["risko2016cognitive"]
    assert works[1]["tier"] == "EVIDENCE-CONTEXT"
    assert res["lines"]["override"] == [expected.rstrip("\n")]
    assert len(res["lines"]["not_identified"]) == 2
    assert len(res["lines"]["below_abstract"]) == 1
    rec = ps.Store(workdir).read_record("overrides")
    assert set(rec["inputs"]) == {"intermediate_files/pipeline/request.json",
                                  "literature-domain-1.bib", "literature-domain-2.bib",
                                  "literature-domain-3.bib"}
    assert ps.Store(workdir).is_current("overrides")


def test_overrides_with_unreadable_request_notes_it_and_writes_empty(workdir):
    path = workdir / "intermediate_files" / "pipeline" / "request.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    res = st.step_overrides(_ctx(workdir, FakeRun({})))
    assert res["status"] == "ok"
    assert res["lines"]["error"]
    assert (workdir / "tier-overrides.md").read_bytes() == b""


def test_an_unresolved_named_work_is_matched_on_the_requests_words():
    """main matched every named work against the bibs, resolved
    or not. An unresolved one carries the request's title or author+year."""
    entries = [{"key": "williams1976moral", "fields": {
        "title": "Moral Luck", "author": "Williams, Bernard", "year": "1976",
        "keywords": "luck, High, EVIDENCE-EXISTENCE"}}]
    by_title = st.match_named_work({"title": "Moral luck", "author": None, "year": None,
                                    "resolved": False}, entries)
    assert by_title["status"] == "matched" and by_title["keys"] == ["williams1976moral"]
    by_ay = st.match_named_work({"title": None, "author": "Williams", "year": "1976",
                                 "resolved": False}, entries)
    assert by_ay["status"] == "matched" and by_ay["matched_by"] == "author_year"
    assert st.override_line(by_title, {"description": None}).endswith("(EVIDENCE-EXISTENCE)")


def test_overrides_carry_the_quote_request(workdir):
    """PL-54: the summary states the decline by rule, from this flag."""
    _copy_bibs(workdir)
    named = _named(title="Cognitive Offloading", author="Risko", year="2016")
    named["quote_requested"] = True
    _write_request(workdir, [named, _named(title="Freedom and Resentment",
                                           author="Strawson", year="1962")])
    st.step_overrides(_ctx(workdir, FakeRun({})))
    works = ps.Store(workdir).read_record("overrides")["result"]["works"]
    assert [w["quote_requested"] for w in works] == [True, False]
