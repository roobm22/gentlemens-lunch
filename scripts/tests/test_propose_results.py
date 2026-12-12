"""Proposed-result pull requests: one per question, never a ruling and never a merge.

  python3 -m unittest discover -s scripts/tests -p "test_propose_results.py" -v

Synthetic season GL99 and a fake repository. No network, no real picks.
"""
from __future__ import annotations

import builtins
import copy
import io
import json
import re
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _fixtures import certify  # noqa: E402
from test_sports_results import category, event, registry, season  # noqa: E402

import github_api  # noqa: E402
import glcore  # noqa: E402
import propose_results as pr  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
PATH = "seasons/GL99/results.json"
BRANCH = "results/GL99/bowl"


def candidate(**changes) -> dict:
    out = {"competition_id": "GL99", "question_id": "bowl", "event_id": "synthetic-bowl-2027",
           "winner": "Example State", "runner_up": "Synthetic Tech", "date": "2027-01-25", "score": "31-24",
           "source": "Synthetic Scores", "source_url": "https://example.test/scores", "provider": "scores",
           "observed_at": "2027-01-26T04:00:00+00:00", "retrieved_at": "2027-01-26T05:00:00+00:00",
           "event_status": "completed", "evidence": "Example State 31, Synthetic Tech 24 (final)", "scoring": [],
           "validation": {"status": "valid", "problems": []}, "conflicts": [], "ambiguities": [],
           "requires_manual_review": False}
    out.update(changes)
    return out


def stored(state="final_available", **changes) -> dict:
    entry = {"category_id": "bowl", "state": state, "notes": [], "candidate": candidate(), "flags": [
        {"type": "awaiting_certification", "detail": "x", "raised_at": "2027-01-26T05:00:00+00:00"}]}
    entry.update(changes)
    return entry


def config() -> dict:
    out = season(category(sheet_settles="Sheet wording: the title game.", settles="Winner of the title game."))
    out["settlement"] = {"Sports": "Official result from the organizer, confirmed with a second source."}
    return out


def classify(entry=None, results=None, cfg=None, reg=None):
    return pr.classify(reg or registry(), cfg or config(), results or {},
                       {"events": {"gl99_bowl": entry or stored()}})


def proposal(**changes) -> pr.Proposal:
    ready, held = classify(stored(candidate=candidate(**changes)))
    assert ready, held
    return ready[0]


class FakeRepository:
    """A branch/file/pull-request store with the methods propose() uses."""

    def __init__(self, main_results: str | None = None):
        self.heads = {"main": "m1"}
        self.files = {"m1": {PATH: main_results} if main_results is not None else {}}
        self.pull_list: list[dict] = []
        self.log: list[tuple] = []
        self.review_fails = False

    def _tree(self, ref):
        return self.files[self.heads.get(ref, ref)]

    def head(self, branch):
        return self.heads.get(branch)

    def create_branch(self, branch, sha):
        self.log.append(("create_branch", branch))
        assert branch not in self.heads
        self.heads[branch] = sha

    def read(self, path, ref):
        text = self._tree(ref).get(path)
        return text, None if text is None else pr.sha256(text)

    def write(self, path, branch, text, blob, message):
        assert branch != "main"
        assert blob == self.read(path, branch)[1], "stale blob"
        self.log.append(("write", branch))
        sha = f"c{len(self.log)}"
        self.files[sha] = {**self._tree(branch), path: text}
        self.heads[branch] = sha

    def pulls(self, branch):
        return [p for p in self.pull_list if p["head"] == branch]

    def open_pull(self, branch, title, body):
        self.log.append(("open_pull", branch))
        number = len(self.pull_list) + 1
        self.pull_list.append({"number": number, "head": branch, "state": "open", "title": title, "body": body})
        return number

    def edit_pull(self, number, title, body, state=None):
        self.log.append(("edit_pull", number) if state is None else ("edit_pull", number, state))
        updates = {"title": title, "body": body, **({"state": state} if state else {})}
        self.pull_list[number - 1].update(updates)

    def request_review(self, number, logins):
        if self.review_fails:
            raise urllib.error.HTTPError("https://api.github.com", 422, "no", {}, None)
        self.log.append(("request_review", number, tuple(logins)))

    def entry(self, ref=BRANCH):
        return json.loads(self.read(PATH, ref)[0])["bowl"]


