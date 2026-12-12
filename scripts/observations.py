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

import market_hours
import sources

ROLES = ("primary", "backup")
FRESHNESS = ("fresh", "stale", "closed_market", "unknown")
AVAILABILITY = ("available", "retained", "unavailable")
VALIDATION = ("valid", "invalid", "flagged")
PRICES_PROVIDER = "yahoo_yfinance"  # the primary feed; assumed when prices.json names no provider
CLOCK_SKEW = dt.timedelta(minutes=10)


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


def freshness_marks(instrument: dict[str, Any], observed_at: str | None, retrieved_at: str | None,
                    calendars: dict[str, Any] | None) -> tuple[dict[str, Any] | None, str | None]:
    """(marks, note). Age runs from the provider's observation time; for wall-clock or business-day
    checks without an observation time it falls back to retrieval. For trading-hours quotes, an
    unknown observation time reports unknown freshness rather than treating retrieval as trade time."""
    limit = instrument.get("freshness") or {}
    basis = limit.get("basis")
    if basis not in market_hours.HOURS_PER_UNIT:
        return None, "no freshness rule for this value"
    observed = _instant(observed_at)
    if observed is None and basis == "trading_hours":
        return None, "observation time unknown"
    basis_time = observed or _instant(retrieved_at)
    if basis_time is None:
        return None, "retrieval time unknown"
    note = None if observed else "observation time unknown; age measured from retrieval"
    if not calendars:
        return None, "no market calendar"
    found = market_hours.marks(calendars, instrument.get("calendar"), basis_time, limit)
    if found is None:
        return None, "the market calendar does not cover these dates"
    return {**found, "basis_time": basis_time}, note


def freshness_of(instrument: dict[str, Any], retrieved_at: str | None, now: dt.datetime | None, *,
                 observed_at: str | None = None,
                 calendars: dict[str, Any] | None = None) -> tuple[str, str | None]:
    """(freshness, note) at `now`: "fresh", "stale", "closed_market" or "unknown".

    A value is judged by its age in the market's own open time (data_sources.json
    "calendars"), never by whether it changed. While the market is closed, a value observed
    at or after the last session close is "closed_market".
    """
    if now is None:
        return "unknown", "no evaluation time given"
    found, note = freshness_marks(instrument, observed_at, retrieved_at, calendars)
    if found is None:
        return "unknown", note
    if now < found["basis_time"] - CLOCK_SKEW:
        return "unknown", "observation time is in the future"
    return market_hours.state(found, now), note


def from_prices(registry: dict[str, Any], season: dict[str, Any], prices: dict[str, Any] | None,
                now: dt.datetime | None = None) -> dict[str, dict[str, Any]]:
    """{instrument id: observation} for the values prices.json holds or should hold for a season.

    Reads the file without changing it. A missing or unusable value is "unavailable" with
    value None. A policy rate is read from "rate_checks"; it is never in "latest".
    """
    prices = prices or {}
    mapping, _ = sources.season_mapping(registry, season)
    refresh = prices.get("refresh") or {}
    retained = set(refresh.get("retained") or [])
    flagged = {(f.get("series"), f.get("symbol")) for f in prices.get("flags") or []}
    # Files from before per-symbol times: every quote was retrieved at as_of (see fetch_prices.py).
    times = prices.get("retrieved_at") if "retrieved_at" in prices else prices.get("observed_at")
    out: dict[str, dict[str, Any]] = {}
    for refs in mapping.values():
        for iid in refs:
            instrument = registry["instruments"].get(iid)
            if instrument is None:
                continue  # an event
            series, symbol = sources.series_of(instrument), instrument["symbol"]
            if instrument["asset_class"] == "policy_rate":
                check = (prices.get("rate_checks") or {}).get(iid)
                if check:
                    fresh, why = freshness_of(instrument, check.get("retrieved_at"), now,
                                              observed_at=check.get("observed_at"),
                                              calendars=registry.get("calendars"))
                    out[iid] = observation(
                        value=check["value"], unit=instrument["unit"], provider=check["provider"],
                        identifier=check["id"], role=check["role"], observed_at=check.get("observed_at"),
                        retrieved_at=check.get("retrieved_at"), freshness=fresh, reason=why)
                continue
            meta = ((prices.get("observations") or {}).get(series) or {}).get(symbol) or {}
            provider = meta.get("provider") or PRICES_PROVIDER
            source = next((s for s in instrument["sources"] if s["provider"] == provider), None)
            if source is None:
                continue
            role = meta.get("role") or ("primary" if source["role"] == "primary" else "backup")
            base = {"unit": source["unit"], "provider": provider, "identifier": source["id"], "role": role}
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
            observed = meta.get("observed_at")
            observed = observed if _instant(observed) else None
            fresh, why = freshness_of(instrument, retrieved, now, observed_at=observed,
                                      calendars=registry.get("calendars"))
            kept = f"{series}:{symbol}" in retained
            reasons = ["latest refresh failed; last valid value kept" if kept else None, why]
            out[iid] = observation(
                value=raw, observed_at=observed, retrieved_at=retrieved, freshness=fresh,
                availability="retained" if kept else "available",
                validation="flagged" if (series, symbol) in flagged else "valid",
                reason="; ".join(r for r in reasons if r) or None, **base)
    return out


