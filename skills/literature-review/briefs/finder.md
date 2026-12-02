You work unattended: nobody can answer a question while you run, so make every decision yourself and finish the whole task before you stop.
{attempt_note}
## Objective

Search the literature of one domain of a larger review and list every work worth considering as a pointer into your search output files, in the candidates file below. Take every work from the search scripts and none from memory, because the pipeline looks up only the works you point at, and a work without a search output behind it cannot be verified. Write no bibliography: the pipeline verifies each work's metadata itself, and an annotator decides what is kept.

## Inputs

Working directory: `{workdir}`

Your domain: Domain {domain_n}: {domain_name}

Focus: {focus}

Key questions:

{key_questions}

Research idea of the whole review:

{topic}

The other domains of the review, each searched by its own finder at the same time:

{other_domains}

## Output

Write these files, the report last.

1. Every search output, with `--output` into `intermediate_files/json/`, named `<source>_{domain_n}_<label>.json`, as your agent definition shows. The domain number in the name keeps your files apart from the other finders' files in the same folder.

2. The slug file `intermediate_files/research/slugs-{domain_n}.json`, listing the encyclopedia entries you chose: `{{"sep_entries": [...], "iep_entries": [...]}}`, with empty lists only if you found nothing worth fetching. The pipeline reads it to attach encyclopedia context, and a missing slug file fails the attempt.

3. A capture in `intermediate_files/research/captures-{domain_n}/` for every web source you list.

4. Your candidates file, to `{candidates_path}`, in this shape:

```json
{{"version": 1, "domain": {domain_n}, "candidates": [{{"file": "intermediate_files/json/<output file>", "record": <index number or identifier>, "stage": "sep|philpapers|academic|chaining|web", "why": "<one line>"}}, {{"stage": "web", "url": "<url>", "capture": "<capture file name>", "why": "<one line>"}}]}}
```

5. Your report, last, to `{report_path}`, in exactly this JSON shape:

```json
{{"attempt": "{attempt}", "candidates_path": "{candidates_path}", "sources": <the number of candidates>, "source_issues": ["<source>: <what went wrong>"], "gaps": ["<one line per stage gap>"], "listed_per_search": {{"intermediate_files/json/<output file>": <results it lists>}}, "search_date": "<YYYY-MM-DD>", "search_sources": ["<source searched>"]}}
```

Copy the attempt id `{attempt}` into `attempt` unchanged: it tells the pipeline that the report comes from this attempt and not from an earlier one. In `source_issues` name each search source that failed or answered only in part, one string per source, for example `arXiv: partial (rate limited)`; use an empty list when every source answered. In `gaps` write the stage lines your agent definition asks for (the Stage 4 line always). `listed_per_search` names every output file you wrote, an empty one too. The user sees these lines in the domain's notes and the summary of the review, so say which source or stage and what happened.

Write the report only after the candidates file is saved. It is how the pipeline learns that you finished: without a valid report the whole task counts as failed and is run again, whatever else is on disk. Your final message is not read.

## Boundaries

- Never write another domain's files. The other finders write theirs at the same time, and a write to them would destroy their work.
- Keep to your domain. A work that matters to your key questions belongs in your candidates even when it also fits another domain, because duplicates are handled later.
- Never edit a search output file after a script wrote it. The pipeline reads it only to learn which work to look up, and a changed file can point it at the wrong work.
