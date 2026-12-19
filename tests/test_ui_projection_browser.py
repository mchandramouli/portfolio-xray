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


def settled(page):
    """Wait until the script has finished its run (Streamlit's own state), so a line it draws or
    removes is there or gone when the test looks."""
    page.wait_for_function(
        "() => document.querySelector('[data-testid=stApp]')"
        "?.getAttribute('data-test-script-state') === 'notRunning'",
        timeout=60000,
    )


def headline(page):
    return page.locator("[data-testid=stHeading]").filter(has_text="of 10,000 simulated futures")


def exactly_one(page, text, timeout=20000):
    """Wait for a line to be drawn, then assert there is exactly one: a count read before the
    page has finished redrawing sees none."""
    page.get_by_text(text).first.wait_for(timeout=timeout)
    settled(page)
    assert page.get_by_text(text).count() == 1, text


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


MIXRET = "/projection/mix-return"


def own_mix(st, **sliders):
    """The engine's answer, asked directly (not through the counting proxy)."""
    return st.client.get(MIXRET, **sliders)


FIG_STYLE = """() => { const e = document.querySelector('#mixfig'); const s = getComputedStyle(e);
  return [s.backgroundColor, s.color]; }"""


def alpha(css):
    nums = re.findall(r"[\d.]+", css)
    return float(nums[3]) if len(nums) > 3 else 1.0


def figure_style(page):
    return page.evaluate(FIG_STYLE)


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


def open_view(page, st):
    page.goto(st.url)
    page.get_by_role("link", name="Projection", exact=True).click(timeout=40000)
    page.get_by_role("heading", name="Retirement plan: Default", exact=True).wait_for(timeout=30000)
    page.get_by_role("button", name="Run plan").wait_for(timeout=30000)
    settled(page)
    no_error_block(page)


LINKS = {"mix": "proj_c_mix", "people": "proj_c_people", "savings": "proj_c_savings",
         "w": "proj_c_w", "start": "proj_c_start", "stress": "proj_c_stress",
         "plan": "proj_c_plan"}  # fmt: skip


def link(page, name):
    """A line's link ("Change" or "Set"), found by the key the page gave its button."""
    return page.locator(f".st-key-{LINKS[name]} button")


def dialog(page):
    return page.get_by_role("dialog")


def open_modal(page, name):
    link(page, name).click()
    dialog(page).wait_for(timeout=20000)
    settled(page)
    no_error_block(page)


def dbox(page, label):
    return dialog(page).get_by_label(label, exact=True)


def dfill(page, label, value):
    settled(page)  # a modal that is still redrawing can lose the typed value
    f = dbox(page, label)
    f.fill(str(value))
    f.press("Enter")
    page.wait_for_timeout(700)
    settled(page)
    no_error_block(page)


def save(page):
    dialog(page).get_by_role("button", name="Save").click()
    dialog(page).wait_for(state="detached", timeout=20000)
    settled(page)
    no_error_block(page)


def close_modal(page, how):
    """Close a modal any way but Save: Escape, or the X in its corner."""
    if how == "escape":
        page.keyboard.press("Escape")
    else:
        dialog(page).get_by_role("button", name="Close").click()
    dialog(page).wait_for(state="detached", timeout=20000)
    page.wait_for_timeout(500)
    settled(page)
    no_error_block(page)


def lines(page):
    """The plan's sentences as drawn, in order (the fold's bullet list is not one of them)."""
    return page.evaluate(
        """() => [...document.querySelectorAll('[data-testid=stMain] li')]
        .filter(e => !e.closest('[data-testid=stExpander]')).map(e => e.innerText.trim())"""
    )


def fill_basics(page, age=58, retire=RETIRE, withdrawal=100000):
    open_modal(page, "people")
    dfill(page, "Your age", age)
    dfill(page, "Retirement year", retire)
    save(page)
    open_modal(page, "w")
    dfill(page, "Before tax, today's $", withdrawal)
    save(page)


