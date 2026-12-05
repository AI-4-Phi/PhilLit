---
id: PL-95
title: Describer's hand-copied basis_sha256 can fail a whole batch
status: To Do
assignee: []
created_date: '2026-12-05T08:05:50Z'
labels:
  - agents
dependencies: []
type: bug
project: Delivery
ordinal: 21000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** the same copy error that blocked the annotator (PL-93) can fail a describe batch, and a failed describe batch blocks the review.

The describer copies each work's basis_sha256 from its manifest (agents/literature-describer.md); research_describe._desc_errors rejects the batch when one differs. Not seen yet (the 0.8.1 box run's batches all passed), but the annotator made two such errors in one run. The manifest is code-written and bound by its own hash, so research_describe.accept could stamp the basis from the manifest entry instead of checking the agent's copy. Check first that the index's basis_sha256 (research_bib's check against the work's current hash, and basis_changes) keeps its meaning when the stamp comes from the manifest. Found in the review of PL-93.
<!-- SECTION:DESCRIPTION:END -->
