"""Tests for the Deliver steps of pipeline_steps.py (R4, R5, R12): split,
clean-up and render, the deliver-intent record and ``relocated``. Every
wrapped command is an injected runner; the split runner does what
split_delivery.py does to the files (backup first, the track record last,
"already split" on its own output), so relocation and recovery are tested
against real file movements."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "skills" / "literature-review" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROOT / "hooks"))
import pipeline_steps as st  # noqa: E402
import pipeline_store as ps  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "pipeline"
NAME = "topic"
REVIEW = f"literature-review-{NAME}.md"
MERGED = f"literature-{NAME}.bib"
BACKUP = f"intermediate_files/literature-{NAME}-merged.bib"

MERGED_BIB = """@article{smith2019deep,
  author = {Smith, Ann},
  title = {Deep Things},
  year = {2019},
  note = {CORE ARGUMENT: deep.},
  keywords = {EVIDENCE-ABSTRACT},
}
"""
TRACK_BIB = """@article{smith2019deep,
  author = {Smith, Ann},
  title = {Deep Things},
  year = {2019},
  keywords = {EVIDENCE-ABSTRACT},
}
"""


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def tree(root: Path, skip=("intermediate_files/pipeline",)) -> list[str]:
    """Every file and directory under root, as posix paths (dirs end in /)."""
    out = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if any(rel == s or rel.startswith(s + "/") for s in skip):
            continue
        out.append(rel + "/" if p.is_dir() else rel)
    return out


@pytest.fixture
def ws(tmp_path):
    """A workspace with a review folder just before Deliver, plus the strays
    today's step 8 handles at the workspace root."""
    ws = tmp_path / "ws"
    w = ws / "reviews" / NAME
    (w / "intermediate_files" / "json").mkdir(parents=True)
    (w / "intermediate_files" / "fulltext").mkdir(parents=True)
    files = {
        REVIEW: "# Review\n\nSmith (2019) argues.\n\n## References\n\nSmith, Ann. 2019.\n",
        MERGED: MERGED_BIB,
        "literature-domain-1.bib": MERGED_BIB,
        "literature-domain-2.bib": "@misc{x, title={X}, year={2000}}\n",
        "tier-overrides.md": "",
        "lit-review-plan.md": "# Plan\n",
        "task-progress.md": "# Progress\n",
        "synthesis-outline.md": "# Outline\n",
        "synthesis-section-1.md": "## Introduction\n",
        "synthesis-section-2.md": "## Section 1: A\n",
        "s2_domain1_results.json": "{}\n",
        "notes.txt": "loose\n",
        "scratch/x.txt": "x\n",
        ".hidden-file": "h\n",
        st.EVIDENCE_REPORT_PATH: '{"status": "complete"}\n',
        "intermediate_files/fulltext/a.txt": "full text\n",
    }
    for rel, text in files.items():
        (w / rel).parent.mkdir(parents=True, exist_ok=True)
        (w / rel).write_text(text, encoding="utf-8")
    # strays at the workspace root
    (ws / "s2_x_results.json").write_text("{}\n", encoding="utf-8")
    (ws / "literature-domain-9.bib").write_text("@misc{nine, year={1999}}\n", encoding="utf-8")
    (ws / "unrelated.json").write_text("{}\n", encoding="utf-8")
    (ws / "topic-stray").mkdir()
    (ws / "docs").mkdir()
    (ws / ".hidden").mkdir()
    (ws / "data").mkdir()
    (ws / "data" / "keep.txt").write_text("k\n", encoding="utf-8")
    (ws / ".phillit").write_text("", encoding="utf-8")
    return ws


@pytest.fixture
def w(ws):
    return ws / "reviews" / NAME


