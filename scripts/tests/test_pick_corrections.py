"""Post-reveal pick corrections and D1 re-export protection (#31, #102).

Run: python3 -m unittest discover -s scripts/tests -p "test_pick_corrections.py" -v
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import check_publication  # noqa: E402
import d1_scoring_bridge as bridge  # noqa: E402
import glcore  # noqa: E402
import pick_corrections as pc  # noqa: E402
import public_archive_lib as pal  # noqa: E402
import publish_reveal  # noqa: E402

NOW = dt.datetime(2026, 12, 13, 18, 0, 0, tzinfo=dt.timezone.utc)
SECRET_ORIG = "2098-05-07"
SECRET_FIX = "2099-05-07"


def _synthetic_season(status: str = "revealed", *, with_correction: bool = True) -> dict:
    season = {
        "id": "GL99",
        "year": 2099,
        "title": "Synthetic 2099",
        "status": status,
        "picks_close": "2098-12-09T00:00:00-05:00",
        "settlement_date": "2099-12-23",
        "players": ["al", "bo"],
        "categories": [
            {
                "id": "mlb_opening",
                "name": "MLB Opening Day",
                "question": "Opening Day date?",
                "group": "Props",
                "type": "closest",
                "points": [5, 3, 1],
                "date": "2099-03-24",
                "unit": "date",
                "settles": "Official MLB Opening Day.",
            },
            {
                "id": "coin",
                "name": "Coin Flip",
                "question": "Heads or Tails?",
                "group": "Sports",
                "type": "exact",
                "points": 1,
                "date": "2099-02-14",
                "choices": ["Heads", "Tails"],
                "settles": "Broadcast toss.",
            },
        ],
    }
    if status == "revealed":
        season["reveals_at"] = "2098-12-09T05:44:00Z"
        season["reveal_authorization"] = {
            "approved_by": "Synthetic Commissioner",
            "approved_at": "2098-12-09T05:44:00Z",
            "scope": "season",
        }
    if with_correction:
        season["pick_corrections"] = [
            {
                "participant_id": "al",
                "question_id": "mlb_opening",
                "original_value": SECRET_ORIG,
                "corrected_value": SECRET_FIX,
                "approved_by": "Synthetic Commissioner",
                "approved_at": "2098-12-12T00:00:00Z",
                "reason": "Synthetic year typo ruling.",
            }
        ]
    return season


def _synthetic_d1_export(
    season: dict,
    picks: dict[str, dict],
    *,
    withdrawn_slots: list[dict] | None = None,
    exported_at: str = "2098-12-13T18:00:00Z",
) -> dict:
    return {
        "export_type": "d1_scoring_input",
        "export_mode": "public-reveal",
        "public_export_allowed": True,
        "exported_at": exported_at,
        "effective_set_sha256": "a" * 64,
        "competition": {
            "id": season["id"],
            "year": season["year"],
            "title": season["title"],
            "status": "revealed",
            "lifecycle_state": "revealed",
            "picks_close": season["picks_close"],
            "reveals_at": season.get("reveals_at", "2098-12-09T05:44:00Z"),
            "settlement_date": season["settlement_date"],
            "players": list(season["players"]),
        },
        "participants": [{"id": p, "display_name": p.title()} for p in season["players"]],
        "questions": copy.deepcopy(season["categories"]),
        "picks": copy.deepcopy(picks),
        "withdrawn_slots": list(withdrawn_slots or []),
        "coverage": {"expected": len(season["players"]) * len(season["categories"]), "present": 4},
    }


def _gl27_d1_export_with_original_typos() -> tuple[dict, dict]:
    """Build a public-reveal D1 export matching live GL27 rules and original D1 typos."""
    season = copy.deepcopy(glcore.load_json(glcore.SEASONS / "GL27" / "season.json"))
    picks = copy.deepcopy(glcore.load_json(glcore.SEASONS / "GL27" / "picks.json"))
    # Restore original D1 values (before Robert's 2026-12-12 year correction).
    picks["pablo"]["mlb_opening"] = "2026-05-07"
    picks["robert"]["mlb_opening"] = "2026-06-10"

    # D1 holds pre-amendment settles text for ryder_cup and bitcoin (covered by rule_amendments).
    d1_questions = copy.deepcopy(season["categories"])
    amend_by_qid = {a["question_id"]: a for a in season.get("rule_amendments") or []}
    for q in d1_questions:
        if q["id"] in amend_by_qid and amend_by_qid[q["id"]]["field"] == "settles":
            q["settles"] = amend_by_qid[q["id"]]["d1_value"]

    export = {
        "export_type": "d1_scoring_input",
        "export_mode": "public-reveal",
        "public_export_allowed": True,
        "exported_at": "2026-12-13T18:00:00Z",
        "effective_set_sha256": "b" * 64,
        "competition": {
            "id": "GL27",
            "year": season["year"],
            "title": season["title"],
            "status": "revealed",
            "lifecycle_state": "revealed",
            "picks_close": season["picks_close"],
            "reveals_at": season["reveals_at"],
            "settlement_date": season["settlement_date"],
            "players": list(season["players"]),
        },
        "participants": [{"id": p, "display_name": p.title()} for p in season["players"]],
        "questions": d1_questions,
        "picks": picks,
        "withdrawn_slots": [],
        "coverage": {"expected": 207, "present": 207},
    }
    return season, export


class PickCorrectionsTests(unittest.TestCase):
    def test_checked_in_repository_passes_and_protects_gl27_mlb_corrections(self):
        entries, problems = pc.check_repository(glcore.ROOT)
        self.assertEqual(problems, [])
        self.assertGreaterEqual(entries, 2)
        gl27 = glcore.load_json(glcore.SEASONS / "GL27" / "season.json")
        gl27_picks = glcore.load_json(glcore.SEASONS / "GL27" / "picks.json")
        by_player = {c["participant_id"]: c for c in gl27["pick_corrections"]}
        self.assertEqual(set(by_player), {"pablo", "robert"})
        self.assertEqual(by_player["pablo"]["original_value"], "2026-05-07")
        self.assertEqual(by_player["pablo"]["corrected_value"], "2027-05-07")
        self.assertEqual(by_player["robert"]["original_value"], "2026-06-10")
        self.assertEqual(by_player["robert"]["corrected_value"], "2027-06-10")
        self.assertEqual(gl27_picks["pablo"]["mlb_opening"], "2027-05-07")
        self.assertEqual(gl27_picks["robert"]["mlb_opening"], "2027-06-10")

    def test_gl27_d1_reexport_and_publish_reveal_carry_approved_mlb_corrections(self):
        season, d1_export = _gl27_d1_export_with_original_typos()
        results = glcore.load_json(glcore.SEASONS / "GL27" / "results.json")
        prices = glcore.load_json(glcore.SEASONS / "GL27" / "prices.json")

        # 1. D1 scoring bridge carries both approved corrections while D1 export retains 2026 values.
        bridged = bridge.run_bridge(
            d1_export,
            season_config=season,
            results_override=results,
            prices_override=prices,
            as_of=NOW,
            root=glcore.ROOT,
        )
        self.assertEqual(d1_export["picks"]["pablo"]["mlb_opening"], "2026-05-07")
        self.assertEqual(d1_export["picks"]["robert"]["mlb_opening"], "2026-06-10")
        revealed = bridged["phase4_export"]["competitions"][0]["revealed_predictions"]
        self.assertEqual(revealed["pablo"]["mlb_opening"], "2027-05-07")
        self.assertEqual(revealed["robert"]["mlb_opening"], "2027-06-10")
        mlb_cat = next(c for c in bridged["site_payload"]["categories"] if c["id"] == "mlb_opening")
        self.assertEqual(mlb_cat["picks"]["pablo"], "2027-05-07")
        self.assertEqual(mlb_cat["picks"]["robert"], "2027-06-10")
        applied = bridged["scoring_provenance"]["pick_corrections_applied"]
        self.assertEqual(
            [(a["participant_id"], a["question_id"]) for a in applied],
            [("pablo", "mlb_opening"), ("robert", "mlb_opening")],
        )

        # 2. Re-running publish_reveal preserves both corrections and passes three-way parity.
        prepared = publish_reveal.prepare_reveal(
            glcore.ROOT,
            "GL27",
            d1_export,
            approved_by="Robert",
            approved_at=dt.datetime(2026, 12, 9, 5, 44, tzinfo=dt.timezone.utc),
            now=NOW,
        )
        self.assertEqual(prepared["picks"]["pablo"]["mlb_opening"], "2027-05-07")
        self.assertEqual(prepared["picks"]["robert"]["mlb_opening"], "2027-06-10")
        self.assertEqual(prepared["picks"], glcore.load_json(glcore.SEASONS / "GL27" / "picks.json"))
        parity = publish_reveal.verify_staged(glcore.ROOT, "GL27", prepared, NOW)
        self.assertEqual(parity["categories"], 23)
        self.assertEqual(parity["players"], 9)

    def test_prereveal_pick_corrections_fail_closed_without_leaking_values(self):
        prereveal = _synthetic_season(status="picks_open", with_correction=True)
        valid, problems = pc.validate_pick_corrections(
            prereveal, now=dt.datetime(2098, 12, 13, 18, 0, tzinfo=dt.timezone.utc)
        )
        self.assertEqual(valid, [])
        self.assertTrue(problems)
        for msg in problems:
            self.assertNotIn(SECRET_ORIG, msg)
            self.assertNotIn(SECRET_FIX, msg)

        # Publication checker also rejects pre-reveal season.pick_corrections in site payloads.
        leaks = check_publication._season_exposes_predictions({"season": prereveal, "categories": []})
        self.assertIn("season.pick_corrections", leaks)

    def test_validation_rejects_malformed_duplicate_early_or_equal_entries(self):
        now = dt.datetime(2098, 12, 13, 18, 0, tzinfo=dt.timezone.utc)
        base = _synthetic_season("revealed", with_correction=True)
        self.assertEqual(pc.validate_pick_corrections(base, now=now)[1], [])

        # Non-list
        bad_type = copy.deepcopy(base)
        bad_type["pick_corrections"] = {"al": SECRET_FIX}
        self.assertTrue(pc.validate_pick_corrections(bad_type, now=now)[1])

        # Equal original and corrected
        equal = copy.deepcopy(base)
        equal["pick_corrections"][0]["corrected_value"] = SECRET_ORIG
        errs = pc.validate_pick_corrections(equal, now=now)[1]
        self.assertTrue(any("equal" in e for e in errs))

        # Pre-cutoff approval
        early = copy.deepcopy(base)
        early["pick_corrections"][0]["approved_at"] = "2098-12-08T00:00:00Z"
        errs = pc.validate_pick_corrections(early, now=now)[1]
        self.assertTrue(any("precedes picks_close" in e for e in errs))

        # Duplicate slot
        dup = copy.deepcopy(base)
        dup["pick_corrections"].append(copy.deepcopy(dup["pick_corrections"][0]))
        errs = pc.validate_pick_corrections(dup, now=now)[1]
        self.assertTrue(any("duplicate" in e for e in errs))

        # Invalid corrected date
        bad_date = copy.deepcopy(base)
        bad_date["pick_corrections"][0]["corrected_value"] = "not-a-date"
        errs = pc.validate_pick_corrections(bad_date, now=now)[1]
        self.assertTrue(any("does not parse" in e for e in errs))

        # Unknown player / category and missing original_value
        missing = copy.deepcopy(base)
        missing["pick_corrections"][0].update(participant_id="ghost", question_id="nope", original_value="")
        errs = pc.validate_pick_corrections(missing, now=now)[1]
        self.assertTrue(any("participant_id" in e for e in errs))
        self.assertTrue(any("question_id" in e for e in errs))
        self.assertTrue(any("original_value" in e for e in errs))
        for msg in errs:
            self.assertNotIn(SECRET_ORIG, msg)
            self.assertNotIn(SECRET_FIX, msg)

    def test_bridge_fails_closed_on_mismatched_missing_or_withdrawn_d1_pick(self):
        now = dt.datetime(2098, 12, 13, 18, 0, tzinfo=dt.timezone.utc)
        season = _synthetic_season("revealed", with_correction=True)
        good_picks = {
            "al": {"mlb_opening": SECRET_ORIG, "coin": "Heads"},
            "bo": {"mlb_opening": "2099-04-01", "coin": "Tails"},
        }

        # Happy path: exact original_value match succeeds.
        bridged = bridge.run_bridge(
            _synthetic_d1_export(season, good_picks),
            season_config=season,
            as_of=now,
            root=glcore.ROOT,
        )
        self.assertEqual(
            bridged["phase4_export"]["competitions"][0]["revealed_predictions"]["al"]["mlb_opening"],
            SECRET_FIX,
        )

        # Mismatched D1 value fails closed without printing pick values.
        mismatched = copy.deepcopy(good_picks)
        mismatched["al"]["mlb_opening"] = "2098-05-08"
        with self.assertRaises(pal.IntegrityError) as ctx:
            bridge.run_bridge(
                _synthetic_d1_export(season, mismatched),
                season_config=season,
                as_of=now,
                root=glcore.ROOT,
            )
        self.assertIn("does not match recorded original_value", str(ctx.exception))
        self.assertNotIn(SECRET_ORIG, str(ctx.exception))
        self.assertNotIn(SECRET_FIX, str(ctx.exception))

        # Missing D1 pick fails closed (cannot fabricate a pick).
        missing = copy.deepcopy(good_picks)
        missing["al"]["mlb_opening"] = None
        with self.assertRaises(pal.IntegrityError) as ctx:
            bridge.run_bridge(
                _synthetic_d1_export(season, missing),
                season_config=season,
                as_of=now,
                root=glcore.ROOT,
            )
        self.assertIn("no original D1 pick present", str(ctx.exception))

        # Withdrawn D1 slot fails closed (cannot resurrect a withdrawn pick).
        with self.assertRaises(pal.IntegrityError) as ctx:
            bridge.run_bridge(
                _synthetic_d1_export(
                    season,
                    missing,
                    withdrawn_slots=[{"participant_id": "al", "question_id": "mlb_opening"}],
                ),
                season_config=season,
                as_of=now,
                root=glcore.ROOT,
            )
        self.assertIn("withdrawn", str(ctx.exception))

    def test_repository_check_detects_reverted_picks_json_without_leaking_values(self):
        season = _synthetic_season("revealed", with_correction=True)
        season["reveals_at"] = "2026-12-09T05:44:00Z"
        season["picks_close"] = "2026-12-09T00:00:00-05:00"
        season["reveal_authorization"]["approved_at"] = "2026-12-09T05:44:00Z"
        season["pick_corrections"][0]["approved_at"] = "2026-12-12T00:00:00Z"

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sdir = root / "seasons" / "GL99"
            sdir.mkdir(parents=True)
            (sdir / "season.json").write_text(json.dumps(season), encoding="utf-8")
            # Reverted picks.json still holding original value must fail.
            (sdir / "picks.json").write_text(
                json.dumps({"al": {"mlb_opening": SECRET_ORIG, "coin": "Heads"}, "bo": {"mlb_opening": "2099-04-01", "coin": "Tails"}}),
                encoding="utf-8",
            )
            _, problems = pc.check_repository(root)
            self.assertEqual(len(problems), 1)
            self.assertIn("al.mlb_opening", problems[0])
            self.assertNotIn(SECRET_ORIG, problems[0])
            self.assertNotIn(SECRET_FIX, problems[0])

            # Corrected picks.json passes.
            (sdir / "picks.json").write_text(
                json.dumps({"al": {"mlb_opening": SECRET_FIX, "coin": "Heads"}, "bo": {"mlb_opening": "2099-04-01", "coin": "Tails"}}),
                encoding="utf-8",
            )
            entries, problems = pc.check_repository(root)
            self.assertEqual(entries, 1)
            self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
