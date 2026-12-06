"""Tests for research_merge.py (Merge, PL-43 Part 2, PL-77) and
pipeline_steps.step_merge / merge_current. No network."""

import hashlib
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

import bib_build  # noqa: E402
import dedupe_bib  # noqa: E402
import pipeline_steps as st  # noqa: E402
import pipeline_store as ps  # noqa: E402
import research_describe  # noqa: E402
import research_merge as rm  # noqa: E402

R = "intermediate_files/research"


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None


def rec(key, title, year="2020", author="Smith, Jane", *, doi=None, abstract=None,
        source="s2", extra=None, sources=None, n=1, entry_type="article"):
    fields = {"author": author, "title": title, "year": year}
    if doi:
        fields["doi"] = doi
    fields.update(extra or {})
    return {"key": key, "source": source, "outcome": "matched", "detail": f"detail {key}",
            "entry_type": entry_type, "fields": fields,
            "field_sources": sources or {k: source for k in fields},
            "abstract": abstract, "abstract_sha256": sha(abstract),
            "abstract_source": source if abstract else None, "capture_sha256": None,
            "pointers": [{"file": f"p-{key}", "record": 0}], "web": None,
            "raw": {source: f"{R}/raw-{n}/{key}-{source}.json"}}


def web(key, url, capture, title=None, authors=(), date=None):
    meta = {"title": title, "authors": list(authors), "date": date}
    fields = bib_build.web_fields(meta, {}, url=url)
    return {"key": key, "outcome": "source_only", "detail": "web capture metadata",
            "entry_type": "misc", "fields": fields, "field_sources": {k: "web" for k in fields},
            "abstract": None, "abstract_sha256": None, "abstract_source": None,
            "capture_sha256": "c" * 64, "pointers": [{"stage": "web", "url": url}],
            "web": {"url": url, "capture": capture, "meta": meta},
            "missing": [k for k in ("title", "authors", "date") if not meta.get(k)], "raw": {}}


def _verbatim(rel):
    """A verbatim capture for any path (a fetcher that is not a summary)."""
    return {"provenance": "agent", "fetched_with": "mcp__fetch__fetch", "text": "page text"}


def vf(n, *records):
    return {"version": 1, "domain": n, "records": list(records), "drops": []}


def merged(verified, **kw):
    return rm.merge_works(verified, **kw)


def only_work(works):
    assert len(works["works"]) == 1, works
    return works["works"][0]


def test_dedupe_is_an_alias():
    assert rm._dedupe is dedupe_bib.dedupe_entries


# ------------------------------------------------------------ grouping and pick


def test_groups_by_doi():
    works, _ = merged({1: vf(1, rec("smith2020free", "Free Will", doi="10.1/x")),
                       2: vf(2, rec("smith2020freea", "Free Will: A Study", doi="10.1/x", n=2))})
    w = only_work(works)
    assert w["members"] == [{"domain": 1, "local": "smith2020free"},
                            {"domain": 2, "local": "smith2020freea"}]
    assert [e["pass"] for e in w["dedupe_events"]] == ["doi"]


def test_groups_by_title_year_surname():
    works, _ = merged({1: vf(1, rec("smith2020free", "Free Will")),
                       2: vf(2, rec("smith2020free", "Free will", n=2))})
    w = only_work(works)
    assert len(w["members"]) == 2 and w["dedupe_events"][0]["pass"] == "title"


def test_doi_naming_two_works_not_grouped():
    works, _ = merged({1: vf(1, rec("smith2020free", "Free Will", doi="10.1/x")),
                       2: vf(2, rec("jones2020moral", "Moral Luck", author="Jones, Ann",
                                    doi="10.1/x", n=2))})
    assert len(works["works"]) == 2


def test_same_local_key_in_two_domains_is_two_works():
    a = rec("noller2026extended", "Extended Judgment", "2026", "Noller, Jakob")
    b = rec("noller2026extended", "Extended Virtues", "2026", "Noller, Jakob", n=2)
    works, slices = merged({1: vf(1, a), 2: vf(2, b)})
    keys = [w["key"] for w in works["works"]]
    assert len(keys) == 2 and len({k.lower() for k in keys}) == 2
    assert all(k.startswith("noller2026extended") and len(k) == len("noller2026extended") + 6
               for k in keys)
    titles = {w["fields"]["title"] for w in works["works"]}
    assert titles == {"Extended Judgment", "Extended Virtues"}
    assert slices[1]["records"][0]["fields"]["title"] == "Extended Judgment"
    assert slices[2]["records"][0]["fields"]["title"] == "Extended Virtues"


def test_pick_field_sources_abstract_source_and_raws_follow_the_survivor_map():
    # A DOI group (A, B; a tie, the existing A wins), then a title merge with
    # C (a tie again: A wins and C's pages are unioned in with C's source).
    a = rec("smith2020free", "Free Will", doi="10.1/x", abstract="The abstract of A.", source="s2")
    b = rec("smith2020freeb", "Free Will", doi="10.1/x", abstract="The abstract of B.",
            source="openalex", n=2)
    c = rec("smith2020freec", "Free Will", abstract="The abstract of C.", source="core", n=3,
            extra={"pages": "1--20"})
    works, _ = merged({1: vf(1, a), 2: vf(2, b), 3: vf(3, c)})
    w = only_work(works)
    assert w["pick"] == {"domain": 1, "local": "smith2020free"}
    assert w["abstract"] == "The abstract of A." and w["abstract_sha256"] == sha("The abstract of A.")
    assert w["abstract_source"] == "s2"
    assert w["raw"] == {"s2": f"{R}/raw-1/smith2020free-s2.json"}
    assert w["fields"]["pages"] == "1--20" and w["field_sources"]["pages"] == "core"
    assert w["field_sources"]["title"] == "s2"
    assert [(e["pass"], e["winner"]["domain"], e["loser"]["domain"])
            for e in w["dedupe_events"]] == [("doi", 1, 2), ("title", 1, 3)]
    # The incoming record wins on its abstract: it is the pick, and the
    # loser's DOI is unioned in with the loser's source.
    d = rec("jones2019luck", "Luck", "2019", "Jones, Ann", doi="10.2/y", source="crossref")
    e = rec("jones2019lucka", "Luck", "2019", "Jones, Ann", abstract="The abstract of E.",
            source="openalex", n=2, extra={"journal": "Mind"})
    w = only_work(merged({1: vf(1, d), 2: vf(2, e)})[0])
    assert w["pick"] == {"domain": 2, "local": "jones2019lucka"}
    assert w["abstract"] == "The abstract of E." and w["abstract_source"] == "openalex"
    assert w["fields"]["doi"] == "10.2/y" and w["field_sources"]["doi"] == "crossref"
    assert w["raw"] == {"openalex": f"{R}/raw-2/jones2019lucka-openalex.json"}


def test_disagreements_record_every_value():
    a = rec("smith2020free", "Free Will", doi="10.1/x", extra={"journal": "Mind"})
    b = rec("smith2020free", "Free Will", doi="10.1/x", n=2,
            extra={"journal": "Mind and Language"})
    c = rec("smith2020free", "Free Will", doi="10.1/x", n=3)
    w = only_work(merged({1: vf(1, a), 2: vf(2, b), 3: vf(3, c)})[0])
    assert w["disagreements"] == [{"field": "journal", "values": [
        {"domain": 1, "local": "smith2020free", "value": "Mind"},
        {"domain": 2, "local": "smith2020free", "value": "Mind and Language"},
        {"domain": 3, "local": "smith2020free", "value": None}]}]


@pytest.mark.parametrize("field", ["title", "journal", "abstract"])
def test_an_unrenderable_record_is_a_recorded_drop(field):
    """A record `bib_build.entry_text` refuses (a lone brace in any field,
    PL-90) is dropped and named in `drops`; the review goes on without it."""
    bad = rec("smith2020free", "Free Will", n=2, extra={"journal": "Mind"})
    if field == "abstract":
        bad["abstract"] = "A {lone brace"
    else:
        bad["fields"][field] = "Free {Will" if field == "title" else "Mind {and"
    good = rec("jones2019luck", "Luck", "2019", "Jones, Ann")
    works, slices = merged({1: vf(1, good), 2: vf(2, bad, rec("lee2021x", "X", n=2))})
    assert [w["pick"]["local"] for w in works["works"]] == ["jones2019luck", "lee2021x"]
    (drop,) = works["drops"]
    assert (drop["domain"], drop["key"], drop["pointers"]) == (
        2, "smith2020free", [{"file": "p-smith2020free", "record": 0}])
    assert drop["reason"].startswith("cannot be rendered: unbalanced braces in " + field)
    assert [r["key"] for r in slices[2]["records"]] == ["lee2021x"]


