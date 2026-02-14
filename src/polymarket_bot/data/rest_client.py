from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from polymarket_bot.config import Settings

logger = logging.getLogger(__name__)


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


class RestClient:
    """Polls the CLOB REST API for order-book snapshots."""

    def __init__(self, token_id: str, settings: Settings) -> None:
        self.token_id = token_id
        self.settings = settings
        self.book = OrderBookSnapshot()
        self._running = False
        self._callbacks: list[Callable[[OrderBookSnapshot], Any]] = []
        self._message_count = 0
        self._message_count_reset = time.time()

    def on_update(self, cb: Callable[[OrderBookSnapshot], Any]) -> None:
        self._callbacks.append(cb)

    @property
    def message_rate(self) -> float:
        elapsed = time.time() - self._message_count_reset
        return self._message_count / elapsed if elapsed > 0 else 0.0

    async def start(self) -> None:
        self._running = True
        logger.info("Starting REST polling for token %s", self.token_id)

        async with httpx.AsyncClient(timeout=10) as client:
            while self._running:
                try:
                    resp = await client.get(
                        f"{self.settings.polymarket_host}/book",
                        params={"token_id": self.token_id},
                    )
                    resp.raise_for_status()
                    self.book = self._parse(resp.json())
                    self._message_count += 1
                    self._notify()
                except Exception as exc:
                    logger.warning("REST poll error: %s", exc)
                await asyncio.sleep(max(self.settings.tick_interval, 2.0))

    def stop(self) -> None:
        self._running = False

    async def fetch_once(self) -> OrderBookSnapshot:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                f"{self.settings.polymarket_host}/book",
                params={"token_id": self.token_id},
            )
            resp.raise_for_status()
            return self._parse(resp.json())

    @staticmethod
    def _parse(data: dict) -> OrderBookSnapshot:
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
                logger.error("REST callback error: %s", exc)
