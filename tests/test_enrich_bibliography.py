"""
Tests for enrich_bibliography.py (bibliography enrichment driver).

Tests cover:
- BibTeX parsing
- Abstract field detection
- Entry modification
- INCOMPLETE flag handling
- Batch processing
"""

import json
import pathlib
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

import sys
sys.path.insert(0, str(Path(__file__).parent.parent / "skills" / "literature-review" / "scripts"))

import enrich_bibliography as eb  # noqa: E402


# =============================================================================
# Sample BibTeX Data
# =============================================================================

SAMPLE_ENTRY_NO_ABSTRACT = """@article{frankfurt1971freedom,
  author = {Frankfurt, Harry G.},
  title = {Freedom of the Will and the Concept of a Person},
  journal = {The Journal of Philosophy},
  year = {1971},
  doi = {10.2307/2024717},
  keywords = {free-will, compatibilism, High},
}"""

SAMPLE_ENTRY_WITH_ABSTRACT = """@article{wolf1990freedom,
  author = {Wolf, Susan},
  title = {Freedom Within Reason},
  journal = {Philosophy and Phenomenological Research},
  year = {1990},
  doi = {10.2307/2107766},
  abstract = {This paper argues that freedom requires the ability to act in accordance with reason.},
  keywords = {free-will, reason, Medium},
}"""

SAMPLE_ENTRY_INCOMPLETE = """@article{test2020paper,
  author = {Test, Author},
  title = {A Test Paper},
  year = {2020},
  keywords = {testing, INCOMPLETE, no-abstract},
}"""

SAMPLE_COMMENT = """@comment{
  DOMAIN: Testing Domain
  NOTABLE_GAPS: None identified
}"""

# A @book entry with no abstract and High importance: after the main pass
# marks it INCOMPLETE (resolve_abstract_for_entry finds nothing), it is a
# candidate for the NDPR enrichment pass.
SAMPLE_BOOK_INCOMPLETE_HIGH = """@book{parfit1984reasons,
  author = {Parfit, Derek},
  title = {Reasons and Persons},
  publisher = {Oxford University Press},
  year = {1984},
  keywords = {personal-identity, ethics, High},
}"""


# =============================================================================
# Parsing Tests
# =============================================================================

class TestBibTeXParsing:
    """Tests for BibTeX parsing functionality."""

    def test_parse_basic_entry(self):
        """Should parse basic BibTeX entry."""
        import enrich_bibliography

        entries = enrich_bibliography.parse_bibtex_entries(SAMPLE_ENTRY_NO_ABSTRACT)

        assert len(entries) == 1
        assert entries[0]['entry_type'] == 'article'
        assert entries[0]['key'] == 'frankfurt1971freedom'
        assert entries[0]['fields']['author'] == 'Frankfurt, Harry G.'
        assert entries[0]['fields']['year'] == '1971'

    def test_parse_entry_with_abstract(self):
        """Should parse entry with abstract."""
        import enrich_bibliography

        entries = enrich_bibliography.parse_bibtex_entries(SAMPLE_ENTRY_WITH_ABSTRACT)

        assert len(entries) == 1
        assert 'abstract' in entries[0]['fields']
        assert 'reason' in entries[0]['fields']['abstract']

    def test_parse_multiple_entries(self):
        """Should parse multiple entries."""
        import enrich_bibliography

        content = f"{SAMPLE_ENTRY_NO_ABSTRACT}\n\n{SAMPLE_ENTRY_WITH_ABSTRACT}"
        entries = enrich_bibliography.parse_bibtex_entries(content)

        assert len(entries) == 2

    def test_parse_comment_entry(self):
        """Should parse @comment entries."""
        import enrich_bibliography

        entries = enrich_bibliography.parse_bibtex_entries(SAMPLE_COMMENT)

        assert len(entries) == 1
        assert entries[0]['entry_type'] == 'comment'

    def test_parse_bom_prefixed_first_entry(self):
        """A UTF-8 BOM survives read_text(encoding='utf-8') as U+FEFF, and
        `str.lstrip()` does NOT strip it (Cf, not whitespace) -- so the
        line-anchored splitter's first chunk began with the BOM, failed
        `startswith('@')` and the first entry was silently DROPPED. Both
        entries must parse, with the right keys."""
        import enrich_bibliography

        content = ("\ufeff" + SAMPLE_ENTRY_NO_ABSTRACT + "\n\n"
                   + SAMPLE_ENTRY_WITH_ABSTRACT)
        entries = enrich_bibliography.parse_bibtex_entries(content)

        assert [e['key'] for e in entries] == [
            'frankfurt1971freedom', 'wolf1990freedom']


ENTRY_WITH_AT_IN_KEYWORDS = """@misc{riggs2003understanding,
  author = {Riggs, Wayne D.},
  title = {Understanding Virtue and the Virtue of Understanding},
  year = {2003},
  keywords = {understanding, Medium, METADATA\\_CLEANED: booktitle, type:@incollection->@misc}
}"""


def test_entry_with_interior_at_not_truncated():
    """An @ inside a field value must not split the entry (production
    reproducer: the cleaner's type-demotion marker). The raw text must stay
    brace-balanced and the fields after the @ must still parse."""
    from enrich_bibliography import parse_bibtex_entries
    entries = parse_bibtex_entries(ENTRY_WITH_AT_IN_KEYWORDS)
    assert len(entries) == 1
    e = entries[0]
    assert e["key"] == "riggs2003understanding"
    assert e["raw"].count("{") == e["raw"].count("}")
    assert "type:@incollection->@misc" in e["fields"]["keywords"]


def test_two_entries_with_interior_at_split_correctly():
    content = ENTRY_WITH_AT_IN_KEYWORDS + "\n\n" + """@article{smith2020,
  author = {Smith, Jane},
  title = {A Title},
  year = {2020},
}"""
    from enrich_bibliography import parse_bibtex_entries
    entries = parse_bibtex_entries(content)
    assert [e["key"] for e in entries] == ["riggs2003understanding", "smith2020"]
    assert entries[0]["raw"].count("{") == entries[0]["raw"].count("}")


def test_crlf_line_endings_still_split():
    """CRLF content: \\r precedes \\n, so the char after each \\n is the
    next line's first char and line-anchored splitting works; pinned
    because the opposite is plausible."""
    from enrich_bibliography import parse_bibtex_entries
    content = ("@article{a2020,\r\n  author = {A, B},\r\n  title = {T},\r\n"
               "  year = {2020},\r\n}\r\n\r\n"
               "@article{b2021,\r\n  author = {C, D},\r\n  title = {U},\r\n"
               "  year = {2021},\r\n}\r\n")
    assert [e["key"] for e in parse_bibtex_entries(content)] == ["a2020", "b2021"]


QUOTED_FIELDS_ENTRY = """@article{hardwig1985epistemic,
    sep_context = {Cited in 'testimony' entry: "some quoted prose"},
    author = "Hardwig, John",
    title = "Epistemic Dependence",
    journal = "The Journal of Philosophy",
    year = "1985",
    doi = "10.2307/2026523",
    keywords = {autonomy, High, EVIDENCE-CONTEXT}
}"""


def test_quoted_fields_are_parsed():
    """pybtex's Writer emits field = "value" on round-trip (CLAUDE.md);
    the cleaner round-trips domain bibs, so enrichment must read both
    forms. Production: every quoted title was invisible and the whole
    domain enriched nothing."""
    from enrich_bibliography import parse_bibtex_entries
    e = parse_bibtex_entries(QUOTED_FIELDS_ENTRY)[0]
    assert e["fields"]["title"] == "Epistemic Dependence"
    assert e["fields"]["doi"] == "10.2307/2026523"
    assert e["fields"]["author"] == "Hardwig, John"
    # braced fields still work alongside
    assert "EVIDENCE-CONTEXT" in e["fields"]["keywords"]


def test_multiline_quoted_field_parsed():
    entry = '@book{k2003,\n  author = "Kvanvig,\n    Jonathan",\n  title = "The Value of Knowledge",\n  year = "2003",\n}'
    from enrich_bibliography import parse_bibtex_entries
    e = parse_bibtex_entries(entry)[0]
    assert "Jonathan" in e["fields"]["author"]


def test_two_level_nested_and_bare_values_are_parsed():
    """parse_bibtex_entries carried its own copy of the one-level-nesting
    regex and dropped the same 39 fields over the corpus as the barrier's
    parser did (22 author, 11 title, 4 bare year, 2 journal) -- an accented
    first author made the entry look author-less to the abstract lookup. It
    now reads through bib_fields, the one owner of raw-text field location."""
    from enrich_bibliography import parse_bibtex_entries
    entry = ("@article{bonnefon2019trolley,\n"
             "  author = {Bonnefon, Jean-Fran{\\c{c}}ois and Shariff, Azim},\n"
             "  title = {The Trolley, the Bull Bar, and Why Engineers Should Care},\n"
             "  journal = {Studia Universitatis Babe{\\c{s}}-Bolyai Philosophia},\n"
             "  year = 2019\n}")
    e = parse_bibtex_entries(entry)[0]
    assert e["fields"]["author"] == "Bonnefon, Jean-Fran{\\c{c}}ois and Shariff, Azim"
    assert e["fields"]["journal"] == "Studia Universitatis Babe{\\c{s}}-Bolyai Philosophia"
    assert e["fields"]["year"] == "2019"
    assert e["fields"]["title"].startswith("The Trolley")


class TestKeywordEditsOnNestedValues:
    """add/remove_keyword_from_entry located the keywords value with a regex
    whose braced alternative was `[^{}]*` -- NO nesting. When it missed,
    add_keyword_to_entry fell through to add_field_to_entry, which REPLACED
    the whole value: `{on {K}alon, High}` became `{INCOMPLETE}`, topic tags
    and importance gone, and the result is a valid entry pybtex accepts, so
    no gate could catch it. Both editors now locate the value through
    bib_fields, the same scanner the readers use."""

    NESTED = "@article{k,\n  title = {T},\n  keywords = {on {K}alon, {\\'{e}}thics, High}\n}"

    def test_add_keyword_preserves_every_existing_token(self):
        from enrich_bibliography import add_keyword_to_entry
        out = add_keyword_to_entry(self.NESTED, "INCOMPLETE")
        assert out.count("keywords =") == 1
        assert "keywords = {on {K}alon, {\\'{e}}thics, High, INCOMPLETE}" in out

    def test_add_existing_keyword_is_a_noop(self):
        from enrich_bibliography import add_keyword_to_entry
        assert add_keyword_to_entry(self.NESTED, "High") == self.NESTED

    def test_remove_keyword_preserves_the_other_tokens(self):
        from enrich_bibliography import remove_keyword_from_entry
        out = remove_keyword_from_entry(self.NESTED, "High")
        assert "keywords = {on {K}alon, {\\'{e}}thics}" in out
        assert "title = {T}" in out

    def test_remove_last_keyword_removes_the_field_and_its_comma(self):
        from enrich_bibliography import remove_keyword_from_entry
        entry = "@article{k,\n  keywords = {on {K}alon},\n  title = {T}\n}"
        out = remove_keyword_from_entry(entry, "on {K}alon")
        assert out == "@article{k,\n  title = {T}\n}"

    def test_remove_last_keyword_when_field_is_last_leaves_no_dangling_comma(self):
        from enrich_bibliography import remove_keyword_from_entry
        entry = "@article{k,\n  title = {T},\n  keywords = {on {K}alon}\n}"
        out = remove_keyword_from_entry(entry, "on {K}alon")
        from pybtex.database import parse_string
        parse_string(out, "bibtex")
        assert "keywords" not in out
        assert "title = {T}" in out

    def test_quoted_keywords_value_is_edited_in_place(self):
        from enrich_bibliography import add_keyword_to_entry
        entry = '@article{k,\n  keywords = "tag, High",\n  title = {T}\n}'
        out = add_keyword_to_entry(entry, "INCOMPLETE")
        assert "keywords = {tag, High, INCOMPLETE}" in out
        assert '"' not in out

    def test_no_keywords_field_still_inserts_one(self):
        from enrich_bibliography import add_keyword_to_entry
        out = add_keyword_to_entry("@article{k,\n  title = {T}\n}", "INCOMPLETE")
        assert "keywords = {INCOMPLETE}" in out

    def test_ndpr_candidate_check_is_case_insensitive_on_incomplete(self):
        # The regex it replaced carried re.IGNORECASE; equivalence kept.
        from enrich_bibliography import _is_ndpr_candidate
        assert _is_ndpr_candidate("@book{k,\n  keywords = {ethics, High, Incomplete}\n}")
        assert _is_ndpr_candidate("@book{k,\n  keywords = {on {K}alon, Medium, INCOMPLETE}\n}")
        assert not _is_ndpr_candidate("@book{k,\n  keywords = {ethics, Low, INCOMPLETE}\n}")
        assert not _is_ndpr_candidate("@book{k,\n  keywords = {ethics, High}\n}")
        assert not _is_ndpr_candidate("@book{k,\n  title = {T}\n}")

    def test_enrich_has_no_private_keywords_regex_left(self):
        import enrich_bibliography
        src = pathlib.Path(enrich_bibliography.__file__).read_text(encoding="utf-8")
        assert "_KEYWORDS_FIELD_RE" not in src
        assert "_incomplete_kw_re" not in src

class TestFieldDetection:
    """Tests for field detection helpers."""

    def test_has_abstract_true(self):
        """Should detect existing abstract."""
        import enrich_bibliography

        entries = enrich_bibliography.parse_bibtex_entries(SAMPLE_ENTRY_WITH_ABSTRACT)
        assert enrich_bibliography.has_abstract(entries[0]) is True

    def test_has_abstract_false(self):
        """Should detect missing abstract."""
        import enrich_bibliography

        entries = enrich_bibliography.parse_bibtex_entries(SAMPLE_ENTRY_NO_ABSTRACT)
        assert enrich_bibliography.has_abstract(entries[0]) is False

    def test_is_incomplete_true(self):
        """Should detect INCOMPLETE flag."""
        import enrich_bibliography

        entries = enrich_bibliography.parse_bibtex_entries(SAMPLE_ENTRY_INCOMPLETE)
        assert enrich_bibliography.is_incomplete(entries[0]) is True

    def test_is_incomplete_false(self):
        """Should detect missing INCOMPLETE flag."""
        import enrich_bibliography

        entries = enrich_bibliography.parse_bibtex_entries(SAMPLE_ENTRY_NO_ABSTRACT)
        assert enrich_bibliography.is_incomplete(entries[0]) is False

    def test_get_doi(self):
        """Should extract DOI from entry."""
        import enrich_bibliography

        entries = enrich_bibliography.parse_bibtex_entries(SAMPLE_ENTRY_NO_ABSTRACT)
        doi = enrich_bibliography.get_doi(entries[0])
        assert doi == "10.2307/2024717"

    def test_get_author_last_name(self):
        """Should extract author last name."""
        import enrich_bibliography

        entries = enrich_bibliography.parse_bibtex_entries(SAMPLE_ENTRY_NO_ABSTRACT)
        last_name = enrich_bibliography.get_author_last_name(entries[0])
        assert last_name == "Frankfurt"

    def test_get_year(self):
        """Should extract year from entry."""
        import enrich_bibliography

        entries = enrich_bibliography.parse_bibtex_entries(SAMPLE_ENTRY_NO_ABSTRACT)
        year = enrich_bibliography.get_year(entries[0])
        assert year == 1971


