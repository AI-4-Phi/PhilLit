"""The files the synthesis planner and each section writer read, built by
code from the domain bibs as they stand when the unit is issued.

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
  ``same_work_group`` of an included entry.

Entry and block text is copied byte for byte from the domain bib (the
chunks ``stamp_evidence.split_entries`` cuts, outer whitespace trimmed),
never re-serialised. An entry without an importance token is shown in full,
never dropped. Keys are the domain bibs' final keys: the views are read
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
IMPORTANCE = ("High", "Medium", "Low")      # research_bib.IMPORTANCE (a test pins the two)

_DOMAIN_BIB_RE = re.compile(r"^literature-domain-(\d+)\.bib$")
# A citekey in the outline is a token: no key character next to it.
_KEY_CHAR = r"[\w\-:]"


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


def _domain_bibs(workdir: Path) -> list[tuple[int, str]]:
    found = []
    for p in Path(workdir).glob("literature-domain-*.bib"):
        m = _DOMAIN_BIB_RE.match(p.name)
        if m and p.is_file():
            found.append((int(m.group(1)), p.name))
    return sorted(found)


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


def _read_bibs(workdir: Path) -> dict[int, _Bib]:
    return {n: _Bib(Path(workdir) / name) for n, name in _domain_bibs(workdir)}


def known_keys(workdir: Path) -> set[str]:
    """Every key the domain bibs hold."""
    return {key for b in _read_bibs(workdir).values() for key, _t, _f in b.entries}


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


def planner_view(workdir: Path) -> dict[str, str]:
    """``{relative path: text}``: ``outline-domain-<n>.bib`` per domain bib
    and ``low-works.md``. A ``low-works.md`` line reads ``- <key> | <first
    author> <year> | <title> | <tier or -> | Domain <n>: <position or -> |
    ... | full entry in literature-domain-<n>.bib``, one ``Domain`` part per
    domain whose bib holds the work as ``Low``, the full entry named in the
    lowest of them."""
    import research_merge  # noqa: PLC0415 - heavy; display values only

    bibs = _read_bibs(workdir)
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
        shown["title"] = shown["title"].replace("|", "/")   # `|` separates the line's parts
        who = " ".join(x for x in (shown["first_author"], shown["year"]) if x) or "-"
        parts = [key, who, shown["title"] or "-", tier_of(item["fields"]) or "-"]
        parts += [f"Domain {n}: {pos}" for n, pos in item["domains"]]
        parts.append(f"full entry in literature-domain-{item['domains'][0][0]}.bib")
        lines.append("- " + " | ".join(parts))
    head = ("# Works rated Low\n\nOne line per work: key | first author and year | title | "
            "evidence tier | each domain that keeps it, with its position there | the domain "
            "bib that holds its full entry.\n\n")
    out[LOW_WORKS_REL] = head + ("\n".join(lines) if lines else "No work is rated Low.") + "\n"
    return out


# ------------------------------------------------------------ section view


def section_works(section: dict, markdown: str, known_keys: set[str]) -> list[str]:
    """The section's ``works`` plus every known citekey that occurs as a
    token in its part of the outline (``pipeline_briefs.outline_blocks``:
    from its heading to the next ``## `` heading; the ``Writer Conventions``
    and ``Notes for Synthesis Writer`` blocks belong to no section), in that
    order, each once. The n-th section is the n-th block, when its heading is
    the section's. A key inside fenced code is not matched (accepted: the
    outline names works in prose)."""
    import pipeline_briefs  # noqa: PLC0415

    found = [k for k in section.get("works") or [] if isinstance(k, str)]
    blocks = pipeline_briefs.outline_blocks(markdown)
    n = section.get("n")
    heading = section.get("heading")
    if (isinstance(n, int) and 1 <= n <= len(blocks) and isinstance(heading, str)
            and blocks[n - 1][0] == heading.strip() and known_keys):
        alternation = "|".join(re.escape(k) for k in sorted(known_keys, key=len, reverse=True))
        pattern = re.compile(rf"(?<!{_KEY_CHAR})(?:{alternation})(?!{_KEY_CHAR})")
        for line in blocks[n - 1][1]:
            found += pattern.findall(line)
    return list(dict.fromkeys(found))


def domain_bib_names(workdir: Path) -> set[str]:
    """The names a section's ``bib_files`` may hold: the domain bibs on disk."""
    return {name for _n, name in _domain_bibs(workdir)}


def _section_domains(section: dict, domains) -> list[int]:
    """The domains of the section's ``bib_files``, each named exactly
    ``literature-domain-<n>.bib`` (``pipeline_briefs.validate_outline``
    refuses any other name before a view is built)."""
    out = []
    for name in section.get("bib_files") or []:
        m = _DOMAIN_BIB_RE.match(name) if isinstance(name, str) else None
        if m and int(m.group(1)) in domains and int(m.group(1)) not in out:
            out.append(int(m.group(1)))
    return out


def section_view(workdir: Path, section: dict, override_keys: set[str]) -> str:
    """The text of ``section-<n>.bib`` (see the module docstring), each key
    once. The section's works come from ``section_works`` over today's
    ``synthesis-outline.md``."""
    workdir = Path(workdir)
    bibs = _read_bibs(workdir)
    try:
        markdown = (workdir / OUTLINE_MD).read_text(encoding="utf-8")
    except OSError:
        markdown = ""
    known = {key for b in bibs.values() for key, _t, _f in b.entries}
    named = set(section_works(section, markdown, known)) | set(override_keys)
    own = _section_domains(section, bibs)
    order = own + [n for n in bibs if n not in own]
    blocks = [text for n in own for text in bibs[n].blocks]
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
    return _join(blocks + [text for text, _f in chosen.values()])


# ------------------------------------------------------------------ writing


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_bytes(text.encode("utf-8"))
    os.replace(tmp, path)


def write_planner_view(workdir: Path) -> list[str]:
    """Write ``planner_view`` under ``workdir``; returns the relative paths,
    the domain views first in domain order, ``low-works.md`` last."""
    views = planner_view(workdir)
    for rel, text in views.items():
        _write_text(Path(workdir) / rel, text)
    return list(views)


def write_section_view(workdir: Path, section: dict, override_keys: set[str]) -> str:
    """Write section ``section["n"]``'s view under ``workdir``; returns its
    relative path."""
    rel = section_view_rel(section["n"])
    _write_text(Path(workdir) / rel, section_view(workdir, section, override_keys))
    return rel
