"""Scoring tests. Run: python scripts/tests/test_scoring.py

1. Reproduce Robert's GL25 workbook (2025-12-16 snapshot) cell-for-cell.
2. Unit tests for ties, rankings, bad picks and aliases.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import openpyxl

from glcore import (ROOT, SEASONS, apply_tiebreak, defending_champion, load_json, score_category, same,
                    dense_tier_points)

PLAYERS = ["robert", "carlos", "jack", "bob", "pablo", "max", "tony", "jose"]

# Values in the workbook's Standings!C30:C50 on 2025-12-16 (markets were not final yet).
SNAPSHOT = {"approval": 0.47, "sp500": 6816.51, "gold": 4329.5, "oil": 55.57, "bitcoin": 86957,
            "tgt": 97.56, "tsla": 475.31, "coin": 250.42, "cmg": 35.95, "aapl": 274.11}


def test_gl25_workbook():
    season = load_json(SEASONS / "GL25" / "season.json")
    picks = load_json(SEASONS / "GL25" / "picks.json")
    results = load_json(SEASONS / "GL25" / "results.json")
    wb = openpyxl.load_workbook(ROOT / "Old Example Files" / "GL Standings 2025.xlsx", data_only=True)
    ws = wb["Standings"]

    current = {p: 0 for p in PLAYERS}
    projected = {p: 0 for p in PLAYERS}
    mismatches = []
    for i, cat in enumerate(season["categories"]):
        cid = cat["id"]
        if cid in SNAPSHOT:
            res = {"status": "live", "value": SNAPSHOT[cid]}
        elif cid == "top_mcap":
            res = {"status": "live", "answer": "Nvidia"}
        else:
            res = results[cid]
        sc = score_category(cat, PLAYERS, picks, res, None)
        for j, p in enumerate(PLAYERS):
            cell = ws.cell(row=4 + i, column=4 + j).value
            expected = 0 if cell in (None, "-") else int(cell)
            got = sc["points"][p]
            if got != expected:
                mismatches.append(f"{cid}/{p}: workbook {expected}, engine {got}")
            projected[p] += got
            if sc["status"] == "final":
                current[p] += got
    assert not mismatches, "\n".join(mismatches)

    exp_current = {p: int(ws.cell(row=25, column=4 + j).value) for j, p in enumerate(PLAYERS)}
    exp_proj_part = {p: int(ws.cell(row=26, column=4 + j).value) for j, p in enumerate(PLAYERS)}
    assert current == exp_current, (current, exp_current)
    assert projected == {p: exp_current[p] + exp_proj_part[p] for p in PLAYERS}, projected
    assert projected["jose"] == 30 and projected["bob"] == 28 and current["bob"] == 17
    print("GL25 workbook: all", len(season["categories"]) * 8, "cells and both totals match")


def test_dense_ties():
    # two tie for closest -> both 5; next distinct -> 3; next -> 1; rest 0
    pts = dense_tier_points({"a": 1.0, "b": 1.0, "c": 2.0, "d": 5.0, "e": 9.0}, [5, 3, 1])
    assert pts == {"a": 5, "b": 5, "c": 3, "d": 1, "e": 0}, pts


def test_ranking():
    cat = {"id": "mag7", "type": "ranking", "points": [5, 3, 1],
           "items": ["AAPL", "AMZN", "GOOG", "META", "MSFT", "NVDA", "TSLA"]}
    truth = ["GOOG", "MSFT", "AAPL", "AMZN", "NVDA", "META", "TSLA"]
    picks = {
        "robert": {"mag7": "GOOG,NVDA,MSFT,AAPL,AMZN,TSLA,META"},  # Robert's example from CLAUDE.md
        "perfect": {"mag7": truth},
        "short": {"mag7": "NVDA,AAPL"},
    }
    sc = score_category(cat, list(picks), picks, {"status": "final", "order": truth}, None)
    # Robert: GOOG 0, NVDA |1-4|=3, MSFT |2-1|=1, AAPL |3-2|=1, AMZN |4-3|=1, TSLA |5-6|=1, META |6-5|=1 -> 8
    assert sc["detail"]["robert"]["score"] == 8, sc["detail"]
    assert sc["points"] == {"perfect": 5, "robert": 3, "short": 0}, sc["points"]
    assert "error" in sc["detail"]["short"]


def test_market_cap_over_under():
    cat = {"id": "anthropic", "type": "exact", "points": 3,
           "live": {"kind": "market_cap_over_under", "ticker": "ANT", "threshold": 2e12}}
    picks = {"a": {"anthropic": "Over"}, "b": {"anthropic": "Under"}}
    over = score_category(cat, list(picks), picks, None, {"market_caps": {"ANT": 2.3e12}})
    assert over["points"] == {"a": 3, "b": 0} and over["status"] == "live", over
    under = score_category(cat, list(picks), picks, None, {"market_caps": {"ANT": 1.7e12}})
    assert under["points"] == {"a": 0, "b": 3}, under
    not_listed = score_category(cat, list(picks), picks, None, {"market_caps": {}})
    assert not_listed["status"] == "pending" and not any(not_listed["points"].values())


def test_date_closest():
    # MLB Opening Day: closest by days, early or late; Google Forms exports dates as M/D/YYYY
    cat = {"id": "mlb_opening", "type": "closest", "points": [5, 3, 1], "unit": "date"}
    picks = {"a": {"mlb_opening": "3/24/2027"}, "b": {"mlb_opening": "2027-04-07"},
             "c": {"mlb_opening": "March 20, 2027"}, "d": {"mlb_opening": "5/25/2027"},
             "e": {"mlb_opening": "not a date"}}
    sc = score_category(cat, list(picks), picks, {"status": "final", "value": "2027-04-01"}, None)
    # a: 8 days early, b: 6 late, c: 12 early, d: 54 late
    assert {p: v["distance"] for p, v in sc["detail"].items()} == {"a": 8, "b": 6, "c": 12, "d": 54}, sc["detail"]
    assert sc["points"] == {"a": 3, "b": 5, "c": 1, "d": 0, "e": 0}, sc["points"]
    assert sc["result"]["value"] == "2027-04-01"


def test_defending_champion_tiebreak():
    rows = [{"player": "pablo", "points": 45, "rank": 1}, {"player": "bob", "points": 45, "rank": 1},
            {"player": "max", "points": 44, "rank": 3}]
    season = {"year": 2026, "tiebreak": "defending_champion", "defending_champion": "bob"}
    out, champs, tb = apply_tiebreak(season, rows)
    assert champs == ["bob"] and tb["tied"] == ["pablo", "bob"], (champs, tb)
    assert [(r["player"], r["rank"]) for r in out] == [("bob", 1), ("pablo", 2), ("max", 3)], out
    # holder not in the tie -> Co-Champions
    _, champs, tb = apply_tiebreak({**season, "defending_champion": "jack"}, rows)
    assert champs == ["pablo", "bob"] and tb is None
    # standing rule: applies without any setting on the season
    _, champs, tb = apply_tiebreak({"year": 2026, "defending_champion": "bob"}, rows)
    assert champs == ["bob"] and tb["holder"] == "bob"
    # a season can opt out -> Co-Champions
    _, champs, tb = apply_tiebreak({**season, "tiebreak": "co_champions"}, rows)
    assert champs == ["pablo", "bob"] and tb is None
    # no tie -> unchanged
    solo = [{"player": "bob", "points": 46, "rank": 1}, {"player": "pablo", "points": 45, "rank": 2}]
    assert apply_tiebreak(season, solo) == (solo, ["bob"], None)
    # everyone at 0 before the season starts -> no tiebreak
    zeros = [{"player": p, "points": 0, "rank": 1} for p in ("pablo", "bob", "max")]
    assert apply_tiebreak(season, zeros) == (zeros, ["pablo", "bob", "max"], None)
    # holder comes from history.json when season.json doesn't name one (GL25 champion = Bob)
    assert defending_champion({"year": 2026}) == "bob"


def test_past_champions_unchanged():
    """The standing tiebreak must not change any recorded champion."""
    from glcore import score_season
    for h in load_json(ROOT / "history.json"):
        if (SEASONS / h["season"] / "season.json").exists():
            sc = score_season(h["season"])
            assert sc["champions"] == h["champions"], (h["season"], sc["champions"], h["champions"])
            assert sc["standings_current"][0]["points"] == h["points"], h["season"]


def test_aliases():
    assert same("OKC Thunder", "Oklahoma City Thunder")
    assert same("Scotty Scheffler", "scottie scheffler")
    assert same("LA Dodgers", "Los Angeles Dodgers")
    assert not same("Michigan", "Michigan State")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