# =============================================================================
# Entry Modification Tests
# =============================================================================

class TestEntryModification:
    """Tests for BibTeX entry modification."""

    def test_add_field_to_entry(self):
        """Should add new field to entry."""
        import enrich_bibliography

        result = enrich_bibliography.add_field_to_entry(
            SAMPLE_ENTRY_NO_ABSTRACT,
            'abstract',
            'This is a test abstract.'
        )

        assert 'abstract = {This is a test abstract.}' in result

    def test_add_field_ensures_preceding_comma(self):
        """Should add comma to the opening line when it lacks one.

        New fields are inserted right after the opening `@type{key,` line
        so it is that line - not the last existing field -
        whose trailing comma is ensured.
        """
        import enrich_bibliography

        entry_no_opening_comma = """@article{test2024
  author = {Test Author},
  title = {Test Title},
  year = {2024},
  keywords = {test, keyword, High}
}"""

        result = enrich_bibliography.add_field_to_entry(
            entry_no_opening_comma,
            'abstract',
            'This is a test abstract.'
        )

        assert 'abstract = {This is a test abstract.}' in result
        # The opening line must now have a trailing comma
        assert '@article{test2024,' in result
        # Validate with pybtex
        from pybtex.database import parse_string
        parse_string(result, bib_format='bibtex')

    def test_add_field_no_double_comma(self):
        """Should not add double comma when preceding field already has one."""
        import enrich_bibliography

        result = enrich_bibliography.add_field_to_entry(
            SAMPLE_ENTRY_NO_ABSTRACT,
            'abstract',
            'Test abstract.'
        )

        assert 'High},,' not in result

    def test_add_keyword_to_entry_new(self):
        """Should add keyword to entry without keywords."""
        import enrich_bibliography

        entry_no_keywords = """@article{test,
  author = {Test},
  title = {Test},
  year = {2020},
}"""

        result = enrich_bibliography.add_keyword_to_entry(
            entry_no_keywords,
            'INCOMPLETE'
        )

        assert 'keywords = {INCOMPLETE}' in result

    def test_add_keyword_to_entry_existing(self):
        """Should append keyword to existing keywords."""
        import enrich_bibliography

        result = enrich_bibliography.add_keyword_to_entry(
            SAMPLE_ENTRY_NO_ABSTRACT,
            'INCOMPLETE'
        )

        assert 'INCOMPLETE' in result
        # Original keywords should still be there
        assert 'free-will' in result

    def test_add_keyword_already_present(self):
        """Should not duplicate existing keyword."""
        import enrich_bibliography

        result = enrich_bibliography.add_keyword_to_entry(
            SAMPLE_ENTRY_INCOMPLETE,
            'INCOMPLETE'
        )

        # Should only have one INCOMPLETE
        assert result.count('INCOMPLETE') == 1

    def test_add_keyword_to_entry_quoted_preserves_existing_tokens(self):
        """Quote-delimited keywords field: appending must preserve every
        existing token (topic tags + importance level), not replace them.

        Regression: the field-existence check only
        matched brace-delimited `keywords = {...}`. A quote-delimited
        field fell through to add_field_to_entry, which REPLACES a field
        wholesale on a hit -- silently destroying all existing tokens and
        leaving only the newly added keyword.
        """
        import enrich_bibliography

        entry_quoted_keywords = """@article{test,
  author = {Test},
  title = {Test},
  year = {2020},
  keywords = "topic-tag, position-tag, High",
}"""

        result = enrich_bibliography.add_keyword_to_entry(
            entry_quoted_keywords,
            'INCOMPLETE'
        )

        assert 'topic-tag' in result
        assert 'position-tag' in result
        assert 'High' in result
        assert 'INCOMPLETE' in result
        assert result.lower().count('keywords') == 1

    def test_remove_keyword_from_entry_quoted_preserves_other_tokens(self):
        """Symmetric fix on the remove path: a quote-delimited keywords
        field must lose only the target keyword, keeping the rest."""
        import enrich_bibliography

        entry_quoted_keywords = """@article{test,
  author = {Test},
  title = {Test},
  year = {2020},
  keywords = "topic-tag, position-tag, INCOMPLETE",
}"""

        result = enrich_bibliography.remove_keyword_from_entry(
            entry_quoted_keywords,
            'INCOMPLETE'
        )

        assert 'INCOMPLETE' not in result
        assert 'topic-tag' in result
        assert 'position-tag' in result
        assert result.lower().count('keywords') == 1


# =============================================================================
# Abstract Resolution Passthrough Tests
# =============================================================================

class TestResolveAbstractForEntry:
    """Tests for resolve_abstract_for_entry parameter passing."""

    @patch("get_abstract.resolve_abstract")
    def test_passes_title_and_author_with_doi(self, mock_resolve):
        """Should pass title and author even when DOI is present."""
        mock_resolve.return_value = ("Abstract", "s2")

        import enrich_bibliography

        entries = enrich_bibliography.parse_bibtex_entries(SAMPLE_ENTRY_NO_ABSTRACT)
        enrich_bibliography.resolve_abstract_for_entry(
            entries[0], None, None, None
        )

        mock_resolve.assert_called_once()
        call_kwargs = mock_resolve.call_args
        assert call_kwargs.kwargs.get("doi") == "10.2307/2024717"
        assert call_kwargs.kwargs.get("title") == "Freedom of the Will and the Concept of a Person"
        assert call_kwargs.kwargs.get("author") == "Frankfurt"

    @patch("get_abstract.resolve_abstract")
    def test_a_latex_escape_in_a_found_abstract_is_decoded(self, mock_resolve):
        """PL-89: the text is written into the bib, which refuses an escape."""
        mock_resolve.return_value = ('Elections in T\\"urkiye.', "s2")

        import enrich_bibliography

        entries = enrich_bibliography.parse_bibtex_entries(SAMPLE_ENTRY_NO_ABSTRACT)
        assert enrich_bibliography.resolve_abstract_for_entry(
            entries[0], None, None, None) == ("Elections in Türkiye.", "s2")


# =============================================================================
# Enrichment Tests
# =============================================================================

class TestEnrichment:
    """Tests for entry enrichment logic."""

    @patch("enrich_bibliography.resolve_abstract_for_entry")
    def test_enrich_entry_success(self, mock_resolve):
        """Should add abstract when found."""
        mock_resolve.return_value = ("This is the resolved abstract.", "openalex")

        import enrich_bibliography

        entries = enrich_bibliography.parse_bibtex_entries(SAMPLE_ENTRY_NO_ABSTRACT)
        enriched_text, was_enriched, source = enrich_bibliography.enrich_entry(
            entries[0], None, None, None
        )

        assert was_enriched is True
        assert source == "openalex"
        assert 'abstract = {' in enriched_text
        assert 'abstract_source = {openalex}' in enriched_text

    @patch("enrich_bibliography.resolve_abstract_for_entry")
    def test_enrich_entry_not_found(self, mock_resolve):
        """Should mark INCOMPLETE when abstract not found."""
        mock_resolve.return_value = (None, None)

        import enrich_bibliography

        entries = enrich_bibliography.parse_bibtex_entries(SAMPLE_ENTRY_NO_ABSTRACT)
        enriched_text, was_enriched, source = enrich_bibliography.enrich_entry(
            entries[0], None, None, None
        )

        assert was_enriched is False
        assert source is None
        assert 'INCOMPLETE' in enriched_text
        assert 'no-abstract' in enriched_text

    def test_enrich_entry_skips_existing_abstract(self):
        """Should skip entries that already have abstract."""
        import enrich_bibliography

        entries = enrich_bibliography.parse_bibtex_entries(SAMPLE_ENTRY_WITH_ABSTRACT)
        enriched_text, was_enriched, source = enrich_bibliography.enrich_entry(
            entries[0], None, None, None
        )

        assert was_enriched is False
        # Original abstract should be preserved
        assert 'accordance with reason' in enriched_text


# =============================================================================
# Batch Processing Tests
# =============================================================================

class TestBatchProcessing:
    """Tests for batch bibliography enrichment."""

    @patch("enrich_bibliography.resolve_abstract_for_entry")
    def test_enrich_bibliography_mixed(self, mock_resolve, tmp_path):
        """Should handle mixed entries correctly."""
        # Return abstract for first call, None for subsequent
        mock_resolve.side_effect = [
            ("Found abstract", "core"),
            (None, None),
        ]

        import enrich_bibliography

        # Create temp input file
        content = f"{SAMPLE_ENTRY_NO_ABSTRACT}\n\n{SAMPLE_ENTRY_INCOMPLETE}"

        input_path = tmp_path / "test.bib"
        input_path.write_text(content, encoding='utf-8')
        output_path = tmp_path / "output.bib"

        stats = enrich_bibliography.enrich_bibliography(
            input_path, output_path, None, None, None
        )

        assert stats['total'] == 2
        assert stats['enriched'] == 1
        assert stats['marked_incomplete'] == 1

        # Check output file
        output_content = output_path.read_text(encoding='utf-8')
        assert 'Found abstract' in output_content
        assert 'abstract_source = {core}' in output_content

    @patch("enrich_bibliography.resolve_abstract_for_entry")
    def test_stats_name_the_incomplete_keys(self, mock_resolve, tmp_path):
        """The Stage 5.5 prose used to send the researcher to grep the bib
        for INCOMPLETE; the summary now names the keys instead."""
        mock_resolve.side_effect = [("Found abstract", "core"), (None, None)]
        import enrich_bibliography
        content = f"{SAMPLE_ENTRY_NO_ABSTRACT}\n\n{SAMPLE_ENTRY_INCOMPLETE}"
        input_path = tmp_path / "test.bib"
        input_path.write_text(content, encoding='utf-8')
        output_path = tmp_path / "output.bib"
        stats = enrich_bibliography.enrich_bibliography(
            input_path, output_path, None, None, None)
        assert stats['marked_incomplete'] == 1
        assert stats['incomplete_keys'] == ["test2020paper"]

    @patch("enrich_bibliography.resolve_abstract_for_entry")
    def test_rerun_relists_an_entry_already_flagged_incomplete(self, mock_resolve, tmp_path):
        """The summary replaces a grep that counted EVERY INCOMPLETE line, so a
        re-run must name entries flagged by the previous run too."""
        mock_resolve.return_value = (None, None)
        import enrich_bibliography
        content = (
            "@article{old2019flag,\n  author = {Roe, Rick},\n  title = {Old},\n"
            "  journal = {J},\n  year = {2019},\n  keywords = {INCOMPLETE, no-abstract},\n}\n"
        )
        input_path = tmp_path / "test.bib"
        input_path.write_text(content, encoding='utf-8')
        output_path = tmp_path / "output.bib"
        stats = enrich_bibliography.enrich_bibliography(
            input_path, output_path, None, None, None)
        assert stats['incomplete_keys'] == ["old2019flag"]

    def test_summary_lines_name_keys_only_when_present(self):
        import enrich_bibliography
        base = {'total': 2, 'already_had_abstract': 0, 'enriched': 1,
                'marked_incomplete': 1, 'sources': {'core': 1},
                'incomplete_keys': ['k1', 'k2']}
        lines = enrich_bibliography.summary_lines(base)
        assert "  INCOMPLETE entries: k1, k2" in lines
        empty = dict(base, marked_incomplete=0, incomplete_keys=[])
        assert not any("INCOMPLETE entries" in l for l in enrich_bibliography.summary_lines(empty))
        # Sources is the other conditional line: nothing enriched, nothing to name.
        nothing = dict(base, enriched=0, sources={})
        assert not any("Sources:" in l for l in enrich_bibliography.summary_lines(nothing))

    def test_main_prints_the_summary_the_prose_reads(self, tmp_path, capsys, monkeypatch):
        """The Stage 5.5 prose replaced a grep with the script's own stdout,
        so the keys and the count must survive main()'s print loop, not just
        summary_lines()."""
        import enrich_bibliography
        stats = {'total': 2, 'already_had_abstract': 0, 'enriched': 1,
                 'marked_incomplete': 1, 'sources': {'core': 1},
                 'incomplete_keys': ['k1', 'k2']}
        monkeypatch.setattr(enrich_bibliography, "enrich_bibliography",
                            lambda *a, **k: stats)
        bib = tmp_path / "literature-domain-1.bib"
        bib.write_text(SAMPLE_ENTRY_NO_ABSTRACT, encoding='utf-8')
        # main() calls find_dotenv(usecwd=True): keep it from walking up into
        # a real .env on the developer's machine.
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(sys, "argv", ["enrich_bibliography.py", str(bib)])
        with pytest.raises(SystemExit) as exc:
            enrich_bibliography.main()
        assert exc.value.code == 0
        out = capsys.readouterr().out
        assert "INCOMPLETE entries: k1, k2" in out
        assert "Marked INCOMPLETE: 1" in out

    @patch("enrich_bibliography.resolve_abstract_for_entry")
    def test_enrich_bibliography_preserves_comments(self, mock_resolve, tmp_path):
        """Should preserve @comment entries."""
        mock_resolve.return_value = ("Abstract", "s2")

        import enrich_bibliography

        content = f"{SAMPLE_COMMENT}\n\n{SAMPLE_ENTRY_NO_ABSTRACT}"

        input_path = tmp_path / "test.bib"
        input_path.write_text(content, encoding='utf-8')
        output_path = tmp_path / "output.bib"

        stats = enrich_bibliography.enrich_bibliography(
            input_path, output_path, None, None, None
        )

        assert stats['skipped'] == 1  # Comment was skipped

        output_content = output_path.read_text(encoding='utf-8')
        assert 'DOMAIN: Testing Domain' in output_content

    def test_enrich_bibliography_file_not_found(self):
        """Should raise error for missing input file."""
        import enrich_bibliography

        with pytest.raises(FileNotFoundError):
            enrich_bibliography.enrich_bibliography(
                Path("/nonexistent/file.bib"), None, None, None, None
            )

    @patch("enrich_bibliography.resolve_abstract_for_entry")
    def test_enrich_bibliography_atomic_write_on_failure(self, mock_resolve, tmp_path):
        """Original file should be untouched if write fails."""
        mock_resolve.return_value = ("Abstract text", "s2")

        import enrich_bibliography

        input_path = tmp_path / "test.bib"
        input_path.write_text(SAMPLE_ENTRY_NO_ABSTRACT, encoding='utf-8')
        original_content = input_path.read_text(encoding='utf-8')

        # Mock os.replace to simulate a failure after temp file is written
        with patch("enrich_bibliography.os.replace", side_effect=OSError("disk full")):
            with pytest.raises(OSError):
                enrich_bibliography.enrich_bibliography(
                    input_path, None, None, None, None
                )

        # Original file should be unchanged
        assert input_path.read_text(encoding='utf-8') == original_content

        # Temp file should have been cleaned up by error handler
        temp_file = input_path.with_suffix('.bib.tmp')
        assert not temp_file.exists(), "Temp file should be cleaned up on os.replace failure"

    @patch("enrich_bibliography.resolve_abstract_for_entry")
    def test_enrich_bibliography_validation_failure_preserves_original(self, mock_resolve, tmp_path):
        """Original file should be untouched if pybtex validation fails."""
        mock_resolve.return_value = ("Abstract text", "s2")

        import enrich_bibliography

        input_path = tmp_path / "test.bib"
        input_path.write_text(SAMPLE_ENTRY_NO_ABSTRACT, encoding='utf-8')
        original_content = input_path.read_text(encoding='utf-8')

        # Mock pybtex parse_file to raise an exception (simulating invalid BibTeX)
        with patch("pybtex.database.parse_file", side_effect=Exception("Invalid BibTeX")):
            stats = enrich_bibliography.enrich_bibliography(
                input_path, None, None, None, None
            )

        # Original file should be unchanged
        assert input_path.read_text(encoding='utf-8') == original_content

        # Stats should indicate validation failure
        assert stats.get('validation_failed') is True

        # Temp file should have been cleaned up
        temp_file = input_path.with_suffix('.bib.tmp')
        assert not temp_file.exists(), "Temp file should be cleaned up on validation failure"

    @patch("enrich_bibliography.resolve_abstract_for_entry")
    def test_enrich_bibliography_inplace(self, mock_resolve, tmp_path):
        """Should overwrite input when no output specified."""
        mock_resolve.return_value = ("Inplace abstract", "openalex")

        import enrich_bibliography

        input_path = tmp_path / "test.bib"
        input_path.write_text(SAMPLE_ENTRY_NO_ABSTRACT, encoding='utf-8')

        enrich_bibliography.enrich_bibliography(
            input_path, None, None, None, None  # No output path = inplace
        )

        output_content = input_path.read_text(encoding='utf-8')
        assert 'Inplace abstract' in output_content


