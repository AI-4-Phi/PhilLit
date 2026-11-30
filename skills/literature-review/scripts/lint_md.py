#!/usr/bin/env python3
"""
Minimal markdown linter for Claude Code.
Checks markdown files against specific pymarkdownlnt rules.
"""
import re
import subprocess
import sys
from pathlib import Path

# Import the shared name fold from bib_identity (single source of truth for
# bibliography identity and name folds).
_hook_dir = Path(__file__).resolve().parent.parent.parent.parent / "hooks"
sys.path.insert(0, str(_hook_dir))
from bib_identity import ascii_variants  # noqa: E402

sys.path.pop(0)

# Alias, not a copy - pinned by tests/test_lint_md.py.
_fold_variants = ascii_variants

# Rule explanations for helpful error messages
RULE_EXPLANATIONS = {
    "MD001": "Heading levels should increment by one (don't skip from # to ###)",
    "MD003": "Heading style should be consistent (use ATX style: # Heading)",
    "MD004": "Unordered list style should be consistent (use - for bullets)",
    "MD005": "List items should have consistent indentation",
    "MD007": "Unordered list indentation should be consistent (2 spaces per level)",
    "MD018": "ATX headings need a space after the hash (# Heading, not #Heading)",
    "MD019": "ATX headings should have only one space after hash",
    "MD020": "Closed ATX headings need space inside (# Heading #)",
    "MD021": "Closed ATX headings should have only one space inside",
    "MD022": "Headings need blank lines above and below",
    "MD023": "Headings must start at the beginning of the line",
    "MD028": "Blockquotes should not have blank lines inside",
    "MD029": "Ordered list prefixes should be consistent",
    "MD031": "Fenced code blocks need blank lines above and below",
    "MD032": "Lists need blank lines above and below",
    "MD037": "Emphasis markers should not have spaces inside (*text*, not * text *)",
    "MD056": "Table rows should have consistent column count",
    "MD058": "Tables need blank lines above and below",
}

# Extensions to enable (front-matter handles YAML frontmatter in literature reviews)
ENABLED_EXTENSIONS = ["front-matter"]

# Rules enabled by default in pymarkdownlnt that we want to disable
# (not relevant for literature reviews - e.g., line length, trailing spaces)
DISABLED_RULES = [
    "MD009",  # No trailing spaces
    "MD010",  # No hard tabs
    "MD011",  # No reversed links
    "MD012",  # No multiple blanks
    "MD013",  # Line length
    "MD014",  # Commands show output
    "MD024",  # No duplicate heading
    "MD025",  # Single title/h1
    "MD026",  # No trailing punctuation in heading
    "MD027",  # Multiple spaces after blockquote
    "MD030",  # Spaces after list markers
    "MD033",  # No inline HTML
    "MD034",  # No bare URLs
    "MD035",  # Horizontal rule style
    "MD036",  # No emphasis as heading
    "MD038",  # Spaces inside code span
    "MD039",  # Spaces inside link text
    "MD040",  # Fenced code language
    "MD041",  # First line heading
    "MD042",  # No empty links
    "MD043",  # Required heading structure
    "MD044",  # Proper names capitalization
    "MD045",  # Images should have alt text
    "MD046",  # Code block style
    "MD047",  # Files should end with newline
    "MD048",  # Code fence style
]


def lint_markdown(filepath: str) -> int:
    """Lint a markdown file and output errors with explanations."""
    disabled_str = ",".join(DISABLED_RULES)
    extensions_str = ",".join(ENABLED_EXTENSIONS)

    try:
        result = subprocess.run(
            [
                sys.executable, "-m", "pymarkdown",
                "--enable-extensions", extensions_str,
                "--disable-rules", disabled_str,
                "scan", filepath
            ],
            capture_output=True,
            text=True,
        )

        # Process output to add explanations
        if result.stdout:
            lines = result.stdout.strip().split("\n")
            for line in lines:
                print(line)
                # Extract rule code from pymarkdown output format: "file:line:col: MDXXX: message"
                match = re.search(r': (MD\d{3}):', line)
                if match:
                    code = match.group(1)
                    if code in RULE_EXPLANATIONS:
                        print(f"  -> Fix: {RULE_EXPLANATIONS[code]}")

        if result.stderr:
            print(result.stderr, end="", file=sys.stderr)

        return result.returncode

    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


