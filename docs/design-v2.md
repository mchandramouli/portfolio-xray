# Portfolio X-Ray — Design v2

Supersedes [design.md](design.md) (v1), which is kept unchanged for reference. This document is complete on its own; the first section lists what changed.

Companion documents: [build-spec.md](build-spec.md) (repo layout, schema, CLI), [tasks.md](tasks.md) (task list), [deviations.md](deviations.md) (departures from this design).

## Changes from v1

| # | v1 problem | v2 change | Section |
|---|---|---|---|
| 1 | No way to get from a fund ticker to its N-PORT filing | Ticker → CIK / series / class map from SEC | Look-through |
| 2 | Snapshots per source allowed double counting and partial overwrites | Snapshots per account, one authoritative source per account | Accounts and snapshots |
| 3 | Fund-level and look-through classification could disagree | Fixed precedence; every exposure row records its `method` | Classification |
| 4 | N-PORT weights don't sum to 100% (derivatives, shorts, collateral) | Normalization rule and an "Other/Derivatives" bucket | Look-through |
| 5 | Cap by fixed $ thresholds, style by P/B and P/E | Cap and style from index membership (reference ETFs) | Classification |
| 6 | International names resolve poorly to tickers | Region from N-PORT country; cap/style from the fund category | Classification |
| 7 | Sunburst drill assumed to work in Streamlit | Drill driven by breadcrumb state, 2–3 levels per view, leaves in a table | UI |
| 8 | MCP sources assumed to be config-only | YAML mapping for simple servers, adapter class for the rest | Ingestion |
| 9 | Riskiest work (N-PORT, identifiers) deferred to phase 2 | Phase 0 spike; fact table at underlying-security grain from day one | Phases |

Also new in v2:
- Directly held bonds and CDs are in scope.
- `Position` has more fields; market data sits behind a provider interface.
- Additions: developed/emerging split, coverage panel, target allocation and drift, bond maturity buckets, account-type view.
- A one-shot `sync` command with an inbox folder, and an optional agent layer (no long-running process).
- Made explicit after review: a snapshot is a full statement and never a delta, ordering is by statement date, sharp drops are held for review, history is stored as computed, and processed files can be deleted under a retention setting.
- Unknown securities never reject a file: they are kept at full value in an "Unclassified" bucket and resolved later through overrides or the agent.
- Account rules made explicit: closing an account, stale and mixed statement dates, no repricing, files without an account number or type, the same account seen through two institutions, non-ordinary rows, and non-USD positions.
- Added after reviewing a real Wealthscape export: an "Alternatives" asset class with an `alt_type`, and the statement date read from the filename when the file has none.
- Added after reviewing a real Wealthfront export: tax lots are summed into positions, and a snapshot from an export with no cash balance is flagged "cash not included".
- Added after reviewing a real Wells Fargo Advisors export: file plugins cover Excel workbooks as well as CSV, including sectioned layouts, and parsed positions are reconciled against totals stated in the file.
- Added after reviewing a real Fidelity 401(k) export: plan funds with no ticker are classified through a `proxy` public fund or a manual override.

### Changes after the Phase 0 spike
Evidence is in [spike-findings.md](spike-findings.md). Reviewed 2026-11-29.

| Area | Change |
|---|---|
| Fund weights | Normalized over all non-collateral rows, so they sum to exactly 100%. "Other" rows are those with a derivative element or a payoff profile that is not Long |
| Finding a filing | Filings are listed per company (CIK), not per fund. The fund's filing is found by scanning the CIK's filings for the matching series ID |
| Identifiers | Equity rows only: CUSIP, then ISIN, preferring the US listing. The security ID is the share-class FIGI |
| Bonds in funds | Not resolved one by one. Grouped by bond type, maturity and region |
| Bond types | Added Agency MBS, Foreign Government and Securitized. Mortgage pools get their own maturity label |
| Fund-of-funds | Detected by issuer category "registered fund". A fund's cash sweep is Cash and is not looked through |
| US vs. international | Decided once per security: US index membership first, then filing country, then the data provider |
| Fund category | Read from two provider fields. A fund with neither is Unclassified until look-through or an override |
| Sector names | The provider's 11 sector names are the vocabulary |
| UI | Levels with only "Unknown" are skipped; the chart is not clickable |
| Privacy | The SEC contact address is sent to SEC hosts only and is never written into code |

Not yet tested, and scheduled first in Phase 2: international funds (foreign listings), lending-collateral exclusion, a derivatives-heavy fund, and a fund with no filing.

### Changes after the Phase 1 review
Reviewed 2026-11-30. The 12 build deviations in [deviations.md](deviations.md) are accepted and are now the design.

| Area | Change |
|---|---|
| Parsed data | A file plugin returns one `Statement` per account. Account fields sit on the statement, not on each position |
| Row flags | A position carries a flag when it has no value, is not an ordinary holding, or is not in USD |
| Raw rows | The whole original row is stored, with the account number masked and the account name removed |
| Bond funds | The cash a bond fund reports holding is counted as bonds. Treasury-bill funds are US Bonds, not Cash |
| Mixed-region funds | Target-date, allocation and world funds are Unclassified until look-through |
| Overrides | Each entry has a status (confirmed or estimate). Estimates are shown as such |
| Manual classification | Added: a screen for classifying Unclassified holdings, saved for future imports |
| Distribution | Added: the app ships as a container that anyone can run against their own statements folder. No OS keychain is required |
| Review queue | Items for a replaced snapshot are closed with it |

### Changes after the Phase 2 review
Reviewed 2026-11-30. The ten Phase 2 deviations in [deviations.md](deviations.md) are accepted or settled.

| Area | Change |
|---|---|
| Coverage measure | Look-through coverage is measured on fund dollars that can be looked through, not on all dollars. Individual stocks, cash, alternatives and private equity cannot be looked through |
| Cold start | Lookups already done are bundled with the app. An OpenFIGI key is optional |
| Progress | The web app starts with the container, lists the waiting files with a "Start Processing" button, and shows per-file progress while they are processed in the background |
| Overlap | Measured by dollars in shared stocks, not a count of shared names |
| US-membership list | Covers the stocks making up about 97% of a US total-market fund |

### Changes after the Phase 3a review
Reviewed 2026-12-01. The Phase 3a deviations in [deviations.md](deviations.md) are accepted, except where a row below replaces them.

