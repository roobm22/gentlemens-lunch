"""Only a certified result is official, on every path that can publish one.

  python3 -m unittest discover -s scripts/tests -p "test_certification.py" -v

Synthetic season GL99 in temporary copies of the checkout; the pull request check runs against a
fake GitHub. No network, and no real picks or results are changed.
"""
from __future__ import annotations

import base64
import contextlib
import copy
import datetime as dt
import io
import json
import sys
import unittest
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _fixtures import CERTIFICATION, certify  # noqa: E402
from _probability_fixtures import category, picks, season, TEAMS  # noqa: E402
from test_projection_publication import ProjectionCase  # noqa: E402

import certification  # noqa: E402
import certification_check as check  # noqa: E402
import d1_scoring_bridge as bridge  # noqa: E402
import event_status  # noqa: E402
import final_snapshot  # noqa: E402
import github_api  # noqa: E402
import glcore  # noqa: E402
import monthly_backup  # noqa: E402
import public_archive_lib as pal  # noqa: E402
import weekly_snapshot  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
CERTIFIERS = {"robert": {"github": "certifier-account"}}
NOW = dt.datetime(2027, 6, 10, 12, 0, tzinfo=dt.timezone.utc)

FINAL = {"cup": {"status": "final", "winner": "Cats", "runner_up": "Ants", "date": "2027-06-01"},
         "prop": {"status": "final", "answer": "Yes", "date": "2027-06-01"}}
PROPOSED = {"cup": {"status": "proposed", "winner": "Cats", "runner_up": "Ants", "date": "2027-06-01",
                    "score": "PROPOSED-SCORE", "source": "PROPOSED-SOURCE"},
            "prop": {"status": "proposed", "answer": "Yes", "date": "2027-06-01"}}


def cats():
    return [category("cup", choices=list(TEAMS)), category("prop", "exact", 3, choices=["Yes", "No"])]


# ---------------------------------------------------------------- the data rule

