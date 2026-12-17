"""Browser tests for task 4.3: the Projection view on the four samples, a real engine and web
app as separate processes, through the counting proxy. Expected numbers come from the test's
own POST /projection/run with the same body, never typed in. The clock is read, not typed."""

import json
import re
import time
from datetime import date
from pathlib import Path

import pytest

from browser_helpers import no_error_block, non_get, stack
from portfolio_xray.bundle import DEFAULT_PATH
from portfolio_xray.ui import frames as fr
from test_lookup_age import SAMPLES
from test_ui_browser import SHELLS, playwright_sync
from test_ui_fixes_browser import wait_run

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

THIS = date.today().year
VIEWS = [{"width": 1280, "height": 720}, {"width": 1024, "height": 700}]
RETIRE = THIS + 10


@pytest.fixture
def samples(tmp_path):
    with stack(
        tmp_path / "data", env={"PORTFOLIO_BUNDLE": str(DEFAULT_PATH)}, count_calls=True
    ) as st:
        st.drop(*SAMPLES)
        st.client.post("/sync")
        assert wait_run(st)["status"] == "done"
        yield st


def open_view(page, st):
    page.goto(st.url)
    page.get_by_role("link", name="Projection", exact=True).click(timeout=40000)
    page.get_by_role("heading", name="Projection", exact=True).wait_for(timeout=30000)
    page.get_by_label("Your age").wait_for(timeout=30000)
    no_error_block(page)


def box(page, label, value, nth=0):
    f = page.get_by_label(label, exact=True).nth(nth)
    f.fill(str(value))
    f.press("Enter")
    page.wait_for_timeout(700)
    no_error_block(page)


def fill_basics(page, age=58, retire=RETIRE, withdrawal=100000):
    box(page, "Your age", age)
    box(page, "Retirement year", retire)
    box(page, "Before tax, today's $", withdrawal)


def settled(page):
    """Wait until the script has finished its run (Streamlit's own state), so a line it draws or
    removes is there or gone when the test looks."""
    page.wait_for_function(
        "() => document.querySelector('[data-testid=stApp]')"
        "?.getAttribute('data-test-script-state') === 'notRunning'",
        timeout=60000,
    )


def press_run(page, st):
    """Press Run Projection and wait for the run itself: the engine's call has been made and
    answered and the result is drawn again. (An old result may already be on the page, so the
    headline alone says nothing.)"""
    n = len(posts(st))
    page.get_by_role("button", name="Run Projection").click()
    end = time.monotonic() + 60
    while len(posts(st)) == n and time.monotonic() < end:
        time.sleep(0.05)
    assert len(posts(st)) == n + 1, "no call was made"
    page.get_by_text("Running 10,000 simulated futures").wait_for(state="detached", timeout=60000)
    one_headline(page)
    grid_text(page)  # the table has drawn
    page.locator(".ytitle").wait_for(timeout=20000)  # and so has the chart
    settled(page)
    no_error_block(page)


def headline(page):
    return page.locator("[data-testid=stHeading]").filter(has_text="of 10,000 simulated futures")


def one_headline(page, timeout=60000):
    """Wait until exactly one headline is in the page. While the result is redrawn the old and the
    new can both be there for a moment, so a plain wait on its text is a strict-mode error."""
    headline(page).first.wait_for(timeout=timeout)
    page.wait_for_function(
        """() => [...document.querySelectorAll('[data-testid=stHeading]')]
        .filter(h => h.textContent.includes('of 10,000 simulated futures')).length === 1""",
        timeout=timeout,
    )


def posts(st):
    return [(p, json.loads(b)) for m, p, b in st.bodies if p == "/projection/run"]


def own_run(st, body):
    return st.client.post("/projection/run", body)


def slider(page, label):
    return page.get_by_label(label, exact=False).locator("xpath=.").first


def slider_value(page, label_start):
    # the thumb's text, not the range input's value: the input snaps to the 0.05 grid (4.82 -> 4.80)
    box_ = page.locator("[data-testid=stSlider]").filter(has_text=label_start)
    return float(box_.locator("[data-testid=stSliderThumbValue]").inner_text().rstrip("%"))


def marker_lines(page):
    """The dotted marker lines of the fan chart: left and right edge of each, in the page."""
    return page.evaluate(
        """() => [...document.querySelectorAll('.js-plotly-plot .shapelayer path')]
        .map(p => p.getBoundingClientRect()).map(r => [r.left, r.right, r.top, r.bottom])
        .sort((a, b) => a[0] - b[0])"""
    )


def marker_labels(page):
    """Each marker label's text and box (left, right, top, bottom), by the line it belongs to."""
    return page.evaluate(
        """() => [...document.querySelectorAll('.js-plotly-plot .annotation-text')]
        .map(t => { const r = t.getBoundingClientRect();
                    return [t.textContent, r.left, r.right, r.top, r.bottom]; })
        .sort((a, b) => a[1] - b[1])"""
    )


def move_slider(page, label_start, presses, key="ArrowLeft"):
    s = page.locator("[data-testid=stSlider]").filter(has_text=label_start)
    r = s.locator('input[type="range"]')
    r.focus()
    for _ in range(presses):
        page.keyboard.press(key)
    page.wait_for_timeout(800)  # the slider sends its value a moment after the last key
    settled(page)
    no_error_block(page)


GRID_ROWS = "[data-testid=stDataFrame] canvas tr"


def grid_text(page):
    """The table's cells as text (the grid's canvas keeps a text copy for assistive tools).
    The headline is drawn before the grid has filled that copy (by 0.1 to 0.35 s in 25 of 25
    probes), so this waits for the rows themselves: every read of the table goes through here."""
    page.wait_for_function(
        f"() => document.querySelectorAll('{GRID_ROWS}').length > 1", timeout=20000
    )
    return page.evaluate(
        """() => [...document.querySelectorAll('[data-testid=stDataFrame] canvas')]
        .flatMap(c => [...c.querySelectorAll('tr')]
            .map(r => [...r.children].map(t => t.textContent)))
        .filter(r => r.length)"""
    )


SCROLLER = "[data-testid=stDataFrame] .dvn-scroller"


def scroll_state(page):
    return page.evaluate(
        f"() => {{ const e = document.querySelector('{SCROLLER}');"
        " return [e.scrollTop, e.scrollHeight, e.clientHeight, e.scrollWidth, e.clientWidth]; }"
    )


