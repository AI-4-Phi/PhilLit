---
id: PL-103
title: A prefix compound surname is printed wrong in the reference list
status: Done
assignee: []
created_date: '2026-12-07T08:57:02Z'
updated_date: '2026-12-07T10:01:06Z'
labels: []
dependencies: []
type: bug
project: Accuracy
ordinal: 1000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** a review printed "de Sio, F. D., and G. Mecacci. 2021" with no DOI, and the prose followed it ("de Sio and Mecacci (2021)"). The author is Filippo Santoni de Sio, as CrossRef gives at 10.1007/s13347-021-00450-x, and the same review cites "Pozzi and Santoni de Sio (2026)". Semantic Scholar gives "F. D. de Sio". `known-limitations.md` ("Name shapes that cost a CrossRef DOI") says such a case costs only the DOI and "the citation stays correct"; here the citation is wrong.

Scope: when the identity check fails only on a prefix compound surname, take CrossRef's author names (and DOI), or match the compound against the source's surname; then correct the known-limitations entry.

Evidence: the phillit-service review of 2026-12-06 on version 0.10.0 (local run folder `~/phillit-runs/service-0.10.0-t3/`; the service's write-up is in its `docs/known-issues/`, commit 5739ffe).
<!-- SECTION:DESCRIPTION:END -->
