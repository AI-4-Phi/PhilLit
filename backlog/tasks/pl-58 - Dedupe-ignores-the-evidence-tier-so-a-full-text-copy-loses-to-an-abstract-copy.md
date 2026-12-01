---
id: PL-58
title: >-
  Dedupe ignores the evidence tier, so a full-text copy loses to an abstract
  copy
status: In Progress
assignee: []
created_date: '2026-11-30T13:01:00Z'
updated_date: '2026-12-01T13:49:25Z'
labels: []
dependencies: []
type: bug
project: Accuracy
ordinal: 1950
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** When domains share a key, `dedupe_bib.py` keeps the copy with an abstract, then the one with higher importance; it never looks at the evidence tier. A copy whose PDF was verified (EVIDENCE-FULLTEXT) but that has no abstract loses, and when the winner's identity differs (another DOI, or a DOI where the loser had none) the full-text tier cannot carry over: `[FULLTEXT-LOST] ...: identity changed in the merge`. In the run `~/phillit-runs/my-test/reviews/ai-and-the-future-state` (2026-11-30): `bullock2025agi` (domain 2, book-chapter DOI, full text) lost to domain 3's arXiv copy, and `anderljung2023frontier` (domain 4, no DOI, full text) lost to domain 8's arXiv-DOI copy. The lost tier then failed a quotation in Check (`FAIL licence-lost: anderljung2023frontier`), which the assembler had to rewrite. The same line appears in the earlier runs `wf-t2-run1` and `wf-m1-run1` (`docs/known-issues/pl13-workflow/runs/`). The dedupe code is the same on `main`.

Scope: let the winner rule weigh the evidence tier (a full-text copy keeps its identity and takes the other copy's abstract through the existing field union), or carry the full-text record across when the two identities are versions of one work. Read the identity rules in `fulltext.py` and `bib_identity.py` first.
<!-- SECTION:DESCRIPTION:END -->
