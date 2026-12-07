# Review notes

Handoff between review sessions. The reviewer reads this first, then updates it at the end of each review. The builder does not need it.

## How the project is run
- A builder model (Sonnet) implements tasks from [tasks.md](tasks.md) and stops at each review point.
- A reviewer model (Fable) checks the work against [design-v2.md](design-v2.md) and [build-spec.md](build-spec.md), verifies claims independently, and amends the docs. The reviewer does not write product code unless asked.
- The user approves design changes before they are written.

## Where things stand (updated 2026-12-05, after the 3.36b review)
Start here after a break. Check `git log` and the ticks in [tasks.md](tasks.md) before trusting this.

| Item | State |
|---|---|
| Built and reviewed | Phases 0 to 3d and tasks 3.27 to 3.31 (800 tests). Phase 3e: 3.32, 3.33, 3.35 passed; 3.34 (Sectors tab) passed (reviewed in full 2026-12-05); 3.36 passed except one fault, fixed by 3.36b (`ada606f`, passed with three findings). 865 tests at the end of 3.36b |
| What the app is now | One engine process owns the database and does all the work; the web app and the CLI call its local API; one container runs both; the data is a host folder. The page has five views under a top menu (Setup, Processing, Portfolio, App settings, Account settings); Portfolio has six tabs |
| Published | The user squashed the early commits and pushed `main` to a remote on 2026-12-03. A local branch `backup` still holds the old history with the contact email: never push it |
| Manual tests | Two passes by the user on the sample files (2026-12-03, 2026-12-04). Notes 1 to 19, the decisions on each and two reviewer spikes are in `portfolio-xray-recordings/clean-test-notes.md`, outside the repo on purpose |
| With the builder | Nothing. Tasks 3.39 and 3.39b are built and reviewed (2026-12-06), not committed |
| Next for the reviewer | The third manual test may bring more notes: append them to the notes file and wait for review time. Open with the user: whether the 208 shared shown names (3.39 review, finding 3) go on the open items |
| After that | The user's clean test with real statements (findings as structure and totals only, kept outside the repo), then alpha testers |
| Then | Phase 4, not broken into tasks: targets and drift, account-type view, history, MCP source adapter |

Waiting on the user:
- Nothing blocks. The "sync run N" line is closed (user, 2026-12-06: fine as long as it is not on the page; it is in a terminal-progress class that nothing uses). The column menu stays as it is unless the user says otherwise (not yet answered).

