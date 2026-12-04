---
id: PL-81
title: 'Verify: title-search hits with one DOI counted as different works'
status: Done
assignee: []
created_date: '2026-12-04T02:20:17Z'
updated_date: '2026-12-04T02:28:27Z'
labels: []
dependencies: []
type: bug
project: Coverage
ordinal: 1060
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** Verify dropped works as `insufficient_identity` ("ambiguous title: 3 hits ... describe different works") when CrossRef, S2 and OpenAlex returned one work under one DOI but disagreed on its year (online-first against print: 1 to 3 years, Elling, Sertler, Kidd) or on its roster (OpenAlex adds "Southwestern Philosophical Society" as co-author, McWilliams). Measured: 5 of 12 drops in the pl80 test run (2026-12-03, ~/phillit-runs/pl80-test), 14 of 38 in phillit-service run 8aee228e74da405c.

Fix: in `research_verify._one_work`, one DOI from two different sources forgives the year and, in the retry, institution co-authors (`_humans`). Human rosters, the first-author surname and the same-source id still bind; two DOIs stay two works. VERIFY_VERSION 16. Replay of both runs' drops: 16 works recovered, all hand-checked; the rest are on PL-82. Reviews: OpenAI (round 1, narrowed after it), Gemini (round 2).
<!-- SECTION:DESCRIPTION:END -->