def set_you_and_spouse(page, you_ret, spouse=None):
    open_modal(page, "people")
    dfill(page, "Your age", 58 if spouse else 61)
    dfill(page, "Retirement year", you_ret)
    dfill(page, "Social Security a year (today's $)", 36000)
    if spouse:
        dialog(page).get_by_text("Include a spouse").click()
        dbox(page, "Spouse's age").wait_for(timeout=20000)
        dfill(page, "Spouse's age", 55)
        dfill(page, "Spouse's retirement year", spouse)
        dfill(page, "Spouse's Social Security a year (today's $)", 30000)
        dfill(page, "Spouse's Social Security starts at age", 70)
    save(page)
    open_modal(page, "w")
    dfill(page, "Before tax, today's $", 100000)
    save(page)


def press_run(page, st):
    """Press Run plan and wait for the run itself: the engine's call has been made and answered
    and the result is drawn again. (An old result may already be on the page, so the headline
    alone says nothing.)"""
    n = len(posts(st))
    page.get_by_role("button", name="Run plan").click()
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


def diff_colour(page):
    return page.evaluate(
        """() => { const e = [...document.querySelectorAll('[role=dialog] *')]
        .filter(n => n.children.length === 0 && /vs history$/.test(n.textContent))[0];
        return getComputedStyle(e).color; }"""
    )


def dialog_bg(page):
    return page.evaluate(
        """() => { let e = document.querySelector('[role=dialog]');
        while (e) { const c = getComputedStyle(e).backgroundColor;
          if (!c.endsWith(', 0)') && c !== 'transparent') return c; e = e.parentElement; }
        return 'rgb(255,255,255)'; }"""
    )


def mix_line(st, info, moved=None):
    """Line 2 as the test works it out from its own call to GET /projection/mix-return: two
    sentences, the second on its own line (the bullet's text has a line break between them)."""
    moved = moved or {}
    a = st.client.get("/projection/mix-return", **moved)
    now, then = round(a["compounded"], 2), round(a["history"], 2)
    returns = [k for k in ("stocks", "bonds", "bills") if k in moved]
    vs = f" ({round(now - then, 2) + 0:+.2f} vs history)" if returns else ""
    home = {k: round(info["averages"][k]["compounded"], 2) for k in info["averages"]}
    infl = moved.get("inflation", home["inflation"])
    m = info["mix"]
    shares = (
        f"Stocks {round(m['stocks'] * 100)}% · Bonds {round(m['bonds'] * 100)}% · "
        f"Cash {round(m['bills'] * 100)}%"
    )
    label = "Your assumed returns" if returns else "Historical returns"
    used = ", ".join(
        f"{n} {moved.get(k, home[k]):.2f}%"
        for n, k in (("Stocks", "stocks"), ("Bonds", "bonds"), ("Cash", "bills"))
    )
    return (
        f"Your mix ({shares}) compounds at {now:.2f}% a year{vs}, "
        f"{a['after_inflation']:.2f}% after inflation of {infl:.2f}%.\n{label}: {used}."
    )


def small_line(info, a, infl):
    """The assumptions window's small line, from the test's own numbers."""
    m = info["mix"]
    shares = (
        f"Stocks {round(m['stocks'] * 100)}% · Bonds {round(m['bonds'] * 100)}% · "
        f"Cash {round(m['bills'] * 100)}%"
    )
    return f"Your mix ({shares}), {a['after_inflation']:.2f}% after inflation of {infl:.2f}%."


def start_line(info):
    return (
        f"Starting balance {fr.fmt_money(info['start_cents'])}. "
        "All open accounts, as of your latest statements."
    )


def fig_text(page):
    return dialog(page).locator("#mixfig").inner_text().strip()


def wait_flash(page):
    """Wait until the figure's background is yellow (it fades within two seconds)."""
    page.wait_for_function(
        """() => { const e = document.querySelector('#mixfig'); if (!e) return false;
        const c = getComputedStyle(e).backgroundColor.match(/[\\d.]+/g);
        return c.length < 4 || parseFloat(c[3]) > 0.5; }""",
        timeout=15000,
        polling="raf",
    )


def saved_plan(st, sliders=None, **over):
    body = {"people": [{"birth_year": THIS - 58, "retire_year": RETIRE, "plan_to_age": 95,
                        "ss_cents": 0, "ss_start_age": 67}],
            "savings_cents": 0, "withdrawal_cents": 10_000_000, "withdrawal_percent": None,
            "sliders": sliders or {}} | over  # fmt: skip
    own_run(st, body)
    return body


