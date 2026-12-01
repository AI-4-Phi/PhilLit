#!/usr/bin/env python3
"""Fetch a web source and write a research-time capture the barrier can gate on.

Usage:
  bash "$PHILLIT_ROOT/bin/phillit-run" skills/philosophy-research/scripts/fetch_web.py \
      --url https://example.org/post --citekey smith2024post --review-dir "$REVIEW_DIR"

  # JS-rendered or bot-blocking hosts: read the page with a verbatim fetcher
  # (the fetch / fetch-doc MCP tools), then pipe it and name the tool. A
  # capture without a verbatim --fetched-with earns no EVIDENCE-WEB.
  cat page.txt | bash "$PHILLIT_ROOT/bin/phillit-run" skills/philosophy-research/scripts/fetch_web.py \
      --stdin --fetched-with mcp__fetch__fetch \
      --url https://example.org/post --citekey smith2024post --review-dir "$REVIEW_DIR"

  # --capture-dir <dir> writes <dir>/<citekey>.json instead of the review's
  # intermediate_files/web_captures/.

Encyclopedia and index hosts (SEP + mirrors, IEP, NDPR, PhilPapers) are refused
-- they never earn EVIDENCE-WEB; the refusal message names the dedicated
channel. A fetch whose redirects land on an excluded host is refused the same
way (the capture is not written).

The capture is EVIDENCE that content was fetched, not writer input: the note is
written from the page, and the barrier reads the capture only to check that the
fetch happened and that the note's spans really occur in it.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
from email.message import Message
from datetime import datetime, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from dotenv import find_dotenv, load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
import output  # noqa: E402
from rate_limiter import user_agent  # noqa: E402

# The exclusion policy lives with the evidence design (web_evidence owns it);
# this reaches it the way web_evidence.http_get reaches rate_limiter, in the
# opposite direction. Same caveat, flagged for the service port: it couples
# this script to a sibling skill's directory layout.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent
                       / "literature-review" / "scripts"))
from web_evidence import EXCLUDED_HOST_HINTS, excluded_host  # noqa: E402

MAX_BYTES = 20 * 1024 * 1024
TIMEOUT = 15
MAX_REDIRECTS = 5
# CID-font mojibake floor: extracted "text" that is mostly unprintable is not
# text. Loose on purpose -- it only has to catch garbage, not judge quality.
MIN_PRINTABLE_RATIO = 0.7


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _declared_charset(content_type: str | None) -> str | None:
    """The charset the HTTP Content-Type header declares, or None. Stdlib
    MIME parsing, not a regex: a regex draft missed the legal quoted
    (charset="windows-1252") and spaced (charset = X) forms, silently
    dropping the header hint exactly where sniffing needs it most. A garbage
    charset name passes through --
    BeautifulSoup ignores encodings it cannot resolve."""
    if not content_type:
        return None
    msg = Message()
    msg["Content-Type"] = content_type
    return msg.get_content_charset()


def _meta_values(soup, *names: str) -> list[str]:
    """Non-empty `content` of every <meta name=...> whose name matches (case-
    insensitively) one of `names`, in document order."""
    wanted = {n.lower() for n in names}
    out = []
    for tag in soup.find_all("meta"):
        name = (tag.get("name") or "").strip().lower()
        content = (tag.get("content") or "").strip()
        if name in wanted and content:
            out.append(content)
    return out


def _meta_from_soup(soup, page_title: str) -> dict:
    """The capture's `meta`: {"title", "authors", "date"}. Per field the first
    present source wins. Title: citation_title > DC.title > the page title
    (`<title>`, else `<h1>`). Authors: every citation_author > every
    DC.creator > the `author` meta. Date: citation_publication_date >
    citation_date > DC.date. No Open Graph: it describes how a page looks when
    shared, not who wrote it."""
    def first(*names):
        vals = _meta_values(soup, *names)
        return vals[0] if vals else None
    title = first("citation_title") or first("DC.title") or page_title or None
    authors = (_meta_values(soup, "citation_author")
               or _meta_values(soup, "DC.creator")
               or _meta_values(soup, "author"))
    date = (first("citation_publication_date") or first("citation_date")
            or first("DC.date"))
    return {"title": title, "authors": authors, "date": date}


def _parse_html(html, declared_charset: str | None = None):
    if isinstance(html, bytes):
        soup = BeautifulSoup(html, "lxml", from_encoding=declared_charset)
    else:
        soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    title = ""
    if soup.title and soup.title.string:
        title = soup.title.string.strip()
    elif soup.h1:
        title = soup.h1.get_text(" ", strip=True)
    return title, soup.get_text(" ", strip=True), _meta_from_soup(soup, title)


def extract_html(html, declared_charset: str | None = None) -> tuple[str, str]:
    """(title, text). `<title>` first, then `<h1>`; scripts and styles dropped
    so their source never counts toward the barrier's length floor.

    Accepts bytes or str. Bytes are decoded by BeautifulSoup itself (meta
    charset sniffing), with the HTTP header's charset as the first hint --
    force-decoding as UTF-8 turned Windows-1252/Shift-JIS pages into
    U+FFFD-riddled "captures" that silently failed the barrier's title anchor
    and span containment for any non-ASCII span."""
    title, text, _meta = _parse_html(html, declared_charset)
    return title, text


def extract_meta(html, declared_charset: str | None = None) -> dict:
    """Page metadata of an HTML page: {"title": str|None, "authors": [str],
    "date": str|None}. See `_meta_from_soup` for the precedence."""
    return _parse_html(html, declared_charset)[2]


def extract_pdf(data: bytes) -> tuple[str, str]:
    """(title, text) from PDF bytes. Raises on an encrypted file."""
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        raise ValueError("pdf-encrypted")
    meta = reader.metadata or {}
    title = meta.get("/Title") or ""
    text = " ".join((page.extract_text() or "") for page in reader.pages)
    return str(title).strip(), text.strip()


def _printable_ratio(text: str) -> float:
    if not text:
        return 0.0
    ok = sum(1 for c in text if c.isprintable() or c.isspace())
    return ok / len(text)


def build_record_from_response(url, final_url, status, content_type, body) -> dict:
    """A capture record from fetched bytes, or an error record.

    Every failure direction here is toward NO PROMOTION and is recorded, never
    silent: an over-cap body, an encrypted PDF, a scanned PDF with no text, and
    CID-font mojibake all become error records rather than thin captures that
    might scrape past the barrier's length floor.
    """
    base = {"url": url, "final_url": final_url, "retrieved_at": _now(),
            "http_status": status, "content_type": content_type,
            "provenance": "script"}
    if len(body) > MAX_BYTES:
        return {**base, "error": f"response-too-large:{len(body)}"}
    is_pdf = ("application/pdf" in (content_type or "").lower()
              or body[:5] == b"%PDF-")
    try:
        if is_pdf:
            title, text = extract_pdf(body)
            meta = {"title": title or None, "authors": [], "date": None}
            if not text:
                return {**base, "error": "pdf-no-text"}
            if _printable_ratio(text) < MIN_PRINTABLE_RATIO:
                return {**base, "error": "pdf-unreadable-text"}
        else:
            title, text, meta = _parse_html(body, _declared_charset(content_type))
    except Exception as exc:
        return {**base, "error": f"extract-failed:{exc}"}
    return {**base, "title": title, "meta": meta, "text": text}


def build_stdin_record(url: str, text: str,
                       fetched_with: str | None = None) -> dict:
    """An agent-provided capture. `provenance: "agent"` is load-bearing: it
    skips the status check (there is no HTTP status) and it marks the design's
    residual trust assumption. `fetched_with` names the tool the text came
    from; the barrier accepts an agent capture only from a verbatim fetcher
    (web_evidence.VERBATIM_FETCHERS), since WebFetch output is a
    model-mediated rendering of the page rather than the page."""
    rec = {"url": url, "final_url": url, "retrieved_at": _now(),
           "http_status": None, "content_type": None, "title": "",
           "provenance": "agent", "text": text}
    if fetched_with:
        rec["fetched_with"] = fetched_with
    return rec


def _refusal_summary(citekey: str, host: str) -> str:
    """The excluded-host refusal, shared by the pre-check and the
    post-redirect check. Nothing is written for a refusal -- "the tool did
    not run" stays true, and the barrier buckets these entries by host,
    not by capture."""
    return output.dumps({
        "status": "error", "citekey": citekey,
        "outcome": "refused", "error": f"excluded-host:{host}",
        "hint": EXCLUDED_HOST_HINTS[host],
        "chars": 0, "title": "",
    })


def write_capture(out_dir, citekey: str, record: dict) -> str:
    """Atomic write. Returns "written" or "kept_existing".

    The never-clobber rule: a failure record must not overwrite a good capture,
    or a re-run during an outage would flip a citable entry back to
    EVIDENCE-NONE on the next barrier pass. A successful re-fetch does
    overwrite.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{citekey}.json"
    if record.get("error") and path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and not existing.get("error"):
                return "kept_existing"
        except (OSError, ValueError):
            pass
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    os.replace(str(tmp), str(path))
    return "written"


