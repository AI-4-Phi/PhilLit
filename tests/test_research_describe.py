"""Tests for research_describe.py's contract part (the content id of a work
description, PL-43 Part 2). Pure functions on works.json-shaped dicts; no
network."""

import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "skills" / "literature-review" / "scripts"
HOOKS = ROOT / "hooks"
for _p in (str(SCRIPTS), str(HOOKS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import research_bib  # noqa: E402
import research_describe as rd  # noqa: E402
import web_evidence  # noqa: E402
from pipeline_store import sha256_file  # noqa: E402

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
    assert rd.content_id(web(), load_capture=loader())


def test_id_ignores_paths_and_keys():
    ld = loader()
    a = web()
    b = web(key="other-key", content_id="x", members=[[2, "z"]],
            source_id={"source": "s", "id": "1"}, abstract="An abstract.",
            abstract_sha256=_sha("An abstract."))
    b["fields"] = dict(a["fields"], journal="Noûs", pages="1-9")
    assert rd.content_id(a, load_capture=ld) == rd.content_id(b, load_capture=ld)
    assert len(rd.content_id(a, load_capture=ld)) == 64
    w1, w2 = web(), web()
    w2["web"]["capture_path"] = "research/captures-2/elsewhere.json"
    assert (rd.content_id(w1, load_capture=loader())
            == rd.content_id(w2, load_capture=loader()))


def test_id_changes_with_basis_hash_fillable_and_contract(monkeypatch):
    ld = loader()
    base = web()
    ref = rd.content_id(base, load_capture=ld)
    other = web(capture_sha256=_sha("another page"))
    assert rd.content_id(other, load_capture=ld) != ref
    # fillable
    w1, w2 = web(missing=["author"]), web(missing=["author", "date"])
    assert rd.content_id(w1, load_capture=ld) != rd.content_id(w2, load_capture=ld)
    assert (rd.content_id(web(missing=["date", "author"]), load_capture=ld)
            == rd.content_id(w2, load_capture=ld))
    assert rd._payload(base, ld)["basis"]["kind"] == "capture"
    # contract
    monkeypatch.setattr(rd, "DESCRIBE_CONTRACT", rd.DESCRIBE_CONTRACT + 1)
    assert rd.content_id(base, load_capture=ld) != ref


def test_two_versions_of_a_page_get_two_ids():
    ld = loader()
    a = web()
    b = web()
    b["fields"] = dict(a["fields"], year="2024")
    assert a["capture_sha256"] == b["capture_sha256"]
    assert rd.content_id(a, load_capture=ld) != rd.content_id(b, load_capture=ld)
    # two mirrors serving one page
    assert (rd.content_id(web(), load_capture=ld)
            != rd.content_id(web(url="https://mirror.org/a"), load_capture=ld))
    # a different first author is a different work
    e = web()
    e["fields"] = dict(a["fields"], author="Smith, Ann")
    assert rd.content_id(e, load_capture=ld) != rd.content_id(a, load_capture=ld)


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


def test_a_work_with_an_abstract_needs_no_description():
    assert rd.description_basis(paper()) is None
    assert rd.needs_description(paper(), {1, 2}) is False
    assert rd.needs_description(paper(abstract=None, abstract_sha256=None), {1}) is False
    assert rd.ids_unique([paper(), paper(key="other")]) == []
    with pytest.raises(ValueError):
        rd.content_id(paper())
    # a web work needs one whatever its abstract field holds
    assert rd.needs_description(web(abstract="Some text.", abstract_sha256=_sha("Some text.")),
                                {1}, load_capture=loader()) is True


def test_dropped_everywhere_needs_none():
    assert rd.needs_description(paper(), set()) is False
    assert rd.needs_description(web(), set(), load_capture=loader()) is False


def test_the_fixed_work_part_is_a_safe_single_line():
    part = rd.NO_ARGUMENT_WORK_PART
    assert part and part == part.strip() and "\n" not in part
    assert not any(c in part for c in "{}\\|%")
    assert not hasattr(rd, "NO_TEXT_WORK_PART")


def test_ids_unique_refuses_one_digest_for_two_payloads(monkeypatch):
    ld = loader()
    a, b = web(), web(key="zzz")
    assert rd.ids_unique([a, b, copy.deepcopy(a)], load_capture=ld) == []
    c = web(capture_sha256=_sha("Another."))
    monkeypatch.setattr(rd, "_digest", lambda payload: "0" * 64)
    errors = rd.ids_unique([a, c], load_capture=ld)
    assert len(errors) == 1 and "0" * 64 in errors[0]
    assert rd.ids_unique([a, copy.deepcopy(a)], load_capture=ld) == []


def test_shared_objects_are_aliases():
    import bib_identity
    assert rd._title_key is bib_identity.title_key
    assert rd.first_author_surname is bib_identity.first_author_surname
    assert rd.capture_provenance is web_evidence.capture_provenance


# ============================================================ batches

CAP_REL = f"{research_bib.RESEARCH_DIR}/captures-1/web1.json"
CAP_TEXT = ("The extended mind thesis says that cognition can reach beyond "
            "the skull into notebooks and phones, and this page argues for it "
            "at some length with several examples.")


def _write_capture(workdir, rel=CAP_REL, capture=None):
    path = Path(workdir) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    cap = capture or {**GOOD, "text": CAP_TEXT, "url": "https://example.org/a"}
    path.write_text(json.dumps(cap), encoding="utf-8")
    return sha256_file(path)


def _load(workdir):
    def load(rel):
        try:
            return json.loads((Path(workdir) / rel).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    return load


def disk_web(workdir, rel=CAP_REL, missing=("authors",), **over):
    sha = _write_capture(workdir, rel)
    w = web(missing=missing, capture_sha256=sha, **over)
    w["web"]["capture_path"] = rel
    return w


def numbered(i, workdir):
    """The i-th web work, its capture written under ``workdir``."""
    rel = f"{research_bib.RESEARCH_DIR}/captures-1/num{i}.json"
    path = Path(workdir) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**GOOD, "text": f"Page number {i}."}), encoding="utf-8")
    w = web(missing=["authors"], url=f"https://example.org/p{i}", key=f"k{i}",
            capture_sha256=sha256_file(path), members=[{"domain": 1, "local": f"l{i}"}])
    w["fields"] = dict(w["fields"], title=f"Work {i}")
    w["web"]["capture_path"] = rel
    return w


