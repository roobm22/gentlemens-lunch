"""Probability quality rules (scripts/probabilities.py). Synthetic quotes only; no network.

  python3 -m unittest discover -s scripts/tests -p "test_probabilities.py" -v
"""
from __future__ import annotations

import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _probability_fixtures import (  # noqa: E402
    FINAL, NOW, ROUGH_BLOCK, SETTINGS, SETTINGS_BLOCK, TEAMS, THIN_SUM, WIN, at, books, by_id, change, market_id,
    quote, quotes, settle, without,
)
import probabilities as P  # noqa: E402

WINNERS = {a: market_id("WIN", a) for a in TEAMS}
FINALISTS = {a: market_id("FINAL", a) for a in TEAMS}


def one(**changes):
    mid = changes.pop("mid", 0.40)
    return P.market_probability([quote("M", mid, **changes)], SETTINGS, NOW)


def event(rows, markets=WINNERS, places=1):
    return P.evaluate_event(markets, by_id(rows), places, SETTINGS, NOW)


class TestMarket(unittest.TestCase):
    def assertUnavailable(self, result, state):
        self.assertEqual(result.state, state)
        self.assertIsNone(result.value)  # never 0 as a stand-in
        self.assertFalse(result.usable)

    def test_midpoint(self):
        result = one(bid=0.38, ask=0.42)
        self.assertEqual(result.state, "ok")
        self.assertAlmostEqual(result.value, 0.40)
        self.assertAlmostEqual(result.midpoint, 0.40)
        self.assertFalse(result.normalized)

    def test_spread_limit_is_inclusive(self):
        for bid, ask in ((0.40, 0.45), (0.42, 0.47), (0.01, 0.06)):
            self.assertEqual(one(bid=bid, ask=ask).state, "ok", (bid, ask))
        self.assertUnavailable(one(bid=0.40, ask=0.46), "wide_spread")

    def test_missing_ask_never_falls_back_to_last_price(self):
        for changes in ({"ask": None}, {"ask": 1}, {"ask": 1.5}, {"bid": None, "ask": None}):
            result = one(last_price=0.4, **changes)
            self.assertUnavailable(result, "low_liquidity")
            self.assertIsNone(result.midpoint, changes)  # so its event is incomplete

    def test_bid_zero_or_missing_is_a_price(self):
        for bid in (0, 0.0, None):
            for ask in (0.01, 0.03, 0.05):
                result = one(bid=bid, ask=ask)
                self.assertEqual(result.state, "ok", (bid, ask))
                self.assertAlmostEqual(result.value, ask / 2)
            over = one(bid=bid, ask=0.06)  # the spread is the whole ask
            self.assertUnavailable(over, "wide_spread")
            self.assertAlmostEqual(over.midpoint, 0.03)

    def test_failing_only_spread_or_floor_keeps_the_midpoint(self):
        for result in (one(bid=0.30, ask=0.50), one(bid=0.39, ask=0.41, volume=0, open_interest=0)):
            self.assertIsNone(result.value)
            self.assertAlmostEqual(result.midpoint, 0.40)
            self.assertIsNotNone(result.retrieved_at)

    def test_crossed_or_out_of_range(self):
        self.assertUnavailable(one(bid=0.45, ask=0.40), "inconsistent")
        self.assertUnavailable(one(bid=0, ask=0), "inconsistent")
        self.assertUnavailable(one(bid=-0.1, ask=0.02), "inconsistent")
        self.assertUnavailable(one(bid=float("nan"), ask=0.4), "inconsistent")

    def test_tight_spread_alone_is_not_liquidity(self):
        self.assertUnavailable(one(volume=99, open_interest=99), "low_liquidity")
        self.assertUnavailable(one(volume=None, open_interest=None), "low_liquidity")
        self.assertEqual(one(volume=100, open_interest=None).state, "ok")
        self.assertEqual(one(volume=None, open_interest=100).state, "ok")

    def test_age(self):
        self.assertEqual(one(minutes_ago=180).state, "ok")
        stale = one(minutes_ago=181)
        self.assertEqual((stale.state, stale.usable), ("stale", True))
        self.assertEqual(one(minutes_ago=24 * 60).state, "stale")
        self.assertUnavailable(one(minutes_ago=24 * 60 + 1), "expired")

    def test_age_runs_from_the_providers_time(self):
        self.assertEqual(one(updated_time=at(240), retrieved_at=at(1)).state, "stale")
        self.assertUnavailable(one(updated_time=at(25 * 60), retrieved_at=at(1)), "expired")
        from_retrieval = one(updated_time=None)
        self.assertEqual((from_retrieval.state, from_retrieval.flags), ("ok", ("age_from_retrieval",)))

    def test_bad_times(self):
        self.assertUnavailable(one(retrieved_at=None), "inconsistent")
        self.assertUnavailable(one(updated_time="yesterday"), "inconsistent")
        self.assertUnavailable(one(retrieved_at="2027-03-01T11:00:00"), "inconsistent")  # no zone
        self.assertUnavailable(one(retrieved_at=at(-30)), "inconsistent")  # future

    def test_status(self):
        self.assertEqual(one(status="active").state, "ok")
        self.assertUnavailable(one(status="closed"), "closed_market")
        self.assertUnavailable(one(status="settled"), "settled_market")
        paused = one(status="initialized")
        self.assertUnavailable(paused, "closed_market")
        self.assertIn("not_open", paused.flags)

    def test_settlement_results(self):
        for result, state, value in (("no", "eliminated_per_market", 0.0), ("yes", "settled_yes_per_market", 1.0)):
            got = one(status="settled", result=result, bid=None, ask=None)
            self.assertEqual((got.state, got.value, got.midpoint, got.usable), (state, value, None, True))
            self.assertIn(state, got.flags)
            self.assertIn("not an official result", got.reason)

    def test_settlement_age_runs_from_retrieval(self):
        kwargs = {"status": "settled", "result": "no"}
        self.assertEqual(one(updated_time=at(90 * 24 * 60), retrieved_at=at(1), **kwargs).value, 0.0)
        self.assertIn("stale", one(updated_time=at(300), retrieved_at=at(300), **kwargs).flags)
        self.assertUnavailable(one(retrieved_at=at(25 * 60), **kwargs), "expired")
        self.assertUnavailable(one(retrieved_at=None, **kwargs), "inconsistent")

    def test_no_value_is_assumed_without_a_settlement(self):
        self.assertUnavailable(one(status="settled", result=None), "settled_market")
        self.assertUnavailable(one(status="closed", result="no"), "closed_market")
        self.assertUnavailable(one(status="closed", result="yes"), "closed_market")
        self.assertUnavailable(one(status="open", result="no"), "inconsistent")

    def test_missing_and_duplicate(self):
        self.assertUnavailable(P.market_probability([], SETTINGS, NOW), "missing_market")
        twice = [quote("M", 0.4), quote("M", 0.5)]
        self.assertUnavailable(P.market_probability(twice, SETTINGS, NOW), "ambiguous_mapping")

    def test_quote_rows_are_strict(self):
        row = {f: getattr(quote("M", 0.4), f) for f in P.QUOTE_FIELDS}
        self.assertEqual(P.quote_from_dict(row), quote("M", 0.4))
        for bad in ({**row, "extra": 1}, {k: v for k, v in row.items() if k != "bid"}, {**row, "market_id": ""}, [],
                    {k: v for k, v in row.items() if k != "result"}, {**row, "result": "scalar"},
                    {**row, "result": ""}):
            with self.assertRaises(ValueError):
                P.quote_from_dict(bad)

    def test_value_and_state_cannot_disagree(self):
        with self.assertRaises(ValueError):
            P.Probability(state="missing_market", value=0.0)
        with self.assertRaises(ValueError):
            P.Probability(state="ok")


