#!/usr/bin/env python3
"""BibTeX validator, run by the bib step and by the write-time hook (validate_bib_write.py).

Validates .bib files for:
1. UTF-8 encoding
2. No LaTeX diacritic escapes
3. Valid BibTeX syntax
4. No duplicate keys or duplicate fields, and no text a metadata rewrite or dedupe would drop or misattribute
5. Required fields per entry type
6. No BibLaTeX fields

Usage: python bib_validator.py <path>
Output: JSON to stdout
Exit codes: 0 = valid, 1 = validation errors, 2 = file not found/read error
"""

import json
import re
import sys
from pathlib import Path

from pybtex.database import parse_file
from pybtex.scanner import PybtexSyntaxError

# Sibling modules, imported through an explicit path insert (the same idiom
# stamp_evidence.py uses) so this file also works when a caller loads it by
# file path without putting hooks/ on sys.path itself. Both are `re`-only
# leaves on purpose: metadata_cleaner owns the marker FORMAT but imports
# bib_identity, which imports THIS module, so reading the marker grammar
# out of the cleaner here would close an import cycle; the @comment
# grammar is shared with the cleaner and dedupe the same way.
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from bib_comments import comment_defects  # noqa: E402
    from cleaning_marker import marker_removed_fields, marker_type_changed  # noqa: E402
finally:
    sys.path.pop(0)


# LaTeX diacritic escapes and their Unicode replacements
LATEX_ESCAPES = {
    r'\"a': 'ä', r'\"e': 'ë', r'\"i': 'ï', r'\"o': 'ö', r'\"u': 'ü',
    r'\"A': 'Ä', r'\"E': 'Ë', r'\"I': 'Ï', r'\"O': 'Ö', r'\"U': 'Ü',
    r"\'a": 'á', r"\'e": 'é', r"\'i": 'í', r"\'o": 'ó', r"\'u": 'ú',
    r"\'A": 'Á', r"\'E": 'É', r"\'I": 'Í', r"\'O": 'Ó', r"\'U": 'Ú',
    r'\`a': 'à', r'\`e': 'è', r'\`i': 'ì', r'\`o': 'ò', r'\`u': 'ù',
    r'\`A': 'À', r'\`E': 'È', r'\`I': 'Ì', r'\`O': 'Ò', r'\`U': 'Ù',
    r'\^a': 'â', r'\^e': 'ê', r'\^i': 'î', r'\^o': 'ô', r'\^u': 'û',
    r'\^A': 'Â', r'\^E': 'Ê', r'\^I': 'Î', r'\^O': 'Ô', r'\^U': 'Û',
    r'\~a': 'ã', r'\~n': 'ñ', r'\~o': 'õ',
    r'\~A': 'Ã', r'\~N': 'Ñ', r'\~O': 'Õ',
    r'\c{c}': 'ç', r'\c{C}': 'Ç',
    r'\ss': 'ß', r'{\ss}': 'ß',
    r'\o': 'ø', r'\O': 'Ø',
    r'\aa': 'å', r'\AA': 'Å',
    r'\ae': 'æ', r'\AE': 'Æ',
    r'\oe': 'œ', r'\OE': 'Œ',
    r'\l': 'ł', r'\L': 'Ł',
}

# Pattern to match LaTeX diacritic commands
# Matches: {\"a}, \"a, {\'e}, \'e, {\~n}, \~n, \c{c}, {\ss}, \ss, etc.
LATEX_ESCAPE_PATTERN = re.compile(
    r'\{?\\["\'`^~]([aeiouAEIOU])\}?'  # accent commands
    r'|\{?\\c\{([cC])\}\}?'  # cedilla
    r'|\{?\\ss\}?'  # eszett
    r'|\{?\\([oO]|aa|AA|ae|AE|oe|OE|[lL])\}?'  # special letters
)

# Required fields by entry type
REQUIRED_FIELDS = {
    'article': {'author', 'title', 'journal', 'year'},
    'book': {'title', 'publisher', 'year'},  # author OR editor
    'inproceedings': {'author', 'title', 'booktitle', 'year'},
    'incollection': {'author', 'title', 'booktitle', 'publisher', 'year'},
    'phdthesis': {'author', 'title', 'school', 'year'},
    'mastersthesis': {'author', 'title', 'school', 'year'},
    'techreport': {'author', 'title', 'institution', 'year'},
    'misc': {'author', 'title', 'year'},
}

