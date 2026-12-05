---
name: find-literature
description: Finds academic literature on one focused philosophy question and delivers a BibTeX file and a list of the works found, each marked with how far its existence and metadata were checked (confirmed by CrossRef, database record only, CrossRef disagrees, web page) and the search agent's reason for listing it. Use when the user wants papers, books, sources or a reading list on a specific question, but not a written review ("find me papers on...", "what has been written on...", "build a reading list about..."). It searches the encyclopedias and academic databases, but it does not read, annotate or summarize the works. For a written literature review use literature-review; to check citations the user already has use verify-citation or check-bibliography.
allowed-tools: Bash, Read, Agent
---

# Find literature

Run every script from the workspace root as `bash "$PHILLIT_ROOT/bin/phillit-run" skills/literature-review/scripts/find_literature.py …`, without `cd`. Each command prints one JSON object.

## 1. Checks

- If the current directory has no `.phillit/` marker, PhilLit has not been set up here. Offer to run `/phillit:setup` (a quick one-time step); if the user declines, continue.
- Read `.claude/settings.json`. If its `permissions.allow` list lacks `Edit(literature-searches/**)`, the workspace was set up by an earlier PhilLit: offer `/phillit:setup` again, which adds the rule. Without it every file the finder writes asks for permission. If the user declines, continue.
- Run `bash "$PHILLIT_ROOT/bin/phillit-run" skills/philosophy-research/scripts/check_setup.py --json`. If its `status` is `"error"`, tell the user that the search tools are not set up (run `/phillit:setup`, and set the API keys in `.env` or the environment) and stop.

## 2. Start the search

State the question as one focused question, and add up to three key questions only when the user's request names aspects to cover. Then run:

```bash
bash "$PHILLIT_ROOT/bin/phillit-run" skills/literature-review/scripts/find_literature.py init "<question>" --name <short-name> --key-question "<aspect>"
```

`--name` is short and descriptive (`moral-luck-blame`): letters, digits, `.`, `_` and `-`. If `init` refuses because the folder exists, run it again with the name it suggests. Any other error: report it and stop.

## 3. Run the finder

Tell the user in one sentence that PhilLit's internal literature-finder agent is now searching, which takes a while (often 10 to 30 minutes). Then call the Agent tool with `subagent_type` `phillit:literature-finder`, the description `Find literature`, and as the prompt exactly the `prompt` that `init` printed. Add nothing to it: the brief it names holds the whole task. Run it in the foreground where you can. Either way, go on only when the agent has ended: its result has come back, or, if it runs in the background, its completion notice has arrived. Never run `finish` while the finder still runs, and never start a second finder beside it.

## 4. Finish

```bash
bash "$PHILLIT_ROOT/bin/phillit-run" skills/literature-review/scripts/find_literature.py finish "<dir>"
```

`<dir>` is the `dir` that `init` printed. Run it with the Bash tool in the foreground with timeout 600000.

- `"status": "partial"`: some works are not verified yet (time ran out, or a database could not be asked). Run `finish` again, up to three times; if it is still partial, tell the user which databases were unavailable and that running `finish` again later completes the search.
- `"status": "error"` naming the finder report, the candidates file or the slug file: the finder ended without finishing its task. Start the finder once more with the same prompt, wait for it to end as in step 3, then run `finish` again. If it fails again, report the errors and stop.

## 5. Report

On `"status": "ok"`, read `results.md` in the search folder. Tell the user where `literature.bib` and `results.md` are, and how many works each group holds. Show first, in a short table, the works that are not confirmed by CrossRef (CrossRef disagrees, database record only, web pages): key, authors, year, title and the reason they are not confirmed. Then list the confirmed works briefly. Mention the search issues and gaps `results.md` lists.

Say plainly what each group establishes: for a work confirmed by CrossRef, a database supplied its record and CrossRef's record agrees; for a database-record-only work, a database supplied a record that nothing else checked; where CrossRef disagrees, the records conflict and the work's details are uncertain; for a web page, the page was captured, nothing more. Nobody read the works, and the finder's one-line reasons for listing them are its own judgment, not checked. Do not edit the user's files unless asked.
