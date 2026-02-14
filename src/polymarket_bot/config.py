from __future__ import annotations

from enum import StrEnum

from pydantic_settings import BaseSettings


class Mode(StrEnum):
    PAPER = "paper"
    LIVE = "live"


class Settings(BaseSettings):
    """Bot configuration loaded from environment variables and .env file."""

    # Polymarket connection
    polymarket_private_key: str = ""
    polymarket_host: str = "https://clob.polymarket.com"
    polymarket_chain_id: int = 137
    polymarket_funder: str = ""

    # WebSocket
    ws_url: str = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
    gamma_api_url: str = "https://gamma-api.polymarket.com"

    # Mode
    mode: Mode = Mode.PAPER

    # Market selection
    keyword: str = "btc"

    # Strategy parameters
    tick_interval: float = 1.0
    spread_threshold: float = 0.03
    imbalance_threshold: float = 0.15
    momentum_window: int = 30
    order_size: float = 5.0

    # Risk parameters
    max_trades_per_min: int = 10
    max_position_size: float = 50.0
    max_open_orders: int = 5
    max_slippage: float = 0.02
    profit_target: float = 200.0
    max_drawdown: float = 80.0

    # Paths
    log_dir: str = "logs"
    report_dir: str = "reports"

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}

    def validate_for_live(self) -> None:
        if self.mode == Mode.LIVE and not self.polymarket_private_key:
            raise ValueError("POLYMARKET_PRIVATE_KEY is required for live mode")
