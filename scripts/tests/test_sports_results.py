"""Event calendar and candidate results (docs/data-sources.md#sports-events).

  python3 -m unittest discover -s scripts/tests -p "test_sports_results.py" -v

Hand-written, provider-shaped responses with invented teams and players; nothing here is a
recorded response or a real result. No network: every request goes to a fake. Only
TestRealRegistryAdapters reads the repository's registry, and no test reads real picks.
"""
from __future__ import annotations

import builtins
import copy
import datetime as dt
import hashlib
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import event_status  # noqa: E402
import sources  # noqa: E402
import sports_providers as sp  # noqa: E402
import sports_results as sr  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
KEY = "synthetic-key-value"
ENV = {"SYN_KEY": KEY}
NY = ZoneInfo("America/New_York")


def at(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text)


FINISH = at("2027-01-25T23:30:00-05:00")
AFTER = FINISH + dt.timedelta(hours=1)


def event(category_id="bowl", adapter="cfbd_title_game", **changes) -> dict:
    out = {
        "season": "GL99", "category_id": category_id, "official_provider": "league",
        "official_result_url": "https://example.test/league", "secondary_provider": None,
        "sport": "synthetic", "competition": "Synthetic League", "competition_season": "2026",
        "event_id": f"synthetic-{category_id}-2027", "format": "single_game", "timezone": "America/New_York",
        "expected_completion_date": "2027-01-25", "expected_completion": "2027-01-25T23:30:00-05:00",
        "date_status": "confirmed", "date_source_url": "https://example.test/dates",
        "result_source_status": "candidate_retrieval" if adapter else "manual",
        "freshness": {"max_age": 24, "basis": "hours_after_expected_completion"}, "unresolved": [],
    }
    if adapter:
        out["retrieval"] = [{"provider": "scores", "adapter": adapter}]
    out.update(changes)
    return out


def provider(**extra) -> dict:
    return {"name": "Synthetic", "url": "https://example.test/", "status": "candidate",
            "authentication": {"type": "free_api_key", "secret_name": "SYN_KEY"}, **extra}


def registry(events=None) -> dict:
    return {
        "seasons": ["GL99"],
        "providers": {
            "scores": provider(label="Synthetic Scores", url="https://example.test/scores"),
            "other": provider(label="Other Scores", url="https://example.test/other"),
            "league": provider(status="manual_reference"),
        },
        "events": events if events is not None else {"gl99_bowl": event()},
    }


def category(cid="bowl", ctype="winner_runnerup", **extra) -> dict:
    return {"id": cid, "name": cid.title(), "group": "Sports", "type": ctype,
            "points": [5, 3] if ctype == "winner_runnerup" else 3, "date": "2027-01-25", **extra}


def season(*categories) -> dict:
    return {"id": "GL99", "status": "planning", "players": ["p1", "p2"], "categories": list(categories) or [category()]}


# ---------------------------------------------------------------- provider-shaped responses

def cfbd(home_points=24, away_points=31, *, completed=True, season_year=2026,
         start="2027-01-26T00:30:00.000Z", home="Synthetic Tech", away="Example State", round_="championship"):
    return [{"id": 1, "season": season_year, "seasonType": "postseason", "startDate": start,
             "completed": completed, "homeTeam": home, "homePoints": home_points, "awayTeam": away,
             "awayPoints": away_points, "playoff": {"competition": "cfp", "round": round_}}]


def bdl(rows, cursor=None):
    return {"data": rows, "meta": {"next_cursor": cursor, "per_page": 100}}


def nba_game(day, home, away, home_score, away_score, *, state="final", conferences=("East", "West")):
    return {"id": 1, "date": day, "datetime": None, "season": 2026,
            "postseason": True, "status_state": state, "home_team_score": home_score,
            "visitor_team_score": away_score,
            "home_team": {"full_name": home, "conference": conferences[0]},
            "visitor_team": {"full_name": away, "conference": conferences[1]}}


def finals_series(results="WLWLWLW"):
    """A best of seven between the Ants and the Bees; "W" is an Ants win."""
    return [nba_game(f"2027-06-{3 + 2 * i:02d}", "Synthetic Ants", "Synthetic Bees",
                     *((101, 90) if r == "W" else (88, 99))) for i, r in enumerate(results)]


def mlb_game(when, home, away, home_runs, away_runs, *, state="final", kind="regular",
             leagues=("American", "National")):
    return {"id": 1, "date": when, "season": 2027, "season_type": kind, "status_state": state,
            "home_team": {"display_name": home, "league": leagues[0]},
            "away_team": {"display_name": away, "league": leagues[1]},
            "home_team_data": {"runs": home_runs}, "away_team_data": {"runs": away_runs}}


def football(winner="AWAY_TEAM", duration="PENALTY_SHOOTOUT", status="FINISHED", home=4, away=5):
    return {"matches": [{
        "id": 1, "utcDate": "2027-06-05T16:00:00Z", "status": status, "stage": "FINAL",
        "lastUpdated": "2027-06-05T19:00:00Z", "season": {"startDate": "2026-07-07"},
        "homeTeam": {"name": "Synthetic FC"}, "awayTeam": {"name": "Éxample CF"},
        "score": {"winner": winner, "duration": duration, "fullTime": {"home": home, "away": away}}}]}


class Fake:
    """Answers requests by URL fragment; an exception instance is raised."""

    def __init__(self, default=None, **by_host):
        self.default, self.by_host, self.calls = default, by_host, []

    def __call__(self, url, headers):
        self.calls.append((url, headers))
        answer = next((v for k, v in self.by_host.items() if k in url), self.default)
        if isinstance(answer, Exception):
            raise answer
        return copy.deepcopy(answer)


