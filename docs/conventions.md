# Shared Format Conventions

Specifications shared across literature review agents. Reference this file for format standards.

---

## UTF-8 Encoding

**All output files MUST use UTF-8 encoding.**

Requirements:
- Preserve diacritics in author names exactly (e.g., Kästner, Müller, García)
- Use proper special characters: ä ö ü é è ñ ç etc.
- Use typographic characters: em-dash (—), en-dash (–), curly quotes (" " ' ')
- Never convert special characters to ASCII approximations
- Never use LaTeX commands for special characters

**Verification**: `file [filename]` reports UTF-8 (e.g. "Unicode text, UTF-8 text"); a pure-ASCII file reports "ASCII text", which is also valid UTF-8

---

## BibTeX Format Specification

### Entry Types

| Type | Use For |
|------|---------|
| `@article` | Journal articles |
| `@book` | Books |
| `@incollection` | Book chapters |
| `@inproceedings` | Conference papers |
| `@phdthesis` | Dissertations |
| `@misc` | SEP entries, online resources (encyclopedia entries reach evidence through the context channel — see the Evidence Tiers note) |

**Determining entry type from CrossRef**: When `verify_paper.py` returns a `suggested_bibtex_type` field, **use it**. CrossRef knows whether a DOI is a journal article or a book chapter. Common mapping:
- CrossRef `journal-article` → `@article` (use `container_title` as `journal`)
- CrossRef `book-chapter` → `@incollection` (use `container_title` as `booktitle`, include `publisher`, and `series` when the output carries one)
- CrossRef `book` / `edited-book` → `@book` (for `edited-book`, use `editor` instead of `author`)
- CrossRef `proceedings-article` → `@inproceedings` (use `container_title` as `booktitle`, and `series` when the output carries one)

**`container_title` may need disambiguating from a SERIES name.** CrossRef's
raw `container-title` is an ARRAY, and for a `book-chapter` or
`proceedings-article` it can hold both the series and the volume together.
`verify_paper.py`'s `disambiguate_container` resolves which element is the
volume by looking up the parent volume's own CrossRef record by ISBN:
`container_title` is set to the volume only when every returned parent
record unanimously names the same array element as its own title; `series`
is populated only when at least one parent record carries a `container-title`
of its own that corroborates the one remaining element, and no
container-title-bearing parent lacks it, and only for exactly-two-usable-element
arrays (a 3+-usable-element array fixes `container_title` alone and leaves
`series` empty). On any lookup failure, ambiguity, or disagreement among
parents, disambiguation bails to the incumbent fallback: `container_title`
= the array's first element, `series` empty. **Do not "fix" a bailed entry
by reading `[1]`** — array order is undocumented, so without a parent
match there is no authority either way.

See `CROSSREF_TO_BIBTEX_TYPE` in `verify_paper.py` for the full mapping.

### Citation Keys

Format: `authorYYYYkeyword`

Examples: `frankfurt1971freedom`, `fischerravizza1998responsibility`

### Author Names

Format: `Last, First Middle and Last2, First2`

```bibtex
author = {Frankfurt, Harry G.}
author = {Fischer, John Martin and Ravizza, Mark}
author = {Smith, John and Jones, Mary and Brown, David}
```

### Required Fields by Entry Type

**@article**: author, title, journal, year
- Include volume, pages only if API provides them
- Optional: number, doi
- Note: If API doesn't provide journal/venue, use `@misc` instead

**@book**: author, title, publisher, year
- Optional: address, doi, edition

**@incollection**: author, title, booktitle, publisher, year
- Include pages only if API provides them
- Optional: editor, address

**@misc**: author, title, year, howpublished OR url
- Use for papers with no venue info, web sources, preprints

**@misc (arXiv preprint)** — template:
```bibtex
@misc{authorYYYYkeyword,
  author = {Last, First},
  title = {Title of Paper},
  year = {YYYY},
  howpublished = {arXiv:XXXX.XXXXX},
  note = {arXiv:XXXX.XXXXX. POSITION: ... COMMENT: ...},
  keywords = {topic-tag, preprint, Medium}
}
```
Combine the arXiv ID and the note in a **single `note` field**. Do NOT use separate `note` fields for the ID and the annotation.

