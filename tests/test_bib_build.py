"""bib_build.py -- entries built from API records (PL-43). Pure: no network."""
import sys
from pathlib import Path

import pytest
from pybtex.database import parse_string

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills" / "literature-review" / "scripts"))
sys.path.insert(0, str(ROOT / "hooks"))

import bib_build as bb  # noqa: E402
import bib_fields  # noqa: E402
import bib_identity  # noqa: E402
import bib_validator  # noqa: E402


# --- record fixtures, in the shapes the formatters emit ----------------------

def s2(title="On the Nature of Trust", authors=("Anna Müller",), year=2019,
       doi="10.1000/trust", journal=None, venue="Ethics", types=("JournalArticle",)):
    return {"paperId": "abc", "title": title,
            "authors": [{"name": a, "authorId": "1"} for a in authors],
            "year": year, "abstract": "x", "doi": doi, "arxivId": None,
            "venue": venue, "journal": journal,
            "publicationTypes": list(types) if types is not None else None}


def openalex(title="Sources of Normativity", authors=("Christine Korsgaard",),
             year=1999, doi=None, source=None, biblio=None, typ="book"):
    return {"openalex_id": "W1", "doi": doi, "title": title,
            "authors": [{"name": a} for a in authors],
            "publication_year": year, "publication_date": f"{year}-01-01",
            "source": source, "biblio": biblio, "type": typ}


def crossref(title="On the Nature of Trust", authors=(("Müller", "Anna"),),
             editors=(), year="2019", typ="article", container="Ethics",
             publisher="University of Chicago Press", volume="129", issue="2",
             page="200-230", doi="10.1000/trust", series=""):
    return {"verified": True, "doi": doi, "title": title,
            "authors": [{"family": f, "given": g} for f, g in authors],
            "editors": [{"family": f, "given": g} for f, g in editors],
            "year": year, "year_basis": "published-print",
            "container_title": container, "series": series, "volume": volume,
            "issue": issue, "page": page, "publisher": publisher,
            "type": "journal-article", "suggested_bibtex_type": typ}


def n(name, rec):
    return bb.normalize(name, rec)


# --- shared objects are aliases ----------------------------------------------

def test_shared_helpers_are_aliases():
    assert bb.title_key is bib_identity.title_key
    assert bb.year_key is bib_identity.year_key
    assert bb.normalize_doi is bib_identity.normalize_doi
    assert bb.first_author_surname is bib_identity.first_author_surname
    assert bb.split_author_list is bib_identity.split_author_list
    assert bb.normalize_journal is bib_identity.normalize_journal
    assert bb.DOI_SHAPE is bib_identity.DOI_SHAPE
    assert bb.ascii_variants is bib_identity.ascii_variants
    assert bb.titles_differ_by_subtitle is bib_identity.titles_differ_by_subtitle


def test_outcomes_tuple():
    assert bb.OUTCOMES == ("matched", "source_only", "conflict", "no_match",
                           "insufficient_identity")


# --- normalize ----------------------------------------------------------------

BASE_KEYS = {"title", "authors", "editors", "year", "doi", "venue", "publisher", "source"}


@pytest.mark.parametrize("name,rec", [
    ("s2", s2()), ("openalex", openalex()), ("crossref", crossref()),
    ("core", {"core_id": "1", "doi": None, "title": "T", "authors": [{"name": "A B"}],
              "year": 2001, "publisher": "P", "journal": "J"}),
    ("web", {"title": "T", "authors": ["A B"], "date": "2020-03-04"}),
])
def test_normalize_has_the_listed_keys(name, rec):
    out = n(name, rec)
    assert BASE_KEYS <= set(out)
    assert out["source"] == name
    assert isinstance(out["authors"], list) and isinstance(out["editors"], list)


def test_normalize_core_values():
    out = n("core", {"core_id": "1", "doi": "10.9/X", "title": "T", "authors": [{"name": "A B"}],
                     "year": 2001, "publisher": "Springer", "journal": "Synthese"})
    assert (out["venue"], out["publisher"], out["year"]) == ("Synthese", "Springer", "2001")
    assert out["authors"] == ["A B"] and out["doi"] == "10.9/x"


def test_normalize_unknown_source_raises():
    with pytest.raises(ValueError):
        bb.normalize("philpapers", {})


def test_normalize_s2():
    out = n("s2", s2(journal={"name": "Ethics", "volume": "129", "pages": " 200 - 230"}))
    assert out["authors"] == ["Anna Müller"]
    assert out["year"] == "2019"
    assert out["doi"] == "10.1000/trust"
    assert out["venue"] == "Ethics"
    assert out["volume"] == "129"
    assert out["pages"] == "200 - 230"
    assert out["bibtex_type"] is None


def test_normalize_s2_repository_and_conference_are_no_venue():
    assert n("s2", s2(venue="arXiv.org", journal={"name": "ArXiv"}))["venue"] is None
    assert n("s2", s2(venue="NeurIPS", types=("Conference",)))["venue"] is None


def test_normalize_openalex_non_journal_source_is_no_venue():
    rep = {"name": "PhilPapers", "type": "repository", "publisher": None}
    assert n("openalex", openalex(source=rep))["venue"] is None
    jr = {"name": "Mind", "type": "journal", "publisher": "OUP"}
    out = n("openalex", openalex(source=jr, biblio={"volume": "3", "issue": "1",
                                                     "first_page": "5", "last_page": "9"}))
    assert out["venue"] == "Mind" and out["publisher"] == "OUP"
    assert (out["volume"], out["number"], out["pages"]) == ("3", "1", "5--9")


def test_normalize_crossref_names_and_type():
    out = n("crossref", crossref(editors=(("Smith", "Jo"),)))
    assert out["authors"] == ["Müller, Anna"]
    assert out["editors"] == ["Smith, Jo"]
    assert out["bibtex_type"] == "article"
    assert out["number"] == "2"


def test_normalize_crossref_family_only_multiword_is_braced():
    out = n("crossref", crossref(authors=(("World Health Organization", ""),)))
    assert out["authors"] == ["{World Health Organization}"]


def test_normalize_year_must_be_four_digits():
    assert n("s2", s2(year=None))["year"] is None
    assert n("web", {"title": "T", "authors": [], "date": "n.d."})["year"] is None
    assert n("web", {"title": "T", "authors": [], "date": "May 3, 2018"})["year"] == "2018"


def test_normalize_drops_a_non_doi():
    assert n("s2", s2(doi="none"))["doi"] is None
    assert n("openalex", openalex(doi="https://doi.org/10.5/ABC"))["doi"] == "10.5/abc"


# --- identity_outcome -----------------------------------------------------------

def test_matched():
    out, detail = bb.identity_outcome(n("s2", s2()), n("crossref", crossref()))
    assert out == "matched", detail


def test_matched_surname_accent_insensitive():
    out, _ = bb.identity_outcome(n("s2", s2(authors=("Anna Muller",))), n("crossref", crossref()))
    assert out == "matched"


def test_source_only():
    assert bb.identity_outcome(n("s2", s2()), None)[0] == "source_only"


def test_insufficient_identity_no_title():
    out, detail = bb.identity_outcome(n("s2", s2(title=None)), None)
    assert out == "insufficient_identity" and "title" in detail


def test_insufficient_identity_title_alone():
    out, _ = bb.identity_outcome(n("s2", s2(authors=(), year=None)), n("crossref", crossref()))
    assert out == "insufficient_identity"


def test_title_with_year_only_is_enough():
    out, _ = bb.identity_outcome(n("s2", s2(authors=())), n("crossref", crossref()))
    assert out == "matched"


def test_conflict_names_both_values():
    # No shared DOI: on the source's own DOI any year gap is online-first.
    out, detail = bb.identity_outcome(n("s2", s2(year=2017, doi=None)), n("crossref", crossref()))
    assert out == "conflict"
    assert "2017" in detail and "2019" in detail


def test_conflict_on_author():
    out, detail = bb.identity_outcome(n("s2", s2(authors=("John Doe",))), n("crossref", crossref()))
    assert out == "conflict" and "Doe" in detail and "Müller" in detail


