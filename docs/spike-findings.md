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
