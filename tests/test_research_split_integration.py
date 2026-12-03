"""Find's files -> Verify -> Annotate's file -> the bib step -> the barrier
-> dedupe (PL-43). The real metadata_cleaner and dedupe_bib run as
subprocesses; Verify's lookups, enrichment's lookups and the barrier's
network passes are faked. No network."""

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

import enrich_bibliography as eb  # noqa: E402
import evidence_barrier  # noqa: E402
import fetch_web  # noqa: E402
import pipeline_steps as st  # noqa: E402
import pipeline_store as ps  # noqa: E402
import research_verify as rv  # noqa: E402

from test_research_verify import Fake, cr, s2  # noqa: E402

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
    w = ctx.workdir
    v = json.loads((w / rv.verified_rel(n)).read_text(encoding="utf-8"))
    works = []
    for rec in v["records"]:
        work = {"key": rec["key"], "decision": "keep", "reason": "on topic",
                "note": "CORE ARGUMENT: x. RELEVANCE: y. POSITION: z.",
                "importance": "High", "tags": ["free-will"],
                "basis_sha256": rec["abstract_sha256"] or rec["capture_sha256"]}
        if rec["web"]:
            work["web_span"] = [SPAN]
        works.append(work)
    ov = {"DOMAIN_OVERVIEW": "Overview.", "KEY_POSITIONS": "- A: b.",
          "NOTABLE_GAPS": "Gaps.", "SYNTHESIS_GUIDANCE": "Guide.",
          "RELEVANCE_TO_PROJECT": "Relevant."}
    wj(w, f"{R}/annotations-{n}.json", {"version": 1, "domain": n, "works": works,
                                        "overview": ov})
    rels = [rv.verified_rel(n), f"{R}/annotations-{n}.json"]
    caps = w / R / f"captures-{n}"
    if caps.is_dir():
        rels += [f"{R}/captures-{n}/{p.name}" for p in caps.iterdir()]
    ctx.store.write_record(f"annotate-{n}", inputs=ps.manifest(w, rels), outputs={},
                           result={"step_status": "ok"})
    return v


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
            stats = eb.enrich_bibliography(Path(argv[1]), None, "", "", "")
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
             "bib": lambda c, a: st.step_bib(c, a["n_domains"],
                                             current=lambda n: pl.bib_current(c, n))}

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
    s = worker()                                      # verify runs, then the annotator
    assert s["action"]["units"] == ["annotate-1"]
    settle(lambda unit, attempt: annotator(w, unit, attempt))
    s = worker()                                      # bib: one entry, thin: broaden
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
    wj(w, f"{R}/annotations-1.json", ann)
    ctx.store.write_record("annotate-1", inputs=ps.manifest(w, [rv.verified_rel(1),
                                                                 f"{R}/annotations-1.json"]),
                           outputs={}, result={"step_status": "ok"})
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
