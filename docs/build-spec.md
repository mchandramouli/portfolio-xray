# Portfolio X-Ray — Build Spec

How [design.md](design.md) is laid out in code. The design says what the system does; this says where it lives. If the two conflict, say so and fix whichever is wrong.

## Tooling
| Item | Choice |
|---|---|
| Python | 3.12+ |
| Environment and packaging | `uv`, `pyproject.toml`, `src/` layout |
| CLI | `typer`, entry point `portfolio` |
| Lint and format | `ruff` |
| Tests | `pytest`; no live network (recorded fixtures only) |
| Database | SQLite via the standard `sqlite3` module; plain SQL migrations |
| Excel reading | `xlrd` (legacy `.xls` only). Add `openpyxl` only when a broker exports `.xlsx` |

## Repo layout
```
portfolio-xray/
  CLAUDE.md
  pyproject.toml  uv.lock
  Dockerfile  compose.yaml  start.sh   # one container running `portfolio start`
  config/                      # example files only; real ones live in data/config/
    config.example.yaml
    overrides.example.yaml
    overrides.401k.example.yaml   # nine plan funds from the Fidelity sample
  data/                        # a folder on the user's machine (mounted at /data); git-ignored
    portfolio.db
    config/                    # config.yaml, overrides.yaml, filters.yaml, projection.yaml
    secrets/  reports/  backups/   # backups/ keeps the engine's last three database copies
  statements/                  # a second folder on the user's machine (mounted at /statements)
    inbox/  processed/  failed/
  docs/                        # design, build-spec, user-guide, known-limits, planned, screenshots/ (for the README)
  src/portfolio_xray/
    models.py                  # Position, SecurityInfo, FundInfo, enums
    config.py                  # loads and validates the YAML files
    paths.py                   # data folder layout, inbox override, owner-only permissions
    secrets.py                 # salt and API keys: OS keychain, else an owner-only file
    settings.py                # SEC contact and OpenFIGI key, written by the engine
    db/
      connection.py
      migrate.py               # applies migrations/NNNN_*.sql in order
      migrations/
      repo.py                  # all write SQL lives here
    sources/
      base.py                  # HoldingsSource protocol
      registry.py              # @register_source, entry points, auto-detect
      file_base.py  csv_base.py  xls_base.py
      parse.py                 # shared money, date and symbol parsing
      generic.py  fidelity.py  wealthscape.py  wealthfront.py  wellsfargo.py
    accounts.py                # identity, hashing, naming, close, duplicates
    snapshots.py               # statement semantics, building -> visible, drop guard
    http.py                    # one client: per-host headers and rate limits, record/replay
    freshness.py               # lookup age: what is asked for again, and what a failed refresh keeps
    saved_filters.py           # named filters in filters.yaml
    providers/                 # SecurityDataProvider; yfinance; the cache
    sec/                       # ticker -> series; N-PORT fetch and parse
    figi.py                    # OpenFIGI client
    lookthrough.py             # normalization, fund-of-funds
    classify/                  # precedence, overrides, fund level, equity, bonds, reference sets
    exposure.py                # allocation, largest-remainder rounding, reconciliation
    review.py                  # review queue
    classifying.py             # save an override, reclassify current snapshots, rebuild
    importer.py                # the one import path: detect, parse, snapshot, classify, build
    sync.py                    # one run: inbox scan, import, move files, refresh, report, backup
    progress.py                # MemorySink (the engine's progress), EchoSink (the terminal)
    bundle.py  bundled/        # export and seed the bundled lookups; the shipped bundle
    engine/                    # the one process that owns the data
      server.py                # bind the port first, then open the database; EmbeddedEngine
      app.py                   # FastAPI routes; the client header and Host check
      core.py                  # Engine: start (seed, recover), state, stop
      db.py                    # one write transaction at a time; a read connection per thread
      job.py                   # the sync as a thread: one at a time, stop, in-memory progress
      queries.py               # every read the page needs, as plain rows
      writes.py                # every change the page or the CLI may make
      models.py                # request bodies
      context.py               # wiring: classifier, accounts, look-through
      session.py               # how a command reaches the engine, or runs one for its length
      client.py                # the only way the web app and the CLI reach the engine
    supervisor.py              # `portfolio start`: engine, then web app; stop order; exit if one ends
    projection/                # retirement projection (floats allowed here only)
      history.csv              # yearly stocks, bonds, bills, inflation 1928-2025, fractions
      history.py               # load(): the table and its averages; refuses a bad file
      build_history.py         # python -m ... <histretSP.xls>: workbook -> history.csv
      SOURCES.md               # what each column is, the citation lines
      mix.py                   # asset class -> series; the three weights; unmapped cents
      plan.py                  # Plan, its checks, projection.yaml (working copy, saved plans, atomic save)
      scenarios.py             # the five stress-test stretches of real years
      simulate.py              # the pure Monte Carlo; numpy; this year is an argument
    cli.py
    ui/                        # the web app: no database, no data path
      app.py
      frames.py                # data-frame shaping; no SQL; the Projection view's body, headline, table, figure
      views/                   # processing (the Import view), review, setup, projection
  tests/
    fixtures/
      brokers/<broker>/        # sample exports with fake values
      nport/  figi/  yfinance/ # recorded responses
    engine_helpers.py  browser_helpers.py  old_queries.py
```

## Dependency rules
- `sources/` depends only on `models.py`. A plugin never touches the database, the salt or the network. It returns `Statement`s; `accounts.py` derives the account key.
- Only `http.py`, `providers/`, `sec/` and `figi.py` reach the network.
- `classify/` and `lookthrough.py` read cached data through `db/repo.py`; they do not fetch.
- All write SQL is in `db/repo.py`; all read SQL for the page is in `engine/queries.py`. The migration runner (`db/migrate.py`) is the one exception.

