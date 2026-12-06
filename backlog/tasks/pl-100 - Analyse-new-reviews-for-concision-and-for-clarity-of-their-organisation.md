---
id: PL-100
title: Analyse new reviews for concision and for clarity of their organisation
status: Later
assignee: []
created_date: '2026-12-06T20:03:33Z'
labels:
  - agents
dependencies: []
type: verify
project: Rigor
ordinal: 9100
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** two blind readings (2026-12-06) judged reviews written before the annotator role redesign more concise and more clearly organised around one question than reviews written after it. The redesign's revision restored the citation counts (about 9 cited works per 1,000 words) and added a rule that the outline states one organising question and each section's purpose answers it, but with one review per topic and version the difference cannot be told from chance: on one topic the old review carried one question through every section, on the other the new one did.

Scope: on at least 6 new reviews written after version 0.10.0 (not replays of saved research), judge blind (a) concision: cited works per 1,000 words, citations that say little (title-only, one-clause stacks), repetition; (b) clarity of organisation: whether the introduction states one organising question and every section says what it does to answer it. Compare with the reviews of 2026-12-04/05 on the same topics where one exists. Two mechanisms to test if the organisation is weaker: the notes no longer carry a per-work relevance line, and the planner selects and covers by the annotators' position groups. The measure and judge prompts of 2026-12-06 are local, in `docs/known-issues/annotator-role/` (`pl98_focus.py`, `evidence/`).

Comes forward when: 6 new reviews exist on version 0.10.0 or later.
<!-- SECTION:DESCRIPTION:END -->
