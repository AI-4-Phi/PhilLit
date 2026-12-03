"""Tests for source-authority handling in metadata_cleaner.py.

Fix for the year-corruption defect: broad
keyword-search dumps (s2_*, openalex_*, ...) must never overwrite a
field value; only entry-scoped CrossRef verification files (verify_*)
carry correction authority. A same-DOI year disagreement across pooled
sources is surfaced as a warning when it makes the cleaner abstain; one an
entry-scoped record settles is not.
"""

import json
import re
import sys
from pathlib import Path

import pytest

# Add hooks directory to path
HOOKS_DIR = Path(__file__).parent.parent / "hooks"
sys.path.insert(0, str(HOOKS_DIR))

from metadata_cleaner import (
    build_metadata_index,
    clean_bibtex,
    find_api_entry_by_doi,
    find_doi_year_conflicts,
    marker_removed_fields,
    _year_key,
)



def assert_no_cleaned_marker(content: str) -> None:
    """Assert the cleaner wrote no METADATA_CLEANED marker.

    NOT `assert "METADATA_CLEANED" not in content`: before the cleaner's
    `_BraceWriter._encode` override, pybtex escaped the underscore on write
    (`METADATA\\_CLEANED`, and `METADATA\\\\_CLEANED` on a second round-trip),
    so the plain-string form never appeared and that assertion could never
    fail. The cleaner now writes the plain form, but bibs cleaned earlier
    still carry the escaped ones, so match the same backslash-tolerant shape
    cleaning_marker.MARKER_STRIP_RE uses.
    """
    assert not re.search(r"METADATA\\*_CLEANED", content), content


SPARROW_DOI = "10.1111/j.1468-5930.2007.00346.x"

# Broad Semantic Scholar topic-search dump: returns the Sparrow paper as a
# side-hit with S2's wrong year (2019). Filename s2_* sorts BEFORE verify_*.
S2_DUMP = {
    "status": "success",
    "source": "semantic_scholar",
    "results": [
        {
            "title": "Killer Robots",
            "year": 2019,
            "doi": SPARROW_DOI,
            "journal": {"name": "Journal of Applied Philosophy"},
        }
    ],
}

# Entry-scoped CrossRef verification (verify_paper.py --doi output shape):
# the authoritative record, correct year.
VERIFY_RESULT = {
    "status": "success",
    "source": "crossref",
    "results": [
        {
            "title": "Killer Robots",
            "container_title": "Journal of Applied Philosophy",
            "year": 2007,
            # verify_paper.py records WHICH CrossRef date field supplied the
            # year; only a version-of-record field licenses an overwrite.
            "year_basis": "published-print",
            "doi": SPARROW_DOI,
            "volume": "24",
            "issue": "1",
            "page": "62-77",
            "publisher": "Wiley",
        }
    ],
}

SPARROW_BIB_CORRECT = """@article{sparrow2007,
  author = {Sparrow, Robert},
  title = {Killer Robots},
  journal = {Journal of Applied Philosophy},
  year = {2007},
  doi = {10.1111/j.1468-5930.2007.00346.x}
}"""


def make_json_dir(tmp_path, files):
    """Write {filename: payload} dicts into tmp_path/json and return the dir."""
    json_dir = tmp_path / "json"
    json_dir.mkdir()
    for name, payload in files.items():
        (json_dir / name).write_text(json.dumps(payload), encoding="utf-8")
    return json_dir


class TestSourceTagging:
    def test_entries_tagged_with_source_file_and_scope(self, tmp_path):
        """Every pooled entry records its source filename; verify_* files are
        entry-scoped, broad search dumps are not."""
        json_dir = make_json_dir(tmp_path, {
            "s2_roff.json": S2_DUMP,
            "verify_3_sparrow2007.json": VERIFY_RESULT,
        })

        index = build_metadata_index(json_dir)

        by_file = {e["source_file"]: e for e in index.entries}
        assert by_file["s2_roff.json"]["entry_scoped"] is False
        assert by_file["verify_3_sparrow2007.json"]["entry_scoped"] is True

    def test_domain_prefixed_verify_file_is_still_scoped(self, tmp_path):
        """Back-compat pin for the naming the corpora actually use. NOTE this
        no longer tests the filename at all - the file qualifies because it is
        a single-result CrossRef envelope. See
        TestAuthorityIsKeyedOnContentNotFilename for the rule itself."""
        json_dir = make_json_dir(tmp_path, {
            "domain-1_VERIFY_bainbridge1983.json": VERIFY_RESULT,
        })

        index = build_metadata_index(json_dir)

        assert index.entries[0]["entry_scoped"] is True


class TestAuthorityIsKeyedOnContentNotFilename:
    """`entry_scoped` used to require "verify_" in the filename,
    which was wrong in both directions. Measured over the 45 local corpora:
    262 genuine single-work CrossRef lookups saved under other names lost
    correction authority, and the filename could equally grant it to a broad
    dump. Authority now follows the envelope: CrossRef + exactly one result.
    """

    def test_single_work_crossref_lookup_is_scoped_whatever_its_name(self, tmp_path):
        """D1, observed 262 times locally: a per-DOI CrossRef lookup saved as
        crossref_*.json was "trusted to acquit but not to convict" - its
        journal/volume/pages still protected fields from stripping, but it
        could not correct a wrong year."""
        json_dir = make_json_dir(tmp_path, {
            "crossref_williams_deed.json": VERIFY_RESULT,
        })

        index = build_metadata_index(json_dir)

        assert index.entries[0]["entry_scoped"] is True

    def test_multi_result_crossref_dump_is_not_scoped_even_when_named_verify(self, tmp_path):
        """D2: a BROAD CrossRef search saved as verify_*.json used to mark
        every record in it entry-scoped, letting one erroneous record
        authorize the very year rewrite the gate exists to refuse."""
        broad = json.loads(json.dumps(VERIFY_RESULT))
        broad["results"].append({
            "title": "Some Other Paper", "year": 1999,
            "doi": "10.1111/other", "container_title": "Elsewhere",
        })
        json_dir = make_json_dir(tmp_path, {"verify_search.json": broad})

        index = build_metadata_index(json_dir)

        assert [e["entry_scoped"] for e in index.entries] == [False, False]

    def test_non_crossref_source_is_never_scoped(self, tmp_path):
        """The api_source conjunct is retained and load-bearing: 11 multi-result
        verify_*.json files in the local corpora are Semantic Scholar dumps -
        the source class that caused the original corruption."""
        json_dir = make_json_dir(tmp_path, {"verify_habernal.json": S2_DUMP})

        index = build_metadata_index(json_dir)

        assert index.entries[0]["entry_scoped"] is False

    def test_empty_result_envelope_contributes_no_records(self, tmp_path):
        """The 181 verify_* files that lose the tag are all not_found/error
        envelopes with results: [] - they supply no records, which is why
        dropping the filename rule needs no legacy fallback."""
        json_dir = make_json_dir(tmp_path, {
            "verify_missing.json": {"status": "error", "source": "crossref",
                                    "results": [], "count": 0},
        })

        index = build_metadata_index(json_dir)

        assert index.entries == []


class TestDoiLookupPriority:
    def test_verify_record_outranks_earlier_broad_dump(self, tmp_path):
        """s2_roff.json sorts alphabetically before verify_*.json, so pool
        order alone would return the wrong (2019) record. The entry-scoped
        verify record must win regardless of filename sort."""
        json_dir = make_json_dir(tmp_path, {
            "s2_roff.json": S2_DUMP,
            "verify_3_sparrow2007.json": VERIFY_RESULT,
        })
        index = build_metadata_index(json_dir)

        api_entry = find_api_entry_by_doi(SPARROW_DOI, index)

        assert api_entry["source_file"] == "verify_3_sparrow2007.json"
        assert api_entry["year"] == 2007

    def test_broad_dump_still_matches_when_no_verify_file(self, tmp_path):
        """Without a verify file, first-match behavior is unchanged (broad
        dumps still gate cleaning; they just lose correction authority in
        plan_entry_cleaning, Task 3)."""
        json_dir = make_json_dir(tmp_path, {"s2_roff.json": S2_DUMP})
        index = build_metadata_index(json_dir)

        api_entry = find_api_entry_by_doi(SPARROW_DOI, index)

        assert api_entry is not None
        assert api_entry["source_file"] == "s2_roff.json"

    def test_two_verify_files_first_in_pool_order_wins(self, tmp_path):
        """Tie-break pin: when two entry-scoped verify files carry the same
        DOI, the alphabetically-earlier one wins (pool order among equal
        rank). Task 4's conflict warning makes any disagreement visible."""
        other_verify = json.loads(json.dumps(VERIFY_RESULT))
        other_verify["results"][0]["year"] = 2008
        json_dir = make_json_dir(tmp_path, {
            "verify_1_sparrow2007.json": other_verify,
            "verify_3_sparrow2007.json": VERIFY_RESULT,
        })
        index = build_metadata_index(json_dir)

        api_entry = find_api_entry_by_doi(SPARROW_DOI, index)

        assert api_entry["source_file"] == "verify_1_sparrow2007.json"
        assert api_entry["year"] == 2008


# Sparse entry-scoped record: a verify_paper.py --doi lookup that resolved
# only partial metadata (year missing). Must NOT authorize a correction,
# and must NOT let the broad dump's wrong year through either (gate #3
# requires api_entry.get("year") truthy on the SELECTED record).
VERIFY_RESULT_NO_YEAR = {
    "status": "success",
    "source": "crossref",
    "results": [
        {
            "title": "Killer Robots",
            "container_title": "Journal of Applied Philosophy",
            "year": None,
            "doi": SPARROW_DOI,
            "volume": "24",
            "issue": "1",
            "page": "62-77",
            "publisher": "Wiley",
        }
    ],
}

SPARROW_BIB_WRONG_YEAR = """@article{sparrow2007,
  author = {Sparrow, Robert},
  title = {Killer Robots},
  journal = {Journal of Applied Philosophy},
  year = {1999},
  doi = {10.1111/j.1468-5930.2007.00346.x}
}"""