class TestWhatMayBeProposed(unittest.TestCase):
    def test_a_valid_final_candidate_is_proposed(self):
        ready, held = classify()
        self.assertEqual([p.category["id"] for p in ready], ["bowl"])
        self.assertEqual(held, [])

    def test_a_proposed_entry_may_be_proposed_again(self):
        self.assertEqual(len(classify(results={"bowl": {"status": "proposed", "winner": "Old"}})[0]), 1)

    def test_ruled_questions_are_not_proposed_or_listed(self):
        for result in (certify({"bowl": {"status": "final", "winner": "Example State"}})["bowl"],
                       {"status": "cancelled"}, {"status": "postponed"}):
            self.assertEqual(classify(results={"bowl": result}), ([], []), result)
        closed = config() | {"status": "final"}
        self.assertEqual(classify(cfg=closed), ([], []))
        self.assertEqual(classify(cfg=config() | {"id": "GL26"}), ([], []))

    def test_everything_needing_judgment_is_held_for_a_person(self):
        invalid = candidate(validation={"status": "needs_review", "problems": ["not a choice"]},
                            requires_manual_review=True)
        cases = {
            "manual": stored(candidate=candidate(requires_manual_review=True, ambiguities=["Free text"])),
            "conflict": stored(candidate=candidate(conflicts=[{"kind": "replaced"}])),
            "disputed": stored("disputed"),
            "corrected": stored("corrected", candidate=candidate(requires_manual_review=True)),
            "postponed": stored("postponed", candidate=None),
            "cancelled": stored("cancelled", candidate=None),
            "needs_review": stored("completed", candidate=invalid),
            "notes": stored(notes=["The source dates this game differently."]),
            "manual flag": stored(flags=[{"type": "manual_review"}]),
            "another event": stored(candidate=candidate(event_id="synthetic-other")),
            "no runner-up": stored(candidate=candidate(runner_up=None)),
            "market": stored(candidate=candidate(provider="market")),
        }
        reg = registry()
        reg["providers"]["market"] = {"name": "Market", "data_use": {}}
        for name, entry in cases.items():
            with self.subTest(name):
                ready, held = classify(entry, reg=reg)
                self.assertEqual(ready, [])
                self.assertEqual([h.question_id for h in held], ["bowl"])
        hand = classify(results={"bowl": {"status": "live", "winner": "Example State"}})
        self.assertEqual((hand[0], len(hand[1])), ([], 1))

    def test_nothing_reported_is_not_listed(self):
        self.assertEqual(classify({"state": "scheduled", "candidate": None}), ([], []))


class TestTheChange(unittest.TestCase):
    def test_the_entry_is_proposed_never_final_and_traces_its_evidence(self):
        entry = pr.proposed_entry(proposal())
        self.assertEqual(entry["status"], "proposed")
        self.assertNotIn("certification", entry)
        for field in ("winner", "runner_up", "date", "source_url", "observed_at", "retrieved_at", "evidence"):
            self.assertEqual(entry[field], candidate()[field])
        self.assertEqual(entry["proposal"]["candidate_sha256"], pr.candidate_hash(candidate()))
        scored = glcore.score_season_data(config(), {"p1": {"bowl": "Example State"}}, {"bowl": entry}, None)
        self.assertEqual({r["points"] for r in scored["standings_projected"]}, {0})

    def test_the_hash_ignores_check_times_and_follows_the_evidence(self):
        same = candidate(retrieved_at="2027-02-01T00:00:00+00:00", observed_at=None)
        self.assertEqual(pr.candidate_hash(same), pr.candidate_hash(candidate()))
        self.assertNotEqual(pr.candidate_hash(candidate(score="30-24")), pr.candidate_hash(candidate()))

    def test_only_a_missing_or_proposed_entry_is_written(self):
        entry = pr.proposed_entry(proposal())
        for status in ("final", "cancelled", "postponed", "live"):
            with self.assertRaises(ValueError):
                pr.results_text(json.dumps({"bowl": {"status": status}}), "bowl", entry)
        with self.assertRaises(ValueError):
            pr.results_text(None, "bowl", entry | {"status": "final"})
        kept = json.loads(pr.results_text(json.dumps({"other": {"status": "final"}}), "bowl", entry))
        self.assertEqual(list(kept), ["other", "bowl"])

    def test_the_description_has_everything_a_reviewer_needs(self):
        item = proposal()
        document = "1. **Title game tie (`bowl`).** Who wins a tie?\n2. Something about `other`.\n"
        body = pr.pr_body(item, pr.diff_text(PATH, None, "{}\n"), "{}\n", document)
        for expected in ("Merging this pull request does not certify", "Robert certifies", "GL99", "`bowl`",
                         "Winner: `Example State`", "Runner-up: `Synthetic Tech`", "`2027-01-25`",
                         "<https://example.test/league>", "<https://example.test/scores>",
                         "`2027-01-26T04:00:00+00:00`", "> Sheet wording: the title game.",
                         "> Official result from the organizer", "Validation: `valid`", "Who wins a tie?",
                         "+++ b/seasons/GL99/results.json", pr.candidate_hash(candidate())):
            self.assertIn(expected, body)
        self.assertNotIn("Something about", body)

    def test_third_party_text_cannot_mention_or_format(self):
        item = proposal(winner="@someone `x`\n# big", runner_up="B", evidence="@team")
        body = pr.pr_body(item, "", "{}\n")
        self.assertIn("Winner: `@someone 'x' # big`", body)
        self.assertIn("Evidence: `@team`", body)
        self.assertNotIn("](javascript", pr.pr_body(proposal(source_url="javascript:alert(1)"), "", "{}\n"))

    def test_attribution_is_included_when_present(self):
        body = pr.pr_body(proposal(), "", "{}\n", attribution="Data provided by Synthetic API")
        self.assertIn("Source attribution: `Data provided by Synthetic API`", body)

    def test_private_data_is_refused(self):
        item = proposal(evidence="write to someone@example.com")
        repo = FakeRepository()
        with self.assertRaises(ValueError):
            pr.propose(repo, item)
        self.assertEqual(repo.log, [])


