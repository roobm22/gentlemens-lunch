"""The operations report: actions apart from information, and one issue that changes only when
the actions do.

  python3 -m unittest discover -s scripts/tests -p "test_ops_status.py" -v

Synthetic season GL99 and fake GitHub responses. No network.
"""
from __future__ import annotations

import copy
import datetime as dt
import io
import json
import sys
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _fixtures import certify  # noqa: E402
from test_propose_results import candidate, config, stored  # noqa: E402
from test_sports_results import registry  # noqa: E402

import github_api  # noqa: E402
import ops_status as ops  # noqa: E402
import propose_results  # noqa: E402
import sources  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
NOW = dt.datetime(2027, 1, 26, 12, 0, tzinfo=dt.timezone.utc)  # under 24 h after the finish
LATE = NOW + dt.timedelta(days=2)


def keys(items, needed=True) -> set[str]:
    return {i.key for i in items if i.action is needed}


def results(entry=None, result=None, now=NOW, reg=None):
    status = {"events": {"gl99_bowl": entry} if entry else {}}
    return ops.result_items(reg or registry(), config(), {"bowl": result} if result else {}, status, now)


class TestResults(unittest.TestCase):
    def test_due_is_information_and_overdue_is_an_action(self):
        self.assertIn("due:GL99:bowl", keys(results(), False))
        self.assertEqual(keys(results()), set())
        self.assertEqual(keys(results(now=LATE)), {"overdue:GL99:bowl"})
        early = results(now=dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc))
        self.assertEqual(keys(early), set())
        self.assertIn("1 event question(s) not due yet", " ".join(i.text for i in early))

    def test_certification_pending_and_done(self):
        self.assertEqual(keys(results(stored())), {"certify:GL99:bowl"})
        proposed = propose_results.proposed_entry(propose_results.classify(
            registry(), config(), {}, {"events": {"gl99_bowl": stored()}})[0][0])
        self.assertEqual(keys(results(stored(), proposed, now=LATE)), {"certify:GL99:bowl"})
        final = certify({"bowl": {"status": "final", "winner": "Example State"}})["bowl"]
        self.assertEqual(keys(results(stored(), final, now=LATE)), set())
        self.assertEqual(keys(results(None, {"status": "cancelled"}, now=LATE)), set())

    def test_conflicts_and_manual_review(self):
        self.assertIn("conflict:GL99:bowl", keys(results(stored("disputed"))))
        manual = stored(candidate=candidate(requires_manual_review=True, ambiguities=["Free text"]))
        self.assertIn("review:GL99:bowl", keys(results(manual)))
        old = {"status": "proposed", "winner": "Other", "proposal": {"candidate_sha256": "0" * 64}}
        self.assertIn("conflict:GL99:bowl", keys(results(stored(), old)))

    def test_rate_limits_and_outages(self):
        entry = {"state": "scheduled", "last_success_at": NOW.isoformat(), "last_error": "scores: HTTP 429"}
        self.assertIn("rate-limit:GL99:bowl", keys(results(entry)))
        entry["last_error"] = "scores: HTTP 503"
        self.assertEqual(keys(results(entry)), set())
        self.assertIn("source-error:GL99:bowl", keys(results(entry), False))
        entry["last_success_at"] = "2027-01-01T00:00:00+00:00"
        self.assertIn("source-down:GL99:bowl", keys(results(entry)))


