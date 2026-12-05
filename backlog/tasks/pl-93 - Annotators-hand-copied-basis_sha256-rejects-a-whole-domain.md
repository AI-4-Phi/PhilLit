---
id: PL-93
title: Annotator's hand-copied basis_sha256 rejects a whole domain
status: To Do
assignee: []
created_date: '2026-12-05T04:19:51Z'
labels:
  - agents
dependencies: []
type: bug
project: Delivery
ordinal: 19000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** one mistyped 64-hex hash fails a whole annotate unit of about 40 works; two such failures blocked a box run.

The annotator copies each kept work's basis_sha256 from the slice by hand, and validate_domain_annotations (research_bib.py) rejects the unit when one differs. Box run at 0.8.1 (service review 499c641f26c944a5, 2026-12-05): fricker2017evolving had a 64-hex copy error, englander2025naivety had null where the record had a hash; together with the raw-newline failure (its own card) annotate-2 and annotate-4 failed twice and blocked the review until a restart. Options: the pipeline fills basis_sha256 from the record (but the hash attests that the annotator saw this basis: decide what still attests it), or a mismatch drops or flags that one work instead of rejecting the unit. Evidence: the box's stale/ dirs annotate-2-2, -2-3, -4-2, -4-3 (phillit-service can send excerpts).
<!-- SECTION:DESCRIPTION:END -->
