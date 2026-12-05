---
id: PL-43
title: 'Workflow milestone 2: split research into Find, Merge, Verify, Annotate'
status: Done
assignee: []
created_date: '2026-11-25T21:02:00Z'
updated_date: '2026-12-05T04:19:56Z'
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
Part 1 is in 0.7.0 and Part 2 (Merge, Describe, cross-domain links, with PL-70, PL-77 and PL-66) in 0.8.0 (0810187). Measurement: `docs/known-issues/pl43-research-split/comparison.md` (Part 1) and `comparison-part2.md` (Part 2), local. PL-69 is deferred.

Open: the box run. The hand-over went to phillit-service on 2026-12-04 with a request for one box run after its re-vendor. From that run, set `STEP_FLOOR` for `merge` and `links` in `pipeline.py` (both use `STEP_FLOOR_DEFAULT` 30 s now). Part 2 is accepted only with that run; then close this card.

2026-12-05: accepted. The service's box run at 0.8.1 published (6 domains, 76 min); Merge 1.7 s and links 1.1 s, so the default step floor stays. Its two annotator failures are PL-93 and PL-94.
<!-- SECTION:NOTES:END -->
