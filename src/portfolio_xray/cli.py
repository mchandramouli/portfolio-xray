"""Command line: import, accounts, review, ui."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import typer

from . import review as review_mod
from . import snapshots
from .accounts import ACCOUNT_TYPES, Accounts, SaltStore
from .classify.precedence import Classifier
from .config import ConfigError, load_config, load_overrides
from .db.repo import Repo
from .importer import import_file
from .models import from_cents
from .paths import DataPaths
from .providers.cache import CachedProvider
from .providers.yfinance_provider import YFinanceProvider
from .secrets import SecretStore

app = typer.Typer(help="Portfolio X-Ray", no_args_is_help=True, add_completion=False)
accounts_app = typer.Typer(help="Manage accounts", no_args_is_help=True)
review_app = typer.Typer(help="Work the review queue", no_args_is_help=True)
app.add_typer(accounts_app, name="accounts")
classify_app = typer.Typer(help="Classify Unclassified holdings", no_args_is_help=True)
app.add_typer(review_app, name="review")
app.add_typer(classify_app, name="classify")


@app.callback()
def _main() -> None:
    """Everything the app creates is owner-only, whatever the shell's umask."""
    os.umask(0o077)


DATA_DIR_ENV = "PORTFOLIO_DATA_DIR"
FIXTURE_ENV = "PORTFOLIO_PROVIDER_FIXTURE"  # tests: answer provider lookups from a recorded file
DataDir = typer.Option(None, "--data-dir", help="Data folder (default ./data)", envvar=DATA_DIR_ENV)


@dataclass
class Context:
    repo: Repo
    accounts: Accounts
    classifier: Classifier
    data_dir: Path
    paths: DataPaths | None = None


def _fmt(cents: int) -> str:
    return f"${from_cents(cents):,.2f}"


def make_context(
    data_dir: Path | None,
    salt: SaltStore | None = None,
    raw_fetch=None,
    http=None,
    progress=None,
) -> Context:
    """Wire the app. Tests pass a fixed salt and a recorded fetcher; real use gets the
    secret store's salt and live yfinance (tickers only)."""
    paths = DataPaths.for_root(data_dir)
    paths.ensure()
    root = paths.root
    if raw_fetch is None and os.environ.get(FIXTURE_ENV):
        raw_fetch = json.loads(Path(os.environ[FIXTURE_ENV]).read_text()).get
    try:
        config = load_config(root / "config" / "config.yaml")
        overrides = load_overrides(root / "config" / "overrides.yaml")
    except ConfigError as e:
        typer.echo(f"config error: {e}", err=True)
        raise typer.Exit(2) from e
    repo = Repo.open(paths.db)
    from .bundle import seed_if_empty

    seed_if_empty(repo)  # an empty database starts with the bundled lookups
    paths.tighten()  # the database and its folders are owner-only from the start
    from .background import recover_stale_runs

    recover_stale_runs(repo, paths)  # a run the last stop cut short: files wait again
    provider = CachedProvider(
        YFinanceProvider(raw_fetch, aliases=overrides.aliases), repo, aliases=overrides.aliases
    )
    classifier = Classifier(provider, overrides, config, repo=repo)
    classifier.progress = progress
    if lookthrough_on(config):
        # an injected salt (tests) means no keychain lookups; the environment key still counts
        key = salt.openfigi_key() if isinstance(salt, SecretStore) else None
        if key is None and salt is None:
            key = SecretStore(root).openfigi_key()
        key = key or os.environ.get("OPENFIGI_API_KEY", "").strip() or None
        wire_lookthrough(classifier, repo, config, http, progress, figi_key=key)
    return Context(repo, Accounts(repo, salt or SecretStore(root), config), classifier, root, paths)


def progress_for_cli(stage: str, done: int, total: int) -> None:
    echo_progress(stage, done, total)


def lookthrough_on(config) -> bool:
    """Look-through needs the SEC contact; without it the app stays at fund level."""
    return bool(config.sec_contact())


def wire_lookthrough(
    classifier: Classifier,
    repo: Repo,
    config,
    http=None,
    progress=None,
    figi_key: str | None = None,
) -> None:
    """Attach N-PORT look-through, OpenFIGI and the reference sets to a classifier."""
    from .classify.reference_sets import ReferenceIndex
    from .figi import FigiResolver
    from .http import client_from_config
    from .lookthrough import LookThrough
    from .sec.nport import NPortStore
    from .sec.tickers import TickerMap

    client = http or client_from_config(config, openfigi_key=figi_key)
    figi = FigiResolver(repo, client)
    nport, tickers = NPortStore(repo, client), TickerMap(repo, client)
    classifier.lookthrough = LookThrough(repo, nport, tickers, figi, progress=progress)
    classifier.reference = ReferenceIndex(repo)
    classifier.figi = figi
    classifier.leaf_classifier = None  # rebuilt below
    from .classify.lookthrough_parts import LeafClassifier

    classifier.leaf_classifier = LeafClassifier(
        repo, classifier.reference, classifier.provider.security
    )
    classifier.reference_builder = lambda cb=None: _build_reference(repo, nport, tickers, figi, cb)


