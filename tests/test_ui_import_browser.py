"""Browser tests for task 3.37: the Import view and its status panel, Account settings (the two
dates and "Mark as closed"), a statement for a closed account, the Classify header tests and the
Sectors table keeping its open sector. Real engine and web app as separate processes; skipped
when no Chromium is installed. Expected numbers are computed from the engine's own answers."""

import pytest

import test_ui_fixes_browser as fx
from browser_helpers import open_last_import, stack
from portfolio_xray.ui import frames as fr
from test_ui_browser import SHELLS, playwright_sync
from test_ui_firstrun_browser import FAKE_CONTACT, truncated  # noqa: F401
from test_ui_pages_browser import link, new_page, total
from test_ui_processing_browser import FID, WFR, B

pytestmark = pytest.mark.skipif(not SHELLS, reason="no Chromium installed for Playwright")

samples = fx.samples
WSC = B / "wealthscape/Portfolio_Positions_Nov-29-2026_910PMET.csv"


def run_to_end(st, timeout: int = 120) -> None:
    assert st.client.post("/sync")["started"]
    fx.wait_run(st, timeout)


def facts(st) -> dict:
    """What the panel should say, from the engine's own answers."""
    accounts = st.client.get("/review/accounts")
    uncl = sum(r["value_cents"] for r in st.client.get("/coverage/unclassified"))
    whole = total(st)
    c = st.client.state()["counts"]
    return {
        "untyped": sum(1 for a in accounts if not a["account_type"]), "accounts": len(accounts),
        "uncl": uncl, "whole": whole, "holdings": c["current_positions"],
        "current_accounts": c["current_snapshots"],
    }  # fmt: skip


def type_all(st, kind="taxable") -> None:
    for a in st.client.get("/review/accounts"):
        st.client.post(f"/accounts/{a['account_key']}/type", {"account_type": kind})


def test_the_menu_says_import_the_panel_is_computed_from_the_engine_and_classify_opens_its_tab(
    samples,
):
    st, f = samples, facts(samples)
    assert f["untyped"] and f["uncl"] > 0  # the samples with no overrides
    with playwright_sync.sync_playwright() as p:
        b, page = new_page(p)
        page.goto(st.url)
        page.get_by_role("button", name="Start importing", exact=True).wait_for(timeout=40000)
        assert link(page, "Import").count() == 1 and link(page, "Processing").count() == 0
        page.get_by_role("heading", name="Import", exact=True).wait_for(timeout=20000)
        body = page.inner_text("body")
        assert "Processing" not in body  # no page text says it
        # a reload shows the panel with no run: parts (2) (3) (4) (5), no (1)
        panel = page.locator(".st-key-import_status")
        panel.wait_for(timeout=20000)
        text = panel.inner_text()
        assert f"{f['untyped']} of {f['accounts']} accounts have no type." in text
        want = f"{fr.pct(f['uncl'], f['whole'])} of your portfolio ({fr.fmt_money(f['uncl'])})"
        assert want + " is Unclassified." in text
        assert "Setting a type lets you view accounts together" in text
        assert "Classifying these holdings makes every view more accurate." in text
        assert "You can do both later, in Account settings and on the Classify tab." in text
        assert "held for review" not in text
        assert "Nothing needs your attention" not in text
        first = page.get_by_role("button", name="Set account types")
        assert "primary" in first.get_attribute("data-testid")
        assert "primary" not in page.get_by_role("button", name="Go to Portfolio").get_attribute(
            "data-testid"
        )
        order = [t.strip() for t in panel.locator("button").all_inner_texts()]
        assert order == ["Set account types", "Classify holdings", "Go to Portfolio"]
        page.get_by_role("button", name="Classify holdings").click()
        page.get_by_text("Click a row to classify that holding.").wait_for(timeout=40000)
        assert page.get_by_role("tab", name="Classify").get_attribute("aria-selected") == "true"
        b.close()


