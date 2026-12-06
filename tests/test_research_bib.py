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
    """A kept work in the test-only one-file shape: `note` is the describer's
    text for a web work (with `web_span`, `fill`); the rest is the v3
    annotation."""
    basis = rec.get("abstract_sha256") or rec.get("capture_sha256")
    work = {"key": rec["key"], "decision": "keep", "reason": "relevant",
            "note": "x.", "importance": "High",
            "tags": ["free-will"], "basis_sha256": basis}
    if rec.get("web"):
        work["web_span"] = [SPAN]
    work.update(over)
    return work


def drop(rec, reason="off topic"):
    return {"key": rec["key"], "decision": "drop", "reason": reason}


def domain(w, n, records, works, *, ov=None, report=None, slugs=None, positions=None):
    """Domain n's verified file, Find's report and slug file, and its
    decisions in the one-file shape of `keep` (`v1-annotations-<n>.json`, a
    test-only file): `annotated` turns them into Merge's slices, v3
    annotations and Describe's index entries."""
    wj(w, f"{R}/verified-{n}.json", {"version": 1, "domain": n, "records": records,
                                      "drops": []})
    wj(w, f"{R}/v1-annotations-{n}.json", {"version": 1, "domain": n, "works": works,
                                            "positions": positions or [],
                                            "overview": ov or overview()})
    wj(w, f"{P}/reports/find-{n}.json", report or {
        "candidates_path": "x", "sources": 1, "source_issues": [], "gaps": [],
        "listed_per_search": {}, "search_date": "2026-11-30",
        "search_sources": ["Semantic Scholar", "OpenAlex"]})
    wj(w, f"{R}/slugs-{n}.json", slugs or {"sep_entries": ["freewill"], "iep_entries": []})


def annotated(ctx, n):
    """Merge every domain with a verified file, write v3 annotations from
    each domain's one-file decisions (`domain`), one Describe index entry per
    work that needs one (the note, the span and the fill of the first keeping
    member) and domain n's annotate record (v3)."""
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
            parts[(m, x["key"])] = {"note": x.get("note") or "x.",
                                    "web_span": x.get("web_span") or [],
                                    "fill": x.get("fill") or {}}
            works.append({k: v for k, v in x.items() if k not in ("note", "web_span", "fill")})
        anns[m] = {**v1, "version": 3, "works": works}
        wj(w, rb.annotations_rel(m), anns[m])
    merged = json.loads((w / rm.WORKS_REL).read_text(encoding="utf-8"))
    for cid, work in rd.needed(merged, anns, load_capture=_loader(w)).items():
        part = next((parts[(mb["domain"], mb["local"])] for mb in work["members"]
                     if (mb["domain"], mb["local"]) in parts), None)
        if part is not None:
            index_entry(w, cid, work, **part)
    rels = [rm.slice_rel(n), rb.annotations_rel(n)]
    ctx.store.write_record(f"annotate-{n}", inputs=ps.manifest(w, rels), outputs={},
                           result={"step_status": "ok",
                                   "annotations_version": rb.ANNOTATIONS_VERSION})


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


def _v3(rec, **over):
    work = {"key": rec["key"], "decision": "keep", "reason": "relevant",
            "importance": "High", "tags": ["free-will"],
            "basis_sha256": rec.get("abstract_sha256") or rec.get("capture_sha256")}
    work.update(over)
    return work


SMITH_FIELDS = {"author": "Smith, Jane", "title": "Other Things", "journal": "Mind",
                "year": "2001"}


def _pair(w):
    """A slice of three works (Frankfurt, a web page, Smith), all kept, one
    position group and a comment naming another work by token."""
    a = api_record(w, 1, "frankfurt1971freedom")
    web = web_record(w, 1)
    b = api_record(w, 1, "smith2001other", fields=dict(SMITH_FIELDS))
    slice_ = {"version": 1, "domain": 1, "records": [a, web, b]}
    ann = {"version": 3, "domain": 1,
           "works": [_v3(a, comment="Smith [smith2001other] replies to it."),
                     _v3(web, importance="Medium", tags=[]), _v3(b, importance="Low")],
           "positions": [{"name": "Compatibilism", "summary": "Freedom fits determinism.",
                          "works": ["frankfurt1971freedom", "smith2001other"],
                          "relation": "Opposed by the page [" + web["key"] + "]."}],
           "overview": overview()}
    return a, web, slice_, ann


def test_valid_annotations_have_no_errors(workdir):
    _, _, slice_, ann = _pair(workdir)
    assert rb.validate_domain_annotations(ann, slice_) == []
    ann["positions"] = []                    # no group at all is fine
    ann["works"][0].pop("comment")
    assert rb.validate_domain_annotations(ann, slice_) == []


def _pos(a):
    return a["positions"][0]


