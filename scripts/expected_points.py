"""Unified expected points and projected standings (docs/expected-points.md).

A projection, not a score. Official points come from the one scorer (glcore.py) for questions
certified "final" in results.json; this module combines locked-in certified points with expected
points on every unsettled question:

  - Market-mapped sports questions: probability-weighted points from prediction-market quotes
    (with runner-up from finalist/conference odds or a documented approximation model).
  - Closest and ranking questions: glcore's interim awards as if the season ended at today's value
    (using live prices, or the category's reference / scheduled date when no live feed exists).
  - Fair coin flip (sb_coin_flip): 50/50 (0.5 x points) without a market.
  - Unmapped props with an as-if-today state (scotus): glcore's award on today's state ("No").
  - Questions with no usable odds yet: 0 for everyone, without blocking ranking.
  - A question that opts in ("rough_estimate" in market_map.json) may be estimated from a thin
    market, for every pick or for none, and each such estimate is flagged.

Privacy: a contestant's expected points plus public prices reveal their pick. `project` and
`site_projection` therefore refuse a season that publication.py does not clear, and there is no
switch that skips the check. Picks are never printed or logged, and no message quotes one.
"""
from __future__ import annotations

import datetime as dt
import math
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping
from zoneinfo import ZoneInfo

import certification
import event_status
import glcore
import market_map
import probabilities as prob
import publication
import sources
from publication import PrivacyViolationError

SETTLEMENT_NOTE = "uses a market settlement, which is not an official result"
DECIDED_NOTE = "a market has settled this question and the result is not certified yet"
DISCLAIMER = ("Projected standings combine prediction-market odds, today's values and 50/50 coin-flip "
              "odds: not official; points are awarded only from certified results.")
SNAPSHOT_FILE = "probability_snapshot.json"  # never tracked by Git
EVENT_STATES = ("scheduled", "in_progress", "completed")
EASTERN = ZoneInfo("America/New_York")

# A contestant's state on one question.
SETTLED = "settled"
CANCELLED = "cancelled"
AWAITING = "awaiting_certification"
FULL = "full"                # included in totals
PARTIAL = "partial"          # winner tier only: a labelled lower bound, outside totals
UNAVAILABLE = "unavailable"
NO_PICK = "no_pick"          # a certain 0, not a missing probability
WITHDRAWN = "withdrawn"      # a certain 0
KNOWN_ZERO = (NO_PICK, WITHDRAWN)

# Estimate source labels shown in the per-player breakdown.
SOURCE_MARKET = "market_odds"
SOURCE_TODAY = "todays_value"
SOURCE_FIXED = "fixed_odds"
SOURCE_NO_ODDS = "no_odds"


def round_half_up(value: float) -> int:
    """Round half-up to a whole number so Python and JavaScript Math.round always agree."""
    if value >= 0:
        return int(math.floor(value + 0.5 + 1e-12))
    return -int(math.floor(-value + 0.5 + 1e-12))


def require_revealed(season: dict[str, Any], now: dt.datetime) -> None:
    """Refuse unless predictions are publishable by the real clock and at `now`."""
    for instant in (None, now):
        info = publication.publication_eligibility(season, instant)
        if not info["eligible"]:
            raise PrivacyViolationError(
                f"PRIVACY_VIOLATION: expected points refused for season '{season.get('id', 'unknown')}': "
                f"{info['reason']}")


# ---------------------------------------------------------------- question level

def _tier_points(cat: dict[str, Any]) -> list[float] | None:
    """The question's own points: [winner, runner-up] or [answer]. None when not a market-odds type."""
    points = cat.get("points")
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    if cat.get("type") == "winner_runnerup":
        return list(points) if isinstance(points, list) and len(points) == 2 and all(map(number, points)) else None
    if cat.get("type") == "exact":
        value = points[0] if isinstance(points, list) and points else points
        return [value] if number(value) else None
    return None