def ann(domain, decisions):
    return {"version": 1, "domain": domain,
            "works": [{"key": k, "decision": d} for k, d in decisions.items()]}


SPAN = "cognition can reach beyond the skull into notebooks"


def good_desc(entry, **over):
    is_web = entry["web"] is not None
    d = {"id": entry["id"], "abstained": False, "note": "The work argues X.",
         "web_span": [SPAN] if is_web else [], "fill": {}}
    d.update(over)
    return d


def out_for(man, sha=None, works=None):
    return {"version": 1, "batch": man["batch"],
            "manifest_sha256": sha or rd.sha256_bytes(rd.manifest_bytes(man)),
            "works": works if works is not None else [good_desc(e) for e in man["works"]]}


def issued(workdir, works, k=1):
    by_id = {rd.content_id(w, load_capture=_load(workdir)): w for w in works}
    ids = sorted(by_id)
    man = rd.manifest(by_id, ids, k)
    sha = rd.write_manifest(workdir, k, man)
    return by_id, man, sha


# ------------------------------------------------------------ needed

def test_needed_maps_kept_web_works_with_a_capture_to_their_ids(tmp_path):
    a = numbered(1, tmp_path)
    b = numbered(2, tmp_path)
    b["members"] = [{"domain": 2, "local": "x"}]
    c = numbered(3, tmp_path)
    c["members"] = [{"domain": 1, "local": "l3"}, {"domain": 2, "local": "y"}]
    nobasis = numbered(4, tmp_path)
    nobasis["capture_sha256"] = None
    paper_work = paper(members=[{"domain": 1, "local": "l5"}])
    w = disk_web(tmp_path, members=[{"domain": 2, "local": "w"}])
    anns = {1: ann(1, {"l1": "keep", "l3": "drop", "l4": "keep", "l5": "keep"}),
            2: ann(2, {"x": "drop", "y": "keep", "w": "keep"})}
    ld = _load(tmp_path)
    got = rd.needed({"works": [a, b, c, nobasis, paper_work, w]}, anns, load_capture=ld)
    assert set(got) == {rd.content_id(a, load_capture=ld), rd.content_id(c, load_capture=ld),
                        rd.content_id(w, load_capture=ld)}
    assert got[rd.content_id(a, load_capture=ld)] is a
    # without a loader a web work fails closed
    assert rd.needed([a, b, c, nobasis, paper_work, w], anns) == {}


def test_a_review_of_works_with_abstracts_needs_no_description():
    works = [paper(members=[{"domain": 1, "local": "l1"}]),
             paper(key="b", members=[{"domain": 1, "local": "l2"}],
                   fields={"title": "Other", "year": "2024", "author": "Roe, Rae"})]
    anns = {1: ann(1, {"l1": "keep", "l2": "keep"})}
    assert rd.needed(works, anns) == {}


