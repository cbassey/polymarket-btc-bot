from __future__ import annotations

import logging

import httpx

from polymarket_bot.config import Settings
from polymarket_bot.markets.selectors import MarketInfo, select_best_match

logger = logging.getLogger(__name__)


async def discover_market(settings: Settings) -> MarketInfo:
    """Query the Gamma API and return the best market matching *keyword*."""
    url = f"{settings.gamma_api_url}/markets"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(
            url, params={"closed": "false", "active": "true", "limit": 100}
        )
        resp.raise_for_status()
        markets = resp.json()

    return select_best_match(markets, settings.keyword)
