"""Tests for research_describe.py's contract part (the content id of a work
description, PL-43 Part 2). Pure functions on works.json-shaped dicts; no
network."""

import copy
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "skills" / "literature-review" / "scripts"
HOOKS = ROOT / "hooks"
for _p in (str(SCRIPTS), str(HOOKS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import research_describe as rd  # noqa: E402
import web_evidence  # noqa: E402

WORK_KEYS = {"key", "content_id", "members", "pick", "outcome", "detail",
             "entry_type", "fields", "field_sources", "abstract",
             "abstract_sha256", "abstract_source", "capture_sha256", "web",
             "raw", "source_id", "disagreements", "dedupe_events"}

GOOD = {"provenance": "agent", "fetched_with": "mcp__fetch__fetch",
        "text": "page text"}


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _record(**over):
    work = {
        "key": "noller2026extended", "content_id": None, "members": [[1, "a"]],
        "pick": [1, "a"], "outcome": "matched", "detail": "d",
        "entry_type": "article", "fields": {}, "field_sources": {},
        "abstract": None, "abstract_sha256": None, "abstract_source": None,
        "capture_sha256": None, "web": None, "raw": {}, "source_id": None,
        "disagreements": [], "dedupe_events": [],
    }
    work.update(over)
    return work


def paper(**over):
    text = "We argue that judgment extends."
    work = _record(
        fields={"title": "Extended Judgment", "year": "2026",
                "author": "Noller, Jörg", "journal": "Mind"},
        abstract=text, abstract_sha256=_sha(text), abstract_source="crossref")
    work.update(over)
    return work


def web(missing=("author",), url="https://example.org/a", **over):
    work = _record(
        entry_type="misc", outcome="source_only",
        fields={"title": "A Page", "year": "2025", "author": "Doe, Jane",
                "url": url},
        capture_sha256=_sha("page text"),
        web={"url": url, "capture_path": "research/captures-1/web1.json",
             "meta": {"title": "A Page"}, "missing": list(missing)})
    work.update(over)
    return work


def loader(capture=GOOD):
    return lambda path: capture


def test_helpers_build_the_exact_works_json_shape():
    assert set(paper()) == WORK_KEYS
    assert set(web()) == WORK_KEYS
    assert set(web()["web"]) == {"url", "capture_path", "meta", "missing"}
    assert rd.content_id(paper()) and rd.content_id(web(), load_capture=loader())


def test_id_ignores_paths_and_keys():
    a = paper()
    b = paper(key="other-key", content_id="x", members=[[2, "z"]],
              source_id={"source": "s", "id": "1"})
    b["fields"] = dict(a["fields"], journal="Noûs", pages="1-9")
    assert rd.content_id(a) == rd.content_id(b)
    assert len(rd.content_id(a)) == 64
    w1, w2 = web(), web()
    w2["web"]["capture_path"] = "research/captures-2/elsewhere.json"
    assert (rd.content_id(w1, load_capture=loader())
            == rd.content_id(w2, load_capture=loader()))


def test_id_changes_with_basis_kind_hash_fillable_and_contract(monkeypatch):
    base = paper()
    ref = rd.content_id(base)
    other = paper(abstract="Another text.", abstract_sha256=_sha("Another text."))
    assert rd.content_id(other) != ref
    # fillable
    ld = loader()
    w1, w2 = web(missing=["author"]), web(missing=["author", "date"])
    assert rd.content_id(w1, load_capture=ld) != rd.content_id(w2, load_capture=ld)
    assert (rd.content_id(web(missing=["date", "author"]), load_capture=ld)
            == rd.content_id(w2, load_capture=ld))
    # a non-web work has no fillable fields, whatever else it carries
    assert rd._payload(base)["fillable"] == []
    # basis kind alone: same work, same hash, only the kind differs
    real = rd.description_basis
    monkeypatch.setattr(rd, "description_basis",
                        lambda w, **kw: ("abstract", real(w)[1]))
    abstract_id = rd.content_id(base)
    monkeypatch.setattr(rd, "description_basis",
                        lambda w, **kw: ("capture", real(w)[1]))
    assert rd.content_id(base) != abstract_id
    monkeypatch.setattr(rd, "description_basis", real)
    # contract
    monkeypatch.setattr(rd, "DESCRIBE_CONTRACT", rd.DESCRIBE_CONTRACT + 1)
    assert rd.content_id(base) != ref


def test_preprint_and_published_with_one_abstract_get_two_ids():
    a = paper()
    b = paper()
    b["fields"] = dict(a["fields"], year="2025")
    assert a["abstract_sha256"] == b["abstract_sha256"]
    assert rd.content_id(a) != rd.content_id(b)
    c = paper()
    c["fields"] = dict(a["fields"], url="https://arxiv.org/abs/1")
    d = paper()
    d["fields"] = dict(a["fields"], url="https://journal.org/1")
    assert rd.content_id(c) != rd.content_id(d)
    # two mirrors serving one page
    ld = loader()
    assert (rd.content_id(web(), load_capture=ld)
            != rd.content_id(web(url="https://mirror.org/a"), load_capture=ld))
    # a different first author is a different work
    e = paper()
    e["fields"] = dict(a["fields"], author="Smith, Ann")
    assert rd.content_id(e) != rd.content_id(a)


def test_web_without_verbatim_text_needs_no_description():
    assert rd.needs_description(web(), {1}, load_capture=loader()) is True
    assert "WebFetch" not in web_evidence.VERBATIM_FETCHERS
    for capture in ({**GOOD, "fetched_with": "WebFetch"},
                    {"provenance": "script", "http_status": 403}):
        w = web()
        assert rd.description_basis(w, load_capture=loader(capture)) is None
        assert rd.needs_description(w, {1}, load_capture=loader(capture)) is False
    ok = {"provenance": "script", "http_status": 200}
    assert rd.description_basis(web(), load_capture=loader(ok)) == (
        "capture", web()["capture_sha256"])
    assert rd.description_basis(web(capture_sha256=None), load_capture=loader()) is None


def test_web_fails_closed_without_a_usable_loader():
    w = web()
    assert rd.description_basis(w) is None
    assert rd.needs_description(w, {1}) is False
    assert rd.description_basis(w, load_capture=lambda p: None) is None
    assert rd.description_basis(w, load_capture=lambda p: "not a dict") is None

    def boom(path):
        raise OSError("gone")
    assert rd.description_basis(w, load_capture=boom) is None
    nopath = web()
    nopath["web"]["capture_path"] = None
    assert rd.description_basis(nopath, load_capture=loader()) is None
    assert rd.ids_unique([w]) == []
    try:
        rd.content_id(w)
    except ValueError:
        pass
    else:
        raise AssertionError("content_id of a basis-less work must raise")


def test_basis_null_needs_none():
    assert rd.description_basis(paper(abstract=None, abstract_sha256=None)) is None
    assert rd.needs_description(paper(abstract=None, abstract_sha256=None), {1}) is False
    assert rd.description_basis(paper()) == ("abstract", paper()["abstract_sha256"])
    assert rd.needs_description(paper(), {1, 2}) is True


def test_dropped_everywhere_needs_none():
    assert rd.needs_description(paper(), set()) is False
    assert rd.needs_description(web(), set(), load_capture=loader()) is False


def test_fixed_work_parts_are_safe_single_lines():
    for part in (rd.NO_TEXT_WORK_PART, rd.NO_ARGUMENT_WORK_PART):
        assert part and part == part.strip() and "\n" not in part
        assert not any(c in part for c in "{}\\|%")
    assert rd.NO_TEXT_WORK_PART != rd.NO_ARGUMENT_WORK_PART


def test_ids_unique_refuses_one_digest_for_two_payloads(monkeypatch):
    a, b = paper(), paper(key="zzz")
    assert rd.ids_unique([a, b, copy.deepcopy(a)]) == []
    c = paper(abstract="Another.", abstract_sha256=_sha("Another."))
    monkeypatch.setattr(rd, "_digest", lambda payload: "0" * 64)
    errors = rd.ids_unique([a, c])
    assert len(errors) == 1 and "0" * 64 in errors[0]
    assert rd.ids_unique([a, copy.deepcopy(a)]) == []


def test_shared_objects_are_aliases():
    import bib_identity
    assert rd._title_key is bib_identity.title_key
    assert rd.first_author_surname is bib_identity.first_author_surname
    assert rd.capture_provenance is web_evidence.capture_provenance