def grid_all(page):
    """Every row of the table. The grid draws only the rows in view and its text copy holds just
    those (13 of 41 in the first probe), so this scrolls the grid from top to bottom, reads the
    copy at each stop and joins the rows by their year. The header comes first."""
    grid_text(page)
    page.evaluate(f"() => {{ document.querySelector('{SCROLLER}').scrollTop = 0; }}")
    seen, order = {}, []
    for _ in range(80):
        page.wait_for_timeout(300)
        for row in grid_text(page):
            if row[0] not in seen:
                order.append(row[0])
            seen[row[0]] = row
        top, height, shown, _, _ = scroll_state(page)
        if top + shown >= height - 1:
            break
        page.evaluate(f"() => {{ document.querySelector('{SCROLLER}').scrollTop += 250; }}")
    page.evaluate(f"() => {{ document.querySelector('{SCROLLER}').scrollTop = 0; }}")
    page.wait_for_timeout(300)
    return [seen[k] for k in order]


HEAD = ["Year", "Age", "Withdrawn from portfolio", "10th percentile", "Median", "90th percentile"]


def own_rows(want, today):
    """The table the test works out itself from the engine's answer."""
    kind = "today" if today else "nominal"
    rows = []
    for i, year in enumerate(want["years"]):
        w = want["withdrawn"][kind][i]
        rows.append([
            str(year),
            " / ".join(str(a[i]) for a in want["ages"]),
            "–" if w is None else fr.whole_dollars(w),
            *(fr.whole_dollars(want[kind][q][i]) for q in ("p10", "p50", "p90")),
        ])  # fmt: skip
    return rows


def test_the_link_is_after_portfolio_and_absent_with_no_data(tmp_path):
    with stack(tmp_path / "data") as st:
        with playwright_sync.sync_playwright() as p:
            b = p.chromium.launch(executable_path=SHELLS[-1])
            page = b.new_page(viewport=VIEWS[0])
            page.goto(st.url)
            page.get_by_role("button", name="Start importing", exact=True).wait_for(timeout=40000)
            assert page.get_by_role("link", name="Projection", exact=True).count() == 0
            b.close()


def test_opening_the_view_then_the_run_and_every_check_that_makes_no_call(samples):
    st = samples
    info = st.client.get("/projection")
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        for view in VIEWS:
            (st.data / "config" / "projection.yaml").unlink(missing_ok=True)  # no saved plan
            page = b.new_page(viewport=view)
            page.goto(st.url)
            page.get_by_role("link", name="Portfolio", exact=True).wait_for(timeout=40000)
            names = page.get_by_role("link").all_inner_texts()
            assert names.index("Projection") == names.index("Portfolio") + 1
            before = len(st.calls)
            open_view(page, st)
            for k, home in zip(fr.SLIDER_KEYS, (10.02, 4.53, 3.37, 3.04), strict=True):
                assert slider_value(page, fr.slider_label(k).split(":")[0]) == home
                assert (
                    page.get_by_text(
                        fr.history_line(info["averages"][k], info["history_years"])
                    ).count()
                    >= 1
                )
            assert page.get_by_text("Filters", exact=True).count() == 0
            assert (
                page.get_by_text(f"Starting balance {fr.fmt_money(info['start_cents'])}").count()
                == 1
            )
            assert non_get(st, before) == 0
            assert headline(page).count() == 0
            # a change of age and a slider move: no call
            box(page, "Your age", 58)
            move_slider(page, "Stocks", 20)
            assert non_get(st, before) == 0
            # Run Projection with the retirement year empty: the box is named, no call
            box(page, "Before tax, today's $", 100000)
            page.get_by_role("button", name="Run Projection").click()
            page.get_by_text("Not run: Retirement year is empty.").wait_for(timeout=20000)
            assert non_get(st, before) == 0
            # fill and press: exactly one POST
            page.get_by_role("button", name="Reset to history").click()
            page.wait_for_timeout(800)
            assert slider_value(page, "Stocks") == 10.02
            box(page, "Retirement year", RETIRE)
            n = len(posts(st))
            press_run(page, st)
            sent = posts(st)
            assert len(sent) == n + 1
            body = sent[-1][1]
            assert body["people"][0]["birth_year"] == THIS - 58
            assert body["sliders"] == {} and body["withdrawal_cents"] == 10_000_000
            assert body["withdrawal_percent"] is None
            want = own_run(st, body)
            assert page.get_by_text(fr.projection_headline(want, body)).count() == 1
            for today in (True, False):
                unit = "Today's dollars" if today else "Nominal dollars"
                page.get_by_text(unit, exact=True).first.click()
                page.wait_for_timeout(1000)
                no_error_block(page)
                assert len(posts(st)) == n + 1  # the toggle made no call (the test's own is direct)
                assert page.locator(".ytitle").text_content().strip() == unit
                assert page.get_by_text("Inputs changed").count() == 0
                assert grid_all(page) == [HEAD, *own_rows(want, today)]
            page.close()
        b.close()


