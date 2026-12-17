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
         "sliders": {"stocks": 10.02, "bonds": 4.53, "bills": 3.37, "inflation": 3.04}}  # fmt: skip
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
    s = {"stocks": 9.85, "bonds": 4.53, "bills": 3.37, "inflation": 3.04}
    assert body(sliders=s)["sliders"] == {"stocks": 9.85}
    s = {"stocks": 10.02, "bonds": 4.8, "bills": 3.37, "inflation": 3.15}
    assert body(sliders=s)["sliders"] == {"bonds": 4.8, "inflation": 3.15}
    s = {"stocks": 11.85, "bonds": 4.53, "bills": 3.37, "inflation": 3.04}  # the simple average
    assert body(sliders=s)["sliders"] == {"stocks": 11.85}  # is a moved value now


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
        | {"sliders": {"stocks": 9.85, "bonds": 4.53, "bills": 3.37, "inflation": 3.04}},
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
    assert fr.slider_label("stocks") == "Stocks: compounded yearly return"
    assert fr.slider_label("bonds") == "Bonds: compounded yearly return"
    assert fr.slider_label("bills") == "Cash: compounded yearly return"
    assert fr.slider_label("inflation") == "Inflation: compounded yearly rise in prices"
    assert (
        fr.history_line(AVG["stocks"], [1928, 2025])
        == "History 1928 to 2025: 10.02% compounded (11.85% simple average)"
    )
    assert [fr.slider_home(AVG, k) for k in fr.SLIDER_KEYS] == [10.02, 4.53, 3.37, 3.04]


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
            "nominal": q, "today": {k: [v // 2 for v in col] for k, col in q.items()},
            "withdrawn": {  # none before the retirement year 2035, then a figure that moves
                "nominal": [None if i < 5 else 8_000_000 + i * 1_000 + 50 for i in range(n)],
                "today": [None if i < 5 else 7_000_000 + i * 100 + 50 for i in range(n)],
            }}  # fmt: skip


def test_the_table_has_every_year_first_to_last_in_order():
    for n in (41, 43, 3):
        t = fr.projection_table(full_result(n=n), body(), today=False)
        assert list(t["Year"]) == list(range(2030, 2030 + n))
    # a retirement year in the middle adds no row of its own now
    t = fr.projection_table(full_result(), body(people=[person(retire_year=2033)]), today=False)
    assert list(t["Year"]) == list(range(2030, 2071))


def test_the_table_columns_and_whole_dollars_in_both_kinds():
    r = full_result()
    t = fr.projection_table(r, body(), today=False)
    assert list(t.columns) == [
        "Year", "Age", "Withdrawn from portfolio", "10th percentile", "Median", "90th percentile",
    ]  # fmt: skip
    assert t.iloc[0].tolist() == [2030, 58, "–", "$1,001", "$2,001", "$3,001"]  # 100,050: half up
    td = fr.projection_table(r, body(), today=True)
    assert td.iloc[0]["Median"] == "$1,000"  # 100,025 cents, rounded to whole dollars


def test_the_withdrawn_column_is_a_dash_before_retirement_and_follows_the_dollar_kind():
    r = full_result()
    n = fr.projection_table(r, body(), today=False)["Withdrawn from portfolio"].tolist()
    d = fr.projection_table(r, body(), today=True)["Withdrawn from portfolio"].tolist()
    assert n[:5] == ["–"] * 5 and d[:5] == ["–"] * 5
    assert n[5] == fr.whole_dollars(8_005_050) == "$80,051"
    assert d[5] == fr.whole_dollars(7_000_550) and d[5] == "$70,006"
    assert n[5] != d[5]


def test_two_people_get_one_age_column_with_both_ages():
    t = fr.projection_table(
        full_result(people=2), body(people=[person(), person(age=55)]), today=False
    )
    assert "Spouse's age" not in t.columns
    assert list(t.columns)[:3] == ["Year", "Age", "Withdrawn from portfolio"]
    assert t.iloc[0]["Age"] == "58 / 55" and t.iloc[40]["Age"] == "98 / 95"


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
    s = {"stocks": 10.02 + 0.01, "bonds": 4.53, "bills": 3.37, "inflation": 3.04}
    assert body(sliders=s)["sliders"] == {"stocks": 10.03}


# --- task 4.3e: the number box beside a slider ---------------------------------------------------
def test_a_typed_value_is_taken_to_two_decimals_inside_the_slider_range():
    assert fr.taken_value(4.37, 3.04) == 4.37
    assert fr.taken_value(4.5, 3.04) == 4.5
    assert fr.taken_value(-5.0, 3.04) == -5.0 and fr.taken_value(20.0, 3.04) == 20.0
    assert fr.taken_value(4.3712, 3.04) == 4.37


def test_an_emptied_box_or_a_value_outside_the_range_goes_back_to_the_value_in_use():
    assert fr.taken_value(None, 3.04) == 3.04
    assert fr.taken_value(25, 3.04) == 3.04 and fr.taken_value(-9, 3.04) == 3.04
    assert fr.taken_value(20.01, 3.04) == 3.04 and fr.taken_value(-5.01, 3.04) == 3.04


def test_a_start_off_the_slider_range_is_brought_to_its_nearest_end():
    assert fr.slider_start(10.02) == 10.02 and fr.slider_start(25.0) == 20.0
    assert fr.slider_start(-9.0) == -5.0


def test_the_pair_names_for_assistive_tools():
    assert [fr.box_label(k) for k in fr.SLIDER_KEYS] == [
        "Stocks value", "Bonds value", "Cash value", "Inflation value",
    ]  # fmt: skip


# --- task 4.3d (d): the mix card, from the engine's answer ----------------------------------------
MIX = {"stocks": 0.6, "bonds": 0.3, "bills": 0.1}
HISTORY = {k: fr.slider_home(AVG, k) for k in fr.SLIDER_KEYS}  # 10.02, 4.53, 3.37, 3.04


def answer(compounded=7.0, history=7.0, after=3.9):
    return {"compounded": compounded, "history": history, "after_inflation": after}


def test_the_sliders_that_moved_are_those_off_their_compounded_average_to_two_decimals():
    assert fr.moved_sliders(HISTORY, AVG) == {}
    assert fr.moved_sliders({**HISTORY, "stocks": 8.0049999}, AVG) == {"stocks": 8.0}
    assert fr.moved_sliders({**HISTORY, "stocks": 10.0199999}, AVG) == {}
    assert fr.moved_sliders({**HISTORY, "bonds": 5.0, "inflation": 2.0}, AVG) == {
        "bonds": 5.0, "inflation": 2.0,
    }  # fmt: skip


def test_at_history_there_is_no_difference_line():
    c = fr.mix_card(MIX, answer(7.004, 7.001, 3.876))
    assert c["figure"] == "7.00%" and c["diff"] is None and c["up"] is None
    assert c["line"] == "Stocks 60% · Bonds 30% · Cash 10% · 3.88% after inflation"


def test_a_figure_off_history_shows_the_signed_difference_and_its_direction():
    up = fr.mix_card(MIX, answer(7.60, 7.00))
    assert up["diff"] == "+0.60 vs history" and up["up"] is True
    down = fr.mix_card(MIX, answer(6.40, 7.00))
    assert down["diff"] == "-0.60 vs history" and down["up"] is False


def test_the_difference_is_of_the_two_figures_as_shown():
    # 7.004 and 6.996 show as 7.00 and 7.00: no difference line
    assert fr.mix_card(MIX, answer(7.004, 6.996))["diff"] is None
    assert fr.mix_card(MIX, answer(7.006, 6.994))["diff"] == "+0.02 vs history"  # 7.01 vs 6.99


def test_the_shares_are_whole_percents_and_no_mix_is_no_card():
    c = fr.mix_card({"stocks": 0.647, "bonds": 0.177, "bills": 0.176}, answer())
    assert c["line"].startswith("Stocks 65% · Bonds 18% · Cash 18% · ")
    assert fr.mix_card(None, answer()) is None


def test_the_flash_counter_rises_only_when_the_figure_changes_and_not_on_the_first_draw():
    assert fr.flash_step(None, 0, "7.00%") == (0, False)  # opening
    assert fr.flash_step("7.00%", 0, "7.00%") == (0, False)  # another box changed
    assert fr.flash_step("7.00%", 0, "6.40%") == (1, True)
    assert fr.flash_step("6.40%", 1, "6.40%") == (1, False)
    assert fr.flash_step("6.40%", 1, "7.00%") == (2, True)


def test_the_figure_html_holds_only_the_figure_and_a_keyframe_name():
    h = fr.figure_html("6.40%", 3, True)
    assert "6.40%" in h and "mixflash3" in h and 'id="mixfig"' in h
    assert (
        "animation" in h and "animation" not in fr.figure_html("6.40%", 3, False).split("<div")[1]
    )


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
