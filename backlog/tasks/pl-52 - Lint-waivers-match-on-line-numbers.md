---
id: PL-52
title: Lint waivers match on line numbers
status: To Do
assignee: []
created_date: '2026-11-26T12:26:00Z'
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