def _build_reference(repo, nport, tickers, figi, progress=None) -> dict[str, int]:
    from .classify.reference_sets import build_sets

    return build_sets(repo, nport, tickers, figi, progress=progress)


_factory = make_context  # tests replace this


def echo_progress(stage: str, done: int, total: int) -> None:
    """Cold-start progress on stderr, so a slow first import is visibly working."""
    typer.echo(f"  {stage}: {done}/{total}", err=True)


def _ctx(data_dir: Path | None) -> Context:
    ctx = _factory(data_dir)
    if ctx.classifier.progress is None:
        ctx.classifier.progress = echo_progress
        if ctx.classifier.lookthrough is not None:
            ctx.classifier.lookthrough.progress = echo_progress
    return ctx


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


# --- classify ----------------------------------------------------------------------------
def overrides_path(ctx: Context) -> Path:
    return ctx.data_dir / "config" / "overrides.yaml"


def parse_row(text: str) -> dict:
    """`asset_class=US Equity,region=US,cap=Large,weight=0.5` -> a row dict."""
    row: dict = {}
    for part in text.split(","):
        k, sep, v = part.partition("=")
        if not sep or not k.strip():
            raise typer.BadParameter(f"expected key=value pairs, got {part!r}")
        row[k.strip()] = v.strip()
    if "weight" in row:
        try:
            row["weight"] = float(row["weight"])
        except ValueError:
            raise typer.BadParameter(f"weight must be a number, got {row['weight']!r}") from None
    return row


@classify_app.command("list")
def classify_list(data_dir: Path = DataDir):
    """List current Unclassified holdings with value and reason."""
    from .ui import queries as q

    ctx = _ctx(data_dir)
    df = q.unclassified_holdings(ctx.repo.conn)
    for r in df.itertuples():
        ident = r.symbol or r.cusip or "-"
        typer.echo(f"{ident:<10} {_fmt(int(r.value_cents)):>16}  {r.description}  [{r.reason}]")
    total = int(df["value_cents"].sum()) if len(df) else 0
    typer.echo(f"{len(df)} holding(s), {_fmt(total)}")


@classify_app.command("set")
def classify_set(
    symbol: str = typer.Option(None, "--symbol"),
    cusip: str = typer.Option(None, "--cusip"),
    description: str = typer.Option(None, "--description"),
    proxy: str = typer.Option(None, "--proxy", help="Public fund ticker to classify it as"),
    row: list[str] = typer.Option(
        [], "--row", help="asset_class=...,region=...,weight=...; repeat for more rows"
    ),
    status: str = typer.Option("confirmed", "--status", help="confirmed | estimate"),
    data_dir: Path = DataDir,
):
    """Save an override and reclassify current snapshots; no re-import."""
    from .classifying import save_and_reclassify
    from .config import ConfigError

    given = [
        (k, v) for k, v in (("symbol", symbol), ("cusip", cusip), ("description", description)) if v
    ]
    if len(given) != 1 or bool(proxy) == bool(row):
        typer.echo(
            "give exactly one of --symbol/--cusip/--description and one of --proxy/--row", err=True
        )
        raise typer.Exit(2)
    ctx = _ctx(data_dir)
    key, value = given[0]
    try:
        res = save_and_reclassify(
            ctx.repo, ctx.classifier, overrides_path(ctx), key, value,
            proxy=proxy, rows=[parse_row(r) for r in row], status=status,
        )  # fmt: skip
    except ConfigError as e:
        typer.echo(f"not saved: {e}", err=True)
        raise typer.Exit(2) from None
    typer.echo(f"saved; {res.snapshots} snapshot(s) reclassified")
    if res.still_unclassified:
        typer.echo(f"still unclassified: {res.reason}")


