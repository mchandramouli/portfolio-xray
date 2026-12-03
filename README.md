# Portfolio X-Ray

See what you really own. Drop your brokerage statements in a folder, press one button, and get your whole portfolio in one view, looking through every fund to the stocks and bonds inside it.

**Early alpha.** It works on the sample statements it was built on; expect rough edges, and check its totals against your statements.

Everything runs on your own computer. Your statements and your numbers never leave it.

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
