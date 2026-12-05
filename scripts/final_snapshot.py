"""Preserve and verify permanent public snapshots of finalized Gentlemen's Lunch seasons.

Writes immutable-by-default snapshots to:
  archive/final-snapshots/<SEASON>.json

Design guarantees:
- Never auto-finalizes a competition or modifies official results.
- Requires season.status == "final", reveal eligibility, and all questions either
  "final" or "cancelled".
- Reuses glcore scoring & tie-breaking rules and cross-checks official champions
  and winning totals against history.json.
- Preserves independently verified reconciliation notes separately from official
  standings.
- Enforces explicit field allowlists, deep privacy scanning, and SHA-256 integrity.

Usage:
  python3 scripts/final_snapshot.py --all-finalized
  python3 scripts/final_snapshot.py --season GL26
  python3 scripts/final_snapshot.py --verify
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

import certification
import glcore
from public_archive_lib import (
    FINAL_SNAPSHOTS_DIR,
    SCHEMA_VERSION,
    IntegrityError,
    PrivacyViolationError,
    assert_public_payload_safe,
    format_iso_utc,
    load_public_data_bundle,
    score_season_from_inputs,
    sha256_canonical_json,
    utc_now,
    write_strict_json,
)


def is_season_ready_for_final_snapshot(season_bundle: dict[str, Any]) -> tuple[bool, str]:
    """Return (ready, reason) without ever mutating or auto-finalizing a season."""
    season = season_bundle["season"]
    if str(season.get("status") or "").strip().lower() != "final":
        return False, f"Season '{season.get('id')}' status is '{season.get('status')}', not 'final'."

    reveal = season_bundle["reveal_eligibility"]
    if not reveal["eligible"]:
        return False, f"Season '{season.get('id')}' predictions are not eligible for public reveal."

    results = season_bundle["results"]
    unresolved = []
    for cat in season_bundle["categories"]:
        res = results.get(cat["id"]) or {}
        st = str(res.get("status") or "").strip().lower()
        if cat.get("cancelled") or st == "cancelled":
            continue
        if st != "final":
            unresolved.append(cat["id"])
    if unresolved:
        return (
            False,
            f"Season '{season.get('id')}' has non-final categories: {', '.join(unresolved)}",
        )
    return True, "All categories finalized and predictions revealed."


def build_final_snapshot_payload(
    season_id: str,
    bundle: dict[str, Any],
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Build a verified, allowlisted final competition snapshot payload."""
    now = now or utc_now()
    if season_id not in bundle["seasons"]:
        raise IntegrityError(f"Season '{season_id}' not found in indexed seasons.")

    s_bundle = bundle["seasons"][season_id]
    ready, reason = is_season_ready_for_final_snapshot(s_bundle)
    if not ready:
        raise IntegrityError(f"Cannot build final snapshot for '{season_id}': {reason}")

    raw_season = s_bundle["raw_season"]
    picks = s_bundle["picks"] or {}
    results = s_bundle["results"] or {}
    prices = s_bundle["prices"]
    players_map = bundle["players"]

    scored = score_season_from_inputs(raw_season, picks, results, prices)

    # Cross-check against history.json when present (never alter official champions).
    history_by_season = {h["season"]: h for h in bundle["history"]}
    history_entry = history_by_season.get(season_id)
    if history_entry is not None:
        if scored["champions"] != history_entry["champions"]:
            raise IntegrityError(
                f"Final snapshot champion mismatch for {season_id}: "
                f"scorer={scored['champions']} vs history.json={history_entry['champions']}"
            )
        if history_entry.get("points") is not None:
            top_pts = scored["standings_current"][0]["points"]
            if top_pts != history_entry["points"]:
                raise IntegrityError(
                    f"Final snapshot winning points mismatch for {season_id}: "
                    f"scorer={top_pts} vs history.json={history_entry['points']}"
                )

    final_standings = []
    for row in scored["standings_current"]:
        pid = row["player"]
        per_q = {
            c["id"]: c["points_awarded"][pid]
            for c in scored["categories"]
            if c["status"] == "final"
        }
        final_standings.append({
            "participant_id": pid,
            "display_name": players_map.get(pid, {}).get("name", pid),
            "rank": row["rank"],
            "points": row["points"],
            "points_by_question": per_q,
        })

    questions_out = []
    for c in scored["categories"]:
        question_out = {
            "id": c["id"],
            "name": c.get("name"),
            "question": c.get("question"),
            "group": c.get("group"),
            "type": c.get("type"),
            "points_rule": c.get("points"),
            "unit": c.get("unit"),
            "date": c.get("date"),
            "status": c["status"],
            "official_outcome": c["result"],
            "result_meta": c["result_meta"],
            "revealed_predictions": c["picks"],
            "points_awarded": c["points_awarded"],
            "scoring_detail": c["detail"],
        }
        # Question-scoped aliases decide which spellings scored, so recovery needs them. Added only
        # when present, so snapshots of seasons without aliases keep their content hash.
        if c.get("aliases"):
            question_out["aliases"] = c["aliases"]
        questions_out.append(question_out)

    reconciliation_seasons = (bundle.get("reconciliation") or {}).get("seasons") or {}
    reconciliation_note = reconciliation_seasons.get(season_id)

    finalized_at = s_bundle["season"].get("finalized_at")
    finalized_at_note = None
    if finalized_at is None:
        if history_entry and history_entry.get("note"):
            finalized_at_note = (
                f"Exact finalization timestamp not recorded in season.json; "
                f"settlement_date={s_bundle['season'].get('settlement_date')}; "
                f"history note: {history_entry['note']}"
            )
        else:
            finalized_at_note = (
                f"Exact finalization timestamp not recorded; "
                f"settlement_date={s_bundle['season'].get('settlement_date')}"
            )

    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "snapshot_type": "final_competition_snapshot",
        "captured_at": format_iso_utc(now),
        "competition": {
            **s_bundle["season"],
            "finalized_at": finalized_at,
            "finalized_at_note": finalized_at_note,
            "defending_champion_resolved": glcore.defending_champion(raw_season),
            "question_count": len(questions_out),
            "completed_question_count": sum(1 for q in questions_out if q["status"] == "final"),
            "cancelled_question_count": sum(1 for q in questions_out if q["status"] == "cancelled"),
        },
        "participants": [
            {
                "id": pid,
                "display_name": players_map.get(pid, {}).get("name", pid),
                **({"role": players_map[pid]["role"]} if "role" in players_map.get(pid, {}) else {}),
            }
            for pid in raw_season["players"]
        ],
        "official_champions": scored["champions"],
        "official_winning_points": scored["standings_current"][0]["points"] if scored["standings_current"] else None,
        "history_record": history_entry,
        "tiebreak": scored["tiebreak"],
        "final_standings": final_standings,
        "revealed_predictions": picks,
        "official_outcomes": results,
        "questions": questions_out,
        "historical_reconciliation": reconciliation_note,
    }

    assert_public_payload_safe(payload, f"final_snapshot:{season_id}")

    # Hash canonical payload excluding volatile captured_at so semantic content is verifiable.
    hashable = {k: v for k, v in payload.items() if k != "captured_at"}
    payload["integrity"] = {
        "content_sha256": sha256_canonical_json(hashable),
        "privacy_checks_passed": True,
    }
    return payload


