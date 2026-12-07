"""Read candidate sports results and report what is due (docs/data-sources.md#sports-events).

  python3 scripts/sports_results.py           # refresh seasons/<ID>/event_status.json
  python3 scripts/sports_results.py --check   # validate the stored files; no network

For each registered event of an open season: read the registry's third-party sources when the
calendar says so, turn a finished event into a *candidate* result, and flag what is due,
overdue or needs a person. An event without a usable source (or without its API key) is
manual: only its dates are tracked.

This job proposes nothing but candidates. It writes exactly one kind of file,
event_status.json. results.json is read (to leave certified questions alone) and never
written; picks are never read. Only Robert certifies a result.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import os
import sys
import time
import urllib.error
from pathlib import Path
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

import event_status
import fetch_prices
import glcore
import sources
import sports_providers as sp
from event_status import CANDIDATE_STATES, certified, instant

SERIES_WINS = 4  # best of seven: the NBA Finals and the World Series
DAILY = dt.timedelta(hours=20)  # "once a day" for a schedule that drifts
LEAD = {"series": dt.timedelta(days=14), "tournament": dt.timedelta(days=14)}
DEFAULT_LEAD = dt.timedelta(days=3)
FREQUENT_FOR = dt.timedelta(days=7)  # after that, an unresolved event is checked daily again
FAR_FROM_EXPECTED = dt.timedelta(days=45)


class Report(NamedTuple):
    """One source's answer in one run."""
    provider: str
    observation: dict | None
    candidate: dict | None
    error: str | None


def iso(when: dt.datetime) -> str:
    return when.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- what the games say

def observation(status: str, **extra: Any) -> dict:
    return {"status": status, "ambiguities": [], **extra}


def unavailable(reason: str) -> dict:
    return observation("unavailable", error=reason)


def _day(game: sp.Game, zone: ZoneInfo) -> dt.date | None:
    """The game's date where the event is played, so a late US evening is not the next UTC day."""
    return game.start.astimezone(zone).date() if game.start else game.day


def _line(game: sp.Game, first: int = 0) -> str:
    a, b = first, 1 - first
    if None in game.scores:
        return f"{game.teams[a]} v {game.teams[b]}"
    return f"{game.teams[a]} {game.scores[a]}, {game.teams[b]} {game.scores[b]}"


def _winner(game: sp.Game) -> tuple[int | None, str | None]:
    """(index of the winner, why it cannot be told)."""
    home, away = game.scores
    by_score = None if home is None or away is None or home == away else (0 if home > away else 1)
    if game.winner is not None:
        if by_score is not None and by_score != game.winner:
            return None, "the source's winner and its score disagree"
        return game.winner, None
    if home is None or away is None:
        return None, "the game is marked final without a score"
    if home == away:
        return None, "the final score is a tie"
    return by_score, None


def _title_game(games: list[sp.Game], zone: ZoneInfo, expected: dt.date) -> dict:
    on_date = [g for g in games if _day(g, zone) == expected]
    notes = []
    if len(on_date) == 1:
        game = on_date[0]
    elif not on_date and len(games) == 1:
        game = games[0]
        notes.append(f"The source dates this game {_day(game, zone)}, not {expected}: a schedule change?")
    else:
        return unavailable(f"{len(on_date or games)} games match; cannot tell which one decides the question")
    if not all(game.teams):
        return unavailable("the source does not name both teams yet")
    day = _day(game, zone)
    base = {"date": day.isoformat() if day else None, "ambiguities": notes,
            "observed_at": iso(game.updated_at) if game.updated_at else None}
    if game.status in (sp.SCHEDULED, sp.POSTPONED, sp.CANCELLED):
        return observation(game.status, **base)
    if game.status == sp.IN_PROGRESS:
        return observation("in_progress", **base)
    if game.status != sp.FINAL:  # interrupted or unrecognized: a score, if any, is not final
        if any(s is not None for s in game.scores):
            return observation("preliminary", **base)
        return unavailable("the source reports a status this job does not understand")
    winner, problem = _winner(game)
    if problem:
        return observation("completed", **{**base, "ambiguities": notes + [problem]})
    loser = 1 - winner
    score = None if None in game.scores else f"{game.scores[winner]}-{game.scores[loser]}"
    if score and game.note:
        score = f"{score} ({game.note})"
    return observation("final", winner=game.teams[winner], runner_up=game.teams[loser], score=score,
                       evidence=f"{_line(game, winner)} (final{', ' + game.note if game.note else ''})",
                       awarded="awarded" in game.note, **base)


