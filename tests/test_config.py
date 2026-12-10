import pytest

from portfolio_xray.config import ConfigError, load_config, load_overrides


def w(tmp_path, text, name="c.yaml"):
    p = tmp_path / name
    p.write_text(text)
    return p


def test_missing_files_give_defaults(tmp_path):
    c = load_config(tmp_path / "nope.yaml")
    assert (c.keep_processed, c.stale_account_days, c.mixed_dates_days) == ("90d", 45, 14)
    assert c.drop_guard_pct == 25.0 and c.sec_user_agent is None and not c.llm_enabled
    assert load_config(None) == c
    assert load_overrides(tmp_path / "nope.yaml").items == ()


def test_empty_file_gives_defaults(tmp_path):
    assert load_config(w(tmp_path, "")) == load_config(None)


def test_values_load(tmp_path):
    c = load_config(
        w(tmp_path, "keep_processed: none\ndrop_guard_pct: 30\nstable_value_as: us_bonds")
    )
    assert (c.keep_processed, c.drop_guard_pct, c.stable_value_as) == ("none", 30.0, "us_bonds")


@pytest.mark.parametrize(
    "text",
    [
        "keep_processed: forever", "stale_account_days: 0", "stale_account_days: abc",
        "drop_guard_pct: 0", "drop_guard_pct: 101", "cd_short_as_cash: maybe",
        "stable_value_as: gold", "bogus: 1", "sec_user_agent: ''", "- a list", "a: [unclosed",
    ],
)  # fmt: skip
def test_bad_config_rejected(tmp_path, text):
    with pytest.raises(ConfigError):
        load_config(w(tmp_path, text))


def test_sec_contact_prefers_config_then_env(tmp_path, monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    assert load_config(None).sec_contact() is None
    monkeypatch.setenv("SEC_USER_AGENT", "from-env")
    assert load_config(None).sec_contact() == "from-env"
    assert load_config(w(tmp_path, "sec_user_agent: from-file")).sec_contact() == "from-file"


OV = """
overrides:
  - match: {description: "vang 500 index trust"}
    proxy: voo
  - match: {symbol: abc}
    rows:
      - {asset_class: Cash, weight: 0.4}
      - {asset_class: US Bonds, weight: 0.6, bond_type: Treasury}
aliases: {brkb: brk-b}
"""


def test_overrides_load_and_match(tmp_path):
    o = load_overrides(w(tmp_path, OV, "o.yaml"))
    assert o.aliases == {"BRKB": "BRK-B"}
    m = o.find(None, None, "VANG 500 Index Trust ")
    assert m and m.proxy == "VOO"
    m = o.find("ABC", None, "whatever")
    assert m and len(m.rows) == 2 and m.rows[1].bond_type == "Treasury"
    assert o.find("ZZZ", "123456789", "nothing") is None


def test_symbol_match_beats_description(tmp_path):
    text = """
overrides:
  - {match: {description: "FOO FUND"}, proxy: AAA}
  - {match: {symbol: FOO}, proxy: BBB}
"""
    assert load_overrides(w(tmp_path, text, "o.yaml")).find("FOO", None, "FOO FUND").proxy == "BBB"


@pytest.mark.parametrize(
    "text",
    [
        "overrides: [1]",
        "overrides: [{match: {symbol: A, cusip: B}, proxy: X}]",
        "overrides: [{match: {name: A}, proxy: X}]",
        "overrides: [{match: {symbol: A}}]",
        "overrides: [{match: {symbol: A}, proxy: X, rows: [{asset_class: Cash}]}]",
        "overrides: [{match: {symbol: A}, rows: [{asset_class: Stuff}]}]",
        "overrides: [{match: {symbol: A}, rows: [{asset_class: Cash, weight: 0}]}]",
        "overrides: [{match: {symbol: A}, rows: [{asset_class: Cash, alt_type: X}]}]",
        "overrides: [{match: {symbol: A}, rows: [{asset_class: Cash, colour: red}]}]",
        "overrides: [{match: {symbol: A}, proxy: X, status: maybe}]",
        "aliases: [a]", "extra: 1",
    ],
)  # fmt: skip
def test_bad_overrides_rejected(tmp_path, text):
    with pytest.raises(ConfigError):
        load_overrides(w(tmp_path, text, "o.yaml"))


def test_override_status_defaults_to_confirmed(tmp_path):
    text = """
overrides:
  - {match: {symbol: A}, proxy: X}
  - {match: {symbol: B}, proxy: Y, status: estimate}
"""
    o = load_overrides(w(tmp_path, text, "o.yaml"))
    assert o.find("A", None, None).status == "confirmed"
    assert o.find("B", None, None).status == "estimate"
