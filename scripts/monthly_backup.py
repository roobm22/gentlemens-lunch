"""Generate and verify monthly public competition backups for Gentlemen's Lunch.

Writes structured, privacy-checked JSON backups to:
  archive/monthly-backups/YYYY/MM/
    - backup.json
    - manifest.json

Also detects newly finalized seasons and preserves permanent final competition
snapshots under archive/final-snapshots/<SEASON>.json without ever
auto-finalizing a season or overwriting canonical historical records.

Usage:
  python3 scripts/monthly_backup.py
  python3 scripts/monthly_backup.py --period 2026-12 --dry-run
  python3 scripts/monthly_backup.py --verify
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
from final_snapshot import ensure_final_snapshots, verify_final_snapshot
from public_archive_lib import (
    BACKUP_HEALTH_PATH,
    FINAL_SNAPSHOTS_DIR,
    MONTHLY_BACKUPS_DIR,
    REFERENCE_TZ,
    SCHEMA_VERSION,
    IntegrityError,
    PrivacyViolationError,
    assert_public_payload_safe,
    format_iso_utc,
    git_head_sha,
    load_backup_health,
    load_public_data_bundle,
    save_backup_health,
    score_season_from_inputs,
    sha256_bytes,
    sha256_canonical_json,
    sha256_file,
    utc_now,
    write_strict_json,
)

PERIOD_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def resolve_period(period_arg: str | None, now: dt.datetime) -> tuple[str, str, str]:
    if period_arg:
        if not PERIOD_RE.match(period_arg):
            raise IntegrityError(f"Invalid --period '{period_arg}'; expected YYYY-MM.")
        yyyy, mm = period_arg.split("-")
        return period_arg, yyyy, mm
    now_et = now.astimezone(REFERENCE_TZ)
    yyyy = f"{now_et.year:04d}"
    mm = f"{now_et.month:02d}"
    return f"{yyyy}-{mm}", yyyy, mm


def build_monthly_backup_payload(
    period: str,
    bundle: dict[str, Any],
    root: Path = glcore.ROOT,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Construct the complete allowlisted monthly public competition backup."""
    now = now or utc_now()
    players = bundle["players"]
    indexed_seasons_out: dict[str, dict[str, Any]] = {}
    memberships: list[dict[str, Any]] = []
    source_timestamps: dict[str, dict[str, Any]] = {}
    completeness_warnings: list[str] = []
    unrevealed_seasons: list[str] = []

    total_questions = 0
    total_revealed_predictions = 0
    total_results = 0
    total_standings_rows = 0

    for sid in bundle["index"]["seasons"]:
        s_bundle = bundle["seasons"][sid]
        season_meta = s_bundle["season"]
        categories = s_bundle["categories"]
        reveal = s_bundle["reveal_eligibility"]
        picks = s_bundle["picks"]
        results = s_bundle["results"]
        prices = s_bundle["prices"]

        season_players = list(season_meta.get("players") or [])
        for pid in season_players:
            p_info = players.get(pid, {"name": pid})
            memberships.append({
                "competition_id": sid,
                "year": season_meta.get("year"),
                "participant_id": pid,
                "display_name": p_info.get("name", pid),
                **({"role": p_info["role"]} if "role" in p_info else {}),
            })

        source_timestamps[sid] = {
            "status": season_meta.get("status"),
            "prices_as_of": (prices or {}).get("as_of"),
            "site_generated_at": s_bundle.get("site_generated_at"),
            "settlement_date": season_meta.get("settlement_date"),
        }

        total_questions += len(categories)
        total_results += len(results)

        if reveal["eligible"]:
            scored = score_season_from_inputs(s_bundle["raw_season"], picks, results, prices)
            for pid_picks in (picks or {}).values():
                for val in pid_picks.values():
                    if val not in (None, ""):
                        total_revealed_predictions += 1
            total_standings_rows += len(scored["standings_current"])

            standings_current_out = {
                "available": True,
                "entries": [
                    {
                        "participant_id": r["player"],
                        "display_name": players.get(r["player"], {}).get("name", r["player"]),
                        "rank": r["rank"],
                        "points": r["points"],
                    }
                    for r in scored["standings_current"]
                ],
                "champions": scored["champions"],
                "tiebreak": scored["tiebreak"],
            }
            standings_projected_out = {
                "available": True,
                "entries": [
                    {
                        "participant_id": r["player"],
                        "display_name": players.get(r["player"], {}).get("name", r["player"]),
                        "expected_rank": r["rank"],
                        "expected_points": r["points"],
                    }
                    for r in scored["standings_projected"]
                ],
                "projected_leaders": scored["projected_leaders"],
                "tiebreak": scored["tiebreak_projected"],
            }
            category_scores_out = {
                c["id"]: {
                    "status": c["status"],
                    "result": c["result"],
                    "points_awarded": c["points_awarded"],
                    "detail": c["detail"],
                }
                for c in scored["categories"]
            }
        else:
            unrevealed_seasons.append(sid)
            completeness_warnings.append(
                f"Season {sid} is '{season_meta.get('status')}' (unrevealed): predictions, "
                f"standings, and expected standings are intentionally withheld."
            )
            standings_current_out = {
                "available": False,
                "unavailable_reason": reveal["reason"],
                "entries": None,
                "champions": None,
                "tiebreak": None,
            }
            standings_projected_out = {
                "available": False,
                "unavailable_reason": reveal["reason"],
                "entries": None,
                "projected_leaders": None,
                "tiebreak": None,
            }
            category_scores_out = None

        indexed_seasons_out[sid] = {
            "competition": season_meta,
            "participants": [
                {
                    "id": pid,
                    "display_name": players.get(pid, {}).get("name", pid),
                    **({"role": players[pid]["role"]} if "role" in players.get(pid, {}) else {}),
                }
                for pid in season_players
            ],
            "questions": categories,
            "reveal_eligibility": reveal,
            "revealed_predictions": picks if reveal["eligible"] else None,
            "results": results,
            "market_prices": prices,
            "standings_current": standings_current_out,
            "standings_projected": standings_projected_out,
            "category_scores": category_scores_out,
        }

    # Add annual memberships for historical archive seasons (GL16-GL22).
    historical_seasons = bundle["historical_seasons"]
    for sid in sorted(historical_seasons.keys()):
        hdata = historical_seasons[sid]
        h_display = hdata.get("historical_display_names") or {}
        for pid in hdata.get("players") or []:
            memberships.append({
                "competition_id": sid,
                "year": hdata.get("year"),
                "participant_id": pid,
                "display_name": h_display.get(pid) or players.get(pid, {}).get("name", pid),
            })

    all_competition_ids = sorted(
        set(indexed_seasons_out.keys())
        | set(historical_seasons.keys())
        | {h["season"] for h in bundle["history"]}
    )

    historical_question_count = sum(
        len(h.get("categories") or []) for h in historical_seasons.values()
    )
    source_refs = bundle["source_references"]

    record_counts = {
        "competitions_total": len(all_competition_ids),
        "indexed_seasons": len(indexed_seasons_out),
        "historical_archive_seasons": len(historical_seasons),
        "public_contestants": len(players),
        "annual_participant_memberships": len(memberships),
        "indexed_questions": total_questions,
        "historical_archive_questions": historical_question_count,
        "revealed_predictions_indexed": total_revealed_predictions,
        "indexed_results": total_results,
        "indexed_standings_rows": total_standings_rows,
        "official_champions": len(bundle["history"]),
        "aliases": len(bundle["aliases"]),
        "historical_source_references": source_refs["verified_document_count"],
        "historical_sources_withheld_for_privacy": source_refs["withheld_for_privacy_count"],
    }

    completeness_status = "complete" if not completeness_warnings else "complete_with_expected_unrevealed"
    data_completeness = {
        "status": completeness_status,
        "all_11_champions_verified": bundle["champions_check"]["verified"],
        "gl21_redaction_verified": "GL21" in historical_seasons,
        "historical_sources_verified": source_refs["verified_document_count"],
        "unrevealed_seasons": unrevealed_seasons,
        "warnings": completeness_warnings,
    }

    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "backup_type": "monthly_public_backup",
        "backup_period": period,
        "exported_at": format_iso_utc(now),
        "source": {
            **bundle["source_meta"],
            "git_head_sha": git_head_sha(root),
            "seasons_index_active": bundle["index"]["active"],
        },
        "competition_ids": all_competition_ids,
        "source_data_timestamps": source_timestamps,
        "record_counts": record_counts,
        "data_completeness": data_completeness,
        "contestants": players,
        "aliases": bundle["aliases"],
        "official_champions": bundle["history"],
        "annual_memberships": memberships,
        "seasons": indexed_seasons_out,
        "historical_archive": {
            "index": bundle["historical_index"],
            "seasons": historical_seasons,
            "reconciliation_GL23_GL26": bundle["reconciliation"],
        },
        "historical_source_references": {
            k: v for k, v in source_refs.items() if k != "checksums_by_path"
        },
    }

    assert_public_payload_safe(payload, f"monthly_backup:{period}")
    return payload


