---
id: PL-82
title: 'Identity check: remaining shapes that lose a correct DOI or drop a work'
status: Done
assignee: []
created_date: '2026-12-04T02:20:17Z'
updated_date: '2026-12-05T12:12:22Z'
labels: []
dependencies: []
type: bug
project: Accuracy
ordinal: 1100
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
**Why:** After PL-80 (compound surnames) and the same-DOI fix, the pl80 test run (2026-12-03, ~/phillit-runs/pl80-test) still kept 7 works without CrossRef's DOI and dropped 6 works. No wrong citation results; each loses a DOI or a work.

Kept without CrossRef's DOI (`identity_outcome` conflict):
- Prefix compound surname: OpenAlex "Manuel Almagro" vs CrossRef "Almagro Holgado" (Spanish paternal + maternal surname; the PL-80 rule takes suffixes only). The whole roster has this shape (Navarro Laespada, de Pinedo García).
- Particle plus initials: OpenAlex "Leonardo Barros da Silva Menezes" vs CrossRef given "Leonardo B. S.", family "Menezes".
- HTML in CrossRef's title: "... and <i>Guerrilla</i> Pluralism" (Medina 2011, 10.22439/fs.v0i12.3335); `title_key` does not strip tags.
- CrossRef's first author is an institution (Applebaum 10.47925/2015.448: {Syracuse University}; Agra 10.25138/14.1.a.2: a university department).
- By design, no change planned: Huda (title differs by subtitle and CrossRef family "Nurul Huda"); a CORE record with author "A." (a2025liminal).

Dropped by Verify:
- Internal parenthetical: PhilPapers "There's No Justice: Why Pursuit of a Virtue is Not the Solution to Epistemic Injustice" is CrossRef "There's No (Testimonial) Justice: ..." (Sherman 2016, 10.1080/02691728.2015.1031852), a key critique of the virtue remedy. The retry drops only a trailing parenthetical.
- Known residuals (PL-79): Radi, Bayruns García reply, Kahl (no database has them); Carel & Kidd (two OpenAlex records); Fricker & Bernabéu (bilingual record).
<!-- SECTION:DESCRIPTION:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Still dropped as ambiguous after PL-81 (replay of run 8aee228e74da405c and the pl80 run): Song 'Structural epistemic remedy' (S2 gives 'Seung-Yong', CrossRef/OpenAlex 'Seunghyun'); Liveriero (two S2 records, one DOI: the same-source guard binds); Fleisher & Šešelja (a DOI-less 2020 preprint record vetoes the 2022 article).

More shapes from the service's box run at 0.8.1 (review 499c641f26c944a5, 2026-12-05; the service keeps the stale dirs):
- Middle initial in a braced family-only name (a miss in the PL-80 rule, confirmed here): bib_build.same_person_same_title('Timothy R. Levine', '{Timothy R. Levine}') is False, while '{Timothy Levine}' is True. The compound path rejects a one-letter extra word as an elided particle. levine2017mysteries (10.16935/ejss.2017.33.2.001) lost its DOI.
- Title noise on the S2 side, CrossRef clean: kelp2018assertion '(epub ahead of print)' suffix; anderson2011democracy footnote digit 'Testimony1'; fricker1995critical 'Critical NoticeTelling and Trusting: ...' against CrossRef 'Critical Notice'.
- A leading chapter number in a PhilPapers title: Harris '17 What do children learn from testimony?' (OpenAlex: Harris 2002, without the number).
- Known: Radi, Bayruns García; no OpenAlex record: Hinchman, Potter, Rhee, Pozzi & Mazzarella; by design: Weiner's 'The assurance view of testimony' is credited to Schmitt in OpenAlex.

Shipped in 0.8.3: a family-only braced name that is the other's whole name with a middle initial ({Timothy R. Levine} / Timothy R. Levine). The braced name must split at spaces into the same words, and one given word must be longer than an initial. The other shapes stay open.

Johannes, 2026-12-05: not to be fixed; recorded in docs/known-limitations.md.
<!-- SECTION:NOTES:END -->
