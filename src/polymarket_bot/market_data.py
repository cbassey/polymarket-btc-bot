from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx
import orjson
import websockets

from .config import Settings

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------


@dataclass
class OrderBookSnapshot:
    best_bid: float = 0.0
    best_ask: float = 1.0
    bid_size: float = 0.0
    ask_size: float = 0.0
    timestamp: float = field(default_factory=time.time)

    @property
    def midpoint(self) -> float:
        return (self.best_bid + self.best_ask) / 2.0

    @property
    def spread(self) -> float:
        return self.best_ask - self.best_bid


@dataclass
class MarketInfo:
    condition_id: str
    question: str
    token_id: str
    token_id_no: str
    slug: str


# ---------------------------------------------------------------------------
# Market discovery via Gamma API
# ---------------------------------------------------------------------------


async def discover_market(settings: Settings) -> MarketInfo:
    """Query the Gamma API and pick the most liquid market matching *keyword*."""
    url = f"{settings.gamma_api_url}/markets"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(
            url, params={"closed": "false", "active": "true", "limit": 100}
        )
        resp.raise_for_status()
        markets = resp.json()

    kw = settings.keyword.lower()
    matching = [
        m
        for m in markets
        if kw in m.get("question", "").lower() or kw in m.get("slug", "").lower()
    ]
    if not matching:
        raise ValueError(f"No active markets found matching '{settings.keyword}'")

    matching.sort(key=lambda m: float(m.get("volume", 0) or 0), reverse=True)
    market = matching[0]

    tokens = market.get("tokens", [])
    if not tokens:
        raise ValueError(f"Market has no tokens: {market.get('question')}")

    yes_tok = next((t for t in tokens if t.get("outcome") == "Yes"), tokens[0])
    no_tok = next(
        (t for t in tokens if t.get("outcome") == "No"),
        tokens[1] if len(tokens) > 1 else tokens[0],
    )

    return MarketInfo(
        condition_id=market.get("conditionId", market.get("id", "")),
        question=market["question"],
        token_id=yes_tok["token_id"],
        token_id_no=no_tok["token_id"],
        slug=market.get("slug", ""),
    )


# ---------------------------------------------------------------------------
# Live market-data feed (WebSocket primary, REST fallback)
# ---------------------------------------------------------------------------


class MarketDataFeed:
    """Streams order-book snapshots via WebSocket with REST polling fallback."""

    def __init__(self, token_id: str, settings: Settings) -> None:
        self.token_id = token_id
        self.settings = settings
        self.book = OrderBookSnapshot()
        self._running = False
        self._callbacks: list[Callable[[OrderBookSnapshot], Any]] = []
        self._ws_connected = False
        self._message_count = 0
        self._message_count_reset = time.time()

    # -- public API ----------------------------------------------------------

    def on_update(self, callback: Callable[[OrderBookSnapshot], Any]) -> None:
        self._callbacks.append(callback)

    @property
    def message_rate(self) -> float:
        elapsed = time.time() - self._message_count_reset
        return self._message_count / elapsed if elapsed > 0 else 0.0

    def reset_message_count(self) -> None:
        self._message_count = 0
        self._message_count_reset = time.time()

    async def start(self) -> None:
        self._running = True
        try:
            await self._connect_websocket()
        except Exception as exc:
            logger.warning("WebSocket failed (%s), falling back to REST polling", exc)
            await self._poll_rest()

    def stop(self) -> None:
        self._running = False

    async def fetch_book_once(self) -> OrderBookSnapshot:
        """One-shot REST fetch for the current book state."""
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                f"{self.settings.polymarket_host}/book",
                params={"token_id": self.token_id},
            )
            resp.raise_for_status()
            data = resp.json()
        return self._parse_rest_book(data)

    # -- WebSocket -----------------------------------------------------------

    async def _connect_websocket(self) -> None:
        url = self.settings.ws_url
        backoff = 1.0

        while self._running:
            try:
                async with websockets.connect(
                    url, ping_interval=20, ping_timeout=10, close_timeout=5
                ) as ws:
                    self._ws_connected = True
                    backoff = 1.0
                    logger.info("WebSocket connected to %s", url)

                    sub = orjson.dumps(
                        {
                            "type": "subscribe",
                            "channel": "book",
                            "assets_ids": [self.token_id],
                        }
                    )
                    await ws.send(sub)
                    logger.info("Subscribed to book channel for %s", self.token_id)

                    async for raw in ws:
                        if not self._running:
                            break
                        try:
                            self._process_ws_message(orjson.loads(raw))
                        except Exception as exc:
                            logger.debug("WS message parse error: %s", exc)

            except websockets.exceptions.ConnectionClosed:
                logger.warning("WebSocket closed, reconnecting in %.0fs", backoff)
            except Exception as exc:
                logger.warning("WebSocket error: %s, reconnecting in %.0fs", exc, backoff)

            self._ws_connected = False
            if self._running:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)

    def _process_ws_message(self, msg: dict) -> None:
        self._message_count += 1
        data = msg.get("data", msg)

        bids = data.get("bids", [])
        asks = data.get("asks", [])

        if bids:
            top = bids[0] if isinstance(bids[0], dict) else {"price": bids[0][0], "size": bids[0][1]}
            self.book.best_bid = float(top.get("price", top.get("p", 0)))
            self.book.bid_size = float(top.get("size", top.get("s", 0)))

        if asks:
            top = asks[0] if isinstance(asks[0], dict) else {"price": asks[0][0], "size": asks[0][1]}
            self.book.best_ask = float(top.get("price", top.get("p", 1)))
            self.book.ask_size = float(top.get("size", top.get("s", 0)))

        self.book.timestamp = time.time()
        self._notify()

    # -- REST fallback -------------------------------------------------------

    async def _poll_rest(self) -> None:
        logger.info("Starting REST polling for token %s", self.token_id)
        async with httpx.AsyncClient(timeout=10) as client:
            while self._running:
                try:
                    resp = await client.get(
                        f"{self.settings.polymarket_host}/book",
                        params={"token_id": self.token_id},
                    )
                    resp.raise_for_status()
                    self.book = self._parse_rest_book(resp.json())
                    self._message_count += 1
                    self._notify()
                except Exception as exc:
                    logger.warning("REST poll error: %s", exc)
                await asyncio.sleep(max(self.settings.tick_interval, 2.0))

    # -- helpers -------------------------------------------------------------

    @staticmethod
    def _parse_rest_book(data: dict) -> OrderBookSnapshot:
        book = OrderBookSnapshot()
        bids = data.get("bids", [])
        asks = data.get("asks", [])
        if bids:
            book.best_bid = float(bids[0].get("price", 0))
            book.bid_size = float(bids[0].get("size", 0))
        if asks:
            book.best_ask = float(asks[0].get("price", 1))
            book.ask_size = float(asks[0].get("size", 0))
        book.timestamp = time.time()
        return book

    def _notify(self) -> None:
        for cb in self._callbacks:
            try:
                cb(self.book)
            except Exception as exc:
                logger.error("Book-update callback error: %s", exc)
