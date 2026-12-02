---
id: PL-70
title: Corroborate a kept conflict's abstract by its database id, not its DOI
status: To Do
assignee: []
created_date: '2026-12-02T11:40:13Z'
labels:
  - barrier
dependencies: []
type: feature
project: Accuracy
ordinal: 12500
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** under PL-43 part 1, a work whose fetched S2/OpenAlex/CORE record conflicts with CrossRef is kept on its own record with the DOI that record carries (Johannes, 2026-12-02), because the barrier corroborates an abstract only by DOI. A merged database record can carry another work's DOI, so the delivered entry may link to the wrong work. Corroborating by the source id instead would let such entries drop the DOI. Measured scope: `enrich_bibliography` (fill from the source id; it gets only the bib path today), `get_abstract` (new OpenAlex-by-id and CORE-by-id probes; S2 by paperId exists), `evidence_barrier` (reverses the rule that identity comes only from the entry's own fields), and `pipeline_steps` (the raw `json/<prefix>_<n>_<key>.json` files must join the barrier's bound inputs). Bring forward if measurement shows many wrong DOIs on kept conflicts.
<!-- SECTION:DESCRIPTION:END -->
