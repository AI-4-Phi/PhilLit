---
name: check-bibliography
description: Checks every entry of a BibTeX (.bib) file against CrossRef, whether each work exists and whether its title, authors, year, venue and DOI are right, and reports parse problems, duplicate keys and, for each entry, whether it is confirmed, needs corrections, carries another work's DOI, was not found, is inconclusive, could not be checked or was skipped. Use whenever the user asks to check, audit, validate or verify a .bib file, a bibliography or a reference list exported from Zotero, Mendeley or another reference manager. It never edits the file. For one or a few citations given in text use verify-citation; to find new literature use find-literature, or literature-review for a written review.
allowed-tools: Bash, Read
---

# Check a bibliography

**Setup check**: if the current directory has no `.phillit/` marker, PhilLit has not been set up here. Offer to run `/phillit:setup` (a quick one-time step); if the user declines, continue.

## 1. Run the check

```bash
bash "$PHILLIT_ROOT/bin/phillit-run" skills/philosophy-research/scripts/check_citations.py bib "<file.bib>" --output "<file>-check.json"
```

Name the output after the file (`refs.bib` gives `refs-check.json`), never the `.bib` itself. Run it with the Bash tool in the foreground with timeout 600000. Add `--fallback` when the user wants works missing from CrossRef (books, many chapters) looked up in Semantic Scholar and OpenAlex as well. When they are checking again after fixing entries, add `--no-cache` on the first pass only.

It prints a short summary and writes the full report to the output file; read that file. Exit 2 (the file cannot be read or is not UTF-8) or exit 1 (no entry could be parsed): report the `error` and stop. If `unchecked_time` is not empty, time ran out: run the command again without `--no-cache` (entries already checked come back quickly from the cache) until it is empty. Stop when a run's `unchecked_time` list does not shrink, and tell the user which entries remain unchecked.

## 2. Report

Start with one line of counts per verdict. Then report `parse_errors` and `duplicate_keys`, if any (each occurrence of a duplicate key was checked on its own). Then a table of every entry that is not `confirmed` or `skipped`, corrections first: key, line, the verdict in plain words, and what differs (the record's value and the database in the result's `source`) or why. Then list the skipped entries with their reasons in one short paragraph, and give the number confirmed, saying that their `unchecked` fields were not verified. Present each result from its own fields: `source` names the database the entry was identified in (CrossRef, or with `--fallback` Semantic Scholar or OpenAlex), `unavailable` and `rejected` the databases that could not be asked or refused the request, and `notes` what else the check found, including why a field is `unchecked`.

- **corrections**: identified, but the fields in `differs` disagree with the record from `source`. Fields the check could not settle are `unchecked` with a note, never corrections: a year one apart (possibly online-first against print), a book's or a cited edition's year (the record may be another printing or edition), a venue or year of a record found only by title that may be a reprint, a subtitle-only title difference, and any DOI not from CrossRef or not registered with it (a DataCite DOI, say).
- **doi_other_work**: the entry's DOI belongs to another work or publication (shown); when the cited work was found, `found` is its record and `differs` its other fields that disagree; `doi_correction`, when present, is the cited work's DOI.
- **not_found**: not in CrossRef, which lacks many books, chapters and preprints; never say the work does not exist. Without `--fallback` no other database was asked; offer to run again with it.
- **inconclusive**: a record with the title was found but identity was not settled (another first author, a missing author, another kind of publication such as a reprint, or several different works).
- **could_not_check**: a database the answer depends on, named in `unavailable` or `rejected`, could not be asked or refused the request; suggest running again later.
- **skipped**: web pages, arXiv-only preprints, entries without a title, and entries that inherit fields through `crossref`; CrossRef cannot judge them.
- A field in `unchecked` was missing on one side, or was a `@string` macro, which is not expanded. Do not call it right.

Never edit the `.bib` file unless the user asks. If they do, change only the fields the report lists in `differs`, to the record's values. In a PhilLit workspace a check runs after each edit of a `.bib` file and may report LaTeX escapes, BibLaTeX fields or missing fields: those are the review pipeline's rules for its own bibliographies, not errors in the user's file, so mention them only if the user asks.
