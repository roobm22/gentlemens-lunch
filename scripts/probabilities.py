"""Decide whether market quotes can be read as probabilities (docs/archive/phase6-data-automation-plan.md §6.3).

Provider neutral and pure: quotes and settings come in, probabilities come out. It reads no
files, uses no network and never sees a contestant's prediction. A quote that fails a rule
yields no value at all, never 0, plus a state that says why. The only exact 0 or 1 is a market
settlement with a yes or no result, which is labelled as such and is never an official result.

Two questions are kept apart. A market with a midpoint, or settled yes or no, lets its event be
normalized. Its own value is usable only if it also passes the spread and liquidity rules.

A question may opt in to a labelled rough estimate for a thin market (`rough_event`): looser
spread and sum limits, applied only on top of a strict evaluation that failed for thinness.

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
ELIMINATED = "eliminated_per_market"          # settled "no": exactly 0
SETTLED_YES = "settled_yes_per_market"        # settled "yes": exactly 1

SETTLEMENTS = (ELIMINATED, SETTLED_YES)  # also flags, so a value derived from one stays labelled
STATES = (OK, STALE, EXPIRED, MISSING_MARKET, LOW_LIQUIDITY, WIDE_SPREAD, INCONSISTENT,
          AMBIGUOUS_MAPPING, CLOSED_MARKET, SETTLED_MARKET, INCOMPATIBLE_DEFINITION, *SETTLEMENTS)
USABLE = (OK, STALE, *SETTLEMENTS)
# When several markets leave one event incomplete, the event takes the first of these.
EVENT_PRECEDENCE = (AMBIGUOUS_MAPPING, MISSING_MARKET, SETTLED_MARKET, CLOSED_MARKET, EXPIRED,
                    INCONSISTENT, LOW_LIQUIDITY)

CLIPPED = "clipped_minor_inconsistency"  # a small negative runner-up was set to 0
NOT_OPEN = "not_open"                    # not trading, and not known to be closed or settled
RUNNER_UP_ESTIMATED = "runner_up_estimated"  # runner-up derived from a model rather than a direct finalist market
ROUGH_ESTIMATE = "rough_estimate_thin_market"  # a thin market read under a question's opt-in rough limits

# Neutral quote statuses. Anything else is treated as not open.
OPEN_STATUSES = ("open", "active")
CLOSED_STATUSES = ("closed",)
SETTLED_STATUSES = ("settled",)
# A neutral quote's `result`, read only when the status is settled.
RESULTS = {"no": (ELIMINATED, 0.0, "0 from market settlement, not an official result"),
           "yes": (SETTLED_YES, 1.0, "1 from market settlement, not an official result")}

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
    result: str | None = None  # "yes" or "no" once settled that way; otherwise None


QUOTE_FIELDS = tuple(f.name for f in fields(Quote))


def quote_from_dict(data: Any) -> Quote:
    """A Quote from a snapshot row; ValueError when a field is missing or unknown."""
    if not isinstance(data, dict) or set(data) != set(QUOTE_FIELDS):
        raise ValueError(f"a quote needs exactly these fields: {', '.join(QUOTE_FIELDS)}")
    if not all(isinstance(data[k], str) and data[k] for k in ("market_id", "status")):
        raise ValueError("a quote needs a market_id and a status")
    if data["result"] not in (None, *RESULTS):
        raise ValueError("a quote's result must be 'yes', 'no' or null")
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


@dataclass(frozen=True)
class RoughSettings:
    """One question's opt-in ("rough_estimate" in market_map.json). The liquidity floor is not loosened."""

    max_spread: float
    event_sum_band: tuple[float, float]


def rough_settings_problems(block: Any) -> list[str]:
    """Problems with a "rough_estimate" block."""
    names = {f.name for f in fields(RoughSettings)}
    if not isinstance(block, dict) or set(block) != names:
        return [f"needs exactly these fields: {', '.join(sorted(names))}"]
    problems = []
    if not (_number(block["max_spread"]) and 0 < block["max_spread"] < 1):
        problems.append("max_spread must be a number between 0 and 1")
    band = block["event_sum_band"]
    if not (isinstance(band, list) and len(band) == 2 and all(map(_number, band)) and 0 < band[0] <= 1 <= band[1]):
        problems.append("event_sum_band must be [low, high] around 1")
    return problems