def fetch(url: str) -> dict:
    """GET the URL and build a capture record."""
    # Scheme allow-list. The barrier's extractor only yields http(s), but --url
    # takes a string verbatim and `file:///` should never reach requests.
    # Residual, accepted and stated: redirect TARGETS are unrestricted, so a
    # malicious page can still bounce this into the LAN. The URL supplier is
    # the researcher agent on the owner's own machine, so DNS-level private-IP
    # blocking is out of proportion here.
    if not str(url).lower().startswith(("http://", "https://")):
        return {"url": url, "final_url": None, "retrieved_at": _now(),
                "http_status": None, "content_type": None,
                "provenance": "script", "error": "unsupported-scheme"}
    session = requests.Session()
    session.max_redirects = MAX_REDIRECTS
    # stream=True so the cap is enforced BEFORE the bytes are in memory: a
    # non-streamed get() has already downloaded a 5 GB body by the time any
    # len() check runs, which is a memory problem rather than an error record.
    resp = session.get(url, timeout=TIMEOUT, allow_redirects=True, stream=True,
                       headers={"User-Agent": user_agent()})
    ctype = resp.headers.get("Content-Type", "")
    declared = resp.headers.get("Content-Length")
    over = {"url": url, "final_url": resp.url, "retrieved_at": _now(),
            "http_status": resp.status_code, "content_type": ctype,
            "provenance": "script"}
    if declared and str(declared).isdigit() and int(declared) > MAX_BYTES:
        resp.close()
        return {**over, "error": f"response-too-large:{declared}"}
    chunks, total = [], 0
    for chunk in resp.iter_content(chunk_size=65536):
        total += len(chunk)
        if total > MAX_BYTES:       # a lying or absent Content-Length
            resp.close()
            return {**over, "error": f"response-too-large:{total}"}
        chunks.append(chunk)
    return build_record_from_response(
        url=url, final_url=resp.url, status=resp.status_code,
        content_type=ctype, body=b"".join(chunks))


