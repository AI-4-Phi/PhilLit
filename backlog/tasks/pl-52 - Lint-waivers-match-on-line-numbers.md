---
id: PL-52
title: Lint waivers match on line numbers
status: Done
assignee: []
created_date: '2026-11-26T12:26:00Z'
updated_date: '2026-11-30T13:34:00Z'
labels:
  - agents
dependencies: []
type: bug
project: Accuracy
ordinal: 2800
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** The assembler waives a lint false positive by quoting the lint line verbatim, and that line carries the line and column. Any later edit that shifts lines makes the same finding block again, and in a revision nothing can waive it. Match a waiver on the rule id and the offending text instead of the position.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
2026-11-30: shipped. Waivers match on rule and message (pipeline_steps.waiver_key), one waiver per line; a revision's carried-over waivers now match after the rename.
<!-- SECTION:NOTES:END -->
