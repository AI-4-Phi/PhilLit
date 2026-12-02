---
id: PL-43
title: 'Workflow milestone 2: split research into Find, Merge, Verify, Annotate'
status: In Progress
assignee: []
created_date: '2026-11-25T21:02:00Z'
updated_date: '2026-12-02T18:57:57Z'
labels:
  - agents
  - test-run
dependencies:
  - PL-13
type: feature
project: Accuracy
ordinal: 1000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** One researcher agent runs six search stages in one 863-line prompt, the model types CrossRef checks by hand, and the same paper is researched in several domains and merged only at the end (year conflicts, key remaps). Splitting gives reusable Find and Verify components, makes verification code, and removes duplicates before annotation.

Shape in `docs/known-issues/pl13-workflow/spec.md`, Milestone 2. Measure against the milestone 1 baseline.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Part 1 (Find, Verify, Annotate, bib per domain) is built on branch pl43-part1 and in measurement: spec and plan in `docs/known-issues/pl43-research-split/` (local), ledger in `.superpowers/sdd/plan-part1/progress.md`. Next: one topic 1 run with the new agent tiers, then the comparison doc `docs/known-issues/pl43-research-split/comparison.md`, the service pin brief, release; then Part 2 (Merge, Describe, cross-domain links). Findings from the 2026-11-25 documentation review: `docs/known-issues/pl13-workflow/docs-review.md` (local).

Order (approved 2026-12-02): finish Part 1 and release, then PL-69, then Part 2 with PL-70 bundled in.
<!-- SECTION:NOTES:END -->
