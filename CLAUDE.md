**PhilLit** is a multi-agent system to (a) author academic literature reviews for philosophy research, and (b) improve these agents. It is packaged as a distributable Claude Code plugin.

> **This `CLAUDE.md` is for plugin developers working in this repository.** It does **not** load when PhilLit runs as an installed plugin from a user's own directory — runtime guidance lives in the skills (`skills/*/SKILL.md`) and agents (`agents/*.md`).

# Mode

**Production mode** (default): When the user asks for a literature review, invoke the `/phillit:literature-review` skill, which starts the review workflow (see Workflow Architecture). Skills and agents register only when the plugin is loaded — a bare dev clone registers none of them. To run a review against your checkout, launch `claude --plugin-dir /path/to/PhilLit` from a scratch directory (see CONTRIBUTING.md, Getting Started).

**Development mode**: Only if user explicitly asks to develop, improve, or test agents/skills. Work on definitions in `agents/` and `skills/`.

# Objectives

**Main objective, above every other concern:** build the best tooling to advance the norms in philosophy around using AI, and to show the AI-curious what AI can do for philosophy research. PhilLit and phillit-service are not a public professional product: practically nobody uses the service, and any users will be friends and acquaintances experimenting together.

**Priority order for literature reviews** (and agent development):

1. **Accurate** — Only cite verified papers; never fabricate references
2. **Comprehensive** — Cover all major positions and key debates
3. **Rigorous and concise** — Analytical depth, tight prose; balanced presentation of positions
4. **Reproducible** — Structured workflow, standard BibTeX output, Chicago author-date citations

**NOT priorities**:
- ❌ Speed — Quality over fast completion
- ❌ Context efficiency — Use full context as needed; don't optimize for token savings
- ❌ Professional-grade legal caution — exacting legal standards fit a real professional product, not this project (see the main objective). On copyright and licensing be very scrappy: never block, narrow or gate a feature for legal exposure only a public professional product would carry. For example, one user's uploaded PDF serves other users' reviews.

# File Structure

