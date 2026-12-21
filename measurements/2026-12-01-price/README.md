# Price comparison, run again — 2026-12-01

The same task as [the October measurement](../2026-10-19-head-to-head/README.md), run once more. **A small test: 3 runs and 9 rows per arm.**
[한국어](README.ko.md) · Raw record: [`price_claude_code_1201.json`](price_claude_code_1201.json)

**Task:** find one product (Logitech MX Master 3S, Galaxy Buds3 Pro, Nintendo Switch 2) on Danawa, 11st and Gmarket, one row per shop.
Claude Code (`claude-sonnet-5`) drove all four arms. Cost is Claude API cost only.

| Arm | Whole rows | Claude cost | Per whole row | Median time |
|---|---|---|---|---|
| Claude Code alone (web fetch and search) | 4 of 9 | $1.58 | $0.40 | 92 s |
| Claude Code + Playwright MCP | 7 of 9 | $2.18 | $0.31 | 121 s |
| Claude Code hands the whole task to Sonjari | 8 of 9 | $1.25 | $0.16 | 269 s |
| Claude Code + all Sonjari tools | 8 of 9 | $1.65 | $0.21 | 317 s |

A row is **whole** only when the URL is that shop's product page and the value is in the text that arm actually read. Whether the item is new is not graded.

## What counts against Sonjari

- **Two of the 8 handoff rows are not new products.** For the Buds3 Pro it picked an "off-box" item on 11st and a used one on Gmarket. The answer said so.
  The task did not say "new only". Without those two rows it is 6 of 9, $0.21 per row. The all-tools arm picked the same used item on Gmarket.
- **It was not cheaper every time.** Nintendo Switch 2: $0.31 for Claude alone, $0.41 for the handoff, $1.05 with all Sonjari tools.
- **With all Sonjari tools the total cost was higher than Claude alone.**
- **It is slow.** Median time is about 3 times Claude alone.
- The grader was fixed once that day. One run changed (Switch, all Sonjari tools, 0 to 2 rows). The first verdicts are in the raw record too.
- The record does not name the model Sonjari used. It was before the switch to Qwen4.
- One day, one PC, one run each. October's "cheaper in 9 of 9 runs" did not repeat here.
