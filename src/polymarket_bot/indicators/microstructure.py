from __future__ import annotations


def spread(best_bid: float, best_ask: float) -> float:
    """Absolute spread."""
    return best_ask - best_bid


def midpoint(best_bid: float, best_ask: float) -> float:
    return (best_bid + best_ask) / 2.0


def imbalance(bid_size: float, ask_size: float) -> float:
    """Order-book imbalance in [-1, 1].  Positive = bid-heavy."""
    total = bid_size + ask_size
    if total <= 0:
        return 0.0
    return (bid_size - ask_size) / total