### Engine and web app
- Only `engine/` and `cli.py` build a context or open the database. `engine/server.py` binds the port first, then opens it.
- `ui/` imports `engine/client.py`, `models.py` and its own modules, and nothing else from the package: no `db`, `sqlite3`, `sync`, `importer`, `classifying`, `actions`, `secrets`, `config` or `paths`. A test checks the imports.
- All SQL is in `db/repo.py` and `engine/queries.py`.
- Writes in the engine never overlap: `engine/db.py` lets one write transaction run at a time, by a lock in the process. SQLite's file locks are not relied on.
- The engine's listening socket is the only inbound network surface besides the web app's page.

## Network rules
| Host | Headers | Limit |
|---|---|---|
| `sec.gov`, `data.sec.gov` | User-Agent from `sec_user_agent` in config. No request is made if it is unset | 10 requests a second at most |
| `api.openfigi.com` | Generic client name. Optional API key from the secrets store or `OPENFIGI_API_KEY` | Without a key: 10 jobs per request, 25 requests a minute. With a key: 100 jobs per request, 250 requests a minute. Source: openfigi.com/api/documentation, checked 2026-11-30 |
| Data provider (Yahoo) | The library's own | About 0.34 s per ticker, sequential |

- **Age and failure.** One limit, `lookup_max_age_days` (config, default 90), decides when a stored lookup (fund filing, fund ticker list, security or fund details) is asked for again. A refresh that fails for any reason (no network, an error status, a timeout, a bad answer) leaves the stored data in use and unstamped, so the next run asks again. A host is given up on for the rest of the run after **three failures in a row** (transport error, timeout, 429, 5xx, a provider error); any success resets the count. An offline refusal (`NotRecorded`) or a missing SEC contact takes it out at once. A 404 or a bad answer about one item never counts, and one ticker's error affects that ticker only. A lookup that fails with nothing stored is `missing` (not a failed refresh): the position is fund level or Unclassified, the sync's refresh step asks for it again and reclassifies when it is answered, and the report counts it. A feed answer with no usable filing never replaces a stored filing. When SEC answers the feed and there is no filing and nothing stored that would do, the series is written to `fund_no_filing` with the time; while that mark is younger than `lookup_max_age_days` `NPortStore.ensure` raises "no filing" without a request and the refresh step does not ask (held funds, funds inside funds, saves and rebuilds alike), and the skip is not counted as missing. An older mark is asked again: no filing restamps it, a filing is stored and the mark deleted (storing a filing for a series by any route deletes it). A failed request (refused, a status, a timeout, a bad answer) never stamps. A child fund that cannot be looked up for any reason stays a fund and its parent is still looked through. Each save from the page (`classify`, `rebuild`, `import`) starts with a fresh `Freshness`. The run report carries `refresh_failures` (`failed`, `funds`, `stocks`, `missing`, `hosts`, `oldest_used`, `line`) and `requests` (below); `GET /warnings` repeats `line`, which counts funds, not stocks, and holds no amount. Identifier answers from OpenFIGI do not age: a stored identifier does not change.
- **The web app makes no outside call.** It starts with `--browser.serverAddress 127.0.0.1`, so Streamlit does not ask `checkip.amazonaws.com` for the machine's public address (at start-up for an "External URL" line, or when checking a browser's origin). Usage statistics are off. Only `http.py`, `providers/`, `sec/` and `figi.py` reach the network, and all of them run in the engine.
- **Funds kept whole are not asked for.** The refresh step skips the SEC lookup for a ticker whose every held position `Classifier.keeps_whole` says is never looked through (alternatives, cash and money-market funds, a manual override with rows). `skips_lookthrough` in `classify/precedence.py` is the one rule. A fund with no stored profile is asked as before. Filings already stored for it stay.
- **Request counts.** The run report carries `requests`: for `sec.gov`, `api.openfigi.com` and `data_provider`, `{sent, failed: {total, 429, 5xx, timeout, other}}` for that run, counts only (no URL, ticker or amount). `sent` is requests actually sent (a request refused before sending, such as no SEC contact, is not counted); a data-provider 5xx is counted as `other` because the library hides the status.
- Headers are set per host inside `http.py`. No caller passes a User-Agent.
- The SEC contact is never a literal in code, a fixture, a log line or a commit.
- Recorded fixtures are stored without request headers.
- OpenFIGI results are recorded per request, and misses are stored as well as hits.

## Storage conventions
- **Money:** integer cents (`*_cents`). `Decimal` in Python, never `float`.
- **Quantities and prices:** decimal strings (`TEXT`).
- **Dates:** ISO `TEXT` (`YYYY-MM-DD`); timestamps ISO UTC.
- **Weights:** `REAL`. Dollar amounts are allocated from weights with largest-remainder rounding, so stored cents always reconcile.
- **Account salt:** generated on first run. It is kept in the OS keychain when one exists, and otherwise in `data/secrets/salt`, readable only by the owner (a container has no keychain). If it is lost, files no longer match existing accounts and must be re-linked by hand.

## Schema
The schema is one file, `db/migrations/0001_init.sql`; that file is the truth and this is a copy for reading.

