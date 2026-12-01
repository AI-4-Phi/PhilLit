---
id: PL-51
title: Pipeline residuals at the publish boundary
status: To Do
assignee: []
created_date: '2026-11-26T12:26:00Z'
labels:
  - workdir
dependencies: []
type: guard
project: Accuracy
ordinal: 2700
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** Three accepted gaps remain where a file can change around Publish without a gate seeing it. (1) A `workdir.py publish` whose parent `next` call was killed keeps copying; a later caller can take the publish lock and retry beside it. (2) The `render` record lists only the files it built, so a DOCX or PDF that appears after a render that built nothing is not caught. (3) An agent of a superseded run that is still alive can write late; in in-place mode a write after publish is possible.

Each needs a failing test first. Candidates: `workdir.py publish` takes the publish lock itself; the render record lists both artifact paths, as missing when absent; publish waits for or fences superseded attempts. The residuals are stated in `pipeline.py`'s docstring.
<!-- SECTION:DESCRIPTION:END -->
