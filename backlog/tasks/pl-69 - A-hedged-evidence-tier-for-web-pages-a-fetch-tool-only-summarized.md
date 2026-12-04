---
id: PL-69
title: A hedged evidence tier for web pages a fetch tool only summarized
status: Later
assignee: []
created_date: '2026-12-02T11:27:23Z'
updated_date: '2026-12-04T07:55:44Z'
labels:
  - barrier
  - agents
dependencies: []
type: feature
project: Accuracy
ordinal: 1100
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** Johannes ruled (2026-12-02) that the accuracy/inclusivity trade-off was too strict: a web source must not be lost only because a fetch tool (WebFetch) returned a summary instead of the page text. Such a summary counts like secondary literature attributing a view: no direct quotation, and its content is stated hedged ("can be viewed as", "can be seen as"). Today Verify drops such a capture as `unverified page text` (`web_evidence.capture_provenance`), and the barrier gives `EVIDENCE-WEB` only to verbatim captures.

Scope: a new tier (working name `EVIDENCE-WEB-SUMMARY`), modelled on `EVIDENCE-CONTEXT`: a capture class for non-verbatim fetchers in `web_evidence`; Verify keeps the page (the URL must still resolve, so no fabricated page); the barrier stamps the tier and the licensed field; a writer tier-table row with the hedge rule; support lines naming that field accepted by `check_evidence`; `check_quotes` refuses quotations from it; the `fill not in capture` rule reconsidered (a summary is not verbatim text for metadata fills); conventions.md, CLAUDE.md, the service mirror. Needs a short design approved by Johannes before building. Measured: run 1 of PL-43 part 1 had 13 web captures, all script-fetched, so the current drop cost little there. PL-67 (a packaged verbatim fetch tool) reduces how often the tier is needed.
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Approved (Johannes, 2026-12-02) as the next build after PL-43 Part 1 is released: write the short design, get his approval, then build. It comes before PL-43 Part 2, so Part 2's measurement includes it.

Deferred by Johannes (2026-12-04) after measurement: six runs (five local, one service) had 55 web captures, all verbatim script fetches; no page was dropped as unverified page text or for a failed fetch. Pick up when a run loses a page this way. Design idea held: self-fetch the URL first (full EVIDENCE-WEB if it works), hedged tier only for pages the script cannot fetch.
<!-- SECTION:NOTES:END -->