@pytest.mark.parametrize("mutate, needle", [
    (lambda a: a["works"].pop(0), "missing"),
    (lambda a: a["works"].append(dict(a["works"][0])), "listed twice"),
    (lambda a: a["works"][0].update(decision="maybe"), "decision"),
    (lambda a: a["works"][0].update(reason="  "), "reason is empty"),
    (lambda a: a["works"][0].update(stance="x"), "unknown keys"),
    (lambda a: a["works"][0].update(note="CORE ARGUMENT: x."), "unknown keys"),
    (lambda a: a["works"][0].update(relevance="It bears on it."), "unknown keys"),
    (lambda a: a["works"][0].update(position="A view."), "unknown keys"),
    (lambda a: a["works"][1].update(web_span=["a run"]), "unknown keys"),
    (lambda a: a["works"][1].update(fill={"title": "X"}), "unknown keys"),
    (lambda a: a.update(extra=1), "unknown top-level keys"),
    (lambda a: a.update(version=2), "version is not 3"),
    (lambda a: a.update(domain=2), "domain is not 1"),
    (lambda a: a["works"][0].update(key="nobody2000x"), "not a record key"),
    (lambda a: a["works"][0].update(tags=["EVIDENCE-WEB"]), "pipeline marker"),
    (lambda a: a["works"][0].update(tags=["INCOMPLETE"]), "pipeline marker"),
    (lambda a: a["works"][0].update(tags=["a,b"]), "comma"),
    (lambda a: a["works"][0].update(tags=["High"]), "importance"),
    (lambda a: a["works"][0].update(tags=["x", "low"]), "importance"),
    (lambda a: a["works"][0].update(tags=["Medium"]), "importance"),
    (lambda a: a["works"][0].update(importance="Top"), "importance"),
    (lambda a: a["works"][0].update(comment=3), "comment is not a non-empty string"),
    (lambda a: a["works"][0].update(comment="x" * 301), "longer than 300"),
    (lambda a: a["works"][0].update(comment="It fits. COMMENT: forged."), "label"),
    (lambda a: a["works"][0].update(comment="It fits.\nNOTE: forged."), "one line"),
    (lambda a: a["works"][0].update(comment="One.\nTwo."), "one line"),
    (lambda a: a["works"][0].update(comment=["x"]), "comment is not a non-empty string"),
    (lambda a: a["works"][0].update(comment="unbalanced {brace"), "unbalanced braces"),
    (lambda a: a.pop("positions"), "positions is not a list"),
    (lambda a: a.update(positions={"name": "x"}), "positions is not a list"),
    (lambda a: a["positions"].append("Compatibilism"), "not an object"),
    (lambda a: _pos(a).pop("summary"), "keys"),
    (lambda a: _pos(a).update(members=[]), "keys"),
    (lambda a: _pos(a).update(name=""), "name"),
    (lambda a: _pos(a).update(name=["x"]), "name"),
    (lambda a: _pos(a).update(name="Two\nlines"), "one line"),
    (lambda a: _pos(a).update(summary="x @ y"), "`@`"),
    (lambda a: _pos(a).update(name="Views of [frankfurt1971freedom]"), "square bracket"),
    (lambda a: _pos(a).update(name="a ] b"), "square bracket"),
    (lambda a: _pos(a).update(summary="As in [frankfurt1971freedom]."), "square bracket"),
    (lambda a: _pos(a).update(summary="Quoted [sic]."), "square bracket"),
    (lambda a: _pos(a).update(relation="x @ y"), "`@`"),
    (lambda a: _pos(a).update(relation=3), "relation"),
    (lambda a: _pos(a).update(summary=None), "summary"),
    (lambda a: _pos(a).update(summary="CORE ARGUMENT: x"), "label"),
    (lambda a: _pos(a).update(summary="unbalanced {brace"), "unbalanced braces"),
    (lambda a: _pos(a).update(relation="Line.\nRELEVANCE: x"), "relation"),
    (lambda a: _pos(a).update(name="Other"), "catch-all"),
    (lambda a: _pos(a).update(name=" miscellaneous "), "catch-all"),
    (lambda a: _pos(a).update(name="VARIOUS"), "catch-all"),
    (lambda a: _pos(a).update(name="General"), "catch-all"),
    (lambda a: a["positions"].append({"name": "compatibilism", "summary": "s",
                                      "works": [a["works"][1]["key"]]}), "twice"),
    (lambda a: _pos(a).update(works="frankfurt1971freedom"), "works is not a list"),
    (lambda a: _pos(a).update(works=[3]), "works is not a list"),
    (lambda a: a["overview"].update(KEY_POSITIONS="- A: b."), "overview must hold"),
    (lambda a: a["overview"].pop("NOTABLE_GAPS"), "overview must hold"),
    (lambda a: a["overview"].update(NOTABLE_GAPS=3), "overview must hold"),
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


@pytest.mark.parametrize("mutate", [
    lambda a: a["works"][0].update(comment=None),
    lambda a: a["works"][0].update(comment="  "),
    lambda a: a["works"][0].update(comment="Replies to [nobody2000x]."),
    lambda a: a["works"][0].update(comment="Replies to [frankfurt1971freedom]."),
    lambda a: a["works"][0].update(comment="As quoted [sic] in [1] and [a, b]."),
    lambda a: _pos(a).update(relation=None),
    lambda a: _pos(a).update(relation=""),
    lambda a: _pos(a).update(relation="Against [nobody2000x] [sic]."),
    lambda a: _pos(a).update(works=[]),
    lambda a: _pos(a)["works"].append("frankfurt1971freedom"),
    lambda a: _pos(a)["works"].append("nobody2000x"),
    lambda a: a["works"].__setitem__(2, {"key": "smith2001other", "decision": "drop",
                                         "reason": "off"}),
    lambda a: a["positions"].append({"name": "Libertarianism", "summary": "s",
                                     "works": ["frankfurt1971freedom"]}),
    lambda a: _pos(a).update(name="AI: the agency view"),
    lambda a: _pos(a).update(summary="NOTE: a leading caps word reads mid-line."),
    lambda a: a["works"][0].update(comment="AI: fits the second question."),
], ids=lambda f: "")
def test_content_slips_are_no_validation_error(workdir, mutate):
    """What a comment or relation names and which works a group holds are
    content: the build leaves a slip out with a record, never fails the file."""
    _, _, slice_, ann = _pair(workdir)
    mutate(ann)
    assert rb.validate_domain_annotations(ann, slice_) == []


_GARBAGE = [None, 3, [], {}, [[1]], {"a": [None]}]


@pytest.mark.parametrize("where", ["top", "works", "work", "comment", "tags", "positions",
                                   "position", "name", "members", "relation", "overview"])
@pytest.mark.parametrize("value", _GARBAGE, ids=repr)
def test_malformed_shapes_give_errors_never_raise(workdir, where, value):
    _, _, slice_, ann = _pair(workdir)
    if where == "top":
        ann = value
    elif where == "works":
        ann["works"] = value
    elif where == "work":
        ann["works"][0] = value
    elif where in ("comment", "tags"):
        ann["works"][0][where] = value
    elif where == "positions":
        ann["positions"] = value
    elif where == "position":
        ann["positions"][0] = value
    elif where == "members":
        _pos(ann)["works"] = value
    elif where in ("name", "relation"):
        _pos(ann)[where] = value
    else:
        ann["overview"] = value
    errs = rb.validate_domain_annotations(ann, slice_)
    assert isinstance(errs, list) and all(isinstance(e, str) for e in errs)
    valid = {("tags", "[]"), ("positions", "[]"), ("members", "[]"), ("comment", "None"),
             ("relation", "None")}
    assert errs or (where, repr(value)) in valid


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
    assert rec["result"]["text_drops"] == [] and rec["result"]["flag_raised"] == []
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
    assert [lb for lb, _ in notes.sections] == list(rb.OVERVIEW_LABELS)    # no groups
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
        real = ps.Store.write_record

        def killed(self, unit, **kw):
            if unit == "bib-1":
                raise OSError("killed")
            return real(self, unit, **kw)
        monkeypatch.setattr(ps.Store, "write_record", killed)
    res = st.step_bib(ctx, 1)
    assert res["status"] == "crashed" and "domain 1" in res["blocking"][0]
    assert ctx.store.read_record("bib-1") is None
    assert ctx.store.read_record("bib")["result"]["step_status"] == "crashed"
    if where == "after-write":
        monkeypatch.setattr(st, "bib_check", real)
    elif where == "after-validation":
        monkeypatch.setattr(ps.Store, "write_record", real)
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


def merge_and_annotate(w, records, decisions=None, *, describe=None, edit_works=None,
                       positions=None):
    """Verified files from `records` ({n: [record]}), Merge, v3 annotations
    (every record kept, High, no comment, unless `decisions` says otherwise:
    {n: {local: overrides | "drop"}}; `positions`: {n: [group]}) and one
    index entry per needed id (`describe(work) -> overrides | None`; None
    writes none)."""
    decisions = decisions or {}
    positions = positions or {}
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
                    "importance": "High", "tags": ["free-will"]}
            work.update(d)
            works.append(work)
        anns[n] = {"version": 3, "domain": n, "works": works,
                   "positions": positions.get(n, []), "overview": overview()}
        wj(w, rb.annotations_rel(n), anns[n])
    works = json.loads((w / rm.WORKS_REL).read_text(encoding="utf-8"))
    for cid, work in rd.needed(works, anns, load_capture=_loader(w)).items():
        over = describe(work) if describe else {}
        if over is not None:
            index_entry(w, cid, work, **over)
    return works


def group(name, *keys, summary="One line.", relation=None):
    g = {"name": name, "summary": summary, "works": list(keys)}
    if relation is not None:
        g["relation"] = relation
    return g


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
    local = bib_build.suffixed_key("web", URL)
    works = _web_both(workdir, FULL_META, positions={1: [group("Luck views", local)]})
    [work] = works["works"]
    key = work["key"]
    b1, b2 = build(workdir, 1), build(workdir, 2)
    assert b1.final_keys == {local: key}
    assert b2.final_keys[local] == key
    assert chunk(b1.text, key) == chunk(b2.text, key)
    fields = bib_fields.parse_entry_fields(chunk(b1.text, key))
    # domain 2 keeps the work but says nothing about it: no block of its own
    assert fields["note"] == f"CORE ARGUMENT: {DESC} Domain 1 (Free will): POSITION: Luck views"


def test_importance_highest_tags_union(workdir):
    works = _frank_both(workdir, decisions={
        1: {"frankfurt1971freedom": {"importance": "Low", "tags": ["luck", "free-will"]}},
        2: {"frankfurt1971freedom": {"importance": "Medium", "tags": ["free-will", "agency"]}}})
    key = work_key(works, FRANK_TITLE)
    for n in (1, 2):
        built = build(workdir, n)
        fields = bib_fields.parse_entry_fields(chunk(built.text, key))
        assert fields["keywords"] == "luck, free-will, agency, Medium"
        assert next(k for k in built.kept if k["key"] == key)["flag_raised"] is False


@pytest.mark.parametrize("given, flagged, want, raised", [
    ("Low", True, "High", True), ("Medium", True, "High", True),
    ("High", True, "High", False), ("Low", False, "Low", False)])
def test_a_highly_cited_work_is_raised_to_high(workdir, given, flagged, want, raised):
    def flag(works):
        for x in works["works"]:
            x["highly_cited"] = flagged
    works = _frank_both(workdir, edit_works=flag, decisions={
        1: {"frankfurt1971freedom": {"importance": given}},
        2: {"frankfurt1971freedom": {"importance": given}}})
    key = work_key(works, FRANK_TITLE)
    built = build(workdir, 1)
    fields = bib_fields.parse_entry_fields(chunk(built.text, key))
    assert fields["keywords"].endswith(", " + want)
    [kept] = built.kept
    assert kept["importance"] == want and kept["flag_raised"] is raised
    assert f"{want}: 1" in block_text(built)          # PAPERS_FOUND counts the raised level


@pytest.mark.parametrize("first", ["keep", "drop"])
def test_two_members_of_one_domain_give_one_entry(workdir, first):
    other = dict(api_record(workdir, 1, "frankfurt1971freedomb"))
    decisions = {1: {"frankfurt1971freedom": {"importance": "Low", "tags": ["a"],
                                              "comment": "First comment."},
                     "frankfurt1971freedomb": {"importance": "High", "tags": ["b"],
                                               "comment": "Second comment."}}}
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
        assert fields["note"] == "COMMENT: First comment."
        assert fields["keywords"] == "a, b, High"
    else:
        assert fields["note"] == "COMMENT: Second comment."
        assert fields["keywords"] == "b, High"
    assert [k["key"] for k in built.kept] == [work["key"]]


@pytest.mark.parametrize("wp, parts, want", [
    ("D.", [(1, "Free will", "Pos", "Com.")], "CORE ARGUMENT: D.\nPOSITION: Pos\nCOMMENT: Com."),
    (None, [(1, "Free will", "Pos", None)], "POSITION: Pos"),
    (None, [(1, "Free will", None, "Com.")], "COMMENT: Com."),
    (None, [(1, "Free will", None, None)], ""),
    ("D.", [(1, "Free will", None, None)], "CORE ARGUMENT: D."),
    (None, [(2, "Moral luck", None, None), (1, "Free will", "Pos", "Com.")],
     "Domain 1 (Free will):\nPOSITION: Pos\nCOMMENT: Com."),
    ("D.", [(2, "Moral luck", None, "C2."), (1, "Free will", "P1", None)],
     "CORE ARGUMENT: D.\n\nDomain 1 (Free will):\nPOSITION: P1\n\n"
     "Domain 2 (Moral luck):\nCOMMENT: C2."),
    (None, [(2, "Moral luck", None, None), (1, "Free will", None, None)], ""),
], ids=["web-one", "position-only", "comment-only", "nothing", "web-silent",
        "shared-one-silent", "shared-web", "shared-nothing"])
def test_note_layouts(wp, parts, want):
    assert rb.note_text(wp, parts) == want


def test_a_work_with_nothing_to_say_has_no_note_field(workdir):
    works = _frank_both(workdir, positions={2: [group("Luck views", "smith2005moral")]})
    built = build(workdir, 2)
    frank = bib_fields.parse_entry_fields(chunk(built.text, work_key(works, FRANK_TITLE)))
    smith = bib_fields.parse_entry_fields(chunk(built.text, "smith2005moral"))
    assert "note" not in frank
    assert smith["note"] == "POSITION: Luck views"


def test_an_abstained_web_work_keeps_its_fixed_part_and_others_get_none(workdir):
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
    assert page["note"] == f"CORE ARGUMENT: {rd.NO_ARGUMENT_WORK_PART}"
    assert "note" not in smith and "note" not in frank
    assert not hasattr(rd, "NO_TEXT_WORK_PART")


def test_a_missing_description_fails_closed(workdir):
    works = _web_both(workdir, FULL_META, describe=lambda work: None)
    with pytest.raises(rb.BibStepError, match=works["works"][0]["key"]):
        rb.build_shared_bib(workdir, 1)


def test_a_work_with_an_abstract_builds_without_a_description(workdir):
    works = _frank_both(workdir)
    assert not (workdir / rd.DESCRIBE_DIR).exists()
    built = build(workdir, 1)
    assert built.final_keys == {"frankfurt1971freedom": work_key(works, FRANK_TITLE)}
    assert "note" not in bib_fields.parse_entry_fields(chunk(built.text,
                                                             work_key(works, FRANK_TITLE)))


# ------------------------------------------------- comments and positions

JONES = {"author": "Jones, Bob", "title": "Luck and Agency", "journal": "Ratio", "year": "2010"}
JONES_ABS = ("Jones replies to Frankfurt's account of the will, arguing that luck in "
             "outcomes leaves agency intact because agency is a matter of control.")
LEWIS = {"author": "Lewis, Ann", "title": "Agents Without Luck", "journal": "Mind",
         "year": "2012"}
LEWIS_ABS = "Lewis defends a control view of agency against the luck objection."


def _three(w, **kw):
    """Domain 1 holds f1 (Frankfurt), j1 (Jones, whose abstract names
    Frankfurt) and l1 (Lewis); domain 2 holds Jones only, as j2."""
    return merge_and_annotate(w, {
        1: [api_record(w, 1, "f1"), api_record(w, 1, "j1", fields=dict(JONES),
                                               abstract=JONES_ABS),
            api_record(w, 1, "l1", fields=dict(LEWIS), abstract=LEWIS_ABS)],
        2: [api_record(w, 2, "j2", fields=dict(JONES), abstract=JONES_ABS)]}, **kw)


def block_text(built):
    return next(c for c in split_entries(built.text) if research_notes.is_research_block(c))


def test_a_comment_token_becomes_the_merge_key(workdir):
    works = _three(workdir, decisions={1: {"j1": {"comment": "Replies to [f1] on volitions."}}})
    fkey, jkey = work_key(works, FRANK_TITLE), work_key(works, JONES["title"])
    assert fkey != "f1"
    built = build(workdir, 1)
    note = bib_fields.parse_entry_fields(chunk(built.text, jkey))["note"]
    assert note == f"Domain 1 (Free will): COMMENT: Replies to [{fkey}] on volitions."
    assert built.text_drops == []
    text, named = rb.resolve_tokens("Replies to [f1] and [l1].", 1,
                                    {"f1": fkey, "l1": "lewis2012agents"})
    assert text == f"Replies to [{fkey}] and [lewis2012agents]." and named == [fkey,
                                                                              "lewis2012agents"]
    assert rb.resolve_tokens("Against [f1] and [x9].", 1, {"f1": fkey}) == (None, ["x9"])


def test_a_shared_work_whose_comment_names_a_work_one_domain_holds(workdir):
    """Jones is in both domains; domain 1's comment names Frankfurt, which
    only domain 1 holds. Both bibs carry the same entry text and the same
    drops; the token in bib 2 is navigation to a work bib 2 does not hold."""
    works = _three(workdir, decisions={1: {"j1": {"comment": "Replies to [f1]."}},
                                       2: {"j2": {"comment": "Fits the luck question."}}})
    fkey, jkey = work_key(works, FRANK_TITLE), work_key(works, JONES["title"])
    b1, b2 = build(workdir, 1), build(workdir, 2)
    assert chunk(b1.text, jkey) == chunk(b2.text, jkey)
    note = bib_fields.parse_entry_fields(chunk(b2.text, jkey))["note"]
    assert note == (f"Domain 1 (Free will): COMMENT: Replies to [{fkey}]. "
                    "Domain 2 (Moral luck): COMMENT: Fits the luck question.")
    assert fkey not in b2.final_keys.values()
    assert b1.text_drops == b2.text_drops == []


@pytest.mark.parametrize("case", ["not-kept", "no-surname", "itself"])
def test_a_comment_is_dropped_with_a_record(workdir, case):
    edit = None
    if case == "not-kept":       # Lewis is dropped by domain 1
        decisions = {1: {"l1": "drop", "j1": {"comment": "Answers [l1]."}}}
        reason = "names a work the domain did not keep"
    elif case == "no-surname":   # Jones's abstract never names Lewis
        decisions = {1: {"j1": {"comment": "Answers [l1]."}}}
        reason = "the named work's first author is not in the work's text"
    else:                        # Merge makes l1 a second member of Jones's work
        decisions = {1: {"j1": {"comment": "Answers [l1]."}}}
        reason = "names the work itself"

        def edit(works):
            jw = next(x for x in works["works"] if x["fields"]["title"] == JONES["title"])
            lw = next(x for x in works["works"] if x["fields"]["title"] == LEWIS["title"])
            jw["members"] = sorted(jw["members"] + lw["members"],
                                   key=lambda m: (m["domain"], m["local"]))
            works["works"].remove(lw)
    works = _three(workdir, decisions=decisions, edit_works=edit)
    jkey = work_key(works, JONES["title"])
    if case == "not-kept":
        named = ["l1"]
    elif case == "itself":
        named = [jkey]
    else:
        named = [work_key(works, LEWIS["title"])]
    b1, b2 = build(workdir, 1), build(workdir, 2)
    for built in (b1, b2):
        fields = bib_fields.parse_entry_fields(chunk(built.text, jkey))
        assert "note" not in fields
        assert built.text_drops == [{"domain": 1, "kind": "comment", "key": jkey,
                                     "named": named, "reason": reason}]


def test_the_surname_check_is_a_whole_word_case_insensitive_match(workdir):
    abs_ = "In reply to FRANKFURT and to Frankfurters alike, the essay defends control."
    works = merge_and_annotate(workdir, {1: [
        api_record(workdir, 1, "f1"),
        api_record(workdir, 1, "j1", fields=dict(JONES), abstract=abs_)]},
        {1: {"j1": {"comment": "Answers [f1]."}}})
    jkey = work_key(works, JONES["title"])
    assert "COMMENT: Answers" in bib_fields.parse_entry_fields(
        chunk(build(workdir, 1).text, jkey))["note"]
    assert rb._names_author("Frankfurters only.", {"fields": {"author": "Frankfurt, H."}}) \
        is False
    assert rb._names_author("Anything.", {"fields": {"editor": "Doe, J."}}) is False


@pytest.mark.parametrize("names_him", [True, False])
def test_a_web_work_s_comment_is_checked_against_its_capture(workdir, names_him):
    text = PAGE + (" It answers Frankfurt on the will." if names_him else "")
    web = web_record(workdir, 1, text=text)
    works = merge_and_annotate(workdir, {1: [api_record(workdir, 1, "f1"), web]},
                               {1: {web["key"]: {"comment": "Answers [f1]."}}})
    fkey, wkey = work_key(works, FRANK_TITLE), work_key(works, FULL_META["title"])
    built = build(workdir, 1)
    note = bib_fields.parse_entry_fields(chunk(built.text, wkey))["note"]
    if names_him:
        assert note == f"CORE ARGUMENT: {DESC} COMMENT: Answers [{fkey}]."
        assert built.text_drops == []
    else:
        assert note == f"CORE ARGUMENT: {DESC}"
        assert [d["reason"] for d in built.text_drops] == [
            "the named work's first author is not in the work's text"]


@pytest.mark.parametrize("comment, reason, named", [
    ("Answers [l1] as quoted [sic].", "holds a bracket that is not a key of the domain's works",
     ["sic"]),
    ("Answers [nobody2000x].", "holds a bracket that is not a key of the domain's works",
     ["nobody2000x"]),
    ("Answers [j1].", "names the work itself", None),
    ("Answers [[f1]].", "holds a bracket that is not a key of the domain's works",
     ["[[f1]]"]),
    ("Answers [f1 at length.", "holds a bracket that is not a key of the domain's works",
     ["[f1 at length."]),
    ("Answers f1] and [f1].", "holds a bracket that is not a key of the domain's works",
     ["]"]),
])
def test_a_comment_with_a_stray_bracket_is_dropped_at_build(workdir, comment, reason, named):
    works = _three(workdir, decisions={1: {"j1": {"comment": comment}}})
    jkey = work_key(works, JONES["title"])
    built = build(workdir, 1)
    assert "note" not in bib_fields.parse_entry_fields(chunk(built.text, jkey))
    assert built.text_drops == [{"domain": 1, "kind": "comment", "key": jkey,
                                 "named": named or [jkey], "reason": reason}]


def test_group_members_are_cleaned_at_build(workdir):
    """A member the domain dropped or that is no record key is left out with
    a record, a repeat counts once silently, a work already in an earlier
    group stays there, a group left empty is omitted, and a relation with a
    stray bracket is left out with a record."""
    works = _three(workdir, decisions={1: {"l1": "drop"}}, positions={1: [
        group("Compatibilism", "f1", "f1", "l1", "nobody2000x", relation="See [1]."),
        group("Luck views", "f1", "j1"),
        group("Empty views", "l1")]})
    fkey, jkey = work_key(works, FRANK_TITLE), work_key(works, JONES["title"])
    built = build(workdir, 1)
    want = (f"- Compatibilism: 1 work - One line.\n  Works: {fkey}\n"
            f"- Luck views: 1 work - One line.\n  Works: {jkey}")
    assert dict(research_notes.parse_block(block_text(built)).sections)["KEY_POSITIONS"] == want
    member = [d for d in built.text_drops if d["kind"] == "member"]
    assert member == [
        {"domain": 1, "kind": "member", "position": "Compatibilism", "named": ["l1"],
         "reason": "not a kept work of the domain"},
        {"domain": 1, "kind": "member", "position": "Compatibilism", "named": ["nobody2000x"],
         "reason": "not a kept work of the domain"},
        {"domain": 1, "kind": "member", "position": "Luck views", "named": ["f1"],
         "reason": "already in another position"},
        {"domain": 1, "kind": "member", "position": "Empty views", "named": ["l1"],
         "reason": "not a kept work of the domain"}]
    assert [d for d in built.text_drops if d["kind"] == "relation"] == [
        {"domain": 1, "kind": "relation", "position": "Compatibilism", "named": ["1"],
         "reason": "holds a bracket that is not a key of the domain's works"}]
    assert bib_fields.parse_entry_fields(chunk(built.text, fkey))["note"] == \
        "POSITION: Compatibilism"
    # domain 2 holds Jones too: domain 1's cleaned group reaches its note, no record in bib 2
    b2 = build(workdir, 2)
    assert chunk(b2.text, jkey) == chunk(built.text, jkey)
    assert b2.text_drops == []


def test_a_repeated_member_gives_one_drop_record(workdir):
    """A member repeated within one group is recorded once, whether it is
    not a kept work or already sits in an earlier group."""
    works = _three(workdir, decisions={1: {"l1": "drop"}}, positions={1: [
        group("Compatibilism", "f1", "l1", "l1", "l1"),
        group("Luck views", "j1", "f1", "f1")]})
    built = build(workdir, 1)
    assert [d for d in built.text_drops if d["kind"] == "member"] == [
        {"domain": 1, "kind": "member", "position": "Compatibilism", "named": ["l1"],
         "reason": "not a kept work of the domain"},
        {"domain": 1, "kind": "member", "position": "Luck views", "named": ["f1"],
         "reason": "already in another position"}]
    assert work_key(works, FRANK_TITLE) in block_text(built)


def test_a_position_name_with_a_colon_renders_mid_line_and_round_trips(workdir):
    works = _three(workdir, positions={1: [
        group("AI: the agency view", "f1", summary="Agents: what counts.")]})
    fkey = work_key(works, FRANK_TITLE)
    built = build(workdir, 1)
    assert bib_fields.parse_entry_fields(chunk(built.text, fkey))["note"] == \
        "POSITION: AI: the agency view"
    sections = dict(research_notes.parse_block(block_text(built)).sections)
    assert sections["KEY_POSITIONS"] == (f"- AI: the agency view: 1 work - Agents: what counts.\n"
                                         f"  Works: {fkey}")


def test_kept_records_carry_only_what_is_read(workdir):
    _frank_both(workdir)
    built = build(workdir, 1)
    assert set(built.kept[0]) == {"key", "provisional", "importance", "flag_raised"}


def test_key_positions_rendered_by_code(workdir):
    """Members that did not reach the bib are left out (Lewis lacks its
    journal), a group left empty is left out, a relation's tokens become
    Merge keys, and a relation naming a work the domain dropped is left out
    with a record."""
    lewis = dict(LEWIS)
    lewis.pop("journal")
    extra = {"author": "Kane, Robert", "title": "Libertarian Choices", "journal": "Nous",
             "year": "1999"}
    works = merge_and_annotate(workdir, {1: [
        api_record(workdir, 1, "f1"),
        api_record(workdir, 1, "j1", fields=dict(JONES), abstract=JONES_ABS),
        api_record(workdir, 1, "l1", fields=lewis, abstract=LEWIS_ABS),
        api_record(workdir, 1, "k1", fields=extra, abstract="Kane on choice."),
        api_record(workdir, 1, "x1", fields={**extra, "title": "Off Topic",
                                             "author": "Other, A."}, abstract="x.")]},
        {1: {"x1": "drop"}},
        positions={1: [group("Compatibilism", "f1", "j1", summary="Freedom fits determinism.",
                             relation="The works here answer [l1]."),
                       group("Control views", "l1", summary="Control is what counts."),
                       group("Libertarianism", "k1", summary="Choice is undetermined.",
                             relation="Against [j1] and [x1].")]})
    fkey, jkey = work_key(works, FRANK_TITLE), work_key(works, JONES["title"])
    lkey, kkey = work_key(works, "Agents Without Luck"), work_key(works, "Libertarian Choices")
    built = build(workdir, 1)
    assert lkey not in built.final_keys.values()
    want = (f"- Compatibilism: 2 works - Freedom fits determinism.\n"
            f"  Works: {fkey}, {jkey}\n"
            f"  Relation: The works here answer [{lkey}].\n"
            f"- Libertarianism: 1 work - Choice is undetermined.\n"
            f"  Works: {kkey}")
    notes = research_notes.parse_block(block_text(built))
    assert dict(notes.sections)["KEY_POSITIONS"] == want
    assert built.text_drops == [{"domain": 1, "kind": "relation", "position": "Libertarianism",
                                 "named": ["x1"],
                                 "reason": "names a work the domain did not keep"}]
    assert "POSITION: Compatibilism" in bib_fields.parse_entry_fields(
        chunk(built.text, fkey))["note"]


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
    assert "note" not in fields           # no accepted capture: nothing describes it
    assert fields["title"] == "Luck and the Problem of Moral Responsibility"


EVIL = "a {b} title = {x} @article{evil, title = {y}} @comment{z} done"


def test_round_trip_cannot_inject_a_field_or_entry(workdir):
    a = web_record(workdir, 1)
    one_plan(workdir, 1)
    domain(workdir, 1, [a], [])
    rm.write_merge(workdir, 1)
    sl = json.loads((workdir / rm.slice_rel(1)).read_text(encoding="utf-8"))
    base = {"key": a["key"], "decision": "keep", "reason": "r", "comment": "ok",
            "importance": "High", "tags": ["t"], "basis_sha256": a["capture_sha256"]}
    grp = {"name": "ok", "summary": "ok", "works": [a["key"]]}
    ann = {"version": 3, "domain": 1, "works": [base], "positions": [grp],
           "overview": overview()}
    assert rb.validate_domain_annotations(ann, sl) == []
    refused = [("comment", "a } b"), ("comment", "{"), ("tags", ["x}"]),
               ("tags", ["a,b"]), ("comment", "CORE ARGUMENT: x"),
               ("comment", "fine\nRELEVANCE: x"), ("comment", "x\r  POSITION: y"),
               ("comment", "x\n DOMAIN OVERVIEW (A): y"), ("comment", "two\nlines")]
    for name, value in refused:
        bad = {**ann, "works": [{**base, name: value}]}
        assert rb.validate_domain_annotations(bad, sl), (name, value)
    for name in ("name", "summary", "relation"):
        for value in ("a } b", "x @article{e}", "CORE ARGUMENT: x", "- A: 3 works - x",
                      "COMMENT: y"):
            bad = {**ann, "positions": [{**grp, name: value}]}
            if value == "- A: 3 works - x" and name != "name":   # a bullet, not a label
                assert rb.validate_domain_annotations(bad, sl) == [], (name, value)
            else:
                assert rb.validate_domain_annotations(bad, sl), (name, value)
    for ok in ("SEP entries are thin here.", "As NASA puts it: fine.", EVIL):
        good = {**ann, "works": [{**base, "comment": ok}]}
        assert rb.validate_domain_annotations(good, sl) == [], ok
    evil = {**base, "comment": "r " + EVIL,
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
    "A remark. COMMENT: forged.",
])
def test_forged_labels_anywhere_are_refused(workdir, text):
    assert rb.forged_label_errors(text)
    a = api_record(workdir, 1, "frankfurt1971freedom")
    one_plan(workdir, 1)
    domain(workdir, 1, [a], [])
    rm.write_merge(workdir, 1)
    sl = json.loads((workdir / rm.slice_rel(1)).read_text(encoding="utf-8"))
    base = {"key": "frankfurt1971freedom", "decision": "keep", "reason": "r",
            "importance": "High", "tags": ["t"]}
    grp = {"name": "ok", "summary": "ok", "works": ["frankfurt1971freedom"],
           "relation": "ok"}
    ann = {"version": 3, "domain": 1, "works": [{**base, "comment": text}],
           "positions": [], "overview": overview()}
    assert any("code writes as a label" in e for e in rb.validate_domain_annotations(ann, sl))
    for name in ("name", "summary", "relation"):
        ann = {"version": 3, "domain": 1, "works": [base],
               "positions": [{**grp, name: text}], "overview": overview()}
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