# --- task 4.4: the plan in sentences, each changed in a modal -----------------------------------
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("view", VIEWS, ids=["1280", "1024"])
def test_the_first_time_shows_six_lines_no_sidebar_and_a_disabled_run(samples, view, scheme):
    st = samples
    info = st.client.get("/projection")
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=view, color_scheme=scheme)
        before = len(st.calls)
        open_view(page, st)
        assert page.locator("[data-testid=stSidebar]").count() == 0  # nothing in the sidebar
        assert page.locator("[data-testid=stSlider]").count() == 0
        assert page.get_by_role("link", name="Projection", exact=True).count() == 1
        assert lines(page) == [
            start_line(info),
            mix_line(st, info),
            "Set your retirement, and optionally your spouse's.",
            "You plan to save $0 a year until retirement starts.",
            "Set your withdrawal needs.",
            "Stress test: none.",
        ]
        keys = ("mix", "people", "savings", "w", "stress")
        assert [link(page, k).inner_text() for k in keys] == [
            "Change", "Set", "Change", "Set", "Set",
        ]  # fmt: skip
        assert page.get_by_role("button", name="Run plan").is_disabled()
        assert page.get_by_text("Set the lines marked above to run the plan.").count() == 1
        assert page.get_by_text("Inputs changed").count() == 0
        assert non_get(st, before) == 0
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
        b.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_line_2_is_two_sentences_the_second_on_its_own_line_and_change_stays_on_the_row(
    samples, scheme
):
    st = samples
    info = st.client.get("/projection")
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        for view in VIEWS:
            page = b.new_page(viewport=view, color_scheme=scheme)
            open_view(page, st)
            assert lines(page)[1] == mix_line(st, info)
            geo = page.evaluate(
                """() => { const li = [...document.querySelectorAll('[data-testid=stMain] li')]
                .filter(e => !e.closest('[data-testid=stExpander]'))[1];
                const rects = [];
                const w = document.createTreeWalker(li, NodeFilter.SHOW_TEXT);
                for (let n = w.nextNode(); n; n = w.nextNode()) {
                  const r = document.createRange(); r.selectNodeContents(n);
                  for (const q of r.getClientRects()) rects.push([q.top, q.bottom]);
                }
                const link = document.querySelector('.st-key-proj_c_mix button')
                  .getBoundingClientRect();
                const row = li.getBoundingClientRect();
                return {rects, link: [link.top, link.bottom], row: [row.top, row.bottom],
                        sideways: document.documentElement.scrollWidth > innerWidth}; }"""
            )
            first, last = geo["rects"][0], geo["rects"][-1]
            assert last[0] >= first[1] - 1, geo  # the second sentence's top is below the first's
            middle = (geo["link"][0] + geo["link"][1]) / 2
            assert geo["row"][0] - 2 <= middle <= geo["row"][1] + 2, geo  # "Change" on the row
            assert not geo["sideways"]
            no_error_block(page)
            page.close()
        b.close()


def test_a_modal_opens_with_the_plans_values_and_any_other_close_changes_nothing(samples):
    st = samples
    saved_plan(st, {"stocks": 8.0})
    cases = [
        ("people", "Your age", "58", "40"),
        ("savings", "Inflation-adjusted annual savings until retirement", "0", "5000"),
        ("w", "Before tax, today's $", "100000", "1"),
        ("mix", "Stocks: compounded yearly return", "8.00", "3"),
    ]
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        assert page.get_by_text("Press Run plan to see the result.").count() == 1
        press_run(page, st)
        shown = lines(page)
        n = len(posts(st))
        after_run = len(st.calls)
        for name, label, value, typed in cases:
            for how in ("escape", "x"):
                open_modal(page, name)
                assert dbox(page, label).input_value() == value, (name, how)  # the plan's value
                dfill(page, label, typed)
                close_modal(page, how)
                assert lines(page) == shown, (name, how)
                assert page.get_by_text("Inputs changed").count() == 0, (name, how)
        assert len(posts(st)) == n and non_get(st, after_run) == 0  # nothing was sent
        b.close()


