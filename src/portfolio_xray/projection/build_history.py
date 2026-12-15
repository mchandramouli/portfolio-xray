"""Build history.csv from Damodaran's histretSP.xls.

    python -m portfolio_xray.projection.build_history <workbook.xls> [--out F] [--date D]

Reads a path on disk; makes no network call.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from datetime import date
from pathlib import Path

from portfolio_xray.projection.history import HISTORY_PATH, HistoryError, check_rows

SHEET = "Returns by year"
HEADERS = (
    "S&P 500 (includes dividends)",
    "US T. Bond (10-year)",
    "3-month T.Bill",
    "Inflation Rate",
)  # stocks, bonds, bills, inflation


def _is_year(v) -> bool:
    return isinstance(v, float | int) and not isinstance(v, bool) and float(v).is_integer()


def pick_rows(rows: list[list]) -> list[tuple]:
    """From the sheet's rows (plain values), return (year, stocks, bonds, bills, inflation).

    Header row: the first whose first cell is 'Year'. Columns: first match from the left, by text.
    Rows are read while the first cell is a year.
    """
    head = next((i for i, r in enumerate(rows) if r and str(r[0]).strip() == "Year"), None)
    if head is None:
        raise HistoryError("The sheet has no header row whose first cell is 'Year'.")
    names = [str(c).strip() for c in rows[head]]
    idx = []
    for h in HEADERS:
        if h not in names:
            raise HistoryError(f"The sheet has no column headed '{h}'.")
        idx.append(names.index(h))
    out: list[tuple] = []
    for r in rows[head + 1 :]:
        if not r or not _is_year(r[0]):
            break
        vals = [r[i] if i < len(r) else "" for i in idx]
        if any(not isinstance(v, float | int) or isinstance(v, bool) for v in vals):
            raise HistoryError(f"The sheet has a blank cell in the row for {int(r[0])}.")
        out.append((int(r[0]), *(float(v) for v in vals)))
    check_rows(out)
    return out


def render(rows: list[tuple], sha256: str, read_on: str) -> str:
    lines = [
        "# Source: Aswath Damodaran, NYU Stern, 'Historical Returns on Stocks, Bonds and Bills'",
        "#   (histretSP.xls, sheet 'Returns by year'). Inflation: BLS CPI-U via FRED CPIAUCNS.",
        f"# Workbook SHA-256: {sha256}",
        f"# Date read: {read_on}",
        "# Columns: S&P 500 incl. dividends, US T. Bond (10-year), 3-month T.Bill, Inflation Rate.",
        "# Values are fractions (0.4381 is 43.81%).",
        "year,stocks,bonds,bills,inflation",
    ]
    lines += [f"{y},{s!r},{b!r},{bl!r},{i!r}" for y, s, b, bl, i in rows]
    return "\n".join(lines) + "\n"


def build(workbook: Path, out: Path, read_on: str) -> int:
    import xlrd

    try:
        data = Path(workbook).read_bytes()
    except OSError:
        raise HistoryError("The workbook could not be read: no file at that path.") from None
    try:
        book = xlrd.open_workbook(file_contents=data)
    except Exception:  # xlrd raises several types for a file that is not a workbook
        raise HistoryError("The file is not an .xls workbook that can be read.") from None
    try:
        sheet = book.sheet_by_name(SHEET)
    except xlrd.XLRDError:
        raise HistoryError(f"The workbook has no sheet named '{SHEET}'.") from None
    rows = [sheet.row_values(i) for i in range(sheet.nrows)]
    picked = pick_rows(rows)
    Path(out).write_text(
        render(picked, hashlib.sha256(data).hexdigest(), read_on), encoding="utf-8"
    )
    return len(picked)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="build_history")
    ap.add_argument("workbook", type=Path)
    ap.add_argument("--out", type=Path, default=HISTORY_PATH)
    ap.add_argument("--date", default=date.today().isoformat(), help="the 'date read' line")
    args = ap.parse_args(argv)
    try:
        n = build(args.workbook, args.out, args.date)
    except HistoryError as e:
        print(str(e), file=sys.stderr)
        return 1
    print(f"Wrote {n} rows to {args.out}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
