from __future__ import annotations

from dataclasses import dataclass


@dataclass
class MarketInfo:
    condition_id: str
    question: str
    token_id: str
    token_id_no: str
    slug: str


ALIASES: dict[str, list[str]] = {
    "btc": ["btc", "bitcoin"],
    "eth": ["eth", "ethereum"],
    "sol": ["sol", "solana"],
    "crypto": ["crypto", "bitcoin", "ethereum", "btc", "eth"],
}


def _expand_keywords(keyword: str) -> list[str]:
    """Expand a keyword into itself + common aliases."""
    kw = keyword.lower()
    return ALIASES.get(kw, [kw])


def select_best_match(markets: list[dict], keyword: str) -> MarketInfo:
    """Pick the most liquid market whose question or slug contains *keyword*."""
    keywords = _expand_keywords(keyword)
    matching = [
        m
        for m in markets
        if m.get("tokens")  # must have tradeable tokens
        and not m.get("closed")  # must be open
        and m.get("active", True) is not False
        and any(
            k in m.get("question", "").lower() or k in m.get("slug", "").lower()
            for k in keywords
        )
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
