"""Tests for the Build, References and Check steps of pipeline_steps.py, the
blocking rules (evaluate_blocking), findings.json and the clean-and-current
gate. Every wrapped script is replaced by an injected ``ctx.run`` fed from the
captured outputs in tests/fixtures/pipeline/."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "skills" / "literature-review" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROOT / "hooks"))
import check_evidence  # noqa: E402
import pipeline_parse as pp  # noqa: E402
import pipeline_steps as st  # noqa: E402
import pipeline_store as ps  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "pipeline"
NAME = "topic"


def fx(case: str) -> tuple[str, str]:
    out_p, err_p = FIX / f"{case}.out.txt", FIX / f"{case}.err.txt"
    assert out_p.exists() or err_p.exists(), case
    return (out_p.read_text(encoding="utf-8") if out_p.exists() else "",
            err_p.read_text(encoding="utf-8") if err_p.exists() else "")


def ans(case: str, rc: int) -> tuple[int, str, str]:
    out, err = fx(case)
    return rc, out, err


class FakeRun:
    """An injected Ctx.run that answers by step name (or by its prefix before
    the round number) and saves the raw streams as make_ctx's run does."""

    def __init__(self, workdir, answers, effects=None):
        self.workdir = workdir
        self.answers = answers
        self.effects = effects or {}
        self.calls = []

    def _lookup(self, table, step):
        if step in table:
            return table[step]
        base = step.rsplit("-", 1)[0]
        return table.get(base)

    def __call__(self, step, argv):
        self.calls.append((step, list(argv)))
        effect = self._lookup(self.effects, step)
        if effect:
            effect()
        answer = self._lookup(self.answers, step)
        assert answer is not None, f"no answer for {step}"
        rc, out, err = answer
        steps = self.workdir / ps.PIPELINE_DIR / "steps"
        steps.mkdir(parents=True, exist_ok=True)
        (steps / f"{step}.out").write_text(out, encoding="utf-8")
        (steps / f"{step}.err").write_text(err, encoding="utf-8")
        return rc, out, err


CLEAN = {
    "lint": ans("lint_clean", 0),
    "evidence": ans("check_evidence_clean", 0),
    "quotes": ans("quotes_clean", 0),
    "refs": ans("bibliography_clean", 0),
}

MERGED_BIB = """@article{smith2019deep,
  author = {Smith, Ann},
  title = {Deep Things},
  year = {2019},
  doi = {10.1000/example.1},
}

@article{other2001,
  author = {Other, Bob},
  title = {Other Things},
  year = {2001},
}
"""


@pytest.fixture
def workdir(tmp_path):
    w = tmp_path / "ws" / "reviews" / NAME
    (w / "intermediate_files" / "json").mkdir(parents=True)
    (w / "intermediate_files" / "fulltext").mkdir(parents=True)
    (w / f"literature-review-{NAME}.md").write_text("# Review\n\nText.\n", encoding="utf-8")
    (w / f"literature-{NAME}.bib").write_text(MERGED_BIB, encoding="utf-8")
    (w / "literature-domain-1.bib").write_text(MERGED_BIB, encoding="utf-8")
    (w / "literature-domain-2.bib").write_text("@misc{x, title={X}, year={2000}}\n",
                                               encoding="utf-8")
    (w / "tier-overrides.md").write_text("", encoding="utf-8")
    (w / st.EVIDENCE_REPORT_PATH).write_text('{"attestations": {}}\n', encoding="utf-8")
    (w / "intermediate_files" / "fulltext" / "a.txt").write_text("full text\n",
                                                                 encoding="utf-8")
    (w / "synthesis-section-1.md").write_text("## Introduction\n\nA.\n", encoding="utf-8")
    return w


def make_ctx(workdir, answers, effects=None):
    run = FakeRun(workdir, answers, effects)
    ctx = st.Ctx(workdir=workdir, workspace=workdir.parent.parent, name=NAME,
                 store=ps.Store(workdir), scripts=SCRIPTS, run=run)
    return ctx, run


def check(workdir, answers=None, waivers=(), reports=(), n=1):
    ctx, run = make_ctx(workdir, {**CLEAN, **(answers or {})})
    res = st.step_check(ctx, n, list(waivers), list(reports))
    return ctx, run, res


def findings(workdir):
    return json.loads((workdir / st.FINDINGS_PATH).read_text(encoding="utf-8"))


def parsed(parser, case, rc):
    return parser(*ans(case, rc))


def evaluate(**kw):
    base = dict(lint=parsed(pp.parse_lint, "lint_clean", 0),
                evidence=parsed(pp.parse_check_evidence, "check_evidence_clean", 0),
                quotes=parsed(pp.parse_quotes, "quotes_clean", 0),
                build=None, refs=None, waivers=[], assembler_reports=[])
    base.update(kw)
    return st.evaluate_blocking(**base)


# ---------------------------------------------------------------- clean set


class TestCleanCheck:
    def test_clean_set_has_no_blocking(self, workdir):
        ctx, run, res = check(workdir)
        assert res["status"] == "ok"
        assert res["blocking"] == []
        assert st.check_is_clean_and_current(ctx)

    def test_step_names_are_numbered(self, workdir):
        _ctx, run, _res = check(workdir, n=3)
        assert [c[0] for c in run.calls] == ["lint-3", "evidence-3", "quotes-3"]

    def test_commands(self, workdir):
        _ctx, run, _res = check(workdir)
        argv = {c[0]: c[1] for c in run.calls}
        review = str(workdir / f"literature-review-{NAME}.md")
        merged = str(workdir / f"literature-{NAME}.bib")
        assert argv["lint-1"] == [str(SCRIPTS / "lint_md.py"), review]
        assert argv["evidence-1"] == [str(SCRIPTS / "check_evidence.py"), review, merged,
                                      "--overrides", str(workdir / "tier-overrides.md")]
        assert argv["quotes-1"] == [str(SCRIPTS / "check_quotes.py"), review, merged,
                                    "--workdir", str(workdir), "--evidence-report",
                                    str(workdir / st.EVIDENCE_REPORT_PATH)]

    def test_record_shape(self, workdir):
        ctx, _run, _res = check(workdir)
        rec = ctx.store.read_record("check")
        assert rec["inputs"] == st.check_inputs(ctx)
        res = rec["result"]
        assert res["checker_digest"] == st.checker_digest(ctx)
        assert res["round"] == 1
        assert res["step_status"] == "ok" and res["blocking"] == []
        for key in ("lint", "evidence", "quotes"):
            assert res[key]["status"] == "ok"
        assert res["waivers_applied"] == []
        assert res["advisory"]  # the WARN and CHECK lines of the clean captures

    def test_journal(self, workdir):
        check(workdir)
        lines = (workdir / ps.PIPELINE_DIR / "journal.jsonl").read_text(encoding="utf-8")
        events = [json.loads(x) for x in lines.splitlines()]
        assert [(e["event"], e["unit"]) for e in events] == [("begin", "check"), ("end", "check")]
        assert events[-1]["status"] == "ok"


