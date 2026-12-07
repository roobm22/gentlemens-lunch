"""Market calendars and freshness, against the calendars in data_sources.json.

  python3 -m unittest discover -s scripts/tests -p "test_market_freshness.py" -v

Observation times are synthetic. No prices, picks or network.
"""
from __future__ import annotations

import datetime as dt
import sys
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import market_hours  # noqa: E402
import observations  # noqa: E402
import sources  # noqa: E402

ET = ZoneInfo("America/New_York")
REGISTRY = sources.load_registry()


def et(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text).replace(tzinfo=ET)


class FreshnessCase(unittest.TestCase):
    instrument = "aapl_price"

    def state(self, observed: str, now: str, instrument: str | None = None) -> str:
        return observations.freshness_of(
            REGISTRY["instruments"][instrument or self.instrument], retrieved_at=None, now=et(now),
            observed_at=et(observed).isoformat(), calendars=REGISTRY["calendars"])[0]

    def assertStates(self, observed: str, expected: dict[str, str], instrument: str | None = None):
        for now, state in expected.items():
            with self.subTest(observed=observed, now=now):
                self.assertEqual(self.state(observed, now, instrument), state)


class TestStocks(FreshnessCase):
    def test_stale_after_two_trading_hours(self):
        self.assertStates("2027-03-02T10:00", {"2027-03-02T11:59": "fresh", "2027-03-02T12:00": "fresh",
                                               "2027-03-02T12:01": "stale"})

    def test_overnight_close_is_not_stale(self):
        self.assertStates("2027-03-02T16:00", {"2027-03-02T20:00": "closed_market",
                                               "2027-03-03T09:29": "closed_market",
                                               "2027-03-03T09:31": "fresh", "2027-03-03T11:31": "stale"})

    def test_weekend(self):
        self.assertStates("2027-03-05T16:00", {"2027-03-06T12:00": "closed_market",
                                               "2027-03-07T23:00": "closed_market",
                                               "2027-03-08T11:00": "fresh", "2027-03-08T11:31": "stale"})

    def test_nyse_holiday(self):
        # Monday 2027-01-18 is Martin Luther King Jr. Day.
        self.assertStates("2027-01-15T16:00", {"2027-01-18T12:00": "closed_market",
                                               "2027-01-19T10:00": "fresh", "2027-01-19T12:00": "stale"})

    def test_early_close(self):
        # Friday 2026-11-27 closes at 1:00 pm.
        self.assertStates("2026-11-27T13:00", {"2026-11-27T15:30": "closed_market"})

    def test_value_from_before_the_close_goes_stale_while_closed(self):
        self.assertStates("2027-03-02T10:00", {"2027-03-02T20:00": "stale", "2027-03-06T12:00": "stale"})

    def test_a_value_two_sessions_old_is_stale_while_closed(self):
        self.assertStates("2027-03-04T16:00", {"2027-03-06T12:00": "stale"})

    def test_clock_change(self):
        # US daylight time starts Sunday 2027-03-14.
        self.assertStates("2027-03-12T16:00", {"2027-03-14T12:00": "closed_market",
                                               "2027-03-15T11:00": "fresh", "2027-03-15T11:31": "stale"})


class TestFutures(FreshnessCase):
    instrument = "gold_front_month"

    def test_daily_break(self):
        self.assertStates("2027-03-02T17:00", {"2027-03-02T17:30": "closed_market",
                                               "2027-03-02T19:00": "fresh", "2027-03-02T20:01": "stale"})

    def test_last_trade_seconds_before_the_close_is_the_close(self):
        self.assertStates("2027-03-02T16:59:58", {"2027-03-02T17:30": "closed_market"})

    def test_break_does_not_count_as_trading_time(self):
        self.assertStates("2027-03-02T16:00", {"2027-03-02T17:30": "fresh", "2027-03-02T19:00": "fresh",
                                               "2027-03-02T19:01": "stale"})

    def test_weekend_reopens_sunday_evening(self):
        self.assertStates("2027-03-05T17:00", {"2027-03-06T12:00": "closed_market",
                                               "2027-03-07T17:59": "closed_market",
                                               "2027-03-07T19:00": "fresh", "2027-03-07T20:01": "stale"})

    def test_full_holiday(self):
        # Good Friday 2027-03-26.
        self.assertStates("2027-03-25T17:00", {"2027-03-26T12:00": "closed_market",
                                               "2027-03-28T19:00": "fresh"})

    def test_christmas_eve_early_close(self):
        # Christmas Eve 2026-12-24 halts at 13:45 ET.
        self.assertStates("2026-12-24T13:45", {"2026-12-24T15:00": "closed_market",
                                               "2026-12-25T12:00": "closed_market"})


