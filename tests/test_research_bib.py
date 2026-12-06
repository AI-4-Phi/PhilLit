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
    """Domain n's verified file, Find's report and slug file, and its
    decisions in the one-note shape of `keep` (`v1-annotations-<n>.json`, a
    test-only file): `annotated` turns them into Merge's slices, v2
    annotations and Describe's index entries."""
    wj(w, f"{R}/verified-{n}.json", {"version": 1, "domain": n, "records": records,
                                      "drops": []})
    wj(w, f"{R}/v1-annotations-{n}.json", {"version": 1, "domain": n, "works": works,
                                            "overview": ov or overview()})
    wj(w, f"{P}/reports/find-{n}.json", report or {
        "candidates_path": "x", "sources": 1, "source_issues": [], "gaps": [],
        "listed_per_search": {}, "search_date": "2026-11-30",
        "search_sources": ["Semantic Scholar", "OpenAlex"]})
    wj(w, f"{R}/slugs-{n}.json", slugs or {"sep_entries": ["freewill"], "iep_entries": []})


def _split_note(note: str):
    """A `keep` note `CORE ARGUMENT: d RELEVANCE: r POSITION: p` as (d, r,
    p): the describer's part and the annotator's two texts, so a work one
    domain keeps gets back the same note. Any other text is the description."""
    if note.startswith("CORE ARGUMENT: ") and " RELEVANCE: " in note \
            and " POSITION: " in note:
        d, rest = note[len("CORE ARGUMENT: "):].split(" RELEVANCE: ", 1)
        r, pos = rest.split(" POSITION: ", 1)
        return d, r, pos
    return note, "y.", "z."


def annotated(ctx, n):
    """Merge every domain with a verified file, write v2 annotations from
    each domain's one-note decisions (`domain`), one Describe index entry per
    work that needs one (the note's work part, the span and the fill of the
    first keeping member) and domain n's annotate record (v2)."""
    w = ctx.workdir
    ndom = 0
    while (w / f"{R}/verified-{ndom + 1}.json").is_file():
        ndom += 1
    one_plan(w, ndom)                    # the plan names exactly the domains built
    assert st.step_merge(ctx, ndom)["status"] == "ok"
    anns, parts = {}, {}
    for m in range(1, ndom + 1):
        v1 = json.loads((w / f"{R}/v1-annotations-{m}.json").read_text(encoding="utf-8"))
        works = []
        for x in v1["works"]:
            if x.get("decision") != "keep":
                works.append(x)
                continue
            d, r, pos = _split_note(x.get("note") or "")
            parts[(m, x["key"])] = {"note": d, "web_span": x.get("web_span") or [],
                                    "fill": x.get("fill") or {}}
            works.append({k: v for k, v in x.items() if k not in ("note", "web_span", "fill")}
                         | {"relevance": r, "position": pos})
        anns[m] = {**v1, "version": 2, "works": works}
        wj(w, rb.annotations_rel(m), anns[m])
    merged = json.loads((w / rm.WORKS_REL).read_text(encoding="utf-8"))
    for cid, work in rd.needed(merged, anns, load_capture=_loader(w)).items():
        part = next((parts[(mb["domain"], mb["local"])] for mb in work["members"]
                     if (mb["domain"], mb["local"]) in parts), None)
        if part is not None:
            index_entry(w, cid, work, **part)
    rels = [rm.slice_rel(n), rb.annotations_rel(n)]
    ctx.store.write_record(f"annotate-{n}", inputs=ps.manifest(w, rels), outputs={},
                           result={"step_status": "ok", "annotations_version": 2})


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


# ----------------------------------------------- validate_domain_annotations


def _v2(rec, **over):
    work = {"key": rec["key"], "decision": "keep", "reason": "relevant",
            "relevance": "It bears on the question.", "position": "A compatibilist view.",
            "importance": "High", "tags": ["free-will"],
            "basis_sha256": rec.get("abstract_sha256") or rec.get("capture_sha256")}
    work.update(over)
    return work


def _pair(w):
    a = api_record(w, 1, "frankfurt1971freedom")
    web = web_record(w, 1)
    slice_ = {"version": 1, "domain": 1, "records": [a, web]}
    ann = {"version": 2, "domain": 1, "works": [_v2(a), _v2(web)], "overview": overview()}
    return a, web, slice_, ann


def test_valid_annotations_have_no_errors(workdir):
    _, _, slice_, ann = _pair(workdir)
    assert rb.validate_domain_annotations(ann, slice_) == []


