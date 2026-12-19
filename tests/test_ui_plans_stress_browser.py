"""Browser tests for tasks 4.7 (named plans) and 4.8 (stress tests): the real engine and web app on
the four samples, through the counting proxy. Expected values come from the test's own calls."""

import json
import time

import pytest
from playwright.sync_api import expect

import test_ui_projection_browser as pj
from browser_helpers import no_error_block
from portfolio_xray.ui import frames as fr
from test_ui_browser import SHELLS, playwright_sync
from test_ui_projection_browser import (
    RETIRE,
    THIS,
    VIEWS,
    close_modal,
    dbox,
    dfill,
    dialog,
    fill_basics,
    lines,
    link,
    open_modal,
    open_view,
    press_run,
    save,
    settled,
)

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

samples = pj.samples


def heading(page, text):
    page.get_by_role("heading", name=text, exact=True).wait_for(timeout=30000)
    settled(page)
    no_error_block(page)


def named(st):
    return {p["name"]: p["plan"] for p in st.client.get("/projection")["plans"]}


def paths(st, path, since=0):
    return [json.loads(b) for _, p, b in st.bodies[since:] if p == path]


def page_body(st):
    """The body the page last sent to run (what its plan is)."""
    return pj.posts(st)[-1][1]


def open_button(page):
    """The modal's "Open" (the dropdown has a button of the same name)."""
    return dialog(page).locator("[data-testid=stBaseButton-primary]").filter(has_text="Open")


def open_as(page, st, name):
    """Open the view of a plan saved through the engine: its name is the heading."""
    page.goto(st.url)
    page.get_by_role("link", name="Projection", exact=True).click(timeout=40000)
    heading(page, f"Retirement plan: {name}")
    page.get_by_role("button", name="Run plan").wait_for(timeout=30000)
    settled(page)


def type_name(page, label, text):
    box = page.get_by_label(label, exact=True)
    box.fill(text)
    box.press("Enter")
    settled(page)


def pick(page, label, option):
    dialog(page).get_by_label(label, exact=True).click()
    page.get_by_role("option", name=option, exact=True).click()
    settled(page)
    no_error_block(page)


