---
id: PL-77
title: Citation keys unique across domains before Outline
status: In Progress
assignee: []
created_date: '2026-12-03T12:49:37Z'
updated_date: '2026-12-04T15:29:24Z'
labels:
  - barrier
dependencies: []
type: bug
project: Accuracy
ordinal: 2150
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** Keys are unique only within a domain. Two different works in two domains can derive the same key (measured: 2 to 4 per run, e.g. `noller2026extended` for "Extended Judgment" and "Extended Virtues"). `dedupe_bib`'s same-key pass then merges them as one work, so one vanishes, and the outline and writers have already seen the ambiguous key. No delivered misattribution measured yet (the lost works were uncited). The same-key merge is unchanged from before PL-43; the split made the collisions systematic.

Scope: give every work one key across the review before Outline, either in the bib step (a key another domain already holds for a different identity gets a suffix; needs the other domains' bibs as bound inputs) or in Part 2's Merge step, which may absorb this card (PL-43, "Workflow milestone 2: split research into Find, Merge, Verify, Annotate"). Make `dedupe_bib`'s same-key pass refuse to merge two works (`doi_names_two_works`-style test) as a backstop.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Built on branch pl43-part2 with PL-43 part 2; ships when that branch is measured (PL-43 Task 13 runs) and released.
<!-- SECTION:NOTES:END -->