### The `note` field's layout

Code writes the note's labels and joins its parts; agent text reaches it only as the parts below, and a part that holds `CORE ARGUMENT:`, `POSITION:`, `COMMENT:`, `RELEVANCE:` or `Domain <n> (` is refused. The parts:

- `CORE ARGUMENT:` the describer's account of what the work argues. Only a web work with an accepted capture has one (a fixed sentence when the describer abstained because the text does not state the argument); a work with an abstract has none, because its abstract says what it argues.
- `POSITION:` the name of the annotator's position group that holds the work. Only a grouped work has one.
- `COMMENT:` the annotator's one sentence that relates the work to another work or to a key question. Most works have none. A comment names another work as a `[key]` token, which code writes as the work's citekey.

A work one domain keeps (each line only when the work has that part):

```
CORE ARGUMENT: <description>
POSITION: <that domain's position name>
COMMENT: <that domain's comment>
```

A work several domains keep: the `CORE ARGUMENT:` part first (web works only), then for each keeping domain that has a position or a comment, in ascending order, `Domain <n> (<name>):` with its `POSITION:` and `COMMENT:` lines. A work with no part has no `note` field. The bib holds the note flattened to one line.

The domain's `@comment` block carries `KEY_POSITIONS`, rendered by code from the annotator's position groups: each group's name, summary, member citekeys (`Works:`) and, when the annotator wrote one, a `Relation:` line.

`POSITION:`, `COMMENT:` and `KEY_POSITIONS` are navigation: they help an agent find and place works and license no claim about any work at any tier. Only the `CORE ARGUMENT:` part of an `EVIDENCE-WEB` entry licenses a characterisation (see the tier below).

### Importance (`High`, `Medium`, `Low`)

The importance token in `keywords` is the priority with which the review should cite the work: `High` (the review should cite it), `Medium` (cite where a section needs it), `Low` (bibliography only). The annotator rates each kept work; the criteria are in `agents/literature-annotator.md`. The bib step raises a work Merge flagged as highly cited (`highly_cited`: a citation count of at least 20 and a rate of citations per year of age in the top 15 percent of the review's works that have a count, from the counts Verify recorded) to `High`, and a work several domains keep takes the highest rating any keeping domain gave. The synthesis planner sees every High and Medium entry in full and a Low work as one line in `low-works.md`; a section's writer receives its High and Medium works and the works its section names. Importance licenses nothing about what a work says.

### Field Uniqueness Rule

> Every field name must appear **at most once** per entry. Duplicate fields (e.g., two `note` fields) produce invalid BibTeX and will be rejected by validation hooks.

### DOI Field

- Only include verified DOIs from publisher sites or CrossRef
- Format: `doi = {10.XXXX/xxxxx}` (no URL prefix)
- If DOI unavailable, omit the field — never fabricate

### Venue Status Field (engine-stamped)

`venue_status = {low-visibility}` is added by the evidence barrier (Evidence stage)
to entries whose `journal` resolves in OpenAlex as non-core, not DOAJ-listed,
and with an h-index below 15. It is a caveat for the synthesis writer, not a
claim about the work. Only flagged entries carry it — absence means "not
flagged, not evaluated, or vetting did not run" (vetting needs a free
`OPENALEX_API_KEY` and can be switched off with `PHILLIT_VET_VENUES=0`).
Agents must never write this field by hand.

### Status Notice Field (barrier-stamped)

