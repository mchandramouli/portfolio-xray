"""Task 4.3: the pure shaping of the Projection view (ui/frames.py). No engine, no browser."""

from pathlib import Path

import pytest

from portfolio_xray.ui import frames as fr

THIS = 2030
AVG = {
    "stocks": {"simple": 11.8467, "compounded": 10.02},
    "bonds": {"simple": 4.8201, "compounded": 4.53},
    "bills": {"simple": 3.4101, "compounded": 3.37},
    "inflation": {"simple": 3.1099, "compounded": 3.04},
}
SOURCES = Path(__file__).parents[1] / "src/portfolio_xray/projection/SOURCES.md"


def person(**over):
    p = {"age": 58, "retire_year": 2035, "plan_to_age": 95, "ss": 36000, "ss_age": 67}
    return {**p, **over}


def form(**over):
    f = {"people": [person()], "savings": 30000, "mode": "dollars", "withdrawal": 120000,
         "sliders": {"stocks": 11.85, "bonds": 4.82, "bills": 3.41, "inflation": 3.11}}  # fmt: skip
    return {**f, **over}


def body(**over):
    return fr.projection_body(form(**over), AVG, THIS)


# --- the body from the form ----------------------------------------------------------------------
def test_the_body_has_birth_years_cents_and_one_withdrawal_kind():
    b = body()
    assert b == {
        "people": [{"birth_year": 1972, "retire_year": 2035, "plan_to_age": 95,
                    "ss_cents": 3_600_000, "ss_start_age": 67}],
        "savings_cents": 3_000_000,
        "withdrawal_cents": 12_000_000,
        "withdrawal_percent": None,
        "sliders": {},
    }  # fmt: skip


def test_percent_mode_sends_the_percent_and_a_null_for_dollars():
    b = body(mode="percent", withdrawal=4.25)
    assert b["withdrawal_percent"] == 4.25 and b["withdrawal_cents"] is None


def test_a_slider_at_its_average_to_two_decimals_is_not_sent_only_a_moved_one():
    s = {"stocks": 9.85, "bonds": 4.82, "bills": 3.41, "inflation": 3.11}
    assert body(sliders=s)["sliders"] == {"stocks": 9.85}
    s = {"stocks": 11.85, "bonds": 4.8, "bills": 3.41, "inflation": 3.15}
    assert body(sliders=s)["sliders"] == {"bonds": 4.8, "inflation": 3.15}


def test_two_people_send_two_entries_in_order():
    sp = person(age=55, retire_year=2037, plan_to_age=92, ss=20000, ss_age=65)
    b = body(people=[person(), sp])
    assert [p["birth_year"] for p in b["people"]] == [1972, 1975]
    assert b["people"][1]["plan_to_age"] == 92 and b["people"][1]["ss_start_age"] == 65


def test_dollars_become_cents_without_float_error():
    assert body(savings=1234, withdrawal=19999)["withdrawal_cents"] == 1_999_900
    assert body(mode="percent", withdrawal=0.1)["withdrawal_percent"] == 0.1


# --- an empty box is named -----------------------------------------------------------------------
def test_missing_box_names_the_first_empty_one():
    assert fr.missing_box(form()) is None
    assert fr.missing_box(form(people=[person(age=None)])) == "Your age"
    assert fr.missing_box(form(people=[person(retire_year=None)])) == "Retirement year"
    assert fr.missing_box(form(withdrawal=None)) == "Before tax, today's $"
    assert fr.missing_box(form(mode="percent", withdrawal=None)) == "Percent"
    sp = person(retire_year=None)
    assert fr.missing_box(form(people=[person(), sp])) == "Spouse's retirement year"
    assert fr.missing_box(form(people=[person(age=None), sp])) == "Your age"


# --- the form from a saved plan ------------------------------------------------------------------
def saved(**over):
    plan = {
        "people": [{"birth_year": 1972, "retire_year": 2035, "plan_to_age": 90,
                    "ss_cents": 3_600_000, "ss_start_age": 68}],
        "savings_cents": 2_500_000, "withdrawal_cents": 9_000_000, "withdrawal_percent": None,
        "sliders": {"stocks": 9.85},
    }  # fmt: skip
    return {**plan, **over}