def _series(games: list[sp.Game], zone: ZoneInfo, expected: dt.date) -> dict:
    teams = sorted({name for g in games for name in g.teams})
    if len(teams) != 2 or not all(teams):
        return unavailable(f"the final series should have two teams; the source lists {len(teams)}")
    wins, last = dict.fromkeys(teams, 0), None
    for game in sorted((g for g in games if g.status == sp.FINAL), key=lambda g: _day(g, zone) or dt.date.min):
        winner, problem = _winner(game)
        if problem:
            return observation("completed", ambiguities=[f"A series game: {problem}."])
        wins[game.teams[winner]] += 1
        last = game
    first, second = sorted(teams, key=lambda t: -wins[t])
    tally = f"{wins[first]}-{wins[second]}"
    if wins[first] > SERIES_WINS or wins[second] >= SERIES_WINS:
        return observation("completed", ambiguities=[f"Series tally {tally} is impossible in a best of seven."])
    if wins[first] == SERIES_WINS:
        day = _day(last, zone)
        return observation("final", winner=first, runner_up=second, score=tally,
                           date=day.isoformat() if day else None,
                           observed_at=iso(last.updated_at) if last.updated_at else None,
                           evidence=f"Series {tally}; deciding game {_line(last)} on {day}")
    if wins[first] or any(g.status in (sp.IN_PROGRESS, sp.INTERRUPTED) for g in games):
        return observation("in_progress", evidence=f"Series {tally}")
    states = {g.status for g in games}
    if states in ({sp.POSTPONED}, {sp.CANCELLED}):
        return observation(states.pop())
    return observation("scheduled")


def _first_game(games: list[sp.Game], zone: ZoneInfo, expected: dt.date) -> dict:
    """The date (Eastern) of the first completed regular-season game."""
    dated = [g for g in games if _day(g, zone)]
    played = sorted((g for g in dated if g.status == sp.FINAL), key=lambda g: _day(g, zone))
    if not played:
        states = {g.status for g in dated}
        if sp.IN_PROGRESS in states:
            return observation("in_progress")
        if sp.SCHEDULED in states:
            return observation("scheduled")
        if states in ({sp.POSTPONED}, {sp.CANCELLED}):
            return observation(states.pop())
        return unavailable("the source lists no regular-season game yet")
    first = _day(played[0], zone)
    notes = []
    if first <= expected - dt.timedelta(days=14):
        notes.append("The first game found is at the start of the dates searched: check for an earlier one.")
    if any(_day(g, zone) < first for g in dated):
        notes.append("An earlier game was not completed: Robert decides whether it counts.")
    if first != expected:
        notes.append(f"The first game was {first}, not {expected}.")
    return observation("final", value=first.isoformat(), date=first.isoformat(), ambiguities=notes,
                       evidence=f"{_line(played[0])} on {first}")


ASSESSORS = {"title_game": _title_game, "series": _series, "first_game": _first_game}


def assess(kind: str, games: list[sp.Game], event: dict) -> dict:
    """What one source's games mean for one event. Only status "final" can become a candidate."""
    season = [g for g in games if g.season == event["competition_season"]]
    if not season:
        return unavailable("the source answered for a different season" if games
                           else "the source lists no matching game yet")
    return ASSESSORS[kind](season, ZoneInfo(event["timezone"]),
                           dt.date.fromisoformat(event["expected_completion_date"]))


# ---------------------------------------------------------------- candidates

