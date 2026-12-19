# Portfolio X-Ray: user guide

See what you really own. Drop your brokerage statements in a folder, press one button, and get your whole portfolio in one view, looking through every fund to the stocks and bonds inside it.

Everything runs on your own computer. Your statements and your numbers never leave it.

## What you need
- **Docker** (Docker Desktop on Mac or Windows, or Docker Engine on Linux).
- A folder for your statements.
- About 1 GB of disk for the app, plus room for your data.

## Install and start
1. Get the project folder (the one with `Dockerfile` and `start.sh` in it) and open a terminal there.
2. Start it:
   ```
   ./start.sh
   ```
   The first start builds the app, which takes a few minutes. After that it starts in seconds.
3. Open **http://127.0.0.1:8501** in your browser.

The page is available on your computer only. Nothing on your network can reach it.

To stop it: `docker compose stop`. To start it again: `./start.sh`. To use another port: `PORTFOLIO_PORT=8600 ./start.sh`.

If the app is in the middle of processing when it stops, nothing is lost or half-read: see "If something goes wrong".

## The two folders
Both are ordinary folders on your computer. `./start.sh` creates them next to the project if they do not exist, or you can name them: `./start.sh ~/Documents/statements ~/Documents/portfolio-data`.

| What | Default | Holds |
|---|---|---|
| **Statements** | `./statements` | `inbox/` for new files, `processed/` for files already read, `failed/` for files the app could not read |
| **Data** | `./data` | Your database, settings, a key that protects account numbers, run reports, and the app's own copies of the database in `backups/` |

Put new statements in `statements/inbox`. **Do not rename a Wealthscape statement**: its date is read from the file name (`Mon-DD-YYYY`, as in `Portfolio_Positions_Nov-29-2026.csv`), and a renamed file loses it. The app moves each file out of the inbox when it has read it. Files the app writes there belong to you, not to root.

The data folder is private to you (only your user can open it) and holds your financial data: treat it like a statement. Do not edit its files while the app is running; use the page.

## First run
Open the page. With no SEC contact saved it shows one view, **Setup**: the contact form and nothing else, with no menu. Saving the contact takes you to **Import**. From then on a menu at the top of every view reaches **Import**, **Portfolio**, **App settings** and **Account settings**. Portfolio appears once there is imported data.

### The SEC contact
To look inside a fund, the app reads the fund's public holdings filings from the US Securities and Exchange Commission (sec.gov). The SEC asks everyone who downloads from it to say who they are, so each request carries a contact.

- Enter your name and an email address in the two fields. The page joins them into the one contact the SEC sees.
- It is sent **only to sec.gov**. No other site ever sees it.
- It is saved in the settings file in your data folder, readable only by you. Once saved, the page never shows it again; to change it, open **App settings** and enter a new one.
- Until you set it, funds are sorted from their category only, with no look-through. Everything else works.

### Dropping statements and Start importing
1. Put your statement files in `statements/inbox`. How to download one from each brokerage is under "Supported brokerages" at the end of this guide.
2. On the **Import** view, the page lists the files waiting: name, size, and which brokerage it recognised. Press **Refresh list** if you just added one.
3. Press **Start importing**.

Each file gets its own progress bar. Below them, a box says what the app is doing right now ("Looking up ticker XYZ...", "Looking up 1,240 identifiers..."), with an estimate for long steps. The button is greyed out while it runs, and pressing it twice starts nothing extra. You can close the page and come back; the run continues in the background.

Leaving Import for another view does not stop a run; come back and the bars are there.

When it finishes, the bars and **What changed** fold into one closed section, **Last import: details**. Open it to see each account's total and the change since the last statement, new securities found, and anything that needs your attention. A statement for an account you have marked closed is read but not imported; **What changed** says "<account> is closed, so this statement was not imported."

