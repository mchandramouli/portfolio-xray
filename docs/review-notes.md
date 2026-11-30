# Review notes

Handoff between review sessions. The reviewer reads this first, then updates it at the end of each review. The builder does not need it.

## How the project is run
- A builder model (Sonnet) implements tasks from [tasks.md](tasks.md) and stops at each review point.
- A reviewer model (Fable) checks the work against [design-v2.md](design-v2.md) and [build-spec.md](build-spec.md), verifies claims independently, and amends the docs. The reviewer does not write product code unless asked.
- The user approves design changes before they are written.

## State
| Date | Event |
|---|---|
| 2026-11-29 | Design v2, build spec and task list written. Four broker fixtures scrubbed and added |
| 2026-11-29 | Phase 0 (spike) built and reviewed. Findings accepted with corrections and written into the docs |
| 2026-11-29 | Phase 1 handed to the builder. Next: review after task 1.16 |

## Phase 1 review checklist
- **Tests and lint:** run them; do not trust the builder's report.
- **Fixture totals:** each parser must reproduce the numbers in its task's exit check (Fidelity $1,164,341.83 / 9 positions; Wealthscape $9,454,828.05 / 206 positions / 8 accounts; Wealthfront $134,965.02 / 99 positions from 193 lots; Wells Fargo $228,493.13 / 6 positions).
- **Reconciliation:** recompute independently that every position's exposure rows sum to its market value in cents, including negative values.
- **Snapshot rules:** full statement not delta, latest statement date wins, same-date replace, drop guard, "cash not included" for Wealthfront.
- **Nothing dropped:** unknown securities land in "Unclassified" at full value; non-ordinary and non-USD rows follow the design.
- **Unclassified share:** expected to be large (mutual funds with no provider category, all 401(k) plan funds). Check that it is explained in the coverage panel, not hidden.
- **Dependency rules:** network only in the allowed modules; SQL only in `db/repo.py` and `ui/queries.py`; plugins touch neither.
- **Privacy:** grep the diff and new fixtures for email addresses and real account identifiers; confirm nothing was pushed and no remote was added.
- **Money types:** integer cents in the database, `Decimal` in Python, no `float` on a money path.
- **Spike cleanup:** `spike/` and `tests/test_spike_*.py` deleted in 1.15; suite passes without the `spike` dependency group.
- **UI:** run it in a browser; drill down and back up; check skipped "Unknown" levels and the stale-selection fix.
- **Deviations:** read [deviations.md](deviations.md) and decide each one.

## Open items carried forward
- **Git history:** the user's contact email is in commits 0.2 to 0.8 (`spike/sec_common.py`). The user will clean the history before any push. Do not rewrite it unasked.
- **International funds:** untested. Phase 2 task 2.1 checks them first.
- **ISIN fallback:** the spike's "29 of 29" result was printed, not recorded. Task 2.1 records it.
- **SEC per-series filing lookup:** untested idea that would replace the CIK scan.
- **Fidelity brokerage export:** only the 401(k) layout has been seen.
- **Wells Fargo:** only cash and ETF sections have been seen.
- **Scrub scripts:** the scripts that made the fixtures were in `/tmp/pxray-scrub/` and are not in the repo. They must be rewritten if a new sample needs scrubbing.

## Not verified in the Phase 0 review
- The browser drill test and the timing and rate-limit figures, which exist only as the builder's notes.
