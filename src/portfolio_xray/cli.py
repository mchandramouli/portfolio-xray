"""Command line: import, accounts, review, ui."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import typer

from .accounts import ACCOUNT_TYPES, SaltStore
from .config import ConfigError
from .db.repo import Repo
from .engine.context import Context, build_context, lookthrough_on, wire_lookthrough  # noqa: F401
from .models import from_cents
from .paths import DataPaths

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


def _fmt(cents: int) -> str:
    return f"${from_cents(cents):,.2f}"


def _plural(n: int, word: str) -> str:
    """ "1 position", "2 positions", "0 positions"."""
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def make_context(
    data_dir: Path | None,
    salt: SaltStore | None = None,
    raw_fetch=None,
    http=None,
    progress=None,
) -> Context:
    """Open the database and wire the app, for a command that acts as the engine for its own
    length (and for tests). The running engine, when there is one, is the other way in."""
    paths = DataPaths.for_root(data_dir)
    paths.ensure()
    repo = Repo.open(paths.db)
    from .bundle import seed_if_empty

    seed_if_empty(repo)  # an empty database starts with the bundled lookups
    paths.tighten()  # the database and its folders are owner-only from the start
    repo.recover_on_start()  # a stop or a kill left runs and half-built snapshots: clear them
    try:
        return build_context(paths, repo, salt, raw_fetch, http, progress)
    except ConfigError as e:
        typer.echo(f"config error: {e}", err=True)
        raise typer.Exit(2) from e


_factory = make_context  # tests replace this


def echo_progress(stage: str, done: int, total: int) -> None:
    """Cold-start progress on stderr, so a slow first import is visibly working."""
    typer.echo(f"  {stage}: {done}/{total}", err=True)


ENGINE_NOT_ANSWERING = "the engine is not answering"


def _paths(data_dir: Path | None) -> DataPaths:
    return DataPaths.for_root(data_dir)


@contextmanager
def _engine(data_dir: Path | None):
    """A client for the engine: a running one, or one this command runs for its own length.
    A refusal from the engine becomes a plain message and exit code 2; an unreadable settings
    file stops with the old message."""
    from .engine.client import EngineError, EngineUnreachable
    from .engine.server import PortInUse
    from .engine.session import session

    paths = _paths(data_dir)
    paths.ensure()
    maker = _make_ctx  # tests replace this: an offline context
    try:
        with session(paths, maker) as (client, _embedded):
            try:
                yield client
            except EngineError as e:
                typer.echo(str(e), err=True)
                raise typer.Exit(2) from None
            except EngineUnreachable:
                typer.echo(ENGINE_NOT_ANSWERING, err=True)
                raise typer.Exit(1) from None
    except ConfigError as e:
        typer.echo(f"config error: {e}", err=True)
        raise typer.Exit(2) from e
    except PortInUse as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from None


_make_ctx = None  # a function (paths, repo) -> Context; None means the real one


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
        date.fromisoformat(as_of) if as_of else None
    except ValueError:
        typer.echo("--as-of must be YYYY-MM-DD", err=True)
        raise typer.Exit(2) from None
    failed = False
    last = {}
    with _engine(data_dir) as client:
        for f in files:
            rep = client.post(
                "/import",
                {"path": str(Path(f).resolve()), "as_of": as_of, "account_name": account_name,
                 "force": force},
            )  # fmt: skip
            last = rep
            typer.echo(
                f"{rep['path']}: {rep['status']}" + (f" ({rep['detail']})" if rep["detail"] else "")
            )
            for s in rep["snapshots"]:
                if "total_cents" in s:
                    typer.echo(
                        f"  {s['account']}: {_plural(s['positions'], 'position')}, "
                        f"{_fmt(s['total_cents'])}, "
                        f"as of {s['date']} ({s['date_source']}), {s['status']}"
                    )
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
            failed |= rep["status"] == "failed"
    if last.get("open_review_items"):
        typer.echo(f"{last['open_review_items']} open review item(s): portfolio review list")
    for w in last.get("warnings", []):
        typer.echo(f"warning: {w}")
    if last.get("provider_errors"):
        typer.echo(
            f"warning: {last['provider_errors']} data-provider lookup(s) failed; "
            "run import again later"
        )
    raise typer.Exit(1 if failed else 0)


# --- accounts ----------------------------------------------------------------------------
@accounts_app.command("list")
def accounts_list(data_dir: Path = DataDir):
    with _engine(data_dir) as client:
        rows = client.get("/accounts")
    if not rows:
        typer.echo("no accounts")
    for r in rows:
        typer.echo(
            f"{r['account_key'][:8]}  {r['shown_name']:<28} "
            f"{r['account_type'] or 'Unknown type':<13} "
            f"{r['status']:<17} {r['latest_statement'] or '-'}"
        )


def _find(rows: list[dict], text: str) -> str:
    exact = [r for r in rows if text in (r["account_key"], r["label"], r["friendly_name"])]
    low = text.lower()
    hits = exact or [
        r
        for r in rows
        if r["account_key"].startswith(text)
        or low in r["label"].lower()
        or low in (r["friendly_name"] or "").lower()
    ]
    if len(hits) != 1:
        typer.echo(f"{text!r} matches {len(hits)} accounts", err=True)
        raise typer.Exit(2)
    return hits[0]["account_key"]


@accounts_app.command("name")
def accounts_name(account: str, name: str, data_dir: Path = DataDir):
    """Give an account a friendly name, shown in place of its label. An empty name clears it."""
    with _engine(data_dir) as client:
        client.post(f"/accounts/{_find(client.get('/accounts'), account)}/name", {"name": name})
    typer.echo("cleared" if not name.strip() else "renamed")


@accounts_app.command("set-type")
def accounts_set_type(account: str, account_type: str, data_dir: Path = DataDir):
    if account_type not in ACCOUNT_TYPES:
        typer.echo(f"type must be one of: {', '.join(ACCOUNT_TYPES)}", err=True)
        raise typer.Exit(2)
    with _engine(data_dir) as client:
        key = _find(client.get("/accounts"), account)
        client.post(f"/accounts/{key}/type", {"account_type": account_type})
    typer.echo(f"type set to {account_type}")


@accounts_app.command("close")
def accounts_close(account: str, on: str = typer.Option(None, "--on"), data_dir: Path = DataDir):
    with _engine(data_dir) as client:
        client.post(f"/accounts/{_find(client.get('/accounts'), account)}/close", {"on": on})
    typer.echo("closed; history kept")


# --- review ------------------------------------------------------------------------------
@review_app.command("list")
def review_list(
    status: str = typer.Option("open", help="open | resolved | dismissed | all"),
    data_dir: Path = DataDir,
):
    with _engine(data_dir) as client:
        items = client.get("/review/list", status=status)
    for it in items:
        bits = ", ".join(f"{k}={v}" for k, v in it["ref"].items())
        typer.echo(f"#{it['item_id']} {it['kind']} [{it['status']}] {bits}")
    typer.echo(f"{len(items)} item(s)")


def _act(item_id: int, verb: str, data_dir: Path | None):
    with _engine(data_dir) as client:
        res = client.post(f"/review/items/{item_id}/{verb}")
    if res["action"] == "confirmed":
        typer.echo(f"snapshot {res['snapshot']} confirmed; it is now current")
    elif res["action"] == "discarded":
        typer.echo(f"snapshot {res['snapshot']} discarded")
    else:
        typer.echo(f"item {item_id} {res['action']}")


@review_app.command("resolve")
def review_resolve(item_id: int, data_dir: Path = DataDir):
    """Mark done. For a held snapshot this confirms the drop is real."""
    _act(item_id, "resolve", data_dir)


@review_app.command("dismiss")
def review_dismiss(item_id: int, data_dir: Path = DataDir):
    """Dismiss. For a held snapshot this discards it."""
    _act(item_id, "dismiss", data_dir)


# --- classify ----------------------------------------------------------------------------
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
    with _engine(data_dir) as client:
        rows = client.get("/unclassified")
    for r in rows:
        ident = r["symbol"] or r["cusip"] or "-"
        typer.echo(
            f"{ident:<10} {_fmt(int(r['value_cents'])):>16}  {r['description']}  [{r['reason']}]"
        )
    total = sum(int(r["value_cents"]) for r in rows)
    typer.echo(f"{len(rows)} holding(s), {_fmt(total)}")


@classify_app.command("saved")
def classify_saved(data_dir: Path = DataDir):
    """List the saved classifications with the holding each applies to and its value."""
    with _engine(data_dir) as client:
        rows = client.get("/classifications")
    for r in rows:
        how = f"proxy {r['proxy']}" if r["proxy"] else _plural(len(r["rows"]), "row")
        held = (
            f"{_fmt(int(r['value_cents']))}  {r['description']}"
            if r["description"] is not None
            else "applies to nothing held"
        )
        typer.echo(f"{r['key']}={r['value']}  {how}  [{r['status']}]  {held}")
    typer.echo(_plural(len(rows), "saved classification"))


@classify_app.command("remove")
def classify_remove(
    symbol: str = typer.Option(None, "--symbol"),
    cusip: str = typer.Option(None, "--cusip"),
    description: str = typer.Option(None, "--description"),
    data_dir: Path = DataDir,
):
    """Remove one saved classification and reclassify current snapshots; no re-import."""
    given = [
        (k, v) for k, v in (("symbol", symbol), ("cusip", cusip), ("description", description)) if v
    ]
    if len(given) != 1:
        typer.echo("give exactly one of --symbol/--cusip/--description", err=True)
        raise typer.Exit(2)
    key, value = given[0]
    from .engine.client import EngineError

    with _engine(data_dir) as client:
        try:
            res = client.delete("/classifications", key=key, value=value)
        except EngineError as e:
            typer.echo(f"not removed: {e}", err=True)
            raise typer.Exit(2) from None
    typer.echo(f"removed; {_plural(res['snapshots'], 'snapshot')} reclassified")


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
    given = [
        (k, v) for k, v in (("symbol", symbol), ("cusip", cusip), ("description", description)) if v
    ]
    if len(given) != 1 or bool(proxy) == bool(row):
        typer.echo(
            "give exactly one of --symbol/--cusip/--description and one of --proxy/--row", err=True
        )
        raise typer.Exit(2)
    key, value = given[0]
    body = {key: value, "proxy": proxy, "rows": [parse_row(r) for r in row] or None,
            "status": status}  # fmt: skip
    with _engine(data_dir) as client:
        try:
            res = client.post("/classify", body)
        except Exception as e:
            from .engine.client import EngineError

            if isinstance(e, EngineError):
                typer.echo(f"not saved: {e}", err=True)
                raise typer.Exit(2) from None
            raise
    typer.echo(f"saved; {_plural(res['snapshots'], 'snapshot')} reclassified")
    if res["still_unclassified"]:
        typer.echo(f"still unclassified: {res['reason']}")


@app.command("rebuild")
def rebuild_cmd(data_dir: Path = DataDir):
    """Recompute exposure rows for every stored snapshot, using the filing nearest each date."""
    start = time.monotonic()
    with _engine(data_dir) as client:
        res = client.post("/rebuild")
    typer.echo(
        f"rebuilt {_plural(res['snapshots'], 'snapshot')}, {res['rows']} rows, "
        f"{res['unclassified']} unclassified, {time.monotonic() - start:.0f}s"
    )


@app.command("sync")
def sync_cmd(data_dir: Path = DataDir):
    """Process every file in the inbox, refresh stale lookups, write a run report. Starts a run
    in the running engine, or in one this command runs for its own length."""
    with _engine(data_dir) as client:
        started = client.post("/sync")
        if not started["started"]:
            typer.echo("A run is in progress; waiting for it to finish.", err=True)
        last_line = None
        while True:
            snap = client.get("/sync")
            if snap["activity"] and snap["activity"][-1] != last_line:
                last_line = snap["activity"][-1]
                typer.echo(f"  {last_line}", err=True)
            if snap["status"] != "running":
                break
            time.sleep(0.2)
    if snap["status"] != "done":
        typer.echo(snap["reason"] or "The run did not finish.", err=True)
        raise typer.Exit(1)
    report = snap["summary"]
    for f in report["files"]:
        typer.echo(f"{f['name']}: {f['status']}" + (f" ({f['detail']})" if f["detail"] else ""))
    for a in report["accounts"]:
        chg = "" if a["change_cents"] is None else f", change {_fmt(a['change_cents'])}"
        typer.echo(f"  {a['account']}: {_fmt(a['total_cents'])} as of {a['statement_date']}{chg}")
    ns = report["new_securities"]
    typer.echo(
        f"{ns['count']} new security(ies); {report['open_review_items']} open review item(s)"
    )
    typer.echo(f"report: {report['report_file']}")
    raise typer.Exit(1 if any(f["status"] == "failed" for f in report["files"]) else 0)


@app.command("backup")
def backup_cmd(data_dir: Path = DataDir):
    """Write a dated copy of the database to backups/ (the last three are kept)."""
    with _engine(data_dir) as client:
        name = client.post("/backup")["name"]
    typer.echo(f"backup written: {name}")


@app.command("purge")
def purge_cmd(
    overrides: bool = typer.Option(False, "--overrides", help="Also delete overrides.yaml"),
    yes: bool = typer.Option(False, "--yes", help="Skip the typed confirmation"),
    data_dir: Path = DataDir,
):
    """Delete everything about your holdings: accounts, statements read, positions, exposures,
    review items, run history, backups and run reports. Lookups, the SEC contact, the OpenFIGI
    key and (without --overrides) your classifications are kept. Statement files are not
    touched. Cannot be undone; no backup is taken. Refused while a run is going."""
    if not yes:
        typer.echo(
            "This deletes everything the app holds about your holdings. It cannot be undone."
        )
        typer.echo("Your statement files are not touched. Lookups, contact and keys are kept.")
        if typer.prompt("Type PURGE to go on", default="", show_default=False) != "PURGE":
            typer.echo("Nothing was deleted.", err=True)
            raise typer.Exit(1)
    with _engine(data_dir) as client:
        res = client.post("/purge", {"overrides": overrides})
    typer.echo(
        f"purged: {_plural(res['tables_emptied'], 'table')} emptied, "
        f"{_plural(res['files_deleted'], 'backup or report file')} deleted; "
        + ("overrides deleted" if res["overrides_deleted"] else "overrides kept")
    )


@app.command("start")
def start_cmd(
    ui_port: int = typer.Option(8501, "--port", help="The web app's port"),
    address: str = typer.Option("127.0.0.1", "--address", help="0.0.0.0 only inside a container"),
    engine_port: int = typer.Option(None, "--engine-port", help="Default 8502"),
    data_dir: Path = DataDir,
):
    """Run the engine and the web app together. This is what the container runs: engine first,
    the web app once /health answers, a stop signal passed to the engine and waited for, and
    exit if either process ends."""
    from .engine.server import engine_port as default_port
    from .engine.server import engine_url
    from .supervisor import Plan, Supervisor, engine_command, ui_command

    port = engine_port or default_port()
    root = str(Path(data_dir or "data").resolve())
    plan = Plan(
        engine=engine_command(root, port),
        ui=ui_command(ui_port, address),
        health_url=engine_url(port) + "/health",
        env={"PORTFOLIO_ENGINE_URL": engine_url(port)},
    )
    sup = Supervisor(plan)
    sup.install_signals()
    raise typer.Exit(sup.run())


@app.command("engine")
def engine_cmd(
    port: int = typer.Option(None, "--port", help="Default 8502 ($PORTFOLIO_ENGINE_PORT)"),
    data_dir: Path = DataDir,
):
    """Run the engine: the one process that owns the data. It listens on 127.0.0.1 only."""
    from .engine.server import serve

    raise typer.Exit(serve(DataPaths.for_root(data_dir), port=port))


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


# --- ui ---------------------------------------------------------------------------------
@app.command("ui")
def ui_cmd(
    port: int = typer.Option(8501, "--port"),
    address: str = typer.Option("127.0.0.1", "--address", help="0.0.0.0 only inside a container"),
):
    """Start the web app. It has no data folder: it talks to the engine (`$PORTFOLIO_ENGINE_URL`,
    default 127.0.0.1:8502). Nothing is processed until Start importing is pressed."""
    app_py = Path(__file__).parent / "ui" / "app.py"
    env = {k: v for k, v in os.environ.items() if k != DATA_DIR_ENV}  # no data path, ever
    cmd = [
        sys.executable, "-m", "streamlit", "run", str(app_py), "--server.port", str(port),
        "--server.address", address, "--server.headless", "true",
        "--browser.gatherUsageStats", "false",
        # Set, so Streamlit does not ask checkip.amazonaws.com for this machine's public address
        # at start-up (it does when the address is 0.0.0.0 and nothing is set here).
        "--browser.serverAddress", "127.0.0.1",
        # "minimal" hides the Deploy button (which offers to publish the app to Streamlit's cloud)
        # and the developer options in the menu; the default "auto" shows them on localhost.
        "--client.toolbarMode", "minimal",
    ]  # fmt: skip
    if os.environ.get("PORTFOLIO_EXEC_UI"):
        # in a container Streamlit becomes the main process, so a stop signal reaches it
        os.execve(cmd[0], cmd, env)  # noqa: S606
    # a stop signal sent to this command is passed on to the web app, which is a child of it;
    # without that, stopping `portfolio ui` would leave Streamlit running
    child = subprocess.Popen(cmd, env=env)  # noqa: S603
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda signum, frame: child.terminate())
    raise typer.Exit(child.wait())


if __name__ == "__main__":
    app()
