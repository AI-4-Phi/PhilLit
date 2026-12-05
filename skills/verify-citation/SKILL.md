---
name: verify-citation
description: Checks whether one or a few cited works exist and whether their title, authors, year, venue and DOI are right, by looking each up in CrossRef, Semantic Scholar and OpenAlex, and says for each whether it is confirmed, needs corrections, carries another work's DOI, was not found, is inconclusive or could not be checked. Use whenever the user asks to verify, confirm or fact-check a citation or reference, asks whether a paper or book exists or is cited correctly, or pastes references (an AI's included) and asks if they are real. For a whole .bib file use check-bibliography; to find new literature use find-literature, or literature-review for a written review.
allowed-tools: Bash, Read
---

# Verify a citation

**Setup check**: if the current directory has no `.phillit/` marker, PhilLit has not been set up here. Offer to run `/phillit:setup` (a quick one-time step); if the user declines, continue.

## 1. Read the citations

For each citation take only what it says: the title (needed), the first author's name as cited (the full name when the citation gives it, since a different given name can tell two works apart; else the surname), the year, the DOI, and the venue (journal, book title or publisher). Never fill a field from memory: the check compares what the citation says. A citation without a title cannot be checked; say so.

## 2. Run the check

One citation, leaving out the flags for fields it does not give:

```bash
bash "$PHILLIT_ROOT/bin/phillit-run" skills/philosophy-research/scripts/check_citations.py cite --title "<title>" --author "<first author as cited>" --year <year> --doi "<doi>" --venue "<venue>"
```

Several citations in one call, as a JSON list on stdin (`author` is the first author's full name as cited, or the surname if that is all it gives; give `authors`, a list of names, only when the citation lists them all):

```bash
bash "$PHILLIT_ROOT/bin/phillit-run" skills/philosophy-research/scripts/check_citations.py cite --json - <<'EOF'
[{"title": "...", "author": "...", "year": "...", "doi": "...", "venue": "..."}]
EOF
```

Run it with the Bash tool in the foreground with timeout 600000. It prints one JSON object; each item of `results` has a `verdict`, a `detail`, and, when the work was identified, the `record` it was compared with, its `source`, and the fields that are `same`, `differs` and `unchecked`. A `status` of `error` or a nonzero exit: report the message and stop. If any result is `unchecked_time`, run the command again for those citations.

## 3. Report

Lead with a table of every citation that is not `confirmed`: the citation, the verdict in plain words, and what differs or why. Then list the confirmed ones briefly, naming any `unchecked` field: those fields were not verified, so do not call them right. Present each result from its own fields: name the database it was identified in from its `source` (CrossRef, Semantic Scholar or OpenAlex), and the databases that could not be asked or refused the request from its `unavailable` and `rejected`, which a result can list whatever its verdict; follow its `notes`, which say why a field was left `unchecked`.

- **confirmed**: the work was identified, and no checked field differs.
- **corrections**: the work was identified, but the fields in `differs` disagree with the record; give the record's value and the database in `source`. Fields the check could not settle are `unchecked` with a note, never corrections: a year one apart (possibly online-first against print), a book's or a cited edition's year (the record may be another printing or edition), a venue or year of a record found only by title that may be a reprint, a subtitle-only title difference, and any DOI not from CrossRef or not registered with it.
- **doi_other_work**: the DOI belongs to another work or publication (shown); if the cited work was found, `found` is its record and `differs` lists its other fields that disagree; if `doi_correction` is present, that is the cited work's DOI.
- **not_found**: no acceptable match in the databases the `detail` names. That is not proof that the work does not exist (books and recent or obscure works are often missing), so never say it does not exist.
- **inconclusive**: a record with the title was found, but identity could not be settled (another first author, a missing author, another kind of publication such as a reprint, or several different works); show the candidates.
- **could_not_check**: a database the answer depends on could not be asked or refused the request (named in `unavailable` and `rejected`); suggest running the check again later.

Write corrections only from the result's own values, never from memory. Do not edit a file of the user's unless they ask.