def test_no_drops_is_an_empty_list():
    works, _ = merged({1: vf(1, rec("jones2019luck", "Luck", "2019", "Jones, Ann"))})
    assert works["drops"] == []


def test_a_malformed_record_still_fails_merge_naming_it():
    with pytest.raises(rm.MergeError) as exc:
        merged({1: vf(1, rec("jones2019luck", "Luck", "2019", "Jones, Ann")),
                2: vf(2, {"key": "smith2020free", "fields": "not a dict"})})
    assert exc.value.n == 2 and exc.value.key == "smith2020free"


def test_one_content_id_for_two_different_works_fails_merge(monkeypatch):
    """Two works whose description payloads differ but share a digest (a
    collision, forced here) would share one description: Merge refuses."""
    a = web("weba", "https://example.org/a", "a.json", title="Free Will")
    b = web("webb", "https://example.org/b", "b.json", title="Moral Luck")
    load = _verbatim
    assert merged({1: vf(1, a, b)}, load_capture=load)    # distinct ids: fine
    monkeypatch.setattr(research_describe, "_digest", lambda payload: "0" * 64)
    with pytest.raises(rm.MergeError) as exc:
        merged({1: vf(1, a, b)}, load_capture=load)
    assert "0" * 64 in str(exc.value)


def test_source_id_is_the_picks_own_source():
    r = rec("smith2020free", "Free Will", source="openalex")
    r["raw"] = {"openalex": f"{R}/raw-1/smith2020free-openalex.json",
                "crossref": f"{R}/raw-1/smith2020free-verify.json"}
    envs = {r["raw"]["openalex"]: {"results": [{"openalex_id": "W123"}]},
            r["raw"]["crossref"]: {"results": [{"doi": "10.1/x"}]}}
    w = only_work(merged({1: vf(1, r)}, load_raw=envs.get)[0])
    assert w["source_id"] == {"source": "openalex", "id": "W123"}
    # Fail closed: no loader, no source, an unreadable raw.
    assert only_work(merged({1: vf(1, r)})[0])["source_id"] is None
    old = {k: v for k, v in r.items() if k != "source"}
    assert only_work(merged({1: vf(1, old)}, load_raw=envs.get)[0])["source_id"] is None
    assert only_work(merged({1: vf(1, r)}, load_raw=lambda p: None)[0])["source_id"] is None


def test_content_id_only_for_a_web_work_with_an_accepted_capture():
    with_abs = rec("smith2020free", "Free Will", abstract="An abstract")
    without = rec("jones2019luck", "Luck", "2019", "Jones, Ann")
    page = web("weba", "https://example.org/a", "a.json", title="A Page")
    summary = web("webb", "https://example.org/b", "b.json", title="Another Page")

    def load(rel):
        return _verbatim(rel) if rel.endswith("a.json") else {
            "provenance": "agent", "fetched_with": "WebFetch", "text": "a summary"}
    works, _ = merged({1: vf(1, with_abs, without, page, summary)}, load_capture=load)
    by = {w["pick"]["local"]: w for w in works["works"]}
    assert isinstance(by["weba"]["content_id"], str)
    for local in ("smith2020free", "jones2019luck", "webb"):
        assert by[local]["content_id"] is None


# ------------------------------------------------------------------------ keys


def _bytes(result):
    works, slices = result
    return rm.dumps(works), {n: rm.dumps(s) for n, s in slices.items()}


def test_input_order_changes_no_byte():
    v1 = vf(1, rec("smith2020free", "Free Will", doi="10.1/x", abstract="A"),
            rec("jones2019luck", "Luck", "2019", "Jones, Ann"))
    v2 = vf(2, rec("smith2020free", "Free Will", doi="10.1/x", abstract="B", n=2),
            rec("smith2020freea", "Free Agency", n=2))
    assert _bytes(merged({1: v1, 2: v2})) == _bytes(merged({2: v2, 1: v1}))


def test_every_collider_suffixed():
    works, _ = merged({1: vf(1, rec("smith2020free", "Free Will"),
                             rec("smith2020freea", "Free Agency"),
                             rec("jones2019luck", "Luck", "2019", "Jones, Ann")),
                       2: vf(2, rec("smith2020free", "Free Choice", n=2))})
    keys = {w["fields"]["title"]: w["key"] for w in works["works"]}
    assert keys["Luck"] == "jones2019luck"
    for w in works["works"]:
        if w["fields"]["title"] != "Luck":
            assert w["key"] == bib_build.suffixed_key("smith2020free", rm.work_identity(w))
    assert len(set(keys.values())) == 4


def test_forced_hash_collision_goes_to_12_hex(monkeypatch):
    real = bib_build.suffixed_key

    def fake(key, salt, *, digits=6):
        return key + "000000" if digits == 6 else real(key, salt, digits=digits)

    monkeypatch.setattr(bib_build, "suffixed_key", fake)
    works, _ = merged({1: vf(1, rec("smith2020free", "Free Will"),
                             rec("smith2020freea", "Free Agency"))})
    for w in works["works"]:
        assert w["key"] == real("smith2020free", rm.work_identity(w), digits=12)


def test_suffix_equal_to_another_base_goes_to_12_hex():
    pair = vf(1, rec("smith2020free", "Free Will"), rec("smith2020freea", "Free Agency"))
    first, _ = merged({1: pair})
    target = next(w for w in first["works"] if w["fields"]["title"] == "Free Will")
    word = target["key"][len("smith2020"):]           # "free" + 6 hex digits
    third = rec("smith2020x", word, n=2)
    assert bib_build.derive_key(third["fields"], set()) == target["key"]
    works, _ = merged({1: pair, 2: vf(2, third)})
    keys = {w["fields"]["title"]: w for w in works["works"]}
    assert keys["Free Will"]["key"] == bib_build.suffixed_key(
        "smith2020free", rm.work_identity(keys["Free Will"]), digits=12)
    assert keys[word]["key"] == bib_build.suffixed_key(
        target["key"], rm.work_identity(keys[word]), digits=12)
    assert keys["Free Agency"]["key"] == bib_build.suffixed_key(
        "smith2020free", rm.work_identity(keys["Free Agency"]))


def test_collision_after_12_hex_blocks_naming_both(monkeypatch):
    monkeypatch.setattr(bib_build, "suffixed_key", lambda key, salt, *, digits=6: key + "0")
    with pytest.raises(rm.KeyCollision) as exc:
        merged({1: vf(1, rec("smith2020free", "Free Will"),
                      rec("smith2020freea", "Free Agency"))})
    text = str(exc.value)
    assert "|free will|" in text and "|free agency|" in text


def test_validate_keys_compares_case_insensitively():
    rm.validate_keys([("a1", "x"), ("b1", "y")])
    with pytest.raises(rm.KeyCollision) as exc:
        rm.validate_keys([("Smith2020", "x"), ("smith2020", "y")])
    assert (exc.value.a_identity, exc.value.b_identity) == ("x", "y")


def test_two_same_url_web_records_in_one_domain_get_two_keys():
    url = "https://example.org/page"
    works, slices = merged({1: vf(1, web("weba", url, "a.json"), web("webb", url, "b.json"))})
    keys = [w["key"] for w in works["works"]]
    assert len(keys) == 2 and keys[0].lower() != keys[1].lower()
    assert {w["web"]["capture_path"] for w in works["works"]} == {
        f"{R}/captures-1/a.json", f"{R}/captures-1/b.json"}
    assert [r["web"]["capture_path"] for r in slices[1]["records"]] == [
        f"{R}/captures-1/a.json", f"{R}/captures-1/b.json"]
    assert slices[1]["records"][0]["missing"] == ["title", "authors", "date"]


# PL-91: one web page that two domains keep is one work, though it has no
# year (and often no author) for the title pass.
OAI = "https://openai.com/index/chain-of-thought-monitoring/"
DM = "https://deepmind.google/blog/specification-gaming-the-flip-side-of-ai-ingenuity/"
DM_OLD = "https://deepmind.google/discover/blog/specification-gaming-the-flip-side-of-ai-ingenuity/"
OAI_TITLE = "Detecting misbehavior in frontier reasoning models | OpenAI"
DM_TITLE = "Specification gaming: the flip side of AI ingenuity"


def _captures(*items):
    """A load_capture over `(domain, name, url, final_url)` captures."""
    caps = {f"{R}/captures-{n}/{name}": {"url": url, "final_url": final}
            for n, name, url, final in items}
    return caps.get


