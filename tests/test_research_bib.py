"""Tests for research_bib.py and pipeline_steps.step_bib (the bib step of
PL-43). Enrichment runs in process with its lookups faked; the cleaner is
faked through ctx.run (the integration test runs the real one). No network."""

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

import bib_build  # noqa: E402
import enrich_bibliography as eb  # noqa: E402
import pipeline_steps as st  # noqa: E402
import pipeline_store as ps  # noqa: E402
import research_bib as rb  # noqa: E402
import research_notes  # noqa: E402
from ledger_binding import BINDING_SCHEMA_VERSION, bib_file_sha256  # noqa: E402
from stamp_evidence import abstract_hash, parse_entry_fields, split_entries  # noqa: E402

R = "intermediate_files/research"
J = "intermediate_files/json"
P = "intermediate_files/pipeline"

ABSTRACT = ("Frankfurt argues that persons are distinguished by second-order volitions, "
            "desires about which desires move them to act. Freedom of the will is the "
            "capacity to have the will one wants, and moral responsibility does not "
            "require the ability to do otherwise in his account of the will.")
PAGE = ("Luck and the Problem of Moral Responsibility, an essay by Jane Doe published "
        "on 3 March 2021. This post argues that resultant moral luck undermines the "
        "standard compatibilist picture of responsibility in a way that the usual "
        "replies cannot repair, and it ends with a proposal for a graded view of "
        "blame that tracks control rather than outcomes in ordinary cases.")
SPAN = "resultant moral luck undermines the standard compatibilist picture"
URL = "https://blog.example.org/luck"


def overview(**over):
    base = {"DOMAIN_OVERVIEW": "The debate over free will and responsibility.",
            "KEY_POSITIONS": "- Compatibilism: the main view.",
            "NOTABLE_GAPS": "Little on luck.",
            "SYNTHESIS_GUIDANCE": "Lead with Frankfurt.",
            "RELEVANCE_TO_PROJECT": "Central to the project."}
    base.update(over)
    return base


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ fixtures


@pytest.fixture
def workdir(tmp_path):
    w = tmp_path / "ws" / "reviews" / "topic"
    for d in (J, R, f"{P}/reports"):
        (w / d).mkdir(parents=True)
    plan = {"domains": [{"n": 1, "name": "Free will", "focus": "f", "key_questions": []},
                        {"n": 2, "name": "Moral luck", "focus": "g", "key_questions": []}]}
    wj(w, f"{P}/plan.json", plan)
    return w


def wj(w, rel, obj):
    p = w / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2), encoding="utf-8")
    return rel


def api_record(w, n, key, *, entry_type="article", fields=None, abstract=ABSTRACT,
               raws=("crossref",), raw_results=None):
    fields = fields or {"author": "Frankfurt, Harry G.",
                        "title": "Freedom of the Will and the Concept of a Person",
                        "journal": "The Journal of Philosophy", "year": "1971",
                        "volume": "68", "number": "1", "pages": "5--20",
                        "doi": "10.2307/2024717"}
    raw = {}
    for src in raws:
        rel = f"{R}/raw-{n}/{key}-{src}.json"
        wj(w, rel, {"status": "success", "source": src, "query": key,
                    "results": raw_results or [{"doi": fields.get("doi"),
                                                "title": fields["title"]}],
                    "count": 1, "errors": []})
        raw[src] = rel
    return {"key": key, "outcome": "matched", "detail": "", "entry_type": entry_type,
            "fields": fields, "field_sources": {}, "abstract": abstract,
            "abstract_sha256": sha(abstract) if abstract else None,
            "abstract_source": "s2" if abstract else None, "capture_sha256": None,
            "pointers": [{"file": f"{J}/s2_{n}_x.json", "record": key}], "web": None,
            "raw": raw}


def web_record(w, n, *, url=URL, meta=None, text=PAGE, name="cap1.json"):
    meta = {"title": "Luck and the Problem of Moral Responsibility",
            "authors": ["Jane Doe"], "date": "2021-03-03"} if meta is None else meta
    cap = {"url": url, "final_url": url, "retrieved_at": "2026-11-30T00:00:00Z",
           "http_status": 200, "content_type": "text/html", "provenance": "script",
           "title": "Luck and the Problem of Moral Responsibility", "meta": meta, "text": text}
    rel = f"{R}/captures-{n}/{name}"
    wj(w, rel, cap)
    key = bib_build.suffixed_key("web", url)
    missing = [k for k in ("title", "authors", "date") if not meta.get(k)]
    return {"key": key, "outcome": "source_only", "detail": "web capture metadata",
            "entry_type": "misc", "fields": bib_build.web_fields(meta, {}, url=url),
            "field_sources": {}, "abstract": None, "abstract_sha256": None,
            "abstract_source": None, "capture_sha256": ps.sha256_file(w / rel),
            "pointers": [{"stage": "web", "url": url, "capture": name}],
            "web": {"url": url, "capture": name, "meta": meta}, "missing": missing, "raw": {}}