def build_monthly_manifest(
    period: str,
    backup_payload: dict[str, Any],
    backup_file_bytes: int,
    backup_file_sha256: str,
    source_checksums: dict[str, str],
    final_snapshots_summary: list[dict[str, Any]],
) -> dict[str, Any]:
    hashable_content = {k: v for k, v in backup_payload.items() if k != "exported_at"}
    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "backup_type": "monthly_public_backup_manifest",
        "backup_period": period,
        "exported_at": backup_payload["exported_at"],
        "source": backup_payload["source"],
        "competition_ids": backup_payload["competition_ids"],
        "source_data_timestamps": backup_payload["source_data_timestamps"],
        "record_counts": backup_payload["record_counts"],
        "data_completeness": backup_payload["data_completeness"],
        "content_sha256": sha256_canonical_json(hashable_content),
        "files": [
            {
                "path": "backup.json",
                "bytes": backup_file_bytes,
                "sha256": backup_file_sha256,
            }
        ],
        "historical_source_checksums": source_checksums,
        "final_snapshots_checked": final_snapshots_summary,
        "privacy_checks_passed": True,
    }
    assert_public_payload_safe(manifest, f"monthly_manifest:{period}")
    return manifest


def verify_monthly_backup(backup_dir: Path, root: Path | None = None) -> dict[str, Any]:
    """Verify SHA-256 checksums, canonical content hash, privacy compliance, and
    recovery parity of a stored monthly backup directory.
    """
    manifest_path = backup_dir / "manifest.json"
    backup_path = backup_dir / "backup.json"
    if not manifest_path.exists() or not backup_path.exists():
        raise IntegrityError(f"Incomplete monthly backup directory: {backup_dir}")

    manifest = glcore.load_json(manifest_path)
    backup = glcore.load_json(backup_path)
    assert_public_payload_safe(manifest, f"verify_manifest:{backup_dir.name}")
    assert_public_payload_safe(backup, f"verify_backup:{backup_dir.name}")

    # Verify file byte count and SHA-256.
    file_entries = manifest.get("files") or []
    backup_entry = next((f for f in file_entries if f.get("path") == "backup.json"), None)
    if not backup_entry:
        raise IntegrityError(f"Manifest missing backup.json entry in {manifest_path}")
    actual_sha = sha256_file(backup_path)
    actual_bytes = backup_path.stat().st_size
    if actual_sha != backup_entry["sha256"]:
        raise IntegrityError(f"SHA-256 mismatch for {backup_path}")
    if actual_bytes != backup_entry["bytes"]:
        raise IntegrityError(f"Byte size mismatch for {backup_path}")

    # Verify canonical content hash.
    hashable = {k: v for k, v in backup.items() if k != "exported_at"}
    actual_content_sha = sha256_canonical_json(hashable)
    if actual_content_sha != manifest.get("content_sha256"):
        raise IntegrityError(f"Canonical content_sha256 mismatch in {manifest_path}")

    # Verify public record recovery by re-scoring every revealed season from backup.json.
    recovered_seasons = verify_recovery_from_monthly_backup(backup)

    # Verify referenced historical source documents still match if repo root given.
    if root is not None:
        for rel_path, expected_sha in (manifest.get("historical_source_checksums") or {}).items():
            abs_p = root / rel_path
            if not abs_p.exists():
                raise IntegrityError(f"Referenced historical source missing on disk: {rel_path}")
            if sha256_file(abs_p) != expected_sha:
                raise IntegrityError(f"Referenced historical source SHA-256 drifted: {rel_path}")

    return {
        "backup_dir": str(backup_dir),
        "backup_period": manifest["backup_period"],
        "verified": True,
        "backup_file_sha256": actual_sha,
        "content_sha256": actual_content_sha,
        "recovered_seasons": recovered_seasons,
    }


