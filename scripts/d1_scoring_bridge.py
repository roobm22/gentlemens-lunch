"""Private-boundary D1-to-Python scoring bridge for Gentlemen's Lunch (#32).

Consumes an allowlisted public-reveal D1 scoring export produced by
`worker/scripts/export-scoring-input.mjs`, validates reveal eligibility,
withdrawn-slot exclusions, participant/question coverage, and answer
normalization, scores deterministically using `scripts/glcore.py` (never a
replacement scorer), and produces:
  1. Compatible public site JSON (`site/data/<ID>.json` format).
  2. Compatible Phase 4 `--d1-public-export` bundle for `monthly_backup.py`,
     `weekly_snapshot.py`, and `final_snapshot.py`.
  3. Exact award-level parity verification (`--verify-parity <expected.json>`).

Usage:
  python3 scripts/d1_scoring_bridge.py --d1-export /tmp/d1.json --out-site-json /tmp/site.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sys
from pathlib import Path
from typing import Any

import certification
import glcore
import pick_corrections
import rule_config
from make_forms import today_values
from public_archive_lib import (
    ALLOWED_CATEGORY_FIELDS,
    ALLOWED_SEASON_FIELDS,
    IntegrityError,
    PrivacyViolationError,
    assert_public_payload_safe,
    evaluate_reveal_eligibility,
    filter_allowlist,
    format_iso_utc,
    git_head_sha,
    parse_iso_timestamp,
    sanitize_categories,
    sanitize_prices,
    sanitize_results,
    sanitize_revealed_picks,
    sanitize_season_metadata,
    score_season_from_inputs,
    sha256_canonical_json,
    utc_now,
    write_strict_json,
)

BRIDGE_VERSION = "1.0.0"


def _category_market_info(cat: dict[str, Any], prices: dict[str, Any] | None) -> dict[str, Any]:
    live = cat.get("live") or {}
    if live.get("kind") != "price" or not prices:
        return {}
    sym = live["symbol"]
    return {
        "symbol": sym,
        "start": (prices.get("start") or {}).get("values", {}).get(sym),
        "latest": (prices.get("latest") or {}).get("values", {}).get(sym)
        if isinstance((prices.get("latest") or {}).get("values"), dict)
        else (prices.get("latest") or {}).get(sym),
    }


def _semantic_scoring_payload(scored: dict[str, Any]) -> dict[str, Any]:
    return {
        "standings_current": scored["standings_current"],
        "standings_projected": scored["standings_projected"],
        "champions": scored["champions"],
        "projected_leaders": scored["projected_leaders"],
        "tiebreak": scored["tiebreak"],
        "tiebreak_projected": scored["tiebreak_projected"],
        "category_awards": [
            {
                "id": c["id"],
                "status": c["status"],
                "points_awarded": c["points_awarded"],
                "detail": c["detail"],
            }
            for c in scored["categories"]
        ],
    }


def _validate_pick_normalization(
    categories: list[dict[str, Any]],
    players: list[str],
    picks: dict[str, dict[str, Any]],
) -> None:
    player_set = set(players)
    cat_by_id = {c["id"]: c for c in categories}

    for pid, p_picks in picks.items():
        if pid not in player_set:
            raise IntegrityError(f"Exported picks contain unknown participant '{pid}'.")
        if not isinstance(p_picks, dict):
            raise IntegrityError(f"Malformed picks map for participant '{pid}'.")
        for qid, val in p_picks.items():
            if qid not in cat_by_id:
                raise IntegrityError(
                    f"Exported pick for '{pid}' references unknown question '{qid}'."
                )
            if val is None or (isinstance(val, str) and not val.strip()):
                continue
            cat = cat_by_id[qid]
            ctype = cat["type"]
            if ctype == "closest":
                if cat.get("unit") == "date":
                    if glcore.to_date(val) is None:
                        raise IntegrityError(
                            f"Invalid date pick for '{pid}' on question '{qid}'."
                        )
                else:
                    num = glcore.closest_number(val, cat.get("unit"))
                    if num is None or not math.isfinite(num):
                        raise IntegrityError(
                            f"Non-finite or invalid numeric pick for '{pid}' on question '{qid}'."
                        )
            elif ctype == "ranking":
                items = [str(t).strip().upper() for t in (cat.get("items") or [])]
                parsed = glcore.parse_order(val)
                if not items or sorted(parsed) != sorted(items):
                    raise IntegrityError(
                        f"Incomplete or invalid ranking permutation for '{pid}' on question '{qid}'."
                    )
            elif ctype in ("winner_runnerup", "exact"):
                if glcore.canon(val) is None:
                    raise IntegrityError(
                        f"Empty canonical text pick for '{pid}' on question '{qid}'."
                    )


def _merge_season_config(
    d1_comp: dict[str, Any],
    d1_questions: list[dict[str, Any]],
    season_config: dict[str, Any] | None,
) -> dict[str, Any]:
    d1_q_ids = [q["id"] for q in d1_questions]
    d1_q_by_id = {q["id"]: q for q in d1_questions}

    merged_season = dict(filter_allowlist(d1_comp, ALLOWED_SEASON_FIELDS))
    merged_cats = sanitize_categories(d1_questions)

    if season_config is not None:
        cfg_cats = season_config.get("categories") or []
        cfg_q_ids = [c["id"] for c in cfg_cats]
        if set(cfg_q_ids) != set(d1_q_ids):
            missing_in_d1 = sorted(set(cfg_q_ids) - set(d1_q_ids))
            extra_in_d1 = sorted(set(d1_q_ids) - set(cfg_q_ids))
            raise IntegrityError(
                f"Question coverage mismatch vs season.json: "
                f"missing_in_d1={missing_in_d1}, extra_in_d1={extra_in_d1}"
            )
        # GL-04: every rule-bearing field must match (or carry a recorded amendment);
        # season.json may no longer silently override what contestants were shown.
        try:
            rule_config.assert_no_drift(
                season_config,
                d1_questions,
                d1_cutoff=d1_comp.get("picks_close"),
            )
        except rule_config.RuleDriftError as exc:
            raise IntegrityError(str(exc)) from exc

        # Preserve season_config players and metadata where D1 omitted them, while ensuring roster equality.
        cfg_players = list(season_config.get("players") or [])
        d1_players = list(merged_season.get("players") or [])
        if cfg_players and set(cfg_players) != set(d1_players):
            raise IntegrityError(
                f"Participant roster mismatch vs season.json: "
                f"d1={sorted(d1_players)} vs season.json={sorted(cfg_players)}"
            )

        for k, v in filter_allowlist(season_config, ALLOWED_SEASON_FIELDS).items():
            if k in ("status", "reveals_at", "picks_close", "historical"):
                # D1 lifecycle, reveal time and cutoff stay authoritative; local config
                # may add a reveal authorization or withhold, never open a reveal.
                continue
            if k not in merged_season or merged_season[k] is None:
                merged_season[k] = v
            elif k == "players" and cfg_players:
                merged_season[k] = cfg_players

        merged_cats_list = []
        for cfg_cat in cfg_cats:
            d1_cat = d1_q_by_id[cfg_cat["id"]]
            merged_cat = {**d1_cat, **cfg_cat}
            merged_cats_list.append(merged_cat)
        merged_cats = sanitize_categories(merged_cats_list)

    merged_season["categories"] = merged_cats
    return merged_season


def run_bridge(
    d1_export: dict[str, Any],
    season_config: dict[str, Any] | None = None,
    results_override: dict[str, Any] | None = None,
    prices_override: dict[str, Any] | None = None,
    as_of: dt.datetime | None = None,
    root: Path = glcore.ROOT,
) -> dict[str, Any]:
    """Validate, score via scripts/glcore.py, and return bridge outputs."""
    if not isinstance(d1_export, dict) or d1_export.get("export_type") != "d1_scoring_input":
        raise IntegrityError("Input is not a valid d1_scoring_input export.")

    if d1_export.get("export_mode") != "public-reveal" or d1_export.get("public_export_allowed") is not True:
        raise PrivacyViolationError(
            "PRIVACY_VIOLATION: refusing to bridge non-public or unrevealed D1 export into public outputs."
        )

    assert_public_payload_safe(d1_export, "d1_scoring_input")

    d1_comp = d1_export.get("competition") or {}
    d1_questions = d1_export.get("questions") or []
    raw_picks = d1_export.get("picks") or {}
    withdrawn_slots = d1_export.get("withdrawn_slots") or []

    raw_season = _merge_season_config(d1_comp, d1_questions, season_config)
    now = as_of or parse_iso_timestamp(d1_export.get("exported_at")) or utc_now()
    reveal_info = evaluate_reveal_eligibility(raw_season, raw_picks, now=now)
    if not reveal_info["eligible"]:
        raise PrivacyViolationError(
            f"PRIVACY_VIOLATION: season '{raw_season.get('id')}' is not eligible for reveal "
            f"({reveal_info['reason']})."
        )

    sanitized_picks = sanitize_revealed_picks(raw_season, raw_picks, reveal_info) or {}

    # Enforce withdrawn-slot exclusion (never award points to withdrawn picks).
    for slot in withdrawn_slots:
        pid = slot.get("participant_id")
        qid = slot.get("question_id")
        if pid in sanitized_picks and sanitized_picks[pid].get(qid) is not None:
            raise IntegrityError(
                f"Withdrawn prediction for ({pid}, {qid}) unexpectedly retained a non-null pick value."
            )

    # Apply approved post-reveal pick corrections (leaves D1 unchanged; fails closed on mismatch).
    try:
        sanitized_picks, applied_corrections = pick_corrections.apply_pick_corrections(
            raw_season,
            sanitized_picks,
            withdrawn_slots=withdrawn_slots,
            now=now,
        )
    except pick_corrections.PickCorrectionError as exc:
        raise IntegrityError(str(exc)) from exc

    players_list = list(raw_season.get("players") or [])
    _validate_pick_normalization(raw_season["categories"], players_list, sanitized_picks)

    raw_results = results_override if results_override is not None else d1_export.get("results")
    raw_prices = prices_override if prices_override is not None else d1_export.get("prices")
    certification.require_certified(raw_season.get("id"), raw_results)
    clean_results = sanitize_results(raw_results)
    clean_prices = sanitize_prices(raw_prices)

    # Run authoritative glcore scoring twice to verify strict determinism.
    scored_1 = score_season_from_inputs(raw_season, sanitized_picks, clean_results, clean_prices)
    scored_2 = score_season_from_inputs(raw_season, sanitized_picks, clean_results, clean_prices)
    sem_hash_1 = sha256_canonical_json(_semantic_scoring_payload(scored_1))
    sem_hash_2 = sha256_canonical_json(_semantic_scoring_payload(scored_2))
    if sem_hash_1 != sem_hash_2:
        raise IntegrityError("Non-deterministic scoring output detected across identical bridge runs.")

    for slot in withdrawn_slots:
        pid = slot.get("participant_id")
        qid = slot.get("question_id")
        for c in scored_1["categories"]:
            if c["id"] == qid and c["points_awarded"].get(pid, 0) != 0:
                raise IntegrityError(
                    f"Withdrawn prediction ({pid}, {qid}) received non-zero points."
                )

    participants_meta = d1_export.get("participants") or []
    display_by_id = {
        str(p["id"]): str(p.get("display_name") or p["id"])
        for p in participants_meta
        if isinstance(p, dict) and p.get("id")
    }
    players_public = glcore.load_json(root / "players.json", {}) or {}

    players_out = []
    for pid in players_list:
        p_entry: dict[str, Any] = {
            "id": pid,
            "name": (players_public.get(pid) or {}).get("name") or display_by_id.get(pid, pid),
        }
        if isinstance(players_public.get(pid), dict) and "role" in players_public[pid]:
            p_entry["role"] = players_public[pid]["role"]
        players_out.append(p_entry)

    categories_out = []
    for c in scored_1["categories"]:
        cat_copy = dict(c)
        cat_copy["market"] = _category_market_info(cat_copy, clean_prices)
        categories_out.append(cat_copy)

    generated_at = format_iso_utc(now)
    provenance = {
        "bridge_version": BRIDGE_VERSION,
        "scorer_engine": "scripts/glcore.py",
        "scorer_git_sha": git_head_sha(root),
        "source_competition_id": raw_season["id"],
        "source_lifecycle_state": d1_comp.get("lifecycle_state"),
        "effective_set_sha256": d1_export.get("effective_set_sha256"),
        "semantic_sha256": sem_hash_1,
        "withdrawn_count": len(withdrawn_slots),
        "pick_corrections_applied": applied_corrections,
        "coverage": d1_export.get("coverage"),
    }

    site_payload: dict[str, Any] = {
        "generated_at": generated_at,
        "season": sanitize_season_metadata(raw_season),
        "players": players_out,
        "categories": categories_out,
        "standings_current": scored_1["standings_current"],
        "standings_projected": scored_1["standings_projected"],
        "champions": scored_1["champions"],
        "tiebreak": scored_1["tiebreak"],
        "tiebreak_projected": scored_1["tiebreak_projected"],
        "prices_as_of": (clean_prices or {}).get("as_of"),
        "prices_start_date": ((clean_prices or {}).get("start") or {}).get("date"),
        "market_caps": (clean_prices or {}).get("market_caps") or {},
        "today": today_values(raw_season, clean_prices),
        "scoring_provenance": provenance,
    }
    assert_public_payload_safe(site_payload, f"bridge_site_json:{raw_season['id']}")

    phase4_export: dict[str, Any] = {
        "schema_version": "1.0.0",
        "exported_at": generated_at,
        "source": "d1_scoring_bridge",
        "competitions": [
            {
                **sanitize_season_metadata(raw_season),
                "participants": [
                    {"id": p["id"], "display_name": p["name"]}
                    for p in players_out
                ],
                "categories": raw_season["categories"],
                "revealed_predictions": sanitized_picks,
                "results": clean_results,
                "prices": clean_prices,
                "updated_at": generated_at,
            }
        ],
    }
    assert_public_payload_safe(phase4_export, f"bridge_phase4_export:{raw_season['id']}")

    return {
        "competition_id": raw_season["id"],
        "site_payload": site_payload,
        "phase4_export": phase4_export,
        "scoring_provenance": provenance,
        "scored": scored_1,
    }


def verify_parity(bridge_site_payload: dict[str, Any], reference_path: Path) -> dict[str, Any]:
    """Compare every champion, tiebreak, standing, and per-question player award
    against an authoritative reference `site/data/<ID>.json` file.
    """
    ref = glcore.load_json(reference_path)
    if not isinstance(ref, dict):
        raise IntegrityError(f"Parity reference not found or invalid JSON: {reference_path}")

    if bridge_site_payload["champions"] != ref.get("champions"):
        raise IntegrityError(
            f"Champion mismatch: bridge={bridge_site_payload['champions']} vs ref={ref.get('champions')}"
        )
    if bridge_site_payload["tiebreak"] != ref.get("tiebreak"):
        raise IntegrityError(
            f"Tiebreak mismatch: bridge={bridge_site_payload['tiebreak']} vs ref={ref.get('tiebreak')}"
        )
    if bridge_site_payload["standings_current"] != ref.get("standings_current"):
        raise IntegrityError(
            f"standings_current mismatch vs {reference_path.name}"
        )
    if bridge_site_payload["standings_projected"] != ref.get("standings_projected"):
        raise IntegrityError(
            f"standings_projected mismatch vs {reference_path.name}"
        )

    ref_cats = {c["id"]: c for c in ref.get("categories") or []}
    bridge_cats = {c["id"]: c for c in bridge_site_payload.get("categories") or []}
    if set(ref_cats.keys()) != set(bridge_cats.keys()):
        raise IntegrityError(
            f"Category set mismatch: {sorted(bridge_cats)} != {sorted(ref_cats)}"
        )

    award_count = 0
    for cid, ref_cat in ref_cats.items():
        b_cat = bridge_cats[cid]
        if b_cat.get("status") != ref_cat.get("status"):
            raise IntegrityError(
                f"Category '{cid}' status mismatch: {b_cat.get('status')} != {ref_cat.get('status')}"
            )
        ref_pts = ref_cat.get("points_awarded") or {}
        b_pts = b_cat.get("points_awarded") or {}
        if b_pts != ref_pts:
            raise IntegrityError(
                f"Category '{cid}' points_awarded mismatch: {b_pts} != {ref_pts}"
            )
        award_count += len(ref_pts)

    return {
        "verified": True,
        "reference": str(reference_path),
        "categories_verified": len(ref_cats),
        "awards_verified": award_count,
        "champions": bridge_site_payload["champions"],
        "top_points": (
            bridge_site_payload["standings_current"][0]["points"]
            if bridge_site_payload["standings_current"]
            else None
        ),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Score an allowlisted D1 export using glcore.py.")
    ap.add_argument("--d1-export", type=Path, required=True, help="Path to export-scoring-input JSON")
    ap.add_argument("--season-config", type=Path, default=None, help="Optional seasons/<ID>/season.json")
    ap.add_argument("--results", type=Path, default=None, help="Optional results.json override")
    ap.add_argument("--prices", type=Path, default=None, help="Optional prices.json override")
    ap.add_argument("--as-of", default=None, help="Optional UTC ISO evaluation timestamp")
    ap.add_argument("--out-site-json", type=Path, default=None, help="Output site/data/<ID>.json path")
    ap.add_argument("--out-phase4-export", type=Path, default=None, help="Output Phase 4 --d1-public-export path")
    ap.add_argument("--verify-parity", type=Path, default=None, help="Reference site/data/<ID>.json to assert 100%% parity")
    ap.add_argument("--root", type=Path, default=glcore.ROOT, help="Repository root")
    args = ap.parse_args(argv)

    d1_export = glcore.load_json(args.d1_export)
    if d1_export is None:
        raise IntegrityError(f"D1 export file not found: {args.d1_export}")

    season_cfg = glcore.load_json(args.season_config) if args.season_config else None
    results_cfg = glcore.load_json(args.results) if args.results else None
    prices_cfg = glcore.load_json(args.prices) if args.prices else None
    as_of_dt = parse_iso_timestamp(args.as_of) if args.as_of else None

    out = run_bridge(
        d1_export=d1_export,
        season_config=season_cfg,
        results_override=results_cfg,
        prices_override=prices_cfg,
        as_of=as_of_dt,
        root=args.root,
    )
    # An output that can be published takes official results from results.json only.
    if certification.publishes(args.root, args.out_site_json, args.out_phase4_export):
        certification.require_canonical(
            out["competition_id"], out["phase4_export"]["competitions"][0]["results"], args.root)

    if args.out_site_json:
        write_strict_json(args.out_site_json, out["site_payload"])
    if args.out_phase4_export:
        write_strict_json(args.out_phase4_export, out["phase4_export"])

    parity_result = None
    if args.verify_parity:
        parity_result = verify_parity(out["site_payload"], args.verify_parity)

    summary = {
        "ok": True,
        "competition_id": out["competition_id"],
        "scoring_provenance": out["scoring_provenance"],
        "champions": out["site_payload"]["champions"],
        "standings_current": out["site_payload"]["standings_current"],
        "standings_projected": out["site_payload"]["standings_projected"],
        "parity": parity_result,
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (PrivacyViolationError, IntegrityError, certification.CertificationError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