`status_notice = {<item>; <item>; ...}` is added by the evidence barrier
(Evidence stage) when CrossRef lists an update relation for the entry's own DOI,
or the DOI is a CrossRef preprint. Items: `retraction <doi>`,
`partial_retraction <doi>`, `withdrawal <doi>`, `expression_of_concern <doi>`,
`correction <doi>` (CrossRef correction, erratum or corrigendum) and
`preprint`, where `<doi>` is the notice's DOI (for a retraction or
withdrawal issued in place, the article's own DOI). `preprint` comes from
CrossRef (a posted-content preprint) or, with no network call, from the
entry's own fields: no `journal`, and an arXiv DOI (`10.48550/`),
`archiveprefix = {arXiv}` with an `eprint`, or a `howpublished` naming arXiv.
Each notice's own CrossRef record is read too, and an item whose notice was
rescinded or retracted (or could not be read) is dropped. Only entries with a DOI,
not at `EVIDENCE-NONE`, whose CrossRef record matches their first author (or,
for a book CrossRef records by its editors, first editor) and title are
looked up; arXiv DOIs are not. Absence means "no status fact is
licensed for this entry in this run", never "no notice exists" (the
`status_notice` object in `evidence_report.json` says per entry why).
`PHILLIT_STATUS_NOTICE=0` switches the lookup off. The synthesis writer
states a status only from this field, in fixed wording (see
`agents/synthesis-writer.md`). Agents must never write this field by hand.

**One rule for barrier-stamped metadata facts** (`venue_status`,
`status_notice`): they license the metadata fact only, never content. A
`status_notice` licenses that a notice exists, not what it changed or why; a
`venue_status` says how visible the venue is, not how good the work is.

### Year Suffix Field (engine-stamped)

`year_suffix = {a}` is added by the evidence barrier (Evidence stage) when one
author has two or more works in the same year, following Chicago 15.18. The
`year` field itself is never modified: `2010a` in a `year` field would be
rejected by the `\d{4}` guards in `check_evidence.py` and `resolve_context.py`.
References render `2010a`; in-text citations must carry the same letter.
Letters are assigned once per run, over all domain bibliographies at once, so
the same work carries the same letter in every domain. Copies under one
citekey with the same authors and year whose titles differ only by a subtitle
(and whose DOIs do not conflict) count as one work. They are packed
`a`, `b`, `c` with no gaps, and the barrier strips and re-derives them on every
run — so if the bibliography changes between runs, a work's letter can change.
That is safe within a review, because assignment happens at the evidence
barrier (Evidence stage) and every writer runs after it; it is only a hazard if a bib is edited
and the renderer re-run without re-running the writers. Agents must never write
this field by hand.

### Same Work Group Field (barrier-stamped)

`same_work_group = {key1, key2, ...}` is added by the evidence barrier
(Evidence stage) to entries whose title and first author match across different
years — usually one work cited twice via a reprint or reissue. It is an
advisory for the synthesis writer, who cites the group once (see
`agents/synthesis-writer.md`) rather than presenting the members as distinct
positions. Absence means not grouped, or grouped but withheld (the group
collapsed to a single shared citekey, or a citekey carries two conflicting
comparison years) — not "not a reprint." Agents must never write this field
by hand.

### Full Text File Field (barrier-stamped)