def verify_recovery_from_monthly_backup(backup: dict[str, Any]) -> dict[str, Any]:
    """Prove that public competition records, standings, expected standings, and
    all 11 official champions can be accurately reconstructed from backup.json alone.
    """
    champions = backup.get("official_champions") or []
    champ_seasons = {c["season"] for c in champions}
    for yr in range(16, 27):
        sid = f"GL{yr}"
        if sid not in champ_seasons:
            raise IntegrityError(f"Recovery check failed: missing champion record for {sid}")

    recovered: dict[str, Any] = {}
    for sid, sdata in (backup.get("seasons") or {}).items():
        reveal = sdata.get("reveal_eligibility") or {}
        if not reveal.get("eligible"):
            if sdata.get("revealed_predictions") is not None:
                raise PrivacyViolationError(
                    f"Recovery check failed: unrevealed season {sid} has non-null predictions."
                )
            recovered[sid] = {"status": "unrevealed_withheld"}
            continue

        raw_season = {
            **sdata["competition"],
            "categories": sdata["questions"],
        }
        scored = score_season_from_inputs(
            raw_season,
            sdata.get("revealed_predictions") or {},
            sdata.get("results") or {},
            sdata.get("market_prices"),
        )
        expected_current = [
            {"player": r["participant_id"], "points": r["points"], "rank": r["rank"]}
            for r in sdata["standings_current"]["entries"]
        ]
        if scored["standings_current"] != expected_current:
            raise IntegrityError(f"Recovery check failed: current standings mismatch for {sid}")
        expected_proj = [
            {"player": r["participant_id"], "points": r["expected_points"], "rank": r["expected_rank"]}
            for r in sdata["standings_projected"]["entries"]
        ]
        if scored["standings_projected"] != expected_proj:
            raise IntegrityError(f"Recovery check failed: projected standings mismatch for {sid}")
        recovered[sid] = {
            "status": "recovered_and_verified",
            "champions": scored["champions"],
            "top_points": scored["standings_current"][0]["points"] if scored["standings_current"] else None,
        }
    return recovered