Below it, the **Import status** panel says what is left to do, and is shown whenever there is data and no import is running, also when you open the app later. Each part appears only when it applies:
1. **Held statements.** How many, that a held statement is left out of your totals until you confirm it, and the Confirm and Discard buttons.
2. **"N of M accounts have no type."** With **Set account types**, which opens Account settings.
3. **"X% of your portfolio ($Y) is Unclassified."** With **Classify holdings**, which opens the Classify tab of Portfolio. X is a share of dollars.
4. When 2 or 3 shows: "You can do both later, in Account settings and on the Classify tab."
5. **Go to Portfolio**, always. When nothing in 1 to 3 applies, the panel reads "N holdings in M accounts are imported. Nothing needs your attention." and **Go to Portfolio** is the highlighted button; otherwise the first button shown is.

Nothing is ever imported until you press the button.

### Why the first run is slower
The app comes with lookups for **a fixed set of funds and stocks it has already met**: the funds in the sample portfolios it was built on, and the index funds it uses to judge size and style. That is about 70 funds, including VOO, VTI, VXUS, IVV, VB, VWO, VTEB, SGOV and GBIL, and some six thousand stocks. It is **not** a list of every common fund: BND, AGG, QQQ, SPY and SCHD, for example, are not in it.

- A fund or stock that is in that set is not looked up again.
- **What was measured.** On a real run, a portfolio the built-in lookups cover (four sample statements, 320 positions) took about 3 seconds from Start importing to done, and made one request over the internet. That is the best case.
- Anything else is looked up once, over the internet, then remembered. A portfolio full of funds the app has not met takes longer the first time (a large fund can take several minutes), and the box on the page says which step it is on.
- Later runs only look up what is new.
- **The built-in lookups have a date.** They were collected on 2026-11-30 and, like every lookup, are reused for 90 days. A first run after about the end of February 2027 therefore looks them up again over the internet and takes much longer than the figure above. How much longer has not been measured.
- **How long a lookup is reused.** Every lookup the app keeps (a fund's holdings, the list of funds, a stock's details) is reused for **90 days** from the day it was collected. After that the app asks for it again on the next run. You can change this with `lookup_max_age_days` in `config/config.yaml` in the data folder (a whole number of days, at least 1). The lookups that come with the app have the date they were collected, so they follow the same rule.
- **If asking again fails** (you are offline, a site is down or busy, an answer is bad), the app uses what it has stored, however old, and carries on. Your total and the way holdings are sorted do not change, and fund look-through stays on. A site that fails three times in a row is not asked again in that run. The summary after the run, and the warnings under **Coverage**, then say in one line how many funds (and their holdings) could not be refreshed and the date of the oldest data used, for example "Could not refresh data for 70 funds and their holdings, so the stored data was used. It is tried again next run." If only stock details failed it says "Could not refresh stock details". The app asks again on the next run.
- **A holding that could not be looked up at all** (nothing was stored and the site did not answer) is shown at fund level or as Unclassified, and a second sentence says how many ("3 holdings could not be looked up and are shown at fund level or as Unclassified."). The next run asks for it again and fixes it without you doing anything. A fund the SEC has no holdings filing for (some funds, such as money-market funds, file none) is remembered for the same 90 days and not asked about again until then; a fund that starts filing is picked up up to that many days late.

