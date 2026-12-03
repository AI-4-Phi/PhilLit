---
id: PL-44
title: 'Workflow milestone 2: adversarial critics at four places'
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
ordinal: 1600
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** Writers check their own claims, and no agent reads the finished review as one text. Four critics, each on a stronger model and each loop limited in code: after Plan (missing positions), after Research (missing major works, one extra Find round), after each section (refute each claim against the text its tier licenses), after Build (overlap, balance, transitions).

Shape in `docs/known-issues/pl13-workflow/spec.md`, Milestone 2. Add one critic at a time and measure each against the baseline.
A fifth candidate place: an outline critic before the writers start (balance, tiers respected, one key per same-work group). Add it only if the section and whole-review critics keep finding faults that trace back to the outline.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Findings from the 2026-11-25 documentation review that bear on this card: `docs/known-issues/pl13-workflow/docs-review.md` (local).
<!-- SECTION:NOTES:END -->