class TestMarkets(unittest.TestCase):
    def setUp(self):
        self.registry = sources.load_registry(REPO / "data_sources.json")
        self.season = json.loads((REPO / "seasons" / "GL27" / "season.json").read_text(encoding="utf-8"))
        # Invented values for the season's instruments: the checked-in prices change daily.
        observed = "2027-01-13T17:00:00+00:00"
        self.prices = {"latest": {}, "market_caps": {}, "retrieved_at": {"latest": {}, "market_caps": {}},
                       "refresh": {"attempted_at": observed, "status": "complete", "updated": 1, "expected": 1}}
        mapping, _ = sources.season_mapping(self.registry, self.season)
        for refs in mapping.values():
            for iid in refs:
                instrument = self.registry["instruments"].get(iid)
                if instrument and instrument["asset_class"] != "policy_rate":
                    series = sources.series_of(instrument)
                    self.prices[series][instrument["symbol"]] = 100.0
                    self.prices["retrieved_at"][series][instrument["symbol"]] = observed
        self.now = dt.datetime.fromisoformat(observed) + dt.timedelta(minutes=30)

    def items(self, prices=None, now=None):
        return ops.market_items(self.registry, self.season, self.prices if prices is None else prices,
                                now or self.now)

    def changed(self, **refresh):
        out = copy.deepcopy(self.prices)
        out["refresh"] = {**out["refresh"], **refresh}
        return out

    def test_a_good_refresh_is_information(self):
        self.assertEqual(keys(self.items()), set())

    def test_failed_and_partial_refreshes(self):
        self.assertIn("refresh-failed:GL27", keys(self.items(self.changed(status="failed"))))
        partial = self.items(self.changed(status="partial"))
        self.assertIn("refresh-partial:GL27", keys(partial, False))
        self.assertNotIn("refresh-failed:GL27", keys(partial))

    def test_old_values_and_a_silent_schedule(self):
        later = self.now + dt.timedelta(days=5)
        items = self.items(now=later)
        self.assertIn("refresh-silent:GL27", keys(items))
        self.assertTrue(any(k.startswith("value-old:GL27:") for k in keys(items)))
        self.assertIn("stale:GL27", keys(items, False))
        self.assertEqual(keys(items), keys(self.items(now=later + dt.timedelta(days=1))))  # no churn

    def test_flags_and_missing_file(self):
        flagged = self.prices | {"flags": [{"type": "stock_split", "series": "latest", "symbol": "AAPL",
                                            "detail": "x"}]}
        self.assertIn("flag:GL27:stock_split:latest:AAPL:", keys(self.items(flagged)))
        self.assertEqual(keys(self.items({})), {"prices-missing:GL27"})

    def test_a_fed_reference_difference_is_information(self):
        # The site already uses the Fed's value, so this must not hold the alert issue open.
        flagged = self.prices | {"flags": [{"type": "reference_disagreement", "series": "rate_checks",
                                            "symbol": "fed_funds_upper", "detail": "x"}]}
        items = self.items(flagged)
        self.assertEqual(keys(items), set())
        self.assertIn("flag:GL27:reference_disagreement:rate_checks:fed_funds_upper:", keys(items, False))

    def test_projections_are_checked_on_the_live_site(self):
        def found(live):
            return ops.probability_items(self.registry, REPO, self.season, live)
        self.assertEqual(keys(found(lambda sid: False)), {"projections-missing:GL27"})
        for live in (None, lambda sid: None, lambda sid: True):
            self.assertEqual(keys(found(live)), set())
            self.assertIn("projections:GL27", keys(found(live), False))

    def test_reading_the_live_site(self):
        def failing(error):
            def read(url):
                raise error
            return read
        http = lambda code: urllib.error.HTTPError("https://example.test", code, "x", None, None)  # noqa: E731
        self.assertIs(ops.live_projections("GL27", lambda url: "{}"), True)
        self.assertIs(ops.live_projections("GL27", failing(http(404))), False)
        for error in (http(503), TimeoutError(), urllib.error.URLError("down")):
            self.assertIsNone(ops.live_projections("GL27", failing(error)))
        self.assertIsNone(ops.live_projections("GL27", lambda url: "<html>"))

    def test_probabilities_report_active_authorized_uses_without_naming_provider(self):
        items = ops.probability_items(self.registry, REPO, self.season)
        text = " ".join(i.text for i in items)
        self.assertIn("active", text)
        self.assertIn("name_attribution, publish_derived, retrieval", text)
        self.assertNotRegex(text, "(?i)kalshi")
        inconsistent = copy.deepcopy(self.registry)
        inconsistent["providers"]["kalshi"]["status"] = "disabled_pending_authorization"
        self.assertIn("provider-inconsistent", keys(ops.probability_items(inconsistent, REPO, self.season)))


def run_record(conclusion, created="2027-01-26T00:00:00Z", n=1):
    return {"conclusion": conclusion, "created_at": created, "html_url": f"https://example.test/run/{n}"}


class FakeActions:
    def __init__(self, **runs):
        self.runs = runs

    def workflow(self, name):
        return self.runs.get(name.split(".")[0].replace("-", "_"), ("active", [run_record("success")]))