# --- Prose-quality heuristics -----------------------------------------------
# WARN-level advisory checks surfaced in the Check stage. They NEVER affect the exit
# code: false positives cost nothing, so the patterns stay simple and err
# toward noticing rather than silence.

# Annotation phrases that leak into citation parentheses: a
# citation parenthesis carrying any of these is an improvised process note
# that loses its margin-apparatus anchor at render.
_ANNOTATION_PHRASES = (
    "non-peer-reviewed",
    "working paper",
    "classic text",
    "cited via",
    # "primary policy source" observed verbatim in the 2026-07-17 production
    # artifact ("(Article 36 2013; a non-peer-reviewed primary policy source)")
    # — an evidence-grounded phrase, not an invention.
    "primary policy source",
)

# A parenthesis and its (non-nested) contents.
_PAREN_RE = re.compile(r"\(([^()]*)\)")

# In-prose "Section 3" / "Section 3.3" cross-reference tokens. Display-time
# renumbering makes these off-by-one; cross-reference by title instead.
_INPROSE_SECTION_RE = re.compile(r"\bSection\s+\d+(?:\.\d+)?\b")

# An H2 heading ending in a parenthesized Title-Case meta-label, e.g.
# "## Section 1: Foo (Core Analytical Section)". Requires >=2 Title-Case
# words so "(2020-2025)" and single ordinary words do not match.
_H2_META_LABEL_RE = re.compile(
    r"^\s*##\s+.*\(([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)+)\)\s*$"
)

# Workflow vocabulary that leaked into a delivered review ("The research
# request describes Gardner (2019)...; this review could not check that
# account", "on the orchestrator's reading of her notes"). Whole words,
# case-insensitive. "could not check/verify" alone is ordinary philosophy
# ("Descartes could not verify the work of the senses by the senses"), so
# only "this review could not ..." counts. The sanctioned reader-facing hedges ("its full text was
# not available for this review", "this review does not cover ...") match
# none of these.
_PROCESS_LANGUAGE_RE = re.compile(
    r"\b(?:"
    r"orchestrator"
    r"|writer[ -]notes"
    r"|tier[ -]overrides?"
    r"|research[ ]brief"
    r"|research[ ]request"
    r"|user['\u2019]s[ ]description"
    r"|synthesis[ -]outline"
    r"|could[ ]not[ ]check[ ]that[ ]account"
    r"|this[ ]review[ ]could[ ]not[ ](?:check|verify)"
    r")\b",
    re.IGNORECASE,
)
# An engine evidence tier token (case-sensitive: EVIDENCE-ABSTRACT, not
# the English word "evidence").
_EVIDENCE_TOKEN_RE = re.compile(r"\bEVIDENCE-[A-Z]+\b")

# Gendered pronouns in a paragraph that cites a work (PL-37). Writers must not
# infer an author's pronoun from a name; the paragraph is the unit because the
# pronoun usually sits in the sentence after the citation ("Danaher (2018)
# argues ... He then ..."). A hypothetical "she" next to a citation also
# fires: WARN-only, the review-assembler reads it.
_GENDERED_PRONOUN_RE = re.compile(
    r"\b(?:he|she|him|her|his|hers|himself|herself)\b", re.IGNORECASE)
# A citation's year inside parentheses: "(Danaher 2018)", "Danaher (2018a, 4)".
_CITED_YEAR_RE = re.compile(r"\([^()]*\b(?:1[5-9]|20)\d\d[a-z]?\b[^()]*\)")
_REFS_HEADING_RE = re.compile(r"^\s*#{1,6}\s+References\s*$", re.IGNORECASE)