def test_a_saved_plan_fills_the_form_with_ages_and_whole_dollars():
    f = fr.form_from_plan(saved(), THIS)
    assert f["people"] == [person(plan_to_age=90, ss_age=68)]
    assert (f["savings"], f["mode"], f["withdrawal"]) == (25000, "dollars", 90000)
    assert f["sliders"] == {"stocks": 9.85}


def test_a_saved_percent_plan_and_a_spouse_fill_the_form():
    two = saved()["people"] + [{"birth_year": 1975, "retire_year": 2037, "plan_to_age": 92,
                                "ss_cents": 0, "ss_start_age": 67}]  # fmt: skip
    f = fr.form_from_plan(saved(people=two, withdrawal_cents=None, withdrawal_percent=4.5), THIS)
    assert len(f["people"]) == 2 and f["people"][1]["age"] == 55
    assert (f["mode"], f["withdrawal"]) == ("percent", 4.5)


def test_the_saved_form_sent_back_gives_the_saved_body():
    b = fr.projection_body(
        fr.form_from_plan(saved(), THIS)
        | {"sliders": {"stocks": 9.85, "bonds": 4.82, "bills": 3.41, "inflation": 3.11}},
        AVG,
        THIS,
    )
    assert b == saved()  # fmt: skip


def test_the_blank_form_has_its_starting_values():
    f = fr.blank_form()
    p = f["people"][0]
    assert (p["age"], p["retire_year"], p["plan_to_age"], p["ss"], p["ss_age"]) == (
        None,
        None,
        95,
        0,
        67,
    )
    assert (f["savings"], f["mode"], f["withdrawal"]) == (0, "dollars", None)


# --- the slider text -----------------------------------------------------------------------------
def test_slider_labels_and_history_lines():
    assert fr.slider_label("stocks") == "Stocks: average yearly return"
    assert fr.slider_label("bonds") == "Bonds: average yearly return"
    assert fr.slider_label("bills") == "Cash: average yearly return"
    assert fr.slider_label("inflation") == "Inflation: average yearly rise in prices"
    assert (
        fr.history_line(AVG["stocks"], [1928, 2025])
        == "History 1928 to 2025: 11.85% (compounded 10.02%)"
    )


# --- the headline --------------------------------------------------------------------------------
def result(rate, paths=10_000, years=(2030, 2031), ages=((58, 59),)):
    return {
        "success_rate": rate,
        "paths": paths,
        "years": list(years),
        "ages": [list(a) for a in ages],
    }


@pytest.mark.parametrize(
    "rate,text",
    [(0.9634, "96%"), (0.5, "50%"), (1.0, "100%"), (0.0, "0%"), (0.9999, "more than 99%"),
     (0.996, "more than 99%"), (0.0004, "less than 1%"), (0.004, "less than 1%"), (0.005, "1%"),
     (0.994, "99%")],
)  # fmt: skip
def test_the_headline_percent(rate, text):
    assert fr.projection_headline(result(rate), body()) == (
        f"{text} of 10,000 simulated futures last to age 95"
    )


def test_the_headline_for_two_people_names_the_year_and_both_ages():
    sp = person(age=55, plan_to_age=92)
    r = result(0.9, years=(2030, 2063), ages=((58, 91), (55, 88)))
    assert fr.projection_headline(r, body(people=[person(plan_to_age=95), sp])) == (
        "90% of 10,000 simulated futures last to 2063, when you are 91 and your spouse is 88"
    )