class TestEvent(unittest.TestCase):
    def test_complete_set_normalizes_and_keeps_the_midpoint(self):
        wide = {a: round(m * 1.1, 4) for a, m in WIN.items()}  # sums to 1.10
        result = event(quotes(win=wide))
        self.assertEqual(result.state, "ok")
        self.assertAlmostEqual(result.midpoint_sum, 1.10)
        self.assertAlmostEqual(sum(p.value for p in result.outcomes.values()), 1.0)
        for answer, p in result.outcomes.items():
            self.assertTrue(p.normalized)
            self.assertAlmostEqual(p.midpoint, wide[answer])
            self.assertAlmostEqual(p.value, wide[answer] / 1.10)

    def test_finalists_sum_to_two(self):
        result = event(quotes(), FINALISTS, places=2)
        self.assertEqual(result.state, "ok")
        self.assertAlmostEqual(sum(p.value for p in result.outcomes.values()), 2.0)
        self.assertEqual(event(quotes(), FINALISTS, places=1).state, "inconsistent")

    def test_sum_outside_the_band(self):
        for factor, state in ((0.90, "ok"), (1.20, "ok"), (0.85, "inconsistent"), (1.25, "inconsistent")):
            result = event(quotes(win={a: round(m * factor, 4) for a, m in WIN.items()}))
            self.assertEqual(result.state, state, factor)
            if state != "ok":
                self.assertTrue(all(p.value is None for p in result.outcomes.values()))

    def test_normalized_value_over_one(self):
        result = event(quotes(final={"Ants": 0.45, "Bees": 0.97, "Cats": 0.30, "Dogs": 0.10}), FINALISTS, places=2)
        self.assertEqual(result.state, "inconsistent")

    def test_one_missing_midpoint_leaves_the_set_unnormalized(self):
        cases = (
            (without(quotes(), "WIN", "Dogs"), "missing_market"),
            (quotes() + [quote(market_id("WIN", "Dogs"), 0.10)], "ambiguous_mapping"),
            (change(quotes(), "WIN", "Dogs", ask=None), "low_liquidity"),
            (change(quotes(), "WIN", "Dogs", bid=0.12, ask=0.08), "inconsistent"),
            (change(quotes(), "WIN", "Dogs", retrieved_at="soon"), "inconsistent"),
            (change(quotes(), "WIN", "Dogs", status="closed"), "closed_market"),
            (change(quotes(), "WIN", "Dogs", status="initialized"), "closed_market"),
            (change(quotes(), "WIN", "Dogs", status="settled"), "settled_market"),
            (change(quotes(), "WIN", "Dogs", updated_time=at(30 * 60)), "expired"),
        )
        for rows, state in cases:
            result = event(rows)
            self.assertEqual(result.state, state)
            self.assertTrue(all(p.value is None and p.state != "ok" for p in result.outcomes.values()), state)
            self.assertEqual(result.own["Ants"].state, "ok")  # judged on its own, still not published

    def test_stale_member_makes_the_set_stale_and_dates_it(self):
        old = at(240)
        result = event(change(quotes(), "WIN", "Dogs", updated_time=old))
        self.assertEqual(result.state, "stale")
        self.assertTrue(all(p.state == "stale" for p in result.outcomes.values()))
        self.assertEqual(result.outcomes["Ants"].observed_at, dt.datetime.fromisoformat(old))

    def test_mixed_observation_windows(self):
        result = event(change(quotes(), "WIN", "Dogs", retrieved_at=at(90), updated_time=at(90)))
        self.assertEqual(result.state, "inconsistent")

    def test_empty_and_duplicated_mappings(self):
        self.assertEqual(event(quotes(), {}).state, "missing_market")
        self.assertEqual(event(quotes(), {"Ants": "SYN-WIN-ANTS", "Bees": "SYN-WIN-ANTS"}).state,
                         "ambiguous_mapping")


