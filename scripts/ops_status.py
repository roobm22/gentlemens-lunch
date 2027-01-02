"""One status report: what needs an operator, and what is only worth knowing.

  python3 scripts/ops_status.py             # print the report from the checked-in data
  python3 scripts/ops_status.py --publish   # in Actions, on main: also keep one issue current

Reads the repository's public data and, when GITHUB_TOKEN is set, recent workflow runs and whether
the live site has projections (they are built at deploy time and never committed). It reads
no picks and no private data and changes no result. With --publish it keeps one issue titled
"Operations status", rewritten only when the set of actions changes. While it is open, each new
action gets a comment, because an edit notifies nobody; a result that first needs the certifiers
in certifiers.json mentions them. GitHub sends that
notification; no contestant is contacted (docs/operations-runbook.md#operations-status).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
from pathlib import Path
from typing import Any, NamedTuple

import certification
import event_status
import github_api
import glcore
import market_map
import observations
import propose_results
import providers
import publication
import sources
from public_archive_lib import assert_public_payload_safe

TITLE = "Operations status"
MARKER = re.compile(r"<!-- gl-ops-status fingerprint=([0-9a-f]{64}) -->")
KNOWN = re.compile(r"<!-- gl-ops-status known=([0-9a-f,]*) -->")
NOTIFIED = re.compile(r"<!-- gl-ops-status notified=([A-Za-z0-9:_,.-]*) -->")
# Result actions that only a certifier can resolve. Each one mentions them once, when it first appears.
CERTIFIER_KINDS = ("certify", "review", "conflict", "overdue")
CERTIFY_DOCS = "https://github.com/roobm22/gentlemens-lunch/blob/main/docs/candidate-results.md#how-robert-certifies"
BOT = "github-actions[bot]"
SILENT_AFTER = dt.timedelta(hours=72)  # spans a weekend: the daily refresh has not succeeded for days
WORKFLOWS = {
    "refresh-and-deploy.yml": "Refresh, build and deploy",
    "monthly-public-backup.yml": "Monthly backup",
    "weekly-standings-snapshot.yml": "Weekly snapshot",
    "worker-ci.yml": "Build and tests",
    "data-rehearsal.yml": "Data rehearsal",
    "propose-results.yml": "Result proposals",
    "email-updates.yml": "Season update emails",
}
LIVE_DATA = "https://molinagentlemen.us/data/"
# Flags that need nobody: the site already uses the checked value (docs/operations-runbook.md#flags).
INFORMATION_FLAGS = ("reference_disagreement",)
FAILED = ("failure", "timed_out", "startup_failure", "action_required")
FILE_LIMIT = 5_000_000      # the publication check's private-data scan skips larger files
TOTAL_LIMIT = 100_000_000
DATA_DIRS = ("archive", "seasons", "site/data")
GATES = ("PHASE6_HOURLY_PRICES", "PHASE6_SPORTS_RESULTS", "PHASE6_RESULT_PROPOSALS", "PHASE6_MONITORING")


class Item(NamedTuple):
    action: bool
    topic: str
    key: str   # stable while the same thing is wrong: no times or counts
    text: str


def action(topic: str, key: str, text: str) -> Item:
    return Item(True, topic, key, text)


def info(topic: str, key: str, text: str) -> Item:
    return Item(False, topic, key, text)


def _code(value: Any) -> str:
    return "`" + " ".join(str(value).replace("`", "'").split())[:200] + "`"


def _older(text: Any, now: dt.datetime, limit: dt.timedelta = SILENT_AFTER) -> bool:
    when = event_status.instant(text)
    return when is None or now - when > limit


# ---------------------------------------------------------------- markets

def market_items(registry: dict, season: dict, prices: dict | None, now: dt.datetime) -> list[Item]:
    sid, topic = season["id"], "Market data"
    mapping, _ = sources.season_mapping(registry, season)
    if not any(i in registry.get("instruments", {}) for refs in mapping.values() for i in refs):
        return []
    if not prices:
        return [action(topic, f"prices-missing:{sid}", f"{sid}: no prices.json for an open season.")]
    out = []
    refresh = prices.get("refresh") or {}
    attempted, state = refresh.get("attempted_at"), refresh.get("status", "unknown")
    counts = f"{refresh.get('updated', 0)}/{refresh.get('expected', 0)} updated"
    if state == "failed":
        out.append(action(topic, f"refresh-failed:{sid}", f"{sid}: the last refresh failed ({_code(attempted)}). "
                          "The last valid values are kept: check the feed (rate limit or outage)."))
    elif state == "partial":
        out.append(info(topic, f"refresh-partial:{sid}", f"{sid}: the last refresh was partial, {counts}."))
    else:
        out.append(info(topic, f"refresh:{sid}", f"{sid}: last refresh {_code(attempted)}, {state}, {counts}."))
    if _older(attempted, now):
        out.append(action(topic, f"refresh-silent:{sid}",
                          f"{sid}: no refresh recorded for over 72 hours. Check the scheduled workflow."))
    stale = []
    for iid, obs in observations.from_prices(registry, season, prices, now).items():
        if obs["availability"] == "unavailable":
            out.append(action(topic, f"value-missing:{sid}:{iid}", f"{sid} {_code(iid)}: no usable value."))
        elif obs["freshness"] == "stale":
            stale.append(iid)
            if _older(obs["retrieved_at"], now):
                out.append(action(topic, f"value-old:{sid}:{iid}",
                                  f"{sid} {_code(iid)}: not retrieved for over 72 hours."))
    if stale:
        out.append(info(topic, f"stale:{sid}", f"{sid}: stale by its own threshold (expected for part of each "
                        f"day on the daily schedule): {', '.join(map(_code, sorted(stale)))}."))
    for flag in prices.get("flags") or []:
        name = ":".join(str(flag.get(k) or "") for k in ("type", "series", "symbol", "event"))
        kind = info if flag.get("type") in INFORMATION_FLAGS else action
        out.append(kind(topic, f"flag:{sid}:{name}", f"{sid} flag {_code(flag.get('type'))} "
                        f"{_code(flag.get('symbol'))}: see the runbook's flag table."))
    return out


# ---------------------------------------------------------------- results

def result_items(registry: dict, season: dict, results: dict, status: dict, now: dt.datetime) -> list[Item]:
    sid, topic = season["id"], "Results"
    categories = {c["id"]: c for c in season["categories"]}
    ready, held = propose_results.classify(registry, season, results, status)
    ready_by = {p.category["id"]: p for p in ready}
    held_by = {h.question_id: h.reason for h in held}
    out, upcoming = [], 0
    for eid, event in event_status.season_events(registry, sid).items():
        cid = event["category_id"]
        cat = categories.get(cid)
        if cat is None:
            continue
        result = results.get(cid)
        if certification.is_final(result) or glcore.suspended_status(cat, result):
            continue
        entry = (status.get("events") or {}).get(eid) or {}
        candidate = entry.get("candidate") or {}
        where = f"{sid} {_code(cid)}"
        proposed = certification.is_proposed(result)
        conflict = entry.get("state") == "disputed" or bool(candidate.get("conflicts"))
        if proposed and candidate and cid in ready_by and \
                (result.get("proposal") or {}).get("candidate_sha256") != propose_results.candidate_hash(candidate):
            conflict = True
        if conflict:
            out.append(action(topic, f"conflict:{sid}:{cid}",
                              f"{where}: reports disagree or changed. Check the official source."))
        elif cid in held_by:
            out.append(action(topic, f"review:{sid}:{cid}",
                              f"{where}: manual review, no proposal ({held_by[cid]})."))
        if proposed:
            out.append(action(topic, f"certify:{sid}:{cid}",
                              f"{where}: proposed in results.json, pending Robert's certification."))
        elif cid in ready_by:
            out.append(action(topic, f"certify:{sid}:{cid}",
                              f"{where}: a clean result is reported, pending Robert's certification."))
        finish = event_status.instant(event.get("expected_completion"))
        if finish and now >= finish and not proposed and event_status.usable_candidate(entry) is None:
            doubt = "" if event.get("date_status") == "confirmed" else f" The date is {event.get('date_status')}."
            if now >= finish + dt.timedelta(hours=event["freshness"]["max_age"]):
                out.append(action(topic, f"overdue:{sid}:{cid}", f"{where}: result overdue (expected "
                                  f"{event['expected_completion_date']}). Read the official source.{doubt}"))
            else:
                out.append(info(topic, f"due:{sid}:{cid}", f"{where}: result due, under 24 hours.{doubt}"))
        elif finish and now < finish:
            upcoming += 1
        error = entry.get("last_error")
        if error:
            if re.search(r"429|rate.?limit", error, re.IGNORECASE):
                out.append(action(topic, f"rate-limit:{sid}:{cid}",
                                  f"{where}: a source refused for rate limits ({_code(error)}). Check the quota."))
            elif _older(entry.get("last_success_at"), now):
                out.append(action(topic, f"source-down:{sid}:{cid}",
                                  f"{where}: no successful read for over 72 hours ({_code(error)})."))
            else:
                out.append(info(topic, f"source-error:{sid}:{cid}", f"{where}: last read failed ({_code(error)})."))
    out.append(info(topic, f"upcoming:{sid}", f"{sid}: {upcoming} event question(s) not due yet."))
    return out


# ---------------------------------------------------------------- probabilities

def live_projections(sid: str, read=providers.http_text) -> bool | None:
    """Whether the live site has this season's projections; None when the site could not say."""
    try:
        return isinstance(json.loads(read(f"{LIVE_DATA}{sid}-projections.json")), dict)
    except urllib.error.HTTPError as e:
        return False if e.code == 404 else None
    except (OSError, ValueError):
        return None


