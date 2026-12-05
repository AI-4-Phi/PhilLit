---
id: PL-92
title: Annotator's domain blocks repeat the work's description and each other
status: To Do
assignee: []
created_date: '2026-12-04T23:42:08Z'
updated_date: '2026-12-05T02:34:34Z'
labels:
  - agents
dependencies: []
type: bug
project: Rigor
ordinal: 18000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** the notes of shared works repeat themselves, which wastes the reader's time and the writer's context.

PL-43 part 2 writes a work's description once (the describer) and one RELEVANCE/POSITION block per domain (the annotator). Task 13 read 20 shared works per run: in about half (up to 19 of 20) a domain block restates the description or another domain's block, and POSITION lines are often near-identical across domains (e.g. milano2025algorithmic, four times the same position). No contradictions held. Tighten the annotator brief: RELEVANCE says what the work does for THIS domain, never restates the description; when the abstract is missing, say so once in the description, not in every block. Data: docs/known-issues/pl43-research-split/runs/notes-reading.md.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
2026-12-05: Johannes's order: do this edit to the annotator brief just before the next batch of test runs (for example the STEP_FLOOR follow-up of PL-43), so those runs measure it. PL-91 comes first, in its own session.
<!-- SECTION:NOTES:END -->
