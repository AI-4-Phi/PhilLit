You work unattended: nobody can answer a question while you run, so make every decision yourself and finish the whole task before you stop.
{attempt_note}
## Objective

Decide which of one domain's verified works belong in the review, and write a note, an importance and tags for each work you keep, and the domain's overview, in the annotations file below. Write every note from the text the record gives you, its abstract or, for a web work, its capture, because the later agents describe each work from your note, and a note that says more than its source text puts words into an author's mouth.

## Inputs

Working directory: `{workdir}`

Your domain: Domain {domain_n}: {domain_name}

Focus: {focus}

Key questions:

{key_questions}

Research idea of the whole review:

{topic}

The other domains of the review, each annotated by its own annotator:

{other_domains}

The verified records of your domain: `{verified_path}`

The capture of each web work is in `intermediate_files/research/captures-{domain_n}/`, under the file name its record gives.

## Output

Write two files with the Write tool, in this order.

1. Your annotations file, to `{annotations_path}`, in the shape your agent definition gives: one decision for every record of the verified file, each key exactly once, and the five overview texts.

2. Your report, last, to `{report_path}`, in exactly this JSON shape:

```json
{{"attempt": "{attempt}", "annotations_path": "{annotations_path}", "kept": <works you kept>, "dropped": <works you dropped>}}
```

Copy the attempt id `{attempt}` into `attempt` unchanged: it tells the pipeline that the report comes from this attempt and not from an earlier one. Count `kept` and `dropped` from the annotations file you wrote.

Write the report only after the annotations file is saved. It is how the pipeline learns that you finished: without a valid report the whole task counts as failed and is run again, whatever else is on disk. Your final message is not read.

## Boundaries

- Write only your annotations file and your report. The verified file and the captures are the pipeline's evidence; a change to them would break the check that ties each note to its text.
- Never correct a record's metadata. If you doubt it (a wrong edition, a review mistaken for the book), drop the work and say why: nothing doubtful is kept on a flag.
- Copy each kept work's `basis_sha256` from its record, never compute it: it records which text the note was written from.
- Keep to your domain. A work that matters to your key questions stays even when it also fits another domain.
