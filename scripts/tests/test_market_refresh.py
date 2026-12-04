"""Market refresh keeps last-known observations through partial outages (GL-11).

  python3 -m unittest discover -s scripts/tests -p "test_market_refresh.py" -v
"""
from __future__ import annotations

import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fetch_prices  # noqa: E402
import weekly_snapshot  # noqa: E402

DAY1 = dt.datetime(2026, 12, 3, 21, 35, tzinfo=dt.timezone.utc)
DAY2 = dt.datetime(2026, 12, 4, 21, 35, tzinfo=dt.timezone.utc)
SYMS, CAPS = ["AAPL", "GC=F"], ["MSFT", "NVDA"]


class TestMergeObservations(unittest.TestCase):
    def setUp(self):
        self.day1 = fetch_prices.merge_observations(
            {"start": {"date": "2026-12-08", "values": {"AAPL": 200}}}, SYMS, CAPS,
            {"AAPL": 250.0, "GC=F": 2900.0}, {"MSFT": 3, "NVDA": 4}, DAY1)

    def test_complete_refresh(self):
        self.assertEqual(self.day1["refresh"]["status"], "complete")
        self.assertEqual(self.day1["as_of"], "2026-12-03T21:35+00:00")
        self.assertEqual(self.day1["start"]["values"]["AAPL"], 200)  # starting prices untouched

    def test_partial_refresh_keeps_last_valid_value_and_its_date(self):
        day2 = fetch_prices.merge_observations(self.day1, SYMS, CAPS, {"AAPL": 255.0}, {"MSFT": 5}, DAY2)
        self.assertEqual(day2["latest"], {"AAPL": 255.0, "GC=F": 2900.0})
        self.assertEqual(day2["market_caps"], {"MSFT": 5, "NVDA": 4})
        self.assertEqual(day2["retrieved_at"]["latest"]["GC=F"], "2026-12-03T21:35+00:00")
        self.assertEqual(day2["retrieved_at"]["latest"]["AAPL"], "2026-12-04T21:35+00:00")
        self.assertEqual(day2["refresh"]["status"], "partial")
        self.assertEqual(day2["refresh"]["retained"], ["latest:GC=F", "market_caps:NVDA"])
        self.assertEqual(day2["as_of"], "2026-12-03T21:35+00:00")  # never fresher than the stalest quote

    def test_total_outage_changes_no_values(self):
        day2 = fetch_prices.merge_observations(self.day1, SYMS, CAPS, {}, {}, DAY2)
        self.assertEqual(day2["latest"], self.day1["latest"])
        self.assertEqual(day2["market_caps"], self.day1["market_caps"])
        self.assertEqual(day2["refresh"]["status"], "failed")
        self.assertEqual(day2["as_of"], self.day1["as_of"])

    def test_never_observed_symbol_is_missing_not_fabricated(self):
        out = fetch_prices.merge_observations({}, ["ANT"], [], {}, {}, DAY1)
        self.assertNotIn("ANT", out["latest"])
        self.assertEqual(out["refresh"]["missing"], ["latest:ANT"])

    def test_legacy_file_without_observation_times(self):
        legacy = {"as_of": "2026-12-01T21:06+00:00", "latest": {"AAPL": 240.0, "GC=F": 2800.0},
                  "market_caps": {"MSFT": 2, "NVDA": 3}}
        out = fetch_prices.merge_observations(legacy, SYMS, CAPS, {"AAPL": 250.0}, {"MSFT": 3, "NVDA": 4}, DAY2)
        self.assertEqual(out["retrieved_at"]["latest"]["GC=F"], "2026-12-01T21:06+00:00")
        self.assertEqual(out["as_of"], "2026-12-01T21:06+00:00")

    def test_retained_quote_with_unknown_age_is_not_called_fresh(self):
        out = fetch_prices.merge_observations({"latest": {"AAPL": 240.0}}, ["AAPL"], [], {}, {}, DAY2)
        self.assertEqual(out["latest"], {"AAPL": 240.0})
        self.assertNotIn("AAPL", out["retrieved_at"]["latest"])
        self.assertEqual(out["refresh"]["unknown_age"], ["latest:AAPL"])
        self.assertIsNone(out["as_of"])

    def test_invalid_quotes_are_rejected(self):
        self.assertFalse(fetch_prices._valid(float("nan")))
        self.assertFalse(fetch_prices._valid(0))
        self.assertTrue(fetch_prices._valid(1.5))

    def test_weekly_snapshot_reports_partial_refresh(self):
        day2 = fetch_prices.merge_observations(self.day1, SYMS, CAPS, {"AAPL": 255.0}, {"MSFT": 5}, DAY2)
        cats = [{"id": "aapl", "type": "closest", "live": {"kind": "price", "symbol": "AAPL"}},
                {"id": "gold", "type": "closest", "live": {"kind": "price", "symbol": "GC=F"}}]
        fresh = weekly_snapshot.assess_data_freshness({"status": "revealed"}, cats, {}, day2,
                                                      DAY2 + dt.timedelta(hours=1))
        self.assertEqual(fresh["status"], "partial")
        self.assertTrue(any("partial" in w for w in fresh["warnings"]))


if __name__ == "__main__":
    unittest.main()
