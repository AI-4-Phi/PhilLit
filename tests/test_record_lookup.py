"""record_lookup.py -- cached single-record lookups for the Verify step.

No network: the wrapped script functions (and requests.get for the one GET
record_lookup owns, a CORE id) are monkeypatched; search_cache.CACHE_DIR is
pointed at tmp_path by the autouse fixture in conftest.
"""
import sys
from pathlib import Path

import pytest
import requests

SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "philosophy-research" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import record_lookup as rl  # noqa: E402
import rate_limiter  # noqa: E402
import s2_citations  # noqa: E402
import s2_search  # noqa: E402
import search_cache  # noqa: E402
import search_core  # noqa: E402
import search_openalex  # noqa: E402
import verify_paper  # noqa: E402

RECORD = {"title": "Freedom of the Will and the Concept of a Person", "year": 1971}


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(rate_limiter.time, "sleep", lambda s: None)


class Counter:
    """A stand-in script function that counts calls and plays a script."""

    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        if callable(self.outcome):
            return self.outcome(*args, **kwargs)
        return self.outcome


# ---------------------------------------------------------------------------
# the cache contract, exercised on s2_record
# ---------------------------------------------------------------------------

def test_returns_the_record_and_second_call_is_a_cache_hit(monkeypatch):
    fake = Counter(RECORD)
    monkeypatch.setattr(s2_citations, "get_paper_details", fake)
    assert rl.s2_record("DOI:10.2307/2024717") == RECORD
    assert rl.s2_record("DOI:10.2307/2024717") == RECORD
    assert fake.calls == 1


def test_different_arguments_do_not_share_a_cache_entry(monkeypatch):
    fake = Counter(RECORD)
    monkeypatch.setattr(s2_citations, "get_paper_details", fake)
    rl.s2_record("abc")
    rl.s2_record("def")
    assert fake.calls == 2


def test_lookup_error_is_none_and_cached(monkeypatch):
    fake = Counter(LookupError("Paper not found"))
    monkeypatch.setattr(s2_citations, "get_paper_details", fake)
    assert rl.s2_record("nope") is None
    assert rl.s2_record("nope") is None
    assert fake.calls == 1


@pytest.mark.parametrize("exc", [
    requests.exceptions.Timeout("read timed out"),
    requests.exceptions.ConnectionError("refused"),
    RuntimeError("S2 API error: 503"),
    RuntimeError("Rate limit exceeded"),
    ValueError("bad"),
])
def test_failures_raise_unavailable_and_are_never_cached(monkeypatch, exc):
    fake = Counter(exc)
    monkeypatch.setattr(s2_citations, "get_paper_details", fake)
    with pytest.raises(rl.LookupUnavailable) as info:
        rl.s2_record("abc")
    assert info.value.source == "s2"
    assert info.value.detail
    with pytest.raises(rl.LookupUnavailable):
        rl.s2_record("abc")
    assert fake.calls == 2
    cache = search_cache.cache_dir()
    assert not cache.exists() or not list(cache.glob("*.pkl"))


def test_keyerror_is_unavailable_not_a_not_found(monkeypatch):
    # KeyError and IndexError subclass LookupError: a malformed response must
    # not read as "the paper does not exist".
    monkeypatch.setattr(s2_citations, "get_paper_details", Counter(KeyError("title")))
    with pytest.raises(rl.LookupUnavailable):
        rl.s2_record("abc")
    monkeypatch.setattr(s2_citations, "get_paper_details", Counter(IndexError("x")))
    with pytest.raises(rl.LookupUnavailable):
        rl.s2_record("abd")


def test_failure_then_success_is_not_poisoned(monkeypatch):
    outcomes = [requests.exceptions.Timeout("t"), RECORD]

    def play(*a, **k):
        o = outcomes.pop(0)
        if isinstance(o, BaseException):
            raise o
        return o

    monkeypatch.setattr(s2_citations, "get_paper_details", play)
    with pytest.raises(rl.LookupUnavailable):
        rl.s2_record("abc")
    assert rl.s2_record("abc") == RECORD


def test_cache_key_names_the_function_and_arguments(monkeypatch):
    monkeypatch.setattr(s2_citations, "get_paper_details", Counter(RECORD))
    rl.s2_record("abc")
    key = search_cache.cache_key("lookup_s2_record", paper_id="abc")
    assert (search_cache.cache_dir() / f"{key}.pkl").exists()