# ---------------------------------------------------------- blocking kinds


class TestBlockingKinds:
    def test_lint_markdown_error_blocks(self, workdir):
        _c, _r, res = check(workdir, {"lint": ans("lint_markdown_errors_checked", 1)})
        assert res["status"] == "blocked"
        assert any(" MD022: " in b for b in res["blocking"])
        assert any(" MD012: " in b for b in res["blocking"])

    def test_error_citation_blocks(self, workdir):
        _c, _r, res = check(workdir, {"lint": ans("lint_citation_error", 1)})
        assert res["status"] == "blocked"
        assert res["blocking"] == fx("lint_citation_error")[0].strip().splitlines()

    def test_citation_check_skipped_blocks(self, workdir):
        _c, _r, res = check(workdir, {"lint": ans("lint_skipped_no_references", 0)})
        assert res["status"] == "crashed"
        assert "citation-check: no ## References section; skipped" in res["blocking"]
        f = findings(workdir)
        assert any(x["source"] == "citation" and x["finding"].startswith("citation-check:")
                   for x in f["blocking"])

    def test_markdown_errors_kept_when_citation_check_skipped(self, workdir):
        _c, _r, res = check(workdir, {"lint": ans("lint_markdown_errors", 1)})
        assert any("skipped" in b for b in res["blocking"])
        assert sum(" MD022: " in b for b in res["blocking"]) == 3

    @pytest.mark.parametrize("case", ["quotes_fail", "quotes_fix_page", "quotes_licence_lost"])
    def test_quotes_fail_or_fix_blocks(self, workdir, case):
        rc = 0 if case == "quotes_fix_page" else 1
        _c, _r, res = check(workdir, {"quotes": ans(case, rc)})
        assert res["status"] == "blocked"
        expect = [ln for ln in fx(case)[0].splitlines() if ln.startswith(("FAIL ", "FIX "))]
        assert expect and all(e in res["blocking"] for e in expect)
        assert not any(b.startswith("WARN ") for b in res["blocking"])

    @pytest.mark.parametrize("which,answer,script", [
        ("lint", (3, "", "boom"), "lint_md.py"),
        ("evidence", ans("check_evidence_no_summary", 0), "check_evidence.py"),
        ("quotes", ans("quotes_crash", 2), "check_quotes.py"),
    ])
    def test_each_checker_crash_blocks_and_is_named(self, workdir, which, answer, script):
        ctx, _r, res = check(workdir, {which: answer})
        assert res["status"] == "crashed"
        named = [b for b in res["blocking"] if b.startswith(f"{script} crashed: ")]
        assert len(named) == 1
        assert all(not b.startswith(f"{s} crashed")
                   for b in res["blocking"]
                   for s in {"lint_md.py", "check_evidence.py", "check_quotes.py"} - {script})
        assert not st.check_is_clean_and_current(ctx)
        assert findings(workdir)["blocking"][0]["source"] == "checker"

    def test_refs_crash_blocks(self):
        refs = parsed(pp.parse_bibliography, "bibliography_suffix_missing", 0)
        blocking, _adv = evaluate(refs=refs)
        assert any(b.startswith("generate_bibliography.py crashed") for b in blocking)

    def test_heading_error_from_build_blocks(self):
        build = {"step_status": "ok", "heading_errors": ["normalize_headings.py crashed: x"],
                 "year_conflicts": []}
        blocking, _adv = evaluate(build=build)
        assert blocking == ["normalize_headings.py crashed: x"]

    def test_build_crash_blocks(self):
        build = {"step_status": "crashed", "blocking": ["dedupe_bib.py crashed: y"]}
        blocking, _adv = evaluate(build=build)
        assert blocking == ["dedupe_bib.py crashed: y"]


class TestNeverBlocking:
    def test_check_warn_collision_letter_samework_fulltextlost(self, workdir):
        refs = parsed(pp.parse_bibliography, "bibliography_collisions", 0)
        assert refs["status"] == "needs_fix"   # the parser calls a collision needs_fix
        build = {"step_status": "ok", "heading_errors": [], "year_conflicts": [],
                 "fulltext_lost": fx("dedupe_fulltext_lost")[0].splitlines()[:1]}
        blocking, advisory = evaluate(
            lint=parsed(pp.parse_lint, "lint_warnings_only", 0),
            evidence=parsed(pp.parse_check_evidence, "check_evidence_override", 0),
            quotes=parsed(pp.parse_quotes, "quotes_clean", 0), refs=refs, build=build)
        assert blocking == []
        joined = "\n".join(advisory)
        for marker in ("[COLLISION]", "[LETTER]", "[SAME-WORK]", "[FULLTEXT-LOST]",
                       "CHECK ", "WARN prose-quality", "WARN uncited"):
            assert marker in joined, marker

    def test_refs_collision_record_does_not_block_check(self, workdir):
        ctx, run = make_ctx(workdir, {**CLEAN, "refs": ans("bibliography_collisions", 0)})
        r = st.step_refs(ctx, 1)
        assert r["status"] == "ok"
        res = st.step_check(ctx, 1, [], [])
        assert res["status"] == "ok"
        assert any("[COLLISION] ambiguous" in a for a in
                   ctx.store.read_record("check")["result"]["advisory"])


