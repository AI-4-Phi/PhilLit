# Permissions Configuration Guide

This document explains PhilLit's permission rules — merged into your workspace's `.claude/settings.json` by `/phillit:setup` (canonical set: `PHILLIT_RULES` in `skills/setup/scripts/setup_workspace.py`) — and the hooks defined in `hooks/hooks.json`. Setup also writes one setting, `env.CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1` (`PHILLIT_ENV`), unless you set that key yourself.

## Permission Structure

PhilLit sets no `defaultMode`: the permission mode is your choice. A mode in the workspace's project settings would outrank your own `~/.claude/settings.json`, and the rules below avoid repeated prompts in any mode that respects them.

### Deny Rules (Highest Priority)
```json
"deny": [
  "Bash(sudo *)",    // Prevent privilege escalation
  "Bash(dd *)",      // Prevent disk operations
  "Bash(mkfs *)",    // Prevent filesystem formatting
  "Edit(**/enrichment_ledger-*.json)",   // Evidence-tier attestation ledgers
  "Edit(**/cleaning_ledger-*.json)",     // (see below)
  "Edit(~/.local/state/phillit/reviews/**/enrichment_ledger-*.json)",  // Same pair, local work folder
  "Edit(~/.local/state/phillit/reviews/**/cleaning_ledger-*.json)"
]
```
Blocks destructive operations and hand-written evidence attestations. These cannot be approved even if requested.

**Why the ledgers are denied.** A cleaning-ledger record is the sole
attestation behind `EVIDENCE-EXISTENCE`, so a hand-written record there buys a
citability tier that no API match ever corroborated. An enrichment-ledger
record decides `EVIDENCE-ABSTRACT` *candidacy* only, so a hand-written one
cannot reach that tier by itself — the barrier re-fetches (see `CLAUDE.md`,
`skills/literature-review/`) — but it can still spend the corroboration budget
and misreport. Both files are
written *from inside Python*
by the scripts that own them, so the supported pipeline is unaffected — but
note this also blocks **you** from hand-editing a ledger while debugging;
re-run the owning script or `git checkout` it. The allow rule `Edit(reviews/**)`
below positively permits the ledger path, so this only works because deny is
evaluated before allow. The `~/.local/state/phillit/reviews/**` pair does the
same for the local work folder; `**/` is anchored to the project and does not
reach it. The rule is belt-and-braces: the mechanism that covers
workspaces which have not re-run `/phillit:setup` is the plugin-shipped
`hooks/block_ledger_write.py` gate.

**What this is not.** Neither the rule nor the gate is a security boundary.
`Bash` is allowed broadly by design, so a `cat >`, heredoc or `python -c`
write reaches the ledger without passing any PreToolUse gate — a complete
bypass for anything deliberate. What these controls buy is protection against
accidental edits and tool-default behaviour, i.e. incidence reduction. The
glob syntax was verified against a live Claude Code permission matcher
(2.1.282). The `**/` pair denies a ledger write inside the workspace (probed
with `--settings`). The `~/.local/state/phillit/reviews/**` pair denies one
in the local work folder (probed in a trusted workspace whose own
`.claude/settings.json` carried the rules, with no plugin loaded). The hook
remains the mechanism for workspaces that have not re-run `/phillit:setup`.
The real closure is barrier-side live
corroboration, which makes the ledger a cache rather than an authority: shipped
for the abstract tier, never for the existence tier — whose ledger records are
therefore still load-bearing on their own.

### Allow Rules (Auto-Approved)
```json
"allow": [
  "Read",            // Read any file
  "Grep",            // Search file contents
  "Glob",            // Find files by pattern
  "WebSearch",       // Search the web
  "WebFetch",        // Fetch web content
  "Bash",            // All Bash commands (see safety layers below)
  "Edit(reviews/**)",   // Create and edit files in reviews/ and subdirectories
  "Edit(~/.local/state/phillit/reviews/**)",  // The local work folder: reviews run here, then publish into reviews/
  "Edit(literature-searches/**)",       // find-literature's search folders
  "Skill(phillit:literature-review)",   // Front-door skill of the review
  "Skill(phillit:philosophy-research)", // Academic search skill
  "Skill(phillit:verify-citation)",     // Check one or a few citations
  "Skill(phillit:check-bibliography)",  // Check a .bib file
  "Skill(phillit:find-literature)",     // Standalone search for one question
  "Agent(phillit:literature-finder)",   // The finder that find-literature starts
  "Workflow(phillit:review-pipeline)"   // The one workflow the review runs as
]
```