def test_s2_key_read_at_call_time_and_limiter_authenticated(monkeypatch):
    seen = {}

    def fake(paper_id, api_key, limiter, backoff, debug=False):
        seen["key"] = api_key
        return RECORD

    monkeypatch.setattr(s2_citations, "get_paper_details", fake)
    monkeypatch.setenv("S2_API_KEY", "k1")
    rl.s2_record("a")
    assert seen["key"] == "k1"
    monkeypatch.delenv("S2_API_KEY")
    rl.s2_record("b")
    assert not seen["key"]


# ---------------------------------------------------------------------------
# the other single-record functions
# ---------------------------------------------------------------------------

def test_openalex_record(monkeypatch):
    seen = {}

    def fake(work_id, email, limiter, backoff, debug=False):
        seen["args"] = (work_id, email)
        return RECORD

    monkeypatch.setattr(search_openalex, "get_work_by_id", fake)
    monkeypatch.setenv("OPENALEX_EMAIL", "me@example.org")
    assert rl.openalex_record("10.2307/2024717") == RECORD
    assert seen["args"] == ("10.2307/2024717", "me@example.org")
    monkeypatch.setattr(search_openalex, "get_work_by_id", Counter(LookupError("x")))
    assert rl.openalex_record("W1") is None


@pytest.mark.parametrize("given,passed", [
    ("https://doi.org/10.2307/2024717", "10.2307/2024717"),
    ("doi:10.2307/2024717", "10.2307/2024717"),
    ("W123", "W123"),
    ("https://openalex.org/W123", "https://openalex.org/W123"),
])
def test_openalex_record_normalises_doi_urls(monkeypatch, given, passed):
    seen = {}

    def fake(work_id, email, limiter, backoff, debug=False):
        seen["id"] = work_id
        return RECORD

    monkeypatch.setattr(search_openalex, "get_work_by_id", fake)
    assert rl.openalex_record(given) == RECORD
    assert seen["id"] == passed


def test_crossref_by_doi_normalises_and_uses_mailto(monkeypatch):
    seen = {}

    def fake(doi, limiter, backoff, mailto, debug=False):
        seen["args"] = (doi, mailto)
        return RECORD

    monkeypatch.setattr(verify_paper, "verify_by_doi", fake)
    monkeypatch.setenv("CROSSREF_MAILTO", "me@example.org")
    assert rl.crossref_by_doi("https://doi.org/10.2307/2024717") == RECORD
    assert seen["args"] == ("10.2307/2024717", "me@example.org")
    monkeypatch.setattr(verify_paper, "verify_by_doi",
                        Counter(LookupError("DOI not found in CrossRef")))
    assert rl.crossref_by_doi("10.1/none") is None


def test_crossref_search_year_becomes_int_and_lookup_error_is_none(monkeypatch):
    seen = {}

    def fake(title, author, year, limiter, backoff, mailto, debug=False):
        seen["args"] = (title, author, year)
        return RECORD

    monkeypatch.setattr(verify_paper, "search_by_metadata", fake)
    assert rl.crossref_search("T", "Frankfurt", "1971") == RECORD
    assert seen["args"] == ("T", "Frankfurt", 1971)
    monkeypatch.setattr(verify_paper, "search_by_metadata",
                        Counter(LookupError("No matching papers found")))
    assert rl.crossref_search("T2", None, None) is None


def test_core_record_by_doi(monkeypatch):
    monkeypatch.setenv("CORE_API_KEY", "ck")
    seen = {}

    def fake(doi, api_key, limiter, backoff, debug=False):
        seen["args"] = (doi, api_key)
        return {"core_id": "1"}

    monkeypatch.setattr(search_core, "search_by_doi", fake)
    assert rl.core_record("doi:10.1/x") == {"core_id": "1"}
    assert seen["args"] == ("10.1/x", "ck")


def test_core_empty_doi_result_is_none_and_cached(monkeypatch):
    monkeypatch.setenv("CORE_API_KEY", "ck")
    fake = Counter(None)
    monkeypatch.setattr(search_core, "search_by_doi", fake)
    assert rl.core_record("10.1/none") is None
    assert rl.core_record("10.1/none") is None
    assert fake.calls == 1


def test_core_empty_doi_result_after_swallowed_errors_is_unavailable(monkeypatch):
    # search_by_doi discards search_core's error list, so an empty answer can
    # hide a 429 or a dropped connection. The backoff having been used says so.
    monkeypatch.setenv("CORE_API_KEY", "ck")

    def fake(doi, api_key, limiter, backoff, debug=False):
        backoff.wait(0)  # what search_core does on a 429 / network error
        return None

    monkeypatch.setattr(search_core, "search_by_doi", fake)
    with pytest.raises(rl.LookupUnavailable):
        rl.core_record("10.1/x")
    # Not cached.
    monkeypatch.setattr(search_core, "search_by_doi", Counter({"core_id": "1"}))
    assert rl.core_record("10.1/x") == {"core_id": "1"}


