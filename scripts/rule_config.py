"""Compare rule-bearing question settings between D1 and seasons/<ID>/season.json.

The season file is the reviewed source; D1 holds what contestants were shown
and what the Worker enforces. They must agree on every rule-bearing field:

  question ids, types, prompts, point values, choices, units, ranking items,
  question-scoped answer aliases, settlement text, live market sources,
  per-question cutoffs, the roster and the competition cutoff.

A difference is allowed only when season.json records a matching approved
amendment, which is also the change record for that edit:

  "rule_amendments": [
    {"question_id": "fed_rate", "field": "settles", "approved_by": "Robert",
     "approved_at": "2027-03-01T15:00:00Z", "reason": "...",
     "impact": "Which picks and points the change can affect",
     "season_value": "<normalized season.json value>", "d1_value": "<normalized D1 value>"}
  ]

The two values are the normalized values this script prints for the drift, so
the amendment covers exactly that change and not any later edit. Every entry is
validated (`validate_amendments`): all eight fields are required, `question_id`
is an existing category (or "*" for the season-level `players` and
`picks_close`), `field` is one this script compares, `approved_at` is a UTC
instant, and the approval falls after intake closed: no definition changes
while picks are being taken. A malformed entry authorizes nothing and fails the
check. `GRANDFATHERED` lists entries recorded before these rules, exempt only
from the rules named there.

Usage (read-only):
  python scripts/rule_config.py --season GL27 --api https://api.molinagentlemen.us
  python scripts/rule_config.py --season GL27 --d1-export /path/outside/repo/export.json
  python scripts/rule_config.py --check    # offline: validate every season's rule_amendments
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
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


SEASON_LEVEL_ID = "*"
SEASON_LEVEL_FIELDS = ("players", "picks_close")
QUESTION_FIELDS = ("id",) + RULE_FIELDS
AMENDMENT_KEYS = ("question_id", "field", "approved_by", "approved_at", "reason", "impact",
                  "season_value", "d1_value")
# Statuses in which picks may still be taken (or intake has not yet opened). Definitions
# are frozen through intake: an amendment is only a record of a change made after the close.
INTAKE_STATUSES = publication.PREVIEW_STATUSES

# Entries approved before amendments became a validated change record (issue #7), keyed by
# (season, question_id, field, approved_at) and bound to a SHA-256 fingerprint of the approved
# record (every field except "impact", which a maintainer may still add). An entry with other
# values, approver or reason, or a second entry under the same key, gets no exemption.
# Each is exempt only from the listed rules; the approved record itself is left untouched.
GRANDFATHERED: dict[tuple[str, str, str, str], tuple[frozenset[str], str]] = {
    # Commissioner Ryder Cup tie ruling. Recorded without "impact", and its approved_at is
    # the ruling date at midnight UTC, five hours before the exact picks_close.
    ("GL27", "ryder_cup", "settles", "2026-12-09T00:00:00Z"): (
        frozenset({"impact", "after_close"}),
        "5f1cf75deb505d2d7aa5253554d95be3e2aef82df38b3c352e1b6dfdf6337f1c",
    ),
    # Commissioner Bitcoin source and instant ruling, recorded without "impact" before the
    # field was required. It is approved after the close, so only "impact" is exempt.
    ("GL27", "bitcoin", "settles", "2026-12-12T00:00:00Z"): (
        frozenset({"impact"}),
        "87b9be5ca2edadd5b6344a3369bf089e244de479aea51b25b6b8719a622a8931",
    ),
}


def amendment_fingerprint(entry: dict[str, Any]) -> str:
    """SHA-256 of an amendment's canonical JSON, ignoring "impact"."""
    body = {k: v for k, v in entry.items() if k != "impact"}
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _grandfather_key(season: dict[str, Any], entry: Any) -> tuple[str, str, str, str] | None:
    if not isinstance(entry, dict):
        return None
    key = (season.get("id"), entry.get("question_id"), entry.get("field"), entry.get("approved_at"))
    return key if all(isinstance(k, str) for k in key) and key in GRANDFATHERED else None


