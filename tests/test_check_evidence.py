"""Tests for check_evidence.py (Check: evidence check telemetry)."""

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).parent.parent / "skills" / "literature-review" / "scripts"
CHECKER = SCRIPTS_DIR / "check_evidence.py"

sys.path.insert(0, str(SCRIPTS_DIR))
import check_evidence  # noqa: E402

BIB = """@book{kuhn1962structure,
  author = {Kuhn, Thomas S.},
  title = {The Structure of Scientific Revolutions},
  year = {1962},
  keywords = {ps, High, EVIDENCE-EXISTENCE}
}

@misc{blog2024,
  author = {Blogger, Bea},
  title = {A Post},
  year = {2024},
  keywords = {EVIDENCE-NONE}
}

@article{ok2020,
  author = {Fine, Frank},
  title = {Good Paper},
  year = {2020},
  keywords = {EVIDENCE-ABSTRACT}
}

@article{ghost2019,
  author = {Ghost, Gia},
  title = {Unstamped},
  year = {2019},
  keywords = {tag}
}"""

BIB_NO_AUTHOR = BIB + """

@article{noauthor2021,
  title = {No Author Here},
  year = {2021},
  keywords = {EVIDENCE-NONE}
}"""

BIB_LI = """@article{li2020lit,
  author = {Li, Wei},
  title = {A Paper},
  year = {2020},
  keywords = {tag}
}"""


def _run(tmp_path, md_text, bib_text=BIB):
    (tmp_path / "r.md").write_text(md_text, encoding="utf-8")
    (tmp_path / "b.bib").write_text(bib_text, encoding="utf-8")
    return subprocess.run([sys.executable, str(CHECKER),
                           str(tmp_path / "r.md"), str(tmp_path / "b.bib")],
                          capture_output=True, text=True)


def test_reporting_verb_on_existence_flagged(tmp_path):
    r = _run(tmp_path, "Kuhn (1962) argues that paradigms shift.")
    assert "CHECK reporting-verb: kuhn1962structure" in r.stdout
    assert r.returncode == 0  # telemetry, not enforcement


def test_existence_coverage_claim_not_flagged(tmp_path):
    r = _run(tmp_path, "This has been studied historically (Kuhn 1962).")
    assert "reporting-verb" not in r.stdout


def test_none_cited_flagged(tmp_path):
    r = _run(tmp_path, "As noted online (Blogger 2024).")
    assert "CHECK none-cited: blog2024" in r.stdout


def test_abstract_tier_with_verb_ok(tmp_path):
    r = _run(tmp_path, "Fine (2020) argues convincingly.")
    assert "reporting-verb" not in r.stdout


def test_unstamped_cited_flagged(tmp_path):
    r = _run(tmp_path, "See Ghost (2019).")
    assert "CHECK unstamped-cited: ghost2019" in r.stdout


@pytest.mark.parametrize("verb_phrase", [
    # The four verbs whose absence caused real misses in the evidence-tier
    # A/B spot check (2026-07-28) -- regression guard for the widened list.
    "presses an anti-realist reading",
    "occupies a more qualified position",
    "developed a formal measure of informativeness",
    "identify what they call the creator's advantage",
    # Attribution verbs named as absent during the same adjudication.
    "contends that paradigms shift",
    "claims that paradigms shift",
    "maintains that paradigms shift",
    "traces the term's early modern history",
])
def test_widened_reporting_verbs_flagged(tmp_path, verb_phrase):
    r = _run(tmp_path, f"Kuhn (1962) {verb_phrase}.")
    assert "CHECK reporting-verb: kuhn1962structure" in r.stdout


def test_bare_plural_verb_form_flagged(tmp_path):
    # Multi-author citations take a plural subject; the pre-2026-07-28 list
    # carried only -s/-ed forms, so these were invisible.
    r = _run(tmp_path, "Kuhn and Smith (1962) argue that paradigms shift.")
    assert "CHECK reporting-verb: kuhn1962structure" in r.stdout


@pytest.mark.parametrize("sentence", [
    # Noun senses deliberately excluded from the verb list -- see the
    # _ATTRIBUTION_VERBS docstring. These must stay quiet.
    "The objects of inquiry were physical (Kuhn 1962).",
    "The challenges of the era were many (Kuhn 1962).",
    "This is a well-established view (Kuhn 1962).",
    "That assumption is widely held (Kuhn 1962).",
])
def test_noun_homograph_not_flagged(tmp_path, sentence):
    r = _run(tmp_path, sentence)
    assert "reporting-verb" not in r.stdout


def test_known_false_positive_documented(tmp_path):
    # verb belongs to a different clause in the same sentence -- accepted FP
    r = _run(tmp_path, "While Smith argues X, the field grew (Kuhn 1962).")
    assert "CHECK reporting-verb: kuhn1962structure" in r.stdout  # documented limitation


def test_summary_line_present(tmp_path):
    r = _run(tmp_path, "Kuhn (1962) argues that paradigms shift.")
    lines = [l for l in r.stdout.splitlines() if l.strip()]
    assert lines[-1].startswith("CHECK-SUMMARY: ")


