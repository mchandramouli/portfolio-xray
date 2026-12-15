"""The shipped table of yearly returns and inflation, and its loader."""

from __future__ import annotations

import csv
import functools
import math
from dataclasses import dataclass
from pathlib import Path

HISTORY_PATH = Path(__file__).with_name("history.csv")
COLUMNS = ("year", "stocks", "bonds", "bills", "inflation")
MIN_ROWS = 90


class HistoryError(ValueError):
    """The table is not usable; the message is a sentence."""


@dataclass(frozen=True)
class History:
    years: tuple[int, ...]
    stocks: tuple[float, ...]
    bonds: tuple[float, ...]
    bills: tuple[float, ...]
    inflation: tuple[float, ...]

    @property
    def averages(self) -> dict[str, float]:
        """Arithmetic average of each series, as a fraction."""
        return {
            name: sum(series) / len(series)
            for name, series in (
                ("stocks", self.stocks),
                ("bonds", self.bonds),
                ("bills", self.bills),
                ("inflation", self.inflation),
            )
        }


def check_rows(rows: list[tuple]) -> None:
    """Raise HistoryError unless rows (year, four numbers) are 90+, gapless and complete."""
    if len(rows) < MIN_ROWS:
        raise HistoryError(f"The history has {len(rows)} rows; at least {MIN_ROWS} are needed.")
    for i, row in enumerate(rows):
        if len(row) != 5 or any(v is None for v in row):
            raise HistoryError(f"The history has a blank cell in row {i + 1}.")
        for v in row[1:]:
            if not math.isfinite(v):
                raise HistoryError(f"The history has a value that is not a number in {row[0]}.")
            if not -1 < v <= 1:
                raise HistoryError(
                    f"The history has a value in {row[0]} outside -1 to 1;"
                    " a return or inflation must be a fraction, not a percent."
                )
        if i and row[0] != rows[i - 1][0] + 1:
            raise HistoryError(f"The history skips from year {rows[i - 1][0]} to {row[0]}.")


def load(path: Path | str = HISTORY_PATH) -> History:
    """Read the table; refuse a file that fails the checks."""
    lines = [
        ln
        for ln in Path(path).read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.startswith("#")
    ]
    if not lines or tuple(c.strip() for c in lines[0].split(",")) != COLUMNS:
        raise HistoryError("The history file has no header 'year,stocks,bonds,bills,inflation'.")
    rows: list[tuple] = []
    for rec in csv.reader(lines[1:]):
        try:
            if len(rec) != 5 or any(c.strip() == "" for c in rec):
                raise ValueError
            rows.append((int(rec[0]), *(float(c) for c in rec[1:])))
        except ValueError:
            raise HistoryError(
                f"The history has a blank or unreadable cell near row {len(rows) + 1}."
            ) from None
    check_rows(rows)
    cols = list(zip(*rows, strict=True))
    return History(tuple(cols[0]), tuple(cols[1]), tuple(cols[2]), tuple(cols[3]), tuple(cols[4]))


@functools.cache
def shipped() -> History:
    """The table that ships with the app, read once."""
    return load()