class TestYearCorrectionAuthority:
    def test_regression_correct_year_not_overwritten_by_broad_dump(self, tmp_path):
        """The observed corruption (Sparrow 2007 -> 2019): bib year is correct
        and CrossRef-verified; an s2 dump with the same DOI and a wrong year
        sorts first. The year must stay 2007 with no METADATA_CLEANED marker."""
        json_dir = make_json_dir(tmp_path, {
            "s2_roff.json": S2_DUMP,
            "verify_3_sparrow2007.json": VERIFY_RESULT,
        })
        bib_file = tmp_path / "test.bib"
        bib_file.write_text(SPARROW_BIB_CORRECT, encoding="utf-8")

        result = clean_bibtex(bib_file, json_dir)

        assert result["success"] is True
        assert result["years_corrected"] == 0
        content = bib_file.read_text(encoding="utf-8")
        assert "2007" in content
        assert_no_cleaned_marker(content)

    def test_wrong_bib_year_corrected_from_verify_not_broad_dump(self, tmp_path):
        """When the bib year is genuinely wrong, correction still fires - and
        takes the verify file's value (2007), not the s2 dump's (2019)."""
        json_dir = make_json_dir(tmp_path, {
            "s2_roff.json": S2_DUMP,
            "verify_3_sparrow2007.json": VERIFY_RESULT,
        })
        bib_file = tmp_path / "test.bib"
        bib_file.write_text(SPARROW_BIB_WRONG_YEAR, encoding="utf-8")

        result = clean_bibtex(bib_file, json_dir)

        assert result["years_corrected"] == 1
        content = bib_file.read_text(encoding="utf-8")
        assert "2007" in content
        assert "year:1999" in content  # marker records the old value

    def test_no_correction_when_only_broad_dump_has_doi(self, tmp_path):
        """Option C conservatism: with no entry-scoped record at all, a
        year mismatch against a broad dump is NOT corrected - the dump was
        never queried for this entry and may be wrong (both confirmed
        instances were). The bib's original year survives."""
        json_dir = make_json_dir(tmp_path, {"s2_roff.json": S2_DUMP})
        bib_file = tmp_path / "test.bib"
        bib_file.write_text(SPARROW_BIB_CORRECT, encoding="utf-8")

        result = clean_bibtex(bib_file, json_dir)

        assert result["years_corrected"] == 0
        content = bib_file.read_text(encoding="utf-8")
        assert "2007" in content

    def test_no_correction_when_verify_record_has_no_year(self, tmp_path):
        """Sparse verify record (lacks year - e.g. a --doi lookup that only
        resolved partial metadata) must not authorize an overwrite. Gates
        #2 (lookup priority) and #3 (entry_scoped gate) interact here: #2
        selects this yearless verify record over the broad dump (it is
        entry-scoped), and #3 then blocks correction because the selected
        record's year is falsy - the broad dump's wrong year is never
        consulted because it was never selected."""
        json_dir = make_json_dir(tmp_path, {
            "s2_roff.json": S2_DUMP,
            "verify_3_sparrow2007.json": VERIFY_RESULT_NO_YEAR,
        })
        bib_file = tmp_path / "test.bib"
        bib_file.write_text(SPARROW_BIB_CORRECT, encoding="utf-8")

        result = clean_bibtex(bib_file, json_dir)

        assert result["years_corrected"] == 0
        content = bib_file.read_text(encoding="utf-8")
        assert "2007" in content
        assert_no_cleaned_marker(content)


class TestConflictVisibility:
    def test_settled_conflict_produces_no_warning(self, tmp_path):
        """A same-DOI disagreement that an entry-scoped record SETTLES is
        not reported: the cleaner did not abstain, so there is nothing for
        anything to act on. Reporting it on every run is what fed a report
        loop (the identical warning, every pass)."""
        json_dir = make_json_dir(tmp_path, {
            "s2_roff.json": S2_DUMP,
            "verify_3_sparrow2007.json": VERIFY_RESULT,
        })
        bib_file = tmp_path / "test.bib"
        bib_file.write_text(SPARROW_BIB_CORRECT, encoding="utf-8")

        result = clean_bibtex(bib_file, json_dir)

        assert result["abstained_entries"] == 0
        assert not [w for w in result["warnings"] if "disagree" in w]

    def test_settled_conflict_with_a_correction_reports_the_correction(self, tmp_path):
        """The settled case that DOES change the bib: the year rewrite is
        reported in `applied_year_corrections` (key, old, new, basis), and
        still with no disagreement warning."""
        json_dir = make_json_dir(tmp_path, {
            "s2_roff.json": S2_DUMP,
            "verify_3_sparrow2007.json": VERIFY_RESULT,
        })
        bib_file = tmp_path / "test.bib"
        bib_file.write_text(SPARROW_BIB_WRONG_YEAR, encoding="utf-8")

        result = clean_bibtex(bib_file, json_dir)

        assert result["years_corrected"] == 1
        assert result["applied_year_corrections"] == [{
            "key": "sparrow2007", "old": "1999", "new": "2007",
            "source_file": "verify_3_sparrow2007.json",
            "year_basis": "published-print",
        }]
        assert not [w for w in result["warnings"] if "disagree" in w]

    def test_no_correction_reports_an_empty_list(self, tmp_path):
        json_dir = make_json_dir(tmp_path, {
            "verify_3_sparrow2007.json": VERIFY_RESULT,
        })
        bib_file = tmp_path / "test.bib"
        bib_file.write_text(SPARROW_BIB_CORRECT, encoding="utf-8")

        result = clean_bibtex(bib_file, json_dir)

        assert result["applied_year_corrections"] == []

    def test_refused_rewrite_reports_no_correction(self, tmp_path, monkeypatch):
        """A rewrite refused after the apply loop ran leaves the bib
        untouched, so the pass must not report a correction that never
        landed (_refuse zeroes every applied figure)."""
        import metadata_cleaner

        def refuse(*args, **kwargs):
            raise metadata_cleaner.RewriteRefused("test refusal")

        monkeypatch.setattr(metadata_cleaner, "write_bibtex", refuse)
        json_dir = make_json_dir(tmp_path, {
            "verify_3_sparrow2007.json": VERIFY_RESULT,
        })
        bib_file = tmp_path / "test.bib"
        bib_file.write_text(SPARROW_BIB_WRONG_YEAR, encoding="utf-8")

        result = clean_bibtex(bib_file, json_dir)

        assert result["success"] is False
        assert result["years_corrected"] == 0
        assert result["applied_year_corrections"] == []
        assert "1999" in bib_file.read_text(encoding="utf-8")

    def test_no_warning_when_sources_agree(self, tmp_path):
        """A single source (or agreeing sources) produces no conflict noise."""
        json_dir = make_json_dir(tmp_path, {
            "verify_3_sparrow2007.json": VERIFY_RESULT,
        })
        bib_file = tmp_path / "test.bib"
        bib_file.write_text(SPARROW_BIB_CORRECT, encoding="utf-8")

        result = clean_bibtex(bib_file, json_dir)

        assert not [w for w in result["warnings"] if "disagree" in w]

    def test_helper_returns_empty_without_conflict(self, tmp_path):
        json_dir = make_json_dir(tmp_path, {"s2_roff.json": S2_DUMP})
        index = build_metadata_index(json_dir)
        assert find_doi_year_conflicts(SPARROW_DOI, index) == {}
        assert find_doi_year_conflicts("", index) == {}

    def test_helper_maps_years_to_source_files(self, tmp_path):
        json_dir = make_json_dir(tmp_path, {
            "s2_roff.json": S2_DUMP,
            "verify_3_sparrow2007.json": VERIFY_RESULT,
        })
        index = build_metadata_index(json_dir)

        conflicts = find_doi_year_conflicts(SPARROW_DOI, index)

        assert conflicts == {
            "2007": ["verify_3_sparrow2007.json"],
            "2019": ["s2_roff.json"],
        }


def test_assert_no_cleaned_marker_actually_catches_a_written_marker(tmp_path):
    """Guard the guard: pin that the form the cleaner really writes DOES
    trip the helper, so the two assertions above cannot go vacuous again.
    (It wrote the escaped `METADATA\\_CLEANED` until `_BraceWriter._encode`
    stopped latexcodec; the helper must catch both spellings.)"""
    json_dir = make_json_dir(tmp_path, {"s2_roff.json": S2_DUMP})
    bib_file = tmp_path / "test.bib"
    # The pooled record names another journal -> `journal` removed -> marker
    # written. (An absent field no longer strips; a refuted venue still does.)
    bib_file.write_text(
        "@article{sparrow2007,\n"
        "  author = {Sparrow, Robert},\n"
        "  title = {Killer Robots},\n"
        "  journal = {Journal of Fabrications},\n"
        "  year = {2007},\n"
        f"  doi = {{{SPARROW_DOI}}}\n"
        "}", encoding="utf-8")

    result = clean_bibtex(bib_file, json_dir)
    assert result["total_fields_removed"] >= 1

    content = bib_file.read_text(encoding="utf-8")
    assert "METADATA_CLEANED: journal" in content  # written plain since the _encode override
    with pytest.raises(AssertionError):            # the helper catches it, as it must
        assert_no_cleaned_marker(content)
    with pytest.raises(AssertionError):            # ...and the legacy escaped spelling too
        assert_no_cleaned_marker(content.replace("METADATA_CLEANED", "METADATA\\_CLEANED"))


class TestTypeDowngradeDoiGuard:
    """K1: `_plan_type_downgrade` compared DOIs without a non-empty guard, so
    two MALFORMED dois (both normalizing to "") read as a verified match and
    suppressed the demotion of an @article that had just lost its `journal`."""

    def _case(self, tmp_path, bib_doi, api_doi):
        json_dir = make_json_dir(tmp_path, {"s2.json": {
            "source": "semantic_scholar",
            "results": [{"title": "A Paper", "year": 2020, "doi": api_doi,
                         "journal": {"name": "Real Journal"}}]}})
        bib_file = tmp_path / "test.bib"
        bib_file.write_text(
            "@article{k, author = {A, B}, title = {A Paper}, year = {2020}, "
            "journal = {Fake Journal}, doi = {%s}}" % bib_doi, encoding="utf-8")
        result = clean_bibtex(bib_file, json_dir)
        return result, bib_file.read_text(encoding="utf-8").lower()

    def test_malformed_dois_do_not_count_as_verified(self, tmp_path):
        from metadata_cleaner import normalize_doi
        assert normalize_doi("doi:") == normalize_doi("https://doi.org/") == ""
        result, text = self._case(tmp_path, "doi:", "https://doi.org/")
        assert result["types_downgraded"] == 1
        assert "@misc" in text

    def test_differing_real_dois_still_demote(self, tmp_path):
        result, text = self._case(tmp_path, "10.1/real", "10.2/other")
        assert result["types_downgraded"] == 1
        assert "@misc" in text

    def test_matching_real_doi_still_blocks_the_demotion(self, tmp_path):
        result, text = self._case(tmp_path, "10.1/same", "10.1/same")
        assert result["types_downgraded"] == 0
        assert "@article" in text


GUARD_DOI = "10.1/real"

# Entry-scoped CrossRef record for the guard fixture: single result +
# source "crossref" is what makes it entry_scoped, and `year_basis` is what
# licenses a year OVERWRITE. A broad s2 dump has neither, so a year
# correction would never fire and the re-clean would have nothing to record.
GUARD_VERIFY = {
    "status": "success",
    "source": "crossref",
    "results": [
        {
            "title": "A Paper",
            "container_title": "Real Journal",
            "year": 2020,
            "year_basis": "published-print",
            "doi": GUARD_DOI,
        }
    ],
}


