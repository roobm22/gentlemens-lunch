"""The only door to the GitHub API for the Phase 6.5 jobs.

Each caller names the requests it may make; anything else is refused before it is sent. No
caller can merge: a path mentioning "merge" is refused whatever the list says, and there is no
free-form GraphQL.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

API = "https://api.github.com"
PIN = "mutation($id: ID!) { pinIssue(input: {issueId: $id}) { clientMutationId } }"


class Refused(ValueError):
    """A request this job is not allowed to make."""


class Client:
    def __init__(self, repository: str, token: str, allowed: tuple[tuple[str, str], ...],
                 opener=urllib.request.urlopen):
        self.base, self.token, self.allowed, self.opener = f"{API}/repos/{repository}", token, allowed, opener

    def _send(self, method: str, url: str, body: dict | None) -> Any:
        request = urllib.request.Request(
            url, method=method, data=None if body is None else json.dumps(body).encode("utf-8"),
            headers={"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "gl-automation"})
        with self.opener(request, timeout=30) as response:
            raw = response.read()
        return json.loads(raw) if raw else None

    def request(self, method: str, path: str, body: dict | None = None, **params) -> Any:
        if "merge" in path.lower() or not any(
                method == m and re.fullmatch(rule, path) for m, rule in self.allowed):
            raise Refused(f"not allowed: {method} {path}")
        url = self.base + urllib.parse.quote(path)
        if params:
            url += "?" + urllib.parse.urlencode(params)
        return self._send(method, url, body)

    def get(self, path: str, **params) -> Any:
        return self.request("GET", path, **params)

    def find(self, path: str, **params) -> Any:
        """get(), or None when it does not exist."""
        try:
            return self.get(path, **params)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                e.close()
                return None
            raise

    def pages(self, path: str, **params) -> list:
        out: list = []
        for page in range(1, 31):
            batch = self.get(path, **params, per_page=100, page=page)
            out += batch
            if len(batch) < 100:
                break
        return out

    def pin_issue(self, node_id: str) -> None:
        if ("POST", "/graphql:pinIssue") not in self.allowed:
            raise Refused("not allowed: pinIssue")
        answer = self._send("POST", f"{API}/graphql", {"query": PIN, "variables": {"id": node_id}})
        if (answer or {}).get("errors"):
            raise Refused("GitHub did not pin the issue")