def test_a_run_folds_the_bars_into_a_closed_expander_and_a_panel_with_nothing_to_do_says_so(
    tmp_path,
):
    with stack(tmp_path / "data") as st:
        st.drop(WFR)  # one file whose holdings are all classified (the shipped bundle is off)
        with playwright_sync.sync_playwright() as p:
            b, page = new_page(p)
            page.goto(st.url)
            page.get_by_role("button", name="Start importing", exact=True).click()
            head = page.get_by_text("Last import: details", exact=True)
            head.wait_for(timeout=120000)
            assert not page.get_by_text("What changed").is_visible()  # closed
            assert page.locator("[data-testid=stProgress]:visible").count() == 0
            open_last_import(page)
            assert page.locator("[data-testid=stProgress]:visible").count() == 1
            b.close()
        type_all(st)
        f = facts(st)
        if f["uncl"]:  # the panel offers Classify holdings first: the test needs a clean set
            pytest.skip("this sample has Unclassified holdings with the lookups off")
        with playwright_sync.sync_playwright() as p:
            b, page = new_page(p)
            page.goto(st.url)
            panel = page.locator(".st-key-import_status")
            panel.wait_for(timeout=30000)
            line = (
                f"{f['holdings']:,} holdings in {f['current_accounts']} account"
                f"{'' if f['current_accounts'] == 1 else 's'} "
                f"{'is' if f['holdings'] == 1 else 'are'} imported. Nothing needs your attention."
            )
            assert line in panel.inner_text()
            go = page.get_by_role("button", name="Go to Portfolio")
            assert "primary" in go.get_attribute("data-testid")
            assert panel.locator("button").count() == 1
            b.close()


def test_a_held_statement_shows_part_one_and_confirming_it_removes_the_part(tmp_path):
    with stack(tmp_path / "data") as st:
        st.drop(WFR)
        run_to_end(st)
        type_all(st)
        (tmp_path / "data" / "inbox" / "later.csv").write_text(truncated(WFR))
        run_to_end(st)
        held = st.client.get("/review/counts")["held_snapshots"]
        assert held == 1
        with playwright_sync.sync_playwright() as p:
            b, page = new_page(p)
            page.goto(st.url)
            panel = page.locator(".st-key-import_status")
            panel.wait_for(timeout=30000)
            text = panel.inner_text()
            assert "1 statement held for review." in text
            assert "left out of your totals until you confirm it" in text
            page.get_by_role("button", name="Discard this statement").wait_for(timeout=20000)
            page.get_by_role("button", name="Confirm: the drop is real").click()
            page.get_by_text("Confirmed.").wait_for(timeout=20000)
            assert "held for review" not in page.locator(".st-key-import_status").inner_text()
            b.close()
        assert st.client.get("/review/counts")["held_snapshots"] == 0


