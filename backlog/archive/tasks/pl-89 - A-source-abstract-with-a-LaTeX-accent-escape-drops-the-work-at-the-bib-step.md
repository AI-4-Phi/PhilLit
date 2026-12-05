---
id: PL-89
title: A source abstract with a LaTeX accent escape drops the work at the bib step
status: Done
assignee: []
created_date: '2026-12-04T18:15:26Z'
updated_date: '2026-12-05T11:06:34Z'
labels: []
dependencies: []
type: bug
project: Coverage
ordinal: 15000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** Semantic Scholar serves some abstracts with LaTeX accent escapes (akgun2026when: 'T\\"urkiye'). Verify and Merge carry the text verbatim, the bib step's validation refuses an abstract containing a LaTeX escape ('contains LaTeX escape \\"u: replace with ü'), and the work is dropped although it is a verified, kept work. Seen in the first PL-43 part 2 measurement run (topic 1, 2026-12-04), domain 4.

Scope: decode LaTeX accent escapes to Unicode where the abstract enters the pipeline (or in the cleaner), keeping the barrier's abstract comparison consistent with the live source (stamp_evidence.abstract_texts_agree must still match the re-fetched, escaped text).
<!-- SECTION:DESCRIPTION:END -->