def test_you_and_your_spouse_one_person_two_and_the_spouse_unticked_again(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        open_modal(page, "people")
        assert dialog(page).get_by_role("button", name="Save").is_disabled()  # age is empty
        dfill(page, "Your age", 54)
        assert dialog(page).get_by_role("button", name="Save").is_disabled()  # no year yet
        dfill(page, "Retirement year", THIS + 1)
        dfill(page, "Plan to age", 100)
        dfill(page, "Social Security a year (today's $)", 36000)
        save(page)
        one = (
            f"Your age is 54. You plan to retire in {THIS + 1}. "
            "Plan to age 100 with Social Security of $36,000 a year from age 67."
        )
        assert lines(page)[2] == one
        assert link(page, "people").inner_text() == "Change"
        # a spouse, already retired and with no Social Security
        open_modal(page, "people")
        dialog(page).get_by_text("Include a spouse").click()
        dbox(page, "Spouse's age").wait_for(timeout=20000)
        assert dialog(page).get_by_role("button", name="Save").is_disabled()  # spouse's age empty
        dfill(page, "Spouse's age", 52)
        dfill(page, "Spouse's retirement year", THIS - 1)
        dfill(page, "Spouse's plan to age", 100)
        save(page)
        two = one + " Your spouse is 52. Already retired. Plan to age 100 with no Social Security."
        assert lines(page)[2] == two
        # a spouse still to retire, with Social Security
        open_modal(page, "people")
        dfill(page, "Spouse's retirement year", THIS + 3)
        dfill(page, "Spouse's Social Security a year (today's $)", 20000)
        dfill(page, "Spouse's Social Security starts at age", 65)
        save(page)
        assert lines(page)[2] == one + (
            f" Your spouse is 52. Plans to retire in {THIS + 3}. "
            "Plan to age 100 with Social Security of $20,000 a year from age 65."
        )
        # the spouse's boxes hold what was typed while the tick is off and on again inside
        open_modal(page, "people")
        dialog(page).get_by_text("Include a spouse").click()
        dbox(page, "Spouse's age").wait_for(state="detached", timeout=20000)
        dialog(page).get_by_text("Include a spouse").click()
        dbox(page, "Spouse's age").wait_for(timeout=20000)
        assert dbox(page, "Spouse's age").input_value() == "52"
        assert dbox(page, "Spouse's Social Security starts at age").input_value() == "65"
        dialog(page).get_by_text("Include a spouse").click()  # untick, and save one person
        dbox(page, "Spouse's age").wait_for(state="detached", timeout=20000)
        save(page)
        assert lines(page)[2] == one
        no_error_block(page)
        b.close()


def test_the_withdrawal_in_both_kinds_and_the_switch_inside_the_modal(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        open_modal(page, "w")
        assert dialog(page).get_by_role("button", name="Save").is_disabled()  # the box is empty
        dfill(page, "Before tax, today's $", 300000)
        dialog(page).get_by_text("Percent of the balance at retirement").click()
        page.wait_for_timeout(800)
        assert dialog(page).get_by_role("button", name="Save").is_disabled()  # its box is empty
        dfill(page, "Percent", 2.5)
        dialog(page).get_by_text("Dollars a year", exact=True).click()
        page.wait_for_timeout(800)
        assert dbox(page, "Before tax, today's $").input_value() == "300000"  # kept
        dialog(page).get_by_text("Percent of the balance at retirement").click()
        page.wait_for_timeout(800)
        assert float(dbox(page, "Percent").input_value()) == 2.5  # kept
        save(page)
        assert lines(page)[4] == (
            "You want to withdraw 2.5% of the balance at the start of retirement, "
            "rising with inflation after that."
        )
        open_modal(page, "w")
        assert dialog(page).get_by_text("Percent of the balance at retirement").count() >= 1
        assert float(dbox(page, "Percent").input_value()) == 2.5  # opens with the plan's value
        dialog(page).get_by_text("Dollars a year", exact=True).click()
        page.wait_for_timeout(800)
        dfill(page, "Before tax, today's $", 300000)
        save(page)
        assert (
            lines(page)[4]
            == "You want to withdraw $300,000 a year, in today's dollars, before tax."
        )
        open_modal(page, "savings")
        dfill(page, "Inflation-adjusted annual savings until retirement", 25000)
        save(page)
        assert lines(page)[3] == "You plan to save $25,000 a year until retirement starts."
        no_error_block(page)
        b.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_assumptions_modal_follows_the_boxes_flashes_on_a_change_and_saves_to_line_2(
    samples, scheme
):
    st = samples
    info = st.client.get("/projection")
    home = st.client.get("/projection/mix-return")
    h = {k: round(info["averages"][k]["compounded"], 2) for k in fr.SLIDER_KEYS}
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0], color_scheme=scheme)
        open_view(page, st)
        at_history = lines(page)[1]
        calls = len(st.calls)
        open_modal(page, "mix")
        assert st.calls_to(MIXRET, calls) == 0  # the page's own answer is reused
        assert fig_text(page) == f"{round(home['compounded'], 2):.2f}%"
        assert alpha(figure_style(page)[0]) == 0  # no flash on opening
        assert dialog(page).get_by_text("Your mix: compounded yearly return").count() == 1
        for k in fr.SLIDER_KEYS:
            assert dbox(page, fr.slider_label(k)).input_value() == f"{h[k]:.2f}"
            line = fr.history_line(info["averages"][k], info["history_years"])
            assert dialog(page).get_by_text(line).count() == 1
        # stocks 8: one call, the figure and the red difference, a flash, the page behind as it was
        calls = len(st.calls)
        f = dbox(page, fr.slider_label("stocks"))
        f.fill("8")
        f.press("Enter")
        wait_flash(page)
        bg, fg = figure_style(page)
        assert contrast(rgb_of(fg), rgb_of(bg)) >= 4.5
        settled(page)
        assert st.calls_to(MIXRET, calls) == 1 and non_get(st, calls) == 0
        ans = st.client.get(MIXRET, stocks=8.0)
        now, then = round(ans["compounded"], 2), round(home["compounded"], 2)
        assert fig_text(page) == f"{now:.2f}%"
        diff = dialog(page).get_by_text(re.compile(r"vs history$"))
        assert diff.inner_text().strip() == f"{now - then:+.2f} vs history" and now < then
        red = rgb_of(diff_colour(page))
        assert contrast(red, rgb_of(dialog_bg(page))) >= 3 and red[0] > red[1] and red[0] > red[2]
        page.wait_for_timeout(2500)
        assert alpha(figure_style(page)[0]) == 0  # clear again
        assert lines(page)[1] == at_history  # the line behind has not changed
        # inflation typed: the figure does not flash, the after-inflation text changes
        calls = len(st.calls)
        dfill(page, fr.slider_label("inflation"), 4.5)
        assert alpha(figure_style(page)[0]) == 0
        a2 = st.client.get(MIXRET, stocks=8.0, inflation=4.5)
        assert st.calls_to(MIXRET, calls) == 1
        assert fig_text(page) == f"{round(a2['compounded'], 2):.2f}%"
        want_small = small_line(info, a2, 4.5)
        assert dialog(page).get_by_text(want_small).count() == 1
        # plus and minus step by a tenth and land on a tenth: Streamlit rounds the stepped value to
        # one decimal, so from 4.53 plus gives 4.60 and minus gives 4.40
        bonds = fr.slider_label("bonds")
        row = (
            dialog(page)
            .locator("[data-testid=stNumberInput]")
            .filter(has=page.get_by_label(bonds, exact=True))
        )
        row.locator("[data-testid=stNumberInputStepUp]").click()
        page.wait_for_timeout(900)
        up = dbox(page, bonds).input_value()
        dfill(page, bonds, f"{h['bonds']:.2f}")
        row.locator("[data-testid=stNumberInputStepDown]").click()
        page.wait_for_timeout(900)
        down = dbox(page, bonds).input_value()
        assert (up, down) == ("4.60", "4.40"), (up, down)  # one decimal, as in 4.3e
        dfill(page, bonds, f"{h['bonds']:.2f}")
        # an emptied box and 25 go back to the value in use, with no call
        calls = len(st.calls)
        for text in ("", "25", "-9"):
            dfill(page, fr.slider_label("stocks"), text)
            assert dbox(page, fr.slider_label("stocks")).input_value() == "8.00", text
        assert st.calls_to(MIXRET, calls) == 0
        # Reset to history puts four boxes back and the figure at history
        dialog(page).get_by_role("button", name="Reset to history").click()
        page.wait_for_timeout(1200)
        settled(page)
        for k in fr.SLIDER_KEYS:
            assert dbox(page, fr.slider_label(k)).input_value() == f"{h[k]:.2f}"
        assert fig_text(page) == f"{round(home['compounded'], 2):.2f}%"
        assert dialog(page).get_by_text(re.compile(r"vs history$")).count() == 0
        close_modal(page, "escape")  # not saved
        assert lines(page)[1] == at_history
        # Save after typing puts the moved values in line 2
        open_modal(page, "mix")
        assert dbox(page, fr.slider_label("stocks")).input_value() == f"{h['stocks']:.2f}"
        dfill(page, fr.slider_label("stocks"), 8)
        dfill(page, fr.slider_label("inflation"), 4.5)
        save(page)
        assert lines(page)[1] == mix_line(st, info, {"stocks": 8.0, "inflation": 4.5})
        open_modal(page, "mix")  # and it opens with them
        assert dbox(page, fr.slider_label("stocks")).input_value() == "8.00"
        assert dbox(page, fr.slider_label("inflation")).input_value() == "4.50"
        b.close()