# ------------------------------------------------------------------- waivers


MD_LINE = fx("lint_markdown_errors_checked")[0].splitlines()[0]
CITE_LINE = fx("lint_citation_error")[0].strip()


class TestWaivers:
    def test_waiver_accepted_for_md_error(self):
        lint = parsed(pp.parse_lint, "lint_markdown_errors_checked", 1)
        blocking, _ = evaluate(lint=lint, waivers=[{"finding": MD_LINE, "reason": "false positive"}])
        assert MD_LINE not in blocking
        assert len(blocking) == 1 and " MD012: " in blocking[0]

    def test_waiver_applied_is_recorded(self, workdir):
        lines = fx("lint_markdown_errors_checked")[0].splitlines()
        md = [ln for ln in lines if " MD0" in ln]
        ctx, _r, res = check(workdir, {"lint": ans("lint_markdown_errors_checked", 1)},
                             waivers=[{"finding": x, "reason": "References formatting"} for x in md])
        assert res["status"] == "ok"
        assert [w["finding"] for w in ctx.store.read_record("check")["result"]["waivers_applied"]] == md
        assert st.check_is_clean_and_current(ctx)

    def test_waiver_rejected_for_error_citation(self):
        lint = parsed(pp.parse_lint, "lint_citation_error", 1)
        blocking, _ = evaluate(lint=lint, waivers=[{"finding": CITE_LINE, "reason": "fine"}])
        assert blocking == [CITE_LINE]

    def test_waiver_rejected_for_non_matching_text(self):
        lint = parsed(pp.parse_lint, "lint_markdown_errors_checked", 1)
        blocking, _ = evaluate(lint=lint, waivers=[{"finding": MD_LINE.replace("Expected: 1",
                                                                               "Expected: 2"),
                                                    "reason": "x"}])
        assert MD_LINE in blocking

    def test_waiver_survives_a_line_shift_and_a_renamed_file(self):
        """A later edit shifts the line, and a revision renames the
        review; the waiver matches on the rule and its message."""
        lint = parsed(pp.parse_lint, "lint_markdown_errors_checked", 1)
        old = MD_LINE.replace(":3:1:", ":17:1:").replace(MD_LINE.split(":", 1)[0], "/old/review.md")
        blocking, _adv, applied = st._findings(
            lint=lint, evidence=parsed(pp.parse_check_evidence, "check_evidence_clean", 0),
            quotes=parsed(pp.parse_quotes, "quotes_clean", 0), build=None, refs=None,
            waivers=[{"finding": old, "reason": "References formatting"}], assembler_reports=[])
        assert MD_LINE not in [f["finding"] for f in blocking]
        assert applied == [{"finding": MD_LINE, "reason": "References formatting"}]

    def test_the_same_line_waived_in_two_rounds_is_one_waiver(self):
        lint = parsed(pp.parse_lint, "lint_markdown_errors_checked", 1)
        twin = MD_LINE.replace(":3:1:", ":40:1:")
        lint["lines"]["markdown_error"] = [MD_LINE, twin]
        w = {"finding": MD_LINE, "reason": "x"}
        blocking, _ = evaluate(lint=lint, waivers=[w, dict(w)])
        assert twin in blocking

    def test_one_waiver_covers_one_line(self):
        """A second identical problem is not waived by the first one's waiver."""
        lint = parsed(pp.parse_lint, "lint_markdown_errors_checked", 1)
        twin = MD_LINE.replace(":3:1:", ":40:1:")
        lint["lines"]["markdown_error"] = [MD_LINE, twin]
        blocking, _ = evaluate(lint=lint, waivers=[{"finding": MD_LINE, "reason": "x"}])
        assert MD_LINE not in blocking and twin in blocking

    def test_waiver_needs_a_reason(self):
        lint = parsed(pp.parse_lint, "lint_markdown_errors_checked", 1)
        blocking, _ = evaluate(lint=lint, waivers=[{"finding": MD_LINE, "reason": "  "}])
        assert MD_LINE in blocking

    def test_waivable_regex(self):
        assert st.WAIVABLE_LINT_RE.match(MD_LINE)
        assert not st.WAIVABLE_LINT_RE.match(CITE_LINE)
        assert not st.WAIVABLE_LINT_RE.match("x.md:1:1: MD0222: too many digits")
        assert not st.WAIVABLE_LINT_RE.match("x.md:1:1: MD02: too few digits")
        tricky = "ERROR citation: line 7: citation 'a.md:1:2: MD001: x' does not resolve (ERROR)"
        assert not st.WAIVABLE_LINT_RE.match(tricky)

    def test_citation_line_with_md_text_is_never_waived(self):
        tricky = "ERROR citation: line 7: citation 'a.md:1:2: MD001: x' does not resolve (ERROR)"
        lint = pp.parse_lint(1, tricky + "\n", "")
        blocking, _ = evaluate(lint=lint, waivers=[{"finding": tricky, "reason": "x"}])
        assert blocking == [tricky]


# --------------------------------------------------------------- year conflicts


YEAR_LINE = fx("dedupe_year_conflict")[1].splitlines()[1].strip()


def conflict(crossref_year):
    return {"finding": YEAR_LINE, "key": "smith2019deep", "years": ["2019", "2020"],
            "doi": "10.1000/example.1", "crossref_year": crossref_year}


def build_with(*conflicts):
    return {"step_status": "ok", "heading_errors": [], "year_conflicts": list(conflicts)}