class TestNormalizationEligibility(unittest.TestCase):
    """A counted midpoint and a usable pick are separate questions."""

    def test_wide_or_thin_outcome_counts_but_has_no_value(self):
        for changes, state in (({"bid": 0.05, "ask": 0.15}, "wide_spread"),
                               ({"volume": 0, "open_interest": 0}, "low_liquidity")):
            result = event(change(quotes(), "WIN", "Dogs", **changes))
            self.assertEqual(result.state, "ok")
            self.assertAlmostEqual(result.midpoint_sum, 1.0)  # Dogs' 0.10 is in it
            self.assertEqual((result.outcomes["Dogs"].state, result.outcomes["Dogs"].value), (state, None))
            self.assertAlmostEqual(result.outcomes["Ants"].value, 0.23)

    def test_a_stale_counted_outcome_makes_the_set_stale(self):
        result = event(change(quotes(), "WIN", "Dogs", volume=0, open_interest=0, updated_time=at(240)))
        self.assertEqual((result.state, result.outcomes["Ants"].state), ("stale", "stale"))
        self.assertEqual(result.outcomes["Ants"].observed_at, dt.datetime.fromisoformat(at(240)))

    def test_thirty_two_outcomes_with_long_shots(self):
        teams = [f"T{i:02d}" for i in range(32)]
        contenders = (0.22, 0.18, 0.12, 0.09, 0.07, 0.05, 0.04, 0.03)  # 0.80
        rows = [quote(market_id("WIN", t), m) for t, m in zip(teams, contenders)]
        asks = [(0.01, 0.02, 0.03)[i % 3] for i in range(24)]  # midpoints add 0.24
        rows += [quote(market_id("WIN", t), 0.01, bid=0 if i % 2 else None, ask=a)
                 for i, (t, a) in enumerate(zip(teams[8:], asks))]
        result = event(rows, {t: market_id("WIN", t) for t in teams})
        self.assertEqual(result.state, "ok")
        self.assertAlmostEqual(result.midpoint_sum, 1.04)
        self.assertTrue(all(p.usable for p in result.outcomes.values()))
        self.assertAlmostEqual(sum(p.value for p in result.outcomes.values()), 1.0)
        self.assertAlmostEqual(result.outcomes["T08"].value, 0.005 / 1.04)

    def test_an_incomplete_set_is_never_normalized(self):
        wide = {a: round(m * 1.1, 4) for a, m in WIN.items()}
        result = event(without(quotes(win=wide), "WIN", "Dogs"))
        self.assertEqual(result.state, "missing_market")
        self.assertIsNone(result.midpoint_sum)
        self.assertTrue(all(p.value is None and not p.normalized for p in result.outcomes.values()))


