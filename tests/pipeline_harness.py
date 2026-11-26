"""Shared helpers for the pipeline state-machine tests (not a test module).

A review folder in tmp, fake agents that write what each agent role writes
(using the real report shapes), and fake deterministic steps that write the
records the real steps write, so ``gather_facts`` reads them as it reads
real ones. No real script runs.
"""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "skills" / "literature-review" / "scripts"
for _p in (str(SCRIPTS), str(ROOT / "hooks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pipeline as pl  # noqa: E402
import pipeline_briefs as pb  # noqa: E402, F401 (re-exported to the tests)
import pipeline_finish as fin  # noqa: E402
import pipeline_steps as st  # noqa: E402
import pipeline_store as ps  # noqa: E402
import pipeline_worker as pw  # noqa: E402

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


def researcher(w, unit, attempt, entries=6, issues=()):
    n = int(unit.split("-")[1])
    bib = w / f"literature-domain-{n}.bib"
    write(bib, bib_text(n, entries))
    report(w, unit, {"attempt": attempt, "bib_path": str(bib), "sources": entries,
                     "source_issues": list(issues)})


def synthesis_planner(w, attempt, sections=2, domains=2):
    md = ["# Outline", ""]
    outline = {"sections": []}
    for n in range(1, sections + 1):
        heading = f"## Section {n}: Theme {n}"
        md += [heading, "", f"Notes {n}.", ""]
        outline["sections"].append({"n": n, "heading": heading,
                                    "bib_files": [f"literature-domain-{min(n, domains)}.bib"]})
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
        "research": lambda w, u, a: researcher(w, u, a),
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
    fake assembler's edits change nothing."""

    def __init__(self, blocking=(), fixed_marker="FIXED", fail=None):
        self.calls: list[str] = []
        self.blocking = list(blocking)
        self.fixed_marker = fixed_marker
        self.fail = dict(fail or {})        # step -> StepResult to return instead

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

    def _gaps(self, ctx, a):
        ctx.store.write_record("gaps", inputs={}, outputs={}, result={"step_status": "ok"})
        return _ok()

    def _barrier(self, ctx, a):
        w = ctx.workdir
        for n in range(1, a["n_domains"] + 1):          # the barrier stamps the bibs
            bib = w / f"literature-domain-{n}.bib"
            bib.write_text(bib.read_text(encoding="utf-8") + "\n% stamped\n", encoding="utf-8")
        outs = [f"literature-domain-{n}.bib" for n in range(1, a["n_domains"] + 1)]
        write_json(w / st.EVIDENCE_REPORT_PATH, {"status": "complete"})
        ctx.store.write_record("barrier", inputs={}, outputs=ps.manifest(w, outs),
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


def inline_ensure(w: Path, ws: Path, steps: FakeSteps, *, background=False, threads=None):
    """An ``ensure_worker`` substitute that runs the worker in-process:
    inline (synchronously) or in a thread. It follows the real protocol: it
    checks the worker lock under the state lock, and in the thread case
    waits until the worker holds its lock before it releases the state lock."""
    starts = []

    def ensure(workdir, argv, *, cwd, store, env=None, log_path=None):
        run_id = argv[argv.index("--run") + 1]
        with store.state_lock():
            if pw.worker_running(workdir):
                return "running"
            starts.append(run_id)
            if not background:
                pass
            else:
                t = threading.Thread(target=pl.run_worker,
                                     args=(fake_ctx(w, ws), run_id),
                                     kwargs={"steps": steps.table()}, daemon=True)
                t.start()
                if threads is not None:
                    threads.append(t)
                pw.wait_for(lambda: pw.worker_running(workdir) or not t.is_alive(),
                            timeout=10, poll=0.01)
                return "started"
        pl.run_worker(fake_ctx(w, ws), run_id, steps=steps.table())
        return "started"

    ensure.starts = starts
    return ensure
