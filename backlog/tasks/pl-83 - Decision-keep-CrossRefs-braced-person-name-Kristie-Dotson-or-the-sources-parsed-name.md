---
id: PL-83
title: >-
  Decision: keep CrossRef's braced person name (Kristie Dotson) or the source's
  parsed name
status: Done
assignee: []
created_date: '2026-12-04T02:20:17Z'
updated_date: '2026-12-04T07:40:17Z'
labels: []
dependencies: []
type: decision
project: Accuracy
ordinal: 1110
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** PL-80 matches S2 "Kristie Dotson" with CrossRef's family-only author `{Kristie Dotson}` and keeps CrossRef's fields, so the work gains its DOI. But the braced name then prints and sorts as one word. Pl80 test run (2026-12-03): prose "Kristie Dotson (2012)"; reference list "Kristie Dotson. 2012. ..." sorted under K, away from "Dotson, Kristie. 2011" and "2014". Before PL-80 the work kept S2's record: "Dotson, Kristie. 2012", no DOI.

The code cannot tell a braced person from a braced organization (`{World Health Organization}`); taking the source's parsed name for a braced CrossRef author was built and removed (76931a2) because it would turn an organization into "Organization, World Health".

**Decision needed:**
- A: accept as is (DOI kept, name misprinted for this shape).
- B: take the source's name when CrossRef's braced name has two or three words and none is an institution word (University, Organization, Institute, Society, Department, Academy, Association, Committee, ...).
- C: go back to conflict for a braced CrossRef first author (correct name, no DOI).
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Johannes ruled B (2026-12-04): take the source's parsed name when CrossRef's braced name has 2-3 words and none is an institution word. Accepted risk: a short organization name with no institution word (e.g. {Google DeepMind}) splits.
<!-- SECTION:NOTES:END -->
