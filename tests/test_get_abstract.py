"""
Tests for get_abstract.py (multi-source abstract resolution).

Tests cover:
- Output schema validation
- Fallback chain behavior (S2 -> OpenAlex -> CORE)
- Source attribution
- Not found handling
"""

import json
from unittest.mock import patch, MagicMock

import pytest
import requests


# =============================================================================
# Output Tests
# =============================================================================

class TestGetAbstractOutput:
    """Tests for output format."""

    def test_success_output_format(self):
        """Success output should have correct fields."""
        import get_abstract

        output = None
        def capture_print(data):
            nonlocal output
            output = json.loads(data)

        with patch("builtins.print", capture_print):
            with pytest.raises(SystemExit) as exc_info:
                get_abstract.output_result(
                    "success",
                    {"doi": "10.1234/test"},
                    "This is the abstract",
                    "openalex"
                )

        assert exc_info.value.code == 0
        assert output["status"] == "success"
        assert output["abstract"] == "This is the abstract"
        assert output["abstract_source"] == "openalex"
        assert output["query"]["doi"] == "10.1234/test"

    def test_not_found_output_format(self):
        """Not found output should have null abstract."""
        import get_abstract

        output = None
        def capture_print(data):
            nonlocal output
            output = json.loads(data)

        with patch("builtins.print", capture_print):
            with pytest.raises(SystemExit) as exc_info:
                get_abstract.output_result("not_found", {"doi": "10.1234/test"})

        assert exc_info.value.code == 0
        assert output["status"] == "not_found"
        assert output["abstract"] is None
        assert output["abstract_source"] is None

    def test_error_output_format(self):
        """Error output should have error field."""
        import get_abstract

        output = None
        def capture_print(data):
            nonlocal output
            output = json.loads(data)

        with patch("builtins.print", capture_print):
            with pytest.raises(SystemExit) as exc_info:
                get_abstract.output_error(
                    {"doi": "10.1234/test"},
                    "api_error",
                    "Something went wrong",
                    exit_code=3
                )

        assert exc_info.value.code == 3
        assert output["status"] == "error"
        assert output["error"]["type"] == "api_error"


# =============================================================================
# OpenAlex Abstract Reconstruction
# =============================================================================

class TestOpenAlexAbstractReconstruction:
    """Tests for OpenAlex inverted index reconstruction."""

    def test_reconstruct_simple(self):
        """Should reconstruct simple abstract."""
        import get_abstract

        inverted = {
            "This": [0],
            "is": [1],
            "a": [2],
            "test": [3],
        }

        result = get_abstract.reconstruct_abstract(inverted)
        assert result == "This is a test"

    def test_reconstruct_with_repeated_words(self):
        """Should handle words appearing multiple times."""
        import get_abstract

        inverted = {
            "the": [0, 4],
            "cat": [1],
            "and": [2],
            "dog": [3, 5],
        }

        result = get_abstract.reconstruct_abstract(inverted)
        assert result == "the cat and dog the dog"

    def test_reconstruct_empty(self):
        """Should return None for empty inverted index."""
        import get_abstract

        assert get_abstract.reconstruct_abstract(None) is None
        assert get_abstract.reconstruct_abstract({}) is None


# =============================================================================
# Individual Source Tests
# =============================================================================

class TestS2Source:
    """Tests for Semantic Scholar abstract retrieval."""

    @patch("requests.get")
    def test_get_abstract_from_s2_success(self, mock_get):
        """Should return abstract from S2."""
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"abstract": "This is the S2 abstract."}
        )

        import get_abstract
        from rate_limiter import get_limiter, ExponentialBackoff

        limiter = get_limiter("semantic_scholar")
        backoff = ExponentialBackoff(max_attempts=2)

        result = get_abstract.get_abstract_from_s2(
            "abc123", None, limiter, backoff
        )

        assert result == "This is the S2 abstract."

    @patch("requests.get")
    def test_get_abstract_from_s2_no_abstract(self, mock_get):
        """Should return None if paper has no abstract."""
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"abstract": None}
        )

        import get_abstract
        from rate_limiter import get_limiter, ExponentialBackoff

        limiter = get_limiter("semantic_scholar")
        backoff = ExponentialBackoff(max_attempts=2)

        result = get_abstract.get_abstract_from_s2(
            "abc123", None, limiter, backoff
        )

        assert result is None

    @patch("requests.get")
    def test_get_abstract_from_s2_by_doi(self, mock_get):
        """Should use DOI:{doi} endpoint when no s2_id."""
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"abstract": "Abstract found via DOI."}
        )

        import get_abstract
        from rate_limiter import get_limiter, ExponentialBackoff

        limiter = get_limiter("semantic_scholar")
        backoff = ExponentialBackoff(max_attempts=2)

        result = get_abstract.get_abstract_from_s2(
            doi="10.1234/test", limiter=limiter, backoff=backoff
        )

        assert result == "Abstract found via DOI."
        call_url = mock_get.call_args[0][0]
        assert "DOI:10.1234/test" in call_url

    @patch("requests.get")
    def test_get_abstract_from_s2_prefers_id_over_doi(self, mock_get):
        """Should use s2_id when both s2_id and doi provided."""
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"abstract": "Abstract by ID."}
        )

        import get_abstract
        from rate_limiter import get_limiter, ExponentialBackoff

        limiter = get_limiter("semantic_scholar")
        backoff = ExponentialBackoff(max_attempts=2)

        result = get_abstract.get_abstract_from_s2(
            s2_id="abc123", doi="10.1234/test", limiter=limiter, backoff=backoff
        )

        assert result == "Abstract by ID."
        call_url = mock_get.call_args[0][0]
        assert "abc123" in call_url
        assert "DOI:" not in call_url

    @patch("requests.get")
    def test_get_abstract_from_s2_returns_none_no_identifiers(self, mock_get):
        """Should return None when neither s2_id nor doi provided."""
        import get_abstract
        from rate_limiter import get_limiter, ExponentialBackoff

        limiter = get_limiter("semantic_scholar")
        backoff = ExponentialBackoff(max_attempts=2)

        result = get_abstract.get_abstract_from_s2(
            limiter=limiter, backoff=backoff
        )

        assert result is None
        mock_get.assert_not_called()

    @patch("requests.get")
    def test_get_abstract_from_s2_404(self, mock_get):
        """Should return None on 404."""
        mock_get.return_value = MagicMock(status_code=404)

        import get_abstract
        from rate_limiter import get_limiter, ExponentialBackoff

        limiter = get_limiter("semantic_scholar")
        backoff = ExponentialBackoff(max_attempts=2)

        result = get_abstract.get_abstract_from_s2(
            s2_id="nonexistent", limiter=limiter, backoff=backoff
        )

        assert result is None