class TestYearConflicts:
    """R12: a year conflict blocks until an assembler report lists it under
    fixed, or under left with a reason; CrossRef's year never decides."""

    @pytest.mark.parametrize("crossref_year", [2020, 2019, None])
    def test_blocks_without_a_report_whatever_crossref_says(self, crossref_year):
        blocking, advisory = evaluate(build=build_with(conflict(crossref_year)))
        assert blocking == [YEAR_LINE]
        assert not [a for a in advisory if "year conflict" in a]

    def test_not_cleared_by_the_merged_year_matching_crossref(self):
        # evaluate_blocking no longer takes merged years at all
        with pytest.raises(TypeError):
            evaluate(build=build_with(conflict(2020)), merged_years={"smith2019deep": "2020"})

    def test_left_without_reason_still_blocks(self):
        report = {"fixed": [], "left": [{"finding": YEAR_LINE, "reason": "  "}]}
        blocking, _ = evaluate(build=build_with(conflict(2020)), assembler_reports=[report])
        assert blocking == [YEAR_LINE]

    @pytest.mark.parametrize("crossref_year", [2020, None])
    def test_fixed_clears_and_reports_fixed(self, crossref_year):
        report = {"fixed": [YEAR_LINE], "left": []}
        blocking, advisory = evaluate(build=build_with(conflict(crossref_year)),
                                      assembler_reports=[report])
        assert blocking == []
        assert [a for a in advisory if "year conflict" in a] == [
            st.year_conflict_outcome(YEAR_LINE, "fixed")]
        assert st.year_conflict_outcome(YEAR_LINE, "fixed") == f"year conflict: {YEAR_LINE} - fixed"

    def test_left_with_reason_clears_and_reports_reason(self):
        report = {"fixed": [], "left": [{"finding": "  " + YEAR_LINE,
                                         "reason": "the prose cites the 2019 issue"}]}
        blocking, advisory = evaluate(build=build_with(conflict(2020)),
                                      assembler_reports=[{"left": [], "fixed": []}, report])
        assert blocking == []
        assert [a for a in advisory if "year conflict" in a] == [
            f"year conflict: {YEAR_LINE} - left: the prose cites the 2019 issue"]

    def test_latest_report_decides(self):
        r1 = {"fixed": [YEAR_LINE], "left": []}
        r2 = {"fixed": [], "left": [{"finding": YEAR_LINE, "reason": "kept 2019"}]}
        _, advisory = evaluate(build=build_with(conflict(2020)), assembler_reports=[r1, r2])
        assert f"year conflict: {YEAR_LINE} - left: kept 2019" in advisory
        _, advisory = evaluate(build=build_with(conflict(2020)), assembler_reports=[r2, r1])
        assert f"year conflict: {YEAR_LINE} - fixed" in advisory

    def test_findings_json_labels_the_crossref_year(self, workdir):
        ctx, _ = make_ctx(workdir, CLEAN)
        ctx.store.write_record("build", inputs={}, outputs={},
                               result=build_with(conflict(2020)))
        st.step_check(ctx, 1, [], [])
        [y] = [f for f in findings(workdir)["blocking"] if f["source"] == "year"]
        assert y["finding"] == YEAR_LINE
        assert y["crossref_year"] == 2020
        assert y["crossref_label"] == "CrossRef (may be the online-first year)"
        assert "CrossRef (may be the online-first year): 2020" in y["remedy"]
        assert "under left with your reason" in y["remedy"]


# ----------------------------------------------------------- clean and current


class TestCleanAndCurrent:
    @pytest.fixture
    def clean(self, workdir):
        ctx, _r, res = check(workdir)
        assert res["status"] == "ok" and st.check_is_clean_and_current(ctx)
        return ctx

    def test_one_review_byte(self, clean, workdir):
        p = workdir / f"literature-review-{NAME}.md"
        p.write_bytes(p.read_bytes() + b" ")
        assert not st.check_is_clean_and_current(clean)

    def test_merged_bib_changes(self, clean, workdir):
        p = workdir / f"literature-{NAME}.bib"
        p.write_text(p.read_text(encoding="utf-8").replace("2019", "2020"), encoding="utf-8")
        assert not st.check_is_clean_and_current(clean)

    def test_domain_bib_changes(self, clean, workdir):
        (workdir / "literature-domain-2.bib").write_text("@misc{y, year={1}}\n", encoding="utf-8")
        assert not st.check_is_clean_and_current(clean)

    def test_domain_bib_deleted(self, clean, workdir):
        (workdir / "literature-domain-2.bib").unlink()
        assert not st.check_is_clean_and_current(clean)

    def test_new_domain_bib(self, clean, workdir):
        (workdir / "literature-domain-extra.bib").write_text("", encoding="utf-8")
        assert not st.check_is_clean_and_current(clean)

    def test_fulltext_changes(self, clean, workdir):
        (workdir / "intermediate_files" / "fulltext" / "a.txt").write_text("other\n",
                                                                           encoding="utf-8")
        assert not st.check_is_clean_and_current(clean)

    def test_new_fulltext_file(self, clean, workdir):
        (workdir / "intermediate_files" / "fulltext" / "b.txt").write_text("new\n",
                                                                           encoding="utf-8")
        assert not st.check_is_clean_and_current(clean)

    def test_overrides_and_report_change(self, clean, workdir):
        (workdir / "tier-overrides.md").write_text("x\n", encoding="utf-8")
        assert not st.check_is_clean_and_current(clean)

    def test_checker_digest_changes(self, clean, monkeypatch):
        monkeypatch.setattr(st, "checker_digest", lambda ctx: "0" * 64)
        assert not st.check_is_clean_and_current(clean)

    def test_no_record(self, workdir):
        ctx, _ = make_ctx(workdir, CLEAN)
        assert not st.check_is_clean_and_current(ctx)

    def test_blocked_check_is_not_clean(self, workdir):
        ctx, _r, _res = check(workdir, {"lint": ans("lint_citation_error", 1)})
        assert not st.check_is_clean_and_current(ctx)

    def test_unchanged_files_stay_current(self, clean):
        assert st.check_is_clean_and_current(clean)

    def test_digest_covers_the_checker_files(self, workdir, tmp_path):
        import shutil
        fake = tmp_path / "scripts"
        fake.mkdir()
        for name in st.CHECKER_FILES:
            shutil.copyfile(SCRIPTS / name, fake / name)
        ctx = st.Ctx(workdir=workdir, workspace=workdir, name=NAME, store=ps.Store(workdir),
                     scripts=fake, run=None)
        before = st.checker_digest(ctx)
        assert before == st.checker_digest(make_ctx(workdir, CLEAN)[0])
        for name in st.CHECKER_FILES:
            p = fake / name
            original = p.read_bytes()
            p.write_bytes(original + b"\n")
            assert st.checker_digest(ctx) != before, name
            p.write_bytes(original)
        assert st.checker_digest(ctx) == before

    def test_input_changed_during_check_is_a_crash(self, workdir):
        def touch():
            p = workdir / f"literature-review-{NAME}.md"
            p.write_text(p.read_text(encoding="utf-8") + "x", encoding="utf-8")
        ctx, run = make_ctx(workdir, CLEAN, effects={"quotes": touch})
        res = st.step_check(ctx, 1, [], [])
        assert res["status"] == "crashed"
        assert not st.check_is_clean_and_current(ctx)


