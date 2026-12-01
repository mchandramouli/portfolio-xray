import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture(autouse=True)
def _no_bundle_unless_asked(monkeypatch):
    """The shipped bundle would seed every test database with thousands of rows. A test that
    wants it sets PORTFOLIO_BUNDLE itself."""
    monkeypatch.setenv("PORTFOLIO_BUNDLE", str(Path(__file__).parent / "no-such-bundle.db.gz"))
