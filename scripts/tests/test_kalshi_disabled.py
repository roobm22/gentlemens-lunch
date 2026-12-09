"""The Kalshi integration is disabled scaffolding, and the repository keeps it that way.

  python3 -m unittest discover -s scripts/tests -p "test_kalshi_disabled.py" -v

Source inspection plus a pure adapter on hand-written objects. No network, no picks.
"""
from __future__ import annotations

import ast
import builtins
import datetime as dt
import io
import json
import re
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _probability_fixtures import NOW, SETTINGS, at, mapping, quotes, season  # noqa: E402
import kalshi_adapter  # noqa: E402
import market_map  # noqa: E402
import probabilities  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
# The modules that handle market data. None may see a prediction or the network.
MARKET_MODULES = ("probabilities", "market_map", "kalshi_adapter")
NETWORK = {"http", "urllib", "requests", "httpx", "aiohttp", "socket", "ssl", "yfinance", "websockets", "subprocess"}
PREDICTION_MODULES = {"publication", "expected_points", "d1_scoring_bridge", "publish_reveal", "public_archive_lib",
                      "final_snapshot", "build", "sqlite3"}
TRADING = re.compile(r"/portfolio|/orders|/balance|\b(create|place|submit|cancel|amend)_?orders?\b", re.I)


def source(name: str) -> str:
    return (REPO / "scripts" / f"{name}.py").read_text(encoding="utf-8")


def imports(name: str) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(source(name))):
        if isinstance(node, ast.Import):
            found |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add((node.module or "").split(".")[0])
    return found


def code_files():
    for base, pattern in (("scripts", "*.py"), ("worker/src", "*.ts"), ("worker/scripts", "*.mjs"), ("site", "*.js")):
        for path in sorted((REPO / base).rglob(pattern)):
            if "tests" not in path.parts and "node_modules" not in path.parts:
                yield path


class TestDisabled(unittest.TestCase):
    def test_market_modules_have_no_network_and_no_predictions(self):
        for name in MARKET_MODULES:
            self.assertFalse(imports(name) & (NETWORK | PREDICTION_MODULES), name)
            code = source(name)
            self.assertNotRegex(code, r"picks\.json|score_season|results\.json", name)

    def test_market_modules_never_open_predictions(self):
        opened: list[str] = []
        real_open, real_io_open = builtins.open, io.open

        def spy(real):
            def wrapper(file, *args, **kwargs):
                opened.append(str(file))
                return real(file, *args, **kwargs)
            return wrapper

        with mock.patch("builtins.open", spy(real_open)), mock.patch("io.open", spy(real_io_open)), \
                mock.patch.object(socket, "socket", side_effect=AssertionError("network")):
            self.assertEqual(market_map.check(), [])
            rows = {q.market_id: [q] for q in quotes()}
            event = probabilities.evaluate_event(
                {"Ants": "SYN-WIN-ANTS", "Bees": "SYN-WIN-BEES"}, rows, 1, SETTINGS, NOW)
            market_map.validate(mapping(season()), season())
        self.assertTrue(event.outcomes)
        self.assertTrue(any(p.endswith("market_map.json") for p in opened), "the spy saw no reads")
        private = str(REPO / "private")
        self.assertEqual([p for p in opened
                          if Path(p).name in ("picks.json", "results.json") or p.startswith(private)], [])

    def test_no_trading_code(self):
        for path in code_files():
            self.assertNotRegex(path.read_text(encoding="utf-8"), TRADING, path.name)

    def test_only_read_only_fetcher_calls_kalshi(self):
        for path in code_files():
            code = path.read_text(encoding="utf-8")
            if path.stem == "fetch_probabilities":
                self.assertNotRegex(code, r"external-api\.kalshi", path.name)
                self.assertIn("api.elections.kalshi.com/trade-api/v2", code)
            else:
                self.assertNotRegex(code, r"external-api\.kalshi|api\.elections\.kalshi|trade-api/v2", path.name)

    def test_only_read_only_fetcher_imports_the_adapter(self):
        for path in code_files():
            if path.stem not in ("kalshi_adapter", "fetch_probabilities"):
                self.assertNotIn("kalshi_adapter", path.read_text(encoding="utf-8"), path.name)

    def test_only_pages_deploy_fetches_ephemerally_and_worker_stays_untouched(self):
        for path in sorted((REPO / ".github" / "workflows").glob("*.yml")):
            text = path.read_text(encoding="utf-8")
            if path.name not in ("worker-ci.yml", "refresh-and-deploy.yml"):
                self.assertNotRegex(text, r"(?i)kalshi|probabilit|expected_points|market_map", path.name)
            if path.name == "refresh-and-deploy.yml":
                # Ephemeral fetch must happen strictly after the write-back manifest is saved.
                self.assertLess(text.index("refreshed-inputs"), text.index("fetch_probabilities.py"))
            self.assertNotRegex(text, r"(?i)kalshi_adapter\.py|expected_points\.py|external-api\.kalshi", path.name)
        for path in [REPO / "worker" / "wrangler.jsonc", REPO / "worker" / "wrangler.toml",
                     *sorted((REPO / "worker" / "src").rglob("*.ts")),
                     *sorted((REPO / "worker" / "migrations").glob("*.sql"))]:
            if path.exists():
                self.assertNotRegex(path.read_text(encoding="utf-8"), r"(?i)kalshi|probabilit", path.name)

    def test_no_snapshot_or_projection_file_is_in_the_repository(self):
        self.assertEqual(sorted(REPO.glob("seasons/*/probability_snapshot.json")), [])
        self.assertEqual(sorted(REPO.glob("site/data/*-projections.json")), [])