def _has_verified_market(cat: dict[str, Any], mapping: dict | None) -> bool:
    questions = mapping.get("questions") if isinstance(mapping, dict) else None
    entry = questions.get(cat["id"]) if isinstance(questions, dict) else None
    return (isinstance(entry, dict) and entry.get("coverage") in market_map.MAPPABLE
            and entry.get("verified") is True)


def _fixed_probability(cat: dict[str, Any], mapping: dict | None) -> float | None:
    """Fixed fair-odds probability for unmapped exact questions (driven by fixed_probability or Heads/Tails)."""
    if cat.get("type") != "exact" or _has_verified_market(cat, mapping):
        return None
    fp = cat.get("fixed_probability")
    if isinstance(fp, (int, float)) and not isinstance(fp, bool) and 0.0 <= fp <= 1.0:
        return float(fp)
    choices = {glcore.match_key(c) for c in (cat.get("choices") or [])}
    if choices == {"heads", "tails"}:
        return 0.5
    return None


def _as_if_today_exact_answer(cat: dict[str, Any], mapping: dict | None) -> str | None:
    """Interim as-if-today answer for unmapped exact questions (driven by cat['interim_answer'])."""
    if cat.get("type") != "exact" or _has_verified_market(cat, mapping):
        return None
    if cat.get("interim_answer") is not None:
        return str(cat["interim_answer"])
    return None


def _interim_glcore_points(cat: dict[str, Any], players: list[str], picks: dict,
                           result: dict | None, prices: dict | None) -> dict[str, float] | None:
    """Reuse glcore.score_category for closest/ranking interim points without duplicating tier logic."""
    sc = glcore.score_category(cat, players, picks, result, prices)
    if sc["status"] == "live":
        return {p: float(sc["points"][p]) for p in players}
    if cat.get("type") == "closest":
        ref = cat.get("reference")
        if ref is None and cat.get("unit") == "date":
            ref = cat.get("date")
        if ref is not None:
            sc = glcore.score_category(cat, players, picks, {"status": "live", "value": ref}, prices)
            return {p: float(sc["points"][p]) for p in players}
    return None


def _question_status(cat: dict, result: dict | None, event_state: str | None,
                     now: dt.datetime) -> tuple[str, str | None]:
    """settled | cancelled | postponed | awaiting_certification | open, with a reason."""
    suspended = glcore.suspended_status(cat, result)
    if suspended:
        return suspended, f"the question is {suspended}"
    raw_result = result or {}
    if str(raw_result.get("status") or "").lower() == "final":
        return SETTLED, None
    ctype = cat.get("type")
    if ctype not in ("winner_runnerup", "exact", "closest", "ranking"):
        return "unsupported", f"no expected-points rule for a '{ctype}' question"
    if ctype in ("winner_runnerup", "exact") and _tier_points(cat) is None:
        return "unsupported", f"no expected-points rule for a '{ctype}' question with these points"
    if event_state == "completed":
        return AWAITING, "the event is over and the result is not certified yet"
    if ctype in ("winner_runnerup", "exact"):
        if any(raw_result.get(k) not in (None, "", []) for k in ("winner", "runner_up", "answer")):
            return AWAITING, "a result is recorded but not certified yet"
    elif certification.is_proposed(raw_result):
        return AWAITING, "a result is recorded but not certified yet"
    if event_state is None and cat.get("date") and str(cat["date"])[:10] < now.astimezone(EASTERN).date().isoformat():
        return AWAITING, "the event date has passed and the result is not certified yet"
    return "open", None


