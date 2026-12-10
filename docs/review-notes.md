# Review notes

Handoff between review sessions. The reviewer reads this first, then updates it at the end of each review. The builder does not need it.

## How the project is run
- A builder model (Sonnet) implements tasks from [tasks.md](tasks.md) and stops at each review point.
- A reviewer model (Fable) checks the work against [design-v2.md](design-v2.md) and [build-spec.md](build-spec.md), verifies claims independently, and amends the docs. The reviewer does not write product code unless asked.
- The user approves design changes before they are written.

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

## For the user guide (do not lose these)
- **Optional OpenFIGI key:** tell users that a free key from openfigi.com speeds up the first run, how to get one and where to put it, and that it ties their lookups (which securities, never amounts) to their OpenFIGI account.
- **First run is slower than later runs:** holdings not in the bundle are looked up once and then cached.
- **SEC contact email:** required for fund look-through, sent to the SEC only.
- **Keep the data folder backed up:** it holds the database and the account salt.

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

## Not verified so far
- Phase 0: the timing and rate-limit figures, which exist only as the builder's notes.
- Phase 1 and 1b: the keychain salt on first run, live provider calls, and how the UI and the Classify screen look (the browser tests pass, but nobody has looked at them).
- Phase 3a: a needs-a-name file through sync (no fixture existed); the `reference` label and Top names on the full samples (probes ran with look-through off); a real keychain; Windows; any live call; a value-drop hold end to end.
