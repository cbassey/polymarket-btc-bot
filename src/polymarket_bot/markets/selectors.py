from __future__ import annotations

from dataclasses import dataclass


@dataclass
class MarketInfo:
    condition_id: str
    question: str
    token_id: str
    token_id_no: str
    slug: str


def select_best_match(markets: list[dict], keyword: str) -> MarketInfo:
    """Pick the most liquid market whose question or slug contains *keyword*."""
    kw = keyword.lower()
    matching = [
        m
        for m in markets
        if kw in m.get("question", "").lower() or kw in m.get("slug", "").lower()
    ]
    if not matching:
        raise ValueError(f"No active markets found matching '{keyword}'")

    matching.sort(key=lambda m: float(m.get("volume", 0) or 0), reverse=True)
    market = matching[0]

    tokens = market.get("tokens", [])
    if not tokens:
        raise ValueError(f"Market has no tokens: {market.get('question')}")

    yes_tok = next((t for t in tokens if t.get("outcome") == "Yes"), tokens[0])
    no_tok = next(
        (t for t in tokens if t.get("outcome") == "No"),
        tokens[1] if len(tokens) > 1 else tokens[0],
    )

    return MarketInfo(
        condition_id=market.get("conditionId", market.get("id", "")),
        question=market["question"],
        token_id=yes_tok["token_id"],
        token_id_no=no_tok["token_id"],
        slug=market.get("slug", ""),
    )