def test_year_digit_run_across_window_boundary_not_flagged(tmp_path):
    """Regression: a digit run like "91962" must not be read as a bare 1962
    just because a pre-sliced 60-char window happens to cut off the leading
    "9". The window here is built so the OLD (buggy) implementation's slice
    boundary lands exactly at the "1" of "1962" -- one past the "9" -- making
    the sliced text look like a bare, unguarded year. The FIX must search
    the year regex over the full text first, so the leading "9" always
    disqualifies this run as a real 1962 occurrence.
    """
    prefix = "x" * 10
    digit_run = "91962"
    year_start_in_run = 1  # index of "1" within "91962" (right after the "9")
    year_pos = len(prefix) + year_start_in_run
    surname_start = year_pos + 60  # old code's window start lands on year_pos
    pad_len = surname_start - (len(prefix) + len(digit_run))
    assert pad_len >= 1
    md_text = prefix + digit_run + (" " * pad_len) + "Kuhn wrote a lot."
    r = _run(tmp_path, md_text)
    assert "kuhn1962structure" not in r.stdout


def test_no_author_entry_skipped(tmp_path):
    r = _run(tmp_path, "Some prose mentioning nobody in particular.",
             bib_text=BIB_NO_AUTHOR)
    assert r.returncode == 0
    assert "noauthor2021" not in r.stdout


def test_surname_does_not_match_inside_word(tmp_path):
    r = _run(tmp_path, "The literature (2020) on this topic is thin.",
             bib_text=BIB_LI)
    assert "li2020lit" not in r.stdout


def test_find_cites_honours_the_entry_suffix():
    md = "Menary (2010a) argues X. Menary (2010b) argues Y."
    a = check_evidence.find_cites(md, "Menary", "2010", suffix="a")
    b = check_evidence.find_cites(md, "Menary", "2010", suffix="b")
    assert len(a) == 1 and len(b) == 1 and a != b


def test_find_cites_without_suffix_is_unchanged():
    """The 3-arg call and the explicit `suffix=""` call must agree on every
    input, i.e. an empty suffix really does route to the historic arm and
    never into the year-anchored one. The old length-1 assertion pinned only
    the arity and passed with the suffix work reverted."""
    fixtures = [
        "Menary (2010) argues X.",
        "Menary (2010a) argues X. Menary (2010b) argues Y.",
        "Menary (2010a; 2010b) both argue X.",
        "In the 2010s, Menary (2010a) argues X.",
        "This is contested (Menary 2010a; Menary 2010b).",
        "Nothing about Menary here at all.",
    ]
    for md in fixtures:
        assert (check_evidence.find_cites(md, "Menary", "2010")
                == check_evidence.find_cites(md, "Menary", "2010", "")), md


# The first suffix implementation anchored the pairing
# on the SURNAME, which under-reported genuinely-cited lettered works on the
# exact prose forms the feature creates. Each test below FAILS on that
# implementation; positions are derived from the fixture, never hard-coded,
# and asserted exactly - a truthiness or length-only assertion lets the
# surname-anchored behaviour back in silently.

def test_find_cites_credits_both_letters_in_a_compact_parenthetical():
    # One surname occurrence serves two letters. Surname-anchored pairing
    # gave 'b' [] here, reporting a cited work as uncited.
    for md in ("Menary (2010a; 2010b) both argue X.",
               "Menary (2010a, 2010b) both argue X."):
        pos = md.index("Menary")
        assert check_evidence.find_cites(md, "Menary", "2010", "a") == [pos], md
        assert check_evidence.find_cites(md, "Menary", "2010", "b") == [pos], md


def test_find_cites_pairs_a_repeated_surname_with_the_following_year():
    # "Surname YEAR" prose: the year that belongs to a surname FOLLOWS it.
    # Surname-anchored pairing tied on distance and resolved backwards,
    # giving 'a' both occurrences and 'b' none.
    md = "This is contested (Menary 2010a; Menary 2010b)."
    first = md.index("Menary")
    second = md.index("Menary", first + 1)
    assert check_evidence.find_cites(md, "Menary", "2010", "a") == [first]
    assert check_evidence.find_cites(md, "Menary", "2010", "b") == [second]


def test_find_cites_ignores_a_nearby_decade_mention():
    # "2010s" is not a qualifying mention of 2010 for ANY letter. Under
    # surname-anchored pairing it still entered the nearest-mention contest,
    # won it, and suppressed the real "(2010a)" cite next to it.
    md = "In the 2010s, Menary (2010a) argues X."
    pos = md.index("Menary")
    assert check_evidence.find_cites(md, "Menary", "2010", "a") == [pos]
    assert check_evidence.find_cites(md, "Menary", "2010", "b") == []
    # ...and the decade alone must not manufacture a cite either.
    decade_only = "In the 2010s, Menary said little."
    assert check_evidence.find_cites(decade_only, "Menary", "2010", "a") == []


def test_find_cites_reads_an_uppercase_prose_letter_as_that_letter():
    """Uppercase letters: "2010B" used to fall THROUGH the
    case-sensitive `b` alternative and satisfy the lowercase-only bare-year
    lookahead instead -- so an uppercase letter was read as a BARE citation
    and credited every lettered entry for that year, the 'a' entry included.
    The 'b' row pins that an uppercase letter resolves to its own entry; the
    'a' row pins that it no longer resolves to every OTHER lettered entry.
    Both rows are carried by re.IGNORECASE alone -- the widened `[0-9A-Za-z]`
    class is redundant under that flag (measured) and is spelled out only so
    the bare-year half stops depending on it."""
    md = "Menary (2010B) argues X."
    pos = md.index("Menary")
    assert check_evidence.find_cites(md, "Menary", "2010", "b") == [pos]
    assert check_evidence.find_cites(md, "Menary", "2010", "a") == []
    # An UNLETTERED entry keeps the historic reading: the no-suffix arm is
    # untouched by this fix, and "2010B" is still a mention of 2010 there.
    assert check_evidence.find_cites(md, "Menary", "2010") == [pos]
    # The lowercase control behaves identically, which is the point: the
    # renderer lowercases what it emits, so case must not carry meaning.
    lower = "Menary (2010b) argues X."
    assert (check_evidence.find_cites(lower, "Menary", "2010", "b")
            == check_evidence.find_cites(md, "Menary", "2010", "b"))
    # An uppercase ENTRY suffix reaching find_cites directly resolves too
    # (main() lowercases before calling, but the function is public).
    assert check_evidence.find_cites(lower, "Menary", "2010", "B") == [pos]