def test_a_slider_move_marks_inputs_changed_and_a_run_sends_only_that_slider(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        fill_basics(page)
        press_run(page, st)
        n = len(posts(st))
        move_slider(page, "Stocks", 20)  # step 0.1: 20 presses down from 10.02 (snapped to 10.0)
        assert slider_value(page, "Stocks") == 8.0
        page.get_by_text("Inputs changed. Press Run Projection to update.").wait_for(timeout=20000)
        one_headline(page)  # the old result, once
        assert len(posts(st)) == n
        press_run(page, st)
        assert len(posts(st)) == n + 1 and posts(st)[-1][1]["sliders"] == {"stocks": 8.0}
        assert page.get_by_text("Inputs changed").count() == 0
        move_slider(page, "Stocks", 5, "ArrowRight")  # 8.5
        page.get_by_text("Inputs changed").wait_for(timeout=20000)
        page.get_by_role("button", name="Reset to history").click()
        page.wait_for_timeout(800)
        assert slider_value(page, "Stocks") == 10.02 and len(posts(st)) == n + 1
        page.get_by_text("Inputs changed").wait_for(timeout=20000)  # the line is back
        b.close()


def test_percent_mode_and_a_spouse(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        box(page, "Your age", 58)
        box(page, "Retirement year", RETIRE)
        page.get_by_text("Percent of the balance at retirement").click()
        page.wait_for_timeout(800)
        box(page, "Percent", 4)
        page.get_by_text("Include a spouse").click()
        page.get_by_label("Spouse's age").wait_for(timeout=20000)
        box(page, "Spouse's age", 55)
        box(page, "Spouse's retirement year", RETIRE + 2)
        box(page, "Social Security a year (today's $)", 36000, nth=0)
        box(page, "Spouse's Social Security a year (today's $)", 30000)
        press_run(page, st)
        body = posts(st)[-1][1]
        assert body["withdrawal_percent"] == 4 and body["withdrawal_cents"] is None
        assert len(body["people"]) == 2
        want = own_run(st, body)
        assert page.get_by_text(fr.projection_headline(want, body)).count() == 1
        assert page.get_by_text("and your spouse is").count() >= 1
        assert grid_text(page)[0] == HEAD  # one age column, not two
        assert all(re.fullmatch(r"\d+ / \d+", r[1]) for r in grid_all(page)[1:])
        assert page.locator(".x2title").text_content().strip() == "Your age"
        assert len(marker_lines(page)) == 3  # retirement, own Social Security, spouse's
        labels = page.locator(".annotation-text").all_text_contents()
        assert "Retirement" in labels and "Social Security" in labels
        assert "Spouse's Social Security" in labels
        b.close()


def test_a_reload_fills_the_form_from_the_saved_plan_and_runs_nothing(samples):
    st = samples
    body = {"people": [{"birth_year": THIS - 58, "retire_year": RETIRE, "plan_to_age": 90,
                        "ss_cents": 3_000_000, "ss_start_age": 68}],
            "savings_cents": 2_000_000, "withdrawal_cents": 9_000_000,
            "withdrawal_percent": None, "sliders": {"stocks": 9.85}}  # fmt: skip
    own_run(st, body)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        before = len(st.calls)
        open_view(page, st)
        assert page.get_by_label("Your age").input_value() == "58"
        assert page.get_by_label("Retirement year").input_value() == str(RETIRE)
        assert page.get_by_label("Plan to age").input_value() == "90"
        assert slider_value(page, "Stocks") == 9.85
        page.get_by_text("Press Run Projection to see the result.").wait_for(timeout=20000)
        assert non_get(st, before) == 0
        b.close()


def test_a_refused_run_says_why_and_keeps_the_last_result(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        fill_basics(page)
        press_run(page, st)
        one_headline(page)
        headline_text = headline(page).first.inner_text()
        st.refuse["/projection/run"] = "A test refusal."
        page.get_by_role("button", name="Run Projection").click()
        page.get_by_text("Not run: A test refusal.").wait_for(timeout=20000)
        assert page.get_by_text(headline_text).count() >= 1
        b.close()


def test_one_bad_entry_warns_above_an_empty_form_and_a_run_replaces_it(samples):
    st = samples
    f = st.data / "config" / "projection.yaml"
    f.write_text("plans:\n- {}\n")
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        page.get_by_text("The saved plan could not be read; your next run replaces it.").wait_for(
            timeout=20000
        )
        assert page.get_by_label("Your age").input_value() == ""
        fill_basics(page)
        press_run(page, st)
        assert st.client.get("/projection")["plan_problem"] is None
        b.close()


def test_two_entries_show_the_engines_sentence_and_no_form(samples):
    st = samples
    (st.data / "config" / "projection.yaml").write_text("plans: [{}, {}]\n")
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        page.goto(st.url)
        page.get_by_role("link", name="Projection", exact=True).click(timeout=40000)
        page.get_by_text("The projection file holds more than one plan").wait_for(timeout=20000)
        assert page.get_by_label("Your age").count() == 0
        no_error_block(page)
        b.close()


def test_the_fold_holds_the_mix_the_unmapped_amount_and_both_citations(samples):
    st = samples
    info = st.client.get("/projection")
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        for view in VIEWS:
            page = b.new_page(viewport=view)
            open_view(page, st)
            page.get_by_text("What this projection assumes").click()
            page.get_by_text(fr.mix_line(info["mix"])).wait_for(timeout=20000)
            if info["unmapped_cents"]:
                assert (
                    page.get_by_text(fr.fmt_money(info["unmapped_cents"]), exact=False).count() >= 1
                )
            for line in fr.CITATIONS:
                assert page.get_by_text(line, exact=False).count() >= 1
            assert page.evaluate(
                "() => document.documentElement.scrollWidth <= window.innerWidth"
            ), "the page scrolls sideways"
            page.close()
        b.close()


def set_you_and_spouse(page, you_ret, spouse=None):
    box(page, "Your age", 58 if spouse else 61)
    box(page, "Retirement year", you_ret)
    box(page, "Social Security a year (today's $)", 36000)
    box(page, "Before tax, today's $", 100000)
    if spouse:
        page.get_by_text("Include a spouse").click()
        page.get_by_label("Spouse's age").wait_for(timeout=20000)
        box(page, "Spouse's age", 55)
        box(page, "Spouse's retirement year", spouse)
        box(page, "Spouse's Social Security a year (today's $)", 30000)
        box(page, "Spouse's Social Security starts at age", 70)


@pytest.mark.parametrize("view", VIEWS, ids=["1280", "1024"])
@pytest.mark.parametrize("case", ["three markers", "two in one year"])
def test_chart_labels_overlap_nothing_and_the_legend_has_two_entries(samples, view, case):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=view)
        open_view(page, st)
        if case == "three markers":
            set_you_and_spouse(page, THIS + 6, spouse=THIS + 8)  # 64, 67 and 73
            want = 3
        else:
            set_you_and_spouse(page, THIS + 6)  # you 61: retire at 67 and Social Security at 67
            want = 1
        press_run(page, st)
        lines, labels = marker_lines(page), marker_labels(page)
        assert len(lines) == want and len(labels) == want, (lines, labels)
        for i, (_, l1, r1, t1, b1) in enumerate(labels):
            for j, (_, l2, r2, t2, b2) in enumerate(labels):
                if i < j:  # no two label boxes meet
                    assert r1 <= l2 or r2 <= l1 or b1 <= t2 or b2 <= t1, (labels[i], labels[j])
            for j, (left, right, _, _) in enumerate(lines):
                if i != j:  # no label box lies across another marker's line
                    assert not (l1 <= (left + right) / 2 <= r1), (labels[i], lines[j])
        if case == "two in one year":
            assert labels[0][0] == "Retirement and Social Security"
        assert sorted(legend_texts(page)) == ["10th to 90th percentile", "Median"]  # exactly two
        no_error_block(page)
        b.close()


@pytest.mark.parametrize("view", VIEWS, ids=["1280", "1024"])
def test_each_pair_takes_a_typed_hundredth_and_comes_back_to_history(samples, view):
    st = samples
    info = st.client.get("/projection")
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=view)
        open_view(page, st)
        fill_basics(page)
        press_run(page, st)
        for k in fr.SLIDER_KEYS:
            name = fr.slider_label(k).split(":")[0]
            home = round(info["averages"][k]["compounded"], 2)
            up = round(home + 0.01, 2)
            type_in(page, name, f"{up:.2f}")
            assert pair(page, name) == (f"{up:.2f}",) * 2
            type_in(page, name, f"{home:.2f}")
            assert pair(page, name) == (f"{home:.2f}",) * 2
            assert page.get_by_text("Inputs changed").count() == 0, k
            n = len(posts(st))
            type_in(page, name, f"{up:.2f}")
            press_run(page, st)
            assert len(posts(st)) == n + 1
            assert posts(st)[-1][1]["sliders"] == {k: up}  # exactly
            page.get_by_role("button", name="Reset to history").click()
            page.wait_for_timeout(800)
            press_run(page, st)
            assert posts(st)[-1][1]["sliders"] == {}
        b.close()


def test_boxes_keep_their_values_when_a_row_or_a_kind_is_hidden(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        before = len(st.calls)
        box(page, "Your age", 58)
        box(page, "Retirement year", RETIRE)
        page.get_by_text("Include a spouse").click()
        page.get_by_label("Spouse's age").wait_for(timeout=20000)
        spouse = {
            "Spouse's age": "55", "Spouse's retirement year": str(RETIRE + 2),
            "Spouse's plan to age": "90",
            "Spouse's Social Security a year (today's $)": "20000",
            "Spouse's Social Security starts at age": "65",
        }  # fmt: skip
        for label, v in spouse.items():
            box(page, label, v)
        page.get_by_text("Include a spouse").click()  # untick
        page.get_by_label("Spouse's age").wait_for(state="detached", timeout=20000)
        page.get_by_text("Include a spouse").click()  # tick
        page.get_by_label("Spouse's age").wait_for(timeout=20000)
        for label, v in spouse.items():
            assert page.get_by_label(label, exact=True).input_value() == v, label
        no_error_block(page)
        # the withdrawal: dollars, percent, back, again
        box(page, "Before tax, today's $", 300000)
        page.get_by_text("Percent of the balance at retirement").click()
        page.wait_for_timeout(800)
        box(page, "Percent", 4)
        page.get_by_text("Dollars a year", exact=True).click()
        page.wait_for_timeout(800)
        assert page.get_by_label("Before tax, today's $").input_value() == "300000"
        page.get_by_text("Percent of the balance at retirement").click()
        page.wait_for_timeout(800)
        assert float(page.get_by_label("Percent", exact=True).input_value()) == 4
        assert non_get(st, before) == 0
        # a run sends the spouse's five, then a reload fills the form from the saved plan
        page.get_by_text("Dollars a year", exact=True).click()
        page.wait_for_timeout(800)
        press_run(page, st)
        sp = posts(st)[-1][1]["people"][1]
        assert (sp["birth_year"], sp["retire_year"], sp["plan_to_age"]) == (
            THIS - 55,
            RETIRE + 2,
            90,
        )
        assert (sp["ss_cents"], sp["ss_start_age"]) == (2_000_000, 65)
        page.reload()
        page.get_by_label("Spouse's age").wait_for(timeout=30000)
        for label, v in spouse.items():
            assert page.get_by_label(label, exact=True).input_value() == v, label
        assert page.get_by_label("Before tax, today's $").input_value() == "300000"
        b.close()


# --- task 4.3c ------------------------------------------------------------------------------------
def rect(page, locator):
    return locator.bounding_box()


@pytest.mark.parametrize("view", VIEWS, ids=["1280", "1024"])
def test_c_a_the_withdrawal_is_on_its_own_line_in_both_modes(samples, view):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=view)
        open_view(page, st)
        for mode in ("Dollars a year", "Percent of the balance at retirement"):
            page.get_by_text(mode, exact=True).click()
            page.wait_for_timeout(800)
            settled(page)
            savings = page.get_by_label("Inflation-adjusted annual savings until retirement")
            choice = page.get_by_text(mode, exact=True)
            amount = page.get_by_label(
                "Before tax, today's $" if mode.startswith("Dollars") else "Percent", exact=True
            )
            sb, cb, ab = savings.bounding_box(), choice.bounding_box(), amount.bounding_box()
            assert sb["y"] + sb["height"] <= cb["y"], (sb, cb)  # the savings line is above
            centre = ab["y"] + ab["height"] / 2
            assert cb["y"] - 8 <= centre <= cb["y"] + cb["height"] + 8, (cb, ab)  # one line
            assert ab["x"] > cb["x"]  # the box is beside the choice
            assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
            no_error_block(page)
        b.close()


def luminance(rgb):
    def ch(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b_ = rgb
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b_)


def contrast(a, b_):
    hi, lo = sorted((luminance(a), luminance(b_)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def rgb_of(css):
    nums = [float(x) for x in re.findall(r"[\d.]+", css)[:3]]
    return tuple(nums)


# --- task 4.3d: the mix card ----------------------------------------------------------------------
MIXRET = "/projection/mix-return"
CARD_SIDE = "[data-testid=stSidebar]"


def drag_slider(page, label_start, dx):
    """Drag the thumb sideways by dx pixels and release: one value reaches the page."""
    one = page.locator("[data-testid=stSlider]").filter(has_text=label_start)
    value = one.locator("[data-testid=stSliderThumbValue]").bounding_box()
    track = one.locator('input[type="range"]').bounding_box()
    x = value["x"] + value["width"] / 2
    y = track["y"] + track["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + dx / 2, y, steps=5)
    page.mouse.move(x + dx, y, steps=5)
    page.mouse.up()


def own_mix(st, **sliders):
    """The engine's answer, asked directly (not through the counting proxy)."""
    return st.client.get(MIXRET, **sliders)


def card_text(page):
    """(label, figure, difference or None, the small line) as drawn in the sidebar."""
    side = page.locator(CARD_SIDE)
    fig = side.locator("#mixfig")
    diff = side.get_by_text(re.compile(r"vs history$"))
    small = side.get_by_text(re.compile(r"after inflation$")).first.inner_text().strip()
    return (
        fig.inner_text().strip(),
        diff.first.inner_text().strip() if diff.count() else None,
        small,
    )


def expect_card(page, info, ans, home):
    shares = " · ".join(
        f"{n} {round(info['mix'][k] * 100)}%"
        for n, k in (("Stocks", "stocks"), ("Bonds", "bonds"), ("Cash", "bills"))
    )
    now, then = round(ans["compounded"], 2), round(home["compounded"], 2)
    figure, diff, small = card_text(page)
    assert figure == f"{now:.2f}%"
    assert diff == (None if now == then else f"{now - then:+.2f} vs history")
    assert small == f"{shares} · {ans['after_inflation']:.2f}% after inflation"


FIG_STYLE = """() => { const e = document.querySelector('#mixfig'); const s = getComputedStyle(e);
  return [s.backgroundColor, s.color]; }"""


def alpha(css):
    nums = re.findall(r"[\d.]+", css)
    return float(nums[3]) if len(nums) > 3 else 1.0


def figure_style(page):
    return page.evaluate(FIG_STYLE)


def sidebar_bg(page):
    return page.evaluate(
        """() => { let e = document.querySelector('[data-testid=stSidebar]');
        while (e) { const c = getComputedStyle(e).backgroundColor;
          if (!c.endsWith(', 0)') && c !== 'transparent') return c; e = e.parentElement; }
        return 'rgb(255,255,255)'; }"""
    )


def diff_colour(page):
    return page.evaluate(
        """() => { const e = [...document.querySelectorAll('[data-testid=stSidebar] *')]
        .filter(n => n.children.length === 0 && /vs history$/.test(n.textContent))[0];
        return getComputedStyle(e).color; }"""
    )


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("view", VIEWS, ids=["1280", "1024"])
def test_d_opening_shows_the_compounded_sliders_and_the_card_at_history(samples, view, scheme):
    st = samples
    info = st.client.get("/projection")
    home = own_mix(st)
    assert home["compounded"] == home["history"]
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=view, color_scheme=scheme)
        before = len(st.calls)
        open_view(page, st)
        for k, want in zip(fr.SLIDER_KEYS, (10.02, 4.53, 3.37, 3.04), strict=True):
            assert slider_value(page, fr.slider_label(k).split(":")[0]) == want
            assert page.get_by_text(fr.slider_label(k), exact=True).count() == 1
            line = fr.history_line(info["averages"][k], info["history_years"])
            assert page.get_by_text(line).count() >= 1
        expect_card(page, info, home, home)
        assert card_text(page)[1] is None  # no "vs history"
        side = page.locator(CARD_SIDE)
        assert side.get_by_text("Your mix: compounded yearly return", exact=True).count() == 1
        assert alpha(figure_style(page)[0]) == 0  # no flash on opening
        rules = side.locator("hr")
        assert rules.count() == 2
        top, bottom = rules.nth(0).bounding_box(), rules.nth(1).bounding_box()
        fig = side.locator("#mixfig").bounding_box()
        assert top["y"] < fig["y"] and fig["y"] + fig["height"] < bottom["y"]
        assert bottom["y"] < page.locator("[data-testid=stSlider]").first.bounding_box()["y"]
        assert 0 <= fig["y"] and fig["y"] + fig["height"] <= view["height"]  # no scrolling
        assert st.calls_to(MIXRET, before) == 1 and non_get(st, before) == 0
        no_error_block(page)
        b.close()


def test_d_a_run_with_nothing_moved_sends_no_sliders_and_the_answer_is_the_engines(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        fill_basics(page)
        press_run(page, st)
        body = posts(st)[-1][1]
        assert body["sliders"] == {}
        want = own_run(st, body)
        assert page.get_by_text(fr.projection_headline(want, body)).count() == 1
        b.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_d_one_step_down_one_call_a_red_difference_and_a_flash_that_fades(samples, scheme):
    st = samples
    info = st.client.get("/projection")
    home = own_mix(st)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0], color_scheme=scheme)
        open_view(page, st)
        calls = len(st.calls)
        drag_slider(page, "Stocks", -120)
        page.wait_for_function(
            """() => { const e = document.querySelector('#mixfig'); if (!e) return false;
            const c = getComputedStyle(e).backgroundColor.match(/[\\d.]+/g);
            return c.length < 4 || parseFloat(c[3]) > 0.5; }""",
            timeout=15000,
            polling="raf",
        )
        bg, fg = figure_style(page)  # just after: yellow behind dark text
        assert alpha(bg) > 0.5 and contrast(rgb_of(fg), rgb_of(bg)) >= 4.5, (scheme, bg, fg)
        settled(page)
        assert st.calls_to(MIXRET, calls) == 1  # one call for the one change
        assert {c for c in st.calls[calls:]} <= {("GET", "/state"), ("GET", "/projection"),
                                                 ("GET", MIXRET)}  # fmt: skip
        assert non_get(st, calls) == 0
        value = slider_value(page, "Stocks")
        assert value < 10.02
        ans = own_mix(st, stocks=value)
        expect_card(page, info, ans, home)
        assert round(ans["compounded"], 2) < round(home["compounded"], 2)
        red = rgb_of(diff_colour(page))
        assert contrast(red, rgb_of(sidebar_bg(page))) >= 3, (scheme, red)
        assert red[0] > red[1] and red[0] > red[2]  # red
        page.wait_for_timeout(2500)
        assert alpha(figure_style(page)[0]) == 0  # the flash has faded
        no_error_block(page)
        # typing in another box: no call to the card's route and no flash
        calls = len(st.calls)
        box(page, "Your age", 57)
        assert st.calls_to(MIXRET, calls) == 0
        assert alpha(figure_style(page)[0]) == 0
        b.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_d_stocks_above_history_is_green_and_reset_brings_the_card_back(samples, scheme):
    st = samples
    info = st.client.get("/projection")
    home = own_mix(st)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0], color_scheme=scheme)
        open_view(page, st)
        move_slider(page, "Stocks", 15, "ArrowRight")  # 1.5 up
        value = slider_value(page, "Stocks")
        assert value > 11.0
        ans = own_mix(st, stocks=value)
        expect_card(page, info, ans, home)
        assert card_text(page)[1].startswith("+")
        green = rgb_of(diff_colour(page))
        assert contrast(green, rgb_of(sidebar_bg(page))) >= 3, (scheme, green)
        assert green[1] > green[0] and green[1] > green[2]  # green
        n = len(posts(st))
        page.get_by_role("button", name="Reset to history").click()
        page.wait_for_timeout(800)
        settled(page)
        expect_card(page, info, home, home)
        assert card_text(page)[1] is None and len(posts(st)) == n
        no_error_block(page)
        b.close()


