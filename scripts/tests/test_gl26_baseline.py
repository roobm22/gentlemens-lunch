"""Frozen GL26 award baseline: every award, total, rank and the title (issues #5 and #6).

Run: python3 -m unittest discover -s scripts/tests -p "test_gl26_baseline.py" -v

Scores GL26 with the real scorer (`glcore.score_season`, the site-build path) and compares it
with `fixtures/gl26_award_baseline.json`: all 26 x 8 = 208 per-question awards including zeros,
the eight totals, the eight final ranks and the champion. Any single difference fails.

The baseline is read-only for tests. A normal test run never writes or regenerates it. The only
writer is the explicit command below, which refuses to overwrite an existing file without
`--overwrite` and refuses when the GL26 inputs differ from the checked-out commit:

    python3 scripts/tests/test_gl26_baseline.py --write [--overwrite]

Status: approved by Robert (commissioner) on 2026-12-12 in PR #93 (see docs/scoring-and-rules.md#frozen-award-baseline-approved-2026-12-12).
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import glcore  # noqa: E402
import public_archive_lib as pal  # noqa: E402

SEASON_ID = "GL26"
BASELINE = Path(__file__).resolve().parent / "fixtures" / "gl26_award_baseline.json"
ANCHORED_FILES = ("season.json", "picks.json", "results.json")
PROPOSED_STATUS = "proposed — awaiting maintainer approval"


def _rel(path: Path) -> str:
    return path.relative_to(glcore.ROOT).as_posix()


def file_hashes() -> dict[str, str]:
    """SHA-256 of the GL26 inputs the baseline was derived from, keyed by repository path."""
    out = {}
    for name in ANCHORED_FILES:
        path = glcore.SEASONS / SEASON_ID / name
        out[_rel(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def observed(scored: dict) -> dict:
    """The comparable record from a scored season: awards, totals, ranks, champions."""
    return {
        "players": list(scored["season"]["players"]),
        "questions": [c["id"] for c in scored["categories"]],
        "statuses": {c["id"]: c["status"] for c in scored["categories"]},
        "awards": {c["id"]: dict(c["points_awarded"]) for c in scored["categories"]},
        "totals": {r["player"]: r["points"] for r in scored["standings_current"]},
        "ranks": {r["player"]: r["rank"] for r in scored["standings_current"]},
        "champions": list(scored["champions"]),
    }


def compare(baseline: dict, obs: dict) -> list[str]:
    """Every difference between the baseline and an observed record, one line each.

    Compares each (question, player) award individually, so zeros count and one changed award
    yields exactly one line. Never prints predictions: awards, totals and ranks only."""
    diffs: list[str] = []
    if obs["players"] != baseline["players"]:
        diffs.append(f"players: baseline {baseline['players']}, scorer {obs['players']}")
    if obs["questions"] != baseline["questions"]:
        diffs.append(f"questions: baseline {baseline['questions']}, scorer {obs['questions']}")
    for qid, status in obs["statuses"].items():
        if status != "final":
            diffs.append(f"status {qid}: expected final, scorer {status}")
    questions = list(dict.fromkeys(baseline["questions"] + obs["questions"]))
    players = list(dict.fromkeys(baseline["players"] + obs["players"]))
    for qid in questions:
        for p in players:
            want = baseline["awards"].get(qid, {}).get(p)
            got = obs["awards"].get(qid, {}).get(p)
            if want != got:
                diffs.append(f"award {qid}/{p}: baseline {want}, scorer {got}")
    for key in ("totals", "ranks"):
        for p in players:
            want, got = baseline[key].get(p), obs[key].get(p)
            if want != got:
                diffs.append(f"{key[:-1]} {p}: baseline {want}, scorer {got}")
    if obs["champions"] != baseline["champions"]:
        diffs.append(f"champions: baseline {baseline['champions']}, scorer {obs['champions']}")
    return diffs


def load_baseline(path: Path = BASELINE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------------------------
# Tests (read-only)
# ---------------------------------------------------------------------------------------------

class GL26BaselineStructure(unittest.TestCase):
    def setUp(self) -> None:
        self.baseline = load_baseline()

    def test_shape_is_exactly_208_awards_and_eight_totals_and_ranks(self) -> None:
        b = self.baseline
        self.assertEqual(b["season"], SEASON_ID)
        self.assertEqual(len(b["players"]), 8)
        self.assertEqual(len(b["questions"]), 26)
        self.assertEqual(list(b["awards"]), b["questions"])
        cells = [(q, p) for q in b["questions"] for p in b["awards"][q]]
        self.assertEqual(len(cells), 208)
        for q in b["questions"]:
            self.assertEqual(list(b["awards"][q]), b["players"], q)
            for p, v in b["awards"][q].items():
                self.assertIs(type(v), int, f"{q}/{p}")
                self.assertGreaterEqual(v, 0, f"{q}/{p}")
        self.assertIn(0, {v for q in b["questions"] for v in b["awards"][q].values()})
        self.assertEqual(sorted(b["totals"]), sorted(b["players"]))
        self.assertEqual(sorted(b["ranks"]), sorted(b["players"]))

    def test_totals_are_the_sum_of_the_awards(self) -> None:
        b = self.baseline
        for p in b["players"]:
            self.assertEqual(b["totals"][p], sum(b["awards"][q][p] for q in b["questions"]), p)
        self.assertEqual(b["total_points"], sum(b["totals"].values()))

    def test_marked_approved_and_anchored(self) -> None:
        b = self.baseline
        self.assertEqual(b["status"], "approved")
        self.assertTrue(b["approval"]["approved"])
        self.assertTrue(str(b["approval"]["approved_by"] or "").startswith("Robert"))
        self.assertEqual(b["approval"]["approved_on"], "2026-12-12")
        self.assertIn("/pull/93", b["approval"]["approval_record"])
        self.assertRegex(b["anchor"]["git_commit"], r"^[0-9a-f]{40}$")
        self.assertEqual(sorted(b["anchor"]["files"]),
                         sorted(f"seasons/{SEASON_ID}/{n}" for n in ANCHORED_FILES))

    def test_public_safe_and_free_of_predictions(self) -> None:
        pal.assert_public_payload_safe(self.baseline, "gl26_award_baseline")
        text = json.dumps(self.baseline).lower()
        for key in ("\"picks\"", "\"predictions\"", "\"revealed_predictions\"", "\"detail\""):
            self.assertNotIn(key, text)

    def test_ruling_pointer_matches_the_recorded_ruling(self) -> None:
        ruling = self.baseline["title_ruling"]
        season = glcore.load_json(glcore.SEASONS / SEASON_ID / "season.json")
        history = {h["season"]: h for h in glcore.load_json(glcore.ROOT / "history.json")}
        self.assertEqual(ruling["holder"], season["defending_champion"])
        self.assertIn(ruling["date"], season["tiebreak_note"])
        self.assertEqual(self.baseline["champions"], history[SEASON_ID]["champions"])
        self.assertIn(ruling["date"], history[SEASON_ID]["note"])


class GL26BaselineComparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.baseline = load_baseline()
        cls.before = BASELINE.read_bytes()
        cls.observed = observed(glcore.score_season(SEASON_ID))

    def test_inputs_match_the_anchored_hashes(self) -> None:
        self.assertEqual(file_hashes(), self.baseline["anchor"]["files"],
                         "GL26 inputs differ from the revision the baseline is anchored to")

    def test_scorer_reproduces_every_award_total_rank_and_the_title(self) -> None:
        diffs = compare(self.baseline, self.observed)
        self.assertEqual(diffs, [], "GL26 differs from the frozen baseline:\n" + "\n".join(diffs))

    def test_a_single_changed_expectation_fails(self) -> None:
        b = self.baseline
        q0, p0 = b["questions"][0], b["players"][0]
        zero = next((q, p) for q in b["questions"] for p in b["players"] if b["awards"][q][p] == 0)
        mutations = {
            "award": lambda m: m["awards"][q0].__setitem__(p0, m["awards"][q0][p0] + 1),
            "zero award": lambda m: m["awards"][zero[0]].__setitem__(zero[1], 1),
            "total": lambda m: m["totals"].__setitem__(p0, m["totals"][p0] - 1),
            "rank": lambda m: m["ranks"].__setitem__("pablo", 1),
            "champion": lambda m: m.__setitem__("champions", ["pablo"]),
        }
        for label, mutate in mutations.items():
            with self.subTest(label):
                m = copy.deepcopy(b)
                mutate(m)
                self.assertEqual(len(compare(m, self.observed)), 1, label)

    def test_a_single_changed_scorer_award_fails(self) -> None:
        obs = copy.deepcopy(self.observed)
        q, p = self.baseline["questions"][-1], self.baseline["players"][-1]
        obs["awards"][q][p] += 1
        self.assertEqual(compare(self.baseline, obs), [
            f"award {q}/{p}: baseline {self.baseline['awards'][q][p]}, scorer {obs['awards'][q][p]}"])

    def test_test_run_never_writes_the_baseline(self) -> None:
        with self.assertRaises(FileExistsError):
            write_baseline(BASELINE, overwrite=False)
        self.assertEqual(BASELINE.read_bytes(), self.before)


# ---------------------------------------------------------------------------------------------
# Explicit generation (never called by a test run except to prove it refuses)
# ---------------------------------------------------------------------------------------------

def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=glcore.ROOT, check=True,
                          capture_output=True, text=True).stdout.strip()


def build_baseline() -> dict:
    commit = _git("rev-parse", "HEAD")
    hashes = file_hashes()
    for rel, digest in hashes.items():
        committed = subprocess.run(["git", "show", f"{commit}:{rel}"], cwd=glcore.ROOT,
                                   check=True, capture_output=True).stdout
        if hashlib.sha256(committed).hexdigest() != digest:
            raise SystemExit(f"{rel} differs from {commit}; commit or discard it first")
    d = glcore.SEASONS / SEASON_ID
    season = glcore.load_json(d / "season.json")
    scored = glcore.score_season_data(season, glcore.load_json(d / "picks.json", {}),
                                      glcore.load_json(d / "results.json", {}), None)
    obs = observed(scored)
    if set(obs["statuses"].values()) != {"final"}:
        raise SystemExit("GL26 has a non-final question; refusing to freeze")
    tb = scored["tiebreak"] or {}
    return {
        "schema": "gl-award-baseline/1",
        "season": SEASON_ID,
        "status": PROPOSED_STATUS,
        "approval": {"approved": False, "approved_by": None, "approved_on": None,
                     "approval_record": None},
        "anchor": {"git_commit": commit, "files": hashes},
        "derivation": ("Scored by glcore.score_season_data from the anchored season, picks and "
                       "results files (prices not used: all 26 questions are final). Cross-checked "
                       "against site/data/GL26.json and archive/final-snapshots/GL26.json."),
        "players": obs["players"],
        "questions": obs["questions"],
        "awards": obs["awards"],
        "totals": obs["totals"],
        "total_points": sum(obs["totals"].values()),
        "ranks": obs["ranks"],
        "champions": obs["champions"],
        "title_ruling": {
            "rule": tb.get("rule"), "holder": tb.get("holder"), "tied": tb.get("tied"),
            "points": tb.get("points"), "date": "2026-11-28",
            "recorded_in": [f"seasons/{SEASON_ID}/season.json#tiebreak_note",
                            f"history.json#{SEASON_ID}"],
        },
        "not_covered": ("Molina reconciliation (#5 criterion 2): Bitcoin observation instant, "
                        "ranking tie allocation and title rule need evidence approved for review."),
    }


def write_baseline(path: Path = BASELINE, overwrite: bool = False) -> Path:
    if path.exists() and not overwrite:
        raise FileExistsError(f"{_rel(path)} exists; pass --overwrite only with maintainer approval")
    payload = build_baseline()
    pal.assert_public_payload_safe(payload, "gl26_award_baseline")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(glcore.json_text(payload), encoding="utf-8")
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="generate the baseline file")
    parser.add_argument("--overwrite", action="store_true", help="replace an existing baseline")
    args, rest = parser.parse_known_args()
    if args.write:
        print("wrote", _rel(write_baseline(BASELINE, overwrite=args.overwrite)))
    else:
        unittest.main(argv=[sys.argv[0], *rest])
