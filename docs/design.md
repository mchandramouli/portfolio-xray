# Portfolio X-Ray: design

What the app does today. Companion documents:
- [build-spec.md](build-spec.md): where it lives in code (layout, schema, API, config, CLI).
- [user-guide.md](user-guide.md): how a person uses it.
- [known-limits.md](known-limits.md): what is known to be wrong, missing or unverified.
- [planned.md](planned.md): features not built yet. Nothing in it is built from until a task says so.

The build history (task lists, review notes, deviations, spike findings, design v1 and v2) was removed on 2026-12-07. It is in git at the tag `docs-before-cleanup`.

## Goal
Import holdings from all brokerage accounts and show the whole portfolio's allocation in a drill-down, looking through funds to the stocks and bonds inside them.

- Drill path: asset class → region → size → style → sector → holding → source holding.
- Concentration: the biggest underlying names across all funds (total Apple exposure, for example).
- Free data sources only.
- **Distribution:** anyone can download it and run it locally as a container, pointed at the folder where they drop statements. Their data never leaves their machine. Nothing depends on one user's machine, paths, accounts or OS keychain.
- **Growth path:** brokerages are added over time as plugins. Later the app becomes an interactive agent, so the pipeline stays deterministic and every user decision lives in a file or table an agent can read.

## Scope
| In | Out |
|---|---|
| Fidelity, Wealthscape, Wealthfront, Wells Fargo Advisors, generic CSV | Paid data APIs |
| ETFs, mutual funds, bond funds, stocks, money market funds (cash) | Private equity look-through: one "Private Equity" bucket |
| Directly held bonds and CDs | Options, futures, crypto positions |
| Import on request from an inbox folder | Trading or any write action at a brokerage |
| Local only, as a container or a Python install | Hosting, multiple users |
| Manual classification of what cannot be identified | A folder watcher |
| Values as of the statement date, USD only | Live repricing, currency conversion |

## Architecture
```
Browser ──► Web app (Streamlit; no database, no data folder)
                 │  local HTTP API, JSON
                 ▼
            Engine (one process) ──► database, config, secrets, statement folders, lookups
                 ▲
            CLI commands
```
Inside the engine, one import run:
```
inbox file ─► broker plugin ─► Statement per account ─► snapshot (building)
           ─► look-through (SEC filings, OpenFIGI) ─► classifier ─► exposure rows
           ─► reconcile to the cent ─► snapshot visible ─► run report, backup
```

Why one engine process: the first design ran the import as a second process writing the same SQLite file. A folder shared from a Mac into Docker does not enforce file locks between processes; both got the lock and a run lost a file. A spike on 2026-12-01 showed that one process on such a folder is safe. So one process owns the data, and nothing relies on file locks.

Settled, do not reopen without a reason:
- One container running both processes. Revisit when the agent is added; splitting needs no code change because the web app only knows the engine's address.
- One database. Settings live in files; what the page saves to the database is data.
- No database upgrades before beta: the schema file is edited in place, and an existing database is deleted and re-imported.

## Ingestion

### Model
```python
@dataclass(frozen=True)
class Statement:              # a full statement of one account
    institution: str
    source_id: str
    account_id: str | None    # as given by the source; hashed on import, never stored
    label_hint: str | None
    account_type_hint: str | None
    statement_date: date | None
    positions: tuple[Position, ...]
    cash_included: bool
    stated_total: Decimal | None         # a total the file states for itself
    incomplete_reasons: tuple[str, ...]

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
    flag: str | None          # no_value | non_ordinary | non_usd; set on import
```
- A plugin returns one `Statement` per account. It never sees the salt, the database or the network.
- An account type suggested by a file is a hint. The account is "Unknown type" until the user sets it. No type is guessed.
- **Raw row:** every field of the original row is stored, so a snapshot can be re-read after a parser fix. The account number is masked and the account or plan name is left out, since it can name an employer.

### File plugins
- One file per broker, registered with `@register_source("<id>")` or a Python entry point. A new broker is a plugin file, a scrubbed sample and the shared contract tests, with no change to the core.
- A plugin reads a CSV or an Excel workbook. Detection uses the header, title lines and, for workbooks, the sheet name. The file extension is not trusted.
- A workbook may be laid out in sections, each with its own header and total row. The section name gives the security type.
- Where a file states its own totals, the parsed positions are reconciled against them. A mismatch marks the snapshot incomplete.
- Tax-lot exports (Wealthfront) are summed per symbol into positions. An export with no cash balance produces a snapshot flagged "cash not included".
- Every plugin passes the contract tests: totals match, no rows dropped, money market funds detected.
- What each broker's file looks like is in "Broker format notes" in the build spec.

