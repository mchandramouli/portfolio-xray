# Spike findings

Spike run 2026-11-29. Code in `spike/` (throwaway); recorded responses in `tests/fixtures/{nport,figi,yfinance}/`. Per-task detail follows the summary.

## Summary

| Question | Verdict |
|---|---|
| Ticker → series (SEC `company_tickers_mf.json`) | **Held.** ETFs included. Misses: IAU, IBIT, GLD (expected), SPY (UIT, unexpected) |
| N-PORT fetch and parse | **Held, with a detour.** Filing lookup is per CIK, not per series; needs a scan. VOO: 518 rows parsed |
| OpenFIGI | **Held with ISIN fallback.** CUSIP alone 94%; CUSIP then ISIN 100% on VOO. Collective trusts: 0 of 3 |
| yfinance | **Held.** 471/472 stocks with sector, country, cap; funds 9/9 with asset classes. Mutual-fund `category` is patchy |
| Bonds and fund-of-funds | **Held.** Issuer categories and maturity present; one level of recursion resolves 4/4. Agency MBS has no bond-type bucket |
| Weight normalization rule | **Did not hold as written.** Sums to 99.8% (BND). Fixed, see deviations |
| Streamlit drill | **Held.** 4 levels down by table clicks, back up by breadcrumb, verified in a browser |

Phase 0 exit check: VOO resolves to 518 N-PORT rows, 503 CUSIPs and 472 tickers (all 503 with the ISIN fallback), with sector, country and cap for 471 of those 472; drill works.

## Proposed design changes (for review)

| # | Change | Why | Affects |
|---|---|---|---|
| 1 | **Normalize over included + netted-other rows** so weights sum to exactly 100%. Logged in deviations | Literal rule gives 99.81% for BND | Look-through, 1.13 |
| 2 | **Find a fund's filing by scanning the CIK's filings for the matching `seriesId`**; cache accession → series | Submissions API is per CIK; VOO took 7 fetches, VFFVX 9 | Look-through step 2 |
| 3 | **Identifier order: CUSIP, then ISIN**, no `exchCode` filter on the first pass | 31 of 503 VOO CUSIPs miss (all non-US-domiciled, US-listed); ISIN resolves all | Look-through step 4 |
| 4 | **Do not FIGI-resolve debt rows.** Classify bonds from `issuerCat`, `maturityDt`, `country` | BND has 16,291 rows, 8,868 of them individual bonds; per-bond lookups cost ~30 min and add nothing | Look-through, bonds |
| 5 | **Add a bond type for agency/MBS** (`USGSE`, `USGA` = 20% of BND) | Design lists Treasury, agency, muni, corporate; MBS is its own large block | Dimensions, exposure schema |
| 6 | **Shorts are `payoffProfile ≠ Long`, not only `derivativeInfo`** | BND's 9 short TBA rows have no derivative element | Normalization |
| 7 | **Fund-of-funds detected by `issuerCat = RF`**, not `assetCat` | Child funds are tagged `EC` | Look-through step 3 |
| 8 | **`data_as_of` per exposure row**, not per position | VFFVX's children report 2026-07-31 and 2026-09-30 | Exposure model |
| 9 | **Fund category: `fund_overview.categoryName`, then `info.category`; allow "none"** | Mutual funds return `None` from `info`; FCNTX has neither | Fund-level lookup |
| 10 | **Add a `UIT` / symbol-table path** (SPY) | Not in the SEC file, no N-PORT | Alternatives table, overrides |
| 11 | **Sector vocabulary = Yahoo's 11 sectors**; map the SEC SIC fallback to it | yfinance returns Yahoo names for stocks and funds alike | Classification |
| 12 | **MBS maturity is contractual** (30y) so the maturity bucket overstates "long"; label it, or use fund category | BND shows 37.5% long | Bond maturity |
| 13 | **Table-drill UI: bump a key counter on each move; skip levels that have only "Unknown"** | Stale selection bug; bonds have empty cap/style/sector | UI, 1.15 |
| 14 | **Cold-start budget:** OpenFIGI is 250 ids/min; the Yahoo path is 0.34 s per ticker | A multi-fund portfolio takes minutes on first run; show progress and cache misses | Providers, `figi.py` |
| 15 | **SEC contact** is `sec_user_agent` in config; an email must never be sent to other services | Spike mistake, see below | `http.py`, config |

Not exercised: lending-collateral exclusion (no collateral rows in VOO, VFFVX or BND), the 10% "Other/Derivatives" flag (max seen 0.19%), a derivatives-heavy fund, funds with no N-PORT filing. Phase 2 should test these.

Process note: in 0.4 the OpenFIGI requests carried the SEC contact email in the User-Agent. The email was authorized for SEC only. Removed from the OpenFIGI scripts; those requests, and commits 0.2–0.7, still contain it.

---

# Detail by task

## 0.2 Ticker → series (`spike/s02_tickers.py`)
- `company_tickers_mf.json` fetched with a User-Agent (no UA → HTTP 403). 28,669 rows; fields `cik, seriesId, classId, symbol`.
- **ETFs are present.** Open item "does it cover ETFs" → yes.

| Ticker | Kind | Found |
|---|---|---|
| VOO, IVV, VTI, VB, QQQ, VXUS, SCHF, VWO, VTEB, DGRO, SGOV | ETF | yes |
| FXAIX | index mutual fund | yes |
| BND | bond ETF | yes |
| VFFVX | target-date | yes |
| FCNTX, AGTHX | active | yes |
| IAU, IBIT, GLD | grantor trusts | **no** (expected) |
| SPY | UIT | **no** (unexpected; not a 1940-Act series in this file) |

- Fallback for misses: the built-in alternatives symbol table (IAU, IBIT, GLD) per design; SPY needs a proxy override to IVV/VOO or an EDGAR search. Add a "UIT" note to the symbol table/override docs.
- Caveat: a CIK can hold several series (VOO/VTI/VB all CIK 36405; IVV/DGRO/SGOV all CIK 1100663). Key on `seriesId`, not CIK.

## 0.3 N-PORT for VOO (`spike/s03_*.py`, `spike/nport_parse.py`)
- Fixture: `tests/fixtures/nport/VOO_S000002839_2026-09-30.xml` (public data, 496 KB). Period 2026-09-30, filed 2026-11-27.
- **Finding the filing is the hard part.** `data.sec.gov/submissions/CIK….json` lists filings per CIK (form `NPORT-P`, `reportDate`, accession) but not per series. Vanguard Index Funds (CIK 36405) files one accession per series per period, so the series must be found by fetching each filing's `primary_doc.xml` and matching `<seriesId>`. VOO took 7 fetches (~4 s, cached). Design step 2 implies a direct lookup; it needs this scan. Cache the accession → series map.
- Submissions `recent` holds ~1000 filings; older periods need the `files[]` extra JSON.
- Parsed 518 `invstOrSec` entries: 505 equity (EC), 2 short-term investment (STIV, Vanguard market liquidity fund), 11 derivatives (DE, S&P futures).

Actual field names (namespace `http://www.sec.gov/edgar/nport`):

| Need | Element | Seen in VOO |
|---|---|---|
| Name / title | `name`, `title` | derivatives have `name` = `N/A`; use `title` |
| Identifiers | `cusip`, `identifiers/isin@value`, `identifiers/ticker@value` | 15 rows have `N/A` CUSIP (the 11 derivatives + 4 others) |
| Value | `valUSD` (dollars), `pctVal` (a **percent**, not a fraction) | |
| Asset category | `assetCat` | `EC` 505, `STIV` 2, `DE` 11 |
| Issuer category | `issuerCat`; on derivatives `issuerConditional@issuerCat` + `@desc` | `CORP` 505, `RF` 2, derivatives `OTHER` |
| Country | `invCountry` | `US` 507, `N/A` 11 |
| Maturity | `debtSec/maturityDt` | none in VOO; check in BND (0.6) |
| Derivatives | `derivativeInfo/<futrDeriv\|fwdDeriv\|swapDeriv\|optionSwaptionWarrantDeriv…>` | 11 futures, negative `valUSD` (unrealized gain/loss) |
| Long/short | `payoffProfile` | `Long`, or `N/A` on derivatives |
| Units | `units` | `NS` shares, `NC` contracts |
| Lending | `securityLending/isCashCollateral`, `isNonCashCollateral`, `isLoanByFund` | all `N`; 3 equities lack `isLoanByFund` |
| Fund | `genInfo/seriesName`, `seriesId`, `repPdDate`; `fundInfo/netAssets` | |

Normalization check (design rule):
- Sum of `pctVal` = 100.12; `Σ valUSD / netAssets` = 1.0012 (liabilities, mostly securities-lending payables). So raw weights over-sum, as the design predicted.
- Included (EC + STIV, not derivative) = 507 rows, $1.7319T. Derivatives net −$45.4M = −0.0026% of included. Dividing by the included sum gives 100%; the "Other/Derivatives" row is a tiny negative value.
- No cash-collateral rows in VOO, so the collateral exclusion was not exercised here; test on a lending-heavy fund in 0.6 or Phase 2.
- 95% of dollars needs 310 of 507 names (cap-weighted but not very concentrated). The "long tail" rule leaves ~200 names in "Other (N names)" for VOO.
- Top names: NVIDIA 8.4%, Apple 7.4%, Microsoft 5.8%, Amazon 3.7%, Alphabet 3.1%.

Design implications:
- Negative derivative values mean "Other/Derivatives" must allow negative `value_cents`; largest-remainder rounding must handle negatives (already in task 1.13).
- `weight` for derivative rows is NULL (bucket `derivative_short`) per schema; the netted row is created at exposure build time.

## 0.4 OpenFIGI (`spike/s04_figi.py`, `spike/s04b.py`; fixtures `tests/fixtures/figi/`)
No API key (unauthenticated tier). Requests carried only CUSIPs/ISINs.

| Measure | Result |
|---|---|
| Batch size | **10** jobs per request (11 → HTTP 413) |
| Rate limit | **25 requests / 60 s** (`ratelimit-limit: 25`, `ratelimit-policy: 25;w=60`); no 429 hit at 1 request per 2.5 s |
| Throughput | 503 CUSIPs in 51 requests, 140 s (self-throttled to 2.5 s/request). Ceiling ~250 ids/min |
| VOO CUSIP hit rate, `idType=ID_CUSIP` + `exchCode=US` | 472 / 503 = **94%** |
| Same, retried without `exchCode` | 2 more (Kenvue, Warner Bros Discovery) |
| Remaining 29 | All have CUSIPs starting `G`/`H`/`N`/`V`/`Y` (CINS: Ireland, Bermuda, Switzerland, Netherlands… e.g. Accenture, Chubb, Linde, Medtronic), US-listed |
| Those 29 by **ISIN** | **29 / 29 resolved** |
| Combined (CUSIP, then ISIN for misses) | 503 / 503 = 100% |
| Collective trusts (Fidelity fixture: `09261F630`, `59515R401`, `92204U104`) | **None resolve**: "No identifier found." They go to proxy/manual, as the design says |

