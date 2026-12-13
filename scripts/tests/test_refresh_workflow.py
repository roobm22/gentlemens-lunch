"""The hourly gate and publication guards of the refresh workflow.

  python3 -m unittest discover -s scripts/tests -p "test_refresh_workflow.py" -v

Text checks on .github/workflows/refresh-and-deploy.yml (no YAML library is a dependency),
plus the write-back decision script run in a shell. No network.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

WORKFLOW = (Path(__file__).resolve().parents[2] / ".github" / "workflows"
            / "refresh-and-deploy.yml").read_text(encoding="utf-8")
DAILY_CRON = "30 21 * * *"
ENABLED = "vars.PHASE6_HOURLY_PRICES == 'true'"
IS_HOURLY_DISPATCH = "github.event_name == 'workflow_dispatch' && inputs.mode == 'hourly'"


def section(start: str, end: str | None = None) -> str:
    body = WORKFLOW.split(start, 1)[1]
    return body.split(end, 1)[0] if end else body


def step(name: str) -> str:
    return re.split(r"\n      - ", section(f"- name: {name}\n"))[0]


BUILD = section("\n  build:\n", "\n  commit:\n")
COMMIT = section("\n  commit:\n", "\n  deploy:\n")
DEPLOY = section("\n  deploy:\n")


class TestHourlyGate(unittest.TestCase):
    def test_daily_schedule_preserved_without_duplicate_github_hourly_cron(self):
        self.assertEqual(re.findall(r'- cron: "([^"]+)"', WORKFLOW), [DAILY_CRON])

    def test_workflow_dispatch_mode_defaults_to_daily_with_hourly_option(self):
        triggers = section("\non:\n", "\npermissions:")
        self.assertIn("workflow_dispatch:", triggers)
        self.assertIn("mode:", triggers)
        self.assertIn("default: daily", triggers)
        self.assertIn("- daily", triggers)
        self.assertIn("- hourly", triggers)
        self.assertIn('"hourly-scheduler/**"', triggers)

    def test_hourly_dispatches_do_nothing_until_the_variable_is_set(self):
        self.assertTrue(
            BUILD.startswith(
                f"    if: github.event_name != 'workflow_dispatch' || inputs.mode != 'hourly' || {ENABLED}\n"
            )
        )
        self.assertIn("needs: build", COMMIT)
        self.assertNotIn("always()", COMMIT)  # so it is skipped with the build
        self.assertIn("needs.build.result == 'success'", DEPLOY)

    def test_a_disabled_hourly_dispatch_cannot_displace_a_real_run(self):
        group = section("\nconcurrency:\n", "\njobs:")
        self.assertIn(
            f"{IS_HOURLY_DISPATCH} && vars.PHASE6_HOURLY_PRICES != 'true' && 'pages-hourly-off' || 'pages'",
            group,
        )
        self.assertIn("cancel-in-progress: false", group)

    def test_without_the_variable_the_refresh_is_the_daily_one(self):
        refresh = step("Refresh live prices (scheduled and manual runs only)")
        hourly, daily = refresh.split('if [ "$HOURLY" = "true" ]; then', 1)[1].split("else", 1)
        self.assertIn("--deployed", hourly)
        self.assertIn("python scripts/fetch_prices.py --schedule daily\n", daily)
        self.assertNotIn("--deployed", daily)
        self.assertIn(f"HOURLY: ${{{{ {ENABLED} }}}}", BUILD)
        restore = step("Keep newer deployed prices (push runs in hourly mode; no fetch)")
        self.assertIn("if: github.event_name == 'push' && env.HOURLY == 'true'", restore)
        self.assertIn("--restore-only", restore)

    def decide(self, daily: str, new_flags: str, events: str = "", stale_commit: str = "",
               hourly_dispatch: str = "false") -> str:
        script = textwrap.dedent(step("Decide whether this run writes back to main").split("run: |\n", 1)[1])
        with tempfile.TemporaryDirectory() as td:
            output = Path(td) / "out"
            subprocess.run(["bash", "-euo", "pipefail", "-c", script], check=True,
                           env={**os.environ, "DAILY": daily, "HOURLY_DISPATCH": hourly_dispatch,
                                "NEW_FLAGS": new_flags, "EVENTS_CHANGED": events,
                                "STALE_COMMIT": stale_commit, "GITHUB_OUTPUT": str(output)})
            return output.read_text(encoding="utf-8").strip()

    def test_hourly_dispatch_never_commits_and_daily_still_commits(self):
        # Daily schedule or default/daily manual dispatch commits.
        self.assertEqual(self.decide("true", ""), "writeback=true")
        self.assertEqual(self.decide("false", "true"), "writeback=true")
        self.assertEqual(self.decide("false", "false", "true"), "writeback=true")
        self.assertEqual(self.decide("false", "false", "false", "true"), "writeback=true")
        self.assertEqual(self.decide("false", "false", "false", "false"), "writeback=false")
        self.assertEqual(self.decide("false", ""), "writeback=false")
        # Hourly dispatch NEVER commits even if flags, stale commit, or events changed.
        self.assertEqual(self.decide("false", "true", "true", "true", hourly_dispatch="true"), "writeback=false")
        self.assertEqual(self.decide("true", "true", "true", "true", hourly_dispatch="true"), "writeback=false")

        self.assertIn(
            f"DAILY: ${{{{ (github.event_name == 'workflow_dispatch' && inputs.mode != 'hourly') "
            f"|| github.event.schedule == '{DAILY_CRON}' }}}}",
            BUILD,
        )
        self.assertIn(f"HOURLY_DISPATCH: ${{{{ {IS_HOURLY_DISPATCH} }}}}", BUILD)
        self.assertIn("STALE_COMMIT: ${{ steps.report.outputs.stale_commit }}", BUILD)
        self.assertIn("EVENTS_CHANGED: ${{ steps.sports.outputs.changed }}", BUILD)
        self.assertIn(f"!({IS_HOURLY_DISPATCH})", BUILD)
        self.assertIn(f"!({IS_HOURLY_DISPATCH})", COMMIT)
        self.assertIn("needs.build.outputs.writeback == 'true'", COMMIT)


class TestSportsResultsGate(unittest.TestCase):
    NAME = "Check sports and event results (candidates only)"

    def test_off_until_the_variable_is_set(self):
        body = step(self.NAME)
        self.assertIn("vars.PHASE6_SPORTS_RESULTS == 'true' &&\n", body)
        self.assertIn("(github.event_name == 'schedule' || github.event_name == 'workflow_dispatch')", body)
        self.assertIn("continue-on-error: true", body)
        self.assertEqual(WORKFLOW.count("scripts/sports_results.py"), 1)
        self.assertIn("scripts/sports_results.py", body)
        self.assertNotIn("PHASE6_SPORTS_RESULTS", section("\nconcurrency:\n", "\njobs:"))  # no new runs

    def test_keys_are_given_to_that_step_only(self):
        body = step(self.NAME)
        for secret in ("CFBD_API_KEY", "BALLDONTLIE_API_KEY", "FOOTBALL_DATA_API_KEY"):
            self.assertEqual(WORKFLOW.count(f"secrets.{secret}"), 1, secret)
            self.assertIn(f"{secret}: ${{{{ secrets.{secret} }}}}", body)

    def test_write_back_never_includes_results_or_picks(self):
        pattern = re.search(r'allowed = re\.compile\(r"([^"]+)"', WORKFLOW).group(1) % "GL27"
        for path in ("seasons/GL27/event_status.json", "seasons/GL27/prices.json", "site/data/GL27.json"):
            self.assertRegex(path, pattern)
        for path in ("seasons/GL27/results.json", "seasons/GL27/picks.json", "seasons/GL27/season.json"):
            self.assertNotRegex(path, pattern)

    def test_an_event_change_is_saved_by_non_hourly_runs_only(self):
        self.assertIn("EVENTS_CHANGED: ${{ steps.sports.outputs.changed }}", BUILD)
        decide = TestHourlyGate("test_hourly_dispatch_never_commits_and_daily_still_commits").decide
        self.assertEqual(decide("false", "false", "true"), "writeback=true")
        self.assertEqual(decide("false", "false", "false"), "writeback=false")
        self.assertEqual(decide("false", "false", "true", hourly_dispatch="true"), "writeback=false")

    def test_results_are_checked_before_the_build(self):
        self.assertLess(BUILD.index("scripts/sports_results.py"), BUILD.index("scripts/build.py"))


class TestWorkflowSyntax(unittest.TestCase):
    def test_no_colon_space_inside_an_unquoted_expression(self):
        # YAML reads ": " in a plain scalar as a new mapping, which breaks the whole workflow.
        for path in sorted((Path(__file__).resolve().parents[2] / ".github" / "workflows").glob("*.yml")):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                value = re.match(r"\s*(?:- )?[\w-]+: (\$\{\{.*)$", line)
                if value:
                    self.assertNotRegex(value.group(1), r": | #", f"{path.name}:{number}")


class TestPublicationGuards(unittest.TestCase):
    def test_no_pull_request_trigger_and_pushes_only_from_main(self):
        triggers = section("\non:\n", "\npermissions:")
        self.assertNotIn("pull_request", triggers)
        self.assertIn("branches: [main]", triggers)

    def test_commit_and_deploy_require_the_default_branch(self):
        for job in (COMMIT, DEPLOY):
            self.assertIn("github.ref == 'refs/heads/main'", job)
        self.assertIn("github.event_name != 'push'", COMMIT)

    def test_write_permissions_stay_in_their_own_jobs(self):
        self.assertEqual(WORKFLOW.count("contents: write"), 1)
        self.assertIn("contents: write", COMMIT)
        self.assertEqual(WORKFLOW.count("pages: write"), 1)
        self.assertIn("pages: write", DEPLOY)
        self.assertIn("contents: read", BUILD)

    def test_checks_run_before_anything_is_recorded_for_publication(self):
        order = [BUILD.index(text) for text in
                 ("scripts/fetch_prices.py", "scripts/build.py", "scripts/release-checks.sh",
                  "refresh-manifest.txt", "upload-pages-artifact")]
        self.assertEqual(order, sorted(order))


if __name__ == "__main__":
    unittest.main()
