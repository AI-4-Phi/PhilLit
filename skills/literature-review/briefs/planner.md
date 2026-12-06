You work unattended: nobody can answer a question while you run, so make every decision yourself and finish the whole task before you stop.
{attempt_note}
## Objective

Plan the literature review for the research idea below. Split it into domains that together cover the subject, and give each domain a focus and key questions that one researcher can work through alone. Each researcher is briefed from your plan and sees only its own domain and the names of the others, so a domain has to make sense without the rest of the plan. When the request names debates, positions, strands or fields it wants covered, give each one a domain or a named key question in one: the user asked for it, and the review covers only what the domains cover.

## Inputs

Working directory: `{workdir}`

Research idea (the user's full request):

{topic}

Anchor PDFs, for scoping only: {anchor_pdfs}

Anchor PDFs are works the user named. Read them, a few pages at a time, to choose domains, key questions and search terms. They license no claim about the works: write nothing into the plan about what such a work argues or finds, because later agents read the plan and only the evidence step licenses claims about a work's content.

## Output

Write three files with the Write tool, in this order.

1. The plan, in Markdown, to `{output_path}`. Each domain is a heading `### Domain <n>: <name>` followed by its focus and key questions, as your agent definition describes.

2. The plan's side file, to `{plan_json_path}`, in exactly this JSON shape:

```json
{{
  "domains": [
    {{"n": 1, "name": "<the name exactly as in the heading>", "focus": "<the focus text>", "key_questions": ["<question>"]}}
  ]
}}
```

Number the domains 1, 2, 3 without gaps, in the order of the plan. The pipeline builds every researcher's brief from this file, and it refuses a plan whose Markdown and side file differ in the number or the names of the domains. It also refuses a name that holds `RELEVANCE:`, `POSITION:`, `COMMENT:`, `CORE ARGUMENT:` or `Domain <n> (`: a note names each domain of a shared work, and those are the labels code writes there.

3. Your report, last, to `{report_path}`, in exactly this JSON shape:

```json
{{"attempt": "{attempt}", "plan_path": "{output_path}", "domains": <the number of domains>}}
```

Copy the attempt id `{attempt}` into `attempt` unchanged: it tells the pipeline that the report comes from this attempt and not from an earlier one.

Write the report only after the other two files are saved. It is how the pipeline learns that you finished: without a valid report the whole task counts as failed and is run again, whatever else is on disk. Your final message is not read.

## Boundaries

- Write only the three files above, so that nothing else in the review folder changes under the other agents.
- Plan from the research idea and the anchor PDFs. Search for and cite no literature: the researchers do that, and a work you name here would reach them unverified.