Result fields: `figi, name, ticker, exchCode, compositeFIGI, securityType, securityType2, marketSector, shareClassFIGI, securityDescription`. No sector, country or market cap.

Design implications:
- Lookup order must be **CUSIP, then ISIN** (N-PORT supplies both). Without the ISIN fallback ~6% of VOO's names, mostly large caps, would be unresolved.
- Do not filter by `exchCode` on the first pass; it only costs a retry. A response may hold several listings; pick the `exchCode=US` composite.
- Cold-start cost: a 3,000-name universe (several funds) is ~300 requests, ~12 min at the limit. Cache misses too (`identifier_map` already allows NULL).
- An optional API key raises limits; make it a config setting, not a requirement.
- Test fixtures must record per-request responses; the `voo.json` fixture is keyed by CUSIP.

## 0.5 yfinance (`spike/s05_yf.py`, `spike/s05_funds.py`; fixtures `tests/fixtures/yfinance/`)
yfinance 1.8.0, unauthenticated. Only tickers sent.

**Stocks: the 472 VOO tickers resolved through FIGI**

| Measure | Result |
|---|---|
| Failures (exception) | 0 / 472 |
| Missing `sector` and `country` | 1 / 472 (`FISV`, a stale ticker; FIGI returned the old symbol) |
| `marketCap` present | 472 / 472 |
| Time | 162 s sequential, 0.34 s per ticker; no throttling seen |
| Fields used | `sector`, `industry`, `country`, `marketCap`, `quoteType` |
| Symbol form | Yahoo needs `BRK-B`; FIGI gives `BRK/B`. Normalization function required (as build-spec says) |

Sector names are Yahoo's (`Technology`, `Financial Services`, `Consumer Cyclical`…), not GICS names (no "Information Technology"). The sector dimension must use one vocabulary; map once.

**Funds (9 tried: VOO, FXAIX, BND, VFFVX, FCNTX, VXUS, SCHF, IAU, IBIT)**

| Field | Result |
|---|---|
| `asset_classes` | 9 / 9. Keys `cashPosition, stockPosition, bondPosition, preferredPosition, convertiblePosition, otherPosition`; fractions that sum to ~1 |
| `sector_weightings` | 6 / 9. Empty for BND, IAU, IBIT (no equity). Keys `technology, financial_services, consumer_cyclical, realestate, basic_materials, …` (11 sectors, fractions) |
| `category` via `.info` | ETFs 6 / 6 (`Large Blend`, `Intermediate Core Bond`, `Foreign Large Blend`, `Commodities Focused`, `Digital Assets`). **Mutual funds 0 / 3 (None)** |
| `category` via `funds_data.fund_overview['categoryName']` | VOO, FXAIX (`Large Blend`), VFFVX (`Target-Date 2055`) found; **FCNTX None** |
| `top_holdings` | 9 / 9, ten names with `Holding Percent` |
| Time | 0.4–0.9 s per fund |

Design implications:
- **Category source:** use `fund_overview.categoryName`, fall back to `info.category`. FCNTX has neither, so the lookup table needs a "no category" path: fall to `asset_classes` + `sector_weightings` with region Unknown, and queue for review. Design says fund-level maps the category; an actively managed mutual fund can lack one.
- **Gold and crypto trusts** report `otherPosition = 1.0` and categories `Commodities Focused` / `Digital Assets`. Category-driven Alternatives detection works; the symbol-table fallback is still needed for tickers yfinance does not know.
- **Funds' `stockPosition` includes foreign stock.** US vs international split must come from category (`Foreign Large Blend`) in fund-level mode, as designed.
- VFFVX (target-date 2055) shows 90% stock / 8% bond at fund level, which works without recursion; the N-PORT route (0.6) is more precise.
- The fund-level sector split is Yahoo's 11 sectors; same vocabulary as the stock sectors above, good.

## 0.6 Bonds and fund-of-funds (`spike/s06_*.py`)
Fixtures: `tests/fixtures/nport/BND_…xml.gz` (19 MB raw, gzipped to 0.8 MB; tests must read it with `gzip`), `VFFVX_…xml`, `tests/fixtures/figi/vffvx_children.json`.

**BND (Vanguard Total Bond Market, period 2026-09-30): 16,291 rows**

| Issuer category (`issuerCat`) | % of dollars |
|---|---|
| `UST` Treasury | 48.5 |
| `CORP` corporate | 28.4 |
| `USGSE` US gov-sponsored agency (Fannie/Freddie MBS) | 15.3 |
| `USGA` US gov agency (Ginnie MBS) | 4.9 |
| `NUSS` non-US sovereign | 1.6 |
| `RF` registered fund (liquidity fund) | 0.9 |
| `MUN` municipal | 0.4 |

- Asset categories: `DBT` 8,868, `ABS-MBS` 7,098, `ABS-CBDO` 324, `STIV` 1.
- **Issuer categories map to the design's bond types** except agency MBS (`USGSE`, `USGA`), which is 20% of BND and has no design bucket. Needs a bond type "Agency / Mortgage" (or "Agency" + "MBS" from `assetCat`).
- Maturity: `debtSec/maturityDt` present on 16,290 / 16,291 rows. Buckets by dollars (as of period end): short < 3y 24.6%, intermediate 3–10y 37.0%, long > 10y 37.5%, none 0.9%. MBS maturity is contractual (30 years), so MBS inflates "long"; effective duration would differ. Design's bucket rule works but overstates long for mortgage pools.
- Country is not the same as sector for bonds: `US` 14,841, `CA` 295, `GB` 181, `N/A` 174. Region from country works.
- **Shorts without `derivativeInfo`:** 9 `payoffProfile = Short` rows (TBA mortgage sales, `FNCL 2 10/26`), no derivative element. Detect the "other/short" bucket by `payoffProfile != Long` as well as `derivativeInfo`, as design says "derivatives and short positions".
- 5 rows lack a CUSIP (3 foreign sovereigns have ISIN only; a fund-of-fund and a TBA have none). ISIN fallback matters here too.
- No lending collateral rows (`isCashCollateral` all `N`).
- File size: 19 MB, 16k rows. Parse in ~2 s. Long tail rule needs thought: BND's 16k lines are individual bonds; resolving 95% by names is impractical, so bonds should stay at issuer-category / maturity level, not FIGI-resolved per bond. Recommend: no FIGI lookup for debt rows; use `issuerCat`, `maturityDt`, `country` directly.

**VFFVX (Target Retirement 2055): 7 rows**

| Row | `assetCat` | `issuerCat` | Share |
|---|---|---|---|
| Total International Stock Index | EC | RF | 36.4% |
| Morningstar Total Stock Market Index (VSMPX) | EC | RF | 54.6% |
| Total Bond Market II Index | EC | RF | 5.8% |
| Total International Bond II Index | EC | RF | 2.5% |
| Market Liquidity Fund | STIV | RF | 0.5% |
| S&P 500 and 10yr Treasury futures | DE / DIR | – | −0.01% |

- **Fund-of-funds detection:** `issuerCat = RF` (registered fund). Note the underlying funds' `assetCat` is `EC` (equity), not a fund category, so `assetCat` alone cannot detect them.
- **One level of recursion resolved:** the four child funds' CUSIPs → OpenFIGI → tickers (VGTSX, VTBIX, VTILX, VSMPX; securityType "Open-End Fund") → `company_tickers_mf.json` → series → N-PORT filing. 4 / 4 resolved; children hold 8,868 / 15,087 / 7,748 / 3,534 rows. So one level works end to end.
- **Staleness:** children have different periods: 2026-09-30 (VSMPX, VTBIX) and **2026-07-31** (VGTSX, VTILX). Reporting dates vary within one parent; `data_as_of` must be per row, not per position.
- Filing scan: 1–2 fetches each for the child funds, 9 for VFFVX itself (series within a CIK share a period).
- The 2026-07-31 filings for VGTSX / VTILX are the latest N-PORT-P present; the quarter-end filing for those series is not published yet (60-day lag, fiscal-year differences).

**Weight normalization check (design rule)**

| Fund | Long included | Other/short rows | Other as % of long | Σ weights if "Other" row added at reported value |
|---|---|---|---|---|
| VOO | 507 | 11 | −0.0026% | 99.9974% |
| VFFVX | 5 | 2 | −0.0109% | 99.9891% |
| BND | 16,282 | 9 | −0.1947% | 99.8053% |

- The design says weight = value ÷ sum of included values (sums to 100%) **and** adds a netted "Other/Derivatives" row at reported value. These two together do not sum to 100%. The shortfall is small but visible and breaks the invariant that a position's rows sum to its market value.
- Fix (logged in deviations.md): divide by the sum of included **plus** the netted other value, so the Other row is just another weight and the total is exactly 100%. Equivalent for exposure rows: value = position value × (row value ÷ Σ all non-collateral rows).
- Derivative values are unrealized gain/loss (small, negative), not notional. Short TBA values are market values of the short, also negative.
- Flag threshold (> 10% other share) was never close: max 0.19% here. Test it on a derivatives-heavy fund in Phase 2 before trusting it.

## 0.7 Streamlit drill prototype (`spike/drill.py`, `spike/s07_app.py`, `spike/s07_browser.py`)
Fake data, 400 rows, 7 levels (asset class → region → cap → style → sector → underlying → source holding). Pure logic in `drill.py`; Streamlit page is a thin layer.

**Exit check passed in a real browser** (headless Chromium via Playwright, `s07_browser.py`): level 1 → 5 by clicking table rows (four drills), then 5 → 1 by clicking breadcrumbs. Unit tests (`tests/test_spike_drill.py`) cover the logic; `tests/test_spike_app.py` covers breadcrumb navigation with Streamlit `AppTest`.

What worked:
- Path in `st.session_state`, breadcrumb as buttons, table row selection (`st.dataframe(on_select="rerun", selection_mode="single-row")`) as the drill action. No chart click events needed, as v2 proposed.
- Treemap of two levels (`px.treemap`) next to a one-level table; children always sum to the parent (tested at each level).

What to know:
- **Stale selection:** a table keyed only by level keeps its selected row after navigating, and re-triggers a drill. Fix: key the table with a counter that bumps on every move (`nav`). Without it, going up then down misbehaves.
- `AppTest` cannot click a dataframe row, so table drills are only testable in a browser. Keep one browser smoke test for the real UI (Phase 1, task 1.15); keep logic in pure functions for unit tests.
- Selecting a row needs the checkbox column (the left edge of the canvas-rendered grid). The table is drawn on a canvas, so cell text is not in the DOM; browser tests click by position.
- Dead-end levels: a node whose child level is all `Unknown` (bonds have no cap/style/sector) makes the user click through four "Unknown" levels. Phase 1 UI should skip levels with a single `Unknown` child, or let the user pick the level order.
- Treemap clicks were not used; clicking the chart does nothing, which is acceptable but may surprise users. Say so in the UI caption.

---

# Phase 1 summary

Built 2026-11-29, tasks 1.1 to 1.16 (including 1.7a), one commit each. **Review point.**

