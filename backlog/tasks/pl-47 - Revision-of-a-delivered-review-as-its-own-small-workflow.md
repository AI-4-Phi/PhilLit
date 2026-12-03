---
id: PL-47
title: Revision of a delivered review as its own small workflow
status: Later
assignee: []
created_date: '2026-11-25T21:02:00Z'
updated_date: '2026-12-03T14:38:16Z'
labels: []
dependencies:
  - PL-13
type: feature
project: Delivery
ordinal: 1700
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** After the parity port, revising a delivered review is the last prose-driven sequence of pipeline steps (`build-refs`, `check`, `deliver`). A small second workflow would make it code too.
**What brings it forward:** revision misbehaves in use, or the revision code is next changed for another reason.
<!-- SECTION:DESCRIPTION:END -->
