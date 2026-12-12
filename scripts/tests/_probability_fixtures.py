"""Synthetic markets, seasons and mappings for the Phase 6.3 suites. Nothing here is real data.

The question "cup" has four teams. Winner midpoints sum to exactly 1 and finalist midpoints to
exactly 2, so normalized values equal the midpoints and expected points can be checked by hand:

           win   final  runner-up   expected on 5/3
  Ants    0.23    0.37       0.14   1.57
  Bees    0.40    0.90       0.50   3.50
  Cats    0.27    0.55       0.28   2.19
  Dogs    0.10    0.18       0.08   0.74
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from probabilities import Quote, load_settings  # noqa: E402

NOW = dt.datetime(2027, 3, 1, 12, 0, tzinfo=dt.timezone.utc)
SETTINGS_BLOCK = {
    "max_spread": 0.05, "min_volume": 100, "min_open_interest": 100, "stale_after_hours": 3,
    "expire_after_hours": 24, "observation_window_minutes": 60, "event_sum_per_place": [0.90, 1.20],
    "runner_up_tolerance": 0.02, "min_comparable_questions": 2,
}
SETTINGS = load_settings(SETTINGS_BLOCK)

TEAMS = ("Ants", "Bees", "Cats", "Dogs")
WIN = {"Ants": 0.23, "Bees": 0.40, "Cats": 0.27, "Dogs": 0.10}
FINAL = {"Ants": 0.37, "Bees": 0.90, "Cats": 0.55, "Dogs": 0.18}
YESNO = {"Yes": 0.20, "No": 0.80}


def at(minutes_ago: float = 10, now: dt.datetime = NOW) -> str:
    return (now - dt.timedelta(minutes=minutes_ago)).isoformat()


def quote(market_id: str, mid: float, *, half: float = 0.01, minutes_ago: float = 10,
          now: dt.datetime = NOW, **changes) -> Quote:
    values = {"market_id": market_id, "outcome": market_id, "bid": round(mid - half, 4),
              "ask": round(mid + half, 4), "last_price": mid, "volume": 500, "open_interest": 500,
              "status": "open", "updated_time": at(minutes_ago, now), "retrieved_at": at(minutes_ago, now)}
    values.update(changes)
    return Quote(**values)


def market_id(kind: str, answer: str) -> str:
    return f"SYN-{kind}-{answer.upper()}"


def quotes(minutes_ago: float = 10, now: dt.datetime = NOW, win=None, final=None, yesno=None) -> list[Quote]:
    sets = (("WIN", win or WIN), ("FINAL", final or FINAL), ("PROP", yesno or YESNO))
    return [quote(market_id(kind, a), mid, minutes_ago=minutes_ago, now=now)
            for kind, prices in sets for a, mid in prices.items()]


def books(**per_team) -> list[Quote]:
    """Winner quotes given as (bid, ask) per team, for thin-market tests."""
    return [quote(market_id("WIN", a), (bid + ask) / 2, bid=bid, ask=ask)
            for a, (bid, ask) in {**THIN, **per_team}.items()]


# An invented thin winner market. All midpoints sum to 1.255 (outside the strict band); without
# the bid-0 Dogs they sum to 1.23, inside the rough band.
THIN = {"Ants": (0.36, 0.56), "Bees": (0.20, 0.44), "Cats": (0.35, 0.55), "Dogs": (0.0, 0.05)}
THIN_SUM = 0.46 + 0.32 + 0.45
ROUGH_BLOCK = {"max_spread": 0.30, "event_sum_band": [0.80, 1.60]}


def by_id(rows) -> dict:
    out: dict = {}
    for row in rows:
        out.setdefault(row.market_id, []).append(row)
    return out


def change(rows, kind: str, answer: str, **changes) -> list[Quote]:
    """A copy of `rows` with one market's quote altered."""
    target = market_id(kind, answer)
    values = lambda q: {f: getattr(q, f) for f in q.__dataclass_fields__}
    return [Quote(**{**values(q), **changes}) if q.market_id == target else q for q in rows]


def settle(rows, kind: str, answer: str, result: str | None, **changes) -> list[Quote]:
    """A copy of `rows` with one market settled: no book left, only the result."""
    return change(rows, kind, answer, **{"status": "settled", "result": result, "bid": None, "ask": None,
                                         **changes})


def without(rows, kind: str, answer: str) -> list[Quote]:
    return [q for q in rows if q.market_id != market_id(kind, answer)]


# ---------------------------------------------------------------- season and mapping

def category(cid: str, ctype: str = "winner_runnerup", points=None, date: str = "2027-06-01", **extra) -> dict:
    return {"id": cid, "name": cid.title(), "question": f"Synthetic {cid}?", "group": "Sports", "type": ctype,
            "points": points if points is not None else ([5, 3] if ctype == "winner_runnerup" else 3),
            "date": date, "settles": f"Synthetic settlement wording for {cid}.", **extra}


def season(categories=None, players=("p1", "p2", "p3"), **overrides) -> dict:
    base = {
        "id": "GL99", "year": 2027, "title": "Synthetic 2027", "status": "revealed",
        "picks_close": "2026-11-01T05:00:00Z", "reveals_at": "2026-11-02T00:00:00Z",
        "reveal_authorization": {"approved_by": "Synthetic Commissioner", "approved_at": "2026-11-01T23:00:00Z"},
        "players": list(players),
        "categories": categories if categories is not None else [
            category("cup", choices=list(TEAMS)),
            category("prop", "exact", 3, choices=["Yes", "No"]),
        ],
    }
    base.update(overrides)
    return base


def picks(**per_player) -> dict:
    return per_player or {
        "p1": {"cup": "Ants", "prop": "Yes"},
        "p2": {"cup": "Bees", "prop": "No"},
        "p3": {"cup": "Cats", "prop": "No"},
    }


def rows(kind: str, answers) -> list[dict]:
    return [{"answer": a, "market_id": market_id(kind, a)} for a in answers]


def entry(cat: dict, coverage: str = "full", *, answers=TEAMS, kind: str = "WIN",
          runner_up: bool = True, runner_up_kind: str = "FINAL", verified: bool = True) -> dict:
    year = int(cat["date"][:4])
    event = {"id": f"synthetic-{cat['id']}", "year": year}
    out = {"coverage": coverage, "verified": verified, "event": event, "settles": cat["settles"]}
    exact = cat["type"] == "exact"
    out["answer" if exact else "winner"] = {
        "outcome": "is_answer" if exact else "wins_event", "event": dict(event), "markets": rows(kind, answers)}
    if not exact and runner_up and coverage == "full":
        out["runner_up"] = {"rule": "loses_final", "sources": [
            {"outcome": "reaches_final", "event": dict(event), "markets": rows(runner_up_kind, answers)}]}
    return out


def mapping(season_cfg: dict, questions=None) -> dict:
    cats = {c["id"]: c for c in season_cfg["categories"]}
    if questions is None:
        questions = {"cup": entry(cats["cup"]), "prop": entry(cats["prop"], answers=("Yes", "No"), kind="PROP")}
    return {"schema_version": 1, "season": season_cfg["id"], "questions": questions}
