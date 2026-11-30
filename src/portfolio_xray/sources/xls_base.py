"""Excel (.xls) plugins and the helpers for workbooks laid out in sections."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import xlrd

from .file_base import FileSource
from .parse import money

Grid = list[list[Any]]
_FOOTNOTE = re.compile(r"(?<=[^\d\s])\d$")


def read_grids(path: Path) -> dict[str, Grid]:
    """Every sheet as a grid of cell values. The extension is not trusted: xlrd sniffs the bytes."""
    wb = xlrd.open_workbook(file_contents=Path(path).read_bytes())
    return {s.name: [s.row_values(r) for r in range(s.nrows)] for s in wb.sheets()}


def cell_text(v: Any) -> str:
    """A cell as stripped text. Numbers keep their plain decimal form."""
    if v is None:
        return ""
    if isinstance(v, float):
        return format(Decimal(repr(v)), "f")
    return str(v).strip()


def cell_decimal(v: Any) -> Decimal | None:
    """Numeric cells go through str() so 0.1 stays 0.1. Placeholders (N/A, Detail) are None."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, float | int):
        return Decimal(repr(float(v))) if isinstance(v, float) else Decimal(v)
    return money(str(v))


def strip_footnote(name: str) -> str:
    """`Total Cost1` -> `Total Cost`; `52 Week High/Low` is left alone."""
    return _FOOTNOTE.sub("", name.strip()).strip()


def nonempty(row: list[Any]) -> list[tuple[int, Any]]:
    return [(i, v) for i, v in enumerate(row) if v != "" and v is not None]


@dataclass
class Section:
    name: str
    columns: dict[str, int]  # footnote-stripped header name -> column index
    rows: list[list[Any]] = field(default_factory=list)
    total_row: list[Any] | None = None

    def get(self, row: list[Any], column: str) -> Any:
        i = self.columns.get(column)
        return row[i] if i is not None and i < len(row) else ""


def split_sections(grid: Grid, header_first_cell: str = "Description") -> list[Section]:
    """Title row, header row, data rows, then a `Total <name>` row, repeated.

    A title row has exactly one filled cell and is followed by a header row whose first cell
    is `header_first_cell`. Anything before the first section or after the last total is ignored.
    """
    sections: list[Section] = []
    i = 0
    while i < len(grid) - 1:
        filled = nonempty(grid[i])
        nxt = grid[i + 1]
        if len(filled) == 1 and cell_text(nxt[0] if nxt else "") == header_first_cell:
            sec = Section(
                name=cell_text(filled[0][1]),
                columns={strip_footnote(cell_text(v)): c for c, v in nonempty(nxt) if cell_text(v)},
            )
            j = i + 2
            while j < len(grid):
                row = grid[j]
                first = cell_text(row[0]) if row else ""
                if not nonempty(row):
                    break
                if first.startswith("Total "):
                    sec.total_row = row
                    j += 1
                    break
                sec.rows.append(row)
                j += 1
            sections.append(sec)
            i = j
        else:
            i += 1
    return sections


class XlsSource(FileSource):
    """Base for workbook plugins. Subclasses implement `match_grids` and `parse_grids`."""

    @classmethod
    def _detect(cls, path: Path) -> bool:
        return cls.match_grids(read_grids(path), Path(path))

    @classmethod
    def match_grids(cls, grids: dict[str, Grid], path: Path) -> bool:
        raise NotImplementedError

    @classmethod
    def parse(cls, path: Path):
        return cls.parse_grids(read_grids(path), Path(path))

    @classmethod
    def parse_grids(cls, grids: dict[str, Grid], path: Path):
        raise NotImplementedError
