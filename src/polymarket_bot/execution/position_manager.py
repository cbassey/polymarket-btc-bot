from __future__ import annotations

import logging

from polymarket_bot.config import Mode, Settings
from polymarket_bot.execution.order_manager import OrderManager
from polymarket_bot.execution.risk import RiskManager
from polymarket_bot.indicators.engine import IndicatorEngine
from polymarket_bot.pnl.tracker import PnLTracker
from polymarket_bot.strategy.base import Signal

logger = logging.getLogger(__name__)


class PositionManager:
    """Translates strategy signals into order-manager calls with risk checks."""

    def __init__(
        self,
        settings: Settings,
        indicators: IndicatorEngine,
        risk: RiskManager,
        pnl: PnLTracker,
        orders: OrderManager,
    ) -> None:
        self.settings = settings
        self.indicators = indicators
        self.risk = risk
        self.pnl = pnl
        self.orders = orders

    async def execute(self, signal: Signal) -> None:
        mid = self.indicators.midpoint

        if signal == Signal.ENTER_LONG:
            price = self.indicators._best_bid + self.indicators.spread * 0.3
            size = self.settings.order_size

            ok, reason = self.risk.can_trade(price, mid)
            if not ok:
                logger.info("Risk blocked entry: %s", reason)
                return

            if self.settings.mode == Mode.PAPER:
                fill_price = mid + self.indicators.spread * 0.1
                self.orders.paper_fill("buy", fill_price, size, mid)
            else:
                await self.orders.live_order("buy", price, size, mid)

        elif signal == Signal.EXIT:
            if self.pnl.position <= 0:
                return
            price = self.indicators._best_ask - self.indicators.spread * 0.3
            size = self.pnl.position

            if self.settings.mode == Mode.PAPER:
                fill_price = mid - self.indicators.spread * 0.1
                self.orders.paper_fill("sell", fill_price, size, mid)
            else:
                await self.orders.live_order("sell", price, size, mid)
