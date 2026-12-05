---
id: PL-50
title: Agent prompt modernization for the current models
status: Done
assignee: []
created_date: '2026-11-25T21:20:00Z'
updated_date: '2026-12-05T15:20:26Z'
labels:
  - agents
  - test-run
dependencies:
  - PL-13
priority: high
type: docs
project: Accuracy
ordinal: 1500
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** The agent prompts were written for earlier models. Anthropic's prompting guides for the current models advise against emphatic wording (the researcher has 13 CRITICAL and 39 'never'; the writer 44 'never'), ask for a reason with each rule, and warn that repeated rules pile up caution. The guides also recommend quote-first grounding: the writer collects the licensed passages per work into a ledger, then drafts from the ledger.

Scope: state each rule once, with its scope and reason; keep REQUIRED only where the Sonnet measurement showed skipped stages; add the writer's quote ledger; test the writer on an Opus-tier model. Each change is measured against the workflow baseline. Findings: `docs/known-issues/pl13-workflow/docs-review.md`.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
2026-12-05 batch (pl96-t1, pl96-t3, commit b0a50d5): all 15 writers wrote the passage list in a message before their first Write (baseline p2-t1-run1/p2-t3-run1: 0 of 14); at most 5 writes per writer (baseline up to 17). Claims cut 5 and 21, narrowed 19 and 24 (baseline 1/4 and 10/11); the t3 cuts read as correct removals of claims the abstracts do not carry.
<!-- SECTION:NOTES:END -->