Accounts, statements and exposures:
```sql
CREATE TABLE accounts (
  account_key        TEXT PRIMARY KEY,        -- hash(institution, account number or user-given name)
  institution        TEXT NOT NULL,
  label              TEXT NOT NULL,           -- "Fidelity …1234"; set at import, never changes
  friendly_name      TEXT,                    -- the user's own name, NULL = none; shown in its place
  account_type       TEXT,                    -- NULL = "Unknown type"
  authoritative_source TEXT NOT NULL,
  status             TEXT NOT NULL DEFAULT 'open',   -- open | closed | ignored_duplicate
  closed_on          TEXT,
  duplicate_of       TEXT REFERENCES accounts(account_key),
  number_hash        TEXT                     -- salted hash of the bare number, to spot one account at two institutions
);

CREATE TABLE import_files (
  file_hash    TEXT PRIMARY KEY,
  filename     TEXT NOT NULL,
  source_id    TEXT,
  status       TEXT NOT NULL,                 -- importing | processed | failed | waiting_review
  error        TEXT,
  imported_at  TEXT NOT NULL
);

CREATE TABLE snapshots (
  snapshot_id    INTEGER PRIMARY KEY,
  account_key    TEXT NOT NULL REFERENCES accounts(account_key),
  statement_date TEXT NOT NULL,
  date_source    TEXT NOT NULL,               -- file | mtime | override
  source_id      TEXT NOT NULL,
  file_hash      TEXT REFERENCES import_files(file_hash),
  run_id         INTEGER REFERENCES sync_runs(run_id),
  status         TEXT NOT NULL,               -- building | active | held | incomplete
  cash_included  INTEGER NOT NULL DEFAULT 1,  -- 0 when the source leaves out the cash balance
  imported_at    TEXT NOT NULL
);
-- one visible snapshot per account and date; one `building` row may exist beside the one it replaces
CREATE UNIQUE INDEX idx_snapshots_visible  ON snapshots(account_key, statement_date) WHERE status != 'building';
CREATE UNIQUE INDEX idx_snapshots_building ON snapshots(account_key, statement_date) WHERE status = 'building';

CREATE TABLE positions (
  position_id       INTEGER PRIMARY KEY,
  snapshot_id       INTEGER NOT NULL REFERENCES snapshots(snapshot_id) ON DELETE CASCADE,
  symbol            TEXT,
  cusip             TEXT,
  isin              TEXT,
  description       TEXT NOT NULL,
  security_type     TEXT,
  quantity          TEXT,
  price             TEXT,
  market_value_cents INTEGER,                 -- NULL for a row with no value, and for a non-USD row (kept out of totals)
  currency          TEXT NOT NULL DEFAULT 'USD',
  cost_basis_cents  INTEGER,
  flag              TEXT,                     -- no_value | non_ordinary | non_usd
  raw_row           TEXT NOT NULL             -- every field of the original row as JSON; account number masked, account name left out
);

CREATE TABLE securities (
  security_id  TEXT PRIMARY KEY,              -- share-class FIGI, else composite FIGI, else "CUSIP:…", else "TICKER:…"
  figi TEXT, ticker TEXT, cusip TEXT, isin TEXT,
  name         TEXT,
  security_type TEXT,
  country      TEXT,
  sector       TEXT,
  market_cap   INTEGER,
  maturity_date TEXT,
  provider     TEXT,
  fetched_at   TEXT
);

CREATE TABLE fund_profiles (                  -- fund-level data from the provider
  fund_ticker        TEXT PRIMARY KEY,
  name               TEXT,
  category           TEXT,                    -- Morningstar category
  asset_classes      TEXT,                    -- JSON: stock / bond / cash %
  sector_weightings  TEXT,                    -- JSON
  top_holdings       TEXT,                    -- JSON
  fetched_at         TEXT
);

CREATE TABLE exposures (
  exposure_id     INTEGER PRIMARY KEY,
  snapshot_id     INTEGER NOT NULL REFERENCES snapshots(snapshot_id) ON DELETE CASCADE,
  position_id     INTEGER NOT NULL REFERENCES positions(position_id) ON DELETE CASCADE,
  source_holding  TEXT NOT NULL,              -- symbol or description of the position
  security_id     TEXT REFERENCES securities(security_id),   -- NULL for fund-level rows
  underlying_name TEXT NOT NULL,
  asset_class     TEXT NOT NULL,
  region TEXT, market_type TEXT, cap TEXT, style TEXT, sector TEXT,
  bond_type TEXT, maturity_bucket TEXT,       -- unknown dimension = 'Unknown'
  alt_type TEXT,                              -- only for asset class 'Alternatives'
  method          TEXT NOT NULL,              -- manual | proxy | lookthrough | fund_level | reference | heuristic | unclassified
  value_cents     INTEGER NOT NULL,
  data_as_of      TEXT,
  note            TEXT,                       -- e.g. the proxy used, or the override matched
  estimate        INTEGER NOT NULL DEFAULT 0  -- 1 when the override behind this row has status estimate
);

CREATE TABLE review_items (
  item_id     INTEGER PRIMARY KEY,
  kind        TEXT NOT NULL,
  ref         TEXT NOT NULL,                  -- JSON pointing at the file, snapshot, position or security
  status      TEXT NOT NULL DEFAULT 'open',   -- open | resolved | dismissed
  created_at  TEXT NOT NULL,
  resolved_at TEXT
);

CREATE TABLE file_account_names (            -- the name a user gave a file with no account number
  file_hash   TEXT PRIMARY KEY,
  name        TEXT NOT NULL,
  created_at  TEXT NOT NULL
);

CREATE TABLE sync_runs (
  run_id      INTEGER PRIMARY KEY,
  started_at  TEXT NOT NULL,
  finished_at TEXT,
  status      TEXT NOT NULL DEFAULT 'running',   -- running | done | failed | interrupted
  report      TEXT                               -- JSON run report
);
```

Lookups (the tables the bundle seeds, except `fund_no_filing`):
```sql
CREATE TABLE funds (
  fund_ticker TEXT PRIMARY KEY,
  cik TEXT, series_id TEXT, class_id TEXT,
  fetched_at TEXT
);

CREATE TABLE fund_filings (                   -- one row per period; never overwritten
  filing_id    INTEGER PRIMARY KEY,
  series_id    TEXT NOT NULL,
  period_date  TEXT NOT NULL,
  accession_no TEXT NOT NULL,
  other_derivatives_weight REAL,
  fetched_at   TEXT NOT NULL,
  UNIQUE (series_id, period_date)
);

CREATE TABLE fund_no_filing (                 -- SEC said "no filing" for this series, at checked_at
  series_id  TEXT PRIMARY KEY,                -- not a column on funds: that table is replaced on refresh
  checked_at TEXT NOT NULL                    -- not a bundle table: never seeded, never exported
);

CREATE TABLE fund_holdings (
  filing_id      INTEGER NOT NULL REFERENCES fund_filings(filing_id) ON DELETE CASCADE,
  line_no        INTEGER NOT NULL,
  security_id    TEXT REFERENCES securities(security_id),
  name           TEXT NOT NULL,
  cusip TEXT, isin TEXT,
  value_cents    INTEGER NOT NULL,
  bucket         TEXT NOT NULL,               -- included | other | lending_collateral
  weight         REAL,                        -- value / (included + other); NULL for lending_collateral
  asset_category TEXT, issuer_category TEXT, country TEXT, maturity_date TEXT,
  payoff_profile TEXT,                        -- 'other' = has a derivative element, or payoff is not Long
  child_series_id TEXT,                       -- set when the row is a registered fund to look through
  PRIMARY KEY (filing_id, line_no)
);

CREATE TABLE identifier_map (                 -- OpenFIGI results, including misses
  id_type TEXT NOT NULL, id_value TEXT NOT NULL,
  security_id TEXT,                           -- NULL = looked up, not found
  fetched_at TEXT NOT NULL,
  PRIMARY KEY (id_type, id_value)
);

CREATE TABLE reference_sets (                 -- rebuilt when a reference ETF filing refreshes
  set_name TEXT NOT NULL,                     -- cap:large, style:growth:mid, …
  security_id TEXT NOT NULL,
  period_date TEXT NOT NULL,
  PRIMARY KEY (set_name, security_id)
);
```

