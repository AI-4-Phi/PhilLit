---
id: PL-96
title: Measure 0.8.4 in the next batch of test runs
status: Done
assignee: []
created_date: '2026-12-05T11:06:43Z'
updated_date: '2026-12-05T15:23:09Z'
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

2026-12-05 batch (pl96-t1 epistemic autonomy $20.3, pl96-t3 epistemic injustice $17.8; commit b0a50d5; baseline p2-t1-run1, p2-t3-run1). (1) PL-92, blind Sonnet judge on 20 evenly spaced shared works per run (docs/known-issues/pl96-measure/shared_notes.py): restates the description new 20/20 and 16/20 vs base 17/20 and 16/20; two blocks repeat each other new 19/20 and 17/20 vs base 19/20 and 18/20; no-abstract boilerplate new 0 and 0 vs base 3 and 4. The edit removed the boilerplate only; the repetition stays. (2) PL-91 and (3) the two-author veto: not exercised: the two topics gave one web record in all, no page group.
<!-- SECTION:NOTES:END -->
