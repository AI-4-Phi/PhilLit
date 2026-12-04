---
id: PL-90
title: Merge fails the review when a non-abstract field has unbalanced braces
status: To Do
assignee: []
created_date: '2026-12-04T20:11:19Z'
labels: []
dependencies: []
type: bug
project: Delivery
ordinal: 16000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** one fetched field with a lone brace blocks the whole review at Merge.

research_merge.render raises MergeError when bib_build.entry_text refuses a record, so one bad record blocks the whole review. Verify now drops an unbalanced abstract (a4be4de, measured on topic 2: lyu2026which). A title or other fetched field with a lone brace would still crash Merge. Make it a recorded drop of that work, like the bib step's drops (research_bib docstring).
<!-- SECTION:DESCRIPTION:END -->