class TestWorkflowsAndSize(unittest.TestCase):
    def test_latest_failures_and_disabled_schedules_need_action(self):
        actions = FakeActions(
            refresh_and_deploy=("active", [run_record("skipped"), run_record("failure"), run_record("success")]),
            monthly_public_backup=("disabled_inactivity", [run_record("success")]),
            weekly_standings_snapshot=("active", [run_record("success"), run_record("failure")]),
            propose_results=None)
        items = ops.workflow_items(actions, NOW)
        self.assertEqual(keys(items), {"failed:refresh-and-deploy.yml", "disabled:monthly-public-backup.yml"})
        text = " ".join(i.text for i in items)
        self.assertIn("1 failure(s) in the past 7 days", text)
        self.assertIn("not on main yet", text)
        self.assertEqual(keys(ops.workflow_items(None, NOW)), set())

    def test_the_real_client_reads_each_watched_workflow(self):
        asked = []

        def opener(request, timeout):
            url = urllib.parse.urlparse(request.full_url)
            asked.append((request.get_method(), url.path, dict(urllib.parse.parse_qsl(url.query))))
            if url.path.endswith("propose-results.yml"):
                raise urllib.error.HTTPError(request.full_url, 404, "absent", {}, None)
            answer = ({"workflow_runs": [run_record("success")]} if url.path.endswith("/runs")
                      else {"state": "active"})
            return io.BytesIO(json.dumps(answer).encode())

        items = ops.workflow_items(ops.Actions("o/r", "t", opener=opener), NOW)
        self.assertEqual(keys(items), set())
        self.assertEqual({method for method, _, _ in asked}, {"GET"})
        self.assertTrue(all(q["branch"] == "main" for _, path, q in asked if path.endswith("/runs")))

    def test_every_scheduled_build_backup_and_snapshot_workflow_is_watched(self):
        for path in (REPO / ".github" / "workflows").glob("*.yml"):
            if path.name not in ("ops-status.yml", "certification-check.yml"):
                self.assertIn(path.name, ops.WORKFLOWS)

    def test_growth(self):
        self.assertEqual(keys(ops.growth_items({"archive/a.json": 10})), set())
        big = ops.growth_items({"archive/a.json": ops.FILE_LIMIT + 1,
                                "archive/historical-sources/x.pdf": ops.FILE_LIMIT + 1})
        self.assertEqual(keys(big), {"size:archive/a.json"})
        self.assertIn("size-total", keys(ops.growth_items({f"archive/{i}": 4_000_000 for i in range(30)})))
        self.assertTrue(ops.tracked_sizes(REPO))


class TestReport(unittest.TestCase):
    def test_actions_come_first_and_apart_from_information(self):
        report = ops.render([ops.info("Market data", "i", "routine"), ops.action("Results", "a", "do this")], NOW)
        self.assertLess(report.index("## Action needed"), report.index("do this"))
        self.assertLess(report.index("do this"), report.index("## For information"))
        self.assertLess(report.index("## For information"), report.index("routine"))
        self.assertIn("Nothing needs an operator.", ops.render([], NOW))

    def test_the_repository_report_builds(self):
        # Contents change with the season, so only what is always there is asserted.
        items = ops.collect(REPO, NOW, None, {"PHASE6_MONITORING": "false"}, {"archive/a.json": 1})
        report = ops.render(items, NOW)
        for text in ("### Workflows", "### Repository size", "`PHASE6_MONITORING` is off"):
            self.assertIn(text, report)
        self.assertNotRegex(report, "(?i)kalshi")

    def test_no_pick_is_read(self):
        import builtins
        real, seen = builtins.open, []

        def spy(file, *args, **kwargs):
            seen.append(str(file))
            return real(file, *args, **kwargs)

        with mock.patch("builtins.open", spy), mock.patch("io.open", spy):
            ops.collect(REPO, NOW, None, {}, {})
        self.assertTrue(seen)
        self.assertFalse([f for f in seen if f.endswith("picks.json") and "seasons/GL27" in f])

    def test_an_uncertified_result_is_an_action(self):
        with mock.patch.object(ops.certification, "repository_problems", return_value=["GL27 nba: no block"]):
            items = ops.collect(REPO, NOW, None, {}, {})
        self.assertTrue(any(k.startswith("uncertified:") for k in keys(items)))

    def test_private_data_never_reaches_the_report(self):
        with self.assertRaises(ValueError):
            ops.render([ops.info("t", "k", "someone@example.com")], NOW)