- **Current view:** a SQL view `v_current_exposures` joins `exposures` to the snapshot with the latest `statement_date` per open account, where status is `active` or `incomplete`. It carries `account_key`, `account_type`, `institution` and `statement_date`.
- **Invariant:** for every position with a market value, `SUM(exposures.value_cents) = positions.market_value_cents`. Checked after every build; a mismatch fails that position.

- **Snapshot being built:** `write_snapshot` inserts the snapshot as `building`. After `build_snapshot` reconciles, one transaction removes any snapshot it replaces (same account and date) and sets the final status: `active`, `incomplete` or `held`. Every query, view, the drop guard's "previous snapshot" and `portfolio rebuild` ignore `building`. Stale-run recovery deletes every `building` snapshot.
- **Commits while importing:** during a run the importer commits after each position. This is safe only because the snapshot is `building`.
- **Helper views:** `v_accounts` adds `shown_name` to each account (`COALESCE(friendly_name, label)`), the one place that rule lives; `v_current_snapshots` gives the current snapshot per open account, with `label`, `friendly_name` and `shown_name`; `v_current_exposures` is built on it.
- **Review items follow their snapshot:** replacing or discarding a snapshot closes its open review items.
- **Schema changes before beta:** edit `0001_init.sql` in place. There is one schema file and no upgrade path: after a schema change the database is deleted and the statements are re-imported. Upgrade migrations start at beta, when other people have databases worth keeping. The runner already applies numbered files in order, so nothing needs building until then.

### Review item kinds
`failed_file`, `unnamed_account`, `unknown_account_type`, `duplicate_account`, `drop_guard`, `row_no_value`, `non_ordinary_row`, `non_usd`, `unclassified`, `agent_proposal` (not produced yet; see planned.md)

## Exposure rows by method
| Method | Rows produced for one position |
|---|---|
| `manual` | As given in `overrides.yaml`: one row, or several with weights |
| `proxy` | The rows the proxy ticker would produce (look-through or fund-level), scaled to this position's value. `source_holding` stays the real holding |
| `lookthrough` | One row per resolved underlying stock; one row per bond group (bond type × maturity bucket × region) with no underlying security; plus one "Other (N names)" row and one "Other/Derivatives" row per fund where they apply. `data_as_of` is the date of the filing each row came from |
| `fund_level` | No underlying security. The fund's value is split by `asset_classes`; the equity slice is split again by `sector_weightings`. Region, cap, style and bond type come from the category lookup table |
| `reference` | One row for a directly held stock placed by the reference sets (region, cap, style). `market_type` is "US" on US rows |
| `heuristic` | One row. Stocks the sets do not place, plus cash, alternatives and private equity from text. A stock the sets do not place gets its size from market-cap breakpoints taken from the sets, and style "Blend" |
| `unclassified` | One row at full value, asset class "Unclassified" |

Fund-level rows assume a fund's sector mix is the same across its asset-class slices. Look-through removes that assumption.

## Broker format notes

### Wealthscape positions CSV
Fixture: `tests/fixtures/brokers/wealthscape/Portfolio_Positions_Nov-29-2026_910PMET.csv`. It was made from a real export with fake account numbers and altered quantities, values, costs and gains. Header, column order, encoding, quoting and quirks are unchanged; the footer is shortened.

| Finding | What the parser must do |
|---|---|
| One file holds many accounts (8 in the fixture, 206 rows) | Group rows by "Account Number" and write one snapshot per account |
| No statement date in the file | Read it from the filename: `Portfolio_Positions_<Mon>-<DD>-<YYYY>_<time>ET.csv` |
| Encoding is Windows-1252, not UTF-8 | Open with `cp1252` |
| "Currency Code" header appears nine times | Read columns by position, not by name. Detect the layout from the full ordered header |
| Every field is quoted; numbers look like `"1,547.071"`, `"$1,360.30"`, `"-$26.70"` | Strip `$` and commas; keep the sign |
| One description is `="PHILLIPS 66"` | Strip the Excel `="…"` wrapper |
| Data ends at the line `>>  Custodied by a Third Party`, followed by ~130 lines of disclaimers | Stop at the first line that does not have 30 fields |
| No total line | Nothing in the file to reconcile against. Reconcile exposures to the parsed positions |
| Quantity × price differs from market value by a few cents on some rows | Take "Recent Market Value" from the file. Never compute it |
| "Account Type" is `Cash` or `Margin` | This is the position's margin type. Do not use it as the account type |
| "Security Type" `Common Stock/ETF` covers both | Decide stock vs. ETF from the data provider |
| "Security Type" `Mutual Fund` also covers the bank sweep (`QPTRQ`), a money market fund (`WMPXX`) and a private-markets fund (`XPMSX`) | Detect cash and private equity by symbol and description, not by type |
| "Security Type" `Unit` is used for REITs | Treat as stock |
| "Cost" and "Gain/Loss" are blank for cash rows | Cost basis is optional |
| "Security ID" equals "Symbol" on every row; no CUSIP column | Use "Symbol" |
| Foreign price and value columns are empty; currency is always USD | Read the currency column anyway and apply the non-USD rule |
| Symbols use the broker's form (e.g. `BRKB`) | See symbol normalization below |

