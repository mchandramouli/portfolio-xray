"""Browser tests for task 4.3: the Projection view on the four samples, a real engine and web
app as separate processes, through the counting proxy. Expected numbers come from the test's
own POST /projection/run with the same body, never typed in. The clock is read, not typed."""

import json
import re
import time
from datetime import date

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
    page.get_by_text("of 10,000 simulated futures").wait_for(timeout=60000)
    grid_text(page)  # the table has drawn
    page.locator(".ytitle").wait_for(timeout=20000)  # and so has the chart
    settled(page)
    no_error_block(page)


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
            for k, home in zip(fr.SLIDER_KEYS, (11.85, 4.82, 3.41, 3.11), strict=True):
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
            assert page.get_by_text("of 10,000 simulated futures").count() == 0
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
            assert slider_value(page, "Stocks") == 11.85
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
                t = fr.projection_table(want, body, today)
                assert grid_text(page) == [list(t.columns)] + [
                    [str(v) for v in row] for row in t.itertuples(index=False)
                ]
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
        move_slider(page, "Stocks", 200)  # step 0.01: 200 presses from 11.85
        assert slider_value(page, "Stocks") == 9.85
        page.get_by_text("Inputs changed. Press Run Projection to update.").wait_for(timeout=20000)
        assert page.get_by_text("of 10,000 simulated futures").count() == 1  # the old result
        assert len(posts(st)) == n
        press_run(page, st)
        assert len(posts(st)) == n + 1 and posts(st)[-1][1]["sliders"] == {"stocks": 9.85}
        assert page.get_by_text("Inputs changed").count() == 0
        move_slider(page, "Stocks", 5, "ArrowRight")  # 9.90
        page.get_by_text("Inputs changed").wait_for(timeout=20000)
        page.get_by_role("button", name="Reset to history").click()
        page.wait_for_timeout(800)
        assert slider_value(page, "Stocks") == 11.85 and len(posts(st)) == n + 1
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
        t = fr.projection_table(want, body, True)
        assert "Spouse's age" in t.columns
        assert grid_text(page)[0] == list(t.columns)
        assert page.locator(".xtitle").text_content().strip() == "Your age"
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
        headline = page.get_by_text(re.compile(r"of 10,000 simulated futures")).first.inner_text()
        st.refuse["/projection/run"] = "A test refusal."
        page.get_by_role("button", name="Run Projection").click()
        page.get_by_text("Not run: A test refusal.").wait_for(timeout=20000)
        assert page.get_by_text(headline).count() >= 1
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
        texts = page.locator(".js-plotly-plot .legendtext").all_text_contents()
        assert sorted(texts) == ["10th to 90th percentile", "Median"]  # exactly the two
        no_error_block(page)
        b.close()


@pytest.mark.parametrize("view", VIEWS, ids=["1280", "1024"])
def test_each_slider_steps_one_hundredth_and_comes_back_to_history(samples, view):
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
            home = round(info["averages"][k]["simple"], 2)
            move_slider(page, name, 1, "ArrowRight")
            assert slider_value(page, name) == round(home + 0.01, 2)
            move_slider(page, name, 1, "ArrowLeft")
            assert slider_value(page, name) == home
            assert page.get_by_text("Inputs changed").count() == 0, k
            n = len(posts(st))
            move_slider(page, name, 1, "ArrowRight")
            press_run(page, st)
            assert len(posts(st)) == n + 1
            assert posts(st)[-1][1]["sliders"] == {k: round(home + 0.01, 2)}  # exactly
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