def make_guard_case(tmp_path):
    """The type-downgrade guard's state: an @article whose fabricated
    `journal` the cleaner strips and whose matching DOI blocks the demotion.

    Returns (bib_path, json_dir) and leaves the file text UNMODIFIED -
    TestTypeDowngradeDoiGuard._case lowercases what it returns, which
    destroys the case-sensitive METADATA_CLEANED marker.
    """
    json_dir = make_json_dir(tmp_path, {"verify_k.json": GUARD_VERIFY})
    bib_file = tmp_path / "test.bib"
    bib_file.write_text(
        "@article{k, author = {A, B}, title = {A Paper}, year = {2020}, "
        "journal = {Fake Journal}, doi = {%s}}" % GUARD_DOI, encoding="utf-8")
    return bib_file, json_dir


def _set_year(bib_file, year):
    """Rewrite the entry's year, whatever quoting the last write used."""
    text = bib_file.read_text(encoding="utf-8")
    new = re.sub(r'year\s*=\s*[{"]\d+[}"]', 'year = {%s}' % year, text)
    assert new != text, text
    bib_file.write_text(new, encoding="utf-8")


class TestMarkerCarriesForwardAcrossRuns:
    """`_apply_cleaned_marker` REPLACES the marker with this run's changes.
    On a re-clean the already-removed `journal` cannot be in
    removed_field_names, so any other change in run 2 erased the record that
    bib_validator's @article exemption reads - and the next validation
    failed a file nobody had touched."""

    def test_prior_removal_survives_a_later_year_correction(self, tmp_path):
        bib_file, json_dir = make_guard_case(tmp_path)
        first = clean_bibtex(bib_file, json_dir)
        assert first["types_downgraded"] == 0
        assert marker_removed_fields(_keywords_of(bib_file)) == {"journal"}

        # Force a second rewrite with a change of its own.
        _set_year(bib_file, 2019)
        clean_bibtex(bib_file, json_dir)

        kw = _keywords_of(bib_file)
        assert "journal" in marker_removed_fields(kw)
        assert "year:2019->2020" in kw.replace("\\", "")
        final_text = bib_file.read_text(encoding="utf-8")
        assert "@article" in final_text
        assert "Fake Journal" not in final_text

    def test_readded_and_verified_field_leaves_the_marker(self, tmp_path):
        bib_file, json_dir = make_guard_case(tmp_path)
        clean_bibtex(bib_file, json_dir)

        # The researcher re-adds the journal, this time the real one.
        text = bib_file.read_text(encoding="utf-8")
        text = text.replace("    title =", '    journal = "Real Journal",\n    title =')
        bib_file.write_text(text, encoding="utf-8")
        _set_year(bib_file, 2019)
        clean_bibtex(bib_file, json_dir)

        kw = _keywords_of(bib_file)
        assert "journal" not in marker_removed_fields(kw)
        assert "year:2019->2020" in kw.replace("\\", "")
        assert "Real Journal" in bib_file.read_text(encoding="utf-8")

    def test_stale_type_token_not_carried_once_edited_back_to_article(self, tmp_path):
        """A demoted @article the researcher edits BACK to @article, with a
        real API-matching DOI and the unverifiable venue still present, must
        not have `journal` blocked on the next stop by a marker still
        claiming @misc. The marker's `type:` token target (`misc`) no longer
        equals the entry's current type (`article`), so a re-clean must drop
        it rather than carry it forward verbatim."""
        import bib_validator

        json_dir = make_json_dir(tmp_path, {"s2.json": {
            "status": "success", "source": "semantic_scholar",
            "results": [{"title": "A Paper", "year": 2020,
                         "journal": {"name": "Real Journal"}}],
        }})
        bib_file = tmp_path / "test.bib"
        bib_file.write_text(
            "@article{k, author = {A, B}, title = {A Paper}, year = {2020}, "
            "journal = {Fake Journal}}", encoding="utf-8")

        first = clean_bibtex(bib_file, json_dir)
        assert first["types_downgraded"] == 1
        assert "@misc" in bib_file.read_text(encoding="utf-8")

        # The researcher edits it back to @article with a real, targeted
        # CrossRef lookup this time (entry-scoped), not the broad dump above.
        (json_dir / "verify_k.json").write_text(json.dumps({
            "status": "success", "source": "crossref",
            "results": [{"title": "A Paper", "year": 2020,
                         "container_title": "Real Journal",
                         "year_basis": "published-print",
                         "doi": "10.1/real"}],
        }), encoding="utf-8")
        text = bib_file.read_text(encoding="utf-8")
        rewritten = text.replace("@misc{k,", "@article{k,")
        rewritten = rewritten.replace(
            "    title =",
            '    journal = "Fake Journal",\n    doi = "10.1/real",\n    title =')
        assert rewritten != text
        bib_file.write_text(rewritten, encoding="utf-8")

        second = clean_bibtex(bib_file, json_dir)
        assert second["types_downgraded"] == 0

        final_text = bib_file.read_text(encoding="utf-8")
        assert "@article" in final_text
        assert "journal =" not in final_text

        kw = _keywords_of(bib_file)
        assert marker_removed_fields(kw) == frozenset({"journal"})
        assert "type:" not in kw.replace("\\", "")
        assert bib_validator.validate_bib(bib_file)["errors"] == []

    def test_type_token_carried_when_target_matches_current_type(self):
        """Direct unit test of `_apply_cleaned_marker`: when the marker's
        `type:` target DOES equal the entry's current type (the ordinary
        re-clean-of-a-@misc-entry case), the token is still carried - only a
        MISMATCHING target is refused."""
        from pybtex.database import parse_string
        from metadata_cleaner import _apply_cleaned_marker

        e = parse_string(
            '@misc{k, author="A,B", title="T",\n'
            '  keywords="METADATA_CLEANED: journal, type:@article->@misc"}\n',
            "bibtex").entries["k"]
        plan = {"removed_field_names": ["doi"], "removed_fields": ["doi=x"],
                "year_corrected": None, "type_downgraded": None}
        _apply_cleaned_marker(e, plan)
        kw = e.fields["keywords"]
        assert "type:@article->@misc" in kw
        assert marker_removed_fields(kw) == frozenset({"journal", "doi"})


class TestCleanerAndValidatorAgree:
    """The cleaner and the validator run in the SAME bib step, in
    that order. Whatever state the cleaner leaves behind must pass the
    validator on the next pass - otherwise it fails a file nobody touched, and tells it to re-add a venue the cleaner
    removed as unverifiable."""

    def test_cleaned_article_passes_every_gate(self, tmp_path):
        import bib_validator
        import validate_bib_write

        bib_file, json_dir = make_guard_case(tmp_path)
        result = clean_bibtex(bib_file, json_dir)

        # What the cleaner leaves: @article, no journal, marker naming it.
        assert result["types_downgraded"] == 0
        text = bib_file.read_text(encoding="utf-8")
        assert "@article" in text
        assert "journal =" not in text
        assert marker_removed_fields(_keywords_of(bib_file)) == frozenset({"journal"})

        # ... and what the two validators make of it.
        verdict = bib_validator.validate_bib(bib_file)
        assert verdict["errors"] == []
        assert verdict["valid"] is True
        assert validate_bib_write.validate_content(text, str(bib_file)) == []

    def test_without_the_marker_the_check_still_fires(self, tmp_path):
        """Negative control: strip the marker the cleaner wrote and the
        journal error comes back - so the check really runs on this file and
        only the exemption changed the outcome. Checked against BOTH
        validators - the write gate (validate_bib_write) runs the same
        check_required_fields, so the marker's absence must block the
        an agent's Write/Edit too, not just the next validation pass."""
        import bib_validator
        import validate_bib_write

        bib_file, json_dir = make_guard_case(tmp_path)
        clean_bibtex(bib_file, json_dir)
        text = bib_file.read_text(encoding="utf-8")
        stripped = "\n".join(ln for ln in text.splitlines()
                             if "CLEANED" not in ln)
        assert stripped != text
        bib_file.write_text(stripped, encoding="utf-8")

        errors = bib_validator.validate_bib(bib_file)["errors"]
        assert any("journal" in e for e in errors), errors

        write_errors = validate_bib_write.validate_content(stripped, str(bib_file))
        assert any("journal" in e for e in write_errors), write_errors


def _keywords_of(bib_file):
    """The single entry's parsed keywords value."""
    from pybtex.database import parse_file
    db = parse_file(str(bib_file), bib_format="bibtex")
    (entry,) = db.entries.values()
    return entry.fields.get("keywords", "")


MALFORMED_DOI_DUMP = {
    "status": "success",
    "source": "semantic_scholar",
    "results": [
        {
            "title": "An Entirely Different Paper",
            "year": 1999,
            "doi": "https://doi.org/",
            "journal": {"name": "Some Other Journal"},
        }
    ],
}


class TestEmptyNormalizedDoiGuard:
    """The two index SCANS still compared normalized DOIs without the
    non-empty guard that _field_matches_api has always carried (and that
    _plan_type_downgrade gained in 7f6d38f)."""

    def test_malformed_doi_does_not_match_another_malformed_doi(self, tmp_path):
        json_dir = make_json_dir(tmp_path, {"s2_other.json": MALFORMED_DOI_DUMP})
        index = build_metadata_index(json_dir)

        assert find_api_entry_by_doi("doi:", index) is None

    def test_malformed_doi_reports_no_year_conflict(self, tmp_path):
        json_dir = make_json_dir(tmp_path, {
            "s2_other.json": MALFORMED_DOI_DUMP,
            "s2_more.json": {
                "status": "success",
                "source": "semantic_scholar",
                "results": [
                    {"title": "Third Paper", "year": 2001, "doi": "doi:"}
                ],
            },
        })
        index = build_metadata_index(json_dir)

        assert find_doi_year_conflicts("https://doi.org/", index) == {}

    def test_real_doi_lookup_still_works(self, tmp_path):
        json_dir = make_json_dir(tmp_path, {"verify_3_sparrow2007.json": VERIFY_RESULT})
        index = build_metadata_index(json_dir)

        assert find_api_entry_by_doi(SPARROW_DOI, index)["year"] == 2007


