"""Expected points and projected standings (docs/phase6-data-automation-plan.md §6.3).

A projection, not a score. Official points come from the one scorer (glcore.py) for questions
certified "final" in results.json; this module only adds probability-weighted points under each
question's own rule, and writes nothing to results, standings or archives.

Privacy: a contestant's expected points plus public prices reveal their pick. `project` and
`site_projection` therefore refuse a season that publication.py does not clear, and there is no
switch that skips the check. Picks are never printed or logged, and no message quotes one.
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping
from zoneinfo import ZoneInfo

import event_status
import glcore
import market_map
import probabilities as prob
import publication
import sources
from publication import PrivacyViolationError

SETTLEMENT_NOTE = "uses a market settlement, which is not an official result"
DECIDED_NOTE = "a market has settled this question and the result is not certified yet"
DISCLAIMER = ("Projection from prediction-market prices: not official; points are awarded only from "
              "certified results.")
SNAPSHOT_FILE = "probability_snapshot.json"  # never tracked by Git
EVENT_STATES = ("scheduled", "in_progress", "completed")
EASTERN = ZoneInfo("America/New_York")

# A contestant's state on one question.
SETTLED = "settled"
CANCELLED = "cancelled"
AWAITING = "awaiting_certification"
FULL = "full"                # every scoring tier has a probability
PARTIAL = "partial"          # winner tier only: a lower bound, never in a total
UNAVAILABLE = "unavailable"
NO_PICK = "no_pick"          # a certain 0, not a missing probability
WITHDRAWN = "withdrawn"      # a certain 0
KNOWN_ZERO = (NO_PICK, WITHDRAWN)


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
    """The question's own points: [winner, runner-up] or [answer]. None when unsupported."""
    points = cat.get("points")
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    if cat.get("type") == "winner_runnerup":
        return list(points) if isinstance(points, list) and len(points) == 2 and all(map(number, points)) else None
    if cat.get("type") == "exact":
        value = points[0] if isinstance(points, list) and points else points
        return [value] if number(value) else None
    return None


def _question_status(cat: dict, result: dict | None, event_state: str | None,
                     now: dt.datetime) -> tuple[str, str | None]:
    """settled | cancelled | postponed | unsupported | awaiting_certification | open, with a reason."""
    suspended = glcore.suspended_status(cat, result)
    if suspended:
        return suspended, f"the question is {suspended}"
    result = result or {}
    if str(result.get("status") or "").lower() == "final":
        return SETTLED, None
    if _tier_points(cat) is None:
        return "unsupported", f"no expected-points rule for a '{cat.get('type')}' question with these points"
    if event_state == "completed":
        return AWAITING, "the event is over and the result is not certified yet"
    if any(result.get(k) not in (None, "", []) for k in ("winner", "runner_up", "answer")):
        return AWAITING, "a result is recorded but not certified yet"
    if event_state is None and cat.get("date") and str(cat["date"])[:10] < now.astimezone(EASTERN).date().isoformat():
        return AWAITING, "the event date has passed and the result is not certified yet"
    return "open", None


class _Priced:
    """The market side of one open question, evaluated once for every contestant."""

    def __init__(self, cat: dict, mapping: dict | None, problems: Iterable[market_map.Problem],
                 quotes: Mapping, settings: prob.Settings, now: dt.datetime):
        self.settings = settings
        self.decided = False  # the winner or answer market settled "yes": nothing left to forecast
        self.failure: tuple[str, str] | None = None
        self.top: prob.Event | None = None
        self.finalists: list[prob.Event] = []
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

        markets = market_map.markets_of(entry[tier_name])
        self.top = prob.evaluate_event(markets, quotes, 1, settings, now)
        self.answers = list(markets)
        self.decided = any(p.state == prob.SETTLED_YES for p in self.top.own.values())
        if cat["type"] != "winner_runnerup":
            return
        broken = [p for p in mine if p.tier == "runner_up"]
        if broken:
            self.runner_up_failure = (broken[0].state, "the runner-up mapping is invalid")
        elif "runner_up" not in entry:
            self.runner_up_failure = (prob.MISSING_MARKET, "no runner-up market is mapped")
        else:
            self.finalists = [
                prob.evaluate_event(market_map.markets_of(s), quotes,
                                    market_map.FINALIST_SOURCES[s["outcome"]][0], settings, now)
                for s in entry["runner_up"]["sources"]]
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

    def runner_up(self, cat: dict, answer: str, win: prob.Probability) -> prob.Probability:
        if self.runner_up_failure:
            return prob.unavailable(*self.runner_up_failure)
        for event in self.finalists:
            found = market_map.matching_answers(cat, answer, event.outcomes)
            if found:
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
    """One contestant's row for an open question, and the probabilities it used."""
    if priced.failure:
        return _row(UNAVAILABLE, priced.failure[1], unavailable_state=priced.failure[0]), []
    found = market_map.matching_answers(cat, pick, priced.answers)
    if len(found) != 1:  # never guessed
        return _row(UNAVAILABLE, "the pick does not match exactly one market; it needs a reviewed mapping",
                    unavailable_state=prob.AMBIGUOUS_MAPPING), []
    answer = found[0]
    own = priced.top.own[answer]
    if own.state in (prob.CLOSED_MARKET, prob.SETTLED_MARKET) and prob.NOT_OPEN not in own.flags:
        return _row(AWAITING, "the market has closed and the result is not certified yet"), []
    win = priced.top.outcomes[answer]
    if not win.usable:
        return _row(UNAVAILABLE, win.reason, unavailable_state=win.state), []

    points = _tier_points(cat)
    used = [win]
    if cat["type"] == "exact":
        return _row(FULL, _note(used), expected=points[0] * win.value, flags=_flags(used)), used
    second = priced.runner_up(cat, answer, win)
    if not second.usable:
        reason = "; ".join(filter(None, (f"winner tier only: {second.reason}", _note(used))))
        return _row(PARTIAL, reason, lower_bound=points[0] * win.value,
                    unavailable_state=second.state, flags=_flags(used)), used
    used.append(second)
    return _row(FULL, _note(used), expected=points[0] * win.value + points[1] * second.value,
                flags=_flags(used)), used