# BibLaTeX fields that should be converted to BibTeX equivalents
BIBLATEX_FIELDS = {
    'journaltitle': 'journal',
    'date': 'year',
    'location': 'address',
}


def check_utf8_encoding(path):
    """Check 1: Verify file is valid UTF-8."""
    errors = []
    try:
        with open(path, 'r', encoding='utf-8', errors='strict') as f:
            f.read()
    except UnicodeDecodeError as e:
        errors.append(f"Invalid UTF-8 encoding at byte position {e.start}: {e.reason}")
    return errors


# The LaTeX diacritic escapes the validator refuses, each with the Unicode
# letter that replaces it ('?' where the table has none). One table for the
# check (`check_latex_escapes`) and the decoder (`decode_latex_escapes`), so a
# decoded text never fails the check on a mapped escape.
_ESCAPE_PATTERNS = [
    # A match after an ODD run of backslashes is no escape (`\{\"o}` is an
    # escaped brace, `\\"o` an escaped backslash); after an even run (a `\\`
    # line break) it is one. `_escaped` decides it, not a lookbehind.
    # Accent commands: {\"a}, \"a, {\'e}, \'e, etc.
    (re.compile(r'\{\\(["\'])\s*([aeiouAEIOU])\}'), lambda m: LATEX_ESCAPES.get(f'\\{m.group(1)}{m.group(2)}', '?')),
    (re.compile(r'(?<!\{)\\(["\'])\s*([aeiouAEIOU])'), lambda m: LATEX_ESCAPES.get(f'\\{m.group(1)}{m.group(2)}', '?')),
    # Grave accent: {\`a}, \`a
    (re.compile(r'\{\\`([aeiouAEIOU])\}'), lambda m: LATEX_ESCAPES.get(f'\\`{m.group(1)}', '?')),
    (re.compile(r'(?<!\{)\\`([aeiouAEIOU])'), lambda m: LATEX_ESCAPES.get(f'\\`{m.group(1)}', '?')),
    # Circumflex: {\^a}, \^a
    (re.compile(r'\{\\\^([aeiouAEIOU])\}'), lambda m: LATEX_ESCAPES.get(f'\\^{m.group(1)}', '?')),
    (re.compile(r'(?<!\{)\\\^([aeiouAEIOU])'), lambda m: LATEX_ESCAPES.get(f'\\^{m.group(1)}', '?')),
    # Tilde: {\~n}, \~n
    (re.compile(r'\{\\~([anoANO])\}'), lambda m: LATEX_ESCAPES.get(f'\\~{m.group(1)}', '?')),
    (re.compile(r'(?<!\{)\\~([anoANO])'), lambda m: LATEX_ESCAPES.get(f'\\~{m.group(1)}', '?')),
    # Cedilla: \c{c}
    (re.compile(r'\\c\{([cC])\}'), lambda m: LATEX_ESCAPES.get(f'\\c{{{m.group(1)}}}', '?')),
    # Eszett: {\ss}, \ss
    (re.compile(r'\{\\ss\}'), lambda m: 'ß'),
    # Not before a letter: `\sslash` is another command, not `ß` + `lash`.
    # A `{}` terminator goes with it (`Stra\ss{}e`); a following space stays,
    # so a source's `Gro\ss und` keeps its word break.
    (re.compile(r'(?<!\{)\\ss(?![a-zA-Z])(?:\{\})?'), lambda m: 'ß'),
    # Multi-char special letters (must come before single-char): \aa, \ae, \oe, \AA, \AE, \OE
    (re.compile(r'\{\\(aa|AA|ae|AE|oe|OE)\}'), lambda m: LATEX_ESCAPES.get(f'\\{m.group(1)}', '?')),
    (re.compile(r'(?<!\{)\\(aa|AA|ae|AE|oe|OE)(?![a-zA-Z])(?:\{\})?'), lambda m: LATEX_ESCAPES.get(f'\\{m.group(1)}', '?')),
    # Single-char special letters: \o, \O, \l, \L
    (re.compile(r'\{\\([oOlL])\}'), lambda m: LATEX_ESCAPES.get(f'\\{m.group(1)}', '?')),
    (re.compile(r'(?<!\{)\\([oOlL])(?![a-zA-Z])(?:\{\})?'), lambda m: LATEX_ESCAPES.get(f'\\{m.group(1)}', '?')),
]


