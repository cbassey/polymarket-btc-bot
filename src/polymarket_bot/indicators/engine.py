from __future__ import annotations

from collections import deque

from polymarket_bot.data.rest_client import OrderBookSnapshot
from polymarket_bot.indicators.microstructure import (
    imbalance as _imbalance,
)
from polymarket_bot.indicators.microstructure import (
    midpoint as _midpoint,
)
from polymarket_bot.indicators.microstructure import (
    spread as _spread,
)
from polymarket_bot.indicators.momentum import compute_momentum
from polymarket_bot.indicators.volume import volume_proxy


class IndicatorEngine:
    """Aggregates all microstructure indicators into a single update cycle."""

    def __init__(self, momentum_window: int = 30) -> None:
        self.momentum_window = momentum_window
        self._prices: deque[tuple[float, float]] = deque(maxlen=500)
        self._best_bid: float = 0.0
        self._best_ask: float = 1.0
        self._bid_size: float = 0.0
        self._ask_size: float = 0.0
        self._message_rate: float = 0.0

    def update(self, book: OrderBookSnapshot, message_rate: float = 0.0) -> None:
        self._best_bid = book.best_bid
        self._best_ask = book.best_ask
        self._bid_size = book.bid_size
        self._ask_size = book.ask_size
        self._message_rate = message_rate
        self._prices.append((book.timestamp, book.midpoint))

    @property
    def spread(self) -> float:
        return _spread(self._best_bid, self._best_ask)

    @property
    def midpoint(self) -> float:
        return _midpoint(self._best_bid, self._best_ask)

    @property
    def imbalance(self) -> float:
        return _imbalance(self._bid_size, self._ask_size)

    @property
    def momentum(self) -> float:
        return compute_momentum(self._prices, self.momentum_window)

    @property
    def volume_proxy(self) -> float:
        return volume_proxy(self._message_rate)

    def snapshot(self) -> dict[str, float]:
        return {
            "spread": round(self.spread, 6),
            "midpoint": round(self.midpoint, 6),
            "imbalance": round(self.imbalance, 4),
            "momentum": round(self.momentum, 6),
            "volume_proxy": round(self.volume_proxy, 2),
            "best_bid": self._best_bid,
            "best_ask": self._best_ask,
        }