class TestDataRule(unittest.TestCase):
    def score(self, results, sid="GL99"):
        return glcore.score_season_data(season(cats(), id=sid), picks(), results, None)

    def test_a_final_result_needs_a_certification(self):
        with self.assertRaisesRegex(certification.CertificationError, "GL99 cup: has no certification block"):
            self.score(FINAL)
        self.assertEqual(self.score(certify(FINAL))["current"], {"p1": 6, "p2": 0, "p3": 5})

    def test_any_spelling_of_final_and_any_new_season_id_is_covered(self):
        for status in ("Final", " FINAL "):
            with self.assertRaises(certification.CertificationError):
                self.score({"cup": {"status": status, "winner": "Cats"}})
        for sid in ("GL27", "GL28", "SYNTH-GL27", "", None):
            self.assertTrue(certification.needs_certification(sid), sid)

    def test_historical_seasons_are_grandfathered_and_unchanged(self):
        for year in range(16, 27):
            self.assertFalse(certification.needs_certification(f"GL{year}"))
        self.assertEqual(glcore.score_season("GL26")["champions"], ["bob"])

    def test_the_certifier_must_be_listed(self):
        results = certify(FINAL)
        results["cup"]["certification"]["certified_by"] = "jack"
        with self.assertRaisesRegex(certification.CertificationError, "not a certifier"):
            self.score(results)
        self.assertEqual(certification.load_certifiers(Path("/nonexistent")), {})  # fails closed
        self.assertTrue(certification.result_problems("GL99", certify(FINAL), {}))

    def test_every_certification_field_is_required(self):
        for field in ("certified_by", "certified_at", "source", "effective", "rule_interpretation", "corrections"):
            block = {k: v for k, v in CERTIFICATION.items() if k != field}
            self.assertTrue(certification.certification_problems(block, CERTIFIERS | {"robert": {}}), field)
        for change in ({"certified_at": "2027-06-01"}, {"source": " "}, {"effective": "June 1"},
                       {"corrections": [{"reason": "x"}]}, {"rule_interpretation": 3}):
            self.assertTrue(certification.certification_problems(CERTIFICATION | change,
                                                                 certification.load_certifiers()), change)
        self.assertEqual(certification.certification_problems(CERTIFICATION, certification.load_certifiers()), [])

    def test_the_configured_certifier_and_code_owner_agree(self):
        certifiers = certification.load_certifiers()
        self.assertIn("robert", certifiers)
        owners = (REPO / ".github" / "CODEOWNERS").read_text(encoding="utf-8")
        rules = {row.split()[0]: set(row.split()[1:]) for row in owners.splitlines()
                 if row.strip() and not row.startswith("#")}
        accounts = {f"@{info['github']}" for info in certifiers.values()}
        # A second owner on results only, so a certification pull request the certifier opens can be
        # reviewed. Who may certify, and the gate itself, stay with the certifier alone.
        results = rules.pop("seasons/*/results.json")
        self.assertEqual(results, accounts | {"@jackheaps98"})
        self.assertGreaterEqual(set(rules), {
            "certifiers.json", "history.json", ".github/CODEOWNERS", ".github/workflows/",
            "scripts/certification.py", "scripts/certification_check.py", "scripts/github_api.py",
            "scripts/glcore.py", "scripts/check_publication.py", "scripts/public_archive_lib.py",
            "scripts/d1_scoring_bridge.py", "scripts/release-checks.sh",
        })
        for path, owned_by in rules.items():
            self.assertEqual(owned_by, accounts, path)

    def test_post_gl26_non_final_statuses_are_strictly_gated(self):
        # Cancelled and postponed rulings require certification after GL26.
        for status in ("cancelled", "postponed"):
            with self.subTest(uncertified=status):
                with self.assertRaisesRegex(certification.CertificationError, "has no certification block"):
                    self.score({"cup": {"status": status}})
            with self.subTest(certified=status):
                scored = self.score({"cup": {"status": status, "certification": CERTIFICATION}})
                self.assertEqual(scored["current"], {"p1": 0, "p2": 0, "p3": 0})
        # Live, omitted, or unknown statuses are refused after GL26.
        for bad in ({"status": "live", "winner": "Cats"}, {"winner": "Cats"}, {"status": "unofficial"}):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(certification.CertificationError, "not allowed after GL26"):
                    self.score({"cup": bad})
        # Silent removal of a certified cancelled ruling is also refused.
        cancelled = {"status": "cancelled", "certification": CERTIFICATION}
        self.assertTrue(certification.correction_problems(cancelled, None))

    def test_checked_in_results_pass(self):
        self.assertEqual(certification.repository_problems(REPO), [])


class TestProposedIsNeverScored(unittest.TestCase):
    def test_every_question_type(self):
        entries = {
            "winner_runnerup": ({"winner": "A", "runner_up": "B"}, "A", [5, 3]),
            "exact": ({"answer": "A"}, "A", 3),
            "closest": ({"value": 10}, 10, [5, 3, 1]),
            "ranking": ({"order": ["A", "B"]}, "A, B", [5, 3, 1]),
        }
        for ctype, (fields, pick, points) in entries.items():
            with self.subTest(ctype):
                cat = {"id": "q", "type": ctype, "points": points, "items": ["A", "B"]}
                sc = glcore.score_category(cat, ["p"], {"p": {"q": pick}}, {"status": "proposed", **fields}, None)
                self.assertEqual((sc["status"], sc["points"], sc["detail"]), ("pending", {"p": 0}, {}))
                self.assertFalse([v for v in sc["result"].values() if v])

    def test_no_standings_projection_result_or_metadata(self):
        config = season(cats())
        self.assertEqual(glcore.score_season_data(config, picks(), PROPOSED, None),
                         glcore.score_season_data(config, picks(), {}, None))

    def test_never_in_an_archive_or_export(self):
        self.assertEqual(pal.sanitize_results(PROPOSED), {})
        self.assertEqual(list(pal.sanitize_results(PROPOSED | {"x": {"status": "cancelled"}})), ["x"])

    def test_not_certified_for_the_schedule_or_the_result_job(self):
        self.assertFalse(event_status.certified(PROPOSED["cup"]))