BIB_LETTERED = """@book{menary2010cognitive,
  author = {Menary, Richard},
  title = {Cognitive Integration},
  year = {2010},
  year_suffix = {a},
  keywords = {High, EVIDENCE-NONE}
}

@book{menary2010extended,
  author = {Menary, Richard},
  title = {The Extended Mind},
  year = {2010},
  year_suffix = {b},
  keywords = {High, EVIDENCE-NONE}
}"""


def test_bare_year_citation_flags_both_lettered_entries(tmp_path):
    # A bare "Menary (2010)" is what generate_bibliography
    # deliberately treats as ambiguous-keep-all - the checker must not read
    # a bare cite as citing NEITHER lettered work (false telemetry).
    r = _run(tmp_path, "Menary (2010) is influential.", bib_text=BIB_LETTERED)
    assert "CHECK none-cited: menary2010cognitive" in r.stdout
    assert "CHECK none-cited: menary2010extended" in r.stdout


def test_lettered_citation_flags_only_its_own_entry(tmp_path):
    r = _run(tmp_path, "Menary (2010a) is influential.", bib_text=BIB_LETTERED)
    assert "CHECK none-cited: menary2010cognitive" in r.stdout
    assert "CHECK none-cited: menary2010extended" not in r.stdout


def test_uppercase_lettered_citation_flags_only_its_own_entry(tmp_path):
    # The whole-script consequence of the regex fix: before it, "2010B" read
    # as a bare cite and reported BOTH lettered works as none-cited.
    r = _run(tmp_path, "Menary (2010B) is influential.", bib_text=BIB_LETTERED)
    assert "CHECK none-cited: menary2010extended" in r.stdout
    assert "CHECK none-cited: menary2010cognitive" not in r.stdout


def test_the_web_tier_is_not_low_trust():
    """EVIDENCE-WEB licenses characterization, so it must NOT join the
    low-trust set: check_evidence's verb heuristics police what a writer may
    claim, and WEB entries are citable."""
    sys.path.insert(0, str(SCRIPTS_DIR))
    import check_evidence as ce
    import stamp_evidence as se
    assert se.TIER_WEB not in ce._LOW_TRUST_TIERS
    assert se.TIER_EXISTENCE in ce._LOW_TRUST_TIERS


# The checker's search text is enrich_bibliography's brace-stripped SEARCH
# rule, not bib_identity's prose rule. The 2026-09-04 surname census
# (docs/known-issues/surname-rule-census-2026-09-04, local-only) licensed the
# switch for THIS consumer alone: every delivered entry where the two rules
# handed find_cites different text was a corporate author or a case-protected
# letter, the prose rule's braces sat in the regex and found nothing, and the
# search rule recovered five adjudicated-correct cites with zero regressions.
# The first test's census asserts are those rows; what follows them is the
# owner's documented shapes, not census data.

def _rc(author):
    return check_evidence.rc_surname({"fields": {"author": author}})


def test_rc_surname_strips_the_braces_the_prose_rule_kept():
    # Census gains, box review 0c91f26e07dc4c04 (all three corporate) and
    # 633fe42b123343f6 (case-protected letter).
    assert _rc("{Article 36}") == "Article 36"
    assert _rc("{Human Rights Watch} and "
               "{Harvard Law School International Human Rights Clinic}") == "Human Rights Watch"
    assert _rc("{United Nations Institute for Disarmament Research}") == (
        "United Nations Institute for Disarmament Research")
    assert _rc("Zają{c}, Maciek") == "Zając"
    # Owner shapes, not census rows: a braced group with an internal comma
    # splits on the CONTENT, where the prose rule yielded the
    # brace-unbalanced `{Doe`.
    assert _rc("{Doe, Jane}") == "Doe"
    # LaTeX escape groups stay, by the owner's rule, so such a surname still
    # matches no prose -- a miss the prose rule shared, not a regression.
    assert _rc('B{\\"o}hm, David') == 'B{\\"o}hm'
    # The rule reads `author` only: an empty or MISSING field yields None and
    # main() skips the entry -- which is how editor-only entries stay
    # invisible (the BIB_NO_AUTHOR test walks that path through main()).
    assert _rc("") is None
    assert check_evidence.rc_surname({"fields": {}}) is None


