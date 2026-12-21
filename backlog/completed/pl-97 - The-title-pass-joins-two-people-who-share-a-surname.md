---
id: PL-97
title: The title pass joins two people who share a surname
status: Done
assignee: []
created_date: '2026-12-05T12:03:00Z'
updated_date: '2026-12-05T12:11:08Z'
labels: []
dependencies: []
ordinal: 20000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** dedupe's title pass keys on (title, year, first-author surname), so 'Editor's Note' 2020 by Jane Smith and by Carl Smith join as one work. The page pass now vetoes two named first authors who are not one person, but the title pass can join the same pair afterwards. Pre-existing for every work, not only web pages. Fix idea: a given-name check (bib_build.same_person_same_title) before a title join, measured on the past runs for lost correct joins.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Measured 2026-12-05 on the 6 past runs with verified records (2,886 works): 76 title-pass joins, 0 whose first authors' given names disagree (same_person_same_title). Rare; low priority.

Johannes, 2026-12-05: not to be fixed; recorded as a known limitation in dedupe_bib.dedupe_by_title_key's docstring.
<!-- SECTION:NOTES:END -->
