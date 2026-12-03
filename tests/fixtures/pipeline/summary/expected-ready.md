# Run summary: demo

Lange 2026, "Epistemic Deference to Machines" (lange2026deference, lange2026epistemic, EVIDENCE-EXISTENCE): the review did not verify what it argues, so any conclusion that depends on it needs your check against the text.

Risko 2016, "Cognitive Offloading" (risko2016cognitive, EVIDENCE-NONE): the review did not verify what it argues, so any conclusion that depends on it needs your check against the text.

The review passed its checks. This summary was written just before the review was published.

## Named works

Tier override for Lange 2026, "Epistemic Deference to Machines":

```
Tier override (user request): lange2026deference, lange2026epistemic (EVIDENCE-EXISTENCE); user's description: "the paper on deference to 'expert' machines"
```

Cited in the review: yes.

Tier override for Risko 2016, "Cognitive Offloading":

```
Tier override (user request): risko2016cognitive (EVIDENCE-NONE)
```

Cited in the review: no. The work is not included in the review.

Clark 2003, "Machines and Minds": the named work could not be identified (several works match), so it has no override.

## Anchors

Risko 2016, "Cognitive Offloading": no PDF (not_found).

- https://example.org/paper.pdf (example.org): Experts: Which Ones Should You Trust?

These links are unchecked search results; any of them may be a review, a CV or another work. A checked copy of a work helps later reviews (in the service, an upload joins the shared repository; locally, add it to Zotero or the PDF folder).

Risko 2016, "Cognitive Offloading": the stored PDF could not be bound to its bib entry (the usual cause is a year the metadata cleaner changed), so the review did not use its text.

## Gap texts

Gap texts: acquired 4, not_found 5; 3 suggested.

Errors:

```
1/marchal2026architecting: OSError: disk full
```

Warnings:

```
suggestions: 2 not asked (cap or time), 1 failed
```

Works without a text for which links were found:

Müller 2020, "Trust and AI":

- https://example.org/muller.pdf (example.org): Trust and AI (PDF)

These links are unchecked search results; any of them may be a review, a CV or another work. A checked copy of a work helps later reviews (in the service, an upload joins the shared repository; locally, add it to Zotero or the PDF folder). This review was finished without them.

## Evidence barrier

The barrier ran degraded, because of:

```
domain 3: cleaning_ledger missing
```

```
encyclopedia articles failed to fetch: sep:trust, iep:autonomy
```

Venue check: skipped (no OPENALEX_API_KEY). OPENALEX_API_KEY is optional; obtaining one is free.

Publication-status lookup: partial (3 entries were not checked).

Abstract check: candidates 117, corroborated 117, corroboration_deadline 2, mismatch 0, probe_error 0, source_empty 0, transport_failed 0.

2 entries did not fit the abstract check's time bound: those works stay citable, without claims about what they argue.

Full-text pass: rejected: identity_mismatch 1; 1 stored PDFs matched no entry.

## Source issues during literature search

```
Domain Epistemic trust: CORE:  no API key set
```

```
Domain Epistemic trust: Semantic Scholar: HTTP 429 after 3 retries
```

Domain Machine testimony reported no source issues; its NOTABLE_GAPS text:

```
Stage 1 fetch failed: testimony (status: 503)
Little work on  machine testimony in law.
```

## Candidates not kept

Domain Epistemic trust, dropped by Verify:

```
intermediate_files/json/s2_1_main.json record 3: no_match (no source found the work)
```

```
https://example.org/post: insufficient_identity
```

Domain Epistemic trust, dropped by the annotator:

```
k1: a book review, not the book
```

Domain Epistemic trust, dropped by the bib step:

```
webx: fill not in capture (title 'Gone')
```

Domain Epistemic trust, kept works whose note was not written from the attested abstract:

```
smith2019deep: no attested abstract
```

## Sections

Section 1 (Introduction), unsupported and cut:

```
Goldman (2001) shows experts agree - no support in the abstract
```

Section 1 (Introduction), narrowed:

```
Lange (2026) proves -> argues - the tier licenses existence only
```

## Build

Full texts lost in the merge:

```
[FULLTEXT-LOST] ghosh2026experimental: the merged entry is another work's identity (from literature-domain-7.bib:ghosh2026experimental)
```

Override lines that gained a surviving key:

```
Tier override (user request): lange2026deference, lange2026epistemic (EVIDENCE-EXISTENCE); user's description: "the paper on deference to 'expert' machines"
```

## Year conflicts

```
[DEDUPE-DOI] year conflict: 'smith2019deep' (2019, a.bib) and 'smith2020deep' (2020, b.bib) share DOI 10.1000/example.1 - the survivor 'smith2019deep' keeps 2019, chosen by abstract and importance, not by year; check it against the prose (and CrossRef) and fix the wrong year before generating the bibliography
```

CrossRef (may be the online-first year): 2020.

Ended: fixed in fix round 1.

```
[DEDUPE] year conflict: 'risko2016cognitive' (2016, a.bib) and 'risko2016offloading' (2017, b.bib) share one citation key - the survivor 'risko2016cognitive' keeps 2016, chosen by abstract and importance, not by year; check it against the prose (and CrossRef) and fix the wrong year before generating the bibliography
```

CrossRef (may be the online-first year): no year.

Ended: left in fix round 2, with the reason:

```
the prose cites the 2016 original
```

## Checks

Final check: round 3.

CHECK lines of the last run:

```
CHECK reporting-verb: goldman2001experts (EVIDENCE-EXISTENCE): ---
title: T
---

## Introduction

Goldman (2001) argues that experts differ.
```

```
CHECK none-cited: lange2026epistemic   (EVIDENCE-NONE):  two  spaces [user-requested override]
```

The user asked for this work.

Sentences citing a retracted or withdrawn work whose passage does not state the status:

```
Smith (2019) found an effect.
```

```
QUOTES-SUMMARY: {"spans": 1, "titles_skipped": 0, "fulltext_attributed": 0, "fail_unclosed_quote": 0, "fail_licence_lost": 0, "fail_verbatim": 0, "fail_bracket": 0, "fail_ellipsis": 0, "fix_page": 0, "warn_cap": 0, "warn_uncited": 1, "warn_uncited_fulltext": 0, "watched": 0}
```

```
WARN uncited-fulltext: "testing helps" [line 5] is in the full text of goldman2001experts at p. 12
```

```
WARN cap: kosmyna2025brain quotes 140 words in total [lines 9, 12]
```

Year-letter lines from References:

```
[LETTER] cited lee2025impact as 2025b but not lee2025hidden (2025a)
```

Unresolved citation collisions:

```
[COLLISION] ambiguous: lee2025impact, lee2025hidden share surname/year and no parseable citation form discriminates - all kept, possible phantom references
```

## Fix rounds

### Fix round 1

Waived:

```
literature-review-demo.md:41:1: MD013: Line length [Expected: 80; Actual: 212]
```

Reason:

```
a DOI URL in References
```

Bib edit:

```
smith2019deep: year 2019 -> 2020 (CrossRef)
```

### Fix round 2

Bib edit:

```
added @misc gdpr2016 for (GDPR 2016)
```

### Left by the final round (3)

```
[COLLISION] ambiguous: lee2025impact, lee2025hidden share surname/year and no parseable citation form discriminates - all kept, possible phantom references
```

Reason:

```
the prose cites both works
```

## Delivery

```
SPLIT-NOTICE: dropped a comment block without a DOMAIN: header that held analysis
```

```
WARN pdf-missing-characters: the PDF lacks U+0263 x3, U+2A7D x1; none of the fonts tried has them
```

The Markdown and DOCX files keep the characters the PDF lacks.

## Agents

annotator: 2 unit(s), 2 attempt(s).

assembler: 3 unit(s), 3 attempt(s).

finder: 2 unit(s), 3 attempt(s); find-1 took 2 attempts.

planner: 1 unit(s), 1 attempt(s).

synthesis-planner: 1 unit(s), 1 attempt(s).

writer: 2 unit(s), 3 attempt(s); write-2 took 2 attempts.

Domains given a broadened attempt: find-1.

The pipeline worker was restarted 1 time(s).