class TestOnePullRequestPerQuestion(unittest.TestCase):
    def setUp(self):
        self.repo = FakeRepository()

    def test_creates_the_branch_the_file_and_the_pull_request(self):
        self.assertEqual(pr.propose(self.repo, proposal()), "opened pull request #1")
        self.assertEqual(self.repo.log,
                         [("create_branch", BRANCH), ("write", BRANCH), ("open_pull", BRANCH)])
        self.assertEqual(self.repo.entry()["status"], "proposed")
        self.assertEqual(self.repo.heads["main"], "m1")  # main is never written

    def test_unchanged_evidence_does_nothing(self):
        pr.propose(self.repo, proposal())
        done = list(self.repo.log)
        for item in (proposal(), proposal(retrieved_at="2027-02-02T00:00:00+00:00")):
            self.assertIn("unchanged", pr.propose(self.repo, item))
        self.assertEqual(self.repo.log, done)
        self.assertEqual(len(self.repo.pull_list), 1)

    def test_new_evidence_updates_the_same_branch_and_pull_request(self):
        pr.propose(self.repo, proposal())
        out = pr.propose(self.repo, proposal(score="30-24", evidence="corrected"))
        self.assertEqual(out, "updated pull request #1 with new evidence")
        self.assertEqual(self.repo.entry()["score"], "30-24")
        self.assertEqual(len(self.repo.pull_list), 1)
        self.assertIn("`corrected`", self.repo.pull_list[0]["body"])
        self.assertIn("unchanged", pr.propose(self.repo, proposal(score="30-24", evidence="corrected")))

    def test_a_persons_edit_is_never_overwritten(self):
        pr.propose(self.repo, proposal())
        certified = certify({"bowl": {"status": "final", "winner": "Example State"}})
        text, blob = self.repo.read(PATH, BRANCH)
        self.repo.write(PATH, BRANCH, json.dumps(certified), blob, "Robert certifies")
        before = self.repo.read(PATH, BRANCH)
        self.assertIn("left alone", pr.propose(self.repo, proposal(score="30-24")))
        self.assertEqual(self.repo.read(PATH, BRANCH), before)

    def test_an_interrupted_update_is_completed(self):
        pr.propose(self.repo, proposal())
        old_body = self.repo.pull_list[0]["body"]
        pr.propose(self.repo, proposal(score="30-24"))
        self.repo.pull_list[0]["body"] = old_body  # the file was written, the description was not
        self.assertIn("updated pull request #1", pr.propose(self.repo, proposal(score="30-24")))

    def test_a_closed_pull_request_is_not_reopened_with_the_same_evidence(self):
        pr.propose(self.repo, proposal())
        self.repo.pull_list[0]["state"] = "closed"
        done = list(self.repo.log)
        self.assertIn("was closed", pr.propose(self.repo, proposal()))
        self.assertEqual(self.repo.log, done)

    def test_a_leftover_branch_is_neither_reset_nor_overwritten(self):
        pr.propose(self.repo, proposal())
        self.repo.pull_list[0]["state"] = "closed"
        self.repo.files["m2"], self.repo.heads["main"] = {}, "m2"
        done = list(self.repo.log)
        self.assertIn("delete the old branch", pr.propose(self.repo, proposal(score="30-24")))
        self.assertEqual(self.repo.log, done)

    def test_a_run_that_stopped_before_the_pull_request_is_finished(self):
        self.repo.create_branch(BRANCH, "m1")
        self.assertEqual(pr.propose(self.repo, proposal()), "opened pull request #1")

    def test_what_main_already_holds_is_respected(self):
        merged = pr.results_text(None, "bowl", pr.proposed_entry(proposal()))
        repo = FakeRepository(merged)
        self.assertIn("already proposed on main", pr.propose(repo, proposal()))
        final = json.dumps(certify({"bowl": {"status": "final", "winner": "Example State"}}))
        self.assertIn("already has a ruling", pr.propose(FakeRepository(final), proposal(score="30-24")))
        self.assertEqual(repo.log, [])
        self.assertEqual(pr.propose(repo, proposal(score="30-24")), "opened pull request #1")


