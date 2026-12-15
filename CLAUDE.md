# Portfolio X-Ray

Local Python app that imports brokerage holdings and shows portfolio allocation with look-through to underlying securities.

## Read first
- `docs/design.md`: what the system does today. Source of truth.
- `docs/build-spec.md`: repo layout, schema, engine API, config, CLI.
- `docs/known-limits.md`: what is known to be wrong, missing or unverified.
- `docs/planned.md`: features not built yet. Do not build from it until a task in `docs/tasks.md` says so.
- `docs/user-guide.md`: how a person uses the app. A change the user can see updates it.
- `docs/tasks.md` does not exist between phases. It is written when the next phase starts; then work the next unticked task.

The build history (old task lists, review notes, deviations, spike findings, design v1 and v2) was removed on 2026-12-07. It is in git at the tag `docs-before-cleanup`. Do not restore it.

## Where this is going
- Anyone can download the app and run it locally as a container, pointed at the folder where they drop new statements. Nothing may depend on one user's machine, paths, accounts or OS keychain.
- Brokerages are added over time. A new one is a plugin file, a scrubbed sample and the shared contract tests, with no change to the core.
- It later becomes an interactive agent. Keep the pipeline deterministic and keep every user decision (overrides, account names and types) in files or tables an agent can read and propose changes to.

## Workflow
- One task per session. Do not start the next task until the current one's exit check passes.
- Stop at every "Review point" in `docs/tasks.md`.
- If the design is wrong, unclear or impractical, say so and stop. Do not silently do something else. A choice the task left open is listed in your report.
- A task that changes what the app does updates `docs/design.md` and `docs/build-spec.md` in the same change, so they stay true.
- Tick the task in `docs/tasks.md` when done.
- Do not commit unless asked. When asked, one commit per task.

## Rules that always hold
- Every code change comes with tests.
- Tests never use the live network. External calls go through recorded fixtures.
- Money is integer cents in the database and `Decimal` in Python. Never `float`. One exception: the simulated paths of the retirement projection, inside `projection/` only; what leaves it through the API is integer cents.
- For every position, exposure rows sum to its market value to the cent.
- A snapshot is a full statement of an account, never a delta.
- No holding is ever dropped. Unknown securities go to "Unclassified" at full value.
- Only `http.py`, `providers/`, `sec/` and `figi.py` reach the network. The web app makes no outside call.
- All SQL lives in `db/repo.py` and `engine/queries.py`.
- One engine process owns the database. The web app has no database access and calls the engine's API. Nothing starts a second process that opens the database, and nothing relies on file locks.
- No database upgrades before beta. Change the schema by editing `0001_init.sql` in place; an existing database is deleted and re-imported. Do not write upgrade migrations or backwards-compatibility code.
- Store the whole original row for each position, with the account number masked and the account name left out.
- One company is one row: the page groups by security identifier, never by name.

## Data safety
- `data/` is git-ignored and holds real financial data. Never commit it, print its contents in full, or copy it into tests.
- Fixtures use fake account numbers and values only.
- Never store or log a clear account number; use the salted hash and last-four label.
- Outbound requests carry only tickers, CUSIPs and ISINs.

## Personal details
In Phase 0 the user's contact email was hard-coded in spike code, committed, and sent to a service it was not meant for. Do not repeat this.
- Never write an email address, name, account number or other personal detail into code, tests, fixtures, docs, logs or commit messages.
- A detail the user gives you for one purpose is for that purpose only. The SEC contact goes to SEC hosts and nowhere else.
- Read the SEC contact from `sec_user_agent` in `data/config/config.yaml` (git-ignored) or the `SEC_USER_AGENT` environment variable. If it is unset, stop and ask.
- Before every commit, check the staged diff for email addresses and account numbers.
- Never push. The user pushes. `main` was squashed to a clean root on 2026-12-03; a local branch `backup` holds the old history with the email in it and must never be pushed.
- Do not rewrite git history yourself.

## Testing the page
Found the hard way; each cost a task.
- Browser tests run the real engine and web app as two processes (`tests/browser_helpers.stack`) on the four sample statements. Expected values are computed in the test from the data, not typed in.
- Call `no_error_block(page)` after every step that redraws.
- The page sorts its own tables: with a click on a row enabled, Streamlit's own sort is off.
- A table header's right end is Streamlit's column menu. Click a header in its left part.
- A click that lands while a grid is being redrawn is lost. Move the pointer onto the grid and wait before a row click.
- A grid keeps its selected cell across reruns. To act on a click once, redraw the grid on a new key.
- A widget's session key cannot be written after the widget is drawn in the same run.
- A script that must run again needs a changed body.

## Commands
```
uv sync                 # install
uv run pytest           # tests
uv run ruff check .     # lint
uv run ruff format .    # format
uv run portfolio ui     # start the app
```