def load_rough_settings(block: Any) -> RoughSettings:
    problems = rough_settings_problems(block)
    if problems:
        raise ValueError("rough_estimate: " + "; ".join(problems))
    return RoughSettings(max_spread=block["max_spread"], event_sum_band=tuple(block["event_sum_band"]))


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


def _is_stale(observed: dt.datetime, settings: Settings, now: dt.datetime) -> bool:
    return now - observed > dt.timedelta(hours=settings.stale_after_hours)


def market_probability(quotes: Sequence[Quote], settings: Settings, now: dt.datetime) -> Probability:
    """One market's midpoint or settlement, or why it has neither. `quotes` holds every row seen
    for the market id.

    A missing bid counts as 0; without an ask below 1 there is no midpoint. A result that fails
    only the spread or liquidity rule has no value but keeps its `midpoint` for its event."""
    if not quotes:
        return unavailable(MISSING_MARKET, "no quote for the market")
    if len(quotes) > 1:
        return unavailable(AMBIGUOUS_MAPPING, "the market appears more than once in the snapshot")
    quote = quotes[0]
    status = str(quote.status).lower()
    settled = status in SETTLED_STATUSES
    if status in CLOSED_STATUSES:
        return unavailable(CLOSED_MARKET, "the market is closed")
    if not settled and status not in OPEN_STATUSES:
        return unavailable(CLOSED_MARKET, "the market is not open", flags=(NOT_OPEN,))
    if settled and quote.result not in RESULTS:
        return unavailable(SETTLED_MARKET, "the market is settled without a yes or no result")

    retrieved = _instant(quote.retrieved_at)
    updated = _instant(quote.updated_time)
    if retrieved is None or (quote.updated_time is not None and updated is None):
        return unavailable(INCONSISTENT, "the quote times are missing or unreadable")
    if max(retrieved, updated or retrieved) > now + CLOCK_SKEW:
        return unavailable(INCONSISTENT, "the quote is dated in the future")
    if not settled and quote.result is not None:
        return unavailable(INCONSISTENT, "an open market carries a result")
    # Retrieving an old quote does not make it new. A settlement does not age, but our look at it does.
    observed = retrieved if settled else min(retrieved, updated or retrieved)
    times = {"observed_at": observed, "retrieved_at": retrieved}
    if now - observed > dt.timedelta(hours=settings.expire_after_hours):
        return unavailable(EXPIRED, f"older than {settings.expire_after_hours:g} hours", **times)
    stale = _is_stale(observed, settings, now)
    if settled:
        state, value, label = RESULTS[quote.result]
        return Probability(state=state, value=value, flags=(state, STALE) if stale else (state,),
                           reason=label, **times)

    bid = 0 if quote.bid is None else quote.bid
    if quote.ask is None or (_number(quote.ask) and quote.ask >= 1):
        return unavailable(LOW_LIQUIDITY, "no ask", **times)
    if not (_number(bid) and _number(quote.ask) and 0 <= bid <= quote.ask and 0 < quote.ask < 1):
        return unavailable(INCONSISTENT, "bid and ask are out of range or crossed", **times)
    midpoint = (bid + quote.ask) / 2
    flags = () if quote.updated_time is not None else ("age_from_retrieval",)
    counted = {"midpoint": midpoint, "flags": flags, **times}
    if quote.ask - bid > settings.max_spread + EPS:
        return unavailable(WIDE_SPREAD, "the bid/ask spread is over the limit", **counted)
    liquid = ((_number(quote.volume) and quote.volume >= settings.min_volume)
              or (_number(quote.open_interest) and quote.open_interest >= settings.min_open_interest))
    if not liquid:  # a tight spread alone is not evidence that anyone trades it
        return unavailable(LOW_LIQUIDITY, "volume and open interest are below the floor or unknown", **counted)

    return Probability(
        state=STALE if stale else OK, value=midpoint,
        reason=f"older than {settings.stale_after_hours:g} hours" if stale else None, **counted)


# ---------------------------------------------------------------- events