def test_one_yearless_page_in_two_domains_is_one_work():
    a = web("webd4700c", OAI, "a.json", title=OAI_TITLE)
    b = web("webd4700c", OAI, "b.json", title=OAI_TITLE)
    works, slices = merged({4: vf(4, a), 5: vf(5, b)})
    w = only_work(works)
    assert w["members"] == [{"domain": 4, "local": "webd4700c"},
                            {"domain": 5, "local": "webd4700c"}]
    assert [e["pass"] for e in w["dedupe_events"]] == ["page"]
    assert slices[5]["records"][0]["web"]["capture_path"] == f"{R}/captures-5/b.json"


def test_a_page_is_its_url_up_to_normalize_url():
    a = web("weba", "https://Example.org/essay/", "a.json", title="An Essay")
    b = web("webb", "https://example.org/essay#part-2", "b.json", title="An Essay")
    assert len(only_work(merged({1: vf(1, a), 2: vf(2, b)})[0])["members"]) == 2


def test_a_redirect_joins_through_the_captures_final_url():
    a = web("webc6b3c3", DM_OLD, "old.json", title=DM_TITLE, authors=["Victoria Krakovna"])
    b = web("webb0f5f8", DM, "new.json", title=DM_TITLE, authors=["Victoria Krakovna"])
    load = _captures((1, "old.json", DM_OLD, DM), (4, "new.json", DM, DM))
    w = only_work(merged({1: vf(1, a), 4: vf(4, b)}, load_capture=load)[0])
    assert len(w["members"]) == 2
    # Without the capture the two URLs differ, and nothing else joins them.
    assert len(merged({1: vf(1, a), 4: vf(4, b)})[0]["works"]) == 2


def test_one_url_with_two_titles_is_two_works():
    """A page that changed between fetches gives one own URL to two
    documents: the titles decide."""
    a = web("weba", "https://example.org/a", "a.json", title="Moral Luck")
    b = web("webb", "https://example.org/a", "b.json", title="Free Will")
    load = _captures((1, "a.json", "https://example.org/a", "https://example.org/a"),
                     (2, "b.json", "https://example.org/a", "https://example.org/a"))
    assert len(merged({1: vf(1, a), 2: vf(2, b)}, load_capture=load)[0]["works"]) == 2


def test_two_pages_sent_to_one_login_page_stay_two_works():
    a = web("weba", "https://example.org/a", "a.json", title="Sign in")
    b = web("webb", "https://example.org/b", "b.json", title="Sign in")
    load = _captures((1, "a.json", "https://example.org/a", "https://example.org/login"),
                     (2, "b.json", "https://example.org/b", "https://example.org/login"))
    assert len(merged({1: vf(1, a), 2: vf(2, b)}, load_capture=load)[0]["works"]) == 2


def test_a_page_work_cites_a_url_every_capture_supports():
    """The pick was found at the old address, which only its own capture
    names: the work cites the address both captures reached, so domain 4's
    capture still earns EVIDENCE-WEB at the barrier."""
    a = web("webc6b3c3", DM_OLD, "old.json", title=DM_TITLE, authors=["Victoria Krakovna"])
    b = web("webb0f5f8", DM, "new.json", title=DM_TITLE, authors=["Victoria Krakovna"])
    load = _captures((1, "old.json", DM_OLD, DM), (4, "new.json", DM, DM))
    works, slices = merged({1: vf(1, a), 4: vf(4, b)}, load_capture=load)
    w = only_work(works)
    assert w["pick"]["domain"] == 1
    assert w["fields"]["url"] == DM and w["web"]["url"] == DM
    assert slices[4]["records"][0]["fields"]["url"] == DM
    assert slices[1]["records"][0]["web"]["url"] == DM
    # One domain alone keeps its own URL.
    alone = only_work(merged({1: vf(1, a)}, load_capture=load)[0])
    assert alone["fields"]["url"] == DM_OLD


def test_work_url_with_no_common_url_cites_the_picks_own():
    """Fail closed: no own address every capture supports, so the work
    keeps the pick's URL and the other domain earns no EVIDENCE-WEB rather
    than citing an address its capture never reached."""
    a = web("weba", "https://example.org/a", "a.json", title="T")
    b = web("webb", "https://example.org/b", "b.json", title="T")
    load = _captures((1, "a.json", "https://example.org/a", "https://example.org/a"),
                     (2, "b.json", "https://example.org/b", "https://example.org/b"))
    members = {"x1": (1, a), "x2": (2, b)}
    assert rm.work_url(["x1", "x2"], members, "x1", load) == "https://example.org/a"
    # A final URL both fetches ended on is no work's address.
    load = _captures((1, "a.json", "https://example.org/a", "https://example.org/login"),
                     (2, "b.json", "https://example.org/b", "https://example.org/login"))
    assert rm.work_url(["x1", "x2"], members, "x1", load) == "https://example.org/a"


def test_a_title_joined_web_work_cites_its_picks_own_url():
    """Two captures sent to one login page: the page pass does not join
    them, the title pass does (same title, author, year), and the work
    must not cite the login page."""
    a = web("weba", "https://example.org/a", "a.json", title="An Essay",
            authors=["Jane Smith"], date="2020")
    b = web("webb", "https://example.org/b", "b.json", title="An Essay",
            authors=["Jane Smith"], date="2020")
    load = _captures((1, "a.json", "https://example.org/a", "https://example.org/login"),
                     (2, "b.json", "https://example.org/b", "https://example.org/login"))
    w = only_work(merged({1: vf(1, a), 2: vf(2, b)}, load_capture=load)[0])
    assert [e["pass"] for e in w["dedupe_events"]] == ["title"]
    assert w["fields"]["url"] == "https://example.org/a" == w["web"]["url"]


def test_a_ring_of_redirects_is_not_one_page():
    """a->b, b->c, c->a: every pair links, but no address is every page's,
    so no URL could serve all three captures: joined none."""
    recs = [web(f"web{x}", f"https://example.org/{x}", f"{x}.json", title="One Title")
            for x in "abc"]
    load = _captures((1, "a.json", "https://example.org/a", "https://example.org/b"),
                     (2, "b.json", "https://example.org/b", "https://example.org/c"),
                     (3, "c.json", "https://example.org/c", "https://example.org/a"))
    works, _ = merged({1: vf(1, recs[0]), 2: vf(2, recs[1]), 3: vf(3, recs[2])},
                      load_capture=load)
    assert len(works["works"]) == 3
    lines = []
    rm._dedupe([(f"domain-{n}", rm.render(n, r)) for n, r in zip((1, 2, 3), recs)],
               pages={(f"domain-{n}", rm.synthetic_key(n, r["key"])): rm.page_urls(n, r, load)
                      for n, r in zip((1, 2, 3), recs)},
               out=lines.append, err=lines.append)
    assert any("no own address every page shares: joined none" in x for x in lines)


def test_merge_version_is_4():
    assert rm.MERGE_VERSION == 4


def test_an_api_record_url_is_no_page_identity():
    """Chapters of one book can share their publisher's URL: only web
    records are grouped by page. One title, one year, and two organisations
    as authors (the named-author veto skips them; the title pass keys them
    apart): only the page could join them."""
    a = rec("acme2020one", "Chapter One", "2020", "{Acme Institute}",
            extra={"url": "https://press.org/book"})
    b = rec("other2020two", "Chapter One", "2020", "{Other Institute}", n=2,
            extra={"url": "https://press.org/book"})
    assert len(merged({1: vf(1, a), 2: vf(2, b)})[0]["works"]) == 2


def test_page_grouping_is_canonical_in_input_dict_order():
    a = web("weba", OAI, "a.json", title=OAI_TITLE)
    b = web("webb", OAI, "b.json", title=OAI_TITLE, authors=["Bowen Baker"])
    one = _bytes(merged({1: vf(1, a), 2: vf(2, b)}))
    two = _bytes(merged({2: vf(2, b), 1: vf(1, a)}))
    assert one == two


def test_a_web_key_is_always_suffixed():
    url = "https://example.org/essay"
    w = only_work(merged({1: vf(1, web("webx", url, "x.json", title="An Essay",
                                       authors=["Jane Smith"], date="2020"))})[0])
    assert w["key"] == bib_build.suffixed_key("smith2020essay", rm.work_identity(w))


# ------------------------------------------------------------ slices, broadens


def test_slice_holds_no_sharing_information():
    a = rec("smith2020free", "Free Will", doi="10.1/x")
    b = rec("smith2020freeq", "Free Will", doi="10.1/x", n=2)
    alone = merged({1: vf(1, a)})[1][1]
    works, slices = merged({1: vf(1, a), 2: vf(2, b)})
    assert len(only_work(works)["members"]) == 2
    assert rm.dumps(slices[1]) == rm.dumps(alone)
    text = rm.dumps(slices[1]).decode("utf-8")
    for needle in ("members", "smith2020freeq", "m1x", "m2x", "pick", "raw"):
        assert needle not in text
    r = slices[1]["records"][0]
    assert set(r) == {"key", "outcome", "detail", "entry_type", "fields", "abstract",
                      "abstract_sha256", "capture_sha256", "web", "pointers"}
    assert r["key"] == "smith2020free" and r["pointers"] == a["pointers"]


