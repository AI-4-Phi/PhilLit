# Known limitations

Edge cases the pipeline accepts and will not fix: each is rare, or loses a DOI, a source or some time rather than producing a wrong citation. Before you file a card for a case listed here, show that it occurred in a real run and hurt a review. The card IDs in brackets are archived cards, kept for their detail.

## Identity: Verify and Merge

- **Same surname, title and year.** The title pass compares the first author's surname, not the given names. So two different people who share a surname, a title and a year become one work ("Editor's Note", 2020, Jane Smith / Carl Smith). Measured 2026-12-05: no case in 76 title joins over six runs. (PL-97)
- **Name shapes that cost a CrossRef DOI.** The work is kept without CrossRef's DOI, with the source's fields, so the reference list prints the source's form of the name (PL-82):
  - a prefix compound surname ("Almagro" / "Almagro Holgado"). A compound the source cuts to its tail is matched when the source's own DOI is CrossRef's (`bib_build._compound_under_one_doi`), so "de Sio" prints as "Santoni de Sio";
  - a particle written as initials ("Barros da Silva Menezes" / "B. S. Menezes");
  - HTML tags in CrossRef's title;
  - an institution as CrossRef's first author;
  - title noise on the S2 side ("(epub ahead of print)", a footnote digit, a run-together "Critical Notice");
  - a leading chapter number in a PhilPapers title.
- **Works Verify drops** (PL-82):
  - an inner parenthetical in a title ("There's No (Testimonial) Justice"; the retry removes only a trailing one);
  - two different given names across sources;
  - two records of one source that carry one DOI;
  - a DOI-less preprint record that blocks the later article.
- **Surname folding** does not fold `ł` (Łukasiewicz / Lukasiewicz). Only the first author is compared, so an edited volume or a translation listed under another first name can be excluded. (PL-78)
- **Title checks.** A record fetched by the hint's DOI must carry the hint's title. A translated or bilingual title, or a subtitle with a dropped article, goes to the title search instead, which may not find it. (PL-78)
- **CrossRef by DOI.** Verify asks CrossRef by DOI only after a source record is found. So a DOI-only pointer that neither OpenAlex nor S2 knows gets no match, and arXiv is reached only through S2. (PL-78)
- **The cleaner's abstention.** When the cleaner abstains on a DOI that names another title, the DOI stays in the bib. Verify strips it on its own path. (PL-78)
- **Organisations as authors.** An unbraced two-word organisation ("Google DeepMind") reads as a person. Against a named person it vetoes a page join, so one page stays two works, each with its own evidence.

## Keys and bibliography

- **Keys of filled web works.** Merge assigns keys before Describe fills a web work's missing author or title, so such a work keeps an author-less or "untitled" key (`2021luck4347e5`). The bib entry and the citations are correct. (PL-84)
- **The reference list keeps loosely matched works.** `generate_bibliography` keeps an entry whose surname appears as a whole word, in any case, within about 60 characters of its year; it re-checks only groups of several entries. So the list can hold a work the prose never cites: 4 of 89 lines in one review (2026-12-06: "AIs lack ... (Fricker 2026)" kept Lack 2026). A list with an extra work is accepted, because a list that misses a cited work would be worse.
- **No NDPR for id-only works.** A DOI-less work that enrichment looks up only by its database id gets no NDPR review either. (PL-85)

## Pipeline checks and currency (PL-78)

- **Web spans.** The 6-40-word grammar and the containment check run only at the barrier, after the annotator can no longer be retried.
- **Finder prompt rules.** The finder's required stages are prompt-only. The run summary shows the finder's self-reported source count.
- **Outline and write records** bind their briefs and the bibs' keys and importance ratings, not the other text of the bib records they read. A bib rebuilt after Outline with the same keys and ratings is not caught as stale.
- **Broadened rounds.** A broadened round's search outputs are not hash-checked against the earlier round's pointers.

## Writers' files

- **A Low work no section names reaches no writer.** A section writer receives the works its section names, the High and Medium works of its domains, the user-named works, and the other entries of a `same_work_group` of any work it receives. A work rated Low that none of these brings in is in no writer's file, so a review can leave out a work it should discuss. The synthesis planner sees every Low work as one line and can name one. Card PL-99 ("Monitor whether cutting Low works from writers' files leaves out works a review should discuss") tracks whether this costs a review a work.

## Time

- **Abstract probes.** The barrier probes a work that several domains keep once per domain bib. This adds roughly 7% more probes. (PL-88)
- **Killed bib steps.** On a call-bound host, a killed bib step restarts its domain from scratch. "No abstract" is not cached, so a domain of many books asks every source again. (PL-78)
