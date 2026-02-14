from __future__ import annotations

from abc import ABC, abstractmethod
from enum import StrEnum

from polymarket_bot.indicators.engine import IndicatorEngine


class Signal(StrEnum):
    NONE = "none"
    ENTER_LONG = "enter_long"
    EXIT = "exit"


class BaseStrategy(ABC):
    @abstractmethod
    def evaluate(self, indicators: IndicatorEngine) -> Signal: ...

    @abstractmethod
    def set_in_position(self, flag: bool) -> None: ...