class TestSettledEvents(unittest.TestCase):
    def test_eliminated_outcome_is_a_known_zero(self):
        rows = settle(quotes(win={"Ants": 0.26, "Bees": 0.44, "Cats": 0.33, "Dogs": 0.10}), "WIN", "Dogs", "no")
        result = event(rows)
        self.assertEqual(result.state, "ok")
        dogs = result.outcomes["Dogs"]
        self.assertEqual((dogs.state, dogs.value), ("eliminated_per_market", 0.0))
        self.assertAlmostEqual(result.midpoint_sum, 1.03)  # the unsettled part only
        self.assertAlmostEqual(result.outcomes["Ants"].value, 0.26 / 1.03)
        self.assertAlmostEqual(sum(p.value for p in result.outcomes.values()), 1.0)

    def test_the_band_applies_to_the_unsettled_part(self):
        finalists = {"Ants": 0.50, "Bees": 0.99, "Cats": 0.60, "Dogs": 0.10}
        rows = settle(quotes(final=finalists), "FINAL", "Bees", "yes")
        # One place left: 1.20 of unsettled midpoints is inside 0.90-1.20 times 1.
        result = event(rows, FINALISTS, places=2)
        self.assertEqual(result.state, "ok")
        self.assertEqual(result.outcomes["Bees"].value, 1.0)  # exact, never rescaled
        self.assertAlmostEqual(result.outcomes["Ants"].value, 0.50 / 1.20)
        self.assertAlmostEqual(sum(p.value for p in result.outcomes.values()), 2.0)
        # 0.80 is outside it, though the total of 1.80 would be inside 0.90-1.20 times 2.
        low = settle(quotes(final={**finalists, "Ants": 0.10}), "FINAL", "Bees", "yes")
        self.assertEqual(event(low, FINALISTS, places=2).state, "inconsistent")

    def test_finalists_decided(self):
        rows = quotes()
        for team, result in (("Ants", "no"), ("Bees", "yes"), ("Cats", "yes"), ("Dogs", "no")):
            rows = settle(rows, "FINAL", team, result)
        result = event(rows, FINALISTS, places=2)
        self.assertEqual(result.state, "ok")
        self.assertEqual({a: p.value for a, p in result.outcomes.items()},
                         {"Ants": 0.0, "Bees": 1.0, "Cats": 1.0, "Dogs": 0.0})

    def test_impossible_settlements(self):
        def finalists(**results):
            rows = quotes()
            for team, result in results.items():
                rows = settle(rows, "FINAL", team, result)
            return event(rows, FINALISTS, places=2)

        for result in (finalists(Ants="yes", Bees="yes", Cats="yes", Dogs="no"),     # three finalists
                       finalists(Ants="no", Bees="yes", Cats="no", Dogs="no"),       # one finalist
                       finalists(Bees="yes", Cats="yes")):                           # others still priced
            self.assertEqual(result.state, "inconsistent")
            self.assertTrue(all(p.value is None for p in result.outcomes.values()))

    def test_closed_but_unsettled_makes_the_set_incomplete(self):
        result = event(change(quotes(), "WIN", "Dogs", status="closed", result=None))
        self.assertEqual(result.state, "closed_market")
        self.assertTrue(all(p.value is None for p in result.outcomes.values()))

    def test_a_failed_set_publishes_no_settled_value_either(self):
        result = event(without(settle(quotes(), "WIN", "Dogs", "no"), "WIN", "Cats"))
        self.assertEqual((result.state, result.outcomes["Dogs"].value), ("missing_market", None))