def keep(rec, **over):
    basis = rec.get("abstract_sha256") or rec.get("capture_sha256")
    work = {"key": rec["key"], "decision": "keep", "reason": "relevant",
            "note": "CORE ARGUMENT: x. RELEVANCE: y. POSITION: z.", "importance": "High",
            "tags": ["free-will"], "basis_sha256": basis}
    if rec.get("web"):
        work["web_span"] = [SPAN]
    work.update(over)
    return work


def drop(rec, reason="off topic"):
    return {"key": rec["key"], "decision": "drop", "reason": reason}


def domain(w, n, records, works, *, ov=None, report=None, slugs=None):
    wj(w, f"{R}/verified-{n}.json", {"version": 1, "domain": n, "records": records,
                                      "drops": []})
    wj(w, f"{R}/annotations-{n}.json", {"version": 1, "domain": n, "works": works,
                                         "overview": ov or overview()})
    wj(w, f"{P}/reports/find-{n}.json", report or {
        "candidates_path": "x", "sources": 1, "source_issues": [], "gaps": [],
        "listed_per_search": {}, "search_date": "2026-11-30",
        "search_sources": ["Semantic Scholar", "OpenAlex"]})
    wj(w, f"{R}/slugs-{n}.json", slugs or {"sep_entries": ["freewill"], "iep_entries": []})


def annotated(ctx, n):
    w = ctx.workdir
    rels = [f"{R}/verified-{n}.json", f"{R}/annotations-{n}.json"]
    caps = w / R / f"captures-{n}"
    if caps.is_dir():
        rels += [f"{R}/captures-{n}/{p.name}" for p in caps.iterdir()]
    ctx.store.write_record(f"annotate-{n}", inputs=ps.manifest(w, rels), outputs={},
                           result={"step_status": "ok"})


class Runner:
    """ctx.run: enrichment in process (lookups faked), a fake cleaner that
    writes a bound ledger. `fail` names a step prefix that raises."""

    def __init__(self, monkeypatch, abstracts=None, fail=None, real_clean=False):
        self.abstracts = abstracts or {}
        self.fail = fail
        self.real_clean = real_clean
        self.calls = []
        monkeypatch.setattr(eb, "resolve_abstract_for_entry", self._resolve)
        monkeypatch.setattr(eb, "resolve_ndpr_abstract", lambda *a, **k: (None, None))

    def _resolve(self, entry, *a, **k):
        text = self.abstracts.get(entry["key"])
        return (text, "s2") if text else (None, None)

    def __call__(self, step, argv):
        self.calls.append(step)
        if self.fail and step.startswith(self.fail):
            raise RuntimeError(f"boom in {step}")
        bib = Path(argv[1])
        if step.startswith("enrich-"):
            stats = eb.enrich_bibliography(bib, None, "", "", "")
            return 0, "\nEnrichment complete:\n" + "\n".join(eb.summary_lines(stats)) + "\n", ""
        if step.startswith("clean-") and self.real_clean:
            import subprocess
            proc = subprocess.run([sys.executable, *[str(a) for a in argv]],
                                  capture_output=True, text=True)
            return proc.returncode, proc.stdout, proc.stderr
        if step.startswith("clean-"):
            ledger = {"schema_version": BINDING_SCHEMA_VERSION, "bib_file": bib.name,
                      "breaker_tripped": False, "entries": {},
                      "bib_sha256": bib_file_sha256(bib)}
            wj(bib.parent, f"{J}/cleaning_ledger-{bib.stem}.json", ledger)
            out = {"success": True, "total_fields_removed": 0, "entries_cleaned": 0,
                   "entries_total": 0, "matched_entries": 0, "unmatched_entries": 0,
                   "types_downgraded": 0, "years_corrected": 0, "errors": [], "warnings": []}
            return 0, json.dumps(out), ""
        raise AssertionError(step)


def ctx_for(w, run=None):
    return st.Ctx(workdir=w, workspace=w.parent.parent, name="topic", store=ps.Store(w),
                  scripts=SCRIPTS, run=run)


def bib_entries(w, n=1):
    return st.read_bib_entries(w / f"literature-domain-{n}.bib")


def block(w, n=1):
    text = (w / f"literature-domain-{n}.bib").read_text(encoding="utf-8")
    return next(c for c in split_entries(text) if research_notes.is_research_block(c))


# ------------------------------------------------------------- check_slugs