def main() -> int:
    load_dotenv(find_dotenv(usecwd=True), override=True)
    ap = argparse.ArgumentParser(
        description="Fetch a web source and write a research-time capture")
    ap.add_argument("--url", required=True, help="The source URL")
    ap.add_argument("--citekey", required=True,
                    help="BibTeX key the capture belongs to")
    ap.add_argument("--review-dir", default=".",
                    help="Review directory (default: cwd)")
    ap.add_argument("--stdin", action="store_true",
                    help="Read page text from stdin instead of fetching")
    ap.add_argument("--fetched-with", default=None,
                    help="With --stdin: the tool that produced the text "
                         "(e.g. mcp__fetch__fetch); the barrier only trusts "
                         "an agent capture from a verbatim fetcher")
    ap.add_argument("--capture-dir", default=None,
                    help="Write <dir>/<citekey>.json instead of "
                         "<review-dir>/intermediate_files/web_captures/")
    args = ap.parse_args()
    if args.fetched_with and not args.stdin:
        ap.error("--fetched-with is only valid with --stdin")

    host = excluded_host(args.url)
    if host:
        # Refused BEFORE either path: the exclusion is scope, not network
        # courtesy alone, so --stdin cannot produce a capture for an
        # excluded page.
        print(_refusal_summary(args.citekey, host))
        return 0

    if args.stdin:
        # Capped like the network path (which enforces MAX_BYTES twice): an
        # unbounded read is a self-inflicted OOM with a large enough pipe,
        # and an oversize paste becomes the same error-record taxonomy.
        body = sys.stdin.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            record = {"url": args.url, "final_url": None,
                      "retrieved_at": _now(), "http_status": None,
                      "content_type": None, "provenance": "agent",
                      "error": f"response-too-large:{len(body)}"}
        else:
            record = build_stdin_record(args.url, body, args.fetched_with)
    else:
        try:
            record = fetch(args.url)
        except Exception as exc:
            record = {"url": args.url, "final_url": None, "retrieved_at": _now(),
                      "http_status": None, "content_type": None,
                      "provenance": "script", "error": f"fetch-failed:{exc}"}

        # The redirect seam: an allowed URL can land on an excluded host.
        # A bounded handful of requests (at most MAX_REDIRECTS hops) has
        # already happened by now (accepted residual -- preventing it means
        # hand-rolling redirect handling). Refusing the WRITE is the
        # load-bearing half: excluded content never enters the evidence
        # chain, and the barrier re-checks the capture's final_url
        # independently.
        fhost = excluded_host(record.get("final_url") or "")
        if fhost:
            print(_refusal_summary(args.citekey, fhost))
            return 0

    out_dir = (Path(args.capture_dir) if args.capture_dir else
               Path(args.review_dir) / "intermediate_files" / "web_captures")
    outcome = write_capture(out_dir, args.citekey, record)
    # output.dumps, not a hand-picked ensure_ascii: this summary echoes the
    # page's own title, i.e. arbitrary web text. The helper prints real
    # characters where stdout can encode them and falls back to escapes where
    # it cannot, which is the whole point of dc606de.
    print(output.dumps({
        "status": "error" if record.get("error") else "success",
        "citekey": args.citekey,
        "outcome": outcome,
        "error": record.get("error"),
        "chars": len(record.get("text") or ""),
        "title": record.get("title") or "",
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
