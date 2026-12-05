"""When each market is open, and when an observation made at a given time goes stale.

The calendars live in data_sources.json ("calendars"). A trade date is a weekday that is
not a listed holiday; its session runs from "open" to "close" local time ("open" is on the
previous day when "opens_previous_day" is true, as on CME Globex). A calendar marked
"always_open" never closes. Nothing outside "coverage" is guessed: the answer is None.

The results are fixed instants that depend only on the observation and the calendar, so a
rebuild gives the same file and the browser can judge freshness at the time of viewing.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Iterator
from zoneinfo import ZoneInfo

UTC = dt.timezone.utc
# freshness basis -> hours of open time that one unit of max_age stands for
HOURS_PER_UNIT = {"hours": 1, "trading_hours": 1, "business_days": 24}


def _local(day: dt.date, clock: str, zone: ZoneInfo) -> dt.datetime:
    if clock == "24:00":
        day, clock = day + dt.timedelta(days=1), "00:00"
    return dt.datetime.combine(day, dt.time.fromisoformat(clock), zone).astimezone(UTC)


def coverage(calendars: dict[str, Any]) -> tuple[dt.date, dt.date]:
    span = calendars["coverage"]
    return dt.date.fromisoformat(span["from"]), dt.date.fromisoformat(span["to"])


def sessions(calendar: dict[str, Any], span: tuple[dt.date, dt.date],
             start: dt.date) -> Iterator[tuple[dt.datetime, dt.datetime]]:
    """(open, close) in UTC for each trade date from `start` to the end of the covered span."""
    zone = ZoneInfo(calendar["timezone"])
    holidays = set(calendar["holidays"])
    early = calendar.get("early_closes") or {}
    day = max(start, span[0])
    while day <= span[1]:
        iso = day.isoformat()
        if day.weekday() < 5 and iso not in holidays:
            opening = day - dt.timedelta(days=1) if calendar.get("opens_previous_day") else day
            yield (_local(opening, calendar["open"], zone),
                   _local(day, early.get(iso, calendar["close"]), zone))
        day += dt.timedelta(days=1)


def marks(calendars: dict[str, Any], name: str, observed: dt.datetime,
          freshness: dict[str, Any]) -> dict[str, dt.datetime | None] | None:
    """When a value observed at `observed` becomes stale, and when it counts as the close.

    {"stale_after": the instant after which open time since `observed` exceeds the limit,
     "closed_from"/"closed_until": the closed period during which this value is the last
     session's value (None unless it was observed at or after that session's close)}

    None when the calendar does not cover the needed dates.
    """
    calendar = calendars.get(name)
    if calendar is None:
        return None
    basis = freshness["basis"]
    need = dt.timedelta(hours=freshness["max_age"] * HOURS_PER_UNIT[basis])
    out: dict[str, dt.datetime | None] = {"stale_after": None, "closed_from": None, "closed_until": None}
    if calendar.get("always_open"):
        out["stale_after"] = observed + need
        return out

    span = coverage(calendars)
    local_day = observed.astimezone(ZoneInfo(calendar["timezone"])).date()
    if not span[0] <= local_day <= span[1]:
        return None
    tolerance = dt.timedelta(minutes=calendar.get("close_tolerance_minutes", 0))
    previous_close = None
    placed = basis != "trading_hours"  # only markets "close"; a business day does not
    # A week before the observation always includes the session that closed before it.
    for opens, closes in sessions(calendar, span, local_day - dt.timedelta(days=7)):
        if not placed and observed < closes - tolerance:
            # The first session still running, or yet to run, when the value was observed.
            if observed < opens:
                out["closed_from"] = max(observed, previous_close) if previous_close else observed
                out["closed_until"] = opens
            placed = True
        previous_close = closes
        if closes <= observed:
            continue
        start = max(opens, observed)
        if closes - start >= need:
            out["stale_after"] = start + need
            return out
        need -= closes - start
    return None  # ran past the covered dates


def state(found: dict[str, dt.datetime | None], now: dt.datetime) -> str:
    """"fresh", "closed_market" or "stale" at `now`, from the result of marks()."""
    if found["closed_until"] and found["closed_from"] <= now < found["closed_until"]:
        return "closed_market"
    return "fresh" if now <= found["stale_after"] else "stale"
