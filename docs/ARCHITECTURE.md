# Literature Review Architecture

## Plugin Packaging

PhilLit ships as a Claude Code plugin, and this repository *is* the plugin: `.claude-plugin/` holds the manifest (`plugin.json`, which declares `engines.claude-code >= 2.1.332`, the version that runs plugin workflows); `skills/`, `agents/`, `hooks/` and `workflows/` at the repo root are what Claude Code loads. When installed, everything is namespaced `phillit:` — skills are invoked as `/phillit:literature-review`, the workflow is `phillit:review-pipeline`, and the workflow starts agents by qualified name (`agentType: phillit:literature-finder`; the bare name fails). phillit-service vendors the engine without the namespace, so the workflow script contains no `phillit:` literal: the agent prefix, the wrapper command and the plugin root reach it as `args`.

All bundled Python runs through `bin/phillit-run`, which execs `uv run --locked` against the repo's `pyproject.toml`/`uv.lock` in a per-install venv. Hooks are wired in `hooks/hooks.json` and marker-gated: the intrusive ones no-op unless the working directory is a PhilLit workspace (a `.phillit/` directory created by `/phillit:setup`). See `CLAUDE.md` ("Hooks and Python") for the wrapper and hook conventions.

## Orchestration: a front-door skill and a workflow

```
User request
    ↓
/phillit:literature-review   skill, main conversation
    checks, review folder, named works, its few questions (before the workflow starts)
    ↓ Workflow tool
workflows/review-pipeline.js   thin script: loop on `pipeline.py next`
    ↓ step-runner agent: one `pipeline.py next` per turn, returns its JSON line
    ↓ the agents the answer names, in parallel
    ├── literature-review-planner
    ├── literature-finder ×N, then literature-annotator ×N, then literature-describer ×B (batches of kept web works)
    ├── synthesis-planner
    ├── synthesis-writer ×M
    └── review-assembler (fix rounds)

pipeline.py worker   detached, one per review folder
    verify, merge, the bib step and links (Research), gap texts, evidence barrier, tier overrides, build, references,
    checks, deliver, summary (Publish runs inside `next`, never in the worker)
```

