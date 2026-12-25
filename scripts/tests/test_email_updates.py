"""Season update emails: schedule, race conditions, content, commentary guard and send gates.

  python3 -m unittest discover -s scripts/tests -p "test_email_updates.py" -v

Uses deterministic synthetic fixtures for live-season state, frozen GL26 for historical final
content, and checked-in GL27 only for static schedule/rendering smoke checks. Never sends email
or calls an API.
"""
from __future__ import annotations

import copy
import json
import os
import re
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import email_updates as eu  # noqa: E402

DATA = Path(__file__).resolve().parents[2] / "site" / "data"


def load(season: str) -> dict:
    return json.loads((DATA / f"{season}.json").read_text(encoding="utf-8"))


def with_projection(data: dict, points: dict) -> dict:
    data = copy.deepcopy(data)
    data["standings_projected"] = [{"player": p, "points": v, "rank": 0} for p, v in points.items()]
    return data


def synthetic_season(
    *,
    markets: list[dict] | None = None,
    projected: dict[str, int] | None = None,
    current: dict[str, int] | None = None,
    categories: list[dict] | None = None,
    status: str = "live",
) -> dict:
    """Deterministic in-progress season payload independent of live GL27 market or result changes."""
    players = [
        {"id": "alice", "name": "Alice"},
        {"id": "bob", "name": "Bob"},
        {"id": "carol", "name": "Carol"},
    ]
    ids = [p["id"] for p in players]
    cur = current or {p: 0 for p in ids}
    proj = projected or {"alice": 10, "bob": 8, "carol": 5}
    cats = list(categories) if categories is not None else [
        {
            "id": "cup",
            "name": "Winter Cup",
            "type": "winner_runnerup",
            "date": "2027-02-01",
            "status": "open",
            "points": [5, 2],
            "picks": {p: "Team A" for p in ids},
            "points_awarded": {p: 0 for p in ids},
        },
    ]
    for i, m in enumerate(markets or ()):
        cats.append({
            "id": m.get("id", f"mkt_{i}"),
            "name": m["name"],
            "type": "closest",
            "date": "2027-12-23",
            "status": m.get("status", "open"),
            "points": [5, 3, 1],
            "picks": {p: 100 for p in ids},
            "points_awarded": {p: 0 for p in ids},
            "market": m["market"],
        })
    return {
        "season": {
            "id": "GL99",
            "status": status,
            "picks_close": "2026-12-09T00:00:00-05:00",
            "reveals_at": "2026-12-09T05:44:00Z",
            "settlement_date": "2027-12-23",
        },
        "players": players,
        "categories": cats,
        "standings_current": [{"player": p, "points": cur[p], "rank": 0} for p in ids],
        "standings_projected": [{"player": p, "points": proj[p], "rank": 0} for p in ids],
        "today": {},
        "prices_start_date": "2026-12-08",
    }


