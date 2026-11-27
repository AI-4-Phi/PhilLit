---
id: PL-55
title: One failing source stops the abstract check for every source
status: To Do
assignee: []
created_date: '2026-11-26T13:22:00Z'
updated_date: '2026-11-27T14:44:00Z'
labels:
  - barrier
dependencies: []
type: bug
project: Accuracy
ordinal: 1900
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** The barrier's abstract check stops after 3 consecutive failures. In the run `~/phillit-runs/wf-t2-run1` (2026-11-26) the CORE API failed (7 transport failures); the breaker then cut the pass for all sources, and 202 of 220 candidates kept a lower tier: 140 entries ended at EVIDENCE-EXISTENCE although Semantic Scholar and OpenAlex were answering. The review was published with most works not characterizable. The summary said so, with the advice to check credentials and connectivity.

Scope: count consecutive failures per source, so that a dead source stops only its own probes. Consider letting the pipeline re-run the barrier once when the summary shows `corroboration_deadline` with transport failures (today's skill told the model to check and re-run; the workflow does not).
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
2026-11-27: stays open. Directions to consider: fail gracefully per source (one source's outage must not demote works that other sources can attest), or at least retry with exponential backoff before the breaker trips.
<!-- SECTION:NOTES:END -->
