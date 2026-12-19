# Portfolio X-Ray: known limits

What is known to be wrong, missing or unverified in the app as it is. Planned features are in [planned.md](planned.md).

## What the numbers get wrong
| Limit | Detail | A fix would need |
|---|---|---|
| One company under two sizes or styles | Each exposure row carries the size and style of the data it came from. On the samples 1,785 identifiers have rows with different sizes and 363 with different styles. Taiwan Semiconductor, $13,085.98 in all, sits in four drill branches: $10,946.04 under Unknown size and $2,139.94 under Large. Contributors at the asset-class level and Top names show the one total | One size and style per security, decided in the engine. Not decided |
| One company on more than one row | Rows are joined by security identifier, so two securities of one company stay apart: share classes, or a foreign listing next to the US one. On the samples 208 shown names are each used by more than one identifier (424 rows, 1.9% of the portfolio). Largest: Liberty Global, Taiwan Semiconductor | A company-level identifier, which the engine does not have |
| Fund-level rows are coarse | A fund that cannot be looked through is split by its category and the provider's weightings, assuming one sector mix across its asset-class slices. Treasury-bill funds get bond type "Unknown" at fund level | Look-through, or an override |
| Six 401(k) mappings are estimates | In `config/overrides.401k.example.yaml`, guessed from fund names | Checking against the plan's fund fact sheets |
| Long tail | The last 5% of a fund's equity dollars are one "Other (N names)" row, classified at fund level | By design |

## What the page does not show
- **Warnings** for an old statement, statement dates far apart, cash not included and a failed refresh. The engine computes them (`GET /warnings`); the page stopped showing them on 2026-12-04 at the user's request.
- **Derivatives-heavy funds:** a fund's "Other/Derivatives" share is stored per filing and not shown.
- **Each table header has Streamlit's own column menu** at its right end. It cannot be turned off; hiding it leaves a dead click.
- **Drilling by clicking the chart** is not offered; the chart is a picture.

## What the page gets wrong
- **A plan file written before 2026-12-17** holds assumption values that meant simple averages. They are now read as compounded returns; moving them in the assumptions window and running again replaces them.
- **The assumptions boxes' plus and minus** step a tenth, but Streamlit rounds the stepped value to one decimal: from 4.53 plus gives 4.60 and minus gives 4.40.
- **A scroll made about half a second after OK on Classify lands in the wrong place.** After OK in the Classify modal the whole view is redrawn and is for a moment shorter than the window's scroll position; a wheel scroll that lands in that moment is clamped. Measured 2026-12-09 at 1280x500: a 150 px scroll up 0.6 s after OK ended at 232 where 426 was expected, 2 of 2; at 0.1, 0.3, 1.0 and 1.5 s after OK it was right. Nothing is lost or saved wrongly. Not measured at other window heights. Two fixes (3.41, 3.42 part h) did not close it.
- **Chart markers one year apart sit close, and their labels touch at 1024 wide.** Each label is upright beside its own line, and two lines one year apart are closer together than a label is wide. Not measured at other sizes.

## Retirement plans and saved filters
- **Stress tests:** the stretches are whole calendar years of the shipped table; one stretch per plan; its age is the first person's; years past the plan's end are cut off. A stretch is real history: one case among those the table holds, not a worst case.
- **Saved plans:** a saved plan edited by hand into an invalid one is left out of the list and the page says so; it stays in the file as it was. No rename. A purge keeps saved plans.
- **A saved filter made on an account that is already closed** is accepted, is not listed, and stays in the file until the next time filters are cleaned (an account closed, a type changed, a held statement discarded, the engine started).
- **An import does not clean saved filters.**
- **After a purge** saved filters stay in the file, unlisted, and are listed again when the same accounts are imported again.
- **A saved filter whose boxes together leave no account** (each box still has a value, but no account matches all of them) is refused as a plan's starting balance with "There are no stocks, bonds or cash in your open accounts to project from.", which does not name the filter as the cause.

## Samples and brokers
- Fidelity: only the 401(k) layout has been seen. A brokerage-account export (tickers, `SPAXX**`, several accounts) has not. **To do:** the user will bring one; it is scrubbed outside the repo first, and only the scrubbed file is committed and tested. The report is the same one as for a 401(k), with the account number and name in its first two columns.
- Wells Fargo Advisors: only the cash and ETF sections have been seen.
- The scripts that scrubbed the sample files are not in the repo. A new sample must be scrubbed by hand or the scripts rewritten: fake account numbers and names, altered quantities and values, layout unchanged.

## Dates to watch
- **The bundled lookups date from 2026-11-30 and pass 90 days about 2027-02-28.** A first run after that refetches them. Estimate, not measured: about 6,200 stock details at 0.34 s each, about 35 minutes. Rebuild the bundle before then; it needs a live run.

## Before beta
- **The engine API has no login.** On a Python install any local program can call it, as it can already open the page. Decide whether a token is needed.
- **The data provider's terms:** check that its per-stock data may be redistributed in the bundle.
- **Projection history:** a written yes from the source's author (Aswath Damodaran) to ship his table, `projection/history.csv`. His pages state no terms.
- **Database upgrades** start at beta. Until then a schema change means deleting the database and importing again.

## Not verified
- Linux and Windows. Everything was run on macOS and in Docker Desktop for Mac.
- A browser other than Chromium, including the scroll to a sector's holdings; a window narrower than 1280.
- A run with an OpenFIGI key. No speed figure has been measured with one.
- A real OS keychain on a desktop install.
- Power loss, or the Docker VM dying, during a run.
- Streamlit versions between the floor (1.56) and the locked 1.67.0.
- A person other than the author following the user guide from nothing with real statements.
- **The dark theme** for the Classify modal and the Account settings rows (3.41, 3.42): never looked at.
- **One browser test is unsteady:** `test_picking_a_type_saves_once_shows_saved_and_survives_a_reload` failed once in a full-suite run at its first check and passed 7 of 7 on its own. Cause not found; it reads the row once without waiting.

## Git
- `main` was squashed to a new root and pushed on 2026-12-03. A local branch named `backup` holds the old history, which contains a contact email. **Never push `backup`.**
- The tag `docs-before-cleanup` points at the last commit with the build history in `docs/`.