def test_effective_broaden_changes_exactly_the_holders_slices():
    one = vf(1, rec("smith2020free", "Free Will"))
    three = vf(3, rec("jones2019luck", "Luck", "2019", "Jones, Ann", n=3))
    before = _bytes(merged({1: one, 2: vf(2), 3: three}))
    # A pick change: the new copy has an abstract.
    picked = vf(2, rec("smith2020free", "Free Will", abstract="A new abstract here.", n=2))
    after = _bytes(merged({1: one, 2: picked, 3: three}))
    assert after[1][1] != before[1][1] and after[1][3] == before[1][3]
    assert json.loads(after[1][1])["records"][0]["abstract"] == "A new abstract here."
    # A field union without a pick change: the new copy adds pages.
    union = vf(2, rec("smith2020free", "Free Will", n=2, extra={"pages": "5--9"}))
    after = _bytes(merged({1: one, 2: union, 3: three}))
    w = only_work(json.loads(after[0]) | {"works": [
        x for x in json.loads(after[0])["works"] if x["fields"]["title"] == "Free Will"]})
    assert w["pick"]["domain"] == 1
    assert after[1][1] != before[1][1] and after[1][3] == before[1][3]
    assert json.loads(after[1][1])["records"][0]["fields"]["pages"] == "5--9"


def test_noop_broaden_changes_no_byte():
    # The broaden's new record dedupes into an existing work without changing
    # the pick or any field: no other slice changes, and works.json changes
    # only in that work's members and dedupe events.
    v1 = vf(1, rec("smith2020free", "Free Will", doi="10.1/x", abstract="The abstract here."))
    v2 = vf(2, rec("jones2019luck", "Luck", "2019", "Jones, Ann", n=2))
    before = _bytes(merged({1: v1, 2: v2, 3: vf(3)}))
    copy = rec("smith2020free", "Free Will", doi="10.1/x", abstract="The abstract here.", n=3)
    copy["raw"] = {}
    after = _bytes(merged({1: v1, 2: v2, 3: vf(3, copy)}))
    assert after[1][1] == before[1][1] and after[1][2] == before[1][2]
    old_w = {w["key"]: w for w in json.loads(before[0])["works"]}
    new_w = {w["key"]: w for w in json.loads(after[0])["works"]}
    assert set(old_w) == set(new_w)
    for key, w in new_w.items():
        changed = {k for k in w if w[k] != old_w[key][k]}
        assert changed <= {"members", "dedupe_events"}
    assert len(new_w["smith2020free"]["members"]) == 2


def test_record_order_within_a_domain_changes_no_work():
    # works.json does not depend on the order of records in one domain when
    # no two of them tie; slices keep verified order by design, and a tie
    # inside one domain is decided by verified order (dedupe keeps the
    # earlier copy), so full order-independence there is not a goal.
    a = rec("smith2020free", "Free Will", doi="10.1/x", abstract="The abstract here.")
    b = rec("jones2019luck", "Luck", "2019", "Jones, Ann")
    c = rec("smith2020freea", "Free Agency")
    d2 = vf(2, rec("smith2020free", "Free Will", doi="10.1/x", n=2))
    one = _bytes(merged({1: vf(1, a, b, c), 2: d2}))
    two = _bytes(merged({1: vf(1, c, a, b), 2: d2}))
    assert one[0] == two[0] and one[1][2] == two[1][2]
    by_key = lambda raw: sorted(json.dumps(r, sort_keys=True)
                                for r in json.loads(raw)["records"])
    assert by_key(one[1][1]) == by_key(two[1][1])


def test_a_slice_never_names_another_domain():
    url = "https://example.org/essay"
    pick = web("webx", url, "x.json", title="An Essay", authors=["Jane Smith"], date="2020")
    pick["detail"] = "detail of domain one"
    other = web("weby", url, "y.json", title="An Essay", authors=["Jane Smith"], date="2020")
    other["detail"] = "detail of domain two"
    other["capture_sha256"] = "d" * 64
    works, slices = merged({1: vf(1, pick), 2: vf(2, other)})
    w = only_work(works)
    assert w["pick"]["domain"] == 1 and w["web"]["capture_path"] == f"{R}/captures-1/x.json"
    assert w["detail"] == "detail of domain one"
    text = rm.dumps(slices[2]).decode("utf-8")
    assert "captures-1" not in text and "domain one" not in text and "c" * 64 not in text
    r = slices[2]["records"][0]
    assert r["web"]["capture_path"] == f"{R}/captures-2/y.json"
    assert r["capture_sha256"] == "d" * 64 and r["detail"] == "detail of domain two"


def test_an_entry_type_split_is_a_disagreement():
    a = rec("smith2020free", "Free Will", doi="10.1/x")
    b = rec("smith2020free", "Free Will", doi="10.1/x", n=2, entry_type="incollection",
            extra={"booktitle": "Essays"})
    w = only_work(merged({1: vf(1, a), 2: vf(2, b)})[0])
    assert {"field": "entry_type", "values": [
        {"domain": 1, "local": "smith2020free", "value": "article"},
        {"domain": 2, "local": "smith2020free", "value": "incollection"}]} in w["disagreements"]


def test_the_identity_sorts_its_members():
    w = {"fields": {"title": "Free Will", "year": "2020", "author": "Smith, Jane"},
         "web": None, "members": [{"domain": 2, "local": "b"}, {"domain": 1, "local": "z"},
                                  {"domain": 1, "local": "a"}]}
    assert rm.work_identity(w).endswith("|1:a,1:z,2:b")


def test_rename_changes_only_works_json():
    v1 = vf(1, rec("smith2020free", "Free Will"))
    v2 = vf(2, rec("jones2019luck", "Luck", "2019", "Jones, Ann", n=2))
    before = _bytes(merged({1: v1, 2: v2, 3: vf(3)}))
    v3 = vf(3, rec("smith2020free", "Free Agency", n=3))
    after = _bytes(merged({1: v1, 2: v2, 3: v3}))
    keys_before = [w["key"] for w in json.loads(before[0])["works"]]
    keys_after = [w["key"] for w in json.loads(after[0])["works"]]
    assert "smith2020free" in keys_before and "smith2020free" not in keys_after
    assert after[1][1] == before[1][1] and after[1][2] == before[1][2]


# --------------------------------------------------------------------- the step


@pytest.fixture
def workdir(tmp_path):
    w = tmp_path / "ws" / "reviews" / "topic"
    (w / R).mkdir(parents=True)
    return w


def _write(workdir, rel, obj):
    p = workdir / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2), encoding="utf-8")


def _ctx(workdir):
    return st.Ctx(workdir=workdir, workspace=workdir.parent.parent, name="topic",
                  store=ps.Store(workdir), scripts=SCRIPTS, run=None)


def _setup(workdir):
    a = rec("smith2020free", "Free Will", doi="10.1/x", abstract="A")
    b = rec("smith2020free", "Free Will", doi="10.1/x", n=2)
    url = "https://example.org/page"
    page = web("web1", url, "p.json", title="A Page", authors=["Ann Jones"], date="2021")
    _write(workdir, f"{R}/verified-1.json", vf(1, a, page))
    _write(workdir, f"{R}/verified-2.json", vf(2, b))
    _write(workdir, a["raw"]["s2"], {"results": [{"paperId": "P1"}]})
    _write(workdir, b["raw"]["s2"], {"results": [{"paperId": "P2"}]})
    capture = {"url": url, "http_status": 200, "text": "Page text.", "meta": page["web"]["meta"]}
    _write(workdir, f"{R}/captures-1/p.json", capture)
    page["capture_sha256"] = ps.sha256_file(workdir / f"{R}/captures-1/p.json")
    _write(workdir, f"{R}/verified-1.json", vf(1, a, page))


def test_step_merge_records_and_is_current(workdir):
    _setup(workdir)
    ctx = _ctx(workdir)
    res = st.step_merge(ctx, 2)
    assert res["status"] == "ok"
    assert st.merge_current(ctx)
    record = ctx.store.read_record("merge")
    assert set(record["inputs"]) == {f"{R}/verified-1.json", f"{R}/verified-2.json",
                                     f"{R}/raw-1/smith2020free-s2.json",
                                     f"{R}/raw-2/smith2020free-s2.json",
                                     f"{R}/captures-1/p.json"}
    assert set(record["outputs"]) == {f"{R}/works.json", f"{R}/works-1.json",
                                      f"{R}/works-2.json"}
    result = record["result"]
    assert (result["merge_version"], result["works"], result["shared"],
            result["disagreements"]) == (rm.MERGE_VERSION, 2, 1, 0)
    works = json.loads((workdir / f"{R}/works.json").read_text(encoding="utf-8"))
    by = {w["pick"]["local"]: w for w in works["works"]}
    assert by["smith2020free"]["source_id"] == {"source": "s2", "id": "P1"}
    assert isinstance(by["web1"]["content_id"], str)       # the capture was loaded
    # A changed verified file, a changed capture, a new MERGE_VERSION: stale.
    (workdir / f"{R}/captures-1/p.json").write_text("{}", encoding="utf-8")
    assert not st.merge_current(ctx)