def probability_items(registry: dict, root: Path, season: dict, live=None) -> list[Item]:
    sid, topic = season["id"], "Probabilities"
    provider = (registry.get("probability") or {}).get("provider")
    if not provider:
        return []
    entry = (registry.get("providers") or {}).get(provider) or {}
    uses = sources.data_use(registry, provider)
    allowed = sorted(k for k, v in uses.items() if v is True)
    # Not named: naming the provider publicly is a use of its own (data_use.name_attribution).
    out = [info(topic, "provider", f"Market probability provider: {_code(entry.get('status'))}; permitted uses "
                f"switched on: {', '.join(allowed) or 'none'}.")]
    written = [k for k, v in (entry.get("data_use") or {}).items() if v is True]
    if entry.get("status") != "active" and written:
        out.append(action(topic, "provider-inconsistent",
                          "The probability provider is not active but a data use is switched on in data_sources.json."))
    try:
        mapping = market_map.load(root / "seasons" / sid / market_map.FILE_NAME) or {}
    except ValueError:
        return out + [action(topic, f"market-map:{sid}", f"{sid}: market_map.json is not readable.")]
    questions = mapping.get("questions") or {}
    if questions:
        verified = sum(q.get("verified") is True for q in questions.values())
        out.append(info(topic, f"coverage:{sid}",
                        f"{sid}: {len(questions)} questions in the mapping draft, {verified} verified."))
    if uses["publish_derived"] and publication.publication_eligibility(season)["eligible"]:
        published = live(sid) if live else None
        if published:
            out.append(info(topic, f"projections:{sid}", f"{sid}: projections are on the live site."))
        elif published is None:
            out.append(info(topic, f"projections:{sid}", f"{sid}: the live site's projections were not checked."))
        else:
            out.append(action(topic, f"projections-missing:{sid}", f"{sid}: publishing is permitted and picks are "
                              "revealed, but the live site has no projections."))
    else:
        reason = "not authorized" if not uses["publish_derived"] else "picks not revealed"
        out.append(info(topic, f"projections:{sid}", f"{sid}: no probability coverage ({reason})."))
    return out


