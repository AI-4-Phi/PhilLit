---
id: PL-63
title: 'The worker survives a Linux sandbox: longer wait, one cache root'
status: Done
assignee: []
created_date: '2026-12-01T08:38:37Z'
updated_date: '2026-12-01T10:36:32Z'
labels:
  - workdir
dependencies: []
type: bug
project: Delivery
ordinal: 5000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** In Claude Code's Linux sandbox (bwrap, one PID namespace per Bash call; measured by phillit-service on SDK 0.2.189 / CLI 2.1.332) the detached pipeline worker dies when the Bash call that started it returns, and only the workspace is writable. A `next` call waits at most 120 s, while the Evidence stage took 41-139 s in 18 test runs, so reviews block after the restarts run out; `pipeline.py start` also crashes creating its lock folder under `~/.cache`. Linux users with sandboxing on are likely hit too (not tested).

Scope (Johannes, 2026-12-01: option a, a longer wait): one wait value in Python, default 480 s, host-settable with `PHILLIT_NEXT_WAIT`; `start` prints the step runner's Bash timeout (wait + 80 s) in the workflow args. One cache root, `PHILLIT_CACHE_DIR` (default `~/.cache/phillit`), for pipeline locks, search cache, rate-limit locks and the PDF index. No setup step for `CLAUDE_CODE_WORKFLOW_MAX_CONCURRENT_AGENTS` (Johannes). Release as 0.6.1 after two external reviews, a local test review and the service's probe on its box.
<!-- SECTION:DESCRIPTION:END -->
