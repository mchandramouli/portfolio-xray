# Portfolio X-Ray: planned features

Not built. Nothing here is built from until it is broken into tasks in a new `docs/tasks.md`. When a feature is built, its design moves into [design.md](design.md) and leaves this file.

Order agreed with the user: Phase 5 below (2026-12-19), then MCP sources, then the agent (2026-12-07). The rest is unscheduled. The retirement projection (Monte Carlo) is built; it is in [design.md](design.md).

## 1. Phase 5: income projection, and additions to retirement plans
Stated by the user on 2026-12-09 and 2026-12-19. Nothing below is designed in detail; each open point is decided with the user, one at a time, before a task is written.

### 1a. Income projection
A view that answers: what income does this portfolio pay in a year, from dividends and interest, on current data?

- Dividends from stocks, ETFs and funds; interest from bonds and cash.
- Close, not exact. The user accepts that.
- The person gives the least possible: the app finds the rates itself.
- **Spike first:** where the rates come from. Not checked: the data provider (a dividend rate and yield per stock, a yield per fund) and the SEC fund filings already read (each bond's coupon and maturity). Run it on the sample holdings, outside the repo.
- Open: its place in the menu and its name ("Income Projection"); whether it follows the Portfolio filter; whether it feeds the retirement plan.

### 1b. Rename "Projection" to "Retirement Plans"
The menu link, so "Income Projection" can sit beside it. The first small task of the phase.

### 1c. 25th and 75th percentiles
Beside the 10th, the median and the 90th, for a person who does not want to plan on the worst case or on the median.

- The engine answers five percentiles by year.
- The chart gets an inner band, 25th to 75th.
- Open: the table. Five balance columns do not fit at 1024 wide (three already overflow by 2 px with a spouse).

### 1d. Compare plans
A link that opens a view where a person picks a few saved plans and sees them side by side: one plan per row.

- Columns asked for: until when the 10th percentile, the median and the 90th last; their balances; the return assumptions.
- Results are not stored, so each picked plan is run.
- "Lasts until" is not an engine answer today. It can be the first year that percentile's balance reaches zero.
- Open: where the link sits; which balance (at retirement, at the end); how many plans at once; whether the success rate and the stress test are columns.

## 2. MCP sources
Pull holdings from a brokerage's MCP server instead of a file.

- `HoldingsSource` already has `kind: "file" | "mcp" | "api"`; only file sources exist.
- Official Python `mcp` client, stdio or HTTP. Server versions pinned.
- **Simple servers:** YAML only, a tool name plus a field mapping, in `sources.yaml`.
- **Everything else** (text output, positions nested by account, pagination): a small adapter class per server.
- **Read-only:** each source has an explicit tool allowlist. A tool not on it is never called.
- Tokens and keys go in the secrets store.
- `portfolio sources test <id>` connects and previews the mapped positions.
- The import run pulls from configured sources after the inbox; a failed source does not block the others.
- Each account has one source that counts. A second source for the same account is refused unless the user switches it.

```yaml
sources:
  - id: example-broker        # illustrative
    kind: mcp
    transport: http
    url: https://mcp.example.com
    allowed_tools: [get_positions]
    tool: get_positions
    mapping:
      symbol: $.symbol
      quantity: $.quantity
      market_value: $.marketValue
      account_number: $.accountNumber
```

Broker MCP availability as of November 2026 (check again before starting):

| Broker | Official MCP | Route |
|---|---|---|
| Fidelity, Wealthscape | No | File, or an aggregator's read-only MCP |
| Wealthfront, Wells Fargo, Chase | Not confirmed | File, or an aggregator |
| Schwab, Robinhood, IBKR, Webull, Public, tastytrade, TradeStation, eToro | Yes | Direct |
| SnapTrade (aggregator) | Yes, read-only | One MCP for all linked brokers |

## 3. Agent
The pipeline stays deterministic. The agent handles what the pipeline cannot, and proposes; it does not apply.

| Agent task | Output |
|---|---|
| Unknown file layout | A proposed column map, or a draft plugin with a fixture test |
| PDF statement | Positions written to the generic CSV template |
| Unclassified security | A proposed override with its reasoning, saved as an estimate |
| New MCP server | A proposed tool allowlist and field mapping |
| Run report | A plain-language summary of what changed and what needs attention |

Guardrails:
- Proposals go to the review queue (the `agent_proposal` kind exists). Nothing is applied without approval.
- All numbers come from the pipeline and must pass the reconciliation check.
- LLM use is opt-in (`llm_enabled` exists in config and does nothing yet). Account numbers are masked before any content is sent.
- The agent calls the engine's API and uses the same read-only allowlists as an import.
- Revisit the one-container layout when this is built.

## Unscheduled
| Feature | Note |
|---|---|
| Targets and drift | Target weights in `targets.yaml`; a table and bar chart of actual against target |
| Account-type view | Allocation grouped by taxable, IRA, Roth, 401k. Today the type is a filter only |
| History | Allocation over time from stored snapshots. The snapshots and `rebuild` exist; no view does |
| One size and style per security | See [known-limits.md](known-limits.md) |
| A company-level identifier | Would join share classes and foreign listings into one row |
| Warnings back on the page | Old statement, mixed dates, cash not included, failed refresh |
| Drill by clicking the chart | Left for later by the user (2026-12-03) |
| Scheduled or on-drop import | `portfolio sync` can already be run by cron or an OS folder trigger; nothing in the app sets one up |
| A separate lookup-cache database | A possible later change, with the bundle |
| A token for the engine API | Decide before beta |
| More brokerages | Not a phase: a plugin file, a scrubbed sample and the contract tests, at any time |
| Retirement plans: more modes | Replaying actual market years in order from each historical year; drawing blocks of years; a tax model; an "other income" row; a rename of a saved plan |

## Ideas, not decided
Given by the user (2026-12-09, 2026-12-12). To be discussed and placed in a phase; not designed.

| Idea | Note |
|---|---|
| Spend classification | From card and bank statements: what is spent on what, feeding the withdrawal of a retirement plan. No double counting: a payment from the bank to a card is not spend; every card charge is. From the bank only direct payments, checks and cash count |
| Net worth tracker | Monthly, assets and liabilities, investment real estate included. What is needed is unknown |
| A connector to accounts (Plaid or like it) | Pulls data without a file. It conflicts with the promise that statements and numbers never leave the computer; the user is undecided |
| Principal brokerage | Waits for a sample file from the alpha tester |