@app.command("rebuild")
def rebuild_cmd(data_dir: Path = DataDir):
    """Recompute exposure rows for every stored snapshot, using the filing nearest each date."""
    from .classifying import rebuild_all

    ctx = _ctx(data_dir)
    start = time.monotonic()
    res = rebuild_all(
        ctx.repo, ctx.classifier, progress=lambda i, n: typer.echo(f"  snapshot {i}/{n}")
    )
    typer.echo(
        f"rebuilt {res['snapshots']} snapshot(s), {res['rows']} rows, "
        f"{res['unclassified']} unclassified, {time.monotonic() - start:.0f}s"
    )
    for w in sorted(set(ctx.classifier.lookthrough_notes))[:10]:
        typer.echo(f"warning: {w}")


@app.command("sync")
def sync_cmd(
    data_dir: Path = DataDir,
    background: bool = typer.Option(False, "--background", help="Start it and return at once"),
    run_id: int = typer.Option(None, "--run-id", hidden=True, help="Set by Start Processing"),
):
    """Process every file in the inbox, refresh stale lookups, write a run report."""
    from .background import SyncBusy, start_processing, sync_process

    if background:
        started = start_processing(DataPaths.for_root(data_dir))
        typer.echo(
            f"started run {started.run_id}"
            if started.started
            else f"a sync is already running (run {started.run_id})"
        )
        raise typer.Exit(0)
    try:
        report = sync_process(
            data_dir, run_id, make_ctx=lambda d: _ctx(d), echo=lambda s: typer.echo(s, err=True)
        )
    except SyncBusy:
        typer.echo("a sync is already running", err=True)
        raise typer.Exit(4) from None
    for f in report["files"]:
        typer.echo(f"{f['name']}: {f['status']}" + (f" ({f['detail']})" if f["detail"] else ""))
    for a in report["accounts"]:
        if (
            run_id is not None
        ):  # started by the app: this text goes to a log file, which holds no amounts
            typer.echo(f"  {a['account']}: {a['positions']} positions as of {a['statement_date']}")
            continue
        chg = "" if a["change_cents"] is None else f", change {_fmt(a['change_cents'])}"
        typer.echo(f"  {a['account']}: {_fmt(a['total_cents'])} as of {a['statement_date']}{chg}")
    ns = report["new_securities"]
    typer.echo(
        f"{ns['count']} new security(ies); {report['open_review_items']} open review item(s)"
    )
    typer.echo(f"report: {report['report_file']}")
    raise typer.Exit(1 if any(f["status"] == "failed" for f in report["files"]) else 0)


bundle_app = typer.Typer(help="Bundled lookups", no_args_is_help=True)
app.add_typer(bundle_app, name="bundle")


@bundle_app.command("export")
def bundle_export(
    out: Path = typer.Option(None, "--out", help="Where to write the bundle"),
    source: Path = typer.Option(None, "--source", help="A database file to take lookups from"),
    data_dir: Path = DataDir,
):
    """Write the lookup (cache) tables to one compressed file. Nothing else goes in it."""
    from .bundle import DEFAULT_PATH, export_bundle

    paths = DataPaths.for_root(data_dir)
    src = source or paths.db
    if not Path(src).exists():
        typer.echo(f"no database at {src}", err=True)
        raise typer.Exit(2)
    res = export_bundle(src, out or DEFAULT_PATH)
    for t, n in res["rows"].items():
        typer.echo(f"  {t}: {n:,}")
    typer.echo(f"bundle written ({res['bytes'] / 1e6:.1f} MB)")


@app.command("backup")
def backup_cmd(data_dir: Path = DataDir):
    """Write a dated copy of the database to backups/."""
    from .sync import backup_database

    typer.echo(f"backup written: {backup_database(_ctx(data_dir)).name}")


# --- ui ---------------------------------------------------------------------------------
@app.command("ui")
def ui_cmd(
    port: int = typer.Option(8501, "--port"),
    address: str = typer.Option("127.0.0.1", "--address", help="0.0.0.0 only inside a container"),
    data_dir: Path = DataDir,
):
    """Start the Streamlit app. Nothing is processed until Start Processing is pressed."""
    app_py = Path(__file__).parent / "ui" / "app.py"
    env = {**os.environ, DATA_DIR_ENV: str(Path(data_dir or "data").resolve())}
    cmd = [
        sys.executable, "-m", "streamlit", "run", str(app_py), "--server.port", str(port),
        "--server.address", address, "--server.headless", "true",
        "--browser.gatherUsageStats", "false",
    ]  # fmt: skip
    if os.environ.get("PORTFOLIO_EXEC_UI"):
        # in a container Streamlit becomes the main process, so a stop signal reaches it
        os.execve(cmd[0], cmd, env)  # noqa: S606
    raise typer.Exit(subprocess.call(cmd, env=env))


if __name__ == "__main__":
    app()
