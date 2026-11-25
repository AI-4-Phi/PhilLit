---
id: PL-13
title: 'Workflow orchestration: parity port (milestone 1)'
status: In Progress
assignee: []
created_date: 2026-09-25 19:18
updated_date: '2026-11-25T21:02:00Z'
labels:
  - test-run
dependencies: []
references:
  - docs/ideas/dynamic-workflow-refactor.md
type: feature
project: Delivery
ordinal: 2000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** The order of steps, the parallel fan-out, the waiting, the resume logic and the relay of report lines all rest on a 750-line prompt a model can break. A Workflow script makes them code.

Scope: one entry skill that starts one plugin workflow (`workflows/review-pipeline.js`) running the review from plan to publish; shell steps go through a new `pipeline_step.py` CLI run by a `step-runner` agent; a `review-assembler` agent fixes what the checks report. Today's four agents do today's work, so output can be compared with the baseline run. Human-in-the-Loop mode is removed.

Branch `workflow-orchestration`. Design (local): `docs/known-issues/pl13-workflow/spec.md`. Reopened by Johannes on 2026-11-25.
<!-- SECTION:DESCRIPTION:END -->
