"""Override status: an estimate entry marks its exposure rows; the panel total matches."""

import json
from pathlib import Path

import pandas as pd
import pytest

from portfolio_xray import cli
from portfolio_xray.accounts import FixedSalt
from portfolio_xray.config import load_overrides
from portfolio_xray.importer import import_file
from portfolio_xray.ui import queries as q

FIX = Path(__file__).parent / "fixtures"
RECORDED = json.loads((FIX / "yfinance/holdings.json").read_text())
FID = FIX / "brokers/fidelity/Portfolio_Positions_Nov-29-2026.csv"

OVERRIDES = """
overrides:
  - match: {description: "STABLE VALUE ACCOUNT"}
    rows: [{asset_class: Cash}]
    status: confirmed
  - match: {description: "INTL GROWTH ACCOUNT"}
    rows: [{asset_class: Intl Equity, region: International, cap: Large, style: Growth}]
    status: estimate
  - match: {description: "INTL VALUE ACCOUNT"}
    rows: [{asset_class: Intl Equity, region: International, cap: Large, style: Value}]
"""


@pytest.fixture
def db(tmp_path):
    (tmp_path / "ov.yaml").write_text(OVERRIDES)
    c = cli.make_context(tmp_path, FixedSalt("t"), RECORDED.get)
    c.classifier.overrides = load_overrides(tmp_path / "ov.yaml")
    import_file(c.repo, c.accounts, c.classifier, FID)
    return c


def test_estimate_entry_marks_its_rows_only(db):
    rows = db.repo.conn.execute(
        "SELECT p.description, e.estimate, e.value_cents FROM exposures e "
        "JOIN positions p USING (position_id) WHERE p.description IN "
        "('STABLE VALUE ACCOUNT','INTL GROWTH ACCOUNT','INTL VALUE ACCOUNT')"
    ).fetchall()
    by = {r["description"]: r["estimate"] for r in rows}
    assert by == {"STABLE VALUE ACCOUNT": 0, "INTL GROWTH ACCOUNT": 1, "INTL VALUE ACCOUNT": 0}


def test_panel_total_matches_the_estimate_positions(db):
    want = db.repo.conn.execute(
        "SELECT market_value_cents FROM positions WHERE description = 'INTL GROWTH ACCOUNT'"
    ).fetchone()[0]
    df = pd.read_sql_query("SELECT estimate, value_cents FROM exposures", db.repo.conn)
    est, total = q.estimate_share(df)
    assert est == want > 0 and total == 116434183
