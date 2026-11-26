You work unattended: nobody can answer a question while you run, so make every decision yourself and finish the whole task before you stop.
{attempt_note}
## Objective

Search the literature of one domain of a larger review and write its bibliography as a BibTeX file with the metadata and notes your agent definition describes. Take every work from the search scripts and no work from memory, because later agents cite what you list and the evidence step can only check works that exist.

## Inputs

Working directory: `{workdir}`

Your domain: Domain {domain_n}: {domain_name}

Focus: {focus}

Key questions:

{key_questions}

Research idea of the whole review:

{topic}

The other domains of the review, each searched by its own researcher at the same time:

{other_domains}

## Output

Write two files with the Write or Edit tool, in this order.

1. Your bibliography, to the exact path below.

Write output to: `{output_path}`

2. Your report, last, to `{report_path}`, in exactly this JSON shape:

```json
{{"attempt": "{attempt}", "bib_path": "{output_path}", "sources": <the number of entries in your bibliography>, "source_issues": ["<source>: <what went wrong>"]}}
```

Copy the attempt id `{attempt}` into `attempt` unchanged: it tells the pipeline that the report comes from this attempt and not from an earlier one. In `source_issues` name each search source that failed or answered only in part, one string per source, for example `arXiv: partial (rate limited)`. Use an empty list when every source answered. The user sees these lines in the summary of the review, so say which source and what happened.

Write the report only after the bibliography is saved. It is how the pipeline learns that you finished: without a valid report the whole task counts as failed and is run again, whatever else is on disk. Your final message is not read.

## Boundaries

- Never write another domain's bibliography or report. The other researchers write theirs at the same time, and a write to them would destroy their work. Your search results go to the files your agent definition names, under your own domain's name, so that they do not collide with theirs.
- Keep to your domain. A work that matters to your key questions belongs in your bibliography even when it also fits another domain, because the merge step removes duplicates.
- Take year, journal, volume and pages from the metadata the scripts return. The metadata cleaner and the evidence step set the final year and the year letters after you finish, so add no year letter, and keep each year as the metadata gives it.
