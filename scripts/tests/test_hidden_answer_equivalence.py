"""Hidden answers cannot change public static output (issue #3).

Two runs use the same synthetic roster and questions with two different synthetic
answer sets, held in a disposable SQLite D1 while the season is locked. Every
public step must produce identical results in both runs: the public D1 export
refusal, the reveal refusal, the site build refusal when picks are committed early,
the complete site/ tree, the artifact check and the weekly snapshot. The build
clock is fixed so `generated_at` stamps compare exactly. Nothing reads production
data or writes the real site/ or seasons/.

  python3 -m unittest discover -s scripts/tests -p "test_hidden_answer_equivalence.py" -v
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import test_publication_gate as gate  # noqa: E402  (also puts scripts/ on sys.path)
import build as site_build  # noqa: E402
import check_publication  # noqa: E402
import publish_reveal  # noqa: E402
import weekly_snapshot  # noqa: E402
import shutil
from publication import PrivacyViolationError  # noqa: E402
from test_phase5_scoring_and_history import (  # noqa: E402
    WORKER_DIR,
    _copy_minimal_repo,
    _create_migrated_sqlite,
    _run_worker_node,
)

NOW = gate.NOW

# Same contestants and questions in both sets; only the values differ. Synthetic values only.
ANSWER_SETS = {
    "A": {
        "jack": {"cfp": {"kind": "text", "value": "Synthetic Alpha State"},
                 "sp500": {"kind": "number", "value": 13579},
                 "mag7": {"kind": "ranking", "order": ["TSLA", "META", "AMZN", "GOOG", "MSFT", "AAPL", "NVDA"]},
                 "scotus": {"kind": "text", "value": "Yes"}},
        "tony": {"cfp": {"kind": "text", "value": "Synthetic Gamma Tech"},
                 "sp500": {"kind": "number", "value": 24681}},
    },
    "B": {
        "jack": {"cfp": {"kind": "text", "value": "Synthetic Beta College"},
                 "sp500": {"kind": "number", "value": 97531},
                 "mag7": {"kind": "ranking", "order": ["META", "TSLA", "GOOG", "AMZN", "AAPL", "MSFT", "NVDA"]},
                 "scotus": {"kind": "text", "value": "No"}},
        "tony": {"cfp": {"kind": "text", "value": "Synthetic Delta Poly"},
                 "sp500": {"kind": "number", "value": 86429}},
    },
}
MARKERS = {name: [v for answers in s.values() for a in answers.values()
                  for v in ([str(a["value"])] if "value" in a and a["value"] not in ("Yes", "No")
                            else [",".join(a.get("order", []))] if "order" in a else [])]
           for name, s in ANSWER_SETS.items()}


AS_OF = re.compile(r"as of '\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z'")


class _FixedDatetime(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW if tz is None else NOW.astimezone(tz)


# build.py reads the clock through its own `dt` name; only that module sees the fixed clock.
_FIXED_DT = types.SimpleNamespace(**{k: getattr(dt, k) for k in dir(dt) if not k.startswith("_")})
_FIXED_DT.datetime = _FixedDatetime


def _build(root: Path) -> None:
    with patch.object(site_build, "dt", _FIXED_DT):
        gate._build(root)


def _tree(directory: Path) -> dict[str, bytes]:
    return {p.relative_to(directory).as_posix(): p.read_bytes()
            for p in sorted(directory.rglob("*")) if p.is_file()}


def _run(answers: dict, td: Path) -> dict:
    """Seed one hidden answer set and record every public output and refusal."""
    root = _copy_minimal_repo(td / "work")
    private = td / "private"  # stands in for a directory outside the checkout
    private.mkdir()
    sdir = root / "seasons" / "GL27"
    season = json.loads((sdir / "season.json").read_text(encoding="utf-8"))
    season.update(status="locked", picks_close=gate.PAST_CLOSE)
    (sdir / "season.json").write_text(json.dumps(season, indent=2), encoding="utf-8")

    db = td / "synthetic.sqlite"
    _create_migrated_sqlite(db)
    _run_worker_node("import-roster.mjs", [
        "--sqlite", str(db), "--competition", "GL27", "--season-source", "GL27",
        "--file", str(WORKER_DIR / "test" / "fixtures" / "synthetic-gl27-roster.json"),
        "--title", "Gentlemen's Lunch 2027", "--ensure-competition", "--apply",
    ])
    conn = sqlite3.connect(db)
    conn.execute("UPDATE competitions SET exclusive_cutoff_at = '2026-11-01T05:00:00.000Z', "
                 "opens_at = '2026-10-01T00:00:00.000Z' WHERE id = 'GL27'")
    conn.commit()
    conn.close()
    with patch.object(gate, "SYNTH_ANSWERS", answers):
        gate._seed_predictions(db, "GL27")
    gate._set_lifecycle(db, "locked", None)
    out: dict = {}

    # 1. The public export refuses and writes nothing.
    refused = gate._export(db, private / "public.json", expect_ok=False)
    # The export stamps its refusal with the wall clock; only that instant is normalized.
    stderr, stamped = AS_OF.subn("as of '<now>'", refused.stderr.replace(str(td), "<tmp>"))
    out["public_export"] = (refused.returncode, refused.stdout, stderr, stamped)
    out["public_export_written"] = (private / "public.json").exists()

    # 2. A private provisional export exists (it differs between runs) but cannot be revealed.
    gate._export(db, private / "provisional.json", mode="private-provisional")
    provisional = json.loads((private / "provisional.json").read_text(encoding="utf-8"))
    out["_private_effective"] = provisional.get("effective_set_sha256") or json.dumps(provisional, sort_keys=True)
    try:
        publish_reveal.prepare_reveal(root, "GL27", provisional, "Synthetic Commissioner",
                                      dt.datetime(2026, 11, 2, tzinfo=dt.timezone.utc), NOW)
        out["reveal"] = "accepted"
    except (publish_reveal.RevealError, PrivacyViolationError) as exc:
        out["reveal"] = (type(exc).__name__, str(exc))

    # 3. Picks committed before the reveal stop the build and leave site/ untouched.
    before = _tree(root / "site")
    picks = {pid: {qid: a.get("value", a.get("order")) for qid, a in qa.items()} for pid, qa in answers.items()}
    (sdir / "picks.json").write_text(json.dumps(picks), encoding="utf-8")
    try:
        _build(root)
        out["early_build"] = "built"
    except PrivacyViolationError as exc:
        out["early_build"] = str(exc)
    out["early_build_site_unchanged"] = _tree(root / "site") == before
    (sdir / "picks.json").unlink()

    # 4. The locked-season build, its artifact check and the weekly snapshot.
    _build(root)
    out["site"] = _tree(root / "site")
    check = check_publication.run(root / "site", root, check_repo=False)
    out["check"] = json.loads(json.dumps(check, default=str).replace(str(td), "<tmp>"))
    snap = weekly_snapshot.run_weekly_snapshot(
        season_arg=None, period_date_arg="2026-12-06", provenance="manual", root=root,
        out_root=td / "weekly", health_path=td / "health.json", now=NOW)
    out["snapshot_picks_revealed"] = snap.get("picks_revealed")
    out["weekly"] = _tree(td / "weekly")
    return out


@unittest.skipUnless(shutil.which("sqlite3") and shutil.which("node"),
                     "needs the sqlite3 and node programs (CI has both; many Windows machines lack sqlite3)")
class TestHiddenAnswerEquivalence(unittest.TestCase):
    def test_two_hidden_answer_sets_produce_identical_public_output(self):
        results = {}
        for name, answers in ANSWER_SETS.items():
            with tempfile.TemporaryDirectory() as td:
                results[name] = _run(answers, Path(td))
        a, b = results["A"], results["B"]

        # The seeded D1 data really differs, so equality below is not vacuous.
        self.assertNotEqual(a.pop("_private_effective"), b.pop("_private_effective"))

        # Every public step fails closed.
        self.assertNotEqual(a["public_export"][0], 0)
        self.assertIn("PREDICTIONS_HIDDEN", a["public_export"][2])
        self.assertEqual(a["public_export"][3], 1)
        self.assertFalse(a["public_export_written"])
        self.assertIsInstance(a["reveal"], tuple)
        self.assertIn("PRIVACY_VIOLATION", a["early_build"])
        self.assertTrue(a["early_build_site_unchanged"])
        self.assertTrue(a["check"]["ok"], a["check"])
        self.assertFalse(a["snapshot_picks_revealed"])
        # generated_at comes from the fixed build clock, so stamps compare exactly.
        stamp = NOW.isoformat(timespec="minutes")
        for name in ("data/GL27.json", "data/index.json"):
            self.assertEqual(json.loads(a["site"][name])["generated_at"], stamp, name)
        self.assertTrue(a["weekly"])

        # Identical results, and identical bytes for every public file.
        self.assertEqual(sorted(a), sorted(b))
        self.assertEqual(sorted(a["site"]), sorted(b["site"]))
        for path in a["site"]:
            self.assertEqual(a["site"][path], b["site"][path], f"site/{path} differs")
        self.assertEqual(sorted(a["weekly"]), sorted(b["weekly"]))
        for path in a["weekly"]:
            self.assertEqual(a["weekly"][path], b["weekly"][path], f"weekly/{path} differs")
        for key in a:
            self.assertEqual(a[key], b[key], key)

        # And no hidden value appears anywhere in public output or a refusal message.
        for name, result in results.items():
            blob = b"".join([*result["site"].values(), *result["weekly"].values()]).decode("utf-8", "replace")
            blob += json.dumps({k: v for k, v in result.items() if k not in ("site", "weekly")}, default=str)
            for marker in MARKERS[name]:
                self.assertNotIn(marker, blob, f"{name}: {marker}")


if __name__ == "__main__":
    unittest.main()
