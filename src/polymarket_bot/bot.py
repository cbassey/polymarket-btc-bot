from __future__ import annotations

import asyncio
import logging
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

import orjson
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from .config import Mode, Settings
from .market_data import MarketDataFeed, MarketInfo, OrderBookSnapshot, discover_market

logger = logging.getLogger(__name__)
console = Console()


# ───────────────────────────── Indicators ──────────────────────────────────


class Indicators:
    def __init__(self, momentum_window: int = 30) -> None:
        self.momentum_window = momentum_window
        self._prices: deque[tuple[float, float]] = deque(maxlen=500)
        self._best_bid: float = 0.0
        self._best_ask: float = 1.0
        self._bid_size: float = 0.0
        self._ask_size: float = 0.0
        self._message_rate: float = 0.0

    def update(self, book: OrderBookSnapshot, message_rate: float = 0.0) -> None:
        self._best_bid = book.best_bid
        self._best_ask = book.best_ask
        self._bid_size = book.bid_size
        self._ask_size = book.ask_size
        self._message_rate = message_rate
        self._prices.append((book.timestamp, book.midpoint))

    @property
    def spread(self) -> float:
        return self._best_ask - self._best_bid

    @property
    def midpoint(self) -> float:
        return (self._best_bid + self._best_ask) / 2.0

    @property
    def imbalance(self) -> float:
        total = self._bid_size + self._ask_size
        if total <= 0:
            return 0.0
        return (self._bid_size - self._ask_size) / total

    @property
    def momentum(self) -> float:
        if len(self._prices) < 2:
            return 0.0
        now = time.time()
        cutoff = now - self.momentum_window
        old = [p for t, p in self._prices if t <= cutoff]
        old_price = old[-1] if old else self._prices[0][1]
        cur_price = self._prices[-1][1]
        if old_price == 0:
            return 0.0
        return (cur_price - old_price) / old_price

    @property
    def volume_proxy(self) -> float:
        return self._message_rate

    def snapshot(self) -> dict[str, float]:
        return {
            "spread": round(self.spread, 6),
            "midpoint": round(self.midpoint, 6),
            "imbalance": round(self.imbalance, 4),
            "momentum": round(self.momentum, 6),
            "volume_proxy": round(self.volume_proxy, 2),
            "best_bid": self._best_bid,
            "best_ask": self._best_ask,
        }


# ──────────────────────────── Strategy ─────────────────────────────────────


class Signal(str, Enum):
    NONE = "none"
    ENTER_LONG = "enter_long"
    EXIT = "exit"


class Strategy:
    def __init__(self, settings: Settings) -> None:
        self.spread_threshold = settings.spread_threshold
        self.imbalance_threshold = settings.imbalance_threshold
        self._in_position = False

    def set_in_position(self, flag: bool) -> None:
        self._in_position = flag

    def evaluate(self, ind: Indicators) -> Signal:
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


# ──────────────────────────── Risk Manager ─────────────────────────────────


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


# ──────────────────────────── PnL Tracker ──────────────────────────────────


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


# ──────────────────────── Review Gate (state machine) ──────────────────────


class BotState(str, Enum):
    RUNNING = "running"
    PAUSED = "paused"
    PROFIT_REVIEW = "profit_review"
    KILLED = "killed"
    STOPPED = "stopped"


class ReviewGate:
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


# ──────────────────────── Session Report ───────────────────────────────────