def test_d_a_run_with_a_moved_slider_sends_it_and_the_headline_is_the_engines(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        fill_basics(page)
        move_slider(page, "Stocks", 1)
        value = slider_value(page, "Stocks")
        assert value == 9.9  # one tenth down from 10.02, snapped
        press_run(page, st)
        body = posts(st)[-1][1]
        assert body["sliders"] == {"stocks": value}
        want = own_run(st, body)
        assert page.get_by_text(fr.projection_headline(want, body)).count() == 1
        b.close()


def test_d_a_saved_plan_with_a_moved_slider_opens_on_the_moved_card_with_no_flash(samples):
    st = samples
    info = st.client.get("/projection")
    home = own_mix(st)
    body = {"people": [{"birth_year": THIS - 58, "retire_year": RETIRE, "plan_to_age": 95,
                        "ss_cents": 0, "ss_start_age": 67}],
            "savings_cents": 0, "withdrawal_cents": 10_000_000, "withdrawal_percent": None,
            "sliders": {"stocks": 9.85}}  # fmt: skip
    own_run(st, body)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[1])
        open_view(page, st)
        expect_card(page, info, own_mix(st, stocks=9.85), home)
        assert slider_value(page, "Stocks") == 9.85
        assert alpha(figure_style(page)[0]) == 0
        b.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_c_c_the_marker_lines_are_one_colour_that_shows_in_both_themes(samples, scheme):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0], color_scheme=scheme)
        open_view(page, st)
        set_you_and_spouse(page, THIS + 6, spouse=THIS + 8)
        press_run(page, st)
        strokes = page.evaluate(
            """() => [...document.querySelectorAll('.js-plotly-plot .shapelayer path')]
            .map(p => getComputedStyle(p).stroke)"""
        )
        assert len(strokes) == 3 and len(set(strokes)) == 1  # one colour for all
        line = rgb_of(strokes[0])
        assert line == rgb_of(fr.MARKER_COLOR)
        bg = page.evaluate(
            "() => getComputedStyle(document.querySelector('[data-testid=stApp]')).backgroundColor"
        )
        assert contrast(line, rgb_of(bg)) >= 3, (scheme, line, bg)
        no_error_block(page)
        b.close()


