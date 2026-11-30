# Portfolio X-Ray — Design

## Goal
Upload or pull holdings from all brokerage accounts and view the whole portfolio's allocation in an interactive drill-down, looking through funds to the underlying stocks and bonds.

- Drill path: asset class → region → cap → style → sector → underlying security → source holding (fund/ETF/stock)
- Concentration: biggest underlying names across all funds (e.g. total Apple exposure)
- Free data sources only for v1. A paid service may come later.

## Scope (v1)
| In | Out (for now) |
|---|---|
| Fidelity, Wealthscape, Wealthfront, generic CSV | Paid data APIs (EODHD, Morningstar) |
| ETFs, mutual funds, bond funds, stocks, MMF (cash) | Private equity look-through: one "Private Equity" bucket |
| Generic MCP source adapter | Trading or any write action |
| Local only | Hosting, multiple users |

## Architecture
```
HoldingsSource plugins (CSV / MCP / API)
        │  list[Position]
        ▼
Snapshot store (dated, per source)  ──►  Classifier  ──►  Look-through engine
                                           │                  │
                                 yfinance, overrides     SEC N-PORT, OpenFIGI
                                           ▼                  ▼
                              SQLite cache (securities, fund holdings)
                                           │
                                           ▼
                     Exposure fact table → Streamlit + Plotly UI
```

## Ingestion (extensible)

### Interface
```python
class HoldingsSource(Protocol):
    id: str
    kind: Literal["csv", "mcp", "api"]
    def fetch(self) -> list[Position]: ...
```

### Canonical model
```python
@dataclass(frozen=True)
class Position:
    source_id: str          # "fidelity", "mcp:schwab"
    account_id: str         # masked
    account_type: str | None  # taxable / IRA / 401k
    symbol: str | None
    cusip: str | None
    description: str
    quantity: Decimal | None
    market_value: Decimal
    asset_hint: str | None  # "MMF", "PRIVATE_EQUITY", "BOND", ...
    as_of: date
```

### CSV plugins
- One file per broker, registered with `@register_source("<id>")`. Third-party plugins can also register through Python entry points.
- `header_signature` lets the importer detect the broker automatically on upload.
- A broker with a simple layout needs only `column_map`. Override `parse_row()` for quirks such as `SPAXX**` or text footers.
- Every CSV plugin must pass a shared contract test suite: totals match, no rows dropped, MMF detected.

```python
@register_source("wellsfargo")
class WellsFargoCsv(CsvSource):
    header_signature = {"Symbol", "Description", "Quantity", "Market Value"}
    skip_footer_pattern = r"^Total|^Disclosure"
    column_map = {"symbol": "Symbol", "market_value": "Market Value"}
```

### MCP sources (config only)
- Built on the official Python `mcp` client SDK, over stdio or HTTP.
- Read-only: the config may only name holdings/positions tools.
- Credentials are kept in the macOS Keychain via `keyring`, never in config files.
- `portfolio sources test <id>` connects and prints a preview of the mapped positions.

```yaml
sources:
  - id: schwab
    kind: mcp
    transport: stdio
    command: ["npx", "schwab-mcp"]
    tool: get_positions
    mapping:
      symbol: $.symbol
      quantity: $.quantity
      market_value: $.marketValue
      account_id: $.accountNumber
```

### Broker MCP availability (Nov 2026)
| Broker | Official MCP | Route |
|---|---|---|
| Fidelity / Wealthscape | No | CSV, or SnapTrade's read-only MCP |
| Wealthfront | Not confirmed | CSV/manual, or aggregator |
| Wells Fargo, Chase | Not confirmed | CSV, or aggregator |
| Schwab, Robinhood, IBKR, Webull, Public, tastytrade, TradeStation, eToro | Yes | Direct MCP |
| SnapTrade (aggregator) | Yes, read-only | One MCP for all linked brokers |

### Snapshots
- Each import writes a dated snapshot per source.
- The portfolio view uses the latest snapshot from each source, so the same account can't be counted twice.
- Keeping dated snapshots allows allocation history later.

## Classification (free sources)
| Holding | Source | Logic |
|---|---|---|
| ETF / mutual fund | yfinance `category` | Morningstar category → asset class, region, cap/style or bond type (lookup table) |
| Fund sectors | yfinance `sector_weightings` | Split the fund's value by sector weight |
| Allocation / target-date | yfinance `asset_classes` | Split stock / bond / cash, then by category |
| Stock | yfinance `sector`, `country`, `marketCap` | Large > $10B, mid $2–10B, small < $2B. Style by P/B and P/E, blend by default |
| Bond | N-PORT issuer type and country | Treasury / agency / muni / corporate, US or international |
| MMF | Symbol or description match | Cash |
| Private equity | Manual | "Private Equity" bucket |
| Unmatched | `overrides.yaml` | Classified once by the user, kept from then on |

## Look-through
| Step | Source | Output |
|---|---|---|
| 1 | SEC EDGAR N-PORT-P (quarterly, ~60-day lag) | Every fund position with weight, asset type, issuer type, country |
| 2 | Same, applied again | Funds that hold other funds resolved to the underlying securities |
| 3 | OpenFIGI (CUSIP/ISIN → ticker) | One ID per security, matched across funds |
| 4 | yfinance, SEC SIC codes as fallback | Sector, cap and region for each stock |
| 5 | yfinance top 10 + fund category | Fallback where N-PORT doesn't cover the fund |

- **Long tail:** look up the names making up ~95% of portfolio dollars. Group the rest as "Other (N names)", classified by the fund's category.
- **Values:** current position value × the fund's weights from its last filing. The UI shows the filing date.
- **Not in N-PORT:** CITs, non-US funds, private equity. These fall back to fund-level classification or manual entry.
- **Caching:** SQLite. Security details refresh monthly, fund holdings quarterly. Requests are rate-limited.

## Exposure model
A single fact table. Every view is a group-by or a filter on it.

| Column | Example |
|---|---|
| snapshot_id, source_id, account_id | |
| source_holding | VOO |
| underlying_id / name | AAPL / Apple Inc |
| asset_class | US Equity, Intl Equity, US Bonds, Intl Bonds, Cash, Private Equity |
| region, cap, style, sector | US, Large, Growth, Tech |
| bond_type | Treasury, Muni, Corporate, Agency |
| value_usd | 48000.00 |
| data_as_of | 2026-09-30 |

## UI (Streamlit + Plotly)
- Sunburst or treemap drill-down along the path in Goal
- Contributors table for the selected node: underlying security and the source holdings it comes from
- Top-N underlying names across all funds
- Overlap matrix between funds
- Filters: account, account type, source

## Stack
Python, pandas, SQLite, yfinance, `mcp`, `keyring`, Streamlit, Plotly, pytest

## Testing
- Parser contract tests using fixture CSVs with fake values
- Classifier tests: category → bucket mapping, cap thresholds
- Look-through tests on sample N-PORT XML, including a fund that holds other funds
- MCP adapter tests against a mock MCP server
- Exposure totals reconcile with source totals to the cent

## Phases
1. **MVP:** CSV plugins, registry, snapshots, fund-level classification, sunburst
2. **Look-through:** N-PORT, OpenFIGI, underlying roll-up, top names, overlap
3. **Sources:** generic MCP adapter; try SnapTrade
4. **Polish:** overrides UI, refresh, export, history

## Open items
- Sample CSV headers plus 2–3 fake rows for Fidelity, Wealthscape and Wealthfront
- Wealthfront: direct indexing or ETFs only?