# ------------------------------------------------------------ manifests

def test_manifest_shape_sorted_by_id(tmp_path):
    works = [numbered(i, tmp_path) for i in range(1, 4)] + [disk_web(tmp_path)]
    by_id, man, sha = issued(tmp_path, works, k=4)
    assert set(man) == {"version", "batch", "works"}
    assert man["version"] == 1 and man["batch"] == 4
    assert [e["id"] for e in man["works"]] == sorted(by_id)
    for e in man["works"]:
        assert set(e) == {"id", "entry_type", "fields", "basis_sha256", "web"}
        w = by_id[e["id"]]
        assert e["web"] == {"url": w["web"]["url"], "capture_path": w["web"]["capture_path"],
                            "capture_sha256": w["capture_sha256"],
                            "meta": w["web"]["meta"], "missing": ["authors"]}
        assert e["basis_sha256"] == w["capture_sha256"]
    assert sha == sha256_file(tmp_path / rd.manifest_rel(4))
    assert rd.manifest_rel(4) == f"{research_bib.RESEARCH_DIR}/describe/batch-4.json"


def test_write_manifest_adopts_equal_bytes_and_refuses_others(tmp_path):
    works = [numbered(1, tmp_path), numbered(2, tmp_path)]
    by_id, man, sha = issued(tmp_path, works)
    assert rd.write_manifest(tmp_path, 1, json.loads(json.dumps(man))) == sha
    other = rd.manifest(by_id, sorted(by_id)[:1], 1)
    with pytest.raises(rd.ManifestError):
        rd.write_manifest(tmp_path, 1, other)
    assert sha256_file(tmp_path / rd.manifest_rel(1)) == sha


def test_retry_uses_the_manifest_not_the_work_map(tmp_path):
    works = [numbered(1, tmp_path), numbered(2, tmp_path)]
    by_id, man, sha = issued(tmp_path, works)
    batch = {"ids": sorted(by_id), "manifest_sha256": sha, "attempts": 1}
    changed = {i: copy.deepcopy(w) for i, w in by_id.items()}
    for w in changed.values():
        w["fields"]["journal"] = "Changed"         # same ids, other payload
    obj, got = rd.issue_manifest(tmp_path, 1, batch, changed)
    assert got == sha and obj == man
    assert sha256_file(tmp_path / rd.manifest_rel(1)) == sha


def test_never_issued_manifest_is_adopted_only_with_equal_bytes(tmp_path):
    works = [numbered(1, tmp_path), numbered(2, tmp_path)]
    by_id, man, sha = issued(tmp_path, works)
    fresh = {"ids": sorted(by_id), "manifest_sha256": None}
    path = tmp_path / rd.manifest_rel(1)
    mtime = path.stat().st_mtime_ns
    assert rd.issue_manifest(tmp_path, 1, fresh, by_id) == (man, sha)
    assert path.stat().st_mtime_ns == mtime          # adopted, not rewritten


def test_edited_never_issued_manifest_is_rewritten(tmp_path):
    works = [numbered(1, tmp_path), numbered(2, tmp_path)]
    by_id, man, sha = issued(tmp_path, works)
    path = tmp_path / rd.manifest_rel(1)
    edited = copy.deepcopy(man)
    edited["works"][0]["fields"]["title"] = "Tampered."      # same id list
    path.write_bytes(rd.manifest_bytes(edited))
    fresh = {"ids": sorted(by_id), "manifest_sha256": None}
    assert rd.issue_manifest(tmp_path, 1, fresh, by_id) == (man, sha)
    assert sha256_file(path) == sha
    # the work map decides a never-issued manifest's bytes
    changed = {i: copy.deepcopy(w) for i, w in by_id.items()}
    for w in changed.values():
        w["fields"]["journal"] = "Changed"
    obj, sha2 = rd.issue_manifest(tmp_path, 1, fresh, changed)
    assert obj["works"][0]["fields"]["journal"] == "Changed"
    assert sha2 != sha and sha256_file(path) == sha2


def test_issue_refuses_a_manifest_changed_or_lost_after_issue(tmp_path):
    by_id, man, sha = issued(tmp_path, [numbered(1, tmp_path)])
    batch = {"ids": sorted(by_id), "manifest_sha256": sha, "attempts": 1}
    path = tmp_path / rd.manifest_rel(1)
    path.write_text(path.read_text(encoding="utf-8") + " ", encoding="utf-8")
    with pytest.raises(rd.ManifestError):
        rd.issue_manifest(tmp_path, 1, batch, by_id)
    path.unlink()
    with pytest.raises(rd.ManifestError):
        rd.issue_manifest(tmp_path, 1, batch, by_id)


