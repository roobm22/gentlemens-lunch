"""Unchanged data leaves the built site byte-identical (issue #20).

  python3 -m unittest discover -s scripts/tests -p "test_deterministic_build.py" -v

Builds a temporary copy of the checkout, reset to the pre-reveal state, with a
synthetic GL27 price file. No network, and the real site/ is never written.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _fixtures import reset_season_to_prereveal  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
COPIED_DIRS = ("scripts", "seasons", "site", "forms", "archive")
COPIED_FILES = ("players.json", "aliases.json", "history.json", "data_sources.json", "certifiers.json")
OLD_STAMP = "2000-01-01T00:00+00:00"  # any stamp a later build could not have written
STAMP = "2026-12-01T21:00+00:00"


def synthetic_prices(aapl=111.0):
    return {"latest": {"AAPL": aapl}, "market_caps": {}, "as_of": STAMP, "source": "synthetic",
            "retrieved_at": {"latest": {"AAPL": STAMP}, "market_caps": {}}}


class TestDeterministicBuild(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in COPIED_DIRS:
            shutil.copytree(REPO_ROOT / name, self.root / name,
                            ignore=shutil.ignore_patterns("__pycache__"))
        for name in COPIED_FILES:
            shutil.copy2(REPO_ROOT / name, self.root / name)
        reset_season_to_prereveal(self.root)
        self.write_prices(synthetic_prices())
        self.build()
        # Backdate every stamp, so a rewrite is visible even within the same minute.
        for path in self.data_files():
            payload = json.loads(path.read_text(encoding="utf-8"))
            if "generated_at" in payload:
                payload["generated_at"] = OLD_STAMP
                self.write_json(path, payload)

    # -- helpers
    def write_json(self, path, data):
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def write_prices(self, prices):
        self.write_json(self.root / "seasons" / "GL27" / "prices.json", prices)

    def data_files(self):
        return sorted((self.root / "site" / "data").glob("*.json"))

    def build(self, hash_seed="0"):
        subprocess.run([sys.executable, str(self.root / "scripts" / "build.py")], check=True,
                       capture_output=True, env={**os.environ, "PYTHONHASHSEED": hash_seed,
                                                 "PYTHONDONTWRITEBYTECODE": "1"})

    def snapshot(self):
        site = self.root / "site"
        return {p.relative_to(site).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
                for p in sorted(site.rglob("*")) if p.is_file()}

    def stamp_of(self, name):
        return json.loads((self.root / "site" / "data" / name).read_text(encoding="utf-8"))["generated_at"]

    def changed(self, before):
        after = self.snapshot()
        self.assertEqual(set(after), set(before))
        return sorted(name for name in after if after[name][0] != before[name][0])

    # -- tests
    def test_unchanged_inputs_write_nothing(self):
        before = self.snapshot()
        self.build(hash_seed="1")  # a different set iteration order must not matter
        self.build(hash_seed="2")
        self.assertEqual(self.snapshot(), before)  # same bytes, and no file was even rewritten

    def test_gl27_price_change_rewrites_only_gl27(self):
        before = self.snapshot()
        self.write_prices(synthetic_prices(aapl=222.0))
        self.build()
        self.assertEqual(self.changed(before), ["data/GL27.json", "data/prices-GL27.json"])
        self.assertNotEqual(self.stamp_of("GL27.json"), OLD_STAMP)
        self.assertEqual(self.stamp_of("GL26.json"), OLD_STAMP)
        self.assertEqual(self.stamp_of("index.json"), OLD_STAMP)

    def test_newer_observation_time_is_a_data_change(self):
        before = self.snapshot()
        prices = synthetic_prices()
        prices["as_of"] = prices["retrieved_at"]["latest"]["AAPL"] = "2026-12-02T21:00+00:00"
        self.write_prices(prices)
        self.build()
        self.assertEqual(self.changed(before), ["data/GL27.json", "data/prices-GL27.json"])

    def test_markets_metadata_and_price_snapshot(self):
        payload = json.loads((self.root / "site" / "data" / "GL27.json").read_text(encoding="utf-8"))
        by_id = {c["id"]: c["market"] for c in payload["categories"]}
        aapl = by_id["aapl"]["observation"]
        self.assertEqual((aapl["available"], aapl["source"], aapl["backup"], aapl["observed_at"]),
                         (True, "Yahoo Finance", False, None))
        self.assertTrue(aapl["stale_after"])  # judged from retrieval, and fixed by the data alone
        self.assertEqual(by_id["gold"]["observation"], {"available": False})
        self.assertEqual([q["symbol"] for q in by_id["mag7"]["quotes"]],
                         ["AAPL", "AMZN", "GOOG", "META", "MSFT", "NVDA", "TSLA"])
        self.assertFalse(by_id["fed_rate"]["reference_check"]["available"])
        self.assertEqual((self.root / "site" / "data" / "prices-GL27.json").read_bytes(),
                         (self.root / "seasons" / "GL27" / "prices.json").read_bytes())
        self.assertEqual(list((self.root / "site" / "data").glob("prices-*.json")),
                         [self.root / "site" / "data" / "prices-GL27.json"])  # no final season

    def test_index_change_rewrites_only_the_index(self):
        before = self.snapshot()
        path = self.root / "history.json"
        history = json.loads(path.read_text(encoding="utf-8"))
        history[0]["note"] = "Synthetic note."
        self.write_json(path, history)
        self.build()
        self.assertEqual(self.changed(before), ["data/index.json"])
        self.assertNotEqual(self.stamp_of("index.json"), OLD_STAMP)

    def test_formatting_drift_is_repaired_without_a_new_stamp(self):
        path = self.root / "site" / "data" / "GL27.json"
        canonical = path.read_bytes()
        path.write_text(json.dumps(json.loads(canonical)), encoding="utf-8")
        self.build()
        self.assertEqual(path.read_bytes(), canonical)

    def test_unreadable_output_is_rebuilt(self):
        path = self.root / "site" / "data" / "GL27.json"
        path.write_text("<<<<<<< conflict marker", encoding="utf-8")
        self.build()
        self.assertNotEqual(self.stamp_of("GL27.json"), OLD_STAMP)

    def test_changed_sheet_is_copied(self):
        before = self.snapshot()
        sheet = self.root / "forms" / "GL27" / "picks_sheet.html"
        sheet.write_text(sheet.read_text(encoding="utf-8") + "<!-- synthetic -->\n", encoding="utf-8")
        self.build()
        self.assertEqual(self.changed(before), ["sheets/GL27.html"])


if __name__ == "__main__":
    unittest.main()