Columns used, by position (0-based): 2 account number, 3 description, 5 recent quantity, 6 recent price, 7 currency, 10 recent market value, 15 cost, 27 security type, 29 symbol.

### Fidelity positions CSV
Fixture: `tests/fixtures/brokers/fidelity/Portfolio_Positions_Nov-29-2026.csv`. It was made from a real export with a fake account number and plan name and altered quantities, values, costs and gains. Descriptions, CUSIPs, prices, layout, encoding and footer are unchanged.

The fixture is a workplace 401(k) account, so it shows plan funds only. A brokerage-account export (tickers, `SPAXX**`, a filled "Type" column, several accounts) has not been seen yet; the plugin must not assume those are absent.

| Finding | What the parser must do |
|---|---|
| UTF-8 with a byte-order mark, CRLF line endings | Open with `utf-8-sig` |
| Header has 16 columns; every data row has 17 (trailing comma) | Ignore the extra empty field |
| Data ends at the first blank line, followed by quoted disclaimer lines | Stop at the blank line |
| Last line is `"Date downloaded Nov-29-2026 at 9:36 p.m ET"` | Read the statement date from it; the filename carries the same date as a fallback |
| "Symbol" is blank on six rows and a 9-character CUSIP on three; there are no tickers | Blank → `symbol` and `cusip` both empty, identified by description. 9 characters with a digit → `cusip`. Otherwise → `symbol` |
| The holdings are plan funds and collective trusts (`VANG 500 INDEX TRUST`, `STABLE VALUE ACCOUNT`, `BTC LPATH IDX 2030 M`) | Not in N-PORT and unknown to the data provider. They classify through a proxy or a manual override (see design) and are otherwise "Unclassified" |
| "Account name" is the plan name (`… 401K PLAN`) | Use it for the label. Suggest the account type from it (401k, IRA, Roth, HSA) and let the user confirm |
| "Type" is blank on every row | Optional. Never rely on it |
| Money has `$` and no thousands separator; gains carry `+` or `-` (`+$12225.52`, `-$378.00`); percents end in `%` | Strip `$`, `+`, `%` and commas; keep the sign |
| "Last price" can have four decimals (`$10.4004`) | Keep as given |
| Quantity × price differs from "Current value" by a cent or more on some rows | Take "Current value" from the file. Never compute it |
| No total line; "Percent of account" sums to about 100 | Nothing to reconcile against in the file |

Columns used: Account number, Account name, Symbol, Description, Quantity, Last price, Current value, Cost basis total, Type.

### Wealthfront open tax lots CSV
Fixture: `tests/fixtures/brokers/wealthfront/open-tax-lots-2026-11-29.csv`. It was made from a real export with a fake account id and altered quantities, values, costs and gains. Symbols, names, acquisition dates, layout and quoting are unchanged.

| Finding | What the parser must do |
|---|---|
| The file lists tax lots, not positions (193 lots, 99 symbols in the fixture) | Sum quantity, market value and cost basis per symbol into one `Position` each |
| Line 1 is `XXXX<last 4> as of MM/DD/YYYY`; the header is line 2 | Detect the format from line 1 plus the line-2 header. Read the account id and statement date from line 1 |
| The date in line 1 (11/27) differs from the date in the filename (11-29) | Use line 1. The filename date is the download date |
| Only the last four characters of the account id are given | Account identity is institution + those four characters |
| One account per file | One snapshot per file |
| No cash row: the file holds open lots only | The account's cash is missing. Mark the snapshot as "cash not included" and show that in the coverage panel |
| No price and no security-type column | Leave `price` empty. Decide stock vs. ETF from the data provider |
| Seven columns, plain UTF-8/ASCII, names quoted only when they contain a comma, no footer, no total line, no trailing newline | Standard CSV reading; reconcile to the summed lots |
| Quantities have eight decimals; many lots are tiny fractions | Keep full precision in `Decimal` |
| Symbols use a dot for share classes (`BRK.B`) | See symbol normalization below |
| Direct-indexing stocks sit beside ETFs (`VB`, `VTEB`, `SCHF`, `VWO`, `VTIP`, `DGRO`, …) | Stocks need no look-through; ETFs do |

Columns: Symbol, Display Name, Date acquired, Cost Basis, Quantity, Market Value, Unrealized Gain/Loss.

### Wells Fargo Advisors positions workbook (.xls)
Fixture: `tests/fixtures/brokers/wellsfargo/WFA_Portfolio_Positions_112926_2141.xls`. It was made from a real export with a fake account number and nickname and altered shares, values, costs, gains, income and totals. Symbols, descriptions, prices and cell positions are unchanged. The copy lost the merged cells of the footnote rows and one trailing empty row; nothing the parser reads.

The fixture has two sections (cash and ETFs). Other sections (stocks, mutual funds, fixed income, options) have not been seen; the plugin must not assume their columns.