def test_core_without_key_is_unavailable(monkeypatch):
    monkeypatch.delenv("CORE_API_KEY", raising=False)
    with pytest.raises(rl.LookupUnavailable) as info:
        rl.core_record("10.1/x")
    assert info.value.source == "core"


class Resp:
    def __init__(self, status, payload=None, headers=None):
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}
        self.text = "x"

    def json(self):
        return self._payload


def test_core_record_by_id_gets_works_endpoint_with_bearer_key(monkeypatch):
    monkeypatch.setenv("CORE_API_KEY", "ck")
    seen = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        seen.update(url=url, headers=headers)
        return Resp(200, {"id": 42, "title": "T", "doi": "https://doi.org/10.1/x"})

    monkeypatch.setattr(requests, "get", fake_get)
    rec = rl.core_record("42")
    assert seen["url"] == f"{search_core.CORE_BASE_URL}/works/42"
    assert seen["headers"]["Authorization"] == "Bearer ck"
    assert rec["core_id"] == "42" and rec["doi"] == "10.1/x"


def test_core_record_by_id_404_is_none_and_cached(monkeypatch):
    monkeypatch.setenv("CORE_API_KEY", "ck")
    fake = Counter(Resp(404))
    monkeypatch.setattr(requests, "get", fake)
    assert rl.core_record("99") is None
    assert rl.core_record("99") is None
    assert fake.calls == 1


@pytest.mark.parametrize("status", [401, 429, 500, 503])
def test_core_record_by_id_http_failures_are_unavailable(monkeypatch, status):
    monkeypatch.setenv("CORE_API_KEY", "ck")
    fake = Counter(Resp(status))
    monkeypatch.setattr(requests, "get", fake)
    with pytest.raises(rl.LookupUnavailable):
        rl.core_record("99")
    calls = fake.calls
    with pytest.raises(rl.LookupUnavailable):
        rl.core_record("99")
    assert fake.calls > calls  # never cached


def test_core_record_by_id_timeout_is_unavailable(monkeypatch):
    monkeypatch.setenv("CORE_API_KEY", "ck")
    monkeypatch.setattr(requests, "get", Counter(requests.exceptions.Timeout("t")))
    with pytest.raises(rl.LookupUnavailable):
        rl.core_record("99")


# ---------------------------------------------------------------------------
# title_search
# ---------------------------------------------------------------------------

def _s2_hit(title="Found"):
    return [{"title": title, "year": 1971}]


def test_title_search_orders_sources_and_caps_at_five(monkeypatch):
    seen = {}

    def s2(query, limit, year, field, min_citations, api_key, limiter, backoff, debug=False):
        seen["s2"] = (query, limit, year)
        return [{"title": f"s2-{i}"} for i in range(9)]

    def oa(query, limit, year, cites, oa_only, min_citations, work_type, email,
           limiter, backoff, debug=False):
        seen["oa"] = (query, limit, year)
        return [{"title": f"oa-{i}"} for i in range(9)], []

    monkeypatch.setattr(verify_paper, "search_by_metadata", Counter({"title": "cr"}))
    monkeypatch.setattr(s2_search, "relevance_search", s2)
    monkeypatch.setattr(search_openalex, "search_works", oa)
    out = rl.title_search("Freedom of the Will", "1971", "Frankfurt")
    assert [src for src, _ in out] == ["crossref"] + ["s2"] * 5 + ["openalex"] * 5
    assert seen["s2"][0] == "Freedom of the Will" and seen["s2"][1] == 5
    assert seen["oa"][1] == 5
    assert seen["s2"][2] == "1970-1972"


def test_title_search_second_call_is_a_cache_hit(monkeypatch):
    cr = Counter({"title": "cr"})
    s2 = Counter(_s2_hit())
    oa = Counter(([{"title": "oa"}], []))
    monkeypatch.setattr(verify_paper, "search_by_metadata", cr)
    monkeypatch.setattr(s2_search, "relevance_search", s2)
    monkeypatch.setattr(search_openalex, "search_works", oa)
    first = rl.title_search("T", None, None)
    second = rl.title_search("T", None, None)
    assert first == second
    assert (cr.calls, s2.calls, oa.calls) == (1, 1, 1)