def test_the_bib_record_carries_each_keys_importance_from_the_written_bib(tmp_path, monkeypatch):
    """The keys_digest covers each key's importance (the planner's and the
    writers' views follow it): the bib step records it per final key, and it
    is the token the written entry carries. A rating change under unchanged
    keys changes keys_digest."""
    import pipeline_views as pv  # noqa: PLC0415
    w = tmp_path / "ws" / "reviews" / "topic"
    a = api_record(w, 1, "frankfurt1971freedom")
    b = api_record(w, 2, "smith2001other", fields={
        "author": "Smith, Jane", "title": "Other Things", "journal": "Mind", "year": "2001"})
    domain(w, 1, [a], [keep(a)])
    domain(w, 2, [b], [keep(b, importance="Medium")])
    ctx = ctx_for(w, Runner(monkeypatch))
    for n in (1, 2):
        annotated(ctx, n)
    assert st.step_bib(ctx, 2)["status"] == "ok"
    for n in (1, 2):
        res = ctx.store.read_record(f"bib-{n}")["result"]
        written = {e["key"]: pv.importance_of(e["fields"])
                   for e in st.read_bib_entries(w / rb.bib_rel(n))}
        assert res["importance"] == written and set(written) == set(res["final_keys"].values())
    assert set(ctx.store.read_record("bib-2")["result"]["importance"].values()) == {"Medium"}
    before = st.generation_digests(ctx, [1, 2])
    keys = ctx.store.read_record("bib-2")["result"]["final_keys"]
    domain(w, 2, [b], [keep(b, importance="Low")])
    for n in (1, 2):
        annotated(ctx, n)
    assert st.step_bib(ctx, 2)["status"] == "ok"
    after = st.generation_digests(ctx, [1, 2])
    assert ctx.store.read_record("bib-2")["result"]["final_keys"] == keys
    assert set(ctx.store.read_record("bib-2")["result"]["importance"].values()) == {"Low"}
    assert after["keys_digest"] != before["keys_digest"]