class Runner:
    """An injected Ctx.run / Ctx.run_tool. ``split-*`` behaves like
    split_delivery.py unless a canned answer is set; ``render-pdf-*``
    writes the PDF; everything is logged and its streams saved."""

    def __init__(self, workdir: Path):
        self.workdir = workdir
        self.calls: list[tuple[str, list[str]]] = []
        self.split_answer = None      # (rc, out) to return instead of splitting
        self.pdf_answer = (0, fx("build_pdf_ok.out.txt"))
        self.docx_rc = 0
        self.effect = None            # callable(step, argv) run first

    def _save(self, step, out, err):
        steps = self.workdir / ps.PIPELINE_DIR / "steps"
        steps.mkdir(parents=True, exist_ok=True)
        (steps / f"{step}.out").write_text(out, encoding="utf-8")
        (steps / f"{step}.err").write_text(err, encoding="utf-8")

    def __call__(self, step, argv):
        argv = [str(a) for a in argv]
        self.calls.append((step, argv))
        if self.effect:
            self.effect(step, argv)
        if step.startswith("split-"):
            rc, out = self.split_answer or self._split(argv)
        elif step.startswith("render-pdf-"):
            rc, out = self.pdf_answer
            if rc == 0:
                Path(argv[2]).write_bytes(b"%PDF-1.7 fake\n")
        elif step.startswith("render-docx-"):
            rc, out = self.docx_rc, ""
            if rc == 0:
                Path(argv[argv.index("--output") + 1]).write_bytes(b"PK fake docx")
        else:
            raise AssertionError(f"unexpected step {step}")
        self._save(step, out, "")
        return rc, out, ""

    def _split(self, argv):
        assert argv[0].endswith("split_delivery.py")
        bib = Path(argv[1])
        plan = Path(argv[argv.index("--plan") + 1])
        if not plan.is_file():
            plan = bib.parent / "intermediate_files" / plan.name
            assert plan.is_file()
        stem = bib.stem
        annotated = bib.with_name(f"{stem}-annotated.bib")
        notes = bib.with_name(f"research-notes-{NAME}.md")
        backup = bib.parent / "intermediate_files" / f"{stem}-merged.bib"
        data = bib.read_bytes()
        if b"note =" not in data and (annotated.exists() or notes.exists() or backup.exists()):
            return 2, (f"SPLIT-ERROR: {bib.name} has no notes and no research blocks, and "
                       f"{annotated.name} or {notes.name} or {backup.name} exists: it was "
                       f"already split. Restore intermediate_files/{backup.name} over it, or "
                       "re-run step 3 (dedupe), then split again\n")
        backup.write_bytes(data)
        annotated.write_text(MERGED_BIB, encoding="utf-8")
        notes.write_text("# Research notes\n", encoding="utf-8")
        bib.write_text(TRACK_BIB, encoding="utf-8")
        summary = {"written": [bib.name, annotated.name, notes.name], "errors": [],
                   "notices": [], "entries": 1, "research_blocks": 0, "domains": 0,
                   "withheld_domains": 0, "backup": backup.name}
        return 0, json.dumps(summary) + "\n"


def make_ctx(ws: Path, runner: Runner | None = None, tool: Runner | None = "same"):
    w = ws / "reviews" / NAME
    runner = runner or Runner(w)
    return st.Ctx(workdir=w, workspace=ws, name=NAME, store=ps.Store(w), scripts=SCRIPTS,
                  run=runner, run_tool=runner if tool == "same" else tool), runner


def mark_clean(ctx):
    """A clean, current check record of the folder as it is now."""
    ctx.store.write_record("check", inputs=st.check_inputs(ctx), outputs={}, result={
        "step_status": "ok", "blocking": [], "checker_digest": st.checker_digest(ctx)})
    assert st.check_is_clean_and_current(ctx)


def review_hash(w):
    return ps.sha256_file(w / REVIEW)


@pytest.fixture
def no_tools(monkeypatch):
    monkeypatch.setattr(st.shutil, "which", lambda name: None)


@pytest.fixture
def all_tools(monkeypatch):
    monkeypatch.setattr(st.shutil, "which", lambda name: f"/fake/bin/{name}")


# ------------------------------------------------------------------ relocated