class TestMissingInputs:
    @pytest.mark.parametrize("rel", [f"literature-review-{NAME}.md", f"literature-{NAME}.bib",
                                     st.EVIDENCE_REPORT_PATH])
    def test_missing_required_input_crashes(self, workdir, rel):
        (workdir / rel).unlink()
        ctx, run, res = check(workdir)
        assert res["status"] == "crashed"
        assert res["blocking"] == [f"required input missing: {rel}"]
        assert run.calls == []
        assert findings(workdir)["blocking"][0]["source"] == "checker"
        assert not st.check_is_clean_and_current(ctx)

    def test_no_domain_bib_crashes(self, workdir):
        for p in workdir.glob("literature-domain-*.bib"):
            p.unlink()
        _ctx, run, res = check(workdir)
        assert res["status"] == "crashed" and run.calls == []

    def test_overrides_file_is_optional(self, workdir):
        (workdir / "tier-overrides.md").unlink()
        ctx, _r, res = check(workdir)
        assert res["status"] == "ok"
        assert ctx.store.read_record("check")["inputs"]["tier-overrides.md"] == "missing"


# ------------------------------------------------------------- raw streams


class TestRawStreams:
    def test_second_round_keeps_first_rounds_streams(self, workdir):
        ctx, run = make_ctx(workdir, {**CLEAN, "lint-1": ans("lint_citation_error", 1)})
        st.step_refs(ctx, 1)
        st.step_check(ctx, 1, [], [])
        st.step_refs(ctx, 2)
        st.step_check(ctx, 2, [], [])
        steps = workdir / ps.PIPELINE_DIR / "steps"
        assert (steps / "lint-1.out").read_text(encoding="utf-8") == fx("lint_citation_error")[0]
        assert (steps / "lint-2.out").read_text(encoding="utf-8") == ""
        for name in ("refs-1", "refs-2", "evidence-1", "evidence-2", "quotes-1", "quotes-2"):
            assert (steps / f"{name}.err").exists(), name
        rec = ctx.store.read_record("check")
        assert rec["result"]["round"] == 2 and rec["result"]["step_status"] == "ok"
        assert ctx.store.read_record("refs")["result"]["round"] == 2


# ------------------------------------------------------------- findings.json


class TestFindingsFile:
    def test_every_line_verbatim(self, workdir):
        lint_out = fx("lint_error_and_warnings")[0]
        q_out = fx("quotes_fail")[0]
        ctx, _r, res = check(workdir, {"lint": (1, lint_out, ""), "quotes": (1, q_out, ""),
                                       "evidence": ans("check_evidence_multiline", 0)})
        f = findings(workdir)
        assert f["round"] == 1
        assert f["waivable_kinds"] == "lint errors carrying a pymarkdown rule id (MDnnn)"
        blocking = [x["finding"] for x in f["blocking"]]
        advisory = [x["finding"] for x in f["advisory"]]
        assert blocking == res["blocking"]
        for line in lint_out.splitlines():
            assert line in (blocking if line.startswith("ERROR") else advisory), line
        for line in q_out.splitlines():
            if line.startswith("FAIL"):
                assert line in blocking
        ev = pp.parse_check_evidence(*ans("check_evidence_multiline", 0))
        for rec in ev["lines"]["check"]:
            assert rec in advisory
        assert all(x["remedy"] for x in f["blocking"])
        assert all(x["source"] in {"lint", "quotes", "citation", "build", "year", "checker"}
                   for x in f["blocking"])
        assert all(isinstance(x["remedy"], str) for x in f["advisory"])

    def test_remedies_carry_the_skills_constraints(self):
        assert "never delete the citation" in st._citation_remedy(
            "ERROR citation: line 1: citation 'X (1)' does not resolve to any References entry (ERROR)").lower()
        reprint = st._citation_remedy("ERROR citation: line 1: citation 'R' uses the reprint form x (ERROR)")
        assert "bib is correct as is" in reprint and "do NOT edit it" in reprint
        page = st._quote_remedy("FIX page: K 2025: msg: \"x\" [line 1]")
        assert "never cut the quotation for it" in page
        assert st._quote_remedy("WARN uncited-fulltext: k: \"x\" [line 1]") == st._R_QUOTE_UNCITED_FT
        assert st._quote_remedy("WARN uncited: \"x\" [line 1]") == st._R_QUOTE_UNCITED

    def test_remedies_are_ascii(self):
        texts = [v for k, v in vars(st).items() if k.startswith("_R_") and isinstance(v, str)]
        assert texts and all(t.isascii() for t in texts)

    def test_written_also_when_crashed(self, workdir):
        (workdir / st.EVIDENCE_REPORT_PATH).unlink()
        check(workdir)
        f = findings(workdir)
        assert f["blocking"][0]["finding"] == f"required input missing: {st.EVIDENCE_REPORT_PATH}"


# ------------------------------------------------------------------ refs