def test_check_slugs(tmp_path):
    p = tmp_path / "s.json"
    assert "missing" in rb.check_slugs(p)[0] and "sep_entries" in rb.check_slugs(p)[0]
    p.write_text("not json", encoding="utf-8")
    assert "malformed" in rb.check_slugs(p)[0]
    p.write_text('{"sep_entries": "x", "iep_entries": []}', encoding="utf-8")
    assert "malformed" in rb.check_slugs(p)[0]
    p.write_text('{"sep_entries": [], "iep_entries": []}', encoding="utf-8")
    assert rb.check_slugs(p) == []


# ----------------------------------------------------- validate_annotations


def _pair(w):
    a = api_record(w, 1, "frankfurt1971freedom")
    web = web_record(w, 1)
    verified = {"version": 1, "domain": 1, "records": [a, web], "drops": []}
    ann = {"version": 1, "domain": 1, "works": [keep(a), keep(web)], "overview": overview()}
    return a, web, verified, ann


def test_valid_annotations_have_no_errors(workdir):
    _, _, verified, ann = _pair(workdir)
    assert rb.validate_annotations(ann, verified) == []


@pytest.mark.parametrize("mutate, needle", [
    (lambda a: a["works"].pop(0), "missing"),
    (lambda a: a["works"].append(dict(a["works"][0])), "listed twice"),
    (lambda a: a["works"][0].update(decision="maybe"), "decision"),
    (lambda a: a["works"][0].update(reason="  "), "reason is empty"),
    (lambda a: a["works"][0].update(basis_sha256="0" * 64), "basis_sha256"),
    (lambda a: a["works"][0].update(stance="x"), "unknown keys"),
    (lambda a: a.update(extra=1), "unknown top-level keys"),
    (lambda a: a.update(version=2), "version is not 1"),
    (lambda a: a.update(domain=2), "domain is not 1"),
    (lambda a: a["works"][0].update(key="nobody2000x"), "not a verified record"),
    (lambda a: a["works"][0].update(tags=["EVIDENCE-WEB"]), "pipeline marker"),
    (lambda a: a["works"][0].update(tags=["INCOMPLETE"]), "pipeline marker"),
    (lambda a: a["works"][0].update(tags=["a,b"]), "comma"),
    (lambda a: a["works"][0].update(note=""), "no note"),
    (lambda a: a["works"][0].update(importance="Top"), "importance"),
    (lambda a: a["works"][0].update(note="unbalanced {brace"), "unbalanced braces"),
    (lambda a: a["works"][0].update(note='Br\\"uck'), "LaTeX"),
    (lambda a: a["works"][1].pop("web_span"), "no web_span"),
    (lambda a: a["works"][0].update(web_span=["x y"]), "not a web work"),
    (lambda a: a["works"][0].update(fill={"title": "X"}), "not a web work"),
    (lambda a: a["works"][1].update(fill={"publisher": "X"}), "unknown field"),
    (lambda a: a["works"][1].update(web_span=["a || b"]), "'||'"),
    (lambda a: a["overview"].pop("KEY_POSITIONS"), "overview must hold"),
    (lambda a: a["overview"].update(KEY_POSITIONS=3), "overview must hold"),
    (lambda a: a["overview"].update(DOMAIN_OVERVIEW="Line one.\nCORE: a stray label"),
     "notes block"),
    (lambda a: a["overview"].update(DOMAIN_OVERVIEW="mail x@y.org"), "`@`"),
    (lambda a: a["overview"].update(DOMAIN_OVERVIEW="a\n" + "=" * 20 + "\nb"), "notes block"),
])
def test_each_annotation_error(workdir, mutate, needle):
    _, _, verified, ann = _pair(workdir)
    mutate(ann)
    errs = rb.validate_annotations(ann, verified)
    assert any(needle in e for e in errs), errs


def test_a_fill_for_a_present_field_is_not_an_annotation_error(workdir):
    _, _, verified, ann = _pair(workdir)
    ann["works"][1]["fill"] = {"title": "Another Title"}
    assert rb.validate_annotations(ann, verified) == []


def test_a_null_basis_is_required_when_the_record_has_no_text(workdir):
    a = api_record(workdir, 1, "frankfurt1971freedom", abstract=None)
    verified = {"version": 1, "domain": 1, "records": [a], "drops": []}
    ann = {"version": 1, "domain": 1, "works": [keep(a, basis_sha256=None)],
           "overview": overview()}
    assert rb.validate_annotations(ann, verified) == []
    ann["works"][0]["basis_sha256"] = sha(ABSTRACT)
    assert any("basis_sha256" in e for e in rb.validate_annotations(ann, verified))