def legend_texts(page):
    """The legend's texts. The hover bubble reuses the class `legendtext` for its rows, so the
    pointer is moved off the chart and only the legend of the info layer is read."""
    page.mouse.move(0, 0)
    page.wait_for_timeout(500)
    return page.locator(".js-plotly-plot .infolayer > .legend .legendtext").all_text_contents()


def hover_at(page, frac):
    plot = page.locator(".js-plotly-plot .nsewdrag").first
    plot.scroll_into_view_if_needed()  # the chart is below the fold at 720 high
    box_ = plot.bounding_box()
    page.mouse.move(box_["x"] + box_["width"] * frac, box_["y"] + box_["height"] * 0.5)
    page.wait_for_timeout(700)
    return page.locator(".js-plotly-plot .hoverlayer text").all_text_contents()


@pytest.mark.parametrize("people", [1, 2])
def test_c_d_the_hover_bubble_shows_the_year_and_three_balances(samples, people):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        if people == 2:
            set_you_and_spouse(page, THIS + 6, spouse=THIS + 8)
        else:
            fill_basics(page)
        press_run(page, st)
        body = posts(st)[-1][1]
        want = own_run(st, body)
        heads = fr.hover_heads(want, body)
        n = len(heads)
        for today in (True, False):
            page.get_by_text(
                "Today's dollars" if today else "Nominal dollars", exact=True
            ).first.click()
            page.wait_for_timeout(1000)
            settled(page)
            data = want["today" if today else "nominal"]
            calls = len(st.calls)
            for frac in (0.25, 0.75):
                texts = " ".join(t.replace("\xa0", " ") for t in hover_at(page, frac))
                idx = next((i for i, h in enumerate(heads) if h in texts), None)
                assert idx is not None, (texts, heads[:3])
                assert abs(idx - frac * (n - 1)) <= 1.5, (frac, idx, n)  # the nearest year
                parts = [heads[idx]] + [
                    f"{label}  {fr.whole_dollars(data[q][idx])}"
                    for q, label in (("p90", "90th percentile"), ("p50", "Median"),
                                     ("p10", "10th percentile"))
                ]  # fmt: skip
                squeezed = re.sub(r"\s+", " ", texts)
                at = 0
                for part in parts:  # all there, in this order
                    at = squeezed.index(re.sub(r"\s+", " ", part), at) + 1
                assert squeezed.count("percentile") == 2 and squeezed.count("Median") == 1
            assert len(st.calls) == calls  # the hover and the toggle made no call at all
            assert sorted(legend_texts(page)) == ["10th to 90th percentile", "Median"]
            no_error_block(page)
        b.close()


