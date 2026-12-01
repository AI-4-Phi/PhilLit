---
id: PL-65
title: Run the worker's steps inside next on a call-bound host
status: Later
assignee: []
created_date: '2026-12-01T13:49:33Z'
labels: []
dependencies: []
type: feature
project: Platform
ordinal: 9000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** On a call-bound host (Claude Code's Linux sandbox, where the detached worker dies when its `next` call returns) the detached worker buys nothing: `next` waits for it anyway, and the worker dies with the call. Running the deterministic steps inside the `next` process there, bounded by the call's end, would remove the yield, the floors, the restart accounting and the spawn wait on such hosts (suggested by an outside review of the PL-55 slicing spec, 2026-12-01). Today's answer is the call-bound mode in `pipeline.py` (`call_bound`, `STEP_FLOOR`, `--until`).

**Trigger:** bring it forward if the call-bound mode causes another incident on phillit-service, or when the worker design is next changed for another reason. It changes the PL-13/PL-63 worker design, so it needs Johannes's ruling before work starts.
<!-- SECTION:DESCRIPTION:END -->