def known_ballot_options(root: Path, season_id: str) -> dict[str, list[str]]:
    """Public ballot option lists from site/data/<ID>-inputs.json, if present. Reads no picks."""
    data = glcore.load_json(root / "site" / "data" / f"{season_id}-inputs.json")
    if not isinstance(data, dict):
        return {}
    out: dict[str, list[str]] = {}
    for cid, spec in data.items():
        if not isinstance(spec, dict) or not isinstance(spec.get("options"), list):
            continue
        names = [o["name"] if isinstance(o, dict) and isinstance(o.get("name"), str) else o
                 for o in spec["options"]]
        names = [n.strip() for n in names if isinstance(n, str) and n.strip()]
        if names:
            out[cid] = names
    return out


def canonical_name(raw: Any, cat: dict, table: dict | None = None,
                   options: list[str] | None = None) -> tuple[str | None, str | None]:
    """(the pool's spelling, problem). Exact matches only: the reviewed name table, the question's
    choices (or public ballot options) and the alias files, ignoring case and accents. Nothing is guessed."""
    text = str(raw or "").strip()
    if not text:
        return None, "no name reported"
    key = glcore.match_key(text)
    mapped = {name for spelling, name in (table or {}).items() if glcore.match_key(spelling) == key}
    if len(mapped) > 1:
        return None, f"'{text}' maps to more than one name"
    name = mapped.pop() if mapped else text
    choices = cat.get("choices") or options
    if not choices:
        return glcore.canon(name, cat), None
    matches = [c for c in choices if glcore.same(name, c, cat)]
    if len(matches) != 1:
        return None, f"'{text}' is not one of the question's choices"
    return matches[0], None


def build_candidate(season_id: str, cat: dict, event: dict, source: dict, seen: dict,
                    now: dt.datetime, options: list[str] | None = None) -> dict:
    """A proposed result with its validation. `source` is {"provider", "label", "url", "names",
    "market"}; `seen` is a final observation. Nothing is scored and no pick is involved."""
    invalid, review = [], []
    notes = list(seen.get("ambiguities") or [])
    out = {"competition_id": season_id, "question_id": cat["id"], "event_id": event["event_id"],
           "source": source["label"], "source_url": source["url"], "provider": source["provider"],
           "observed_at": seen.get("observed_at"), "retrieved_at": iso(now), "event_status": "completed",
           "date": seen.get("date"), "score": seen.get("score"), "evidence": seen.get("evidence"),
           "conflicts": []}

    def name(raw, label):
        if raw in (None, "", []):
            invalid.append(f"no {label} reported")
            return None
        found, problem = canonical_name(raw, cat, source.get("names"), options)
        if problem:
            review.append(problem)
            return str(raw)  # kept as reported, for the person who reviews it
        return found

    if source.get("market"):
        invalid.append("a prediction market is not a source of sporting results")
    if seen.get("status") != "final":
        invalid.append("the event is not reported as final")
    points = cat.get("points")
    scoring: list[tuple[Any, str]] = []
    if cat.get("type") == "winner_runnerup":
        runner = seen.get("runner_up")
        runners = runner if isinstance(runner, list) else [runner]
        out["winner"] = name(seen.get("winner"), "winner")
        found = [name(r, "runner-up") for r in runners]
        out["runner_up"] = found if len(found) > 1 else found[0]
        if len(found) > 1:
            notes.append("Players tied for 2nd: everyone tied counts.")
        if out["winner"] is not None and any(glcore.same(out["winner"], r, cat) for r in found):
            invalid.append("the winner is also listed as runner-up")
        scoring = list(zip(points, ("winner", "runner_up")))
    elif cat.get("type") == "exact":
        out["answer"] = name(seen.get("answer"), "answer")
        scoring = [(points[0] if isinstance(points, list) else points, "answer")]
    elif cat.get("type") == "closest" and cat.get("unit") == "date":
        day = glcore.to_date(seen.get("value"))
        out["value"] = day.isoformat() if day else None
        if not day:
            invalid.append("no date reported")
        scoring = [(points, "value")]
    else:
        invalid.append(f"this result does not fit a '{cat.get('type')}' question")
    out["scoring"] = [{"points": p, "field": field, "answer": out.get(field)} for p, field in scoring]

    day = glcore.to_date(out["date"])
    if day and abs(day - dt.date.fromisoformat(event["expected_completion_date"])) > FAR_FROM_EXPECTED:
        invalid.append("dated far from the expected date: another season or event?")
    if seen.get("awarded"):
        review.append("the result was awarded rather than played")
    free_text_reminder = None
    if cat.get("type") in ("winner_runnerup", "exact") and not cat.get("choices"):
        free_text_reminder = "Free-text question: check the pool's spelling of these names before certifying."
        if not options:
            notes.append(free_text_reminder)
    notes += event.get("unresolved") or []

    status = "invalid" if invalid else "needs_review" if review else "valid"
    out["validation"] = {"status": status, "problems": invalid + review}
    # When ballot options verified every reported name, keep the free-text spelling reminder in
    # ambiguities for the reviewer without blocking a draft proposal PR on its own.
    out["requires_manual_review"] = bool(invalid or review or notes)
    out["ambiguities"] = notes + ([free_text_reminder] if free_text_reminder and options else [])
    return out


