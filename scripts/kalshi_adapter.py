"""DISABLED SCAFFOLDING: turn one Kalshi-shaped market object into a neutral Quote.

A pure function. There is deliberately no HTTP client here or anywhere else in the
repository, nothing schedules or imports this module outside its tests, and the provider is
"disabled_pending_authorization" with every data_use flag off in data_sources.json.

The field names, status values and result values below follow the provider's public
documentation as recalled at design time and have NOT been confirmed against a live or recorded
response: confirm them before any use. A missing or unreadable field becomes None. For
probabilities.py a missing bid counts as 0 and a missing ask leaves the market without a price,
so an unreadable bid also drops the ask. Tests use hand-written objects only.
"""
from __future__ import annotations

import math
from typing import Any

from probabilities import Quote

# Provider status -> neutral status. Anything unlisted is "inactive" (not usable). A disputed
# determination is treated as closed: its result is not relied on.
STATUS = {"active": "open", "open": "open", "closed": "closed", "disputed": "closed",
          "determined": "settled", "amended": "settled", "finalized": "settled", "settled": "settled"}
RESULT = ("yes", "no")  # any other result (empty, scalar, void) is no result


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def to_quote(market: dict[str, Any], retrieved_at: str) -> Quote:
    """One market object plus the time we fetched it. Only "*_dollars" price fields are read:
    guessing between cent and dollar fields could be wrong by a factor of 100."""
    ticker = market.get("ticker")
    if not isinstance(ticker, str) or not ticker:
        raise ValueError("a market object needs a ticker")
    volume = market.get("volume_fp", market.get("volume"))
    interest = market.get("open_interest_fp", market.get("open_interest"))
    updated = market.get("updated_time")
    bid = _number(market.get("yes_bid_dollars"))  # 0 is a real bid: nobody is buying
    ask = _number(market.get("yes_ask_dollars"))
    if ask == 1.0 or (bid is None and market.get("yes_bid_dollars") is not None):
        ask = None  # an empty ask side, or a bid we cannot read: no price
    result = str(market.get("result") or "").lower()
    return Quote(
        market_id=ticker,
        outcome=str(market.get("yes_sub_title") or ""),
        bid=bid,
        ask=ask,
        last_price=_number(market.get("last_price_dollars")),
        volume=_number(volume),
        open_interest=_number(interest),
        status=STATUS.get(str(market.get("status") or "").lower(), "inactive"),
        updated_time=updated if isinstance(updated, str) else None,
        retrieved_at=retrieved_at,
        result=result if result in RESULT else None,
    )
