"""Find's files -> Verify -> Annotate's file -> the bib step -> the barrier
-> dedupe (PL-43). The real metadata_cleaner and dedupe_bib run as
subprocesses; Verify's lookups, enrichment's lookups and the barrier's
network passes are faked. No network."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "skills" / "literature-review" / "scripts"
RESEARCH = ROOT / "skills" / "philosophy-research" / "scripts"
for _p in (str(SCRIPTS), str(RESEARCH), str(ROOT / "hooks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bib_build  # noqa: E402
import enrich_bibliography as eb  # noqa: E402
import evidence_barrier  # noqa: E402
import fetch_web  # noqa: E402
import pipeline_steps as st  # noqa: E402
import pipeline_store as ps  # noqa: E402
import research_verify as rv  # noqa: E402

from test_research_verify import Fake, cr, s2  # noqa: E402

# The real resolver, for the id route a Runner hands through (PL-70).
_REAL_RESOLVE = eb.resolve_abstract_for_entry

R = "intermediate_files/research"
J = "intermediate_files/json"
P = "intermediate_files/pipeline"

ABSTRACT = ("Frankfurt argues that persons are distinguished by second-order volitions, "
            "desires about which desires move them to act. Freedom of the will is the "
            "capacity to have the will one wants, and moral responsibility does not "
            "require the ability to do otherwise in his account of the will.")
URL = "https://blog.example.org/luck"
SPAN = "resultant moral luck undermines the standard compatibilist picture"
HTML = (b"<html><head><title>Luck and the Problem of Moral Responsibility</title>"
        b'<meta name="citation_author" content="Jane Doe">'
        b'<meta name="citation_date" content="2021-03-03"></head><body><p>'
        b"Luck and the Problem of Moral Responsibility, an essay by Jane Doe. This post "
        b"argues that resultant moral luck undermines the standard compatibilist picture "
        b"of responsibility in a way that the usual replies cannot repair, and it ends "
        b"with a proposal for a graded view of blame that tracks control rather than "
        b"outcomes in ordinary cases.</p></body></html>")

FRANKFURT_DOI = "10.2307/2024717"


def wj(w, rel, obj):
    p = w / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2), encoding="utf-8")
    return rel


def lookups():
    frank = s2("P1", "Freedom of the Will and the Concept of a Person", 1971,
               authors=("Harry G. Frankfurt",), doi=FRANKFURT_DOI,
               venue="The Journal of Philosophy", abstract=ABSTRACT)
    other = s2("P2", "Moral Luck Revisited", 2005, authors=("Anna Smith",), doi=None,
               venue="Mind", abstract=None)
    frank_cr = cr("Freedom of the Will and the Concept of a Person", 1971,
                  family="Frankfurt", given="Harry G.", doi=FRANKFURT_DOI,
                  container="The Journal of Philosophy",
                  publisher="Philosophy Documentation Center")
    frank_cr.update(volume="68", issue="1", page="5-20")
    return Fake(s2={"P1": frank, "P2": other}, cr_doi={FRANKFURT_DOI: frank_cr})


def _find(w, n, cands, sources):
    rows = [s2("P1", "Freedom of the Will and the Concept of a Person", 1971),
            s2("P2", "Moral Luck Revisited", 2005)]
    wj(w, f"{J}/s2_{n}_main.json", {"status": "success", "source": "semantic_scholar",
                                    "query": "q", "results": rows, "count": 2, "errors": []})
    wj(w, f"{R}/candidates-{n}.json", {"version": 1, "domain": n, "candidates": cands})
    wj(w, f"{R}/slugs-{n}.json", {"sep_entries": ["freewill"] if n == 1 else [],
                                  "iep_entries": []})
    wj(w, f"{P}/reports/find-{n}.json", {
        "candidates_path": f"{R}/candidates-{n}.json", "sources": len(sources),
        "source_issues": [], "gaps": [f"domain {n}: nothing on luck before 1976"],
        "listed_per_search": {f"{J}/s2_{n}_main.json": 2}, "search_date": "2026-11-30",
        "search_sources": sources})


def _annotate(ctx, n):
    """The Research stretch after Verify for domain n: the real Merge (every
    plan domain), v2 annotations keeping every record of the slice, the
    annotate record (v2) and one Describe index entry per work the domains
    annotated so far keep. Returns domain n's verified file."""
    w = ctx.workdir
    ndom = len(json.loads((w / P / "plan.json").read_text(encoding="utf-8"))["domains"])
    assert st.step_merge(ctx, ndom)["status"] == "ok"
    _annotate_v3(w, n)
    _record_annotate(ctx, n)
    anns = {m: json.loads((w / rb.annotations_rel(m)).read_text(encoding="utf-8"))
            for m in range(1, ndom + 1) if (w / rb.annotations_rel(m)).is_file()}
    _describe_all(w, anns)
    return json.loads((w / rv.verified_rel(n)).read_text(encoding="utf-8"))


def _record_annotate(ctx, n):
    w = ctx.workdir
    ctx.store.write_record(f"annotate-{n}",
                           inputs=ps.manifest(w, [rm.slice_rel(n), rb.annotations_rel(n)]),
                           outputs={}, result={"step_status": "ok",
                                               "annotations_version": rb.ANNOTATIONS_VERSION})


class Runner:
    """Enrichment in process with its lookups faked; the cleaner real."""

    def __init__(self, workspace, monkeypatch):
        self.workspace = workspace
        self.outputs = {}
        monkeypatch.setattr(eb, "resolve_abstract_for_entry",
                            lambda entry, *a, **k: (ABSTRACT, "s2")
                            if entry["fields"].get("doi") == FRANKFURT_DOI else (None, None))
        monkeypatch.setattr(eb, "resolve_ndpr_abstract", lambda *a, **k: (None, None))

    def __call__(self, step, argv):
        if step.startswith("enrich-"):
            ids = None
            if "--source-ids" in argv:
                ids = bib_build.read_source_ids(argv[argv.index("--source-ids") + 1])
            stats = eb.enrich_bibliography(Path(argv[1]), None, "", "", "", source_ids=ids)
            return 0, "\nEnrichment complete:\n" + "\n".join(eb.summary_lines(stats)) + "\n", ""
        proc = subprocess.run([sys.executable, *[str(a) for a in argv]],
                              cwd=str(self.workspace), capture_output=True, text=True)
        self.outputs[step] = proc.stdout
        return proc.returncode, proc.stdout, proc.stderr