def run_monthly_backup(
    period_arg: str | None = None,
    root: Path = glcore.ROOT,
    out_root: Path = MONTHLY_BACKUPS_DIR,
    final_out_dir: Path = FINAL_SNAPSHOTS_DIR,
    health_path: Path = BACKUP_HEALTH_PATH,
    d1_public_export_path: Path | None = None,
    dry_run: bool = False,
    force: bool = False,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    now = now or utc_now()
    period, yyyy, mm = resolve_period(period_arg, now)
    target_dir = out_root / yyyy / mm
    manifest_path = target_dir / "manifest.json"
    backup_path = target_dir / "backup.json"

    bundle = load_public_data_bundle(
        root=root,
        d1_public_export_path=d1_public_export_path,
        now=now,
        require_canonical=certification.publishes(root, out_root, final_out_dir, health_path),
    )

    # Detect and preserve finalized annual competition snapshots (never overwrites existing).
    final_results = ensure_final_snapshots(
        bundle,
        out_dir=final_out_dir,
        dry_run=dry_run,
        force=False,
        now=now,
    )

    # Idempotency guard: preserve existing monthly backup without silent overwrite.
    if manifest_path.exists() and backup_path.exists() and not force:
        verified = verify_monthly_backup(target_dir, root=root)
        return {
            "ok": True,
            "status": "already_exists_preserved",
            "backup_period": period,
            "backup_dir": str(target_dir),
            "verification": verified,
            "final_snapshots": final_results,
            "changed": any(r["status"] == "created" for r in final_results),
        }

    backup_payload = build_monthly_backup_payload(period, bundle, root=root, now=now)
    backup_json_bytes = (
        json.dumps(backup_payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    ).encode("utf-8")
    backup_sha = sha256_bytes(backup_json_bytes)

    manifest_payload = build_monthly_manifest(
        period=period,
        backup_payload=backup_payload,
        backup_file_bytes=len(backup_json_bytes),
        backup_file_sha256=backup_sha,
        source_checksums=bundle["source_references"]["checksums_by_path"],
        final_snapshots_summary=final_results,
    )

    # Run recovery check in-memory even during dry-run.
    recovery = verify_recovery_from_monthly_backup(backup_payload)

    if not dry_run:
        write_strict_json(backup_path, backup_payload)
        write_strict_json(manifest_path, manifest_payload)
        verified = verify_monthly_backup(target_dir, root=root)

        # Update health status file.
        health = load_backup_health(health_path)
        all_manifests = list(out_root.glob("*/*/manifest.json")) if out_root.exists() else []
        final_files = sorted(p.stem for p in final_out_dir.glob("*.json")) if final_out_dir.exists() else []
        health["monthly_backup"] = {
            "last_success_at": backup_payload["exported_at"],
            "last_period": period,
            "last_path": str(target_dir.relative_to(root)) if target_dir.is_relative_to(root) else str(target_dir),
            "last_backup_sha256": backup_sha,
            "last_manifest_sha256": sha256_file(manifest_path),
            "total_monthly_backups": len(all_manifests),
            "data_completeness_status": backup_payload["data_completeness"]["status"],
        }
        health["final_snapshots"] = {
            "preserved_seasons": final_files,
            "last_verified_at": backup_payload["exported_at"],
        }
        health["historical_champions_count"] = len(bundle["history"])
        health["last_updated_at"] = backup_payload["exported_at"]
        save_backup_health(health, health_path)
    else:
        verified = {
            "backup_dir": str(target_dir),
            "backup_period": period,
            "verified": True,
            "backup_file_sha256": backup_sha,
            "content_sha256": manifest_payload["content_sha256"],
            "recovered_seasons": recovery,
        }

    return {
        "ok": True,
        "status": "dry_run_validated" if dry_run else "created",
        "backup_period": period,
        "backup_dir": str(target_dir),
        "record_counts": backup_payload["record_counts"],
        "data_completeness": backup_payload["data_completeness"],
        "verification": verified,
        "final_snapshots": final_results,
        "changed": not dry_run,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Monthly public competition data backup.")
    ap.add_argument("--period", help="Target backup period YYYY-MM (default: current America/New_York month)")
    ap.add_argument("--root", type=Path, default=glcore.ROOT, help="Repository root")
    ap.add_argument("--out-root", type=Path, default=MONTHLY_BACKUPS_DIR, help="Monthly backup root directory")
    ap.add_argument("--final-out-dir", type=Path, default=FINAL_SNAPSHOTS_DIR, help="Final snapshots directory")
    ap.add_argument("--health-path", type=Path, default=BACKUP_HEALTH_PATH, help="Backup health status JSON path")
    ap.add_argument("--d1-public-export", type=Path, default=None, help="Optional allowlisted D1 public export JSON")
    ap.add_argument("--dry-run", action="store_true", help="Build and validate without writing files")
    ap.add_argument("--force", action="store_true", help="Overwrite an existing monthly backup for --period")
    ap.add_argument("--verify", action="store_true", help="Verify all existing monthly backups and final snapshots")
    args = ap.parse_args(argv)

    if args.verify:
        verified_monthly = []
        if args.out_root.exists():
            for manifest_p in sorted(args.out_root.glob("*/*/manifest.json")):
                verified_monthly.append(verify_monthly_backup(manifest_p.parent, root=args.root))
        verified_final = []
        if args.final_out_dir.exists():
            for fp in sorted(args.final_out_dir.glob("*.json")):
                verified_final.append(verify_final_snapshot(fp))
        print(json.dumps({
            "ok": True,
            "monthly_backups_verified": len(verified_monthly),
            "final_snapshots_verified": len(verified_final),
            "monthly": verified_monthly,
            "final": verified_final,
        }, indent=2))
        return 0

    result = run_monthly_backup(
        period_arg=args.period,
        root=args.root,
        out_root=args.out_root,
        final_out_dir=args.final_out_dir,
        health_path=args.health_path,
        d1_public_export_path=args.d1_public_export,
        dry_run=args.dry_run,
        force=args.force,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (PrivacyViolationError, IntegrityError, certification.CertificationError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