def test_corporate_author_cite_is_found_end_to_end(tmp_path):
    # The census gain, replayed through main(). `CHECK none-cited` is printed
    # ONLY for an EVIDENCE-NONE entry whose cite find_cites FOUND -- main()
    # skips every entry with no positions -- so the line IS the found cite.
    # Before the switch this test failed: the regex was
    # `\b\{Human Rights Watch\}\b`, which matches no prose.
    bib = """@misc{hrw2012losing,
  author = {{Human Rights Watch} and {Harvard Law School International Human Rights Clinic}},
  title = {Losing Humanity},
  year = {2012},
  keywords = {EVIDENCE-NONE}
}"""
    r = _run(tmp_path, "Autonomous weapons are contested (Human Rights Watch 2012, non-peer-reviewed).", bib)
    assert r.returncode == 0, r.stderr
    assert "CHECK none-cited: hrw2012losing" in r.stdout
    # Negative control: the line is cite-triggered, not tier-triggered.
    r = _run(tmp_path, "Autonomous weapons are contested (Roorda 2015).", bib)
    assert "hrw2012losing" not in r.stdout


def test_comma_less_search_text_is_the_last_token_and_still_finds_the_full_name():
    # Unmeasured by the census (no delivered field has the shape) but
    # reasoned, and the reasoning is narrower than "any last token": wherever
    # the prose rule's `\bWillem van der Deijl\b` matched, `\bDeijl\b`
    # matches too, because `Deijl` STARTS WITH A WORD CHARACTER and follows a
    # space inside the long match, and the closing `\b` is the same one. So
    # the search rule finds a superset there, at the same-surname-collision
    # cost the module docstring already records -- and at a higher rate on
    # this shape, whose old search text was the full name.
    surname = _rc("Willem van der Deijl and Doe, Jane")
    assert surname == "Deijl"
    assert check_evidence.find_cites("As Willem van der Deijl (2020) argues.", surname, "2020")
    assert check_evidence.find_cites("As van der Deijl (2020) argues.", surname, "2020")
    # The condition matters: a last token opening with a NON-word character
    # gets no `\b` after the space, so the two regexes are not nested there.
    # find_cites escapes, so the search text misses rather than raises.
    odd = _rc("John (Deijl and Doe, Jane")
    assert odd == "(Deijl"
    assert check_evidence.find_cites("As John (Deijl (2020) argues.", odd, "2020") == []


def test_search_rule_never_raises_and_find_cites_escapes_whatever_it_yields():
    # "Never raises" was the prose rule's documented property; it moved owners
    # with the switch, and main() guards only falsiness, so an owner exception
    # would crash the Check stage. The shapes are the old no-raise corpus plus the
    # search rule's own odd outputs: a bare brace, a metacharacter-led token,
    # escapes, a stray `and`, whitespace only.
    md = "As Doe (2020) argues, see (Doe 2020)."
    for author in ("", " ", "~ ~", "{Doe", "Doe(", "{", "}", "{{", "{}", "\\", "{\\",
                   "\\{Doe", "Doe\\}", ",", ", ,", "and", "and and", "{and}",
                   "Jane Doe and", "{Doe (Jane", "Doe[", "Doe*", "Doe+",
                   'B{\\"o}hm, David', "\u00e9, \u00e9"):
        surname = _rc(author)
        # None or stripped text: main()'s falsiness guard is the whole guard.
        assert surname is None or (surname and surname.strip() == surname)
        check_evidence.find_cites(md, surname or "", "2020")


# --- tier-override tagging ---------------------------------------------------

def _run_ov(tmp_path, md_text, overrides_text=None, overrides_path=None):
    (tmp_path / "r.md").write_text(md_text, encoding="utf-8")
    (tmp_path / "b.bib").write_text(BIB, encoding="utf-8")
    cmd = [sys.executable, str(CHECKER),
           str(tmp_path / "r.md"), str(tmp_path / "b.bib")]
    if overrides_text is not None:
        (tmp_path / "ov.md").write_text(overrides_text, encoding="utf-8")
        cmd += ["--overrides", str(tmp_path / "ov.md")]
    elif overrides_path is not None:
        cmd += ["--overrides", str(overrides_path)]
    return subprocess.run(cmd, capture_output=True, text=True)


def test_parse_override_keys_single_multi_and_no_tier():
    text = (
        "# Tier overrides\n"
        "Tier override (user request): kuhn1962structure (EVIDENCE-EXISTENCE); "
        'user\'s description: "the classic"\n'
        "Tier override (user request): a2017good, a2017whengood, a2017when "
        "(EVIDENCE-EXISTENCE); user's description: \"x, y (z)\"\n"
        "Tier override (user request): solo2020 (no tier)\n"
        "unrelated line (kuhn1962structure)\n"
    )
    assert check_evidence.parse_override_keys(text) == {
        "kuhn1962structure", "a2017good", "a2017whengood", "a2017when", "solo2020"}
    assert check_evidence.parse_override_keys("") == set()


def test_override_tags_lines_without_changing_count(tmp_path):
    md = ("Kuhn (1962) argues that paradigms shift. As noted online (Blogger 2024). "
          "See Ghost (2019).")
    plain = _run_ov(tmp_path, md)
    tagged = _run_ov(
        tmp_path, md,
        "Tier override (user request): other1, kuhn1962structure, blog2024 "
        "(EVIDENCE-EXISTENCE); user's description: \"d\"\n")
    p_lines = plain.stdout.splitlines()
    t_lines = tagged.stdout.splitlines()
    assert len(p_lines) == len(t_lines)
    tag = " [user-requested override]"
    for p, t in zip(p_lines, t_lines):
        if "kuhn1962structure" in p or "blog2024" in p:
            assert t == p + tag
        else:
            assert t == p  # untouched, incl. ghost2019 and the summary
    assert any(l.startswith("CHECK reporting-verb: kuhn1962structure") and l.endswith(tag)
               for l in t_lines)
    assert "CHECK none-cited: blog2024" + tag in t_lines
    assert "CHECK unstamped-cited: ghost2019" in t_lines