class TestOpenAlexSource:
    """Tests for OpenAlex abstract retrieval."""

    @patch("requests.get")
    def test_get_abstract_from_openalex_success(self, mock_get):
        """Should reconstruct and return abstract from OpenAlex."""
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {
                "abstract_inverted_index": {
                    "This": [0],
                    "is": [1],
                    "the": [2],
                    "OpenAlex": [3],
                    "abstract": [4],
                }
            }
        )

        import get_abstract
        from rate_limiter import get_limiter, ExponentialBackoff

        limiter = get_limiter("openalex")
        backoff = ExponentialBackoff(max_attempts=2)

        result = get_abstract.get_abstract_from_openalex(
            "10.1234/test", None, limiter, backoff
        )

        assert result == "This is the OpenAlex abstract"

    @patch("requests.get")
    def test_get_abstract_from_openalex_strips_doi_prefix(self, mock_get):
        """Should handle DOI with https://doi.org/ prefix."""
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"abstract_inverted_index": {"Test": [0]}}
        )

        import get_abstract
        from rate_limiter import get_limiter, ExponentialBackoff

        limiter = get_limiter("openalex")
        backoff = ExponentialBackoff(max_attempts=2)

        get_abstract.get_abstract_from_openalex(
            "https://doi.org/10.1234/test", None, limiter, backoff
        )

        # Verify the URL was constructed correctly
        call_url = mock_get.call_args[0][0]
        assert "doi:10.1234/test" in call_url


class TestCoreSource:
    """Tests for CORE abstract retrieval."""

    @patch("requests.get")
    def test_get_abstract_from_core_by_doi(self, mock_get):
        """Should find abstract by DOI."""
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {
                "results": [{
                    "abstract": "This is the CORE abstract which is long enough to pass the filter."
                }]
            }
        )

        import get_abstract
        from rate_limiter import get_limiter, ExponentialBackoff

        limiter = get_limiter("core")
        backoff = ExponentialBackoff(max_attempts=2)

        result = get_abstract.get_abstract_from_core(
            doi="10.1234/test",
            limiter=limiter,
            backoff=backoff
        )

        assert "CORE abstract" in result

    @patch("requests.get")
    def test_get_abstract_from_core_by_title(self, mock_get):
        """Should find abstract by title and author."""
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {
                "results": [{
                    "title": "Freedom of the Will and the Concept of a Person",
                    "abstract": "This paper examines the relationship between freedom and personhood in significant detail."
                }]
            }
        )

        import get_abstract
        from rate_limiter import get_limiter, ExponentialBackoff

        limiter = get_limiter("core")
        backoff = ExponentialBackoff(max_attempts=2)

        result = get_abstract.get_abstract_from_core(
            title="Freedom of the Will",
            author="Frankfurt",
            limiter=limiter,
            backoff=backoff
        )

        assert result is not None
        assert "freedom" in result.lower()


# =============================================================================
# Status-bearing probes (Task 5a)
# =============================================================================

def _limiter_and_backoff(name, max_attempts=1):
    from rate_limiter import get_limiter, ExponentialBackoff
    return get_limiter(name), ExponentialBackoff(max_attempts=max_attempts)


