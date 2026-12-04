"""Refresh live market data for a season (default: the active one).

Writes seasons/<ID>/prices.json:
  {"as_of": ..., "source": ..., "latest": {symbol: price}, "market_caps": {ticker: usd},
   "retrieved_at": {"latest": {symbol: iso}, "market_caps": {ticker: iso}},
   "refresh": {"attempted_at": iso, "status": "complete"|"partial"|"failed", ...},
   "start": {...}  # starting prices, preserved as-is}

A failed or invalid quote never replaces the last valid observation (GL-11): the
previous value and the time it was retrieved are kept, the refresh is marked
partial, and "as_of" is the OLDEST retrieval time, so a partial refresh never
looks fresher than its stalest quote. A quote is the latest price the provider
reported at retrieval (after the close, that session's close); a retained value
whose retrieval time is unknown stays unknown and leaves "as_of" empty.

Usage:
  python scripts/fetch_prices.py            # active season, latest prices
  python scripts/fetch_prices.py GL26
  python scripts/fetch_prices.py GL26 --start 2025-12-26   # (re)record starting prices
  python scripts/fetch_prices.py GL25 --close-on 2025-12-24  # print closes for a date

Yahoo Finance via yfinance is a convenience feed for interim updates. Final
settlement values go in results.json after checking the official source
(CLAUDE.md §6).
"""
from __future__ import annotations

import argparse
import datetime as dt
import math
import sys

try:
    import yfinance as yf
except ImportError:  # tests exercise the merge logic without the network client
    yf = None

from glcore import SEASONS, load_json, save_json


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


def _valid(value) -> bool:
    return isinstance(value, (int, float)) and math.isfinite(value) and value > 0


def latest_prices(symbols: list[str]) -> dict:
    out = {}
    for s in symbols:
        try:
            value = round(float(yf.Ticker(s).fast_info["lastPrice"]), 4)
        except Exception as e:  # noqa: BLE001
            print(f"WARN no price for {s}: {e}", file=sys.stderr)
            continue
        if _valid(value):
            out[s] = value
        else:
            print(f"WARN invalid price for {s}; keeping the last valid value", file=sys.stderr)
    return out


def market_caps(tickers: list[str]) -> dict:
    out = {}
    for t in tickers:
        try:
            value = int(yf.Ticker(t).fast_info["marketCap"])
        except Exception as e:  # noqa: BLE001
            print(f"WARN no market cap for {t}: {e}", file=sys.stderr)
            continue
        if _valid(value):
            out[t] = value
        else:
            print(f"WARN invalid market cap for {t}; keeping the last valid value", file=sys.stderr)
    return out


def merge_observations(previous: dict, symbols: list[str], cap_tickers: list[str],
                       fresh_prices: dict, fresh_caps: dict, now: dt.datetime) -> dict:
    """Layer fresh quotes over the last valid ones; never drop a valid observation."""
    stamp = now.astimezone(dt.timezone.utc).isoformat(timespec="minutes")
    prev_as_of = previous.get("as_of")
    prev_obs = previous.get("retrieved_at") or previous.get("observed_at") or {}
    out = dict(previous)
    out.pop("observed_at", None)
    retained, missing, unknown_age = [], [], []
    retrieved: dict[str, dict[str, str]] = {}
    for key, wanted, fresh in (("latest", symbols, fresh_prices), ("market_caps", cap_tickers, fresh_caps)):
        values = dict(previous.get(key) or {})
        times = dict(prev_obs.get(key) or {})
        for sym in wanted:
            if sym in fresh:
                values[sym], times[sym] = fresh[sym], stamp
            elif _valid(values.get(sym)):
                if sym not in times and prev_as_of:
                    times[sym] = prev_as_of  # legacy file: all quotes were retrieved at its as_of
                if sym not in times:
                    unknown_age.append(f"{key}:{sym}")
                retained.append(f"{key}:{sym}")
            else:
                values.pop(sym, None)
                times.pop(sym, None)
                missing.append(f"{key}:{sym}")
        out[key] = values
        retrieved[key] = times
    out["retrieved_at"] = retrieved
    all_times = [t for group in retrieved.values() for t in group.values()]
    out["as_of"] = None if unknown_age else (min(all_times) if all_times else prev_as_of)
    updated = len(fresh_prices) + len(fresh_caps)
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
    out["source"] = "Yahoo Finance (yfinance), interim only"
    return out


def close_on(symbols: list[str], date: str) -> dict:
    d = dt.date.fromisoformat(date)
    data = closes(symbols, (d - dt.timedelta(days=7)).isoformat(), (d + dt.timedelta(days=1)).isoformat())
    row = data.loc[:date].tail(1)
    return {s: round(float(row[s].iloc[0]), 4) for s in symbols if s in row and row[s].notna().iloc[0]}, str(row.index[-1].date())


def refresh_latest(sid: str) -> None:
    season = load_json(SEASONS / sid / "season.json")
    syms, cap_tickers = season_symbols(season)
    path = SEASONS / sid / "prices.json"
    previous = load_json(path, {}) or {}
    prices = merge_observations(previous, syms, cap_tickers, latest_prices(syms),
                                market_caps(cap_tickers), dt.datetime.now(dt.timezone.utc))
    save_json(path, prices)
    r = prices["refresh"]
    print(f"Updated {path.relative_to(SEASONS.parent)}: refresh {r['status']} "
          f"({r['updated']}/{r['expected']}; retained {len(r['retained'])}, missing {len(r['missing'])})")


def active_season() -> str:
    idx = load_json(SEASONS / "index.json")
    return idx["active"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("season", nargs="?")
    ap.add_argument("--start", help="record starting prices as the close on this date")
    ap.add_argument("--close-on", help="print closes for this date (no file changes)")
    args = ap.parse_args()

    if not args.season and not args.start and not args.close_on:
        # Daily refresh: the active season plus any next-season preview (for its "Today" values).
        # A final season's prices are frozen at settlement.
        idx = load_json(SEASONS / "index.json")
        for sid in idx["seasons"]:
            st = (load_json(SEASONS / sid / "season.json") or {}).get("status")
            if st != "final" and (sid == idx["active"] or st in ("planning", "picks_open")):
                refresh_latest(sid)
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
        refresh_latest(sid)
        return
    save_json(path, prices)
    print(f"Updated {path.relative_to(SEASONS.parent)}")


if __name__ == "__main__":
    main()
