"""One synthetic season walked through the whole Phase 6 chain.

  python3 -m unittest discover -s scripts/tests -p "test_phase6_integration.py" -v

Registry, build, price refresh, projections, result check, proposal, certification and archives,
each by the real module, on GL99 in a temporary copy of the checkout with mocked providers and a
fake GitHub. No network. Each step's own rules are tested in its suite; this checks the hand-offs.
Recovery from the archives is in test_backups_phase6_recovery.py.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _fixtures import CERTIFICATION  # noqa: E402
from _phase6_fixtures import (  # noqa: E402
    AFTER_EVENT, CERTIFIER, CERTIFIERS, CLOSE, EVENT_DAY, HISTORICAL, PICKS, REPO_ROOT, UTC, Phase6Case)
from test_market_data import Feed  # noqa: E402
from test_propose_results import FakeRepository  # noqa: E402
from test_workflow_safety import GATES, MAIN, WORKFLOWS, parse, writes  # noqa: E402

import certification  # noqa: E402
import certification_check  # noqa: E402
import event_status  # noqa: E402
import expected_points  # noqa: E402
import glcore  # noqa: E402
import observations  # noqa: E402
import ops_status  # noqa: E402
import propose_results  # noqa: E402
import sources  # noqa: E402
from providers import Quote  # noqa: E402
from publication import PrivacyViolationError  # noqa: E402

RESULTS = "seasons/GL99/results.json"
WEEK, MONTH = "2027-06-06", "2027-06"
ARCHIVES = ("archive/weekly-snapshots/GL99", "archive/monthly-backups/2027",
            "archive/final-snapshots/GL99.json")


def certified(**result) -> dict:
    return {"status": "final", **result, "certification": {**CERTIFICATION, "certified_by": CERTIFIER}}


def by_player(rows, field: str = "points") -> dict:
    return {r.get("player") or r["participant_id"]: r[field] for r in rows}


class TestOneSeason(Phase6Case):
    def test_from_registry_to_final_snapshot(self):
        self.registry_and_build()
        self.price_refresh()
        self.projections_only_after_reveal()
        self.sports_candidate()
        self.proposal()
        self.uncertified_final_is_refused()
        self.certification_of_one_question()
        self.final_season()

    # 1 ------------------------------------------------------------ registry and build
    def registry_and_build(self):
        self.assertEqual(sources.check(self.root), [])
        for check in ("market_map.py", "sports_results.py", "certification.py"):
            self.script(check, "--check")
        self.set_season(status="locked", reveals_at=None, reveal_authorization=None)
        (self.root / "seasons" / "GL99" / "picks.json").unlink()
        history = self.files(*HISTORICAL)
        self.build()
        first = self.tree()
        self.assertIn("Data files rewritten: none", self.build().stdout)
        self.assertEqual(self.tree(), first)
        self.assertEqual(self.files(*HISTORICAL), history)
        for year in range(17, 27):  # the site data of past seasons is what the repository holds
            name = f"data/GL{year}.json"
            self.assertEqual(first[name], (REPO_ROOT / "site" / name).read_bytes(), name)
        self.history = history

    # 2 ------------------------------------------------------------ price refresh
    def freshness(self, prices, now):
        registry = sources.load_registry(self.root / "data_sources.json")
        derived = observations.from_prices(registry, self.read("seasons/GL99/season.json"), prices, now)
        return derived["sp500_index"]["freshness"]

    def price_refresh(self):
        primary = Feed()
        prices = self.refresh_prices(CLOSE + dt.timedelta(minutes=5), primary=primary,
                                     backup=Feed(default=Quote(5000.0, CLOSE, "USD")))
        self.assertTrue(primary.calls)
        self.assertEqual(prices["latest"], {"^GSPC": 5000.0})
        used = prices["observations"]["latest"]["^GSPC"]
        self.assertEqual((used["provider"], used["role"]), ("synthetic_backup", "backup"))

        # Hourly run after the close with today's closing quote already stored skips the closed market.
        after_close = Feed()
        skipped = self.refresh_prices(CLOSE + dt.timedelta(minutes=65), primary=after_close)
        self.assertEqual((skipped["refresh"]["status"], after_close.calls), ("complete", []))

        # Outage during the next trading session fails and retains the previous closing value.
        thursday = dt.datetime(2027, 3, 4, tzinfo=UTC)
        outage = self.refresh_prices(thursday.replace(hour=15))
        self.assertEqual(outage["refresh"]["status"], "failed")
        for key in ("latest", "as_of", "retrieved_at", "observations"):
            self.assertEqual(outage[key], prices[key], key)

        for now, expected in ((CLOSE + dt.timedelta(hours=3), "closed_market"),
                              (thursday.replace(hour=15), "fresh"), (thursday.replace(hour=17), "stale")):
            self.assertEqual(self.freshness(outage, now), expected, now)
        self.build()
        shown = self.question("index")["market"]["observation"]
        self.assertEqual((shown["source"], shown["backup"], shown["retained"]), ("Synthetic Backup", True, True))
        self.assertEqual((shown["closed_until"], shown["stale_after"]),
                         ("2027-03-04T14:30:00+00:00", "2027-03-04T16:30:00+00:00"))

    # 3 ------------------------------------------------------------ projections
    def projections_only_after_reveal(self):
        self.authorize()  # in the temporary registry only
        self.snapshot_probabilities()
        self.build()
        self.assertNothingPublished()
        blank = self.tree()
        picks_path = self.root / "seasons" / "GL99" / "picks.json"
        for secret in ("HIDDEN-ALPHA", "HIDDEN-BRAVO"):
            self.write("seasons/GL99/picks.json", {p: dict.fromkeys(row, secret) for p, row in PICKS.items()})
            refused = self.build(expect_success=False)
            self.assertNotEqual(refused.returncode, 0)
            self.assertNotIn(secret, refused.stdout + refused.stderr)
            self.assertEqual(self.tree(), blank)  # byte for byte, whatever the hidden picks say
            cfg = self.read("seasons/GL99/season.json")
            with self.assertRaises(PrivacyViolationError) as caught:
                expected_points.project(cfg, self.read("seasons/GL99/picks.json"), {}, None, [], None,
                                        now=dt.datetime.now(UTC))
            self.assertNotIn(secret, str(caught.exception))
        picks_path.unlink()

        self.set_season()  # revealed, with picks
        self.build()
        projection = self.projection()
        self.assertEqual(projection["covered_questions"], ["cup", "prop", "index"])
        self.assertTrue(projection["ranked"])
        self.assertEqual({e["id"]: e["states"] for e in projection["excluded_questions"]},
                         {"shield": ["partial"]})
        first = next(e for e in projection["players"] if e["player"] == "p1")
        shield = self.row("p1", "shield")
        self.assertEqual((shield["state"], shield["lower_bound"]), ("partial", 1.5))  # 5 points x 0.30
        index_row = self.row("p1", "index")
        self.assertEqual((index_row["state"], index_row["source"], index_row["expected"]),
                         ("full", "todays_value", 5.0))
        self.assertAlmostEqual(first["projected_total"], 7.17)  # cup 1.57 + prop 0.60 + index 5.0, no lower bound
        self.assertEqual(first["projected_rounded"], 7)
        self.assertNotRegex(self.artifact.read_text(encoding="utf-8"), r'(?i)kalshi|SYN-|"(bid|ask|midpoint)"')
        self.assertEqual(self.check()["errors"], [])

    def projection(self) -> dict:
        return self.read("site/data/GL99-projections.json")

    def row(self, player: str, cid: str) -> dict:
        mine = next(e for e in self.projection()["players"] if e["player"] == player)
        return next(q for q in mine["questions"] if q["id"] == cid)

    # 4 ------------------------------------------------------------ sports candidate
    def sports_candidate(self):
        entry = self.check_results()["events"]["gl99_cup"]
        candidate = event_status.usable_candidate(entry)
        self.assertEqual((entry["state"], candidate["winner"], candidate["runner_up"]),
                         ("final_available", "Ants", "Bees"))
        self.build()
        cup = self.question("cup")
        self.assertEqual(cup["event"]["candidate"]["winner"], "Ants")
        self.assertEqual((cup["status"], set(cup["points_awarded"].values())), ("pending", {0}))
        for player in PICKS:
            self.assertEqual(self.row(player, "cup")["state"], "awaiting_certification")
        self.assertNotIn("cup", self.projection()["covered_questions"])

    # 5 ------------------------------------------------------------ proposal
    def propose(self, repo) -> str:
        lines: list[str] = []
        self.assertEqual(propose_results.run(self.root, repo, log=lines.append), 0)
        return lines[0]

    def proposal(self):
        before = self.site()
        repo = FakeRepository()
        self.assertIn("opened pull request #1", self.propose(repo))
        branch_text = repo.read(RESULTS, "results/GL99/cup")[0]
        self.assertIn('"status": "proposed"', branch_text)
        self.assertNotIn("certification", branch_text)
        self.assertEqual(repo.read(RESULTS, "main")[0], None)  # nothing on main
        logged = list(repo.log)
        self.assertIn("unchanged", self.propose(repo))
        self.assertEqual((len(repo.pull_list), repo.log), (1, logged))

        # Even merged to main, a proposal scores nothing, officially or projected.
        (self.root / RESULTS).write_text(branch_text, encoding="utf-8")
        self.assertIn("already proposed on main", self.propose(FakeRepository(branch_text)))
        self.build()
        for key in ("standings_current", "standings_projected"):
            self.assertEqual(self.site()[key], before[key], key)
        self.assertEqual(self.question("cup")["status"], "pending")
        self.assertEqual(self.row("p1", "cup")["state"], "awaiting_certification")
        self.script("weekly_snapshot.py", "--season", "GL99", "--period-date", "2027-05-30")
        snapshot = self.read("archive/weekly-snapshots/GL99/2027-05-30.json")
        cup = next(q for q in snapshot["questions"] if q["id"] == "cup")
        self.assertEqual((cup["settlement_status"], cup["actual_outcome"], cup["projected_outcome"]),
                         ("pending", None, None))
        keys = {item.key for item in ops_status.collect(self.root, AFTER_EVENT, sizes={}) if item.action}
        self.assertIn("certify:GL99:cup", keys)
        self.proposed_text = branch_text

    # 6 ------------------------------------------------------------ certification
    def uncertified_final_is_refused(self):
        self.write(RESULTS, {"cup": {"status": "final", "winner": "Ants", "runner_up": "Bees"}})
        site, archives = self.tree(), self.files(*ARCHIVES)
        for name, args in (("certification.py", ["--check"]), ("build.py", []),
                           ("weekly_snapshot.py", ["--season", "GL99", "--period-date", WEEK]),
                           ("monthly_backup.py", ["--period", MONTH]),
                           ("final_snapshot.py", ["--season", "GL99"])):
            refused = self.script(name, *args, ok=False)
            self.assertRegex(refused.stderr, "certification|UNCERTIFIED_RESULT", name)
        self.assertIn("certification", self.script("check_publication.py", "--no-repo-scan", ok=False).stdout)
        with self.assertRaises(certification.CertificationError):
            propose_results.load_open(self.root)
        with self.assertRaises(certification.CertificationError):
            glcore.score_season_data(self.read("seasons/GL99/season.json"), PICKS, self.read(RESULTS), None)
        self.assertEqual((self.tree(), self.files(*ARCHIVES)), (site, archives))
        (self.root / RESULTS).write_text(self.proposed_text, encoding="utf-8")

    def scored(self) -> dict:
        """The existing scorer on the files as they are."""
        return glcore.score_season_data(*(self.read(f"seasons/GL99/{n}.json")
                                          for n in ("season", "picks", "results", "prices")))

    def assert_archives_agree(self, snapshot_date: str, month: str):
        site = by_player(self.site()["standings_current"])
        self.script("weekly_snapshot.py", "--season", "GL99", "--period-date", snapshot_date)
        weekly = self.read(f"archive/weekly-snapshots/GL99/{snapshot_date}.json")
        self.assertEqual(by_player(weekly["current_standings"]["entries"]), site)
        self.script("monthly_backup.py", "--period", month)
        backup = self.read(f"archive/monthly-backups/{month[:4]}/{month[5:]}/backup.json")
        self.assertEqual(by_player(backup["seasons"]["GL99"]["standings_current"]["entries"]), site)
        self.script("monthly_backup.py", "--verify")

    def certification_of_one_question(self):
        entry = certified(winner="Ants", runner_up="Bees", date=EVENT_DAY, source="synthetic")
        change = {RESULTS: (self.proposed_text, glcore.json_text({"cup": entry}))}
        verdict = lambda author: certification_check.evaluate(change, author, [], "h" * 40, CERTIFIERS)
        self.assertEqual(verdict(CERTIFIERS[CERTIFIER]["github"]), [])
        self.assertTrue(verdict("someone-else"))

        self.write(RESULTS, {"cup": entry})
        self.build()
        cup = self.question("cup")
        official = next(c for c in self.scored()["categories"] if c["id"] == "cup")
        self.assertEqual((cup["status"], cup["points_awarded"]), ("final", official["points_awarded"]))
        self.assertEqual(cup["points_awarded"], {"p1": 5, "p2": 3, "p3": 0})
        self.assertEqual(self.site()["standings_current"], self.scored()["standings_current"])
        for player in PICKS:
            row = self.row(player, "cup")
            self.assertEqual((row["state"], row["points"]), ("settled", cup["points_awarded"][player]))
            self.assertNotIn("expected", row)
        self.assertEqual(by_player(self.projection()["players"], "actual"),
                         by_player(self.site()["standings_current"]))
        self.assertNotIn("cup", self.projection()["covered_questions"])
        self.assertEqual(self.check()["errors"], [])
        self.assert_archives_agree(WEEK, MONTH)
        self.assertFalse((self.root / "archive" / "final-snapshots" / "GL99.json").exists())  # not final yet

    def final_season(self):
        results = self.read(RESULTS) | {
            "shield": certified(winner="Cats", runner_up="Bees", date=EVENT_DAY),
            "prop": certified(answer="No", date=EVENT_DAY),
            "index": certified(value=5050, date="2027-12-31")}
        self.write(RESULTS, results)
        self.set_season(status="final")
        self.build()
        self.assertNothingPublished()  # nothing left to forecast
        site = self.site()
        self.assertEqual({c["status"] for c in site["categories"]}, {"final"})
        self.assertEqual(site["standings_current"], self.scored()["standings_current"])
        self.script("final_snapshot.py", "--season", "GL99")
        final = self.read("archive/final-snapshots/GL99.json")
        self.assertEqual(by_player(final["final_standings"]), by_player(site["standings_current"]))
        self.assertEqual(by_player(final["final_standings"], "rank"), by_player(site["standings_current"], "rank"))
        self.assertEqual(final["official_champions"], site["champions"])
        self.assert_archives_agree("2027-12-26", "2027-12")
        self.script("final_snapshot.py", "--verify")
        self.assertEqual(self.check()["errors"], [])
        now = self.files(*HISTORICAL)
        now.pop("archive/final-snapshots/GL99.json")
        self.assertEqual(now, self.history)


# 7 ---------------------------------------------------------------- workflows

@unittest.skipUnless(shutil.which("ruby") or os.environ.get("CI"), "ruby is needed to read the workflows")
class TestTheChainStaysGated(unittest.TestCase):
    """The jobs that would run the steps above, with part A's workflow helpers."""

    def jobs(self, name):
        return parse(WORKFLOWS / name)["jobs"]

    def test_each_automated_step_is_off_by_default(self):
        refresh = self.jobs("refresh-and-deploy.yml")
        sports = next(s for s in refresh["build"]["steps"] if "sports_results.py" in str(s.get("run")))
        self.assertTrue(sports["if"].startswith("vars.PHASE6_SPORTS_RESULTS == 'true' &&"))
        self.assertIn("vars.PHASE6_HOURLY_PRICES == 'true'", refresh["build"]["if"])
        for name, job, gate in (("propose-results.yml", "propose", "PHASE6_RESULT_PROPOSALS"),
                                ("ops-status.yml", "report", "PHASE6_MONITORING")):
            self.assertIn(gate, GATES)
            self.assertEqual(self.jobs(name)[job]["if"], f"vars.{gate} == 'true' && {MAIN}")

    def test_a_feature_branch_can_neither_write_back_nor_publish(self):
        refresh = self.jobs("refresh-and-deploy.yml")
        self.assertEqual(writes(refresh["build"]["permissions"]), set())  # the job that runs the scripts
        for job in ("commit", "deploy"):
            self.assertIn(MAIN, refresh[job]["if"])
        env = {"GITHUB_REF": "refs/heads/results/GL99/cup", "GITHUB_TOKEN": "synthetic",
               "GITHUB_REPOSITORY": "synthetic/synthetic"}
        refused = io.StringIO()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stderr(refused), \
                mock.patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("network")):
            self.assertEqual(propose_results.main([]), 1)
            self.assertEqual(ops_status.main(["--publish"]), 1)
        self.assertEqual(refused.getvalue().count("ERROR"), 2)


if __name__ == "__main__":
    unittest.main()
