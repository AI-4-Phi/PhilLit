---
id: PL-80
title: 'Identity check: compound surnames and "--" subtitles lose correct DOIs'
status: Done
assignee: []
created_date: '2026-12-03T16:40:04Z'
updated_date: '2026-12-04T02:20:52Z'
labels:
  - test-run
dependencies: []
type: bug
project: Accuracy
ordinal: 1050
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** The CrossRef identity check rejects correct DOIs, so the work keeps its database record but loses its DOI and CrossRef fields (about 3% of entries in one run). No wrong citation results.

Evidence: phillit-service run 8aee228e74da405c (e9bde4d): 8 works in "Not confirmed by CrossRef", all with the right DOI.
- Compound surnames (`bib_build.identity_outcome` → `_same_surname`): S2/OpenAlex keep the last word, CrossRef the whole family name: Rose / "Gonzales Rose", Tate / "Miller Tate", García / "Bayruns García", Jalloh / "Omar Jalloh", Landa / "Zubia Landa", Arias / "Velasco Arias". `_SURNAME_PARTICLES` covers only particles.
- A CrossRef author with only a `name` ("{Kristie Dotson}") and no given/family split: Dotson.
- `titles_differ_by_subtitle` does not take "--" (S2's rendering of an em dash) as a separator: fricker2016fault, DOI 10.1093/acprof:oso/9780198759645.003.0003.

Scope: with titles equal under `title_key`, accept when one surname's words are a suffix of the other's; for a `name`-only CrossRef author take its last word (check how `bib_identity` already folds names first, and route through `split_author_list` / `first_author_surname`, never a new rule); treat "--" as a subtitle separator. Each with a test that fails on e9bde4d.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Two more sites of the same compound-surname gap (found in the PL-79 reviews, 2026-12-03): `research_verify._same_people` (the PhilPapers retry's one-work test) calls "Joly Chock" (CrossRef family) and "Chock" (last word elsewhere) different people, so one work can drop as ambiguous; and the DOI ownership check (`_owns_doi` / `bib_build.identity_outcome`) compares first authors only, so a record whose sources order the authors differently (OpenAlex: Joly Chock, Matheson; CrossRef: Matheson first) can lose its DOI. Fix all three through `_same_surname`.

Agreed sequence (Johannes, 2026-12-03): fix PL-80 in a new session, then one headless test review run that checks PL-79 and PL-80 together (both change Verify identity rules), then the plugin version bump; phillit-service re-pins once after that.

Shipped 3da7840, d3f3893, 76931a2 (two review rounds: OpenAI + Kimi, then Gemini). Compound surnames and author order are accepted only with equal titles of two or more words and agreeing given names (bib_build.same_person_same_title / same_roster / authors_agree_same_title); _same_surname stays strict. Replay of run 8aee228e74da405c: 12 of 294 pairs flip conflict -> matched (the 8 card cases plus Padilla Cruz, Poodiack Parsons, a family-only Adewale), nothing else changes. Residual: a matched work whose CrossRef author is family-only keeps CrossRef's braced name ({Kristie Dotson}), since it cannot be told from an organization. Test run: ~/phillit-runs/pl80-test (started 2026-12-03 19:14).

Test run ~/phillit-runs/pl80-test (2026-12-03, published, $15.60): replay of its 427 identity pairs flips 8 conflict -> matched under the PL-80 rules (Gonzales Rose, Dotson x2, Bayruns García x2, Miller Tate, Velasco Arias, Kotzee/Sato order), nothing else. Remaining shapes: PL-82; the Dotson name: PL-83.
<!-- SECTION:NOTES:END -->