def test_the_name_of_a_plan_from_first_save_to_deleting_it(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        assert page.locator(".st-key-proj_c_plan").count() == 0  # no saved plan: no link
        save_btn = page.get_by_role("button", name="Save", exact=True)
        assert save_btn.is_disabled()
        fill_basics(page)
        assert save_btn.is_disabled()  # filled in, but no name yet
        type_name(page, "Save this plan as", "Early")
        expect(save_btn).to_be_enabled(timeout=20000)
        n_run, n_all = len(pj.posts(st)), len(st.bodies)
        save_btn.click()
        heading(page, "Retirement plan: Early")
        assert len(pj.posts(st)) == n_run  # nothing ran
        (sent,) = paths(st, "/projection/plans", n_all)
        assert sent["name"] == "Early"
        want = named(st)["Early"]
        assert (
            fr.plan_content(
                fr.form_from_plan(want, THIS), st.client.get("/projection")["averages"], THIS
            )
            == sent["plan"]
        )
        assert page.get_by_label("Save this plan as").count() == 0
        assert page.get_by_role("button", name="Save", exact=True).count() == 0
        assert link(page, "plan").inner_text() == "Change"
        # a change: "(changed)", Save and Save as; Run leaves the named plan alone
        open_modal(page, "savings")
        dfill(page, "Inflation-adjusted annual savings until retirement", 5000)
        save(page)
        heading(page, "Retirement plan: Early (changed)")
        expect(page.get_by_role("button", name="Save", exact=True)).to_be_enabled()
        expect(page.get_by_role("button", name="Save as", exact=True)).to_be_disabled()
        before = named(st)["Early"]
        press_run(page, st)
        assert named(st)["Early"] == before and sent["plan"]["savings_cents"] == 0
        assert st.client.get("/projection")["plan"]["from_plan"] == "Early"
        heading(page, "Retirement plan: Early (changed)")
        # Save writes the change into the plan
        page.get_by_role("button", name="Save", exact=True).click()
        heading(page, "Retirement plan: Early")
        assert named(st)["Early"]["savings_cents"] == 500_000
        # Save as: a copy, the page shows the new name, the old plan stays
        open_modal(page, "savings")
        dfill(page, "Inflation-adjusted annual savings until retirement", 7000)
        save(page)
        type_name(page, "Save as", "Late")
        page.get_by_role("button", name="Save as", exact=True).click()
        heading(page, "Retirement plan: Late")
        assert named(st)["Early"]["savings_cents"] == 500_000
        assert named(st)["Late"]["savings_cents"] == 700_000
        # the modal opens on the page's plan; open "Early" at once, as a run
        open_modal(page, "plan")
        assert dialog(page).get_by_label("Saved plans", exact=True).input_value() == "Late"
        assert open_button(page).is_enabled()
        close_modal(page, "escape")
        open_modal(page, "plan")
        pick(page, "Saved plans", "Early")
        n = len(pj.posts(st))
        open_button(page).click()
        dialog(page).wait_for(state="detached", timeout=60000)
        heading(page, "Retirement plan: Early")
        pj.one_headline(page)
        assert len(pj.posts(st)) == n + 1
        sent = page_body(st)
        assert sent["from_plan"] == "Early" and sent["savings_cents"] == 500_000
        own = pj.own_run(st, sent)
        assert pj.headline(page).first.inner_text() == fr.projection_headline(own, sent)
        assert "You plan to save $5,000 a year" in " ".join(lines(page))
        # delete the plan on the page: it stays, the heading reads Default
        open_modal(page, "plan")
        dialog(page).get_by_text("Yes, delete Early").click()
        dialog(page).get_by_role("button", name="Delete plan").click()
        dialog(page).wait_for(state="detached", timeout=20000)
        heading(page, "Retirement plan: Default")
        assert "Early" not in named(st) and "Late" in named(st)
        assert "You plan to save $5,000 a year" in " ".join(lines(page))
        open_modal(page, "plan")
        dialog(page).get_by_text("Yes, delete Late").click()
        dialog(page).get_by_role("button", name="Delete plan").click()
        dialog(page).wait_for(state="detached", timeout=20000)
        settled(page)
        assert page.locator(".st-key-proj_c_plan").count() == 0
        b.close()


def test_a_plan_that_would_be_lost_needs_the_tick_and_a_refused_save_changes_nothing(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        fill_basics(page)
        type_name(page, "Save this plan as", "Early")
        page.get_by_role("button", name="Save", exact=True).click()
        heading(page, "Retirement plan: Early")
        open_modal(page, "savings")
        dfill(page, "Inflation-adjusted annual savings until retirement", 9000)
        save(page)
        # a refused save: its sentence, the page and the file as they were
        st.refuse["/projection/plans"] = "The database is locked."
        page.get_by_role("button", name="Save", exact=True).click()
        page.get_by_text("Not saved: The database is locked.").wait_for(timeout=20000)
        heading(page, "Retirement plan: Early (changed)")
        assert named(st)["Early"]["savings_cents"] == 0
        st.refuse.clear()
        # opening with unsaved changes: the sentence and the tick
        open_modal(page, "plan")
        dialog(page).get_by_text("Your changes to Early are not saved.").wait_for(timeout=20000)
        n = len(pj.posts(st))
        open_btn = open_button(page)
        assert open_btn.is_disabled()
        dialog(page).get_by_text("Open anyway").click()
        settled(page)
        expect(open_btn).to_be_enabled()
        close_modal(page, "x")  # any other close changes nothing
        heading(page, "Retirement plan: Early (changed)")
        assert len(pj.posts(st)) == n
        open_modal(page, "plan")
        dialog(page).get_by_text("Open anyway").click()
        settled(page)
        open_btn.click()
        dialog(page).wait_for(state="detached", timeout=60000)
        heading(page, "Retirement plan: Early")
        pj.one_headline(page)
        assert page_body(st)["savings_cents"] == 0
        b.close()


def test_an_opened_plan_whose_run_is_refused_shows_its_lines_and_no_result(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        fill_basics(page)
        press_run(page, st)
        type_name(page, "Save this plan as", "Early")
        page.get_by_role("button", name="Save", exact=True).click()
        heading(page, "Retirement plan: Early")
        st.refuse["/projection/run"] = "The engine is busy."
        open_modal(page, "plan")
        open_button(page).click()
        dialog(page).wait_for(state="detached", timeout=60000)
        page.get_by_text("Not run: The engine is busy.").wait_for(timeout=20000)
        settled(page)
        assert pj.headline(page).count() == 0  # the earlier result belonged to another plan
        assert "You plan to retire" in " ".join(lines(page))
        b.close()


def test_a_reload_keeps_the_heading_and_runs_nothing(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        fill_basics(page)
        type_name(page, "Save this plan as", "Early")
        page.get_by_role("button", name="Save", exact=True).click()
        heading(page, "Retirement plan: Early")
        press_run(page, st)
        n = len(pj.posts(st))
        page.goto(st.url)
        page.get_by_role("link", name="Projection", exact=True).click(timeout=40000)
        heading(page, "Retirement plan: Early")
        assert len(pj.posts(st)) == n
        b.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_stress_test_line_modal_run_band_and_headline(samples, scheme):
    st = samples
    info = st.client.get("/projection")
    dep = next(x for x in info["scenarios"] if x["key"] == "depression")
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0], color_scheme=scheme)
        open_view(page, st)
        # no person yet: the box is off and says why
        assert (
            lines(page)[-1] == "Stress test: none." and link(page, "stress").inner_text() == "Set"
        )
        open_modal(page, "stress")
        pick(page, "Stress test", "Great Depression (1929–1932)")
        assert dbox(page, "Starting at your age").is_disabled()
        dialog(page).get_by_text(fr.STRESS_NEEDS_AGE).wait_for(timeout=20000)
        close_modal(page, "escape")
        fill_basics(page)
        assert page.get_by_role("button", name="Run plan").is_enabled()
        open_modal(page, "stress")
        pick(page, "Stress test", "Great Depression (1929–1932)")
        dialog(page).get_by_text(fr.stretch_caption(dep), exact=True).wait_for(timeout=20000)
        dialog(page).get_by_text(fr.STRESS_NOTE).wait_for(timeout=20000)
        assert dbox(page, "Starting at your age").input_value() == str(58 + (RETIRE - THIS))
        dfill(page, "Starting at your age", 200)  # out of range: back to what it was
        assert dbox(page, "Starting at your age").input_value() == str(58 + (RETIRE - THIS))
        dfill(page, "Starting at your age", 62)
        save(page)
        want = fr.stress_sentence({"key": "depression", "age": 62}, info["scenarios"], 58, THIS)
        assert lines(page)[-1] == want and link(page, "stress").inner_text() == "Change"
        assert f"({THIS - 58 + 62})" in want
        t0 = time.monotonic()
        press_run(page, st)
        took = time.monotonic() - t0
        assert took < 60, took
        sent = page_body(st)
        assert sent["scenario"] == {"key": "depression", "age": 62}
        own = pj.own_run(st, sent)
        assert pj.headline(page).first.inner_text() == fr.projection_headline(own, sent)
        text = pj.headline(page).first.inner_text()
        assert "with the Great Depression starting at age 62. Without it: " in text
        s = own["scenario"]
        want_band = [own["years"].index(s["start_year"]), own["years"].index(s["end_year"])]
        shapes = page.evaluate(
            """() => document.querySelector('.js-plotly-plot').layout.shapes
            .filter(s => s.type === 'rect').map(s => [s.x0, s.x1, s.fillcolor])"""
        )
        assert [[a, c] for a, c, _ in shapes] == [want_band]  # one band, at the plan's years
        assert any("Great Depression (1929–1932)" in t for t in pj.legend_texts(page))
        fill = shapes[0][2]  # rgba(...) over the page's own background: seen in both themes
        page_bg = page.evaluate(
            "() => getComputedStyle(document.querySelector('[data-testid=stApp]')).backgroundColor"
        )
        a_ = pj.alpha(fill)
        top, under = pj.rgb_of(fill), pj.rgb_of(page_bg)
        blend = tuple(a_ * x + (1 - a_) * y for x, y in zip(top, under, strict=True))
        assert 0.1 < a_ < 0.6 and pj.contrast(blend, under) >= 1.1, (fill, page_bg)
        # an edit marks the run stale; None and Run: no key, no band
        open_modal(page, "stress")
        pick(page, "Stress test", "None")
        save(page)
        pj.exactly_one(page, fr.INPUTS_CHANGED)
        assert lines(page)[-1] == "Stress test: none."
        press_run(page, st)
        assert "scenario" not in page_body(st)
        assert (
            page.evaluate(
                "() => document.querySelector('.js-plotly-plot').layout.shapes"
                ".filter(s => s.type === 'rect').length"
            )
            == 0
        )
        assert "Without it" not in pj.headline(page).first.inner_text()
        b.close()


def test_a_plan_saved_with_a_stress_test_opens_with_it_and_runs_with_it(samples):
    st = samples
    body = {"people": [{"birth_year": THIS - 58, "retire_year": RETIRE, "plan_to_age": 95,
                        "ss_cents": 0, "ss_start_age": 67}],
            "savings_cents": 0, "withdrawal_cents": 10_000_000,
            "scenario": {"key": "y2022", "age": 70}}  # fmt: skip
    st.client.post("/projection/plans", {"name": "Bad year", "plan": body})
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_as(page, st, "Bad year")
        info = st.client.get("/projection")
        want = fr.stress_sentence({"key": "y2022", "age": 70}, info["scenarios"], 58, THIS)
        assert want == f"Stress test: the year 2022 starting at age 70 ({THIS - 58 + 70})."
        assert lines(page)[-1] == want  # the working copy is the saved plan
        open_modal(page, "plan")
        open_button(page).click()
        dialog(page).wait_for(state="detached", timeout=60000)
        pj.one_headline(page)
        assert page_body(st)["scenario"] == {"key": "y2022", "age": 70}
        assert lines(page)[-1] == want
        b.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_new_modals_are_inside_the_window_as_they_open(samples, scheme):
    st = samples
    body = {"people": [{"birth_year": THIS - 58, "retire_year": RETIRE, "plan_to_age": 95,
                        "ss_cents": 0, "ss_start_age": 67}],
            "savings_cents": 0, "withdrawal_cents": 10_000_000}  # fmt: skip
    st.client.post("/projection/plans", {"name": "Early", "plan": body})
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        for view in VIEWS:
            page = b.new_page(viewport=view, color_scheme=scheme)
            open_as(page, st, "Early")
            for name in ("plan", "stress"):
                open_modal(page, name)
                if name == "stress":
                    pick(page, "Stress test", "Great Depression (1929–1932)")
                m = page.evaluate(pj.FITS)
                assert m["bottom"] <= view["height"] and m["top"] >= 0, (name, view, m)
                assert m["scrolls"] == 0 and m["cut"] == 0 and not m["sideways"], (name, view, m)
                for btn in (
                    dialog(page).get_by_role("button", name="Save", exact=True),
                    open_button(page),
                ):
                    if btn.count():
                        box_ = btn.bounding_box()
                        assert box_["y"] + box_["height"] <= view["height"], name
                close_modal(page, "escape")
            page.close()
        b.close()


def test_a_name_too_long_to_save_shows_the_plan_sentence_and_changes_nothing(samples):
    st = samples
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEWS[0])
        open_view(page, st)
        fill_basics(page)
        type_name(page, "Save this plan as", "x" * 61)
        save_btn = page.get_by_role("button", name="Save", exact=True)
        expect(save_btn).to_be_enabled(timeout=20000)
        save_btn.click()
        page.get_by_text(
            "Not saved: A plan name cannot be empty or longer than sixty characters."
        ).wait_for(timeout=20000)
        heading(page, "Retirement plan: Default")
        assert named(st) == {}
        b.close()
