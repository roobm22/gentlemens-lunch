"""Fetching, fallback, flags, the fed funds check and the deployed-snapshot baseline.

  python3 -m unittest discover -s scripts/tests -p "test_market_data.py" -v

Synthetic registry, season, prices and providers. No network, no yfinance, no picks.
"""
from __future__ import annotations

import contextlib
import copy
import datetime as dt
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fetch_prices  # noqa: E402
import glcore  # noqa: E402
import market_report  # noqa: E402
import observations  # noqa: E402
import providers  # noqa: E402
import sources  # noqa: E402
from providers import FetchError, Quote  # noqa: E402

UTC = dt.timezone.utc
# Wednesday 2027-03-03, 11:00 ET (16:00 UTC): stocks are trading.
NOW = dt.datetime(2027, 3, 3, 16, 0, tzinfo=UTC)
LATER = NOW + dt.timedelta(hours=1)
QUOTED = NOW - dt.timedelta(minutes=15)
STAMP = "2027-03-03T16:00+00:00"
REAL = sources.load_registry()


def _provider(status="active", **extra):
    return {"name": "Synthetic", "url": "https://example.test/", "authentication": {"type": "none"},
            "rate_limit": "unverified", "terms_summary": "Synthetic.", "terms_url": "unverified",
            "status": status, **extra}


def _instrument(symbol, asset_class="equity", unit="usd", calendar="nyse", extra_sources=(), **extra):
    return {"symbol": symbol, "asset_class": asset_class, "unit": unit,
            "sources": [{"provider": "yahoo_yfinance", "id": symbol, "role": "primary", "unit": unit},
                        *extra_sources],
            "observation": "Synthetic.", "timezone": "America/New_York", "calendar": calendar,
            "refresh_target": "hourly", "freshness": {"max_age": 2, "basis": "trading_hours"},
            "settlement": {"official_providers": ["exchange"], "instant": "Close", "interim_only": True},
            **extra}


def backup(provider="spare", compatibility="substitute", unit="usd"):
    return {"provider": provider, "id": f"{provider}-id", "role": "backup", "unit": unit,
            "compatibility": compatibility}


def registry(*aaa_backups):
    return {
        "seasons": ["GL99"],
        "providers": {"yahoo_yfinance": _provider(interim_only=True), "spare": _provider(label="Spare Feed"),
                      "exchange": _provider("manual_reference"), "federal_reserve": _provider(),
                      "keyed": _provider(authentication={"type": "free_api_key", "secret_name": "SPARE_API_KEY"})},
        "calendars": REAL["calendars"],
        # Fixed here, so tuning the real thresholds does not change what these tests prove.
        "anomaly": {"unusual_move_percent": {"equity": 15, "market_cap": 15}, "unusual_flag_hours": 24,
                    "backup_disagreement_percent": 2, "missing_after_hours": 24, "no_recent_quote_days": 5},
        "fomc_decision_dates": {"dates": []},
        "instruments": {
            "aaa": _instrument("AAA", extra_sources=aaa_backups, provider_name="Triple A"),
            "bbb": _instrument("BBB"),
            "cap": _instrument("AAA", "market_cap"),
            "rate": {**_instrument("x", "policy_rate", "percent", "fomc_publication"), "symbol": None,
                     "season_categories": ["GL99/rate"],
                     "sources": [{"provider": "federal_reserve", "id": "page", "role": "primary",
                                  "unit": "percent"}],
                     "freshness": {"max_age": 2, "basis": "business_days"}},
        },
        "events": {},
    }


def season():
    price = lambda cid, symbol: {"id": cid, "type": "closest", "unit": "usd",
                                 "live": {"kind": "price", "symbol": symbol}}
    return {"id": "GL99", "status": "active", "picks_open": "2026-11-26", "categories": [
        price("aaa", "AAA"), price("bbb", "BBB"),
        {"id": "cap", "type": "ranking", "items": ["AAA"], "live": {"kind": "rank_by_market_cap"}},
        {"id": "rate", "type": "closest", "unit": "rate", "reference": 4.0},
    ]}