@pytest.mark.parametrize("bad", [[], {}, 3])
def test_a_basis_of_the_wrong_type_is_an_error_not_a_crash(workdir, bad):
    _, _, verified, ann = _pair(workdir)
    ann["works"][0]["basis_sha256"] = bad
    assert any("not a string or null" in e for e in rb.validate_annotations(ann, verified))


# ------------------------------------------------------------- the build


def test_kept_and_dropped(workdir, monkeypatch):
    a = api_record(workdir, 1, "frankfurt1971freedom")
    b = api_record(workdir, 1, "smith2001other", fields={
        "author": "Smith, Jane", "title": "Other Things", "journal": "Mind", "year": "2001"})
    domain(workdir, 1, [a, b], [keep(a), drop(b, "a duplicate edition")])
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    res = st.step_bib(ctx, 1)
    assert res["status"] == "ok", res
    keys = [e["key"] for e in bib_entries(workdir)]
    assert keys == ["frankfurt1971freedom"]
    rec = ctx.store.read_record("bib-1")
    assert rec["result"]["entries"] == 1
    assert rec["result"]["drops"] == [{"key": "smith2001other", "pointers": b["pointers"],
                                       "stage": "annotate", "reason": "a duplicate edition"}]
    assert ctx.store.is_current("bib-1") and st.bib_current(ctx, 1)
    fields = bib_entries(workdir)[0]["fields"]
    assert fields["keywords"].startswith("free-will, High")
    assert "abstract" not in fields          # Verify's text is never written
    # The cleaner's raw file is named for the final key, a byte copy.
    raw = workdir / J / "verify_1_frankfurt1971freedom.json"
    assert raw.read_bytes() == (workdir / a["raw"]["crossref"]).read_bytes()
    assert f"{J}/verify_1_frankfurt1971freedom.json" in rec["outputs"]
    for rel in (f"{J}/enrichment_ledger-literature-domain-1.json",
                f"{J}/cleaning_ledger-literature-domain-1.json",
                f"{J}/encyclopedia_entries-domain-1.json", "literature-domain-1.bib"):
        assert rel in rec["outputs"]
    assert ctx.store.read_record("bib")["result"]["recorded"] == [1]


def test_the_step_skips_a_domain_whose_annotate_is_not_current(workdir, monkeypatch):
    a = api_record(workdir, 1, "frankfurt1971freedom")
    domain(workdir, 1, [a], [keep(a)])
    run = Runner(monkeypatch)
    ctx = ctx_for(workdir, run)
    assert st.step_bib(ctx, 1)["status"] == "ok"
    assert run.calls == [] and ctx.store.read_record("bib-1") is None
    annotated(ctx, 1)
    st.step_bib(ctx, 1)
    calls = list(run.calls)
    st.step_bib(ctx, 1)                     # current now: nothing runs again
    assert run.calls == calls


def test_missing_required_field_is_a_recorded_drop(workdir, monkeypatch):
    a = api_record(workdir, 1, "smith2001other", fields={
        "author": "Smith, Jane", "title": "Other Things", "year": "2001"})
    b = api_record(workdir, 1, "doe2002book", entry_type="book", fields={
        "title": "A Book", "publisher": "OUP", "year": "2002"})
    domain(workdir, 1, [a, b], [keep(a), keep(b)])
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    assert st.step_bib(ctx, 1)["status"] == "ok"
    drops = ctx.store.read_record("bib-1")["result"]["drops"]
    assert [d["reason"] for d in drops] == ["missing required field: journal",
                                            "missing required field: author or editor"]
    assert ctx.store.read_record("bib-1")["result"]["entries"] == 0


def test_a_latex_escape_in_fetched_data_is_a_drop_not_a_crash(workdir, monkeypatch):
    a = api_record(workdir, 1, "bruck2001x", fields={
        "author": 'Br\\"uck, Jan', "title": "Things", "journal": "Mind", "year": "2001"})
    domain(workdir, 1, [a], [keep(a)])
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    assert st.step_bib(ctx, 1)["status"] == "ok"
    assert ctx.store.read_record("bib-1")["result"]["drops"][0]["reason"].startswith(
        "entry fails validation")


def test_zero_kept_domain_writes_a_valid_bib_with_only_the_block(workdir, monkeypatch):
    a = api_record(workdir, 1, "frankfurt1971freedom")
    domain(workdir, 1, [a], [drop(a)])
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    assert st.step_bib(ctx, 1)["status"] == "ok"
    assert bib_entries(workdir) == []
    assert "PAPERS_FOUND: 0 total" in block(workdir)
    assert ctx.store.read_record("bib-1")["result"]["entries"] == 0
    assert st.bib_check(ctx, 1, []) == []


# ----------------------------------------------------------------- web