class TestRelocated:
    @pytest.mark.parametrize("rel, where", [
        (REVIEW, REVIEW),
        (MERGED, BACKUP),
        ("literature-domain-1.bib", "intermediate_files/literature-domain-1.bib"),
        ("literature-domain-12.bib", "intermediate_files/literature-domain-12.bib"),
        ("tier-overrides.md", "intermediate_files/tier-overrides.md"),
        (st.EVIDENCE_REPORT_PATH, st.EVIDENCE_REPORT_PATH),
        ("intermediate_files/fulltext/a.txt", "intermediate_files/fulltext/a.txt"),
        ("intermediate_files/literature-domain-1.bib", "intermediate_files/literature-domain-1.bib"),
    ])
    def test_each_kind(self, ws, rel, where):
        ctx, _ = make_ctx(ws)
        assert st.relocated(ctx, rel) == where


# ---------------------------------------------------------------------- split


class TestSplit:
    def test_refuses_without_a_check(self, ws, w):
        ctx, run = make_ctx(ws)
        res = st.step_split(ctx)
        assert res["status"] == "blocked"
        assert run.calls == []
        assert ctx.store.read_record("deliver-intent") is None
        assert (w / MERGED).read_text(encoding="utf-8") == MERGED_BIB

    def test_refuses_a_stale_check(self, ws, w):
        ctx, run = make_ctx(ws)
        mark_clean(ctx)
        (w / REVIEW).write_text("# Review\n\nchanged.\n", encoding="utf-8")
        res = st.step_split(ctx)
        assert res["status"] == "blocked" and run.calls == []
        assert ctx.store.read_record("deliver-intent") is None

    def test_refuses_a_blocking_check(self, ws):
        ctx, run = make_ctx(ws)
        ctx.store.write_record("check", inputs=st.check_inputs(ctx), outputs={}, result={
            "step_status": "blocked", "blocking": ["x"], "checker_digest": st.checker_digest(ctx)})
        assert st.step_split(ctx)["status"] == "blocked" and run.calls == []

    def test_intent_holds_the_checked_manifest(self, ws, w):
        ctx, run = make_ctx(ws)
        mark_clean(ctx)
        checked = ctx.store.read_record("check")["inputs"]
        res = st.step_split(ctx)
        assert res["status"] == "ok"
        intent = ctx.store.read_record("deliver-intent")
        assert intent["inputs"] == checked
        assert intent["outputs"] == {}
        assert intent["result"] == {
            "review": REVIEW, "review_sha256": checked[REVIEW],
            "checker_digest": st.checker_digest(ctx),
            "check_sha256": st.check_identity(ctx.store.read_record("check"))}
        assert [c[0] for c in run.calls] == ["split-1"]
        assert run.calls[0][1] == [str(SCRIPTS / "split_delivery.py"), str(w / MERGED),
                                   "--plan", str(w / "lit-review-plan.md")]
        assert (w / MERGED).read_text(encoding="utf-8") == TRACK_BIB
        assert (w / BACKUP).read_text(encoding="utf-8") == MERGED_BIB

    def test_build_remaps_and_refusals_reach_the_split(self, ws, w):
        """The split delivers key tokens through Build's remap: the build
        record's ``key_remaps`` and the refused keys are its arguments."""
        ctx, run = make_ctx(ws)
        ctx.store.write_record("build", inputs={}, outputs={}, result={
            "step_status": "ok", "key_remaps": [["a2000old", "b2001new"]],
            "key_refused": [["literature-domain-2.bib", "c2002two", "c2002twoa"]]})
        mark_clean(ctx)
        assert st.step_split(ctx)["status"] == "ok"
        assert run.calls[0][1] == [str(SCRIPTS / "split_delivery.py"), str(w / MERGED),
                                   "--plan", str(w / "lit-review-plan.md"),
                                   "--remap", "a2000old", "b2001new", "--refused", "c2002two"]

    def test_record_and_journal(self, ws, w):
        ctx, _ = make_ctx(ws)
        mark_clean(ctx)
        st.step_split(ctx)
        rec = ctx.store.read_record("split")
        r = rec["result"]
        assert r["step_status"] == "ok" and r["blocking"] == []
        assert r["review_sha256_before"] == r["review_sha256_after"] == review_hash(w)
        assert r["intent"] == "written" and r["recovered_already_split"] is False
        assert r["split_errors"] == [] and r["split_notices"] == []
        assert set(rec["outputs"]) == {MERGED, f"literature-{NAME}-annotated.bib",
                                       f"research-notes-{NAME}.md", BACKUP}
        events = [json.loads(x) for x in (w / ps.PIPELINE_DIR / "journal.jsonl")
                  .read_text(encoding="utf-8").splitlines()]
        assert [(e["event"], e["unit"]) for e in events] == [("begin", "split"), ("end", "split")]

    def test_already_split_is_recovered_by_restoring_the_merged_copy(self, ws, w):
        ctx, run = make_ctx(ws)
        mark_clean(ctx)
        assert st.step_split(ctx)["status"] == "ok"
        # killed after the split finished, before its flag: run again
        res = st.step_split(ctx)
        assert res["status"] == "ok"
        assert [c[0] for c in run.calls] == ["split-1", "split-2", "split-3"]
        r = ctx.store.read_record("split")["result"]
        assert r["intent"] == "verified" and r["recovered_already_split"] is True
        assert (w / MERGED).read_text(encoding="utf-8") == TRACK_BIB
        assert (w / BACKUP).read_text(encoding="utf-8") == MERGED_BIB
        assert r["split_errors"] == []   # the recovered refusal is not a delivery error
        assert "already split" in r["runs"][0]["reason"]

    def test_already_split_twice_blocks(self, ws, w):
        ctx, run = make_ctx(ws)
        mark_clean(ctx)
        st.step_split(ctx)
        run.split_answer = (2, fx("split_already_split.out.txt"))
        res = st.step_split(ctx)
        assert res["status"] == "blocked"
        assert len(run.calls) == 3
        assert "already split" in res["blocking"][0]

    def test_resumed_split_accepts_relocated_files(self, ws, w):
        ctx, run = make_ctx(ws)
        mark_clean(ctx)
        st.step_split(ctx)
        st.step_cleanup(ctx)
        assert not st.check_is_clean_and_current(ctx)
        res = st.step_split(ctx)
        assert res["status"] == "ok", res
        assert ctx.store.read_record("split")["result"]["intent"] == "verified"

    def test_resumed_split_blocks_when_a_relocated_domain_bib_changed(self, ws, w):
        ctx, run = make_ctx(ws)
        mark_clean(ctx)
        st.step_split(ctx)
        st.step_cleanup(ctx)
        moved = w / "intermediate_files" / "literature-domain-2.bib"
        data = moved.read_bytes()
        moved.write_bytes(data[:-2] + b"!" + data[-1:])
        n = len(run.calls)
        res = st.step_split(ctx)
        assert res["status"] == "blocked"
        assert "literature-domain-2.bib" in res["blocking"][0]
        assert len(run.calls) == n

    def test_resumed_split_reads_a_moved_file_only_at_its_new_place(self, ws, w):
        """The original path still holds the checked bytes, but the relocated
        copy, the one that is delivered, differs: blocked."""
        ctx, run = make_ctx(ws)
        mark_clean(ctx)
        st.step_split(ctx)
        st.step_cleanup(ctx)
        moved = w / "intermediate_files" / "literature-domain-2.bib"
        (w / "literature-domain-2.bib").write_bytes(moved.read_bytes())
        moved.write_bytes(moved.read_bytes() + b"% other\n")
        n = len(run.calls)
        res = st.step_split(ctx)
        assert res["status"] == "blocked"
        assert "literature-domain-2.bib" in res["blocking"][0]
        assert len(run.calls) == n

    def test_resumed_split_blocks_when_the_merged_copy_changed(self, ws, w):
        ctx, run = make_ctx(ws)
        mark_clean(ctx)
        st.step_split(ctx)
        (w / BACKUP).write_text(MERGED_BIB + "\n", encoding="utf-8")
        n = len(run.calls)
        res = st.step_split(ctx)
        assert res["status"] == "blocked" and len(run.calls) == n

    def test_a_clean_current_check_rewrites_an_old_intent(self, ws, w):
        # an intent from an earlier attempt that never split; the review was
        # then fixed and checked clean again: the new check is the one bound
        ctx, run = make_ctx(ws)
        mark_clean(ctx)
        run.split_answer = (1, fx("split_plan_missing.out.txt"))
        assert st.step_split(ctx)["status"] == "blocked"
        (w / REVIEW).write_text("# Review\n\nfixed.\n", encoding="utf-8")
        mark_clean(ctx)
        run.split_answer = None
        res = st.step_split(ctx)
        assert res["status"] == "ok"
        intent = ctx.store.read_record("deliver-intent")
        assert intent["result"]["review_sha256"] == review_hash(w)
        assert ctx.store.read_record("split")["result"]["intent"] == "written"

    def test_exit_1_blocks_and_keeps_the_line(self, ws, w):
        ctx, run = make_ctx(ws)
        mark_clean(ctx)
        run.split_answer = (1, fx("split_plan_missing.out.txt"))
        res = st.step_split(ctx)
        assert res["status"] == "blocked"
        line = fx("split_plan_missing.out.txt").strip()
        assert res["blocking"] == [line]
        assert ctx.store.read_record("split")["result"]["split_errors"] == [line]

    def test_withheld_file_does_not_block_and_lines_are_verbatim(self, ws, w):
        ctx, run = make_ctx(ws)
        mark_clean(ctx)
        out = fx("split_withheld.out.txt")
        run.split_answer = (2, out)
        res = st.step_split(ctx)
        assert res["status"] == "ok" and res["blocking"] == []
        rows = out.splitlines()
        r = ctx.store.read_record("split")["result"]
        assert r["split_errors"] == [rows[0]] and r["split_notices"] == [rows[1]]
        assert res["lines"]["split_error"] == [rows[0]]
        assert res["lines"]["split_notice"] == [rows[1]]

    def test_notice_is_kept_verbatim(self, ws):
        ctx, run = make_ctx(ws)
        mark_clean(ctx)
        out = fx("split_notice.out.txt")
        run.split_answer = (0, out)
        res = st.step_split(ctx)
        assert res["status"] == "ok"
        assert res["lines"]["split_notice"] == [out.splitlines()[0]]

    def test_unknown_output_is_a_crash(self, ws):
        ctx, run = make_ctx(ws)
        mark_clean(ctx)
        run.split_answer = (0, "garbage\n")
        assert st.step_split(ctx)["status"] == "crashed"

    def test_review_changed_during_split_blocks(self, ws, w):
        ctx, run = make_ctx(ws)
        mark_clean(ctx)
        run.effect = lambda step, argv: (w / REVIEW).write_text("x\n", encoding="utf-8")
        res = st.step_split(ctx)
        assert res["status"] == "blocked"
        assert "review" in res["blocking"][0]


