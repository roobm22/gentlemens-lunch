"""Read-only Kalshi market probability fetcher (docs/data-sources.md#data-use-permissions).

  python3 scripts/fetch_probabilities.py              # fetch quotes for open seasons into gitignored snapshots
  python3 scripts/fetch_probabilities.py --dry-run    # list Kalshi events that would be queried; no network

Strictly read-only (GET /markets only): never authenticates, never touches trading endpoints,
never reads picks.json or results.json, and refuses to run unless data_sources.json grants
kalshi.data_use.retrieval == true while status == "active". Writes only the gitignored
seasons/<ID>/probability_snapshot.json so the Pages deploy build can compute derived expected
points without committing raw odds to Git.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import glcore
import kalshi_adapter
import market_map
import sources

SNAPSHOT_FILE = "probability_snapshot.json"
DEFAULT_API_BASE = "https://api.elections.kalshi.com/trade-api/v2"
ALLOWED_URL = re.compile(r"^https://api\.elections\.kalshi\.com/trade-api/v2/markets\?[A-Za-z0-9._~=&%-]+$")
EVENT_TICKER = re.compile(r"^[A-Z0-9]+-[A-Z0-9]+$")
USER_AGENT = "gentlemens-lunch/1.0 (read-only market probability refresh)"
TIMEOUT_SECONDS = 15
PAGE_LIMIT = 200
MAX_PAGES = 10
MAX_ATTEMPTS = 3
REQUEST_PACE_SECONDS = 0.25


def event_ticker_of(market_id: str) -> str:
    """Kalshi event ticker for a mapped market id (the first two hyphen-separated segments)."""
    parts = str(market_id).split("-")
    if len(parts) < 2 or not parts[0] or not parts[1]:
        raise ValueError(f"cannot derive Kalshi event ticker from {market_id!r}")
    return f"{parts[0]}-{parts[1]}"


def mapped_market_ids(mapping: dict[str, Any]) -> set[str]:
    """Every market_id belonging to a verified question in a validated market_map.json."""
    ids: set[str] = set()
    for entry in (mapping.get("questions") or {}).values():
        if not isinstance(entry, dict) or entry.get("verified") is not True:
            continue
        for tier_name in ("winner", "answer"):
            tier = entry.get(tier_name)
            if isinstance(tier, dict):
                ids |= {row["market_id"] for row in tier.get("markets") or [] if row.get("market_id")}
        runner_up = entry.get("runner_up")
        if isinstance(runner_up, dict):
            for source in runner_up.get("sources") or []:
                if isinstance(source, dict):
                    ids |= {row["market_id"] for row in source.get("markets") or [] if row.get("market_id")}
    return ids


def fetch_event_markets(
    event_ticker: str,
    api_base: str = DEFAULT_API_BASE,
    *,
    opener=None,
    sleep=time.sleep,
) -> list[dict[str, Any]]:
    """Fetch all markets for one Kalshi event via GET /markets?event_ticker=... with pagination."""
    if not EVENT_TICKER.fullmatch(str(event_ticker)):
        raise ValueError(f"invalid Kalshi event ticker: {event_ticker!r}")
    base = api_base.rstrip("/")
    markets: list[dict[str, Any]] = []
    cursor: str | None = None
    open_url = opener or urllib.request.urlopen

    for _ in range(MAX_PAGES):
        params: dict[str, Any] = {"event_ticker": event_ticker, "limit": PAGE_LIMIT}
        if cursor:
            params["cursor"] = cursor
        url = f"{base}/markets?{urllib.parse.urlencode(params)}"
        if not ALLOWED_URL.fullmatch(url):
            raise ValueError(f"refused non-allowlisted Kalshi URL: {url}")
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}, method="GET")
        payload = _get_json(req, open_url, sleep)
        page = payload.get("markets")
        if not isinstance(page, list):
            raise ValueError(f"unexpected Kalshi response for {event_ticker}: missing 'markets' list")
        markets.extend(m for m in page if isinstance(m, dict))
        cursor = payload.get("cursor") or None
        if not cursor:
            break
        sleep(REQUEST_PACE_SECONDS)
    return markets


def _get_json(req: urllib.request.Request, open_url, sleep) -> dict[str, Any]:
    last_error: Exception | None = None
    for attempt in range(MAX_ATTEMPTS):
        try:
            with open_url(req, timeout=TIMEOUT_SECONDS) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Kalshi response was not a JSON object")
            return data
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code not in (429, 500, 502, 503, 504) or attempt == MAX_ATTEMPTS - 1:
                raise
            sleep(min(2.0 ** (attempt + 1), 8.0))
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt == MAX_ATTEMPTS - 1:
                raise
            sleep(min(2.0 ** (attempt + 1), 8.0))
    assert last_error is not None
    raise last_error


def fetch_season(
    season_dir: Path,
    season: dict[str, Any],
    registry: dict[str, Any],
    *,
    now: dt.datetime | None = None,
    dry_run: bool = False,
    opener=None,
    sleep=time.sleep,
) -> dict[str, Any]:
    """Fetch mapped quotes for one open season and write its ephemeral probability_snapshot.json."""
    sid = str(season["id"])
    provider = ((registry.get("probability") or {}).get("provider")) or "kalshi"
    uses = sources.data_use(registry, provider)
    if not uses["retrieval"]:
        return {"season": sid, "status": "disabled", "events": 0, "quotes": 0}

    mapping = market_map.load(season_dir / market_map.FILE_NAME)
    if mapping is None:
        return {"season": sid, "status": "no_mapping", "events": 0, "quotes": 0}
    problems = market_map.validate(mapping, season)
    if problems:
        raise ValueError(f"{sid} market_map.json invalid: {problems[0]}")

    wanted = mapped_market_ids(mapping)
    events = sorted({event_ticker_of(mid) for mid in wanted})
    if dry_run or not events:
        return {"season": sid, "status": "dry_run" if dry_run else "no_verified_markets",
                "events": len(events), "event_tickers": events, "mapped_markets": len(wanted), "quotes": 0}

    api_base = ((registry.get("providers") or {}).get(provider) or {}).get("url") or DEFAULT_API_BASE
    retrieved = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc).isoformat(timespec="seconds")
    quotes = []
    failed_events: list[str] = []

    for idx, event_ticker in enumerate(events):
        if idx > 0:
            sleep(REQUEST_PACE_SECONDS)
        try:
            raw_markets = fetch_event_markets(event_ticker, api_base, opener=opener, sleep=sleep)
        except Exception as exc:  # noqa: BLE001 (one failed event should not block the rest)
            failed_events.append(f"{event_ticker}: {exc}")
            print(f"WARN Kalshi fetch failed for {event_ticker}: {exc}", file=sys.stderr)
            continue
        for raw in raw_markets:
            ticker = raw.get("ticker")
            if ticker in wanted:
                quotes.append(dataclasses.asdict(kalshi_adapter.to_quote(raw, retrieved)))

    quotes.sort(key=lambda row: row["market_id"])
    snapshot_path = season_dir / SNAPSHOT_FILE
    if not quotes:
        snapshot_path.unlink(missing_ok=True)
        return {"season": sid, "status": "failed", "events": len(events), "quotes": 0, "errors": failed_events}

    payload = {
        "schema_version": 1,
        "season": sid,
        "provider": provider,
        "retrieved_at": retrieved,
        "quotes": quotes,
    }
    snapshot_path.write_text(glcore.json_text(payload), encoding="utf-8")
    return {
        "season": sid,
        "status": "partial" if failed_events else "ok",
        "events": len(events),
        "mapped_markets": len(wanted),
        "quotes": len(quotes),
        "errors": failed_events,
    }


def run(
    root: Path = glcore.ROOT,
    *,
    season_filter: str | None = None,
    dry_run: bool = False,
    strict: bool = False,
    now: dt.datetime | None = None,
    opener=None,
    sleep=time.sleep,
) -> tuple[int, list[dict[str, Any]]]:
    registry = sources.load_registry(root / sources.REGISTRY_NAME)
    index = glcore.load_json(root / "seasons" / "index.json") or {}
    results: list[dict[str, Any]] = []
    any_error = False

    for sid in index.get("seasons") or []:
        if season_filter and sid != season_filter:
            continue
        season_dir = root / "seasons" / sid
        season = glcore.load_json(season_dir / "season.json")
        if not season or season.get("status") == "final":
            continue
        if not (season_dir / market_map.FILE_NAME).exists():
            continue
        try:
            summary = fetch_season(season_dir, season, registry, now=now, dry_run=dry_run, opener=opener, sleep=sleep)
        except Exception as exc:  # noqa: BLE001
            any_error = True
            summary = {"season": sid, "status": "error", "error": str(exc)}
            print(f"WARN probability refresh failed for {sid}: {exc}", file=sys.stderr)
        if summary.get("errors") or summary.get("status") in ("failed", "error"):
            any_error = True
        results.append(summary)

    return (1 if strict and any_error else 0), results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=glcore.ROOT)
    ap.add_argument("--season", help="fetch only one season id (e.g. GL27)")
    ap.add_argument("--dry-run", action="store_true", help="list mapped Kalshi events without network calls")
    ap.add_argument("--strict", action="store_true", help="exit 1 if any event fetch fails")
    args = ap.parse_args(argv)
    code, results = run(args.root, season_filter=args.season, dry_run=args.dry_run, strict=args.strict)
    print(json.dumps({"results": results}, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
