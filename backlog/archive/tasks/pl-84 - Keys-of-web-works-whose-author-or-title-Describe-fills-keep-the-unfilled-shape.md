---
id: PL-84
title: Keys of web works whose author or title Describe fills keep the unfilled shape
status: Done
assignee: []
created_date: '2026-12-04T15:05:07Z'
updated_date: '2026-12-05T12:12:22Z'
labels: []
dependencies: []
type: feature
project: Consistency
ordinal: 10000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** Merge assigns citation keys before Describe fills a web work's missing author or title, so such a work keeps an author-less or "untitled" key (for example `2021luck4347e5`) even after the fill. The bib and the citations stay correct; only the key reads badly in the reference source.

Scope: rekey after the fill, or fill before keying. Either way the keys_digest stales the outline and sections, so a rekey must happen before Outline.

**Brings it forward:** a count from the first real runs of the merged Research stage (PL-43, the research split) showing how many keys this affects.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Johannes, 2026-12-05: not to be fixed; recorded in docs/known-limitations.md.
<!-- SECTION:NOTES:END -->
