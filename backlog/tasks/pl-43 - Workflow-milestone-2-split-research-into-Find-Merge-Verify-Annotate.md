---
id: PL-43
title: 'Workflow milestone 2: split research into Find, Merge, Verify, Annotate'
status: In Progress
assignee: []
created_date: '2026-11-25T21:02:00Z'
updated_date: '2026-12-04T15:29:24Z'
labels:
  - agents
  - test-run
dependencies:
  - PL-13
type: feature
project: Accuracy
ordinal: 1000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** One researcher agent runs six search stages in one 863-line prompt, the model types CrossRef checks by hand, and the same paper is researched in several domains and merged only at the end (year conflicts, key remaps). Splitting gives reusable Find and Verify components, makes verification code, and removes duplicates before annotation.

Shape in `docs/known-issues/pl13-workflow/spec.md`, Milestone 2. Measure against the milestone 1 baseline.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Part 1 (Find, Verify, Annotate, bib per domain) is merged into main as 0.7.0. Next, in the approved order: PL-69, then Part 2 (Merge, Describe, cross-domain links) with PL-70 (corroborate a kept conflict's abstract by its database id), PL-77 (citation keys unique across domains) and PL-66 (Evidence phase never shown as active) bundled in. Part 1's measurement: `docs/known-issues/pl43-research-split/comparison.md` (local). Findings from the 2026-11-25 documentation review: `docs/known-issues/pl13-workflow/docs-review.md` (local).

2026-12-04: PL-69 deferred; Part 2 is next.

2026-12-04: Part 2 plan drafted at docs/known-issues/pl43-research-split/plan-part2.md (local). Johannes ruled: colliding keys get the identity suffix; kept conflicts keep today's DOI rule; a failed describe batch blocks.

2026-12-04: Johannes approved plan v2.1 (docs/known-issues/pl43-research-split/plan-part2.md, local), subagent-driven build on branch pl43-part2.

Part 2 release hand-over for phillit-service (tell the service at the re-pin; the service's own board owns the port):
- Build: `[DEDUPE-KEY-REFUSED]` stdout line, Build result field `key_refused`, Check finding source `key`, `evaluate_blocking(cited=...)`.
- Worker: journal event `yield why="phase"`, an extra `next` call at Evidence and Check.
- Research: steps `merge` and `links`; files `research/works.json`, `works-N.json`, `links.json`, `research/describe/` (batches, index), `describe-<k>.out.json`; the new agent `literature-describer` with unit label `Describe works: batch {k}`; annotations v2; action `protocol: 2`; `retire_pre_merge_units` migration; VERIFY_VERSION 19, BIB_VERSION 3, DESCRIBE_CONTRACT 2.
- PL-70: sidecar `json/source_ids-domain-N.json`, enrichment flag `--source-ids`, ledger key `id_lookup`, evidence report key `id_route`, outcome `id_names_another_work`.
- Hooks: block_ledger_write protects the describe index and manifests.

State 2026-12-04: part 2 built on branch pl43-part2 (Tasks 1-12, whole-branch review and fixes done; 8790 tests pass; not pushed). Next: Task 13 of docs/known-issues/pl43-research-split/plan-part2.md, the measurement runs, approved by Johannes; start with one run on topic 1, then the rest. Push and release only on his word.
<!-- SECTION:NOTES:END -->
