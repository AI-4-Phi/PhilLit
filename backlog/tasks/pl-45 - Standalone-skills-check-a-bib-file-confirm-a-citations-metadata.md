---
id: PL-45
title: 'Standalone skills: check a bib file, confirm a citation''s metadata'
status: In Progress
assignee: []
created_date: '2026-11-25T21:02:00Z'
updated_date: '2026-12-05T13:23:38Z'
labels:
  - agents
dependencies:
  - PL-13
priority: medium
type: feature
project: Delivery
ordinal: 1400
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** The parts of PhilLit have value alone. A Claude session should be able to confirm a citation's metadata or check a `.bib` file without running a review, and the skills should describe themselves so that Claude uses them proactively.

Scope: thin skills over scripts that already exist (`hooks/bib_validator.py`, `skills/philosophy-research/scripts/verify_paper.py`, the metadata cleaner `hooks/metadata_cleaner.py`); no review run needed. Split from the former combined card on 2026-11-30: finding literature waits for the research split (PL-43) and has its own card.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Findings from the 2026-11-25 documentation review that bear on this card: `docs/known-issues/pl13-workflow/docs-review.md` (local).
<!-- SECTION:NOTES:END -->