def _utc_instant(raw: Any) -> dt.datetime | None:
    """A timezone-qualified ISO-8601 instant whose offset is zero, else None."""
    if not isinstance(raw, str) or "T" not in raw:
        return None
    text = raw.strip()
    try:
        parsed = dt.datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
    except ValueError:
        return None
    return parsed if parsed.utcoffset() == dt.timedelta(0) else None


def _label(value: Any) -> str:
    """An identifier for messages: config text only, never a pick value."""
    return str(value)[:64] if isinstance(value, str) and value.strip() else "?"


def amendment_problems(season: dict[str, Any], index: int, entry: Any,
                       allow_exemption: bool = True) -> list[str]:
    """Reasons one rule_amendments entry is invalid (empty when valid). Never includes values.
    `allow_exemption=False` withholds any GRANDFATHERED exemption (used for duplicates)."""
    sid = _label(season.get("id"))
    if not isinstance(entry, dict):
        return [f"seasons/{sid}/season.json rule_amendments[{index}]: must be an object"]
    qid, field = entry.get("question_id"), entry.get("field")
    where = f"seasons/{sid}/season.json rule_amendments[{index}] ({_label(qid)}.{_label(field)})"
    gkey = _grandfather_key(season, entry) if allow_exemption else None
    exempt: frozenset[str] = frozenset()
    if gkey is not None:
        rules, fingerprint = GRANDFATHERED[gkey]
        if amendment_fingerprint(entry) == fingerprint:
            exempt = rules
    problems: list[str] = []

    categories = {c.get("id") for c in season.get("categories") or [] if isinstance(c, dict)}
    if not isinstance(qid, str) or not qid.strip():
        problems.append("question_id is required")
    elif qid == SEASON_LEVEL_ID:
        if field not in SEASON_LEVEL_FIELDS:
            problems.append(f"field must be one of {', '.join(SEASON_LEVEL_FIELDS)} for question_id '*'")
    elif field not in QUESTION_FIELDS:
        problems.append(f"field must be one of {', '.join(QUESTION_FIELDS)}")
    elif field != "id" and qid not in categories:
        # An "id" amendment may name a question that exists only in D1.
        problems.append("question_id is not a category in season.json")

    for key in ("approved_by", "reason") + (() if "impact" in exempt else ("impact",)):
        if not isinstance(entry.get(key), str) or not entry[key].strip():
            problems.append(f"{key} is required")
    for key in ("season_value", "d1_value"):
        if key not in entry:
            problems.append(f"{key} is required")
    if "season_value" in entry and "d1_value" in entry and entry["season_value"] == entry["d1_value"]:
        problems.append("season_value and d1_value are equal, so nothing changed")

    approved_at = _utc_instant(entry.get("approved_at"))
    if approved_at is None:
        problems.append("approved_at must be an ISO-8601 UTC instant (Z or +00:00)")

    status = str(season.get("status") or "").strip().lower()
    if status in INTAKE_STATUSES:
        problems.append(f"season status '{status}': definitions are frozen until intake closes")
    elif approved_at is not None and "after_close" not in exempt:
        close_raw = season.get("picks_close")
        close = publication._parse_instant(close_raw) if isinstance(close_raw, str) and "T" in close_raw else None
        if close is None:
            problems.append("season has no exact picks_close, so the approval cannot be placed after intake")
        elif approved_at < close:
            problems.append("approved_at precedes picks_close: definitions are frozen during intake")
    return [f"{where}: {p}" for p in problems]


