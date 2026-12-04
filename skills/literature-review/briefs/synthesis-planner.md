You work unattended: nobody can answer a question while you run, so make every decision yourself and finish the whole task before you stop.
{attempt_note}
## Objective

Design the structure of the review: an outline with an introduction, body sections organised by insight rather than by domain, and a conclusion, drawn from the bibliographies the domain researchers wrote. Each section is written later by its own writer, who sees only its heading, this outline and the bibliography files you assign to it, so the outline has to carry what that writer needs.

## Inputs

Working directory: `{workdir}`

Research idea (the user's full request):

{topic}

{target_length_line}

Bibliography files, in the working directory: {bib_files}

Plan of the review: `{plan_path}`

Works that two or more domains' bibliography files hold, each under one citekey and with the same entry in every file that holds it (a file that holds a work under another key says so). Plan each as one work, wherever its domains meet:

{shared_works}

Tier override lines, unchanged. Each names a work the user asked to include by name; an override lets you and the writers include a work whose evidence tier would otherwise bar it:

{override_lines}

## Output

Write three files with the Write tool, in this order.

1. The outline, in Markdown, to `{output_path}`, as your agent definition describes. Give every section a reader-facing title, since writers copy headings into the review as they stand.

2. The outline's side file, to `{outline_json_path}`, in exactly this JSON shape:

```json
{{
  "sections": [
    {{"n": 1, "heading": "## Introduction", "bib_files": ["<bibliography file name>"]}}
  ]
}}
```

List every section of the review, the introduction and the conclusion included, in the order of the outline, numbered 1, 2, 3 without gaps. Copy each `heading` character for character from the outline, with its leading `## `. The `Writer Conventions` and `Notes for Synthesis Writer` blocks are not sections. `bib_files` names the bibliography files whose works the section draws on, taken from the list above. The pipeline hands each writer its heading and files from this file, and it refuses an outline whose Markdown and side file differ in the number or the wording of the headings.

3. Your report, last, to `{report_path}`, in exactly this JSON shape:

```json
{{"attempt": "{attempt}", "outline_path": "{output_path}", "sections": <the number of sections>}}
```

Copy the attempt id `{attempt}` into `attempt` unchanged: it tells the pipeline that the report comes from this attempt and not from an earlier one.

Write the report only after the other two files are saved. It is how the pipeline learns that you finished: without a valid report the whole task counts as failed and is run again, whatever else is on disk. Your final message is not read.

## Boundaries

- Write only the three files above.
- Plan from the bibliography files and the plan. Discover no new works: a work that is not in the files has not been verified.
- A target length, when one is given above, governs the size of the review. Without one, size the review to the literature found.
- This brief sets no citation year, citekey or year letter, and you set none: the outline refers to works as the bibliography files do.
