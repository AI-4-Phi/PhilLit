---
id: PL-13
title: 'Workflow orchestration: parity port (milestone 1)'
status: In Progress
assignee: []
created_date: 2026-09-25 19:18
updated_date: '2026-11-30T16:10:00Z'
labels:
  - test-run
dependencies:
  - PL-46
  - PL-48
  - PL-53
  - PL-62
type: feature
project: Delivery
ordinal: 2000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** The order of steps, the parallel fan-out, the waiting, the resume logic and the relay of report lines all rest on a 750-line prompt a model can break. A Workflow script makes them code.

Scope: one entry skill that starts one plugin workflow (`workflows/review-pipeline.js`) running the review from plan to publish; every decision, gate and summary is Python (`skills/literature-review/scripts/pipeline*.py`), called through `pipeline.py next` by a `step-runner` agent; a `review-assembler` agent fixes what the checks report. Today's four agents do today's work, so output can be compared with the baseline run. Human-in-the-Loop mode is removed.

Branch `workflow-orchestration`. Design (local): `docs/known-issues/pl13-workflow/spec.md`; Merge gate (Johannes, 2026-11-30): the merge waits until phillit-service shows it can vendor and run the workflow engine under the Agent SDK (its PS-45 and PS-95). Open pre-merge items: `docs/known-issues/pl13-workflow/HANDOVER.md` (local).
<!-- SECTION:DESCRIPTION:END -->