# ------------------------------------------------------------ lifecycle

def _batch(ids, sha="s" * 64, attempts=0):
    return {"ids": list(ids), "manifest_sha256": sha, "attempts": attempts}


def test_all_orphaned_batch_neither_runs_nor_blocks():
    batches = {"1": _batch(["a", "b"], attempts=2)}
    plan = rd.plan_batches(batches, {"a": 2, "b": 2}, missing={"a", "b", "c"},
                           needed={"c"})
    assert plan.reissue == [] and plan.blocked == []
    assert plan.new == [["c"]]
    plan = rd.plan_batches({"1": _batch(["a"], attempts=1)}, {}, {"a"}, set())
    assert plan == rd.BatchPlan(reissue=[], new=[], blocked=[], blocked_batch={})


def test_pending_mixed_batch_is_reissued_from_its_manifest():
    # a: indexed, b: needed and missing, c: orphaned
    batches = {"1": _batch(["a", "b", "c"], attempts=1)}
    plan = rd.plan_batches(batches, {"b": 1}, missing={"b", "c"}, needed={"a", "b"})
    assert plan.reissue == [1] and plan.new == [] and plan.blocked == []


def test_a_b_with_a_orphaned_moves_b_to_a_new_batch():
    batches = {"1": {"ids": ["a", "b"], "manifest_sha256": None}}
    plan = rd.plan_batches(batches, {}, missing={"a", "b"}, needed={"b"})
    assert plan.reissue == [] and plan.new == [["b"]] and plan.blocked == []
    # every id still derivable: the batch is issued as registered
    plan = rd.plan_batches(batches, {}, missing={"a", "b"}, needed={"a", "b"})
    assert plan.reissue == [1] and plan.new == []
    # once b sits in a later batch, the old one is not reissued with it
    batches["2"] = {"ids": ["b"], "manifest_sha256": None}
    plan = rd.plan_batches(batches, {}, missing={"a", "b"}, needed={"a", "b"})
    assert plan.reissue == [2] and plan.new == [["a"]]


def test_new_ids_are_batched_by_thirty_sorted_by_id():
    ids = {f"{i:064x}" for i in range(65)}
    plan = rd.plan_batches({}, {}, missing=ids, needed=ids)
    assert rd.BATCH_SIZE == 30
    assert [len(b) for b in plan.new] == [30, 30, 5]
    assert sum(plan.new, []) == sorted(ids)


def _run(tmp_path, works, k, attempts_seq):
    """Issue batch k over works and run one attempt per entry of
    attempts_seq: 'ok' (all valid), 'bad:<id>' (that id invalid) or
    'none' (no valid report). Returns (batch, id_attempts)."""
    by_id, man, sha = issued(tmp_path, works, k)
    batch = {"ids": sorted(by_id), "manifest_sha256": sha, "attempts": 0}
    id_attempts: dict = {}
    for step in attempts_seq:
        if step == "none":
            res = rd.accept(tmp_path, None, k, f"att-{batch['attempts']}",
                            manifest_sha256=sha)
        else:
            descs = [good_desc(e) for e in man["works"]]
            if step.startswith("bad:"):
                bad = step[4:]
                descs = [dict(d, note="") if d["id"] == bad else d for d in descs]
            res = rd.accept(tmp_path, out_for(man, sha, descs), k,
                            f"att-{batch['attempts']}", manifest_sha256=sha)
        batch, id_attempts = rd.charge_attempt(batch, id_attempts, res)
    return by_id, batch, id_attempts


def test_one_invalid_description_indexes_the_rest(tmp_path):
    works = [numbered(1, tmp_path), numbered(2, tmp_path), numbered(3, tmp_path)]
    by_id, man, sha = issued(tmp_path, works)
    bad = sorted(by_id)[1]
    descs = [dict(good_desc(e), note="") if e["id"] == bad else good_desc(e)
             for e in man["works"]]
    res = rd.accept(tmp_path, out_for(man, sha, descs), 1, "att-0",
                    manifest_sha256=sha)
    assert res.errors == []
    assert sorted(res.accepted) == sorted(set(by_id) - {bad})
    assert list(res.failed) == [bad]
    assert set(rd.described(tmp_path, set(by_id))) == set(by_id) - {bad}
    batch, ida = rd.charge_attempt({"ids": sorted(by_id), "manifest_sha256": sha}, {}, res)
    assert batch["attempts"] == 1 and ida == {bad: 1}
    plan = rd.plan_batches({"1": batch}, ida, missing={bad}, needed=set(by_id))
    assert plan.reissue == [1] and plan.blocked == []
    # index_accepted is the same acceptance, returning the indexed ids
    assert sorted(rd.index_accepted(tmp_path, out_for(man, sha, descs), 1,
                                    "att-1", manifest_sha256=sha)) == sorted(res.accepted)