@pytest.fixture
def review(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    w = ws / "reviews" / "topic"
    (w / J).mkdir(parents=True)
    wj(w, f"{P}/plan.json", {"domains": [
        {"n": 1, "name": "Free will", "focus": "f", "key_questions": []},
        {"n": 2, "name": "Moral luck", "focus": "g", "key_questions": []}]})
    cap = fetch_web.build_record_from_response(URL, URL, 200, "text/html", HTML)
    wj(w, f"{R}/captures-1/luck.json", cap)
    s2f = f"{J}/s2_1_main.json"
    _find(w, 1, [{"file": s2f, "record": "P1", "stage": "s2", "why": "x"},
                 {"stage": "web", "url": URL, "capture": "luck.json", "why": "x"}],
          ["Semantic Scholar"])
    _find(w, 2, [{"file": f"{J}/s2_2_main.json", "record": "P1", "stage": "s2", "why": "x"},
                 {"file": f"{J}/s2_2_main.json", "record": "P2", "stage": "s2", "why": "x"}],
          ["Semantic Scholar", "CrossRef"])
    fake = lookups()
    for n in (1, 2):
        assert rv.verify_domain(w, n, until=None, lookups=fake)["status"] == "ok"
    ctx = st.Ctx(workdir=w, workspace=ws, name="topic", store=ps.Store(w), scripts=SCRIPTS,
                 run=Runner(ws, monkeypatch))
    verified = {n: _annotate(ctx, n) for n in (1, 2)}
    res = st.step_bib(ctx, 2)
    assert res["status"] == "ok", res
    return ctx, verified


def _barrier(ctx, monkeypatch):
    monkeypatch.setattr(evidence_barrier.rc, "fetch_articles",
                        lambda slugs, debug=False, **k: ({}, []))
    monkeypatch.setattr(evidence_barrier.eb, "corroborate_abstract",
                        lambda *a, **k: (eb.MISMATCH, None))
    monkeypatch.setattr(evidence_barrier.wv, "evaluate_existence",
                        lambda url, *a, **k: {"exists": True, "basis": "direct",
                                              "final_url": url, "archiveurl": None,
                                              "wayback_error": None})
    assert evidence_barrier.execute(ctx.workdir, 2) == 0
    return json.loads((ctx.workdir / J / "evidence_report.json").read_text(encoding="utf-8"))


def test_the_real_cleaner_keeps_verify_s_fields(review):
    ctx, verified = review
    for n in (1, 2):
        cleaner = ctx.store.read_record(f"bib-{n}")["result"]["cleaner"]
        assert cleaner["total_fields_removed"] == 0, cleaner
        assert cleaner["types_downgraded"] == 0 and cleaner["applied_year_corrections"] == []
    frank = next(e for e in st.read_bib_entries(ctx.workdir / "literature-domain-1.bib")
                 if e["key"].startswith("frankfurt1971"))
    built = next(r for r in verified[1]["records"] if r["key"] == frank["key"])["fields"]
    for name, value in built.items():          # every field Verify built survives cleaning
        assert frank["fields"][name] == value, name
    assert frank["fields"]["journal"] == "The Journal of Philosophy"
    assert frank["fields"]["year"] == "1971"
    assert (ctx.workdir / J / f"verify_1_{frank['key']}.json").is_file()
    assert (ctx.workdir / J / f"s2_1_{frank['key']}.json").is_file()


def test_a_capture_changed_after_bib_makes_it_stale(review):
    ctx, verified = review
    assert ctx.store.is_current("bib-1") and ctx.store.is_current("bib-2")
    web_key = next(k for k in ctx.store.read_record("bib-1")["result"]["final_keys"].values()
                   if not k.startswith("frankfurt"))
    final = ctx.workdir / "intermediate_files" / "web_captures" / f"{web_key}.json"
    final.write_bytes(final.read_bytes() + b" ")
    assert not ctx.store.is_current("bib-1")
    assert ctx.store.is_current("bib-2")


def test_the_barrier_accepts_the_ledgers_and_grades_from_its_own_checks(review, monkeypatch):
    ctx, _ = review
    report = _barrier(ctx, monkeypatch)
    assert report["status"] == "complete", report.get("degraded_by") or report
    stamps = {**report["stamps"]["literature-domain-1.bib"],
              **{f"2:{k}": v for k, v in report["stamps"]["literature-domain-2.bib"].items()}}
    frank = next(k for k in stamps if k.startswith("frankfurt1971"))
    web = next(k for k in stamps if not k.startswith(("frankfurt", "2:")))
    # Verify's abstract and enrichment's attestation alone grant no
    # EVIDENCE-ABSTRACT: the (faked) live corroboration fails.
    assert stamps[frank] != "EVIDENCE-ABSTRACT"
    assert stamps[frank] == "EVIDENCE-EXISTENCE"
    assert stamps[web] == "EVIDENCE-WEB"


def test_build_s_merged_bib_keeps_every_kept_work(review, monkeypatch):
    ctx, _ = review
    report = _barrier(ctx, monkeypatch)
    w = ctx.workdir
    merged = w / "literature-all.bib"
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "dedupe_bib.py"), str(merged), "--evidence-report",
         str(w / J / "evidence_report.json"),
         str(w / "literature-domain-1.bib"), str(w / "literature-domain-2.bib")],
        cwd=str(w), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    merged_keys = {e["key"] for e in st.read_bib_entries(merged)}
    kept = set()
    for n in (1, 2):
        kept |= set(ctx.store.read_record(f"bib-{n}")["result"]["final_keys"].values())
    assert kept <= merged_keys, (kept - merged_keys, proc.stdout)
    assert report["status"] == "complete"


@pytest.mark.parametrize("basis, year", [
    ("published-print", "2019"), ("published", "2019"), ("published-online", "2019"),
    ("created", "2020")])
def test_the_year_agrees_with_the_real_cleaner(tmp_path, monkeypatch, basis, year):
    # S2 2020, CrossRef 2019: a version-of-record CrossRef year is the citation
    # year (the cleaner's own rule), so the real cleaner corrects nothing and
    # the key carries it; a `created` year is no evidence, the later year stays.
    ws = tmp_path / "ws"
    w = ws / "reviews" / "topic"
    wj(w, f"{P}/plan.json", {"domains": [{"n": 1, "name": "A", "focus": "f",
                                          "key_questions": []}]})
    _find(w, 1, [{"file": f"{J}/s2_1_main.json", "record": "P1", "stage": "s2", "why": "x"}],
          ["Semantic Scholar"])
    title = "Freedom of the Will and the Concept of a Person"
    src = s2("P1", title, 2020, authors=("Harry G. Frankfurt",), doi="10.1/of",
             abstract=ABSTRACT)
    record = cr(title, 2019, family="Frankfurt", given="Harry G.", doi="10.1/of")
    record["year_basis"] = basis
    fake = Fake(s2={"P1": src}, cr_doi={"10.1/of": record})
    assert rv.verify_domain(w, 1, until=None, lookups=fake)["status"] == "ok"
    ctx = st.Ctx(workdir=w, workspace=ws, name="topic", store=ps.Store(w), scripts=SCRIPTS,
                 run=Runner(ws, monkeypatch))
    _annotate(ctx, 1)
    assert st.step_bib(ctx, 1)["status"] == "ok"
    [entry] = st.read_bib_entries(w / "literature-domain-1.bib")
    assert entry["fields"]["year"] == year
    assert entry["key"] == f"frankfurt{year}freedom"
    cleaner = ctx.store.read_record("bib-1")["result"]["cleaner"]
    assert cleaner["applied_year_corrections"] == [] and cleaner["years_corrected"] == 0


