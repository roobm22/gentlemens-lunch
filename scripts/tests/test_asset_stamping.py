"""Deployed asset URLs carry content hashes (GL-08).

  python3 -m unittest discover -s scripts/tests -p "test_asset_stamping.py" -v
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import stamp_assets  # noqa: E402

SITE = Path(__file__).resolve().parent.parent.parent / "site"


class TestAssetStamping(unittest.TestCase):
    def test_every_asset_gets_a_hash_that_changes_with_its_content(self):
        with tempfile.TemporaryDirectory() as td:
            site = Path(td)
            for name in ("index.html", "style.css", "config.js", "submissions.js", "app.js"):
                shutil.copy2(SITE / name, site / name)
            first = stamp_assets.stamp(site)
            self.assertEqual(set(first), {"style.css", "config.js", "submissions.js", "app.js"})
            html = (site / "index.html").read_text(encoding="utf-8")
            for name, digest in first.items():
                self.assertIn(f"{name}?v={digest}", html)
            (site / "app.js").write_text("// changed\n", encoding="utf-8")
            second = stamp_assets.stamp(site)  # re-stamping replaces the old hash
            self.assertNotEqual(first["app.js"], second["app.js"])
            self.assertEqual(first["style.css"], second["style.css"])
            self.assertEqual((site / "index.html").read_text(encoding="utf-8").count("?v="), 4)


if __name__ == "__main__":
    unittest.main()