**Why a `Workflow` rule?** The review runs as the plugin workflow `phillit:review-pipeline`. Without an allow rule the `Workflow` call goes through normal permission evaluation, and an interactive session is asked "Review dynamic workflow before running". A skill's `allowed-tools` cannot grant the rule, because the skill's turn ends when the workflow starts.

**Why `Edit(reviews/**)` and no `Write(reviews/**)`?** Claude Code matches file permission checks against `Edit(path)` rules only — an `Edit` rule covers all file-editing tools (Write, Edit, NotebookEdit). A `Write(path)` rule is never consulted and triggers a startup warning in every session (verified in Claude Code 2.1.210). Earlier PhilLit versions shipped `Write(reviews/**)` alongside; `/phillit:setup` now removes it on re-run (`OBSOLETE_RULES` in `setup_workspace.py`).

**Why `Bash` (all commands)?** Research subagents (the finder) construct multi-line scripts with variable prefixes (setting variables, then invoking the `bin/phillit-run` wrapper) that no finite set of prefix patterns can enumerate, causing persistent permission prompts. (Note: current Claude Code splits compound commands — `&&`, `;`, pipes, newlines — and matches each subcommand against rules independently, and wildcards may appear at any position. That makes patterns more capable than when this design was chosen, but enumerating every command shape agents generate remains fragile — this design decision stands; see CLAUDE.md "Do not revert to enumerated Bash patterns".) Using bare `Bash` allows all commands, but the `deny` and `ask` rules still provide safety (see evaluation order below).

### Ask Rules (Require Approval)
```json
"ask": [
  "Bash(rm *)",      // File deletion requires approval
  "Bash(rmdir *)"    // Directory deletion requires approval
]
```
Destructive file operations require user approval rather than being blocked entirely.

## Permission Evaluation Order

1. **Deny** rules are checked first (block completely)
2. **Ask** rules are checked next (require user approval)
3. **Allow** rules are checked last (auto-approve without prompt)

The first matching rule wins. So `Bash(sudo *)` in `deny` blocks sudo even though `Bash` is in `allow`. And `Bash(rm *)` in `ask` still prompts even though `Bash` is in `allow`.

## Security Layers

With `Bash` in the allow list, safety comes from four layers:

1. **Deny rules**: `sudo`, `dd`, `mkfs` are blocked unconditionally, as are file-tool writes to the evidence-tier ledgers
2. **Ask rules**: `rm`, `rmdir` still require approval
3. **Scoped writes**: file-editing tools are only auto-approved in `reviews/`, in find-literature's `literature-searches/` and in the local work folder `~/.local/state/phillit/reviews/` (via `Edit(reviews/**)`, `Edit(literature-searches/**)` and `Edit(~/.local/state/phillit/reviews/**)`)
4. **Hook gates**: the PreToolUse/PostToolUse gates in the table below, which ship with the plugin and so apply even where no permission rules were merged — `.bib` validation and write-protection for the ledgers, the pipeline's records and Describe's store

Note what none of these reach: `Bash` is deliberately unenumerated, so anything a shell command does is outside all four layers. That is a considered trade (see "Why `Bash`" above), not an oversight, and it is why the ledger controls are described as incidence reduction rather than as a boundary.

## Hook Configuration

Beyond permissions, `hooks/hooks.json` configures hooks that run automatically (the intrusive ones no-op outside a `.phillit/` workspace):

