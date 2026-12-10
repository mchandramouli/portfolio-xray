"""Raw rows: every source column is kept, the account number is masked, the account name is out."""

import csv
import io
import json
from pathlib import Path

import pytest

from portfolio_xray.sources import fidelity, generic, wealthfront, wealthscape, wellsfargo
from portfolio_xray.sources.wealthscape import HEADER, UNIQUE_HEADER

B = Path(__file__).parent / "fixtures/brokers"
FID = B / "fidelity/Portfolio_Positions_Nov-29-2026.csv"
WS = B / "wealthscape/Portfolio_Positions_Nov-29-2026_910PMET.csv"
WF = B / "wealthfront/open-tax-lots-2026-11-29.csv"
WFA = B / "wellsfargo/WFA_Portfolio_Positions_112926_2141.xls"
GEN = B / "generic/template.csv"


def test_fidelity_keeps_every_column_but_the_account_name():
    text = FID.read_text(encoding="utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text)))[:9]
    (st,) = fidelity.FidelityCsv.parse(FID)
    columns = {k for k in rows[0] if k}
    assert len(st.positions) == 9
    for p in st.positions:
        assert set(p.raw) == columns - {"Account name"}
        assert p.raw["Account number"] == "…2345"
    blob = json.dumps([p.raw for p in st.positions])
    assert "ACME" not in blob and "12345" not in blob.replace("2345", "")


def test_wealthscape_keeps_every_column_and_masks_the_account():
    raw_first = next(csv.reader(io.StringIO(WS.read_text("cp1252"))))
    assert raw_first == HEADER
    sts = wealthscape.WealthscapeCsv.parse(WS)
    clear = {r[2] for r in list(csv.reader(io.StringIO(WS.read_text("cp1252"))))[1:] if len(r) > 2}
    for st in sts:
        for p in st.positions:
            assert list(p.raw) == UNIQUE_HEADER and len(set(p.raw)) == 30
            assert p.raw["Account Number"].startswith("…")
            assert not clear & set(p.raw.values())


def test_wealthfront_keeps_every_lot_with_every_column():
    (st,) = wealthfront.WealthfrontCsv.parse(WF)
    lots = json.loads(st.positions[0].raw["lots"])
    assert set(lots[0]) == set(wealthfront.HEADER)


def test_wellsfargo_keeps_every_column_of_the_row():
    (st,) = wellsfargo.WellsFargoXls.parse(WFA)
    assert len(st.positions) == 6
    for p in st.positions:
        assert "section" in p.raw and {"Description", "Market Value"} <= set(p.raw)


def test_generic_drops_the_account_name_and_masks_the_account():
    (st, *_) = generic.GenericCsv.parse(GEN)
    for p in st.positions:
        assert "account_name" not in p.raw
        if "account" in p.raw:
            assert p.raw["account"].startswith("…")


def test_fidelity_plan_name_is_not_in_the_database(tmp_path):
    import json as _json

    from portfolio_xray import cli
    from portfolio_xray.accounts import FixedSalt
    from portfolio_xray.importer import import_file

    recorded = _json.loads((Path(__file__).parent / "fixtures/yfinance/holdings.json").read_text())
    c = cli.make_context(tmp_path, FixedSalt("t"), recorded.get)
    import_file(c.repo, c.accounts, c.classifier, FID)
    rows = c.repo.conn.execute("SELECT raw_row FROM positions").fetchall()
    assert len(rows) == 9 and all("ACME" not in r[0] and "12345" not in r[0] for r in rows)


@pytest.mark.parametrize("src", [FID, WS, WF, WFA, GEN])
def test_no_clear_account_numbers_in_raw(src):
    from portfolio_xray import sources

    cls = sources.detect(src)
    for st in cls.parse(src):
        ident = st.account_id
        if ident and len(ident) > 4:
            for p in st.positions:
                assert ident not in json.dumps(p.raw)