def test_web_work_key_capture_and_span(workdir, monkeypatch):
    web = web_record(workdir, 1)
    domain(workdir, 1, [web], [keep(web)])
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    assert st.step_bib(ctx, 1)["status"] == "ok"
    [e] = bib_entries(workdir)
    base = bib_build.derive_key(e["fields"], set())
    assert e["key"] == bib_build.suffixed_key(base, f"{URL}|1")
    assert e["fields"]["web_span"] == SPAN and e["fields"]["url"] == URL
    cap = workdir / "intermediate_files" / "web_captures" / f"{e['key']}.json"
    assert cap.read_bytes() == (workdir / R / "captures-1" / "cap1.json").read_bytes()


def test_fills_give_fields_key_and_capture_name(workdir, monkeypatch):
    web = web_record(workdir, 1, meta={"title": None, "authors": [], "date": None})
    fill = {"title": "Luck and the Problem of Moral Responsibility", "authors": ["Jane Doe"],
            "date": "3 March 2021"}
    domain(workdir, 1, [web], [keep(web, fill=fill)])
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    assert st.step_bib(ctx, 1)["status"] == "ok"
    [e] = bib_entries(workdir)
    assert e["fields"]["title"] == fill["title"]
    assert e["fields"]["author"] == "Jane Doe" and e["fields"]["year"] == "2021"
    assert e["key"].startswith("doe2021luck")
    assert (workdir / "intermediate_files" / "web_captures" / f"{e['key']}.json").is_file()
    made = ctx.store.read_record("bib-1")["result"]["materialised"]
    assert made == [f"intermediate_files/web_captures/{e['key']}.json"]


def test_a_misleading_fill_absent_from_the_text_is_dropped(workdir, monkeypatch):
    web = web_record(workdir, 1, meta={"title": "Luck and the Problem of Moral Responsibility",
                                       "authors": [], "date": "2021"})
    domain(workdir, 1, [web], [keep(web, fill={"authors": ["Bernard Williams"]})])
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    st.step_bib(ctx, 1)
    [d] = ctx.store.read_record("bib-1")["result"]["drops"]
    assert d["reason"] == "fill not in capture" and d["fill"] == "Bernard Williams"


def test_a_fill_for_a_present_field_is_a_metadata_conflict(workdir, monkeypatch):
    web = web_record(workdir, 1)
    domain(workdir, 1, [web], [keep(web, fill={"title": "A Better Title"})])
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    st.step_bib(ctx, 1)
    [d] = ctx.store.read_record("bib-1")["result"]["drops"]
    assert d["reason"] == "metadata conflict"
    assert d["metadata"] == "Luck and the Problem of Moral Responsibility"
    assert d["fill"] == "A Better Title"


def test_missing_title_and_missing_author_are_drops(workdir, monkeypatch):
    w1 = web_record(workdir, 1, meta={"title": None, "authors": ["Jane Doe"], "date": "2021"})
    w2 = web_record(workdir, 1, url="https://blog.example.org/two", name="cap2.json",
                    meta={"title": "Luck and the Problem", "authors": [], "date": "2021"})
    domain(workdir, 1, [w1, w2], [keep(w1), keep(w2)])
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    st.step_bib(ctx, 1)
    reasons = [d["reason"] for d in ctx.store.read_record("bib-1")["result"]["drops"]]
    assert reasons == ["missing title", "missing required field: author"]


def _two_domains_same_url(w):
    for n in (1, 2):
        web = web_record(w, n)
        domain(w, n, [web], [keep(web)])


def test_same_url_in_two_domains_two_keys_either_order(tmp_path, monkeypatch):
    keys = {}
    for order in ((1, 2), (2, 1)):
        w = tmp_path / f"o{order[0]}" / "reviews" / "topic"
        wj(w, f"{P}/plan.json", {"domains": [{"n": 1, "name": "A", "focus": "f",
                                              "key_questions": []},
                                             {"n": 2, "name": "B", "focus": "f",
                                              "key_questions": []}]})
        _two_domains_same_url(w)
        ctx = ctx_for(w, Runner(monkeypatch))
        for n in order:
            annotated(ctx, n)
            assert st.step_bib(ctx, 2)["status"] == "ok"
        got = (bib_entries(w, 1)[0]["key"], bib_entries(w, 2)[0]["key"])
        assert got[0] != got[1]
        for k in got:
            assert (w / "intermediate_files" / "web_captures" / f"{k}.json").is_file()
        assert ctx.store.is_current("bib-1") and ctx.store.is_current("bib-2")
        keys[order] = got
    assert keys[(1, 2)] == keys[(2, 1)]