# --- task 4.3e: sliders at tenths, a number box beside each --------------------------------------
NAMES = {"stocks": "Stocks", "bonds": "Bonds", "bills": "Cash", "inflation": "Inflation"}


def box_of(page, name):
    return page.get_by_label(f"{name} value", exact=True)


def pair(page, name):
    """(the slider's text, the box's text), both as shown."""
    return f"{slider_value(page, name):.2f}", box_of(page, name).input_value()


def checked(page):
    settled(page)
    no_error_block(page)
    assert page.get_by_text("created with a default value").count() == 0


def type_in(page, name, text):
    f = box_of(page, name)
    f.fill(text)
    f.press("Enter")
    page.wait_for_timeout(900)
    checked(page)


def press_slider(page, name, key, times=1):
    s = page.locator("[data-testid=stSlider]").filter(has_text=name)
    s.locator('input[type="range"]').focus()
    for _ in range(times):
        page.keyboard.press(key)
        page.wait_for_timeout(500)
    page.wait_for_timeout(500)
    checked(page)


def step_button(page, name, which):
    one = page.locator("[data-testid=stNumberInput]").filter(has=box_of(page, name))
    one.locator(f"[data-testid=stNumberInputStep{which}]").click()
    page.wait_for_timeout(900)
    checked(page)