class TestYearKey:
    """Canonicalization must be EXACT: the correction path writes this value
    into the .bib, so the helper must never return a number it was not given."""

    @pytest.mark.parametrize("value,expected", [
        (2007, "2007"),
        (2007.0, "2007"),
        ("2007", "2007"),
        ("  2007  ", "2007"),
        ("2007.0", "2007"),
        ("2007.00", "2007"),
        ("0002007", "2007"),
        ("+2007", "2007"),
        ("-2007", "-2007"),
        ("2007.5", "2007.5"),        # non-integral: do NOT collapse to 2007
        ("2.007e3", "2.007e3"),      # exponent notation is out of scope by design
        ("1e999", "1e999"),
        ("n.d.", "n.d."),
        ("forthcoming", "forthcoming"),
        ("MMVII", "MMVII"),
        ("2,007", "2,007"),
        ("", ""),
        (None, "None"),
        (True, "True"),              # a bool must not become "1"
    ])
    def test_canonical_forms(self, value, expected):
        assert _year_key(value) == expected

    @pytest.mark.parametrize("value", [
        9007199254740993,            # > 2**53: float() would return ...992
        12345678901234567890,
        10 ** 400,                   # float() would overflow
    ])
    def test_large_integers_are_exact(self, value):
        assert _year_key(value) == str(value)

    def test_near_integral_float_string_is_not_collapsed(self):
        """A float round-trip rounds this to 2007.0 and collapses it."""
        assert _year_key("2007.0000000000001") == "2007.0000000000001"

    def test_equivalences_and_distinctions(self):
        assert _year_key(2007) == _year_key(2007.0) == _year_key("0002007") == "2007"
        assert _year_key("2007") != _year_key("2007.5")


class TestYearNormalizationAcrossComparisons:
    def test_int_and_float_years_are_not_a_conflict(self, tmp_path):
        json_dir = make_json_dir(tmp_path, {
            "s2_int.json": {
                "status": "success", "source": "semantic_scholar",
                "results": [
                    {"title": "Killer Robots", "year": 2007, "doi": SPARROW_DOI}
                ],
            },
            "s2_float.json": {
                "status": "success", "source": "semantic_scholar",
                "results": [
                    {"title": "Killer Robots", "year": 2007.0, "doi": SPARROW_DOI}
                ],
            },
        })
        index = build_metadata_index(json_dir)

        assert find_doi_year_conflicts(SPARROW_DOI, index) == {}

    def test_genuine_disagreement_is_still_a_conflict(self, tmp_path):
        json_dir = make_json_dir(tmp_path, {
            "s2_roff.json": S2_DUMP,
            "verify_3_sparrow2007.json": VERIFY_RESULT,
        })
        index = build_metadata_index(json_dir)

        assert set(find_doi_year_conflicts(SPARROW_DOI, index)) == {"2007", "2019"}

    def test_non_numeric_year_still_conflicts_as_itself(self, tmp_path):
        json_dir = make_json_dir(tmp_path, {
            "s2_nd.json": {
                "status": "success", "source": "semantic_scholar",
                "results": [
                    {"title": "Killer Robots", "year": "n.d.", "doi": SPARROW_DOI}
                ],
            },
            "verify_3_sparrow2007.json": VERIFY_RESULT,
        })
        index = build_metadata_index(json_dir)

        assert set(find_doi_year_conflicts(SPARROW_DOI, index)) == {"n.d.", "2007"}

    def test_float_api_year_does_not_plan_a_phantom_correction(self, tmp_path):
        """A phantom CORRECTION is worse than a phantom conflict: it rewrites
        the .bib. An entry-scoped record carrying 2007.0 against a bib year of
        2007 must plan nothing."""
        from metadata_cleaner import plan_entry_cleaning
        from pybtex.database import parse_string

        json_dir = make_json_dir(tmp_path, {"verify_3_sparrow2007.json": VERIFY_RESULT})
        index = build_metadata_index(json_dir)
        entry = parse_string(SPARROW_BIB_CORRECT, "bibtex").entries["sparrow2007"]
        api_entry = {
            "year": 2007.0, "entry_scoped": True, "year_basis": "published-print",
            "doi": SPARROW_DOI,
            "title": "Killer Robots",
            "container_title": "Journal of Applied Philosophy",
            "source_file": "verify_3_sparrow2007.json",
        }

        plan = plan_entry_cleaning(entry, index, api_entry)

        assert plan["year_corrected"] is None

    def test_title_year_fallback_tolerates_float_api_year(self, tmp_path):
        from metadata_cleaner import find_api_entry_for_bib_entry
        from pybtex.database import parse_string

        json_dir = make_json_dir(tmp_path, {
            "s2_nodoi.json": {
                "status": "success", "source": "semantic_scholar",
                "results": [{"title": "Killer Robots", "year": 2007.0}],
            },
        })
        index = build_metadata_index(json_dir)
        entry = parse_string(
            "@article{s2007,\n"
            "  author = {Sparrow, Robert},\n"
            "  title = {Killer Robots},\n"
            "  year = {2007}\n"
            "}", "bibtex").entries["s2007"]

        assert find_api_entry_for_bib_entry(entry, index) is not None


SPARROW_BIB_WITH_BAD_YEAR = """@article{sparrow2007,
  author = {Sparrow, Robert},
  title = {Killer Robots},
  journal = {Journal of Applied Philosophy},
  year = {2019},
  doi = {10.1111/j.1468-5930.2007.00346.x}
}"""

S2_DUMP_CONFLICTING = {
    "status": "success",
    "source": "semantic_scholar",
    "results": [
        {
            "title": "Killer Robots", "year": 2019, "doi": SPARROW_DOI,
            "journal": {"name": "Wrong Journal Name"},
        }
    ],
}

S2_DUMP_OTHER_YEAR = {
    "status": "success",
    "source": "semantic_scholar",
    "results": [
        {
            "title": "Killer Robots", "year": 2015, "doi": SPARROW_DOI,
            "journal": {"name": "Another Wrong Journal"},
        }
    ],
}


class TestConflictedDoiAbstention:
    def test_conflicted_doi_without_authority_abstains(self, tmp_path):
        from metadata_cleaner import CleaningAbstention, find_api_entry_for_bib_entry
        from pybtex.database import parse_string

        json_dir = make_json_dir(tmp_path, {
            "s2_a.json": S2_DUMP_CONFLICTING,
            "s2_b.json": S2_DUMP_OTHER_YEAR,
        })
        index = build_metadata_index(json_dir)
        entry = parse_string(SPARROW_BIB_CORRECT, "bibtex").entries["sparrow2007"]

        out = find_api_entry_for_bib_entry(entry, index)

        assert isinstance(out, CleaningAbstention)
        assert out.reason == "pooled_year_conflict"

    def test_conflicted_doi_is_not_rescued_by_title_year_fallback(self, tmp_path):
        """Abstention must be TERMINAL. With the bib year already equal to the
        bad value, a fall-through would let the weaker signal confirm the
        wrong record - the circular confirmation this exists to prevent."""
        from metadata_cleaner import CleaningAbstention, find_api_entry_for_bib_entry
        from pybtex.database import parse_string

        json_dir = make_json_dir(tmp_path, {
            "s2_a.json": S2_DUMP_CONFLICTING,
            "s2_b.json": S2_DUMP_OTHER_YEAR,
        })
        index = build_metadata_index(json_dir)
        entry = parse_string(
            SPARROW_BIB_WITH_BAD_YEAR, "bibtex").entries["sparrow2007"]

        assert isinstance(
            find_api_entry_for_bib_entry(entry, index), CleaningAbstention)

    def test_entry_scoped_record_still_resolves_a_conflict(self, tmp_path):
        from metadata_cleaner import find_api_entry_for_bib_entry
        from pybtex.database import parse_string

        json_dir = make_json_dir(tmp_path, {
            "s2_roff.json": S2_DUMP,
            "verify_3_sparrow2007.json": VERIFY_RESULT,
        })
        index = build_metadata_index(json_dir)
        entry = parse_string(SPARROW_BIB_CORRECT, "bibtex").entries["sparrow2007"]

        api = find_api_entry_for_bib_entry(entry, index)

        assert api is not None
        assert api["source_file"] == "verify_3_sparrow2007.json"
        assert api["year"] == 2007

    def test_agreeing_sources_still_match(self, tmp_path):
        from metadata_cleaner import find_api_entry_for_bib_entry
        from pybtex.database import parse_string

        json_dir = make_json_dir(tmp_path, {"s2_a.json": S2_DUMP_CONFLICTING})
        index = build_metadata_index(json_dir)
        entry = parse_string(SPARROW_BIB_CORRECT, "bibtex").entries["sparrow2007"]

        # A dict, specifically - not merely "not None", which an abstention
        # would also satisfy under the Option C contract.
        assert isinstance(find_api_entry_for_bib_entry(entry, index), dict)

    def test_conflicted_doi_does_not_strip_a_correct_field(self, tmp_path):
        """The measured harm: today the entry counts as MATCHED, so it is
        cleaned against the untrusted record and its correct journal is
        REMOVED."""
        bib = tmp_path / "lit.bib"
        bib.write_text(SPARROW_BIB_CORRECT, encoding="utf-8")
        json_dir = make_json_dir(tmp_path, {
            "s2_a.json": S2_DUMP_CONFLICTING,
            "s2_b.json": S2_DUMP_OTHER_YEAR,
        })

        result = clean_bibtex(bib, json_dir)

        text = bib.read_text(encoding="utf-8")
        assert "Journal of Applied Philosophy" in text
        assert_no_cleaned_marker(text)
        assert result["unmatched_entries"] == 1
        assert result["matched_entries"] == 0

    def test_conflict_warning_survives_abstention(self, tmp_path):
        """Abstaining must not hide the disagreement that caused it."""
        bib = tmp_path / "lit.bib"
        bib.write_text(SPARROW_BIB_CORRECT, encoding="utf-8")
        json_dir = make_json_dir(tmp_path, {
            "s2_a.json": S2_DUMP_CONFLICTING,
            "s2_b.json": S2_DUMP_OTHER_YEAR,
        })

        result = clean_bibtex(bib, json_dir)

        conflict_warnings = [w for w in result["warnings"] if "disagree" in w]
        assert len(conflict_warnings) == 1
        w = conflict_warnings[0]
        assert "disagree on year" in w
        assert "sparrow2007" in w
        assert "2019" in w and "2015" in w
        assert "s2_a.json" in w and "s2_b.json" in w
        assert result["abstained_entries"] == 1


VERIFY_RESULT_DISAGREEING = {
    "status": "success",
    "source": "crossref",
    "results": [
        {
            "title": "Killer Robots",
            "container_title": "Journal of Applied Philosophy",
            "year": 2011,
            "doi": SPARROW_DOI,
        }
    ],
}