def refresh(reg=None, cfg=None, results=None, status=None, now=AFTER, env=ENV, get=None):
    reg = reg or registry()
    return sr.refresh(reg, cfg or season(), results or {}, status or event_status.empty("GL99"), now, env,
                      get or Fake(cfbd()), sleep=lambda _: None)


def entry_of(status, eid="gl99_bowl") -> dict:
    return status["events"].get(eid) or {}


def flag_types(status, eid="gl99_bowl") -> set:
    return {f["type"] for f in entry_of(status, eid).get("flags") or []}


# ---------------------------------------------------------------- adapters and assessment

class TestAssessment(unittest.TestCase):
    def seen(self, adapter, payload, **changes):
        a = sp.ADAPTERS[adapter]
        return sr.assess(a.kind, a.parse(payload), event(adapter=adapter, **changes))

    def test_winner_and_runner_up(self):
        got = self.seen("cfbd_title_game", cfbd())
        self.assertEqual((got["status"], got["winner"], got["runner_up"], got["score"]),
                         ("final", "Example State", "Synthetic Tech", "31-24"))

    def test_late_evening_eastern_final_keeps_its_local_date(self):
        got = self.seen("cfbd_title_game", cfbd(start="2027-01-26T00:30:00.000Z"))  # the 25th in New York
        self.assertEqual((got["date"], got["ambiguities"]), ("2027-01-25", []))

    def test_wrong_season_is_never_used(self):
        got = self.seen("cfbd_title_game", cfbd(season_year=2025))
        self.assertEqual(got["status"], "unavailable")
        self.assertIn("different season", got["error"])

    def test_only_the_championship_round(self):
        self.assertEqual(self.seen("cfbd_title_game", cfbd(round_="semifinal"))["status"], "unavailable")

    def test_missing_result(self):
        self.assertEqual(self.seen("cfbd_title_game", [])["status"], "unavailable")
        self.assertEqual(self.seen("cfbd_title_game", cfbd(None, None, completed=True))["status"], "completed")

    def test_a_live_score_is_not_a_result(self):
        got = self.seen("cfbd_title_game", cfbd(7, 3, completed=False))
        self.assertEqual(got["status"], "in_progress")
        self.assertNotIn("winner", got)
        interrupted = bdl([{**nba_game("2027-01-25", "A", "B", 50, 40, state="suspended")}])
        self.assertEqual(self.seen("bdl_super_bowl", interrupted)["status"], "preliminary")

    def test_a_tied_final_is_for_a_person(self):
        got = self.seen("cfbd_title_game", cfbd(20, 20))
        self.assertEqual(got["status"], "completed")
        self.assertIn("tie", got["ambiguities"][0])

    def test_a_moved_game_says_so(self):
        got = self.seen("cfbd_title_game", cfbd(start="2027-01-28T00:30:00.000Z"))
        self.assertEqual(got["status"], "final")
        self.assertIn("schedule change", got["ambiguities"][0])

    def test_postponed_and_cancelled(self):
        for state, expected in (("postponed", "postponed"), ("canceled", "cancelled")):
            payload = bdl([nba_game("2027-01-25", "A", "B", 0, 0, state=state)])
            self.assertEqual(self.seen("bdl_super_bowl", payload)["status"], expected)

    def test_best_of_seven_completes_at_four_three(self):
        got = self.seen("bdl_nba_finals", bdl(finals_series("WLWLWLW")), expected_completion_date="2027-06-17")
        self.assertEqual((got["status"], got["winner"], got["runner_up"], got["score"], got["date"]),
                         ("final", "Synthetic Ants", "Synthetic Bees", "4-3", "2027-06-15"))

    def test_an_unfinished_series_has_no_winner(self):
        got = self.seen("bdl_nba_finals", bdl(finals_series("WLWLWL")))
        self.assertEqual((got["status"], got["evidence"]), ("in_progress", "Series 3-3"))
        self.assertNotIn("winner", got)

    def test_conference_finals_are_not_the_finals(self):
        east = [nba_game("2027-05-20", "A", "B", 100, 90, conferences=("East", "East"))] * 4
        self.assertEqual(self.seen("bdl_nba_finals", bdl(east))["status"], "unavailable")

    def test_impossible_series(self):
        self.assertEqual(self.seen("bdl_nba_finals", bdl(finals_series("WWWWW")))["status"], "completed")
        third = finals_series("WW") + [nba_game("2027-06-09", "Synthetic Cats", "Synthetic Ants", 1, 2)]
        self.assertEqual(self.seen("bdl_nba_finals", bdl(third))["status"], "unavailable")

    def test_world_series_is_the_interleague_series(self):
        games = [mlb_game(f"2027-10-{20 + i}T00:05:00Z", "Synthetic Ants", "Synthetic Bees", 5, 2, kind="postseason")
                 for i in range(4)]
        games.append(mlb_game("2027-10-01T00:05:00Z", "X", "Y", 1, 0, kind="postseason",
                              leagues=("American", "American")))
        got = self.seen("bdl_world_series", bdl(games), competition_season="2027",
                        expected_completion_date="2027-10-31")
        self.assertEqual((got["status"], got["winner"], got["score"]), ("final", "Synthetic Ants", "4-0"))

    def test_a_partial_page_is_refused(self):
        with self.assertRaises(sp.FetchError):
            sp.ADAPTERS["bdl_nba_finals"].parse(bdl(finals_series("W"), cursor=7))
        for payload in ({"error": "no"}, "nonsense", [1]):
            with self.assertRaises(sp.FetchError):
                sp.ADAPTERS["cfbd_title_game"].parse(payload)

    def test_college_basketball_title_game(self):
        row = {"season": 2027, "tournament": "NCAA", "status": "final", "startDate": "2027-04-06T01:20:00Z",
               "homeTeam": "Synthetic U", "homePoints": 70, "homeWinner": True,
               "awayTeam": "Example A&M", "awayPoints": 68, "awayWinner": False}
        changes = {"competition_season": "2027", "expected_completion_date": "2027-04-05"}
        got = self.seen("cbbd_title_game", [row, {**row, "tournament": "NIT"}], **changes)
        self.assertEqual((got["winner"], got["runner_up"], got["date"]),
                         ("Synthetic U", "Example A&M", "2027-04-05"))
        self.assertEqual(self.seen("cbbd_title_game", [{**row, "homeWinner": False, "awayWinner": True}],
                                   **changes)["status"], "completed")  # winner and score disagree

    def test_football_final_decided_on_penalties(self):
        changes = {"timezone": "Europe/Madrid", "expected_completion_date": "2027-06-05"}
        got = self.seen("football_data_final", football(), **changes)
        self.assertEqual((got["winner"], got["runner_up"], got["score"]),
                         ("Éxample CF", "Synthetic FC", "5-4 (after penalties)"))
        awarded = self.seen("football_data_final", football("HOME_TEAM", "REGULAR", "AWARDED", 3, 0), **changes)
        self.assertTrue(awarded["awarded"])

    def test_first_regular_season_game_date_is_eastern(self):
        changes = {"competition_season": "2027", "expected_completion_date": "2027-03-24"}
        games = [mlb_game("2027-03-25T00:05:00Z", "A", "B", 3, 2),  # 8:05 pm ET on the 24th
                 mlb_game("2027-03-25T17:05:00Z", "C", "D", 1, 0)]
        got = self.seen("bdl_first_game", bdl(games), **changes)
        self.assertEqual((got["status"], got["value"], got["ambiguities"]), ("final", "2027-03-24", []))
        early = self.seen("bdl_first_game", bdl([mlb_game("2027-03-18T10:00:00Z", "A", "B", 3, 2)]), **changes)
        self.assertEqual(early["value"], "2027-03-18")
        self.assertIn("not 2027-03-24", early["ambiguities"][0])
        postponed = [mlb_game("2027-03-24T23:05:00Z", "A", "B", None, None, state="postponed"),
                     mlb_game("2027-03-25T17:05:00Z", "C", "D", 1, 0)]
        self.assertIn("Robert decides", self.seen("bdl_first_game", bdl(postponed), **changes)["ambiguities"][0])