class TestBitcoin(FreshnessCase):
    instrument = "bitcoin_usd"

    def test_wall_clock_on_a_weekend(self):
        self.assertStates("2027-03-06T10:00", {"2027-03-06T11:59": "fresh", "2027-03-06T12:01": "stale",
                                               "2027-03-07T10:00": "stale"})


class TestFedFunds(FreshnessCase):
    instrument = "fed_funds_upper"

    def check(self, checked: str, now: str) -> str:
        return observations.freshness_of(
            REGISTRY["instruments"][self.instrument], retrieved_at=et(checked).isoformat(), now=et(now),
            calendars=REGISTRY["calendars"])[0]

    def test_two_business_days_without_a_check(self):
        # Checked Friday 5 pm; the weekend does not count.
        self.assertEqual(self.check("2027-03-05T17:00", "2027-03-07T12:00"), "fresh")
        self.assertEqual(self.check("2027-03-05T17:00", "2027-03-09T16:59"), "fresh")
        self.assertEqual(self.check("2027-03-05T17:00", "2027-03-09T17:01"), "stale")

    def test_federal_holiday_does_not_count(self):
        # Columbus Day 2027-10-11: the Fed is closed although stocks trade.
        self.assertEqual(self.check("2027-10-08T17:00", "2027-10-12T17:30"), "fresh")
        self.assertEqual(self.check("2027-10-08T17:00", "2027-10-13T17:01"), "stale")


    def test_year_end_2027_calendar_coverage(self):
        # Calendar extends into Jan 2028 so year-end 2027 quotes and Fed checks do not report unknown.
        self.assertEqual(self.check("2027-12-29T09:00", "2027-12-30T12:00"), "fresh")
        self.assertEqual(
            observations.freshness_of(
                REGISTRY["instruments"]["aapl_price"], retrieved_at=None, now=et("2027-12-31T20:00"),
                observed_at=et("2027-12-31T16:00").isoformat(), calendars=REGISTRY["calendars"])[0],
            "closed_market",
        )

    def test_untimed_trading_hours_quote_is_unknown(self):
        state, note = observations.freshness_of(
            REGISTRY["instruments"]["aapl_price"], retrieved_at=et("2027-03-05T21:00").isoformat(),
            now=et("2027-03-06T12:00"), observed_at=None, calendars=REGISTRY["calendars"])
        self.assertEqual(state, "unknown")
        self.assertIn("observation time unknown", note)


class TestMeaningOfFreshness(unittest.TestCase):
    def of(self, observed, retrieved, now, iid="bitcoin_usd"):
        return observations.freshness_of(
            REGISTRY["instruments"][iid], retrieved_at=retrieved and et(retrieved).isoformat(), now=et(now),
            observed_at=observed and et(observed).isoformat(), calendars=REGISTRY["calendars"])

    def test_successful_retrieval_of_an_old_quote_is_stale(self):
        self.assertEqual(self.of("2027-03-01T10:00", "2027-03-03T10:00", "2027-03-03T10:01")[0], "stale")

    def test_unchanged_value_with_a_new_observation_is_fresh(self):
        # Freshness takes no value: an unchanged price observed again is simply recent.
        self.assertEqual(self.of("2027-03-03T10:00", "2027-03-03T10:00", "2027-03-03T11:00")[0], "fresh")

    def test_retrieval_time_stands_in_only_when_observation_is_unknown(self):
        state, note = self.of(None, "2027-03-03T10:00", "2027-03-03T11:00")
        self.assertEqual(state, "fresh")
        self.assertIn("measured from retrieval", note)

    def test_unknown_when_nothing_is_known_or_covered(self):
        self.assertEqual(self.of(None, None, "2027-03-03T11:00")[0], "unknown")
        state, note = self.of("2028-03-01T10:00", None, "2028-03-01T11:00", "aapl_price")
        self.assertEqual(state, "unknown")
        self.assertIn("does not cover", note)

    def test_limits_come_from_the_registry(self):
        wider = {**REGISTRY["instruments"]["bitcoin_usd"], "freshness": {"max_age": 6, "basis": "hours"}}
        observed = et("2027-03-03T10:00").isoformat()
        self.assertEqual(observations.freshness_of(wider, None, et("2027-03-03T15:00"), observed_at=observed,
                                                   calendars=REGISTRY["calendars"])[0], "fresh")

    def test_every_registered_instrument_can_be_judged(self):
        observed = et("2027-03-02T12:00")
        for iid, instrument in REGISTRY["instruments"].items():
            with self.subTest(iid):
                self.assertIsNotNone(market_hours.marks(REGISTRY["calendars"], instrument["calendar"],
                                                        observed, instrument["freshness"]))


if __name__ == "__main__":
    unittest.main()
