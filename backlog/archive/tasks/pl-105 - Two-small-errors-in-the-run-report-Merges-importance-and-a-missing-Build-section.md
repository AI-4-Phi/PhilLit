---
id: PL-105
title: >-
  Two small errors in the run report: Merge's importance and a missing Build
  section
status: Done
assignee: []
created_date: '2026-12-07T08:57:02Z'
updated_date: '2026-12-07T10:01:06Z'
labels: []
dependencies: []
type: bug
project: Consistency
ordinal: 1100
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** the run report misleads in two places. (1) All 35 Merge dedupe events read "kept existing (Low)": `parse_importance` defaults to Low, and Merge runs before the annotator rates any work, so the importance is meaningless there. (2) The digest says "1 reference-list line to check (see Build)", but `run-summary.md` has no Build section.

Scope: leave the importance out of Merge's events (or say that no rating exists yet), and give the digest's line a section to point to.

Evidence: the phillit-service review of 2026-12-06 on version 0.10.0 (local run folder `~/phillit-runs/service-0.10.0-t3/`; the service's write-up is in its `docs/known-issues/`, commit 5739ffe).
<!-- SECTION:DESCRIPTION:END -->