class FakeIssues:
    """GitHub's issue endpoints, answered for the real client."""

    def __init__(self):
        self.issues: list[dict] = []
        self.requests: list[tuple[str, str]] = []
        self.comments: list[tuple[int, str]] = []
        self.pin_fails = False

    def __call__(self, request, timeout):
        url = urllib.parse.urlparse(request.full_url)
        method, body = request.get_method(), json.loads(request.data) if request.data else None
        self.requests.append((method, url.path))
        if url.path == "/graphql":
            if self.pin_fails:
                raise urllib.error.HTTPError(request.full_url, 403, "no", {}, None)
            answer = {"data": {}}
        elif method == "GET":
            self.query = dict(urllib.parse.parse_qsl(url.query))
            answer = self.issues
        elif method == "POST" and url.path.endswith("/comments"):
            self.comments.append((int(url.path.split("/")[-2]), body["body"]))
            answer = {"id": len(self.comments)}
        elif method == "POST":
            answer = {"number": len(self.issues) + 1, "node_id": "N1", "state": "open", **body}
            self.issues.append(answer)
        else:
            answer = self.issues[int(url.path.rsplit("/", 1)[1]) - 1]
            answer.update(body)
        return io.BytesIO(json.dumps(answer).encode())


class TestRollingIssue(unittest.TestCase):
    def setUp(self):
        self.github = FakeIssues()
        self.issues = ops.Issues("owner/name", "t", opener=self.github)

    def publish(self, *items):
        return ops.publish(self.issues, list(items), ops.issue_body("report", list(items)))

    def writes(self):
        return [r for r in self.github.requests if r[0] != "GET"]

    def test_one_issue_rewritten_only_when_the_action_set_changes(self):
        one = ops.action("t", "overdue:x", "x is overdue")
        self.assertIn("no issue", self.publish(ops.info("t", "i", "fine")))
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.publish(one), "opened and pinned issue #1")
        self.assertEqual(self.github.issues[0]["title"], "Operations status")
        self.assertEqual(self.github.query["creator"], "github-actions[bot]")
        count = len(self.writes())
        # Different wording and information, same actions: no write.
        self.assertEqual(self.publish(ops.action("t", "overdue:x", "x is still overdue"),
                                      ops.info("t", "j", "news")), "issue #1 unchanged")
        self.assertEqual(len(self.writes()), count)
        self.assertEqual(self.publish(one, ops.action("t", "failed:y", "y failed")),
                         "updated issue #1; commented on 1 new action(s)")
        # Once all actions clear, the issue closes so the next incident reopens and notifies watchers.
        self.assertEqual(self.publish(), "closed issue #1")
        self.assertEqual(self.github.issues[0]["state"], "closed")
        self.assertEqual(self.publish(), "issue #1 unchanged")
        self.assertEqual(self.publish(ops.action("t", "overdue:z", "z is overdue")), "updated issue #1")
        self.assertEqual(self.github.issues[0]["state"], "open")
        self.assertIn("report", self.github.issues[0]["body"])
        self.assertEqual(len(self.github.issues), 1)

    def test_each_new_action_on_an_open_issue_gets_one_comment(self):
        one, two = ops.action("t", "a", "a broke"), ops.action("t", "failed:b c", "b broke")
        self.publish(one)
        self.publish(one)
        self.assertEqual(self.github.comments, [])  # opening it already notified
        self.publish(one, two)
        self.publish(two, one)
        self.assertEqual(len(self.github.comments), 1)
        number, text = self.github.comments[0]
        self.assertEqual(number, 1)
        self.assertIn("- b broke", text)
        self.assertNotIn("a broke", text)
        self.assertNotIn("@", text)
        self.publish(one)                            # one cleared: nothing to say
        self.assertEqual(len(self.github.comments), 1)
        self.publish(one, two)                       # back again: new again
        self.assertEqual(len(self.github.comments), 2)
        self.publish()
        self.publish(two)                            # reopening notifies by itself
        self.assertEqual((self.github.issues[0]["state"], len(self.github.comments)), ("open", 2))

    def test_an_issue_without_the_known_marker_records_it_silently(self):
        one, two = ops.action("t", "a", "a"), ops.action("t", "b", "b")
        self.publish(one)
        self.github.issues[0]["body"] = ops.KNOWN.sub("", self.github.issues[0]["body"])
        self.publish(one, two)
        self.assertEqual(self.github.comments, [])
        self.assertRegex(self.github.issues[0]["body"], ops.KNOWN)

    def test_a_closed_issue_reopens_only_for_a_new_action(self):
        self.publish(ops.action("t", "a", "a"))
        self.github.issues[0]["state"] = "closed"
        self.assertIn("unchanged", self.publish(ops.action("t", "a", "a")))
        self.assertEqual(self.github.issues[0]["state"], "closed")
        self.publish(ops.action("t", "b", "b"))
        self.assertEqual(self.github.issues[0]["state"], "open")

    def test_other_issues_are_left_alone_and_a_failed_pin_is_not_fatal(self):
        self.github.issues.append({"number": 1, "title": "Operations status", "body": "typed by a person",
                                   "state": "open"})
        self.github.pin_fails = True
        self.assertEqual(self.publish(ops.action("t", "a", "a")), "opened issue #2 (pin it by hand)")
        self.assertEqual(self.github.issues[0]["body"], "typed by a person")

    def test_the_job_can_only_read_and_write_issues(self):
        for method, path in (("PUT", "/pulls/1/merge"), ("POST", "/pulls"), ("PUT", "/contents/x"),
                             ("DELETE", "/issues/1"), ("PATCH", "/issues/comments/1"),
                             ("POST", "/issues/1/comments/2"), ("POST", "/git/refs")):
            with self.assertRaises(github_api.Refused):
                self.issues.api.request(method, path, {})
        actions = ops.Actions("o/n", "t", opener=self.github)
        with self.assertRaises(github_api.Refused):
            actions.api.request("POST", "/actions/workflows/worker-ci.yml/runs", {})
        self.assertEqual(self.github.requests, [])
        self.assertNotIn("merge", github_api.PIN.lower())

    def mention(self, *items):
        return ops.publish(self.issues, list(items), ops.issue_body("report", list(items)), ["roobm22"])

    def test_a_result_mentions_the_certifier_once_when_it_first_needs_them(self):
        certify_item = ops.action("Results", "certify:GL99:bowl", "GL99 `bowl`: pending Robert's certification.")
        other = ops.action("Workflows", "failed:x", "x failed")
        self.assertEqual(self.mention(other), "opened and pinned issue #1")
        self.assertEqual(self.github.comments, [])
        self.assertIn("mentioned roobm22 for 1 result(s)", self.mention(other, certify_item))
        number, text = self.github.comments[0]
        self.assertEqual(number, 1)
        self.assertTrue(text.startswith("@roobm22: a result needs you."))
        self.assertIn("- GL99 `bowl`: pending Robert's certification.", text)
        self.assertIn("#how-robert-certifies", text)
        # Same result, other actions come and go: no second mention, only a plain comment for the new one.
        self.mention(certify_item)
        self.mention(certify_item, ops.action("t", "y", "y"))
        self.assertEqual(len(self.github.comments), 2)
        self.assertNotIn("@", self.github.comments.pop()[1])
        # A second result mentions only the new one.
        review = ops.action("Results", "review:GL99:other", "GL99 `other`: manual review, no proposal.")
        self.mention(certify_item, review)
        self.assertEqual(len(self.github.comments), 2)
        self.assertNotIn("`bowl`", self.github.comments[1][1])
        # Cleared, then back: mentioned again, on the reopened issue.
        self.assertEqual(self.mention(), "closed issue #1")
        self.mention(certify_item)
        self.assertEqual(len(self.github.comments), 3)
        self.assertEqual(self.github.issues[0]["state"], "open")

    def test_operator_actions_and_information_do_not_mention_the_certifier(self):
        self.mention(ops.action("Results", "rate-limit:GL99:bowl", "quota"),
                     ops.action("Results", "source-down:GL99:bowl", "down"),
                     ops.info("Results", "due:GL99:bowl", "due soon"))
        self.assertEqual(self.github.comments, [])

    def test_without_certifiers_nobody_is_mentioned(self):
        item = ops.action("Results", "overdue:GL99:bowl", "overdue")
        ops.publish(self.issues, [item], ops.issue_body("report", [item]), [])
        self.assertEqual(self.github.comments, [])

    def test_an_issue_from_before_notifications_mentions_once_then_records_it(self):
        item = ops.action("Results", "conflict:GL99:bowl", "reports disagree")
        old = ops.issue_body("report", [item]).split("<!-- gl-ops-status notified=")[0]
        self.github.issues.append({"number": 1, "title": "Operations status", "body": old, "state": "open"})
        self.assertIn("issue #1 unchanged; mentioned roobm22", self.mention(item))
        self.assertIn("notified=conflict:GL99:bowl", self.github.issues[0]["body"])
        self.mention(item)
        self.assertEqual(len(self.github.comments), 1)

    def test_publishing_needs_main(self):
        with mock.patch.dict(ops.os.environ, {"GITHUB_REF": "refs/pull/1/merge", "GITHUB_TOKEN": "t",
                                              "GITHUB_REPOSITORY": "o/r"}), \
                mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(ops.main(["--publish"]), 1)


if __name__ == "__main__":
    unittest.main()