ROUGH = P.load_rough_settings(ROUGH_BLOCK)


def rough(rows, markets=WINNERS, places=1):
    strict = P.evaluate_event(markets, by_id(rows), places, SETTINGS, NOW)
    return P.rough_event(strict, markets, by_id(rows), places, ROUGH, SETTINGS, NOW)


class TestRoughEvent(unittest.TestCase):
    def test_bid_zero_counts_as_zero_and_the_rest_rescale_to_the_places(self):
        self.assertEqual(event(books()).state, "inconsistent")
        result = rough(books())
        self.assertEqual(result.state, "ok")
        self.assertAlmostEqual(result.midpoint_sum, THIN_SUM)  # Dogs' 0.025 is not in it
        self.assertAlmostEqual(result.outcomes["Ants"].value, 0.46 / THIN_SUM)
        self.assertAlmostEqual(result.outcomes["Bees"].value, 0.32 / THIN_SUM)
        self.assertAlmostEqual(result.outcomes["Ants"].midpoint, 0.46)
        self.assertAlmostEqual(sum(p.value for p in result.outcomes.values() if p.usable), 1.0)
        for answer in ("Ants", "Bees", "Cats"):
            self.assertIn(P.ROUGH_ESTIMATE, result.outcomes[answer].flags)
            self.assertTrue(result.outcomes[answer].normalized)
        self.assertIsNone(result.outcomes["Dogs"].value)  # never a stand-in 0

    def test_band_edges(self):
        # Two priced teams and two nobody bids on: the priced midpoints are the whole sum.
        for low, high, passes in ((0.40, 0.40, True), (0.80, 0.80, True), (0.39, 0.40, False),
                                  (0.80, 0.81, False)):
            rows = books(Ants=(low - 0.05, low + 0.05), Bees=(high - 0.05, high + 0.05),
                         Cats=(0.0, 0.05), Dogs=(0.0, 0.05))
            result = rough(rows)
            self.assertEqual(result is not None, passes, (low, high))
            if passes:
                self.assertAlmostEqual(sum(p.value for p in result.outcomes.values() if p.usable), 1.0)

    def test_a_market_needs_a_bid_a_rough_spread_and_the_liquidity_floor(self):
        for changes in ({"bid": 0.0, "ask": 0.30}, {"bid": None, "ask": 0.30}, {"bid": 0.13, "ask": 0.44},
                        {"volume": 99, "open_interest": 99}, {"volume": None, "open_interest": None}):
            result = rough(change(books(), "WIN", "Bees", **changes))
            self.assertIsNone(result.outcomes["Bees"].value, changes)
            self.assertTrue(result.outcomes["Ants"].usable, changes)
        for changes in ({"bid": 0.17, "ask": 0.47}, {"volume": 100, "open_interest": 0},
                        {"volume": 0, "open_interest": 100}):
            self.assertTrue(rough(change(books(), "WIN", "Bees", **changes)).outcomes["Bees"].usable, changes)

    def test_a_missing_ask_counts_as_zero_only_with_a_bid_of_zero(self):
        rows = change(books(), "WIN", "Dogs", ask=None)
        self.assertEqual(event(rows).state, "low_liquidity")
        self.assertAlmostEqual(rough(rows).midpoint_sum, THIN_SUM)
        for bid in (0.02, None):  # someone bids, or the bid could not be read
            self.assertIsNone(rough(change(books(), "WIN", "Dogs", ask=None, bid=bid)))

    def test_other_failures_are_never_overridden(self):
        cases = (
            without(books(), "WIN", "Dogs"),
            books() + books()[:1],
            change(books(), "WIN", "Dogs", bid=0.12, ask=0.08),
            change(books(), "WIN", "Dogs", ask=1.2, bid=1.1),
            change(books(), "WIN", "Dogs", status="closed"),
            change(books(), "WIN", "Dogs", status="initialized"),
            change(books(), "WIN", "Dogs", status="settled"),
            change(books(), "WIN", "Dogs", updated_time=at(30 * 60)),
            change(books(), "WIN", "Dogs", retrieved_at="soon"),
            change(books(), "WIN", "Cats", retrieved_at=at(90), updated_time=at(90)),
            # No ask fails the strict event before its window check, so rough mode checks it.
            change(books(), "WIN", "Dogs", ask=None, retrieved_at=at(90), updated_time=at(90)),
        )
        for i, rows in enumerate(cases):
            self.assertIsNone(rough(rows), i)

    def test_settlements_keep_their_exact_values(self):
        result = rough(settle(books(Ants=(0.40, 0.60)), "WIN", "Cats", "no"))
        self.assertEqual((result.outcomes["Cats"].state, result.outcomes["Cats"].value), (P.ELIMINATED, 0.0))
        self.assertNotIn(P.ROUGH_ESTIMATE, result.outcomes["Cats"].flags)
        self.assertAlmostEqual(result.outcomes["Ants"].value, 0.50 / (0.50 + 0.32))
        self.assertIsNone(rough(settle(books(), "WIN", "Cats", "no")))  # 0.78 left: under the band
        self.assertIsNone(rough(settle(settle(books(), "WIN", "Cats", "yes"), "WIN", "Ants", "yes")))

    def test_stale_quotes_stay_labelled(self):
        result = rough(change(books(), "WIN", "Dogs", updated_time=at(240)))
        self.assertEqual((result.state, result.outcomes["Ants"].state), ("stale", "stale"))
        self.assertEqual(result.outcomes["Ants"].observed_at, dt.datetime.fromisoformat(at(240)))

    def test_runner_up_rounds_carry_the_flag(self):
        win = rough(books()).outcomes["Ants"]
        second = P.derive_runner_up_from_rounds(win, 7, SETTINGS)
        self.assertAlmostEqual(second.value, win.value ** (6 / 7) - win.value)
        self.assertLessEqual({P.ROUGH_ESTIMATE, P.RUNNER_UP_ESTIMATED}, set(second.flags))

    def test_settings_problems(self):
        self.assertEqual(P.rough_settings_problems(ROUGH_BLOCK), [])
        for bad in (None, [], {}, {"max_spread": 0.3}, {**ROUGH_BLOCK, "extra": 1},
                    {**ROUGH_BLOCK, "max_spread": 0}, {**ROUGH_BLOCK, "max_spread": 1},
                    {**ROUGH_BLOCK, "max_spread": "0.3"}, {**ROUGH_BLOCK, "max_spread": True},
                    {**ROUGH_BLOCK, "event_sum_band": [0.8]}, {**ROUGH_BLOCK, "event_sum_band": [1.1, 1.6]},
                    {**ROUGH_BLOCK, "event_sum_band": [0, 1.6]}, {**ROUGH_BLOCK, "event_sum_band": [0.8, 0.9]},
                    {**ROUGH_BLOCK, "event_sum_band": [0.8, float("inf")]}):
            self.assertTrue(P.rough_settings_problems(bad), bad)
        with self.assertRaises(ValueError):
            P.load_rough_settings({})