class TestDualEntryScopedDisagreement:
    def test_two_disagreeing_verify_records_abstain(self, tmp_path):
        """Filename order must not decide which CrossRef snapshot may rewrite
        the bib year. CrossRef records are mutable across runs."""
        from metadata_cleaner import CleaningAbstention, find_api_entry_for_bib_entry
        from pybtex.database import parse_string

        json_dir = make_json_dir(tmp_path, {
            "verify_3_sparrow2007.json": VERIFY_RESULT,
            "verify_9_sparrow2007.json": VERIFY_RESULT_DISAGREEING,
        })
        index = build_metadata_index(json_dir)
        entry = parse_string(SPARROW_BIB_CORRECT, "bibtex").entries["sparrow2007"]

        out = find_api_entry_for_bib_entry(entry, index)

        assert isinstance(out, CleaningAbstention)
        assert out.reason == "scoped_year_disagreement"

    def test_two_agreeing_verify_records_still_resolve(self, tmp_path):
        from metadata_cleaner import find_api_entry_for_bib_entry
        from pybtex.database import parse_string

        json_dir = make_json_dir(tmp_path, {
            "verify_3_sparrow2007.json": VERIFY_RESULT,
            "verify_9_sparrow2007.json": VERIFY_RESULT,
        })
        index = build_metadata_index(json_dir)
        entry = parse_string(SPARROW_BIB_CORRECT, "bibtex").entries["sparrow2007"]

        assert isinstance(find_api_entry_for_bib_entry(entry, index), dict)

    def test_yearless_scoped_record_does_not_shadow_a_year_bearing_one(self, tmp_path):
        """A partial verify_* snapshot sorting first must not suppress the
        correction a complete one would authorize."""
        from metadata_cleaner import find_api_entry_for_bib_entry
        from pybtex.database import parse_string

        json_dir = make_json_dir(tmp_path, {
            "verify_1_sparrow2007.json": {
                "status": "success", "source": "crossref",
                "results": [{"title": "Killer Robots", "doi": SPARROW_DOI}],
            },
            "verify_9_sparrow2007.json": VERIFY_RESULT,
        })
        index = build_metadata_index(json_dir)
        entry = parse_string(SPARROW_BIB_CORRECT, "bibtex").entries["sparrow2007"]

        api = find_api_entry_for_bib_entry(entry, index)

        assert api is not None
        assert api["year"] == 2007

    def test_disagreeing_scoped_records_do_not_rewrite_the_year(self, tmp_path):
        bib = tmp_path / "lit.bib"
        bib.write_text(SPARROW_BIB_CORRECT, encoding="utf-8")
        json_dir = make_json_dir(tmp_path, {
            "verify_3_sparrow2007.json": VERIFY_RESULT,
            "verify_9_sparrow2007.json": VERIFY_RESULT_DISAGREEING,
        })

        result = clean_bibtex(bib, json_dir)

        assert result["years_corrected"] == 0
        assert "2007" in bib.read_text(encoding="utf-8")
        assert any("disagree on year" in w for w in result["warnings"])


class TestAbstentionAttestsExistence:
    """Abstention is a
    year-scoped refusal built on an exact DOI match, so the ledger must
    attest existence (api_matched: True + the normalized DOI, plus an
    additive cleaning_abstained reason) - while cleaning behaviour stays
    identical to no-match: nothing removed, nothing corrected, no marker."""

    def _ledger_entry(self, tmp_path):
        payload = json.loads(
            (tmp_path / "intermediate_files" / "json" / "cleaning_ledger-lit.json")
            .read_text(encoding="utf-8"))
        return payload["entries"]["sparrow2007"]

    def test_pooled_conflict_returns_abstention_marker(self, tmp_path):
        from metadata_cleaner import CleaningAbstention, find_api_entry_for_bib_entry
        from pybtex.database import parse_string

        json_dir = make_json_dir(tmp_path, {
            "s2_a.json": S2_DUMP_CONFLICTING,
            "s2_b.json": S2_DUMP_OTHER_YEAR,
        })
        index = build_metadata_index(json_dir)
        entry = parse_string(SPARROW_BIB_CORRECT, "bibtex").entries["sparrow2007"]

        out = find_api_entry_for_bib_entry(entry, index)

        assert isinstance(out, CleaningAbstention)
        assert out.reason == "pooled_year_conflict"
        assert out.normalized_doi == SPARROW_DOI
        # Falsy on purpose: for cleaning decisions an abstention behaves
        # exactly like no-match; only the ledger records the difference.
        assert not out

    def test_scoped_disagreement_returns_abstention_marker(self, tmp_path):
        from metadata_cleaner import CleaningAbstention, find_api_entry_for_bib_entry
        from pybtex.database import parse_string

        json_dir = make_json_dir(tmp_path, {
            "verify_3_sparrow2007.json": VERIFY_RESULT,
            "verify_9_sparrow2007.json": VERIFY_RESULT_DISAGREEING,
        })
        index = build_metadata_index(json_dir)
        entry = parse_string(SPARROW_BIB_CORRECT, "bibtex").entries["sparrow2007"]

        out = find_api_entry_for_bib_entry(entry, index)

        assert isinstance(out, CleaningAbstention)
        assert out.reason == "scoped_year_disagreement"
        assert out.normalized_doi == SPARROW_DOI

    def test_pooled_conflict_abstention_attests_existence_in_ledger(self, tmp_path):
        bib = tmp_path / "lit.bib"
        bib.write_text(SPARROW_BIB_CORRECT, encoding="utf-8")
        json_dir = make_json_dir(tmp_path, {
            "s2_a.json": S2_DUMP_CONFLICTING,
            "s2_b.json": S2_DUMP_OTHER_YEAR,
        })

        result = clean_bibtex(bib, json_dir)

        ent = self._ledger_entry(tmp_path)
        assert ent["api_matched"] is True
        assert ent["verified_identifier"] == "doi"
        assert ent["verified_identifier_value"] == SPARROW_DOI
        assert ent["cleaning_abstained"] == "pooled_year_conflict"
        # The cleaner's own metrics are UNCHANGED by Option C: an abstained
        # entry still counts as unmatched (metric identity with main).
        assert result["matched_entries"] == 0
        assert result["unmatched_entries"] == 1

    def test_scoped_disagreement_abstention_attests_existence_in_ledger(self, tmp_path):
        bib = tmp_path / "lit.bib"
        bib.write_text(SPARROW_BIB_CORRECT, encoding="utf-8")
        json_dir = make_json_dir(tmp_path, {
            "verify_3_sparrow2007.json": VERIFY_RESULT,
            "verify_9_sparrow2007.json": VERIFY_RESULT_DISAGREEING,
        })

        result = clean_bibtex(bib, json_dir)

        ent = self._ledger_entry(tmp_path)
        assert ent["api_matched"] is True
        assert ent["verified_identifier"] == "doi"
        assert ent["verified_identifier_value"] == SPARROW_DOI
        assert ent["cleaning_abstained"] == "scoped_year_disagreement"
        assert result["matched_entries"] == 0
        assert result["unmatched_entries"] == 1

    def test_abstention_still_declines_cleaning(self, tmp_path):
        """Attestation must not re-enable what abstention exists to prevent:
        no field removal, no year rewrite, no marker, and the refusal is
        countable."""
        bib = tmp_path / "lit.bib"
        bib.write_text(SPARROW_BIB_CORRECT, encoding="utf-8")
        json_dir = make_json_dir(tmp_path, {
            "s2_a.json": S2_DUMP_CONFLICTING,
            "s2_b.json": S2_DUMP_OTHER_YEAR,
        })

        result = clean_bibtex(bib, json_dir)

        text = bib.read_text(encoding="utf-8")
        assert "Journal of Applied Philosophy" in text
        assert "2007" in text
        assert_no_cleaned_marker(text)
        assert result["years_corrected"] == 0
        assert result["planned_entries_cleaned"] == 0
        assert result["applied_entries_cleaned"] == 0
        assert result["abstained_entries"] == 1

    def test_genuine_no_match_does_not_attest(self, tmp_path):
        """A DOI absent from the index is a real no-match - Option C must not
        leak attestation onto it (never attest the genuine no-match
        paths)."""
        bib = tmp_path / "lit.bib"
        bib.write_text(SPARROW_BIB_CORRECT, encoding="utf-8")
        json_dir = make_json_dir(tmp_path, {
            "s2_other.json": {
                "status": "success", "source": "semantic_scholar",
                "results": [{"title": "Something Else Entirely",
                             "year": 1999, "doi": "10.9999/other"}],
            },
        })

        result = clean_bibtex(bib, json_dir)

        ent = self._ledger_entry(tmp_path)
        assert ent["api_matched"] is False
        assert ent["verified_identifier"] is None
        assert ent["verified_identifier_value"] is None
        assert "cleaning_abstained" not in ent
        assert result["abstained_entries"] == 0


class TestYearKeyWriteSafety:
    """A comparison KEY is not
    automatically a value that may be written into the .bib."""

    def test_whitespace_scoped_year_never_erases_a_populated_year(self, tmp_path):
        """`" "` is raw-truthy but canonicalizes to "". Testing raw truthiness
        and then writing the canonical form planned year_corrected
        ("2007" -> "") - it emptied a populated year."""
        from metadata_cleaner import plan_entry_cleaning
        from pybtex.database import parse_string

        index = build_metadata_index(tmp_path / "nonexistent")
        entry = parse_string(
            "@article{x,author={A, B},title={T},year={2007},doi={10.1/x}}",
            "bibtex").entries["x"]
        api = {"year": " ", "entry_scoped": True, "year_basis": "published-print",
               "doi": "10.1/x", "title": "T"}

        plan = plan_entry_cleaning(entry, index, api)

        assert plan["year_corrected"] is None

    def test_non_numeric_scoped_year_is_never_written(self, tmp_path):
        """"n.d." is a legitimate key for comparison but must not be written
        into the bib as a corrected year."""
        from metadata_cleaner import plan_entry_cleaning
        from pybtex.database import parse_string

        index = build_metadata_index(tmp_path / "nonexistent")
        entry = parse_string(
            "@article{x,author={A, B},title={T},year={2007},doi={10.1/x}}",
            "bibtex").entries["x"]
        api = {"year": "n.d.", "entry_scoped": True, "year_basis": "published-print",
               "doi": "10.1/x", "title": "T"}

        plan = plan_entry_cleaning(entry, index, api)

        assert plan["year_corrected"] is None

    def test_a_real_year_is_still_corrected(self, tmp_path):
        from metadata_cleaner import plan_entry_cleaning
        from pybtex.database import parse_string

        index = build_metadata_index(tmp_path / "nonexistent")
        entry = parse_string(
            "@article{x,author={A, B},title={T},year={2019},doi={10.1/x}}",
            "bibtex").entries["x"]
        api = {"year": 2007, "entry_scoped": True, "year_basis": "published-print",
               "doi": "10.1/x", "title": "T"}

        plan = plan_entry_cleaning(entry, index, api)

        assert plan["year_corrected"] == ("2019", "2007")

    @pytest.mark.parametrize("value,expected", [
        ("2007.", "2007."),      # `0+`: a bare trailing dot is NOT an integral year
        (-0.0, "0"),             # signed zero normalizes
        ("-000", "0"),
        ("-2007", "-2007"),
    ])
    def test_grammar_edges(self, value, expected):
        assert _year_key(value) == expected