| Area | Change |
|---|---|
| Snapshot being written | A snapshot has status `building` until all its exposure rows are written and reconciled. No view, total or report reads a `building` snapshot. A stopped run leaves only `building` snapshots, and they are discarded |
| Held file | A file whose snapshot is held for a sharp drop is finished: it moves to `processed/` and the review item carries it. Only a file that needs an account name stays in the inbox |
| Progress text | A file's reason in the progress tables never holds an amount. Amounts stay in the review item |
| Clearing a secret | Clearing a key removes it from the keychain and from the file |
| File permissions | The data folder is owner-only: folder 0700, database, reports and logs 0600 |
| Stale refresh | A cache row with no fetch date is not stale. A first run refreshes nothing |

### Changes after the Phase 3b review
Reviewed 2026-12-01. Phase 3b passed. One deviation is replaced: the data does not move to a Docker volume. The app becomes one engine service and a web app that calls it (Phase 3c).

| Area | Change |
|---|---|
| Processes | One long-running **engine** owns the database, the data folder and all processing. The **web app** never opens the database or the data folder; it calls the engine's local API. Both run in one container |
| Sync | Runs inside the engine as a background job, not as a separate process. "Nothing stays running" no longer holds: the engine runs while the app is up |
| Data folder | A host folder the user can see, as first designed. Safe because one process opens the database |
| Progress | Kept in the engine's memory and served by the API. The progress tables are removed |
| Stop and recovery | The engine receives the stop signal and ends the run itself. Anything left by a kill is cleared once, when the engine starts |
| Backup | The engine keeps a copy of the database after each finished run. A full backup is a copy of the data folder |
| Discarded statement | Discarding a held statement lets the same file be imported again |

Why: the app ran as two processes writing one SQLite file, and a folder shared from a Mac into Docker does not enforce file locks between processes. Both got the lock and one run lost a file. A spike on 2026-12-01 showed that one process on such a folder survives being killed (see [review-notes.md](review-notes.md)).

### Changes after the Phase 3c review
Reviewed 2026-12-02. Phase 3c passed and its deviations are accepted. Two rules change (Phase 3d).

| Area | Change |
|---|---|
| Age of a lookup | One limit, `lookup_max_age_days`, default 90, for fund filings, the fund ticker list and security details. It was 30 for all of them, with nothing behind the number. Funds publish holdings quarterly, about 60 days late, and a stock's sector and country rarely change |
| Failed refresh | When a refresh fails for any reason, the stored data is used, however old. Look-through never switches off because a refresh failed. The run says what could not be refreshed and how old the data used is |
| One database | Settings that are settings live in files; what the page saves to the database is data. It stays one database |

### Changes after the Phase 3d review
Reviewed 2026-12-02. Phase 3d met its exit checks; one rule was wrong and is changed (task 3.27).

| Area | Change |
|---|---|
| When a host is given up on | After three failures in a row in one run, reset by any success. An offline refusal or a missing SEC contact ends it at once. It was one failure of any kind, so one ticker's error stopped every later lookup: on a first run with nothing stored, Unclassified went from 4.23% to 70.64% |
| Lookups with nothing stored | A failed one is counted and reported, and asked for again on the next run. It was silent |
| Saves from the page | Each save starts with no memory of earlier failures |
| Empty answer | A feed answer with no usable filing never replaces a stored filing |
| Child fund | A child fund that cannot be looked up is kept as a fund; the parent is still looked through |
| Warning wording | Counts funds, not every stock inside them |
| A fund with no filing | When SEC answers that a fund has no filing, that is remembered for `lookup_max_age_days` and the fund is not asked for again until then (task 3.29; user, 2026-12-02). A failed request is never remembered this way. A fund that starts filing is picked up late by up to that many days; lowering the setting forces a recheck |

### Changes after the live cold run
Run 2026-12-02 in the container on the real network: 49 s for the four samples, the offline numbers exactly. Three rules are added (task 3.30).

| Area | Change |
|---|---|
| Outside calls by the web app | None. The web framework asked an outside service for the machine's public address at start-up, to print a line in the log. The only outside calls the app makes are lookups of public facts about securities, as promised to testers |
| Funds that are never looked through | Not asked for at SEC. Alternatives and cash funds are kept whole, so their filings were being downloaded and never used |
| Run report | Carries the number of requests sent to each host and how many failed, as counts only |

### Changes after the first clean test
The user ran the four sample files from a fresh clone on 2026-12-03 and noted what confused. Tasks 3.32 and 3.33. The engine and its API do not change.

| Area | Change |
|---|---|
| Views | One page becomes five views: Setup, Processing, Portfolio, App settings, Account settings. With no SEC contact the app shows Setup alone. After that it opens on Processing. A menu at the top reaches the others |
| After a run | Under "What changed" the user is offered "Set account types" and "View the portfolio". The first is highlighted while any account has no type. No type is guessed |
| Account types | A filter, and it takes several values at once: IRA, Roth and 401k together show all retirement money. There is no grouped view yet (Phase 4) |
| Settings | App settings holds the SEC contact and the OpenFIGI key. Account settings holds each account's name and type. Classifying a holding stays on the Portfolio view |
| SEC contact | Entered as a name and an email, stored as one value as before |
| Drill-down | A level where every row has the same value is skipped, whatever the value, except the asset-class level, which always shows (3.32 review). The breadcrumb reads `All > US Equity > Large`. The chart is a picture: clicking it changes nothing |
| Tables that show the top rows | Say so ("Top 25 of N") and give the amount not shown, so the user can add the parts to the total |
| Coverage | Opens by explaining each method in a sentence, then one table with a total. The rest is under "Details" |
| Sectors (task 3.34; user, 2026-12-03) | A tab on Portfolio: the stock dollars (US Equity and Intl Equity) and a bar per sector with dollars and percent, "No sector" last, the bars adding to the stock dollars. A holding in the Unclassified class is not a stock until it is classified; once it is, its stock part is included, by sector when the classification carries sectors (a proxy fund does) and under "No sector" when it does not |
| Purge (task 3.35; user, 2026-12-03) | A button on App settings and a command empty everything about the user's holdings (accounts, statements read, positions, exposures, review items, run history) and delete the app's backups and run reports, which hold the same data. Lookups are kept, built-in and fetched alike, so the next run is as fast as before. The SEC contact, the OpenFIGI key and the account-matching key are kept. Classifications are kept unless the user ticks a box. Statement files are the user's and are not touched. It is refused during a run, cannot be undone, and leaves nothing recoverable in the database file |

### Changes after the second manual test
The user tested tasks 3.32 to 3.35 on the sample files on 2026-12-03 and 2026-12-04. Tasks 3.36 to 3.38.

