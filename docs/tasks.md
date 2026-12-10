# Portfolio X-Ray — Tasks

Work one task per session, in order. A task is done when its exit check passes and its tests are green. Tick the box and note any departure from the design in [deviations.md](deviations.md).

References: [design-v2.md](design-v2.md) (what), [build-spec.md](build-spec.md) (where).

## Before starting (owner: user)
- [x] Wealthscape sample: `tests/fixtures/brokers/wealthscape/Portfolio_Positions_Nov-29-2026_910PMET.csv` (scrubbed). Format notes are in `build-spec.md`.
- [x] Wealthfront sample: `tests/fixtures/brokers/wealthfront/open-tax-lots-2026-11-29.csv` (scrubbed). Format notes are in `build-spec.md`.
- [x] Fidelity sample (401k account): `tests/fixtures/brokers/fidelity/Portfolio_Positions_Nov-29-2026.csv` (scrubbed). Format notes are in `build-spec.md`.
- [x] Wells Fargo Advisors sample: `tests/fixtures/brokers/wellsfargo/WFA_Portfolio_Positions_112926_2141.xls` (scrubbed, binary Excel). Format notes are in `build-spec.md`.
- [ ] Optional: a Fidelity brokerage-account export (tickers, `SPAXX**`, several accounts), scrubbed the same way. Until then the Fidelity plugin is tested on the 401(k) layout only.
- [x] Wealthfront: direct indexing (individual US stocks) plus ETFs for international equities and bonds.

No task is blocked.

## Phase 0 — Spike
Purpose: test the facts the design depends on before building on them. Code goes in `spike/` and may be thrown away. Results go in `docs/spike-findings.md`.

| # | Task | Exit check |
|---|---|---|
| [x] 0.1 | Repo setup: `git init`, `.gitignore` (with `data/`), `pyproject.toml`, `ruff`, `pytest` | `pytest` runs one passing test |
| [x] 0.2 | Ticker → series: load SEC `company_tickers_mf.json`; look up VOO, IVV, FXAIX, BND, a target-date fund, an actively managed fund, and IAU and IBIT (expected to be absent) | Coverage recorded per ticker, including whether ETFs are present; fallback named for any miss |
| [x] 0.3 | N-PORT: fetch and parse the latest filing for VOO; save the XML as a fixture | ~500 holdings parsed; actual field names for asset category, issuer category, country, maturity and derivatives recorded |
| [x] 0.4 | OpenFIGI: map the VOO CUSIPs, and the three collective-trust CUSIPs in the Fidelity fixture | Hit rate, batch size, rate limit and total time recorded; whether collective trusts resolve at all |
| [x] 0.5 | yfinance: sector, country and market cap for the VOO names; `category`, `asset_classes`, `sector_weightings` for the six funds | Failure rate and time recorded; fields confirmed present |
| [x] 0.6 | Bonds and fund-of-funds: parse BND and the target-date fund | Issuer-category split for BND; one level of recursion resolved; weight normalization checked against the design's rule |
| [x] 0.7 | Streamlit drill prototype on fake data: breadcrumb, treemap, table | Drill four levels down and back up using table and breadcrumb clicks |
| [x] 0.8 | Write `docs/spike-findings.md`: what held, what didn't, proposed design changes | **Review point** — stop for design review before Phase 1 |

Phase 0 was reviewed on 2026-11-29. The accepted findings are in design-v2.md ("Changes after the Phase 0 spike") and build-spec.md ("Network rules"). Read both before Phase 1.

## Phase 1 — Core
Purpose: real exports load, reconcile and display, with fund-level classification.

Expect a large "Unclassified" share at the end of Phase 1: mutual funds with no provider category and all 401(k) plan funds stay there until Phase 2 look-through or an override. That is correct behaviour, not a bug.