| Hook | Trigger | Script | Purpose |
|------|---------|--------|---------|
| SessionStart (all events) | Session begins, resumes, clears, compacts | `setup-environment.sh` | Thin bootstrap: bridge `$PHILLIT_ROOT`/`$PHILLIT_UV` (and `$PHILLIT_ACTIVE` inside a workspace) into `$CLAUDE_ENV_FILE` |
| PreToolUse (`Write`) | Before any Write tool call | `validate_bib_write.py` (via `fast_gate.sh`, needle `.bib`, then `phillit-run`) | Validate BibTeX before writing `.bib` files (deny with reasons) |
| PreToolUse (`Bash`) | Before any Bash tool call | `block_background_bash.py` (via `fast_gate.sh`, needle `run_in_background`, then `phillit-run`) | Block `run_in_background` in subagents |
| PreToolUse (`Write`) | Before any Write tool call | `block_ledger_write.py` (via `fast_gate.sh`, needle `_ledger-`, then `phillit-run`) | Refuse tool-writes to `enrichment_ledger-*.json` / `cleaning_ledger-*.json` — the evidence-tier attestation authority |
| PreToolUse (`Write`) | Before any Write tool call | `block_ledger_write.py` (same script; `fast_gate.sh` needle `pipeline`) | Refuse tool-writes to the pipeline's `records/`, `state.json` and `journal.jsonl` under `intermediate_files/pipeline/` — a record is what marks a unit as finished. Agents write only `reports/`, `plan.json` and `outline.json` there, which stay allowed |
| PreToolUse (`Write`) | Before any Write tool call | `block_ledger_write.py` (same script; `fast_gate.sh` needle `describe`) | Refuse tool-writes to Describe's index `intermediate_files/research/describe/index/` and its batch manifests `intermediate_files/research/describe/batch-<k>.json` — an index entry is a description the pipeline counts as done. The describer writes only `research/describe-<k>.out.json` and its report, which stay allowed |
| PreToolUse (`Write`) | Before any Write tool call | `block_ledger_write.py` (same script; `fast_gate.sh` needle `files/views`) | Refuse tool-writes to the views under `intermediate_files/views/` — the planner's and writers' bibliography files, which code writes when it issues the unit. The needle holds a separator, so a Windows path (JSON-escaped backslashes) skips this guard: accepted, the views are not attested state |
| PreToolUse (`Edit`) | Before any Edit tool call | `block_ledger_write.py` (same wiring) | Same four guards (each with its own `hooks.json` entry and needle) for the Edit-tool spelling; blocking needs PreToolUse, so this cannot live in the PostToolUse `Edit` row below |
| PreToolUse (`NotebookEdit`) | Before any NotebookEdit tool call | `block_ledger_write.py` (same wiring) | Same four guards for the third file-editing tool — the deny rules are written `Edit(...)`, which Claude Code applies to the whole Write/Edit/NotebookEdit family, but a hook matcher names one tool and so needs its own row |
| PostToolUse (`Edit`) | After any Edit tool call | `validate_bib_write.py` (via `fast_gate.sh`, needle `.bib`, then `phillit-run`) | Validate `.bib` files after edits (block with reasons) |

## Agent-Specific Configuration

Agents specify `model`, `effort` and `tools` in their frontmatter (see `agents/`); none inherits a model. All are internal to the review workflow, which starts them by qualified name.

| Agent | Model, effort | Tools |
|-------|-------|-------|
| `literature-review-planner` | `opus`, medium | Read, Write |
| `literature-finder` | `sonnet`, medium | Bash, Read, Write, Edit, Glob, Grep, WebSearch, WebFetch, ToolSearch and the two verbatim fetch tools (`web_evidence.VERBATIM_FETCHERS`; skipped when a user lacks them) |
| `literature-annotator` | `sonnet`, medium | Read, Write, Edit, Glob, Grep |
| `literature-describer` | `sonnet`, medium | Read, Write, Glob, Grep |
| `synthesis-planner` | `opus`, medium | Glob, Grep, Read, Write |
| `synthesis-writer` | `sonnet`, high | Glob, Grep, Read, Write |
| `review-assembler` | `sonnet`, medium | Read, Edit, Write, Grep |
| `step-runner` | `haiku`, medium | Bash |

The finder's effort level sets how much literature a review finds: at high effort a finder searches markedly longer and returns many more candidate works than at medium, and the review's cost rises with it. The finder stays at medium (Johannes's ruling) until it is configurable (PL-72, "Configurable effort level for the literature finder"); do not raise it without his word.

The assembler has no shell, so a bib edit it makes goes through the `.bib` Write/Edit gates. The step-runner runs one `pipeline.py next` per turn; the broad `Bash` allow rule covers it, and its command may never be moved to the background.

**`permissionMode` does not apply in the plugin.** Claude Code ignores `permissionMode` (and `hooks` and `mcpServers`) in plugin subagents, so no agent sets it. Every agent runs in the session's permission mode. Where that mode lets edits through at all (plan mode does not), the `Edit` rules that `/phillit:setup` merges approve an agent's file edits without a prompt (`Edit(reviews/**)`, `Edit(~/.local/state/phillit/reviews/**)`).

Agents inherit the project-level `allow`/`deny`/`ask` rules from the workspace settings. The `Bash` allow rule is inherited by all subagents, so the `literature-finder` can run multi-line Bash scripts without prompts. The `deny` and `ask` rules are also inherited, maintaining safety.