def homes(info):
    return {k: round(info["averages"][k]["compounded"], 2) for k in fr.SLIDER_KEYS}


def tenth_up(h):
    """Where one arrow right lands: the widget snaps (value + 0.1) to the nearest tenth."""
    return round(round(h + 0.1, 1), 2)


def saved_plan(st, sliders):
    body = {"people": [{"birth_year": THIS - 58, "retire_year": RETIRE, "plan_to_age": 95,
                        "ss_cents": 0, "ss_start_age": 67}],
            "savings_cents": 0, "withdrawal_cents": 10_000_000, "withdrawal_percent": None,
            "sliders": sliders}  # fmt: skip
    own_run(st, body)
    return body


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("view", VIEWS, ids=["1280", "1024"])
def test_e_opening_has_four_pairs_at_history_on_one_line_and_fitting(samples, view, scheme):
    st = samples
    info = st.client.get("/projection")
    h = homes(info)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=view, color_scheme=scheme)
        open_view(page, st)
        side = page.locator(CARD_SIDE).bounding_box()
        for k, name in NAMES.items():
            assert pair(page, name) == (f"{h[k]:.2f}", f"{h[k]:.2f}"), k
            label = page.get_by_text(fr.slider_label(k), exact=True)
            assert label.count() == 1
            one = page.locator("[data-testid=stSlider]").filter(has_text=name)
            sl, bx = one.bounding_box(), box_of(page, name).bounding_box()
            lab = label.bounding_box()
            hist = page.get_by_text(fr.history_line(info["averages"][k], info["history_years"]))
            hb = hist.first.bounding_box()
            assert lab["y"] + lab["height"] <= sl["y"] + 4  # the label above the pair
            assert hb["y"] >= max(sl["y"] + sl["height"], bx["y"] + bx["height"]) - 4  # under it
            centre = bx["y"] + bx["height"] / 2
            assert sl["y"] - 4 <= centre <= sl["y"] + sl["height"] + 4  # the slider's line
            assert bx["x"] >= sl["x"] + sl["width"] - 8  # to the right of it
            assert bx["x"] + bx["width"] <= side["x"] + side["width"]  # inside the sidebar
            cut = page.evaluate(
                "(l) => { const e = document.querySelector(`input[aria-label=\"${l}\"]`);"
                " return e.scrollWidth > e.clientWidth; }", f"{name} value")  # fmt: skip
            assert not cut, k  # the box's text is not cut off
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
        assert page.evaluate(  # the sidebar's content (its resize handle sticks out by itself)
            "() => { const e = document.querySelector('[data-testid=stSidebarUserContent]');"
            " return e.scrollWidth <= e.clientWidth + 1; }"
        )
        checked(page)
        b.close()


def test_e_arrows_on_the_slider_move_by_a_tenth_and_the_box_follows(samples):
    st = samples
    h = homes(st.client.get("/projection"))
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[1])
        open_view(page, st)
        for k, name in NAMES.items():
            one = tenth_up(h[k])
            press_slider(page, name, "ArrowRight")
            assert pair(page, name) == (f"{one:.2f}", f"{one:.2f}"), (k, "right")
            press_slider(page, name, "ArrowRight")
            assert pair(page, name) == (f"{one + 0.1:.2f}",) * 2, (k, "right again")
            press_slider(page, name, "ArrowLeft", 3)
            assert pair(page, name) == (f"{one - 0.2:.2f}",) * 2, (k, "three left")
        b.close()


def test_e_a_saved_start_off_the_grid_lands_on_the_nearest_tenth_of_the_step(samples):
    st = samples
    saved_plan(st, {"stocks": 4.37})
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        assert pair(page, "Stocks") == ("4.37", "4.37")
        press_slider(page, "Stocks", "ArrowRight")
        assert pair(page, "Stocks") == ("4.50", "4.50")  # 4.37 + 0.1 snaps to the nearest tenth
        b.close()


def test_e_the_box_sets_the_slider_the_card_and_one_call(samples):
    st = samples
    info = st.client.get("/projection")
    home = own_mix(st)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        calls = len(st.calls)
        type_in(page, "Bonds", "4.5")
        assert pair(page, "Bonds") == ("4.50", "4.50")
        expect_card(page, info, own_mix(st, bonds=4.5), home)
        assert st.calls_to(MIXRET, calls) == 1 and non_get(st, calls) == 0
        type_in(page, "Bonds", "4.37")
        assert pair(page, "Bonds") == ("4.37", "4.37")
        expect_card(page, info, own_mix(st, bonds=4.37), home)
        # the buttons step by a tenth. Streamlit rounds the stepped value to one decimal (the
        # precision of the step), so from 4.37 plus gives 4.50, not 4.47; from a tenth it is exact
        step_button(page, "Bonds", "Up")
        assert pair(page, "Bonds") == ("4.50", "4.50")
        step_button(page, "Bonds", "Down")
        assert pair(page, "Bonds") == ("4.40", "4.40")
        step_button(page, "Bonds", "Down")
        assert pair(page, "Bonds") == ("4.30", "4.30")
        expect_card(page, info, own_mix(st, bonds=4.3), home)
        b.close()