class Feed:
    """A synthetic adapter. `answers` maps (series, identifier) to a Quote, a number or an Exception."""

    def __init__(self, answers=None, default=None):
        self.answers, self.default, self.calls = dict(answers or {}), default, []

    def fetch(self, series, identifier, since, today):
        self.calls.append((series, identifier))
        answer = self.answers.get((series, identifier), self.default)
        if answer is None:
            raise FetchError("synthetic outage")
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, Quote) else Quote(float(answer), QUOTED, "USD", identifier)


def yahoo(aaa=100.0, bbb=50.0, cap=1000):
    answers = {("latest", "AAA"): aaa, ("latest", "BBB"): bbb, ("market_caps", "AAA"): cap}
    for key, value in answers.items():
        if isinstance(value, (int, float)):
            answers[key] = Quote(float(value), QUOTED, "USD", key[1], "Triple A Inc." if key[1] == "AAA" else "Bee")
    return Feed({k: v for k, v in answers.items() if v is not None})


FED = Quote(4.0, effective_date=dt.date(2026, 9, 17), range_lower=3.75)


class Case(unittest.TestCase):
    def setUp(self):
        self.reg = registry()
        self.season = season()
        self.sleeps = []

    def refresh(self, previous=None, now=NOW, feed=None, fed=FED, env=None, **more):
        adapters = {"yahoo_yfinance": feed or yahoo(), "federal_reserve": Feed(default=fed), **more}
        with contextlib.redirect_stderr(io.StringIO()):  # expected WARN lines
            return fetch_prices.refresh_data(self.reg, self.season, previous or {}, now, adapters,
                                             env or {}, "hourly", sleep=self.sleeps.append)

    def flags(self, prices, kind):
        return [f for f in prices.get("flags") or [] if f["type"] == kind]

    def derive(self, prices, now=NOW):
        return observations.from_prices(self.reg, self.season, prices, now)


class TestRefresh(Case):
    def test_successful_refresh_records_source_and_both_times(self):
        out = self.refresh()
        self.assertEqual(out["latest"], {"AAA": 100.0, "BBB": 50.0})
        self.assertEqual(out["market_caps"], {"AAA": 1000})
        self.assertEqual(out["as_of"], STAMP)
        meta = out["observations"]["latest"]["AAA"]
        self.assertEqual(meta, {"observed_at": "2027-03-03T15:45:00+00:00", "provider": "yahoo_yfinance",
                                "role": "primary"})
        self.assertNotEqual(meta["observed_at"], out["retrieved_at"]["latest"]["AAA"])
        self.assertEqual((out["refresh"]["status"], out["refresh"]["schedule"]), ("complete", "hourly"))
        self.assertNotIn("flags", out)
        self.assertEqual(self.derive(out)["aaa"]["freshness"], "fresh")

    def test_unknown_observation_time_stays_unknown(self):
        out = self.refresh(feed=Feed(default=Quote(10.0)))
        self.assertIsNone(out["observations"]["latest"]["AAA"]["observed_at"])
        future = Quote(10.0, NOW + dt.timedelta(days=1))
        self.assertIsNone(self.refresh(feed=Feed(default=future))["observations"]["latest"]["AAA"]["observed_at"])

    def test_partial_refresh(self):
        first = self.refresh()
        out = self.refresh(first, LATER, feed=yahoo(aaa=101.0, bbb=None))
        self.assertEqual(out["latest"], {"AAA": 101.0, "BBB": 50.0})
        self.assertEqual(out["refresh"]["status"], "partial")
        self.assertEqual(out["refresh"]["retained"], ["latest:BBB"])
        self.assertEqual(out["observations"]["latest"]["BBB"], first["observations"]["latest"]["BBB"])
        self.assertEqual(self.derive(out, LATER)["bbb"]["availability"], "retained")

    def test_complete_outage_keeps_every_last_valid_value(self):
        first = self.refresh()
        out = self.refresh(first, LATER, feed=Feed(), fed=None)
        for key in ("latest", "market_caps", "as_of", "retrieved_at", "observations", "rate_checks"):
            self.assertEqual(out[key], first[key], key)
        self.assertEqual(out["refresh"]["status"], "failed")
        self.assertEqual(len(out["refresh"]["retained"]), 3)
        self.assertNotIn("flags", out)  # an outage is not a delisting

    def test_unusable_quotes_never_replace_a_value(self):
        first = self.refresh()
        for label, bad in (("zero", Quote(0.0)), ("nan", Quote(float("nan"))), ("negative", Quote(-1.0)),
                           ("wrong currency", Quote(7.0, QUOTED, "GBp"))):
            with self.subTest(label):
                out = self.refresh(first, LATER, feed=Feed(default=bad))
                self.assertEqual((out["latest"], out["market_caps"]), (first["latest"], first["market_caps"]))
                self.assertEqual(out["refresh"]["status"], "failed")

    def test_an_older_quote_does_not_replace_a_newer_one(self):
        first = self.refresh()
        old = Quote(90.0, QUOTED - dt.timedelta(days=2), "USD")
        out = self.refresh(first, LATER, feed=Feed(default=old))
        self.assertEqual(out["latest"]["AAA"], 100.0)
        self.assertIn("latest:AAA", out["refresh"]["retained"])

    def test_seconds_of_server_jitter_are_not_an_older_quote(self):
        first = self.refresh()
        jitter = Quote(100.5, QUOTED - dt.timedelta(seconds=5), "USD", "AAA", "Triple A")
        out = self.refresh(first, LATER, feed=Feed(default=jitter))
        self.assertEqual((out["latest"]["AAA"], out["refresh"]["status"]), (100.5, "complete"))

    def test_an_old_quote_from_a_successful_request_is_stale(self):
        out = self.refresh(feed=Feed(default=Quote(10.0, NOW - dt.timedelta(days=3), "USD")))
        self.assertEqual(out["refresh"]["status"], "complete")
        self.assertEqual(self.derive(out)["aaa"]["freshness"], "stale")

    def test_an_unchanged_value_is_not_stale(self):
        first = self.refresh(now=NOW - dt.timedelta(days=1))
        out = self.refresh(first, feed=Feed(default=Quote(100.0, QUOTED, "USD", "AAA", "Triple A")))
        self.assertEqual(out["latest"]["AAA"], first["latest"]["AAA"])
        self.assertEqual(self.derive(out)["aaa"]["freshness"], "fresh")

    def test_retries_are_bounded_with_backoff(self):
        feed = Feed()
        self.season["categories"] = self.season["categories"][:1]
        self.refresh(feed=feed)
        self.assertEqual(len(feed.calls), fetch_prices.ATTEMPTS)
        self.assertEqual(self.sleeps, list(fetch_prices.BACKOFF_SECONDS))