# ----------------------------------------------- the broaden, end to end


def test_a_broaden_keeps_the_first_round_and_verify_and_bib_union_both(tmp_path, monkeypatch):
    """A thin domain through the pipeline's own units and the REAL Verify
    and bib steps: the broaden copies the accepted round to its .r1 names,
    the second round points at another work, and Verify and the bib step
    build the domain from both rounds."""
    import pipeline as pl
    from pipeline_harness import FakeSteps, annotator, planner, report

    ws = tmp_path / "ws"
    w = ws / "reviews" / "topic"
    w.mkdir(parents=True)
    run = pl.init_run(w, ws, "topic", topic="free will")
    ctx = st.Ctx(workdir=w, workspace=ws, name="topic", store=ps.Store(w), scripts=SCRIPTS,
                 run=Runner(ws, monkeypatch))
    fake = lookups()
    steps = {**FakeSteps().table(),                  # no real script after Research
             "verify": lambda c, a: st.step_verify(c, a["n_domains"], lookups=fake),
             "bib": pl.default_steps()["bib"]}

    def worker():
        pl.run_worker(ctx, run, steps=steps)
        return ps.Store(w).load_state()

    def settle(play):
        s = ps.Store(w).load_state()
        for unit in s["action"]["units"]:
            play(unit, s["action"]["attempts"][unit])
        with ps.Store(w).state_lock():
            s = ps.Store(w).load_state()
            s["action"]["settled"] = True
            ps.Store(w).save_state(s)

    def find(record, label):
        def play(unit, attempt):
            out = f"{J}/s2_1_{label}.json"
            rows = [s2("P1", "Freedom of the Will and the Concept of a Person", 1971),
                    s2("P2", "Moral Luck Revisited", 2005)]
            wj(w, out, {"status": "success", "source": "semantic_scholar", "query": "q",
                        "results": rows, "count": 2, "errors": []})
            wj(w, f"{R}/candidates-1.json", {"version": 1, "domain": 1, "candidates": [
                {"file": out, "record": record, "stage": "academic", "why": "x"}]})
            wj(w, f"{R}/slugs-1.json", {"sep_entries": [f"slug-{label}"], "iep_entries": []})
            report(w, unit, {"attempt": attempt,
                             "candidates_path": str(w / R / "candidates-1.json"),
                             "sources": 1, "source_issues": [f"CORE: down in {label}"],
                             "gaps": [f"Stage 4: {label}"], "listed_per_search": {out: 2},
                             "search_date": "2026-12-01", "search_sources": ["S2"]})
        return play

    pl.run_worker(ctx, run, steps=steps)
    settle(lambda unit, attempt: planner(w, attempt, domains=1))
    assert worker()["action"]["units"] == ["find-1"]
    settle(find("P1", "first"))
    s = worker()                                      # verify, merge, then the annotator
    assert s["action"]["units"] == ["annotate-1"]
    settle(lambda unit, attempt: annotator(w, unit, attempt))
    s = worker()      # no describer (no web work); bib, links: one entry, thin: broaden
    assert s["action"]["units"] == ["find-1"] and s["broadened"] == ["find-1"]
    assert s["attempts"]["annotate-1"] == 0
    first = ps.Store(w).read_record("bib-1")["result"]
    assert first["entries"] == 1
    for rel in (f"{R}/candidates-1.r1.json", f"{R}/slugs-1.r1.json",
                f"{R}/find-1.r1.report.json"):
        assert (w / rel).is_file(), rel
    stale = w / P / "stale" / s["action"]["attempts"]["find-1"]
    assert (w / R / "candidates-1.r1.json").read_bytes() == \
        (stale / R / "candidates-1.json").read_bytes()
    brief = (w / "intermediate_files" / "briefs" / "find-1.md").read_text(encoding="utf-8")
    assert pl.briefs.BROADEN_NOTE in brief

    settle(find("P2", "second"))
    s = worker()
    assert s["action"]["units"] == ["annotate-1"]
    assert s["action"]["attempts"]["annotate-1"] == "annotate-1-2"
    verified = json.loads((w / rv.verified_rel(1)).read_text(encoding="utf-8"))
    assert sorted(r["fields"]["title"] for r in verified["records"]) == [
        "Freedom of the Will and the Concept of a Person", "Moral Luck Revisited"]
    brief = (w / "intermediate_files" / "briefs" / "annotate-1.md").read_text(encoding="utf-8")
    assert pl.briefs.RETRY_NOTE not in brief          # a fresh annotation, not a retry
    settle(lambda unit, attempt: annotator(w, unit, attempt))
    # No web work: Describe has nothing to do.
    s = worker()                                      # bib: two entries, still thin, accepted
    assert ps.Store(w).read_record("bib-1")["result"]["entries"] == 2
    assert s["action"]["units"] == ["outline"]
    slugs = json.loads((w / J / "encyclopedia_entries-domain-1.json").read_text(encoding="utf-8"))
    assert slugs["sep_entries"] == ["slug-first", "slug-second"]
    bib = (w / "literature-domain-1.bib").read_text(encoding="utf-8")
    assert "Stage 4: first" in bib and "Stage 4: second" in bib


def test_a_domain_whose_every_work_is_dropped_gets_an_empty_bib(tmp_path, monkeypatch):
    """Zero kept works is a bib of no entry, not a crash: the state machine
    broadens such a domain, and blocks it only after the broaden."""
    ws = tmp_path / "ws"
    w = ws / "reviews" / "topic"
    wj(w, f"{P}/plan.json", {"domains": [{"n": 1, "name": "A", "focus": "f",
                                          "key_questions": []}]})
    _find(w, 1, [{"file": f"{J}/s2_1_main.json", "record": "P1", "stage": "s2", "why": "x"}],
          ["Semantic Scholar"])
    assert rv.verify_domain(w, 1, until=None, lookups=lookups())["status"] == "ok"
    ctx = st.Ctx(workdir=w, workspace=ws, name="topic", store=ps.Store(w), scripts=SCRIPTS,
                 run=Runner(ws, monkeypatch))
    v = _annotate(ctx, 1)
    ann_path = w / R / "annotations-1.json"
    ann = json.loads(ann_path.read_text(encoding="utf-8"))
    ann["works"] = [{"key": r["key"], "decision": "drop", "reason": "a review"}
                    for r in v["records"]]
    ann["positions"] = []
    wj(w, f"{R}/annotations-1.json", ann)
    _record_annotate(ctx, 1)
    res = st.step_bib(ctx, 1)
    assert res["status"] == "ok", res
    result = ctx.store.read_record("bib-1")["result"]
    assert result["entries"] == 0
    assert [d["stage"] for d in result["drops"]] == ["annotate"]


