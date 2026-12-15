---
id: PL-76
title: Verify books against Open Library
status: Later
assignee: []
created_date: '2026-12-03T12:27:52Z'
updated_date: '2026-12-15T10:27:44Z'
labels: []
dependencies: []
priority: high
type: feature
project: Coverage
ordinal: 2500
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** older monographs and primary texts often cannot be verified against the indexed APIs, so they are stamped `EVIDENCE-NONE` and go uncited, even when a review's whole subject is the tradition they belong to. Verification stays mandatory (Johannes, 2026-09-15); the way out is to widen what can be verified. Open Library would let the engine verify books that the current sources miss.

**Evidence** (measured in phillit-service on 2026-09-26, over the 23 unique `EVIDENCE-NONE` works of service review `9218e6302c2a4ebe`; a work counts as resolved when the title and the first author's surname both match, each hit checked by hand):
- 13 of the 23 are books, 9 are articles or working papers (mostly law reviews), 1 is an SEP entry.
- **Open Library resolves all 13 books** (Vile 1967, Gwyn 1965, Pocock 1975, Polybius, Montesquieu, Shklar, Rahe, von Fritz, the Federalist, Powell, Landemore and Elster, Komesar, Lijphart), 10 of them with the bib's own year among the listed editions. It resolves none of the articles. So up to 13 of 23 would leave the floor.
- **Crossref's gap is edition identity, not absence.** Its search returned five same-work records under another date (a reprint, a later DOI, a chapter DOI, SSRN preprints) and five false matches carrying the author's name (book reviews, other chapters). So a new rung must not trust a bare title-plus-author hit.
- Not settled: HathiTrust (reachable only through OCLC numbers, which 11 of 13 lacked), Wikidata (throttled; descriptions do not name authors), Google Books (HTTP 429 without a key), OAPEN (timed out), Gutendex (HTTP 403 to non-browser clients).

**Scope:** an existence rung for books (`@book`, and entries the type map treats as books) that looks a work up on Open Library by title and author and accepts it only on a title and first-author-surname match. Decide what a match licenses (existence only, or year too) and how editions interact with the year rules, given the reprint-year hazard the book-year bound already guards.

**Before code:** read Open Library's licensing and usage guidelines. Its stated terms fit (real-time, low-volume, on behalf of users, cached, identified by a User-Agent with a contact address), but confirm them.

**Service side:** phillit-service tracks the port as PS-41, "More sources for canonical texts". Adding `openlibrary.org` there is a two-site egress allowlist change.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
More evidence (service review a81d02be, 2026-12-15): canonical monographs that CrossRef holds only as chapters. Since ab81ea3 a CHOICE review-notice DOI no longer becomes the book's identity, but such books are then kept from the S2 record alone, as @misc with no publisher: Young 2011, "Responsibility for Justice" (S2 also lists the foreword writer Nussbaum as co-author), and Medina 2012, "The Epistemology of Resistance" (a CrossRef chapter title conflicts). An Open Library rung would give them @book, a publisher and the true author list.
<!-- SECTION:NOTES:END -->