def test_conflict_on_title():
    out, detail = bb.identity_outcome(n("s2", s2(title="Trust and Betrayal")),
                                      n("crossref", crossref()))
    assert out == "conflict" and "Trust and Betrayal" in detail


def test_subtitle_only_difference_matches_and_keeps_the_fuller_title():
    src = n("s2", s2(title="On the Nature of Trust: A Study"))
    cr = n("crossref", crossref())
    assert bb.identity_outcome(src, cr)[0] == "matched"
    _, fields, srcs = bb.build_fields(src, cr, [])
    assert fields["title"] == "On the Nature of Trust: A Study"
    assert srcs["title"] == "s2"
    # and the other direction: CrossRef carries the subtitle
    src2 = n("s2", s2())
    cr2 = n("crossref", crossref(title="On the Nature of Trust: A Study"))
    _, fields2, srcs2 = bb.build_fields(src2, cr2, [])
    assert fields2["title"] == "On the Nature of Trust: A Study" and srcs2["title"] == "crossref"


def test_subtitle_only_difference_with_another_surname_is_conflict():
    src = n("s2", s2(title="On the Nature of Trust: A Study", authors=("John Doe",)))
    out, detail = bb.identity_outcome(src, n("crossref", crossref()))
    assert out == "conflict" and "Doe" in detail


def test_subtitle_only_difference_needs_both_year_and_surname():
    src = n("s2", s2(title="On the Nature of Trust: A Study", authors=()))
    assert bb.identity_outcome(src, n("crossref", crossref()))[0] == "conflict"
    src = n("s2", s2(title="On the Nature of Trust: A Study", year=2017, doi=None))
    assert bb.identity_outcome(src, n("crossref", crossref()))[0] == "conflict"


# --- PL-80: compound surnames, author order, "--" subtitles ------------------
# Shapes from phillit-service run 8aee228e74da405c, where each lost its DOI.

@pytest.mark.parametrize("short,given,family", [
    ("Jasmine B. Gonzales Rose", "Jasmine B.", "Gonzales Rose"),
    ("Eric Bayruns García", "Eric", "Bayruns García"),
    ("Tareeq Jalloh", "Tareeq", "Omar Jalloh"),
    ("Irati Zubia Landa", "Irati", "Zubia Landa"),
    ("G. Velasco Arias", "Gabriela", "Velasco Arias"),
    ("M. Cruz", "Manuel", "Padilla Cruz"),
])
def test_compound_surname_matches_under_an_equal_title(short, given, family):
    out, detail = bb.identity_outcome(n("s2", s2(authors=(short,))),
                                      n("crossref", crossref(authors=((family, given),))))
    assert out == "matched", detail


def test_compound_surname_with_online_first_year_matches():
    # tate2018contributory: OpenAlex Tate 2018, CrossRef Miller Tate 2019.
    t = "Contributory Injustice in Psychiatry"
    out, detail = bb.identity_outcome(
        n("openalex", openalex(title=t, authors=("Alex James Miller Tate",), year=2018,
                               doi="10.1136/medethics-2018-104761", typ="article")),
        n("crossref", crossref(title=t, authors=(("Miller Tate", "Alex James"),),
                               year="2019", doi="10.1136/medethics-2018-104761")))
    assert out == "matched" and "online-first" in detail, detail


def test_family_only_crossref_person_matches_under_an_equal_title():
    # dotson2012cautionary: CrossRef's only author is {"family": "Kristie Dotson"}.
    t = "A Cautionary Tale: On Limiting Epistemic Oppression"
    cr = crossref(title=t, year="2012")
    cr["authors"] = [{"family": "Kristie Dotson"}]
    out, detail = bb.identity_outcome(n("s2", s2(title=t, authors=("Kristie Dotson",), year=2012)),
                                      n("crossref", cr))
    assert out == "matched", detail


def test_braced_crossref_authors_stay_braced_in_the_bib():
    # A family-only person and an organization look alike: neither is unbraced.
    t = "Global Health Report on Trust"
    cr = crossref(title=t, year="2020")
    cr["authors"] = [{"family": "World Health Organization"}]
    src = n("s2", s2(title=t, authors=("World Health Organization",), year=2020))
    assert bb.identity_outcome(src, n("crossref", cr))[0] == "matched"
    _, fields, _ = bb.build_fields(src, n("crossref", cr), [])
    assert fields["author"] == "{World Health Organization}"


def test_family_only_crossref_person_gives_way_to_the_source_names():
    # PL-83: the braced name would print and sort as one word.
    t = "A Cautionary Tale: On Limiting Epistemic Oppression"
    cr = crossref(title=t, year="2012")
    cr["authors"] = [{"family": "Kristie Dotson"}]
    _, fields, srcs = bb.build_fields(
        n("s2", s2(title=t, authors=("Kristie Dotson",), year=2012)), n("crossref", cr), [])
    assert fields["author"] == "Kristie Dotson" and srcs["author"] == "s2"
    assert fields["doi"] == "10.1000/trust"


def _dotson_pair(cr_authors, src_authors, src_title=None):
    t = "A Cautionary Tale: On Limiting Epistemic Oppression"
    cr = crossref(title=t, year="2012")
    cr["authors"] = cr_authors
    src = n("s2", s2(title=src_title if src_title is not None else t,
                     authors=src_authors, year=2012))
    return src, n("crossref", cr)


def test_braced_slot_replaced_in_crossref_order():
    # Only the braced name changes; CrossRef's order and other names stay.
    src, cr = _dotson_pair([{"family": "Kristie Dotson"}, {"family": "Smith", "given": "Anna"}],
                           ("Anna Smith", "Kristie Dotson"))
    _, fields, srcs = bb.build_fields(src, cr, [])
    assert fields["author"] == "Kristie Dotson and Smith, Anna"
    assert srcs["author"] == "crossref+s2"


@pytest.mark.parametrize("src_authors", [
    ("Kristie Dotson", "Anna Smith"),   # a name CrossRef does not have
    (),                                  # no source roster
])
def test_braced_name_stays_without_a_one_to_one_roster(src_authors):
    src, cr = _dotson_pair([{"family": "Kristie Dotson"}], src_authors)
    _, fields, _ = bb.build_fields(src, cr, [])
    assert fields["author"] == "{Kristie Dotson}"


def test_braced_name_stays_with_a_mixed_institution_roster():
    src, cr = _dotson_pair([{"family": "Kristie Dotson"}, {"family": "Royal Society"}],
                           ("Kristie Dotson", "Royal Society"))
    _, fields, _ = bb.build_fields(src, cr, [])
    assert "{Kristie Dotson}" in fields["author"]


def test_braced_name_stays_when_two_source_names_match_it():
    # Both source names match the braced slot: no unique match, no swap.
    cr = {"title": "Epistemic Oppression", "authors": ["{Kristie Dotson}", "Smith Dotson, Kristie"]}
    src = {"title": "Epistemic Oppression", "source": "s2",
           "authors": ["Kristie Dotson", "Kristie Smith Dotson"]}
    assert bb.same_roster(src["authors"], cr["authors"])
    assert bb._unbrace_people(src, cr, cr["authors"]) == cr["authors"]


def test_unbrace_needs_a_nonempty_equal_title():
    assert bb._unbrace_people({"title": "", "authors": ["Kristie Dotson"], "source": "s2"},
                              {"title": "", "authors": ["{Kristie Dotson}"]},
                              ["{Kristie Dotson}"]) == ["{Kristie Dotson}"]


@pytest.mark.parametrize("name,person", [
    ("{Kristie Dotson}", True),
    ("{Adegbemi Atanda Adewale}", True),
    ("{World Health Organization}", False),   # an institution word
    ("{Royal Society}", False),
    ("{Plato}", False),                       # one word: no evidence
    ("{National Academy of Sciences}", False),
    ("{Anna Maria de la Cruz}", False),       # past three words
    ("Kristie Dotson", False),                # not braced
    ("{Foo} Bar {Baz}", False),               # not one brace group
])
def test_braced_person(name, person):
    assert bb.braced_person(name) is person