def test_merge_version_change_makes_the_record_stale(workdir, monkeypatch):
    _setup(workdir)
    ctx = _ctx(workdir)
    st.step_merge(ctx, 2)
    assert st.merge_current(ctx)
    monkeypatch.setattr(rm, "MERGE_VERSION", rm.MERGE_VERSION + 1)
    assert not st.merge_current(ctx)
    monkeypatch.undo()
    _write(workdir, f"{R}/verified-2.json", vf(2))
    assert not st.merge_current(ctx)


def test_a_kill_before_the_record_leaves_no_record_and_reruns_to_the_same_bytes(
        workdir, monkeypatch):
    _setup(workdir)
    ctx = _ctx(workdir)

    def killed(*a, **k):
        raise RuntimeError("killed")

    monkeypatch.setattr(ctx.store, "write_record", killed)
    with pytest.raises(RuntimeError):
        st.step_merge(ctx, 2)
    first = (workdir / f"{R}/works.json").read_bytes()
    assert ctx.store.read_record("merge") is None and not st.merge_current(ctx)
    monkeypatch.undo()
    assert st.step_merge(ctx, 2)["status"] == "ok" and st.merge_current(ctx)
    # The record covers the domain count it merged: a third domain stales it.
    assert st.merge_current(ctx, 2) and not st.merge_current(ctx, 3)
    assert (workdir / f"{R}/works.json").read_bytes() == first


def test_any_other_exception_is_crashed(workdir, monkeypatch):
    _setup(workdir)
    ctx = _ctx(workdir)

    def boom(*a, **k):
        raise KeyError("x")

    monkeypatch.setattr(rm, "merge_works", boom)
    res = st.step_merge(ctx, 2)
    assert res["status"] == "crashed" and res["blocking"] == ["merge failed: KeyError: 'x'"]
    assert ctx.store.read_record("merge")["result"]["step_status"] == "crashed"
    assert not st.merge_current(ctx)


def test_a_merge_error_is_crashed_and_named(workdir):
    _write(workdir, f"{R}/verified-1.json",
           vf(1, {"key": "smith2020free", "fields": "not a dict"}))
    ctx = _ctx(workdir)
    res = st.step_merge(ctx, 1)
    assert res["status"] == "crashed" and "smith2020free" in res["blocking"][0]
    record = ctx.store.read_record("merge")
    assert record["result"]["step_status"] == "crashed" and record["outputs"] == {}
    assert not st.merge_current(ctx)
    assert not (workdir / f"{R}/works.json").exists()


def test_step_merge_counts_its_drops(workdir):
    """PL-90: a record with a lone brace no longer blocks the review."""
    _write(workdir, f"{R}/verified-1.json",
           vf(1, rec("smith2020free", "Free {Will"), rec("jones2019luck", "Luck", "2019",
                                                       "Jones, Ann")))
    ctx = _ctx(workdir)
    res = st.step_merge(ctx, 1)
    assert res["status"] == "ok"
    result = ctx.store.read_record("merge")["result"]
    assert (result["works"], result["drops"]) == (1, 1)


# ------------------------------------------------------------------- links
#
# `links`, `step_links`, `links_current`, `outline_links` (PL-43 Part 2).

import pipeline_briefs as pb  # noqa: E402
import research_bib as rb  # noqa: E402

J = "intermediate_files/json"


def _bib_text(*entries):
    """`(key, title, author, year, doi[, extra fields])` as a bib's text."""
    return "".join(bib_build.entry_text("article", key, {
        "author": author, "title": title, "year": year, "journal": "Mind",
        **({"doi": doi} if doi else {}), **(extra[0] if extra else {})}) + "\n"
        for key, title, author, year, doi, *extra in entries)


def _bib_record(ctx, n, keys, captures=(), importance=None):
    """A `bib-<n>` record as the bib step writes it: inputs the works file and
    every annotations file, outputs the bib (hashed now) and its captures;
    each key `High` unless `importance` says otherwise."""
    w = ctx.workdir
    ctx.store.write_record(
        f"bib-{n}", inputs=ps.manifest(w, [rm.WORKS_REL, rb.annotations_rel(1),
                                           rb.annotations_rel(2)]),
        outputs=ps.manifest(w, [rb.bib_rel(n), *captures]),
        result={"step_status": "ok", "final_keys": {f"local{i}": k for i, k in enumerate(keys)},
                "importance": {k: (importance or {}).get(k, "High") for k in keys},
                "entries": len(keys), "bib_version": st.BIB_VERSION})


@pytest.fixture
def lr(workdir):
    """Two domains, three works after a real Merge: Free Will (both domains,
    one DOI), Moral Luck (domain 1) and Epistemic Luck (domain 2); both bibs
    and both `bib-<n>` records written; no links yet."""
    free = rec("smith2020free", "Free Will", doi="10.1/x", abstract="A")
    free2 = rec("smith2020free", "Free Will", doi="10.1/x", n=2)
    luck = rec("jones2019luck", "Moral Luck", "2019", "Jones, Ann")
    epist = rec("lee2018know", "Epistemic Luck", "2018", "Lee, Bo", n=2)
    _write(workdir, f"{R}/verified-1.json", vf(1, free, luck))
    _write(workdir, f"{R}/verified-2.json", vf(2, free2, epist))
    for r_, n in ((free, 1), (luck, 1), (free2, 2), (epist, 2)):
        _write(workdir, r_["raw"]["s2"], {"results": [{"paperId": f"{n}{r_['key']}"}]})
    _write(workdir, rb.annotations_rel(1), {"version": 2, "domain": 1, "works": []})
    _write(workdir, rb.annotations_rel(2), {"version": 2, "domain": 2, "works": []})
    ctx = _ctx(workdir)
    assert st.step_merge(ctx, 2)["status"] == "ok"
    keys = {w["fields"]["title"]: w["key"]
            for w in json.loads((workdir / rm.WORKS_REL).read_text(encoding="utf-8"))["works"]}
    ctx.keys = keys
    entry = {"Free Will": ("Smith, Jane", "2020", "10.1/x"),
             "Moral Luck": ("Jones, Ann", "2019", None),
             "Epistemic Luck": ("Lee, Bo", "2018", None)}

    def bib(n, titles):
        (workdir / rb.bib_rel(n)).write_text(
            _bib_text(*((keys[t], t, *entry[t]) for t in titles)), encoding="utf-8")
        _bib_record(ctx, n, [keys[t] for t in titles])

    ctx.bib = bib
    bib(1, ["Free Will", "Moral Luck"])
    bib(2, ["Free Will", "Epistemic Luck"])
    return ctx


def test_links_only_keys_in_two_final_bibs():
    works = [{"key": "a"}, {"key": "b"}, {"key": "c"}]
    shown = {k: {"title": k.upper(), "first_author": "X", "year": "2000"} for k in "abc"}
    got = rm.links(works, {1: ["a", "b"], 2: ["a", "c"], 3: ["c", "a"]}, shown)
    assert got["version"] == 1
    assert got["works"] == [
        {"key": "a", "title": "A", "first_author": "X", "year": "2000", "domains": [1, 2, 3]},
        {"key": "c", "title": "C", "first_author": "X", "year": "2000", "domains": [2, 3]}]
    with pytest.raises(ValueError, match="display"):
        rm.links(works, {1: ["a"], 2: ["a"]}, {})


def test_work_dropped_by_one_domain_leaves_links(lr):
    # Merge saw Free Will in both domains; domain 2 dropped it (it is in no
    # final bib of domain 2), so the work is held by one bib only.
    lr.bib(2, ["Epistemic Luck"])
    assert st.step_links(lr, 2)["status"] == "ok"
    assert json.loads((lr.workdir / rm.LINKS_REL).read_text(encoding="utf-8"))["works"] == []