# =============================================================================
# Stats Tests
# =============================================================================

class TestStats:
    """Tests for statistics tracking."""

    @patch("enrich_bibliography.resolve_abstract_for_entry")
    def test_stats_tracks_sources(self, mock_resolve, tmp_path):
        """Should track abstract sources in stats."""
        # Mix of sources
        mock_resolve.side_effect = [
            ("Abstract 1", "s2"),
            ("Abstract 2", "openalex"),
            ("Abstract 3", "core"),
        ]

        import enrich_bibliography

        # Three entries without abstract
        entry = """@article{test%d,
  author = {Test},
  title = {Test %d},
  year = {2020},
  doi = {10.1234/test%d},
}"""
        content = "\n\n".join(entry % (i, i, i) for i in range(3))

        input_path = tmp_path / "test.bib"
        input_path.write_text(content, encoding='utf-8')

        stats = enrich_bibliography.enrich_bibliography(
            input_path, None, None, None, None
        )

        assert stats['enriched'] == 3
        assert stats['sources']['s2'] == 1
        assert stats['sources']['openalex'] == 1
        assert stats['sources']['core'] == 1


# =============================================================================
# Enrichment Ledger Tests (evidence-tier: attests source + hash of the
# abstract this script itself wrote, so the barrier can tell a
# ledger-attested abstract from a hand-written/fabricated one).
# =============================================================================

class TestEnrichmentLedger:
    """Tests for the enrichment ledger written to
    <bib_dir>/intermediate_files/json/enrichment_ledger-<bib_stem>.json.

    Sibling of the cleaning ledger (hooks/metadata_cleaner.py): written on
    every parse-successful run (empty entries is valid), merged with any
    prior ledger (new writes win per key, stale keys pruned), skipped only
    when stats['validation_failed'] is True.
    """

    def _ledger_path(self, tmp_path, stem="test"):
        return tmp_path / "intermediate_files" / "json" / f"enrichment_ledger-{stem}.json"

    @patch("enrich_bibliography.resolve_abstract_for_entry")
    def test_ledger_records_source_and_hash(self, mock_resolve, tmp_path):
        """API-source enrichment site (~line 386) must record the exact
        abstract text and source it wrote."""
        import enrich_bibliography
        import stamp_evidence
        mock_resolve.return_value = ("A found abstract text.", "s2")

        bib = tmp_path / "test.bib"
        bib.write_text(SAMPLE_ENTRY_NO_ABSTRACT, encoding="utf-8")

        enrich_bibliography.enrich_bibliography(bib, None, None, None, None)

        ledger = json.loads(self._ledger_path(tmp_path).read_text(encoding="utf-8"))
        assert ledger["schema_version"] == 1
        assert ledger["bib_file"] == "test.bib"
        ent = ledger["entries"]["frankfurt1971freedom"]
        assert ent["abstract_source"] == "s2"
        assert ent["abstract_sha256"] == stamp_evidence.abstract_hash("A found abstract text.")

    @patch("enrich_bibliography.resolve_abstract_for_entry")
    def test_ledger_version_is_the_shared_constant(self, mock_resolve, tmp_path,
                                                   monkeypatch):
        """The writer stamps the name the barrier accepts, not a literal: a
        changed constant must reach the ledger."""
        import enrich_bibliography
        mock_resolve.return_value = ("A found abstract text.", "s2")
        monkeypatch.setattr(enrich_bibliography, "ENRICHMENT_SCHEMA_VERSION", 99,
                            raising=False)
        bib = tmp_path / "test.bib"
        bib.write_text(SAMPLE_ENTRY_NO_ABSTRACT, encoding="utf-8")

        enrich_bibliography.enrich_bibliography(bib, None, None, None, None)

        ledger = json.loads(self._ledger_path(tmp_path).read_text(encoding="utf-8"))
        assert ledger["schema_version"] == 99

    @patch("enrich_bibliography.resolve_ndpr_abstract")
    def test_ledger_records_ndpr_source_and_hash(self, mock_ndpr, tmp_path):
        """NDPR enrichment site (~line 492) must also record its write."""
        import enrich_bibliography
        import stamp_evidence
        mock_ndpr.return_value = ("Summary of the book from NDPR review.", "ndpr")

        bib = tmp_path / "test.bib"
        bib.write_text(SAMPLE_BOOK_INCOMPLETE_HIGH, encoding="utf-8")

        with patch("enrich_bibliography.resolve_abstract_for_entry", return_value=(None, None)):
            enrich_bibliography.enrich_bibliography(bib, None, None, None, None)

        ledger = json.loads(self._ledger_path(tmp_path).read_text(encoding="utf-8"))
        ent = ledger["entries"]["parfit1984reasons"]
        assert ent["abstract_source"] == "ndpr"
        assert ent["abstract_sha256"] == stamp_evidence.abstract_hash(
            "Summary of the book from NDPR review."
        )

    @patch("enrich_bibliography.resolve_abstract_for_entry")
    def test_rerun_on_enriched_file_preserves_ledger(self, mock_resolve, tmp_path):
        """Second run skips has_abstract entries; ledger must NOT be
        clobbered back to empty."""
        import enrich_bibliography
        mock_resolve.return_value = ("A found abstract text.", "s2")

        bib = tmp_path / "test.bib"
        bib.write_text(SAMPLE_ENTRY_NO_ABSTRACT, encoding="utf-8")

        enrich_bibliography.enrich_bibliography(bib, None, None, None, None)
        enrich_bibliography.enrich_bibliography(bib, None, None, None, None)  # no-op pass

        ledger = json.loads(self._ledger_path(tmp_path).read_text(encoding="utf-8"))
        assert "frankfurt1971freedom" in ledger["entries"]

    def test_stale_keys_pruned(self, tmp_path, monkeypatch):
        """Keys no longer present in the bib are dropped from the ledger."""
        import enrich_bibliography
        # This entry now hits the pre-filled-attestation path (Task 2) --
        # keep this test about pruning only, not attestation, so no network.
        monkeypatch.setattr(enrich_bibliography, 'resolve_abstract_for_entry',
                            lambda *a, **k: (None, None))

        ledger_dir = tmp_path / "intermediate_files" / "json"
        ledger_dir.mkdir(parents=True)
        (ledger_dir / "enrichment_ledger-test.json").write_text(json.dumps({
            "schema_version": 1, "bib_file": "test.bib",
            "entries": {"gone2000": {"abstract_source": "s2", "abstract_sha256": "x"}},
        }), encoding="utf-8")

        bib = tmp_path / "test.bib"
        bib.write_text(SAMPLE_ENTRY_WITH_ABSTRACT, encoding="utf-8")

        enrich_bibliography.enrich_bibliography(bib, None, None, None, None)

        ledger = json.loads((ledger_dir / "enrichment_ledger-test.json").read_text(encoding="utf-8"))
        assert "gone2000" not in ledger["entries"]

    def test_json_list_typed_ledger_recovers_instead_of_crashing(self, tmp_path, monkeypatch):
        """Finding 3: a malformed on-disk ledger whose top-level JSON parses
        but isn't a dict (e.g. a bare list) must fall back to an empty
        ledger, not raise AttributeError past the (JSONDecodeError, OSError)
        except clause."""
        import enrich_bibliography
        # Pre-filled-attestation path (Task 2) would otherwise hit the API;
        # this test is about the malformed-ledger guard, not attestation.
        monkeypatch.setattr(enrich_bibliography, 'resolve_abstract_for_entry',
                            lambda *a, **k: (None, None))

        ledger_dir = tmp_path / "intermediate_files" / "json"
        ledger_dir.mkdir(parents=True)
        (ledger_dir / "enrichment_ledger-test.json").write_text(
            json.dumps(["not", "a", "dict"]), encoding="utf-8")

        bib = tmp_path / "test.bib"
        bib.write_text(SAMPLE_ENTRY_WITH_ABSTRACT, encoding="utf-8")

        # Must not raise.
        enrich_bibliography.enrich_bibliography(bib, None, None, None, None)

        ledger = json.loads((ledger_dir / "enrichment_ledger-test.json").read_text(encoding="utf-8"))
        assert ledger["entries"] == {}

    def test_dict_ledger_with_non_dict_entries_recovers(self, tmp_path, monkeypatch):
        """Same guard, other malformed shape: top-level dict but 'entries'
        itself isn't a dict."""
        import enrich_bibliography
        # Pre-filled-attestation path (Task 2) would otherwise hit the API;
        # this test is about the malformed-ledger guard, not attestation.
        monkeypatch.setattr(enrich_bibliography, 'resolve_abstract_for_entry',
                            lambda *a, **k: (None, None))

        ledger_dir = tmp_path / "intermediate_files" / "json"
        ledger_dir.mkdir(parents=True)
        (ledger_dir / "enrichment_ledger-test.json").write_text(json.dumps({
            "schema_version": 1, "bib_file": "test.bib",
            "entries": ["not", "a", "dict"],
        }), encoding="utf-8")

        bib = tmp_path / "test.bib"
        bib.write_text(SAMPLE_ENTRY_WITH_ABSTRACT, encoding="utf-8")

        enrich_bibliography.enrich_bibliography(bib, None, None, None, None)

        ledger = json.loads((ledger_dir / "enrichment_ledger-test.json").read_text(encoding="utf-8"))
        assert ledger["entries"] == {}

    def test_researcher_written_abstract_not_attested(self, tmp_path, monkeypatch):
        """Entry already has an abstract; the API confirms nothing (no
        network in this unit test) -> pre-filled attestation (Task 2) is a
        no-op -> ledger is still written (always-write) but contains no
        entry for it, and the entry text passes through unchanged."""
        import enrich_bibliography
        monkeypatch.setattr(enrich_bibliography, 'resolve_abstract_for_entry',
                            lambda *a, **k: (None, None))

        bib = tmp_path / "test.bib"
        bib.write_text(SAMPLE_ENTRY_WITH_ABSTRACT, encoding="utf-8")

        enrich_bibliography.enrich_bibliography(bib, None, None, None, None)

        assert bib.read_text(encoding="utf-8").strip() == SAMPLE_ENTRY_WITH_ABSTRACT.strip()
        p = self._ledger_path(tmp_path)
        assert p.exists()
        assert json.loads(p.read_text(encoding="utf-8"))["entries"] == {}

    @patch("enrich_bibliography.resolve_abstract_for_entry")
    def test_ledger_skipped_on_validation_failure(self, mock_resolve, tmp_path):
        """No ledger write (and no clobber of an existing one) when the bib
        write itself was aborted by pybtex validation."""
        import enrich_bibliography
        mock_resolve.return_value = ("Abstract text", "s2")

        bib = tmp_path / "test.bib"
        bib.write_text(SAMPLE_ENTRY_NO_ABSTRACT, encoding="utf-8")

        with patch("pybtex.database.parse_file", side_effect=Exception("Invalid BibTeX")):
            stats = enrich_bibliography.enrich_bibliography(bib, None, None, None, None)

        assert stats.get("validation_failed") is True
        assert not self._ledger_path(tmp_path).exists()

    def test_undecodable_ledger_file_does_not_crash_enrichment(self, tmp_path, monkeypatch):
        """_update_enrichment_ledger's read guard must be as wide as
        _load_prior_ledger's: an undecodable (invalid-UTF-8) ledger file
        raises UnicodeDecodeError, which the narrower
        `except (json.JSONDecodeError, OSError)` clause does not catch --
        crashing enrichment AFTER the bib write already happened. The run
        must complete and rewrite the ledger cleanly instead."""
        import enrich_bibliography
        monkeypatch.setattr(enrich_bibliography, 'resolve_abstract_for_entry',
                            lambda *a, **k: (None, None))

        ledger_dir = tmp_path / "intermediate_files" / "json"
        ledger_dir.mkdir(parents=True)
        (ledger_dir / "enrichment_ledger-test.json").write_bytes(
            b'\xff\xfe\x00invalid utf-8 \x80\x81')

        bib = tmp_path / "test.bib"
        bib.write_text(SAMPLE_ENTRY_WITH_ABSTRACT, encoding="utf-8")

        # Must not raise.
        enrich_bibliography.enrich_bibliography(bib, None, None, None, None)

        ledger = json.loads((ledger_dir / "enrichment_ledger-test.json").read_text(encoding="utf-8"))
        assert ledger["entries"] == {}

    @patch("enrich_bibliography.resolve_abstract_for_entry")
    def test_ledger_hash_survives_pybtex_roundtrip(self, mock_resolve, tmp_path):
        """The attestation must still verify after the cleaner
        rewrites the file via pybtex Writer (reflow/escaping)."""
        import enrich_bibliography
        import stamp_evidence
        from pybtex.database import parse_file
        from pybtex.database.output.bibtex import Writer

        abstract = "An abstract with special chars: 5% & #2, A_B."
        mock_resolve.return_value = (abstract, "s2")

        bib = tmp_path / "test.bib"
        bib.write_text(SAMPLE_ENTRY_NO_ABSTRACT, encoding="utf-8")

        enrich_bibliography.enrich_bibliography(bib, None, None, None, None)

        data = parse_file(str(bib), bib_format="bibtex")
        with open(bib, "w", encoding="utf-8") as f:
            Writer().write_file(data, f)

        roundtripped = stamp_evidence.parse_entry_fields(bib.read_text(encoding="utf-8"))
        ledger = json.loads(self._ledger_path(tmp_path).read_text(encoding="utf-8"))
        ent = ledger["entries"]["frankfurt1971freedom"]
        assert stamp_evidence.attest_abstract(roundtripped, ent) is True


