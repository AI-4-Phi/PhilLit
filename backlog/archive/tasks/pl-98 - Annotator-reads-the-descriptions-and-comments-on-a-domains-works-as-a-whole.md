---
id: PL-98
title: Annotator reads the descriptions and comments on a domain's works as a whole
status: Done
assignee: []
created_date: '2026-12-05T20:18:13Z'
updated_date: '2026-12-06T20:03:33Z'
labels:
  - agents
  - notes
  - test-run
dependencies: []
priority: high
type: feature
project: Rigor
ordinal: 10000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** the notes of shared works say the same thing up to three times. The annotator's RELEVANCE restates the describer's description in 16-20 of 20 shared works, and two domains' blocks repeat each other in 17-19 of 20 (PL-96 batch, 2026-12-05; PL-92's prompt edit removed only the no-abstract boilerplate). The annotators run before the describer and in parallel, so none sees the description it must not repeat, or another domain's block; RELEVANCE and POSITION ask for what the work does and its side, which for most works is its finding.

**Direction (Johannes, 2026-12-05):** the annotator looks at a domain's works as a whole. It runs after the describer and reads the descriptions. It never describes a work. It selects or rules out works (as now), and comments (a) relating works to each other where a relation exists, (b) relating a work to the domain's topic, (c) only where no such comment exists, relating a work to the review's overall topic when it is a particularly good or bad fit.

**Open design questions:** how order and selection fit together (the describer now describes only kept works; describing every verified work is about 10% more describer work); what replaces RELEVANCE/POSITION in the note; where relations between works live; the consumers (research_bib, research_notes, annotations schema, pipeline stage order, synthesis-planner and writer, the EVIDENCE-WEB note path, delivered research notes, phillit-service port). Problem, evidence, the judged samples and the list of consumers: docs/known-issues/annotator-role/problem.md (local).
<!-- SECTION:DESCRIPTION:END -->