def check_prose_quality(text: str) -> list[str]:
    """Return WARN-level advisories about prose-quality issues.

    Heuristic, WARN-only — the caller must never let these affect the exit
    code. Detects: (1) citation parentheses carrying process annotations,
    (2) in-prose "Section N(.M)" cross-references, (3) H2 headings ending in a
    parenthesized Title-Case meta-label, (4) workflow language in review
    prose (orchestrator, writer notes, research brief, EVIDENCE-* tokens,
    ...), (5) gendered pronouns in a paragraph that cites a work, before the
    References. Fenced code blocks and heading lines are exempt from the prose
    checks.
    """
    warnings: list[str] = []
    in_fence = False
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        if stripped.startswith("#"):
            m = _H2_META_LABEL_RE.match(line)
            if m:
                warnings.append(
                    f"line {lineno}: H2 heading ends in a parenthesized "
                    f"meta-label '({m.group(1)})' - section titles should be "
                    f"reader-facing (WARN)"
                )
            # Headings are exempt from the prose checks below.
            continue

        for content in _PAREN_RE.findall(line):
            low = content.lower()
            for phrase in _ANNOTATION_PHRASES:
                if phrase in low:
                    warnings.append(
                        f"line {lineno}: citation parenthesis contains the "
                        f"annotation '{phrase}' - put source qualifiers in "
                        f"prose, outside the parenthesis (WARN)"
                    )
                    break

        for m in _INPROSE_SECTION_RE.finditer(line):
            warnings.append(
                f"line {lineno}: in-prose cross-reference '{m.group(0)}' - "
                f"cross-reference sections by title, not number (display "
                f"renumbering makes numbers off-by-one) (WARN)"
            )

        matches = [m.group(0) for m in _PROCESS_LANGUAGE_RE.finditer(line)]
        matches += [m.group(0) for m in _EVIDENCE_TOKEN_RE.finditer(line)]
        for phrase in dict.fromkeys(matches):
            warnings.append(
                f"line {lineno}: workflow language in review prose: rewrite "
                f"for the reader ('{phrase}') (WARN)"
            )
    return warnings + _pronoun_warnings(text)


def _is_capitalized_midsentence(text: str, m) -> bool:
    """A capitalized match not at a sentence start is a name, not a pronoun:
    the surname He in "Padmakumar and He (2023)" or "Li, He, and Huang"."""
    if not m.group(0)[0].isupper():
        return False
    # A sentence-initial surname in an author list or citation: "He and Yang
    # (2025)", "He et al. (2024)", "He (2023)".
    if re.match(r"\s+(?:and|&)\s+[A-Z]|\s+et al\.|\s*\(\s*(?:1[5-9]|20)\d\d",
                text[m.end():]):
        return True
    before = text[:m.start()].rstrip()
    return bool(before) and before[-1] not in ".!?:\"'\u201c\u2018\u201e\u00ab\u00bb\u2039\u203a([*_-\u2014\u2013"


def _pronoun_warnings(text: str) -> list[str]:
    """Gendered pronouns in a paragraph that cites a work, before the References.

    A paragraph is a run of non-blank prose lines, so a hard-wrapped paragraph
    ("Danaher (2018) argues X.\nHe then ...") is one unit. Headings and fenced
    blocks end a paragraph and are never checked.
    """
    warnings: list[str] = []
    para: list[str] = []
    start = 0

    def flush():
        joined = " ".join(para)
        if para and _CITED_YEAR_RE.search(joined):
            pronouns = [m.group(0) for m in _GENDERED_PRONOUN_RE.finditer(joined)
                        if not _is_capitalized_midsentence(joined, m)]
            if pronouns:
                found = ", ".join(dict.fromkeys(p.lower() for p in pronouns))
                warnings.append(
                    f"line {start}: gendered pronoun in a paragraph that cites "
                    f"a work ({found}) - if it refers to a cited author and no "
                    f"text the review was given uses it for that author, use "
                    f"the surname or 'they' (WARN)"
                )
        para.clear()

    in_fence = False
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            flush()
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if stripped.startswith("#"):
            flush()
            if _REFS_HEADING_RE.match(line):
                break
            continue
        if not stripped:
            flush()
            continue
        if not para:
            start = lineno
        para.append(line)
    else:
        flush()
    return warnings