def test_add_field_replaces_quoted_value():
    """pybtex round-trips write quoted fields; replace must not duplicate."""
    import enrich_bibliography

    entry = ('@article{k1,\n'
             '    author = "McAllister, James W.",\n'
             '    abstract_source = "semantic\\_scholar",\n'
             '    title = "T"\n'
             '}')
    out = enrich_bibliography.add_field_to_entry(entry, 'abstract_source', 's2')
    assert out.lower().count('abstract_source') == 1
    assert 'abstract_source = {s2}' in out
    assert 'semantic' not in out


def test_add_field_replace_is_backslash_safe():
    r"""Abstracts carry LaTeX; a template re.sub would eat \1 or \g."""
    import enrich_bibliography

    entry = '@article{k1,\n  abstract = {old text},\n  title = {T}\n}'
    value = r'uses \textit{emphasis} and a literal \1 sequence'
    out = enrich_bibliography.add_field_to_entry(entry, 'abstract', value)
    assert value in out


def test_add_field_finds_a_compact_field_with_no_leading_whitespace():
    """`@article{k,venue_status={x},` -- no whitespace before the name, so the
    old `(\\s+)<field>\\s*=` locator missed it and the add path inserted a
    SECOND field (pybtex: DuplicateField). Located structurally now."""
    from enrich_bibliography import add_field_to_entry
    entry = "@article{k,venue_status={x},\n  title = {T}\n}"
    out = add_field_to_entry(entry, "venue_status", "low-visibility")
    assert out.count("venue_status") == 1
    assert "venue_status = {low-visibility}" in out
    from pybtex.database import parse_string
    parse_string(out, "bibtex")


def test_add_field_replaces_a_quoted_value_with_a_protected_quote_whole():
    """The old quoted branch was `find('"')`, which stopped at the `"` inside
    `{"Q"}` and cut the value short, leaving `Q"} result"` behind."""
    from enrich_bibliography import add_field_to_entry
    entry = '@article{k,\n  abstract = "The {"Q"} result",\n  title = {T}\n}'
    out = add_field_to_entry(entry, "abstract", "New")
    assert out == '@article{k,\n  abstract = {New},\n  title = {T}\n}'


def test_add_field_replaces_braced_value_with_nested_braces():
    import enrich_bibliography

    entry = '@article{k1,\n  abstract = {outer {nested} text},\n  title = {T}\n}'
    out = enrich_bibliography.add_field_to_entry(entry, 'abstract', 'replaced')
    assert 'abstract = {replaced}' in out
    assert 'nested' not in out


def test_add_field_replaces_two_level_nested_braced_value():
    """Review finding 1 (Task 4): a value nested TWO levels deep -- e.g. a
    LaTeX emphasis command wrapping a further-nested phrase -- fails the
    old one-level-tolerant regex outright, falling through to the insert
    branch and leaving the stale field behind (a duplicate `abstract =`
    pybtex rejects). The depth-counting locator must find and replace it
    whole, regardless of nesting depth."""
    import enrich_bibliography

    entry = (
        "@article{k1,\n"
        "  abstract = {We show {\\it Kant's {a priori}} fails.},\n"
        "  title = {T}\n"
        "}"
    )
    out = enrich_bibliography.add_field_to_entry(entry, 'abstract', 'replaced')
    assert out.count('abstract =') == 1
    assert 'abstract = {replaced}' in out
    assert 'Kant' not in out
    from pybtex.database import parse_string
    parse_string(out, bib_format='bibtex')  # must not raise (no duplicate field)


def test_add_field_replace_all_occurrences_pinned():
    """Pins existing semantics: re.sub without count replaces EVERY
    occurrence of the field within the entry text. Callers rely on
    entry_text being a SINGLE entry (split_entries chunks) -- this test
    documents that invariant by showing what happens when it's violated."""
    import enrich_bibliography

    entry = ('@article{k1,\n  abstract = {first},\n  title = {T},\n'
             '  abstract = {second}\n}')
    out = enrich_bibliography.add_field_to_entry(entry, 'abstract', 'new')
    assert out.count('abstract = {new}') == 2


# =============================================================================
# Pre-filled Abstract Attestation Tests (Task 2)
# =============================================================================

def _prefilled_bib(tmp_path, abstract='Same text here.', source_field='semantic_scholar'):
    bib = tmp_path / "literature-domain-1.bib"
    bib.write_text(
        '@article{k1,\n'
        '  author = {McAllister, James W.},\n'
        '  title = {What Do Patterns Tell Us},\n'
        '  doi = {10.1007/s11229-009-9613-x},\n'
        f'  abstract = {{{abstract}}},\n'
        f'  abstract_source = {{{source_field}}},\n'
        '  keywords = {patterns, Medium}\n'
        '}\n', encoding='utf-8')
    return bib


def test_prefilled_abstract_attested_on_hash_match(tmp_path, monkeypatch):
    import enrich_bibliography

    bib = _prefilled_bib(tmp_path)
    # Fetched text differs only in whitespace -> abstract_hash-equal.
    monkeypatch.setattr(enrich_bibliography, 'resolve_abstract_for_entry',
                        lambda *a, **k: ('Same  text here.', 's2'))
    stats = enrich_bibliography.enrich_bibliography(bib, None, '', '', '')
    out = bib.read_text(encoding='utf-8')
    assert stats['prefilled_attested'] == 1
    assert stats['prefilled_unverified'] == 0
    assert stats['already_had_abstract'] == 1
    assert 'abstract_source = {s2}' in out
    assert out.lower().count('abstract_source') == 1
    ledger = json.loads(
        (tmp_path / "intermediate_files" / "json"
         / "enrichment_ledger-literature-domain-1.json").read_text(encoding='utf-8'))
    rec = ledger['entries']['k1']
    assert rec['abstract_source'] == 's2'
    from stamp_evidence import abstract_hash
    assert rec['abstract_sha256'] == abstract_hash('Same text here.')


def test_prefilled_abstract_mismatch_left_unattested(tmp_path, monkeypatch):
    import enrich_bibliography

    bib = _prefilled_bib(tmp_path)
    monkeypatch.setattr(enrich_bibliography, 'resolve_abstract_for_entry',
                        lambda *a, **k: ('Entirely different abstract text.', 's2'))
    stats = enrich_bibliography.enrich_bibliography(bib, None, '', '', '')
    out = bib.read_text(encoding='utf-8')
    assert stats['prefilled_attested'] == 0
    assert stats['prefilled_unverified'] == 1
    assert 'abstract_source = {semantic_scholar}' in out  # untouched
    ledger = json.loads(
        (tmp_path / "intermediate_files" / "json"
         / "enrichment_ledger-literature-domain-1.json").read_text(encoding='utf-8'))
    assert ledger['entries'] == {}  # nothing attested


def test_prefilled_abstract_fetch_failure_is_noop(tmp_path, monkeypatch):
    import enrich_bibliography

    bib = _prefilled_bib(tmp_path)
    def boom(*a, **k):
        raise RuntimeError("API down")
    monkeypatch.setattr(enrich_bibliography, 'resolve_abstract_for_entry', boom)
    stats = enrich_bibliography.enrich_bibliography(bib, None, '', '', '')
    assert stats['prefilled_unverified'] == 1
    assert 'abstract = {Same text here.}' in bib.read_text(encoding='utf-8')


def test_rerun_skips_already_attested_entries(tmp_path, monkeypatch):
    """Re-running enrichment on an already-enriched file must cost ZERO
    API calls for entries whose text the prior ledger already attests
    (Task 5 guidance tells researchers to re-run after adding entries)."""
    import enrich_bibliography
    from stamp_evidence import abstract_hash

    bib = _prefilled_bib(tmp_path, source_field='s2')
    ij = tmp_path / "intermediate_files" / "json"
    ij.mkdir(parents=True, exist_ok=True)
    (ij / "enrichment_ledger-literature-domain-1.json").write_text(json.dumps({
        "schema_version": 1, "bib_file": "literature-domain-1.bib",
        "entries": {"k1": {"abstract_source": "s2",
                           "abstract_sha256": abstract_hash('Same text here.')}},
    }), encoding='utf-8')
    def fail(*a, **k):
        raise AssertionError("attested entries must not be re-fetched")
    monkeypatch.setattr(enrich_bibliography, 'resolve_abstract_for_entry', fail)
    stats = enrich_bibliography.enrich_bibliography(bib, None, '', '', '')
    assert stats['prefilled_attested'] == 1
    ledger = json.loads(
        (ij / "enrichment_ledger-literature-domain-1.json").read_text(encoding='utf-8'))
    assert ledger['entries']['k1']['abstract_sha256'] == abstract_hash('Same text here.')


def test_source_mismatch_falls_through_to_api_check(tmp_path, monkeypatch):
    """Ledger says openalex, bib field says s2, hash matches: the fast
    path must NOT fire (field==ledger-source is part of what the barrier
    checks); the API path runs and re-normalizes the field."""
    import enrich_bibliography
    from stamp_evidence import abstract_hash

    bib = _prefilled_bib(tmp_path, source_field='s2')
    ij = tmp_path / "intermediate_files" / "json"
    ij.mkdir(parents=True, exist_ok=True)
    (ij / "enrichment_ledger-literature-domain-1.json").write_text(json.dumps({
        "schema_version": 1, "bib_file": "literature-domain-1.bib",
        "entries": {"k1": {"abstract_source": "openalex",
                           "abstract_sha256": abstract_hash('Same text here.')}},
    }), encoding='utf-8')
    calls = []
    def resolver(*a, **k):
        calls.append(1)
        return ('Same text here.', 'openalex')
    monkeypatch.setattr(enrich_bibliography, 'resolve_abstract_for_entry', resolver)
    stats = enrich_bibliography.enrich_bibliography(bib, None, '', '', '')
    assert calls, "API check must run on source mismatch"
    assert stats['prefilled_attested'] == 1
    assert 'abstract_source = {openalex}' in bib.read_text(encoding='utf-8')


def test_drifted_text_keeps_prior_ledger_record(tmp_path, monkeypatch):
    """Pre-filled text that matches NOTHING (drifted since attestation)
    stays unattested -- but the PRIOR ledger record must survive the
    merge, or the barrier's self-heal has nothing to heal toward."""
    import enrich_bibliography

    bib = _prefilled_bib(tmp_path, abstract='Drifted mutated text.',
                         source_field='s2')
    ij = tmp_path / "intermediate_files" / "json"
    ij.mkdir(parents=True, exist_ok=True)
    (ij / "enrichment_ledger-literature-domain-1.json").write_text(json.dumps({
        "schema_version": 1, "bib_file": "literature-domain-1.bib",
        "entries": {"k1": {"abstract_source": "s2",
                           "abstract_sha256": "a" * 64}},
    }), encoding='utf-8')
    monkeypatch.setattr(enrich_bibliography, 'resolve_abstract_for_entry',
                        lambda *a, **k: ('The true original text.', 's2'))
    stats = enrich_bibliography.enrich_bibliography(bib, None, '', '', '')
    assert stats['prefilled_unverified'] == 1
    ledger = json.loads(
        (ij / "enrichment_ledger-literature-domain-1.json").read_text(encoding='utf-8'))
    assert ledger['entries']['k1']['abstract_sha256'] == "a" * 64  # preserved


def test_non_dict_ledger_value_degrades_to_api_check(tmp_path, monkeypatch):
    """A malformed ledger record (string value) must not crash the run --
    it degrades to the API path."""
    import enrich_bibliography

    bib = _prefilled_bib(tmp_path, source_field='s2')
    ij = tmp_path / "intermediate_files" / "json"
    ij.mkdir(parents=True, exist_ok=True)
    (ij / "enrichment_ledger-literature-domain-1.json").write_text(json.dumps({
        "schema_version": 1, "bib_file": "literature-domain-1.bib",
        "entries": {"k1": "garbage"},
    }), encoding='utf-8')
    monkeypatch.setattr(enrich_bibliography, 'resolve_abstract_for_entry',
                        lambda *a, **k: ('Same text here.', 's2'))
    stats = enrich_bibliography.enrich_bibliography(bib, None, '', '', '')
    assert stats['prefilled_attested'] == 1  # API path attested it


