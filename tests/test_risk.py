from polymarket_bot.config import Settings
from polymarket_bot.execution.risk import RiskManager


class TestOrderRateLimit:
    def test_blocks_after_limit(self):
        settings = Settings(max_trades_per_min=2)
        rm = RiskManager(settings)
        rm.record_trade()
        rm.record_trade()
        ok, reason = rm.can_trade(0.5, 0.5)
        assert not ok
        assert "rate" in reason

    def test_allows_below_limit(self):
        settings = Settings(max_trades_per_min=5)
        rm = RiskManager(settings)
        rm.record_trade()
        ok, _ = rm.can_trade(0.5, 0.5)
        assert ok


class TestPositionSize:
    def test_blocks_over_limit(self):
        settings = Settings(max_position_size=10.0)
        rm = RiskManager(settings)
        rm.state.position_size = 15.0
        ok, reason = rm.can_trade(0.5, 0.5)
        assert not ok
        assert "position" in reason


class TestSlippageGuard:
    def test_blocks_excessive_slippage(self):
        settings = Settings(max_slippage=0.02)
        rm = RiskManager(settings)
        ok, reason = rm.can_trade(0.525, 0.50)
        assert not ok
        assert "slippage" in reason

    def test_allows_small_slippage(self):
        settings = Settings(max_slippage=0.02)
        rm = RiskManager(settings)
        ok, _ = rm.can_trade(0.505, 0.50)
        assert ok


class TestOpenOrders:
    def test_blocks_at_limit(self):
        settings = Settings(max_open_orders=3)
        rm = RiskManager(settings)
        rm.state.open_order_count = 3
        ok, reason = rm.can_trade(0.5, 0.5)
        assert not ok
        assert "open orders" in reason


class TestCleanSlate:
    def test_allows_trade(self):
        settings = Settings()
        rm = RiskManager(settings)
        ok, reason = rm.can_trade(0.50, 0.50)
        assert ok
        assert reason == "ok"