@dataclass(frozen=True)
class Event:
    """A set of mutually exclusive outcomes filling `places` places (1 winner, 2 finalists)."""

    state: str
    outcomes: Mapping[str, Probability]  # by answer; usable only when the whole set passed
    own: Mapping[str, Probability]       # by answer; each market judged on its own
    midpoint_sum: float | None = None    # of the unsettled outcomes
    reason: str | None = None
    outside_band: bool = False           # failed only because the midpoints sum outside the band

    @property
    def usable(self) -> bool:
        return self.state in USABLE


def _failed_event(state: str, reason: str, own: Mapping[str, Probability],
                  midpoint_sum: float | None = None, outside_band: bool = False) -> Event:
    outcomes = {a: (unavailable(state, reason, midpoint=p.midpoint, observed_at=p.observed_at,
                                retrieved_at=p.retrieved_at, flags=p.flags) if p.usable else p)
                for a, p in own.items()}
    return Event(state=state, outcomes=outcomes, own=own, midpoint_sum=midpoint_sum, reason=reason,
                 outside_band=outside_band)


def _same_window(times: Sequence[dt.datetime], settings: Settings) -> bool:
    return max(times) - min(times) <= dt.timedelta(minutes=settings.observation_window_minutes)


def evaluate_event(markets: Mapping[str, str], quotes: Mapping[str, Sequence[Quote]], places: int,
                   settings: Settings, now: dt.datetime) -> Event:
    """Judge a complete outcome set (answer -> market id) and normalize it.

    Every outcome needs a midpoint or a yes/no settlement, all from one observation window;
    otherwise the set is incomplete and nothing in it gets a value. Settled outcomes keep their
    exact 0 or 1 and each "yes" fills one place. The unsettled midpoints must sum to within the
    band times the places left, and only then are they rescaled to fill exactly those places
    (p = midpoint * left / sum). An outcome that failed only the spread or liquidity rule is
    counted in that sum and still gets no value of its own."""
    own = {answer: market_probability(quotes.get(mid) or (), settings, now) for answer, mid in markets.items()}
    if not own:
        return _failed_event(MISSING_MARKET, "no markets are mapped", own)
    if len(set(markets.values())) != len(markets):
        return _failed_event(AMBIGUOUS_MAPPING, "one market is mapped to two outcomes", own)
    bad = [p.state for p in own.values() if p.midpoint is None and p.state not in SETTLEMENTS]
    if bad:
        state = min(bad, key=EVENT_PRECEDENCE.index)
        return _failed_event(state, f"{len(bad)} of {len(own)} markets in the event have no price", own)
    if not _same_window([p.retrieved_at for p in own.values()], settings):
        return _failed_event(INCONSISTENT, "the event's quotes come from different observation windows", own)
    priced = {a: p.midpoint for a, p in own.items() if p.state not in SETTLEMENTS}
    left = places - sum(p.state == SETTLED_YES for p in own.values())
    total = sum(priced.values())
    low, high = (bound * left for bound in settings.event_sum_per_place)
    if left < 0 or not low - EPS <= total <= high + EPS:
        # Reasons can reach a published file, so they never quote a price or a market id.
        return _failed_event(INCONSISTENT, "the event's midpoints sum outside the accepted band", own, total,
                             outside_band=left >= 0)
    scaled = {a: m * left / total for a, m in priced.items()}
    if any(v > 1 + EPS for v in scaled.values()):
        return _failed_event(INCONSISTENT, "a normalized probability would exceed 1", own, total)
    state = STALE if any(_is_stale(p.observed_at, settings, now) for p in own.values()) else OK
    oldest = min(p.observed_at for p in own.values())  # every rescaled value depends on the whole set
    outcomes = {a: (replace(p, state=state, value=min(scaled[a], 1.0), normalized=True, observed_at=oldest,
                            reason="includes a stale quote" if state == STALE else None)
                    if p.state in (OK, STALE) else p)  # settled, or counted but unusable on its own
                for a, p in own.items()}
    return Event(state=state, outcomes=outcomes, own=own, midpoint_sum=total)