def test_resolver_none_source_rejected(tmp_path, monkeypatch):
    """(text, None) from the resolver must not attest (the `not source`
    guard) -- a sourceless record would fail attest_abstract anyway."""
    import enrich_bibliography

    bib = _prefilled_bib(tmp_path)
    monkeypatch.setattr(enrich_bibliography, 'resolve_abstract_for_entry',
                        lambda *a, **k: ('Same text here.', None))
    stats = enrich_bibliography.enrich_bibliography(bib, None, '', '', '')
    assert stats['prefilled_unverified'] == 1


def test_ndpr_pass_sees_quoted_keywords(tmp_path, monkeypatch):
    """A round-tripped bib carries keywords = "..." -- the NDPR book pass
    must still detect INCOMPLETE + High there."""
    import enrich_bibliography as eb
    bib = tmp_path / "in.bib"
    bib.write_text(
        '@book{zagzebski1996virtues,\n'
        '  author = "Zagzebski, Linda",\n'
        '  title = "Virtues of the Mind",\n'
        '  year = "1996",\n'
        '  keywords = "virtue-epistemology, High, INCOMPLETE, no-abstract"\n'
        '}\n', encoding="utf-8")
    monkeypatch.setattr(eb, "resolve_abstract_for_entry",
                        lambda *a, **k: (None, None))
    calls = []
    def fake_ndpr(title, author=None, debug=False):
        calls.append(title)
        return None, None
    monkeypatch.setattr(eb, "resolve_ndpr_abstract", fake_ndpr)
    eb.enrich_bibliography(bib, None, None, None, None)
    assert calls == ["Virtues of the Mind"]


def test_name_invalid_entries_flags_unbalanced_entry():
    from enrich_bibliography import _name_invalid_entries
    good = "@article{ok2020,\n  author = {A, B},\n  title = {T},\n  year = {2020},\n}"
    bad = "@article{broken2020,\n  author = {A, B},\n  title = {T,\n  year = {2020},\n}"
    named = _name_invalid_entries([good, bad])
    assert len(named) == 1
    key, diag = named[0]
    assert key == "broken2020"
    assert diag  # carries the exception class/message text


def test_name_invalid_entries_skips_nonentry_chunks():
    from enrich_bibliography import _name_invalid_entries
    assert _name_invalid_entries([
        "@comment{arbitrary text}",
        "@string{jphil = {J. Phil.}}",
        "@preamble{...}",
    ]) == []


def test_validation_failure_reports_offender(tmp_path, monkeypatch, capsys):
    """End-to-end: corrupt output -> warning names the offending key and
    stats carry validation_failed_keys."""
    import enrich_bibliography as eb
    bib = tmp_path / "in.bib"
    bib.write_text(
        "@article{ok2020,\n  author = {A, B},\n  title = {T},\n"
        "  year = {2020},\n}\n",
        encoding="utf-8")
    monkeypatch.setattr(eb, "resolve_abstract_for_entry",
                        lambda *a, **k: (None, None))
    # Force corruption the way production did: make the enriched text
    # brace-unbalanced.
    real = eb.add_keyword_to_entry
    monkeypatch.setattr(eb, "add_keyword_to_entry",
                        lambda text, kw: real(text, kw).replace("}", "", 1))
    stats = eb.enrich_bibliography(bib, None, None, None, None)
    assert stats.get("validation_failed") is True
    assert stats.get("validation_failed_keys") == ["ok2020"]
    err = capsys.readouterr().err
    assert "ok2020" in err


def test_validation_failure_with_no_offender_says_file_level(
        tmp_path, monkeypatch, capsys):
    """When no single entry reproduces the failure, the operator must be
    told so explicitly -- silence after the whole-file message reads like a
    missing diagnostic. Offenders are forced empty (the real cause of this
    shape is file-level: duplicate keys, or a join artifact)."""
    import enrich_bibliography as eb
    bib = tmp_path / "in.bib"
    bib.write_text(
        "@article{ok2020,\n  author = {A, B},\n  title = {T},\n"
        "  year = {2020},\n}\n",
        encoding="utf-8")
    monkeypatch.setattr(eb, "resolve_abstract_for_entry",
                        lambda *a, **k: (None, None))
    real = eb.add_keyword_to_entry
    monkeypatch.setattr(eb, "add_keyword_to_entry",
                        lambda text, kw: real(text, kw).replace("}", "", 1))
    monkeypatch.setattr(eb, "_name_invalid_entries", lambda raws: [])
    stats = eb.enrich_bibliography(bib, None, None, None, None)
    assert stats.get("validation_failed") is True
    assert stats.get("validation_failed_keys") == []
    err = capsys.readouterr().err
    assert "no single entry reproduces the failure" in err
    assert "file-level" in err


def test_validation_failure_sanitizes_non_ascii_key(tmp_path, monkeypatch, capsys):
    """A non-ASCII citation key must reach the warning backslash-escaped,
    the same way the pybtex diag already does -- this line can be piped
    through Windows cp1252."""
    import enrich_bibliography as eb
    bib = tmp_path / "in.bib"
    bib.write_text(
        "@article{ok2020,\n  author = {A, B},\n  title = {T},\n"
        "  year = {2020},\n}\n",
        encoding="utf-8")
    monkeypatch.setattr(eb, "resolve_abstract_for_entry",
                        lambda *a, **k: (None, None))
    real = eb.add_keyword_to_entry
    monkeypatch.setattr(eb, "add_keyword_to_entry",
                        lambda text, kw: real(text, kw).replace("}", "", 1))
    monkeypatch.setattr(eb, "_name_invalid_entries",
                        lambda raws: [("müller2020", "SyntaxError: x")])
    eb.enrich_bibliography(bib, None, None, None, None)
    err = capsys.readouterr().err
    assert "m\\xfcller2020" in err
    assert "müller2020" not in err


def test_zero_parse_of_nonempty_file_refuses_to_overwrite(tmp_path, capsys):
    """Drop-direction backstop. If the splitter yields NO entries from a
    non-empty file (here: the single entry's opener is corrupted to
    '@ article{', so no line-initial '@type{' exists), the joined output is
    the EMPTY string -- which pybtex validates happily, so os.replace would
    install an empty bib and destroy the file. The run must refuse: original
    byte-identical, parse_failed set, loud warning."""
    import enrich_bibliography as eb
    bib = tmp_path / "in.bib"
    content = ("@ article{corrupted2020,\n  author = {A, B},\n"
               "  title = {T},\n  year = {2020},\n}\n")
    bib.write_text(content, encoding="utf-8")
    before = bib.read_bytes()

    stats = eb.enrich_bibliography(bib, None, None, None, None)

    assert stats.get("parse_failed") is True
    assert bib.read_bytes() == before
    assert not (tmp_path / "in.bib.tmp").exists()
    assert not (tmp_path / "intermediate_files").exists()
    assert "refusing to overwrite" in capsys.readouterr().err


def test_zero_parse_of_empty_file_still_writes(tmp_path):
    """The refusal keys on non-empty input: a legitimately empty bib (or a
    whitespace-only one) is not a parse failure and must keep its existing
    write-and-ledger behavior."""
    import enrich_bibliography as eb
    bib = tmp_path / "empty.bib"
    bib.write_text("\n  \n", encoding="utf-8")
    stats = eb.enrich_bibliography(bib, None, None, None, None)
    assert not stats.get("parse_failed")
    assert stats["total"] == 0


def test_production_shape_round_trip_writes_ledger(tmp_path, monkeypatch):
    """Production 42b02936 domain-2 shape: pybtex-round-tripped (quoted)
    fields plus a cleaner marker with '@' in keywords. Must enrich, emit a
    pybtex-valid file, and WRITE the enrichment ledger (its absence is what
    demoted the whole domain)."""
    import enrich_bibliography as eb
    bib = tmp_path / "literature-domain-2.bib"
    bib.write_text(
        '@misc{riggs2003understanding,\n'
        '    author = "Riggs, Wayne D.",\n'
        '    title = "Understanding Virtue and the Virtue of Understanding",\n'
        '    year = "2003",\n'
        '    doi = "10.1093/acprof:oso/9780199252732.003.0010",\n'
        '    keywords = {understanding, Medium, METADATA\\_CLEANED: booktitle, type:@incollection->@misc}\n'
        '}\n\n'
        '@article{hardwig1985epistemic,\n'
        '    author = "Hardwig, John",\n'
        '    title = "Epistemic Dependence",\n'
        '    year = "1985",\n'
        '    doi = "10.2307/2026523",\n'
        '    keywords = {autonomy, High}\n'
        '}\n', encoding="utf-8")
    monkeypatch.setattr(
        eb, "resolve_abstract_for_entry",
        lambda entry, *a, **k: ("A real abstract over ten chars.", "s2")
        if entry["key"] == "hardwig1985epistemic" else (None, None))
    # output_path=None means overwrite-in-place, so reading `bib` below
    # reads the OUTPUT, not the untouched input.
    stats = eb.enrich_bibliography(bib, None, None, None, None)
    assert not stats.get("validation_failed")
    assert stats["enriched"] == 1
    ledger = (tmp_path / "intermediate_files" / "json"
              / "enrichment_ledger-literature-domain-2.json")
    assert ledger.exists()
    payload = json.loads(ledger.read_text(encoding="utf-8"))
    assert "hardwig1985epistemic" in payload["entries"]
    # the enriched file still carries the @ marker intact
    out = bib.read_text(encoding="utf-8")
    assert "type:@incollection->@misc" in out
    from pybtex.database import parse_string
    parse_string(out, bib_format="bibtex")  # no exception


# =============================================================================
# Per-source abstract corroboration (Task 5b)
# =============================================================================

CORROBORATE_ABSTRACT = "This is the attested abstract text, long enough to be real."

CORROBORATE_FIELDS = {
    "abstract": CORROBORATE_ABSTRACT,
    "abstract_source": "s2",
    "doi": "https://doi.org/10.1234/test",
    "title": "A Test Paper",
    "author": "Doe, Jane and Roe, Richard",
    "year": "2020",
}


def _fields(**overrides):
    fields = dict(CORROBORATE_FIELDS)
    for k, v in overrides.items():
        if v is None:
            fields.pop(k, None)
        else:
            fields[k] = v
    return fields


class _ProbeStub:
    """Records call ORDER into a shared list and replays queued results.

    Order is the whole point of the claimed-source test: an outcome
    assertion alone passes even when the wrong source is probed first, so
    every stub in a test appends to one shared list.
    """

    def __init__(self, calls, name, *results):
        self.calls = calls
        self.name = name
        self.results = list(results) or [("empty", None)]
        self.kwargs_seen = []

    def __call__(self, *args, **kwargs):
        self.calls.append(self.name)
        self.kwargs_seen.append(kwargs)
        result = self.results[min(len(self.kwargs_seen) - 1, len(self.results) - 1)]
        if isinstance(result, Exception):
            raise result
        return result


def _corroborate(fields, s2=(("empty", None),), openalex=(("empty", None),),
                 core=(("empty", None),), ndpr=None, core_api_key="core-key"):
    """Run corroborate_abstract with all four sources stubbed.

    Returns (outcome, matched_source, call_order, stubs).
    """
    import enrich_bibliography
    import get_abstract

    calls = []
    stubs = {
        "s2": _ProbeStub(calls, "s2", *s2),
        "openalex": _ProbeStub(calls, "openalex", *openalex),
        "core": _ProbeStub(calls, "core", *core),
    }
    ndpr_stub = _ProbeStub(calls, "ndpr", *(ndpr or ((None, None),)))
    with patch.object(get_abstract, "probe_s2", stubs["s2"]), \
         patch.object(get_abstract, "probe_openalex", stubs["openalex"]), \
         patch.object(get_abstract, "probe_core", stubs["core"]), \
         patch.object(enrich_bibliography, "resolve_ndpr_abstract", ndpr_stub):
        outcome, source = enrich_bibliography.corroborate_abstract(
            fields, "s2-key", "mail@example.com", core_api_key)
    stubs["ndpr"] = ndpr_stub
    return outcome, source, calls, stubs


def test_corroborated_when_claimed_source_returns_same_text():
    outcome, source, calls, _ = _corroborate(
        _fields(), s2=(("ok", CORROBORATE_ABSTRACT),))

    assert (outcome, source) == ("corroborated", "s2")
    # Returns immediately: no further source is spent.
    assert calls == ["s2"]


def test_claimed_source_is_probed_first_and_is_not_masked():
    """A claimed openalex that matches must win even though an s2 probe would
    mismatch. The ORDER assertion is the test -- the outcome alone passes
    even with the order wrong, because a mismatch does not stop the loop."""
    outcome, source, calls, stubs = _corroborate(
        _fields(abstract_source="openalex"),
        s2=(("ok", "Some entirely different text from S2."),),
        openalex=(("ok", CORROBORATE_ABSTRACT),))

    assert (outcome, source) == ("corroborated", "openalex")
    assert calls == ["openalex"]
    assert stubs["s2"].kwargs_seen == []


def test_remaining_sources_follow_the_claimed_one_in_fixed_order():
    outcome, source, calls, _ = _corroborate(
        _fields(abstract_source="OpenAlex "))

    assert (outcome, source) == ("source_empty", None)
    assert calls == ["openalex", "s2", "core"]


def test_corroboration_covers_every_attested_source():
    """The recognized-source set has ONE owner (stamp_evidence); the tuple
    here only fixes probe order. A fifth attested source added there without
    teaching corroboration to probe it would be read as unknown and could
    report a mismatch off a source the entry never claimed."""
    import enrich_bibliography
    from stamp_evidence import ATTESTED_ABSTRACT_SOURCES

    assert (set(enrich_bibliography._API_SOURCES) | {"ndpr"}
            == ATTESTED_ABSTRACT_SOURCES)


def test_transport_then_empty_on_retry_lands_in_source_empty():
    """Deliberate and pinned: the retry's status is the source's verdict, so
    a source that recovers into 'empty' contributes empty, not transport."""
    outcome, source, calls, _ = _corroborate(
        _fields(), s2=(("transport", None), ("empty", None)))

    assert (outcome, source) == ("source_empty", None)
    assert calls == ["s2", "s2", "openalex", "core"]


def test_unknown_claimed_source_uses_default_order_and_never_ndpr():
    outcome, source, calls, stubs = _corroborate(
        _fields(abstract_source="semantic scholar"))

    assert (outcome, source) == ("source_empty", None)
    assert calls == ["s2", "openalex", "core"]
    assert stubs["ndpr"].kwargs_seen == []


