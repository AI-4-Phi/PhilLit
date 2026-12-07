"""Tests for dedupe_bib.py - BibTeX deduplication script."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

# Add script directory to path
SCRIPT_DIR = Path(__file__).parent.parent / "skills" / "literature-review" / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

SCRIPT_PATH = SCRIPT_DIR / "dedupe_bib.py"

from dedupe_bib import (
    _extract_keywords_value, parse_importance, upgrade_importance,
    extract_doi, deduplicate_bib, check_intra_entry_duplicates,
    has_abstract, has_incomplete_flag, remove_incomplete_flag, merge_entries
)


# =============================================================================
# Test Fixtures
# =============================================================================

@pytest.fixture
def sample_entry_high():
    """BibTeX entry with High importance."""
    return """@article{rawls1971theory,
  author = {Rawls, John},
  title = {A Theory of Justice},
  year = {1971},
  keywords = {contractualism, High}
}"""


@pytest.fixture
def sample_entry_medium():
    """BibTeX entry with Medium importance."""
    return """@article{frankfurt1971freedom,
  author = {Frankfurt, Harry G.},
  title = {Freedom of the Will and the Concept of a Person},
  year = {1971},
  keywords = {free-will, Medium}
}"""


@pytest.fixture
def sample_entry_low():
    """BibTeX entry with Low importance."""
    return """@article{test2020paper,
  author = {Test, Author},
  title = {A Test Paper},
  year = {2020},
  keywords = {testing, Low}
}"""


@pytest.fixture
def sample_comment():
    """BibTeX @comment block (domain metadata)."""
    return """@comment{
====================================================================
DOMAIN: Test Domain
SEARCH_DATE: 2024-01-01
PAPERS_FOUND: 5 total (High: 2, Medium: 2, Low: 1)
====================================================================
}"""


@pytest.fixture
def sample_entry_medium_in_title():
    """BibTeX entry with 'Medium' in title and 'Low' in keywords."""
    return """@article{schaffer2009medium,
  author = {Schaffer, Jonathan},
  title = {Medium-sized Objects and the Problem of Composition},
  year = {2009},
  keywords = {mereology, Low}
}"""


@pytest.fixture
def sample_entry_high_in_abstract():
    """BibTeX entry with 'High' in abstract and 'Medium' in keywords."""
    return """@article{korsgaard2008constitution,
  author = {Korsgaard, Christine M.},
  title = {The Constitution of Agency},
  year = {2008},
  abstract = {This paper develops a High-level account of agency and its relation to moral responsibility.},
  keywords = {agency, Medium}
}"""


@pytest.fixture
def sample_entry_utf8():
    """BibTeX entry with UTF-8 characters in author name."""
    return """@article{muller2020ethics,
  author = {Müller, Hans-Georg and García, María},
  title = {Éthique et Philosophie},
  year = {2020},
  keywords = {ethics, High}
}"""


# =============================================================================
# Tests for parse_importance
# =============================================================================

class TestParseImportance:
    """Tests for parse_importance function."""

    def test_high(self, sample_entry_high):
        assert parse_importance(sample_entry_high) == 'High'

    def test_medium(self, sample_entry_medium):
        assert parse_importance(sample_entry_medium) == 'Medium'

    def test_low(self, sample_entry_low):
        assert parse_importance(sample_entry_low) == 'Low'

    def test_missing_returns_low(self):
        entry = "@article{test,\n  title = {Test},\n  keywords = {topic}\n}"
        assert parse_importance(entry) == 'Low'

    def test_no_keywords_returns_low(self):
        entry = "@article{test,\n  title = {Test}\n}"
        assert parse_importance(entry) == 'Low'

    def test_parse_importance_ignores_title(self, sample_entry_medium_in_title):
        """'Medium' in title should NOT be detected; keywords has 'Low'."""
        assert parse_importance(sample_entry_medium_in_title) == 'Low'

    def test_parse_importance_ignores_abstract(self, sample_entry_high_in_abstract):
        """'High' in abstract should NOT be detected; keywords has 'Medium'."""
        assert parse_importance(sample_entry_high_in_abstract) == 'Medium'


# =============================================================================
# Tests for upgrade_importance
# =============================================================================

class TestUpgradeImportance:
    """Tests for upgrade_importance function."""

    def test_medium_to_high(self, sample_entry_medium):
        result = upgrade_importance(sample_entry_medium, 'High')
        assert 'High' in result
        assert 'Medium' not in result

    def test_low_to_high(self, sample_entry_low):
        result = upgrade_importance(sample_entry_low, 'High')
        assert 'High' in result
        assert 'Low' not in result

    def test_low_to_medium(self, sample_entry_low):
        result = upgrade_importance(sample_entry_low, 'Medium')
        assert 'Medium' in result
        assert 'Low' not in result

    def test_no_existing_importance(self):
        entry = "@article{test,\n  title = {Test},\n  keywords = {topic}\n}"
        result = upgrade_importance(entry, 'High')
        assert result == entry

    def test_upgrade_importance_preserves_title(self, sample_entry_medium_in_title):
        """Upgrading Low->High in keywords must NOT touch 'Medium' in title."""
        result = upgrade_importance(sample_entry_medium_in_title, 'High')
        assert 'Medium-sized Objects' in result  # title intact
        assert 'High' in _extract_keywords_value(result)
        assert 'Low' not in _extract_keywords_value(result)


# =============================================================================
# Tests for extract_doi
# =============================================================================

class TestExtractDoi:
    """Tests for extract_doi function."""

    def test_bare_doi(self):
        entry = '@article{test,\n  doi = {10.1007/s13347-021-00449-4}\n}'
        assert extract_doi(entry) == '10.1007/s13347-021-00449-4'

    def test_url_prefix_https(self):
        entry = '@article{test,\n  doi = {https://doi.org/10.1007/s13347}\n}'
        assert extract_doi(entry) == '10.1007/s13347'

    def test_url_prefix_dx(self):
        entry = '@article{test,\n  doi = {https://dx.doi.org/10.1007/s13347}\n}'
        assert extract_doi(entry) == '10.1007/s13347'

    def test_case_insensitive(self):
        entry = '@article{test,\n  doi = {10.1007/S13347-021-00449-4}\n}'
        assert extract_doi(entry) == '10.1007/s13347-021-00449-4'

    def test_no_doi_field(self):
        entry = '@article{test,\n  title = {No DOI here}\n}'
        assert extract_doi(entry) is None

    def test_whitespace_handling(self):
        entry = '@article{test,\n  doi = {  10.1007/s13347  }\n}'
        assert extract_doi(entry) == '10.1007/s13347'

    def test_doi_field_case_insensitive(self):
        entry = '@article{test,\n  DOI = {10.1007/s13347}\n}'
        assert extract_doi(entry) == '10.1007/s13347'

    def test_quote_delimited_doi(self):
        entry = '@article{simpsonmuller2016justwar,\n  doi = "10.1093/pq/pqv075"\n}'
        assert extract_doi(entry) == '10.1093/pq/pqv075'

    def test_brace_delimited_doi_still_works(self):
        entry = '@article{simpsonMuller2015justwar,\n  doi = {10.1093/pq/pqv075}\n}'
        assert extract_doi(entry) == '10.1093/pq/pqv075'

    def test_quote_delimited_doi_with_url_prefix(self):
        entry = '@article{test,\n  doi = "https://doi.org/10.x/y"\n}'
        assert extract_doi(entry) == '10.x/y'


# =============================================================================
# Tests for abstract handling
# =============================================================================

class TestHasAbstract:
    """Tests for has_abstract function."""

    def test_has_abstract_true(self):
        entry = '@article{test,\n  abstract = {This is a substantial abstract with enough content.}\n}'
        assert has_abstract(entry) is True

    def test_has_abstract_false(self):
        entry = '@article{test,\n  keywords = {High}\n}'
        assert has_abstract(entry) is False

    def test_has_abstract_empty(self):
        entry = '@article{test,\n  abstract = {}\n}'
        assert has_abstract(entry) is False

    def test_has_abstract_too_short(self):
        entry = '@article{test,\n  abstract = {Short.}\n}'
        assert has_abstract(entry) is False


class TestHasIncompleteFlag:
    """Tests for has_incomplete_flag function."""

    def test_has_incomplete_true(self):
        entry = '@article{test,\n  keywords = {topic, INCOMPLETE, no-abstract}\n}'
        assert has_incomplete_flag(entry) is True

    def test_has_incomplete_false(self):
        entry = '@article{test,\n  keywords = {topic, High}\n}'
        assert has_incomplete_flag(entry) is False

    def test_has_incomplete_flag_ignores_abstract(self):
        """INCOMPLETE in abstract text should NOT trigger the flag."""
        entry = '@article{test,\n  abstract = {This INCOMPLETE draft discusses moral agency.},\n  keywords = {topic, High}\n}'
        assert has_incomplete_flag(entry) is False


class TestRemoveIncompleteFlag:
    """Tests for remove_incomplete_flag function."""

    def test_removes_incomplete(self):
        entry = '@article{test,\n  keywords = {topic, INCOMPLETE, other}\n}'
        result = remove_incomplete_flag(entry)
        assert "INCOMPLETE" not in result
        assert "topic" in result
        assert "other" in result

    def test_removes_no_abstract(self):
        entry = '@article{test,\n  keywords = {topic, no-abstract, other}\n}'
        result = remove_incomplete_flag(entry)
        assert "no-abstract" not in result

    def test_cleans_up_commas(self):
        entry = '@article{test,\n  keywords = {INCOMPLETE, topic}\n}'
        result = remove_incomplete_flag(entry)
        assert ",," not in result
        assert "{," not in result

    def test_preserves_abstract_with_incomplete_text(self):
        """INCOMPLETE in abstract must not be touched when removing from keywords."""
        entry = '@article{test,\n  abstract = {This INCOMPLETE draft discusses moral agency.},\n  keywords = {topic, INCOMPLETE, no-abstract}\n}'
        result = remove_incomplete_flag(entry)
        assert "INCOMPLETE" not in _extract_keywords_value(result)
        assert "This INCOMPLETE draft discusses moral agency." in result


class TestMergeEntries:
    """Tests for merge_entries function."""

    def test_prefers_entry_with_abstract(self):
        entry_no_abstract = '@article{test,\n  title = {First},\n  keywords = {topic, High}\n}'
        entry_with_abstract = '@article{test,\n  title = {Second},\n  abstract = {This is a substantial abstract with good content.},\n  keywords = {topic, Low}\n}'
        merged, reason, winner = merge_entries(entry_no_abstract, entry_with_abstract)
        assert "Second" in merged
        assert "preferred entry with abstract" in reason
        assert winner == 2

    def test_keeps_entry_with_abstract(self):
        entry_with = '@article{test,\n  title = {First},\n  abstract = {This is a substantial abstract with good content.},\n  keywords = {topic, Medium}\n}'
        entry_without = '@article{test,\n  title = {Second},\n  keywords = {topic, High}\n}'
        merged, reason, winner = merge_entries(entry_with, entry_without)
        assert "First" in merged
        assert "kept entry with abstract" in reason
        assert winner == 1

    def test_upgrades_importance_when_preferring_abstract(self):
        entry_high = '@article{test,\n  title = {No Abstract},\n  keywords = {topic, High}\n}'
        entry_low_abstract = '@article{test,\n  title = {With Abstract},\n  abstract = {This is a substantial abstract with good content.},\n  keywords = {topic, Low}\n}'
        merged, reason, winner = merge_entries(entry_high, entry_low_abstract)
        assert "With Abstract" in merged
        assert "High" in merged
        assert "upgraded to High" in reason
        assert winner == 2

    def test_removes_incomplete_when_has_abstract(self):
        entry1 = '@article{test,\n  abstract = {This is a substantial abstract with good content.},\n  keywords = {topic, INCOMPLETE, no-abstract, High}\n}'
        entry2 = '@article{test,\n  keywords = {topic, Medium}\n}'
        merged, reason, winner = merge_entries(entry1, entry2)
        assert "INCOMPLETE" not in merged
        assert "removed INCOMPLETE flag" in reason
        assert winner == 1

    def test_merge_entries_preserves_title(self):
        """End-to-end: merging entries with 'Medium' in title must not corrupt it."""
        entry1 = '@article{test,\n  title = {Medium-sized Objects and Composition},\n  keywords = {mereology, Low}\n}'
        entry2 = '@article{test,\n  title = {Medium-sized Objects and Composition},\n  abstract = {This is a substantial abstract with good content.},\n  keywords = {mereology, Medium}\n}'
        merged, reason, winner = merge_entries(entry1, entry2)
        assert "Medium-sized Objects" in merged
        assert winner == 2  # has abstract


# =============================================================================
# Tests for deduplicate_bib
# =============================================================================

class TestDeduplicateBib:
    """Tests for deduplicate_bib function."""

    def test_no_duplicates(self, tmp_path, sample_entry_high):
        bib1 = tmp_path / "test1.bib"
        bib1.write_text(sample_entry_high)
        output = tmp_path / "output.bib"
        duplicates = deduplicate_bib([bib1], output)
        assert duplicates == []
        assert 'rawls1971theory' in output.read_text()

    def test_duplicate_removed(self, tmp_path):
        bib1 = tmp_path / "test1.bib"
        bib1.write_text('@article{same2020key,\n  title = {First Version},\n  keywords = {High}\n}')
        bib2 = tmp_path / "test2.bib"
        # One title: two titles under one key are two works (PL-77).
        bib2.write_text('@article{same2020key,\n  title = {First Version},\n  keywords = {Medium}\n}')
        output = tmp_path / "output.bib"
        duplicates = deduplicate_bib([bib1, bib2], output)
        assert 'same2020key' in duplicates
        content = output.read_text()
        assert content.count('same2020key') == 1
        assert 'First Version' in content

    def test_importance_upgrade(self, tmp_path):
        bib1 = tmp_path / "test1.bib"
        bib1.write_text('@article{test2020key,\n  title = {Test},\n  keywords = {topic, Medium}\n}')
        bib2 = tmp_path / "test2.bib"
        bib2.write_text('@article{test2020key,\n  title = {Test},\n  keywords = {topic, High}\n}')
        output = tmp_path / "output.bib"
        deduplicate_bib([bib1, bib2], output)
        content = output.read_text()
        assert 'High' in content
        assert 'Medium' not in content

    def test_importance_not_downgraded(self, tmp_path):
        bib1 = tmp_path / "test1.bib"
        bib1.write_text('@article{test2020key,\n  title = {Test},\n  keywords = {topic, High}\n}')
        bib2 = tmp_path / "test2.bib"
        bib2.write_text('@article{test2020key,\n  title = {Test},\n  keywords = {topic, Low}\n}')
        output = tmp_path / "output.bib"
        deduplicate_bib([bib1, bib2], output)
        content = output.read_text()
        assert 'High' in content
        assert 'Low' not in content

    def test_comments_preserved(self, tmp_path, sample_comment, sample_entry_high):
        bib1 = tmp_path / "test1.bib"
        bib1.write_text(sample_comment + "\n\n" + sample_entry_high)
        output = tmp_path / "output.bib"
        deduplicate_bib([bib1], output)
        content = output.read_text()
        assert 'DOMAIN: Test Domain' in content
        assert 'rawls1971theory' in content

    def test_utf8_preserved(self, tmp_path, sample_entry_utf8):
        bib1 = tmp_path / "test1.bib"
        bib1.write_text(sample_entry_utf8, encoding='utf-8')
        output = tmp_path / "output.bib"
        deduplicate_bib([bib1], output)
        content = output.read_text(encoding='utf-8')
        assert 'Müller' in content
        assert 'García' in content

    def test_empty_file_handled(self, tmp_path):
        bib1 = tmp_path / "empty.bib"
        bib1.write_text("")
        bib2 = tmp_path / "test.bib"
        bib2.write_text('@article{test,\n  title = {Test},\n  keywords = {High}\n}')
        output = tmp_path / "output.bib"
        duplicates = deduplicate_bib([bib1, bib2], output)
        assert duplicates == []

    def test_prefers_abstract_in_dedup(self, tmp_path):
        """Should prefer entry with abstract during deduplication."""
        bib1 = tmp_path / "test1.bib"
        bib1.write_text('@article{key,\n  title = {One Work},\n  note = {No Abstract},\n  keywords = {High}\n}')
        bib2 = tmp_path / "test2.bib"
        bib2.write_text('@article{key,\n  title = {One Work},\n  note = {Abstract Version},\n  abstract = {This is a substantial abstract with good content.},\n  keywords = {Medium}\n}')
        output = tmp_path / "output.bib"
        deduplicate_bib([bib1, bib2], output)
        content = output.read_text()
        assert "Abstract Version" in content
        assert "No Abstract" not in content
        assert "High" in content  # Should be upgraded

    def test_removes_incomplete_in_dedup(self, tmp_path):
        """Should remove INCOMPLETE flag when merging gives abstract."""
        bib1 = tmp_path / "test1.bib"
        bib1.write_text('@article{key,\n  title = {Complete},\n  keywords = {INCOMPLETE, no-abstract, Medium}\n}')
        bib2 = tmp_path / "test2.bib"
        bib2.write_text('@article{key,\n  title = {Complete},\n  abstract = {This is a substantial abstract with good content.},\n  keywords = {topic, High}\n}')
        output = tmp_path / "output.bib"
        deduplicate_bib([bib1, bib2], output)
        content = output.read_text()
        assert "Complete" in content
        assert "INCOMPLETE" not in content

    def test_preserves_abstract_source(self, tmp_path):
        """Should preserve abstract_source field."""
        bib1 = tmp_path / "test1.bib"
        bib1.write_text('@article{key,\n  title = {Entry},\n  abstract = {This is a substantial abstract with good content.},\n  abstract_source = {openalex},\n  keywords = {High}\n}')
        output = tmp_path / "output.bib"
        deduplicate_bib([bib1], output)
        content = output.read_text()
        assert "abstract_source = {openalex}" in content


# =============================================================================
# Tests for DOI-based deduplication
# =============================================================================

class TestDOIDeduplication:
    """Tests for DOI-based deduplication in deduplicate_bib."""

    def test_same_doi_different_keys(self, tmp_path):
        bib1 = tmp_path / "test1.bib"
        bib1.write_text('@article{geisslinger2021autonomous,\n  title = {Autonomous Driving Ethics},\n  doi = {10.1007/s13347-021-00449-4},\n  keywords = {ethics, High}\n}')
        bib2 = tmp_path / "test2.bib"
        bib2.write_text('@article{geisslinger2021trolley,\n  title = {Autonomous Driving Ethics},\n  doi = {10.1007/s13347-021-00449-4},\n  keywords = {regulation, High}\n}')
        output = tmp_path / "output.bib"
        duplicates = deduplicate_bib([bib1, bib2], output)
        content = output.read_text()
        assert content.count('10.1007/s13347-021-00449-4') == 1
        assert len([d for d in duplicates if 'geisslinger' in d]) == 1

    def test_doi_dedup_keeps_higher_importance(self, tmp_path):
        bib1 = tmp_path / "test1.bib"
        bib1.write_text('@article{paper2021a,\n  title = {Paper},\n  doi = {10.1234/test},\n  keywords = {topic, Medium}\n}')
        bib2 = tmp_path / "test2.bib"
        bib2.write_text('@article{paper2021b,\n  title = {Paper},\n  doi = {10.1234/test},\n  keywords = {topic, High}\n}')
        output = tmp_path / "output.bib"
        deduplicate_bib([bib1, bib2], output)
        content = output.read_text()
        assert 'paper2021b' in content
        assert 'paper2021a' not in content

    def test_doi_url_prefix_normalized(self, tmp_path):
        bib1 = tmp_path / "test1.bib"
        bib1.write_text('@article{alpha2021,\n  title = {Paper},\n  doi = {10.1234/test},\n  keywords = {High}\n}')
        bib2 = tmp_path / "test2.bib"
        bib2.write_text('@article{beta2021,\n  title = {Paper},\n  doi = {https://doi.org/10.1234/test},\n  keywords = {Medium}\n}')
        output = tmp_path / "output.bib"
        deduplicate_bib([bib1, bib2], output)
        content = output.read_text()
        assert content.count('10.1234/test') == 1

    def test_mixed_delimiter_same_doi_different_years(self, tmp_path):
        """Same DOI, different citekeys AND different years, one quote-delimited
        and one brace-delimited: must still collapse to a single entry."""
        bib1 = tmp_path / "test1.bib"
        bib1.write_text(
            '@article{simpsonmuller2016justwar,\n'
            '  title = {Just War and Guerrilla War},\n'
            '  year = {2016},\n'
            '  doi = "10.1093/pq/pqv075",\n'
            '  keywords = {war, Medium}\n'
            '}'
        )
        bib2 = tmp_path / "test2.bib"
        bib2.write_text(
            '@article{simpsonMuller2015justwar,\n'
            '  title = {Just War and Guerrilla War},\n'
            '  year = {2015},\n'
            '  doi = {10.1093/pq/pqv075},\n'
            '  keywords = {war, High}\n'
            '}'
        )
        output = tmp_path / "output.bib"
        duplicates = deduplicate_bib([bib1, bib2], output)
        content = output.read_text()
        assert content.count('10.1093/pq/pqv075') == 1
        assert len([d for d in duplicates
                    if 'simpsonmuller2016justwar' in d or 'simpsonMuller2015justwar' in d]) == 1

    def test_entries_without_doi_not_affected(self, tmp_path):
        bib1 = tmp_path / "test1.bib"
        bib1.write_text('@article{nodoi2021a,\n  title = {Paper A},\n  keywords = {High}\n}\n\n@article{nodoi2021b,\n  title = {Paper B},\n  keywords = {Medium}\n}')
        output = tmp_path / "output.bib"
        duplicates = deduplicate_bib([bib1], output)
        content = output.read_text()
        assert 'nodoi2021a' in content
        assert 'nodoi2021b' in content
        assert duplicates == []


# =============================================================================
# Tests for check_intra_entry_duplicates
# =============================================================================

class TestCheckIntraEntryDuplicates:
    """Tests for the intra-entry duplicate field warning check."""

    def test_clean_content(self):
        content = '@article{clean2020,\n  author = {Clean, Author},\n  title = {Clean Paper},\n  year = {2020}\n}'
        assert check_intra_entry_duplicates(content) == []

    def test_duplicate_note_detected(self):
        content = '@misc{test2023,\n  author = {Test, Author},\n  title = {Test},\n  year = {2023},\n  note = {arXiv:1234.5678},\n  note = {This paper argues something.}\n}'
        warnings = check_intra_entry_duplicates(content)
        assert len(warnings) == 1
        assert "note" in warnings[0]

    def test_comment_ignored(self):
        content = '@comment{\n  note = {a},\n  note = {b}\n}'
        assert check_intra_entry_duplicates(content) == []

    def test_deduplicate_bib_calls_check(self, tmp_path, capsys):
        bib1 = tmp_path / "test1.bib"
        bib1.write_text('@misc{dup2023,\n  author = {Dup, Author},\n  title = {Dup},\n  year = {2023},\n  note = {arXiv:1234.5678},\n  note = {Annotation.}\n}')
        output = tmp_path / "output.bib"
        deduplicate_bib([bib1], output)
        captured = capsys.readouterr()
        assert "WARN" in captured.out
        assert "note" in captured.out


# =============================================================================
# Tests for CLI (main function)
# =============================================================================

class TestCLI:
    """Tests for command-line interface."""

    def test_missing_args(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT_DIR / "dedupe_bib.py")],
            capture_output=True, text=True,
        )
        assert result.returncode == 1
        assert "Usage:" in result.stdout

    def test_file_not_found(self, tmp_path):
        output = tmp_path / "output.bib"
        nonexistent = tmp_path / "nonexistent.bib"
        result = subprocess.run(
            [sys.executable, str(SCRIPT_DIR / "dedupe_bib.py"),
             str(output), str(nonexistent)],
            capture_output=True, text=True,
        )
        assert result.returncode == 1
        assert "not found" in result.stdout

    def test_success(self, tmp_path):
        bib1 = tmp_path / "test1.bib"
        bib1.write_text('@article{test2020,\n  title = {Test},\n  keywords = {High}\n}')
        output = tmp_path / "output.bib"
        result = subprocess.run(
            [sys.executable, str(SCRIPT_DIR / "dedupe_bib.py"),
             str(output), str(bib1)],
            capture_output=True, text=True,
        )
        assert result.returncode == 0
        assert output.exists()

    def test_no_evidence_report_warns_on_stderr(self, tmp_path):
        bib1 = tmp_path / "test1.bib"
        bib1.write_text('@article{test2020,\n  title = {Test},\n  keywords = {High}\n}')
        output = tmp_path / "output.bib"
        result = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), str(output), str(bib1)],
            capture_output=True, text=True,
        )
        assert result.returncode == 0
        assert "no --evidence-report" in result.stderr

    def test_reports_duplicates(self, tmp_path):
        bib1 = tmp_path / "test1.bib"
        bib1.write_text("@article{dup,\n  keywords = {High}\n}")
        bib2 = tmp_path / "test2.bib"
        bib2.write_text("@article{dup,\n  keywords = {Medium}\n}")
        output = tmp_path / "output.bib"
        result = subprocess.run(
            [sys.executable, str(SCRIPT_DIR / "dedupe_bib.py"),
             str(output), str(bib1), str(bib2)],
            capture_output=True, text=True,
        )
        assert result.returncode == 0
        assert "1 duplicate" in result.stdout or "[DEDUPE]" in result.stdout


# =============================================================================
# Tests for _SUBSTANTIVE_FIELDS (context fields; sync with generate_bibliography)
# =============================================================================

class TestSubstantiveFieldsIncludeContext:
    def test_context_fields_present(self):
        from dedupe_bib import _SUBSTANTIVE_FIELDS
        assert "sep_context" in _SUBSTANTIVE_FIELDS
        assert "iep_context" in _SUBSTANTIVE_FIELDS

    def test_generate_bibliography_copy_in_sync(self):
        import dedupe_bib
        import generate_bibliography
        assert set(dedupe_bib._SUBSTANTIVE_FIELDS) == set(generate_bibliography._SUBSTANTIVE_FIELDS)


# =============================================================================
# Tests for attestation-aware re-stamp (--evidence-report)
# =============================================================================

class TestEvidenceRestamp:
    """CLI-level: two input bibs with title-pass duplicates + a report file,
    run with --evidence-report, assert on the merged file's tier token."""

    def _run_cli(self, tmp_path, bib_a, bib_b, atts_a, atts_b, version=2):
        tmp_path.mkdir(parents=True, exist_ok=True)   # allows a subdir per run
        (tmp_path / "a.bib").write_text(bib_a, encoding="utf-8")
        (tmp_path / "b.bib").write_text(bib_b, encoding="utf-8")
        report = tmp_path / "evidence_report.json"
        report.write_text(json.dumps(
            {"schema_version": version,   # 2 = current, corroboration-gated
             "attestations": {"a.bib": atts_a, "b.bib": atts_b}}), encoding="utf-8")
        out = tmp_path / "merged.bib"
        r = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), str(out),
             str(tmp_path / "a.bib"), str(tmp_path / "b.bib"),
             "--evidence-report", str(report)],
            capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return out.read_text(encoding="utf-8")

    NO_ATT = {"abstract_attested": False, "abstract_source": None,
              "abstract_sha256": None, "context_written": False,
              "context_field": None, "context_sha256": None,
              "api_matched": False, "verified_identifier": None,
              "verified_identifier_value": None, "breaker_tripped": False}

    def test_a_web_entry_keeps_its_tier_through_the_restamp(self, tmp_path):
        """REGRESSION: the re-stamp rebuilds every attestation from the report,
        so a flag it does not know about is silently dropped. web_gate_passed
        was exactly that at first -- every EVIDENCE-WEB entry re-stamped
        EVIDENCE-NONE here, which makes a source the writer already cited
        uncitable after Build: dedupe. The barrier's own tests miss it, because the
        barrier is green in isolation."""
        web = ('@misc{omohundro2008basic,\n  author = {Omohundro, Steve},\n'
               '  title = {The Basic AI Drives},\n  year = {2008},\n'
               '  url = {https://a.example/x},\n'
               '  keywords = {ai, High, EVIDENCE-WEB}\n}\n')
        att = {**self.NO_ATT, "web_gate_passed": True,
               "web_url": "https://a.example/x"}
        out = self._run_cli(tmp_path, web, "", {"omohundro2008basic": att}, {})
        assert "EVIDENCE-WEB" in out
        assert "EVIDENCE-NONE" not in out

    def test_a_web_attestation_does_not_authorize_a_different_url(self, tmp_path):
        """The value binding. A bare boolean carried across a merge must not
        vouch for a URL the gate never saw -- same rule the abstract and
        context hashes enforce."""
        web = ('@misc{omohundro2008basic,\n  author = {Omohundro, Steve},\n'
               '  title = {The Basic AI Drives},\n  year = {2008},\n'
               '  url = {https://elsewhere.example/other},\n'
               '  keywords = {ai, High, EVIDENCE-WEB}\n}\n')
        att = {**self.NO_ATT, "web_gate_passed": True,
               "web_url": "https://a.example/x"}
        out = self._run_cli(tmp_path, web, "", {"omohundro2008basic": att}, {})
        assert "EVIDENCE-NONE" in out
        assert "EVIDENCE-WEB" not in out

    def test_a_re_stamp_never_grants_evidence_web_to_an_excluded_host(self, tmp_path):
        """Third EVIDENCE-WEB grant site: a Build-only re-run against a
        PRE-exclusion evidence_report.json can carry web_gate_passed True with
        a matching web_url for a host that is EXCLUDED under the current
        code (e.g. plato.stanford.edu). URL equality alone must not be
        enough to re-stamp EVIDENCE-WEB for it."""
        web = ('@misc{sep_agency,\n  author = {Schlosser, Markus},\n'
               '  title = {Agency},\n  year = {2019},\n'
               '  url = {https://plato.stanford.edu/entries/agency},\n'
               '  keywords = {phil, High, EVIDENCE-WEB}\n}\n')
        att = {**self.NO_ATT, "web_gate_passed": True,
               "web_url": "https://plato.stanford.edu/entries/agency"}
        out = self._run_cli(tmp_path, web, "", {"sep_agency": att}, {})
        assert "EVIDENCE-WEB" not in out
        assert "EVIDENCE-NONE" in out

    def _run_cli_with_captures(self, tmp_path, bib_a, bib_b, atts_a, atts_b,
                               captures):
        """Like _run_cli, but with the supported pipeline's layout: the report
        under intermediate_files/json/ and captures under
        intermediate_files/web_captures/ -- restamp derives the review dir
        from the report path."""
        rd = tmp_path / "review"
        ijson = rd / "intermediate_files" / "json"
        ijson.mkdir(parents=True)
        cdir = rd / "intermediate_files" / "web_captures"
        cdir.mkdir(parents=True)
        for citekey, cap in captures.items():
            (cdir / f"{citekey}.json").write_text(json.dumps(cap),
                                                  encoding="utf-8")
        (tmp_path / "a.bib").write_text(bib_a, encoding="utf-8")
        (tmp_path / "b.bib").write_text(bib_b, encoding="utf-8")
        report = ijson / "evidence_report.json"
        report.write_text(json.dumps(
            {"schema_version": 2,      # current vintage: corroboration-gated
             "attestations": {"a.bib": atts_a, "b.bib": atts_b}}),
            encoding="utf-8")
        out = tmp_path / "merged.bib"
        r = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), str(out),
             str(tmp_path / "a.bib"), str(tmp_path / "b.bib"),
             "--evidence-report", str(report)],
            capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return out.read_text(encoding="utf-8")

    _CAPTURE = {
        "url": "https://a.example/x", "final_url": "https://a.example/x",
        "http_status": 200, "provenance": "script",
        "retrieved_at": "2026-08-14T14:02:00+00:00",
        "title": "The Basic AI Drives",
        "text": "word " * 100
                + "acquire steel manipulators and energy resources for itself",
    }

    def test_a_merge_cannot_pair_one_entrys_attestation_with_anothers_spans(self, tmp_path):
        """The URL-only re-bind hole: a merge that keeps contributor A's
        gate-passed attestation and contributor B's web_span (same normalized
        URL -- the population dedupe exists for) used to ship EVIDENCE-WEB
        with spans never containment-checked against any capture. The restamp
        must re-run the capture check over the MERGED fields."""
        # A (Medium) carries the gate-passed attestation; B (High) wins the
        # merge on importance and keeps its OWN never-checked web_span. The
        # survivor pairs B's span with A's attestation blob.
        a = ('@misc{weba,\n  author = {Omohundro, Steve},\n'
             '  title = {The Basic AI Drives},\n  year = {2008},\n'
             '  url = {https://a.example/x},\n'
             '  web_span = {acquire steel manipulators and energy resources for itself},\n'
             '  keywords = {ai, Medium, EVIDENCE-WEB}\n}\n')
        b = ('@misc{webb,\n  author = {Omohundro, Steve},\n'
             '  title = {The Basic AI Drives},\n  year = {2008},\n'
             '  url = {https://a.example/x},\n'
             '  note = {CORE ARGUMENT: drives.},\n'
             '  web_span = {a fabricated quotation the captured page never contained at all},\n'
             '  keywords = {ai, High, EVIDENCE-WEB}\n}\n')
        att = {**self.NO_ATT, "web_gate_passed": True,
               "web_url": "https://a.example/x"}
        out = self._run_cli_with_captures(
            tmp_path, a, b, {"weba": att}, {}, {"weba": self._CAPTURE})
        # Self-check of the construction: the fabricated span must actually
        # have survived the merge, or this test exercises nothing.
        assert "a fabricated quotation" in out
        assert "EVIDENCE-WEB" not in out
        assert "EVIDENCE-NONE" in out

    _WEB_A = ('@misc{weba,\n  author = {Omohundro, Steve},\n'
              '  title = {The Basic AI Drives},\n  year = {2008},\n'
              '  url = {https://a.example/x},\n'
              '  web_span = {acquire steel manipulators and energy resources for itself},\n'
              '  keywords = {ai, High, EVIDENCE-WEB}\n}\n')
    _WEB_ATT_URL = "https://a.example/x"

    def test_the_restamp_runs_the_full_capture_check_not_span_containment_alone(self, tmp_path):
        """Anti-narrowing pins: a weakened
        re-check that only tested span containment would pass the merge test
        above. These three captures each contain the span but fail a
        DIFFERENT check_capture rule -- title anchor, length floor, HTTP
        status -- so a span-only implementation keeps EVIDENCE-WEB on all
        three and fails here."""
        att = {**self.NO_ATT, "web_gate_passed": True,
               "web_url": self._WEB_ATT_URL}
        span = "acquire steel manipulators and energy resources for itself"
        bad_captures = [
            dict(self._CAPTURE, title="Unrelated Login Portal Homepage"),
            dict(self._CAPTURE, text=span),  # below the length floor
            dict(self._CAPTURE, http_status=403),
        ]
        for i, cap in enumerate(bad_captures):
            out = self._run_cli_with_captures(
                tmp_path / f"case{i}",
                self._WEB_A, "", {"weba": att}, {}, {"weba": cap})
            assert "EVIDENCE-WEB" not in out, cap
            assert "EVIDENCE-NONE" in out, cap

    def test_a_capture_that_redirected_onto_an_excluded_host_cannot_restamp_web(self, tmp_path):
        """Parity with the barrier's capture-redirect check: the bib URL and
        blob web_url are allowed, but the capture's final_url betrays a
        redirect onto SEP -- a redirector must not smuggle excluded-host
        content past the restamp any more than past the barrier."""
        a = ('@misc{weba,\n  author = {Omohundro, Steve},\n'
             '  title = {The Basic AI Drives},\n  year = {2008},\n'
             '  url = {https://a.example/x},\n'
             '  web_span = {acquire steel manipulators and energy resources for itself},\n'
             '  keywords = {ai, High, EVIDENCE-WEB}\n}\n')
        att = {**self.NO_ATT, "web_gate_passed": True,
               "web_url": "https://a.example/x"}
        cap = dict(self._CAPTURE,
                   final_url="https://plato.stanford.edu/entries/agency/")
        out = self._run_cli_with_captures(
            tmp_path, a, "", {"weba": att}, {}, {"weba": cap})
        assert "EVIDENCE-WEB" not in out
        assert "EVIDENCE-NONE" in out

    def test_a_merged_entry_whose_spans_match_the_capture_keeps_web(self, tmp_path):
        """Positive control for the capture re-check: when the merged spans
        really occur in the attesting contributor's capture, the re-stamp must
        not demote -- an over-eager implementation that demotes whenever a
        merge happened would fail here."""
        a = ('@misc{weba,\n  author = {Omohundro, Steve},\n'
             '  title = {The Basic AI Drives},\n  year = {2008},\n'
             '  url = {https://a.example/x},\n'
             '  web_span = {acquire steel manipulators and energy resources for itself},\n'
             '  keywords = {ai, High, EVIDENCE-WEB}\n}\n')
        b = ('@misc{webb,\n  author = {Omohundro, Steve},\n'
             '  title = {The Basic AI Drives},\n  year = {2008},\n'
             '  url = {https://a.example/x},\n'
             '  howpublished = {Self-archived manuscript},\n'
             '  note = {CORE ARGUMENT: drives.},\n'
             '  keywords = {ai, Medium, EVIDENCE-WEB}\n}\n')
        att = {**self.NO_ATT, "web_gate_passed": True,
               "web_url": "https://a.example/x"}
        out = self._run_cli_with_captures(
            tmp_path, a, b, {"weba": att}, {}, {"weba": self._CAPTURE})
        assert "acquire steel manipulators" in out  # A won; its span survives
        assert "EVIDENCE-WEB" in out
        assert "EVIDENCE-NONE" not in out

    def test_context_survives_merge_and_tier_via_loser_attestation(self, tmp_path):
        # A's key carries sep_context + a value-bound context attestation;
        # B's duplicate (different key, same title/year/author) wins on
        # abstract. Union pulls sep_context across; the re-stamp re-verifies
        # A's context hash against the merged value -> CONTEXT... but only if
        # B's unattested abstract does not win ABSTRACT (it must not).
        import stamp_evidence
        ctx_value = "Cited in 'tk' entry: \"Normal science.\""
        a = ('@book{kuhn1962structure,\n  author = {Kuhn, Thomas S.},\n'
             '  title = {The Structure of Scientific Revolutions},\n'
             '  year = {1962},\n'
             '  sep_context = {' + ctx_value + '},\n'
             '  keywords = {ps, High, EVIDENCE-CONTEXT}\n}')
        b = ('@book{kuhn1962,\n  author = {Kuhn, Thomas S.},\n'
             '  title = {The Structure of Scientific Revolutions},\n'
             '  year = {1962},\n  abstract = {A researcher-written abstract.},\n'
             '  abstract_source = {s2},\n'
             '  keywords = {ps, High, EVIDENCE-NONE}\n}')
        att_a = dict(self.NO_ATT, context_written=True,
                     context_field="sep_context",
                     context_sha256=stamp_evidence.abstract_hash(ctx_value))
        merged = self._run_cli(tmp_path, a, b,
                               {"kuhn1962structure": att_a},
                               {"kuhn1962": dict(self.NO_ATT)})
        assert "sep_context" in merged
        assert "EVIDENCE-CONTEXT" in merged
        assert "EVIDENCE-ABSTRACT" not in merged  # forged abstract not laundered
        assert "EVIDENCE-NONE" not in merged

    def test_abstract_laundering_blocked(self, tmp_path):
        # A had a genuinely attested abstract (hash of A's text); B's
        # fabricated abstract wins the merge. A's attestation must NOT
        # authorize B's text: hashes differ -> not ABSTRACT.
        import stamp_evidence
        a = ('@article{smith2020,\n  author = {Smith, Sam},\n'
             '  title = {A Real Study},\n  year = {2020},\n'
             '  keywords = {EVIDENCE-ABSTRACT}\n}')
        b = ('@article{smith2020dup,\n  author = {Smith, Sam},\n'
             '  title = {A Real Study},\n  year = {2020},\n'
             '  abstract = {FABRICATED CLAIMS.},\n  abstract_source = {s2},\n'
             '  keywords = {EVIDENCE-NONE}\n}')
        att_a = dict(self.NO_ATT, abstract_attested=True, abstract_source="s2",
                     abstract_sha256=stamp_evidence.abstract_hash("The genuine abstract text."))
        merged = self._run_cli(tmp_path, a, b, {"smith2020": att_a},
                               {"smith2020dup": dict(self.NO_ATT)})
        assert "EVIDENCE-ABSTRACT" not in merged

    def test_an_uncorroborated_abstract_is_not_re_granted_here(self, tmp_path):
        """The barrier's corroboration gate (Task 7) must survive Build: dedupe.
        Ledger equality no longer attests anything -- so a re-stamp that
        RECOMPUTES the abstract attestation from the blob's source+hash,
        instead of conjoining the barrier's own boolean, hands
        EVIDENCE-ABSTRACT straight back to the entries the gate refused, in
        the delivered bibliography. The hash here MATCHES the entry's own
        abstract exactly (the forgery shape): only abstract_attested=False
        distinguishes it."""
        import stamp_evidence
        forged = "FABRICATED FINDINGS, with a matching ledger hash."
        a = ('@article{forge2020,\n  author = {Doe, Jane},\n'
             '  title = {A Forged Study},\n  year = {2020},\n'
             '  abstract = {' + forged + '},\n  abstract_source = {s2},\n'
             '  keywords = {EVIDENCE-NONE}\n}')
        att_a = dict(self.NO_ATT, abstract_attested=False, abstract_source="s2",
                     abstract_sha256=stamp_evidence.abstract_hash(forged))
        merged = self._run_cli(tmp_path, a, "", {"forge2020": att_a}, {})
        assert "EVIDENCE-ABSTRACT" not in merged
        assert "EVIDENCE-NONE" in merged

    def test_an_attested_contributor_still_carries_abstract_across_a_merge(self, tmp_path):
        """The honest cross-contributor case the conjunct must not break:
        the same paper in two domains, same abstract text, one domain's
        corroboration transport-failed and the other's corroborated. The
        merged entry keeps EVIDENCE-ABSTRACT on the attested contributor's
        blob (restamp_merged takes the max over contributors)."""
        import stamp_evidence
        text = "A genuine abstract, corroborated in one domain of two."
        entry = ('  author = {Smith, Sam},\n  title = {A Real Study},\n'
                 '  year = {2020},\n  abstract = {' + text + '},\n'
                 '  abstract_source = {s2},\n')
        a = '@article{smith2020,\n' + entry + '  keywords = {EVIDENCE-NONE}\n}'
        b = '@article{smith2020dup,\n' + entry + '  keywords = {EVIDENCE-ABSTRACT}\n}'
        sha = stamp_evidence.abstract_hash(text)
        att_a = dict(self.NO_ATT, abstract_attested=False,   # transport_failed
                     abstract_source="s2", abstract_sha256=sha)
        att_b = dict(self.NO_ATT, abstract_attested=True,    # corroborated
                     abstract_source="s2", abstract_sha256=sha)
        merged = self._run_cli(tmp_path, a, b, {"smith2020": att_a},
                               {"smith2020dup": att_b})
        assert "EVIDENCE-ABSTRACT" in merged
        assert "EVIDENCE-NONE" not in merged

    def test_a_pre_item15_report_cannot_re_grant_the_abstract_tier(self, tmp_path):
        """Report VINTAGE. In a schema_version-1 report `abstract_attested`
        means only "the enrichment ledger matched" -- the very thing the
        barrier's corroboration gate stopped accepting. A Build-only
        re-run against such a report must not resurrect the tier, exactly as
        a pre-exclusion `web_gate_passed` blob cannot resurrect
        EVIDENCE-WEB. Same fixture as the version-2 test below, one integer
        apart."""
        import stamp_evidence
        text = "An abstract attested the old way, by ledger equality alone."
        a = ('@article{smith2020,\n  author = {Smith, Sam},\n'
             '  title = {A Real Study},\n  year = {2020},\n'
             '  abstract = {' + text + '},\n  abstract_source = {s2},\n'
             '  keywords = {EVIDENCE-ABSTRACT}\n}')
        att = dict(self.NO_ATT, abstract_attested=True, abstract_source="s2",
                   abstract_sha256=stamp_evidence.abstract_hash(text))
        old = self._run_cli(tmp_path / "v1", a, "", {"smith2020": att}, {},
                            version=1)
        assert "EVIDENCE-ABSTRACT" not in old
        assert "EVIDENCE-NONE" in old
        new = self._run_cli(tmp_path / "v2", a, "", {"smith2020": att}, {},
                            version=2)
        assert "EVIDENCE-ABSTRACT" in new

    def test_a_string_abstract_attested_flag_cannot_re_grant_the_tier(self, tmp_path):
        """The flag is read `is True`, not `bool(...)`: the STRING "false" is
        truthy, so a report serializing the flag as text used to re-grant the
        tier it denies. Everything else in the fixture is valid -- v2 vintage,
        real source, real hash -- so only the flag's reading decides."""
        import stamp_evidence
        text = "An abstract whose report carries a string flag, not a boolean."
        a = ('@article{smith2020,\n  author = {Smith, Sam},\n'
             '  title = {A Real Study},\n  year = {2020},\n'
             '  abstract = {' + text + '},\n  abstract_source = {s2},\n'
             '  keywords = {EVIDENCE-ABSTRACT}\n}')
        junk = dict(self.NO_ATT, abstract_attested="false",
                    abstract_source="s2",
                    abstract_sha256=stamp_evidence.abstract_hash(text))
        out = self._run_cli(tmp_path / "str", a, "", {"smith2020": junk}, {})
        assert "EVIDENCE-ABSTRACT" not in out
        assert "EVIDENCE-NONE" in out
        real = dict(junk, abstract_attested=True)
        out2 = self._run_cli(tmp_path / "bool", a, "", {"smith2020": real}, {})
        assert "EVIDENCE-ABSTRACT" in out2

    def test_an_unparseable_report_version_fails_closed(self, tmp_path):
        """A string "2" is not a version, and neither is a bool or a float:
        the check is `isinstance(version, int) and version >= 2`, so all
        demote (`True >= 2` is False; a float is not an int)."""
        import stamp_evidence
        text = "An abstract whose report carries a junk schema_version."
        a = ('@article{smith2020,\n  author = {Smith, Sam},\n'
             '  title = {A Real Study},\n  year = {2020},\n'
             '  abstract = {' + text + '},\n  abstract_source = {s2},\n'
             '  keywords = {EVIDENCE-ABSTRACT}\n}')
        att = dict(self.NO_ATT, abstract_attested=True, abstract_source="s2",
                   abstract_sha256=stamp_evidence.abstract_hash(text))
        for bad in ("2", True, None, 2.0):
            merged = self._run_cli(tmp_path / f"v-{bad}", a, "",
                                   {"smith2020": att}, {}, version=bad)
            assert "EVIDENCE-ABSTRACT" not in merged, bad

    def test_context_laundering_blocked(self, tmp_path):
        # Same-field context laundering: the survivor (B, wins on abstract)
        # carries a FABRICATED sep_context; the loser's (A's) attestation
        # binds sep_context to a DIFFERENT genuine value. A's context_written
        # boolean must NOT authorize B's value: hash mismatch -> not CONTEXT
        # (and B's unattested abstract -> not ABSTRACT) -> NONE.
        import stamp_evidence
        genuine = "Cited in 'real' entry."
        a = ('@book{ctx2018,\n  author = {Ctx, Cal},\n'
             '  title = {A Context Study},\n  year = {2018},\n'
             '  sep_context = {' + genuine + '},\n'
             '  keywords = {High, EVIDENCE-CONTEXT}\n}')
        b = ('@book{ctx2018dup,\n  author = {Ctx, Cal},\n'
             '  title = {A Context Study},\n  year = {2018},\n'
             '  abstract = {An abstract long enough to win the merge.},\n'
             '  sep_context = {FABRICATED CONTEXT CLAIM.},\n'
             '  keywords = {High, EVIDENCE-NONE}\n}')
        att_a = dict(self.NO_ATT, context_written=True,
                     context_field="sep_context",
                     context_sha256=stamp_evidence.abstract_hash(genuine))
        merged = self._run_cli(tmp_path, a, b, {"ctx2018": att_a},
                               {"ctx2018dup": dict(self.NO_ATT)})
        assert "FABRICATED CONTEXT CLAIM" in merged  # B's value won the merge
        assert "EVIDENCE-CONTEXT" not in merged  # A's boolean not laundered
        assert "EVIDENCE-ABSTRACT" not in merged  # B's abstract unattested
        assert "EVIDENCE-NONE" in merged

    def test_resurrected_identifier_on_no_match_entry_stays_none(self, tmp_path):
        # Dedup-resurrection path: loser's doi is unioned into the
        # survivor, but neither key was api-matched -> still NONE.
        a = ('@article{phantom2001data,\n  author = {Phantom, Pia},\n'
             '  title = {A Phantom Data Study},\n  year = {2001},\n'
             '  keywords = {EVIDENCE-NONE}\n}')
        b = ('@article{phantom2001dup,\n  author = {Phantom, Pia},\n'
             '  title = {A Phantom Data Study},\n  year = {2001},\n'
             '  doi = {10.9999/fabricated},\n  keywords = {EVIDENCE-NONE}\n}')
        merged = self._run_cli(tmp_path, a, b,
                               {"phantom2001data": dict(self.NO_ATT)},
                               {"phantom2001dup": dict(self.NO_ATT)})
        assert "EVIDENCE-NONE" in merged
        assert "EVIDENCE-EXISTENCE" not in merged

    def test_merge_takes_highest_tier_across_contributing_keys(self, tmp_path):
        # survivor key unattested; loser key api-matched with verified doi
        # VALUE equal to the merged entry's doi -> EXISTENCE via loser's
        # value-bound attestation
        a = ('@article{real2020,\n  author = {Real, Rae},\n'
             '  title = {A Genuine Empirical Study},\n  year = {2020},\n'
             '  keywords = {EVIDENCE-NONE}\n}')
        b = ('@article{real2020dup,\n  author = {Real, Rae},\n'
             '  title = {A Genuine Empirical Study},\n  year = {2020},\n'
             '  doi = {10.1000/real},\n  keywords = {EVIDENCE-EXISTENCE}\n}')
        att_b = dict(self.NO_ATT, api_matched=True, verified_identifier="doi",
                     verified_identifier_value="10.1000/real")
        merged = self._run_cli(tmp_path, a, b, {"real2020": dict(self.NO_ATT)},
                               {"real2020dup": att_b})
        assert "EVIDENCE-EXISTENCE" in merged

    def test_doi_laundering_blocked(self, tmp_path):
        # loser's attestation verified DOI X; the merged entry ends up with a
        # DIFFERENT doi Y (from the survivor) -> value binding demotes.
        a = ('@article{swap2020,\n  author = {Swap, Sue},\n'
             '  title = {A Study of Swaps},\n  year = {2020},\n'
             '  doi = {10.9999/other},\n  keywords = {EVIDENCE-NONE}\n}')
        b = ('@article{swap2020dup,\n  author = {Swap, Sue},\n'
             '  title = {A Study of Swaps},\n  year = {2020},\n'
             '  keywords = {EVIDENCE-NONE}\n}')
        att_b = dict(self.NO_ATT, api_matched=True, verified_identifier="doi",
                     verified_identifier_value="10.1000/verified")
        merged = self._run_cli(tmp_path, a, b, {"swap2020": dict(self.NO_ATT)},
                               {"swap2020dup": att_b})
        assert "EVIDENCE-EXISTENCE" not in merged

    def test_transitive_merge_chain_carries_attestation(self, tmp_path):
        # chain across two passes: x2 DOI-merges with x1, then x3 title-merges
        # in, contributing sep_context + its value-bound context attestation.
        # The survivor must still reach CONTEXT (transitive merged_from).
        import stamp_evidence
        ctx_value = "Cited in 'chain' entry: \"Described here.\""
        a = ('@article{x1,\n  author = {Chain, Cara},\n'
             '  title = {A Chained Study},\n  year = {2019},\n'
             '  doi = {10.1000/chain},\n  keywords = {EVIDENCE-NONE}\n}')
        b = ('@article{x2,\n  author = {Chain, Cara},\n'
             '  title = {A Chained Study},\n  year = {2019},\n'
             '  doi = {10.1000/chain},\n  keywords = {EVIDENCE-NONE}\n}\n\n'
             '@article{x3,\n  author = {Chain, Cara},\n'
             '  title = {A Chained Study},\n  year = {2019},\n'
             '  sep_context = {' + ctx_value + '},\n'
             '  keywords = {EVIDENCE-CONTEXT}\n}')
        att_x3 = dict(self.NO_ATT, context_written=True,
                      context_field="sep_context",
                      context_sha256=stamp_evidence.abstract_hash(ctx_value))
        merged = self._run_cli(tmp_path, a, b, {"x1": dict(self.NO_ATT)},
                               {"x2": dict(self.NO_ATT), "x3": att_x3})
        assert merged.count("@article") == 1
        assert "EVIDENCE-CONTEXT" in merged


