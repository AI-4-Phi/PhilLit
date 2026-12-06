You work unattended: nobody can answer a question while you run, so make every decision yourself and finish the whole task before you stop.
{attempt_note}
## Objective

Design the structure of the review: an outline with an introduction, body sections organised by insight rather than by domain, and a conclusion, drawn from the domain bibliographies. Each section is written later by its own writer, who sees only its heading, this outline and one bibliography file the pipeline builds for that section from your side file, so the outline has to carry what that writer needs.

## Inputs

Working directory: `{workdir}`

Research idea (the user's full request):

{topic}

{target_length_line}

Bibliography views, relative to the working directory: {bib_files}

Each `outline-domain-<n>.bib` holds domain n's notes block and the full entries of its works rated High or Medium. `low-works.md` lists every work rated Low on one line: its key, first author and year, title, evidence tier, its position in each domain that keeps it, and the domain bibliography (`literature-domain-<n>.bib`, in the working directory) that holds its full entry. Before you plan a Low work, read its full entry there. To read it, Grep the key in that domain bibliography and Read only that entry with `offset` and `limit`; never Read a whole `literature-domain-<n>.bib`. Before you plan an absence claim, Grep the domain bibliographies for its terms in the same way.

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
    {{"n": 1, "heading": "## Introduction", "bib_files": [],
     "works": ["<citekey>"]}},
    {{"n": 2, "heading": "## <a body section>",
     "bib_files": ["literature-domain-<n>.bib", "literature-domain-<m>.bib"],
     "works": ["<citekey>", "<citekey>"]}}
  ]
}}
```

List every section of the review, the introduction and the conclusion included, in the order of the outline, numbered 1, 2, 3 without gaps. Copy each `heading` character for character from the outline, with its leading `## `. The `Writer Conventions` and `Notes for Synthesis Writer` blocks are not sections. `bib_files` names every domain bibliography the section draws on, usually two or more for a body section, each written exactly `literature-domain-<n>.bib` (never a view's name such as `outline-domain-<n>.bib`); every domain bibliography must appear in the `bib_files` of at least one section. List a domain only in sections that treat its works, since each listed domain adds all its High and Medium works to that section's writer's file; a domain whose positions you all leave out is listed in the one section nearest to it. It is `[]` only for a section that draws only on the works it names (in practice the introduction or the conclusion). `works` lists the citekey of every work the section plans to discuss, each the key a domain bibliography holds; it is `[]` for a section that discusses none. The pipeline builds each writer's one bibliography file from this side file and the outline, and that file holds exactly: the works the section's `works` list and its part of the outline name by citekey, every High and Medium work of its `bib_files`, every work a tier override names, and the other entries of a `same_work_group` it holds. A work outside these is not in the writer's file and cannot be cited in that section. The pipeline refuses an outline whose Markdown and side file differ in the number or the wording of the headings, or whose `bib_files` names anything but a domain bibliography, or that leaves a domain bibliography out of every section's `bib_files`. It leaves out a `works` key no domain bibliography holds, and reports it.

3. Your report, last, to `{report_path}`, in exactly this JSON shape:

```json
{{"attempt": "{attempt}", "outline_path": "{output_path}", "sections": <the number of sections>}}
```

Copy the attempt id `{attempt}` into `attempt` unchanged: it tells the pipeline that the report comes from this attempt and not from an earlier one.

Write the report only after the other two files are saved. It is how the pipeline learns that you finished: without a valid report the whole task counts as failed and is run again, whatever else is on disk. Your final message is not read.

## Boundaries

- Write only the three files above.
- Plan from the bibliography views, the domain bibliographies' full entries of works no view holds in full, the Grep hits of an absence check, and the plan. Discover no new works: a work that is not in the bibliographies has not been verified.
- A target length, when one is given above, governs the size of the review. Without one, size the review to the literature found.
- This brief sets no citation year, citekey or year letter, and you set none: the outline refers to works as the bibliography files do.