def test_mismatch_when_every_answering_source_differs():
    outcome, source, calls, _ = _corroborate(
        _fields(),
        s2=(("ok", "Fabricated text that no API ever served."),),
        openalex=(("ok", "Another different abstract."),))

    assert (outcome, source) == ("mismatch", None)
    assert calls == ["s2", "openalex", "core"]


def test_source_empty_when_no_source_has_an_abstract():
    outcome, source, calls, _ = _corroborate(_fields())

    assert (outcome, source) == ("source_empty", None)
    assert calls == ["s2", "openalex", "core"]


def test_transport_failed_when_every_source_fails_transport():
    outcome, source, calls, _ = _corroborate(
        _fields(),
        s2=(("transport", None),),
        openalex=(("transport", None),),
        core=(("transport", None),))

    assert (outcome, source) == ("transport_failed", None)
    # One retry per source, then give up: two calls each, no third.
    assert calls == ["s2", "s2", "openalex", "openalex", "core", "core"]


def test_retry_after_transport_can_still_corroborate():
    """The retry must actually re-probe, not merely be counted."""
    outcome, source, calls, _ = _corroborate(
        _fields(), s2=(("transport", None), ("ok", CORROBORATE_ABSTRACT)))

    assert (outcome, source) == ("corroborated", "s2")
    assert calls == ["s2", "s2"]


def test_mismatch_outranks_transport():
    outcome, source, _, _ = _corroborate(
        _fields(),
        s2=(("ok", "Different text."),),
        openalex=(("transport", None),),
        core=(("transport", None),))

    assert (outcome, source) == ("mismatch", None)


def test_transport_outranks_source_empty():
    outcome, source, _, _ = _corroborate(
        _fields(), openalex=(("transport", None),))

    assert (outcome, source) == ("transport_failed", None)


def test_probe_exception_is_classified_transport():
    outcome, source, calls, _ = _corroborate(
        _fields(), s2=(RuntimeError("boom"),), openalex=(RuntimeError("boom"),),
        core=(RuntimeError("boom"),))

    assert (outcome, source) == ("transport_failed", None)
    assert calls == ["s2", "s2", "openalex", "openalex", "core", "core"]


def test_ndpr_is_queried_only_when_it_is_the_claimed_source():
    outcome, source, calls, stubs = _corroborate(_fields(abstract_source="core"))

    assert (outcome, source) == ("source_empty", None)
    assert stubs["ndpr"].kwargs_seen == []
    assert "ndpr" not in calls


def test_ndpr_corroborates_when_claimed():
    outcome, source, calls, _ = _corroborate(
        _fields(abstract_source="ndpr"),
        ndpr=((CORROBORATE_ABSTRACT, "ndpr"),))

    assert (outcome, source) == ("corroborated", "ndpr")
    assert calls == ["ndpr"]


def test_claimed_ndpr_falls_through_to_the_api_sources():
    outcome, source, calls, _ = _corroborate(_fields(abstract_source="ndpr"))

    assert (outcome, source) == ("source_empty", None)
    assert calls == ["ndpr", "s2", "openalex", "core"]


def test_ndpr_outage_reads_as_transport_failed_not_source_empty():
    """RED before the fix: resolve_ndpr_abstract's blanket except turned an
    NDPR outage into (None, None) -> PROBE_EMPTY -> source_empty. With
    propagation, _probe_candidate's own except reads it as a transport
    non-answer, which also counts toward the corroboration breaker streak
    -- an outage IS a network non-answer."""
    import enrich_bibliography
    import get_abstract
    import search_ndpr
    calls = []
    with patch.object(search_ndpr, "search_ndpr_candidates",
                      side_effect=RuntimeError("Network error fetching sitemap")), \
         patch.object(get_abstract, "probe_s2",
                      _ProbeStub(calls, "s2", ("empty", None))), \
         patch.object(get_abstract, "probe_openalex",
                      _ProbeStub(calls, "openalex", ("empty", None))), \
         patch.object(get_abstract, "probe_core",
                      _ProbeStub(calls, "core", ("empty", None))):
        outcome, source = enrich_bibliography.corroborate_abstract(
            _fields(abstract_source="ndpr"), "s2-key", "mail@example.com",
            "core-key")
    assert (outcome, source) == ("transport_failed", None)


def test_whitespace_and_backslash_folded_text_still_corroborates():
    """Comparison goes through stamp_evidence.abstract_texts_agree, which
    folds runs of whitespace and drops backslashes -- a raw `fetched == bib`
    comparison fails this."""
    fields = _fields(abstract="A  \\emph{cat}\nsat   on the mat.\n")
    outcome, source, _, _ = _corroborate(
        fields, s2=(("ok", "A emph{cat} sat on the mat."),))

    assert (outcome, source) == ("corroborated", "s2")


def test_genuinely_different_text_is_not_folded_into_a_match():
    fields = _fields(abstract="A  \\emph{cat}\nsat   on the mat.\n")
    outcome, source, _, _ = _corroborate(
        fields, s2=(("ok", "A dog sat on the mat."),))

    assert (outcome, source) == ("mismatch", None)


# phillit-service run fc7edbffba104b6b: a researcher copied an OpenAlex
# abstract with its curly quotes straightened; nothing else differed.
STRAIGHT = 'The "capacitarian" view -- a claim about \'capacities\' --- holds.'
CURLY = 'The \u201ccapacitarian\u201d view\u2014a claim about \u2018capacities\u2019 \u2013 holds.'


def test_straightened_quotes_and_latex_dashes_still_corroborate():
    outcome, source, _, _ = _corroborate(
        _fields(abstract=STRAIGHT), s2=(("ok", CURLY),))

    assert (outcome, source) == ("corroborated", "s2")


def test_latex_quotes_corroborate_against_curly_ones():
    outcome, source, _, _ = _corroborate(
        _fields(abstract="The ``capacitarian'' view and `capacities'."),
        s2=(("ok", "The \u201ccapacitarian\u201d view and \u2018capacities\u2019."),))

    assert (outcome, source) == ("corroborated", "s2")


def test_curly_bib_corroborates_against_a_straightened_source():
    outcome, source, _, _ = _corroborate(
        _fields(abstract=CURLY), s2=(("ok", STRAIGHT),))

    assert (outcome, source) == ("corroborated", "s2")


def test_typography_fold_does_not_hide_a_changed_word():
    outcome, source, _, _ = _corroborate(
        _fields(abstract=STRAIGHT),
        s2=(("ok", CURLY.replace("capacitarian", "capabilitarian")),))

    assert (outcome, source) == ("mismatch", None)


@pytest.mark.parametrize("bib, fetched", [
    ("it's", "it\u2019s"), ("it's", "it\u2018s"), ("it's", "it\u201as"),
    ("it's", "it\u201bs"), ("f'", "f\u2032"), ("it's", "it\u02bcs"),
    ('a "b" c', "a \u201cb\u201d c"), ('a "b" c', "a \u201eb\u201f c"),
    ('a "b" c', "a \u2033b\u2033 c"), ("a ``b'' c", 'a "b" c'), ("a `b' c", "a 'b' c"),
    ("a-b", "a\u2010b"), ("a-b", "a\u2011b"), ("a-b", "a\u2012b"),
    ("a--b", "a\u2013b"), ("a---b", "a\u2014b"), ("a-b", "a\u2015b"),
    ("a -- b", "a\u2014b"), ("a - b", "a\u2e3ab"), ("a-b", "a\u2e3bb"),
    ("a\u00a0\u2014\u2009b", "a - b"), ("wait...", "wait\u2026"),
    ('a "b" c', "a \u2018\u2018b\u2019\u2019 c"),
])
def test_typography_fold_table(bib, fetched):
    from stamp_evidence import abstract_texts_agree

    assert abstract_texts_agree(fetched=fetched, existing=bib)


@pytest.mark.parametrize("bib, fetched", [
    ("This paper argues.", "Abstract This paper argues."),
    ("This paper argues.", "ABSTRACT This paper argues."),
    ("This paper argues.", "Abstract: This paper argues."),
    ("This paper argues.", "Abstract. This paper argues."),
    ("This paper argues.", "AbstractThis paper argues."),
    ("This paper argues.", "ABSTRACTThis paper argues."),
    ("This paper argues.", "abstract This paper argues."),
    ('"Fake news" is old.', 'Abstract "Fake news" is old.'),
    ("Abstract This paper argues.", "This paper argues."),   # either side
    ("Abstract: This paper argues.", "ABSTRACT This paper argues."),
    ("This paper argues.", "Abstract \u2014 This paper argues."),
    ("This paper argues.", "Abstract--This paper argues."),
    ("'Title' is a paper.", "Abstract 'Title' is a paper."),
    ("This paper argues.", "Abstract - This paper argues."),
    ("This paper argues.", "Abstract.This paper argues."),
])
def test_a_leading_abstract_label_is_ignored(bib, fetched):
    from stamp_evidence import abstract_texts_agree

    assert abstract_texts_agree(fetched=fetched, existing=bib)


@pytest.mark.parametrize("bib, fetched", [
    ("objects are causally inert.", "Abstract objects are causally inert."),
    ("This paper argues.", "Abstracts This paper argues."),
    ("This paper argues.", "In the abstract This paper argues."),
    ("This paper argues.", "Abstract Abstract This paper argues."),   # one label only
    ("type theories are old.", "Abstract-type theories are old."),     # a compound
    ("He wrote no.", "He wrote Abstract: no."),                         # anchored
    ("this paper argues.", "Abstract this paper argues."),   # kept: missed, never wrong
    ("2020 was a year.", "Abstract 2020 was a year."),       # a digit is not a capital
])
def test_abstract_label_strip_keeps_real_words(bib, fetched):
    from stamp_evidence import abstract_texts_agree

    assert not abstract_texts_agree(fetched=fetched, existing=bib)


def test_abstract_label_strip_accepted_residual_and_strict_hash():
    from stamp_evidence import abstract_hash, abstract_texts_agree

    # Accepted: a capitalized real word after "Abstract" reads as a label.
    assert abstract_texts_agree(fetched="Abstract Expressionism is a movement.", existing="Expressionism is a movement.")
    # The strip lives in the comparison only, never in the ledger hash.
    assert abstract_hash("Abstract: This paper argues.") != abstract_hash("This paper argues.")


@pytest.mark.parametrize("bib, fetched", [
    ("1-2", "1\u22122"),                 # a minus sign is not a dash
    ('a "b" c', "a \u00abb\u00bb c"),   # guillemets stay distinct
    ("it's", 'it"s'),                    # quote kinds stay distinct
    ("re-sign", "resign"),               # a dash is folded, never dropped
])
def test_typography_fold_keeps_distinctions(bib, fetched):
    from stamp_evidence import abstract_texts_agree

    assert not abstract_texts_agree(fetched=fetched, existing=bib)


def test_abstract_hash_keeps_its_strict_form():
    """The fold lives in the comparison only: abstract_hash is the ledger's
    abstract_sha256, and folding it would orphan every existing ledger."""
    import hashlib
    from stamp_evidence import abstract_hash

    assert abstract_hash(STRAIGHT) != abstract_hash(CURLY)
    assert abstract_hash(CURLY) == hashlib.sha256(CURLY.encode("utf-8")).hexdigest()


def test_prefilled_straight_quotes_attest_then_pass_candidacy_and_corroboration(tmp_path, monkeypatch):
    """The reported entry's whole chain: the pre-filled check attests the bib's
    OWN text (ledger hash of the straight-quoted text), the barrier's
    candidacy accepts it, and the live probe corroborates it."""
    import enrich_bibliography
    from stamp_evidence import abstract_hash, attest_abstract, parse_entry_fields

    bib = _prefilled_bib(tmp_path, abstract=STRAIGHT)
    monkeypatch.setattr(enrich_bibliography, 'resolve_abstract_for_entry',
                        lambda *a, **k: (CURLY, 'openalex'))
    stats = enrich_bibliography.enrich_bibliography(bib, None, '', '', '')
    assert stats['prefilled_attested'] == 1
    rec = json.loads(
        (tmp_path / "intermediate_files" / "json"
         / "enrichment_ledger-literature-domain-1.json").read_text(encoding='utf-8'))['entries']['k1']
    assert rec['abstract_sha256'] == abstract_hash(STRAIGHT)
    fields = parse_entry_fields(bib.read_text(encoding='utf-8'))
    assert fields['abstract'] == STRAIGHT
    assert attest_abstract(fields, rec)
    outcome, source, _, _ = _corroborate(fields, openalex=(("ok", CURLY),))
    assert (outcome, source) == ("corroborated", "openalex")


def test_entry_without_abstract_text_is_source_empty_without_fetching():
    """Nothing to corroborate: fail closed, but never as 'mismatch' -- that
    bucket must mean "fetched and differed" for the corroboration
    measurement."""
    outcome, source, calls, _ = _corroborate(_fields(abstract=None))

    assert (outcome, source) == ("source_empty", None)
    assert calls == []


def test_abstract_that_normalizes_to_nothing_is_not_corroborable():
    """Backslashes and whitespace are folded by the hash, so an abstract
    made only of them would match any text that also folded to nothing --
    a vacuous comparison, not evidence."""
    outcome, source, calls, _ = _corroborate(
        _fields(abstract="\\\\ \\\\ \\\\ \\\\ \\\\ \\\\"),
        s2=(("ok", "   "),))

    assert (outcome, source) == ("source_empty", None)
    assert calls == []


def test_entry_without_identifiers_probes_nothing():
    outcome, source, calls, _ = _corroborate(_fields(doi=None, title=None))

    assert (outcome, source) == ("source_empty", None)
    assert calls == []


def test_title_only_entry_probes_core_alone():
    """s2 and openalex need a DOI here (there is no s2_id on a bib entry)."""
    outcome, source, calls, _ = _corroborate(_fields(doi=None))

    assert (outcome, source) == ("source_empty", None)
    assert calls == ["core"]


def test_core_is_skipped_without_a_core_key():
    outcome, source, calls, _ = _corroborate(_fields(), core_api_key="")

    assert (outcome, source) == ("source_empty", None)
    assert calls == ["s2", "openalex"]