# ------------------------------------------------- final review of PL-43 part 1


def _one_domain(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    w = ws / "reviews" / "topic"
    wj(w, f"{P}/plan.json", {"domains": [{"n": 1, "name": "A", "focus": "f",
                                          "key_questions": []}]})
    _find(w, 1, [{"file": f"{J}/s2_1_main.json", "record": "P1", "stage": "s2", "why": "x"}],
          ["Semantic Scholar"])
    assert rv.verify_domain(w, 1, until=None, lookups=lookups())["status"] == "ok"
    ctx = st.Ctx(workdir=w, workspace=ws, name="topic", store=ps.Store(w), scripts=SCRIPTS,
                 run=Runner(ws, monkeypatch))
    _annotate(ctx, 1)
    return w, ctx


def test_a_killed_bib_run_s_orphan_raw_files_go_and_search_outputs_stay(tmp_path, monkeypatch):
    w, ctx = _one_domain(tmp_path, monkeypatch)
    report = json.loads((w / P / "reports" / "find-1.json").read_text(encoding="utf-8"))
    report["listed_per_search"][f"{J}/s2_1_somelabel.json"] = 0
    wj(w, f"{P}/reports/find-1.json", report)
    keep = [f"{J}/s2_1_somelabel.json", f"{J}/s2_2_orphan.json", f"{J}/philpapers_1_x.json"]
    gone = [f"{J}/s2_1_smith2001gone.json", f"{J}/verify_1_smith2001gone.json",
            f"{J}/openalex_1_x.json", f"{J}/core_1_y.json"]
    for rel in keep + gone:
        wj(w, rel, {"status": "success", "results": []})
    assert st.step_bib(ctx, 1)["status"] == "ok"
    made = ctx.store.read_record("bib-1")["result"]["materialised"]
    assert made and all((w / rel).is_file() for rel in made)
    assert all((w / rel).is_file() for rel in keep + [f"{J}/s2_1_main.json"])
    assert not any((w / rel).exists() for rel in gone)


def test_a_review_started_before_the_split_redoes_outline_and_write(tmp_path, monkeypatch):
    w, ctx = _one_domain(tmp_path, monkeypatch)
    store = ctx.store
    for unit in ("research-1", "outline", "write-1", "write-2", "plan"):
        store.write_record(unit, inputs={}, outputs={}, result={"step_status": "ok"})
    with store.state_lock():
        store.save_state({"attempts": {"outline": 2, "write-1": 1, "plan": 1}})
    assert st.step_bib(ctx, 1)["status"] == "ok"
    for unit in ("research-1", "outline", "write-1", "write-2"):
        assert store.read_record(unit) is None, unit
    assert store.read_record("plan") is not None and store.read_record("bib-1") is not None
    assert store.load_state()["attempts"] == {"plan": 1}
    journal = [json.loads(line) for line in
               (w / P / "journal.jsonl").read_text(encoding="utf-8").splitlines()]
    retired = [e for e in journal if e["event"] == "pre_split_units_retired"]
    assert len(retired) == 1
    assert retired[0]["dropped"] == ["outline", "write-1", "write-2"]
    assert retired[0]["legacy"] == ["research-1"]
    # Once: a later bib run with a fresh outline leaves it alone.
    store.write_record("outline", inputs={}, outputs={}, result={"step_status": "ok"})
    store.drop_record("bib-1")
    assert st.step_bib(ctx, 1)["status"] == "ok"
    assert store.read_record("outline") is not None


def test_a_review_without_legacy_records_keeps_its_outline(tmp_path, monkeypatch):
    w, ctx = _one_domain(tmp_path, monkeypatch)
    ctx.store.write_record("outline", inputs={}, outputs={}, result={"step_status": "ok"})
    assert st.step_bib(ctx, 1)["status"] == "ok"
    assert ctx.store.read_record("outline") is not None


# ============================================ shared entries (PL-43 Part 2)
#
# Merge -> v3 annotations and Describe's index (written here) -> the shared
# build through `pipeline_steps._bib_pass` (the real enrichment with faked
# lookups, the real cleaner) -> the barrier (faked network) -> the real
# dedupe.

import pipeline_parse  # noqa: E402
import research_bib as rb  # noqa: E402
import research_describe as rd  # noqa: E402
import research_merge as rm  # noqa: E402
from bib_build import _NEWLINE_RUN_RE  # noqa: E402

OVERVIEW = {"DOMAIN_OVERVIEW": "Overview.",
            "NOTABLE_GAPS": "Gaps.", "SYNTHESIS_GUIDANCE": "Guide.",
            "RELEVANCE_TO_PROJECT": "Relevant."}
NAMES = {1: "Free will", 2: "Moral luck"}


class SharedRunner(Runner):
    """Runner with enrichment's abstract per domain (`abstracts`: domain ->
    DOIs it resolves) and, for `clean-2` only, an extra first json dir
    (`contra`): a CrossRef record that cleaner alone sees."""

    def __init__(self, workspace, monkeypatch, *, abstracts=None, contra=None):
        super().__init__(workspace, monkeypatch)
        self.abstracts = abstracts if abstracts is not None else {1: {FRANKFURT_DOI},
                                                                  2: {FRANKFURT_DOI}}
        self.contra = contra
        self.step = ""
        monkeypatch.setattr(eb, "resolve_abstract_for_entry", self._resolve)

    def _resolve(self, entry, *a, **k):
        n = int(self.step.split("-")[1])
        doi = entry["fields"].get("doi")
        return (ABSTRACT, "s2") if doi in self.abstracts.get(n, set()) else (None, None)

    def __call__(self, step, argv):
        self.step = step
        if step == "clean-2" and self.contra is not None:
            argv = [argv[0], argv[1], str(self.contra), *argv[2:]]
        return super().__call__(step, argv)


SILENT_TITLE = "Moral Luck Revisited"     # no group, no comment: its entry has no note


def _annotate_v3(w, n, drop=()):
    """Keep every record (but `drop`), High; the first kept record is the
    domain's one position group; every kept record but the silent one gets
    a comment."""
    sl = json.loads((w / rm.slice_rel(n)).read_text(encoding="utf-8"))
    works = []
    for rec in sl["records"]:
        if rec["key"] in drop:
            works.append({"key": rec["key"], "decision": "drop", "reason": "off topic"})
            continue
        work = {"key": rec["key"], "decision": "keep", "reason": "on topic",
                "importance": "High", "tags": [f"tag-{n}"]}
        if rec["fields"].get("title") != SILENT_TITLE:
            work["comment"] = f"Comment on {rec['key']} in domain {n}."
        works.append(work)
    kept = [x["key"] for x in works if x["decision"] == "keep"]
    positions = [{"name": f"Views {n}", "summary": "One line.", "works": kept[:1]}] \
        if kept else []
    ann = {"version": 3, "domain": n, "works": works, "positions": positions,
           "overview": OVERVIEW}
    wj(w, rb.annotations_rel(n), ann)
    return ann


def _describe_all(w, anns):
    """One index entry per needed id: what Describe accepts."""
    works = json.loads((w / rm.WORKS_REL).read_text(encoding="utf-8"))
    load = rb._json_loader(w)
    for cid, work in rd.needed(works, anns, load_capture=load).items():
        wj(w, rd.index_rel(cid), {
            "version": rd.INDEX_VERSION, "id": cid, "abstained": False,
            "note": f"Described: {work['fields']['title']}.",
            "web_span": [SPAN], "fill": {},
            "basis_sha256": work["capture_sha256"],
            "batch": 1, "attempt": "a1", "manifest_sha256": "0" * 64})
    return works


def _shared_bibs(ctx, n_domains=2, drop=None):
    """Merge, annotate, describe, and build every domain's shared bib
    through the bib step's write-enrich-clean pass, in domain order."""
    w = ctx.workdir
    rm.write_merge(w, n_domains)
    anns = {n: _annotate_v3(w, n, (drop or {}).get(n, ())) for n in range(1, n_domains + 1)}
    works = _describe_all(w, anns)
    builds, cleans = {}, {}
    for n in range(1, n_domains + 1):
        built = rb.build_shared_bib(w, n)
        assert built.inputs == rb.bib_inputs_shared(w, n)
        generation = ps.sha256_file(w / rm.WORKS_REL)
        _enrich, clean, errs = st._bib_pass(ctx, n, built, set(), [], generation, [])
        assert errs == [], errs
        builds[n], cleans[n] = built, clean
    return works, anns, builds, cleans


def _build_dedupe(ctx):
    """Build's dedupe over the post-barrier domain bibs: (merged entries by
    key, the parsed result)."""
    w = ctx.workdir
    merged = w / "literature-all.bib"
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "dedupe_bib.py"), str(merged), "--evidence-report",
         str(w / J / "evidence_report.json"),
         str(w / "literature-domain-1.bib"), str(w / "literature-domain-2.bib")],
        cwd=str(w), capture_output=True, text=True)
    parsed = pipeline_parse.parse_dedupe(proc.returncode, proc.stdout, proc.stderr)
    assert parsed["status"] == "ok", proc.stdout + proc.stderr
    return {e["key"]: e["fields"] for e in st.read_bib_entries(merged)}, parsed, proc.stdout


