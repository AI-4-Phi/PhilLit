"""Every pointer form the finder's prose prescribes resolves through Verify.

Each fixture is a search output in its script's REAL shape: records built by
the script's own formatter and wrapped by the script's own `output_success`
(written through `--output`'s file path), so a change to an output shape
that the finder's pointers rely on fails here. No network.
"""

import builtins
import datetime
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "skills" / "literature-review" / "scripts"
RESEARCH = ROOT / "skills" / "philosophy-research" / "scripts"
for _p in (str(SCRIPTS), str(RESEARCH)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import arxiv  # noqa: E402
import brave_search  # noqa: E402
import fetch_sep  # noqa: E402
import fetch_web  # noqa: E402
import output  # noqa: E402
import research_verify as rv  # noqa: E402
import s2_citations  # noqa: E402
import s2_formatters  # noqa: E402
import s2_recommend  # noqa: E402
import s2_search  # noqa: E402
import search_arxiv  # noqa: E402
import search_core  # noqa: E402
import search_openalex  # noqa: E402
import search_philpapers  # noqa: E402
from bs4 import BeautifulSoup  # noqa: E402

N = 3
JSON = "intermediate_files/json"

S2_RAW = {"paperId": "649def34f8be52c8b66281af98ae884c09aef38b", "title": "Knowledge and Testimony",
          "authors": [{"name": "Jennifer Lackey", "authorId": "1"}], "year": 2008,
          "abstract": "A.", "citationCount": 3, "externalIds": {"DOI": "10.1093/acprof:oso/1"},
          "url": "https://www.semanticscholar.org/paper/649d", "venue": "",
          "journal": None, "publicationTypes": None}
CITING = dict(S2_RAW, paperId="aaaa1111", title="A Citing Paper", externalIds={})
CITED = dict(S2_RAW, paperId="bbbb2222", title="A Cited Paper", externalIds={})


def _write(workdir, rel, fn, *args):
    """Run a script's output function as `--output rel` would."""
    path = Path(workdir) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    output.set_output_path(str(path))
    real = builtins.print
    builtins.print = lambda *a, **k: None
    try:
        with pytest.raises(SystemExit):
            fn(*args)
    finally:
        builtins.print = real
        output.set_output_path(None)
    return rel


def _hint(workdir, rel, record):
    hint, why = rv.api_hint(workdir, {"file": rel, "record": record, "stage": "academic",
                                      "why": "x"})
    assert why is None, why
    return hint


def test_s2_search_by_index_and_paper_id(tmp_path):
    rel = _write(tmp_path, f"{JSON}/s2_{N}_q1.json", s2_search.output_success, "q",
                 [s2_formatters.format_paper(S2_RAW)])
    assert _hint(tmp_path, rel, 0)["paperId"] == S2_RAW["paperId"]
    assert _hint(tmp_path, rel, S2_RAW["paperId"])["paperId"] == S2_RAW["paperId"]
    assert _hint(tmp_path, rel, "10.1093/acprof:oso/1")["doi"] == "10.1093/acprof:oso/1"


def test_openalex_by_index_and_openalex_id(tmp_path):
    work = {"id": "https://openalex.org/W2034567890", "doi": "https://doi.org/10.2307/2024717",
            "title": "Epistemic Luck", "authorships": [{"author": {"display_name": "Duncan Pritchard",
                                                                   "id": "https://openalex.org/A1"}}],
            "publication_year": 2005}
    rel = _write(tmp_path, f"{JSON}/openalex_{N}_q1.json", search_openalex.output_success, "q",
                 [search_openalex.format_work(work)])
    for record in (0, "W2034567890"):
        hint = _hint(tmp_path, rel, record)
        assert hint["openalex_id"] == "W2034567890"
        assert hint["doi"] == "10.2307/2024717"


def test_core_by_index_and_core_id(tmp_path):
    work = {"id": 98765, "title": "Virtue Reliabilism", "authors": [{"name": "John Greco"}],
            "yearPublished": 2010}
    rel = _write(tmp_path, f"{JSON}/core_{N}_q1.json", search_core.output_success, "q",
                 [search_core.format_work(work)])
    for record in (0, "98765"):
        assert _hint(tmp_path, rel, record)["core_id"] == "98765"


def test_arxiv_by_index_and_arxiv_id(tmp_path):
    res = arxiv.Result(entry_id="http://arxiv.org/abs/2301.01234v2", title="Machine Testimony",
                       authors=[arxiv.Result.Author("Ann Lee")], summary="s",
                       published=datetime.datetime(2023, 1, 3))
    rel = _write(tmp_path, f"{JSON}/arxiv_{N}_q1.json", search_arxiv.output_success, "q",
                 [search_arxiv.format_result(res)])
    for record in (0, "2301.01234"):
        assert _hint(tmp_path, rel, record)["arxiv"] == "2301.01234"


def test_philpapers_by_index_gives_a_title_hint(tmp_path):
    item = {"url": "https://philpapers.org/rec/SOSAVE", "title": "A Virtue Epistemology - PhilPapers",
            "description": "d"}
    rec = brave_search.format_result(item, brave_search.PHILPAPERS_CONFIG)
    rel = _write(tmp_path, f"{JSON}/philpapers_{N}_q1.json", search_philpapers.output_success,
                 "q", [rec])
    assert _hint(tmp_path, rel, 0)["title"] == rec["title"]


@pytest.mark.parametrize("direction,raw", [("citations", CITING), ("references", CITED)])
def test_chained_work_by_paper_id(tmp_path, direction, raw):
    paper_key = "citingPaper" if direction == "citations" else "citedPaper"
    chained = s2_formatters.format_citation({paper_key: raw, "isInfluential": True}, direction)
    result = {"paper": s2_citations.format_paper(S2_RAW), "references": [], "citations": [],
              "references_count": 0, "citations_count": 0}
    result[direction] = [chained]
    result[f"{direction}_count"] = 1
    rel = _write(tmp_path, f"{JSON}/cites_{N}_seed1.json", s2_citations.output_success,
                 S2_RAW["paperId"], result)
    assert _hint(tmp_path, rel, raw["paperId"])["paperId"] == raw["paperId"]
    # An index names the top-level result (the seed's wrapper), never a
    # chained work: which is why the prose demands the paperId.
    hint, why = rv.api_hint(tmp_path, {"file": rel, "record": 0, "stage": "chaining", "why": "x"})
    assert hint is None and why


def test_recommendation_by_index_and_paper_id(tmp_path):
    rel = _write(tmp_path, f"{JSON}/recommendations_{N}_seeds.json", s2_recommend.output_success,
                 "q", [s2_recommend.format_paper(S2_RAW)])
    for record in (0, S2_RAW["paperId"]):
        assert _hint(tmp_path, rel, record)["paperId"] == S2_RAW["paperId"]


def test_sep_bibliography_line_by_index(tmp_path):
    html = ('<div id="bibliography"><ul><li>Sosa, Ernest, 2007, <em>A Virtue Epistemology: '
            'Apt Belief and Reflective Knowledge</em>, Oxford: Oxford University Press.</li>'
            '</ul></div>')
    bib = fetch_sep.extract_bibliography(BeautifulSoup(html, "html.parser"))
    assert bib[0]["confidence"] == "high"
    result = {"url": "https://plato.stanford.edu/entries/epistemology-virtue/",
              "entry_name": "epistemology-virtue", "title": "Virtue Epistemology",
              "bibliography": bib}
    rel = _write(tmp_path, f"{JSON}/sep_{N}_entry-epistemology-virtue.json",
                 fetch_sep.output_success, "epistemology-virtue", result)
    hint = _hint(tmp_path, rel, 0)
    assert hint == {"title": "A Virtue Epistemology: Apt Belief and Reflective Knowledge",
                    "year": "2007", "author": "Sosa"}


def test_web_capture_by_file_name(tmp_path):
    url = "https://example.org/post"
    record = fetch_web.build_stdin_record(url, "The working group argues for audits. " * 5,
                                          fetched_with="mcp__fetch__fetch")
    fetch_web.write_capture(tmp_path / rv.captures_dir_rel(N), "web-q1", record)
    res = rv._web_result(tmp_path, N, {"stage": "web", "url": url, "capture": "web-q1.json",
                                      "why": "x"})
    assert res["kind"] == "web", res
    assert res["capture"] == "web-q1.json"


def test_written_envelopes_are_the_scripts_own(tmp_path):
    """Sanity: the fixtures are what --output writes, not a hand-made shape."""
    rel = _write(tmp_path, f"{JSON}/s2_{N}_q1.json", s2_search.output_success, "q",
                 [s2_formatters.format_paper(S2_RAW)])
    data = json.loads((tmp_path / rel).read_text(encoding="utf-8"))
    assert data["status"] == "success" and data["count"] == 1
