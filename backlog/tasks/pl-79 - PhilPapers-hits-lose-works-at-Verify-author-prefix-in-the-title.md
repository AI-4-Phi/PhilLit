---
id: PL-79
title: 'PhilPapers hits lose works at Verify: author prefix in the title'
status: To Do
assignee: []
created_date: '2026-12-03T16:40:03Z'
labels: []
dependencies: []
type: bug
project: Coverage
ordinal: 1000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** Verify drops real works that the finder found on PhilPapers. A PhilPapers record built from a Brave hit takes the page title, which reads "Author, Title"; only " - PhilPapers" is stripped, and authors and year stay empty. Verify searches that literal title and finds nothing. Under the old researcher an agent read past the prefix, so this is a regression of the Research split (PL-43, "Workflow milestone 2: split research into Find, Merge, Verify, Annotate").

Evidence: phillit-service run 8aee228e74da405c (e9bde4d, 7 domains): 9 of 12 `no_match` drops have this shape, e.g. `philpapers_1_q1.json` record 0 = title "Federico Luzzi, Testimonial Injustice Without Credibility Deficit", authors None, year None. Three more drops look like quote-truncated titles from the same source ("“White Ignorance", "“Vulnerability", "“Tracking Epistemic Violence"). Files on the box: /srv/phillit/data/reviews/8aee228e74da405c.

Scope: parse "Author(s), Title" (with " & " co-authors) off PhilPapers page titles in `brave_search.py` / `search_philpapers.py`, filling authors; and/or let Verify retry a philpapers_via_brave title with a leading "Name, " stripped. Check the quote-truncated titles. A Verify-side retry must still match on the author, so a stripped prefix cannot pair a title with another work.
<!-- SECTION:DESCRIPTION:END -->