def _answer(candidate: dict) -> tuple:
    def key(value):
        if isinstance(value, list):
            return tuple(sorted(glcore.match_key(v) for v in value))
        return None if value is None else glcore.match_key(value)
    return tuple(key(candidate.get(f)) for f in ("winner", "runner_up", "answer", "value"))


def _summary(candidate: dict, kind: str) -> dict:
    return {"kind": kind, **{f: candidate[f] for f in ("provider", "winner", "runner_up", "answer", "value",
                                                       "score", "retrieved_at") if candidate.get(f) is not None}}


# ---------------------------------------------------------------- merging a run into the stored entry

def merge(previous: dict, reports: list[Report], now: dt.datetime) -> dict:
    """The new entry. A failed or empty read never removes what a successful one recorded."""
    entry = copy.deepcopy(previous)
    entry["last_attempt_at"] = iso(now)
    good = [r for r in reports if r.observation and r.observation["status"] != "unavailable"]
    errors = [f"{r.provider}: {r.error or (r.observation or {}).get('error')}" for r in reports if r not in good]
    entry["last_error"] = "; ".join(errors) or None
    if not good:
        entry.setdefault("state", "unavailable")
        return entry
    entry["last_success_at"] = iso(now)
    before = previous.get("candidate")
    if errors and previous.get("state") == "disputed":
        return entry  # a dispute is not settled by one side going quiet
    finals = [copy.deepcopy(r.candidate) for r in good if r.candidate]
    finals.sort(key=lambda c: c["validation"]["status"] != "valid")

    if not finals:
        seen = good[0].observation
        entry["notes"] = list(seen.get("ambiguities") or [])
        if before:  # it was reported final and now is not
            entry["state"] = "disputed"
            entry["candidate"] = {**before, "requires_manual_review": True, "conflicts": [
                {"kind": "retracted", "provider": good[0].provider, "reports": seen["status"]}]}
        else:
            entry["state"], entry["candidate"] = seen["status"], None
        return entry

    chosen = next((c for c in finals if before and c["provider"] == before["provider"]), finals[0])
    conflicts = [_summary(c, "disagrees") for c in finals if c is not chosen and _answer(c) != _answer(chosen)]
    corrected = False
    # Only a report that had passed validation can be corrected or contradicted.
    if before and before["validation"]["status"] == "valid":
        same_source = before["provider"] == chosen["provider"]
        changed = _answer(before) != _answer(chosen) or (same_source and before.get("score") != chosen.get("score"))
        earlier = [c for c in before.get("conflicts") or [] if c.get("kind") == "replaced"]
        if not changed:
            chosen["retrieved_at"], chosen["observed_at"] = before["retrieved_at"], before.get("observed_at")
            corrected = previous.get("state") == "corrected" or bool(earlier)
            conflicts += earlier
        elif same_source:
            corrected = True
            conflicts += earlier + [_summary(before, "replaced")]
        else:
            conflicts.append(_summary(before, "disagrees"))
    chosen["conflicts"] = conflicts
    chosen["requires_manual_review"] = chosen["requires_manual_review"] or bool(conflicts) or corrected
    if any(c["kind"] == "disagrees" for c in conflicts):
        entry["state"] = "disputed"
    elif chosen["validation"]["status"] != "valid":
        entry["state"] = "completed"
    else:
        entry["state"] = "corrected" if corrected else "final_available"
    entry["candidate"], entry["notes"] = chosen, []
    return entry