class TestFallback(Case):
    def test_primary_failure_uses_a_substitute_and_says_so(self):
        self.reg = registry(backup())
        spare = Feed({("latest", "spare-id"): 99.0})
        out = self.refresh(feed=yahoo(aaa=None), spare=spare)
        self.assertEqual(out["latest"]["AAA"], 99.0)
        meta = out["observations"]["latest"]["AAA"]
        self.assertEqual((meta["provider"], meta["role"]), ("spare", "backup"))
        self.assertEqual(out["refresh"]["status"], "complete")
        obs = self.derive(out)["aaa"]
        self.assertEqual((obs["role"], obs["source"]), ("backup", {"provider": "spare", "id": "spare-id"}))

    def test_backup_is_not_asked_when_the_primary_answers_except_to_compare(self):
        self.reg = registry(backup())
        out = self.refresh(spare=Feed({("latest", "spare-id"): 100.5}))
        self.assertEqual((out["latest"]["AAA"], out["observations"]["latest"]["AAA"]["role"]), (100.0, "primary"))
        self.assertNotIn("flags", out)

    def test_material_disagreement_is_flagged_and_the_primary_kept(self):
        self.reg = registry(backup())
        out = self.refresh(spare=Feed({("latest", "spare-id"): 110.0}))
        self.assertEqual(out["latest"]["AAA"], 100.0)
        self.assertEqual([f["symbol"] for f in self.flags(out, "source_disagreement")], ["AAA"])

    def test_informational_or_other_unit_series_are_never_substituted(self):
        first = self.refresh()
        for label, source in (("informational", backup(compatibility="informational_only")),
                              ("not used", backup(compatibility="not_used")),
                              ("other unit", backup(unit="index_points"))):
            with self.subTest(label):
                self.reg = registry(source)
                out = self.refresh(first, LATER, feed=yahoo(aaa=None), spare=Feed(default=99.0))
                self.assertEqual(out["latest"]["AAA"], 100.0)
                self.assertIn("latest:AAA", out["refresh"]["retained"])
                self.assertEqual(out["observations"]["latest"]["AAA"]["provider"], "yahoo_yfinance")

    def test_a_missing_api_key_skips_the_backup(self):
        self.reg = registry(backup("keyed"))
        keyed = Feed(default=99.0)
        out = self.refresh(feed=yahoo(aaa=None), keyed=keyed)
        self.assertNotIn("AAA", out["latest"])
        self.assertEqual(keyed.calls, [])
        out = self.refresh(feed=yahoo(aaa=None), keyed=keyed, env={"SPARE_API_KEY": "synthetic"})
        self.assertEqual(out["latest"]["AAA"], 99.0)

    def test_registry_enables_no_market_price_substitute_today(self):
        for iid, instrument in REAL["instruments"].items():
            chain = fetch_prices.source_chain(REAL, instrument, instrument["symbol"] or iid)
            self.assertEqual([s["role"] for s in chain], ["primary"], iid)