class _Priced:
    """The market side of one open sports/event question, evaluated once for every contestant."""

    def __init__(self, cat: dict, mapping: dict | None, problems: Iterable[market_map.Problem],
                 quotes: Mapping, settings: prob.Settings, now: dt.datetime):
        self.settings = settings
        self.decided = False  # the winner or answer market settled "yes": nothing left to forecast
        self.failure: tuple[str, str] | None = None
        self.top: prob.Event | None = None
        self.rough: prob.Event | None = None  # set only on a question that opts in
        self.answers: list[str] = []
        self.folded: dict[str, list[str]] = {}
        self.finalists: list[prob.Event] = []
        self.runner_up_kind: str | None = None
        self.runner_up_method: str | None = None
        self.runner_up_rounds: int | None = None
        self.runner_up_note: str | None = None
        self.runner_up_failure: tuple[str, str] | None = None

        questions = mapping.get("questions") if isinstance(mapping, dict) else None
        entry = questions.get(cat["id"]) if isinstance(questions, dict) else None
        tier_name = market_map.TOP_TIER[cat["type"]]
        mine = [p for p in problems if p.question in (None, cat["id"])]
        blocking = [p for p in mine if p.tier in (None, tier_name)]
        # A problem's message names market ids, so only `market_map.py --check` prints it.
        if blocking:
            self.failure = (blocking[0].state, "the market mapping is invalid")
        elif not entry:
            self.failure = (prob.MISSING_MARKET, "no market is mapped for this question")
        elif entry["coverage"] not in market_map.MAPPABLE:
            self.failure = (prob.MISSING_MARKET, f"{entry['coverage']}: {entry.get('reason')}")
        elif tier_name not in entry:
            self.failure = (prob.MISSING_MARKET, "no market is mapped for this question yet")
        elif entry.get("verified") is not True:
            self.failure = (prob.AMBIGUOUS_MAPPING, "the market mapping has not been reviewed")
        if self.failure:
            return

        tier = entry[tier_name]
        markets = market_map.markets_of(tier)
        self.top = prob.evaluate_event(markets, quotes, 1, settings, now)
        self.answers = market_map.primary_answers(tier)
        self.folded = market_map.folded_into(tier)
        self.decided = any(p.state == prob.SETTLED_YES for p in self.top.own.values())
        if "rough_estimate" in entry and not any(p.tier == "rough_estimate" for p in mine):
            self.rough = prob.rough_event(self.top, markets, quotes, 1,
                                          prob.load_rough_settings(entry["rough_estimate"]), settings, now)
        if cat["type"] != "winner_runnerup":
            return
        broken = [p for p in mine if p.tier == "runner_up"]
        if broken:
            self.runner_up_failure = (broken[0].state, "the runner-up mapping is invalid")
        elif "runner_up" not in entry:
            self.runner_up_failure = (prob.MISSING_MARKET, "no runner-up market is mapped")
        else:
            ru_cfg = entry["runner_up"]
            if ru_cfg.get("method") == "knockout_rounds":
                self.runner_up_method = "knockout_rounds"
                self.runner_up_rounds = ru_cfg["rounds"]
                self.runner_up_note = (
                    ru_cfg.get("note")
                    or f"runner-up estimated from championship odds ({self.runner_up_rounds}-round model)"
                )
            elif ru_cfg.get("method") == "equal_to_win":
                self.runner_up_method = "equal_to_win"
                self.runner_up_note = ru_cfg.get("note") or "runner-up estimated from winner odds"
            else:
                self.runner_up_kind = ru_cfg["sources"][0]["outcome"]
                if self.runner_up_kind == "reaches_final_four":
                    self.runner_up_note = ru_cfg.get("note") or "runner-up estimated from Final Four odds"
                self.finalists = [
                    prob.evaluate_event(market_map.markets_of(s), quotes,
                                        market_map.FINALIST_SOURCES[s["outcome"]][0], settings, now)
                    for s in ru_cfg["sources"]]
                failed = [e for e in self.finalists if not e.usable]
                if failed:  # the runner-up sources stand or fall together
                    self.runner_up_failure = (failed[0].state, f"runner-up markets: {failed[0].reason}")
                else:
                    # Every quote across winner and finalist events must come from one observation window.
                    all_times = [p.retrieved_at for e in (self.top, *self.finalists)
                                 for p in e.own.values() if p.retrieved_at is not None]
                    if len(all_times) >= 2 and not prob._same_window(all_times, settings):
                        self.runner_up_failure = (
                            prob.INCONSISTENT, "winner and finalist quotes come from different observation windows")

    def choose_method(self, cat: dict, picked: list[Any]) -> None:
        """Switch the whole question to the rough values only when the strict rules leave some pick
        without a price and the rough rules price every pick. Otherwise the strict result stands, so
        one question never mixes the two and no picker is left at 0 while others are estimated."""
        if self.rough is None:
            return
        keys: list[str] = []
        for pick in picked:
            found = market_map.matching_answers(cat, pick, self.answers)
            if len(found) != 1:
                return
            keys += [found[0], *self.folded.get(found[0], ())]
        if (any(not self.top.outcomes[k].usable for k in keys)
                and all(self.rough.outcomes[k].usable for k in keys)):
            self.top = self.rough

    def runner_up(self, cat: dict, answer: str, win: prob.Probability) -> prob.Probability:
        if self.runner_up_failure:
            return prob.unavailable(*self.runner_up_failure)
        if self.runner_up_method == "knockout_rounds" and self.runner_up_rounds is not None:
            return prob.derive_runner_up_from_rounds(win, self.runner_up_rounds, self.settings)
        if self.runner_up_method == "equal_to_win":
            return prob.derive_runner_up_equal_to_win(win)
        for event in self.finalists:
            found = market_map.matching_answers(cat, answer, event.outcomes)
            if found:
                if self.runner_up_kind == "reaches_final_four":
                    return prob.derive_runner_up_from_final_four(win, event.outcomes[found[0]], self.settings)
                return prob.derive_runner_up(win, event.outcomes[found[0]], self.settings)
        return prob.unavailable(prob.MISSING_MARKET, "the pick has no runner-up market")