def rough_event(strict: Event, markets: Mapping[str, str], quotes: Mapping[str, Sequence[Quote]], places: int,
                rough: RoughSettings, settings: Settings, now: dt.datetime) -> Event | None:
    """The same outcome set read as a thin market, or None when rough mode does not apply to it.

    It applies only to a strict event that passed (leaving some outcome too wide or thin), or that
    failed for a missing ask or for its midpoint sum. A market with a bid of 0 counts as 0; every
    other unsettled market counts at its midpoint. That sum must be within the rough band times the
    places left, and the midpoints are rescaled to fill them (p = midpoint * left / sum). An
    outcome has a value only with a bid above 0, a spread within the rough limit and the liquidity
    floor, or when it is settled. Anything else has none, never 0."""
    if not (strict.usable or strict.state == LOW_LIQUIDITY or strict.outside_band):
        return None
    own = strict.own
    # A strict failure for a missing ask stops before the window check, so it is repeated here.
    if not _same_window([p.retrieved_at for p in own.values()], settings):
        return None
    counted: dict[str, float] = {}
    for answer, p in own.items():
        if p.state in SETTLEMENTS:
            continue
        bid = quotes[markets[answer]][0].bid
        if bid == 0 or (bid is None and p.midpoint is not None):  # nobody will pay anything
            counted[answer] = 0.0
        elif p.midpoint is None:  # a bid without an ask, or an unreadable book
            return None
        else:
            counted[answer] = p.midpoint
    left = places - sum(p.state == SETTLED_YES for p in own.values())
    total = sum(counted.values())
    low, high = (bound * left for bound in rough.event_sum_band)
    if left < 0 or total <= 0 or not low - EPS <= total <= high + EPS:
        return None
    if any(m * left / total > 1 + EPS for m in counted.values()):
        return None
    state = STALE if any(_is_stale(p.observed_at, settings, now) for p in own.values()) else OK
    oldest = min(p.observed_at for p in own.values())

    def read(answer: str, p: Probability) -> Probability:
        if p.state in SETTLEMENTS:
            return p
        quote = quotes[markets[answer]][0]
        liquid = ((_number(quote.volume) and quote.volume >= settings.min_volume)
                  or (_number(quote.open_interest) and quote.open_interest >= settings.min_open_interest))
        if counted[answer] > 0 and quote.ask - quote.bid <= rough.max_spread + EPS and liquid:
            return replace(p, state=state, value=min(counted[answer] * left / total, 1.0), normalized=True,
                           observed_at=oldest, flags=(*p.flags, ROUGH_ESTIMATE),
                           reason="includes a stale quote" if state == STALE else None)
        if not p.usable:
            return p
        return unavailable(LOW_LIQUIDITY, "below the rough-estimate limits", midpoint=p.midpoint,
                           observed_at=p.observed_at, retrieved_at=p.retrieved_at, flags=p.flags)

    return Event(state=state, outcomes={a: read(a, p) for a, p in own.items()}, own=own, midpoint_sum=total)


def derive_runner_up(win: Probability, finalist: Probability, settings: Settings) -> Probability:
    """P(runner-up) = P(reaches the final) - P(wins), for markets about the same final.

    A result more negative than the tolerance means the two markets disagree: no value. A smaller
    negative is set to 0 and flagged, never silently."""
    for source in (win, finalist):
        if not source.usable:
            return unavailable(source.state, source.reason or "source probability unavailable")
    if not _same_window([win.retrieved_at, finalist.retrieved_at], settings):
        return unavailable(INCONSISTENT, "winner and finalist quotes come from different observation windows")
    if finalist.state == ELIMINATED and win.state != ELIMINATED and win.value > EPS:
        return unavailable(INCONSISTENT, "eliminated from final while winner market is still open")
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
        state=STALE if STALE in (win.state, finalist.state, *flags) else OK, value=difference, normalized=True,
        observed_at=min(win.observed_at, finalist.observed_at),
        retrieved_at=min(win.retrieved_at, finalist.retrieved_at), flags=flags, reason=reason)


