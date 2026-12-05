---
id: PL-72
title: Configurable effort level for the literature finder
status: To Do
assignee: []
created_date: '2026-12-03T09:47:16Z'
updated_date: '2026-12-05T12:36:30Z'
labels:
  - agents
dependencies: []
priority: high
type: feature
project: Coverage
ordinal: 2200
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** The finder's effort level sets how much literature a review finds. High effort searches markedly longer and finds many more candidate works than medium, at a much higher cost. The finder runs at medium (Johannes's ruling) so that a review stays affordable, but some users will want the fuller search and accept the cost.

Scope: make the finder's effort a setting the pipeline reads, and let users choose it, for example in `/phillit:setup` and in the workspace settings, with medium as the default. Plugin agents fix `effort` in their frontmatter, so first find out how the workflow can start the finder at a chosen effort (a second agent definition, or an effort the Workflow tool's agent call accepts). Document the trade-off for users without measured numbers. phillit-service needs the same choice, through its own settings.
<!-- SECTION:DESCRIPTION:END -->