# ---------------------------------------------------------------- calendar

def finish_of(event: dict) -> dt.datetime:
    return instant(event["expected_completion"])


def due_to_check(event: dict, entry: dict, now: dt.datetime) -> bool:
    """Skip far-off events; daily as the finish nears; every run from the expected finish until a
    candidate is final (for a week), then daily to catch corrections."""
    finish = finish_of(event)
    if now < finish - LEAD.get(event["format"], DEFAULT_LEAD):
        return False
    last = instant(entry.get("last_attempt_at"))
    if last is None:
        return True
    if now < finish or event_status.usable_candidate(entry) or now >= finish + FREQUENT_FOR:
        return now - last >= DAILY
    return True


def apply_calendar(entry: dict, event: dict, now: dt.datetime) -> dict:
    """For an event with no source (it was never read): once a confirmed date has passed, its
    result is awaited. What a source reported, or failed to report, is left as it is."""
    state = entry.get("state")
    if not entry.get("last_attempt_at") and state in (None, "scheduled", "awaiting_certification"):
        passed = now >= finish_of(event) and event["date_status"] == "confirmed"
        entry["state"] = "awaiting_certification" if passed else "scheduled"
    return entry


def flags_for(entry: dict, event: dict, now: dt.datetime) -> list[dict]:
    """What a person should look at. A flag keeps the time it was first raised."""
    finish, state = finish_of(event), entry.get("state")
    usable = event_status.usable_candidate(entry)
    candidate = entry.get("candidate") or {}
    found: list[tuple[str, str]] = []
    if usable:
        found.append(("awaiting_certification", "A reported result is waiting for Robert's certification."))
    review = list(entry.get("notes") or [])
    if candidate.get("requires_manual_review"):
        review += (candidate.get("validation") or {}).get("problems") or []
        review += candidate.get("ambiguities") or []
    if review:
        found.append(("manual_review", " ".join(dict.fromkeys(review))))
    if not usable and now >= finish:
        late = now >= finish + dt.timedelta(hours=event["freshness"]["max_age"])
        doubt = "" if event["date_status"] == "confirmed" else f" The date is {event['date_status']}."
        where = event.get("official_result_url") or "the sources in the registry"
        found.append(("overdue" if late else "result_due",
                      f"Expected to finish by {event['expected_completion']} with no final candidate. "
                      f"Check {where}.{doubt}"))
    texts = {"postponed": "The source reports a postponement.", "cancelled": "The source reports a cancellation.",
             "corrected": "The source changed an earlier final report.",
             "disputed": "Reports disagree or a final report was withdrawn."}
    if state in texts:
        found.append((state, texts[state]))
    raised = {f["type"]: f.get("raised_at") for f in entry.get("flags") or []}
    return [{"type": kind, "detail": detail, "raised_at": raised.get(kind) or iso(now)} for kind, detail in found]


# ---------------------------------------------------------------- runner

def describe(error: Exception) -> str:
    """Safe to publish: never the request, its headers or the response body."""
    if isinstance(error, urllib.error.HTTPError):
        return f"HTTP {error.code}"
    if isinstance(error, sp.FetchError):
        return str(error)
    return type(error).__name__