## Accounts and snapshots
- **Account identity:** institution plus a salted hash of the account number. The clear number is never stored; the label shows the last four digits. The label is set at import and never changes. The user may give an account a **friendly name**; every place that shows an account shows the friendly name when there is one, else the label. That rule is one engine view, `v_accounts.shown_name`; the page asks for names and never makes the choice. A re-import keeps the friendly name.
- **A snapshot is a full statement, never a delta.** A position missing from a newer snapshot is treated as sold. Nothing is added to an earlier snapshot.
- **No transactions.** The app can show that a holding changed between two snapshots, not why.
- **Grain:** one snapshot per account per statement date. A second import for the same account and date replaces the first.
- **Statement date:** from the file contents, then the filename. With neither, the file's modified date is used and the run report says so. `--as-of` overrides it.
- **Current view:** for each open account, the snapshot with the latest statement date, not the latest import.
- **Visible only when complete:** a snapshot is written as `building` and becomes `active`, `incomplete` or `held` only when every position has exposure rows that reconcile. A stopped run leaves only `building` snapshots, which are discarded at the next start.
- **Partial uploads:** a file covering one account replaces only that account.
- **Incomplete-export guard:** if an account's position count or total value drops by more than `drop_guard_pct` (default 25) against its previous snapshot, the new one is held until the user confirms or discards it. Discarding lets the same file be imported again.
- **History:** exposure rows are stored with each snapshot as computed at import. `portfolio rebuild` recomputes them, using for each snapshot the fund filing nearest its statement date.
- **Dedup:** files are tracked by content hash; importing the same file again does nothing.

| Situation | Rule |
|---|---|
| Account closed or moved to another brokerage | Marked closed in Account settings or by `portfolio accounts close`. It leaves the totals and keeps its history. It is not reopened, and a later statement for it is read but not imported |
| File has no account number | Identity is institution plus a name the user gives once. The file waits in the inbox until it is named |
| Same account seen through two institutions | Flagged when two institutions show the same account number or identical positions. The user marks one as the one that counts |
| Prices move after the statement | Values are the broker's, as of the statement date. Nothing is repriced |
| Old statement, or statement dates far apart | The engine computes warnings (`stale_account_days` 45, `mixed_dates_days` 14). The page does not show them; the user will come back to them if it becomes a problem |

## Look-through
| Step | Source | Output |
|---|---|---|
| 1 | SEC `company_tickers_mf.json` | Fund ticker → CIK, series ID, class ID |
| 2 | SEC filings list for the CIK | The fund's latest N-PORT-P filing, found by matching the series ID. Filings are listed per company, not per fund |
| 3 | The N-PORT-P filing (quarterly, about 60 days late) | Every position: identifiers, value, asset category, issuer category, country, maturity, payoff profile |
| 4 | The same, applied again, depth limit 3 | Rows that are registered funds are looked through using the child fund's own filing. A fund's cash sweep is Cash and is not looked through. A child that cannot be looked up stays a fund |
| 5 | OpenFIGI, equity rows only | One ID per security across funds: the share-class FIGI. CUSIP first, then ISIN, preferring the US listing |
| 6 | Debt rows | Not resolved one by one (a bond fund can hold over 16,000). Grouped by bond type, maturity bucket and region |

- **Weights:** rows with a derivative element, or a payoff that is not Long, are netted into one "Other/Derivatives" row per fund at reported value, which can be negative. Securities-lending collateral is excluded. Weight = row value ÷ (included values + the netted Other value), so weights sum to exactly 100%.
- **Values:** position value × weight, allocated by largest remainder, so each position's rows sum to its market value to the cent.
- **Long tail:** the names making up 95% of a fund's equity dollars are resolved. The rest are one "Other (N names)" row per fund, classified at fund level, with no security identifier.
- **No filing:** grantor trusts (gold, crypto) go to Alternatives. A fund with no N-PORT filing is classified at fund level from its category. When SEC answers that a fund has no filing, that is remembered for `lookup_max_age_days`; a failed request is never remembered this way.
- **Funds kept whole are never asked for:** alternatives, cash funds and holdings with a manual override.
- **Child funds report on their own dates**, so each exposure row carries `data_as_of`.