| Area | Change |
|---|---|
| Tables that drill | A click on a row drills; there is no checkbox column. The chart stays a picture |
| Classify | After a save the page says "Classified" with the holding's name, nothing stays selected and the form is empty. Saved classifications are listed under the form and can be changed or removed; removing one returns the holding to Unclassified. They live in `overrides.yaml` as before |
| Sectors | The explanation sits under the title. Clicking a sector lists its holdings, with each one's share of the sector |
| Coverage | One line, the table, the legend. The warnings (an old statement, mixed dates, no cash, a failed refresh) are no longer shown anywhere on the page; the user will come back to them if it becomes a problem. The engine still computes them |
| Import | The Processing view is called Import. After an import the bars and "What changed" fold away and an "Import status" panel says what needs doing: held statements, accounts with no type, the Unclassified share, each with its button, and "Go to Portfolio" always |
| Accounts | Account settings shows what date each account's holdings are as of and when they were imported, and can mark an account closed. A closed account leaves the totals and keeps its history; this is for an account moved to another brokerage, so its holdings are not counted twice. There is no reopen. A statement that arrives later for a closed account is not imported, and the page says so |
| Named filters | A filter can be saved under a name and applied later. Saved in `filters.yaml` in the data folder, by account key; kept by a purge |
| OpenFIGI key text | Says the app works without a key and that a key only speeds up lookups outside the built-in set. No speed figure: none has been measured with a key |
| Menu | Stays a row of links across the top |

Product direction, stated by the user on 2026-11-30: anyone can download the app and run it locally as a container pointed at the folder where they drop new statements; brokerages are added over time; it later becomes an interactive agent.

## Goal
Upload or pull holdings from all brokerage accounts and view the whole portfolio's allocation in an interactive drill-down, looking through funds to the underlying stocks and bonds.

- Drill path: asset class → region → cap → style → sector → underlying security → source holding
- Concentration: biggest underlying names across all funds (e.g. total Apple exposure)
- Free data sources only. Built for one user first, with nothing hard-coded to that user, so others can run it.
- **Distribution:** anyone can download it and run it locally as a container, pointed at the folder where they drop new statements. Their data never leaves their machine.
- **Growth path:** more brokerages are added over time as file plugins. Later the app becomes an interactive agent.

## Scope
| In | Out (for now) |
|---|---|
| Fidelity, Wealthscape, Wealthfront, Wells Fargo Advisors, generic CSV | Paid data APIs |
| ETFs, mutual funds, bond funds, stocks, MMF (cash) | Private equity look-through: one "Private Equity" bucket |
| Directly held bonds and CDs | Options, futures, crypto |
| MCP sources (read-only) | Trading or any write action |
| One-shot `sync`, inbox folder | Always-on watcher or daemon |
| Local only, as a Python install or a container | Hosting, multiple users |
| Manual classification screen | |
| Values as of the statement date, USD only | Live repricing, currency conversion |

## Architecture
```
Triggers: CLI · UI button · scheduler · folder trigger · agent
                      │
                      ▼
                portfolio sync  (one-shot, idempotent)
                      │
   HoldingsSource plugins (CSV inbox / MCP / API)
                      │  list[Position]
                      ▼
   Account snapshots ──► Look-through ──► Classifier ──► Exposure fact table
                              │               │                 │
                     SEC N-PORT, OpenFIGI   SecurityDataProvider   ▼
                              └──── SQLite cache ────┘      Streamlit UI
                      │
                      ▼
                 Run report (what changed, what needs review)
```

Processes (from Phase 3c):
```
Browser ──► Web app (Streamlit; never opens the database or data folder)
                 │  local HTTP API
                 ▼
            Engine (one process) ──► database, config, secrets, inbox, lookups
                 ▲
            CLI commands
```

## Ingestion

### Interface
```python
class HoldingsSource(Protocol):
    id: str
    kind: Literal["file", "mcp", "api"]
    def fetch(self) -> list[Statement]: ...
```
A source returns one `Statement` per account. One file can hold several accounts, and each has its own date, label and type hint.

### Canonical model
```python
@dataclass(frozen=True)
class Statement:              # a full statement of one account
    institution: str          # "fidelity"
    source_id: str            # "fidelity", "mcp:schwab"
    account_id: str | None    # as given by the source; hashed on import, never stored
    label_hint: str | None    # nickname from the source, if any
    account_type_hint: str | None
    statement_date: date | None
    positions: tuple[Position, ...]
    cash_included: bool
    stated_total: Decimal | None       # a total the file states for itself
    incomplete_reasons: tuple[str, ...]  # e.g. a stated total did not reconcile

@dataclass(frozen=True)
class Position:               # one holding, as stated by the source
    description: str
    market_value: Decimal | None  # None only for a row with no usable value
    symbol: str | None
    cusip: str | None
    isin: str | None
    security_type: str | None # STOCK, ETF, MUTUAL_FUND, BOND, CD, MMF, CASH, PRIVATE_EQUITY, OTHER
    quantity: Decimal | None
    price: Decimal | None
    currency: str             # default "USD"
    cost_basis: Decimal | None
    raw: dict[str, str]       # the original row, account number masked
    flag: str | None          # no_value | non_ordinary | non_usd; set on import, not by a plugin
```
- A plugin never sees the salt or the database. The account key is derived on import.
- An account type suggested by the file is only a hint. The account stays "Unknown type" until the user confirms it.
- **Raw row:** every field of the original row is stored, so a snapshot can be re-read after a parser fix even when the file is gone. The account number is masked and the account or plan name is left out, since it can name an employer.

### File plugins (CSV and Excel)
- One file per broker, registered with `@register_source("<id>")` or a Python entry point.
- A file plugin reads a CSV or an Excel workbook. Both produce the same `Position` list and pass the same contract tests.
- `header_signature` detects the broker on upload. Detection can also use title lines and, for workbooks, the sheet name. The file extension is not trusted.
- A workbook may be laid out in sections, one per asset type, each with its own header and total row (e.g. Wells Fargo Advisors). The section name gives the security type.
- Where a file states its own totals, the parsed positions are reconciled against them. A mismatch marks the snapshot incomplete.
- A simple layout needs only `column_map`. Override `parse_row()` for quirks (`SPAXX**`, text footers).
- Every plugin must pass the shared contract tests: totals match, no rows dropped, MMF detected.

```python
@register_source("wellsfargo")
class WellsFargoCsv(CsvSource):
    header_signature = {"Symbol", "Description", "Quantity", "Market Value"}
    skip_footer_pattern = r"^Total|^Disclosure"
    column_map = {"symbol": "Symbol", "market_value": "Market Value"}
```