class TestRefs:
    def test_refs_record(self, workdir):
        ctx, run = make_ctx(workdir, CLEAN)
        res = st.step_refs(ctx, 4)
        assert res["status"] == "ok"
        assert run.calls == [("refs-4", [str(SCRIPTS / "generate_bibliography.py"),
                                         str(workdir / f"literature-review-{NAME}.md"),
                                         str(workdir / f"literature-{NAME}.bib")])]
        rec = ctx.store.read_record("refs")
        assert list(rec["inputs"]) == [f"literature-{NAME}.bib"]
        assert list(rec["outputs"]) == [f"literature-review-{NAME}.md"]
        assert rec["result"]["round"] == 4 and rec["result"]["status"] == "ok"

    def test_refs_refused_is_crashed(self, workdir):
        ctx, _ = make_ctx(workdir, {"refs": ans("bibliography_annotated_refused", 2)})
        res = st.step_refs(ctx, 1)
        assert res["status"] == "crashed"
        assert res["blocking"][0].startswith("generate_bibliography.py refused")


# ------------------------------------------------------------------ build


VERIFY_2020 = json.dumps({
    "status": "success", "source": "crossref", "query": {"doi": "10.1000/example.1"},
    "results": [{"verified": True, "doi": "10.1000/example.1", "title": "Deep Things",
                 "authors": [{"family": "Smith", "given": "Ann"}], "year": 2020}],
    "count": 1, "errors": []}, indent=2)

BUILD_ANSWERS = {
    "build-assemble": ans("assemble_clean", 0),
    "build-headings": ans("headings_noop", 0),
    "build-dedupe": ans("dedupe_year_conflict", 0),
    "build-verify": (0, VERIFY_2020, ""),
}

OVERRIDES = (
    "Tier override (user request): smith2020deep (EVIDENCE-EXISTENCE); user's description: \"a (b) c\"\n"
    "Tier override (user request): other2001 (no tier)\n"
    "Tier override (user request): smith2020deep, smith2019deep (EVIDENCE-NONE)\n"
)