def read_source(registry: dict, season_id: str, cat: dict, event: dict, spec: dict, key: str,
                now: dt.datetime, get, sleep, options: list[str] | None = None) -> Report:
    pid = spec["provider"]
    adapter = sp.ADAPTERS[spec["adapter"]]
    try:
        url = adapter.url(event, spec.get("params") or {})
        games = fetch_prices.with_retry(lambda: adapter.parse(get(url, adapter.header(key))), sleep)
        seen = assess(adapter.kind, games, event)
        candidate = None
        if seen["status"] == "final":
            provider = registry["providers"][pid]
            market = (pid == (registry.get("probability") or {}).get("provider")) or "data_use" in provider
            source = {"provider": pid, "label": provider.get("label") or provider["name"],
                      "url": provider["url"], "names": spec.get("names"), "market": market}
            candidate = build_candidate(season_id, cat, event, source, seen, now, options=options)
        return Report(pid, seen, candidate, None)
    except Exception as e:  # noqa: BLE001 (one source's failure must not stop the others)
        return Report(pid, None, None, describe(e))


def ready_sources(registry: dict, event: dict, env: dict) -> list[tuple[dict, str]]:
    """(source, key) for each registered source whose key is configured."""
    ready = []
    for spec in event.get("retrieval") or []:
        auth = registry["providers"][spec["provider"]]["authentication"]
        key = env.get(auth.get("secret_name", ""), "") if auth.get("type") == "free_api_key" else ""
        if key or auth.get("type") == "none":
            ready.append((spec, key))
    return ready


def refresh(registry: dict, season: dict, results: dict, status: dict, now: dt.datetime, env: dict,
            get=sp.get_json, sleep=time.sleep, known_options: dict[str, list[str]] | None = None) -> dict:
    """The new status for one season. Nothing is read from or written to disk; `results` is only
    consulted, to leave certified, cancelled and postponed questions alone."""
    sid = season["id"]
    categories = {c["id"]: c for c in season["categories"]}
    known_options = known_options or {}
    out = copy.deepcopy(status)
    for eid, event in event_status.season_events(registry, sid).items():
        cat = categories[event["category_id"]]
        previous = out["events"].get(eid) or {}
        result = (results or {}).get(cat["id"])
        if certified(result) or glcore.suspended_status(cat, result):
            if previous:
                out["events"][eid] = {**previous, "flags": []}  # the commissioner has ruled
            continue
        entry = copy.deepcopy(previous)
        ready = ready_sources(registry, event, env)
        if ready and due_to_check(event, entry, now):
            options = known_options.get(cat["id"])
            reports = [read_source(registry, sid, cat, event, spec, key, now, get, sleep, options=options)
                       for spec, key in ready]
            entry = merge(entry, reports, now)
        entry = apply_calendar(entry, event, now)
        entry["flags"] = flags_for(entry, event, now)
        if entry.get("last_attempt_at") or entry["flags"] or entry["state"] != "scheduled" or previous:
            out["events"][eid] = {
                "category_id": cat["id"], "state": entry["state"],
                "last_attempt_at": entry.get("last_attempt_at"), "last_success_at": entry.get("last_success_at"),
                "last_error": entry.get("last_error"), "notes": entry.get("notes") or [],
                "candidate": entry.get("candidate"), "flags": entry["flags"]}
    return out


def material(status: dict) -> str:
    """Everything worth saving between daily runs: not the check times."""
    events = {}
    for eid, entry in status.get("events", {}).items():
        candidate = {k: v for k, v in (entry.get("candidate") or {}).items()
                     if k not in ("retrieved_at", "observed_at")}
        events[eid] = [entry.get("state"), candidate, entry.get("notes"),
                       [(f["type"], f["detail"]) for f in entry.get("flags") or []]]
    return json.dumps(events, sort_keys=True)


