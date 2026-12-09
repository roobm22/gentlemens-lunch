"""Capture and verify weekly Gentlemen's Lunch standings and expected standings snapshots.

Writes permanent, privacy-checked JSON snapshots to:
  archive/weekly-snapshots/<SEASON>/YYYY-MM-DD.json

Design guarantees:
- Reference timezone: America/New_York (scheduled Sunday evening after daily refresh).
- Reuses scripts/glcore.py scoring and tie-breaking logic exactly (no new models).
- Clearly separates actual results/points from interim projected results/points.
- Never fabricates values or substitutes 0 for missing/unrevealed data.
- Enforces reveal eligibility (fails closed if unrevealed picks exist) and deep
  privacy scanning.
- Computes rank and points deltas against the previous valid comparable snapshot.
- Idempotent: repeated runs for the same scheduled period verify and preserve the
  existing snapshot rather than silently overwriting it.

Usage:
  python3 scripts/weekly_snapshot.py
  python3 scripts/weekly_snapshot.py --season GL27 --dry-run
  python3 scripts/weekly_snapshot.py --verify
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any

import certification
import glcore
from public_archive_lib import (
    BACKUP_HEALTH_PATH,
    REFERENCE_TZ,
    SCHEMA_VERSION,
    WEEKLY_SNAPSHOTS_DIR,
    IntegrityError,
    PrivacyViolationError,
    assert_public_payload_safe,
    format_iso_et,
    format_iso_utc,
    load_backup_health,
    load_public_data_bundle,
    parse_iso_timestamp,
    save_backup_health,
    score_season_from_inputs,
    sha256_canonical_json,
    utc_now,
    write_strict_json,
)

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DEFAULT_STALE_THRESHOLD_HOURS = 84.0  # Accommodates Fri close -> Sun evening ET + 3-day holiday weekends


def resolve_period_date(period_date_arg: str | None, now: dt.datetime) -> dt.date:
    """Resolve the Sunday scheduled snapshot date in America/New_York."""
    if period_date_arg:
        if not DATE_RE.match(period_date_arg):
            raise IntegrityError(f"Invalid --period-date '{period_date_arg}'; expected YYYY-MM-DD.")
        try:
            return dt.date.fromisoformat(period_date_arg)
        except ValueError as exc:
            raise IntegrityError(f"Invalid calendar date '{period_date_arg}'") from exc

    now_et = now.astimezone(REFERENCE_TZ)
    today_et = now_et.date()
    # Map any day of week to the most recent Sunday (Sunday -> 0 days back, Monday -> 1 day back).
    days_since_sunday = (today_et.weekday() + 1) % 7
    return today_et - dt.timedelta(days=days_since_sunday)


def select_target_season(bundle: dict[str, Any], season_arg: str | None) -> str | None:
    """Select the target season for a weekly snapshot.

    Order of preference when --season is omitted:
    1. First indexed season with an active revealed non-final status (live/active/revealed).
    2. seasons/index.json 'active' season if it is not final.
    3. Newest non-final indexed season (e.g. GL27 while planning/picks_open).
    4. None if all indexed seasons are already final.
    """
    seasons = bundle["seasons"]
    if season_arg:
        if season_arg not in seasons:
            raise IntegrityError(f"Season '{season_arg}' not found in seasons/index.json.")
        return season_arg

    ordered_ids = list(bundle["index"]["seasons"])
    for sid in ordered_ids:
        st = str(seasons[sid]["season"].get("status") or "").lower()
        if st in ("live", "active", "revealed"):
            return sid

    active_id = bundle["index"].get("active")
    if active_id in seasons and str(seasons[active_id]["season"].get("status") or "").lower() != "final":
        return active_id

    for sid in ordered_ids:
        st = str(seasons[sid]["season"].get("status") or "").lower()
        if st != "final":
            return sid

    return None


def expected_market_symbols(categories: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    price_syms: set[str] = set()
    cap_tickers: set[str] = set()
    for cat in categories:
        live = cat.get("live") or {}
        kind = live.get("kind")
        if kind == "price" and live.get("symbol"):
            price_syms.add(live["symbol"])
        elif kind == "rank_by_market_cap":
            cap_tickers.update(cat.get("items") or [])
        elif kind == "top_market_cap":
            cap_tickers.update((live.get("names") or {}).keys())
        elif kind == "market_cap_over_under" and live.get("ticker"):
            cap_tickers.add(live["ticker"])
    return sorted(price_syms), sorted(cap_tickers)


def assess_data_freshness(
    season_meta: dict[str, Any],
    categories: list[dict[str, Any]],
    results: dict[str, Any],
    prices: dict[str, Any] | None,
    now: dt.datetime,
    stale_threshold_hours: float = DEFAULT_STALE_THRESHOLD_HOURS,
) -> dict[str, Any]:
    """Inspect market price timestamps and symbol coverage; return freshness & warnings."""
    warnings: list[str] = []
    status_lower = str(season_meta.get("status") or "").lower()

    price_syms, cap_tickers = expected_market_symbols(categories)
    latest_prices = (prices or {}).get("latest") or {}
    market_caps = (prices or {}).get("market_caps") or {}

    missing_symbols: list[str] = []
    for sym in price_syms:
        if sym not in latest_prices or latest_prices[sym] is None:
            missing_symbols.append(f"price:{sym}")
    for ticker in cap_tickers:
        if ticker not in market_caps or market_caps[ticker] is None:
            missing_symbols.append(f"market_cap:{ticker}")

    prices_as_of_raw = (prices or {}).get("as_of")
    prices_as_of = parse_iso_timestamp(prices_as_of_raw)
    age_hours: float | None = None
    if prices_as_of is not None:
        age_hours = round((now - prices_as_of).total_seconds() / 3600.0, 2)

    has_market_categories = bool(price_syms or cap_tickers)
    if status_lower == "final":
        freshness_status = "frozen_final"
    elif not has_market_categories:
        freshness_status = "fresh"
    elif prices is None or prices_as_of is None:
        freshness_status = "unavailable"
        warnings.append("Market prices snapshot (prices.json) is missing or has no as_of timestamp.")
    else:
        if age_hours is not None and age_hours > stale_threshold_hours:
            freshness_status = "stale"
            warnings.append(
                f"Market prices are stale: as_of={prices_as_of_raw} ({age_hours:.1f}h old, "
                f"threshold {stale_threshold_hours:.0f}h)."
            )
        elif age_hours is not None and age_hours < -1.0:
            freshness_status = "stale"
            warnings.append(
                f"Market prices timestamp ({prices_as_of_raw}) is ahead of snapshot capture time."
            )
        else:
            freshness_status = "fresh"

        refresh = (prices or {}).get("refresh") or {}
        if refresh.get("status") in ("partial", "failed"):
            if freshness_status == "fresh":
                freshness_status = "partial"
            warnings.append(
                f"Last market refresh ({refresh.get('attempted_at')}) was {refresh.get('status')}; "
                f"{len(refresh.get('retained') or [])} symbol(s) kept earlier observations."
            )
        if missing_symbols:
            if freshness_status == "fresh":
                freshness_status = "partial"
            warnings.append(
                f"Missing interim market data for {len(missing_symbols)} symbol(s): "
                + ", ".join(missing_symbols)
            )

    # Latest curated result date
    result_dates = [
        str(r["date"])
        for r in (results or {}).values()
        if isinstance(r, dict) and r.get("date")
    ]
    latest_result_date = max(result_dates) if result_dates else None

    return {
        "status": freshness_status,
        "prices_as_of": prices_as_of_raw,
        "prices_source": (prices or {}).get("source"),
        "prices_age_hours": age_hours,
        "stale_threshold_hours": stale_threshold_hours,
        "missing_market_symbols": missing_symbols,
        "latest_result_date": latest_result_date,
        "warnings": warnings,
    }


def verify_weekly_snapshot_dict(data: dict[str, Any], label: str = "weekly_snapshot") -> str:
    """Validate structure, SHA-256 integrity, and privacy compliance of a weekly snapshot."""
    if not isinstance(data, dict) or data.get("snapshot_type") != "weekly_standings_snapshot":
        raise IntegrityError(f"{label}: invalid snapshot_type")
    integrity = data.get("integrity") or {}
    expected_sha = integrity.get("payload_sha256")
    if not expected_sha:
        raise IntegrityError(f"{label}: missing integrity.payload_sha256")
    hashable = {k: v for k, v in data.items() if k != "integrity"}
    actual_sha = sha256_canonical_json(hashable)
    if actual_sha != expected_sha:
        raise IntegrityError(f"{label}: payload_sha256 mismatch (expected {expected_sha}, got {actual_sha})")
    assert_public_payload_safe(data, label)

    # Privacy check: if competition.picks_revealed is false, standings & question points must be withheld.
    comp = data.get("competition") or {}
    if not comp.get("picks_revealed"):
        if (data.get("current_standings") or {}).get("available") is True:
            raise PrivacyViolationError(f"{label}: unrevealed season must not expose current standings")
        if (data.get("expected_standings") or {}).get("available") is True:
            raise PrivacyViolationError(f"{label}: unrevealed season must not expose expected standings")
        for q in data.get("questions") or []:
            if q.get("actual_participant_points") is not None or q.get("projected_participant_points") is not None:
                raise PrivacyViolationError(
                    f"{label}: unrevealed season must not expose participant points for question '{q.get('id')}'"
                )
    return actual_sha


def find_previous_valid_snapshot(
    season_dir: Path,
    period_date: dt.date,
) -> tuple[dict[str, Any] | None, Path | None, list[str]]:
    """Find the most recent valid snapshot strictly before period_date for the same season."""
    warnings: list[str] = []
    if not season_dir.exists():
        return None, None, warnings

    candidates: list[tuple[dt.date, Path]] = []
    for p in season_dir.glob("*.json"):
        if not DATE_RE.match(p.stem):
            continue
        try:
            d = dt.date.fromisoformat(p.stem)
        except ValueError:
            continue
        if d < period_date:
            candidates.append((d, p))

    for _, cand_path in sorted(candidates, key=lambda x: x[0], reverse=True):
        try:
            data = glcore.load_json(cand_path)
            verify_weekly_snapshot_dict(data, label=cand_path.name)
            return data, cand_path, warnings
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Skipped invalid prior snapshot {cand_path.name}: {exc}")
            continue

    return None, None, warnings


def _build_question_market_context(cat: dict[str, Any], prices: dict[str, Any] | None) -> dict[str, Any] | None:
    live = cat.get("live") or {}
    if not live:
        return None
    kind = live.get("kind")
    latest = (prices or {}).get("latest") or {}
    start_vals = ((prices or {}).get("start") or {}).get("values") or {}
    caps = (prices or {}).get("market_caps") or {}

    ctx: dict[str, Any] = {
        "kind": kind,
        "observed_at": (prices or {}).get("as_of"),
        "source": (prices or {}).get("source"),
    }
    if kind == "price":
        sym = live.get("symbol")
        ctx["symbol"] = sym
        ctx["latest_value"] = latest.get(sym)
        ctx["start_value"] = start_vals.get(sym)
        # Per-symbol retrieval time when recorded (GL-11), so a retained quote keeps its age.
        retrieved = (((prices or {}).get("retrieved_at") or {}).get("latest") or {})
        if (prices or {}).get("retrieved_at") is not None:
            ctx["observed_at"] = retrieved.get(sym)
    elif kind == "rank_by_market_cap":
        items = list(cat.get("items") or [])
        ctx["items"] = items
        ctx["market_caps"] = {t: caps.get(t) for t in items}
    elif kind == "top_market_cap":
        names = dict(live.get("names") or {})
        ctx["tickers"] = sorted(names.keys())
        ctx["market_caps"] = {t: caps.get(t) for t in sorted(names.keys())}
    elif kind == "market_cap_over_under":
        ticker = live.get("ticker")
        ctx["ticker"] = ticker
        ctx["threshold"] = live.get("threshold")
        ctx["market_cap"] = caps.get(ticker)
    return ctx


def _extract_outcome_object(ctype: str, sc_result: dict[str, Any], res_meta: dict[str, Any]) -> dict[str, Any] | None:
    if not sc_result:
        return None
    if ctype == "winner_runnerup":
        if sc_result.get("winner") is None and sc_result.get("runner_up") is None:
            return None
        out = {"winner": sc_result.get("winner"), "runner_up": sc_result.get("runner_up")}
        if res_meta.get("score"):
            out["score"] = res_meta["score"]
        return out
    if ctype == "exact":
        return {"answer": sc_result["answer"]} if sc_result.get("answer") is not None else None
    if ctype == "closest":
        return {"value": sc_result["value"]} if sc_result.get("value") is not None else None
    if ctype == "ranking":
        return {"order": sc_result["order"]} if sc_result.get("order") else None
    return sc_result


def build_weekly_snapshot_payload(
    season_id: str,
    bundle: dict[str, Any],
    period_date: dt.date,
    previous_snapshot: dict[str, Any] | None = None,
    previous_snapshot_path: Path | None = None,
    prior_warnings: list[str] | None = None,
    provenance: str = "contemporaneous",
    root: Path = glcore.ROOT,
    now: dt.datetime | None = None,
    stale_threshold_hours: float = DEFAULT_STALE_THRESHOLD_HOURS,
) -> dict[str, Any]:
    """Build a complete, privacy-checked weekly snapshot payload."""
    if provenance not in ("contemporaneous", "manual", "reconstructed"):
        raise IntegrityError(f"Unsupported provenance '{provenance}'")

    now = now or utc_now()
    s_bundle = bundle["seasons"][season_id]
    raw_season = s_bundle["raw_season"]
    season_meta = s_bundle["season"]
    categories = s_bundle["categories"]
    reveal = s_bundle["reveal_eligibility"]
    picks = s_bundle["picks"]
    results = s_bundle["results"]
    prices = s_bundle["prices"]
    players_map = bundle["players"]
    player_ids = list(raw_season["players"])

    freshness = assess_data_freshness(
        season_meta,
        categories,
        results,
        prices,
        now=now,
        stale_threshold_hours=stale_threshold_hours,
    )
    all_warnings = list(prior_warnings or []) + list(freshness["warnings"])
    limitations: list[str] = []

    picks_revealed = bool(reveal["eligible"])

    # Score using glcore ONLY when picks are revealed; when unrevealed, still evaluate
    # category statuses & public market/result observations without participant picks!
    scored = score_season_from_inputs(
        raw_season,
        picks if picks_revealed else {},
        results,
        prices,
    )

    # Count questions by settlement status.
    completed_count = 0
    live_count = 0
    pending_count = 0
    postponed_count = 0
    cancelled_count = 0
    for c in scored["categories"]:
        st = c["status"]
        if st == "final":
            completed_count += 1
        elif st == "live":
            live_count += 1
        elif st == "postponed":
            postponed_count += 1
        elif st == "cancelled":
            cancelled_count += 1
        else:
            pending_count += 1
    unresolved_count = live_count + pending_count + postponed_count

    # Determine comparability against previous snapshot.
    prev_current_by_pid: dict[str, dict[str, Any]] = {}
    prev_expected_by_pid: dict[str, dict[str, Any]] = {}
    prev_comparable_current = False
    prev_comparable_expected = False
    prev_meta: dict[str, Any] = {
        "snapshot_id": None,
        "path": None,
        "period_date": None,
        "comparable_current": False,
        "comparable_expected": False,
        "reason": "No previous weekly snapshot exists for this season.",
    }

    if previous_snapshot is not None:
        prev_rel = (
            str(previous_snapshot_path.relative_to(root))
            if previous_snapshot_path is not None and previous_snapshot_path.is_relative_to(root)
            else (str(previous_snapshot_path) if previous_snapshot_path else None)
        )
        prev_cur = previous_snapshot.get("current_standings") or {}
        prev_exp = previous_snapshot.get("expected_standings") or {}
        prev_comparable_current = bool(picks_revealed and prev_cur.get("available"))
        prev_comparable_expected = bool(picks_revealed and prev_exp.get("available"))
        if prev_comparable_current:
            for e in prev_cur.get("entries") or []:
                prev_current_by_pid[e["participant_id"]] = e
        if prev_comparable_expected:
            for e in prev_exp.get("entries") or []:
                prev_expected_by_pid[e["participant_id"]] = e

        if prev_comparable_current or prev_comparable_expected:
            comp_reason = "Compared against previous valid weekly snapshot."
        elif not picks_revealed:
            comp_reason = "Current snapshot predictions are not yet publicly revealed."
        else:
            comp_reason = "Previous snapshot did not have publicly revealed standings."

        prev_meta = {
            "snapshot_id": previous_snapshot.get("snapshot_id"),
            "path": prev_rel,
            "period_date": (previous_snapshot.get("scheduled_period") or {}).get("date"),
            "comparable_current": prev_comparable_current,
            "comparable_expected": prev_comparable_expected,
            "reason": comp_reason,
        }

    # Build current standings and expected standings blocks.
    if not picks_revealed:
        limitations.append(
            f"Predictions for {season_id} are not yet publicly revealed ({reveal['reason']}). "
            f"Current standings, expected standings, and per-question participant points are "
            f"withheld (null) rather than fabricated or zero-filled."
        )
        current_standings_block = {
            "available": False,
            "unavailable_reason": reveal["reason"],
            "delta_convention": "rank_change = previous_rank - current_rank (positive = moved up)",
            "tiebreak_applied": None,
            "leaders": None,
            "entries": [
                {
                    "participant_id": pid,
                    "display_name": players_map.get(pid, {}).get("name", pid),
                    "rank": None,
                    "points": None,
                    "points_by_question": None,
                    "previous_rank": None,
                    "rank_change": None,
                    "previous_points": None,
                    "points_change": None,
                }
                for pid in player_ids
            ],
        }
        expected_standings_block = {
            "available": False,
            "unavailable_reason": reveal["reason"],
            "methodology": "glcore.score_season (final + live interim categories; dense-tier closest/ranking; defending-champion tiebreak)",
            "delta_convention": "expected_rank_change = previous_expected_rank - expected_rank (positive = moved up)",
            "tiebreak_applied": None,
            "projected_leaders": None,
            "entries": [
                {
                    "participant_id": pid,
                    "display_name": players_map.get(pid, {}).get("name", pid),
                    "expected_rank": None,
                    "expected_points": None,
                    "projected_points_by_question": None,
                    "previous_expected_rank": None,
                    "expected_rank_change": None,
                    "previous_expected_points": None,
                    "expected_points_change": None,
                }
                for pid in player_ids
            ],
        }
    else:
        if freshness["missing_market_symbols"]:
            limitations.append(
                "Expected standings reflect only available interim market symbols; missing symbols: "
                + ", ".join(freshness["missing_market_symbols"])
            )
        if pending_count > 0:
            limitations.append(
                f"{pending_count} unresolved question(s) have no live interim outcome and contribute "
                f"no projected points under existing glcore scoring rules."
            )

        current_entries = []
        for row in scored["standings_current"]:
            pid = row["player"]
            per_q_actual = {
                c["id"]: c["points_awarded"][pid]
                for c in scored["categories"]
                if c["status"] == "final"
            }
            prev_e = prev_current_by_pid.get(pid)
            prev_rank = prev_e["rank"] if prev_e and prev_e.get("rank") is not None else None
            prev_pts = prev_e["points"] if prev_e and prev_e.get("points") is not None else None
            current_entries.append({
                "participant_id": pid,
                "display_name": players_map.get(pid, {}).get("name", pid),
                "rank": row["rank"],
                "points": row["points"],
                "points_by_question": per_q_actual,
                "previous_rank": prev_rank,
                "rank_change": (prev_rank - row["rank"]) if prev_rank is not None else None,
                "previous_points": prev_pts,
                "points_change": (row["points"] - prev_pts) if prev_pts is not None else None,
            })

        expected_entries = []
        for row in scored["standings_projected"]:
            pid = row["player"]
            per_q_proj = {
                c["id"]: c["points_awarded"][pid]
                for c in scored["categories"]
                if c["status"] in ("final", "live")
            }
            prev_e = prev_expected_by_pid.get(pid)
            prev_erank = prev_e["expected_rank"] if prev_e and prev_e.get("expected_rank") is not None else None
            prev_epts = prev_e["expected_points"] if prev_e and prev_e.get("expected_points") is not None else None
            expected_entries.append({
                "participant_id": pid,
                "display_name": players_map.get(pid, {}).get("name", pid),
                "expected_rank": row["rank"],
                "expected_points": row["points"],
                "projected_points_by_question": per_q_proj,
                "previous_expected_rank": prev_erank,
                "expected_rank_change": (prev_erank - row["rank"]) if prev_erank is not None else None,
                "previous_expected_points": prev_epts,
                "expected_points_change": (row["points"] - prev_epts) if prev_epts is not None else None,
            })

        current_standings_block = {
            "available": True,
            "unavailable_reason": None,
            "delta_convention": "rank_change = previous_rank - current_rank (positive = moved up)",
            "tiebreak_applied": scored["tiebreak"],
            "leaders": scored["champions"] if any(scored["current"].values()) else [],
            "entries": current_entries,
        }
        expected_standings_block = {
            "available": True,
            "unavailable_reason": None,
            "methodology": "glcore.score_season (final + live interim categories; dense-tier closest/ranking; defending-champion tiebreak)",
            "delta_convention": "expected_rank_change = previous_expected_rank - expected_rank (positive = moved up)",
            "tiebreak_applied": scored["tiebreak_projected"],
            "projected_leaders": scored["projected_leaders"] if any(scored["projected"].values()) else [],
            "entries": expected_entries,
        }

    # Build question-level historical context (strict separation of actual vs projected).
    questions_out: list[dict[str, Any]] = []
    for c in scored["categories"]:
        st = c["status"]
        res_meta = c["result_meta"]
        outcome_obj = _extract_outcome_object(c["type"], c["result"], res_meta)
        market_ctx = _build_question_market_context(c, prices)

        actual_outcome = outcome_obj if st == "final" else None
        projected_outcome = outcome_obj if st == "live" else None

        if res_meta.get("date"):
            obs_ts = res_meta["date"]
            src_ref = res_meta.get("source")
        elif st == "live" and market_ctx and market_ctx.get("observed_at"):
            obs_ts = market_ctx["observed_at"]
            src_ref = market_ctx.get("source")
        elif market_ctx and market_ctx.get("observed_at"):
            obs_ts = market_ctx["observed_at"]
            src_ref = market_ctx.get("source")
        else:
            obs_ts = None
            src_ref = res_meta.get("source")

        if not picks_revealed:
            points_basis = "withheld_unrevealed"
            actual_pts = None
            projected_pts = None
        elif st == "final":
            points_basis = "actual_final"
            actual_pts = dict(c["points_awarded"])
            projected_pts = dict(c["points_awarded"])
        elif st == "live":
            points_basis = "interim_projected"
            actual_pts = None
            projected_pts = dict(c["points_awarded"])
        elif st == "cancelled":
            points_basis = "cancelled"
            actual_pts = None
            projected_pts = None
        elif st == "postponed":
            points_basis = "postponed"
            actual_pts = None
            projected_pts = None
        else:
            points_basis = "unresolved"
            actual_pts = None
            projected_pts = None

        questions_out.append({
            "id": c["id"],
            "name": c.get("name"),
            "question": c.get("question"),
            "group": c.get("group"),
            "type": c.get("type"),
            "points_rule": c.get("points"),
            "unit": c.get("unit"),
            "scheduled_date": c.get("date"),
            "settlement_status": st,
            "actual_outcome": actual_outcome,
            "projected_outcome": projected_outcome,
            "market_context": market_ctx,
            "observation_timestamp": obs_ts,
            "source_reference": src_ref,
            "result_note": res_meta.get("note"),
            "points_basis": points_basis,
            "actual_participant_points": actual_pts,
            "projected_participant_points": projected_pts,
        })

    # Build week-over-week writeup summary for Robert's standings commentary.
    wow_summary = _build_week_over_week_summary(
        previous_snapshot=previous_snapshot,
        current_standings=current_standings_block,
        expected_standings=expected_standings_block,
        questions=questions_out,
    )

    if not picks_revealed:
        completeness_status = "unrevealed"
    elif freshness["status"] in ("stale", "unavailable", "partial"):
        completeness_status = "partial"
    else:
        completeness_status = "complete"

    iso_year, iso_week, _ = period_date.isocalendar()
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "snapshot_type": "weekly_standings_snapshot",
        "provenance": provenance,
        "snapshot_id": f"{season_id}-{period_date.isoformat()}",
        "scheduled_period": {
            "date": period_date.isoformat(),
            "iso_week": f"{iso_year:04d}-W{iso_week:02d}",
            "timezone": "America/New_York",
            "scheduled_window": (
                "Manual capture (America/New_York)"
                if provenance == "manual"
                else "Sunday 20:00 America/New_York"
            ),
        },
        "captured_at": format_iso_utc(now),
        "captured_at_et": format_iso_et(now),
        "previous_snapshot": prev_meta,
        "competition": {
            "id": season_id,
            "year": season_meta.get("year"),
            "title": season_meta.get("title"),
            "status": season_meta.get("status"),
            "picks_revealed": picks_revealed,
            "settlement_date": season_meta.get("settlement_date"),
            "tiebreak_rule": season_meta.get("tiebreak", "defending_champion"),
            "defending_champion": glcore.defending_champion(raw_season),
            "question_counts": {
                "total": len(questions_out),
                "completed": completed_count,
                "live_projected": live_count,
                "unresolved": unresolved_count,
                "pending": pending_count,
                "postponed": postponed_count,
                "cancelled": cancelled_count,
            },
            "last_data_update": {
                "prices_as_of": freshness["prices_as_of"],
                "prices_source": freshness["prices_source"],
                "site_generated_at": s_bundle.get("site_generated_at"),
                "latest_result_date": freshness["latest_result_date"],
            },
            "data_freshness": {
                "status": freshness["status"],
                "prices_age_hours": freshness["prices_age_hours"],
                "stale_threshold_hours": freshness["stale_threshold_hours"],
                "missing_market_symbols": freshness["missing_market_symbols"],
                "warnings": all_warnings,
            },
            "completeness": {
                "status": completeness_status,
                "current_standings_available": current_standings_block["available"],
                "expected_standings_available": expected_standings_block["available"],
                "limitations": limitations,
            },
        },
        "current_standings": current_standings_block,
        "expected_standings": expected_standings_block,
        "questions": questions_out,
        "week_over_week_summary": wow_summary,
    }

    assert_public_payload_safe(payload, f"weekly_snapshot:{season_id}:{period_date.isoformat()}")
    payload["integrity"] = {
        "payload_sha256": sha256_canonical_json(payload),
        "privacy_checks_passed": True,
    }
    return payload


def _build_week_over_week_summary(
    previous_snapshot: dict[str, Any] | None,
    current_standings: dict[str, Any],
    expected_standings: dict[str, Any],
    questions: list[dict[str, Any]],
) -> dict[str, Any]:
    if previous_snapshot is None or not current_standings["available"]:
        return {
            "comparable": False,
            "previous_snapshot_id": previous_snapshot.get("snapshot_id") if previous_snapshot else None,
            "current_leader_changed": None,
            "expected_leader_changed": None,
            "newly_finalized_questions": [],
            "questions_driving_expected_changes": [],
        }

    prev_cur = previous_snapshot.get("current_standings") or {}
    prev_exp = previous_snapshot.get("expected_standings") or {}
    if not prev_cur.get("available"):
        return {
            "comparable": False,
            "previous_snapshot_id": previous_snapshot.get("snapshot_id"),
            "current_leader_changed": None,
            "expected_leader_changed": None,
            "newly_finalized_questions": [],
            "questions_driving_expected_changes": [],
        }

    prev_q_by_id = {q["id"]: q for q in (previous_snapshot.get("questions") or [])}
    newly_finalized = [
        q["id"]
        for q in questions
        if q["settlement_status"] == "final"
        and (prev_q_by_id.get(q["id"]) or {}).get("settlement_status") != "final"
    ]

    driving_questions = []
    for q in questions:
        prev_q = prev_q_by_id.get(q["id"])
        if not prev_q:
            continue
        curr_pts = q.get("projected_participant_points") or {}
        prev_pts = prev_q.get("projected_participant_points") or {}
        if curr_pts != prev_pts:
            deltas = {}
            for pid in sorted(set(curr_pts.keys()) | set(prev_pts.keys())):
                diff = (curr_pts.get(pid) or 0) - (prev_pts.get(pid) or 0)
                if diff != 0:
                    deltas[pid] = diff
            if deltas:
                driving_questions.append({
                    "question_id": q["id"],
                    "name": q.get("name"),
                    "settlement_status": q["settlement_status"],
                    "participant_point_deltas": deltas,
                    "max_abs_delta": max(abs(v) for v in deltas.values()),
                })
    driving_questions.sort(key=lambda item: (-item["max_abs_delta"], item["question_id"]))

    prev_cur_leaders = prev_cur.get("leaders") or []
    curr_leaders = current_standings.get("leaders") or []
    prev_exp_leaders = prev_exp.get("projected_leaders") or []
    curr_exp_leaders = expected_standings.get("projected_leaders") or []

    return {
        "comparable": True,
        "previous_snapshot_id": previous_snapshot.get("snapshot_id"),
        "current_leader_changed": prev_cur_leaders != curr_leaders,
        "previous_current_leaders": prev_cur_leaders,
        "current_leaders": curr_leaders,
        "expected_leader_changed": prev_exp_leaders != curr_exp_leaders,
        "previous_expected_leaders": prev_exp_leaders,
        "expected_leaders": curr_exp_leaders,
        "newly_finalized_questions": newly_finalized,
        "questions_driving_expected_changes": driving_questions,
    }


def run_weekly_snapshot(
    season_arg: str | None = None,
    period_date_arg: str | None = None,
    provenance: str = "contemporaneous",
    root: Path = glcore.ROOT,
    out_root: Path = WEEKLY_SNAPSHOTS_DIR,
    health_path: Path = BACKUP_HEALTH_PATH,
    d1_public_export_path: Path | None = None,
    dry_run: bool = False,
    force: bool = False,
    now: dt.datetime | None = None,
    stale_threshold_hours: float = DEFAULT_STALE_THRESHOLD_HOURS,
) -> dict[str, Any]:
    now = now or utc_now()
    period_date = resolve_period_date(period_date_arg, now)
    bundle = load_public_data_bundle(
        root=root,
        d1_public_export_path=d1_public_export_path,
        now=now,
        require_canonical=certification.publishes(root, out_root, health_path),
    )

    season_id = select_target_season(bundle, season_arg)
    if season_id is None:
        return {
            "ok": True,
            "status": "skipped_no_active_non_final_season",
            "period_date": period_date.isoformat(),
            "changed": False,
        }

    season_dir = out_root / season_id
    out_path = season_dir / f"{period_date.isoformat()}.json"

    # Idempotent duplicate-period protection: preserve existing snapshot unless --force.
    if out_path.exists() and not force:
        existing = glcore.load_json(out_path)
        sha = verify_weekly_snapshot_dict(existing, label=str(out_path))
        return {
            "ok": True,
            "status": "already_exists_preserved",
            "season_id": season_id,
            "period_date": period_date.isoformat(),
            "path": str(out_path),
            "payload_sha256": sha,
            "changed": False,
        }

    prev_snap, prev_path, prior_warnings = find_previous_valid_snapshot(season_dir, period_date)
    payload = build_weekly_snapshot_payload(
        season_id=season_id,
        bundle=bundle,
        period_date=period_date,
        previous_snapshot=prev_snap,
        previous_snapshot_path=prev_path,
        prior_warnings=prior_warnings,
        provenance=provenance,
        root=root,
        now=now,
        stale_threshold_hours=stale_threshold_hours,
    )
    payload_sha = verify_weekly_snapshot_dict(payload, label=f"{season_id}/{period_date.isoformat()}.json")

    if not dry_run:
        write_strict_json(out_path, payload)
        verify_weekly_snapshot_dict(glcore.load_json(out_path), label=str(out_path))

        # Update backup-health.json
        health = load_backup_health(health_path)
        all_snaps = list(out_root.glob("*/*.json")) if out_root.exists() else []
        health["weekly_snapshot"] = {
            "last_success_at": payload["captured_at"],
            "last_season": season_id,
            "last_period_date": period_date.isoformat(),
            "last_path": str(out_path.relative_to(root)) if out_path.is_relative_to(root) else str(out_path),
            "last_payload_sha256": payload_sha,
            "total_weekly_snapshots": len(all_snaps),
            "data_freshness_status": payload["competition"]["data_freshness"]["status"],
            "completeness_status": payload["competition"]["completeness"]["status"],
        }
        health["last_updated_at"] = payload["captured_at"]
        save_backup_health(health, health_path)

    return {
        "ok": True,
        "status": "dry_run_validated" if dry_run else "created",
        "season_id": season_id,
        "period_date": period_date.isoformat(),
        "path": str(out_path),
        "payload_sha256": payload_sha,
        "picks_revealed": payload["competition"]["picks_revealed"],
        "data_freshness": payload["competition"]["data_freshness"]["status"],
        "completeness": payload["competition"]["completeness"]["status"],
        "previous_snapshot_id": payload["previous_snapshot"]["snapshot_id"],
        "warnings": payload["competition"]["data_freshness"]["warnings"],
        "changed": not dry_run,
    }


def verify_all_weekly_snapshots(out_root: Path = WEEKLY_SNAPSHOTS_DIR) -> dict[str, Any]:
    verified = []
    if out_root.exists():
        for snap_path in sorted(out_root.glob("*/*.json")):
            data = glcore.load_json(snap_path)
            sha = verify_weekly_snapshot_dict(data, label=str(snap_path))
            verified.append({
                "path": str(snap_path),
                "snapshot_id": data.get("snapshot_id"),
                "payload_sha256": sha,
                "picks_revealed": (data.get("competition") or {}).get("picks_revealed"),
            })
    return {"ok": True, "verified_count": len(verified), "snapshots": verified}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Capture and verify weekly standings snapshots.")
    ap.add_argument("--season", help="Target season ID (default: active/upcoming non-final season)")
    ap.add_argument("--period-date", help="Scheduled Sunday period date YYYY-MM-DD (default: America/New_York Sunday)")
    ap.add_argument(
        "--provenance",
        choices=("contemporaneous", "manual", "reconstructed"),
        default="contemporaneous",
        help="Snapshot provenance tag",
    )
    ap.add_argument("--root", type=Path, default=glcore.ROOT, help="Repository root")
    ap.add_argument("--out-root", type=Path, default=WEEKLY_SNAPSHOTS_DIR, help="Weekly snapshot root directory")
    ap.add_argument("--health-path", type=Path, default=BACKUP_HEALTH_PATH, help="Backup health status JSON path")
    ap.add_argument("--d1-public-export", type=Path, default=None, help="Optional allowlisted D1 public export JSON")
    ap.add_argument("--stale-threshold-hours", type=float, default=DEFAULT_STALE_THRESHOLD_HOURS)
    ap.add_argument("--dry-run", action="store_true", help="Build and validate without writing files")
    ap.add_argument("--force", action="store_true", help="Overwrite an existing snapshot for the same period")
    ap.add_argument("--verify", action="store_true", help="Verify all existing weekly snapshots")
    args = ap.parse_args(argv)

    if args.verify:
        print(json.dumps(verify_all_weekly_snapshots(args.out_root), indent=2))
        return 0

    result = run_weekly_snapshot(
        season_arg=args.season,
        period_date_arg=args.period_date,
        provenance=args.provenance,
        root=args.root,
        out_root=args.out_root,
        health_path=args.health_path,
        d1_public_export_path=args.d1_public_export,
        dry_run=args.dry_run,
        force=args.force,
        stale_threshold_hours=args.stale_threshold_hours,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (PrivacyViolationError, IntegrityError, certification.CertificationError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
