---
id: PL-43
title: 'Workflow milestone 2: split research into Find, Merge, Verify, Annotate'
status: To Do
assignee: []
created_date: '2026-11-25T21:02:00Z'
updated_date: '2026-11-25T21:20:00Z'
labels:
  - agents
  - test-run
dependencies:
  - PL-13
type: feature
project: Accuracy
ordinal: 2100
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** One researcher agent runs six search stages in one 863-line prompt, the model types CrossRef checks by hand, and the same paper is researched in several domains and merged only at the end (year conflicts, key remaps). Splitting gives reusable Find and Verify components, makes verification code, and removes duplicates before annotation.

Shape in `docs/known-issues/pl13-workflow/spec.md`, Milestone 2. Measure against the milestone 1 baseline.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Findings from the 2026-11-25 documentation review that bear on this card: `docs/known-issues/pl13-workflow/docs-review.md` (local).
<!-- SECTION:NOTES:END -->
