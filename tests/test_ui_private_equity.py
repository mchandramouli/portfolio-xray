"""Task 3.43: the one-click Private Equity choice. Unit tests for the two `frames.py` functions."""

import json

import pytest

from portfolio_xray.ui import frames as fr

PE = {"asset_class": "Private Equity", "weight": 1.0}


def entry(**kw):
    base = {"proxy": None, "status": "confirmed", "rows": [dict(PE)]}
    return base | kw


def test_the_body_is_what_the_rows_route_sends_for_one_row():
    held = {"symbol": "AB", "cusip": "123456789", "description": "X FUND"}
    base = fr.classify_body(held, "", None, "confirmed")
    assert fr.private_equity_body(base) == fr.classify_body(held, "", [PE], "confirmed")
    body = fr.private_equity_body(base)
    assert body["rows"] == [{"asset_class": "Private Equity", "weight": 1.0}]
    assert body["proxy"] is None and body["status"] == "confirmed"
    assert body["symbol"] == "AB" and body["cusip"] is None and body["description"] is None
    json.dumps(body, allow_nan=False)


def test_the_body_keeps_a_saved_entrys_own_key():
    body = fr.private_equity_body({"cusip": "123456789"})
    assert body == {"cusip": "123456789", "proxy": None, "rows": [PE], "status": "confirmed"}


def test_the_class_comes_from_the_one_list_of_asset_classes():
    assert fr.PRIVATE_EQUITY in fr.ASSET_CLASSES
    assert fr.private_equity_body({})["rows"][0]["asset_class"] == fr.PRIVATE_EQUITY


@pytest.mark.parametrize("weight", [1.0, 1, 0.5, 100])
def test_a_plain_one_row_entry_opens_as_private_equity(weight):
    assert fr.is_plain_private_equity(entry(rows=[{"asset_class": "Private Equity",
                                                   "weight": weight}]))  # fmt: skip


@pytest.mark.parametrize(
    "e",
    [
        entry(proxy="VOO"),
        entry(status="estimate"),
        entry(rows=[PE | {"sector": "Technology"}]),
        entry(rows=[PE | {"region": "US"}]),
        entry(rows=[PE, {"asset_class": "Cash", "weight": 1.0}]),
        entry(rows=[PE, PE]),
        entry(rows=[{"asset_class": "Cash", "weight": 1.0}]),
        entry(rows=[{"asset_class": "Private Equity"}]),
        entry(rows=[]),
        entry(rows=None),
    ],
)
def test_any_other_entry_opens_as_it_does_today(e):
    assert not fr.is_plain_private_equity(e)


def test_empty_cells_in_a_row_do_not_count_as_filled():
    assert fr.is_plain_private_equity(entry(rows=[PE | {"sector": None, "cap": ""}]))
