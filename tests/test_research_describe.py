"""Tests for research_describe.py's contract part (the content id of a work
description, PL-43 Part 2). Pure functions on plain dicts; no network."""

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


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def paper(**over):
    work = {
        "key": "m1x1", "path": "research/raw/m1x1.json",
        "fields": {"title": "Extended Judgment", "year": "2026",
                   "author": "Noller, Jörg", "journal": "Mind"},
        "abstract": "We argue that judgment extends.",
        "abstract_sha256": _sha("We argue that judgment extends."),
        "web": None, "capture_sha256": None, "missing": [],
    }
    work.update(over)
    return work


def web(**over):
    capture = {"provenance": "agent", "fetched_with": "mcp__fetch__fetch",
               "text": "page text"}
    work = {
        "key": "web1", "path": "web_captures/web1.json",
        "fields": {"title": "A Page", "year": "2025", "author": "Doe, Jane",
                   "url": "https://example.org/a"},
        "abstract": None, "abstract_sha256": None,
        "web": {"url": "https://example.org/a", "capture": capture},
        "capture_sha256": _sha("page text"), "missing": ["author"],
    }
    work.update(over)
    return work


def test_id_ignores_paths_and_keys():
    a = paper()
    b = paper(key="other-key", path="elsewhere/x.json")
    b["fields"] = dict(a["fields"], journal="Noûs", pages="1-9")
    assert rd.content_id(a) == rd.content_id(b)
    assert len(rd.content_id(a)) == 64


def test_id_changes_with_basis_kind_hash_fillable_and_contract(monkeypatch):
    base = paper()
    ref = rd.content_id(base)
    # basis hash
    other = paper(abstract="Another text.", abstract_sha256=_sha("Another text."))
    assert rd.content_id(other) != ref
    # basis kind: a capture-based work with the same hash
    w = web(capture_sha256=base["abstract_sha256"],
            fields=dict(base["fields"]))
    w["web"]["url"] = ""
    assert rd.content_id(w) != ref
    # fillable
    w1, w2 = web(missing=["author"]), web(missing=["author", "date"])
    assert rd.content_id(w1) != rd.content_id(w2)
    assert rd.content_id(web(missing=["date", "author"])) == rd.content_id(w2)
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
    m1, m2 = web(), web()
    m2["web"] = dict(m1["web"], url="https://mirror.org/a")
    assert rd.content_id(m1) != rd.content_id(m2)
    # a different first author is a different work
    e = paper()
    e["fields"] = dict(a["fields"], author="Smith, Ann")
    assert rd.content_id(e) != rd.content_id(a)


def test_web_without_verbatim_text_needs_no_description():
    assert rd.needs_description(web(), {1}) is True
    bad = web()
    bad["web"]["capture"] = dict(bad["web"]["capture"], fetched_with="WebFetch")
    assert "WebFetch" not in web_evidence.VERBATIM_FETCHERS
    assert rd.description_basis(bad) is None
    assert rd.needs_description(bad, {1}) is False
    scripted = web()
    scripted["web"]["capture"] = {"provenance": "script", "http_status": 403}
    assert rd.needs_description(scripted, {1}) is False
    ok = web()
    ok["web"]["capture"] = {"provenance": "script", "http_status": 200}
    assert rd.description_basis(ok) == ("capture", ok["capture_sha256"])
    assert rd.description_basis(web(capture_sha256=None)) is None


def test_basis_null_needs_none():
    assert rd.description_basis(paper(abstract=None, abstract_sha256=None)) is None
    assert rd.needs_description(paper(abstract=None, abstract_sha256=None), {1}) is False
    assert rd.description_basis(paper()) == ("abstract", paper()["abstract_sha256"])
    assert rd.needs_description(paper(), {1, 2}) is True


def test_dropped_everywhere_needs_none():
    assert rd.needs_description(paper(), set()) is False
    assert rd.needs_description(web(), set()) is False


def test_fixed_work_parts_are_safe_single_lines():
    for part in (rd.NO_TEXT_WORK_PART, rd.NO_ARGUMENT_WORK_PART):
        assert part and part == part.strip() and "\n" not in part
        assert not any(c in part for c in "{}\\|%")
    assert rd.NO_TEXT_WORK_PART != rd.NO_ARGUMENT_WORK_PART


def test_ids_unique_refuses_one_digest_for_two_payloads(monkeypatch):
    a, b = paper(), paper(key="zzz")
    assert rd.ids_unique([a, b, copy.deepcopy(a)]) == []
    c = paper(abstract="Another.", abstract_sha256=_sha("Another."))
    # force a (simulated) digest collision between two differing payloads
    monkeypatch.setattr(rd, "_digest", lambda payload: "0" * 64)
    errors = rd.ids_unique([a, c])
    assert len(errors) == 1 and "0" * 64 in errors[0]
    assert rd.ids_unique([a, copy.deepcopy(a)]) == []


def test_shared_objects_are_aliases():
    import bib_identity
    assert rd.VERBATIM_FETCHERS is web_evidence.VERBATIM_FETCHERS
    assert rd._title_key is bib_identity.title_key
    assert rd.first_author_surname is bib_identity.first_author_surname