class FakeGitHub:
    """Answers REST requests from the real client and records them."""

    def __init__(self):
        self.requests: list[tuple[str, str]] = []
        self.repo = FakeRepository()

    def __call__(self, request, timeout):
        url = urllib.parse.urlparse(request.full_url)
        path = urllib.parse.unquote(url.path).removeprefix("/repos/owner/name")
        query = dict(urllib.parse.parse_qsl(url.query))
        method, body = request.get_method(), json.loads(request.data) if request.data else None
        self.requests.append((method, path))
        answer = self.answer(method, path, query, body)
        if answer is None:
            raise urllib.error.HTTPError(request.full_url, 404, "not found", {}, None)
        return io.BytesIO(json.dumps(answer).encode())

    def answer(self, method, path, query, body):
        repo = self.repo
        if path.startswith("/git/ref/heads/"):
            sha = repo.head(path.removeprefix("/git/ref/heads/"))
            return {"object": {"sha": sha}} if sha else None
        if path == "/git/refs":
            repo.create_branch(body["ref"].removeprefix("refs/heads/"), body["sha"])
            return {}
        if path.startswith("/contents/") and method == "GET":
            text, blob = repo.read(path.removeprefix("/contents/"), query["ref"])
            return None if text is None else {"content": pr.base64.b64encode(text.encode()).decode(), "sha": blob}
        if path.startswith("/contents/"):
            repo.write(path.removeprefix("/contents/"), body["branch"],
                       pr.base64.b64decode(body["content"]).decode(), body.get("sha"), body["message"])
            return {}
        if path == "/pulls" and method == "GET":
            return repo.pulls(query["head"].split(":", 1)[1])
        if path == "/pulls":
            return {"number": repo.open_pull(body["head"], body["title"], body["body"])}
        if path.endswith("/requested_reviewers"):
            repo.request_review(int(path.split("/")[2]), body["reviewers"])
            return {}
        repo.edit_pull(int(path.rsplit("/", 1)[1]), body["title"], body["body"], state=body.get("state"))
        return {}