class TestRestampMergedUnreadableReport:
    """Finding 2: an unreadable/corrupt --evidence-report must not silently
    demote every entry to EVIDENCE-NONE -- restamp_merged's except branch
    must warn on stderr so the operator notices."""

    def test_corrupt_report_warns_on_stderr(self, tmp_path):
        bib = tmp_path / "a.bib"
        bib.write_text(
            '@article{smith2020,\n  author = {Smith, Sam},\n'
            '  title = {A Study},\n  year = {2020},\n'
            '  keywords = {EVIDENCE-NONE}\n}', encoding="utf-8")
        report = tmp_path / "evidence_report.json"
        report.write_text("{ not valid json", encoding="utf-8")
        out = tmp_path / "merged.bib"
        r = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), str(out), str(bib),
             "--evidence-report", str(report)],
            capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        assert "warning: evidence report unreadable" in r.stderr
        assert str(report) in r.stderr


# =============================================================================
# Identity keys come from the one owner (hooks/bib_identity.py)
# =============================================================================

class TestDiacriticInsensitiveTitleDedup:
    """dedupe_bib was the only copy applying no Unicode normalization, so
    accented/unaccented pairs survived dedup in 5/32 delivered reviews."""

    def _entry(self, key: str, author: str) -> str:
        return (
            f"@article{{{key},\n"
            f"  author = {{{author}}},\n"
            "  title = {Moral Status and the Mind},\n"
            "  year = {2020},\n"
            "  journal = {J Phil},\n"
            "}"
        )

    def test_accented_and_unaccented_first_author_are_one_work(self):
        from dedupe_bib import dedupe_by_title_key
        seen = {
            "milliere2020": self._entry("milliere2020", "Millière, Raphaël"),
            "milliere2020a": self._entry("milliere2020a", "Milliere, Raphael"),
        }
        removed = dedupe_by_title_key(seen)
        assert len(seen) == 1, f"expected one survivor, got {sorted(seen)}"
        assert len(removed) == 1

    def test_normalize_title_is_the_shared_owner(self):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).parent.parent / "hooks"))
        import bib_identity
        import dedupe_bib
        assert dedupe_bib._normalize_title is bib_identity.title_key

    def test_non_latin_title_still_yields_a_key(self):
        import dedupe_bib
        entry = (
            "@article{pap2021,\n"
            "  author = {Παπαδόπουλος, Γ.},\n"
            "  title = {Η ηθική της τεχνολογίας},\n"
            "  year = {2021},\n"
            "}"
        )
        assert dedupe_bib._fallback_key(entry) is not None