# -------------------------------------------------------------------- cleanup


EXPECTED_W = [
    ".hidden-file",
    "intermediate_files/",
    "intermediate_files/fulltext/",
    "intermediate_files/fulltext/a.txt",
    "intermediate_files/json/",
    "intermediate_files/json/evidence_report.json",
    "intermediate_files/json/s2_domain1_results.json",
    "intermediate_files/json/s2_x_results.json",
    "intermediate_files/lit-review-plan.md",
    "intermediate_files/literature-domain-1.bib",
    "intermediate_files/literature-domain-2.bib",
    "intermediate_files/literature-domain-9.bib",
    f"intermediate_files/literature-{NAME}-merged.bib",
    "intermediate_files/notes.txt",
    "intermediate_files/scratch/",
    "intermediate_files/scratch/x.txt",
    "intermediate_files/synthesis-outline.md",
    "intermediate_files/synthesis-section-1.md",
    "intermediate_files/synthesis-section-2.md",
    "intermediate_files/task-progress.md",
    "intermediate_files/tier-overrides.md",
    f"literature-{NAME}-annotated.bib",
    MERGED,
    REVIEW,
    f"research-notes-{NAME}.md",
]
EXPECTED_W.sort()
EXPECTED_WS_TOP = [".hidden/", ".phillit", "data/", "docs/", "reviews/", "unrelated.json"]