def _note(used: list[prob.Probability]) -> str | None:
    """The label for an estimate that rests on a market settlement."""
    return SETTLEMENT_NOTE if any(f in prob.SETTLEMENTS for p in used for f in p.flags) else None


# ---------------------------------------------------------------- season

def project(season: dict[str, Any], picks: dict | None, results: dict | None, mapping: dict | None,
            quotes: Iterable[prob.Quote], settings: prob.Settings, *, now: dt.datetime,
            event_states: Mapping[str, str] | None = None) -> dict[str, Any]:
    """The projection for a revealed season. Raises PrivacyViolationError before reading a pick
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
        priced = (_Priced(cat, mapping, problems, by_market, settings, now) if status == "open" else None)
        if priced and priced.decided:
            status, reason = AWAITING, DECIDED_NOTE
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
                row, used = _estimate(cat, pick, priced)
            elif status == AWAITING:
                row = _row(AWAITING, reason)
            else:
                row = _row(UNAVAILABLE, reason, unavailable_state=status)
            rows[player].append({"id": cid, **row})
            times = [p.observed_at for p in used]
            observed[player] += times
            if times:
                observed_by_q[player][cid] = times
        questions.append({"id": cid, "name": cat.get("name", cid), "status": status, "reason": reason})

    # The comparable set: unresolved questions every contestant has full (or certain-zero) data for.
    unsettled = [q for q in questions if q["status"] not in (SETTLED, CANCELLED)]
    covered = []
    for question in unsettled:
        states = [r["state"] for p in players for r in rows[p] if r["id"] == question["id"]]
        if (question["status"] == "open" and FULL in states
                and all(s == FULL or s in KNOWN_ZERO for s in states)):
            covered.append(question["id"])

    excluded = []
    for question in unsettled:
        if question["id"] in covered:
            continue
        reason = question["reason"]
        whys = [question["status"]]  # short codes the site turns into plain words
        if reason is None:
            found = [r for p in players for r in rows[p] if r["id"] == question["id"]
                     and r["state"] not in (FULL, *KNOWN_ZERO)]
            whys = sorted({r.get("unavailable_state") or r["state"] for r in found})
            if not whys:
                whys, reason = [NO_PICK], "no contestant has a pick to estimate"
            else:
                reason = f"not every contestant has complete data ({', '.join(whys)})"
                whys = sorted({PARTIAL if r["state"] == PARTIAL else r.get("unavailable_state") or r["state"]
                               for r in found})
                causes = {r.get("reason") for r in found}
                if len(causes) == 1 and len(found) == len(players):
                    reason += f": {causes.pop()}"  # the same cause for everyone
        excluded.append({"id": question["id"], "name": question["name"], "states": whys, "reason": reason})

    minimum = settings.min_comparable_questions
    ranked = len(covered) >= minimum
    entries = []
    for player in players:
        mine = rows[player]
        remaining = sum(r["expected"] for r in mine if r["id"] in covered)
        actual = scored["current"][player]
        entries.append({
            "player": player,
            "actual": actual,
            "expected_remaining": round(remaining, 6),
            "projected_total": round(actual + remaining, 6),
            "rank": None,
            "covered_questions": len(covered),
            "unsettled_questions": len(unsettled),
            "oldest_observation": _iso(min(observed[player], default=None)),
            "warnings": _warnings(mine),
            "questions": [{k: (round(v, 6) if k in ("expected", "lower_bound") else v) for k, v in r.items()}
                          for r in mine],
        })
    if ranked:
        entries.sort(key=lambda e: -e["projected_total"])  # stable: ties keep season order
        for i, entry in enumerate(entries):
            tied = i and entry["projected_total"] == entries[i - 1]["projected_total"]
            entry["rank"] = entries[i - 1]["rank"] if tied else i + 1

    # Top-level freshness reflects the covered questions that drive totals (falling back to all
    # used observations only when no question is covered), so an aging partial market cannot
    # expire fresh covered standings.
    covered_times = [t for p in players for qid in covered for t in observed_by_q[p].get(qid, ())]
    everyone = covered_times or [t for p in players for t in observed[p]]
    oldest = min(everyone, default=None)
    return {
        "season": season.get("id"),
        "disclaimer": DISCLAIMER,
        "ranked": ranked,
        "rank_note": (f"Ranked on {len(covered)} unsettled question(s) that every contestant has complete data for."
                      if ranked else
                      f"No ranking: {len(covered)} unsettled question(s) have complete data for everyone, "
                      f"below the minimum of {minimum}."),
        "minimum_comparable_questions": minimum,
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
        out.append("Some questions have no usable estimate and are not in any total.")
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
    estimate. The permission and reveal checks run before any pick or snapshot is read.
    A broken snapshot or mapping withholds the projection; it never fails the site build."""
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
    payload = project(season, glcore.load_json(season_dir / "picks.json", {}),
                      glcore.load_json(season_dir / "results.json", {}), mapping, quotes, settings, now=now,
                      event_states=states)
    if not any(r["state"] in (FULL, PARTIAL) for p in payload["players"] for r in p["questions"]):
        return None
    if uses["name_attribution"]:
        payload["source_label"] = registry["providers"][provider].get("label") or registry["providers"][provider]["name"]
    return payload
