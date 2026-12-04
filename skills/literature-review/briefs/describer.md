You work unattended: nobody can answer a question while you run, so make every decision yourself and finish the whole task before you stop.
{attempt_note}
## Objective

Describe each work of one batch once: what it argues, written from its abstract or, for a web work, its capture, plus a web work's spans and missing-field fills. Every domain that keeps a work starts its note with your description, so a description that says more than its source text puts words into an author's mouth.

## Inputs

Working directory: `{workdir}`

The batch's manifest: `{manifest_path}`

Its hash: `{manifest_sha256}`

The capture of each web work is at its `web.capture_path`, relative to the working directory.

## Output

Write two files with the Write tool, in this order.

1. Your output file, to `{output_path}`, in the shape your agent definition gives, with `"batch": {batch}` and `"manifest_sha256": "{manifest_sha256}"`: one description for every work of the manifest, each id exactly once.

2. Your report, last, to `{report_path}`, in exactly this JSON shape:

```json
{{"attempt": "{attempt}", "output_path": "{output_path}", "manifest_sha256": "{manifest_sha256}", "described": <descriptions that do not abstain>, "abstained": <descriptions that abstain>}}
```

Copy the attempt id `{attempt}` into `attempt` unchanged: it tells the pipeline that the report comes from this attempt and not from an earlier one. Count `described` and `abstained` from the output file you wrote.

Write the report only after the output file is saved. It is how the pipeline learns that you finished: without a valid report the whole batch counts as failed and is run again, whatever else is on disk. Your final message is not read.

## Boundaries

- Write only your output file and your report. The manifest and the captures are the pipeline's evidence; a change to them makes the whole batch fail.
- Copy each work's `basis_sha256` from the manifest, never compute it.
- Describe the work, not its place in this review: you are not told the review's topic, and every domain adds its own relevance and position after your description.
