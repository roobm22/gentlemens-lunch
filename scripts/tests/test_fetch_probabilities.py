"""Read-only Kalshi probability fetcher tests (offline, synthetic).

  python3 -m unittest discover -s scripts/tests -p "test_fetch_probabilities.py" -v

No network: every HTTP call uses a fake opener. Never reads real picks.
"""
from __future__ import annotations

import builtins
import datetime as dt
import io
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _probability_fixtures import NOW, SETTINGS_BLOCK, at, category, entry, season, TEAMS  # noqa: E402
import expected_points  # noqa: E402
import fetch_probabilities as fp  # noqa: E402
import glcore  # noqa: E402


def fake_market(ticker: str, title: str, bid: str = "0.2200", ask: str = "0.2400", status: str = "active") -> dict:
    return {
        "ticker": ticker,
        "yes_sub_title": title,
        "yes_bid_dollars": bid,
        "yes_ask_dollars": ask,
        "last_price_dollars": ask,
        "volume_fp": "1200.00",
        "open_interest_fp": "800.00",
        "status": status,
        "updated_time": "2026-11-30T23:32:36.723657Z",
        "result": "",
    }


def synthetic_registry(retrieval: bool = True, publish_derived: bool = True, name_attribution: bool = True) -> dict:
    return {
        "seasons": ["GL99"],
        "providers": {
            "kalshi": {
                "name": "Kalshi trade API",
                "url": "https://api.elections.kalshi.com/trade-api/v2/",
                "status": "active" if (retrieval or publish_derived) else "disabled_pending_authorization",
                "label": "Kalshi",
                "data_use": {
                    "retrieval": retrieval,
                    "store_history": False,
                    "publish_derived": publish_derived,
                    "publish_raw": False,
                    "name_attribution": name_attribution,
                    "reference": "synthetic test",
                },
            }
        },
        "probability": {"provider": "kalshi", **SETTINGS_BLOCK},
        "events": {},
    }


def synthetic_mapping(cfg: dict) -> dict:
    cat = cfg["categories"][0]
    ev = {"id": "cup_2027", "year": 2027}
    return {
        "schema_version": 1,
        "season": cfg["id"],
        "questions": {
            "cup": {
                "coverage": "winner_only",
                "verified": True,
                "event": ev,
                "settles": cat["settles"],
                "winner": {
                    "outcome": "wins_event",
                    "event": ev,
                    "markets": [{"answer": t, "market_id": f"KXCUP-27-{t.upper()}"} for t in TEAMS],
                },
            }
        },
    }