def test_override_missing_file_warns_and_continues(tmp_path):
    md = "Kuhn (1962) argues that paradigms shift."
    plain = _run_ov(tmp_path, md)
    r = _run_ov(tmp_path, md, overrides_path=tmp_path / "nope.md")
    assert r.returncode == 0
    assert r.stdout == plain.stdout
    assert r.stderr.startswith("WARNING") and "nope.md" in r.stderr
    assert r.stderr.isascii()


def test_override_empty_file_is_no_tagging(tmp_path):
    md = "Kuhn (1962) argues that paradigms shift."
    plain = _run_ov(tmp_path, md)
    r = _run_ov(tmp_path, md, "")
    assert r.stdout == plain.stdout and r.stderr == ""


def test_override_flag_without_value_is_usage_error(tmp_path):
    (tmp_path / "r.md").write_text("x", encoding="utf-8")
    (tmp_path / "b.bib").write_text(BIB, encoding="utf-8")
    r = subprocess.run([sys.executable, str(CHECKER), str(tmp_path / "r.md"),
                        str(tmp_path / "b.bib"), "--overrides"],
                       capture_output=True, text=True)
    assert r.returncode == 1 and "Usage" in r.stdout


# --- Co-author positions (PL-36) ---------------------------------------------

BIB_RISKO = """@article{risko2016cognitiveoffloading,
  author = {Risko, Evan F. and Gilbert, Sam J.},
  title = {Cognitive Offloading},
  year = {2016},
  keywords = {EVIDENCE-EXISTENCE}
}

@article{dunn2016metacognitiveoffloading,
  author = {Dunn, Timothy L. and Risko, Evan F.},
  title = {Toward a Metacognitive Account of Cognitive Offloading},
  year = {2016},
  keywords = {EVIDENCE-ABSTRACT}
}"""


@pytest.mark.parametrize("cite", ["Dunn and Risko (2016)", "Dunn & Risko (2016)",
                                  "(Dunn and Risko 2016)", "Dunn, and Risko (2016)"])
def test_second_author_position_is_not_a_cite_of_their_own_work(cite):
    md = f"{cite} argue that offloading is metacognitively guided."
    assert check_evidence.find_cites(md, "Risko", "2016") == []
    assert check_evidence.find_cites(md, "Dunn", "2016") != []


def test_first_author_position_still_cites():
    md = "Risko and Gilbert (2016) argue that offloading is common."
    assert check_evidence.find_cites(md, "Risko", "2016") == [0]


def test_lowercase_and_before_surname_still_cites():
    # "and" after an ordinary word is not an author list.
    md = "Offloading is common and Risko (2016) argues it is rational."
    assert check_evidence.find_cites(md, "Risko", "2016") != []


def test_no_false_reporting_verb_check_for_second_author(tmp_path):
    md = ("# R\n\nDunn and Risko (2016) argue that offloading is guided by "
          "metacognition.\n")
    r = _run(tmp_path, md, BIB_RISKO)
    assert "risko2016cognitiveoffloading" not in r.stdout



# ---------------------------------------------------------------------------
# PL-39: status words against the barrier's status_notice field
# ---------------------------------------------------------------------------

BIB_STATUS = """@article{gerlich2025ai,
  author = {Gerlich, Michael},
  title = {AI Tools in Society},
  year = {2025},
  status_notice = {correction 10.3390/soc15090252},
  keywords = {EVIDENCE-ABSTRACT}
}

@article{bastani2025gen,
  author = {Bastani, Hamsa},
  title = {Generative AI Can Harm Learning},
  year = {2025},
  status_notice = {preprint},
  keywords = {EVIDENCE-ABSTRACT}
}

@article{wang2019down,
  author = {Wang, Yuan},
  title = {Downregulation},
  year = {2019},
  status_notice = {retraction 10.1177/17588359211061903},
  keywords = {EVIDENCE-ABSTRACT}
}

@article{lee2020part,
  author = {Lee, Ann},
  title = {Partly},
  year = {2020},
  status_notice = {partial_retraction 10.1000/pr},
  keywords = {EVIDENCE-ABSTRACT}
}

@article{costello2024durably,
  author = {Costello, Thomas H. and Pennycook, Gordon},
  title = {Durably Reducing Conspiracy Beliefs},
  year = {2024},
  keywords = {EVIDENCE-ABSTRACT}
}"""


def _status_lines(tmp_path, md):
    out = _run(tmp_path, md, BIB_STATUS).stdout
    return [l for l in out.splitlines()
            if l.startswith(("CHECK status-claim", "CHECK retracted-cited"))]


def test_stamped_category_is_silent(tmp_path):
    md = ("A correction notice for this article has been published "
          "(Gerlich 2025). Bastani (2025) is a preprint.")
    assert [l for l in _status_lines(tmp_path, md) if "status-claim" in l] == []


def test_missing_category_fires(tmp_path):
    md = "Costello (2024) later published an erratum."
    lines = _status_lines(tmp_path, md)
    assert any(l.startswith("CHECK status-claim: costello2024durably (correction)")
               for l in lines)


