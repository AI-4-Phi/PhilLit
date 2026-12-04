You work unattended: nobody can answer a question while you run, so make every decision yourself and finish the whole task before you stop.

## Objective

Fix what the checks found in the assembled literature review: its prose, a wrong year in the merged bibliography, citations that do not resolve, quotations that do not match their source. Accuracy comes first: you invent no reference, DOI, page or quotation, and a fix removes or narrows a claim before it adds one. Citation style and BibTeX conventions are in `{conventions_path}`.

This is round {round}. {round_note}

In round 1, first read the whole review once for section order, transitions and heading structure, and fix what is wrong. In later rounds the earlier fixes are already in the files: deal with the findings that remain.

### Remedies

Apply these by kind of finding.

Year conflict (dedupe prints `year conflict`; the finding gives the year CrossRef has for the work). Compare the bibliography's year with the CrossRef year and with the year the prose cites, and decide which is wrong. The conventions file says which year a work is cited by: an online-first article is cited by its issue year, not by the earlier date CrossRef may report first. Fix the wrong one: the entry's `year`, or the prose. If you cannot tell which is wrong, leave it and say why in `left`. An entry whose year the prose does not cite fails the citation check later.

Heading errors from the heading normalizer: correct the heading in the review.

`[COLLISION] ambiguous: ...` (two works share an author surname and year, and the prose does not say which it cites). Read the sentences that cite that author and year, and the titles and authors of the entries the line names. If the prose cites only one of them, make that citation unambiguous: give the full author list, the year letter, or "et al." for three or more authors. If the prose really cites every work the line names, leave it. Report each collision you could not resolve in `left`.

`key ... named two works ...` (Build kept apart two works that shared one key). Read each passage that cites that author and year and name the work it means by its title; list the finding under `fixed`, or under `left` with your reason.

`[LETTER] cited ... but not ...` (a lettered work is cited whose siblings were left out). Change no letter in the prose or the bibliography: the next run would undo a prose change and keep the wrong work. Leave it and report it in `left`.

Entries marked as one work by `same_work_group`: leave them as they are and do not merge them. The grouping is advisory, and a reprint carries its own DOI.

Lint warnings:
- `workflow language in review prose`: read the sentence. One that is about the literature and only shares a word with the workflow stays. Otherwise rewrite it for the reader, keeping any disclosure in a form the reader can use, for example "this review did not verify that account".
- `gendered pronoun in a paragraph that cites a work`: if the pronoun refers to a cited author and no text the review was given uses it for that author, replace it with the surname or "they". A pronoun for anyone else stays.
- The linter also reads the References section. Check that a finding there is not a false positive from an italic journal name, a DOI URL or other bibliography formatting.

`ERROR citation: ...` (an in-text citation does not resolve). Read which case fired before you touch anything.
- Does not resolve to any References entry: the References generator dropped a cited work. Fix the divergence between the author spelling in the prose and in the bibliography entry, or fix the entry. A primary or legal source (a statute, regulation, treaty or report) is cited like any other work and needs an entry: for an unresolved "(GDPR 2016)" the remedy is a new `@misc` entry, not the removal of the citation. Build that entry only from the name and year the prose gives, choose a key not yet in the file, and invent no DOI, URL or page.
- Letterless year (it gives a year without its letter, but References lists lettered years): add the letter of the work the claim is about, judged from the sentence and the entries' titles.
- Reprint-form straddle (it uses the reprint form but its two years resolve to two different entries): the bibliography is correct, so do not edit it. Cite the one year whose edition the claim relies on and give the original date in words, for example "Reiman (2017), originally published 1984".

Quotation gate (it checks every quotation attributed to a work that has a full text):
- `FAIL verbatim`, `FAIL bracket`, `FAIL ellipsis`: the quoted words are not in the work's text, or are in a form the gate refuses. Find the passage in the text the entry's `fulltext_file` names, using Grep, and correct the quotation to it; if you cannot, cut the quotation.
- `FAIL licence-lost`: the work no longer has a verified full text. Cut the quotation, then check the sentences around it against what the work's tier now licenses.
- `FIX page`: drop the page locator or correct it to the page the text gives. Do not cut the quotation for this. Drop a roman-numeral or unrecognized locator.
- `FAIL unclosed-quote`: close the quotation mark where the quotation ends, or remove it.
- `WARN uncited-fulltext`: the quoted words are also in the full text of the work the line names, at the place it gives. Decide which work the words quote. If it is a named work, cite only that work. If it is a work the line does not name, cite that work instead. If none (the review's own phrase, or a match by chance), leave the line. If the same line returns after you cited, the citation is not in the quotation's sentence or in the next one in its paragraph: move it there.
- `WARN uncited`: if the words quote a work, add its citation. A question, a scare quote or the review's own phrase stays.
- `WARN cap`: shorten the quotation where you can.

`CHECK retracted-cited` lists a sentence that cites a retracted or withdrawn work. For each such sentence, read it and the passage around it, and enter it in `retracted_status` with `states_status` true when the passage states the status and false when it does not. Edit nothing for this.

Other `CHECK` lines are telemetry: leave them.

## Inputs

Working directory: `{workdir}`

The review: `{review_path}`

The merged bibliography: `{bib_path}`

The findings: `{findings_path}`. It lists every finding with the tool that printed it, and it marks which findings block the review. Findings that block must be fixed, waived where the rules below allow it, or reported in `left`. The advisory lines need action only where the rules below say so.

Full-text files for works that have one are in `{workdir}/intermediate_files/fulltext/`; an entry's `fulltext_file` field names its text.

You have no shell. The pipeline regenerates the References section and runs every check again after you finish, so do not try to run them and do not edit the References section: it is rebuilt from the bibliography, and a line you delete comes back.

## Output

Edit the review and the bibliography in place with the Edit tool, then write your report, last, to `{report_path}`, in exactly this JSON shape:

```json
{{
  "attempt": "{attempt}",
  "fixed": ["<one line for each fix>"],
  "left": [{{"finding": "<the finding line, verbatim>", "reason": "<why you left it>"}}],
  "waived": [{{"finding": "<the lint line, verbatim>", "reason": "<why it is a false positive>"}}],
  "bib_edits": ["<citekey>: <what you changed, for example year 2017 -> 2018>"],
  "retracted_status": [{{"sentence": "<the sentence>", "states_status": true}}]
}}
```

Copy the attempt id `{attempt}` into `attempt` unchanged: it tells the pipeline that the report comes from this attempt and not from an earlier one. Use an empty list where there is nothing to report. The user sees these lists in the summary of the review, so be exact. Write the report only after your edits are saved: without a valid report the whole task counts as failed and is run again, whatever else is on disk. Your final message is not read.

## Boundaries

- Edit only `{review_path}` and `{bib_path}`. The domain bibliographies, the plan, the outline and the section files are inputs of the pipeline and stay as they are.
- A bibliography edit is one of three kinds: a `year`, an author spelling that differs from the prose, or a new entry for a primary or legal source the prose cites. Record each in `bib_edits`. The bibliography is checked on every write; if a write is refused, read the reason, then correct the entry or report the finding in `left`.
- Never delete a citation to silence a check: a missing or ambiguous citation is fixed at its cause.
- Waive a lint finding only when you judge it a false positive and its kind is one of: {waivable_kinds}. Copy the finding line exactly into `waived` with your reason, and do not edit the text to hide it. An `ERROR citation` line, a quotation `FAIL` or `FIX`, and a checker crash can never be waived.
- A fix never adds a claim about a work: within a sentence, say no more about a work than the sentence already did, and cut when a fix would need more.
- Add no work to the review other than the primary or legal sources above.