def ws_top(ws):
    return sorted(p.name + ("/" if p.is_dir() else "") for p in ws.iterdir())


def split_then(ws):
    ctx, run = make_ctx(ws)
    mark_clean(ctx)
    assert st.step_split(ctx)["status"] == "ok"
    return ctx, run


class TestCleanup:
    def test_today_layout(self, ws, w):
        ctx, _ = split_then(ws)
        before = review_hash(w)
        res = st.step_cleanup(ctx)
        assert res["status"] == "ok"
        assert tree(w) == EXPECTED_W
        assert ws_top(ws) == EXPECTED_WS_TOP
        assert review_hash(w) == before
        r = ctx.store.read_record("cleanup")["result"]
        assert r["review_sha256_before"] == r["review_sha256_after"] == before
        assert {"from": "lit-review-plan.md", "to": "intermediate_files/lit-review-plan.md"} \
            in r["moved"]
        assert r["removed_dirs"] == ["topic-stray"]

    def test_plan_moves_first_among_the_intermediate_files(self, ws, w):
        ctx, _ = split_then(ws)
        st.step_cleanup(ctx)
        moved = [m["from"] for m in ctx.store.read_record("cleanup")["result"]["moved"]]
        order = ["lit-review-plan.md", "task-progress.md", "synthesis-outline.md",
                 "synthesis-section-1.md", "synthesis-section-2.md",
                 "literature-domain-1.bib", "literature-domain-2.bib"]
        assert [m for m in moved if m in order] == order

    def test_second_run_is_a_no_op(self, ws, w):
        ctx, _ = split_then(ws)
        st.step_cleanup(ctx)
        res = st.step_cleanup(ctx)
        assert res["status"] == "ok"
        r = ctx.store.read_record("cleanup")["result"]
        assert r["moved"] == [] and r["removed_dirs"] == []
        assert tree(w) == EXPECTED_W
        assert ws_top(ws) == EXPECTED_WS_TOP

    def test_runs_no_command(self, ws):
        ctx, run = split_then(ws)
        n = len(run.calls)
        st.step_cleanup(ctx)
        assert len(run.calls) == n

    def test_keeps_a_pdf_built_earlier(self, ws, w, all_tools):
        ctx, run = split_then(ws)
        assert st.step_render(ctx)["status"] == "ok"
        pdf = w / f"literature-review-{NAME}.pdf"
        docx = w / f"literature-review-{NAME}.docx"
        assert pdf.read_bytes().startswith(b"%PDF")
        st.step_cleanup(ctx)
        assert pdf.is_file() and docx.is_file()

    @pytest.mark.parametrize("kill_after", [0, 1, 3, 7, 10, 12])
    def test_killed_half_way_then_run_fully_gives_the_same_tree(self, ws, w, monkeypatch,
                                                                kill_after):
        ctx, _ = split_then(ws)
        real = st._move
        count = {"n": 0}

        class Killed(Exception):
            pass

        def dying(src, dst):
            if count["n"] >= kill_after:
                raise Killed
            count["n"] += 1
            return real(src, dst)

        monkeypatch.setattr(st, "_move", dying)
        with pytest.raises(Killed):
            st.step_cleanup(ctx)
        monkeypatch.setattr(st, "_move", real)
        assert st.step_cleanup(ctx)["status"] == "ok"
        assert tree(w) == EXPECTED_W
        assert ws_top(ws) == EXPECTED_WS_TOP

    def test_never_overwrites_and_never_moves_out_of_intermediate_files(self, ws, w):
        ctx, _ = split_then(ws)
        # a stray workspace bib with the name of the review's own domain bib
        (ws / "literature-domain-1.bib").write_text("@misc{stray, year={1}}\n", encoding="utf-8")
        own = (w / "literature-domain-1.bib").read_bytes()
        st.step_cleanup(ctx)
        assert (w / "intermediate_files" / "literature-domain-1.bib").read_bytes() == own
        assert (ws / "literature-domain-1.bib").is_file()   # left where it was
        r = ctx.store.read_record("cleanup")["result"]
        assert any(s["to"] == "intermediate_files/literature-domain-1.bib" for s in r["skipped"])
        assert (w / "intermediate_files" / "fulltext" / "a.txt").is_file()

    def test_symlinked_stray_at_the_workspace_root_is_left(self, ws, w):
        target = ws / "data" / "keep.txt"
        link = ws / "s2_link_results.json"
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            pytest.skip("no symlinks here")
        ctx, _ = split_then(ws)
        st.step_cleanup(ctx)
        assert link.is_symlink()
        assert not (w / "intermediate_files" / "json" / link.name).exists()


