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
| 2026-11-30 | Phase 1 built and reviewed. Passed. 12 deviations accepted. Two bugs and one unlogged departure became Phase 1b tasks |
| 2026-11-30 | Phase 1b written and handed to the builder. Next: review after task 1b.7 |

## Decisions made in the Phase 1 review
- **Treasury-bill and ultrashort funds are US Bonds**, not Cash. A bond fund's reported cash is counted as bonds. Only money market funds and bank sweeps are Cash.
- **Overrides have a status:** confirmed or estimate. Estimates are visible in the UI.
- **401(k) mappings:** `config/overrides.401k.example.yaml` covers the nine plan funds in the Fidelity sample. Three are confirmed, six are estimates from fund names.
- **Container:** no OS keychain is assumed; the salt falls back to an owner-only file in the data folder.
- **No database upgrades before beta** (user, 2026-11-30): the user's own testing and alpha testers delete and re-import. Upgrade migrations start at beta.

## Phase 1b review checklist
- **Tests and lint:** run them; do not trust the builder's report.
- **Bond funds:** `SGOV`, `GBIL`, `FTSM` are 100% US Bonds / Short; an equity fund's cash and `WMPXX` are still Cash. Check no bond fund now shows a Cash slice.
- **Stale review items:** repeat the same-date replacement probe and confirm no open item points at a missing snapshot or position.
- **Raw rows:** read stored rows for each plugin; confirm every source column is there, the account number is masked, and no account or plan name is stored.
- **Schema:** changes are made in `0001_init.sql` in place. Confirm no upgrade migration or compatibility code was added.
- **Example overrides:** with the 401(k) file, eight of nine Fidelity funds classify; totals still reconcile; estimated dollars are shown.
- **Classify screen:** in a browser, classify a holding, check it moves at once, import a later statement and check it stays classified. Confirm a hand-written entry survives a save and the file is written atomically.
- **Write paths:** the UI writes only through `importer.py`, `review.py` and the overrides file.
- **Privacy:** grep the diff and new fixtures for email addresses and real account identifiers; confirm nothing was pushed and no remote was added.

## How the Phase 1 review was done (reusable)
- Imported the four fixtures into a temporary database by calling `cli.make_context(tmp, FixedSalt(...), recorded.get)` and `import_file`, which avoids the OS keychain and live provider calls.
- Recomputed totals and reconciliation with plain SQL against that database.
- Probed snapshot rules with modified copies of the Wealthfront fixture (later, older, same-date, truncated).

## Open items carried forward
- **Git history:** the user's contact email is in commits 0.2 to 0.8 (`spike/sec_common.py`). The user will clean the history before any push. Do not rewrite it unasked.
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
- Phase 1: the keychain salt on first run, live provider calls, and how the UI looks (the browser test passes, but nobody has looked at it).
