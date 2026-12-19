"""The historical stress tests: five stretches of whole calendar years of the shipped table.

A stretch is placed at an age; its years are used as they happened, never shifted by the plan's
assumptions. Nothing here draws a number or reads a file.
"""

from __future__ import annotations

from .history import History

# key: (label, first year, last year)
STRETCHES = {
    "depression": ("Great Depression", 1929, 1932),
    "seventies": ("1970s inflation", 1973, 1981),
    "dotcom": ("Dot-com bust", 2000, 2002),
    "crisis2008": ("2008 financial crisis", 2008, 2008),
    "y2022": ("2022", 2022, 2022),
}
SERIES = ("stocks", "bonds", "bills", "inflation")


def stretch_years(table: History, key: str) -> list[dict]:
    """The stretch's own years from the table, in percent."""
    _, first, last = STRETCHES[key]
    out = []
    for year in range(first, last + 1):
        i = table.years.index(year)
        out.append({"year": year, **{k: getattr(table, k)[i] * 100.0 for k in SERIES}})
    return out


def listing(table: History) -> list[dict]:
    """What `GET /projection` lists: each stretch with its years' values (percent)."""
    return [
        {"key": key, "label": label, "first_year": first, "last_year": last,
         "years": stretch_years(table, key)}
        for key, (label, first, last) in STRETCHES.items()
    ]  # fmt: skip
