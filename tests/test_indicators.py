import time
from collections import deque

from polymarket_bot.data.rest_client import OrderBookSnapshot
from polymarket_bot.indicators.engine import IndicatorEngine
from polymarket_bot.indicators.microstructure import imbalance, midpoint, spread
from polymarket_bot.indicators.momentum import compute_momentum


# ── pure functions ─────────────────────────────────────────────────────────


class TestSpread:
    def test_basic(self):
        assert abs(spread(0.45, 0.55) - 0.10) < 1e-9

    def test_zero(self):
        assert spread(0.5, 0.5) == 0.0


class TestMidpoint:
    def test_basic(self):
        assert midpoint(0.40, 0.60) == 0.50


class TestImbalance:
    def test_balanced(self):
        assert imbalance(100, 100) == 0.0

    def test_bid_heavy(self):
        result = imbalance(150, 50)
        assert abs(result - 0.5) < 1e-9

    def test_ask_heavy(self):
        result = imbalance(50, 150)
        assert abs(result - (-0.5)) < 1e-9

    def test_zero_sizes(self):
        assert imbalance(0, 0) == 0.0


# ── momentum ───────────────────────────────────────────────────────────────


class TestMomentum:
    def test_positive(self):
        prices: deque[tuple[float, float]] = deque()
        prices.append((time.time() - 10, 0.50))
        prices.append((time.time(), 0.52))
        assert compute_momentum(prices, window=5) > 0

    def test_negative(self):
        prices: deque[tuple[float, float]] = deque()
        prices.append((time.time() - 10, 0.52))
        prices.append((time.time(), 0.50))
        assert compute_momentum(prices, window=5) < 0

    def test_flat(self):
        prices: deque[tuple[float, float]] = deque()
        prices.append((time.time() - 10, 0.50))
        prices.append((time.time(), 0.50))
        assert compute_momentum(prices, window=5) == 0.0

    def test_insufficient_data(self):
        prices: deque[tuple[float, float]] = deque()
        prices.append((time.time(), 0.50))
        assert compute_momentum(prices, window=5) == 0.0


# ── engine integration ─────────────────────────────────────────────────────


class TestIndicatorEngine:
    def test_update_and_read(self):
        engine = IndicatorEngine(momentum_window=5)
        book = OrderBookSnapshot(
            best_bid=0.45, best_ask=0.55, bid_size=100, ask_size=80
        )
        engine.update(book)

        assert abs(engine.spread - 0.10) < 1e-9
        assert abs(engine.midpoint - 0.50) < 1e-9
        assert engine.imbalance > 0  # bid_size > ask_size

    def test_snapshot_keys(self):
        engine = IndicatorEngine()
        book = OrderBookSnapshot(best_bid=0.5, best_ask=0.6, bid_size=10, ask_size=10)
        engine.update(book)
        snap = engine.snapshot()
        assert set(snap.keys()) == {
            "spread", "midpoint", "imbalance", "momentum", "volume_proxy",
            "best_bid", "best_ask",
        }
