from __future__ import annotations

import asyncio
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

import typer
from rich.console import Console

from .config import Mode, Settings

app = typer.Typer(name="bot", help="Polymarket BTC Trading Bot")
console = Console()


def _setup_logging(log_dir: str) -> None:
    log_path = Path(log_dir)
    log_path.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    log_file = log_path / f"bot_{ts}.log"

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        handlers=[
            logging.StreamHandler(sys.stderr),
            logging.FileHandler(log_file),
        ],
    )
    for name in ("httpx", "httpcore", "websockets"):
        logging.getLogger(name).setLevel(logging.WARNING)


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
    _setup_logging(settings.log_dir)

    from .bot import Bot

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