def _escaped(text, pos):
    """Is the character at `pos` escaped: an odd run of backslashes before it?"""
    run = 0
    while pos - run - 1 >= 0 and text[pos - run - 1] == "\\":
        run += 1
    return run % 2 == 1


def decode_latex_escapes(text):
    """`text` with every escape the validator refuses and the table maps
    replaced by its Unicode letter (`T\\"urkiye` -> `Türkiye`), in the
    check's own pattern order. An escape the table does not map stays, and
    the check still names it. Sources (Semantic Scholar abstracts) serve
    such escapes; a field that keeps one fails the bib step's validation and
    drops a verified work (PL-89)."""
    if not text or "\\" not in text:
        return text
    for pattern, get_replacement in _ESCAPE_PATTERNS:
        def _sub(m, get_replacement=get_replacement):
            if _escaped(m.string, m.start()):
                return m.group(0)
            rep = get_replacement(m)
            return m.group(0) if rep == '?' else rep
        text = pattern.sub(_sub, text)
    return text


def check_latex_escapes(path, content):
    """Check 2: Find LaTeX diacritic escapes and suggest Unicode replacements."""
    errors = []
    lines = content.split('\n')

    # Track which entry we're in for better error messages
    current_key = None
    current_field = None

    for line_num, line in enumerate(lines, 1):
        # Track entry key
        entry_match = re.match(r'@\w+\{([^,]+),', line)
        if entry_match:
            current_key = entry_match.group(1).strip()

        # Track field name
        field_match = re.match(r'\s*(\w+)\s*=', line)
        if field_match:
            current_field = field_match.group(1)

        # Check all patterns
        for pattern, get_replacement in _ESCAPE_PATTERNS:
            for match in pattern.finditer(line):
                if _escaped(line, match.start()):
                    continue
                escape = match.group(0)
                replacement = get_replacement(match)
                location = f"{current_key}: '{current_field}'" if current_key else f"line {line_num}"
                errors.append(f"{location} contains LaTeX escape {escape} — replace with {replacement}")

    return errors


def check_duplicate_fields(content):
    """Check 4b: Find duplicate field names within entries (before pybtex parsing).

    Detects entries with repeated field names (e.g., two `note` fields),
    which is invalid BibTeX. Returns clear errors with entry keys and line numbers.

    Uses brace-depth tracking to avoid false positives from multi-line field
    values that happen to contain 'word = text' patterns.
    """
    errors = []
    lines = content.split('\n')

    current_key = None
    fields_seen = {}  # field_name -> line_number
    # brace_depth tracks nesting: 0 = between entries, 1 = inside entry
    # (at top level between fields), 2+ = inside a field value
    brace_depth = 0
    in_comment = False

    for line_num, line in enumerate(lines, 1):
        # Detect entry start
        entry_match = re.match(r'@(\w+)\{', line, re.IGNORECASE)
        if entry_match and brace_depth == 0:
            entry_type = entry_match.group(1).lower()
            if entry_type == 'comment':
                in_comment = True
                # Count braces in this line for comment blocks
                brace_depth += line.count('{') - line.count('}')
                continue
            # Extract key from the rest: @type{key, ...
            rest = line[entry_match.end():]
            key_match = re.match(r'([^,]+),', rest)
            if key_match:
                current_key = key_match.group(1).strip()
                fields_seen = {}
                # Count braces: the opening { from @type{ is already +1
                brace_depth = line.count('{') - line.count('}')
                # Check for fields on the same line after the key
                after_key = rest[key_match.end():]
                field_on_line = re.match(r'\s*(\w+)\s*=\s*', after_key)
                if field_on_line:
                    fields_seen[field_on_line.group(1).lower()] = line_num
            continue

        if in_comment:
            brace_depth += line.count('{') - line.count('}')
            if brace_depth <= 0:
                in_comment = False
                brace_depth = 0
            continue

        if current_key is None:
            continue

        # Only detect fields when at entry top level (brace_depth == 1)
        # This avoids false positives from text inside multi-line field values
        if brace_depth == 1:
            field_match = re.match(r'\s*(\w+)\s*=\s*', line)
            if field_match:
                field_name = field_match.group(1).lower()
                if field_name in fields_seen:
                    errors.append(
                        f"{current_key}: duplicate field '{field_name}' "
                        f"(first on line {fields_seen[field_name]}, duplicate on line {line_num})"
                    )
                else:
                    fields_seen[field_name] = line_num

        # Update brace depth
        brace_depth += line.count('{') - line.count('}')

        # Entry ended
        if brace_depth <= 0:
            current_key = None
            fields_seen = {}
            brace_depth = 0

    return errors