- `reviews/` — All existing and new literature reviews. Each review has its own subdirectory with an informative short name. Gitignored (local only), except the three example reviews linked from the README.
- `bin/phillit-run` — Self-locating wrapper that runs every bundled Python script in the plugin's locked `uv` project environment (see "Hooks and Python").
- `skills/literature-review/` — The front door of the review: `SKILL.md` runs the checks, opens the review folder, resolves the named works, asks its few questions before the workflow starts (missing anchor PDFs; resuming an abandoned review or a concurrent active one, when they apply), starts the `review-pipeline` workflow and shows the outcome; it coordinates nothing else, and `references/revising.md` holds the revision procedure. `briefs/` holds one delegation-brief template per agent role (planner, finder, annotator, describer, synthesis-planner, writer, assembler). `scripts/` contains Research's deterministic steps: `research_verify.py` (Verify: the pipeline fetches every record the finder points at, decides its identity, records its citation count and writes `verified-<n>.json`; no field comes from a file in the review folder), `research_merge.py` (Merge: one record and one citekey per work across domains, `works.json` with its `highly_cited` flag and a slice `works-<n>.json` per domain, and the `links` over the final bibs; identity and merge priority stay `dedupe_bib.dedupe_entries`'s), `research_describe.py` (Describe's contract for kept web works: the content id, `needs_description`, batches, manifests, the index of accepted descriptions), `research_bib.py` (the bib step's pure part: a domain's bib from `works.json`, the v3 annotations and the index; the note's layout `note_text`, the rendered `KEY_POSITIONS`, the `[key]` token resolution, the raise of a highly cited work to High, final keys, aliases, drops, the slug-file shape rule `check_slugs`) and `bib_build.py` (the one owner of normalising a source record, the identity outcome against CrossRef, and building a work's BibTeX fields and key), the Phase 3-to-4 evidence barrier (`evidence_barrier.py`, helpers `resolve_context.py`, `stamp_evidence.py`, `bib_fields.py` — the depth-counting scanner that owns locating field VALUES in raw BibTeX text: every value read (`stamp_evidence.parse_entry_fields`, `enrich_bibliography.parse_bibtex_entries`, dedupe's extractors), every edit (`add_field_to_entry`, the keywords stamp and editors) and every strip (the barrier's derived fields, the context fields) goes through `iter_fields` / `remove_field`. Outside it, by design: the barrier's `\b<name>\s*=` presence COUNTERS in its splice checks, dedupe's line-based duplicate-field warning, and the one textual check in dedupe's field remover, a `name =` in the untrusted tail past an unclosed value or block — `venue_vetting.py` — the OpenAlex venue check behind the barrier's `venue_status` flag — `status_notice.py`, the CrossRef publication-status lookup behind its `status_notice` field (sharing venue vetting's metadata window), with `status_items.py`, the leaf owner of the field's value grammar, which `check_evidence.py` imports — `year_suffix.py`, the pure Chicago a/b assigner behind its `year_suffix` field, `abstract_usability.py`, the pure screen an abstract must pass for `EVIDENCE-ABSTRACT` (enrichment also passes it to the source resolver, to try the next source when one text is unusable), and `web_evidence.py` — URL extraction, capture validation and existence checks behind the `EVIDENCE-WEB` fetch gate, whose `urldate`/`archiveurl` the barrier also owns, and which also owns the excluded-host policy (SEP + mirrors, IEP, NDPR, PhilPapers — never earn EVIDENCE-WEB), and `fulltext.py` — the one owner of PDF identity, page maps, quote matching and the verified-identity record behind `EVIDENCE-FULLTEXT`). `acquire_fulltext.py` stores a work's PDF (anchors before the workflow starts, gaps in the Evidence stage); only the barrier renders its text and stamps the tier. `fulltext_channel.py` is the one owner of the service channel's request/response/`.closed` file grammar, the files `acquire_fulltext.py` exchanges with the service worker. `fulltext_sources.py` is the one owner of full-text source logic (request builders, parsers, licence kinds, the rule-15 order), which phillit-service imports. The barrier also stamps `same_work_group` on reprint-shaped entry groups. The barrier also owns `EVIDENCE-ABSTRACT` attestation: the enrichment ledger is candidacy only, and the tier requires a live per-source re-fetch whose text matches the bib's up to whitespace, backslashes and typography (an entry without a DOI: by its verified database id only, from `works.json` where the bib step's source-ids sidecar agrees, identity-checked; `enrich_bibliography.corroborate_abstract`, `stamp_evidence.abstract_texts_agree`; budgeted, fail-closed, bucketed in the report). The Build, Check and Deliver tools the pipeline wraps: `assemble_review.py`, `normalize_headings.py`, `dedupe_bib.py`, `enrich_bibliography.py`, `generate_bibliography.py`, `lint_md.py`, `check_evidence.py`, `check_quotes.py` (the quotation gate for full-text works), `build_pdf.py` (the optional PDF, with a font fallback that reports lost characters), `split_delivery.py` (helpers `fault_lines.py`, `research_notes.py`). `workdir.py` — the one owner of the review working directory (local folder `~/.local/state/phillit/reviews/<ws-key>/<name>/`, or in place in `reviews/<name>/` with `PHILLIT_WORKDIR=inplace`), the `reviews/.active-review` pointer and the final publish into `reviews/`. The pipeline owns the review's orchestration (read `pipeline.py`'s docstring before changing any of it): `pipeline.py` — the stage order, attempt limits and fix loop (`decide`, a pure function) and the CLI the skill and the workflow call (`anchor`, `start`, `next`, `worker`, `outcome`, `abandon`, `revision-check`, `revision-publish`); `pipeline_store.py` — the state file, its short lock, the hash-bound records and the journal, and `loads_json`, the one parse of a JSON file an agent may have written (a raw control character inside a string, such as a newline, is admitted); `pipeline_worker.py` — the detached worker and its OS file lock; `pipeline_parse.py` — one pure parser per wrapped script, for which unknown output is `crashed`, never `ok`; `pipeline_briefs.py` — the brief templates' filling, the agents' report schemas and the planners' JSON side files; `pipeline_steps.py` — one function per deterministic step, where `evaluate_blocking` is the one owner of what blocks and `check_is_clean_and_current` the gate Deliver and Publish ask; `pipeline_views.py` — the files the synthesis planner and each section writer read, built when a unit is issued from the domain bibs of the plan's domains (`intermediate_files/views/`: per domain the entries not rated Low, `low-works.md`, and per section the High and Medium works of its `bib_files` plus the works it names; an outline `works` key no domain bib holds is dropped and reported); `pipeline_summary.py` — `run-summary.md`, its short digest `run-digest.md` (the part the user is shown) and `run-report.json`, composed by rule from records and reports; `pipeline_finish.py` — the summary step, Publish and the outcome file.
- `workflows/review-pipeline.js` — the workflow script, a thin executor: it loops on `pipeline.py next` through the `step-runner` agent and starts the agent groups that the answer names. It reads no file and branches on nothing that matters for accuracy. phillit-service's re-vendor gate rejects the literals `phillit:`, `phillit-run`, `PHILLIT_ROOT`, `hooks.json`, `fast_gate`, `SessionStart` and `.claude-plugin`, so the script, the step-runner and review-assembler agents, the briefs and the `pipeline*.py` modules contain none of them (the agent prefix, the wrapper command and the plugin root reach the script as `args`).
- `agents/` — the six research and writing agents (`literature-review-planner`, `literature-finder`, `literature-annotator`, `literature-describer`, `synthesis-planner`, `synthesis-writer`) plus `step-runner` (runs one `pipeline.py` command and returns its line) and `review-assembler` (fixes what the checks report; Read, Edit, Write, Grep, no Bash). All carry an explicit `model` and `effort`; none sets `permissionMode`, which plugin agents ignore.
- `skills/philosophy-research/` — API search scripts for academic sources (Semantic Scholar, OpenAlex, CORE, arXiv, SEP, IEP, PhilPapers, NDPR), abstract resolution, encyclopedia context extraction, and citation verification (CrossRef). Includes Brave web search fallback and caching, `record_lookup.py` — Verify's cached single-record lookups (one record by id or DOI, a title's candidates), which keep a definitive "not found" (`None`, cached; an HTTP 400 is `LookupRejected`, also a not-found) apart from "could not ask" (`LookupUnavailable`, never cached; `circuit_breaker()` stops asking a down source for the rest of a Verify call), and `fetch_web.py` — the research-time fetch-and-capture tool (HTML and PDF, `--stdin` fallback; `--fetched-with` names the tool an agent's `--stdin` text came from, `--capture-dir` writes the capture there instead of `web_captures/`) whose captures carry `meta` (title, authors, date from the page's citation/DC tags), which Verify reads for a web work's fields, and whose capture files the evidence barrier gates `EVIDENCE-WEB` on; an agent capture counts only from a verbatim fetcher (`web_evidence.VERBATIM_FETCHERS`: never WebFetch, a model's summary), in Verify and in the barrier alike. It refuses the excluded encyclopedia hosts (SEP + mirrors, IEP, NDPR, PhilPapers) before any request. `output.dumps()` in `output.py` is the one owner of the `ensure_ascii` decision for console output, including the Windows stdout guard behind it — never hand-pick `ensure_ascii` at a call site.
- `skills/verify-citation/`, `skills/check-bibliography/`, `skills/find-literature/` — the standalone skills (PL-45, PL-61). The first two share one backend, `skills/philosophy-research/scripts/check_citations.py` (lookups only through `record_lookup`; identity from `bib_build`'s primitives, then a field audit; read its docstring before changing a verdict). find-literature runs `skills/literature-review/scripts/find_literature.py` (`init` fills the review's own finder brief with a standalone note; `finish` runs Verify and Merge and writes `literature.bib` and `results.md` into `literature-searches/<name>/`) around one run of the `literature-finder` agent, which stays unchanged.
- `skills/setup/` — The `/phillit:setup` skill: scaffolds a workspace (`.phillit/` marker, `.env`) and safely merges permission rules into the workspace's `.claude/settings.json`.
- `hooks/` — Hook scripts: `fast_gate.sh` (shell pre-filter for per-call gates), `validate_bib_write.py`, `block_background_bash.py` (guards Bash-tool background calls inside subagents), `block_ledger_write.py` (denies **native file-tool** writes to the `enrichment_ledger-*.json` / `cleaning_ledger-*.json` attestation ledgers and to the pipeline's `records/`, `state.json` and `journal.jsonl` under `intermediate_files/pipeline/` (agents write only `reports/`, `plan.json` and `outline.json` there), to Describe's index `research/describe/index/` and batch manifests `research/describe/batch-<k>.json` under `intermediate_files/`, and to the views under `intermediate_files/views/`; the designated writers write them from Python, so the pipeline is unaffected. It is **not** a security boundary — broadly-allowed `Bash` bypasses it — and it also denies a *developer's* hand edit: use the owning script or `git checkout`), and the thin `setup-environment.sh` SessionStart bootstrap. Also here but **not hooks** (absent from `hooks.json`; here because other components already import from this directory): `bib_validator.py` (the validation logic `validate_bib_write.py` and the pipeline's bib step share), `metadata_cleaner.py` (the bib step's cleaner) and four shared modules, each the ONE owner of its concern. Read the module docstring before changing one — it carries the grammar, the rationale and the measured edge cases.
  - `bib_comments.py` — the `@comment` / `@string` / `@preamble` block grammar: `is_verbatim_block` (the one test for "is this chunk a block to carry" — consumers, dedupe included, decide it FIRST, before any entry-header regex), `comment_defects` (validator check 4c and the cleaner's refusal preflight), `stray_text`. "Line start" means column 0 everywhere, because every splitter chunks at `\n(?=@)`.
  - `cleaning_marker.py` — the METADATA_CLEANED marker GRAMMAR; the cleaner owns the FORMAT it writes.
  - `ledger_binding.py` — the ledger-to-bib content binding (`bib_sha256`). The hash covers DECODED TEXT, never bytes. The binding applies to `kind == "cleaning"` only; the enrichment ledger is exempt from the BINDING, not from version checking. Each kind is pinned to exactly the versions ITS OWN producer writes (`_CLEANING_VERSIONS` / `_ENRICHMENT_VERSIONS` in the barrier) — never merge the two sets, and never widen one to accept an older or unknown version. Bump `BINDING_SCHEMA_VERSION` only in `ledger_binding.py`. The barrier re-points an ACCEPTED ledger per domain, immediately after that domain's bib write, binding the text it AUTHORED — never a read-back, never a rejected ledger, and only after `_self_check` has shown that no output changed a field the barrier does not own; a failed self-check fails the run and writes nothing (`evidence_barrier._repoint_binding`, `_self_check` and `execute` carry the why).
  - `bib_identity.py` — bibliography identity, comparison keys and name folds. `venue_key` is a VERIFICATION key, never dedup identity (`normalize_journal`'s job). Split author lists ONLY through `split_author_list`. `first_author_surname` (identity text) and `first_author_prose_surname` (text to search for in prose) are two rules: never collapse them, and never restate their divergence as a list of shapes — every attempt to enumerate it was wrong; the docstring transcribes it off the code.

  Sites bind these shared objects as **aliases**, never a local copy, and tests assert `is` identity. An alias may keep a historic name or take a clearer one, but it must never SHADOW a different shared object's name (why `resolve_context`'s alias is `prose_surname`).
- `hooks/hooks.json` — Plugin hook definitions (single source of truth): SessionStart bootstrap; marker-gated PreToolUse/PostToolUse. Its wiring is documented only in the Hook Configuration table of `docs/permissions-guide.md`; other docs name files and purpose.
- `backlog/` — The work queue: a backlog-md board, one card per open item (see Work Queue below).
- `docs/` — Project documentation: shared specs (`ARCHITECTURE.md`, `conventions.md`, `permissions-guide.md`), `known-limitations.md` (edge cases accepted and not to be fixed; read it before filing a card), `known-issues/` (measurement scripts and their data — the reproduction path for measured decisions, not issue write-ups), and `ideas/` (design ideas and deferred plans).

# Workflow Architecture

`/phillit:literature-review` is a front-door skill in the main conversation: it runs the checks, opens the review folder, resolves the named works, asks its few questions (missing anchor PDFs; resuming an abandoned review or a concurrent active one, when they apply), then starts `workflows/review-pipeline.js` with the `Workflow` tool and, when the completion notice arrives, shows what `pipeline.py outcome` reports. A review asks nothing after the workflow starts. The workflow runs the stages Plan, Research, Evidence, Outline, Write, Build, Check (with the assembler's fix loop), Deliver and Publish. It is thin: it asks `pipeline.py next` what to do and starts the agents the answer names (`literature-review-planner`, `literature-finder`, `literature-annotator`, `literature-describer`, `synthesis-planner`, `synthesis-writer`, `review-assembler`), then asks again. Research runs, in order: the finder per domain (search; it writes pointers, no bibliography), Verify per domain (a worker step that fetches every pointed record itself), Merge (a worker step: one record and one citekey per work across all domains), the annotator per domain (keep or drop, importance, position groups, an optional comment; it describes no work), the describer per batch of kept web works (the work's own part of the note, once per work), the bib step per domain (the worker builds, enriches and cleans the domain bib under Merge's keys) and `links` (the works two or more domains keep); a thin domain gets one broadened finder round, which Verify and the bib step union with the first. Subagents cannot spawn subagents, so the fan-out is the workflow's.

The script cannot read a file, so anything it branches on reaches it through a model: therefore every decision lives in Python. A detached worker (one per review folder, held by an OS file lock) runs every deterministic stage, keeps hash-bound records under `intermediate_files/pipeline/` and enforces every gate; an agent reads its brief and its valid report file, written last, is its completion marker. A check counts only for the bytes it read. Starting the skill again continues an interrupted review from its records; there is no other resume path, and no fallback for a Claude Code without workflows (the floor: Cross-Platform below). Rationale and the rules that make `next` safe to repeat: `docs/ARCHITECTURE.md`; the state machine: `pipeline.py`'s docstring.

# Development

For agent architecture and design patterns, see `docs/ARCHITECTURE.md`.

## Work Queue

Open work lives only on the backlog-md board in `backlog/`, one card per
item. Before proposing next steps, read the board guide
(`backlog/docs/doc-1 - Board-guide.md`: what each field means, the columns,
the conventions) and `backlog task list --plain`. Refer to a card by ID and
name ("PL-n, <its short name>"), never by ID alone. New open
work gets a card, never a list in a doc; move a card as its work moves.
Web UI: `backlog browser`, then http://127.0.0.1:6422.

## Sister repo: phillit-service

The downstream service (`~/github-repos/phillit-service`) vendors this repo's
skills/agents/hooks under `engine/.claude/` (near-identical files; this repo's
plugin layout has no `.claude/` prefix).

**Every fix or improvement made here must be implemented or mirrored in
phillit-service, mutatis mutandis** — code, docs, and roadmap items alike.
The mirror is **scripted**: the service's `tools/revendor.py` re-vendors the
whole engine region at a pinned upstream commit, and its own roadmap owns the
reruns. Fixes land here and arrive there at the next pin — never hand-mirror
engine files piecemeal, and phillit-service work stays in sessions launched
from that repo. Docs and roadmap items adapt rather than copy, so the two
queues never share numbering; name the work, not the number. Mirroring holds
in both directions — a fix that lands in the service comes back here.

**Engine/prompt fixes that need test runs are built and validated HERE
first** — reviews here run under Claude Code (free), while the service bills
every run through the Agent SDK — then ported. PhilLit-side cross-repo work
gets a card on the board like any other; the service's pin, deploy and port
state stays in phillit-service.

## Cross-Platform

PhilLit requires Claude Code 2.1.332 or later (the `engines` field of `plugin.json`; the skill checks that the Workflow tool is present): the review is a plugin workflow. It must work in Claude Code Cloud, Linux, macOS, and Windows. **Windows/Git Bash has never been verified** (card PL-12, "Verify the local work folder on Windows"). On Windows, Claude Code uses Git Bash to run hooks and Bash tool calls. Use forward-slash paths everywhere. Python is never invoked directly — the `bin/phillit-run` wrapper runs it through `uv`, which resolves the correct interpreter per platform, so there is no `.venv/bin` vs `.venv/Scripts` branching to maintain.

## Git Worktrees

`git worktree add` (and `EnterWorktree`) only checks out tracked files. Everything under `docs/known-issues/` is untracked, as is any `docs/superpowers/` a plan-driven workflow creates, so a fresh worktree won't have them — copy them over manually before running a workflow (e.g. subagent-driven-development) that needs to read a plan file from inside the worktree.

## Setup

**Plugin users** run `/phillit:setup` once in their working directory; the first script call builds a per-install venv at `~/.venvs/phillit-plugin-<cksum>` via `uv run --locked`.

**Developers** working in this repo:

```bash
uv sync          # create the dev venv and install all dependencies (including dev)
```

Check API setup with:

```bash
bash bin/phillit-run skills/philosophy-research/scripts/check_setup.py
```

API keys are required for literature searches (see `.env.example`).

## Testing

Run tests with: `uv run --locked pytest`

**Post-mortem forensics for headless runs:** every `claude -p` run leaves
full transcripts under `<config dir>/projects/<encoded-cwd>/` (`~/.claude` unless
`CLAUDE_CONFIG_DIR` is set) — `<session-id>.jsonl` (main agent) plus, for a
workflow's agents, `<session-id>/subagents/workflows/wf_*/agent-*.jsonl` with
`.meta.json` sidecars and the workflow's `journal.jsonl` (each agent's label,
phase and return value). The review folder's
`intermediate_files/pipeline/` holds the pipeline's own trace: `state.json`,
`journal.jsonl`, `records/`, `reports/` and `steps/` (the raw output of every
wrapped command). Tool_use blocks
carry complete Write/Edit inputs, so you can reconstruct exactly who wrote
what into a bib and when. Gotcha: transcript timestamps are UTC; workspace
file mtimes are local. Each record also carries a `version` field naming the
Claude Code build, so pairing it with the tool names in the same transcript
dates a CLI behavior change empirically instead of by guesswork. An aborted run's
review files stay under `~/.local/state/phillit/reviews/<ws-key>/`, not in
the workspace.

## Headless review runs (free end-to-end test runs)

Scaffold a scratch workspace, then drive a full review headless:

```bash
bash <checkout>/bin/phillit-run skills/setup/scripts/setup_workspace.py --plugin-root <checkout> --workspace .
env -u ANTHROPIC_API_KEY CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0 CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1 \
  claude --plugin-dir <checkout> --model sonnet \
  --permission-mode bypassPermissions -p "/phillit:literature-review <topic> -- Ask no questions."
```

- `env -u ANTHROPIC_API_KEY` is load-bearing: if set, it silently outranks subscription auth and bills the API.
- Add `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0` to that `env`: the workflow runs in the background of the `-p` session, and `-p` stops background tasks 10 minutes after the last turn, which would kill the review.
- `CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1` keeps a developer's own `advisorModel` setting out of the run: with it set to Opus, every agent sends its whole context to Opus once or twice (cost: Permissions below), and plugin users without the setting never have it.
- Bake "Ask no questions" into the prompt: the skill then asks nothing, since any question ends a `-p` run before the workflow starts.
- Headless runs share the account's 5-hour usage window with the session driving them.
- No Bash command of the workflow runs longer than about nine minutes (one `next` call: an eight-minute wait plus a margin, `NEXT_WAIT` in `pipeline.py`): the worker does the long stages (measured: 16 `next` calls for a whole review). A run cut short, also by the usage limit, is continued by starting the skill again with the same prompt.
- The review is published into the scratch workspace's `reviews/` only at the end; a run cut short leaves its files under `~/.local/state/phillit/reviews/`.

## Releasing

Bump `version` in `.claude-plugin/plugin.json` for every user-facing release — installed plugins are pinned to that version string, and `/plugin update` (and marketplace auto-update, off by default for third-party marketplaces) only fires when it changes. There is no CHANGELOG and there are no git tags — the `Plugin: bump version to X` commits are the release history.

Installs go through the external `ai4phi` marketplace ([AI-4-Phi/plugins](https://github.com/AI-4-Phi/plugins)); this repo is the plugin source only. Do not reintroduce a `marketplace.json` here — installs that registered this repo directly stopped receiving updates when the in-repo one was removed, and the README tells them how to migrate. Never declare `version` in a marketplace entry either: `plugin.json` silently wins, so a duplicate is a stale-value trap.

## Commit Messages

Convention: `<Area>: short description` (e.g. `Hooks: ...`, `Docs: ...`, `Deps: ...`, `Philosophy-research: ...`, `Plugin: ...`) — capitalized component name matching what's touched, colon, lowercase imperative description.

## Principles

- **Keep the repository lean** — Do not keep files only for reference if the functionality is already documented elsewhere (e.g., in `pyproject.toml`). Remove deprecated files rather than marking them as such.
- **Delivered reviews are never retroactively changed** — they stay as delivered, permanently, wrong years included. The sole exception is the public example reviews advertised in the README, fixed once (`ef15dbd`, PDFs/DOCX re-exported `3c1f9e9`). A defect found in delivered output is archived, not corrected.
- **Single source of truth** — Dependencies in `pyproject.toml`, agent definitions in `agents/`, skill definitions in `skills/`, hooks in `hooks/hooks.json`. Avoid duplicating information across files.
- **Simple and concise** — Prefer simple solutions. Keep agent/skill instructions brief and effective. Avoid verbosity.
- **Verify assumptions empirically** — Test bash patterns and environment behavior in actual subagent context before codifying. Don't assume documentation is accurate.
- **Cross-platform** — Implementations must work in Claude Code Cloud, Linux, macOS, and Windows. Use forward slashes in paths. Python runs through the `bin/phillit-run` wrapper (uv), so there are no platform-specific interpreter paths to maintain.
- **Python file I/O** — Always pass `encoding='utf-8'` to `open()`, `read_text()`, and `write_text()`. Windows defaults to `cp1252`, causing cross-platform failures. Avoid non-ASCII characters (e.g., `→`) in output that may be piped through subprocesses (Windows `cp1252` can't encode them).
- **pybtex Writer emits quoted fields** (`field = "value"`) on round-trip, not just braced — the metadata cleaner's rewrite overrides this to braces, but older and hand-edited bibs still carry quotes, so anything reading `.bib` text must accept both forms, plus bare values (`year = 2016`) and braces nested to any depth (`Mendon{\c{c}}a`). Do not write a new field regex: locate fields with `bib_fields.iter_fields` / `parse_entry_fields`, the depth-counting scanner. A one-level regex silently dropped 33 delivered entries' author or title before it was replaced.

## Permissions

- **Evaluation order**: deny → ask → allow. First matching rule wins. An `ask` rule overrides a matching `allow` rule.
- **A plugin cannot ship permissions.** `/phillit:setup` merges PhilLit's rules into the user's workspace `.claude/settings.json` (parse / merge / dedupe / back up / atomic write). The canonical rule set lives in `skills/setup/scripts/setup_workspace.py` (`PHILLIT_RULES`). It includes `Workflow(phillit:review-pipeline)`; a skill's `allowed-tools` cannot grant that, because the skill's turn ends when the workflow starts.
- **Setup also writes `env.CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1`** into the workspace settings (`PHILLIT_ENV`), unless the user set that key: a user's own `advisorModel` otherwise raises a review's usage by about half (measured: $34 against $22). It takes effect in sessions started after setup; the review skill warns when the session still has the advisor tool.
- **Bash is allowed broadly** (not enumerated). Enumerating prefix patterns (e.g., `Bash(python *)`) is fragile — subagents construct multi-line scripts with variable prefixes that no finite pattern set can match. Safety comes from deny rules (`sudo`, `dd`, `mkfs`), ask rules (`rm`, `rmdir`), and a scoped `Edit(reviews/**)` rule. Edit rules cover all file-editing tools (Write, Edit, NotebookEdit); `Write(path)` rules are never consulted and trigger a startup warning — never add one.
- **Do not revert to enumerated Bash patterns.** This was attempted 4 times (Jan–Feb 2026) and failed each time. See `docs/permissions-guide.md` for details.

## Hooks and Python

**All bundled Python runs through the wrapper — never bare `python`, never `$PYTHON`.**

- **The wrapper** (`bin/phillit-run`): `bash "<root>/bin/phillit-run" <root-relative-script> [args]` execs `uv run --locked --no-dev --project <root>` against the single `pyproject.toml`/`uv.lock`, in a per-install venv keyed to the root path (`~/.venvs/phillit-plugin-<cksum>`). It self-locates the root (works from any cwd) and self-resolves uv: `$PHILLIT_UV` if set, else PATH, else the fallback dirs in `$PHILLIT_BREW_DIRS`. Self-resolution is load-bearing: hook processes never see `CLAUDE_ENV_FILE` exports, so the wrapper cannot rely on the bootstrap's bridging.
- **Path references**: skill/agent prose uses `$PHILLIT_ROOT` (`bash "$PHILLIT_ROOT/bin/phillit-run" skills/…`); `hooks/hooks.json` uses `${CLAUDE_PLUGIN_ROOT}` (only hooks receive it).
- **The SessionStart bootstrap** (`hooks/setup-environment.sh`) is thin: it bridges `PHILLIT_ROOT`, `PHILLIT_UV` (and `PHILLIT_ACTIVE` inside a workspace) into `$CLAUDE_ENV_FILE` for later Bash tool calls and subagents. No venv build, no `.env` load, no package checks — it must stay cheap because plugin hooks fire in *every* session.
- **`.env` loading**: every CLI script that reads configuration from the environment (API keys, `PHILLIT_FETCH_USER_AGENT`) calls `load_dotenv(find_dotenv(usecwd=True), override=True)` in `main()`, before `argparse.ArgumentParser()` (argparse defaults read `os.environ` at definition time); pure-stdin/file tools don't need it. `usecwd=True` is load-bearing: it searches upward from the *workspace* (cwd). The bare default walks up from the script's own directory — in an installed plugin that is the plugin cache, and the workspace `.env` silently never loads. `.env` values take priority over the shell environment. Library modules must never read env at IMPORT time — main() hasn't loaded `.env` yet when imports run; resolve per call instead (pattern: `rate_limiter.user_agent()`). The usecwd idiom is pinned by `tests/test_dotenv_loading.py`.
- **All hooks live in `hooks/hooks.json`**, never in agent frontmatter (plugin subagents ignore frontmatter hooks) — single source of truth, plugin-compatible.
- **Gate-failure policy**: a gate's failure direction follows what the gate is *for*, not which event it fires on, and is never silent. *Accuracy gates* fail **closed** — `block_ledger_write.py` (an unreadable payload is denied with a "could not evaluate" reason, since nothing in the supported pipeline writes a ledger through a file tool; the same gate guards the pipeline's records, state and journal, Describe's store and the views) and the pipeline's own gates: Deliver and Publish refuse unless the check record is clean and current, and a section whose source check did not run blocks. *Plumbing gates* fail **open**: a broken uv/venv must never brick the workspace — hook commands carry an `|| echo '{"systemMessage": …}'` fallback so the failure surfaces to the user without blocking. Note the two mechanisms are independent: `|| echo` only fires on a **nonzero exit** (a uv/process failure), so a gate that exits 0 with an "allow" decision after failing to parse its input is failing open *silently* — which the policy forbids.
- **Marker gating + fast path**: intrusive hooks no-op outside a workspace. PreToolUse/PostToolUse route through `hooks/fast_gate.sh`, which checks the `.phillit` marker AND a cheap stdin-needle match (`.bib` / `run_in_background` / `_ledger-` / `pipeline` / `describe` / `files/views`, matched **case-insensitively** via `nocasematch` — macOS and Windows filesystems are case-insensitive, so a case-sensitive needle would let `LITERATURE.BIB` skip validation entirely) before uv ever starts — per-call gates must not pay uv startup (or a cold venv build, which can exceed the 60 s hook timeout) for calls that cannot concern them. The needle is a safe over-approximation: a miss can never need blocking (one accepted exception: a Windows path to the views, `block_ledger_write.py`); a spurious hit just hands the decision to the Python gate.

## Adding Python Dependencies

When adding a new Python package import:

1. **`pyproject.toml`** — add the package to `dependencies`.
2. **`uv.lock`** — regenerate with `uv lock`. `[tool.uv] exclude-newer` in `pyproject.toml` pins a fixed cutoff date (supply-chain guard; it also keeps a user-level `exclude-newer` from breaking `--locked`): a version published after it cannot resolve, so move the date forward first when you need one.
3. **`skills/philosophy-research/scripts/check_setup.py`** — add to `required_packages` only if the package is specific to the philosophy-research skill.

The wrapper's `uv run --locked` installs the full locked dependency set, so there is no separate per-package check in the bootstrap to update.
