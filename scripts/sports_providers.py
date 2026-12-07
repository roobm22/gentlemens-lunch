"""Read-only sports sources named in data_sources.json (docs/data-sources.md#sports-events).

Each adapter says which one URL to read for an event and turns the response into a list of
Game records limited to the competition stage that decides the question. Parsing is pure.
The field names come from each provider's published API schema; no live response with a key
has been checked. Nothing here judges a result: sports_results.py does, and only proposes.

All of these are third parties, not the league or organizer. Their terms permit this use
(registry "automated_use"); none of them is ever an official source.
"""
from __future__ import annotations

import datetime as dt
import json
import urllib.parse
from typing import Any, Callable, NamedTuple

import providers
from providers import FetchError

# One status per game, whatever the provider calls it. "interrupted": delayed, suspended or abandoned.
SCHEDULED, IN_PROGRESS, FINAL, POSTPONED, CANCELLED, INTERRUPTED, UNKNOWN = (
    "scheduled", "in_progress", "final", "postponed", "cancelled", "interrupted", "unknown")


class Game(NamedTuple):
    season: str  # the provider's season label
    start: dt.datetime | None  # timezone-aware
    day: dt.date | None  # only when the provider gives a local date and no time
    teams: tuple  # two names as the provider spells them
    scores: tuple  # two ints, or None where unknown
    status: str
    winner: int | None = None  # index into teams, only when the provider itself says
    note: str = ""  # e.g. "after penalties", "awarded"
    updated_at: dt.datetime | None = None


class Adapter(NamedTuple):
    kind: str  # title_game | series | first_game
    url: Callable[[dict, dict], str]  # (event, params)
    header: Callable[[str], dict]  # key -> request headers
    parse: Callable[[Any], list]


def _instant(text: Any) -> dt.datetime | None:
    try:
        parsed = dt.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def _day(text: Any) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(text))
    except ValueError:
        return None


