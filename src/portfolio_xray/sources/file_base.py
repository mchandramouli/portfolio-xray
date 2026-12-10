from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from ..models import Statement


class FileSource:
    """A plugin that reads one file. Never touches the database or the network."""

    id: ClassVar[str] = ""
    kind: ClassVar[str] = "file"
    institution: ClassVar[str] = ""
    priority: ClassVar[int] = 10  # the generic template uses 0 so a named broker wins

    def __init__(self, path: Path):
        self.path = Path(path)

    @classmethod
    def detect(cls, path: Path) -> bool:
        """True when the content (not the extension) looks like this format."""
        try:
            return bool(cls._detect(Path(path)))
        except Exception:
            return False

    @classmethod
    def _detect(cls, path: Path) -> bool:
        raise NotImplementedError

    @classmethod
    def parse(cls, path: Path) -> list[Statement]:
        raise NotImplementedError

    def fetch(self) -> list[Statement]:
        return self.parse(self.path)
