"""Tests for find_literature.py (PL-61: a standalone search for one question).
Lookups are faked with test_research_verify's Fake: no network."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "skills" / "literature-review" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).parent))

import find_literature as fl  # noqa: E402
import pipeline_briefs  # noqa: E402
from test_research_verify import Fake, _script_capture, cr, s2  # noqa: E402

R = "intermediate_files/research"
J = "intermediate_files/json"
Q = "Is moral luck compatible with blame?"


@pytest.fixture
def ws(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _init(ws, **kw):
    return fl.init(Q, workspace=ws, **kw)


# ---------------------------------------------------------------------- init


def test_init_lays_out_the_folder_and_fills_the_brief(ws):
    out = _init(ws, key_questions=["Who is to blame?"])
    d = ws / "literature-searches" / "is-moral-luck-compatible-with-blame"
    assert out["dir"] == d.resolve().as_posix()
    assert (d / J).is_dir() and (d / R / "captures-1").is_dir()
    meta = json.loads((d / "search.json").read_text(encoding="utf-8"))
    assert meta["question"] == Q and meta["attempt"].startswith("find-")
    brief = (d / "finder-brief.md").read_text(encoding="utf-8")
    assert out["brief"] == (d / "finder-brief.md").resolve().as_posix()
    assert fl.STANDALONE_NOTE in brief
    assert f"Working directory: `{d.resolve().as_posix()}`" in brief
    assert (d / R / "candidates-1.json").resolve().as_posix() in brief
    assert (d / "finder-report.json").resolve().as_posix() in brief
    assert meta["attempt"] in brief
    assert "- Who is to blame?" in brief
    assert "{" + "attempt" + "}" not in brief
    assert out["prompt"] == pipeline_briefs.dispatch_prompt("finder", out["brief"])


def test_init_refuses_an_existing_folder_and_suggests_a_name(ws):
    _init(ws, name="luck")
    with pytest.raises(fl.FindError, match="luck-2"):
        _init(ws, name="luck")


@pytest.mark.parametrize("name", ["../escape", "a/b", ".hidden", ""])
def test_init_refuses_a_name_that_leaves_the_folder(ws, name):
    with pytest.raises(fl.FindError):
        fl.init(Q, name=name or "..", workspace=ws)


# -------------------------------------------------------------------- finish


def _finder_output(d, *, attempt=None, report=None, slugs=True, cands=None):
    meta = json.loads((d / "search.json").read_text(encoding="utf-8"))
    recs = [s2("P1", "Free Will", 2001, doi="10.1/m"),
            s2("P2", "Fate", 2003),
            s2("P3", "Luck", 2005, doi="10.1/c"),
            s2("P4", "Gone", 2006)]
    (d / J / "s2_1_q1.json").write_text(json.dumps(
        {"status": "success", "source": "s2", "query": "q", "results": recs,
         "count": len(recs), "errors": []}), encoding="utf-8")
    url = "https://example.org/post"
    (d / R / "captures-1" / "web-q1.json").write_text(json.dumps(
        _script_capture(url, {"title": "A Post", "authors": ["Ann Lee"], "date": "2020"})),
        encoding="utf-8")
    cands = cands if cands is not None else [
        {"file": f"{J}/s2_1_q1.json", "record": f"P{i}", "stage": "academic",
         "why": f"reason {i}"} for i in range(1, 5)] + [
        {"stage": "web", "url": url, "capture": "web-q1.json", "why": "a blog"}]
    (d / R / "candidates-1.json").write_text(json.dumps(
        {"version": 1, "domain": 1, "candidates": cands}), encoding="utf-8")
    if slugs:
        (d / R / "slugs-1.json").write_text(json.dumps(
            {"sep_entries": ["moral-luck"], "iep_entries": []}), encoding="utf-8")
    rep = report if report is not None else {
        "attempt": attempt or meta["attempt"],
        "candidates_path": fl.candidates_path(d), "sources": len(cands),
        "source_issues": ["arXiv: partial (rate limited)"], "gaps": ["Stage 4: no chaining"],
        "listed_per_search": {f"{J}/s2_1_q1.json": 4}, "search_date": "2026-12-05",
        "search_sources": ["Semantic Scholar"]}
    (d / "finder-report.json").write_text(json.dumps(rep), encoding="utf-8")


def _fake():
    return Fake(s2={"P1": s2("P1", "Free Will", 2001, doi="10.1/m"),
                    "P2": s2("P2", "Fate", 2003),
                    "P3": s2("P3", "Luck", 2005, doi="10.1/c"),
                    "P4": s2("P4", "Gone", 2006)},
                cr_doi={"10.1/m": cr("Free Will", 2001, doi="10.1/m"),
                        "10.1/c": cr("Luck", 2005, family="Jones", doi="10.1/c")})


def test_finish_without_a_report_says_what_to_do(ws):
    d = Path(_init(ws)["dir"])
    out, code = fl.finish(d, lookups=_fake())
    assert code == 1 and "no finder report" in out["errors"][0]


def test_finish_refuses_a_malformed_or_stale_report(ws):
    d = Path(_init(ws)["dir"])
    _finder_output(d, report={"attempt": "x"})
    out, code = fl.finish(d, lookups=_fake())
    assert code == 1 and any("missing key" in e for e in out["errors"])
    _finder_output(d, attempt="find-old")
    out, code = fl.finish(d, lookups=_fake())
    assert code == 1 and any("another attempt" in e for e in out["errors"])


def test_finish_refuses_a_missing_slug_file(ws):
    d = Path(_init(ws)["dir"])
    _finder_output(d, slugs=False)
    out, code = fl.finish(d, lookups=_fake())
    assert code == 1 and any("slug file" in e for e in out["errors"])


def test_partial_then_ok_and_the_four_groups(ws):
    d = Path(_init(ws)["dir"])
    _finder_output(d)
    down = _fake()
    down.down = {"s2_record"}
    out, code = fl.finish(d, lookups=down)
    assert code == 0 and out["status"] == "partial" and out["unavailable"] == ["s2"]
    assert "run finish again" in out["message"]
    assert not (d / "literature.bib").exists()

    out, code = fl.finish(d, lookups=_fake())
    assert code == 0 and out["status"] == "ok", out
    assert out["groups"] == {"confirmed": 1, "database_only": 2, "conflict": 1, "web": 1}
    bib = (d / "literature.bib").read_text(encoding="utf-8")
    assert bib.count("@") == 5
    assert "note = {Not confirmed by CrossRef: first author" in bib
    md = (d / "results.md").read_text(encoding="utf-8")
    for heading in ("## Confirmed by CrossRef (1)", "## Database record only (2)",
                    "## CrossRef disagrees (1)", "## Web pages (1)"):
        assert heading in md
    assert "Finder's note (unverified): reason 1" in md
    assert "Found in Semantic Scholar; CrossRef had no matching record." in md
    assert "arXiv: partial (rate limited)" in md and "Stage 4: no chaining" in md
    assert "What was not checked" in md


def test_verify_drops_are_listed(ws):
    d = Path(_init(ws)["dir"])
    _finder_output(d)
    fake = _fake()
    fake.t["s2_record"]["P4"] = s2("P4", "Gone", None, authors=())   # title only: dropped
    out, code = fl.finish(d, lookups=fake)
    assert out["status"] == "ok" and out["verify_drops"] == 1
    md = (d / "results.md").read_text(encoding="utf-8")
    assert "## Dropped by verification (1)" in md
    assert "insufficient_identity" in md


def test_a_work_that_cannot_be_rendered_is_listed_not_exported(ws, monkeypatch):
    d = Path(_init(ws)["dir"])
    _finder_output(d)
    real = fl.entry_text

    def entry_text(entry_type, key, fields):
        if fields.get("title") == "Fate":
            raise ValueError("unbalanced braces in title")
        return real(entry_type, key, fields)

    monkeypatch.setattr(fl, "entry_text", entry_text)
    out, code = fl.finish(d, lookups=_fake())
    assert out["status"] == "ok" and len(out["not_exported"]) == 1
    assert out["exported"] == 4
    md = (d / "results.md").read_text(encoding="utf-8")
    assert "## Not exported (1)" in md


def test_the_cli_prints_one_json_object(ws, capsys):
    with pytest.raises(SystemExit) as exc:
        fl.main(["init", Q, "--name", "luck"])
    assert exc.value.code == 0
    out = json.loads(capsys.readouterr().out)
    assert set(out) >= {"dir", "brief", "prompt"}
    with pytest.raises(SystemExit) as exc:
        fl.main(["init", Q, "--name", "luck"])
    assert exc.value.code == 1
    assert "luck-2" in json.loads(capsys.readouterr().out)["errors"][0]


def test_merge_drops_are_listed(ws, monkeypatch):
    d = Path(_init(ws)["dir"])
    _finder_output(d)
    real = fl.research_merge.render

    def render(n, rec):
        if rec.get("fields", {}).get("title") == "Fate":
            raise fl.research_merge.Unrenderable(n, rec["key"], "cannot be rendered: test")
        return real(n, rec)

    monkeypatch.setattr(fl.research_merge, "render", render)
    out, code = fl.finish(d, lookups=_fake())
    assert out["status"] == "ok" and out["merge_drops"] == 1
    md = (d / "results.md").read_text(encoding="utf-8")
    assert "## Dropped when merging (1)" in md and "cannot be rendered: test" in md


@pytest.mark.parametrize("meta", ["[]", "null", '{"attempt": ""}'])
def test_finish_refuses_a_search_file_that_is_not_an_object_with_an_attempt(ws, meta):
    d = Path(_init(ws)["dir"])
    _finder_output(d)
    (d / "search.json").write_text(meta, encoding="utf-8")
    with pytest.raises(fl.FindError, match="search.json"):
        fl.finish(d, lookups=Fake())