# --- Every-citation-resolves check -------------------------------------------
# ERROR-level: a cited work missing from the rendered References is the one
# defect a reader cannot detect and the pipeline used to swallow silently
# (observed: an anchor study cited seven times, absent from References).

# A citation year: 1600s-2000s (philosophy cites Kant 1785 - review 4b)
# plus an optional Chicago a/b suffix; a reprint form YEAR/YEAR resolves on
# either year.
_YEAR = r"(?:1[6-9]|20)\d{2}[a-z]?"
# A surname token: capitalized, may carry diacritics, hyphens, apostrophes.
_SURNAME = r"[A-ZÀ-Þ][\w'’À-ÿ-]+"
# Parenthetical citation: surname tokens (with "and"/"&"/commas/"et al."),
# then the year (optionally YEAR/YEAR). The trailing lookahead deliberately
# skips prose year-ranges ("Smith 2020-2025" is not a citation - pinned by
# test_surnamed_year_range_not_extracted).
_PAREN_CITE_RE = re.compile(
    r"((?:" + _SURNAME + r")(?:(?:,?\s+(?:and|&)\s+|,\s+)" + _SURNAME +
    r")*(?:\s+et al\.?)?),?\s+(" + _YEAR + r")(?:/(" + _YEAR + r"))?"
    r"(?!\s*[-–]\s*\d)"
)
# Narrative citation: Surname('s) (Year) / Surname et al. (Year).
_NARRATIVE_CITE_RE = re.compile(
    r"(" + _SURNAME + r")(?:'s|’s|')?(?:\s+et al\.?)?\s+\((" + _YEAR +
    r")(?:/(" + _YEAR + r"))?\)"
)


def _clean_tokens(tokens: list[str]) -> list[str]:
    """Strip a trailing possessive ('s / ’s / bare ') - the _SURNAME char
    class includes apostrophes (O'Neill), so "Nussbaum's" and "Chalmers'"
    are captured whole (review 4f)."""
    return [re.sub(r"[’']s?$", "", t) for t in tokens]


def extract_citations(body: str) -> list[tuple[int, str, list[str], list[str]]]:
    """(lineno, raw, surname_tokens, years) for each author-year citation in
    the body. `years` holds one year, or two for the reprint form 1930/2002.
    Fenced code blocks and heading lines are skipped. finditer catches every
    citation in a parenthesis, including comma-separated multi-cites
    "(Smith 2020, Jones 2021)" (review 4d)."""
    out = []
    in_fence = False
    for lineno, line in enumerate(body.splitlines(), start=1):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence or stripped.startswith("#"):
            continue
        for content in _PAREN_RE.findall(line):
            for m in _PAREN_CITE_RE.finditer(content):
                tokens = _clean_tokens(re.findall(_SURNAME, m.group(1)))
                years = [y for y in (m.group(2), m.group(3)) if y]
                out.append((lineno, m.group(0).strip(), tokens, years))
        for m in _NARRATIVE_CITE_RE.finditer(line):
            years = [y for y in (m.group(2), m.group(3)) if y]
            out.append((lineno, m.group(0), _clean_tokens([m.group(1)]),
                        years))
    return out


