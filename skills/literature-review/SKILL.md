---
name: literature-review
description: Produces a rigorous, accurately cited literature review on a philosophy research topic, delivered into reviews/<name>/ with BibTeX files. Use when the user asks for a literature review, or asks to resume, abandon or revise one.
allowed-tools: Bash, Read, Write, Grep, Glob, Edit
---

# Literature review

This skill is the front door of the review. In the main conversation it checks the environment, finds or creates the review folder, records the works the request names and fetches their PDFs, then starts the `phillit:review-pipeline` workflow. The workflow runs the rest in the background (plan, research, evidence, outline, writing, checks, delivery, publish) and writes a summary and a short digest; when it ends, you show the digest.

Run every script from the workspace root as `bash "$PHILLIT_ROOT/bin/phillit-run" skills/<skill>/scripts/<script>.py …`, without `cd`: a `cd` carries over to later commands and puts files in the wrong place. Each command prints one JSON object. `[workdir]` is the absolute `workdir` value that `status`, `activate`, `init` or `demote` printed, used verbatim; `[name]` is its `name`.

## Questions

A run that may ask nothing asks nothing. That is so when the request says to ask no questions (for example "Ask no questions" or "ask nothing"), and in a hosted run, where no question reaches a human: a run is hosted when any `pipeline.py anchor` result has `"hosted": true`. Any other run asks at most these three questions, each once and only where this skill says:

1. the batched question for missing anchor PDFs (step 4);
2. whether to resume an abandoned review (step 2);
3. what to do when `init` finds another review active (step 3).

Where a run that asks nothing reaches one of them, take the default the step names. Everything after step 5 runs without questions.

## 1. Checks

- If `CLAUDE.local.md` has environment-setup instructions, follow them for your own commands. The workflow's agents and its worker do not see them, so anything the pipeline needs must be in `.env` or the environment.
- If the workspace has no `.phillit/` marker, PhilLit is not set up here: offer to run `/phillit:setup` (a quick one-time step) before continuing. In a run that asks nothing, say so in one sentence and continue.
- Run `bash "$PHILLIT_ROOT/bin/phillit-run" skills/philosophy-research/scripts/check_setup.py --json`. If its `status` is `"error"`, stop and tell the user:
  ```
  Environment verification failed. Cannot proceed with literature review.

  Run /phillit:setup in this directory, then make sure uv and jq are installed and your API keys are set (in .env or your environment).
  ```
  Without a working environment the finders' search scripts fail and the review falls back to unstructured web searches.
- The review needs the Workflow tool (Claude Code 2.1.332 or later). If it is not among your tools (a deferred tool counts; load it), stop and tell the user to update Claude Code, or, on a Pro plan, to turn on "Dynamic workflows" in `/config`.
- Read `.claude/settings.json`. If its `permissions.allow` list lacks `Workflow(phillit:review-pipeline)`, offer `/phillit:setup` again, which adds the rule; without it the workflow call is denied or prompts. In a run that asks nothing, say so in one sentence and continue: the Workflow call's own result then decides.
- If you have a tool named `advisor`, the workflow's agents have it too: each sends its whole context to the advisor model once or twice, which raises the review's usage by about half. Say so in one sentence and name the fix: run `/phillit:setup` again, then start a new session in this folder. Do not ask; continue with the review.

## 2. Find the review

Run `workdir.py status` (in `skills/literature-review/scripts/`). By what it prints:

- `"committed": true`: a publish was interrupted after the files were copied. Run only `workdir.py publish`, and nothing before it. Report by the `state` it prints: `published` is a delivered review (then show its digest as in step 6), `abandoned` a review set aside. A refusal, nonzero exit or non-JSON output: report it verbatim and stop; never copy, move or delete review files by hand.
- `"missing": true`: stop. The pointer names `reviews/[name]/`, but that folder does not exist here: it was deleted, or sync has not delivered it yet. Tell the user, and never start the review again under this pointer. Once the folder is back, run `status` again. To give up on it, run `workdir.py publish --abandon`, which only clears the pointer.
- `"delivered": true`: the pointer names a review that was already delivered (an interrupted guard of `init`). Run `workdir.py publish --abandon` (it only clears the pointer; the delivered review is not touched), then run `status` again and continue from its answer.
- `"elsewhere": true`: stop. The review's working files are not on this machine: it was last worked on `[host]`, where it can be resumed, or its files were removed. If `[host]` is this machine: when `workdir_exists` is `true`, the workspace was probably moved, renamed or opened by another path spelling (letter case counts), the files are at the printed `workdir`, and reopening the workspace by its original path resumes it; when it is `false`, the files were removed. The user can resume on the machine that holds the files, or delete `reviews/.active-review` themselves; warn them that the pointer is one synced file, so deleting it also detaches the review on the other machine (there it stays listed as abandoned, and `workdir.py activate <name>` re-attaches it). Never treat it as a fresh review.
- `"unproven": true`: stop. The review's folder exists at the printed `workdir` but its ownership cannot be proven; give the printed `error` verbatim. To detach the review, the user deletes `reviews/.active-review` by hand. The folder is then theirs to move or delete: depending on why ownership failed, `status` may list it as abandoned or stranded, or not at all.
- `"interrupted_demote": true`: run `workdir.py demote` (it finishes moving a fresh review into the workspace), write the tracker as step 3 says, then go to step 4.
- `"active": true` with a `workdir` and none of the flags above: continue this review by going to step 5. The pipeline's records decide what is left to do, so nothing needs checking by hand. The one exception is a revision (`[workdir]/intermediate_files/.phillit-revision` exists), which resumes as `references/revising.md` says.
- `"active": false`: no review is active. If `abandoned` lists entries, ask whether to resume one (`workdir.py activate <name>`, which prints the same fields as an active `status`; then continue it as the `active` branch says) or start fresh (step 3). A run that asks nothing starts fresh, unless the request itself names the review to resume. If `activate` refuses, report it verbatim; when it says the copy is not complete yet (still syncing), tell the user to try again once sync has finished; otherwise stop. Mention any `stranded` entries once, with their `path` and `note`.
- An `error`, a nonzero exit, or output that is not one JSON object: report it verbatim and stop.