class TestYearlessScopedRecordCannotSettleAConflict:
    """A scoped record with no usable year supplies no evidence about which
    of two disagreeing broad years is right, so it must not suppress the
    pooled-conflict abstention."""

    def _index(self, tmp_path, scoped_year=None):
        scoped = {"title": "T", "doi": "10.1/y"}
        if scoped_year is not None:
            scoped["year"] = scoped_year
        return build_metadata_index(make_json_dir(tmp_path, {
            "s2_a.json": {"source": "semantic_scholar",
                          "results": [{"title": "T", "year": 2007, "doi": "10.1/y"}]},
            "s2_b.json": {"source": "semantic_scholar",
                          "results": [{"title": "T", "year": 2019, "doi": "10.1/y"}]},
            "verify_1.json": {"source": "crossref", "results": [scoped]},
        }))

    def _entry(self):
        from pybtex.database import parse_string
        return parse_string(
            "@article{y,author={A, B},title={T},year={2007},doi={10.1/y}}",
            "bibtex").entries["y"]

    def test_yearless_scoped_record_falls_through_to_abstention(self, tmp_path):
        from metadata_cleaner import CleaningAbstention, find_api_entry_for_bib_entry

        out = find_api_entry_for_bib_entry(self._entry(), self._index(tmp_path))

        assert isinstance(out, CleaningAbstention)
        assert out.reason == "pooled_year_conflict"

    def test_whitespace_scoped_year_counts_as_yearless(self, tmp_path):
        from metadata_cleaner import CleaningAbstention, find_api_entry_for_bib_entry

        assert isinstance(
            find_api_entry_for_bib_entry(
                self._entry(), self._index(tmp_path, scoped_year="  ")),
            CleaningAbstention)

    def test_a_scoped_year_does_settle_the_conflict(self, tmp_path):
        from metadata_cleaner import find_api_entry_for_bib_entry

        api = find_api_entry_for_bib_entry(
            self._entry(), self._index(tmp_path, scoped_year=2007))

        assert api is not None
        assert api["year"] == 2007


class TestScopedPreferenceDoesNotIncreaseDestruction:
    def test_year_bearing_swap_never_picks_a_less_complete_record(self, tmp_path):
        """The selected record governs verification of EVERY field. Swapping
        to a sparse record just because it carries a year would let the
        cleaner delete journal/volume/pages the first record verified."""
        from metadata_cleaner import find_api_entry_for_bib_entry
        from pybtex.database import parse_string

        json_dir = make_json_dir(tmp_path, {
            "verify_1.json": {"source": "crossref", "results": [{
                "title": "T", "doi": "10.1/z",
                "container_title": "Mind", "volume": "120", "page": "1-20",
            }]},
            "verify_9.json": {"source": "crossref", "results": [{
                "title": "T", "doi": "10.1/z", "year": 2011,
            }]},
        })
        index = build_metadata_index(json_dir)
        entry = parse_string(
            "@article{z,author={A, B},title={T},year={2011},"
            "journal={Mind},volume={120},doi={10.1/z}}", "bibtex").entries["z"]

        api = find_api_entry_for_bib_entry(entry, index)

        assert api is not None
        assert api["container_title"] == "Mind"   # kept the complete record


class TestWriteGateMatchesTheGrammar:
    """The write gate used
    `api_year.lstrip("-").isdigit()`, a DIFFERENT language from
    _INTEGRAL_YEAR_RE - it re-admitted exactly what the grammar rejects."""

    @pytest.mark.parametrize("bad_year", [
        "٢٠٠٧",   # Arabic-Indic digits: isdigit() is True
        "²⁰⁰⁷",   # superscript digits: isdigit() is True
        "--2007",                     # lstrip("-") removes BOTH signs
        "-2007",                      # negative: not a publication year
        "1" * 40,                     # absurd magnitude
        "0",                          # year zero is not a publication year
    ])
    def test_ungrammatical_years_are_never_written(self, tmp_path, bad_year):
        from metadata_cleaner import plan_entry_cleaning
        from pybtex.database import parse_string

        index = build_metadata_index(tmp_path / "nonexistent")
        entry = parse_string(
            "@article{x,author={A, B},title={T},year={2007},doi={10.1/x}}",
            "bibtex").entries["x"]
        api = {"year": bad_year, "entry_scoped": True,
               "year_basis": "published-print", "doi": "10.1/x"}

        assert plan_entry_cleaning(entry, index, api)["year_corrected"] is None

    @pytest.mark.parametrize("good_year", [2007, "2007", 2007.0, "0002007", 1650])
    def test_plausible_years_are_still_written(self, tmp_path, good_year):
        from metadata_cleaner import plan_entry_cleaning
        from pybtex.database import parse_string

        index = build_metadata_index(tmp_path / "nonexistent")
        entry = parse_string(
            "@article{x,author={A, B},title={T},year={1999},doi={10.1/x}}",
            "bibtex").entries["x"]
        api = {"year": good_year, "entry_scoped": True,
               "year_basis": "published-print", "doi": "10.1/x"}

        plan = plan_entry_cleaning(entry, index, api)

        assert plan["year_corrected"] == ("1999", _year_key(good_year))


class TestNumericZeroIsNotTreatedAsAbsent:
    """`record.get("year") or ""` made numeric 0 yearless while "0" was
    year-bearing - the exact int/str split _year_key exists to erase."""

    def test_scoped_years_zero_and_2007_are_a_disagreement(self, tmp_path):
        from metadata_cleaner import CleaningAbstention, find_api_entry_for_bib_entry
        from pybtex.database import parse_string

        json_dir = make_json_dir(tmp_path, {
            "verify_1.json": {"source": "crossref",
                              "results": [{"title": "T", "doi": "10.1/z", "year": 0}]},
            "verify_9.json": {"source": "crossref",
                              "results": [{"title": "T", "doi": "10.1/z", "year": 2007}]},
        })
        index = build_metadata_index(json_dir)
        entry = parse_string(
            "@article{z,author={A, B},title={T},year={2007},doi={10.1/z}}",
            "bibtex").entries["z"]

        out = find_api_entry_for_bib_entry(entry, index)

        assert isinstance(out, CleaningAbstention)
        assert out.reason == "scoped_year_disagreement"

    def test_authority_does_not_depend_on_int_vs_str_encoding(self, tmp_path):
        """A scoped year of 0 and of "0" must behave identically."""
        from metadata_cleaner import find_api_entry_for_bib_entry
        from pybtex.database import parse_string

        def outcome(year_value):
            sub = tmp_path / repr(year_value).replace("'", "s")
            sub.mkdir()
            json_dir = make_json_dir(sub, {
                "s2_a.json": {"source": "semantic_scholar",
                              "results": [{"title": "T", "year": 2007, "doi": "10.1/w"}]},
                "s2_b.json": {"source": "semantic_scholar",
                              "results": [{"title": "T", "year": 2019, "doi": "10.1/w"}]},
                "verify_1.json": {"source": "crossref",
                                  "results": [{"title": "T", "doi": "10.1/w",
                                               "year": year_value}]},
            })
            entry = parse_string(
                "@article{w,author={A, B},title={T},year={2007},doi={10.1/w}}",
                "bibtex").entries["w"]
            r = find_api_entry_for_bib_entry(
                entry, build_metadata_index(json_dir))
            # Discriminate all three contract outcomes (dict / abstention /
            # None), not just None-ness - int 0 and "0" must land on the
            # SAME one.
            return (type(r).__name__, getattr(r, "reason", None))

        assert outcome(0) == outcome("0")


class TestScopedSwapPreservesVerificationPower:
    """Counting fields is not enough: an equally-sized but DISJOINT record
    cannot verify what the first one could, so the swap deleted data."""

    def test_equal_count_disjoint_record_does_not_win(self, tmp_path):
        from metadata_cleaner import find_api_entry_for_bib_entry
        from pybtex.database import parse_string

        json_dir = make_json_dir(tmp_path, {
            "verify_1.json": {"source": "crossref", "results": [{
                "title": "T", "doi": "10.1/q",
                "container_title": "Mind", "volume": "120",
            }]},
            "verify_9.json": {"source": "crossref", "results": [{
                "title": "T", "doi": "10.1/q", "year": 2011,
                "issue": "3", "publisher": "OUP",
            }]},
        })
        index = build_metadata_index(json_dir)
        entry = parse_string(
            "@article{q,author={A, B},title={T},year={2011},"
            "journal={Mind},volume={120},doi={10.1/q}}", "bibtex").entries["q"]

        api = find_api_entry_for_bib_entry(entry, index)

        assert api is not None
        assert api["container_title"] == "Mind"

    def test_whitespace_fields_do_not_count_as_supplied(self, tmp_path):
        from metadata_cleaner import _record_completeness

        assert _record_completeness({"publisher": " ", "issue": " "}) == 0


