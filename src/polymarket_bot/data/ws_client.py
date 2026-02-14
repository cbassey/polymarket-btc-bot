from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

import orjson
import websockets

from polymarket_bot.config import Settings
from polymarket_bot.data.rest_client import OrderBookSnapshot

logger = logging.getLogger(__name__)


class WebSocketClient:
    """Connects to the Polymarket CLOB WebSocket and streams book updates."""

    def __init__(self, token_id: str, settings: Settings) -> None:
        self.token_id = token_id
        self.settings = settings
        self.book = OrderBookSnapshot()
        self._running = False
        self._connected = False
        self._callbacks: list[Callable[[OrderBookSnapshot], Any]] = []
        self._message_count = 0
        self._message_count_reset = time.time()

    def on_update(self, cb: Callable[[OrderBookSnapshot], Any]) -> None:
        self._callbacks.append(cb)

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def message_rate(self) -> float:
        elapsed = time.time() - self._message_count_reset
        return self._message_count / elapsed if elapsed > 0 else 0.0

    def reset_message_count(self) -> None:
        self._message_count = 0
        self._message_count_reset = time.time()

    async def start(self) -> None:
        self._running = True
        backoff = 1.0

        while self._running:
            try:
                async with websockets.connect(
                    self.settings.ws_url,
                    ping_interval=20,
                    ping_timeout=10,
                    close_timeout=5,
                ) as ws:
                    self._connected = True
                    backoff = 1.0
                    logger.info("WebSocket connected to %s", self.settings.ws_url)

                    sub = orjson.dumps({
                        "type": "subscribe",
                        "channel": "book",
                        "assets_ids": [self.token_id],
                    })
                    await ws.send(sub)
                    logger.info("Subscribed to book channel for %s", self.token_id)

                    async for raw in ws:
                        if not self._running:
                            break
                        try:
                            self._process(orjson.loads(raw))
                        except Exception as exc:
                            logger.debug("WS parse error: %s", exc)

            except websockets.exceptions.ConnectionClosed:
                logger.warning("WebSocket closed, reconnecting in %.0fs", backoff)
            except Exception as exc:
                logger.warning("WebSocket error: %s, reconnecting in %.0fs", exc, backoff)

            self._connected = False
            if self._running:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)

    def stop(self) -> None:
        self._running = False

    def _process(self, msg: dict) -> None:
        self._message_count += 1
        data = msg.get("data", msg)

        bids = data.get("bids", [])
        asks = data.get("asks", [])

        if bids:
            raw = bids[0]
            top = raw if isinstance(raw, dict) else {"price": raw[0], "size": raw[1]}
            self.book.best_bid = float(top.get("price", top.get("p", 0)))
            self.book.bid_size = float(top.get("size", top.get("s", 0)))

        if asks:
            raw = asks[0]
            top = raw if isinstance(raw, dict) else {"price": raw[0], "size": raw[1]}
            self.book.best_ask = float(top.get("price", top.get("p", 1)))
            self.book.ask_size = float(top.get("size", top.get("s", 0)))

        self.book.timestamp = time.time()
        self._notify()

    def _notify(self) -> None:
        for cb in self._callbacks:
            try:
                cb(self.book)
            except Exception as exc:
                logger.error("WS callback error: %s", exc)