class TestNames(unittest.TestCase):
    CHOICES = {"id": "t", "choices": ["LA Clippers", "Los Angeles Lakers", "Montreal Canadiens"]}

    def test_accents_and_case(self):
        self.assertEqual(sr.canonical_name("Montréal Canadiens", self.CHOICES), ("Montreal Canadiens", None))
        self.assertEqual(sr.canonical_name("Ludvig Åberg", {"id": "g"}), ("Ludvig Aberg", None))

    def test_reviewed_name_table(self):
        table = {"Los Angeles Clippers": "LA Clippers"}
        self.assertEqual(sr.canonical_name("Los Angeles Clippers", self.CHOICES, table), ("LA Clippers", None))

    def test_no_guessing(self):
        for raw in ("Los Angeles", "Clippers United", "Montreal", ""):
            found, problem = sr.canonical_name(raw, self.CHOICES)
            self.assertIsNone(found, raw)
            self.assertTrue(problem)

    def test_an_ambiguous_player_name_is_refused(self):
        table = {"M. Sample": "Marta Sample", "m. sample": "Mika Sample"}
        found, problem = sr.canonical_name("M. Sample", {"id": "g"}, table)
        self.assertIsNone(found)
        self.assertIn("more than one", problem)


class TestCandidate(unittest.TestCase):
    SOURCE = {"provider": "scores", "label": "Synthetic Scores", "url": "https://example.test/", "market": False}

    def build(self, cat, seen, source=None, **changes):
        base = {"status": "final", "date": "2027-01-25", "ambiguities": []}
        return sr.build_candidate("GL99", cat, event(**changes), source or self.SOURCE, {**base, **seen}, AFTER)

    def test_fields_follow_the_results_format(self):
        got = self.build(category(), {"winner": "Example State", "runner_up": "Synthetic Tech", "score": "31-24"})
        self.assertEqual((got["winner"], got["runner_up"], got["score"], got["date"], got["source"]),
                         ("Example State", "Synthetic Tech", "31-24", "2027-01-25", "Synthetic Scores"))
        self.assertEqual(got["scoring"], [{"points": 5, "field": "winner", "answer": "Example State"},
                                          {"points": 3, "field": "runner_up", "answer": "Synthetic Tech"}])
        self.assertEqual(got["validation"], {"status": "valid", "problems": []})
        self.assertLessEqual(set(got), event_status.CANDIDATE_FIELDS)
        self.assertNotIn("status", got)  # nothing a results.json reader could take for "final"

    def test_players_tied_for_second_all_count_and_need_review(self):
        got = self.build(category(), {"winner": "A Golfer", "runner_up": ["B Golfer", "C Golfer"]})
        self.assertEqual(got["runner_up"], ["B Golfer", "C Golfer"])
        self.assertTrue(got["requires_manual_review"])
        self.assertTrue(any("tied for 2nd" in n for n in got["ambiguities"]))

    def test_a_ryder_cup_tie_is_never_settled_here(self):
        cat = category("cup", "exact", choices=["USA", "Europe"])
        got = self.build(cat, {"answer": "Tie"}, unresolved=["A tie (open rule interpretation 2)."])
        self.assertEqual(got["validation"]["status"], "needs_review")
        self.assertIn("A tie (open rule interpretation 2).", got["ambiguities"])

    def test_result_type_must_match_the_question(self):
        for cat, seen in ((category(), {"winner": "A"}), (category(ctype="exact"), {"winner": "A"}),
                          (category(ctype="ranking"), {"winner": "A"}),
                          (category(), {"winner": "A", "runner_up": "a"})):
            self.assertEqual(self.build(cat, seen)["validation"]["status"], "invalid", seen)

    def test_never_valid_before_the_event_is_final(self):
        got = self.build(category(), {"status": "preliminary", "winner": "A", "runner_up": "B"})
        self.assertEqual(got["validation"]["status"], "invalid")

    def test_never_valid_from_a_prediction_market(self):
        got = self.build(category(), {"winner": "A", "runner_up": "B"}, source={**self.SOURCE, "market": True})
        self.assertEqual(got["validation"]["status"], "invalid")

    def test_another_year_is_not_this_event(self):
        got = self.build(category(), {"winner": "A", "runner_up": "B", "date": "2026-01-19"})
        self.assertEqual(got["validation"]["status"], "invalid")