The stages: Plan, Research, Evidence, Outline, Write, Build, Check, Deliver, Publish (`pipeline.py`'s `PHASES`). The workflow shows the six in which something happens (Plan, Research, Evidence, Outline, Write, Check); Build, Deliver and Publish run inside the pipeline during a step-runner call.

**Why a workflow.** Fan-out, waiting, retry limits and resume are code, not prose a model has to follow. The model keeps the parts that need judgment: planning, searching, annotating, describing, writing, fixing prose. Subagents cannot spawn subagents, so the fan-out belongs to the workflow.

**Why the script is thin.** The script has no shell, no filesystem and no `import`, so anything it branches on reaches it through a model's relay. It therefore decides nothing that matters for accuracy. `pipeline.py` owns the stage order, resume, retries, loop limits, every command line, every brief, every gate, the summary and the publish, all under pytest. The script's one job is to ask `next`, do what the answer says and ask again.

**Why a skill in front.** A workflow cannot ask the user anything once it runs. The skill asks its few questions (PDFs for named works that could not be fetched; resuming an abandoned review or a concurrent active one, when they apply) before the workflow starts. A review asks nothing afterwards.

**Records, not file existence.** `pipeline.py` keeps `intermediate_files/pipeline/` (`state.json`, `journal.jsonl`, `records/`, `reports/`, `steps/` with every wrapped command's raw output). A record holds the hashes of its inputs and outputs, and a unit counts as done only while those bytes still match. An agent's valid report file, which its brief tells it to write last, is its completion marker: no valid report, no completed attempt, whatever else is on disk. A check counts only for the bytes it read, so an edit after a clean check makes it stale. The gates sit where the harm would happen: Deliver and Publish are functions of `pipeline.py` that re-read the records and refuse unless the check record is clean and current; no relayed status can make them run. A hook denies file-tool writes to the records, the state and the journal.

**One worker, one lock.** Long stages (the barrier takes minutes) must not run inside a Bash call that could be moved to the background or time out. A detached worker holds an operating-system file lock for its lifetime, so "a worker is running" means "someone holds the lock": no pid file, no heartbeat, no takeover logic. `next` starts the worker when none runs, waits up to eight minutes for it to reach the next agent stage or the end, and otherwise answers `wait`. In Claude Code's Linux sandbox (one PID namespace per Bash call) the worker dies when the Bash call that started it returns. On such a call-bound host (`PHILLIT_CALL_BOUND=1`, or Linux with `SANDBOX_RUNTIME=1`; `start` journals which) `next` records when its call ends, the worker starts a step only when the step's floor of time is left (barrier 420 s, gaps and verify 180 s, the bib step 120 s, others 30 s) and otherwise exits cleanly for the next call, and gaps and the barrier take `--until` and end every network pass by a share of it, each cut failing closed. A host may raise `PHILLIT_NEXT_WAIT`; `start` prints the step runner's matching Bash timeout in the workflow's args. Before its bib writes the barrier records each bib's hash before and after (`intermediate_files/pipeline/barrier_writes.json`, guarded like the records), so a worker killed between those writes and its record does not make the bib step's records stale. Every folder kept outside a review (pipeline locks, search cache, rate-limit locks, PDF index) lives under one cache root, `PHILLIT_CACHE_DIR` (default `~/.cache/phillit`), for a host whose home is read-only. A crashed worker is restarted at most three times, then the run is blocked with a summary. The worker never publishes by itself: Publish runs inside a `next` call from the review's current owner.

**What makes `next` safe to repeat.**
1. `next` answers only about the current action; a stale, repeated or invented `--settled` value changes nothing.
2. Action ids count upward; an action issued but not settled is returned again with the same id and payload, and the script never starts one id's agents twice.
3. State is read and written under a short exclusive lock, atomically, so two calls at once cannot both advance it.
4. The latest `start` wins; a workflow from an earlier start is answered `superseded`.
5. `done` in the script is a hint only: `pipeline.py outcome`, run by the main session, reports what is on disk (published, blocked, still running, or stopped without an owner).

Every way a run can end writes `run-summary.md`, built by rule from records and report files; no model composes it. A short digest, `run-digest.md`, is built from the same data by fixed rule: one line per kind of problem, with the full report's section, and the skill shows the user only the digest. A review cut short is continued by starting the skill again, which finds the active review and lets `next` continue from the records. A revision of a delivered review does not use the workflow: the skill runs `pipeline.py revision-check` and `revision-publish` in the main session (`skills/literature-review/references/revising.md`).

## Philosophy-Research Skill

The `literature-finder` subagent uses the `philosophy-research` skill (`skills/philosophy-research/`) which provides structured API access to academic sources:

| Script | Purpose | API |
|--------|---------|-----|
| `s2_search.py` | Paper discovery | Semantic Scholar |
| `s2_citations.py` | Citation traversal | Semantic Scholar |
| `s2_batch.py` | Batch paper details | Semantic Scholar |
| `s2_recommend.py` | Find similar papers | Semantic Scholar |
| `search_openalex.py` | Broad academic search | OpenAlex (250M+ works) |
| `search_arxiv.py` | Preprint search | arXiv |
| `search_core.py` | Paper search with abstracts | CORE (431M papers) |
| `search_sep.py` | SEP discovery | Brave → SEP |
| `fetch_sep.py` | SEP content extraction | Direct SEP |
| `search_iep.py` | IEP discovery | Brave → IEP |
| `fetch_iep.py` | IEP content extraction | Direct IEP |
| `search_philpapers.py` | PhilPapers search | Brave → PhilPapers |
| `verify_paper.py` | DOI verification | CrossRef |
| `check_citations.py` | Citation and `.bib` checks behind the verify-citation and check-bibliography skills; lookups only through `record_lookup` | CrossRef (S2, OpenAlex for a single citation or `--fallback`) |
| `get_abstract.py` | Multi-source abstract resolution | S2 → OpenAlex → CORE |
| `get_sep_context.py` | SEP citation context extraction | Direct SEP |
| `get_iep_context.py` | IEP citation context extraction | Direct IEP |
| `search_ndpr.py` | NDPR candidate discovery by slug; `review_matches` decides identity from a review's header | NDPR sitemap |
| `fetch_ndpr.py` | NDPR content and reviewed-book header extraction | Direct NDPR |
| `fetch_web.py` | Research-time web-source capture behind the EVIDENCE-WEB gate; refuses the excluded encyclopedia hosts (SEP + mirrors, IEP, NDPR, PhilPapers) | Direct fetch |
| `brave_search.py` | Web search fallback | Brave Search |
| `search_cache.py` | Search result caching | — |
| `cache_root.py` | The one owner of the cache folder (`PHILLIT_CACHE_DIR`): pipeline locks, search cache, rate-limit locks, PDF index | — |
| `rate_limiter.py` | Shared rate limiting | — |
| `output.py` | Shared output utilities | — |
| `s2_formatters.py` | Shared S2 formatters/constants | — |
| `citation_context.py` | Shared SEP/IEP citation-context utilities | — |
| `check_setup.py` | Environment verification | — |

**Key benefit**: papers found via structured APIs are grounded at search time; the evidence barrier (`evidence_barrier.py`) then validates every domain bib and stamps each entry's `EVIDENCE-*` citability tier. The top tier, `EVIDENCE-FULLTEXT`, rests on a PDF that `acquire_fulltext.py` stored (for works the request names, before the workflow starts, and for entries left without an abstract, before the barrier) and that the barrier checked against the entry; the Check stage's `check_quotes.py` checks every quotation from such a work against its text.

## Pattern Implementation

### Research: find, verify, merge, annotate, describe, bib, links

**Pattern**: per domain an agent finds and the pipeline verifies; the pipeline merges every domain's verified works into one record per work; per domain an agent keeps or drops the works, rates and groups the kept ones and comments where a work's text leaves a connection unsaid; an agent describes each kept web work once; the pipeline builds each domain's bib and lists the works several domains keep

```
Input: plan.json (identifies N domains)

Per domain n, all domains in parallel at each step:
├── @literature-finder      → research/candidates-n.json, research/slugs-n.json,
│                             research/captures-n/, search outputs in json/
└── verify (worker step)    → research/verified-n.json, research/raw-n/

All domains at once:
└── merge (worker step)     → research/works.json (one record per work), research/works-n.json (a slice per domain)

Per domain n:
└── @literature-annotator   → research/annotations-n.json

Every kept web work, in batches of 30:
└── @literature-describer   → research/describe-k.out.json; accepted descriptions in
                              research/describe/index/<content id>.json (manifest: research/describe/batch-k.json)

Per domain n, once every domain is annotated and described:
└── bib (worker step)       → literature-domain-n.bib, its ledgers, web_captures/, json/ raw files

All domains:
└── links (worker step)     → research/links.json
```

- **The finder writes pointers, never a bibliography.** Each candidate names a search output file and the record in it, or a web URL and its capture. Its report lists what every search returned and the source issues.
- **Verify fetches every record itself** (`research_verify.py`): no bibliographic field comes from a file in the review folder; the pointed record is only a hint which work to look up. A work CrossRef's record disagrees with (`conflict`) is kept on its own record, without CrossRef's fields, and listed in the summary under "Not confirmed by CrossRef". An outage leaves a candidate unresolved, never dropped: the step returns with the domain pending, is run again after progress, ends the call when it resolved nothing, and blocks after three calls without progress. A new start gives it three calls again.
- **Verify records a citation count.** Each API record carries `cited_by` (the larger of Semantic Scholar's and OpenAlex's count) and `cited_by_as_of` (the UTC day the count was read), from the lookups Verify makes anyway; a web record has none.
- **Merge decides identity once** (`research_merge.py`). It runs `dedupe_bib.dedupe_entries`, the one owner of identity and merge priority, over every verified record of every domain, rendered under synthetic keys so that two works with equal derived keys are never joined by key. Merge also gives dedupe each web record's page (its own URLs and its capture's `final_url`): two web records are one page when one's URL is the other's or the address its fetch ended at and their titles are equal, though a page often has no year or author for the title pass; a group is joined only when every two of its records link directly, it carries at most one DOI and one year and no two different named first authors, and one address a record was found at is every record's page. A web work cites an address a record was found at that every member's capture supports, where one exists, so each domain keeps its web evidence; never an address the fetches only ended at (a login page), and otherwise its pick's URL. Each group is one work: the survivor's record, plus the fields the page and title passes unioned in. Code writes every citekey: a base held by one work is the key; works sharing a base, and every web work, get the base plus a six-hex identity suffix (twelve after a residual collision; a collision after that blocks the review). `works.json` records each work's members, pick, fields and `disagreements` (a field on which two members carry different values); a slice shows a work the same way in each domain that holds it and names no other domain. Merge also flags highly cited works: a work takes its members' largest citation count, and `highly_cited` is set when the count is at least 20 and the work's citations per year of age are in the top 15 percent of the review's works that have a count. The flag is in `works.json` only; no slice carries a count, so the annotator never sees one. A verified record `render` refuses, or a key collision, fails the step with its reason, and the review blocks.
- **The annotator selects, rates, groups and comments; it never describes a work**, from the text its slice carries (abstract or capture). For each work it decides keep or drop. For each kept work it gives an importance (`High`, `Medium` or `Low`, by criteria written in its prompt: the review should cite a High work, cite a Medium work where a section needs it, and a Low work is bibliography only), tags and, rarely, a comment: one sentence of at most 300 characters that says what the work's abstract or capture does not (a relation to another work of the domain, or a fit to a key question). It also sorts the kept works into position groups, each with a name, a one-line summary and optionally a relation line, and writes the domain's overview. Comments and relation lines name works only as `[key]` tokens, slice-local keys that code writes as Merge's keys. A shared work is annotated by every domain that holds it. `research_bib.validate_domain_annotations` checks the file's structure against the slice; a content slip (a comment that names a work the domain did not keep, or one whose named work's first author the text does not mention; a position member that is not kept) is left out at the bib step and recorded, never an error.
- **The describer writes a web work's own part of the note once** (`research_describe.py`): the core argument, the fills for missing fields and the `web_span` fragments. It describes only web works some domain kept whose capture's provenance `web_evidence` accepts; a work with an abstract gets no description, and a review without such a work runs no describer. A work's content id is the sha256 of its rename-independent identity and its capture's hash, so a description is reused while its text is the same. Batches of 30 sorted ids each get a manifest, hashed into the state; the describer names an id, never a citekey. The pipeline accepts a description per work into the index. An id that fails twice blocks the review. A batch blocks only after two attempts that each failed as a whole, and only while every one of its ids is still needed; otherwise its live ids are rebatched. A web work whose describer abstained gets a fixed sentence from code, and a web work without usable text gets no description, no fills and no span.
- **The bib step** (`research_bib.py`, `bib_build.py`) builds each domain's bib from `works.json`, the slices, every domain's annotations and the index, and runs only once every domain is annotated and described. A work a domain keeps is one entry under Merge's key. Code writes the note, only the parts a work has: `CORE ARGUMENT:` (a web work's description), `POSITION:` (the name of its position group) and `COMMENT:`; for a shared work, the `CORE ARGUMENT:` part, then `Domain <n> (<name>):` with `POSITION:` and `COMMENT:` for each keeping domain that has either, in ascending order. A work with no part has no `note`. The domain's `KEY_POSITIONS` block is rendered by code from the groups. The importance is the highest any keeping domain gave, raised to `High` when Merge flagged the work highly cited; the tags are the union. The step then validates, enriches and cleans the bib. Every drop (Verify's, the annotator's, the bib step's) is recorded with its reason, as are the comments, position members and relation lines it leaves out and the works the citation flag raised. Delivery (`split_delivery.py`) writes each `[key]` token as the key of the delivered work (after Build's renames), and removes a comment or relation line that names no delivered work, a `Works:` key of that kind and a comment that names its own entry, each removal a notice that names keys only.
- **`links`** lists the works two or more domains' final bibs hold (`research/links.json`). The Outline planner's brief lists them, reconciled against what Build's own dedupe will remap or refuse.
- **Retries and the thin rule.** Each agent unit gets two attempts; a domain whose bib has fewer than five entries gets one broadened finder round. Before it, the pipeline copies the accepted round to `.r<k>` names (candidates, slugs, report); Verify and the bib step union the rounds. A domain with no kept work after the broaden blocks the review.
- **What a change makes stale.** An annotator runs again only when the bytes of its slice, or a capture it binds, change. An effective broaden (new verified works) reruns Merge, the annotators whose slice changed, every bib and `links`, and describes only new content ids. A broaden that changes no slice (`works.json` byte-identical) reruns no annotator and no describer: the domain's bib is rebuilt, because its note carries the round's gaps, and the deterministic steps after it run again. An indexed description is used while its content id is needed. A pure key rename reruns the bibs, `links`, the outline and the writers, never an annotator or a description: the outline and each section bind `keys_digest`, the hash of every bib's final keys and importance ratings, so a rating that changes under an unchanged key also reruns the outline and the writers.
- **The summary traces every candidate.** `run-report.json` gives each Verify pointer of a domain exactly one disposition: a Verify drop, a domain drop, a bib drop, a merged member of a kept work, joined into another work by Build, kept under a new key after a refused same-key merge, or kept. `run-summary.md` lists the ones not kept, with their reasons, and a count line names any candidate no record accounts for. It also lists the shared works, the fields on which merged records disagree, the kept web works whose argument has no description (and why), the comments, position members and relation lines of the annotator that the bib step left out (and why), the works the citation flag raised to High, the works Build joined that Merge kept apart, the key refusals and Merge's errors.
- The barrier stamps the domain bibs and re-points their cleaning ledgers; both still count as the bib step's current outputs. Then `acquire_fulltext.py --gaps`, then `evidence_barrier.py` once, after every domain has finished; the Outline stage starts only on a `complete` or `degraded` evidence report.

### Outline and Write: synthesis planning and section-by-section writing

**Pattern**: Planner creates outline → Multiple writers → Individual section files → Assembled into draft

```
Input: synthesis-outline.md (identifies 5 sections)

Parallel Execution:
├── @synthesis-writer #1 → synthesis-section-1.md (Introduction)
├── @synthesis-writer #2 → synthesis-section-2.md (Theoretical Foundations)
├── @synthesis-writer #3 → synthesis-section-3.md (Current State-of-the-Art)
├── @synthesis-writer #4 → synthesis-section-4.md (Research Gaps)
└── @synthesis-writer #5 → synthesis-section-5.md (Conclusion)

Each invocation:
- Isolated context
- Reads one bibliography file the pipeline builds for its section (`intermediate_files/views/section-<n>.bib`)
- Writes one complete section
- Independent markdown file

Views (`pipeline_views.py`, built by code when a unit is issued from the domain bibs of the plan's domains, never from a file found by its name; entry text is copied byte for byte):
- The planner reads `outline-domain-<n>.bib` per domain (the domain's `@comment` blocks and every entry not rated `Low`) and `low-works.md` (one line per `Low` work: key, first author and year, title, tier, its position in each keeping domain, and the domain bib that holds its full entry). It reads a Low work's full entry in that domain bib before it plans the work.
- The planner's side file `outline.json` lists each section's `bib_files` (domain bib names) and `works` (the citekeys the section plans to discuss); the pipeline refuses a `bib_files` name that is no domain bib of the plan and an outline that leaves a domain bib holding works out of every section's `bib_files`, and drops a `works` key no domain bib holds (the outline record lists it, and the run summary reports it). The run summary also reports each annotator position of which no section names a work (in `works` or by citekey in its part of the outline, a `same_work_group` partner counting); it blocks nothing.
- A writer's file `section-<n>.bib` holds the verbatim blocks of the section's `bib_files`, their entries not rated `Low`, every work the section names (in `works` or by citekey in its part of the outline) or a tier override names, from any domain bib, and the other members of a `same_work_group` of an included entry. Its KEY_POSITIONS lines list only the keys the file holds, and a relation line naming another is left out. A `Low` work that no section names reaches no writer, unless a tier override or a `same_work_group` partner brings it in (`known-limitations.md`).
- The views are not attested state: a unit's reissue rebuilds them from today's bibs, and an accepted outline or section goes stale through `keys_digest`. `block_ledger_write.py` denies a file-tool write to them.

Pipeline:
- A section counts as done when its file has the outline's heading and its report file is valid; a writer whose source check did not run is re-run once, and blocks the review if it still did not
- After all sections complete, Build runs `assemble_review.py` to assemble synthesis-section-*.md into the review; Check and the assembler's fix rounds follow, then Deliver and Publish
```

## Working directory

A review works in `~/.local/state/phillit/reviews/<ws-key>/<name>/` and is published into the workspace's `reviews/<name>/` once, at the end of the Publish stage (or when abandoned), so a synced workspace sees one burst of new files instead of hours of rewrites. `skills/literature-review/scripts/workdir.py` is the one owner of the mode, the location, the pointer `reviews/.active-review` and the publish; its docstring carries the rules. `ws-key` is the workspace basename slug plus 16 hex of the sha256 of its resolved path, and only names the folder: ownership is proven by `intermediate_files/.phillit-review.json`. `PHILLIT_WORKDIR=inplace` keeps the review in `reviews/<name>/` throughout (phillit-service pins it). Local mode needs `Edit(~/.local/state/phillit/reviews/**)`; `init` falls back to in place when the rule is missing, and the skill's first Write is the empirical test (`workdir.py demote` on a denial).

Residuals, accepted:
- Windows is unverified: the `~` form of the rule, the name-surrogate reparse-point test, and the path-length headroom (backlog card PL-12, "Verify the local work folder on Windows").
- `ws-key` hashes the resolved path's spelling, so on a case-insensitive disk two letter-case spellings of one workspace get two keys; the second reads the review as `elsewhere`.
- There is no lock across machines: two machines sharing a synced workspace can both act on the one pointer file.
- Mixed plugin versions on one synced workspace are unsupported: an older PhilLit does not read the local pointer form.
- An in-place review abandoned after its final review file exists is not offered for resumption: it cannot be told apart from a legacy delivered review, and it already holds the complete review.

## File Organization

**Final state** (after cleanup): the delivered file set in `README.md`, Output Structure.

**During workflow** (in the working directory — `~/.local/state/phillit/reviews/<ws-key>/[project-name]/`, or `reviews/[project-name]/` in place):
```
[workdir]/
├── task-progress.md                      # Progress tracker: written by the skill (step 3, its Write probe), then by the pipeline worker; `workdir.py` reads it
│
├── lit-review-plan.md                    # Plan output
│
├── literature-domain-1.bib               # Research outputs (BibTeX, multi-file)
├── literature-domain-2.bib
├── literature-domain-3.bib
├── literature-domain-4.bib
├── literature-domain-5.bib
├── literature-domain-6.bib
├── literature-domain-7.bib
├── intermediate_files/json/              # API results; enrichment/cleaning ledgers (written during Research); evidence_report.json (Evidence stage)
├── intermediate_files/briefs/            # One brief per agent attempt, written by pipeline.py
├── intermediate_files/views/             # The planner's and the writers' bibliography views (pipeline.py only; written when a unit is issued)
├── intermediate_files/pipeline/          # state.json, journal.jsonl, records/, reports/, steps/, plan.json, outline.json (pipeline.py only; agents write reports/ and the two side files)
│
├── synthesis-outline.md                  # Outline output
│
├── synthesis-section-1.md                # Write outputs (multi-file)
├── synthesis-section-2.md
├── synthesis-section-3.md
├── synthesis-section-4.md
├── synthesis-section-5.md
├── literature-[project-name].bib         # Build: aggregated BibTeX
├── literature-review-[project-name].md   # Build: assembled with YAML frontmatter
└── intermediate_files/run-summary.md     # Every way a run ends writes it (with run-report.json and run-digest.md)


skills/literature-review/
├── SKILL.md                              # Front door: checks, review folder, named works, its few questions, starts the workflow, shows the outcome
├── references/revising.md                # Revision procedure (main session, no workflow)
├── briefs/                               # One delegation-brief template per agent role (planner, finder, annotator, describer, synthesis-planner, writer, assembler)
└── scripts/
    ├── pipeline.py                       # The state machine (decide) and the CLI: anchor, start, next, worker, outcome, abandon, revision-check, revision-publish
    ├── pipeline_store.py                 # State file, short lock, hash-bound records, journal
    ├── pipeline_worker.py                # Detached worker, its OS file lock, restarts
    ├── pipeline_parse.py                 # One pure parser per wrapped script; unknown output is a crash
    ├── pipeline_briefs.py                # Brief filling, report schemas, planner side files
    ├── pipeline_steps.py                 # One function per deterministic step; evaluate_blocking, check_is_clean_and_current
    ├── pipeline_views.py                 # The planner's and the writers' bibliography views, built from the domain bibs
    ├── pipeline_summary.py               # run-summary.md, run-digest.md and run-report.json, composed by rule
    ├── pipeline_finish.py                # Summary step, Publish, outcome file
    ├── research_verify.py                # Verify: the finder's pointers to records the pipeline fetches itself, with each record's citation count
    ├── research_merge.py                 # Merge: one record and one citekey per work across domains (works.json, a slice per domain), the highly cited flag and the links
    ├── research_describe.py              # Describe: the content id, which web works need a description, batches, manifests, the index
    ├── research_bib.py                   # The bib step's pure part: a domain bib from works.json, the annotations and the descriptions; the note's layout and the key tokens
    ├── bib_build.py                      # Fields and keys from fetched records; the identity rules Verify applies
    ├── assemble_review.py                # Assemble sections into final review
    ├── normalize_headings.py             # Normalize section/subsection heading numbering
    ├── dedupe_bib.py                     # Deduplicate and merge BibTeX (re-stamps tiers via --evidence-report)
    ├── enrich_bibliography.py            # Batch abstract resolution for BibTeX
    ├── evidence_barrier.py               # Evidence-stage barrier: validate, acquire SEP/IEP context, look up publication status (status_notice), vet venues, letter collisions, group reprints (same_work_group), gate web sources, corroborate abstracts, verify full texts, stamp EVIDENCE-* tiers, re-point the cleaning ledger's binding
    ├── resolve_context.py                # Mechanical SEP/IEP context acquisition (barrier helper)
    ├── stamp_evidence.py                 # Evidence-tier computation and stamping (barrier helper)
    ├── bib_fields.py                     # Depth-counting scanner: locates field values in raw BibTeX text for every value read, edit and strip in this directory
    ├── venue_vetting.py                  # OpenAlex venue check behind venue_status (barrier helper, venue vetting)
    ├── status_notice.py                  # CrossRef correction/retraction/preprint lookup behind status_notice (barrier helper; shares venue vetting's window)
    ├── status_items.py                   # The status_notice value grammar (leaf module; status_notice and check_evidence alias it)
    ├── year_suffix.py                    # Chicago a/b assignment over work identity (barrier helper, Chicago a/b disambiguation)
    ├── abstract_usability.py             # Is an abstract usable as evidence? (barrier helper, the screen behind EVIDENCE-ABSTRACT)
    ├── web_evidence.py                   # URL extraction, capture checks, existence (barrier helper, the EVIDENCE-WEB gate; owns the excluded-host policy — SEP + mirrors, IEP, NDPR, PhilPapers — which never earn EVIDENCE-WEB)
    ├── fulltext.py                       # PDF identity, page maps, text format, quote matching (owner behind EVIDENCE-FULLTEXT)
    ├── acquire_fulltext.py               # Store a work's PDF: a shared repository, Zotero, PDF folder, open access, the service channel, or a user's file (anchors before the workflow, gaps in the Evidence stage)
    ├── fulltext_sources.py               # Full-text source logic: request builders, parsers, licence kinds, rule-15 order (owner; phillit-service imports it)
    ├── fulltext_channel.py               # The service full-text channel's request/response/closed file grammar (owner; used by acquire_fulltext.py)
    ├── check_evidence.py                 # Evidence-tier telemetry checker (Check stage)
    ├── check_quotes.py                   # Quotation gate for EVIDENCE-FULLTEXT works (Check stage)
    ├── split_delivery.py                 # Deliver: track-record bib, annotated bib, research notes
    ├── build_pdf.py                      # Deliver: the optional PDF (pandoc + lualatex), reports characters the font fallback lost
    ├── workdir.py                        # The review working directory: mode, location, the reviews/.active-review pointer, publish into reviews/
    ├── fault_lines.py                    # FLn.n definitions and substitution
    ├── research_notes.py                 # research @comment blocks -> Markdown
    ├── generate_bibliography.py          # Generate Chicago-style references
    └── lint_md.py                        # Lint markdown review files

skills/philosophy-research/
├── SKILL.md                              # API search skill
└── scripts/                              # every script is listed in the
                                          #   Philosophy-Research Skill table above

skills/setup/
├── SKILL.md                              # /phillit:setup workspace scaffolding
└── scripts/
    └── setup_workspace.py                # Creates .phillit/ (+ .env for keys missing from the environment); merges PHILLIT_RULES into .claude/settings.json

hooks/
├── hooks.json                            # Hook wiring (single source of truth); events and matchers: docs/permissions-guide.md, Hook Configuration
├── setup-environment.sh                  # Session bootstrap: bridge PHILLIT_ROOT/PHILLIT_UV (and PHILLIT_ACTIVE inside a workspace) into CLAUDE_ENV_FILE
├── fast_gate.sh                          # Shell pre-filter for per-call gates: .phillit marker + stdin needle before uv starts
├── validate_bib_write.py                 # Validate .bib files as they are written and edited
├── block_background_bash.py              # Block run_in_background in subagents
├── block_ledger_write.py                 # Refuse file-tool writes to the attestation ledgers and to the pipeline's records, state and journal
├── bib_validator.py                      # BibTeX validation logic (used by validate_bib_write.py and the pipeline's bib step)
├── bib_comments.py                       # NOT a hook — the one owner of the @comment/@string/@preamble block grammar (is_verbatim_block, comment_defects)
├── cleaning_marker.py                    # NOT a hook — the one owner of the METADATA_CLEANED marker grammar (marker_removed_fields, marker_type_changed, has_marker)
├── ledger_binding.py                     # NOT a hook — the one owner of the ledger-to-bib content binding (bib_sha256; the cleaning ledger's schema floor)
├── bib_identity.py                       # NOT a hook — the one owner of identity/comparison keys (DOI, title, pages, journal, year, fallback) and name folds (ascii_variants, translit_fold, contract_fold), imported by the cleaner and the skill scripts
└── metadata_cleaner.py                   # Metadata provenance cleaning: year/type/field cleanup; writes the bib-bound cleaning ledger

bin/
└── phillit-run                           # uv wrapper: runs bundled Python in the per-install venv

.claude-plugin/
└── plugin.json                           # Plugin manifest (bump version per release)

workflows/
└── review-pipeline.js                    # The thin workflow script: loops on `pipeline.py next`, starts the agents it names

agents/                                   # all internal to the workflow; all but step-runner read a brief and write a report file
├── literature-review-planner.md          # Decomposes research into domains
├── literature-finder.md                  # Searches one domain and writes candidate pointers
├── literature-annotator.md               # Keeps or drops each work of a domain, rates and groups the kept works, comments where needed, writes the overview
├── literature-describer.md               # Describes each kept web work once: its argument, the fills and the spans
├── synthesis-planner.md                  # Creates review outline
├── synthesis-writer.md                   # Writes review sections
├── review-assembler.md                   # Fixes what the checks report (no shell)
└── step-runner.md                        # Runs one pipeline.py command, returns its line
```