@pytest.mark.parametrize("mutate, needle", [
    (lambda a: a["works"].pop(0), "missing"),
    (lambda a: a["works"].append(dict(a["works"][0])), "listed twice"),
    (lambda a: a["works"][0].update(decision="maybe"), "decision"),
    (lambda a: a["works"][0].update(reason="  "), "reason is empty"),
    (lambda a: a["works"][0].update(stance="x"), "unknown keys"),
    (lambda a: a["works"][0].update(note="CORE ARGUMENT: x."), "unknown keys"),
    (lambda a: a["works"][1].update(web_span=["a run"]), "unknown keys"),
    (lambda a: a["works"][1].update(fill={"title": "X"}), "unknown keys"),
    (lambda a: a.update(extra=1), "unknown top-level keys"),
    (lambda a: a.update(version=1), "version is not 2"),
    (lambda a: a.update(domain=2), "domain is not 1"),
    (lambda a: a["works"][0].update(key="nobody2000x"), "not a record key"),
    (lambda a: a["works"][0].update(tags=["EVIDENCE-WEB"]), "pipeline marker"),
    (lambda a: a["works"][0].update(tags=["INCOMPLETE"]), "pipeline marker"),
    (lambda a: a["works"][0].update(tags=["a,b"]), "comma"),
    (lambda a: a["works"][0].update(relevance=""), "no relevance"),
    (lambda a: a["works"][0].pop("position"), "no position"),
    (lambda a: a["works"][0].update(importance="Top"), "importance"),
    (lambda a: a["works"][0].update(relevance="unbalanced {brace"), "unbalanced braces"),
    (lambda a: a["works"][0].update(position='Br\\"uck'), "LaTeX"),
    (lambda a: a["overview"].pop("KEY_POSITIONS"), "overview must hold"),
    (lambda a: a["overview"].update(KEY_POSITIONS=3), "overview must hold"),
    (lambda a: a["overview"].update(DOMAIN_OVERVIEW="Line one.\nCORE: a stray label"),
     "notes block"),
    (lambda a: a["overview"].update(DOMAIN_OVERVIEW="mail x@y.org"), "`@`"),
    (lambda a: a["overview"].update(DOMAIN_OVERVIEW="a\n" + "=" * 20 + "\nb"), "notes block"),
])
def test_each_annotation_error(workdir, mutate, needle):
    _, _, slice_, ann = _pair(workdir)
    mutate(ann)
    errs = rb.validate_domain_annotations(ann, slice_)
    assert any(needle in e for e in errs), errs


@pytest.mark.parametrize("basis", ["absent", None, "0" * 64, "c88aa8c9" + "0" * 56, [], 3])
def test_the_annotators_basis_is_never_checked(workdir, basis):
    """PL-93: a hand-copied hash no longer rejects the domain. Absent, null,
    wrong or of the wrong type, the file validates; the annotate record's
    binding of the slice names the text the annotator read."""
    _, _, slice_, ann = _pair(workdir)
    if basis == "absent":
        ann["works"][0].pop("basis_sha256", None)
    else:
        ann["works"][0]["basis_sha256"] = basis
    assert rb.validate_domain_annotations(ann, slice_) == []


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
    [work] = json.loads((workdir / rm.WORKS_REL).read_text(encoding="utf-8"))["works"]
    assert e["key"] == work["key"]                      # Merge's key, review-wide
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
    # The key is Merge's, allocated before Describe's fill: a fill never renames.
    [work] = json.loads((workdir / rm.WORKS_REL).read_text(encoding="utf-8"))["works"]
    assert e["key"] == work["key"]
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


def test_same_url_in_two_domains_is_one_shared_key_either_order(tmp_path, monkeypatch):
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
        assert got[0] == got[1]                          # Merge made them one work
        assert (w / "intermediate_files" / "web_captures" / f"{got[0]}.json").is_file()
        assert ctx.store.is_current("bib-1") and ctx.store.is_current("bib-2")
        keys[order] = got
    assert keys[(1, 2)] == keys[(2, 1)]


def test_a_leftover_capture_at_the_target_is_replaced(workdir, monkeypatch):
    web = web_record(workdir, 1)
    domain(workdir, 1, [web], [keep(web)])
    ctx = ctx_for(workdir, Runner(monkeypatch))
    annotated(ctx, 1)
    [work] = json.loads((workdir / rm.WORKS_REL).read_text(encoding="utf-8"))["works"]
    target = workdir / "intermediate_files" / "web_captures" / f"{work['key']}.json"
    target.parent.mkdir(parents=True)
    target.write_text('{"half": ', encoding="utf-8")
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
    # A shared capture may be another domain's: the bib step never deletes
    # one; links deletes those no current bib record lists.
    caps = [rel for rel in made if "web_captures" in rel]
    assert caps and all((workdir / rel).exists() for rel in caps)
    assert st.step_links(ctx, 1)["status"] == "ok"
    assert not any((workdir / rel).exists() for rel in caps)


def test_kill_after_capture_publish_before_bib_record(workdir, monkeypatch):
    """Killed after the shared capture is published and before bib-1 is
    recorded: the capture stays (no bib step deletes one), the rerun
    publishes the same bytes again and records it, and links keeps it."""
    web = web_record(workdir, 1)
    domain(workdir, 1, [web], [keep(web)])
    ctx = ctx_for(workdir, Runner(monkeypatch, fail="enrich-"))
    annotated(ctx, 1)
    assert st.step_bib(ctx, 1)["status"] == "crashed"
    assert ctx.store.read_record("bib-1") is None
    [work] = json.loads((workdir / rm.WORKS_REL).read_text(encoding="utf-8"))["works"]
    cap = f"intermediate_files/web_captures/{work['key']}.json"
    src = (workdir / R / "captures-1" / "cap1.json").read_bytes()
    assert (workdir / cap).read_bytes() == src
    ctx = ctx_for(workdir, Runner(monkeypatch))
    assert st.step_bib(ctx, 1)["status"] == "ok"
    assert (workdir / cap).read_bytes() == src
    assert cap in ctx.store.read_record("bib-1")["outputs"]
    assert st.step_links(ctx, 1)["status"] == "ok"
    assert (workdir / cap).is_file()


