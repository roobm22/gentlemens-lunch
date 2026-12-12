"""Refresh live market data for a season (default: the active one).

Writes seasons/<ID>/prices.json:
  {"as_of": ..., "source": ..., "latest": {symbol: price}, "market_caps": {ticker: usd},
   "retrieved_at": {"latest": {symbol: iso}, "market_caps": {ticker: iso}},
   "observations": {series: {symbol: {"observed_at": iso|null, "provider": id, "role": ...}}},
   "rate_checks": {instrument id: observation},   # informational; never scored
   "flags": [{"type", "series", "symbol", "detail", "raised_at"}],  # for a person to review
   "refresh": {"attempted_at": iso, "status": "complete"|"partial"|"failed", "schedule": ..., ...},
   "start": {...}  # starting prices, preserved as-is}

For each symbol: the registry's primary provider, then a backup it marks as a "substitute"
(same unit and quantity), then the last valid observation. A failed or invalid quote never
replaces a valid one (GL-11), so the refresh is marked partial and "as_of" is the OLDEST
retrieval time. "retrieved_at" is when we got a value; "observed_at" is when the provider
says it was true, and stays null when the provider does not say. Flags only report: nothing
is adjusted, and nothing here settles a question.

Usage:
  python scripts/fetch_prices.py            # active season, latest prices
  python scripts/fetch_prices.py GL26
  python scripts/fetch_prices.py GL26 --start 2025-12-26   # (re)record starting prices
  python scripts/fetch_prices.py GL25 --close-on 2025-12-24  # print closes for a date
  python scripts/fetch_prices.py --deployed https://molinagentlemen.us/data/   # keep the newest
      of prices.json and the last deployed snapshot (--restore-only: without fetching)

Yahoo Finance via yfinance is a convenience feed for interim updates. Final
settlement values go in results.json after checking the official source
(CLAUDE.md §6).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import observations
import providers
import sources
from glcore import SEASONS, load_json, save_json
from providers import FetchError, yf

ATTEMPTS = 3
BACKOFF_SECONDS = (1, 3)
SKEW = dt.timedelta(minutes=10)  # tolerated clock difference
EASTERN = ZoneInfo("America/New_York")
SERIES = ("latest", "market_caps")
SOURCE_NOTE = "Yahoo Finance (yfinance), interim only"
OBSERVATION_FIELDS = ("observed_at", "provider", "role")
FLAG_FIELDS = ("type", "series", "symbol", "event", "detail", "raised_at")
REFRESH_FIELDS = ("attempted_at", "status", "schedule", "updated", "expected", "retained", "missing", "unknown_age")


def season_symbols(season: dict) -> tuple[list[str], list[str]]:
    prices, caps = [], []
    for cat in season["categories"]:
        live = cat.get("live") or {}
        if live.get("kind") == "price":
            prices.append(live["symbol"])
        elif live.get("kind") == "rank_by_market_cap":
            caps += cat["items"]
        elif live.get("kind") == "top_market_cap":
            caps += list(live.get("names", {}).keys())
        elif live.get("kind") == "market_cap_over_under":
            caps.append(live["ticker"])  # e.g. ANT; no data until it lists, which is fine
    return sorted(set(prices)), sorted(set(caps))


def closes(symbols: list[str], start: str, end: str):
    data = yf.download(symbols, start=start, end=end, progress=False,
                       auto_adjust=False, threads=False)["Close"]
    return data


_valid = providers.positive


def _time(text: Any) -> dt.datetime | None:
    try:
        parsed = dt.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def _iso(instant: dt.datetime, timespec: str = "seconds") -> str:
    return instant.astimezone(dt.timezone.utc).isoformat(timespec=timespec)


# ---------------------------------------------------------------- registry

def instrument_for(registry: dict, series: str, symbol: str) -> tuple[str, dict] | None:
    for iid, instrument in (registry.get("instruments") or {}).items():
        if instrument.get("symbol") == symbol and sources.series_of(instrument) == series:
            return iid, instrument
    return None


def source_chain(registry: dict, instrument: dict | None, symbol: str) -> list[dict]:
    """The sources that may supply this value, in order: the primary, then substitutes.

    A substitute needs the instrument's unit and an active provider. Anything else
    (informational only, not used, unverified terms) never supplies a value.
    """
    if instrument is None:  # a season outside the registry, e.g. an older one
        return [{"provider": "yahoo_yfinance", "id": symbol, "role": "primary"}]
    primary = [s for s in instrument["sources"] if s["role"] == "primary"]
    backups = [s for s in instrument["sources"]
               if s["role"] == "backup" and s.get("compatibility") == "substitute"
               and s["unit"] == instrument["unit"]
               and registry["providers"][s["provider"]].get("status") == "active"]
    return primary + backups


def adapter_for(registry: dict, source: dict, adapters: dict, env: dict) -> Any:
    """The adapter, or None when there is none or its free API key is not configured."""
    auth = ((registry.get("providers") or {}).get(source["provider"]) or {}).get("authentication") or {}
    if auth.get("type") == "free_api_key" and not env.get(auth.get("secret_name", "")):
        return None
    return adapters.get(source["provider"])


# ---------------------------------------------------------------- fetching

def with_retry(call, sleep=time.sleep):
    for attempt in range(ATTEMPTS):
        try:
            return call()
        except Exception:  # noqa: BLE001
            if attempt == ATTEMPTS - 1:
                raise
            sleep(BACKOFF_SECONDS[attempt])


def checked_quote(quote: providers.Quote, series: str, now: dt.datetime) -> providers.Quote:
    """The quote if usable. A wrong currency is a wrong unit; a future time is not believed."""
    value = quote.value
    if not _valid(value):
        raise FetchError("invalid value")
    if quote.currency and quote.currency != "USD":
        raise FetchError(f"quoted in {quote.currency}, not USD")
    if series == "market_caps":
        value = int(value)
    else:
        value = round(float(value), 4)
    observed = quote.observed_at
    if observed and observed > now + SKEW:
        observed = None
    return quote._replace(value=value, observed_at=observed)


def collect(registry: dict, wanted: list[tuple[str, str]], since: dt.date, now: dt.datetime,
            adapters: dict, env: dict, sleep=time.sleep) -> dict:
    """Try each source in order for every wanted (series, symbol)."""
    got: dict[tuple[str, str], tuple[providers.Quote, dict]] = {}
    others: list[tuple[str, str, float, str]] = []  # cross-check values: never used as the value
    today = now.astimezone(EASTERN).date()

    def ask(source, series):
        adapter = adapter_for(registry, source, adapters, env)
        if adapter is None:
            raise FetchError("no adapter or key")
        return with_retry(lambda: checked_quote(
            adapter.fetch(series, source["id"], since, today), series, now), sleep)

    for series, symbol in wanted:
        found = instrument_for(registry, series, symbol)
        instrument = found[1] if found else None
        for source in source_chain(registry, instrument, symbol):
            if adapter_for(registry, source, adapters, env) is None:
                continue
            try:
                got[(series, symbol)] = ask(source, series), source
                break
            except Exception as e:  # noqa: BLE001
                print(f"WARN {series}:{symbol} from {source['provider']}: {e}", file=sys.stderr)
        used = got.get((series, symbol))
        if not used or not instrument:
            continue
        for source in instrument["sources"]:
            if (source["role"] != "backup" or source.get("compatibility") == "not_used"
                    or source["provider"] == used[1]["provider"]
                    or adapter_for(registry, source, adapters, env) is None):
                continue
            try:
                others.append((series, symbol, ask(source, series).value, source["provider"]))
            except Exception as e:  # noqa: BLE001
                print(f"WARN cross-check {series}:{symbol} from {source['provider']}: {e}", file=sys.stderr)
    return {"quotes": got, "others": others}


# ---------------------------------------------------------------- merging

def merge_observations(previous: dict, symbols: list[str], cap_tickers: list[str],
                       fresh_prices: dict, fresh_caps: dict, now: dt.datetime,
                       meta: dict | None = None, schedule: str | None = None,
                       skipped: set[tuple[str, str]] | None = None) -> dict:
    """Layer fresh quotes over the last valid ones; never drop a valid observation.

    `meta` is {series: {symbol: {"observed_at", "provider", "role"}}} for the fresh quotes.
    A quote observed before the stored one is not newer, so the stored one is kept.
    Symbols in `skipped` (market closed during an hourly session-only refresh with a valid closing
    observation) keep their stored value without being counted as failed or retained.
    """
    stamp = _iso(now, "minutes")
    prev_as_of = previous.get("as_of")
    prev_obs = previous.get("retrieved_at") or previous.get("observed_at") or {}
    prev_meta = previous.get("observations") or {}
    meta = meta or {}
    skipped = skipped or set()
    out = dict(previous)
    out.pop("observed_at", None)
    retained, missing, unknown_age = [], [], []
    retrieved: dict[str, dict[str, str]] = {}
    observed: dict[str, dict[str, dict]] = {}
    updated = 0
    for key, wanted, fresh in (("latest", symbols, fresh_prices), ("market_caps", cap_tickers, fresh_caps)):
        values = dict(previous.get(key) or {})
        times = dict(prev_obs.get(key) or {})
        details = dict(prev_meta.get(key) or {})
        for sym in wanted:
            new, old = (meta.get(key) or {}).get(sym), details.get(sym)
            new_time, old_time = _time((new or {}).get("observed_at")), _time((old or {}).get("observed_at"))
            # Small differences between a provider's servers are not an older quote.
            older = bool(_valid(values.get(sym)) and new_time and old_time and new_time < old_time - SKEW)
            if sym in fresh and not older:
                values[sym], times[sym] = fresh[sym], stamp
                updated += 1
                if new:
                    details[sym] = new
                else:
                    details.pop(sym, None)
            elif (key, sym) in skipped and _valid(values.get(sym)):
                if sym not in times and prev_as_of:
                    times[sym] = prev_as_of
                if sym not in times:
                    unknown_age.append(f"{key}:{sym}")
                updated += 1
            elif _valid(values.get(sym)):
                if sym not in times and prev_as_of:
                    times[sym] = prev_as_of  # legacy file: all quotes were retrieved at its as_of
                if sym not in times:
                    unknown_age.append(f"{key}:{sym}")
                retained.append(f"{key}:{sym}")
            else:
                values.pop(sym, None)
                times.pop(sym, None)
                details.pop(sym, None)
                missing.append(f"{key}:{sym}")
        out[key] = values
        retrieved[key] = times
        observed[key] = details
    out["retrieved_at"] = retrieved
    if any(observed.values()):
        out["observations"] = observed
    else:
        out.pop("observations", None)
    all_times = [t for group in retrieved.values() for t in group.values()]
    out["as_of"] = None if unknown_age else (min(all_times) if all_times else prev_as_of)
    expected = len(symbols) + len(cap_tickers)
    out["refresh"] = {
        "attempted_at": stamp,
        "status": "complete" if updated == expected else ("failed" if updated == 0 else "partial"),
        "updated": updated,
        "expected": expected,
        "retained": sorted(retained),
        "missing": sorted(missing),
        "unknown_age": sorted(unknown_age),
    }
    if schedule:
        out["refresh"]["schedule"] = schedule
    out["source"] = SOURCE_NOTE
    return out


# ---------------------------------------------------------------- fed funds (informational)

def rate_instruments(registry: dict, season: dict) -> dict[str, dict]:
    mapping, _ = sources.season_mapping(registry, season)
    found = {iid: (registry["instruments"].get(iid)) for refs in mapping.values() for iid in refs}
    return {iid: i for iid, i in found.items() if i and i["asset_class"] == "policy_rate"}


def rate_check_due(previous: dict | None, now: dt.datetime, decision_dates: list[str]) -> bool:
    """Once per Eastern calendar day; every run after 2 pm on a decision day and all of the next day."""
    checked = _time((previous or {}).get("retrieved_at"))
    local = now.astimezone(EASTERN)
    if checked is None or checked.astimezone(EASTERN).date() != local.date():
        return True
    yesterday = (local.date() - dt.timedelta(days=1)).isoformat()
    return yesterday in decision_dates or (local.date().isoformat() in decision_dates and local.hour >= 14)


def check_rates(registry: dict, season: dict, previous: dict, now: dt.datetime, adapters: dict,
                env: dict, sleep=time.sleep) -> tuple[dict, set[str]]:
    """(rate_checks, ids checked now). A failed check keeps the previous result and its time."""
    checks = dict(previous.get("rate_checks") or {})
    done: set[str] = set()
    decision_dates = (registry.get("fomc_decision_dates") or {}).get("dates") or []
    for iid, instrument in rate_instruments(registry, season).items():
        if not rate_check_due(checks.get(iid), now, decision_dates):
            continue
        for source in source_chain(registry, instrument, iid):
            adapter = adapter_for(registry, source, adapters, env)
            if adapter is None:
                continue
            today = now.astimezone(EASTERN).date()
            try:
                quote = with_retry(lambda: adapter.fetch("rate_checks", source["id"], today, today), sleep)
                if not _valid(quote.value):
                    raise FetchError("invalid value")
            except Exception as e:  # noqa: BLE001
                print(f"WARN rate check {iid} from {source['provider']}: {e}", file=sys.stderr)
                continue
            checks[iid] = {
                "value": quote.value, "unit": instrument["unit"], "provider": source["provider"],
                "id": source["id"], "role": source["role"],
                "observed_at": _iso(quote.observed_at) if quote.observed_at else None,
                "retrieved_at": _iso(now, "minutes"),
                "effective_date": quote.effective_date.isoformat() if quote.effective_date else None,
                "range_lower": quote.range_lower,
            }
            done.add(iid)
            break
    return checks, done


# ---------------------------------------------------------------- flags (report only)

def flag_key(flag: dict) -> tuple:
    return flag.get("type"), flag.get("series"), flag.get("symbol"), flag.get("event") or ""


def detect_flags(registry: dict, season: dict, previous: dict, merged: dict, wanted: list[tuple[str, str]],
                 result: dict, rates_checked: set[str], now: dt.datetime) -> list[dict]:
    """Things a person should look at. No value is changed because of a flag."""
    limits = registry.get("anomaly") or {}
    quotes = result["quotes"]
    found: dict[tuple, dict] = {}

    def raise_flag(kind, series, symbol, detail, event=None):
        flag = {"type": kind, "series": series, "symbol": symbol, **({"event": event} if event else {}),
                "detail": detail, "raised_at": _iso(now, "minutes")}
        found[flag_key(flag)] = flag

    for series, symbol in wanted:
        entry = instrument_for(registry, series, symbol)
        instrument = entry[1] if entry else {}
        if (series, symbol) not in quotes:
            last = _time(((merged.get("retrieved_at") or {}).get(series) or {}).get(symbol))
            overdue = last is None or now - last > dt.timedelta(hours=limits.get("missing_after_hours", 24))
            if quotes and overdue:  # a total outage is not a delisting
                since = "never retrieved" if last is None else f"last retrieved {_iso(last, 'minutes')}"
                raise_flag("missing_symbol", series, symbol,
                           f"No quote while other symbols answered ({since}). Check for delisting or a ticker change.")
            continue
        quote, source = quotes[(series, symbol)]
        for day, ratio in quote.splits:
            raise_flag("stock_split", series, symbol,
                       f"Stock split {ratio:g}:1 on {day.isoformat()}. Prices are not adjusted; Robert rules.",
                       day.isoformat())
        expected = instrument.get("provider_name")
        renamed = bool(expected and quote.name and expected.lower() not in quote.name.lower())
        if renamed or (quote.symbol and quote.symbol != source["id"]):
            raise_flag("possible_ticker_change", series, symbol,
                       f"The provider answers as {quote.symbol or source['id']} ({quote.name or 'no name'}).")
        if quote.observed_at and now - quote.observed_at > dt.timedelta(days=limits.get("no_recent_quote_days", 5)):
            raise_flag("no_recent_quote", series, symbol,
                       f"Newest quote is from {quote.observed_at.date().isoformat()}.")
        old = (previous.get(series) or {}).get(symbol)
        kind = "market_cap" if series == "market_caps" else instrument.get("asset_class")
        limit = (limits.get("unusual_move_percent") or {}).get(kind)
        new = (merged.get(series) or {}).get(symbol)
        if limit and _valid(old) and _valid(new):
            move = (new - old) / old * 100
            if abs(move) > limit:
                raise_flag("unusual_move", series, symbol,
                           f"Moved {move:+.1f}% from the last valid value ({old:g} to {new:g}); limit {limit:g}%.")

    for series, symbol, other, provider in result["others"]:
        primary = quotes[(series, symbol)][0].value
        gap = (other - primary) / primary * 100
        if abs(gap) > limits.get("backup_disagreement_percent", 2):
            raise_flag("source_disagreement", series, symbol,
                       f"{provider} differs from the value used by {gap:+.1f}%.")

    mapping, _ = sources.season_mapping(registry, season)
    checks = merged.get("rate_checks") or {}
    for cat in season["categories"]:
        for iid in mapping.get(cat["id"]) or []:
            check = checks.get(iid)
            reference = cat.get("reference")
            if check and isinstance(reference, (int, float)) and abs(check["value"] - reference) > 1e-9:
                raise_flag("reference_disagreement", "rate_checks", iid,
                           f"{check['provider']} shows {check['value']:g}; season.json's fallback reference is "
                           f"{reference:g}. The site shows the Fed's value; the result stays manual.")

    # Carry flags forward: a move stays visible for a day, and a check that could not run keeps its flag.
    now_wanted = set(wanted)
    window = dt.timedelta(hours=limits.get("unusual_flag_hours", 24))
    for flag in previous.get("flags") or []:
        key = flag_key(flag)
        raised = _time(flag.get("raised_at"))
        target = (flag.get("series"), flag.get("symbol"))
        if key in found:
            if flag.get("type") != "unusual_move":  # a new move starts its own day
                found[key]["raised_at"] = flag.get("raised_at") or found[key]["raised_at"]
        elif flag.get("type") == "unusual_move":
            if target in now_wanted and raised and now - raised < window:
                found[key] = flag
        elif flag.get("type") == "reference_disagreement":
            if flag.get("symbol") not in checks:
                found[key] = flag
        elif flag.get("type") != "missing_symbol" and target in now_wanted and target not in quotes:
            found[key] = flag
    return [found[key] for key in sorted(found)]


# ---------------------------------------------------------------- deployed snapshot

def load_deployed(base: str, season_id: str, read=providers.http_text) -> dict | None:
    """The price snapshot of the last deployed site, or None (a first run, or the site is down)."""
    name = f"prices-{season_id}.json"
    try:
        if base.startswith("https://"):
            data = json.loads(read(base.rstrip("/") + "/" + name))
        else:
            data = load_json(Path(base) / name)
    except Exception as e:  # noqa: BLE001
        print(f"WARN no deployed snapshot for {season_id}: {e}", file=sys.stderr)
        return None
    return data if isinstance(data, dict) else None


def _allow(node: Any, fields: tuple) -> dict:
    return {k: node[k] for k in fields if k in node} if isinstance(node, dict) else {}


def merge_snapshots(main: dict, deployed: dict | None, symbols: list[str], cap_tickers: list[str],
                    registry: dict, now: dt.datetime) -> dict:
    """`main` with any newer observation from the deployed snapshot, symbol by symbol.

    Only expected symbols and fields are copied, and times in the future are rejected.
    """
    if not deployed:
        return main
    floor = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    out = json.loads(json.dumps(main))
    changed = False

    def block(snapshot, key, series):
        return ((snapshot.get(key) or {}).get(series) or {}) if isinstance(snapshot.get(key), dict) else {}

    def age(snapshot, series, sym):
        retrieved = _time(block(snapshot, "retrieved_at", series).get(sym))
        if retrieved is None and "retrieved_at" not in snapshot:
            retrieved = _time(snapshot.get("as_of"))
        observed = _time((block(snapshot, "observations", series).get(sym) or {}).get("observed_at"))
        return observed or retrieved or floor, retrieved or floor

    for series, wanted in zip(SERIES, (symbols, cap_tickers)):
        for sym in wanted:
            value = (deployed.get(series) or {}).get(sym) if isinstance(deployed.get(series), dict) else None
            theirs = age(deployed, series, sym)
            if not _valid(value) or theirs[1] == floor or max(theirs) > now + SKEW:
                continue
            if _valid((main.get(series) or {}).get(sym)) and theirs <= age(main, series, sym):
                continue
            changed = True
            out.setdefault(series, {})[sym] = value
            out.setdefault("retrieved_at", {}).setdefault(series, {})[sym] = block(deployed, "retrieved_at", series)[sym]
            detail = _allow(block(deployed, "observations", series).get(sym), OBSERVATION_FIELDS)
            known = detail.get("provider") in (registry.get("providers") or {})
            if known and detail.get("role") in ("primary", "backup"):
                out.setdefault("observations", {}).setdefault(series, {})[sym] = detail
            else:
                (out.get("observations") or {}).get(series, {}).pop(sym, None)

    for iid, check in (deployed.get("rate_checks") or {}).items():
        theirs = _time((check or {}).get("retrieved_at"))
        mine = _time(((main.get("rate_checks") or {}).get(iid) or {}).get("retrieved_at"))
        complete = (theirs and check.get("provider") in (registry.get("providers") or {})
                    and isinstance(check.get("id"), str) and isinstance(check.get("unit"), str)
                    and check.get("role") in ("primary", "backup"))
        if (iid in (registry.get("instruments") or {}) and complete and theirs <= now + SKEW
                and _valid(check.get("value")) and (mine is None or theirs > mine)):
            changed = True
            out.setdefault("rate_checks", {})[iid] = _allow(check, (
                "value", "unit", "provider", "id", "role", "observed_at", "retrieved_at",
                "effective_date", "range_lower"))

    theirs = _time((deployed.get("refresh") or {}).get("attempted_at"))
    mine = _time((main.get("refresh") or {}).get("attempted_at"))
    if theirs and theirs <= now + SKEW and (mine is None or theirs > mine):
        changed = True
        out["refresh"] = _allow(deployed["refresh"], REFRESH_FIELDS)
        flags = [_allow(f, FLAG_FIELDS) for f in deployed.get("flags") or [] if isinstance(f, dict)]
        if flags:
            out["flags"] = flags
        else:
            out.pop("flags", None)
        out["source"] = SOURCE_NOTE
    if not changed:
        return main
    times = [t for group in (out.get("retrieved_at") or {}).values() for t in group.values()]
    unknown = (out.get("refresh") or {}).get("unknown_age")
    out["as_of"] = None if unknown else (min(times) if times else out.get("as_of"))
    return out


def close_on(symbols: list[str], date: str) -> dict:
    d = dt.date.fromisoformat(date)
    data = closes(symbols, (d - dt.timedelta(days=7)).isoformat(), (d + dt.timedelta(days=1)).isoformat())
    row = data.loc[:date].tail(1)
    return {s: round(float(row[s].iloc[0]), 4) for s in symbols if s in row and row[s].notna().iloc[0]}, str(row.index[-1].date())


# ---------------------------------------------------------------- one season

def season_since(season: dict, previous: dict, today: dt.date) -> dt.date:
    """From when a stock split matters: picks opened, or the starting prices if earlier."""
    dates = []
    for text in (season.get("picks_open"), (previous.get("start") or {}).get("date")):
        try:
            dates.append(dt.date.fromisoformat(str(text)[:10]))
        except ValueError:
            pass
    return min(dates) if dates else today - dt.timedelta(days=30)


def _skip_closed_hourly(registry: dict, previous: dict, wanted: list[tuple[str, str]],
                        now: dt.datetime, schedule: str | None) -> set[tuple[str, str]]:
    """In hourly mode, instruments with refresh_target 'hourly_during_sessions' are not polled
    while their market is closed and they already carry a valid closing observation."""
    if schedule != "hourly":
        return set()
    calendars = registry.get("calendars")
    prev_obs = previous.get("retrieved_at") or previous.get("observed_at") or {}
    prev_meta = previous.get("observations") or {}
    skip: set[tuple[str, str]] = set()
    for series, symbol in wanted:
        if not _valid((previous.get(series) or {}).get(symbol)):
            continue
        found = instrument_for(registry, series, symbol)
        instrument = found[1] if found else None
        if not instrument or instrument.get("refresh_target") != "hourly_during_sessions":
            continue
        obs_at = ((prev_meta.get(series) or {}).get(symbol) or {}).get("observed_at")
        ret_at = (prev_obs.get(series) or {}).get(symbol) or previous.get("as_of")
        state, _ = observations.freshness_of(instrument, ret_at, now, observed_at=obs_at, calendars=calendars)
        if state == "closed_market":
            skip.add((series, symbol))
    return skip


def refresh_data(registry: dict, season: dict, previous: dict, now: dt.datetime, adapters: dict,
                 env: dict, schedule: str | None = None, sleep=time.sleep) -> dict:
    """The new contents of prices.json. Nothing is read from or written to disk."""
    syms, cap_tickers = season_symbols(season)
    wanted = [("latest", s) for s in syms] + [("market_caps", t) for t in cap_tickers]
    skipped = _skip_closed_hourly(registry, previous, wanted, now, schedule)
    to_fetch = [pair for pair in wanted if pair not in skipped]
    result = collect(registry, to_fetch, season_since(season, previous, now.date()), now, adapters, env, sleep)
    fresh: dict[str, dict] = {"latest": {}, "market_caps": {}}
    meta: dict[str, dict] = {"latest": {}, "market_caps": {}}
    for (series, symbol), (quote, source) in result["quotes"].items():
        fresh[series][symbol] = quote.value
        meta[series][symbol] = {
            "observed_at": _iso(quote.observed_at) if quote.observed_at else None,
            "provider": source["provider"], "role": "primary" if source["role"] == "primary" else "backup",
        }
    merged = merge_observations(previous, syms, cap_tickers, fresh["latest"], fresh["market_caps"], now,
                                meta=meta, schedule=schedule, skipped=skipped)
    checks, rates_checked = check_rates(registry, season, previous, now, adapters, env, sleep)
    if checks:
        merged["rate_checks"] = checks
    flags = detect_flags(registry, season, previous, merged, to_fetch, result, rates_checked, now)
    if flags:
        merged["flags"] = flags
    else:
        merged.pop("flags", None)
    return merged


def refresh_latest(sid: str, deployed: str | None = None, schedule: str | None = None,
                   restore_only: bool = False) -> None:
    season = load_json(SEASONS / sid / "season.json")
    syms, cap_tickers = season_symbols(season)
    path = SEASONS / sid / "prices.json"
    on_disk = load_json(path, {}) or {}
    registry = sources.load_registry()
    now = dt.datetime.now(dt.timezone.utc)
    previous = on_disk
    if deployed:
        try:
            previous = merge_snapshots(on_disk, load_deployed(deployed, sid), syms, cap_tickers, registry, now)
        except Exception as e:  # noqa: BLE001 (a malformed snapshot must not stop the refresh)
            print(f"WARN deployed snapshot for {sid} ignored: {type(e).__name__}", file=sys.stderr)
    if restore_only:
        if previous != on_disk:
            save_json(path, previous)
        print(f"{sid}: {'kept the newer deployed values' if previous != on_disk else 'nothing newer is deployed'}")
        return
    prices = refresh_data(registry, season, previous, now, providers.default_adapters(), dict(os.environ),
                          schedule)
    save_json(path, prices)
    r = prices["refresh"]
    print(f"Updated {path.relative_to(SEASONS.parent)}: refresh {r['status']} "
          f"({r['updated']}/{r['expected']}; retained {len(r['retained'])}, missing {len(r['missing'])}, "
          f"flags {len(prices.get('flags') or [])})")


def active_season() -> str:
    idx = load_json(SEASONS / "index.json")
    return idx["active"]


def default_seasons() -> list[str]:
    """The active season plus any next-season preview (for its "Today" values).
    A final season's prices are frozen at settlement."""
    idx = load_json(SEASONS / "index.json")
    out = []
    for sid in idx["seasons"]:
        st = (load_json(SEASONS / sid / "season.json") or {}).get("status")
        if st != "final" and (sid == idx["active"] or st in ("planning", "picks_open")):
            out.append(sid)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("season", nargs="?")
    ap.add_argument("--start", help="record starting prices as the close on this date")
    ap.add_argument("--close-on", help="print closes for this date (no file changes)")
    ap.add_argument("--deployed", help="base URL (https) or folder of the last deployed price snapshots")
    ap.add_argument("--restore-only", action="store_true", help="merge --deployed without fetching")
    ap.add_argument("--schedule", choices=("daily", "hourly"), help="how often this is run, shown on the site")
    args = ap.parse_args()
    options = {"deployed": args.deployed, "schedule": args.schedule, "restore_only": args.restore_only}

    if not args.season and not args.start and not args.close_on:
        for sid in default_seasons():
            refresh_latest(sid, **options)
        return

    sid = args.season or active_season()
    season = load_json(SEASONS / sid / "season.json")
    syms, cap_tickers = season_symbols(season)

    if args.close_on:
        vals, used = close_on(syms + cap_tickers, args.close_on)
        print(f"Closes for {args.close_on} (last trading day used: {used})")
        for k, v in vals.items():
            print(f"  {k:10s} {v}")
        return

    path = SEASONS / sid / "prices.json"
    prices = load_json(path, {}) or {}

    if args.start:
        vals, used = close_on(syms, args.start)
        prices["start"] = {"date": used, "source": "Yahoo Finance daily close (yfinance)", "values": vals}
    else:
        refresh_latest(sid, **options)
        return
    save_json(path, prices)
    print(f"Updated {path.relative_to(SEASONS.parent)}")


if __name__ == "__main__":
    main()
