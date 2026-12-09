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
HOURLY_CRON = "17 * * * *"
DAILY_CRON = "30 21 * * *"
ENABLED = "vars.PHASE6_HOURLY_PRICES == 'true'"


def section(start: str, end: str | None = None) -> str:
    body = WORKFLOW.split(start, 1)[1]
    return body.split(end, 1)[0] if end else body


def step(name: str) -> str:
    return re.split(r"\n      - ", section(f"- name: {name}\n"))[0]


BUILD = section("\n  build:\n", "\n  commit:\n")
COMMIT = section("\n  commit:\n", "\n  deploy:\n")
DEPLOY = section("\n  deploy:\n")


class TestHourlyGate(unittest.TestCase):
    def test_schedules(self):
        self.assertEqual(re.findall(r'- cron: "([^"]+)"', WORKFLOW), [DAILY_CRON, HOURLY_CRON])

    def test_hourly_runs_do_nothing_until_the_variable_is_set(self):
        self.assertTrue(BUILD.startswith(f"    if: github.event.schedule != '{HOURLY_CRON}' || {ENABLED}\n"))
        self.assertIn("needs: build", COMMIT)
        self.assertNotIn("always()", COMMIT)  # so it is skipped with the build
        self.assertIn("needs.build.result == 'success'", DEPLOY)

    def test_a_disabled_hourly_run_cannot_displace_a_real_run(self):
        group = section("\nconcurrency:\n", "\njobs:")
        self.assertIn(f"github.event.schedule == '{HOURLY_CRON}' && vars.PHASE6_HOURLY_PRICES != 'true' "
                      "&& 'pages-hourly-off' || 'pages'", group)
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

    def decide(self, daily: str, new_flags: str, stale_commit: str = "") -> str:
        script = textwrap.dedent(step("Decide whether this run writes back to main").split("run: |\n", 1)[1])
        with tempfile.TemporaryDirectory() as td:
            output = Path(td) / "out"
            subprocess.run(["bash", "-euo", "pipefail", "-c", script], check=True,
                           env={**os.environ, "DAILY": daily, "NEW_FLAGS": new_flags,
                                "STALE_COMMIT": stale_commit, "GITHUB_OUTPUT": str(output)})
            return output.read_text(encoding="utf-8").strip()

    def test_write_back_only_daily_manual_or_newly_flagged(self):
        self.assertEqual(self.decide("true", ""), "writeback=true")
        self.assertEqual(self.decide("false", "true"), "writeback=true")
        self.assertEqual(self.decide("false", "false", "true"), "writeback=true")
        self.assertEqual(self.decide("false", "false", "false"), "writeback=false")
        self.assertEqual(self.decide("false", ""), "writeback=false")
        self.assertIn(f"DAILY: ${{{{ github.event_name == 'workflow_dispatch' || github.event.schedule == "
                      f"'{DAILY_CRON}' }}}}", BUILD)
        self.assertIn("STALE_COMMIT: ${{ steps.report.outputs.stale_commit }}", BUILD)
        self.assertIn("needs.build.outputs.writeback == 'true'", COMMIT)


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
