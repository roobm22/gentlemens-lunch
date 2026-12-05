"""Summarize the last price refresh for the workflow run.

  python scripts/market_report.py

Reads seasons/<ID>/prices.json for the seasons fetch_prices.py refreshes and compares their
flags with the committed copy. Writes a Markdown summary to $GITHUB_STEP_SUMMARY (or
stdout), warnings for stale, unavailable or flagged values, and "new_flags=true|false" to
$GITHUB_OUTPUT. A new flag makes an hourly run write back to main. Reads no picks.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess

import fetch_prices
import observations
import sources
from glcore import ROOT, SEASONS, load_json


def committed_prices(sid: str) -> dict:
    done = subprocess.run(["git", "show", f"HEAD:seasons/{sid}/prices.json"], cwd=ROOT,
                          capture_output=True, text=True)
    return json.loads(done.stdout) if done.returncode == 0 else {}


def new_flags(current: dict, committed: dict) -> list[dict]:
    known = {fetch_prices.flag_key(f) for f in committed.get("flags") or []}
    return [f for f in current.get("flags") or [] if fetch_prices.flag_key(f) not in known]


def report(registry: dict, season: dict, prices: dict, committed: dict,
           now: dt.datetime) -> tuple[list[str], list[str], bool]:
    """(summary lines, warning messages, whether a flag is new)."""
    sid = season["id"]
    refresh = prices.get("refresh") or {}
    lines = [f"## Market data {sid}",
             f"Last refresh {refresh.get('attempted_at', 'never')}: {refresh.get('status', 'unknown')} "
             f"({refresh.get('updated', 0)}/{refresh.get('expected', 0)}).",
             "", "| Instrument | Availability | Freshness | Observed | Retrieved | Source |",
             "| --- | --- | --- | --- | --- | --- |"]
    warnings = []
    for iid, obs in observations.from_prices(registry, season, prices, now).items():
        lines.append(f"| {iid} | {obs['availability']} | {obs['freshness']} | {obs['observed_at'] or 'unknown'} "
                     f"| {obs['retrieved_at'] or 'unknown'} | {obs['source']['provider']} ({obs['role']}) |")
        if obs["availability"] == "unavailable" or obs["freshness"] == "stale":
            warnings.append(f"{sid} {iid}: {obs['availability']}, {obs['freshness']}")
    fresh = new_flags(prices, committed)
    flags = prices.get("flags") or []
    lines += ["", f"### Flags ({len(flags)}, {len(fresh)} new)"]
    for flag in flags:
        mark = "**new** " if flag in fresh else ""
        text = f"{flag['type']} {flag['series']}:{flag['symbol']}: {flag['detail']}"
        lines.append(f"- {mark}{text}")
        warnings.append(f"{sid} flag: {text}")
    if not flags:
        lines.append("None.")
    return lines, warnings, bool(fresh)


def main() -> None:
    registry = sources.load_registry()
    summary, any_new = [], False
    for sid in fetch_prices.default_seasons():
        season = load_json(SEASONS / sid / "season.json")
        prices = load_json(SEASONS / sid / "prices.json")
        if prices is None:
            continue
        lines, warnings, is_new = report(registry, season, prices, committed_prices(sid),
                                         dt.datetime.now(dt.timezone.utc))
        summary += lines + [""]
        any_new = any_new or is_new
        for warning in warnings:
            print("::warning::" + warning.replace("\n", " "))
    text = "\n".join(summary) + "\n"
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(text)
    else:
        print(text)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(f"new_flags={'true' if any_new else 'false'}\n")


if __name__ == "__main__":
    main()