# --------------------------------------------------------------------- render


class TestRender:
    def test_no_pandoc_builds_nothing_and_does_not_block(self, ws, w, no_tools):
        ctx, run = split_then(ws)
        st.step_cleanup(ctx)
        n = len(run.calls)
        res = st.step_render(ctx)
        assert res["status"] == "ok" and res["blocking"] == []
        assert len(run.calls) == n
        rec = ctx.store.read_record("render")
        assert rec["outputs"] == {}
        assert rec["result"]["built"] == []
        assert rec["result"]["not_built"] == [
            "DOCX and PDF not built: pandoc is not installed"]
        assert rec["result"]["built_from"] == review_hash(w)

    def test_pandoc_without_lualatex_builds_docx_only(self, ws, w, monkeypatch):
        monkeypatch.setattr(st.shutil, "which",
                            lambda name: "/fake/pandoc" if name == "pandoc" else None)
        ctx, run = split_then(ws)
        st.step_cleanup(ctx)
        res = st.step_render(ctx)
        assert res["status"] == "ok"
        r = ctx.store.read_record("render")["result"]
        assert r["built"] == [f"literature-review-{NAME}.docx"]
        assert r["not_built"] == ["PDF not built: lualatex is not installed"]
        assert [c[0] for c in run.calls][-1].startswith("render-docx-")

    def test_builds_real_files_and_records_built_from(self, ws, w, all_tools):
        ctx, run = split_then(ws)
        st.step_cleanup(ctx)
        run.pdf_answer = (0, fx("build_pdf_missing_characters.out.txt"))
        before = review_hash(w)
        res = st.step_render(ctx)
        assert res["status"] == "ok"
        docx = f"literature-review-{NAME}.docx"
        pdf = f"literature-review-{NAME}.pdf"
        rec = ctx.store.read_record("render")
        assert rec["result"]["built"] == [docx, pdf]
        assert rec["result"]["built_from"] == before == review_hash(w)
        assert rec["outputs"] == {docx: ps.sha256_file(w / docx), pdf: ps.sha256_file(w / pdf)}
        assert (w / pdf).read_bytes().startswith(b"%PDF")
        warn = fx("build_pdf_missing_characters.out.txt").splitlines()[1]
        assert res["lines"]["pdf_missing_characters"] == [warn]
        assert rec["result"]["pdf_missing_characters"] == [warn]
        calls = {c[0].rsplit("-", 1)[0]: c[1] for c in run.calls}
        assert calls["render-docx"] == [
            "/fake/bin/pandoc", str(w / REVIEW), "--from", "markdown", "--to", "docx",
            "--output", str(w / docx), "--citeproc", f"--bibliography={w / MERGED}"]
        assert calls["render-pdf"] == [str(SCRIPTS / "build_pdf.py"), str(w / REVIEW),
                                       str(w / pdf)]

    def test_pandoc_goes_through_run_tool(self, ws, w, all_tools):
        runner = Runner(w)
        tool = Runner(w)
        ctx, _ = make_ctx(ws, runner, tool)
        mark_clean(ctx)
        st.step_split(ctx)
        st.step_render(ctx)
        assert [c[0].rsplit("-", 1)[0] for c in tool.calls] == ["render-docx"]
        assert [c[0].rsplit("-", 1)[0] for c in runner.calls] == ["split", "render-pdf"]

    def test_failed_builds_never_block(self, ws, w, all_tools):
        ctx, run = split_then(ws)
        run.docx_rc = 1
        run.pdf_answer = (1, fx("build_pdf_failed.out.txt"))
        res = st.step_render(ctx)
        assert res["status"] == "ok"
        r = ctx.store.read_record("render")["result"]
        assert r["built"] == []
        assert r["not_built"][0].startswith("DOCX not built: pandoc exited 1")
        assert r["not_built"][1] == ("PDF not built: "
                                     + fx("build_pdf_failed.out.txt").strip())
        assert not (w / f"literature-review-{NAME}.pdf").exists()

    def test_crashed_pdf_builder_never_blocks(self, ws, w, all_tools):
        ctx, run = split_then(ws)
        run.pdf_answer = (0, "garbage\n")
        res = st.step_render(ctx)
        assert res["status"] == "ok"
        r = ctx.store.read_record("render")["result"]
        assert r["built"] == [f"literature-review-{NAME}.docx"]
        assert r["not_built"][0].startswith("PDF not built: build_pdf.py crashed")

    def test_rerun_rebuilds_and_drops_stale_outputs(self, ws, w, all_tools):
        ctx, run = split_then(ws)
        st.step_render(ctx)
        run.pdf_answer = (1, fx("build_pdf_failed.out.txt"))
        st.step_render(ctx)
        assert not (w / f"literature-review-{NAME}.pdf").exists()
        assert ctx.store.read_record("render")["result"]["built"] == [
            f"literature-review-{NAME}.docx"]
        names = [c[0] for c in run.calls if c[0].startswith("render-pdf")]
        assert names == ["render-pdf-1", "render-pdf-2"]

    def test_refuses_without_an_intent(self, ws, all_tools):
        ctx, run = make_ctx(ws)
        res = st.step_render(ctx)
        assert res["status"] == "blocked" and run.calls == []

    def test_refuses_a_review_changed_since_the_check(self, ws, w, all_tools):
        ctx, run = split_then(ws)
        (w / REVIEW).write_text("# changed\n", encoding="utf-8")
        n = len(run.calls)
        res = st.step_render(ctx)
        assert res["status"] == "blocked" and len(run.calls) == n

    def test_review_changed_during_render_blocks(self, ws, w, all_tools):
        ctx, run = split_then(ws)
        run.effect = lambda step, argv: (w / REVIEW).write_text("x\n", encoding="utf-8")
        assert st.step_render(ctx)["status"] == "blocked"

    def test_missing_run_tool_raises(self, ws, w, all_tools):
        runner = Runner(w)
        ctx = st.Ctx(workdir=w, workspace=ws, name=NAME, store=ps.Store(w), scripts=SCRIPTS,
                     run=runner)
        mark_clean(ctx)
        st.step_split(ctx)
        with pytest.raises(RuntimeError):
            st.step_render(ctx)