class TestExtractDoiUsesSharedNormalization:
    """Sixth site: extract_doi carried its own prefix list,
    missing `doi:` and bare `doi.org/`, so those entries keyed differently
    here than in metadata_cleaner / generate_bibliography / stamp_evidence."""

    def test_doi_colon_prefix_is_stripped(self):
        from dedupe_bib import extract_doi
        entry = "@article{a,\n  doi = {doi:10.1000/x},\n}"
        assert extract_doi(entry) == "10.1000/x"

    def test_bare_doi_org_prefix_is_stripped(self):
        from dedupe_bib import extract_doi
        entry = "@article{a,\n  doi = {doi.org/10.1000/x},\n}"
        assert extract_doi(entry) == "10.1000/x"

    def test_url_prefixes_and_case_still_normalize(self):
        from dedupe_bib import extract_doi
        assert extract_doi("@article{a,\n  doi = {https://dx.doi.org/10.1000/X},\n}") == "10.1000/x"

    def test_missing_doi_field_still_returns_none(self):
        from dedupe_bib import extract_doi
        assert extract_doi("@article{a,\n  title = {No DOI Here},\n}") is None

    def test_normalize_doi_is_the_shared_owner(self):
        # extract_doi delegates through the module global, so a future
        # shadowing redefinition would silently restore the sixth-site drift.
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).parent.parent / "hooks"))
        import bib_identity
        import dedupe_bib
        assert dedupe_bib.normalize_doi is bib_identity.normalize_doi


QUOTED_ENTRY = '''@article{q,
    author = "B, A",
    title = "T",
    year = "2020",
    abstract = "A perfectly substantial abstract of adequate length.",
    keywords = "High, INCOMPLETE, no-abstract, METADATA\\_CLEANED: pages"
}'''


class TestExtractorsReadThroughTheSharedScanner:
    """dedupe_bib carried its own `_field_value_re` -- one nesting level,
    braced or quoted -- for keywords, abstract and year_suffix, plus a
    `doi = [{"]...` regex. All read through bib_fields now: nested to any
    depth, bare values, and never fooled by field-shaped text inside another
    value."""

    NESTED = ('@article{n,\n'
              '  author = {Mendon{\\c{c}}a, R.},\n'
              '  abstract = {A perfectly substantial abstract with {\\\'{e}}lan and length.},\n'
              '  keywords = {on {K}alon, {\\\'{e}}thics, Medium, INCOMPLETE},\n'
              '  year_suffix = {b}, year = {2020},\n'
              '  note = {see doi = {10.9999/fake} in the abstract}\n'
              '}')

    def test_keywords_value_nested_two_deep(self):
        from dedupe_bib import _extract_keywords_value, parse_importance
        assert "Medium" in _extract_keywords_value(self.NESTED)
        assert parse_importance(self.NESTED) == "Medium"

    def test_has_abstract_nested_two_deep(self):
        from dedupe_bib import has_abstract
        assert has_abstract(self.NESTED) is True

    def test_year_suffix_compact(self):
        from dedupe_bib import _extract_year_suffix_value
        assert _extract_year_suffix_value(self.NESTED) == "b"

    def test_upgrade_importance_keeps_nested_tokens(self):
        from dedupe_bib import upgrade_importance, _extract_keywords_value
        out = upgrade_importance(self.NESTED, "High")
        assert _extract_keywords_value(out) == "on {K}alon, {\\\'{e}}thics, High, INCOMPLETE"
        assert out.count("keywords") == 1

    def test_rewrite_preserves_quoted_delimiter(self):
        from dedupe_bib import upgrade_importance
        entry = '@article{q,\n  keywords = "Low, x",\n  year = {2020}\n}'
        assert 'keywords = "High, x"' in upgrade_importance(entry, "High")

    def test_extract_doi_ignores_doi_shaped_text_inside_a_value(self):
        from dedupe_bib import extract_doi
        assert extract_doi(self.NESTED) is None
        entry = self.NESTED.replace("year = {2020},", "year = {2020}, doi = {10.1000/Real},")
        assert extract_doi(entry) == "10.1000/real"

    def test_rewrite_replaces_a_concatenated_value_whole(self):
        # Pinned, not endorsed: `"Low" # {extra}` is one value of two pieces;
        # the rewrite renders the transformed JOINED value as one braced
        # literal, so the concatenation (and the macro form) does not
        # survive. The old regex rewrote only the first piece and left
        # ` # {extra}` dangling. The engine never writes concatenated or
        # bare keywords.
        from dedupe_bib import upgrade_importance
        entry = '@article{q,\n  keywords = "Low" # {, extra},\n  year = {2020}\n}'
        out = upgrade_importance(entry, "High")
        assert 'keywords = "High, extra"' in out
        assert "#" not in out

    def test_truncation_before_the_abstract_hands_the_merge_to_the_other_copy(self):
        # Pins the scanner's fail-lenient contract at the merge: nothing after
        # an unclosed brace is read, so an abstract behind one does not count
        # and the intact copy wins. A future "resync after an unbalanced
        # brace" change must fail here by name, not alter merge winners
        # silently.
        from dedupe_bib import has_abstract, merge_entries
        truncated = UNCLEANED_COPY.replace(
            "booktitle = {International Conference on Learning Representations},",
            "booktitle = {International {Conference on Learning Representations,")
        assert has_abstract(truncated) is False
        _merged, _reason, winner = merge_entries(CLEANED_COPY, truncated)
        assert winner == 1

    def test_no_private_field_regex_left(self):
        import dedupe_bib
        src = Path(dedupe_bib.__file__).read_text(encoding="utf-8")
        assert "_field_value_re" not in src
        assert r"[^{}]*\}" not in src


class TestQuotedFormExtractors:
    """pybtex Writer emits quoted fields; the extractors must read them
    (prerequisite - cleaned bibs are quoted-form)."""

    def test_extract_keywords_value_quoted(self):
        from dedupe_bib import _extract_keywords_value
        assert "High" in _extract_keywords_value(QUOTED_ENTRY)

    def test_parse_importance_quoted(self):
        from dedupe_bib import parse_importance
        assert parse_importance(QUOTED_ENTRY) == "High"

    def test_has_abstract_quoted(self):
        from dedupe_bib import has_abstract
        assert has_abstract(QUOTED_ENTRY) is True

    def test_has_incomplete_flag_quoted(self):
        from dedupe_bib import has_incomplete_flag
        assert has_incomplete_flag(QUOTED_ENTRY) is True

    def test_remove_incomplete_flag_quoted(self):
        from dedupe_bib import remove_incomplete_flag, has_incomplete_flag
        out = remove_incomplete_flag(QUOTED_ENTRY)
        assert not has_incomplete_flag(out)
        assert "no-abstract" not in out
        # the rest of the keywords value survives
        assert "High" in out and "METADATA" in out

    def test_upgrade_importance_quoted(self):
        from dedupe_bib import upgrade_importance, parse_importance
        low = QUOTED_ENTRY.replace("High", "Low")
        assert parse_importance(upgrade_importance(low, "High")) == "High"

    def test_braced_form_still_works(self):
        from dedupe_bib import parse_importance, has_abstract
        braced = ('@article{b, author = {A B}, title = {T}, year = {2020},\n'
                  '  abstract = {A perfectly substantial abstract of adequate '
                  'length.},\n  keywords = {Medium}}')
        assert parse_importance(braced) == "Medium"
        assert has_abstract(braced) is True