class TestProbeS2:
    """probe_s2 distinguishes 'the API answered and has none' from 'transport'."""

    @patch("requests.get")
    def test_ok_carries_text(self, mock_get):
        mock_get.return_value = MagicMock(
            status_code=200, json=lambda: {"abstract": "The S2 abstract."})
        import get_abstract
        limiter, backoff = _limiter_and_backoff("semantic_scholar")

        assert get_abstract.probe_s2(
            "abc123", None, limiter, backoff) == ("ok", "The S2 abstract.")

    @patch("requests.get")
    def test_answered_without_abstract_is_empty(self, mock_get):
        mock_get.return_value = MagicMock(
            status_code=200, json=lambda: {"abstract": None})
        import get_abstract
        limiter, backoff = _limiter_and_backoff("semantic_scholar")

        assert get_abstract.probe_s2(
            "abc123", None, limiter, backoff) == ("empty", None)

    @patch("requests.get")
    def test_404_is_empty(self, mock_get):
        """404 is the API answering authoritatively: it has no such record."""
        mock_get.return_value = MagicMock(status_code=404)
        import get_abstract
        limiter, backoff = _limiter_and_backoff("semantic_scholar")

        assert get_abstract.probe_s2(
            "nope", None, limiter, backoff) == ("empty", None)

    @patch("requests.get")
    def test_no_identifier_is_empty_without_request(self, mock_get):
        import get_abstract
        limiter, backoff = _limiter_and_backoff("semantic_scholar")

        assert get_abstract.probe_s2(
            limiter=limiter, backoff=backoff) == ("empty", None)
        mock_get.assert_not_called()

    @patch("requests.get")
    def test_http_error_is_transport(self, mock_get):
        mock_get.return_value = MagicMock(status_code=500)
        import get_abstract
        limiter, backoff = _limiter_and_backoff("semantic_scholar")

        assert get_abstract.probe_s2(
            "abc123", None, limiter, backoff) == ("transport", None)

    @patch("requests.get")
    def test_connection_failure_is_transport(self, mock_get):
        mock_get.side_effect = requests.exceptions.ConnectionError("down")
        import get_abstract
        limiter, backoff = _limiter_and_backoff("semantic_scholar")

        assert get_abstract.probe_s2(
            "abc123", None, limiter, backoff) == ("transport", None)

    @patch("requests.get")
    def test_rate_limit_exhaustion_is_transport(self, mock_get):
        """A 429 we never got past is a non-answer, not an authoritative 'none'."""
        mock_get.return_value = MagicMock(
            status_code=429, headers={}, text="")
        import get_abstract
        limiter, backoff = _limiter_and_backoff("semantic_scholar")

        assert get_abstract.probe_s2(
            "abc123", None, limiter, backoff) == ("transport", None)

    @patch("requests.get")
    def test_malformed_payload_is_transport(self, mock_get):
        """A 200 whose body is not a JSON object told us nothing."""
        mock_get.return_value = MagicMock(
            status_code=200, json=lambda: ["not", "an", "object"])
        import get_abstract
        limiter, backoff = _limiter_and_backoff("semantic_scholar")

        assert get_abstract.probe_s2(
            "abc123", None, limiter, backoff) == ("transport", None)

    @patch("requests.get")
    def test_public_function_delegates_malformed_to_none(self, mock_get):
        """Delegation divergence, pinned: a wrong-shape 200 body used to raise
        out of the public function; it now reads as any other non-answer."""
        mock_get.return_value = MagicMock(
            status_code=200, json=lambda: ["not", "an", "object"])
        import get_abstract
        limiter, backoff = _limiter_and_backoff("semantic_scholar")

        assert get_abstract.get_abstract_from_s2(
            "abc123", None, limiter, backoff) is None

    @patch("requests.get")
    def test_public_function_maps_transport_to_none(self, mock_get):
        mock_get.return_value = MagicMock(status_code=500)
        import get_abstract
        limiter, backoff = _limiter_and_backoff("semantic_scholar")

        assert get_abstract.get_abstract_from_s2(
            "abc123", None, limiter, backoff) is None


class TestProbeOpenAlex:
    """probe_openalex status vocabulary."""

    @patch("requests.get")
    def test_ok_carries_reconstructed_text(self, mock_get):
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"abstract_inverted_index": {"A": [0], "test": [1]}})
        import get_abstract
        limiter, backoff = _limiter_and_backoff("openalex")

        assert get_abstract.probe_openalex(
            "10.1/x", None, limiter, backoff) == ("ok", "A test")

    @patch("requests.get")
    def test_answered_without_index_is_empty(self, mock_get):
        mock_get.return_value = MagicMock(
            status_code=200, json=lambda: {"abstract_inverted_index": None})
        import get_abstract
        limiter, backoff = _limiter_and_backoff("openalex")

        assert get_abstract.probe_openalex(
            "10.1/x", None, limiter, backoff) == ("empty", None)

    @patch("requests.get")
    def test_404_is_empty(self, mock_get):
        mock_get.return_value = MagicMock(status_code=404)
        import get_abstract
        limiter, backoff = _limiter_and_backoff("openalex")

        assert get_abstract.probe_openalex(
            "10.1/x", None, limiter, backoff) == ("empty", None)

    @patch("requests.get")
    def test_budget_exhaustion_is_transport(self, mock_get):
        """Daily-budget exhaustion is a quota non-answer, not 'no abstract'."""
        mock_get.return_value = MagicMock(
            status_code=429, headers={"Retry-After": "81471"}, text="")
        import get_abstract
        limiter, backoff = _limiter_and_backoff("openalex")

        assert get_abstract.probe_openalex(
            "10.1/x", None, limiter, backoff) == ("transport", None)

    @patch("requests.get")
    def test_http_error_is_transport(self, mock_get):
        mock_get.return_value = MagicMock(status_code=503)
        import get_abstract
        limiter, backoff = _limiter_and_backoff("openalex")

        assert get_abstract.probe_openalex(
            "10.1/x", None, limiter, backoff) == ("transport", None)

    @patch("requests.get")
    def test_malformed_index_is_transport(self, mock_get):
        """A truthy non-object index is malformed, not an absent abstract."""
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"abstract_inverted_index": "not-an-object"})
        import get_abstract
        limiter, backoff = _limiter_and_backoff("openalex")

        assert get_abstract.probe_openalex(
            "10.1/x", None, limiter, backoff) == ("transport", None)

    @patch("requests.get")
    def test_public_function_maps_transport_to_none(self, mock_get):
        mock_get.return_value = MagicMock(status_code=503)
        import get_abstract
        limiter, backoff = _limiter_and_backoff("openalex")

        assert get_abstract.get_abstract_from_openalex(
            "10.1/x", None, limiter, backoff) is None

    @patch("requests.get")
    def test_key_rides_as_bearer_header(self, mock_get, monkeypatch):
        monkeypatch.setenv("OPENALEX_API_KEY", "sekret")
        mock_get.return_value = MagicMock(status_code=404)
        import get_abstract
        limiter, backoff = _limiter_and_backoff("openalex")
        get_abstract.probe_openalex("10.1/x", "e@x.org", limiter, backoff)
        _, kwargs = mock_get.call_args
        assert kwargs["headers"] == {"Authorization": "Bearer sekret"}
        assert "api_key" not in (kwargs.get("params") or {})
        assert "sekret" not in mock_get.call_args.args[0]

    @patch("requests.get")
    def test_incident_regression_key_reaches_neither_url_nor_stderr(
            self, mock_get, monkeypatch, capsys):
        """The service-filed incident shape (2026-08-26): a RequestException
        whose message embeds the FINAL request URL is logged to stderr. The
        message here is built from what probe_openalex actually passed, so
        any transport regression at this site surfaces in stderr."""
        monkeypatch.setenv("OPENALEX_API_KEY", "sekret")

        prepared = []

        def boom(url, params=None, headers=None, timeout=None):
            prepared.append(requests.Request(
                "GET", url, params=params, headers=headers).prepare())
            raise requests.exceptions.ConnectionError(
                f"Failed to resolve 'api.openalex.org' for url: {prepared[-1].url}")

        mock_get.side_effect = boom
        import get_abstract
        limiter, backoff = _limiter_and_backoff("openalex")
        status, text = get_abstract.probe_openalex(
            "10.1/x", "e@x.org", limiter, backoff)
        assert status == get_abstract.PROBE_TRANSPORT
        assert text is None
        err = capsys.readouterr().err
        assert "OpenAlex: Network error:" in err   # the logging path RAN
        assert "sekret" not in err                 # and never carried the key
        assert prepared, "requests.get was never called"
        assert prepared[0].headers.get("Authorization") == "Bearer sekret"
        assert "sekret" not in prepared[0].url