def test_bib_drop_after_annotate_leaves_links(lr):
    # Both domains kept Free Will at Annotate; the bib step dropped it from
    # domain 1 (a validation drop). The slice and annotations still say
    # "shared", the final bibs say otherwise.
    ann = {"version": 2, "domain": 1, "works": [
        {"key": "smith2020free", "decision": "keep"}]}
    _write(lr.workdir, rb.annotations_rel(1), ann)
    lr.bib(2, ["Free Will", "Epistemic Luck"])      # the records bind the new annotations
    lr.bib(1, ["Moral Luck"])
    assert st.step_links(lr, 2)["status"] == "ok"
    assert json.loads((lr.workdir / rm.LINKS_REL).read_text(encoding="utf-8"))["works"] == []
    # With the work in both bibs it is the link.
    lr.bib(1, ["Free Will", "Moral Luck"])
    assert st.step_links(lr, 2)["status"] == "ok"
    got = json.loads((lr.workdir / rm.LINKS_REL).read_text(encoding="utf-8"))["works"]
    assert [(w["key"], w["domains"]) for w in got] == [(lr.keys["Free Will"], [1, 2])]


def test_links_step_writes_its_record_and_current_rule(lr):
    res = st.step_links(lr, 2)
    assert res["status"] == "ok", res
    rec_ = lr.store.read_record("links")
    assert sorted(rec_["inputs"]) == sorted([rm.WORKS_REL, rb.annotations_rel(1),
                                             rb.annotations_rel(2)])
    assert list(rec_["outputs"]) == [rm.LINKS_REL]
    digests = st.generation_digests(lr, [1, 2])
    assert {k: rec_["result"][k] for k in digests} == digests and rec_["result"]["links"] == 1
    assert st.links_current(lr, 2)
    # An annotations file changes: stale.
    _write(lr.workdir, rb.annotations_rel(2), {"version": 2, "domain": 2, "works": [], "x": 1})
    assert not st.links_current(lr, 2)


def test_links_not_computed_while_a_bib_is_stale(lr):
    assert st.step_links(lr, 2)["status"] == "ok" and st.links_current(lr, 2)
    record = lr.store.read_record("links")
    # Domain 2's bib changes after its record (no barrier left this hash).
    with open(lr.workdir / rb.bib_rel(2), "a", encoding="utf-8") as fh:
        fh.write("% edited\n")
    assert not st.links_current(lr, 2)
    (lr.workdir / rm.LINKS_REL).unlink()
    res = st.step_links(lr, 2)
    assert res["status"] == "blocked" and "bib-2" in res["blocking"][0]
    assert not (lr.workdir / rm.LINKS_REL).exists()          # nothing computed
    assert lr.store.read_record("links") == record           # no new record
    # The same for a bib whose record is gone.
    lr.store.drop_record("bib-1")
    assert st.step_links(lr, 2)["status"] == "blocked"


def test_links_need_a_merge_over_today_s_domain_count(lr):
    """A merge record over fewer domains than the plan has blocks links:
    the record binds only the verified files it read."""
    assert st.step_links(lr, 2)["status"] == "ok" and st.links_current(lr, 2)
    merge = lr.store.read_record("merge")
    lr.store.write_record("merge", inputs=merge["inputs"], outputs=merge["outputs"],
                          result={**merge["result"], "domains": 1})
    assert not st.links_current(lr, 2)
    assert st.step_links(lr, 2)["blocking"][0].endswith(": merge is not current")


def test_barrier_stamp_keeps_links_current(lr):
    import pipeline  # noqa: PLC0415

    assert st.step_links(lr, 2)["status"] == "ok"
    digests = st.generation_digests(lr, [1, 2])

    def current(n):
        return pipeline.bib_current(lr, n)

    assert st.links_current(lr, 2, current=current)
    # The barrier stamps a field into both bibs and records the new hashes.
    for n in (1, 2):
        path = lr.workdir / rb.bib_rel(n)
        path.write_text(path.read_text(encoding="utf-8").replace(
            "journal = {Mind}", "journal = {Mind},\n  evidence = {EVIDENCE-ABSTRACT}"),
            encoding="utf-8")
    assert not st.links_current(lr, 2)                       # the plain rule says stale
    lr.store.write_record("barrier", inputs={}, result={"step_status": "ok"},
                          outputs=ps.manifest(lr.workdir, [rb.bib_rel(1), rb.bib_rel(2)]))
    assert st.links_current(lr, 2, current=current)
    assert st.generation_digests(lr, [1, 2]) == digests      # recorded hashes, not bytes
    # A rebuilt bib-2 (a new recorded hash) makes links stale.
    lr.bib(2, ["Free Will"])
    lr.store.write_record("barrier", inputs={}, result={"step_status": "ok"},
                          outputs=ps.manifest(lr.workdir, [rb.bib_rel(1), rb.bib_rel(2)]))
    assert st.generation_digests(lr, [1, 2]) != digests
    assert not st.links_current(lr, 2, current=current)


def test_keys_digest_follows_final_keys_only(lr):
    d0 = st.generation_digests(lr, [1, 2])
    path = lr.workdir / rb.bib_rel(2)
    old = lr.keys["Epistemic Luck"]
    path.write_text(path.read_text(encoding="utf-8").replace(old, old + "x"), encoding="utf-8")
    _bib_record(lr, 2, [lr.keys["Free Will"], old + "x"])
    d1 = st.generation_digests(lr, [1, 2])
    assert d1["keys_digest"] != d0["keys_digest"] and d1["bib_digest"] != d0["bib_digest"]
    assert st.generation_digests(lr, [1, 2, 3]) is None


def test_keys_digest_follows_each_keys_importance(lr):
    """A rating change under unchanged keys moves a work into or out of the
    planner's and the writers' views: it changes keys_digest. A record
    without the importance of every key is malformed."""
    keys = [lr.keys["Free Will"], lr.keys["Epistemic Luck"]]
    _bib_record(lr, 2, keys)
    d0 = st.generation_digests(lr, [1, 2])
    _bib_record(lr, 2, keys, importance={lr.keys["Epistemic Luck"]: "Low"})
    d1 = st.generation_digests(lr, [1, 2])
    assert d1["keys_digest"] != d0["keys_digest"] and d1["bib_digest"] == d0["bib_digest"]
    rec = lr.store.read_record("bib-2")
    for bad in ({}, {lr.keys["Free Will"]: "High"}, {k: None for k in keys}):
        lr.store.write_record("bib-2", inputs=rec["inputs"], outputs=rec["outputs"],
                              result={**rec["result"], "importance": bad})
        assert st.generation_digests(lr, [1, 2]) is None
    res = {k: v for k, v in rec["result"].items() if k != "importance"}
    lr.store.write_record("bib-2", inputs=rec["inputs"], outputs=rec["outputs"], result=res)
    assert st.generation_digests(lr, [1, 2]) is None


def test_display_uses_filled_metadata(lr):
    # The final bib entry carries what the fills wrote; works.json does not.
    key = lr.keys["Free Will"]
    works = json.loads((lr.workdir / rm.WORKS_REL).read_text(encoding="utf-8"))["works"]
    assert next(w for w in works if w["key"] == key)["fields"]["title"] == "Free Will"
    for n, extra in ((1, "Free Will: Filled {Subtitle}"), (2, "Free Will: Filled Subtitle")):
        path = lr.workdir / rb.bib_rel(n)
        path.write_text(path.read_text(encoding="utf-8").replace(
            "title = {Free Will}", f"title = {{{extra}}}"), encoding="utf-8")
        _bib_record(lr, n, [key, lr.keys["Moral Luck" if n == 1 else "Epistemic Luck"]])
    assert st.step_links(lr, 2)["status"] == "ok"
    (item,) = json.loads((lr.workdir / rm.LINKS_REL).read_text(encoding="utf-8"))["works"]
    assert item == {"key": key, "title": "Free Will: Filled Subtitle",
                    "first_author": "Smith", "year": "2020", "domains": [1, 2]}


def test_links_deletes_captures_no_bib_lists(lr):
    cap = "intermediate_files/web_captures"
    for name in ("listed.json", "stale.json"):
        _write(lr.workdir, f"{cap}/{name}", {"url": name})
    _bib_record(lr, 1, [lr.keys["Free Will"], lr.keys["Moral Luck"]], captures=[f"{cap}/listed.json"])
    res = st.step_links(lr, 2)
    assert res["status"] == "ok"
    assert (lr.workdir / cap / "listed.json").is_file() and not (lr.workdir / cap / "stale.json").exists()
    assert lr.store.read_record("links")["result"]["deleted_captures"] == [f"{cap}/stale.json"]
    # A bib record that does not bind the generation's works file blocks, and
    # deletes nothing.
    _write(lr.workdir, f"{cap}/stale.json", {"url": "again"})
    lr.store.write_record("bib-2", inputs={}, outputs=ps.manifest(lr.workdir, [rb.bib_rel(2)]),
                          result={"step_status": "ok", "bib_version": st.BIB_VERSION,
                                  "final_keys": {"a": lr.keys["Free Will"]}})
    res = st.step_links(lr, 2)
    assert res["status"] == "blocked" and "bib-2 does not bind" in res["blocking"][0]
    assert (lr.workdir / cap / "stale.json").is_file()