def test_verify_binds_the_institution_words_as_an_alias():
    import research_verify as rv
    assert rv._INSTITUTION_WORDS is bb.INSTITUTION_WORDS


@pytest.mark.parametrize("a,b", [
    ("Anna Smith", "Jones Smith, Carla"),     # given names disagree
    ("Anna Hall", "{Carnegie Hall}"),         # an organization, not Anna
    ("Smith", "Jones Smith, Carla"),          # no given name: no evidence
    ("John Smith Jr.", "Brown Jr., John"),    # a lineage suffix is no surname
    ("John Michael Smith", "Jones Smith, John"),  # Michael is not Jones
    ("J. B. Smith", "J. C. Smith"),           # middle initials disagree
    ("Jean-Paul Smith", "Jones Smith, Jean-Luc"),
    ("明 邓", "邓, 明华"),                     # a one-character name is no initial
    ("John D'Angelo", "John Angelo"),         # an elided particle, not a compound
    ("Smith, John, Ph.D., Jr.", "Smith, Jane"),  # unparseable: no evidence
])
def test_compound_surname_needs_agreeing_given_names(a, b):
    assert not bb.same_person_same_title(a, b) and not bb.same_person_same_title(b, a)


def test_compound_surname_given_name_initials_agree():
    assert bb.same_person_same_title("M. Cruz", "Padilla Cruz, Manuel")
    assert bb.same_person_same_title("Alex James Miller Tate", "Miller Tate, Alex James")
    assert bb.same_person_same_title("Sartre, J.-P.", "Jean-Paul Sartre")
    assert bb.same_person_same_title("Adegbemi Atanda Adewale", "{ADEGBEMI ATANDA ADEWALE}")


def test_same_roster_is_a_full_matching_not_greedy():
    a = ["Jasmine Rose", "Jasmine Gonzales Rose"]
    b = ["Gonzales Rose, Jasmine", "Miller Rose, Jasmine"]
    assert bb.same_roster(a, b) and bb.same_roster(a, b[::-1])


def test_same_roster_needs_one_to_one_people():
    assert not bb.same_roster(["Alice Smith", "Ben Lee"], ["Cara Lee", "Dan Smith"])
    assert not bb.same_roster(["Alice Smith", "Ben Lee", "Pat Green"],
                              ["Ben Lee", "Alice Smith", "Morgan Brown"])


def test_one_word_titles_stay_on_the_strict_surname():
    out, _ = bb.identity_outcome(
        n("s2", s2(title="Introduction", authors=("Jasmine B. Gonzales Rose",))),
        n("crossref", crossref(title="Introduction", authors=(("Gonzales Rose", "Jasmine B."),))))
    assert out == "conflict"


def test_editor_only_records_stay_on_the_strict_surname():
    t = "The Oxford Handbook of Trust"
    src = n("openalex", openalex(title=t, authors=(), year=2020))
    src["editors"] = ["Kristin Rose"]
    cr = n("crossref", crossref(title=t, authors=(), editors=(("Gonzales Rose", "Kristin"),),
                                typ="book", year="2020"))
    assert bb.identity_outcome(src, cr)[0] == "conflict"


def test_compound_surname_needs_an_equal_title():
    # Under a subtitle-only title the surname rule stays strict.
    src = n("s2", s2(title="On the Nature of Trust: A Study", authors=("Kristin Rose",)))
    cr = n("crossref", crossref(authors=(("Gonzales Rose", "Kristin"),)))
    assert bb.identity_outcome(src, cr)[0] == "conflict"


def test_compound_surname_is_a_suffix_not_a_prefix():
    out, _ = bb.identity_outcome(n("s2", s2(authors=("Kristin Rose",))),
                                 n("crossref", crossref(authors=(("Rose Gonzales", "Kristin"),))))
    assert out == "conflict"


def test_same_surname_itself_stays_strict():
    # doi_names_two_works binds it for DOI merges: no suffix rule there.
    assert not bb._same_surname("Smith", "Jones Smith")
    assert bb.doi_names_two_works("A", "Smith", "B", "Jones Smith")


def test_first_authors_in_another_order_match_under_an_equal_title():
    # OpenAlex lists Joly Chock first, CrossRef Matheson first.
    t = "Epistemic Trespassing and Expertise"
    src = n("openalex", openalex(title=t, authors=("Rebecca Joly Chock", "Jonathan Matheson"),
                                 year=2023, typ="article"))
    cr = n("crossref", crossref(title=t, year="2023",
                                authors=(("Matheson", "Jonathan"), ("Joly Chock", "Rebecca"))))
    out, detail = bb.identity_outcome(src, cr)
    assert out == "matched", detail


def test_another_order_needs_both_first_authors_in_the_other_list():
    t = "Epistemic Trespassing and Expertise"
    src = n("openalex", openalex(title=t, authors=("Ann Lee", "Jonathan Matheson"),
                                 year=2023, typ="article"))
    cr = n("crossref", crossref(title=t, year="2023",
                                authors=(("Matheson", "Jonathan"), ("Joly Chock", "Rebecca"))))
    assert bb.identity_outcome(src, cr)[0] == "conflict"


def test_double_hyphen_subtitle_matches():
    # fricker2016fault: S2 writes the em dash as "--".
    src = n("s2", s2(title="Fault and No-fault Responsibility for Implicit Prejudice"
                           "--A Space for Epistemic Agent-regret", authors=("Miranda Fricker",),
                     year=2016))
    cr = n("crossref", crossref(title="Fault and No-Fault Responsibility for Implicit Prejudice",
                                authors=(("Fricker", "Miranda"),), year="2016"))
    out, detail = bb.identity_outcome(src, cr)
    assert out == "matched", detail


def test_editor_only_work_matches_on_the_editor():
    src = n("openalex", openalex(title="The Oxford Handbook of Trust",
                                 authors=("Judith Simon",), year=2020))
    cr = n("crossref", crossref(title="The Oxford Handbook of Trust", authors=(),
                                editors=(("Simon", "Judith"),), year="2020", typ="book",
                                container=""))
    assert bb.identity_outcome(src, cr)[0] == "matched"
    other = n("crossref", crossref(title="The Oxford Handbook of Trust", authors=(),
                                   editors=(("Baier", "Annette"),), year="2020", typ="book"))
    assert bb.identity_outcome(src, other)[0] == "conflict"


def _reissue_pair(cr_publisher="Cambridge University Press", typ="book"):
    oa = n("openalex", openalex(source={"name": "x", "type": "book series",
                                        "publisher": "Cambridge University Press"}))
    cr = n("crossref", crossref(title="Sources of Normativity",
                                authors=(("Korsgaard", "Christine M."),), year="2001",
                                typ=typ, container="", publisher=cr_publisher,
                                volume="", issue="", page=""))
    return oa, cr


def test_reissue_rule_matches_an_earlier_year():
    oa, cr = _reissue_pair()
    assert bb.identity_outcome(oa, cr)[0] == "matched"


def test_reissue_rule_needs_same_publisher():
    oa, cr = _reissue_pair(cr_publisher="Routledge")
    assert bb.identity_outcome(oa, cr)[0] == "conflict"


def test_reissue_rule_needs_a_book():
    # Not a book: the reissue rule does not fire. A chapter type would match
    # as a reprint instead, so the guard is checked on a misc record.
    oa, cr = _reissue_pair(typ="misc")
    assert bb.identity_outcome(oa, cr)[0] == "conflict"


def test_reprinted_chapter_matches_and_keeps_the_books_year():
    src = n("s2", s2(title="Trust and Antitrust", authors=("Annette Baier",), year=1986))
    cr = n("crossref", crossref(title="Trust and Antitrust", authors=(("Baier", "Annette"),),
                                typ="incollection", container="Moral Prejudices",
                                publisher="Harvard University Press", year="1994"))
    out, detail = bb.identity_outcome(src, cr)
    assert out == "matched" and "reprint" in detail
    _, fields, srcs = bb.build_fields(src, cr, [])
    assert fields["year"] == "1994" and srcs["year"] == "crossref"


