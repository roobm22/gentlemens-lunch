"""Event status: what is known about each sports and event question, before certification.

seasons/<ID>/event_status.json is written by sports_results.py and is public:

  {"schema_version": 1, "season": "GL27",
   "events": {"<registry event id>": {"category_id", "state", "last_attempt_at", "last_success_at",
              "last_error", "notes", "candidate", "flags"}}}

A candidate is a report from a third party, not a result. A question is certified only when
seasons/<ID>/results.json says "final", which Robert does by hand: no state stored here means
that, and nothing here is ever scored. This module reads no picks and uses no network.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import glcore

FILE_NAME = "event_status.json"

# What the source (or the calendar) says. "officially certified" is deliberately not one of them:
# it is read from results.json every time (see certified()).
STATES = ("scheduled", "in_progress", "preliminary", "completed", "final_available", "corrected",
          "disputed", "cancelled", "postponed", "unavailable", "awaiting_certification")
CANDIDATE_STATES = ("final_available", "corrected")  # a candidate Robert can act on
OVER_STATES = ("completed", "final_available", "corrected", "disputed", "awaiting_certification")
VALIDATION = ("valid", "needs_review", "invalid")
FLAG_TYPES = ("awaiting_certification", "manual_review", "result_due", "overdue", "postponed", "cancelled",
              "corrected", "disputed")

ENTRY_FIELDS = frozenset({"category_id", "state", "last_attempt_at", "last_success_at", "last_error",
                          "notes", "candidate", "flags"})
# "winner", "runner_up", "answer", "value", "date", "score" and "source" mean what they do in results.json.
CANDIDATE_FIELDS = frozenset({
    "competition_id", "question_id", "event_id", "winner", "runner_up", "answer", "value", "date", "score",
    "source", "source_url", "provider", "observed_at", "retrieved_at", "event_status", "evidence", "scoring",
    "validation", "conflicts", "ambiguities", "requires_manual_review"})


def instant(text: Any) -> dt.datetime | None:
    try:
        parsed = dt.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def certified(result: dict | None) -> bool:
    return str((result or {}).get("status") or "").strip().lower() == "final"


def season_events(registry: dict | None, season_id: str) -> dict[str, dict]:
    return {eid: e for eid, e in ((registry or {}).get("events") or {}).items() if e.get("season") == season_id}


def empty(season_id: str) -> dict:
    return {"schema_version": 1, "season": season_id, "events": {}}


def usable_candidate(entry: dict | None) -> dict | None:
    """A candidate that passed validation and is not in dispute."""
    entry = entry or {}
    candidate = entry.get("candidate")
    if entry.get("state") not in CANDIDATE_STATES or not candidate:
        return None
    return candidate if (candidate.get("validation") or {}).get("status") == "valid" else None


def problems(data: Any, season_id: str, registry: dict | None) -> list[str]:
    """Why a status file cannot be used. Unknown fields are refused, so nothing else can ride along."""
    if not isinstance(data, dict) or data.get("schema_version") != 1 or data.get("season") != season_id \
            or not isinstance(data.get("events"), dict) or set(data) != {"schema_version", "season", "events"}:
        return [f"{season_id} {FILE_NAME}: expected schema_version 1, season '{season_id}' and events"]
    known = season_events(registry, season_id)
    found = []
    for eid, entry in data["events"].items():
        where = f"{season_id} {FILE_NAME} events.{eid}"
        if eid not in known:
            found.append(f"{where}: not a registered event of this season")
            continue
        if not isinstance(entry, dict) or set(entry) - ENTRY_FIELDS:
            found.append(f"{where}: unknown field(s)")
            continue
        if entry.get("category_id") != known[eid]["category_id"]:
            found.append(f"{where}.category_id: differs from the registry")
        if entry.get("state") not in STATES:
            found.append(f"{where}.state: not one of {', '.join(STATES)}")
        candidate = entry.get("candidate")
        if candidate is not None:
            if not isinstance(candidate, dict) or set(candidate) - CANDIDATE_FIELDS:
                found.append(f"{where}.candidate: unknown field(s)")
            elif (candidate.get("validation") or {}).get("status") not in VALIDATION:
                found.append(f"{where}.candidate.validation: needs a status")
        flags = entry.get("flags") or []
        if not (isinstance(flags, list) and all(isinstance(f, dict) and f.get("type") in FLAG_TYPES for f in flags)):
            found.append(f"{where}.flags: unknown flag")
    return found


def load(season_dir: Path, season_id: str, registry: dict | None) -> dict:
    """The stored status, an empty one when there is no file, or ValueError when it is unusable."""
    data = glcore.load_json(season_dir / FILE_NAME)  # JSONDecodeError is a ValueError
    if data is None:
        return empty(season_id)
    found = problems(data, season_id, registry)
    if found:
        raise ValueError("; ".join(found))
    return data


def projection_states(registry: dict | None, season_id: str, status: dict, now: dt.datetime) -> dict[str, str]:
    """{category_id: scheduled | in_progress | completed} for expected_points.project.

    Left out means "no information": the projection then falls back to the season.json date. A
    "not over yet" report is believed only until the expected finish, so a stale one cannot keep
    old prices looking current.
    """
    out = {}
    for eid, event in season_events(registry, season_id).items():
        entry = (status.get("events") or {}).get(eid)
        finish = instant(event.get("expected_completion"))
        if not entry:
            if finish is not None:
                out[event["category_id"]] = "scheduled" if now < finish else "completed"
            continue
        state = entry.get("state")
        if state in OVER_STATES or entry.get("candidate"):
            mapped = "completed"
        elif state == "postponed":
            mapped = "scheduled"
        elif state in ("in_progress", "preliminary") and finish and now < finish + dt.timedelta(hours=24):
            mapped = "in_progress"
        elif state == "scheduled" and finish and now < finish:
            mapped = "scheduled"
        else:
            continue
        cid = event["category_id"]
        out[cid] = mapped
    return out


def site_event(registry: dict, event: dict, entry: dict | None) -> dict:
    """What the Schedule tab needs for one question. Built from files only, so it is deterministic;
    the page judges "now" itself."""
    entry = entry or {}
    out = {
        "date": event["expected_completion_date"],
        "date_status": event["date_status"],
        "completes_at": event["expected_completion"],
        "state": entry.get("state") or "scheduled",
        "checked_at": entry.get("last_success_at"),
    }
    if event.get("date_source_url"):
        out["source_url"] = event["date_source_url"]
    candidate = usable_candidate(entry)
    if candidate:
        provider = (registry.get("providers") or {}).get(candidate.get("provider")) or {}
        shown = {k: candidate[k] for k in ("winner", "runner_up", "answer", "value", "score", "source",
                                           "source_url", "retrieved_at")
                 if candidate.get(k) not in (None, "", [])}
        if provider.get("attribution"):
            shown["attribution"] = provider["attribution"]
        shown["corrected"] = entry.get("state") == "corrected"
        shown["needs_ruling"] = bool(candidate.get("requires_manual_review"))
        out["candidate"] = shown
    return out