@pytest.mark.parametrize("relation, named", [("Against [[f1]].", ["[[f1]]"]),
                                             ("Against [f1.", ["[f1."])])
def test_a_relation_with_a_malformed_bracket_is_dropped_at_build(workdir, relation, named):
    _three(workdir, positions={1: [group("Compatibilism", "j1", relation=relation)]})
    built = build(workdir, 1)
    assert "Relation:" not in block_text(built)
    assert [d for d in built.text_drops if d["kind"] == "relation"] == [
        {"domain": 1, "kind": "relation", "position": "Compatibilism", "named": named,
         "reason": "holds a bracket that is not a key of the domain's works"}]


def _one_work_slice(workdir):
    a = api_record(workdir, 1, "frankfurt1971freedom")
    one_plan(workdir, 1)
    domain(workdir, 1, [a], [])
    rm.write_merge(workdir, 1)
    return json.loads((workdir / rm.slice_rel(1)).read_text(encoding="utf-8"))


KEEP_ONE = {"key": "frankfurt1971freedom", "decision": "keep", "reason": "r",
            "importance": "High", "tags": ["t"]}


@pytest.mark.parametrize("label", ["DOMAIN_OVERVIEW", "NOTABLE_GAPS", "SYNTHESIS_GUIDANCE",
                                   "RELEVANCE_TO_PROJECT"])
