"""When the build may publish projections, and what the release check refuses.

  python3 -m unittest discover -s scripts/tests -p "test_projection_publication.py" -v

Each test builds a temporary copy of the checkout holding a synthetic season GL99, and only
there turns permission on in data_sources.json. The real site/ and registry are never written.
No network.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _fixtures import reset_season_to_prereveal  # noqa: E402
from _probability_fixtures import ROUGH_BLOCK, TEAMS, books, category, mapping, picks, quotes, season  # noqa: E402
import build as site_build  # noqa: E402
import check_publication  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
COPIED_DIRS = ("scripts", "seasons", "site", "forms", "archive")
COPIED_FILES = ("players.json", "aliases.json", "history.json", "data_sources.json", ".gitignore", "certifiers.json")


def synthetic_season(**changes):
    cats = [category("cup", date="2099-06-01", choices=list(TEAMS)),
            category("prop", "exact", 3, date="2099-06-01", choices=["Yes", "No"])]
    return season(cats, **changes)


class ProjectionCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in COPIED_DIRS:
            shutil.copytree(REPO_ROOT / name, self.root / name, ignore=shutil.ignore_patterns("__pycache__"))
        for name in COPIED_FILES:
            shutil.copy2(REPO_ROOT / name, self.root / name)
        reset_season_to_prereveal(self.root)
        index = self.read("seasons/index.json")
        index["seasons"].append("GL99")
        self.write("seasons/index.json", index)
        self.disable_kalshi()
        self.set_season()

    def disable_kalshi(self):
        """Start synthetic publication tests with Kalshi disabled so each test explicitly enables what it checks."""
        registry = self.read("data_sources.json")
        provider = registry["providers"]["kalshi"]
        provider["status"] = "disabled_pending_authorization"
        for use in ("retrieval", "store_history", "publish_derived", "publish_raw", "name_attribution"):
            provider["data_use"][use] = False
        self.write("data_sources.json", registry)

    # -- helpers
    def read(self, rel):
        return json.loads((self.root / rel).read_text(encoding="utf-8"))

    def write(self, rel, data):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def set_season(self, picks_data=None, **changes):
        cfg = synthetic_season(**changes)
        self.write("seasons/GL99/season.json", cfg)
        self.write("seasons/GL99/market_map.json", mapping(cfg))
        self.write("seasons/GL99/picks.json", picks() if picks_data is None else picks_data)

    def authorize(self, **uses):
        """Turn permission on in the temporary copy only."""
        registry = self.read("data_sources.json")
        provider = registry["providers"]["kalshi"]
        provider["status"] = "active"
        provider["data_use"].update(uses or {"publish_derived": True})
        self.write("data_sources.json", registry)

    def snapshot_quotes(self, rows=None):
        rows = rows or quotes(now=dt.datetime.now(dt.timezone.utc))
        self.write("seasons/GL99/probability_snapshot.json",
                   {"season": "GL99", "quotes": [dataclasses.asdict(q) for q in rows]})

    def build(self, expect_success=True):
        done = subprocess.run([sys.executable, str(self.root / "scripts" / "build.py")], capture_output=True,
                              text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        if expect_success:
            self.assertEqual(done.returncode, 0, done.stderr)
        return done

    @property
    def artifact(self):
        return self.root / "site" / "data" / "GL99-projections.json"

    def check(self):
        return check_publication.run(self.root / "site", self.root, check_repo=False)

    def assertRefused(self, fragment):
        result = self.check()
        self.assertFalse(result["ok"])
        self.assertTrue(any(fragment in e for e in result["errors"]), result["errors"])

    def assertNothingPublished(self):
        self.assertEqual(list((self.root / "site" / "data").glob("*-projections.json")), [])
        self.assertNotIn("projections_file", self.read("site/data/GL99.json"))

    def tree(self):
        site = self.root / "site"
        return {p.relative_to(site).as_posix(): p.read_bytes() for p in sorted(site.rglob("*")) if p.is_file()}

    def forge_artifact(self, **extra):
        self.write("site/data/GL99-projections.json", {"generated_at": "2026-12-01T00:00+00:00", **extra})
        payload = self.read("site/data/GL99.json")
        payload["projections_file"] = "data/GL99-projections.json"
        self.write("site/data/GL99.json", payload)


class TestBuild(ProjectionCase):
    def test_a_rough_estimate_reaches_the_projections_file_without_raw_values(self):
        cfg = self.read("seasons/GL99/season.json")
        question_map = mapping(cfg)
        question_map["questions"]["cup"]["rough_estimate"] = ROUGH_BLOCK
        question_map["questions"]["cup"]["runner_up"] = {"rule": "loses_final", "method": "knockout_rounds",
                                                         "rounds": 7}
        self.write("seasons/GL99/market_map.json", question_map)
        now = dt.datetime.now(dt.timezone.utc)
        stamp = (now - dt.timedelta(minutes=10)).isoformat()
        rows = [dataclasses.replace(q, retrieved_at=stamp, updated_time=stamp) for q in books()]
        self.authorize()
        self.snapshot_quotes(rows + [q for q in quotes(now=now) if "-PROP-" in q.market_id])
        self.build()
        payload = self.read("site/data/GL99-projections.json")
        flags = {f for p in payload["players"] for r in p["questions"] if r["id"] == "cup" for f in r["flags"]}
        self.assertLessEqual({"rough_estimate_thin_market", "runner_up_estimated"}, flags)
        self.assertEqual(payload["covered_questions"], ["cup", "prop"])
        self.assertEqual(self.check()["errors"], [])

    def test_todays_registry_publishes_nothing_even_with_a_snapshot(self):
        self.snapshot_quotes()
        self.build()
        self.assertNothingPublished()
        self.assertEqual(self.check()["errors"], [])

    def test_permission_reveal_and_snapshot_publish_the_projection(self):
        self.authorize()
        self.snapshot_quotes()
        self.build()
        payload = self.read("site/data/GL99-projections.json")
        self.assertEqual(self.read("site/data/GL99.json")["projections_file"], "data/GL99-projections.json")
        self.assertEqual(payload["covered_questions"], ["cup", "prop"])
        self.assertEqual({e["player"]: e["projected_total"] for e in payload["players"]},
                         {"p1": 2.17, "p2": 5.9, "p3": 4.59})
        self.assertNotIn("source_label", payload)
        self.assertNotRegex(self.artifact.read_text(encoding="utf-8"),
                            r'(?i)kalshi|SYN-|"(bid|ask|midpoint|probability|market_id|volume)"')
        self.assertEqual(self.check()["errors"], [])
        for other in ("GL26", "GL27"):
            self.assertNotIn("projections_file", self.read(f"site/data/{other}.json"))
        before = self.tree()
        self.build()
        self.assertEqual(self.tree(), before)  # unchanged inputs, unchanged bytes

    def test_official_standings_are_the_same_with_and_without_projections(self):
        self.build()
        plain = self.read("site/data/GL99.json")
        self.authorize()
        self.snapshot_quotes()
        self.build()
        projected = self.read("site/data/GL99.json")
        for key in ("standings_current", "standings_projected", "projection_fallback", "categories", "champions"):
            self.assertEqual(projected[key], plain[key], key)

    def test_withdrawn_permission_removes_the_projection(self):
        self.authorize()
        self.snapshot_quotes()
        self.build()
        self.authorize(publish_derived=False)
        self.assertRefused("data_use.publish_derived")  # until the site is rebuilt
        self.build()
        self.assertNothingPublished()
        self.assertEqual(self.check()["errors"], [])

    def test_no_snapshot_or_no_usable_price(self):
        self.authorize()
        self.build()
        self.assertNothingPublished()
        self.snapshot_quotes(quotes(minutes_ago=30 * 60, now=dt.datetime.now(dt.timezone.utc)))  # all expired
        self.build()
        self.assertNothingPublished()

    def test_broken_snapshot_withholds_without_failing_the_build(self):
        self.authorize()
        self.write("seasons/GL99/probability_snapshot.json", {"season": "GL27", "quotes": []})
        done = self.build()
        self.assertIn("projections for GL99 withheld", done.stderr)
        self.assertNothingPublished()

    def test_attribution_needs_its_own_permission(self):
        self.authorize(publish_derived=True, name_attribution=True)
        self.snapshot_quotes()
        self.build()
        self.assertIn("Kalshi", self.read("site/data/GL99-projections.json")["source_label"])
        self.assertEqual(self.check()["errors"], [])
        self.authorize(name_attribution=False)
        self.assertRefused("names a provider")

    def test_committed_site_json_contains_nothing_kalshi_derived(self):
        self.build()
        gl27 = self.read("site/data/GL27.json")  # reset to pre-reveal in setUp
        self.assertNotIn("projections_file", gl27)
        self.assertNotIn("projection_fallback", gl27)
        text = (self.root / "site" / "data" / "GL27.json").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"(?i)kalshi|market_odds|runner_up_note|runner_up_estimated")
        # Revealed non-final season (GL99) carries build-time projection_fallback with zero market data.
        gl99 = self.read("site/data/GL99.json")
        self.assertIn("projection_fallback", gl99)
        gl99_text = (self.root / "site" / "data" / "GL99.json").read_text(encoding="utf-8")
        self.assertNotRegex(gl99_text, r"(?i)kalshi|market_odds|runner_up_note|runner_up_estimated")
        # Final seasons (GL26) do not carry projection_fallback.
        self.assertNotIn("projection_fallback", self.read("site/data/GL26.json"))


class TestReleaseCheckRefuses(ProjectionCase):
    def setUp(self):
        super().setUp()
        self.build()

    def test_artifact_without_permission(self):
        self.forge_artifact()
        self.assertRefused("publishing derived values is not authorized")

    def test_the_command_the_release_checks_run_fails(self):
        self.forge_artifact()
        done = subprocess.run([sys.executable, str(self.root / "scripts" / "check_publication.py"),
                               "--no-repo-scan", "--root", str(self.root), "--site", str(self.root / "site")],
                              capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(done.returncode, 1)

    def test_flag_set_while_the_provider_is_disabled(self):
        registry = self.read("data_sources.json")
        registry["providers"]["kalshi"]["data_use"]["publish_derived"] = True
        self.write("data_sources.json", registry)
        self.forge_artifact()
        self.assertRefused("publishing derived values is not authorized")
        done = subprocess.run([sys.executable, str(self.root / "scripts" / "sources.py"), "--check",
                               "--root", str(self.root)], capture_output=True, text=True,
                              env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(done.returncode, 1)
        self.assertIn("cannot be true while the provider is disabled", done.stderr)

    def test_raw_values_need_their_own_permission(self):
        self.authorize()
        self.forge_artifact(players=[{"questions": [{"midpoint": 0.2}]}])
        self.assertRefused("data_use.publish_raw")

    def test_provider_name_anywhere_on_the_site(self):
        path = self.root / "site" / "app.js"
        path.write_text(path.read_text(encoding="utf-8") + "\n// prices from KALSHI\n", encoding="utf-8")
        self.assertRefused("site/app.js: names a provider")

    def test_advertised_without_a_file(self):
        payload = self.read("site/data/GL99.json")
        payload["projections_file"] = "data/GL99-projections.json"
        self.write("site/data/GL99.json", payload)
        self.assertRefused("projections_file does not match")

    def test_projection_fallback_cannot_carry_market_data(self):
        payload = self.read("site/data/GL99.json")
        payload["projection_fallback"]["players"][0]["questions"][0]["source"] = "market_odds"
        self.write("site/data/GL99.json", payload)
        self.assertRefused("must not contain market_odds rows")
        payload = self.read("site/data/GL99.json")
        payload["projection_fallback"]["players"][0]["questions"][0]["source"] = "no_odds"
        payload["projection_fallback"]["players"][0]["questions"][0]["midpoint"] = 0.25
        self.write("site/data/GL99.json", payload)
        self.assertRefused("projection_fallback contains raw market data")

    def test_tracked_provider_data(self):
        self.snapshot_quotes()
        self.forge_artifact()
        git = lambda *args: subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)
        git("init", "-q")
        git("add", "-A")
        errors: list[str] = []
        check_publication.check_tracked_repository(self.root, errors)
        self.assertFalse(any("provider data" in e for e in errors), "both are ignored by default")
        git("add", "-f", "seasons/GL99/probability_snapshot.json", "site/data/GL99-projections.json")
        errors = []
        check_publication.check_tracked_repository(self.root, errors)
        self.assertEqual(sum("holds provider data" in e for e in errors), 2, errors)


class TestHiddenPredictions(ProjectionCase):
    """Two different hidden pick sets leave identical public output, with everything else enabled."""

    HIDDEN = (
        {"p1": {"cup": "Ants", "prop": "Yes"}, "p2": {"cup": "Bees", "prop": "No"}},
        {"p1": {"cup": "Dogs", "prop": "No"}, "p2": {"cup": "Cats", "prop": "Yes"}, "p3": {"cup": "Bees"}},
    )
    LOCKED = {"status": "locked", "reveals_at": None, "reveal_authorization": None}

    def setUp(self):
        super().setUp()
        self.authorize(publish_derived=True, name_attribution=True)
        self.snapshot_quotes()
        self.set_season(picks_data={}, **self.LOCKED)
        self.build()

    def test_projection_step_refuses_even_if_asked(self):
        registry = self.read("data_sources.json")
        outputs = []
        for hidden in self.HIDDEN:
            self.set_season(picks_data=hidden, **self.LOCKED)
            with mock.patch.multiple(site_build, SEASONS=self.root / "seasons",
                                     SITE_DATA=self.root / "site" / "data"):
                got = site_build.write_projection("GL99", self.read("seasons/GL99/season.json"), registry,
                                                  revealed=True, now="2026-12-05T00:00+00:00")
            self.assertIsNone(got)
            outputs.append(self.tree())
        self.assertEqual(outputs[0], outputs[1])
        self.assertNothingPublished()

    def test_build_output_does_not_depend_on_the_picks(self):
        baseline, outputs, messages = self.tree(), [], []
        for hidden in self.HIDDEN:
            self.set_season(picks_data=hidden, **self.LOCKED)
            done = self.build(expect_success=False)
            self.assertNotEqual(done.returncode, 0)  # unpublishable picks stop the build
            outputs.append(self.tree())
            messages.append(done.stderr.strip().splitlines()[-1])
        self.assertEqual(outputs, [baseline, baseline])
        self.assertEqual(messages[0], messages[1])  # not even the error depends on them
        for team in TEAMS:
            self.assertNotIn(team, messages[0])

    def test_artifact_for_an_unrevealed_season_is_refused(self):
        self.forge_artifact()
        self.assertRefused("not publishable")


if __name__ == "__main__":
    unittest.main()