def test_title_search_nothing_anywhere_is_empty_and_cached(monkeypatch):
    cr = Counter(LookupError("No matching papers found"))
    s2 = Counter([])
    oa = Counter(([], []))
    monkeypatch.setattr(verify_paper, "search_by_metadata", cr)
    monkeypatch.setattr(s2_search, "relevance_search", s2)
    monkeypatch.setattr(search_openalex, "search_works", oa)
    assert rl.title_search("Nothing", None, None) == []
    assert rl.title_search("Nothing", None, None) == []
    assert (cr.calls, s2.calls, oa.calls) == (1, 1, 1)


def test_title_search_empty_s2_after_swallowed_errors_is_unavailable(monkeypatch):
    # relevance_search returns [] after exhausting retries on 429/network.
    def s2(query, limit, year, field, min_citations, api_key, limiter, backoff, debug=False):
        backoff.wait(0)
        return []

    monkeypatch.setattr(verify_paper, "search_by_metadata",
                        Counter(LookupError("none")))
    monkeypatch.setattr(s2_search, "relevance_search", s2)
    monkeypatch.setattr(search_openalex, "search_works", Counter(([], [])))
    with pytest.raises(rl.LookupUnavailable) as info:
        rl.title_search("T", None, None)
    assert info.value.source == "s2"


def test_title_search_openalex_error_list_is_unavailable_when_empty(monkeypatch):
    monkeypatch.setattr(verify_paper, "search_by_metadata",
                        Counter(LookupError("none")))
    monkeypatch.setattr(s2_search, "relevance_search", Counter([]))
    monkeypatch.setattr(
        search_openalex, "search_works",
        Counter(([], [{"type": "rate_limit", "message": "x", "recoverable": True}])))
    with pytest.raises(rl.LookupUnavailable) as info:
        rl.title_search("T", None, None)
    assert info.value.source == "openalex"


def test_title_search_one_source_down_still_returns_the_others(monkeypatch):
    monkeypatch.setattr(verify_paper, "search_by_metadata",
                        Counter(requests.exceptions.Timeout("t")))
    monkeypatch.setattr(s2_search, "relevance_search", Counter(_s2_hit()))
    monkeypatch.setattr(search_openalex, "search_works", Counter(([], [])))
    out = rl.title_search("T", None, None)
    assert out == [("s2", _s2_hit()[0])]


def test_title_search_reports_the_sources_it_skipped(monkeypatch):
    monkeypatch.setattr(verify_paper, "search_by_metadata",
                        Counter(requests.exceptions.Timeout("t")))
    monkeypatch.setattr(s2_search, "relevance_search", Counter(_s2_hit()))
    monkeypatch.setattr(search_openalex, "search_works", Counter(([], [])))
    skipped = []
    out = rl.title_search("T", None, None, skipped=skipped)
    assert out == [("s2", _s2_hit()[0])]
    assert [e.source for e in skipped] == ["crossref"]
    clean = []
    monkeypatch.setattr(verify_paper, "search_by_metadata", Counter({"title": "cr"}))
    rl.title_search("U", None, None, skipped=clean)
    assert clean == []


def test_title_search_all_down_is_unavailable(monkeypatch):
    t = requests.exceptions.Timeout("t")
    monkeypatch.setattr(verify_paper, "search_by_metadata", Counter(t))
    monkeypatch.setattr(s2_search, "relevance_search", Counter(t))
    monkeypatch.setattr(search_openalex, "search_works", Counter(t))
    with pytest.raises(rl.LookupUnavailable):
        rl.title_search("T", None, None)


def test_title_search_failed_source_is_retried_not_cached(monkeypatch):
    s2 = Counter(requests.exceptions.Timeout("t"))
    monkeypatch.setattr(verify_paper, "search_by_metadata", Counter({"title": "cr"}))
    monkeypatch.setattr(s2_search, "relevance_search", s2)
    monkeypatch.setattr(search_openalex, "search_works", Counter(([], [])))
    rl.title_search("T", None, None)
    rl.title_search("T", None, None)
    assert s2.calls == 2


def test_no_env_read_at_import_time():
    import ast

    tree = ast.parse((SCRIPTS / "record_lookup.py").read_text(encoding="utf-8"))
    for node in tree.body:  # module level only; function bodies run at call time
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue  # the module docstring
        text = ast.dump(node)
        assert "environ" not in text and "getenv" not in text
        assert "load_dotenv" not in text


# ---------------------------------------------------------------------------
# HTTP 400, the circuit breaker, a broken cache (final review of PL-43 part 1)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("exc", [RuntimeError("S2 API error: 400"),
                                 ValueError("Invalid query: bad title")])