# ---------------------------------------------------------------- corrections

class TestCorrections(unittest.TestCase):
    def setUp(self):
        self.before = certify(FINAL)["cup"]
        self.after = copy.deepcopy(self.before)
        self.after["winner"] = "Bees"

    def append(self, **previous):
        self.after["certification"]["corrections"] = [
            {"previous": previous, "reason": "Typed the wrong team", "at": "2027-06-03T10:00:00Z"}]

    def test_a_silent_overwrite_is_refused(self):
        self.assertIn("without appending a correction", certification.correction_problems(self.before, self.after)[0])

    def test_an_appended_correction_must_keep_the_previous_value(self):
        self.append(winner="Dogs")
        self.assertIn("does not record the previous winner",
                      certification.correction_problems(self.before, self.after)[0])
        self.append(winner="Cats")
        self.assertEqual(certification.correction_problems(self.before, self.after), [])
        self.assertEqual(certification.certification_problems(self.after["certification"],
                                                              certification.load_certifiers()), [])

    def test_history_is_append_only_and_certified_results_stay(self):
        self.append(winner="Cats")
        first = copy.deepcopy(self.after)
        second = copy.deepcopy(first)
        second["winner"] = "Dogs"
        second["certification"]["corrections"] = [
            {"previous": {"winner": "Bees"}, "reason": "r", "at": "2027-06-04T10:00:00Z"}]
        self.assertEqual(certification.correction_problems(first, second),
                         ["earlier corrections were changed or removed"])
        second["certification"]["corrections"] = first["certification"]["corrections"] + [
            {"previous": {"winner": "Bees"}, "reason": "r", "at": "2027-06-04T10:00:00Z"}]
        self.assertEqual(certification.correction_problems(first, second), [])
        for removed in (None, {"status": "proposed", "winner": "Bees"}, {"status": "cancelled"}):
            self.assertTrue(certification.correction_problems(first, removed), removed)

    def test_changing_the_certification_record_also_needs_a_correction(self):
        after = copy.deepcopy(self.before)
        after["certification"]["source"] = "somewhere else"
        self.assertTrue(certification.correction_problems(self.before, after))

    def test_a_note_alone_is_not_a_correction(self):
        self.assertEqual(certification.correction_problems(self.before, self.before | {"note": "n"}), [])
        self.assertEqual(certification.correction_problems({"status": "live", "winner": "A"}, None), [])


# ---------------------------------------------------------------- every publication path

class PathCase(ProjectionCase):
    """GL99 revealed, indexed, with results written to the temporary copy only."""

    def put(self, results, **changes):
        self.set_season(**changes)
        self.write("seasons/GL99/results.json", results)

    def out(self, name):
        return self.root / "scratch" / name

    def weekly(self, **kwargs):
        return weekly_snapshot.run_weekly_snapshot(
            season_arg="GL99", period_date_arg="2027-06-06", root=self.root, out_root=self.out("weekly"),
            health_path=self.out("health.json"), now=NOW, **kwargs)

    def monthly(self, **kwargs):
        return monthly_backup.run_monthly_backup(
            period_arg="2027-06", root=self.root, out_root=self.out("monthly"), final_out_dir=self.out("final"),
            health_path=self.out("health.json"), now=NOW, **kwargs)

    def bundle(self, **kwargs):
        return pal.load_public_data_bundle(root=self.root, now=NOW, **kwargs)