class TestProbeCore:
    """probe_core status vocabulary."""

    @patch("requests.get")
    def test_ok_carries_text(self, mock_get):
        long_abstract = "A CORE abstract long enough to clear the length filter."
        mock_get.return_value = MagicMock(
            status_code=200, json=lambda: {"results": [{"abstract": long_abstract}]})
        import get_abstract
        limiter, backoff = _limiter_and_backoff("core")

        assert get_abstract.probe_core(
            doi="10.1/x", limiter=limiter, backoff=backoff) == ("ok", long_abstract)

    @patch("requests.get")
    def test_no_usable_result_is_empty(self, mock_get):
        mock_get.return_value = MagicMock(
            status_code=200, json=lambda: {"results": []})
        import get_abstract
        limiter, backoff = _limiter_and_backoff("core")

        assert get_abstract.probe_core(
            doi="10.1/x", limiter=limiter, backoff=backoff) == ("empty", None)

    @patch("requests.get")
    def test_no_identifier_is_empty_without_request(self, mock_get):
        import get_abstract
        limiter, backoff = _limiter_and_backoff("core")

        assert get_abstract.probe_core(
            limiter=limiter, backoff=backoff) == ("empty", None)
        mock_get.assert_not_called()

    @patch("requests.get")
    def test_http_error_is_transport(self, mock_get):
        mock_get.return_value = MagicMock(status_code=500)
        import get_abstract
        limiter, backoff = _limiter_and_backoff("core")

        assert get_abstract.probe_core(
            doi="10.1/x", limiter=limiter, backoff=backoff) == ("transport", None)

    @patch("requests.get")
    def test_non_iterable_results_is_transport(self, mock_get):
        """Without the results-shape guard this raises TypeError instead."""
        mock_get.return_value = MagicMock(
            status_code=200, json=lambda: {"results": 5})
        import get_abstract
        limiter, backoff = _limiter_and_backoff("core")

        assert get_abstract.probe_core(
            doi="10.1/x", limiter=limiter, backoff=backoff) == ("transport", None)

    @patch("requests.get")
    def test_non_object_result_entry_is_transport(self, mock_get):
        mock_get.return_value = MagicMock(
            status_code=200, json=lambda: {"results": ["not-an-object"]})
        import get_abstract
        limiter, backoff = _limiter_and_backoff("core")

        assert get_abstract.probe_core(
            doi="10.1/x", limiter=limiter, backoff=backoff) == ("transport", None)

    @patch("requests.get")
    def test_public_function_maps_transport_to_none(self, mock_get):
        mock_get.return_value = MagicMock(status_code=500)
        import get_abstract
        limiter, backoff = _limiter_and_backoff("core")

        assert get_abstract.get_abstract_from_core(
            doi="10.1/x", limiter=limiter, backoff=backoff) is None


class TestBuildSourceContext:
    """The retry budgets are shared by resolve_abstract and
    enrich_bibliography.corroborate_abstract, so the keyed/keyless branch is
    pinned here rather than left to whichever caller happens to notice."""

    def test_keyless_s2_gets_the_longer_budget(self):
        import get_abstract

        ctx = get_abstract.build_source_context(None)
        assert (ctx["s2_backoff"].max_attempts,
                ctx["s2_backoff"].base_delay) == (5, 2.0)
        assert (ctx["other_backoff"].max_attempts,
                ctx["other_backoff"].base_delay) == (3, 1.0)

    def test_keyed_s2_gets_the_shorter_budget(self):
        import get_abstract

        ctx = get_abstract.build_source_context("some-key")
        assert (ctx["s2_backoff"].max_attempts,
                ctx["s2_backoff"].base_delay) == (3, 1.0)
        assert (ctx["other_backoff"].max_attempts,
                ctx["other_backoff"].base_delay) == (3, 1.0)


