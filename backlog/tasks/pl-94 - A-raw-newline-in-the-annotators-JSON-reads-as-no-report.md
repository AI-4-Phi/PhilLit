---
id: PL-94
title: A raw newline in the annotator's JSON reads as no report
status: To Do
assignee: []
created_date: '2026-12-05T04:19:51Z'
labels:
  - agents
dependencies: []
type: bug
project: Delivery
ordinal: 20000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** a paragraph break inside a long string value makes the whole annotations file unreadable, so the unit fails.

pipeline_steps._read_json_dict uses strict json.loads, so a literal newline inside a JSON string reads as 'missing or not JSON'. Box run at 0.8.1 (service review 499c641f26c944a5, 2026-12-05): annotations-2.json (char 37166) and annotations-4.json (char 61751) held a literal blank line in a string; with the basis_sha256 copy errors (its own card) this blocked the review once. Options: json.loads(..., strict=False) for agent-written files (then check the newline is harmless downstream: the bib's text checks), or have the annotator validate its file before it stops. Evidence: the box's stale/ dirs annotate-2-2, -2-3, -4-2, -4-3.
<!-- SECTION:DESCRIPTION:END -->