def test_id_failing_twice_blocks_naming_it(tmp_path):
    works = [numbered(1, tmp_path), numbered(2, tmp_path)]
    bad = sorted(rd.content_id(w, load_capture=_load(tmp_path)) for w in works)[0]
    by_id, batch, ida = _run(tmp_path, works, 3, [f"bad:{bad}", f"bad:{bad}"])
    assert ida == {bad: 2} and batch["attempts"] == 2
    missing = set(by_id) - set(rd.described(tmp_path, set(by_id)))
    assert missing == {bad}
    plan = rd.plan_batches({"3": batch}, ida, missing, set(by_id))
    assert plan.blocked == [bad] and plan.blocked_batch == {bad: 3}
    assert plan.reissue == [] and plan.new == []


def test_exhausted_all_needed_batch_blocks(tmp_path):
    works = [numbered(1, tmp_path), numbered(2, tmp_path)]
    by_id, batch, ida = _run(tmp_path, works, 1, ["none", "none"])
    assert batch["attempts"] == 2 and batch["report_failures"] == 2 and ida == {}
    plan = rd.plan_batches({"1": batch}, ida, set(by_id), set(by_id))
    assert plan.blocked == sorted(by_id)
    assert plan.blocked_batch == {i: 1 for i in by_id}
    assert plan.reissue == [] and plan.new == []


def test_exhausted_with_valid_reports_rebatches_once_failed_ids(tmp_path):
    works = [numbered(1, tmp_path), numbered(2, tmp_path), numbered(3, tmp_path)]
    x, y, _ = sorted(rd.content_id(w, load_capture=_load(tmp_path)) for w in works)
    by_id, batch, ida = _run(tmp_path, works, 1, [f"bad:{x}", f"bad:{y}"])
    assert batch["attempts"] == 2 and batch.get("report_failures", 0) == 0
    assert ida == {x: 1, y: 1}
    # each was indexed on its other attempt; the planner's verdict on the
    # counters alone (as if both were still missing): a once-failed id in a
    # batch with valid reports is rebatched, never blocked
    plan = rd.plan_batches({"1": batch}, ida, {x, y}, set(by_id))
    assert plan.blocked == [] and plan.reissue == [] and plan.new == [[x, y]]


def test_valid_then_whole_failure_rebatches_the_failed_id(tmp_path):
    works = [numbered(1, tmp_path), numbered(2, tmp_path)]
    x = sorted(rd.content_id(w, load_capture=_load(tmp_path)) for w in works)[0]
    by_id, batch, ida = _run(tmp_path, works, 1, [f"bad:{x}", "none"])
    assert batch["attempts"] == 2 and batch["report_failures"] == 1
    assert ida == {x: 1}
    plan = rd.plan_batches({"1": batch}, ida, {x}, set(by_id))
    assert plan.blocked == [] and plan.new == [[x]]


def test_exhausted_partly_orphaned_rebatches_without_blocking(tmp_path):
    works = [numbered(1, tmp_path), numbered(2, tmp_path), numbered(3, tmp_path)]
    by_id, batch, ida = _run(tmp_path, works, 1, ["none", "none"])
    orphan, *live = sorted(by_id)
    plan = rd.plan_batches({"1": batch}, ida, set(by_id), set(live))
    assert plan.blocked == [] and plan.reissue == []
    assert plan.new == [live]
    # the new batch has its own two attempts; the old one stays inert
    batches = {"1": batch, "2": {"ids": live, "manifest_sha256": None}}
    plan = rd.plan_batches(batches, ida, set(by_id), set(live))
    assert plan.reissue == [2] and plan.new == [] and plan.blocked == []


def test_manifest_edited_after_issue_fails_the_attempt(tmp_path):
    works = [numbered(1, tmp_path), numbered(2, tmp_path)]
    by_id, man, sha = issued(tmp_path, works)
    path = tmp_path / rd.manifest_rel(1)
    edited = copy.deepcopy(man)
    edited["works"][0]["fields"]["title"] = "Tampered."
    path.write_bytes(rd.manifest_bytes(edited))
    # the report even binds the edited manifest's hash: still refused
    res = rd.accept(tmp_path, out_for(edited), 1, "att-0", manifest_sha256=sha)
    assert res.accepted == [] and res.errors
    assert any("changed since issue" in e for e in res.errors)
    assert rd.described(tmp_path, set(by_id)) == {}
    batch, ida = rd.charge_attempt({"ids": sorted(by_id), "manifest_sha256": sha}, {}, res)
    assert batch["attempts"] == 1 and ida == {}
    # an agent-typed hash that differs from the manifest's also fails it
    path.write_bytes(rd.manifest_bytes(man))
    res = rd.accept(tmp_path, out_for(man, "0" * 64), 1, "att-1", manifest_sha256=sha)
    assert res.accepted == [] and res.errors


