"""Expected points, coverage and the comparable set (scripts/expected_points.py).

  python3 -m unittest discover -s scripts/tests -p "test_expected_points.py" -v

Synthetic seasons, picks and quotes only; hand-computed expectations. No network.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _fixtures import certify  # noqa: E402
from _probability_fixtures import (  # noqa: E402
    FINAL, NOW, ROUGH_BLOCK, SETTINGS, TEAMS, THIN_SUM, WIN, YESNO, at, books, category, change, entry, mapping,
    market_id, picks, quote, quotes, season, settle, without,
)
import expected_points as ep  # noqa: E402
import glcore  # noqa: E402
import probabilities  # noqa: E402
from publication import PrivacyViolationError  # noqa: E402


class Case(unittest.TestCase):
    def setUp(self):
        self.season = season()
        self.picks = picks()
        self.results: dict = {}
        self.prices: dict | None = None
        self.map = mapping(self.season)
        self.quotes = quotes()
        self.settings = SETTINGS
        self.states = None
        self.now = NOW

    def run_projection(self):
        return ep.project(self.season, self.picks, self.results, self.map, self.quotes, self.settings,
                          now=self.now, event_states=self.states, prices=self.prices)

    def player(self, out, pid="p1"):
        return next(e for e in out["players"] if e["player"] == pid)

    def row(self, out, pid="p1", cid="cup"):
        return next(r for r in self.player(out, pid)["questions"] if r["id"] == cid)

    def excluded(self, out):
        return {q["id"]: q["reason"] for q in out["excluded_questions"]}

    def assertNoEstimate(self, row):
        self.assertNotIn("expected", row)
        self.assertNotIn("lower_bound", row)


class TestRules(Case):
    def test_winner_and_runner_up_on_5_3(self):
        out = self.run_projection()
        # Ants: 5 * 0.23 + 3 * 0.14 = 1.57; Yes: 3 * 0.20 = 0.60
        self.assertEqual(self.row(out)["state"], "full")
        self.assertAlmostEqual(self.row(out)["expected"], 1.57)
        self.assertAlmostEqual(self.row(out, "p2")["expected"], 3.50)
        self.assertAlmostEqual(self.row(out, "p3")["expected"], 2.19)
        self.assertAlmostEqual(self.row(out, "p1", "prop")["expected"], 0.60)
        self.assertAlmostEqual(self.row(out, "p2", "prop")["expected"], 2.40)
        self.assertAlmostEqual(self.player(out)["projected_total"], 2.17)

    def test_points_come_from_the_season_file(self):
        self.season["categories"][0]["points"] = [10, 4]
        self.season["categories"][1]["points"] = [7]
        out = self.run_projection()
        self.assertAlmostEqual(self.row(out)["expected"], 10 * 0.23 + 4 * 0.14)
        self.assertAlmostEqual(self.row(out, "p1", "prop")["expected"], 7 * 0.20)

    def test_closest_without_live_price_is_unavailable_and_with_live_price_uses_glcore(self):
        self.season["categories"].append(category("price", "closest", [5, 3, 1], unit="usd",
                                                  live={"kind": "price", "symbol": "SYN"}))
        self.picks["p1"]["price"] = 10
        self.picks["p2"]["price"] = 12
        self.picks["p3"]["price"] = 15
        out = self.run_projection()
        row = self.row(out, "p1", "price")
        self.assertEqual((row["state"], row["unavailable_state"], row["source"]),
                         ("unavailable", "missing_market", "no_odds"))
        self.assertEqual(out["covered_questions"], ["cup", "prop"])
        self.assertEqual(self.player(out)["unsettled_questions"], 3)

        # With a live price, expected points equal glcore's interim awards.
        self.prices = {"latest": {"SYN": 10.5}}
        out_live = self.run_projection()
        interim = glcore.score_season_data(self.season, self.picks, self.results, self.prices)
        price_cat = next(c for c in interim["categories"] if c["id"] == "price")
        for pid in self.season["players"]:
            r = self.row(out_live, pid, "price")
            self.assertEqual((r["state"], r["source"]), ("full", "todays_value"))
            self.assertEqual(r["expected"], float(price_cat["points_awarded"][pid]))
        self.assertEqual(out_live["covered_questions"], ["cup", "prop", "price"])

    def test_inputs_are_not_changed(self):
        self.results = certify({"prop": {"status": "final", "answer": "Yes"}})
        before = copy.deepcopy((self.season, self.picks, self.results, self.map))
        official = glcore.score_season_data(self.season, self.picks, self.results, None)["standings_current"]
        self.run_projection()
        self.assertEqual((self.season, self.picks, self.results, self.map), before)
        self.assertEqual(
            glcore.score_season_data(self.season, self.picks, self.results, None)["standings_current"], official)


class TestCoverage(Case):
    def test_winner_only_is_a_lower_bound_outside_every_total(self):
        self.map["questions"]["cup"] = entry(self.season["categories"][0], "winner_only")
        out = self.run_projection()
        row = self.row(out)
        self.assertEqual((row["state"], row["unavailable_state"]), ("partial", "missing_market"))
        self.assertAlmostEqual(row["lower_bound"], 5 * 0.23)
        self.assertNotIn("expected", row)
        self.assertEqual(out["covered_questions"], ["prop"])
        self.assertAlmostEqual(self.player(out)["expected_remaining"], 0.60)
        self.assertIn("no runner-up market is mapped", self.excluded(out)["cup"])
        self.assertEqual(out["excluded_questions"][0]["states"], ["partial"])
        self.assertTrue(any("lower bounds are not in any total" in w for w in out["warnings"]))

    def test_incompatible_finalist_definition_is_partial(self):
        self.map["questions"]["cup"]["runner_up"]["rule"] = "second_place_with_ties"
        row = self.row(self.run_projection())
        self.assertEqual((row["state"], row["unavailable_state"]), ("partial", "incompatible_definition"))

    def test_runner_up_from_another_event_is_partial(self):
        self.map["questions"]["cup"]["runner_up"]["sources"][0]["event"] = {"id": "other", "year": 2027}
        row = self.row(self.run_projection())
        self.assertEqual((row["state"], row["unavailable_state"]), ("partial", "incompatible_definition"))

    def test_inconsistent_runner_up_is_partial(self):
        # Bees reach the final at 0.90 but win at 0.40; price winning above reaching it for Dogs.
        self.quotes = quotes(win={"Ants": 0.23, "Bees": 0.40, "Cats": 0.15, "Dogs": 0.22},
                             final={"Ants": 0.37, "Bees": 0.90, "Cats": 0.55, "Dogs": 0.18})
        self.picks["p1"]["cup"] = "Dogs"
        out = self.run_projection()
        row = self.row(out)
        self.assertEqual((row["state"], row["unavailable_state"]), ("partial", "inconsistent"))
        self.assertEqual(self.row(out, "p2")["state"], "full")
        # Dropping all-contestant gating: p2's full estimate stays in p2's total while p1 gets 0 on cup.
        self.assertIn("cup", out["covered_questions"])
        self.assertAlmostEqual(self.player(out, "p1")["expected_remaining"], 0.60)
        self.assertAlmostEqual(self.player(out, "p2")["expected_remaining"], 5 * 0.40 + 3 * 0.50 + 2.40)

    def test_minor_negative_runner_up_is_clipped_and_labelled(self):
        self.quotes = quotes(win={"Ants": 0.23, "Bees": 0.40, "Cats": 0.18, "Dogs": 0.19},
                             final={"Ants": 0.37, "Bees": 0.90, "Cats": 0.55, "Dogs": 0.18})
        self.picks["p1"]["cup"] = "Dogs"
        out = self.run_projection()
        row = self.row(out)
        self.assertEqual(row["state"], "full")
        self.assertAlmostEqual(row["expected"], 5 * 0.19)
        self.assertIn("clipped_minor_inconsistency", row["flags"])
        self.assertTrue(any("set to 0" in w for w in self.player(out)["warnings"]))

    def test_missing_finalist_market_is_partial(self):
        self.quotes = without(self.quotes, "FINAL", "Dogs")
        row = self.row(self.run_projection())
        self.assertEqual((row["state"], row["unavailable_state"]), ("partial", "missing_market"))

    def test_conference_pairs_stand_or_fall_together(self):
        event = self.map["questions"]["cup"]["event"]
        source = lambda kind, teams: {"outcome": "wins_conference", "event": event,
                                      "markets": [{"answer": a, "market_id": f"SYN-{kind}-{a.upper()}"} for a in teams]}
        self.map["questions"]["cup"]["runner_up"]["sources"] = [
            source("EAST", TEAMS[:2]), source("WEST", TEAMS[2:])]
        template = self.quotes[0]
        prices = {"EAST": {"Ants": 0.37, "Bees": 0.63}, "WEST": {"Cats": 0.80, "Dogs": 0.20}}
        for kind, rows in prices.items():
            self.quotes += [probabilities.Quote(**{**vars(template), "market_id": f"SYN-{kind}-{a.upper()}",
                                                   "bid": m - 0.01, "ask": m + 0.01}) for a, m in rows.items()]
        out = self.run_projection()
        self.assertAlmostEqual(self.row(out)["expected"], 5 * 0.23 + 3 * 0.14)
        self.quotes = [q for q in self.quotes if q.market_id != "SYN-WEST-DOGS"]
        row = self.row(self.run_projection())
        self.assertEqual((row["state"], row["unavailable_state"]), ("partial", "missing_market"))

    def test_unavailable_never_becomes_zero(self):
        cases = {
            "missing_market": without(quotes(), "WIN", "Ants"),
            "wide_spread": change(quotes(), "WIN", "Ants", bid=0.20, ask=0.30),
            "low_liquidity": change(quotes(), "WIN", "Ants", volume=1, open_interest=1),
            "inconsistent": quotes(win={"Ants": 0.5, "Bees": 0.5, "Cats": 0.3, "Dogs": 0.1}),
            "expired": change(quotes(), "WIN", "Ants", updated_time=at(30 * 60)),
            "ambiguous_mapping": quotes() + [quotes()[0]],
        }
        for state, rows in cases.items():
            with self.subTest(state=state):
                self.quotes = rows
                out = self.run_projection()
                row = self.row(out)
                self.assertEqual((row["state"], row["unavailable_state"]), ("unavailable", state))
                self.assertNoEstimate(row)
                self.assertIn("cup", self.excluded(out))
                self.assertAlmostEqual(self.player(out)["expected_remaining"], 0.60)

    def test_stale_prices_are_used_and_flagged(self):
        self.quotes = quotes(minutes_ago=5 * 60)
        out = self.run_projection()
        self.assertEqual(self.row(out)["state"], "full")
        self.assertIn("stale", self.row(out)["flags"])
        self.assertIn("Some prices are stale.", out["warnings"])
        self.assertEqual(out["oldest_observation"], "2027-03-01T07:00:00+00:00")
        self.assertEqual(out["stale_after"], "2027-03-01T10:00:00+00:00")
        self.assertEqual(out["expires_after"], "2027-03-02T07:00:00+00:00")

    def test_expired_prices_leave_nothing(self):
        self.quotes = quotes(minutes_ago=25 * 60)
        out = self.run_projection()
        self.assertEqual(out["covered_questions"], [])
        self.assertIsNone(out["oldest_observation"])
        self.assertEqual(self.row(out)["unavailable_state"], "expired")

    def test_unreviewed_or_absent_mapping(self):
        self.map["questions"]["cup"]["verified"] = False
        self.assertEqual(self.row(self.run_projection())["unavailable_state"], "ambiguous_mapping")
        del self.map["questions"]["cup"]
        self.assertEqual(self.row(self.run_projection())["unavailable_state"], "missing_market")
        self.map = None
        out = self.run_projection()
        self.assertEqual(out["covered_questions"], [])

    def test_invalid_mapping_is_not_used(self):
        def duplicate(m):
            m["questions"]["cup"]["winner"]["markets"][1]["market_id"] = "SYN-WIN-ANTS"

        def unmapped(m):
            m["questions"]["cup"]["winner"]["markets"].pop()

        def wrong_season(m):
            m["season"] = "GL98"

        def definition(m):
            m["questions"]["cup"]["settles"] = "Something else."

        for broken, state in ((duplicate, "ambiguous_mapping"), (unmapped, "missing_market"),
                              (wrong_season, "incompatible_definition"), (definition, "incompatible_definition")):
            with self.subTest(case=broken.__name__):
                self.map = mapping(self.season)
                broken(self.map)
                row = self.row(self.run_projection())
                self.assertEqual((row["state"], row["unavailable_state"]), ("unavailable", state))
                self.assertNoEstimate(row)

    def test_published_reasons_carry_no_market_ids_or_prices(self):
        def duplicate(m):
            m["questions"]["cup"]["winner"]["markets"][1]["market_id"] = "SYN-WIN-ANTS"

        def bad_runner_up(m):
            m["questions"]["cup"]["runner_up"]["sources"][0]["markets"][0]["market_id"] = "SYN-WIN-BEES"

        for broken in (duplicate, bad_runner_up, None):
            self.map = mapping(self.season)
            if broken:
                broken(self.map)
            else:
                self.quotes = quotes(win={"Ants": 0.5, "Bees": 0.5, "Cats": 0.3, "Dogs": 0.1})
            text = json.dumps(self.run_projection())
            self.assertNotIn("SYN-", text)
            self.assertNotIn("1.40", text)

    def test_ambiguous_name_is_never_guessed(self):
        self.season["categories"][0].pop("choices")
        self.map = mapping(self.season)
        self.picks["p1"]["cup"] = "Ant"  # near, but not a mapped answer or a listed alias
        out = self.run_projection()
        row = self.row(out)
        self.assertEqual((row["state"], row["unavailable_state"]), ("unavailable", "ambiguous_mapping"))
        self.assertNotIn("Ant", json.dumps(out["excluded_questions"]))  # no pick text in the reasons
        self.assertIn("cup", self.excluded(out))
        self.assertAlmostEqual(self.player(out, "p1")["expected_remaining"], 0.60)
        self.picks["p1"]["cup"] = "  ANTS "
        self.assertAlmostEqual(self.row(self.run_projection())["expected"], 1.57)


class TestComparableSet(Case):
    def test_unified_totals_and_rounded_ranking(self):
        out = self.run_projection()
        self.assertEqual(out["covered_questions"], ["cup", "prop"])
        self.assertTrue(out["ranked"])
        # p1 2.17 -> 2, p2 5.90 -> 6, p3 4.59 -> 5
        self.assertEqual([(e["player"], e["projected_total"], e["projected_rounded"], e["rank"]) for e in out["players"]],
                         [("p2", 5.9, 6, 1), ("p3", 4.59, 5, 2), ("p1", 2.17, 2, 3)])

    def test_ranking_is_enabled_even_below_legacy_minimum(self):
        self.settings = probabilities.Settings(**{**vars(SETTINGS), "min_comparable_questions": 5})
        out = self.run_projection()
        self.assertTrue(out["ranked"])
        self.assertEqual([e["rank"] for e in out["players"]], [1, 2, 3])

    def test_one_contestants_gap_does_not_drop_other_contestants(self):
        self.season["categories"][0].pop("choices")
        self.map = mapping(self.season)
        self.picks["p3"]["cup"] = "Eels"
        out = self.run_projection()
        self.assertEqual(self.row(out, "p1")["state"], "full")
        self.assertEqual(self.row(out, "p3")["state"], "unavailable")
        self.assertAlmostEqual(self.player(out, "p1")["expected_remaining"], 2.17)
        self.assertAlmostEqual(self.player(out, "p3")["expected_remaining"], 2.40)

    def test_ties_share_a_rank(self):
        self.picks["p3"] = dict(self.picks["p2"])
        out = self.run_projection()
        self.assertEqual([e["rank"] for e in out["players"]], [1, 1, 3])

    def test_no_pick_and_withdrawn_are_certain_zeros(self):
        del self.picks["p1"]["cup"]
        self.season["withdrawn_dnp_players"] = ["p3"]
        out = self.run_projection()
        self.assertEqual((self.row(out, "p1")["state"], self.row(out, "p1")["expected"]), ("no_pick", 0.0))
        self.assertEqual((self.row(out, "p3")["state"], self.row(out, "p3")["expected"]), ("withdrawn", 0.0))
        self.assertEqual(out["covered_questions"], ["cup", "prop"])
        self.assertAlmostEqual(self.player(out, "p3")["projected_total"], 0.0)

    def test_certain_zeros_alone_do_not_cover_a_question(self):
        for player_picks in self.picks.values():
            del player_picks["cup"]
        out = self.run_projection()
        self.assertEqual(out["covered_questions"], ["prop"])
        self.assertEqual(self.excluded(out)["cup"], "no contestant has a pick to estimate")


class TestResolution(Case):
    def test_official_settlement_uses_the_scorer_and_removes_the_estimate(self):
        self.results = certify({"cup": {"status": "final", "winner": "Cats", "runner_up": "Ants"}})
        out = self.run_projection()
        official = glcore.score_season_data(self.season, self.picks, self.results, None)
        for pid in self.season["players"]:
            row = self.row(out, pid)
            self.assertEqual((row["state"], row["points"]), ("settled", official["categories"][0]["points_awarded"][pid]))
            self.assertNoEstimate(row)
            self.assertEqual(self.player(out, pid)["actual"], official["current"][pid])
        self.assertEqual(self.player(out, "p1")["actual"], 3)
        self.assertEqual(self.player(out, "p3")["actual"], 5)
        self.assertAlmostEqual(self.player(out, "p3")["projected_total"], 5 + 2.40)
        self.assertEqual((out["unsettled_questions"], out["covered_questions"]), (["prop"], ["prop"]))

    def assertAwaiting(self, out):
        for pid in self.season["players"]:
            row = self.row(out, pid)
            self.assertEqual(row["state"], "awaiting_certification")
            self.assertNoEstimate(row)
            self.assertEqual(self.player(out, pid)["actual"], 0)
        self.assertNotIn("cup", out["covered_questions"])

    def test_completed_event_awaits_certification(self):
        self.states = {"cup": "completed"}
        self.assertAwaiting(self.run_projection())

    def test_event_date_passed(self):
        self.now = dt.datetime(2027, 6, 3, tzinfo=dt.timezone.utc)
        self.quotes = quotes(now=self.now)
        self.assertAwaiting(self.run_projection())
        self.states = {"cup": "in_progress", "prop": "scheduled"}  # a postponed event still has prices
        self.assertEqual(self.row(self.run_projection())["state"], "full")

    def test_uncertified_result_awaits_certification(self):
        self.results = {"cup": {"status": "proposed", "winner": "Ants"}}
        self.assertAwaiting(self.run_projection())

    def test_closed_or_settled_markets_await_certification(self):
        for status in ("closed", "settled"):
            with self.subTest(status=status):
                self.quotes = [probabilities.Quote(**{**vars(q), "status": status}) if "-WIN-" in q.market_id else q
                               for q in quotes()]
                self.assertAwaiting(self.run_projection())

    def test_another_outcomes_closed_market_only_makes_the_event_unusable(self):
        self.quotes = change(self.quotes, "WIN", "Dogs", status="settled")
        row = self.row(self.run_projection())
        self.assertEqual((row["state"], row["unavailable_state"]), ("unavailable", "settled_market"))

    def test_cancelled_and_postponed(self):
        self.results = certify({"cup": {"status": "cancelled"}, "prop": {"status": "postponed"}})
        out = self.run_projection()
        self.assertEqual((self.row(out)["state"], self.row(out)["points"]), ("cancelled", 0))
        self.assertEqual(self.row(out, "p1", "prop")["unavailable_state"], "postponed")
        self.assertEqual((out["unsettled_questions"], out["covered_questions"]), (["prop"], []))

    def test_unknown_event_state(self):
        self.states = {"cup": "over"}
        with self.assertRaises(ValueError):
            self.run_projection()


class TestMarketSettlement(Case):
    """Settlements shape a projection and never anything official."""

    def eliminate_dogs(self):
        self.quotes = quotes(win={"Ants": 0.25, "Bees": 0.45, "Cats": 0.30, "Dogs": 0.10},
                             final={"Ants": 0.45, "Bees": 0.95, "Cats": 0.60, "Dogs": 0.10})
        self.quotes = settle(settle(self.quotes, "WIN", "Dogs", "no"), "FINAL", "Dogs", "no")

    def test_eliminated_pick_is_a_known_zero_and_stays_comparable(self):
        self.eliminate_dogs()
        self.picks["p1"]["cup"] = "Dogs"
        out = self.run_projection()
        row = self.row(out)
        self.assertEqual((row["state"], row["expected"]), ("full", 0.0))
        self.assertNotIn("unavailable_state", row)
        self.assertIn("eliminated_per_market", row["flags"])
        self.assertIn("not an official result", row["reason"])
        self.assertAlmostEqual(self.row(out, "p2")["expected"], 5 * 0.45 + 3 * 0.50)
        self.assertEqual(out["covered_questions"], ["cup", "prop"])
        self.assertTrue(out["ranked"])
        self.assertEqual(self.player(out)["actual"], 0)  # nothing official moved
        self.assertTrue(any("not official results" in w for w in self.player(out)["warnings"]))
        self.assertEqual(self.row(out, "p2")["flags"], [])
        self.assertNotIn("reason", self.row(out, "p2"))

    def test_winner_settled_yes_awaits_certification_for_everyone(self):
        for team in TEAMS:  # whatever the other markets still say, forecasting stops
            with self.subTest(team=team):
                self.quotes = settle(quotes(), "WIN", team, "yes")
                out = self.run_projection()
                for pid in self.season["players"]:
                    self.assertEqual(self.row(out, pid)["state"], "awaiting_certification")
                    self.assertNoEstimate(self.row(out, pid))
                    self.assertEqual(self.player(out, pid)["actual"], 0)
                self.assertEqual(out["covered_questions"], ["prop"])
                self.assertEqual(out["excluded_questions"][0]["states"], ["awaiting_certification"])
                self.assertIn("not certified", self.excluded(out)["cup"])

    def test_an_exact_answer_settled_yes_awaits_certification(self):
        self.quotes = settle(self.quotes, "PROP", "No", "yes")
        out = self.run_projection()
        self.assertEqual(self.row(out, "p1", "prop")["state"], "awaiting_certification")
        self.assertEqual(self.row(out)["state"], "full")

    def test_decided_finalists_then_runner_up(self):
        self.quotes = quotes(win={"Ants": 0.10, "Bees": 0.60, "Cats": 0.40, "Dogs": 0.10})
        for team in ("Ants", "Dogs"):
            self.quotes = settle(settle(self.quotes, "WIN", team, "no"), "FINAL", team, "no")
        for team in ("Bees", "Cats"):
            self.quotes = settle(self.quotes, "FINAL", team, "yes")
        out = self.run_projection()
        self.assertEqual((self.row(out)["state"], self.row(out)["expected"]), ("full", 0.0))  # Ants
        self.assertAlmostEqual(self.row(out, "p2")["expected"], 5 * 0.60 + 3 * 0.40)  # Bees
        self.assertAlmostEqual(self.row(out, "p3")["expected"], 5 * 0.40 + 3 * 0.60)  # Cats
        self.assertIn("settled_yes_per_market", self.row(out, "p2")["flags"])
        self.assertEqual(out["covered_questions"], ["cup", "prop"])

    def test_eliminated_winner_without_runner_up_is_only_a_lower_bound(self):
        self.eliminate_dogs()
        self.map["questions"]["cup"] = entry(self.season["categories"][0], "winner_only")
        self.picks["p1"]["cup"] = "Dogs"
        row = self.row(self.run_projection())
        self.assertEqual((row["state"], row["lower_bound"]), ("partial", 0.0))
        self.assertIn("winner tier only", row["reason"])
        self.assertIn("not an official result", row["reason"])

    def test_a_thin_long_shot_blocks_only_its_own_pickers(self):
        self.quotes = change(self.quotes, "WIN", "Dogs", bid=0.0, ask=0.20)  # midpoint 0.10, spread 0.20
        self.picks["p1"]["cup"] = "Dogs"
        for changes, state in (({}, "wide_spread"), ({"ask": 0.01, "volume": 0, "open_interest": 0}, "low_liquidity")):
            with self.subTest(state=state):
                rows = change(self.quotes, "WIN", "Dogs", **changes)
                if changes:  # keep the event's sum in the band
                    rows = change(rows, "WIN", "Ants", bid=0.31, ask=0.33)
                out = ep.project(self.season, self.picks, {}, self.map, rows, self.settings, now=self.now)
                row = self.row(out)
                self.assertEqual((row["state"], row["unavailable_state"]), ("unavailable", state))
                self.assertNoEstimate(row)
                for pid, cid in (("p2", "cup"), ("p3", "cup"), ("p1", "prop")):
                    self.assertEqual(self.row(out, pid, cid)["state"], "full")
                self.assertIn("cup", self.excluded(out))
                self.assertAlmostEqual(self.player(out, "p1")["expected_remaining"], 0.60)

    def test_closed_but_unsettled_is_neither_zero_nor_one(self):
        self.quotes = change(self.quotes, "WIN", "Dogs", status="closed")
        self.picks["p1"]["cup"] = "Dogs"
        out = self.run_projection()
        self.assertEqual(self.row(out)["state"], "awaiting_certification")
        self.assertNoEstimate(self.row(out))
        row = self.row(out, "p2")
        self.assertEqual((row["state"], row["unavailable_state"]), ("unavailable", "closed_market"))
        self.assertNoEstimate(row)

    def test_aging_partial_question_does_not_poison_covered_freshness(self):
        # cup is covered with fresh quotes (T - 10m); add a winner_only question (mm) 20h old.
        mm_cat = {"id": "mm", "name": "MM", "type": "winner_runnerup", "points": [5, 3],
                  "choices": list(WIN), "date": "2027-06-01"}
        self.season["categories"].append(mm_cat)
        for pid, team in (("p1", "Ants"), ("p2", "Bees"), ("p3", "Cats")):
            self.picks[pid]["mm"] = team
        self.map["questions"]["mm"] = {
            "coverage": "winner_only", "verified": True, "outcome_definition_match": "synthetic",
            "winner": {"event_id": "MM-27", "outcome": "wins_championship",
                       "markets": {a: f"MM-{a}" for a in WIN}},
        }
        old_mm = [quote(f"MM-{a}", mid, minutes_ago=20 * 60) for a, mid in WIN.items()]
        out = ep.project(self.season, self.picks, {}, self.map, self.quotes + old_mm, self.settings, now=NOW)
        self.assertEqual(out["covered_questions"], ["cup", "prop"])
        # Top-level oldest_observation comes from covered questions (10m old), not the 20h-old partial mm.
        self.assertEqual(out["oldest_observation"], (NOW - dt.timedelta(minutes=10)).isoformat(timespec="seconds"))

    def test_cross_event_observation_window_is_enforced(self):
        # WIN retrieved at T - 50m, FINAL retrieved at T - 115m -> 65m span > 60m window.
        rows = [
            *(quote(market_id("WIN", a), mid, minutes_ago=50) for a, mid in WIN.items()),
            *(quote(market_id("FINAL", a), mid, minutes_ago=115) for a, mid in FINAL.items()),
            *(quote(market_id("PROP", a), mid, minutes_ago=10) for a, mid in YESNO.items()),
        ]
        out = ep.project(self.season, self.picks, {}, self.map, rows, self.settings, now=NOW)
        # Winner-only lower bound still works, but runner-up fails window check -> partial, not full.
        self.assertEqual(self.row(out, "p1", "cup")["state"], "partial")
        self.assertEqual(out["covered_questions"], ["prop"])


class TestUnifiedMethods(Case):
    def test_coin_flip_is_half_point_for_each_picker(self):
        self.season["categories"].append(
            category("sb_coin_flip", "exact", 1, choices=["Heads", "Tails"]))
        self.picks["p1"]["sb_coin_flip"] = "Heads"
        self.picks["p2"]["sb_coin_flip"] = "Tails"
        # p3 has no pick -> 0.0
        out = self.run_projection()
        for pid in ("p1", "p2"):
            r = self.row(out, pid, "sb_coin_flip")
            self.assertEqual((r["state"], r["source"], r["expected"]), ("full", "fixed_odds", 0.5))
        r3 = self.row(out, "p3", "sb_coin_flip")
        self.assertEqual((r3["state"], r3["expected"]), ("no_pick", 0.0))

    def test_closest_reference_date_ranking_and_scotus_as_if_today(self):
        self.season["categories"].extend([
            category("fed_rate", "closest", [5, 3, 1], unit="rate", reference=4.0),
            category("mlb_opening", "closest", [5, 3, 1], date="2027-03-24", unit="date"),
            category("mag7", "ranking", [5, 3, 1], items=["AAA", "BBB", "CCC"],
                     live={"kind": "rank_by_market_cap"}),
            category("scotus", "exact", 3, choices=["Yes", "No"], interim_answer="No"),
        ])
        self.picks["p1"].update({"fed_rate": 4.0, "mlb_opening": "2027-03-25", "mag7": "AAA,BBB,CCC", "scotus": "No"})
        self.picks["p2"].update({"fed_rate": 4.25, "mlb_opening": "2027-04-01", "mag7": "BBB,AAA,CCC", "scotus": "Yes"})
        self.picks["p3"].update({"fed_rate": 4.5, "mlb_opening": "2027-05-01", "mag7": "CCC,BBB,AAA", "scotus": "No"})
        self.prices = {"market_caps": {"AAA": 3e12, "BBB": 2e12, "CCC": 1e12}}
        out = self.run_projection()
        self.assertEqual(self.row(out, "p1", "fed_rate")["expected"], 5.0)
        self.assertEqual(self.row(out, "p2", "fed_rate")["expected"], 3.0)
        self.assertEqual(self.row(out, "p3", "fed_rate")["expected"], 1.0)
        self.assertEqual(self.row(out, "p1", "mlb_opening")["expected"], 5.0)
        self.assertEqual(self.row(out, "p2", "mlb_opening")["expected"], 3.0)
        self.assertEqual(self.row(out, "p3", "mlb_opening")["expected"], 1.0)
        self.assertEqual(self.row(out, "p1", "mag7")["expected"], 5.0)
        self.assertEqual(self.row(out, "p2", "mag7")["expected"], 3.0)
        self.assertEqual(self.row(out, "p3", "mag7")["expected"], 1.0)
        self.assertEqual(self.row(out, "p1", "scotus")["expected"], 3.0)
        self.assertEqual(self.row(out, "p2", "scotus")["expected"], 0.0)
        self.assertEqual(self.row(out, "p3", "scotus")["expected"], 3.0)
        for cid in ("fed_rate", "mlb_opening", "mag7", "scotus"):
            self.assertEqual(self.row(out, "p1", cid)["source"], "todays_value")

    def test_world_series_runner_up_from_al_nl_pennant_odds(self):
        al = ["Yankees", "Red Sox"]
        nl = ["Dodgers", "Padres"]
        ws_cat = category("world_series", "winner_runnerup", [5, 3], choices=al + nl)
        self.season["categories"] = [ws_cat]
        self.picks = {"p1": {"world_series": "Dodgers"}, "p2": {"world_series": "Yankees"},
                      "p3": {"world_series": "Red Sox"}}
        ev = {"id": "ws_2027", "year": 2027}
        self.map = {
            "schema_version": 1, "season": "GL99",
            "questions": {
                "world_series": {
                    "coverage": "full", "verified": True, "event": ev, "settles": ws_cat["settles"],
                    "winner": {"outcome": "wins_event", "event": ev,
                               "markets": [{"answer": t, "market_id": f"KXMLB-27-{t}"} for t in al + nl]},
                    "runner_up": {"rule": "loses_final", "sources": [
                        {"outcome": "wins_conference", "event": ev,
                         "markets": [{"answer": t, "market_id": f"KXMLBAL-27-{t}"} for t in al]},
                        {"outcome": "wins_conference", "event": ev,
                         "markets": [{"answer": t, "market_id": f"KXMLBNL-27-{t}"} for t in nl]},
                    ]},
                }
            },
        }
        # Dodgers win 0.30, NL pennant 0.60 -> runner-up = 0.30 -> E = 5*0.30 + 3*0.30 = 2.40
        # Yankees win 0.35, AL pennant 0.70 -> runner-up = 0.35 -> E = 5*0.35 + 3*0.35 = 2.80
        self.quotes = [
            quote("KXMLB-27-Dodgers", 0.30), quote("KXMLB-27-Padres", 0.20),
            quote("KXMLB-27-Yankees", 0.35), quote("KXMLB-27-Red Sox", 0.15),
            quote("KXMLBNL-27-Dodgers", 0.60), quote("KXMLBNL-27-Padres", 0.40),
            quote("KXMLBAL-27-Yankees", 0.70), quote("KXMLBAL-27-Red Sox", 0.30),
        ]
        out = self.run_projection()
        self.assertAlmostEqual(self.row(out, "p1", "world_series")["expected"], 2.40)
        self.assertAlmostEqual(self.row(out, "p2", "world_series")["expected"], 2.80)
        self.assertNotIn("runner_up_note", self.row(out, "p1", "world_series"))

    def test_march_madness_final_four_and_ucl_knockout_rounds_fallbacks(self):
        # 1. March Madness Final Four: P(final) = sqrt(P(title) * P(region))
        ev = self.map["questions"]["cup"]["event"]
        self.map["questions"]["cup"]["runner_up"] = {
            "rule": "loses_final",
            "sources": [{"outcome": "reaches_final_four", "event": ev,
                         "markets": [{"answer": a, "market_id": f"SYN-F4-{a.upper()}"} for a in TEAMS]}],
        }
        # Ants: P(win)=0.25, P(F4)=0.64 -> P(final)=sqrt(0.16)=0.40 -> runner-up=0.15 -> E = 5*0.25 + 3*0.15 = 1.70
        # Sums: win=1.0, F4=4.0 (0.64+1.16? Wait: keep each <= 1.0, e.g. 0.64, 0.90, 0.80, 0.66? Need 4 places -> sum=4.0 -> wait 4 teams all reach F4=1.0! Use 5 teams!)
        teams5 = ("Ants", "Bees", "Cats", "Dogs", "Elks")
        self.season["categories"][0]["choices"] = list(teams5)
        self.map["questions"]["cup"]["winner"]["markets"] = [{"answer": a, "market_id": f"SYN-WIN-{a.upper()}"} for a in teams5]
        self.map["questions"]["cup"]["runner_up"]["sources"][0]["markets"] = [
            {"answer": a, "market_id": f"SYN-F4-{a.upper()}"} for a in teams5]
        win5 = {"Ants": 0.25, "Bees": 0.30, "Cats": 0.20, "Dogs": 0.15, "Elks": 0.10}
        f4_5 = {"Ants": 0.64, "Bees": 0.90, "Cats": 0.86, "Dogs": 0.80, "Elks": 0.80}
        self.quotes = ([quote(f"SYN-WIN-{a.upper()}", m) for a, m in win5.items()]
                       + [quote(f"SYN-F4-{a.upper()}", m) for a, m in f4_5.items()]
                       + [quote(market_id("PROP", a), m) for a, m in YESNO.items()])
        out = self.run_projection()
        r = self.row(out, "p1", "cup")
        self.assertEqual(r["state"], "full")
        self.assertAlmostEqual(r["expected"], 5 * 0.25 + 3 * (0.40 - 0.25))
        self.assertIn("Final Four", r["runner_up_note"])
        self.assertIn("runner_up_estimated", r["flags"])

        # 2. UCL knockout rounds (k=4): P(final) = P(title)^(3/4)
        self.map["questions"]["cup"]["runner_up"] = {
            "rule": "loses_final", "method": "knockout_rounds", "rounds": 4,
            "note": "runner-up estimated from championship odds (4-round model)",
        }
        out_k = self.run_projection()
        rk = self.row(out_k, "p1", "cup")
        expected_k = 5 * 0.25 + 3 * (0.25 ** 0.75 - 0.25)
        self.assertAlmostEqual(rk["expected"], expected_k, places=6)
        self.assertEqual(rk["runner_up_note"], "runner-up estimated from championship odds (4-round model)")

    def test_ryder_cup_tie_folds_into_europe_and_settled_tie_awaits_certification(self):
        rc_cat = category("ryder_cup", "exact", 3, choices=["USA", "Europe"])
        self.season["categories"] = [rc_cat]
        self.picks = {"p1": {"ryder_cup": "Europe"}, "p2": {"ryder_cup": "USA"}, "p3": {"ryder_cup": "Europe"}}
        ev = {"id": "ryder_cup_2027", "year": 2027}
        self.map = {
            "schema_version": 1, "season": "GL99",
            "questions": {
                "ryder_cup": {
                    "coverage": "full", "verified": True, "event": ev, "settles": rc_cat["settles"],
                    "answer": {"outcome": "is_answer", "event": ev, "markets": [
                        {"answer": "USA", "market_id": "SYN-RC-USA"},
                        {"answer": "Europe", "market_id": "SYN-RC-EUR"},
                        {"answer": "Tie", "market_id": "SYN-RC-TIE", "folds_into": "Europe"},
                    ]},
                }
            },
        }
        self.quotes = [quote("SYN-RC-USA", 0.42), quote("SYN-RC-EUR", 0.51), quote("SYN-RC-TIE", 0.07)]
        out = self.run_projection()
        self.assertAlmostEqual(self.row(out, "p1", "ryder_cup")["expected"], 3 * (0.51 + 0.07))
        self.assertAlmostEqual(self.row(out, "p2", "ryder_cup")["expected"], 3 * 0.42)
        # If Tie settles yes, question awaits certification.
        self.quotes = [quote("SYN-RC-USA", 0.42, status="settled", result="no", bid=None, ask=None),
                       quote("SYN-RC-EUR", 0.51, status="settled", result="no", bid=None, ask=None),
                       quote("SYN-RC-TIE", 0.07, status="settled", result="yes", bid=None, ask=None)]
        out_tie = self.run_projection()
        self.assertEqual(self.row(out_tie, "p1", "ryder_cup")["state"], "awaiting_certification")

    def test_rounded_tie_uses_defending_champion_tiebreak(self):
        # p1: 5*0.23 + 3*0.14 + 3*0.20 = 2.17; add actual=3 -> 5.17 -> rounds to 5
        # p3: 5*0.27 + 3*0.28 + 3*0.80 = 4.59 -> rounds to 5
        # Make p1 defending_champion and set p2 lower so p1 & p3 tie for 1st at rounded 5!
        self.season["defending_champion"] = "p1"
        self.picks["p2"] = {"cup": "Dogs", "prop": "Yes"}  # 0.74 + 0.60 = 1.34 -> 1
        self.season["categories"].append(category("done", "exact", 3, choices=["Yes", "No"]))
        self.picks["p1"]["done"] = "Yes"
        self.picks["p2"]["done"] = "No"
        self.picks["p3"]["done"] = "No"
        self.results = certify({"done": {"status": "final", "answer": "Yes"}})
        out = self.run_projection()
        self.assertEqual([(e["player"], e["projected_rounded"], e["rank"]) for e in out["players"]],
                         [("p1", 5, 1), ("p3", 5, 2), ("p2", 1, 3)])
        self.assertEqual(out["tiebreak"], {"rule": "defending_champion", "holder": "p1", "tied": ["p1", "p3"], "points": 5})

    def test_stroke_play_equal_to_win_runner_up_counts_in_totals(self):
        self.map["questions"]["cup"]["runner_up"] = {
            "rule": "second_place_with_ties", "method": "equal_to_win",
            "note": "runner-up estimated from winner odds",
        }
        out = self.run_projection()
        r = self.row(out, "p1", "cup")
        # Ants P(win) = 0.23 -> P(runner-up) = 0.23 -> E = (5 + 3) * 0.23 = 1.84
        self.assertEqual(r["state"], "full")
        self.assertEqual(r["source"], "market_odds")
        self.assertAlmostEqual(r["expected"], 8 * 0.23)
        self.assertIn("runner_up_estimated", r["flags"])
        self.assertEqual(r["runner_up_note"], "runner-up estimated from winner odds")
        self.assertIn("cup", out["covered_questions"])
        self.assertAlmostEqual(self.player(out, "p1")["projected_total"], 8 * 0.23 + 3 * 0.20)

    def test_fallback_projection_matches_unified_minus_market_rows_and_tiebreak(self):
        # Mix settled, market-mapped, closest (live + reference + date), ranking, fixed_probability, interim_answer.
        self.season["defending_champion"] = "p1"
        self.season["categories"].extend([
            category("done", "exact", 3, choices=["Yes", "No"]),
            category("sp500", "closest", [5, 3, 1], unit="index", live={"kind": "price", "symbol": "SPX"}),
            category("fed_rate", "closest", [5, 3, 1], unit="rate", reference=4.0),
            category("mlb_opening", "closest", [5, 3, 1], date="2027-03-24", unit="date"),
            category("mag7", "ranking", [5, 3, 1], items=["AAA", "BBB", "CCC"],
                     live={"kind": "rank_by_market_cap"}),
            category("sb_coin_flip", "exact", 1, choices=["Heads", "Tails"], fixed_probability=0.5),
            category("scotus", "exact", 3, choices=["Yes", "No"], interim_answer="No"),
        ])
        self.picks["p1"].update({
            "done": "Yes", "sp500": 7000, "fed_rate": 4.25, "mlb_opening": "2027-04-01",
            "mag7": "BBB,AAA,CCC", "sb_coin_flip": "Heads", "scotus": "No",
        })
        self.picks["p2"].update({
            "done": "Yes", "sp500": 7500, "fed_rate": 4.0, "mlb_opening": "2027-03-24",
            "mag7": "AAA,BBB,CCC", "sb_coin_flip": "Tails", "scotus": "Yes",
        })
        self.picks["p3"].update({
            "done": "No", "sp500": 8000, "fed_rate": 4.5, "mlb_opening": "2027-05-01",
            "mag7": "CCC,BBB,AAA", "sb_coin_flip": "Heads", "scotus": "Yes",
        })
        self.results = certify({"done": {"status": "final", "answer": "Yes"}})
        self.prices = {"latest": {"SPX": 7000}, "market_caps": {"AAA": 3e12, "BBB": 2e12, "CCC": 1e12}}

        unified = self.run_projection()
        fallback = ep.fallback_projection(
            self.season, self.picks, self.results, now=self.now, event_states=self.states, prices=self.prices
        )

        # No market_odds rows exist in fallback.
        for pe in fallback["players"]:
            for q in pe["questions"]:
                self.assertNotEqual(q.get("source"), ep.SOURCE_MARKET)

        # Fallback totals equal unified totals minus the market_odds rows, and non-market rows match verbatim.
        fb_by_p = {e["player"]: e for e in fallback["players"]}
        for ue in unified["players"]:
            pid = ue["player"]
            market_sum = sum(r["expected"] for r in ue["questions"]
                             if r["state"] == ep.FULL and r.get("source") == ep.SOURCE_MARKET)
            expected_fb_total = round(ue["projected_total"] - market_sum, 6)
            fe = fb_by_p[pid]
            self.assertAlmostEqual(fe["projected_total"], expected_fb_total, places=6)
            self.assertEqual(fe["projected_rounded"], ep.round_half_up(expected_fb_total))
            self.assertEqual(fe["actual"], ue["actual"])
            fb_qs = {q["id"]: q for q in fe["questions"]}
            for uq in ue["questions"]:
                if uq.get("source") in (ep.SOURCE_TODAY, ep.SOURCE_FIXED):
                    self.assertEqual(fb_qs[uq["id"]],
                                     {"id": uq["id"], "state": uq["state"],
                                      "expected": uq["expected"], "source": uq["source"]})

        # p1 non-market: actual 3 + sp500 5 + fed 3 + mlb 3 + mag7 3 + coin 0.5 + scotus 3 = 20.5 -> 21
        # p2 non-market: actual 3 + sp500 3 + fed 5 + mlb 5 + mag7 5 + coin 0.5 + scotus 0 = 21.5 -> 22
        # Adjust p2 fed_rate to tie p1 at 20.5 -> 21 and verify defending-champion tiebreak matches glcore!
        self.picks["p2"]["fed_rate"] = 4.25  # ties p1 at 4.25 (both get 5? no, p3 is 4.5 -> both get 5 -> p1=22.5, p2=21.5)
        self.picks["p2"]["sp500"] = 8000     # p1: 5, p2/p3: 3 -> p1: 3+5+5+3+3+0.5+3=22.5->23; p2: 3+3+5+5+5+0.5+0=21.5->22
        self.picks["p1"]["fed_rate"] = 4.5   # p2: 5, p1/p3: 3 -> p1: 3+5+3+3+3+0.5+3=20.5->21; p2: 3+3+5+5+5+0.5+0=21.5->22
        self.picks["p2"]["mag7"] = "BBB,AAA,CCC"  # p1/p2 tie at 5 -> p1: 3+5+3+3+5+0.5+3=22.5->23; p2: 3+3+5+5+5+0.5+0=21.5->22
        self.picks["p1"]["sp500"] = 7500     # p1/p2: p1=5, p2=3 -> let's make exact 21.5 tie:
        self.picks["p1"]["mlb_opening"] = "2027-05-01"  # p2: 5, p1/p3: 3 -> p1: 3+5+3+3+5+0.5+3=22.5
        self.picks["p1"]["fed_rate"] = 5.0   # p2: 5, p3: 3, p1: 1 -> p1: 3+5+1+3+5+0.5+3=20.5
        self.picks["p2"]["sp500"] = 8500     # p1: 5, p3: 3, p2: 1 -> p2: 3+1+5+5+5+0.5+0=19.5
        self.picks["p2"]["scotus"] = "No"    # p2: 3+1+5+5+5+0.5+3=22.5
        self.picks["p1"]["fed_rate"] = 4.5   # p2: 5, p1/p3: 3 -> p1: 3+5+3+3+5+0.5+3=22.5 -> BOTH 22.5 -> 23!
        fb_tied = ep.fallback_projection(
            self.season, self.picks, self.results, now=self.now, event_states=self.states, prices=self.prices
        )
        self.assertEqual([(e["player"], e["projected_total"], e["projected_rounded"], e["rank"]) for e in fb_tied["players"]],
                         [("p1", 22.5, 23, 1), ("p2", 22.5, 23, 2), ("p3", 12.5, 13, 3)])
        self.assertEqual(fb_tied["tiebreak"],
                         {"rule": "defending_champion", "holder": "p1", "tied": ["p1", "p2"], "points": 23})

        # Unrevealed season is refused by fallback_projection too.
        locked = copy.deepcopy(self.season)
        locked["status"] = "locked"
        with self.assertRaises(PrivacyViolationError):
            ep.fallback_projection(locked, self.picks, self.results, now=self.now, prices=self.prices)


class TestRoughEstimate(Case):
    """Thin markets on a question that opts in (Wimbledon's shape: knockout-round runner-up)."""

    FLAG = probabilities.ROUGH_ESTIMATE

    def setUp(self):
        super().setUp()
        self.cup = self.map["questions"]["cup"]
        self.cup["runner_up"] = {"rule": "loses_final", "method": "knockout_rounds", "rounds": 7,
                                 "note": "runner-up estimated from championship odds (7-round Grand Slam model)"}
        self.cup["rough_estimate"] = dict(ROUGH_BLOCK)
        self.thin()

    def thin(self, **teams):
        self.quotes = books(**teams) + [q for q in quotes() if "-PROP-" in q.market_id]

    @staticmethod
    def on_5_3(midpoint, total=THIN_SUM):
        win = midpoint / total
        return 5 * win + 3 * (win ** (6 / 7) - win)

    def assertStrictExclusion(self, out, *states):
        self.assertIn("cup", self.excluded(out))
        got = {self.row(out, p)["state"] for p in ("p1", "p2", "p3")}
        self.assertEqual(got, {"unavailable"})
        if states:
            self.assertEqual({self.row(out, p)["unavailable_state"] for p in ("p1", "p2", "p3")}, set(states))
        for p in ("p1", "p2", "p3"):
            self.assertNotIn(self.FLAG, self.row(out, p).get("flags", []))
            self.assertNoEstimate(self.row(out, p))

    def test_opted_in_question_is_estimated_labelled_and_counted(self):
        out = self.run_projection()
        for player, midpoint in (("p1", 0.46), ("p2", 0.32), ("p3", 0.45)):
            row = self.row(out, player)
            self.assertEqual((row["state"], row["source"]), ("full", "market_odds"))
            self.assertAlmostEqual(row["expected"], self.on_5_3(midpoint), places=5)
            self.assertLessEqual({self.FLAG, "runner_up_estimated"}, set(row["flags"]))
            self.assertIn("7-round", row["runner_up_note"])
            self.assertEqual(self.player(out, player)["covered_questions"], 2)
        self.assertIn("cup", out["covered_questions"])
        self.assertEqual(self.excluded(out), {})
        self.assertNotIn(self.FLAG, self.row(out, "p1", "prop")["flags"])
        text = json.dumps(out)
        self.assertNotIn("SYN-", text)
        self.assertNotIn("0.46,", text)
        self.assertNotIn("midpoint\"", text)

    def test_a_question_that_did_not_opt_in_stays_excluded(self):
        del self.cup["rough_estimate"]
        self.assertStrictExclusion(self.run_projection(), "wide_spread")

    def test_a_strict_pass_wins_and_carries_no_rough_flag(self):
        self.quotes = quotes()
        out = self.run_projection()
        self.assertAlmostEqual(self.row(out)["expected"], 5 * 0.23 + 3 * (0.23 ** (6 / 7) - 0.23), places=5)
        self.assertNotIn(self.FLAG, self.row(out)["flags"])

    def test_a_strict_pass_for_every_pick_ignores_a_wide_unpicked_market(self):
        self.quotes = change(quotes(), "WIN", "Dogs", bid=0.02, ask=0.18)
        out = self.run_projection()
        self.assertAlmostEqual(self.row(out)["expected"], 5 * 0.23 + 3 * (0.23 ** (6 / 7) - 0.23), places=5)
        self.assertNotIn(self.FLAG, self.row(out)["flags"])

    def test_one_wide_pick_in_a_normal_event_puts_every_pick_on_one_method(self):
        self.quotes = change(quotes(), "WIN", "Bees", bid=0.30, ask=0.50)  # midpoints still sum to 1
        out = self.run_projection()
        for player, midpoint in (("p1", 0.23), ("p2", 0.40), ("p3", 0.27)):
            self.assertIn(self.FLAG, self.row(out, player)["flags"])
            self.assertAlmostEqual(self.row(out, player)["expected"], self.on_5_3(midpoint, 1.0), places=5)

    def test_a_thin_traded_pick_is_low_liquidity_in_both_modes(self):
        self.quotes = change(quotes(), "WIN", "Bees", volume=0, open_interest=0)
        out = self.run_projection()
        self.assertEqual(self.row(out, "p2")["unavailable_state"], "low_liquidity")
        self.assertEqual(self.row(out)["state"], "full")
        self.assertNotIn(self.FLAG, self.row(out)["flags"])

    def test_a_picked_player_below_the_rough_bar_keeps_the_question_excluded(self):
        for bees in ((0.0, 0.20), (0.20, 0.51)):  # bid 0, then a spread over 0.30
            self.thin(Bees=bees)
            self.assertStrictExclusion(self.run_projection(), "wide_spread")

    def test_an_unmatched_pick_keeps_the_strict_result(self):
        self.picks["p2"]["cup"] = "Eels"
        out = self.run_projection()
        self.assertEqual(self.row(out)["state"], "unavailable")
        self.assertIn("cup", self.excluded(out))

    def test_no_pick_and_withdrawn_players_do_not_block_it(self):
        del self.picks["p2"]["cup"]
        self.thin(Bees=(0.0, 0.20))
        out = self.run_projection()
        self.assertEqual(self.row(out)["state"], "full")
        self.assertEqual(self.row(out, "p2")["state"], "no_pick")
        self.season["withdrawn_dnp_players"] = ["p2"]
        self.picks["p2"]["cup"] = "Bees"
        self.assertEqual(self.row(self.run_projection())["state"], "full")

    def test_a_sum_outside_the_rough_band_stays_excluded(self):
        self.thin(Ants=(0.60, 0.80), Cats=(0.60, 0.80))
        self.assertStrictExclusion(self.run_projection())

    def test_other_failures_are_never_overridden(self):
        base = self.quotes
        for rows, state in ((without(base, "WIN", "Dogs"), None),
                            (change(base, "WIN", "Dogs", bid=0.12, ask=0.08), None),
                            (change(base, "WIN", "Dogs", updated_time=at(30 * 60)), None),
                            (change(base, "WIN", "Cats", retrieved_at=at(90), updated_time=at(90)), None)):
            self.quotes = rows
            out = self.run_projection()
            self.assertIn("cup", self.excluded(out))
            for p in ("p1", "p2"):
                self.assertNotEqual(self.row(out, p)["state"], "full")

    def test_a_malformed_block_disables_only_rough_mode(self):
        self.cup["rough_estimate"] = {"max_spread": 5}
        self.assertStrictExclusion(self.run_projection(), "wide_spread")
        self.quotes = quotes()
        self.assertEqual(self.row(self.run_projection())["state"], "full")


class TestPrivacyGate(Case):
    def refuse(self, **changes):
        self.season = season(**changes)
        with self.assertRaises(PrivacyViolationError) as ctx:
            self.run_projection()
        for pick in ("Ants", "Bees", "Cats", "Yes"):
            self.assertNotIn(pick, str(ctx.exception))

    def test_unrevealed_seasons_are_refused(self):
        for status in ("planning", "picks_open", "open", "locked", "closed", "mystery"):
            self.refuse(status=status)
        self.refuse(picks_revealed=False)
        self.refuse(reveal_authorization=None)
        self.refuse(reveals_at="2099-01-01T00:00:00Z")

    def test_a_future_now_does_not_unlock_a_reveal(self):
        self.now = dt.datetime(2100, 1, 1, tzinfo=dt.timezone.utc)
        self.quotes = quotes(now=self.now)
        self.refuse(reveals_at="2099-01-01T00:00:00Z",
                    reveal_authorization={"approved_by": "X", "approved_at": "2026-11-01T23:00:00Z"})

    def test_refused_even_without_picks(self):
        self.picks = {}
        self.refuse(status="locked")

    def test_output_never_prints(self):
        import contextlib
        import io
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
            self.run_projection()
        self.assertEqual(buffer.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