class TestBuild:
    def test_order_and_commands(self, workdir):
        ctx, run = make_ctx(workdir, BUILD_ANSWERS)
        res = st.step_build(ctx, "A Topic")
        assert res["status"] == "ok"
        names = [c[0] for c in run.calls]
        assert names == ["build-assemble", "build-headings", "build-dedupe", "build-verify-1"]
        argv = {c[0]: c[1] for c in run.calls}
        review = str(workdir / f"literature-review-{NAME}.md")
        assert argv["build-assemble"] == [str(SCRIPTS / "assemble_review.py"), review, "--title",
                                          "A Topic", str(workdir / "synthesis-section-1.md")]
        assert argv["build-headings"] == [str(SCRIPTS / "normalize_headings.py"), review]
        assert argv["build-dedupe"] == [
            str(SCRIPTS / "dedupe_bib.py"), str(workdir / f"literature-{NAME}.bib"),
            "--evidence-report", str(workdir / st.EVIDENCE_REPORT_PATH),
            str(workdir / "literature-domain-1.bib"), str(workdir / "literature-domain-2.bib")]
        verify = ROOT / "skills" / "philosophy-research" / "scripts" / "verify_paper.py"
        assert argv["build-verify-1"] == [str(verify), "--doi", "10.1000/example.1"]

    def test_year_conflict_result(self, workdir):
        ctx, _ = make_ctx(workdir, BUILD_ANSWERS)
        st.step_build(ctx, "T")
        res = ctx.store.read_record("build")["result"]
        [c] = res["year_conflicts"]
        assert c["key"] == "smith2019deep" and c["years"] == ["2019", "2020"]
        assert c["doi"] == "10.1000/example.1" and c["crossref_year"] == 2020
        assert c["finding"] == YEAR_LINE

    def test_year_conflict_without_doi_uses_merged_bib_doi(self, workdir):
        line = ("  [DEDUPE] year conflict: 'smith2019deep' (2019, a.bib) and 'smith2019deep' "
                "(2020, b.bib) share one citation key - the survivor 'smith2019deep' keeps 2019, "
                "chosen by abstract and importance, not by year; check it")
        answers = {**BUILD_ANSWERS, "build-dedupe": (0, "  No duplicates found\n", line + "\n")}
        ctx, run = make_ctx(workdir, answers)
        st.step_build(ctx, "T")
        [c] = ctx.store.read_record("build")["result"]["year_conflicts"]
        assert c["doi"] == "10.1000/example.1" and c["crossref_year"] == 2020

    def test_year_conflict_no_doi_no_lookup(self, workdir):
        line = ("  [DEDUPE] year conflict: 'other2001' (2001, a.bib) and 'other2001' "
                "(2002, b.bib) share one citation key - the survivor 'other2001' keeps 2001, x")
        answers = {**BUILD_ANSWERS, "build-dedupe": (0, "  No duplicates found\n", line + "\n")}
        ctx, run = make_ctx(workdir, answers)
        st.step_build(ctx, "T")
        assert not any(c[0].startswith("build-verify") for c in run.calls)
        [c] = ctx.store.read_record("build")["result"]["year_conflicts"]
        assert c["crossref_year"] is None and c["doi"] is None

    def test_crossref_not_found_gives_none(self, workdir):
        answers = {**BUILD_ANSWERS, "build-verify": ans("verify_not_found", 1)}
        ctx, _ = make_ctx(workdir, answers)
        st.step_build(ctx, "T")
        [c] = ctx.store.read_record("build")["result"]["year_conflicts"]
        assert c["crossref_year"] is None

    def test_unparsable_year_conflict_fails_closed(self, workdir):
        answers = {**BUILD_ANSWERS, "build-dedupe": (
            0, "  No duplicates found\n", "  [DEDUPE] year conflict: garbled\n")}
        ctx, _ = make_ctx(workdir, answers)
        st.step_build(ctx, "T")
        [c] = ctx.store.read_record("build")["result"]["year_conflicts"]
        assert c["key"] is None and c["crossref_year"] is None
        blocking, _ = evaluate(build=ctx.store.read_record("build")["result"])
        assert blocking == ["[DEDUPE] year conflict: garbled"]

    def test_key_remap_rewrites_override_line(self, workdir):
        (workdir / "tier-overrides.md").write_text(OVERRIDES, encoding="utf-8")
        ctx, _ = make_ctx(workdir, BUILD_ANSWERS)
        st.step_build(ctx, "T")
        new = (workdir / "tier-overrides.md").read_text(encoding="utf-8").splitlines()
        old = OVERRIDES.splitlines()
        assert new[0] == ("Tier override (user request): smith2020deep, smith2019deep "
                          "(EVIDENCE-EXISTENCE); user's description: \"a (b) c\"")
        assert new[1] == old[1] and new[2] == old[2]
        assert check_evidence.parse_override_keys(new[0]) == {"smith2020deep", "smith2019deep"}
        res = ctx.store.read_record("build")["result"]
        assert res["key_remaps"] == [["smith2020deep", "smith2019deep"]]
        assert res["overrides_changed"] == [new[0]]
        assert (workdir / "tier-overrides.md").read_text(encoding="utf-8").endswith("\n")

    def test_no_remap_leaves_overrides_bytes(self, workdir):
        (workdir / "tier-overrides.md").write_text(OVERRIDES, encoding="utf-8")
        answers = {**BUILD_ANSWERS, "build-dedupe": ans("dedupe_no_duplicates", 0)}
        ctx, _ = make_ctx(workdir, answers)
        st.step_build(ctx, "T")
        assert (workdir / "tier-overrides.md").read_text(encoding="utf-8") == OVERRIDES

    def test_record_and_journal(self, workdir):
        ctx, _ = make_ctx(workdir, BUILD_ANSWERS)
        st.step_build(ctx, "T")
        rec = ctx.store.read_record("build")
        assert set(rec["inputs"]) == {"synthesis-section-1.md", "literature-domain-1.bib",
                                      "literature-domain-2.bib", st.EVIDENCE_REPORT_PATH}
        assert set(rec["outputs"]) == {f"literature-review-{NAME}.md", f"literature-{NAME}.bib",
                                       "tier-overrides.md"}
        events = [json.loads(x) for x in (workdir / ps.PIPELINE_DIR / "journal.jsonl")
                  .read_text(encoding="utf-8").splitlines()]
        assert [(e["event"], e["unit"]) for e in events] == [("begin", "build"), ("end", "build")]

    def test_assemble_crash(self, workdir):
        answers = {**BUILD_ANSWERS, "build-assemble": ans("assemble_missing_section", 1)}
        ctx, run = make_ctx(workdir, answers)
        res = st.step_build(ctx, "T")
        assert res["status"] == "crashed"
        assert res["blocking"][0].startswith("assemble_review.py crashed: ")
        assert [c[0] for c in run.calls] == ["build-assemble"]
        assert ctx.store.read_record("build")["result"]["step_status"] == "crashed"

    def test_dedupe_crash(self, workdir):
        answers = {**BUILD_ANSWERS, "build-dedupe": ans("dedupe_report_unreadable", 0)}
        ctx, _ = make_ctx(workdir, answers)
        res = st.step_build(ctx, "T")
        assert res["status"] == "crashed"
        assert res["blocking"][0].startswith("dedupe_bib.py crashed: ")

    def test_heading_failure_is_a_heading_error(self, workdir):
        answers = {**BUILD_ANSWERS, "build-headings": ans("headings_missing", 1)}
        ctx, _ = make_ctx(workdir, answers)
        res = st.step_build(ctx, "T")
        assert res["status"] == "ok"
        result = ctx.store.read_record("build")["result"]
        assert result["heading_errors"][0].startswith("normalize_headings.py crashed: ")
        blocking, _ = evaluate(build=result)
        assert result["heading_errors"][0] in blocking

    def test_fulltext_lost_and_assemble_warnings_are_advisory(self, workdir):
        answers = {**BUILD_ANSWERS, "build-dedupe": ans("dedupe_fulltext_lost", 0),
                   "build-assemble": ans("assemble_empty_section", 0)}
        ctx, _ = make_ctx(workdir, answers)
        st.step_build(ctx, "T")
        result = ctx.store.read_record("build")["result"]
        blocking, advisory = evaluate(build=result)
        assert blocking == []
        assert fx("dedupe_fulltext_lost")[0].splitlines()[0] in advisory
        assert "Empty section: synthesis-section-2.md" in advisory

    def test_build_then_check_year_flow(self, workdir):
        ctx, _ = make_ctx(workdir, {**BUILD_ANSWERS, **CLEAN})
        st.step_build(ctx, "T")
        st.step_refs(ctx, 1)
        res = st.step_check(ctx, 1, [], [])
        assert res["blocking"] == [YEAR_LINE]
        y = findings(workdir)["blocking"][0]
        assert y["source"] == "year" and "2020" in y["remedy"]
        # Setting the merged bib's year to CrossRef's does not clear it (R12) ...
        merged = workdir / f"literature-{NAME}.bib"
        merged.write_text(MERGED_BIB.replace("{2019}", "{2020}", 1), encoding="utf-8")
        res = st.step_check(ctx, 2, [], [])
        assert res["blocking"] == [YEAR_LINE]
        # ... an assembler report listing it under fixed does.
        res = st.step_check(ctx, 3, [], [{"fixed": [YEAR_LINE], "left": []}])
        assert res["status"] == "ok"
        assert st.check_is_clean_and_current(ctx)
        assert f"year conflict: {YEAR_LINE} - fixed" in res["lines"]["advisory"]


# --------------------------------------------- refused same-key merge (PL-77)

NOLLER_NEW = "noller2026extended0a1b2c"
REFUSED_BIB = f"""@article{{noller2026extended,
  author = {{Noller, Jakob}},
  title = {{Extended Judgment}},
  year = {{2026}},
}}

@article{{{NOLLER_NEW},
  author = {{Noller, Jakob}},
  title = {{Extended Virtues}},
  year = {{2026}},
}}

@article{{other2001,
  author = {{Other, Bob}},
  title = {{Other Things}},
  year = {{2001}},
}}
"""
REFUSED_LINE = (f"  [DEDUPE-KEY-REFUSED] 'noller2026extended' names two works: "
                f"'literature-domain-2.bib' kept as '{NOLLER_NEW}'")
