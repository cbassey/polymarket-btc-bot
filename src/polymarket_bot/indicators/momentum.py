from __future__ import annotations

import time
from collections import deque


def compute_momentum(
    prices: deque[tuple[float, float]], window: int
) -> float:
    """Return over the last *window* seconds from a (timestamp, price) deque."""
    if len(prices) < 2:
        return 0.0
    cutoff = time.time() - window
    old = [p for t, p in prices if t <= cutoff]
    old_price = old[-1] if old else prices[0][1]
    cur_price = prices[-1][1]
    if old_price == 0:
        return 0.0
    return (cur_price - old_price) / old_price
