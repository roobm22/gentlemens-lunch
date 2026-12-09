"""Input data contract (#10): the checked-in data validates, and malformed synthetic data fails with
file paths and IDs only, never a pick or result value.

Run: python3 -m unittest discover -s scripts/tests -p "test_validate_inputs.py" -v
"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import glcore  # noqa: E402
import validate_inputs as vi  # noqa: E402

SECRET = "SECRET-PICK-7731"  # must never appear in a message


def _repo() -> dict[str, object]:
    """A small, valid synthetic repository: one final season and one revealed season."""
    final = {
        "id": "GL98", "year": 2098, "title": "Synthetic final", "status": "final",
        "players": ["al", "bo"],
        "categories": [
            {"id": "cup", "name": "Cup", "type": "winner_runnerup", "points": [5, 3]},
            {"id": "flip", "name": "Flip", "type": "exact", "points": 1, "choices": ["Heads", "Tails"]},
            {"id": "oil", "name": "Oil", "type": "closest", "unit": "usd", "points": [5, 3, 1]},
            {"id": "opening", "name": "Opening", "type": "closest", "unit": "date", "points": [5, 3, 1]},
            {"id": "caps", "name": "Caps", "type": "ranking", "points": [5, 3, 1], "items": ["AA", "BB", "CC"]},
            {"id": "gone", "name": "Gone", "type": "closest", "unit": "usd", "points": [5, 3, 1]},
        ],
    }
    picks = {
        "al": {"cup": SECRET, "flip": "Heads", "oil": 80, "opening": "2098-03-26", "caps": "AA, BB, CC", "gone": 1},
        "bo": {"cup": "Bo Team", "flip": "Tails", "oil": "$70", "opening": None, "caps": ["CC", "BB", "AA"],
               "gone": 2},
    }
    results = {
        "cup": {"status": "final", "winner": "Al Team", "runner_up": ["Bo Team", "Cy Team"],
                "date": "2098-06-01", "source": "synthetic"},
        "flip": {"status": "final", "answer": "Heads", "date": "2098-01-01", "source": "synthetic"},
        "oil": {"status": "final", "value": 75.5, "date": "2098-12-01", "source": "synthetic"},
        "opening": {"status": "final", "value": "2098-03-27", "date": "2098-03-27", "source": "synthetic"},
        "caps": {"status": "final", "order": ["BB", "AA", "CC"], "date": "2098-12-01", "source": "synthetic"},
        "gone": {"status": "cancelled", "note": "synthetic", "date": "2098-05-01", "source": "synthetic"},
    }
    live = copy.deepcopy(final)
    live.update(id="GL99", year=2099, title="Synthetic live", status="revealed")
    return {
        "players.json": {"_note": "synthetic", "al": {"name": "Al"}, "bo": {"name": "Bo"}},
        "history.json": [{"season": "GL98", "champions": ["al"], "points": 12, "note": "synthetic"}],
        "seasons/index.json": {"active": "GL99", "seasons": ["GL99", "GL98"]},
        "seasons/GL98/season.json": final,
        "seasons/GL98/picks.json": picks,
        "seasons/GL98/results.json": results,
        "seasons/GL98/prices.json": {"latest": {"CL=F": 75.5}, "as_of": "2098-12-01T00:00:00Z"},
        "seasons/GL99/season.json": live,
        "seasons/GL99/picks.json": copy.deepcopy(picks),
        "site/data/index.json": {"active": "GL99"},
        "site/data/GL98.json": {"season": {"id": "GL98"}},
    }


class ContractTests(unittest.TestCase):
    def run_on(self, files: dict[str, object], raw: dict[str, str] | None = None) -> list[str]:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for rel, data in files.items():
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(data), encoding="utf-8")
            for rel, text in (raw or {}).items():
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(text, encoding="utf-8")
            errors = vi.validate(root)
        for message in errors:
            self.assertNotIn(SECRET, message)
        return errors

    def assertFails(self, errors: list[str], *fragments: str) -> None:
        self.assertTrue(errors, "expected a contract error")
        joined = "\n".join(errors)
        for fragment in fragments:
            self.assertIn(fragment, joined)

    def test_checked_in_repository_satisfies_the_contract(self):
        self.assertEqual(vi.validate(glcore.ROOT), [])

    def test_synthetic_repository_is_valid(self):
        self.assertEqual(self.run_on(_repo()), [])

    # ---------------------------------------------------------------- strict JSON
    def test_non_standard_json_and_duplicate_keys_fail(self):
        repo = _repo()
        errors = self.run_on(repo, raw={"seasons/GL98/results.json": '{"oil": {"status": "final", "value": NaN}}'})
        self.assertFails(errors, "seasons/GL98/results.json", "NaN")
        dup = '{"al": {"cup": "%s"}, "al": {"cup": "%s"}, "bo": {}}' % (SECRET, SECRET)
        self.assertFails(self.run_on(repo, raw={"seasons/GL99/picks.json": dup}),
                         "seasons/GL99/picks.json", "duplicate key 'al'")
        self.assertFails(self.run_on(repo, raw={"site/data/GL98.json": '{"x": Infinity}'}),
                         "site/data/GL98.json", "Infinity")

    def test_overflowing_number_is_non_finite(self):
        errors = self.run_on(_repo(), raw={"seasons/GL99/picks.json":
                                           '{"al": {"oil": 1e999}, "bo": {"oil": 1}}'})
        self.assertFails(errors, "seasons/GL99/picks.json", "al.oil", "not a finite number")

    # ---------------------------------------------------------------- index, roster, history
    def test_index_references(self):
        repo = _repo()
        repo["seasons/index.json"] = {"active": "GL97", "seasons": ["GL99", "GL98", "GL98"]}
        self.assertFails(self.run_on(repo), "active season 'GL97'", "'GL98' is listed twice")
        repo = _repo()
        repo["seasons/GL97/season.json"] = {**repo["seasons/GL98/season.json"], "id": "GL97"}
        self.assertFails(self.run_on(repo), "seasons/GL97/season.json", "not listed in seasons/index.json")

    def test_roster_and_history_references(self):
        repo = _repo()
        repo["seasons/GL98/season.json"]["players"] = ["al", "bo", "zed", "al"]
        repo["history.json"] = [{"season": "GL98", "champions": ["zed"], "points": 12},
                                {"season": "GL98", "champions": ["al"], "points": 3},
                                {"season": "GL97", "champions": ["al"], "points": None}]
        self.assertFails(self.run_on(repo), "unknown player 'zed'", "player 'al' is listed twice",
                         "history.json", "season 'GL98' is listed twice", "GL97: 'points' must be a whole number")
        # The one documented exception: GL16's winning total was never recovered.
        repo = _repo()
        repo["history.json"].append({"season": "GL16", "champions": ["al"], "points": None})
        self.assertEqual(self.run_on(repo), [])

    # ---------------------------------------------------------------- season definitions
    def test_season_and_category_enums_and_ids(self):
        repo = _repo()
        season = repo["seasons/GL98/season.json"]
        season["status"] = "finished"
        season["categories"][1]["id"] = "cup"
        season["categories"][2]["type"] = "nearest"
        season["categories"][3]["unit"] = "days"
        season["categories"][4]["items"] = ["AA", "aa"]
        season["categories"][5]["points"] = [5, "3", True]
        self.assertFails(self.run_on(repo), "seasons/GL98/season.json", "status 'finished'",
                         "category 'cup' is listed twice", "type 'nearest'", "unit 'days'",
                         "caps: items", "gone: points")

    def test_season_id_must_match_its_folder(self):
        repo = _repo()
        repo["seasons/GL98/season.json"]["id"] = "GL97"
        self.assertFails(self.run_on(repo), "seasons/GL98/season.json", "id 'GL97' does not match")

    # ---------------------------------------------------------------- picks
    def test_pick_structure(self):
        repo = _repo()
        picks = repo["seasons/GL99/picks.json"]
        picks["zed"] = {"cup": SECRET}
        picks["al"]["nope"] = SECRET
        picks["al"]["flip"] = True
        picks["al"]["oil"] = [SECRET]
        del picks["bo"]
        self.assertFails(self.run_on(repo), "seasons/GL99/picks.json", "unknown player 'zed'",
                         "al: unknown category 'nope'", "al.flip: a boolean", "al.oil: a list",
                         "no picks for player 'bo'")

    def test_original_picks_that_merely_score_nothing_are_accepted(self):
        repo = _repo()
        picks = repo["seasons/GL99/picks.json"]
        picks["al"].update(caps="AA, BB", oil="about eighty", opening="2099-03-26 noon")
        picks["bo"]["cup"] = None
        self.assertEqual(self.run_on(repo), [])

    def test_lifecycle_file_presence_and_privacy(self):
        repo = _repo()
        del repo["seasons/GL99/picks.json"]
        self.assertFails(self.run_on(repo), "seasons/GL99/picks.json: file is missing for a revealed season")
        repo = _repo()
        repo["seasons/GL99/season.json"]["status"] = "picks_open"
        self.assertFails(self.run_on(repo), "seasons/GL99/picks.json: holds predictions before the reveal")
        repo["seasons/GL99/picks.json"] = {"al": {}, "bo": {"cup": ""}}
        self.assertEqual(self.run_on(repo), [])
        repo = _repo()
        del repo["seasons/GL98/results.json"]
        self.assertFails(self.run_on(repo), "seasons/GL98/results.json: file is missing for a final season")

    # ---------------------------------------------------------------- results
    def test_result_references_and_enums(self):
        repo = _repo()
        results = repo["seasons/GL98/results.json"]
        results["nope"] = {"status": "final"}
        results["flip"]["status"] = "done"
        self.assertFails(self.run_on(repo), "seasons/GL98/results.json", "unknown category 'nope'",
                         "flip: status 'done'")

    def test_final_results_need_their_outcome_fields(self):
        repo = _repo()
        results = repo["seasons/GL98/results.json"]
        del results["cup"]["runner_up"]
        results["flip"]["answer"] = ""
        results["oil"]["value"] = SECRET
        results["opening"]["value"] = "2098-02-30"
        results["caps"]["order"] = ["AA", "BB", "DD"]
        del results["gone"]["source"]
        results["cup"]["date"] = "soon"
        errors = self.run_on(repo)
        self.assertFails(errors, "cup: final result needs 'runner_up'", "flip: final result needs 'answer'",
                         "oil: value is not a valid usd", "opening: value is not a valid date",
                         "caps: order must list exactly the category's items", "gone: needs 'source'",
                         "cup: date is not a valid date")

    def test_final_season_needs_every_category_settled(self):
        repo = _repo()
        del repo["seasons/GL98/results.json"]["caps"]
        repo["seasons/GL98/results.json"]["oil"]["status"] = "proposed"
        self.assertFails(self.run_on(repo), "final season has no official result for 'caps'",
                         "final season has no official result for 'oil'")

    def test_live_season_may_have_pending_and_proposed_results(self):
        repo = _repo()
        repo["seasons/GL99/results.json"] = {"oil": {"status": "proposed", "value": 75},
                                             "flip": {"status": "live", "answer": "Heads"}}
        self.assertEqual(self.run_on(repo), [])

    def test_command_line_prints_messages_and_fails(self):
        repo = _repo()
        repo["seasons/GL98/season.json"]["status"] = "finished"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for rel, data in repo.items():
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(json.dumps(data), encoding="utf-8")
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(vi.main(["--root", str(root)]), 1)
            self.assertIn("seasons/GL98/season.json: status 'finished'", err.getvalue())
            self.assertIn("1 problem(s)", out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(vi.main(["--root", str(glcore.ROOT)]), 0)
        self.assertIn("Input contract v1: OK", out.getvalue())


if __name__ == "__main__":
    unittest.main()
