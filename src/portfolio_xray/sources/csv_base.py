from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import ClassVar

from .file_base import FileSource

SNIFF_BYTES = 16384


class CsvSource(FileSource):
    encoding: ClassVar[str] = "utf-8-sig"
    header_signature: ClassVar[frozenset[str]] = frozenset()
    header_search_lines: ClassVar[int] = 5

    @classmethod
    def read_text(cls, path: Path) -> str:
        return Path(path).read_bytes().decode(cls.encoding)

    @classmethod
    def read_rows(cls, path: Path) -> list[list[str]]:
        return list(csv.reader(io.StringIO(cls.read_text(path), newline="")))

    @classmethod
    def head_rows(cls, path: Path) -> list[list[str]]:
        raw = Path(path).read_bytes()[:SNIFF_BYTES]
        if b"\x00" in raw:  # binary (e.g. an .xls): not a CSV whatever the extension says
            raise ValueError("binary file")
        text = raw.decode(cls.encoding, errors="ignore")
        return list(csv.reader(io.StringIO(text, newline="")))[: cls.header_search_lines]

    @classmethod
    def _detect(cls, path: Path) -> bool:
        if not cls.header_signature:
            return False
        for row in cls.head_rows(path):
            if cls.header_signature <= {c.strip() for c in row}:
                return True
        return False

    @staticmethod
    def find_header(rows: list[list[str]], signature: frozenset[str]) -> int:
        for i, row in enumerate(rows):
            if signature <= {c.strip() for c in row}:
                return i
        raise ValueError("header row not found")