# ---------------------------------------------------------------- workflows and size

class Actions:
    """Read-only workflow history."""

    ALLOWED = (("GET", r"/actions/workflows/[a-z0-9-]+\.yml(/runs)?"),)

    def __init__(self, repository: str, token: str, **kwargs):
        self.api = github_api.Client(repository, token, self.ALLOWED, **kwargs)

    def workflow(self, name: str) -> tuple[str, list[dict]] | None:
        """(state, completed runs on main, newest first), or None when main has no such workflow."""
        found = self.api.find(f"/actions/workflows/{name}")
        if found is None:
            return None
        runs = self.api.get(f"/actions/workflows/{name}/runs", branch="main", status="completed", per_page=30)
        return found.get("state"), runs.get("workflow_runs") or []


def workflow_items(actions, now: dt.datetime) -> list[Item]:
    topic = "Workflows"
    if actions is None:
        return [info(topic, "workflows-unchecked", "Workflow runs were not checked (no GitHub token).")]
    out = []
    for name, label in WORKFLOWS.items():
        found = actions.workflow(name)
        if found is None:
            out.append(info(topic, f"absent:{name}", f"{label}: not on main yet."))
            continue
        state, runs = found
        if str(state).startswith("disabled"):
            out.append(action(topic, f"disabled:{name}", f"{label}: the workflow is {_code(state)}. "
                              "Re-enable it under Actions."))
        ran = [r for r in runs if r.get("conclusion") not in (None, "skipped", "cancelled")]
        if not ran:
            out.append(info(topic, f"none:{name}", f"{label}: no completed run to judge."))
        elif ran[0]["conclusion"] in FAILED:
            out.append(action(topic, f"failed:{name}", f"{label}: the latest run failed "
                              f"({_code(ran[0].get('created_at'))}) <{ran[0].get('html_url')}>"))
        else:
            recent = sum(r["conclusion"] in FAILED and not _older(r.get("created_at"), now, dt.timedelta(days=7))
                         for r in ran)
            note = f"; {recent} failure(s) in the past 7 days, since recovered" if recent else ""
            out.append(info(topic, f"ok:{name}", f"{label}: latest run succeeded{note}."))
    return out