| Finding | What the parser must do |
|---|---|
| A real binary Excel file (BIFF8), one sheet named `WFA_Positions` | Read with `xlrd`. Detect by the sheet name and the title lines, not the extension |
| Title lines above the data: `Priced as of  Close on MM/DD/YYYY`, `Nick Name: …`, `Account Number: *NNNN` | Statement date from "Priced as of". Account id is the last four digits. The nickname is the account label |
| The filename (`WFA_Portfolio_Positions_MMDDYY_HHMM.xls`) carries the download time | Do not use it for the statement date unless "Priced as of" is missing |
| One section per asset type: a title row, its own header row, data rows, then a `Total <section>` row | Parse section by section. Read columns by that section's header names |
| Sections have different columns: cash has 2 (Description, Market Value); ETFs has 30 | Require only Description and Market Value. Symbol, Shares, Last Price and Total Cost are optional |
| The section name gives the security type (`ETFs`, `Cash/Cash Alternatives & Margin`) | Map the section name to `security_type`. An unknown section is still imported, with type `OTHER` |
| Header names carry footnote digits (`Total Cost1`, `Unrealized Gain/Loss ($)1`) | Strip a trailing footnote digit before matching |
| The cash row has no symbol and a description padded with spaces (`Bank Deposit Sweep   …`) | Strip whitespace; classify as cash |
| A `Total Portfolio` block gives the account total, and each section has a total row | Reconcile the parsed positions against both. A mismatch marks the snapshot incomplete |
| Amounts are numeric cells; percents are fractions (`0.0362`); dates are text; `N/A` and `Detail` are placeholders | Convert floats to `Decimal` through `str()`. Treat `N/A` and `Detail` as empty |
| `Cash/Margin` column | The position's margin type. Do not use it as the account type |
| Footnote text follows the `Total Portfolio` block | Stop reading after that block |
| One account per file; no account type | One snapshot per file. Ask for the account type once |

Columns used in the ETFs section: Description, Symbol, Last Price ($), Market Value, Shares, Total Cost.

### Symbol normalization
Brokers and data providers write some symbols differently (`BRKB` at Wealthscape, `BRK.B` at Wealthfront, `BRK/B` at OpenFIGI, `BRK-B` at Yahoo). The same security held at two brokers must resolve to one `security_id`. `Position.symbol` keeps the broker's form. Each provider maps it to its own form through one function, backed by a small alias table that the user can extend in `overrides.yaml`.

## Engine API
Local HTTP, JSON. Default address `127.0.0.1:8502`; `PORTFOLIO_ENGINE_URL` tells a client where it is.

| Rule | Detail |
|---|---|
| Money | Integer cents |
| Never returned | A clear account number, the SEC contact, an API key. `GET /state` says only whether each is set |
| Errors | A plain sentence with no values in it, and a status code. Never a stack trace |
| Client header | Every request carries `X-Portfolio-Client`. Without it, or with a `Host` that is not the engine's own, the answer is 403 |
| File names | Long digit runs masked, as in progress text |

| Group | Endpoints |
|---|---|
| Health and state | `GET /health`; `GET /state` (contact set, key set, counts, the inbox folder as the user knows it) |
| Sync | `GET /inbox`; `POST /sync` (returns `run_id`, `started`); `GET /sync` (the running or latest run: status, files, stage, estimate, activity, reason, summary) |
| Portfolio reads | Exposure rows with filters, filter choices, coverage, look-through coverage, overlap inputs, warnings. One endpoint per data set the page needs |
| Review reads | Accounts for editing, files that need a name, open review items, unclassified holdings |
| Writes | SEC contact, OpenFIGI key (save, clear), account name and type, name a waiting file, confirm or discard a held statement, dismiss an item, save a classification |
| Maintenance | `POST /backup`, `POST /rebuild`, `POST /purge` |

