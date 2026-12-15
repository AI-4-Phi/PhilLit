"""Tests for check_citations.py (PL-45: confirm a citation, check a .bib file).

Every lookup is faked (a `Fake` passed as `lookups`), except the outage
tests, which stub verify_paper's functions so record_lookup's own
classification and circuit breaker run."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
RESEARCH = ROOT / "skills" / "philosophy-research" / "scripts"
if str(RESEARCH) not in sys.path:
    sys.path.insert(0, str(RESEARCH))

import check_citations as cc  # noqa: E402
import record_lookup  # noqa: E402
import verify_paper  # noqa: E402
from record_lookup import LookupRejected, LookupUnavailable  # noqa: E402


# ------------------------------------------------------------- record shapes


def cr(title, year, authors=(("Smith", "Jane"),), doi="10.1/x", container="Mind",
       publisher="OUP", kind="article", year_basis="published-print", editors=()):
    return {"verified": True, "doi": doi, "title": title,
            "authors": [{"family": f, "given": g} for f, g in authors],
            "editors": [{"family": f, "given": g} for f, g in editors],
            "year": year, "year_basis": year_basis, "container_title": container,
            "series": "", "volume": "1", "issue": "2", "page": "3-4",
            "publisher": publisher, "type": "journal-article",
            "suggested_bibtex_type": kind}


def oa(title, year, authors=("Jane Smith",), doi=None, venue=None, publisher="OUP"):
    return {"openalex_id": "W1", "doi": doi, "title": title,
            "authors": [{"name": a} for a in authors], "publication_year": year,
            "source": ({"name": venue, "type": "journal", "publisher": publisher}
                       if venue else {"name": None, "type": "book", "publisher": publisher}),
            "biblio": None}


def s2(title, year, authors=("Jane Smith",), doi=None, venue="Mind"):
    return {"paperId": "p1", "title": title, "year": year,
            "authors": [{"name": a} for a in authors], "doi": doi,
            "venue": venue, "journal": {"name": venue} if venue else None,
            "publicationTypes": ["JournalArticle"]}


class Fake:
    """Answers from tables. `down` names functions that raise
    LookupUnavailable; `reject` ones that raise LookupRejected."""

    def __init__(self, *, by_doi=None, search=None, s2=None, openalex=None, down=(),
                 reject=()):
        self.by_doi = by_doi or {}
        self.search = search or {}
        self.s2 = s2 or {}
        self.openalex = openalex or {}
        self.down = set(down)
        self.reject = set(reject)
        self.calls = []

    def _gate(self, name, source):
        if name in self.down:
            raise LookupUnavailable(source, "down")
        if name in self.reject:
            raise LookupRejected(source, "rejected request (400)")

    def crossref_by_doi(self, doi):
        self.calls.append(("crossref_by_doi", doi))
        self._gate("crossref_by_doi", "crossref")
        return self.by_doi.get(doi.lower())

    def crossref_search(self, title, author=None, year=None):
        self.calls.append(("crossref_search", title, author, year))
        self._gate("crossref_search", "crossref")
        if (title, year) in self.search:
            return self.search[(title, year)]
        return self.search.get(title)

    def s2_title_search(self, title, year=None):
        self.calls.append(("s2_title_search", title, year))
        self._gate("s2_title_search", "s2")
        return list(self.s2.get(title, []))

    def openalex_title_search(self, title, year=None):
        self.calls.append(("openalex_title_search", title, year))
        self._gate("openalex_title_search", "openalex")
        return list(self.openalex.get(title, []))


def cite(title, author=None, year=None, doi=None, venue=None, **kw):
    return cc.cited_from_input({"title": title, "author": author, "year": year,
                                "doi": doi, "venue": venue, **kw})


def check(c, fake, fallback=True):
    return cc.check_one(c, lookups=fake, fallback=fallback)


def field(result, name):
    return next((d for d in result["differs"] if d["field"] == name), None)


TITLE = "Moral Luck and the Problem of Blame"


# ------------------------------------------------------------------ DOI path


def test_a_real_doi_of_another_work_is_doi_other_work():
    # Over half the cited title's words occur in the record's title: the
    # overlap test verify_paper --verify-metadata used would have passed it.
    other = cr("Moral Luck and the Problem of Free Will", "2001",
               authors=(("Jones", "Ann"),), doi="10.1/other")
    r = check(cite(TITLE, "Smith", "2001", doi="10.1/other"), Fake(by_doi={"10.1/other": other}))
    assert r["verdict"] == "doi_other_work"
    assert r["record"]["title"] == "Moral Luck and the Problem of Free Will"


def test_doi_other_work_reports_the_found_works_doi_as_a_correction():
    other = cr("Something Else Entirely", "2001", authors=(("Jones", "Ann"),), doi="10.1/other")
    right = cr(TITLE, "2001", doi="10.1/right")
    r = check(cite(TITLE, "Smith", "2001", doi="10.1/other"),
              Fake(by_doi={"10.1/other": other}, search={TITLE: right}))
    assert r["verdict"] == "doi_other_work"
    assert r["doi_correction"] == "10.1/right"


@pytest.mark.parametrize("year", ["1991", "2011"])
def test_a_real_doi_with_a_wrong_year_is_a_correction(year):
    rec = cr(TITLE, "2001")
    r = check(cite(TITLE, "Smith", year, doi="10.1/x"), Fake(by_doi={"10.1/x": rec}))
    assert r["verdict"] == "corrections"
    assert field(r, "year") == {"field": "year", "cited": year, "record": "2001",
                                "source": "crossref"}


def test_a_real_doi_with_a_wrong_venue_is_a_correction():
    rec = cr(TITLE, "2001", container="Mind")
    r = check(cite(TITLE, "Smith", "2001", doi="10.1/x", venue="Noûs"),
              Fake(by_doi={"10.1/x": rec}))
    assert r["verdict"] == "corrections"
    assert field(r, "venue")["record"] == "Mind"


def test_a_real_doi_with_a_wrong_coauthor_is_a_correction():
    rec = cr(TITLE, "2001", authors=(("Smith", "Jane"), ("Doe", "John")))
    c = cite(TITLE, year="2001", doi="10.1/x", authors=["Smith, Jane", "Roe, Richard"])
    r = check(c, Fake(by_doi={"10.1/x": rec}))
    assert r["verdict"] == "corrections"
    assert field(r, "authors") is not None
    assert field(r, "first_author") is None


def test_a_real_doi_and_title_with_a_wrong_first_author_is_a_correction():
    # The DOI and the exact title name the work only when the cited author's
    # work is nowhere to be found and the record agrees on year and venue.
    rec = cr(TITLE, "2001", authors=(("Smith", "Jane"),), container="Mind")
    fake = Fake(by_doi={"10.1/x": rec})
    r = check(cite(TITLE, "Brown", "2001", doi="10.1/x", venue="Mind"), fake)
    assert r["verdict"] == "corrections"
    assert field(r, "first_author")["record"].startswith("Smith")
    assert ("crossref_search", TITLE, "Brown", None) in fake.calls
    # No cited venue, or another year: the record may be another work.
    for c in (cite(TITLE, "Brown", "2001", doi="10.1/x"),
              cite(TITLE, "Brown", "2000", doi="10.1/x", venue="Mind")):
        r = check(c, Fake(by_doi={"10.1/x": rec}))
        assert r["verdict"] == "inconclusive"
        assert not r.get("differs")


def test_the_same_title_by_another_author_in_another_year_is_no_author_correction():
    # Clifford's "The Ethics of Belief" cited with the DOI of a later essay
    # of the same title by someone else.
    title = "The Ethics of Belief"
    rec = cr(title, "2018", authors=(("Chignell", "Andrew"),), doi="10.1/sep",
             container="Stanford Encyclopedia of Philosophy")
    r = check(cite(title, "Clifford", "1877", doi="10.1/sep", venue="Contemporary Review"),
              Fake(by_doi={"10.1/sep": rec}))
    assert r["verdict"] == "inconclusive"
    assert not r.get("differs")


def test_a_same_title_doi_by_another_author_points_to_the_cited_work_when_found():
    rec = cr(TITLE, "2001", authors=(("Smith", "Jane"),), doi="10.1/x")
    mine = cr(TITLE, "1999", authors=(("Brown", "Bob"),), doi="10.1/brown")
    r = check(cite(TITLE, "Brown", "1999", doi="10.1/x"),
              Fake(by_doi={"10.1/x": rec}, search={TITLE: mine}))
    assert r["verdict"] == "doi_other_work"
    assert r["doi_correction"] == "10.1/brown"
    assert r["found"]["doi"] == "10.1/brown"
    # The found record is audited (its DOI is the correction, not a field).
    assert "year" in r["same"] and field(r, "doi") is None
    # A hit carrying the cited DOI: the sources disagree about one record.
    same_doi = s2(TITLE, 1999, authors=("Bob Brown",), doi="10.1/x")
    r = check(cite(TITLE, "Brown", "1999", doi="10.1/x"),
              Fake(by_doi={"10.1/x": rec}, s2={TITLE: [same_doi]}))
    assert r["verdict"] == "inconclusive"


def test_an_author_correction_from_a_doi_needs_the_searches_to_have_answered():
    rec = cr(TITLE, "2001", authors=(("Smith", "Jane"),), container="Mind")
    r = check(cite(TITLE, "Brown", "2001", doi="10.1/x", venue="Mind"),
              Fake(by_doi={"10.1/x": rec}, down={"crossref_search"}))
    assert r["verdict"] == "could_not_check"
    assert not r.get("differs")


def test_a_subtitle_only_title_with_another_first_author_is_doi_other_work():
    # A reply titled as its target plus a subtitle, by someone else.
    rec = cr(TITLE + ": A Reply", "2003", authors=(("Jones", "Ann"),))
    r = check(cite(TITLE, "Smith", "2001", doi="10.1/x"), Fake(by_doi={"10.1/x": rec}))
    assert r["verdict"] == "doi_other_work"


def test_a_doi_record_that_cannot_establish_identity_falls_back_to_the_title_search():
    no_author = cr(TITLE, "2001", authors=())
    hit = cr(TITLE, "2001")
    fake = Fake(by_doi={"10.1/x": no_author}, search={TITLE: hit})
    r = check(cite(TITLE, "Smith", "2001", doi="10.1/x"), fake)
    assert r["verdict"] == "confirmed"
    assert any(c[0] == "crossref_search" for c in fake.calls)


def test_confirmed_lists_the_unchecked_fields():
    rec = cr(TITLE, "2001", container="")
    r = check(cite(TITLE, "Smith", "2001", doi="10.1/x", venue="Mind"),
              Fake(by_doi={"10.1/x": rec}))
    assert r["verdict"] == "confirmed"
    assert "venue" in r["unchecked"]
    assert "authors" in r["unchecked"]       # only the first author was given


def test_a_year_from_crossrefs_created_date_is_unchecked():
    rec = cr(TITLE, "2019", year_basis="created")
    r = check(cite(TITLE, "Smith", "2001", doi="10.1/x"), Fake(by_doi={"10.1/x": rec}))
    assert r["verdict"] == "confirmed"
    assert "year" in r["unchecked"]


def test_an_unregistered_doi_is_noted_and_not_compared():
    # A DataCite DOI is valid and absent from CrossRef: no correction.
    hit = cr(TITLE, "2001", doi="10.1/real")
    r = check(cite(TITLE, "Smith", "2001", doi="10.5281/zenodo.1"), Fake(search={TITLE: hit}))
    assert r["verdict"] == "confirmed"
    assert field(r, "doi") is None and "doi" in r["unchecked"]
    assert any("not registered with CrossRef, not compared" in n for n in r["notes"])
    # A cited value that is not a DOI at all is still corrected.
    r = check(cite(TITLE, "Smith", "2001", doi="see the journal site"),
              Fake(search={TITLE: hit}))
    assert field(r, "doi")["record"] == "10.1/real"


# --------------------------------------------------------------- title path


def test_the_title_search_never_filters_on_the_cited_year():
    hit = cr(TITLE, "2001", doi=None)
    fake = Fake(search={TITLE: hit})
    r = check(cite(TITLE, "Smith", "1975"), fake)
    assert r["verdict"] == "confirmed"
    assert "year" in r["unchecked"]
    assert [c for c in fake.calls if c[0] == "crossref_search"][0] == (
        "crossref_search", TITLE, "Smith", None)
    assert all(c[2] is None for c in fake.calls if c[0] != "crossref_search")


@pytest.mark.parametrize("cited, record", [("Li", "Williams"), ("Lee", "Kleene"),
                                           ("Smith", "Smithson")])
def test_a_surname_inside_another_surname_is_no_identity(cited, record):
    hit = cr(TITLE, "2001", authors=((record, "A"),))
    r = check(cite(TITLE, cited, "2001"), Fake(search={TITLE: hit}))
    assert r["verdict"] == "inconclusive"
    assert r["verdict"] not in ("confirmed", "corrections")


def test_a_book_absent_from_crossref_present_in_openalex():
    title = "The Sources of Normativity"
    book = oa(title, 1996, authors=("Christine M. Korsgaard",), publisher="Cambridge University Press")
    c = cite(title, "Korsgaard", "1996")
    assert check(c, Fake(openalex={title: [book]}), fallback=True)["verdict"] == "confirmed"
    fake = Fake(openalex={title: [book]})
    r = check(c, fake, fallback=False)
    assert r["verdict"] == "not_found"
    assert "not in CrossRef" in r["detail"]
    assert [x[0] for x in fake.calls] == ["crossref_search"]


def test_not_found_names_the_sources_that_answered_and_never_says_nonexistent():
    r = check(cite(TITLE, "Smith", "2001"), Fake())
    assert r["verdict"] == "not_found"
    assert "CrossRef" in r["detail"] and "OpenAlex" in r["detail"]
    assert "exist" not in r["detail"]


def test_competing_works_are_inconclusive():
    a = s2(TITLE, 1990, doi="10.1/a")
    b = oa(TITLE, 2010, doi="10.1/b", venue="Mind")
    r = check(cite(TITLE, "Smith"), Fake(s2={TITLE: [a]}, openalex={TITLE: [b]}))
    assert r["verdict"] == "inconclusive"


def test_the_cited_year_breaks_a_tie_between_identity_hits():
    a = s2(TITLE, 2000, doi=None)
    b = oa(TITLE, 2001, doi=None, venue="Mind")
    r = check(cite(TITLE, "Smith", "2001"), Fake(s2={TITLE: [a]}, openalex={TITLE: [b]}))
    assert r["verdict"] == "confirmed"
    assert r["source"] == "openalex"


def test_a_missing_first_author_is_inconclusive():
    r = check(cite(TITLE, None, "2001"), Fake(search={TITLE: cr(TITLE, "2001")}))
    assert r["verdict"] == "inconclusive"


# ---------------------------------------------------------------- outages


def test_an_unavailable_source_with_no_identity_is_could_not_check():
    r = check(cite(TITLE, "Smith", "2001", doi="10.1/x"),
              Fake(down={"crossref_by_doi", "crossref_search"}), fallback=False)
    assert r["verdict"] == "could_not_check"
    assert "crossref" in r["unavailable"]


def test_one_source_down_and_nothing_found_is_could_not_check_not_not_found():
    r = check(cite(TITLE, "Smith", "2001"), Fake(down={"s2_title_search"}))
    assert r["verdict"] == "could_not_check"
    assert r["unavailable"] == ["s2"]


def test_a_rejected_request_is_never_an_answer():
    r = check(cite(TITLE, "Smith", "2001"), Fake(reject={"crossref_search"}), fallback=False)
    assert r["verdict"] == "could_not_check"
    assert r["rejected"] == ["crossref"] and "crossref" not in r["sources_answered"]
    assert "CrossRef" in r["detail"]


def test_a_rejected_doi_lookup_leaves_the_doi_unchecked():
    r = check(cite(TITLE, "Smith", "2001", doi="10.1/x"),
              Fake(search={TITLE: cr(TITLE, "2001", doi="10.1/other")},
                   reject={"crossref_by_doi"}))
    assert field(r, "doi") is None and "doi" in r["unchecked"]


class _RetryRejected(Fake):
    def crossref_search(self, title, author=None, year=None):
        if year is not None:
            raise LookupRejected("crossref", "rejected request (400)")
        return super().crossref_search(title, author, year)


def test_a_rejected_year_window_retry_is_could_not_check():
    later = cr(TITLE, "2017", doi="10.1/later")
    r = check(cite(TITLE, "Smith", "1970"), _RetryRejected(search={TITLE: later}),
              fallback=False)
    assert r["verdict"] == "could_not_check"


def _stub_crossref(monkeypatch, by_doi, search):
    calls = []

    def fake_by_doi(doi, *a, **k):
        calls.append(("doi", doi))
        return by_doi(doi)

    def fake_search(title, *a, **k):
        calls.append(("search", title))
        return search(title)

    monkeypatch.setattr(verify_paper, "verify_by_doi", fake_by_doi)
    monkeypatch.setattr(verify_paper, "search_by_metadata", fake_search)
    return calls


def test_a_malformed_response_inside_record_lookup_is_could_not_check(monkeypatch):
    def boom(_):
        raise KeyError("message")        # a LookupError subclass: not a not-found
    calls = _stub_crossref(monkeypatch, boom, boom)
    with record_lookup.circuit_breaker():
        r = cc.check_one(cite(TITLE, "Smith", "2001", doi="10.1/x"),
                         lookups=record_lookup, fallback=False)
    assert r["verdict"] == "could_not_check"
    # The breaker stops asking CrossRef after the first failure.
    assert calls == [("doi", "10.1/x")]


def test_an_outage_mid_file_leaves_earlier_results_and_later_could_not_check(monkeypatch, tmp_path):
    state = {"n": 0}

    def by_doi(doi):
        state["n"] += 1
        if state["n"] > 1:
            raise RuntimeError("CrossRef API error: 503")
        return cr(TITLE, "2001", doi=doi)

    calls = _stub_crossref(monkeypatch, by_doi, lambda t: (_ for _ in ()).throw(
        RuntimeError("CrossRef API error: 503")))
    bib = tmp_path / "refs.bib"
    bib.write_text(
        "@article{a,\n  author = {Smith, Jane},\n  title = {" + TITLE + "},\n"
        "  journal = {Mind},\n  year = {2001},\n  doi = {10.1/a}\n}\n\n"
        "@article{b,\n  author = {Smith, Jane},\n  title = {Other},\n  year = {2002},\n"
        "  doi = {10.1/b}\n}\n\n"
        "@article{c,\n  author = {Smith, Jane},\n  title = {Third},\n  year = {2003},\n"
        "  doi = {10.1/c}\n}\n", encoding="utf-8")
    out, code = cc.check_bib(bib, lookups=record_lookup)
    assert code == 0
    verdicts = {r["key"]: r["verdict"] for r in out["results"]}
    assert verdicts == {"a": "confirmed", "b": "could_not_check", "c": "could_not_check"}
    # c was never asked: the breaker was open.
    assert ("doi", "10.1/c") not in calls


# ---------------------------------------------------------------- bib mode


def write_bib(tmp_path, text, name="refs.bib"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


BIB = r"""@string{mind = "Mind"}

