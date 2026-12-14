"""Phase 5 verification suite: historical archive site data (GL17-GL26),
GL27 configuration & form parity, fail-closed preview privacy, and the
D1-to-Python scoring bridge + Phase 4 archive integration (#32).

Runs completely offline with Python 3.12+ stdlib + repo Node scripts on a
disposable SQLite database (zero network calls, zero private config files).

Run:
  python3 -m unittest discover -s scripts/tests -p "test_phase5_*.py" -v
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = SCRIPTS_DIR.parent
WORKER_DIR = REPO_ROOT / "worker"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import build as site_build
import d1_scoring_bridge as bridge
import final_snapshot
import glcore
import monthly_backup
import public_archive_lib as pal
import weekly_snapshot
from _fixtures import certify, reset_season_to_prereveal
from publication import publication_eligibility


def _copy_minimal_repo(tmp_dir: Path) -> Path:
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


def _canonical_json(val: object) -> str:
    return json.dumps(val, separators=(",", ":"), sort_keys=True, ensure_ascii=False)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _create_migrated_sqlite(db_path: Path) -> None:
    sql_parts = []
    for name in (
        "0001_audited_foundation.sql",
        "0002_simplified_competition_backend.sql",
        "0003_historical_founding_seasons.sql",
    ):
        sql_parts.append((WORKER_DIR / "migrations" / name).read_text(encoding="utf-8"))
    subprocess.run(
        ["sqlite3", str(db_path)],
        input="\n".join(sql_parts),
        text=True,
        check=True,
        capture_output=True,
    )


def _run_worker_node(script_rel: str, args: list[str], expect_ok: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["node", str(WORKER_DIR / "scripts" / script_rel), *args],
        cwd=str(WORKER_DIR),
        text=True,
        capture_output=True,
    )
    if expect_ok and proc.returncode != 0:
        raise AssertionError(
            f"{script_rel} {' '.join(args)} failed ({proc.returncode}):\n{proc.stderr}\n{proc.stdout}"
        )
    if not expect_ok and proc.returncode == 0:
        raise AssertionError(f"Expected {script_rel} to fail cleanly, but it exited 0.")
    return proc


class TestHistoricalWebsiteIntegration(unittest.TestCase):
    def test_site_data_index_and_published_champions(self) -> None:
        site_data = REPO_ROOT / "site" / "data"
        idx = json.loads((site_data / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(idx["active"], "GL27")
        season_ids = [s["id"] for s in idx["seasons"]]
        expected_ids = [
            "GL27", "GL26", "GL25", "GL24", "GL23", "GL22",
            "GL21", "GL20", "GL19", "GL18", "GL17",
        ]
        self.assertEqual(season_ids, expected_ids)

        history = json.loads((REPO_ROOT / "history.json").read_text(encoding="utf-8"))
        self.assertEqual(len(history), 11)
        self.assertEqual(
            [(h["champions"], h["points"]) for h in history if h["season"] == "GL16"],
            [(["carlos"], None)],
        )
        self.assertFalse((site_data / "GL16.json").exists())
        # The index may add display-only tie fields; the official record itself must match.
        display_only = ("tied_with", "jacket_rule", "pot_split")
        self.assertEqual(
            [{k: v for k, v in h.items() if k not in display_only} for h in idx["history"]],
            [h for h in history if h["season"] != "GL16"],
        )
        ties = {h["season"]: (h["tied_with"], h["jacket_rule"], h["pot_split"])
                for h in idx["history"] if "tied_with" in h}
        # Bob retained the jacket; GL26 predates the split-pot rule (Robert, 2026-12-12)
        self.assertEqual(ties, {"GL26": (["pablo"], "defending_champion", False)})

        for h in idx["history"]:
            sid = h["season"]
            payload = json.loads((site_data / f"{sid}.json").read_text(encoding="utf-8"))
            pal.assert_public_payload_safe(payload, f"site_data:{sid}")
            self.assertEqual(payload["champions"], h["champions"], sid)
            self.assertGreater(len(payload["standings_current"]), 0, sid)
            self.assertEqual(payload["standings_current"][0]["player"], h["champions"][0], sid)
            self.assertEqual(payload["standings_current"][0]["points"], h["points"], sid)

    def test_build_removes_stale_gl16_website_data(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = _copy_minimal_repo(Path(td))
            site_data = root / "site" / "data"
            stale_payload = site_data / "GL16.json"
            stale_payload.write_text("{}", encoding="utf-8")
            canonical = root / "archive" / "historical-data" / "GL16.json"
            archive_before = canonical.read_bytes()
            history = root / "history.json"
            history_before = history.read_bytes()

            with (
                patch.multiple(site_build, ROOT=root, SEASONS=root / "seasons", SITE_DATA=site_data),
                patch.multiple(glcore, ROOT=root, SEASONS=root / "seasons"),
            ):
                site_build.main()

            self.assertFalse(stale_payload.exists())
            self.assertEqual(canonical.read_bytes(), archive_before)
            self.assertEqual(history.read_bytes(), history_before)
            built_index = json.loads((site_data / "index.json").read_text(encoding="utf-8"))
            self.assertNotIn("GL16", [s["id"] for s in built_index["seasons"]])
            self.assertNotIn("GL16", [h["season"] for h in built_index["history"]])

    def test_historical_special_cases_redaction_withdrawn_cancellations_and_hockey(self) -> None:
        site_data = REPO_ROOT / "site" / "data"

        # GL18: Max Molina withdrawn/DNP preserved honestly; Bob official 36
        gl18 = json.loads((site_data / "GL18.json").read_text(encoding="utf-8"))
        self.assertEqual(gl18["season"]["withdrawn_dnp_players"], ["max"])
        self.assertIn("withdrawn", gl18["season"]["withdrawn_dnp_note"].lower())
        self.assertEqual(gl18["standings_current"][0], {"player": "bob", "points": 36, "rank": 1})
        self.assertEqual(len(gl18["standings_current"]), 7)

        # GL20: 3 COVID-cancelled categories preserved
        gl20 = json.loads((site_data / "GL20.json").read_text(encoding="utf-8"))
        cancelled = sorted(c["id"] for c in gl20["categories"] if c["status"] == "cancelled")
        self.assertEqual(cancelled, ["british_open", "march_madness", "wimbledon"])

        # GL21: Category 15 privacy redaction preserved with official points
        gl21 = json.loads((site_data / "GL21.json").read_text(encoding="utf-8"))
        cat15 = next(c for c in gl21["categories"] if c["id"] == "family_milestone_date_redacted")
        self.assertTrue(cat15["result"]["value_redacted_for_privacy"])
        self.assertNotIn("value", cat15["result"])
        self.assertTrue(all(v is None for v in cat15["picks"].values()))
        self.assertEqual(cat15["points_awarded"]["carlos"], 5)
        self.assertEqual(cat15["points_awarded"]["jack"], 3)
        self.assertEqual(cat15["points_awarded"]["bob"], 1)

        # GL22: Olympic Hockey [4, 2, 1] medal scoring preserved
        gl22 = json.loads((site_data / "GL22.json").read_text(encoding="utf-8"))
        oh = next(c for c in gl22["categories"] if c["id"] == "olympic_hockey")
        self.assertEqual(oh["points"], [4, 2, 1])
        self.assertEqual(oh["result"]["gold"], "Finland")

    def test_gl27_config_and_sheet_parity_plus_preview_privacy_guard(self) -> None:
        gl27_season = json.loads((REPO_ROOT / "seasons" / "GL27" / "season.json").read_text(encoding="utf-8"))
        site_gl27 = json.loads((REPO_ROOT / "site" / "data" / "GL27.json").read_text(encoding="utf-8"))

        # 9 approved contestants including mike
        self.assertEqual(
            gl27_season["players"],
            ["robert", "carlos", "jack", "bob", "pablo", "max", "tony", "jose", "mike"],
        )
        self.assertEqual(gl27_season["picks_close"], "2026-12-09T00:00:00-05:00")
        self.assertEqual(site_gl27["season"]["picks_close"], gl27_season["picks_close"])
        sheet_source = (REPO_ROOT / "site" / "sheets" / "GL27.html").read_text(encoding="utf-8")
        self.assertIn("Tue, Dec 8, 2026 at 11:59 pm ET", sheet_source)
        self.assertEqual([p["id"] for p in site_gl27["players"]], gl27_season["players"])

        # GL27 has 23 questions
        self.assertEqual(len([c["id"] for c in gl27_season["categories"]]), 23)

        # Until an authorized reveal, the checkout holds zero GL27 picks (207 null slots).
        self.assertEqual(sum(len(c["picks"]) for c in site_gl27["categories"]), 207)
        if not publication_eligibility(gl27_season)["eligible"]:
            self.assertTrue(all(v is None for c in site_gl27["categories"] for v in c["picks"].values()))
            gl27_picks_path = REPO_ROOT / "seasons" / "GL27" / "picks.json"
            if gl27_picks_path.exists():
                self.assertFalse(pal.has_any_non_null_pick(json.loads(gl27_picks_path.read_text(encoding="utf-8"))))

        # build.py must fail closed if any non-null pick appears in a preview season
        with tempfile.TemporaryDirectory() as td:
            fake_root = _copy_minimal_repo(Path(td))
            picks_path = fake_root / "seasons" / "GL27" / "picks.json"
            picks = {"mike": {"cfp": "Ohio State"}}
            picks_path.write_text(json.dumps(picks, indent=2), encoding="utf-8")

            orig_root, orig_seasons = site_build.ROOT, site_build.SEASONS
            orig_gl_root, orig_gl_seasons = glcore.ROOT, glcore.SEASONS
            try:
                site_build.ROOT = fake_root
                site_build.SEASONS = fake_root / "seasons"
                site_build.SITE_DATA = fake_root / "site" / "data"
                glcore.ROOT = fake_root
                glcore.SEASONS = fake_root / "seasons"
                with self.assertRaises(pal.PrivacyViolationError):
                    site_build.main()
            finally:
                site_build.ROOT = orig_root
                site_build.SEASONS = orig_seasons
                site_build.SITE_DATA = orig_root / "site" / "data"
                glcore.ROOT = orig_gl_root
                glcore.SEASONS = orig_gl_seasons


@unittest.skipUnless(shutil.which("sqlite3") and shutil.which("node"),
                     "needs the sqlite3 and node programs (CI has both; many Windows machines lack sqlite3)")
class TestD1ScoringBridgeAndPhase4Integration(unittest.TestCase):
    def test_historical_d1_export_and_bridge_parity_across_gl23_to_gl26(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            db_path = tdp / "stage.sqlite"
            _create_migrated_sqlite(db_path)
            _run_worker_node("migrate-history.mjs", ["--sqlite", str(db_path), "--apply"])

            for sid in ("GL26", "GL25", "GL24", "GL23"):
                exp_path = tdp / f"{sid}_export.json"
                _run_worker_node(
                    "export-scoring-input.mjs",
                    [
                        "--sqlite", str(db_path),
                        "--competition", sid,
                        "--mode", "public-reveal",
                        "--out", str(exp_path),
                    ],
                )
                d1_export = json.loads(exp_path.read_text(encoding="utf-8"))
                season_cfg = glcore.load_json(REPO_ROOT / "seasons" / sid / "season.json")
                results = glcore.load_json(REPO_ROOT / "seasons" / sid / "results.json")
                prices = glcore.load_json(REPO_ROOT / "seasons" / sid / "prices.json", {})

                bridged = bridge.run_bridge(
                    d1_export,
                    season_config=season_cfg,
                    results_override=results,
                    prices_override=prices,
                    root=REPO_ROOT,
                )
                parity = bridge.verify_parity(
                    bridged["site_payload"],
                    REPO_ROOT / "site" / "data" / f"{sid}.json",
                )
                self.assertTrue(parity["verified"], f"{sid} parity failed: {parity}")

    def test_live_d1_privacy_withdrawn_revisions_determinism_and_phase4_archives(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            db_path = tdp / "live.sqlite"
            _create_migrated_sqlite(db_path)

            roster_path = WORKER_DIR / "test" / "fixtures" / "synthetic-gl27-roster.json"
            _run_worker_node(
                "import-roster.mjs",
                [
                    "--sqlite", str(db_path),
                    "--competition", "SYNTH-GL27",
                    "--season-source", "GL27",
                    "--file", str(roster_path),
                    "--title", "Synthetic GL27",
                    "--ensure-competition",
                    "--verify-history",
                    "--apply",
                ],
            )

            conn = sqlite3.connect(db_path)
            conn.execute("PRAGMA foreign_keys = ON;")
            self.assertEqual(
                conn.execute("SELECT exclusive_cutoff_at, reveals_at FROM competitions WHERE id = 'SYNTH-GL27'").fetchone(),
                ("2026-12-09T05:00:00.000Z", None),
            )
            # Open competition window and insert synthetic initial + revised + withdrawn picks for mike
            conn.execute(
                "UPDATE competitions SET lifecycle_state = 'open', opens_at = '2026-11-20T00:00:00.000Z', "
                "exclusive_cutoff_at = '2026-12-05T04:59:00.000Z', reveals_at = '2026-12-05T05:00:00.000Z' "
                "WHERE id = 'SYNTH-GL27'"
            )

            gl27_season = glcore.load_json(REPO_ROOT / "seasons" / "GL27" / "season.json")
            sample_answers = {
                "cfp": {"kind": "text", "value": "Ohio State"},
                "super_bowl": {"kind": "text", "value": "Buffalo Bills"},
                "sb_coin_flip": {"kind": "text", "value": "Heads"},
                "march_madness": {"kind": "text", "value": "Duke"},
                "masters": {"kind": "text", "value": "Scottie Scheffler"},
                "ucl": {"kind": "text", "value": "Arsenal"},
                "stanley_cup": {"kind": "text", "value": "Colorado Avalanche"},
                "nba": {"kind": "text", "value": "Oklahoma City Thunder"},
                "wimbledon": {"kind": "text", "value": "Carlos Alcaraz"},
                "ryder_cup": {"kind": "text", "value": "USA"},
                "world_series": {"kind": "text", "value": "Los Angeles Dodgers"},
                "sp500": {"kind": "number", "value": 6100},
                "gold": {"kind": "number", "value": 2900},
                "oil": {"kind": "number", "value": 70},
                "bitcoin": {"kind": "number", "value": 110000},
                "aapl": {"kind": "number", "value": 250},
                "spcx": {"kind": "number", "value": 410},
                "ant": {"kind": "number", "value": 190},
                "nvda": {"kind": "number", "value": 160},
                "mag7": {"kind": "ranking", "order": ["NVDA", "AAPL", "MSFT", "GOOG", "AMZN", "META", "TSLA"]},
                "fed_rate": {"kind": "number", "value": 4.25},
                "mlb_opening": {"kind": "date", "value": "2027-03-25"},
                "scotus": {"kind": "text", "value": "No"},
            }

            head_row = conn.execute(
                "SELECT audit_head_seq, audit_head_event_id, audit_head_hash FROM competitions WHERE id = 'SYNTH-GL27'"
            ).fetchone()
            seq = int(head_row[0])
            prev_ev_id = head_row[1]
            prev_ev_hash = head_row[2]
            for qid, ans_obj in sample_answers.items():
                seq += 1
                v_id = f"pv_init_{qid}"
                ev_id = f"ev_init_{qid}"
                val_json = _canonical_json(ans_obj)
                ev_hash = _sha256(f"{prev_ev_hash}:{ev_id}:{seq}")
                conn.execute(
                    "INSERT INTO audit_events (id, schema_version, competition_id, sequence_number, action_type, actor_id, actor_role, identity_assurance, participant_id, question_id, server_timestamp, previous_version_id, new_version_id, previous_version_number, new_version_number, before_value_json, after_value_json, request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash) VALUES (?,1,'SYNTH-GL27',?,'prediction.submitted','mike','participant','self_selected','mike',?,'2026-12-01T12:00:00.000Z',NULL,?,0,1,NULL,?,?,?,?,?,?)",
                    (ev_id, seq, qid, v_id, val_json, f"req_{seq}", f"idem_{seq}", prev_ev_id, prev_ev_hash, ev_hash),
                )
                conn.execute(
                    "UPDATE competitions SET audit_head_seq = ?, audit_head_event_id = ?, audit_head_hash = ? WHERE id = 'SYNTH-GL27'",
                    (seq, ev_id, ev_hash),
                )
                conn.execute(
                    "INSERT INTO prediction_versions (id, competition_id, participant_id, question_id, version_number, action_kind, value_json, previous_version_id, audit_event_id, created_at, created_by_actor_id, created_by_role, identity_assurance, request_id) VALUES (?,'SYNTH-GL27','mike',?,1,'submit',?,NULL,?,'2026-12-01T12:00:00.000Z','mike','participant','self_selected',?)",
                    (v_id, qid, val_json, ev_id, f"req_{seq}"),
                )
                conn.execute(
                    "INSERT INTO effective_predictions (competition_id, participant_id, question_id, current_version_number, current_version_id, original_version_id, last_audit_event_id, updated_at) VALUES ('SYNTH-GL27','mike',?,1,?,?,?,'2026-12-01T12:00:00.000Z')",
                    (qid, v_id, v_id, ev_id),
                )
                prev_ev_id, prev_ev_hash = ev_id, ev_hash

            # Revise sp500 to 6500 for mike (version 2)
            seq += 1
            rev_val = _canonical_json({"kind": "number", "value": 6500})
            ev_rev = f"ev_rev_{seq}"
            v_rev = "pv_rev_sp500"
            ev_hash = _sha256(f"{prev_ev_hash}:{ev_rev}:{seq}")
            conn.execute(
                "INSERT INTO audit_events (id, schema_version, competition_id, sequence_number, action_type, actor_id, actor_role, identity_assurance, participant_id, question_id, server_timestamp, previous_version_id, new_version_id, previous_version_number, new_version_number, before_value_json, after_value_json, request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash) VALUES (?,1,'SYNTH-GL27',?,'prediction.revised','mike','participant','self_selected','mike','sp500','2026-12-01T12:01:00.000Z','pv_init_sp500',?,1,2,?,?,?, ?,?,?,?)",
                (ev_rev, seq, v_rev, _canonical_json({"kind": "number", "value": 6100}), rev_val, f"req_{seq}", f"idem_{seq}", prev_ev_id, prev_ev_hash, ev_hash),
            )
            conn.execute(
                "UPDATE competitions SET audit_head_seq = ?, audit_head_event_id = ?, audit_head_hash = ? WHERE id = 'SYNTH-GL27'",
                (seq, ev_rev, ev_hash),
            )
            conn.execute(
                "INSERT INTO prediction_versions (id, competition_id, participant_id, question_id, version_number, action_kind, value_json, previous_version_id, audit_event_id, created_at, created_by_actor_id, created_by_role, identity_assurance, request_id) VALUES (?,'SYNTH-GL27','mike','sp500',2,'revise',?,'pv_init_sp500',?,'2026-12-01T12:01:00.000Z','mike','participant','self_selected',?)",
                (v_rev, rev_val, ev_rev, f"req_{seq}"),
            )
            conn.execute(
                "UPDATE effective_predictions SET current_version_number = 2, current_version_id = ?, last_audit_event_id = ?, updated_at = '2026-12-01T12:01:00.000Z' WHERE competition_id = 'SYNTH-GL27' AND participant_id = 'mike' AND question_id = 'sp500'",
                (v_rev, ev_rev),
            )
            prev_ev_id, prev_ev_hash = ev_rev, ev_hash

            # Withdraw scotus for mike (version 2)
            seq += 1
            ev_wd = f"ev_wd_{seq}"
            v_wd = "pv_wd_scotus"
            ev_hash = _sha256(f"{prev_ev_hash}:{ev_wd}:{seq}")
            conn.execute(
                "INSERT INTO audit_events (id, schema_version, competition_id, sequence_number, action_type, actor_id, actor_role, identity_assurance, participant_id, question_id, server_timestamp, previous_version_id, new_version_id, previous_version_number, new_version_number, before_value_json, after_value_json, request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash) VALUES (?,1,'SYNTH-GL27',?,'prediction.withdrawn','mike','participant','self_selected','mike','scotus','2026-12-01T12:02:00.000Z','pv_init_scotus',?,1,2,?,'null',?,?, ?,?,?)",
                (ev_wd, seq, v_wd, _canonical_json({"kind": "text", "value": "No"}), f"req_{seq}", f"idem_{seq}", prev_ev_id, prev_ev_hash, ev_hash),
            )
            conn.execute(
                "UPDATE competitions SET audit_head_seq = ?, audit_head_event_id = ?, audit_head_hash = ? WHERE id = 'SYNTH-GL27'",
                (seq, ev_wd, ev_hash),
            )
            conn.execute(
                "INSERT INTO prediction_versions (id, competition_id, participant_id, question_id, version_number, action_kind, value_json, previous_version_id, audit_event_id, created_at, created_by_actor_id, created_by_role, identity_assurance, request_id) VALUES (?,'SYNTH-GL27','mike','scotus',2,'withdraw','null','pv_init_scotus',?,'2026-12-01T12:02:00.000Z','mike','participant','self_selected',?)",
                (v_wd, ev_wd, f"req_{seq}"),
            )
            conn.execute(
                "UPDATE effective_predictions SET current_version_number = 2, current_version_id = ?, last_audit_event_id = ?, updated_at = '2026-12-01T12:02:00.000Z' WHERE competition_id = 'SYNTH-GL27' AND participant_id = 'mike' AND question_id = 'scotus'",
                (v_wd, ev_wd),
            )
            conn.commit()
            conn.close()

            # 1. Pre-reveal public export MUST fail closed
            hidden_fail = _run_worker_node(
                "export-scoring-input.mjs",
                [
                    "--sqlite", str(db_path),
                    "--competition", "SYNTH-GL27",
                    "--mode", "public-reveal",
                    "--out", str(tdp / "should-fail.json"),
                ],
                expect_ok=False,
            )
            self.assertIn("PREDICTIONS_HIDDEN", hidden_fail.stderr)
            self.assertFalse((tdp / "should-fail.json").exists())

            # 2. private-provisional MUST refuse paths inside the repo and bridge MUST refuse private-provisional
            repo_tmp_target = WORKER_DIR / ".tmp-forbidden-private-export.json"
            try:
                priv_repo_fail = _run_worker_node(
                    "export-scoring-input.mjs",
                    [
                        "--sqlite", str(db_path),
                        "--competition", "SYNTH-GL27",
                        "--mode", "private-provisional",
                        "--out", str(repo_tmp_target),
                    ],
                    expect_ok=False,
                )
                self.assertIn("PRIVACY_VIOLATION", priv_repo_fail.stderr)
                self.assertFalse(repo_tmp_target.exists())
            finally:
                if repo_tmp_target.exists():
                    repo_tmp_target.unlink()

            priv_out = tdp / "private-provisional.json"
            _run_worker_node(
                "export-scoring-input.mjs",
                [
                    "--sqlite", str(db_path),
                    "--competition", "SYNTH-GL27",
                    "--mode", "private-provisional",
                    "--out", str(priv_out),
                ],
            )
            priv_payload = json.loads(priv_out.read_text(encoding="utf-8"))
            with self.assertRaises(pal.PrivacyViolationError):
                bridge.run_bridge(priv_payload, root=REPO_ROOT)

            # 3. Transition SYNTH-GL27 -> final with full outcomes, export publicly & score via glcore
            conn = sqlite3.connect(db_path)
            conn.execute(
                "UPDATE competitions SET lifecycle_state = 'final', settlement_date = '2027-12-23' WHERE id = 'SYNTH-GL27'"
            )
            synth_results = {}
            for qid, ans_obj in sample_answers.items():
                if qid == "scotus":
                    res_obj = {"status": "final", "answer": "No"}
                elif qid == "ucl":
                    # Matches mike's "Arsenal" only through the question-scoped alias below.
                    res_obj = {"status": "final", "winner": "Synthetic Gunners", "runner_up": "Other"}
                elif qid == "sp500":
                    res_obj = {"status": "final", "value": 6500}
                elif ans_obj["kind"] == "text":
                    cat_meta = next(c for c in gl27_season["categories"] if c["id"] == qid)
                    if cat_meta["type"] == "winner_runnerup":
                        res_obj = {"status": "final", "winner": ans_obj["value"], "runner_up": "Other"}
                    else:
                        res_obj = {"status": "final", "answer": ans_obj["value"]}
                elif ans_obj["kind"] == "number":
                    res_obj = {"status": "final", "value": ans_obj["value"]}
                elif ans_obj["kind"] == "date":
                    res_obj = {"status": "final", "value": ans_obj["value"]}
                else:
                    res_obj = {"status": "final", "order": ans_obj["order"]}
                res_obj = certify({qid: res_obj})[qid]
                synth_results[qid] = res_obj
                conn.execute(
                    "INSERT INTO historical_results (competition_id, question_id, status, result_json, source_ref, imported_at) VALUES ('SYNTH-GL27',?,'final',?,'synthetic-test','2027-12-23T22:00:00.000Z')",
                    (qid, json.dumps(res_obj)),
                )
            # A question-scoped alias stored in the D1 question config (as import-roster stores it).
            ucl_aliases = {"Arsenal": ["Synthetic Gunners"]}
            conn.execute(
                "UPDATE questions SET config_json = json_set(config_json, '$.aliases', json(?)) "
                "WHERE competition_id = 'SYNTH-GL27' AND question_id = 'ucl'",
                (json.dumps(ucl_aliases),),
            )
            conn.commit()
            conn.close()

            pub_export_path = tdp / "public-reveal.json"
            # Even when finalized in DB metadata, a pre-reveals_at clock MUST fail closed.
            # Pin the clock just before the fixture's reveals_at (2026-12-05T05:00Z) so this
            # check does not depend on the wall clock.
            early_final_fail = _run_worker_node(
                "export-scoring-input.mjs",
                [
                    "--sqlite", str(db_path),
                    "--competition", "SYNTH-GL27",
                    "--mode", "public-reveal",
                    "--as-of", "2026-12-05T04:59:59.999Z",
                    "--out", str(pub_export_path),
                ],
                expect_ok=False,
            )
            self.assertIn("PREDICTIONS_HIDDEN", early_final_fail.stderr)

            _run_worker_node(
                "export-scoring-input.mjs",
                [
                    "--sqlite", str(db_path),
                    "--competition", "SYNTH-GL27",
                    "--mode", "public-reveal",
                    "--as-of", "2027-12-24T00:00:00.000Z",
                    "--out", str(pub_export_path),
                ],
            )
            pub_export = json.loads(pub_export_path.read_text(encoding="utf-8"))
            self.assertEqual(pub_export["picks"]["mike"]["sp500"], 6500)
            self.assertIsNone(pub_export["picks"]["mike"]["scotus"])
            self.assertEqual(pub_export["coverage"]["withdrawn_count"], 1)
            ucl_export = next(q for q in pub_export["questions"] if q["id"] == "ucl")
            self.assertEqual(ucl_export["aliases"], ucl_aliases)

            # A native (non-historical) season needs a recorded reveal authorization.
            synth_cfg = copy.deepcopy(gl27_season)
            synth_cfg["id"] = "SYNTH-GL27"
            # The synthetic D1 is seeded from GL27's current season text, so the real GL27
            # Ryder Cup amendment explains no drift here. Copied under SYNTH-GL27 it is not
            # grandfathered and fails the impact and after-close rules, which would mask the
            # alias drift below. The synthetic season starts with an empty change record.
            synth_cfg["rule_amendments"] = []
            synth_cfg["pick_corrections"] = []
            synth_cfg["picks_close"] = pub_export["competition"]["picks_close"]
            synth_cfg["reveal_authorization"] = {
                "approved_by": "Synthetic Commissioner",
                "approved_at": "2026-12-05T06:00:00.000Z",
            }
            # Aliases are rule-bearing: a reviewed season config without them is drift.
            with self.assertRaisesRegex(pal.IntegrityError, r"ucl\.aliases") as drift:
                bridge.run_bridge(
                    pub_export,
                    season_config=synth_cfg,
                    as_of=dt.datetime(2027, 12, 24, 0, 0, tzinfo=dt.timezone.utc),
                    root=REPO_ROOT,
                )
            # The failure must be the alias drift itself, not an invalid change record.
            self.assertNotIn("rule_amendments", str(drift.exception))
            next(c for c in synth_cfg["categories"] if c["id"] == "ucl")["aliases"] = ucl_aliases
            bridged = bridge.run_bridge(
                pub_export,
                season_config=synth_cfg,
                as_of=dt.datetime(2027, 12, 24, 0, 0, tzinfo=dt.timezone.utc),
                root=REPO_ROOT,
            )
            # export -> bridge scores the scoped alias exactly as the site scorer does
            ucl_cat = next(c for c in bridged["site_payload"]["categories"] if c["id"] == "ucl")
            self.assertEqual(ucl_cat["points_awarded"]["mike"], 5)
            site_ucl = glcore.score_category(
                next(c for c in synth_cfg["categories"] if c["id"] == "ucl"),
                list(synth_cfg["players"]), pub_export["picks"], synth_results["ucl"], None,
            )
            self.assertEqual(ucl_cat["points_awarded"], site_ucl["points"])
            scotus_cat = next(c for c in bridged["site_payload"]["categories"] if c["id"] == "scotus")
            sp500_cat = next(c for c in bridged["site_payload"]["categories"] if c["id"] == "sp500")
            # Even though outcome is "No" (which Mike originally picked), withdrawn scotus MUST score 0
            self.assertEqual(scotus_cat["points_awarded"]["mike"], 0)
            # Revised sp500 = 6500 hits exact value -> 5 pts
            self.assertEqual(sp500_cat["points_awarded"]["mike"], 5)

            # 4. Verify Phase 4 monthly backup, weekly snapshot, and final snapshot consume --out-phase4-export cleanly
            phase4_export_path = tdp / "phase4-d1-export.json"
            pal.write_strict_json(phase4_export_path, bridged["phase4_export"])

            fake_repo = _copy_minimal_repo(tdp / "phase4-repo")
            synth_monthly_dir = tdp / "monthly-out"
            synth_weekly_dir = tdp / "weekly-out"
            synth_final_dir = tdp / "final-out"
            synth_health = tdp / "backup-health.json"

            mb_res = monthly_backup.run_monthly_backup(
                period_arg="2027-12",
                root=fake_repo,
                d1_public_export_path=phase4_export_path,
                out_root=synth_monthly_dir,
                final_out_dir=synth_final_dir,
                health_path=synth_health,
                now=dt.datetime(2027, 12, 24, 0, 0, tzinfo=dt.timezone.utc),
            )
            self.assertTrue(mb_res["ok"])
            mb_verify = monthly_backup.verify_monthly_backup(
                synth_monthly_dir / "2027" / "12",
                root=fake_repo,
            )
            self.assertTrue(mb_verify["verified"])
            self.assertEqual(
                mb_verify["recovered_seasons"]["SYNTH-GL27"]["champions"],
                bridged["site_payload"]["champions"],
            )

            ws_res = weekly_snapshot.run_weekly_snapshot(
                season_arg="SYNTH-GL27",
                period_date_arg="2027-12-24",
                provenance="manual",
                root=fake_repo,
                d1_public_export_path=phase4_export_path,
                out_root=synth_weekly_dir,
                health_path=synth_health,
                now=dt.datetime(2027, 12, 24, 0, 0, tzinfo=dt.timezone.utc),
            )
            self.assertTrue(ws_res["ok"])
            self.assertTrue(ws_res["picks_revealed"])
            ws_payload = json.loads(Path(ws_res["path"]).read_text(encoding="utf-8"))
            self.assertEqual(
                ws_payload["current_standings"]["entries"][0]["participant_id"],
                bridged["site_payload"]["standings_current"][0]["player"],
            )
            ws_sha = weekly_snapshot.verify_weekly_snapshot_dict(ws_payload, label=ws_res["path"])
            self.assertTrue(len(ws_sha) == 64)

            fs_verify = final_snapshot.verify_final_snapshot(
                synth_final_dir / "SYNTH-GL27.json",
            )
            self.assertTrue(fs_verify["verified"])
            self.assertEqual(
                fs_verify["official_champions"],
                bridged["site_payload"]["champions"],
            )


if __name__ == "__main__":
    unittest.main()
