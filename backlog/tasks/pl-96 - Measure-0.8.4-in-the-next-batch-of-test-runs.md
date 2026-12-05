---
id: PL-96
title: Measure 0.8.4 in the next batch of test runs
status: To Do
assignee: []
created_date: '2026-12-05T11:06:43Z'
updated_date: '2026-12-05T12:40:27Z'
labels: []
dependencies: []
priority: low
ordinal: 100
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** two changes in 0.8.3 and 0.8.4 were checked only on past runs or by tests. (1) PL-92, the annotator's domain blocks: count the relevance texts that summarise the work or repeat another domain's block, against the 0.8.2 runs. (2) PL-91, page grouping in Merge: check that every web work cited in several domains is one work and keeps EVIDENCE-WEB in each. Census scripts for both: docs/known-issues/ (local).
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
(3) The page pass now vetoes two named first authors who are not one person. Count the page groups the runs log as 'two named first authors: joined none', and check each is really two works (an unbraced two-word organisation such as 'Google DeepMind' reads as a person).
<!-- SECTION:NOTES:END -->