How the manual tests are run (user's way of working):
- The user sends messages prefixed "note:". Each is appended as given to the notes file with the reviewer's questions, and nothing is acted on until the user says it is review time.
- At the review: one decision at a time, a short spike for anything that rests on an untested mechanism, then tasks and a paste-ready builder prompt per task.

Settled, do not reopen without a reason:
- One container for now; revisit the layout when the agent is added.
- One database. A separate lookup-cache database is a possible later change, with the bundle.
- A save from the page can wait for the lookup in progress during a run; accepted for alpha, to be timed in the live run.
- Lookup age 90 days.
- Second manual test (user, 2026-12-04): rows drill on a click, no checkbox, chart static; warnings removed from the page; the menu stays a row of links; no reopen for a closed account, and a later statement for it is ignored with a message; saved classifications stay in `overrides.yaml`; named filters in `filters.yaml`, kept by a purge; no speed figure for the OpenFIGI key.
- Phase 3e (user, 2026-12-03): the drill skips every one-value level; top tables stay at 25 rows and say so; the other Coverage tables are hidden under "Details", not deleted; "Set account types" is offered after a run and no type is guessed; drilling by clicking the chart is left for later.

## Product direction (user, 2026-11-30)
- Anyone can download the app and run it locally as a container pointed at their statements folder.
- Brokerages are added slowly, one plugin at a time.
- It becomes an interactive agent later. Until then, the user classifies unknown holdings by hand in the UI, and those choices are saved.

## State
| Date | Event |
|---|---|
| 2026-11-29 | Design v2, build spec and task list written. Four broker fixtures scrubbed and added |
| 2026-11-29 | Phase 0 (spike) built and reviewed. Findings accepted with corrections and written into the docs |
| 2026-11-30 | Phase 1 built and reviewed. Passed. 12 deviations accepted |
| 2026-11-30 | Phase 1b built and reviewed. Passed. 5 deviations accepted. Unclassified fell from 13.9% to 4.2% with the example 401(k) mappings |
| 2026-11-30 | Phase 2 built and reviewed. Passed. Fund look-through 97.5% of fund dollars; cold start 82 minutes with nothing cached |
| 2026-11-30 | Phase 3 written in two halves, at the user's request, for a checkpoint halfway. Next: review of 3a after task 3.7, then 3b after task 3.14 |
| 2026-12-01 | Phase 3a built and reviewed. Passed with fixes. 606 tests. The fixes are tasks 3.7b to 3.7d, placed at the start of 3b. Next: review of 3b after task 3.14 |
| 2026-12-01 | Phase 3b built and reviewed. Passed. 665 tests. The named-volume deviation is replaced by Phase 3c, an engine service, at the user's decision. Next: review of 3c-1 after task 3.19, then 3c-2 after task 3.24 |
| 2026-12-01 | Phase 3c-1 (engine and API) built and reviewed. Passed with fixes. 713 tests, 2 skipped. The fixes are task 3.19b at the start of 3c-2. Next: review of 3c-2 after task 3.24 |
| 2026-12-02 | Phase 3c-2 (web app on the API, container, guide) built and reviewed. Passed. 739 tests. Phase 3 is complete. Open: the bundle-expiry decision, then a live cold run before alpha testers |
| 2026-12-02 | Bundle expiry decided (user): a failed refresh uses stored data; one age limit of 90 days. Phase 3d (tasks 3.25, 3.26) written. Then the release steps in tasks.md, then Phase 4 |
| 2026-12-02 | Phase 3d built and reviewed. Passed with fixes. 756 tests. The fixes are task 3.27. Next: review of 3.27, then the release steps |

## Decisions so far
- **Treasury-bill and ultrashort funds are US Bonds**, not Cash. A bond fund's reported cash is counted as bonds. Only money market funds and bank sweeps are Cash.
- **Overrides have a status:** confirmed or estimate. Estimates are visible in the UI.
- **401(k) mappings:** `config/overrides.401k.example.yaml` covers the nine plan funds in the Fidelity sample. Three are confirmed, six are estimates from fund names.
- **Container:** no OS keychain is assumed; the salt falls back to an owner-only file in the data folder.
- **No database upgrades before beta** (user, 2026-11-30): the user's own testing and alpha testers delete and re-import. Upgrade migrations start at beta.
- **Phase 1b deviations** are accepted for now; revisit after alpha if users hit problems.
- **SEC contact:** the user put it in `data/config/config.yaml` (git-ignored) themselves. It must never appear in a prompt, code, fixture, log or commit.

## Decisions in the Phase 2 review (2026-11-30)
- **Cold start:** bundle with the app every lookup that is already cached, so a first run fetches only what is new. That covers the size, style and US-membership lists, the identifier map, fund holdings and per-stock sector data from the runs done so far.
- **OpenFIGI key:** optional. The app works without one at the slow rate. A user can add their own free key to speed up a first run. No key ships with the app.
- **Fund look-through coverage:** 97.5% of fund dollars that can be looked through. The user accepts this.
- **Before beta:** check whether the data provider's terms allow redistributing its per-stock data in the bundle.
- **Deviations:** the seven for tasks 2.8 to 2.12 are accepted.
- **Live recording saved (2.13):** copied out of `/tmp` to `../portfolio-xray-recordings/phase2-live-2026-11-30/`, beside the repo and outside git. `raw/` is the full copy (378 MB): 945 OpenFIGI and 142 SEC answers under `raw/e2e/http`, provider answers for 6,214 tickers in `raw/e2e/yf_raw.json`, and the run's database. `e2e-lookups.tar.gz` (15.6 MB) is the lookups compressed; `portfolio-cache.db.gz` (8.4 MB) is the database compressed. It holds no contact email and no request headers. The database also holds the scrubbed sample statements, so a bundle must take the cache tables only.
- **Bundle source:** the cache tables of that database are the natural bundle: `funds`, `fund_filings`, `fund_holdings`, `identifier_map`, `reference_sets`, `securities`, `fund_profiles`. It covers 70 fund series, which is the sample portfolio's funds plus the reference ETFs.
- **Progress in the web app (user requirement):** the web app starts as soon as the container starts and shows a progress bar for each file being processed, with a line saying what is happening, so the user knows it is working. Written into the design as "Progress in the web app". It needs the sync to run in the background and write progress to the database; today progress only prints in the terminal.
- **Start of processing (user, 2026-11-30):** nothing is processed automatically. The page lists the files waiting in the inbox and the user presses "Start Processing".

## Decisions in the Phase 3a review (2026-12-01)
- **Shape for 3b:** `sync_runs`, `sync_files` and `sync_activity` are enough for a bar per file and an activity zone. No table change is needed for the web app.
- **Snapshot being built (user chose the engine fix):** status `building` until complete; never visible. The alternative, hiding the views in the web app during a run, was rejected because the database would still be wrong after a kill and the agent will read it.
- **Held file:** moves to `processed/`; only a needs-a-name file stays in the inbox.
- **Deviations:** all Phase 3a entries accepted, with the two changes above.
- **OpenFIGI limits:** checked by the reviewer on the documentation page: 25 a minute and 10 jobs without a key, 250 and 100 with one.

### What the review found
| # | Finding | Fixed in |
|---|---|---|
| 1 | Mid-run, the current view showed an account with all its positions and 2% of its exposures; after a kill it stayed so until recovery ran | 3.7b |
| 2 | A held file was reported held and left in the inbox, then "done, already imported" and moved on the next run | 3.7c |
| 3 | A value-drop hold writes amounts into `sync_files.detail` and the run log (read in the code, not run) | 3.7c |
| 4 | Clearing an OpenFIGI key left the keychain copy | 3.7d |
| 5 | The stale refresh fired on a new database (placeholder rows have no fetch date) | 3.7d |
| 6 | 195 of 200 activity lines said "Looking up fund" for stocks | 3.7d |
| 7 | Database, reports and `reports/` were 0644 and 0755 | 3.12 |
| 8 | Docs disagreed on commit frequency and a step name | Done in this review; schema comment in 3.7d |

### How the 3a review was done (reusable)
- Probes are plain scripts run with `uv run python`, kept outside the repo. They were in `/tmp/pxr-review/` and will not survive.
- Sync: `cli.make_context(tmp, FixedSalt("s"), RECORDED.get)`, copy fixtures to `ctx.paths.inbox`, `run_sync(ctx, sink=DbSink(ctx.paths.db))`, then SQL.
- Background: `background.start_processing(paths, command=..., env=...)` with `tests/helpers/slow_sync.py` as the child (it pauses after each file's first position and writes `ready-N`). Read with a `mode=ro` connection mid-run, SIGKILL the pid from `sync_runs`, then `background.active_run`.
- Held file: copy the Wealthfront fixture with a later date on line 1 and the first 19 lines only.
- Privacy: load the contact through `load_config`, count occurrences in `git diff`, commit messages and tracked files; print counts only.

## Decisions in the Phase 3b review (2026-12-01)
- **Engine service now, not in Phase 4 (user):** one long-running process owns the database; the web app and the CLI call its local API. The user preferred a clean service to a named volume with workarounds.
- **Data folder:** back to a visible host folder. The named volume is dropped.
- **One container for now (user):** the engine and the web app run as two processes in one container. Revisit the container layout when the agent is added.
- **Parked by the user:** the bundle-expiry fix (finding 1 below). Raise it again at the 3c-2 review.
- **Deviations:** all Phase 3b entries accepted except the named volume.

### What the 3b review found
| # | Finding | Status |
|---|---|---|
| 1 | The bundle stops helping on 2026-12-30. With its fetch dates aged past 30 days and no network, look-through fell from 32.3% of dollars to 0, Unclassified rose from 0.9% to 4.2%, and the run wanted 211 provider calls and 146 SEC requests. A failed refresh does not fall back on stored data | Parked |
| 2 | The guide says lookups for "the most common funds and stocks" are built in; the bundle covers the 70 funds in the samples | 3.23 |
| 3 | After a held statement is discarded, dropping the same file again reports "done, already imported" | 3.18 |
| 4 | The `unnamed_account` item stays open after the file is named and imported | 3.18 |
| 5 | The first-run summary says "8010 new securities" | 3.18 |
| 6 | The page shows the container path `/statements/inbox` | 3.20 |
| 7 | `locks_enforced` raises on a data folder it cannot write to | Removed in 3.22 |

### Why two processes failed, and the spikes (2026-12-01)
- The app was two processes in one container, the web app and the detached sync, both writing one SQLite file.
- **Reproduced:** on Docker Desktop for Mac a bind-mounted host folder (mount type `fakeowner`) gave `flock`, a POSIX lock and SQLite's write lock to two processes at once. A named volume and tmpfs refused the second.
- **Spike 1, one process on that folder, `docker kill` at random moments:** a synthetic writer, 7 kills in each of three journal modes (rollback journal with full sync; WAL with exclusive locking; WAL as the app uses it): integrity ok every time, no acknowledged commit lost, no partial transaction.
- **Spike 2, the real `portfolio sync` as the only process, 10 kills (9 hit a live run):** integrity ok, no foreign-key violations, the current view consistent after each, and a final rerun gave $10,982,628.03 with all four files processed.
- **Spike 3, one process with a writer and a reader connection, WAL, 6 kills:** no inconsistent read in thousands, integrity ok.
- **Not tested:** two writer connections in one process; the Docker virtual machine or Docker Desktop dying; Mac power loss or sleep; other file-sharing modes; Linux.

### How the 3b review was done (reusable)
- Container: start it under another compose project name (`-p`), with an override file giving a placeholder contact and a dead proxy, on another port. Drive the page with the Chromium already in `~/Library/Caches/ms-playwright` (pass `executable_path`). Remove with `down -v`.
- Image scan: `docker create`, `docker export`, stream the tar and count the contact's occurrences; print counts only.
- Bundle: gunzip, list tables, count rows, search the bytes for the contact and for email-shaped strings.
- Aged bundle: seed a database, move every `fetched_at` back 40 days, run the samples with a replay-only HTTP client that counts what it is asked for.
- Lock test: a script that takes a lock and starts a second process to try the same lock, run in the image against a bind mount, a volume and tmpfs.

## Decisions in the Phase 3c-1 review (2026-12-01)
- **Shape for 3c-2:** the API has reads, writes and progress for everything the page does today, as far as the endpoint list shows. Task 3.20 is the proof; fix the design at the 3c-2 review if the page needed something the API lacks.
- **Deviations:** all Phase 3c-1 entries accepted, three tightened in 3.19b.
- **One container (user):** unchanged.

### What the 3c-1 review found
| # | Finding | Fixed in |
|---|---|---|
| 1 | A classification saved through the API is forgotten by the next sync until the engine restarts. The run's classifier keeps the overrides loaded at engine start; only the save path's classifier reloads them. Shown by classifying a 401(k) fund, importing a later statement (Unclassified again), restarting, importing another (correct) | 3.19b |
| 2 | A stop is checked only after each position. On a 30,000-row file, a stop sent once all positions were counted took 15.2 s and left the run `running` with a `building` snapshot. The next start cleared it and the view was never wrong | 3.19b |
| 3 | `POST /backup` during a run waits for the file in progress | 3.19b |
| 4 | `testserver` is accepted as a `Host` in production code | 3.19b |
| 5 | `unnamed_account` items close by institution and source, not by file (builder's own note) | 3.19b |
| 6 | Two deviation rows disagreed on socket address reuse | Done in this review |

### What the 3c-1 review confirmed
- A second engine on the same port exits with code 3 before creating its data folder. The engine is not reachable on the LAN address.
- No client header, a foreign `Host` and a cross-origin preflight all get 403.
- 315 KB of responses from every read endpoint, with a contact and key saved: no contact, no key, none of the eight clear account numbers in the fixtures.
- **Several writers at once (not covered by the spikes):** 150 saves from six threads during a run all succeeded, slowest 548 ms; integrity, foreign keys, reconciliation and the final total exact.
- SIGTERM mid-file: run interrupted in 0.2 s, view unchanged. SIGKILL then restart: the running row and the `building` snapshot cleared.
- Two `portfolio sync` commands at once make one run, with an engine running and with none.
- `portfolio start` plus SIGTERM leaves no process.

### How the 3c-1 review was done (reusable)
- In process: `tests/engine_helpers.py` gives an offline engine (`engine_client(tmp)`), `drop`, `wait_done`, and `Pace(hold_at=N)` with `pace_context` to hold a run in the middle of a file.
- Real processes: `python -m portfolio_xray.cli engine --port N --data-dir D` with `PORTFOLIO_PROVIDER_FIXTURE`, `PORTFOLIO_BUNDLE=/nonexistent` and `PORTFOLIO_NO_KEYCHAIN=1`; talk to it with `httpx` and the `X-Portfolio-Client` header; read the database with a `mode=ro` connection only after the engine has stopped, or accept that it is a second reader.
- A big statement: repeat the Wealthfront fixture's rows with unique symbols (30,000 rows).
- A later statement of the Fidelity sample: change the day in its "Date downloaded" line.

## Decisions in the Phase 3c-2 review (2026-12-02)
- **Deviations:** all Phase 3c-2 entries accepted, including the commit every 250 positions and the backup that does not wait.
- **One database (user confirmed):** settings that are really settings already live in files (`config.yaml`, the secrets file, `overrides.yaml`). What waits behind a sync is data (account rows, held statements, review items, exposure rows), and splitting it into a second database would lose atomic changes and foreign keys. Not done.
- **Save wait accepted for alpha:** see finding 1. Time saves during the first live cold run.
- **Bundle expiry decided (user, 2026-12-02):** any failed refresh uses the stored data, however old. The age limit goes from 30 to 90 days, one setting for all lookups. The user asked why 30: the design said monthly for security details and quarterly for fund holdings, the code used 30 for everything, and nothing was measured to choose it. Funds publish holdings quarterly about 60 days late, so 90 fits.
- **Order from here (user):** Phase 3d by the builder; a live cold run; fix the docs; squash and push; the user's own clean test; then testers; then Phase 4.
- **Possible later:** a separate lookup-cache database, considered when the bundle is redesigned; and fetching before opening a write, if the save wait ever matters.

### What the 3c-2 review found
| # | Severity | Finding | Status |
|---|---|---|---|
| 1 | Low | A save from the page (account type or name, classify, held statement, review item) waits for the sync's next commit, so for the lookup in progress. Measured: lookups at 0.3 s gave saves of 0.1 to 0.3 s; at 1.5 s, 1.3 to 1.5 s; one position held 60 s made a save and a classify wait 60 s. Reads took 7 ms throughout. The SEC and OpenFIGI path and a rate-limit retry were not timed | Accepted for alpha |
| 2 | Low | A backup taken mid-file contains the `building` snapshot. The copy's current view was correct; the next start removes the leftover | Accepted |
| 3 | Low | A classification saved during a run applies from the next run | Accepted |

### What the 3c-2 review confirmed
- All five 3.19b fixes, by the reviewer's own probes.
- Container on a host data folder (mount type `fakeowner`, Docker Desktop for Mac): four samples through the page, $10,982,628.03, look-through 32.3% of dollars as in 3b.
- **Reviewer's kill test:** ten `docker kill`s during runs of 4,000 to 15,000-row statements, a save every 0.5 s. Read from the host right after each kill: 10 of 10 clean (integrity, foreign keys, consistent view). After restart: 10 of 10 clean, leftovers cleared, view unchanged. 36 saves succeeded, none failed, slowest 0.54 s.
- `docker compose stop` mid-run on a 30,000-row file: 2 s, exit code 0, run interrupted, no `building` snapshot.
- Killing the engine or the web app launcher inside the container: the container restarted and came back healthy.
- Only port 8501 published, on 127.0.0.1; the engine is loopback-only inside the container. Data folder 0700 and files 0600 on the host.
- Image (742 MB of filesystem), the 3c-2 diff, commit messages and tracked files: zero occurrences of the SEC contact.

### How the 3c-2 review was done (reusable)
- Start the container with `-p pxrreview`, an override file setting `container_name`, a placeholder contact and a dead proxy with `NO_PROXY` for loopback, and `PORTFOLIO_DATA` and `PORTFOLIO_STATEMENTS` pointing at temporary host folders.
- The image has no `curl` and no `kill` binary. Reach the engine with `docker exec <c> python -c` and a proxy-free opener; kill a process with `sh -c "kill -9 PID"`; find it with a pattern such as `[c]li engine --port` so the search does not match itself.
- Read the database from the host with a `mode=ro` connection only while the container is stopped or just killed.

## Decisions in the Phase 3d review (2026-12-02)
- **Task 3.27 (user said go ahead):** the six fixes below.
- **Warning wording (user, 2026-12-02): funds, as built.** "Could not refresh data for N funds and their holdings ...". The user chose it over the full count of stored lookups because it is what a user understands. The run report keeps every count. Settled.
- **Deviations:** all Phase 3d entries accepted, except "one failed host is asked once per run", replaced by three in a row.

### What the 3d review found
| # | Severity | Finding | Fixed in |
|---|---|---|---|
| 1 | High | One failed lookup takes the host out for the rest of the run, including lookups with nothing stored. Any `ProviderError` counts, and the Yahoo wrapper raises it for any one-ticker error. No bundle, 5th lookup failing once: 5 provider calls instead of 211, Unclassified 70.64% instead of 4.23%, 293 open review items instead of 14; total exact | 3.27a |
| 2 | High | That run reported `failed: 0` and no line, because lookups with nothing stored are not counted | 3.27b, c |
| 3 | Medium | The save path's `Freshness` lives as long as the engine. After one offline save, three later saves with the network back asked the provider nothing and said "provider does not know this symbol"; a run in between did not clear it | 3.27d |
| 4 | Low | An empty, successful feed answer with a statement date drops the stored filing: look-through went to zero and Unclassified to 4.23%. The builder's "network answering" test uses that stub and checks no numbers | 3.27e |
| 5 | Low | Fresh and aged 120 differ on GSIMX. Fresh, the refused request for its money-market child (S000009242) drops the fund to fund level; aged, the host is already out, the child is kept as a fund and GSIMX is looked through. 32.28% against 32.27%, 59 more rows | 3.27f |
| 6 | Low | "Could not refresh 6277 stored lookups" for 320 positions | 3.27g |
| 7 | Low | Read in the code, not run: `_refresh_stale` skips the reclassify when anything failed, so data refreshed in the same run is not applied until a later statement | 3.27c |

### What the 3d review confirmed
- Aged 120 days, no network: $10,982,628.03, Unclassified 0.93%, reconciliation clean, 1.8 s; SEC asked once, the provider once.
- Aged 60 days: every exposure row equal to a fresh run (37,937 rows); nothing stored asked for.
- Aged 120 days, the feed listing each fund's stored filings: 51 held filings stamped, 6,214 stock details refreshed, nothing held left stale; a second run made no request.
- Not stamped on failure: the next run with the network back refreshed 58 funds, 150 securities, 51 filings, and the line cleared.
- The line is in the run summary data and `GET /warnings`, with no amount and no contact.
- Zero occurrences of the SEC contact in the 3d diff, commit messages and tracked files. No "30 days" for a lookup outside historical records.

### How the 3d review was done (reusable)
- Import `tests/test_lookup_age.py` from a probe: `run_samples`, `age`, `Refusing`, `Counting`, `stored_fund_list_answer`.
- Compare runs by every exposure row joined to its position's symbol, not by shares.
- A realistic feed: answer `FEED_URL` per `params["CIK"]` with `<accession-number>` entries read from the bundle's `fund_filings`.
- No bundle: `PORTFOLIO_BUNDLE=/nonexistent`. One failure: a fetch that raises `ProviderError` on its Nth call only.
- Engine: `engine_client(tmp, make_ctx=...)` with a fetch and an HTTP client that fail on a flag; age the tables inside `eng.db.write()`.

## Task 3.27 review (2026-12-02)
Passed. 775 tests, ruff clean. All seven parts confirmed by the reviewer's probes. Deviations accepted, including the extra ask at the end of a run (212 calls, not 211).

### What the 3.27 review found
| # | Severity | Finding | Status |
|---|---|---|---|
| 1 | Medium | A held fund with no stored filing whose SEC lookup failed is not asked for again on the next run, and the line goes away. Shown by deleting VOO's stored filings, running with SEC down (VOO at fund level, "1 holding could not be looked up"), then running with SEC back and nothing new in the inbox: SEC asked 0 times, VOO still at fund level, no line. Part (c) covers the data provider only. Not tested: whether a later statement or a rebuild repairs it | 3.28 |
| 2 | Low | The line said "70 funds" on the aged run; the reviewer counted 51 held funds with a stored filing, and the bundle holds 70. The task said held funds. The reviewer's count joins on the symbol and may miss funds held inside funds | 3.28 |
| 3 | Low | A fresh offline run on the bundle now says "1 holding could not be looked up": it is the money-market fund inside GSIMX, not a holding of the user's | Open |
| 4 | Nit | Comments still say "asked once per run" (`freshness.py` line 9, `sync.py` line 308) | 3.28 |
| 5 | Note, older than 3.27 | An "unknown" answer from the provider replaces stored stock details and is stamped. The reviewer's own stub did this (UNKNOWN securities 92 to 6,003, sector lost on 25,290 rows). Whether the real provider answers empty when throttled is not known; watch for it in the live run | Open |

### What the 3.27 review confirmed
- No bundle, 5th lookup failing once: 212 calls, every row equal to the no-failure run, Unclassified 4.23%, 14 open items.
- Failures at calls 3, 4, 6, 7: host stays in, rows equal. Failures at 3, 4, 5: host out after 5 calls, 209 missing, Unclassified 71.13%, said in the line; the next run with nothing in the inbox made 209 calls and every row equalled the no-failure run.
- Aged 120 days, no network: 37,996 rows equal to fresh, GSIMX looked through in both; provider asked 3 times, SEC once; 2.0 s.
- Aged 120, SEC answering: an empty feed keeps look-through (32.28%); one 503 costs one fund ("1 fund and its holdings") and 51 filings are still stamped; three 503s in a row end the host with look-through kept.
- Save path through the engine: after four offline saves, the next save asked the provider and classified; the offline reason says the data source did not answer.
- No amount and no contact in the warnings or the run state. Zero occurrences of the SEC contact in the 3.27 diff, commit message and tracked files.

## Task 3.28 review (2026-12-02)
Passed. 779 tests, ruff clean. Deviations accepted, including the memo clear before the reclassify.

### What the 3.28 review confirmed
- **Finding 1 of the 3.27 review, rerun:** VOO's stored filings deleted, SEC down (fund level, "1 holding could not be looked up"), then SEC back with nothing in the inbox: the series was asked once, the filing stored, VOO looked through (157 rows), the line gone, total and reconciliation exact. A third run did not ask for it again.
- **The count:** aged 120, no network: the line says 58 funds. The reviewer's own count from the database is 58 (58 held tickers with a stored profile, 51 of them with a stored filing; the 51 in the 3.27 review counted filings only and was the reviewer's undercount). `funds_all` 70, `failed` 6,277.
- **Row for row:** aged 120 equals fresh (37,996 rows). The cold-run cases from 3.27 are unchanged (212 calls; 3,4,6,7 stays in; 3,4,5 out and repaired by the next run).
- No "asked once per run" left for a failed host. Zero occurrences of the SEC contact in the diff, commit message and tracked files.

### What the 3.28 review found
| # | Severity | Finding | Status |
|---|---|---|---|
| 1 | Low | Every run, including one with an empty inbox, now asks SEC once for each held fund that has a series and no filing: 5 requests a run on the samples (ARCIX, ECSWX, QDSRX, QLERX, WMPXX), against the stub. The task accepted one request per such fund; the number for a real portfolio is not known. The user asked for a way to skip the lookup for n days | 3.29 |
| 2 | Low | Carried from 3.27: a fresh offline run says "1 holding could not be looked up" for the money-market fund inside GSIMX | Open |

## Decision after the 3.28 review (user, 2026-12-02)
- **Task 3.29:** a "no filing" answer from SEC is remembered per series for `lookup_max_age_days`. The user accepts that a fund which starts filing is picked up late: "if this is an issue we can come back and change it", or lower the setting for a while to force a refresh. Note: the setting is one number for every lookup, so lowering it also refetches everything else older than it.
- **Live cold run by the builder** (user, to save cost): the reviewer writes the prompt and reviews the written results.

## Live cold run review (2026-12-02)
Run by the builder in the container on the real network; the reviewer read the write-up and the code, and reran nothing live.

### What it showed
- Run 1: 49.2 s for the four samples on the shipped bundle. Run 2, empty inbox: 1.0 s. $10,982,628.03, Unclassified 0.93%, look-through 32.28%: the offline numbers.
- No failure, no warning line, no 429 or 5xx seen. UNKNOWN securities 92 before and after, so the provider did not answer "unknown" for known tickers (3.27 finding 5 did not show).
- The "1 holding could not be looked up" line did not appear: SEC answered for the money-market fund inside GSIMX (3.27 finding 3 is an offline-only effect).
- Zero occurrences of the SEC contact in the commit, its message and tracked files (reviewer's count).

### Findings
| # | Severity | Finding | Status |
|---|---|---|---|
| 1 | High (privacy promise) | The container log prints Streamlit's "External URL". Read in the code, not run: with the web app on 0.0.0.0 and headless, Streamlit's start-up asks `checkip.amazonaws.com` for the machine's public address. That is an outside call to a host that is not a lookup of a security, on every start, and the pitch says there are none. Setting `browser.serverAddress` takes the branch that prints one URL and makes no such call | 3.30 |
| 2 | Medium | ARCIX, ECSWX, QDSRX and QLERX have filings at the real SEC. Run 1 downloaded and stored all four (`filings: 4`) and none is used: they are Alternatives, never looked through. Confirms 3.29 finding 1 with real data | 3.30 |
| 3 | Medium | Requests per host could not be measured: the run report carries no counts (`HttpClient.requests_made` exists but is not reported). So the first-run request count, and whether run 2 asked SEC anything, are unknown | 3.30 |
| 4 | Low | Save wait during a live run not measured: the builder's probe wrote the same value each time (slowest 0.163 s, median 0.004 s, 12 saves). 3c-2 finding 1 is still open | Open |
| 5 | Low | Page: "1 positions"; "No files waiting" above four bars marked Done; account Name/Type forms with no hint of what the type is for; a Streamlit deprecation warning (`use_container_width`) in the log | 3.30 |

Not verified: anything below the fold of the page; the filters; Linux and Windows; a portfolio with funds outside the bundle (the 49 s is for a portfolio the bundle covers).

## Task 3.29 review (2026-12-02)
Passed. 789 tests, ruff clean. Deviations accepted, including the changed 3.28 assertion and the mark for a statement dated before every stored filing.

### What the 3.29 review confirmed (stub SEC answering, shipped bundle, four samples)
- Run 1: 6 feed requests, 6 marks, all 37,996 rows equal an offline fresh run. Run 2 with an empty inbox: no request of any kind. A later Fidelity statement: no feed request. A rebuild of all 12 snapshots: none.
- SEC refusing, and SEC answering 503: no mark written; the next run asked the 5 held series and marked them.
- Marks aged 120 days: each held series asked once and restamped. Marks 2 days old: not asked at 90, asked at `lookup_max_age_days: 1`.
- A fund list refresh (aged `funds`, refetched) kept all 6 marks.
- Aged 120 with no network still equals fresh row for row. The bundle has no `fund_no_filing` table and a new database seeds.
- Zero occurrences of the SEC contact in the diff, commit message and tracked files.

### What the 3.29 review found
| # | Severity | Finding | Status |
|---|---|---|---|
| 1 | Low | The five held funds asked about (ARCIX, ECSWX, QDSRX, QLERX, WMPXX) are Alternatives or Cash, which the design never looks through. The 3.28 refresh loop asks SEC for them anyway, and if a filing exists it is downloaded and stored and never used: with a filing offered for ARCIX after its mark expired, the filing was stored, the mark deleted, and ARCIX stayed at fund level. Since 3.29 this costs a request per fund per 90 days, not per run. A real alternatives fund that does file would be downloaded once | Open; a small fix (do not ask for a fund that is never looked through) can wait for the live run's numbers |
| 2 | Note | Lowering `lookup_max_age_days` to force a recheck refetches everything older than it: at 1 day, 68 feed requests and 6,214 provider calls on the samples | As told to the user |
| 3 | Note | The mark for the money-market fund inside GSIMX (S000009242) is only rechecked when a look-through reaches it, not by an empty-inbox run | Accepted |

Not verified: a marked held fund becoming looked through when a filing arrives, on the samples (all five are never looked through; the builder's test does it with a made-up holding). One reviewer probe result (QLERX) was thrown out: the probe reused an accession number.

## Live rerun review (2026-12-03)
Run by the builder after 3.30; the reviewer read the write-up and checked the commit. Nothing rerun.

### What it showed
- Run 1: **2.6 s**, 1 request to SEC (the money-market fund inside GSIMX), none to OpenFIGI or the data provider, no failure. Run 2, empty inbox: 1.0 s, **no request to any host**. Both now measured on the real network.
- $10,982,628.03, Unclassified 0.93%, look-through 32.28%. UNKNOWN securities 92. One mark; no filing stored for the five kept-whole funds.
- Container log: one `URL: http://127.0.0.1:8501` line; no External URL, Network URL or checkip line.
- The first live run's 49 s was almost all the four unused filings: 49.2 s to 2.6 s.
- Zero occurrences of the SEC contact in the commit, its message and tracked files (reviewer's count).

### Still not measured
- A save's wait during a long run: one sample only (0.023 s), the run was too short. 3c-2 finding 1 stays open until a portfolio with funds outside the bundle is run.
- A first run on funds outside the bundle; the 82 minutes of Phase 2 with nothing cached is the only figure for that end.
- The 429, 5xx and timeout columns on the real network: nothing failed.
- From about 2027-02-28 the bundle's dates pass 90 days and a first run refetches (reviewer's estimate from 3d: about 6,200 stock details, about 35 minutes at 0.34 s each; not measured).

### Doc fixes proposed (release step 2)
1. Guide, "Why the first run is slower": say what was measured. A portfolio the built-in lookups cover took about 3 seconds and made one request; anything not covered is looked up once and can take minutes per large fund.
2. Guide: the built-in lookups were collected on 2026-11-30 and are reused for 90 days, so a first run after about the end of February 2027 looks them up again and takes much longer, unless the bundle is rebuilt before then. Add the bundle rebuild to the open items.
3. README: there is none. Write a short one (what it is, the privacy promises, `./start.sh`, link to the guide).
4. Pitch: replace the alpha-status paragraph (look-through and the one-command container are built) and add the OpenFIGI-key sentence. The pitch lives in memory, not the repo.
5. Hide Streamlit's Deploy button and menu (`client.toolbarMode`), with a browser test. This is code, so it needs the builder.
6. Command line: "1 position" and "snapshot" plurals, updating the three tests that pin the old wording. Code, optional.

## Decisions after the live rerun (user, 2026-12-03)
- The six doc fixes were accepted as listed. Items 1, 2, 3, 5 and 6 are task 3.31 for the builder; item 4, the pitch, was done by the reviewer.
- **Open item added:** rebuild the bundle before about 2027-02-28, or first runs refetch everything.

## Task 3.31 review (2026-12-03)
Passed. 800 tests, ruff clean. Deviations accepted, including `client.toolbarMode minimal` (the builder tried `viewer` first; it left the menu).

### What the 3.31 review confirmed
- **Guide:** the only figures are 3 seconds, one request, 320 positions, about 70 funds and 90 days; each is in spike-findings.md. No time is given for a run after the lookups age.
- **README:** its opening paragraph, all five rows of the "What leaves your computer" table and the paragraph under it are in the guide word for word. No email-shaped string. The one in the guide is a placeholder at example.com.
- **Deploy button:** container built and started with a dead proxy; the page has no Deploy text, no main menu and no deploy button. A run through the page still drew 2 charts, 7 tables and 3 filters with no page error. With the option set back to `auto` the builder's browser test fails.
- **Command line:** a one-position file prints "1 position", a two-position file "2 positions", and rebuild "rebuilt 2 snapshots".
- Zero occurrences of the SEC contact in the diff, commit message and tracked files.

### What the 3.31 review found
| # | Severity | Finding | Status |
|---|---|---|---|
| 1 | Low | The README says "plus a generic CSV template for anything else" and gives no path or link to it; the guide has the path | Open; one line when the README is next touched |

Not verified: `./start.sh` from a fresh clone as the README gives it (that is release step 5, the user's clean test).

## Task 3.31 review checklist
- **Tests and lint.**
- **Guide:** every time and count traced to spike-findings.md; no time given for a run after the bundle ages; the privacy table unchanged and still true.
- **README:** read it against the pitch's promises; no email-shaped string, no personal detail; the start command works as written.
- **Deploy button:** make the browser test fail by removing the option; build the container and look at the page; check the menu is gone too and nothing else the page needs went with it.
- **Command line:** one-position import, and the plural for several.
- **Privacy scan** of the diff, commit message and tracked files.

## Task 3.30 review (2026-12-02)
Passed. 799 tests, ruff clean. Deviations accepted, including the changed 3.29 test helper and the CLI wording left alone.

### What the 3.30 review confirmed
- **No outside call:** the reviewer started the web app on 0.0.0.0, headless, with Streamlit's `get_external_ip` replaced by a marker. Without `--browser.serverAddress`: called, and an address line printed. With it: not called, one plain `URL:` line. Container built and started under another project name with a dead proxy: healthy, page 200, log has one `URL: http://127.0.0.1:8501` line and no "External URL", "Network URL" or checkip line; only 127.0.0.1 published. The page, driven in Chromium through a run, made no request to any other origin.
- **Funds never looked through:** stub SEC offering a new filing for ARCIX, ECSWX, QDSRX, QLERX and WMPXX: run 1 made 1 feed request (the money-market fund inside GSIMX), no download, nothing stored for the five; all 37,996 rows equal an offline fresh run. A stale stored filing of ARCIX was not refreshed while VOO's was. With ARCIX's profile missing and the provider failing, SEC was still asked for it (class not known yet).
- **Request counts:** run 1 report equals the stub's own count (sec.gov 1, the others 0); run 2 with an empty inbox all zero; a 503 and a timeout each landed in its own column (129 sent, 1 failed); the block holds integers only.
- **Page, looked at:** "1 position", "Last run" above the bars, "9 items need review", the account-type line under Accounts.
- Zero occurrences of the SEC contact in the diff, commit message and tracked files.

### What the 3.30 review found
| # | Severity | Finding | Status |
|---|---|---|---|
| 1 | Low | The page shows Streamlit's "Deploy" button and menu at the top right. Deploy offers to publish the app to Streamlit's cloud; it should not be on a local, private app. `client.toolbarMode` hides it | Open; for the doc-fix step or a small task |
| 2 | Low | The command line still prints "1 positions" and "snapshot(s)"; tests pin that wording | Open |
| 3 | Note | The provider's failure columns are sorted by error names guessed from the library, and a provider 5xx counts as other | Accepted; see in a live run |

Not verified: the real request counts and that run 2 asks SEC nothing on the real network (the report can now show both; no live run since 3.30); a fund held in two accounts where only one position is kept whole; Linux and Windows.

## Task 3.30 review checklist
- **Tests and lint.**
- **No outside call:** read the builder's test and make it fail by removing the option. Build the image, start it with a dead proxy under another project name; the log has no "External URL" or "Network URL"; the page opens. If possible, start it with the network on and watch for a connection to any host that is not SEC, OpenFIGI or the provider (not done so far by anyone).
- **Funds never looked through:** stub SEC offering filings for ARCIX, ECSWX, QDSRX, QLERX; 1 feed request in run 1; nothing stored for them; rows equal 3.29 row for row. A fund whose class is not known yet is still asked. Check the rule is the classifier's, not a second copy.
- **Request counts:** equal the stub's own counts; zeros on an empty-inbox run; a 503 and a timeout in the right column; nothing but counts in the report.
- **Page:** "1 position", the last-run heading, the account-type hint; look at it.
- **Docs:** guide privacy section, build-spec network rules.
- **Afterwards, the user's call:** a short live rerun would give the real request counts and confirm run 2 asks nothing.

## Task 3.29 review checklist
- **Tests and lint.**
- **Requests:** shipped bundle, stub SEC answering: run 1 feed requests (6 before 3.29: ARCIX, ECSWX, QDSRX, QLERX, WMPXX and S000009242 inside GSIMX); run 2 with an empty inbox: none; a later statement: none for marked series.
- **Never stamped on failure:** SEC refusing, and a 503; then the 3.28 probe (VOO filings deleted, SEC down, SEC back) still repairs.
- **Expiry:** marks aged 120 days asked once and restamped; a filing arriving deletes the mark and the fund is looked through; `lookup_max_age_days: 1`.
- **Fund list refresh** does not drop the marks (aged `funds`, SEC answering).
- **Bundle:** a new database still seeds; the mark table is not in the bundle.
- **Row for row:** samples equal the 3.28 rows; aged 120 with no network still equals fresh.
- **Save path and rebuild** honour the mark; nothing counted as missing for a marked series.
- **Docs:** schema in build-spec, guide sentence.

## Task 3.28 review checklist
- **Tests and lint.**
- **Rerun finding 1:** delete one held fund's stored filings, run with SEC down, then with SEC back and nothing in the inbox; the fund is asked for, looked through, and the line is gone.
- **A fund with no filing at SEC:** asked once per run, not per position; count requests on a fresh bundle run (it was 1).
- **The count:** aged 120, no network; N against the reviewer's own count of directly held funds (51 by symbol join; check funds held under an alias).
- **Row for row:** aged 120 equals fresh, and the cold-run cases from 3.27 are unchanged.
- **Not in 3.28, still open:** findings 3 and 5 of the 3.27 review.

## Task 3.27 review checklist
- **Tests and lint.**
- **Rerun finding 1:** no bundle, 5th lookup failing once; 211 calls and 4.23%. Then three in a row, and two, a success, two.
- **Aged 120, no network:** row-for-row equal to fresh; each host asked at most three times; time.
- **Missing lookups:** counted, in the line, and repaired by the next run with the network back, with no new statement for that account.
- **Mixed run:** some refreshes work and one fails; the refreshed data is applied.
- **Save path:** offline save, then network back; the provider is asked. The reason text when offline.
- **Empty feed with a statement date;** the builder's test now asserts numbers.
- **GSIMX** the same fresh and aged; the child kept as a fund when its lookup errors.
- **The line:** wording, no amount, in the summary and `GET /warnings`; look at it on the page. Confirm the wording with the user.
- **Docs:** guide and build-spec match.

## For the user guide (do not lose these)
- **Optional OpenFIGI key:** tell users that a free key from openfigi.com speeds up the first run, how to get one and where to put it, and that it ties their lookups (which securities, never amounts) to their OpenFIGI account.
- **First run is slower than later runs:** holdings not in the bundle are looked up once and then cached.
- **SEC contact email:** required for fund look-through, sent to the SEC only.
- **Keep the data folder backed up:** it holds the database and the account salt.

## Phase 3d review checklist (tasks 3.25 and 3.26)
- **Tests and lint.**
- **Aged bundle, no network:** rerun the 3b probe (seed, move every `fetched_at` back, refuse requests). At 120 days the total, Unclassified share and look-through share must equal a fresh run; count requests wanted and check each host is asked once.
- **Aged bundle, network answering (replay):** data refreshed and stamped.
- **At 60 days:** no request.
- **Nothing stored, no network:** no error; the holding is Unclassified or fund-level.
- **The warning:** shown in the run summary and `GET /warnings`; no amount in it.
- **No other behaviour changed:** the full suite, and the four samples' numbers on a fresh bundle.
- **Docs:** no "30 days" left for lookups.

## Phase 3e review checklist (tasks 3.32 and 3.33)
Found before the tasks were written (samples, shipped bundle, no overrides): 9 of 15 Unclassified holdings have no symbol and every one fails on save (the symbol arrives as NaN); Contributors under US Equity is 25 of 10,166 rows ($2,163,389.92 of $4,889,469.19); Top names is 25 of 8,004 ($2,661,014.81; other single names $3,051,922.07; not single names $5,269,691.15); US Equity and US Bonds each have one region.

3.32:
- Save each of the 9 no-symbol holdings through the page, not only the one in the builder's test. Check what key the override is stored under and that the next run still applies it.
- Two no-symbol holdings with the same description in different accounts: does one save cover both, and is that right?
- One-value skip: compare the rows under a breadcrumb with the rows from `apply_path` on the full path; totals to the cent at each level, with and without filters. Look for a level that is one-value only under a filter.
- A drill that skips several levels in a row, and the way back by breadcrumb.
- Top names and Contributors: recompute the three amounts with plain SQL, with an account filter and an account-type filter.
- Coverage explanations against the classifier: `reference` is a directly held stock placed by the reference sets; `fund_level` also covers the long-tail "Other (N names)" rows and funds kept whole; `heuristic` covers provider country and description rules.
- Contact: the saved value is the same shape the SEC client already sends; nothing prints it. Use a placeholder.
- (e) and (f): read `deviations.md`, then look at the page in a browser.

3.33:
- Fresh folder in the container: Setup alone; no engine call that needs a contact before it is saved.
- A run in progress while moving between views; a save on Account settings during a run.
- Every old browser test still asserts something real, not just the new layout.
- The 3.30 no-outside-call test and the 3.31 no-Deploy test on every view.
- Look at each view at a narrow window width.
- Guide followed from nothing against the new pages.

## Task 3.32 review (2026-12-03): passed
Commit `890bde4`. 816 tests and lint pass (run by the reviewer).

Checked by the reviewer with own probes (samples, shipped bundle, no overrides):
- All 15 Unclassified rows saved the way the page builds the request: none failed (6 by description, 6 by symbol, 3 by CUSIP), Unclassified went to zero, the total did not change, and the next run kept every one.
- Drill: rows and totals under the skipped path equal those under the chosen path on every walk tried, with and without an account filter.
- Top names: 8,004 names; top 25 + other single names + not single names equals the total, also under an account filter. Contributors under US Equity: 25 of 10,166, shown plus not shown equals the level. Coverage total row equals the total; every method listed has a sentence.
- Sorted table: sorting the drill table by name and ticking the first row drilled into the row shown (Alternatives), so the builder's worry did not show. One case only.
- Looked at each tab in a browser: no "nan", static chart with name and percent on the tiles, Details closed.

Findings:
- **A filter that leaves one asset class opens below it.** 2 of the 11 sample accounts (the 401(k), all Unclassified without overrides; a cash-only account) open at "Holding" with the breadcrumb "All", so the page never names the asset class. Proposed: the asset-class level is never skipped.
- **Top names totals are text under the table,** not rows in it as the user's note asked. The builder's reason: the table stays sortable.
- Small, not asked for: method names are shown raw (`fund_level`); Top names columns "Held via" (a count) and "Through" are unclear; the CUSIP column is cut off on Classify; ticking a row at the last level does nothing.

Not verified: row click being impossible in Streamlit (the builder's finding, not rechecked); the account-type filter on the three sums; the chart by clicking it myself (the builder's test does); the breadcrumb by eye.

## Task 3.33 review (2026-12-03): passed
Commit `50eef6d`. 822 tests and lint pass (run by the reviewer). No engine, schema or dependency file changed.

Checked by the reviewer in a browser on the samples (placeholder contact):
- Fresh folder: Setup alone, no menu, no file list, no tabs, no filters. The other views' addresses typed directly also show Setup.
- Saving the contact lands on Processing; Portfolio is absent from the menu until data exists.
- After a run: "What changed", then "Set account types" (primary) with the line, and "View the portfolio". With every account typed and a new run, "View the portfolio" is primary. "Set account types" opens Account settings (11 forms).
- Reload with data: opens on Processing, no old "What changed", "View the portfolio" alone.
- The menu reaches all four views; filters show only on Portfolio; no Deploy button; the browser made no outside request.
- App settings: nothing prefilled, a bad email refused, a new contact saved to the config, fields emptied, the value not on the page.
- Engine numbers unchanged: total $10,982,628.03, Unclassified 10.6%, look-through 32.3% (no overrides). A one-asset-class frame stays at the asset-class level; US Equity still goes straight to size.

Findings:
- **The menu is a row of links across the top, not a hamburger** as the user's note said. In a narrow window it folds into a `>>` control. The builder used Streamlit's own top navigation.
- The two buttons sit below the whole "What changed" list (4 files and 11 accounts on the samples), so they are off the first screen.
- Accepted as logged: an unreadable settings file shows Setup with the engine's sentence; "What changed" shows only in the session that started the run.

Not verified: a run in progress while moving between views (the builder's browser test covers it; not rerun by hand); a save on Account settings during a run; the container; the guide followed from nothing; the page with look-through on (the browser stack has no SEC answers).

Checked for 3.34 (2026-12-03): classifying VANG 500 INDEX TRUST by proxy VOO moved $266,074.21 out of Unclassified into 313 rows across 12 sectors, 94.7% of it with a sector; a holding classified by a hand-entered US Equity row with no sector went wholly to no sector. Sector numbers on the samples: stock dollars (US Equity + Intl Equity) $5,801,550.63, 52.8% of the portfolio, 11 named sectors; no sector $179,694.71 (3.1%).

## Task 3.36 review (2026-12-04): one fault, task 3.36b
Commit `e2fa5f8`. 845 tests and lint pass (run by the reviewer). No engine file changed.

Checked by the reviewer in a browser (samples, no overrides):
- First click after a fresh load drilled 6 of 6, in three different columns, with and without a wait.
- Sectors: caption under the title; clicking Technology shows "Top 25 of 1,252 holdings in Technology", shown plus not shown equals the bar; the Total row does nothing; "No sector" opens.
- Coverage: the line, the table, the legend, nothing after it.
- Classify: clicking the row chose the holding; after the save "Classified: VANG 500 INDEX TRUST.", no identifier, ticker field empty; Save again at once showed the error and saved nothing (one override entry).
- OpenFIGI text: new wording, no speed figure.

Fault:
- **A click on a column header drills.** One click on the name, Value or Share header of the Allocation table, with no row click, drilled into the first row of the newly sorted table (Alternatives, Unclassified, Other). The builder's sorted-table test passes because of it: the header click drills and the following row click lands a level lower. Not checked on the Classify and Sectors tables, which use the same selection mode.

Not verified: the keychain message; the guide text; the tabs by eye beyond the screenshots' numbers; the removed tests (4 and part of one) against what they covered.

## 3.36b: the builder's stop and the decision (2026-12-04)
The builder found that cell plus column selection tells a header click from a cell click, but the table's own sorting is then off, and stopped as told. Reviewer spike on a scratch page: with that mode the page can sort the rows itself on a reported header click; nine actions in a row behaved (header clicks only sorted, row clicks picked the row shown, Value sorted as a number, a sidebar filter survived). The user chose this (2026-12-04). Task 3.36b was rewritten around it. To check at its review: the three tables by hand, the arrow, the Total row on Sectors, the sort resetting on a drill, and that the first click after load still works in the new mode.

## Task 3.36b review (2026-12-05): passed, three findings
Commit `ada606f`. Lint passes. Full suite, run by the reviewer: 864 passed, 1 failed (`test_a_header_click_on_classify_does_not_change_the_holding_and_sorting_reorders`); that test then passed 3 of 3 alone, so it is unsteady, cause not found.

Checked by the reviewer in a browser (samples, no overrides; the drawn order read from the grid's hidden table, clicks sent by position):
- Allocation: first click after a fresh load drilled 6 of 6 in three columns. Each header click left the level at "Asset class" with breadcrumb "All". Rows 1 to 3 under name, Value and Share in both directions drilled into the row shown. A new header starts A to Z for the name and largest first for a number. The arrow is on the clicked header only. A header click one level down sorts that level; after a breadcrumb the order is the default.
- Under an institution filter ($1,164,341.83 of $10,982,628.03): the filter, the total and the rows are the same after a sort, Value sorts as a number, and a row click drills into the row shown.
- Classify: all five headers sort and leave the holding in the form alone; rows 1, 3 and 5 under value, and a row under description descending, chose the row shown; a save from the sorted table classified that holding only (15 to 14) and the sort stayed.
- Sectors: six sorts; "No sector" then Total were last under each, a click on Total did nothing, and a click on row 2 opened the sector shown. The sort stays after a visit to another tab.

Findings:
1. **The column menu.** Each header has Streamlit's own menu button at its right end. A click there opens a menu with its own sort, which the page does not know about. On Classify's narrow columns the button is a good part of the header (a click 150 px across the table, on "cusip", opened it). On Allocation its "Sort ascending" reordered the rows, drew a second arrow style and a row click still drilled into the row shown. Not checked: the menu's sort on Sectors (Total may leave the last row) and its pin and hide items.
2. **Two Classify tests prove less than they say.** The header test clicks cusip and value at 0.16 and 0.55 of the width; in the reviewer's probe both clicks were lost 5 of 5 (0.16 opens the menu; 0.55 not explained), so "the holding did not change" holds without a sort. `test_classify_sort_by_value_then_first_row_shows_that_holding` wants the largest holding first, which is also the default order.
3. **Sectors: a header click closes an open sector's holdings table.** The table redraws under a new key, so the chosen row is forgotten. Classify keeps its chosen holding.

After the review (user, 2026-12-05: go with the reviewer's recommendations): findings 2 and 3 are 3.37 (h) and (i). Finding 1 got a reviewer spike on a scratch page (Streamlit 1.67.0):
- No option turns the menu off: read in the bundled table code, the menu is on for every table that is not empty, and `st.dataframe` and the column settings have nothing for it.
- A style rule that hides the menu (`stDataFrameColumnMenu`) hides it, but a click on the button then does nothing the user can see, and the page does not scroll with the wheel until the next click or Escape (the invisible menu is open and blocks it). The click after that works normally.
- With the menu left alone, its sort moved the Total row to the top of a scratch table; header and row clicks kept working.
- Reviewer's recommendation: leave the menu for alpha. Hiding it trades a visible, working menu for a dead click and a stuck page.

Not verified: the unit tests in `tests/test_ui_sort.py` beyond their names; that Allocation's sort resets on a filter change (the builder says it does; the task asked only for a level change); the guide text beyond the one changed line; the tabs by eye beyond two screenshots.

## Task 3.39: where it came from and what to check (2026-12-06)
From notes 20 and 21 of the third manual test (in `portfolio-xray-recordings/clean-test-notes.md`).

Decided by the user (2026-12-06):
- One company is one row, grouped by the security identifier, not by cleaning names. Which spelling is shown does not matter. Rows with no identifier stay separate.
- Contributors is one line per company with its total; Method lists the methods ("reference, lookthrough, proxy"). The point of the drill is the total exposure to a company.
- Sectors: chart on the left, the table on the right with sector and percent only, no Total row. Scroll to the holdings table on a click if it can be done.

Reviewer's choices, not confirmed by the user: the name shown is the spelling with the most dollars; "Held through" in Contributors is the one source or "N holdings" (the user said "go ahead" without answering this); a line naming the open sector is always there and the scroll is a one-hour attempt.

Reviewer's counts on the samples (no overrides): stock dollars $5,801,551 in 36,620 rows; 13,102 spellings for 8,004 identifiers; 4,044 identifiers have more than one spelling; 322 spellings are shared by more than one identifier; Technology is 1,252 rows by name and 680 by identifier. The stock rows with no identifier are $88,614 (1.5%), 765 rows, all fund tails named "Other (N names)".

To check at the review: totals unchanged to the cent at every level; no identifier in two rows of one table; the NVIDIA line in Contributors against SQL; two identifiers with one spelling stay two rows; the Sectors layout by eye at a laptop-sized window; three sector clicks in a row if the scroll was kept; the tests that pinned the Total row were rewritten, not deleted.

## Task 3.39 review (2026-12-06): one fault, the rest passed
Suite and lint, run by the reviewer: 931 passed, ruff check and format clean. Probe on the samples, no overrides, Chromium at 1280x720: 18 of 19 checks.

Passed, checked by the reviewer:
- All 193 drill nodes above the holding level: the holding rows sum to the node to the cent, there is one row per identifier plus one per identifier-less name, and each identifier's row equals the sum of its exposure rows. The builder had checked this only at the Contributors level and in the sector tables.
- Every sector's holdings equal its bar; no key twice. Technology is 680 holdings (680 identifiers, no identifier-less names), the reviewer's earlier figure.
- NVIDIA: one identifier, four spellings, one Contributors row at the top level; its value is the sum of its rows; Method "lookthrough, reference"; Held through "10 holdings"; the name is the spelling with the most dollars; Top names shows the same name.
- Sectors layout by eye at 1280x720: chart left, table right with Sector and Share, tops level, no Total row.
- Scroll: five sector clicks in a row each put the title 60px from the top of the window. A filter change and a sort do not scroll.
- Allocation drilled to the last level: no key text ("id:") on the page, the breadcrumb shows the name, no error block.

Findings:
1. **Fault: the page jumps to the holdings table on a redraw with no click.** After a sector is clicked, typing a name in "Save current filters as" and pressing Enter scrolled the page to the holdings table, 3 of 3. Cause (read from the code, consistent with the probe): the grid keeps its selected cell across reruns, so `clicked` is set on every later run until the table's key changes; a sort and a filter change the key, which is why the builder's test (a sort) passed. The review point says no redraw without a click scrolls. A fix: scroll only when the selection is new (remember the last one scrolled for), or redraw the table on a fresh key after the click with a one-run flag, as the sort does.
2. **`components.v1.html` is deprecated in Streamlit 1.67** in favour of `st.iframe` (the listed removal date, 2026-06-01, has passed; it still works in the locked 1.67.0, and the container installs from the lock). Reviewer's spike outside the repo: `st.iframe` with the same script scrolled on 5 of 5 clicks and not on a rerun with no click. Not checked: the lowest Streamlit version that has `st.iframe` (pyproject says `>=1.35`).
3. **For the user, not a fault: 208 shown names are each used by more than one identifier** (424 rows, $204,768, 1.9% of the portfolio), so two rows can still read the same. They are different securities of one company: share classes and a foreign listing next to its US one. Largest: Liberty Global Ltd. ($96,623 and $46,862, both in the top 25 of Communication Services) and Taiwan Semiconductor ($13,086 and $4,611). The top 25 Contributors at the top level has none. The builder's "322" is the count of raw spellings, not of shown names. Joining them needs a company identifier, which the engine does not have.

Not verified: the scroll in a browser other than Chromium; the layout at a window narrower than 1280.

## Task 3.39b review (2026-12-06): passed
Suite and lint: the reviewer's run had not finished when this was written (the builder reports 932 passed, lint clean). Probe on the samples, Chromium at 1280x720: 10 of 10.

- Five sector clicks in a row each scroll (title 43px from the top). Three clicks on the same sector each scroll.
- No scroll on: a name typed in "Save current filters as" with Enter (3 of 3, and again after a repeat click), a tab switch and back, a sort, a filter change. The sector stays open through the typing, the tab switch and the sort.
- No error block after every click and after a reload.
- No `components` call is left in `src/`. The Streamlit floor is 1.56 in `pyproject.toml`; the lock's only change is that line, still 1.67.0.

Read, not run by the reviewer: the builder's install test for the 1.56 floor.

Not verified: the scroll in a browser other than Chromium; Streamlit versions between 1.56 and 1.67.0.

## Task 3.38b review (2026-12-06): passed
Uncommitted at the review (head `10e8e97`, which is 3.38); committed since as `654bfe6`. Run by the reviewer: 921 passed, none failed or skipped; lint and format pass.

Checked by the reviewer in a browser (four samples, one page session, engine and `filters.yaml` read after every step), 19 of 19:
- Six saves one after another, among them `50% bonds?`, `a#b`, `ira & roth` and `x y`: no error block after any; the engine and the file hold each; the list shows the filter just saved; the name box is empty again.
- A name with a slash is refused with its sentence, no error block, nothing written. Saving an existing name with other filters replaces it in place. Apply still gives the engine's total.
- Six deletes from the page in another order, the `?` and `#` names first: no error block; the engine and the file agree after each; the list is back at "(none)" and the tick is cleared. With all deleted only "Save current filters as" is left and the file's list is empty; a save after that works.
- `filters.yaml` still holds no label, number or amount.

Read in the diff: the list's key now carries a counter and nothing writes a drawn widget's key; the client encodes the name (`delete_saved_filter`); `no_error_block` is in `open_portfolio`, `open_last_import` and the sentences tests.

Not verified: the builder's claim that the new tests failed before the change (the faults themselves were seen by the reviewer in the 3.38 review); the builder's list of other session-state writes (read, not checked line by line); views reached only by a menu click inside a test do not get the error-block check, except in the sentences test.

## Task 3.38 review (2026-12-05): two faults in the saved-filters sidebar; the rest passed
Uncommitted at the review (head `03073c8`). Run by the reviewer: 918 passed, none failed or skipped; lint and format pass (15 minutes, with the reviewer's probes running beside it).

Checked by the reviewer (four samples, no overrides, one stack; expected values from plain SQL and the files):
- Saved classifications, through the API: listed with holding and value; a second save leaves one entry and the exposures follow (proxy GBIL: the whole $266,074.21 became US Bonds); remove returns the holding to Unclassified at the same value and empties the file; a second remove and a bad key are refused with a sentence; an entry keyed by description; an entry for nothing held is listed with no holding and 0, and removable in another case with a trailing space; ten saves and removals leave a valid file with no duplicate; a removal is still in force after the next run; a save and a remove sent during a run both succeed and the run finishes. The portfolio total never moved.
- Classify tab: the saved table shows Holding, Classified as, Status, Value; a click loads the entry (ticker and status filled); a change leaves one entry with the new ticker; Remove is disabled until the tick, then the entry is gone and the holding is Unclassified again.
- `filters.yaml`: account keys, types and institutions only; no label, number, amount or contact; mode 0600. A label, a number, an unknown type, an empty, slashed or 61-character name are refused and nothing is written. A name that exists is replaced. A purge with "also delete my classifications" leaves it byte for byte.
- Sidebar: after a reload the filters are clear; Apply gives the engine's total for the filter ($1,164,341.83 for one institution); a filter with one closed account applies to the other with no message; a hand-edited bad file does not break the page, and a save onto it says "The saved filters file could not be read." and leaves it alone.
- Local date: "Imported" is right in Pago Pago and Chicago (2026-12-05, a day behind UTC), Kiritimati, Kolkata (a half-hour zone) and UTC (2026-12-06), from the same timestamp.

Faults:
1. **Saving a filter when one is already saved, and deleting any filter, end on an error page.** The engine does the save or the delete, then the page stops with Streamlit's `StreamlitWidgetAlreadyInstantiatedError` (`st.session_state["saved_pick"]` is set after the "Saved filters" list is drawn; `app.py` lines 233 and 251). A reload recovers. Seen 3 of 3. The builder's browser test saves only the first filter, when the list is not yet drawn, and never deletes from the page.
2. **A filter whose name holds `?` or `#` can be saved and not deleted from the page.** "50% bonds?" and "a#b": Delete answers "There is no saved filter with that name." The name goes into the address unencoded, so the engine sees a cut name. Names with `&`, `%` and spaces reach the engine whole.

Smaller:
3. A saved classification whose proxy the provider does not know stays listed ("as BND", with the value) while the holding is still Unclassified, and the "still Unclassified" line is drawn in the green success box (the box is from 3.36). Seen with BND, which the offline recording lacks.
4. The builder's report of a lost "Start importing" click while the page redraws (first-run test, about one run in three alone before its fix) was not looked at by the reviewer. A user would press again.

The user said yes on 2026-12-06 and 3.38b is in tasks.md. As first proposed: **3.38b**, page and client only. (a) Set the chosen saved filter without touching the widget's key after it is drawn (a callback, or a counter in the key as the selectors use), for Save and Delete. (b) The client encodes the name in the address; the test covers `?`, `#`, `%`, `&` and a space. (c) A browser test: save a second filter while one exists, delete one, and after each no error block is on the page and the list is right. (d) Every browser test helper that opens a view asserts no `stException` block is on the page.

Not verified: `portfolio classify saved` and `remove` on the command line; the toolbar test failing without the flag (the builder's claim; not rerun, the suite was running); the three sentences on a failed and a stopped run (the builder's browser tests; code read); the guide; a long filter name in the sidebar by eye; an account-type filter saved from the page.

## Task 3.34 review, finished (2026-12-05): passed
Commit `47c6472`, checked on the tree as it stands after 3.37. The exit check was run by the reviewer against plain SQL on the database (no app code in the expected values), samples with no overrides:
- Sectors is the tab after Allocation. Stock dollars $5,801,550.63, 52.8% of the portfolio, 11 named sectors, no sector $179,694.71: the page, the table and the bar labels equal SQL to the cent.
- Table rows are in bar order, "No sector" then Total last; the rows above Total sum to the stock dollars and Total equals it; every Share is of the stock dollars. The same for one account ($98,390.87, 72.9%).
- An account with no stocks (3 of the 11 have none): the one line, no chart, no table. A click on the chart changes nothing.
- VANG 500 INDEX TRUST by proxy VOO: stock dollars rose by $265,483.88 of its $266,074.21, exactly the holding's stock rows; the portfolio total did not change. A holding classified as one US Equity row with no sector: its full $272,108.85 went to "No sector". The page agreed with SQL after both.
- By eye: one screenshot of the tab; caption under the title, bars labelled with dollars and percent, table under the chart.

Not verified: an institution or account-type filter on this tab (an account filter only); the guide's bullet beyond reading it.

## Task 3.37 review (2026-12-05): passed, three findings
Uncommitted at the review (head `8297ede`). Run by the reviewer: 875 passed, none failed or skipped for data; lint and format pass.

Checked by the reviewer in a browser (four samples, no overrides, one stack):
- A folder with a contact and no data: no panel, no Portfolio link, no page text says "Processing"; the address is `/import`.
- A run started from the page: the panel was not seen during the run; after it the bars and "What changed" are inside the closed "Last import: details".
- Panel: "11 of 11 accounts have no type." and "10.6% of your portfolio ($1,165,540.19) is Unclassified.", both equal to figures computed from the database; parts 4 and 5 present, no held part; "Set account types" is the highlighted button. A reload shows the same panel with no run. With every account typed, part 2 goes and "Classify holdings" is highlighted.
- "Classify holdings" lands on the Classify tab; the next visit through the menu opens Allocation.
- Account settings: both dates for each of the 11 accounts, equal to the database. "Mark as closed" is disabled until the tick; after it the total fell by exactly the account's value, its snapshot is kept and it left the list.
- A later copy of all four samples after the close: no new snapshot for the closed account, total unchanged, one file's line carries "<label> is closed, so this statement was not imported.", all four files left the inbox, the closed account is not in "What changed", and the next run does not retry. The message holds no amount.
- Sectors: Technology stayed open under six sorts and a click on Total; another sector's row replaced it; it is still open after a visit to another tab.

Findings:
1. **The no-Deploy-button test was emptied.** `tests/test_ui_toolbar_browser.py` (task 3.31 (d)) is a 0-byte file: it waited on the "Start Processing" button and was deleted instead of renamed. Not in `deviations.md`. The flag is still in `cli.py`; nothing tests it.
2. **"Imported" is a UTC date.** An import on the evening of 2026-12-05 (US Central) shows "Imported 2026-12-06". The builder flagged it.
3. **The engine's two page sentences mix the words:** "The sync stopped because of an error. Press Start importing to try again." Minor.

Decided (user, 2026-12-05): finding 1, restore the test, and finding 2, show the local date; both ride with 3.38 as (h) and (i). Finding 3 rides with 3.38 as (j) (user asked for it, 2026-12-05): the engine's sentences say "run" and name no button, because the same sentence is shown by the page and the command line (reviewer's wording; the busy sentence "A sync is running" is the third). The day is worked out on the page from the browser's timezone, because the engine may run in a container on UTC (reviewer's design; `st.context.timezone` read in the help text, not tried).

Not verified: the held part of the panel and the all-clear line by the reviewer (the builder's browser tests cover both and ran); the guide text beyond the diff; a closed account fed by another source; the builder's account of the lost click (read, not rerun); the new Classify tests beyond passing in the full run.

## Tasks 3.36 to 3.38 review checklist
Spike by the reviewer (2026-12-04, scratch page, Streamlit 1.67.0): cell selection gives a click on a row with no checkbox, keeps sorting, reports the original row position after a sort and keeps a sidebar filter; the first click of five reported nothing; a link column drew links that did nothing.

3.36:
- Click the first row straight after load, several times over fresh loads. Sort each way, then click. Click the Total row on Sectors.
- After a Classify save press Save again at once: nothing may be saved. Check the overrides file has one entry.
- Sectors: for every sector, shown plus not shown equals the bar; shares are of the sector; under an account filter too.
- Coverage: read the tab for anything left below the legend.
- Look at each changed tab by eye. Finish the 3.34 review here (its exit check was never run by the reviewer).

3.37:
- The panel in each state: held, untyped, Unclassified, all good, no data, run in progress. Numbers against the engine.
- Close an account: total falls by its value, snapshots kept, a later statement for it is ignored with a message, the file is not retried, and a file with an open and a closed account imports the open one.
- A fresh folder still shows Setup alone; no page text says Processing.

3.38:
- Remove and change a classification during a run. An entry keyed by description. The file after ten saves and removals is still valid and has no duplicate.
- `filters.yaml`: no label, number, amount or contact; a hand-edited bad file does not break the page.
- Purge keeps `filters.yaml`; "also delete my classifications" does not touch it.

## Task 3.35 review (2026-12-03): passed
Commit `5f61c84`. 841 tests and lint pass (run by the reviewer). Checked with own probe on the samples, one classification saved first:
- After the purge every user table is empty; all eight lookup tables have the same row counts and checksums (151,377 rows); backups and reports are empty; config and overrides are byte-for-byte the same; the engine answers as on a fresh folder.
- An account label and two holding descriptions were in the database files before (the description 315 times) and not once after, in `portfolio.db`, `-wal` or `-shm`. The file went from 25.5 MB to 17.5 MB.
- Files moved back and re-read: rows equal row for row, zero requests to all three hosts, the same account keys, the saved classification applied.
- With `overrides: true` the file is gone and the proxy is no longer applied; a file waiting in the inbox was not touched.
- Sectors (3.34), sums only: bars add to the stock dollars, named sectors in order, "No sector" last, Total row equal.

Not verified: a purge during a run (the builder's test reads right; not rerun by hand); the purge section and the Sectors tab by eye; the `portfolio purge` command; the container; how long the purge takes on a large database; the rest of 3.34's exit check.

## Task 3.35 review checklist (purge)
Decided by the user 2026-12-03: keep classifications by default (a tick box deletes them); delete the app's backups and run reports; leave statement files alone.
- Row counts and a checksum of every lookup table before and after, with my own SQL; include `fund_no_filing` and lookups fetched after the bundle was loaded.
- Byte search of `portfolio.db`, `-wal` and `-shm` for a sample account label and a holding description after a purge, with the engine stopped.
- Purge, then re-read the same files: rows equal row for row and the report shows zero requests. Account keys are the same as before (the matching key was kept).
- A purge during a run, and a run started during a purge: nothing half-deleted.
- After a purge without a restart: `GET /sync` shows no old summary; a classification saved after it works; the next run's "What changed" lists every account as new.
- With `overrides: true`: the file is gone and the 401(k) holdings are Unclassified again after the re-read.
- In the container: the files in `backups` and `reports` are gone from the host folder.
- The page: the button cannot be pressed without typing `PURGE`; nothing prints the contact.

## Phase 3c-1 review checklist (tasks 3.15 to 3.19)
- **Tests and lint:** run them; do not trust the builder's report.
- **One process:** search for anything that still starts a child process or opens the database outside `engine/` and `cli.py`. `background.py` and `synclock.py` are gone.
- **Single instance:** start two engines; the second must refuse before opening the database.
- **API privacy:** call every endpoint on the four samples and search the responses for the contact, a key, a clear account number and, in progress text, amounts.
- **Client header and Host:** requests without them get 403.
- **Sync job:** three starts make one run; poll during a slow sync; time the answers.
- **Writes during a sync:** save account types in a loop during a slow run; all succeed; totals correct at the end. Then two writers at once, which the spikes did not cover.
- **Stop:** SIGTERM mid-run ends it as interrupted with no `building` snapshot; SIGKILL then restart does the same.
- **Read endpoints match the old queries:** compare on the four samples.
- **Review fixes:** discard then re-drop; named file closes its item; summary count.
- **CLI:** with and without a running engine; two at once.
- **Shape for 3c-2:** does the API give the page everything it shows today, with no database access? Fix the design here if not.

## Phase 3c-2 review checklist (tasks 3.19b to 3.24)
- **Tests and lint.**
- **3.19b:** classify, then sync a later statement with no restart; save a contact, then start a run; stop a 30,000-row run after its last position and time the exit; backup while a run is held; `Host: testserver`; two nameless files from one source.
- **Read endpoints match the old queries:** not checked by the reviewer in 3c-1. Compare the page's numbers on the four samples with the Phase 3b page (total, top names, coverage).
- **Web app has no data:** read the import test; check the web app process is started with no data path and that nothing under `ui/` opens the data folder. In one container this rule is kept by code and the test, not by the mount.
- **Run it yourself on a host data folder:** the full page flow on the four samples; look at the page.
- **Kill test:** repeat the builder's ten kills with saves running, on Docker Desktop for Mac; integrity, foreign keys, consistent view, final total.
- **Stop mid-run:** `docker compose stop`; interrupted, view unchanged, files waiting. Check the stop signal reaches the engine through `portfolio start` and that the container exits when either process dies.
- **Ports:** only the web app's is published, on 127.0.0.1; the engine is not reachable from the host.
- **Permissions as seen on the host:** data folder 0700, files 0600.
- **Backups:** three kept after several runs; restore one by hand.
- **Image and bundle scan** for the contact, as in the 3b review.
- **Guide:** follow it from nothing; no volume commands; bundle wording.
- **Raise the parked bundle-expiry fix with the user.**

## Phase 3a review checklist (tasks 3.1 to 3.7)
- **Tests and lint:** run them; do not trust the builder's report.
- **Method label:** direct stocks placed by the reference sets are `reference`; Top names holds no funds.
- **Secrets file:** with no keychain the salt is created in an owner-only file and reused; an existing keychain salt is still found; nothing is printed or logged.
- **OpenFIGI key:** both paths tested offline; the limits used are sourced; the key is in no log, fixture or error.
- **Sync:** run it twice on the samples in a temp folder; the second run does nothing; a bad file lands in `failed/` and the rest import; the run report is complete.
- **Progress events:** read them during a run; each file goes waiting, working, done; activity lines hold tickers and identifiers only, never values or account details.
- **Background run and lock:** two starts launch one sync; kill it mid-run, restart, and check the lock clears and unfinished files are waiting.
- **Shape for 3b:** is what 3a stores enough to draw a bar per file and an activity zone, without the web app doing any work? Fix the design here if not.
- **Privacy:** grep the diff and fixtures for the SEC contact, API keys and account identifiers; nothing pushed.

## Phase 3b review checklist (tasks 3.7b to 3.14)
- **Tests and lint:** run them; do not trust the builder's report.
- **3.7b, building:** rerun the mid-run probe with a later statement and with a same-date replacement. Poll `v_current_exposures` against positions throughout; kill and read before recovery. Check `rebuild`, the drop guard and the overlap and history queries ignore `building`.
- **3.7c, held and unnamed:** truncated later statement twice; no-account-number fixture three times; a value-drop hold with a grep of `sync_files.detail`, `sync_activity` and the run log for amounts.
- **3.7d:** clear a key on the keychain path; first sync reports nothing refreshed; activity wording.
- **Method label on the full samples:** with look-through on (`tests/p2world`), direct stocks are `reference` and Top names holds no fund. Not checked in the 3a review.
- **Image and bundle hold nothing personal:** unpack the bundle and grep the image layers for the SEC contact, any API key, account identifiers and statement rows. The bundle must hold lookup tables only.
- **Run the container yourself:** build, start with two empty folders, open the page, and go through the 3.12 exit check by hand. Look at the page; do not rely on the browser test.
- **Progress:** each file has its own bar; the activity zone names what is being done; the button is disabled during a run; a second click starts nothing.
- **Interrupted run:** kill the sync mid-run, restart, and check the unfinished files are listed as waiting and no lock is stuck. Do the same with `docker stop`. Check WAL mode and `sync.lock` on the mounted folder.
- **Permissions:** data folder 0700; database, reports and logs 0600.
- **Bars after an interrupted run:** the page shows the newest run's files only.
- **Secrets file:** owner-only mode; survives a restart; the salt and key are in no log.
- **First run with the bundle:** request count and time for the four samples; a second run makes no requests.
- **Web app does no work:** confirm it only starts a sync and reads the database.
- **Port:** published on the local machine only.
- **User guide:** follow it literally from nothing; check every "For the user guide" item is covered.
- **Carried from Phase 2:** direct stocks are `reference`; Top names holds no funds.

## Phase 2 review checklist (done)
- **Tests and lint:** run them; do not trust the builder's report.
- **Task 2.1 first:** read the international findings. Check the share of dollars resolved for `VXUS` and `AVDE`, and that the ISIN responses were saved as a fixture.
- **Privacy, the main risk this phase:** grep every commit, fixture and log for an email address. Recorded SEC and OpenFIGI fixtures must hold no request headers. Confirm a request to a non-SEC host cannot carry the SEC contact (there is a test; read it).
- **Network rules:** only `http.py`, `providers/`, `sec/`, `figi.py` reach the network; rate limits per host as in build-spec.
- **Normalization:** recompute from the recorded filings that weights sum to exactly 100% for VOO, BND and VFFVX.
- **Bond grouping:** BND must produce bond groups, not thousands of rows; check Agency MBS, Foreign Government and Securitized appear, and mortgage pools carry the "Mortgage" label.
- **Fund-of-funds:** VFFVX resolves through its four children; the cash sweep is Cash and is not looked through; `data_as_of` differs per row.
- **Region rule:** Chubb, Linde, Medtronic, Trane, Accenture and Seagate become US. Direct stocks get real cap and style, not all "Blend".
- **Reconciliation:** every position still sums to its value in cents, including negative "Other/Derivatives" rows.
- **Coverage:** at least 90% of dollars are `lookthrough`, `proxy` or `manual`, not counting 401(k) funds without a proxy. Check what is left and why.
- **Schema:** Phase 2 tables were added to `0001_init.sql`; no upgrade migrations.
- **Cold start:** time a first run and a second run; the second should make no requests.
- **UI:** top names and overlap views, in a browser.

## How the Phase 1 and 1b reviews were done (reusable)
- Imported the four fixtures into a temporary database by calling `cli.make_context(tmp, FixedSalt(...), recorded.get)` and `import_file`, which avoids the OS keychain and live provider calls.
- Recomputed totals and reconciliation with plain SQL against that database.
- Probed snapshot rules with modified copies of the Wealthfront fixture (later, older, same-date, truncated).
- For 1b: copied `config/overrides.401k.example.yaml` to the temp data folder's `config/overrides.yaml`, then called `classifying.save_and_reclassify` directly to test saving, later statements and a bad entry.

## Open items carried forward
- **One company under two sizes or styles (found 2026-12-06).** 1,785 identifiers have rows with different sizes and 363 with different styles, because each row carries the size and style of the data it came from. Example on the samples: Taiwan Semiconductor, $13,085.98 in all, is $10,946.04 under Intl Equity, Unknown size, Blend (three funds) and $2,139.94 under Large (Blend, Value and Growth). The drill goes through size and style before the holding, so after 3.39 it is still four rows in four branches. Contributors at the asset-class level and Top names show the one total. A fix is one size and style per security, decided in the engine; not decided.
- **Git history:** the user's contact email is in commits 0.2 to 0.8 (`spike/sec_common.py`). The user will clean the history before any push. Do not rewrite it unasked.
- **Treasury-bill funds have bond type "Unknown"** and leveraged bond funds show a small "Other" slice at fund level. Look-through should fix both; check after Phase 2.
- **Six US-listed stocks show as international** (Chubb, Linde, Medtronic, Trane, Accenture, Seagate) and every direct stock is "Blend". Both are Phase 1 stopgaps; Phase 2 task 2.8 fixes them.
- **International funds:** untested. Phase 2 task 2.1 checks them first.
- **ISIN fallback:** the spike's "29 of 29" result was printed, not recorded. Task 2.1 records it.
- **SEC per-series filing lookup:** untested idea that would replace the CIK scan.
- **Fidelity brokerage export:** only the 401(k) layout has been seen.
- **Wells Fargo:** only cash and ETF sections have been seen.
- **Six 401(k) mappings are estimates:** the user should check them against the plan's fund fact sheets.
- **Container work** is in Phase 3 and not yet broken into tasks.
- **Scrub scripts:** the scripts that made the fixtures were in `/tmp/pxray-scrub/` and are not in the repo. They must be rewritten if a new sample needs scrubbing.
- **Rejecting a held snapshot:** its file is already `processed`, so dropping the same file again is skipped. Decide in 3.9 whether discard should let the file be imported again.
- **Bundle expiry (parked by the user, 2026-12-01):** from 2026-12-30 a first run refetches everything, and with no network look-through drops to zero. Proposed fix: a failed refresh keeps using stored data and marks it old, and bundled entries get a longer age limit.
- **Look-through share:** the builder reports 95.6% of fund dollars; the reviewer measured 84.8% across all funds including Alternatives and did not reproduce the builder's denominator.
- **Engine API has no login.** On a Python install any local program can call it, as it can already open the page. Decide before beta whether a token is needed.
- **Before alpha testers:** the release steps in tasks.md ("Release steps before testers"). The squash must be a new root commit, because the contact email is in early commits.
- **Bundle age:** the bundled lookups date from 2026-11-30 and pass 90 days about 2027-02-28. Rebuild the bundle before then (it needs a live run and the scrub of nothing personal, as in 3.10), or a first run refetches everything.
- **Phase 4** is not broken into tasks: targets and drift, account-type view, history, the MCP source adapter. The engine API is what the adapter and the agent will call.

## Not verified so far
- Phase 0: the timing and rate-limit figures, which exist only as the builder's notes.
- Phase 1 and 1b: the keychain salt on first run, live provider calls, and how the UI and the Classify screen look (the browser tests pass, but nobody has looked at them).
- Phase 3a: a needs-a-name file through sync (no fixture existed); the `reference` label and Top names on the full samples (probes ran with look-through off); a real keychain; Windows; any live call; a value-drop hold end to end.
- Phase 3b: any live call, so first-run time on a real network; Linux and Windows; the lock warning as rendered on the page; a person following the guide from nothing.
- Phase 3c-1: that each read endpoint returns what the old query did (the builder's tests only); a save's wait during a very large file; containers; Windows; any live call.
- Phase 3c-2: the guide's backup and restore steps (the builder ran them; the reviewer did not rerun them); each read endpoint against the old page beyond the total, look-through share and top names; any live call; Linux and Windows; power loss or the Docker VM dying.
- Phase 3d: the line as drawn on the page; aged data inside the container; whether a later run repairs positions left Unclassified by a failed first lookup; a new fund with nothing stored after one SEC 503; any live call. Estimate, not measured: once the bundle passes 90 days a first run refetches about 6,200 stock details, about 35 minutes at 0.34 s each.