### Lookups: bundle, age, failure
- **Bundle:** the app ships with lookups already done for about 70 funds and some six thousand stocks (collected 2026-11-30), so a first run fetches only what is new.
- **Age:** one limit, `lookup_max_age_days`, default 90, for fund filings, the fund ticker list and security details. Funds publish quarterly, about 60 days late.
- **Failed refresh:** the stored data is used, however old. Look-through never switches off because a refresh failed. The run says what could not be refreshed. An empty answer never replaces a stored filing.
- **Giving up on a host:** after three failures in a row in one run, reset by any success. A missing SEC contact ends it at once.
- **OpenFIGI key:** optional, the user's own, never shipped. Without one: 10 jobs per request, 25 requests a minute. With one: 100 and 250.
- **Measured:** a first run of the four samples with nothing cached and no key took 82 minutes. With the bundle, on the real network (2026-12-03), about 3 seconds and one request.

## Classification

### Precedence
Each exposure row records the `method` that produced it.

| Order | Method | Used when |
|---|---|---|
| 1 | `manual` | An override gives classification rows |
| 2 | `proxy` | An override maps the holding to a public fund that stands in for it |
| 3 | `lookthrough` | The underlying security or bond group came from a fund filing |
| 4 | `fund_level` | Fund category and weightings only |
| 5 | `reference` | A directly held stock placed by the reference sets |
| 6 | `heuristic` | Description parsing or market-cap fallback |
| 7 | `unclassified` | Nothing above produced a result. Kept at full value under "Unclassified" |

### By dimension
| Dimension | Primary | Fallback |
|---|---|---|
| Asset class | N-PORT asset category; the broker's security type for direct holdings | Fund category |
| Alternatives | Fund category (commodities, precious metals, digital assets, long-short, market neutral, managed futures, multistrategy) with an `alt_type` | Built-in symbol table for trusts with no category |
| Region (stocks) | Once per security: member of the US reference set → US; then N-PORT country; then the provider's country | Fund category |
| Region (bonds) | N-PORT issuer country | Fund category |
| Developed / emerging | Static country list in the repo | |
| Size | Membership in reference ETFs: IVV (large), IJH (mid), IJR (small) | Market-cap breakpoints taken from those sets |
| Style | Membership in IVW/IVE, IJK/IJJ, IJT/IJS. In both = blend | Blend |
| Sector | The data provider's 11 sectors | "Unknown", shown as "No sector" |
| Bond type | N-PORT issuer and asset category (table below) | OpenFIGI market sector; description |
| Bond maturity | Short under 3 years, intermediate 3 to 10, long over 10. Mortgage pools are "Mortgage" | Fund category |

- Reference ETF holdings come through the same N-PORT pipeline, so size and style need no extra source.
- **Why the US reference set:** the provider reports the headquarters country, which puts US-listed index members such as Chubb, Linde and Medtronic abroad.
- **Fund level:** the fund's category is mapped through a lookup table and split by the provider's asset-class and sector weightings. A fund with no category, or a mixed-region one (target-date, allocation, world), is Unclassified until look-through or an override.
- **Bond funds and cash:** the cash a bond fund reports holding counts as bonds. Treasury-bill and ultrashort funds are US Bonds, maturity Short. Only money market funds and bank sweeps are Cash. A stock slice under 1% in a bond fund is folded into bonds.
- **Alternatives are not looked through.** Their filings are mostly derivatives and shorts. REITs are equity, sector Real Estate.

| N-PORT issuer category | Asset category | Bond type |
|---|---|---|
| US Treasury | any | Treasury |
| US agency or sponsored entity | mortgage-backed | Agency MBS |
| US agency or sponsored entity | other debt | Agency |
| Municipal | any | Muni |
| Corporate | debt | Corporate |
| Corporate | asset-backed, mortgage-backed, collateralized | Securitized |
| Non-US sovereign | any | Foreign Government |
| Directly held certificate of deposit | | CD |

### Direct bonds, CDs and other holdings
- Bonds and CDs are identified by CUSIP. OpenFIGI gives the market sector; the description gives issuer, coupon and maturity.
- CDs are US Bonds, bond type "CD". `cd_short_as_cash` counts CDs maturing within a year as Cash.
- Money market funds: a symbol list and description match → Cash.
- Private equity: manual, or a name match on private-markets funds → "Private Equity".

