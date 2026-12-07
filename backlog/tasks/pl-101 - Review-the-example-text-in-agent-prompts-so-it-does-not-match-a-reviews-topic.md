---
id: PL-101
title: Review the example text in agent prompts so it does not match a review's topic
status: Later
assignee: []
created_date: '2026-12-07T06:38:19Z'
labels:
  - agents
dependencies: []
type: docs
project: Rigor
ordinal: 9200
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** an example in an agent prompt can steer that agent's output on the same topic. In the 0.10.0 service test review (2026-12-06, topic "Epistemic injustice in algorithmic decision-making"), the outline's organising question nearly copies the example in `agents/synthesis-planner.md` (the "One organising question" rule: "which conditions of the classic account must a claim about automated systems loosen, and at what cost?"), because that example comes from the same topic. Epistemic injustice is also one of the standard test topics, so a test run on it cannot show whether a rule generalises or whether the agent copied the example.

Scope: review the examples in every agent prompt (`agents/*.md`) and brief template (`skills/literature-review/briefs/`). Replace each example whose topic overlaps a test topic or a likely user topic with one from an unrelated area of philosophy, or give two examples from different areas. Keep each example short and keep its point.

Comes forward when: the agent prompts are next revised, or a test review again copies a prompt example.
<!-- SECTION:DESCRIPTION:END -->