def _entry(w, n, key):
    return next(e["fields"] for e in st.read_bib_entries(w / f"literature-domain-{n}.bib")
                if e["key"] == key)


def _flat(note):
    return _NEWLINE_RUN_RE.sub(" ", note).strip()


def _verified_review(tmp_path, monkeypatch, **runner):
    """The module's two Verify'd domains (Frankfurt in both), before any bib."""
    ws = tmp_path / "ws"
    w = ws / "reviews" / "topic"
    (w / J).mkdir(parents=True)
    wj(w, f"{P}/plan.json", {"domains": [
        {"n": n, "name": NAMES[n], "focus": "f", "key_questions": []} for n in (1, 2)]})
    cap = fetch_web.build_record_from_response(URL, URL, 200, "text/html", HTML)
    wj(w, f"{R}/captures-1/luck.json", cap)
    s2f = f"{J}/s2_1_main.json"
    _find(w, 1, [{"file": s2f, "record": "P1", "stage": "s2", "why": "x"},
                 {"stage": "web", "url": URL, "capture": "luck.json", "why": "x"}],
          ["Semantic Scholar"])
    _find(w, 2, [{"file": f"{J}/s2_2_main.json", "record": "P1", "stage": "s2", "why": "x"},
                 {"file": f"{J}/s2_2_main.json", "record": "P2", "stage": "s2", "why": "x"}],
          ["Semantic Scholar", "CrossRef"])
    fake = lookups()
    for n in (1, 2):
        assert rv.verify_domain(w, n, until=None, lookups=fake)["status"] == "ok"
    return st.Ctx(workdir=w, workspace=ws, name="topic", store=ps.Store(w), scripts=SCRIPTS,
                  run=SharedRunner(ws, monkeypatch, **runner))


@pytest.mark.parametrize("case", ["symmetric", "asymmetric_abstract_and_pages_strip"])
def test_shared_work_keeps_the_whole_note(tmp_path, monkeypatch, case):
    runner = {}
    if case != "symmetric":
        contra = tmp_path / "contra"
        frank = cr("Freedom of the Will and the Concept of a Person", 1971,
                   family="Frankfurt", given="Harry G.", doi=FRANKFURT_DOI,
                   container="The Journal of Philosophy")
        frank.update(volume="68", issue="1", page="5-21")
        wj(contra, "crossref_frankfurt.json", {"status": "success", "source": "crossref",
                                               "query": FRANKFURT_DOI, "results": [frank],
                                               "count": 1, "errors": []})
        runner = {"abstracts": {1: {FRANKFURT_DOI}}, "contra": contra}
    ctx = _verified_review(tmp_path, monkeypatch, **runner)
    w = ctx.workdir
    works, anns, builds, cleans = _shared_bibs(ctx)
    work = next(x for x in works["works"] if x["fields"].get("doi") == FRANKFURT_DOI)
    key = work["key"]
    assert {m["domain"] for m in work["members"]} == {1, 2}
    e1, e2 = _entry(w, 1, key), _entry(w, 2, key)
    if case == "symmetric":
        assert ("abstract" in e1) and ("abstract" in e2) and e1["pages"] == e2["pages"]
    else:                               # the asymmetry happened before the note is asserted
        assert "abstract" in e1 and "abstract" not in e2
        assert e1["pages"] == "5-20" and "pages" not in e2
        assert "pages=5-20" in cleans[2]["summary"]["cleaned_entries"][key]
    # a work with an abstract is not described: the note holds only the domains' parts
    whole = ("Domain 1 (Free will): POSITION: Views 1 COMMENT: Comment on "
             "frankfurt1971freedom in domain 1. Domain 2 (Moral luck): POSITION: Views 2 "
             "COMMENT: Comment on frankfurt1971freedom in domain 2.")
    assert e1["note"] == e2["note"] == whole
    # a work with nothing to say reaches the bib, the barrier and Build without a note
    silent = next(x["key"] for x in works["works"] if x["fields"]["title"] == SILENT_TITLE)
    assert "note" not in _entry(w, 2, silent)
    report = _barrier(ctx, monkeypatch)
    assert report["status"] == "complete", report.get("degraded_by") or report
    merged, parsed, _out = _build_dedupe(ctx)
    assert merged[key]["note"] == whole
    assert parsed["key_remaps"] == []
    assert silent in merged and "note" not in merged[silent]
    if case != "symmetric":            # Build kept the copy with the abstract
        assert "abstract" in merged[key]


ABS_A = ("Jones argues that luck in outcomes leaves agency intact, because agency is "
         "a matter of the control an agent exercises over the shape of her choices.")