def find_refs_heading(text: str) -> tuple[int, int] | None:
    """(start, end) char offsets of the real ## References heading line -
    fence-aware, so a heading inside a code block never splits the file
    (review 6.1). The LAST real heading wins (References is a tail section).

    THE one References-boundary scanner in the pipeline. generate_bibliography
    imports this function (not a copy of it) for both sides of its own
    boundary - _strip_references_section on the read side and apply_references
    on the write side. It used to carry its own fence-BLIND regex, and a
    ```text fenced "## References" example then cut the prose at the fake
    heading: every citation after it went unmatched (cited-work drop) and
    apply_references replaced the rest of the document from that point (data
    loss). The invariant was already tested here and nowhere else, which is
    exactly how one component can hold the rule and another break it.

    An UNTERMINATED fence would otherwise hide every heading after it and make
    this return None, which is NOT the harmless outcome it looks like. The
    generator would append a SECOND References section instead of replacing
    the real one - and, worse, hand the whole document (stale reference list
    included) to the matcher, where _sighted_letters reads the rendered
    "2010b." as a genuine mention and protects that entry for ever. That is
    the exact convergence failure the References strip exists to prevent,
    reached through unbalanced markdown, and it compounds: the fence stays
    unclosed in the output, so every operator re-run appends one more section.
    So when the fence-aware pass ends INSIDE a fence having found nothing,
    rescan ignoring fences. The fallback is reached only when the strict pass
    finds no heading, so balanced input is byte-for-byte unaffected.
    """
    def _scan(fence_aware: bool) -> tuple[tuple[int, int] | None, bool]:
        offset = 0
        in_fence = False
        found = None
        for line in text.splitlines(keepends=True):
            stripped = line.lstrip()
            if fence_aware and (stripped.startswith("```")
                                or stripped.startswith("~~~")):
                in_fence = not in_fence
            elif not in_fence and re.match(r"^## References\s*$", line):
                found = (offset, offset + len(line))
            offset += len(line)
        return found, in_fence

    found, unclosed = _scan(True)
    if found is None and unclosed:
        found, _ = _scan(False)
    return found


# Historic name, kept as an alias to the shared object (never a copy).
_find_refs_heading = find_refs_heading


def _candidate_lines_for(ref_lines, folded_lines, tokens, base_years, fold_fn):
    """Reference lines this citation resolves to under fold_fn (which must
    be the SAME fold folded_lines was built with)."""
    matches = []
    for ln, line_variants in zip(ref_lines, folded_lines):
        if not any(y in ln for y in base_years):
            continue
        hit = False
        for tok in tokens:
            for tv in fold_fn(tok):
                pat = re.compile(r"\b" + re.escape(tv) + r"\b")
                if any(pat.search(lv) for lv in line_variants):
                    hit = True
                    break
            if hit:
                break
        if hit:
            matches.append(ln)
    return matches


def _fold_uncontracted(s: str) -> frozenset:
    return ascii_variants(s, contract=False)


# A rendered References line's author part and publication-year field:
# "Khoury, Andrew C. 2018a. ..." / "... 2018a/2020. ...". The FIRST such
# field is the year, so a year inside the title never counts.
_REF_YEAR_RE = re.compile(r"^(.*?)\s(\d{4})([a-z]?)(?:/\d{4}[a-z]?)?\.(?=\s|$)")


def _entry_surnames(authors: str) -> list[str]:
    """Surnames of a rendered Chicago author part: "Khoury, Andrew, Bea
    Patel, and Cara Chen" -> [Khoury, Patel, Chen]. The first author is
    inverted (surname before the first comma); each later author is "Given
    Surname", so its last word is the surname. An "ed."/"eds." segment is
    dropped."""
    parts = [p.strip() for p in re.split(r",\s*", authors.strip().rstrip("."))]
    if not parts or not parts[0]:
        return []
    out = [parts[0]]
    for p in parts[2:]:
        p = re.sub(r"^and\s+", "", p).strip()
        if not p or re.fullmatch(r"eds?\.?", p):
            continue
        out.append(p.split()[-1])
    return out


def _same_name(token: str, surname: str) -> bool:
    return bool(_fold_variants(token) & _fold_variants(surname))