def test_reprinted_chapter_needs_the_surname():
    src = n("s2", s2(title="Trust and Antitrust", authors=("John Doe",), year=1986))
    cr = n("crossref", crossref(title="Trust and Antitrust", authors=(("Baier", "Annette"),),
                                typ="incollection", year="1994"))
    assert bb.identity_outcome(src, cr)[0] == "conflict"


def test_chapter_with_editor_only_crossref_matches_and_keeps_both_roles():
    src = n("s2", s2(title="Trust in Science", authors=("Jane Roe",), year=2017, doi=None))
    cr = n("crossref", crossref(title="Trust in Science", authors=(),
                                editors=(("Faulkner", "Paul"),), typ="incollection",
                                container="The Philosophy of Trust",
                                publisher="Oxford University Press", year="2017",
                                volume="", issue="", page=""))
    out, detail = bb.identity_outcome(src, cr)
    assert out == "matched", detail
    _, fields, srcs = bb.build_fields(src, cr, [])
    assert fields["author"] == "Jane Roe" and srcs["author"] == "s2"
    assert fields["editor"] == "Faulkner, Paul" and srcs["editor"] == "crossref"


def test_reissue_with_publisher_from_others():
    s2rec = n("s2", s2(title="Sources of Normativity", authors=("Christine Korsgaard",),
                       year=1996, doi=None, venue=None))
    oa = n("openalex", openalex(year=1996, source={"name": "x", "type": "book series",
                                                   "publisher": "Cambridge University Press"}))
    oa_late = dict(oa, year="1998")
    _, cr = _reissue_pair()
    assert bb.identity_outcome(s2rec, cr)[0] == "conflict"
    assert bb.identity_outcome(s2rec, cr, [oa_late])[0] == "conflict"
    out, detail = bb.identity_outcome(s2rec, cr, [oa])
    assert out == "matched" and "reissue" in detail
    _, fields, srcs = bb.build_fields(s2rec, cr, [oa])
    assert fields["year"] == "1996"


def test_only_the_title_comparable_is_source_only():
    src = n("s2", s2(authors=()))           # year only
    cr = n("crossref", crossref(year=""))   # no year: only the title compares
    assert bb.identity_outcome(src, cr)[0] == "source_only"


def test_crossref_without_title_is_source_only():
    out, _ = bb.identity_outcome(n("s2", s2()), n("crossref", crossref(title="")))
    assert out == "source_only"


def test_crossref_html_title_is_cleaned_and_matches():
    cr = n("crossref", crossref(title="<i>Leviathan</i> &amp; Trust",
                                container="Journal of <b>Ethics</b>"))
    assert cr["title"] == "Leviathan & Trust"
    assert cr["venue"] == "Journal of Ethics"
    src = n("s2", s2(title="Leviathan & Trust"))
    assert bb.identity_outcome(src, cr)[0] == "matched"
    _, fields, _ = bb.build_fields(src, cr, [])
    assert fields["title"] == "Leviathan \\& Trust"


def test_online_first_years_one_apart_match_and_take_the_later():
    src = n("s2", s2(year=2020))
    for basis in ("created", None):
        raw = crossref(year="2019")
        raw["year_basis"] = basis
        cr = n("crossref", raw)
        out, detail = bb.identity_outcome(src, cr)
        assert out == "matched" and "online-first" in detail
        _, fields, srcs = bb.build_fields(src, cr, [])
        assert fields["year"] == "2020" and srcs["year"] == "s2"


def test_the_version_of_record_set_is_the_cleaner_s_own():
    sys.path.insert(0, str(Path(__file__).parent.parent / "hooks"))
    import metadata_cleaner
    assert bb.VERSION_OF_RECORD_BASES is metadata_cleaner._VERSION_OF_RECORD_BASES


def test_a_version_of_record_crossref_year_is_the_citation_year():
    # Measured with the real cleaner (PL-43 Task 5): S2 2020, CrossRef 2019 from
    # any version-of-record date. The later year would be rewritten back to 2019.
    src = n("s2", s2(year=2020))
    for basis in ("published-print", "published", "published-online"):
        raw = crossref(year="2019")
        raw["year_basis"] = basis
        cr = n("crossref", raw)
        assert bb.identity_outcome(src, cr)[0] == "matched"
        _, fields, srcs = bb.build_fields(src, cr, [])
        assert fields["year"] == "2019" and srcs["year"] == "crossref"
    _, fields, srcs = bb.build_fields(n("s2", s2(year=2018)), n("crossref", crossref(year="2019")), [])
    assert fields["year"] == "2019" and srcs["year"] == "crossref"


def test_online_first_needs_the_surname():
    src = n("s2", s2(year=2020, authors=("John Doe",)))
    assert bb.identity_outcome(src, n("crossref", crossref(year="2019")))[0] == "conflict"
    # no surname to compare: kept on its own record (fix round 2), not matched
    src = n("s2", s2(year=2020, authors=()))
    assert bb.identity_outcome(src, n("crossref", crossref(year="2019")))[0] == "source_only"


def test_reissue_rule_never_moves_a_later_source_year():
    oa, cr = _reissue_pair()
    oa["year"] = "2003"
    assert bb.identity_outcome(oa, cr)[0] == "conflict"


# --- build_fields ---------------------------------------------------------------

def test_build_matched_article():
    typ, fields, src = bb.build_fields(n("s2", s2()), n("crossref", crossref()), [])
    assert typ == "article"
    assert fields == {"author": "Müller, Anna", "title": "On the Nature of Trust",
                      "journal": "Ethics", "year": "2019", "volume": "129",
                      "number": "2", "pages": "200-230", "doi": "10.1000/trust"}
    assert set(src) == set(fields)
    assert src["journal"] == "crossref"


def test_build_has_no_url_and_no_abstract():
    _, fields, _ = bb.build_fields(n("s2", s2()), n("crossref", crossref()), [])
    assert "url" not in fields and "abstract" not in fields


def test_absent_fields_stay_absent():
    cr = crossref(volume="", issue="", page="", doi="")
    _, fields, _ = bb.build_fields(n("s2", s2(doi=None)), n("crossref", cr), [])
    for f in ("volume", "number", "pages", "doi"):
        assert f not in fields


def test_locator_fields_never_come_from_another_record():
    cr = crossref(volume="", issue="", page="")
    src = n("s2", s2(journal={"name": "Ethics", "volume": "99", "pages": "1-2"}))
    _, fields, _ = bb.build_fields(src, n("crossref", cr), [])
    assert "volume" not in fields and "pages" not in fields


def test_incollection_gets_booktitle_and_publisher():
    cr = crossref(title="Trust in Science", typ="incollection",
                  container="The Philosophy of Trust", editors=(("Faulkner", "Paul"),),
                  publisher="Oxford University Press", year="2017", volume="", issue="")
    typ, fields, _ = bb.build_fields(n("s2", s2(title="Trust in Science", year=2017)),
                                     n("crossref", cr), [])
    assert typ == "incollection"
    assert fields["booktitle"] == "The Philosophy of Trust"
    assert "journal" not in fields
    assert fields["editor"] == "Faulkner, Paul"
    assert fields["publisher"] == "Oxford University Press"


def test_article_never_carries_publisher_or_editor():
    _, fields, _ = bb.build_fields(n("s2", s2()), n("crossref", crossref(editors=(("X", "Y"),))), [])
    assert "publisher" not in fields and "editor" not in fields


def test_editors_without_authors_become_editor():
    cr = crossref(title="Handbook", authors=(), editors=(("Simon", "Judith"), ("Doe", "J")),
                  typ="book", container="", publisher="Routledge", year="2020",
                  volume="", issue="", page="")
    typ, fields, src = bb.build_fields(n("openalex", openalex(title="Handbook", authors=("Judith Simon",),
                                                              year=2020)),
                                       n("crossref", cr), [])
    assert typ == "book"
    assert fields["editor"] == "Simon, Judith and Doe, J"
    assert "author" not in fields   # the source's "author" list is never mixed in
    assert src["editor"] == "crossref"