def _row(state: str, reason: str | None = None, **extra: Any) -> dict[str, Any]:
    return {"state": state, **({"reason": reason} if reason else {}), **extra}


def _flags(used: list[prob.Probability]) -> list[str]:
    flags = {f for p in used for f in p.flags}
    if any(p.state == prob.STALE for p in used):
        flags.add(prob.STALE)
    return sorted(flags)


def _estimate(cat: dict, pick: Any, priced: _Priced) -> tuple[dict[str, Any], list[prob.Probability]]:
    """One contestant's row for an open market-mapped question, and the probabilities it used."""
    if priced.failure:
        return _row(UNAVAILABLE, priced.failure[1], unavailable_state=priced.failure[0], source=SOURCE_NO_ODDS), []
    found = market_map.matching_answers(cat, pick, priced.answers)
    if len(found) != 1:  # never guessed
        return _row(UNAVAILABLE, "the pick does not match exactly one market; it needs a reviewed mapping",
                    unavailable_state=prob.AMBIGUOUS_MAPPING, source=SOURCE_NO_ODDS), []
    answer = found[0]
    keys = [answer, *priced.folded.get(answer, ())]
    for key in keys:
        own = priced.top.own[key]
        if own.state in (prob.CLOSED_MARKET, prob.SETTLED_MARKET) and prob.NOT_OPEN not in own.flags:
            return _row(AWAITING, "the market has closed and the result is not certified yet"), []
    if len(keys) == 1:
        win = priced.top.outcomes[answer]
    else:
        win = prob.combine_mutually_exclusive([priced.top.outcomes[k] for k in keys], priced.settings)
    if not win.usable:
        return _row(UNAVAILABLE, win.reason, unavailable_state=win.state, source=SOURCE_NO_ODDS), []

    points = _tier_points(cat)
    used = [win]
    if cat["type"] == "exact":
        return _row(FULL, _note(used), expected=points[0] * win.value,
                    flags=_flags(used), source=SOURCE_MARKET), used
    second = priced.runner_up(cat, answer, win)
    if not second.usable:
        reason = "; ".join(filter(None, (f"winner tier only: {second.reason}", _note(used))))
        return _row(PARTIAL, reason, lower_bound=points[0] * win.value,
                    unavailable_state=second.state, flags=_flags(used), source=SOURCE_MARKET), used
    used.append(second)
    extra: dict[str, Any] = {"expected": points[0] * win.value + points[1] * second.value,
                             "flags": _flags(used), "source": SOURCE_MARKET}
    if priced.runner_up_note:
        extra["runner_up_note"] = priced.runner_up_note
    return _row(FULL, _note(used), **extra), used