def _letterless_error(lineno, raw, raw_ascii, tokens, base, ref_lines):
    """An ERROR when a letterless `base` year names an author group whose
    References entries for that year are ALL lettered, two letters or more
    (2018a, 2018b): the cite does not say which work carries the claim.

    Compared on parsed fields, not line text: the entry's surnames must be
    the cite's author group, same lead and same count ("et al." meets three
    or more), and the year is the entry's publication-year field. Misses,
    never false ERRORs: a corporate author of several words, a particle
    surname the cite spells differently ("van der Berg" vs "Berg"), two
    people sharing a surname, and an entry whose year field is not a year. A reprint cite
    (2018/2020) never reaches here: its second year may pick out the work.
    Known limit: a narrative "Khoury and Patel (2018)" yields only the token
    nearest the year, so it is checked as a solo cite of that surname and
    usually matches nothing (a miss, never a false ERROR)."""
    et_al = "et al" in raw
    letters = set()
    for ln in ref_lines:
        m = _REF_YEAR_RE.match(ln.strip())
        if not m or m.group(2) != base:
            continue
        surnames = _entry_surnames(m.group(1))
        if not surnames or not _same_name(tokens[0], surnames[0]):
            continue
        if et_al:
            if len(surnames) < 3:
                continue
        elif len(surnames) != len(tokens) or not all(
                any(_same_name(t, sn) for sn in surnames) for t in tokens):
            continue
        if not m.group(3):
            return None            # a bare-year entry of the same group exists
        letters.add(base + m.group(3))
    if len(letters) < 2:
        return None
    return (f"line {lineno}: citation '{raw_ascii}' gives {base} without its "
            f"letter, but References lists {', '.join(sorted(letters))} for it; "
            f"add the letter of the work the claim is about (ERROR)")