### MCP sources
- Official Python `mcp` client SDK, stdio or HTTP.
- **Simple servers:** YAML only — tool name plus a field mapping.
- **Everything else** (text output, positions nested by account, pagination): a small `McpAdapter` subclass per server.
- Read-only: each source has an explicit tool allowlist. Tools not on it are never called.
- Server versions are pinned. OAuth tokens and keys live in the OS keychain via `keyring`.
- `portfolio sources test <id>` connects and previews the mapped positions.

```yaml
sources:
  - id: example-broker        # illustrative; real entries depend on the server
    kind: mcp
    transport: http
    url: https://mcp.example.com
    allowed_tools: [get_positions]
    tool: get_positions
    mapping:
      symbol: $.symbol
      quantity: $.quantity
      market_value: $.marketValue
      account_number: $.accountNumber
```

### Broker MCP availability (Nov 2026)
| Broker | Official MCP | Route |
|---|---|---|
| Fidelity / Wealthscape | No | CSV, or SnapTrade's read-only MCP |
| Wealthfront | Not confirmed | CSV/manual, or aggregator |
| Wells Fargo, Chase | Not confirmed | CSV, or aggregator |
| Schwab, Robinhood, IBKR, Webull, Public, tastytrade, TradeStation, eToro | Yes | Direct MCP |
| SnapTrade (aggregator) | Yes, read-only | One MCP for all linked brokers |

## Accounts and snapshots
- **Account identity:** `institution` + salted hash of the account number. The clear account number is never stored; the label shows the last four digits.
- **A snapshot is a full statement, never a delta:** each import is the complete set of positions in that account on the statement date. A position missing from a newer snapshot is treated as sold. Quantities and values are never added to an earlier snapshot.
- **No transactions:** the app never sees trades. It can show that a holding changed between two snapshots, not why.
- **Snapshot grain:** one snapshot per account per statement date. A second import for the same account and date replaces the first.
- **Statement date:** read from the file contents (e.g. Fidelity's download-date footer), then the filename (e.g. Wealthscape's `Portfolio_Positions_Nov-29-2026_…`), or the MCP response. If the source has none, the file's modified date is used and the run report says so. `--as-of` overrides it.
- **Current view:** for each account, the snapshot with the latest statement date, not the latest import. Importing an older statement adds history and leaves the current view alone.
- **Visible only when complete:** a snapshot is written as `building` and becomes active, incomplete or held only when every position has its exposure rows and they reconcile. Until then the current view stays on the account's previous snapshot. When a statement replaces one for the same account and date, the old snapshot is removed in the same step that makes the new one visible. A run that stops part-way leaves `building` snapshots only; they are discarded on the next start.
- **Partial uploads:** a file covering one account replaces only that account. Other accounts stay at their latest snapshot.
- **Incomplete-export guard:** if an account's position count or total value drops by more than 25% (configurable) against its previous snapshot, the new snapshot is held in the review queue until confirmed. This catches filtered or truncated exports, which would otherwise read as sales. The file itself is finished and moves to `processed/`; the held snapshot waits in the review queue, where the user confirms or discards it.
- **Tax-lot exports:** some sources list tax lots, not positions (e.g. Wealthfront). Lots are summed per symbol into one position before the snapshot is written.
- **Exports without cash:** a source that leaves out the account's cash balance (e.g. a tax-lot export) produces a snapshot flagged "cash not included". The coverage panel shows the flag, and the cash can be added through the generic CSV template.
- **Authoritative source:** each account has one. A second source for the same account is rejected unless the user switches it.
- **History:** exposure rows are stored with each snapshot as computed at import and are not recomputed automatically. `portfolio rebuild` recomputes them on request, using for each snapshot the fund filing nearest its statement date.
- **Dedup:** files are tracked by content hash, so re-importing the same file does nothing.

### Account rules
| Situation | Rule |
|---|---|
| Account closed or transferred | `portfolio accounts close <account>` (also in the UI) removes it from the current view from the close date. Its history is kept |
| Account not updated for a while | Warn when an account's latest snapshot is older than `stale_account_days` (default 45) |
| Accounts have different statement dates | Every view shows each account's statement date. The total is flagged when dates are more than `mixed_dates_days` (default 14) apart |
| Prices move after the statement | Values are the broker's, as of the statement date. Nothing is repriced |
| File has no account number | Identity is `institution` + a user-given account name, asked once per source and remembered. In an unattended `sync` the file waits in the review queue until the account is named |
| File doesn't give the account type | Asked once per account and remembered. Until answered, the account shows as "Unknown type" |
| Same account seen through two institutions (e.g. Fidelity and Wealthscape) | Warn when two institutions show the same account number or identical positions. The user marks one as authoritative; the other is ignored |

## Look-through

| Step | Source | Output |
|---|---|---|
| 1 | SEC `company_tickers_mf.json` | Fund ticker → CIK, series ID, class ID. Covers ETFs and mutual funds. Keyed on series ID, since one CIK holds many funds |
| 2 | SEC submissions list for the CIK | The fund's latest N-PORT-P filing, found by fetching the CIK's filings for the period and matching the series ID. The accession → series map is cached |
| 3 | The N-PORT-P filing (public quarterly, ~60-day lag) | Every position: identifiers, value, asset category, issuer category, country, maturity, payoff profile |
| 4 | Same, applied again (depth limit 3) | Rows whose issuer category is "registered fund" are looked through, using the child fund's own latest filing. Short-term investment rows (a fund's cash sweep) are Cash and are not looked through |
| 5 | OpenFIGI, equity rows only | One ID per security, matched across funds: the share-class FIGI. Lookup order: CUSIP, then ISIN, preferring the US listing. With no US listing the security keeps its ID and has no ticker |
| 6 | Debt rows | Not resolved individually. Grouped by bond type, maturity bucket and region (see Other rules) |
| 7 | yfinance top 10 + fund category | Fallback where a fund has no N-PORT filing |

- **Funds not in the SEC file:** grantor trusts (gold, crypto) go to Alternatives. Unit investment trusts (e.g. `SPY`) have no filing and fall to step 7; the user can add a proxy.
- **Child funds report on their own dates:** a target-date fund's children can be two months apart, so `data_as_of` is recorded on each exposure row.

### Normalizing fund weights
- **Other rows:** a row with a derivative element, or a payoff profile that is not Long (e.g. short mortgage positions). They are netted into one "Other/Derivatives" row per fund, at reported value, which can be negative.
- **Included rows:** every other row that is not securities-lending collateral: long equity, debt, cash and short-term investments.
- **Weight** = row value ÷ (sum of included values + the netted "Other/Derivatives" value). Weights sum to exactly 100%.
- Securities-lending collateral is excluded.
- A fund whose "Other/Derivatives" share exceeds 10% in absolute value is flagged in the coverage panel.
- Not yet exercised on real data: the collateral exclusion and the 10% flag. The spike funds had no collateral rows and at most 0.19% in "Other".