# --- the table -----------------------------------------------------------------------------------
def full_result(n=41, first=2030, people=1):
    years = list(range(first, first + n))
    q = {
        k: [(i + 1) * 100_000 * m + 50 for i in range(n)]
        for k, m in (("p10", 1), ("p50", 2), ("p90", 3))
    }
    return {"success_rate": 0.9, "paths": 10_000, "years": years,
            "ages": [[58 + i for i in range(n)], [55 + i for i in range(n)]][:people],
            "nominal": q, "today": {k: [v // 2 for v in col] for k, col in q.items()}}  # fmt: skip


def test_the_table_has_the_first_year_every_fifth_the_retirement_year_and_the_last():
    r = full_result()
    t = fr.projection_table(r, body(), today=False)
    assert list(t["Year"]) == [2030, 2035, 2040, 2045, 2050, 2055, 2060, 2065, 2070]
    t = fr.projection_table(r, body(people=[person(retire_year=2033)]), today=False)
    assert list(t["Year"])[:4] == [2030, 2033, 2035, 2040] and list(t["Year"])[-1] == 2070
    t = fr.projection_table(full_result(n=43), body(), today=False)
    assert list(t["Year"])[-1] == 2072 and 2070 in list(t["Year"])  # the last year is added


def test_the_table_columns_and_whole_dollars_in_both_kinds():
    r = full_result()
    t = fr.projection_table(r, body(), today=False)
    assert list(t.columns) == ["Year", "Age", "10th percentile", "Median", "90th percentile"]
    assert t.iloc[0].tolist() == [2030, 58, "$1,001", "$2,001", "$3,001"]  # 100,050: half up
    td = fr.projection_table(r, body(), today=True)
    assert td.iloc[0]["Median"] == "$1,000"  # 100,025 cents, rounded to whole dollars


def test_two_people_add_the_spouses_age_after_age():
    t = fr.projection_table(
        full_result(people=2), body(people=[person(), person(age=55)]), today=False
    )
    assert list(t.columns)[:3] == ["Year", "Age", "Spouse's age"]
    assert t.iloc[0]["Spouse's age"] == 55


def test_whole_dollars_round_half_up_and_keep_the_sign_off_zero():
    assert fr.whole_dollars(0) == "$0" and fr.whole_dollars(49) == "$0"
    assert fr.whole_dollars(50) == "$1" and fr.whole_dollars(123_456_789) == "$1,234,568"


# --- the chart's markers -------------------------------------------------------------------------
def test_markers_are_the_earlier_retirement_and_each_social_security_start_not_a_zero_amount():
    sp = person(age=55, retire_year=2033, ss=20000, ss_age=65)
    m = fr.projection_markers(body(people=[person(), sp]), THIS)
    # x is the first person's age: retirement 2033 is age 61; own Social Security at 67;
    # the spouse's at 65 in 2040, when the first person is 68
    assert m == [(61, "Retirement"), (67, "Social Security"), (68, "Spouse's Social Security")]
    m = fr.projection_markers(body(people=[person(ss=0)]), THIS)
    assert m == [(63, "Retirement")]


# --- the fold ------------------------------------------------------------------------------------
def test_the_mix_line_and_the_unmapped_line():
    mix = {"stocks": 0.678, "bonds": 0.153, "bills": 0.169}
    assert fr.mix_line(mix) == "stocks 67.8%, bonds 15.3%, cash 16.9%"
    assert fr.unmapped_line(0, 1_000_000) is None
    s = fr.unmapped_line(25_000, 1_000_000)
    assert "$250.00" in s and "2.5%" in s and "Alternatives, Other and Unclassified" in s
    assert "mix of the rest" in s


def test_the_left_out_list_says_each_thing():
    text = " ".join(fr.LEFT_OUT).lower()
    for word in ("taxes", "pensions", "survivor", "mortality", "social security above",
                 "international", "10-year treasuries", "singly", "pure loss"):  # fmt: skip
        assert word in text, word


def test_the_citation_lines_are_those_of_SOURCES_md():
    text = SOURCES.read_text()
    assert len(fr.CITATIONS) == 2
    for line in fr.CITATIONS:
        assert f"- {line}\n" in text or text.rstrip().endswith(f"- {line}"), line


# --- the figure ----------------------------------------------------------------------------------
def test_the_figure_has_a_band_a_median_markers_and_the_axis_title_of_the_unit():
    r = full_result()
    for today, title in ((True, "Today's dollars"), (False, "Nominal dollars")):
        fig = fr.projection_figure(r, body(), THIS, today)
        assert fig.layout.yaxis.title.text == title and fig.layout.xaxis2.title.text == "Your age"
        legend = [t.name for t in fig.data if t.showlegend is not False]
        assert legend == ["10th to 90th percentile", "Median"]  # exactly two entries
        assert [round(v) for v in fig.data[2].y][:2] == [
            round(r["today" if today else "nominal"]["p50"][i] / 100) for i in (0, 1)
        ]
        assert len(fig.layout.shapes) == 2  # retirement and Social Security


def test_markers_in_one_year_are_one_line_with_one_label():
    one = body(people=[person(age=61, retire_year=THIS + 6, ss_age=67)])  # retire and SS at 67
    r = full_result()
    fig = fr.projection_figure(r, one, THIS, True)
    assert len(fig.layout.shapes) == 1
    assert [a.text for a in fig.layout.annotations] == ["Retirement and Social Security"]


def test_a_marker_outside_the_chart_ages_is_left_out():
    assert fr.marker_groups([(40, "a"), (60, "b"), (99, "c")], 58, 98) == [(60, "b")]
    assert fr.marker_groups([(60, "Retirement"), (60, "Social Security")], 58, 98) == [
        (60, "Retirement and Social Security")
    ]


def test_a_slider_value_is_sent_with_two_decimals():
    s = {"stocks": 11.85 + 0.01, "bonds": 4.82, "bills": 3.41, "inflation": 3.11}
    assert body(sliders=s)["sliders"] == {"stocks": 11.86}


# --- task 4.3c (b): the blended return -----------------------------------------------------------
MIX = {"stocks": 0.6, "bonds": 0.3, "bills": 0.1}
HISTORY = {k: round(v["simple"], 2) for k, v in AVG.items()}  # 11.85, 4.82, 3.41, 3.11


def card(**moved):
    return fr.mix_card(MIX, {**HISTORY, **moved}, AVG)


def test_the_blended_return_is_the_mix_weighted_sum_of_the_sliders():
    assert fr.blended_return(MIX, {"stocks": 10.0, "bonds": 5.0, "bills": 3.0}) == pytest.approx(
        7.8
    )


def test_at_history_there_is_no_difference_line():
    c = card()
    blended = 0.6 * 11.85 + 0.3 * 4.82 + 0.1 * 3.41
    assert c["figure"] == f"{blended:.2f}%" and c["diff"] is None
    assert c["line"] == f"Stocks 60% · Bonds 30% · Cash 10% · {blended - 3.11:.2f}% after inflation"


def test_a_moved_slider_shows_the_signed_difference_and_the_after_inflation_figure():
    c = card(stocks=12.85)  # one point up: 0.6 of it
    assert c["diff"] == "+0.60 vs history"
    assert card(stocks=10.85)["diff"] == "-0.60 vs history"
    blended = 0.6 * 12.85 + 0.3 * 4.82 + 0.1 * 3.41
    assert c["figure"] == f"{blended:.2f}%"
    assert c["line"].endswith(f"{blended - 3.11:.2f}% after inflation")


def test_only_the_after_inflation_figure_moves_with_inflation():
    a, b = card(), card(inflation=4.11)
    assert a["figure"] == b["figure"] and b["diff"] is None
    assert a["line"] != b["line"] and "after inflation" in b["line"]


def test_a_difference_under_half_a_hundredth_is_not_shown():
    assert card(bills=3.41 + 0.04)["diff"] is None  # 0.1 of 0.04 is 0.004


def test_no_mix_no_card():
    assert fr.mix_card(None, HISTORY, AVG) is None


# --- (c) and (d): the chart ----------------------------------------------------------------------
def test_the_marker_lines_are_one_set_colour():
    fig = fr.projection_figure(full_result(), body(), THIS, True)
    assert fig.layout.shapes and {s.line.color for s in fig.layout.shapes} == {fr.MARKER_COLOR}


def test_hover_heads_name_the_age_and_the_year_and_the_spouse():
    r = full_result(people=2)
    one = fr.hover_heads(full_result(), body())
    assert one[0] == "Age 58 (2030)" and one[14] == "Age 72 (2044)"
    two = fr.hover_heads(r, body(people=[person(), person(age=55)]))
    assert two[14] == "Age 72, spouse 69 (2044)"


def test_one_bubble_with_the_age_year_and_three_balances_in_the_order_90_median_10():
    r = full_result()
    for today in (True, False):
        fig = fr.projection_figure(r, body(), THIS, today)
        assert fig.layout.hovermode == "x unified"
        legend = [t.name for t in fig.data if t.showlegend is not False]
        assert legend == ["10th to 90th percentile", "Median"]
        rows = [t for t in fig.data if t.hoverinfo != "skip"]
        assert len(rows) == 3  # no fourth series in the bubble
        data = r["today" if today else "nominal"]
        order = (("p90", "90th percentile"), ("p50", "Median"), ("p10", "10th percentile"))
        for t, (q, label) in zip(rows, order, strict=True):
            assert t.customdata[3].endswith(f"{label}  {fr.whole_dollars(data[q][3])}"), (q, today)
        assert rows[0].x[3] == "Age 61 (2033)"  # the bubble's first line is the category
        assert all(t.hovertemplate == "%{customdata}<extra></extra>" for t in rows)