def _note(used: list[prob.Probability]) -> str | None:
    """The label for an estimate that rests on a market settlement."""
    return SETTLEMENT_NOTE if any(f in prob.SETTLEMENTS for p in used for f in p.flags) else None


# ---------------------------------------------------------------- season

def project(season: dict[str, Any], picks: dict | None, results: dict | None, mapping: dict | None,
            quotes: Iterable[prob.Quote], settings: prob.Settings, *, now: dt.datetime,
            event_states: Mapping[str, str] | None = None,
            prices: dict[str, Any] | None = None) -> dict[str, Any]:
    """Unified projection for a revealed season. Raises PrivacyViolationError before reading a pick
    otherwise. `event_states` maps a category id to scheduled, in_progress or completed; without
    one, a question counts as over once its season.json date has passed."""
    require_revealed(season, now)
    if now.tzinfo is None:
        raise ValueError("'now' needs a time zone")
    event_states = dict(event_states or {})
    unknown = sorted(set(event_states.values()) - set(EVENT_STATES))
    if unknown:
        raise ValueError(f"unknown event state(s): {', '.join(map(str, unknown))}")
    picks, results = picks or {}, results or {}

    by_market: dict[str, list[prob.Quote]] = {}
    for quote in quotes:
        by_market.setdefault(quote.market_id, []).append(quote)
    problems = market_map.validate(mapping, season) if mapping is not None else []
    scored = glcore.score_season_data(season, picks, results, None)  # official points: final only
    players = list(season["players"])
    withdrawn = set(season.get("withdrawn_dnp_players") or [])

    questions, rows, observed = [], {p: [] for p in players}, {p: [] for p in players}
    observed_by_q: dict[str, dict[str, list[dt.datetime]]] = {p: {} for p in players}
    for cat, official in zip(season["categories"], scored["categories"]):
        cid = cat["id"]
        status, reason = _question_status(cat, results.get(cid), event_states.get(cid), now)
        ctype = cat.get("type")
        interim_pts: dict[str, float] | None = None
        fixed_prob: float | None = None
        exact_today_pts: dict[str, float] | None = None
        priced: _Priced | None = None

        if status == "open":
            if ctype in ("closest", "ranking"):
                interim_pts = _interim_glcore_points(cat, players, picks, results.get(cid), prices)
            elif (fixed_prob := _fixed_probability(cat, mapping)) is not None:
                pass
            elif (today_ans := _as_if_today_exact_answer(cat, mapping)) is not None:
                sc = glcore.score_category(cat, players, picks, {"status": "live", "answer": today_ans}, prices)
                exact_today_pts = {p: float(sc["points"][p]) for p in players}
            else:
                priced = _Priced(cat, mapping, problems, by_market, settings, now)
                if priced.decided:
                    status, reason = AWAITING, DECIDED_NOTE
                else:
                    priced.choose_method(cat, [
                        pick for p in players if p not in withdrawn
                        and (pick := (picks.get(p) or {}).get(cid)) is not None and str(pick).strip()])

        for player in players:
            pick = (picks.get(player) or {}).get(cid)
            used: list[prob.Probability] = []
            if status in (SETTLED, CANCELLED):
                row = _row(status, reason, points=official["points_awarded"][player])
            elif player in withdrawn:
                row = _row(WITHDRAWN, "withdrawn", expected=0.0)
            elif pick is None or not str(pick).strip():
                row = _row(NO_PICK, "no pick, so nothing to win", expected=0.0)
            elif status == "open":
                if ctype in ("closest", "ranking"):
                    if interim_pts is not None:
                        row = _row(FULL, expected=interim_pts[player], flags=[], source=SOURCE_TODAY)
                    else:
                        row = _row(UNAVAILABLE, "no current market value",
                                   unavailable_state=prob.MISSING_MARKET, source=SOURCE_NO_ODDS)
                elif fixed_prob is not None:
                    pts = _tier_points(cat)
                    row = _row(FULL, expected=fixed_prob * pts[0], flags=[], source=SOURCE_FIXED)
                elif exact_today_pts is not None:
                    row = _row(FULL, expected=exact_today_pts[player], flags=[], source=SOURCE_TODAY)
                else:
                    assert priced is not None
                    row, used = _estimate(cat, pick, priced)
            elif status == AWAITING:
                row = _row(AWAITING, reason)
            else:
                row = _row(UNAVAILABLE, reason, unavailable_state=status, source=SOURCE_NO_ODDS)
            rows[player].append({"id": cid, **row})
            times = [p.observed_at for p in used if p.observed_at is not None]
            observed[player] += times
            if times:
                observed_by_q[player][cid] = times
        questions.append({"id": cid, "name": cat.get("name", cid), "status": status, "reason": reason})

    # Every unsettled question with any FULL estimate contributes to totals (no all-contestant gating).
    unsettled = [q for q in questions if q["status"] not in (SETTLED, CANCELLED)]
    covered = []
    excluded = []
    for question in unsettled:
        qrows = [r for p in players for r in rows[p] if r["id"] == question["id"]]
        states = [r["state"] for r in qrows]
        if question["status"] == "open" and FULL in states:
            covered.append(question["id"])
        incomplete = [r for r in qrows if r["state"] not in (FULL, *KNOWN_ZERO)]
        if incomplete or (question["status"] == "open" and FULL not in states):
            reason = question["reason"]
            whys = [question["status"]]
            if reason is None:
                if not incomplete:
                    whys, reason = [NO_PICK], "no contestant has a pick to estimate"
                else:
                    whys = sorted({PARTIAL if r["state"] == PARTIAL else r.get("unavailable_state") or r["state"]
                                   for r in incomplete})
                    causes = {r.get("reason") for r in incomplete if r.get("reason")}
                    if len(causes) == 1 and len(incomplete) == len(players):
                        reason = causes.pop()
                    else:
                        reason = f"no complete market odds ({', '.join(whys)})"
            excluded.append({"id": question["id"], "name": question["name"], "states": whys, "reason": reason})

    ranked = bool(covered) or any(scored["current"].values())
    entries = []
    for player in players:
        mine = rows[player]
        remaining = sum(r["expected"] for r in mine if r["state"] == FULL)
        actual = scored["current"][player]
        total = actual + remaining
        entries.append({
            "player": player,
            "actual": actual,
            "expected_remaining": round(remaining, 6),
            "projected_total": round(total, 6),
            "projected_rounded": round_half_up(total),
            "rank": None,
            "covered_questions": sum(1 for r in mine if r["state"] == FULL),
            "unsettled_questions": len(unsettled),
            "oldest_observation": _iso(min(observed[player], default=None)),
            "warnings": _warnings(mine),
            "questions": [{k: (round(v, 6) if k in ("expected", "lower_bound") else v) for k, v in r.items()}
                          for r in mine],
        })

    tiebreak = None
    if ranked:
        entries, tiebreak = _rank_entries(season, entries)

    # Top-level freshness reflects the covered market-odds questions that drive totals (falling back
    # to all used market observations only when none is covered), so an aging partial market cannot
    # expire fresh covered standings.
    covered_times = [t for p in players for qid in covered for t in observed_by_q[p].get(qid, ())]
    everyone = covered_times or [t for p in players for t in observed[p]]
    oldest = min(everyone, default=None)
    return {
        "season": season.get("id"),
        "disclaimer": DISCLAIMER,
        "ranked": ranked,
        "tiebreak": tiebreak,
        "rank_note": (f"Projected standings across {len(covered)} of {len(unsettled)} unsettled question(s) "
                      f"(rounded to whole numbers)."
                      if ranked else
                      "No ranking: no unsettled questions have an estimate yet."),
        "minimum_comparable_questions": settings.min_comparable_questions,
        "unsettled_questions": [q["id"] for q in unsettled],
        "covered_questions": covered,
        "questions": [{"id": q["id"], "name": q["name"]} for q in questions],
        "excluded_questions": excluded,
        "oldest_observation": _iso(oldest),
        "stale_after": _iso(oldest and oldest + dt.timedelta(hours=settings.stale_after_hours)),
        "expires_after": _iso(oldest and oldest + dt.timedelta(hours=settings.expire_after_hours)),
        "warnings": _warnings([r for p in players for r in rows[p]]),
        "players": entries,
    }