ABS_B = ("A second abstract under the same title, which the metadata of another "
         "record attaches to a different DOI, as the search sources reported it.")


def _record(n, key, fields, *, abstract, raw=None):
    return {"key": key, "outcome": "matched", "detail": "", "entry_type": "article",
            "fields": fields, "field_sources": {k: "crossref" for k in fields},
            "abstract": abstract,
            "abstract_sha256": hashlib.sha256(abstract.encode("utf-8")).hexdigest(),
            "abstract_source": "s2", "capture_sha256": None, "pointers": [],
            "web": None, "raw": raw or {}}


def _handmade(tmp_path, monkeypatch, records, crossref, **runner):
    """Two domains from hand-written verified files. `crossref`: {(n, local):
    CrossRef record} written as Verify's raw file of that record."""
    ws = tmp_path / "ws"
    w = ws / "reviews" / "topic"
    (w / J).mkdir(parents=True)
    wj(w, f"{P}/plan.json", {"domains": [
        {"n": n, "name": NAMES[n], "focus": "f", "key_questions": []} for n in (1, 2)]})
    for n in (1, 2):
        recs = []
        for rec in records[n]:
            cr_rec = crossref.get((n, rec["key"]))
            if cr_rec is not None:
                rel = f"{R}/raw-{n}/{rec['key']}-crossref.json"
                wj(w, rel, {"status": "success", "source": "crossref", "query": cr_rec["doi"],
                            "results": [cr_rec], "count": 1, "errors": []})
                rec = {**rec, "raw": {"crossref": rel}}
            recs.append(rec)
        wj(w, rv.verified_rel(n), {"version": 1, "domain": n, "records": recs, "drops": []})
        wj(w, f"{R}/slugs-{n}.json", {"sep_entries": [], "iep_entries": []})
        wj(w, f"{P}/reports/find-{n}.json", {
            "candidates_path": f"{R}/candidates-{n}.json", "sources": 1,
            "source_issues": [], "gaps": [], "listed_per_search": {},
            "search_date": "2026-11-30", "search_sources": ["CrossRef"]})
    return st.Ctx(workdir=w, workspace=ws, name="topic", store=ps.Store(w), scripts=SCRIPTS,
                  run=SharedRunner(ws, monkeypatch, **runner))


LUCK = {"author": "Jones, Bob", "title": "Luck and Agency", "journal": "Ratio",
        "year": "2010"}


def test_doi_strip_after_merge_joins_two_works_at_build(tmp_path, monkeypatch):
    doi_a, doi_b = "10.1111/rati.1", "10.1111/rati.2"
    a = _record(1, "jones2010luck", {**LUCK, "doi": doi_a}, abstract=ABS_A)
    b = _record(2, "jones2010luck", {**LUCK, "doi": doi_b}, abstract=ABS_B)
    # Domain 1 also holds B (under its own local key): B is held by both
    # domains, so Merge's links list it; A only by domain 1.
    b1 = _record(1, "jones2010luckb", {**LUCK, "doi": doi_b}, abstract=ABS_B)
    ctx = _handmade(tmp_path, monkeypatch, {1: [a, b1], 2: [b]},
                    {(1, "jones2010luck"): cr("Luck and Agency", 2010, family="Jones",
                                              given="Bob", doi=doi_a, container="Ratio")},
                    abstracts={1: {doi_a}, 2: {doi_a}})
    w = ctx.workdir
    works, anns, builds, cleans = _shared_bibs(ctx)
    # Merge kept the two apart (their DOIs differ) and gave both a suffixed key.
    key_a = next(x["key"] for x in works["works"] if x["fields"]["doi"] == doi_a)
    key_b = next(x["key"] for x in works["works"] if x["fields"]["doi"] == doi_b)
    assert key_a != key_b and key_a.startswith("jones2010luck") \
        and key_b.startswith("jones2010luck")
    # The cleaner stripped B's DOI after Merge (A's CrossRef record contradicts it).
    eb_ = _entry(w, 2, key_b)
    assert "doi" not in eb_ and f"doi={doi_b}" in cleans[2]["summary"]["cleaned_entries"][key_b]
    note_a = _entry(w, 1, key_a)["note"]
    note_b = eb_["note"]
    assert note_a != note_b
    # Links, before the barrier: B is held by both final bibs, A by one.
    assert st.step_merge(ctx, 2)["status"] == "ok"
    for n in (1, 2):
        ctx.store.write_record(
            f"bib-{n}", inputs=ps.manifest(w, [rm.WORKS_REL, rb.annotations_rel(1),
                                               rb.annotations_rel(2)]),
            outputs=ps.manifest(w, [rb.bib_rel(n), *builds[n].captures]),
            result={"step_status": "ok", "final_keys": builds[n].final_keys,
                    "importance": {k["key"]: k["importance"] for k in builds[n].kept},
                    "bib_version": st.BIB_VERSION})
    assert st.step_links(ctx, 2)["status"] == "ok"
    linked = json.loads((w / rm.LINKS_REL).read_text(encoding="utf-8"))["works"]
    assert [(x["key"], x["domains"]) for x in linked] == [(key_b, [1, 2])]
    report = _barrier(ctx, monkeypatch)
    assert report["status"] == "complete", report.get("degraded_by") or report
    merged, parsed, out = _build_dedupe(ctx)
    # Build's title pass joined them: the remap names the loser, the
    # survivor (the copy with the abstract) keeps its own note, and the
    # loser's note is gone from the merged bib.
    assert parsed["key_remaps"] == [(key_b, key_a)]
    assert key_b not in merged and merged[key_a]["note"] == note_a
    assert all(note_b != f.get("note") for f in merged.values())
    # The Outline boundary: the planner is not shown the
    # loser's key. Build's survivor key_a is held by both domains (domain 2
    # under the loser's key), so it is the link.
    (item,) = st.outline_links(ctx)["works"]
    assert (item["key"], item["domains"]) == (key_a, [1, 2])
    assert item["files"] == [{"domain": 1, "key": key_a}, {"domain": 1, "key": key_b},
                             {"domain": 2, "key": key_b}]


ABS_C = ("Smith replies to Jones on luck and agency, and holds that control alone does "
         "not settle responsibility in the hard cases the debate turns on.")


