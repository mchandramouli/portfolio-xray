"""Task 3.43 browser tests: the one-click Private Equity choice in the Classify modal. Real
engine and web app as two processes on the four samples, no overrides, Chromium at 1280x720,
every engine call counted by the proxy. Expected numbers come from the engine's own answers."""

import json

import pytest
import yaml

import test_ui_fixes_browser as fx
from browser_helpers import (
    click_grid_row,
    no_error_block,
    non_get,
    press_ok,
    stack,
)
from portfolio_xray.bundle import DEFAULT_PATH
from portfolio_xray.ui import frames as fr
from test_ui_browser import SHELLS, playwright_sync
from test_ui_fixes_browser import modal_button, open_classify, open_holding, proxy_box

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

VIEW = {"width": 1280, "height": 720}
NAME = "VANG 500 INDEX TRUST"
PE = "Private Equity"


@pytest.fixture
def counted(tmp_path_factory):
    data = tmp_path_factory.mktemp("pe") / "data"
    with stack(data, env={"PORTFOLIO_BUNDLE": str(DEFAULT_PATH)}, count_calls=True) as st:
        st.drop(*fx.SAMPLES)
        st.client.post("/sync")
        assert fx.wait_run(st)["status"] == "done"
        yield st


def by_class(st) -> dict[str, int]:
    df = fr.exposures_frame(st.client.get("/exposures"))
    return df.groupby("asset_class")["value_cents"].sum().astype(int).to_dict()


def held(st) -> dict:
    return next(u for u in st.client.get("/unclassified") if u["description"] == NAME)


def overrides(st) -> list:
    return yaml.safe_load((st.data / "config" / "overrides.yaml").read_text())["overrides"]


def radio(page, name):
    return page.get_by_role("dialog").get_by_role("radio", name=name, exact=True)


def pick(page, name):
    page.get_by_role("dialog").locator("label").filter(has_text=name).first.click()


def shows_only_private_equity(page):
    d = page.get_by_role("dialog")
    d.get_by_text("Counted whole as Private Equity. Nothing else to enter.").wait_for(timeout=20000)
    assert proxy_box(page).count() == 0
    assert d.locator("[data-testid=stDataFrame]").count() == 0
    assert d.get_by_label("Status").count() == 0
    assert modal_button(page, "Save").count() == 1 and modal_button(page, "Cancel").count() == 1


def shows_rows_editor(page):
    page.get_by_role("dialog").locator("[data-testid=stDataFrame]").first.wait_for(timeout=20000)
    assert radio(page, "Rows").is_checked()


def classify_bodies(st, since=0):
    return [json.loads(b) for m, p, b in st.bodies[since:] if (m, p) == ("POST", "/classify")]