# ------------------------------------------------------------ whole Deliver


def test_review_markdown_is_byte_identical_through_all_three(ws, w, all_tools):
    ctx, _ = make_ctx(ws)
    mark_clean(ctx)
    data = (w / REVIEW).read_bytes()
    for step in (st.step_split, st.step_cleanup, st.step_render):
        assert step(ctx)["status"] == "ok"
        assert (w / REVIEW).read_bytes() == data
    intent = ctx.store.read_record("deliver-intent")
    for rel, digest in intent["inputs"].items():
        assert ps.sha256_file(w / st.relocated(ctx, rel)) == digest, rel


def test_make_ctx_runners(tmp_path):
    w = tmp_path / "ws" / "reviews" / NAME
    w.mkdir(parents=True)
    ctx = st.make_ctx(w, tmp_path / "ws", NAME)
    rc, out, _ = ctx.run_tool("tool-1", [sys.executable, "-c", "print('hi')"])
    assert rc == 0 and out.strip() == "hi"
    assert (w / ps.PIPELINE_DIR / "steps" / "tool-1.out").read_text(encoding="utf-8") == out
    rc, out, _ = ctx.run("py-1", ["-c", "import os; print(os.getcwd())"])
    assert Path(out.strip()).resolve() == (tmp_path / "ws").resolve()
    with pytest.raises(ValueError):
        ctx.run_tool("Bad Name", ["x"])


def test_real_split_and_cleanup(ws, w):
    """split_delivery.py itself, then the clean-up: the backup holds the
    checked bytes, so the intent verifies at relocated paths."""
    real = st.make_ctx(w, ws, NAME)
    mark_clean(real)
    res = st.step_split(real)
    assert res["status"] == "ok", res
    assert (w / BACKUP).read_bytes() == MERGED_BIB.encode("utf-8")
    assert st.step_cleanup(real)["status"] == "ok"
    res = st.step_split(real)         # resumed: already split, recovered
    assert res["status"] == "ok", res
    assert real.store.read_record("split")["result"]["recovered_already_split"] is True