| # | Task | Exit check |
|---|---|---|
| [x] 1.1 | `models.py`: `Position`, `SecurityInfo`, `FundInfo`, enums | Unit tests for construction and validation |
| [x] 1.2 | `db/`: migration runner, `0001_init.sql` (Phase 1 tables and `v_current_exposures`), `repo.py` basics | Fresh database migrates; running migrate twice is a no-op |
| [x] 1.3 | `config.py`: load and validate `config.yaml` and `overrides.yaml`, with defaults | Tests for defaults, bad values and missing files |
| [x] 1.4 | `sources/`: protocol, registry, auto-detect, `FileSource`, `CsvSource`, `GenericCsv`, shared contract test suite | Generic template parses; contract suite runs against it |
| [x] 1.5 | Fidelity plugin, following "Broker format notes" in `build-spec.md` | Contract suite passes on the fixture: 1 account, 9 positions (6 with no symbol, 3 with a CUSIP), total $1,164,341.83, statement date 2026-11-29 from the footer. `SPAXX**` handling covered by a hand-written test row |
| [x] 1.6 | Wealthscape plugin, following "Broker format notes" in `build-spec.md` | Contract suite passes on the fixture: 8 accounts, 206 positions, total $9,454,828.05, statement date 2026-11-29 from the filename |
| [x] 1.7 | Wealthfront plugin, following "Broker format notes" in `build-spec.md` | Contract suite passes on the fixture: 193 lots summed into 99 positions, total $134,965.02, statement date 2026-11-27 from line 1, snapshot marked "cash not included" |
| [x] 1.7a | `XlsSource` and the Wells Fargo plugin, following "Broker format notes" in `build-spec.md` | Contract suite passes on the fixture: 1 account, 6 positions (1 cash, 5 ETFs), total $228,493.13, statement date 2026-11-27 from "Priced as of"; section totals and the portfolio total reconcile |
| [x] 1.8 | `accounts.py`: salted hash, label, user-given name and type, close, duplicate warning | Tests for each rule in the design's "Account rules" table |
| [x] 1.9 | `snapshots.py`: full-statement semantics, statement date and fallback, current view, same-date replace, drop guard | Snapshot semantics tests from the design's Testing section |
| [x] 1.10 | Row handling and `review.py`: no market value, non-ordinary rows, non-USD, review items | Row tests from the design; snapshot marked incomplete where required |
| [x] 1.11 | `providers/`: protocol, yfinance implementation, cache in `securities` and `fund_profiles`, recorded fixtures. Fund category from the fund overview, then the info field. Symbol normalization function with the alias table | Tests run offline; cache hit avoids a second call; `BRKB`, `BRK.B` and `BRK/B` all map to the provider's `BRK-B`; a fund with no category returns none |
| [x] 1.12 | `classify/`: precedence, overrides (including `proxy`), fund-level (category lookup table, asset-class and sector splits), direct stocks, MMF, alternatives, private-markets funds, bonds and CDs from description, unclassified. A fund with no category is Unclassified and queued for review. Direct-stock region uses the provider's country, marked `heuristic`. Sector names are the provider's 11 | Tests per method; lookup table covers the categories of the sample holdings; a no-category fund lands in Unclassified at full value |
| [x] 1.13 | `exposure.py`: row building per method, largest-remainder rounding, reconciliation | Every position's rows sum to its market value to the cent, including negative values |
| [x] 1.14 | `cli.py`: `import`, `accounts`, `review`, `ui` | Import a fixture file end to end from the command line |
| [x] 1.15 | `ui/`: drill-down with breadcrumb, contributors table, coverage panel, filters. Table key changes on every move (stale-selection bug from the spike); levels with only "Unknown" are skipped; caption says the chart is not clickable. Move `streamlit`, `plotly` and `pandas` to the main dependencies. Delete `spike/` and `tests/test_spike_*.py` | Logic covered by unit tests on pure functions; one browser smoke test drills down by table clicks and back up by breadcrumb against a fixture database; the test suite passes without the `spike` dependency group |
| [x] 1.16 | End-to-end test: all sample files → snapshots → exposures → queries | Totals equal the sample totals; **Review point** |

## Phase 1b — Review fixes and manual classification
Purpose: fix what the Phase 1 review found, and let a user classify a holding without editing a file. Phase 1 was reviewed on 2026-11-30; read "Changes after the Phase 1 review" in design-v2.md first.

| # | Task | Exit check |
|---|---|---|
| [x] 1b.1 | Bond funds and cash: in a bond-category fund, the cash slice is counted as bonds with the fund's bond type and maturity. Equity funds and money market funds are unchanged | `SGOV`, `GBIL` and `FTSM` are 100% US Bonds, maturity Short; `VTEB` is 100% Muni; an equity fund's cash slice is still Cash; `WMPXX` is still Cash |
| [x] 1b.2 | Review items follow their snapshot: replacing a snapshot (same-date import) or discarding a held one closes its open review items | After a same-date re-import, no open review item points at a snapshot or position that no longer exists |
| [x] 1b.3 | Raw rows: every plugin stores every field of the original row (Wealthfront: the list of lots). Mask the account number; leave out the account or plan name | Per plugin: the stored row has every source column except the account name; no clear account number; the Fidelity plan name is not in the database |
| [x] 1b.4 | Override status: `status: confirmed \| estimate` on each entry (default confirmed). Add `exposures.estimate` to `0001_init.sql`. Coverage panel shows dollars classified by estimate | An estimate entry marks its rows; the panel total matches |
| [x] 1b.5 | Record the proxies `VONV`, `PTTRX` and `LINIX` in the provider fixture (tickers only). End-to-end test with `config/overrides.401k.example.yaml` on the Fidelity sample | Eight of nine plan funds classify; only the target-date fund (`LINIX` proxy, mixed region) stays Unclassified, with that reason shown; totals still reconcile |
| [x] 1b.6 | Manual classification: a Classify screen and `portfolio classify list \| set`. Lists Unclassified holdings with value and reason; the user picks a proxy or fills in rows and a status; saving writes `overrides.yaml` (atomic, other entries kept) and reclassifies current snapshots without a re-import | Browser test: classify a holding, it leaves Unclassified at once and stays classified after a later statement is imported; a hand-written entry in the file survives the save |
| [x] 1b.7 | End-to-end over all sample files with the example overrides. Append a "Phase 1b summary" to `spike-findings.md` | Unclassified share per file recorded; **Review point** |