def check_comment_bodies(content):
    """Check 4c: text a metadata rewrite would drop (before pybtex parsing
    silently accepts it).

    pybtex ends a comment at the next `@`, so a braced `@word{...}` inside
    the block becomes a second entry and the rest of the block - the domain
    overview the synthesis planner reads - is dropped without an error; a
    rewrite keeps only verbatim blocks and parsed entries, so any other
    text (a `%%` divider, a stray `}`) is lost the same way; an `@` command
    off the start of its line is folded into the entry before it by dedupe
    and evidence stamping; and a column-0 entry whose header is not the
    `@type{key,` every tool reads is dropped by dedupe with only a warning.
    The researcher spec bans `@` inside comment blocks; this makes the ban,
    and its consequence, a block. Grammar and wording live in bib_comments
    (`comment_defects`), shared with the cleaner."""
    return comment_defects(content)


def check_duplicate_keys(content):
    """Check 4: Find duplicate citation keys, with both line numbers (pybtex
    rejects a repeated key too, but names neither line)."""
    errors = []
    keys = {}
    lines = content.split('\n')

    for line_num, line in enumerate(lines, 1):
        match = re.match(r'@\w+\{([^,]+),', line, re.IGNORECASE)
        if match:
            key = match.group(1).strip()
            if key.lower() == 'comment':
                continue
            if key in keys:
                errors.append(
                    f"{key}: duplicate citation key (first occurrence line {keys[key]}, duplicate line {line_num})"
                )
            else:
                keys[key] = line_num

    return errors


def check_bibtex_syntax(path):
    """Check 3: Verify BibTeX syntax is valid."""
    errors = []
    try:
        parse_file(path, bib_format='bibtex')
    except PybtexSyntaxError as e:
        errors.append(f"BibTeX syntax error: {e}")
    except Exception as e:
        errors.append(f"BibTeX parsing error: {e}")
    return errors


