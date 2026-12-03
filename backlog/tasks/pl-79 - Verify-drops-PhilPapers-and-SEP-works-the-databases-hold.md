---
id: PL-79
title: Verify drops PhilPapers and SEP works the databases hold
status: In Progress
assignee: []
created_date: '2026-12-03T16:40:03Z'
updated_date: '2026-12-03T22:27:53Z'
labels: []
dependencies: []
type: bug
project: Coverage
ordinal: 1000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** Verify dropped 12 works of one run as `no_match` (phillit-service run 8aee228e74da405c, e9bde4d). Diagnosis against the run's files:

- 9 PhilPapers hits ("Author, Title" page titles). The "Name, Title" retry ran for all 9; it failed on its matching rules. Fixed in `research_verify.py` (8f6cc0a, Johannes's rulings 2026-12-03): in the retry a hit may share ANY named author, and the record title may carry a leading chapter number or a trailing parenthetical. Replay with live lookups: Luzzi, Matheson & Joly Chock, Dea now resolve.
- 3 SEP bibliography lines: the parser cut quoted titles at the first comma and kept the ditto author "–––". Fixed in `fetch_sep.py` (81cf63c); the cache key carries the parser version.

Residuals: Radi, Bayruns García, Goetze (no database has them), Fricker (bilingual record title), Lambrecht (PhilPapers title differs by a content word); Carel & Kidd stays `insufficient_identity` (two OpenAlex records, 2021 and 2023). A record title with a chapter number keeps it in the bib ("14 On Silence: ...").

Open: the outside reviews of 81cf63c + 8f6cc0a; then Done.
<!-- SECTION:DESCRIPTION:END -->
