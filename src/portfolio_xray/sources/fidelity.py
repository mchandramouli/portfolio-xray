"""Fidelity positions CSV (see "Broker format notes" in build-spec.md)."""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from ..models import Position, SecurityType, Statement
from .csv_base import CsvSource
from .parse import (
    looks_like_cusip,
    mask,
    money,
    parse_mon_dd_yyyy,
    strip_excel_formula,
    suggest_account_type,
)
from .registry import register_source

_DOWNLOADED = re.compile(r"Date downloaded\s+([A-Z][a-z]{2}-\d{1,2}-\d{4})")
_CORE_SYMBOLS = {"SPAXX", "FDRXX", "FZFXX", "FCASH", "FDIC"}


def classify_symbol(raw: str) -> tuple[str | None, str | None, SecurityType | None]:
    """(symbol, cusip, security_type hint) from Fidelity's Symbol column."""
    s = strip_excel_formula(raw or "").strip()
    if not s:
        return None, None, None
    if looks_like_cusip(s):
        return None, s, None
    clean = s.rstrip("*").strip()
    if s.endswith("**") or clean in _CORE_SYMBOLS:
        return clean, None, SecurityType.MMF  # core position / money market sweep
    return clean, None, None


@register_source("fidelity")
class FidelityCsv(CsvSource):
    institution = "fidelity"
    header_signature = frozenset(
        {"Account number", "Account name", "Symbol", "Description", "Quantity", "Current value"}
    )

    @classmethod
    def parse(cls, path: Path) -> list[Statement]:
        text = cls.read_text(path)
        statement_date = None
        for line in reversed(text.splitlines()):
            m = _DOWNLOADED.search(line)
            if m:
                statement_date = parse_mon_dd_yyyy(m.group(1))
                break
        if statement_date is None:
            statement_date = parse_mon_dd_yyyy(Path(path).name)
        date_source = "file" if statement_date else "none"

        rows = list(csv.reader(io.StringIO(text, newline="")))
        h = cls.find_header(rows, cls.header_signature)
        names = [c.strip() for c in rows[h]]
        groups: dict[str, dict] = {}
        for line in rows[h + 1 :]:
            if not line or not any(c.strip() for c in line):
                break  # data ends at the first blank line
            r = dict(zip(names, (c.strip() for c in line[: len(names)]), strict=False))
            acct = r.get("Account number", "")
            symbol, cusip, stype = classify_symbol(r.get("Symbol", ""))
            raw = {k: v for k, v in r.items() if k != "Account name"}  # may name an employer
            raw["Account number"] = mask(acct)
            g = groups.setdefault(acct, {"name": r.get("Account name") or None, "pos": []})
            g["pos"].append(
                Position(
                    description=r.get("Description") or symbol or cusip or "(no description)",
                    market_value=money(r.get("Current value")),
                    symbol=symbol,
                    cusip=cusip,
                    security_type=stype,
                    quantity=money(r.get("Quantity")),
                    price=money(r.get("Last price")),
                    cost_basis=money(r.get("Cost basis total")),
                    raw=raw,
                )
            )
        return [
            Statement(
                institution=cls.institution,
                source_id=cls.id,
                account_id=acct,
                label_hint=g["name"],
                account_type_hint=suggest_account_type(g["name"]),
                statement_date=statement_date,
                date_source=date_source,
                positions=tuple(g["pos"]),
            )
            for acct, g in groups.items()
        ]