def tracked_sizes(root: Path) -> dict[str, int]:
    listed = subprocess.run(["git", "ls-files", "-z", "--", *DATA_DIRS], cwd=root, capture_output=True,
                            check=True).stdout.decode("utf-8").split("\0")
    return {p: (root / p).stat().st_size for p in listed if p and (root / p).is_file()}


def growth_items(sizes: dict[str, int]) -> list[Item]:
    topic = "Repository size"
    total = sum(sizes.values())
    out = [info(topic, "size", f"Tracked data ({', '.join(DATA_DIRS)}): {total / 1e6:.1f} MB in {len(sizes)} files.")]
    if total > TOTAL_LIMIT:
        out.append(action(topic, "size-total", f"Tracked data is over {TOTAL_LIMIT // 10**6} MB."))
    for path, size in sorted(sizes.items()):
        if size > FILE_LIMIT and not path.startswith("archive/historical-sources/"):
            out.append(action(topic, f"size:{path}", f"{_code(path)} is over {FILE_LIMIT // 10**6} MB "
                              "(the private-data scan skips files that large)."))
    return out


# ---------------------------------------------------------------- the report

def collect(root: Path, now: dt.datetime, actions=None, env: dict | None = None,
            sizes: dict[str, int] | None = None, live=None) -> list[Item]:
    items = []
    registry = sources.load_registry(root / sources.REGISTRY_NAME)
    for problem in certification.repository_problems(root):
        items.append(action("Results", f"uncertified:{problem}",
                            f"{_code(problem)}: builds and deployments stop until this is fixed."))
    for sid in registry.get("seasons") or []:
        season_dir = root / "seasons" / sid
        season = glcore.load_json(season_dir / "season.json")
        if not season or season.get("status") == "final":
            continue
        try:
            items += market_items(registry, season, glcore.load_json(season_dir / "prices.json"), now)
            results = glcore.load_json(season_dir / "results.json", {}) or {}
            status = event_status.load(season_dir, sid, registry)
            items += result_items(registry, season, results, status, now)
            items += probability_items(registry, root, season, live)
        except ValueError as e:
            items.append(action("Results", f"unreadable:{sid}", f"{sid}: a data file is unusable: {_code(e)}."))
    items += workflow_items(actions, now)
    items += growth_items(tracked_sizes(root) if sizes is None else sizes)
    for name in GATES:
        value = (env or {}).get(name)
        if value is not None:
            items.append(info("Automation gates", name, f"{_code(name)} is {'on' if value == 'true' else 'off'}."))
    return items


