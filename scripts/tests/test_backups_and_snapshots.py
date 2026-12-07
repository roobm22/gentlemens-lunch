"""Self-contained verification suite for Phase 4 public backups, weekly standings
snapshots, final competition snapshots, privacy boundaries, and workflow config.

Runs completely offline with zero external dependencies (Python 3.12+ stdlib only)
and zero private files.

Run:
  python3 -m unittest discover -s scripts/tests -p "test_backups_*.py" -v
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import final_snapshot
import glcore
import monthly_backup
import public_archive_lib as pal
import weekly_snapshot
from _fixtures import certify, reset_season_to_prereveal


def _copy_minimal_repo(tmp_dir: Path) -> Path:
    """Create an isolated temporary repository copy for synthetic mutation tests."""
    root = tmp_dir / "repo"
    root.mkdir(parents=True, exist_ok=True)
    for fname in ("players.json", "aliases.json", "history.json", "certifiers.json"):
        shutil.copy2(REPO_ROOT / fname, root / fname)
    shutil.copytree(REPO_ROOT / "seasons", root / "seasons")
    shutil.copytree(REPO_ROOT / "site" / "data", root / "site" / "data")
    shutil.copytree(REPO_ROOT / "archive" / "historical-data", root / "archive" / "historical-data")
    shutil.copytree(REPO_ROOT / "archive" / "historical-sources", root / "archive" / "historical-sources")
    reset_season_to_prereveal(root)
    return root


_FIXTURE_DIR: tempfile.TemporaryDirectory | None = None
FIXTURE_ROOT: Path = REPO_ROOT


def setUpModule() -> None:  # noqa: N802
    """Pre-reveal assertions run against an isolated copy, not the live checkout."""
    global _FIXTURE_DIR, FIXTURE_ROOT
    _FIXTURE_DIR = tempfile.TemporaryDirectory()
    FIXTURE_ROOT = _copy_minimal_repo(Path(_FIXTURE_DIR.name))


def tearDownModule() -> None:  # noqa: N802
    if _FIXTURE_DIR is not None:
        _FIXTURE_DIR.cleanup()


class TestMonthlyPublicBackup(unittest.TestCase):
    def test_monthly_backup_creation_verification_recovery_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            out_root = tdp / "monthly-backups"
            final_dir = tdp / "final-snapshots"
            health_path = tdp / "backup-health.json"

            res1 = monthly_backup.run_monthly_backup(
                period_arg="2026-12",
                root=FIXTURE_ROOT,
                out_root=out_root,
                final_out_dir=final_dir,
                health_path=health_path,
                now=dt.datetime(2026, 12, 1, 8, 0, tzinfo=dt.timezone.utc),
            )
            self.assertTrue(res1["ok"])
            self.assertEqual(res1["status"], "created")
            self.assertTrue(res1["changed"])

            backup_dir = out_root / "2026" / "12"
            backup_path = backup_dir / "backup.json"
            manifest_path = backup_dir / "manifest.json"
            self.assertTrue(backup_path.exists())
            self.assertTrue(manifest_path.exists())

            # No binary source files duplicated into monthly backup directory
            backup_files = sorted(p.name for p in backup_dir.iterdir())
            self.assertEqual(backup_files, ["backup.json", "manifest.json"])

            backup = json.loads(backup_path.read_text(encoding="utf-8"))
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

            # Verify all 11 historical champions and 19 source references
            self.assertEqual(len(backup["official_champions"]), 11)
            self.assertEqual(backup["record_counts"]["official_champions"], 11)
            self.assertEqual(backup["record_counts"]["historical_source_references"], 19)
            self.assertEqual(backup["record_counts"]["historical_sources_withheld_for_privacy"], 3)
            self.assertTrue(backup["data_completeness"]["all_11_champions_verified"])
            self.assertTrue(backup["data_completeness"]["gl21_redaction_verified"])

            # Verify GL27 is unrevealed and withheld (not zero-filled)
            gl27 = backup["seasons"]["GL27"]
            self.assertFalse(gl27["reveal_eligibility"]["eligible"])
            self.assertIsNone(gl27["revealed_predictions"])
            self.assertFalse(gl27["standings_current"]["available"])
            self.assertFalse(gl27["standings_projected"]["available"])

            # Verify GL26 defending-champion tiebreak and standings preserved exactly
            gl26 = backup["seasons"]["GL26"]
            self.assertEqual(gl26["standings_current"]["champions"], ["bob"])
            self.assertEqual(gl26["standings_current"]["tiebreak"]["rule"], "defending_champion")
            self.assertEqual(gl26["standings_current"]["entries"][0]["points"], 45)
            self.assertEqual(gl26["standings_current"]["entries"][1]["participant_id"], "pablo")
            self.assertEqual(gl26["standings_current"]["entries"][1]["rank"], 2)

            # Verify historical scoring-rule metadata preserved for GL17-GL22
            for sid in ("GL17", "GL18", "GL19", "GL20", "GL21", "GL22"):
                self.assertIn("scoring_rules_historical", backup["historical_archive"]["seasons"][sid])

            # Verify recovery & SHA-256 verification pass
            verified = monthly_backup.verify_monthly_backup(backup_dir, root=FIXTURE_ROOT)
            self.assertTrue(verified["verified"])
            self.assertEqual(verified["recovered_seasons"]["GL26"]["champions"], ["bob"])
            self.assertEqual(verified["recovered_seasons"]["GL26"]["top_points"], 45)

            # Verify health file updated
            health = json.loads(health_path.read_text(encoding="utf-8"))
            self.assertEqual(health["monthly_backup"]["last_period"], "2026-12")
            self.assertEqual(health["historical_champions_count"], 11)

            # Idempotent repeated run must preserve existing backup without overwriting
            original_mtime = manifest_path.read_text(encoding="utf-8")
            res2 = monthly_backup.run_monthly_backup(
                period_arg="2026-12",
                root=FIXTURE_ROOT,
                out_root=out_root,
                final_out_dir=final_dir,
                health_path=health_path,
                now=dt.datetime(2026, 12, 2, 8, 0, tzinfo=dt.timezone.utc),
            )
            self.assertEqual(res2["status"], "already_exists_preserved")
            self.assertFalse(res2["changed"])
            self.assertEqual(manifest_path.read_text(encoding="utf-8"), original_mtime)

            # Tampering with backup.json must fail SHA-256 integrity check
            tampered = copy.deepcopy(backup)
            tampered["official_champions"][0]["points"] = 999
            backup_path.write_text(json.dumps(tampered, indent=2), encoding="utf-8")
            with self.assertRaises(pal.IntegrityError):
                monthly_backup.verify_monthly_backup(backup_dir, root=FIXTURE_ROOT)

            self.assertTrue(manifest["privacy_checks_passed"])

    def test_empty_production_d1_preserves_all_historical_records(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            empty_d1 = tdp / "empty-d1.json"
            empty_d1.write_text(
                json.dumps({"exported_at": "2026-12-01T00:00:00Z", "competitions": []}),
                encoding="utf-8",
            )
            res = monthly_backup.run_monthly_backup(
                period_arg="2026-12",
                root=FIXTURE_ROOT,
                out_root=tdp / "monthly",
                final_out_dir=tdp / "final",
                health_path=tdp / "health.json",
                d1_public_export_path=empty_d1,
                dry_run=True,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["record_counts"]["official_champions"], 11)
            self.assertEqual(res["record_counts"]["historical_archive_seasons"], 7)
            self.assertEqual(res["record_counts"]["indexed_seasons"], 5)


class TestWeeklyStandingsSnapshots(unittest.TestCase):
    def test_dst_and_america_new_york_period_resolution(self) -> None:
        # Sunday evening EST (winter): 2026-12-06 20:05 EST = 2026-12-07 01:05 UTC -> Sunday 2026-12-06
        est_sun = dt.datetime(2026, 12, 7, 1, 5, tzinfo=dt.timezone.utc)
        self.assertEqual(weekly_snapshot.resolve_period_date(None, est_sun), dt.date(2026, 12, 6))

        # Sunday evening EDT (summer): 2027-07-11 20:05 EDT = 2027-07-12 00:05 UTC -> Sunday 2027-07-11
        edt_sun = dt.datetime(2027, 7, 12, 0, 5, tzinfo=dt.timezone.utc)
        self.assertEqual(weekly_snapshot.resolve_period_date(None, edt_sun), dt.date(2027, 7, 11))

        # DST Spring-Forward Sunday (2027-03-14 20:00 EDT = 2027-03-15 00:00 UTC) -> Sunday 2027-03-14
        spring_dst = dt.datetime(2027, 3, 15, 0, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(weekly_snapshot.resolve_period_date(None, spring_dst), dt.date(2027, 3, 14))

        # DST Fall-Back Sunday (2027-11-07 20:00 EST = 2027-11-08 01:00 UTC) -> Sunday 2027-11-07
        fall_dst = dt.datetime(2027, 11, 8, 1, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(weekly_snapshot.resolve_period_date(None, fall_dst), dt.date(2027, 11, 7))

        # Monday manual retry maps to the same Sunday period (prevents duplicate period snapshots)
        mon_retry = dt.datetime(2027, 3, 15, 16, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(weekly_snapshot.resolve_period_date(None, mon_retry), dt.date(2027, 3, 14))

    def test_unrevealed_gl27_snapshot_withholds_scores_without_fabricating_zeros(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            res = weekly_snapshot.run_weekly_snapshot(
                season_arg="GL27",
                period_date_arg="2026-12-06",
                root=FIXTURE_ROOT,
                out_root=tdp / "weekly",
                health_path=tdp / "health.json",
                now=dt.datetime(2026, 12, 2, 1, 0, tzinfo=dt.timezone.utc),
            )
            self.assertEqual(res["status"], "created")
            snap = json.loads((tdp / "weekly" / "GL27" / "2026-12-06.json").read_text(encoding="utf-8"))
            self.assertFalse(snap["competition"]["picks_revealed"])
            self.assertFalse(snap["current_standings"]["available"])
            self.assertFalse(snap["expected_standings"]["available"])
            for entry in snap["current_standings"]["entries"]:
                self.assertIsNone(entry["rank"])
                self.assertIsNone(entry["points"])
                self.assertIsNone(entry["points_by_question"])
            for entry in snap["expected_standings"]["entries"]:
                self.assertIsNone(entry["expected_rank"])
                self.assertIsNone(entry["expected_points"])
            for q in snap["questions"]:
                self.assertEqual(q["points_basis"], "withheld_unrevealed")
                self.assertIsNone(q["actual_participant_points"])
                self.assertIsNone(q["projected_participant_points"])
            # Market context is still captured publicly for market questions
            sp500 = next(q for q in snap["questions"] if q["id"] == "sp500")
            self.assertIsNotNone(sp500["market_context"]["latest_value"])

    def test_multi_week_revealed_progression_parity_deltas_and_edge_cases(self) -> None:
        """Verify two consecutive weekly snapshots on a synthetic revealed season:
        - Exact parity with glcore.score_season (current & expected standings)
        - Actual vs projected separation
        - Rank & points changes week over week
        - Postponed & cancelled questions do not accrue points
        - Stale data & missing symbol warnings preserved
        - Duplicate snapshot protection & corrupt prior snapshot handling
        """
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            repo = _copy_minimal_repo(tdp)
            weekly_root = tdp / "weekly"
            health_path = tdp / "health.json"

            # Convert synthetic GL27 copy to revealed 'live' status with synthetic picks
            gl27_dir = repo / "seasons" / "GL27"
            season = json.loads((gl27_dir / "season.json").read_text(encoding="utf-8"))
            season["status"] = "live"
            # Synthetic, already-elapsed reveal record (publication.py requires one).
            season["picks_close"] = "2026-11-01T04:00:00Z"
            season["reveals_at"] = "2026-11-01T16:00:00Z"
            season["reveal_authorization"] = {
                "approved_by": "Synthetic Commissioner",
                "approved_at": "2026-11-01T15:00:00Z",
                "scope": "season",
            }
            (gl27_dir / "season.json").write_text(json.dumps(season, indent=2), encoding="utf-8")

            synthetic_picks = {
                "robert": {"cfp": "Oregon", "super_bowl": "Buffalo Bills", "sb_coin_flip": "Heads", "sp500": 7400, "gold": 3700, "ryder_cup": "USA", "wimbledon": "Carlos Alcaraz"},
                "carlos": {"cfp": "Texas", "super_bowl": "Detroit Lions", "sb_coin_flip": "Tails", "sp500": 7200, "gold": 3650, "ryder_cup": "Europe", "wimbledon": "Jannik Sinner"},
                "jack":   {"cfp": "Oregon", "super_bowl": "Detroit Lions", "sb_coin_flip": "Heads", "sp500": 7600, "gold": 3800, "ryder_cup": "USA", "wimbledon": "Jannik Sinner"},
                "bob":    {"cfp": "Ohio State", "super_bowl": "Buffalo Bills", "sb_coin_flip": "Tails", "sp500": 7300, "gold": 3600, "ryder_cup": "Europe", "wimbledon": "Carlos Alcaraz"},
                "pablo":  {"cfp": "Texas", "super_bowl": "Kansas City Chiefs", "sb_coin_flip": "Heads", "sp500": 7500, "gold": 3500, "ryder_cup": "USA", "wimbledon": "Novak Djokovic"},
                "max":    {"cfp": "Georgia", "super_bowl": "Baltimore Ravens", "sb_coin_flip": "Tails", "sp500": 7100, "gold": 3400, "ryder_cup": "Europe", "wimbledon": "Carlos Alcaraz"},
                "tony":   {"cfp": "Alabama", "super_bowl": "Philadelphia Eagles", "sb_coin_flip": "Heads", "sp500": 7000, "gold": 3300, "ryder_cup": "USA", "wimbledon": "Jannik Sinner"},
                "jose":   {"cfp": "Notre Dame", "super_bowl": "San Francisco 49ers", "sb_coin_flip": "Tails", "sp500": 6900, "gold": 3200, "ryder_cup": "Europe", "wimbledon": "Novak Djokovic"},
            }
            (gl27_dir / "picks.json").write_text(json.dumps(synthetic_picks, indent=2), encoding="utf-8")

            # Week 1 results: CFP final, wimbledon cancelled, ryder_cup postponed; fresh prices
            week1_results = {
                "cfp": {"status": "final", "winner": "Oregon", "runner_up": "Texas", "date": "2027-01-25", "source": "synthetic"},
                "wimbledon": {"status": "cancelled", "note": "Synthetic cancellation test"},
                "ryder_cup": {"status": "postponed", "note": "Synthetic postponement test"},
                "oil": {"status": "cancelled", "note": "Cancelled market category must score 0"},
            }
            week1_results = certify(week1_results)
            (gl27_dir / "results.json").write_text(json.dumps(week1_results, indent=2), encoding="utf-8")

            week1_prices = {
                "as_of": "2027-01-31T21:35:00Z",
                "source": "Yahoo Finance (synthetic)",
                "latest": {"^GSPC": 7390.0, "GC=F": 3660.0, "CL=F": 80.0, "BTC-USD": 65000.0, "AAPL": 350.0, "SPCX": 140.0, "ANT": 110.0, "NVDA": 160.0},
                "market_caps": {"AAPL": 5e12, "NVDA": 4e12, "MSFT": 3.8e12, "GOOG": 3.5e12, "AMZN": 2.8e12, "TSLA": 1.6e12, "META": 1.5e12},
            }
            (gl27_dir / "prices.json").write_text(json.dumps(week1_prices, indent=2), encoding="utf-8")

            w1_now = dt.datetime(2027, 2, 1, 1, 0, tzinfo=dt.timezone.utc)  # Sun 2027-01-31 20:00 EST
            r1 = weekly_snapshot.run_weekly_snapshot(
                season_arg="GL27",
                period_date_arg="2027-01-31",
                root=repo,
                out_root=weekly_root,
                health_path=health_path,
                now=w1_now,
            )
            self.assertEqual(r1["status"], "created")
            snap1 = json.loads((weekly_root / "GL27" / "2027-01-31.json").read_text(encoding="utf-8"))

            # Check question counts (completed=1, cancelled=2, postponed=1)
            qcounts = snap1["competition"]["question_counts"]
            self.assertEqual(qcounts["completed"], 1)
            self.assertEqual(qcounts["cancelled"], 2)
            self.assertEqual(qcounts["postponed"], 1)

            # Cancelled market question 'oil' must NOT accrue projected points
            oil_q = next(q for q in snap1["questions"] if q["id"] == "oil")
            self.assertEqual(oil_q["settlement_status"], "cancelled")
            self.assertEqual(oil_q["points_basis"], "cancelled")
            self.assertIsNone(oil_q["actual_participant_points"])
            self.assertIsNone(oil_q["projected_participant_points"])

            # Verify actual vs projected separation on live market question 'sp500'
            sp500_q = next(q for q in snap1["questions"] if q["id"] == "sp500")
            self.assertEqual(sp500_q["settlement_status"], "live")
            self.assertEqual(sp500_q["points_basis"], "interim_projected")
            self.assertIsNone(sp500_q["actual_outcome"])
            self.assertEqual(sp500_q["projected_outcome"]["value"], 7390.0)
            self.assertIsNone(sp500_q["actual_participant_points"])
            self.assertEqual(sp500_q["projected_participant_points"]["robert"], 5)  # 7400 closest to 7390

            # Verify parity against glcore directly (excluding cancelled oil)
            non_cancelled_season = copy.deepcopy(season)
            non_cancelled_season["categories"] = [c for c in season["categories"] if c["id"] != "oil"]
            expected_scored = pal.score_season_from_inputs(non_cancelled_season, synthetic_picks, week1_results, week1_prices)
            self.assertEqual(
                [(e["participant_id"], e["rank"], e["points"]) for e in snap1["current_standings"]["entries"]],
                [(r["player"], r["rank"], r["points"]) for r in expected_scored["standings_current"]],
            )
            self.assertEqual(
                [(e["participant_id"], e["expected_rank"], e["expected_points"]) for e in snap1["expected_standings"]["entries"]],
                [(r["player"], r["rank"], r["points"]) for r in expected_scored["standings_projected"]],
            )
            # First snapshot has null deltas
            self.assertFalse(snap1["previous_snapshot"]["comparable_current"])
            for e in snap1["current_standings"]["entries"]:
                self.assertIsNone(e["rank_change"])
                self.assertIsNone(e["points_change"])

            # Duplicate run for same Sunday must NOT overwrite
            r1_dup = weekly_snapshot.run_weekly_snapshot(
                season_arg="GL27",
                period_date_arg="2027-01-31",
                root=repo,
                out_root=weekly_root,
                health_path=health_path,
                now=w1_now + dt.timedelta(hours=2),
            )
            self.assertEqual(r1_dup["status"], "already_exists_preserved")
            self.assertFalse(r1_dup["changed"])

            # Week 2: Super Bowl & coin flip settle, market shifts, prices stale + missing NVDA!
            week2_results = {
                **week1_results,
                "super_bowl": {"status": "final", "winner": "Buffalo Bills", "runner_up": "Detroit Lions", "date": "2027-02-14", "score": "27-24", "source": "synthetic"},
                "sb_coin_flip": {"status": "final", "answer": "Tails", "date": "2027-02-14", "source": "synthetic"},
            }
            week2_results = certify(week2_results)
            (gl27_dir / "results.json").write_text(json.dumps(week2_results, indent=2), encoding="utf-8")
            week2_prices = {
                "as_of": "2027-02-09T21:35:00Z",  # > 84h stale relative to Feb 14 evening!
                "source": "Yahoo Finance (synthetic)",
                "latest": {"^GSPC": 7210.0, "GC=F": 3605.0, "CL=F": 80.0, "BTC-USD": 65000.0, "AAPL": 350.0, "SPCX": 140.0, "ANT": 110.0},  # NVDA missing!
                "market_caps": {"AAPL": 5e12, "NVDA": 4e12, "MSFT": 3.8e12, "GOOG": 3.5e12, "AMZN": 2.8e12, "TSLA": 1.6e12, "META": 1.5e12},
            }
            (gl27_dir / "prices.json").write_text(json.dumps(week2_prices, indent=2), encoding="utf-8")

            w2_now = dt.datetime(2027, 2, 15, 1, 0, tzinfo=dt.timezone.utc)  # Sun 2027-02-14 20:00 EST
            r2 = weekly_snapshot.run_weekly_snapshot(
                season_arg="GL27",
                period_date_arg="2027-02-14",
                root=repo,
                out_root=weekly_root,
                health_path=health_path,
                now=w2_now,
            )
            self.assertEqual(r2["status"], "created")
            snap2 = json.loads((weekly_root / "GL27" / "2027-02-14.json").read_text(encoding="utf-8"))

            # Stale & missing symbol warnings preserved!
            self.assertEqual(snap2["competition"]["data_freshness"]["status"], "stale")
            self.assertIn("price:NVDA", snap2["competition"]["data_freshness"]["missing_market_symbols"])
            self.assertTrue(len(snap2["competition"]["data_freshness"]["warnings"]) >= 2)

            # Verify week-over-week deltas
            self.assertTrue(snap2["previous_snapshot"]["comparable_current"])
            self.assertEqual(snap2["previous_snapshot"]["snapshot_id"], "GL27-2027-01-31")
            cur_by_pid = {e["participant_id"]: e for e in snap2["current_standings"]["entries"]}
            # Robert had 5 (CFP) -> now 10 (CFP 5 + SB 5)
            self.assertEqual(cur_by_pid["robert"]["points"], 10)
            self.assertEqual(cur_by_pid["robert"]["points_change"], 5)
            # Bob had 0 -> now 6 (SB 5 + coin flip 1)
            self.assertEqual(cur_by_pid["bob"]["points"], 6)
            self.assertEqual(cur_by_pid["bob"]["points_change"], 6)
            self.assertGreater(cur_by_pid["bob"]["rank_change"], 0)

            # Week-over-week summary identifies newly finalized questions & expected swing drivers
            wow = snap2["week_over_week_summary"]
            self.assertTrue(wow["comparable"])
            self.assertEqual(sorted(wow["newly_finalized_questions"]), ["sb_coin_flip", "super_bowl"])
            driver_ids = [d["question_id"] for d in wow["questions_driving_expected_changes"]]
            self.assertIn("sp500", driver_ids)
            self.assertIn("super_bowl", driver_ids)

            # Verify corrupt intermediate snapshot is skipped gracefully when building Week 3
            corrupt_path = weekly_root / "GL27" / "2027-02-21.json"
            corrupt_snap = copy.deepcopy(snap2)
            corrupt_snap["snapshot_id"] = "GL27-2027-02-21"
            # Intentionally do NOT recompute integrity hash -> corrupt!
            corrupt_path.write_text(json.dumps(corrupt_snap), encoding="utf-8")

            r3 = weekly_snapshot.run_weekly_snapshot(
                season_arg="GL27",
                period_date_arg="2027-02-28",
                root=repo,
                out_root=weekly_root,
                health_path=health_path,
                now=dt.datetime(2027, 3, 1, 1, 0, tzinfo=dt.timezone.utc),
            )
            snap3 = json.loads((weekly_root / "GL27" / "2027-02-28.json").read_text(encoding="utf-8"))
            self.assertEqual(snap3["previous_snapshot"]["snapshot_id"], "GL27-2027-02-14")
            self.assertTrue(any("2027-02-21.json" in w for w in snap3["competition"]["data_freshness"]["warnings"]))


class TestFinalSnapshots(unittest.TestCase):
    def test_committed_final_snapshots_gl23_to_gl26_verify_and_recover(self) -> None:
        for sid, expected_champ, expected_pts in (
            ("GL23", ["robert"], 40),
            ("GL24", ["jack"], 52),
            ("GL25", ["bob"], 32),
            ("GL26", ["bob"], 45),
        ):
            p = REPO_ROOT / "archive" / "final-snapshots" / f"{sid}.json"
            self.assertTrue(p.exists(), f"Missing committed final snapshot {p}")
            verified = final_snapshot.verify_final_snapshot(p)
            self.assertTrue(verified["verified"])
            self.assertEqual(verified["official_champions"], expected_champ)
            self.assertEqual(verified["official_winning_points"], expected_pts)

        # GL23 reconciliation is preserved separately from official standings
        gl23 = json.loads((REPO_ROOT / "archive" / "final-snapshots" / "GL23.json").read_text(encoding="utf-8"))
        self.assertIsNotNone(gl23["historical_reconciliation"])
        self.assertEqual(gl23["historical_reconciliation"]["workbook_vs_repo_status"], "1_category_workbook_transcription_swap_proven")

    def test_refuses_to_finalize_non_final_season(self) -> None:
        bundle = pal.load_public_data_bundle(root=FIXTURE_ROOT)
        with self.assertRaises(pal.IntegrityError):
            final_snapshot.build_final_snapshot_payload("GL27", bundle)


class TestPrivacyAndRedactionGuards(unittest.TestCase):
    def test_hidden_picks_in_unrevealed_season_fail_closed_without_leaking_value(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            repo = _copy_minimal_repo(tdp)
            secret_pick = "SECRET_UNREVEALED_TEAM_XYZ999"
            (repo / "seasons" / "GL27" / "picks.json").write_text(
                json.dumps({"robert": {"super_bowl": secret_pick}}),
                encoding="utf-8",
            )
            with self.assertRaises(pal.PrivacyViolationError) as ctx:
                monthly_backup.run_monthly_backup(
                    period_arg="2026-12",
                    root=repo,
                    out_root=tdp / "monthly",
                    final_out_dir=tdp / "final",
                    health_path=tdp / "health.json",
                    dry_run=True,
                )
            self.assertNotIn(secret_pick, str(ctx.exception))

            with self.assertRaises(pal.PrivacyViolationError) as ctx2:
                weekly_snapshot.run_weekly_snapshot(
                    season_arg="GL27",
                    period_date_arg="2026-12-06",
                    root=repo,
                    out_root=tdp / "weekly",
                    health_path=tdp / "health.json",
                    dry_run=True,
                )
            self.assertNotIn(secret_pick, str(ctx2.exception))

    def test_generated_site_data_unrevealed_pick_leak_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            repo = _copy_minimal_repo(tdp)
            site_gl27_path = repo / "site" / "data" / "GL27.json"
            site_gl27 = json.loads(site_gl27_path.read_text(encoding="utf-8"))
            site_gl27["categories"][0]["picks"]["robert"] = "LEAKED_PICK"
            site_gl27_path.write_text(json.dumps(site_gl27), encoding="utf-8")

            with self.assertRaises(pal.PrivacyViolationError):
                pal.load_public_data_bundle(root=repo)

    def test_emails_credentials_edit_links_and_private_keys_blocked(self) -> None:
        bad_payloads = [
            ({"note": "contact robert@example.com"}, "robert@example.com"),
            ({"edit_url": "https://docs.google.com/forms/d/e/123/viewform?edit2=abc"}, "edit2=abc"),
            ({"audit_hash": "deadbeef"}, "deadbeef"),
            ({"prediction_versions": []}, "prediction_versions"),
            ({"token_leak": "ghp_1234567890abcdefghijklmnop"}, "ghp_1234567890"),
            ({"pem": "-----BEGIN PRIVATE KEY-----\nABC"}, "BEGIN PRIVATE KEY"),
            ({"email": "hidden@family.test"}, "hidden@family.test"),
        ]
        for payload, secret in bad_payloads:
            with self.assertRaises(pal.PrivacyViolationError) as ctx:
                pal.assert_public_payload_safe(payload, "test_case")
            if secret not in ("prediction_versions",):
                self.assertNotIn(secret, str(ctx.exception))

    def test_gl21_redaction_cannot_be_bypassed(self) -> None:
        gl21_raw = json.loads((REPO_ROOT / "archive" / "historical-data" / "GL21.json").read_text(encoding="utf-8"))
        # Valid GL21 passes
        pal.verify_gl21_redaction(gl21_raw, root=FIXTURE_ROOT)

        # Adding a raw date guess to Category 15 fails closed
        tampered1 = copy.deepcopy(gl21_raw)
        cat15 = next(c for c in tampered1["categories"] if c["id"] == "family_milestone_date_redacted")
        cat15["picks"]["carlos"]["raw"] = "2021-04-15"
        with self.assertRaises(pal.PrivacyViolationError):
            pal.verify_gl21_redaction(tampered1)

        # Adding an outcome date value fails closed
        tampered2 = copy.deepcopy(gl21_raw)
        cat15_2 = next(c for c in tampered2["categories"] if c["id"] == "family_milestone_date_redacted")
        cat15_2["result"]["value"] = "2021-04-15"
        with self.assertRaises(pal.PrivacyViolationError):
            pal.verify_gl21_redaction(tampered2)


class TestWorkflowConfiguration(unittest.TestCase):
    def test_refresh_and_deploy_ignores_archive_only_commits(self) -> None:
        wf = (REPO_ROOT / ".github" / "workflows" / "refresh-and-deploy.yml").read_text(encoding="utf-8")
        self.assertIn("paths-ignore:", wf)
        self.assertIn('"archive/**"', wf)
        self.assertIn('"docs/**"', wf)
        self.assertIn('"worker/**"', wf)

    def test_monthly_and_weekly_workflows_have_safe_schedules_and_minimal_permissions(self) -> None:
        monthly_wf = (REPO_ROOT / ".github" / "workflows" / "monthly-public-backup.yml").read_text(encoding="utf-8")
        weekly_wf = (REPO_ROOT / ".github" / "workflows" / "weekly-standings-snapshot.yml").read_text(encoding="utf-8")

        for wf in (monthly_wf, weekly_wf):
            self.assertIn('timezone: "America/New_York"', wf)
            self.assertIn("workflow_dispatch:", wf)
            self.assertIn("contents: write", wf)
            self.assertNotIn("pages: write", wf)
            self.assertNotIn("CLOUDFLARE", wf)
            self.assertIn("cancel-in-progress: false", wf)
            # Never override reserved GITHUB_REF_NAME with github.ref (runtime value is 'main', not 'refs/heads/main')
            self.assertNotIn("GITHUB_REF_NAME:", wf)
            # Dry-run runs in a separate read-only job; write job is gated on refs/heads/main at job level.
            self.assertIn("if: github.ref != 'refs/heads/main' || inputs.dry_run == true", wf)
            self.assertIn("if: github.ref == 'refs/heads/main' && inputs.dry_run != true", wf)
            self.assertIn("persist-credentials: false", wf)

        self.assertIn("--provenance manual", weekly_wf)
        self.assertIn('cron: "0 3 1 * *"', monthly_wf)
        self.assertIn('cron: "0 20 * * 0"', weekly_wf)

    def test_manual_weekly_snapshot_provenance_labeling(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            res = weekly_snapshot.run_weekly_snapshot(
                season_arg="GL27",
                period_date_arg="2026-12-01",
                provenance="manual",
                root=FIXTURE_ROOT,
                out_root=tdp / "weekly",
                health_path=tdp / "health.json",
                now=dt.datetime(2026, 12, 2, 1, 0, tzinfo=dt.timezone.utc),
            )
            self.assertEqual(res["status"], "created")
            snap = json.loads((tdp / "weekly" / "GL27" / "2026-12-01.json").read_text(encoding="utf-8"))
            self.assertEqual(snap["provenance"], "manual")
            self.assertEqual(snap["scheduled_period"]["scheduled_window"], "Manual capture (America/New_York)")
            self.assertEqual(snap["scheduled_period"]["date"], "2026-12-01")


if __name__ == "__main__":
    unittest.main()