def test_reissue_case_takes_the_earlier_year():
    oa, cr = _reissue_pair()
    typ, fields, src = bb.build_fields(oa, cr, [])
    assert typ == "book"
    assert fields["year"] == "1999"
    assert src["year"] == "openalex"
    assert fields["publisher"] == "Cambridge University Press"


def test_reissue_case_from_others():
    s2rec = n("s2", s2(title="Sources of Normativity", authors=("Christine Korsgaard",),
                       year=2001, doi=None, venue=None))
    oa, cr = _reissue_pair()
    _, fields, src = bb.build_fields(s2rec, cr, [oa])
    assert fields["year"] == "1999" and src["year"] == "openalex"


def test_reissue_other_with_another_publisher_is_ignored():
    oa, cr = _reissue_pair()
    oa["publisher"] = "Routledge"
    _, fields, _ = bb.build_fields(n("s2", s2(title="Sources of Normativity",
                                               authors=("Christine Korsgaard",), year=2001)),
                                   cr, [oa])
    assert fields["year"] == "2001"


def test_chapter_keeps_its_books_year():
    cr = crossref(title="Trust and Antitrust", authors=(("Baier", "Annette"),),
                  typ="incollection", container="Moral Prejudices",
                  publisher="Harvard University Press", year="1994", volume="", issue="")
    oa = n("openalex", openalex(title="Trust and Antitrust", authors=("Annette Baier",),
                                year=1986, source={"name": "x", "type": "book series",
                                                   "publisher": "Harvard University Press"}))
    _, fields, _ = bb.build_fields(n("s2", s2(title="Trust and Antitrust",
                                               authors=("Annette Baier",), year=1994)),
                                   n("crossref", cr), [oa])
    assert fields["year"] == "1994"


def test_source_only_type_rules():
    typ, fields, src = bb.build_fields(n("s2", s2(doi=None)), None, [])
    assert typ == "article" and fields["journal"] == "Ethics" and src["journal"] == "s2"
    typ, fields, _ = bb.build_fields(n("s2", s2(venue=None, doi=None)), None, [])
    assert typ == "misc" and "journal" not in fields
    typ, _, _ = bb.build_fields(n("web", {"title": "T", "authors": ["A B"], "date": "2020"}), None, [])
    assert typ == "misc"


def test_source_only_publisher_is_never_emitted():
    jr = {"name": "Mind", "type": "journal", "publisher": "OUP"}
    _, fields, _ = bb.build_fields(n("openalex", openalex(source=jr, typ="article")), None, [])
    assert "publisher" not in fields


def test_unbalanced_brace_value_is_left_out():
    _, fields, _ = bb.build_fields(n("s2", s2(title="A {broken title", doi=None)), None, [])
    assert "title" not in fields


def test_corporate_name_with_and_is_braced():
    out = n("s2", s2(authors=("Society for Science and Technology", "Jane Doe")))
    _, fields, _ = bb.build_fields(out, None, [])
    assert bib_identity.split_author_list(fields["author"]) == [
        "{Society for Science and Technology}", "Jane Doe"]


# --- derive_key / suffixed_key -----------------------------------------------------

def test_derive_key_basic():
    f = {"author": "Müller, Anna", "year": "2019", "title": "On the Nature of Trust"}
    assert bb.derive_key(f, set()) == "muller2019nature"
    assert bb.derive_key(f, {"muller2019nature"}) == "muller2019naturea"
    assert bb.derive_key(f, {"muller2019nature", "muller2019naturea"}) == "muller2019natureb"


def test_derive_key_is_case_insensitive_and_does_not_mutate():
    f = {"author": "Müller, Anna", "year": "2019", "title": "On the Nature of Trust"}
    taken = {"Muller2019Nature"}
    assert bb.derive_key(f, taken) == "muller2019naturea"
    assert taken == {"Muller2019Nature"}


def test_derive_key_past_z():
    f = {"author": "Doe, J", "year": "2000", "title": "Trust"}
    taken = {"doe2000trust"} | {"doe2000trust" + c for c in "abcdefghijklmnopqrstuvwxyz"}
    assert bb.derive_key(f, taken) == "doe2000trustaa"


def test_derive_key_editor_only_no_year_no_title():
    assert bb.derive_key({"editor": "Simon, Judith", "title": "Handbook of Trust"}, set()) \
        == "simon" + "nd" + "handbook"
    assert bb.derive_key({"author": "Doe, Jane", "year": "2001"}, set()) == "doe2001untitled"


def test_derive_key_never_invents_an_author():
    assert bb.derive_key({"year": "2001", "title": "On Trust"}, set()) == "2001trust"
    assert bb.derive_key({"author": "Ζήνων", "year": "2001", "title": "On Trust"}, set()) \
        == "2001trust"


def test_derive_key_word_rules():
    assert bb.derive_key({"author": "Doe, J", "year": "2001", "title": "On It"}, set()) == "doe2001on"
    assert bb.derive_key({"author": "Van Fraassen, Bas", "year": "1980",
                          "title": "The Scientific Image"}, set()) == "vanfraassen1980scientific"
    assert bb.derive_key({"author": "Groß, K", "year": "2001", "title": "Über Vertrauen"},
                         set()) == "gross2001uber"
    assert bb.derive_key({"author": "{World Health Organization}", "year": "2001",
                          "title": "Report"}, set()) == "worldhealthorganization2001report"


def test_suffixed_key():
    import hashlib
    salt = "https://x.org/a|3"
    assert bb.suffixed_key("doe2001trust", salt) == \
        "doe2001trust" + hashlib.sha256(salt.encode("utf-8")).hexdigest()[:6]
    assert bb.suffixed_key("k", "https://x.org/a|1") != bb.suffixed_key("k", "https://x.org/a|2")


# --- web_fields --------------------------------------------------------------------

def test_web_fields_from_meta():
    f = bb.web_fields({"title": "A Page", "authors": ["Jane Doe", "John Roe"],
                       "date": "2021-05-03"}, {},
                      url="https://x.org/a")
    assert f == {"title": "A Page", "author": "Jane Doe and John Roe", "year": "2021",
                 "url": "https://x.org/a"}


def test_web_fields_never_emit_date_or_urldate():
    f = bb.web_fields({"title": "T", "authors": ["A B"], "date": "2021-05-03"}, {},
                      url="https://x.org/a")
    assert "date" not in f and "urldate" not in f


def test_web_fields_with_filled_authors_and_date():
    f = bb.web_fields({"title": "A Page", "authors": [], "date": None},
                      {"authors": ["Jane Doe"], "date": "March 2019"},
                      url="https://x.org/a")
    assert f["author"] == "Jane Doe" and f["year"] == "2019"


def test_web_fields_fill_never_overrides_meta():
    f = bb.web_fields({"title": "Meta Title", "authors": ["Jane Doe"], "date": "2020"},
                      {"title": "Other", "authors": ["X Y"], "date": "1999"})
    assert (f["title"], f["author"], f["year"]) == ("Meta Title", "Jane Doe", "2020")


def test_web_fields_missing_stays_missing():
    f = bb.web_fields({"title": None, "authors": [], "date": None}, {})
    assert f == {}


# --- entry_text ----------------------------------------------------------------------

FIELDS = {"keywords": "trust, High", "note": "CORE ARGUMENT: x", "doi": "10.1/x",
          "pages": "1--2", "title": "On {T}rust: 50% \\& more", "year": "2019",
          "author": "M{\\\"u}ller, Anna and Doe, J", "journal": "Ethics",
          "volume": "3", "number": "1", "zzz": "last", "abstract": "aaa"}


def test_entry_text_order():
    text = bb.entry_text("article", "muller2019trust", FIELDS)
    names = [f.name for f in bib_fields.iter_fields(text)]
    assert names == ["author", "title", "journal", "year", "volume", "number", "pages",
                     "doi", "note", "keywords", "abstract", "zzz"]
    assert text.startswith("@article{muller2019trust,\n")
    assert text.rstrip().endswith("}")


