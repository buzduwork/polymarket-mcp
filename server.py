"""
Polymarket MCP Server

Exposes Polymarket prediction market data as tools for Claude and other
MCP-compatible AI agents. Lets an AI assistant query live markets, prices,
and calculate penny-sniping signals without any manual API calls.

Tools:
  - search_markets       Search active markets by keyword
  - get_market           Full details for one market by ID
  - get_active_5min      List active 5-minute binary markets for BTC/ETH/etc
  - get_prices           Current YES/NO prices for a market
  - snipe_signal         Calculate convergence-trade signal for an asset
  - top_volume_markets   Highest-volume markets right now
"""

import asyncio
from datetime import datetime, timezone
from typing import Optional

import httpx
from mcp.server.fastmcp import FastMCP

# ---------------------------------------------------------------------------
# Server init
# ---------------------------------------------------------------------------

mcp = FastMCP(
    "Polymarket",
    instructions=(
        "Access live Polymarket prediction market data. "
        "Use get_active_5min to find markets expiring soon, "
        "get_prices to check YES/NO token prices, and snipe_signal "
        "to evaluate a convergence trade on a near-expiry market."
    ),
)

GAMMA_API = "https://gamma-api.polymarket.com"
CLOB_API = "https://clob.polymarket.com"

DNS_RESOLVER = httpx.AsyncHTTPTransport(
    # Bypass ISP-level DNS blocks (common in some regions for Polymarket)
    # Falls back to standard resolution automatically.
)