@comment{exported by a reference manager}

@article{goedel,
  author = {G{\"o}del, Kurt and Mendon{\c{c}}a, Ana},
  title = {{B}ayesian {E}pistemology Revisited},
  journal = mind,
  year = 2001,
  doi = {https://doi.org/10.1/G}
}

@article{latex2,
  author = "{\v{C}}apek, Karel",
  title = "On R{\"o}botics",
  journaltitle = {Mind},
  date = {2001-03}
}

@misc{webpage,
  author = {Smith, Jane},
  title = {A Blog Post},
  url = {https://example.org/post},
  year = {2020}
}

@misc{preprint,
  author = {Smith, Jane},
  title = {A Preprint With a DOI},
  doi = {10.1/pre},
  year = {2020}
}

@online{site,
  title = {Some Site},
  url = {https://example.org}
}

@article{arx,
  author = {Smith, Jane},
  title = {An arXiv Paper},
  eprint = {2101.00001},
  archiveprefix = {arXiv},
  year = {2021}
}

@incollection{child,
  author = {Smith, Jane},
  crossref = {parent}
}

@book{notitle,
  author = {Smith, Jane},
  year = {2001}
}
"""


def _bib_fake():
    return Fake(
        by_doi={"10.1/g": cr("Bayesian Epistemology Revisited", "2001",
                             authors=(("Gödel", "Kurt"), ("Mendonça", "Ana")),
                             doi="10.1/G", container="Mind"),
                "10.1/pre": cr("A Preprint With a DOI", "2020", doi="10.1/pre",
                               kind="misc", container="")},
        search={"On Röbotics": cr("On Röbotics", "2001", authors=(("Čapek", "Karel"),),
                                  doi="10.1/c", container="Mind")})


def test_bib_parses_latex_biblatex_and_every_value_form(tmp_path):
    out, code = cc.check_bib(write_bib(tmp_path, BIB), lookups=_bib_fake())
    assert code == 0
    res = {r["key"]: r for r in out["results"]}
    assert "mind" not in res and "comment" not in res       # @string / @comment are not entries
    assert res["goedel"]["verdict"] == "confirmed"
    assert "venue" in res["goedel"]["unchecked"]           # a macro is never read as text
    assert res["latex2"]["verdict"] == "confirmed"         # journaltitle and date read
    assert res["preprint"]["verdict"] == "confirmed"       # @misc with a DOI is audited
    for key in ("webpage", "site", "arx", "child", "notitle"):
        assert res[key]["verdict"] == "skipped", key
    assert "arXiv" in res["arx"]["detail"]
    assert "crossref" in res["child"]["detail"]


def test_bib_runs_no_pipeline_hygiene_check(tmp_path):
    out, code = cc.check_bib(write_bib(tmp_path, BIB), lookups=_bib_fake())
    joined = " ".join(out["parse_errors"])
    assert "BibLaTeX" not in joined and "escape" not in joined.lower()
    assert "required" not in joined.lower()


def test_duplicate_keys_are_reported_and_each_audited(tmp_path):
    text = ("@article{a,\n  author = {Smith, Jane},\n  title = {" + TITLE + "},\n"
            "  year = {2001},\n  doi = {10.1/x}\n}\n\n"
            "@article{a,\n  author = {Smith, Jane},\n  title = {" + TITLE + "},\n"
            "  year = {1998},\n  doi = {10.1/x}\n}\n")
    out, code = cc.check_bib(write_bib(tmp_path, text),
                             lookups=Fake(by_doi={"10.1/x": cr(TITLE, "2001")}))
    assert code == 0
    assert out["duplicate_keys"] == ["a"]
    assert [r["verdict"] for r in out["results"]] == ["confirmed", "corrections"]


def test_bib_not_found_says_not_in_crossref(tmp_path):
    text = "@book{k,\n  author = {Korsgaard, Christine},\n  title = {X Y Z},\n  year = {1996}\n}\n"
    out, _ = cc.check_bib(write_bib(tmp_path, text), lookups=Fake())
    assert out["results"][0]["verdict"] == "not_found"
    assert "not in CrossRef" in out["results"][0]["detail"]


def test_max_seconds_marks_the_rest_unchecked_time(tmp_path):
    text = "".join(
        f"@article{{k{i},\n  author = {{Smith, Jane}},\n  title = {{T{i}}},\n  year = {{2001}}\n}}\n\n"
        for i in range(3))
    ticks = iter([0, 0, 10, 10, 10, 10, 10, 10])
    out, code = cc.check_bib(write_bib(tmp_path, text), lookups=Fake(), max_seconds=5,
                             clock=lambda: next(ticks))
    assert code == 0
    assert [r["verdict"] for r in out["results"]] == ["not_found", "unchecked_time",
                                                      "unchecked_time"]
    assert out["unchecked_time"] == ["k1", "k2"]


def test_an_unparseable_file_exits_1_and_an_unreadable_one_2(tmp_path):
    out, code = cc.check_bib(write_bib(tmp_path, "this is not bibtex @@@ {"), lookups=Fake())
    assert code == 1
    bad = tmp_path / "bad.bib"
    bad.write_bytes(b"@article{a, title = {\xff\xfe}}\n")
    out, code = cc.check_bib(bad, lookups=Fake())
    assert code == 2
    out, code = cc.check_bib(tmp_path / "missing.bib", lookups=Fake())
    assert code == 2


def test_a_pybtex_error_is_reported_and_the_rest_is_still_checked(tmp_path):
    text = ("@article{a,\n  author = {Smith, Jane},\n  title = {" + TITLE + "},\n"
            "  journal = undefinedmacro,\n  year = {2001}\n}\n")
    out, code = cc.check_bib(write_bib(tmp_path, text),
                             lookups=Fake(search={TITLE: cr(TITLE, "2001")}))
    assert code == 0
    assert out["parse_errors"]
    assert out["results"][0]["verdict"] == "confirmed"


# --------------------------------------------------------------------- CLI


def test_output_equal_to_the_input_is_refused(tmp_path, monkeypatch, capsys):
    bib = write_bib(tmp_path, BIB)
    monkeypatch.setattr(cc, "LOOKUPS", _bib_fake())
    with pytest.raises(SystemExit) as exc:
        cc.main(["bib", str(bib), "--output", str(tmp_path / "." / "refs.bib")])
    assert exc.value.code == 2
    assert bib.read_text(encoding="utf-8") == BIB


def test_output_is_written_and_stdout_is_a_summary(tmp_path, monkeypatch, capsys):
    bib = write_bib(tmp_path, BIB)
    monkeypatch.setattr(cc, "LOOKUPS", _bib_fake())
    out = tmp_path / "report.json"
    with pytest.raises(SystemExit) as exc:
        cc.main(["bib", str(bib), "--output", str(out)])
    assert exc.value.code == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["mode"] == "bib" and data["results"]
    summary = json.loads(capsys.readouterr().out)
    assert summary["output"] == str(out) and summary["counts"]["skipped"] == 5


def test_cite_cli_with_flags_and_json(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cc, "LOOKUPS", Fake(search={TITLE: cr(TITLE, "2001")}))
    with pytest.raises(SystemExit) as exc:
        cc.main(["cite", "--title", TITLE, "--author", "Smith", "--year", "2001"])
    assert exc.value.code == 0
    assert json.loads(capsys.readouterr().out)["results"][0]["verdict"] == "confirmed"
    items = tmp_path / "items.json"
    items.write_text(json.dumps([{"title": TITLE, "author": "Smith", "year": "2001"},
                                 {"title": "Nothing Like It", "author": "Doe"}]),
                     encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        cc.main(["cite", "--json", str(items)])
    assert exc.value.code == 0
    out = json.loads(capsys.readouterr().out)
    assert [r["verdict"] for r in out["results"]] == ["confirmed", "not_found"]


def test_no_cache_asks_a_cached_not_found_again(monkeypatch):
    calls = []

    def search(title, *a, **k):
        calls.append(title)
        raise LookupError("No matching papers found")

    monkeypatch.setattr(verify_paper, "search_by_metadata", search)
    assert record_lookup.crossref_search("A Title", "Smith") is None
    assert record_lookup.crossref_search("A Title", "Smith") is None
    assert calls == ["A Title"]
    with record_lookup.fresh_negatives():
        assert record_lookup.crossref_search("A Title", "Smith") is None
    assert calls == ["A Title", "A Title"]


# ------------------------------------------------- found in the live run


def test_a_reprint_that_outranks_the_cited_article_is_not_its_correction():
    # Live: Frankfurt's 1969 article, cited as 1970, came back as its 2017
    # reprint in a Routledge volume. A second search in the cited year's
    # window finds the article itself.
    title = "Alternate Possibilities and Moral Responsibility"
    reprint = cr(title, "2017", authors=(("Frankfurt", "Harry G."),), doi="10.4324/r",
                 kind="incollection", container="Moral Responsibility")
    article = cr(title, "1969", authors=(("Frankfurt", "Harry G."),), doi="10.2307/a",
                 container="The Journal of Philosophy")
    c = cc.cited_from_entry({"entry_type": "article", "key": "k", "raw": "", "fields": {
        "author": "Frankfurt, Harry G.", "title": title,
        "journal": "The Journal of Philosophy", "year": "1970"}})
    fake = Fake(search={(title, None): reprint, (title, "1970"): article})
    r = check(c, fake, fallback=False)
    assert r["verdict"] == "confirmed"
    assert r["record"]["doi"] == "10.2307/a"
    assert "year" in r["unchecked"]
    assert any("other versions" in n and "10.4324/r" in n for n in r["notes"])
    # Only the reprint: another kind of publication, years apart.
    r = check(c, Fake(search={title: reprint}), fallback=False)
    assert r["verdict"] == "inconclusive"
    assert "reprint" in r["detail"]


def test_a_publisher_spelled_otherwise_is_unchecked_not_a_correction():
    # Live: CrossRef names OUP "Oxford University PressOxford".
    title = "Reasons and Persons"
    rec = cr(title, "1984", authors=(("Parfit", "Derek"),), doi="10.1093/r", kind="book",
             container="", publisher="Oxford University PressOxford")
    c = cc.cited_from_entry({"entry_type": "book", "key": "k", "raw": "", "fields": {
        "author": "Parfit, Derek", "title": title, "publisher": "Oxford University Press",
        "year": "1984"}})
    r = check(c, Fake(search={title: rec}), fallback=False)
    assert r["verdict"] == "confirmed"
    assert "venue" in r["unchecked"]
    assert any("PressOxford" in n for n in r["notes"])


def test_a_later_printing_of_a_book_is_noted_not_corrected():
    # Live: Parfit's 1984 first edition came back as CrossRef's 1986 record.
    title = "Reasons and Persons"
    rec = cr(title, "1986", authors=(("Parfit", "Derek"),), doi="10.1093/r", kind="book",
             container="", publisher="Oxford University Press")
    c = cc.cited_from_entry({"entry_type": "book", "key": "k", "raw": "", "fields": {
        "author": "Parfit, Derek", "title": title, "year": "1984", "doi": "10.1/first"}})
    r = check(c, Fake(search={title: rec}), fallback=False)
    assert r["verdict"] == "confirmed"
    assert field(r, "year") is None and field(r, "doi") is None
    assert "year" in r["unchecked"] and "doi" in r["unchecked"]
    assert any("later printing or edition" in n and "first edition" in n for n in r["notes"])
    # A cited edition is named in the note; a later cited year is no correction either.
    c = cc.cited_from_entry({"entry_type": "book", "key": "k", "raw": "", "fields": {
        "author": "Parfit, Derek", "title": title, "year": "1987", "edition": "2"}})
    r = check(c, Fake(search={title: rec}), fallback=False)
    assert r["verdict"] == "confirmed" and "year" in r["unchecked"]
    assert any("edition 2" in n for n in r["notes"])


def test_a_one_word_title_with_another_first_author_under_a_doi_is_another_work():
    rec = cr("Introduction", "2001", authors=(("Jones", "Ann"),))
    r = check(cite("Introduction", "Smith", "2001", doi="10.1/x"), Fake(by_doi={"10.1/x": rec}))
    assert r["verdict"] == "doi_other_work"


def test_the_same_author_with_an_overlapping_title_under_a_doi_is_another_work():
    rec = cr("Moral Luck and the Problem of Free Will", "2001")      # Smith, Jane
    r = check(cite(TITLE, "Smith", "2001", doi="10.1/x"), Fake(by_doi={"10.1/x": rec}))
    assert r["verdict"] == "doi_other_work"


def test_an_eprint_with_a_journal_is_audited_not_skipped(tmp_path):
    text = ("@article{a,\n  author = {Smith, Jane},\n  title = {" + TITLE + "},\n"
            "  journal = {Mind},\n  eprint = {2101.00001},\n  year = {2001}\n}\n")
    out, _ = cc.check_bib(write_bib(tmp_path, text),
                          lookups=Fake(search={TITLE: cr(TITLE, "2001")}))
    assert out["results"][0]["verdict"] == "confirmed"


def test_bib_fallback_asks_the_other_databases(tmp_path):
    title = "The Sources of Normativity"
    text = ("@book{k,\n  author = {Korsgaard, Christine M.},\n  title = {" + title + "},\n"
            "  year = {1996}\n}\n")
    fake = Fake(openalex={title: [oa(title, 1996, authors=("Christine M. Korsgaard",))]})
    out, _ = cc.check_bib(write_bib(tmp_path, text), lookups=fake, fallback=True)
    assert out["results"][0]["verdict"] == "confirmed"
    assert out["results"][0]["source"] == "openalex"


def test_cite_json_from_stdin(monkeypatch, capsys):
    import io
    monkeypatch.setattr(cc, "LOOKUPS", Fake(search={TITLE: cr(TITLE, "2001")}))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
        [{"title": TITLE, "author": "Smith", "year": "2001"}])))
    with pytest.raises(SystemExit) as exc:
        cc.main(["cite", "--json", "-"])
    assert exc.value.code == 0
    assert json.loads(capsys.readouterr().out)["results"][0]["verdict"] == "confirmed"


def test_the_no_cache_flag_asks_a_cached_not_found_again(monkeypatch, capsys):
    calls = []

    def search(title, *a, **k):
        calls.append(title)
        raise LookupError("No matching papers found")

    monkeypatch.setattr(verify_paper, "search_by_metadata", search)
    monkeypatch.setattr(cc, "LOOKUPS", record_lookup)
    # cite also asks S2 and OpenAlex: keep them off the network.
    monkeypatch.setattr(record_lookup, "s2_title_search", lambda *a, **k: [])
    monkeypatch.setattr(record_lookup, "openalex_title_search", lambda *a, **k: [])
    args = ["cite", "--title", "A Title", "--author", "Smith"]
    for argv in (args, args, args + ["--no-cache"]):
        with pytest.raises(SystemExit):
            cc.main(argv)
    assert calls == ["A Title", "A Title"]


def test_an_exact_title_is_picked_before_a_subtitle_only_one():
    # Live: S2 lists Korsgaard's book as "The Sources of Normativity: Frontmatter".
    title = "The Sources of Normativity"
    front = s2(title + ": Frontmatter", 1996, authors=("Christine M. Korsgaard",), venue=None)
    book = oa(title, 1996, authors=("Christine M. Korsgaard",))
    r = check(cite(title, "Korsgaard", "1996"), Fake(s2={title: [front]}, openalex={title: [book]}))
    assert r["verdict"] == "confirmed" and r["source"] == "openalex"


FRANKFURT = "Alternate Possibilities and Moral Responsibility"


def _frankfurt(year=None, doi=None):
    fields = {"author": "Frankfurt, Harry G.", "title": FRANKFURT,
              "journal": "The Journal of Philosophy"}
    if year:
        fields["year"] = year
    if doi:
        fields["doi"] = doi
    return cc.cited_from_entry({"entry_type": "article", "key": "k", "raw": "",
                                "fields": fields})


def _chapter(year="2017"):
    return cr(FRANKFURT, year, authors=(("Frankfurt", "Harry G."),), doi="10.4324/r",
              kind="incollection", container="Moral Responsibility")


def _article():
    return cr(FRANKFURT, "1969", authors=(("Frankfurt", "Harry G."),), doi="10.2307/a",
              container="The Journal of Philosophy")


def test_a_missing_year_never_makes_a_chapter_record_the_cited_article():
    r = check(_frankfurt(), Fake(search={FRANKFURT: _chapter()}), fallback=False)
    assert r["verdict"] == "inconclusive"
    assert "reprint" in r["detail"]


def test_a_chapter_of_the_cited_articles_year_is_not_the_article():
    r = check(_frankfurt("2017"), Fake(search={FRANKFURT: _chapter()}), fallback=False)
    assert r["verdict"] == "inconclusive"


def test_a_database_hit_with_the_doi_of_an_incompatible_record_is_incompatible_too():
    # S2 and OpenAlex carry no publication type: the reprint's DOI marks it.
    hit = oa(FRANKFURT, 2017, authors=("Harry G. Frankfurt",), doi="10.4324/r")
    r = check(_frankfurt(), Fake(search={FRANKFURT: _chapter()}, openalex={FRANKFURT: [hit]}))
    assert r["verdict"] == "inconclusive"


def test_a_cited_book_found_only_in_openalex_gets_no_year_correction():
    title = "Reasons and Persons"
    c = cc.cited_from_entry({"entry_type": "book", "key": "k", "raw": "", "fields": {
        "author": "Parfit, Derek", "title": title, "year": "1984"}})
    r = check(c, Fake(openalex={title: [oa(title, 1986, authors=("Derek Parfit",))]}))
    assert r["verdict"] == "confirmed"
    assert "year" in r["unchecked"]


def test_the_doi_of_a_chapter_reprint_is_never_audited_as_the_article():
    r = check(_frankfurt(doi="10.4324/r"), Fake(by_doi={"10.4324/r": _chapter()}),
              fallback=False)
    assert r["verdict"] == "inconclusive"
    # The article found by title: the cited DOI is the reprint's.
    r = check(_frankfurt(doi="10.4324/r"),
              Fake(by_doi={"10.4324/r": _chapter()}, search={FRANKFURT: _article()}),
              fallback=False)
    assert r["verdict"] == "doi_other_work"
    assert r["doi_correction"] == "10.2307/a"


def test_a_doi_correction_never_names_a_chapter_for_an_article():
    other = cr("Something Else Entirely", "2001", authors=(("Jones", "Ann"),), doi="10.1/o")
    r = check(_frankfurt("1969", doi="10.1/o"),
              Fake(by_doi={"10.1/o": other}, search={FRANKFURT: _chapter()}), fallback=False)
    assert r["verdict"] == "doi_other_work"
    assert "doi_correction" not in r


def test_doi_other_work_resolves_a_reprint_and_the_original_like_the_title_path():
    other = cr("Something Else Entirely", "2001", authors=(("Jones", "Ann"),), doi="10.1/o")
    fake = Fake(by_doi={"10.1/o": other},
                search={(FRANKFURT, None): _chapter(), (FRANKFURT, "1970"): _article()})
    r = check(_frankfurt("1970", doi="10.1/o"), fake, fallback=False)
    assert r["verdict"] == "doi_other_work"
    assert r["doi_correction"] == "10.2307/a"


# ------------------------------------------------- editors and outages


def test_an_editor_never_stands_in_for_a_missing_author():
    title = "A Theory of Reasons"
    authored = cr(title, "2001", authors=(("Smith", "Jane"),), kind="incollection")
    c = cc.cited_from_entry({"entry_type": "incollection", "key": "k", "raw": "", "fields": {
        "editor": "Smith, Jane", "title": title, "booktitle": "Reasons", "year": "2001"}})
    assert check(c, Fake(search={title: authored}), fallback=False)["verdict"] == "inconclusive"
    edited = cr(title, "2001", authors=(), editors=(("Smith", "Jane"),), kind="book")
    c = cc.cited_from_entry({"entry_type": "book", "key": "k", "raw": "", "fields": {
        "author": "Smith, Jane", "title": title, "year": "2001"}})
    assert check(c, Fake(search={title: edited}), fallback=False)["verdict"] == "inconclusive"
    # An edited volume is compared editor to editor.
    c = cc.cited_from_entry({"entry_type": "book", "key": "k", "raw": "", "fields": {
        "editor": "Smith, Jane", "title": title, "year": "2001"}})
    assert check(c, Fake(search={title: edited}), fallback=False)["verdict"] == "confirmed"


def test_a_crossref_child_without_its_own_author_is_skipped(tmp_path):
    text = ("@incollection{child,\n  title = {A Theory of Reasons},\n"
            "  editor = {Smith, Jane},\n  crossref = {parent}\n}\n")
    out, _ = cc.check_bib(write_bib(tmp_path, text), lookups=Fake())
    assert out["results"][0]["verdict"] == "skipped"


def test_an_unavailable_doi_lookup_never_lets_a_search_hit_replace_the_doi():
    hit = s2(TITLE, 2001, doi="10.1/other")
    r = check(cite(TITLE, "Smith", "2001", doi="10.1/x"),
              Fake(s2={TITLE: [hit]}, down={"crossref_by_doi", "crossref_search"}))
    assert field(r, "doi") is None
    assert "doi" in r["unchecked"]
    assert "crossref" in r["unavailable"]


class _RetryDown(Fake):
    def crossref_search(self, title, author=None, year=None):
        if year is not None:
            self.calls.append(("crossref_search", title, author, year))
            raise LookupUnavailable("crossref", "down")
        return super().crossref_search(title, author, year)


def test_an_unavailable_year_window_retry_is_could_not_check():
    later = cr(TITLE, "2017", doi="10.1/later")
    r = check(cite(TITLE, "Smith", "1970"), _RetryDown(search={TITLE: later}), fallback=False)
    assert r["verdict"] == "could_not_check"
    assert not r.get("differs")


def test_a_registration_year_never_settles_which_version_is_cited():
    a = cr(TITLE, "2019", doi="10.1/a", year_basis="created")
    b = oa(TITLE, 2001, doi="10.1/b", venue="Mind")
    r = check(cite(TITLE, "Smith", "2019"), Fake(search={TITLE: a}, openalex={TITLE: [b]}))
    assert r["verdict"] == "inconclusive"


@pytest.mark.parametrize("year", ["2000", "2002"])
def test_a_year_one_apart_is_unchecked_with_online_first_as_a_possibility(year):
    r = check(cite(TITLE, "Smith", year, doi="10.1/x"),
              Fake(by_doi={"10.1/x": cr(TITLE, "2001")}))
    assert r["verdict"] == "confirmed"
    assert "year" in r["unchecked"] and field(r, "year") is None
    assert any("may be the online-first" in n for n in r["notes"])


def test_a_doi_record_with_the_title_but_no_author_is_a_candidate_not_not_found():
    no_author = cr(TITLE, "2001", authors=())
    r = check(cite(TITLE, "Smith", "2001", doi="10.1/x"), Fake(by_doi={"10.1/x": no_author}))
    assert r["verdict"] == "inconclusive"
    assert r["candidates"]
    r = check(cite(TITLE, "Smith", "2001", doi="10.1/x"),
              Fake(by_doi={"10.1/x": no_author}, down={"s2_title_search"}))
    assert r["verdict"] == "could_not_check"


def test_a_rejected_doi_request_is_not_called_unregistered():
    r = check(cite(TITLE, "Smith", "2001", doi="10.1/x"),
              Fake(search={TITLE: cr(TITLE, "2001")}, reject={"crossref_by_doi"}))
    assert not any("not registered" in n for n in r["notes"])


def test_a_record_that_cannot_be_normalized_is_ignored(monkeypatch):
    monkeypatch.setattr(cc, "_norm", lambda source, raw: None)
    r = check(cite(TITLE, "Smith", "1970"), Fake(search={TITLE: cr(TITLE, "2001")}))
    assert r["verdict"] == "not_found"


# ------------------------------------------------- parsing and the CLI


def test_a_non_arxiv_eprint_is_checked_not_skipped_as_arxiv(tmp_path):
    text = ("@article{p,\n  author = {Smith, Jane},\n  title = {" + TITLE + "},\n"
            "  eprint = {123456},\n  eprinttype = {pubmed},\n  year = {2001}\n}\n")
    out, _ = cc.check_bib(write_bib(tmp_path, text),
                          lookups=Fake(search={TITLE: cr(TITLE, "2001")}))
    assert out["results"][0]["verdict"] == "confirmed"


def test_a_file_of_only_string_and_comment_blocks_is_an_empty_bibliography(tmp_path):
    out, code = cc.check_bib(write_bib(tmp_path, '@string{mind = "Mind"}\n\n@comment{x}\n'),
                             lookups=Fake())
    assert code == 0
    assert out["entries"] == 0 and out["results"] == []


def test_a_braced_corporate_name_starting_with_an_accent_keeps_its_group():
    assert cc._name_text(r'{{\"{O}}sterreichisches Institut and Partners}') == \
        "{\u00d6sterreichisches Institut and Partners}"
    assert cc._name_text(r"{\v{C}}apek, Karel") == "\u010capek, Karel"


def test_the_deadline_is_checked_before_each_further_lookup(tmp_path):
    text = ("@article{a,\n  author = {Smith, Jane},\n  title = {" + TITLE + "},\n"
            "  year = {2001},\n  doi = {10.1/x}\n}\n")
    ticks = iter([0, 0])
    fake = Fake(by_doi={"10.1/x": cr(TITLE, "2001", authors=())},
                search={TITLE: cr(TITLE, "2001")})
    out, code = cc.check_bib(write_bib(tmp_path, text), lookups=fake, max_seconds=5,
                             clock=lambda: next(ticks, 10))
    assert out["results"][0]["verdict"] == "unchecked_time"
    assert out["unchecked_time"] == ["a"]
    assert not any(c[0] == "crossref_search" for c in fake.calls)


def test_an_authors_list_drops_empty_items_and_reads_et_al():
    c = cc.cited_from_input({"title": TITLE, "authors": ["Jane Smith", None, " ", "et al."]})
    assert c["authors"] == ["Jane Smith"]
    assert c["authors_complete"] is False


def test_a_macro_in_an_unaudited_field_gives_no_note(tmp_path):
    text = ("@article{a,\n  author = {Smith, Jane},\n  title = {" + TITLE + "},\n"
            "  journal = {Mind},\n  month = jan,\n  year = {2001}\n}\n")
    out, _ = cc.check_bib(write_bib(tmp_path, text),
                          lookups=Fake(search={TITLE: cr(TITLE, "2001")}))
    assert not any("macro" in n for n in out["results"][0]["notes"])


def test_the_output_summary_carries_the_error_on_exit_1(tmp_path, monkeypatch, capsys):
    bib = write_bib(tmp_path, "this is not bibtex @@@ {")
    monkeypatch.setattr(cc, "LOOKUPS", Fake())
    with pytest.raises(SystemExit) as exc:
        cc.main(["bib", str(bib), "--output", str(tmp_path / "out.json")])
    assert exc.value.code == 1
    assert json.loads(capsys.readouterr().out)["error"]


# ------------------------------------------------------------ the skills

SKILLS = ROOT / "skills"


def test_the_skills_report_each_result_by_its_own_fields():
    verify = (SKILLS / "verify-citation" / "SKILL.md").read_text(encoding="utf-8")
    bib = (SKILLS / "check-bibliography" / "SKILL.md").read_text(encoding="utf-8")
    find = (SKILLS / "find-literature" / "SKILL.md").read_text(encoding="utf-8")
    assert '--author "<surname>"' not in verify and "full name" in verify
    for text in (verify, bib):
        assert "`source`" in text and "`unavailable`" in text and "`unchecked`" in text
    assert "CrossRef could not be asked" not in bib
    assert "CrossRef's record" not in bib
    assert "first pass" in bib and "does not shrink" in bib
    assert "exists as described there" not in find


def test_a_full_author_list_is_compared_only_against_crossref():
    # Live: OpenAlex lists a commentator of Korsgaard's book as a co-author.
    title = "The Sources of Normativity"
    c = cc.cited_from_entry({"entry_type": "book", "key": "k", "raw": "", "fields": {
        "author": "Korsgaard, Christine M.", "title": title, "year": "1996"}})
    book = oa(title, 1996, authors=("Christine M. Korsgaard", "Onora O'Neill"))
    r = check(c, Fake(openalex={title: [book]}))
    assert r["verdict"] == "confirmed"
    assert "authors" in r["unchecked"] and field(r, "authors") is None
    assert any("author list from OpenAlex, not compared" in n for n in r["notes"])


# ------------------------------------------------- round 2: uncertain fields


def test_a_far_year_record_the_year_window_cannot_better_is_not_a_correction():
    rec = cr(TITLE, "2005", container="Journal Two", doi="10.1/late")
    fake = Fake(search={(TITLE, None): rec, (TITLE, "1990"): None})
    r = check(cite(TITLE, "Smith", "1990", venue="Journal One", doi="10.1/early"), fake,
              fallback=False)
    assert r["verdict"] == "confirmed"
    assert not r["differs"]
    assert {"year", "venue", "doi"} <= set(r["unchecked"])
    assert any("reprint" in n or "later version" in n for n in r["notes"])


def test_a_hit_in_the_cited_venue_is_preferred_and_a_lone_other_venue_is_unchecked():
    other = cr(TITLE, "2000", container="Journal Two", doi="10.1/two")
    mine = oa(TITLE, 2000, doi="10.1/one", venue="Journal One")
    c = cite(TITLE, "Smith", "2000", venue="Journal One")
    r = check(c, Fake(search={TITLE: other}, openalex={TITLE: [mine]}))
    assert r["source"] == "openalex" and "venue" in r["same"]
    r = check(c, Fake(search={TITLE: other}), fallback=False)
    assert r["verdict"] == "confirmed"
    assert field(r, "venue") is None and "venue" in r["unchecked"]


def test_a_doi_from_semantic_scholar_or_openalex_is_never_compared():
    hit = s2(TITLE, 2001, doi="10.48550/arxiv.2401.00001")
    r = check(cite(TITLE, "Smith", "2001", doi="10.1/x"),
              Fake(by_doi={}, s2={TITLE: [hit]}))
    assert field(r, "doi") is None and "doi" in r["unchecked"]
    assert any("Semantic Scholar" in n and "not compared" in n for n in r["notes"])
    other = cr("Something Else Entirely", "2001", authors=(("Jones", "Ann"),), doi="10.1/o")
    r = check(cite(TITLE, "Smith", "2001", doi="10.1/o"),
              Fake(by_doi={"10.1/o": other}, s2={TITLE: [hit]}))
    assert r["verdict"] == "doi_other_work" and "doi_correction" not in r


def test_a_subtitle_only_difference_is_unchecked():
    rec = cr("The Case for Free Will", "2001")
    r = check(cite("The Case for Free Will: A Defense", "Smith", "2001", doi="10.1/x"),
              Fake(by_doi={"10.1/x": rec}))
    assert r["verdict"] == "confirmed"
    assert "title" in r["unchecked"]
    assert any("subtitle" in n for n in r["notes"])


def _entry(etype, **fields):
    return cc.cited_from_entry({"entry_type": etype, "key": "k", "raw": "", "fields": fields})


def test_a_cited_edition_leaves_year_and_doi_unchecked():
    rec = cr("A Book", "2010", kind="book", doi="10.1/y", container="")
    c = _entry("book", author="Smith, Jane", title="A Book", year="2010", edition="2",
               doi="10.1/x")
    r = check(c, Fake(search={"A Book": rec}), fallback=False)
    assert r["verdict"] == "confirmed"
    assert {"year", "doi"} <= set(r["unchecked"])
    # A chapter with an edition, found in another edition's year.
    ch = cr("A Chapter", "2000", kind="incollection", container="A Book")
    c = _entry("incollection", author="Smith, Jane", title="A Chapter", booktitle="A Book",
               year="2010", edition="2")
    r = check(c, Fake(search={("A Chapter", None): ch, ("A Chapter", "2010"): None}),
              fallback=False)
    assert field(r, "year") is None


def test_a_misc_entry_matched_to_a_book_gets_no_year_correction():
    rec = cr("A Book", "2005", kind="book", container="")
    c = _entry("misc", author="Smith, Jane", title="A Book", year="1990", doi="10.1/b")
    r = check(c, Fake(by_doi={"10.1/b": rec}), fallback=False)
    assert field(r, "year") is None and "year" in r["unchecked"]


def test_biblatex_volume_and_reference_types():
    rec = cr("Proceedings of Things", "2001", authors=(), editors=(("Smith", "Jane"),),
             kind="book", container="")
    c = _entry("mvproceedings", editor="Smith, Jane", title="Proceedings of Things",
               year="2001")
    assert check(c, Fake(search={"Proceedings of Things": rec}),
                 fallback=False)["verdict"] == "confirmed"
    c = _entry("inreference", author="Smith, Jane", title=TITLE, booktitle="An Encyclopedia",
               year="2001")
    assert c["venue"] == "An Encyclopedia"
    for t in ("reference", "mvreference", "mvproceedings"):
        assert t in cc._VOLUME_TYPES


def test_a_choice_review_notice_doi_is_noted_and_corrected():
    # A CHOICE notice's DOI cited for a book: the notice has no author, so
    # the title search confirms the book, and the note names the notice.
    hit = cr(TITLE, "2001", doi="10.1/real")
    notice = cr(TITLE, "2001", authors=(), doi="10.5860/choice.49-0546",
                container="Choice Reviews Online")
    fake = Fake(by_doi={"10.5860/choice.49-0546": notice}, search={TITLE: hit})
    r = check(cite(TITLE, "Smith", "2001", doi="10.5860/choice.49-0546"), fake)
    assert any("CHOICE review notice" in n for n in r["notes"])
    assert not any("is not a DOI" in n for n in r["notes"])
    assert r["verdict"] == "confirmed" and "doi" in r["unchecked"]


def test_a_cited_choice_review_is_checked_by_its_doi():
    # The review itself, cited as an article in Choice: no notice note,
    # and its DOI is still asked.
    rec = cr(TITLE, "2001", doi="10.5860/choice.49-0546", container="Choice Reviews Online")
    fake = Fake(by_doi={"10.5860/choice.49-0546": rec}, search={TITLE: rec})
    c = cite(TITLE, "Smith", "2001", doi="10.5860/choice.49-0546")
    c["venue"] = "Choice Reviews Online"
    r = check(c, fake)
    assert not any("CHOICE review notice" in n for n in r["notes"])