def test_a_run_sends_the_plan_and_only_what_is_moved_and_the_answer_is_the_engines(samples):
    st = samples
    info = st.client.get("/projection")
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        fill_basics(page)
        assert page.get_by_role("button", name="Run plan").is_enabled()
        assert not posts(st)  # nothing ran on opening or on a Save
        press_run(page, st)
        body = posts(st)[-1][1]
        assert body["sliders"] == {} and body["withdrawal_cents"] == 10_000_000
        assert body["people"][0]["birth_year"] == THIS - 58
        want = own_run(st, body)
        assert page.get_by_text(fr.projection_headline(want, body)).count() == 1
        assert grid_all(page) == [HEAD, *own_rows(want, True)]
        # an assumption saved after a run: the old result stays, with "Inputs changed"
        open_modal(page, "mix")
        dfill(page, fr.slider_label("stocks"), 8)
        dfill(page, fr.slider_label("inflation"), 4.5)
        save(page)
        exactly_one(page, "Inputs changed. Press Run plan to update.")
        assert page.get_by_text(fr.projection_headline(want, body)).count() == 1
        assert lines(page)[1] == mix_line(st, info, {"stocks": 8.0, "inflation": 4.5})
        press_run(page, st)
        body2 = posts(st)[-1][1]
        assert body2["sliders"] == {"stocks": 8.0, "inflation": 4.5}  # exactly those two
        assert page.get_by_text("Inputs changed").count() == 0
        want2 = own_run(st, body2)
        assert page.get_by_text(fr.projection_headline(want2, body2)).count() == 1
        assert grid_all(page) == [HEAD, *own_rows(want2, True)]
        # a Save of unchanged values does not show it
        open_modal(page, "savings")
        save(page)
        open_modal(page, "w")
        save(page)
        assert page.get_by_text("Inputs changed").count() == 0
        # a changed value does, and a run clears it
        open_modal(page, "savings")
        dfill(page, "Inflation-adjusted annual savings until retirement", 1000)
        save(page)
        exactly_one(page, "Inputs changed. Press Run plan to update.")
        press_run(page, st)
        assert page.get_by_text("Inputs changed").count() == 0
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
        open_modal(page, "people")
        dfill(page, "Plan to age", 50)  # already passed at 58
        save(page)
        page.get_by_role("button", name="Run plan").click()
        page.get_by_text(
            "Not run: The plan ends before this year; raise the plan-to age."
        ).wait_for(timeout=20000)
        page.get_by_text(headline_text).first.wait_for(timeout=20000)  # the last result is kept
        exactly_one(page, "Inputs changed. Press Run plan to update.")
        no_error_block(page)
        b.close()


