"""Shared helpers for the pipeline state-machine tests (not a test module).

A review folder in tmp, fake agents that write what each agent role writes
(using the real report shapes), and fake deterministic steps that write the
records the real steps write, so ``gather_facts`` reads them as it reads
real ones. No real script runs.
"""

from __future__ import annotations

import hashlib
import json
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "skills" / "literature-review" / "scripts"
for _p in (str(SCRIPTS), str(ROOT / "hooks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bib_build  # noqa: E402
import pipeline as pl  # noqa: E402
import pipeline_briefs as pb  # noqa: E402, F401 (re-exported to the tests)
import pipeline_finish as fin  # noqa: E402
import pipeline_steps as st  # noqa: E402
import pipeline_store as ps  # noqa: E402
import pipeline_worker as pw  # noqa: E402
import research_describe as rd  # noqa: E402

RESEARCH = "intermediate_files/research"
JSON_DIR = "intermediate_files/json"
OVERVIEW = {"DOMAIN_OVERVIEW": "Overview.",
            "NOTABLE_GAPS": "Gaps.", "SYNTHESIS_GUIDANCE": "Guide.",
            "RELEVANCE_TO_PROJECT": "Relevant."}
NAME = "autonomy-ai"
TOPIC = "Cognitive autonomy and AI"
PIPE = ps.PIPELINE_DIR


def make_review(tmp_path: Path, name: str = NAME, topic: str = TOPIC):
    ws = tmp_path / "ws"
    w = ws / "reviews" / name
    w.mkdir(parents=True)
    run = pl.init_run(w, ws, name, topic=topic)
    return w, ws, run


def fake_ctx(w: Path, ws: Path, name: str = NAME, calls: list | None = None):
    calls = calls if calls is not None else []

    def run(step, argv):
        calls.append(step)
        return 0, "", ""
    return st.Ctx(workdir=w, workspace=ws, name=name, store=ps.Store(w), scripts=SCRIPTS,
                  run=run, run_tool=run)


def state(w: Path) -> dict:
    return ps.Store(w).load_state()


def journal(w: Path) -> list[dict]:
    path = w / PIPE / "journal.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_json(path: Path, obj) -> None:
    write(path, json.dumps(obj, indent=2))


def report(w: Path, unit: str, data: dict) -> None:
    write_json(w / PIPE / "reports" / f"{unit}.json", data)


# ------------------------------------------------------------- fake agents


def bib_text(n: int, entries: int) -> str:
    out = []
    for i in range(1, entries + 1):
        out.append(f"@book{{author{n}x{i}2020,\n  author = {{Author{n}x{i}, Ann}},\n"
                   f"  title = {{Work {i} of domain {n}}},\n  publisher = {{Press}},\n"
                   f"  year = {{2020}}\n}}\n")
    return "\n".join(out)


def planner(w, attempt, domains=2):
    md = ["# Plan", "", "## Literature Review Domains", ""]
    plan = {"domains": []}
    for n in range(1, domains + 1):
        md += [f"### Domain {n}: Topic {n}", "", f"Focus {n}.", ""]
        plan["domains"].append({"n": n, "name": f"Topic {n}", "focus": f"Focus {n}",
                                "key_questions": [f"Question {n}?"]})
    write(w / "lit-review-plan.md", "\n".join(md))
    write_json(w / PIPE / "plan.json", plan)
    report(w, "plan", {"attempt": attempt, "plan_path": str(w / "lit-review-plan.md"),
                       "domains": domains})


def entries_text(keys, importance=None) -> str:
    """A domain bib holding one @book per key, each with a tag and its
    importance (``importance``: key -> level, default ``High``)."""
    importance = importance or {}
    return "\n".join(f"@book{{{k},\n  author = {{Author, Ann}},\n  title = {{Work {k}}},\n"
                     f"  publisher = {{Press}},\n  year = {{2020}},\n"
                     f"  keywords = {{autonomy, {importance.get(k, 'High')}}}\n}}\n"
                     for k in keys)


def finder(w, unit, attempt, works=6, issues=()):
    """The finder's files: one search output, a candidates file pointing at
    each of its ``works`` records (ids carry the attempt, so two rounds
    point at different works), the slug file and the report."""
    n = int(unit.split("-")[1])
    out = f"{JSON_DIR}/s2_{n}_{attempt}.json"
    rows = [{"paperId": f"P{n}-{attempt}-{i}", "title": f"Work {i} of {attempt}",
             "year": 2020, "authors": [{"name": f"Ann Author{n}x{i}"}]}
            for i in range(1, works + 1)]
    write_json(w / out, {"status": "success", "source": "semantic_scholar", "query": "q",
                         "results": rows, "count": len(rows), "errors": []})
    cands = [{"file": out, "record": r["paperId"], "stage": "academic", "why": "on topic"}
             for r in rows]
    cpath = w / RESEARCH / f"candidates-{n}.json"
    write_json(cpath, {"version": 1, "domain": n, "candidates": cands})
    write_json(w / RESEARCH / f"slugs-{n}.json", {"sep_entries": [], "iep_entries": []})
    report(w, unit, {"attempt": attempt, "candidates_path": str(cpath), "sources": len(cands),
                     "source_issues": list(issues), "gaps": [f"Stage 4: none for {n}"],
                     "listed_per_search": {out: len(rows)}, "search_date": "2026-12-01",
                     "search_sources": ["Semantic Scholar"]})


def annotator(w, unit, attempt, drop=()):
    """Keep every record of the domain's works slice (but the keys in
    ``drop``), High, with one position group holding the first kept work
    and, when the slice has a second record, a comment on the first kept work
    naming it by token (annotations v3)."""
    n = int(unit.split("-")[1])
    slice_ = json.loads((w / RESEARCH / f"works-{n}.json").read_text(encoding="utf-8"))
    works = []
    for rec in slice_["records"]:
        if rec["key"] in drop:
            works.append({"key": rec["key"], "decision": "drop", "reason": "off topic"})
            continue
        works.append({"key": rec["key"], "decision": "keep", "reason": "on topic",
                      "importance": "High", "tags": ["autonomy"]})
    kept_keys = [x["key"] for x in works if x["decision"] == "keep"]
    others = [r["key"] for r in slice_["records"] if kept_keys and r["key"] != kept_keys[0]]
    if kept_keys and others:
        works[[x["key"] for x in works].index(kept_keys[0])]["comment"] = (
            f"Answered by [{others[0]}] on the domain's first question.")
    positions = [{"name": "Autonomy views", "summary": "Autonomy is self-rule.",
                  "works": kept_keys[:1]}] if kept_keys else []
    apath = w / RESEARCH / f"annotations-{n}.json"
    write_json(apath, {"version": 3, "domain": n, "works": works, "positions": positions,
                       "overview": dict(OVERVIEW)})
    kept = sum(1 for x in works if x["decision"] == "keep")
    report(w, unit, {"attempt": attempt, "annotations_path": str(apath), "kept": kept,
                     "dropped": len(works) - kept})


WEB_TEXT = ("The extended mind thesis says that cognition can reach beyond the skull "
            "into notebooks and phones, and this page argues for it at some length.")
WEB_SPAN = "cognition can reach beyond the skull into notebooks and phones"


def describer(w, unit, attempt, *, abstain=(), skip=(), manifest_sha=None):
    """Describe every work of the batch's manifest (``abstain``: ids that
    abstain; ``skip``: ids left out), then the report. ``manifest_sha``
    overrides the hash the files name."""
    k = int(unit.split("-")[1])
    path = w / rd.manifest_rel(k)
    man = json.loads(path.read_text(encoding="utf-8"))
    sha = manifest_sha or hashlib.sha256(path.read_bytes()).hexdigest()
    works = []
    for e in man["works"]:
        if e["id"] in skip:
            continue
        out = e["id"] in abstain
        works.append({"id": e["id"], "abstained": out,
                      "note": None if out else "The work argues that autonomy matters.",
                      "web_span": [] if out or not e.get("web") else [WEB_SPAN], "fill": {}})
    opath = w / rd.output_rel(k)
    write_json(opath, {"version": 1, "batch": k, "manifest_sha256": sha, "works": works})
    report(w, unit, {"attempt": attempt, "output_path": str(opath), "manifest_sha256": sha})


def synthesis_planner(w, attempt, sections=2, domains=2, works=None):
    """The outline and its side file: section n draws on domain min(n,
    domains)'s bib and lists ``works[n]`` (default: the first key of that
    bib, or none while it has none)."""
    md = ["# Outline", ""]
    outline = {"sections": []}
    for n in range(1, sections + 1):
        heading = f"## Section {n}: Theme {n}"
        md += [heading, "", f"Notes {n}.", ""]
        bib = f"literature-domain-{min(n, domains)}.bib"
        if works is not None:
            listed = list(works.get(n, []))
        else:
            path = w / bib
            listed = [e["key"] for e in st.read_bib_entries(path)][:1] if path.is_file() else []
        outline["sections"].append({"n": n, "heading": heading, "bib_files": [bib],
                                    "works": listed})
    write(w / "synthesis-outline.md", "\n".join(md))
    write_json(w / PIPE / "outline.json", outline)
    report(w, "outline", {"attempt": attempt, "outline_path": str(w / "synthesis-outline.md"),
                          "sections": sections})


def writer(w, unit, attempt, *, cite=True, support=True, heading=None):
    n = int(unit.split("-")[1])
    heading = heading or f"## Section {n}: Theme {n}"
    body = "Author1x1 (2020) argues a point." if cite else "A plain sentence."
    section = w / f"synthesis-section-{n}.md"
    write(section, f"{heading}\n\n{body}\n")
    lines = ['author1x1 | title | "Work 1"'] if support else []
    report(w, unit, {"attempt": attempt, "section_path": str(section),
                     "claims_checked": len(lines), "support_lines": lines,
                     "unsupported_cut": [], "narrowed": []})


def assembler(w, unit, attempt, *, fixed=(), left=(), waived=()):
    report(w, unit, {"attempt": attempt, "fixed": list(fixed), "left": list(left),
                     "waived": list(waived), "bib_edits": [], "retracted_status": []})


def default_agents(**over):
    """unit prefix -> callable(w, unit, attempt). A callable may do nothing
    (an agent that died)."""
    agents = {
        "plan": lambda w, u, a: planner(w, a),
        "find": lambda w, u, a: finder(w, u, a),
        "annotate": lambda w, u, a: annotator(w, u, a),
        "describe": lambda w, u, a: describer(w, u, a),
        "outline": lambda w, u, a: synthesis_planner(w, a),
        "write": lambda w, u, a: writer(w, u, a),
        "assemble": lambda w, u, a: assembler(w, u, a),
    }
    agents.update(over)
    return agents


def play(w: Path, agents: dict) -> int:
    """Run the fake agents of the current action; return its id."""
    action = state(w)["action"]
    for unit in action["units"]:
        agents[unit.split("-")[0]](w, unit, action["attempts"][unit])
    return action["id"]


# -------------------------------------------------------------- fake steps


def _ok(blocking=()):
    return {"status": "ok" if not blocking else "blocked", "blocking": list(blocking), "lines": {}}


class FakeSteps:
    """Deterministic steps that write the records the real steps write.

    ``blocking`` is the set of findings the fake check reports while the
    review text does not contain ``fixed_marker``; set ``never_fix`` and the
    fake assembler's edits change nothing. ``same`` maps ``(n, i)`` to ``(m,
    j)``: domain n's i-th verified record is domain m's j-th work (its
    author, title and abstract), so Merge joins the two into one shared
    work. ``web`` is a set of ``(n, i)``: domain n's i-th verified record is a
    web work with a verbatim capture on disk (``WEB_TEXT``) and no abstract
    (it keeps the local key ``author<n>x<i>2020``). Default: the sixth record
    of every domain, so Describe has work to do; ``web=()`` gives a review of
    works with abstracts only."""

    def __init__(self, blocking=(), fixed_marker="FIXED", fail=None, same=None, web=None):
        self.calls: list[str] = []
        self.blocking = list(blocking)
        self.fixed_marker = fixed_marker
        self.fail = dict(fail or {})        # step -> StepResult to return instead
        self.verify_drops: dict = {}         # domain -> verified-<n>.json drops
        self.bib_drops: dict = {}            # domain -> bib-<n> result drops
        self.importance: dict = {}           # final key -> its level (default High)
        self.same: dict = dict(same or {})   # (n, i) -> (m, j): one shared work
        self.web: set = {(n, 6) for n in range(1, 10)} if web is None else set(web)

    def table(self) -> dict:
        return {name: self._make(name) for name in pl.RUN_STEPS}

    def _make(self, name):
        def step(ctx, args):
            self.calls.append(name)
            if name in self.fail:
                res = self.fail[name]
                ctx.store.write_record(name, inputs={}, outputs={},
                                       result={"step_status": res["status"],
                                               "blocking": res["blocking"]})
                return res
            return getattr(self, f"_{name}")(ctx, args)
        return step

    def _verify(self, ctx, a):
        """verify-<n> for each domain whose find is current: one matched
        record per candidate pointer of every round (Verify's union), keys
        ``author<n>x<i>2020``."""
        w = ctx.workdir
        rv = st._research_verify(ctx)
        progress, recorded = 0, []
        for n in range(1, a["n_domains"] + 1):
            if not ctx.store.is_current(f"find-{n}") or st.verify_current(ctx, n):
                continue
            records = []
            for i, (_pkey, c) in enumerate(rv.load_candidates(w, n), 1):
                m, j = self.same.get((n, i), (n, i))
                if (n, i) in self.web:
                    records.append(self._web_record(w, n, i, c, f"author{n}x{i}2020"))
                    continue
                abstract = f"Abstract of work {j} of domain {m}."
                records.append({
                    "key": f"author{n}x{i}2020", "outcome": "matched", "detail": "fake",
                    "entry_type": "book",
                    "fields": {"author": f"Author{m}x{j}, Ann", "title": f"Work {j} of {m}",
                               "publisher": "Press", "year": "2020"},
                    "field_sources": {}, "abstract": abstract,
                    "abstract_sha256": hashlib.sha256(abstract.encode("utf-8")).hexdigest(),
                    "abstract_source": "s2", "capture_sha256": None, "pointers": [c],
                    "web": None, "raw": {}})
            vrel = f"{RESEARCH}/verified-{n}.json"
            write_json(w / vrel, {"version": 1, "domain": n, "records": records,
                                  "drops": self.verify_drops.get(n, [])})
            ctx.store.write_record(f"verify-{n}", inputs=ps.manifest(w, rv.domain_inputs(w, n)),
                                   outputs=ps.manifest(w, [vrel]),
                                   result={"step_status": "ok", "blocking": [],
                                           "verify_version": rv.VERIFY_VERSION,
                                           "records": len(records), "drops": 0})
            progress += len(records)
            recorded.append(n)
        ctx.store.write_record("verify", inputs={}, outputs={}, result={
            "step_status": "ok", "blocking": [], "progress": progress, "pending": [],
            "recorded": recorded})
        return _ok()

    def _web_record(self, w, n, i, pointer, key):
        """Verify's record of a web work: a verbatim script capture written
        under ``captures-<n>/`` (complete metadata, so nothing is missing)."""
        name = f"web{i}.json"
        rel = f"{RESEARCH}/captures-{n}/{name}"
        url = f"https://example.org/{n}/{i}"
        meta = {"title": f"Page {i} of {n}", "authors": ["Pat Page"], "date": "2024"}
        write_json(w / rel, {"url": url, "final_url": url, "retrieved_at": "2026-12-01",
                             "content_type": "text/html", "title": meta["title"],
                             "text": WEB_TEXT, "provenance": "script", "http_status": 200,
                             "meta": meta})
        fields = bib_build.web_fields(meta, {}, url=url)
        return {"key": key, "outcome": "source_only", "detail": "web capture metadata",
                "entry_type": "misc", "fields": fields,
                "field_sources": {k: "web" for k in fields},
                "abstract": None, "abstract_sha256": None, "abstract_source": None,
                "capture_sha256": ps.sha256_file(w / rel), "pointers": [pointer],
                "web": {"url": url, "capture": name, "meta": meta},
                "missing": [], "raw": {}, "cited_by": None, "cited_by_as_of": None}

    def _merge(self, ctx, a):
        """The real Merge (in process, no network)."""
        return st.step_merge(ctx, a["n_domains"])

    def _links(self, ctx, a):
        """The real links step, with the pipeline's own bib rule."""
        return st.step_links(ctx, a["n_domains"], current=lambda n: pl.bib_current(ctx, n))

    def _bib(self, ctx, a):
        """bib-<n> (``bib_version`` ``BIB_VERSION``) for each domain whose bib is not
        current once every annotate is (the pipeline's own rules): the works
        the domain keeps as entries under Merge's keys, and a cleaning ledger
        bound to the bib. Binds works.json and every annotations file, as
        the shared build does."""
        w = ctx.workdir
        recorded = []
        domains = range(1, a["n_domains"] + 1)
        every = all(pl.annotate_current(ctx, m) for m in domains)
        works = json.loads((w / RESEARCH / "works.json").read_text(encoding="utf-8")) \
            if every else {"works": []}
        key_of = {(m["domain"], m["local"]): wk["key"] for wk in works["works"]
                  for m in wk["members"]}
        for n in domains:
            if not every or pl.bib_current(ctx, n):
                continue
            ann = json.loads((w / RESEARCH / f"annotations-{n}.json").read_text(encoding="utf-8"))
            final: dict = {}
            for x in ann["works"]:
                if x["decision"] == "keep" and key_of[(n, x["key"])] not in final.values():
                    final[x["key"]] = key_of[(n, x["key"])]
            keys = list(final.values())
            bib = f"literature-domain-{n}.bib"
            write(w / bib, entries_text(keys, self.importance))
            ledger = f"{JSON_DIR}/cleaning_ledger-literature-domain-{n}.json"
            write_json(w / ledger, {"bib_sha256": ps.sha256_file(w / bib)})
            ins = [f"{RESEARCH}/works.json",
                   *(f"{RESEARCH}/annotations-{m}.json" for m in domains)]
            ctx.store.write_record(f"bib-{n}", inputs=ps.manifest(w, ins),
                                   outputs=ps.manifest(w, [bib, ledger]),
                                   result={"step_status": "ok", "blocking": [],
                                           "bib_version": st.BIB_VERSION,
                                           "entries": len(keys), "final_keys": final,
                                           "importance": {k: self.importance.get(k, "High")
                                                          for k in keys},
                                           "aliases": {},
                                           "drops": self.bib_drops.get(n, [])})
            recorded.append(n)
        ctx.store.write_record("bib", inputs={}, outputs={},
                               result={"step_status": "ok", "blocking": [], "recorded": recorded})
        return _ok()

    def _gaps(self, ctx, a):
        ctx.store.write_record("gaps", inputs={}, outputs={}, result={"step_status": "ok"})
        return _ok()

    def _barrier(self, ctx, a):
        w = ctx.workdir
        outs = []
        for n in range(1, a["n_domains"] + 1):          # the barrier stamps the bibs
            bib = w / f"literature-domain-{n}.bib"
            bib.write_text(bib.read_text(encoding="utf-8") + "\n% stamped\n", encoding="utf-8")
            ledger = w / JSON_DIR / f"cleaning_ledger-literature-domain-{n}.json"
            if ledger.is_file():                         # ... and re-points the ledgers
                write_json(ledger, {"bib_sha256": ps.sha256_file(bib)})
            outs += [f"literature-domain-{n}.bib",
                     f"{JSON_DIR}/cleaning_ledger-literature-domain-{n}.json"]
        write_json(w / st.EVIDENCE_REPORT_PATH, {"status": "complete"})
        # The id route's inputs, as the real step binds them (PL-70).
        ctx.store.write_record("barrier",
                               inputs=ps.manifest(w, st.barrier_id_inputs(ctx, a["n_domains"])),
                               outputs=ps.manifest(w, outs),
                               result={"step_status": "ok", "blocking": []})
        return _ok()

    def _overrides(self, ctx, a):
        write(ctx.workdir / st.OVERRIDES_PATH, "")
        ctx.store.write_record("overrides", inputs={}, outputs={}, result={"step_status": "ok"})
        return _ok()

    def _build(self, ctx, a):
        w = ctx.workdir
        text = "\n".join((w / f"synthesis-section-{n}.md").read_text(encoding="utf-8")
                         for n in range(1, 10) if (w / f"synthesis-section-{n}.md").is_file())
        write(w / f"literature-review-{ctx.name}.md", f"# {a['title']}\n\n{text}")
        write(w / f"literature-{ctx.name}.bib", bib_text(1, 6))
        ctx.store.write_record("build", inputs={}, outputs={}, result={"step_status": "ok"})
        return _ok()

    def _refs(self, ctx, a):
        w = ctx.workdir
        review = w / f"literature-review-{ctx.name}.md"
        text = review.read_text(encoding="utf-8")
        if "## References" not in text:
            review.write_text(text + "\n## References\n", encoding="utf-8")
        ctx.store.write_record("refs", inputs=ps.manifest(w, [f"literature-{ctx.name}.bib"]),
                               outputs=ps.manifest(w, [review.name]),
                               result={"step_status": "ok", "round": a["n"]})
        return _ok()

    def _check(self, ctx, a):
        w = ctx.workdir
        inputs = st.check_inputs(ctx)
        text = (w / f"literature-review-{ctx.name}.md").read_text(encoding="utf-8")
        blocking = [] if self.fixed_marker in text else list(self.blocking)
        status = "blocked" if blocking else "ok"
        ctx.store.write_record("check", inputs=inputs, outputs={}, result={
            "step_status": status, "blocking": blocking, "round": a["n"],
            "checker_digest": st.checker_digest(ctx)})
        return {"status": status, "blocking": blocking, "lines": {}}

    def _flagged(self, ctx, name):
        ctx.store.write_record(name, inputs={}, outputs={}, result={"step_status": "ok"})
        return _ok()

    def _split(self, ctx, a):
        return self._flagged(ctx, "split")

    def _cleanup(self, ctx, a):
        w = ctx.workdir
        for rel in ("task-progress.md", "lit-review-plan.md"):
            if (w / rel).is_file():
                (w / "intermediate_files").mkdir(exist_ok=True)
                (w / rel).replace(w / "intermediate_files" / rel)
        return self._flagged(ctx, "cleanup")

    def _render(self, ctx, a):
        return self._flagged(ctx, "render")

    def _summary(self, ctx, a):
        return fin.step_summary(ctx, outcome="ready", reason=None)


# ------------------------------------------------------- inline worker


def inline_ensure(w: Path, ws: Path, steps: FakeSteps, *, background=False, threads=None,
                  ctx_factory=None):
    """An ``ensure_worker`` substitute that runs the worker in-process:
    inline (synchronously) or in a thread. It follows the real protocol: it
    checks the worker lock under the state lock, and in the thread case
    waits until the worker holds its lock before it releases the state lock.
    ``ctx_factory()`` gives the worker's context (default ``fake_ctx``)."""
    starts = []
    make = ctx_factory or (lambda: fake_ctx(w, ws))

    def ensure(workdir, argv, *, cwd, store, env=None, log_path=None, may_spawn=None):
        run_id = argv[argv.index("--run") + 1]
        with store.state_lock():
            if pw.worker_running(workdir):
                return "running"
            if may_spawn is not None and not may_spawn(store.load_state()):
                return "refused"
            starts.append(run_id)
            if not background:
                pass
            else:
                t = threading.Thread(target=pl.run_worker,
                                     args=(make(), run_id),
                                     kwargs={"steps": steps.table()}, daemon=True)
                t.start()
                if threads is not None:
                    threads.append(t)
                pw.wait_for(lambda: pw.worker_running(workdir) or not t.is_alive(),
                            timeout=10, poll=0.01)
                return "started"
        pl.run_worker(make(), run_id, steps=steps.table())
        return "started"

    ensure.starts = starts
    return ensure


# ------------------------------------------- real steps, simulated scripts

FIX = Path(__file__).parent / "fixtures" / "pipeline"


def fixture(case: str) -> tuple[str, str]:
    """(stdout, stderr) of a captured fixture pair; a missing half is ""."""
    out_p, err_p = FIX / f"{case}.out.txt", FIX / f"{case}.err.txt"
    assert out_p.exists() or err_p.exists(), case
    return (out_p.read_text(encoding="utf-8") if out_p.exists() else "",
            err_p.read_text(encoding="utf-8") if err_p.exists() else "")


def answer(case: str, rc: int = 0):
    """A ScriptSim answer: ``text -> (rc, out, err)`` from a fixture."""
    out, err = fixture(case)
    return lambda text: (rc, out, err)


class ScriptSim:
    """An injected ``ctx.run`` / ``ctx.run_tool`` for the REAL step
    functions: each wrapped script answers with captured output (the Task 2
    fixtures or the same shapes) and does to the folder what the script
    does: the gap pass writes its report, the barrier the evidence report,
    assemble the review, dedupe the merged bib, the References step its
    section, the split its files (backup first, the track record last).
    Lint, the evidence checker and the quotation gate answer from the
    review's current text (``lint``, ``evidence``, ``quotes``:
    ``text -> (rc, out, err)``), so an assembler's edit can change them.
    Raw streams are saved as the real runner saves them."""

    def __init__(self, w: Path, name: str = NAME):
        self.w, self.name = w, name
        self.calls: list[tuple[str, str]] = []
        self.argvs: list[list[str]] = []
        self.lint = lambda text: (0, "", "")
        self.evidence = answer("check_evidence_clean")
        self.quotes = answer("quotes_clean")
        self.dedupe_answer = None          # (out, err) instead of "No duplicates found"
        self.verify = answer("verify_found")
        self.before = {}                   # script name -> callable(argv), run first
        self.track_suffix = b""            # the split's track record = merged bib + this

    def review_text(self) -> str:
        try:
            return (self.w / f"literature-review-{self.name}.md").read_text(encoding="utf-8")
        except OSError:
            return ""

    def __call__(self, step, argv):
        argv = [str(a) for a in argv]
        script = Path(argv[0]).name
        self.calls.append((step, script))
        self.argvs.append(argv)
        if script in self.before:
            self.before[script](argv)
        handler = {
            "acquire_fulltext.py": self._gaps, "evidence_barrier.py": self._barrier,
            "assemble_review.py": self._assemble, "normalize_headings.py": self._headings,
            "dedupe_bib.py": self._dedupe, "verify_paper.py": lambda a: self.verify(""),
            "generate_bibliography.py": self._refs,
            "lint_md.py": lambda a: self.lint(self.review_text()),
            "check_evidence.py": lambda a: self.evidence(self.review_text()),
            "check_quotes.py": lambda a: self.quotes(self.review_text()),
            "split_delivery.py": self._split,
        }.get(script)
        assert handler is not None, f"unexpected command {step}: {argv}"
        rc, out, err = handler(argv)
        steps = self.w / PIPE / "steps"
        steps.mkdir(parents=True, exist_ok=True)
        for suffix, text in ((".out", out), (".err", err)):
            with open(steps / f"{step}{suffix}", "w", encoding="utf-8", newline="") as fh:
                fh.write(text)
        return rc, out, err

    def count(self, script: str) -> int:
        return sum(1 for _, s in self.calls if s == script)

    # --- the scripts

    def _gaps(self, argv):
        assert "--gaps" in argv
        write_json(self.w / st.GAP_REPORT_PATH, {"entries": []})
        return (0, *fixture("gaps_done"))

    def _barrier(self, argv):
        write_json(self.w / st.EVIDENCE_REPORT_PATH,
                   {"status": "complete", "fulltext": {"status": "complete",
                                                       "unbound_records": []}})
        return (0, *fixture("barrier_complete"))

    def _assemble(self, argv):
        out_path, title = Path(argv[1]), argv[argv.index("--title") + 1]
        sections = [Path(a) for a in argv[argv.index("--title") + 2:]]
        body = "\n".join(p.read_text(encoding="utf-8") for p in sections)
        write(out_path, f"---\ntitle: \"{title}\"\n---\n\n{body}")
        rows = [f"Assembled {len(sections)} sections into {out_path.name}"]
        sizes = [p.stat().st_size for p in sections]
        rows += [f"  - {p.name} ({n:,} bytes)" for p, n in zip(sections, sizes)]
        rows.append(f"Total: {sum(sizes):,} bytes")
        return 0, "\n".join(rows) + "\n", ""

    def _headings(self, argv):
        return 0, "", "No heading changes needed.\n"

    def _dedupe(self, argv):
        merged = Path(argv[1])
        bibs = [Path(a) for a in argv[argv.index("--evidence-report") + 2:]]
        write(merged, "\n".join(b.read_text(encoding="utf-8") for b in bibs))
        if self.dedupe_answer is not None:
            return (0, *self.dedupe_answer)
        return 0, "  No duplicates found\n", ""

    def _refs(self, argv):
        review = Path(argv[1])
        text = review.read_text(encoding="utf-8").split("\n## References\n")[0].rstrip("\n")
        review.write_text(text + "\n\n## References\n\nAuthor1x1, Ann. 2020. *Work 1 of domain "
                          "1*. Press.\n", encoding="utf-8")
        return 0, "", (f"Matched 1/12 BibTeX entries as cited\n  + author1x12020\n"
                       f"Wrote ## References (1 entries) to {review}\n")

    def _split(self, argv):
        bib = Path(argv[1])
        stem = bib.stem
        backup = bib.parent / "intermediate_files" / f"{stem}-merged.bib"
        annotated = bib.with_name(f"{stem}-annotated.bib")
        notes = bib.with_name(f"research-notes-{self.name}.md")
        data = bib.read_bytes()
        # The real script refuses a bib that is already a track record; here
        # that is a bib that differs from the saved merged copy.
        if backup.exists() and annotated.exists() and backup.read_bytes() != data:
            return 2, (f"SPLIT-ERROR: {bib.name} was already split. Restore "
                       f"intermediate_files/{backup.name} over it, then split again\n"), ""
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(data)
        annotated.write_bytes(data)
        notes.write_text("# Research notes\n", encoding="utf-8")
        bib.write_bytes(data + self.track_suffix)
        summary = {"written": [bib.name, annotated.name, notes.name], "errors": [],
                   "notices": [], "entries": 12, "research_blocks": 0, "domains": 2,
                   "withheld_domains": 0, "backup": backup.name}
        return 0, json.dumps(summary) + "\n", ""


def real_ctx(w: Path, ws: Path, sim: ScriptSim, name: str = NAME):
    """The context the real steps get: the simulator in place of every
    subprocess."""
    return st.Ctx(workdir=w, workspace=ws, name=name, store=ps.Store(w), scripts=SCRIPTS,
                  run=sim, run_tool=sim)


class RealSteps:
    """The worker's REAL step table (``pipeline.default_steps``), logged,
    but for Research's verify and bib steps, which look works up on the
    network: those are FakeSteps' (the real ones run in
    test_research_split_integration with faked lookups).
    ``wrap`` maps a step name to ``(real_step, ctx, args) -> StepResult``
    for a test that interferes with one step."""

    FAKED = ("verify", "bib")

    def __init__(self, wrap=None):
        self.calls: list[str] = []
        self.wrap = dict(wrap or {})

    def table(self) -> dict:
        out = {}
        fakes = FakeSteps().table()
        real = {**pl.default_steps(), **{k: fakes[k] for k in self.FAKED}}
        for name, fn in real.items():
            def step(ctx, a, name=name, fn=fn):
                self.calls.append(name)
                if name in self.wrap:
                    return self.wrap[name](fn, ctx, a)
                return fn(ctx, a)
            out[name] = step
        return out


class RealPublish:
    """``pipeline_finish.step_publish`` with its real ``publish_ready`` gate;
    only ``workdir.py publish`` is replaced, by a local-mode stand-in that
    copies W to ``reviews/<name>/``, deletes W and prints publish's JSON."""

    def __init__(self):
        self.calls = 0        # Publish attempts (the gate ran)
        self.runs = 0         # workdir.py publish calls (the gate passed)

    def __call__(self, ctx):
        self.calls += 1
        return fin.step_publish(ctx, run=self._run)

    def _run(self, ctx):
        import shutil
        self.runs += 1
        dest = ctx.workspace / "reviews" / ctx.name
        shutil.copytree(ctx.workdir, dest)
        files = sum(1 for p in dest.rglob("*") if p.is_file())
        shutil.rmtree(ctx.workdir)
        return 0, json.dumps({"mode": "local", "state": "published",
                              "published_to": f"reviews/{ctx.name}/", "files": files,
                              "bytes": 0}, indent=2) + "\n", ""
