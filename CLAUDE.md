# Portfolio X-Ray

Local Python app that imports brokerage holdings and shows portfolio allocation with look-through to underlying securities.

## Read first
- `docs/design-v2.md` — what the system does. Source of truth.
- `docs/build-spec.md` — repo layout, schema, conventions, CLI.
- `docs/tasks.md` — the task list. Work the next unticked task.
- `docs/design.md` is v1, kept for reference only. Do not build from it.

## Where this is going
- Anyone can download the app and run it locally as a container, pointed at the folder where they drop new statements. Nothing may depend on one user's machine, paths, accounts or OS keychain.
- Brokerages are added over time. A new one is a plugin file, a scrubbed sample and the shared contract tests, with no change to the core.
- It later becomes an interactive agent. Keep the pipeline deterministic and keep every user decision (overrides, account names and types) in files or tables an agent can read and propose changes to.

## Workflow
- One task per session. Do not start the next task until the current one's exit check passes.
- Stop at every "Review point" in `docs/tasks.md`.
- If the design is wrong, unclear or impractical, say so and log it in `docs/deviations.md`. Do not silently do something else.
- Tick the task in `docs/tasks.md` when done.
- Do not commit unless asked. When asked, one commit per task.

## Rules that always hold
- Every code change comes with tests.
- Tests never use the live network. External calls go through recorded fixtures.
- Money is integer cents in the database and `Decimal` in Python. Never `float`.
- For every position, exposure rows sum to its market value to the cent.
- A snapshot is a full statement of an account, never a delta.
- No holding is ever dropped. Unknown securities go to "Unclassified" at full value.
- Only `http.py`, `providers/`, `sec/`, `figi.py` and `sources/mcp.py` reach the network.
- All SQL lives in `db/repo.py` and `engine/queries.py` (`ui/queries.py` until task 3.17 moves it).
- From Phase 3c one engine process owns the database. The web app has no database access and calls the engine's API. Nothing starts a second process that opens the database, and nothing relies on file locks.
- No database upgrades before beta. Change the schema by editing `0001_init.sql` in place; an existing database is deleted and re-imported. Do not write upgrade migrations or backwards-compatibility code.
- Store the whole original row for each position, with the account number masked and the account name left out.
- MCP sources are read-only: call only tools on the source's allowlist.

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
- Never push, add a remote or publish this repo. Commits 0.2 to 0.8 contain the email in `spike/sec_common.py`, and the user will clean the history first.
- Do not rewrite git history yourself.

## Commands
```
uv sync                 # install
uv run pytest           # tests
uv run ruff check .     # lint
uv run ruff format .    # format
uv run portfolio ui     # start the app
```