class TestFlags(Case):
    def test_stock_split_since_the_season_started(self):
        split = Quote(100.0, QUOTED, "USD", "AAA", "Triple A", ((dt.date(2027, 2, 1), 4.0),))
        out = self.refresh(feed=Feed({("latest", "AAA"): split, ("latest", "BBB"): 50.0}))
        flag = self.flags(out, "stock_split")[0]
        self.assertEqual((flag["symbol"], flag["event"]), ("AAA", "2027-02-01"))
        self.assertEqual(out["latest"]["AAA"], 100.0)  # flagged, never adjusted
        self.assertEqual(self.derive(out)["aaa"]["validation"], "flagged")
        # A failed check keeps the flag.
        again = self.refresh(out, LATER, feed=yahoo(aaa=None))
        self.assertEqual(self.flags(again, "stock_split"), [flag])

    def test_missing_symbol(self):
        out = self.refresh(feed=yahoo(bbb=None))  # never retrieved
        self.assertEqual([f["symbol"] for f in self.flags(out, "missing_symbol")], ["BBB"])
        first = self.refresh()
        soon = self.refresh(first, LATER, feed=yahoo(bbb=None))
        self.assertEqual(self.flags(soon, "missing_symbol"), [])  # one missed hour is not a delisting
        late = self.refresh(first, NOW + dt.timedelta(hours=25), feed=yahoo(bbb=None))
        self.assertEqual([f["symbol"] for f in self.flags(late, "missing_symbol")], ["BBB"])

    def test_possible_ticker_change(self):
        renamed = Quote(100.0, QUOTED, "USD", "AAA", "Something Else Corp.")
        out = self.refresh(feed=Feed({("latest", "AAA"): renamed, ("latest", "BBB"): 50.0}))
        self.assertEqual([f["symbol"] for f in self.flags(out, "possible_ticker_change")], ["AAA"])

    def test_no_recent_quote(self):
        out = self.refresh(feed=Feed(default=Quote(10.0, NOW - dt.timedelta(days=9), "USD")))
        self.assertTrue(self.flags(out, "no_recent_quote"))

    def test_unusual_move_is_flagged_for_a_day_and_not_adjusted(self):
        first = self.refresh()
        moved = self.refresh(first, LATER, feed=yahoo(aaa=130.0))
        flag = self.flags(moved, "unusual_move")[0]
        self.assertEqual((flag["symbol"], moved["latest"]["AAA"]), ("AAA", 130.0))
        self.assertIn("+30.0%", flag["detail"])
        same_day = self.refresh(moved, NOW + dt.timedelta(hours=3), feed=yahoo(aaa=130.0))
        self.assertEqual(self.flags(same_day, "unusual_move"), [flag])
        next_day = self.refresh(same_day, NOW + dt.timedelta(hours=26), feed=yahoo(aaa=130.0))
        self.assertEqual(self.flags(next_day, "unusual_move"), [])

    def test_a_second_move_starts_its_own_day(self):
        first = self.refresh()
        moved = self.refresh(first, LATER, feed=yahoo(aaa=130.0))
        again = self.refresh(moved, NOW + dt.timedelta(hours=20), feed=yahoo(aaa=170.0))
        flag = self.flags(again, "unusual_move")[0]
        self.assertEqual(flag["raised_at"], "2027-03-04T12:00+00:00")

    def test_threshold_is_configurable(self):
        first = self.refresh()
        self.reg["anomaly"] = {**self.reg["anomaly"], "unusual_move_percent": {"equity": 50}}
        self.assertEqual(self.flags(self.refresh(first, LATER, feed=yahoo(aaa=130.0)), "unusual_move"), [])

    def test_only_a_new_flag_asks_for_a_write_back(self):
        flagged = self.refresh(feed=yahoo(bbb=None))
        lines, warnings, is_new = market_report.report(self.reg, self.season, flagged, {}, NOW)
        self.assertTrue(is_new)
        self.assertTrue(any("missing_symbol" in w for w in warnings))
        self.assertTrue(any("missing_symbol" in line for line in lines))
        self.assertFalse(market_report.report(self.reg, self.season, flagged, flagged, NOW)[2])


