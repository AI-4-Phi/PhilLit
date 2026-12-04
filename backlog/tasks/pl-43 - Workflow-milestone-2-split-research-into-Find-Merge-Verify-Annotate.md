---
id: PL-43
title: 'Workflow milestone 2: split research into Find, Merge, Verify, Annotate'
status: In Progress
assignee: []
created_date: '2026-11-25T21:02:00Z'
updated_date: '2026-12-04T09:38:33Z'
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
Part 1 (Find, Verify, Annotate, bib per domain) is merged into main as 0.7.0. Next, in the approved order: PL-69, then Part 2 (Merge, Describe, cross-domain links) with PL-70 (corroborate a kept conflict's abstract by its database id), PL-77 (citation keys unique across domains) and PL-66 (Evidence phase never shown as active) bundled in. Part 1's measurement: `docs/known-issues/pl43-research-split/comparison.md` (local). Findings from the 2026-11-25 documentation review: `docs/known-issues/pl13-workflow/docs-review.md` (local).

2026-12-04: PL-69 deferred; Part 2 is next.

2026-12-04: Part 2 plan drafted at docs/known-issues/pl43-research-split/plan-part2.md (local). Johannes ruled: colliding keys get the identity suffix; kept conflicts keep today's DOI rule; a failed describe batch blocks.

2026-12-04: Johannes approved plan v2.1 (docs/known-issues/pl43-research-split/plan-part2.md, local), subagent-driven build on branch pl43-part2.
<!-- SECTION:NOTES:END -->
