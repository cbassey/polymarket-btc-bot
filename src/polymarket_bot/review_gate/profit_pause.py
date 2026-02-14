from __future__ import annotations

from enum import StrEnum

from polymarket_bot.config import Settings


class BotState(StrEnum):
    RUNNING = "running"
    PAUSED = "paused"
    PROFIT_REVIEW = "profit_review"
    KILLED = "killed"
    STOPPED = "stopped"


class ReviewGate:
    """State machine: running -> profit_review | paused | killed | stopped."""

    def __init__(self, settings: Settings) -> None:
        self.profit_target = settings.profit_target
        self.max_drawdown = settings.max_drawdown
        self.state = BotState.RUNNING

    def check(self, total_pnl: float, drawdown: float) -> BotState:
        if self.state in (BotState.KILLED, BotState.STOPPED):
            return self.state
        if drawdown >= self.max_drawdown:
            self.state = BotState.KILLED
            return BotState.KILLED
        if total_pnl >= self.profit_target and self.state == BotState.RUNNING:
            self.state = BotState.PROFIT_REVIEW
            return BotState.PROFIT_REVIEW
        return self.state

    def resume(self) -> None:
        if self.state in (BotState.PAUSED, BotState.PROFIT_REVIEW):
            self.state = BotState.RUNNING

    def pause(self) -> None:
        if self.state == BotState.RUNNING:
            self.state = BotState.PAUSED

    def stop(self) -> None:
        self.state = BotState.STOPPED
