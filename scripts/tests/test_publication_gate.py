"""Publication gate, rule drift and synthetic reveal rehearsal (GL-02, GL-03, GL-04, GL-10).

Everything here is synthetic: a disposable SQLite D1, a temporary repository
copy and made-up predictions. Nothing reads production data.

  python3 -m unittest discover -s scripts/tests -p "test_publication_gate.py" -v
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import build as site_build
import check_publication
import glcore
import public_archive_lib as pal
import publish_reveal
import rule_config
import weekly_snapshot
import shutil
from publication import PrivacyViolationError, publication_eligibility
from test_phase5_scoring_and_history import (
    REPO_ROOT,
    WORKER_DIR,
    _canonical_json,
    _copy_minimal_repo,
    _create_migrated_sqlite,
    _run_worker_node,
    _sha256,
)

NOW = dt.datetime(2026, 12, 4, 12, 0, tzinfo=dt.timezone.utc)
PAST_CLOSE = "2026-11-01T05:00:00Z"
SYNTH_PICKS = {"jack": {"cfp": "Synthetic State", "sp500": 7000, "scotus": "No"}}


def _season(**overrides):
    base = {"id": "GLX", "status": "revealed", "picks_close": PAST_CLOSE,
            "reveals_at": "2026-11-02T00:00:00Z",
            "reveal_authorization": {"approved_by": "Synthetic Commissioner",
                                     "approved_at": "2026-11-01T23:00:00Z"}}
    base.update(overrides)
    return {k: v for k, v in base.items() if v is not None}


class TestPublicationEligibility(unittest.TestCase):
    def assertBlocked(self, season, fragment):
        decision = publication_eligibility(season, NOW)
        self.assertFalse(decision["eligible"], decision)
        self.assertIn(fragment, decision["reason"])
        with self.assertRaises(PrivacyViolationError) as ctx:
            pal.evaluate_reveal_eligibility(season, SYNTH_PICKS, now=NOW)
        for value in ("Synthetic State", "7000"):
            self.assertNotIn(value, str(ctx.exception))

    def test_fail_closed_states(self):
        self.assertBlocked(_season(status="planning"), "pre-reveal")
        self.assertBlocked(_season(status="picks_open"), "pre-reveal")
        self.assertBlocked(_season(status="open"), "pre-reveal")
        self.assertBlocked(_season(status="locked"), "locked but not revealed")
        self.assertBlocked(_season(status="closed"), "locked but not revealed")
        self.assertBlocked(_season(status="mystery"), "Unrecognized")
        self.assertBlocked(_season(status=None), "Unrecognized")
        self.assertBlocked(_season(status="final", picks_revealed=False), "explicitly withheld")
        self.assertBlocked(_season(picks_revealed=False), "explicitly withheld")
        self.assertBlocked(_season(reveals_at="2026-12-31T00:00:00Z"), "has not been reached")
        self.assertBlocked(_season(status="final", reveals_at="2026-12-31T00:00:00Z"), "has not been reached")

    def test_inconsistent_configuration_fails_closed(self):
        self.assertBlocked(_season(reveal_authorization=None), "reveal_authorization")
        self.assertBlocked(_season(reveal_authorization={"approved_by": "X"}), "approved_at")
        self.assertBlocked(_season(picks_close="2026-12-09T05:00:00Z"), "picks_close is in the future")
        self.assertBlocked(_season(picks_close=None), "no valid picks_close")
        self.assertBlocked(_season(picks_close="2026-11-01T00:00:00"), "no valid picks_close")  # naive
        self.assertBlocked(_season(reveals_at=None), "no reveals_at")
        self.assertBlocked(_season(reveals_at="2026-10-01T00:00:00Z"), "precedes picks_close")
        self.assertBlocked(_season(reveals_at="soon"), "timezone-qualified")
        self.assertBlocked(_season(reveal_authorization={"approved_by": "X", "approved_at": "2026-10-01T00:00:00Z"}),
                           "approved_at precedes picks_close")

    def test_final_native_season_still_needs_a_reveal_record(self):
        self.assertBlocked({"id": "GL27", "status": "final", "picks_close": "2026-12-09T05:00:00Z"},
                           "picks_close is in the future")
        self.assertBlocked({"id": "GLX", "status": "final", "picks_close": PAST_CLOSE}, "no reveals_at")
        self.assertBlocked({"id": "GLX", "status": "final"}, "no valid picks_close")
        self.assertTrue(publication_eligibility(_season(status="final"), NOW)["eligible"])
        self.assertTrue(publication_eligibility({"id": "GLH", "status": "final", "historical": True}, NOW)["eligible"])

    def test_malformed_flags_and_future_approval_fail_closed(self):
        self.assertBlocked(_season(picks_revealed="yes"), "must be true or false")
        self.assertBlocked(_season(reveal_authorization={"approved_by": "X", "approved_at": "2026-12-31T00:00:00Z"}),
                           "approved_at is in the future")

    def test_authorized_and_final_seasons_publish(self):
        self.assertTrue(publication_eligibility(_season(), NOW)["eligible"])
        self.assertTrue(publication_eligibility({"id": "GL26", "status": "final"}, NOW)["eligible"])
        # A blocked season without predictions is not an error.
        self.assertFalse(pal.evaluate_reveal_eligibility(_season(status="locked"), {}, now=NOW)["eligible"])


def _patched_build(root: Path):
    return (
        patch.multiple(site_build, ROOT=root, SEASONS=root / "seasons", SITE_DATA=root / "site" / "data"),
        patch.multiple(glcore, ROOT=root, SEASONS=root / "seasons"),
    )


def _build(root: Path) -> None:
    a, b = _patched_build(root)
    with a, b:
        site_build.main()


class TestSiteBuildGate(unittest.TestCase):
    def _attempt(self, season_changes: dict) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = _copy_minimal_repo(Path(td))
            sdir = root / "seasons" / "GL27"
            season = json.loads((sdir / "season.json").read_text(encoding="utf-8"))
            season.update(season_changes)
            (sdir / "season.json").write_text(json.dumps(season), encoding="utf-8")
            (sdir / "picks.json").write_text(json.dumps(SYNTH_PICKS), encoding="utf-8")
            before = (root / "site" / "data" / "GL27.json").read_bytes()
            with self.assertRaises(PrivacyViolationError) as ctx:
                _build(root)
            self.assertNotIn("Synthetic State", str(ctx.exception))
            self.assertEqual((root / "site" / "data" / "GL27.json").read_bytes(), before)

    def test_locked_unknown_withheld_and_unauthorized_seasons_refuse_to_build(self):
        self._attempt({"status": "locked"})
        self._attempt({"status": "closed"})
        self._attempt({"status": "unknown-state"})
        self._attempt({"status": "revealed"})  # no reveal record, cutoff in the future
        self._attempt({"status": "live", "picks_close": PAST_CLOSE, "reveals_at": "2026-11-02T00:00:00Z"})
        self._attempt({"status": "final", "picks_revealed": False})


class TestArtifactCheck(unittest.TestCase):
    def _site(self, td: Path) -> tuple[Path, Path]:
        root = _copy_minimal_repo(td)
        _build(root)
        return root, root / "site"

    def test_clean_build_passes_and_tampering_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root, site = self._site(Path(td))
            self.assertTrue(check_publication.run(site, root, check_repo=False)["ok"])

            (site / "notes.txt").write_text("stray", encoding="utf-8")
            res = check_publication.run(site, root, check_repo=False)
            self.assertFalse(res["ok"])
            self.assertIn("unexpected file", res["errors"][0])
            (site / "notes.txt").unlink()

            (site / "sheets").mkdir(exist_ok=True)
            (site / "sheets" / "GL27.html").write_text(
                "<a href='https://molinagentlemen.us/#invite/GL27/abcdefghijklmnopqrstuvwxyz012345'>x</a>",
                encoding="utf-8")
            res = check_publication.run(site, root, check_repo=False)
            self.assertTrue(any("private_invitation_link" in e for e in res["errors"]), res)
            (site / "sheets" / "GL27.html").unlink()

            payload_path = site / "data" / "GL27.json"
            payload = json.loads(payload_path.read_text(encoding="utf-8"))
            leaked = copy.deepcopy(payload)
            leaked["categories"][0]["picks"]["jack"] = "Synthetic State"
            payload_path.write_text(json.dumps(leaked), encoding="utf-8")
            res = check_publication.run(site, root, check_repo=False)
            self.assertTrue(any("exposes prediction data" in e for e in res["errors"]), res)
            self.assertNotIn("Synthetic State", json.dumps(res))

            leaked_labels = copy.deepcopy(payload)
            leaked_labels["categories"][0]["pick_labels"] = {"Synthetic State": "Synthetic State Wildcats"}
            payload_path.write_text(json.dumps(leaked_labels), encoding="utf-8")
            res = check_publication.run(site, root, check_repo=False)
            self.assertTrue(any("pick_labels" in e for e in res["errors"]), res)
            self.assertNotIn("Synthetic State", json.dumps(res))

            tied = copy.deepcopy(payload)
            tied["tiebreak"] = {"rule": "defending_champion", "holder": "jack"}
            payload_path.write_text(json.dumps(tied), encoding="utf-8")
            res = check_publication.run(site, root, check_repo=False)
            self.assertTrue(any("tiebreak" in e for e in res["errors"]), res)

            leaked_fb = copy.deepcopy(payload)
            leaked_fb["projection_fallback"] = {"tiebreak": None, "covered_questions": [], "players": []}
            payload_path.write_text(json.dumps(leaked_fb), encoding="utf-8")
            res = check_publication.run(site, root, check_repo=False)
            self.assertTrue(any("projection_fallback" in e for e in res["errors"]), res)

            mismatched = copy.deepcopy(payload)
            mismatched["season"]["status"] = "revealed"
            payload_path.write_text(json.dumps(mismatched), encoding="utf-8")
            res = check_publication.run(site, root, check_repo=False)
            self.assertTrue(any("season.status disagrees" in e for e in res["errors"]), res)

    def test_links_inputs_and_sheets_are_checked(self):
        with tempfile.TemporaryDirectory() as td:
            root, site = self._site(Path(td))
            try:
                (site / "data" / "extra.json").symlink_to(root / "players.json")
            except OSError:  # Windows without Developer Mode; CI (Linux) runs this part
                pass
            else:
                res = check_publication.run(site, root, check_repo=False)
                self.assertTrue(any("symbolic link" in e for e in res["errors"]), res)
                (site / "data" / "extra.json").unlink()

            inputs = site / "data" / "GL27-inputs.json"
            inputs.write_text(json.dumps({"cfp": {"jack": "Synthetic State"}}), encoding="utf-8")
            res = check_publication.run(site, root, check_repo=False)
            self.assertTrue(any("per-contestant keys" in e for e in res["errors"]), res)
            inputs.unlink()

            (site / "sheets").mkdir(exist_ok=True)
            (site / "sheets" / "GL27.pdf").write_bytes(b"%PDF-1.4 filled in")
            res = check_publication.run(site, root, check_repo=False)
            self.assertTrue(any("does not match its reviewed source" in e for e in res["errors"]), res)

    def test_repository_scan_flags_unpublishable_picks_file(self):
        with tempfile.TemporaryDirectory() as td:
            root = _copy_minimal_repo(Path(td))
            (root / "seasons" / "GL27" / "picks.json").write_text(json.dumps(SYNTH_PICKS), encoding="utf-8")
            errors: list[str] = []
            with patch.object(check_publication.subprocess, "run") as run:
                run.return_value.stdout = b"seasons/GL27/picks.json\0"
                check_publication.check_tracked_repository(root, errors)
            self.assertTrue(any("GL27/picks.json holds predictions" in e for e in errors), errors)


class TestRuleDrift(unittest.TestCase):
    def setUp(self):
        self.season = json.loads((REPO_ROOT / "seasons" / "GL27" / "season.json").read_text(encoding="utf-8"))
        self.d1 = [
            {"questionId": c["id"], "prompt": c["question"], "questionType": c["type"],
             "questionCutoffAt": None,
             "config": {k: c[k] for k in ("points", "choices", "unit", "items", "settles", "live") if k in c}}
            for c in self.season["categories"]
        ]

    def test_matching_configuration_has_no_drift(self):
        res = rule_config.compare(self.season, self.d1, d1_players=list(self.season["players"]),
                                  d1_cutoff="2026-12-09T05:00:00.000Z")
        self.assertEqual(res, {"drift": [], "amended": [], "invalid_amendments": []})

    def test_each_rule_field_change_is_detected(self):
        edits = {
            "points": lambda c: c.update(points=[9, 3, 1]),
            "choices": lambda c: c.update(choices=["Yes", "No", "Maybe"]),
            "unit": lambda c: c.update(unit="usd"),
            "settles": lambda c: c.update(settles="Different rule"),
            "items": lambda c: c.update(items=["AAPL"]),
            "type": lambda c: c.update(type="exact"),
            "prompt": lambda c: c.update(question="Another prompt"),
        }
        targets = {"points": "sp500", "choices": "scotus", "unit": "fed_rate", "settles": "oil",
                   "items": "mag7", "type": "cfp", "prompt": "nba"}
        for field, edit in edits.items():
            season = copy.deepcopy(self.season)
            edit(next(c for c in season["categories"] if c["id"] == targets[field]))
            res = rule_config.compare(season, self.d1)
            self.assertEqual([(d["question_id"], d["field"]) for d in res["drift"]],
                             [(targets[field], field)], field)
            with self.assertRaises(rule_config.RuleDriftError):
                rule_config.assert_no_drift(season, self.d1)

    def test_scoped_aliases_are_rule_bearing(self):
        season = copy.deepcopy(self.season)
        next(c for c in season["categories"] if c["id"] == "ucl")["aliases"] = {"Arsenal": ["Gunners", "AFC"]}
        self.assertEqual([(d["question_id"], d["field"]) for d in rule_config.compare(season, self.d1)["drift"]],
                         [("ucl", "aliases")])
        d1 = copy.deepcopy(self.d1)
        # variant order and "_" comment keys do not matter; an empty map equals no map
        next(q for q in d1 if q["questionId"] == "ucl")["config"]["aliases"] = {
            "_note": "synthetic", "Arsenal": ["AFC", "Gunners"]}
        next(q for q in d1 if q["questionId"] == "nba")["config"]["aliases"] = {}
        self.assertEqual(rule_config.compare(season, d1)["drift"], [])
        next(q for q in d1 if q["questionId"] == "ucl")["config"]["aliases"] = {"Arsenal": ["Gunners"]}
        self.assertEqual([(d["question_id"], d["field"]) for d in rule_config.compare(season, d1)["drift"]],
                         [("ucl", "aliases")])

    def test_roster_cutoff_and_missing_questions(self):
        res = rule_config.compare(self.season, self.d1[:-1], d1_players=["jack"], d1_cutoff="2026-12-10T05:00:00Z")
        fields = {(d["question_id"], d["field"]) for d in res["drift"]}
        self.assertEqual(fields, {("scotus", "id"), ("*", "players"), ("*", "picks_close")})

    def test_recorded_amendment_covers_only_the_approved_values(self):
        season = copy.deepcopy(self.season)
        oil = next(c for c in season["categories"] if c["id"] == "oil")
        d1_value = " ".join(oil["settles"].split())
        oil["settles"] = "Amended rule"
        season["rule_amendments"] = [{"question_id": "oil", "field": "settles", "approved_by": "Synthetic",
                                      "approved_at": "2027-01-01T00:00:00Z", "reason": "test",
                                      "impact": "Synthetic: oil settlement only",
                                      "season_value": "Amended rule", "d1_value": d1_value}]
        res = rule_config.compare(season, self.d1)
        self.assertEqual(res["drift"], [])
        self.assertEqual(res["amended"][0]["question_id"], "oil")
        oil["settles"] = "Edited again after approval"
        self.assertEqual(len(rule_config.compare(season, self.d1)["drift"]), 1)
        del season["rule_amendments"][0]["season_value"]
        oil["settles"] = "Amended rule"
        self.assertEqual(len(rule_config.compare(season, self.d1)["drift"]), 1)

    def test_subtle_rule_changes_are_not_normalized_away(self):
        for field, edit in (
            ("points", lambda c: c.update(points=3.5)),
            ("choices", lambda c: c.update(choices=["Yes ", "No"])),
        ):
            season = copy.deepcopy(self.season)
            edit(next(c for c in season["categories"] if c["id"] == "scotus"))
            self.assertEqual([(d["question_id"], d["field"]) for d in rule_config.compare(season, self.d1)["drift"]],
                             [("scotus", field)])
        no_live = copy.deepcopy(self.d1)
        next(q for q in no_live if q["questionId"] == "oil")["config"].pop("live")
        self.assertEqual([(d["question_id"], d["field"]) for d in rule_config.compare(self.season, no_live)["drift"]],
                         [("oil", "live")])
        date_only = copy.deepcopy(self.season)
        date_only["picks_close"] = "2026-12-08"
        self.assertIn(("*", "picks_close"),
                      {(d["question_id"], d["field"]) for d in rule_config.compare(date_only, self.d1)["drift"]})


# ---------------------------------------------------------------- end-to-end rehearsal

SYNTH_ANSWERS = {
    "jack": {"cfp": {"kind": "text", "value": "Ohio State"}, "sp500": {"kind": "number", "value": 7000},
             "mag7": {"kind": "ranking", "order": ["NVDA", "AAPL", "MSFT", "GOOG", "AMZN", "META", "TSLA"]},
             "scotus": {"kind": "text", "value": "No"}},
    "mike": {"cfp": {"kind": "text", "value": "Texas"}, "sp500": {"kind": "number", "value": 6500},
             "mag7": {"kind": "ranking", "order": ["AAPL", "NVDA", "MSFT", "GOOG", "AMZN", "META", "TSLA"]},
             "scotus": {"kind": "text", "value": "Yes"}},
}


def _seed_predictions(db_path: Path, comp: str) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON;")
    seq, prev_id, prev_hash = conn.execute(
        "SELECT audit_head_seq, audit_head_event_id, audit_head_hash FROM competitions WHERE id = ?", (comp,)
    ).fetchone()
    for pid, answers in SYNTH_ANSWERS.items():
        for qid, ans in answers.items():
            seq += 1
            ev_id, v_id, val = f"ev_{pid}_{qid}", f"pv_{pid}_{qid}", _canonical_json(ans)
            ev_hash = _sha256(f"{prev_hash}:{ev_id}:{seq}")
            conn.execute(
                "INSERT INTO audit_events (id, schema_version, competition_id, sequence_number, action_type, actor_id, actor_role, identity_assurance, participant_id, question_id, server_timestamp, previous_version_id, new_version_id, previous_version_number, new_version_number, before_value_json, after_value_json, request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash) VALUES (?,1,?,?,'prediction.submitted',?,'participant','self_selected',?,?,'2026-10-30T12:00:00.000Z',NULL,?,0,1,NULL,?,?,?,?,?,?)",
                (ev_id, comp, seq, pid, pid, qid, v_id, val, f"req_{seq}", f"idem_{seq}", prev_id, prev_hash, ev_hash),
            )
            conn.execute(
                "UPDATE competitions SET audit_head_seq = ?, audit_head_event_id = ?, audit_head_hash = ? WHERE id = ?",
                (seq, ev_id, ev_hash, comp),
            )
            conn.execute(
                "INSERT INTO prediction_versions (id, competition_id, participant_id, question_id, version_number, action_kind, value_json, previous_version_id, audit_event_id, created_at, created_by_actor_id, created_by_role, identity_assurance, request_id) VALUES (?,?,?,?,1,'submit',?,NULL,?,'2026-10-30T12:00:00.000Z',?,'participant','self_selected',?)",
                (v_id, comp, pid, qid, val, ev_id, pid, f"req_{seq}"),
            )
            conn.execute(
                "INSERT INTO effective_predictions (competition_id, participant_id, question_id, current_version_number, current_version_id, original_version_id, last_audit_event_id, updated_at) VALUES (?,?,?,1,?,?,?,'2026-10-30T12:00:00.000Z')",
                (comp, pid, qid, v_id, v_id, ev_id),
            )
            prev_id, prev_hash = ev_id, ev_hash
    conn.commit()
    conn.close()


def _set_lifecycle(db_path: Path, state: str, reveals_at: str | None) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE competitions SET lifecycle_state = ?, reveals_at = ? WHERE id = 'GL27'", (state, reveals_at))
    conn.commit()
    conn.close()


def _export(db_path: Path, out: Path, mode: str = "public-reveal", expect_ok: bool = True):
    return _run_worker_node("export-scoring-input.mjs", [
        "--sqlite", str(db_path), "--competition", "GL27", "--mode", mode, "--out", str(out),
    ], expect_ok=expect_ok)


def _standings_view(payload: dict) -> dict:
    return {k: payload[k] for k in ("standings_current", "standings_projected", "champions")} | {
        "picks": {c["id"]: c["picks"] for c in payload["categories"]},
        "awards": {c["id"]: c["points_awarded"] for c in payload["categories"]},
    }


@unittest.skipUnless(shutil.which("sqlite3") and shutil.which("node"),
                     "needs the sqlite3 and node programs (CI has both; many Windows machines lack sqlite3)")
class TestSyntheticRevealRehearsal(unittest.TestCase):
    def test_locked_then_authorized_reveal_survives_two_builds_and_feeds_snapshot(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            root = _copy_minimal_repo(tdp / "work")
            private = tdp / "private"  # stands in for a directory outside the checkout
            private.mkdir()
            sdir = root / "seasons" / "GL27"
            season = json.loads((sdir / "season.json").read_text(encoding="utf-8"))
            season["picks_close"] = PAST_CLOSE  # synthetic, already-elapsed cutoff
            (sdir / "season.json").write_text(json.dumps(season, indent=2), encoding="utf-8")

            db = tdp / "synthetic.sqlite"
            _create_migrated_sqlite(db)
            _run_worker_node("import-roster.mjs", [
                "--sqlite", str(db), "--competition", "GL27", "--season-source", "GL27",
                "--file", str(WORKER_DIR / "test" / "fixtures" / "synthetic-gl27-roster.json"),
                "--title", "Gentlemen's Lunch 2027", "--ensure-competition", "--apply",
            ])
            conn = sqlite3.connect(db)
            conn.execute("UPDATE competitions SET exclusive_cutoff_at = '2026-11-01T05:00:00.000Z', "
                         "opens_at = '2026-10-01T00:00:00.000Z' WHERE id = 'GL27'")
            conn.commit()
            conn.close()
            _seed_predictions(db, "GL27")

            # 1. Locked: the public export refuses and the publisher refuses a private export.
            _set_lifecycle(db, "locked", None)
            fail = _export(db, private / "x.json", expect_ok=False)
            self.assertIn("PREDICTIONS_HIDDEN", fail.stderr)
            _export(db, private / "provisional.json", mode="private-provisional")
            provisional = json.loads((private / "provisional.json").read_text(encoding="utf-8"))
            with self.assertRaises((publish_reveal.RevealError, PrivacyViolationError)):
                publish_reveal.prepare_reveal(root, "GL27", provisional, "Synthetic Commissioner",
                                              dt.datetime(2026, 11, 2, tzinfo=dt.timezone.utc), NOW)

            # A revealed lifecycle without a reveal time is not publicly exportable.
            _set_lifecycle(db, "revealed", None)
            fail = _export(db, private / "x.json", expect_ok=False)
            self.assertIn("PREDICTIONS_HIDDEN", fail.stderr)

            # 2. Revealed in D1 but reveal time in the future: still refused.
            _set_lifecycle(db, "revealed", "2026-11-02T00:00:00.000Z")
            _export(db, private / "reveal.json")
            export = json.loads((private / "reveal.json").read_text(encoding="utf-8"))
            with self.assertRaises(publish_reveal.RevealError):
                publish_reveal.prepare_reveal(root, "GL27", export, "Synthetic Commissioner",
                                              dt.datetime(2026, 11, 2, tzinfo=dt.timezone.utc), NOW,
                                              reveals_at=dt.datetime(2026, 12, 31, tzinfo=dt.timezone.utc))
            # An export stored inside the checkout is refused by the CLI.
            inside = root / "export.json"
            inside.write_text(json.dumps(export), encoding="utf-8")
            with self.assertRaises(publish_reveal.RevealError):
                publish_reveal.main(["--season", "GL27", "--d1-export", str(inside), "--approved-by", "X",
                                     "--approved-at", "2026-11-02T00:00:00Z", "--root", str(root)])
            inside.unlink()
            # Rule drift between D1 and season.json is refused.
            drifted = copy.deepcopy(export)
            next(q for q in drifted["questions"] if q["id"] == "oil")["settles"] = "Edited after submissions"
            with self.assertRaises(pal.IntegrityError):
                publish_reveal.prepare_reveal(root, "GL27", drifted, "Synthetic Commissioner",
                                              dt.datetime(2026, 11, 2, tzinfo=dt.timezone.utc), NOW)

            # A dry run checks parity in a scratch copy and writes nothing.
            season_before = (sdir / "season.json").read_bytes()
            with patch.object(publish_reveal.dt, "datetime", wraps=dt.datetime) as fake_dt:
                fake_dt.now.return_value = NOW
                publish_reveal.main(["--season", "GL27", "--d1-export", str(private / "reveal.json"),
                                     "--approved-by", "Synthetic Commissioner",
                                     "--approved-at", "2026-11-02T00:00:00Z", "--root", str(root), "--dry-run"])
            self.assertEqual((sdir / "season.json").read_bytes(), season_before)
            self.assertFalse((sdir / "picks.json").exists())

            # 3. Authorized reveal writes canonical inputs and passes three-way parity.
            prepared = publish_reveal.prepare_reveal(root, "GL27", export, "Synthetic Commissioner",
                                                     dt.datetime(2026, 11, 2, tzinfo=dt.timezone.utc), NOW)
            publish_reveal.write_reveal(root, "GL27", prepared)
            parity = publish_reveal.verify_canonical_parity(root, "GL27", prepared["bridged"], NOW)
            self.assertEqual(parity["categories"], 23)
            written = json.loads((sdir / "season.json").read_text(encoding="utf-8"))
            self.assertEqual(written["status"], "revealed")
            self.assertEqual(written["reveal_authorization"]["approved_by"], "Synthetic Commissioner")
            picks = json.loads((sdir / "picks.json").read_text(encoding="utf-8"))
            self.assertEqual(picks["jack"]["sp500"], 7000)
            self.assertEqual(sorted(picks), ["jack", "mike"])

            # 4. Two successive builds (e.g. merge + next daily refresh) keep the same picks and standings.
            _build(root)
            first = json.loads((root / "site" / "data" / "GL27.json").read_text(encoding="utf-8"))
            _build(root)
            second = json.loads((root / "site" / "data" / "GL27.json").read_text(encoding="utf-8"))
            self.assertEqual(_standings_view(first), _standings_view(second))
            self.assertEqual(first["categories"][0]["picks"]["jack"], "Ohio State")
            self.assertEqual(first["season"]["status"], "revealed")
            check = check_publication.run(root / "site", root, check_repo=False)
            self.assertTrue(check["ok"], check)
            self.assertTrue(check["seasons"]["GL27"]["eligible"])

            # 5. The weekly snapshot selects the revealed season and agrees with the website.
            snap = weekly_snapshot.run_weekly_snapshot(
                season_arg=None, period_date_arg="2026-12-06", provenance="manual", root=root,
                out_root=tdp / "weekly", health_path=tdp / "health.json", now=NOW,
            )
            self.assertEqual(snap["season_id"], "GL27")
            self.assertTrue(snap["picks_revealed"])
            snap_payload = json.loads(Path(snap["path"]).read_text(encoding="utf-8"))
            site_rank = [(r["player"], r["points"]) for r in second["standings_projected"]]
            snap_rank = [(e["participant_id"], e["expected_points"]) for e in snap_payload["expected_standings"]["entries"]]
            self.assertEqual(sorted(site_rank), sorted(snap_rank))
            self.assertTrue(any(points for _, points in site_rank))  # live market data produced awards
            cur_site = [(r["player"], r["points"]) for r in second["standings_current"]]
            cur_snap = [(e["participant_id"], e["points"]) for e in snap_payload["current_standings"]["entries"]]
            self.assertEqual(sorted(cur_site), sorted(cur_snap))


if __name__ == "__main__":
    unittest.main()
