"""The files the synthesis planner and each section writer read, built by
code from the domain bibs as they stand when the unit is issued. The domain
bibs are the review's: ``literature-domain-<n>.bib`` for each domain number
the caller passes (the plan's, ``pipeline._domain_numbers``), never a file
found on disk by its name.

- ``intermediate_files/views/outline-domain-<n>.bib`` (planner): domain n's
  verbatim blocks (its ``@comment`` research notes) and every entry that is
  not rated ``Low``.
- ``intermediate_files/views/low-works.md`` (planner): one line per work
  rated ``Low``, once for a shared work, naming the domain bib that holds its
  full entry.
- ``intermediate_files/views/section-<n>.bib`` (writer of section n): the
  verbatim blocks of the section's ``bib_files``; every entry of those files
  not rated ``Low``; every entry, from any domain bib, that the section names
  (``section_works``) or a tier override names; and every other member of a
  ``same_work_group`` of an included entry. A research block's KEY_POSITIONS
  section names only the keys the view holds (``_section_positions``), so
  the writer never reads a key of a work it cannot cite.

Entry and block text is copied byte for byte from the domain bib (the
chunks ``stamp_evidence.split_entries`` cuts, outer whitespace trimmed),
never re-serialised; the one change is a section view's KEY_POSITIONS
lines. An entry without an importance token is shown in full, never
dropped. Keys are the domain bibs' final keys: the views are read
before Build merges the bibs.

The views are not attested state: no record binds them and nothing reads one
after its unit. ``pipeline.issue_units`` writes them where it writes the
unit's brief, at every issue, so a reissue after a bib change reads today's
bibs. What makes an accepted outline or section stale is the ``keys_digest``
(``pipeline_steps.generation_digests``), which covers each key's importance.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_HOOKS = _HERE.parent.parent.parent / "hooks"
for _p in (str(_HERE), str(_HOOKS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from bib_comments import is_verbatim_block  # noqa: E402
from stamp_evidence import (  # noqa: E402
    TIER_RANK,
    entry_header,
    importance_token,
    parse_entry_fields,
    split_entries,
)

VIEWS_DIR = "intermediate_files/views"
LOW_WORKS_REL = f"{VIEWS_DIR}/low-works.md"
OUTLINE_MD = "synthesis-outline.md"

# A citekey in the outline is a token: no word character next to it, and no
# `-` or `:` that joins it to one (`smith2020-virtue`); a `:` or `-` followed
# by a space or the line's end ends the key (`smith2020: the counterexample`).
_KEY_BEFORE = r"(?<!\w)(?<!\w[\-:])"
_KEY_AFTER = r"(?!\w)(?![\-:]\w)"


def outline_view_rel(n: int) -> str:
    return f"{VIEWS_DIR}/outline-domain-{n}.bib"


def section_view_rel(n: int) -> str:
    return f"{VIEWS_DIR}/section-{n}.bib"


def _tokens(fields: dict) -> list[str]:
    return [t.strip() for t in (fields.get("keywords") or "").split(",")]


def importance_of(fields: dict) -> str | None:
    """The entry's importance: ``stamp_evidence.importance_token`` of its
    ``keywords`` (the first ``High``/``Medium``/``Low`` token, the one the
    barrier's stamp keeps); None without one."""
    return importance_token(fields.get("keywords"))


def tier_of(fields: dict) -> str | None:
    """The entry's evidence tier: the last known ``EVIDENCE-*`` token of
    ``keywords``, matched as a whole token; None without one. The barrier's
    stamp leaves at most one."""
    tier = None
    for token in _tokens(fields):
        if token in TIER_RANK:
            tier = token
    return tier


# ------------------------------------------------------------------ reading


def domain_bib_name(n: int) -> str:
    return f"literature-domain-{n}.bib"


def _domain_bibs(workdir: Path, domains) -> list[tuple[int, str]]:
    """``(n, name)`` of each of the review's domains (``domains``, the plan's
    numbers) whose bib is on disk, in ascending order."""
    return [(n, domain_bib_name(n)) for n in sorted(set(domains))
            if (Path(workdir) / domain_bib_name(n)).is_file()]


class _Bib:
    """One domain bib: its verbatim blocks and its entries ``(key, text,
    fields)``, in file order; ``text`` is the chunk, outer whitespace trimmed."""

    def __init__(self, path: Path):
        text = path.read_bytes().decode("utf-8")
        self.blocks: list[str] = []
        self.entries: list[tuple[str, str, dict]] = []
        for chunk in split_entries(text):
            body = chunk.strip()
            if not body:
                continue
            if is_verbatim_block(chunk):
                self.blocks.append(body)
                continue
            head = entry_header(body)
            if head is None:
                continue
            self.entries.append((head[1], body, parse_entry_fields(body)))


def _read_bibs(workdir: Path, domains) -> dict[int, _Bib]:
    return {n: _Bib(Path(workdir) / name) for n, name in _domain_bibs(workdir, domains)}


def known_keys(workdir: Path, domains) -> set[str]:
    """Every key the review's domain bibs hold."""
    return {key for b in _read_bibs(workdir, domains).values() for key, _t, _f in b.entries}


def _join(parts: list[str]) -> str:
    return "\n\n".join(parts) + "\n" if parts else ""


def _positions(b: _Bib) -> dict[str, str]:
    """``{key: position name}`` from the domain's KEY_POSITIONS section; {}
    when its notes block cannot be read in today's grammar."""
    import research_bib  # noqa: PLC0415 - heavy; only the planner view needs it
    import research_notes  # noqa: PLC0415

    out: dict[str, str] = {}
    for chunk in b.blocks:
        if not research_notes.is_research_block(chunk):
            continue
        try:
            sections = dict(research_notes.parse_block(chunk).sections)
        except ValueError:
            continue
        for name, _summary, keys, _relation in research_bib.parse_key_positions(
                sections.get("KEY_POSITIONS", "")) or []:
            for key in keys:
                out.setdefault(key, name)
    return out


# ------------------------------------------------------------ planner view


def planner_view(workdir: Path, domains) -> dict[str, str]:
    """``{relative path: text}``: ``outline-domain-<n>.bib`` per domain bib
    and ``low-works.md``. A ``low-works.md`` line reads ``- <key> | <first
    author> <year> | <title> | <tier or -> | Domain <n>: <position or -> |
    ... | full entry in literature-domain-<n>.bib``, one ``Domain`` part per
    domain whose bib holds the work as ``Low``, the full entry named in the
    lowest of them."""
    import research_merge  # noqa: PLC0415 - heavy; display values only

    bibs = _read_bibs(workdir, domains)
    out: dict[str, str] = {}
    low: dict[str, dict] = {}
    for n, b in bibs.items():
        full = [text for _key, text, fields in b.entries if importance_of(fields) != "Low"]
        out[outline_view_rel(n)] = _join(b.blocks + full)
        positions = None
        for key, _text, fields in b.entries:
            if importance_of(fields) != "Low":
                continue
            if positions is None:
                positions = _positions(b)
            item = low.setdefault(key, {"fields": fields, "domains": []})
            item["domains"].append((n, positions.get(key, "-")))
    lines = []
    for key, item in low.items():
        shown = research_merge.display_of(item["fields"])
        # `|` separates the line's parts: none may hold one.
        shown["title"] = shown["title"].replace("|", "/")
        who = " ".join(x for x in (shown["first_author"], shown["year"]) if x).replace("|", "/")
        parts = [key, who or "-", shown["title"] or "-", tier_of(item["fields"]) or "-"]
        parts += [f"Domain {n}: {pos.replace('|', '/')}" for n, pos in item["domains"]]
        parts.append(f"full entry in literature-domain-{item['domains'][0][0]}.bib")
        lines.append("- " + " | ".join(parts))
    head = ("# Works rated Low\n\nOne line per work: key | first author and year | title | "
            "evidence tier | each domain that keeps it, with its position there | the domain "
            "bib that holds its full entry.\n\n")
    out[LOW_WORKS_REL] = head + ("\n".join(lines) if lines else "No work is rated Low.") + "\n"
    return out


# ------------------------------------------------------------ section view


def section_works(section: dict, markdown: str, known_keys: set[str]) -> list[str]:
    """The section's ``works`` that some domain bib holds (``known_keys``; a
    key none holds is dropped: ``pipeline_briefs.unknown_outline_works``
    reports it) plus every known citekey that occurs as a token in its part
    of the outline, heading line included (``pipeline_briefs.outline_blocks``:
    from its heading to the next ``## `` heading; the ``Writer Conventions``
    and ``Notes for Synthesis Writer`` blocks belong to no section), in that
    order, each once. The n-th section is the n-th block, when its heading is
    the section's. A key inside fenced code is not matched (accepted: the
    outline names works in prose)."""
    import pipeline_briefs  # noqa: PLC0415

    found = [k for k in section.get("works") or [] if isinstance(k, str) and k in known_keys]
    blocks = pipeline_briefs.outline_blocks(markdown)
    n = section.get("n")
    heading = section.get("heading")
    if (isinstance(n, int) and 1 <= n <= len(blocks) and isinstance(heading, str)
            and blocks[n - 1][0] == heading.strip() and known_keys):
        alternation = "|".join(re.escape(k) for k in sorted(known_keys, key=len, reverse=True))
        pattern = re.compile(rf"{_KEY_BEFORE}(?:{alternation}){_KEY_AFTER}")
        for line in [blocks[n - 1][0], *blocks[n - 1][1]]:
            found += pattern.findall(line)
    return list(dict.fromkeys(found))


def same_work_partners(path: Path) -> dict[str, set[str]]:
    """``{key: the keys of its same_work_group, itself included}`` for each
    entry of the bib at ``path`` that has the field; {} when the file
    cannot be read."""
    try:
        b = _Bib(Path(path))
    except (OSError, UnicodeDecodeError):
        return {}
    out: dict[str, set[str]] = {}
    for key, _text, fields in b.entries:
        group = {m.strip() for m in (fields.get("same_work_group") or "").split(",") if m.strip()}
        if group:
            out.setdefault(key, set()).update(group | {key})
    return out


def domain_bib_names(workdir: Path, domains) -> set[str]:
    """The names a section's ``bib_files`` may hold: the review's domain bibs
    on disk."""
    return {name for _n, name in _domain_bibs(workdir, domains)}


def domain_bib_names_with_works(workdir: Path, domains) -> set[str]:
    """The domain bibs on disk that hold at least one entry: the ones every
    outline must give some section (``pipeline_briefs.validate_outline``)."""
    return {domain_bib_name(n) for n, b in _read_bibs(workdir, domains).items() if b.entries}


def _section_domains(section: dict, domains) -> list[int]:
    """The domains of the section's ``bib_files``, each named exactly
    ``literature-domain-<n>.bib`` for one of ``domains``
    (``pipeline_briefs.validate_outline`` refuses any other name before a
    view is built)."""
    names = {domain_bib_name(n): n for n in domains}
    out = []
    for name in section.get("bib_files") or []:
        n = names.get(name) if isinstance(name, str) else None
        if n is not None and n not in out:
            out.append(n)
    return out


def _section_positions(text: str, held: set[str]) -> str | None:
    """A KEY_POSITIONS section as a section view shows it, or None when it is
    not in ``research_bib.key_positions_text``'s grammar (the caller then
    copies the block unchanged). Each position keeps its line (its count is
    the domain's); its ``Works:`` line lists only the keys in ``held``, then
    `` (+<n> not in this file)`` for the others (``none`` when it holds
    none); a ``Relation:`` line that names a key outside ``held`` is left
    out."""
    import research_bib  # noqa: PLC0415 - heavy; only a section view needs it

    groups = research_bib.parse_key_positions(text)
    if groups is None or research_bib.key_positions_text(groups) != text:
        return None
    lines: list[str] = []
    for name, summary, keys, relation in groups:
        lines.append(research_bib.key_positions_text([(name, summary, keys, None)])
                     .split("\n")[0])
        shown = [k for k in keys if k in held]
        left = len(keys) - len(shown)
        works = ", ".join(shown) or "none"
        lines.append("  Works: " + works + (f" (+{left} not in this file)" if left else ""))
        if relation is not None and all(k in held for k in research_bib.tokens(relation)):
            lines.append(f"  Relation: {relation}")
    return "\n".join(lines)


def _section_block(chunk: str, held: set[str]) -> str:
    """A verbatim block as a section view shows it: a research block's
    KEY_POSITIONS section through ``_section_positions``; any other block,
    or one whose section cannot be located once, unchanged."""
    import research_notes  # noqa: PLC0415

    if not research_notes.is_research_block(chunk):
        return chunk
    try:
        sections = dict(research_notes.parse_block(chunk).sections)
    except ValueError:
        return chunk
    text = sections.get("KEY_POSITIONS")
    if not text:
        return chunk
    shown = _section_positions(text, held)
    old = f"KEY_POSITIONS:\n{text}\n"
    if shown is None or chunk.count(old) != 1:
        return chunk
    return chunk.replace(old, f"KEY_POSITIONS:\n{shown}\n")


def section_view(workdir: Path, domains, section: dict, override_keys: set[str]) -> str:
    """The text of ``section-<n>.bib`` (see the module docstring), each key
    once. The section's works come from ``section_works`` over today's
    ``synthesis-outline.md``."""
    workdir = Path(workdir)
    bibs = _read_bibs(workdir, domains)
    try:
        markdown = (workdir / OUTLINE_MD).read_text(encoding="utf-8")
    except OSError:
        markdown = ""
    known = {key for b in bibs.values() for key, _t, _f in b.entries}
    named = set(section_works(section, markdown, known)) | set(override_keys)
    own = _section_domains(section, bibs)
    order = own + [n for n in bibs if n not in own]
    chosen: dict[str, tuple[str, dict]] = {}
    for n in own:
        for key, text, fields in bibs[n].entries:
            if importance_of(fields) != "Low":
                chosen.setdefault(key, (text, fields))
    first: dict[str, tuple[str, dict]] = {}
    for n in order:
        for key, text, fields in bibs[n].entries:
            first.setdefault(key, (text, fields))
    for key in first:
        if key in named:
            chosen.setdefault(key, first[key])
    # A same_work_group member of an included entry joins it, to a fixed point.
    grown = True
    while grown:
        grown = False
        for key, (_text, fields) in list(chosen.items()):
            for member in (fields.get("same_work_group") or "").split(","):
                member = member.strip()
                if member and member not in chosen and member in first:
                    chosen[member] = first[member]
                    grown = True
    blocks = [_section_block(text, set(chosen)) for n in own for text in bibs[n].blocks]
    return _join(blocks + [text for text, _f in chosen.values()])


# ------------------------------------------------------------------ writing


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_bytes(text.encode("utf-8"))
    os.replace(tmp, path)


def write_planner_view(workdir: Path, domains) -> list[str]:
    """Write ``planner_view`` under ``workdir``; returns the relative paths,
    the domain views first in domain order, ``low-works.md`` last."""
    views = planner_view(workdir, domains)
    for rel, text in views.items():
        _write_text(Path(workdir) / rel, text)
    return list(views)


def write_section_view(workdir: Path, domains, section: dict, override_keys: set[str]) -> str:
    """Write section ``section["n"]``'s view under ``workdir``; returns its
    relative path."""
    rel = section_view_rel(section["n"])
    _write_text(Path(workdir) / rel, section_view(workdir, domains, section, override_keys))
    return rel
