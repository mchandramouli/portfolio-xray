# Portfolio X-Ray

See what you really own. Drop your brokerage statements in a folder, press one button, and get your whole portfolio in one view, looking through every fund to the stocks and bonds inside it.

**Early alpha.** It works on the sample statements it was built on; expect rough edges, and check its totals against your statements.

Everything runs on your own computer. Your statements and your numbers never leave it.

## What it does
Screenshots are from the made-up sample statements the app is tested on, not a real portfolio.

**Your whole portfolio in one drill-down.** Every account added up, by asset class, then region, size, style, sector and holding. Filter by account, account type or brokerage.

![Allocation](docs/screenshots/allocation.png)

**Choose which accounts count.** Pick accounts, account types or brokerages, and save a selection under a name, such as your retirement accounts.

![Accounts included](docs/screenshots/filter.png)

**Looks through funds.** Each fund is opened up from its public filing, so the stocks inside it count as stocks. Sectors cover what you hold directly and through funds.

![Sectors](docs/screenshots/sectors.png)

**Your biggest names across everything.** One line per company, with every fund and account it is held through.

![Top names](docs/screenshots/top-names.png)

**Fund overlap.** How much any two of your funds hold the same stocks.

![Overlap](docs/screenshots/overlap.png)

**Says how sure it is.** Coverage shows how each dollar was classified: looked through, by category, by your own rule, or not at all.

![Coverage](docs/screenshots/coverage.png)

**You fill the gaps.** A holding the app cannot identify, such as a 401(k) plan fund, stays at full value as Unclassified until you give it a public fund that behaves like it, or your own split.

![Classify](docs/screenshots/classify.png)

**Accounts your way.** Give each account a friendly name and a type, and close one that moved.

![Account settings](docs/screenshots/account-settings.png)

**Tells you what is left to do** after each import.

![Import status](docs/screenshots/import-status.png)

**Will it last?** A retirement plan in plain sentences, run through 10,000 simulated futures drawn from whole historical years, starting from your real balances or a saved selection of accounts. Save plans under a name to compare them, and place a real stretch of history, such as the 1970s inflation, at an age you choose to see what it does.

![Retirement projection](docs/screenshots/projection.png)

## Brokerages
Fidelity, Wealthscape (Fidelity's advisor platform), Wealthfront and Wells Fargo Advisors, plus a generic CSV template (`tests/fixtures/brokers/generic/template.csv` in the project) for anything else. More are added over time, each as a small plugin.

## What leaves your computer
| What | Where it goes | What it contains |
|---|---|---|
| Fund holdings lookups | sec.gov | Fund tickers, and your SEC contact in the request header |
| Security identifier lookups | api.openfigi.com | Tickers, CUSIPs and ISINs. With a key: the key |
| Stock and fund details | Yahoo Finance (through the `yfinance` library) | Tickers |

That is all. Your statements, account numbers, holdings amounts, account names and totals are never sent anywhere. The SEC contact goes only to sec.gov. The page you open in your browser makes no outside call of its own: it talks only to the app on your computer, and the three lookups above are made by the app behind it. The app has no accounts, no analytics, and no outside service of its own.

## Run it
You need Docker. In the project folder:

```
./start.sh
```

Then open http://127.0.0.1:8501. The first start builds the app and takes a few minutes.

Full instructions: [docs/user-guide.md](docs/user-guide.md).

## More
- [Known limits](docs/known-limits.md): what is wrong, missing or not yet checked.
- [Planned](docs/planned.md): what comes next.
- [Design](docs/design.md): how it works.