def verify_final_snapshot(path: Path) -> dict[str, Any]:
    """Verify integrity hash, privacy compliance, and scoring parity of a stored final snapshot."""
    if not path.exists():
        raise IntegrityError(f"Final snapshot not found: {path}")
    data = glcore.load_json(path)
    if not isinstance(data, dict) or data.get("snapshot_type") != "final_competition_snapshot":
        raise IntegrityError(f"Invalid final snapshot format: {path}")

    integrity = data.get("integrity") or {}
    expected_sha = integrity.get("content_sha256")
    if not expected_sha:
        raise IntegrityError(f"Missing integrity.content_sha256 in {path}")

    hashable = {k: v for k, v in data.items() if k not in ("integrity", "captured_at")}
    actual_sha = sha256_canonical_json(hashable)
    if actual_sha != expected_sha:
        raise IntegrityError(
            f"Integrity mismatch in {path}: expected {expected_sha}, got {actual_sha}"
        )

    assert_public_payload_safe(data, f"verify_final_snapshot:{path.name}")

    # Verify public-record recovery by re-scoring directly from the snapshot JSON.
    recovered = recover_season_from_final_snapshot(data)
    if recovered["standings_current"] != [
        {"player": r["participant_id"], "points": r["points"], "rank": r["rank"]}
        for r in data["final_standings"]
    ]:
        raise IntegrityError(f"Recovered standings mismatch for {path.name}")
    if recovered["champions"] != data["official_champions"]:
        raise IntegrityError(f"Recovered champions mismatch for {path.name}")

    return {
        "path": str(path),
        "season_id": data["competition"]["id"],
        "verified": True,
        "content_sha256": actual_sha,
        "official_champions": data["official_champions"],
        "official_winning_points": data["official_winning_points"],
    }