class TestSchedule(unittest.TestCase):
    def setUp(self):
        self.gl27 = load("GL27")
        self.live = synthetic_season()
        self.cfg = dict(eu.DEFAULTS)

    def test_gl27_plan(self):
        plan = {(str(p["date"]), p["kind"]) for p in eu.planned(self.gl27["season"], self.cfg)}
        self.assertIn(("2026-12-31", "monthly"), plan)
        self.assertIn(("2027-11-30", "monthly"), plan)
        for day, kind in (("2027-12-09", "two_weeks"), ("2027-12-16", "one_week"), ("2027-12-20", "three_days"),
                          ("2027-12-21", "tight"), ("2027-12-22", "eve"), ("2027-12-24", "final")):
            self.assertIn((day, kind), plan)
        monthly = sorted(day for day, kind in plan if kind == "monthly")
        self.assertEqual(len(monthly), 12, monthly)  # Dec 2026 .. Nov 2027; December 2027 is the stretch

    def test_skip_and_extra(self):
        cfg = dict(self.cfg, skip=["2027-03-31"], extra=[{"date": "2027-04-12", "kind": "monthly"}])
        plan = {(str(p["date"]), p["kind"]) for p in eu.planned(self.gl27["season"], cfg)}
        self.assertNotIn(("2027-03-31", "monthly"), plan)
        self.assertIn(("2027-04-12", "monthly"), plan)

    def test_due_monthly_with_two_day_catch_up(self):
        self.assertEqual(eu.due(date(2026, 12, 31), self.live, self.cfg, [])["kind"], "monthly")
        self.assertEqual(eu.due(date(2027, 1, 2), self.live, self.cfg, [])["date"], "2026-12-31")
        self.assertIsNone(eu.due(date(2027, 1, 3), self.live, self.cfg, []))
        done = [{"date": "2026-12-31", "kind": "monthly"}]
        self.assertIsNone(eu.due(date(2026, 12, 31), self.live, self.cfg, done))

    def test_a_lock_drops_most_stretch_emails(self):
        ids = [p["id"] for p in self.live["players"]]
        lock = with_projection(self.live, {p: (40 if i == 0 else 20) for i, p in enumerate(ids)})
        close = with_projection(self.live, {p: (30 if i == 0 else 28 if i == 1 else 10) for i, p in enumerate(ids)})
        middling = with_projection(self.live, {p: (30 if i == 0 else 25 if i == 1 else 10) for i, p in enumerate(ids)})
        clinched = synthetic_season(
            current={"alice": 20, "bob": 10, "carol": 5},
            projected={"alice": 20, "bob": 18, "carol": 5},
        )  # only 5 open points remain, so Alice's 10-point current lead is mathematically clinched
        self.assertIsNone(eu.due(date(2027, 12, 9), lock, self.cfg, []))
        self.assertEqual(eu.due(date(2027, 12, 16), lock, self.cfg, [])["kind"], "one_week")
        self.assertIsNone(eu.due(date(2027, 12, 22), lock, self.cfg, []))
        self.assertIsNone(eu.due(date(2027, 12, 9), clinched, self.cfg, []))
        self.assertEqual(eu.due(date(2027, 12, 21), close, self.cfg, [])["kind"], "tight")
        sent_20th = [{"date": "2027-12-20", "kind": "three_days"}]
        self.assertIsNone(eu.due(date(2027, 12, 21), middling, self.cfg, sent_20th))
        self.assertEqual(eu.due(date(2027, 12, 21), middling, self.cfg, [])["kind"], "three_days")  # catch-up
        self.assertEqual(eu.due(date(2027, 12, 22), middling, self.cfg, [])["kind"], "eve")

    def test_final_waits_for_every_category(self):
        self.assertIsNone(eu.due(date(2027, 12, 24), self.live, self.cfg, []))
        gl26 = load("GL26")
        self.assertEqual(eu.due(date(2026, 11, 27), gl26, self.cfg, [])["kind"], "final")
        self.assertIsNone(eu.due(date(2026, 11, 27), gl26, self.cfg, [{"date": "2026-11-26", "kind": "final"}]))