@pytest.mark.parametrize("dies", [1, 2])
def test_kill_between_two_bib_commits_both_orders_all_old_stale(tmp_path, monkeypatch, dies):
    """A new generation of works.json stales both bibs; one domain's bib
    commits, the other's run dies. Links is not computed between the two
    commits (one bib is still the old generation's) and deletes nothing;
    the rerun commits the other and links runs."""
    w = tmp_path / "ws" / "reviews" / "topic"
    _two_domains_same_url(w)
    ctx = ctx_for(w, Runner(monkeypatch))
    for n in (1, 2):
        annotated(ctx, n)
    assert st.step_bib(ctx, 2)["status"] == "ok"
    assert st.step_links(ctx, 2)["status"] == "ok"
    [shared] = json.loads((w / rm.WORKS_REL).read_text(encoding="utf-8"))["works"]
    cap = w / "intermediate_files" / "web_captures" / f"{shared['key']}.json"
    # A new work in domain 2: a new works.json generation.
    web = web_record(w, 2)
    other = api_record(w, 2, "frankfurt1971freedom")
    domain(w, 2, [web, other], [keep(web), keep(other)])
    for n in (1, 2):
        annotated(ctx, n)
    assert not st.bib_current(ctx, 1) and not st.bib_current(ctx, 2)   # all old stale
    ctx = ctx_for(w, Runner(monkeypatch, fail=f"enrich-{dies}"))
    assert st.step_bib(ctx, 2)["status"] == "crashed"
    lives = 3 - dies
    assert st.bib_current(ctx, lives) and not st.bib_current(ctx, dies)
    res = st.step_links(ctx, 2)
    assert res["status"] == "blocked" and f"bib-{dies} is not current" in res["blocking"][0]
    assert cap.is_file()
    ctx = ctx_for(w, Runner(monkeypatch))
    assert st.step_bib(ctx, 2)["status"] == "ok"
    assert st.bib_current(ctx, 1) and st.bib_current(ctx, 2)
    assert st.step_links(ctx, 2)["status"] == "ok"
    assert cap.is_file()


def test_a_noop_broaden_restales_only_its_own_bib_in_the_real_step(tmp_path, monkeypatch):
    """A broaden that finds the same works (works.json byte-identical) in
    the real bib step: no annotation or description is redone and bib-1
    stays current, but bib-2 binds its find rounds (its notes block carries
    the new round's gaps), so it alone is rebuilt. Its keys are unchanged
    (keys_digest), its bytes not (bib_digest): links runs again, and so
    does everything downstream that binds the domain bibs."""
    w = tmp_path / "ws" / "reviews" / "topic"
    for n in (1, 2):
        a = api_record(w, n, "frankfurt1971freedom" if n == 1 else "smith2001other",
                       fields=None if n == 1 else {
                           "author": "Smith, Jane", "title": "Other Things",
                           "journal": "Mind", "year": "2001"})
        domain(w, n, [a], [keep(a)])
    ctx = ctx_for(w, Runner(monkeypatch))
    for n in (1, 2):
        annotated(ctx, n)
    assert st.step_bib(ctx, 2)["status"] == "ok"
    assert st.step_links(ctx, 2)["status"] == "ok"
    works = (w / rm.WORKS_REL).read_bytes()
    before = st.generation_digests(ctx, [1, 2])
    anns = {n: (w / rb.annotations_rel(n)).read_bytes() for n in (1, 2)}
    # The broaden: round 1 kept under its .r1 names, a new round's report.
    report = json.loads((w / P / "reports" / "find-2.json").read_text(encoding="utf-8"))
    wj(w, f"{R}/find-2.r1.report.json", report)
    wj(w, f"{R}/slugs-2.r1.json", json.loads((w / R / "slugs-2.json").read_text(encoding="utf-8")))
    wj(w, f"{P}/reports/find-2.json", {**report, "gaps": ["Stage 4: none in round 2"]})
    for n in (1, 2):
        annotated(ctx, n)                     # Merge again: the same works
    assert (w / rm.WORKS_REL).read_bytes() == works
    assert all((w / rb.annotations_rel(n)).read_bytes() == anns[n] for n in (1, 2))
    assert st.bib_current(ctx, 1) and not st.bib_current(ctx, 2)
    assert st.step_bib(ctx, 2)["status"] == "ok"
    assert ctx.store.read_record("bib")["result"]["recorded"] == [2]
    assert "Stage 4: none in round 2" in block(w, 2)
    after = st.generation_digests(ctx, [1, 2])
    assert after["keys_digest"] == before["keys_digest"]
    assert after["bib_digest"] != before["bib_digest"]
    assert not st.links_current(ctx, 2)


