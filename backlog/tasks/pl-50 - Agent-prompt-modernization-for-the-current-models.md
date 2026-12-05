---
id: PL-50
title: Agent prompt modernization for the current models
status: In Progress
assignee: []
created_date: '2026-11-25T21:20:00Z'
updated_date: '2026-12-05T13:23:38Z'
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
