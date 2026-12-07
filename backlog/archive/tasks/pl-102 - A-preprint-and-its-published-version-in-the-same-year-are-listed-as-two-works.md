---
id: PL-102
title: A preprint and its published version in the same year are listed as two works
status: Done
assignee: []
created_date: '2026-12-07T08:57:02Z'
updated_date: '2026-12-07T10:01:06Z'
labels: []
dependencies: []
type: bug
project: Accuracy
ordinal: 1000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** a review lists one work twice, as 2024a and 2024b. Kay, Kasirzadeh and Mohamed, "Epistemic Injustice in Generative AI", came in as an arXiv preprint (10.48550/arxiv.2408.11441) and as the AIES paper (10.1609/aies.v7i1.31671). Ajmani 2024, "Whose Knowledge is Valued?", is the same case (10.48550/arxiv.2407.03477 / 10.1145/3687062).

Both nets miss it: `dedupe_by_title_key` refuses to join because the two DOI sets differ, and the barrier's `_same_work_groups` needs at least two distinct years. Scope: join, or group as one work, a same-title, same-first-author pair where one DOI is an arXiv DOI (10.48550/arxiv.*) and the other is a publisher's, with the published version's record kept.

Evidence: the phillit-service review of 2026-12-06 on version 0.10.0 (local run folder `~/phillit-runs/service-0.10.0-t3/`; the service's write-up is in its `docs/known-issues/`, commit 5739ffe).
<!-- SECTION:DESCRIPTION:END -->
