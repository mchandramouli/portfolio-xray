# Portfolio X-Ray: planned features

Not built. Nothing here is built from until it is broken into tasks in a new `docs/tasks.md`. When a feature is built, its design moves into [design.md](design.md) and leaves this file.

Order agreed with the user (2026-12-07): the retirement projection, then MCP sources, then the agent. The rest is unscheduled.

## 1. Retirement projection (Monte Carlo)
A view that answers: with this portfolio and these withdrawals, how likely is the money to last?

Being built as Phase 4 (tasks 4.1 to 4.4 in [tasks.md](tasks.md)). Decided by the user on 2026-12-05 and 2026-12-15.

**Built (tasks 4.2, 4.3):** the method, the shipped data, the mix and the engine calls are in [design.md](design.md) ("Retirement projection"). Before beta: a written yes from Damodaran (see known-limits).

**Built (task 4.3):** the inputs, the sliders, the result and the left-out list are in [design.md](design.md) ("Retirement projection", "Web app") and [user-guide.md](user-guide.md).

**Money:** paths are floats, a written exception to the cents rule for the simulation only. The API still answers in integer cents.

**Scenarios (task 4.4, the user's idea of 2026-12-15):** a dropdown of historical stretches (Great Depression, the 1970s, the dot-com bust, 2008) applied as a block of actual years at an age the user picks, with the success rate shown with and without it.

Likely follow-ups, named by the user on 2026-12-15, not tasks yet:
- **Named plans.** The default is history. A person changes a retirement or Social Security age, a slider, or adds a scenario such as the Great Depression at 60, and saves it under a name; the last run stays the working copy. The scenario of task 4.4 is stored inside the plan so a named plan carries it.
- **Run on a named filter,** to leave out money that is not for retirement: a 529, an HSA, a brokerage account set aside for a child's college.

Possible later: a second mode that replays actual market years in order, starting from each historical year; drawing blocks of years instead of single years; a tax model; an "other income" row.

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
