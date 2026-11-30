"""The review title Build passes to assemble_review.py.

The request's topic is the user's whole prompt, which can run to thousands
of characters; assemble_review drops a title over 160 characters, so a long
prompt shipped an untitled review. The title is the plan's H1 first.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from pipeline_harness import NAME, fake_ctx, pb, pl  # noqa: E402

LONG_TOPIC = ("How AI changes the state: the nature, functions and extent of "
              "government. " * 30).strip()

PLAN = """# Literature Review Plan: How Advanced AI Changes the State

## Research Idea Summary

text
"""


def make(tmp_path, topic, plan=None):
    ws = tmp_path / "ws"
    ws.mkdir()
    w = tmp_path / "local" / NAME
    w.mkdir(parents=True)
    pl.init_run(w, ws, NAME, topic=topic)
    if plan is not None:
        (w / pl.PLAN_MD).write_text(plan, encoding="utf-8")
    return fake_ctx(w, ws)


def test_plan_title_reads_the_h1():
    assert pb.plan_title(PLAN) == "How Advanced AI Changes the State"


def test_plan_title_ignores_fenced_and_lower_headings():
    md = "```\n# Literature Review Plan: Fenced\n```\n## Literature Review Plan: H2\n"
    assert pb.plan_title(md) is None


def test_plan_title_without_the_prefix_takes_the_whole_h1():
    assert pb.plan_title("# Cognitive Autonomy and AI\n") == "Cognitive Autonomy and AI"


def test_plan_title_empty_heading_is_none():
    assert pb.plan_title("# Literature Review Plan:   \n") is None


def test_long_topic_takes_the_plan_title(tmp_path):
    assert len(LONG_TOPIC) > 2000
    ctx = make(tmp_path, LONG_TOPIC, PLAN)
    assert pl.review_title(ctx) == "How Advanced AI Changes the State"


def test_long_topic_without_plan_falls_back_to_the_review_name(tmp_path):
    ctx = make(tmp_path, LONG_TOPIC)
    assert pl.review_title(ctx) == NAME


def test_short_topic_without_plan_is_the_title(tmp_path):
    ctx = make(tmp_path, "Cognitive autonomy and AI")
    assert pl.review_title(ctx) == "Cognitive autonomy and AI"


def test_an_overlong_plan_title_falls_back_to_a_valid_topic(tmp_path):
    ctx = make(tmp_path, "Cognitive autonomy and AI", "# Literature Review Plan: " + "x" * 200 + "\n")
    assert pl.review_title(ctx) == "Cognitive autonomy and AI"


def test_build_args_carry_the_review_title(tmp_path):
    ctx = make(tmp_path, LONG_TOPIC, PLAN)
    state = ctx.store.load_state()
    facts = pl.Facts.__new__(pl.Facts)
    object.__setattr__(facts, "domains", [])
    object.__setattr__(facts, "assemble_ok_rounds", 0)
    args = pl._step_args(ctx, state, facts, "build")
    assert args["title"] == "How Advanced AI Changes the State"


def test_the_bare_template_heading_is_no_title():
    assert pb.plan_title("# Literature Review Plan\n") is None
    assert pb.plan_title("# Literature Review Plan:\n") is None
