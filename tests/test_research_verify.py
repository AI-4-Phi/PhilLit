"""Tests for research_verify.py (the Verify step of PL-43) and
pipeline_steps.step_verify. Every lookup is faked: no network."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "skills" / "literature-review" / "scripts"
RESEARCH = ROOT / "skills" / "philosophy-research" / "scripts"
for _p in (str(SCRIPTS), str(RESEARCH)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import fetch_web  # noqa: E402
import pipeline_steps as st  # noqa: E402
import pipeline_store as ps  # noqa: E402
import research_verify as rv  # noqa: E402
import record_lookup  # noqa: E402
from record_lookup import LookupRejected, LookupUnavailable  # noqa: E402

R = "intermediate_files/research"
J = "intermediate_files/json"


# --------------------------------------------------------------- record shapes


def s2(pid, title, year, authors=("Jane Smith",), doi=None, venue="Mind",
       abstract=None):
    return {"paperId": pid, "title": title, "year": year,
            "authors": [{"name": a, "authorId": None} for a in authors],
            "abstract": abstract, "doi": doi, "arxivId": None, "url": None,
            "venue": venue, "journal": {"name": venue} if venue else None,
            "publicationTypes": ["JournalArticle"]}


def oa(wid, title, year, authors=("Jane Smith",), doi=None, venue="Mind",
       abstract=None):
    return {"openalex_id": wid, "doi": doi, "title": title,
            "authors": [{"name": a} for a in authors], "publication_year": year,
            "abstract": abstract,
            "source": {"name": venue, "type": "journal", "publisher": None} if venue else None,
            "biblio": None}


def core(cid, title, year, authors=("Jane Smith",), doi=None, abstract=None):
    return {"core_id": cid, "doi": doi, "title": title,
            "authors": [{"name": a} for a in authors], "year": year,
            "abstract": abstract, "publisher": None, "journal": "Mind"}


def cr(title, year, family="Smith", given="Jane", doi="10.1/x", kind="article",
       container="Mind", publisher="OUP"):
    return {"verified": True, "doi": doi, "title": title,
            "authors": [{"family": family, "given": given}] if family else [],
            "editors": [], "year": year, "container_title": container,
            "series": "", "volume": "1", "issue": "2", "page": "3-4",
            "publisher": publisher, "type": "journal-article",
            "suggested_bibtex_type": kind}


class Fake:
    """Injected lookups: answers from tables; `down` names functions that
    raise LookupUnavailable."""
    search_authors: list

    def __init__(self, *, s2=None, openalex=None, core=None, cr_doi=None,
                 cr_search=None, hits=None, down=(), abstract=(None, None), skip=(),
                 reject=()):
        self.t = {"s2_record": s2 or {}, "openalex_record": openalex or {},
                  "core_record": core or {}, "crossref_by_doi": cr_doi or {}}
        self.cr_search = cr_search or {}
        self.hits = hits or {}
        self.down = set(down)
        self.reject = set(reject)    # functions that answer HTTP 400
        self.calls = []
        self.search_authors = []
        self.abstract = abstract
        self.skip = list(skip)       # sources title_search skipped as down

    def _get(self, name, key):
        self.calls.append((name, key))
        if name in self.down:
            raise LookupUnavailable(name.split("_")[0], "down")
        if name in self.reject:
            raise LookupRejected(name.split("_")[0], "rejected request (400)")
        return self.t[name].get(key)

    def s2_record(self, pid):
        return self._get("s2_record", pid)

    def openalex_record(self, wid):
        return self._get("openalex_record", wid)

    def core_record(self, cid):
        return self._get("core_record", cid)

    def crossref_by_doi(self, doi):
        return self._get("crossref_by_doi", doi)

    def crossref_search(self, title, author=None, year=None):
        self.calls.append(("crossref_search", title))
        if "crossref_search" in self.down:
            raise LookupUnavailable("crossref", "down")
        return self.cr_search.get(title)

    def title_search(self, title, year=None, author=None, *, skipped=None, rejected=None):
        self.calls.append(("title_search", title))
        self.search_authors.append(author)
        if "title_search" in self.down:
            raise LookupUnavailable("s2", "down")
        if skipped is not None:
            skipped.extend(LookupUnavailable(src, "down") for src in self.skip)
        return list(self.hits.get(title, []))

    def resolve_abstract(self, **kw):
        self.calls.append(("resolve_abstract", kw.get("title")))
        self.abstract_kw = getattr(self, "abstract_kw", []) + [kw]
        if isinstance(self.abstract, BaseException):
            raise self.abstract
        return self.abstract


# ------------------------------------------------------------------- fixtures


@pytest.fixture
def workdir(tmp_path):
    w = tmp_path / "ws" / "reviews" / "topic"
    (w / J).mkdir(parents=True)
    (w / R).mkdir(parents=True)
    return w


def search_file(w, name, records, source="x"):
    rel = f"{J}/{name}"
    (w / rel).write_text(json.dumps({"status": "success", "source": source, "query": "q",
                                     "results": records, "count": len(records),
                                     "errors": []}), encoding="utf-8")
    return rel


def candidates(w, cands, n=1, rnd=None):
    name = f"candidates-{n}.json" if rnd is None else f"candidates-{n}.r{rnd}.json"
    (w / R / name).write_text(json.dumps({"version": 1, "domain": n, "candidates": cands}),
                              encoding="utf-8")


def ptr(file, record, stage="s2"):
    return {"file": file, "record": record, "stage": stage, "why": "on topic"}


def verified(w, n=1):
    return json.loads((w / R / f"verified-{n}.json").read_text(encoding="utf-8"))


def run(w, fake, n=1, until=None, **kw):
    return rv.verify_domain(w, n, until=until, lookups=fake, **kw)


def one_record(w):
    v = verified(w)
    assert len(v["records"]) == 1, v
    return v["records"][0]


def one_drop(w):
    v = verified(w)
    assert len(v["drops"]) == 1 and not v["records"], v
    return v["drops"][0]


# -------------------------------------------------------------------- outcomes


def test_fields_come_from_the_lookup_not_the_file(workdir):
    f = search_file(workdir, "s2_1_a.json",
                    [s2("P1", "Free Will", 1999, doi="10.1/x", venue="Wrong Journal")])
    candidates(workdir, [ptr(f, "P1")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001, doi="10.1/x")},
                cr_doi={"10.1/x": cr("Free Will", 2001)})
    out = run(workdir, fake)
    assert out["status"] == "ok" and out["new"] == 1
    rec = one_record(workdir)
    assert rec["outcome"] == "matched"
    assert rec["fields"]["year"] == "2001"
    assert rec["fields"]["journal"] == "Mind"
    assert rec["key"] == "smith2001free"
    assert set(rec["raw"]) == {"s2", "crossref"}


def test_a_title_only_hint_runs_the_title_search(workdir):
    f = search_file(workdir, "pp_1_a.json",
                    [{"title": "Free Will", "authors": ["Jane Smith"], "year": 2001}])
    candidates(workdir, [ptr(f, 0, "philpapers")])
    fake = Fake(hits={"Free Will": [("s2", s2("P1", "Free Will", 2001, doi="10.1/x"))]},
                cr_doi={"10.1/x": cr("Free Will", 2001)})
    run(workdir, fake)
    assert ("title_search", "Free Will") in fake.calls
    assert one_record(workdir)["outcome"] == "matched"


def test_a_title_only_hint_with_no_hit_is_no_match(workdir):
    f = search_file(workdir, "pp_1_a.json", [{"title": "Free Will", "year": 2001}])
    candidates(workdir, [ptr(f, 0)])
    run(workdir, Fake())
    assert one_drop(workdir)["outcome"] == "no_match"


def test_a_fetched_title_only_record_is_insufficient(workdir):
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001)])
    candidates(workdir, [ptr(f, "P1")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", None, authors=())})
    run(workdir, fake)
    drop = one_drop(workdir)
    assert drop["outcome"] == "insufficient_identity"
    assert not any(c[0].startswith("crossref") for c in fake.calls)


def test_conflict_is_kept_on_its_own_record_with_both_values(workdir):
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001)])
    candidates(workdir, [ptr(f, "P1")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001, doi="10.1/x")},
                cr_doi={"10.1/x": cr("Free Will", 2001, family="Jones")})
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["outcome"] == "conflict"
    assert "Smith" in rec["detail"] and "Jones" in rec["detail"]
    assert set(rec["raw"]) == {"s2"}
    assert set(rec["field_sources"].values()) == {"s2"}


def test_outage_is_unavailable_not_a_drop(workdir):
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001)])
    candidates(workdir, [ptr(f, "P1")])
    out = run(workdir, Fake(down={"s2_record"}))
    assert out == {"status": "partial", "new": 0, "unavailable": ["s2"], "pending": 1,
                   "failed": 1, "attempted": True, "outputs": []}
    assert not (workdir / R / "verified-1.json").exists()
    # A CrossRef outage on a fetched source record is not source_only.
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001, doi="10.1/x")},
                down={"crossref_by_doi"})
    out = run(workdir, fake)
    assert out["status"] == "partial" and out["unavailable"] == ["crossref"]
    assert not (workdir / R / "verified-1.json").exists()
    # Unavailable candidates are not checkpointed.
    ck = json.loads((workdir / R / "verify-1.checkpoint.json").read_text(encoding="utf-8")) \
        if (workdir / R / "verify-1.checkpoint.json").exists() else {"results": {}}
    assert ck["results"] == {}


def test_checkpoint_resumes_after_until(workdir):
    f = search_file(workdir, "s2_1_a.json",
                    [s2("P1", "Free Will", 2001), s2("P2", "Fate", 2003)])
    candidates(workdir, [ptr(f, "P1"), ptr(f, "P2")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001), "P2": s2("P2", "Fate", 2003)})
    out = run(workdir, fake, until=0.0)      # long past: one candidate, then stop
    assert out["status"] == "partial" and out["new"] == 1 and out["pending"] == 1
    assert out["unavailable"] == []
    first = list(fake.calls)
    fake.calls.clear()
    out = run(workdir, fake)
    assert out["status"] == "ok" and out["new"] == 1
    assert ("s2_record", "P1") not in fake.calls and ("s2_record", "P1") in first
    assert [r["key"] for r in verified(workdir)["records"]] == ["smith2001free", "smith2003fate"]


def test_broaden_rounds_union(workdir):
    f = search_file(workdir, "s2_1_a.json",
                    [s2("P1", "Free Will", 2001), s2("P2", "Fate", 2003)])
    candidates(workdir, [ptr(f, "P1")], rnd=1)
    candidates(workdir, [ptr(f, "P1"), ptr(f, "P2")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001), "P2": s2("P2", "Fate", 2003)})
    run(workdir, fake)
    assert fake.calls.count(("s2_record", "P1")) == 1
    recs = verified(workdir)["records"]
    assert [len(r["pointers"]) for r in recs] == [1, 1]


def test_every_pointer_has_one_disposition(workdir):
    f = search_file(workdir, "s2_1_a.json",
                    [s2("P1", "Free Will", 2001, doi="10.1/x"),
                     s2("P2", "Fate", 2003, doi="10.1/y")])
    g = search_file(workdir, "oa_1_a.json",
                    [oa("W1", "Free Will", 2001, doi="10.1/x"),
                     oa("W2", "Fate", 2003, doi="10.1/y")])
    cands = [ptr(f, "P1"), ptr(g, "W1", "openalex"), ptr(f, "P2"), ptr(g, "W2", "openalex"),
             ptr(f, "P9"), ptr(f, "P9")]   # a duplicate pointer counts once
    candidates(workdir, cands)
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001, doi="10.1/x"),
                    "P2": s2("P2", "Fate", 2003, doi="10.1/y")},
                openalex={"W1": oa("W1", "Free Will", 2001, doi="10.1/x"),
                          "W2": oa("W2", "Fate", 2003, doi="10.1/y")},
                cr_doi={"10.1/x": cr("Free Will", 2001),
                        "10.1/y": cr("Fate", 2003, family="Jones", doi="10.1/y")})
    run(workdir, fake)
    v = verified(workdir)
    assert len(v["records"]) == 2 and [len(r["pointers"]) for r in v["records"]] == [2, 2]
    # Two pointers to one work CrossRef does not confirm share one kept record.
    conflicts = [r for r in v["records"] if r["outcome"] == "conflict"]
    assert len(conflicts) == 1 and len(conflicts[0]["pointers"]) == 2
    seen = [json.dumps(p, sort_keys=True) for r in v["records"] for p in r["pointers"]]
    seen += [json.dumps(p, sort_keys=True) for d in v["drops"] for p in d["pointers"]]
    assert sorted(seen) == sorted({json.dumps(c, sort_keys=True) for c in cands})


def test_a_pointer_outside_the_json_dir_is_a_drop(workdir):
    (workdir / R / "x.json").write_text("{}", encoding="utf-8")
    candidates(workdir, [ptr(f"{R}/x.json", 0), ptr(f"{J}/../research/x.json", 0)])
    run(workdir, Fake())
    v = verified(workdir)
    assert [d["outcome"] for d in v["drops"]] == ["insufficient_identity"] * 2
    assert all("is not under intermediate_files/json/" in d["detail"] for d in v["drops"])


# ------------------------------------------------------------------ the matrix


def test_matrix_doi_only(workdir):
    f = search_file(workdir, "cr_1_a.json", [{"doi": "https://doi.org/10.1/X", "title": "Free Will"}])
    candidates(workdir, [ptr(f, 0, "crossref")])
    fake = Fake(openalex={"10.1/x": oa("W1", "Free Will", 2001, doi="10.1/x")},
                cr_doi={"10.1/x": cr("Free Will", 2001)})
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["outcome"] == "matched" and set(rec["raw"]) == {"openalex", "crossref"}
    assert fake.calls[0] == ("openalex_record", "10.1/x")


def test_matrix_doi_only_falls_back_to_s2(workdir):
    f = search_file(workdir, "cr_1_a.json", [{"doi": "10.1/x"}])
    candidates(workdir, [ptr(f, 0)])
    fake = Fake(s2={"DOI:10.1/x": s2("P1", "Free Will", 2001, doi="10.1/x")},
                cr_doi={"10.1/x": cr("Free Will", 2001)})
    run(workdir, fake)
    assert one_record(workdir)["outcome"] == "matched"


def test_matrix_core_id_only(workdir):
    f = search_file(workdir, "core_1_a.json", [core("123", "Free Will", 2001)])
    candidates(workdir, [ptr(f, "123", "core")])
    fake = Fake(core={"123": core("123", "Free Will", 2001)},
                cr_search={"Free Will": cr("Free Will", 2001)},
                openalex={"10.1/x": oa("W1", "Free Will", 2001, doi="10.1/x")})
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["outcome"] == "matched" and "core" in rec["raw"]


def test_matrix_a_crossref_only_title_hit(workdir):
    f = search_file(workdir, "pp_1_a.json", [{"title": "Free Will", "year": 2001}])
    candidates(workdir, [ptr(f, 0)])
    hit = cr("Free Will", 2001)
    fake = Fake(hits={"Free Will": [("crossref", hit)]}, cr_doi={"10.1/x": hit})
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["outcome"] == "matched" and rec["fields"]["doi"] == "10.1/x"


def test_matrix_a_no_doi_s2_record_matched_by_crossref_title_search(workdir):
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001)])
    candidates(workdir, [ptr(f, "P1")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001)},
                cr_search={"Free Will": cr("Free Will", 2001)},
                openalex={"10.1/x": oa("W1", "Free Will", 2001, doi="10.1/x")})
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["outcome"] == "matched" and rec["fields"]["doi"] == "10.1/x"
    assert ("crossref_search", "Free Will") in fake.calls
    # An article: the OpenAlex record (read only by the @book reissue rule)
    # is not asked for.
    assert set(rec["raw"]) == {"s2", "crossref"}
    assert not any(c[0] == "openalex_record" for c in fake.calls)


def test_matrix_a_no_doi_source_in_conflict_with_crossref(workdir):
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001)])
    candidates(workdir, [ptr(f, "P1")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001)},
                cr_search={"Free Will": cr("Free Will", 2010)})
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["outcome"] == "conflict" and "2001" in rec["detail"] and "2010" in rec["detail"]
    assert set(rec["raw"]) == {"s2"}


def test_matrix_a_no_doi_source_without_crossref_is_source_only(workdir):
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001)])
    candidates(workdir, [ptr(f, "P1")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001)})
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["outcome"] == "source_only" and set(rec["raw"]) == {"s2"}
    assert not any(c[0] == "openalex_record" for c in fake.calls)


@pytest.mark.parametrize("hint,winner", [
    ({"title": "Free Will", "year": 2001}, "P2"),
    ({"title": "Free Will", "authors": ["Ann Jones"]}, "P3"),
])
def test_matrix_same_title_hits_told_apart(workdir, hint, winner):
    f = search_file(workdir, "pp_1_a.json", [hint])
    candidates(workdir, [ptr(f, 0)])
    hits = [("s2", s2("P1", "Free Will", 1999)),
            ("s2", s2("P2", "Free Will", 2001)),
            ("s2", s2("P3", "Free Will", 1999, authors=("Ann Jones",)))]
    if winner == "P3":
        hits = [hits[0], hits[2]]
    fake = Fake(hits={"Free Will": hits})
    run(workdir, fake)
    rec = one_record(workdir)
    raw = json.loads((workdir / rec["raw"]["s2"]).read_text(encoding="utf-8"))
    assert raw["results"][0]["paperId"] == winner


def test_matrix_an_exact_tie_is_ambiguous(workdir):
    f = search_file(workdir, "pp_1_a.json", [{"title": "Free Will", "year": 2001}])
    candidates(workdir, [ptr(f, 0)])
    fake = Fake(hits={"Free Will": [("s2", s2("P1", "Free Will", 2001)),
                                    ("s2", s2("P2", "Free Will", 2001))]})
    run(workdir, fake)
    drop = one_drop(workdir)
    assert drop["outcome"] == "insufficient_identity" and "ambiguous title" in drop["detail"]


def test_one_work_found_by_three_sources_is_not_ambiguous(workdir):
    f = search_file(workdir, "pp_1_a.json", [{"title": "Free Will", "year": 2001}])
    candidates(workdir, [ptr(f, 0)])
    c = cr("Free Will", 2001)
    fake = Fake(hits={"Free Will": [("crossref", c), ("s2", s2("P1", "Free Will", 2001)),
                                    ("openalex", oa("W1", "Free Will", 2001, doi="10.1/x"))]},
                cr_search={"Free Will": c},
                openalex={"10.1/x": oa("W1", "Free Will", 2001, doi="10.1/x")})
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["outcome"] == "matched" and "s2" in rec["raw"]


def test_a_title_hit_with_another_title_is_no_match(workdir):
    f = search_file(workdir, "pp_1_a.json", [{"title": "Free Will", "year": 2001}])
    candidates(workdir, [ptr(f, 0)])
    run(workdir, Fake(hits={"Free Will": [("s2", s2("P1", "Fate and Freedom", 2001))]}))
    assert one_drop(workdir)["outcome"] == "no_match"


def test_an_sep_bibliography_line_gives_a_title_hint(workdir):
    rel = f"{J}/sep_1_free.json"
    bib = [{"raw": "Smith, Jane, 2001, Free Will, Oxford: OUP.",
            "parsed": {"authors": ["Smith, Jane"], "year": "2001", "title": "Free Will"},
            "confidence": "high"},
           {"raw": "Kane, R. The Significance of Free Will.", "parsed": None,
            "confidence": "low"}]
    (workdir / rel).write_text(json.dumps({"status": "success", "results": [
        {"url": "u", "entry_name": "free", "bibliography": bib}]}), encoding="utf-8")
    candidates(workdir, [ptr(rel, 0, "sep"), ptr(rel, 1, "iep")])
    fake = Fake(hits={"Free Will": [("s2", s2("P1", "Free Will", 2001))]})
    run(workdir, fake)
    v = verified(workdir)
    assert len(v["records"]) == 1
    assert v["drops"][0]["outcome"] == "insufficient_identity"
    assert "no parsed title" in v["drops"][0]["detail"]


# ---------------------------------------------------------------------- web


def _capture(w, name, record, n=1):
    d = w / R / f"captures-{n}"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps(record), encoding="utf-8")


def _script_capture(url, meta):
    body = b"<html><head><title>T</title></head><body>" + b"x " * 400 + b"</body></html>"
    rec = fetch_web.build_record_from_response(url, url, 200, "text/html", body)
    rec["meta"] = meta
    return rec


def test_real_fetch_web_records_pass_the_schema():
    url = "https://example.org/p"
    assert rv.check_capture_schema(
        fetch_web.build_record_from_response(url, url, 200, "text/html",
                                             b"<html><title>T</title><p>hi</p></html>"), url) == []
    assert rv.check_capture_schema(
        fetch_web.build_stdin_record(url, "text", fetched_with="mcp__fetch__fetch"), url) == []


def test_a_hand_written_capture_is_refused(workdir):
    url = "https://example.org/p"
    _capture(workdir, "web1.json", {"url": url, "title": "T", "text": "x",
                                    "meta": {"title": "T", "authors": ["A B"], "date": "2020"}})
    _capture(workdir, "web2.json", _script_capture("https://other.org/q",
                                                   {"title": "T", "authors": [], "date": None}))
    candidates(workdir, [{"stage": "web", "url": url, "capture": "web1.json", "why": "w"},
                         {"stage": "web", "url": "https://example.org/z", "capture": "web2.json",
                          "why": "w"}])
    run(workdir, Fake())
    v = verified(workdir)
    assert not v["records"] and len(v["drops"]) == 2
    assert all(d["detail"].startswith("not a fetch_web capture") for d in v["drops"])


def test_web_record_with_missing_meta_is_kept_for_fills(workdir):
    url = "https://example.org/p"
    _capture(workdir, "web1.json", _script_capture(url, {"title": "A Post", "authors": [],
                                                         "date": None}))
    candidates(workdir, [{"stage": "web", "url": url, "capture": "web1.json", "why": "w"}])
    fake = Fake()
    run(workdir, fake)
    rec = one_record(workdir)
    assert fake.calls == []
    assert rec["outcome"] == "source_only" and rec["missing"] == ["authors", "date"]
    assert rec["fields"] == {"title": "A Post", "url": url}
    assert rec["key"] == "web" + __import__("hashlib").sha256(url.encode()).hexdigest()[:6]
    assert rec["capture_sha256"] == ps.sha256_file(workdir / R / "captures-1" / "web1.json")
    assert rec["web"]["capture"] == "web1.json"


# --------------------------------------------------------------- raw files


def test_raw_files_are_single_record_envelopes_and_stale_ones_go(workdir):
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001, doi="10.1/x")])
    candidates(workdir, [ptr(f, "P1")])
    raw_dir = workdir / R / "raw-1"
    raw_dir.mkdir()
    (raw_dir / "old-s2.json").write_text("{}", encoding="utf-8")
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001, doi="10.1/x")},
                cr_doi={"10.1/x": cr("Free Will", 2001)})
    out = run(workdir, fake)
    assert sorted(p.name for p in raw_dir.iterdir()) == ["smith2001free-crossref.json",
                                                         "smith2001free-s2.json"]
    env = json.loads((raw_dir / "smith2001free-crossref.json").read_text(encoding="utf-8"))
    assert env["source"] == "crossref" and len(env["results"]) == 1
    assert out["outputs"] == [f"{R}/verified-1.json", f"{R}/raw-1/smith2001free-crossref.json",
                              f"{R}/raw-1/smith2001free-s2.json"]


def test_the_abstract_is_the_sources_own_when_usable(workdir):
    text = ("This paper argues that agents can be responsible for actions they could not "
            "have avoided, and defends the claim against three objections from the "
            "literature on alternative possibilities and moral luck in detail.")
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001)])
    candidates(workdir, [ptr(f, "P1")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001, abstract=text)})
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["abstract"] == text and rec["abstract_source"] == "s2"
    assert rec["abstract_sha256"] == __import__("hashlib").sha256(text.encode()).hexdigest()
    assert not any(c[0] == "resolve_abstract" for c in fake.calls)


_ESCAPED = ("This paper studies how disinformation campaigns in T\\\"urkiye shaped "
            "public trust in elections, and argues that platform design, not only "
            "state pressure, explains the observed decline over the last decade.")


@pytest.mark.parametrize("where", ["own", "resolved"])
def test_a_latex_escape_in_an_abstract_is_decoded(workdir, where):
    """PL-89: Semantic Scholar serves `T\\"urkiye`; the bib step refuses
    the escape and dropped the verified work. Verify stores the letter."""
    want = _ESCAPED.replace('T\\"u', "Tü")
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001)])
    candidates(workdir, [ptr(f, "P1")])
    if where == "own":
        fake = Fake(s2={"P1": s2("P1", "Free Will", 2001, abstract=_ESCAPED)})
    else:
        fake = Fake(s2={"P1": s2("P1", "Free Will", 2001)}, abstract=(_ESCAPED, "openalex"))
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["abstract"] == want
    assert rec["abstract_sha256"] == __import__("hashlib").sha256(want.encode()).hexdigest()


_BRACE_TEXT = ("Static probes show that such judges accept degenerate answers like a lone "
               "\"{\" or a stock phrase, but not which flaw a policy will find; we show that "
               "the first exploited loophole can be predicted before training begins.")


@pytest.mark.parametrize("resolved,want", [
    ((_BRACE_TEXT.replace('"{"', "brace"), "openalex"), _BRACE_TEXT.replace('"{"', "brace")),
    ((_BRACE_TEXT, "core"), None),
    ((None, None), None)])
def test_an_abstract_with_unbalanced_braces_is_never_kept(workdir, resolved, want):
    """A lone brace cannot go into a bib field (bib_build.entry_text refuses it,
    and Merge would fail the review): the source's own text is not used, a
    balanced resolver text is, and an unbalanced one is not."""
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001)])
    candidates(workdir, [ptr(f, "P1")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001, abstract=_BRACE_TEXT)},
                abstract=resolved)
    run(workdir, fake)
    assert one_record(workdir)["abstract"] == want
    assert fake.abstract_kw[0]["accept"](_BRACE_TEXT) is False


# ------------------------------------------------------------------ the step


def _ctx(workdir):
    return st.Ctx(workdir=workdir, workspace=workdir.parent.parent, name="topic",
                  store=ps.Store(workdir), scripts=SCRIPTS, run=None)


def _find_record(ctx, n=1):
    rels = [f"{R}/candidates-{n}.json"]
    ctx.store.write_record(f"find-{n}", inputs={}, outputs=ps.manifest(ctx.workdir, rels),
                           result={"step_status": "ok"})


def _simple(workdir):
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001)])
    candidates(workdir, [ptr(f, "P1")])


def test_step_verify_records_a_current_domain(workdir):
    _simple(workdir)
    ctx = _ctx(workdir)
    _find_record(ctx)
    res = st.step_verify(ctx, 1, until=None, lookups=Fake(s2={"P1": s2("P1", "Free Will", 2001)}))
    assert res["status"] == "ok"
    assert ctx.store.is_current("verify-1") and st.verify_current(ctx, 1)
    rec = ctx.store.read_record("verify-1")
    assert f"{R}/candidates-1.json" in rec["inputs"] and f"{J}/s2_1_a.json" in rec["inputs"]
    assert rec["result"]["verify_version"] == rv.VERIFY_VERSION
    assert f"{R}/verified-1.json" in rec["outputs"]
    assert ctx.store.read_record("verify")["result"]["progress"] == 1
    # Changing a pointed search output makes the record stale.
    (workdir / J / "s2_1_a.json").write_text("{}", encoding="utf-8")
    assert not st.verify_current(ctx, 1)


def test_step_verify_skips_a_domain_whose_find_is_not_current(workdir):
    _simple(workdir)
    ctx = _ctx(workdir)
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001)})
    assert st.step_verify(ctx, 1, until=None, lookups=fake)["status"] == "ok"
    assert fake.calls == [] and ctx.store.read_record("verify-1") is None


def test_stall_limit_blocks(workdir):
    _simple(workdir)
    ctx = _ctx(workdir)
    _find_record(ctx)
    fake = Fake(down={"s2_record"})
    clock = iter(range(0, 10_000, 200)).__next__        # far enough apart to count
    for _ in range(st.VERIFY_STALL_LIMIT - 1):
        res = st.step_verify(ctx, 1, until=None, lookups=fake, clock=clock)
        assert res["status"] == "ok"
        assert ctx.store.read_record("verify")["result"]["step_status"] == "ok"
    res = st.step_verify(ctx, 1, until=None, lookups=fake, clock=clock)
    assert res["status"] == "blocked"
    assert res["blocking"] == ["Verify made no progress in 3 calls; unavailable: s2"]
    assert ctx.store.read_record("verify-1") is None
    # Progress resets the streak.
    st.step_verify(ctx, 1, until=None, lookups=Fake(s2={"P1": s2("P1", "Free Will", 2001)}))
    assert ctx.store.load_state()["verify_stalls"] == 0


def test_a_kill_after_raw_files_leaves_no_record(workdir, monkeypatch):
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001, doi="10.1/x")])
    candidates(workdir, [ptr(f, "P1")])
    ctx = _ctx(workdir)
    _find_record(ctx)
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001, doi="10.1/x")},
                cr_doi={"10.1/x": cr("Free Will", 2001)})

    def killed(*a, **k):
        raise RuntimeError("killed")

    monkeypatch.setattr(rv, "_write_verified", killed)
    res = st.step_verify(ctx, 1, until=None, lookups=fake)
    assert res["status"] == "crashed"
    assert (workdir / R / "raw-1" / "smith2001free-s2.json").exists()
    assert ctx.store.read_record("verify-1") is None
    monkeypatch.undo()
    fake.calls.clear()
    res = st.step_verify(ctx, 1, until=None, lookups=fake)
    assert res["status"] == "ok" and st.verify_current(ctx, 1)
    assert fake.calls == []   # everything came from the checkpoint


def test_stalls_count_once_per_pipeline_call(workdir):
    _simple(workdir)
    ctx = _ctx(workdir)
    _find_record(ctx)
    ctx.store.save_state({"call_ends_at": 1000.0})
    fake = Fake(down={"s2_record"})
    clock = iter(range(0, 10_000, 200)).__next__
    for _ in range(5):
        assert st.step_verify(ctx, 1, until=None, lookups=fake, clock=clock)["status"] == "ok"
    assert ctx.store.load_state()["verify_stalls"] == 1
    state = ctx.store.load_state()
    state["call_ends_at"] = 2000.0
    ctx.store.save_state(state)
    st.step_verify(ctx, 1, until=None, lookups=fake, clock=clock)
    assert ctx.store.load_state()["verify_stalls"] == 2


def test_a_stall_counts_only_after_the_interval_since_the_last(workdir):
    """Calls that fail fast (a new call every few seconds) leave an outage
    VERIFY_STALL_MIN_INTERVAL to clear between counted stalls."""
    _simple(workdir)
    ctx = _ctx(workdir)
    _find_record(ctx)
    fake = Fake(down={"s2_record"})
    gap = st.VERIFY_STALL_MIN_INTERVAL
    for call, now, want in ((1, 0.0, 1), (2, 10.0, 1), (3, gap - 1, 1), (4, gap + 1, 2),
                            (5, gap + 5, 2), (6, 2 * gap + 2, 3)):
        state = ctx.store.load_state()
        state["call_ends_at"] = float(call)           # every call is a new pipeline call
        ctx.store.save_state(state)
        res = st.step_verify(ctx, 1, until=None, lookups=fake, clock=lambda: now)
        assert ctx.store.load_state()["verify_stalls"] == want, (call, now)
    assert res["status"] == "blocked"


def test_past_until_only_the_first_domain_starts_a_lookup(workdir):
    for n in (1, 2):
        f = search_file(workdir, f"s2_{n}_a.json", [s2(f"P{n}", "Free Will", 2001)])
        candidates(workdir, [ptr(f, f"P{n}")], n=n)
    ctx = _ctx(workdir)
    _find_record(ctx, 1)
    _find_record(ctx, 2)
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001), "P2": s2("P2", "Free Will", 2001)})
    res = st.step_verify(ctx, 2, until=0.0, lookups=fake)
    assert res["status"] == "ok"
    assert [c for c in fake.calls if c[0] == "s2_record"] == [("s2_record", "P1")]
    assert st.verify_current(ctx, 1) and not st.verify_current(ctx, 2)
    assert ctx.store.read_record("verify")["result"]["pending"] == [2]


# ------------------------------------------------------------- fix round 1


def test_a_partial_title_search_outage_leaves_the_candidate_pending(workdir):
    f = search_file(workdir, "pp_1_a.json", [{"title": "Free Will", "year": 2001}])
    candidates(workdir, [ptr(f, 0)])
    fake = Fake(hits={"Free Will": [("openalex", oa("W1", "Fate and Freedom", 2001))]},
                skip=["s2"])
    out = run(workdir, fake)
    assert out["status"] == "partial" and out["unavailable"] == ["s2"]
    assert not (workdir / R / "verified-1.json").exists()
    assert not (workdir / R / "verify-1.checkpoint.json").exists()


def test_a_partial_title_search_outage_is_pending_when_ambiguous(workdir):
    f = search_file(workdir, "pp_1_a.json", [{"title": "Free Will", "year": 2001}])
    candidates(workdir, [ptr(f, 0)])
    fake = Fake(hits={"Free Will": [("openalex", oa("W1", "Free Will", 2001)),
                                    ("openalex", oa("W2", "Free Will", 2001))]},
                skip=["s2"])
    assert run(workdir, fake)["unavailable"] == ["s2"]


def test_a_clean_hit_stands_despite_a_skipped_source(workdir):
    f = search_file(workdir, "pp_1_a.json", [{"title": "Free Will", "year": 2001}])
    candidates(workdir, [ptr(f, 0)])
    fake = Fake(hits={"Free Will": [("s2", s2("P1", "Free Will", 2001, doi="10.1/x"))]},
                cr_doi={"10.1/x": cr("Free Will", 2001)}, skip=["openalex"])
    assert run(workdir, fake)["status"] == "ok"
    assert one_record(workdir)["outcome"] == "matched"


def test_an_abstract_outage_is_missing_for_now_and_asked_again(workdir):
    import requests
    text = ("This paper argues that agents can be responsible for actions they could not "
            "have avoided, and defends the claim against three objections from the "
            "literature on alternative possibilities and moral luck in detail.")
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001)])
    candidates(workdir, [ptr(f, "P1")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001)},
                abstract=requests.exceptions.ConnectionError("down"))
    assert run(workdir, fake)["status"] == "ok"
    rec = one_record(workdir)
    assert rec["abstract"] is None and rec["abstract_sha256"] is None
    ck = json.loads((workdir / R / "verify-1.checkpoint.json").read_text(encoding="utf-8"))
    assert [r["abstract_outage"] for r in ck["results"].values()] == [True]
    fake.abstract = (text, "openalex")
    fake.calls.clear()
    run(workdir, fake)
    assert not any(c[0] == "s2_record" for c in fake.calls)
    rec = one_record(workdir)
    assert rec["abstract"] == text and rec["abstract_source"] == "openalex"
    ck = json.loads((workdir / R / "verify-1.checkpoint.json").read_text(encoding="utf-8"))
    assert [r["abstract_outage"] for r in ck["results"].values()] == [False]


def test_an_unexpected_abstract_error_is_not_swallowed(workdir):
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001)])
    candidates(workdir, [ptr(f, "P1")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001)}, abstract=ValueError("bug"))
    with pytest.raises(ValueError):
        run(workdir, fake)


def test_a_fetch_error_capture_is_not_a_fetch_web_capture(workdir):
    url = "https://example.org/p"
    _capture(workdir, "web1.json", {"url": url, "final_url": None, "retrieved_at": "t",
                                    "http_status": 403, "content_type": None,
                                    "provenance": "script", "error": "http-403"})
    candidates(workdir, [{"stage": "web", "url": url, "capture": "web1.json", "why": "w"}])
    run(workdir, Fake())
    detail = one_drop(workdir)["detail"]
    assert detail.startswith("not a fetch_web capture:") and "http-403" in detail


# ------------------------------------------------- final review of PL-43 part 1


def test_an_exhausted_openalex_budget_resolves_a_doi_hint_through_s2(workdir, monkeypatch):
    """The real record_lookup: OpenAlex's budget message is an outage of
    OpenAlex only; the chain goes on to S2."""
    import rate_limiter
    import s2_citations
    import search_openalex
    import verify_paper

    monkeypatch.setattr(rate_limiter.time, "sleep", lambda s: None)
    monkeypatch.setattr(search_openalex, "get_work_by_id", lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError(search_openalex.OPENALEX_BUDGET_MESSAGE)))
    monkeypatch.setattr(s2_citations, "get_paper_details",
                        lambda pid, *a, **k: s2("P1", "Free Will", 2001, doi="10.1/x")
                        if pid == "DOI:10.1/x" else None)
    monkeypatch.setattr(verify_paper, "verify_by_doi", lambda *a, **k: cr("Free Will", 2001))
    monkeypatch.setattr(rv, "_default_resolve_abstract", lambda **k: (None, None))
    f = search_file(workdir, "cr_1_a.json", [{"doi": "10.1/x"}])
    candidates(workdir, [ptr(f, 0, "crossref")])
    out = rv.verify_domain(workdir, 1, until=None)
    assert out["status"] == "ok" and out["unavailable"] == []
    rec = one_record(workdir)
    assert rec["outcome"] == "matched" and set(rec["raw"]) == {"s2", "crossref"}


def test_a_non_book_with_openalex_down_is_matched_without_a_stall(workdir):
    _simple(workdir)
    ctx = _ctx(workdir)
    _find_record(ctx)
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001, doi="10.1/x")},
                cr_doi={"10.1/x": cr("Free Will", 2001)}, down={"openalex_record"})
    res = st.step_verify(ctx, 1, until=None, lookups=fake)
    assert res["status"] == "ok" and st.verify_current(ctx, 1)
    assert one_record(workdir)["outcome"] == "matched"
    assert not any(c[0] == "openalex_record" for c in fake.calls)
    assert ctx.store.load_state()["verify_stalls"] == 0


def test_a_book_with_openalex_down_is_matched_with_a_note(workdir):
    _simple(workdir)
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001, doi="10.1/x")},
                cr_doi={"10.1/x": cr("Free Will", 2001, kind="book")}, down={"openalex_record"})
    out = run(workdir, fake)
    assert out["status"] == "ok" and out["unavailable"] == []
    rec = one_record(workdir)
    assert rec["outcome"] == "matched" and "OpenAlex unavailable" in rec["detail"]
    assert ("openalex_record", "10.1/x") in fake.calls


def test_one_source_down_in_the_chain_tries_the_next(workdir):
    f = search_file(workdir, "cr_1_a.json", [{"doi": "10.1/x"}])
    candidates(workdir, [ptr(f, 0, "crossref")])
    fake = Fake(s2={"DOI:10.1/x": s2("P1", "Free Will", 2001, doi="10.1/x")},
                cr_doi={"10.1/x": cr("Free Will", 2001)}, down={"openalex_record"})
    assert run(workdir, fake)["status"] == "ok"
    assert one_record(workdir)["outcome"] == "matched"


def test_a_down_source_and_a_not_found_is_pending_not_a_drop(workdir):
    f = search_file(workdir, "cr_1_a.json", [{"doi": "10.1/x"}])
    candidates(workdir, [ptr(f, 0, "crossref")])
    out = run(workdir, Fake(down={"openalex_record"}))
    assert out["status"] == "partial" and out["unavailable"] == ["openalex"]


def test_a_rejected_request_is_no_match(workdir):
    f = search_file(workdir, "s2_1_a.json", [{"paperId": "P1"}])
    candidates(workdir, [ptr(f, "P1")])
    out = run(workdir, Fake(reject={"s2_record"}))
    assert out["status"] == "ok"
    drop = one_drop(workdir)
    assert drop["outcome"] == "no_match" and drop["detail"] == "rejected request (400)"


def test_a_rejected_crossref_lookup_is_source_only(workdir):
    _simple(workdir)
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001, doi="10.1/x")}, reject={"crossref_by_doi"})
    assert run(workdir, fake)["status"] == "ok"
    assert one_record(workdir)["outcome"] == "source_only"


def test_a_down_source_gets_one_real_call_per_step_call(workdir, monkeypatch):
    """The circuit breaker: 20 pending candidates against a down S2 (and every
    title-search source down) make exactly one real call to each per step
    call, and the next step call asks again."""
    import rate_limiter
    import s2_citations
    import s2_search
    import search_openalex
    import verify_paper

    monkeypatch.setattr(rate_limiter.time, "sleep", lambda s: None)
    calls = {"s2": 0, "s2_title": 0, "crossref": 0, "openalex": 0}

    def down(name):
        def f(*a, **k):
            calls[name] += 1
            raise RuntimeError("Network error: down")
        return f

    monkeypatch.setattr(s2_citations, "get_paper_details", down("s2"))
    monkeypatch.setattr(s2_search, "relevance_search", down("s2_title"))
    monkeypatch.setattr(verify_paper, "search_by_metadata", down("crossref"))
    monkeypatch.setattr(search_openalex, "search_works", down("openalex"))
    recs = [s2(f"P{i}", f"Free Will {i}", 2001) for i in range(20)]
    f = search_file(workdir, "s2_1_a.json", recs)
    candidates(workdir, [ptr(f, f"P{i}") for i in range(20)])
    ctx = _ctx(workdir)
    _find_record(ctx)
    res = st.step_verify(ctx, 1, until=None)
    assert res["status"] == "ok"
    assert ctx.store.read_record("verify")["result"]["pending"] == [1]
    # S2's title search is never sent: S2 was already down in this call.
    assert calls == {"s2": 1, "s2_title": 0, "crossref": 1, "openalex": 1}
    st.step_verify(ctx, 1, until=None)
    assert calls == {"s2": 2, "s2_title": 0, "crossref": 2, "openalex": 2}


def test_an_abstract_only_call_that_ran_out_of_time_is_not_a_stall(workdir):
    import requests
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001),
                                              s2("P3", "Fate", 2003),
                                              s2("P2", "Freedom", 2002)])
    outage = requests.exceptions.ConnectionError("down")
    candidates(workdir, [ptr(f, "P1"), ptr(f, "P3")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001), "P3": s2("P3", "Fate", 2003),
                    "P2": s2("P2", "Freedom", 2002)}, abstract=outage)
    assert run(workdir, fake)["status"] == "ok"       # two results with abstract_outage
    candidates(workdir, [ptr(f, "P1"), ptr(f, "P3"), ptr(f, "P2")])
    ctx = _ctx(workdir)
    _find_record(ctx)
    clock = iter(range(0, 10_000, 200)).__next__
    for _ in range(st.VERIFY_STALL_LIMIT + 1):
        fake.calls.clear()
        res = st.step_verify(ctx, 1, until=0.0, lookups=fake, clock=clock)
        assert res["status"] == "ok"
        # One abstract retry per call (it met the outage, so no second one),
        # then out of time: P2 is never asked.
        assert [c[0] for c in fake.calls] == ["resolve_abstract"]
        assert ctx.store.load_state()["verify_stalls"] == 0
    assert ctx.store.read_record("verify")["result"]["pending"] == [1]


def _agent_capture(url, fetched_with):
    rec = fetch_web.build_stdin_record(url, "Some page text " * 50, fetched_with=fetched_with)
    rec["meta"] = {"title": "A Post", "authors": ["Ann Author"], "date": "2020"}
    return rec


@pytest.mark.parametrize("make,detail", [
    (lambda url: _agent_capture(url, None), "unverified fetcher"),
    (lambda url: _agent_capture(url, "WebFetch"), "unverified fetcher"),
    (lambda url: {**_script_capture(url, {"title": "T", "authors": [], "date": None}),
                  "http_status": 403}, "bad status 403"),
])
def test_a_capture_without_provenance_is_an_unverified_page_text_drop(workdir, make, detail):
    url = "https://example.org/p"
    _capture(workdir, "web1.json", make(url))
    candidates(workdir, [{"stage": "web", "url": url, "capture": "web1.json", "why": "w"}])
    run(workdir, Fake())
    drop = one_drop(workdir)
    assert drop["outcome"] == "unverified page text" and drop["detail"] == detail


@pytest.mark.parametrize("make", [
    lambda url: _agent_capture(url, "mcp__fetch__fetch"),
    lambda url: _script_capture(url, {"title": "A Post", "authors": [], "date": None}),
])
def test_a_verbatim_or_200_capture_is_a_web_record(workdir, make):
    url = "https://example.org/p"
    _capture(workdir, "web1.json", make(url))
    candidates(workdir, [{"stage": "web", "url": url, "capture": "web1.json", "why": "w"}])
    run(workdir, Fake())
    assert one_record(workdir)["web"]["capture"] == "web1.json"


# ------------------------------------------- PL-43 part 1: kept conflicts


def _chen(workdir):
    """Measured (cites_3_seed3.json): S2's record, CrossRef by its DOI
    another work (Jiang, 'AI-based cognitive offloading ...')."""
    t = ("Supporting or Replacing Students'Reasoning? Cognitive Offloading in "
         "AI-Assisted Proof Learning")
    rec = s2("211a", t, 2026, authors=("Wei Chen",), doi="10.1/jiang",
             abstract=None)
    f = search_file(workdir, "cites_1_seed3.json", [rec])
    candidates(workdir, [ptr(f, "211a", "chaining")])
    other = cr("AI-based cognitive offloading by students in higher education: "
               "Factors influencing cognitive delegation to AI", 2025, family="Jiang",
               given="Li", doi="10.1/jiang")
    return Fake(s2={"211a": rec}, cr_doi={"10.1/jiang": other},
                abstract=("Jiang's abstract, fetched by the DOI.", "openalex"))


def test_a_kept_conflict_has_no_crossref_field_and_no_crossref_raw(workdir):
    fake = _chen(workdir)
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["outcome"] == "conflict" and "Jiang" in rec["detail"]
    assert rec["raw"].keys() == {"s2"}
    assert "AI-based" not in json.dumps(rec["fields"])
    assert rec["fields"]["author"] == "Wei Chen" and rec["fields"]["year"] == "2026"
    assert not any("crossref" in p for p in rec["raw"].values())


def test_a_kept_conflict_loses_a_doi_whose_crossref_record_is_another_title(workdir):
    # Chen/Jiang: CrossRef's record at S2's own DOI is another work, so no
    # DOI-based full-text or abstract path exists for the kept work.
    fake = _chen(workdir)
    run(workdir, fake)
    rec = one_record(workdir)
    assert "doi" not in rec["fields"] and "doi" not in rec["field_sources"]
    assert "the source's DOI 10.1/jiang is not kept" in rec["detail"]
    assert fake.abstract_kw[0]["doi"] is None
    assert fake.abstract_kw[0]["s2_id"] == "211a"      # its own S2 record's id


def test_a_same_title_conflict_keeps_its_own_doi(workdir):
    # Measured: S2 "Deng" vs CrossRef "邓" on one title, which no fold joins.
    t = "Epistemic Self-Trust and Its Limits"
    f = search_file(workdir, "s2_1_q3.json", [s2("D1", t, 2023)])
    candidates(workdir, [ptr(f, "D1")])
    fake = Fake(s2={"D1": s2("D1", t, 2023, authors=("Yu Deng",), doi="10.1/deng")},
                cr_doi={"10.1/deng": cr(t, 2023, family="邓", given="宇", doi="10.1/deng")},
                abstract=(None, None))
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["outcome"] == "conflict" and "邓" in rec["detail"]
    assert rec["fields"]["doi"] == "10.1/deng" and rec["field_sources"]["doi"] == "s2"
    assert "not kept" not in rec["detail"]
    # The abstract follows the normal path, by that own DOI.
    assert fake.abstract_kw[0]["doi"] == "10.1/deng"


def test_a_kept_conflict_drops_a_doi_only_crossref_named(workdir):
    # No DOI on the source record: CrossRef's title search names one.
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001)])
    candidates(workdir, [ptr(f, "P1")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001)},
                cr_search={"Free Will": cr("Free Will", 2001, family="Jones", doi="10.1/cr")},
                abstract=(None, None))
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["outcome"] == "conflict" and "doi" not in rec["fields"]
    assert fake.abstract_kw[0]["doi"] is None


def test_a_kept_conflict_drops_a_doi_only_the_hint_named(workdir):
    # Fetched by the hint's DOI; the fetched record carries none itself.
    f = search_file(workdir, "cr_1_a.json", [{"doi": "10.1/hint"}])
    candidates(workdir, [ptr(f, 0, "crossref")])
    fake = Fake(openalex={"10.1/hint": oa("W1", "Free Will", 2001)},
                cr_doi={"10.1/hint": cr("Free Will", 2001, family="Jones", doi="10.1/hint")},
                abstract=(None, None))
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["outcome"] == "conflict" and "doi" not in rec["fields"]
    assert fake.abstract_kw[0]["doi"] is None


def test_a_kept_conflict_keeps_its_source_abstract(workdir):
    good = "A real abstract of the work, long enough to pass the usability screen. " * 3
    t = "Free Will"
    fake = Fake(s2={"P1": s2("P1", t, 2001, doi="10.1/x", abstract=good)},
                cr_doi={"10.1/x": cr(t, 2001, family="Jones")})
    f = search_file(workdir, "s2_1_a.json", [s2("P1", t, 2001)])
    candidates(workdir, [ptr(f, "P1")])
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["abstract"] == good.strip() and rec["abstract_source"] == "s2"
    assert not any(c[0] == "resolve_abstract" for c in fake.calls)


def test_a_conflict_and_the_work_crossref_confirms_stay_two_records(workdir):
    # A merged record's DOI belongs to the other work: grouping by it would
    # let one swallow the other.
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001),
                                             s2("P2", "Fate", 2003)])
    candidates(workdir, [ptr(f, "P1"), ptr(f, "P2")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001, doi="10.1/y"),
                    "P2": s2("P2", "Fate", 2003, doi="10.1/y")},
                cr_doi={"10.1/y": cr("Fate", 2003, doi="10.1/y")})
    run(workdir, fake)
    recs = verified(workdir)["records"]
    assert [r["outcome"] for r in recs] == ["conflict", "matched"]
    assert [r["fields"]["title"] for r in recs] == ["Free Will", "Fate"]


def test_pl68_a_reissued_book_with_openalex_down_is_kept_without_a_stall(workdir):
    # S2 book, no DOI; CrossRef's title search names a later reissue year;
    # OpenAlex (the reissue rule's witness) is out of budget.
    rec = s2("P1", "Sources of Normativity", 1996, authors=("Christine Korsgaard",),
             venue=None)
    f = search_file(workdir, "s2_1_a.json", [rec])
    candidates(workdir, [ptr(f, "P1")])
    fake = Fake(s2={"P1": rec},
                cr_search={"Sources of Normativity": cr(
                    "Sources of Normativity", 2012, family="Korsgaard", given="Christine M.",
                    doi="10.1017/cbo9780511554476", kind="book", container="")},
                down={"openalex_record"})
    out = run(workdir, fake)
    assert out["status"] == "ok" and out["unavailable"] == [] and out["pending"] == 0
    kept = one_record(workdir)
    assert kept["outcome"] == "conflict" and "1996" in kept["detail"] and "2012" in kept["detail"]
    assert "OpenAlex unavailable" in kept["detail"]
    assert "the reissue year was not checked against it" in kept["detail"]
    assert kept["raw"].keys() == {"s2"} and kept["fields"]["year"] == "1996"
    assert ("openalex_record", "10.1017/cbo9780511554476") in fake.calls


def test_a_same_doi_book_with_openalex_down_takes_crossref_year(workdir):
    # The shared-DOI case of the same outage: CrossRef reached by the
    # source's own DOI matches on identity (any year gap), and without
    # OpenAlex the reissue rule cannot move the year back.
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001)])
    candidates(workdir, [ptr(f, "P1")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001, doi="10.1/x")},
                cr_doi={"10.1/x": cr("Free Will", 2005, kind="book")}, down={"openalex_record"})
    out = run(workdir, fake)
    assert out["status"] == "ok"
    rec = one_record(workdir)
    assert rec["outcome"] == "matched" and "OpenAlex unavailable" in rec["detail"]
    assert rec["fields"]["year"] == "2005"


def _carter_case(workdir, src_doi):
    t = "Intellectual autonomy, epistemic dependence and cognitive enhancement"
    rec = s2("685e", t, 2017, authors=("J. Carter",), doi=src_doi, venue="Synthese")
    f = search_file(workdir, "s2_1_q2.json", [rec])
    candidates(workdir, [ptr(f, "685e")])
    c = cr(t, 2020, family="Carter", given="J. Adam", doi="10.1007/s11229-017-1549-y",
           container="Synthese")
    c["year_basis"] = "published-print"
    return Fake(s2={"685e": rec}, cr_doi={"10.1007/s11229-017-1549-y": c},
                cr_search={t: c})


def test_carter_same_doi_year_gap_is_matched(workdir):
    run(workdir, _carter_case(workdir, "10.1007/s11229-017-1549-y"))
    rec = one_record(workdir)
    assert rec["outcome"] == "matched" and "online-first: s2 2017, crossref 2020" in rec["detail"]
    assert rec["fields"]["year"] == "2020"


def test_carter_year_gap_without_the_doi_is_a_kept_conflict(workdir):
    run(workdir, _carter_case(workdir, None))
    rec = one_record(workdir)
    assert rec["outcome"] == "conflict" and rec["fields"]["year"] == "2017"


def test_el_kassar_title_hit_ranks_by_the_folded_surname():
    t = "The Place of Intellectual Self-Trust in Theories of Epistemic Advantages"
    hits = [("crossref", cr(t, 2020, family="El Kassar", given="Nadja", doi="10.1111/josp.12300"))]
    chosen, why = rv.choose_hit(hits, {"title": t, "author": "Kassar", "year": "2020"})
    assert why is None and chosen[0] == "crossref"
    assert rv._same_surname is rv.bib_build._same_surname


def _philpapers(workdir, title):
    f = search_file(workdir, "philpapers_1_q1.json", [
        {"title": title, "url": "https://philpapers.org/rec/TANEAA-3",
         "philpapers_id": "TANEAA", "snippet": "This chapter argues ...", "page_age": None}],
        source="philpapers_via_brave")
    candidates(workdir, [ptr(f, 0, "philpapers")])


TANESINI = "Alessandra Tanesini, Intellectual Autonomy and Its Vices"


def test_philpapers_name_title_resolves_by_the_name(workdir):
    _philpapers(workdir, TANESINI)
    hit = s2("T1", "Intellectual Autonomy and Its Vices", 2021,
             authors=("Alessandra Tanesini",), venue=None)
    fake = Fake(hits={"Intellectual Autonomy and Its Vices": [("s2", hit)]})
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["fields"]["title"] == "Intellectual Autonomy and Its Vices"
    assert rec["fields"]["author"] == "Alessandra Tanesini"
    assert [c for c in fake.calls if c[0] == "title_search"] == [
        ("title_search", TANESINI), ("title_search", "Intellectual Autonomy and Its Vices")]


def test_philpapers_name_title_needs_the_name_s_surname(workdir):
    _philpapers(workdir, TANESINI)
    hit = s2("T1", "Intellectual Autonomy and Its Vices", 2021, authors=("Jane Smith",))
    run(workdir, Fake(hits={"Intellectual Autonomy and Its Vices": [("s2", hit)]}))
    drop = one_drop(workdir)
    assert drop["outcome"] == "no_match" and TANESINI in drop["detail"]


GUNN = "Hanna Gunn, Filter bubbles, Echo Chambers, and Online Communities"
GUNN_REAL = "Filter bubbles, echo chambers, online communities"   # measured, run 3


def test_philpapers_name_title_accepts_a_title_that_differs_by_small_words(workdir):
    _philpapers(workdir, GUNN)
    hit = s2("G1", GUNN_REAL, 2021, authors=("Hanna Gunn",), venue=None)
    run(workdir, Fake(hits={"Filter bubbles, Echo Chambers, and Online Communities":
                            [("s2", hit)]}))
    assert one_record(workdir)["fields"]["title"] == GUNN_REAL


def test_a_near_title_still_needs_the_name_s_surname(workdir):
    _philpapers(workdir, GUNN)
    hit = s2("G1", GUNN_REAL, 2021, authors=("Jane Smith",))
    run(workdir, Fake(hits={"Filter bubbles, Echo Chambers, and Online Communities":
                            [("s2", hit)]}))
    assert one_drop(workdir)["outcome"] == "no_match"


def test_near_titles_count_only_when_asked():
    hit = ("s2", s2("B1", "Recommended Selves: Authenticity and Algorithmic Filtering",
                    2025, authors=("Etienne Brown",)))
    hint = {"title": "Recommended Selves: Authenticity in Algorithmic Filtering",
            "author": "Brown"}
    assert rv.choose_hit([hit], hint)[0] is None
    assert rv.choose_hit([hit], hint, near=True)[0] == hit
    # a different content word is not near
    other = {"title": "Recommended Selves: Authenticity in Algorithmic Ranking", "author": "Brown"}
    assert rv.choose_hit([hit], other, near=True)[0] is None


def test_philpapers_name_title_keeps_the_one_work_rule(workdir):
    _philpapers(workdir, TANESINI)
    hits = [("s2", s2("T1", "Intellectual Autonomy and Its Vices", 2021,
                      authors=("Alessandra Tanesini",))),
            ("s2", s2("T2", "Intellectual Autonomy and Its Vices", 2019,
                      authors=("Alessandra Tanesini",)))]
    run(workdir, Fake(hits={"Intellectual Autonomy and Its Vices": hits}))
    assert one_drop(workdir)["outcome"] == "insufficient_identity"


def test_philpapers_name_title_outage_is_pending(workdir):
    _philpapers(workdir, TANESINI)
    fake = Fake(skip=())
    calls = {"n": 0}
    orig = fake.title_search

    def search(title, year=None, author=None, *, skipped=None, rejected=None):
        calls["n"] += 1
        if calls["n"] == 2 and skipped is not None:
            skipped.append(LookupUnavailable("s2", "down"))
        return orig(title, year, author, skipped=None, rejected=rejected)
    fake.title_search = search
    out = run(workdir, fake)
    assert out["status"] == "partial" and out["unavailable"] == ["s2"]


@pytest.mark.parametrize("title,want", [
    (TANESINI, ("Intellectual Autonomy and Its Vices", "Tanesini")),
    ("J. Carter, Intellectual autonomy, epistemic dependence and cognitive enhancement",
     ("Intellectual autonomy, epistemic dependence and cognitive enhancement", "Carter")),
    ("Nadja El Kassar, Epistemische Ungerechtigkeiten in und durch Algorithmen",
     ("Epistemische Ungerechtigkeiten in und durch Algorithmen", "Kassar")),
    ("Freedom, Responsibility and Agency", None),           # one word before the comma
    ("Free Will, Fate and Luck", ("Fate and Luck", "Will")),  # residual: two capitalized words
    ("Kant 1785, Groundwork", None),                         # a digit
    ("the Moral Law, Again", None),                          # not capitalized
    ("Ann Bea Cee Dee Eff, Title", None),                    # five words
    # several authors, the last two joined by " & " (measured, run 3)
    ("Russell McPhee & Damian Cox, Intellectual autonomy as the aim of critical thinking",
     ("Intellectual autonomy as the aim of critical thinking", "McPhee")),
    ("Pii Telakivi, Tomi Kokkonen, Raul Hakli & Pekka Mäkelä, AI-Extended Moral Agency?",
     ("AI-Extended Moral Agency?", "Telakivi")),
    ("E. F. Risko, M. O. Kelly, P. Patel & C. Gaspar, Offloading memory leaves us "
     "vulnerable to memory manipulation",
     ("Offloading memory leaves us vulnerable to memory manipulation", "Risko")),
    ("Theo Araujo, Natali Helberger, Sanne Kruikemeier & Claes H. de Vreese, In AI we "
     "trust? Perceptions about automated decision-making by artificial intelligence",
     ("In AI we trust? Perceptions about automated decision-making by artificial "
      "intelligence", "Araujo")),
    ("Jonathan Matheson & Kirk Lougheed (eds.), Epistemic Autonomy",
     ("Epistemic Autonomy", "Matheson")),
    ("Paul Smart, Robert Clowes & Andy Clark, ChatGPT, extended: large language models "
     "and the extended mind",
     ("ChatGPT, extended: large language models and the extended mind", "Smart")),
    ("Uwe Peters, Science & Society", ("Science & Society", "Peters")),  # "&" in the title
    ("Fate & Luck, Again", None),                            # one-word names
])
def test_name_title_split(title, want):
    assert rv._name_title(title) == want


def test_a_crossref_alias_doi_still_tells_the_doi_names_another_work(workdir):
    # CrossRef resolves the asked DOI to its canonical one, another title.
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001)])
    candidates(workdir, [ptr(f, "P1")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001, doi="10.1/alias")},
                cr_doi={"10.1/alias": cr("Fate and Luck", 2001, family="Jones",
                                         doi="10.1/canonical")},
                abstract=(None, None))
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["outcome"] == "conflict" and "doi" not in rec["fields"]
    assert ("crossref_by_doi", "10.1/alias") in fake.calls


def test_verify_version_is_current():
    assert rv.VERIFY_VERSION == 21


def test_a_record_names_its_own_source(workdir):
    # The own source, not CrossRef's or a helper's: Merge's `source_id`
    # (PL-70 provenance) reads this field, never the order of `raw`.
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001, doi="10.1/x")])
    candidates(workdir, [ptr(f, "P1")])
    run(workdir, Fake(s2={"P1": s2("P1", "Free Will", 2001, doi="10.1/x")},
                      cr_doi={"10.1/x": cr("Free Will", 2001)}))
    rec = one_record(workdir)
    assert rec["source"] == "s2" and set(rec["raw"]) == {"s2", "crossref"}


# The "Name, Title" retry after phillit-service run 8aee228e74da405c: four
# PhilPapers works the retry dropped although the databases have them.

MATHESON = ("Jonathan Matheson & Valerie Joly Chock, Silencing, Epistemic Injustice, "
            "and Epistemic Paternalism")
MATHESON_T = "Silencing, Epistemic Injustice, and Epistemic Paternalism"


def test_philpapers_retry_accepts_a_hit_that_lists_another_named_author_first(workdir):
    _philpapers(workdir, MATHESON)
    hit = oa("W1", "Silencing, Epistemic Injustice, And Epistemic Paternalism", 2020,
             authors=("Valerie Joly Chock", "Jonathan Matheson"), venue=None)
    run(workdir, Fake(hits={MATHESON_T: [("openalex", hit)]}))
    assert one_record(workdir)["fields"]["author"].startswith("Valerie Joly Chock")


def test_philpapers_retry_two_sources_in_another_author_order_are_one_work(workdir):
    _philpapers(workdir, MATHESON)
    doi = "10.1/sil"
    hits = [("s2", s2("S1", MATHESON_T, 2020, doi=doi, venue=None,
                      authors=("Jonathan Matheson", "Valerie Chock"))),
            ("openalex", oa("W1", MATHESON_T, 2020, doi=doi, venue=None,
                            authors=("Valerie Chock", "Jonathan Matheson")))]
    run(workdir, Fake(hits={MATHESON_T: hits}))
    rec = one_record(workdir)
    assert rec["fields"]["title"] == MATHESON_T
    assert rec["fields"]["author"].startswith("Jonathan Matheson")       # s2 preferred


def test_philpapers_retry_another_author_order_without_a_doi_is_one_work():
    # No shared DOI: only `_same_people` can join the pair, so this isolates it.
    a = ("s2", {"paperId": "S1"}, {"title": MATHESON_T, "year": "2020",
                                   "authors": ["Jonathan Matheson", "Valerie Chock"]})
    b = ("openalex", {"openalex_id": "W1"}, {"title": MATHESON_T, "year": "2020",
                                              "authors": ["Valerie Chock", "Jonathan Matheson"]})
    assert rv._one_work(a, b, any_author=True)


def _solo_and_co_authored(co=("Valerie Chock", "Jonathan Matheson")):
    return [("s2", s2("S1", MATHESON_T, 2020, venue=None, authors=("Jonathan Matheson",))),
            ("openalex", oa("W1", MATHESON_T, 2020, venue=None, authors=co))]


def test_philpapers_retry_prefers_the_record_that_names_both_authors(workdir):
    _philpapers(workdir, MATHESON)
    run(workdir, Fake(hits={MATHESON_T: _solo_and_co_authored()}))
    assert one_record(workdir)["fields"]["author"].startswith("Valerie Chock")


@pytest.mark.parametrize("co", [("Valerie Chock", "Jonathan Matheson"),
                                ("Jonathan Matheson", "Valerie Chock")])
def test_philpapers_retry_a_solo_and_a_co_authored_record_are_two_works(workdir, co):
    # One PhilPapers name: both records share it, so they rank equal and
    # are not the same people, whichever author comes first.
    _philpapers(workdir, f"Jonathan Matheson, {MATHESON_T}")
    run(workdir, Fake(hits={MATHESON_T: _solo_and_co_authored(co)}))
    drop = one_drop(workdir)
    assert drop["outcome"] == "insufficient_identity"
    assert f"retried {MATHESON_T!r} by Matheson" in drop["detail"]


def test_same_people_folds_compound_surnames():
    # PL-80: CrossRef's family "Joly Chock" is OpenAlex's last word "Chock".
    oa = {"authors": ["Rebecca Joly Chock", "Jonathan Matheson"]}
    cr = {"authors": ["Matheson, Jonathan", "Joly Chock, Rebecca"]}
    assert rv._same_people(oa, cr) and rv._same_people(cr, oa)


def test_one_work_compound_needs_the_equal_title():
    a = ("s2", {"paperId": "p1"}, {"title": "Trust", "year": "2023",
                                   "authors": ["Rebecca Joly Chock"]})
    b = ("openalex", {"openalex_id": "W1"}, {"title": "Trust and Testimony", "year": "2023",
                                              "authors": ["Joly Chock, Rebecca"]})
    assert not rv._one_work(a, b)
    # Two-word titles pass authors_agree_same_title's one-word guard, so
    # only _one_work's own title check keeps these apart.
    a[2]["title"], b[2]["title"] = "Trust Matters", "Trust and Testimony"
    assert not rv._one_work(a, b)


def test_one_work_folds_compound_first_author():
    t = "Epistemic Trespassing and Expertise"
    a = ("s2", {"paperId": "p1"}, {"title": t, "year": "2023",
                                   "authors": ["Rebecca Joly Chock"]})
    b = ("openalex", {"openalex_id": "W1"}, {"title": t, "year": "2023",
                                              "authors": ["Joly Chock, Rebecca"]})
    assert rv._one_work(a, b)


ELLING_T = ("Reconstructing the distorted experience of oppression: "
            "Hermeneutical injustice and ideology")


def test_one_work_one_doi_despite_online_first_year():
    # Measured (2026-12-03 test run): CrossRef dates Elling 2022, S2 and
    # OpenAlex 2021; all three carry one DOI, and the year rule called them
    # three works.
    d = "10.1111/1467-8675.12576"
    a = ("crossref", {"DOI": d}, {"title": ELLING_T, "year": "2022", "doi": d,
                                  "authors": ["Elling, Eskil"]})
    b = ("s2", {"paperId": "p1"}, {"title": ELLING_T, "year": "2021", "doi": d,
                                   "authors": ["Eskil Elling"]})
    assert rv._one_work(a, b) and rv._one_work(a, b, any_author=True)
    hits = [("crossref", cr(ELLING_T, "2022", family="Elling",
                                          given="Eskil", doi=d)),
            ("s2", s2("p1", ELLING_T, 2021, authors=("Eskil Elling",), doi=d)),
            ("openalex", oa("W1", ELLING_T, 2021, authors=("Eskil Elling",), doi=d))]
    hint = {"title": ELLING_T, "author": "Elling", "names": ["Elling"]}
    assert rv.choose_hit(hits, hint, near=True)[0] is not None
    assert rv.choose_hit(hits, {"title": ELLING_T, "author": "Elling"})[0] is not None


def test_one_work_one_doi_despite_an_institution_coauthor():
    # Measured: OpenAlex adds "Southwestern Philosophical Society" as
    # a co-author of McWilliams's paper; the rosters differ, the DOI is one.
    t = "Testimonial Withdrawal and The Ontology of Testimonial Injustice"
    d = "10.5840/swphilreview202440114"
    s2 = ("s2", {"paperId": "p1"}, {"title": t, "year": "2024", "doi": d,
                                    "authors": ["Emily C. McWilliams"]})
    oa_ = ("openalex", {"openalex_id": "W1"}, {
        "title": t, "year": "2024", "doi": d.upper(),
        "authors": ["Emily C. McWilliams", "Southwestern Philosophical Society"]})
    assert rv._one_work(s2, oa_, any_author=True)


def test_one_doi_never_joins_two_titles_and_two_dois_stay_two_works():
    d = "10.1111/1467-8675.12576"
    a = ("s2", {"paperId": "p1"}, {"title": ELLING_T, "year": "2021", "doi": d,
                                   "authors": ["Eskil Elling"]})
    b = ("openalex", {"openalex_id": "W1"}, {"title": "Ideology", "year": "2021", "doi": d,
                                              "authors": ["Eskil Elling"]})
    assert not rv._one_work(a, b)
    c = ("openalex", {"openalex_id": "W1"}, {"title": ELLING_T, "year": "2021",
                                              "doi": "10.1/other",
                                              "authors": ["Eskil Elling"]})
    assert not rv._one_work(a, c)


def test_one_doi_does_not_join_a_same_source_book_and_chapter():
    # A provider can copy a book's DOI onto its chapter of the same title.
    t, d = "The Logic of Justice", "10.1/book"
    book = ("s2", s2("book-1", t, 2022, authors=("Ada Rivera",), doi=d))
    chapter = ("s2", s2("chapter-1", t, 2022, authors=("Ada Rivera",), doi=d))
    for hits in ([book, chapter], [chapter, book]):
        assert rv.choose_hit(hits, {"title": t, "author": "Rivera"})[0] is None


def test_one_doi_in_the_retry_still_needs_the_same_humans():
    # A reply with a second human author carrying its target's DOI.
    t, d = "Testimonial Authority", "10.1/target"
    art = ("s2", {"paperId": "p1"}, {"title": t, "year": "2024", "doi": d,
                                     "authors": ["Ada Rivera"]})
    reply = ("openalex", {"openalex_id": "W1"}, {"title": t, "year": "2024", "doi": d,
                                                  "authors": ["Bruno Chen", "Ada Rivera"]})
    assert not rv._one_work(art, reply, any_author=True)
    only_bodies = ("openalex", {"openalex_id": "W2"}, {
        "title": t, "year": "2024", "doi": d, "authors": ["Southwestern Philosophical Society"]})
    nobody = ("crossref", {"DOI": d}, {"title": t, "year": "2024", "doi": d,
                                       "authors": ["Philosophy Department"]})
    assert not rv._one_work(only_bodies, nobody, any_author=True)


def test_one_doi_forgives_the_year_across_sources_only_and_a_doiless_hit_still_vetoes():
    d = "10.1080/09515089.2022.2156333"
    t = "Epistemic injustice in psychiatric research and practice"
    a = ("s2", {"paperId": "p1"}, {"title": t, "year": "2022", "doi": d,
                                   "authors": ["I. Kidd"]})
    b = ("crossref", {"DOI": d}, {"title": t, "year": "2025", "doi": d,
                                  "authors": ["Kidd, Ian James"]})
    assert rv._one_work(a, b)
    c = ("s2", {"paperId": "p2"}, {"title": t, "year": "2025", "doi": d,
                                   "authors": ["I. Kidd"]})
    assert not rv._one_work(a, c)
    e = "10.1111/1467-8675.12576"
    for year in (2019, 2021):
        hits = [("crossref", cr(ELLING_T, "2022", family="Elling", given="Eskil", doi=e)),
                ("s2", s2("p1", ELLING_T, 2021, authors=("Eskil Elling",), doi=e)),
                ("openalex", oa("W1", ELLING_T, year, authors=("Eskil Elling",)))]
        assert rv.choose_hit(hits, {"title": ELLING_T, "author": "Elling"})[0] is None


def test_one_doi_keeps_the_first_author_rule_and_a_surname_that_names_a_body():
    t, d = "Testimonial Authority", "10.1/TARGET"
    a = ("s2", {"paperId": "p1"}, {"title": t, "year": "2021", "doi": d.lower(),
                                   "authors": ["Ada Rivera"]})
    b = ("crossref", {"DOI": d}, {"title": t, "year": "2022", "doi": d,
                                  "authors": ["Chen, Bruno"]})
    assert not rv._one_work(a, b)
    c = ("crossref", {"DOI": d}, {"title": t, "year": "2022", "doi": d,
                                  "authors": ["Rivera, Ada"]})
    assert rv._one_work(a, c)
    for person in ("Robert Center", "Mildred Council", "Ann College", "Jo School"):
        two = ("openalex", {"openalex_id": "W1"}, {"title": t, "year": "2021", "doi": d,
                                                    "authors": ["Ada Rivera", person]})
        assert not rv._one_work(a, two, any_author=True)


def test_the_retry_joins_one_doi_with_an_institution_coauthor():
    t = "Testimonial Withdrawal and The Ontology of Testimonial Injustice"
    d = "10.5840/swphilreview202440114"
    hits = [("s2", s2("p1", t, 2024, authors=("Emily C. McWilliams",), doi=d)),
            ("openalex", oa("W1", t, 2024, doi=d, authors=(
                "Emily C. McWilliams", "Southwestern Philosophical Society")))]
    hint = {"title": t, "author": "McWilliams", "names": ["McWilliams"]}
    assert rv.choose_hit(hits, hint, near=True)[0] is not None


def test_owns_doi_compound_surname_and_author_order():
    t = "Epistemic Trespassing and Expertise"
    cr = {"title": t, "authors": ["Matheson, Jonathan", "Joly Chock, Rebecca"]}
    assert rv._owns_doi({"title": t, "authors": ["Rebecca Joly Chock", "Jonathan Matheson"]}, cr)
    assert rv._owns_doi({"title": t, "authors": ["Kristin Gonzales Rose"]},
                        {"title": t, "authors": ["Gonzales Rose, Kristin"]})
    assert not rv._owns_doi({"title": t, "authors": ["Ann Lee", "Bob Smith"]}, cr)
    assert not rv._owns_doi({"title": t, "authors": ["Anna Rose"]},
                            {"title": t, "authors": ["Gonzales Rose, Kristin"]})
    assert not rv._owns_doi({"title": t, "authors": ["Rebecca Chock", "Ann Matheson"]}, cr)


def test_repeated_surnames_pair_off_one_to_one():
    three = {"authors": ["Zoe Smith", "Ann Lee", "Bob Lee"]}
    two = {"authors": ["Ann Lee", "Zoe Smith"]}
    assert not rv._same_people(three, two) and not rv._same_people(two, three)
    assert rv._same_people(two, {"authors": ["Zoe Smith", "Ann Lee"]})
    assert rv._shared_names({"authors": ["Ann Lee"]}, ["Lee", "Lee"]) == 1
    assert rv._shared_names(three, ["Lee", "Lee"]) == 2


def test_the_retry_searches_by_the_first_named_author(workdir):
    _philpapers(workdir, MATHESON)
    hit = oa("W1", MATHESON_T, 2020, authors=("Valerie Chock", "Jonathan Matheson"), venue=None)
    fake = Fake(hits={MATHESON_T: [("openalex", hit)]})
    run(workdir, fake)
    assert one_record(workdir)["fields"]["title"] == MATHESON_T
    assert fake.search_authors[-1] == "Matheson"


def test_a_name_title_retry_needs_a_philpapers_hit(workdir):
    f = search_file(workdir, "s2_1_q1.json", [
        {"paperId": None, "title": MATHESON, "year": None, "authors": [], "doi": None}])
    candidates(workdir, [ptr(f, 0)])
    hit = oa("W1", MATHESON_T, 2020, authors=("Jonathan Matheson",), venue=None)
    fake = Fake(hits={MATHESON_T: [("openalex", hit)]})
    run(workdir, fake)
    assert one_drop(workdir)["outcome"] == "no_match"
    assert [c for c in fake.calls if c[0] == "title_search"] == [("title_search", MATHESON)]


def test_the_retry_searches_by_the_first_name_and_ranks_more_shared_names_higher():
    hint = {"title": MATHESON_T, "author": "Matheson", "names": ["Matheson", "Chock"]}
    one = ("openalex", oa("W1", MATHESON_T, 2020, authors=("Jonathan Matheson", "Ann Lee")))
    two = ("openalex", oa("W2", MATHESON_T, 2020, authors=("Valerie Chock", "Jonathan Matheson")))
    assert rv.choose_hit([one, two], hint, near=True)[0] == two


def test_choose_hit_in_the_retry_refuses_a_hit_without_a_named_author():
    hit = ("openalex", oa("W1", MATHESON_T, 2020, authors=("Jane Smith",)))
    hint = {"title": MATHESON_T, "author": "Matheson", "names": ["Matheson", "Chock"]}
    assert rv.choose_hit([hit], hint, near=True)[0] is None


def test_the_retry_falls_back_to_editors_for_an_edited_volume(workdir):
    _philpapers(workdir, "Jonathan Matheson & Kirk Lougheed (eds.), Epistemic Autonomy")
    hit = cr("Epistemic Autonomy", 2021, family=None, doi="10.4324/ea", kind="book")
    hit["editors"] = [{"family": "Matheson", "given": "Jonathan"},
                      {"family": "Lougheed", "given": "Kirk"}]
    run(workdir, Fake(hits={"Epistemic Autonomy": [("crossref", hit)]}))
    assert one_record(workdir)["fields"]["title"] == "Epistemic Autonomy"


def test_philpapers_retry_accepts_a_reversed_name_through_the_co_author(workdir):
    title = ("Carel Havi & Ian James Kidd, Institutional Opacity, Epistemic "
             "Vulnerability, and Institutional Testimonial Justice")
    t = "Institutional Opacity, Epistemic Vulnerability, and Institutional Testimonial Justice"
    _philpapers(workdir, title)
    hit = s2("H1", t, 2021, authors=("Havi Carel", "Ian James Kidd"), venue=None)
    run(workdir, Fake(hits={t: [("s2", hit)]}))
    assert one_record(workdir)["fields"]["title"] == t


def test_philpapers_retry_still_needs_a_named_author_among_the_hit_s_authors(workdir):
    _philpapers(workdir, MATHESON)
    hit = oa("W1", MATHESON_T, 2020, authors=("Jane Smith", "Ann Jones"), venue=None)
    run(workdir, Fake(hits={MATHESON_T: [("openalex", hit)]}))
    drop = one_drop(workdir)
    assert drop["outcome"] == "no_match"
    assert f"retried {MATHESON_T!r} by Matheson, Chock" in drop["detail"]


def test_another_first_author_is_still_refused_outside_the_retry():
    hit = ("openalex", oa("W1", MATHESON_T, 2020,
                          authors=("Valerie Joly Chock", "Jonathan Matheson")))
    assert rv.choose_hit([hit], {"title": MATHESON_T, "author": "Matheson"})[0] is None


def test_philpapers_retry_ignores_a_chapter_number_on_the_record_title(workdir):
    _philpapers(workdir, "Shannon Dea, On Silence: Student Refrainment From Speech")
    hit = oa("W1", "14 On Silence: Student Refrainment from Speech", 2021,
             authors=("Shannon Dea",), venue=None)
    run(workdir, Fake(hits={"On Silence: Student Refrainment From Speech": [("openalex", hit)]}))
    # Accepted residual: the record's title keeps its chapter number.
    assert one_record(workdir)["fields"]["title"] == "14 On Silence: Student Refrainment from Speech"


def test_philpapers_retry_accepts_a_trailing_parenthetical_on_the_record_title(workdir):
    _philpapers(workdir, "Federico Luzzi, Testimonial Injustice Without Credibility Deficit")
    hit = s2("L1", "Testimonial Injustice Without Credibility Deficit (or Excess)", 2016,
             authors=("Federico Luzzi",), venue=None)
    run(workdir, Fake(hits={"Testimonial Injustice Without Credibility Deficit":
                            [("s2", hit)]}))
    assert one_record(workdir)["fields"]["title"] == \
        "Testimonial Injustice Without Credibility Deficit (or Excess)"


@pytest.mark.parametrize("record_title", [
    "14 On Silence: Student Refrainment from Speech",
    "On Silence: Student Refrainment from Speech (and Its Uses)",
    "3 On Silence: Student Refrainment from Speech (and Its Uses)",
])
def test_the_chapter_number_and_parenthetical_count_only_in_the_retry(record_title):
    hit = ("s2", s2("D1", record_title, 2021, authors=("Shannon Dea",)))
    hint = {"title": "On Silence: Student Refrainment From Speech", "author": "Dea"}
    assert rv.choose_hit([hit], hint)[0] is None
    assert rv.choose_hit([hit], {**hint, "names": ["Dea"]}, near=True)[0] == hit


@pytest.mark.parametrize("record_title", [
    "On Silence: Student Refrainment from Speech (Erratum)",
    "On Silence: Student Refrainment from Speech (Book Review)",
    "On Silence: Student Refrainment from Speech (Reply to Critics)",
    "On Silence: Student Refrainment from Speech (Part II)",
    "On Silence: Student Refrainment from Speech (2nd edition)",
    "On Silence: Student Refrainment from Speech (Correction)",
    "On Silence: Student Refrainment from Speech (Critical Notice)",
    "On Silence: Student Refrainment from Speech (Expanded)",
    "2019 On Silence: Student Refrainment from Speech",          # a year, not a chapter
])
def test_another_work_s_marks_are_never_dropped(record_title):
    hit = ("s2", s2("D1", record_title, 2021, authors=("Shannon Dea",)))
    hint = {"title": "On Silence: Student Refrainment From Speech", "author": "Dea",
            "names": ["Dea"]}
    assert rv.choose_hit([hit], hint, near=True)[0] is None


def test_a_parenthetical_does_not_cover_another_content_word():
    hit = ("s2", s2("L1", "Testimonial Injustice Without Credibility Excess (or Deficit)",
                    2016, authors=("Federico Luzzi",)))
    hint = {"title": "Testimonial Injustice Without Credibility Deficit",
            "author": "Luzzi", "names": ["Luzzi"]}
    assert rv.choose_hit([hit], hint, near=True)[0] is None


def test_name_list_keeps_every_author():
    assert rv._name_list(MATHESON) == (MATHESON_T, ["Jonathan Matheson", "Valerie Joly Chock"])
    assert rv._name_list("Jonathan Matheson & Kirk Lougheed (eds.), Epistemic Autonomy") == \
        ("Epistemic Autonomy", ["Jonathan Matheson", "Kirk Lougheed"])


# ------------------------------------------- the pointed work, not another one


def test_a_record_fetched_by_the_hints_doi_must_carry_its_title(workdir):
    # S2's Chen record carries Jiang's DOI: the DOI's owner is not the pointed work.
    f = search_file(workdir, "cr_1_a.json", [{"doi": "10.1/jiang", "title": "Chen's Paper"}])
    candidates(workdir, [ptr(f, 0, "crossref")])
    fake = Fake(openalex={"10.1/jiang": oa("W9", "Jiang's Paper", 2025, doi="10.1/jiang")},
                cr_doi={"10.1/jiang": cr("Jiang's Paper", 2025, doi="10.1/jiang")},
                hits={"Chen's Paper": [("s2", s2("P1", "Chen's Paper", 2026))]})
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["fields"]["title"] == "Chen's Paper"
    assert rec["fields"].get("doi") != "10.1/jiang"


def test_a_title_hit_by_another_author_is_not_the_work():
    hint = {"title": "Free Will", "author": "Williams"}
    chosen, why = rv.choose_hit([("s2", s2("P1", "Free Will", 2001, authors=("Thomas Nagel",)))],
                                hint)
    assert chosen is None and why[0] == "no_match"
    chosen, _ = rv.choose_hit([("s2", s2("P1", "Free Will", 2001, authors=("Thomas Nagel",))),
                               ("s2", s2("P2", "Free Will: An Essay", 2001,
                                         authors=("Bernard Williams",)))], hint)
    assert chosen[1]["paperId"] == "P2"


def test_a_doi_only_the_hint_named_drives_no_abstract_lookup(workdir):
    f = search_file(workdir, "cr_1_a.json", [{"doi": "10.1/bad", "title": "Free Will"}])
    candidates(workdir, [ptr(f, 0, "crossref")])
    fake = Fake(hits={"Free Will": [("s2", s2("P1", "Free Will", 2001))]},
                abstract=("An abstract of some length for the test.", "s2"))
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["outcome"] == "source_only" and "doi" not in rec["fields"]
    assert all(kw.get("doi") is None for kw in fake.abstract_kw)


def test_two_works_sharing_a_doi_are_kept_apart(workdir):
    f = search_file(workdir, "s2_1_a.json", [
        s2("P1", "Chen's Paper", 2026, authors=("Li Chen",), doi="10.1/shared"),
        s2("P2", "Jiang's Paper", 2025, authors=("Wei Jiang",), doi="10.1/shared")])
    candidates(workdir, [ptr(f, 0), ptr(f, 1)])
    fake = Fake(s2={"P1": s2("P1", "Chen's Paper", 2026, authors=("Li Chen",), doi="10.1/shared"),
                    "P2": s2("P2", "Jiang's Paper", 2025, authors=("Wei Jiang",),
                             doi="10.1/shared")})
    run(workdir, fake)
    v = verified(workdir)
    assert sorted(r["fields"]["title"] for r in v["records"]) == ["Chen's Paper", "Jiang's Paper"]
    # Neither is CrossRef-matched: the disputed DOI and any abstract by it go.
    assert all("doi" not in r["fields"] and r["abstract"] is None for r in v["records"])


def test_a_doi_split_compares_every_member_whatever_the_order(workdir):
    recs = [s2("A", "Chen's Paper", 2026, authors=("Li Chen",), doi="10.1/x"),
            s2("B", "Jiang's Paper", 2025, authors=("Wei Jiang",), doi="10.1/x"),
            s2("C", "Jiang's Paper: A Study", 2025, authors=("Wei Jiang",), doi="10.1/x")]
    f = search_file(workdir, "s2_1_a.json", recs)
    candidates(workdir, [ptr(f, 0), ptr(f, 1), ptr(f, 2)])
    run(workdir, Fake(s2={r["paperId"]: r for r in recs}))
    v = verified(workdir)
    assert sorted(len(r["pointers"]) for r in v["records"]) == [1, 2]


def test_a_doi_fetched_record_by_another_first_author_is_not_the_work(workdir):
    f = search_file(workdir, "cr_1_a.json", [{"doi": "10.1/smith", "title": "Introduction",
                                              "authors": [{"family": "Jones", "given": "Ann"}]}])
    candidates(workdir, [ptr(f, 0, "crossref")])
    fake = Fake(openalex={"10.1/smith": oa("W1", "Introduction", 2018, authors=("John Smith",),
                                           doi="10.1/smith")},
                cr_doi={"10.1/smith": cr("Introduction", 2018, doi="10.1/smith")})
    run(workdir, fake)
    v = verified(workdir)
    assert not any(r["fields"].get("doi") == "10.1/smith" for r in v["records"])


@pytest.mark.parametrize("name,latin", [("Smith", True), ("Sørensen", True), ("Łukasiewicz", True),
                                        ("邓", False), ("J. 邓", False), ("", False)])
def test_latin_needs_every_letter_latin(name, latin):
    assert rv._latin(name) is latin


def test_a_same_title_conflict_by_another_first_author_drops_its_doi(workdir):
    # A generic title: Jones's record carries the DOI of Smith's "Introduction".
    f = search_file(workdir, "s2_1_a.json", [s2("J1", "Introduction", 2020)])
    candidates(workdir, [ptr(f, "J1")])
    fake = Fake(s2={"J1": s2("J1", "Introduction", 2020, authors=("Ann Jones",),
                             doi="10.1/smith")},
                cr_doi={"10.1/smith": cr("Introduction", 2018, family="Smith",
                                         doi="10.1/smith")},
                abstract=(None, None))
    run(workdir, fake)
    rec = one_record(workdir)
    assert rec["outcome"] == "conflict" and "doi" not in rec["fields"]
    assert all(kw.get("doi") != "10.1/smith" for kw in fake.abstract_kw)


def test_an_organization_listed_as_author_is_not_a_person():
    luzzi = {"authors": ["Federico Luzzi"]}
    assert rv._same_people({"authors": ["Luzzi, Federico", "{Philosophy Documentation Center}"]},
                           luzzi)
    assert not rv._same_people({"authors": ["Luzzi, Federico", "Ann Lee"]}, luzzi)


# -------------------------------------------------------------- citation counts


@pytest.mark.parametrize("raws, want", [
    ({"s2": {"citationCount": 7}}, 7),
    ({"openalex": {"cited_by_count": 9}}, 9),
    ({"s2": {"citationCount": 7}, "openalex": {"cited_by_count": 12}}, 12),
    ({"s2": {"citationCount": 30}, "openalex": {"cited_by_count": 12}}, 30),
    ({"s2": {"citationCount": 0}}, 0),
    ({"s2": {"title": "x"}, "crossref": {"doi": "10.1/x"}}, None),
    ({}, None),
    ({"s2": {"citationCount": "7"}}, None),
    ({"s2": {"citationCount": 7.5}}, None),
    ({"s2": {"citationCount": True}}, None),
    ({"s2": {"citationCount": -1}}, None),
    ({"s2": {"citationCount": "x"}, "openalex": {"cited_by_count": 4}}, 4),
    ({"s2": None}, None),
])
def test_citation_count(raws, want):
    assert rv.citation_count(raws) == want


def _counted_s2(pid, count, **kw):
    return {**s2(pid, "Free Will", 2001, doi="10.1/x", **kw), "citationCount": count}


def test_a_record_carries_its_count_and_the_day_verify_built_it(workdir):
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001, doi="10.1/x")])
    candidates(workdir, [ptr(f, "P1")])
    fake = Fake(s2={"P1": _counted_s2("P1", 41)}, cr_doi={"10.1/x": cr("Free Will", 2001)})
    run(workdir, fake, today=lambda: "2026-12-05")
    rec = one_record(workdir)
    assert (rec["cited_by"], rec["cited_by_as_of"]) == (41, "2026-12-05")


def test_a_record_without_a_count_has_none(workdir):
    f = search_file(workdir, "s2_1_a.json", [s2("P1", "Free Will", 2001, doi="10.1/x")])
    candidates(workdir, [ptr(f, "P1")])
    fake = Fake(s2={"P1": s2("P1", "Free Will", 2001, doi="10.1/x")},
                cr_doi={"10.1/x": cr("Free Will", 2001)})
    run(workdir, fake, today=lambda: "2026-12-05")
    rec = one_record(workdir)
    assert (rec["cited_by"], rec["cited_by_as_of"]) == (None, None)


def test_the_date_of_a_resolved_candidate_survives_a_resume(workdir):
    f = search_file(workdir, "s2_1_a.json",
                    [s2("P1", "Free Will", 2001), s2("P2", "Fate", 2003)])
    candidates(workdir, [ptr(f, "P1"), ptr(f, "P2")])
    fake = Fake(s2={"P1": {**s2("P1", "Free Will", 2001), "citationCount": 3},
                    "P2": {**s2("P2", "Fate", 2003), "citationCount": 4}})
    out = run(workdir, fake, until=0.0, today=lambda: "2026-12-05")
    assert out["status"] == "partial"
    run(workdir, fake, today=lambda: "2026-12-06")
    by = {r["key"]: r for r in verified(workdir)["records"]}
    assert by["smith2001free"]["cited_by_as_of"] == "2026-12-05"
    assert by["smith2003fate"]["cited_by_as_of"] == "2026-12-06"
    first = (workdir / R / "verified-1.json").read_bytes()
    run(workdir, fake, today=lambda: "2027-01-01")
    assert (workdir / R / "verified-1.json").read_bytes() == first


def test_a_web_record_has_no_count(workdir):
    url = "https://example.org/p"
    _capture(workdir, "web1.json", _script_capture(url, {"title": "A Post", "authors": [],
                                                         "date": None}))
    candidates(workdir, [{"stage": "web", "url": url, "capture": "web1.json", "why": "w"}])
    run(workdir, Fake(), today=lambda: "2026-12-05")
    rec = one_record(workdir)
    assert (rec["cited_by"], rec["cited_by_as_of"]) == (None, None)


# ----------------------------------------- CHOICE review-notice DOIs on books


def _choice(title, year, doi):
    # CrossRef's record at a CHOICE DOI (measured: Young 2011, Medina 2012).
    c = cr(title, year, family=None, doi=doi, container="Choice Reviews Online",
           publisher="American Library Association")
    c["page"] = doi.rsplit(".", 1)[1] + "-" + doi.rsplit(".", 1)[1]
    return c


YOUNG = "Responsibility for Justice"
YOUNG_CHOICE = "10.5860/choice.49-0546"


def test_choice_doi_is_a_review_notice_doi():
    assert rv.is_review_notice_doi(YOUNG_CHOICE)
    assert rv.is_review_notice_doi("https://doi.org/10.5860/CHOICE.50-6107")
    assert not rv.is_review_notice_doi("10.5860/crl.76.3.288")   # an ALA journal
    assert not rv.is_review_notice_doi(None) and not rv.is_review_notice_doi("")
    assert rv.is_review_notice_doi is rv.bib_build.is_review_notice_doi


def test_normalize_drops_a_review_notice_doi():
    rec = s2("e216", YOUNG, 2011, authors=("I. Young", "M. Nussbaum"), doi=YOUNG_CHOICE)
    assert rv.bib_build.normalize("s2", rec)["doi"] is None
    assert rv.bib_build.normalize("openalex", oa("W1", YOUNG, 2011, doi=YOUNG_CHOICE))["doi"] is None


def test_young_choice_doi_is_not_the_books_identity(workdir):
    # Case A: S2 gives the book the CHOICE DOI; CrossRef's record there has
    # no authors, so it "matched" and the book became an @article in Choice
    # Reviews Online. Now the notice is never asked by DOI, and a title
    # search that answers with the notice is no CrossRef record.
    rec = s2("e216", YOUNG, 2011, authors=("I. Young", "M. Nussbaum"), doi=YOUNG_CHOICE,
             venue="")
    f = search_file(workdir, "s2_1_q1.json", [rec])
    candidates(workdir, [ptr(f, "e216")])
    notice = _choice(YOUNG, 2011, YOUNG_CHOICE)
    fake = Fake(s2={"e216": rec}, cr_doi={YOUNG_CHOICE: notice}, cr_search={YOUNG: notice})
    run(workdir, fake)
    out = one_record(workdir)
    assert out["outcome"] == "source_only"
    assert "doi" not in out["fields"]
    assert "Choice" not in json.dumps(out["fields"])
    assert ("crossref_by_doi", YOUNG_CHOICE) not in fake.calls


def test_medina_choice_doi_gives_way_to_the_book(workdir):
    # Case B: by the CHOICE DOI CrossRef answered 2013 with no author, and
    # Verify kept S2's 2012 record on its own, carrying the notice's DOI
    # (the annotator then dropped it). Now the title search finds the book.
    t = "The Epistemology of Resistance"
    rec = s2("m12", t, 2012, authors=("José Medina",), doi="10.5860/choice.50-6107", venue="")
    f = search_file(workdir, "s2_1_q1.json", [rec])
    candidates(workdir, [ptr(f, "m12")])
    book = cr(t, 2012, family="Medina", given="José",
              doi="10.1093/acprof:oso/9780199929023.001.0001", kind="book",
              container="", publisher="Oxford University Press")
    run(workdir, Fake(s2={"m12": rec}, cr_search={t: book}))
    out = one_record(workdir)
    assert out["outcome"] == "matched"
    assert out["fields"]["doi"] == "10.1093/acprof:oso/9780199929023.001.0001"


def test_a_direct_choice_hint_is_never_asked_by_its_doi():
    rec = s2("e216", YOUNG, 2011, authors=("I. Young",), doi=YOUNG_CHOICE, venue="")
    fake = Fake(s2={"e216": rec}, cr_doi={YOUNG_CHOICE: _choice(YOUNG, 2011, YOUNG_CHOICE)})
    res = rv.resolve_candidate({"paperId": "e216", "doi": YOUNG_CHOICE, "title": YOUNG}, fake)
    assert res["outcome"] == "source_only"
    assert not any(YOUNG_CHOICE in str(k) for _, k in fake.calls)


def test_a_choice_container_answer_is_no_crossref_record(workdir):
    # Another DOI spelling must not let the notice match on title and year.
    rec = s2("e216", YOUNG, 2011, authors=("I. Young",), venue="")
    f = search_file(workdir, "s2_1_q1.json", [rec])
    candidates(workdir, [ptr(f, "e216")])
    run(workdir, Fake(s2={"e216": rec},
                      cr_search={YOUNG: _choice(YOUNG, 2011, "10.9999/odd.49-0546")}))
    assert one_record(workdir)["outcome"] == "source_only"


def test_a_choice_doi_answer_without_its_container_is_no_crossref_record(workdir):
    # The DOI guard alone: the notice with a blank container.
    rec = s2("e216", YOUNG, 2011, authors=("I. Young",), venue="")
    f = search_file(workdir, "s2_1_q1.json", [rec])
    candidates(workdir, [ptr(f, "e216")])
    notice = cr(YOUNG, 2011, family=None, doi=YOUNG_CHOICE, container="",
                publisher="American Library Association")
    run(workdir, Fake(s2={"e216": rec}, cr_search={YOUNG: notice}))
    out = one_record(workdir)
    assert out["outcome"] == "source_only" and "doi" not in out["fields"]