PAGE = """
<h4>2027</h4><table><tr><th>Date</th><th>Increase</th><th>Decrease</th><th>Level (%)</th></tr>
<tr><td>December 31</td><td>0</td><td>25</td><td>3.25-3.50</td></tr></table>
<h4>2026</h4><table><tr><th>Date</th><th>Increase</th><th>Decrease</th><th>Level (%)</th></tr>
<tr><td>September 17</td><td>25</td><td>0</td><td>3.75-4.00</td></tr></table>
<h4>2025</h4><table><tr><td>December 11</td><td>0</td><td>25</td><td>3.50-3.75</td></tr></table>
"""


class TestFedFunds(Case):
    def test_upper_bound_in_effect_ignores_a_future_change(self):
        self.assertEqual(providers.parse_target_range(PAGE, dt.date(2027, 3, 3)),
                         (4.0, 3.75, dt.date(2026, 9, 17)))
        self.assertEqual(providers.FederalReserve(read=lambda url: PAGE)
                         .fetch("rate_checks", "page", None, dt.date(2027, 12, 31)).value, 3.5)

    def test_a_changed_page_is_a_failure_not_a_zero(self):
        with self.assertRaises(FetchError):
            providers.parse_target_range("<p>redesigned</p>", dt.date(2027, 3, 3))

    def test_informational_observation_apart_from_scored_values(self):
        out = self.refresh()
        check = out["rate_checks"]["rate"]
        self.assertEqual((check["value"], check["retrieved_at"], check["observed_at"]), (4.0, STAMP, None))
        self.assertNotIn("rate", out["latest"])
        self.assertEqual(self.derive(out)["rate"]["freshness"], "fresh")
        self.assertEqual(self.flags(out, "reference_disagreement"), [])

    def test_failure_keeps_the_last_successful_check_time(self):
        first = self.refresh()
        out = self.refresh(first, NOW + dt.timedelta(days=1), fed=None)
        self.assertEqual(out["rate_checks"], first["rate_checks"])
        self.assertEqual(self.derive(out, NOW + dt.timedelta(days=6))["rate"]["freshness"], "stale")

    def test_disagreement_with_the_manual_reference_is_flagged_only(self):
        out = self.refresh(fed=Quote(4.25))
        self.assertEqual([f["symbol"] for f in self.flags(out, "reference_disagreement")], ["rate"])
        self.assertEqual(self.season["categories"][-1]["reference"], 4.0)

    def test_the_displayed_reference_follows_the_check(self):
        out = self.refresh(fed=Quote(4.25))
        refs = observations.rate_references(self.reg, self.season, out)
        cid = self.season["categories"][-1]["id"]
        self.assertEqual(refs[cid]["reference"], 4.25)
        self.assertTrue(refs[cid]["reference_text"].startswith("4.25%"))
        cats = [dict(c) for c in self.season["categories"]]
        observations.apply_rate_references(cats, refs)
        self.assertEqual(cats[-1]["reference"], 4.25)
        self.assertEqual(self.season["categories"][-1]["reference"], 4.0)  # season.json untouched
        self.assertEqual(observations.rate_references(self.reg, self.season, {}), {})  # no check: fallback

    def test_checked_daily_and_again_around_a_decision(self):
        dates = ["2027-03-17"]
        at = lambda text: dt.datetime.fromisoformat(text + "-04:00")
        due = lambda last, now: fetch_prices.rate_check_due({"retrieved_at": at(last).isoformat()}, at(now), dates)
        self.assertTrue(fetch_prices.rate_check_due(None, NOW, dates))
        self.assertFalse(due("2027-03-16T09:00", "2027-03-16T18:00"))
        self.assertTrue(due("2027-03-16T09:00", "2027-03-17T01:00"))
        self.assertFalse(due("2027-03-17T01:00", "2027-03-17T13:00"))
        self.assertTrue(due("2027-03-17T01:00", "2027-03-17T14:17"))
        self.assertTrue(due("2027-03-18T01:00", "2027-03-18T10:00"))


