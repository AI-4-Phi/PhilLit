---
id: PL-57
title: The review title is the raw request, so a long prompt ships an untitled review
status: Done
assignee: []
created_date: '2026-11-30T13:01:00Z'
updated_date: '2026-11-30T13:11:00Z'
labels: []
dependencies: []
type: bug
project: Delivery
ordinal: 1800
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** `pipeline.py` passes the request's `topic` to `assemble_review.py --title` (the Build args, `"title": request(ctx).get("topic") or ctx.name`). The topic is the user's whole prompt. In the run `~/phillit-runs/my-test/reviews/ai-and-the-future-state` (2026-11-30) it was 2,128 characters; the 160-character cap dropped it (`invalid title dropped from frontmatter (length 2128 after NFC+trim; 1-160 required)` in `intermediate_files/pipeline/steps/build-assemble.out`), and the delivered `.md` has no title. On `main` the orchestrating model wrote a short `--title "[Research Topic]"`; the port replaced that choice with the raw request, and the earlier test runs used short prompts.

Scope: take the title from the planner, which already writes one (`# Literature Review Plan: <title>` in `lit-review-plan.md`), for example as a `title` field in the planner's report, validated against the same 1-160 rule; fall back to a truncated topic or the review name. Check the other users of the topic as a title (`pipeline.py` around the outcome and summary code). Fix before PL-13, the workflow parity port, merges.
<!-- SECTION:DESCRIPTION:END -->