class TestPublicFunctionsGateOnStatus:
    """The text-or-None view keys on the STATUS, not on the probe happening
    to return None alongside a non-ok status."""

    def test_s2_discards_text_carried_with_a_non_ok_status(self):
        import get_abstract
        with patch.object(get_abstract, "probe_s2",
                          lambda **k: ("empty", "leaked text")):
            assert get_abstract.get_abstract_from_s2(s2_id="x") is None

    def test_openalex_discards_text_carried_with_a_non_ok_status(self):
        import get_abstract
        with patch.object(get_abstract, "probe_openalex",
                          lambda *a, **k: ("transport", "leaked text")):
            assert get_abstract.get_abstract_from_openalex(
                "10.1/x", None, None, None) is None

    def test_core_discards_text_carried_with_a_non_ok_status(self):
        import get_abstract
        with patch.object(get_abstract, "probe_core",
                          lambda **k: ("empty", "leaked text")):
            assert get_abstract.get_abstract_from_core(doi="10.1/x") is None


# =============================================================================
# Fallback Chain Tests
# =============================================================================

class TestFallbackChain:
    """Tests for fallback chain behavior."""

    @patch("get_abstract.get_abstract_from_core")
    @patch("get_abstract.get_abstract_from_openalex")
    @patch("get_abstract.get_abstract_from_s2")
    def test_s2_checked_first_when_id_provided(
        self, mock_s2, mock_openalex, mock_core
    ):
        """S2 should be checked first when S2 ID is provided."""
        mock_s2.return_value = "S2 abstract"

        import get_abstract

        abstract, source = get_abstract.resolve_abstract(
            s2_id="abc123",
            doi="10.1234/test"
        )

        assert abstract == "S2 abstract"
        assert source == "s2"
        mock_s2.assert_called_once()
        mock_openalex.assert_not_called()
        mock_core.assert_not_called()

    @patch("get_abstract.get_abstract_from_core")
    @patch("get_abstract.get_abstract_from_openalex")
    @patch("get_abstract.get_abstract_from_s2")
    def test_openalex_fallback_when_s2_fails(
        self, mock_s2, mock_openalex, mock_core
    ):
        """OpenAlex should be tried when S2 returns None."""
        mock_s2.return_value = None
        mock_openalex.return_value = "OpenAlex abstract"

        import get_abstract

        abstract, source = get_abstract.resolve_abstract(
            s2_id="abc123",
            doi="10.1234/test"
        )

        assert abstract == "OpenAlex abstract"
        assert source == "openalex"
        mock_s2.assert_called_once()
        mock_openalex.assert_called_once()
        mock_core.assert_not_called()

    @patch("get_abstract.get_abstract_from_core")
    @patch("get_abstract.get_abstract_from_openalex")
    @patch("get_abstract.get_abstract_from_s2")
    def test_core_fallback_when_openalex_fails(
        self, mock_s2, mock_openalex, mock_core
    ):
        """CORE should be tried when OpenAlex returns None (with a CORE key
        configured — CORE is gated on the resolved core_api_key)."""
        mock_s2.return_value = None
        mock_openalex.return_value = None
        mock_core.return_value = "CORE abstract"

        import get_abstract

        abstract, source = get_abstract.resolve_abstract(
            s2_id="abc123",
            doi="10.1234/test",
            core_api_key="test-key"
        )

        assert abstract == "CORE abstract"
        assert source == "core"

    @patch("get_abstract.get_abstract_from_core")
    @patch("get_abstract.get_abstract_from_openalex")
    @patch("get_abstract.get_abstract_from_s2")
    def test_returns_none_when_all_fail(
        self, mock_s2, mock_openalex, mock_core
    ):
        """Should return (None, None) when all sources fail."""
        mock_s2.return_value = None
        mock_openalex.return_value = None
        mock_core.return_value = None

        import get_abstract

        abstract, source = get_abstract.resolve_abstract(
            s2_id="abc123",
            doi="10.1234/test"
        )

        assert abstract is None
        assert source is None

    @patch("get_abstract.get_abstract_from_core")
    @patch("get_abstract.get_abstract_from_openalex")
    @patch("get_abstract.get_abstract_from_s2")
    def test_s2_tried_via_doi_when_no_id(
        self, mock_s2, mock_openalex, mock_core
    ):
        """S2 should be tried via DOI when no S2 ID provided."""
        mock_s2.return_value = "S2 abstract via DOI"

        import get_abstract

        abstract, source = get_abstract.resolve_abstract(
            doi="10.1234/test"
        )

        assert abstract == "S2 abstract via DOI"
        assert source == "s2"
        mock_s2.assert_called_once()
        # Verify doi was passed to s2
        call_kwargs = mock_s2.call_args
        assert call_kwargs.kwargs.get("doi") == "10.1234/test"
        mock_openalex.assert_not_called()

    @patch("get_abstract.get_abstract_from_core")
    @patch("get_abstract.get_abstract_from_openalex")
    @patch("get_abstract.get_abstract_from_s2")
    def test_s2_by_id_takes_priority_over_doi(
        self, mock_s2, mock_openalex, mock_core
    ):
        """S2 ID should be passed alongside DOI, with ID taking priority."""
        mock_s2.return_value = "S2 abstract by ID"

        import get_abstract

        abstract, source = get_abstract.resolve_abstract(
            s2_id="abc123",
            doi="10.1234/test"
        )

        assert abstract == "S2 abstract by ID"
        assert source == "s2"
        # Both s2_id and doi should be passed
        call_kwargs = mock_s2.call_args
        assert call_kwargs.kwargs.get("s2_id") == "abc123"
        assert call_kwargs.kwargs.get("doi") == "10.1234/test"

    @patch("get_abstract.get_abstract_from_core")
    @patch("get_abstract.get_abstract_from_openalex")
    @patch("get_abstract.get_abstract_from_s2")
    def test_full_fallback_s2_doi_to_openalex_to_core(
        self, mock_s2, mock_openalex, mock_core
    ):
        """Full fallback: S2-by-DOI -> OpenAlex -> CORE (with a CORE key
        configured — CORE is gated on the resolved core_api_key)."""
        mock_s2.return_value = None
        mock_openalex.return_value = None
        mock_core.return_value = "CORE abstract"

        import get_abstract

        abstract, source = get_abstract.resolve_abstract(
            doi="10.1234/test",
            title="Test Paper",
            author="Author",
            core_api_key="test-key"
        )

        assert abstract == "CORE abstract"
        assert source == "core"
        mock_s2.assert_called_once()
        mock_openalex.assert_called_once()
        mock_core.assert_called_once()

    @patch("get_abstract.get_abstract_from_core")
    def test_title_only_uses_core(self, mock_core):
        """Should use CORE when only title provided (with a CORE key
        configured — CORE is gated on the resolved core_api_key)."""
        mock_core.return_value = "CORE abstract"

        import get_abstract

        abstract, source = get_abstract.resolve_abstract(
            title="Freedom of the Will",
            author="Frankfurt",
            core_api_key="test-key"
        )

        assert abstract == "CORE abstract"
        assert source == "core"