def test_delivery_prints_the_bib_step_s_key_tokens_under_build_s_keys(tmp_path, monkeypatch):
    """Producer to deliverable: the bib step writes a comment and a relation
    line naming works as `[key]` and a position's Works line; Build joins
    one named work into another (a remap); the real split prints every
    token bare under the delivered key and leaves no bracketed key in any
    delivered file."""
    doi_a, doi_b = "10.1111/rati.1", "10.1111/rati.2"
    a = _record(1, "jones2010luck", {**LUCK, "doi": doi_a}, abstract=ABS_A)
    b1 = _record(1, "jones2010luckb", {**LUCK, "doi": doi_b}, abstract=ABS_B)
    c = _record(1, "smith2011reply", {"author": "Smith, Ann", "title": "A Reply on Luck",
                                      "journal": "Ratio", "year": "2011"}, abstract=ABS_C)
    b = _record(2, "jones2010luck", {**LUCK, "doi": doi_b}, abstract=ABS_B)
    ctx = _handmade(tmp_path, monkeypatch, {1: [a, b1, c], 2: [b]},
                    {(1, "jones2010luck"): cr("Luck and Agency", 2010, family="Jones",
                                              given="Bob", doi=doi_a, container="Ratio")},
                    abstracts={1: {doi_a}, 2: {doi_a}})
    w = ctx.workdir
    rm.write_merge(w, 2)
    keep = {"decision": "keep", "reason": "on topic", "importance": "High", "tags": ["t"]}
    anns = {1: {"version": 3, "domain": 1, "overview": OVERVIEW, "works": [
                {"key": "jones2010luck", **keep}, {"key": "jones2010luckb", **keep},
                {"key": "smith2011reply", **keep, "comment": "Replies to [jones2010luckb]."}],
                "positions": [{"name": "Control views", "summary": "Control settles it.",
                               "works": ["jones2010luck", "jones2010luckb", "smith2011reply"],
                               "relation": "The works here answer [jones2010luck]."}]},
            2: {"version": 3, "domain": 2, "overview": OVERVIEW, "positions": [],
                "works": [{"key": "jones2010luck", **keep}]}}
    for n, ann in anns.items():
        wj(w, rb.annotations_rel(n), ann)
    works = _describe_all(w, anns)
    key_a = next(x["key"] for x in works["works"] if x["fields"].get("doi") == doi_a)
    key_b = next(x["key"] for x in works["works"] if x["fields"].get("doi") == doi_b)
    key_c = next(x["key"] for x in works["works"] if x["fields"]["title"] == "A Reply on Luck")
    for n in (1, 2):
        built = rb.build_shared_bib(w, n)
        assert built.text_drops == [], built.text_drops
        _e, _clean, errs = st._bib_pass(ctx, n, built, set(), [],
                                        ps.sha256_file(w / rm.WORKS_REL), [])
        assert errs == [], errs
    assert _entry(w, 1, key_c)["note"] == f"POSITION: Control views COMMENT: Replies to [{key_b}]."
    report = _barrier(ctx, monkeypatch)
    assert report["status"] == "complete", report.get("degraded_by") or report
    merged, parsed, _out = _build_dedupe(ctx)
    assert parsed["key_remaps"] == [(key_b, key_a)]
    bib = w / "literature-all.bib"
    plan = w / "lit-review-plan.md"
    plan.write_text("# Plan\n", encoding="utf-8")
    proc = subprocess.run([sys.executable, str(SCRIPTS / "split_delivery.py"), str(bib),
                           "--plan", str(plan), "--remap", key_b, key_a],
                          cwd=str(w), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "SPLIT-NOTICE" not in proc.stdout
    annotated = {e["key"]: e["fields"]
                 for e in st.read_bib_entries(w / "literature-all-annotated.bib")}
    assert annotated[key_c]["note"] == f"POSITION: Control views COMMENT: Replies to {key_a}."
    notes = (w / "research-notes-all.md").read_text(encoding="utf-8")
    assert (f"- Control views: 2 works - Control settles it.\n  Works: {key_a}, {key_c}\n"
            f"  Relation: The works here answer {key_a}.") in notes
    for name in ("literature-all.bib", "literature-all-annotated.bib", "research-notes-all.md"):
        text = (w / name).read_text(encoding="utf-8")
        assert not any(f"[{k}]" in text for k in (key_a, key_b, key_c)), name

def test_noller_pair_reaches_build_as_two_entries(tmp_path, monkeypatch):
    noller = {"author": "Noller, Jörg", "journal": "Synthese", "year": "2026"}
    ej, ev = "10.1007/s11229-026-0001", "10.1007/s11229-026-0002"
    a = _record(1, "noller2026extended", {**noller, "title": "Extended Judgment", "doi": ej},
                abstract=ABS_A)
    b = _record(2, "noller2026extended", {**noller, "title": "Extended Virtues", "doi": ev},
                abstract=ABS_B)
    crs = {(1, "noller2026extended"): cr("Extended Judgment", 2026, family="Noller",
                                         given="Jörg", doi=ej, container="Synthese"),
           (2, "noller2026extended"): cr("Extended Virtues", 2026, family="Noller",
                                         given="Jörg", doi=ev, container="Synthese")}
    ctx = _handmade(tmp_path, monkeypatch, {1: [a], 2: [b]}, crs,
                    abstracts={1: {ej, ev}, 2: {ej, ev}})
    works, _anns, builds, _cleans = _shared_bibs(ctx)
    keys = sorted(x["key"] for x in works["works"])
    assert len(keys) == 2 and all(k.startswith("noller2026extended") and k != "noller2026extended"
                                  for k in keys)
    assert sorted([*builds[1].final_keys.values(), *builds[2].final_keys.values()]) == keys
    report = _barrier(ctx, monkeypatch)
    assert report["status"] == "complete", report.get("degraded_by") or report
    merged, parsed, out = _build_dedupe(ctx)
    assert sorted(merged) == keys
    assert parsed["key_remaps"] == [] and "DEDUPE-KEY-REFUSED" not in out


# ------------------------------------------------- PL-70: the id route, end to end


def test_the_bib_step_writes_each_kept_work_s_own_id_and_passes_it(review):
    """Merge's source_id reaches the sidecar under the final key; the
    sidecar is a bib-N output and enrichment is given it."""
    ctx, _verified = review
    w = ctx.workdir
    works = json.loads((w / rm.WORKS_REL).read_text(encoding="utf-8"))["works"]
    by_id = {(x["source_id"] or {}).get("id"): x["key"] for x in works}
    side = bib_build.read_source_ids(w / rb.source_ids_rel(2))
    assert side == {by_id["P1"]: {"source": "s2", "id": "P1"},
                    by_id["P2"]: {"source": "s2", "id": "P2"}}
    assert rb.source_ids_rel(2) in ctx.store.read_record("bib-2")["outputs"]
    assert ctx.store.is_current("bib-2")


class IdRunner(SharedRunner):
    """SharedRunner whose resolver hands an id lookup to the real one."""

    def _resolve(self, entry, *a, **k):
        if k.get("source_id"):
            return _REAL_RESOLVE(entry, *a, **k)
        return super()._resolve(entry, *a, **k)


def test_kept_conflict_from_verify_to_abstract_tier_by_id(tmp_path, monkeypatch):
    """A DOI-less S2 record that CrossRef contradicts (another year) is a
    kept conflict with no DOI. Merge records its S2 id, the bib step writes
    it to the sidecar, enrichment finds the abstract by that id only, and
    the barrier's live, identity-checked probe of the same id earns
    EVIDENCE-ABSTRACT."""
    import get_abstract as ga
    title = "Luck, Control and the Will"
    rec = s2("P3", title, 2001, authors=("Anna Smith",), doi=None, abstract=ABSTRACT)
    ws = tmp_path / "ws"
    w = ws / "reviews" / "topic"
    (w / J).mkdir(parents=True)
    wj(w, f"{P}/plan.json", {"domains": [
        {"n": 1, "name": "Free will", "focus": "f", "key_questions": []}]})
    wj(w, f"{J}/s2_1_main.json", {"status": "success", "source": "semantic_scholar",
                                  "query": "q", "results": [rec], "count": 1, "errors": []})
    wj(w, f"{R}/candidates-1.json", {"version": 1, "domain": 1, "candidates": [
        {"file": f"{J}/s2_1_main.json", "record": "P3", "stage": "s2", "why": "x"}]})
    wj(w, f"{R}/slugs-1.json", {"sep_entries": [], "iep_entries": []})
    wj(w, f"{P}/reports/find-1.json", {
        "candidates_path": f"{R}/candidates-1.json", "sources": 1, "source_issues": [],
        "gaps": [], "listed_per_search": {f"{J}/s2_1_main.json": 1},
        "search_date": "2026-11-30", "search_sources": ["Semantic Scholar"]})
    fake = Fake(s2={"P3": rec}, cr_search={title: cr(title, 2010, family="Smith",
                                                      given="Anna", doi="10.1/cr")})
    assert rv.verify_domain(w, 1, until=None, lookups=fake)["status"] == "ok"
    verified = json.loads((w / rv.verified_rel(1)).read_text(encoding="utf-8"))
    (vrec,) = verified["records"]
    assert vrec["outcome"] == "conflict" and "doi" not in vrec["fields"]

    probes = []

    def probe(source, id_, ctx_, *, keys):
        probes.append((source, id_))
        return "ok", ABSTRACT, bib_build.normalize("s2", rec)

    monkeypatch.setattr(ga, "probe_by_id", probe)
    for name in ("probe_s2", "probe_openalex", "probe_core"):
        monkeypatch.setattr(ga, name, lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("a DOI or title probe ran")))
    monkeypatch.setenv("S2_API_KEY", "s2-key")
    monkeypatch.setenv("CORE_API_KEY", "core-key")
    ctx = st.Ctx(workdir=w, workspace=ws, name="topic", store=ps.Store(w), scripts=SCRIPTS,
                 run=IdRunner(ws, monkeypatch, abstracts={}))
    _annotate(ctx, 1)
    assert st.step_bib(ctx, 1)["status"] == "ok"
    (key,) = ctx.store.read_record("bib-1")["result"]["final_keys"].values()
    assert bib_build.read_source_ids(w / rb.source_ids_rel(1)) == {
        key: {"source": "s2", "id": "P3"}}
    ledger = json.loads((w / rb.enrichment_ledger_rel(1)).read_text(encoding="utf-8"))
    assert ledger["entries"][key]["id_lookup"] == {"source": "s2", "id": "P3", "outcome": "ok"}
    entry = _entry(w, 1, key)
    assert "doi" not in entry and entry["abstract_source"] == "s2"

    monkeypatch.setattr(evidence_barrier.rc, "fetch_articles",
                        lambda slugs, debug=False, **k: ({}, []))
    probes.clear()
    assert evidence_barrier.execute(w, 1) == 0
    report = json.loads((w / J / "evidence_report.json").read_text(encoding="utf-8"))
    bib = "literature-domain-1.bib"
    assert report["abstract_corroboration"][bib][key]["outcome"] == "corroborated"
    assert report["abstract_corroboration"][bib][key]["by_id"] == "s2:P3"
    assert report["stamps"][bib][key] == "EVIDENCE-ABSTRACT"
    assert probes == [("s2", "P3")]


