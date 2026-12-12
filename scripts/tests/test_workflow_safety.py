"""What every workflow may do, and from where.

  python3 -m unittest discover -s scripts/tests -p "test_workflow_safety.py" -v

Parses the workflows with Ruby's yaml (Python has none without a dependency; GitHub's runners
and macOS ship Ruby). Without Ruby the suite is skipped locally and fails in Actions.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
MAIN = "github.ref == 'refs/heads/main'"
GATES = {"PHASE6_HOURLY_PRICES", "PHASE6_SPORTS_RESULTS", "PHASE6_RESULT_PROPOSALS", "PHASE6_MONITORING",
         "EMAIL_UPDATES_PREVIEW", "EMAIL_UPDATES_SEND"}
# Every write permission in the repository. Adding one is a decision, made by editing this list.
WRITES = {
    ("refresh-and-deploy.yml", "commit"): {"contents"},
    ("refresh-and-deploy.yml", "deploy"): {"pages", "id-token"},
    ("monthly-public-backup.yml", "monthly-backup"): {"contents"},
    ("weekly-standings-snapshot.yml", "weekly-snapshot"): {"contents"},
    ("propose-results.yml", "propose"): {"contents", "pull-requests"},
    ("ops-status.yml", "report"): {"issues"},
    ("email-updates.yml", "updates"): {"contents"},  # records sent emails in updates/ (Robert, 2026-12-12)
}
WRITING_STEP = re.compile(r"git push|actions/deploy-pages|propose_results\.py|--publish")
SECRETS = {"CFBD_API_KEY", "BALLDONTLIE_API_KEY", "FOOTBALL_DATA_API_KEY"}
# The update emails: a sending key, the address lists (never in the repository) and the commentary key.
EMAIL_SECRETS = {"EMAIL_RESEND_API_KEY", "EMAIL_RECIPIENTS", "EMAIL_PREVIEW_TO", "EMAIL_REPLY_TO",
                 "ANTHROPIC_API_KEY"}


def parse(path: Path) -> dict:
    done = subprocess.run(["ruby", "-ryaml", "-rjson", "-e", "puts JSON.generate(YAML.load_file(ARGV[0]))",
                           str(path)], capture_output=True, text=True)
    if done.returncode:
        raise AssertionError(f"{path.name} is not valid YAML: {done.stderr.strip()[:300]}")
    data = json.loads(done.stdout)
    data["on"] = data.pop("true", data.get("on"))  # YAML 1.1 reads the key "on" as true
    return data


def setUpModule():  # noqa: N802
    if not shutil.which("ruby"):
        if os.environ.get("CI"):
            raise AssertionError("ruby is required to check the workflows")
        raise unittest.SkipTest("ruby is not installed; the workflows were not checked")


def writes(permissions) -> set[str]:
    if isinstance(permissions, str):
        return {permissions} if "write" in permissions else set()
    return {name for name, level in (permissions or {}).items() if level == "write"}


class TestWorkflowSafety(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.paths = sorted(WORKFLOWS.glob("*.yml"))
        cls.parsed = {p.name: parse(p) for p in cls.paths}
        cls.text = {p.name: p.read_text(encoding="utf-8") for p in cls.paths}

    def jobs(self):
        for name, flow in self.parsed.items():
            for job_id, job in flow["jobs"].items():
                yield name, flow, job_id, job

    def test_permissions_are_declared_and_writes_are_per_job(self):
        for name, flow in self.parsed.items():
            self.assertIn("permissions", flow, name)
            self.assertEqual(writes(flow["permissions"]), set(), f"{name}: no workflow-wide write")
        found = {(name, job_id): writes(job.get("permissions", flow["permissions"]))
                 for name, flow, job_id, job in self.jobs()}
        self.assertEqual({key: value for key, value in found.items() if value}, WRITES)

    def test_writes_and_deployments_need_the_default_branch(self):
        for name, _, job_id, job in self.jobs():
            if (name, job_id) not in WRITES:
                continue
            self.assertIn(MAIN, str(job.get("if", "")),
                          f"{name} {job_id}: every job with write permission must be gated on main")

    def test_only_jobs_with_write_permission_push_or_publish(self):
        for name, _, job_id, job in self.jobs():
            for step in job["steps"]:
                if WRITING_STEP.search(f"{step.get('run', '')} {step.get('uses', '')}"):
                    self.assertIn((name, job_id), WRITES, f"{name} {job_id}")

    def test_nothing_from_a_pull_request_or_fork_can_write(self):
        for name, flow in self.parsed.items():
            triggers = set(flow["on"])
            self.assertNotIn("pull_request_target", triggers, name)
            if triggers & {"pull_request", "pull_request_review"}:
                self.assertFalse([key for key in WRITES if key[0] == name], name)
                self.assertNotIn("secrets.", self.text[name], name)
        for name in ("propose-results.yml", "ops-status.yml"):  # schedule or a manual run, nothing else
            self.assertEqual(set(self.parsed[name]["on"]), {"schedule", "workflow_dispatch"}, name)

    def test_scheduled_workflows_cannot_overlap_themselves(self):
        for name, flow in self.parsed.items():
            if "schedule" in flow["on"]:
                self.assertIn("concurrency", flow, name)
                self.assertIs(flow["concurrency"]["cancel-in-progress"], False, name)
        for name in ("monthly-public-backup.yml", "weekly-standings-snapshot.yml"):  # one archive writer
            self.assertEqual(self.parsed[name]["concurrency"]["group"], "archive-write-${{ github.ref }}")

    def test_every_phase_6_gate_defaults_off(self):
        used = {}
        for name, text in self.text.items():
            code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
            for match in re.finditer(r"vars\.(\w+)(\s*[!=]=\s*'true')?", code):
                self.assertTrue(match.group(2), f"{name}: vars.{match.group(1)} must be compared with 'true'")
                used.setdefault(match.group(1), set()).add(name)
        self.assertEqual(set(used), GATES)
        for name, job_id, gate in (("propose-results.yml", "propose", "PHASE6_RESULT_PROPOSALS"),
                                   ("ops-status.yml", "report", "PHASE6_MONITORING")):
            self.assertEqual(self.parsed[name]["jobs"][job_id]["if"], f"vars.{gate} == 'true' && {MAIN}")

    def test_secrets_stay_in_the_one_result_check_step(self):
        for name, text in self.text.items():
            named = set(re.findall(r"secrets\.(\w+)", text))
            expected = {"refresh-and-deploy.yml": SECRETS, "email-updates.yml": EMAIL_SECRETS}.get(name, set())
            self.assertEqual(named, expected, name)
            self.assertNotIn("CLOUDFLARE", text, name)

    def test_no_market_probability_provider_and_no_result_write(self):
        for name, text in self.text.items():
            # Only refresh-and-deploy.yml may run the ephemeral read-only fetcher (after write-back manifest).
            self.assertNotRegex(text, r"kalshi\.com|KALSHI_|kalshi_adapter|probability_snapshot", name)
            for line in re.findall(r"git add[^\n]*", text):
                self.assertNotRegex(line, r"results\.json|picks\.json|seasons|projections\.json", f"{name}: {line}")

    def test_the_new_writers_keep_no_git_credential(self):
        for name in ("propose-results.yml", "ops-status.yml", "certification-check.yml"):
            for job in self.parsed[name]["jobs"].values():
                for step in job["steps"]:
                    if str(step.get("uses", "")).startswith("actions/checkout@"):
                        self.assertIs(step["with"]["persist-credentials"], False, name)
                    self.assertNotIn("upload-artifact", str(step.get("uses", "")), name)
        for name, job_id in (("monthly-public-backup.yml", "monthly-backup-dry-run"),
                             ("weekly-standings-snapshot.yml", "weekly-snapshot-dry-run")):
            job = self.parsed[name]["jobs"][job_id]
            self.assertEqual(writes(job.get("permissions")), set(), f"{name} {job_id}")
            checkout = next(s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/checkout@"))
            self.assertIs(checkout["with"]["persist-credentials"], False, f"{name} {job_id}")

    def test_release_checks_and_ci_run_every_phase_6_5_suite(self):
        release = (WORKFLOWS.parents[1] / "scripts" / "release-checks.sh").read_text(encoding="utf-8")
        ci = self.text["worker-ci.yml"]
        for suite in ("certification", "propose_results", "ops_status", "workflow_safety"):
            self.assertRegex(release, rf"\b{suite}\b")
            self.assertRegex(ci, rf"\b{suite}\b")


if __name__ == "__main__":
    unittest.main()
