"""Task 4.5: the words of the "Included:" line, from fake account lists. Offline."""

import pytest

from portfolio_xray.ui import frames as fr

OPTS = [
    {"account_key": "a1", "label": "Alpha 1111", "account_type": "401k", "institution": "fid"},
    {"account_key": "a2", "label": "Beta 2222", "account_type": "IRA", "institution": "fid"},
    {"account_key": "a3", "label": "Gamma 3333", "account_type": "IRA", "institution": "wf"},
    {"account_key": "a4", "label": "Delta 4444", "account_type": "Brokerage", "institution": "wf"},
]
NONE = fr.copy_selection(fr.EMPTY_SELECTION)


def sel(accounts=(), types=(), insts=()):
    return {"accounts": list(accounts), "account_types": list(types), "institutions": list(insts)}


def test_no_selection_is_all_accounts_with_the_count_and_the_total():
    assert fr.included_line(NONE, [], OPTS, 677_262_800) == (
        r"**Included:** All accounts · 4 of 4 accounts · **\$6,772,628.00**"
    )


@pytest.mark.parametrize(
    ("s", "text", "n"),
    [
        (sel(["a1"]), "1 account", 1),
        (sel(["a1", "a2"], insts=["fid"]), "2 accounts, 1 institution", 2),
        (sel(types=["IRA"]), "1 account type", 2),
        (sel(types=["IRA", "401k"], insts=["fid", "wf"]), "2 account types, 2 institutions", 3),
        (sel(accounts=["a1", "a3"], types=["IRA"]), "2 accounts, 1 account type", 1),
    ],
)
def test_counts_and_matches(s, text, n):
    assert fr.selection_counts(s) == text
    assert fr.matching_accounts(OPTS, s) == n
    assert f"{n} of 4 accounts" in fr.included_line(s, [], OPTS, 0)


def test_a_saved_filter_names_the_line_only_when_the_selection_is_exactly_its_own():
    saved = [{"name": "Retire", "accounts": ["a1", "a2"], "account_types": [], "institutions": []}]
    assert fr.applied_name(sel(["a2", "a1"]), saved, OPTS) == "Retire"
    assert "Retire" in fr.included_line(sel(["a2", "a1"]), saved, OPTS, 0)
    more = sel(["a1", "a2"], insts=["fid"])
    assert fr.applied_name(more, saved, OPTS) is None
    assert "2 accounts, 1 institution" in fr.included_line(more, saved, OPTS, 0)


def test_a_closed_account_in_a_saved_filter_is_left_out_and_the_name_still_shows():
    saved = [{"name": "Old", "accounts": ["a1", "gone"], "account_types": [], "institutions": []}]
    assert fr.applied_name(sel(["a1"]), saved, OPTS) == "Old"


def test_an_empty_selection_is_never_named_and_nothing_matching_counts_zero():
    saved = [{"name": "Gone", "accounts": ["x"], "account_types": [], "institutions": []}]
    assert "All accounts" in fr.included_line(NONE, saved, OPTS, 0)
    line = fr.included_line(sel(types=["IRA"], insts=["nobody"]), [], OPTS, 0)
    assert "0 of 4 accounts" in line and r"\$0.00" in line


def test_a_name_with_marks_is_shown_as_typed():
    for name in ["50% bonds?", "a#b", "ira & roth", "x y", "a*b_c", "$5 [x]"]:
        saved = [{"name": name, "accounts": ["a1"], "account_types": [], "institutions": []}]
        line = fr.included_line(sel(["a1"]), saved, OPTS, 0)
        assert fr.md_text(name) in line
        assert "\\" not in fr.md_text("plain text")