def db_rows(st, sql, *args):
    import sqlite3

    from portfolio_xray.db.repo import Repo  # noqa: F401

    con = sqlite3.connect(f"file:{st.data / 'portfolio.db'}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute(sql, args)]
    finally:
        con.close()


def test_account_settings_shows_both_dates_and_closing_removes_the_account_from_the_totals(
    tmp_path,
):
    with stack(tmp_path / "data") as st:
        st.drop(WFR, FID)
        run_to_end(st)
        type_all(st)
        accounts = st.client.get("/review/accounts")
        assert len(accounts) == 2
        want = {
            r["account_key"]: r
            for r in db_rows(
                st, "SELECT account_key, statement_date, imported_at FROM v_current_snapshots"
            )
        }
        victim = accounts[0]
        exp = st.client.get("/exposures", account=victim["account_key"])
        value = sum(r[exp["columns"].index("value_cents")] for r in exp["rows"])
        before = total(st)
        assert value > 0
        with playwright_sync.sync_playwright() as p:
            b = p.chromium.launch(executable_path=SHELLS[-1])
            # a browser in UTC, so the "Imported" date is the database's own UTC date
            page = b.new_context(
                viewport={"width": 1400, "height": 1400}, timezone_id="UTC"
            ).new_page()
            page.goto(st.url)
            link(page, "Account settings").click(timeout=40000)
            page.get_by_role("button", name="Close account").first.wait_for(timeout=30000)
            for a in accounts:
                r = want[a["account_key"]]
                row = page.locator(f".st-key-acct_row_{a['account_key'][:12]}").inner_text()
                # was: one line "Holdings as of D. Imported D."; now two columns of a row (3.42)
                assert r["statement_date"] in row and r["imported_at"][:10] in row
            assert page.get_by_text("Yes, mark").count() == 0  # the tick box is gone
            page.locator(f".st-key-acct_row_{victim['account_key'][:12]}").get_by_role(
                "button", name="Close account"
            ).click()
            dialog = page.get_by_role("dialog")
            assert (
                "A closed account leaves your totals. Its history is kept." in dialog.inner_text()
            )
            dialog.get_by_role("button", name="OK", exact=True).click()
            page.get_by_text(f"{victim['label']} is closed.").wait_for(timeout=20000)
            page.locator(f".st-key-acct_row_{victim['account_key'][:12]}").wait_for(
                state="detached", timeout=20000
            )  # it left the list
            b.close()
        assert total(st) == before - value  # falls by exactly that account's value
        assert victim["account_key"] not in [
            a["account_key"] for a in st.client.get("/review/accounts")
        ]
        n = db_rows(
            st, "SELECT COUNT(*) AS n FROM snapshots WHERE account_key = ?", victim["account_key"]
        )[0]["n"]
        assert n >= 1  # its snapshots are still in the database


def test_a_later_statement_for_a_closed_account_is_not_imported_and_the_page_says_so(tmp_path):
    with stack(tmp_path / "data") as st:
        st.drop(WFR)
        run_to_end(st)
        key = st.client.get("/review/accounts")[0]["account_key"]
        label = st.client.get("/review/accounts")[0]["label"]
        st.client.post(f"/accounts/{key}/close", {})
        before = total(st)
        snaps = db_rows(st, "SELECT snapshot_id FROM snapshots")
        (tmp_path / "data" / "inbox" / "open-tax-lots-2026-12-29.csv").write_bytes(
            WFR.read_bytes() + b"\n"
        )
        with playwright_sync.sync_playwright() as p:
            b, page = new_page(p)
            page.goto(st.url)
            page.get_by_role("button", name="Start importing", exact=True).click()
            open_last_import(page)
            text = f"{label} is closed, so this statement was not imported."
            assert text in page.inner_text("body")
            b.close()
        assert db_rows(st, "SELECT snapshot_id FROM snapshots") == snaps
        assert total(st) == before
        assert list((tmp_path / "data" / "processed").rglob("*2026-12-29*"))


def test_the_imported_line_is_the_browsers_own_date(tmp_path):
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    with stack(tmp_path / "data") as st:
        st.drop(WFR)
        run_to_end(st)
        (acct,) = st.client.get("/review/accounts")
        stamp = db_rows(st, "SELECT imported_at FROM v_current_snapshots")[0]["imported_at"]
        assert acct["imported_at"] == stamp  # the engine gives the full timestamp
        moment = datetime.fromisoformat(stamp).astimezone(UTC)
        # a timezone where the date differs from UTC now when one exists, else UTC itself
        zones = ["Pacific/Kiritimati", "Pacific/Pago_Pago", "America/Chicago", "UTC"]
        differ = [
            z for z in zones if str(moment.astimezone(ZoneInfo(z)).date()) != str(moment.date())
        ]
        for zone in (differ[:1] or ["UTC"]) + ["UTC"]:
            with playwright_sync.sync_playwright() as p:
                b = p.chromium.launch(executable_path=SHELLS[-1])
                ctx = b.new_context(viewport={"width": 1400, "height": 1400}, timezone_id=zone)
                page = ctx.new_page()
                page.goto(st.url)
                link(page, "Account settings").click(timeout=40000)
                want = str(moment.astimezone(ZoneInfo(zone)).date())
                row = page.locator(f".st-key-acct_row_{acct['account_key'][:12]}")
                row.wait_for(timeout=30000)
                assert want in row.inner_text() and acct["statement_date"] in row.inner_text()
                assert "(UTC)" not in page.inner_text("body")
                b.close()