def write_session_report(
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
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    path = out / f"session_{ts}.json"

    report = {
        "session": {
            "start": datetime.fromtimestamp(start_time, tz=timezone.utc).isoformat(),
            "end": datetime.now(timezone.utc).isoformat(),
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
                "ts": datetime.fromtimestamp(f.timestamp, tz=timezone.utc).isoformat(),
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


# ──────────────────────────── Bot ──────────────────────────────────────────


class Bot:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.indicators = Indicators(momentum_window=settings.momentum_window)
        self.strategy = Strategy(settings)
        self.risk = RiskManager(settings)
        self.pnl = PnLTracker()
        self.gate = ReviewGate(settings)
        self.market: MarketInfo | None = None
        self.feed: MarketDataFeed | None = None
        self._start_time = time.time()
        self._clob_client: Any = None

    # -- lifecycle -----------------------------------------------------------

    async def run(self) -> None:
        self._start_time = time.time()

        if self.settings.mode == Mode.LIVE:
            self.settings.validate_for_live()
            self._init_clob_client()

        console.print(
            Panel(
                "[bold]Polymarket BTC Bot[/bold]",
                subtitle=f"mode={self.settings.mode.value}",
            )
        )
        console.print(
            f"Searching for markets matching '[cyan]{self.settings.keyword}[/cyan]'..."
        )

        self.market = await discover_market(self.settings)
        console.print(f"\n[green]Selected market:[/green] {self.market.question}")
        console.print(f"  Condition ID : {self.market.condition_id}")
        console.print(f"  YES token    : {self.market.token_id}")
        console.print(f"  NO  token    : {self.market.token_id_no}\n")

        self.feed = MarketDataFeed(self.market.token_id, self.settings)
        self.feed.on_update(self._on_book_update)

        try:
            initial = await self.feed.fetch_book_once()
            self.indicators.update(initial)
            console.print(
                f"Initial mid={initial.midpoint:.4f}  spread={initial.spread:.4f}"
            )
        except Exception as exc:
            logger.warning("Could not fetch initial book: %s", exc)

        console.print(f"\n[bold]Safety gates[/bold]")
        console.print(f"  Profit target  : ${self.settings.profit_target}")
        console.print(f"  Max drawdown   : ${self.settings.max_drawdown}")
        console.print(f"  Max position   : ${self.settings.max_position_size}")
        console.print(f"  Max trades/min : {self.settings.max_trades_per_min}\n")
        console.print(
            "[dim]Commands: pause | resume | stop | continue | report | cancel-all[/dim]\n"
        )

        try:
            async with asyncio.TaskGroup() as tg:
                tg.create_task(self.feed.start())
                tg.create_task(self._strategy_loop())
                tg.create_task(self._stdin_handler())
        except* KeyboardInterrupt:
            logger.info("Interrupted by user")
        except* Exception as eg:
            for exc in eg.exceptions:
                logger.error("Task error: %s", exc)
        finally:
            if self.feed:
                self.feed.stop()
            self._finalize()

    # -- CLOB client ---------------------------------------------------------

    def _init_clob_client(self) -> None:
        from py_clob_client.client import ClobClient

        self._clob_client = ClobClient(
            self.settings.polymarket_host,
            key=self.settings.polymarket_private_key,
            chain_id=self.settings.polymarket_chain_id,
            funder=self.settings.polymarket_funder or None,
        )
        logger.info("CLOB client initialized for live trading")

    # -- data callback -------------------------------------------------------

    def _on_book_update(self, book: OrderBookSnapshot) -> None:
        if self.feed:
            self.indicators.update(book, self.feed.message_rate)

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
                self._handle_state_change(prev, cur, total, dd)
            if cur != BotState.RUNNING:
                continue

            self.strategy.set_in_position(self.pnl.position > 0)
            signal = self.strategy.evaluate(self.indicators)

            snap = self.indicators.snapshot()
            logger.info(
                "tick | sig=%s | sprd=%.4f | imba=%.3f | mom=%.5f "
                "| pnl=%.2f | dd=%.2f | pos=%.1f",
                signal.value,
                snap["spread"],
                snap["imbalance"],
                snap["momentum"],
                total,
                dd,
                self.pnl.position,
            )

            if signal != Signal.NONE:
                await self._execute_signal(signal)

    # -- execution -----------------------------------------------------------

    async def _execute_signal(self, signal: Signal) -> None:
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
                self._paper_fill("buy", fill_price, size)
            else:
                await self._live_order("buy", price, size)

        elif signal == Signal.EXIT:
            if self.pnl.position <= 0:
                return
            price = self.indicators._best_ask - self.indicators.spread * 0.3
            size = self.pnl.position

            if self.settings.mode == Mode.PAPER:
                fill_price = mid - self.indicators.spread * 0.1
                self._paper_fill("sell", fill_price, size)
            else:
                await self._live_order("sell", price, size)

    def _paper_fill(self, side: str, price: float, size: float) -> None:
        fill = Fill(
            timestamp=time.time(), side=side, price=price, size=size, is_simulated=True
        )
        self.pnl.record_fill(fill)
        self.risk.record_trade()
        self.risk.state.position_size = self.pnl.position * self.indicators.midpoint
        tag = "[green]PAPER BUY[/green]" if side == "buy" else "[red]PAPER SELL[/red]"
        console.print(f"  {tag} {size:.2f} @ {price:.4f}")
        logger.info("PAPER %s size=%.2f price=%.4f", side.upper(), size, price)

    async def _live_order(self, side: str, price: float, size: float) -> None:
        if not self._clob_client or not self.market:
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
            self.risk.state.position_size = (
                self.pnl.position * self.indicators.midpoint
            )
            color = "green" if side == "buy" else "red"
            console.print(f"  [{color}]LIVE {side.upper()}[/{color}] {size:.2f} @ {price:.4f}")
        except Exception as exc:
            logger.error("Live order failed (%s): %s", side, exc)

    # -- state transitions ---------------------------------------------------

    def _handle_state_change(
        self, prev: BotState, cur: BotState, pnl: float, dd: float
    ) -> None:
        if cur == BotState.PROFIT_REVIEW:
            console.print(
                Panel(
                    f"[bold yellow]PROFIT TARGET REACHED[/bold yellow]\n"
                    f"PnL: ${pnl:.2f}  (target: ${self.settings.profit_target})\n\n"
                    f"Type [bold]continue[/bold] to keep trading or [bold]stop[/bold] to exit.",
                    title="Review Required",
                )
            )
            logger.info("PROFIT REVIEW: pnl=$%.2f", pnl)
        elif cur == BotState.KILLED:
            console.print(
                Panel(
                    f"[bold red]MAX DRAWDOWN KILL SWITCH[/bold red]\n"
                    f"Drawdown: ${dd:.2f}  (limit: ${self.settings.max_drawdown})\n"
                    f"Bot is shutting down.",
                    title="KILLED",
                    border_style="red",
                )
            )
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
                self._cancel_all()
            case _:
                console.print(f"[dim]Unknown: {cmd}[/dim]")

    # -- report / cancel -----------------------------------------------------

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

    def _cancel_all(self) -> None:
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

    def _finalize(self) -> None:
        if not self.market:
            return
        mid = self.indicators.midpoint
        report = write_session_report(
            self.settings.report_dir,
            self.market,
            self.pnl,
            mid,
            self.settings,
            self.gate.state,
            self._start_time,
        )
        self._print_report()
        console.print(f"\n[dim]Report saved: {report}[/dim]")
        logger.info("Report saved: %s", report)
