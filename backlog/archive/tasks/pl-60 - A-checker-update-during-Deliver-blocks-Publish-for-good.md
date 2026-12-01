---
id: PL-60
title: A checker update during Deliver blocks Publish for good
status: To Do
assignee: []
created_date: '2026-11-30T13:34:00Z'
labels: []
dependencies: []
type: guard
project: Delivery
ordinal: 2750
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** `pipeline_finish.publish_ready` refuses with "the checker code changed after the clean check" when `checker_digest` (the bytes of `pipeline_steps.py`, `pipeline_parse.py` and the four checkers) differs from the digest Deliver started from. Once Deliver has started the run never goes back to Check (`pipeline.py` rule 9), so a run cut short during Deliver, followed by a plugin update that changes a checker, refuses Publish on every start, while the summary says that starting the review again continues it. `main` had no such gate. Found by a read-only audit of the workflow port (2026-11-30); no incident yet, and the window is the few seconds of Deliver.

The gate is an accuracy gate and fails closed by policy (CLAUDE.md, Gate-failure policy), so keep it. Scope: make the outcome honest and recoverable, for example a reason that names the cause and the way out (abandon and run again, or re-check the delivered text under the new code), and a summary that does not promise that a restart continues the review.
<!-- SECTION:DESCRIPTION:END -->