class TestCertifierIsAskedToReview(unittest.TestCase):
    def test_opening_and_new_evidence_ask_the_certifier_and_nothing_else_does(self):
        repo = FakeRepository()
        self.assertEqual(pr.propose(repo, proposal(), reviewers=["roobm22"]),
                         "opened pull request #1; review requested from roobm22")
        self.assertIn(("request_review", 1, ("roobm22",)), repo.log)
        count = len(repo.log)
        self.assertIn("unchanged", pr.propose(repo, proposal(), reviewers=["roobm22"]))
        self.assertEqual(len(repo.log), count)
        self.assertEqual(pr.propose(repo, proposal(score="30-24"), reviewers=["roobm22"]),
                         "updated pull request #1 with new evidence; review requested from roobm22")
        self.assertEqual(repo.log[-1], ("request_review", 1, ("roobm22",)))

    def test_without_certifiers_no_review_is_requested(self):
        repo = FakeRepository()
        self.assertEqual(pr.propose(repo, proposal()), "opened pull request #1")
        self.assertFalse(any(entry[0] == "request_review" for entry in repo.log))

    def test_a_failed_request_fails_the_run_and_names_the_pull_request(self):
        repo = FakeRepository()
        repo.review_fails = True
        with self.assertRaises(pr.ReviewNotRequested) as raised:
            pr.propose(repo, proposal(), reviewers=["roobm22"])
        self.assertEqual(str(raised.exception), "opened pull request #1, but the review request to roobm22 "
                                                "failed (HTTP 422); request it by hand")
        self.assertEqual(len(repo.pull_list), 1)

    def test_certifier_logins_come_from_certifiers_json_and_must_be_well_formed(self):
        self.assertEqual(pr.certifier_logins({"robert": {"github": "roobm22"}, "x": {"github": "@bad name"},
                                              "y": {"github": "a" * 40}, "z": {"github": " roobm22 "}}),
                         ["roobm22"])
        self.assertEqual(pr.certifier_logins(pr.certification.load_certifiers(REPO / "certifiers.json")),
                         ["roobm22"])

    def test_the_description_opens_with_what_robert_does(self):
        body = pr.pr_body(proposal(), "", "{}\n")
        self.assertTrue(body.startswith("**For Robert:** check the answer below against "
                                        "<https://example.test/league>, then [certify it]("))
        self.assertNotIn("@", body.split("\n", 1)[0])

    def test_the_real_client_may_request_reviewers_only_on_a_pull_request(self):
        github = FakeGitHub()
        repo = pr.Repository("owner/name", "token", opener=github)
        self.assertIn("review requested from roobm22", pr.propose(repo, proposal(), reviewers=["roobm22"]))
        self.assertIn(("POST", "/pulls/1/requested_reviewers"), github.requests)
        for method, path in (("POST", "/pulls/1/reviews"), ("DELETE", "/pulls/1/requested_reviewers"),
                             ("POST", "/issues/1/comments")):
            with self.assertRaises(github_api.Refused):
                repo.api.request(method, path, {})


class TestNoMergeCapability(unittest.TestCase):
    def client(self):
        self.github = FakeGitHub()
        return pr.Repository("owner/name", "token", opener=self.github)

    def test_every_path_through_a_proposal_never_merges(self):
        repo = self.client()
        pr.propose(repo, proposal())
        pr.propose(repo, proposal())
        pr.propose(repo, proposal(score="30-24"))
        self.github.repo.pull_list[0]["state"] = "closed"
        pr.propose(repo, proposal(score="30-24"))
        methods = {m for m, _ in self.github.requests}
        self.assertEqual(methods, {"GET", "POST", "PUT", "PATCH"})
        for method, path in self.github.requests:
            self.assertNotIn("merge", path.lower())
            self.assertNotEqual((method, path), ("PATCH", "/git/refs/heads/main"))

    def test_merging_and_writing_main_are_refused_before_anything_is_sent(self):
        repo = self.client()
        for method, path in (("PUT", "/pulls/1/merge"), ("POST", "/merges"), ("POST", "/merge-upstream"),
                             ("PATCH", "/git/refs/heads/main"), ("DELETE", "/git/refs/heads/results/GL99/bowl"),
                             ("POST", "/pulls/1/reviews"), ("PUT", "/contents/seasons/GL99/season.json"),
                             ("POST", "/graphql")):
            with self.subTest(path), self.assertRaises(github_api.Refused):
                repo.api.request(method, path, {})
        for call in (lambda: repo.write(PATH, "main", "{}", None, "m"), lambda: repo.create_branch("main", "m1"),
                     lambda: repo.open_pull("main", "t", "b"), lambda: repo.api.pin_issue("x")):
            with self.assertRaises(github_api.Refused):
                call()
        self.assertEqual(self.github.requests, [])

    def test_no_script_or_workflow_can_merge(self):
        merging = re.compile(r"gh\s+pr\s+(merge|review)|/pulls/[^\"']*/merge|[\"']/merges[\"']|merge-upstream"
                             r"|mergePullRequest|enablePullRequestAutoMerge|auto-?merge-action|pull_request_target"
                             r"|git\s+merge\s")
        files = [*sorted((REPO / "scripts").glob("*.py")), *sorted((REPO / "scripts").glob("*.sh")),
                 *sorted((REPO / ".github" / "workflows").glob("*.yml"))]
        self.assertGreater(len(files), 20)
        for path in files:
            self.assertIsNone(merging.search(path.read_text(encoding="utf-8")), path.name)