### Other rules
- **Values:** current position value × normalized weight. The UI shows the filing date.
- **Rounding:** largest-remainder allocation, so each position's rows sum to its market value to the cent.
- **Long tail:** resolve the names making up ~95% of portfolio dollars. The rest stay as "Other (N names)" per fund, classified at fund level.
- **Bonds held by funds:** a bond fund can hold over 16,000 bonds. They are not looked up one by one. Each fund's debt rows are grouped by bond type, maturity bucket and region, and each group becomes one exposure row with no underlying security.
- **First run:** measured at 82 minutes for the four sample files with nothing cached and no OpenFIGI key. OpenFIGI allows about 250 identifiers a minute without a key, and the data provider takes about a third of a second per ticker.
- **Bundled lookups:** the app ships with the lookups already done, so a first run fetches only what is new: the size, style and US-membership lists, the identifier map, the holdings of the funds seen so far, and per-stock sector data. Bundled data is refreshed on the usual cache schedule.
- **OpenFIGI key:** optional. The app works without one. A user can add their own free key to speed up a first run. No key ships with the app. The user guide must explain this.
- **Before beta:** check that the data provider's terms allow its per-stock data to be redistributed in the bundle.
- The run shows progress, and misses are cached so they are not retried.
- **Not in N-PORT:** CITs, non-US funds, private equity → fund-level classification or manual entry.
- **Caching:** SQLite. Fund holdings refresh quarterly, and each filing period is kept rather than overwritten, so history can be rebuilt. Security details, fund filings and the fund ticker list are checked again once older than `lookup_max_age_days` (default 90). A check that fails keeps the stored data in use and is tried again on the next run. Requests are rate-limited and SEC calls send a configured User-Agent contact.

## Classification

### Precedence
Each exposure row records the `method` that produced it.

| Order | Method | Used when |
|---|---|---|
| 1 | `manual` | An entry in `overrides.yaml` exists |
| 2 | `proxy` | `overrides.yaml` maps the holding to a public fund that stands in for it |
| 3 | `lookthrough` | The underlying security was resolved |
| 4 | `fund_level` | Fund category and weightings only |
| 5 | `heuristic` | Description parsing or market-cap fallback |
| 6 | `unclassified` | Nothing above produced a result. The holding is kept at full value in the "Unclassified" bucket |

### By dimension
| Dimension | Primary | Fallback |
|---|---|---|
| Asset class | N-PORT asset category; broker `security_type` for direct holdings | Fund category |
| Alternatives | Fund category (commodities, precious metals, digital assets, long-short, market neutral, managed futures, multistrategy) → asset class "Alternatives" with an `alt_type` | Built-in symbol table for trusts with no fund category (e.g. gold and crypto trusts) |
| Region (stocks) | Decided once per security, in this order: member of the US reference set (holdings of a US total-market index fund) → US; N-PORT country; the provider's country | Fund category |
| Region (bonds) | N-PORT issuer country | Fund category |
| Developed / emerging | Static country list in the repo | — |
| Cap | Membership in reference ETFs: IVV (large), IJH (mid), IJR (small) | Market-cap breakpoints taken from those reference sets |
| Style | Membership in IVW/IVE, IJK/IJJ, IJT/IJS. In both growth and value = blend | Blend |
| Sector | `SecurityDataProvider`. The vocabulary is the provider's 11 sectors (Technology, Financial Services, Healthcare, Consumer Cyclical, Consumer Defensive, Industrials, Energy, Utilities, Real Estate, Basic Materials, Communication Services), for stocks and fund-level splits alike | SEC SIC code, mapped to the same 11 names |
| Bond type | N-PORT issuer category and asset category (table below) | OpenFIGI market sector; description |
| Bond maturity | N-PORT maturity date: short < 3y, intermediate 3–10y, long > 10y. Mortgage pools are labelled "Mortgage", because their 30-year contractual maturity overstates "long" | Fund category |
| International stocks without a ticker | Region from country | Cap, style and sector from the fund category |

- Reference ETF holdings come through the same N-PORT pipeline, so cap and style need no extra data source.
- Fund-level classification (when look-through is unavailable) maps the fund's Morningstar category through a lookup table, and splits by `sector_weightings` and `asset_classes`.
- **Fund category source:** the provider's fund overview category, then its info category. ETFs have one; mutual funds often have only the first, and some have neither.
- **Fund with no category:** it cannot be placed in US or international, so it is "Unclassified" and listed in the review queue until look-through or an override resolves it.
- **Mixed-region categories** (target-date, allocation, world and global funds) are also "Unclassified" at fund level, for the same reason.
- **Bond funds and cash:** the cash and cash equivalents a bond fund reports holding are counted as bonds, with the fund's bond type and maturity. A fund is classified by what it is, not by how the provider labels its holdings. Treasury-bill and ultrashort funds are therefore US Bonds with maturity Short. Only money market funds and bank sweeps are Cash.
- **Equity funds and cash:** the small cash balance an equity fund reports stays Cash.
- **Reporting noise:** a stock slice under 1% in a bond fund is folded into bonds.
- **Known limits at fund level,** both fixed by look-through: Treasury-bill funds have bond type "Unknown", because the provider's category says only "Ultrashort Bond"; and a leveraged bond fund shows a small "Other" slice, because the provider reports its borrowing as negative cash.
- **Why stocks need the US reference set:** the provider reports the headquarters country, which puts US-listed index members such as Chubb, Linde and Medtronic abroad. Until reference sets exist (Phase 2), direct stocks use the provider's country and are marked `heuristic`.

Bond types:

| N-PORT issuer category | Asset category | Bond type |
|---|---|---|
| US Treasury | any | Treasury |
| US government agency or sponsored entity | mortgage-backed | Agency MBS |
| US government agency or sponsored entity | other debt | Agency |
| Municipal | any | Muni |
| Corporate | debt | Corporate |
| Corporate | asset-backed, mortgage-backed, collateralized | Securitized |
| Non-US sovereign | any | Foreign Government |
| Directly held certificate of deposit | — | CD |

### Directly held bonds and CDs
- Identified by CUSIP; no ticker needed.
- OpenFIGI gives the market sector (Govt, Corp, Muni) and security name.
- The description is parsed for issuer, coupon and maturity date.
- CDs: asset class US Bonds, bond type "CD". A setting can count CDs maturing within a year as Cash.
- Anything unresolved is kept in the "Unclassified" bucket and listed in the review queue for a manual override.