def test_a_nonempty_field_of_another_category_still_fires(tmp_path):
    md = "Gerlich (2025) remains a preprint."
    lines = _status_lines(tmp_path, md)
    assert any("status-claim: gerlich2025ai (preprint)" in l for l in lines)


def test_partial_retraction_needs_partial_in_the_sentence(tmp_path):
    assert any("status-claim: lee2020part (retraction)" in l
               for l in _status_lines(tmp_path, "Lee (2020) has been retracted."))
    assert not any("status-claim" in l for l in _status_lines(
        tmp_path, "Lee (2020) has been partially retracted."))


@pytest.mark.parametrize("md", [
    "Costello (2024) shows that one reading is incorrect.",
    "Costello (2024) withdraws the objection in a later section.",
    "Costello (2024) corrects course and argues otherwise.",
])
def test_non_status_words_are_silent(tmp_path, md):
    assert not any("status-claim" in l for l in _status_lines(tmp_path, md))


def test_co_author_position_is_silent(tmp_path):
    bib = BIB_STATUS + """

@article{pennycook2024solo,
  author = {Pennycook, Gordon},
  title = {Solo Work},
  year = {2024},
  keywords = {EVIDENCE-ABSTRACT}
}"""
    out = _run(tmp_path, "Costello and Pennycook (2024) published a correction.", bib).stdout
    assert "pennycook2024solo" not in out


def test_a_multi_cite_sentence_names_every_unlicensed_work(tmp_path):
    md = "Two studies were later retracted (Costello 2024; Bastani 2025; Wang 2019)."
    lines = [l for l in _status_lines(tmp_path, md) if "status-claim" in l]
    assert len(lines) == 1
    assert lines[0].startswith(
        "CHECK status-claim: costello2024durably, bastani2025gen "
        "(retraction; licensed: wang2019down): ")


def test_et_al_does_not_end_the_status_sentence(tmp_path):
    lines = _status_lines(tmp_path, "Costello et al. (2024) later published an erratum.")
    assert any(l.startswith("CHECK status-claim: costello2024durably (correction)")
               for l in lines)
    lines = _status_lines(tmp_path, "Wang et al. (2019) report a mechanism. Others agree.")
    retracted = [l for l in lines if "retracted-cited" in l]
    assert retracted and "Wang et al. (2019) report a mechanism." in retracted[0]


def test_the_notice_link_stays_in_its_sentence(tmp_path):
    md = ("A correction notice for this article has been published "
          "(https://doi.org/10.3390/soc15090252) (Gerlich 2025).")
    assert not any("status-claim" in l for l in _status_lines(tmp_path, md))


def test_status_lines_carry_the_override_tag(tmp_path):
    (tmp_path / "r.md").write_text("Costello (2024) published an erratum. Wang (2019) shows a result.",
                                   encoding="utf-8")
    (tmp_path / "b.bib").write_text(BIB_STATUS, encoding="utf-8")
    (tmp_path / "o.md").write_text(
        "Tier override (user request): costello2024durably, wang2019down (EVIDENCE-ABSTRACT)\n",
        encoding="utf-8")
    out = subprocess.run([sys.executable, str(CHECKER), str(tmp_path / "r.md"),
                          str(tmp_path / "b.bib"), "--overrides", str(tmp_path / "o.md")],
                         capture_output=True, text=True).stdout
    lines = [l for l in out.splitlines()
             if l.startswith(("CHECK status-claim", "CHECK retracted-cited"))]
    assert len(lines) == 2
    assert all(l.endswith("[user-requested override]") for l in lines)


def test_retracted_cited_lists_each_citing_sentence(tmp_path):
    md = ("Wang (2019) reports a mechanism. The article has been retracted "
          "(https://doi.org/10.1177/17588359211061903) (Wang 2019). "
          "Others cite Gerlich (2025).")
    lines = [l for l in _status_lines(tmp_path, md) if "retracted-cited" in l]
    assert len(lines) == 1
    assert lines[0].startswith("CHECK retracted-cited: wang2019down (retraction): ")
    assert "Wang (2019) reports a mechanism." in lines[0]
    assert "The article has been retracted" in lines[0]


def test_status_counts_in_the_summary(tmp_path):
    import json
    out = _run(tmp_path, "Costello (2024) published an erratum. Wang (2019) shows a result.",
               BIB_STATUS).stdout
    summary = json.loads(out.rsplit("CHECK-SUMMARY: ", 1)[1])
    assert summary["status_claim"] == 1 and summary["retracted_cited"] == 1


# Review round 2 (PL-39)

def test_partial_must_directly_modify_the_retraction_word(tmp_path):
    """P8: "partial" elsewhere in the sentence does not qualify it."""
    lines = _status_lines(tmp_path, "Lee (2020) discusses partial agreement and has been retracted.")
    assert any("status-claim: lee2020part (retraction)" in l for l in lines)
    assert not any("status-claim" in l for l in _status_lines(
        tmp_path, "Lee (2020) has been partially retracted."))
    assert not any("status-claim" in l for l in _status_lines(
        tmp_path, "Lee (2020) has been partially and quietly retracted."))


def test_partially_retracted_needs_a_partial_stamp(tmp_path):
    """P8: a retraction-only stamp does not license "partially retracted"."""
    lines = _status_lines(tmp_path, "Wang (2019) has been partially retracted.")
    assert any("status-claim: wang2019down (partial_retraction)" in l for l in lines)
    assert not any("status-claim" in l for l in _status_lines(
        tmp_path, "Wang (2019) has been retracted."))