def test_identity_comes_from_the_entry_fields():
    _, _, _, stubs = _corroborate(_fields())

    s2_kwargs = stubs["s2"].kwargs_seen[0]
    assert s2_kwargs["doi"] == "10.1234/test"  # https://doi.org/ prefix stripped
    core_kwargs = stubs["core"].kwargs_seen[0]
    assert core_kwargs["doi"] == "10.1234/test"
    assert core_kwargs["title"] == "A Test Paper"
    assert core_kwargs["author"] == "Doe"
    assert core_kwargs["year"] == 2020
    openalex_kwargs = stubs["openalex"].kwargs_seen[0]
    assert openalex_kwargs["doi"] == "10.1234/test"


def test_ndpr_receives_title_and_author_only():
    _, _, _, stubs = _corroborate(_fields(abstract_source="ndpr"))

    args_or_kwargs = stubs["ndpr"].kwargs_seen[0]
    assert args_or_kwargs.get("title") == "A Test Paper"
    assert args_or_kwargs.get("author") == "Doe"


def test_get_author_last_name_fixes_the_split_and_braces_only():
    g = lambda a: eb.get_author_last_name({"fields": {"author": a}})
    assert g("{Smith and Jones Institute} and Doe, Jane") == "Smith and Jones Institute"
    assert g("{{ACM} and IEEE Committee}") == "ACM and IEEE Committee"
    assert g("{Research {and} Development Council}") == "Research and Development Council"
    assert g("{B}rown, John") == "Brown"
    # One outer brace group: the group is unwrapped (repeatedly) and the
    # comma rule applies to its CONTENT, because this is SEARCH TEXT -- an
    # NDPR slug match, a CORE query, an S2 author term. A comma in the
    # result would defeat every one of those matchers.
    assert g("{Doe, Jane}") == "Doe"
    assert g("{van der Deijl, Willem}") == "van der Deijl"
    assert g("{Smith, Jones and Lee Institute}") == "Smith"
    assert g("{{Doe, Jane}}") == "Doe"
    assert g("Doe, Jane and Smith, John") == "Doe"
    # Unchanged token rule for ordinary comma-less names.
    assert g("Willem van der Deijl") == "Deijl"
    assert g("") is None
    # LaTeX escape groups are kept, never stripped as case-protection braces.
    assert g('M{\\"u}ller, Eva') == 'M{\\"u}ller'
    assert g('Bergvall-K{\\aa}reborn, Birgitta') == 'Bergvall-K{\\aa}reborn'
    assert g('Mendon{\\c{c}}a, Ana') == 'Mendon{\\c{c}}a'
    assert g('{\\O}stergaard, Jens') == '{\\O}stergaard'
    assert g('C\\^{o}t\\\'{e}-Bouchard, Charles') == 'C\\^{o}t\\\'{e}-Bouchard'


def test_is_one_brace_group_recognizes_only_a_single_outer_group():
    f = eb._is_one_brace_group
    assert f("{a}") is True
    assert f("{{ACM} and IEEE}") is True
    assert f("{a}x{b}") is False       # first group closes early
    assert f("{a}}") is False          # closes early, trailing brace
    assert f("{{a}") is False          # never closes
    assert f("a") is False             # no braces at all
    # Empty group: len 2 and balanced, so the scanner says True. Harmless --
    # get_author_last_name then yields '' and returns None.
    assert f("{}") is True
    # escaped brace counted as structural: accepted limitation
    assert f(r"{Research \{Lab}") is False


def test_ndpr_probe_falls_back_to_the_editor_surname():
    """An edited volume's NDPR header names its editors (get_ndpr_surname);
    the API sources keep the author-only surname."""
    _, _, _, stubs = _corroborate(_fields(abstract_source="ndpr", author=None,
                                          editor="Roe, Ann and Poe, Bo"))
    assert stubs["ndpr"].kwargs_seen[0].get("author") == "Roe"


# --- PL-55: one dead source stops only its own probes ---

def _corroborate_with_health(health, fields, **kw):
    """_corroborate with a shared SourceHealth passed through."""
    import enrich_bibliography
    import get_abstract

    calls = []
    stubs = {
        "s2": _ProbeStub(calls, "s2", *kw.get("s2", (("empty", None),))),
        "openalex": _ProbeStub(calls, "openalex", *kw.get("openalex", (("empty", None),))),
        "core": _ProbeStub(calls, "core", *kw.get("core", (("empty", None),))),
    }
    with patch.object(get_abstract, "probe_s2", stubs["s2"]), \
         patch.object(get_abstract, "probe_openalex", stubs["openalex"]), \
         patch.object(get_abstract, "probe_core", stubs["core"]):
        outcome, source = enrich_bibliography.corroborate_abstract(
            fields, "s2-key", "mail@example.com", "core-key", health=health)
    return outcome, source, calls


def test_a_dead_source_is_stopped_after_its_own_streak():
    """CORE fails on transport for three probes in a row (each with its one
    retry): from then on CORE is never asked, while s2 still is."""
    import enrich_bibliography as eb
    health = eb.SourceHealth()
    core_only = _fields(abstract_source="core", doi=None)
    for n in range(3):
        outcome, _, calls = _corroborate_with_health(
            health, core_only, core=(("transport", None),))
        assert outcome == "transport_failed"
        # the probe and its one retry, then no retry once the streak began
        assert calls == (["core", "core"] if n == 0 else ["core"])
    assert health.is_stopped("core")
    outcome, _, calls = _corroborate_with_health(
        health, core_only, core=(("transport", None),))
    assert calls == []                          # no request to a stopped source
    assert outcome == "transport_failed"        # a non-answer, never "empty"
    # A claimed-core entry WITH a DOI still reaches the live s2 fallback.
    outcome, source, calls = _corroborate_with_health(
        health, _fields(abstract_source="core"),
        s2=(("ok", CORROBORATE_ABSTRACT),))
    assert (outcome, source) == ("corroborated", "s2")
    assert "core" not in calls
    assert not health.is_stopped("s2")


def test_a_stopped_source_with_empty_fallbacks_is_not_an_authoritative_empty():
    import enrich_bibliography as eb
    health = eb.SourceHealth(max_consecutive=1)
    _corroborate_with_health(health, _fields(abstract_source="core"),
                             core=(("transport", None),))
    assert health.is_stopped("core")
    outcome, _, calls = _corroborate_with_health(
        health, _fields(abstract_source="core"))
    assert calls == ["s2", "openalex"]
    assert outcome == "transport_failed"


def test_a_zero_network_empty_does_not_reset_a_streak():
    """A DOI-less entry gives s2 nothing to ask: that empty says nothing
    about whether s2 is up, so it must not reset s2's streak."""
    import enrich_bibliography as eb
    health = eb.SourceHealth(max_consecutive=2)
    _corroborate_with_health(health, _fields(), s2=(("transport", None),))
    # Claimed s2, no DOI: s2 and openalex are unaskable; core answers empty.
    _corroborate_with_health(health, _fields(doi=None))
    assert not health.is_stopped("s2")
    _corroborate_with_health(health, _fields(), s2=(("transport", None),))
    assert health.is_stopped("s2")


def test_a_real_answer_resets_the_streak_and_the_report_counts_probes():
    import enrich_bibliography as eb
    health = eb.SourceHealth(max_consecutive=2)
    _corroborate_with_health(health, _fields(), s2=(("transport", None),))
    _corroborate_with_health(health, _fields(), s2=(("empty", None),))
    _corroborate_with_health(health, _fields(), s2=(("transport", None),))
    assert not health.is_stopped("s2")
    rep = health.report()["s2"]
    assert rep["probes"] == 3
    assert rep["answers"] == 1
    assert rep["transport_failures"] == 2
    assert rep["stopped"] is False
    assert isinstance(rep["seconds"], float)


def test_no_source_is_asked_after_stop_at():
    """PL-55: an entry in flight at the sweep's deadline asks no further
    source; it reads as a transport non-answer, not as an empty."""
    import time
    import enrich_bibliography as eb
    import get_abstract
    calls = []
    stubs = {n: _ProbeStub(calls, n, ("empty", None)) for n in ("s2", "openalex", "core")}
    with patch.object(get_abstract, "probe_s2", stubs["s2"]), \
         patch.object(get_abstract, "probe_openalex", stubs["openalex"]), \
         patch.object(get_abstract, "probe_core", stubs["core"]):
        outcome, _ = eb.corroborate_abstract(_fields(), "k", "m@example.com", "c",
                                             stop_at=time.monotonic() - 1)
    assert calls == [] and outcome == "transport_failed"


# =============================================================================
# Abstract lookups by database id (PL-70): --source-ids, identity-checked,
# no fallback. The bib step does not pass the flag yet.
# =============================================================================

_TRUST_NO_DOI = """@article{muller2019trust,
  author = {Müller, Anna},
  title = {On the Nature of Trust},
  journal = {Ethics},
  year = {2019},
  keywords = {trust, High},
}"""

_TRUST_BOOK_NO_DOI = """@book{muller2019book,
  author = {Müller, Anna},
  title = {On the Nature of Trust},
  publisher = {Oxford University Press},
  year = {2019},
  keywords = {trust, INCOMPLETE, High},
}"""

_TRUST_TEXT = ("A long and usable abstract about trust, its grounds and its limits, "
               "written for the people who study it.")


def _meta(title="On the Nature of Trust", authors=("Anna Müller",), year=2019):
    import bib_build
    return bib_build.normalize("s2", {
        "title": title, "authors": [{"name": a} for a in authors], "year": year})


class _IdWorld:
    """A fake database for by-id lookups: counts every probe and every
    fallback route that must stay unused."""

    def __init__(self, monkeypatch, answers):
        import get_abstract
        import enrich_bibliography
        self.probes = []
        self.fallbacks = []
        answers = dict(answers)

        def probe(source, id_, ctx, *, keys):
            self.probes.append((source, id_))
            return answers[(source, id_)]

        monkeypatch.setattr(get_abstract, "probe_by_id", probe)
        monkeypatch.setattr(get_abstract, "resolve_abstract",
                            lambda **k: (self.fallbacks.append("chain"), (None, None))[1])
        monkeypatch.setattr(enrich_bibliography, "resolve_ndpr_abstract",
                            lambda *a, **k: (self.fallbacks.append("ndpr"), (None, None))[1])


def _run_ids(tmp_path, bib_text, ids, **kw):
    import enrich_bibliography
    bib = tmp_path / "test.bib"
    bib.write_text(bib_text, encoding="utf-8")
    stats = enrich_bibliography.enrich_bibliography(
        bib, None, None, None, kw.pop("core_key", None), source_ids=ids, **kw)
    ledger = json.loads((tmp_path / "intermediate_files" / "json"
                         / "enrichment_ledger-test.json").read_text(encoding="utf-8"))
    return stats, bib.read_text(encoding="utf-8"), ledger["entries"]