`fulltext_file = {intermediate_files/fulltext/<slug>.txt}` is added by the
evidence barrier (Evidence stage) to entries it stamps `EVIDENCE-FULLTEXT`: the
path, relative to the review folder, of the text the barrier rendered from the
stored PDF. Each page opens with a marker line: `[[page N]]` when the page
carries the printed number the entry's `pages` field predicts, otherwise
`[[sheet N]]` (the PDF's page index, never a citable page). Dedupe carries the
field into a merged entry and keeps the tier only when the text still hashes
as the barrier recorded and the merged entry is the same work: the identity
the barrier verified, or one that only gained a DOI or adds or drops a
subtitle, has the same author list, and passes the identity check again on
the stored text. That allowance needs a barrier report from 0.5.49 or later
(it records the author list); an older report gets exact matching only.
Otherwise it prints `[FULLTEXT-LOST]`. The annotated bib strips it. Agents must never write
this field by hand.

### Field Grounding — CRITICAL

**ALL bibliographic fields must come ONLY from API/tool output.**

This prevents hallucination of any metadata. The rule applies to EVERY field, not just journal names.

**Metadata source priority** (for papers with DOIs):
1. **CrossRef** (via `verify_paper.py --doi`) — authoritative source for publication metadata
2. **S2/OpenAlex/arXiv** — fallback if CrossRef unavailable

| Field | Preferred Source | Fallback Source | If Missing Everywhere |
|-------|-----------------|-----------------|----------------------|
| `author` | Any API | — | Required — don't include paper |
| `title` | Any API | — | Required — don't include paper |
| `year` | Any API | — | Required — don't include paper |
| `journal`/`booktitle` | CrossRef `container_title` (field name depends on `suggested_bibtex_type`: `journal` for articles, `booktitle` for incollection/inproceedings; **for chapters this may be the SERIES, not the volume** — see the note under "Determining entry type from CrossRef") | S2 `venue`, OpenAlex `source.name` | **Omit field entirely** |
| `volume` | CrossRef | S2/OpenAlex | **Omit field entirely** |
| `number` (issue) | CrossRef `issue` | S2/OpenAlex | **Omit field entirely** |
| `pages` | CrossRef `page` | S2/OpenAlex | **Omit field entirely** |
| `publisher` | CrossRef | S2/OpenAlex | **Omit field entirely** |
| `editor` | API output | — | **Omit field entirely** |
| `doi` | Any API or verify_paper.py | — | **Omit field entirely** |

**Never fill in missing fields from model knowledge** — even if you "recognize" the paper. This applies to ALL fields. A BibTeX entry with missing fields is preferable to one with hallucinated data.

If no venue information is available from any source, use `@misc` entry type instead of `@article`.

### Keywords Field

Format: `topic-tag, position-tag, Importance-level`

Importance levels:
- `High` — Core paper, must cite
- `Medium` — Important context
- `Low` — Peripheral but relevant

Example: `keywords = {compatibilism, free-will, High}`

### abstract Field

The paper's actual abstract. Must come from API sources only (S2, OpenAlex, CORE).

- Populated ONLY by `enrich_bibliography.py`, which the pipeline's bib step runs on each domain bib it builds — no agent writes `abstract` or `abstract_source` (the bib step builds every field from Verify's records); the enrichment ledger attests source and text hash, and unattested abstracts earn no citability tier.
- Never written by agent from memory
- Enrichment screens each source's text with the barrier's usability screen (`abstract_usability.py`) and moves on to the next source (S2, OpenAlex, CORE, then NDPR for a book) when one is unusable; an unusable prefilled abstract is replaced the same way. If no source is usable, the first text found is kept, and the barrier refuses it the tier.
- If missing from all sources: Omit field, add INCOMPLETE to keywords
- **By database id (PL-70).** The bib step writes `intermediate_files/json/source_ids-domain-N.json` (`{"version": 1, "entries": {<citekey>: {"source": "s2"|"openalex"|"core", "id"}}}`, the one reader and writer being `bib_build.read_source_ids` / `write_source_ids`) from each kept work's `source_id` in Merge's `works.json`, and passes it to enrichment as `--source-ids`. An entry without a DOI that the file lists gets its abstract from that id only, when the record found is the entry (`bib_build.record_is_entry`), with no fallback to any other route. Its enrichment-ledger record carries `id_lookup` (`{"source", "id", "outcome"}`, outcome one of `ok`, `not_found`, `unavailable`, `no_abstract`, `mismatch`, `abstained`). The barrier treats `id_lookup` only as a restriction (such an entry is checked and healed by its id or not at all, never by title); the id itself it takes from `works.json` where the sidecar agrees, never from the ledger.

### abstract_source Field

