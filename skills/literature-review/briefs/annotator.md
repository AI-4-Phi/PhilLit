You work unattended: nobody can answer a question while you run, so make every decision yourself and finish the whole task before you stop.
{attempt_note}
## Objective

Decide which of one domain's verified works belong in the review, rate each kept work's importance, sort the kept works into the domain's position groups, add a comment where a work's text leaves a connection unsaid, and write the domain's overview, in the annotations file below. Judge every work from the text the record gives you, its abstract or, for a web work, its capture. Never describe a work: its abstract sits beside your text in the bibliography, and a text that says more than its source puts words into an author's mouth.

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

The works of your domain: `{works_path}`

The capture of each web work is at its `web.capture_path`, relative to the working directory.

## Output

Write two files with the Write tool, in this order.

1. Your annotations file, to `{annotations_path}`, in the shape your agent definition gives (version 3): one decision for every record of the works file, each key exactly once, the position groups, and the four overview texts.

2. Your report, last, to `{report_path}`, in exactly this JSON shape:

```json
{{"attempt": "{attempt}", "annotations_path": "{annotations_path}", "kept": <works you kept>, "dropped": <works you dropped>}}
```

Copy the attempt id `{attempt}` into `attempt` unchanged: it tells the pipeline that the report comes from this attempt and not from an earlier one. Count `kept` and `dropped` from the annotations file you wrote.

Write the report only after the annotations file is saved. It is how the pipeline learns that you finished: without a valid report the whole task counts as failed and is run again, whatever else is on disk. Your final message is not read.

## Boundaries

- Write only your annotations file and your report. The works file and the captures are the pipeline's evidence; a change to them would break the check that ties each note to its text.
- Name another work only as `[key]`, one key per bracket, the key of a work you keep, and write no other square brackets. In a comment, state a relation between two works only when this work's abstract or capture names the other work's author.
- Never correct a record's metadata. If you doubt it (a wrong edition, a review mistaken for the book), drop the work and say why: nothing doubtful is kept on a flag.
- Keep to your domain. A work that matters to your key questions stays even when it also fits another domain.