# ---------------------------------------------------------------- runner

class TestRunner(unittest.TestCase):
    def test_creates_a_candidate(self):
        get = Fake(cfbd())
        status = refresh(get=get)
        entry = entry_of(status)
        self.assertEqual(entry["state"], "final_available")
        self.assertEqual((entry["candidate"]["winner"], entry["candidate"]["competition_id"],
                          entry["candidate"]["question_id"]), ("Example State", "GL99", "bowl"))
        self.assertEqual((entry["last_success_at"], entry["last_error"]), (sr.iso(AFTER), None))
        self.assertIn("awaiting_certification", flag_types(status))
        self.assertEqual(get.calls[0][1], {"Authorization": f"Bearer {KEY}"})
        self.assertNotIn(KEY, json.dumps(status) + get.calls[0][0])
        self.assertEqual(event_status.problems(status, "GL99", registry()), [])

    def test_outage_keeps_the_last_valid_observation(self):
        first = refresh()
        boom = Fake(urllib.error.HTTPError("https://example.test/?k=" + KEY, 503, KEY, {}, None))
        later = AFTER + dt.timedelta(days=1)
        status = refresh(status=first, now=later, get=boom)
        entry, before = entry_of(status), entry_of(first)
        self.assertEqual((entry["state"], entry["candidate"], entry["last_success_at"]),
                         (before["state"], before["candidate"], before["last_success_at"]))
        self.assertEqual(entry["last_error"], "scores: HTTP 503")
        self.assertEqual(len(boom.calls), 3)  # bounded retries
        self.assertNotIn(KEY, json.dumps(status))

    def test_first_read_failing_is_unavailable(self):
        status = refresh(get=Fake(TimeoutError(KEY)))
        self.assertEqual((entry_of(status)["state"], entry_of(status)["candidate"]), ("unavailable", None))
        self.assertEqual(entry_of(status)["last_error"], "scores: TimeoutError")

    def test_missing_result_reports_what_is_due(self):
        status = refresh(get=Fake([]))
        self.assertEqual(entry_of(status)["state"], "unavailable")
        self.assertEqual(flag_types(status), {"result_due"})

    def test_overdue_after_24_hours(self):
        for hours, flag in ((-1, set()), (23, {"result_due"}), (25, {"overdue"})):
            status = refresh(now=FINISH + dt.timedelta(hours=hours), get=Fake([]))
            self.assertEqual(flag_types(status), flag, hours)
        # A report that needs a person is not a final candidate, so it is still overdue.
        status = refresh(now=FINISH + dt.timedelta(hours=25), get=Fake(cfbd(20, 20)))
        self.assertEqual((entry_of(status)["state"], flag_types(status)), ("completed", {"manual_review", "overdue"}))

    def test_a_flag_keeps_the_time_it_was_first_raised(self):
        first = refresh(get=Fake([]))
        again = refresh(status=first, now=AFTER + dt.timedelta(hours=2), get=Fake([]))
        self.assertEqual(entry_of(again)["flags"][0]["raised_at"], sr.iso(AFTER))

    def test_corrected_result(self):
        first = refresh()
        status = refresh(status=first, now=AFTER + dt.timedelta(days=1), get=Fake(cfbd(35, 31)))
        entry = entry_of(status)
        self.assertEqual((entry["state"], entry["candidate"]["winner"]), ("corrected", "Synthetic Tech"))
        self.assertEqual(entry["candidate"]["conflicts"][0]["kind"], "replaced")
        self.assertEqual(entry["candidate"]["conflicts"][0]["winner"], "Example State")
        self.assertTrue(entry["candidate"]["requires_manual_review"])
        self.assertTrue({"corrected", "manual_review"} <= flag_types(status))
        # The correction stays marked while the source keeps saying the new thing.
        again = refresh(status=status, now=AFTER + dt.timedelta(days=2), get=Fake(cfbd(35, 31)))
        self.assertEqual(entry_of(again)["state"], "corrected")
        self.assertEqual(entry_of(again)["candidate"]["retrieved_at"], entry["candidate"]["retrieved_at"])

    def test_fixing_the_name_table_is_not_a_correction(self):
        cfg = season(category(choices=["The Examples", "Synthetic Tech"]))
        reg = registry()
        first = refresh(reg=reg, cfg=cfg)
        self.assertEqual((entry_of(first)["state"], entry_of(first)["candidate"]["validation"]["status"]),
                         ("completed", "needs_review"))
        reg["events"]["gl99_bowl"]["retrieval"][0]["names"] = {"Example State": "The Examples"}
        status = refresh(reg=reg, cfg=cfg, status=first, now=AFTER + dt.timedelta(hours=1))
        entry = entry_of(status)
        self.assertEqual((entry["state"], entry["candidate"]["winner"], entry["candidate"]["conflicts"]),
                         ("final_available", "The Examples", []))

    def test_a_withdrawn_final_is_disputed(self):
        first = refresh()
        status = refresh(status=first, now=AFTER + dt.timedelta(days=1), get=Fake(cfbd(7, 3, completed=False)))
        entry = entry_of(status)
        self.assertEqual((entry["state"], entry["candidate"]["winner"]), ("disputed", "Example State"))
        self.assertIsNone(event_status.usable_candidate(entry))

    def test_conflicting_sources_are_disputed(self):
        ev = event(retrieval=[{"provider": "scores", "adapter": "cfbd_title_game"},
                              {"provider": "other", "adapter": "football_data_final"}])
        other = football("HOME_TEAM", "REGULAR", "FINISHED", 2, 1)
        other["matches"][0].update(utcDate="2027-01-26T00:30:00Z", season={"startDate": "2026-08-01"})
        get = Fake(**{"collegefootballdata": cfbd(), "football-data": other})
        reg = registry({"gl99_bowl": ev})
        status = refresh(reg=reg, get=get)
        entry = entry_of(status)
        self.assertEqual(entry["state"], "disputed")
        self.assertEqual(entry["candidate"]["conflicts"][0]["winner"], "Synthetic FC")
        self.assertIn("disputed", flag_types(status))
        # One side going quiet settles nothing.
        quiet = Fake(**{"collegefootballdata": cfbd(), "football-data": TimeoutError()})
        again = refresh(reg=reg, status=status, now=AFTER + dt.timedelta(hours=1), get=quiet)
        self.assertEqual(entry_of(again)["state"], "disputed")

    def test_agreeing_sources_are_not_a_conflict(self):
        ev = event(retrieval=[{"provider": "scores", "adapter": "cfbd_title_game"},
                              {"provider": "other", "adapter": "cfbd_title_game"}])
        status = refresh(reg=registry({"gl99_bowl": ev}))
        self.assertEqual((entry_of(status)["state"], entry_of(status)["candidate"]["conflicts"]),
                         ("final_available", []))

    def test_postponement_and_cancellation(self):
        ev = event(adapter="bdl_super_bowl")
        for state, expected in (("postponed", "postponed"), ("canceled", "cancelled")):
            get = Fake(bdl([nba_game("2027-01-25", "A", "B", 0, 0, state=state)]))
            status = refresh(reg=registry({"gl99_bowl": ev}), get=get)
            self.assertEqual((entry_of(status)["state"], entry_of(status)["candidate"]), (expected, None))
            self.assertIn(expected, flag_types(status))

    def test_certified_or_ruled_questions_are_left_alone(self):
        first = refresh()
        for result in ({"status": "final", "winner": "Example State"}, {"status": "cancelled"},
                       {"status": "postponed"}):
            get = Fake(cfbd(35, 31))
            status = refresh(status=first, results={"bowl": result}, now=AFTER + dt.timedelta(days=9), get=get)
            self.assertEqual((get.calls, entry_of(status)["flags"]), ([], []))
            self.assertEqual(entry_of(status)["candidate"], entry_of(first)["candidate"])
        self.assertEqual(refresh(results={"bowl": {"status": "final"}})["events"], {})

    def test_no_state_means_certified(self):
        self.assertNotIn("officially_certified", event_status.STATES)
        self.assertTrue(event_status.certified({"status": "final"}))
        self.assertFalse(event_status.certified({"status": "live"}))

    def test_cadence(self):
        ev = event()
        due = lambda hours, **entry: sr.due_to_check(ev, entry, FINISH + dt.timedelta(hours=hours))
        recent = lambda hours: sr.iso(FINISH + dt.timedelta(hours=hours))
        self.assertFalse(due(-24 * 4))  # far off
        self.assertTrue(due(-48))
        self.assertFalse(due(-47, last_attempt_at=recent(-48)))  # once a day near the date
        self.assertTrue(due(-24, last_attempt_at=recent(-48)))
        self.assertTrue(due(1, last_attempt_at=recent(0)))  # every run from the expected finish
        candidate = {"state": "final_available", "candidate": {"validation": {"status": "valid"}}}
        self.assertFalse(due(2, last_attempt_at=recent(1), **candidate))
        self.assertTrue(due(25, last_attempt_at=recent(1), **candidate))  # corrections
        self.assertFalse(due(24 * 8, last_attempt_at=recent(24 * 8 - 1)))  # back to daily after a week
        self.assertTrue(sr.due_to_check(event(format="series"), {}, FINISH - dt.timedelta(days=13)))

    def test_far_events_are_not_read_or_stored(self):
        get = Fake(cfbd())
        status = refresh(now=FINISH - dt.timedelta(days=30), get=get)
        self.assertEqual((get.calls, status["events"]), ([], {}))

    def test_without_a_key_an_event_is_manual(self):
        get = Fake(cfbd())
        before = refresh(env={}, now=FINISH - dt.timedelta(hours=2), get=get)
        self.assertEqual(before["events"], {})
        status = refresh(env={}, get=get)
        self.assertEqual(get.calls, [])
        self.assertEqual((entry_of(status)["state"], flag_types(status)), ("awaiting_certification", {"result_due"}))

    def test_an_unconfirmed_date_claims_nothing(self):
        for date_status in ("unconfirmed", "tentative"):
            reg = registry({"gl99_bowl": event(adapter=None, date_status=date_status)})
            status = refresh(reg=reg, now=FINISH + dt.timedelta(hours=30))
            self.assertEqual(entry_of(status)["state"], "scheduled")
            self.assertIn(f"The date is {date_status}.", entry_of(status)["flags"][0]["detail"])
            self.assertEqual(flag_types(status), {"overdue"})

    def test_a_moved_calendar_date_withdraws_the_wait(self):
        reg = registry({"gl99_bowl": event(adapter=None)})
        first = refresh(reg=reg)
        reg["events"]["gl99_bowl"].update(expected_completion="2027-02-01T23:30:00-05:00")
        self.assertEqual(entry_of(refresh(reg=reg, status=first))["state"], "scheduled")