def _stamp(instant: dt.datetime | None) -> str | None:
    return instant.astimezone(dt.timezone.utc).isoformat(timespec="seconds") if instant else None


def site_view(registry: dict[str, Any], obs: dict[str, Any] | None,
              instrument: dict[str, Any]) -> dict[str, Any]:
    """What the Markets tab needs about one observation. No wall-clock time goes in: the
    page compares "closed_from", "closed_until" and "stale_after" with the viewer's clock."""
    if not obs or obs["value"] is None:
        return {"available": False}
    provider = (registry.get("providers") or {}).get(obs["source"]["provider"]) or {}
    found, _ = freshness_marks(instrument, obs["observed_at"], obs["retrieved_at"], registry.get("calendars"))
    found = found or {}
    return {
        "available": True,
        "observed_at": obs["observed_at"],
        "retrieved_at": obs["retrieved_at"],
        "source": provider.get("label") or provider.get("name") or obs["source"]["provider"],
        "backup": obs["role"] == "backup",
        "retained": obs["availability"] == "retained",
        **{key: _stamp(found.get(key)) for key in ("stale_after", "closed_from", "closed_until")},
    }


def rate_references(registry: dict[str, Any], season: dict[str, Any],
                    prices: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """{category id: {"reference", "reference_text"}} from the latest federalreserve.gov check.

    Display and projections only: the manual reference in season.json becomes a fallback for
    when no check has run, and the result itself stays manual and certified.
    """
    checks = (prices or {}).get("rate_checks") or {}
    mapping, _ = sources.season_mapping(registry, season)
    out: dict[str, dict[str, Any]] = {}
    for cat in season.get("categories") or []:
        for iid in mapping.get(cat.get("id")) or []:
            instrument = (registry.get("instruments") or {}).get(iid) or {}
            check = checks.get(iid)
            if instrument.get("asset_class") != "policy_rate" or not check \
                    or not isinstance(check.get("value"), (int, float)):
                continue
            value = float(check["value"])
            text = f"{value:.2f}%"
            if isinstance(check.get("range_lower"), (int, float)):
                text += f" (range {float(check['range_lower']):.2f}-{value:.2f}%)"
            out[cat["id"]] = {"reference": value, "reference_text": text}
            break
    return out


def apply_rate_references(categories: list[dict[str, Any]], refs: dict[str, dict[str, Any]]) -> None:
    """Replace the manual reference of each category in refs, in place."""
    for cat in categories:
        if cat.get("id") in refs:
            cat.update(refs[cat["id"]])