class TestContent(unittest.TestCase):
    def test_site_link_twice_and_no_addresses(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(eu, "UPDATES", Path(tmp)):
            for season, kind, day in (("GL27", "monthly", date(2026, 12, 31)), ("GL26", "final", date(2026, 11, 26))):
                rec = eu.compose(load(season), kind, day, season, with_commentary=False)
                self.assertGreaterEqual(rec["text"].count(eu.SITE_URL), 2, kind)
                self.assertIn(f'href="{eu.SITE_URL}"', rec["html"])
                self.assertNotRegex(rec["text"] + rec["html"], r"[\w.+-]+@[\w-]+\.\w+")
                self.assertTrue(rec["subject"].startswith("Gents Lunch — "))

    def test_gl26_final_names_the_champion_and_the_story(self):
        f = eu.build_facts(load("GL26"), "final", date(2026, 11, 26), None, None)
        self.assertIn("Bob and Pablo tied at 45; Bob takes the burgundy jacket as the defending champion", f["champion"])
        lines = eu.storylines(f)
        self.assertIn("Whiff: nobody scored on Stanley Cup", lines)
        self.assertTrue(any(x.startswith("Uncontested: Bob was the only one to pick the winner of Men's Wimbledon")
                            for x in lines))
        self.assertFalse(any("S&P 500" in x and x.startswith("Uncontested") for x in lines))

    def test_since_last_update_only(self):
        gl26 = load("GL26")
        last = {"facts": {"settled_ids": [c["id"] for c in gl26["categories"] if c["id"] != "world_series"]}}
        f = eu.build_facts(gl26, "final", date(2026, 11, 26), last, None)
        self.assertEqual([s["id"] for s in f["settled"]], ["world_series"])

    def test_quiet_month_has_no_storyline(self):
        data = synthetic_season(markets=[
            {"name": "Flat Co (FLT)", "market": {"symbol": "FLT", "start": 100.0, "latest": 100.0}},
            {"name": "Steady Co (STD)", "market": {"symbol": "STD", "start": 100.0, "latest": 112.5}},
            {"name": "Dip Co (DIP)", "market": {"symbol": "DIP", "start": 100.0, "latest": 82.0}},
            {"name": "Unpriced Co (UNP)", "market": {"symbol": "UNP", "start": None, "latest": 50.0}},
        ])
        f = eu.build_facts(data, "monthly", date(2026, 12, 31), None, date(2027, 1, 31))
        self.assertEqual(eu.storylines(f), [])
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "unused-synthetic-key"}):
            self.assertIsNone(eu.write_commentary(f, []))

    def test_big_move_storyline_threshold(self):
        cases = [
            (124.9, []),                                             # +24.9%: below +25%
            (124.94, []),                                            # +24.94% -> rounds to +24.9%: below +25%
            (125.0, ["Big move: Alpha (ALP) +25.0% since picks"]),   # +25.0%: at threshold
            (125.1, ["Big move: Alpha (ALP) +25.1% since picks"]),   # +25.1%: above +25%
            (134.5, ["Big move: Alpha (ALP) +34.5% since picks"]),   # +34.5%: well above +25%
            (75.1, []),                                              # -24.9%: inside -25%
            (75.06, []),                                             # -24.94% -> rounds to -24.9%: inside -25%
            (75.0, ["Big move: Alpha (ALP) -25.0% since picks"]),    # -25.0%: at threshold
            (74.9, ["Big move: Alpha (ALP) -25.1% since picks"]),    # -25.1%: past -25%
            (65.5, ["Big move: Alpha (ALP) -34.5% since picks"]),    # -34.5%: well past -25%
        ]
        for latest, expected in cases:
            with self.subTest(latest=latest):
                data = synthetic_season(markets=[
                    {"name": "Alpha (ALP)", "market": {"symbol": "ALP", "start": 100.0, "latest": latest}},
                ])
                f = eu.build_facts(data, "monthly", date(2026, 12, 31), None, date(2027, 1, 31))
                self.assertEqual(eu.storylines(f), expected)

        settled = synthetic_season(markets=[
            {"name": "Alpha (ALP)", "status": "final", "market": {"symbol": "ALP", "start": 100.0, "latest": 150.0}},
        ])
        settled["categories"][-1]["points_awarded"] = {"alice": 5, "bob": 3, "carol": 1}
        f_settled = eu.build_facts(settled, "monthly", date(2026, 12, 31), None, date(2027, 1, 31))
        self.assertEqual(eu.storylines(f_settled), [])