def test_a_status_word_in_the_next_sentence_is_attributed_to_the_cite(tmp_path):
    """P9: anaphora. The following sentence cites nothing itself."""
    lines = _status_lines(tmp_path, "Costello (2024) argues a thesis. The article was later retracted.")
    assert any(l.startswith("CHECK status-claim: costello2024durably (retraction)")
               and "later retracted" in l for l in lines)


def test_a_next_sentence_with_its_own_cite_is_not_attributed_back(tmp_path):
    lines = _status_lines(tmp_path, "Costello (2024) argues a thesis. Wang (2019) has been retracted.")
    assert not any("costello2024durably" in l for l in lines if "status-claim" in l)


def test_retracted_cited_prints_each_sentence_in_full(tmp_path):
    """P10: no 120-character cut."""
    long = ("Wang (2019) reports a mechanism linking a long noncoding RNA to "
            "migration, invasion, tumour growth and autophagy in gastric cancer "
            "cells, through the PI3K pathway, which this paragraph now describes at length.")
    assert len(long) > 160
    lines = [l for l in _status_lines(tmp_path, long) if "retracted-cited" in l]
    assert lines and lines[0].endswith(long)


# Review round 3 (PL-39)

def _link_lines(tmp_path, md):
    return [l for l in _run(tmp_path, md, BIB_STATUS).stdout.splitlines()
            if l.startswith("CHECK status-link")]


def test_a_page_locator_does_not_end_the_sentence(tmp_path):
    """Z1 and Z2: "p. 12" is not a boundary; "the former" names the first
    of exactly two cited works."""
    md = "Costello (2024, p. 12) and Bastani (2025) agree; the former was corrected."
    lines = [l for l in _status_lines(tmp_path, md) if "status-claim" in l]
    assert len(lines) == 1
    assert lines[0].startswith("CHECK status-claim: costello2024durably (correction): ")
    assert "bastani2025gen" not in lines[0].split(":", 2)[1]


def test_retracted_cited_keeps_a_page_locator_sentence_whole(tmp_path):
    lines = [l for l in _status_lines(tmp_path, "Wang (2019, p. 12) reports a mechanism.")
             if "retracted-cited" in l]
    assert lines and lines[0].endswith("Wang (2019, p. 12) reports a mechanism.")


def test_the_unit_reaches_two_following_sentences(tmp_path):
    md = "Costello (2024) argues a thesis. Many agree. The article was later retracted."
    assert any(l.startswith("CHECK status-claim: costello2024durably (retraction)")
               for l in _status_lines(tmp_path, md))
    md = "Costello (2024) argues a thesis. Many agree. Few dissent. It was retracted."
    assert not any("status-claim" in l for l in _status_lines(tmp_path, md))


def test_the_unit_reaches_one_preceding_sentence(tmp_path):
    md = "This work was later retracted. Costello (2024) had argued a thesis."
    assert any(l.startswith("CHECK status-claim: costello2024durably (retraction)")
               for l in _status_lines(tmp_path, md))


def test_the_latter_names_the_last_of_two(tmp_path):
    md = "Costello (2024) and Wang (2019) agree. The latter was retracted."
    assert not any("status-claim" in l for l in _status_lines(tmp_path, md))
    md = "Costello (2024) and Wang (2019) agree. The former was retracted."
    lines = [l for l in _status_lines(tmp_path, md) if "status-claim" in l]
    assert len(lines) == 1 and lines[0].startswith(
        "CHECK status-claim: costello2024durably (retraction): ")


def test_status_link_fires_when_the_first_statement_lacks_the_doi(tmp_path):
    """Z6: a licensed status statement without its notice link."""
    assert any(l.startswith("CHECK status-link: wang2019down (retraction)")
               for l in _link_lines(tmp_path, "Wang (2019): this work has been retracted."))
    assert _link_lines(tmp_path, "Wang (2019): this work has been retracted "
                       "(https://doi.org/10.1177/17588359211061903).") == []
    assert _link_lines(tmp_path, "A correction notice for this work has been published "
                       "(10.3390/soc15090252) (Gerlich 2025).") == []
    assert _link_lines(tmp_path, "Bastani (2025) is a preprint.") == []


def test_status_link_only_for_the_first_mention(tmp_path):
    md = ("Wang (2019): this work has been retracted "
          "(https://doi.org/10.1177/17588359211061903). Later, Wang (2019) is "
          "cited again as retracted.")
    assert _link_lines(tmp_path, md) == []


def test_retracted_cited_includes_a_following_disclosure(tmp_path):
    """Z10."""
    md = ("Wang (2019) reports a mechanism. This work has been retracted "
          "(https://doi.org/10.1177/17588359211061903).")
    lines = [l for l in _status_lines(tmp_path, md) if "retracted-cited" in l]
    assert lines and "This work has been retracted" in lines[0]


def test_status_link_counted_in_the_summary(tmp_path):
    import json
    out = _run(tmp_path, "Wang (2019): this work has been retracted.", BIB_STATUS).stdout
    assert json.loads(out.rsplit("CHECK-SUMMARY: ", 1)[1])["status_link"] == 1


def test_status_items_is_the_grammar_check_evidence_uses():
    import status_items
    assert check_evidence.status_categories is status_items.categories


