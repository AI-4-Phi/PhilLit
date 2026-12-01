---
id: PL-55
title: One failing source stops the abstract check for every source
status: In Progress
assignee: []
created_date: '2026-11-26T13:22:00Z'
updated_date: '2026-12-01T13:49:41Z'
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

2026-11-30: a second way the check ends early, without the breaker. In the run `~/phillit-runs/my-test/reviews/ai-and-the-future-state` only 1 probe failed (the breaker needs 3 in a row), yet 163 of 266 candidates ended at `corroboration_deadline`: the 300 s run ceiling (`CORROBORATION_RUN_CEILING_SECONDS`) cut a slow pass. Within the same 300 s, `wf-t3-noadv` made 203 Semantic Scholar probes and this run 62; two 30 s CORE timeouts explain part of it, and the logs carry no timestamps for the rest. The keys were set. Two follow-ups: (1) the ceiling's rationale (fit SKILL.md's 600 s Bash limit) does not hold in the workflow, where the detached worker runs the barrier, so the bound can be revisited; (2) `pipeline_summary.py` advises checking credentials whenever any probe failed, which was wrong here with a single failure.

2026-12-01: built on branch pl55-corroboration: per-source breaker (SourceHealth), run-summary key advice only for a stopped source, ceiling 1,200 s on hosts that are not call-bound, and a call-bound mode for hosts whose worker dies with each next call (floors, yield, --until, barrier write plan). Not built: re-running the barrier on transport failures. The per-source breaker leaves an outage only the entries no live source can confirm, and an immediate re-run would meet the same outage. Slicing with a cache was specified, reviewed and dropped: it weakens the forgery defence. It comes back only if phillit-service's long-wait measurement fails.
<!-- SECTION:NOTES:END -->