def report(registry: dict, season: dict, results: dict, status: dict, env: dict) -> tuple[list[str], list[str]]:
    """(run summary, warnings). Names no winner and no pick."""
    sid = season["id"]
    lines = [f"## Sports and event results {sid}", "",
             "Candidates only: a result counts when Robert records it as final in results.json.", "",
             "| Question | Expected (date status) | State | Source | Last successful check | Flags |",
             "| --- | --- | --- | --- | --- | --- |"]
    warnings = []
    for eid, event in event_status.season_events(registry, sid).items():
        cid = event["category_id"]
        entry = status["events"].get(eid) or {}
        done = certified((results or {}).get(cid))
        flags = [f["type"] for f in entry.get("flags") or []]
        source = ", ".join(s["provider"] for s, _ in ready_sources(registry, event, env)) or (
            "manual (no key)" if event.get("retrieval") else "manual")
        state = "officially certified" if done else (entry.get("state") or "scheduled").replace("_", " ")
        lines.append(f"| {cid} | {event['expected_completion_date']} ({event['date_status']}) | {state} "
                     f"| {source} | {entry.get('last_success_at') or '—'} | {', '.join(flags) or '—'} |")
        warnings += [f"{sid} {cid}: {f['type']}: {f['detail']}" for f in entry.get("flags") or []]
        if entry.get("last_error"):
            warnings.append(f"{sid} {cid}: last read failed: {entry['last_error']}")
    return lines, warnings


def save_status(season_dir: Path, data: dict) -> None:
    """The only file this module writes, replaced in one step."""
    target = season_dir / event_status.FILE_NAME
    partial = target.with_name(target.name + ".tmp")
    partial.write_text(glcore.json_text(data), encoding="utf-8")
    os.replace(partial, target)


def open_seasons(registry: dict, root: Path) -> list[tuple[str, Path, dict]]:
    found = []
    for sid in registry.get("seasons") or []:
        season_dir = root / "seasons" / sid
        season = glcore.load_json(season_dir / "season.json")
        if season and season.get("status") != "final" and event_status.season_events(registry, sid):
            found.append((sid, season_dir, season))
    return found


def check(root: Path) -> list[str]:
    registry = sources.load_registry(root / sources.REGISTRY_NAME)
    errors = []
    for season_dir in sorted((root / "seasons").glob("GL*")):
        try:
            event_status.load(season_dir, season_dir.name, registry)
        except ValueError as e:
            errors.append(str(e))
    return errors


def run(root: Path, now: dt.datetime, env: dict, get=sp.get_json, sleep=time.sleep) -> bool:
    """Refresh every open season. Returns True when something beyond check times changed."""
    registry = sources.load_registry(root / sources.REGISTRY_NAME)
    summary, changed = [], False
    for sid, season_dir, season in open_seasons(registry, root):
        # An unusable stored file stops the run before anything is overwritten.
        status = event_status.load(season_dir, sid, registry)
        results = glcore.load_json(season_dir / "results.json", {}) or {}
        new = refresh(registry, season, results, status, now, env, get, sleep,
                      known_options=known_ballot_options(root, sid))
        found = event_status.problems(new, sid, registry)
        if found:
            raise ValueError("; ".join(found))
        if new != status:
            save_status(season_dir, new)
        changed = changed or material(new) != material(status)
        lines, warnings = report(registry, season, results, new, env)
        summary += lines + [""]
        for warning in warnings:
            print("::warning::" + warning.replace("\n", " "))
    text = "\n".join(summary) + "\n"
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(text)
    else:
        print(text)
    if env.get("GITHUB_OUTPUT"):
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(f"changed={'true' if changed else 'false'}\n")
    return changed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="validate stored status files; no network")
    ap.add_argument("--root", type=Path, default=glcore.ROOT)
    args = ap.parse_args(argv)
    if args.check:
        errors = check(args.root)
        for error in errors:
            print(f"ERROR {error}", file=sys.stderr)
        if not errors:
            print(f"{event_status.FILE_NAME}: ok")
        return 1 if errors else 0
    run(args.root, dt.datetime.now(dt.timezone.utc), dict(os.environ))
    return 0


if __name__ == "__main__":
    sys.exit(main())