def check_required_fields(path):
    """Check 5: Verify required fields are present for each entry type.

    ONE EXEMPTION, mirroring `metadata_cleaner._plan_type_downgrade`'s
    @article guard: an @article missing `journal` is not reported when its
    keywords carry a METADATA_CLEANED marker NAMING journal, the marker
    records no `type:` change, and the entry still has a non-empty `doi`.
    That is exactly the state the guard leaves behind - it keeps an @article
    whose unverifiable venue was stripped but whose DOI still matches its own
    API record, because a verified DOI proves the work is identifiable and
    @article degrades cleanly to author/year/title. Without the exemption the
    two files disagree: the bib step validates after it cleans, so the file
    the cleaner deliberately left would fail validation, and the remedy would
    tell the reader to re-add a venue the cleaner removed as unverifiable.
    `validate_bib_write.py` runs this same check, so an agent cannot Write or
    Edit a cleaned bib either.

    A `type:` token means the cleaner DID demote the entry; an @article
    still carrying one was edited back to @article and not re-cleaned since
    (a re-clean drops a token whose target is no longer the entry's type),
    so the guard's state does not apply and the exemption is refused.

    This is a GUARDRAIL, not a security boundary: a researcher can forge the
    marker in its own keywords. So can it run `Bash`, which is allowed
    broadly and bypasses every hook here.

    Three accepted residuals:
      * `marker_removed_fields` reads every comma token after the marker as a
        removed name, so a plain trailing keyword literally spelled `journal`
        would excuse the field.
      * The record can go stale. Only a cleaning run rewrites the marker, so
        a `journal` re-added by the researcher and then deleted BY HAND
        leaves a marker still naming it - and the exemption still applies,
        though nothing verified this absence.
      * The DOI is checked for PRESENCE only, never re-verified against the
        API record - this validator has no metadata index to check it
        against. A DOI swapped for a different one after cleaning still
        satisfies the exemption.
    """
    errors = []
    try:
        bib_data = parse_file(path, bib_format='bibtex')
    except PybtexSyntaxError:
        # Already reported by check_bibtex_syntax, and nothing parsed to
        # check. Every OTHER exception propagates: these hooks are accuracy
        # gates and must fail CLOSED on a crash, never silently pass a file.
        return errors

    for key, entry in bib_data.entries.items():
        entry_type = entry.type.lower()
        if entry_type not in REQUIRED_FIELDS:
            continue

        required = REQUIRED_FIELDS[entry_type]
        present = set(entry.fields.keys())

        # Add persons fields (author, editor)
        if entry.persons.get('author'):
            present.add('author')
        if entry.persons.get('editor'):
            present.add('editor')

        # Special case: book requires author OR editor
        if entry_type == 'book':
            if 'author' not in present and 'editor' not in present:
                errors.append(f"{key}: missing required field 'author' or 'editor' for @book")
            missing = required - present - {'author'}  # remove author since we checked it specially
        else:
            missing = required - present

        if entry_type == 'article' and 'journal' in missing:
            keywords = entry.fields.get('keywords', '') or ''
            if ('journal' in marker_removed_fields(keywords)
                    and not marker_type_changed(keywords)
                    and (entry.fields.get('doi') or '').strip()):
                missing = missing - {'journal'}

        for field in sorted(missing):
            errors.append(f"{key}: missing required field '{field}' for @{entry_type}")

    return errors


def check_biblatex_fields(path):
    """Check 6: Flag BibLaTeX-specific fields that should use BibTeX equivalents."""
    errors = []
    try:
        bib_data = parse_file(path, bib_format='bibtex')
        for key, entry in bib_data.entries.items():
            for biblatex_field, bibtex_field in BIBLATEX_FIELDS.items():
                if biblatex_field in entry.fields:
                    errors.append(
                        f"{key}: BibLaTeX field '{biblatex_field}' found — use '{bibtex_field}' instead"
                    )
    except Exception:
        pass  # Syntax errors already caught in check_bibtex_syntax

    return errors


def validate_bib(path):
    """Run all validation checks on a BibTeX file.

    Returns: {"valid": bool, "errors": list[str]}
    """
    path = Path(path)
    errors = []

    # Check file exists
    if not path.exists():
        return {"valid": False, "errors": [f"File not found: {path}"]}

    # Check 1: UTF-8 encoding
    utf8_errors = check_utf8_encoding(path)
    errors.extend(utf8_errors)

    # If UTF-8 check failed, we can't reliably read the file for other checks
    if utf8_errors:
        return {"valid": False, "errors": errors}

    # Read file content for checks that need raw content
    content = path.read_text(encoding='utf-8')

    # Check 2: LaTeX escapes
    errors.extend(check_latex_escapes(path, content))

    # Check 4: Duplicate keys (before pybtex parsing)
    errors.extend(check_duplicate_keys(content))

    # Check 4b: Duplicate fields within entries (before pybtex parsing)
    errors.extend(check_duplicate_fields(content))

    # Check 4c: text a metadata rewrite would drop (pybtex accepts it, then skips it)
    errors.extend(check_comment_bodies(content))

    # Check 3: BibTeX syntax
    syntax_errors = check_bibtex_syntax(path)
    errors.extend(syntax_errors)

    # Only run field checks if syntax is valid
    if not syntax_errors:
        # Check 5: Required fields
        errors.extend(check_required_fields(path))

        # Check 6: BibLaTeX fields
        errors.extend(check_biblatex_fields(path))

    return {"valid": len(errors) == 0, "errors": errors}


def main():
    if len(sys.argv) != 2:
        print(json.dumps({"valid": False, "errors": ["Usage: python bib_validator.py <path>"]}))
        sys.exit(2)

    path = sys.argv[1]
    result = validate_bib(path)
    print(json.dumps(result, indent=2))

    if not result["valid"]:
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