def _score(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _rows(payload: Any, key: str | None = None) -> list[dict]:
    """The list of records, or FetchError when the response is not the expected shape."""
    rows = payload if key is None else (payload.get(key) if isinstance(payload, dict) else None)
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise FetchError("unexpected response shape")
    return rows


def _name(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _days_around(event: dict, before: int, after: int) -> list[str]:
    day = dt.date.fromisoformat(event["expected_completion_date"])
    return [(day + dt.timedelta(days=n)).isoformat() for n in range(-before, after + 1)]


def _query(base: str, pairs: list[tuple[str, Any]]) -> str:
    return f"{base}?{urllib.parse.urlencode(pairs)}"


# ---------------------------------------------------------------- CollegeFootballData / CollegeBasketballData

def _bearer(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def cfbd_url(event: dict, params: dict) -> str:
    return _query("https://api.collegefootballdata.com/games",
                  [("year", event["competition_season"]), ("seasonType", "postseason"), ("classification", "fbs")])


def parse_cfbd(payload: Any) -> list[Game]:
    """Only the playoff championship game. The API has no postponed or cancelled status."""
    games = []
    for row in _rows(payload):
        if (row.get("playoff") or {}).get("round") != "championship":
            continue
        scores = (_score(row.get("homePoints")), _score(row.get("awayPoints")))
        if row.get("completed") is True:
            status = FINAL
        else:
            status = IN_PROGRESS if any(s is not None for s in scores) else SCHEDULED
        games.append(Game(str(row.get("season")), _instant(row.get("startDate")), None,
                          (_name(row.get("homeTeam")), _name(row.get("awayTeam"))), scores, status))
    return games


def cbbd_url(event: dict, params: dict) -> str:
    # Starts after Saturday's Final Four and extends a week to cover postponements.
    days = _days_around(event, 1, 7)
    return _query("https://api.collegebasketballdata.com/games",
                  [("season", event["competition_season"]), ("seasonType", "postseason"),
                   ("tournament", "NCAA"),
                   ("startDateRange", f"{days[0]}T12:00:00Z"), ("endDateRange", f"{days[-1]}T12:00:00Z")])


def parse_cbbd(payload: Any) -> list[Game]:
    """NCAA tournament games. The "tournament" value is unverified, so only "NCAA" is matched."""
    states = {"scheduled": SCHEDULED, "in_progress": IN_PROGRESS, "final": FINAL, "postponed": POSTPONED,
              "cancelled": CANCELLED}
    games = []
    for row in _rows(payload):
        if "NCAA" not in str(row.get("tournament") or "").upper():
            continue
        flags = (row.get("homeWinner"), row.get("awayWinner"))
        winner = 0 if flags == (True, False) else 1 if flags == (False, True) else None
        games.append(Game(str(row.get("season")), _instant(row.get("startDate")), None,
                          (_name(row.get("homeTeam")), _name(row.get("awayTeam"))),
                          (_score(row.get("homePoints")), _score(row.get("awayPoints"))),
                          states.get(row.get("status"), UNKNOWN), winner))
    return games


# ---------------------------------------------------------------- BALLDONTLIE

BDL = "https://api.balldontlie.io"
BDL_STATES = {"scheduled": SCHEDULED, "in_progress": IN_PROGRESS, "final": FINAL, "postponed": POSTPONED,
              "canceled": CANCELLED, "delayed": INTERRUPTED, "suspended": INTERRUPTED, "abandoned": INTERRUPTED}


def _plain_key(key: str) -> dict:
    return {"Authorization": key}


def _bdl_rows(payload: Any) -> list[dict]:
    rows = _rows(payload, "data")
    if (payload.get("meta") or {}).get("next_cursor"):
        raise FetchError("more results than one page; refusing a partial list")
    return rows


def _bdl_game(row: dict, home: str, away: str, name: str, scores: tuple) -> Game:
    teams = tuple(_name((row.get(side) or {}).get(name)) for side in (home, away))
    date = str(row.get("date") or "")
    # BALLDONTLIE NFL/MLB serialize date-only values as midnight UTC (T00:00:00(.000)Z);
    # converting midnight UTC to America/New_York would shift US games back by one day.
    midnight_utc = date.endswith(("T00:00:00Z", "T00:00:00.000Z", "T00:00:00+00:00"))
    start = _instant(row.get("datetime"))
    if start is None and "T" in date and not midnight_utc:
        start = _instant(date)
    day = _day(date[:10]) if midnight_utc else _day(date)
    return Game(str(row.get("season")), start, day, teams, scores,
                BDL_STATES.get(row.get("status_state"), UNKNOWN), updated_at=_instant(row.get("updated_at")))


def nfl_url(event: dict, params: dict) -> str:
    return _query(f"{BDL}/nfl/v1/games", [("seasons[]", event["competition_season"]), ("per_page", 100)]
                  + [("dates[]", day) for day in _days_around(event, 1, 1)])


def parse_super_bowl(payload: Any) -> list[Game]:
    """The only postseason NFL game around that date."""
    return [_bdl_game(r, "home_team", "visitor_team", "full_name",
                      (_score(r.get("home_team_score")), _score(r.get("visitor_team_score"))))
            for r in _bdl_rows(payload) if r.get("postseason") is True]


def nba_url(event: dict, params: dict) -> str:
    return _query(f"{BDL}/nba/v1/games", [("seasons[]", event["competition_season"]), ("season_type", "playoffs"),
                  ("start_date", _days_around(event, 30, 0)[0]), ("per_page", 100)])


def _between(row: dict, home: str, away: str, field: str) -> bool:
    """True for a playoff game between the two conferences or leagues: only the final series is."""
    sides = {str((row.get(side) or {}).get(field) or "").lower() for side in (home, away)}
    return len(sides) == 2 and "" not in sides


def parse_nba_finals(payload: Any) -> list[Game]:
    return [_bdl_game(r, "home_team", "visitor_team", "full_name",
                      (_score(r.get("home_team_score")), _score(r.get("visitor_team_score"))))
            for r in _bdl_rows(payload)
            if r.get("postseason") is True and _between(r, "home_team", "visitor_team", "conference")]


def world_series_url(event: dict, params: dict) -> str:
    return _query(f"{BDL}/mlb/v1/games", [("seasons[]", event["competition_season"]),
                  ("season_type", "postseason"), ("per_page", 100)])


def _mlb_game(row: dict) -> Game:
    runs = tuple(_score((row.get(f"{side}_team_data") or {}).get("runs")) for side in ("home", "away"))
    return _bdl_game(row, "home_team", "away_team", "display_name", runs)


def parse_world_series(payload: Any) -> list[Game]:
    return [_mlb_game(r) for r in _bdl_rows(payload)
            if r.get("season_type") == "postseason" and _between(r, "home_team", "away_team", "league")]


def first_game_url(event: dict, params: dict) -> str:
    # Two weeks back catches an overseas opener; three days on catches a delayed one.
    return _query(f"{BDL}/mlb/v1/games", [("seasons[]", event["competition_season"]),
                  ("season_type", "regular"), ("per_page", 100)]
                  + [("dates[]", day) for day in _days_around(event, 14, 3)])


def parse_first_game(payload: Any) -> list[Game]:
    return [_mlb_game(r) for r in _bdl_rows(payload) if r.get("season_type") == "regular"]


# ---------------------------------------------------------------- football-data.org

def football_url(event: dict, params: dict) -> str:
    code = urllib.parse.quote(str(params.get("competition") or "CL"), safe="")
    return _query(f"https://api.football-data.org/v4/competitions/{code}/matches",
                  [("season", event["competition_season"]), ("stage", "FINAL")])


def parse_football_final(payload: Any) -> list[Game]:
    """The final. The winner is the provider's own (it covers extra time and penalties)."""
    states = {"SCHEDULED": SCHEDULED, "TIMED": SCHEDULED, "IN_PLAY": IN_PROGRESS, "PAUSED": IN_PROGRESS,
              "FINISHED": FINAL, "AWARDED": FINAL, "POSTPONED": POSTPONED, "CANCELLED": CANCELLED,
              "SUSPENDED": INTERRUPTED}
    games = []
    for row in _rows(payload, "matches"):
        if row.get("stage") != "FINAL":
            continue
        score = row.get("score") or {}
        full = score.get("fullTime") or {}
        duration = score.get("duration")
        note = [{"PENALTY_SHOOTOUT": "after penalties", "EXTRA_TIME": "after extra time"}
                .get(duration, "")]
        match_scores = (_score(full.get("home")), _score(full.get("away")))
        if duration == "PENALTY_SHOOTOUT":
            pens = score.get("penalties") or {}
            reg = score.get("regularTime") or {}
            extra = score.get("extraTime") or {}
            p_home, p_away = _score(pens.get("home")), _score(pens.get("away"))
            r_home, r_away = _score(reg.get("home")), _score(reg.get("away"))
            e_home, e_away = _score(extra.get("home")), _score(extra.get("away"))
            if p_home is not None and p_away is not None:
                if r_home is not None and r_away is not None:
                    match_scores = (r_home + (e_home or 0), r_away + (e_away or 0))
                note[0] = f"{p_home}-{p_away} on penalties"
        if row.get("status") == "AWARDED":
            note.append("awarded")
        games.append(Game(
            str((row.get("season") or {}).get("startDate") or "")[:4], _instant(row.get("utcDate")), None,
            (_name((row.get("homeTeam") or {}).get("name")), _name((row.get("awayTeam") or {}).get("name"))),
            match_scores, states.get(row.get("status"), UNKNOWN),
            {"HOME_TEAM": 0, "AWAY_TEAM": 1}.get(score.get("winner")),
            ", ".join(filter(None, note)), _instant(row.get("lastUpdated"))))
    return games


# ---------------------------------------------------------------- adapters

ADAPTERS = {
    "cfbd_title_game": Adapter("title_game", cfbd_url, _bearer, parse_cfbd),
    "cbbd_title_game": Adapter("title_game", cbbd_url, _bearer, parse_cbbd),
    "bdl_super_bowl": Adapter("title_game", nfl_url, _plain_key, parse_super_bowl),
    "bdl_nba_finals": Adapter("series", nba_url, _plain_key, parse_nba_finals),
    "bdl_world_series": Adapter("series", world_series_url, _plain_key, parse_world_series),
    "bdl_first_game": Adapter("first_game", first_game_url, _plain_key, parse_first_game),
    "football_data_final": Adapter("title_game", football_url,
                                   lambda key: {"X-Auth-Token": key}, parse_football_final),
}


def get_json(url: str, headers: dict) -> Any:
    """One request with the shared timeout and client name. The key goes only in a header."""
    try:
        return json.loads(providers.http_text(url, headers=headers))
    except json.JSONDecodeError:
        raise FetchError("the response is not JSON") from None