# ------------------------------------------------------------ basis


def test_a_work_with_an_abstract_has_no_note_basis_to_change(workdir, monkeypatch):
    """A work with an abstract is not described, so its note has no basis to
    compare with the attested abstract."""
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
    assert ctx.store.read_record("bib-1")["result"]["basis_changed"] == []
    ledger = json.loads((workdir / J / "enrichment_ledger-literature-domain-1.json")
                        .read_text(encoding="utf-8"))
    assert ledger["entries"]["frankfurt1971freedom"]["abstract_sha256"] == abstract_hash(ABSTRACT)


def test_basis_changes_compares_a_described_non_web_work_only():
    kept = [{"key": "a", "basis_sha256": "x", "web": False, "abstract": "Text a."},
            {"key": "b", "basis_sha256": "x", "web": False, "abstract": "Text b."},
            {"key": "c", "basis_sha256": None, "web": False, "abstract": "Text c."},
            {"key": "d", "basis_sha256": "x", "web": True, "abstract": None}]
    ledger = {"a": {"abstract_sha256": abstract_hash("Text a.")},
              "b": {"abstract_sha256": abstract_hash("Another.")},
              "c": {"abstract_sha256": abstract_hash("Text c.")}}
    got = rb.basis_changes(kept, ledger, {"a": True, "b": True, "c": True, "d": True})
    assert got == [{"key": "b", "reason": "the attested abstract differs from the one the "
                                          "note was written from"}]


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


# =================================================== shared entries (PL-43 Part 2)

import bib_fields  # noqa: E402
import research_describe as rd  # noqa: E402
import research_merge as rm  # noqa: E402
from pybtex.database import parse_string  # noqa: E402

DESC = "The work argues that persons are those who have second-order volitions."
SMITH = {"author": "Smith, Anna", "title": "Moral Luck Revisited", "journal": "Mind",
         "year": "2005"}