def test_entry_text_round_trips_through_parse_entry_fields():
    text = bb.entry_text("article", "muller2019trust", FIELDS)
    assert bib_fields.parse_entry_fields(text) == FIELDS


def test_entry_text_parses_with_pybtex_and_validates(tmp_path):
    fields = dict(FIELDS)
    fields["author"] = "Müller, Anna and Doe, J"
    text = bb.entry_text("article", "muller2019trust", fields)
    db = parse_string(text, "bibtex")
    assert db.entries["muller2019trust"].fields["title"] == FIELDS["title"]
    p = tmp_path / "x.bib"
    p.write_text(text, encoding="utf-8")
    assert bib_validator.validate_bib(p) == {"valid": True, "errors": []}


def test_entry_text_skips_empty_and_collapses_newlines():
    text = bb.entry_text("misc", "k", {"title": "A\n@article{evil}\n x", "note": "",
                                       "author": "Doe, J", "year": "2001"})
    assert "\n@" not in text
    assert "note" not in bib_fields.parse_entry_fields(text)
    assert bib_fields.parse_entry_fields(text)["title"] == "A @article{evil} x"


def test_entry_text_rejects_unbalanced_values_and_bad_keys():
    with pytest.raises(ValueError):
        bb.entry_text("misc", "k", {"title": "A {b"})
    with pytest.raises(ValueError):
        bb.entry_text("misc", "k", {"title": "A }b{"})
    with pytest.raises(ValueError):
        bb.entry_text("misc", "bad key", {"title": "A"})
    with pytest.raises(ValueError):
        bb.entry_text("mi sc", "k", {"title": "A"})


def test_built_entries_validate(tmp_path):
    """Every entry build_fields makes for a matched article, a chapter and a
    reissued book passes the strict gate Task 5 runs."""
    oa, cr = _reissue_pair()
    chapter = crossref(title="Trust in Science", typ="incollection",
                       container="The Philosophy of Trust", editors=(("Faulkner", "Paul"),),
                       publisher="Oxford University Press", year="2017", volume="", issue="")
    texts = []
    for i, (src, c) in enumerate([(n("s2", s2()), n("crossref", crossref())),
                                  (n("s2", s2(title="Trust in Science", year=2017)),
                                   n("crossref", chapter)),
                                  (oa, cr)]):
        typ, fields, _ = bb.build_fields(src, c, [])
        texts.append(bb.entry_text(typ, bb.derive_key(fields, set()) + str(i), fields))
    p = tmp_path / "x.bib"
    p.write_text("\n".join(texts), encoding="utf-8")
    assert bib_validator.validate_bib(p) == {"valid": True, "errors": []}


# --- fix round 2 ----------------------------------------------------------------------

def _editor_only_chapter(year):
    return n("crossref", crossref(title="Trust and Antitrust", authors=(),
                                  editors=(("Faulkner", "Paul"),), typ="incollection",
                                  container="Moral Prejudices", year=year,
                                  publisher="Harvard University Press"))


def test_year_differs_and_no_comparable_surname_is_source_only():
    # reprint shape: Baier 1986 vs an editor-only CrossRef chapter 1994
    src = n("s2", s2(title="Trust and Antitrust", authors=("Annette Baier",), year=1986))
    out, detail = bb.identity_outcome(src, _editor_only_chapter("1994"))
    assert out == "source_only" and "1986" in detail and "1994" in detail
    # online-first shape: Roe 2018 vs editor-only chapter 2017
    src = n("s2", s2(title="Trust and Antitrust", authors=("Jane Roe",), year=2018))
    assert bb.identity_outcome(src, _editor_only_chapter("2017"))[0] == "source_only"


def test_year_differs_with_another_title_is_still_conflict():
    src = n("s2", s2(title="Something Else Entirely", authors=("Annette Baier",), year=1986))
    assert bb.identity_outcome(src, _editor_only_chapter("1994"))[0] == "conflict"


def test_source_only_title_is_escaped():
    _, fields, _ = bb.build_fields(n("s2", s2(title="Trust & Risk: 50% #1", doi=None)), None, [])
    assert fields["title"] == "Trust \\& Risk: 50\\% \\#1"
    assert fields["journal"] == "Ethics"


def test_escaping_is_idempotent_and_spares_identifiers():
    _, fields, _ = bb.build_fields(n("s2", s2(title="A \\& B", doi="10.1000/a%2Fb#c")), None, [])
    assert fields["title"] == "A \\& B"
    assert fields["doi"] == "10.1000/a%2fb#c"
    f = bb.web_fields({"title": "Q&A", "authors": ["AT&T Labs"], "date": "2020"}, {},
                      url="https://x.org/a?b=1%20c#frag")
    assert f["title"] == "Q\\&A" and f["author"] == "AT\\&T Labs"
    assert f["url"] == "https://x.org/a?b=1%20c#frag"


def test_fuller_source_title_via_subtitle_is_escaped():
    src = n("s2", s2(title="On the Nature of Trust: Risk & Reward"))
    cr = n("crossref", crossref())
    assert bb.identity_outcome(src, cr)[0] == "matched"
    _, fields, srcs = bb.build_fields(src, cr, [])
    assert fields["title"] == "On the Nature of Trust: Risk \\& Reward" and srcs["title"] == "s2"


def test_escaped_entry_round_trips(tmp_path):
    typ, fields, _ = bb.build_fields(n("s2", s2(title="Trust & Risk: 50% #1", doi=None)), None, [])
    text = bb.entry_text(typ, "doe2019trust", fields)
    assert bib_fields.parse_entry_fields(text) == fields
    assert parse_string(text, "bibtex").entries["doe2019trust"].fields["title"] == fields["title"]
    p = tmp_path / "x.bib"
    p.write_text(text, encoding="utf-8")
    assert bib_validator.validate_bib(p) == {"valid": True, "errors": []}


def test_web_fields_split_one_comma_joined_author_string():
    # Measured: deepmind.google puts nine authors in one author meta, comma-joined.
    f = bb.web_fields({"title": "T", "authors": [
        "Victoria Krakovna, Jonathan Uesato, Vladimir Mikulik"]}, {},
        url="https://x.org/a")
    assert f["author"] == "Victoria Krakovna and Jonathan Uesato and Vladimir Mikulik"


def test_web_fields_split_two_full_names_and_semicolons():
    f = bb.web_fields({"title": "T", "authors": ["Jane Doe, John Roe"]}, {})
    assert f["author"] == "Jane Doe and John Roe"
    f = bb.web_fields({"title": "T", "authors": ["Doe, Jane; Roe, John"]}, {})
    assert f["author"] == "Doe, Jane and Roe, John"


def test_web_fields_keep_one_inverted_name():
    f = bb.web_fields({"title": "T", "authors": ["Doe, Jane"]}, {})
    assert f["author"] == "Doe, Jane"


# --- PL-43 part 1: measured false conflicts (run pl43-t1) ---------------------

@pytest.mark.parametrize("a,b", [
    ("Kassar", "El Kassar"),      # S2 "Nadja El Kassar" vs CrossRef family "El Kassar"
    ("Alanezi", "Al-Anezi"),      # OpenAlex vs CrossRef
    ("Mızrak", "Mizrak"),         # dotless i (S2) vs CrossRef
    ("O'Neill", "ONeill"),
    ("Neill", "O'Neill"),
    ("Beauvoir", "de Beauvoir"),
    ("Kassar", "El-Kassar"),
])
def test_one_surname_written_two_ways_agrees(a, b):
    assert bb._same_surname(a, b) and bb._same_surname(b, a)


@pytest.mark.parametrize("a,b", [("Chen", "Jiang"), ("Deng", "邓"), ("Kassar", "Kass"),
                                 ("Smith", ""),
                                 ("Smith", "Jones Smith"), ("Smith", "Jones-Smith"),
                                 # a one-word surname vs an institution's last word
                                 ("Media", "Korean Institute of Smart Media"),
                                 ("Ukraine", "University of Economics and Law, Ukraine")])
def test_other_surnames_still_disagree(a, b):
    assert not bb._same_surname(a, b) and not bb._same_surname(b, a)


