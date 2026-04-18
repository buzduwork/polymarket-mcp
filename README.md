# Polymarket MCP Server

An [MCP (Model Context Protocol)](https://modelcontextprotocol.io) server that gives Claude and other AI agents live access to Polymarket prediction market data.

Ask Claude things like:

> *"What are the most active BTC markets right now?"*
> *"Is there a sniping opportunity on ETH expiring in the next 2 minutes at current price $2,450?"*
> *"What's the current YES price for market 0xabc...?"*

No API keys required — uses Polymarket's public Gamma API.

## Tools

| Tool | Description |
|------|-------------|
| `search_markets` | Search active markets by keyword |
| `get_market` | Full details for one market by condition ID |
| `get_active_5min` | BTC/ETH/SOL/XRP/DOGE markets expiring soon (sorted by TTL) |
| `get_prices` | Live YES/NO prices from the order book |
| `snipe_signal` | Calculate penny-sniping signal given live asset price |
| `top_volume_markets` | Highest 24h volume markets right now |

## Setup

### 1. Install

```bash
pip install mcp[cli] httpx
```

### 2. Add to Claude Desktop

Edit `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) or
`%APPDATA%\Claude\claude_desktop_config.json` (Windows):

```json
{
  "mcpServers": {
    "polymarket": {
      "command": "python",
      "args": ["/absolute/path/to/polymarket-mcp/server.py"]
    }
  }
}
```

Restart Claude Desktop. You'll see a 🔌 icon confirming the server is connected.

### 3. Use with Claude Code

```bash
claude mcp add polymarket python /absolute/path/to/server.py
```

### 4. Run standalone (for testing)

```bash
mcp dev server.py
```

This opens the MCP Inspector in your browser where you can call any tool directly.

## Example conversations

**Find a trade:**
```
You: BTC is at $84,200. Any sniping opportunities?

Claude: [calls snipe_signal(asset="BTC", current_price=84200)]
        Found: "Will BTC be above $84,000 at 15:05?"
        → BUY YES at $0.94 | Net profit 5.8% | 38s to expiry
```

**Market research:**
```
You: What are the top 5 crypto markets by volume today?

Claude: [calls top_volume_markets(limit=5)]
        1. Will BTC hit $90k this week?  — $2.1M volume
        2. Will ETH reach $3,000?        — $890K volume
        ...
```

**Price check:**
```
You: What's the current YES price for condition ID 0x1234...?

Claude: [calls get_prices("0x1234...")]
        YES: $0.73  |  NO: $0.27  |  Spread: $0.00
```

## How the snipe signal works

For a given asset and live price, `snipe_signal`:

1. Fetches markets expiring within 120 seconds
2. Parses the strike threshold from the market question (e.g. `$83,000`)
3. Compares live price to threshold → determines winner (YES or NO)
4. Applies Polymarket taker fee formula: `fee_pct = 0.25 × price × (1 − price) × 100`
5. Returns BUY signal if `net_profit_pct ≥ min_net_profit_pct` and `buy_price ≤ max_buy_price`

For full automated execution, see [prediction-market-bot](https://github.com/buzduwork/prediction-market-bot).

## Requirements

- Python 3.11+
- `mcp[cli]` — Anthropic's MCP SDK
- `httpx` — async HTTP client

## License

MIT