Indicates provenance of abstract content:
- `s2` — Semantic Scholar API
- `openalex` — OpenAlex API
- `core` — CORE API
- `ndpr` — Notre Dame Philosophical Reviews (first 8 substantive paragraphs extracted from book reviews — primarily descriptive of the book's content and arguments, but may include some reviewer evaluation; not author/publisher abstracts)

Example: `abstract_source = {openalex}`

### sep_context Field (Optional)

Citation context extracted from Stanford Encyclopedia of Philosophy entries.
Contains how the paper is discussed in authoritative SEP articles.

- Source: the evidence barrier (`evidence_barrier.py`) — sole author. No agent writes these fields; pre-existing values are stripped before acquisition.

Example:
```bibtex
sep_context = {Cited in 'freewill' entry: "Frankfurt (1971) argues that alternative possibilities are not required for moral responsibility."}
```

### iep_context Field (Optional)

Citation context extracted from Internet Encyclopedia of Philosophy entries.
Similar to sep_context but from IEP.

- Source: the evidence barrier (`evidence_barrier.py`) — sole author. No agent writes these fields; pre-existing values are stripped before acquisition.

### Evidence Tiers (EVIDENCE-* keyword)

The `EVIDENCE-*` token in `keywords` is the **single authority on citability** (one exception: a work the user's request asked to include, named by full title or by author and year. The pipeline's overrides step records it in `tier-overrides.md`, and the synthesis planner's and writers' briefs carry the override lines; they may then place it, and characterize it only from the user's own description, framed as the review's working account ("taken here to ..."), or else say no more than its title identifies; either way they say in reader-facing prose what this review did not verify ("this review did not verify that account"), never naming the request or the workflow, and never quote it. `pipeline_steps.match_named_work` decides which entry a named work matches; `agents/synthesis-writer.md` has the rule for what the override licenses), stamped mechanically by the evidence barrier (Evidence stage) (and re-stamped attestation-aware on dedup merge — the one sanctioned mutation after the barrier; no stage adds content-evidence fields after it):

- `EVIDENCE-FULLTEXT` — the work's own text. A PDF stored by `acquire_fulltext.py` (from the user's Zotero library or PDF folder, with consent; a shared repository or the service's fetch channel (phillit-service); open access, which for a work without a DOI is found by title through OpenAlex, with an OpenAlex key; or a file the user handed over) that the barrier re-extracted, matched against its acquisition record's hash, and checked against the entry's identity (its verified DOI in the first pages, else title phrase plus first-author surname). Characterize/summarize/quote from the text file `fulltext_file` names; quotations at most 40 words, run into the text, at most 150 words per work across the review; a page locator only from a `[[page N]]` marker. The Check stage's quotation gate (`check_quotes.py`) checks every quotation attributed to such a work against its text.
- `EVIDENCE-ABSTRACT` — abstract corroborated at the barrier by a live fetch that still served the same text; the enrichment ledger's hash still binds that text and decides candidacy, it is just no longer sufficient on its own. An entry without a DOI is fetched by its verified database id (from `works.json`, where the bib step's sidecar agrees), live, and only when the record found is the entry; a disagreeing or unreadable sidecar, or a key two works share, earns that entry no tier. The text must also pass the barrier's usability screen (`abstract_usability.py`): a stub, keyword list, publisher page, opening extract or word salad earns no tier, however well it corroborates. Characterize/summarize/quote from the sourced abstract text
- `EVIDENCE-CONTEXT` — barrier-written `sep_context`/`iep_context`: characterize from that description only, attributed in prose
- `EVIDENCE-WEB` — a `@misc` web source that passed the barrier's **fetch gate**: the URL was corroborated this run (a same-domain 2xx, a same-domain bot-block, or an existing archive snapshot) AND a research-time capture written by `fetch_web.py` bound to that same URL passed all five checks (URL binding, HTTP status for script captures, boilerplate signatures, title anchor plus a length floor, and containment of every `web_span` the entry lists). Citable, with characterization grounded in the `CORE ARGUMENT:` part of the entry's `note`; no direct quotation of the work. Barrier-authored `urldate` and `archiveurl` are delivered alongside. Encyclopedia and index hosts (SEP and its mirrors, IEP, NDPR, PhilPapers) are excluded: `fetch_web.py` refuses them and the barrier buckets them as `excluded_host` without probing — SEP/IEP content reaches evidence through the encyclopedia context channel instead.
  - **Scoped amendment to the note doctrine.** Everywhere else a `note` licenses no content claim at any tier. Here, and only here, the note's `CORE ARGUMENT:` part *is* the licensed basis for characterization; the note's `POSITION:` and `COMMENT:` parts license nothing. The justification is precise: the gate checks that a capture file for *this entry's* URL holds title-matching content containing the note's `web_span` values verbatim, and that the URL answers (or has a Wayback snapshot) — the existence probe is the only leg an agent cannot write; the capture itself is workspace content, so against a fabricating agent the gate is a consistency check, not proof. That the rest of the note derives from that content is an **assumption** — a good one under the divergence principle (fetching a page and summarizing it is native, constantly exercised behaviour), and one the acceptance audit measures rather than trusts. Measured (live acceptance, 2026-08-15): 1 of 4 promoted notes attributed a framing the page never states, and it reached the delivered prose — hence the researcher-side fidelity rule and the writer-side caution now in the agent prose.
