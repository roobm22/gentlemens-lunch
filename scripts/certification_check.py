"""Is a pull request that changes an official result backed by the certifier?

  GITHUB_REPOSITORY=… GITHUB_TOKEN=… python3 scripts/certification_check.py   # in Actions

For a season after GL26, a pull request that adds, changes or removes a "final" (certified) entry
in seasons/<ID>/results.json passes only when the GitHub account of that certifier
(certifiers.json) opened the pull request, or has an approving review on its latest commit. A
change to a certified entry must also append a correction, and a change to certifiers.json needs
an existing certifier. The list of certifiers is read from the base branch, so a pull request
cannot add its own.

It only reads (GET requests). It makes nothing binding by itself: branch protection must require
this check (docs/candidate-results.md#what-the-gate-does-and-does-not-prevent). No picks are read.
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
from typing import Any

import certification
import github_api

RESULTS_PATH = re.compile(r"^seasons/([^/]+)/results\.json$")
CERTIFIERS_FILE = "certifiers.json"
VERDICTS = ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")


def _commit_by(commit: Any, login: str) -> bool:
    """True when one PR commit was authored and committed by `login` (or verified GitHub web-flow)."""
    if not isinstance(commit, dict):
        return False
    author = str((commit.get("author") or {}).get("login") or "").casefold()
    if author != login:
        return False
    committer = str((commit.get("committer") or {}).get("login") or "").casefold()
    if committer == login:
        return True
    verified = ((commit.get("commit") or {}).get("verification") or {}).get("verified") is True
    return committer == "web-flow" and verified


def backed_by(login: str, author: str, reviews: list[dict], head_sha: str,
              commits: list[dict] | None = None) -> bool:
    """The account approved the latest commit, or opened the pull request and authored all its commits."""
    login = login.casefold()
    mine = [r for r in reviews
            if str((r.get("user") or {}).get("login")).casefold() == login and r.get("state") in VERDICTS]
    if bool(mine) and mine[-1]["state"] == "APPROVED" and mine[-1].get("commit_id") == head_sha:
        return True
    if str(author).casefold() != login:
        return False
    if commits is None:
        return True
    return bool(commits) and all(_commit_by(c, login) for c in commits)


def _entries(text: str | None) -> dict:
    data = {} if text is None else json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("expected an object")
    return data


def _guarded(entry: Any) -> bool:
    if entry is None:
        return False
    if not certification.is_proposed(entry):
        return True
    return isinstance(entry, dict) and "certification" in entry


def evaluate(files: dict[str, tuple[str | None, str | None]], author: str, reviews: list[dict],
             head_sha: str, certifiers: dict[str, dict], commits: list[dict] | None = None) -> list[str]:
    """Why the pull request may not change what it changes. `files` maps each changed results.json
    or certifiers.json path to (text before, text after); None when the file is absent."""
    errors: list[str] = []

    def backed(infos) -> bool:
        return any(backed_by(i["github"], author, reviews, head_sha, commits) for i in infos)

    accounts = ", ".join(sorted(i["github"] for i in certifiers.values())) or "none configured"
    for path, (before, after) in sorted(files.items()):
        if path == CERTIFIERS_FILE:
            if before != after and not backed(certifiers.values()):
                errors.append(f"{path}: changing who may certify needs a current certifier ({accounts}) "
                              "to open the pull request or approve its latest commit")
            continue
        match = RESULTS_PATH.match(path)
        if not match or not certification.needs_certification(match.group(1)):
            continue
        season = match.group(1)
        try:
            old, new = _entries(before), _entries(after)
        except ValueError:
            errors.append(f"{path}: not readable JSON, so its results cannot be checked")
            continue
        for question in sorted(set(old) | set(new)):
            was, now = old.get(question), new.get(question)
            if was == now or not (_guarded(was) or _guarded(now)):
                continue
            where = f"{season} {question}"
            if now is not None and not certification.is_proposed(now):
                errors += certification.result_problems(season, {question: now}, certifiers)
            errors += [f"{where}: {p}" for p in certification.correction_problems(was, now)]
            block = (now or {}).get("certification") if isinstance(now, dict) else None
            named = certifiers.get(str((block or {}).get("certified_by")))
            if not backed([named] if named else certifiers.values()):
                who = named["github"] if named else accounts
                errors.append(f"{where}: an official result changes, so GitHub account {who} must open "
                              "this pull request (with all commits authored by them) or approve its latest commit")
    return errors


# ---------------------------------------------------------------- GitHub (read only)

ALLOWED = (("GET", r"/pulls/\d+"), ("GET", r"/pulls/\d+/(files|reviews|commits)"),
           ("GET", r"/compare/[0-9a-f]+\.\.\.[0-9a-f]+"),
           ("GET", r"/contents/(certifiers\.json|seasons/[^/]+/results\.json)"))


class Reader(github_api.Client):
    """GET only: this check cannot change anything."""

    def __init__(self, repository: str, token: str, **kwargs):
        super().__init__(repository, token, ALLOWED, **kwargs)

    def text(self, path: str, ref: str) -> str | None:
        found = self.find(f"/contents/{path}", ref=ref)
        return None if found is None else base64.b64decode(found["content"]).decode("utf-8")


def check_pull(reader, number: int) -> tuple[list[str], list[str]]:
    """(errors, paths checked) for one pull request. `reader` has get, pages and text."""
    pull = reader.get(f"/pulls/{number}")
    head, tip = pull["head"]["sha"], pull["base"]["sha"]
    changed, present = set(), set()
    for item in reader.pages(f"/pulls/{number}/files"):
        changed |= {item["filename"], item.get("previous_filename") or item["filename"]}
        if item.get("status") != "removed":
            present.add(item["filename"])
    relevant = sorted(p for p in changed if RESULTS_PATH.match(p) or p == CERTIFIERS_FILE)
    if not relevant:
        return [], []
    # "Before" is where the branch left the base, so results merged since are not seen as removed.
    before = reader.get(f"/compare/{tip}...{head}")["merge_base_commit"]["sha"]
    files = {p: (reader.text(p, before), reader.text(p, head)) for p in relevant}
    unread = [p for p in relevant if p in present and files[p][1] is None]
    if unread:  # never treat a file that could not be read as one that was not changed
        return [f"{p}: could not be read from the pull request, so it cannot be checked" for p in unread], relevant
    trusted = reader.text(CERTIFIERS_FILE, tip)
    if trusted is None:  # only before certifiers.json first reaches the base branch
        trusted = reader.text(CERTIFIERS_FILE, head) or "{}"
        files.pop(CERTIFIERS_FILE, None)
    certifiers = certification.parse_certifiers(json.loads(trusted))
    reviews = reader.pages(f"/pulls/{number}/reviews")
    commits = reader.pages(f"/pulls/{number}/commits")
    return evaluate(files, (pull.get("user") or {}).get("login"), reviews, head, certifiers, commits), relevant


def main() -> int:
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as fh:
        number = int(json.load(fh)["pull_request"]["number"])
    reader = Reader(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    errors, checked = check_pull(reader, number)
    for error in errors:
        print("::error::" + error.replace("\n", " "))
    if not errors:
        print(f"certification check: ok ({', '.join(checked) or 'no results or certifier change'})")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
