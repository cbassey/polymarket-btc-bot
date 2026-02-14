from __future__ import annotations

import time
from dataclasses import dataclass, field

from polymarket_bot.config import Settings


@dataclass
class RiskState:
    trades_this_minute: int = 0
    minute_start: float = field(default_factory=time.time)
    open_order_count: int = 0
    position_size: float = 0.0


class RiskManager:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.state = RiskState()

    def _reset_minute(self) -> None:
        if time.time() - self.state.minute_start > 60:
            self.state.trades_this_minute = 0
            self.state.minute_start = time.time()

    def record_trade(self) -> None:
        self._reset_minute()
        self.state.trades_this_minute += 1

    def can_trade(self, order_price: float, mid: float) -> tuple[bool, str]:
        self._reset_minute()

        if self.state.trades_this_minute >= self.settings.max_trades_per_min:
            return False, f"order rate limit ({self.settings.max_trades_per_min}/min)"
        if self.state.position_size >= self.settings.max_position_size:
            return False, f"max position size ({self.settings.max_position_size})"
        if self.state.open_order_count >= self.settings.max_open_orders:
            return False, f"max open orders ({self.settings.max_open_orders})"
        if mid > 0:
            slippage = abs(order_price - mid) / mid
            if slippage > self.settings.max_slippage:
                return False, f"slippage {slippage:.4f} > {self.settings.max_slippage}"
        return True, "ok"
