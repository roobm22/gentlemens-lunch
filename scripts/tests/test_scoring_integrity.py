"""Scoring integrity checks on synthetic data (no private files needed).

Run: python3 -m unittest discover -s scripts/tests -p "test_scoring_integrity.py" -v

Covers unit-aware numeric canonicalization (GL27 fed_rate), result validation, cancelled and
postponed questions in the shared scorer (site build vs archive parity), Unicode/alias matching
with question-scoped aliases, and the commissioner review flags in the build report.
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _fixtures import certify  # noqa: E402
import build  # noqa: E402
import glcore  # noqa: E402
import public_archive_lib as pal  # noqa: E402

FED = {"id": "fed_rate", "type": "closest", "points": [5, 3, 1], "unit": "rate"}


def _synthetic_season() -> tuple[dict, dict, dict, dict]:
    season = {
        "id": "GLX", "year": 2027, "title": "Synthetic", "status": "live",
        "players": ["a", "b", "c"],
        "categories": [
            {"id": "cup", "type": "winner_runnerup", "points": [5, 3]},
            {"id": "flip", "type": "exact", "points": 1, "choices": ["Heads", "Tails"]},
            {"id": "spx", "type": "closest", "points": [5, 3, 1], "unit": "index",
             "live": {"kind": "price", "symbol": "^GSPC"}},
            {"id": "oil", "type": "closest", "points": [5, 3, 1], "unit": "usd",
             "live": {"kind": "price", "symbol": "CL=F"}},
            {"id": "btc", "type": "closest", "points": [5, 3, 1], "unit": "usd",
             "live": {"kind": "price", "symbol": "BTC-USD"}},
            {"id": "gone", "type": "closest", "points": [5, 3, 1], "unit": "usd", "cancelled": True,
             "live": {"kind": "price", "symbol": "GC=F"}},
            dict(FED),
        ],
    }
    picks = {
        "a": {"cup": "Ludvig Åberg", "flip": "heads", "spx": 7400, "oil": 80, "btc": 90000, "gone": 3000,
              "fed_rate": "4.00%"},
        "b": {"cup": "Aberg", "flip": "Tails", "spx": 7000, "oil": 60, "btc": 70000, "gone": 3500,
              "fed_rate": 3.75},
        "c": {"cup": "Scottie Scheffler", "flip": "Heads", "spx": 7600, "oil": 70, "btc": 100000, "gone": 4000,
              "fed_rate": "4.5"},
    }
    results = {
        "cup": {"status": "final", "winner": "Ludvig Aberg", "runner_up": "Scottie Scheffler"},
        "flip": {"status": "final", "answer": "Heads"},
        "oil": {"status": "cancelled", "note": "synthetic cancellation"},
        "btc": {"status": "postponed", "note": "synthetic postponement"},
        "fed_rate": {"status": "final", "value": "4.00%"},
    }
    prices = {"latest": {"^GSPC": 7390.0, "CL=F": 79.0, "BTC-USD": 95000.0, "GC=F": 3600.0}}
    return season, picks, certify(results), prices


class RateUnitTests(unittest.TestCase):
    def test_rate_spellings_are_percentage_points(self):
        for raw in ("4.00%", "4.00", 4, "4%", 4.0, " 4 % "):
            self.assertEqual(glcore.closest_number(raw, "rate"), 4.0, raw)
        self.assertIsNone(glcore.closest_number("four", "rate"))
        self.assertIsNone(glcore.closest_number(True, "rate"))

    def test_percent_result_and_numeric_result_award_the_same(self):
        picks = {"a": {"fed_rate": 4.0}, "b": {"fed_rate": "3.75%"}, "c": {"fed_rate": "4.5"}}
        by_string = glcore.score_category(FED, list(picks), picks, {"status": "final", "value": "4.00%"}, None)
        by_number = glcore.score_category(FED, list(picks), picks, {"status": "final", "value": 4.0}, None)
        self.assertEqual(by_string["points"], {"a": 5, "b": 3, "c": 1})
        self.assertEqual(by_string["points"], by_number["points"])
        self.assertEqual(by_string["result"], {"value": 4.0})

    def test_invalid_rate_results_fail_loudly(self):
        picks = {"a": {"fed_rate": 4.0}}
        for bad in ("abc", 0.04, "0.0400", 40, "-1%"):
            with self.subTest(bad=bad), self.assertRaises(glcore.ResultValidationError):
                glcore.score_category(FED, ["a"], picks, {"status": "final", "value": bad}, None)
        # zero is a legitimate rate
        glcore.score_category(FED, ["a"], picks, {"status": "final", "value": 0}, None)

    def test_explicit_percent_results_are_percentage_points(self):
        picks = {"a": {"fed_rate": 0.05}, "b": {"fed_rate": "0.25%"}}
        scored = glcore.score_category(FED, ["a", "b"], picks, {"status": "final", "value": "0.05%"}, None)
        self.assertEqual(scored["result"], {"value": 0.05})
        self.assertEqual(scored["points"], {"a": 5, "b": 3})
        # a bare small number is still refused as a likely fraction
        with self.assertRaises(glcore.ResultValidationError):
            glcore.score_category(FED, ["a"], picks, {"status": "final", "value": "0.05"}, None)

    def test_full_width_rate_spellings(self):
        for raw in ("４.００％", "4.00％", "４％", "4.00﹪"):
            self.assertEqual(glcore.closest_number(raw, "rate"), 4.0, raw)
        scored = glcore.score_category(FED, ["a"], {"a": {"fed_rate": "4.00%"}},
                                       {"status": "final", "value": "４.００％"}, None)
        self.assertEqual(scored["result"], {"value": 4.0})
        self.assertAlmostEqual(glcore.closest_number("46％", "pct"), 0.46)

    def test_pct_unit_keeps_fraction_semantics(self):
        self.assertAlmostEqual(glcore.closest_number("46%", "pct"), 0.46)
        self.assertEqual(glcore.closest_number(0.46, "pct"), 0.46)
        cat = {"id": "approval", "type": "closest", "points": [5, 3, 1], "unit": "pct"}
        with self.assertRaises(glcore.ResultValidationError):
            glcore.score_category(cat, ["a"], {"a": {"approval": 0.45}}, {"status": "final", "value": 46}, None)

    def test_unparseable_result_does_not_fall_back_to_live_price(self):
        cat = {"id": "spx", "type": "closest", "points": [5, 3, 1], "unit": "index",
               "live": {"kind": "price", "symbol": "^GSPC"}}
        with self.assertRaises(glcore.ResultValidationError):
            glcore.score_category(cat, ["a"], {"a": {"spx": 7000}}, {"status": "live", "value": "n/a"},
                                  {"latest": {"^GSPC": 7000.0}})

    def test_checked_in_seasons_validate(self):
        for sid in glcore.load_json(glcore.SEASONS / "index.json")["seasons"]:
            glcore.score_season(sid)  # raises ResultValidationError on a malformed result


class CancelledAndParityTests(unittest.TestCase):
    def test_cancelled_and_postponed_never_score_interim_prices(self):
        season, picks, results, prices = _synthetic_season()
        scored = glcore.score_season_data(season, picks, results, prices)
        cats = {c["id"]: c for c in scored["categories"]}
        for cid, status in (("oil", "cancelled"), ("btc", "postponed"), ("gone", "cancelled")):
            self.assertEqual(cats[cid]["status"], status)
            self.assertEqual(set(cats[cid]["points_awarded"].values()), {0}, cid)
        self.assertEqual(cats["spx"]["status"], "live")
        self.assertEqual(cats["spx"]["points_awarded"]["a"], 5)

    def test_site_build_scorer_matches_archive_scorer(self):
        season, picks, results, prices = _synthetic_season()
        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td) / "GLX"
            sdir.mkdir()
            for name, data in (("season", season), ("picks", picks), ("results", results), ("prices", prices)):
                (sdir / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
            with mock.patch.object(glcore, "SEASONS", Path(td)):
                site = glcore.score_season("GLX")
        archive = pal.score_season_from_inputs(copy.deepcopy(season), picks, results, prices)
        for key in ("categories", "current", "projected", "standings_current", "standings_projected",
                    "champions", "tiebreak", "tiebreak_projected"):
            self.assertEqual(site[key], archive[key], key)
        self.assertEqual(site["projected"], {"a": 16, "b": 9, "c": 8})
        self.assertEqual(site["current"], {"a": 11, "b": 8, "c": 5})


class MatchingTests(unittest.TestCase):
    def test_unicode_accent_case_space_and_quote_equivalence(self):
        self.assertTrue(glcore.same("Ludvig Åberg", "ludvig  aberg"))
        self.assertTrue(glcore.same("Jiří Lehečka", "Jiri Lehecka"))
        self.assertTrue(glcore.same("Ja’Marr Chase", "Ja'Marr Chase"))
        self.assertTrue(glcore.same("Auger–Aliassime", "Auger-Aliassime"))
        self.assertTrue(glcore.same("ＯＫＣ", "OKC"))  # full-width letters
        self.assertTrue(glcore.same("Ludvig\u3000Aberg", "Ludvig Aberg"))  # ideographic space

    def test_compatibility_characters_are_not_folded_into_other_answers(self):
        for a, b in (("10²", "102"), ("½", "1/2"), ("Ⅳ", "IV"), ("x₂", "x2")):
            self.assertFalse(glcore.same(a, b), (a, b))
            self.assertNotEqual(glcore.match_key(a), glcore.match_key(b), (a, b))

    def test_materially_different_answers_never_match(self):
        for a, b in (("Michigan", "Michigan State"), ("Ohio State", "Ohio"), ("USA", "Europe"),
                     ("Texas Rangers", "New York Rangers"), ("Heads", "Tails")):
            self.assertFalse(glcore.same(a, b), (a, b))

    def test_global_alias_conflicts_are_rejected(self):
        with self.assertRaises(glcore.AliasConflictError):
            glcore.build_alias_map({"Real Madrid": ["Real"], "Real Sociedad": ["Real"]})
        with self.assertRaises(glcore.AliasConflictError):
            glcore.build_alias_map({"Ludvig Aberg": [], "Ludvig Åberg": []})
        with self.assertRaises(glcore.AliasConflictError):
            glcore.build_alias_map({"Inter Milan": ["Inter"], "Inter": []})
        glcore.build_alias_map(glcore.load_json(glcore.ROOT / "aliases.json"))  # checked-in file is clean

    def test_category_aliases_are_scoped_and_checked(self):
        cat = {"id": "laliga", "type": "winner_runnerup", "points": [5, 3],
               "aliases": {"Real Sociedad": ["Real", "La Real"]}}
        self.assertTrue(glcore.same("Real", "Real Sociedad", cat))
        self.assertFalse(glcore.same("Real", "Real Madrid", cat))
        self.assertTrue(glcore.same("Real", "Real Madrid"))  # the global alias still applies elsewhere
        with self.assertRaises(glcore.AliasConflictError):
            glcore.category_aliases({"id": "bad", "aliases": {"A": ["x"], "B": ["X"]}})

    def test_raw_picks_are_preserved_in_scored_output(self):
        season, picks, results, prices = _synthetic_season()
        scored = glcore.score_season_data(season, picks, results, prices)
        cup = next(c for c in scored["categories"] if c["id"] == "cup")
        self.assertEqual(cup["picks"], {"a": "Ludvig Åberg", "b": "Aberg", "c": "Scottie Scheffler"})
        self.assertEqual(cup["points_awarded"], {"a": 5, "b": 5, "c": 3})

    def test_scoped_aliases_survive_archive_sanitizing(self):
        cats = pal.sanitize_categories([{
            "id": "x", "type": "exact", "points": 1, "aliases": {"A": ["a1"]},
            "tie_winner": "A", "interim_answer": "No", "fixed_probability": 0.5,
        }])
        self.assertEqual(cats[0]["aliases"], {"A": ["a1"]})
        self.assertEqual(cats[0]["tie_winner"], "A")
        self.assertEqual(cats[0]["interim_answer"], "No")
        self.assertEqual(cats[0]["fixed_probability"], 0.5)

    def test_ryder_cup_tie_settles_as_europe(self):
        gl27 = glcore.load_json(glcore.SEASONS / "GL27" / "season.json")
        rc = next(c for c in gl27["categories"] if c["id"] == "ryder_cup")
        self.assertEqual(rc["tie_winner"], "Europe")
        picks = {"a": {"ryder_cup": "Europe"}, "b": {"ryder_cup": "USA"}}
        for recorded in ("Tie", "tie", "Draw"):
            with self.subTest(recorded=recorded):
                scored = glcore.score_category(rc, ["a", "b"], picks, {"status": "final", "answer": recorded}, None)
                self.assertEqual(scored["points"], {"a": 3, "b": 0})
                self.assertEqual(scored["result"], {"answer": recorded})
        usa_win = glcore.score_category(rc, ["a", "b"], picks, {"status": "final", "answer": "USA"}, None)
        self.assertEqual(usa_win["points"], {"a": 0, "b": 3})


class ReviewFlagTests(unittest.TestCase):
    def _scored(self, picks: dict, results: dict) -> dict:
        season, _, _, prices = _synthetic_season()
        return glcore.score_season_data(season, picks, results, prices)

    def test_flags_off_list_and_near_miss_picks_only(self):
        picks = {
            "a": {"cup": "Ludvig Abberg", "flip": "Heds"},  # near miss / not a choice
            "b": {"cup": "Rory McIlroy", "flip": "Tails"},   # known alias, valid choice: no flag
            "c": {"cup": "Tommy Fleetwood", "flip": "Heads"},  # plainly different answer: no flag
        }
        results = {"cup": {"status": "final", "winner": "Ludvig Aberg", "runner_up": "Scottie Scheffler"},
                   "flip": {"status": "final", "answer": "Heads"}}
        results = certify(results)
        flags = build.flags_for(self._scored(picks, results), {})
        review = [f for f in flags if "Robert to rule" in f]
        self.assertEqual(len(review), 2, flags)
        self.assertTrue(any("cup" in f and "Ludvig Abberg" in f for f in review))
        self.assertTrue(any("flip" in f and "Heds" in f for f in review))
        scored = self._scored(picks, results)
        cup = next(c for c in scored["categories"] if c["id"] == "cup")
        self.assertEqual(cup["points_awarded"]["a"], 0)  # never awarded without a ruling

    def test_pending_questions_are_not_flagged(self):
        flags = build.flags_for(self._scored({"a": {"flip": "Heds"}}, {}), {})
        self.assertFalse(any("Robert to rule" in f for f in flags), flags)

    def test_checked_in_final_seasons_have_no_review_flags(self):
        for sid in ("GL23", "GL24", "GL25", "GL26"):
            flags = build.flags_for(glcore.score_season(sid), {})
            self.assertFalse([f for f in flags if "Robert to rule" in f], sid)


class CollegePickLabelTests(unittest.TestCase):
    def test_college_labels_canonicalize_append_mascot_and_apply_override(self):
        nicknames, overrides = build.load_college_display_config("GL27")
        self.assertIn(glcore.match_key("Georgia"), nicknames)
        self.assertEqual(overrides.get(glcore.match_key("Miami (FL)")), "Miami Hurricanes")

        cfp = {"id": "cfp", "type": "winner_runnerup"}
        mm = {"id": "march_madness", "type": "winner_runnerup"}
        cases = [
            (cfp, "Georgia", "Georgia Bulldogs"),
            (cfp, "Georgia Bulldogs", "Georgia Bulldogs"),
            (cfp, "Texas", "Texas Longhorns"),
            (cfp, "Miami (FL)", "Miami Hurricanes"),
            (cfp, "Miami Hurricanes", "Miami Hurricanes"),
            (cfp, "miami hurricanes", "Miami Hurricanes"),
            (cfp, "Miami (OH)", "Miami (OH) RedHawks"),
            (mm, "Illinois", "Illinois Fighting Illini"),
            (mm, "Illinois Fighting Illini", "Illinois Fighting Illini"),
            (mm, "Houston", "Houston Cougars"),
            (mm, "Houston Cougars", "Houston Cougars"),
            (mm, "Duke", "Duke Blue Devils"),
            (mm, "duke", "Duke Blue Devils"),
            (cfp, "Write-In State", "Write-In State"),
        ]
        for cat, raw, expected in cases:
            with self.subTest(cat=cat["id"], raw=raw):
                self.assertEqual(build.college_display_label(raw, cat, nicknames, overrides), expected)

    def test_add_pick_labels_covers_picks_results_and_candidates_for_college_only(self):
        scored = {
            "categories": [
                {
                    "id": "cfp",
                    "type": "winner_runnerup",
                    "picks": {"bob": "Georgia", "tony": "Texas", "mike": "Miami Hurricanes", "other": "Write-In U"},
                    "result": {"winner": "Miami (FL)", "runner_up": "Ohio State"},
                    "event": {"candidate": {"winner": "Indiana", "runner_up": ["Georgia", "Oregon"]}},
                },
                {
                    "id": "march_madness",
                    "type": "winner_runnerup",
                    "picks": {"robert": "Illinois", "mike": "Illinois Fighting Illini", "bob": "Duke", "max": "Houston"},
                    "result": {"winner": None, "runner_up": None},
                },
                {
                    "id": "super_bowl",
                    "type": "winner_runnerup",
                    "picks": {"bob": "San Francisco 49ers"},
                    "result": {"winner": "San Francisco 49ers", "runner_up": "Buffalo Bills"},
                },
            ]
        }
        original_picks = copy.deepcopy([c["picks"] for c in scored["categories"]])
        build.add_pick_labels("GL27", scored)

        by_id = {c["id"]: c for c in scored["categories"]}
        self.assertEqual(by_id["cfp"]["pick_labels"], {
            "Georgia": "Georgia Bulldogs",
            "Indiana": "Indiana Hoosiers",
            "Miami (FL)": "Miami Hurricanes",
            "Miami Hurricanes": "Miami Hurricanes",
            "Ohio State": "Ohio State Buckeyes",
            "Oregon": "Oregon Ducks",
            "Texas": "Texas Longhorns",
            "Write-In U": "Write-In U",
        })
        self.assertEqual(by_id["march_madness"]["pick_labels"], {
            "Duke": "Duke Blue Devils",
            "Houston": "Houston Cougars",
            "Illinois": "Illinois Fighting Illini",
            "Illinois Fighting Illini": "Illinois Fighting Illini",
        })
        self.assertNotIn("pick_labels", by_id["super_bowl"])
        # Raw saved picks must never be mutated
        self.assertEqual([c["picks"] for c in scored["categories"]], original_picks)

    def test_gl27_built_labels_unify_mike_and_leave_saved_picks_and_history_unchanged(self):
        gl27 = glcore.load_json(glcore.ROOT / "site" / "data" / "GL27.json")
        saved_picks = glcore.load_json(glcore.SEASONS / "GL27" / "picks.json")
        by_id = {c["id"]: c for c in gl27["categories"]}

        labeled_ids = {c["id"] for c in gl27["categories"] if "pick_labels" in c}
        self.assertEqual(labeled_ids, {"cfp", "march_madness"})

        cfp = by_id["cfp"]
        self.assertEqual(cfp["picks"]["mike"], saved_picks["mike"]["cfp"])
        self.assertEqual(cfp["pick_labels"][cfp["picks"]["mike"]], "Miami Hurricanes")
        self.assertEqual(cfp["pick_labels"][cfp["picks"]["robert"]], "Georgia Bulldogs")
        self.assertEqual(cfp["pick_labels"][cfp["picks"]["tony"]], "Texas Longhorns")

        mm = by_id["march_madness"]
        self.assertEqual(mm["picks"]["mike"], saved_picks["mike"]["march_madness"])
        self.assertEqual(
            mm["pick_labels"][mm["picks"]["mike"]],
            mm["pick_labels"][mm["picks"]["robert"]],
        )
        self.assertEqual(mm["pick_labels"][mm["picks"]["mike"]], "Illinois Fighting Illini")
        self.assertEqual(mm["pick_labels"][mm["picks"]["jack"]], "Houston Cougars")
        self.assertEqual(mm["pick_labels"][mm["picks"]["bob"]], "Duke Blue Devils")

        gl26 = glcore.load_json(glcore.ROOT / "site" / "data" / "GL26.json")
        self.assertFalse(any("pick_labels" in c for c in gl26["categories"]))


if __name__ == "__main__":
    unittest.main()
