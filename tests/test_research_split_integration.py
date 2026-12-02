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