def validate_amendments(season: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Split rule_amendments into (valid entries, problems). Only valid entries authorize drift."""
    raw = season.get("rule_amendments")
    if raw is None:
        return [], []
    if not isinstance(raw, list):
        return [], [f"seasons/{_label(season.get('id'))}/season.json rule_amendments must be a list"]
    valid: list[dict[str, Any]] = []
    problems: list[str] = []
    keys = [_grandfather_key(season, entry) for entry in raw]
    for i, entry in enumerate(raw):
        # A grandfathered key names one approved record; if it appears twice, neither is exempt.
        unique = keys[i] is None or keys.count(keys[i]) == 1
        found = amendment_problems(season, i, entry, allow_exemption=unique)
        if found:
            problems.extend(found)
        else:
            valid.append(entry)
    return valid, problems


def _amendment_allows(amendments: list[dict[str, Any]], qid: str, field: str,
                      season_value: Any, d1_value: Any) -> bool:
    """An amendment covers exactly the approved pair of values, not later edits.
    Callers pass only entries that passed `validate_amendments`."""
    return any(
        a.get("question_id") == qid and a.get("field") == field
        and a.get("season_value") == season_value and a.get("d1_value") == d1_value
        for a in amendments
    )


def compare(
    season: dict[str, Any],
    d1_questions: list[dict[str, Any]],
    d1_players: list[str] | None = None,
    d1_cutoff: Any = None,
) -> dict[str, Any]:
    """Return {"drift": [...unauthorized...], "amended": [...authorized...],
    "invalid_amendments": [...messages...]}. A malformed amendment authorizes nothing."""
    amendments, invalid = validate_amendments(season)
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
    return {"drift": drift, "amended": amended, "invalid_amendments": invalid}


def assert_no_drift(season: dict[str, Any], d1_questions: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
    result = compare(season, d1_questions, **kwargs)
    if result["invalid_amendments"]:
        raise RuleDriftError("Invalid rule_amendments: " + "; ".join(result["invalid_amendments"][:10]))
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


def check_amendments(season_id: str | None = None) -> int:
    """Offline release check: every season's rule_amendments is a valid change record."""
    paths = ([glcore.SEASONS / season_id / "season.json"] if season_id
             else sorted(glcore.SEASONS.glob("*/season.json")))
    problems: list[str] = []
    entries = 0
    for path in paths:
        season = glcore.load_json(path)
        if not season:
            print(f"{path.relative_to(glcore.ROOT)} not found", file=sys.stderr)
            return 2
        entries += len(season.get("rule_amendments") or [])
        problems.extend(validate_amendments(season)[1])
    for problem in problems:
        print(f"ERROR {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"rule_amendments ok: {entries} entr{'y' if entries == 1 else 'ies'} across {len(paths)} season(s)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Detect rule drift between D1 and season.json (read-only).")
    ap.add_argument("--season", help="Season ID (default: every indexed season without a recorded champion)")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--api", help="Public Worker base URL (GET only)")
    src.add_argument("--d1-export", type=Path, help="export-scoring-input JSON kept outside the repository")
    src.add_argument("--check", action="store_true",
                     help="Offline: validate rule_amendments in every season (or --season) without D1")
    ap.add_argument("--allow-unreachable", action="store_true",
                    help="Warn instead of failing when the API cannot be reached")
    args = ap.parse_args(argv)

    if args.check:
        return check_amendments(args.season)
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
            # The amendment record is checked even when D1 cannot be reached.
            invalid = validate_amendments(season)[1]
            ok = args.allow_unreachable and not invalid
            print(json.dumps({"season": season_id, "ok": ok, "unreachable": True,
                              "error": type(exc).__name__, "invalid_amendments": invalid}))
            exit_code = max(exit_code, 1 if invalid else 0 if args.allow_unreachable else 2)
            continue
        result = compare(season, questions, d1_players=players or None, d1_cutoff=cutoff)
        ok = not result["drift"] and not result["invalid_amendments"]
        print(json.dumps({"ok": ok, "season": season_id, "questions": len(questions), **result}, indent=2))
        if not ok:
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