# =============================================================================
# CLI Tests
# =============================================================================

class TestCLI:
    """Tests for command-line interface."""

    def test_cli_requires_identifier(self, run_skill_script):
        """Should fail when no identifier provided."""
        result = run_skill_script("get_abstract.py")
        assert result.returncode == 2

        output = result.json
        assert output["status"] == "error"
        assert "Must provide" in output["error"]["message"]

    def test_cli_help(self, run_skill_script):
        """Should show help with --help."""
        result = run_skill_script("get_abstract.py", "--help")
        assert result.returncode == 0
        assert "abstract" in result.stdout.lower()


# =============================================================================
# Progress Output Tests
# =============================================================================

class TestProgressOutput:
    """Tests for progress/status output to stderr."""

    def test_log_progress_to_stderr(self):
        """Progress messages should go to stderr."""
        import get_abstract
        import io

        captured = io.StringIO()
        with patch("sys.stderr", captured):
            get_abstract.log_progress("Test message")

        output = captured.getvalue()
        assert "[get_abstract.py]" in output
        assert "Test message" in output


class TestResolveAbstractCache:
    """A found abstract is cached by its query; "no abstract" is asked again."""

    def test_found_text_is_cached_and_empty_is_not(self, monkeypatch):
        import get_abstract
        calls = []

        def live(**kw):
            calls.append(kw["doi"])
            return ("An abstract text.", "s2") if kw["doi"] == "10.1/a" else (None, None)

        monkeypatch.setattr(get_abstract, "_resolve_abstract_live", live)
        assert get_abstract.resolve_abstract(doi="10.1/a") == ("An abstract text.", "s2")
        assert get_abstract.resolve_abstract(doi="10.1/a") == ("An abstract text.", "s2")
        assert get_abstract.resolve_abstract(doi="10.1/b") == (None, None)
        assert get_abstract.resolve_abstract(doi="10.1/b") == (None, None)
        assert calls == ["10.1/a", "10.1/b", "10.1/b"]

    def test_screened_and_unscreened_queries_do_not_share_an_entry(self, monkeypatch):
        import get_abstract
        calls = []
        monkeypatch.setattr(get_abstract, "_resolve_abstract_live",
                            lambda **kw: (calls.append(1), ("Text.", "openalex"))[1])
        get_abstract.resolve_abstract(doi="10.1/c")
        get_abstract.resolve_abstract(doi="10.1/c", accept=lambda t: True)
        assert len(calls) == 2


    def test_a_cached_text_is_screened_again_and_a_failed_text_is_not_kept(self, monkeypatch):
        import get_abstract
        calls = []
        monkeypatch.setattr(get_abstract, "_resolve_abstract_live",
                            lambda **kw: (calls.append(1), ("Short.", "core"))[1])
        get_abstract.resolve_abstract(doi="10.1/d", accept=lambda t: True)
        get_abstract.resolve_abstract(doi="10.1/d", accept=lambda t: len(t) > 100)
        get_abstract.resolve_abstract(doi="10.1/d", accept=lambda t: len(t) > 100)
        assert len(calls) == 3


# =============================================================================
# Lookups by database id (PL-70, plumbing: nothing passes the ids yet)
# =============================================================================

def _id_ctx():
    """A probe context with one attempt per request, so a failing request
    does not sleep."""
    from rate_limiter import ExponentialBackoff, get_limiter
    return {"s2_limiter": get_limiter("semantic_scholar"),
            "openalex_limiter": get_limiter("openalex"),
            "core_limiter": get_limiter("core"),
            "s2_backoff": ExponentialBackoff(max_attempts=1),
            "other_backoff": ExponentialBackoff(max_attempts=1)}


_KEYS = {"s2_api_key": None, "openalex_email": None, "core_api_key": "core-key"}

_S2_JSON = {"paperId": "abc", "title": "On the Nature of Trust",
            "authors": [{"name": "Anna Müller", "authorId": "1"}], "year": 2019,
            "abstract": "The S2 abstract.", "externalIds": {"DOI": "10.1000/trust"}}
