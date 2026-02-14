from __future__ import annotations

import logging
import time
from typing import Any

from rich.console import Console

from polymarket_bot.config import Mode, Settings
from polymarket_bot.execution.risk import RiskManager
from polymarket_bot.markets.selectors import MarketInfo
from polymarket_bot.pnl.tracker import Fill, PnLTracker

logger = logging.getLogger(__name__)
console = Console()


class OrderManager:
    """Places orders in paper or live mode and records fills."""

    def __init__(
        self,
        settings: Settings,
        market: MarketInfo,
        risk: RiskManager,
        pnl: PnLTracker,
    ) -> None:
        self.settings = settings
        self.market = market
        self.risk = risk
        self.pnl = pnl
        self._clob_client: Any = None

    def init_live_client(self) -> None:
        from py_clob_client.client import ClobClient

        self._clob_client = ClobClient(
            self.settings.polymarket_host,
            key=self.settings.polymarket_private_key,
            chain_id=self.settings.polymarket_chain_id,
            funder=self.settings.polymarket_funder or None,
        )
        logger.info("CLOB client initialized for live trading")

    def paper_fill(self, side: str, price: float, size: float, mid: float) -> None:
        fill = Fill(
            timestamp=time.time(), side=side, price=price, size=size, is_simulated=True
        )
        self.pnl.record_fill(fill)
        self.risk.record_trade()
        self.risk.state.position_size = self.pnl.position * mid
        tag = "[green]PAPER BUY[/green]" if side == "buy" else "[red]PAPER SELL[/red]"
        console.print(f"  {tag} {size:.2f} @ {price:.4f}")
        logger.info("PAPER %s size=%.2f price=%.4f", side.upper(), size, price)

    async def live_order(self, side: str, price: float, size: float, mid: float) -> None:
        if not self._clob_client:
            logger.error("CLOB client not available")
            return
        try:
            from py_clob_client.clob_types import OrderArgs, OrderType

            order_args = OrderArgs(
                price=price,
                size=size,
                side=side.upper(),
                token_id=self.market.token_id,
            )
            signed = self._clob_client.create_order(order_args)
            resp = self._clob_client.post_order(signed, OrderType.GTC)
            logger.info("LIVE %s order: %s", side.upper(), resp)

            fill = Fill(
                timestamp=time.time(),
                side=side,
                price=price,
                size=size,
                is_simulated=False,
            )
            self.pnl.record_fill(fill)
            self.risk.record_trade()
            self.risk.state.position_size = self.pnl.position * mid
            color = "green" if side == "buy" else "red"
            console.print(
                f"  [{color}]LIVE {side.upper()}[/{color}] {size:.2f} @ {price:.4f}"
            )
        except Exception as exc:
            logger.error("Live order failed (%s): %s", side, exc)

    def cancel_all(self) -> None:
        if self.settings.mode == Mode.LIVE and self._clob_client:
            try:
                resp = self._clob_client.cancel_all()
                console.print(f"[yellow]Cancelled: {resp}[/yellow]")
                logger.info("Cancelled all orders: %s", resp)
            except Exception as exc:
                console.print(f"[red]Cancel failed: {exc}[/red]")
        else:
            console.print("[dim]No live orders to cancel (paper mode)[/dim]")
        self.risk.state.open_order_count = 0