class TestEveryPathIsGated(PathCase):
    def test_an_uncertified_final_stops_every_path(self):
        self.put(FINAL, status="final")
        done = self.build(expect_success=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("UNCERTIFIED_RESULT", done.stderr)
        for name, run in (("weekly", self.weekly), ("monthly", self.monthly), ("bundle", self.bundle),
                          ("final", lambda: final_snapshot.main(
                              ["--season", "GL99", "--root", str(self.root), "--out-dir", str(self.out("final"))]))):
            with self.subTest(name), self.assertRaises(certification.CertificationError):
                run()
        self.assertFalse(list((self.root / "scratch").rglob("*.json")))  # nothing was written
        self.assertRefused("GL99 cup: has no certification block")

    def test_an_unrevealed_season_is_gated_even_though_nothing_is_scored(self):
        self.put(FINAL, status="planning", picks_close="2027-12-01T05:00:00Z")
        (self.root / "seasons/GL99/picks.json").unlink()
        with self.assertRaises(certification.CertificationError):
            self.monthly()

    def test_certified_results_pass_every_path_and_archives_keep_the_certification(self):
        self.put(certify(FINAL), status="final")
        self.build()
        self.assertEqual(self.check()["errors"], [])
        self.assertEqual(self.weekly()["status"], "created")
        self.assertEqual(self.monthly()["status"], "created")
        snapshot = self.out("final") / "GL99.json"
        final_snapshot.verify_final_snapshot(snapshot)  # recovery re-scores, so the blocks were kept
        stored = json.loads(snapshot.read_text(encoding="utf-8"))
        self.assertEqual(stored["official_outcomes"]["cup"]["certification"], CERTIFICATION)
        self.assertEqual(stored["official_champions"], ["p1"])

    def test_a_proposed_result_is_not_official_on_the_site_or_in_archives(self):
        self.put(PROPOSED)
        self.build()
        data = self.read("site/data/GL99.json")
        for cat in data["categories"]:
            self.assertEqual((cat["status"], cat["result_meta"]), ("pending", {}))
            self.assertFalse(any(cat["points_awarded"].values()))
        self.assertNotRegex(json.dumps(data), "proposed|PROPOSED")
        for key in ("standings_current", "standings_projected"):
            self.assertEqual({r["points"] for r in data[key]}, {0})
        self.assertEqual(self.check()["errors"], [])
        self.weekly()
        self.monthly()
        for path in sorted((self.root / "scratch").rglob("*.json")):
            self.assertNotRegex(path.read_text(encoding="utf-8"), '"status": "proposed"|PROPOSED-', path.name)
        self.assertFalse((self.out("final") / "GL99.json").exists())  # nothing is finalized by a proposal

    def test_a_forged_site_file_fails_the_release_check(self):
        self.put({})
        self.build()
        for status in ("final", "proposed"):
            data = self.read("site/data/GL99.json")
            data["categories"][0]["status"] = status
            self.write("site/data/GL99.json", data)
            self.assertRefused(f"shows 'cup' as {status} without a certified result")

    def test_a_champion_needs_every_question_certified_or_cancelled(self):
        history = self.read("history.json")
        self.write("history.json", [{"season": "GL99", "champions": ["p1"], "points": 6}, *history])
        self.put({"cup": certify(FINAL)["cup"]}, status="final")
        self.build()
        self.assertRefused("history.json names a champion for GL99")
        self.put({"cup": certify(FINAL)["cup"], "prop": {"status": "cancelled"}}, status="final")
        with self.assertRaises(certification.CertificationError):
            glcore.score_season_data(self.read("seasons/GL99/season.json"), picks(),
                                     self.read("seasons/GL99/results.json"), None)
        self.put({"cup": certify(FINAL)["cup"], "prop": {"status": "cancelled", "certification": CERTIFICATION}},
                 status="final")
        self.build()
        self.assertFalse(any("history.json" in e for e in self.check()["errors"]))


class TestD1CannotIntroduceResults(PathCase):
    def d1_export(self, results):
        config = season(cats())
        competition = {k: config[k] for k in ("id", "year", "title", "status", "picks_close", "reveals_at",
                                               "reveal_authorization", "players")}
        return {"export_type": "d1_scoring_input", "export_mode": "public-reveal", "public_export_allowed": True,
                "competition": competition, "questions": cats(), "picks": picks(), "results": results}

    def public_export(self, results):
        config = season(cats())
        path = self.out("d1.json")
        pal.write_strict_json(path, {"competitions": [
            {**{k: v for k, v in config.items()}, "revealed_predictions": picks(), "results": results}]})
        return path

    def test_the_bridge_refuses_an_uncertified_result(self):
        with self.assertRaises(certification.CertificationError):
            bridge.run_bridge(self.d1_export(FINAL), as_of=NOW, root=self.root)

    def test_the_bridge_publishes_only_what_results_json_certifies(self):
        self.put({})
        export = self.out("export.json")
        pal.write_strict_json(export, self.d1_export(certify(FINAL)))
        args = ["--d1-export", str(export), "--as-of", NOW.isoformat(), "--root", str(self.root)]
        site = self.root / "site" / "data" / "GL99.json"
        before = site.read_bytes() if site.exists() else None
        for flag in ("--out-site-json", "--out-phase4-export"):
            with self.assertRaisesRegex(certification.CertificationError, "these differ: cup, prop"):
                bridge.main([*args, flag, str(site)])
        self.assertEqual(site.read_bytes() if site.exists() else None, before)
        self.write("seasons/GL99/results.json", certify(FINAL))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(bridge.main([*args, "--out-site-json", str(site)]), 0)

    def test_an_archive_in_a_publication_folder_takes_results_from_results_json(self):
        self.put({})
        export = self.public_export(certify(FINAL))
        self.assertTrue(certification.publishes(self.root, self.root / "archive" / "weekly-snapshots"))
        self.assertTrue(certification.publishes(self.root, REPO / "archive" / "monthly-backups"))
        self.assertFalse(certification.publishes(self.root, self.out("weekly"), None))
        with self.assertRaisesRegex(certification.CertificationError, "come only from"):
            self.bundle(d1_public_export_path=export)
        with self.assertRaisesRegex(certification.CertificationError, "come only from"):
            weekly_snapshot.run_weekly_snapshot(
                season_arg="GL99", period_date_arg="2027-06-06", root=self.root, now=NOW,
                out_root=self.root / "archive" / "weekly-snapshots", health_path=self.out("health.json"),
                d1_public_export_path=export)
        with self.assertRaisesRegex(certification.CertificationError, "come only from"):
            monthly_backup.run_monthly_backup(
                period_arg="2027-06", root=self.root, now=NOW, out_root=self.root / "archive" / "monthly-backups",
                final_out_dir=self.out("final"), health_path=self.out("health.json"), d1_public_export_path=export)
        # A rehearsal writing outside the publication folders still needs the certification block.
        self.assertTrue(self.bundle(d1_public_export_path=export, require_canonical=False))
        with self.assertRaisesRegex(certification.CertificationError, "no certification block"):
            self.bundle(d1_public_export_path=self.public_export(FINAL), require_canonical=False)

    def test_matching_certified_results_are_accepted(self):
        self.put(certify(FINAL))
        self.assertTrue(self.bundle(d1_public_export_path=self.public_export(certify(FINAL))))
        changed = certify(FINAL)
        changed["cup"]["winner"] = "Bees"
        with self.assertRaises(certification.CertificationError):
            self.bundle(d1_public_export_path=self.public_export(changed))


# ---------------------------------------------------------------- certification and projections

class TestCertificationReplacesTheProjection(PathCase):
    def rows(self, cid):
        payload = self.read("site/data/GL99-projections.json")
        return {e["player"]: next(q for q in e["questions"] if q["id"] == cid) for e in payload["players"]}

    def test_actual_points_appear_and_the_expected_contribution_goes(self):
        self.authorize()
        self.snapshot_quotes()
        self.put({"cup": PROPOSED["cup"]})
        self.build()
        for row in self.rows("cup").values():  # proposed: no points and no forecast
            self.assertEqual(row["state"], "awaiting_certification")
            self.assertFalse({"points", "expected"} & set(row))
        self.assertEqual({r["points"] for r in self.read("site/data/GL99.json")["standings_current"]}, {0})
        self.write("seasons/GL99/results.json", {})
        self.build()
        self.assertTrue(all(row["expected"] > 0 for row in self.rows("cup").values()))

        self.write("seasons/GL99/results.json", {"cup": certify(FINAL)["cup"]})
        self.build()
        data = self.read("site/data/GL99.json")
        cup = next(c for c in data["categories"] if c["id"] == "cup")
        self.assertEqual((cup["status"], cup["points_awarded"]), ("final", {"p1": 3, "p2": 0, "p3": 5}))
        self.assertEqual({r["player"]: r["points"] for r in data["standings_current"]}, {"p1": 3, "p2": 0, "p3": 5})
        for player, row in self.rows("cup").items():
            self.assertEqual((row["state"], row["points"]), ("settled", cup["points_awarded"][player]))
            self.assertNotIn("expected", row)
        payload = self.read("site/data/GL99-projections.json")
        self.assertNotIn("cup", payload["covered_questions"])
        self.assertEqual({e["player"]: e["actual"] for e in payload["players"]}, {"p1": 3, "p2": 0, "p3": 5})
        self.assertEqual(self.check()["errors"], [])


# ---------------------------------------------------------------- the pull request check

HEAD = "h" * 40
PATH = "seasons/GL99/results.json"


def text(data) -> str:
    return json.dumps(data)


def review(login, state="APPROVED", sha=HEAD):
    return {"user": {"login": login}, "state": state, "commit_id": sha}


def commit(author, committer=None, verified=False):
    return {
        "author": {"login": author} if author else None,
        "committer": {"login": committer or author} if (committer or author) else None,
        "commit": {"verification": {"verified": verified}},
    }


class TestPullRequestCheck(unittest.TestCase):
    def run_check(self, before, after, author="someone-else", reviews=(), certifiers=CERTIFIERS, path=PATH,
                  commits=None):
        return check.evaluate({path: (before, after)}, author, list(reviews), HEAD, certifiers, commits=commits)

    def certification_added(self, **kwargs):
        return self.run_check(text({}), text({"cup": certify(FINAL)["cup"]}), **kwargs)

    def test_the_certifier_as_author_or_approver_passes(self):
        self.assertEqual(self.certification_added(author="Certifier-Account"), [])
        self.assertEqual(self.certification_added(
            author="Certifier-Account", commits=[commit("certifier-account")]), [])
        self.assertEqual(self.certification_added(
            author="Certifier-Account", commits=[commit("certifier-account", "web-flow", verified=True)]), [])
        self.assertEqual(self.certification_added(reviews=[review("certifier-account")]), [])
        self.assertEqual(self.certification_added(
            reviews=[review("certifier-account"), review("certifier-account", "COMMENTED")]), [])

    def test_collaborator_commit_on_certifier_pr_requires_explicit_approval(self):
        mixed = [commit("certifier-account"), commit("jackheaps98")]
        errors = self.certification_added(author="certifier-account", commits=mixed)
        self.assertTrue(any("must open this pull request" in e for e in errors), errors)
        # Unverified web-flow or mismatched committer is also refused without explicit approval.
        spoofed = [commit("certifier-account", "jackheaps98")]
        self.assertTrue(self.certification_added(author="certifier-account", commits=spoofed))
        unverified_web = [commit("certifier-account", "web-flow", verified=False)]
        self.assertTrue(self.certification_added(author="certifier-account", commits=unverified_web))
        # Explicit approval on HEAD by the certifier satisfies the check.
        self.assertEqual(self.certification_added(
            author="certifier-account", commits=mixed, reviews=[review("certifier-account")]), [])

    def test_uncertified_cancelled_postponed_or_live_fails_pr_check(self):
        for entry in ({"status": "cancelled"}, {"status": "postponed"},
                      {"status": "live", "winner": "Cats"}, {"winner": "Cats"}):
            with self.subTest(entry=entry):
                errors = self.run_check(text({}), text({"cup": entry}), author="someone-else")
                self.assertTrue(errors, entry)
                self.assertTrue(any("must open this pull request" in e for e in errors), errors)
        # Certified cancelled ruling by the certifier passes.
        certified_cancel = {"status": "cancelled", "certification": CERTIFICATION}
        self.assertEqual(self.run_check(text({}), text({"cup": certified_cancel}),
                                        author="certifier-account",
                                        commits=[commit("certifier-account")]), [])

    def test_the_second_code_owner_cannot_certify(self):
        configured = certification.load_certifiers()
        robert, jack = configured["robert"]["github"], "jackheaps98"
        for author, reviews in ((jack, []), ("github-actions[bot]", [review(jack)]), (jack, [review(jack)])):
            with self.subTest(author=author):
                errors = self.certification_added(author=author, reviews=reviews, certifiers=configured)
                self.assertTrue(any(f"account {robert} must open" in e for e in errors), errors)
        self.assertEqual(self.certification_added(author=robert, reviews=[review(jack)], certifiers=configured), [])
        self.assertEqual(self.certification_added(author=jack, reviews=[review(robert)], certifiers=configured), [])

    def test_a_missing_or_wrong_approval_fails(self):
        for reviews in ([], [review("someone-else")], [review("friend")],
                        [review("certifier-account", sha="o" * 40)],  # approved an earlier commit
                        [review("certifier-account"), review("certifier-account", "CHANGES_REQUESTED")],
                        [review("certifier-account", "DISMISSED")], [review("certifier-account", "COMMENTED")]):
            with self.subTest(reviews=reviews):
                errors = self.certification_added(reviews=reviews)
                self.assertTrue(any("must open this pull request" in e and "approve" in e for e in errors), errors)

    def test_an_uncertified_or_unlisted_final_fails_even_for_the_certifier(self):
        errors = self.run_check(text({}), text(FINAL), author="certifier-account")
        self.assertTrue(any("no certification block" in e for e in errors), errors)
        forged = certify(FINAL)
        forged["cup"]["certification"]["certified_by"] = "jack"
        errors = self.run_check(text({}), text({"cup": forged["cup"]}), author="certifier-account")
        self.assertTrue(any("not a certifier" in e for e in errors), errors)

    def test_removing_or_overwriting_a_certified_result_fails(self):
        before = text({"cup": certify(FINAL)["cup"]})
        for after in (text({}), None, text({"cup": certify(FINAL)["cup"] | {"winner": "Bees"}})):
            errors = self.run_check(before, after, author="certifier-account")
            self.assertTrue(errors, after)
        self.assertTrue(any("must open" in e for e in self.run_check(before, text({}))))

    def test_proposals_historical_seasons_and_untouched_results_need_no_one(self):
        self.assertEqual(self.run_check(text({}), text(PROPOSED)), [])
        self.assertEqual(self.run_check(text({}), text(FINAL), path="seasons/GL26/results.json"), [])
        same = text({"cup": certify(FINAL)["cup"]})
        self.assertEqual(self.run_check(same, same), [])
        self.assertTrue(self.run_check(text({}), "{not json"))

    def test_changing_the_certifier_list_needs_a_current_certifier(self):
        args = (text({"a": 1}), text({"a": 2}))
        self.assertTrue(self.run_check(*args, path="certifiers.json"))
        self.assertEqual(self.run_check(*args, path="certifiers.json", author="certifier-account"), [])


class FakeReader:
    def __init__(self, files, changed, author="someone-else", reviews=(), commits=None):
        self.files, self.changed, self.author, self.reviews = files, changed, author, list(reviews)
        self.commits = [commit(author)] if commits is None else list(commits)

    def get(self, path, **params):
        if path.startswith("/compare/"):
            return {"merge_base_commit": {"sha": "fork-point"}}
        return {"head": {"sha": HEAD}, "base": {"sha": "tip"}, "user": {"login": self.author}}

    def pages(self, path):
        if path.endswith("/reviews"):
            return self.reviews
        if path.endswith("/commits"):
            return self.commits
        return self.changed

    def text(self, path, ref):
        return self.files.get((path, ref))


class TestPullRequestReading(unittest.TestCase):
    def test_reads_before_from_the_fork_point_and_certifiers_from_the_base(self):
        files = {
            (PATH, "fork-point"): text({}), (PATH, HEAD): text({"cup": certify(FINAL)["cup"]}),
            ("certifiers.json", "tip"): text({"robert": {"github": "certifier-account"}}),
            ("certifiers.json", HEAD): text({"robert": {"github": "attacker"}}),
        }
        changed = [{"filename": PATH}, {"filename": "certifiers.json"}]
        errors, checked = check.check_pull(FakeReader(files, changed, author="attacker"), 1)
        self.assertEqual(sorted(checked), sorted([PATH, "certifiers.json"]))
        self.assertTrue(any("certifier-account" in e for e in errors), errors)
        errors, _ = check.check_pull(FakeReader(files, [{"filename": PATH}], author="certifier-account"), 1)
        self.assertEqual(errors, [])

    def test_a_changed_file_that_cannot_be_read_fails_closed(self):
        files = {("certifiers.json", "tip"): text(CERTIFIERS)}
        errors, _ = check.check_pull(FakeReader(files, [{"filename": PATH, "status": "added"}]), 1)
        self.assertEqual(errors, [f"{PATH}: could not be read from the pull request, so it cannot be checked"])

    def test_a_pull_request_without_results_passes_without_more_reads(self):
        reader = FakeReader({}, [{"filename": "README.md"}])
        self.assertEqual(check.check_pull(reader, 1), ([], []))

    def test_a_renamed_results_file_is_still_checked(self):
        files = {(PATH, "fork-point"): text({"cup": certify(FINAL)["cup"]}),
                 ("certifiers.json", "tip"): text(CERTIFIERS)}
        changed = [{"filename": "docs/old.json", "previous_filename": PATH}]
        errors, _ = check.check_pull(FakeReader(files, changed), 1)
        self.assertTrue(any("cannot be removed" in e for e in errors), errors)

    def test_the_real_reader_may_make_every_request_the_check_needs(self):
        head, tip = "a" * 40, "b" * 40
        encoded = lambda data: {"content": base64.b64encode(text(data).encode()).decode()}
        asked = []

        def opener(request, timeout):
            url = urllib.parse.urlparse(request.full_url)
            path = url.path.removeprefix("/repos/o/r")
            asked.append((request.get_method(), path))
            if path == "/pulls/7":
                answer = {"head": {"sha": head}, "base": {"sha": tip}, "user": {"login": "someone"}}
            elif path == "/pulls/7/files":
                answer = [{"filename": "seasons/GL27/results.json", "status": "modified"}]
            elif path == "/pulls/7/reviews":
                answer = [review("certifier-account", sha=head)]
            elif path == "/pulls/7/commits":
                answer = [commit("someone")]
            elif path.startswith("/compare/"):
                answer = {"merge_base_commit": {"sha": "c" * 40}}
            elif path.endswith("certifiers.json"):
                answer = encoded(CERTIFIERS)
            else:
                answer = encoded({"cup": certify(FINAL)["cup"]} if head in url.query else {})
            return io.BytesIO(json.dumps(answer).encode())

        errors, checked = check.check_pull(check.Reader("o/r", "t", opener=opener), 7)
        self.assertEqual((errors, checked), ([], ["seasons/GL27/results.json"]))
        self.assertEqual({method for method, _ in asked}, {"GET"})
        self.assertEqual(len(asked), 8)

    def test_the_reader_only_gets(self):
        seen = []

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def read(self, *_):
                return b"[]"

        def opener(request, timeout):
            seen.append(request.get_method())
            return Response()

        reader = check.Reader("o/r", "t", opener=opener)
        reader.pages("/pulls/1/files")
        for method, path in (("PUT", "/pulls/1/merge"), ("POST", "/pulls/1/reviews"), ("PATCH", "/pulls/1")):
            with self.assertRaises(github_api.Refused):
                reader.request(method, path, {})
        self.assertEqual(seen, ["GET"])


if __name__ == "__main__":
    unittest.main()
