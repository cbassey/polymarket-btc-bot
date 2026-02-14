from __future__ import annotations

from polymarket_bot.config import Settings
from polymarket_bot.indicators.engine import IndicatorEngine
from polymarket_bot.strategy.base import BaseStrategy, Signal


class ImbalanceMomentumV1(BaseStrategy):
    """Enter long when spread is tight, book is bid-heavy, and momentum is up."""

    def __init__(self, settings: Settings) -> None:
        self.spread_threshold = settings.spread_threshold
        self.imbalance_threshold = settings.imbalance_threshold
        self._in_position = False

    def set_in_position(self, flag: bool) -> None:
        self._in_position = flag

    def evaluate(self, ind: IndicatorEngine) -> Signal:
        spread_ok = ind.spread < self.spread_threshold
        imbalance_ok = ind.imbalance > self.imbalance_threshold
        momentum_ok = ind.momentum > 0

        if not self._in_position:
            if spread_ok and imbalance_ok and momentum_ok:
                return Signal.ENTER_LONG
        else:
            if not imbalance_ok or ind.momentum < -0.001:
                return Signal.EXIT
        return Signal.NONE
