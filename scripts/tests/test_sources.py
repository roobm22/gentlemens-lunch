"""Source registry rules and observation derivation (docs/data-sources.md).

  python3 -m unittest discover -s scripts/tests -p "test_sources.py" -v

Rejection rules and observations use a synthetic registry, season and prices. Only
TestRealRegistry reads the repository (data_sources.json and season.json). No network.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import glcore  # noqa: E402
import observations  # noqa: E402
import sources  # noqa: E402

SETTINGS_BLOCK = {
    "max_spread": 0.05, "min_volume": 100, "min_open_interest": 100, "stale_after_hours": 3,
    "expire_after_hours": 24, "observation_window_minutes": 60, "event_sum_per_place": [0.90, 1.20],
    "runner_up_tolerance": 0.02, "min_comparable_questions": 3,
}

NOW = dt.datetime(2027, 3, 2, 15, 0, tzinfo=dt.timezone.utc)
FEED = observations.PRICES_PROVIDER  # the synthetic registry's interim feed


def _provider(**extra):
    return {"name": "Synthetic", "url": "https://example.test/", "authentication": {"type": "none"},
            "rate_limit": "unverified", "terms_summary": "Synthetic.", "terms_url": "unverified",
            "status": "active", **extra}


def _instrument(symbol, asset_class="equity", unit="usd", calendar="nyse", basis="trading_hours"):
    return {
        "symbol": symbol, "asset_class": asset_class, "unit": unit,
        "sources": [{"provider": FEED, "id": symbol, "role": "primary", "unit": unit}],
        "observation": "Synthetic.", "timezone": "America/New_York", "calendar": calendar,
        "refresh_target": "hourly", "freshness": {"max_age": 2, "basis": basis},
        "settlement": {"official_providers": ["exchange"], "instant": "Close", "interim_only": True},
        "unresolved": [],
    }


def calendars():
    nyse = {"timezone": "America/New_York", "open": "09:30", "close": "16:00", "holidays": [],
            "source_url": "https://example.test/", "verified": "Synthetic."}
    return {"coverage": {"from": "2027-01-01", "to": "2027-12-31"}, "nyse": nyse,
            "crypto_24x7": {"always_open": True}}


def registry():
    return {
        "schema_version": 1,
        "seasons": ["GL99"],
        "calendars": calendars(),
        "providers": {
            FEED: _provider(interim_only=True),
            "exchange": _provider(status="manual_reference"),
        },
        "instruments": {
            "aaa": _instrument("AAA"),
            "coin": _instrument("COIN", "crypto", "usd", "crypto_24x7", "hours"),
            "cap": _instrument("AAA", "market_cap"),
        },
        "events": {
            "final_game": {
                "season": "GL99", "category_id": "game", "official_provider": "exchange",
                "official_result_url": "https://example.test/", "secondary_provider": None,
                "sport": "synthetic", "competition": "Synthetic League", "competition_season": "2026",
                "event_id": "synthetic-final-2027", "format": "single_game", "timezone": "America/New_York",
                "expected_completion_date": "2027-02-01", "expected_completion": "2027-02-01T23:00:00-05:00",
                "date_status": "confirmed", "date_source_url": "https://example.test/dates",
                "settlement_ref": "seasons/GL99/season.json#game.settles", "result_source_status": "manual",
                "freshness": {"max_age": 24, "basis": "hours_after_expected_completion"}, "unresolved": [],
            },
        },
    }


def season():
    price = lambda cid, symbol: {"id": cid, "type": "closest", "unit": "usd",
                                 "live": {"kind": "price", "symbol": symbol}}
    return {"id": "GL99", "status": "planning", "categories": [
        price("aaa", "AAA"), price("coin", "COIN"),
        {"id": "top", "type": "exact", "live": {"kind": "top_market_cap", "names": {"AAA": "Aaa"}}},
        {"id": "game", "type": "exact", "date": "2027-02-01"},
    ]}


class RegistryCase(unittest.TestCase):
    def setUp(self):
        self.reg = registry()
        self.season = season()

    def errors(self):
        return sources.validate(self.reg, {"GL99": self.season})

    def assertRejected(self, text):
        found = self.errors()
        self.assertTrue(any(text in e for e in found), f"expected '{text}' in {found}")


class TestRealRegistry(unittest.TestCase):
    def setUp(self):
        self.reg = sources.load_registry()

    def test_validates(self):
        self.assertEqual(sources.check(), [])

    def test_approved_freshness_defaults(self):
        for iid, inst in self.reg["instruments"].items():
            expected = {"crypto_24x7": (2, "hours"), "fomc_publication": (2, "business_days")}.get(
                inst["calendar"], (2, "trading_hours"))
            self.assertEqual((inst["freshness"]["max_age"], inst["freshness"]["basis"]), expected, iid)
        for eid, event in self.reg["events"].items():
            self.assertEqual(event["freshness"], {"max_age": 24, "basis": "hours_after_expected_completion"}, eid)

    def test_every_gl27_category_is_registered(self):
        gl27 = glcore.load_json(glcore.SEASONS / "GL27" / "season.json")
        mapping, problems = sources.season_mapping(self.reg, gl27)
        self.assertEqual(problems, [])
        self.assertEqual(set(mapping), {c["id"] for c in gl27["categories"]})
        self.assertTrue(all(mapping.values()))

    def test_every_gl27_event_question_has_a_calendar_entry(self):
        gl27 = glcore.load_json(glcore.SEASONS / "GL27" / "season.json")
        wanted = {c["id"] for c in gl27["categories"] if c["group"] in ("Sports", "Props")}
        found = {e["category_id"]: e for e in self.reg["events"].values() if e["season"] == "GL27"}
        self.assertEqual(set(found), wanted)
        for cid, event in found.items():
            if event["date_status"] == "confirmed":
                self.assertTrue(event["date_source_url"].startswith("https://"), cid)
        self.assertEqual({cid for cid, e in found.items() if e["date_status"] != "confirmed"},
                         {"stanley_cup", "nba", "world_series"})

    def test_automated_sources_are_exactly_the_permitted_third_parties(self):
        read = {s["provider"] for e in self.reg["events"].values() for s in e.get("retrieval") or []}
        self.assertEqual(read, {"college_football_data", "college_basketball_data", "balldontlie",
                                "football_data_org"})
        for pid in read:
            provider = self.reg["providers"][pid]
            self.assertEqual((provider["automated_use"], provider["interim_only"]), ("permitted", True), pid)

    def test_open_questions_stay_open(self):
        self.assertIn("Spin-offs", " ".join(self.reg["instruments"]["ant_price"]["unresolved"]))
        self.assertIsNone(self.reg["events"]["gl27_scotus"]["official_provider"])
        self.assertEqual(self.reg["providers"]["kalshi"]["status"], "active")

    def test_kalshi_authorized_uses_match_policy(self):
        # Authorized uses (2026-12-09): read-only retrieval, derived expected points, and Kalshi attribution.
        # Raw market data and historical storage remain strictly off and require separate authorization.
        provider = self.reg["providers"]["kalshi"]
        for use in ("retrieval", "publish_derived", "name_attribution"):
            self.assertIs(provider["data_use"][use], True, use)
        for use in ("store_history", "publish_raw"):
            self.assertIs(provider["data_use"][use], False, use)
        self.assertIn("operations-log.md, 2026-12-09", provider["data_use"]["reference"])
        uses = sources.data_use(self.reg, "kalshi")
        self.assertEqual(uses, {"retrieval": True, "store_history": False, "publish_derived": True,
                                "publish_raw": False, "name_attribution": True})
        self.assertEqual(self.reg["probability"]["provider"], "kalshi")


class TestDataUse(RegistryCase):
    def setUp(self):
        super().setUp()
        self.reg["providers"]["feedx"] = _provider(data_use={
            **{use: False for use in sources.DATA_USES}, "reference": "Synthetic."})
        self.node = self.reg["providers"]["feedx"]["data_use"]
        self.reg["probability"] = {"provider": "feedx", **SETTINGS_BLOCK}

    def test_valid(self):
        self.assertEqual(self.errors(), [])

    def test_a_use_cannot_be_on_while_disabled(self):
        self.reg["providers"]["feedx"]["status"] = "disabled_pending_authorization"
        self.node["publish_derived"] = True
        self.assertRejected("cannot be true while the provider is disabled_pending_authorization")
        self.assertFalse(sources.data_use(self.reg, "feedx")["publish_derived"])

    def test_flags_are_explicit_booleans(self):
        self.node["publish_raw"] = "yes"
        self.assertRejected("publish_raw: must be true or false")
        self.assertFalse(sources.data_use(self.reg, "feedx")["publish_raw"])
        del self.node["publish_raw"]
        self.assertRejected("missing required field(s): publish_raw")

    def test_effective_uses_fail_closed(self):
        self.node["publish_derived"] = True
        self.assertTrue(sources.data_use(self.reg, "feedx")["publish_derived"])
        for registry_, provider in ((None, "feedx"), ({}, "feedx"), (self.reg, "nobody"), (self.reg, "exchange")):
            self.assertFalse(any(sources.data_use(registry_, provider).values()))

    def test_probability_block(self):
        self.reg["probability"]["max_spread"] = -1
        self.assertRejected("probability.max_spread")
        self.reg["probability"] = {"provider": "nobody", **SETTINGS_BLOCK}
        self.assertRejected("probability.provider: unknown provider")
        self.reg["probability"] = {"provider": "exchange", **SETTINGS_BLOCK}
        self.assertRejected("needs a data_use block")


class TestRejections(RegistryCase):
    def test_synthetic_registry_is_valid(self):
        self.assertEqual(self.errors(), [])

    def test_unknown_provider_references(self):
        for path in (("instruments", "aaa", "sources", 0, "provider"),
                     ("instruments", "aaa", "settlement", "official_providers", 0),
                     ("events", "final_game", "official_provider")):
            self.reg = registry()
            node = self.reg
            for key in path[:-1]:
                node = node[key]
            node[path[-1]] = "nobody"
            with self.subTest(path=path):
                self.assertRejected("unknown provider 'nobody'")

    def test_unknown_cross_check_provider(self):
        self.reg["instruments"]["aaa"]["settlement"]["cross_check_providers"] = ["nobody"]
        self.assertRejected("unknown provider 'nobody'")

    def test_disabled_provider_cannot_be_used(self):
        self.reg["providers"]["exchange"]["status"] = "disabled_pending_authorization"
        self.assertRejected("disabled pending authorization")

    def test_repeated_json_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / sources.REGISTRY_NAME
            path.write_text('{"events": {"a": {}, "a": {}}}', encoding="utf-8")
            with self.assertRaisesRegex(sources.RegistryError, "duplicate"):
                sources.load_registry(path)

    def test_duplicate_id_across_sections(self):
        self.reg["events"]["aaa"] = self.reg["events"].pop("final_game")
        self.assertRejected("duplicate id 'aaa'")

    def test_duplicate_symbol_and_event_category(self):
        self.reg["instruments"]["aaa_again"] = _instrument("AAA")
        self.reg["events"]["game_again"] = copy.deepcopy(self.reg["events"]["final_game"])
        found = "\n".join(self.errors())
        self.assertIn("instruments.aaa_again: duplicate of aaa", found)
        self.assertIn("events.game_again: duplicate of final_game", found)

    def test_missing_required_fields(self):
        cases = (("providers", FEED, "terms_url"), ("instruments", "aaa", "unit"),
                 ("instruments", "aaa", "freshness"), ("events", "final_game", "category_id"),
                 ("events", "final_game", "official_provider"))
        for section, key, field in cases:
            self.reg = registry()
            del self.reg[section][key][field]
            with self.subTest(field=f"{section}.{field}"):
                self.assertRejected(f"missing required field(s): {field}")

    def test_invalid_enums(self):
        cases = (("providers", FEED, "status"), ("instruments", "aaa", "asset_class"),
                 ("instruments", "aaa", "unit"), ("instruments", "aaa", "calendar"),
                 ("instruments", "aaa", "refresh_target"), ("events", "final_game", "result_source_status"))
        for section, key, field in cases:
            self.reg = registry()
            self.reg[section][key][field] = "sometimes"
            with self.subTest(field=f"{section}.{field}"):
                self.assertRejected("is not one of")

    def test_instrument_without_a_primary(self):
        self.reg["instruments"]["aaa"]["sources"][0]["role"] = "backup_candidate"
        self.assertRejected("needs exactly one primary source, found 0")

    def test_interim_feed_cannot_be_settlement_eligible(self):
        self.reg["instruments"]["aaa"]["sources"][0]["settlement_eligible"] = True
        self.assertRejected("interim-only feed cannot be settlement-eligible")

    def test_interim_feed_cannot_be_an_official_source(self):
        self.reg["instruments"]["aaa"]["settlement"]["official_providers"] = [FEED]
        self.reg["events"]["final_game"]["official_provider"] = FEED
        found = "\n".join(self.errors())
        self.assertIn("instruments.aaa.settlement.official_providers: interim-only feed", found)
        self.assertIn("events.final_game.official_provider: interim-only feed", found)

    def test_unnamed_official_source_needs_an_unresolved_note(self):
        self.reg["instruments"]["aaa"]["settlement"]["official_providers"] = []
        self.reg["events"]["final_game"]["official_provider"] = None
        found = "\n".join(self.errors())
        self.assertIn("instruments.aaa.settlement.official_providers: empty", found)
        self.assertIn("events.final_game.official_provider: null", found)
        self.reg["instruments"]["aaa"]["unresolved"] = ["No source named."]
        self.reg["events"]["final_game"]["unresolved"] = ["No source named."]
        self.assertEqual(self.errors(), [])

    def test_secret_looking_values(self):
        fake = "0123456789abcdef" * 2  # shaped like an API key; not one
        cases = {
            "secret field": lambda p: p["authentication"].update(api_key=fake),
            "credential in URL": lambda p: p.update(url=f"https://example.test/?api_key={fake}"),
            "key pasted into text": lambda p: p.update(terms_summary=f"Use {fake} to sign in."),
            "value instead of a name": lambda p: p.update(
                authentication={"type": "free_api_key", "secret_name": fake}),
        }
        for label, change in cases.items():
            self.reg = registry()
            change(self.reg["providers"][FEED])
            with self.subTest(label):
                found = self.errors()
                self.assertTrue(found)
                self.assertNotIn(fake, "\n".join(found))  # never echo the value

    def test_secret_name_is_allowed(self):
        self.reg["providers"][FEED]["authentication"] = {"type": "free_api_key", "secret_name": "FEED_API_KEY"}
        self.assertEqual(self.errors(), [])

    def test_unregistered_live_category(self):
        del self.reg["instruments"]["coin"]
        self.assertRejected("GL99 category 'coin': no registry instrument for latest 'COIN'")

    def test_unregistered_market_cap(self):
        del self.reg["instruments"]["cap"]
        self.assertRejected("no registry instrument for market_caps 'AAA'")

    def test_unregistered_event_category(self):
        self.reg["events"] = {"other": {**self.reg["events"]["final_game"], "category_id": "other"}}
        self.assertRejected("GL99 category 'game': needs exactly one registry entry, found 0")

    def test_open_season_must_be_covered(self):
        self.reg["seasons"] = ["GL98"]
        self.assertRejected("GL99 is not final")

    def test_backup_in_another_unit_needs_a_conversion_note(self):
        backup = {"provider": "exchange", "id": "AAA", "role": "backup_candidate", "unit": "index_points"}
        self.reg["instruments"]["aaa"]["sources"].append(backup)
        self.assertRejected("add a conversion_note")
        backup["conversion_note"] = "Synthetic conversion."
        self.assertEqual(self.errors(), [])

    def test_malformed_shapes_are_reported_not_raised(self):
        self.reg["instruments"]["aaa"]["symbol"] = ["AAA"]
        self.reg["instruments"]["coin"]["settlement"]["official_providers"] = 5
        self.reg["instruments"]["cap"]["sources"][0]["provider"] = {"id": FEED}
        self.reg["events"]["final_game"]["category_id"] = ["game"]
        self.assertTrue(self.errors())


class TestEventRules(RegistryCase):
    def event(self):
        return self.reg["events"]["final_game"]

    def with_retrieval(self, **provider):
        self.reg["providers"]["scores"] = _provider(**{"interim_only": True, "automated_use": "permitted",
                                                       "status": "candidate", **provider})
        self.event().update(result_source_status="candidate_retrieval",
                            retrieval=[{"provider": "scores", "adapter": "cfbd_title_game"}])

    def test_a_permitted_source_is_valid(self):
        self.with_retrieval()
        self.assertEqual(self.errors(), [])

    def test_only_permitted_sources_may_be_read(self):
        for change in ({"automated_use": "not_permitted"}, {"automated_use": "unverified"},
                       {"status": "manual_reference"}):
            self.reg = registry()
            self.with_retrieval(**change)
            with self.subTest(change=change):
                self.assertRejected("does not permit automated use")

    def test_a_prediction_market_is_never_a_result_source(self):
        flags = {use: False for use in sources.DATA_USES}
        self.with_retrieval(data_use={**flags, "reference": "Synthetic."})
        self.assertRejected("not a source of sporting results")

    def test_a_third_party_cannot_be_the_official_source(self):
        self.with_retrieval()
        self.event()["official_provider"] = "scores"
        self.assertRejected("interim-only feed")

    def test_retrieval_and_status_agree(self):
        self.event()["retrieval"] = [{"provider": FEED, "adapter": "cfbd_title_game"}]
        self.assertRejected("a manual event reads no source")
        self.reg = registry()
        self.event()["result_source_status"] = "candidate_retrieval"
        self.assertRejected("needs at least one source")

    def test_confirmed_date_needs_a_source(self):
        del self.event()["date_source_url"]
        self.assertRejected("a confirmed date needs its source")
        self.event()["date_status"] = "unconfirmed"
        self.assertEqual(self.errors(), [])

    def test_enums_and_instants(self):
        for field, value, message in (
                ("date_status", "probably", "is not one of"), ("format", "regatta", "is not one of"),
                ("timezone", "Mars/Base", "unknown time zone"),
                ("expected_completion", "2027-02-01T23:00:00", "with a UTC offset"),
                ("expected_completion", "2027-02-01T23:00:00-04:00", "offset does not match"),
                ("expected_completion", "2027-02-02T23:00:00-05:00", "differs from expected_completion_date"),
                ("settlement_ref", "somewhere", "settlement_ref: must be")):
            self.reg = registry()
            self.event()[field] = value
            with self.subTest(field=field, value=value):
                self.assertRejected(message)

    def test_a_different_official_date_is_explained(self):
        self.event().update(expected_completion_date="2027-02-08",
                            expected_completion="2027-02-08T23:00:00-05:00")
        self.assertRejected("explain it in season_date_note")
        self.event()["season_date_note"] = "Synthetic: the organizer moved it."
        self.assertEqual(self.errors(), [])


class TestBackupAndCalendarRules(RegistryCase):
    def add_backup(self, compatibility, status="active", unit="usd"):
        self.reg["providers"]["spare"] = _provider(status=status, interim_only=True)
        source = {"provider": "spare", "id": "AAA", "role": "backup", "unit": unit}
        if compatibility:
            source["compatibility"] = compatibility
        if unit != "usd":
            source["conversion_note"] = "Synthetic."
        self.reg["instruments"]["aaa"]["sources"].append(source)

    def test_a_matching_active_substitute_is_valid(self):
        self.add_backup("substitute")
        self.assertEqual(self.errors(), [])

    def test_backup_needs_a_compatibility_verdict(self):
        self.add_backup(None)
        self.assertRejected("compatibility")

    def test_substitute_in_another_unit(self):
        self.add_backup("substitute", unit="index_points")
        self.assertRejected("must use the instrument unit")

    def test_unconfirmed_or_forbidden_terms_are_never_used(self):
        for status in ("unverified", "not_permitted"):
            for compatibility in ("substitute", "informational_only"):
                with self.subTest(status=status, compatibility=compatibility):
                    self.setUp()
                    self.add_backup(compatibility, status=status)
                    self.assertRejected("allows only compatibility 'not_used'")

    def test_missing_calendar_and_bad_dates(self):
        del self.reg["calendars"]["nyse"]
        self.assertRejected("no entry for calendar 'nyse'")
        self.setUp()
        self.reg["calendars"]["nyse"]["holidays"] = ["2027-02-30"]
        self.assertRejected("YYYY-MM-DD")


class TestObservations(RegistryCase):
    def prices(self, **extra):
        stamp = "2027-03-02T14:00+00:00"
        return {"latest": {"AAA": 10.0, "COIN": 20.0}, "market_caps": {"AAA": 1000},
                "as_of": stamp,
                "retrieved_at": {"latest": {"AAA": stamp, "COIN": stamp}, "market_caps": {"AAA": stamp}},
                **extra}

    def derive(self, prices, now=NOW):
        return observations.from_prices(self.reg, self.season, prices, now)

    def test_complete_refresh(self):
        got = self.derive(self.prices())
        self.assertEqual(set(got), {"aaa", "coin", "cap"})
        coin = got["coin"]
        self.assertEqual((coin["value"], coin["unit"], coin["role"]), (20.0, "usd", "primary"))
        self.assertEqual(coin["source"], {"provider": FEED, "id": "COIN"})
        self.assertEqual((coin["availability"], coin["validation"], coin["freshness"]),
                         ("available", "valid", "fresh"))
        self.assertIn("measured from retrieval", coin["reason"])
        self.assertIsNone(coin["observed_at"])  # retrieval time is not observation time
        self.assertEqual(coin["retrieved_at"], "2027-03-02T14:00+00:00")
        self.assertEqual(got["cap"]["value"], 1000)

    def test_market_hours_follow_the_calendar(self):
        # Tue 2027-03-02: observed 09:00 ET, before the 09:30 open; judged at 10:00 ET.
        prices = self.prices(observations={"latest": {"AAA": {"observed_at": "2027-03-02T14:00+00:00",
                                                              "provider": FEED, "role": "primary"}}})
        aaa = self.derive(prices)["aaa"]
        self.assertEqual(aaa["freshness"], "fresh")
        # Without an observation time, trading-hours freshness stays unknown instead of guessing from retrieval.
        untimed = self.derive(self.prices())["aaa"]
        self.assertEqual(untimed["freshness"], "unknown")
        self.assertIn("observation time unknown", untimed["reason"])

    def test_dates_outside_the_calendar_are_unknown(self):
        self.reg["calendars"]["coverage"] = {"from": "2028-01-01", "to": "2028-12-31"}
        prices = self.prices(observations={"latest": {"AAA": {"observed_at": "2027-03-02T14:00+00:00",
                                                              "provider": FEED, "role": "primary"}}})
        aaa = self.derive(prices)["aaa"]
        self.assertEqual(aaa["freshness"], "unknown")
        self.assertIn("calendar", aaa["reason"])

    def test_wall_clock_staleness(self):
        got = self.derive(self.prices(), NOW + dt.timedelta(hours=2))
        self.assertEqual(got["coin"]["freshness"], "stale")

    def test_retained_value_after_a_partial_refresh(self):
        got = self.derive(self.prices(refresh={"status": "partial", "retained": ["latest:COIN"]}))
        self.assertEqual((got["coin"]["availability"], got["coin"]["value"]), ("retained", 20.0))
        self.assertIn("last valid value kept", got["coin"]["reason"])
        self.assertEqual(got["aaa"]["availability"], "available")

    def test_missing_or_unusable_value_is_unavailable_never_zero(self):
        for label, raw in (("absent", None), ("zero", 0), ("negative", -1), ("text", "12"),
                           ("nan", float("nan")), ("bool", True)):
            prices = self.prices()
            if raw is None:
                del prices["latest"]["COIN"]
            else:
                prices["latest"]["COIN"] = raw
            with self.subTest(label):
                coin = self.derive(prices)["coin"]
                self.assertIsNone(coin["value"])
                self.assertEqual((coin["availability"], coin["validation"]), ("unavailable", "invalid"))
                self.assertTrue(coin["reason"])

    def test_no_price_file(self):
        got = self.derive(None)
        self.assertEqual({o["availability"] for o in got.values()}, {"unavailable"})
        self.assertEqual({o["value"] for o in got.values()}, {None})

    def test_unknown_age(self):
        prices = self.prices(as_of=None)
        del prices["retrieved_at"]["latest"]["COIN"]
        coin = self.derive(prices)["coin"]
        self.assertEqual((coin["value"], coin["freshness"], coin["retrieved_at"]), (20.0, "unknown", None))

    def test_legacy_file_uses_its_as_of(self):
        prices = self.prices()
        del prices["retrieved_at"]
        self.assertEqual(self.derive(prices)["coin"]["retrieved_at"], prices["as_of"])

    def test_inputs_are_not_changed(self):
        prices = self.prices()
        before = json.dumps(prices, sort_keys=True)
        self.derive(prices)
        self.assertEqual(json.dumps(prices, sort_keys=True), before)

    def test_unavailable_and_value_must_agree(self):
        with self.assertRaises(ValueError):
            observations.observation(value=0, unit="usd", provider=FEED, identifier="AAA",
                                     role="primary", availability="unavailable")
        with self.assertRaises(ValueError):
            observations.observation(value=None, unit="usd", provider=FEED, identifier="AAA", role="primary")


if __name__ == "__main__":
    unittest.main()