class FakeSeries(dict):
    """Enough of a pandas Series: items() and `in`."""


class FakeTicker:
    def __init__(self, history, metadata, cap=None):
        self._history, self.history_metadata, self.fast_info = history, metadata, {"marketCap": cap}
        self.requests = []

    def history(self, **kwargs):
        self.requests.append(kwargs)
        return self._history


class TestYahooAdapter(unittest.TestCase):
    DAY = dt.datetime(2027, 3, 2, 0, 0, tzinfo=UTC)

    def adapter(self, metadata, history=None, cap=5e12):
        history = history if history is not None else {
            "Close": FakeSeries({self.DAY: 12.5}),
            "Stock Splits": FakeSeries({dt.datetime(2020, 8, 31, tzinfo=UTC): 4.0, self.DAY: 2.0})}
        ticker = FakeTicker(history, metadata, cap)
        client = type("Client", (), {"Ticker": staticmethod(lambda symbol: ticker)})
        return providers.YahooFinance(client), ticker

    def fetch(self, adapter, series="latest"):
        return adapter.fetch(series, "AAA", dt.date(2026, 11, 26), dt.date(2027, 3, 3))

    def test_quote_time_comes_from_the_provider(self):
        adapter, ticker = self.adapter({"regularMarketPrice": 13.0, "regularMarketTime": int(QUOTED.timestamp()),
                                        "currency": "USD", "symbol": "AAA", "longName": "Triple A"})
        quote = self.fetch(adapter)
        self.assertEqual((quote.value, quote.observed_at, quote.name), (13.0, QUOTED, "Triple A"))
        self.assertEqual(quote.splits, ((dt.date(2027, 3, 2), 2.0),))  # only since the season started
        self.assertEqual(ticker.requests[0]["timeout"], providers.HTTP_TIMEOUT)
        cap = self.fetch(adapter, "market_caps")
        self.assertEqual((cap.value, cap.observed_at), (5e12, QUOTED))
        self.assertEqual(len(ticker.requests), 1)  # one history request per symbol

    def test_without_a_quote_the_last_bar_dates_it(self):
        quote = self.fetch(self.adapter({})[0])
        self.assertEqual((quote.value, quote.observed_at), (12.5, self.DAY))

    def test_a_price_without_a_time_stays_untimed(self):
        self.assertIsNone(self.fetch(self.adapter({"regularMarketPrice": 13.0})[0]).observed_at)

    def test_no_history_is_a_failure(self):
        with self.assertRaises(FetchError):
            self.fetch(self.adapter({}, history={"Close": FakeSeries()})[0])

    def test_regular_market_time_produces_known_freshness_in_site_view(self):
        # End-to-end mocked Yahoo response: regularMarketTime -> refresh_data -> from_prices -> site_view.
        # Proves a new refresh records observed_at and computes stale_after so the site is not "unknown".
        reg = registry()
        ssn = season()
        history = {"Close": FakeSeries({self.DAY: 100.0})}
        tickers = {
            "AAA": FakeTicker(history, {"regularMarketPrice": 102.5, "regularMarketTime": int(QUOTED.timestamp()),
                                        "currency": "USD", "symbol": "AAA", "longName": "Triple A"}, cap=5e12),
            "BBB": FakeTicker(history, {"regularMarketPrice": 51.0, "regularMarketTime": int(QUOTED.timestamp()),
                                        "currency": "USD", "symbol": "BBB", "longName": "Bee"}, cap=2e12),
        }
        client = type("Client", (), {"Ticker": staticmethod(lambda sym: tickers[sym])})
        adapters = {"yahoo_yfinance": providers.YahooFinance(client), "federal_reserve": Feed(default=FED)}
        with contextlib.redirect_stderr(io.StringIO()):
            prices = fetch_prices.refresh_data(reg, ssn, {}, NOW, adapters, {}, "hourly", sleep=lambda _: None)
        derived = observations.from_prices(reg, ssn, prices, NOW)
        for iid in ("aaa", "bbb", "cap"):
            obs = derived[iid]
            self.assertEqual(obs["observed_at"], "2027-03-03T15:45:00+00:00", iid)
            self.assertEqual(obs["freshness"], "fresh", iid)
            view = observations.site_view(reg, obs, reg["instruments"][iid])
            self.assertTrue(view["available"], iid)
            self.assertEqual(view["observed_at"], "2027-03-03T15:45:00+00:00", iid)
            self.assertIsNotNone(view["stale_after"], iid)
            self.assertGreater(dt.datetime.fromisoformat(view["stale_after"]), NOW, iid)


