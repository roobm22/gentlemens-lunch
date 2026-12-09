"""The market mapping validator (scripts/market_map.py).

  python3 -m unittest discover -s scripts/tests -p "test_market_map.py" -v

Rejections use a synthetic season. Only TestGL27Draft reads the repository (season.json and
the draft mapping, never picks). No network.
"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _probability_fixtures import TEAMS, category, entry, mapping, market_id, rows, season  # noqa: E402
import glcore  # noqa: E402
import market_map  # noqa: E402


class MapCase(unittest.TestCase):
    def setUp(self):
        self.season = season()
        self.map = mapping(self.season)
        self.cup = self.map["questions"]["cup"]

    def problems(self):
        return market_map.validate(self.map, self.season)

    def assertRejected(self, text, state, question="cup", tier=None):
        found = self.problems()
        self.assertTrue(any(text in p.message and p.state == state and p.question == question
                            and (tier is None or p.tier == tier) for p in found),
                        f"expected {question}/{tier} {state} '{text}' in {found}")


class TestValidation(MapCase):
    def test_synthetic_mapping_is_valid(self):
        self.assertEqual(self.problems(), [])

    def test_two_conference_sources_are_valid(self):
        event = self.cup["event"]
        self.cup["runner_up"]["sources"] = [
            {"outcome": "wins_conference", "event": event, "markets": rows("EAST", TEAMS[:2])},
            {"outcome": "wins_conference", "event": event, "markets": rows("WEST", TEAMS[2:])}]
        self.assertEqual(self.problems(), [])
        self.cup["runner_up"]["sources"].pop()
        self.assertRejected("two 'wins_conference' sets", "incompatible_definition", tier="runner_up")

    def test_final_four_and_knockout_rounds_runner_up_are_valid(self):
        event = self.cup["event"]
        self.cup["runner_up"]["sources"] = [
            {"outcome": "reaches_final_four", "event": event, "markets": rows("F4", TEAMS)}]
        self.assertEqual(self.problems(), [])
        self.cup["runner_up"] = {"rule": "loses_final", "method": "knockout_rounds", "rounds": 4, "note": "4-round model"}
        self.assertEqual(self.problems(), [])
        self.cup["runner_up"]["rounds"] = 1
        self.assertRejected("integer 'rounds' of 2 or more", "incompatible_definition", tier="runner_up")

    def test_equal_to_win_runner_up_validation(self):
        self.cup["runner_up"] = {
            "rule": "second_place_with_ties", "method": "equal_to_win",
            "note": "runner-up estimated from winner odds",
        }
        self.assertEqual(self.problems(), [])
        self.cup["runner_up"]["rule"] = "loses_final"
        self.assertRejected("requires rule 'second_place_with_ties'", "incompatible_definition", tier="runner_up")
        self.cup["runner_up"] = {"rule": "second_place_with_ties", "method": "equal_to_win", "rounds": 4}
        self.assertRejected("unknown runner_up field(s)", "incompatible_definition", tier="runner_up")

    def test_folds_into_on_exact_answer_tier(self):
        self.map["questions"]["prop"]["answer"]["markets"].append(
            {"answer": "Tie", "market_id": "SYN-PROP-TIE", "folds_into": "Yes"})
        self.assertEqual(self.problems(), [])
        self.map["questions"]["prop"]["answer"]["markets"][-1]["folds_into"] = "Maybe"
        self.assertRejected("not a primary mapped answer", "incompatible_definition", question="prop", tier="answer")

    def test_unmapped_choice(self):
        self.cup["winner"]["markets"].pop()
        self.assertRejected("unmapped choices: Dogs", "missing_market", tier="winner")

    def test_market_mapped_twice(self):
        self.cup["winner"]["markets"][1]["market_id"] = market_id("WIN", "Ants")
        self.assertRejected("is mapped twice", "ambiguous_mapping", tier="winner")
        self.setUp()
        self.map["questions"]["prop"]["answer"]["markets"][0]["market_id"] = market_id("WIN", "Ants")
        self.assertRejected("is mapped twice", "ambiguous_mapping", question="prop")
        self.assertRejected("is mapped twice", "ambiguous_mapping")

    def test_choice_mapped_to_two_markets(self):
        self.cup["winner"]["markets"].append({"answer": "ANTS", "market_id": "SYN-OTHER"})
        self.assertRejected("is mapped to two markets", "ambiguous_mapping", tier="winner")

    def test_answer_outside_the_choices(self):
        self.cup["winner"]["markets"].append({"answer": "Eels", "market_id": "SYN-EELS"})
        self.assertRejected("is not one of the question's choices", "ambiguous_mapping")

    def test_wrong_season(self):
        self.map["season"] = "GL98"
        self.assertRejected("season is 'GL98'", "incompatible_definition", question=None)

    def test_wrong_event_year(self):
        for node in (self.cup, self.cup["winner"], self.cup["runner_up"]["sources"][0]):
            node["event"] = {"id": "synthetic-cup", "year": 2026}
        self.assertRejected("event year 2026 differs", "incompatible_definition")

    def test_settlement_wording_must_match_exactly(self):
        self.season["categories"][0]["settles"] += " Ties count."
        self.assertRejected("differs from the question's settlement wording", "incompatible_definition")

    def test_definition_fields_are_explicit(self):
        self.cup["winner"]["outcome"] = "wins_division"
        self.assertRejected("outcome must be 'wins_event'", "incompatible_definition", tier="winner")
        self.setUp()
        self.cup["runner_up"]["rule"] = "second_place_with_ties"
        self.assertRejected("only the 'loses_final' rule", "incompatible_definition", tier="runner_up")
        self.setUp()
        self.cup["runner_up"]["sources"][0]["outcome"] = "reaches_semifinal"
        self.assertRejected("sources must be", "incompatible_definition", tier="runner_up")

    def test_malformed_shapes_are_reported_not_raised(self):
        self.cup["runner_up"]["sources"] = [{"outcome": ["reaches_final"]}]
        self.assertRejected("sources must be", "incompatible_definition", tier="runner_up")
        self.map["questions"] = ["cup"]
        self.assertRejected("expected an object with 'questions'", "incompatible_definition", question=None)

    def test_runner_up_event_must_match_the_winner_event(self):
        self.cup["runner_up"]["sources"][0]["event"] = {"id": "synthetic-other-cup", "year": 2027}
        self.assertRejected("its event differs", "incompatible_definition", tier="runner_up")

    def test_runner_up_must_cover_the_winner_outcomes(self):
        self.cup["runner_up"]["sources"][0]["markets"].pop()
        self.assertRejected("1 missing", "incompatible_definition", tier="runner_up")

    def test_coverage_classes(self):
        self.map["questions"]["cup"] = {"coverage": "blocked", "verified": False, "reason": "Synthetic."}
        self.assertEqual(self.problems(), [])
        self.map["questions"]["cup"]["verified"] = True
        self.assertRejected("carries no markets", "incompatible_definition")
        self.map["questions"]["cup"] = {"coverage": "excluded", "verified": False}
        self.assertRejected("explain why", "incompatible_definition")
        self.map["questions"]["cup"] = {"coverage": "full", "verified": True}
        self.assertRejected("verified without any markets", "incompatible_definition")
        self.map["questions"]["cup"] = entry(self.season["categories"][0], "winner_only")
        self.assertEqual(self.problems(), [])

    def test_unsupported_question_type_and_unknown_question(self):
        self.season["categories"].append(category("price", "closest", [5, 3, 1]))
        self.map["questions"]["price"] = {"coverage": "full", "verified": False}
        self.assertRejected("no expected-points rule", "incompatible_definition", question="price")
        self.map["questions"]["nothing"] = {"coverage": "full", "verified": False}
        self.assertRejected("no such question", "incompatible_definition", question="nothing")

    def test_names_match_through_the_alias_rules_only(self):
        cat = category("nba", choices=["Oklahoma City Thunder", "Montréal Canadiens"])
        answers = ["Oklahoma City Thunder", "Montréal Canadiens"]
        for spelling in ("OKC", "Thunder", "oklahoma  city thunder"):  # aliases.json mascots, case, spacing
            self.assertEqual(market_map.matching_answers(cat, spelling, answers), answers[:1], spelling)
        self.assertEqual(market_map.matching_answers(cat, "Montreal Canadiens", answers), answers[1:])  # accents
        for near in ("Oklahoma", "Thunders", "Canadiens"):
            self.assertEqual(market_map.matching_answers(cat, near, answers), [], near)

    def test_repeated_json_keys_and_bad_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / market_map.FILE_NAME
            self.assertIsNone(market_map.load(path))
            for text in ('{"questions": {}, "questions": {}}', "{", "[]"):
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError):
                    market_map.load(path)

    def test_inputs_are_not_changed(self):
        before = copy.deepcopy((self.map, self.season))
        self.problems()
        self.assertEqual((self.map, self.season), before)


class TestRoughEstimate(MapCase):
    BLOCK = {"max_spread": 0.30, "event_sum_band": [0.80, 1.60]}

    def test_a_well_formed_block_is_accepted(self):
        self.cup["rough_estimate"] = dict(self.BLOCK)
        self.assertEqual(self.problems(), [])

    def test_a_malformed_block_is_rejected(self):
        for block in (True, {}, {"max_spread": 0.30}, {**self.BLOCK, "min_volume": 1},
                      {**self.BLOCK, "max_spread": 1.5}, {**self.BLOCK, "event_sum_band": [1.6, 0.8]}):
            self.cup["rough_estimate"] = block
            self.assertRejected("rough_estimate", "incompatible_definition", tier="rough_estimate")

    def test_a_question_without_markets_cannot_opt_in(self):
        self.map["questions"]["cup"] = {"coverage": "excluded", "verified": False, "reason": "Synthetic.",
                                        "rough_estimate": dict(self.BLOCK)}
        self.assertRejected("carries no markets", "incompatible_definition")

    def test_check_command_fails_on_a_malformed_block(self):
        self.cup["rough_estimate"] = {"max_spread": "wide"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "seasons" / "GL99").mkdir(parents=True)
            for name, data in (("index.json", {"seasons": ["GL99"]}), ("GL99/season.json", self.season),
                               (f"GL99/{market_map.FILE_NAME}", self.map)):
                (root / "seasons" / name).write_text(json.dumps(data), encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(market_map.main(["--check", "--root", str(root)]), 1)
            self.assertIn("rough_estimate", err.getvalue())


class TestGL27Draft(unittest.TestCase):
    def setUp(self):
        self.season = glcore.load_json(glcore.SEASONS / "GL27" / "season.json")
        self.map = market_map.load(glcore.SEASONS / "GL27" / market_map.FILE_NAME)

    def test_validates(self):
        self.assertEqual(market_map.validate(self.map, self.season), [])
        self.assertEqual(market_map.check(), [])

    def test_coverage_classes_for_every_non_market_question(self):
        got = {cid: e["coverage"] for cid, e in self.map["questions"].items()}
        self.assertEqual(set(got), {c["id"] for c in self.season["categories"] if c["group"] != "Markets"})
        expected = {
            "full": ["cfp", "march_madness", "masters", "nba", "ryder_cup", "stanley_cup", "super_bowl",
                     "ucl", "wimbledon", "world_series"],
            "winner_only": [],
            "not_yet": [],
            "blocked": [],
            "excluded": ["mlb_opening", "sb_coin_flip", "scotus"],
        }
        self.assertEqual({k: sorted(c for c, v in got.items() if v == k) for k in expected}, expected)

    def test_only_wimbledon_opts_in_to_rough_estimates(self):
        opted = {cid: e["rough_estimate"] for cid, e in self.map["questions"].items() if "rough_estimate" in e}
        self.assertEqual(opted, {"wimbledon": {"max_spread": 0.30, "event_sum_band": [0.80, 1.60]}})

    def test_gl27_mapped_questions_are_verified_and_unmapped_stay_unverified(self):
        mapped = {"cfp", "super_bowl", "nba", "stanley_cup", "march_madness", "world_series", "ucl",
                  "masters", "wimbledon", "ryder_cup"}
        for cid, row in self.map["questions"].items():
            if cid in mapped:
                self.assertIs(row["verified"], True, cid)
                self.assertTrue("winner" in row or "answer" in row, cid)
            else:
                self.assertIs(row["verified"], False, cid)
                self.assertEqual(set(row), {"coverage", "verified", "reason"}, cid)


if __name__ == "__main__":
    unittest.main()
