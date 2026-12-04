"""Compare rule-bearing question settings between D1 and seasons/<ID>/season.json.

The season file is the reviewed source; D1 holds what contestants were shown
and what the Worker enforces. They must agree on every rule-bearing field:

  question ids, types, prompts, point values, choices, units, ranking items,
  question-scoped answer aliases, settlement text, live market sources,
  per-question cutoffs, the roster and the competition cutoff.

A difference is allowed only when season.json records a matching approved
amendment:

  "rule_amendments": [
    {"question_id": "fed_rate", "field": "settles", "approved_by": "Robert",
     "approved_at": "2027-03-01T15:00:00Z", "reason": "...",
     "season_value": "<normalized season.json value>", "d1_value": "<normalized D1 value>"}

The two values are the normalized values this script prints for the drift, so
the amendment covers exactly that change and not any later edit.
  ]

Usage (read-only):
  python scripts/rule_config.py --season GL27 --api https://api.molinagentlemen.us
  python scripts/rule_config.py --season GL27 --d1-export /path/outside/repo/export.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import glcore
import publication

RULE_FIELDS = ("type", "prompt", "points", "choices", "unit", "items", "aliases", "settles", "live",
               "question_cutoff_at")
DEFAULT_POINTS = {"exact": [3], "winner_runnerup": [5, 3], "closest": [5, 3, 1], "ranking": [5, 3, 1]}


class RuleDriftError(ValueError):
    pass


def _text(value: Any) -> str | None:
    if value is None:
        return None
    return " ".join(str(value).split())


def _instant(value: Any) -> str | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return f"invalid:{value}"
    if parsed.tzinfo is None:
        return f"naive:{value}"
    return parsed.astimezone(dt.timezone.utc).isoformat()


def _number(value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return f"invalid:{value!r}"
    return int(value) if float(value).is_integer() else float(value)


def _points(value: Any, qtype: str | None) -> list[Any] | None:
    if value is None:
        return DEFAULT_POINTS.get(qtype or "")
    if isinstance(value, list):
        return [_number(v) for v in value]
    return [_number(value)]


def _sorted_strings(value: Any) -> list[str] | None:
    # Exact strings: the Worker validates choices verbatim, so whitespace differences matter.
    if value is None:
        return None
    return sorted(str(v) for v in value)


def _aliases(value: Any) -> str | None:
    """Question-scoped aliases decide which spellings score, so they are rule-bearing.
    Keys starting with "_" are comments, as in aliases.json; an empty map equals no map."""
    if value is None:
        return None
    if not isinstance(value, dict):
        return f"invalid:{value!r}"
    out = {}
    for canonical, variants in value.items():
        if str(canonical).startswith("_"):
            continue
        out[str(canonical)] = sorted(str(v) for v in variants) if isinstance(variants, list) else f"invalid:{variants!r}"
    return json.dumps(out, sort_keys=True, ensure_ascii=False) if out else None


def normalize_question(q: dict[str, Any]) -> dict[str, Any]:
    """Canonical rule fields from a season category, a D1 export category or a public API question."""
    if "questionId" in q:  # public API shape
        cfg = q.get("config") or {}
        qid, qtype, prompt, cutoff = q["questionId"], q.get("questionType"), q.get("prompt"), q.get("questionCutoffAt")
    else:  # season.json / export-scoring-input shape
        cfg = q
        qid, qtype, prompt, cutoff = q["id"], q.get("type"), q.get("question"), q.get("question_cutoff_at")
    return {
        "id": qid,
        "type": qtype,
        "prompt": _text(prompt),
        "points": _points(cfg.get("points"), qtype),
        "choices": _sorted_strings(cfg.get("choices")),
        "unit": cfg.get("unit"),
        "items": _sorted_strings(cfg.get("items")),
        "aliases": _aliases(cfg.get("aliases")),
        "settles": _text(cfg.get("settles")),
        "live": json.dumps(cfg.get("live"), sort_keys=True) if cfg.get("live") is not None else None,
        "question_cutoff_at": _instant(cutoff),
    }


def _amendment_allows(amendments: list[dict[str, Any]], qid: str, field: str,
                      season_value: Any, d1_value: Any) -> bool:
    """An amendment covers exactly the approved pair of values, not later edits."""
    for a in amendments:
        approved_at = _instant(a.get("approved_at"))
        if (
            a.get("question_id") == qid
            and a.get("field") == field
            and str(a.get("approved_by") or "").strip()
            and approved_at and not approved_at.startswith(("invalid", "naive"))
            and a.get("season_value") == season_value
            and a.get("d1_value") == d1_value
        ):
            return True
    return False


def compare(
    season: dict[str, Any],
    d1_questions: list[dict[str, Any]],
    d1_players: list[str] | None = None,
    d1_cutoff: Any = None,
) -> dict[str, Any]:
    """Return {"drift": [...unauthorized...], "amended": [...authorized...]}."""
    amendments = season.get("rule_amendments") or []
    drift: list[dict[str, Any]] = []
    amended: list[dict[str, Any]] = []

    historical = publication.is_recorded_historical_season(season)

    def record(qid: str, field: str, season_value: Any, d1_value: Any) -> None:
        entry = {"question_id": qid, "field": field, "season": season_value, "d1": d1_value}
        allowed = _amendment_allows(amendments, qid, field, season_value, d1_value)
        (amended if allowed else drift).append(entry)

    cfg = {c["id"]: normalize_question(c) for c in season.get("categories") or []}
    live = {}
    for q in d1_questions:
        n = normalize_question(q)
        if n["id"] in live:
            record(n["id"], "id", "unique", "duplicate in D1")
        live[n["id"]] = n
    for qid in sorted(set(cfg) | set(live)):
        if qid not in live:
            record(qid, "id", "present", "missing")
            continue
        if qid not in cfg:
            record(qid, "id", "missing", "present")
            continue
        for field in RULE_FIELDS:
            if field == "live" and historical and live[qid][field] is None:
                continue  # historical D1 records omit projection-only market sources
            if cfg[qid][field] != live[qid][field]:
                record(qid, field, cfg[qid][field], live[qid][field])
    if d1_players is not None and sorted(season.get("players") or []) != sorted(d1_players):
        record("*", "players", sorted(season.get("players") or []), sorted(d1_players))
    season_close = season.get("picks_close")
    exact_close = isinstance(season_close, str) and "T" in season_close
    if not historical and not exact_close:
        record("*", "picks_close", season_close, "an exact timezone-qualified instant is required")
    # Historical seasons record a date-only (or no) close; D1 stores a derived archival window.
    elif d1_cutoff is not None and exact_close and _instant(season_close) != _instant(d1_cutoff):
        record("*", "picks_close", season.get("picks_close"), d1_cutoff)
    return {"drift": drift, "amended": amended}


def assert_no_drift(season: dict[str, Any], d1_questions: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
    result = compare(season, d1_questions, **kwargs)
    if result["drift"]:
        summary = ", ".join(f"{d['question_id']}.{d['field']}" for d in result["drift"][:10])
        raise RuleDriftError(
            f"Unauthorized rule drift between D1 and seasons/{season.get('id')}/season.json: {summary}"
        )
    return result


def load_from_api(base_url: str, season_id: str, timeout: float = 15) -> tuple[list[dict], list[str], Any]:
    url = f"{base_url.rstrip('/')}/api/competitions/{season_id}"
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "gl-rule-check"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed https URL)
        detail = json.load(resp)
    players = [r["participantId"] for r in detail.get("roster") or []]
    return detail.get("questions") or [], players, (detail.get("competition") or {}).get("exclusiveCutoffAt")


def load_from_export(path: Path) -> tuple[list[dict], list[str], Any]:
    data = glcore.load_json(path) or {}
    comp = data.get("competition") or {}
    return data.get("questions") or [], list(comp.get("players") or []), comp.get("picks_close")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Detect rule drift between D1 and season.json (read-only).")
    ap.add_argument("--season", help="Season ID (default: every indexed season without a recorded champion)")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--api", help="Public Worker base URL (GET only)")
    src.add_argument("--d1-export", type=Path, help="export-scoring-input JSON kept outside the repository")
    ap.add_argument("--allow-unreachable", action="store_true",
                    help="Warn instead of failing when the API cannot be reached")
    args = ap.parse_args(argv)

    if args.season:
        season_ids = [args.season]
    else:
        index = glcore.load_json(glcore.SEASONS / "index.json") or {}
        season_ids = [
            sid for sid in index.get("seasons") or []
            if not publication.is_recorded_historical_season(
                glcore.load_json(glcore.SEASONS / sid / "season.json") or {})
        ]
    exit_code = 0
    for season_id in season_ids:
        season = glcore.load_json(glcore.SEASONS / season_id / "season.json")
        if not season:
            print(f"seasons/{season_id}/season.json not found", file=sys.stderr)
            return 2
        try:
            if args.api:
                questions, players, cutoff = load_from_api(args.api, season_id)
            else:
                questions, players, cutoff = load_from_export(args.d1_export)
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            print(json.dumps({"season": season_id, "ok": args.allow_unreachable, "unreachable": True,
                              "error": type(exc).__name__}))
            exit_code = max(exit_code, 0 if args.allow_unreachable else 2)
            continue
        result = compare(season, questions, d1_players=players or None, d1_cutoff=cutoff)
        ok = not result["drift"]
        print(json.dumps({"ok": ok, "season": season_id, "questions": len(questions), **result}, indent=2))
        if not ok:
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