_OA_JSON = {"id": "https://openalex.org/W1", "title": "On the Nature of Trust",
            "authorships": [{"author": {"display_name": "Anna Müller", "id": ""}}],
            "publication_year": 2019, "doi": "https://doi.org/10.1000/trust",
            "abstract_inverted_index": {"The": [0], "OpenAlex": [1], "abstract.": [2]}}
_CORE_JSON = {"id": 77, "title": "On the Nature of Trust",
              "authors": [{"name": "Anna Müller"}], "yearPublished": 2019,
              "abstract": "The CORE abstract, long enough to pass the stub filter easily.",
              "doi": "10.1000/trust"}


class TestProbeById:
    """probe_by_id: (status, text, meta) with meta the normalised record. The
    statuses keep 'answered and has none' (empty), 'no such record'
    (not_found) and 'could not ask' (transport) apart."""

    @pytest.mark.parametrize("source,id_,payload,text,url_part", [
        ("s2", "abc", _S2_JSON, "The S2 abstract.", "/paper/abc"),
        ("openalex", "W1", _OA_JSON, "The OpenAlex abstract.", "/works/W1"),
        ("core", "77", _CORE_JSON,
         "The CORE abstract, long enough to pass the stub filter easily.", "/works/77"),
    ])
    @patch("requests.get")
    def test_ok_carries_text_and_the_normalised_record(
            self, mock_get, source, id_, payload, text, url_part):
        mock_get.return_value = MagicMock(status_code=200, json=lambda: payload)
        import get_abstract

        status, got, meta = get_abstract.probe_by_id(source, id_, _id_ctx(), keys=_KEYS)

        assert (status, got) == ("ok", text)
        assert meta["source"] == source
        assert (meta["title"], meta["year"], meta["authors"]) == (
            "On the Nature of Trust", "2019", ["Anna Müller"])
        assert url_part in mock_get.call_args[0][0]

    @pytest.mark.parametrize("source,id_,payload", [
        ("s2", "abc", {**_S2_JSON, "abstract": None}),
        ("openalex", "W1", {**_OA_JSON, "abstract_inverted_index": None}),
        ("core", "77", {**_CORE_JSON, "abstract": "too short"}),
    ])
    @patch("requests.get")
    def test_a_record_without_an_abstract_is_empty_and_still_carries_meta(
            self, mock_get, source, id_, payload):
        mock_get.return_value = MagicMock(status_code=200, json=lambda: payload)
        import get_abstract

        status, text, meta = get_abstract.probe_by_id(source, id_, _id_ctx(), keys=_KEYS)

        assert (status, text) == ("empty", None)
        assert meta["title"] == "On the Nature of Trust"

    @pytest.mark.parametrize("source,id_", [("s2", "abc"), ("openalex", "W1"), ("core", "77")])
    @patch("requests.get")
    def test_404_is_not_found(self, mock_get, source, id_):
        mock_get.return_value = MagicMock(status_code=404)
        import get_abstract

        assert get_abstract.probe_by_id(source, id_, _id_ctx(), keys=_KEYS) == (
            "not_found", None, None)

    @pytest.mark.parametrize("source,id_", [("s2", "abc"), ("openalex", "W1"), ("core", "77")])
    @patch("requests.get")
    def test_400_malformed_id_is_not_found(self, mock_get, source, id_):
        """The source rejected the id: not-found, as record_lookup's LookupRejected."""
        mock_get.return_value = MagicMock(status_code=400)
        import get_abstract

        assert get_abstract.probe_by_id(source, id_, _id_ctx(), keys=_KEYS) == (
            "not_found", None, None)

    @pytest.mark.parametrize("source,id_", [("s2", "abc"), ("openalex", "W1"), ("core", "77")])
    @patch("requests.get")
    def test_an_outage_is_transport_never_not_found(self, mock_get, source, id_):
        import get_abstract
        for response in (MagicMock(status_code=500), MagicMock(status_code=429, headers={}),
                         MagicMock(status_code=403)):
            mock_get.return_value = response
            assert get_abstract.probe_by_id(source, id_, _id_ctx(), keys=_KEYS) == (
                "transport", None, None)
        mock_get.side_effect = requests.exceptions.ConnectionError("down")
        assert get_abstract.probe_by_id(source, id_, _id_ctx(), keys=_KEYS) == (
            "transport", None, None)

    @pytest.mark.parametrize("source,id_", [("s2", "abc"), ("openalex", "W1"), ("core", "77")])
    @patch("requests.get")
    def test_a_malformed_body_is_transport(self, mock_get, source, id_):
        import get_abstract
        mock_get.return_value = MagicMock(status_code=200, json=lambda: ["not", "an", "object"])
        assert get_abstract.probe_by_id(source, id_, _id_ctx(), keys=_KEYS) == (
            "transport", None, None)
        # A record whose fields are of the wrong type is a non-answer too.
        mock_get.return_value = MagicMock(status_code=200, json=lambda: {
            "title": "T", "authorships": 5, "authors": 5, "abstract": ["x"],
            "abstract_inverted_index": 5, "year": "2019"})
        assert get_abstract.probe_by_id(source, id_, _id_ctx(), keys=_KEYS)[0] == "transport"

    @patch("requests.get")
    def test_openalex_budget_exhaustion_is_transport(self, mock_get):
        import get_abstract
        mock_get.return_value = MagicMock(status_code=429, headers={}, text="budget",
                                          json=lambda: {"message": "Insufficient budget"})
        with patch.object(get_abstract, "openalex_budget_exhausted", lambda r: True):
            assert get_abstract.probe_by_id("openalex", "W1", _id_ctx(), keys=_KEYS)[0] == "transport"

    @patch("requests.get")
    def test_core_without_a_key_is_transport_without_a_request(self, mock_get):
        import get_abstract
        keys = {**_KEYS, "core_api_key": None}
        assert get_abstract.probe_by_id("core", "77", _id_ctx(), keys=keys) == (
            "transport", None, None)
        mock_get.assert_not_called()

    @patch("requests.get")
    def test_no_id_and_unknown_source(self, mock_get):
        import get_abstract
        assert get_abstract.probe_by_id("s2", "", _id_ctx(), keys=_KEYS) == (
            "not_found", None, None)
        mock_get.assert_not_called()
        with pytest.raises(ValueError):
            get_abstract.probe_by_id("crossref", "x", _id_ctx(), keys=_KEYS)


