---
id: PL-99
title: >-
  Monitor whether cutting Low works from writers' files leaves out works a
  review should discuss
status: Later
assignee: []
created_date: '2026-12-05T23:43:12Z'
labels:
  - agents
dependencies: []
type: verify
project: Coverage
ordinal: 9000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** with PL-98 (annotator role redesign) a section's writer receives only the works the outline names plus the High and Medium works of its domains, and the synthesis planner reads Low works as one line each. A work the annotator rated Low, or one the planner did not name, can no longer be cited by a writer's own choice, so a review may be under-inclusive. Before the change writers cited 9-50 works per run that the outline did not name, 23 of 100 of them Low (four runs, 2026-12-04/05).

Scope: after PL-98 ships, compare reviews against the works a reader would expect (a domain expert's list, an earlier run on the same topic, the Low works with high citation counts) and record misses. If works that should be discussed are missed, think of mitigations (a looser cut, a planner pass over Low works, criteria changes).

Comes forward when: PL-98 has shipped and a few reviews have run on it, or a user reports a work that a review should have discussed and its bibliography rated Low.
<!-- SECTION:DESCRIPTION:END -->
