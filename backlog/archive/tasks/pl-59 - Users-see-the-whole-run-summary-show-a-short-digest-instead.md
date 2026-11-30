---
id: PL-59
title: Users see the whole run summary; show a short digest instead
status: Done
assignee: []
created_date: '2026-11-30T13:11:00Z'
updated_date: '2026-11-30T13:21:00Z'
labels: []
dependencies: []
references:
  - skills/literature-review/SKILL.md
  - skills/literature-review/scripts/pipeline_summary.py
  - skills/literature-review/scripts/pipeline_finish.py
type: feature
project: Delivery
ordinal: 5000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** `SKILL.md` step 6 (line 103) tells the main session to reproduce `intermediate_files/run-summary.md` "in full, without shortening, merging or rewording any line". In the run `~/phillit-runs/my-test/reviews/ai-and-the-future-state` (2026-11-30) that was about 620 lines: 26 unchecked-link lists, ~40 source-issue blocks, every cut or narrowed claim per section, CHECK lines, fix rounds, agent attempt counts. Johannes (as a user) asked why he was shown it. Most of it is a developer and QA log, not something a user acts on. The verbatim rule is right in spirit: the model must not paraphrase problems away.

Scope: keep `run-summary.md` as the full report on disk, unchanged. Have `pipeline_summary.py` also render, by fixed rule, a short digest (e.g. `intermediate_files/run-digest.md`, or a field in the outcome JSON): outcome; delivered files; one line each for evidence coverage (works on full text / abstract / title only, abstract-check corroborated vs cut short), missing full texts (count, pointer to the links in the full report), connectivity warnings that need user action (e.g. the S2_API_KEY / outage line), named works not identified or overridden; and a last line pointing to `run-summary.md`. Target well under 15 lines. Change `SKILL.md` step 6 (and the `committed`/published branch in step 2 that refers to it) to reproduce the digest verbatim and give the full report path; show the full report only on request. Keep the step-6 "add what the summary cannot know" items.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 A delivered review prints a digest of at most ~15 lines, built by rule, reproduced verbatim by the skill
- [ ] #2 run-summary.md is still written with its full content and the digest names its path
- [ ] #3 Every condition that needs user action (blocked or stopped outcome, connectivity failure, unidentified or overridden named work, tier-override quote refusal) still appears in the digest
<!-- AC:END -->
