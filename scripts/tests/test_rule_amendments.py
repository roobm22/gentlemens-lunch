"""rule_amendments as a validated change record, and the intake freeze (issue #7).

Synthetic seasons only, except the committed GL27 season.json, read to prove its
grandfathered entry still passes unchanged. No pick data is read.

  python3 -m unittest discover -s scripts/tests -p "test_rule_amendments.py" -v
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
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import glcore
import rule_config

REPO_ROOT = SCRIPTS_DIR.parent
CLOSE = "2027-01-01T05:00:00Z"
SECRET = "Synthetic secret value"  # must never appear in a message


def _season(status: str = "locked", **overrides):
    season = {
        "id": "GLX", "status": status, "picks_close": CLOSE,
        "players": ["alpha", "beta"],
        "categories": [
            {"id": "oil", "type": "closest", "question": "Synthetic oil?", "unit": "usd",
             "settles": "Synthetic settlement"},
            {"id": "cup", "type": "winner_runnerup", "question": "Synthetic cup?",
             "settles": "Synthetic cup rule"},
        ],
    }
    season.update(overrides)
    return season


def _amendment(**overrides):
    entry = {"question_id": "oil", "field": "settles", "approved_by": "Synthetic Commissioner",
             "approved_at": "2027-01-02T00:00:00Z", "reason": "Synthetic clarification",
             "impact": "Synthetic: oil settlement only; no other question",
             "season_value": SECRET, "d1_value": "Synthetic settlement"}
    entry.update(overrides)
    return {k: v for k, v in entry.items() if v is not ...}


def _problems(season, entry):
    return rule_config.amendment_problems(season, 0, entry)


class TestAmendmentFields(unittest.TestCase):
    def test_valid_entry_has_no_problems(self):
        self.assertEqual(_problems(_season(), _amendment()), [])
        self.assertEqual(_problems(_season(), _amendment(approved_at="2027-01-02T00:00:00+00:00")), [])

    def test_season_level_marker(self):
        for field in ("players", "picks_close"):
            self.assertEqual(_problems(_season(), _amendment(question_id="*", field=field)), [])
        self.assertTrue(_problems(_season(), _amendment(question_id="*", field="settles")))

    def test_id_amendment_may_name_a_question_only_in_d1(self):
        self.assertEqual(_problems(_season(), _amendment(question_id="d1_only", field="id",
                                                         season_value="missing", d1_value="present")), [])

    def test_each_missing_field_fails(self):
        for key in rule_config.AMENDMENT_KEYS:
            with self.subTest(key=key):
                problems = _problems(_season(), _amendment(**{key: ...}))
                self.assertTrue(problems, key)
                self.assertTrue(all(p.startswith("seasons/GLX/season.json rule_amendments[0] (") for p in problems))

    def test_invalid_values_fail(self):
        cases = {
            "unknown question": dict(question_id="nope"),
            "unknown field": dict(field="colour"),
            "blank approver": dict(approved_by="  "),
            "blank reason": dict(reason=""),
            "blank impact": dict(impact=" "),
            "non-string impact": dict(impact=["oil"]),
            "naive approved_at": dict(approved_at="2027-01-02T00:00:00"),
            "non-UTC approved_at": dict(approved_at="2027-01-02T00:00:00-05:00"),
            "date-only approved_at": dict(approved_at="2027-01-02"),
            "garbage approved_at": dict(approved_at="soon"),
            "no change": dict(season_value="same", d1_value="same"),
            "non-string question": dict(question_id=["oil"]),
            "non-string approved_at": dict(approved_at=20270102),
        }
        for name, overrides in cases.items():
            with self.subTest(name):
                self.assertTrue(_problems(_season(), _amendment(**overrides)), name)

    def test_messages_name_season_question_field_never_values(self):
        problems = _problems(_season(), _amendment(impact="", approved_by=""))
        self.assertEqual(len(problems), 2)
        for p in problems:
            self.assertIn("seasons/GLX/season.json rule_amendments[0] (oil.settles)", p)
            self.assertNotIn(SECRET, p)
            self.assertNotIn("Synthetic settlement", p)

    def test_non_object_and_non_list(self):
        self.assertTrue(_problems(_season(), "oil"))
        self.assertTrue(rule_config.validate_amendments(_season(rule_amendments={"oil": 1}))[1])


class TestIntakeFreeze(unittest.TestCase):
    def test_no_amendment_while_intake_is_open_or_not_yet_closed(self):
        for status in ("planning", "draft", "picks_open", "open"):
            with self.subTest(status):
                problems = _problems(_season(status), _amendment())
                self.assertTrue(any("frozen until intake closes" in p for p in problems), problems)

    def test_approval_must_not_precede_the_close(self):
        problems = _problems(_season(), _amendment(approved_at="2027-01-01T04:59:59Z"))
        self.assertTrue(any("precedes picks_close" in p for p in problems), problems)
        self.assertEqual(_problems(_season(), _amendment(approved_at=CLOSE)), [])
        # picks_close with an offset is compared as an instant.
        self.assertEqual(_problems(_season(picks_close="2027-01-01T00:00:00-05:00"),
                                   _amendment(approved_at=CLOSE)), [])

    def test_close_must_be_exact(self):
        for close in ("2027-01-01", None):
            with self.subTest(close=close):
                problems = _problems(_season(picks_close=close), _amendment())
                self.assertTrue(any("no exact picks_close" in p for p in problems), problems)

    def test_amended_drift_is_refused_during_intake(self):
        d1 = [{"questionId": c["id"], "prompt": c["question"], "questionType": c["type"], "questionCutoffAt": None,
               "config": {k: c[k] for k in ("unit", "settles") if k in c}} for c in _season()["categories"]]
        season = _season("open", rule_amendments=[_amendment()])
        season["categories"][0]["settles"] = SECRET
        result = rule_config.compare(season, d1)
        self.assertEqual([(d["question_id"], d["field"]) for d in result["drift"]], [("oil", "settles")])
        with self.assertRaises(rule_config.RuleDriftError) as ctx:
            rule_config.assert_no_drift(season, d1)
        self.assertIn("rule_amendments[0] (oil.settles)", str(ctx.exception))
        self.assertNotIn(SECRET, str(ctx.exception))
        # Once intake is closed the same record authorizes exactly that drift.
        season["status"] = "locked"
        result = rule_config.assert_no_drift(season, d1)
        self.assertEqual((result["drift"], result["invalid_amendments"]), ([], []))
        self.assertEqual(result["amended"][0]["question_id"], "oil")


class TestGrandfathered(unittest.TestCase):
    def setUp(self):
        self.gl27 = json.loads((REPO_ROOT / "seasons" / "GL27" / "season.json").read_text(encoding="utf-8"))
        self.entry = next(a for a in self.gl27["rule_amendments"] if a["question_id"] == "ryder_cup")

    def test_approved_gl27_entry_passes_unchanged(self):
        self.assertNotIn("impact", self.entry)  # the approved record is not rewritten
        valid, problems = rule_config.validate_amendments(self.gl27)
        self.assertEqual(problems, [])
        self.assertEqual(valid, self.gl27["rule_amendments"])

    def test_exemption_is_narrow(self):
        later = copy.deepcopy(self.gl27)
        later["rule_amendments"][0]["approved_at"] = "2026-12-10T00:00:00Z"
        self.assertTrue(any("impact is required" in p for p in rule_config.validate_amendments(later)[1]))
        elsewhere = copy.deepcopy(self.gl27)
        elsewhere["id"] = "GLX"
        self.assertTrue(rule_config.validate_amendments(elsewhere)[1])
        # A synthetic fixture copied from GL27 (as the Phase 5 bridge test once did) gets
        # no exemption: both the impact and the after-close rules apply to it.
        synthetic = copy.deepcopy(self.gl27)
        synthetic["id"] = "SYNTH-GL27"
        problems = rule_config.validate_amendments(synthetic)[1]
        self.assertTrue(any("impact is required" in p for p in problems))
        self.assertTrue(any("approved_at precedes picks_close" in p for p in problems))
        # The Bitcoin ruling is exempt from "impact" only: moved before the close, it fails.
        early = copy.deepcopy(self.gl27)
        btc = next(a for a in early["rule_amendments"] if a["question_id"] == "bitcoin")
        btc["approved_at"] = "2026-12-01T00:00:00Z"
        self.assertTrue(any("(bitcoin.settles): impact is required" in p
                            for p in rule_config.validate_amendments(early)[1]))
        # The exemption is bound to the approved record: changed values, approver or reason
        # under the same key lose it, and so does a duplicate of the approved entry.
        for qid in ("ryder_cup", "bitcoin"):
            for field, value in (("season_value", "Synthetic replacement settlement"),
                                 ("d1_value", "Synthetic replacement prior text"),
                                 ("approved_by", "Synthetic Approver"),
                                 ("reason", "Synthetic replacement reason")):
                changed = copy.deepcopy(self.gl27)
                next(a for a in changed["rule_amendments"] if a["question_id"] == qid)[field] = value
                problems = rule_config.validate_amendments(changed)[1]
                self.assertTrue(any(f"({qid}.settles): impact is required" in p for p in problems),
                                (qid, field))
            dup = copy.deepcopy(self.gl27)
            dup["rule_amendments"].append(copy.deepcopy(
                next(a for a in dup["rule_amendments"] if a["question_id"] == qid)))
            valid, problems = rule_config.validate_amendments(dup)
            self.assertTrue(any(f"({qid}.settles): impact is required" in p for p in problems), qid)
            self.assertFalse(any(a["question_id"] == qid for a in valid), qid)
        # Adding "impact" later keeps the fingerprint, so a maintainer may still add it.
        with_impact = copy.deepcopy(self.gl27)
        for a in with_impact["rule_amendments"]:
            a["impact"] = "Synthetic impact note"
        self.assertEqual(rule_config.validate_amendments(with_impact)[1], [])
        blank_reason = copy.deepcopy(self.gl27)
        blank_reason["rule_amendments"][0]["reason"] = ""
        self.assertTrue(any("reason is required" in p for p in rule_config.validate_amendments(blank_reason)[1]))


class TestOfflineCheck(unittest.TestCase):
    def test_check_fails_on_a_malformed_entry_and_passes_the_repository(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self._run_checks()
        self.assertIn("rule_amendments[0] (oil.settles): impact is required", err.getvalue())
        self.assertNotIn(SECRET, out.getvalue() + err.getvalue())

    def _run_checks(self):
        self.assertEqual(rule_config.main(["--check"]), 0)
        with tempfile.TemporaryDirectory() as td:
            seasons = Path(td) / "seasons"
            (seasons / "GLX").mkdir(parents=True)
            (seasons / "GLX" / "season.json").write_text(
                json.dumps(_season(rule_amendments=[_amendment(impact=...)])), encoding="utf-8")
            with patch.object(glcore, "SEASONS", seasons), patch.object(glcore, "ROOT", Path(td)):
                self.assertEqual(rule_config.main(["--check"]), 1)
                (seasons / "GLX" / "season.json").write_text(
                    json.dumps(_season(rule_amendments=[_amendment()])), encoding="utf-8")
                self.assertEqual(rule_config.main(["--check"]), 0)


if __name__ == "__main__":
    unittest.main()
