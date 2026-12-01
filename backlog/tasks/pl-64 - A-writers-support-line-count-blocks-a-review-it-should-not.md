---
id: PL-64
title: A writer's support-line count blocks a review it should not
status: In Progress
assignee: []
created_date: '2026-12-01T09:53:18Z'
updated_date: '2026-12-01T13:49:25Z'
labels:
  - agents
dependencies: []
type: bug
project: Delivery
ordinal: 6000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** The writer report check (PL-42) requires `claims_checked` to equal the number of `support_lines` exactly. In the PL-63 test review (epistemic-paternalism, 2026-12-01) the section 4 writer listed 38 lines for 36 claims, then 43 for 41 on the retry that was told about it, and the review blocked. More support lines than counted claims is more evidence, not less; a counting slip should not cost the review. The run summary also says "agent failed; cause unknown" although the journal's `unit_rejected` event records the exact reason.

Options to weigh: derive `claims_checked` from the lines, accept more lines than claims, or keep the exact check and fix the brief. Evidence: `~/.local/state/phillit/reviews/pl63-test-422b3b9caf4e32cd/epistemic-paternalism/intermediate_files/pipeline/` (journal lines 47-65, reports/write-4.json).
<!-- SECTION:DESCRIPTION:END -->
