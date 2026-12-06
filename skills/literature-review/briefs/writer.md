You work unattended: nobody can answer a question while you run, so make every decision yourself and finish the whole task before you stop.
{attempt_note}
## Objective

Write one section of the literature review, the one the outline gives under the heading below, from the bibliography file below and from nothing else. Other writers write the other sections at the same time and the sections are joined afterwards, so a section has to keep to its own heading and cite only works from its file.

## Inputs

Working directory: `{workdir}`

Section heading, to be copied exactly: `{section_heading}`

Outline: `{outline_path}`

Bibliography file to read: {bib_files}

The pipeline built this file for your section: the works the outline names for it, every High and Medium work of the section's domains, every work a tier override names, and the other entries of a `same_work_group` it holds. A work that is not an entry of your bibliography file is never cited, also when a positions block or the outline mentions it. The file's KEY_POSITIONS lists only the works it holds and says how many it leaves out.

Tier override lines, unchanged. Each names a work the user asked to include by name:

{override_lines}

Nothing else licenses content. About a work you may say only what its evidence tier in your bibliography file licenses, or what its override line states. A full text licenses content only through the entry's tier, and you read that text yourself. An override line never licenses a quotation. This holds because the review makes claims on the reader's trust, and only these sources are checked.

## Output

Write two files with the Write tool, in this order.

1. The section, to `{output_path}`. Its first line is the heading above, copied exactly; do not renumber it to match the file name. The file holds the section's prose and headings only, with no status lines, counts or notes. Add no list of references: the pipeline builds it.

2. Your report, last, to `{report_path}`, in exactly this JSON shape:

```json
{{
  "attempt": "{attempt}",
  "section_path": "{output_path}",
  "claims_checked": <the number of claims you checked>,
  "support_lines": ["<citekey> | <licensed field> | \"<the words in that field that support the claim>\""],
  "unsupported_cut": ["<citekey> - <the claim>"],
  "narrowed": ["<citekey> - <the claim> -> <what remains>"]
}}
```

Copy the attempt id `{attempt}` into `attempt` unchanged: it tells the pipeline that the report comes from this attempt and not from an earlier one. Run your source check before you write the report. For every claim in the section that rests on a cited work, write one support line. The licensed field is one of `fulltext_file`, `abstract`, `sep_context`, `iep_context`, `note`, `title` or `user's description`, and the words are copied from that field: `note` only for an `EVIDENCE-WEB` work, and only its `CORE ARGUMENT:` part. `claims_checked` is the number of claims you checked; every one of them has at least one support line, so there are never fewer lines than claims. A claim you cannot support is cut from the section and listed in `unsupported_cut`; a claim you can support only in part is narrowed to what remains and listed in `narrowed`. Use an empty list when there is nothing to list. A count without its lines is not a source check: the pipeline treats the check as not run and runs the task again.

Write the report only after the section is saved. It is how the pipeline learns that you finished: without a valid report the whole task counts as failed and is run again, whatever else is on disk. Your final message is not read.

## Boundaries

- Write only your own section file and your report. Never write, draft or overwrite another section.
- Read only your bibliography file, the outline, and the full-text files its entries name. Search for no new works: a work outside the file has not been verified.
- This brief sets no citation year, citekey or year letter, and you change none: cite each work with the author, year and letter its bibliography entry carries.