def _rank_entries(season: dict[str, Any], entries: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict | None]:
    """Rank player entries by projected_rounded and apply glcore.apply_tiebreak."""
    order = sorted(entries, key=lambda e: -e["projected_rounded"])  # stable: ties keep season order
    rank_rows, last, rank = [], None, 0
    for i, entry in enumerate(order):
        if entry["projected_rounded"] != last:
            rank, last = i + 1, entry["projected_rounded"]
        rank_rows.append({"player": entry["player"], "points": entry["projected_rounded"], "rank": rank})
    rank_rows, _, tiebreak = glcore.apply_tiebreak(season, rank_rows)
    by_pid = {e["player"]: e for e in entries}
    return [{**by_pid[r["player"]], "rank": r["rank"]} for r in rank_rows], tiebreak


_NO_MARKET_SETTINGS = prob.Settings(
    max_spread=0.05, min_volume=100, min_open_interest=100,
    stale_after_hours=3, expire_after_hours=24, observation_window_minutes=60,
    event_sum_per_place=(0.90, 1.20), runner_up_tolerance=0.02, min_comparable_questions=1,
)


def fallback_projection(season: dict[str, Any], picks: dict | None, results: dict | None, *,
                        now: dt.datetime, event_states: Mapping[str, str] | None = None,
                        prices: dict[str, Any] | None = None) -> dict[str, Any]:
    """Non-market fallback projection for committed site/data/<ID>.json (zero market/Kalshi input).

    Uses the exact same glcore and non-market code path as `project()` (todays_value / fixed_odds),
    rounded half-up and ranked via glcore.apply_tiebreak. Refuses unrevealed seasons before reading
    any pick.
    """
    full = project(season, picks, results, None, (), _NO_MARKET_SETTINGS,
                   now=now, event_states=event_states, prices=prices)
    players_out = []
    for entry in full["players"]:
        q_out = []
        for r in entry["questions"]:
            item: dict[str, Any] = {"id": r["id"], "state": r["state"]}
            for field in ("points", "expected", "source"):
                if field in r:
                    item[field] = r[field]
            q_out.append(item)
        players_out.append({
            "player": entry["player"],
            "actual": entry["actual"],
            "expected_remaining": entry["expected_remaining"],
            "projected_total": entry["projected_total"],
            "projected_rounded": entry["projected_rounded"],
            "rank": entry["rank"] if entry["rank"] is not None else 1,
            "questions": q_out,
        })
    if not full["ranked"]:
        players_out, tiebreak = _rank_entries(season, players_out)
    else:
        tiebreak = full["tiebreak"]
    return {
        "tiebreak": tiebreak,
        "covered_questions": list(full["covered_questions"]),
        "players": players_out,
    }