# ------------------------------------------------------------ content and index

def test_same_bytes_new_path_keeps_the_id_and_the_index_entry(tmp_path):
    w1 = disk_web(tmp_path)
    by_id, man, sha = issued(tmp_path, [w1])
    res = rd.accept(tmp_path, out_for(man, sha), 1, "att-0", manifest_sha256=sha)
    assert res.accepted == list(by_id)
    other = f"{research_bib.RESEARCH_DIR}/captures-2/moved.json"
    w2 = disk_web(tmp_path, rel=other)
    assert w2["capture_sha256"] == w1["capture_sha256"]
    cid = rd.content_id(w2, load_capture=_load(tmp_path))
    assert cid in by_id
    assert rd.described(tmp_path, {cid})[cid]["note"] == "The work argues X."


def test_changed_fillable_set_is_a_new_id(tmp_path):
    a = disk_web(tmp_path, missing=["authors"])
    b = disk_web(tmp_path, missing=["authors", "date"])
    ld = _load(tmp_path)
    assert rd.content_id(a, load_capture=ld) != rd.content_id(b, load_capture=ld)
    by_id, man, sha = issued(tmp_path, [a])
    rd.accept(tmp_path, out_for(man, sha), 1, "att-0", manifest_sha256=sha)
    assert rd.described(tmp_path, {rd.content_id(b, load_capture=ld)}) == {}


def test_index_entry_survives_its_batch_record_going_stale(tmp_path):
    by_id, man, sha = issued(tmp_path, [numbered(1, tmp_path)])
    rd.accept(tmp_path, out_for(man, sha), 1, "att-0", manifest_sha256=sha)
    (tmp_path / rd.manifest_rel(1)).unlink()
    (cid,) = by_id
    got = rd.described(tmp_path, {cid})
    assert set(got) == {cid}
    entry = got[cid]
    assert entry["id"] == cid and entry["batch"] == 1 and entry["attempt"] == "att-0"
    assert entry["manifest_sha256"] == sha
    assert rd.index_rel(cid) == f"{research_bib.RESEARCH_DIR}/describe/index/{cid}.json"
    # described reads only the ids asked for
    assert rd.described(tmp_path, set()) == {}


def test_second_acceptance_of_an_indexed_id_does_not_overwrite(tmp_path):
    by_id, man, sha = issued(tmp_path, [numbered(1, tmp_path)])
    (cid,) = by_id
    rd.accept(tmp_path, out_for(man, sha), 1, "att-0", manifest_sha256=sha)
    before = (tmp_path / rd.index_rel(cid)).read_bytes()
    _, man2, sha2 = issued(tmp_path, [numbered(1, tmp_path)], k=2)
    later = out_for(man2, sha2, [good_desc(e, note="Another note.") for e in man2["works"]])
    res = rd.accept(tmp_path, later, 2, "att-0", manifest_sha256=sha2)
    assert res.accepted == [cid]
    assert (tmp_path / rd.index_rel(cid)).read_bytes() == before


def test_unreadable_index_file_counts_as_missing_and_is_replaced(tmp_path):
    by_id, man, sha = issued(tmp_path, [numbered(1, tmp_path)])
    (cid,) = by_id
    path = tmp_path / rd.index_rel(cid)
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    assert rd.described(tmp_path, {cid}) == {}
    rd.accept(tmp_path, out_for(man, sha), 1, "att-0", manifest_sha256=sha)
    assert set(rd.described(tmp_path, {cid})) == {cid}
    # an entry naming another id is not this id's description
    path.write_text(json.dumps({**rd.described(tmp_path, {cid})[cid],
                                "id": "f" * 64}), encoding="utf-8")
    assert rd.described(tmp_path, {cid}) == {}


def test_abstained_description_is_indexed_without_a_note(tmp_path):
    by_id, man, sha = issued(tmp_path, [numbered(1, tmp_path), disk_web(tmp_path)])
    descs = [good_desc(e, abstained=True, note=None, web_span=[]) for e in man["works"]]
    res = rd.accept(tmp_path, out_for(man, sha, descs), 1, "att-0", manifest_sha256=sha)
    assert res.errors == [] and res.failed == {}
    for entry in rd.described(tmp_path, set(by_id)).values():
        assert entry["abstained"] is True and entry["note"] is None


