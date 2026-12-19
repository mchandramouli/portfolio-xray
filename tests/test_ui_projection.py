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
def test_a_plan_is_ready_to_run_when_the_people_and_the_withdrawal_are_set():
    assert fr.plan_ready(form())
    assert not fr.plan_ready(fr.blank_plan())
    assert not fr.plan_ready(form(people=None))
    assert not fr.plan_ready(form(withdrawal=None))
    assert not fr.plan_ready(form(people=[person(age=None)]))
    assert not fr.plan_ready(form(people=[person(retire_year=None)]))
    sp = person(age=55, retire_year=None)
    assert not fr.plan_ready(form(people=[person(), sp]))
    assert fr.plan_ready(form(savings=0, mode="percent", withdrawal=4.0))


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


def test_the_blank_plan_has_nothing_set_but_savings_and_the_dollars_kind():
    f = fr.blank_plan()
    assert f["people"] is None and f["withdrawal"] is None and f["mode"] == "dollars"
    assert (f["savings"], f["sliders"]) == (0, {})
    assert fr.NEW_PERSON == {"age": None, "retire_year": None, "plan_to_age": 95, "ss": 0,
                             "ss_age": 67}  # fmt: skip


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
    c = fr.mix_card(MIX, answer(7.004, 7.001, 3.876), 3.04)
    assert c["figure"] == "7.00%" and c["diff"] is None and c["up"] is None
    assert (
        c["line"] == "Your mix (Stocks 60% · Bonds 30% · Cash 10%), 3.88% after inflation of 3.04%."
    )


def test_a_figure_off_history_shows_the_signed_difference_and_its_direction():
    up = fr.mix_card(MIX, answer(7.60, 7.00), 3.04)
    assert up["diff"] == "+0.60 vs history" and up["up"] is True
    down = fr.mix_card(MIX, answer(6.40, 7.00), 3.04)
    assert down["diff"] == "-0.60 vs history" and down["up"] is False


def test_the_difference_is_of_the_two_figures_as_shown():
    # 7.004 and 6.996 show as 7.00 and 7.00: no difference line
    assert fr.mix_card(MIX, answer(7.004, 6.996), 3.04)["diff"] is None
    assert (
        fr.mix_card(MIX, answer(7.006, 6.994), 3.04)["diff"] == "+0.02 vs history"
    )  # 7.01 vs 6.99


def test_the_shares_are_whole_percents_and_no_mix_is_no_card():
    c = fr.mix_card({"stocks": 0.647, "bonds": 0.177, "bills": 0.176}, answer(), 3.04)
    assert c["line"].startswith("Your mix (Stocks 65% · Bonds 18% · Cash 18%), ")
    assert fr.mix_card(None, answer(), 3.04) is None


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


# --- task 4.4: the plan in sentences -------------------------------------------------------------
def test_line_1_is_the_starting_balance():
    assert fr.start_sentence(1_098_262_803) == (
        "Starting balance **$10,982,628.03**. All open accounts, as of your latest statements."
    )


def test_a_person_in_a_sentence_you_then_your_spouse():
    you = person(age=54, retire_year=2032, plan_to_age=100, ss=36000, ss_age=67)
    assert fr.person_sentence(you, 0, THIS) == (
        "Your age is 54. You plan to retire in 2032. "
        "Plan to age 100 with Social Security of $36,000 a year from age 67."
    )
    sp = person(age=52, retire_year=THIS, plan_to_age=100, ss=0)
    assert fr.person_sentence(sp, 1, THIS) == (
        "Your spouse is 52. Already retired. Plan to age 100 with no Social Security."
    )
    later = person(age=52, retire_year=THIS + 3, plan_to_age=95, ss=20000, ss_age=65)
    assert fr.person_sentence(later, 1, THIS) == (
        f"Your spouse is 52. Plans to retire in {THIS + 3}. "
        "Plan to age 95 with Social Security of $20,000 a year from age 65."
    )
    assert fr.person_sentence(person(retire_year=THIS - 4), 0, THIS).count("Already retired.") == 1


def test_line_3_joins_the_people_and_reads_set_when_nothing_is_there_yet():
    one = fr.people_sentence([person()], THIS)
    two = fr.people_sentence([person(), person(age=55)], THIS)
    assert one.startswith("Your age is 58.") and "spouse" not in one
    assert two.startswith(one) and two.endswith("Plan to age 95 with Social Security of "
                                                 "$36,000 a year from age 67.")  # fmt: skip
    assert "Your spouse is 55." in two
    assert fr.people_sentence(None, THIS) == "Set your retirement, and optionally your spouse's."


def test_lines_4_and_5():
    assert fr.savings_sentence(0) == "You plan to save **$0** a year until retirement starts."
    assert fr.savings_sentence(25000) == (
        "You plan to save **$25,000** a year until retirement starts."
    )
    assert fr.withdrawal_sentence("dollars", 300000) == (
        "You want to withdraw **$300,000** a year, in today's dollars, before tax."
    )
    assert fr.withdrawal_sentence("percent", 2.5) == (
        "You want to withdraw **2.5%** of the balance at the start of retirement, "
        "rising with inflation after that."
    )
    assert fr.withdrawal_sentence("percent", 4.0).count("**4%**") == 1
    assert fr.withdrawal_sentence("dollars", None) == "Set your withdrawal needs."


def test_line_2_with_nothing_moved():
    a = {"compounded": 8.494, "history": 8.494, "after_inflation": 5.29}
    assert fr.mix_sentence(MIX, a, {}, AVG) == (
        "Your mix (Stocks 60% · Bonds 30% · Cash 10%) compounds at **8.49%** a year, "
        "**5.29%** after inflation of 3.04%.  \n"
        "Historical returns: Stocks 10.02%, Bonds 4.53%, Cash 3.37%."
    )


