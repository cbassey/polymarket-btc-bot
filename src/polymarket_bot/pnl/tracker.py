from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class Fill:
    timestamp: float
    side: str
    price: float
    size: float
    is_simulated: bool = True


class PnLTracker:
    def __init__(self) -> None:
        self.fills: list[Fill] = []
        self.position: float = 0.0
        self.realized_pnl: float = 0.0
        self.avg_entry_price: float = 0.0
        self._peak_pnl: float = 0.0

    def record_fill(self, fill: Fill) -> None:
        self.fills.append(fill)
        if fill.side == "buy":
            new_pos = self.position + fill.size
            if new_pos > 0:
                self.avg_entry_price = (
                    self.avg_entry_price * self.position + fill.price * fill.size
                ) / new_pos
            self.position = new_pos
        elif fill.side == "sell":
            if self.position > 0:
                sell_qty = min(fill.size, self.position)
                self.realized_pnl += (fill.price - self.avg_entry_price) * sell_qty
            self.position = max(0.0, self.position - fill.size)

    def unrealized_pnl(self, price: float) -> float:
        if self.position <= 0 or self.avg_entry_price <= 0:
            return 0.0
        return (price - self.avg_entry_price) * self.position

    def total_pnl(self, price: float) -> float:
        return self.realized_pnl + self.unrealized_pnl(price)

    def update_peak(self, price: float) -> None:
        total = self.total_pnl(price)
        if total > self._peak_pnl:
            self._peak_pnl = total

    @property
    def peak_pnl(self) -> float:
        return self._peak_pnl

    def drawdown(self, price: float) -> float:
        return max(0.0, self._peak_pnl - self.total_pnl(price))

    def summary(self, price: float) -> dict[str, Any]:
        return {
            "position": self.position,
            "avg_entry_price": round(self.avg_entry_price, 6),
            "realized_pnl": round(self.realized_pnl, 4),
            "unrealized_pnl": round(self.unrealized_pnl(price), 4),
            "total_pnl": round(self.total_pnl(price), 4),
            "peak_pnl": round(self._peak_pnl, 4),
            "drawdown": round(self.drawdown(price), 4),
            "fill_count": len(self.fills),
        }