- `EVIDENCE-EXISTENCE` — identity positively verified (cleaning-ledger API match + surviving identifier): existence and coverage claims only. A cleaner *abstention* (exact DOI match, contradictory year evidence) also attests existence — the ledger records `api_matched: true` plus a `cleaning_abstained` reason, and the refusal stays visible in the evidence report (`cleaning_abstained` list). Abstention never claims the year; cleaning behaviour is identical to no-match. The other abstention, an entry-scoped record at the entry's DOI that carries another work's title (`doi_names_another_title`), attests nothing: the DOI names another work, so the ledger has no verified identifier, and the barrier corroborates no abstract by that DOI.
- `EVIDENCE-NONE` — no verified evidence: not citable; stays in the `.bib` for transparency

An entry with no `EVIDENCE-*` token is treated as `EVIDENCE-NONE` (fail-closed). Canonical keyword order: `topic-tags, Importance, EVIDENCE-*`, with any `METADATA_CLEANED:` marker last. The track-record bib keeps the tier tokens; the annotated (reference-manager) bib has them stripped (`split_delivery.py`).

### INCOMPLETE Keyword Flag (Research-stage-only artifact)

`INCOMPLETE` / `no-abstract` are added by `enrich_bibliography.py` when no abstract is found. They exist only for Research-stage reporting (NOTABLE_GAPS): the evidence barrier consumes and strips them when it stamps tiers. No downstream stage may key any decision off `INCOMPLETE`.

---

## Chicago Citation Style (Author-Date)

### In-Text Citations

| Situation | Format | Example |
|-----------|--------|---------|
| Single author | (Author Year) | (Frankfurt 1971) |
| Two authors | (Author and Author Year) | (Fischer and Ravizza 1998) |
| Three+ authors | (Author et al. Year) | (Smith et al. 2020) |
| Multiple citations | (Author Year; Author Year) | (Frankfurt 1971; Dennett 1984) |
| With page numbers | (Author Year, pages) | (Fischer and Ravizza 1998, 31-45) |
| Author as subject | Author (Year) argues... | Frankfurt (1971) argues... |
| Two authors sharing a surname | (F. Author Year) — add the first initial | (G. Johnson 2024) vs. (R. Johnson 2024) |
| One author, two works in one year | (Author Year+letter) — the entry's own `year_suffix` | (Menary 2010a) vs. (Menary 2010b) |

**Different people sharing a surname — always add the first initial, whatever
the years.** This is Chicago's own rule. When the years differ the citations
render fine but the reader is left guessing: citing Onora O'Neill (1987)
alongside Martin O'Neill and Williamson (2009), a bare `(O'Neill 1987)` does
not say which O'Neill is meant — write `(O. O'Neill 1987)` (the co-authored
cite is already told apart by "and Williamson"). When the two also share a
*year*, the initial is load-bearing rather than cosmetic: references are
rendered by matching *first-author surname near a year* in the prose, so given
a bare `Johnson (2024)` the renderer cannot tell which work was cited, keeps
**both** in the reference list, and warns — meaning a work you never cited is
listed as if you had. Writing `G. Johnson (2024)` resolves it.

**Where the same first author has two works in one year, the correct form is
already the disambiguator** — so use it exactly. A two-author work is
`Muldoon and Wu (2023)` and a three-or-more-author work is `Muldoon et al.
(2023)` (the rows above); those two forms are distinct, and that distinctness
is what lets the renderer tell the works apart. What breaks it is collapsing a
two-author work to `et al.` (wrong in Chicago regardless) or dropping to a bare
`Muldoon (2023)`. Note this only helps when the author *lists* differ — two
works by the same author(s) in the same year are disambiguated instead by a
barrier-assigned `year_suffix` letter that References render and prose must
match exactly, e.g. `Menary (2010a)` / `Menary (2010b)` (see the Year Suffix
Field section above).