def test_one_click_private_equity_saves_the_rows_entry_and_reopens_as_private_equity(counted):
    st = counted
    row0 = held(st)
    value = row0["value_cents"]
    rows_body = fr.classify_body(row0, "", [{"asset_class": PE, "weight": 1.0}], "confirmed")
    before = by_class(st)
    total = sum(before.values())
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_classify(page, st)
        open_holding(page, st, NAME)
        assert [radio(page, n).count() for n in ("Proxy ticker", "Rows", PE)] == [1, 1, 1]
        pick(page, PE)
        shows_only_private_equity(page)
        pick(page, "Rows")  # the editor as it would have been: empty for a new holding
        shows_rows_editor(page)
        pick(page, PE)
        shows_only_private_equity(page)
        # Cancel sends nothing
        n0 = non_get(st)
        modal_button(page, "Cancel").click()
        page.locator("[role=dialog]").wait_for(state="detached", timeout=20000)
        assert non_get(st) == n0
        open_holding(page, st, NAME)
        pick(page, PE)
        shows_only_private_equity(page)
        modal_button(page, "Save").click()
        page.get_by_role("dialog").get_by_text(f"Classified: {NAME}.", exact=True).wait_for(
            timeout=40000
        )
        press_ok(page)
        sent = classify_bodies(st)
        assert len(sent) == 1 and non_get(st) == n0 + 1  # one POST /classify
        body = sent[0]
        assert body["rows"] == [{"asset_class": PE, "weight": 1.0}]
        assert body["proxy"] is None and body["status"] == "confirmed"
        assert body == rows_body  # matched as today: symbol, else CUSIP, else description
        # the dollars
        after = by_class(st)
        assert after.get(PE, 0) == before.get(PE, 0) + value
        assert after["Unclassified"] == before["Unclassified"] - value
        assert sum(after.values()) == total
        assert NAME not in {u["description"] for u in st.client.get("/unclassified")}
        (entry,) = st.client.get("/classifications")
        assert entry["rows"] == [{"asset_class": PE, "weight": 1.0}] and entry["proxy"] is None
        assert entry["status"] == "confirmed" and entry["value_cents"] == value
        saved = overrides(st)
        assert len(saved) == 1
        # the saved table reads "rows: Private Equity"
        page.get_by_role("tab", name="Classify").click()
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=20000)
        page.wait_for_timeout(1500)
        grid = page.locator("[data-testid='stDataFrame']:visible canvas")
        assert "rows: Private Equity" in " ".join(
            grid.nth(i).evaluate("e => e.textContent") for i in range(grid.count())
        )
        # a click on the saved row opens with Private Equity picked
        click_grid_row(page, "Holding")
        page.get_by_role("dialog").get_by_role("heading", name=NAME, exact=True).wait_for(
            timeout=20000
        )
        assert radio(page, PE).is_checked()
        shows_only_private_equity(page)
        assert modal_button(page, "Remove").count() == 1
        modal_button(page, "Remove").click()
        page.get_by_role("dialog").get_by_text(
            f"Removed the saved classification for {NAME}."
        ).wait_for(timeout=40000)
        press_ok(page)
        no_error_block(page)
        b.close()
    assert st.client.get("/classifications") == []
    assert held(st)["value_cents"] == value  # back in Unclassified at the same value
    assert by_class(st) == before
    # what a Rows save of that one row writes: the same entry
    st.client.post("/classify", rows_body)
    assert overrides(st) == saved


@pytest.mark.parametrize("variant", ["estimate", "sector", "two"])
def test_other_one_row_entries_open_as_rows(counted, variant):
    st = counted
    row = {"asset_class": PE, "weight": 1.0}
    status = "confirmed"
    if variant == "estimate":
        status = "estimate"
    elif variant == "sector":
        row["sector"] = "Technology"
    rows = [row] if variant != "two" else [row, {"asset_class": "Cash", "weight": 1.0}]
    r = held(st)
    st.client.post("/classify", {"cusip": r["cusip"], "symbol": r["symbol"], "description": None
                                 if (r["cusip"] or r["symbol"]) else NAME,
                                 "rows": rows, "status": status})  # fmt: skip
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_classify(page, st)
        page.get_by_role("heading", name="Saved classifications").wait_for(timeout=20000)
        page.wait_for_timeout(1500)
        click_grid_row(page, "Holding")
        page.get_by_role("dialog").get_by_role("heading", name=NAME, exact=True).wait_for(
            timeout=20000
        )
        shows_rows_editor(page)
        assert not radio(page, PE).is_checked()
        b.close()


def test_a_refused_save_says_not_saved_and_private_equity_is_still_picked(counted):
    st = counted
    n0 = non_get(st)
    with playwright_sync.sync_playwright() as p:
        b = p.chromium.launch(executable_path=SHELLS[-1])
        page = b.new_page(viewport=VIEW)
        open_classify(page, st)
        st.refuse["/classify"] = "The database is locked."
        open_holding(page, st, NAME)
        pick(page, PE)
        modal_button(page, "Save").click()
        page.get_by_role("dialog").get_by_text("Not saved: The database is locked.").wait_for(
            timeout=40000
        )
        press_ok_keep_modal(page)
        shows_only_private_equity(page)
        assert radio(page, PE).is_checked()
        assert non_get(st) == n0 + 1
        modal_button(page, "Cancel").click()
        page.locator("[role=dialog]").wait_for(state="detached", timeout=20000)
        assert non_get(st) == n0 + 1
        no_error_block(page)
        b.close()
    assert st.client.get("/classifications") == []


def press_ok_keep_modal(page):
    page.get_by_role("button", name="OK", exact=True).click(timeout=20000)
    no_error_block(page)
