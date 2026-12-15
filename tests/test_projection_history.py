import hashlib
import importlib.resources as res
from pathlib import Path

import pytest

from portfolio_xray.projection import build_history as bh
from portfolio_xray.projection.history import HISTORY_PATH, HistoryError, load

WORKBOOK = (
    Path(__file__).parents[2]
    / "portfolio-xray-recordings/projection-source-2026-12-15/histretSP.xls"
)
SHA = "28b8110916a15a4dcc11c87c6422510704608ddedcdfa67a1298abdc22e49c69"


def sheet(n=95, first=1930):
    head = [
        "Year",
        "S&P 500 (includes dividends)",
        "x",
        "3-month T.Bill",
        "US T. Bond (10-year)",
        "S&P 500 (includes dividends)",
        "3-month T.Bill4",
        "Inflation Rate",
    ]
    rows = [["title"] * 3, head]
    for k in range(n):
        rows.append([float(first + k), 0.1 + k / 1000, 0, 0.03, 0.05, 9, 9, 0.02])
    rows += [[""] * 8, ["Average", 1, 1, 1, 1, 1, 1, 1]]
    return rows


def test_shipped_table():
    h = load()
    assert (len(h.years), h.years[0], h.years[-1]) == (98, 1928, 2025)
    assert list(h.years) == list(range(1928, 2026))
    a = {k: round(v * 100, 2) for k, v in h.averages.items()}
    assert a == {"stocks": 11.85, "bonds": 4.82, "bills": 3.41, "inflation": 3.11}
    i, j = h.years.index(1931), h.years.index(2022)
    got = lambda k: tuple(round(s[k], 4) for s in (h.stocks, h.bonds, h.bills, h.inflation))  # noqa: E731
    assert got(i) == (-0.4384, -0.0256, 0.0231, -0.0932)
    assert got(j) == (-0.1804, -0.1783, 0.0209, 0.0645)


def test_pick_rows_by_header_first_match_and_stops_at_blank():
    out = bh.pick_rows(sheet())
    assert len(out) == 95 and out[0] == (1930, 0.1, 0.05, 0.03, 0.02)  # bonds col 4, bills col 3


def test_pick_rows_refusals():
    s = sheet()
    with pytest.raises(HistoryError, match="'Year'"):
        bh.pick_rows([["nope"]] + s[2:])
    bad = [list(r) for r in s]
    bad[1][7] = "Inflation"
    with pytest.raises(HistoryError, match="Inflation Rate"):
        bh.pick_rows(bad)
    blank = [list(r) for r in s]
    blank[10][1] = ""
    with pytest.raises(HistoryError, match="blank"):
        bh.pick_rows(blank)
    gap = [r for r in s if r[0] != 1950.0]
    with pytest.raises(HistoryError, match="skips"):
        bh.pick_rows(gap)
    with pytest.raises(HistoryError, match="at least 90"):
        bh.pick_rows(sheet(n=89))


def test_render_round_trips_through_loader(tmp_path):
    p = tmp_path / "h.csv"
    p.write_text(bh.render(bh.pick_rows(sheet()), "abc", "2026-01-01"))
    h = load(p)
    assert len(h.years) == 95 and h.stocks[0] == 0.1
    assert "abc" in p.read_text().splitlines()[2]


def test_loader_refuses_missing_year_and_blank(tmp_path):
    lines = HISTORY_PATH.read_text().splitlines()
    gap = tmp_path / "gap.csv"
    gap.write_text("\n".join(ln for ln in lines if not ln.startswith("1950,")))
    with pytest.raises(HistoryError, match="skips"):
        load(gap)
    blank = tmp_path / "blank.csv"
    blank.write_text(
        "\n".join(
            ln.replace("1950,0.", "1950,,", 1) if ln.startswith("1950,") else ln for ln in lines
        )
    )
    with pytest.raises(HistoryError, match="blank"):
        load(blank)
    nohead = tmp_path / "nohead.csv"
    nohead.write_text("1928,0.1,0.1,0.1,0.1\n")
    with pytest.raises(HistoryError, match="header"):
        load(nohead)


def test_csv_is_a_package_file():
    names = {p.name for p in res.files("portfolio_xray.projection").iterdir()}
    assert {"history.csv", "SOURCES.md"} <= names


def test_wheel_contains_the_csv(tmp_path):
    import subprocess
    import zipfile

    root = Path(__file__).parents[1]
    r = subprocess.run(
        ["uv", "build", "--offline", "--wheel", "--out-dir", str(tmp_path), str(root)],
        capture_output=True,
        text=True,
    )
    if r.returncode:
        pytest.skip("cannot build a wheel here")
    whl = next(tmp_path.glob("*.whl"))
    names = zipfile.ZipFile(whl).namelist()
    assert "portfolio_xray/projection/history.csv" in names


@pytest.mark.skipif(not WORKBOOK.exists(), reason="the workbook is outside the repo")
def test_script_on_the_workbook_is_byte_equal_to_the_shipped_file(tmp_path):
    if hashlib.sha256(WORKBOOK.read_bytes()).hexdigest() != SHA:
        pytest.skip("a different workbook")
    out = tmp_path / "h.csv"
    assert bh.main([str(WORKBOOK), "--out", str(out), "--date", "2026-12-15"]) == 0
    assert out.read_bytes() == HISTORY_PATH.read_bytes()


def _copy_with_cell(tmp_path, year, col, text):
    out = []
    for ln in HISTORY_PATH.read_text().splitlines():
        if ln.startswith(f"{year},"):
            parts = ln.split(",")
            parts[col] = text
            ln = ",".join(parts)
        out.append(ln)
    p = tmp_path / "h.csv"
    p.write_text("\n".join(out) + "\n")
    return p


@pytest.mark.parametrize("text", ["nan", "inf", "-inf", "31.7", "-1.0", "1.5"])
@pytest.mark.parametrize("col", [1, 2, 3, 4])
def test_loader_refuses_bad_values_naming_the_year(tmp_path, text, col):
    with pytest.raises(HistoryError, match="1950"):
        load(_copy_with_cell(tmp_path, 1950, col, text))


def test_pick_rows_refuses_nan_and_out_of_range():
    for bad in (float("nan"), float("inf"), 31.7, -1.0):
        s = sheet()
        s[12][1] = bad
        with pytest.raises(HistoryError, match=str(int(s[12][0]))):
            bh.pick_rows(s)


def test_bounds_refuse_nothing_real():
    h = load()
    for series in (h.stocks, h.bonds, h.bills, h.inflation):
        assert -1 < min(series) and max(series) <= 1


def test_script_fails_with_a_sentence_for_a_missing_path(tmp_path, capsys):
    assert bh.main([str(tmp_path / "nope.xls"), "--out", str(tmp_path / "o.csv")]) == 1
    err = capsys.readouterr().err
    assert err.strip() and "\n" not in err.strip() and "Traceback" not in err
    assert not (tmp_path / "o.csv").exists()


def test_script_fails_with_a_sentence_for_a_file_that_is_not_a_workbook(tmp_path, capsys):
    out = tmp_path / "o.csv"
    assert bh.main([str(HISTORY_PATH), "--out", str(out)]) == 1
    err = capsys.readouterr().err
    assert err.strip() and "\n" not in err.strip() and "Traceback" not in err
    assert not out.exists()


def test_script_as_a_process_exits_1_without_a_traceback(tmp_path):
    import subprocess
    import sys

    r = subprocess.run(
        [sys.executable, "-m", "portfolio_xray.projection.build_history", str(tmp_path / "no.xls")],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 1 and "Traceback" not in r.stderr and r.stderr.strip()
