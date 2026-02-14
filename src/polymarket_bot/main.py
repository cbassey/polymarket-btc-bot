"""Typer CLI entry point and bot orchestrator.

The CLI surface is identical to the Phase-1 MVP: same flags, same defaults,
same runtime stdin commands.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import orjson
import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from polymarket_bot.config import Mode, Settings
from polymarket_bot.data.rest_client import OrderBookSnapshot, RestClient
from polymarket_bot.data.ws_client import WebSocketClient
from polymarket_bot.execution.order_manager import OrderManager
from polymarket_bot.execution.position_manager import PositionManager
from polymarket_bot.execution.risk import RiskManager
from polymarket_bot.indicators.engine import IndicatorEngine
from polymarket_bot.logging.logger import setup_logging
from polymarket_bot.markets.gamma import discover_market
from polymarket_bot.markets.selectors import MarketInfo
from polymarket_bot.pnl.tracker import PnLTracker
from polymarket_bot.review_gate.profit_pause import BotState, ReviewGate
from polymarket_bot.strategy.base import Signal
from polymarket_bot.strategy.imbalance_momentum_v1 import ImbalanceMomentumV1

logger = logging.getLogger(__name__)
console = Console()

app = typer.Typer(name="bot", help="Polymarket BTC Trading Bot")


# ───────────────────────── Session Report ──────────────────────────────────


def _write_session_report(
    report_dir: str,
    market: MarketInfo,
    pnl: PnLTracker,
    price: float,
    settings: Settings,
    state: BotState,
    start_time: float,
) -> Path:
    out = Path(report_dir)
    out.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    path = out / f"session_{ts}.json"
    report = {
        "session": {
            "start": datetime.fromtimestamp(start_time, tz=UTC).isoformat(),
            "end": datetime.now(UTC).isoformat(),
            "duration_s": round(time.time() - start_time, 1),
            "mode": settings.mode.value,
            "final_state": state.value,
        },
        "market": {
            "question": market.question,
            "condition_id": market.condition_id,
            "token_id": market.token_id,
            "slug": market.slug,
        },
        "pnl": pnl.summary(price),
        "fills": [
            {
                "ts": datetime.fromtimestamp(f.timestamp, tz=UTC).isoformat(),
                "side": f.side,
                "price": f.price,
                "size": f.size,
                "simulated": f.is_simulated,
            }
            for f in pnl.fills
        ],
        "settings": {
            "profit_target": settings.profit_target,
            "max_drawdown": settings.max_drawdown,
            "order_size": settings.order_size,
            "spread_threshold": settings.spread_threshold,
            "imbalance_threshold": settings.imbalance_threshold,
        },
    }
    path.write_bytes(orjson.dumps(report, option=orjson.OPT_INDENT_2))
    return path


# ───────────────────────── Bot orchestrator ────────────────────────────────


class Bot:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.indicators = IndicatorEngine(momentum_window=settings.momentum_window)
        self.strategy = ImbalanceMomentumV1(settings)
        self.risk = RiskManager(settings)
        self.pnl = PnLTracker()
        self.gate = ReviewGate(settings)
        self.market: MarketInfo | None = None
        self._ws: WebSocketClient | None = None
        self._rest: RestClient | None = None
        self._orders: OrderManager | None = None
        self._positions: PositionManager | None = None
        self._start_time = time.time()

    # -- lifecycle -----------------------------------------------------------

    async def run(self) -> None:
        self._start_time = time.time()

        if self.settings.mode == Mode.LIVE:
            self.settings.validate_for_live()

        console.print(
            Panel("[bold]Polymarket BTC Bot[/bold]", subtitle=f"mode={self.settings.mode.value}")
        )
        console.print(f"Searching for markets matching '[cyan]{self.settings.keyword}[/cyan]'...")

        self.market = await discover_market(self.settings)
        console.print(f"\n[green]Selected market:[/green] {self.market.question}")
        console.print(f"  Condition ID : {self.market.condition_id}")
        console.print(f"  YES token    : {self.market.token_id}")
        console.print(f"  NO  token    : {self.market.token_id_no}\n")

        # Wiring
        self._orders = OrderManager(self.settings, self.market, self.risk, self.pnl)
        if self.settings.mode == Mode.LIVE:
            self._orders.init_live_client()
        self._positions = PositionManager(
            self.settings, self.indicators, self.risk, self.pnl, self._orders
        )
        self._ws = WebSocketClient(self.market.token_id, self.settings)
        self._rest = RestClient(self.market.token_id, self.settings)
        self._ws.on_update(self._on_book)
        self._rest.on_update(self._on_book)

        # Initial book snapshot via REST
        try:
            initial = await self._rest.fetch_once()
            self.indicators.update(initial)
            console.print(f"Initial mid={initial.midpoint:.4f}  spread={initial.spread:.4f}")
        except Exception as exc:
            logger.warning("Could not fetch initial book: %s", exc)

        console.print("\n[bold]Safety gates[/bold]")
        console.print(f"  Profit target  : ${self.settings.profit_target}")
        console.print(f"  Max drawdown   : ${self.settings.max_drawdown}")
        console.print(f"  Max position   : ${self.settings.max_position_size}")
        console.print(f"  Max trades/min : {self.settings.max_trades_per_min}\n")
        console.print(
            "[dim]Commands: pause | resume | stop | continue | report | cancel-all[/dim]\n"
        )

        try:
            async with asyncio.TaskGroup() as tg:
                tg.create_task(self._data_feed())
                tg.create_task(self._strategy_loop())
                tg.create_task(self._stdin_handler())
        except* KeyboardInterrupt:
            logger.info("Interrupted by user")
        except* Exception as eg:
            for exc in eg.exceptions:
                logger.error("Task error: %s", exc)
        finally:
            if self._ws:
                self._ws.stop()
            if self._rest:
                self._rest.stop()
            self._finalize()

    # -- data ----------------------------------------------------------------

    async def _data_feed(self) -> None:
        """Try WS first; fall back to REST polling."""
        try:
            await self._ws.start()  # type: ignore[union-attr]
        except Exception as exc:
            logger.warning("WebSocket failed (%s), falling back to REST", exc)
            await self._rest.start()  # type: ignore[union-attr]

    def _on_book(self, book: OrderBookSnapshot) -> None:
        if self._ws and self._ws.connected:
            rate = self._ws.message_rate
        elif self._rest:
            rate = self._rest.message_rate
        else:
            rate = 0.0
        self.indicators.update(book, rate)

    # -- strategy loop -------------------------------------------------------

    async def _strategy_loop(self) -> None:
        while self.gate.state not in (BotState.KILLED, BotState.STOPPED):
            await asyncio.sleep(self.settings.tick_interval)

            mid = self.indicators.midpoint
            self.pnl.update_peak(mid)
            total = self.pnl.total_pnl(mid)
            dd = self.pnl.drawdown(mid)
            prev = self.gate.state
            cur = self.gate.check(total, dd)

            if cur != prev:
                self._handle_state_change(cur, total, dd)
            if cur != BotState.RUNNING:
                continue

            self.strategy.set_in_position(self.pnl.position > 0)
            signal = self.strategy.evaluate(self.indicators)

            snap = self.indicators.snapshot()
            logger.info(
                "tick | sig=%s | sprd=%.4f | imba=%.3f | mom=%.5f "
                "| pnl=%.2f | dd=%.2f | pos=%.1f",
                signal.value, snap["spread"], snap["imbalance"],
                snap["momentum"], total, dd, self.pnl.position,
            )

            if signal != Signal.NONE and self._positions:
                await self._positions.execute(signal)

    # -- state transitions ---------------------------------------------------

    def _handle_state_change(self, cur: BotState, pnl: float, dd: float) -> None:
        if cur == BotState.PROFIT_REVIEW:
            console.print(Panel(
                f"[bold yellow]PROFIT TARGET REACHED[/bold yellow]\n"
                f"PnL: ${pnl:.2f}  (target: ${self.settings.profit_target})\n\n"
                f"Type [bold]continue[/bold] to keep trading or [bold]stop[/bold] to exit.",
                title="Review Required",
            ))
            logger.info("PROFIT REVIEW: pnl=$%.2f", pnl)
        elif cur == BotState.KILLED:
            console.print(Panel(
                f"[bold red]MAX DRAWDOWN KILL SWITCH[/bold red]\n"
                f"Drawdown: ${dd:.2f}  (limit: ${self.settings.max_drawdown})\n"
                f"Bot is shutting down.",
                title="KILLED", border_style="red",
            ))
            logger.critical("MAX DRAWDOWN KILL: dd=$%.2f", dd)

    # -- stdin handler -------------------------------------------------------

    async def _stdin_handler(self) -> None:
        try:
            loop = asyncio.get_event_loop()
            reader = asyncio.StreamReader()
            protocol = asyncio.StreamReaderProtocol(reader)
            await loop.connect_read_pipe(lambda: protocol, sys.stdin)

            while self.gate.state not in (BotState.KILLED, BotState.STOPPED):
                try:
                    line = await asyncio.wait_for(reader.readline(), timeout=1.0)
                    if not line:
                        break
                    cmd = line.decode().strip().lower()
                    if cmd:
                        self._handle_command(cmd)
                except TimeoutError:
                    continue
        except Exception as exc:
            logger.debug("stdin handler ended: %s", exc)

    def _handle_command(self, cmd: str) -> None:
        match cmd:
            case "pause":
                self.gate.pause()
                console.print("[yellow]Paused[/yellow]")
            case "resume":
                self.gate.resume()
                console.print("[green]Resumed[/green]")
            case "stop":
                self.gate.stop()
                console.print("[red]Stopping...[/red]")
            case "continue":
                if self.gate.state == BotState.PROFIT_REVIEW:
                    self.gate.resume()
                    console.print("[green]Continuing past profit target[/green]")
                else:
                    console.print("[dim]Not in profit review[/dim]")
            case "report":
                self._print_report()
            case "cancel-all":
                if self._orders:
                    self._orders.cancel_all()
            case _:
                console.print(f"[dim]Unknown: {cmd}[/dim]")

    # -- report / finalize ---------------------------------------------------

    def _print_report(self) -> None:
        mid = self.indicators.midpoint
        ps = self.pnl.summary(mid)
        table = Table(title="Session Report")
        table.add_column("Metric", style="cyan")
        table.add_column("Value")
        table.add_row("State", self.gate.state.value)
        table.add_row("Mode", self.settings.mode.value)
        table.add_row("Position", f"{ps['position']:.2f}")
        table.add_row("Avg Entry", f"${ps['avg_entry_price']:.4f}")
        table.add_row("Realized PnL", f"${ps['realized_pnl']:.4f}")
        table.add_row("Unrealized PnL", f"${ps['unrealized_pnl']:.4f}")
        table.add_row("Total PnL", f"${ps['total_pnl']:.4f}")
        table.add_row("Peak PnL", f"${ps['peak_pnl']:.4f}")
        table.add_row("Drawdown", f"${ps['drawdown']:.4f}")
        table.add_row("Fills", str(ps["fill_count"]))
        console.print(table)

    def _finalize(self) -> None:
        if not self.market:
            return
        mid = self.indicators.midpoint
        report = _write_session_report(
            self.settings.report_dir, self.market, self.pnl, mid,
            self.settings, self.gate.state, self._start_time,
        )
        self._print_report()
        console.print(f"\n[dim]Report saved: {report}[/dim]")
        logger.info("Report saved: %s", report)


# ───────────────────────── CLI commands ────────────────────────────────────


@app.command()
def run(
    mode: str = typer.Option("paper", help="Trading mode: paper or live"),
    profit_target: float = typer.Option(
        200.0, "--profit-target", help="PnL target (USD) to pause for review"
    ),
    max_dd: float = typer.Option(
        80.0, "--max-dd", help="Max drawdown (USD) before kill switch"
    ),
    keyword: str = typer.Option("btc", help="Market keyword to search"),
    size: float = typer.Option(5.0, help="Order size in USD"),
    tick: float = typer.Option(1.0, help="Strategy tick interval (seconds)"),
) -> None:
    """Run the trading bot."""
    settings = Settings(
        mode=Mode(mode),
        keyword=keyword,
        profit_target=profit_target,
        max_drawdown=max_dd,
        order_size=size,
        tick_interval=tick,
    )
    setup_logging(settings.log_dir)

    bot = Bot(settings)
    try:
        asyncio.run(bot.run())
    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted[/yellow]")


@app.command(name="cancel-all")
def cancel_all() -> None:
    """Cancel all open orders (live mode only)."""
    settings = Settings()
    if settings.mode != Mode.LIVE:
        console.print("[red]cancel-all requires MODE=live in .env[/red]")
        raise typer.Exit(1)
    settings.validate_for_live()

    from py_clob_client.client import ClobClient

    client = ClobClient(
        settings.polymarket_host,
        key=settings.polymarket_private_key,
        chain_id=settings.polymarket_chain_id,
    )
    try:
        resp = client.cancel_all()
        console.print(f"[green]Cancelled all orders: {resp}[/green]")
    except Exception as exc:
        console.print(f"[red]Error: {exc}[/red]")
        raise typer.Exit(1) from exc
