#!/usr/bin/env python3
"""A standalone literature search for one question (PL-61).

Two commands around one run of the literature-finder agent, in the folder
`literature-searches/<name>/` of the workspace (the current directory):

    find_literature.py init "<question>" [--name SLUG] [--key-question Q ...]
    find_literature.py finish <dir>

`init` creates the folder (it refuses an existing one and suggests a free
name), the finder's `intermediate_files/json/` and `research/captures-1/`,
and `search.json` (question, name, key questions, creation date, a new
attempt id). It fills the review's own finder brief (`pipeline_briefs.
render_brief`, no pipeline store) for domain 1, with absolute POSIX paths,
the report at `<dir>/finder-report.json`, and a standalone note in
`attempt_note`; writes it to `<dir>/finder-brief.md`; and prints `{dir,
brief, prompt}`, `prompt` being the pipeline's own dispatch prompt.

`finish` requires a valid finder report for this attempt
(`pipeline_briefs.validate_report`), a candidates file Verify can load and a
well-formed slug file (`research_bib.check_slugs`). It runs Verify
(`research_verify.verify_domain`, deadline 420 s): `partial` prints what is
pending and asks for another `finish`. On `ok` it runs Merge
(`research_merge.write_merge`) and writes, atomically:

* `literature.bib`: every work, rendered by `bib_build.entry_text` under its
  Merge key with its abstract; a `conflict` work carries `note = {Not
  confirmed by CrossRef: <detail>}`. A work that cannot be rendered is
  listed, not exported.
* `results.md`: the works grouped by evidence status (confirmed by CrossRef;
  database record only; CrossRef disagrees; web pages), each with the
  finder's reason as an unverified note, then Verify's and Merge's drops and
  the finder's source issues and gaps.

Nothing here decides identity or builds a field: Verify and Merge own that.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import re
import secrets
import sys
import time
import unicodedata
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_RESEARCH = _HERE.parent.parent / "philosophy-research" / "scripts"
_HOOKS = _HERE.parent.parent.parent / "hooks"
for _p in (str(_HERE), str(_RESEARCH), str(_HOOKS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bib_build  # noqa: E402
import pipeline_briefs  # noqa: E402
import record_lookup  # noqa: E402
import research_bib  # noqa: E402
import research_merge  # noqa: E402
import research_verify  # noqa: E402
from output import dumps  # noqa: E402
from pipeline_store import loads_json  # noqa: E402

# The one renderer of an entry (an alias, so a test can fail one render).
entry_text = bib_build.entry_text

SEARCHES_DIR = "literature-searches"
REPORT_NAME = "finder-report.json"
BRIEF_NAME = "finder-brief.md"
META_NAME = "search.json"
BIB_NAME = "literature.bib"
RESULTS_NAME = "results.md"
VERIFY_BUDGET = 420.0
DOMAIN = 1
SLUGS_REL = f"{research_verify.RESEARCH_DIR}/slugs-{DOMAIN}.json"
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

STANDALONE_NOTE = (
    "This is a standalone search for one question, not a domain of a literature "
    "review: there is no review, no annotator and no other domain, so wherever your "
    "agent definition or this brief speaks of them, they do not apply. Everything "
    "else applies unchanged: run every required stage, write the slug file, capture "
    "every web source you list, and write the report last. The user reads the works "
    "you list, each with your one-line reason, so list what bears on the question.")

SOURCE_NAMES = {"s2": "Semantic Scholar", "openalex": "OpenAlex", "core": "CORE",
                "crossref": "CrossRef", "web": "a web page"}


class FindError(Exception):
    pass


# ---------------------------------------------------------------------- init


def slugify(question: str, limit: int = 48) -> str:
    s = unicodedata.normalize("NFKD", question)
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    words = re.findall(r"[a-z0-9]+", s)
    out = ""
    for w in words:
        nxt = f"{out}-{w}" if out else w
        if len(nxt) > limit:
            break
        out = nxt
    return out or "search"


def _free_name(base: Path, name: str) -> str:
    k = 2
    while (base / f"{name}-{k}").exists():
        k += 1
    return f"{name}-{k}"


def _posix(path: Path) -> str:
    return Path(path).resolve().as_posix()


def candidates_path(d: Path) -> str:
    return _posix(d / research_verify.candidates_rel(DOMAIN))


def init(question: str, *, name: str | None = None, key_questions=(),
         workspace: Path | None = None) -> dict:
    question = " ".join((question or "").split())
    if not question:
        raise FindError("the question is empty")
    base = Path(workspace or Path.cwd()) / SEARCHES_DIR
    name = name or slugify(question)
    if not _NAME_RE.match(name) or name in (".", ".."):
        raise FindError(f"invalid name {name!r}: use letters, digits, '.', '_' and '-' "
                        "(at most 64 characters)")
    d = base / name
    if d.exists():
        raise FindError(f"{SEARCHES_DIR}/{name} already exists; choose another name, "
                        f"for example {_free_name(base, name)}")
    (d / research_verify.JSON_DIR).mkdir(parents=True)
    (d / research_verify.captures_dir_rel(DOMAIN)).mkdir(parents=True)
    attempt = f"find-{secrets.token_hex(4)}"
    questions = [" ".join(q.split()) for q in key_questions if q and q.strip()]
    fields = {
        "attempt_note": STANDALONE_NOTE + "\n",
        "domain_n": str(DOMAIN),
        "domain_name": question,
        "focus": question,
        "key_questions": "\n".join(f"- {q}" for q in questions) or "- (none given)",
        "topic": question,
        "other_domains": "None: this is a standalone search for one question.",
        "candidates_path": candidates_path(d),
        "report_path": _posix(d / REPORT_NAME),
        "attempt": attempt,
    }
    brief = pipeline_briefs.render_brief("finder", workdir=d, fields=fields)
    brief_path = d / BRIEF_NAME
    research_merge.write_atomic(brief_path, brief.encode("utf-8"))
    meta = {"version": 1, "question": question, "name": name,
            "key_questions": questions, "attempt": attempt,
            "created": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    research_merge.write_atomic(d / META_NAME, research_merge.dumps(meta))
    return {"status": "ok", "dir": _posix(d), "brief": _posix(brief_path),
            "prompt": pipeline_briefs.dispatch_prompt("finder", _posix(brief_path))}


# -------------------------------------------------------------------- finish


def _read(path: Path):
    return loads_json(path.read_text(encoding="utf-8"))


def check_finder(d: Path) -> tuple[dict, dict, list[str]]:
    """(search meta, finder report, errors) for the folder."""
    try:
        meta = _read(d / META_NAME)
    except (OSError, ValueError) as exc:
        raise FindError(f"{d.as_posix()} is not a search folder made by init "
                        f"({META_NAME}: {type(exc).__name__})") from exc
    if not isinstance(meta, dict) or not isinstance(meta.get("attempt"), str) \
            or not meta["attempt"].strip():
        raise FindError(f"{_posix(d / META_NAME)} is not the object init writes (no attempt "
                        "id): start a new search with init")
    try:
        report = _read(d / REPORT_NAME)
    except FileNotFoundError:
        return meta, {}, [f"no finder report at {_posix(d / REPORT_NAME)}: the finder did "
                          "not finish; start it again with the same brief"]
    except (OSError, ValueError) as exc:
        return meta, {}, [f"the finder report is not JSON ({exc}); start the finder again"]
    errors = pipeline_briefs.validate_report(
        "finder", report, expected_output=candidates_path(d),
        expected_attempt=meta.get("attempt"))
    errors += research_bib.check_slugs(d / SLUGS_REL)
    try:
        research_verify.load_candidates(d, DOMAIN)
    except research_verify.VerifyError as exc:
        errors.append(f"the candidates file cannot be read: {exc}")
    return meta, report, errors


def finish(d, *, lookups=record_lookup, clock=time.time,
           budget: float = VERIFY_BUDGET) -> tuple[dict, int]:
    d = Path(d).resolve()
    meta, report, errors = check_finder(d)
    if errors:
        return {"status": "error", "dir": d.as_posix(), "errors": errors}, 1
    v = research_verify.verify_domain(d, DOMAIN, until=clock() + budget, lookups=lookups,
                                      clock=clock)
    if v["status"] != "ok":
        return {"status": "partial", "dir": d.as_posix(), "pending": v["pending"],
                "unavailable": v["unavailable"],
                "message": ("some works are not verified yet"
                            + (f" ({', '.join(v['unavailable'])} could not be asked)"
                               if v["unavailable"] else " (time ran out)")
                            + ": run finish again")}, 0
    research_merge.write_merge(d, DOMAIN)
    works = _read(d / research_merge.WORKS_REL)
    verified = _read(d / research_verify.verified_rel(DOMAIN))
    bib, exported, failures = render_bib(works)
    research_merge.write_atomic(d / BIB_NAME, bib.encode("utf-8"))
    groups = group_works(works, exported)
    md = results_md(meta, report, works, verified, groups, failures)
    research_merge.write_atomic(d / RESULTS_NAME, md.encode("utf-8"))
    return {"status": "ok", "dir": d.as_posix(), "bib": _posix(d / BIB_NAME),
            "results": _posix(d / RESULTS_NAME), "exported": len(exported),
            "groups": {k: len(v) for k, v in groups.items()},
            "not_exported": [f["key"] for f in failures],
            "verify_drops": len(verified.get("drops") or []),
            "merge_drops": len(works.get("drops") or [])}, 0


# ------------------------------------------------------------- the outputs


def _note_text(detail: str) -> str:
    """Verify's detail as a note value: braces (a title's own) become
    parentheses, `& % #` are escaped as every written value is."""
    text = (detail or "no detail").replace("{", "(").replace("}", ")")
    return bib_build._written("note", f"Not confirmed by CrossRef: {text}") \
        or "Not confirmed by CrossRef"


def render_bib(works: dict) -> tuple[str, set, list[dict]]:
    chunks, exported, failures = [], set(), []
    for w in works.get("works") or []:
        fields = research_merge._render_fields(w)
        if w.get("outcome") == "conflict" and not w.get("web"):
            note = _note_text(w.get("detail") or "")
            fields["note"] = f"{fields['note']}; {note}" if fields.get("note") else note
        try:
            chunks.append(entry_text(w.get("entry_type") or "misc", w["key"], fields))
        except ValueError as exc:
            failures.append({"key": w.get("key"), "reason": str(exc)})
            continue
        exported.add(w["key"])
    return "\n".join(chunks), exported, failures


GROUPS = ("confirmed", "database_only", "conflict", "web")


def group_works(works: dict, exported: set) -> dict:
    groups = {g: [] for g in GROUPS}
    for w in works.get("works") or []:
        if w["key"] not in exported:
            continue
        if w.get("web"):
            groups["web"].append(w)
        elif w.get("outcome") == "matched":
            groups["confirmed"].append(w)
        elif w.get("outcome") == "conflict":
            groups["conflict"].append(w)
        else:
            groups["database_only"].append(w)
    return groups


def _plain(value) -> str:
    return " ".join(str(value or "").replace("{", "").replace("}", "").split())


def _source_of(w: dict, records: dict) -> str:
    sid = w.get("source_id") or {}
    src = sid.get("source")
    if not src:
        pick = (w.get("pick") or {}).get("local")
        src = (records.get(pick) or {}).get("source")
    return SOURCE_NAMES.get(src, src or "a database")


def _whys(w: dict, records: dict) -> list[str]:
    out = []
    for m in w.get("members") or []:
        for p in (records.get(m.get("local")) or {}).get("pointers") or []:
            why = p.get("why") if isinstance(p, dict) else None
            if isinstance(why, str) and why.strip() and why.strip() not in out:
                out.append(why.strip())
    return out


def _pointer_label(p) -> str:
    if not isinstance(p, dict):
        return repr(p)
    if p.get("stage") == "web":
        return str(p.get("url"))
    return f"{p.get('file')} #{p.get('record')}"


def _work_lines(w: dict, records: dict, extra: str | None = None) -> list[str]:
    f = w.get("fields") or {}
    venue = f.get("journal") or f.get("booktitle") or f.get("publisher")
    head = (f"- **{w['key']}**: {_plain(f.get('author') or f.get('editor')) or 'no author'} "
            f"({_plain(f.get('year')) or 'n.d.'}). *{_plain(f.get('title')) or 'untitled'}*."
            + (f" {_plain(venue)}." if venue else "")
            + (f" DOI: {f['doi']}." if f.get("doi") else "")
            + (f" <{f['url']}>" if f.get("url") and w.get("web") else ""))
    lines = [head]
    if extra:
        lines.append(f"  {extra}")
    src = w.get("abstract_source")
    lines.append(f"  Abstract: {'from ' + SOURCE_NAMES.get(src, src) if w.get('abstract') and src else ('included' if w.get('abstract') else 'none')}.")
    for why in _whys(w, records):
        lines.append(f"  Finder's note (unverified): {why}")
    return lines


def results_md(meta: dict, report: dict, works: dict, verified: dict, groups: dict,
               failures: list) -> str:
    records = {r.get("key"): r for r in verified.get("records") or [] if isinstance(r, dict)}
    total = sum(len(v) for v in groups.values())
    out = [f"# Literature search: {meta.get('question', '')}", ""]
    out += ["**What was checked:** PhilLit looked up every work below itself in the "
            "bibliographic databases and took its fields from those records (for a web page, "
            "from the captured page), and checked each against CrossRef where it could. "
            "**What was not checked:** what the works say and whether they bear on the "
            "question; the finder's notes on that are its own and unverified.", ""]
    searched = ", ".join(report.get("search_sources") or []) or "not reported"
    out += [f"{total} works in `{BIB_NAME}`. Searched {report.get('search_date', '')}: "
            f"{searched}.", ""]
    sections = (
        ("confirmed", "Confirmed by CrossRef",
         "CrossRef's record agrees with the database record on every axis both carry "
         "(title, first author, year; a year one apart can be an online-first and a print "
         "year, a book's later year a reissue)."),
        ("database_only", "Database record only",
         "Not confirmed by CrossRef, which had no matching record."),
        ("conflict", "CrossRef disagrees",
         f"Kept on the database's own record. In `{BIB_NAME}` each carries a note "
         "\"Not confirmed by CrossRef\". Check these before citing them."),
        ("web", "Web pages", "A captured page; its metadata comes from the page."),
    )
    for g, title, intro in sections:
        ws = groups.get(g) or []
        out += [f"## {title} ({len(ws)})", "", intro, ""]
        for w in ws:
            extra = None
            if g == "database_only":
                extra = f"Found in {_source_of(w, records)}; CrossRef had no matching record."
            elif g == "conflict":
                extra = f"CrossRef: {w.get('detail') or 'no detail'}"
            out += _work_lines(w, records, extra)
        out.append("")
    if failures:
        out += [f"## Not exported ({len(failures)})", ""]
        out += [f"- `{f['key']}`: {f['reason']}" for f in failures] + [""]
    vdrops = verified.get("drops") or []
    out += [f"## Dropped by verification ({len(vdrops)})", ""]
    out += [f"- {'; '.join(_pointer_label(p) for p in d.get('pointers') or [])}: "
            f"{d.get('outcome')}: {d.get('detail')}" for d in vdrops] or ["None."]
    out.append("")
    mdrops = works.get("drops") or []
    out += [f"## Dropped when merging ({len(mdrops)})", ""]
    out += [f"- {d.get('key')}: {d.get('reason')}" for d in mdrops] or ["None."]
    out.append("")
    out += ["## Search issues", ""]
    issues = list(report.get("source_issues") or []) + list(report.get("gaps") or [])
    out += [f"- {x}" for x in issues] or ["None reported."]
    out.append("")
    return "\n".join(out)


# ------------------------------------------------------------------------ CLI


def main(argv=None) -> None:
    from dotenv import find_dotenv, load_dotenv
    load_dotenv(find_dotenv(usecwd=True), override=True)
    p = argparse.ArgumentParser(description="A standalone literature search for one question.")
    sub = p.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("init")
    i.add_argument("question")
    i.add_argument("--name")
    i.add_argument("--key-question", action="append", default=[])
    f = sub.add_parser("finish")
    f.add_argument("dir")
    args = p.parse_args(argv)
    try:
        if args.cmd == "init":
            out, code = init(args.question, name=args.name,
                             key_questions=args.key_question), 0
        else:
            out, code = finish(args.dir)
    except (FindError, research_verify.VerifyError, research_merge.MergeError,
            research_merge.KeyCollision) as exc:
        out, code = {"status": "error", "errors": [str(exc)]}, 1
    print(dumps(out))
    sys.exit(code)


if __name__ == "__main__":
    main()
