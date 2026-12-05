---
id: PL-87
title: Drop the describer's self-reported counts at the next describe contract bump
status: Done
assignee: []
created_date: '2026-12-04T16:57:13Z'
updated_date: '2026-12-05T11:06:34Z'
labels: []
dependencies: []
type: feature
project: Consistency
ordinal: 13000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** the describer report carries described and abstained counts, which the pipeline only compares with the output and journals (describe_count_mismatch) since 3dd22ee. They gate nothing. Removing them from the brief, the agent and the report schema is a prompt change, which bumps DESCRIBE_CONTRACT and re-describes every work, so it waits.

**Trigger:** the next change to agents/literature-describer.md or briefs/describer.md for another reason. Then drop the two fields from the brief's report line, the agent's checklist, _REPORT_SCHEMAS['describer'] and the comparison in pipeline._complete_describe.
<!-- SECTION:DESCRIPTION:END -->
