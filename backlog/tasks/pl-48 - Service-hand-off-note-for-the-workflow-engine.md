---
id: PL-48
title: Service hand-off note for the workflow engine
status: To Do
assignee: []
created_date: '2026-11-25T21:02:00Z'
updated_date: '2026-11-30T14:01:00Z'
labels: []
dependencies: []
type: docs
project: Consistency
ordinal: 2600
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** phillit-service must adapt when it pins the workflow engine: Agent SDK upgrade to a version with workflows, a mapping for `workflows/`, `Workflow` in the allowed tools, and an empty `agent_prefix`. Johannes ruled (2026-11-30) that the note is in place before `workflow-orchestration` merges, so this gates PL-13, the workflow parity port. Write the note for the service's intake; the work itself stays in that repo.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Findings from the 2026-11-25 documentation review that bear on this card: `docs/known-issues/pl13-workflow/docs-review.md` (local).
<!-- SECTION:NOTES:END -->