class TestFetchProbabilities(unittest.TestCase):
    def test_event_ticker_handles_standard_and_hyphenated_suffixes(self):
        self.assertEqual(fp.event_ticker_of("KXSB-27-BUF"), "KXSB-27")
        self.assertEqual(fp.event_ticker_of("KXMARMAD-27-L-IL"), "KXMARMAD-27")
        with self.assertRaises(ValueError):
            fp.event_ticker_of("BADTICKER")

    def test_refuses_non_allowlisted_or_trading_urls(self):
        called = []

        def opener(req, timeout):
            called.append(req.full_url)
            return io.BytesIO(b'{"markets": []}')

        for bad_base in ("https://example.test/trade-api/v2", "https://api.elections.kalshi.com/trade-api/v2/portfolio"):
            with self.assertRaises(ValueError):
                fp.fetch_event_markets("KXCUP-27", api_base=bad_base, opener=opener, sleep=lambda _: None)
        with self.assertRaises(ValueError):
            fp.fetch_event_markets("KXCUP-27/../orders", opener=opener, sleep=lambda _: None)
        self.assertEqual(called, [])

    def test_pagination_and_429_retry(self):
        calls = []

        def opener(req, timeout):
            calls.append((req.get_method(), req.full_url))
            if len(calls) == 1:
                raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(req.full_url).query))
            if q.get("cursor") == "page2":
                body = {"markets": [fake_market("KXCUP-27-CATS", "Cats")]}
            else:
                body = {"markets": [fake_market("KXCUP-27-ANTS", "Ants")], "cursor": "page2"}
            return io.BytesIO(json.dumps(body).encode("utf-8"))

        got = fp.fetch_event_markets("KXCUP-27", opener=opener, sleep=lambda _: None)
        self.assertEqual([m["ticker"] for m in got], ["KXCUP-27-ANTS", "KXCUP-27-CATS"])
        self.assertEqual({m for m, _ in calls}, {"GET"})
        self.assertEqual(len(calls), 3)

    def test_respects_retrieval_flag_and_never_reads_picks(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sdir = root / "seasons" / "GL99"
            sdir.mkdir(parents=True)
            cfg = season([category("cup", choices=list(TEAMS))])
            (sdir / "season.json").write_text(json.dumps(cfg), encoding="utf-8")
            (sdir / "market_map.json").write_text(json.dumps(synthetic_mapping(cfg)), encoding="utf-8")
            (sdir / "picks.json").write_text('{"p1": {"cup": "SECRET-PICK"}}', encoding="utf-8")
            (sdir / "results.json").write_text("{}", encoding="utf-8")

            # Disabled retrieval makes zero HTTP calls.
            opener = mock.Mock(side_effect=AssertionError("network"))
            res = fp.fetch_season(sdir, cfg, synthetic_registry(retrieval=False), now=NOW, opener=opener,
                                  sleep=lambda _: None)
            self.assertEqual(res["status"], "disabled")
            self.assertFalse((sdir / fp.SNAPSHOT_FILE).exists())

            # Enabled retrieval fetches quotes without ever opening picks.json or results.json.
            opened: list[str] = []
            real_open, real_io_open = builtins.open, io.open

            def spy(real):
                def wrapped(file, *args, **kwargs):
                    opened.append(str(file))
                    return real(file, *args, **kwargs)
                return wrapped

            def ok_opener(req, timeout):
                markets = [
                    fake_market("KXCUP-27-ANTS", "Ants", "0.2200", "0.2400"),
                    fake_market("KXCUP-27-BEES", "Bees", "0.3900", "0.4100"),
                    fake_market("KXCUP-27-CATS", "Cats", "0.2600", "0.2800"),
                    fake_market("KXCUP-27-DOGS", "Dogs", "0.0900", "0.1100"),
                ]
                return io.BytesIO(json.dumps({"markets": markets}).encode("utf-8"))

            with mock.patch("builtins.open", spy(real_open)), mock.patch("io.open", spy(real_io_open)):
                res = fp.fetch_season(sdir, cfg, synthetic_registry(), now=NOW, opener=ok_opener, sleep=lambda _: None)

            self.assertEqual((res["status"], res["quotes"]), ("ok", 4))
            self.assertEqual([p for p in opened if Path(p).name in ("picks.json", "results.json")], [])
            snap = json.loads((sdir / fp.SNAPSHOT_FILE).read_text(encoding="utf-8"))
            self.assertEqual(snap["season"], "GL99")
            # Kalshi metadata updated_time is ignored so live orderbook age runs from retrieved_at.
            self.assertTrue(all(q["updated_time"] is None for q in snap["quotes"]))

            # End-to-end check: expected_points consumes the snapshot cleanly with Kalshi attribution.
            (sdir / "picks.json").write_text(json.dumps({"p1": {"cup": "Ants"}, "p2": {"cup": "Bees"},
                                                         "p3": {"cup": "Cats"}}), encoding="utf-8")
            proj = expected_points.site_projection(sdir, cfg, synthetic_registry(), NOW)
            self.assertIsNotNone(proj)
            self.assertEqual(proj["source_label"], "Kalshi")
            p1_cup = next(q for q in proj["players"][0]["questions"] if q["id"] == "cup")
            self.assertEqual(p1_cup["state"], "partial")
            self.assertGreater(p1_cup["lower_bound"], 1.0)


if __name__ == "__main__":
    unittest.main()