class TestSourceIds:

    def test_a_confirmed_lookup_fills_the_abstract_and_records_the_id(self, tmp_path, monkeypatch):
        import stamp_evidence
        world = _IdWorld(monkeypatch, {("s2", "abc"): ("ok", _TRUST_TEXT, _meta())})
        stats, text, entries = _run_ids(
            tmp_path, _TRUST_NO_DOI, {"muller2019trust": {"source": "s2", "id": "abc"}})
        assert world.probes == [("s2", "abc")] and world.fallbacks == []
        assert _TRUST_TEXT in text and "abstract_source = {s2}" in text
        rec = entries["muller2019trust"]
        assert rec["abstract_source"] == "s2"
        assert rec["abstract_sha256"] == stamp_evidence.abstract_hash(_TRUST_TEXT)
        assert rec["id_lookup"] == {"source": "s2", "id": "abc", "outcome": "ok"}
        assert stats["enriched"] == 1 and stats["id_lookups"] == {"ok": 1}

    def test_id_mismatch_does_not_fall_back(self, tmp_path, monkeypatch):
        world = _IdWorld(monkeypatch, {
            ("s2", "abc"): ("ok", _TRUST_TEXT, _meta(title="Trust and Betrayal"))})
        stats, text, entries = _run_ids(
            tmp_path, _TRUST_NO_DOI, {"muller2019trust": {"source": "s2", "id": "abc"}})
        assert world.fallbacks == []          # no title search, no other route
        assert "abstract =" not in text and "INCOMPLETE" in text
        assert entries["muller2019trust"]["id_lookup"]["outcome"] == "mismatch"
        assert "abstract_source" not in entries["muller2019trust"]
        assert stats["id_lookups"] == {"mismatch": 1}

    def test_an_abstaining_check_grants_nothing(self, tmp_path, monkeypatch):
        world = _IdWorld(monkeypatch, {
            ("s2", "abc"): ("ok", _TRUST_TEXT, _meta(year=None))})
        _, text, entries = _run_ids(
            tmp_path, _TRUST_NO_DOI, {"muller2019trust": {"source": "s2", "id": "abc"}})
        assert world.fallbacks == [] and "abstract =" not in text
        assert entries["muller2019trust"]["id_lookup"]["outcome"] == "abstained"

    @pytest.mark.parametrize("answer,outcome", [
        (("not_found", None, None), "not_found"),
        (("transport", None, None), "unavailable"),
        (("empty", None, _meta()), "no_abstract"),
    ])
    def test_no_confirmed_abstract_means_none_from_any_route(
            self, tmp_path, monkeypatch, answer, outcome):
        world = _IdWorld(monkeypatch, {("openalex", "W1"): answer})
        stats, text, entries = _run_ids(
            tmp_path, _TRUST_BOOK_NO_DOI, {"muller2019book": {"source": "openalex", "id": "W1"}})
        # Neither the title search nor NDPR (a book with High importance) is tried.
        assert world.fallbacks == []
        assert "abstract =" not in text and "INCOMPLETE" in text
        assert entries["muller2019book"]["id_lookup"] == {
            "source": "openalex", "id": "W1", "outcome": outcome}
        assert stats["marked_incomplete"] == 1

    def test_a_probe_that_raises_is_unavailable(self, tmp_path, monkeypatch):
        import get_abstract

        def boom(*a, **k):
            raise RuntimeError("shape")

        _IdWorld(monkeypatch, {})
        monkeypatch.setattr(get_abstract, "probe_by_id", boom)
        _, _, entries = _run_ids(
            tmp_path, _TRUST_NO_DOI, {"muller2019trust": {"source": "s2", "id": "abc"}})
        assert entries["muller2019trust"]["id_lookup"]["outcome"] == "unavailable"

    def test_cache_hit_rechecks_identity_for_another_entry(self, tmp_path, monkeypatch):
        """One id, two entries: the second is served from the cache, with the
        record the first found, and is checked against its own identity."""
        world = _IdWorld(monkeypatch, {("s2", "abc"): ("ok", _TRUST_TEXT, _meta())})
        other = _TRUST_NO_DOI.replace("muller2019trust", "other2019trust") \
                             .replace("On the Nature of Trust", "A Different Paper")
        stats, text, entries = _run_ids(
            tmp_path, _TRUST_NO_DOI + "\n\n" + other,
            {"muller2019trust": {"source": "s2", "id": "abc"},
             "other2019trust": {"source": "s2", "id": "abc"}})
        assert world.probes == [("s2", "abc")]           # the second was a cache hit
        assert entries["muller2019trust"]["id_lookup"]["outcome"] == "ok"
        assert entries["other2019trust"]["id_lookup"]["outcome"] == "mismatch"
        assert text.count(_TRUST_TEXT) == 1
        assert world.fallbacks == []

    def test_an_entry_with_a_doi_or_without_an_id_takes_the_usual_route(
            self, tmp_path, monkeypatch):
        import enrich_bibliography
        calls = []
        monkeypatch.setattr(
            enrich_bibliography, "resolve_abstract_for_entry",
            lambda entry, *a, **k: (calls.append((entry["key"], sorted(k))), (None, None))[1])
        two = SAMPLE_ENTRY_NO_ABSTRACT + "\n\n" + _TRUST_NO_DOI
        _run_ids(tmp_path, two, {"frankfurt1971freedom": {"source": "s2", "id": "abc"}})
        # The first has a DOI (the id is not used); the second has no id.
        assert calls == [("frankfurt1971freedom", ["accept"]), ("muller2019trust", ["accept"])]

    def test_without_the_flag_nothing_changes(self, tmp_path, monkeypatch):
        import enrich_bibliography
        monkeypatch.setattr(enrich_bibliography, "resolve_abstract_for_entry",
                            lambda *a, **k: (_TRUST_TEXT, "s2"))
        stats, _, entries = _run_ids(tmp_path, _TRUST_NO_DOI, None)
        assert "id_lookups" not in stats
        assert "id_lookup" not in entries["muller2019trust"]

    def test_a_prefilled_abstract_is_attested_by_the_id_alone(self, tmp_path, monkeypatch):
        prefilled = _TRUST_NO_DOI.replace("  keywords", f"  abstract = {{{_TRUST_TEXT}}},\n  keywords")
        world = _IdWorld(monkeypatch, {("s2", "abc"): ("ok", _TRUST_TEXT, _meta())})
        stats, _, entries = _run_ids(
            tmp_path, prefilled, {"muller2019trust": {"source": "s2", "id": "abc"}})
        assert stats["prefilled_attested"] == 1 and world.fallbacks == []
        assert entries["muller2019trust"]["abstract_source"] == "s2"

        # Another work's record does not attest it, and nothing else is asked.
        world = _IdWorld(monkeypatch, {
            ("s2", "def"): ("ok", _TRUST_TEXT, _meta(authors=("Hans Schmidt",)))})
        (tmp_path / "intermediate_files" / "json" / "enrichment_ledger-test.json").unlink()
        stats, _, entries = _run_ids(
            tmp_path, prefilled, {"muller2019trust": {"source": "s2", "id": "def"}})
        assert stats["prefilled_unverified"] == 1 and world.fallbacks == []
        assert "abstract_source" not in entries["muller2019trust"]
        assert entries["muller2019trust"]["id_lookup"]["outcome"] == "mismatch"

    def test_a_failed_lookup_keeps_a_prior_attestation(self, tmp_path, monkeypatch):
        """Replacing an unusable abstract by id fails: the entry's earlier
        ledger record stays and gains the reason."""
        import stamp_evidence
        stub = "Keywords: trust, ethics"
        entry = _TRUST_NO_DOI.replace("  keywords", f"  abstract = {{{stub}}},\n  abstract_source = {{s2}},\n  keywords")
        ledger_dir = tmp_path / "intermediate_files" / "json"
        ledger_dir.mkdir(parents=True)
        prior = {"abstract_source": "s2", "abstract_sha256": stamp_evidence.abstract_hash(stub)}
        (ledger_dir / "enrichment_ledger-test.json").write_text(json.dumps(
            {"schema_version": 1, "bib_file": "test.bib",
             "entries": {"muller2019trust": prior}}), encoding="utf-8")
        world = _IdWorld(monkeypatch, {("s2", "abc"): ("not_found", None, None)})
        _, text, entries = _run_ids(
            tmp_path, entry, {"muller2019trust": {"source": "s2", "id": "abc"}})
        assert world.fallbacks == [] and stub in text
        assert entries["muller2019trust"]["abstract_sha256"] == prior["abstract_sha256"]
        assert entries["muller2019trust"]["id_lookup"]["outcome"] == "not_found"

    def test_summary_names_the_id_outcomes_only_when_there_are_some(self):
        import enrich_bibliography
        base = {'total': 1, 'already_had_abstract': 0, 'enriched': 0,
                'marked_incomplete': 1, 'sources': {}, 'incomplete_keys': ['k']}
        assert not any("Id lookups" in l for l in enrich_bibliography.summary_lines(base))
        lines = enrich_bibliography.summary_lines(
            dict(base, id_lookups={"ok": 2, "mismatch": 1}))
        assert "  Id lookups: mismatch=1, ok=2" in lines


class TestSourceIdsFlag:

    def _main(self, monkeypatch, tmp_path, *args):
        import enrich_bibliography
        seen = {}
        monkeypatch.setattr(
            enrich_bibliography, "enrich_bibliography",
            lambda *a, **k: (seen.update(k), {'total': 0, 'already_had_abstract': 0,
                                              'enriched': 0, 'marked_incomplete': 0,
                                              'sources': {}})[1])
        bib = tmp_path / "literature-domain-1.bib"
        bib.write_text(SAMPLE_ENTRY_NO_ABSTRACT, encoding="utf-8")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(sys, "argv", ["enrich_bibliography.py", str(bib), *args])
        with pytest.raises(SystemExit) as exc:
            enrich_bibliography.main()
        return exc.value.code, seen

    def test_the_flag_reads_the_file_with_the_one_reader(self, monkeypatch, tmp_path):
        import bib_build
        ids = {"k": {"source": "core", "id": "5"}}
        path = tmp_path / "source_ids-domain-1.json"
        bib_build.write_source_ids(path, ids)
        code, seen = self._main(monkeypatch, tmp_path, "--source-ids", str(path))
        assert code == 0 and seen["source_ids"] == ids

    def test_no_flag_means_no_ids(self, monkeypatch, tmp_path):
        code, seen = self._main(monkeypatch, tmp_path)
        assert code == 0 and seen["source_ids"] is None

    def test_a_bad_file_is_a_configuration_error(self, monkeypatch, tmp_path, capsys):
        path = tmp_path / "bad.json"
        path.write_text('{"version": 9, "entries": {}}', encoding="utf-8")
        code, seen = self._main(monkeypatch, tmp_path, "--source-ids", str(path))
        assert code == 2 and seen == {}
        assert "source ids" in capsys.readouterr().err


# =============================================================================
# Corroboration by database id (PL-70): for an entry without a DOI,
# the barrier's live check asks the work's own verified id, LIVE (never the
# abstract cache), checks the record is the entry, and tries no other route.
# =============================================================================

_ID_FIELDS = {"author": "Müller, Anna", "title": "On the Nature of Trust",
              "journal": "Ethics", "year": "2019", "abstract": _TRUST_TEXT,
              "abstract_source": "s2"}


def _corroborate_by_id(monkeypatch, answers, fields=None, ids=None, **kw):
    """corroborate_abstract with ids; every DOI/title probe must stay unused."""
    import get_abstract
    probes, others = [], []

    def probe(source, id_, ctx, *, keys):
        probes.append((source, id_))
        ans = answers[len(probes) - 1] if len(probes) <= len(answers) else answers[-1]
        if isinstance(ans, Exception):
            raise ans
        return ans

    monkeypatch.setattr(get_abstract, "probe_by_id", probe)
    for name in ("probe_s2", "probe_openalex", "probe_core"):
        monkeypatch.setattr(get_abstract, name,
                            lambda *a, _n=name, **k: (others.append(_n), ("ok", _TRUST_TEXT))[1])
    monkeypatch.setattr(eb, "resolve_ndpr_abstract",
                        lambda *a, **k: (others.append("ndpr"), (_TRUST_TEXT, "ndpr"))[1])
    out = eb.corroborate_abstract(dict(fields or _ID_FIELDS), "s2-key", "m@example.org",
                                  "core-key", ids=ids or {"source": "s2", "id": "abc"}, **kw)
    return out, probes, others


class TestCorroborateById:

    def test_the_entry_s_own_record_corroborates(self, monkeypatch):
        out, probes, others = _corroborate_by_id(monkeypatch, [("ok", _TRUST_TEXT, _meta())])
        assert out == ("corroborated", "s2")
        assert probes == [("s2", "abc")] and others == []

    def test_wrong_edition_grants_nothing(self, monkeypatch):
        # Same title, same author, the same abstract text: another year that
        # no reissue rule relates. The identity check refuses before any text
        # is compared, and no other source is tried.
        out, probes, others = _corroborate_by_id(
            monkeypatch, [("ok", _TRUST_TEXT, _meta(year=2011))])
        assert out == (eb.ID_NAMES_ANOTHER_WORK, None)
        assert probes == [("s2", "abc")] and others == []

    def test_subtitle_variant_other_year_grants_nothing(self, monkeypatch):
        out, _probes, others = _corroborate_by_id(
            monkeypatch, [("ok", _TRUST_TEXT,
                           _meta(title="On the Nature of Trust: A Reply", year=2021))])
        assert out == (eb.ID_NAMES_ANOTHER_WORK, None) and others == []

    def test_an_abstaining_identity_check_grants_nothing(self, monkeypatch):
        out, _probes, _others = _corroborate_by_id(
            monkeypatch, [("ok", _TRUST_TEXT, _meta(year=None))])
        assert out == (eb.ID_NAMES_ANOTHER_WORK, None)

    def test_buckets_stay_distinct_and_none_grants(self, monkeypatch):
        cases = [
            ([("ok", "Another text entirely, about something else." * 3, _meta())], "mismatch"),
            ([("empty", None, _meta())], "source_empty"),
            ([("ok", "", _meta())], "source_empty"),
            ([("ok", None, _meta())], "source_empty"),
            ([("not_found", None, None)], "source_empty"),
            ([("transport", None, None)], "transport_failed"),
            ([RuntimeError("shape")], "transport_failed"),
            ([("empty", None, _meta(title="Another Book"))], eb.ID_NAMES_ANOTHER_WORK),
        ]
        for answers, outcome in cases:
            out, _probes, others = _corroborate_by_id(monkeypatch, answers)
            assert out == (outcome, None), (answers, out)
            assert others == []

    def test_one_retry_on_transport(self, monkeypatch):
        out, probes, _ = _corroborate_by_id(
            monkeypatch, [("transport", None, None), ("ok", _TRUST_TEXT, _meta())])
        assert out == ("corroborated", "s2") and len(probes) == 2

    def test_a_fallback_is_never_credited_to_the_failed_source(self, monkeypatch):
        # The id's source is down. CORE would serve the same text by title,
        # but the id route asks nothing else: no grant, credited to nobody.
        fields = dict(_ID_FIELDS, abstract_source="core")
        out, probes, others = _corroborate_by_id(
            monkeypatch, [("transport", None, None)], fields=fields,
            ids={"source": "core", "id": "77"})
        assert out == ("transport_failed", None)
        assert probes == [("core", "77"), ("core", "77")] and others == []

    def test_health_and_stop_at_apply(self, monkeypatch):
        import time
        health = eb.SourceHealth()
        out, probes, _ = _corroborate_by_id(monkeypatch, [("ok", _TRUST_TEXT, _meta())],
                                            health=health)
        assert out[0] == "corroborated" and health.report()["s2"]["answers"] == 1
        out, probes, _ = _corroborate_by_id(monkeypatch, [("ok", _TRUST_TEXT, _meta())],
                                            stop_at=time.monotonic() - 1)
        assert out == ("transport_failed", None) and probes == []

    def test_entry_with_doi_ignores_ids(self, monkeypatch):
        fields = dict(_ID_FIELDS, doi="10.1/trust")
        out, probes, others = _corroborate_by_id(
            monkeypatch, [("ok", _TRUST_TEXT, _meta())], fields=fields)
        assert probes == []                       # the DOI keeps its route
        assert out == ("corroborated", "s2") and others[0] == "probe_s2"

    def test_the_probe_is_live_never_the_cache(self, monkeypatch):
        import get_abstract
        # Warm the by-id cache with the entry's own text ...
        monkeypatch.setattr(get_abstract, "probe_by_id",
                            lambda s, i, c, *, keys: ("ok", _TRUST_TEXT, _meta()))
        assert get_abstract.resolve_abstract_by_id(
            "s2", "abc", s2_api_key=None, openalex_email=None, core_api_key=None)[0] == "ok"
        # ... then the source goes down: nothing is granted from the cache.
        out, probes, _ = _corroborate_by_id(monkeypatch, [("transport", None, None)])
        assert out == ("transport_failed", None) and len(probes) == 2


def test_an_abstract_with_unbalanced_braces_is_not_inserted(tmp_path, monkeypatch):
    """A lone brace (measured: S2's "(IFDecorator}") made the enriched bib
    unparsable, so the whole file was refused and the review blocked. The
    text is not used: the entry is marked INCOMPLETE and the bib is written."""
    import enrich_bibliography

    bib = tmp_path / "literature-domain-1.bib"
    bib.write_text('@article{k1,\n  author = {Guo, Xu},\n  title = {IFDecorator},\n'
                   '  year = {2025}\n}\n', encoding='utf-8')
    seen = []

    def resolver(*a, **k):
        seen.append(k.get('accept'))
        return ('We present the Instruction Following Decorator (IFDecorator}, '
                'a framework that wraps training in a robust and efficient pipeline.', 's2')
    monkeypatch.setattr(enrich_bibliography, 'resolve_abstract_for_entry', resolver)
    stats = enrich_bibliography.enrich_bibliography(bib, None, '', '', '')
    out = bib.read_text(encoding='utf-8')
    assert 'IFDecorator}' not in out.split('title', 1)[1].split('\n', 1)[1]
    assert 'INCOMPLETE' in out and stats['enriched'] == 0
    assert seen and seen[0]('a lone { brace and enough words to pass ' * 5) is False