class TestSiteProjection(unittest.TestCase):
    """The email's projected standings are the site's Projected column."""

    def setUp(self):
        self.data = synthetic_season()
        self.data["projections_file"] = "data/GL99-projections.json"
        self.data["projection_fallback"] = None
        self.players = [r["player"] for r in self.data["standings_projected"]]
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "GL99.json").write_text(json.dumps(self.data), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def write_projection(self, expires="2099-01-01T00:00:00+00:00", ranked=True):
        rows = [{"player": p, "projected_rounded": 40 - i} for i, p in enumerate(self.players)]
        (self.dir / "GL99-projections.json").write_text(json.dumps(
            {"ranked": ranked, "expires_after": expires, "players": rows}), encoding="utf-8")

    def test_uses_the_projections_file(self):
        self.write_projection()
        data = eu.load_data("GL99", str(self.dir / "GL99.json"))
        self.assertEqual(data["projection_source"], "site_projection")
        self.assertEqual(data["standings_projected"][0], {"player": self.players[0], "points": 40})

    def test_expired_or_missing_file_falls_back(self):
        self.write_projection(expires="2000-01-01T00:00:00+00:00")
        self.assertEqual(eu.load_data("GL99", str(self.dir / "GL99.json"))["projection_source"], "as_if_today")
        (self.dir / "GL99-projections.json").unlink()
        with mock.patch("sys.stderr"):
            data = eu.load_data("GL99", str(self.dir / "GL99.json"))
        self.assertEqual(data["standings_projected"], self.data["standings_projected"])


class TestCommentaryGuard(unittest.TestCase):
    def setUp(self):
        self.f = eu.build_facts(load("GL26"), "final", date(2026, 11, 26), None, None)

    def test_numbers_must_come_from_the_facts(self):
        self.assertTrue(eu.commentary_ok("Bob and Pablo both finished on 45, whomp whomp for everyone else.", self.f))
        self.assertFalse(eu.commentary_ok("Bob won by 17 points.", self.f))
        self.assertFalse(eu.commentary_ok("See https://example.com", self.f))
        self.assertFalse(eu.commentary_ok("x" * 701, self.f))

    def test_no_key_no_call(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(eu.write_commentary(self.f, ["Whiff: nobody scored on Stanley Cup"]))


class TestSendGates(unittest.TestCase):
    def test_send_needs_preview_confirmation_switch_and_no_hold(self):
        rec = {"season": "GL27", "date": "2026-12-31", "kind": "monthly", "status": "previewed",
               "subject": "s", "text": "t", "html": "h"}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(eu, "UPDATES", Path(tmp)), \
                mock.patch.object(eu, "send_email", return_value="id-1") as send, \
                mock.patch.object(eu, "held", return_value=False):
            (Path(tmp) / "GL27").mkdir()
            eu.save("GL27", rec)
            self.assertEqual(eu.run("send", date(2026, 12, 31), "GL27", False, None), 0)
            send.assert_not_called()  # no config: schedule not confirmed
            (Path(tmp) / "GL27" / "config.json").write_text(json.dumps({"confirmed": {"by": "Robert"}}))
            with mock.patch.dict(os.environ, {"EMAIL_UPDATES_SEND": "false"}):
                eu.run("send", date(2026, 12, 31), "GL27", False, None)
            send.assert_not_called()
            with mock.patch.dict(os.environ, {"EMAIL_UPDATES_SEND": "true"}), \
                    mock.patch.object(eu, "held", return_value=True):
                eu.run("send", date(2026, 12, 31), "GL27", False, None)
            send.assert_not_called()
            self.assertEqual(eu.records("GL27")[0]["status"], "held")
            eu.save("GL27", rec)
            fake = json.dumps([{"name": "Robert", "email": "robert@example.invalid"}])
            with mock.patch.dict(os.environ, {"EMAIL_UPDATES_SEND": "true", "EMAIL_RECIPIENTS": fake}):
                eu.run("send", date(2026, 12, 31), "GL27", False, None)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0], ["Robert <robert@example.invalid>"])
            self.assertEqual(eu.records("GL27")[0]["status"], "sent")

    def test_workflow_and_config_hold_no_address(self):
        root = Path(__file__).resolve().parents[2]
        for path in [root / ".github" / "workflows" / "email-updates.yml", *(root / "updates").rglob("*.json")]:
            text = path.read_text(encoding="utf-8")
            found = set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", text)) - {"41898282+github-actions[bot]@users.noreply.github.com"}
            self.assertEqual(found, set(), path.name)


if __name__ == "__main__":
    unittest.main()