def test_the_former_is_resolved_per_status_sentence(tmp_path):
    """D5: "the former" in the second sentence does not narrow the first."""
    bib = """@article{smith2020a,
  author = {Smith, Ann},
  title = {A},
  year = {2020},
  status_notice = {retraction 10.1000/r; correction 10.1000/c},
  keywords = {EVIDENCE-ABSTRACT}
}

@article{jones2021b,
  author = {Jones, Bo},
  title = {B},
  year = {2021},
  keywords = {EVIDENCE-ABSTRACT}
}"""
    md = ("Smith (2020) and Jones (2021) were retracted. "
          "The former also has a correction notice.")
    out = _run(tmp_path, md, bib).stdout
    lines = [l for l in out.splitlines() if l.startswith("CHECK status-claim")]
    assert any(l.startswith("CHECK status-claim: jones2021b (retraction") for l in lines)
    assert not any("(correction" in l for l in lines)


def test_initials_do_not_end_a_sentence(tmp_path):
    """D6: "J. S. Mill" keeps the disclosure in the citing work's unit."""
    md = "Wang (2019) discusses J. S. Mill. This work has been retracted."
    lines = [l for l in _status_lines(tmp_path, md) if "retracted-cited" in l]
    assert lines and "J. S. Mill. This work has been retracted." in lines[0]


def test_a_lowercase_start_stays_one_sentence(tmp_path):
    """D6, documented: a stop before a lowercase word is not a boundary."""
    md = "Costello (2024) argues a thesis. then it was retracted."
    lines = [l for l in _status_lines(tmp_path, md) if "status-claim" in l]
    assert lines and lines[0].endswith("Costello (2024) argues a thesis. then it was retracted.")



def test_references_section_is_not_scanned(tmp_path):
    md = ("# R\n\nFine (2020) argues for a view.\n\n## References\n\n"
          "Kuhn, Thomas S. 1962. The Structure of Scientific Revolutions. Kuhn (1962) argues.\n")
    r = _run(tmp_path, md)
    assert "kuhn1962structure" not in r.stdout


def test_prose_only_cuts_at_the_references_heading():
    assert check_evidence.prose_only("a\n\n## References\n\nb") == "a\n\n"
    assert check_evidence.prose_only("no heading") == "no heading"


# --- one resolution with the reference list (PL-104) --------------------------
# phillit-service review a81d02be486b4058: "Green and Chen (2021)" cites
# green2021algorithmic; the reference list dropped green2021reply, but Check
# reported CHECK lines for green2021reply.

BIB_GREEN = """@article{green2021algorithmic,
  author = {Green, Ben and Chen, Yiling},
  title = {Algorithmic Risk Assessments Can Alter Human Decision-Making Processes},
  year = {2021},
  keywords = {EVIDENCE-ABSTRACT}
}

@article{green2021reply,
  author = {Green, Ben},
  title = {A Reply to My Critics},
  year = {2021},
  keywords = {EVIDENCE-NONE}
}"""


def test_a_work_the_reference_list_drops_gets_no_check_line(tmp_path):
    md = "Green and Chen (2021) argue that risk scores alter decisions.\n"
    r = _run(tmp_path, md, BIB_GREEN)
    assert r.returncode == 0, r.stderr
    assert "green2021reply" not in r.stdout
    assert '"none_cited": 0' in r.stdout


def test_the_dropped_works_twin_cited_alone_still_gets_its_line(tmp_path):
    md = "Green (2021) replies to the critics, and says they are wrong.\n"
    r = _run(tmp_path, md, BIB_GREEN)
    assert r.returncode == 0, r.stderr
    assert "CHECK none-cited: green2021reply" in r.stdout


def test_a_retraction_check_still_sees_a_dropped_work(tmp_path):
    """Status checks keep the wider set (PL-104)."""
    bib = BIB_GREEN.replace("  keywords = {EVIDENCE-NONE}\n}",
                            "  keywords = {EVIDENCE-NONE},\n  status_notice = {retraction 10.1/r}\n}")
    md = "Green and Chen (2021) argue that risk scores alter decisions.\n"
    r = _run(tmp_path, md, bib)
    assert r.returncode == 0, r.stderr
    assert "CHECK retracted-cited: green2021reply" in r.stdout
    assert "CHECK none-cited: green2021reply" not in r.stdout


def test_an_unparseable_bib_for_the_resolver_suppresses_nothing(tmp_path, monkeypatch):
    def boom(*_a, **_k):
        raise ValueError("no")
    import generate_bibliography
    monkeypatch.setattr(generate_bibliography, "unlisted_matched_keys", boom)
    assert check_evidence._collision_dropped("x", str(tmp_path / "missing.bib")) == set()


def test_a_preprint_the_reference_list_merges_into_its_publication_gets_no_line(tmp_path):
    """Round-2 review: dropped by the dedup, not by collision resolution."""
    bib = """@article{kay2024pre,
  author = {Kay, Jackie},
  title = {Epistemic Injustice in Generative AI},
  year = {2024},
  doi = {10.48550/arxiv.2408.11441},
  keywords = {EVIDENCE-NONE}
}

@article{kay2024pub,
  author = {Kay, Jackie},
  title = {Epistemic Injustice in Generative AI},
  year = {2024},
  doi = {10.1609/aies.v7i1.31671},
  keywords = {EVIDENCE-ABSTRACT}
}"""
    r = _run(tmp_path, "Kay (2024) argues that generative AI can wrong speakers.\n", bib)
    assert r.returncode == 0, r.stderr
    assert "kay2024pre" not in r.stdout
