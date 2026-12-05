---
id: PL-91
title: Merge keeps one year-less web page as two works
status: To Do
assignee: []
created_date: '2026-12-04T23:40:20Z'
updated_date: '2026-12-05T02:34:34Z'
labels: []
dependencies: []
type: bug
project: Coverage
ordinal: 17000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** a web page two domains keep gets no shared note and no link, and the final dedupe has to remap its key.

Merge groups records through dedupe_bib.dedupe_entries; its title pass needs title, year and first-author surname (bib_identity.fallback_key), and a web page has no year. So the same page found by two domains (same URL, or /blog/ against /discover/blog/) stays two works with no shared note and no link; the final dedupe joins them with a KEY-REMAP once the bib step has filled the fields. Measured in Task 13 of PL-43 part 2: 3 remaps in each topic-2 run (limit 2), all correct merges (DeepMind specification-gaming post, OpenAI chain-of-thought monitoring page, Lilian Weng's reward-hacking post). Group web records by normalised URL in Merge, or let the title pass match year-less web records. Data: docs/known-issues/pl43-research-split/comparison-part2.md, Build.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
2026-12-05: Johannes's order: next after PL-90 (done in 0.8.1), in a fresh session, with the usual review rounds.
<!-- SECTION:NOTES:END -->