def check_citations(text: str) -> tuple[list[str], list[str], bool]:
    """Verify every in-text author-year citation resolves to a References
    entry. Returns (errors, warnings, checked); checked=False when the file
    has no ## References section (draft - nothing to resolve against).

    Resolution is deliberately MORE tolerant than the generator's matching
    (transliteration variants, either reprint year, suffix-tolerant) but
    word-boundary-strict on the surname: a substring test would let "he"
    resolve against "the" and blind the check for short surnames. A slash
    form (Y1/Y2) whose two years resolve to two DIFFERENT References
    entries is an ERROR instead: the citation renders against two listings
    (a reprint pair double-listed, or two distinct works), so the writer
    must cite one year and put the original date in prose. Resolution to a
    single edition (or one line carrying both years) stays tolerated.

    A citation whose year carries a Chicago letter resolves on
    the BASE year as before; if no candidate reference entry it resolves to
    carries that same letter, it is a WARN, not an ERROR - the work is
    present in References, but the letter itself doesn't match anything
    (a writer typo or a stale letter), which a reader can notice but a
    build should not fail on. A resolution that exists only through the
    contraction axis is reported as a WARN.
    """
    span = _find_refs_heading(text)
    if span is None:
        return [], [], False
    body, refs = text[:span[0]], text[span[1]:]
    ref_lines = [ln for ln in refs.splitlines() if ln.strip()]
    folded_lines = [_fold_variants(ln) for ln in ref_lines]
    unc_folded_lines = [_fold_uncontracted(ln) for ln in ref_lines]
    errors: list[str] = []
    warnings: list[str] = []
    contraction_hits: dict = {}
    for lineno, raw, tokens, years in extract_citations(body):
        base_years = [y.rstrip("abcdefghijklmnopqrstuvwxyz") for y in years]
        # cp1252-safe: the citation text is exactly where non-ASCII lives, and
        # neither the error nor the warning path may crash the linter.
        raw_ascii = raw.encode("ascii", "backslashreplace").decode("ascii")
        # Collect EVERY reference line this citation could resolve to, not the
        # first one: References routinely holds two "Menary 2010" entries, and
        # the suffix check below has to ask whether ANY of them carries the
        # requested letter.
        candidate_lines = _candidate_lines_for(
            ref_lines, folded_lines, tokens, base_years, _fold_variants)
        if not candidate_lines:
            errors.append(
                f"line {lineno}: citation '{raw_ascii}' does not resolve to "
                f"any References entry (ERROR)")
            continue
        # STRADDLE check: a slash-form citation (len(base_years) == 2) whose
        # two years each resolve, but to two DIFFERENT References lines, is a
        # double listing - the citation names one work but the bib holds
        # both members of a reprint pair (same_work_group), and no single
        # References line covers the slash form. Fires only when BOTH years
        # have a non-empty candidate set and those sets are disjoint: one
        # side empty means the bib holds a single edition (the legitimate,
        # long-tolerated use), and any shared line means one entry already
        # carries both years.
        #
        # False-positive surface, both accepted: (1) the two entries need not
        # be a reprint pair at all - "(Gutmann and Thompson 1996/2004)"
        # against a solo Gutmann 1996 and a co-authored Gutmann-and-Thompson
        # 2004 fires too, even though they are two distinct works, not one
        # double-listed reprint (the message below is worded to cover both
        # readings, not just the reprint one); (2) _candidate_lines_for
        # matches on ANY token, so a multi-surname citation can straddle via
        # a SIBLING surname at the other year (a References line with a
        # different co-author sharing one year is enough to make that side
        # non-empty) rather than the cited work itself repeating.
        if len(base_years) == 2:
            y1, y2 = base_years
            lines_y1 = _candidate_lines_for(
                ref_lines, folded_lines, tokens, [y1], _fold_variants)
            lines_y2 = _candidate_lines_for(
                ref_lines, folded_lines, tokens, [y2], _fold_variants)
            if lines_y1 and lines_y2 and not (set(lines_y1) & set(lines_y2)):
                errors.append(
                    f"line {lineno}: citation '{raw_ascii}' uses the "
                    f"reprint form but its two years resolve to two "
                    f"DIFFERENT References entries, so the citation renders "
                    f"against two listings (a reprint pair double-listed, "
                    f"or two distinct works); cite ONE year (the edition "
                    f"the claim relies on) and give the original date in "
                    f"prose (ERROR)")
        # Residual (b) is no longer silent here: a resolution that exists
        # ONLY through the ae/oe/ue contraction (bib "Mueller" vs prose
        # "Muller", or a line-side digraph word folding onto a short
        # needle) is flagged for verification. Measured firing rate:
        # 1 per 34 reviews (2026-09-01 census). ONE warning per distinct
        # citation identity, lines aggregated: the remedy ("verify same
        # person/work") is one action however often the citation repeats,
        # unlike the per-instance ERROR channel where each line needs an
        # edit.
        #
        # Two known blind spots, both accepted: a multi-token citation that
        # resolves cleanly via a sibling token still masks a contraction-only
        # bridge on another token ("(Smith and Mueller 2018)" against bib
        # "Smith, Ann, and Hans Muller. 2018." resolves via Smith, no WARN
        # for the Muller/Muller bridge); and a References section holding a
        # sibling entry that resolves the citation without contraction still
        # masks a genuinely ambiguous contraction-only entry (bib "Mueller,
        # Hans. 2018." and "Muller, Eva. 2018." both present: body
        # "Muller (2018)" resolves via the Muller line, no WARN despite the
        # two-person ambiguity). The WARN fires only when the citation's ONLY
        # resolution path is the contraction.
        #
        # For non-decomposable diacritics (o-with-stroke, ash - see
        # bib_identity.ascii_variants' docstring), the contraction axis is
        # the ONLY route from a bib surname spelled with the diacritic to
        # the plain-ASCII spelling a writer cites it with, so this WARN also
        # fires on a legitimate same-person citation (a real o-with-stroke
        # surname cited with a plain "o"), not just a masked collision -- an
        # accepted firing.
        if not _candidate_lines_for(
                ref_lines, unc_folded_lines, tokens, base_years,
                _fold_uncontracted):
            contraction_hits.setdefault(
                (tuple(tokens), tuple(sorted(set(base_years)))),
                [raw_ascii, []])[1].append(lineno)
        # It resolved on the BASE year. If the prose letters a work and no
        # candidate reference carries that letter, a reader cannot tell which
        # work is meant. WARN, never ERROR - hard-failing a run on a writer's
        # typo costs more than reporting it, and this check is also how the
        # Chicago letters are measured on a live run.
        #
        # Match the whole YEAR TOKEN, never the bare letter: "a" occurs in
        # "Menary" and in "Richard", so a `letter not in line` test can
        # essentially never fire.
        #
        # Two known limits, both accepted: the check is per-CITATION, not
        # per-(token, year) pair, so a multi-token or reprint citation can
        # have its letter satisfied by a sibling entry ("(Smith and Jones
        # 2010a)" is silenced by a separate "Jones 2010a" reference line);
        # and _YEAR's trailing [a-z]? makes a decade read as a lettered
        # year, so "(the United States 2020s)" can WARN about a suffix "s".
        # Neither occurs anywhere in the 33-review corpus, and pairing
        # tokens with years would mean restructuring extract_citations for
        # a warning-only channel.
        for original, base in zip(years, base_years):
            letter = original[len(base):]
            if not letter:
                if len(base_years) == 1:
                    err = _letterless_error(lineno, raw, raw_ascii, tokens, base, ref_lines)
                    if err:
                        errors.append(err)
                continue
            token_re = re.compile(
                rf"(?<!\d){re.escape(base)}{re.escape(letter)}\b")
            if not any(token_re.search(ln) for ln in candidate_lines):
                warnings.append(
                    f"line {lineno}: citation '{raw_ascii}' carries the suffix "
                    f"'{letter}' but no References entry it resolves to does "
                    f"(WARN)")
    for (_toks, _yrs), (raw_ascii, linenos) in contraction_hits.items():
        lines = ", ".join(str(n) for n in linenos)
        warnings.append(
            f"line{'s' if len(linenos) > 1 else ''} {lines}: citation "
            f"'{raw_ascii}' resolves only through ae/oe/ue contraction "
            f"(bib 'Mueller' vs prose 'Muller' shape) - verify it cites "
            f"the same person and work (WARN)")
    return errors, warnings, True


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("Usage: python lint_md.py <markdown_file>", file=sys.stderr)
        return 1

    filepath = args[0]
    rc = lint_markdown(filepath)

    # Prose-quality advisories: WARN-only — printed for the
    # review-assembler to see in the Check stage, never affecting the exit code.
    try:
        text = Path(filepath).read_text(encoding="utf-8")
    except OSError:
        # An unreadable file is a distinct condition from "no ## References
        # section yet" - conflating the two into the same "skipped" message
        # made a read failure look like an ordinary draft-stage skip. Skip
        # both the prose-quality and citation checks (there is no text to
        # check) and say so explicitly; the exit code still comes from
        # lint_markdown() above, unaffected by this read attempt.
        print("citation-check: file unreadable; skipped")
        return rc

    for warning in check_prose_quality(text):
        print(f"WARN prose-quality: {warning}")

    citation_errors, citation_warnings, checked = check_citations(text)
    if not checked:
        print("citation-check: no ## References section; skipped")
    for err in citation_errors:
        # citation_errors now carries two kinds (unresolved citations and
        # reprint-form straddles) - a single generic "ERROR citation:" prefix
        # (mirrors the earlier "WARN citation-suffix:" -> "WARN citation:"
        # rename below) rather than the old "ERROR unresolved-citation:"
        # label, which would misdescribe a straddle as a dropped bib entry
        # and steer a fix into the wrong file (the remedy texts in
        # `pipeline_steps` are scoped per case for exactly this reason).
        print(f"ERROR citation: {err}")
    for warn in citation_warnings:
        # citation_warnings now carries two kinds (Chicago-letter suffix
        # mismatches and contraction-only resolutions) - a single generic
        # prefix that is truthful for both, rather than the old
        # "citation-suffix" label that would mislabel a contraction WARN.
        print(f"WARN citation: {warn}")
    if citation_errors:
        rc = rc or 1

    return rc


if __name__ == "__main__":
    sys.exit(main())