def site_fallback_projection(season_dir: Path, season: dict[str, Any], registry: dict[str, Any] | None,
                             now: dt.datetime) -> dict[str, Any]:
    """Build-time non-market fallback projection for a revealed season (zero Kalshi input)."""
    require_revealed(season, now)
    states = None
    if registry:
        try:
            states = event_status.projection_states(
                registry, season["id"], event_status.load(season_dir, season["id"], registry), now)
        except ValueError:
            states = None
    return fallback_projection(
        season,
        glcore.load_json(season_dir / "picks.json", {}),
        glcore.load_json(season_dir / "results.json", {}),
        now=now,
        event_states=states,
        prices=glcore.load_json(season_dir / "prices.json"),
    )


def _iso(instant: dt.datetime | None) -> str | None:
    return instant.astimezone(dt.timezone.utc).isoformat(timespec="seconds") if instant else None


def _warnings(rows: list[dict]) -> list[str]:
    flags = {f for r in rows for f in r.get("flags") or ()}
    states = {r["state"] for r in rows}
    out = []
    if prob.STALE in flags:
        out.append("Some prices are stale.")
    if prob.CLIPPED in flags:
        out.append("A small negative runner-up chance was set to 0.")
    if flags & set(prob.SETTLEMENTS):
        out.append("Some estimates use market settlements, which are not official results.")
    if PARTIAL in states:
        out.append("Some questions have a winner price only. Their lower bounds are not in any total.")
    if UNAVAILABLE in states:
        out.append("Some questions have no usable market odds yet and count as 0.")
    if AWAITING in states:
        out.append("Some questions are awaiting certification and carry no estimate.")
    return out


