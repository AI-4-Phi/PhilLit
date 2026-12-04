---
id: PL-66
title: Workflow UI never shows the Evidence phase as active
status: In Progress
assignee: []
created_date: '2026-12-01T21:09:53Z'
updated_date: '2026-12-04T15:29:24Z'
labels:
  - workflow
dependencies: []
priority: low
ordinal: 2000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** `workflows/review-pipeline.js` calls `phase(reply.phase)` only when a `next` reply arrives, so the deterministic stretch after the researchers (gaps and barrier, measured 247 s on the service box, review 9fdbd8ec69064872) runs inside a step-runner call still labelled Research. The Workflow UI lists Evidence but never shows it active, and a host that maps phases to status says nothing for those minutes (the service worked around it on its side). Fix direction: the reply before a worker stretch names the phase the worker will run next, so the script can set it before the step-runner call. Accuracy is unaffected; this is status only. Bundled into PL-43 Part 2, which reworks the Research-to-Evidence stretch.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Built on branch pl43-part2 with PL-43 part 2; ships when that branch is measured (PL-43 Task 13 runs) and released.
<!-- SECTION:NOTES:END -->
