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
    FINAL, NOW, SETTINGS, SETTINGS_BLOCK, TEAMS, WIN, at, by_id, change, market_id, quote, quotes, without,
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

    def test_missing_side_never_falls_back_to_last_price(self):
        for changes in ({"bid": None}, {"ask": None}, {"bid": 0}, {"ask": 1}):
            self.assertUnavailable(one(last_price=0.4, **changes), "low_liquidity")

    def test_crossed_or_out_of_range(self):
        self.assertUnavailable(one(bid=0.45, ask=0.40), "inconsistent")
        self.assertUnavailable(one(bid=0.40, ask=1.5), "inconsistent")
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

    def test_missing_and_duplicate(self):
        self.assertUnavailable(P.market_probability([], SETTINGS, NOW), "missing_market")
        twice = [quote("M", 0.4), quote("M", 0.5)]
        self.assertUnavailable(P.market_probability(twice, SETTINGS, NOW), "ambiguous_mapping")

    def test_quote_rows_are_strict(self):
        row = {f: getattr(quote("M", 0.4), f) for f in P.QUOTE_FIELDS}
        self.assertEqual(P.quote_from_dict(row), quote("M", 0.4))
        for bad in ({**row, "extra": 1}, {k: v for k, v in row.items() if k != "bid"}, {**row, "market_id": ""}, []):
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

    def test_one_bad_market_leaves_the_set_unnormalized(self):
        cases = (
            (without(quotes(), "WIN", "Dogs"), "missing_market"),
            (change(quotes(), "WIN", "Dogs", bid=0.02, ask=0.12), "wide_spread"),
            (change(quotes(), "WIN", "Dogs", volume=0, open_interest=0), "low_liquidity"),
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


if __name__ == "__main__":
    unittest.main()
