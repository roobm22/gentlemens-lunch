"""Decide whether market quotes can be read as probabilities (docs/phase6-data-automation-plan.md §6.3).

Provider neutral and pure: quotes and settings come in, probabilities come out. It reads no
files, uses no network and never sees a contestant's prediction. A quote that fails a rule
yields no value at all, never 0, plus a state that says why.

Prices are on a 0-1 scale (0.05 is 5 cents on a 1-dollar contract). The thresholds are
configurable defaults ("probability" in data_sources.json), not evidence that a market price
is an accurate probability.
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, fields, replace
from typing import Any, Mapping, Sequence

OK = "ok"
STALE = "stale"                    # older than the stale limit: still used, with a warning
EXPIRED = "expired"                # older than the expiry limit: not used
MISSING_MARKET = "missing_market"
LOW_LIQUIDITY = "low_liquidity"
WIDE_SPREAD = "wide_spread"
INCONSISTENT = "inconsistent"
AMBIGUOUS_MAPPING = "ambiguous_mapping"
CLOSED_MARKET = "closed_market"
SETTLED_MARKET = "settled_market"
INCOMPATIBLE_DEFINITION = "incompatible_definition"

STATES = (OK, STALE, EXPIRED, MISSING_MARKET, LOW_LIQUIDITY, WIDE_SPREAD, INCONSISTENT,
          AMBIGUOUS_MAPPING, CLOSED_MARKET, SETTLED_MARKET, INCOMPATIBLE_DEFINITION)
USABLE = (OK, STALE)
# When several markets of one event fail, the event takes the first of these.
EVENT_PRECEDENCE = (AMBIGUOUS_MAPPING, MISSING_MARKET, SETTLED_MARKET, CLOSED_MARKET, EXPIRED,
                    INCONSISTENT, WIDE_SPREAD, LOW_LIQUIDITY)

CLIPPED = "clipped_minor_inconsistency"  # a small negative runner-up was set to 0
NOT_OPEN = "not_open"                    # not trading, and not known to be closed or settled

# Neutral quote statuses. Anything else is treated as not open.
OPEN_STATUSES = ("open", "active")
CLOSED_STATUSES = ("closed",)
SETTLED_STATUSES = ("settled",)

CLOCK_SKEW = dt.timedelta(minutes=10)
EPS = 1e-9


@dataclass(frozen=True)
class Quote:
    """One market at one retrieval. `last_price` is recorded but never used as a probability."""

    market_id: str
    outcome: str
    bid: float | None
    ask: float | None
    last_price: float | None
    volume: float | None
    open_interest: float | None
    status: str
    updated_time: str | None   # the provider's own time for the quote
    retrieved_at: str | None   # when we fetched it


QUOTE_FIELDS = tuple(f.name for f in fields(Quote))


def quote_from_dict(data: Any) -> Quote:
    """A Quote from a snapshot row; ValueError when a field is missing or unknown."""
    if not isinstance(data, dict) or set(data) != set(QUOTE_FIELDS):
        raise ValueError(f"a quote needs exactly these fields: {', '.join(QUOTE_FIELDS)}")
    if not all(isinstance(data[k], str) and data[k] for k in ("market_id", "status")):
        raise ValueError("a quote needs a market_id and a status")
    return Quote(**data)


# ---------------------------------------------------------------- settings

@dataclass(frozen=True)
class Settings:
    max_spread: float
    min_volume: float
    min_open_interest: float
    stale_after_hours: float
    expire_after_hours: float
    observation_window_minutes: float
    event_sum_per_place: tuple[float, float]   # a band per winning place: winner 1x, finalists 2x
    runner_up_tolerance: float
    min_comparable_questions: int


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def settings_problems(block: Any) -> list[str]:
    """Problems with the "probability" block, each starting with '.field' or ':'."""
    if not isinstance(block, dict):
        return [": expected an object"]
    names = {f.name for f in fields(Settings)}
    problems = [f".{n}: missing" for n in sorted(names - set(block))]
    problems += [f".{n}: unknown field" for n in sorted(set(block) - names - {"provider"})]
    for name in sorted(names & set(block) - {"event_sum_per_place"}):
        if not _number(block[name]) or block[name] < 0:
            problems.append(f".{name}: must be a number of 0 or more")
    band = block.get("event_sum_per_place")
    if "event_sum_per_place" in block and not (
            isinstance(band, list) and len(band) == 2 and all(map(_number, band)) and 0 < band[0] <= 1 <= band[1]):
        problems.append(".event_sum_per_place: must be [low, high] around 1")
    if not problems and block["stale_after_hours"] > block["expire_after_hours"]:
        problems.append(".stale_after_hours: must not exceed expire_after_hours")
    if not problems and not (isinstance(block["min_comparable_questions"], int)
                             and block["min_comparable_questions"] >= 1):
        problems.append(".min_comparable_questions: must be a whole number of 1 or more")
    return problems


def load_settings(block: Any) -> Settings:
    problems = settings_problems(block)
    if problems:
        raise ValueError("probability settings: " + "; ".join(p.lstrip(".: ") for p in problems))
    values = {f.name: block[f.name] for f in fields(Settings)}
    values["event_sum_per_place"] = tuple(values["event_sum_per_place"])
    return Settings(**values)


# ---------------------------------------------------------------- results

@dataclass(frozen=True)
class Probability:
    state: str
    value: float | None = None       # used in calculations; None unless the state is usable
    midpoint: float | None = None    # the observed bid/ask midpoint, before normalization
    normalized: bool = False         # True when `value` was rescaled across a complete event
    observed_at: dt.datetime | None = None
    retrieved_at: dt.datetime | None = None
    flags: tuple[str, ...] = ()
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.state not in STATES:
            raise ValueError(f"unknown probability state {self.state!r}")
        if (self.value is not None) != (self.state in USABLE):
            raise ValueError("a probability has a value exactly when its state is usable")

    @property
    def usable(self) -> bool:
        return self.state in USABLE


def unavailable(state: str, reason: str, **extra: Any) -> Probability:
    return Probability(state=state, reason=reason, **extra)


def _instant(text: Any) -> dt.datetime | None:
    if not isinstance(text, str):
        return None
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(dt.timezone.utc) if parsed.tzinfo else None


def _price(value: Any) -> bool:
    return _number(value) and 0 < value < 1


def market_probability(quotes: Sequence[Quote], settings: Settings, now: dt.datetime) -> Probability:
    """One market's midpoint, or why it has none. `quotes` holds every row seen for the market id."""
    if not quotes:
        return unavailable(MISSING_MARKET, "no quote for the market")
    if len(quotes) > 1:
        return unavailable(AMBIGUOUS_MAPPING, "the market appears more than once in the snapshot")
    quote = quotes[0]
    status = str(quote.status).lower()
    if status in SETTLED_STATUSES:
        return unavailable(SETTLED_MARKET, "the market is settled")
    if status in CLOSED_STATUSES:
        return unavailable(CLOSED_MARKET, "the market is closed")
    if status not in OPEN_STATUSES:
        return unavailable(CLOSED_MARKET, "the market is not open", flags=(NOT_OPEN,))

    retrieved = _instant(quote.retrieved_at)
    updated = _instant(quote.updated_time)
    if retrieved is None or (quote.updated_time is not None and updated is None):
        return unavailable(INCONSISTENT, "the quote times are missing or unreadable")
    if max(retrieved, updated or retrieved) > now + CLOCK_SKEW:
        return unavailable(INCONSISTENT, "the quote is dated in the future")
    observed = min(retrieved, updated or retrieved)  # retrieving an old quote does not make it new
    times = {"observed_at": observed, "retrieved_at": retrieved}
    age = now - observed
    if age > dt.timedelta(hours=settings.expire_after_hours):
        return unavailable(EXPIRED, f"older than {settings.expire_after_hours:g} hours", **times)

    if quote.bid in (None, 0) or quote.ask in (None, 1):
        return unavailable(LOW_LIQUIDITY, "no bid or no ask", **times)
    if not (_price(quote.bid) and _price(quote.ask)) or quote.bid > quote.ask:
        return unavailable(INCONSISTENT, "bid and ask are out of range or crossed", **times)
    if quote.ask - quote.bid > settings.max_spread + EPS:
        return unavailable(WIDE_SPREAD, "the bid/ask spread is over the limit", **times)
    liquid = ((_number(quote.volume) and quote.volume >= settings.min_volume)
              or (_number(quote.open_interest) and quote.open_interest >= settings.min_open_interest))
    if not liquid:  # a tight spread alone is not evidence that anyone trades it
        return unavailable(LOW_LIQUIDITY, "volume and open interest are below the floor or unknown", **times)

    midpoint = (quote.bid + quote.ask) / 2
    stale = age > dt.timedelta(hours=settings.stale_after_hours)
    return Probability(
        state=STALE if stale else OK, value=midpoint, midpoint=midpoint,
        flags=() if quote.updated_time is not None else ("age_from_retrieval",),
        reason=f"older than {settings.stale_after_hours:g} hours" if stale else None, **times)