def test_line_2_with_stocks_and_bonds_moved():
    a = {"compounded": 6.92, "history": 9.13, "after_inflation": 3.77}
    assert fr.mix_sentence(MIX, a, {"stocks": 7.0, "bonds": 5.0}, AVG) == (
        "Your mix (Stocks 60% · Bonds 30% · Cash 10%) compounds at **6.92%** a year "
        "(-2.21 vs history), **3.77%** after inflation of 3.04%.  \n"
        "Your assumed returns: Stocks 7.00%, Bonds 5.00%, Cash 3.37%."
    )


def test_line_2_with_only_inflation_moved_has_no_bracket_and_keeps_the_historical_label():
    a = {"compounded": 8.49, "history": 8.49, "after_inflation": 4.3}
    assert fr.mix_sentence(MIX, a, {"inflation": 4.0}, AVG) == (
        "Your mix (Stocks 60% · Bonds 30% · Cash 10%) compounds at **8.49%** a year, "
        "**4.30%** after inflation of 4.00%.  \n"
        "Historical returns: Stocks 10.02%, Bonds 4.53%, Cash 3.37%."
    )


def test_line_2_with_cash_alone_moved_and_a_move_that_leaves_the_figure_unchanged():
    a = {"compounded": 8.6, "history": 8.49, "after_inflation": 5.4}
    t = fr.mix_sentence(MIX, a, {"bills": 5.0}, AVG)
    assert "(+0.11 vs history)" in t and t.endswith(
        "Your assumed returns: Stocks 10.02%, Bonds 4.53%, Cash 5.00%."
    )
    flat = {"compounded": 8.494, "history": 8.494, "after_inflation": 5.29}
    t = fr.mix_sentence(MIX, flat, {"stocks": 10.4}, AVG)
    assert "(+0.00 vs history)" in t and "Your assumed returns: Stocks 10.40%," in t
    low = {"compounded": 8.0, "history": 8.001, "after_inflation": 5.0}
    assert "(+0.00 vs history)" in fr.mix_sentence(MIX, low, {"stocks": 9.0}, AVG)  # never -0.00


def test_the_run_line_texts():
    assert fr.NOT_READY == "Set the lines marked above to run the plan."
    assert fr.INPUTS_CHANGED == "Inputs changed. Press Run plan to update."
    assert fr.PRESS_RUN == "Press Run plan to see the result."


# --- 4.6: the plan's saved filter ---------------------------------------------------------------
def test_line_one_with_and_without_a_saved_filter():
    assert fr.start_sentence(123_456_789) == (
        "Starting balance **$1,234,567.89**. All open accounts, as of your latest statements."
    )
    assert fr.start_sentence(5_000_000, "Retire $ *core*", (2, 11)) == (
        "Starting balance **$50,000.00**. Saved filter *Retire \\$ \\*core\\**: "
        "2 of 11 open accounts, as of your latest statements."
    )
    assert fr.start_refused("It is gone.") == "Starting balance: It is gone."


def test_the_body_carries_the_filter_only_when_the_plan_holds_one():
    f = form()
    assert "filter" not in fr.projection_body(f, AVG, THIS)
    assert fr.projection_body({**f, "filter": "Mine"}, AVG, THIS)["filter"] == "Mine"
    assert fr.blank_plan()["filter"] is None
    saved_plan = saved(filter="Mine")
    assert fr.form_from_plan(saved_plan, THIS)["filter"] == "Mine"
    assert fr.form_from_plan(saved(), THIS)["filter"] is None


def test_the_choice_text_in_the_modal():
    text = fr.start_choice_text({"start_cents": 100_000, "accounts": 1, "open_accounts": 11})
    assert text == "Starting balance **$1,000.00** · 1 of 11 open accounts"


def test_with_a_spouse_the_stress_test_is_its_own_sentence():
    """After "your spouse is 95" the stretch must not read as the spouse's."""
    two = {"people": [{"plan_to_age": 95}, {"plan_to_age": 95}]}
    r = {"success_rate": 0.75, "paths": 10_000, "years": [2026, 2066], "ages": [[58, 98], [55, 95]],
         "scenario": {"key": "seventies", "age": 63, "without_success_rate": 0.96}}  # fmt: skip
    assert fr.projection_headline(r, two) == (
        "75% of 10,000 simulated futures last to 2066, when you are 98 and your spouse is 95. "
        "That is with the 1970s inflation starting at age 63; without it: 96%."
    )
    plain = {k: v for k, v in r.items() if k != "scenario"}
    assert fr.projection_headline(plain, two) == (
        "75% of 10,000 simulated futures last to 2066, when you are 98 and your spouse is 95"
    )
    one = {"people": [{"plan_to_age": 95}]}
    assert fr.projection_headline({**r, "ages": [[58, 98]]}, one) == (
        "75% of 10,000 simulated futures last to age 95 with the 1970s inflation starting at "
        "age 63. Without it: 96%."
    )


def test_the_headline_without_it_uses_the_same_wording_rule():
    sc = {"key": "depression", "age": 60}
    for without, text in ((0.9999, "more than 99%"), (0.0004, "less than 1%"), (0.87, "87%")):
        r = {**result(0.5), "scenario": {**sc, "without_success_rate": without}}
        assert fr.projection_headline(r, body()).endswith(
            f" with the Great Depression starting at age 60. Without it: {text}."
        )