def _dry_bibs(w, bib1, bib2):
    (w / "literature-domain-1.bib").write_text(bib1, encoding="utf-8")
    (w / "literature-domain-2.bib").write_text(bib2, encoding="utf-8")


def _links_file(w, *items):
    _write(w, rm.LINKS_REL, {"version": 1, "works": [
        {"key": k, "title": k, "first_author": "X", "year": "2000", "domains": d}
        for k, d in items]})


def _item(got, key):
    return next(w for w in got["works"] if w["key"] == key)


def test_outline_links_drop_a_build_remap_and_a_refusal(workdir):
    ctx = _ctx(workdir)
    # `lucka`/`luckb` lose their DOIs and Build's title pass joins them; the
    # survivor `lucka` is held by both domains. `solo` is remapped onto
    # `target`, held in domain 2 only before, and becomes a link. `same`
    # names two works (a refusal): dropped, and so is the key it was split
    # into. `ghost` is in no bib, so it cannot appear.
    jones = ("Jones, Bob", "2010")
    bib1 = _bib_text(("lucka", "Luck and Agency", *jones, "10.1/a"),
                     ("luckb", "Luck and Agency", *jones, None),
                     ("same", "One Work", "Ng, Al", "2001", None),
                     ("keep", "Kept Alone", "Ng, Al", "2002", None),
                     ("solo", "Solo Title", "Ro, Cy", "2005", None))
    bib2 = _bib_text(("lucka", "Luck and Agency", *jones, "10.1/a"),
                     ("luckb", "Luck and Agency", *jones, None),
                     ("same", "A Different Work", "Ng, Al", "2001", None),
                     ("keep", "Kept Alone", "Ng, Al", "2002", None),
                     ("solo", "Solo Title", "Ro, Cy", "2005", None),
                     ("target", "Solo Title", "Ro, Cy", "2005", "10.1/t",
                      {"abstract": "An abstract that makes it the survivor."}))
    _dry_bibs(workdir, bib1, bib2)
    _links_file(workdir, ("lucka", [1, 2]), ("same", [1, 2]), ("ghost", [1, 2]))
    got = st.outline_links(ctx)
    assert [w["key"] for w in got["works"]] == ["keep", "lucka", "target"]
    assert got["version"] == 1
    assert _item(got, "lucka")["domains"] == [1, 2]
    assert _item(got, "target")["domains"] == [1, 2]
    assert _item(got, "target")["files"] == [{"domain": 1, "key": "solo"},
                                             {"domain": 2, "key": "solo"},
                                             {"domain": 2, "key": "target"}]
    assert _item(got, "keep") == {"key": "keep", "title": "Kept Alone", "first_author": "Ng",
                                  "year": "2002", "domains": [1, 2],
                                  "files": [{"domain": 1, "key": "keep"},
                                            {"domain": 2, "key": "keep"}]}
    # The file itself is untouched.
    assert len(json.loads((workdir / rm.LINKS_REL).read_text(encoding="utf-8"))["works"]) == 3


def test_outline_links_follow_the_survivor_not_the_old_links(workdir):
    ctx = _ctx(workdir)
    jones = ("Jones, Bob", "2010")
    _dry_bibs(workdir,
              _bib_text(("lucka", "Luck and Agency", *jones, "10.1/a"),
                        ("luckb", "Luck and Agency", *jones, None)),
              _bib_text(("luckb", "Luck and Agency", *jones, None)))
    # Whatever links.json said (here: the loser alone, or nothing), the
    # survivor is held by both domains, one of them under the loser's key.
    for old in (("luckb", [1, 2]),), ():
        _links_file(workdir, *old)
        (item,) = st.outline_links(ctx)["works"]
        assert item["key"] == "lucka" and item["domains"] == [1, 2]
        assert item["files"] == [{"domain": 1, "key": "lucka"}, {"domain": 1, "key": "luckb"},
                                 {"domain": 2, "key": "luckb"}]
    assert "literature-domain-2.bib (as `luckb`)" in pb.shared_works_block(
        st.outline_links(ctx))


def test_outline_links_drop_a_refused_key_two_domains_hold_as_one_work(workdir):
    ctx = _ctx(workdir)
    _links_file(workdir)
    a = ("same", "One Work", "Ng, Al", "2001", None)
    b = ("same", "A Different Work", "Ng, Al", "2001", None)
    _dry_bibs(workdir, _bib_text(a), _bib_text(b))
    (workdir / "literature-domain-3.bib").write_text(_bib_text(a), encoding="utf-8")
    # Files 1 and 3 hold `same` as work A, file 2 as work B: dedupe refuses
    # file 2's copy, so the key names two works and no domain can cite it.
    # (Domains 1 and 3 do hold A: the key is dropped regardless, and so is
    # the key B was split into.)
    assert st.outline_links(ctx)["works"] == []


def test_outline_links_two_single_domain_keys_merge_into_a_new_link(workdir):
    ctx = _ctx(workdir)
    _links_file(workdir)
    _dry_bibs(workdir, _bib_text(("ka", "Same Work", "Jones, Bob", "2010", None)),
              _bib_text(("kb", "Same Work", "Jones, Bob", "2010", None,
                         {"abstract": "The survivor has an abstract."})))
    (item,) = st.outline_links(ctx)["works"]
    assert item["key"] == "kb" and item["domains"] == [1, 2]
    assert item["files"] == [{"domain": 1, "key": "ka"}, {"domain": 2, "key": "kb"}]
    assert (item["title"], item["first_author"], item["year"]) == ("Same Work", "Jones", "2010")
    assert pb.shared_works_block({"works": [item]}).endswith(
        "In literature-domain-1.bib (as `ka`), literature-domain-2.bib.")


def test_outline_links_without_a_links_file_raises(workdir):
    with pytest.raises(ValueError, match="links"):
        st.outline_links(_ctx(workdir))


def test_a_bib_record_of_the_per_domain_build_is_not_current(lr):
    """A bib-<n> written before the shared build (no bib_version) is stale:
    links is not computed from it, and the bib step rebuilds it."""
    assert st.bib_current(lr, 1)
    rec = lr.store.read_record("bib-1")
    lr.store.write_record("bib-1", inputs=rec["inputs"], outputs=rec["outputs"],
                          result={k: v for k, v in rec["result"].items() if k != "bib_version"})
    assert not st.bib_current(lr, 1)
    res = st.step_links(lr, 2)
    assert res["status"] == "blocked" and "bib-1 is not current" in res["blocking"][0]


def test_a_bib_record_built_before_the_source_ids_sidecar_is_not_current(lr):
    """PL-70: bib_version 2 predates the sidecar, and 3 the importance of each
    key, so the bib step rebuilds either."""
    assert st.BIB_VERSION == 4
    rec = lr.store.read_record("bib-1")
    for old in (2, 3):
        lr.store.write_record("bib-1", inputs=rec["inputs"], outputs=rec["outputs"],
                              result={**rec["result"], "bib_version": old})
        assert not st.bib_current(lr, 1)


def test_two_named_first_authors_on_one_page_are_two_works():
    """Two "Editor's Note" captures of one /latest URL by two people."""
    url = "https://example.org/latest"
    a = web("weba", url, "a.json", title="Editor's Note", authors=["Jane Smith"])
    b = web("webb", url, "b.json", title="Editor's Note", authors=["Carl Jones"])
    assert len(merged({1: vf(1, a), 2: vf(2, b)})[0]["works"]) == 2
    # One person written two ways, or an organisation, does not veto.
    c = web("webc", url, "c.json", title="Editor's Note", authors=["J. Smith"])
    assert len(merged({1: vf(1, a), 2: vf(2, c)})[0]["works"]) == 1
    d = web("webd", url, "d.json", title="Editor's Note", authors=["OpenAI"])
    assert len(merged({1: vf(1, a), 2: vf(2, d)})[0]["works"]) == 1


def test_a_title_joined_web_work_cites_a_shared_own_address():
    """/b->/a, /a->/a, /c->/a: no page clique (b and c share only a final),
    the title pass joins all three, and /a, an address one record was found
    at, serves every capture: the work cites it, whoever the pick is."""
    recs = [web(f"web{x}", f"https://example.org/{x}", f"{x}.json", title="An Essay",
                authors=["Jane Smith"], date="2020") for x in "bac"]
    load = _captures((1, "b.json", "https://example.org/b", "https://example.org/a"),
                     (2, "a.json", "https://example.org/a", "https://example.org/a"),
                     (3, "c.json", "https://example.org/c", "https://example.org/a"))
    works, _ = merged({1: vf(1, recs[0]), 2: vf(2, recs[1]), 3: vf(3, recs[2])},
                      load_capture=load)
    w = only_work(works)
    assert len(w["members"]) == 3
    assert w["fields"]["url"] == "https://example.org/a" == w["web"]["url"]