# ---------------------------------------------------------------- events

@dataclass(frozen=True)
class Event:
    """A set of mutually exclusive outcomes filling `places` places (1 winner, 2 finalists)."""

    state: str
    outcomes: Mapping[str, Probability]  # by answer; usable only when the whole set passed
    own: Mapping[str, Probability]       # by answer; each market judged on its own
    midpoint_sum: float | None = None
    reason: str | None = None

    @property
    def usable(self) -> bool:
        return self.state in USABLE


def _failed_event(state: str, reason: str, own: Mapping[str, Probability],
                  midpoint_sum: float | None = None) -> Event:
    outcomes = {a: (unavailable(state, reason, midpoint=p.midpoint, observed_at=p.observed_at,
                                retrieved_at=p.retrieved_at, flags=p.flags) if p.usable else p)
                for a, p in own.items()}
    return Event(state=state, outcomes=outcomes, own=own, midpoint_sum=midpoint_sum, reason=reason)


def _same_window(times: Sequence[dt.datetime], settings: Settings) -> bool:
    return max(times) - min(times) <= dt.timedelta(minutes=settings.observation_window_minutes)


def evaluate_event(markets: Mapping[str, str], quotes: Mapping[str, Sequence[Quote]], places: int,
                   settings: Settings, now: dt.datetime) -> Event:
    """Judge a complete outcome set (answer -> market id) and normalize it.

    Every outcome must have an acceptable quote from one observation window, and the midpoints must
    sum to within the band times `places`. Only then are they rescaled to sum to exactly `places`
    (p = midpoint * places / sum). An incomplete or incompatible set is never rescaled."""
    own = {answer: market_probability(quotes.get(mid) or (), settings, now) for answer, mid in markets.items()}
    if not own:
        return _failed_event(MISSING_MARKET, "no markets are mapped", own)
    if len(set(markets.values())) != len(markets):
        return _failed_event(AMBIGUOUS_MAPPING, "one market is mapped to two outcomes", own)
    bad = [p.state for p in own.values() if not p.usable]
    if bad:
        state = min(bad, key=EVENT_PRECEDENCE.index)
        return _failed_event(state, f"{len(bad)} of {len(own)} markets in the event are unusable", own)
    if not _same_window([p.retrieved_at for p in own.values()], settings):
        return _failed_event(INCONSISTENT, "the event's quotes come from different observation windows", own)
    total = sum(p.midpoint for p in own.values())
    low, high = (bound * places for bound in settings.event_sum_per_place)
    if not low - EPS <= total <= high + EPS:
        # Reasons can reach a published file, so they never quote a price or a market id.
        return _failed_event(INCONSISTENT, "the event's midpoints sum outside the accepted band", own, total)
    scaled = {a: p.midpoint * places / total for a, p in own.items()}
    if any(v > 1 + EPS for v in scaled.values()):
        return _failed_event(INCONSISTENT, "a normalized probability would exceed 1", own, total)
    state = STALE if any(p.state == STALE for p in own.values()) else OK
    oldest = min(p.observed_at for p in own.values())  # every value depends on the whole set
    outcomes = {a: replace(p, state=state, value=min(scaled[a], 1.0), normalized=True, observed_at=oldest,
                           reason="includes a stale quote" if state == STALE else None)
                for a, p in own.items()}
    return Event(state=state, outcomes=outcomes, own=own, midpoint_sum=total)