def test_el_kassar_pair_matches_as_online_first():
    # s2_1_q3.json record 2 against CrossRef 10.1080/02691728.2020.1839592.
    t = "The Powers of Individual and Collective Intellectual Self-Trust in Dealing with Epistemic Injustice"
    src = n("s2", s2(title=t, authors=("Nadja El Kassar",), year=2020,
                     doi="10.1080/02691728.2020.1839592"))
    cr = n("crossref", crossref(title=t, authors=(("El Kassar", "Nadja"),), year="2021",
                                doi="10.1080/02691728.2020.1839592"))
    out, detail = bb.identity_outcome(src, cr)
    assert out == "matched", detail


def test_a_double_escaped_no_break_space_is_no_title_disagreement():
    # CrossRef 10.2139/ssrn.4898213 as served (cached lookup, run pl43-t1).
    t = "Critique of Generative AI Can Harm Learning Study Design"
    src = n("s2", s2(title=t, authors=("Steffi Tan",), year=2024, doi="10.2139/ssrn.4898213"))
    raw = crossref(title=t + "&amp;nbsp;", authors=(("Tan", "Steffi"),), year=2024,
                   doi="10.2139/ssrn.4898213", typ="misc", container="")
    cr = n("crossref", raw)
    assert cr["title"] == t
    assert bb.identity_outcome(src, cr)[0] == "matched"
    assert n("crossref", crossref(title="A&nbsp;B"))["title"] == "A B"
    assert n("crossref", crossref(title="A &amp;amp; B"))["title"] == "A &amp; B"


def _carter(doi_s, doi_c):
    t = "Intellectual autonomy, epistemic dependence and cognitive enhancement"
    src = n("s2", s2(title=t, authors=("J. Carter",), year=2017, doi=doi_s,
                     venue="Synthese"))
    cr = n("crossref", crossref(title=t, authors=(("Carter", "J. Adam"),), year="2020",
                                doi=doi_c, container="Synthese"))
    return src, cr


def test_same_doi_any_year_gap_is_online_first():
    # s2_1_q2.json record 0: S2 2017 (online), CrossRef 2020 (published-print).
    src, cr = _carter("10.1007/s11229-017-1549-y", "10.1007/s11229-017-1549-y")
    out, detail = bb.identity_outcome(src, cr)
    assert out == "matched" and "online-first: s2 2017, crossref 2020" in detail
    _, fields, origin = bb.build_fields(src, cr, [])
    assert fields["year"] == "2020" and origin["year"] == "crossref"


def test_a_year_gap_without_a_shared_doi_stays_a_conflict():
    src, cr = _carter(None, "10.1007/s11229-017-1549-y")
    assert bb.identity_outcome(src, cr)[0] == "conflict"
    src, cr = _carter("10.1007/other", "10.1007/s11229-017-1549-y")
    assert bb.identity_outcome(src, cr)[0] == "conflict"
    # the same DOI does not excuse another first author
    src, cr = _carter("10.1007/s11229-017-1549-y", "10.1007/s11229-017-1549-y")
    cr["authors"] = ["Jones, Ann"]
    assert bb.identity_outcome(src, cr)[0] == "conflict"


def test_same_doi_wider_gap_follows_the_version_of_record_rule():
    # Source later by more than one year on its own DOI: the source year,
    # unless CrossRef's year has a version-of-record basis.
    t = "Intellectual autonomy, epistemic dependence and cognitive enhancement"
    src = n("s2", s2(title=t, authors=("J. Carter",), year=2020, doi="10.1007/c", venue="Synthese"))
    for basis, want in (("created", "2020"), (None, "2020"), ("published-print", "2017")):
        raw = crossref(title=t, authors=(("Carter", "J. Adam"),), year="2017", doi="10.1007/c",
                       container="Synthese")
        raw["year_basis"] = basis
        cr = n("crossref", raw)
        assert bb.identity_outcome(src, cr)[0] == "matched"
        _, fields, _ = bb.build_fields(src, cr, [])
        assert fields["year"] == want, basis


def test_doi_names_two_works():
    j = "AI-based cognitive offloading by students in higher education"
    c = "Supporting or Replacing Students'Reasoning? Cognitive Offloading"
    assert bb.doi_names_two_works(c, "Chen", j, "Jiang")
    assert not bb.doi_names_two_works(c, "Chen", c, "Jiang")           # one title
    assert not bb.doi_names_two_works(c, "Kassar", j, "El Kassar")    # one person
    assert not bb.doi_names_two_works("Intellectual Autonomy", "Smith",
                                  "Intellectual Autonomy: Epistemic Dependence", "Jones")
    assert not bb.doi_names_two_works(c, "", j, "Jiang")              # nothing to compare


# --- record_is_entry (PL-70): is the record fetched by id this entry? ----------

def _entry(author="Müller, Anna", title="On the Nature of Trust", year="2019",
           etype="article", publisher=None, editor=None):
    fields = {"title": title}
    for k, v in (("author", author), ("year", year), ("publisher", publisher),
                 ("editor", editor)):
        if v is not None:
            fields[k] = v
    return {"entry_type": etype, "key": "k", "fields": fields}


def test_record_is_entry_same_work():
    assert bb.record_is_entry(n("s2", s2()), _entry()) is True


def test_record_is_entry_accepts_a_reissue():
    # The entry carries the later book year; the record is the earlier printing,
    # from a source that names the same publisher.
    src = {"name": "Harvard University Press", "type": "book",
           "publisher": "Harvard University Press"}
    live = n("openalex", openalex(year=1996, source=src))
    entry = _entry(author="Korsgaard, Christine M.", title="Sources of Normativity",
                   year="1999", etype="book", publisher="Harvard University Press")
    assert bb.record_is_entry(live, entry) is True
    # Not a reissue without the publisher, or for a non-book entry, or a later year.
    assert bb.record_is_entry(live, _entry(
        author="Korsgaard, Christine M.", title="Sources of Normativity",
        year="1999", etype="book", publisher="Oxford University Press")) is False
    assert bb.record_is_entry(live, _entry(
        author="Korsgaard, Christine M.", title="Sources of Normativity",
        year="1999", etype="article", publisher="Harvard University Press")) is False
    later = n("openalex", openalex(year=2003, source=src))
    assert bb.record_is_entry(later, entry) is False


def test_record_is_entry_another_year_is_another_work():
    assert bb.record_is_entry(n("s2", s2(year=2018)), _entry()) is False


def test_record_is_entry_subtitle_variant_needs_the_year():
    long_title = "On the Nature of Trust: A Study"
    assert bb.record_is_entry(n("s2", s2(title=long_title, year=2018)), _entry()) is False
    assert bb.record_is_entry(n("s2", s2(title=long_title, year=2019)), _entry()) is True


def test_record_is_entry_other_title_is_false():
    assert bb.record_is_entry(n("s2", s2(title="Trust and Betrayal")), _entry()) is False


def test_record_is_entry_given_names_must_agree():
    live = n("s2", s2(authors=("Anna Müller",)))
    assert bb.record_is_entry(live, _entry(author="Müller, Hans")) is False
    assert bb.record_is_entry(live, _entry(author="Müller, A.")) is True
    # Without given names on one side the surname decides.
    assert bb.record_is_entry(live, _entry(author="Müller")) is True
    assert bb.record_is_entry(live, _entry(author="Schmidt")) is False


def test_record_is_entry_abstains_without_a_year_or_a_first_author():
    live = n("s2", s2())
    assert bb.record_is_entry(live, _entry(year=None)) is None
    assert bb.record_is_entry(live, _entry(author=None)) is None
    assert bb.record_is_entry(n("s2", s2(year=None)), _entry()) is None
    assert bb.record_is_entry(n("s2", s2(authors=())), _entry()) is None
    assert bb.record_is_entry(n("s2", s2(title=None)), _entry()) is None
    # A title that disagrees is a no, not an abstention.
    assert bb.record_is_entry(n("s2", s2(title="Other", year=None)), _entry()) is False