Notes for the builder:
- No database upgrades before beta: change the schema by editing `0001_init.sql` in place. An existing database is deleted and re-imported.
- Saving overrides from the UI does not keep YAML comments. Say so in the file's first line.
- The UI stays read-only on the database except through `importer.py`, `review.py` and the overrides file.

## Phase 2 — Look-through
Purpose: funds resolve to their underlying stocks and bond groups. Starts after the Phase 1 review.

| # | Task | Exit check |
|---|---|---|
| [x] 2.1 | International check (spike-style, results appended to `spike-findings.md`): parse the latest filings for `VXUS` and `AVDE`; resolve their equity rows by ISIN through OpenFIGI; look up a sample of 200 in the data provider. Re-run the 29 VOO names by ISIN and save the responses as a fixture. Try SEC's per-series filing lookup | Recorded: share of dollars resolved to a share-class FIGI, share with a usable provider ticker, which exchange suffixes are needed. **Review point** if under 80% of dollars resolve |
| [x] 2.2 | `http.py`: per-host headers and rate limits, record/replay, SEC contact from config | A request to a non-SEC host never carries the SEC contact; no request to SEC is made when the contact is unset; tests run offline |
| [x] 2.3 | Add the Phase 2 tables from `build-spec.md` to `0001_init.sql` | A fresh database has them; running migrate twice is a no-op |
| [x] 2.4 | `sec/tickers.py`: ticker → CIK, series, class, cached and keyed on series | VOO, VTI and VB (one CIK) resolve to three series; `IAU` and `SPY` return none |
| [x] 2.5 | `sec/nport.py`: find the filing (scan and cache, or the direct lookup if 2.1 proved it), parse into `fund_filings` and `fund_holdings` | The three recorded filings parse to 518, 7 and 16,291 rows; each period is kept, not overwritten |
| [x] 2.6 | `figi.py`: equity rows only; CUSIP then ISIN; US listing preferred; share-class FIGI as the ID; 10 per request; misses cached; optional key | 503 of 503 VOO names resolve from recorded responses; a second run makes no requests |
| [x] 2.7 | `lookthrough.py`: normalization, "Other" rows, lending collateral, cash sweeps, fund-of-funds recursion to depth 3, bond grouping, per-row dates | Weights sum to exactly 100% for VOO, BND and VFFVX; BND yields bond groups, not 16,000 rows; VFFVX resolves through its four child funds |
| [x] 2.8 | `classify/reference_sets.py`: cap and style from the reference ETFs; the US reference set for region | Chubb, Linde and Medtronic classify as US; a stock in both growth and value sets is Blend |
| [x] 2.9 | `classify/` updates: region order, bond types and maturity labels, directly held bonds and CDs through OpenFIGI and description | Each bond type in the design's table has a test; mortgage pools are labelled "Mortgage" |
| [x] 2.10 | `exposure.py`: look-through rows, long tail, reconciliation with negative "Other" values; `portfolio rebuild` | Every position's rows sum to its market value to the cent; rebuild recomputes stored snapshots |
| [x] 2.11 | Cases the spike did not cover: a derivatives-heavy fund, a fund with lending collateral, a fund with no filing. Record a fixture for each | The 10% flag fires; collateral is excluded; the no-filing fund falls back to fund level |
| [x] 2.12 | UI: top names, overlap matrix, coverage panel additions, progress during a cold start | Browser smoke test covers the two new views |
| [x] 2.13 | End-to-end on all sample files | At least 90% of dollars are `lookthrough`, `proxy` or `manual`, not counting 401(k) plan funds without a proxy; **Review point** |

## Phases 3–5
Not broken down yet. Phase 3 now includes the container image, file-based secrets and first-run setup (design-v2.md, "Running as a container").
