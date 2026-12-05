"""DISABLED SCAFFOLDING: turn one Kalshi-shaped market object into a neutral Quote.

A pure function. There is deliberately no HTTP client here or anywhere else in the
repository, nothing schedules or imports this module outside its tests, and the provider is
"disabled_pending_authorization" with every data_use flag off in data_sources.json.

The field names below follow the provider's public documentation as recalled at design time
and have NOT been confirmed against a live or recorded response: confirm them before any use.
A missing or unreadable field becomes None, which probabilities.py treats as unavailable.
Tests use hand-written objects only.
"""
from __future__ import annotations

import math
from typing import Any

from probabilities import Quote

# Provider status -> neutral status. Anything unlisted is "inactive" (not usable).
STATUS = {"active": "open", "open": "open", "closed": "closed",
          "determined": "settled", "disputed": "settled", "amended": "settled",
          "finalized": "settled", "settled": "settled"}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _side(value: Any, empty: float) -> float | None:
    """A bid or ask in dollars; the placeholder price of an empty book side is no price."""
    number = _number(value)
    return None if number == empty else number


def to_quote(market: dict[str, Any], retrieved_at: str) -> Quote:
    """One market object plus the time we fetched it. Only "*_dollars" price fields are read:
    guessing between cent and dollar fields could be wrong by a factor of 100."""
    ticker = market.get("ticker")
    if not isinstance(ticker, str) or not ticker:
        raise ValueError("a market object needs a ticker")
    volume = market.get("volume_fp", market.get("volume"))
    interest = market.get("open_interest_fp", market.get("open_interest"))
    updated = market.get("updated_time")
    return Quote(
        market_id=ticker,
        outcome=str(market.get("yes_sub_title") or ""),
        bid=_side(market.get("yes_bid_dollars"), 0.0),
        ask=_side(market.get("yes_ask_dollars"), 1.0),
        last_price=_number(market.get("last_price_dollars")),
        volume=_number(volume),
        open_interest=_number(interest),
        status=STATUS.get(str(market.get("status") or "").lower(), "inactive"),
        updated_time=updated if isinstance(updated, str) else None,
        retrieved_at=retrieved_at,
    )
