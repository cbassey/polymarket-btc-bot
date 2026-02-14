from __future__ import annotations

import logging

import httpx

from polymarket_bot.config import Settings
from polymarket_bot.markets.selectors import MarketInfo, select_best_match

logger = logging.getLogger(__name__)


async def discover_market(settings: Settings) -> MarketInfo:
    """Query the Gamma API and return the best market matching *keyword*.

    Strategy:
    1. Fetch events tagged 'crypto' (contains most BTC markets).
    2. Also fetch recent markets from /markets endpoint.
    3. Normalise token IDs (events use clobTokenIds, markets use tokens).
    4. Pick the most liquid active match.
    """
    async with httpx.AsyncClient(timeout=30) as client:
        all_markets: list[dict] = []

        # 1) Events endpoint (best source for crypto/btc)
        for tag in ("crypto", "Crypto"):
            resp = await client.get(
                f"{settings.gamma_api_url}/events",
                params={"closed": "false", "limit": 50, "tag": tag},
            )
            resp.raise_for_status()
            for event in resp.json():
                for m in event.get("markets", []):
                    _normalise_tokens(m)
                    all_markets.append(m)

        # 2) Markets endpoint (broader, may duplicate)
        for offset in (0, 100, 200):
            resp = await client.get(
                f"{settings.gamma_api_url}/markets",
                params={
                    "closed": "false",
                    "active": "true",
                    "limit": 100,
                    "offset": offset,
                },
            )
            resp.raise_for_status()
            page = resp.json()
            if not page:
                break
            for m in page:
                _normalise_tokens(m)
            all_markets.extend(page)
            if len(page) < 100:
                break

    # Deduplicate by conditionId
    seen: set[str] = set()
    unique: list[dict] = []
    for m in all_markets:
        cid = m.get("conditionId", m.get("id", ""))
        if cid and cid not in seen:
            seen.add(cid)
            unique.append(m)

    logger.info("Fetched %d unique markets from Gamma API", len(unique))
    return select_best_match(unique, settings.keyword)


def _normalise_tokens(market: dict) -> None:
    """Ensure *market* has a ``tokens`` list.

    The ``/events`` endpoint stores token IDs in ``clobTokenIds`` (a flat
    list of strings) while ``/markets`` uses ``tokens`` (list of dicts with
    ``token_id`` and ``outcome`` keys).  This helper back-fills ``tokens``
    from ``clobTokenIds`` when needed.
    """
    if market.get("tokens"):
        return
    import json as _json

    raw = market.get("clobTokenIds", [])
    clob_ids = _json.loads(raw) if isinstance(raw, str) else raw
    if not clob_ids:
        return
    tokens = []
    outcomes = ["Yes", "No"]
    for i, tid in enumerate(clob_ids):
        tokens.append({"token_id": tid, "outcome": outcomes[i] if i < 2 else f"Outcome{i}"})
    market["tokens"] = tokens
