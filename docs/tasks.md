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
| [ ] 0.1 | Repo setup: `git init`, `.gitignore` (with `data/`), `pyproject.toml`, `ruff`, `pytest` | `pytest` runs one passing test |
| [ ] 0.2 | Ticker → series: load SEC `company_tickers_mf.json`; look up VOO, IVV, FXAIX, BND, a target-date fund, an actively managed fund, and IAU and IBIT (expected to be absent) | Coverage recorded per ticker, including whether ETFs are present; fallback named for any miss |
| [ ] 0.3 | N-PORT: fetch and parse the latest filing for VOO; save the XML as a fixture | ~500 holdings parsed; actual field names for asset category, issuer category, country, maturity and derivatives recorded |
| [ ] 0.4 | OpenFIGI: map the VOO CUSIPs, and the three collective-trust CUSIPs in the Fidelity fixture | Hit rate, batch size, rate limit and total time recorded; whether collective trusts resolve at all |
| [ ] 0.5 | yfinance: sector, country and market cap for the VOO names; `category`, `asset_classes`, `sector_weightings` for the six funds | Failure rate and time recorded; fields confirmed present |
| [ ] 0.6 | Bonds and fund-of-funds: parse BND and the target-date fund | Issuer-category split for BND; one level of recursion resolved; weight normalization checked against the design's rule |
| [ ] 0.7 | Streamlit drill prototype on fake data: breadcrumb, treemap, table | Drill four levels down and back up using table and breadcrumb clicks |
| [ ] 0.8 | Write `docs/spike-findings.md`: what held, what didn't, proposed design changes | **Review point** — stop for design review before Phase 1 |

## Phase 1 — Core
Purpose: real exports load, reconcile and display, with fund-level classification.

| # | Task | Exit check |
|---|---|---|
| [ ] 1.1 | `models.py`: `Position`, `SecurityInfo`, `FundInfo`, enums | Unit tests for construction and validation |
| [ ] 1.2 | `db/`: migration runner, `0001_init.sql` (Phase 1 tables and `v_current_exposures`), `repo.py` basics | Fresh database migrates; running migrate twice is a no-op |
| [ ] 1.3 | `config.py`: load and validate `config.yaml` and `overrides.yaml`, with defaults | Tests for defaults, bad values and missing files |
| [ ] 1.4 | `sources/`: protocol, registry, auto-detect, `FileSource`, `CsvSource`, `GenericCsv`, shared contract test suite | Generic template parses; contract suite runs against it |
| [ ] 1.5 | Fidelity plugin, following "Broker format notes" in `build-spec.md` | Contract suite passes on the fixture: 1 account, 9 positions (6 with no symbol, 3 with a CUSIP), total $1,164,341.83, statement date 2026-11-29 from the footer. `SPAXX**` handling covered by a hand-written test row |
| [ ] 1.6 | Wealthscape plugin, following "Broker format notes" in `build-spec.md` | Contract suite passes on the fixture: 8 accounts, 206 positions, total $9,454,828.05, statement date 2026-11-29 from the filename |
| [ ] 1.7 | Wealthfront plugin, following "Broker format notes" in `build-spec.md` | Contract suite passes on the fixture: 193 lots summed into 99 positions, total $134,965.02, statement date 2026-11-27 from line 1, snapshot marked "cash not included" |
| [ ] 1.7a | `XlsSource` and the Wells Fargo plugin, following "Broker format notes" in `build-spec.md` | Contract suite passes on the fixture: 1 account, 6 positions (1 cash, 5 ETFs), total $228,493.13, statement date 2026-11-27 from "Priced as of"; section totals and the portfolio total reconcile |
| [ ] 1.8 | `accounts.py`: salted hash, label, user-given name and type, close, duplicate warning | Tests for each rule in the design's "Account rules" table |
| [ ] 1.9 | `snapshots.py`: full-statement semantics, statement date and fallback, current view, same-date replace, drop guard | Snapshot semantics tests from the design's Testing section |
| [ ] 1.10 | Row handling and `review.py`: no market value, non-ordinary rows, non-USD, review items | Row tests from the design; snapshot marked incomplete where required |
| [ ] 1.11 | `providers/`: protocol, yfinance implementation, cache in `securities` and `fund_profiles`, recorded fixtures | Tests run offline; cache hit avoids a second call |
| [ ] 1.12 | `classify/`: precedence, overrides (including `proxy`), fund-level (category lookup table, asset-class and sector splits), direct stocks, MMF, alternatives, private-markets funds, bonds and CDs from description, unclassified | Tests per method; lookup table covers the categories of the sample holdings |
| [ ] 1.13 | `exposure.py`: row building per method, largest-remainder rounding, reconciliation | Every position's rows sum to its market value to the cent, including negative values |
| [ ] 1.14 | `cli.py`: `import`, `accounts`, `review`, `ui` | Import a fixture file end to end from the command line |
| [ ] 1.15 | `ui/`: drill-down with breadcrumb, contributors table, coverage panel, filters | Manual check in the browser against a fixture database |
| [ ] 1.16 | End-to-end test: all sample files → snapshots → exposures → queries | Totals equal the sample totals; **Review point** |

## Phases 2–5
Not broken down yet. Phase 2 tasks are written after the Phase 0 review, since the spike findings may change them.