### Overrides and manual classification
- **Why:** 401(k) plan funds and collective trusts have no ticker, file no N-PORT and are unknown to the provider. New ones keep arriving with new statements.
- **Entry:** matches a holding by symbol, CUSIP or description, and gives either a proxy ticker (looked through as the proxy, at the holding's own value) or classification rows with weights.
- **Status:** `confirmed` or `estimate`. Estimates are marked on exposure rows.
- **Where:** `overrides.yaml` in the data folder, written by the Classify tab and readable by hand. An entry applies to every later import and every account. Saving reclassifies the current snapshots at once; removing one returns the holding to Unclassified.
- `config/overrides.401k.example.yaml` maps nine plan funds from the Fidelity sample; six are estimates.

### Market data provider
```python
class SecurityDataProvider(Protocol):
    def security(self, ticker: str) -> SecurityInfo | None: ...
    def fund(self, ticker: str) -> FundInfo | None: ...
```
yfinance is the one implementation. Another can replace it without touching the classifier.

## Exposure model
One fact table at underlying-security grain. Every view is a group-by or filter.

| Column | Example |
|---|---|
| snapshot, position, source_holding | VOO |
| security_id, underlying_name | FIGI, Apple Inc. `security_id` is empty for fund-level rows, bond groups and tails |
| asset_class | US Equity, Intl Equity, US Bonds, Intl Bonds, Cash, Alternatives, Private Equity, Other, Unclassified |
| region, market_type | US; Developed, Emerging |
| cap, style, sector | Large, Growth, Technology |
| bond_type, maturity_bucket, alt_type | Treasury; Short; Precious Metals |
| method, estimate | lookthrough; 0 |
| value_cents | Negative for a fund's netted "Other/Derivatives" row |
| data_as_of | The date of the filing the row came from |

Invariant: the rows of a position sum exactly to its market value. Checked after every build.

## What happens when something cannot be processed
A file is rejected only when it cannot be read at all. An unknown security never rejects a file or drops a holding.

| Case | Result |
|---|---|
| No plugin matches, or the file is unreadable | The file goes to `failed/`; nothing is imported from it |
| A row has no usable market value | The rest is imported; the snapshot is marked incomplete |
| A row is not an ordinary long holding (pending activity, margin debt, short, option) | Kept at its reported value, which may be negative, under "Other" |
| A position is not in USD | Not converted, not in totals; the snapshot is marked incomplete |
| The security cannot be classified | Kept at full value under "Unclassified" |
| Some dimensions are unknown | Known ones are kept; the rest read "Unknown" |
| A fund's underlying security cannot be resolved | Stays in that fund's "Other (N names)" row |

"Unclassified" (not yet identified) is separate from "Other" (identified, outside the main asset classes).

Where a file ends up:

| Outcome | Folder |
|---|---|
| Imported, or imported with a snapshot held | `processed/` |
| Needs an account name, or the run stopped first | stays in `inbox/` |
| Not readable | `failed/` |

## Engine
| Item | Rule |
|---|---|
| Owner | The only process that opens the database, config, secrets and statement folders |
| One at a time | Takes its port before it opens the database, so a second engine cannot start |
| API | Local HTTP, JSON, money in integer cents. Never returns a clear account number, the SEC contact or an API key |
| Reach | Listens on `127.0.0.1` only. Its port is never published |
| Browser safety | Refuses a request without its client header or naming another host |
| Import run | One background job. A second start returns the running one |
| Reads during a run | Served at once. A snapshot being built is never visible |
| Writes during a run | Wait their turn behind a lock in the process, then succeed |
| Progress | In memory: per file a status, step and count; the slow step's estimate; the last activity lines. Text never holds an amount |
| Stop | On a stop signal the run ends at the next position, is marked interrupted, and the snapshot being built is discarded |
| Start | Marks any run still recorded as running as interrupted and deletes snapshots still being built. This is the only recovery |
| Backup | After each finished run, a copy of the database in `backups/`; the last three are kept |
| Purge | Empties everything about the user's holdings, deletes backups and reports, keeps lookups, config, secrets and statement files |
| CLI | Calls the engine if one is running; otherwise acts as the engine for the length of the command |

## Retirement projection
Engine only so far (tasks 4.1, 4.2); the view is task 4.3.

| Item | Rule |
|---|---|
| Method | Monte Carlo: 10,000 paths, one step a year, one fixed seed, so the same inputs give the same answer. Each year is one actual year of 1928 to 2025 drawn at random from `projection/history.csv`; its stock, bond and bill returns and its inflation are taken together |
| Data | Damodaran's `histretSP.xls` (S&P 500 with dividends, 10-year Treasury, 3-month bill); inflation is BLS CPI-U via FRED. `projection/SOURCES.md` has the citations |
| Mix | From the current exposure rows of every open account: US/Intl/Private Equity draw stocks, US/Intl Bonds bonds, Cash bills. Weights are the three series' dollars over their sum, kept at those weights every year. Alternatives, Other and Unclassified have no series: `unmapped_cents` reports them and they take the mix of the rest. No dollars in the three series: refused |
| One path | Per calendar year, from this year: cash flow at that year's prices (before the first retirement year, plus savings; from it, minus the withdrawal less each person's Social Security, never below zero); balance = (balance + flow) x (1 + mix return); a balance at or under zero fails the path and stays zero; the price level grows by the drawn inflation. The balance reported is after the return; in today's dollars it is divided by the price level after the year |
| Withdrawal | Dollars a year, or X% of the balance at the start of the retirement year; both then rise with inflation. Social Security above the withdrawal is not reinvested |
| People | One or two. Retirement is the earlier retirement year (or now); the end is the later plan-to age. Social Security runs from its start age to the plan-to age |
| Years | A birth year after this year, or a retirement year before the birth year, a plan that has ended, or a plan-to age below any person's age this year (equal is allowed), is refused (the check needs this year, so a plan read back from the file is not checked against the clock) |
| Withdrawn | For each year from retirement on, in each path, the planned withdrawal (the rule above) less the Social Security in force, never below zero, at that year's prices, for every path whether or not it has run out of money. `withdrawn.nominal` is its median over the paths; `withdrawn.today` is the median of it divided by the price level before that year's inflation, so a fixed withdrawal reads as the same figure every year until a Social Security starts. Null before retirement |
| Sliders | Each of the four averages is optional. A value is the series' compounded yearly return (for inflation, the compounded rise in prices). Present, every year of the series is moved by the one amount that makes it compound to exactly that value; the amount is solved (bisection), not the plain difference, so a person who cuts 10.02 to 8 gets a series that compounds to 8. A value no shift can reach while every year stays above -100% is refused with a sentence. Inflation shifts inflation only: nominal returns stay as history |
| Plan file | `config/projection.yaml`: `plans:`, birth years not ages, no account key, label or contact. Owner-only, written atomically, kept by a purge. An entry without `name` is the working copy (the last run, at most one; it may hold `from_plan`, the saved plan it was opened or saved from); an entry with `name` is a saved plan (names unique, "Default" refused, at most 50). A file with two unnamed entries or one name twice is refused. A saved entry that is not a valid plan is left out of the list, the others kept (`plans_left_out` counts them; the page says so). A run never writes a saved plan; only `POST /projection/plans` does. A run reads the file and writes it under one lock, and never overwrites a file it cannot read or that holds more than one plan: it is refused with the read's sentence and the file is left as it was. A file that cannot be read at all (not UTF-8, a folder, no access) is the sentence "The projection file could not be read.", never an exception. One entry that is not a valid plan is different: `GET` answers 200 with no plan and `plan_problem`, and the next run replaces it |
| Plan filter | The plan may hold a saved filter's name (`filter`, written only when set). `GET /projection/start?filter=` answers `{filter, start_cents, mix, unmapped_cents, accounts, open_accounts}` for that filter's accounts (all open accounts with no `filter`); `GET /projection/mix-return` takes `filter`; `POST /projection/run` takes `filter` in the body and starts from that balance and mix. A name with no live saved filter is refused ("The saved filter this plan uses is gone. Choose another on the plan's first line."), never widened to all accounts. `GET /projection` is unchanged: all open accounts, and its plan holds `filter` when set. A name is never in a log, a run report or an error |
| API | `GET /projection`: the saved plan or none, each average (simple and compounded), starting cents, mix, `unmapped_cents`. `GET /projection/mix-return?stocks=&bonds=&bills=&inflation=` (each optional, percent): the mix's compounded return `{compounded, history, after_inflation}`, the mix rebalanced every year (not the weighted sum of three compounded figures); no simulation, nothing saved. `POST /projection/run`: validates, saves, runs; answers `success_rate`, `years`, ages, and p10/p50/p90 by year in integer cents, nominal and today's dollars. `GET /projection` also answers `plans: [{name, plan}]`, `plans_left_out` and `scenarios` (the five stress-test stretches, percent by year). `POST /projection/plans {name, plan}` validates as a run does, saves under the name (replacing one of that name), makes the working copy that plan with `from_plan`, simulates nothing; `DELETE /projection/plans/{name}` (404 with a sentence when missing). A plan's name is never in a log line, a progress text or an error sentence. Stress test: a plan may hold `scenario {key, age}` (written and sent only when set): one of five stretches of real calendar years (Great Depression 1929-1932, 1970s inflation 1973-1981, dot-com bust 2000-2002, 2008 financial crisis 2008, 2022) starting in the year the first person reaches `age`; in every path those years take the shipped table's values as they happened, never shifted by the assumptions, a stretch past the plan's end is cut off; every other year is drawn as without it, from the same seed. The answer then holds `scenario {key, label, age, first_year, last_year, start_year, end_year, without_success_rate}` (a second simulation without it). Errors hold no number from the plan |
| Money | The simulated paths are floats, a written exception to the cents rule, inside `projection/` only |