# ------------------------------------------------------------ validation

@pytest.fixture
def batch1(tmp_path):
    works = [numbered(1, tmp_path), disk_web(tmp_path)]
    by_id, man, sha = issued(tmp_path, works)
    web_id = next(i for i, w in by_id.items() if w["web"]["capture_path"] == CAP_REL)
    other_id = next(i for i in by_id if i != web_id)
    return tmp_path, man, sha, web_id, other_id


def _errs(batch1, mutate=None, desc=None):
    workdir, man, sha, web_id, other_id = batch1
    out = desc if desc is not None else out_for(man, sha)
    if mutate:
        mutate(out, {d["id"]: d for d in out["works"]})
    return rd.validate_descriptions(out, man, workdir=workdir)


def _by_id(batch1, mutate):
    workdir, man, sha, web_id, other_id = batch1
    out = out_for(man, sha)
    mutate(out, {d["id"]: d for d in out["works"]})
    return rd.check_descriptions(out, man, workdir=workdir)


def test_a_valid_report_has_no_errors(batch1):
    assert _errs(batch1) == []


@pytest.mark.parametrize("mutate,needle", [
    (lambda o, d: o.update(version=2), "version"),
    (lambda o, d: o.update(batch=9), "batch"),
    (lambda o, d: o.update(manifest_sha256="0" * 64), "manifest_sha256"),
    (lambda o, d: o.update(extra=1), "unknown top-level"),
    (lambda o, d: o.update(works={}), "works is not a list"),
    (lambda o, d: o["works"].append(copy.deepcopy(o["works"][0])), "twice"),
    (lambda o, d: o["works"].append({**o["works"][0], "id": "e" * 64}), "not in the manifest"),
    (lambda o, d: o["works"].append("x"), "not an object"),
])
def test_report_level_errors(batch1, mutate, needle):
    report, per_id = _by_id(batch1, mutate)
    assert any(needle in e for e in report), report


def test_not_an_object_is_a_report_error(batch1):
    workdir, man, *_ = batch1
    report, per_id = rd.check_descriptions(None, man, workdir=workdir)
    assert report and per_id == {}


def _web(b):
    return b[3]


def _other(b):
    return b[4]


@pytest.mark.parametrize("basis", [None, "0" * 64, 3, [], "absent"])
def test_the_describers_basis_is_never_checked_and_the_index_stamps_the_manifests(
        batch1, basis):
    """PL-95: a hand-copied hash, wrong or missing, fails no description; the
    index takes each work's basis from the manifest entry."""
    workdir, man, sha, _web_id, _other_id = batch1
    out = out_for(man, sha)
    for d in out["works"]:
        if basis != "absent":
            d["basis_sha256"] = basis
    assert rd.validate_descriptions(out, man, workdir=workdir) == []
    res = rd.accept(workdir, out, 1, "att-0", manifest_sha256=sha)
    assert res.errors == [] and res.failed == {}
    for e in man["works"]:
        idx = json.loads((workdir / rd.index_rel(e["id"])).read_text(encoding="utf-8"))
        assert e["basis_sha256"] and idx["basis_sha256"] == e["basis_sha256"]


@pytest.mark.parametrize("which,mutate,needle", [
    ("other", lambda d: d.update(note=""), "note"),
    ("other", lambda d: d.update(note="   "), "note"),
    ("other", lambda d: d.update(note=None), "note"),
    ("other", lambda d: d.update(note="An {unbalanced note."), "unbalanced braces"),
    ("other", lambda d: d.update(note="Caf\\'e argues."), "LaTeX"),
    ("other", lambda d: d.update(abstained="no"), "abstained"),
    ("other", lambda d: d.update(extra=1), "unknown keys"),
    ("other", lambda d: d.pop("fill"), "fill"),
    ("web", lambda d: d.update(web_span=[]), "no web_span"),
    ("web", lambda d: d.update(web_span="a span"), "web_span is not a list"),
    ("web", lambda d: d.update(web_span=["one two three four five"]), "6-40 words"),
    ("web", lambda d: d.update(web_span=[" ".join(["word"] * 41)]), "6-40 words"),
    ("web", lambda d: d.update(web_span=["one two three || four five six"]), "'||'"),
    ("web", lambda d: d.update(web_span=[SPAN, SPAN, SPAN]), "at most 2"),
    ("web", lambda d: d.update(web_span=["an {open brace in a span here"]), "unbalanced"),
    ("web", lambda d: d.update(fill={"publisher": "X"}), "unknown field"),
    ("web", lambda d: d.update(fill={"authors": "Doe, Jane"}), "authors is not a list"),
    ("web", lambda d: d.update(fill={"date": ""}), "date is not a non-empty"),
    ("web", lambda d: d.update(fill={"title": "A Page"}), "not a missing field"),
    ("web", lambda d: d.update(fill=[]), "fill is not an object"),
    ("web", lambda d: d.update(abstained=True, note=None), "abstaining description has a web_span"),
    ("web", lambda d: d.update(abstained=True, note=None, web_span=[],
                               fill={"authors": ["Doe, Jane"]}), "abstaining description has a fill"),
])
def test_per_work_errors(batch1, which, mutate, needle):
    target = _web(batch1) if which == "web" else _other(batch1)

    def m(out, by):
        mutate(by[target])
    report, per_id = _by_id(batch1, m)
    assert report == []
    assert list(per_id) == [target], per_id
    assert any(needle in e for e in per_id[target]), per_id[target]