def test_a_web_work_without_a_url_field_fails_the_step():
    a = web("weba", "https://example.org/a", "a.json", title="An Essay")
    del a["fields"]["url"]
    with pytest.raises(rm.MergeError, match="carry no url"):
        merged({1: vf(1, a)})


def test_an_unreadable_capture_supports_only_its_records_url():
    a = web("weba", OAI, "a.json", title=OAI_TITLE)
    b = web("webb", OAI, "b.json", title=OAI_TITLE)
    load = _captures((2, "b.json", OAI, OAI))           # a.json unreadable
    w = only_work(merged({1: vf(1, a), 2: vf(2, b)}, load_capture=load)[0])
    assert w["web"]["url"] == OAI == w["fields"]["url"]
    members = {"x1": (1, a), "x2": (2, web("webb", "https://example.org/b", "b.json"))}
    load = _captures((2, "b.json", "https://example.org/b", OAI))
    # a.json unreadable supports only its record's OAI; b's capture reached
    # OAI too, so the work cites OAI, not the pick's own /b.
    assert rm.work_url(["x1", "x2"], members, "x2", load) == OAI
    # With b's capture elsewhere there is no common address: the pick's own.
    load = _captures((2, "b.json", "https://example.org/b", "https://example.org/b"))
    assert rm.work_url(["x1", "x2"], members, "x2", load) == "https://example.org/b"


def test_a_page_clique_sharing_only_a_final_url_is_not_joined():
    """a->/z, b->/a, c->/b: a-b and b-c link, a-c do not (no clique), and
    no own address is in all three pages: three works."""
    recs = [web("weba", "https://example.org/a", "a.json", title="One Title"),
            web("webb", "https://example.org/b", "b.json", title="One Title"),
            web("webc", "https://example.org/c", "c.json", title="One Title")]
    load = _captures((1, "a.json", "https://example.org/a", "https://example.org/z"),
                     (2, "b.json", "https://example.org/b", "https://example.org/a"),
                     (3, "c.json", "https://example.org/c", "https://example.org/b"))
    pages = {k: rm.page_urls(n, r, load) for k, n, r in
             [("a", 1, recs[0]), ("b", 2, recs[1]), ("c", 3, recs[2])]}
    import dedupe_bib as db
    assert all(db._pages_link(pages[x], pages[y]) for x, y in ("ab", "bc"))
    assert len(merged({1: vf(1, recs[0]), 2: vf(2, recs[1]), 3: vf(3, recs[2])},
                      load_capture=load)[0]["works"]) == 3


def test_an_unbraced_two_word_organisation_reads_as_a_person():
    """Accepted residual: `Google DeepMind` parses as given + family name,
    so against a named person it vetoes the page join. The result is two
    works, each keeping its own evidence (fail closed)."""
    url = "https://example.org/latest"
    a = web("weba", url, "a.json", title="A Note", authors=["Jane Smith"])
    b = web("webb", url, "b.json", title="A Note", authors=["Google DeepMind"])
    assert len(merged({1: vf(1, a), 2: vf(2, b)})[0]["works"]) == 2


# ------------------------------------------------------------- highly cited


def _w(count, year, as_of="2026-12-05"):
    fields = {} if year is None else {"year": str(year)}
    return {"fields": fields, "cited_by": count,
            "cited_by_as_of": as_of if count is not None else None, "highly_cited": None}


def _flags(*works):
    rm.flag_highly_cited(list(works))
    return [w["highly_cited"] for w in works]


def _counted(r, count, as_of="2026-12-05"):
    return {**r, "cited_by": count, "cited_by_as_of": as_of if count is not None else None}


def test_the_top_of_the_cohort_by_rate_is_flagged():
    # Twenty works, rate 20..39 per year (age 1 each); the 85th percentile by
    # nearest rank is the 17th rate: ranks 17..20 are flagged.
    works = [_w(r, 2025) for r in range(20, 40)]
    flags = _flags(*works)
    assert [w["cited_by"] for w, f in zip(works, flags) if f] == [36, 37, 38, 39]


def test_a_work_under_the_minimum_count_is_never_flagged():
    # Rate 19 is the top of its cohort but count 19 < 20.
    assert _flags(_w(19, 2025), _w(1, 2025)) == [False, False]
    assert _flags(_w(20, 2025), _w(1, 2025)) == [True, False]


def test_ties_at_the_threshold_are_all_flagged():
    works = [_w(30, 2025), _w(30, 2025), _w(30, 2025), _w(1, 2025)]
    assert _flags(*works) == [True, True, True, False]


def test_the_rate_divides_by_the_age_at_the_works_own_lookup():
    # 100 citations over 10 years (rate 10) against 40 over 1 year (rate 40).
    old, young = _w(100, 2016), _w(40, 2025)
    assert _flags(old, young) == [False, True]
    # One work looked up in 2026, one in 2030: each uses its own year.
    a, b = _w(100, 2016, "2026-12-05"), _w(100, 2016, "2030-01-01")
    assert _flags(a, b) == [True, False]


def test_a_work_of_the_lookup_year_has_age_one():
    same, future = _w(30, 2026), _w(30, 2030)
    assert _flags(same, future, _w(1, 2025)) == [True, True, False]


def test_no_count_or_no_year_is_not_flagged_and_not_in_the_cohort():
    works = [_w(None, 2020), _w(500, None), _w(500, "n.d."), _w(30, 2025), _w(1, 2025)]
    # The cohort is the last two: threshold is the 2nd of 2 rates (nearest rank 2).
    assert _flags(*works) == [False, False, False, True, False]


def test_a_count_without_a_lookup_date_is_not_flagged():
    w = {"fields": {"year": "2020"}, "cited_by": 500, "cited_by_as_of": None}
    assert _flags(w, _w(1, 2025)) == [False, False]


def test_an_empty_cohort_flags_nothing():
    assert _flags(_w(None, 2020), _w(50, None)) == [False, False]
    rm.flag_highly_cited([])


def test_a_merged_work_takes_the_largest_count_of_its_members_and_its_date():
    a = _counted(rec("smith2020free", "Free Will", doi="10.1/x"), 12, "2026-01-01")
    b = _counted(rec("smith2020freeq", "Free Will", doi="10.1/x", n=2), 40, "2026-06-01")
    c = _counted(rec("smith2020freer", "Free Will", doi="10.1/x", n=3), 5, "2026-12-01")
    w = only_work(merged({1: vf(1, a), 2: vf(2, b), 3: vf(3, c)})[0])
    assert (w["cited_by"], w["cited_by_as_of"]) == (40, "2026-06-01")


def test_equal_counts_take_the_latest_date():
    a = _counted(rec("smith2020free", "Free Will", doi="10.1/x"), 40, "2026-01-01")
    b = _counted(rec("smith2020freeq", "Free Will", doi="10.1/x", n=2), 40, "2026-06-01")
    w = only_work(merged({1: vf(1, a), 2: vf(2, b)})[0])
    assert (w["cited_by"], w["cited_by_as_of"]) == (40, "2026-06-01")


def test_a_work_without_any_count_carries_none_and_is_not_flagged():
    w = only_work(merged({1: vf(1, rec("smith2020free", "Free Will"))})[0])
    assert (w["cited_by"], w["cited_by_as_of"], w["highly_cited"]) == (None, None, False)


def test_merge_sets_highly_cited_on_works_json_only():
    hot = _counted(rec("smith2025hot", "Hot Topic", "2025", doi="10.1/h"), 80)
    cold = _counted(rec("jones2025cold", "Cold Topic", "2025", "Jones, Ann", doi="10.1/c"), 1)
    works, slices = merged({1: vf(1, hot, cold)})
    by = {w["pick"]["local"]: w for w in works["works"]}
    assert by["smith2025hot"]["highly_cited"] is True
    assert by["jones2025cold"]["highly_cited"] is False


def test_a_slice_is_byte_identical_with_and_without_counts():
    plain = rec("smith2025hot", "Hot Topic", "2025", doi="10.1/h")
    counted = _counted(plain, 80)
    w1, s1 = merged({1: vf(1, plain)})
    w2, s2 = merged({1: vf(1, counted)})
    assert rm.dumps(s1[1]) == rm.dumps(s2[1])
    assert b"cited" not in rm.dumps(s2[1]) and b"highly" not in rm.dumps(s2[1])
    assert rm.dumps(w1) != rm.dumps(w2)
