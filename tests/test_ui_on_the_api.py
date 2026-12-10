"""The web app is a client of the engine and nothing else (task 3.20)."""

import ast
import os
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from engine_helpers import FID, WFR, drop, free_port, offline_ctx
from portfolio_xray.engine.server import EmbeddedEngine
from portfolio_xray.paths import INBOX_ENV, DataPaths

UI = Path(__file__).parent.parent / "src/portfolio_xray/ui"
APP = UI / "app.py"

# what a module under ui/ may import from this package: the client and its own modules
ALLOWED_PACKAGE_IMPORTS = {"portfolio_xray.engine.client", "portfolio_xray.models"}
FORBIDDEN_NAMES = {
    "sqlite3", "portfolio_xray.db", "portfolio_xray.sync", "portfolio_xray.importer",
    "portfolio_xray.classifying", "portfolio_xray.classify", "portfolio_xray.actions",
    "portfolio_xray.secrets", "portfolio_xray.config", "portfolio_xray.paths",
    "portfolio_xray.settings", "portfolio_xray.bundle", "portfolio_xray.accounts",
    "portfolio_xray.snapshots", "portfolio_xray.cli", "portfolio_xray.engine.core",
    "portfolio_xray.engine.db", "portfolio_xray.engine.queries",
}  # fmt: skip


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(INBOX_ENV, raising=False)
    monkeypatch.delenv("PORTFOLIO_DATA_DIR", raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("PORTFOLIO_NO_KEYCHAIN", "1")


def imports_of(path: Path) -> list[str]:
    out = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            out.append(base)
            out += [f"{base}.{a.name}" for a in node.names]
    return out


def test_no_module_under_ui_imports_data_or_engine_internals():
    files = sorted(UI.rglob("*.py"))
    assert len(files) >= 6
    for f in files:
        for name in imports_of(f):
            assert not any(name == bad or name.startswith(bad + ".") for bad in FORBIDDEN_NAMES), (
                f"{f.relative_to(UI.parent)} imports {name}"
            )
            if name.startswith("portfolio_xray") and not name.startswith("portfolio_xray.ui"):
                module = next((m for m in ALLOWED_PACKAGE_IMPORTS if name.startswith(m)), None)
                assert module or name == "portfolio_xray", (
                    f"{f.relative_to(UI.parent)} imports {name}"
                )


def test_the_check_would_catch_a_forbidden_import(tmp_path):
    bad = tmp_path / "x.py"
    bad.write_text("import sqlite3\nfrom portfolio_xray.paths import DataPaths\n")
    names = imports_of(bad)
    assert "sqlite3" in names and "portfolio_xray.paths" in names
    assert any(n == b or n.startswith(b + ".") for n in names for b in FORBIDDEN_NAMES)


def test_nothing_under_ui_reads_a_data_path_or_the_environment_for_one():
    for f in UI.rglob("*.py"):
        text = f.read_text()
        assert "PORTFOLIO_DATA_DIR" not in text, f.name
        assert "portfolio.db" not in text and "sqlite" not in text.lower(), f.name


@pytest.fixture
def engine(tmp_path, monkeypatch):
    paths = DataPaths.for_root(tmp_path / "data")
    paths.ensure()
    emb = EmbeddedEngine(paths, offline_ctx, port=free_port()).start()
    monkeypatch.setenv("PORTFOLIO_ENGINE_URL", emb.url)
    yield emb, paths
    emb.stop()


def set_contact(emb) -> None:
    """A placeholder contact through the API, so the page is past Setup."""
    from portfolio_xray.engine.client import EngineClient

    EngineClient(emb.url).post("/settings/contact", {"contact": "Test Person x@example.invalid"})


def run(**state) -> AppTest:
    at = AppTest.from_file(str(APP), default_timeout=60)
    for k, v in state.items():
        at.session_state[k] = v
    return at.run()


def test_the_web_app_starts_with_no_data_folder_and_no_data_path(engine):
    emb, paths = engine
    assert "PORTFOLIO_DATA_DIR" not in os.environ
    at = run()
    assert not at.exception
    assert at.title[0].value == "Portfolio X-Ray"
    assert any("a contact for the SEC" in w.value for w in at.warning)  # first run, from /state
    assert not at.tabs  # Setup alone: the form only, no file list, no tabs
    assert [b.label for b in at.button] == ["Save contact"]  # no Start Processing, no menu
    assert [t.label for t in at.text_input] == ["Name", "Email"]


def test_the_page_shows_the_user_s_folder_not_the_engine_s_path(engine, monkeypatch):
    emb, paths = engine
    set_contact(emb)  # past Setup, onto Processing
    emb.engine.inbox_label = lambda: "/Users/someone/statements/inbox"  # what the container sets
    at = run()
    text = " ".join(m.value for m in at.markdown)
    assert "/Users/someone/statements/inbox" in text
    assert str(paths.root) not in text


def test_with_the_engine_stopped_the_page_says_so_and_recovers_when_it_is_back(
    tmp_path, monkeypatch
):
    paths = DataPaths.for_root(tmp_path / "data")
    port = free_port()
    monkeypatch.setenv("PORTFOLIO_ENGINE_URL", f"http://127.0.0.1:{port}")
    at = run()
    assert not at.exception
    assert any("The engine is not answering" in w.value for w in at.warning)
    assert not at.tabs  # nothing else is drawn, and nothing crashed
    emb = EmbeddedEngine(paths, offline_ctx, port=port).start()  # the engine is back
    try:
        drop(paths, FID)
        at.run()
        assert not at.exception
        assert not any("The engine is not answering" in w.value for w in at.warning)
        assert any("a contact for the SEC" in w.value for w in at.warning)
    finally:
        emb.stop()


def test_an_engine_that_goes_away_mid_session_is_reported_not_raised(engine):
    emb, paths = engine
    at = run()
    assert not at.exception
    emb.stop()
    at.run()
    assert not at.exception
    assert any("The engine is not answering" in w.value for w in at.warning)


def test_the_page_draws_the_portfolio_from_api_answers_only(engine):
    emb, paths = engine
    drop(paths, WFR)
    emb.engine.job.start()
    emb.engine.job.join(60)
    set_contact(emb)
    at = run(goto="portfolio")  # the Processing view's "View the portfolio" button sets this
    assert not at.exception
    assert len(at.tabs) == 5
    assert at.metric  # "Value here"
    assert any("Level" in c.value for c in at.caption)