def test_span_shape_rule_is_web_evidences():
    assert web_evidence.MIN_SPAN_WORDS == 6 and web_evidence.MAX_SPAN_WORDS == 40
    assert web_evidence.span_shape_error(" ".join(["w"] * 6)) is None
    assert web_evidence.span_shape_error(" ".join(["w"] * 5))
    assert web_evidence.span_shape_error("a b c || d e f g")


def test_spans_of_six_and_forty_words_pass(batch1):
    for n in (6, 40):
        def m(out, by, n=n):
            by[_web(batch1)]["web_span"] = [" ".join(["word"] * n)]
        assert _by_id(batch1, m) == ([], {})


def test_fill_of_a_missing_field_passes(batch1):
    def m(out, by):
        by[_web(batch1)]["fill"] = {"authors": ["Doe, Jane"]}
    assert _by_id(batch1, m) == ([], {})


def test_missing_description_fails_that_id(batch1):
    def m(out, by):
        out["works"] = [d for d in out["works"] if d["id"] != _other(batch1)]
    report, per_id = _by_id(batch1, m)
    assert report == [] and list(per_id) == [_other(batch1)]
    assert "no description" in per_id[_other(batch1)][0]


def test_a_capture_changed_since_issue_fails_its_work(batch1):
    workdir, man, sha, web_id, other_id = batch1
    (workdir / CAP_REL).write_text("{}", encoding="utf-8")
    report, per_id = rd.check_descriptions(out_for(man, sha), man, workdir=workdir)
    assert report == [] and list(per_id) == [web_id]
    assert "capture" in per_id[web_id][0]
    (workdir / CAP_REL).unlink()
    report, per_id = rd.check_descriptions(out_for(man, sha), man, workdir=workdir)
    assert list(per_id) == [web_id]


def test_shared_grammar_is_aliased():
    assert rd.text_errors is research_bib.text_errors
    assert rd.fill_errors is research_bib.fill_errors
    assert rd.FILL_KEYS is research_bib._FILL_KEYS
    assert rd.SPAN_DELIM is web_evidence.SPAN_DELIM
    assert rd.span_shape_error is web_evidence.span_shape_error
    assert rd.MAX_SPANS == web_evidence.MAX_SPANS
    assert rd.sha256_file is sha256_file


def test_a_description_note_forging_a_label_fails_that_id(tmp_path):
    works = [numbered(1, tmp_path), numbered(2, tmp_path)]
    by_id, man, _sha_ = issued(tmp_path, works)
    bad = sorted(by_id)[0]
    descs = [dict(good_desc(e), note="It argues X. RELEVANCE: forged.") if e["id"] == bad
             else good_desc(e) for e in man["works"]]
    report, per_id = rd.check_descriptions(out_for(man, works=descs), man, workdir=tmp_path)
    assert report == [] and list(per_id) == [bad]
    assert "RELEVANCE:" in per_id[bad][0]


@pytest.mark.parametrize("web", [None, "x", []])
def test_a_manifest_entry_without_a_web_record_fails_its_id_closed(tmp_path, web):
    """Only web works are described; a manifest entry without its web record
    (a damaged file) fails that id and never raises."""
    works = [numbered(1, tmp_path), numbered(2, tmp_path)]
    by_id, man, _sha_ = issued(tmp_path, works)
    descs = [good_desc(e) for e in man["works"]]
    bad = man["works"][0]["id"]
    man = json.loads(json.dumps(man))
    man["works"][0]["web"] = web
    report, per_id = rd.check_descriptions(out_for(man, works=descs), man, workdir=tmp_path)
    assert report == [] and list(per_id) == [bad]
    assert "names no capture" in per_id[bad][0]
