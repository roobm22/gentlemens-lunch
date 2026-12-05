"""One observed value, wherever it came from (docs/data-sources.md).

An observation is a plain dict:

  value         number, or None when there is nothing usable (never 0 as a stand-in)
  unit          registry unit
  source        {"provider": registry provider id, "id": that provider's identifier}
  role          "primary" | "backup"
  observed_at   when the provider says the value was true; None when unknown
  retrieved_at  when we last retrieved it successfully; None when unknown
  freshness     "fresh" | "stale" | "closed_market" | "unknown"
  availability  "available" | "retained" (last valid value kept after a failure) | "unavailable"
  validation    "valid" | "invalid" | "flagged" (usable but needs a person)
  reason        warning or error text, or None

observed_at and retrieved_at are different facts: retrieving an old quote today
does not make the quote new. Nothing here fetches data or writes files.
"""
from __future__ import annotations

import datetime as dt
import math
from typing import Any

import sources

ROLES = ("primary", "backup")
FRESHNESS = ("fresh", "stale", "closed_market", "unknown")
AVAILABILITY = ("available", "retained", "unavailable")
VALIDATION = ("valid", "invalid", "flagged")
PRICES_PROVIDER = "yahoo_yfinance"  # the only writer of seasons/<ID>/prices.json today


def _instant(text: Any) -> dt.datetime | None:
    """A timezone-aware time from ISO text; None when it is absent or not usable."""
    if not isinstance(text, str):
        return None
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def validate_observation(obs: dict[str, Any]) -> dict[str, Any]:
    """Return the observation unchanged, or raise ValueError."""
    for field, allowed in (("role", ROLES), ("freshness", FRESHNESS),
                           ("availability", AVAILABILITY), ("validation", VALIDATION)):
        if obs[field] not in allowed:
            raise ValueError(f"observation {field}: {obs[field]!r} is not one of {', '.join(allowed)}")
    value = obs["value"]
    if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                              or not math.isfinite(value)):
        raise ValueError("observation value must be a finite number or None")
    if (value is None) != (obs["availability"] == "unavailable"):
        raise ValueError("an observation is 'unavailable' exactly when it has no value")
    if not obs["unit"] or not obs["source"].get("provider") or not obs["source"].get("id"):
        raise ValueError("observation needs a unit, a source provider and a source id")
    for field in ("observed_at", "retrieved_at"):
        if obs[field] is not None and _instant(obs[field]) is None:
            raise ValueError(f"observation {field} must be a timezone-qualified ISO time or None")
    return obs


def observation(*, value, unit: str, provider: str, identifier: str, role: str,
                observed_at: str | None = None, retrieved_at: str | None = None,
                freshness: str = "unknown", availability: str = "available",
                validation: str = "valid", reason: str | None = None) -> dict[str, Any]:
    return validate_observation({
        "value": value, "unit": unit, "source": {"provider": provider, "id": identifier}, "role": role,
        "observed_at": observed_at, "retrieved_at": retrieved_at, "freshness": freshness,
        "availability": availability, "validation": validation, "reason": reason,
    })


def freshness_of(instrument: dict[str, Any], retrieved_at: str | None,
                 now: dt.datetime | None) -> tuple[str, str | None]:
    """(freshness, why it is unknown). Only wall-clock thresholds are evaluated here.

    The age is measured from retrieval because the current feed records no observation time.
    TODO (Phase 6.2): exchange calendars, for the trading_hours and business_days thresholds
    and the closed_market state. Until then those instruments report "unknown".
    """
    retrieved = _instant(retrieved_at)
    if retrieved is None or now is None:
        return "unknown", "retrieval time unknown" if retrieved is None else "no evaluation time given"
    limit = instrument.get("freshness") or {}
    if instrument.get("calendar") != "crypto_24x7" or limit.get("basis") != "hours":
        return "unknown", "market calendar not evaluated yet"
    age = now - retrieved
    if age < dt.timedelta(0):
        return "unknown", "retrieval time is in the future"
    return ("fresh" if age <= dt.timedelta(hours=limit["max_age"]) else "stale"), None


def from_prices(registry: dict[str, Any], season: dict[str, Any], prices: dict[str, Any] | None,
                now: dt.datetime | None = None) -> dict[str, dict[str, Any]]:
    """{instrument id: observation} for the values prices.json holds or should hold for a season.

    Reads the existing format without changing it. A missing or unusable value is
    "unavailable" with value None. Instruments no price feed covers (the fed funds
    rate) are not listed.
    """
    prices = prices or {}
    mapping, _ = sources.season_mapping(registry, season)
    refresh = prices.get("refresh") or {}
    retained = set(refresh.get("retained") or [])
    # Files from before per-symbol times: every quote was retrieved at as_of (see fetch_prices.py).
    times = prices.get("retrieved_at") if "retrieved_at" in prices else prices.get("observed_at")
    out: dict[str, dict[str, Any]] = {}
    for refs in mapping.values():
        for iid in refs:
            instrument = registry["instruments"].get(iid)
            if instrument is None:
                continue  # an event
            source = next((s for s in instrument["sources"] if s["provider"] == PRICES_PROVIDER), None)
            if source is None:
                continue
            series, symbol = sources.series_of(instrument), instrument["symbol"]
            base = {"unit": source["unit"], "provider": PRICES_PROVIDER, "identifier": source["id"],
                    "role": "primary" if source["role"] == "primary" else "backup"}
            raw = (prices.get(series) or {}).get(symbol)
            usable = (isinstance(raw, (int, float)) and not isinstance(raw, bool)
                      and math.isfinite(raw) and raw > 0)
            if not usable:
                out[iid] = observation(
                    value=None, availability="unavailable", validation="invalid",
                    reason="no observation recorded" if raw is None else "recorded value is not usable",
                    **base)
                continue
            if times is None:
                retrieved = prices.get("as_of")
            else:
                retrieved = (times.get(series) or {}).get(symbol)
            retrieved = retrieved if _instant(retrieved) else None
            fresh, why = freshness_of(instrument, retrieved, now)
            kept = f"{series}:{symbol}" in retained
            reasons = ["latest refresh failed; last valid value kept" if kept else None, why]
            out[iid] = observation(
                value=raw, retrieved_at=retrieved, freshness=fresh,
                availability="retained" if kept else "available",
                reason="; ".join(r for r in reasons if r) or None, **base)
    return out
