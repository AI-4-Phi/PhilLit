# Deferred Claude Code Opportunities

**Date**: 2026-06-10
**Origin**: Audit of PhilLit's Claude Code feature usage against current Claude Code capabilities (docs verified 2026-06-10: hooks.md, sub-agents.md, sandboxing.md, plugins.md at code.claude.com/docs).

This document records improvement opportunities identified in the audit that were deliberately **not** acted on.

---

## Smaller opportunities

### 1. `memory` field on agents (persistent cross-session learning)

Agent frontmatter now supports `memory: user | project | local`, giving the agent a persistent directory across sessions. `literature-finder` with `memory: project` could accumulate the operational knowledge that is currently relearned every review — PhilPapers rate-limit behavior, SEP slugs that 404/hang, NDPR enrichment patterns — or else written into script comments by hand. Risk: memory quality is uncurated; agents may persist wrong conclusions. Worth a small experiment on one agent.

### 2. Prompt-based hooks (`"type": "prompt"`) for annotation quality

Hooks can now be LLM-judged instead of `"type": "command"`. Scripts validate BibTeX *syntax*; nothing mechanically enforces the *annotation quality* rules in `literature-describer.md` (no superlatives, no generic phrases, a substantive CORE ARGUMENT) and `literature-annotator.md` (a comment says what the abstract does not and never summarises the work). A prompt-type SubagentStop hook could judge the agent's `last_assistant_message` (now provided in SubagentStop input) or sampled note fields. Cost: every annotator or describer completion incurs an LLM evaluation; failure modes need a loop guard (`stop_hook_active`).

### 3. `disallowedTools` on agents

Deny-style tool scoping now exists alongside allowlists. Current allowlists are fine; this is only relevant if an agent ever needs "everything except X."

### 4. `PermissionDenied` hook with `retry: true`

When a tool call is denied (e.g., by the `.bib` PreToolUse validator), a PermissionDenied hook can return `retry: true` to tell the model it may retry the denied call. Pairs with the deny-reason fix: deny with explanation + explicit retry signal = tighter self-correction loop. Marginal once the deny reason itself is delivered correctly.

### 5. PreToolUse `updatedInput` (auto-fix instead of deny)

PreToolUse hooks can now rewrite tool input (`hookSpecificOutput.updatedInput`, combined with `permissionDecision: "allow"` or `"ask"`). `validate_bib_write.py` could *repair* trivial BibTeX issues (unescaped `&`, duplicate fields) in the Write content instead of bouncing the write back to the agent. Trade-off: silent mutation of agent output vs. agent self-correction; current deny-with-reason approach keeps provenance cleaner.

### 6. SessionStart `sessionTitle`

SessionStart hooks can set a session title. When resuming an active review (`reviews/.active-review` exists), the hook could set e.g. `Lit review: epistemic-autonomy-ai`. Cosmetic.

---

## Revisit triggers

- **Memory / prompt hooks**: when iterating on review quality with evals in place.