def fingerprint(items: list[Item]) -> str:
    return hashlib.sha256(json.dumps(sorted({i.key for i in items if i.action})).encode()).hexdigest()


def render(items: list[Item], now: dt.datetime) -> str:
    def section(title: str, wanted: bool, empty: str) -> list[str]:
        out = ["", f"## {title}", ""]
        chosen = [i for i in items if i.action is wanted]
        for topic in dict.fromkeys(i.topic for i in chosen):
            out += [f"### {topic}", "", *(f"- {i.text}" for i in chosen if i.topic == topic), ""]
        return out if chosen else out + [empty]

    lines = [f"As of {now.astimezone(dt.timezone.utc):%Y-%m-%d %H:%M} UTC, from the data on main."]
    lines += section("Action needed", True, "Nothing needs an operator.")
    lines += section("For information", False, "Nothing to add.")
    text = "\n".join(lines).rstrip() + "\n"
    assert_public_payload_safe({"report": text}, "operations status")
    return text


def for_certifier(items: list[Item]) -> list[Item]:
    return [i for i in items if i.action and i.key.split(":", 1)[0] in CERTIFIER_KINDS]


def notified_keys(body: str | None) -> set[str]:
    found = NOTIFIED.search(body or "")
    return set(filter(None, found.group(1).split(","))) if found else set()


