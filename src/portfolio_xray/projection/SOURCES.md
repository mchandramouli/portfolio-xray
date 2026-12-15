# Projection sources

`history.csv`, one row per year 1928 to 2025, fractions (0.4381 is 43.81%).

| Column | What it is | Workbook header |
|---|---|---|
| `stocks` | Total return of the S&P 500, dividends included | `S&P 500 (includes dividends)` |
| `bonds` | Total return of the 10-year US Treasury bond | `US T. Bond (10-year)` |
| `bills` | Return of the 3-month US Treasury bill | `3-month T.Bill` |
| `inflation` | Yearly change in US consumer prices (CPI-U, not seasonally adjusted; FRED series CPIAUCNS, from the BLS) | `Inflation Rate` |

Source: Aswath Damodaran, NYU Stern, "Historical Returns on Stocks, Bonds and Bills", `histretSP.xls`, sheet `Returns by year`. The workbook's SHA-256 and the date read are in the comment lines of `history.csv`. Rebuild with `python -m portfolio_xray.projection.build_history <workbook.xls>`.

Citation lines for the page:
- Returns and inflation: Damodaran, A., "Historical Returns on Stocks, Bonds and Bills: 1928-2025", NYU Stern School of Business, https://pages.stern.nyu.edu/~adamodar/
- Inflation: U.S. Bureau of Labor Statistics, CPI-U (not seasonally adjusted), via Federal Reserve Bank of St. Louis, FRED series CPIAUCNS.

Inflation timing: the series is FRED's "Percent Change from Year Ago, Annual", which the reviewer reads as a year's average prices against the year before, not December to December. The returns are calendar-year. A year's inflation and its returns therefore cover slightly different twelve months.

Not checked: the values against a second source; the author's permission (see known-limits.md).