CLEANED_COPY = '''@inproceedings{iclr_d3,
    author = "Doe, Jane",
    title = "Impossible Publication",
    year = "2024",
    keywords = "Medium, METADATA\\_CLEANED: booktitle"
}'''

UNCLEANED_COPY = '''@inproceedings{iclr_d1,
    author = {Doe, Jane},
    title = {Impossible Publication},
    year = {2024},
    booktitle = {International Conference on Learning Representations},
    abstract = {A substantial abstract that makes this copy win the merge.},
    keywords = {Medium}
}'''


class TestCleanerVerdictPropagation:
    """A field one domain's evidence flagged unverifiable must not
    ship via an unchecked duplicate."""

    def test_uncleaned_winner_loses_flagged_field(self):
        # The uncleaned copy wins (it has the abstract) - but booktitle,
        # flagged by the cleaned loser, must be stripped from the merge.
        from dedupe_bib import merge_entries
        merged, _reason, winner = merge_entries(CLEANED_COPY, UNCLEANED_COPY)
        assert winner == 2
        assert "International Conference" not in merged
        assert "abstract" in merged.lower()  # winner's own fields survive

    def test_merged_marker_records_propagated_removal(self):
        from dedupe_bib import merge_entries, _extract_keywords_value
        from metadata_cleaner import marker_removed_fields
        merged, _r, _w = merge_entries(CLEANED_COPY, UNCLEANED_COPY)
        assert "booktitle" in marker_removed_fields(
            _extract_keywords_value(merged))

    def test_union_never_reinserts_flagged_field(self):
        # Cleaned copy WINS (give it the abstract); union from the uncleaned
        # loser must not re-insert booktitle.
        from dedupe_bib import merge_entries, _union_substantive_fields_text
        cleaned_with_abs = CLEANED_COPY.replace(
            '"Medium, METADATA\\_CLEANED: booktitle"',
            '"Medium, METADATA\\_CLEANED: booktitle",\n'
            '    abstract = "A substantial abstract that makes this copy win."')
        merged, _r, winner = merge_entries(UNCLEANED_COPY.replace(
            "    abstract = {A substantial abstract that makes this copy "
            "win the merge.},\n", ""), cleaned_with_abs)
        assert winner == 2
        out = _union_substantive_fields_text(merged, UNCLEANED_COPY)
        assert "International Conference" not in out

    def test_unflagged_fields_still_union(self):
        from dedupe_bib import _union_substantive_fields_text
        winner = CLEANED_COPY  # lacks doi; marker flags only booktitle
        loser = UNCLEANED_COPY.replace(
            "booktitle = {International Conference on Learning Representations},",
            "doi = {10.1000/xyz},")
        out = _union_substantive_fields_text(winner, loser)
        assert "10.1000/xyz" in out

    def test_no_marker_no_behavior_change(self):
        from dedupe_bib import merge_entries
        plain1 = UNCLEANED_COPY
        plain2 = UNCLEANED_COPY.replace("iclr_d1", "iclr_d2")
        merged, _r, _w = merge_entries(plain1, plain2)
        assert "International Conference" in merged

    def test_end_to_end_through_deduplicate_bib(self, tmp_path):
        # Same-key merge across two files: the shipped bib must not carry
        # the flagged booktitle.
        from dedupe_bib import deduplicate_bib
        f1 = tmp_path / "d1.bib"
        f2 = tmp_path / "d3.bib"
        f1.write_text(UNCLEANED_COPY.replace("iclr_d1", "shared"),
                      encoding="utf-8")
        f2.write_text(CLEANED_COPY.replace("iclr_d3", "shared"),
                      encoding="utf-8")
        out = tmp_path / "merged.bib"
        deduplicate_bib([f1, f2], out)
        text = out.read_text(encoding="utf-8")
        assert "International Conference" not in text

    def test_doi_pass_with_flagged_loser(self, tmp_path):
        # Pass 2 (shared DOI, different keys): strip must fire there too
        # (coverage note).
        from dedupe_bib import deduplicate_bib
        f1 = tmp_path / "d1.bib"
        f2 = tmp_path / "d3.bib"
        f1.write_text(UNCLEANED_COPY.replace(
            "year = {2024},", "year = {2024},\n    doi = {10.1000/same},"),
            encoding="utf-8")
        f2.write_text(CLEANED_COPY.replace(
            'year = "2024",', 'year = "2024",\n    doi = "10.1000/same",'),
            encoding="utf-8")
        out = tmp_path / "merged.bib"
        deduplicate_bib([f1, f2], out)
        assert "International Conference" not in out.read_text(encoding="utf-8")

    def test_two_hop_transitive_verdict(self):
        # A (cleaned) loses to B; the folded marker on the merged entry must
        # then strip C's copy of the field in a SECOND merge - the scenario
        # that justifies marker folding.
        from dedupe_bib import merge_entries
        merged_ab, _r, _w = merge_entries(CLEANED_COPY, UNCLEANED_COPY)
        third = UNCLEANED_COPY.replace("iclr_d1", "iclr_d6")
        merged_abc, _r2, winner = merge_entries(third, merged_ab)
        assert "International Conference" not in merged_abc

    def test_unparseable_entry_ships_loudly_with_honest_marker(self, capsys):
        # Strip failure (unbalanced brace): field ships with a stderr
        # warning, and the marker/reason must NOT claim removal (review 5a).
        # With the surgical scanner (review findings 1/2 fix) this fixture's
        # unmatched inner brace deterministically fails the depth scan every
        # run - the branch below is always taken now, not merely possible.
        from dedupe_bib import merge_entries, _extract_keywords_value
        from metadata_cleaner import marker_removed_fields
        broken = UNCLEANED_COPY.replace(
            "booktitle = {International Conference on Learning Representations},",
            "booktitle = {International {Conference on Learning Representations},")
        merged, reason, _w = merge_entries(CLEANED_COPY, broken)
        err = capsys.readouterr().err
        if "International" in merged:  # strip genuinely failed
            assert "UNVETTED" in err
            assert "dropped cleaner-flagged" not in reason
            assert "booktitle" not in marker_removed_fields(
                _extract_keywords_value(merged)) or \
                "booktitle" in marker_removed_fields(
                    _extract_keywords_value(CLEANED_COPY))

    def test_truncated_value_ships_loudly_with_honest_marker(self, capsys):
        # Winner's OWN booktitle value has an unclosed brace (malformed/
        # truncated entry) while the loser independently flags booktitle via
        # its cleaner marker. The scanner's depth count never returns to 0,
        # so the strip must fail honestly rather than let a regex-miss
        # masquerade as a successful removal - and the
        # failed scan must not have eaten neighboring fields.
        #
        # The truncated field sits AFTER the abstract here. bib_fields reads
        # nothing past a value that opens and never closes (nothing after it
        # is structurally trustworthy), so a truncation BEFORE the abstract
        # would hide the abstract from has_abstract and hand the merge to the
        # other copy -- a different, legitimate outcome, but not the one this
        # test is about.
        from dedupe_bib import merge_entries, _extract_keywords_value
        from metadata_cleaner import marker_removed_fields
        truncated = UNCLEANED_COPY.replace(
            "    booktitle = {International Conference on Learning Representations},\n"
            "    abstract = {A substantial abstract that makes this copy win the merge.},",
            "    abstract = {A substantial abstract that makes this copy win the merge.},\n"
            "    booktitle = {International {Conference on Learning Representations,")
        merged, reason, winner = merge_entries(CLEANED_COPY, truncated)
        assert winner == 2  # truncated copy still wins (it has the abstract)
        err = capsys.readouterr().err
        assert "UNVETTED" in err
        assert "dropped cleaner-flagged booktitle" not in reason
        assert "booktitle" not in marker_removed_fields(
            _extract_keywords_value(merged))
        # neighboring fields survive untouched - the scan did not swallow them
        assert "abstract = {A substantial abstract" in merged
        assert "Medium" in merged

    def test_two_hop_field_absent_on_winner_still_folds_and_blocks(self):
        # The winner need not even HAVE the flagged field for the fold to
        # happen: _remove_fields_text treats "absent" as a no-op, not a
        # failure, so `applied` still includes it. That is load-bearing for
        # two-hop transitivity - a LATER merge against a third copy that DOES
        # carry the field must still be blocked by the folded marker.
        from dedupe_bib import (
            merge_entries, _union_substantive_fields_text,
            _extract_keywords_value)
        from metadata_cleaner import marker_removed_fields
        winner_no_booktitle = UNCLEANED_COPY.replace(
            "    booktitle = {International Conference on Learning "
            "Representations},\n", "")
        merged, _r, winner = merge_entries(CLEANED_COPY, winner_no_booktitle)
        assert winner == 2
        assert "booktitle" in marker_removed_fields(
            _extract_keywords_value(merged))
        third_with_booktitle = UNCLEANED_COPY.replace("iclr_d1", "iclr_d9")
        out = _union_substantive_fields_text(merged, third_with_booktitle)
        assert "International Conference" not in out

    def test_surgical_strip_preserves_corporate_author_and_custom_fields(self):
        # Surgical scanner removal (no pybtex round-trip) must not
        # reinterpret or rewrite any field outside the one being removed -
        # The old pybtex round-trip re-emitted a
        # single-braced corporate author as a person name
        # (author = {National Research Council} -> author = "Council,
        # National Research").
        from dedupe_bib import _remove_fields_text
        entry = ('@techreport{nrc, author = {National Research Council},\n'
                 '  title = {R}, year = {2020}, pages = {1--3},\n'
                 '  sep_context = {S}, iep_context = {I},\n'
                 '  abstract_source = {crossref}, note = {N}}')
        out, failed = _remove_fields_text(entry, {"pages"})
        assert failed == set()
        # byte-identical single-braced corporate author - no reinterpretation
        assert "author = {National Research Council}" in out
        assert "pages" not in out.lower().replace("abstract_source", "")
        for f in ("sep_context", "iep_context", "abstract_source", "note"):
            assert f in out
        # every other field's own delimiter form is untouched by the removal
        assert "title = {R}" in out
        assert "year = {2020}" in out
        assert "sep_context = {S}" in out

    def test_a_value_containing_field_shaped_text_is_one_field_and_goes_whole(self):
        # `pages = {1--10,\n  journal = {Mind}},` -- a human may read a stray
        # brace and two fields; the text IS one balanced `pages` value that
        # contains "journal = {Mind}". pybtex reads it that way (no journal
        # field), generate_bibliography renders it that way, and so does the
        # structural remover: removing pages removes the whole value. The
        # old textual guard reverted this as "over-greedy" because ITS scan
        # could not tell the difference. Balanced braces are authoritative
        # here as everywhere else in the pipeline; a heuristic that guessed
        # at a "meant" reading was too narrow (a same-line swallow escaped
        # it) and too broad (wrapped prose tripped it) at once.
        # Measured 2026-09-03 over 8,894 delivered entries: 185
        # intermediate-file abstracts carry a swallowed
        # `abstract_source = {...}` line inside their braces (a historical
        # splice defect); pybtex and this remover agree it is abstract text.
        from dedupe_bib import _remove_fields_text
        from pybtex.database import parse_string
        for entry in (
            '@article{x,\n  author = {A},\n  title = {T},\n  year = {2020},\n'
            '  pages = {1--10,\n  journal = {Mind}},\n  volume = {5},\n'
            '  keywords = {Medium}\n}',
            '@article{x,\n  author = {A},\n  title = {T},\n  year = {2020},\n'
            '  pages = {1--10 journal = {Mind}},\n  volume = {5},\n'
            '  keywords = {Medium}\n}',
        ):
            before = next(iter(parse_string(entry, "bibtex").entries.values()))
            assert "journal" not in before.fields          # pybtex agrees: one field
            out, failed = _remove_fields_text(entry, {"pages"})
            assert failed == set()
            assert "pages" not in out and "Mind" not in out
            assert "volume = {5}" in out and "keywords = {Medium}" in out
            parse_string(out, "bibtex")

    def test_a_value_that_swallowed_the_entry_closer_is_refused(self):
        # The one shape where "balanced braces are authoritative" would
        # produce UNPARSEABLE output: the value's closing brace IS the
        # entry's closing brace, so removing it would leave `@article{x,`.
        from dedupe_bib import _remove_fields_text
        entry = "@article{x,\n  year = {2020},\n  pages = {1,\n}"
        out, failed = _remove_fields_text(entry, {"pages"})
        assert failed == {"pages"}
        assert out.strip() == entry.strip()

    def test_multiline_values_are_removed_whatever_their_prose_looks_like(self):
        # Wrapped prose, a line beginning `x = y`, a wrapped URL continuing
        # `&b=2`, a line beginning `note = {Important}`: all one value.
        from dedupe_bib import _remove_fields_text
        for entry, field in (
            ("@article{x,\n  pages = {1--10 and\n    more pages = later},\n"
             "  year = {2020}\n}", "pages"),
            ("@article{x,\n  abstract = {We show that\n  x = y holds.},\n"
             "  year = {2020}\n}", "abstract"),
            ("@article{x,\n  abstract = {We argue that\n    note = {Important}\n"
             "    is decisive.},\n  year = {2020}\n}", "abstract"),
            ("@misc{x,\n  url = {https://x.org/?a=1\n&b=2},\n"
             "  year = {2020}\n}", "url"),
        ):
            out, failed = _remove_fields_text(entry, {field})
            assert failed == set(), entry
            assert out == "@article{x,\n  year = {2020}\n}".replace(
                "@article", entry[:entry.index("{")]), entry

    def test_trusted_match_plus_same_name_in_the_untrusted_tail_fails_whole(self):
        # A `pages` before an unclosed value AND a `pages` string after it.
        # Removing the trusted one and reporting success would let the
        # marker say "pages removed" while a pages assignment still sits in
        # the tail. Transactional: fail, touch nothing.
        from dedupe_bib import _remove_fields_text
        entry = ("@article{x,\n  pages = {1--10},\n  note = {unterminated\n"
                 "  pages = {20--30},\n")
        out, failed = _remove_fields_text(entry, {"pages"})
        assert failed == {"pages"}
        assert out == entry.strip()

    def test_assignment_with_no_value_is_present_and_fails(self):
        # `pages = ,` is an assignment the scanner skips (no value to read).
        # It is still text that says pages; reporting it absent would let the
        # marker claim a removal that left the text standing.
        from dedupe_bib import _remove_fields_text
        entry = "@article{x,\n  pages = ,\n  title = {T}\n}"
        out, failed = _remove_fields_text(entry, {"pages"})
        assert failed == {"pages"}
        assert out == entry.strip()

    def test_tail_check_handles_a_name_the_word_boundary_would_miss(self):
        from dedupe_bib import _remove_fields_text
        entry = "@article{x,\n  title = {T},\n  -pages = {unterminated\n"
        _out, failed = _remove_fields_text(entry, {"-pages"})
        assert failed == {"-pages"}

    def test_remover_fails_when_a_different_unclosed_field_hides_the_target(self):
        # The target is fine in itself but sits past an unrelated value that
        # never closes: nothing there is trustworthy, so it is reported
        # failed (ships UNVETTED) rather than guessed at or called absent.
        from dedupe_bib import _remove_fields_text
        entry = "@article{x,\n  year = {2020},\n  note = {open\n  pages = {1--10},\n"
        out, failed = _remove_fields_text(entry, {"pages"})
        assert failed == {"pages"}
        assert out == entry.strip()

    def test_remover_handles_crlf(self):
        from dedupe_bib import _remove_fields_text
        entry = "@article{x,\r\n  author = {A},\r\n  pages = {1},\r\n  year = {2020}\r\n}"
        out, failed = _remove_fields_text(entry, {"pages"})
        assert failed == set()
        assert out == "@article{x,\r\n  author = {A},\r\n  year = {2020}\r\n}"

    def test_remover_takes_a_concatenated_value_whole(self):
        from dedupe_bib import _remove_fields_text
        entry = '@article{x,\n  pages = "1" # {--} # "10",\n  year = {2020}\n}'
        out, failed = _remove_fields_text(entry, {"pages"})
        assert failed == set()
        assert out == "@article{x,\n  year = {2020}\n}"

    def test_remover_bounds_a_quoted_value_with_a_protected_quote(self):
        # The old quoted branch was find('"'): it stopped at the `"` inside
        # `{"Q"}` and left `Q"} result",` behind as garbage.
        from dedupe_bib import _remove_fields_text
        entry = ('@article{x,\n  author = {A},\n'
                 '  pages = "The {"Q"} result",\n  year = {2020}\n}')
        out, failed = _remove_fields_text(entry, {"pages"})
        assert failed == set()
        assert out == '@article{x,\n  author = {A},\n  year = {2020}\n}'

    def test_remover_takes_a_bare_value(self):
        from dedupe_bib import _remove_fields_text
        entry = "@article{x,\n  author = {A},\n  pages = 12,\n  year = {2020}\n}"
        out, failed = _remove_fields_text(entry, {"pages"})
        assert failed == set()
        assert out == "@article{x,\n  author = {A},\n  year = {2020}\n}"

    def test_remover_only_fake_mention_is_absent_not_failed(self):
        # No real `pages` field, only prose that looks like one: nothing to
        # remove, and (as for any absent field) not a failure.
        from dedupe_bib import _remove_fields_text
        entry = "@article{x,\n  abstract = {We discuss pages = 12, and more.},\n  year = {2020}\n}"
        out, failed = _remove_fields_text(entry, {"pages"})
        assert failed == set()
        assert out == entry

    def test_remover_fails_when_the_field_itself_is_truncated(self):
        # A field whose value opens and never closes cannot be bounded; the
        # remover must say so rather than guess, and leave the text alone.
        from dedupe_bib import _remove_fields_text
        entry = "@article{x,\n  author = {A},\n  pages = {1--10,\n  year = {2020}\n"
        out, failed = _remove_fields_text(entry, {"pages"})
        assert failed == {"pages"}
        assert out == entry.strip()

    def test_c1_fake_match_before_real_field_removes_only_the_real_one(self, capsys):
        # C1: a field-name-shaped substring inside ANOTHER field's value
        # (here, "pages = 12" inside the abstract) sits EARLIER in the entry
        # text than the real `pages` field. A textual scan could not tell
        # the two apart, so the remover used to refuse (report FAILED, ship
        # the flagged field, leave the text untouched). Located structurally
        # now (bib_fields): text inside a value is not a field, the real
        # `pages` goes, the abstract stays byte-identical, and the marker
        # records the removal honestly.
        from dedupe_bib import merge_entries, _extract_keywords_value
        from metadata_cleaner import marker_removed_fields
        loser = CLEANED_COPY.replace("booktitle", "pages")
        winner = UNCLEANED_COPY.replace(
            "booktitle = {International Conference on Learning Representations},\n"
            "    abstract = {A substantial abstract that makes this copy win the merge.},",
            "abstract = {We discuss pages = 12, and more.},\n"
            "    pages = {1--10},")
        merged, reason, w = merge_entries(loser, winner)
        assert w == 2
        assert "UNVETTED" not in capsys.readouterr().err
        assert "dropped cleaner-flagged pages" in reason
        assert "pages" in marker_removed_fields(_extract_keywords_value(merged))
        assert "We discuss pages = 12, and more." in merged  # abstract intact
        assert "pages = {1--10}" not in merged               # real field gone
        from pybtex.database import parse_string
        parse_string(merged, "bibtex")

    def test_c1_no_comma_variant_leaves_the_abstract_alone(self, capsys):
        # C1, "no-comma" flavor: the fake `pages = 12` mention runs straight
        # into the abstract's closing brace. The old bare-value scan, once
        # it grabbed the fake, ran past that brace to the next comma. A
        # structural locator never sees the fake at all.
        from dedupe_bib import merge_entries, _extract_keywords_value
        from metadata_cleaner import marker_removed_fields
        loser = CLEANED_COPY.replace("booktitle", "pages")
        winner = UNCLEANED_COPY.replace(
            "booktitle = {International Conference on Learning Representations},\n"
            "    abstract = {A substantial abstract that makes this copy win the merge.},",
            "abstract = {We discuss pages = 12 without comment},\n"
            "    pages = {1--10},")
        merged, reason, w = merge_entries(loser, winner)
        assert w == 2
        assert "UNVETTED" not in capsys.readouterr().err
        assert "dropped cleaner-flagged pages" in reason
        assert "pages" in marker_removed_fields(_extract_keywords_value(merged))
        assert "abstract = {We discuss pages = 12 without comment}" in merged
        assert "pages = {1--10}" not in merged

    def test_c1_real_field_first_fake_later_removes_the_real_one(self, capsys):
        # C1 with the REAL pages field FIRST and the fake mention in the
        # abstract AFTER it. The old policy reported FAILED here because a
        # `pages =` string was still findable after the removal -- a
        # conservative trade-off adopted when the scan was textual and could
        # not tell an assignment from prose. Unpinned 2026-09-03: the
        # structural locator can, so refusing shipped a flagged field for no
        # protective reason.
        from dedupe_bib import merge_entries, _extract_keywords_value
        from metadata_cleaner import marker_removed_fields
        loser = CLEANED_COPY.replace("booktitle", "pages")
        winner = UNCLEANED_COPY.replace(
            "booktitle = {International Conference on Learning Representations},\n"
            "    abstract = {A substantial abstract that makes this copy win the merge.},",
            "pages = {1--10},\n"
            "    abstract = {We discuss pages = 12, and more.},")
        merged, reason, w = merge_entries(loser, winner)
        assert w == 2
        assert "UNVETTED" not in capsys.readouterr().err
        assert "dropped cleaner-flagged pages" in reason
        assert "pages" in marker_removed_fields(_extract_keywords_value(merged))
        assert "pages = {1--10}" not in merged
        assert "We discuss pages = 12, and more." in merged

    def test_fold_removals_idempotent(self):
        from dedupe_bib import _fold_removals_into_marker
        once = _fold_removals_into_marker(UNCLEANED_COPY, {"booktitle"})
        twice = _fold_removals_into_marker(once, {"booktitle"})
        assert once == twice

    def test_restamp_integration_on_flagged_merge(self, tmp_path):
        # Round-tripped (quoted-form, folded-marker) entries must still flow
        # through restamp_merged without error and carry a tier token
        # (review 5c).
        import json
        from dedupe_bib import deduplicate_bib
        f1 = tmp_path / "d1.bib"
        f2 = tmp_path / "d3.bib"
        f1.write_text(UNCLEANED_COPY.replace("iclr_d1", "shared"),
                      encoding="utf-8")
        f2.write_text(CLEANED_COPY.replace("iclr_d3", "shared"),
                      encoding="utf-8")
        report = tmp_path / "evidence_report.json"
        report.write_text(json.dumps({"attestations": {}}), encoding="utf-8")
        out = tmp_path / "merged.bib"
        deduplicate_bib([f1, f2], out, evidence_report=report)
        text = out.read_text(encoding="utf-8")
        assert "International Conference" not in text
        assert "EVIDENCE-" in text  # tier token stamped, no crash


