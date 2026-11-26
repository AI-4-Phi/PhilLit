---
id: PL-54
title: A declined quotation request is prose-only
status: To Do
assignee: []
created_date: '2026-11-26T12:26:00Z'
labels: []
dependencies: []
type: guard
project: Accuracy
ordinal: 3100
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** `pipeline.py anchor --quote-requested` stores the flag, but no code prints the decline for a work that has only a tier override. Today the front-door skill says it in its final message. Put the line into the run summary so that it does not depend on the model.
<!-- SECTION:DESCRIPTION:END -->