def recover_season_from_final_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Reconstruct season inputs from a final snapshot and re-score with glcore."""
    comp = snapshot["competition"]
    categories = []
    for q in snapshot["questions"]:
        cat = {
            "id": q["id"],
            "name": q.get("name"),
            "question": q.get("question"),
            "group": q.get("group"),
            "type": q["type"],
            "points": q["points_rule"],
        }
        if q.get("unit") is not None:
            cat["unit"] = q["unit"]
        if q.get("date") is not None:
            cat["date"] = q["date"]
        if q.get("aliases"):
            cat["aliases"] = q["aliases"]
        if q["status"] == "cancelled":
            cat["cancelled"] = True
        categories.append(cat)

    reconstructed_season = {
        "id": comp["id"],
        "year": comp["year"],
        "title": comp.get("title", comp["id"]),
        "status": comp["status"],
        "players": list(comp["players"]),
        "categories": categories,
    }
    if comp.get("tiebreak") is not None:
        reconstructed_season["tiebreak"] = comp["tiebreak"]
    if comp.get("defending_champion") is not None:
        reconstructed_season["defending_champion"] = comp["defending_champion"]

    return score_season_from_inputs(
        reconstructed_season,
        snapshot.get("revealed_predictions") or {},
        snapshot.get("official_outcomes") or {},
        None,
    )


def ensure_final_snapshots(
    bundle: dict[str, Any],
    out_dir: Path = FINAL_SNAPSHOTS_DIR,
    season_ids: list[str] | None = None,
    dry_run: bool = False,
    force: bool = False,
    now: dt.datetime | None = None,
) -> list[dict[str, Any]]:
    """Detect finalized seasons and ensure each has a verified permanent snapshot.

    Never overwrites existing final snapshots unless force=True.
    Never auto-finalizes non-final seasons.
    """
    now = now or utc_now()
    targets = season_ids if season_ids is not None else list(bundle["seasons"].keys())
    results: list[dict[str, Any]] = []

    for sid in targets:
        if sid not in bundle["seasons"]:
            raise IntegrityError(f"Unknown season '{sid}'")
        s_bundle = bundle["seasons"][sid]
        ready, reason = is_season_ready_for_final_snapshot(s_bundle)
        if not ready:
            if season_ids is not None:
                raise IntegrityError(reason)
            continue

        out_path = out_dir / f"{sid}.json"
        if out_path.exists() and not force:
            verified = verify_final_snapshot(out_path)
            results.append({
                "season_id": sid,
                "status": "already_exists_preserved",
                "path": str(out_path),
                "content_sha256": verified["content_sha256"],
            })
            continue

        payload = build_final_snapshot_payload(sid, bundle, now=now)
        if not dry_run:
            write_strict_json(out_path, payload)
            verify_final_snapshot(out_path)
        results.append({
            "season_id": sid,
            "status": "dry_run_validated" if dry_run else "created",
            "path": str(out_path),
            "content_sha256": payload["integrity"]["content_sha256"],
            "official_champions": payload["official_champions"],
            "official_winning_points": payload["official_winning_points"],
        })

    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Preserve and verify permanent final competition snapshots.")
    ap.add_argument("--season", help="Specific finalized season ID (e.g., GL26)")
    ap.add_argument("--all-finalized", action="store_true", help="Detect and snapshot all finalized seasons")
    ap.add_argument("--out-dir", type=Path, default=FINAL_SNAPSHOTS_DIR, help="Output directory")
    ap.add_argument("--root", type=Path, default=glcore.ROOT, help="Repository root")
    ap.add_argument("--d1-public-export", type=Path, default=None, help="Optional allowlisted D1 public export JSON")
    ap.add_argument("--dry-run", action="store_true", help="Validate without writing files")
    ap.add_argument("--force", action="store_true", help="Overwrite an existing final snapshot")
    ap.add_argument("--verify", action="store_true", help="Verify all existing final snapshots in --out-dir")
    args = ap.parse_args(argv)

    if args.verify:
        if not args.out_dir.exists():
            print(json.dumps({"verified": True, "count": 0, "snapshots": []}, indent=2))
            return 0
        verified = [verify_final_snapshot(p) for p in sorted(args.out_dir.glob("*.json"))]
        print(json.dumps({"verified": True, "count": len(verified), "snapshots": verified}, indent=2))
        return 0

    bundle = load_public_data_bundle(root=args.root, d1_public_export_path=args.d1_public_export,
                                     require_canonical=certification.publishes(args.root, args.out_dir))
    season_ids = [args.season] if args.season else None
    if season_ids is None and not args.all_finalized:
        season_ids = None  # default to all finalized seasons

    res = ensure_final_snapshots(
        bundle,
        out_dir=args.out_dir,
        season_ids=season_ids,
        dry_run=args.dry_run,
        force=args.force,
    )
    print(json.dumps({"ok": True, "final_snapshots": res}, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (PrivacyViolationError, IntegrityError, certification.CertificationError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