## Your accounts
Open **Account settings**: one row per account, always in the same order (by name, then last four digits), so a row stays where it is when you rename it or set its type, with its **Name** (the app's own label, such as "Fidelity …1234", which never changes), **Holdings as of** the statement's date and **Imported** the day the app read that statement, in your own date (your browser's timezone; with none, the UTC date followed by "(UTC)").

- **Friendly name:** type a name of your own in the box. It is saved when you press Enter or click out of the box, and only if you changed it. From then on the portfolio filter, Coverage, the import report and messages show your name in place of the label. Clear the box to go back to the label.
- **Type** (taxable, IRA, Roth, 401k, HSA): picking one saves it. Setting a type for each account lets you view accounts together, for example IRA, Roth and 401k for all retirement money, or taxable alone. Until you set it the row shows "Not set" and the account counts as "Unknown type". A type, once set, can be changed but not cleared.
- **Saved:** after a save the row says "Saved" for about three seconds. If a save fails the row says "Not saved: …" and the box shows the stored value again.
- **Close account** asks first, in a window with **OK** and **Cancel**. OK takes the account out of your totals and keeps its history. Use it when an account was moved to another brokerage, so its holdings are not counted twice. A closed account is not reopened, and a statement that arrives later for it is not imported.

There is no Save button. From the command line: `portfolio accounts name <account> "<name>"` sets the friendly name (an empty name clears it), and an account can be found by its label or its friendly name.

On the **Import** view you can also:
- **Name a file with no account number.** Some exports do not say which account they are. They stay in the inbox and appear under "Files that need an account name". Type a name, press Save name, then Start importing.
- **Confirm or discard a held statement.** If a new statement is much smaller than the one before it (a quarter less in value or in number of holdings), the app holds it: it looks like a truncated export. Confirm if the drop is real, or Discard it. Until you decide, the earlier statement stays current.
- **Dismiss** other items you have looked at.

### Classifying a holding
Some holdings cannot be identified automatically: a 401(k) plan fund, a collective trust, a private fund. They show as **Unclassified** at their full value, so your totals always match your statements.

To fix one, open **Portfolio** and its **Classify** tab:
1. Click the holding's row in the Unclassified table. A window opens with the holding's name as its title.
2. Under **Classify by**, choose one of: **Proxy ticker**, a public fund that behaves like it (for a plan's "500 index" fund, `VOO`); **Rows**, where you enter asset class, region and so on, with weights; or **Private Equity**, which counts the whole holding as Private Equity with nothing else to enter (it is saved as one confirmed row, so step 3 does not apply to it).
3. Choose **confirmed** if you are sure, or **estimate** if it is a best guess. Estimates are shown as estimates.
4. Press **Save**. The window says "Saving…" and then shows the result in place of that line ("Classified: <the holding's name>.", that it is still Unclassified and why, or "Not saved: …"). It stays until you press **OK**: Escape and a click outside do not close it. After a success your portfolio is reclassified, the choice is remembered for future statements, and the result is also left once on the tab. After a failure OK brings the form back in the window with what you entered, so you can fix it and press Save again.

**Cancel** closes the window and changes nothing. A click on the same row opens it again.

While the app works it says so: Save and Remove show "Saving…" or "Removing…" and then the result. Only the Classify tab redraws for a click on a row; a save or a remove redraws every tab, so the other tabs show the new dollars at once.

**Saved classifications** are listed under the Unclassified table: the holding, what it is classified as, its status and its value. Click a row to open it in the same window, with its ticker or rows and its status. Change it and press **Save** (saving replaces the entry; it never adds a second one for the same holding), or press **Remove**: the window says "Removing…" and then "Removed the saved classification for …", and stays until you press **OK**. The holding is Unclassified again at the same value, and your totals do not move. An entry for something you no longer hold is listed too and can be removed. The list stays when nothing is Unclassified. From the command line: `portfolio classify saved` and `portfolio classify remove --cusip ...` (or `--symbol`, `--description`).

## Reading the portfolio
Open **Portfolio** from the menu, or press **Go to Portfolio** on Import. Nothing is in the sidebar; no view has one. Above the tabs one line says what is included: **Included:** *All accounts* · *N of M accounts* · *$total*, with **Change** at its right end (drawn as a link, like every **Change** and **Set** in the app). The first part reads "All accounts" with no selection, a saved filter's name when your selection is exactly what that filter selects, or else the counts of what is selected ("2 accounts, 1 institution"). The Classify tab is not filtered. The tabs below are:

**Change** opens "Accounts included":
- **Account**, **Account type**, **Institution**: each takes several values. **Apply** makes the selection the view's and closes the window; **Clear all** empties the boxes (and the saved-filter list) inside the window. Closing the window any other way changes nothing.
- **Saved filter** (shown when you have saved one): choose a name to fill the boxes with what it selects now, then **Apply**.
- **Save this selection as**: type a name and press **Save** to keep the selection under it and apply it; a name that exists is replaced. Save is off while the name is empty or nothing is selected.
- With a saved filter chosen, tick **Yes, delete …** and press **Delete saved filter**; the selection stays and the line shows its counts.
- Filters are saved by account key in `config/filters.yaml` (no account name, number or amount); an account you have closed is left out when a filter is applied, and a saved filter is removed when its last account (or the last account of its type or institution) is closed. A purge keeps the file, but with nothing imported no filter is listed.
- A selection that leaves nothing shows the line with 0 accounts and $0.00, **Change**, and "Nothing matches these filters."

- **Allocation**: asset class, then size, style, sector, the holding, and the fund it came from. The first table is always the asset classes, even when only one is left after a filter. The path above the table reads like `All > US Equity > Large`; click an earlier part to go back. **Click a column header** to sort the table (again to reverse it; an arrow shows which column and which way). **Click a row** in the table to go deeper (a click on any cell of the row works, and so does it after you sort the table). One company is one row at the Holding level, even when the funds spell its name differently: rows are joined by the company's security identifier, and the name shown is the spelling with the most dollars. Holdings with no identifier (such as "Other (31 names)") keep their name. A level where every row has the same value (for example a single "US" region under US Equity) is skipped, so the path is shorter than the full list. The chart is a picture of the current level: clicking it does nothing.
- **Contributors** (under the table): one row per company at this level, with **Held through** (the fund it came through, or "N holdings" when more than one), **Method** (the ways it was classified, for example "lookthrough, reference"), its value and share. When there are more than 25 the title says "Top 25 of N contributors" and one line gives the amount in the rows not shown, so what is shown plus what is not shown is the level's value.
- **Sectors**: under the title, a line says what counts as a stock. Then your stock dollars (US and international, funds looked through included) and their share of the portfolio. The bars are on the left and a table of Sector and Share is on the right (the stock dollars above are the total). Stock dollars with no sector are the last row, **No sector**. **Click a sector's row** to list its holdings below, full width, and the page scrolls smoothly to them ("Loading holdings…" shows while they are drawn; only the Sectors tab redraws for the click): one row per company with its value and its share of that sector, the top 25 when there are more (the title says "Top 25 of N holdings in Technology" and a line gives the amount not shown). Bonds, cash, alternatives and Unclassified holdings are not included; a holding you classify as a stock is included from then on.
- **Top names**: your biggest single stocks across everything you own, funds included. Below the table, the top 25, the other single names, and everything that is not a single name (funds that could not be looked through, bond groups, cash, long-tail names) add up to your portfolio total.
- **Overlap**: how much two of your funds hold the same stocks.
- **Coverage**: one table of how each dollar of your portfolio was classified, with a Total equal to your portfolio, and under it a legend with one line for each method shown. After you classify a holding on the Classify tab, come back here to see the Unclassified share fall.
- **Classify**: click a row of the Unclassified table to open a window for that holding, then give it a proxy ticker, your own rows, or choose Private Equity. A holding with no symbol is matched by its CUSIP, or by its description when it has neither. A click on a saved row opens that entry, with Remove.

## The Projection view
Open **Projection** from the menu (it appears after Portfolio, once there is imported data). It asks: with this portfolio and these withdrawals, how likely is the money to last? It draws 10,000 simulated futures, each year picked at random from the actual years 1928 to 2025 (stocks, bonds, cash and inflation of the same year together).

- **The plan is a list of sentences**, each with a **Change** link at its right end (**Set** while the line is not filled in yet). There is nothing in the sidebar. Each link opens a window; **Save** puts its values into the plan on the page and closes it. Closing it any other way (Escape, the X) changes nothing, and it opens next time with the plan's values. Saving runs nothing.
  - **Starting balance:** all open accounts, as of your latest statements, or the accounts of a saved filter ("Saved filter *Name*: 2 of 11 open accounts"). **Change** (shown once you have saved a filter on Portfolio) opens a window with the list "Accounts included": "All open accounts" and your saved filters, with the balance and the accounts counted under the choice. If the filter you chose has been deleted, the line says so, **Run plan** is off, and choosing "All open accounts" or another filter brings it back. A saved filter is removed when its last account is closed.
  - **Your mix (Stocks 67% · Bonds 17% · Cash 16%) compounds at 8.49% a year, 5.29% after inflation of 3.04%.** What your mix, rebalanced every year, compounds at, with "Historical returns: Stocks 10.02%, Bonds 4.53%, Cash 3.37%." on the line below. With a return moved, the first figure gains "(+0.60 vs history)" and the second sentence reads "Your assumed returns:" with the values in use. **Change** opens the assumptions window.
  - **You and your spouse:** your age, your retirement year, the age to plan to (95), your Social Security a year in today's dollars and the age it starts (62 to 70); tick **Include a spouse** for a second set. A retirement year not after this year reads "Already retired."; an amount of 0 reads "with no Social Security". Save waits for an age and a retirement year.
  - **Savings:** what you add each year until the first retirement, in today's dollars, rising with inflation.
  - **Withdrawal:** dollars a year before tax in today's dollars, or a percent of the balance in the year you retire; either then rises with inflation. Switching the choice and back keeps what you typed. Save waits for an amount.
  - **Stress test:** "none", or one stretch of real years placed at an age, for example "the Great Depression (1929–1932) starting at age 60 (2028)". **Change** or **Set** opens a window: None or one of the Great Depression (1929–1932), the 1970s inflation (1973–1981), the dot-com bust (2000–2002), the 2008 financial crisis, 2022; with its stocks and inflation year by year, and the age it starts at (your age in your retirement year to begin with; from your age now to your plan-to age). Those years are used as they happened; your assumptions do not change them. Every other year is still drawn at random, so this is one bad stretch in your plan, not a forecast. Years past the end of your plan are left off. It is not needed to run. With it the headline adds "with the Great Depression starting at age 60. Without it: 87%." and the chart shades those years.
  - **The first time** the people and withdrawal lines read "Set your retirement, and optionally your spouse's." and "Set your withdrawal needs."; **Run plan** is off, with "Set the lines marked above to run the plan." beside it.
- **The assumptions window** shows, at the top, "Your mix: compounded yearly return" in large type, with the difference from history ("+0.60 vs history", green above, red below) and the shares and the return after inflation. It follows the four boxes before you save and flashes yellow when the figure changes. The four boxes are the compounded yearly return of stocks, bonds and cash and the compounded yearly rise in prices: the rate your money actually grew by, the one you know from your own statements. Each starts at the history's own figure (10.02, 4.53, 3.37, 3.04), with "History 1928 to 2025: 10.02% compounded (11.85% simple average)" under it. The four boxes sit two to a row, so the whole window fits a laptop screen. Type a value (two decimals, from -5 to 20) or press plus and minus, which step a tenth; an empty box, or a value outside -5 to 20, goes back to the value in use. Set one to 8 and that series, over the 98 years, compounds to 8: every year moves by the same amount. **Higher inflation leaves returns as they were, so it is a pure loss.** **Reset to history** puts the four boxes back (not saved until Save).
- **Saved plans:** the heading reads "Retirement plan: Default", or the name of the saved plan the page's plan came from, with "(changed)" when you have changed it. Under Run plan, **Save this plan as** names the plan; for a changed saved plan, **Save** writes the changes into it and **Save as** keeps a copy under another name. A run never changes a saved plan, and a save runs nothing. **Change** on the heading (once there is a saved plan) opens **Saved plans**: **Open** makes it the plan on the page and runs it at once (tick "Open anyway" when the plan on the page is changed or not saved); **Yes, delete** and **Delete plan** remove one. Deleting the plan on the page leaves the lines as they are, under "Default". A name cannot be "Default"; there are at most 50.
- **Run plan:** nothing runs until you press it, not when the page opens and not when you save a window. If the plan on the page differs from the one last run, the old result stays with "Inputs changed. Press Run plan to update." A run the engine refuses shows "Not run:" and the reason, and keeps the last result. With a saved plan and no run yet: "Press Run plan to see the result."
- **The result:** "96% of 10,000 simulated futures last to age 95". The chart shows the 10th to 90th percentile band and the median, by your age, with red-orange dotted lines at retirement and where Social Security starts (markers in the same year share one line and one label). Pointing at the chart shows one bubble for the nearest year: the age and year (with a spouse, both ages), then the 90th percentile, median and 10th percentile balances in the dollar kind shown. The table has one row for every year, in a box of its own height that scrolls. **Age** is yours, or with a spouse both ("58 / 55"). **Withdrawn from portfolio** is the planned withdrawal for that year after Social Security, a dash before you retire: in dollars mode and today's dollars it is your own figure, stepping down as each Social Security starts; in percent mode it is fixed from the balance in the retirement year; in nominal dollars it is inflated. It is the amount the plan calls for, the middle of the 10,000 futures where they differ (in nominal dollars and in percent mode), and a future that has run out of money counts with its planned amount. Then the 10th percentile, median and 90th percentile balances. **Today's dollars** and **Nominal dollars** switch both with no new run.
- **What this projection assumes** (a fold under the result): the mix in use, how much sits in Alternatives, Other and Unclassified (they follow the mix of the rest), what is left out, and the sources.

The plan, sliders and stress test included, is saved after every run in `config/projection.yaml` (with your saved plans) (birth years, not ages; no account names or numbers), so the lines are filled the next time. Assumption values are compounded returns. A purge keeps the file. If the file holds one entry the app cannot read, the view says so and your next run replaces it; if it holds more than one, or cannot be read at all, the view shows the sentence and no lines.

## The optional OpenFIGI key
Set it in **App settings**.

OpenFIGI is a free service that turns securities identifiers into a common form. The app works without a key. A key only matters when you hold funds or stocks outside the built-in set: looking those up is then much faster.

- **How to get one:** register free at openfigi.com and copy your API key.
- **Where to put it:** open **App settings**, paste it under **OpenFIGI key (optional)** and press Save key. The page says where it went: in your data folder, or in your computer's keychain. It is readable only by you. You can remove it there too. Alternatively set `OPENFIGI_API_KEY` before `./start.sh`.
- **What it shares:** OpenFIGI sees which securities you look up (tickers and identifiers), never amounts, and with a key it can tie those lookups to your OpenFIGI account.

## Backing up your data
Your database holds everything, and once a processed file is deleted it is the only record. The data folder also holds the key that protects your account numbers: **without it, new files stop matching your existing accounts.** So back up the whole data folder, not just the database.

**A full backup.** Stop the app, copy the folder, start the app again:
```
docker compose stop
cp -Rp data ~/Backups/portfolio-data-2026-12-01
./start.sh
```
Keep the copy somewhere safe. It holds your financial data, so treat it as you would a statement. (If the app is running while you copy, the copy may be unusable.)

**To restore.** Stop the app, put the copy back as the data folder, start it:
```
docker compose stop
mv data data.old
cp -Rp ~/Backups/portfolio-data-2026-12-01 data
chmod 700 data
./start.sh
```
Your portfolio, your settings and your account matching come back as they were. (If you named other folders in `./start.sh`, use those.)

**The app's own copies.** After every finished run the app writes a copy of the database into `data/backups/` and keeps the last three. These are database files only: they do not include the key above, so they are for a damaged database, not for a lost folder. To use one, stop the app, replace `data/portfolio.db` with it (and delete `portfolio.db-wal` and `portfolio.db-shm` if they are there), and start the app.

## If something goes wrong
- **The app or computer stopped in the middle of a run** (a crash, a power cut, `docker kill`). Start it again. The file being read is listed as waiting, nothing half-read is shown, and your portfolio is exactly as it was before the run. Press Start importing to continue; what was already looked up is kept.
- **The page says "The engine is not answering".** The part of the app that holds your data is starting or restarting. The page tries again by itself every few seconds. If it does not come back, run `docker compose logs`.
- **A file is in `failed/`.** The app could not read it: the layout is not one it knows, or the file is damaged. The page lists it with a reason. Brokerages are added one at a time.
- **A statement is held.** See "Your accounts" above.
- **Something is Unclassified.** See "Classifying a holding".
- **You want to start over.** Open **App settings** and use **Purge my data** (or run `portfolio purge`). It deletes your accounts, the statements the app has read, positions, review items, run history, and the app's backups and reports. It keeps the built-in and fetched lookups (so the next run is as fast as before), the SEC contact, the OpenFIGI key and your classifications; tick **Also delete my classifications** to remove those too. Type `PURGE` to enable the button. It cannot be undone, and no backup is taken first because a backup would keep the data. It is refused while a run is going. Your statement files stay in `statements/processed`; move them back to `inbox` to read them again.
- **You want to remove everything.** Stop the app and delete the `data` folder. That also deletes the lookups, the contact, the keys and your account-matching key. Your statements in `statements/processed` are still there to import again.

## What leaves your computer
| What | Where it goes | What it contains |
|---|---|---|
| Fund holdings lookups | sec.gov | Fund tickers, and your SEC contact in the request header |
| Security identifier lookups | api.openfigi.com | Tickers, CUSIPs and ISINs. With a key: the key |
| Stock and fund details | Yahoo Finance (through the `yfinance` library) | Tickers |

That is all. Your statements, account numbers, holdings amounts, account names and totals are never sent anywhere. The SEC contact goes only to sec.gov. The page you open in your browser makes no outside call of its own: it talks only to the app on your computer, and the three lookups above are made by the app behind it. The app has no accounts, no analytics, and no outside service of its own.

Your files: a statement's account number is stored only as a salted fingerprint and its last four digits, never in full. Account and plan names in a file are not stored.

## Supported brokerages
Fidelity, Wealthscape (Fidelity's advisor platform), Wealthfront and Wells Fargo Advisors, plus a generic CSV template (`tests/fixtures/brokers/generic/template.csv` in the project) for anything else. More are added over time, each as a small plugin.

### How to download your holdings
Download the file as described, and put it in `statements/inbox` as it is. Do not open and re-save it in a spreadsheet program, and do not rename it: the app recognises the brokerage from the file's layout, and for some brokerages reads the statement date from the file's name. The menu names below are the brokerages' own and may change.

**Wealthscape** (one file covers all your accounts)
1. In the Wealthscape investor portal, under **Accounts** in the left menu, click **Portfolio**. With several accounts it reads "Portfolio n Accounts".
2. In the right panel, open the **Positions** tab and its **Open/Unrealized** sub-tab. A table lists all your holdings.
3. Click the **X** (Excel) icon next to the printer icon. A CSV file of all holdings downloads.

The statement date is read from the file's name.

**Wealthfront** (one file per account)
1. On the **Overview** page, click the investment account.
2. Click **Manage** at the top right.
3. Scroll down and select **Cost Basis Details**.
4. Select the **Unrealized gain/loss** report and download the CSV.

This report lists what you hold and leaves out the account's cash balance, so the account's total will be short by its cash.

**Wells Fargo Advisors** (one file per account)
1. Log on to the Wells Fargo Advisors portal.
2. Select the **Portfolio** tab, then **Account Download**.
3. Choose **Excel**. Under **Account(s)** select the account, under **Download Type** select **Portfolio-Collapsed Detail**, and under **Portfolio View** select **Positions**.
4. Press **Download**.

Repeat for each account.

**Fidelity** (one file covers all your accounts)
1. Select the **Account & Trade** tab, then **All Accounts**.
2. In the right panel, open the **Positions** tab.
3. Select **Overview** in the dropdown.
4. Click the three dots at the right of the panel and select **Download**.

The same report covers workplace plans (401k) and brokerage accounts. Its first two columns are the account number and the account name, and the app reads each account as its own.

**Anything else:** fill in the generic CSV template named above, one row per holding.
