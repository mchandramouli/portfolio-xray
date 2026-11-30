"""Small parsing helpers shared by file plugins. No I/O beyond reading text."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from ..models import last_four

_PLACEHOLDERS = {"", "N/A", "NA", "--", "-", "Detail", "n/a"}
_EXCEL_WRAP = re.compile(r'^="(.*)"$')


def strip_excel_formula(s: str) -> str:
    """`="PHILLIPS 66"` -> `PHILLIPS 66`."""
    m = _EXCEL_WRAP.match(s.strip())
    return m.group(1) if m else s


def money(s: str | None) -> Decimal | None:
    """`$1,360.30`, `-$26.70`, `+$12225.52`, `(5.00)`, `12%` -> Decimal. Placeholders -> None."""
    if s is None:
        return None
    t = s.strip()
    if t in _PLACEHOLDERS:
        return None
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()").replace("$", "").replace(",", "").replace("%", "").replace("+", "")
    t = t.strip()
    if t.startswith("-") or neg:
        t = "-" + t.lstrip("-").strip()
    try:
        return Decimal(t)
    except InvalidOperation:
        raise ValueError(f"not a number: {s!r}") from None


def number_text(v: object) -> str | None:
    """A spreadsheet cell as text without float noise: 5.0 -> '5', 0.1 -> '0.1'."""
    if v is None or v == "":
        return None
    if isinstance(v, float):
        return format(Decimal(str(v)).normalize(), "f") if v == v else None
    return str(v)


def mask(account_id: str | None) -> str:
    return f"…{last_four(account_id)}" if account_id else ""


def looks_like_cusip(s: str | None) -> bool:
    return bool(s) and len(s) == 9 and s.isalnum() and any(c.isdigit() for c in s)


def suggest_account_type(name: str | None) -> str | None:
    """A hint only; the user confirms it. 'ROTH IRA' is Roth, not IRA."""
    if not name:
        return None
    n = name.upper()
    if "ROTH" in n:
        return "Roth"
    if "401K" in n or "401(K)" in n or "403B" in n:
        return "401k"
    if "HSA" in n.split() or "HEALTH SAVINGS" in n:
        return "HSA"
    if "IRA" in n.replace(".", " ").split():
        return "IRA"
    return None


_MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}
_MON_DD_YYYY = re.compile(r"(?<![A-Za-z])([A-Z][a-z]{2})-(\d{1,2})-(\d{4})(?!\d)")


def parse_mon_dd_yyyy(text: str) -> date | None:
    """`Nov-29-2026` -> date, or None."""
    m = _MON_DD_YYYY.search(text)
    if not m or m.group(1) not in _MONTHS:
        return None
    try:
        return date(int(m.group(3)), _MONTHS[m.group(1)], int(m.group(2)))
    except ValueError:
        return None