class TestVenueStatusField:
    """venue_status must be known to the field scanner, but must
    be unioned apart from the journal identity it was computed against."""

    def test_venue_status_is_not_substantive(self):
        # A derived venue verdict must never be unioned independently of the
        # journal identity it was computed against: _union_substantive_fields
        # copies any listed field the winner lacks, with no coupling between
        # fields, so a winner with a different journal could inherit the
        # loser's verdict.
        from dedupe_bib import _SUBSTANTIVE_FIELDS
        import generate_bibliography
        assert "venue_status" not in _SUBSTANTIVE_FIELDS
        assert "venue_status" not in generate_bibliography._SUBSTANTIVE_FIELDS

    def test_flagged_winner_keeps_its_field_and_flagged_loser_does_not_donate(self, tmp_path):
        """Real duplicates -- same DOI, different keys -- so this exercises
        real winner selection through deduplicate_bib's DOI-based pass, not
        just field co-existence. It does NOT exercise the loser-field
        union: that pass never calls _union_substantive_fields_text (only
        dedupe_by_title_key's title-key pass does), so the merged output
        here is simply the winner's own text -- the loser's venue_status
        was never going to travel regardless of what _SUBSTANTIVE_FIELDS
        contains."""
        winner = """@article{smith2020rich,
  author = {Smith, Anna},
  title = {Data and Things},
  journal = {Synthese},
  doi = {10.1000/xyz123},
  year = {2020},
  abstract = {A real abstract, which is what makes this copy the winner.},
  keywords = {data, High}
}"""
        loser = """@article{smith2020thin,
  author = {Smith, Anna},
  title = {Data and Things},
  journal = {Advanced International Journal for Research},
  venue_status = {low-visibility},
  doi = {10.1000/xyz123},
  year = {2020},
  keywords = {data, Medium}
}"""
        a = tmp_path / "literature-domain-1.bib"
        b = tmp_path / "literature-domain-2.bib"
        a.write_text(winner, encoding="utf-8")
        b.write_text(loser, encoding="utf-8")
        out = tmp_path / "literature-all.bib"
        r = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), str(out), str(a), str(b)],
            capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        merged = out.read_text(encoding="utf-8")
        from pybtex.database import parse_string
        entries = parse_string(merged, "bibtex").entries
        assert len(entries) == 1                      # they really did merge
        surviving = list(entries.values())[0]
        # The loser's verdict must NOT travel to a winner whose journal is a
        # different venue entirely.
        assert "venue_status" not in surviving.fields
        assert surviving.fields.get("journal") == "Synthese"
        assert "A real abstract" in surviving.fields.get("abstract", "")

    def test_entry_with_venue_status_survives_dedup(self, tmp_path):
        """Contract pin, not a merge test: these two entries share no DOI
        and no title-key, so no merge happens at all -- both survive as
        separate entries. Confirms only that a bare venue_status field
        tolerates parsing/splitting/writing across the whole
        deduplicate_bib pipeline when nothing merges it; it does not reach
        merge_entries or _remove_fields_text."""
        flagged = """@article{okoro2021ai,
  author = {Okoro, Ada},
  title = {Agency and Machines},
  journal = {Advanced International Journal for Research},
  venue_status = {low-visibility},
  doi = {10.1000/aim1},
  year = {2021},
  keywords = {agency, High}
}"""
        other = """@article{smith2020data,
  author = {Smith, Anna},
  title = {Data and Things},
  journal = {Synthese},
  doi = {10.1000/xyz123},
  year = {2020},
  keywords = {data, Medium}
}"""
        a = tmp_path / "literature-domain-1.bib"
        b = tmp_path / "literature-domain-2.bib"
        a.write_text(flagged, encoding="utf-8")
        b.write_text(other, encoding="utf-8")
        out = tmp_path / "literature-all.bib"
        r = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), str(out), str(a), str(b)],
            capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        merged = out.read_text(encoding="utf-8")
        assert "venue_status = {low-visibility}" in merged
        for expected in ("Agency and Machines", "10.1000/aim1",
                         "Advanced International Journal for Research",
                         "Data and Things"):
            assert expected in merged
        from pybtex.database import parse_string
        assert len(parse_string(merged, "bibtex").entries) == 2

    def test_flagged_field_strip_leaves_venue_status_and_neighbors_intact(self):
        """merge_entries strips a loser's METADATA_CLEANED-flagged field from
        a winner that also carries venue_status, right next to the field
        being stripped. Reuses the CLEANED_COPY (loser, flags booktitle) /
        UNCLEANED_COPY (winner, has the field and the abstract) fixtures. The
        neighbours -- venue_status and the abstract -- must survive the strip
        byte for byte.
        """
        from dedupe_bib import merge_entries
        winner_with_venue = UNCLEANED_COPY.replace(
            "booktitle = {International Conference on Learning Representations},",
            "booktitle = {International Conference on Learning Representations},\n"
            "    venue_status = {low-visibility},")
        merged, _reason, winner = merge_entries(CLEANED_COPY, winner_with_venue)
        assert winner == 2
        assert "International Conference" not in merged  # flagged field stripped
        assert "venue_status = {low-visibility}" in merged  # neighbor untouched
        assert "abstract" in merged.lower()  # another neighbor untouched