**The citation year of a journal article is its issue (print) year.** For an
article published online first (online 2017, in an issue 2019), `year` is the
issue year: the metadata cleaner corrects it from the entry's own CrossRef
record, whose year comes from `published-print` first. Never instruct agents
to use the online year; the cleaner overwrites it wherever the entry's own
CrossRef record licenses the change. Where the
online date matters, give it in prose ("first published online in 2017"). An
article with no issue date (online only) keeps its online year.

**A work with no bib entry gets no year.** When a cited work discusses a work
the bibliography does not hold, prose names that work's author without a year,
in the citing work's voice: "Parfit, as Gardner (2019) reports, ...". Never
"Parfit (1986)" or "(Parfit 1986, cited in Gardner 2019)": the year is
unverified, and the Check stage's lint fails every author-year citation without a
References entry.

### Bibliography Format

**Journal Article**:
```
Frankfurt, Harry G. 1971. "Freedom of the Will and the Concept of a Person." The Journal of Philosophy 68 (1): 5–20. https://doi.org/10.2307/2024717.
```

**Book**:
```
Fischer, John Martin, and Mark Ravizza. 1998. Responsibility and Control: A Theory of Moral Responsibility. Cambridge: Cambridge University Press.
```

**Book Chapter**:
```
Nelkin, Dana Kay. 2011. "Freedom and Responsibility." In The Oxford Handbook of Free Will, edited by Robert Kane, 425–453. Oxford: Oxford University Press.
```

---

## Automated Validation

Hooks validate BibTeX at write time (`validate_bib_write.py`); the pipeline's bib step validates and cleans each domain bib itself; hook wiring: docs/permissions-guide.md, Hook Configuration.

### 1. BibTeX Syntax Validation (`bib_validator.py`)
- UTF-8 encoding check
- BibTeX syntax validation
- No LaTeX commands for special characters
- No duplicate citation keys
- Required fields present per entry type
- No BibLaTeX fields

### 2. Metadata Provenance Cleaning (`metadata_cleaner.py`)

**Purpose**: Prevents LLM hallucination of bibliographic metadata by verifying entries against API output, removing venue values it cannot verify and detail values an identity-verified record contradicts.

This is a *fix*, not a block: the cleaner removes what it cannot verify, and nothing in this pipeline blocks on metadata provenance. Its report (fields removed, years corrected, and year conflicts that made it abstain) goes to the pipeline's bib step, which keeps it in the domain's `bib-<n>` record; no agent receives it.

**Cleanable fields** — every value is compared three ways against the entry's own matched API record (MATCH / CONTRADICT / NO-EVIDENCE), and each field class has its own removal rule:

- **Venue** — `journal` / `booktitle`: removed unless the record matches it or the value appears in the global index. A venue the record does not carry is removed too — the venue is the claim-bearing field.
- **Detail** — `volume`, `number` (the BibTeX field; API `issue` values verify it), `pages`, `publisher`: removed on a CONTRADICTION from an *identity-verified* record (entry-scoped, or matched on this entry's own DOI). The global index is deliberately not consulted here — an unrelated paper's matching issue number is coincidence, not corroboration.
- **`doi`**: removed on a CONTRADICTION from an entry-scoped record.

The cleaner is a backstop against metadata that contradicts the APIs, not a licence. **Field Grounding above is the actual rule** — write only what API output gave you, and omit the field otherwise.

`year` is **corrected**, not removed — and only on entry-scoped evidence: a CrossRef result identified by envelope content (`api_source` is `crossref` AND the file carries exactly one result — the filename is deliberately NOT the test) that matches this entry's own DOI, carries a version-of-record `year_basis` (recorded by `verify_paper.py`; registration/created timestamps never overwrite), and is not contradicted by another entry-scoped record. When the entry-scoped record found by the entry's DOI carries another work's title (not a subtitle variant, not the entry's `booktitle`), the cleaner abstains from the entry entirely: a work Verify kept although CrossRef's record for its DOI is another work's must not be rewritten toward that work. On a same-DOI year conflict the cleaner abstains from the entry entirely (attesting existence in the cleaning ledger — see Evidence Tiers above) unless entry-scoped records settle it: an entry-scoped record — the singleton CrossRef envelope matching this entry's own DOI, as defined above — carries correction authority, so when the year-bearing entry-scoped records agree the conflict does not force abstention (whether the agreed year actually overwrites still follows the selected record and its completeness rules); when the entry-scoped records disagree among themselves, the cleaner abstains; and when none supplies a year they settle nothing, so a conflicted pool abstains as before. For the reprint-capable entry types (`@book`, `@incollection`, `@inbook`) a further **direction bound** applies: the year may only move earlier. A reprint edition has its own DOI whose print date is the reprint's year, not the work's original publication year — the year Chicago cites — so a later year is refused, as is a bib year the direction test cannot parse (`n.d.`, `[2021]`); every refusal is counted in the cleaning report rather than passing silently. `author` and `title` are identity fields and are never touched.

