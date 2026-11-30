---
id: PL-53
title: Stale `SKILL.md Phase N` comments in the pipeline scripts
status: To Do
assignee: []
created_date: '2026-11-26T12:26:00Z'
updated_date: '2026-11-30T14:01:00Z'
labels: []
dependencies: []
type: docs
project: Consistency
ordinal: 2900
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** Comments in `pipeline_steps.py`, `check_quotes.py`, `generate_bibliography.py` and `workdir.py` still cite phases and steps of the skill prompt that no longer exist. Point each at the pipeline stage or step function that owns the rule now.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
2026-11-30: Johannes made this a merge gate for PL-13, the workflow parity port.
<!-- SECTION:NOTES:END -->
