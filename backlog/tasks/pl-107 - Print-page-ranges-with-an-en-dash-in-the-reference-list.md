---
id: PL-107
title: Print page ranges with an en dash in the reference list
status: To Do
assignee: []
created_date: '2026-12-22T17:20:12Z'
labels:
  - Delivery
dependencies: []
type: bug
ordinal: 1000
workflow_history:
  - at: '2026-12-22T17:20:13Z'
    status: To Do
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** the References section of a delivered review prints page ranges as the source record spells them: "113--131" (BibTeX style) or "611-627" (one hyphen). Chicago style wants an en dash ("611–627"), and `--` in finished prose looks like a mistake.

**Where:** `skills/literature-review/scripts/generate_bibliography.py` puts the `pages` field into the reference unchanged, in `_format_article` and `_format_incollection`; check the other formatters. `clean_bibtex_str` does not touch dashes.

**Evidence** (phillit-service production, 2026-12-22, digit--digit matches in the 14 newest reviews): 21 to 76 per review from 2026-08-19 to 2026-12-01, then 1, 1 and 0 in the three since 2026-12-03, whose ranges mostly print one hyphen. Why the spelling changed was not traced; no conversion exists, so `--` still slips through ("43--68" in review 499c641f26c944a5).

**Scope:**
- Convert at display only, in the printed reference. The delivered `.bib` keeps its spelling: `--` is correct BibTeX there.
- Convert only the `pages` value, never titles, DOIs or URLs.
- Convert only a clear range (two arabic or two roman numbers). A hyphen can belong to a page label ("12-1", "A-12"), so leave any other shape as it is.
- `tests/test_generate_bibliography.py` asserts the raw form ("359--374", "39--51"); those assertions change with the fix.
- Check whether anything downstream matches the printed page string (lint, Check, the Word export) before changing it.

Reviews already delivered are not rewritten.
<!-- SECTION:DESCRIPTION:END -->