class TestRunnerUp(unittest.TestCase):
    def derive(self, win, final, **final_changes):
        w = P.market_probability([quote("W", win)], SETTINGS, NOW)
        f = P.market_probability([quote("F", final, **final_changes)], SETTINGS, NOW)
        return P.derive_runner_up(w, f, SETTINGS)

    def test_finalist_minus_winner(self):
        result = self.derive(WIN["Ants"], FINAL["Ants"])
        self.assertEqual(result.state, "ok")
        self.assertAlmostEqual(result.value, 0.14)
        self.assertEqual(result.flags, ())

    def test_small_negative_is_clipped_and_labelled(self):
        for final in (0.39, 0.38):  # -1 and exactly -2 points
            result = self.derive(0.40, final)
            self.assertEqual((result.state, result.value), ("ok", 0.0))
            self.assertIn("clipped_minor_inconsistency", result.flags)
            self.assertTrue(result.reason)

    def test_large_negative_is_inconsistent(self):
        result = self.derive(0.40, 0.37)
        self.assertEqual((result.state, result.value), ("inconsistent", None))

    def test_equal_prices_are_not_flagged(self):
        self.assertEqual(self.derive(0.40, 0.40).flags, ())

    def test_unusable_source_and_windows(self):
        self.assertEqual(self.derive(0.2, 0.5, volume=0, open_interest=0).state, "low_liquidity")
        self.assertEqual(self.derive(0.2, 0.5, minutes_ago=100).state, "inconsistent")
        self.assertEqual(self.derive(0.2, 0.5, minutes_ago=60, updated_time=at(300)).state, "stale")

    def test_eliminated_finalist_with_open_positive_win_is_inconsistent(self):
        w = P.market_probability([quote("W", 0.015, bid=0.01, ask=0.02)], SETTINGS, NOW)
        f = P.market_probability([quote("F", 0.01, status="settled", result="no")], SETTINGS, NOW)
        result = P.derive_runner_up(w, f, SETTINGS)
        self.assertEqual((result.state, result.value), ("inconsistent", None))