def test_a_rejected_request_is_lookup_rejected_and_cached(monkeypatch, exc):
    fake = Counter(exc)
    monkeypatch.setattr(s2_citations, "get_paper_details", fake)
    for _ in range(2):
        with pytest.raises(rl.LookupRejected) as info:
            rl.s2_record("bad")
        assert info.value.source == "s2" and info.value.detail == rl.REJECTED_DETAIL
    assert fake.calls == 1


@pytest.mark.parametrize("exc", [ValueError("Invalid or missing API key"),
                                 RuntimeError("S2 API error: 401"),
                                 RuntimeError("S2 API error: 403"),
                                 RuntimeError("S2 API error: 4000")])
def test_401_and_403_stay_unavailable(monkeypatch, exc):
    monkeypatch.setattr(s2_citations, "get_paper_details", Counter(exc))
    with pytest.raises(rl.LookupUnavailable):
        rl.s2_record("x")


def test_title_search_treats_a_rejection_as_none_from_that_source(monkeypatch):
    monkeypatch.setattr(verify_paper, "search_by_metadata",
                        Counter(RuntimeError("CrossRef API error: 400")))
    monkeypatch.setattr(s2_search, "relevance_search", Counter([RECORD]))
    monkeypatch.setattr(search_openalex, "search_works", Counter(([], [])))
    rejected = []
    hits = rl.title_search("T", rejected=rejected)
    assert hits == [("s2", RECORD)]
    assert [e.source for e in rejected] == ["crossref"]


def test_the_circuit_breaker_asks_a_down_source_once(monkeypatch):
    down = Counter(RuntimeError("Network error: down"))
    monkeypatch.setattr(s2_citations, "get_paper_details", down)
    with rl.circuit_breaker():
        for pid in ("a", "b", "c"):
            with pytest.raises(rl.LookupUnavailable):
                rl.s2_record(pid)
    assert down.calls == 1
    # Outside the block nothing is remembered.
    with pytest.raises(rl.LookupUnavailable):
        rl.s2_record("d")
    assert down.calls == 2


def test_the_circuit_breaker_keeps_serving_cache_hits(monkeypatch):
    monkeypatch.setattr(s2_citations, "get_paper_details", Counter(RECORD))
    rl.s2_record("cached")
    monkeypatch.setattr(s2_citations, "get_paper_details",
                        Counter(RuntimeError("Network error: down")))
    with rl.circuit_breaker():
        with pytest.raises(rl.LookupUnavailable):
            rl.s2_record("new")
        assert rl.s2_record("cached") == RECORD


def test_the_circuit_breaker_covers_title_search_sources(monkeypatch):
    s2_down = Counter(RuntimeError("S2 API error: 503"))
    monkeypatch.setattr(s2_search, "relevance_search", s2_down)
    monkeypatch.setattr(verify_paper, "search_by_metadata", Counter(LookupError("none")))
    monkeypatch.setattr(search_openalex, "search_works", Counter(([RECORD], [])))
    monkeypatch.setattr(s2_citations, "get_paper_details", Counter(RECORD))
    with rl.circuit_breaker():
        for title in ("A", "B", "C"):
            skipped = []
            assert rl.title_search(title, skipped=skipped) == [("openalex", RECORD)]
            assert [e.source for e in skipped] == ["s2"]
    assert s2_down.calls == 1


def test_a_corrupt_cache_file_is_a_miss_and_is_removed(monkeypatch):
    fake = Counter(RECORD)
    monkeypatch.setattr(s2_citations, "get_paper_details", fake)
    key = search_cache.cache_key("lookup_s2_record", paper_id="p")
    path = search_cache.cache_dir() / f"{key}.pkl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x80\x05\x95")          # a truncated pickle: EOFError
    assert rl.s2_record("p") == RECORD
    assert fake.calls == 1
    assert rl.s2_record("p") == RECORD         # the fresh entry serves
    assert fake.calls == 1


def test_an_exception_from_get_cache_is_a_miss(monkeypatch):
    def broken(key):
        raise MemoryError("boom")

    monkeypatch.setattr(rl, "get_cache", broken)
    monkeypatch.setattr(s2_citations, "get_paper_details", Counter(RECORD))
    assert rl.s2_record("p") == RECORD


def test_the_openalex_budget_message_is_unavailable(monkeypatch):
    monkeypatch.setattr(search_openalex, "get_work_by_id",
                        Counter(RuntimeError(search_openalex.OPENALEX_BUDGET_MESSAGE)))
    with pytest.raises(rl.LookupUnavailable) as info:
        rl.openalex_record("10.1/x")
    assert info.value.source == "openalex"
