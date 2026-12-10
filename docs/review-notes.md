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
| 2026-11-30 | Phase 2 handed to the builder. Next: review after task 2.1 if it stops there, otherwise after 2.13 |

## Decisions so far
- **Treasury-bill and ultrashort funds are US Bonds**, not Cash. A bond fund's reported cash is counted as bonds. Only money market funds and bank sweeps are Cash.
- **Overrides have a status:** confirmed or estimate. Estimates are visible in the UI.
- **401(k) mappings:** `config/overrides.401k.example.yaml` covers the nine plan funds in the Fidelity sample. Three are confirmed, six are estimates from fund names.
- **Container:** no OS keychain is assumed; the salt falls back to an owner-only file in the data folder.
- **No database upgrades before beta** (user, 2026-11-30): the user's own testing and alpha testers delete and re-import. Upgrade migrations start at beta.
- **Phase 1b deviations** are accepted for now; revisit after alpha if users hit problems.
- **SEC contact:** the user put it in `data/config/config.yaml` (git-ignored) themselves. It must never appear in a prompt, code, fixture, log or commit.

## Phase 2 review checklist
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

## Not verified so far
- Phase 0: the timing and rate-limit figures, which exist only as the builder's notes.
- Phase 1 and 1b: the keychain salt on first run, live provider calls, and how the UI and the Classify screen look (the browser tests pass, but nobody has looked at them).