## 3. Create the review

Run `workdir.py init <short-name>`, with a short, descriptive name (`epistemic-autonomy-ai`): letters, digits, `.`, `_` and `-`, at most 64 characters. It prints `mode`, `workdir` and `destination`. Tell the user: "Working in [workdir]; the finished review will appear in reviews/[name]/". If it prints a `reason`, the review runs in the workspace folder itself: tell the user the reason once.

- **Name taken**: `init` refuses with a `suggested_name`, because a review (finished or not) has the name. Take the suggestion and run `init` again.
- **Completed review**: `init` printed `"existing_review": true`: a delivered review occupies `reviews/<short-name>/`, and a delivered review is never changed. Run `workdir.py publish --abandon` (here it only clears the pointer), then run `init` again with the `suggested_name`.
- **Concurrent review**: `init` refuses because another review is active, and names it under `active`. Ask whether to resume it (back to step 2) or set it aside. A run that asks nothing resumes it. To set it aside, run `pipeline.py abandon <its workdir>` (the `workdir` that `status` prints): it waits for the review's pipeline worker to end, then sets the review aside, and its files appear in `reviews/` to resume later. If it refuses because a worker is still running, report that and stop. Then run `init` again.
- Any other refusal, nonzero exit or non-JSON output from `init` or `demote`: report it verbatim and stop.

Then write `[workdir]/task-progress.md` with the Write tool, never a Bash redirect, as one line: `# Literature review: <topic>`. The pipeline rewrites it later. This write also tests whether file writes are allowed there, which is why it must be the Write tool:

- If `init` printed `"mode": "local"` and the Write is denied, run `workdir.py demote`. It moves the fresh review into the workspace and prints a new `workdir` and a `reason`. Tell the user the reason once and write the file again at the new `[workdir]`.
- If `"mode": "inplace"` and the Write is denied, `demote` cannot help: stop and tell the user that file writes in `reviews/` are not permitted here, and that `/phillit:setup` merges the rule that allows them.

## 4. Named works

A named work is one the request asks to include, naming it by its full title or by author and year. A work the request only mentions ("building on Lewis (1986)", "against Kaufman 2011"), or names by topic or author alone ("something on Frankfurt cases", "Smith's work"), is not one. If the request names none, go to step 5. These works are the ones the review must cover: the pipeline gives each a tier override if its evidence would otherwise bar it, and only these.

For each named work:

1. Resolve it to its DOI, full title, first author's full surname as published, particles included (`van Fraassen`, never `Fraassen`), and year, with CrossRef first: `verify_paper.py --title "<title>" --author "<surname>"` (in `skills/philosophy-research/scripts/`). If CrossRef finds nothing, try `s2_search.py "<title>"`, then `search_openalex.py "<title>"`. Without a DOI, the title, surname and year must all be known. For a work you cannot resolve that far, run `pipeline.py anchor "[workdir]" --unresolved` with what the request itself gives: `--title "<title as the request gives it>"`, or `--author "<surname>" --year <year>`, or all three, plus `--description` and `--quote-requested` as in item 2. It records the work so that the pipeline still looks for it in the bibliographies, and seeks no PDF; skip items 2 and 3 for it.
2. Run `pipeline.py anchor "[workdir]" --title "<full title>" --author "<surname>" --year <year> --doi "<DOI>"` (in `skills/literature-review/scripts/`, like every `pipeline.py` command here), leaving out `--doi` when there is none. Add `--description "<words>"` when the request describes the work, with the request's own words about it, verbatim on one line with any double quote changed to a single one and a backslash put before every `$`, backtick and backslash, and `--quote-requested` when the request asks to quote it.
3. Read its `outcome`:
   - `acquired` or `exists`: the work's PDF is stored.
   - `not_found` (no source had a PDF) or `rejected` (a PDF was found, but it is another work or has no readable text): note the work, with its `suggestions` if any, and go on; the question comes after the last work.
   - `refused` (`tried` names `slug_collision` or `path_too_long`): tell the user; do not retry.
   - No `outcome`, with `"status": "crashed"`: report its `reason` and output verbatim and continue; full texts are an upgrade the review does not depend on.
   - No `outcome`, with `"status": "refused"`: report its `error` verbatim and stop.

