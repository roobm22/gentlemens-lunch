"""Phase 6 data and the existing backup and recovery model (docs/backup-and-snapshots.md).

  python3 -m unittest discover -s scripts/tests -p "test_backups_phase6_*.py" -v

A synthetic season with a certified result, a proposed one, a candidate, backup-source prices,
flags and a probability snapshot is archived by the three real scripts, restored from the monthly
backup alone into a second temporary checkout and rebuilt. No network and nothing real.
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _phase6_fixtures import CERTIFIER, EVENT_DAY, REPO_ROOT, Phase6Case  # noqa: E402
from _fixtures import CERTIFICATION  # noqa: E402

RESULTS = {
    "cup": {"status": "final", "winner": "Ants", "runner_up": "Bees", "date": EVENT_DAY,
            "certification": {**CERTIFICATION, "certified_by": CERTIFIER}},
    "prop": {"status": "proposed", "answer": "No", "date": EVENT_DAY, "source": "PROPOSED-SOURCE"},
}
# Strings that exist only in data an archive must not carry.
EXCLUDED_MARKERS = ("PROPOSED-SOURCE", "synthetic-cup", "SYN-", "midpoint", "market_id", "winner_only",
                    "covered_questions", "expected_remaining", "Synthetic backup feed")


class TestPhase6Recovery(Phase6Case):
    def setUp(self):
        super().setUp()
        self.refresh_from_backup()
        # Next trading session move raises an unusual_move flag to carry through backup and restore.
        self.refresh_from_backup(7000.0, now=dt.datetime(2027, 3, 4, 15, 0, tzinfo=dt.timezone.utc))
        self.check_results()
        self.write("seasons/GL99/results.json", RESULTS)
        self.authorize()
        self.snapshot_probabilities()
        self.build()
        self.script("weekly_snapshot.py", "--season", "GL99", "--period-date", "2027-06-06")
        self.script("monthly_backup.py", "--period", "2027-06")
        self.backup = self.read("archive/monthly-backups/2027/06/backup.json")
        self.stored = self.backup["seasons"]["GL99"]

    def restore(self) -> dict:
        """Rewrite the season's data files, and the shared name lists, from the monthly backup only,
        then rebuild with the repository's code and configuration."""
        original = self.site()
        season_dir = self.root / "seasons" / "GL99"
        for name in ("season.json", "picks.json", "results.json", "prices.json", "event_status.json",
                     "market_map.json", "probability_snapshot.json"):
            (season_dir / name).unlink()
        for path in (self.root / "site" / "data").glob("*GL99*.json"):
            path.unlink()
        self.write("seasons/GL99/season.json", {**self.stored["competition"], "categories": self.stored["questions"]})
        self.write("seasons/GL99/picks.json", self.stored["revealed_predictions"])
        self.write("seasons/GL99/results.json", self.stored["results"])
        self.write("seasons/GL99/prices.json", self.stored["market_prices"])
        self.write("players.json", self.backup["contestants"])
        self.write("aliases.json", self.backup["aliases"])
        self.write("history.json", self.backup["official_champions"])
        self.build()
        return original

    def test_a_restore_gives_the_same_standings_and_site_data(self):
        self.assertTrue(self.stored["market_prices"]["flags"])
        original, restored = self.restore(), self.site()
        for key in ("standings_current", "standings_projected", "champions", "tiebreak", "tiebreak_projected",
                    "prices_as_of", "prices_refresh", "players"):
            self.assertEqual(restored.get(key), original.get(key), key)
        self.assertEqual(restored["standings_current"][0]["points"], 5)
        # Everything a question shows, apart from the calendar block: candidates are not archived.
        strip = lambda data: [{k: v for k, v in c.items() if k != "event"} for c in data["categories"]]
        self.assertEqual(strip(restored), strip(original))
        events = {c["id"]: c["event"] for c in restored["categories"] if "event" in c}
        self.assertEqual({e["state"] for e in events.values()}, {"scheduled"})
        self.assertFalse([e for e in events.values() if "candidate" in e])
        self.assertEqual(self.read("site/data/prices-GL99.json"), self.read("seasons/GL99/prices.json"))
        self.assertEqual(self.check()["errors"], [])

    def test_rule_amendments_survive_monthly_backup_round_trip(self):
        amendment = [{"id": "amend-1", "date": "2027-02-01", "summary": "Synthetic clarification"}]
        self.set_season(rule_amendments=amendment)
        self.script("monthly_backup.py", "--period", "2027-06", "--force")
        backup = self.read("archive/monthly-backups/2027/06/backup.json")
        self.assertEqual(backup["seasons"]["GL99"]["competition"]["rule_amendments"], amendment)

    def test_a_restore_does_not_revive_the_proposed_result(self):
        self.assertEqual(list(self.stored["results"]), ["cup"])
        self.assertEqual(self.stored["results"]["cup"], RESULTS["cup"])  # the certification block intact
        self.restore()
        prop = self.question("prop")
        self.assertEqual((prop["status"], set(prop["points_awarded"].values())), ("pending", {0}))
        self.assertNotIn("prop", self.read("seasons/GL99/results.json"))
        # And a restored result without its certifier list is refused, not trusted.
        self.write("certifiers.json", {})
        self.assertRegex(self.build(expect_success=False).stderr, "UNCERTIFIED_RESULT")

    def test_what_the_archives_leave_out(self):
        written = [p for folder in ("monthly-backups/2027", "weekly-snapshots/GL99")
                   for p in (self.root / "archive" / folder).rglob("*.json")]
        self.assertEqual(len(written), 3)
        for path in written:
            text = path.read_text(encoding="utf-8")
            for marker in EXCLUDED_MARKERS:
                self.assertNotIn(marker, text, f"{path.name}: {marker}")
            self.assertNotRegex(text, r'(?i)kalshi|"(events|probability|certifiers|data_use)"')

    def test_provider_data_files_cannot_be_committed_or_archived_by_a_workflow(self):
        ignored = ["seasons/GL27/probability_snapshot.json", "site/data/GL27-projections.json"]
        done = subprocess.run(["git", "check-ignore", *ignored], cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(done.stdout.split(), ignored)
        for name in ("monthly-public-backup.yml", "weekly-standings-snapshot.yml"):
            text = (REPO_ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            for line in text.splitlines():
                if line.strip().startswith("git add "):
                    self.assertTrue(all(p.startswith("archive/") for p in line.split()[2:]), line)


class TestArchivedSnapshotsStayPublicOnly(Phase6Case):
    def test_before_the_reveal_nothing_private_is_archived(self):
        self.set_season(status="locked", reveals_at=None, reveal_authorization=None)
        for name, args in (("weekly_snapshot.py", ["--season", "GL99", "--period-date", "2027-06-06"]),
                           ("monthly_backup.py", ["--period", "2027-06"])):
            refused = self.script(name, *args, ok=False)  # picks present before the reveal
            self.assertNotIn("Cats", refused.stdout + refused.stderr)
        (self.root / "seasons" / "GL99" / "picks.json").unlink()
        self.script("monthly_backup.py", "--period", "2027-06")
        stored = json.loads((self.root / "archive/monthly-backups/2027/06/backup.json").read_text("utf-8"))
        self.assertIsNone(stored["seasons"]["GL99"]["revealed_predictions"])


if __name__ == "__main__":
    unittest.main()