class TestResolveAbstractById:
    """resolve_abstract_by_id: cached by id, only a found text is kept, and
    nothing here decides identity (the caller does, on live and cached alike)."""

    def test_found_text_and_meta_are_cached_and_nothing_else_is(self, monkeypatch):
        import get_abstract
        calls = []
        meta = {"title": "T", "authors": ["A B"], "year": "2019"}
        answers = iter([("ok", "Text.", meta), ("not_found", None, None),
                        ("transport", None, None), ("empty", None, meta)])

        def probe(source, id_, ctx, *, keys):
            calls.append((source, id_))
            return next(answers)

        monkeypatch.setattr(get_abstract, "probe_by_id", probe)
        kw = dict(s2_api_key=None, openalex_email=None, core_api_key=None)
        assert get_abstract.resolve_abstract_by_id("s2", "a", **kw) == ("ok", "Text.", meta)
        assert get_abstract.resolve_abstract_by_id("s2", "a", **kw) == ("ok", "Text.", meta)
        assert calls == [("s2", "a")]
        # A different id, then an outage, then an empty record: each asked again.
        assert get_abstract.resolve_abstract_by_id("s2", "b", **kw)[0] == "not_found"
        assert get_abstract.resolve_abstract_by_id("s2", "b", **kw)[0] == "transport"
        assert get_abstract.resolve_abstract_by_id("s2", "b", **kw)[0] == "empty"
        assert calls == [("s2", "a"), ("s2", "b"), ("s2", "b"), ("s2", "b")]

    def test_two_sources_with_one_id_do_not_share_an_entry(self, monkeypatch):
        import get_abstract
        calls = []
        monkeypatch.setattr(get_abstract, "probe_by_id",
                            lambda source, id_, ctx, *, keys: (
                                calls.append(source), ("ok", "Text.", {"title": "T"}))[1])
        kw = dict(s2_api_key=None, openalex_email=None, core_api_key="k")
        get_abstract.resolve_abstract_by_id("openalex", "77", **kw)
        get_abstract.resolve_abstract_by_id("core", "77", **kw)
        assert calls == ["openalex", "core"]

    def test_a_probe_that_raises_is_transport(self, monkeypatch):
        import get_abstract

        def boom(*a, **k):
            raise RuntimeError("shape")

        monkeypatch.setattr(get_abstract, "probe_by_id", boom)
        out = get_abstract.resolve_abstract_by_id(
            "s2", "a", s2_api_key=None, openalex_email=None, core_api_key=None)
        assert out == ("transport", None, None)


class TestResolveAbstractIds:
    """resolve_abstract's cache: version 2 key, payload [text, source, meta].
    It takes no database id but the legacy s2_id."""

    def test_the_cached_payload_has_three_slots(self, monkeypatch):
        # Through get_abstract's own bindings: a suite that re-imports
        # search_cache would otherwise read another module object.
        import get_abstract
        monkeypatch.setattr(get_abstract, "_resolve_abstract_live",
                            lambda **kw: ("Text.", "core"))
        get_abstract.resolve_abstract(doi="10.1/x")
        key = get_abstract.cache_key(
            "abstract", v=2, doi="10.1/x", s2_id=None, openalex_id=None, core_id=None,
            title=None, author=None, year=None, screened=False, core=False)
        assert get_abstract.get_cache(key) == ["Text.", "core", None]

    def test_an_old_two_slot_entry_is_not_read(self, monkeypatch):
        import get_abstract
        old = get_abstract.cache_key(
            "abstract", v=1, doi="10.1/y", s2_id=None, title=None, author=None,
            year=None, screened=False, core=False)
        get_abstract.put_cache(old, ["Stale.", "s2"])
        monkeypatch.setattr(get_abstract, "_resolve_abstract_live",
                            lambda **kw: ("Fresh.", "s2"))
        assert get_abstract.resolve_abstract(doi="10.1/y") == ("Fresh.", "s2")

    def test_no_database_id_but_the_s2_one_enters_the_chain(self):
        import inspect
        import get_abstract
        for fn in (get_abstract.resolve_abstract, get_abstract._resolve_abstract_live):
            params = inspect.signature(fn).parameters
            assert "openalex_id" not in params and "core_id" not in params

    def test_the_core_key_is_not_part_of_an_s2_or_openalex_id_entry(self, monkeypatch):
        import get_abstract
        calls = []
        monkeypatch.setattr(get_abstract, "probe_by_id",
                            lambda source, id_, ctx, *, keys: (
                                calls.append(source), ("ok", "Text.", {"title": "T"}))[1])
        for source in ("s2", "openalex"):
            get_abstract.resolve_abstract_by_id(source, "x", core_api_key=None)
            get_abstract.resolve_abstract_by_id(source, "x", core_api_key="k")
        assert calls == ["s2", "openalex"]
        get_abstract.resolve_abstract_by_id("core", "7", core_api_key="k")
        get_abstract.resolve_abstract_by_id("core", "7", core_api_key="k")
        assert calls == ["s2", "openalex", "core"]