def _raw_newline(w, rel, old, new):
    """Rewrite an agent file's text so one string value holds a raw (unescaped)
    paragraph break, as the annotator wrote it in the 0.8.1 box run (PL-94)."""
    p = w / rel
    text = p.read_text(encoding="utf-8")
    assert old in text
    p.write_text(text.replace(old, new), encoding="utf-8")
    with pytest.raises(ValueError):
        json.loads(p.read_text(encoding="utf-8"))          # strict JSON refuses it


def test_a_raw_newline_in_the_annotations_file_reaches_the_bib(tmp_path, monkeypatch):
    """PL-94: every reader of the annotations file takes a raw newline inside a
    string, the bib step builds, and the notes block holds the paragraphs."""
    import pipeline
    import pipeline_summary
    import research_notes
    from stamp_evidence import split_entries
    ctx = _verified_review(tmp_path, monkeypatch)
    w = ctx.workdir
    rm.write_merge(w, 2)
    anns = {n: _annotate_v3(w, n) for n in (1, 2)}
    _raw_newline(w, rb.annotations_rel(1), '"DOMAIN_OVERVIEW": "Overview."',
                 '"DOMAIN_OVERVIEW": "Overview.\n\nA second paragraph."')
    for read in (pipeline._read_json, st._read_json_dict, pipeline_summary._read_json):
        got = read(w / rb.annotations_rel(1))
        assert isinstance(got, dict) and "A second paragraph." in json.dumps(got)
    assert rb.validate_domain_annotations(pipeline._read_json(w / rb.annotations_rel(1)),
                                          pipeline._read_json(w / rm.slice_rel(1))) == []
    anns[1] = pipeline._read_json(w / rb.annotations_rel(1))
    _describe_all(w, anns)
    built = rb.build_shared_bib(w, 1)
    generation = ps.sha256_file(w / rm.WORKS_REL)
    _enrich, _clean, errs = st._bib_pass(ctx, 1, built, set(), [], generation, [])
    assert errs == [], errs
    notes = research_notes.parse_block(next(
        c for c in split_entries((w / rb.bib_rel(1)).read_text(encoding="utf-8"))
        if research_notes.is_research_block(c)))
    assert dict(notes.sections)["DOMAIN_OVERVIEW"] == "Overview.\n\nA second paragraph."


def test_a_raw_newline_in_an_agent_report_is_read(tmp_path):
    """PL-94: an agent's report file is read with the same loader."""
    import pipeline_briefs
    store = ps.Store(tmp_path)
    path = pipeline_briefs.report_path(store, "annotate-1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"status": "ok", "summary": "one\n\ntwo"}', encoding="utf-8")
    data, why = pipeline_briefs.load_report(store, "annotate-1")
    assert why is None and data["summary"] == "one\n\ntwo"


def test_a_raw_newline_in_the_finder_s_candidates_file_reaches_verify(tmp_path):
    """PL-94: the finder's candidates file, accepted by the pipeline's lenient
    reader, must not then crash Verify's own read."""
    p = tmp_path / "cands.json"
    p.write_text('{"candidates": [{"stage": "s2", "why": "a\n\nb"}]}', encoding="utf-8")
    assert rv._read_json(p)["candidates"][0]["why"] == "a\n\nb"