class TestAdapter(unittest.TestCase):
    MARKET = {  # hand-written; not a recorded response
        "ticker": "SYN-CUP-ANTS", "yes_sub_title": "Ants", "yes_bid_dollars": "0.2200",
        "yes_ask_dollars": "0.2400", "last_price_dollars": "0.2300", "volume_fp": "1500.00",
        "open_interest_fp": "900.00", "status": "active", "updated_time": at(5),
    }

    def quote(self, **changes):
        return kalshi_adapter.to_quote({**self.MARKET, **changes}, at(1))

    def test_converts_to_a_neutral_quote(self):
        got = self.quote()
        self.assertEqual((got.market_id, got.outcome, got.bid, got.ask, got.last_price, got.volume,
                          got.open_interest, got.status),
                         ("SYN-CUP-ANTS", "Ants", 0.22, 0.24, 0.23, 1500.0, 900.0, "open"))
        result = probabilities.market_probability([got], SETTINGS, NOW)
        self.assertEqual(result.state, "ok")
        self.assertAlmostEqual(result.value, 0.23)

    def judge(self, **changes):
        return probabilities.market_probability([self.quote(**changes)], SETTINGS, NOW)

    def test_empty_ask_and_unreadable_sides_have_no_midpoint(self):
        for changes in ({"yes_ask_dollars": "1.0000"}, {"yes_ask_dollars": None}, {"yes_ask_dollars": "n/a"},
                        {"yes_bid_dollars": "n/a"}, {"yes_bid_dollars": "n/a", "yes_ask_dollars": "0.0200"}):
            result = self.judge(**changes)
            self.assertEqual((result.state, result.value, result.midpoint), ("low_liquidity", None, None), changes)

    def test_empty_bid_is_a_zero_bid(self):
        for bid in ("0.0000", None):
            self.assertEqual(self.judge(yes_bid_dollars=bid).state, "wide_spread")
            self.assertAlmostEqual(self.judge(yes_bid_dollars=bid, yes_ask_dollars="0.0200").value, 0.01)

    def test_cent_fields_are_ignored(self):
        market = {k: v for k, v in self.MARKET.items() if not k.endswith("_dollars")}
        got = kalshi_adapter.to_quote({**market, "yes_bid": 22, "yes_ask": 24}, at(1))
        self.assertEqual((got.bid, got.ask), (None, None))

    def test_statuses(self):
        for given, expected in (("closed", "closed"), ("finalized", "settled"), ("determined", "settled"),
                                ("amended", "settled"), ("settled", "settled"), ("disputed", "closed"),
                                ("initialized", "inactive"), ("something_new", "inactive"), (None, "inactive")):
            self.assertEqual(self.quote(status=given).status, expected, given)

    def test_results(self):
        self.assertIsNone(self.quote().result)
        for given, expected in (("yes", "yes"), ("No", "no"), ("", None), ("scalar", None), (None, None), (1, None)):
            self.assertEqual(self.quote(status="finalized", result=given).result, expected, given)
        settled = self.judge(status="determined", result="no")
        self.assertEqual((settled.state, settled.value), ("eliminated_per_market", 0.0))
        self.assertEqual(self.judge(status="disputed", result="no").state, "closed_market")

    def test_needs_a_ticker(self):
        with self.assertRaises(ValueError):
            self.quote(ticker="")


if __name__ == "__main__":
    unittest.main()