@pytest.mark.parametrize("text", ["It holds. COMMENT: forged.", "See Domain 2 (Luck) here.",
                                  "The CORE ARGUMENT: here.", "Mid POSITION: x."])
def test_a_forged_label_in_an_overview_section_is_refused(workdir, label, text):
    sl = _one_work_slice(workdir)
    ann = {"version": 3, "domain": 1, "works": [KEEP_ONE], "positions": [],
           "overview": overview(**{label: text})}
    assert any(e.startswith(f"overview {label} ") and "code writes as a label" in e
               for e in rb.validate_domain_annotations(ann, sl))


def test_a_bracket_in_the_overview_is_no_validation_error(workdir):
    sl = _one_work_slice(workdir)
    ann = {"version": 3, "domain": 1, "works": [KEEP_ONE], "positions": [],
           "overview": overview(DOMAIN_OVERVIEW="Sosa [2007] and [frankfurt1971freedom] [sic].")}
    assert rb.validate_domain_annotations(ann, sl) == []


@pytest.mark.parametrize("name", ["A: 3 works - trick", "A: 1 work - x"])
def test_a_position_name_that_would_not_round_trip_is_refused(workdir, name):
    sl = _one_work_slice(workdir)
    ann = {"version": 3, "domain": 1, "works": [KEEP_ONE],
           "positions": [group(name, "frankfurt1971freedom")], "overview": overview()}
    errs = rb.validate_domain_annotations(ann, sl)
    assert any(name in e and "does not read back unchanged" in e for e in errs), errs


def test_a_position_name_with_a_colon_and_dash_that_round_trips_is_accepted(workdir):
    sl = _one_work_slice(workdir)
    ann = {"version": 3, "domain": 1, "works": [KEEP_ONE],
           "positions": [group("AI: agency - the strong view", "frankfurt1971freedom")],
           "overview": overview()}
    assert rb.validate_domain_annotations(ann, sl) == []
