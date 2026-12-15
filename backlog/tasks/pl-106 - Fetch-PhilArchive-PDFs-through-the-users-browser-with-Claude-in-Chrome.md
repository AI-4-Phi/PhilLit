---
id: PL-106
title: Fetch PhilArchive PDFs through the user's browser with Claude in Chrome
status: Later
assignee: []
created_date: '2026-12-15T10:28:15Z'
labels: []
dependencies: []
type: feature
project: Coverage
ordinal: 2600
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** PhilArchive (philpapers.org/archive/*.pdf) holds the only open copy of many philosophy papers, and it answers every scripted fetch with HTTP 403 and `cf-mitigated: challenge` (Cloudflare's bot check). This was measured from dove and from the phillit-service host, with a generic user agent and with `PhilLitBot/1.0`. In service review a81d02be, 6 of the 40 works left without a full text had their only open copy there. OpenAlex lists these copies as green-OA locations, e.g. https://philpapers.org/archive/THOAID-2.pdf for 10.1007/s43681-023-00326-0. PhilLit runs on the user's own machine, so Claude in Chrome could drive the user's own browser session to fetch such a PDF: the download is then the user's own access. The service cannot do this.

**Scope:** research first, no code. Settle:
- whether the extension is available in a review's session, and how the run detects it. Known so far: the tools load only in a session started with Chrome enabled (`--chrome`, or `/chrome` then a restart), and the extension is tied to one claude.ai account. Unknown: whether workflow agents, or only the main session, can call the tools.
- how a fetched PDF enters acquisition (`acquire_fulltext.py`) with the same identity check as any other source (`fulltext.py`);
- how the user consents and sees what is fetched;
- what happens when no browser is connected: the work keeps its current tier, and the run reports it.

**Brings it forward:** Johannes asks for it, or new reviews show PhilArchive-only gaps among central works.
<!-- SECTION:DESCRIPTION:END -->
