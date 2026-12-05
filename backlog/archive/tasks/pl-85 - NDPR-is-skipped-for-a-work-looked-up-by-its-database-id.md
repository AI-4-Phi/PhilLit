---
id: PL-85
title: NDPR is skipped for a work looked up by its database id
status: Done
assignee: []
created_date: '2026-12-04T15:05:07Z'
updated_date: '2026-12-05T12:12:22Z'
labels: []
dependencies: []
type: feature
project: Coverage
ordinal: 11000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** enrichment looks up a DOI-less work only by its verified database id and tries no other route (the no-fallback rule that keeps a title search from fetching another work's abstract). The NDPR review pass is excluded for those works too, so a book with an id but no usable abstract loses an NDPR review it would otherwise get.

Scope: decide whether NDPR, which is matched by its own identity rules, counts as "another route" under that rule. If not, allow it for id-lookup works whose id lookup gave no abstract.

**Brings it forward:** a run in which a DOI-less book loses an NDPR review this way.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Johannes, 2026-12-05: not to be fixed; recorded in docs/known-limitations.md.
<!-- SECTION:NOTES:END -->