def derive_runner_up(win: Probability, finalist: Probability, settings: Settings) -> Probability:
    """P(runner-up) = P(reaches the final) - P(wins), for markets about the same final.

    A result more negative than the tolerance means the two markets disagree: no value. A smaller
    negative is set to 0 and flagged, never silently."""
    for source in (win, finalist):
        if not source.usable:
            return unavailable(source.state, source.reason or "source probability unavailable")
    if not _same_window([win.retrieved_at, finalist.retrieved_at], settings):
        return unavailable(INCONSISTENT, "winner and finalist quotes come from different observation windows")
    difference = finalist.value - win.value
    if difference < -settings.runner_up_tolerance - EPS:
        return unavailable(INCONSISTENT, "reaching the final is priced below winning it")
    flags = tuple(sorted(set(win.flags) | set(finalist.flags)))
    reason = None
    if difference < 0:
        if difference < -EPS:
            flags += (CLIPPED,)
            reason = "a small negative runner-up probability was set to 0"
        difference = 0.0
    return Probability(
        state=STALE if STALE in (win.state, finalist.state) else OK, value=difference, normalized=True,
        observed_at=min(win.observed_at, finalist.observed_at),
        retrieved_at=min(win.retrieved_at, finalist.retrieved_at), flags=flags, reason=reason)