REFUSED_FINDING = (f"key noller2026extended named two works (literature-domain-2.bib "
                   f"kept as {NOLLER_NEW}); cite one of `noller2026extended`, `{NOLLER_NEW}`")


def build_refused(remaps=()):
    return {"step_status": "ok", "heading_errors": [], "year_conflicts": [],
            "key_remaps": [list(r) for r in remaps],
            "key_refused": [["literature-domain-2.bib", "noller2026extended", NOLLER_NEW]]}


class TestRefusedKey:
    def test_build_records_the_refused_pairs(self, workdir):
        answers = {**BUILD_ANSWERS, "build-dedupe": (0, REFUSED_LINE + "\n  No duplicates found\n", "")}
        ctx, _ = make_ctx(workdir, answers)
        assert st.step_build(ctx, "T")["status"] == "ok"
        res = ctx.store.read_record("build")["result"]
        assert res["key_refused"] == [["literature-domain-2.bib", "noller2026extended", NOLLER_NEW]]

    def test_build_without_a_refusal_records_none(self, workdir):
        ctx, _ = make_ctx(workdir, BUILD_ANSWERS)
        st.step_build(ctx, "T")
        assert ctx.store.read_record("build")["result"]["key_refused"] == []

    @pytest.mark.parametrize("cited", [{"noller2026extended"}, {NOLLER_NEW}])
    def test_a_citation_of_either_key_blocks(self, cited):
        blocking, _ = evaluate(build=build_refused(), cited=cited)
        assert blocking == [REFUSED_FINDING]

    def test_no_citation_no_finding(self):
        blocking, advisory = evaluate(build=build_refused(), cited={"other2001"})
        assert blocking == [] and not [a for a in advisory if "named two works" in a]

    def test_a_citation_of_a_remapped_survivor_blocks(self):
        build = build_refused(remaps=[(NOLLER_NEW, "jakob2026virtues")])
        blocking, _ = evaluate(build=build, cited={"jakob2026virtues"})
        assert blocking == [REFUSED_FINDING]

    def test_unknown_citations_fail_closed(self):
        blocking, _ = evaluate(build=build_refused(), cited=None)
        assert blocking == [REFUSED_FINDING]

    def test_fixed_or_left_with_reason_clears_to_advisory(self):
        for report, how in (({"fixed": [REFUSED_FINDING], "left": []}, "fixed"),
                            ({"fixed": [], "left": [{"finding": REFUSED_FINDING,
                                                     "reason": "the prose means Judgment"}]},
                             "left: the prose means Judgment")):
            blocking, advisory = evaluate(build=build_refused(), cited={"noller2026extended"},
                                          assembler_reports=[report])
            assert blocking == []
            assert f"{REFUSED_FINDING} - {how}" in advisory

    def test_check_blocks_a_citation_of_a_refused_key(self, workdir):
        (workdir / f"literature-{NAME}.bib").write_text(REFUSED_BIB, encoding="utf-8")
        (workdir / f"literature-review-{NAME}.md").write_text(
            "# Review\n\nNoller (2026) argues for extended judgment.\n", encoding="utf-8")
        ctx, _ = make_ctx(workdir, CLEAN)
        ctx.store.write_record("build", inputs={}, outputs={}, result=build_refused())
        res = st.step_check(ctx, 1, [], [])
        assert res["status"] == "blocked"
        [f] = [f for f in findings(workdir)["blocking"] if f["source"] == "key"]
        assert f["finding"] == REFUSED_FINDING
        assert "under fixed" in f["remedy"] and "under left with your reason" in f["remedy"]

    def test_check_ignores_a_refused_key_the_review_does_not_cite(self, workdir):
        (workdir / f"literature-{NAME}.bib").write_text(REFUSED_BIB, encoding="utf-8")
        (workdir / f"literature-review-{NAME}.md").write_text(
            "# Review\n\nOther (2001) says other things.\n", encoding="utf-8")
        ctx, _ = make_ctx(workdir, CLEAN)
        ctx.store.write_record("build", inputs={}, outputs={}, result=build_refused())
        st.step_check(ctx, 1, [], [])
        assert not [f for f in findings(workdir)["blocking"] if f["source"] == "key"]

    def test_check_fails_closed_on_an_unreadable_bib(self, workdir):
        (workdir / f"literature-{NAME}.bib").write_text("@article{broken,\n", encoding="utf-8")
        ctx, _ = make_ctx(workdir, CLEAN)
        ctx.store.write_record("build", inputs={}, outputs={}, result=build_refused())
        st.step_check(ctx, 1, [], [])
        assert [f for f in findings(workdir)["blocking"] if f["source"] == "key"]

    def test_check_fails_closed_on_a_non_utf8_review(self, workdir):
        (workdir / f"literature-{NAME}.bib").write_text(REFUSED_BIB, encoding="utf-8")
        (workdir / f"literature-review-{NAME}.md").write_bytes(b"# Review\n\nOther \xff (2001).\n")
        assert st._cited_keys(workdir / f"literature-review-{NAME}.md",
                              workdir / f"literature-{NAME}.bib") is None
        blocking, _ = evaluate(build=build_refused(), cited=None)
        assert blocking == [REFUSED_FINDING]

    def test_a_matcher_failure_fails_closed(self, workdir, monkeypatch):
        import pipeline_summary
        (workdir / f"literature-{NAME}.bib").write_text(REFUSED_BIB, encoding="utf-8")
        def boom(*_a):
            raise RuntimeError("matcher broke")
        monkeypatch.setattr(pipeline_summary, "cited_keys", boom)
        assert st._cited_keys(workdir / f"literature-review-{NAME}.md",
                              workdir / f"literature-{NAME}.bib") is None
