---
id: PL-80
title: 'Identity check: compound surnames and "--" subtitles lose correct DOIs'
status: To Do
assignee: []
created_date: '2026-12-03T16:40:04Z'
labels: []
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
