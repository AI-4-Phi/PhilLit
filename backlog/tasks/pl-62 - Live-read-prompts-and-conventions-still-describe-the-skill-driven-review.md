---
id: PL-62
title: Live-read prompts and conventions still describe the skill-driven review
status: To Do
assignee: []
created_date: '2026-11-30T15:12:00Z'
updated_date: '2026-11-30T15:33:00Z'
labels:
  - agents
dependencies: []
type: docs
project: Consistency
ordinal: 1850
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** A doc audit before the merge (2026-11-30) found statements in files a running review reads live that the workflow port made false. They wait until no review is running from the checkout; Johannes ruled that everything is in place before the merge, so this gates PL-13, the workflow parity port.

Scope (exact replacement texts are in the audit; re-check each against HEAD):
- `agents/synthesis-writer.md`: lines telling the writer to "say so in your completion message" (overrides, missing keys, remarks), while its brief says the final message is not read. Recommendation: drop those clauses (the run summary already reports an override work the review does not cite); the alternative is a free-text field in the writer's report schema.
- "Orchestrator" wording that is now false in the four research and writing agents: the STOP lines, the researcher's "seed paper the orchestrator named" (no brief passes seeds), "the orchestrator proceeds to synthesis", the synthesis planner's "Input (from orchestrator prompt)", the writer's "the orchestrator generates the bibliography".
- `skills/literature-review/SKILL.md` line 9: it shows the digest, not the summary. The advisor-cost wording in that file and in `skills/setup/SKILL.md`: about half more, not a third.
- Legacy phase names ("Phase 3-to-4", "Phase 6") in `docs/conventions.md`, `agents/domain-literature-researcher.md` and `agents/synthesis-writer.md`; then delete the mapping sentence in `docs/ARCHITECTURE.md`.
- `docs/conventions.md`: restates the hook wiring that only the permissions guide's Hook Configuration table owns; point to it.
- Code comments: `pipeline.py` PHASES ("titles shown in the progress view": six of nine are shown), `assemble_review.py` ("autopilot run"), `workdir.py` ("Full Autopilot").
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
2026-11-30: Johannes ruled: drop the writer's 'say so in your completion message' clauses (no free-text field).
<!-- SECTION:NOTES:END -->
