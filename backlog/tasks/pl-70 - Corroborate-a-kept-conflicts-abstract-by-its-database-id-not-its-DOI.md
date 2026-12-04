---
id: PL-70
title: Corroborate a kept conflict's abstract by its database id, not its DOI
status: In Progress
assignee: []
created_date: '2026-12-02T11:40:13Z'
updated_date: '2026-12-04T15:29:24Z'
labels:
  - barrier
dependencies: []
type: feature
project: Accuracy
ordinal: 1200
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** under PL-43 part 1, a work whose fetched S2/OpenAlex/CORE record conflicts with CrossRef is kept on its own record. It keeps that record's DOI only when CrossRef's record at that DOI has the same title and no other first author, because the barrier corroborates an abstract only by DOI; otherwise it has no DOI and so no abstract tier (run 3: 17 of the 45 kept conflicts in the bib ended at EVIDENCE-NONE). Corroborating by the source id instead would give those entries the abstract tier, and would let every kept conflict drop a DOI that may be another work's. Measured scope: `enrich_bibliography` (fill from the source id; it gets only the bib path today), `get_abstract` (new OpenAlex-by-id and CORE-by-id probes; S2 by paperId exists), `evidence_barrier` (reverses the rule that identity comes only from the entry's own fields), and `pipeline_steps` (the raw `json/<prefix>_<n>_<key>.json` files must join the barrier's bound inputs). Bring forward if measurement shows many wrong DOIs on kept conflicts.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Built on branch pl43-part2 with PL-43 part 2; ships when that branch is measured (PL-43 Task 13 runs) and released.
<!-- SECTION:NOTES:END -->