def test_a_leftover_capture_at_the_target_is_replaced(workdir, monkeypatch):
    web = web_record(workdir, 1)
    domain(workdir, 1, [web], [keep(web)])
    fields = bib_build.web_fields(web["web"]["meta"], {}, url=URL)
    key = bib_build.suffixed_key(bib_build.derive_key(fields, set()), f"{URL}|1")
    target = workdir / "intermediate_files" / "web_captures" / f"{key}.json"
    target.parent.mkdir(parents=True)
    target.write_text('{"half": ', encoding="utf-8")
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    assert st.step_bib(ctx, 1)["status"] == "ok"
    assert target.read_bytes() == (workdir / R / "captures-1" / "cap1.json").read_bytes()


def test_a_provisional_capture_changed_after_bib_makes_it_stale(workdir, monkeypatch):
    web = web_record(workdir, 1)
    domain(workdir, 1, [web], [keep(web)])
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    st.step_bib(ctx, 1)
    assert ctx.store.is_current("bib-1")
    cap = workdir / R / "captures-1" / "cap1.json"
    cap.write_text(cap.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert not ctx.store.is_current("bib-1")


# ------------------------------------------------------- rounds and notes


def test_slugs_gaps_and_sources_union_over_rounds(workdir, monkeypatch):
    a = api_record(workdir, 1, "frankfurt1971freedom")
    domain(workdir, 1, [a], [keep(a)],
           slugs={"sep_entries": ["freewill", "luck"], "iep_entries": ["freewill"]},
           report={"search_date": "2026-11-30", "search_sources": ["OpenAlex", "CORE"],
                   "gaps": ["CORE: 429 too many requests", "no work on @luck {x}"]})
    wj(workdir, f"{R}/slugs-1.r1.json", {"sep_entries": ["compat", "freewill"],
                                         "iep_entries": []})
    wj(workdir, f"{R}/find-1.r1.report.json", {
        "search_date": "2026-11-20", "search_sources": ["Semantic Scholar", "OpenAlex"],
        "gaps": ["Stage 4 skipped: no seeds"]})
    # A neighbouring domain's files never count (slugs-11 is not slugs-1).
    wj(workdir, f"{R}/slugs-11.json", {"sep_entries": ["other"], "iep_entries": []})
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    assert st.step_bib(ctx, 1)["status"] == "ok"
    slugs = json.loads((workdir / J / "encyclopedia_entries-domain-1.json")
                       .read_text(encoding="utf-8"))
    assert slugs == {"sep_entries": ["compat", "freewill", "luck"], "iep_entries": ["freewill"]}
    chunk = block(workdir)
    notes = research_notes.parse_block(chunk)
    assert notes.title == "Free will"
    assert "SEARCH_DATE: 2026-11-30" in chunk
    assert "SEARCH_SOURCES: Semantic Scholar, OpenAlex, CORE" in chunk
    assert "PAPERS_FOUND: 1 total (High: 1, Medium: 0, Low: 0)" in chunk
    gaps = dict(notes.sections)["NOTABLE_GAPS"]
    assert gaps.startswith("Little on luck.")
    assert "- Stage 4 skipped: no seeds" in gaps and "- CORE: 429 too many requests" in gaps
    assert "(at)luck (x)" in gaps
    assert [lb for lb, _ in notes.sections] == list(research_notes.IN_LABELS)
    rec = ctx.store.read_record("bib-1")
    for rel in (f"{R}/slugs-1.r1.json", f"{R}/find-1.r1.report.json",
                f"{P}/reports/find-1.json", f"{P}/plan.json"):
        assert rel in rec["inputs"]
    assert f"{R}/slugs-11.json" not in rec["inputs"]


# ------------------------------------------------------- crashes, rerun


@pytest.mark.parametrize("where", ["after-write", "enrich", "clean", "after-validation"])
def test_a_crash_leaves_no_record_and_the_rerun_records(workdir, monkeypatch, where):
    a = api_record(workdir, 1, "frankfurt1971freedom")
    domain(workdir, 1, [a], [keep(a)])
    fail = {"enrich": "enrich-", "clean": "clean-"}.get(where)
    ctx = ctx_for(workdir, Runner(monkeypatch, fail=fail))
    annotated(ctx, 1)
    if where == "after-write":
        real = st.bib_check
        monkeypatch.setattr(st, "bib_check", lambda *a, **k: (_ for _ in ()).throw(
            OSError("killed")))
    elif where == "after-validation":
        real = rb.basis_changes
        monkeypatch.setattr(rb, "basis_changes", lambda *a, **k: (_ for _ in ()).throw(
            OSError("killed")))
    res = st.step_bib(ctx, 1)
    assert res["status"] == "crashed" and "domain 1" in res["blocking"][0]
    assert ctx.store.read_record("bib-1") is None
    assert ctx.store.read_record("bib")["result"]["step_status"] == "crashed"
    if where == "after-write":
        monkeypatch.setattr(st, "bib_check", real)
    elif where == "after-validation":
        monkeypatch.setattr(rb, "basis_changes", real)
    ctx = ctx_for(workdir, Runner(monkeypatch))
    assert st.step_bib(ctx, 1)["status"] == "ok"
    assert ctx.store.is_current("bib-1")


def test_a_rerun_after_an_earlier_record_removes_its_old_files(workdir, monkeypatch):
    a = api_record(workdir, 1, "frankfurt1971freedom")
    web = web_record(workdir, 1)
    domain(workdir, 1, [a, web], [keep(a), keep(web)])
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    st.step_bib(ctx, 1)
    made = ctx.store.read_record("bib-1")["result"]["materialised"]
    assert len(made) == 2
    domain(workdir, 1, [a, web], [keep(a), drop(web)])
    annotated(ctx, 1)
    st.step_bib(ctx, 1)
    assert ctx.store.read_record("bib-1")["result"]["materialised"] == [
        f"{J}/verify_1_frankfurt1971freedom.json"]
    assert not any((workdir / rel).exists() for rel in made if "web_captures" in rel)


# ------------------------------------------------------------ basis


def test_basis_changed_lists_a_different_attested_abstract(workdir, monkeypatch):
    a = api_record(workdir, 1, "frankfurt1971freedom")
    b = api_record(workdir, 1, "smith2001other", fields={
        "author": "Smith, Jane", "title": "Other Things", "journal": "Mind", "year": "2001"},
        abstract=ABSTRACT.replace("Frankfurt", "Smith"))
    c = api_record(workdir, 1, "doe2003third", fields={
        "author": "Doe, Jane", "title": "Third Things", "journal": "Mind", "year": "2003"})
    domain(workdir, 1, [a, b, c], [keep(a), keep(b), keep(c)])
    other = ("A wholly different abstract about compatibilism and the will, written by "
             "another source, which describes the essay's argument in other words and "
             "covers the role of reflective endorsement in freedom and responsibility.")
    ctx = ctx_for(workdir, Runner(monkeypatch, abstracts={
        "frankfurt1971freedom": ABSTRACT, "smith2001other": other}))
    annotated(ctx, 1)
    assert st.step_bib(ctx, 1)["status"] == "ok"
    changed = ctx.store.read_record("bib-1")["result"]["basis_changed"]
    assert changed == [
        {"key": "smith2001other", "reason": "the attested abstract differs from the one "
                                            "the note was written from"},
        {"key": "doe2003third", "reason": "no attested abstract"}]
    ledger = json.loads((workdir / J / "enrichment_ledger-literature-domain-1.json")
                        .read_text(encoding="utf-8"))
    assert ledger["entries"]["frankfurt1971freedom"]["abstract_sha256"] == abstract_hash(ABSTRACT)


def test_a_stale_enrichment_ledger_never_survives_a_rebuild(workdir, monkeypatch):
    a = api_record(workdir, 1, "frankfurt1971freedom")
    domain(workdir, 1, [a], [keep(a)])
    wj(workdir, f"{J}/enrichment_ledger-literature-domain-1.json", {
        "schema_version": 1, "bib_file": "literature-domain-1.bib",
        "entries": {"frankfurt1971freedom": {"abstract_source": "s2",
                                             "abstract_sha256": "f" * 64}}})
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    st.step_bib(ctx, 1)
    ledger = json.loads((workdir / J / "enrichment_ledger-literature-domain-1.json")
                        .read_text(encoding="utf-8"))
    assert ledger["entries"] == {}
    assert "INCOMPLETE" in bib_entries(workdir)[0]["fields"]["keywords"]


def test_bad_annotations_crash_the_build(workdir, monkeypatch):
    a = api_record(workdir, 1, "frankfurt1971freedom")
    domain(workdir, 1, [a], [keep(a, importance="Top")])
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    res = st.step_bib(ctx, 1)
    assert res["status"] == "crashed" and "importance" in res["blocking"][0]
    assert not (workdir / "literature-domain-1.bib").exists()


def test_an_entry_the_cleaner_leaves_invalid_is_dropped_and_the_bib_rebuilt(workdir,
                                                                             monkeypatch):
    # Measured with the real cleaner: an editor-only @book whose publisher a
    # contradicting CrossRef record strips is demoted to a @misc with no
    # author, which bib_validator rejects. It must be a recorded drop, not a
    # crash on every rerun.
    a = api_record(workdir, 1, "frankfurt1971freedom")
    book = api_record(workdir, 1, "doe2002edited", entry_type="book", fields={
        "editor": "Doe, Jane", "title": "The Edited Volume", "year": "2002",
        "publisher": "Oxford University Press", "doi": "10.1000/vol"},
        raw_results=[{"verified": True, "doi": "10.1000/vol", "title": "The Edited Volume",
                      "authors": [], "editors": [{"family": "Doe", "given": "Jane"}],
                      "year": 2002, "year_basis": "published-print", "container_title": "",
                      "publisher": "Hutchinson", "type": "edited-book",
                      "suggested_bibtex_type": "book"}])
    domain(workdir, 1, [a, book], [keep(a), keep(book)])
    ctx = ctx_for(workdir, Runner(monkeypatch, real_clean=True))
    annotated(ctx, 1)
    res = st.step_bib(ctx, 1)
    assert res["status"] == "ok", res
    rec = ctx.store.read_record("bib-1")
    [d] = rec["result"]["drops"]
    assert d["key"] == "doe2002edited" and d["stage"] == "clean"
    assert d["reason"] == "cleaned entry fails validation"
    assert "missing required field 'author' for @misc" in d["detail"]
    assert [e["key"] for e in bib_entries(workdir)] == ["frankfurt1971freedom"]
    assert not (workdir / J / "verify_1_doe2002edited.json").exists()
    assert rec["result"]["materialised"] == [f"{J}/verify_1_frankfurt1971freedom.json"]
    assert ctx.store.is_current("bib-1")


def test_a_domain_whose_every_kept_work_the_cleaner_invalidates(workdir, monkeypatch):
    # Every kept work is dropped by the clean stage: the second pass writes a
    # bib with only the notes block, which validates, so the domain is
    # recorded with zero entries (the thin-domain rule then applies), not a
    # crash on every rerun.
    book = api_record(workdir, 1, "doe2002edited", entry_type="book", fields={
        "editor": "Doe, Jane", "title": "The Edited Volume", "year": "2002",
        "publisher": "Oxford University Press", "doi": "10.1000/vol"},
        raw_results=[{"verified": True, "doi": "10.1000/vol", "title": "The Edited Volume",
                      "authors": [], "editors": [{"family": "Doe", "given": "Jane"}],
                      "year": 2002, "year_basis": "published-print", "container_title": "",
                      "publisher": "Hutchinson", "type": "edited-book",
                      "suggested_bibtex_type": "book"}])
    domain(workdir, 1, [book], [keep(book)])
    ctx = ctx_for(workdir, Runner(monkeypatch, real_clean=True))
    annotated(ctx, 1)
    assert st.step_bib(ctx, 1)["status"] == "ok"
    rec = ctx.store.read_record("bib-1")
    assert rec["result"]["entries"] == 0
    assert [d["stage"] for d in rec["result"]["drops"]] == ["clean"]
    assert bib_entries(workdir) == [] and "PAPERS_FOUND: 0 total" in block(workdir)
    assert rec["result"]["materialised"] == []
    assert ctx.store.is_current("bib-1")


def test_near_until_the_step_starts_no_further_domain(workdir, monkeypatch):
    """A call-bound worker: the first domain with work runs even past the
    margin; the next one stays pending for the next call (no crash, no
    record), and a call with time left builds it."""
    for n in (1, 2):
        a = api_record(workdir, n, "frankfurt1971freedom")
        domain(workdir, n, [a], [keep(a)])
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    annotated(ctx, 2)
    late = 1000.0
    res = st.step_bib(ctx, 2, until=late, clock=lambda: late)
    assert res["status"] == "ok"
    result = ctx.store.read_record("bib")["result"]
    assert result["recorded"] == [1] and result["pending"] == [2]
    assert ctx.store.read_record("bib-2") is None
    res = st.step_bib(ctx, 2, until=late, clock=lambda: late - st.BIB_UNTIL_MARGIN - 1)
    result = ctx.store.read_record("bib")["result"]
    assert res["status"] == "ok" and result["recorded"] == [2] and result["pending"] == []
    assert ctx.store.read_record("bib-2") is not None


def test_an_entry_whose_names_do_not_parse_is_a_drop_not_a_crash(workdir, monkeypatch):
    a = api_record(workdir, 1, "krakovna2020x", fields={
        "author": "A B, C D, E F, G H", "title": "Things", "journal": "Mind", "year": "2020"})
    b = api_record(workdir, 1, "smith2001other", fields={
        "author": "Smith, Jane", "title": "Other Things", "journal": "Mind", "year": "2001"})
    domain(workdir, 1, [a, b], [keep(a), keep(b)])
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    assert st.step_bib(ctx, 1)["status"] == "ok"
    result = ctx.store.read_record("bib-1")["result"]
    assert [d["reason"].split(":")[0] for d in result["drops"]] == ["entry fails validation"]
    assert result["entries"] == 1