class TestYearBasisGate:
    """The second licence for a year overwrite: the record must say WHICH
    CrossRef date field its year came from, and it must be a version-of-record
    field.

    verify_paper.py used to read CrossRef's `published` first, which is the
    EARLIEST of published-print and published-online. Over the 43 local
    corpora, 27 of 42 year rewrites therefore replaced a year that exactly
    matched `published-print` with the online-first year (Mind 130(517): print
    2021, online 2019). Those records are still on disk in delivered reviews
    and nothing in them separates the good years from the bad, so a record with
    no `year_basis` may not overwrite - it is refused, and counted.
    """

    BIB = """@article{pinder2019conceptual,
  author = {Pinder, Mark},
  title = {Conceptual Engineering},
  journal = {Mind},
  year = {2021},
  volume = {130},
  number = {517},
  doi = {10.1093/mind/fzz069}
}"""

    def _run(self, tmp_path, record):
        payload = {"status": "success", "source": "crossref", "results": [record]}
        json_dir = make_json_dir(tmp_path, {"verify_pinder.json": payload})
        bib = tmp_path / "lit.bib"
        bib.write_text(self.BIB, encoding="utf-8")
        return clean_bibtex(bib, json_dir), bib

    # Everything except the year matches the bib, so the only thing under test
    # is the year gate - no unrelated field stripping muddies the assertions.
    ONLINE_FIRST = {
        "title": "Conceptual Engineering",
        "container_title": "Mind",
        "volume": "130",
        "issue": "517",
        "year": 2019,
        "doi": "10.1093/mind/fzz069",
    }

    def test_legacy_record_without_a_basis_cannot_overwrite(self, tmp_path):
        result, bib = self._run(tmp_path, self.ONLINE_FIRST)

        assert result["years_corrected"] == 0
        assert "2021" in bib.read_text(encoding="utf-8")
        assert_no_cleaned_marker(bib.read_text(encoding="utf-8"))

    def test_the_refusal_is_countable_and_warned(self, tmp_path):
        result, _ = self._run(tmp_path, self.ONLINE_FIRST)

        assert result["years_declined"] == [
            ["2021", "2019", "verify_pinder.json", "no-version-of-record-date"]]
        assert any("online-first" in w for w in result["warnings"])

    def test_registration_timestamp_cannot_overwrite(self, tmp_path):
        """`created` is when CrossRef was told about the work."""
        record = dict(self.ONLINE_FIRST, year_basis="created")

        result, bib = self._run(tmp_path, record)

        assert result["years_corrected"] == 0
        assert "2021" in bib.read_text(encoding="utf-8")

    def test_print_year_still_corrects(self, tmp_path):
        """The gate must not be vacuous: a properly-provenanced record from the
        fixed producer still fixes a genuinely wrong bib year."""
        record = dict(self.ONLINE_FIRST, year=2021, year_basis="published-print")
        bib_wrong_year = self.BIB.replace("year = {2021}", "year = {2019}")
        payload = {"status": "success", "source": "crossref", "results": [record]}
        json_dir = make_json_dir(tmp_path, {"verify_pinder.json": payload})
        bib = tmp_path / "lit.bib"
        bib.write_text(bib_wrong_year, encoding="utf-8")

        result = clean_bibtex(bib, json_dir)

        assert result["years_corrected"] == 1
        assert result["years_declined"] == []
        assert "2021" in bib.read_text(encoding="utf-8")

    def test_online_only_journal_still_corrects(self, tmp_path):
        """No print edition: `published` IS the citation year."""
        record = dict(self.ONLINE_FIRST, year=2020, year_basis="published")
        payload = {"status": "success", "source": "crossref", "results": [record]}
        json_dir = make_json_dir(tmp_path, {"verify_pinder.json": payload})
        bib = tmp_path / "lit.bib"
        bib.write_text(self.BIB, encoding="utf-8")

        result = clean_bibtex(bib, json_dir)

        assert result["years_corrected"] == 1

    def test_unscoped_and_undated_declines_report_different_reasons(self, tmp_path):
        """The two licences fail for different causes and want different fixes
        (re-verify the entry vs. re-run under the fixed producer), so the
        reason travels with the refusal."""
        from metadata_cleaner import plan_entry_cleaning
        from pybtex.database import parse_string

        index = build_metadata_index(tmp_path / "nonexistent")
        entry = parse_string(
            "@article{x,author={A, B},title={T},year={2021},doi={10.1/x}}",
            "bibtex").entries["x"]

        unscoped = plan_entry_cleaning(entry, index, {
            "year": 2019, "year_basis": "published-print", "doi": "10.1/x",
            "entry_scoped": False, "source_file": "s2_dump.json"})
        undated = plan_entry_cleaning(entry, index, {
            "year": 2019, "doi": "10.1/x",
            "entry_scoped": True, "source_file": "verify_x.json"})

        assert unscoped["year_correction_declined"][3] == "unscoped"
        assert undated["year_correction_declined"][3] == "no-version-of-record-date"

    def test_a_missing_year_is_still_filled(self, tmp_path):
        """The gate protects POPULATED years. An entry with no year at all
        loses nothing, so this path is unchanged."""
        from metadata_cleaner import plan_entry_cleaning
        from pybtex.database import parse_string

        index = build_metadata_index(tmp_path / "nonexistent")
        entry = parse_string(
            "@article{x,author={A, B},title={T},doi={10.1/x}}",
            "bibtex").entries["x"]

        plan = plan_entry_cleaning(entry, index, {
            "year": 2019, "doi": "10.1/x", "entry_scoped": True})

        assert plan["year_corrected"] is None
        assert plan["year_correction_declined"] is None


class TestIndexStarvedFlag:
    """A starved index and a clean bill of health used to be distinguishable
    only by free-text warnings."""

    def test_flag_set_when_no_file_yields_a_record(self, tmp_path):
        json_dir = make_json_dir(tmp_path, {
            "final_selection.json": ["not", "an", "envelope"],
            "verify_missing.json": {"status": "error", "source": "crossref",
                                    "results": []},
        })
        bib = tmp_path / "lit.bib"
        bib.write_text(SPARROW_BIB_CORRECT, encoding="utf-8")

        result = clean_bibtex(bib, json_dir)

        assert result["index_starved"] is True
        assert result["success"] is True
        assert result["entries_total"] == 1
        assert result["unmatched_entries"] == 1

    def test_flag_clear_on_an_ordinary_run(self, tmp_path):
        json_dir = make_json_dir(tmp_path, {"verify_sparrow.json": VERIFY_RESULT})
        bib = tmp_path / "lit.bib"
        bib.write_text(SPARROW_BIB_CORRECT, encoding="utf-8")

        result = clean_bibtex(bib, json_dir)

        assert result["index_starved"] is False


# --- The reprint-edition direction bound ----------------------------------

RAWLS_DOI = "10.2307/j.ctv1pncngc"


def _verify_book_record(year, suggested_bibtex_type="book",
                        crossref_type="monograph", title="The Law of Peoples"):
    """Entry-scoped CrossRef verify record for a book, verify_paper.py shape.

    The live failure: JSTOR registered this DOI against the 2001 paperback of
    The Law of Peoples (Harvard UP 1999), so CrossRef's published-print is
    genuinely 2001 for the DOI while being the wrong citation year for the
    work - every component behaved as designed and a canonical book was
    misdated, which then manufactured a spurious Chicago a/b collision with
    Justice as Fairness (2001)."""
    return {
        "status": "success",
        "source": "crossref",
        "results": [{
            "title": title,
            "year": year,
            "year_basis": "published-print",
            "doi": RAWLS_DOI,
            "publisher": "Harvard University Press",
            "type": crossref_type,
            "suggested_bibtex_type": suggested_bibtex_type,
        }],
    }


def _rawls_bib(year):
    return f"""@book{{rawls1999lawofpeoples,
  author = {{Rawls, John}},
  title = {{The Law of Peoples}},
  publisher = {{Harvard University Press}},
  year = {{{year}}},
  doi = {{{RAWLS_DOI}}}
}}"""


class TestBookYearDirectionBound:
    """A book's year must never be moved LATER by a CrossRef record: a
    reprint edition gets its own DOI whose print year postdates the work's
    real publication year, and a reprint can only move a year forward."""

    def test_reprint_print_year_does_not_move_book_year_later(self, tmp_path):
        json_dir = make_json_dir(tmp_path, {
            "verify_1_rawls1999lop.json": _verify_book_record(2001),
        })
        bib = tmp_path / "test.bib"
        bib.write_text(_rawls_bib(1999), encoding="utf-8")

        result = clean_bibtex(bib, json_dir)

        assert result["years_corrected"] == 0
        content = bib.read_text(encoding="utf-8")
        assert "1999" in content
        assert_no_cleaned_marker(content)

    def test_book_decline_is_recorded_with_its_own_reason(self, tmp_path):
        json_dir = make_json_dir(tmp_path, {
            "verify_1_rawls1999lop.json": _verify_book_record(2001),
        })
        bib = tmp_path / "test.bib"
        bib.write_text(_rawls_bib(1999), encoding="utf-8")

        result = clean_bibtex(bib, json_dir)

        assert len(result["years_declined"]) == 1
        declined = result["years_declined"][0]
        assert declined[0] == "1999"
        assert declined[1] == "2001"
        assert declined[3] == "book-year-moved-later"
        assert any("book" in w for w in result["warnings"])

    def test_book_year_still_corrects_toward_earlier(self, tmp_path):
        """The bound is a DIRECTION bound, not a book-year freeze: a bib
        wrongly carrying the reprint year is still corrected back to the
        earlier (original-edition) print year."""
        json_dir = make_json_dir(tmp_path, {
            "verify_1_rawls1999lop.json": _verify_book_record(1999),
        })
        bib = tmp_path / "test.bib"
        bib.write_text(_rawls_bib(2001), encoding="utf-8")

        result = clean_bibtex(bib, json_dir)

        assert result["years_corrected"] == 1
        content = bib.read_text(encoding="utf-8")
        assert re.search(r"year\s*=\s*[{\"]1999", content)
        assert "year:2001" in content  # marker records the old value

    def test_article_record_may_still_move_a_year_later(self, tmp_path):
        """The bound covers only the reprint-capable book class. For
        articles the later print year IS the citation year (the online-first
        class, fixed by the cleaner/year hardening), so an @article entry
        with an article-typed record must still correct 2011 -> 2012.
        Bookness on EITHER side (record type or bib entry type) triggers the
        bound, so this test keeps both sides article-typed."""
        record = _verify_book_record(2012, suggested_bibtex_type="article",
                                     crossref_type="journal-article",
                                     title="Prescribing Institutions Without Ideal Theory")
        json_dir = make_json_dir(tmp_path, {
            "verify_1_wiens.json": record,
        })
        bib = tmp_path / "test.bib"
        bib.write_text(f"""@article{{wiens2011prescribing,
  author = {{Wiens, David}},
  title = {{Prescribing Institutions Without Ideal Theory}},
  journal = {{Journal of Political Philosophy}},
  year = {{2011}},
  doi = {{{RAWLS_DOI}}}
}}""", encoding="utf-8")

        result = clean_bibtex(bib, json_dir)

        assert result["years_corrected"] == 1
        content = bib.read_text(encoding="utf-8")
        assert re.search(r"year\s*=\s*[{\"]2012", content)

    def test_nonintegral_book_year_fails_closed(self, tmp_path):
        """With a bib year the direction test cannot parse ("n.d."), the
        guard cannot prove the move is not later, so for books it declines
        (counted, never silent) rather than writing - under its own reason,
        since the remediation (fix the malformed year) differs from the
        moved-later case's (check for a reprint DOI)."""
        json_dir = make_json_dir(tmp_path, {
            "verify_1_rawls1999lop.json": _verify_book_record(2001),
        })
        bib = tmp_path / "test.bib"
        bib.write_text(_rawls_bib("n.d."), encoding="utf-8")

        result = clean_bibtex(bib, json_dir)

        assert result["years_corrected"] == 0
        assert len(result["years_declined"]) == 1
        assert result["years_declined"][0][3] == "book-year-direction-unknown"
        content = bib.read_text(encoding="utf-8")
        assert "n.d." in content