## What was built
- `models.py`, `config.py`, `db/` (migration runner, `0001_init.sql`, `repo.py`), `accounts.py`, `snapshots.py`, `review.py`, `exposure.py`, `importer.py`, `cli.py`.
- `sources/`: registry with content-based detection, `CsvSource`, `XlsSource`, generic template, Fidelity, Wealthscape, Wealthfront, Wells Fargo; one shared contract suite.
- `providers/`: protocol, yfinance, cache in `securities` and `fund_profiles`, symbol normalization (`BRKB`, `BRK.B`, `BRK/B` → `BRK-B`), a tickers-only recorder.
- `classify/`: precedence, overrides and proxy, fund-level category table with asset-class and sector splits, direct stocks, money market, alternatives, private-markets funds, bonds and CDs from description, Unclassified.
- `ui/`: drill-down with breadcrumb, contributors, coverage panel, filters. `spike/` and `tests/test_spike_*.py` deleted; `streamlit`, `plotly`, `pandas` are main dependencies.

## Results
- **Tests:** 323 pass, `ruff check` clean. They include one real-browser smoke test (4 drills down by table click, back up by breadcrumb) and an end-to-end test over all four samples. All offline.
- **Totals reproduced:** Fidelity $1,164,341.83 (9); Wealthscape $9,454,828.05 (206, 8 accounts); Wealthfront $134,965.02 (193 lots → 99, cash not included); Wells Fargo $228,493.13 (6, section and portfolio totals reconcile). Grand total $10,982,628.03; exposure rows sum to it, and every position reconciles to the cent.
- **Unclassified share (of each file's dollars):**

| File | Unclassified | Why |
|---|---|---|
| Fidelity 401(k) | 100.0% | All 9 plan funds: no symbol, no proxy or override yet |
| Wealthscape | 3.8% | DVHIX and ORNYX: the provider returns no category |
| Wealthfront | 0.0% | |
| Wells Fargo | 0.0% | |
| **All four** | **13.9%** | |

  By method across all files: heuristic (direct stocks, cash, private markets) 52.0%, fund_level 34.1%, unclassified 13.9%. This is the expected Phase 1 shape. The coverage panel lists each Unclassified holding with its reason.

## Deviations
All logged in `deviations.md`. The main ones: `fetch()` returns `Statement`s (account fields moved off `Position`); `number_hash` and `flag` columns added to `0001` in place; mixed-region categories (target-date, allocation, world) stay Unclassified until look-through.

## Could not verify
- **Live behaviour of the UI and CLI.** Only run against recorded provider responses and fixture databases. Live provider calls were made only to record `tests/fixtures/yfinance/holdings.json` (211 tickers, nothing else sent).
- **OS keychain salt.** `KeychainSalt` is wired in `cli.py` but every test uses a fixed salt; its first-run path was never exercised.
- **Non-ordinary row detection** (options, margin debt, pending) is a text and sign heuristic tested only on synthetic rows. None of the four samples contains one.
- **Direct bonds and CDs** are tested on invented descriptions; the samples hold none.
- **Fidelity brokerage layout** (tickers, `SPAXX**`, several accounts) and **Wells Fargo sections other than cash and ETFs** have never been seen; those paths run on hand-written rows only.
- **Stock vs. ETF** for Wealthscape's "Common Stock/ETF" relies on the provider; a ticker it does not know and that is not a fund falls to Unclassified.
- **Browser test** uses headless Chromium found in the local Playwright cache and skips itself if absent.
- **Git history:** commits 0.2 to 0.8 still contain the SEC contact email. Not touched, nothing pushed, no remote added. Every Phase 1 commit was checked for email addresses and account numbers; none found.

# Phase 1b summary

Tasks 1b.1 to 1b.7 done. Offline throughout; live provider calls only to record `VONV`, `PTTRX`, `LINIX` (tickers only).

## Built
- Bond-fund cash counts as bonds (`SGOV`, `GBIL`, `FTSM` 100% US Bonds / Short; `VTEB` 100% Muni). Equity funds and money market funds unchanged.
- Review items close with their snapshot (same-date replace, rejected hold).
- Every plugin stores the whole original row; account number masked, account name left out. Wealthfront keeps the list of lots as JSON.
- Override `status: confirmed | estimate`; `exposures.estimate`; coverage panel shows estimate dollars.
- `portfolio classify list | set` and a Classify tab; saving rewrites `overrides.yaml` atomically, keeps other entries, reclassifies current snapshots without a re-import.

## Results
- **Tests:** 364 pass, `ruff check` clean, including a browser test of the Classify tab.
- **Totals unchanged:** grand total $10,982,628.03; every position reconciles to the cent.
- **Unclassified share, with `overrides.401k.example.yaml`** (Phase 1 in brackets):

| File | Unclassified | Why |
|---|---|---|
| Fidelity 401(k) | 8.7% (100.0%) | `BTC LPATH IDX 2030 M` only: `LINIX` proxy is a mixed-region target-date fund, waits for look-through (Phase 2) |
| Wealthscape | 3.8% (3.8%) | `DVHIX`, `ORNYX`: no provider category |
| Wealthfront | 0.0% | |
| Wells Fargo | 0.0% | |
| **All four** | **4.2% (13.9%)** | |

- **By method, all files:** heuristic 52.0%, fund_level 34.1%, manual 5.8%, proxy 3.9%, unclassified 4.2%.
- **Estimates:** $655,232.91 (6.0% of the portfolio) is classified from entries marked `estimate`.

## Deviations
Five new entries in `deviations.md`: the 1b.1 noise rule; for 1b.6, the writable Classify screen, the CLI form, `PORTFOLIO_PROVIDER_FIXTURE`, and a config `TypeError` fix.

## Could not verify
- Classify screen against the live provider: tested with recorded answers only.
- The proxies' categories come from the provider as recorded on 2026-11-30; `PTTRX` reports a cash slice of -58.8% (leverage). In a bond fund it nets against the bond slice, giving 94.8% US Bonds and 5.2% Other; the provider's data is taken as is.

---

# Phase 2 — task 2.1 International check

Run 2026-11-30 from scratch scripts outside the repo. Sent: ISINs to OpenFIGI, constructed ticker symbols to Yahoo, series IDs to SEC. The SEC contact went to SEC hosts only, read through the config loader.

## Filings
| Fund | Series | Period | Rows | Equity rows (EC, long) | With ISIN | Names for 95% of dollars |
|---|---|---|---|---|---|---|
| VXUS | S000002932 | 2026-07-31 | 8,868 | 8,725 | 8,706 (99.8%) | 3,179 |
| AVDE | S000066456 | 2026-08-31 | 3,336 | 3,328 | 3,328 (100%) | 1,295 |

- ISIN is the identifier to use for international rows: only 719 of VXUS's and 379 of AVDE's equity rows carry a CUSIP. 18 VXUS equity rows have neither.
- Both filings are larger than VOO's (8.3 MB and 3.4 MB). VXUS has 51 `EP` (preferred), 46 `DFE` and 41 `DE` rows besides `EC`.
- Different filing periods again: VXUS 2026-07-31, AVDE 2026-08-31.

## OpenFIGI by ISIN
Resolved the names making up 95% of each fund's equity dollars: 3,364 unique ISINs, 337 requests, about 14 minutes at 2.5 s per request. No 429.

| Fund | Dollars attempted | Resolved to a share-class FIGI | Resolved with a US listing |
|---|---|---|---|
| VXUS | 95.2% | **94.7%** | 80.1% |
| AVDE | 96.9% | **96.8%** | 94.4% |

- Share of dollars resolved is well above the 80% bar, so no review stop. The remaining ~5% of dollars is the long tail, which was not attempted.
- Most foreign names have no US listing. For them the FIGI is the ID and the chosen listing is a foreign exchange. Exchange codes picked when no US row exists: IN, TT, KS, CH, BZ, JP, AB and others. Two spellings of Taiwan (`TT (Taiwan Stock Exchange)`, `TT (Taipei Stock Exchange)`) appear as codes, so match on the prefix.
- Re-run of the 31 VOO names that missed by CUSIP (the spike said 29; the recorded miss file holds 31): **31 of 31 resolve by ISIN.** Saved as `tests/fixtures/figi/voo31_isin.json`, keyed by ISIN.

## Data provider (Yahoo), 200-name sample
Random sample (seed 7) of resolved VXUS and AVDE equity rows. For each: the listings' tickers turned into Yahoo symbols with an exchange suffix, up to four tried, first with sector and country wins.

| Measure | Result |
|---|---|
| Usable ticker with sector and country | 178 of 200 names (89.0%), **91.1% of the sample's dollars** |
| AVDE | 71 of 71 |
| VXUS | 107 of 129 (90.6% of dollars) |
| Misses | Taiwan 12, India 5, and one each in Qatar, Israel, Korea, Chile, UAE |

Suffixes that were needed (count of found names): `.T` Tokyo 41, `.F` Frankfurt 27, none (US listing) 21, `.L` London 11, `.TO` Toronto 11, `.AX` Sydney 11, `.DE` 7, `.PA` 6, `.AS` 5, `.SS` 5, `.SZ` 4, `.JO` 4, `.MC` 3, `.HK` 3, `.KS` 3, `.OL` 3, `.SW` 3, `.MI` 2, `.ST` 2, `.BR` 2, `.NS` 2, `.HE` 1, `.LS` 1.

- **A mapping from OpenFIGI exchange code to Yahoo suffix is needed**, and the choice of listing matters: `.F` (Frankfurt) works for 27 names but is a poor listing to prefer when a home listing exists. Prefer the home-country exchange from the N-PORT country, then a US listing, then any.
- Taiwan did not resolve with `.TW`; Yahoo uses `.TW` for TWSE and `.TWO` for the OTC board, and OpenFIGI's Taiwan codes are inconsistent. India resolves only some names with `.NS`.
- Yahoo was asked per candidate, so a name costs up to four calls at 0.34 s. 200 names took about 4 minutes.
- Consequence for Phase 2: sector and cap for foreign names will be missing for ~9% of dollars. The design already says cap, style and sector fall back to the fund category for international names and region comes from the filing's country, so nothing breaks. Plan for it.

## Per-series filing lookup
**Works.** `https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=<seriesId>&type=NPORT-P&dateb=&owner=include&count=10&output=atom` takes the series ID (`S000…`) in the CIK parameter and returns that series' own NPORT-P filings, newest first, as an Atom feed with `accession-number` and `filing-date`.

| Series | Latest accession | Filed |
|---|---|---|
| VXUS `S000002932` | 0000736054-26-000275 | 2026-09-28 |
| AVDE `S000066456` | 0001193125-26-439142 | 2026-10-30 |
| VOO `S000002839` | 0000036405-26-000657 | 2026-11-27 (matches the recorded fixture) |

- `count` must be one of 10, 20, 30 … 500; other values return 400.
- One request per fund replaces the CIK scan (VOO took 7 fetches). The filing is then fetched from `/Archives/edgar/data/<cik>/<accession without dashes>/primary_doc.xml`.
- Not tested: whether the feed is reliable for every series (e.g. a fund with no filing returns an empty feed, assumed), and whether SEC treats the cgi-bin path under the same 10 requests a second. Task 2.5 uses this lookup, with the CIK scan as the fallback if the feed comes back empty.

## Verdict
No review stop: share of dollars resolved is 94.7% (VXUS) and 96.8% (AVDE), above 80%.


# Phase 2 summary

Tasks 2.1 to 2.13 built 2026-11-30, one commit each. **Review point.**

## What was built
- `http.py`: one client, per-host headers and limits, record and replay. The SEC contact goes to SEC hosts only; with no contact no SEC request is made.
- `sec/tickers.py`, `sec/nport.py`: ticker to series; per-series filing feed (proved in 2.1, no CIK scan); parse into `fund_filings` and `fund_holdings`, each period kept.
- `figi.py`: equity rows only, CUSIP then ISIN, US listing preferred, share-class FIGI as the ID, misses cached. Also tickers (direct stocks) and CUSIPs (direct bonds).
- `lookthrough.py`: normalization, Other row, lending collateral, cash sweeps, fund-of-funds to depth 3, bond grouping, per-row dates.
- `classify/reference_sets.py`, `classify/lookthrough_parts.py`: US membership, cap and style from reference ETFs; region order; bond types and the Mortgage label; direct bonds through OpenFIGI.
- `exposure.py`: signed allocation for negative Other rows; `portfolio rebuild`.
- UI: Top names, Overlap, and look-through additions to Coverage. Progress on stderr for slow steps.
- Phase 2 tables in `0001_init.sql`.

## Results
- **Tests:** 532 pass (364 at the end of Phase 1b), `ruff check` clean, all offline. Browser test covers the two new views.
- **Totals reproduced** in the live run: all four files equal their statement totals; 37,996 exposure rows; 0 positions fail reconciliation.
- **2.1 international check:** VXUS 94.7% and AVDE 96.8% of dollars to a share-class FIGI; 89% of a 200-name sample to a Yahoo ticker; per-series lookup works (details above).
- **Share of dollars by method, per sample file** (live run, with `overrides.401k.example.yaml`):

| File | lookthrough | proxy | manual | heuristic | fund_level | unclassified |
|---|---|---|---|---|---|---|
| Fidelity 401(k) | 0.0% | 36.5% | 54.8% | 0.0% | 0.0% | 8.7% |
| Wealthscape | 34.0% | 0.0% | 0.0% | 60.2% | 5.9% | 0.0% |
| Wealthfront | 80.2% | 0.0% | 0.0% | 17.0% | 2.8% | 0.0% |
| Wells Fargo | 99.5% | 0.0% | 0.0% | 0.0% | 0.5% | 0.0% |
| **All four** | **32.3%** | **3.9%** | **5.8%** | **52.0%** | **5.1%** | **0.9%** |

- **Exit check (2.13):** lookthrough + proxy + manual is **42.0% of all dollars**, which misses 90% as written. Direct stocks are 52.0% of the portfolio and are `heuristic` (now with reference-set region, cap and style). Of fund dollars it is 84.8%; excluding Alternatives funds, which are never looked through, 97.5%. Reviewer to say which denominator was meant.
- **Unclassified:** 4.2% before, 0.9% now (`BTC LPATH IDX 2030 M` only, $101,109; `LINIX` is not in the SEC fund file, so its proxy cannot be looked through).
- **Cold start: 82 minutes** (4,934 s, 1,087 requests) for all four files, with no OpenFIGI key. This is the main open problem; see deviations.
- **Reference sets:** `us` 3,442 names (VTI names to ~97% of weight); cap and style sets 151 to 599 names each.

## Deviations
All in `deviations.md` under Phase 2: the US set covers ~97% of VTI; signed allocation; `rebuild` scope; look-through only with a contact; synthetic collateral fixture; the 10% flag cannot show for Alternatives funds; UI choices; the unmet exit-check reading; cold start; unstored recording.

## Could not verify
- **Lending collateral on real data.** No filing of about 60 sampled reported a collateral row as `Y`; the fixture is synthetic.
- **The 10% flag in a normal import.** It fires on PCRIX (-16.9%) only when expanded; PCRIX is Alternatives, so a real import never expands it.
- **Foreign names:** about 9% of a 200-name sample had no Yahoo ticker (Taiwan and India worst), so sector is Unknown for them. Cap and style for foreign names come from the fund category.
- **Offline coverage of the full run.** The 82-minute run is not stored; offline tests cover a subset.
- **First-use reference build inside an import** was tested with stubs; the live run built the sets by calling the builder directly.
- **Fund-of-funds beyond VFFVX** (depth 2 or 3 on real data) and **funds with a CUSIP-less child** are untested.
- **Rate limit and 429 handling** against the live OpenFIGI: none occurred, so the retry path ran only on stubs.
- **Git history:** commits 0.2 to 0.8 still hold the SEC contact. Not touched; nothing pushed; no remote. Every Phase 2 diff was scanned for the contact and for email addresses; none found.


# Phase 3a summary (engine)
Built 2026-11-30 in one session, tasks 3.1 to 3.7, one commit each. Stopped at the review point; 3.8 is not started.

## What was built
- **3.1** `reference` method for direct stocks the reference sets place (stocks placed by provider data alone stay `heuristic`). Top names keeps single stocks only (no `fund_level` or `unclassified` rows). US rows carry `market_type` "US". Coverage panel reports look-through stock dollars with a developed/emerging value.
- **3.2** `secrets.py`: keychain when one works, else `data/secrets/<name>` (0600, folder 0700). An existing keychain salt is found first. The account salt moved here from `accounts.py`.
- **3.3** Optional OpenFIGI key (`OPENFIGI_API_KEY` or the store): batch 100 and 0.25 s spacing with a key, 10 and 2.5 s without. Limits confirmed on openfigi.com/api/documentation on 2026-11-30 (25 and 250 requests a minute; 10 and 100 jobs).
- **3.4** `paths.py` (folders, `PORTFOLIO_INBOX_DIR`), `settings.py` (SEC contact into `config.yaml`, key into the store; both owner-only).
- **3.5** `sync.py`, `portfolio sync`, `portfolio backup`. Inbox scan by content hash, import, move to `processed/` or `failed/`, `keep_processed`, stale refresh, report to `sync_runs` and `reports/`.
- **3.6** `progress.py` (`DbSink`), tables `sync_files` and `sync_activity`, stage and estimate on `sync_runs`.
- **3.7** `background.py`, `synclock.py`: `start_processing` launches `portfolio sync` as a detached process and returns; one at a time; stale runs cleared.

## How progress is stored (what 3b reads)
| Where | What |
|---|---|
| `sync_runs` | `status` (running, done, failed, interrupted), `heartbeat_at` (every second), `stage`, `stage_done`, `stage_total`, `eta_seconds` for the slow step now running, `report` (JSON) when done |
| `sync_files` | one row per file in the run, in order: `name`, `size_bytes`, `source_id` (detected brokerage), `status` (waiting, working, done, held, failed), `step`, `done`, `total`, `detail` |
| `sync_activity` | the last 200 plain-text lines of the run, newest by `activity_id` |

A bar per file is `done / total` with `status` and `step`; the activity zone is the newest lines of `sync_activity` plus `stage` and `eta_seconds`. A reader needs no engine code. The waiting list before a run starts comes from `sync.scan_inbox` (name, size, detected brokerage; reads and hashes, changes nothing). The summary after a run is `sync_runs.report`. Activity lines hold tickers, series ids and counts only; file names mask digit runs of seven or more.

## Results
- **Tests:** 606 pass (532 at the start of the phase), `ruff` clean, all offline. 74 are new.
- **Two starts, one sync:** two `start_processing` calls and a third from another connection launch one process; verified with real child processes.
- **Kill mid-run:** after SIGKILL the row stays `running`, the lock file is free, the next start (or the app building its context) marks it `interrupted`, files show `waiting`, no half-built snapshot remains, and a new run finishes both files. SIGTERM ends the run as `interrupted` directly.
- **All four samples through `run_sync`:** four files done, total $10,982,628.03, 11 snapshots; a second run changes nothing (snapshot, position, exposure and review counts equal).
- **Developed/emerging coverage:** 100% of look-through stock dollars in the samples (12,606,364 of 12,606,364 cents); the sample's direct stocks are `reference`.
- **Privacy:** the SEC contact is in no tracked file and no commit of this phase; email-shaped matches in the diff are decorators and a placeholder. Test progress rows contain no contact and no account number.

## Deviations
All in `deviations.md` under Phase 3a: Top names rule and "US" label (3.1); `importing` file status, held files stay in the inbox, scope of the stale refresh, WAL mode (3.5); throttled progress writes and per-position commits, new progress tables (3.6); OS file lock decides liveness, recovery on every start and press, SIGTERM as interrupt, `PORTFOLIO_NO_KEYCHAIN` (3.7).

## Could not verify
- **A live run.** No live call was made in this phase; the stale refresh, the key path to OpenFIGI and the `sec.gov` refresh ran on stubs and recorded answers only.
- **A real keychain.** Keychain behaviour is tested with fakes; the real macOS keychain and a container with none were not exercised. The `fail`/null backend check in `system_keychain` is untested against a real headless backend.
- **Windows.** `fcntl` is absent there; the heartbeat fallback (60 s) is tested by rule, not on Windows. File modes mean little there.
- **Estimates.** The estimate in `eta_seconds` is a straight rate from the step's start; it is tested with a fake clock, not against a real 1,240-name look-up.
- **File ownership in a container** (`3.12`) is not touched yet.
- **A browser reading while a sync writes.** Tested with a second connection and a thread; the web app (3.8) does the real reading.
- **Held-file handling in the report.** A file that needs an account name stays in the inbox; the run report lists it as held, but the web app does not show it until 3.8 and 3.9.
- **Progress at scale.** Per-position commits and a 1 s heartbeat were measured on 99 positions only; the 206-position Wealthscape file and cold-start lookups were not timed with the sink on.

## For the 3b builder
- `sync_files.status` for a file with no matching plugin is `failed` with the reason in `detail`; the file is already in `failed/`.
- Start with `background.start_processing(paths)`; it returns `(run_id, started)` at once. Poll the three tables above; call `background.active_run(repo, paths)` to learn if a run is live (it clears a stale one).
- The web app opens the database read-only for reads. `start_processing` and settings writes use their own short connections.
- The child is `python -m portfolio_xray.cli sync --run-id N`; its text output goes to `reports/sync-run-N.log`.


# Phase 3 summary (review fixes, web app, bundle, container, guide)
Built 2026-12-01 in one session, tasks 3.7b to 3.14, one commit each. Stopped at the review point.

## What was built
- **3.7b** Snapshots are `building` until complete. `finalize_snapshot` removes the snapshot it replaces and sets the final status in one transaction. Every reader, the drop guard and `rebuild` ignore `building`; recovery deletes them. Schema edited in place.
- **3.7c** A held file moves to `processed/`; a file needing an account name stays in the inbox with one open item. Progress text and the child's log hold no amounts (a `scrub` guard on every write; the reason is a fixed sentence). Added `no_account_number.csv`.
- **3.7d** `SecretStore.delete` clears keychain and file. Placeholder rows are not stale. "Looking up ticker" for stocks, "fund" only once known. Schema comment fixed.
- **3.8** Processing view (`ui/views/processing.py`): waiting files with brokerage and size, Start Processing, a bar per file, an activity zone with step count and estimate, a summary when the run ends. Reads the newest run only; a failed start shows a plain reason.
- **3.9** Setup panel for the SEC contact, account name and type, held snapshots, dismiss, naming a file, OpenFIGI key. All writes go through `actions.py`.
- **3.10** `portfolio bundle export`; bundle of the seven lookup tables (6.0 MB gz) shipped in the package; an empty database is seeded on first start.
- **3.11** Four samples on the shipped bundle in replay mode: totals match, every position reconciles, no network.
- **3.12** `Dockerfile`, `compose.yaml`, `start.sh`. Non-root (uid from `start.sh`), read-only root, `cap_drop ALL`, published on 127.0.0.1 only. Data folder 0700, database, reports and logs 0600, set by the app.
- **3.13** `docs/user-guide.md`.

## Results
- **Tests:** 665 pass (606 at the end of 3a, so 59 new), `ruff` clean. All offline. Browser tests (Chromium) cover the processing view, first run and review items.
- **First run with the bundle (offline, replay):** 4 files, 1.7 s; **0 provider calls, 0 OpenFIGI requests, 0 filing downloads, 1 SEC request** (the filing feed of one money-market child fund the recording has no filing for). In the container through the page: 6.7 s and 8.2 s for the four files. The Phase 2 cold start was 82 minutes and 1,087 requests.
- **Fund look-through share:** 95.6% of dollars in funds that can be looked through (3.11); stricter than the 97.5% of Phase 2, which counted any look-through row.
- **Image size:** 1.06 GB (python:3.12-slim, pandas, streamlit, plotly, yfinance and their dependencies).
- **Container, by hand:** built and run on Docker Desktop 4.40 (macOS 15.8.1). Page opened, contact set, four samples dropped, Start Processing, bars and summary seen, all four files `done`, totals $10,982,628.03. Stop and start kept the data. `docker stop` mid-run left the run `running` and one `building` snapshot; the next start marked it `interrupted`, removed the snapshot, listed both files as waiting, kept the view unchanged and a new run finished. The files in `statements/` and the data are owned by the user who started it.
- **Image contents:** 20,148 files across the layers scanned for the real SEC contact and its local part: none. No statement file in the image. No `data/` or `docs/` or `tests/`. The bundle holds lookup tables only (no `@`, no account hash, no contact).

## Deviations
Phase 3b in `deviations.md`. The one that matters most: **the data lives in a Docker named volume, not a mounted host folder.** On Docker Desktop for Mac a bind-mounted folder does not enforce file locks, SQLite's write lock included. This was found by the first run, which lost a file to a foreign-key error when the web app and the sync collided. `start.sh --data-folder` keeps the bind mount for Linux. The app now tests whether locks are enforced and warns when they are not.

Also: the page reruns itself once when a run ends (a click in that instant can be lost); `PORTFOLIO_SYNC_COMMAND` and `PORTFOLIO_NO_KEYCHAIN` are test and container switches; `CachedProvider.fund` answers "not a fund" from a fresh stock row.

## Could not verify
- **A live run.** No live call was made. The container run used a dead proxy (all outbound calls refused), so the one SEC request and the provider were never exercised live; first-run time with real network is not measured. The bundle's data is the Phase 2 recording from 30 November, so its entries pass 30 days on 30 December and are fetched again.
- **Linux and Windows.** The container was run on macOS only. User ids, `fakeowner` mounts and `--data-folder` on Linux are untested; Windows has no `fcntl` (heartbeat fallback only).
- **Docker Desktop's other file-sharing modes.** The lock failure was seen on this install's bind mount (type `fakeowner`). Whether a different sharing mode enforces locks was not tried.
- **A first-time user.** The guide was written from what was run, and its backup and restore commands were run. Nobody followed it from nothing.
- **Layout of the page on a phone or a narrow window**, and the look of the Classify tab inside the new page.
- **The held-file path through the container.** Held and needs-a-name files were tested outside Docker.
- **Provider terms.** Whether Yahoo's per-stock data may be redistributed in the bundle (carried over from Phase 2).
- **Estimates at scale.** The activity estimate was tested with a stubbed 1,240-item step, not a real one.
- **Image size.** 1.06 GB was not reduced.


# Phase 3c-1 summary (engine and API)
Built 2026-12-01 in one session, tasks 3.15 to 3.19, one commit each. Stopped at the review point; 3.20 is not started.

## What was built
- **3.15** `engine/`: `db.py` (one write transaction at a time by a fair in-process lock; read-only connection per thread), `core.py` (start: open, seed, recover; state), `app.py` (FastAPI; the `X-Portfolio-Client` header and `Host` check), `server.py` (binds the port first), `client.py`. `portfolio engine`.
- **3.16** The sync is a thread (`engine/job.py`) with in-memory progress (`progress.MemorySink`). A stop ends it at the next position, discards the snapshot being built and lets the engine exit. Removed: `background.py`, `synclock.py`, the database progress sink, `sync_files`, `sync_activity`, the extra `sync_runs` columns, `PORTFOLIO_SYNC_COMMAND`. The last three database copies are kept in `backups/`.
- **3.17** `engine/queries.py` holds the read SQL; every data set the page shows is an endpoint.
- **3.18** `engine/writes.py` and the write endpoints. Three review fixes: a discarded statement can be imported again; naming a file closes its `unnamed_account` item once imported; the summary counts directly held new securities only.
- **3.19** The CLI calls the engine, or runs one for its own length. `portfolio start` (supervisor) runs the engine and the web app together.

## Endpoints (33)
`GET /health`, `/state`, `/inbox`, `/exposures`, `/filters`, `/coverage/accounts`, `/coverage/lookthrough`, `/coverage/unclassified`, `/warnings`, `/review/counts`, `/review/accounts`, `/review/files`, `/review/items`, `/review/list`, `/accounts`, `/unclassified`, `/sync`. `POST /sync`, `/import`, `/classify`, `/backup`, `/rebuild`, `/settings/contact`, `/settings/openfigi-key`, `/accounts/{key}/name|type|close`, `/files/{hash}/name`, `/snapshots/{id}/confirm|discard`, `/review/items/{id}/dismiss|resolve`. `DELETE /settings/openfigi-key`. Details in build-spec.md ("Engine API").

## Results
- **Tests:** 713 pass, 2 skipped (the first-run browser test, until 3.21); `ruff` clean; all offline. 665 at the end of Phase 3b. The engine tests use the framework's test client; the real-process tests (`portfolio start`, two commands at once) bind loopback ports only.
- **Reads while a sync runs:** every endpoint answers during a run held mid-file, and none returns a `building` snapshot. Polling `GET /sync` took a few milliseconds throughout (limit asserted: 1 s).
- **Saves during a sync:** 20 account-type saves during a run of the four samples; the longest took **299 ms**, the median 4 ms; totals at the end $10,982,628.03; integrity and foreign-key checks clean. A save made while a file is held mid-import waits for it and then succeeds.
- **Stop:** an idle engine stops in well under 2 s. A stop signal during a run ends it as interrupted, deletes the `building` snapshot, leaves the view on the earlier statement and the file in the inbox. `portfolio start` + SIGTERM mid-way through a 30,000-row statement: exit code 0, run `interrupted`, no snapshot, both ports closed, no process left.
- **Single instance:** a second engine on the same port exits with code 3 and has not created its data folder.
- **API privacy:** every endpoint was called on the four samples (over 100 KB of responses) and searched for the SEC contact (a placeholder), an OpenFIGI key and every clear account number the fixtures hold (the 4-character ids are the labels themselves): none.
- **By hand, real processes:** `portfolio sync` with no engine did the run and left no listener; `portfolio start` brought both up; the engine answered 403 without the header and with a foreign `Host`; a second engine refused; two `sync` commands at once made one run (the second printed "already running; waiting for it" and the same report); SIGTERM left nothing running.
- **New securities in the first-run summary:** 205 (of 320 positions), from 8,010.

## Deviations
All in `deviations.md` under Phase 3c-1. The ones that matter: the engine's single write connection is wrapped so existing code that commits in many places is ordered without a rewrite (3.15); the importer no longer commits per position, so a save waits for one file's transaction (about 0.1 s for the biggest sample) rather than one position (3.16); `ui/queries.py` is not deleted yet, because the page still imports it and the comparison tests need it (3.17); the listening socket uses `SO_REUSEADDR` (3.19).

## Could not verify
- **A real stop through Docker.** `docker stop` and a container's signal handling are 3.22's.
- **A kill of the engine process mid-run on a host folder** (the "ten random kills" exit check of 3.22), and the engine on Docker Desktop's mount. Nothing here ran in a container.
- **Two writers in one process on a real disk under load.** The write lock was tested with six threads and with saves during a run; the spikes in review-notes did not cover it either.
- **A first run with the network.** Everything was offline; the SEC contact in `data/config` was never read by a test.
- **Windows.** `os.killpg` and `start_new_session` are POSIX only; the supervisor would need another way to stop a group there.
- **A run on a very large statement.** A save waits for the file in progress; a 30,000-row file holds the write lock for its whole import (about 8 s), so a save during it would wait that long. The exit check (2 s) holds for the sample files.
- **`unnamed_account` closing is by institution and source, not by file** (see the deviation): two nameless files from one source named in one run would both close.
- **The page.** It still reads the database file directly and still needs `PORTFOLIO_DATA_DIR`; 3.20 removes that. Run alone, `portfolio start` serves a page whose reads work only because it can see the data folder.


# Phase 3c summary (engine service, web app on the API, container, guide)
Built 2026-12-01 to 2026-12-02, tasks 3.19b to 3.23 in this session (3.15 to 3.19 are in the 3c-1 summary), one commit each. Stopped at the review point.

## What was built
- **3.19b** The 3c-1 review fixes. Every run starts from the settings on disk (a classification, contact or key saved since the engine started is used with no restart). A stop is noticed before reconciling, before the review items (every 200), before finalizing, before the file is moved, before the stale refresh and before the report; if the grace period ends first the engine records the run interrupted and deletes `building` snapshots itself. `POST /backup` copies the last committed state from a read connection and never waits for a run. `testserver` is no longer an allowed `Host`. The `unnamed_account` item carries the file's hash.
- **3.20** The web app has no database and no data path. `ui/queries.py` and `actions.py` are gone; `ui/frames.py` shapes data frames; every view calls `engine/client.py`. A test parses every file under `ui/` and fails on a forbidden import or a data-path string; I checked it by adding one. With the engine absent the page says so and retries; it recovers when the engine is back.
- **3.21** Browser tests drive a real engine and a real web app as separate processes (`tests/browser_helpers.stack`). A slow run is `PORTFOLIO_PROVIDER_DELAY`, not a child process. 8 browser tests: processing view, first run and review items, a nameless file, drill-down, top names, overlap, coverage, classify. None sets `PORTFOLIO_SYNC_COMMAND`.
- **3.22** One container runs `portfolio start`. The data and the statements are host folders. The named volume, init step, bind-mount file, lock test and warning are removed.
- **3.23** `docs/user-guide.md` for a host data folder; build-spec layout rewritten from the files that exist.

## Results
- **Tests:** 739 pass, none skipped (713 at the end of 3c-1, 665 at the end of 3b), `ruff` clean. All offline.
- **Image size:** 1.06 GB (python:3.12-slim, streamlit, pandas, plotly, yfinance, fastapi). 20,363 files across the layers were scanned for the real SEC contact and its local part: none. No statement file and no database file in the image.
- **First run in the container, through the page** (placeholder contact, outbound requests refused, shipped bundle): container start to page answering 3 s; Start Processing to the summary on the page **2.3 s** for the four samples (320 positions), drill-down drawn 3.2 s after the click. 157 new securities (of 320 positions). Offline and from the bundle; first-run time against the real network is not measured.

## What was run for 3.22 (Docker Desktop 4.40 for Mac, macOS 15.8.1, data in a host folder: mount type `fakeowner`)
- **Start:** `docker compose up -d` with `./data` and `./statements` as host folders, as the starting user (uid 502). Healthy. Only `8501` is published, on `127.0.0.1`. `curl` to host `127.0.0.1:8502` and `localhost:8502`: no answer; inside the container the engine answers (`403` without the client header).
- **The page:** set the contact, four samples dropped in the inbox, Start Processing: all four `done`, per-institution totals equal the samples ($10,982,628.03). The page shows the host's folder as the inbox, not `/statements/inbox`.
- **Ten `docker kill`s, a save every second, killed at random points during runs** (seed 20261201, 10 rounds; each round a 15,000 or 20,000-row statement (the generator could also pick 30,000; it did not) dropped beside the four samples so a run lasts, a save of an account type once a second through the API, `docker kill` 1.7 to 5.8 s into the run with the file between 2,026 and 7,897 positions in):
  - From the host, right after each kill and before the engine restarted: `integrity_check` ok, no foreign-key violation, no inconsistent current position, and in every round one `building` snapshot and one `running` run left behind, as expected. 10 of 10.
  - After the container restarted: the engine's start-up recovery reported `{runs: 1, building: 1}` each time, then `building` 0, `running` 0, integrity ok, foreign keys clean, current view total $10,982,628.03 unchanged. 10 of 10.
  - Saves: **38 succeeded before a kill, the slowest 0.36 s; 0 failed before a kill**; the one failure was a save sent in the instant after a kill.
  - A final run with the four samples dropped again: `done`, sample total $10,982,628.03 (matches), integrity ok.
- **What the kill test found:** the first attempt had saves failing their 10 s limit during every run (10 of 10): the importer held the write lock for the whole file, so with 15,000 to 30,000 rows a save waited 5 to 15 s. The importer now commits every 250 positions (the snapshot is `building`, so nothing reads it); a save waits for 250 positions at most. The ten kills above are the second, full run. The first attempt also showed that the health check failed when the container was given proxy variables (it asked the proxy about 127.0.0.1); it now bypasses any proxy.
- **`docker compose stop` during a run** (a 30,000-row statement, 3,406 positions in): stopped in **2 s**, exit code 0; the run `interrupted`, no `building` snapshot, the view still $10,982,628.03, `integrity_check` ok, the file still in the inbox. Started again: healthy, no restart counted.
- **The engine killed inside the container** (`kill -9` on its pid): `portfolio start` logged "The engine ended (exit code -9); stopping", the container stopped and Docker restarted it (restart count 1, healthy about 30 s later, page answering).
- **The web app launcher killed inside the container:** "The web app ended (exit code -9); stopping", container restarted (count 2), healthy, page answering.
- **Permissions as seen on the host:** data folder `drwx------`, every file `-rw-------`, every subfolder `drwx------`; `find` for anything with group or other bits: none. The statements folder keeps the user's own modes; the moved files belong to the host user.
- **Backup and restore (3.23):** engine copies in `backups/` hold a whole database (integrity ok, the same total) and, after several runs, exactly three remain, all `0600`. A full folder copy with the app stopped, the data folder deleted, restored from the copy and started: the same total came back and a later statement matched its existing account (previous total shown, change $0.00, still 11 accounts), so the key in `secrets/` was restored with it.

## Deviations
All in `deviations.md` under Phase 3c-2. The ones that matter: a save no longer waits for a whole file (commit every 250 positions, partly reversing the 3.16 choice); a backup taken mid-file is a recoverable copy, not a clean one (it can contain the `building` snapshot, which start-up recovery removes); the page and the engine's `GET /state` are the only source of "is a contact set"; the container's health check ignores proxy settings; `PORTFOLIO_PROVIDER_DELAY` and `PORTFOLIO_HTTP_OFFLINE` are test switches.

## Could not verify
- **A live run.** No live call was made. The container ran with a placeholder contact and outbound requests refused, so first-run time on a real network, and look-through against the SEC, were not exercised in the container.
- **Docker's other file-sharing modes, Linux and Windows.** One machine, one Docker Desktop version, one mount type. The kill test shows one process on that mount survives being killed; it does not show other mounts do.
- **Docker Desktop or the VM dying, a power cut, a sleeping laptop.** `docker kill` stops the container's processes; it does not lose the host's page cache.
- **A kill at every step.** Ten random kills landed inside the import of a large file each time; none landed in the moment between a file's commit and its move to `processed/`, the report write, or a backup copy. The stop-between-steps tests cover those with a signal, not a kill.
- **Two writers in one process under real load beyond these tests.** The saves in the kill test were one a second.
- **The first-time user.** I followed the guide's install, stop, start, backup and restore steps in a fresh copy of the project and ran them; nobody has read it cold.
- **The page on a phone or a narrow window.**
- **A statement of hundreds of thousands of rows.** A save waits for 250 positions, which for these files is milliseconds; the largest file tested was 30,000 rows.
- **The parked bundle expiry.** Not touched in 3c; fixed in Phase 3d. The guide now tells the user plainly that entries older than 30 days are looked up again, and that a copy that has sat for a month needs the internet on its first run. After 2026-12-30 the bundle stops helping.
- **Windows.** The supervisor uses POSIX process groups.

# Phase 3d summary (tasks 3.25 and 3.26)

## What was built
- One age limit, `lookup_max_age_days` (config, default 90), in a new `freshness.py`. Every store (data provider cache, fund filings, fund ticker list) shares one `Freshness`. No other age is left in `src/`; a test fails if one comes back.
- A refresh that fails for any reason uses the stored data and does not stamp it, so the next run asks again. Only a lookup with nothing stored can fail, and it goes to fund level or Unclassified as before.
- A host that is unreachable or overloaded (transport error, timeout, 429, 5xx, refused offline) is asked once per run. A 404 or a bad answer about one item does not take the host out.
- The run report carries `refresh_failures`; the summary page and `GET /warnings` show one plain line (count and oldest fetch date, no amount, no contact).
- Not changed: what is fetched, the bundle, the OpenFIGI identifier map (identifiers do not go stale), anything else about caching.

## Tests
- 756 passed after 3.25; ruff clean. 3.26 changes only docs and one docstring.
- `tests/test_lookup_age.py` (17 tests): offline, stored fetch dates aged in place, requests refused or answered by stub.

## Aged-bundle numbers (shipped bundle, four samples, no live call)
| Run | Total | Unclassified | Look-through | Time | Failed refreshes |
|---|---|---|---|---|---|
| Fresh | $10,982,628.03 | 0.93% | 32.3% | 1.8 s | 0 |
| Aged 60 days | $10,982,628.03 | 0.93% | 32.3% | 1.9 s | 0 |
| Aged 120 days, no network | $10,982,628.03 | 0.93% | 32.3% | 2.0 s | 6,277 |

- At 120 days the 6,277 failed refreshes are 6,214 `yahoo finance` + 63 `sec.gov`; oldest data used 2026-08-04. Each stock held through a fund is a stored lookup, hence the count.
- Every run makes one request for a money-market fund the bundle has no filing for.
- At 120 days with the network answering (stub): 51 held-fund filings refreshed and stamped; the 19 reference funds nobody holds stay aged.

## Could not verify
- **A live run.** No live call was made; answers were stubs or refusals.
- **The line in a real session.** A count in the thousands was not shown to a user; it may read as alarming.
- **Aged data inside the container.** Run in-process only.
- **The bundle was not rebuilt**, so its dates are still the build dates; they cross 90 days in late February 2027.
- **Slow or partial answers** (a host that answers but very slowly) beyond the timeout handling.
- Release steps before testers were not done (not builder tasks).

## Task 3.27 results (Phase 3d review fixes)
Tests: **775 passed** (756 + 19 new in `tests/test_lookup_failures.py` and `tests/test_lookup_age.py`); ruff clean. One browser test (`test_ui_firstrun_browser`) failed once in a full run and passed alone and in the next full run.

| Exit check | Result |
|---|---|
| No bundle, four samples, the 5th provider lookup fails once | 211 distinct tickers asked, as with no failure. Unclassified **4.23%**, the same as no failure; the failed ticker (AMZN) is asked once more at the end of the run and repaired (212 calls). Before the fix: 5 calls, 70.64% |
| Three failures in a row stop a host; a success between does not | Failures at calls 3, 5, 7, 9: host never out, every ticker asked. Failures at 3, 4, 5: out after the 5th call, the rest not asked, reported as missing |
| Bundle aged 120 days, no network | Provider asked 3 times, sec.gov 3 times at most; total $10,982,628.03, Unclassified 0.93%, look-through 32.3%; **rows equal a fresh run row for row, GSIMX included** (before: 57 rows differed, GSIMX fell to fund level only in the fresh run). Line: "Could not refresh data for 70 funds and their holdings ..." (6,277 stored lookups in `failed`) |
| A missing lookup shows in the line and is repaired by the next run | `test_a_missing_lookup_is_asked_for_and_repaired_by_the_next_run`: first run "1 holding could not be looked up ...", the next run (network back, nothing dropped in the inbox) asks for it and reclassifies |
| After an offline save, the next save with the network back asks the provider | `test_a_save_made_offline_does_not_stop_the_next_save_asking_the_provider`; the first save's reason says the lookup failed, not "does not know". Fails without `new_run()` |
| "Network answering" test | A feed listing each fund's stored filings: total, Unclassified and look-through shares equal a fresh run. An empty feed with a statement date keeps look-through (32.3%) |
| No amount in either sentence | Checked on the report line of the aged run and on `line()` outputs |

**Found beyond the brief.** The task expected the aged run to differ from fresh only in the line. It also differed in GSIMX: in a fresh offline run the money-market child fund's feed request raised `NotRecorded`, which lost the whole parent's look-through (the fresh run was the worse one). (f) fixes that, so both runs now look GSIMX through.

**Could not verify.**
- No live call was made; every answer was a stub or a refusal. A real host answering slowly, with 429s, or with half a feed, has not been seen.
- The three-strike rule against real Yahoo throttling: a real 5-in-a-row throttle would put the host out for the run and show up as missing holdings; the next run asks again.
- Three timeouts in a row cost three real waits before a host is out (accepted in the task).
- The wording of the line in a real session, and the container, were not run.
- The `list` case ("Could not refresh the list of funds") has wording the task does not give; I chose it.

## Task 3.28 results (Task 3.27 review fixes)
Tests: **779 passed** (775 + 4 new); ruff clean.

| Exit check | Result |
|---|---|
| (a) The test fails before and passes after | `tests/test_fund_without_filing.py`: first run SEC refusing (fund level, counted missing), second run SEC answering with nothing new in the inbox. Before: 0 feed requests and the fund stays at fund level. After: SEC is asked for the fund, VOO is looked through, the line is gone |
| (a) One request per run for a fund with no filing at SEC | Two statements, two dates, many steps: 1 feed request in the run, and 1 again in the next run. On the shipped bundle, fresh: still 1 SEC request (the money-market child), unchanged |
| (b) N equals the directly held funds with stored data, computed in the test | Aged 120 days, no network, four samples: the line says **58** funds (was 70), the test computes 58 from the database. `funds_all` stays 70, `failed` stays 6,277 |
| Rows equal a fresh run, row for row | 0 rows differ either way, GSIMX included; Unclassified 0.93%, look-through 32.3% |
| Nothing says "asked once per run" for a failed host | `grep` finds none; the one left is the fund list, which is tried once per run |

**Could not verify.** No live call: a fund with no filing at SEC costing one request per run is shown against a stub, not the real feed. "Held directly" ignores funds reached only through an override proxy.

## Task 3.29 results (remember that a fund has no filing)
Tests: **789 passed** (779 + 10 new in `tests/test_no_filing_mark.py`); ruff clean.

| Exit check | Result |
|---|---|
| Run 1 on the shipped bundle, four samples, SEC answering from a stub | **6 feed requests before and 6 after** (the same series). Marks written: those 6 series |
| Run 2, empty inbox | **5 feed requests before, 0 after.** The failing test (written first) asserted none and failed with the 5 |
| A new statement for an existing account | No request for a marked series |
| Marks aged 120 days | Each held series asked once and restamped; the one only reached through a look-through (the money-market fund inside GSIMX) is not asked by an empty-inbox run and stays aged |
| `lookup_max_age_days: 1`, marks two days old | Asked again; with 90 it is not |
| SEC refusing, or answering 503 | Nothing stamped; the next run asks and then stamps |
| Expired mark, feed now lists a filing | Stored, mark deleted, no line |
| Exposure rows on the samples | **Equal to the rows before this task, row for row** (23,559 rows compared) |
| The 3.28 test (SEC down, then answering) | Passes unchanged |
| New database still seeds from the bundle | Yes; `fund_no_filing` is not a bundle table |

A mutation that stamps on a failed request fails three tests.

**Changed test.** `test_a_fund_with_no_filing_at_sec_is_asked_once_per_run` (3.28) said the next run asks once more; with the mark it asks none. Its last assertion was changed from 1 to 0. Logged in `deviations.md`.

**Could not verify.**
- No live call: SEC's real feed behaviour for a fund with no filing is a stub.
- A fund that starts filing is seen up to `lookup_max_age_days` late (accepted).
- The skip in a container or across an engine restart was not run; the mark is in the database, so it should persist.

## Live cold run (2026-12-02)
Container (`-p pxrcold`, shipped bundle, real network, no proxy), temporary data and statements folders, `overrides.401k.example.yaml` as `overrides.yaml`, the four `SAMPLES`. Product code and tests unchanged. Nothing broke.

| | Run 1 (four samples) | Run 2 (empty inbox) |
|---|---|---|
| Wall time, start to done | 49.2 s | 1.0 s (report: same second) |
| Run report | done, 4 files, 156 new securities, 11 open review items (10 unknown account type, 1 unclassified) | done, no files, 0 new |
| `refreshed` | funds 0, securities 0, filings 4 | all 0 |
| `refresh_failures` | failed 0, hosts [], line null | same |
| Warning line | none | none |

**Totals (from the database after the run):** $10,982,628.03; Unclassified 0.93%; look-through 32.28% (32.3%). Same as the offline runs. Other methods: reference 31.01%, heuristic 21.01%, manual 5.81%, fund_level 5.09%, proxy 3.87%.

**UNKNOWN securities:** 92 before, 92 after (14,267 securities in all). Securities refreshed this run: 0. No jump.

**SEC "no filing" marks:** 2 rows in `fund_no_filing`, not 6.
- S000007425 (WMPXX) and S000009242 (the money-market fund inside GSIMX): no filing; marked at 22:31:47 and 22:31:02.
- ARCIX, ECSWX, QDSRX, QLERX: each now has a stored filing (the 4 `filings` refreshed). GSIMX itself has a filing.
- The stub had no filing for any of the six; the real SEC has one for four of them.
- Not marked in run 2: both marks date from run 1.

**Save during run 1:** 23 saves, one every 2 s (the first at 2.2 s). My probe sent `"ira"` for every second save and the engine rejected it (400, 1 to 3 ms; the engine accepts `IRA`). Only the 12 saves that returned 200 count, and they were all `taxable`, so after the first, the same value was written again:
- Slowest 0.163 s (the first), median 0.004 s, second slowest 0.011 s.
- During run 1 the saves did not wait for lookups. This does not show how long a save waits when a value actually changes; the earlier finding (a save waits for the lookup in progress) is neither confirmed nor ruled out.
- Run 1 was long enough for about 24 samples.

**Differences from the offline numbers:** none in totals or shares. Differences from the stub: 2 marks not 6; no "1 holding could not be looked up" line (the stub-run line for the GSIMX child did not appear, and `missing` is 0); the run took 49 s.

**429, 5xx, timeouts:** none seen. The run report holds no per-host errors (`hosts` empty, `failed` 0), and the container log has only Streamlit lines. Whether a request was retried inside the HTTP layer is not recorded.

**Page after run 1** (Chromium, one visit, text and top of the screenshot):
- Nothing wrong with the numbers: accounts, totals and "What changed" match the report.
- "1 positions" for Wealthscape …1096 (plural).
- The Processing box says "No files waiting" above four progress bars all marked Done; the two read as contradictory right after a run.
- 10 accounts have an empty Name/Type form and no hint on the page of what the type is for.
- The container log prints Streamlit's "Network URL" and "External URL" lines (a LAN and a public address) although only 127.0.0.1 is published; and warns that `use_container_width` is removed after 2025-12-31 (the date has passed).
- The Filters sidebar shows "Choose options" for all three filters. Not checked whether they were populated.

**Could not measure:**
- Requests per host (SEC, OpenFIGI, the provider) and SEC feed requests: the run report, state and logs carry no counts; no code was added. Only the effect is known: 4 filings stored, 2 marks written.
- Whether run 2 asked SEC at all. It wrote no new mark and stored nothing, which is what is expected if it asked nothing, but a request that returned the same answer would look the same.
- 429/5xx/timeout per host, beyond the absence of a `failed` count.
- The slowest save while a real value changed, and the save wait during a lookup that is rate-limited or retried.
- The part of the page below the fold: only the text was read, not the screenshot.

**Cleanup:** container and compose project removed, temporary folders removed. Count of the SEC contact (loaded through the config loader) in `git status`, the diff, tracked files and the files written for this run: 0 in each.

## Task 3.30 results (live cold run fixes)
Tests: **799 passed** (789 + 10 new: `test_web_no_outside_call.py` 1, `test_never_looked_through.py` 3, `test_request_counts.py` 5, one browser test); ruff clean. Two 3.29 tests' helper and two browser strings changed (see `deviations.md`).

| Exit check | Result |
|---|---|
| (a) Web app started as the container does makes no outside call | Test replaces `net_util.get_external_ip` with a recorder: **failed before** (the function was called), passes after; no "External URL" or "Network URL" line |
| (a) Container, dead proxy, placeholder contact | Healthy in 25 s; log has no "External URL", "Network URL" or `checkip` line (one `URL: http://127.0.0.1:8501`); health and page both 200 on 127.0.0.1 |
| (a) Other outside calls in Streamlit 1.67.0 | `checkip.amazonaws.com` is the only one the app reached. Two callers: the start-up banner and the origin check (last in its list). Others exist but are not reached here: an email submit at the interactive first-run prompt, `streamlit run <url>`, a remote config path. Usage statistics off |
| (b) Four samples, stub SEC offering a filing for every series | Feed requests **1** (S000009242, the money-market fund inside GSIMX), downloads 1; none for ARCIX, ECSWX, QDSRX, QLERX, WMPXX; no filing stored for them. Before the change the same stub: 7 feeds, 7 downloads |
| Exposure rows equal the rows before | **38,307 rows, identical hash** (symbol, description, method, class, region, cap, style, sector, security, value), before and after; total $10,982,628.03, Unclassified 0.93%, look-through 32.3% |
| (c) `requests` equal the stub's own counts in run 1 | sec.gov 2 (= 1 feed + 1 download), OpenFIGI and provider equal their stubs' counts; failures 0 |
| (c) Run 2, empty inbox | All three hosts zero |
| (c) A 503, a 429, a timeout, another error | Each in its own column (unit test on a transport; a run of 503s counted under `5xx`); the provider's rate-limit and timeout in their columns |
| (d) Browser test | Reads "1 position,", never "1 positions"; "Last run" above the bars; the account-type line is on the page |

**Could not verify.**
- No live call: the real provider's error names for a throttle or a timeout are guessed from the library's type names (`YFRateLimitError`, "timeout"); a provider 5xx cannot be told apart and counts as `other`.
- The stale-filing loop's skip is the same list as the no-filing loop's, but no test ages a stored filing of a kept-whole fund: the bundle holds none for the five.
- A fund held in two accounts with one position kept whole and one not is skipped only if both are; shown by reading, not by a test.
- The CLI's "1 positions" and "snapshot(s)" wording is unchanged (not the page).
- The container check ran once; the page was fetched with curl, not a browser.

## Live rerun after 3.30 (2026-12-03)
Same setup as the first live run (container `-p pxrrerun`, shipped bundle, real network, no proxy, temporary folders, `overrides.401k.example.yaml` as `overrides.yaml`, the four `SAMPLES`). Product code and tests unchanged. Nothing broke.

| | Run 1 (four samples) | Run 2 (empty inbox) |
|---|---|---|
| Wall time, Start Processing to done | **2.6 s** (report: 3 s) | 1.0 s (report: same second) |
| `requests`, sec.gov | sent 1, failed 0 | sent 0, failed 0 |
| `requests`, api.openfigi.com | sent 0, failed 0 | sent 0, failed 0 |
| `requests`, data_provider | sent 0, failed 0 | sent 0, failed 0 |
| `refreshed` | funds 0, securities 0, filings 0 | all 0 |
| `refresh_failures` | failed 0, funds 0, funds_all 0, stocks 0, missing 0, hosts [], oldest_used null, line null | same |
| Warning line | none | none |

In every failed column (total, 429, 5xx, timeout, other) the value is 0 in both runs. Run 1: 156 new securities, 11 open review items.

**Database (read after the container stopped)**
- `fund_no_filing`: 1 row, S000009242 (the money-market fund inside GSIMX), marked during run 1. Expected.
- Filings stored for ARCIX, ECSWX, QDSRX, QLERX, WMPXX: **0 each**. Expected. Filings fetched on the run's date: 0.
- Total **$10,982,628.03**; Unclassified **0.93%**; look-through **32.28%**. As expected. Other methods: reference 31.01%, heuristic 21.01%, manual 5.81%, fund_level 5.09%, proxy 3.87%.
- Securities with security_type UNKNOWN: **92** (of 14,267). As in the bundle.

**Container log:** no "External URL", "Network URL" or `checkip` line; one `URL: http://127.0.0.1:8501` line. As expected.

**Differences from the first live run (2026-12-02)**
- Wall time 49.2 s to 2.6 s. The first run stored 4 filings and made a fund-by-fund refresh; this one asked SEC once (the money-market fund inside GSIMX, one request, no failure) and nothing else.
- `fund_no_filing`: 2 rows to 1. The first run's second mark was WMPXX, which is now kept whole and never asked.
- Filings fetched: 4 (ARCIX, ECSWX, QDSRX, QLERX) to 0. These are the downloads 3.30(b) removed.
- No run-report request counts existed then; they exist now and matched the single request seen.
- `refreshed`, `refresh_failures`, totals and shares: identical to the first run (32.28% look-through, 0.93% Unclassified, 92 UNKNOWN).
- Container log: the first run printed Network URL and External URL lines; this one prints neither.

**Differences from the expected values:** none.

**Save timing during run 1:** **1 sample only**; run 1 ended 2.6 s after it started, so the plan of ten or more was not possible. That save (taxable, 200) waited 0.023 s, so slowest and median are both 0.023 s. The alternation (taxable, then IRA) was never tested, and no save overlapped a rate-limited or retried lookup. The save wait while a sync is busy is therefore not measured by this run. With the bundle fresh, a first run is now short enough that a save is unlikely to wait on a lookup; a portfolio full of unmet funds (a long run) is the case still unmeasured.

**Could not measure**
- A save's wait while a long run is in progress (the run was too short).
- Whether a first run on a portfolio of funds outside the bundle behaves as the guide says; the four samples are all inside it.
- Per-host errors beyond zero: nothing failed, so the 429, 5xx and timeout columns were never exercised on the real network.
- The page was not opened this time.
- The data provider's 0 requests mean every stock and fund was found in the bundle with a date within 90 days; the bundle's fetch dates (about 2026-11-30) will pass 90 days after about 2027-02-28, after which a first run will ask again.

**Cleanup:** container and compose project removed, temporary folders removed. The SEC contact (loaded through the config loader) appears 0 times in `git status`, the diff, tracked files and the files written for this run.

## Task 3.31 results (release docs and two small page fixes)
Tests: **800 passed** (799 + 1 browser test); ruff clean. Four tests changed their expected wording (see `deviations.md`).

| Exit check | Result |
|---|---|
| Guide states no first-run time that is not here | "About 3 seconds" and "one request" for the four samples (320 positions): from "Live rerun after 3.30" (2.6 s, one SEC request). Built-in lookups collected 2026-11-30, reused 90 days: from the same section. After about the end of February 2027: no time stated, "has not been measured" |
| Guide and README against the privacy table | The README copies the table and the paragraph under it from the guide word for word; nothing added or dropped. Neither contradicts it |
| Browser test, no Deploy button | Fails before the change (Deploy and the menu present); `viewer` removed Deploy but left the menu; `minimal` removes both and the test passes |
| `portfolio import` on a one-position file | Prints "1 position" (test in `test_cli.py`) |
| README has no email-shaped string | None found |

**Could not verify.** The look of the page without the menu was checked only by the test's selectors, not by eye. The guide's placeholder `you@example.com` (an existing line) is the only email-shaped text in the guide.

## Task 3.32 results (page fixes)
Tests: **816 passed** (800 + 16); ruff clean. Browser tests ran on the four samples with no overrides file (shipped bundle, the provider answering from the recording).

| Exit check | Result |
|---|---|
| Classify: pick "VANG 500 INDEX TRUST", proxy VOO, confirmed, save | Saved with no error and the holding left Unclassified. **Failed before the change** with "Out of range float values are not JSON compliant: nan" |
| No label on the Classify screen contains "nan" | Checked in the dropdown's options and in `held_frame` |
| Third row of the top table selects that holding in the form | The dropdown shows the third holding |
| Drill into US Equity goes to size next; US Bonds likewise | Yes; unit test for a one-value level that is not "Unknown"; the level total after a skip equals the total before it |
| Contributors under US Equity | Title N and the not-shown amount computed from the frame; shown plus not shown equals the level total |
| Top names: 25 + other single names + not single names = total | Equal to the cent, computed in the test, with and without an account filter |
| Coverage: Total row equals the portfolio total; every method has an explanation | Both checked |
| Contact | Name and email joined into one value through the existing endpoint; no `@` refused on the page |
| (e) a click anywhere on a row | Not possible in Streamlit 1.67.0: the checkbox stays (see `deviations.md`) |
| (f) a click on a tile | The chart is now static; the browser test fails with the old config and passes with it |

**Could not verify.**
- The orientation figures in the task (10,166 contributor rows; 8,004 single names) were not compared: the tests compute their expected values from the data.
- The table's own row count and the dollars figures on the real, un-recorded provider data: the samples ran against the recording.
- Reading order and look of the new Coverage page by a person; only the text and numbers are tested.
- Whether a screen reader reads the static chart (it carries no tooltip).

## Phase 3e summary (task 3.33, pages)
- **Built:** five views through Streamlit 1.67.0's own `st.navigation` (Setup alone with no menu; Processing, Portfolio, App settings, Account settings under one top menu; Portfolio absent until data exists). Processing carries the file list, bars, "What changed", the two buttons, files needing a name, held statements and the review queue. Account settings holds names and types. App settings holds the contact (write-only) and the OpenFIGI key. The asset-class level is never skipped (item 0). No engine change, no new dependency, no live call.
- **Streamlit navigation:** gave all three things asked for (see deviations.md). It cannot show a greyed entry, so Portfolio is absent, not disabled.
- **Tests:** 822 passed (816 before), ruff clean. Browser tests moved to the new layout through `open_portfolio` and a `contact=` option on `stack()`; new `test_ui_pages_browser.py`. The 3.30 and 3.31 tests pass unchanged.
- **Not verified:** the look of the top menu on a narrow window; behaviour with a real (non-placeholder) contact; a run left open across a browser reload on a very slow machine.

## Task 3.34 results (Sectors tab)
- A sixth tab, "Sectors", after Allocation: stock dollars and their share, a horizontal bar chart (a picture, `CHART_CONFIG`), a Sector/Value/Share table with a Total row. "No sector" is last whatever its size and absent when zero. Arithmetic is in `frames.py` (`stock_dollars`, `sector_totals`, `sector_table`, `sector_chart`); no engine change.
- On the samples (computed in the tests from the exposures): bars and Total equal the stock dollars to the cent for every account alone and all together. Proxy VOO on VANG 500 INDEX TRUST raised the stock dollars by at most its value and the bars still summed; a one-row US Equity classification with no sector added its full value to "No sector".
- Tests: 829 passed. Not verified: the look of the chart for long sector names on a narrow window; the table's rows were checked through the data, not read off the canvas.

## Task 3.35 results (Purge my data)
- **Built:** `POST /purge {overrides}` (one write transaction behind the engine's write path, refused during a run, no backup first), `portfolio purge [--overrides] [--yes]`, and a "Purge my data" section at the bottom of App settings (tick box off by default; button disabled until `PURGE` is typed, or while a run is going; afterwards the Processing view with one line). `Repo.LOOKUP_TABLES` is the one list kept; every other table is emptied. The engine forgets its last summary and both classifiers.
- **Logs:** none exist. The app writes no log file; only `backups/` and `reports/` hold copies of the data, and both are emptied.
- **Disk:** `secure_delete` was off and nothing vacuumed. The purge now overwrites deleted bytes, checkpoints and truncates the log, runs `VACUUM`, and truncates again. A byte search of `portfolio.db`, `-wal` and `-shm` finds a masked account label and a holding description before and not after. See deviations.md.
- **Tests:** 841 passed (829 before). Lookup tables' row counts and checksums are the same after a purge; the same four files moved back give the same exposure rows with zero requests; a saved classification is applied on the re-run and gone with `overrides: true`; a purge during a run is refused and deletes nothing.
- **Not verified:** a purge on a very large real database (VACUUM time); filesystem snapshots or journaling below SQLite that may keep old blocks; the browser test checks the disabled and enabled states and the result, not the look.

## Phase 3e summary (task 3.37, Import view and Account settings)
- **Built:** "Processing" is "Import" in the menu, heading, address and button ("Start importing"); the bars and "What changed" fold into one closed expander "Last import: details" after a run. An "Import status" panel (held statements, accounts with no type, the Unclassified share, a note that both can wait, "Go to Portfolio") shows whenever there is data and no run, and reads "N holdings in M accounts are imported. Nothing needs your attention." when nothing applies. Account settings shows "Holdings as of" and "Imported" for each account and has "Mark as closed" with a tick. A statement for a closed account is not imported (the engine's one change besides the two reads). Two Classify header tests now read the arrow from the page after every click. Sectors keeps its open sector under sorts.
- **Today's behaviour for (e):** a statement for a closed account was imported as if it were open: a new snapshot that replaced the old one, the file in `processed`, no message. See `deviations.md`.
- **Why the Classify test failed once:** a header click that arrives while the grid is being redrawn is lost (measured: 0.05 s and 0.3 s apart, lost; 1.0 s and 2.5 s, sorted). The old fixed sleep did not cover a slow machine. The failure in the full run was not reproduced.
- **Not verified:** the one full-run failure of the old Classify test (cause found by measuring, not by reproducing it); the look of the panel and expander by a person; closing an account on a very large database; the "Imported" date is UTC.

## Phase 3e summary (task 3.38, saved classifications and named filters)
- **Built:** `GET /classifications`, `DELETE /classifications` (the entry leaves `overrides.yaml` and the current snapshots are rebuilt in the same write), `portfolio classify saved` and `remove`, and on the Classify tab a "Saved classifications" table under the form (click loads an entry; Remove with a tick). Named filters in `filters.yaml` by account key (`GET`/`POST`/`DELETE /saved-filters`) with a sidebar list, "Save current filters as" and Delete; a purge keeps the file. The toolbar test is restored. "Imported" is the user's own date from the browser's timezone, converted on the page. The engine's three run sentences name neither word and no button.
- **(c):** replacing was already right: a second save for a key leaves one entry, the exposures follow, the total does not move. Tests added; no change needed.
- **(h):** the toolbar test had been emptied in 3.37; it is back and fails without `--client.toolbarMode minimal`. One more test was loosened and then rewritten (see `deviations.md`).
- **(i):** timezone names resolve in the built image.
- **Not verified:** the look of the new tables and sidebar by eye; a filter with a very long name; the local date for a browser in a half-hour timezone at midnight; `portfolio sync` busy sentence only through the command's own test.