### Other holdings
| Holding | Rule |
|---|---|
| MMF | Symbol list and description match → Cash |
| Private equity | Manual, or a name match on private-markets funds → "Private Equity" bucket |

### Workplace plan funds (401k)
- **Problem:** plan funds and collective trusts have no ticker, file no N-PORT and are unknown to the data provider. A 401(k) export may identify them only by a plan-specific name, sometimes with a CUSIP.
- **Proxy:** an `overrides.yaml` entry maps the holding (by CUSIP or description) to a public fund that tracks the same thing, e.g. `VANG 500 INDEX TRUST` → `VOO`. The holding is then classified and looked through as the proxy, at the holding's own value, with method `proxy`. The UI shows the proxy used.
- **Manual:** where no public fund fits (e.g. a stable value fund, or a plan's custom "Intl Growth Account"), an `overrides.yaml` entry gives the classification directly, as one row or as weighted rows.
- **Otherwise:** the holding stays in "Unclassified" and in the review queue. The agent can propose a proxy from the fund's name.
- **Stable value funds:** classified as Cash by default when entered manually; a setting can count them as US Bonds.
- **Example mappings:** `config/overrides.401k.example.yaml` maps nine plan funds from the Fidelity sample. Two index funds and the stable value fund are confirmed. The other six are estimates from the fund names.

### Overrides and manual classification
- **Format:** each entry matches a holding by symbol, CUSIP or description, and gives either a proxy ticker or one or more classification rows with weights.
- **Status:** each entry is `confirmed` or `estimate`. An estimate is a guess from the fund's name. The UI marks estimated dollars, and the coverage panel totals them, so a guess is never shown as fact.
- **New holdings will keep appearing:** each new statement can bring a fund the app has not seen. The agent will handle these later. Until then the user needs a way to classify them without editing a file.
- **Manual classification screen:** lists every Unclassified holding with its value and the reason. For each one the user picks a proxy ticker, or fills in asset class, region, cap, style, bond type and weights. Saving writes the entry to the overrides file and reclassifies the holding at once, with no re-import.
- **Saved for future reference:** an entry applies to every later import and every account that holds the same security. The overrides file stays readable and editable by hand, and can be shared.
- **Agent later:** the agent proposes entries into the same screen as estimates. The user confirms or edits them.

### Alternatives
- **What it covers:** commodity funds, gold and other precious-metal trusts, crypto trusts, and long-short, market-neutral, managed-futures and multistrategy funds.
- **`alt_type` values:** Commodities, Precious Metals, Crypto, Long-Short / Market Neutral, Managed Futures, Multistrategy.
- **No look-through:** a fund classed as Alternatives stays one row at fund level. Its filings are mostly derivatives and short positions, so its holdings would misstate the exposure.
- **Gold and crypto trusts** are grantor trusts and file no N-PORT. They are classified from the fund category or the built-in symbol table.
- REITs are not Alternatives: they are equity, sector Real Estate.

### Market data provider
```python
class SecurityDataProvider(Protocol):
    def security(self, ticker: str) -> SecurityInfo | None: ...
    def fund(self, ticker: str) -> FundInfo | None: ...
```
yfinance is the first implementation. A paid provider can replace it without touching the classifier.

## Exposure model
One fact table at underlying-security grain. Every view is a group-by or filter.

| Column | Example |
|---|---|
| snapshot_id, account_key, account_type | |
| source_holding | VOO |
| underlying_id / name | FIGI / Apple Inc |
| asset_class | US Equity, Intl Equity, US Bonds, Intl Bonds, Cash, Alternatives, Private Equity, Other, Unclassified |
| alt_type | Commodities, Precious Metals, Crypto, Long-Short / Market Neutral, Managed Futures, Multistrategy |
| region, market_type | US; Developed / Emerging |
| cap, style, sector | Large, Growth, Tech |
| bond_type | Treasury, Agency, Agency MBS, Muni, Corporate, Securitized, Foreign Government, CD |
| maturity_bucket | Short, Intermediate, Long, Mortgage |
| method | lookthrough |
| value_usd | 48000.00. Negative for a fund's netted "Other/Derivatives" row |
| data_as_of | 2026-09-30. Per row: the date of the filing the row came from |

Invariant: rows for a position sum exactly to its market value.

## UI (Streamlit + Plotly)
- **Drill-down:** the current path is held in session state and shown as a breadcrumb. Each view shows 2–3 levels as a treemap or sunburst, with the leaves in a sortable table. Clicking a table row or breadcrumb moves the path, so the drill does not depend on chart click events.
- **Skipped levels:** a level whose only value is "Unknown" is skipped, so bonds and cash do not step through empty cap, style and sector levels.
- **Chart:** the treemap is a picture of the current level and is not clickable. A caption says so.
- **Contributors:** for any node, the underlying securities and the source holdings they come from.
- **Top names:** largest underlying securities across all funds.
- **Overlap:** matrix of shared holdings between funds.
- **Classify screen:** the manual classification screen described under "Overrides and manual classification".
- **Coverage panel:** % of dollars by `method`, dollars classified by estimate, data dates, flagged funds, review queue count, each account's statement date, and the stale-account, mixed-date and incomplete-snapshot warnings.
- **Targets and drift:** target weights in `targets.yaml`; table and bar chart of actual vs. target.
- **Account-type view:** allocation by taxable / IRA / Roth / 401k.
- **Filters:** account, account type, institution.

## Sync, triggers and agent

### One-shot sync
A sync runs once over the inbox and ends. From Phase 3c it runs inside the engine: `portfolio sync` and the "Start Processing" button both ask the engine to run it.

| Step | Action |
|---|---|
| 1 | Scan `inbox/` for new files (by content hash) |
| 2 | Detect the broker and parse; move files to `processed/` or `failed/` |
| 3 | Pull from configured MCP sources |
| 4 | Write account snapshots |
| 5 | Refresh stale cache entries (fund holdings, security details) |
| 6 | Rebuild the exposure table |
| 7 | Write a run report: accounts updated, value changes, new securities, review queue |

- Idempotent: running it twice with no new input changes nothing.
- A failed file or source does not block the others.

Where a file ends up:

| Outcome | Folder | Listed again on the next run |
|---|---|---|
| Imported | `processed/` | No |
| Imported, a snapshot held for a sharp drop | `processed/` | No. The review item carries it |
| Needs an account name | stays in `inbox/` | Yes, until the account is named. One open review item, not one per run |
| Not readable or no plugin matches | `failed/` | No |
| Run stopped before the file finished | stays in `inbox/` | Yes |

### What happens when something can't be processed
A file is rejected only when it can't be read at all. An unknown security never rejects a file or drops a holding.

| Level | Case | Result |
|---|---|---|
| File | No plugin matches the layout, or the file is unreadable | Whole file goes to `failed/`; nothing is imported from it; listed in the run report |
| Row | A row has no usable market value | The rest of the file is imported. The raw row goes to the review queue and the account's snapshot is marked incomplete until it is fixed |
| Row | A row is not an ordinary long holding (pending activity, margin debt, short, option) | Never dropped. Kept at its reported value, which may be negative, under "Other", and listed in the review queue |
| Row | A position is in a currency other than USD | Not converted and not added to totals. Held in the review queue, and the account's snapshot is marked incomplete |
| Holding | The position parsed but the security can't be classified | Kept at full market value under asset class "Unclassified", method `unclassified`; listed in the review queue |
| Dimension | Some dimensions are known, others not (e.g. a stock with no sector) | Known dimensions are kept; the missing ones are "Unknown" |
| Underlying | A fund's underlying security can't be resolved | Stays in that fund's "Other (N names)" row, classified at fund level |

- "Unclassified" is a top-level bucket in the drill-down, so totals always match the statements.
- "Unclassified" (not yet identified) is separate from "Other" (identified, but outside the main asset classes, e.g. derivatives).
- **Resolving:** an entry in `overrides.yaml` moves the holding out of "Unclassified". It is applied at the next `sync` to the current snapshot of each account, without re-importing any file. Older snapshots pick it up through `portfolio rebuild`.
- **With the agent:** the agent works the review queue, with the user or using lookups and an LLM, and proposes override entries. Approved entries are written to `overrides.yaml`.

### Triggers
| Trigger | How |
|---|---|
| Manual | `portfolio sync`, or the "Start Processing" button in the UI |
| Scheduled | cron, launchd or systemd timer (e.g. monthly) |
| On file drop | OS-level folder trigger (launchd `WatchPaths`, systemd path unit) that starts `sync` on demand |
| Agent | An agent session or skill that calls `sync` and handles the review queue |

### Engine service
One process owns everything that touches the data. Everything else is a client.

| Item | Rule |
|---|---|
| Owner | The engine is the only process that opens the database, the config, the secrets and the statements folders |
| One at a time | The engine takes its port before it opens the database, so a second engine cannot start on the same machine or container |
| API | Local HTTP with JSON. Money is integer cents. It never returns a clear account number, the SEC contact or an API key; for those two it says only whether one is set |
| Reach | The engine listens on `127.0.0.1` only, in a Python install and inside the container. Its port is never published |
| Browser safety | The engine refuses a request that lacks its client header or names another host, so a web page open in the browser cannot call it |
| Sync | One background job inside the engine. A second start while one runs returns the running one and starts nothing |
| Reads during a sync | Served from the database at once. A snapshot being built is never visible |
| Writes during a sync | A save from the page (an account type, a held statement) waits its turn for a moment and succeeds. Writes never overlap; the engine enforces this itself and does not rely on file locks |
| Progress | Held in memory: per file a status, step and done/total; the slow step's count and estimate; the last activity lines. Lost on restart, which is fine: the inbox is listed again |
| Stop | On a stop signal the engine stops the run at the next position, marks it interrupted, discards the snapshot being built and exits within the grace period |
| Start | Marks any run still recorded as running as interrupted and deletes every snapshot still being built. This is the only recovery |
| Backup | After each finished run the engine writes a copy of the database to `backups/` and keeps the last three |
| CLI | A command that needs the data calls the engine if one is running; if none is, it acts as the engine for the length of the command |
| Web app | Reads and writes only through the API. It imports no database, sync or classification code |
| Agent, MCP | Later phases use the same API |

### Running as a container
The app is distributed as a container image so that anyone can run it without installing Python.

| Item | Rule |
|---|---|
| Statements folder | The user mounts one folder. New statements go in its `inbox/`. Processed and failed files are moved to sibling folders |
| Data folder | The database, config and overrides live in a second mounted folder on the host, so they survive a new image version and the user can see and copy them. Only the engine process opens it |
| Processes | One container running two processes: the engine and the web app, started and watched by `portfolio start`, the same command a Python install uses. It passes a stop signal to the engine first and waits for it; if either process ends, the container stops. Only the web app's port is published. Splitting into two containers later needs no code change, because the web app only knows the engine's address |
| Start | One command starts the container. The web app is available at once. Nothing is processed until the user asks: the page lists the files waiting in the inbox and offers a "Start Processing" button. `portfolio sync` does the same from the command line. Nothing watches the folder |
| Network | The app listens on the local machine only. Outbound calls go to the data sources, with tickers and security identifiers only |
| Secrets | A container has no OS keychain. The account salt and any API key are stored in a file in the data folder, readable only by the owner. On a desktop install the OS keychain is still used when present |
| File permissions | The data folder holds balances and account labels. The app creates it owner-only: folder 0700; database, run reports and logs 0600 |
| Losing the salt | Backing up the data folder backs up the salt with it. Without the salt, new files stop matching existing accounts |
| SEC contact | Asked for on first run and saved in the data folder's config. Look-through stays off until it is set |
| First run | The app creates the folders and config on first start, and shows what to do next when the inbox is empty |
| File ownership | Files the app writes are owned by the user who started the container |
| Updates | Before beta there are no database upgrades: after a schema change the database is deleted and the statements are re-imported. From beta on, the database upgrades itself when a newer image starts |

- The Python install and the container run the same code. The container only sets the folder paths.
- The agent, when added, calls the engine's API and is off by default.

### Progress in the web app
The user must always be able to see that the app is working. A terminal is not available in a container, so progress is shown in the web app.

- **The web app never waits for processing.** It starts with the container and shows whatever is already in the database.
- **Waiting files are listed first.** The page shows each new file in the inbox with its name, size and detected brokerage, and a "Start Processing" button. Nothing is processed until the user presses it. The list is read when the page loads or is refreshed.
- **Processing runs in the background,** as one sync started by that button. Only one sync runs at a time, and the button is disabled while it runs.
- **Per-file progress bar:** every file in the run has its own bar, filled as that file is processed, with a status: waiting, reading, looking up funds, classifying, done, held for review, or failed. Files are processed one after another, so the bars fill in turn. A file's bar counts positions, so it stands still during a long fund lookup; the activity zone then shows that step's own count and estimate.
- **Activity zone:** a display area below the bars says what is being done right now, in plain text, e.g. "Looking up ticker XYZ...", "Fetching holdings for VXUS...", "Looking up 1,240 securities (about 5 minutes left)". It updates as each step starts and keeps the last few lines visible, so the user can see the app is working. Slow steps show a count and an estimate.
- **How it is carried:** the sync runs inside the engine, which keeps its progress in memory. The web app asks the engine for it on a short timer. The web app itself does no fetching, no processing and has no database.
- **Review items in the web app:** naming an account, setting its type, confirming a held snapshot and entering the SEC contact are all done in the web app. A container user has no command line.
- **When it finishes:** the views refresh and a summary shows what changed and what needs review. A failed file shows its reason and does not stop the others.
- **If the container stops mid-run:** the engine ends the run as interrupted and discards the snapshot being built. If it was killed instead, the next start does the same. Either way the unfinished files are listed again as waiting, the portfolio views are as they were before the run, and finished lookups are already cached.

### Agent layer (later phase, optional)
The pipeline stays deterministic. The agent only handles what the pipeline can't, and proposes rather than applies.

| Agent task | Output |
|---|---|
| Unknown CSV layout | Proposed `column_map` or a draft plugin with a fixture test |
| PDF statement | Extracted positions written to the generic CSV template |
| Unclassified security | Proposed `overrides.yaml` entry with its reasoning |
| New MCP server | Proposed tool allowlist and field mapping |
| Run report | Plain-language summary of what changed and what needs attention |

Guardrails:
- Proposals go to a review queue. Nothing is applied without approval.
- All numbers come from the deterministic pipeline and must pass the reconciliation check.
- LLM use is opt-in. Account numbers are masked before any content is sent.
- The agent uses the same read-only tool allowlists as `sync`.

## Data handling
- `data/` (database, inbox, processed files, reports) is git-ignored.
- The database holds everything the app needs: file hashes, parsed positions, snapshots, caches, exposure rows and run reports. Processed files are never read again.
- **Processed-file retention:** `keep_processed: none | 90d | all`, default `90d`. Files are kept only so a snapshot can be re-parsed after a parser fix. With `none`, the file is deleted after a successful import.
- The database is the only record once files are deleted, so it needs backing up. `portfolio backup` writes a dated copy.
- Account numbers are stored only as salted hashes plus a last-four label.
- Account and plan names from a file are not stored. A plan name can identify an employer.
- Secrets are in the OS keychain when one exists, and otherwise in an owner-only file in the data folder (see "Running as a container").
- **Review items follow their snapshot:** when a snapshot is replaced or discarded, its open review items are closed with it.
- Outbound calls carry only tickers, CUSIPs and ISINs — never account data or values.
- **SEC contact address:** SEC requires a contact in the User-Agent. It is read from `sec_user_agent` in the user's config, sent to SEC hosts only, and never written into code, fixtures, logs or commits. Every other service gets a generic client name.

## Stack
Python, pandas, SQLite, yfinance, `mcp`, `keyring`, Streamlit, Plotly, pytest

## Testing
- Parser contract tests on fixture CSVs with fake values
- Account identity and snapshot tests: partial upload, duplicate file, second source for one account
- Snapshot semantics tests: sold position disappears, no values added across snapshots, older statement does not replace the current view, same-date import replaces, sharp drop is held for review
- Retention tests: each `keep_processed` setting; views work with processed files deleted
- Account rule tests: closed account leaves the current view and keeps history, stale and mixed-date warnings fire at their thresholds, file with no account number waits for a name, duplicate account across two institutions is flagged
- Row tests: margin debt and options land in "Other" at reported value, non-USD position is held and excluded from totals
- N-PORT tests on recorded XML: normalization sums to exactly 100%, short rows without a derivative element, fund-of-funds with a cash sweep, bond grouping, a derivatives-heavy fund, a fund with lending collateral, an international fund
- Identifier tests on recorded responses: CUSIP then ISIN, US listing preferred, misses cached
- Privacy test: a request to a non-SEC host never carries the SEC contact
- Classifier tests: precedence, reference-set cap/style, bonds and CDs from description
- Reconciliation: every position's rows sum to its market value to the cent
- MCP adapter tests against a mock server, including a call to a tool outside the allowlist
- Sync tests: idempotence, a failed file does not block others
- Unclassified tests: unknown security is kept at full value, totals still reconcile, an override moves it at the next sync without re-import, a row with no market value marks the snapshot incomplete
- No live network in tests; all external calls use recorded fixtures

## Phases
| Phase | Content | Exit check |
|---|---|---|
| 0. Spike (done) | One fund end-to-end: ticker → N-PORT → OpenFIGI → classified rows. Streamlit drill prototype | VOO resolves to ~500 classified names; drill works |
| 1. Core (done) | `Position`, CSV plugins, account snapshots, fact table, fund-level classification, drill-down UI | Real exports load and reconcile |
| 1b. Fixes and manual classification | Phase 1 review fixes, override status, the manual classification screen | A new Unclassified holding can be classified in the UI and stays classified |
| 2. Look-through (done) | N-PORT pipeline, normalization, reference-set cap/style, bonds and CDs, top names, overlap, coverage panel | At least 90% of fund dollars that can be looked through are looked through. Measured: 97.5% |
| 3. Container, processing and progress | `sync` command, inbox folder, run report, "Start Processing" with per-file progress, bundled lookups, optional OpenFIGI key, file-based secrets, first-run setup, container image, user guide | A new user starts the container, sees the web app at once, drops a file in the inbox, sees it listed, presses "Start Processing", watches per-file progress and sees the update |
| 4. Insights and sources | Targets and drift, account-type view, history, MCP source adapter | — |
| 5. Agent | Review queue, agent tasks above, interactive use inside the app | — |

Adding a brokerage is not a phase: it is one plugin file, a scrubbed sample and the shared contract tests, and can happen at any time.

## Open items
- Samples for Fidelity (401k), Wealthscape, Wealthfront and Wells Fargo Advisors are done. The Wells Fargo sample has only cash and ETF sections. A Fidelity brokerage-account export (tickers, `SPAXX**`, several accounts) has not been seen yet.
- Wealthfront (answered): direct indexing for US stocks, plus ETFs for international equities and bonds. Expect hundreds of individual stock positions, which need no look-through.
- International funds are untested: whether foreign holdings resolve by ISIN, and whether the data provider knows them. Phase 2 starts with this check.
- The spike's "all 29 remaining names resolve by ISIN" result was printed but not recorded. Phase 2 records it as a fixture.
- SEC may offer a direct per-fund filing lookup that avoids scanning a CIK's filings. Untested.
- The contact address is in git history (commits 0.2 to 0.8, `spike/sec_common.py`). The history must be dealt with before the repo is pushed to a remote.