class TestYearSuffixField:
    """Unlike venue_status, whose job is already done
    once the writers have read the domain bibs, losing year_suffix in a
    merge breaks a rendered References that prose already cites by letter
    (e.g. "2010a") - so this field needs a REAL merge policy, not
    venue_status's "drop it, nothing depends on it" treatment."""

    def test_year_suffix_is_not_substantive(self):
        from dedupe_bib import _SUBSTANTIVE_FIELDS
        assert "year_suffix" not in _SUBSTANTIVE_FIELDS

    _WINNER = """@article{smith2020rich,
  author = {Smith, Anna},
  title = {Data and Things},
  journal = {Synthese},
  doi = {10.1000/xyz123},
  year = {2020},
  abstract = {A real abstract, which is what makes this copy the winner.},
  keywords = {data, High}
}"""

    _LOSER = """@article{smith2020thin,
  author = {Smith, Anna},
  title = {Data and Things},
  doi = {10.1000/xyz123},
  year = {2020},
  keywords = {data, Medium}
}"""

    def _run_dedupe(self, tmp_path, winner_text, loser_text, evidence_report=False):
        """Real duplicates (same DOI, different citation keys) through
        deduplicate_bib's DOI-based pass, mirroring
        TestVenueStatusField.test_flagged_winner_keeps_its_field_and_
        flagged_loser_does_not_donate."""
        a = tmp_path / "literature-domain-1.bib"
        b = tmp_path / "literature-domain-2.bib"
        a.write_text(winner_text, encoding="utf-8")
        b.write_text(loser_text, encoding="utf-8")
        out = tmp_path / "literature-all.bib"
        args = [sys.executable, str(SCRIPT_PATH), str(out), str(a), str(b)]
        if evidence_report:
            report = tmp_path / "evidence_report.json"
            report.write_text(json.dumps({"attestations": {}}), encoding="utf-8")
            args += ["--evidence-report", str(report)]
        r = subprocess.run(args, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return r, out.read_text(encoding="utf-8")

    def _sole_entry(self, merged_text):
        from pybtex.database import parse_string
        entries = parse_string(merged_text, "bibtex").entries
        assert len(entries) == 1  # they really did merge
        return list(entries.values())[0]

    def test_unanimous_suffix_survives_merge(self, tmp_path):
        # Regression pin only: this case CANNOT be made to fail with the
        # policy reverted, because "winner and loser agree" is a genuine
        # no-op - the winner's own field already survives in `base`. The
        # discrimination for the no-op branches lives in
        # test_lettered_winner_keeps_its_letter_against_a_bare_loser below.
        winner = self._WINNER.replace(
            "keywords = {data, High}",
            "year_suffix = {a},\n  keywords = {data, High}")
        loser = self._LOSER.replace(
            "keywords = {data, Medium}",
            "year_suffix = {a},\n  keywords = {data, Medium}")
        _r, merged = self._run_dedupe(tmp_path, winner, loser)
        surviving = self._sole_entry(merged)
        assert surviving.fields.get("year_suffix") == "a"

    def test_missing_winner_suffix_is_copied_from_agreeing_loser(self, tmp_path):
        loser = self._LOSER.replace(
            "keywords = {data, Medium}",
            "year_suffix = {b},\n  keywords = {data, Medium}")
        _r, merged = self._run_dedupe(tmp_path, self._WINNER, loser)
        surviving = self._sole_entry(merged)
        assert surviving.fields.get("year_suffix") == "b"

    def test_conflicting_suffixes_warn_and_change_nothing(self, tmp_path):
        # Exercised WITH --evidence-report so restamp_merged's re-stamp pass
        # (which touches every surviving entry's text) is in the path too.
        winner = self._WINNER.replace(
            "keywords = {data, High}",
            "year_suffix = {a},\n  keywords = {data, High}")
        loser = self._LOSER.replace(
            "keywords = {data, Medium}",
            "year_suffix = {b},\n  keywords = {data, Medium}")
        r, merged = self._run_dedupe(tmp_path, winner, loser, evidence_report=True)
        assert "[SUFFIX] conflict" in r.stderr
        assert "smith2020rich" in r.stderr and "smith2020thin" in r.stderr
        assert "'a'" in r.stderr and "'b'" in r.stderr
        surviving = self._sole_entry(merged)
        assert surviving.fields.get("year_suffix") == "a"  # winner's, unpicked-not-guessed

    def test_lettered_winner_keeps_its_letter_against_a_bare_loser(self, tmp_path):
        """Third policy branch (winner lettered, loser bare), untested until
        review. Both halves discriminate: the letter must
        survive the merge (a future _apply_cleaner_verdicts or
        _union_substantive_fields change that stripped the field would fail
        the first), and a one-sided letter must NOT read as a disagreement
        (an over-eager conflict branch would fail the second)."""
        winner = self._WINNER.replace(
            "keywords = {data, High}",
            "year_suffix = {c},\n  keywords = {data, High}")
        r, merged = self._run_dedupe(tmp_path, winner, self._LOSER,
                                     evidence_report=True)
        surviving = self._sole_entry(merged)
        assert surviving.fields.get("year_suffix") == "c"
        assert "[SUFFIX]" not in r.stderr


def test_neither_barrier_stamped_field_is_substantive():
    """The two barrier-stamped fields each have their own single-field pin
    above (TestVenueStatusField / TestYearSuffixField). This asserts them
    JOINTLY against both scripts' union tuples, so an edit that admits one of
    them fails here rather than passing one class and quietly gutting the
    other.
    """
    from dedupe_bib import _SUBSTANTIVE_FIELDS
    import generate_bibliography
    assert not {"venue_status", "year_suffix"} & set(_SUBSTANTIVE_FIELDS)
    assert not {"venue_status", "year_suffix"} & set(
        generate_bibliography._SUBSTANTIVE_FIELDS)


# =============================================================================
# Year conflicts between copies of one work
# =============================================================================

class TestYearConflict:
    """Two domains can hold one work under different years. Measured
    2026-09-10: `posner2010executive` (domain 2) and `posner2011executive`
    (domain 4) shared a DOI; the planner's canonical key and the prose said
    2011, and a first-wins DOI merge would have shipped only the 2010 copy -
    generate_bibliography (surname+year) then finds no match and lint fails
    on an unresolved citation. dedupe cannot know which year is right, and
    the collapse itself is pinned (test_mixed_delimiter_same_doi_different_years),
    so the merge goes ahead and the disagreement is REPORTED - both keys,
    both years, the survivor - never passed over silently."""

    def _pair(self, tmp_path, y1, y2, k1="posner2010executive",
              k2="posner2011executive"):
        bib1 = tmp_path / "literature-domain-2.bib"
        bib1.write_text(f'@book{{{k1},\n  author = {{Posner, Eric A. and Vermeule, Adrian}},\n'
                        f'  title = {{The Executive Unbound}},\n  year = {{{y1}}},\n'
                        f'  doi = {{10.1093/acprof:osobl/9780199765331.001.0001}},\n'
                        f'  keywords = {{High}}\n}}', encoding='utf-8')
        bib2 = tmp_path / "literature-domain-4.bib"
        bib2.write_text(f'@book{{{k2},\n  author = {{Posner, Eric A. and Vermeule, Adrian}},\n'
                        f'  title = {{The Executive Unbound}},\n  year = {{{y2}}},\n'
                        f'  doi = {{10.1093/acprof:osobl/9780199765331.001.0001}},\n'
                        f'  keywords = {{High}}\n}}', encoding='utf-8')
        return bib1, bib2

    def test_doi_merge_reports_year_conflict(self, tmp_path, capsys):
        bib1, bib2 = self._pair(tmp_path, "2010", "2011")
        output = tmp_path / "out.bib"
        duplicates = deduplicate_bib([bib1, bib2], output)
        content = output.read_text(encoding='utf-8')
        assert content.count("@book{") == 1  # the collapse still happens
        assert len(duplicates) == 1
        survivor = "posner2010executive" if "posner2010executive" in content else "posner2011executive"
        survivor_year = re.search(r"year = \{(\d{4})\}", content).group(1)
        err = capsys.readouterr().err
        assert "year conflict" in err
        for needle in ("posner2010executive", "posner2011executive", "2010", "2011",
                       "10.1093/acprof:osobl/9780199765331.001.0001",
                       "literature-domain-2.bib", "literature-domain-4.bib",
                       f"survivor '{survivor}' keeps {survivor_year}"):
            assert needle in err

    def test_doi_conflict_names_the_incoming_key_when_it_wins(self, tmp_path, capsys):
        # The incoming copy carries an abstract, so merge_entries picks it
        # (winner == 2) and the survivor that lands in the output is ITS key.
        bib1, bib2 = self._pair(tmp_path, "2010", "2011")
        bib2.write_text(bib2.read_text(encoding='utf-8').replace(
            "  keywords = {High}", "  abstract = {A substantial abstract.},\n  keywords = {High}"),
            encoding='utf-8')
        output = tmp_path / "out.bib"
        deduplicate_bib([bib1, bib2], output)
        content = output.read_text(encoding='utf-8')
        assert "posner2011executive" in content and "posner2010executive" not in content
        assert "survivor 'posner2011executive' keeps 2011" in capsys.readouterr().err

    def test_doi_merge_proceeds_when_years_agree_modulo_suffix(self, tmp_path, capsys):
        bib1, bib2 = self._pair(tmp_path, "2010", "2010a")
        output = tmp_path / "out.bib"
        duplicates = deduplicate_bib([bib1, bib2], output)
        assert len(duplicates) == 1
        assert "year conflict" not in capsys.readouterr().err

    def test_doi_merge_proceeds_when_one_year_missing(self, tmp_path, capsys):
        bib1, bib2 = self._pair(tmp_path, "2010", "2011")
        bib2.write_text(bib2.read_text(encoding='utf-8').replace("  year = {2011},\n", ""),
                        encoding='utf-8')
        output = tmp_path / "out.bib"
        duplicates = deduplicate_bib([bib1, bib2], output)
        assert len(duplicates) == 1
        assert "year conflict" not in capsys.readouterr().err

    def test_same_key_year_conflict_merges_and_warns(self, tmp_path, capsys):
        bib1, bib2 = self._pair(tmp_path, "2010", "2011",
                                k1="posner2011executive", k2="posner2011executive")
        output = tmp_path / "out.bib"
        duplicates = deduplicate_bib([bib1, bib2], output)
        assert duplicates == ["posner2011executive"]
        assert output.read_text(encoding='utf-8').count("@book{") == 1
        err = capsys.readouterr().err
        assert "year conflict" in err and "posner2011executive" in err
        assert "2010" in err and "2011" in err
        assert "literature-domain-2.bib" in err and "literature-domain-4.bib" in err


def test_verbatim_blocks_are_decided_by_the_shared_predicate_first(tmp_path, capsys, sample_entry_high):
    """dedupe decides "carry this chunk verbatim" with the shared grammar
    BEFORE its `@type{key,` header regex: a comma-bearing `@comment{}` (the
    common case), a `@string` whose value holds a comma, and a paren-form
    comment all ride to the top of the output; a chunk that is neither a
    block nor an `@type{key,` entry is dropped, as it always was, but no
    longer silently."""
    import bib_comments
    import dedupe_bib
    assert dedupe_bib.is_verbatim_block is bib_comments.is_verbatim_block
    bib1 = tmp_path / "test1.bib"
    bib1.write_text(sample_entry_high
                    + '\n\n@string{jp = "J, Phil"}\n\n'
                    + "@comment{\nDOMAIN_OVERVIEW: epistemology, ethics, language\n}\n\n"
                    + "@comment(no comma here)\n\n@ not a command at all\n",
                    encoding='utf-8')
    output = tmp_path / "output.bib"
    deduplicate_bib([bib1], output)
    content = output.read_text(encoding='utf-8')
    for block in ('@string{jp = "J, Phil"}', "DOMAIN_OVERVIEW: epistemology, ethics, language",
                  "@comment(no comma here)"):
        assert block in content
        assert content.index(block) < content.index("@article{rawls1971theory")
    assert "not a command" not in content
    err = capsys.readouterr().err
    assert "WARNING" in err and "test1.bib" in err and "@ not a command at all" in err


# =============================================================================
# [KEY-REMAP] consolidated block
# =============================================================================

def _gardner(key, abstract=False):
    return (f"@article{{{key},\n  author = {{Gardner, Sarah}},\n"
            f"  title = {{When Good Is Not Enough {key}}},\n  year = {{2017}},\n"
            f"  doi = {{10.1000/gardner}},\n"
            + ("  abstract = {An abstract.},\n" if abstract else "")
            + "  keywords = {x}\n}\n")


def test_key_remap_lines_cover_doi_merges_and_resolve_to_survivor(tmp_path, capsys):
    bib = tmp_path / "in.bib"
    bib.write_text("\n".join([_gardner("gardner2017good"),
                              _gardner("gardner2017whengood", abstract=True),
                              _gardner("gardner2017when")]), encoding="utf-8")
    out = tmp_path / "out.bib"
    deduplicate_bib([bib], out)
    stdout = capsys.readouterr().out
    survivors = re.findall(r"^@article\{([^,]+),", out.read_text(encoding="utf-8"), re.M)
    assert len(survivors) == 1
    survivor = survivors[0]
    remap_lines = [l for l in stdout.splitlines() if l.startswith("[KEY-REMAP]")]
    removed = sorted({"gardner2017good", "gardner2017whengood", "gardner2017when"} - {survivor})
    assert remap_lines == [f"[KEY-REMAP] {k} -> {survivor}" for k in removed]
    assert len(remap_lines) == 2
    # the block comes after the per-pair DEDUPE-DOI lines
    assert stdout.index("[DEDUPE-DOI]") < stdout.index("[KEY-REMAP]")


def test_key_remap_absent_when_nothing_merged(tmp_path, capsys, sample_entry_high):
    bib = tmp_path / "in.bib"
    bib.write_text(sample_entry_high, encoding="utf-8")
    deduplicate_bib([bib], tmp_path / "out.bib")
    assert "[KEY-REMAP]" not in capsys.readouterr().out


def test_key_remap_ignores_same_key_duplicates(tmp_path, capsys, sample_entry_high):
    bib1, bib2 = tmp_path / "a.bib", tmp_path / "b.bib"
    bib1.write_text(sample_entry_high, encoding="utf-8")
    bib2.write_text(sample_entry_high, encoding="utf-8")
    deduplicate_bib([bib1, bib2], tmp_path / "out.bib")
    assert "[KEY-REMAP]" not in capsys.readouterr().out


def test_format_key_remaps_resolves_chains_and_sorts():
    from dedupe_bib import format_key_remaps
    assert format_key_remaps({}) == []
    assert format_key_remaps({"b": "c", "a": "b", "z": "y"}) == [
        "[KEY-REMAP] a -> c", "[KEY-REMAP] b -> c", "[KEY-REMAP] z -> y"]


def test_key_remap_covers_title_merges(tmp_path, capsys):
    def e(key, extra=""):
        return (f"@article{{{key},\n  author = {{Doe, Jane}},\n"
                f"  title = {{A Study of Minds}},\n  year = {{2020}},\n{extra}"
                "  keywords = {x}\n}\n")
    bib = tmp_path / "in.bib"
    bib.write_text(e("doe2020a") + "\n" + e("doe2020b", "  abstract = {Yes.},\n"),
                   encoding="utf-8")
    deduplicate_bib([bib], tmp_path / "out.bib")
    out = capsys.readouterr().out
    assert "[DEDUPE-TITLE]" in out
    keeper = re.search(r"keeping '([^']+)'", out).group(1)
    loser = ({"doe2020a", "doe2020b"} - {keeper}).pop()
    assert f"[KEY-REMAP] {loser} -> {keeper}" in out.splitlines()


# =============================================================================
# EVIDENCE-FULLTEXT through the merge (spec 2026-10-22, section 7)
# =============================================================================

class TestFulltextRestamp:
    """The re-stamp grants FULLTEXT only on the full conjunction: the blob's
    flag, the merged `fulltext_file` naming the blob's slug, the stored
    text's hash (read in text mode), and the verified identity."""

    TEXT = "[[page 1]]\nThe stored text of the work.\n[[page 2]]\nMore of it.\n"

    def _ft(self):
        import fulltext
        return fulltext

    def _entry(self, key, *, doi=None, abstract=False, ff=None, year="2019",
               title="Justified Harm and Its Limits", tier=None):
        lines = [f"@incollection{{{key},", "  author = {Gardner, John},",
                 f"  title = {{{title}}},", f"  year = {{{year}}},"]
        if doi:
            lines.append(f"  doi = {{{doi}}},")
        if ff:
            lines.append(f"  fulltext_file = {{{ff}}},")
        if abstract:
            lines.append("  abstract = {A sufficiently long abstract to count as present.},")
        lines += [f"  keywords = {{harm, High{', ' + tier if tier else ''}}}", "}"]
        return "\n".join(lines) + "\n"

    def _review(self, tmp_path, bibs, blobs, text=None, crlf=False):
        """bibs: {bib name: text}; blobs: {bib name: {key: blob}}. Writes the
        store text for slug 't-...' and the report; returns (inputs, out,
        report path, slug)."""
        ft = self._ft()
        rd = tmp_path / "review"
        store = rd / "intermediate_files" / "fulltext"
        store.mkdir(parents=True)
        ij = rd / "intermediate_files" / "json"
        ij.mkdir(parents=True)
        slug = ft.slug_for({"doi": None, "title": "Justified Harm and Its Limits",
                            "surname": "Gardner", "year": "2019"})
        text = self.TEXT if text is None else text
        data = text.replace("\n", "\r\n") if crlf else text
        (store / f"{slug}.txt").write_bytes(data.encode("utf-8"))
        inputs = []
        for name, body in bibs.items():
            (rd / name).write_text(body.replace("SLUG", slug), encoding="utf-8")
            inputs.append(rd / name)
        report = ij / "evidence_report.json"
        report.write_text(json.dumps({"schema_version": 2, "attestations": blobs}),
                          encoding="utf-8")
        return inputs, rd / "literature-all.bib", report, slug

    def _blob(self, entry_text, slug, text=None):
        import stamp_evidence as se
        ft = self._ft()
        return {**TestEvidenceRestamp.NO_ATT, "web_gate_passed": False, "web_url": None,
                "fulltext_verified": True, "fulltext_slug": slug,
                "fulltext_text_sha256": ft.text_sha256(self.TEXT if text is None else text),
                "fulltext_identity": ft.entry_identity(se.parse_entry_fields(entry_text))}

    FF = "intermediate_files/fulltext/SLUG.txt"

    def _run(self, tmp_path, capsys, bibs, blob_for, **kw):
        """blob_for: {bib name: [keys]} whose blobs claim FULLTEXT."""
        ft = self._ft()
        slug = ft.slug_for({"doi": None, "title": "Justified Harm and Its Limits",
                            "surname": "Gardner", "year": "2019"})
        blobs = {}
        import stamp_evidence as se
        for name, body in bibs.items():
            body = body.replace("SLUG", slug)
            for chunk in re.split(r"\n(?=@)", body):
                header = se.entry_header(chunk)
                if header and header[1] in blob_for.get(name, []):
                    blobs.setdefault(name, {})[header[1]] = self._blob(chunk, slug)
        inputs, out, report, slug = self._review(tmp_path, bibs, blobs, **kw)
        deduplicate_bib(inputs, out, evidence_report=report)
        captured = capsys.readouterr()
        return out.read_text(encoding="utf-8"), captured, slug

    def test_a_single_fulltext_entry_keeps_its_tier(self, tmp_path, capsys):
        bibs = {"literature-domain-1.bib": self._entry("gardner2019", ff=self.FF)}
        merged, cap, _ = self._run(tmp_path, capsys, bibs,
                                   {"literature-domain-1.bib": ["gardner2019"]})
        assert "EVIDENCE-FULLTEXT" in merged
        assert "[FULLTEXT-LOST]" not in cap.out

    def test_a_crlf_written_text_still_verifies(self, tmp_path, capsys):
        bibs = {"literature-domain-1.bib": self._entry("gardner2019", ff=self.FF)}
        merged, _, slug = self._run(tmp_path, capsys, bibs,
                                    {"literature-domain-1.bib": ["gardner2019"]}, crlf=True)
        raw = (tmp_path / "review" / "intermediate_files" / "fulltext" / f"{slug}.txt").read_bytes()
        assert b"\r\n" in raw
        assert "EVIDENCE-FULLTEXT" in merged

    def test_the_field_is_carried_from_a_losing_contributor(self, tmp_path, capsys):
        """Same key in two domains: the abstract-bearing copy wins but has no
        fulltext_file; the loser's field and its attestation carry over."""
        bibs = {"literature-domain-1.bib": self._entry("gardner2019", ff=self.FF),
                "literature-domain-2.bib": self._entry("gardner2019", abstract=True)}
        merged, cap, slug = self._run(tmp_path, capsys, bibs,
                                      {"literature-domain-1.bib": ["gardner2019"]})
        assert f"fulltext_file = {{intermediate_files/fulltext/{slug}.txt}}" in merged
        assert "EVIDENCE-FULLTEXT" in merged
        assert "copied fulltext_file from loser" in cap.out

    def test_a_fulltext_copy_wins_over_an_abstract_copy_with_another_doi(self, tmp_path, capsys):
        """PL-58, the anderljung2023frontier shape: the domain-1 copy has no
        DOI and a verified full text; the domain-2 copy has an abstract and an
        arXiv DOI. The full-text copy must survive with its own identity, so
        the tier is not lost to a changed identity."""
        bibs = {"literature-domain-1.bib": self._entry(
                    "gardner2019", ff=self.FF, tier="EVIDENCE-FULLTEXT"),
                "literature-domain-2.bib": self._entry(
                    "gardner2019", doi="10.48550/arXiv.1901.00001", abstract=True,
                    tier="EVIDENCE-ABSTRACT")}
        merged, cap, _ = self._run(tmp_path, capsys, bibs,
                                   {"literature-domain-1.bib": ["gardner2019"]})
        assert "EVIDENCE-FULLTEXT" in merged
        assert "arXiv" not in merged
        assert "[FULLTEXT-LOST]" not in cap.out
        assert "kept entry with verified full text" in cap.out

    def test_the_fulltext_rule_needs_the_tier_token_not_a_copied_field(self, capsys):
        """A fulltext_file alone (carried up from an earlier loser in a merge
        chain) is not a verified full-text copy: without the EVIDENCE-FULLTEXT
        token the abstract rule decides, as before."""
        ff_only = self._entry("k", ff="intermediate_files/fulltext/a.txt",
                              tier="EVIDENCE-EXISTENCE")
        with_abs = self._entry("k", abstract=True, tier="EVIDENCE-ABSTRACT")
        _merged, _reason, winner = merge_entries(ff_only, with_abs)
        assert winner == 2

    def test_both_fulltext_copies_fall_back_to_the_abstract_rule(self, capsys):
        a = self._entry("k", ff="intermediate_files/fulltext/a.txt", tier="EVIDENCE-FULLTEXT")
        b = self._entry("k", abstract=True, ff="intermediate_files/fulltext/a.txt",
                        tier="EVIDENCE-FULLTEXT")
        _merged, _reason, winner = merge_entries(a, b)
        assert winner == 2

    def test_merge_entries_keeps_the_winners_differing_value_and_warns(self, capsys):
        win = self._entry("k", abstract=True, ff="intermediate_files/fulltext/a.txt")
        lose = self._entry("k", ff="intermediate_files/fulltext/b.txt")
        merged, _reason, winner = merge_entries(lose, win)
        assert winner == 2
        assert "fulltext/a.txt" in merged and "fulltext/b.txt" not in merged
        assert "[FULLTEXT] conflict" in capsys.readouterr().err

    def test_a_gained_doi_whose_recheck_fails_drops_fulltext_loudly(self, tmp_path, capsys):
        """Title pass: the no-DOI FULLTEXT copy wins (abstract) and the union
        brings in the loser's DOI. The identity changed, so the text must
        pass the identity check again; this text does not carry the title."""
        bibs = {"literature-domain-1.bib": self._entry("gardner2019a", ff=self.FF, abstract=True),
                "literature-domain-2.bib": self._entry("gardner2019b", doi="10.1/harm")}
        merged, cap, _ = self._run(tmp_path, capsys, bibs,
                                   {"literature-domain-1.bib": ["gardner2019a"]})
        assert "doi = {10.1/harm}" in merged
        assert "EVIDENCE-FULLTEXT" not in merged
        assert "[FULLTEXT-LOST] gardner2019a: identity changed" in cap.out

    def test_a_text_tampered_after_the_barrier_drops_fulltext(self, tmp_path, capsys):
        bibs = {"literature-domain-1.bib": self._entry("gardner2019", ff=self.FF)}
        merged, cap, _ = self._run(tmp_path, capsys, bibs,
                                   {"literature-domain-1.bib": ["gardner2019"]},
                                   text=self.TEXT + "An inserted sentence.\n")
        assert "EVIDENCE-FULLTEXT" not in merged
        assert "[FULLTEXT-LOST] gardner2019:" in cap.out and "hash differs" in cap.out

    def test_a_missing_text_drops_fulltext(self, tmp_path, capsys):
        bibs = {"literature-domain-1.bib": self._entry("gardner2019", ff=self.FF)}
        ft = self._ft()
        slug = ft.slug_for({"doi": None, "title": "Justified Harm and Its Limits",
                            "surname": "Gardner", "year": "2019"})
        blobs = {"literature-domain-1.bib": {"gardner2019": self._blob(
            bibs["literature-domain-1.bib"].replace("SLUG", slug), slug)}}
        inputs, out, report, _ = self._review(tmp_path, bibs, blobs)
        (tmp_path / "review" / "intermediate_files" / "fulltext" / f"{slug}.txt").unlink()
        deduplicate_bib(inputs, out, evidence_report=report)
        assert "EVIDENCE-FULLTEXT" not in out.read_text(encoding="utf-8")
        assert "missing or unreadable" in capsys.readouterr().out

    def test_a_field_naming_another_text_drops_fulltext(self, tmp_path, capsys):
        other = "intermediate_files/fulltext/t-gardner-2019-other-000000000000.txt"
        bibs = {"literature-domain-1.bib": self._entry("gardner2019", ff=other)}
        merged, cap, _ = self._run(tmp_path, capsys, bibs,
                                   {"literature-domain-1.bib": ["gardner2019"]})
        assert "EVIDENCE-FULLTEXT" not in merged
        assert "does not name" in cap.out

    def test_the_flag_must_be_literally_true(self, tmp_path, capsys):
        bibs = {"literature-domain-1.bib": self._entry("gardner2019", ff=self.FF)}
        ft = self._ft()
        slug = ft.slug_for({"doi": None, "title": "Justified Harm and Its Limits",
                            "surname": "Gardner", "year": "2019"})
        blob = self._blob(bibs["literature-domain-1.bib"].replace("SLUG", slug), slug)
        blob["fulltext_verified"] = "true"
        inputs, out, report, _ = self._review(
            tmp_path, bibs, {"literature-domain-1.bib": {"gardner2019": blob}})
        deduplicate_bib(inputs, out, evidence_report=report)
        assert "EVIDENCE-FULLTEXT" not in out.read_text(encoding="utf-8")

    def test_a_report_without_fulltext_keys_never_grants_it(self, tmp_path, capsys):
        bibs = {"literature-domain-1.bib": self._entry("gardner2019", ff=self.FF)}
        inputs, out, report, _ = self._review(
            tmp_path, bibs, {"literature-domain-1.bib": {"gardner2019": dict(TestEvidenceRestamp.NO_ATT)}})
        deduplicate_bib(inputs, out, evidence_report=report)
        assert "EVIDENCE-FULLTEXT" not in out.read_text(encoding="utf-8")
        assert "[FULLTEXT-LOST]" not in capsys.readouterr().out


class TestFulltextSurvivesSubtitleVariantMerge:
    """PL-33, the Rubel shape: one key in two domains, the DOI copy with the
    short title wins the merge, the other copy (subtitle, no DOI) carries the
    verified full text. The survivor is the same work, so the tier stays."""

    AUTH = "Rubel, Alan and Castro, Clinton and Pham, Adam"
    SHORT = "Algorithms and Autonomy"
    LONG = "Algorithms and Autonomy: The Ethics of Automated Decision Systems"
    TEXT = ("[[sheet 1]]\nAlgorithms and Autonomy\nThe Ethics of Automated Decision Systems\n"
            "Alan Rubel, Clinton Castro and Adam Pham\n[[sheet 2]]\nChapter one.\n")

    def _entry(self, title, *, doi=None, ff=None, abstract=False):
        lines = ["@book{rubel2021algorithms,", f"  author = {{{self.AUTH}}},",
                 f"  title = {{{title}}},", "  year = {2021},"]
        if doi:
            lines.append(f"  doi = {{{doi}}},")
        if ff:
            lines.append(f"  fulltext_file = {{{ff}}},")
        if abstract:
            lines.append("  abstract = {A sufficiently long abstract to count as present.},")
        lines += ["  keywords = {autonomy, High}", "}"]
        return "\n".join(lines) + "\n"

    def _run(self, tmp_path, winner_title, winner_doi, ft_title, ft_doi=None):
        import fulltext as ft
        import stamp_evidence as se
        rd = tmp_path / "review"
        store = rd / "intermediate_files" / "fulltext"
        store.mkdir(parents=True)
        ij = rd / "intermediate_files" / "json"
        ij.mkdir(parents=True)
        slug = ft.slug_for({"doi": ft_doi, "title": ft_title, "surname": "Rubel",
                            "year": "2021"})
        (store / f"{slug}.txt").write_text(self.TEXT, encoding="utf-8")
        d4 = self._entry(winner_title, doi=winner_doi, abstract=True)
        d6 = self._entry(ft_title, doi=ft_doi, ff=f"intermediate_files/fulltext/{slug}.txt")
        (rd / "literature-domain-4.bib").write_text(d4, encoding="utf-8")
        (rd / "literature-domain-6.bib").write_text(d6, encoding="utf-8")
        blob = {**TestEvidenceRestamp.NO_ATT, "web_gate_passed": False, "web_url": None,
                "fulltext_verified": True, "fulltext_slug": slug,
                "fulltext_text_sha256": ft.text_sha256(self.TEXT),
                "fulltext_identity": ft.entry_identity(se.parse_entry_fields(d6))}
        report = ij / "evidence_report.json"
        report.write_text(json.dumps({"schema_version": 2, "attestations": {
            "literature-domain-6.bib": {"rubel2021algorithms": blob}}}), encoding="utf-8")
        out = rd / "literature-all.bib"
        deduplicate_bib([rd / "literature-domain-4.bib", rd / "literature-domain-6.bib"],
                        out, evidence_report=report)
        return out.read_text(encoding="utf-8")

    def test_rubel_shape_keeps_fulltext(self, tmp_path, capsys):
        merged = self._run(tmp_path, self.SHORT, "10.1017/9781108895057", self.LONG)
        out = capsys.readouterr().out
        assert "doi = {10.1017/9781108895057}" in merged
        assert "EVIDENCE-FULLTEXT" in merged
        assert "[FULLTEXT-LOST]" not in out

    def test_reverse_direction_keeps_fulltext(self, tmp_path, capsys):
        merged = self._run(tmp_path, self.LONG, "10.1017/9781108895057", self.SHORT)
        assert "EVIDENCE-FULLTEXT" in merged
        assert "[FULLTEXT-LOST]" not in capsys.readouterr().out

    def test_a_gained_doi_under_the_same_title_keeps_fulltext(self, tmp_path, capsys):
        merged = self._run(tmp_path, self.LONG, "10.1017/9781108895057", self.LONG)
        assert "doi = {10.1017/9781108895057}" in merged
        assert "EVIDENCE-FULLTEXT" in merged
        assert "[FULLTEXT-LOST]" not in capsys.readouterr().out

    def test_a_different_subtitle_is_two_works_and_keeps_its_text(self, tmp_path, capsys):
        """Two subtitles under one key are two works (PL-77): the same-key
        pass splits them, so the full-text copy keeps its tier under its
        new key and nothing is lost."""
        from pybtex.database import parse_string
        merged = self._run(tmp_path, self.SHORT + ": A Different Book",
                           "10.1017/9781108895057", self.LONG)
        out = capsys.readouterr().out
        assert "[DEDUPE-KEY-REFUSED] 'rubel2021algorithms'" in out
        assert "[FULLTEXT-LOST]" not in out
        db = parse_string(merged, "bibtex")
        assert len(db.entries) == 2
        (new,) = [k for k in db.entries if k != "rubel2021algorithms"]
        assert "EVIDENCE-FULLTEXT" in db.entries[new].fields["keywords"]
        assert "EVIDENCE-FULLTEXT" not in db.entries["rubel2021algorithms"].fields["keywords"]

    def test_a_stored_doi_the_survivor_lacks_still_loses_it(self, tmp_path, capsys):
        merged = self._run(tmp_path, self.SHORT, None, self.LONG,
                           ft_doi="10.1017/9781108895057")
        assert "EVIDENCE-FULLTEXT" not in merged
        assert "[FULLTEXT-LOST]" in capsys.readouterr().out

    def test_a_stored_doi_the_survivor_contradicts_still_loses_it(self, tmp_path, capsys):
        merged = self._run(tmp_path, self.SHORT, "10.1/other", self.LONG,
                           ft_doi="10.1017/9781108895057")
        assert "EVIDENCE-FULLTEXT" not in merged
        assert "[FULLTEXT-LOST]" in capsys.readouterr().out

    def _spy(self, monkeypatch):
        import fulltext as ft
        calls = []
        real = ft.identity_matches

        def spy(blob, fields, text=None):
            calls.append(text is not None)
            return real(blob, fields, text=text)
        monkeypatch.setattr(ft, "identity_matches", spy)
        return calls

    def test_an_exact_identity_never_hands_over_the_text(self, tmp_path, capsys, monkeypatch):
        calls = self._spy(monkeypatch)
        merged = self._run(tmp_path, self.LONG, None, self.LONG)
        assert "EVIDENCE-FULLTEXT" in merged
        assert calls and not any(calls)

    def test_the_text_is_read_only_for_the_same_work_recheck(self, tmp_path, capsys, monkeypatch):
        calls = self._spy(monkeypatch)
        merged = self._run(tmp_path, self.SHORT, "10.1017/9781108895057", self.LONG)
        assert "EVIDENCE-FULLTEXT" in merged
        assert False in calls and True in calls



# ---------------------------------------------------------------------------
# status_notice (PL-39): derived for the survivor's own DOI, never unioned
# ---------------------------------------------------------------------------

class TestStatusNoticeMerge:
    def _entry(self, key, notice=None, abstract=False, importance="Medium"):
        lines = [f"@article{{{key},",
                 "  author = {Gerlich, Michael},",
                 "  title = {AI Tools in Society},",
                 "  journal = {Societies},",
                 "  doi = {10.3390/soc15010006},",
                 "  year = {2025},"]
        if abstract:
            lines.append("  abstract = {An abstract long enough to count as one.},")
        if notice:
            lines.append(f"  status_notice = {{{notice}}},")
        lines.append(f"  keywords = {{ai, {importance}}}")
        return "\n".join(lines) + "\n}"

    def test_survivor_keeps_its_own_field(self, capsys):
        winner = self._entry("a", notice="correction 10.3390/soc15090252", abstract=True)
        loser = self._entry("b", notice="correction 10.3390/soc15090252")
        merged, _reason, w = merge_entries(winner, loser)
        assert w == 1
        assert merged.count("status_notice") == 1
        assert "correction 10.3390/soc15090252" in merged
        assert "[STATUS]" not in capsys.readouterr().err

    def test_loser_field_never_copied_up(self, capsys):
        winner = self._entry("a", abstract=True)
        loser = self._entry("b", notice="retraction 10.1000/r")
        merged, _reason, w = merge_entries(winner, loser)
        assert w == 1
        assert "status_notice" not in merged
        err = capsys.readouterr().err
        assert "[STATUS]" in err and "'b'" in err

    def test_differing_fields_keep_the_survivors_and_warn(self, capsys):
        winner = self._entry("a", notice="preprint", abstract=True)
        loser = self._entry("b", notice="retraction 10.1000/r")
        merged, _reason, w = merge_entries(winner, loser)
        assert "status_notice = {preprint}" in merged
        assert "10.1000/r" not in merged
        assert "[STATUS]" in capsys.readouterr().err

    def test_status_notice_is_not_a_substantive_union_field(self):
        import dedupe_bib
        assert "status_notice" not in dedupe_bib._SUBSTANTIVE_FIELDS


# --- PL-43: a shared DOI on two works whose title and first author differ ---

CHEN = ("@article{chen2026supporting,\n  author = {Chen, Wei},\n"
        "  title = {Supporting or Replacing Students'Reasoning? Cognitive Offloading in "
        "AI-Assisted Proof Learning},\n  year = {2026},\n  doi = {10.1/jiang},\n"
        "  keywords = {offloading, High}\n}")
JIANG = ("@article{jiang2025aibased,\n  author = {Jiang, Li},\n"
         "  title = {AI-based cognitive offloading by students in higher education: Factors "
         "influencing cognitive delegation to AI},\n  year = {2025},\n  doi = {10.1/jiang},\n"
         "  keywords = {offloading, Medium}\n}")


@pytest.mark.parametrize("same_file", [True, False])
def test_a_shared_doi_on_two_works_is_no_merge(tmp_path, capsys, same_file):
    """Measured shape (run pl43-t1): Verify kept the S2 work Chen 2026 on its
    own record, with its own DOI, which is CrossRef's DOI of Jiang 2025, a
    work another entry holds. Same domain and across domains: both stay."""
    if same_file:
        (tmp_path / "a.bib").write_text(CHEN + "\n\n" + JIANG + "\n", encoding="utf-8")
        inputs = [tmp_path / "a.bib"]
    else:
        (tmp_path / "a.bib").write_text(JIANG + "\n", encoding="utf-8")
        (tmp_path / "b.bib").write_text(CHEN + "\n", encoding="utf-8")
        inputs = [tmp_path / "a.bib", tmp_path / "b.bib"]
    out = tmp_path / "out.bib"
    assert deduplicate_bib(inputs, out) == []
    text = out.read_text(encoding="utf-8")
    assert "{chen2026supporting," in text and "{jiang2025aibased," in text
    stdout = capsys.readouterr().out
    assert "[KEY-REMAP]" not in stdout
    assert "[DEDUPE-DOI-REFUSED]" in stdout and "share DOI 10.1/jiang" in stdout
    assert "but title and first author differ: kept both" in stdout


def test_a_shared_doi_with_one_title_and_two_author_spellings_merges(tmp_path):
    a = ("@article{kassar2020powers,\n  author = {Kassar, Nadja El},\n"
         "  title = {The Powers of Individual and Collective Intellectual Self-Trust},\n"
         "  year = {2020},\n  doi = {10.1080/x},\n  keywords = {trust, High}\n}")
    b = a.replace("kassar2020powers", "elkassar2021powers").replace(
        "Kassar, Nadja El", "El Kassar, Nadja").replace("{2020}", "{2021}")
    (tmp_path / "a.bib").write_text(a + "\n\n" + b + "\n", encoding="utf-8")
    assert len(deduplicate_bib([tmp_path / "a.bib"], tmp_path / "out.bib")) == 1


def test_a_shared_doi_with_a_subtitle_and_one_surname_merges(tmp_path):
    a = ("@article{carter2020intellectual,\n  author = {Carter, J. Adam},\n"
         "  title = {Intellectual Autonomy},\n  year = {2020},\n  doi = {10.1007/y},\n"
         "  keywords = {autonomy, High}\n}")
    b = a.replace("carter2020intellectual", "carter2017intellectual").replace(
        "{Intellectual Autonomy}", "{Intellectual Autonomy: Epistemic Dependence and Enhancement}")
    (tmp_path / "a.bib").write_text(a + "\n\n" + b + "\n", encoding="utf-8")
    assert len(deduplicate_bib([tmp_path / "a.bib"], tmp_path / "out.bib")) == 1


def test_a_refused_doi_merge_is_information_for_build():
    sys.path.insert(0, str(SCRIPT_DIR))
    import pipeline_parse
    out = ("  [DEDUPE-DOI-REFUSED] 'chen2026supporting' and 'jiang2025aibased' share DOI "
           "10.1/jiang but title and first author differ: kept both\n  No duplicates found\n")
    res = pipeline_parse.parse_dedupe(0, out, "")
    assert res["status"] == "ok" and res["removed"] == 0


# =============================================================================
# The pure core: dedupe_entries and its survivor map (PL-43 Part 2)
# =============================================================================

FIXTURES_DIR = Path(__file__).parent / "fixtures"
_OVERRIDES = FIXTURES_DIR / "pipeline" / "overrides"

# One inline multi-source case that drives every pass and stream: a same-key
# merge with a year conflict (stderr), a [SUFFIX] conflict (stderr), a DOI
# merge, a refused DOI merge, a title merge, an intra-entry duplicate field
# ([WARN]), a verbatim @comment block and a dropped headerless chunk (stderr).
_CORE_CASE_A = """@comment{ Domain A, with, commas }

@article{smith2020same,
  author = {Smith, Jane},
  title = {Same Key Work},
  year = {2020},
  year_suffix = {a},
  keywords = {topic, Medium}
}

@article{doi2019one,
  author = {Doe, John},
  title = {A Work With a DOI},
  year = {2019},
  doi = {10.1000/shared},
  keywords = {topic, Low}
}

@article{refused2021one,
  author = {Alpha, Ann},
  title = {First Work Under One DOI},
  year = {2021},
  doi = {10.1000/twoworks},
  keywords = {topic, High}
}

@article{title2018one,
  author = {Roe, Rita},
  title = {The Title Pass Work},
  year = {2018},
  keywords = {topic, Low}
}

@misc{warn2000dup,
  title = {An Entry With a Duplicate Field},
  year = {2000},
  keywords = {topic, Low},
  keywords = {again, Low}
}
"""

_CORE_CASE_B = """junk without a header

@article{smith2020same,
  author = {Smith, Jane},
  title = {Same Key Work},
  year = {2021},
  year_suffix = {b},
  abstract = {A long enough abstract for the same-key copy in source B.},
  keywords = {topic, High}
}

@article{doi2019two,
  author = {Doe, John},
  title = {A Work With a DOI},
  year = {2019},
  doi = {https://doi.org/10.1000/SHARED},
  abstract = {The DOI copy that carries an abstract, so it wins the DOI pass.},
  keywords = {topic, Medium}
}

@article{refused2021two,
  author = {Beta, Bob},
  title = {Second Work Entirely Different},
  year = {2021},
  doi = {10.1000/twoworks},
  keywords = {topic, Low}
}

@article{title2018two,
  author = {Roe, Rita},
  title = {The Title Pass Work},
  year = {2018},
  journal = {Journal of Title Passes},
  keywords = {topic, High}
}
"""


def _core_cases(tmp_path):
    """(label, [input paths]) for every existing .bib fixture alone, the
    override domains together, and the inline all-passes case."""
    cases = [(str(p.relative_to(FIXTURES_DIR)), [p])
             for p in sorted(FIXTURES_DIR.rglob("*.bib"))]
    assert len(cases) >= 5
    cases.append(("overrides together",
                  sorted(_OVERRIDES.glob("literature-domain-*.bib"))))
    a = tmp_path / "literature-domain-1.bib"
    b = tmp_path / "literature-domain-2.bib"
    a.write_text(_CORE_CASE_A, encoding="utf-8")
    b.write_text(_CORE_CASE_B, encoding="utf-8")
    cases.append(("inline all passes", [a, b]))
    return cases


def _expected_cli_streams(outcome, out_lines, err_lines, report):
    """What main() prints around the core: its own warning first on stderr,
    the [KEY-REMAP] lines and the summary after the core's stdout."""
    from dedupe_bib import format_key_remaps
    stdout = list(out_lines) + format_key_remaps(outcome.remaps)
    if outcome.duplicates:
        stdout.append(f"\n  Removed {len(outcome.duplicates)} duplicate entries")
    else:
        stdout.append("\n  No duplicates found")
    stderr = ([] if report is not None else
              ["[DEDUPE] warning: no --evidence-report; tier tokens not re-stamped"])
    stderr += list(err_lines)
    return ("".join(s + "\n" for s in stdout), "".join(s + "\n" for s in stderr))


@pytest.mark.parametrize("report_mode", ["none", "unreadable"])
def test_dedupe_entries_matches_the_cli_bytes_and_lines(tmp_path, report_mode):
    """The core, with its lines collected through out/err, gives exactly the
    CLI's output bib and every stdout and stderr line: no line escapes the
    callbacks (``outline_links`` runs it dry), and the CLI is the core plus I/O."""
    from dedupe_bib import dedupe_entries, render_bib
    for label, inputs in _core_cases(tmp_path):
        report = None
        if report_mode == "unreadable":
            report = tmp_path / "intermediate_files" / "json" / "evidence_report.json"
        cli_out = tmp_path / "cli.bib"
        argv = [sys.executable, str(SCRIPT_PATH), str(cli_out)] + [str(p) for p in inputs]
        if report is not None:
            argv += ["--evidence-report", str(report)]
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8")
        assert proc.returncode == 0, (label, proc.stderr)

        out_lines, err_lines = [], []
        outcome = dedupe_entries(
            [(p.name, p.read_text(encoding="utf-8")) for p in inputs],
            evidence_report=report, out=out_lines.append, err=err_lines.append)
        want_out, want_err = _expected_cli_streams(outcome, out_lines, err_lines, report)

        assert render_bib(outcome) == cli_out.read_text(encoding="utf-8"), label
        assert want_out == proc.stdout, label
        assert want_err == proc.stderr, label


def test_the_inline_core_case_reaches_every_pass_and_both_streams(tmp_path):
    """Guard for the test above: its inline case really drives every pass,
    a refusal and stderr, so byte equality there is not vacuous."""
    from dedupe_bib import dedupe_entries
    a = tmp_path / "literature-domain-1.bib"
    b = tmp_path / "literature-domain-2.bib"
    a.write_text(_CORE_CASE_A, encoding="utf-8")
    b.write_text(_CORE_CASE_B, encoding="utf-8")
    out_lines, err_lines = [], []
    outcome = dedupe_entries([(a.name, _CORE_CASE_A), (b.name, _CORE_CASE_B)],
                             out=out_lines.append, err=err_lines.append)
    assert {e[0] for e in outcome.events} == {"key", "doi", "title"}
    text = "\n".join(out_lines)
    assert "[DEDUPE-DOI-REFUSED]" in text and "[WARN]" in text
    errs = "\n".join(err_lines)
    assert "year conflict" in errs and "[SUFFIX] conflict" in errs
    assert "dropped a chunk" in errs
    assert len(outcome.comments) == 1


def _core_entry(key, *, doi=None, importance, abstract):
    lines = [f"@article{{{key},", "  author = {Noller, Jakob},",
             "  title = {Extended Judgment},", "  year = {2026},"]
    if doi:
        lines.append(f"  doi = {{{doi}}},")
    lines.append(f"  abstract = {{{abstract}}},")
    lines.append(f"  keywords = {{topic, {importance}}}")
    return "\n".join(lines) + "\n}\n"


def test_survivor_map_after_doi_then_title_merge_with_a_tie():
    """A and B share a DOI and B wins on importance; C, first in order and
    without a DOI, then ties with B in the title pass and keeps its place.
    The chain A -> B -> C resolves transitively: every member maps to C, and
    the surviving text is C's own (the abstracts differ)."""
    from dedupe_bib import dedupe_entries
    abs_a = "Abstract of copy A, long enough to count as an abstract."
    abs_b = "Abstract of copy B, long enough to count as an abstract."
    abs_c = "Abstract of copy C, long enough to count as an abstract."
    chunks = [
        ("c.bib", _core_entry("noller2026c", importance="High", abstract=abs_c)),
        ("a.bib", _core_entry("noller2026a", doi="10.1/x", importance="Medium", abstract=abs_a)),
        ("b.bib", _core_entry("noller2026b", doi="10.1/x", importance="High", abstract=abs_b)),
    ]
    lines = []
    outcome = dedupe_entries(chunks, out=lines.append, err=lines.append)
    A, B, C = ("a.bib", "noller2026a"), ("b.bib", "noller2026b"), ("c.bib", "noller2026c")
    assert outcome.survivor_of == {A: C, B: C, C: C}
    assert outcome.events == [
        ("doi", B, A, "upgraded importance to High"),
        ("title", C, B, "kept existing (High)"),
    ]
    assert list(outcome.seen) == ["noller2026c"]
    assert abs_c in outcome.seen["noller2026c"]
    assert abs_a not in outcome.seen["noller2026c"] and abs_b not in outcome.seen["noller2026c"]
    assert outcome.remaps == {"noller2026a": "noller2026b", "noller2026b": "noller2026c"}
    assert outcome.duplicates == ["noller2026a", "noller2026b"]


def test_survivor_map_follows_a_same_key_winner_into_later_passes():
    """The same-key pass can hand the key to the INCOMING copy; the map and
    the event name that copy, and a later DOI merge carries both copies on."""
    from dedupe_bib import dedupe_entries
    first = _core_entry("k1", doi="10.1/y", importance="Low", abstract="x")
    second = _core_entry("k1", doi="10.1/y", importance="Low",
                         abstract="An abstract long enough for the incoming copy to win.")
    third = _core_entry("k2", doi="10.1/y", importance="High",
                        abstract="The highest-importance copy, carrying its own abstract.")
    lines = []
    outcome = dedupe_entries(
        [("a.bib", first), ("b.bib", second), ("c.bib", third)],
        out=lines.append, err=lines.append)
    A1, B1, C2 = ("a.bib", "k1"), ("b.bib", "k1"), ("c.bib", "k2")
    assert outcome.events[0] == ("key", B1, A1, "preferred entry with abstract")
    assert outcome.events[1][:3] == ("doi", C2, B1)
    assert outcome.survivor_of == {A1: C2, B1: C2, C2: C2}


def test_dedupe_entries_prints_nothing_by_itself(tmp_path, capsys):
    """Run dry with collecting callbacks, the core writes no file and no
    line reaches the real streams."""
    from dedupe_bib import dedupe_entries
    before = sorted(tmp_path.iterdir())
    sink = []
    dedupe_entries([("a.bib", _CORE_CASE_A), ("b.bib", _CORE_CASE_B)],
                   evidence_report=tmp_path / "missing.json",
                   out=sink.append, err=sink.append)
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""
    assert sink and sorted(tmp_path.iterdir()) == before


def test_title_pass_events_without_origin_is_refused():
    """An event names identities, which only `origin` holds: asking for
    events without it is a caller error, never a silently empty list."""
    from dedupe_bib import dedupe_by_title_key
    with pytest.raises(ValueError, match="events needs origin"):
        dedupe_by_title_key({}, events=[])


# =============================================================================
# The same-key backstop (PL-77): one key, two titles, two works
# =============================================================================

def _noller(key, title, *, year="2026", doi=None, abstract=None, importance="Medium"):
    lines = [f"@article{{{key},", "  author = {Noller, Jakob},",
             f"  title = {{{title}}},", f"  year = {{{year}}},"]
    if doi:
        lines.append(f"  doi = {{{doi}}},")
    if abstract:
        lines.append(f"  abstract = {{{abstract}}},")
    lines.append(f"  keywords = {{topic, {importance}}}")
    return "\n".join(lines) + "\n}\n"


def _split_key(key, title):
    from bib_build import suffixed_key
    from bib_identity import title_key
    return suffixed_key(key, title_key(title))


def test_same_key_two_titles_kept_apart():
    """Noller 2026: "Extended Judgment" and "Extended Virtues" share the key
    `noller2026extended` across two domains. Both survive; the incoming one
    is re-keyed with the 6-hex identity suffix, and the refusal is recorded
    and printed, not merged."""
    from pybtex.database import parse_string
    from dedupe_bib import dedupe_entries, render_bib
    a = _noller("noller2026extended", "Extended Judgment")
    b = _noller("noller2026extended", "Extended Virtues")
    lines = []
    outcome = dedupe_entries([("literature-domain-1.bib", a), ("literature-domain-2.bib", b)],
                             out=lines.append, err=lines.append)
    new = _split_key("noller2026extended", "Extended Virtues")
    assert list(outcome.seen) == ["noller2026extended", new]
    assert "Extended Judgment" in outcome.seen["noller2026extended"]
    assert outcome.seen[new].startswith(f"@article{{{new},")
    assert "Extended Virtues" in outcome.seen[new]
    assert outcome.refused == [(("literature-domain-2.bib", "noller2026extended"), new)]
    assert outcome.events == [] and outcome.duplicates == [] and outcome.remaps == {}
    # The identity keeps the ORIGINAL key: attestations and captures are
    # looked up by (source, key).
    assert outcome.origin[new] == ("literature-domain-2.bib", "noller2026extended")
    assert outcome.survivor_of == {
        ("literature-domain-1.bib", "noller2026extended"): ("literature-domain-1.bib", "noller2026extended"),
        ("literature-domain-2.bib", "noller2026extended"): ("literature-domain-2.bib", "noller2026extended"),
    }
    assert (f"  [DEDUPE-KEY-REFUSED] 'noller2026extended' names two works: "
            f"'literature-domain-2.bib' kept as '{new}'") in lines
    db = parse_string(render_bib(outcome), "bibtex")
    assert set(db.entries.keys()) == {"noller2026extended", new}


def test_a_b_b_gives_two_entries():
    """A, B, B': the third copy is compared against every survivor under the
    key and merges into the re-keyed B, whose header stays the new key even
    when the incoming copy wins the merge."""
    from pybtex.database import parse_string
    from dedupe_bib import dedupe_entries, render_bib
    a = _noller("noller2026extended", "Extended Judgment")
    b = _noller("noller2026extended", "Extended Virtues")
    b2 = _noller("noller2026extended", "Extended Virtues",
                 abstract="An abstract long enough for the third copy to win the merge.")
    lines = []
    outcome = dedupe_entries([("d1.bib", a), ("d2.bib", b), ("d3.bib", b2)],
                             out=lines.append, err=lines.append)
    new = _split_key("noller2026extended", "Extended Virtues")
    assert list(outcome.seen) == ["noller2026extended", new]
    assert outcome.seen[new].startswith(f"@article{{{new},")
    assert "third copy" in outcome.seen[new]
    assert outcome.events == [("key", ("d3.bib", "noller2026extended"),
                               ("d2.bib", "noller2026extended"),
                               "preferred entry with abstract")]
    assert outcome.origin[new] == ("d3.bib", "noller2026extended")
    assert outcome.survivor_of[("d2.bib", "noller2026extended")] == ("d3.bib", "noller2026extended")
    assert outcome.refused == [(("d2.bib", "noller2026extended"), new)]
    db = parse_string(render_bib(outcome), "bibtex")
    assert set(db.entries.keys()) == {"noller2026extended", new}


def test_a_b_a_merges_the_third_copy_into_the_first():
    from dedupe_bib import dedupe_entries
    a = _noller("noller2026extended", "Extended Judgment")
    b = _noller("noller2026extended", "Extended Virtues")
    a2 = _noller("noller2026extended", "Extended Judgment", importance="High")
    lines = []
    outcome = dedupe_entries([("d1.bib", a), ("d2.bib", b), ("d3.bib", a2)],
                             out=lines.append, err=lines.append)
    new = _split_key("noller2026extended", "Extended Virtues")
    assert list(outcome.seen) == ["noller2026extended", new]
    assert "High" in outcome.seen["noller2026extended"]
    assert outcome.duplicates == ["noller2026extended"]


def test_occupied_replacement_key_lengthens():
    """When the 6-hex key is already taken (compared case-insensitively),
    the re-key takes 12 hex digits."""
    from bib_build import suffixed_key
    from bib_identity import title_key
    from dedupe_bib import dedupe_entries
    six = _split_key("noller2026extended", "Extended Virtues")
    squatter = _noller(six.upper(), "Something Else Entirely")
    a = _noller("noller2026extended", "Extended Judgment")
    b = _noller("noller2026extended", "Extended Virtues")
    lines = []
    outcome = dedupe_entries([("d0.bib", squatter), ("d1.bib", a), ("d2.bib", b)],
                             out=lines.append, err=lines.append)
    twelve = suffixed_key("noller2026extended", title_key("Extended Virtues"), digits=12)
    assert len(twelve) == len("noller2026extended") + 12
    assert list(outcome.seen) == [six.upper(), "noller2026extended", twelve]
    assert outcome.refused == [(("d2.bib", "noller2026extended"), twelve)]


def test_same_title_two_editions_still_merge():
    """Documented: a narrow backstop. Two entries under one key with one
    title still merge, even when they carry two different DOIs (two
    editions)."""
    from dedupe_bib import dedupe_entries
    a = _noller("noller2026extended", "Extended Judgment", doi="10.1/first")
    b = _noller("noller2026extended", "Extended Judgment", doi="10.1/second")
    lines = []
    outcome = dedupe_entries([("d1.bib", a), ("d2.bib", b)],
                             out=lines.append, err=lines.append)
    assert list(outcome.seen) == ["noller2026extended"]
    assert outcome.refused == []


def test_subtitle_variant_merges():
    from dedupe_bib import dedupe_entries
    a = _noller("noller2026extended", "Extended Judgment")
    b = _noller("noller2026extended", "Extended Judgment: A Defence")
    lines = []
    outcome = dedupe_entries([("d1.bib", a), ("d2.bib", b)],
                             out=lines.append, err=lines.append)
    assert list(outcome.seen) == ["noller2026extended"]
    assert outcome.refused == []


def test_a_missing_title_still_merges():
    from dedupe_bib import dedupe_entries
    a = _noller("noller2026extended", "Extended Judgment")
    b = _noller("noller2026extended", "").replace("  title = {},\n", "")
    lines = []
    outcome = dedupe_entries([("d1.bib", a), ("d2.bib", b)],
                             out=lines.append, err=lines.append)
    assert list(outcome.seen) == ["noller2026extended"] and outcome.refused == []


def test_one_source_same_key_keeps_todays_merge():
    """Within one source a key is unique by contract; a refusal needs two
    identities, so a same-source pair merges as before."""
    from dedupe_bib import dedupe_entries
    a = _noller("noller2026extended", "Extended Judgment")
    b = _noller("noller2026extended", "Extended Virtues")
    lines = []
    outcome = dedupe_entries([("d1.bib", a + "\n" + b)], out=lines.append, err=lines.append)
    assert list(outcome.seen) == ["noller2026extended"] and outcome.refused == []


def test_equal_dois_merge_whatever_the_titles():
    """Guard 2: one key and one DOI is one work (a truncated or variant
    title, as irani2013turkopticon: "Turkopticon" against its full title)."""
    from dedupe_bib import dedupe_entries
    a = _noller("noller2026extended", "Extended Judgment", doi="10.1/same")
    b = _noller("noller2026extended", "Extended Virtues", doi="https://doi.org/10.1/SAME")
    lines = []
    outcome = dedupe_entries([("d1.bib", a), ("d2.bib", b)],
                             out=lines.append, err=lines.append)
    assert list(outcome.seen) == ["noller2026extended"] and outcome.refused == []


def test_different_dois_with_two_titles_are_refused():
    from dedupe_bib import dedupe_entries
    a = _noller("noller2026extended", "Extended Judgment", doi="10.1/one")
    b = _noller("noller2026extended", "Extended Virtues", doi="10.1/two")
    lines = []
    outcome = dedupe_entries([("d1.bib", a), ("d2.bib", b)],
                             out=lines.append, err=lines.append)
    assert len(outcome.seen) == 2 and len(outcome.refused) == 1


@pytest.mark.parametrize("variant", [
    "Toward a {P}sychology of {H}uman {A}gency",
    "Toward a \\emph{Psychology} of Human Agency",
    "{Toward a Psychology of Human Agency}",
])
def test_a_latex_variant_of_one_title_merges(variant):
    """Guard 1: titles are compared decoded (clean_bibtex_str), so a brace
    or \\emph variant of one title is one title (bandura2006psychology)."""
    from dedupe_bib import dedupe_entries
    a = _noller("noller2026extended", "Toward a Psychology of Human Agency")
    b = _noller("noller2026extended", variant)
    lines = []
    outcome = dedupe_entries([("d1.bib", a), ("d2.bib", b)],
                             out=lines.append, err=lines.append)
    assert list(outcome.seen) == ["noller2026extended"] and outcome.refused == []


def test_same_key_two_works_predicate():
    from dedupe_bib import same_key_two_works
    j = _noller("k", "Extended Judgment")
    assert same_key_two_works(j, _noller("k", "Extended Virtues"))
    assert not same_key_two_works(j, _noller("k", "{Extended} {Judgment}"))
    assert not same_key_two_works(j, _noller("k", "Extended Judgment: A Defence"))
    assert not same_key_two_works(j, "@article{k, not bibtex")


def test_the_cli_prints_the_refusal_and_parse_dedupe_reads_it(tmp_path):
    import pipeline_parse
    a = tmp_path / "literature-domain-1.bib"
    b = tmp_path / "literature-domain-2.bib"
    a.write_text(_noller("noller2026extended", "Extended Judgment"), encoding="utf-8")
    b.write_text(_noller("noller2026extended", "Extended Virtues"), encoding="utf-8")
    out = tmp_path / "out.bib"
    proc = subprocess.run([sys.executable, str(SCRIPT_PATH), str(out), str(a), str(b)],
                          capture_output=True, text=True, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr
    res = pipeline_parse.parse_dedupe(proc.returncode, proc.stdout, proc.stderr)
    new = _split_key("noller2026extended", "Extended Virtues")
    assert res["status"] == "ok"
    assert res["key_refused"] == [["literature-domain-2.bib", "noller2026extended", new]]
    assert res["removed"] == 0


def test_parse_dedupe_crashes_on_a_malformed_refusal_line():
    import pipeline_parse
    out = "  [DEDUPE-KEY-REFUSED] something else\n  No duplicates found\n"
    assert pipeline_parse.parse_dedupe(0, out, "")["status"] == "crashed"


# ---------------------------------------------------------------- page pass (PL-91)


def _page(key, title, doi=None):
    extra = f"  doi = {{{doi}}},\n" if doi else ""
    return f"@misc{{{key},\n  title = {{{title}}},\n{extra}}}\n"


def _page_run(entries, pages):
    """`pages`: per entry `(own, final)` URL sets, or None (no page)."""
    import dedupe_bib as db
    chunks = [(f"s{i}", text) for i, text in enumerate(entries)]
    ids = {(f"s{i}", re.match(r"@\w+\{([^,]+),", t).group(1)): (frozenset(p[0]), frozenset(p[1]))
           for i, (t, p) in enumerate(zip(entries, pages)) if p is not None}
    return db.dedupe_entries(chunks, pages=ids, out=lambda _l: None, err=lambda _l: None)


def test_page_pass_joins_one_url_and_one_title():
    out = _page_run([_page("a", "A Page"), _page("b", "A page")], [({"u1"}, ()), ({"u1"}, ())])
    assert list(out.seen) == ["a"] and [e[0] for e in out.events] == ["page"]
    assert out.remaps == {"b": "a"}


def test_page_pass_is_off_without_pages():
    import dedupe_bib as db
    out = db.dedupe_entries([("s0", _page("a", "A Page")), ("s1", _page("b", "A Page"))],
                            out=lambda _l: None, err=lambda _l: None)
    assert list(out.seen) == ["a", "b"]


def test_page_pass_needs_one_exact_title_and_no_two_dois():
    one = [({"u1"}, ()), ({"u1"}, ())]
    assert len(_page_run([_page("a", "Moral Luck"), _page("b", "Free Will")], one).seen) == 2
    # A subtitle is not one title here: a short title could bridge two works.
    assert len(_page_run([_page("a", "Moral Luck"), _page("b", "Moral Luck: A Defense")],
                         one).seen) == 2
    assert len(_page_run([_page("a", "A Page", "10.1/x"), _page("b", "A Page", "10.1/y")],
                         one).seen) == 2
    # A record with no page, or no title, is no page.
    assert len(_page_run([_page("a", "A Page"), _page("b", "A Page")],
                         [({"u1"}, ()), None]).seen) == 2
    assert len(_page_run([_page("a", ""), _page("b", "")], one).seen) == 2


def test_page_pass_two_final_urls_alone_never_link():
    """Two documents a paywall or a login wall sends to one landing page."""
    out = _page_run([_page("a", "Sign in"), _page("b", "Sign in")],
                    [({"u1"}, {"login"}), ({"u2"}, {"login"})])
    assert list(out.seen) == ["a", "b"]


def test_page_pass_redirect_to_a_records_own_url_links():
    out = _page_run([_page("a", "A Page"), _page("b", "A Page"), _page("c", "A Page")],
                    [({"old"}, {"new"}), ({"new"}, {"new"}), ({"old"}, {"new"})])
    assert list(out.seen) == ["a"]
    assert out.survivor_of[("s2", "c")] == ("s0", "a")
    # Two old addresses that link only through the page's own record are
    # not settled: joined none (the final dedupe still can, by title).
    out = _page_run([_page("a", "A Page"), _page("b", "A Page"), _page("c", "A Page")],
                    [({"old"}, {"new"}), ({"new"}, {"new"}), ({"older"}, {"new"})])
    assert list(out.seen) == ["a", "b", "c"]


@pytest.mark.parametrize("order", [(0, 1, 2), (1, 0, 2), (2, 0, 1), (0, 2, 1)])
def test_page_pass_an_entry_matching_two_groups_joins_neither(order):
    """B links to A (DOI X) and to C (DOI Y): which work it is is not
    settled, and the input order must not settle it."""
    entries = [_page("a", "A Page", "10.1/x"), _page("c", "A Page", "10.1/y"),
               _page("b", "A Page")]
    pages = [({"u1"}, ()), ({"u2"}, ()), ({"u1", "u2"}, ())]
    out = _page_run([entries[i] for i in order], [pages[i] for i in order])
    assert sorted(out.seen) == ["a", "b", "c"] and out.events == []


def test_page_pass_ignores_a_page_absorbed_by_an_earlier_pass():
    """An API entry that absorbed a web record by DOI is no page: its title
    may not be the page's."""
    out = _page_run([_page("api", "A Page", "10.1/x"), _page("web", "A Page", "10.1/x"),
                     _page("web2", "A Page")],
                    [None, ({"u1"}, ()), ({"u1"}, ())])
    survivors = set(out.seen)
    assert "web2" in survivors or out.survivor_of[("s2", "web2")][1] != "api"


def test_page_pass_a_hub_record_cannot_chain_two_redirects():
    """A and C both end on the login page; B was fetched at the login page
    itself. A-B and B-C link, A-C does not: the group joins none."""
    out = _page_run([_page("a", "Sign in"), _page("b", "Sign in"), _page("c", "Sign in")],
                    [({"u1"}, {"login"}), ({"login"}, {"login"}), ({"u2"}, {"login"})])
    assert list(out.seen) == ["a", "b", "c"] and out.events == []


def test_page_pass_two_years_are_two_works():
    a = "@misc{a,\n  title = {Annual Report},\n  year = {2023},\n}\n"
    b = "@misc{b,\n  title = {Annual Report},\n  year = {2024},\n}\n"
    out = _page_run([a, b], [({"u1"}, ()), ({"u1"}, ())])
    assert list(out.seen) == ["a", "b"]
    # One year and none is no conflict.
    c = "@misc{c,\n  title = {Annual Report},\n}\n"
    assert list(_page_run([a, c], [({"u1"}, ()), ({"u1"}, ())]).seen) == ["a"]


def test_page_pass_title_is_read_decoded_from_latex():
    out = _page_run([_page("a", "Caf\\'e Philosophy"), _page("b", "Café Philosophy")],
                    [({"u1"}, ()), ({"u1"}, ())])
    assert list(out.seen) == ["a"]


# --- a preprint and its published version (PL-102) ---------------------------

def _kay(key, doi, *, journal="", volume="", importance="High"):
    extra = (f"  journal = {{{journal}}},\n" if journal else "") \
        + (f"  volume = {{{volume}}},\n" if volume else "")
    return (f"@article{{{key},\n  author = {{Kay, Jackie and Kasirzadeh, Atoosa}},\n"
            f"  title = {{Epistemic Injustice in Generative AI}},\n  year = {{2024}},\n"
            f"{extra}  doi = {{{doi}}},\n  abstract = {{An abstract.}},\n"
            f"  keywords = {{{importance}}}\n}}\n")


def test_an_arxiv_preprint_and_its_published_version_are_one_work():
    """Same title, year and first author; one arXiv DOI, one publisher DOI.
    Seen 2026-12-06: delivered as Kay 2024a and 2024b."""
    from dedupe_bib import dedupe_entries
    pre = _kay("kay2024pre", "10.48550/arxiv.2408.11441")
    pub = _kay("kay2024pub", "10.1609/aies.v7i1.31671", journal="Proceedings of AIES", volume="7")
    lines = []
    outcome = dedupe_entries([("d1.bib", pre), ("d2.bib", pub)],
                             out=lines.append, err=lines.append)
    assert list(outcome.seen) == ["kay2024pub"]
    survivor = outcome.seen["kay2024pub"]
    assert "10.1609/aies.v7i1.31671" in survivor and "arxiv" not in survivor.lower()


def test_the_published_version_wins_whichever_comes_first():
    from dedupe_bib import dedupe_entries
    pre = _kay("kay2024pre", "10.48550/arxiv.2408.11441")
    pub = _kay("kay2024pub", "10.1609/aies.v7i1.31671", importance="Low")
    for order in ([("d1.bib", pre), ("d2.bib", pub)], [("d1.bib", pub), ("d2.bib", pre)]):
        lines = []
        outcome = dedupe_entries(order, out=lines.append, err=lines.append)
        assert list(outcome.seen) == ["kay2024pub"]
        assert "High" in outcome.seen["kay2024pub"]  # the preprint's rating is kept


def test_an_ssrn_preprint_joins_its_published_version():
    from dedupe_bib import dedupe_entries
    pre = _kay("kay2024pre", "10.2139/ssrn.4567890")
    pub = _kay("kay2024pub", "10.1609/aies.v7i1.31671")
    outcome = dedupe_entries([("d1.bib", pre), ("d2.bib", pub)], out=lambda s: None,
                             err=lambda s: None)
    assert list(outcome.seen) == ["kay2024pub"]


@pytest.mark.parametrize("a, b", [
    ("10.1609/one", "10.1145/two"),                                  # two publisher DOIs
    ("10.48550/arxiv.2408.11441", "10.48550/arxiv.2408.99999"),       # two preprints
])
def test_two_dois_of_one_kind_still_keep_two_works(a, b):
    from dedupe_bib import dedupe_entries
    outcome = dedupe_entries([("d1.bib", _kay("kay2024a", a)), ("d2.bib", _kay("kay2024b", b))],
                             out=lambda s: None, err=lambda s: None)
    assert len(outcome.seen) == 2


def test_a_second_publisher_doi_does_not_join_a_joined_pair():
    """The joined group holds a preprint and a publisher DOI; a copy with
    ANOTHER publisher DOI is another work, the published copy again is not."""
    from dedupe_bib import dedupe_entries
    pre = _kay("kay2024pre", "10.48550/arxiv.2408.11441")
    pub = _kay("kay2024pub", "10.1609/aies.v7i1.31671")
    other = _kay("kay2024other", "10.1145/3687062")
    again = _kay("kay2024again", "10.1609/aies.v7i1.31671")
    outcome = dedupe_entries([("a.bib", pre), ("b.bib", pub), ("c.bib", other), ("d.bib", again)],
                             out=lambda s: None, err=lambda s: None)
    assert sorted(outcome.seen) == ["kay2024other", "kay2024pub"]


# --- an unrated merge says so (PL-105) ----------------------------------------

def test_a_merge_of_two_unrated_entries_does_not_call_them_low():
    """Merge runs before the annotator rates any work: its events read
    "kept existing (Low)" for all 35 joins of one run."""
    from dedupe_bib import merge_entries
    a = "@article{a,\n  title = {T},\n  year = {2020}\n}\n"
    b = "@article{b,\n  title = {T},\n  year = {2020}\n}\n"
    _merged, reason, winner = merge_entries(a, b)
    assert winner == 1 and reason == "kept existing (not rated)"
    rated = "@article{a,\n  title = {T},\n  year = {2020},\n  keywords = {Low}\n}\n"
    assert merge_entries(rated, b)[1] == "kept existing (Low)"


def test_a_preprint_with_other_coauthors_stays_another_work():
    """Same title, year and first author, an arXiv DOI and a publisher DOI,
    but other co-authors: two papers (review of PL-102)."""
    from dedupe_bib import dedupe_entries
    pre = _kay("kay2024pre", "10.48550/arxiv.2408.11441").replace(
        "Kay, Jackie and Kasirzadeh, Atoosa", "Kay, Jackie and Patel, Priya")
    pub = _kay("kay2024pub", "10.1609/aies.v7i1.31671")
    outcome = dedupe_entries([("d1.bib", pre), ("d2.bib", pub)], out=lambda s: None,
                             err=lambda s: None)
    assert len(outcome.seen) == 2


def test_the_preprints_venue_and_pages_never_reach_the_published_entry():
    from dedupe_bib import dedupe_entries
    pre = _kay("kay2024pre", "10.48550/arxiv.2408.11441", journal="arXiv", volume="1")
    pre = pre.replace("  abstract =", "  pages = {1--20},\n  url = {https://arxiv.org/abs/2408.11441},\n  abstract =")
    pub = _kay("kay2024pub", "10.1609/aies.v7i1.31671").replace("  abstract = {An abstract.},\n", "")
    outcome = dedupe_entries([("d1.bib", pre), ("d2.bib", pub)], out=lambda s: None,
                             err=lambda s: None)
    survivor = outcome.seen["kay2024pub"]
    for field in ("journal", "volume", "pages", "url"):
        assert f"  {field} =" not in survivor, field
    assert "An abstract." in survivor   # version-free fields still cross


def test_an_osf_preprint_is_a_preprint():
    from dedupe_bib import dedupe_entries
    pre = _kay("kay2024pre", "10.31219/osf.io/abc12")
    pub = _kay("kay2024pub", "10.1609/aies.v7i1.31671")
    outcome = dedupe_entries([("d1.bib", pre), ("d2.bib", pub)], out=lambda s: None,
                             err=lambda s: None)
    assert list(outcome.seen) == ["kay2024pub"]


def test_a_keyword_that_contains_low_is_no_rating():
    from dedupe_bib import merge_entries
    a = "@article{a,\n  title = {T},\n  year = {2020},\n  keywords = {Low-Resource NLP}\n}\n"
    b = "@article{b,\n  title = {T},\n  year = {2020}\n}\n"
    assert merge_entries(a, b)[1] == "kept existing (not rated)"


def test_a_doi_less_winner_cannot_carry_a_preprint_to_another_works_publisher():
    """Round-2 review: the roster check read the survivor's text, which a
    DOI-less winner rewrites while the group keeps the preprint's DOI."""
    from dedupe_bib import dedupe_entries
    pre = _kay("kpre", "10.48550/arxiv.2408.11441").replace(
        "Kay, Jackie and Kasirzadeh, Atoosa", "Kay, Jackie and Patel, Priya").replace(
        "  abstract = {An abstract.},\n", "")   # so the DOI-less copy wins and drifts
    nodoi = _kay("knodoi", "x").replace("  doi = {x},\n", "")
    pub = _kay("kpub", "10.1609/aies.v7i1.31671").replace("  abstract = {An abstract.},\n", "")
    outcome = dedupe_entries([("a.bib", pre), ("b.bib", nodoi), ("c.bib", pub)],
                             out=lambda s: None, err=lambda s: None)
    assert len(outcome.seen) == 2
    assert any("10.1609/aies.v7i1.31671" in t for t in outcome.seen.values())
