---
id: PL-68
title: A used-up OpenAlex budget blocks Research on reissued books
status: Done
assignee: []
created_date: '2026-12-02T02:32:03Z'
updated_date: '2026-12-02T11:59:38Z'
labels:
  - accuracy
dependencies: []
priority: medium
ordinal: 12000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** in the split Research stage (PL-43, "Workflow milestone 2"), Verify checks the reissue rule (an S2-sourced book whose CrossRef year is a later reissue) through an OpenAlex record, because S2 records carry no publisher. When the OpenAlex daily budget is exhausted that lookup is unavailable, the work stays pending, and after three stalls (VERIFY_STALL_LIMIT, 120 s apart) Research blocks. `.env.example` promises a run "keeps going without OpenAlex". Option: treat a budget-exhausted (not transient) OpenAlex as "reissue unchecked" and keep the work as `source_only` with that detail; transient outages stay pending. Then caveat `.env.example` if any case remains. Found by the final review of part 1 (2026-12-01).
<!-- SECTION:DESCRIPTION:END -->
