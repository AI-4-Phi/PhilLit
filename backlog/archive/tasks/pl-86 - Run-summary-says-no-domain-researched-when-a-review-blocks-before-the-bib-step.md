---
id: PL-86
title: Run summary says no domain researched when a review blocks before the bib step
status: Done
assignee: []
created_date: '2026-12-04T16:57:13Z'
updated_date: '2026-12-05T11:06:34Z'
labels: []
dependencies: []
type: bug
project: Consistency
ordinal: 12000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** a review that blocks in Describe (Research, after the annotators and before the bib step) shows 'Coverage: 0 of 7 domains researched, 0 sources' and '7 domains without accepted research (see Agents)' in run-summary.md and the digest, although every finder and annotator was accepted. The user reads that the research failed.

Seen in the first PL-43 part 2 measurement run (topic 1, 2026-12-04). The rule is pipeline_summary._domain: a domain counts as accepted only when its find report AND its bib-N record exist. In Part 2 the bib step runs after Merge, Annotate and Describe, so any block in between reads as 'no research'.

Scope: name the stage reached (for example 'research stopped before the bib step: 7 domains annotated, 0 bibliographies built') instead of the coverage line, and keep 'without accepted research' for a domain whose finder or annotator gave no valid report.
<!-- SECTION:DESCRIPTION:END -->
