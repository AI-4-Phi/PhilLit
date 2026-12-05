---
id: PL-78
title: Residuals from the outside review of the Research split
status: Done
assignee: []
created_date: '2026-12-03T12:49:37Z'
updated_date: '2026-12-05T12:12:22Z'
labels:
  - agents
dependencies: []
type: guard
project: Accuracy
ordinal: 5100
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** The 0.7.0 outside reviews (OpenAI, Kimi) found these; each was checked against the code and judged real but small. Fixed before release: wrong-work selection in Verify, hint-only DOIs, two works sharing a DOI, a conflict's DOI by another first author, a worker crash on a malformed annotation, broaden-round file labels, abstract caching for the bib step.

Open:
- Verify asks CrossRef by DOI only after a source record is found: a DOI-only pointer that OpenAlex and S2 do not know is `no_match` without asking CrossRef; arXiv is looked up only through S2 (`research_verify._fetch_source`).
- Web spans: the 6-40-word grammar and containment run only at the barrier, after the annotator can no longer be retried (`research_bib.validate_annotations`).
- The finder's required stages and Stage 4 line are prompt-only; the run summary shows the finder's self-reported `sources` count, not the computed one (`pipeline._finder_errors`, `pipeline_summary`).
- The cleaner's `doi_names_another_title` abstention leaves the DOI in the bib (Verify already strips it on its own path).
- Outline and write records bind only their briefs, not the bib-N records they read; a rebuilt bib after Outline is not caught by currency.
- A broadened round's search outputs are not hash-checked against the earlier round's pointers (the brief now asks for `r2` labels).
- On a call-bound host the bib step still restarts a killed domain from scratch; the abstract cache makes the restart fast for works with an abstract, but "no abstract" is not cached, so a domain of many books still re-asks every source, and enrichment takes no `until`.
- A record fetched by the hint's DOI must carry the hint's title: a translated or bilingual title, or a subtitle plus a dropped article, sends it to the title search, which may not find it.
- Surname comparison (`_same_surname`) does not fold `ł` (Łukasiewicz/Lukasiewicz; ø, ß, umlaut digraphs and particles do fold), and compares only the first author: an edited volume or a translation listed under another first name can be excluded.

Comes forward when: a test run or a service run shows one of them, or Part 2 touches the code concerned.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Johannes, 2026-12-05: not to be fixed; recorded in docs/known-limitations.md.
<!-- SECTION:NOTES:END -->
