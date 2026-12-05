---
id: PL-67
title: Package a verbatim fetch tool with PhilLit
status: Later
assignee: []
created_date: '2026-12-01T22:05:50Z'
updated_date: '2026-12-05T12:40:36Z'
labels:
  - agents
dependencies: []
priority: low
ordinal: 2100
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** when `fetch_web.py` cannot get a page (JavaScript-built pages, bot blocks), a research agent today falls back to Claude Code's WebFetch, which returns a smaller model's summary, not the page text, so the barrier's span check against that capture proves nothing. PL-43, "Workflow milestone 2", lets an agent capture count for EVIDENCE-WEB only when a verbatim fetch tool supplied the text, else the work is existence only. Users without such a tool lose those web sources. Johannes has his own fetch tool (`~/github-repos/fetch-doc-mcp`, the `fetch` and `fetch-doc` MCP servers); packaging it, or an equivalent, with the plugin would give every user a verbatim fallback. Check cross-platform install (uv, no node), the service box, and that it refuses private and tailnet hosts.
**First step:** compare Johannes's tool (`fetch` and `fetch-doc`) with Claude Code's WebFetch on the same pages, for text quality (verbatim, complete, PDFs) and for cost, before deciding to package it.
<!-- SECTION:DESCRIPTION:END -->