def test_record_is_entry_editors_stand_in_for_authors():
    live = n("openalex", openalex(title="A Volume", authors=("Anna Müller",), year=2019))
    entry = _entry(author=None, editor="Müller, Anna", title="A Volume")
    assert bb.record_is_entry(live, entry) is True


def test_record_is_entry_same_title_author_year_in_another_container_passes():
    # The documented residual: no new comparator compares the container, so
    # another edition of the same work in the same year by the same author is
    # taken for the entry (provenance, the id being the pick's own, is the
    # primary control).
    live = n("s2", s2(venue="Mind"))
    assert bb.record_is_entry(live, _entry()) is True


# --- the --source-ids sidecar: one reader, one writer ---------------------------

def test_source_ids_round_trip(tmp_path):
    p = tmp_path / "json" / "source_ids-domain-1.json"
    ids = {"a2019": {"source": "s2", "id": "abc"},
           "b2000": {"source": "openalex", "id": "W1"},
           "c1999": {"source": "core", "id": "77"}}
    bb.write_source_ids(p, ids)
    assert bb.read_source_ids(p) == ids
    import json
    assert json.loads(p.read_text(encoding="utf-8"))["version"] == 1


@pytest.mark.parametrize("payload", [
    "not json", "[]", '{"version": 2, "entries": {}}', '{"version": true, "entries": {}}',
    '{"version": 1}', '{"version": 1, "entries": []}',
    '{"version": 1, "entries": {"k": "s2"}}',
    '{"version": 1, "entries": {"k": {"source": "crossref", "id": "x"}}}',
    '{"version": 1, "entries": {"k": {"source": "s2", "id": ""}}}',
    '{"version": 1, "entries": {"k": {"source": "s2", "id": 5}}}',
])
def test_source_ids_reader_refuses_a_bad_file(tmp_path, payload):
    p = tmp_path / "s.json"
    p.write_text(payload, encoding="utf-8")
    with pytest.raises(ValueError):
        bb.read_source_ids(p)


def test_source_ids_writer_refuses_a_bad_mapping(tmp_path):
    with pytest.raises(ValueError):
        bb.write_source_ids(tmp_path / "s.json", {"k": {"source": "web", "id": "x"}})
    assert not (tmp_path / "s.json").exists()


def test_source_ids_reader_names_a_missing_file(tmp_path):
    with pytest.raises(ValueError):
        bb.read_source_ids(tmp_path / "nope.json")


def test_written_decodes_a_latex_escape_a_source_served():
    """PL-89: the bib step's validation refuses a LaTeX diacritic escape."""
    assert bb._written("title", 'G{\\"o}del and T\\"urkiye') == "Gödel and Türkiye"
    assert bb._written("url", 'https://x.org/G\\"o') == 'https://x.org/G\\"o'
    assert bib_validator.check_latex_escapes("", bb._written("author", "Caf\\'e, Jean")) == []


@pytest.mark.parametrize("a,b,want", [
    ("Timothy R. Levine", "{Timothy R. Levine}", True),     # PL-82, the box run
    ("Timothy Levine", "{Timothy R. Levine}", False),       # the initial is not the other's
    ("Anna R. Hall", "{R. Hall}", False),                   # no given name beyond an initial
    ("D. Angelo", "{D'Angelo}", False),                     # an elided particle
    ("John Angelo", "{D'Angelo}", False),
    ("T. R. Levine", "{T. R. Levine}", False),             # initials only
    ("T. Robert Levine", "{T. Robert Levine}", True),
    ("Timothy R. M. Levine", "{Timothy R. Levine}", False),  # not the whole name
    ("John D. Angelo", "{John D'Angelo}", False),          # two names, not one
])
def test_a_family_only_name_may_carry_the_others_middle_initial(a, b, want):
    assert bb.same_person_same_title(a, b) is want
    assert bb.same_person_same_title(b, a) is want


def test_normalize_decodes_latex_escapes_so_a_live_record_is_its_entry():
    """PL-89: `_written` decodes escapes into the bib, so the live record
    compared with it must be decoded the same way."""
    live = bb.normalize("s2", {"title": 'G{\\"o}del and the Mind', "year": 2001,
                               "authors": [{"name": 'Karl M{\\"u}ller'}]})
    assert live["title"] == "Gödel and the Mind"
    assert live["authors"] == ["Karl Müller"]
    entry = {"entry_type": "article",
             "fields": {"title": bb._written("title", 'G{\\"o}del and the Mind'),
                        "author": bb._written("author", 'M{\\"u}ller, Karl'),
                        "year": "2001"}}
    assert bb.record_is_entry(live, entry) is True


# --- PL-103: a compound surname cut by the source, under the source's own DOI --
# desio2021four, phillit-service review a81d02be486b4058 (2026-12-06): S2
# "F. D. de Sio" (a wrong initial for "Santoni"), CrossRef "Santoni de Sio,
# Filippo", one DOI. Delivered as "de Sio, F. D." without its DOI.

_GAPS = "Four Responsibility Gaps with Artificial Intelligence: Why they Matter and How to Address them"
_GAPS_DOI = "10.1007/s13347-021-00450-x"


def _desio_s2(**kw):
    rec = dict(title=_GAPS, authors=("F. D. de Sio", "G. Mecacci"), year=2021,
               doi=_GAPS_DOI, venue="Philosophy & Technology")
    rec.update(kw)
    return n("s2", s2(**rec))


def _desio_cr(**kw):
    rec = dict(title=_GAPS, authors=(("Santoni de Sio", "Filippo"), ("Mecacci", "Giulio")),
               year="2021", doi=_GAPS_DOI, container="Philosophy & Technology")
    rec.update(kw)
    return n("crossref", crossref(**rec))


def test_a_cut_compound_surname_under_the_sources_own_doi_matches():
    out, detail = bb.identity_outcome(_desio_s2(), _desio_cr())
    assert out == "matched", detail
    assert "compound surname" in detail
    _type, fields, _origin = bb.build_fields(_desio_s2(), _desio_cr(), [])
    assert fields["author"].startswith("Santoni de Sio, Filippo")
    assert fields["doi"] == _GAPS_DOI


@pytest.mark.parametrize("s2_kw, cr_kw", [
    ({"doi": None}, {}),                                     # no DOI of the source's own
    ({"doi": "10.1007/other"}, {}),                          # another DOI
    ({"year": 2022}, {}),                                    # another year
    ({"title": "Four Responsibility Gaps"}, {}),             # only the main title
    ({"authors": ("F. D. de Sio", "A. Smith")}, {}),         # the second author differs
    ({"authors": ("F. D. de Sio",)}, {}),                    # another number of authors
    ({"authors": ("F. D. Mecacci", "G. Mecacci")}, {}),      # not part of the compound
    ({}, {"authors": (("de Sio Santoni", "Filippo"), ("Mecacci", "Giulio"))}),  # a head
])
def test_a_cut_compound_surname_needs_doi_title_year_and_roster(s2_kw, cr_kw):
    out, detail = bb.identity_outcome(_desio_s2(**s2_kw), _desio_cr(**cr_kw))
    assert out != "matched"
    assert "compound surname" not in detail   # the new rule itself did not fire


def test_the_compound_rule_never_shortens_the_sources_surname():
    """The reverse shape (CrossRef cut) is no business of this rule; PL-80's
    same_person_same_title decides it."""
    out, detail = bb.identity_outcome(
        _desio_s2(authors=("Filippo Santoni de Sio", "G. Mecacci")),
        _desio_cr(authors=(("de Sio", "F. D."), ("Mecacci", "Giulio"))))
    assert "compound surname" not in detail
    assert not bb._compound_under_one_doi(
        _desio_s2(authors=("Filippo Santoni de Sio", "G. Mecacci")),
        _desio_cr(authors=(("de Sio", "F. D."), ("Mecacci", "Giulio"))))


def test_a_one_word_title_never_takes_the_compound_rule():
    out, detail = bb.identity_outcome(_desio_s2(title="Responsibility"),
                                      _desio_cr(title="Responsibility"))
    assert out != "matched" and "compound surname" not in detail