class TestProjectionStates(unittest.TestCase):
    def states(self, state, now, candidate=None):
        status = {"events": {"gl99_bowl": {"state": state, "candidate": candidate}}}
        return event_status.projection_states(registry(), "GL99", status, now)

    def test_mapping(self):
        before = FINISH - dt.timedelta(hours=5)
        for state in event_status.OVER_STATES:
            self.assertEqual(self.states(state, before), {"bowl": "completed"}, state)
        self.assertEqual(self.states("scheduled", before), {"bowl": "scheduled"})
        self.assertEqual(self.states("in_progress", AFTER), {"bowl": "in_progress"})
        self.assertEqual(self.states("postponed", AFTER), {"bowl": "scheduled"})
        for state in ("cancelled", "unavailable"):
            self.assertEqual(self.states(state, before), {}, state)

    def test_stale_reports_do_not_keep_prices_current(self):
        self.assertEqual(self.states("scheduled", AFTER), {})
        self.assertEqual(self.states("in_progress", FINISH + dt.timedelta(days=2)), {})

    def test_every_value_is_one_the_projection_accepts(self):
        import expected_points
        for state in event_status.STATES:
            for value in self.states(state, FINISH - dt.timedelta(hours=1)).values():
                self.assertIn(value, expected_points.EVENT_STATES)