def test_a_passed_plan_to_age_with_a_spouse_is_refused_and_nothing_is_saved(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        set_you_and_spouse(page, RETIRE, spouse=RETIRE)
        press_run(page, st)
        one_headline(page)
        headline_text = headline(page).first.inner_text()
        saved = st.client.get("/projection")["plan"]
        open_modal(page, "people")
        dfill(page, "Plan to age", 50)  # you are 58; the spouse still plans to a later age
        save(page)
        page.get_by_role("button", name="Run plan").click()
        page.get_by_text(
            "Not run: A plan-to age cannot be below that person's age this year."
        ).wait_for(timeout=20000)
        page.get_by_text(headline_text).first.wait_for(timeout=20000)
        settled(page)
        assert st.client.get("/projection")["plan"] == saved
        no_error_block(page)
        b.close()


def test_the_spouse_the_percent_and_the_chart_markers_through_the_modals(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        open_modal(page, "people")
        dfill(page, "Your age", 58)
        dfill(page, "Retirement year", RETIRE)
        dfill(page, "Social Security a year (today's $)", 36000)
        dialog(page).get_by_text("Include a spouse").click()
        dbox(page, "Spouse's age").wait_for(timeout=20000)
        dfill(page, "Spouse's age", 55)
        dfill(page, "Spouse's retirement year", RETIRE + 2)
        dfill(page, "Spouse's Social Security a year (today's $)", 30000)
        save(page)
        open_modal(page, "w")
        dialog(page).get_by_text("Percent of the balance at retirement").click()
        page.wait_for_timeout(800)
        dfill(page, "Percent", 4)
        save(page)
        press_run(page, st)
        body = posts(st)[-1][1]
        assert body["withdrawal_percent"] == 4 and body["withdrawal_cents"] is None
        assert len(body["people"]) == 2
        sp = body["people"][1]
        assert (sp["birth_year"], sp["retire_year"], sp["ss_cents"]) == (
            THIS - 55, RETIRE + 2, 3_000_000,
        )  # fmt: skip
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


def test_a_reload_fills_the_lines_from_the_saved_plan_and_runs_nothing(samples):
    st = samples
    info = st.client.get("/projection")
    body = saved_plan(st, {"stocks": 9.0}, savings_cents=2_500_000, withdrawal_cents=None,
                      withdrawal_percent=4.5)  # fmt: skip
    n = len(posts(st))
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        before = len(st.calls)
        open_view(page, st)
        assert lines(page) == [
            start_line(info),
            mix_line(st, info, {"stocks": 9.0}),
            f"Your age is 58. You plan to retire in {RETIRE}. "
            "Plan to age 95 with no Social Security.",
            "You plan to save $25,000 a year until retirement starts.",
            "You want to withdraw 4.5% of the balance at the start of retirement, "
            "rising with inflation after that.",
            "Stress test: none.",
        ]
        assert page.get_by_text("Press Run plan to see the result.").count() == 1
        assert page.get_by_role("button", name="Run plan").is_enabled()
        assert non_get(st, before) == 0 and len(posts(st)) == n  # nothing ran
        assert body["withdrawal_percent"] == 4.5
        b.close()


def test_away_to_portfolio_and_back_an_unrun_change_holds_and_neither_has_a_sidebar(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        fill_basics(page)
        open_modal(page, "savings")
        dfill(page, "Inflation-adjusted annual savings until retirement", 25000)
        save(page)
        open_modal(page, "mix")
        dfill(page, fr.slider_label("bonds"), 5)
        save(page)
        before = lines(page)
        page.get_by_role("link", name="Portfolio", exact=True).click()
        page.get_by_text("Included:").first.wait_for(timeout=30000)
        assert page.locator("[data-testid=stSidebar]").count() == 0  # since 4.5 none has one
        page.get_by_role("link", name="Projection", exact=True).click()
        page.get_by_role("button", name="Run plan").wait_for(timeout=30000)
        settled(page)
        assert lines(page) == before
        assert page.locator("[data-testid=stSidebar]").count() == 0
        open_modal(page, "mix")
        assert dbox(page, fr.slider_label("bonds")).input_value() == "5.00"
        b.close()


def test_one_bad_entry_warns_then_the_first_time_lines_and_a_run_replaces_it(samples):
    st = samples
    (st.data / "config" / "projection.yaml").write_text("plans:\n- {}\n")
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        page.get_by_text("The saved plan could not be read; your next run replaces it.").wait_for(
            timeout=20000
        )
        assert lines(page)[2] == "Set your retirement, and optionally your spouse's."
        assert lines(page)[4] == "Set your withdrawal needs."
        fill_basics(page)
        press_run(page, st)
        assert st.client.get("/projection")["plan_problem"] is None
        b.close()


def test_two_entries_show_the_engines_sentence_and_no_lines(samples):
    st = samples
    (st.data / "config" / "projection.yaml").write_text("plans: [{}, {}]\n")
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        page.goto(st.url)
        page.get_by_role("link", name="Projection", exact=True).click(timeout=40000)
        page.get_by_text("The projection file holds more than one working plan").wait_for(
            timeout=20000
        )
        assert page.get_by_role("button", name="Run plan").count() == 0
        assert lines(page) == []
        no_error_block(page)
        b.close()


FITS = """() => {
  const d = document.querySelector('[role=dialog]'), r = d.getBoundingClientRect();
  const scrolls = [d, ...d.querySelectorAll('*')].filter(e => {
    const o = getComputedStyle(e);
    return (e.scrollHeight > e.clientHeight + 1 && /auto|scroll/.test(o.overflowY)) ||
           (e.scrollWidth > e.clientWidth + 1 && /auto|scroll/.test(o.overflowX));
  }).length;
  const cut = [...d.querySelectorAll('input, [data-testid=stNumberInputStepUp], ' +
    '[data-testid=stNumberInputStepDown]')].filter(e => {
    const b = e.getBoundingClientRect();
    return b.left < r.left - 1 || b.right > r.right + 1 || b.bottom > innerHeight;
  }).length;
  return {bottom: r.bottom, top: r.top, scrolls, cut, inner: innerHeight,
          sideways: document.documentElement.scrollWidth > innerWidth,
          st: [d, ...d.querySelectorAll('*')]
              .filter(e => /auto|scroll/.test(getComputedStyle(e).overflowY))
              .map(e => e.scrollTop).reduce((a, b) => a + b, 0)};
}"""


def assert_fits(page, name, view):
    m = page.evaluate(FITS)
    where = (name, view, m)
    assert m["bottom"] <= view["height"] and m["top"] >= 0, where
    assert m["scrolls"] == 0 and m["st"] == 0 and m["cut"] == 0 and not m["sideways"], where
    for label in ("Save", "Reset to history"):
        btn = dialog(page).get_by_role("button", name=label, exact=True)
        if btn.count():
            box_ = btn.bounding_box()
            assert 0 <= box_["y"] and box_["y"] + box_["height"] <= view["height"], (name, label)
    if name == "mix":
        assert dialog(page).locator("[data-testid=stNumberInputStepUp]").count() == 4


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_modals_save_is_in_view_as_it_opens_at_both_sizes_with_no_scrolling(samples, scheme):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        for view in VIEWS:
            page = b.new_page(viewport=view, color_scheme=scheme)
            open_view(page, st)
            for name in ("people", "savings", "w", "mix"):
                open_modal(page, name)
                if name == "people":  # the tallest: a spouse ticked, measured as it grows
                    dialog(page).get_by_text("Include a spouse").click()
                    dbox(page, "Spouse's age").wait_for(timeout=20000)
                settled(page)
                no_error_block(page)
                assert_fits(page, name, view)
                close_modal(page, "escape")
            page.close()
        b.close()


def test_the_link_is_after_portfolio_and_absent_with_no_data(tmp_path):
    with stack(tmp_path / "data") as st:
        with playwright_sync.sync_playwright() as p:
            b = p.chromium.launch(executable_path=SHELLS[-1])
            page = b.new_page(viewport=VIEWS[0])
            page.goto(st.url)
            page.get_by_role("button", name="Start importing", exact=True).wait_for(timeout=40000)
            assert page.get_by_role("link", name="Projection", exact=True).count() == 0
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