class TestDirectionBoundCoverage:
    """Review findings on the reprint-edition direction bound:
    bookness keyed on suggested_bibtex_type == "book" exactly missed (a) the
    chapter class - a per-chapter DOI of the same reprint edition maps to
    "incollection" and the researcher agent explicitly instructs
    @incollection entries with chapter DOIs, and (b) records written before
    verify_paper.py emitted the field at all (pre-2026-02-09 workspaces),
    where the bib entry's own @book type is the only bookness evidence."""

    def test_chapter_record_of_reprint_does_not_move_year_later(self, tmp_path):
        record = _verify_book_record(2001, suggested_bibtex_type="incollection",
                                     crossref_type="book-chapter")
        json_dir = make_json_dir(tmp_path, {
            "verify_1_rawlschapter.json": record,
        })
        bib = tmp_path / "test.bib"
        bib.write_text(f"""@incollection{{rawls1999chapter,
  author = {{Rawls, John}},
  title = {{Section 58}},
  booktitle = {{The Law of Peoples}},
  year = {{1999}},
  doi = {{{RAWLS_DOI}}}
}}""", encoding="utf-8")

        result = clean_bibtex(bib, json_dir)

        assert result["years_corrected"] == 0
        assert result["years_declined"][0][3] == "book-year-moved-later"

    def test_record_side_bookness_is_case_folded(self, tmp_path):
        """The producer emits lowercase types today, but the record side used
        to compare case-SENSITIVELY while the entry side folded — one
        producer change away from silently skipping the bound (2026-08-16
        review finding). Entry is @misc so only the record side can supply
        bookness here."""
        record = _verify_book_record(2001, suggested_bibtex_type="Book")
        json_dir = make_json_dir(tmp_path, {
            "verify_1_rawls1999lop.json": record,
        })
        bib = tmp_path / "test.bib"
        bib.write_text(_rawls_bib(1999).replace("@book", "@misc"),
                       encoding="utf-8")

        result = clean_bibtex(bib, json_dir)

        assert result["years_corrected"] == 0
        assert result["years_declined"][0][3] == "book-year-moved-later"

    def test_book_bib_entry_is_bookness_evidence_when_record_lacks_the_field(
            self, tmp_path):
        """A verify record written before the producer emitted
        suggested_bibtex_type must not reopen the Rawls rewrite when the bib
        entry itself says @book."""
        record = _verify_book_record(2001)
        del record["results"][0]["suggested_bibtex_type"]
        del record["results"][0]["type"]
        json_dir = make_json_dir(tmp_path, {
            "verify_1_rawls1999lop.json": record,
        })
        bib = tmp_path / "test.bib"
        bib.write_text(_rawls_bib(1999), encoding="utf-8")

        result = clean_bibtex(bib, json_dir)

        assert result["years_corrected"] == 0
        assert result["years_declined"][0][3] == "book-year-moved-later"

    def test_article_bib_entry_with_fieldless_record_still_corrects(self, tmp_path):
        """The entry-type fallback must not over-block: an @article whose
        record lacks the field keeps the pre-bound behavior (year may move
        later - the online-first class)."""
        record = _verify_book_record(2012, title="Prescribing Institutions Without Ideal Theory")
        del record["results"][0]["suggested_bibtex_type"]
        del record["results"][0]["type"]
        json_dir = make_json_dir(tmp_path, {
            "verify_1_wiens.json": record,
        })
        bib = tmp_path / "test.bib"
        bib.write_text(f"""@article{{wiens2011,
  author = {{Wiens, David}},
  title = {{Prescribing Institutions Without Ideal Theory}},
  journal = {{Journal of Political Philosophy}},
  year = {{2011}},
  doi = {{{RAWLS_DOI}}}
}}""", encoding="utf-8")

        result = clean_bibtex(bib, json_dir)

        assert result["years_corrected"] == 1


class TestDeclineReasonReporting:
    """Review findings: the unparseable-year branch reused the moved-later
    reason (sending the operator hunting reprint DOIs when the remediation
    is fixing a malformed year), and the summary derived one bucket by
    subtraction (a future reason would be silently misreported)."""

    def test_unparseable_book_year_gets_its_own_reason(self, tmp_path):
        json_dir = make_json_dir(tmp_path, {
            "verify_1_rawls1999lop.json": _verify_book_record(2001),
        })
        bib = tmp_path / "test.bib"
        bib.write_text(_rawls_bib("n.d."), encoding="utf-8")

        result = clean_bibtex(bib, json_dir)

        assert result["years_corrected"] == 0
        assert result["years_declined"][0][3] == "book-year-direction-unknown"
        assert any("could not be compared" in w for w in result["warnings"])
        assert not any("moved LATER" in w for w in result["warnings"])


# --- PL-43: a work Verify kept although CrossRef names another work by its DOI

CHEN_TITLE = ("Supporting or Replacing Students'Reasoning? Cognitive Offloading in "
              "AI-Assisted Proof Learning")
JIANG_TITLE = ("AI-based cognitive offloading by students in higher education: "
               "Factors influencing cognitive delegation to AI")


def _kept_conflict_case(tmp_path, bib_title=CHEN_TITLE, api_title=JIANG_TITLE):
    """Measured shape (run pl43-t1, cites_3_seed3.json): S2's record carries
    a DOI whose CrossRef record is another work (Jiang 2025). Verify keeps
    the S2 work on its own record; another entry kept the Jiang record, so
    its entry-scoped CrossRef envelope is in the same json dir."""
    json_dir = make_json_dir(tmp_path, {
        "s2_3_chen2026supporting.json": {
            "status": "success", "source": "semantic_scholar", "query": "211a",
            "results": [{"paperId": "211a", "title": CHEN_TITLE, "year": 2026,
                         "doi": "10.1/jiang", "authors": [{"name": "Wei Chen"}],
                         "venue": "Computers & Education",
                         "journal": {"name": "Computers & Education", "volume": "9",
                                     "pages": "1-9"},
                         "publicationTypes": ["JournalArticle"]}],
            "count": 1, "errors": []},
        "verify_1_jiang2025aibased.json": {
            "status": "success", "source": "crossref", "query": "10.1/jiang",
            "results": [{"verified": True, "doi": "10.1/jiang", "title": api_title,
                         "authors": [{"family": "Jiang", "given": "Li"}], "editors": [],
                         "year": 2025, "year_basis": "published",
                         "container_title": "Social Sciences & Humanities Open",
                         "volume": "12", "issue": "3", "page": "100-120",
                         "publisher": "Elsevier", "suggested_bibtex_type": "article"}],
            "count": 1, "errors": []},
    })
    bib = tmp_path / "literature-domain-3.bib"
    bib.write_text("@article{chen2026supporting,\n  author = {Wei Chen},\n"
                   f"  title = {{{bib_title}}},\n  journal = {{Computers \\& Education}},\n"
                   "  year = {2026},\n  volume = {9},\n  pages = {1--9},\n"
                   "  doi = {10.1/jiang},\n  keywords = {offloading, High}\n}\n",
                   encoding="utf-8")
    return bib, json_dir


def test_a_doi_record_of_another_work_does_not_clean_the_entry(tmp_path):
    bib, json_dir = _kept_conflict_case(tmp_path)
    before = bib.read_text(encoding="utf-8")
    result = clean_bibtex(bib, json_dir)
    assert result["abstained_entries"] == 1 and result["years_corrected"] == 0
    assert result["cleaned_entries"] == {}
    assert bib.read_text(encoding="utf-8") == before
    assert any("has another title" in w for w in result["warnings"])
    ledger = json.loads((tmp_path / "intermediate_files" / "json"
                         / "cleaning_ledger-literature-domain-3.json")
                        .read_text(encoding="utf-8"))
    rec = ledger["entries"]["chen2026supporting"]
    assert rec["cleaning_abstained"] == "doi_names_another_title"
    # The DOI names another work: nothing about this entry is attested.
    assert rec["api_matched"] is False
    assert rec["verified_identifier"] is None and rec["verified_identifier_value"] is None


@pytest.mark.parametrize("api_title", [
    CHEN_TITLE,                                    # the same work: cleaned as before
    "<i>Supporting or Replacing Students'Reasoning?</i> Cognitive Offloading in "
    "AI-Assisted Proof Learning",                  # CrossRef markup
    "Supporting or Replacing Students'Reasoning? Cognitive Offloading in "
    "AI-Assisted Proof Learning&amp;nbsp;",       # double-escaped no-break space
])
def test_a_doi_record_of_the_same_work_still_cleans(tmp_path, api_title):
    bib, json_dir = _kept_conflict_case(tmp_path, api_title=api_title)
    result = clean_bibtex(bib, json_dir)
    assert result["abstained_entries"] == 0 and result["years_corrected"] == 1


def test_only_an_entry_scoped_record_of_another_title_abstains(tmp_path):
    """A broad dump's record of the DOI with another title is matched as
    before (measured on pl43-t1: an OpenAlex survey title with its full
    subtitle was the only such hit, 1 of 1141 entries)."""
    bib, json_dir = _kept_conflict_case(tmp_path)
    verify = json_dir / "verify_1_jiang2025aibased.json"
    data = json.loads(verify.read_text(encoding="utf-8"))
    data["results"].append(dict(data["results"][0], doi="10.1/other", title="Another"))
    verify.write_text(json.dumps(data), encoding="utf-8")     # now a broad dump
    clean_bibtex(bib, json_dir)
    ledger = json.loads((tmp_path / "intermediate_files" / "json"
                         / "cleaning_ledger-literature-domain-3.json").read_text(encoding="utf-8"))
    # (The pooled 2025/2026 year conflict still abstains, as before.)
    assert ledger["entries"]["chen2026supporting"].get("cleaning_abstained") != \
        "doi_names_another_title"


def test_a_broad_dump_naming_another_title_for_the_doi_does_not_abstain(tmp_path):
    """The discriminating half of the test above. That test keeps the S2
    record of the work beside the dump, so the DOI lookup never returns the
    other-title record and the `entry_scoped` condition is not reached (a
    mutation that drops `api.get("entry_scoped")` from the guard stays green
    there). Here the ONLY record of the DOI is a broad dump's, carrying
    another title: it must be matched as before, not abstained on."""
    json_dir = make_json_dir(tmp_path, {
        "openalex_3_q1.json": {
            "status": "success", "source": "openalex", "query": "offloading",
            "results": [
                {"openalex_id": "W1", "doi": "10.1/jiang", "title": JIANG_TITLE,
                 "publication_year": 2026, "authors": [{"name": "Wei Chen"}]},
                {"openalex_id": "W2", "doi": "10.1/other", "title": "Another",
                 "publication_year": 2020, "authors": [{"name": "A B"}]}],
            "count": 2, "errors": []},
    })
    bib = tmp_path / "literature-domain-3.bib"
    bib.write_text("@article{chen2026supporting,\n  author = {Wei Chen},\n"
                   f"  title = {{{CHEN_TITLE}}},\n  year = {{2026}},\n"
                   "  doi = {10.1/jiang},\n  keywords = {offloading, High}\n}\n",
                   encoding="utf-8")
    result = clean_bibtex(bib, json_dir)
    assert result["abstained_entries"] == 0
    ledger = json.loads((tmp_path / "intermediate_files" / "json"
                         / "cleaning_ledger-literature-domain-3.json").read_text(encoding="utf-8"))
    rec = ledger["entries"]["chen2026supporting"]
    assert rec.get("cleaning_abstained") is None
    assert rec["api_matched"] is True
