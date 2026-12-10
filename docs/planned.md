# Portfolio X-Ray: planned features

Not built. Nothing here is built from until it is broken into tasks in a new `docs/tasks.md`. When a feature is built, its design moves into [design.md](design.md) and leaves this file.

Order agreed with the user (2026-12-07): the retirement projection, then MCP sources, then the agent. The rest is unscheduled.

## 1. Retirement projection (Monte Carlo)
A view that answers: with this portfolio and these withdrawals, how likely is the money to last?

Decided by the user (2026-12-05):
- **Method:** Monte Carlo, random yearly draws.
- **Withdrawal modes:** Y dollars a year, inflation-adjusted; or X% of the starting balance, then inflation-adjusted. Percent of the current balance each year was not chosen.
- **Return assumptions:** sliders in the left nav.
- **On the page:** current age and retirement year for self and spouse; withdrawal mode and value; Social Security income and start age.
- **Volatility and correlations:** shipped as numbers computed once from history. Not computed in the app.
- **Before retirement:** an "annual savings until retirement" input, zero allowed, which stops when the first person retires. Withdrawals start then. X% is of the balance in that year, not today's.

Proposed by the reviewer, not yet answered:
- Simulate in real (after-inflation) terms, so no inflation model is needed.
- Return sliders per asset class (stocks, bonds, cash), blended by the user's actual mix.
- Volatility editable under an "Advanced" fold.
- Inputs saved in a file in the data folder.
- Paths use floats: a written exception to the cents rule, for the simulation only.
- No taxes in the first version.

Open decisions:
- The horizon, as "plan to age".
- How Alternatives, Private Equity and Unclassified are treated.
- Taxes.
- One Social Security income or two.
- The source for the shipped numbers. It needs a short spike on a long-history source and its terms; not checked.

Possible later: a second mode that replays actual market years in order, starting from each historical year.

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