class TestDeployedBaseline(Case):
    def setUp(self):
        super().setUp()
        self.main = self.refresh(now=NOW - dt.timedelta(days=1), feed=Feed(
            default=Quote(100.0, NOW - dt.timedelta(days=1), "USD")))
        self.deployed = self.refresh(self.main, feed=yahoo(aaa=120.0))

    def merge(self, main, deployed, now=LATER):
        return fetch_prices.merge_snapshots(main, deployed, ["AAA", "BBB"], ["AAA"], self.reg, now)

    def test_newer_deployed_values_win_symbol_by_symbol(self):
        main = copy.deepcopy(self.main)
        later = self.refresh(main, LATER, feed=yahoo(aaa=None, bbb=55.0, cap=None))
        # `main` gets a newer BBB than the deployed snapshot has.
        out = self.merge(later, self.deployed, NOW + dt.timedelta(hours=2))
        self.assertEqual((out["latest"]["AAA"], out["latest"]["BBB"]), (120.0, 55.0))
        self.assertEqual(out["as_of"], min(t for g in out["retrieved_at"].values() for t in g.values()))

    def test_older_or_identical_deployed_snapshot_changes_nothing(self):
        for deployed in (self.main, copy.deepcopy(self.main), None, {}):
            self.assertEqual(self.merge(self.deployed, deployed), self.deployed)

    def test_only_expected_fields_are_copied(self):
        hostile = copy.deepcopy(self.deployed)
        hostile["latest"]["ZZZ"] = 1.0
        hostile["latest"]["BBB"] = 0
        hostile["surprise"] = "text"
        hostile["observations"]["latest"]["AAA"]["extra"] = "text"
        out = self.merge(self.main, hostile)
        self.assertNotIn("ZZZ", out["latest"])
        self.assertNotIn("surprise", out)
        self.assertEqual(out["latest"]["BBB"], self.main["latest"]["BBB"])
        self.assertNotIn("extra", out["observations"]["latest"]["AAA"])

    def test_an_incomplete_rate_check_is_not_copied(self):
        broken = copy.deepcopy(self.deployed)
        broken["rate_checks"]["rate"] = {"value": 9.0, "retrieved_at": "2027-03-03T16:30+00:00"}
        self.assertEqual(self.merge(self.main, broken)["rate_checks"], self.main["rate_checks"])

    def test_times_in_the_future_are_not_believed(self):
        out = self.merge(self.main, self.deployed, NOW - dt.timedelta(hours=2))
        self.assertEqual(out, self.main)

    def test_an_outage_after_the_merge_keeps_the_deployed_value(self):
        baseline = self.merge(self.main, self.deployed)
        out = self.refresh(baseline, LATER, feed=Feed(), fed=None)
        self.assertEqual(out["latest"]["AAA"], 120.0)

    def test_unreachable_or_malformed_snapshot_is_ignored(self):
        def unreachable(url):
            raise OSError("offline")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(fetch_prices.load_deployed("https://example.test/data/", "GL99", read=unreachable))
            self.assertIsNone(fetch_prices.load_deployed("https://example.test/data/", "GL99",
                                                         read=lambda url: "<html>404</html>"))
        seen = []
        fetch_prices.load_deployed("https://example.test/data/", "GL99",
                                   read=lambda url: seen.append(url) or "{}")
        self.assertEqual(seen, ["https://example.test/data/prices-GL99.json"])