def test_e_an_emptied_box_and_a_value_out_of_range_go_back_to_the_value_in_use(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        type_in(page, "Inflation", "4.37")
        calls = len(st.calls)
        type_in(page, "Inflation", "")
        assert pair(page, "Inflation") == ("4.37", "4.37")
        assert st.calls_to(MIXRET, calls) == 0
        for text in ("25", "-9", "20.01", "-5.01"):
            type_in(page, "Inflation", text)
            assert pair(page, "Inflation") == ("4.37", "4.37"), text
        assert st.calls_to(MIXRET, calls) == 0  # nothing new was asked
        type_in(page, "Inflation", "20")
        assert pair(page, "Inflation") == ("20.00", "20.00")  # the ends are inside the range
        type_in(page, "Inflation", "-5")
        assert pair(page, "Inflation") == ("-5.00", "-5.00")
        b.close()


def test_e_typing_the_history_value_clears_the_difference_and_a_run_sends_what_is_moved(samples):
    st = samples
    info = st.client.get("/projection")
    h = homes(info)
    home = own_mix(st)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        fill_basics(page)
        type_in(page, "Bonds", "6")
        assert card_text(page)[1] is not None
        type_in(page, "Bonds", f"{h['bonds']:.2f}")
        assert card_text(page)[1] is None
        expect_card(page, info, home, home)
        type_in(page, "Inflation", "4.5")
        press_run(page, st)
        body = posts(st)[-1][1]
        assert body["sliders"] == {"inflation": 4.5}
        want = own_run(st, body)
        assert page.get_by_text(fr.projection_headline(want, body)).count() == 1
        b.close()


def test_e_reset_after_moves_by_both_controls_puts_all_four_pairs_back(samples):
    st = samples
    info = st.client.get("/projection")
    h = homes(info)
    home = own_mix(st)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        n = len(posts(st))
        type_in(page, "Stocks", "6.5")
        press_slider(page, "Bonds", "ArrowRight", 3)
        type_in(page, "Cash", "1.25")
        press_slider(page, "Inflation", "ArrowLeft", 2)
        page.get_by_role("button", name="Reset to history").click()
        page.wait_for_timeout(1000)
        checked(page)
        for k, name in NAMES.items():
            assert pair(page, name) == (f"{h[k]:.2f}",) * 2, k
        expect_card(page, info, home, home)
        assert card_text(page)[1] is None and len(posts(st)) == n
        b.close()


def test_e_a_saved_plan_with_two_moved_sliders_fills_both_controls_and_runs_unchanged(samples):
    st = samples
    saved_plan(st, {"stocks": 6.5, "inflation": 4.37})
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        assert pair(page, "Stocks") == ("6.50", "6.50")
        assert pair(page, "Inflation") == ("4.37", "4.37")
        press_run(page, st)
        assert posts(st)[-1][1]["sliders"] == {"stocks": 6.5, "inflation": 4.37}
        b.close()


def test_e_away_to_portfolio_and_back_the_pairs_agree_and_hold_their_values(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        type_in(page, "Stocks", "6.5")
        press_slider(page, "Bonds", "ArrowRight", 2)
        want = {n: pair(page, n) for n in NAMES.values()}
        page.get_by_role("link", name="Portfolio", exact=True).click()
        page.wait_for_timeout(1500)
        page.get_by_role("link", name="Projection", exact=True).click()
        page.get_by_label("Your age").wait_for(timeout=30000)
        settled(page)
        for name, (sl, bx) in want.items():
            assert pair(page, name) == (sl, bx) and sl == bx, name
        checked(page)
        b.close()


def test_e_the_flash_rules_hold_when_the_box_makes_the_change(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        assert alpha(figure_style(page)[0]) == 0  # not on opening
        f = box_of(page, "Stocks")
        f.fill("5")
        f.press("Enter")
        page.wait_for_function(
            """() => { const e = document.querySelector('#mixfig'); if (!e) return false;
            const c = getComputedStyle(e).backgroundColor.match(/[\\d.]+/g);
            return c.length < 4 || parseFloat(c[3]) > 0.5; }""",
            timeout=15000,
            polling="raf",
        )
        bg, fg = figure_style(page)
        assert contrast(rgb_of(fg), rgb_of(bg)) >= 4.5
        settled(page)
        page.wait_for_timeout(2500)
        assert alpha(figure_style(page)[0]) == 0
        calls = len(st.calls)
        box(page, "Your age", 57)  # another box: no flash, no call
        assert st.calls_to(MIXRET, calls) == 0 and alpha(figure_style(page)[0]) == 0
        b.close()


# --- task 4.3f: the table, every year ------------------------------------------------------------
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("view", VIEWS, ids=["1280", "1024"])
def test_f_one_person_every_year_one_age_column_and_the_withdrawn_amount(samples, view, scheme):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=view, color_scheme=scheme)
        open_view(page, st)
        fill_basics(page)
        press_run(page, st)
        body = posts(st)[-1][1]
        want = own_run(st, body)
        n = len(posts(st))
        for today in (True, False):
            page.get_by_text(
                "Today's dollars" if today else "Nominal dollars", exact=True
            ).first.click()
            page.wait_for_timeout(1000)
            no_error_block(page)
            rows = grid_all(page)
            assert rows[0] == HEAD and "Spouse's age" not in rows[0]
            assert rows[1:] == own_rows(want, today)
            years = [int(r[0]) for r in rows[1:]]
            assert years == list(range(want["years"][0], want["years"][-1] + 1))  # every year
            kind = "today" if today else "nominal"
            for r, w in zip(rows[1:], want["withdrawn"][kind], strict=True):
                assert (r[2] == "–") == (int(r[0]) < RETIRE) == (w is None), r
            if today:  # dollars mode, no Social Security: the user's own figure every year
                assert {r[2] for r in rows[1:] if r[2] != "–"} == {"$100,000"}
            assert len(posts(st)) == n  # the toggle made no call
        no_error_block(page)
        # the table has its own height, scrolls inside it, and its last row can be reached
        grid = page.locator("[data-testid=stDataFrame]").first
        assert grid.bounding_box()["height"] == pytest.approx(420, abs=2)
        top, height, shown, wide, narrow = scroll_state(page)
        assert height > shown + 100 and wide <= narrow  # taller than shown; no sideways scroll
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
        b.close()


def test_f_two_people_read_both_ages_in_every_row(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[1])
        open_view(page, st)
        set_you_and_spouse(page, THIS + 6, spouse=THIS + 8)
        press_run(page, st)
        body = posts(st)[-1][1]
        want = own_run(st, body)
        for today in (True, False):
            page.get_by_text(
                "Today's dollars" if today else "Nominal dollars", exact=True
            ).first.click()
            page.wait_for_timeout(1000)
            rows = grid_all(page)
            assert rows[0] == HEAD and rows[1:] == own_rows(want, today)
            assert all(re.fullmatch(r"\d+ / \d+", r[1]) for r in rows[1:])
            assert rows[1][1] == f"{want['ages'][0][0]} / {want['ages'][1][0]}"
        no_error_block(page)
        b.close()


def test_c_e_the_known_limit_is_written_down():
    text = (Path(__file__).parents[1] / "docs/known-limits.md").read_text()
    assert "one year apart" in text and "1024" in text and "labels touch" in text