class TestRun(unittest.TestCase):
    def make_root(self, td: str, results=None, entry=None) -> Path:
        root = Path(td)
        season_dir = root / "seasons" / "GL99"
        season_dir.mkdir(parents=True, exist_ok=True)
        (season_dir / "season.json").write_text(json.dumps(config()), encoding="utf-8")
        (season_dir / "picks.json").write_text('{"p1": {"bowl": "SECRET-PICK"}}', encoding="utf-8")
        if results is not None:
            (season_dir / "results.json").write_text(json.dumps(results), encoding="utf-8")
        status = {"schema_version": 1, "season": "GL99", "events": {"gl99_bowl": entry or stored()}}
        (season_dir / "event_status.json").write_text(json.dumps(status), encoding="utf-8")
        return root

    def run_in(self, root, repo=None, reg=None):
        out: list[str] = []
        opened: list[str] = []
        real_open, real_io_open = builtins.open, io.open

        def spy(real):
            def wrapped(file, *args, **kwargs):
                opened.append(str(file))
                return real(file, *args, **kwargs)
            return wrapped

        with mock.patch.object(pr.sources, "load_registry", return_value=reg or registry()), \
                mock.patch("builtins.open", spy(real_open)), mock.patch("io.open", spy(real_io_open)), \
                mock.patch.dict(pr.os.environ, {"GITHUB_STEP_SUMMARY": ""}):
            code = pr.run(root, repo, log=out.append)
        self.assertFalse([f for f in opened if f.endswith("picks.json")], "picks were read")
        return code, "".join(out)

    def test_dry_run_lists_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            code, text = self.run_in(self.make_root(td))
        self.assertEqual(code, 0)
        self.assertIn("GL99 bowl: would propose", text)
        self.assertNotIn("SECRET-PICK", text)

    def test_a_run_never_reads_or_publishes_a_pick(self):
        repo = FakeRepository()
        with tempfile.TemporaryDirectory() as td:
            code, text = self.run_in(self.make_root(td), repo)
        self.assertEqual(code, 0)
        self.assertNotIn("SECRET-PICK", text + json.dumps(repo.pull_list) + json.dumps(repo.files))

    def test_held_questions_are_named_and_a_failure_is_reported(self):
        with tempfile.TemporaryDirectory() as td:
            _, text = self.run_in(self.make_root(td, entry=stored("disputed")), FakeRepository())
        self.assertIn("for a person, not proposed", text)
        broken = FakeRepository()
        broken.head = mock.Mock(side_effect=urllib.error.HTTPError("u", 403, "x", {}, None))
        with tempfile.TemporaryDirectory() as td:
            code, text = self.run_in(self.make_root(td), broken)
        self.assertEqual(code, 1)
        self.assertIn("failed: HTTP 403", text)

    def test_superseded_open_proposal_is_closed_when_provider_corrects_or_disputes(self):
        repo = FakeRepository()
        with tempfile.TemporaryDirectory() as td:
            self.run_in(self.make_root(td), repo)
            self.assertEqual(repo.pull_list[0]["state"], "open")
            # Provider later corrects/disputes the result: bot closes its unmodified PR with a warning.
            code, text = self.run_in(self.make_root(td, entry=stored("disputed")), repo)
        self.assertEqual(code, 0)
        self.assertIn("closed superseded pull request #1", text)
        self.assertEqual(repo.pull_list[0]["state"], "closed")
        self.assertTrue(repo.pull_list[0]["title"].startswith("[HOLD — SUPERSEDED] "))
        self.assertIn("Do not certify", repo.pull_list[0]["body"])

    def test_human_edited_open_proposal_is_not_closed_on_dispute(self):
        repo = FakeRepository()
        with tempfile.TemporaryDirectory() as td:
            self.run_in(self.make_root(td), repo)
            _, blob = repo.read(PATH, BRANCH)
            repo.write(PATH, BRANCH, json.dumps({"bowl": {"status": "proposed", "winner": "Hand Edit"}}),
                       blob, "Human edit")
            code, text = self.run_in(self.make_root(td, entry=stored("disputed")), repo)
        self.assertEqual(code, 0)
        self.assertIn("edited by a person", text)
        self.assertEqual(repo.pull_list[0]["state"], "open")

    def test_writing_is_refused_off_main(self):
        with mock.patch.dict(pr.os.environ, {"GITHUB_REF": "refs/heads/feature", "GITHUB_TOKEN": "t",
                                             "GITHUB_REPOSITORY": "o/r"}), \
                mock.patch.object(pr, "Repository") as made, mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(pr.main([]), 1)
        made.assert_not_called()

    def test_the_repository_data_loads(self):
        registry_, seasons = pr.load_open(REPO)  # what is reported changes with the season
        for cfg, results, status in seasons:
            pr.classify(registry_, cfg, results, status)


if __name__ == "__main__":
    unittest.main()