**Exempt fields** (LLM-generated or enrichment-added, not cleaned — `EXEMPT_FIELDS` in the cleaner):
- `note` (annotations)
- `keywords`
- `howpublished`
- `url`
- `abstract`
- `abstract_source`

`sep_context` / `iep_context` are also never cleaned, but not via this list — they are outside `CLEANABLE_FIELDS` and are owned end-to-end by the evidence barrier (see Evidence Tiers above). `series` (populated by `verify_paper.py`'s parent-volume corroboration for chapters) is likewise outside `CLEANABLE_FIELDS` and is never cleaned.

**How it works**:
1. Scans the .bib's own directory AND `intermediate_files/json/` for API output files (S2, OpenAlex, CrossRef, arXiv, PhilPapers, CORE) — both feed ONE index, so directory shadowing cannot starve verification
2. Builds a presence-based index of all metadata values from API responses, each file ingested transactionally so one malformed file costs only its own records
3. Finds each entry's OWN API record (DOI, else normalized title+year); an entry with no affirmative match is left completely untouched
4. Applies each field class's removal rule (above), then downgrades the entry type if a required field is gone (except an `@article` that keeps a DOI matching its API record: it stays `@article` without a `journal`, and `bib_validator` accepts that one state because the `METADATA_CLEANED` marker names the removed field), and tags the entry `METADATA_CLEANED`
5. Records, per entry in the cleaning ledger (`schema_version` 3 — the floor `hooks/ledger_binding.py` owns), which detail fields no record corroborated (`unverified_fields`) and which venue fields were removed for want of evidence (`venue_stripped_no_evidence`) — owner-facing measurement, never a control: the ledger is agent-writable, so nothing downstream may gate on either key

**Value normalization**: values are normalized before comparison:
- Pages: `"163 - 188"` matches `"163--188"` (handles space/dash variations); a range and its own first page corroborate each other (`"303--352"` vs CrossRef's truncated `"303"`), so differing FIRST pages are what contradict. Forms that start with no digit (roman numerals, `e12345`) compare whole and contradict on inequality, as does a digit-run value against a digitless one. A record value with no alphanumeric character at all (a bare `-`) carries no page information and is treated as no evidence.
- Journals: LaTeX/HTML-entity/accent decoding, then case-insensitive, strips "The" prefix
- Publishers: case-insensitive, and one value being a PREFIX of the other matches (`Springer` / `Springer International Publishing` name the same imprint at different depths; `Oxford University Press` / `Oxford University PressNew York` is a concatenated location). Prefix, not substring — a bare `Press` names no publisher.
- DOIs: strips URL prefixes
- Years: exact string grammar (`2007`, `2007.0` and `0002007` are one value; `2007.9` and `n.d.` are not years)

**Circuit breaker**: if a .bib would lose fields from more than 30% of its entries and from at least 5, the cleaner writes NOTHING — a systemic index failure must not mass-strip verified data.

See `hooks/hooks.json` for hook configuration.