class TestScoringUnaffected(Case):
    def test_interim_values_never_make_a_result_final(self):
        out = self.refresh()
        cats = [{**c, "type": c.get("type", "closest"), "points": [5, 3, 1]} for c in self.season["categories"]]
        scored = glcore.score_season_data({**self.season, "categories": cats, "players": []}, {}, {}, out)
        self.assertNotIn("final", {c["status"] for c in scored["categories"]})

    def test_rate_check_is_never_scored(self):
        rate = self.season["categories"][-1]
        self.assertIsNone(glcore.live_value(rate, self.refresh()))

    def test_top_company_needs_every_market_cap(self):
        cat = {"type": "exact", "live": {"kind": "top_market_cap", "names": {"AAA": "Aaa", "BBB": "Bbb"}}}
        self.assertIsNone(glcore.live_value(cat, {"market_caps": {"AAA": 2}}))
        self.assertEqual(glcore.live_value(cat, {"market_caps": {"AAA": 2, "BBB": 3, "CCC": 9}}), "Bbb")

    def test_ranking_projection_needs_every_market_cap(self):
        cat = {"type": "ranking", "items": ["AAA", "BBB"], "live": {"kind": "rank_by_market_cap"}}
        self.assertIsNone(glcore.live_value(cat, {"market_caps": {"AAA": 1}}))

    def test_hourly_during_sessions_skips_closed_market_with_closing_quote(self):
        # Saturday noon ET: NYSE is closed with Friday's 16:00 close; hourly_during_sessions skips it.
        sat = dt.datetime(2027, 3, 6, 17, 0, tzinfo=dt.timezone.utc)
        fri_close = dt.datetime(2027, 3, 5, 21, 0, tzinfo=dt.timezone.utc).isoformat()
        self.reg["instruments"]["aaa"]["refresh_target"] = "hourly_during_sessions"
        self.reg["instruments"]["bbb"]["refresh_target"] = "hourly"
        self.reg["instruments"]["bbb"]["calendar"] = "crypto_24x7"
        self.reg["instruments"]["bbb"]["freshness"] = {"max_age": 2, "basis": "hours"}
        self.reg["instruments"]["cap"]["refresh_target"] = "hourly_during_sessions"
        prev = {
            "as_of": fri_close,
            "latest": {"AAA": 100.0, "BBB": 200.0},
            "market_caps": {"AAA": 1000.0},
            "retrieved_at": {"latest": {"AAA": fri_close, "BBB": fri_close}, "market_caps": {"AAA": fri_close}},
            "observations": {
                "latest": {
                    "AAA": {"observed_at": fri_close, "provider": "yahoo_yfinance", "role": "primary"},
                    "BBB": {"observed_at": fri_close, "provider": "yahoo_yfinance", "role": "primary"},
                },
                "market_caps": {
                    "AAA": {"observed_at": fri_close, "provider": "yahoo_yfinance", "role": "primary"},
                },
            },
        }
        feed = Feed({("latest", "BBB"): providers.Quote(205.0, sat - dt.timedelta(minutes=5))})
        out = self.refresh(prev, sat, feed=feed)
        self.assertEqual(feed.calls, [("latest", "BBB")])
        self.assertEqual(out["latest"]["AAA"], 100.0)
        self.assertEqual(out["latest"]["BBB"], 205.0)
        self.assertEqual(out["refresh"]["status"], "complete")
        self.assertEqual(out["refresh"]["retained"], [])

    def test_repeated_unusual_move_triggers_new_flags_and_stale_commit_check(self):
        t1 = dt.datetime(2027, 3, 2, 15, 0, tzinfo=dt.timezone.utc)
        t2 = t1 + dt.timedelta(hours=12)
        committed = {
            "refresh": {"attempted_at": t1.isoformat()},
            "flags": [{"type": "unusual_move", "series": "latest", "symbol": "AAA",
                       "detail": "moved +20%", "raised_at": t1.isoformat()}],
        }
        updated = {
            "refresh": {"attempted_at": t2.isoformat()},
            "flags": [{"type": "unusual_move", "series": "latest", "symbol": "AAA",
                       "detail": "moved +25%", "raised_at": t2.isoformat()}],
        }
        self.assertEqual(len(market_report.new_flags(updated, committed)), 1)
        self.assertEqual(market_report.new_flags(committed, committed), [])
        self.assertFalse(market_report.commit_is_stale(committed, t2))
        self.assertTrue(market_report.commit_is_stale(committed, t1 + dt.timedelta(hours=24)))
        self.assertTrue(market_report.commit_is_stale({}, t1))


if __name__ == "__main__":
    unittest.main()