def _short(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def new_actions(items: list[Item], body: str | None) -> list[Item]:
    """Operator actions that the issue body did not list yet. A body without the marker says nothing
    about what was known, so nothing counts as new; the rewrite then records it."""
    found = KNOWN.search(body or "")
    if not found:
        return []
    known = set(found.group(1).split(","))
    certifier = {i.key for i in for_certifier(items)}
    return [i for i in items if i.action and i.key not in certifier and _short(i.key) not in known]


def new_action_comment(items: list[Item]) -> str:
    text = "\n".join(["New since the last report:", "", *(f"- {i.text}" for i in items), "",
                      "The full list is in the issue text above."])
    assert_public_payload_safe({"comment": text}, "operations status comment")
    return text + "\n"


def issue_body(report: str, items: list[Item]) -> str:
    known = ",".join(sorted({_short(i.key) for i in items if i.action}))
    notified = ",".join(sorted({i.key for i in for_certifier(items)}))
    return ("This issue is rewritten only when the **Action needed** list changes. The newest report is in the "
            "summary of the latest “Operations status” run. No message is sent to contestants.\n\n"
            f"{report}\n<!-- gl-ops-status fingerprint={fingerprint(items)} -->\n"
            f"<!-- gl-ops-status known={known} -->\n"
            f"<!-- gl-ops-status notified={notified} -->\n")


def certifier_comment(logins: list[str], items: list[Item]) -> str:
    text = "\n".join([" ".join(f"@{login}" for login in logins) + ": a result needs you.", "",
                      *(f"- {i.text}" for i in items), "",
                      f"Check the official source, then [certify it]({CERTIFY_DOCS}). Nothing scores until you do."])
    assert_public_payload_safe({"comment": text}, "operations status comment")
    return text + "\n"


class Issues:
    """The one rolling issue, found by its title, its marker and its author."""

    ALLOWED = (("GET", r"/issues"), ("POST", r"/issues"), ("PATCH", r"/issues/\d+"),
               ("POST", r"/issues/\d+/comments"), ("POST", "/graphql:pinIssue"))

    def __init__(self, repository: str, token: str, **kwargs):
        self.api = github_api.Client(repository, token, self.ALLOWED, **kwargs)

    def find(self) -> dict | None:
        # Anyone can open an issue on a public repository, so only the bot's own is trusted.
        for issue in self.api.pages("/issues", state="all", creator=BOT):
            if issue.get("title") == TITLE and "pull_request" not in issue and MARKER.search(issue.get("body") or ""):
                return issue
        return None

    def create(self, body: str) -> dict:
        return self.api.request("POST", "/issues", {"title": TITLE, "body": body})

    def update(self, number: int, body: str, state: str | None = None) -> None:
        self.api.request("PATCH", f"/issues/{number}", {"body": body, **({"state": state} if state else {})})

    def pin(self, node_id: str) -> None:
        self.api.pin_issue(node_id)

    def comment(self, number: int, body: str) -> None:
        self.api.request("POST", f"/issues/{number}/comments", {"body": body})


def publish(issues, items: list[Item], body: str, mention: list[str] | None = None) -> str:
    """Keep the issue current; then comment on what is new (an edited body sends no notification, a
    new comment does): operator actions added while the issue was open, and, with a mention, results
    that newly need a certifier. Opening or reopening the issue already notifies."""
    found = issues.find()
    added = new_actions(items, found.get("body")) if found and found.get("state") == "open" else []
    outcome, number = _keep_issue(issues, items, body, found)
    if added and number:
        issues.comment(number, new_action_comment(added))
        outcome += f"; commented on {len(added)} new action(s)"
    fresh = [i for i in for_certifier(items) if i.key not in notified_keys((found or {}).get("body"))]
    if not (mention and fresh and number):
        return outcome
    if found is not None and outcome.endswith("unchanged"):
        issues.update(number, body)  # record what was notified, so the next run does not repeat it
    issues.comment(number, certifier_comment(mention, fresh))
    return f"{outcome}; mentioned {', '.join(mention)} for {len(fresh)} result(s)"


def _keep_issue(issues, items: list[Item], body: str, found: dict | None) -> tuple[str, int | None]:
    needed = any(i.action for i in items)
    if found is None:
        if not needed:
            return "nothing needs action; no issue opened", None
        created = issues.create(body)
        number = created["number"]
        try:
            issues.pin(created["node_id"])
        except Exception:  # noqa: BLE001 (pinning is a convenience; a person can pin it)
            return f"opened issue #{number} (pin it by hand)", number
        return f"opened and pinned issue #{number}", number
    number = found["number"]
    if MARKER.search(found["body"]).group(1) == fingerprint(items):
        if not needed and found.get("state") == "open":
            issues.update(number, body, state="closed")
            return f"closed issue #{number}", number
        return f"issue #{number} unchanged", number
    state = ("open" if needed and found.get("state") == "closed"
             else "closed" if not needed and found.get("state") == "open" else None)
    issues.update(number, body, state=state)
    return (f"closed issue #{number}" if state == "closed" else f"updated issue #{number}"), number


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--publish", action="store_true", help="keep the rolling issue current (Actions on main)")
    ap.add_argument("--root", type=Path, default=glcore.ROOT)
    args = ap.parse_args(argv)
    token, repository = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if args.publish and (os.environ.get("GITHUB_REF") != "refs/heads/main" or not token or not repository):
        print("ERROR --publish needs main, GITHUB_TOKEN and GITHUB_REPOSITORY", file=sys.stderr)
        return 1
    now = dt.datetime.now(dt.timezone.utc)
    actions = Actions(repository, token) if token and repository else None
    # A GitHub read that fails stops here, so a partial report never rewrites the issue.
    items = collect(args.root, now, actions, dict(os.environ), live=live_projections if actions else None)
    report = render(items, now)
    print(report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(report)
    if args.publish:
        mention = propose_results.certifier_logins(certification.load_certifiers(args.root / "certifiers.json"))
        print(publish(Issues(repository, token), items, issue_body(report, items), mention))
    return 0


if __name__ == "__main__":
    sys.exit(main())