# ---------------------------------------------------------------- build entry point

def load_snapshot(path: Path, season_id: str) -> list[prob.Quote] | None:
    """The quotes of a snapshot file, or None when there is no usable one."""
    if not path.exists():
        return None
    data = glcore.load_json(path)
    if not isinstance(data, dict) or data.get("season") != season_id or not isinstance(data.get("quotes"), list):
        raise ValueError(f"{path.name} is not a snapshot for season '{season_id}'")
    return [prob.quote_from_dict(row) for row in data["quotes"]]


def site_projection(season_dir: Path, season: dict[str, Any], registry: dict[str, Any] | None,
                    now: dt.datetime) -> dict[str, Any] | None:
    """What build.py may publish for a season, or None. All of these must hold: written permission
    to publish derived values (data_use), a revealed season, and a snapshot with at least one
    usable market-odds estimate. The permission and reveal checks run before any pick or snapshot
    is read. A broken snapshot or mapping withholds the projection; it never fails the site build."""
    provider = ((registry or {}).get("probability") or {}).get("provider")
    uses = sources.data_use(registry, provider)
    if not uses["publish_derived"] or not publication.publication_eligibility(season)["eligible"]:
        return None
    try:
        quotes = load_snapshot(season_dir / SNAPSHOT_FILE, season["id"])
        if quotes is None:
            return None
        settings = prob.load_settings(registry["probability"])
        mapping = market_map.load(season_dir / market_map.FILE_NAME)
        # What the event calendar knows: a finished event's prices stop being a forecast.
        states = event_status.projection_states(
            registry, season["id"], event_status.load(season_dir, season["id"], registry), now)
    except ValueError as exc:
        print(f"WARNING projections for {season.get('id')} withheld: {exc}", file=sys.stderr)
        return None
    prices = glcore.load_json(season_dir / "prices.json")
    payload = project(season, glcore.load_json(season_dir / "picks.json", {}),
                      glcore.load_json(season_dir / "results.json", {}), mapping, quotes, settings, now=now,
                      event_states=states, prices=prices)
    if not any(r["state"] in (FULL, PARTIAL) and r.get("source") == SOURCE_MARKET
               for p in payload["players"] for r in p["questions"]):
        return None
    if uses["name_attribution"]:
        payload["source_label"] = registry["providers"][provider].get("label") or registry["providers"][provider]["name"]
    return payload
