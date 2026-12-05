---
id: PL-88
title: Probe a shared work's abstract once, not once per domain bib
status: Done
assignee: []
created_date: '2026-12-04T18:14:24Z'
updated_date: '2026-12-05T12:12:23Z'
labels: []
dependencies: []
type: feature
project: Accuracy
ordinal: 14000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** the barrier's abstract corroboration probes every candidate entry live, and since PL-43 part 2 a work several domains keep is the same record in several domain bibs, so it is probed once per bib. In the first part 2 run (topic 1, 2026-12-04) that was about 43 extra probes of 588, while the pass hit its 1,200 s ceiling (CORROBORATION_RUN_CEILING_SECONDS) with 167 candidates unprobed at slow API latency.

Scope: memoize the outcome within one barrier run on the complete corroboration input (the fields _corroboration_fields passes, ids, id_only). It touches an accuracy gate: needs the usual review, and a test that two entries differing in any input field are probed separately.

**Trigger:** a measurement run where the ceiling strands candidates at normal API latency.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Johannes, 2026-12-05: not to be fixed; recorded in docs/known-limitations.md.
<!-- SECTION:NOTES:END -->