# ---------------------------------------------------------------- files, privacy and standings

class RootCase(unittest.TestCase):
    """A temporary repository holding only the synthetic season."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.season_dir = self.root / "seasons" / "GL99"
        self.season_dir.mkdir(parents=True)
        self.write("data_sources.json", registry())
        self.write("seasons/GL99/season.json", season())
        self.write("seasons/GL99/results.json", {"other": {"status": "final", "winner": "Nobody"}})
        self.write("seasons/GL99/picks.json", {"p1": {"bowl": "synthetic pick"}})
        self.write("seasons/GL99/event_status.json", event_status.empty("GL99"))

    def write(self, rel, data):
        (self.root / rel).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def tree(self):
        return {p.relative_to(self.root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.root.rglob("*") if p.is_file()}

    def run_job(self, now=AFTER, get=None):
        output = self.root.parent / f"{self.root.name}-output"
        self.addCleanup(lambda: output.unlink(missing_ok=True))
        output.unlink(missing_ok=True)
        with mock.patch("builtins.print"):
            changed = sr.run(self.root, now, {**ENV, "GITHUB_OUTPUT": str(output),
                                              "GITHUB_STEP_SUMMARY": f"{output}.md"},
                             get or Fake(cfbd()), sleep=lambda _: None)
        summary = Path(f"{output}.md")
        text = summary.read_text(encoding="utf-8") if summary.exists() else ""
        summary.unlink(missing_ok=True)
        return changed, output.read_text(encoding="utf-8"), text


class TestFiles(RootCase):
    def test_only_the_status_file_changes_and_picks_are_never_opened(self):
        before = self.tree()
        opened: list[tuple[str, str]] = []

        def spy(real):
            def wrapper(file, mode="r", *args, **kwargs):
                opened.append((str(file), mode))
                return real(file, mode, *args, **kwargs)
            return wrapper

        with mock.patch("builtins.open", spy(builtins.open)), mock.patch("io.open", spy(io.open)):
            self.run_job()
        after = self.tree()
        self.assertEqual(set(after), set(before))
        self.assertEqual([p for p in before if before[p] != after[p]], ["seasons/GL99/event_status.json"])
        self.assertTrue(any(p.endswith("results.json") for p, _ in opened), "the spy saw no reads")
        self.assertEqual([p for p, _ in opened if p.endswith("picks.json") or "private" in Path(p).parts[-2:]], [])
        self.assertEqual([p for p, mode in opened if p.endswith("results.json") and mode not in ("r", "rb")], [])

    def test_no_code_path_names_picks_or_writes_results(self):
        for name in ("sports_results", "sports_providers", "event_status"):
            code = (REPO / "scripts" / f"{name}.py").read_text(encoding="utf-8")
            code = re.sub(r'""".*?"""', "", code, flags=re.S)
            self.assertNotRegex(code, r"picks|score_season|private/|save_json", name)
            for line in code.splitlines():
                if "results.json" in line:
                    self.assertNotRegex(line, r"write|replace\(|\"w\"", name)

    def test_step_output_marks_only_material_changes(self):
        changed, output, summary = self.run_job()
        self.assertEqual((changed, output), (True, "changed=true\n"))
        self.assertIn("| bowl |", summary)
        self.assertNotIn("Example State", summary)  # the summary names no winner
        changed, output, _ = self.run_job(now=AFTER + dt.timedelta(days=1))
        self.assertEqual((changed, output), (False, "changed=false\n"))

    def test_unchanged_run_writes_nothing(self):
        self.run_job()
        before = (self.season_dir / "event_status.json").stat().st_mtime_ns
        self.run_job(now=AFTER + dt.timedelta(minutes=5))  # candidate in hand: not read again today
        self.assertEqual((self.season_dir / "event_status.json").stat().st_mtime_ns, before)

    def test_a_damaged_status_file_is_not_overwritten(self):
        path = self.season_dir / "event_status.json"
        path.write_text("<<<<<<< conflict", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.run_job()
        self.assertEqual(path.read_text(encoding="utf-8"), "<<<<<<< conflict")

    def test_the_check_refuses_certification_and_extra_fields(self):
        self.run_job()
        self.assertEqual(sr.check(self.root), [])
        good = json.loads((self.season_dir / "event_status.json").read_text(encoding="utf-8"))
        for field, value, message in (("state", "officially_certified", "state"),
                                      ("picks", {"p1": "x"}, "unknown field")):
            bad = copy.deepcopy(good)
            bad["events"]["gl99_bowl"][field] = value
            self.write("seasons/GL99/event_status.json", bad)
            self.assertIn(message, " ".join(sr.check(self.root)))


class TestProjectionsAndBuild(unittest.TestCase):
    """Completion without certification: no forecast, and no points."""

    def project(self, status, now):
        import expected_points
        from _probability_fixtures import mapping, picks, quotes, season as synthetic, SETTINGS
        cfg = synthetic()
        reg = registry({"gl99_cup": event("cup", expected_completion_date="2027-06-01",
                                          expected_completion="2027-06-01T23:00:00-04:00")})
        states = event_status.projection_states(reg, "GL99", status, now)
        return states, expected_points.project(cfg, picks(), {}, mapping(cfg), quotes(now=now), SETTINGS,
                                               now=now, event_states=states)

    def test_a_candidate_ends_the_forecast_without_awarding_points(self):
        import expected_points
        from _probability_fixtures import NOW
        _, before = self.project(event_status.empty("GL99"), NOW)
        cfg = season(category("cup", choices=["Ants", "Bees", "Cats", "Dogs"]))
        reg = registry({"gl99_cup": event("cup", adapter="bdl_super_bowl", expected_completion_date="2027-02-28",
                                          expected_completion="2027-02-28T23:00:00-05:00")})
        final = bdl([{**nba_game("2027-02-28", "Ants", "Bees", 20, 10), "season": 2026}])
        status = sr.refresh(reg, cfg, {}, event_status.empty("GL99"), NOW, ENV, Fake(final), sleep=lambda _: None)
        self.assertEqual(status["events"]["gl99_cup"]["state"], "final_available")
        states, after = self.project(status, NOW)
        self.assertEqual(states, {"cup": "completed"})
        rows = {p["player"]: next(r for r in p["questions"] if r["id"] == "cup") for p in after["players"]}
        self.assertEqual({r["state"] for r in rows.values()}, {expected_points.AWAITING})
        self.assertFalse(any("expected" in r or "points" in r for r in rows.values()))
        self.assertEqual({p["player"]: p["actual"] for p in after["players"]},
                         {p["player"]: p["actual"] for p in before["players"]})
        self.assertEqual({p["actual"] for p in after["players"]}, {0})
        self.assertNotIn("cup", after["covered_questions"])
        self.assertIn("cup", before["covered_questions"])

    def build(self, status):
        """build.py in a temporary copy of the checkout, GL27 reset to pre-reveal, with `status`."""
        import subprocess
        from _fixtures import reset_season_to_prereveal
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for name in ("scripts", "seasons", "site", "forms", "archive"):
            shutil.copytree(REPO / name, root / name, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("players.json", "aliases.json", "history.json", "data_sources.json"):
            shutil.copy2(REPO / name, root / name)
        reset_season_to_prereveal(root)
        (root / "seasons" / "GL27" / "results.json").unlink(missing_ok=True)
        (root / "seasons" / "GL27" / "event_status.json").write_text(json.dumps(status), encoding="utf-8")
        run = lambda: subprocess.run([sys.executable, str(root / "scripts" / "build.py")], check=True,
                                     capture_output=True)
        run()
        first = (root / "site" / "data" / "GL27.json").read_bytes()
        run()
        self.assertEqual((root / "site" / "data" / "GL27.json").read_bytes(), first)  # byte-stable
        return json.loads(first)

    def test_a_candidate_is_shown_but_never_scored(self):
        reg = sources.load_registry()
        cfg = json.loads((REPO / "seasons" / "GL27" / "season.json").read_text(encoding="utf-8"))
        cat = next(c for c in cfg["categories"] if c["id"] == "cfp")
        source = {"provider": "college_football_data", "label": "CollegeFootballData.com",
                  "url": "https://api.collegefootballdata.com/", "market": False}
        candidate = sr.build_candidate("GL27", cat, reg["events"]["gl27_cfp"], source,
                                       {"status": "final", "date": "2027-01-25", "winner": "Synthetic State",
                                        "runner_up": "Example Tech", "score": "31-24", "ambiguities": []}, AFTER)
        status = event_status.empty("GL27")
        status["events"]["gl27_cfp"] = {"category_id": "cfp", "state": "final_available",
                                        "last_success_at": sr.iso(AFTER), "candidate": candidate, "flags": []}
        plain, shown = self.build(event_status.empty("GL27")), self.build(status)
        by_id = lambda payload: {c["id"]: c for c in payload["categories"]}
        cfp = by_id(shown)["cfp"]
        self.assertEqual(cfp["event"]["candidate"]["winner"], "Synthetic State")
        self.assertEqual((cfp["status"], cfp["result"].get("winner")), ("pending", None))
        self.assertNotIn("candidate", by_id(plain)["cfp"]["event"])
        self.assertEqual(by_id(plain)["cfp"]["event"]["state"], "scheduled")
        for key in ("standings_current", "standings_projected", "champions"):
            self.assertEqual(shown[key], plain[key], key)
        strip = lambda payload: [{k: v for k, v in c.items() if k != "event"} for c in payload["categories"]]
        self.assertEqual(strip(shown), strip(plain))
        self.assertNotIn("event", by_id(shown)["sp500"])


class TestRealRegistryAdapters(unittest.TestCase):
    def test_every_registered_source_builds_an_https_request(self):
        self.assertEqual(set(sp.ADAPTERS), set(sources.SPORTS_ADAPTERS))
        for eid, entry in sources.load_registry()["events"].items():
            for spec in entry.get("retrieval") or []:
                url = sp.ADAPTERS[spec["adapter"]].url(entry, spec.get("params") or {})
                self.assertTrue(url.startswith("https://"), eid)
                self.assertIn(entry["competition_season"], url, eid)

    def test_the_stored_status_files_are_valid(self):
        self.assertEqual(sr.check(REPO), [])

    def test_cfp_canonical_mapping_and_ballot_options(self):
        import glcore
        reg = sources.load_registry()
        cfg = json.loads((REPO / "seasons" / "GL27" / "season.json").read_text(encoding="utf-8"))
        options = sr.known_ballot_options(REPO, "GL27")
        payload = [{"season": 2026, "startDate": "2027-01-26T00:30:00Z", "completed": True,
                    "homeTeam": "Miami", "awayTeam": "Ohio State", "homePoints": 27, "awayPoints": 24,
                    "playoff": {"round": "championship"}}]
        out = sr.refresh(reg, cfg, {}, event_status.empty("GL27"), AFTER, {"CFBD_API_KEY": KEY},
                         get=lambda url, hdr: payload, sleep=lambda _: None, known_options=options)
        cand = out["events"]["gl27_cfp"]["candidate"]
        self.assertEqual((cand["winner"], cand["runner_up"]), ("Miami (FL)", "Ohio State"))
        self.assertTrue(glcore.same("Miami (FL)", cand["winner"]))
        self.assertEqual(cand["validation"]["status"], "valid")
        self.assertFalse(cand["requires_manual_review"])
        self.assertTrue(any("Free-text" in n for n in cand["ambiguities"]))
        # An unrecognized school name fails canonical ballot-option validation and requires review.
        bad_payload = [{**payload[0], "homeTeam": "Unlisted College"}]
        bad = sr.refresh(reg, cfg, {}, event_status.empty("GL27"), AFTER, {"CFBD_API_KEY": KEY},
                         get=lambda url, hdr: bad_payload, sleep=lambda _: None, known_options=options)
        bad_cand = bad["events"]["gl27_cfp"]["candidate"]
        self.assertEqual(bad_cand["validation"]["status"], "needs_review")
        self.assertTrue(bad_cand["requires_manual_review"])

    def test_bdl_midnight_utc_does_not_shift_us_date_back(self):
        sb_payload = {"data": [{"season": 2026, "postseason": True, "date": "2027-02-14T00:00:00.000Z",
                                "status_state": "final", "home_team": {"full_name": "Buffalo Bills"},
                                "visitor_team": {"full_name": "Detroit Lions"},
                                "home_team_score": 28, "visitor_team_score": 24}]}
        reg = sources.load_registry()
        games = sp.parse_super_bowl(sb_payload)
        seen = sr.assess("title_game", games, reg["events"]["gl27_super_bowl"])
        self.assertEqual(seen["date"], "2027-02-14")
        self.assertEqual(seen["ambiguities"], [])
        mlb_payload = {"data": [{"season": 2027, "season_type": "regular", "date": "2027-03-24T00:00:00.000Z",
                                 "status_state": "final", "home_team": {"display_name": "Los Angeles Dodgers"},
                                 "away_team": {"display_name": "Chicago Cubs"},
                                 "home_team_data": {"runs": 4}, "away_team_data": {"runs": 2}}]}
        mlb_seen = sr.assess("first_game", sp.parse_first_game(mlb_payload), reg["events"]["gl27_mlb_opening"])
        self.assertEqual(mlb_seen["value"], "2027-03-24")

    def test_cbbd_window_covers_postponement_and_tournament_filter(self):
        reg = sources.load_registry()
        url = sp.cbbd_url(reg["events"]["gl27_march_madness"], {})
        self.assertIn("tournament=NCAA", url)
        self.assertIn("endDateRange=2027-04-12T12%3A00%3A00Z", url)

    def test_football_data_penalty_shootout_score_not_summed_into_match_goals(self):
        payload = {"matches": [{"stage": "FINAL", "status": "FINISHED", "utcDate": "2027-06-05T16:00:00Z",
                                "season": {"startDate": "2026-09-15"},
                                "homeTeam": {"name": "Arsenal FC"}, "awayTeam": {"name": "Real Madrid CF"},
                                "score": {"winner": "HOME_TEAM", "duration": "PENALTY_SHOOTOUT",
                                          "fullTime": {"home": 6, "away": 5},
                                          "regularTime": {"home": 1, "away": 1},
                                          "extraTime": {"home": 0, "away": 0},
                                          "penalties": {"home": 5, "away": 4}}}]}
        game = sp.parse_football_final(payload)[0]
        self.assertEqual(game.scores, (1, 1))
        self.assertEqual(game.note, "5-4 on penalties")

    def test_projection_states_uses_registry_completion_when_status_entry_absent(self):
        reg = sources.load_registry()
        empty = event_status.empty("GL27")
        # 2027-05-31 is after season.json's May 29 UCL date but 5 days before UEFA's June 5 final.
        states_may = event_status.projection_states(reg, "GL27", empty, at("2027-05-31T12:00:00Z"))
        self.assertEqual(states_may["ucl"], "scheduled")
        # 45 minutes after Super Bowl expected_completion (22:30-05:00) -> completed.
        states_sb = event_status.projection_states(reg, "GL27", empty, at("2027-02-14T23:15:00-05:00"))
        self.assertEqual(states_sb["super_bowl"], "completed")


if __name__ == "__main__":
    unittest.main()