### Reads
| Path | Returns |
|---|---|
| `GET /health` | `{ok, ready}` |
| `GET /state` | `{contact_set, openfigi_key_set, counts{accounts, current_snapshots, current_positions, open_review_items}, inbox, recovered}` |
| `GET /inbox` | The files waiting: `[{name, size_bytes, source_id}]`. `name` has long digit runs masked; no path |
| `GET /exposures?account=&account_type=&institution=` | `{columns, rows}` of current exposure rows. Each filter may repeat. A missing dimension reads `Unknown`, a missing account type `Unknown type` |
| `GET /filters` | `[{account_key, label, institution, account_type}]` for the filter modal. `label` is the shown name: the friendly name when set, else the label |
| `GET /coverage/accounts` | One row per current account: shown name, institution, type, statement date, date source, status, cash included, value in cents |
| `GET /coverage/lookthrough` | One row per look-through fund: oldest and newest filing date, value, tail and Other cents |
| `GET /coverage/unclassified` | Why each Unclassified holding is: holding, reason, value, account label |
| `GET /warnings` | Plain sentences (stale, mixed dates, incomplete, cash not included) |
| `GET /review/counts` | `{by_kind, held_snapshots}` |
| `GET /review/accounts` | Open accounts for naming and typing, with `label`, `friendly_name`, `shown_name`, `statement_date` (the holdings' date) and `imported_at` (the full UTC timestamp the app read that statement; the page turns it into the user's own date); both null with no visible snapshot. Ordered by `label` only (institution and last four), so a row does not move when it is typed or renamed; the page draws them in this order |
| `GET /classifications` | Every entry of `overrides.yaml`: `{key, value, proxy, rows, status}` and the held holding it applies to now: `description` and `value_cents` (None and 0 when it applies to nothing held) |
| `GET /projection/start` | query `filter` (optional: a saved filter's name) | `{filter, start_cents, mix, unmapped_cents, accounts, open_accounts}` over every open account, or the accounts the filter selects now (`q.class_totals(conn, filters)`, `q.count_accounts`); 400 with the gone sentence for a name with no live saved filter (never widened to all accounts), or the mix's sentence when no stocks, bonds or cash are left |
| `GET /projection/mix-return` | query `filter` (optional, as above), `stocks`, `bonds`, `bills`, `inflation`, each optional, percent, -20 to 40 (the plan's slider range) | `{compounded, history, after_inflation}` in percent. `compounded`: the compounded return of the mix-weighted yearly returns of the series as shifted (rebalanced every year); `history`: the same with no slider; `after_inflation`: (1 + compounded) ÷ (1 + the compounded inflation as shifted) − 1. A value out of range or one no shift can reach: 400 with a sentence; no mix: the sentence `GET /projection` gives. No simulation, nothing saved |
| `GET /projection` | `{plan, plan_problem, averages{stocks,bonds,bills,inflation: {simple, compounded}} (percent), start_cents, mix{stocks,bonds,bills}, unmapped_cents, history_years, plans[{name, plan}], plans_left_out, scenarios[{key, label, first_year, last_year, years[{year, stocks, bonds, bills, inflation}]}] (percent)}`. `plan` (the working copy, with `from_plan` when set) is null before a run, or when the file's one entry is not a valid plan (`plan_problem` then says "The saved plan could not be read; your next run replaces it."; it is null otherwise); `mix` is null with no stocks, bonds or cash; 400 for a projection file that holds more than one plan |
| `GET /saved-filters` | The live named filters in file order: `{name, accounts, account_types, institutions}`. One with nothing left to select is never listed and is deleted from the file (`saved_filters.is_live`, `prune`) on an account close, an account-type change, a discarded held statement and engine start |
| `GET /review/files` | Files that need an account name, with the name given so far |
| `GET /review/items` | Open items that have no screen of their own: `{item_id, kind, ref}` |
| `GET /unclassified` | Current Unclassified holdings, one row per security, biggest first |
| `GET /sync` | The running or latest run: `{run_id, status, started_at, files[], stage, activity[], reason, summary}` |
| `POST /sync` | Starts a run, or returns the running one: `{run_id, started}` |

### Writes
Bodies are JSON; unknown fields are refused (422). Errors are `{error: "a plain sentence"}`.

| Path | Body | Does |
|---|---|---|
| `POST /settings/contact` | `{contact}` | Saves the SEC contact to `config.yaml` (owner-only); look-through turns on from the next run. Returns `{contact_set: true}`, never the value |
| `POST /settings/openfigi-key` | `{key}` | Saves the key in the secrets store. Returns `{openfigi_key_set, stored_in}`, never the key |
| `DELETE /settings/openfigi-key` | | Removes it from the keychain and the file |
| `POST /accounts/{account_key}/name` | `{name}` | Sets the friendly name (spaces squeezed). An empty name clears it. The label is never changed |
| `POST /accounts/{account_key}/type` | `{account_type}` | Sets the type; closes its `unknown_account_type` item |
| `POST /files/{file_hash}/name` | `{name}` | Records the name for a file with no account number; the next run imports it and closes its `unnamed_account` item |
| `POST /snapshots/{snapshot_id}/confirm` | | Makes a held statement current |
| `POST /snapshots/{snapshot_id}/discard` | | Deletes a held statement and forgets its file, so the same file imports again |
| `POST /review/items/{item_id}/dismiss` | | Dismisses an item |
| `POST /classify` | `{symbol\|cusip\|description, proxy\|rows, status}` | Saves an override and reclassifies the current snapshots |
| `DELETE /classifications?key=&value=` | | Removes one saved classification (`key` is `symbol`, `cusip` or `description`) and reclassifies the current snapshots in the same write; 400 when there is none |
| `POST /projection/run` | `{filter (optional saved filter name), people[{birth_year, retire_year, plan_to_age, ss_cents, ss_start_age}] (1 or 2), savings_cents, withdrawal_cents xor withdrawal_percent, sliders{stocks,bonds,bills,inflation: percent}}` | Validates, runs 10,000 paths, saves the plan to `projection.yaml`, answers `{success_rate, paths, years, ages[person][year], nominal{p10,p50,p90}, today{p10,p50,p90}, withdrawn{nominal, today}}` in integer cents (`withdrawn`: one entry per year, `null` before retirement: the median planned withdrawal after Social Security). A refused plan saves nothing: a birth year after this year, a retirement year before the birth year, a plan that has ended, a plan-to age below any person's age this year (equal is accepted), or a `projection.yaml` that cannot be read (not UTF-8, a folder, not YAML) or holds more than one plan (400 "The projection file could not be read." or the more-than-one sentence, the file untouched). A file with one entry that is not a valid plan is replaced. Error text holds no number from the plan. The body may hold `from_plan` (written into the working copy; a run never writes a saved plan) and `scenario {key, age}` (a key not in the table, or an age outside your age this year to your plan-to age, is a 400 sentence). With a stretch the answer gains `scenario {key, label, age, first_year, last_year, start_year, end_year, without_success_rate}`; without one it has no such key |
| `POST /projection/plans` | `{name, plan}` (the plan as a run's body) | Validates exactly as a run does (this year included), saves under the name (replacing one of that name), makes the working copy that plan with `from_plan` the name, simulates nothing; answers `{saved: name}`. 400 with a sentence: a plan a run would refuse, the name "default" in any case, an empty name, a 51st plan, an unreadable file; the file untouched |
| `DELETE /projection/plans/{name}` | | Removes it; a working copy whose `from_plan` is the name loses the key; 404 with a sentence when there is none |
| `POST /saved-filters` | `{name, accounts[], account_types[], institutions[]}` | Saves a named filter in `filters.yaml`; a name that exists is replaced in its place. Accounts must be account keys; a label or number is refused |
| `DELETE /saved-filters/{name}` | | Deletes one; 400 when there is none |
| `POST /backup` | | Writes a database copy to `backups/`, keeps the last three |
| `POST /rebuild` | | Recomputes every stored snapshot's exposure rows |
| `POST /purge` | `{overrides: bool}` | Empties every user table, deletes `backups/` and `reports/` (and `overrides.yaml` when `overrides`), leaves lookups, config, secrets and statement files. One write transaction; refused with 400 while a run is going. No backup first. Returns counts only: `tables_emptied`, `files_deleted`, `overrides_deleted` |
| `POST /sync` | | Starts a run (see reads) |
| `POST /accounts/{account_key}/close` | `{on}` | Closes an account from a date; history is kept |
| `POST /review/items/{item_id}/resolve` | | Marks an item done. For a held statement this confirms the drop is real |
| `POST /review/items/{item_id}/dismiss` | | For a held statement this discards it |
| `POST /import` | `{path, as_of, account_name, force}` | Imports one statement by path (the command line's `import`); refused while a sync runs |
| `GET /accounts` | | Every account with `label`, `friendly_name`, `shown_name`, its status and latest statement (for the command line) |
| `GET /review/list?status=` | | Review items of every kind (for the command line) |

A write waits its turn behind the in-process write lock: during a run it waits for the file being imported to commit, then succeeds.

Reads use a read-only connection and never wait for a writer. They return committed rows only, so a snapshot still `building` is never in them. The data-frame shaping the page does (drill, top names, overlap, method shares) is done in the web app from `/exposures`, in `ui/frames.py`.

Environment: `PORTFOLIO_ENGINE_URL`, `PORTFOLIO_ENGINE_PORT`, `PORTFOLIO_INBOX_LABEL` (the inbox path to show the user; the container sets it to the host folder).

CLI through the engine: `import`, `sync`, `backup`, `rebuild`, `accounts`, `review` and `classify` call the engine at `$PORTFOLIO_ENGINE_URL` (default `127.0.0.1:8502`). With none running, a command starts one in its own process, taking the port first, and stops it when the command ends. Two commands at once: the one that takes the port is the engine, the other becomes its client (a `sync` that finds a run going waits for it and prints its report).

CLI: `portfolio engine` starts the engine; `portfolio ui` starts the web app; `portfolio start` starts both and is what the container runs: it starts the engine, waits for `/health`, starts the web app, passes a stop signal to the engine and waits for it to finish, and exits if either process ends. Commands that need the data call a running engine, or act as the engine for the length of the command.

## Config files (`data/config/`)
| File | Content |
|---|---|
| `config.yaml` | `keep_processed`, `stale_account_days`, `lookup_max_age_days` (default 90: age after which a stored lookup is checked again), `mixed_dates_days`, `drop_guard_pct`, `cd_short_as_cash`, `stable_value_as`, `sec_user_agent` (contact for SEC requests; no default), `llm_enabled`. The optional OpenFIGI key is in the secrets store (or `OPENFIGI_API_KEY`), not here. Clearing it removes it from the keychain and the file |
| `overrides.yaml` | Manual classifications and symbol aliases. Format below. Written by the classify screen as well as by hand |
| `projection.yaml` | `plans:`: one entry without `name` (the working copy: the last run, with `from_plan` and `scenario` when set) and entries with `name` (saved plans). Birth years, amounts in cents, slider values. No account key, label or contact. Written by the engine, owner-only; kept by a purge |
| `filters.yaml` | Named filters for Portfolio's filter modal: a name, account keys, account types and institutions. No label, number, amount or contact. Written by the modal; kept by a purge |

### `overrides.yaml` format
```yaml
overrides:
  - match: {description: "VANG 500 INDEX TRUST"}   # exactly one of symbol, cusip, description
    proxy: VOO                                      # either a proxy ticker ...
    status: confirmed                               # confirmed (default) | estimate
  - match: {cusip: "09261F630"}
    rows:                                           # ... or classification rows with weights
      - {asset_class: US Equity, region: US, cap: Mid, style: Growth, weight: 0.5}
      - {asset_class: US Equity, region: US, cap: Small, style: Growth, weight: 0.5}
    status: estimate
aliases:
  BRKB: BRK-B                                       # broker symbol -> provider symbol
```
- Match order: symbol, then CUSIP, then description; case-insensitive.
- Row fields: `asset_class`, `weight`, and optionally `region`, `market_type`, `cap`, `style`, `sector`, `bond_type`, `maturity_bucket`, `alt_type`.
- The classify screen rewrites this file. It must keep entries it did not touch and write atomically (temp file, then rename).
- A proxy ticker must be known to the provider. In tests it must be in the recorded fixture.

## Data folders
All paths hang off one data folder: `./data` by default, `--data-dir` or `PORTFOLIO_DATA_DIR` to change it.

These are for tests only, and unset in normal use: `PORTFOLIO_PROVIDER_FIXTURE` makes the engine answer provider lookups from a recorded JSON file; `PORTFOLIO_PROVIDER_DELAY` adds seconds to each lookup (a slow run to watch); `PORTFOLIO_HTTP_OFFLINE` makes every outbound request fail at once; `PORTFOLIO_UI_DELAY` (read by the web app) adds seconds inside each "working" spinner so a test can see its sentence; `PORTFOLIO_BUNDLE` points at another bundle file or none.

| Path | Content |
|---|---|
| `portfolio.db` | The database |
| `config/` | `config.yaml`, `overrides.yaml`, `filters.yaml`, `projection.yaml` |
| `secrets/` | Salt and API keys when no OS keychain exists; owner-only |
| `inbox/`, `processed/`, `failed/` | Statement files. `PORTFOLIO_INBOX_DIR` can point the inbox at a separate folder |
| `reports/`, `backups/` | Run reports and database copies |

In the container the data folder and the statements folder are two host folders mounted at `/data` and `/statements`. Nothing else in the container holds state. The data folder is 0700 and its files 0600, set by the engine when it creates them. A full backup is a copy of the data folder while the app is stopped; the engine's own copies in `backups/` are database files only and do not hold the key in `secrets/`.

## CLI
| Command | Purpose |
|---|---|
| `portfolio import <files…> [--as-of DATE]` | Parse files, write snapshots, build exposures |
| `portfolio accounts list \| name \| set-type \| close` | Manage accounts. `name` sets the friendly name (empty clears it); an account is found by key prefix, label or friendly name |
| `portfolio review list \| resolve \| dismiss` | Work the review queue |
| `portfolio ui` | Start the Streamlit app |
| `portfolio classify list \| set \| saved \| remove` | List Unclassified holdings; save an override; list the saved ones with their held value; remove one and reclassify |
| `portfolio rebuild` | Recompute exposures for stored snapshots |
| `portfolio sync` | Inbox scan + import + refresh + run report, writing progress as it runs |
| `portfolio bundle export` | Write the lookup cache tables to one compressed file |
| `portfolio backup` | Dated copy of the database |
| `portfolio purge [--overrides] [--yes]` | Delete everything about your holdings (type `PURGE` to confirm, or `--yes`); through the engine; refused during a run |
| `portfolio engine`, `portfolio start` | Run the engine alone; run the engine and the web app together (what the container runs) |

`sync` wraps the same import function as `portfolio import`; there is one import path.