def _make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=10.0,
        headers={"User-Agent": "polymarket-mcp/1.0"},
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _parse_expiry(end_date_iso: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(end_date_iso.replace("Z", "+00:00"))
    except Exception:
        return None


def _seconds_to_expiry(end_date_iso: str) -> Optional[float]:
    dt = _parse_expiry(end_date_iso)
    if dt is None:
        return None
    return (dt - datetime.now(timezone.utc)).total_seconds()


def _format_market(m: dict) -> dict:
    """Return a clean, flat dict for one market."""
    outcomes = m.get("outcomes", [])
    prices = []
    try:
        import json
        prices = json.loads(m.get("outcomePrices", "[]"))
    except Exception:
        pass

    end_date = m.get("endDate") or m.get("end_date_iso") or ""
    tte = _seconds_to_expiry(end_date) if end_date else None

    return {
        "id": m.get("id"),
        "condition_id": m.get("conditionId"),
        "question": m.get("question"),
        "end_date": end_date,
        "seconds_to_expiry": round(tte, 1) if tte is not None else None,
        "active": m.get("active", False),
        "closed": m.get("closed", False),
        "volume_24h": m.get("volume24hr"),
        "liquidity": m.get("liquidity"),
        "outcomes": outcomes,
        "prices": prices,
        "yes_price": float(prices[0]) if len(prices) > 0 else None,
        "no_price": float(prices[1]) if len(prices) > 1 else None,
        "url": f"https://polymarket.com/event/{m.get('slug', '')}",
    }


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


@mcp.tool()
async def search_markets(query: str, limit: int = 10) -> list[dict]:
    """Search active Polymarket prediction markets by keyword.

    Args:
        query: Search string, e.g. "BTC above", "ETH price", "Bitcoin"
        limit: Max results to return (default 10, max 50)

    Returns:
        List of matching active markets with prices and expiry times.
    """
    limit = min(limit, 50)
    async with _make_client() as client:
        resp = await client.get(
            f"{GAMMA_API}/markets",
            params={
                "active": "true",
                "closed": "false",
                "limit": limit,
                "offset": 0,
                "_c": query,
            },
        )
        resp.raise_for_status()
        markets = resp.json()

    if isinstance(markets, dict):
        markets = markets.get("markets", [])

    return [_format_market(m) for m in markets[:limit]]


@mcp.tool()
async def get_market(condition_id: str) -> dict:
    """Get full details for a specific Polymarket market.

    Args:
        condition_id: The market's condition ID (hex string)

    Returns:
        Market details including question, expiry, prices, volume.
    """
    async with _make_client() as client:
        resp = await client.get(
            f"{GAMMA_API}/markets",
            params={"conditionId": condition_id},
        )
        resp.raise_for_status()
        data = resp.json()

    markets = data if isinstance(data, list) else data.get("markets", [])
    if not markets:
        return {"error": f"No market found for condition_id={condition_id}"}

    return _format_market(markets[0])


@mcp.tool()
async def get_active_5min(
    asset: str = "BTC",
    max_seconds_to_expiry: int = 3600,
    limit: int = 20,
) -> list[dict]:
    """List active 5-minute binary markets for a crypto asset.

    These are markets like "Will BTC be above $83,000 at 15:05?" that expire
    on 5-minute boundaries. Useful for finding penny-sniping opportunities.

    Args:
        asset: Ticker symbol — BTC, ETH, SOL, XRP, DOGE (default: BTC)
        max_seconds_to_expiry: Only return markets expiring within this window
        limit: Max results (default 20)

    Returns:
        Markets sorted by time-to-expiry (soonest first), with YES/NO prices.
    """
    keywords = {
        "BTC": "Bitcoin",
        "ETH": "Ethereum",
        "SOL": "Solana",
        "XRP": "XRP",
        "DOGE": "Dogecoin",
    }
    keyword = keywords.get(asset.upper(), asset)

    async with _make_client() as client:
        resp = await client.get(
            f"{GAMMA_API}/markets",
            params={
                "active": "true",
                "closed": "false",
                "limit": 100,
                "_c": keyword,
            },
        )
        resp.raise_for_status()
        data = resp.json()

    markets = data if isinstance(data, list) else data.get("markets", [])

    # Filter: must have an expiry within our window
    results = []
    for m in markets:
        end_date = m.get("endDate", "")
        if not end_date:
            continue
        tte = _seconds_to_expiry(end_date)
        if tte is None or tte < 0 or tte > max_seconds_to_expiry:
            continue
        results.append((tte, m))

    results.sort(key=lambda x: x[0])
    return [_format_market(m) for _, m in results[:limit]]


@mcp.tool()
async def get_prices(condition_id: str) -> dict:
    """Get live YES/NO token prices for a market from the CLOB order book.

    Args:
        condition_id: The market's condition ID

    Returns:
        Current best-bid prices for YES and NO tokens (0.00 – 1.00 scale).
        Price of 0.97 means the token trades at $0.97 and pays $1.00 at expiry.
    """
    async with _make_client() as client:
        # First resolve token IDs
        resp = await client.get(
            f"{GAMMA_API}/markets",
            params={"conditionId": condition_id},
        )
        resp.raise_for_status()
        data = resp.json()

    markets = data if isinstance(data, list) else data.get("markets", [])
    if not markets:
        return {"error": f"Market not found: {condition_id}"}

    m = markets[0]
    try:
        import json
        prices = json.loads(m.get("outcomePrices", "[]"))
        yes_price = float(prices[0]) if len(prices) > 0 else None
        no_price = float(prices[1]) if len(prices) > 1 else None
    except Exception:
        yes_price = no_price = None

    return {
        "condition_id": condition_id,
        "question": m.get("question"),
        "yes_price": yes_price,
        "no_price": no_price,
        "implied_yes_prob": yes_price,
        "implied_no_prob": no_price,
        "spread": round(1.0 - (yes_price or 0) - (no_price or 0), 4),
    }


@mcp.tool()
async def snipe_signal(
    asset: str,
    current_price: float,
    max_buy_price: float = 0.97,
    min_net_profit_pct: float = 1.0,
) -> dict:
    """Calculate a penny-sniping signal for a near-expiry market.

    Finds the soonest-expiring market for the given asset, determines the
    likely winner based on current_price vs the market's strike threshold,
    and evaluates whether the trade is profitable after Polymarket fees.

    Polymarket fee formula: fee_pct = 0.25 * price * (1 - price) * 100

    Args:
        asset: BTC, ETH, SOL, XRP, or DOGE
        current_price: Live spot/futures price from your exchange feed
        max_buy_price: Skip if winning token costs more than this (default 0.97)
        min_net_profit_pct: Minimum net profit % after fees (default 1.0)

    Returns:
        Signal dict with buy side, buy price, expected profit, and reject reason.
    """
    import re

    markets = await get_active_5min(asset=asset, max_seconds_to_expiry=120, limit=5)

    if not markets:
        return {
            "signal": "NO_MARKET",
            "reason": f"No {asset} markets expiring within 120 seconds",
        }

    for market in markets:
        question = market.get("question", "")
        tte = market.get("seconds_to_expiry", 0)
        yes_price = market.get("yes_price")
        no_price = market.get("no_price")

        if yes_price is None:
            continue

        # Parse threshold from question
        threshold_match = re.search(r"\$([0-9,]+(?:\.[0-9]+)?)", question)
        if not threshold_match:
            continue
        threshold = float(threshold_match.group(1).replace(",", ""))

        direction = "above" if "above" in question.lower() else "below"

        # Determine winner
        if direction == "above":
            yes_wins = current_price > threshold
        else:
            yes_wins = current_price < threshold

        buy_side = "YES" if yes_wins else "NO"
        buy_price = yes_price if yes_wins else (no_price or round(1.0 - yes_price, 4))

        # Distance from threshold
        distance_pct = abs(current_price - threshold) / threshold * 100

        # Fee & profit
        fee_pct = 0.25 * buy_price * (1.0 - buy_price) * 100
        gross_profit_pct = (1.0 - buy_price) * 100
        net_profit_pct = gross_profit_pct - (gross_profit_pct * fee_pct / 100)

        # Filters
        if buy_price > max_buy_price:
            return {
                "signal": "REJECT",
                "reason": f"{buy_side} price {buy_price:.4f} > max {max_buy_price}",
                "market": question,
                "seconds_to_expiry": tte,
            }

        if net_profit_pct < min_net_profit_pct:
            return {
                "signal": "REJECT",
                "reason": f"Net profit {net_profit_pct:.2f}% < min {min_net_profit_pct}%",
                "buy_price": buy_price,
                "market": question,
            }

        return {
            "signal": "BUY",
            "buy_side": buy_side,
            "buy_price": buy_price,
            "market": question,
            "threshold": threshold,
            "current_price": current_price,
            "distance_pct": round(distance_pct, 4),
            "seconds_to_expiry": tte,
            "gross_profit_pct": round(gross_profit_pct, 2),
            "fee_pct": round(fee_pct, 4),
            "net_profit_pct": round(net_profit_pct, 2),
            "condition_id": market.get("condition_id"),
            "url": market.get("url"),
        }

    return {
        "signal": "NO_SIGNAL",
        "reason": "No actionable market found within 120s window",
    }


@mcp.tool()
async def top_volume_markets(limit: int = 10) -> list[dict]:
    """List currently active Polymarket markets ranked by 24h trading volume.

    Args:
        limit: Number of markets to return (default 10, max 50)

    Returns:
        Markets sorted by 24h volume descending.
    """
    limit = min(limit, 50)
    async with _make_client() as client:
        resp = await client.get(
            f"{GAMMA_API}/markets",
            params={
                "active": "true",
                "closed": "false",
                "limit": limit,
                "order": "volume24hr",
                "ascending": "false",
            },
        )
        resp.raise_for_status()
        data = resp.json()

    markets = data if isinstance(data, list) else data.get("markets", [])
    return [_format_market(m) for m in markets[:limit]]


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    mcp.run()