def _loader(w):
    def load(rel):
        try:
            return json.loads((w / rel).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    return load


def index_entry(w, cid, work, **over):
    entry = {"version": rd.INDEX_VERSION, "id": cid, "abstained": False, "note": DESC,
             "web_span": [SPAN] if work.get("web") else [], "fill": {},
             "basis_sha256": work["capture_sha256"] if work.get("web")
             else work["abstract_sha256"],
             "batch": 1, "attempt": "a1", "manifest_sha256": "0" * 64}
    entry.update(over)
    if entry["abstained"]:
        entry["note"] = None
    wj(w, rd.index_rel(cid), entry)


def one_plan(w, ndom):
    names = ["Free will", "Moral luck"]
    wj(w, f"{P}/plan.json", {"domains": [{"n": i, "name": names[i - 1], "focus": "f",
                                          "key_questions": []} for i in range(1, ndom + 1)]})


def merge_and_annotate(w, records, decisions=None, *, describe=None, edit_works=None):
    """Verified files from `records` ({n: [record]}), Merge, v2 annotations
    (every record kept with per-domain texts unless `decisions` says
    otherwise: {n: {local: overrides | "drop"}}) and one index entry per
    needed id (`describe(work) -> overrides | None`; None writes none)."""
    decisions = decisions or {}
    ndom = max(records)
    one_plan(w, ndom)
    for n in range(1, ndom + 1):
        domain(w, n, records.get(n, []), [])
    rm.write_merge(w, ndom)
    if edit_works:
        works = json.loads((w / rm.WORKS_REL).read_text(encoding="utf-8"))
        edit_works(works)
        wj(w, rm.WORKS_REL, works)
    anns = {}
    for n in range(1, ndom + 1):
        sl = json.loads((w / rm.slice_rel(n)).read_text(encoding="utf-8"))
        works = []
        for rec in sl["records"]:
            d = (decisions.get(n) or {}).get(rec["key"], {})
            if d == "drop":
                works.append({"key": rec["key"], "decision": "drop", "reason": "off topic"})
                continue
            work = {"key": rec["key"], "decision": "keep", "reason": "relevant",
                    "relevance": f"Relevant to domain {n}.",
                    "position": f"Position in domain {n}.", "importance": "High",
                    "tags": ["free-will"],
                    "basis_sha256": rec["abstract_sha256"] or rec["capture_sha256"]}
            work.update(d)
            works.append(work)
        anns[n] = {"version": 2, "domain": n, "works": works, "overview": overview()}
        wj(w, rb.annotations_rel(n), anns[n])
    works = json.loads((w / rm.WORKS_REL).read_text(encoding="utf-8"))
    for cid, work in rd.needed(works, anns, load_capture=_loader(w)).items():
        over = describe(work) if describe else {}
        if over is not None:
            index_entry(w, cid, work, **over)
    return works


def build(w, n, **kw):
    """build_shared_bib, asserting its inputs are exactly what
    bib_inputs_shared lists (the step hashes one against the other)."""
    built = rb.build_shared_bib(w, n, **kw)
    assert built.inputs == rb.bib_inputs_shared(w, n)
    return built


def chunk(text, key):
    for c in split_entries(text):
        if c.lstrip().startswith("@") and not research_notes.is_comment_block(c) \
                and c.split("{", 1)[1].split(",", 1)[0].strip() == key:
            return c.strip()
    raise KeyError(key)


def work_key(works, title):
    return next(x["key"] for x in works["works"] if x["fields"].get("title") == title)


FRANK_TITLE = "Freedom of the Will and the Concept of a Person"


def _frank_both(w, **kw):
    return merge_and_annotate(w, {
        1: [api_record(w, 1, "frankfurt1971freedom")],
        2: [api_record(w, 2, "frankfurt1971freedom"),
            api_record(w, 2, "smith2005moral", fields=dict(SMITH), abstract=None)]}, **kw)


def test_shared_entry_text_identical_in_both_bibs(workdir):
    works = _web_both(workdir, FULL_META)
    [work] = works["works"]
    key = work["key"]
    local = bib_build.suffixed_key("web", URL)
    b1, b2 = build(workdir, 1), build(workdir, 2)
    assert b1.final_keys == {local: key}
    assert b2.final_keys[local] == key
    assert chunk(b1.text, key) == chunk(b2.text, key)
    fields = bib_fields.parse_entry_fields(chunk(b1.text, key))
    assert fields["note"].startswith(DESC + " Domain 1 (Free will): RELEVANCE: ")
    assert "Domain 2 (Moral luck): RELEVANCE: Relevant to domain 2." in fields["note"]


def test_importance_highest_tags_union(workdir):
    works = _frank_both(workdir, decisions={
        1: {"frankfurt1971freedom": {"importance": "Low", "tags": ["luck", "free-will"]}},
        2: {"frankfurt1971freedom": {"importance": "Medium", "tags": ["free-will", "agency"]}}})
    key = work_key(works, FRANK_TITLE)
    for n in (1, 2):
        fields = bib_fields.parse_entry_fields(chunk(build(workdir, n).text, key))
        assert fields["keywords"] == "luck, free-will, agency, Medium"


@pytest.mark.parametrize("first", ["keep", "drop"])
def test_two_members_of_one_domain_give_one_entry(workdir, first):
    other = dict(api_record(workdir, 1, "frankfurt1971freedomb"))
    decisions = {1: {"frankfurt1971freedom": {"importance": "Low", "tags": ["a"],
                                              "relevance": "First relevance."},
                     "frankfurt1971freedomb": {"importance": "High", "tags": ["b"],
                                               "relevance": "Second relevance."}}}
    if first == "drop":
        decisions[1]["frankfurt1971freedom"] = "drop"
    works = merge_and_annotate(workdir, {
        1: [api_record(workdir, 1, "frankfurt1971freedom"), other]}, decisions)
    [work] = works["works"]
    assert len(work["members"]) == 2
    built = build(workdir, 1)
    rep = "frankfurt1971freedom" if first == "keep" else "frankfurt1971freedomb"
    assert built.final_keys == {rep: work["key"]}
    other_local = ({"frankfurt1971freedom", "frankfurt1971freedomb"} - {rep}).pop()
    assert built.aliases == {other_local: work["key"]}
    assert built.drops == []          # a member of a kept work is no drop
    fields = bib_fields.parse_entry_fields(chunk(built.text, work["key"]))
    if first == "keep":
        assert "RELEVANCE: First relevance." in fields["note"]
        assert fields["keywords"] == "a, b, High"
    else:
        assert "RELEVANCE: Second relevance." in fields["note"]
        assert fields["keywords"] == "b, High"
    assert [k["key"] for k in built.kept] == [work["key"]]


def test_single_domain_note_layout(workdir):
    local = bib_build.suffixed_key("web", URL)
    works = _web_both(workdir, FULL_META, decisions={2: {local: "drop"}})
    [work] = works["works"]
    key = work["key"]
    want = (f"CORE ARGUMENT: {DESC}\nRELEVANCE: Relevant to domain 1.\n"
            "POSITION: Position in domain 1.")
    assert rb.note_text(DESC, [(1, "Free will", {"relevance": "Relevant to domain 1.",
                                                 "position": "Position in domain 1."})]) == want
    b1, b2 = build(workdir, 1), build(workdir, 2)
    note = bib_fields.parse_entry_fields(chunk(b1.text, key))["note"]
    assert note == want.replace("\n", " ")
    assert key not in b2.final_keys.values()
    assert {"key": local, "stage": "annotate", "reason": "off topic"}.items() \
        <= b2.drops[0].items()


def test_shared_note_layout(workdir):
    parts = [(2, "Moral luck", {"relevance": "r2", "position": "p2"}),
             (1, "Free will", {"relevance": "r1", "position": "p1"})]
    assert rb.note_text("W.", parts) == (
        "W.\n\nDomain 1 (Free will):\nRELEVANCE: r1\nPOSITION: p1"
        "\n\nDomain 2 (Moral luck):\nRELEVANCE: r2\nPOSITION: p2")
    works = _web_both(workdir, FULL_META)
    key = works["works"][0]["key"]
    note = bib_fields.parse_entry_fields(chunk(build(workdir, 2).text, key))["note"]
    assert note == (f"{DESC} Domain 1 (Free will): RELEVANCE: Relevant to domain 1. "
                    "POSITION: Position in domain 1. Domain 2 (Moral luck): RELEVANCE: "
                    "Relevant to domain 2. POSITION: Position in domain 2.")


def test_fixed_work_parts_without_text_or_argument(workdir):
    web = web_record(workdir, 2)
    works = merge_and_annotate(workdir, {
        1: [api_record(workdir, 1, "frankfurt1971freedom")],
        2: [api_record(workdir, 2, "frankfurt1971freedom"),
            api_record(workdir, 2, "smith2005moral", fields=dict(SMITH), abstract=None),
            web]}, describe=lambda work: {"abstained": True})
    built = build(workdir, 2)
    frank = bib_fields.parse_entry_fields(chunk(built.text, work_key(works, FRANK_TITLE)))
    smith = bib_fields.parse_entry_fields(chunk(built.text, "smith2005moral"))
    page = bib_fields.parse_entry_fields(chunk(built.text, work_key(works, FULL_META["title"])))
    assert page["note"] == f"CORE ARGUMENT: {rd.NO_ARGUMENT_WORK_PART} RELEVANCE: " \
                           "Relevant to domain 2. POSITION: Position in domain 2."
    assert smith["note"] == f"CORE ARGUMENT: {rd.NO_TEXT_WORK_PART} RELEVANCE: " \
                            "Relevant to domain 2. POSITION: Position in domain 2."
    # a work with an abstract is not described: it builds with no description
    assert frank["note"].startswith(rd.NO_TEXT_WORK_PART + " Domain 1")
    kept = {k["key"]: k for k in built.kept}
    assert kept["smith2005moral"]["basis_sha256"] is None
    assert kept[work_key(works, FRANK_TITLE)]["basis_sha256"] is None
    assert kept[work_key(works, FULL_META["title"])]["basis_sha256"] == web["capture_sha256"]


def test_a_missing_description_fails_closed(workdir):
    works = _web_both(workdir, FULL_META, describe=lambda work: None)
    with pytest.raises(rb.BibStepError, match=works["works"][0]["key"]):
        rb.build_shared_bib(workdir, 1)


def test_a_work_with_an_abstract_builds_without_a_description(workdir):
    works = _frank_both(workdir)
    assert not (workdir / rd.DESCRIBE_DIR).exists()
    built = build(workdir, 1)
    assert built.final_keys == {"frankfurt1971freedom": work_key(works, FRANK_TITLE)}
    assert built.kept[0]["basis_sha256"] is None


FULL_META = {"title": "Luck and the Problem of Moral Responsibility", "authors": ["Jane Doe"],
             "date": "2021-03-03"}


def _web_both(w, meta, *, describe=None, text=PAGE, **kw):
    """One web work held by both domains: Merge's page pass joins the two
    same-URL records when they carry a title (PL-91); a title-less page
    stays two works, joined here by hand."""
    recs = {n: [web_record(w, n, meta=meta, text=text)] for n in (1, 2)}

    def join(works):
        if len(works["works"]) == 1:
            return
        a, b = works["works"]
        a["members"] = sorted(a["members"] + b["members"],
                              key=lambda m: (m["domain"], m["local"]))
        works["works"] = [a]
    return merge_and_annotate(w, recs, describe=describe, edit_works=join, **kw)


@pytest.mark.parametrize("fill", [
    {"authors": ["John Roe"]},                                  # misleading
    {"authors": ["Jane Moral"]},                                # assembled from fragments
    {"authors": ["Jane Do\\'e"]},                               # a LaTeX escape
    {"authors": ["Ｊane Ｄoe"]},                        # compatibility forms
    {"authors": ["Jane \n  Doe"]},                              # whitespace
], ids=["misleading", "fragments", "latex", "nfkc", "whitespace"])
def test_fills_delegate_to_web_entry(workdir, fill):
    meta = {"title": "Luck and the Problem of Moral Responsibility", "authors": [],
            "date": "2021-03-03"}
    works = _web_both(workdir, meta, describe=lambda work: {"fill": fill})
    [work] = works["works"]
    capture = json.loads((workdir / work["web"]["capture_path"]).read_text(encoding="utf-8"))
    want, why = rb._web_entry({"web": work["web"]}, {"fill": fill}, capture)
    # Pinned: the misleading, fragment and LaTeX fills drop; NFKC and
    # whitespace forms fold onto the page's text and are accepted.
    accepted = fill["authors"][0] in ("\uff2aane \uff24oe", "Jane \n  Doe")
    assert (want is not None) == accepted
    if not accepted:
        assert why == {"reason": "fill not in capture", "field": "authors",
                       "fill": fill["authors"][0]}
    b1, b2 = build(workdir, 1), build(workdir, 2)
    strip = [{k: v for k, v in d.items() if k not in ("key", "pointers")}
             for d in (b1.drops + b2.drops)]
    if want is None:
        assert strip == [{"stage": "bib", **why}] * 2
        assert b1.final_keys == b2.final_keys == {}
    else:
        assert strip == [] and b1.final_keys == b2.final_keys != {}
        assert chunk(b1.text, work["key"]) == chunk(b2.text, work["key"])
        fields = bib_fields.parse_entry_fields(chunk(b1.text, work["key"]))
        assert fields["author"] == want["author"]


def test_web_without_verbatim_text_kept_with_no_fill_span_or_claim(workdir):
    rec = web_record(workdir, 1)
    cap_rel = f"{R}/captures-1/cap1.json"
    cap = json.loads((workdir / cap_rel).read_text(encoding="utf-8"))
    cap.update(provenance="agent", fetched_with="WebFetch")
    wj(workdir, cap_rel, cap)
    rec["capture_sha256"] = ps.sha256_file(workdir / cap_rel)
    works = merge_and_annotate(workdir, {1: [rec]})
    [work] = works["works"]
    assert work["content_id"] is None
    assert not (workdir / rd.DESCRIBE_DIR).exists()
    built = build(workdir, 1)
    fields = bib_fields.parse_entry_fields(chunk(built.text, work["key"]))
    assert "web_span" not in fields
    assert fields["note"].startswith(f"CORE ARGUMENT: {rd.NO_TEXT_WORK_PART} RELEVANCE:")
    assert fields["title"] == "Luck and the Problem of Moral Responsibility"
    assert built.kept[0]["basis_sha256"] is None and built.kept[0]["web"] is True


EVIL = "a {b} title = {x} @article{evil, title = {y}} @comment{z} done"


def test_round_trip_cannot_inject_a_field_or_entry(workdir):
    a = web_record(workdir, 1)
    one_plan(workdir, 1)
    domain(workdir, 1, [a], [])
    rm.write_merge(workdir, 1)
    sl = json.loads((workdir / rm.slice_rel(1)).read_text(encoding="utf-8"))
    base = {"key": a["key"], "decision": "keep", "reason": "r",
            "relevance": "ok", "position": "ok", "importance": "High", "tags": ["t"],
            "basis_sha256": a["capture_sha256"]}
    ann = {"version": 2, "domain": 1, "works": [base], "overview": overview()}
    assert rb.validate_domain_annotations(ann, sl) == []
    refused = [("relevance", "a } b"), ("position", "{"), ("tags", ["x}"]),
               ("tags", ["a,b"]), ("relevance", "CORE ARGUMENT: x"),
               ("position", "fine\nRELEVANCE: x"), ("relevance", "x\r  POSITION: y"),
               ("relevance", "x\n DOMAIN OVERVIEW (A): y")]
    for name, value in refused:
        bad = {**ann, "works": [{**base, name: value}]}
        assert rb.validate_domain_annotations(bad, sl), (name, value)
    for ok in ("SEP entries are thin here.", "As NASA puts it: fine.", "x\n" + EVIL):
        good = {**ann, "works": [{**base, "relevance": ok}]}
        assert rb.validate_domain_annotations(good, sl) == [], ok
    evil = {**base, "relevance": "r\n" + EVIL, "position": EVIL + "\np",
            "tags": ["t {title = {x}} @article{e}", "@comment{c}"]}
    wj(workdir, rb.annotations_rel(1), {**ann, "works": [evil]})
    works = json.loads((workdir / rm.WORKS_REL).read_text(encoding="utf-8"))
    [work] = works["works"]
    index_entry(workdir, work["content_id"], work, note=EVIL + "\n" + EVIL)
    text = build(workdir, 1).text
    chunks = [c for c in split_entries(text) if c.strip()]
    assert len(chunks) == 2 and research_notes.is_research_block(chunks[0])
    research_notes.parse_block(chunks[0])
    fields = bib_fields.parse_entry_fields(chunks[1])
    assert {"author", "title", "year", "url", "note", "keywords"} <= set(fields)
    assert not {"evil", "comment"} & set(fields)
    assert fields["title"] == FULL_META["title"]
    assert EVIL in fields["note"]
    assert list(parse_string(text, "bibtex").entries) == [work["key"]]


def test_cleaner_finds_verify_files_under_the_final_key_when_the_pick_is_another_domains(
        workdir, monkeypatch):
    cr_rec = {"doi": "10.2307/2024717", "title": FRANK_TITLE,
              "authors": [{"family": "Frankfurt", "given": "Harry G."}], "year": 1971,
              "container_title": "The Journal of Philosophy", "volume": "68",
              "issue": "1", "page": "5-20"}
    s2_rec = {"paperId": "P1", "title": FRANK_TITLE, "year": 1971, "doi": "10.2307/2024717",
              "authors": [{"name": "Harry G. Frankfurt"}], "venue": None, "journal": None}
    a1 = api_record(workdir, 1, "frankfurt1971freedom", raws=("crossref",),
                    raw_results=[cr_rec])
    a2 = api_record(workdir, 2, "frankfurt1971freedom", raws=("s2",), raw_results=[s2_rec])
    for rel in a2["raw"].values():
        raw = json.loads((workdir / rel).read_text(encoding="utf-8"))
        wj(workdir, rel, {**raw, "source": "semantic_scholar"})
    # A broad search dump that finds the work by DOI with no venue: without
    # the pick's verify record the cleaner would strip the journal.
    wj(workdir, f"{J}/dump_main.json", {"status": "success", "source": "semantic_scholar",
                                        "query": "q", "results": [s2_rec], "count": 1,
                                        "errors": []})
    works = merge_and_annotate(workdir, {1: [a1], 2: [a2]})
    [work] = works["works"]
    assert work["pick"] == {"domain": 1, "local": "frankfurt1971freedom"}
    built = build(workdir, 2)
    key = work["key"]
    assert built.raw == {f"{J}/verify_2_{key}.json":
                         workdir / R / "raw-1" / "frankfurt1971freedom-crossref.json"}
    ctx = ctx_for(workdir, Runner(monkeypatch, real_clean=True))
    generation = ps.sha256_file(workdir / rm.WORKS_REL)
    enrich, clean, errs = st._bib_pass(ctx, 2, built, set(), [], generation, [])
    assert errs == []
    assert clean["summary"]["total_fields_removed"] == 0, clean
    [e] = bib_entries(workdir, 2)
    assert e["key"] == key and e["fields"]["journal"] == "The Journal of Philosophy"
    assert e["fields"]["pages"] == "5--20"


# ------------------------------------------------------------- captures


def test_capture_writers_of_one_generation_must_agree(workdir):
    a, b = workdir / R / "captures-1" / "a.json", workdir / R / "captures-2" / "b.json"
    wj(workdir, f"{R}/captures-1/a.json", {"text": "A"})
    wj(workdir, f"{R}/captures-2/b.json", {"text": "B"})
    rel = rb.capture_out_rel("doe2021luck0a1b2c")
    rec_g1 = {"inputs": {rm.WORKS_REL: "g1"}, "outputs": {rel: ps.sha256_file(a)}}
    rb.publish_capture(workdir, "doe2021luck0a1b2c", a, "g1", [rec_g1, None])
    assert (workdir / rel).read_bytes() == a.read_bytes()
    rb.publish_capture(workdir, "doe2021luck0a1b2c", a, "g1", [rec_g1])   # same bytes
    with pytest.raises(rb.BibStepError, match="other bytes"):
        rb.publish_capture(workdir, "doe2021luck0a1b2c", b, "g1", [rec_g1])
    assert (workdir / rel).read_bytes() == a.read_bytes()
    rb.publish_capture(workdir, "doe2021luck0a1b2c", b, "g2", [rec_g1])   # older generation
    assert (workdir / rel).read_bytes() == b.read_bytes()
    with pytest.raises(rb.BibStepError, match="web_captures"):
        rb.publish_capture(workdir, "other", workdir / rel, "g2", [])


def test_stale_captures_lists_what_no_current_record_lists(workdir):
    for k in ("a", "b", "c"):
        wj(workdir, rb.capture_out_rel(k), {"k": k})
    recs = [{"outputs": {rb.capture_out_rel("a"): "x"}},
            {"outputs": {rb.capture_out_rel("c"): "y", "literature-domain-1.bib": "z"}}]
    assert rb.stale_captures(workdir, recs) == [rb.capture_out_rel("b")]
    assert (workdir / rb.capture_out_rel("b")).is_file()


# ------------------------------------------------------- forged labels


@pytest.mark.parametrize("text", [
    "Fine. RELEVANCE: forged. POSITION: forged.",
    "Domain 2 (Moral luck): RELEVANCE: forged",
    "It matters. Domain 12 (X) too.",
    "See the CORE ARGUMENT: here.",
])
def test_forged_labels_anywhere_are_refused(workdir, text):
    assert rb.forged_label_errors(text)
    a = api_record(workdir, 1, "frankfurt1971freedom")
    one_plan(workdir, 1)
    domain(workdir, 1, [a], [])
    rm.write_merge(workdir, 1)
    sl = json.loads((workdir / rm.slice_rel(1)).read_text(encoding="utf-8"))
    base = {"key": "frankfurt1971freedom", "decision": "keep", "reason": "r",
            "relevance": "ok", "position": "ok", "importance": "High", "tags": ["t"],
            "basis_sha256": sha(ABSTRACT)}
    for name in ("relevance", "position"):
        ann = {"version": 2, "domain": 1, "works": [{**base, name: text}],
               "overview": overview()}
        assert any("code writes as a label" in e
                   for e in rb.validate_domain_annotations(ann, sl)), name


@pytest.mark.parametrize("text", [
    "It discusses the relevance of position-taking in the domain of ethics.",
    "Relevance: low. Position: the domain (narrowly) of ethics.",
    "Domain experts (and others) disagree; DOMAIN 2 is not a header.",
])
def test_ordinary_prose_is_no_forged_label(text):
    assert rb.forged_label_errors(text) == []


def test_build_refuses_an_indexed_note_that_forges_a_label(workdir):
    works = _web_both(workdir, FULL_META, describe=lambda work: {
        "note": "It argues X. RELEVANCE: forged."})
    with pytest.raises(rb.BibStepError, match=works["works"][0]["key"]):
        rb.build_shared_bib(workdir, 1)