class TestSettings(unittest.TestCase):
    def test_defaults_load(self):
        self.assertEqual(SETTINGS.event_sum_per_place, (0.90, 1.20))

    def test_problems(self):
        for changes in ({"max_spread": "5"}, {"event_sum_per_place": [1.1, 1.2]}, {"stale_after_hours": 30},
                        {"min_comparable_questions": 0}, {"extra": 1}):
            with self.assertRaises(ValueError):
                P.load_settings({**SETTINGS_BLOCK, **changes})
        with self.assertRaises(ValueError):
            P.load_settings({k: v for k, v in SETTINGS_BLOCK.items() if k != "max_spread"})
        with self.assertRaises(ValueError):
            P.load_settings(None)


class TestApproximationsAndCombine(unittest.TestCase):
    def _prob(self, val, state=P.OK, flags=()):
        return P.Probability(state=state, value=val, normalized=True, observed_at=NOW, retrieved_at=NOW, flags=flags)

    def test_runner_up_from_final_four(self):
        # P(title)=0.16, P(region)=0.64 -> P(final)=sqrt(0.16*0.64)=0.32 -> runner-up=0.16
        ru = P.derive_runner_up_from_final_four(self._prob(0.16), self._prob(0.64), SETTINGS)
        self.assertEqual(ru.state, P.OK)
        self.assertAlmostEqual(ru.value, 0.16)
        self.assertIn(P.RUNNER_UP_ESTIMATED, ru.flags)
        # Inconsistent when Final Four is far below winning
        bad = P.derive_runner_up_from_final_four(self._prob(0.30), self._prob(0.10), SETTINGS)
        self.assertEqual(bad.state, P.INCONSISTENT)

    def test_runner_up_from_knockout_rounds(self):
        # P(title)=0.16, k=4 -> P(final)=0.16^(3/4) -> runner-up = 0.16^0.75 - 0.16
        ru = P.derive_runner_up_from_rounds(self._prob(0.16), 4, SETTINGS)
        self.assertEqual(ru.state, P.OK)
        self.assertAlmostEqual(ru.value, 0.16 ** 0.75 - 0.16)
        self.assertIn(P.RUNNER_UP_ESTIMATED, ru.flags)
        # Eliminated/zero stays 0
        z = P.derive_runner_up_from_rounds(self._prob(0.0, state=P.ELIMINATED, flags=(P.ELIMINATED,)), 4, SETTINGS)
        self.assertEqual(z.value, 0.0)
        with self.assertRaises(ValueError):
            P.derive_runner_up_from_rounds(self._prob(0.16), 1, SETTINGS)

    def test_runner_up_equal_to_win(self):
        ru = P.derive_runner_up_equal_to_win(self._prob(0.20))
        self.assertEqual(ru.state, P.OK)
        self.assertAlmostEqual(ru.value, 0.20)
        self.assertIn(P.RUNNER_UP_ESTIMATED, ru.flags)
        stale = P.derive_runner_up_equal_to_win(self._prob(0.15, state=P.STALE))
        self.assertEqual(stale.state, P.STALE)
        self.assertAlmostEqual(stale.value, 0.15)
        self.assertIn(P.RUNNER_UP_ESTIMATED, stale.flags)
        z = P.derive_runner_up_equal_to_win(self._prob(0.0, state=P.ELIMINATED, flags=(P.ELIMINATED,)))
        self.assertEqual(z.value, 0.0)
        self.assertIn(P.ELIMINATED, z.flags)
        unusable = P.derive_runner_up_equal_to_win(P.unavailable(P.WIDE_SPREAD, "wide"))
        self.assertEqual((unusable.state, unusable.value), (P.WIDE_SPREAD, None))

    def test_combine_mutually_exclusive(self):
        combined = P.combine_mutually_exclusive([self._prob(0.51), self._prob(0.065)], SETTINGS)
        self.assertEqual(combined.state, P.OK)
        self.assertAlmostEqual(combined.value, 0.575)


if __name__ == "__main__":
    unittest.main()