## Container
| Item | Rule |
|---|---|
| Folders | Two host folders: statements (`inbox/`, `processed/`, `failed/`) and data (database, config, secrets, backups). The user can see and copy both |
| Processes | One container running `portfolio start`: engine first, then the web app. A stop signal goes to the engine first; if either ends, the container stops |
| Network | Only the web app's port is published, on the local machine |
| Secrets | A container has no OS keychain. The salt and any key are in an owner-only file in the data folder. A desktop install uses the keychain when present |
| Permissions | Data folder 0700; database, reports and logs 0600 |
| Losing the salt | New files stop matching existing accounts. A backup of the data folder includes it |
| Nothing runs by itself | Nothing is imported until the user presses the button or runs `portfolio sync` |

## Web app
Six views under a row of links: Setup, Import, Portfolio, Projection, App settings, Account settings. Portfolio and Projection appear once there is processed data.

| View | What it does |
|---|---|
| Setup | Shown alone until an SEC contact is saved (a name and an email, stored as one value) |
| Import | Lists the files waiting; "Start importing"; a progress bar per file and an activity box. Afterwards the bars and "What changed" fold away, and "Import status" lists what needs doing: held statements, accounts with no type, the Unclassified share, each with its button |
| Portfolio | Nothing in the sidebar (no view has one). Above the tabs, "Included: *what* · N of M accounts · $total" with a "Change" link (a tertiary button drawn as a link, see below), the line drawn at 1.25rem with "Change" on its middle; *what* is "All accounts", a saved filter's name when the selection is exactly what that filter selects now, or the counts ("2 accounts, 1 institution"). "Change" opens the modal "Accounts included": a "Saved filter" dropdown (only when one exists; choosing fills the boxes), "Account", "Account type", "Institution" (each takes several), "Apply", "Clear all", then "Save this selection as" with "Save" (saves, applies, closes) and, with a saved filter chosen, a tick and "Delete saved filter". Boxes start from the view's selection each time; closing any other way changes nothing. A change of selection resets the drill. The Classify tab is not filtered. No match: the line, "Change" and "Nothing matches these filters." Tabs below |
| Projection | The plan as a list of sentences under "Retirement plan: Default" (the name of the saved plan the page's plan was opened or saved as, with "(changed)" when it differs; a "Change" link on the heading opens the "Saved plans" window: Open (runs the plan at once; needs the tick "Open anyway" when the page's plan would be lost) and Delete; under Run plan, "Save this plan as" for a plan with no name, "Save" and "Save as" for a changed saved plan; a save runs nothing), each with a "Change" link (a tertiary button) at its right end, "Set" while the line is not filled in; nothing in the sidebar. Line 1: the starting balance, no link. Line 2: "Your mix (Stocks A% · Bonds B% · Cash C%) compounds at X% a year, Y% after inflation of Z%." and, on its own line, "Historical returns: Stocks a%, Bonds b%, Cash c%.", the figures the engine's `GET /projection/mix-return` gives for the plan's assumptions (one call per change of them, the last answers kept); with a return moved "(+d.dd vs history)" follows the first figure and the second sentence reads "Your assumed returns: ..." with the values in use. Line 3: you and an optional spouse ("Already retired.", "with no Social Security"). Line 4: savings. Line 5: the withdrawal, dollars or percent. Line 6: "Stress test: none." or "Stress test: the Great Depression (1929–1932) starting at age 60 (2028)."; its window picks None or one of the five and the starting age (opens on the retirement-year age, from your age to your plan-to age); with a stretch the headline adds " with the Great Depression starting at age 60. Without it: 87%." (with a spouse, as its own sentence after the two ages: ". That is with the Great Depression starting at age 60; without it: 87%.") and the chart shades the plan's years it covers. Each of lines 2 to 5 opens a `st.dialog` with "Save": Save writes the modal's values into the plan on the page (kept in the session, so it holds through a visit to another view) and closes; any other close changes nothing and the modal opens next time with the plan's values. The people modal is the five boxes and "Include a spouse" with the spouse's five (Save waits for an age and a retirement year); the withdrawal modal the choice and its box (Save waits for an amount; the other kind's box keeps what was typed); the assumptions modal the big figure with the green or red difference and the after-inflation line above four number boxes (two decimals, plus and minus in tenths, an emptied box or a value outside -5 to 20 goes back to the value in use), a "Reset to history" and Save; its figure follows the boxes before Save and flashes yellow when its text changes, not when the modal opens. "Run plan" (off until lines 3 and 5 are set, with "Set the lines marked above to run the plan." beside it) makes the one `POST /projection/run` with the plan on the page; a value at its history figure (to two decimals) is not sent. Nothing runs when the view opens or a modal saves. After a change the old result stays with "Inputs changed. Press Run plan to update."; a refused run shows "Not run: <sentence>" and keeps the result; a saved plan with no run yet shows "Press Run plan to see the result.". The result: a headline, a fan chart (10th to 90th band, median, red-orange dotted markers at retirement and each Social Security start, and one hover bubble for the nearest year: age and year, then 90th, median, 10th balances), a table of every year in a box of fixed height that scrolls (Year; one Age column, "58 / 55" with a spouse; "Withdrawn from portfolio", the planned withdrawal after Social Security as the median over the paths, a dash before retirement; then the 10th, median and 90th balances), a Today's/Nominal dollars toggle that makes no call, and the fold "What this projection assumes". A saved plan fills the lines; a plan on the page, saved or not, is the one run. One bad entry in the file: a warning above the first-time lines; an unreadable file or two entries: the sentence and no lines | Line 1: a saved filter can supply the starting balance (task 4.6): "Change" opens "Starting balance", a dropdown of "All open accounts" and the saved filters; the line reads "Saved filter *Name*: N of M open accounts"; a filter that is gone shows the engine's sentence, a dash on line 2 and a disabled "Run plan".
| App settings | SEC contact, optional OpenFIGI key, purge |
| Account settings | One row per open account: the label, the date its holdings are as of, when it was imported (display only), a friendly-name box, a type dropdown, Close account. No Save button |

| Portfolio tab | What it shows |
|---|---|
| Allocation | The drill: a treemap (a picture, not clickable), a table, a breadcrumb such as `All > US Equity > Large`. A row click goes deeper. A level where every row has one value is skipped, except the asset-class level. Contributors below: one row per holding with what it is held through and its methods |
| Sectors | Stock dollars (US and Intl Equity), a bar per sector, a table of sector and share, "No sector" last. A row click lists that sector's holdings and scrolls to them |
| Top names | The biggest single stocks across everything, with what is not shown, adding to the portfolio total |
| Overlap | Dollars two funds hold in the same stocks |
| Coverage | Dollars by method, with a total and a legend |
| Classify | Two tables, Unclassified holdings and saved classifications. A click on a row opens the form in a modal |

Rules for the page:
- **One row per company:** rows are grouped by security identifier, not by name, because each fund spells a name its own way. The name shown is the spelling with the most dollars. Rows with no identifier keep their name.
- **Tables that show the top rows** say so ("Top 25 of N") and give the amount not shown, so the parts add to the total.
- **Sorting** is done by the page, by a click on a column header.
- **Links.** Every "Change" and "Set" at the end of a line (Portfolio's `incl_change`, the plan's `proj_c_*`) is a tertiary button drawn as a link: the theme's link colour (written out, since Streamlit 1.67.0 publishes no variable for it: `rgb(36, 79, 180)` light, `rgb(133, 184, 248)` dark) and underlined. One rule, `frames.LINK_CSS`, written once by `ui/app.py`'s `main`.
- **Named filters** are saved in `filters.yaml` by account key and kept by a purge. A filter is live when every box in which it names something still has a value left (an open account, an account type or institution that an open account has). `GET /saved-filters` lists live filters only; the engine deletes one that is not from the file when an account is closed, an account's type changes, a held statement is discarded, and when it starts (not when there is no account at all, so a purge leaves the file as it is). It does not come back when the account is open again. The plan's starting balance (task 4.6) can come from one.
- **A click redraws its own tab:** Sectors and Classify are drawn as fragments (`st.fragment`); a click on a sector, a saved row or a header reruns that tab only, with no new fetch of the exposures. A save or remove on Classify, and any filter change, rerun the whole view, because they change the dollars on every tab. The exposures are never cached: each full run fetches them.
- **Account settings saves as you go:** the friendly-name box saves on Enter or when it is left, and only if its value changed; the type dropdown saves when a type is picked and has no "none" entry once a type is set. Each is an `on_change` callback making one call to the engine. A success leaves "Saved" in that row for the next draw only, and a CSS animation fades it out within about 3 seconds; a failure leaves "Not saved: …" in that row and draws the row's widgets again on new keys, so they show the stored value. Close account opens a modal (`dismissible=False`) with the sentence, OK and Cancel; OK is one call, and a failure is shown in the modal.
- **The Classify form is a modal:** the tab is the two tables. A click on an Unclassified row opens `st.dialog(width="large", dismissible=False)` titled with the holding's name and holding the whole form with Save and Cancel. "Classify by" is `Proxy ticker`, `Rows` or `Private Equity`; the last shows one sentence ("Counted whole as Private Equity. Nothing else to enter.") and no ticker box, editor or Status, and Save sends exactly what Rows sends for one row `{asset_class: "Private Equity", weight: 1.0}` with no proxy and status confirmed (`frames.private_equity_body`; no engine change, no new field in `overrides.yaml`). A saved entry with no proxy, status confirmed and one row holding only that class and a weight opens as Private Equity (`frames.is_plain_private_equity`); any other opens as before. The asset classes are named once, in `frames.ASSET_CLASSES`; a click on a saved row opens the same modal with the entry loaded and Remove too. There is no form or Holding dropdown on the page, and no tick box: Remove in the modal is the confirmation. Both tables are redrawn on a new key after a click, so the same row can be clicked again after Cancel. Cancel sends nothing.
- **The page says it is working:** Save and Remove replace the form in the modal with "Saving…" or "Removing…", then with the engine's answer ("Classified: …", "… is still Unclassified: …", "Removed …", "Not saved: …", "Not removed: …"), and OK closes it. The outcome is kept in session state so one press makes one engine call, and is dropped when the modal closes or the page is loaded again. What was entered is kept in session state too: after a failure OK draws the form again from it, on new widget keys. After OK on a success the whole view reruns (`finish_classify`) and the result is left once on the tab. Page scroll is kept: browser scroll anchoring is off for the page, and a small script puts the page back where it was when OK is pressed, because the full rerun is for a moment one window high. "Loading holdings…" is an `st.spinner`.
- **Scroll:** after a sector click the page scrolls smoothly to the holdings title, once, after the table is drawn; a redraw with no click never scrolls.
- The web app makes no outside call of its own.

## Data handling
- `data/` is git-ignored and holds real financial data.
- Account numbers are stored only as salted hashes plus a last-four label. Account and plan names from a file are not stored.
- **Outbound calls carry only tickers, CUSIPs and ISINs**, to three places: sec.gov, api.openfigi.com and the data provider. Never account data or amounts.
- **SEC contact:** SEC requires a contact in the User-Agent. It is read from the user's config, sent to SEC hosts only, and never written into code, fixtures, logs or commits. Every other service gets a generic client name.
- **Processed files:** `keep_processed: none | 90d | all`, default `90d`. The database is the record once files are deleted.
- The run report carries request counts per host, as counts only.

## Testing
- No live network in tests; every external call uses a recorded fixture. Fixtures hold fake account numbers and values.
- Parser contract tests per broker; snapshot and account rule tests; N-PORT tests on recorded XML; identifier tests; classifier precedence; reconciliation to the cent; engine API reads and writes; a privacy test that no non-SEC request carries the contact.
- Browser tests drive the real engine and web app as separate processes, on the four sample statements.
