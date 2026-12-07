---
id: PL-104
title: >-
  The Check step and the reference list resolve a surname and year to different
  works
status: Done
assignee: []
created_date: '2026-12-07T08:57:02Z'
updated_date: '2026-12-07T10:01:06Z'
labels: []
dependencies: []
type: bug
project: Consistency
ordinal: 1000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** in one review, the Check step's CHECK lines (none-cited, reporting-verb) read "Green and Chen (2021)" as green2021reply, while the reference list correctly chose green2021algorithmic. Two resolvers decide which entry a surname-year citation names, and they can disagree, so a CHECK line can name the wrong work. The phillit-service session checked that no writer cited the three entries the reference step dropped, so this review has no wrong attribution.

Scope: let the Check step use the reference list's resolution (`generate_bibliography._collect_matches` and `_resolve_collisions`), so that both name the same entry. The loose match itself stays, by ruling (`known-limitations.md`, "The reference list keeps loosely matched works").

Evidence: the phillit-service review of 2026-12-06 on version 0.10.0 (local run folder `~/phillit-runs/service-0.10.0-t3/`; the service's write-up is in its `docs/known-issues/`, commit 5739ffe).
<!-- SECTION:DESCRIPTION:END -->
