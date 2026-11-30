"""Command line: import, accounts, review, ui."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import typer

from . import review as review_mod
from . import snapshots
from .accounts import ACCOUNT_TYPES, Accounts, KeychainSalt, SaltStore
from .classify.precedence import Classifier
from .config import ConfigError, load_config, load_overrides
from .db.repo import Repo
from .importer import import_file
from .models import from_cents
from .providers.cache import CachedProvider
from .providers.yfinance_provider import YFinanceProvider

app = typer.Typer(help="Portfolio X-Ray", no_args_is_help=True, add_completion=False)
accounts_app = typer.Typer(help="Manage accounts", no_args_is_help=True)
review_app = typer.Typer(help="Work the review queue", no_args_is_help=True)
app.add_typer(accounts_app, name="accounts")
app.add_typer(review_app, name="review")

DATA_DIR_ENV = "PORTFOLIO_DATA_DIR"
DataDir = typer.Option(None, "--data-dir", help="Data folder (default ./data)", envvar=DATA_DIR_ENV)


@dataclass
class Context:
    repo: Repo
    accounts: Accounts
    classifier: Classifier
    data_dir: Path


def _fmt(cents: int) -> str:
    return f"${from_cents(cents):,.2f}"


def make_context(data_dir: Path | None, salt: SaltStore | None = None, raw_fetch=None) -> Context:
    """Wire the app. Tests pass a fixed salt and a recorded fetcher; real use gets the
    keychain salt and live yfinance (tickers only)."""
    root = Path(data_dir or "data")
    try:
        config = load_config(root / "config" / "config.yaml")
        overrides = load_overrides(root / "config" / "overrides.yaml")
    except ConfigError as e:
        typer.echo(f"config error: {e}", err=True)
        raise typer.Exit(2) from e
    repo = Repo.open(root / "portfolio.db")
    provider = CachedProvider(
        YFinanceProvider(raw_fetch, aliases=overrides.aliases), repo, aliases=overrides.aliases
    )
    return Context(
        repo,
        Accounts(repo, salt or KeychainSalt(), config),
        Classifier(provider, overrides, config),
        root,
    )


_factory = make_context  # tests replace this


def _ctx(data_dir: Path | None) -> Context:
    return _factory(data_dir)


@app.command("import")
def import_cmd(
    files: list[Path] = typer.Argument(..., exists=True, dir_okay=False, readable=True),
    as_of: str = typer.Option(
        None, "--as-of", help="Statement date YYYY-MM-DD; overrides the file"
    ),
    account_name: str = typer.Option(
        None, "--account-name", help="Name for a file with no account number"
    ),
    force: bool = typer.Option(False, "--force", help="Import again even if the content was seen"),
    data_dir: Path = DataDir,
):
    """Parse files, write snapshots, build exposures."""
    try:
        when = date.fromisoformat(as_of) if as_of else None
    except ValueError:
        typer.echo("--as-of must be YYYY-MM-DD", err=True)
        raise typer.Exit(2) from None
    ctx = _ctx(data_dir)
    failed = False
    for f in files:
        rep = import_file(
            ctx.repo,
            ctx.accounts,
            ctx.classifier,
            f,
            as_of=when,
            account_name=account_name,
            force=force,
        )
        typer.echo(f"{rep.path}: {rep.status}" + (f" ({rep.detail})" if rep.detail else ""))
        for s in rep.snapshots:
            if "total_cents" in s:
                line = (
                    f"  {s['account']}: {s['positions']} positions, {_fmt(s['total_cents'])}, "
                    f"as of {s['date']} ({s['date_source']}), {s['status']}"
                )
                typer.echo(line)
                if not s["cash_included"]:
                    typer.echo("    cash not included in this export")
                if s["note"]:
                    typer.echo(f"    HELD: {s['note']} (review it, then `review resolve`)")
                for r in s["reasons"]:
                    typer.echo(f"    incomplete: {r}")
                if s["unclassified"]:
                    typer.echo(f"    {s['unclassified']} position(s) unclassified")
            else:
                typer.echo(f"  {s['status']}: {s['detail']}")
        failed |= rep.status == "failed"
    n = len(ctx.repo.list_review_items("open"))
    if n:
        typer.echo(f"{n} open review item(s): portfolio review list")
    for w in ctx.accounts.warnings():
        typer.echo(f"warning: {w}")
    errors = getattr(ctx.classifier.provider, "errors", [])
    if errors:
        typer.echo(f"warning: {len(errors)} data-provider lookup(s) failed; run import again later")
    raise typer.Exit(1 if failed else 0)


# --- accounts ----------------------------------------------------------------------------
@accounts_app.command("list")
def accounts_list(data_dir: Path = DataDir):
    ctx = _ctx(data_dir)
    rows = ctx.repo.list_accounts()
    if not rows:
        typer.echo("no accounts")
    latest = {r["account_key"]: r["statement_date"] for r in ctx.repo.latest_statement_dates()}
    for r in rows:
        typer.echo(
            f"{r['account_key'][:8]}  {r['label']:<28} {r['account_type'] or 'Unknown type':<13} "
            f"{r['status']:<17} {latest.get(r['account_key'], '-')}"
        )


def _find(ctx: Context, text: str) -> str:
    try:
        return ctx.accounts.find(text)
    except LookupError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(2) from None


@accounts_app.command("name")
def accounts_name(account: str, name: str, data_dir: Path = DataDir):
    """Give an account a display name."""
    ctx = _ctx(data_dir)
    ctx.accounts.rename(_find(ctx, account), name)
    typer.echo("renamed")


@accounts_app.command("set-type")
def accounts_set_type(account: str, account_type: str, data_dir: Path = DataDir):
    ctx = _ctx(data_dir)
    try:
        ctx.accounts.set_type(_find(ctx, account), account_type)
    except ValueError:
        typer.echo(f"type must be one of: {', '.join(ACCOUNT_TYPES)}", err=True)
        raise typer.Exit(2) from None
    typer.echo(f"type set to {account_type}")


@accounts_app.command("close")
def accounts_close(account: str, on: str = typer.Option(None, "--on"), data_dir: Path = DataDir):
    ctx = _ctx(data_dir)
    ctx.accounts.close(_find(ctx, account), date.fromisoformat(on) if on else None)
    typer.echo("closed; history kept")


# --- review ------------------------------------------------------------------------------
@review_app.command("list")
def review_list(
    status: str = typer.Option("open", help="open | resolved | dismissed | all"),
    data_dir: Path = DataDir,
):
    ctx = _ctx(data_dir)
    items = ctx.repo.list_review_items(None if status == "all" else status)
    for it in items:
        typer.echo(review_mod.describe(it))
    typer.echo(f"{len(items)} item(s)")


def _act(item_id: int, status: str, data_dir: Path | None, confirm_held: bool = False):
    ctx = _ctx(data_dir)
    rows = [r for r in ctx.repo.list_review_items(None) if r["item_id"] == item_id]
    if not rows:
        typer.echo(f"no review item {item_id}", err=True)
        raise typer.Exit(2)
    item = rows[0]
    if item["kind"] == "drop_guard" and item["status"] == "open":
        snap = json.loads(item["ref"])["snapshot"]
        if status == "resolved":
            snapshots.confirm_held(ctx.repo, snap)
            typer.echo(f"snapshot {snap} confirmed; it is now current")
            return
        snapshots.reject_held(ctx.repo, snap)
        typer.echo(f"snapshot {snap} discarded")
        return
    ctx.repo.set_review_status(item_id, status)
    typer.echo(f"item {item_id} {status}")


@review_app.command("resolve")
def review_resolve(item_id: int, data_dir: Path = DataDir):
    """Mark done. For a held snapshot this confirms the drop is real."""
    _act(item_id, "resolved", data_dir)


@review_app.command("dismiss")
def review_dismiss(item_id: int, data_dir: Path = DataDir):
    """Dismiss. For a held snapshot this discards it."""
    _act(item_id, "dismissed", data_dir)


# --- ui ---------------------------------------------------------------------------------
@app.command("ui")
def ui_cmd(
    port: int = typer.Option(8501, "--port"),
    data_dir: Path = DataDir,
):
    """Start the Streamlit app."""
    app_py = Path(__file__).parent / "ui" / "app.py"
    env = {**os.environ, DATA_DIR_ENV: str(Path(data_dir or "data").resolve())}
    cmd = [
        sys.executable, "-m", "streamlit", "run", str(app_py), "--server.port", str(port),
        "--browser.gatherUsageStats", "false",
    ]  # fmt: skip
    raise typer.Exit(subprocess.call(cmd, env=env))


if __name__ == "__main__":
    app()
