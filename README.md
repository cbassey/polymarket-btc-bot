# Polymarket BTC Bot

Automated trading bot for Polymarket prediction markets.  Discovers BTC-related
markets via the Gamma API, streams order-book data over WebSocket (with REST
fallback), runs a simple imbalance + momentum strategy, and enforces strict
safety gates -- all in paper mode by default.

## Quick start

```bash
# clone & enter
git clone <repo-url> && cd polymarket-btc-bot

# create virtualenv + install (editable)
uv venv && uv pip install -e ".[dev]"

# copy example env and (optionally) set your key for live mode
cp .env.example .env

# run in paper mode
uv run bot run --mode paper --profit-target 200 --max-dd 80 --keyword btc
```

## Environment variables

All secrets live in `.env` (git-ignored).  See `.env.example` for the full list.

| Variable | Required | Default | Description |
|---|---|---|---|
| `POLYMARKET_PRIVATE_KEY` | live mode | — | Polygon wallet private key |
| `POLYMARKET_HOST` | no | `https://clob.polymarket.com` | CLOB API host |
| `POLYMARKET_CHAIN_ID` | no | `137` | Polygon chain ID |
| `MODE` | no | `paper` | `paper` or `live` |
| `KEYWORD` | no | `btc` | Market search keyword |
| `PROFIT_TARGET` | no | `200` | USD PnL to pause for review |
| `MAX_DRAWDOWN` | no | `80` | USD drawdown to kill switch |
| `ORDER_SIZE` | no | `5` | Per-order size in USD |
| `MAX_POSITION_SIZE` | no | `50` | Maximum open position USD |
| `MAX_TRADES_PER_MIN` | no | `10` | Order rate limit |

## CLI

```
bot run [OPTIONS]       # start the bot
bot cancel-all          # cancel all open orders (live mode)
```

### `bot run` flags

| Flag | Default | Description |
|---|---|---|
| `--mode` | `paper` | `paper` (simulated fills) or `live` (real orders) |
| `--profit-target` | `200` | Pause for human review at this PnL |
| `--max-dd` | `80` | Kill switch drawdown threshold |
| `--keyword` | `btc` | Gamma API market search keyword |
| `--size` | `5` | Order size in USD |
| `--tick` | `1` | Strategy evaluation interval (seconds) |

### Runtime commands (stdin)

While the bot is running, type any of these and press Enter:

- `pause` -- stop placing orders, keep data feed alive
- `resume` -- resume trading
- `stop` -- graceful shutdown
- `continue` -- resume after profit-target pause
- `report` -- print current session summary
- `cancel-all` -- cancel all open orders (live mode)

## Paper vs Live mode

| | Paper | Live |
|---|---|---|
| Market data | Real (Polymarket API) | Real |
| Orders | Simulated at midpoint +/- slippage | Real via py-clob-client |
| Private key | Not required | Required |
| Default | Yes | No |

**Live mode requires `POLYMARKET_PRIVATE_KEY` in `.env`.**  The bot will
refuse to start in live mode without it.

## Safety rules

1. **Paper by default** -- no real orders unless `--mode live` is explicit.
2. **Profit-target pause** -- stops new orders and waits for human input.
3. **Max-drawdown kill switch** -- immediately halts the bot.
4. **Order rate limit** -- max N trades per minute.
5. **Position size cap** -- refuses new entries above limit.
6. **Open order cap** -- max concurrent open orders.
7. **Slippage guard** -- rejects orders that cross the spread too far.
8. **Secrets in `.env` only** -- never hardcoded, git-ignored.

## Market selection

The bot queries `https://gamma-api.polymarket.com/markets` for active markets
matching the `--keyword` flag (default `btc`).  It picks the market with the
highest volume.  The selected market, condition ID, and token IDs are printed
at startup.

## Architecture

```
src/polymarket_bot/
    config.py             Pydantic settings from .env
    main.py               Typer CLI + bot orchestrator
    data/
        ws_client.py      WebSocket order-book feed
        rest_client.py    REST polling fallback
    markets/
        gamma.py          Gamma API market discovery
        selectors.py      Market filtering / ranking
    indicators/
        engine.py         Aggregated indicator engine
        microstructure.py Spread, midpoint, imbalance
        momentum.py       Short-term return
        volume.py         Message-rate volume proxy
    strategy/
        base.py           Strategy ABC + Signal enum
        imbalance_momentum_v1.py
    execution/
        order_manager.py  Paper / live order placement
        position_manager.py Signal-to-order translation
        risk.py           Rate, size, slippage guards
    pnl/
        tracker.py        Fill tracking, PnL, drawdown
    review_gate/
        profit_pause.py   State machine (running/paused/review/killed)
    logging/
        logger.py         Console + file logging setup
tests/
    test_indicators.py
    test_risk.py
    test_profit_pause.py
```

## Development

```bash
# lint
uv run ruff check .

# format
uv run ruff format .

# test
uv run pytest -v

# type check
uv run mypy src/

# pre-commit (one-time install)
uv run pre-commit install
```

## License

MIT