def derive_runner_up_from_final_four(win: Probability, region: Probability, settings: Settings) -> Probability:
    """Estimate P(runner-up) from title and Final Four (region-winner) odds.

    Assuming equal per-game win probability s in the semifinal and final:
      P(title) = P(region) * s^2  and  P(final) = P(region) * s
      => P(final) = sqrt(P(title) * P(region)),  P(runner-up) = sqrt(P(title) * P(region)) - P(title).
    """
    for source in (win, region):
        if not source.usable:
            return unavailable(source.state, source.reason or "source probability unavailable")
    if not _same_window([win.retrieved_at, region.retrieved_at], settings):
        return unavailable(INCONSISTENT, "winner and Final Four quotes come from different observation windows")
    if region.state == ELIMINATED and win.state != ELIMINATED and win.value > EPS:
        return unavailable(INCONSISTENT, "eliminated from Final Four while winner market is still open")
    if region.value + settings.runner_up_tolerance + EPS < win.value:
        return unavailable(INCONSISTENT, "reaching the Final Four is priced below winning the title")
    flags = set(win.flags) | set(region.flags) | {RUNNER_UP_ESTIMATED}
    reason = None
    if region.value < win.value:
        if region.value < win.value - EPS:
            flags.add(CLIPPED)
            reason = "a small negative runner-up probability was set to 0"
        difference = 0.0
    else:
        p_final = math.sqrt(max(0.0, win.value * region.value))
        difference = max(0.0, p_final - win.value)
    return Probability(
        state=STALE if STALE in (win.state, region.state, *flags) else OK, value=difference, normalized=True,
        observed_at=min(win.observed_at, region.observed_at),
        retrieved_at=min(win.retrieved_at, region.retrieved_at), flags=tuple(sorted(flags)), reason=reason)


def derive_runner_up_from_rounds(win: Probability, rounds: int, settings: Settings) -> Probability:
    """Estimate P(runner-up) from title odds over k remaining knockout rounds with equal per-round chance.

      P(final) = P(title)^((k - 1) / k),  P(runner-up) = P(final) - P(title).
    """
    if isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 2:
        raise ValueError(f"knockout rounds must be an integer >= 2, got {rounds!r}")
    if not win.usable:
        return unavailable(win.state, win.reason or "source probability unavailable")
    if win.value <= EPS:
        difference = 0.0
    else:
        p_final = min(1.0, win.value ** ((rounds - 1) / rounds))
        difference = max(0.0, p_final - win.value)
    flags = tuple(sorted(set(win.flags) | {RUNNER_UP_ESTIMATED}))
    return Probability(
        state=STALE if STALE in (win.state, *flags) else OK, value=difference, normalized=True,
        observed_at=win.observed_at, retrieved_at=win.retrieved_at, flags=flags)


def derive_runner_up_equal_to_win(win: Probability) -> Probability:
    """Estimate P(runner-up, including ties for 2nd) = P(win) for stroke-play golf with no top-2 market."""
    if not win.usable:
        return unavailable(win.state, win.reason or "source probability unavailable")
    flags = tuple(sorted(set(win.flags) | {RUNNER_UP_ESTIMATED}))
    return Probability(
        state=STALE if STALE in (win.state, *flags) else OK, value=win.value, normalized=True,
        observed_at=win.observed_at, retrieved_at=win.retrieved_at, flags=flags)


def combine_mutually_exclusive(parts: Sequence[Probability], settings: Settings) -> Probability:
    """Combine mutually exclusive normalized outcomes from the same event (e.g. Europe + Tie)."""
    if not parts:
        return unavailable(MISSING_MARKET, "no outcomes to combine")
    for part in parts:
        if not part.usable:
            return unavailable(part.state, part.reason or "source probability unavailable")
    times = [p.retrieved_at for p in parts if p.retrieved_at is not None]
    if len(times) >= 2 and not _same_window(times, settings):
        return unavailable(INCONSISTENT, "combined quotes come from different observation windows")
    value = min(1.0, sum(p.value for p in parts))
    flags = tuple(sorted({f for p in parts for f in p.flags}))
    observed = min(p.observed_at for p in parts if p.observed_at is not None)
    retrieved = min(times) if times else None
    stale = any(p.state == STALE or STALE in p.flags for p in parts)
    return Probability(
        state=STALE if stale else OK, value=value, normalized=all(p.normalized for p in parts),
        observed_at=observed, retrieved_at=retrieved, flags=flags)