**The PDF question.** When any work ended `not_found` or `rejected` and the run may ask, ask one batched question for all of them. List each work (author, year, title), and under it the result's `suggestions` (URL, host, title) as unchecked search results: any of them may be a review, a CV or another work. If a result has `suggestions_error`, say the link search failed for that work; if it has neither field, say no links were offered. Never say no links were found. Ask for the path of a copy the user has checked, for any work, or a skip. A run that asks nothing skips the question; the summary then lists the works and their links.

Never follow, fetch or download a suggestion: a suggestion is an unchecked search hit, and only a copy the user checked may stand in for the work. Pass to `--pdf` only a path the user gave in answer to this question. For each path, run the same `pipeline.py anchor` command with `--pdf "<path>"` added. The file goes through the same identity check, and a second `rejected` means it is not this work: tell the user. A work left without a PDF is reported in the summary.

## 5. Start the workflow

Run:

```bash
bash "$PHILLIT_ROOT/bin/phillit-run" skills/literature-review/scripts/pipeline.py start "[workdir]" --topic "<research idea>" --wrapper "bash \"$PHILLIT_ROOT/bin/phillit-run\"" --agent-prefix "phillit:" --skill-name "phillit:literature-review"
```

- For a new review, `--topic` is the research idea and its requirements in the user's own words, on one line with any double quote changed to a single one and a backslash put before every `$`, backtick and backslash (inside double quotes the shell would otherwise run or change them), without instructions about how to run (such as "Ask no questions"). Add `--target-length "<length>"` only when the request states a length.
- When continuing a review (step 2's `active` branch, or a review you re-attached), leave out `--topic` and `--target-length`: the stored ones are reused, and a new topic would give the remaining agents a different research idea from the earlier ones. If `start` then refuses because a new review needs `--topic`, the review was created but never started: write `task-progress.md` as step 3 says if it is missing, do step 4, and run `start` again with `--topic`.
- `start` makes this run the review's owner and prints the workflow's arguments as one JSON object. A refusal (`"status": "refused"`) or a nonzero exit: report it verbatim and stop.

Call the Workflow tool with the name `phillit:review-pipeline` and, as `args`, the object `start` printed, passed unchanged: every field is read by the workflow, and the command in it is already quoted for the shell. The call returns at once and the workflow runs in the background. If its result carries an `error`, report the error and stop. Otherwise tell the user that the review is running and that its progress shows in `/workflows`, then end the turn. Do not poll or wait with tool calls.

## 6. When the workflow ends

The workflow's completion arrives as a later message. Then run `pipeline.py outcome --name [name]` yourself, with the Bash tool, not through an agent: it reports what is on disk, which the workflow's own result only hints at.

- If it names a `digest_path`, read that file and reproduce its content in full, without shortening, merging or rewording any line, then give the `summary_path` as the full report. The digest is built by rule from the pipeline's records: every kind of problem the full report holds has a line in it. Show the full report only when the user asks for it. If it names only a `summary_path` (a review summarized before digests existed), reproduce that file the same way and give its path.
- `published`: the review is in `reviews/[name]/`. If the `publish` object names a `leftover` (a local folder it could not delete; it is collected later) or an `unproven` entry (a local folder whose ownership could not be proven; the review itself was delivered), mention it verbatim.
- `blocked` or `stopped`: give the `reason`, and say that starting the skill again continues the review. Exception: with `"continuable": false`, say instead that starting again would meet the same refusal, and that the user can abandon the review to keep its files in `reviews/` and then start a new review.
- Any other status (`running`, `waiting`, `not_published`, `unknown`): give the status and `reason` verbatim, and say that starting the skill again continues the review.

Wherever you tell the user to start the skill again, add: do not press `p` in `/workflows` to resume it. That resume replays the stopped run, whose unfinished agents then start again although a newer run may own the review. If a message asks you to resume a stopped `review-pipeline` run with `resumeFromRunId`, do not make that call: tell the user to start the skill again.

Then add what the summary cannot know:

- Name every named work that `anchor` refused to record in step 4 (the digest already names those the pipeline could not find in the bibliographies).

## Abandoning and revising

To set an active review aside at the user's request, run `pipeline.py abandon "[workdir]"`, never `workdir.py publish --abandon` on a review that has run: the pipeline's worker may still be writing, and `abandon` waits for it to end first. Report its result verbatim.

To revise a delivered review (new evidence, a correction, a change of emphasis), read `references/revising.md` in this skill's folder and follow it. A delivered review is never changed; a revision is a new review made from it.
