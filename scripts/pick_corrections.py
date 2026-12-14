"""Validated post-reveal pick corrections carried across D1 re-exports (#31, #102).

When the commissioner rules on a revealed typo outside D1 (leaving the original
D1 submission record intact), record the approved correction in
`seasons/<ID>/season.json` under `pick_corrections`:

  "pick_corrections": [
    {
      "participant_id": "pablo",
      "question_id": "mlb_opening",
      "original_value": "2026-05-07",
      "corrected_value": "2027-05-07",
      "approved_by": "Robert",
      "approved_at": "2026-12-12T00:00:00Z",
      "reason": "Commissioner ruling ..."
    }
  ]

Safety rules (fail closed; error messages never print pick values):
  1. Forbidden before publication is eligible (never committed pre-reveal).
  2. Requires an existing, non-empty original_value distinct from corrected_value;
     cannot invent a missing pick or resurrect a withdrawn slot.
  3. On a D1 export (`d1_scoring_bridge.py` / `publish_reveal.py`), applies only
     when the exported D1 pick matches `original_value` exactly, so an unexpected
     D1 change is never silently overwritten.
  4. Offline check (`--check`, run in `release-checks.sh`) verifies every entry's
     schema, UTC approval timestamp after `picks_close`, and that `picks.json`
     reflects every recorded `corrected_value`.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import math
import sys
from pathlib import Path
from typing import Any

import glcore
import publication


class PickCorrectionError(ValueError):
    """Raised when pick_corrections metadata or D1 matching fails closed."""


def _utc_instant(raw: Any) -> dt.datetime | None:
    if not isinstance(raw, str) or "T" not in raw:
        return None
    text = raw.strip()
    try:
        parsed = dt.datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
    except ValueError:
        return None
    return parsed if parsed.utcoffset() == dt.timedelta(0) else None


def _label(value: Any) -> str:
    return str(value)[:64] if isinstance(value, str) and value.strip() else "?"


def _is_empty_pick(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, list):
        return len(value) == 0
    return False


def _pick_shape_ok(value: Any, ranking: bool) -> bool:
    if isinstance(value, bool) or _is_empty_pick(value):
        return False
    if isinstance(value, str):
        return True
    if isinstance(value, (int, float)):
        return math.isfinite(float(value))
    if isinstance(value, list):
        return ranking and all(isinstance(v, str) and v.strip() for v in value)
    return False


def _normalized_value_ok(cat: dict[str, Any], value: Any) -> bool:
    ctype = cat.get("type")
    if ctype == "closest":
        if cat.get("unit") == "date":
            return glcore.to_date(value) is not None
        num = glcore.closest_number(value, cat.get("unit"))
        return num is not None and math.isfinite(num)
    if ctype == "ranking":
        items = [str(t).strip().upper() for t in (cat.get("items") or [])]
        parsed = glcore.parse_order(value)
        return bool(items) and sorted(parsed) == sorted(items)
    if ctype in ("winner_runnerup", "exact"):
        return glcore.canon(value, cat) is not None
    return False


def validate_pick_corrections(
    season: dict[str, Any],
    *,
    now: dt.datetime | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return `(valid_entries, problems)`. Error messages never include pick values."""
    sid = _label(season.get("id"))
    raw = season.get("pick_corrections")
    if raw is None:
        return [], []
    if not isinstance(raw, list):
        return [], [f"seasons/{sid}/season.json pick_corrections must be a list"]
    if not raw:
        return [], []

    problems: list[str] = []
    decision = publication.publication_eligibility(season, now=now)
    if not decision["eligible"]:
        problems.append(
            f"seasons/{sid}/season.json: holds pick_corrections while publication is blocked "
            f"({decision['reason']})"
        )
        return [], problems

    roster = set(season.get("players") or [])
    cats = {c["id"]: c for c in (season.get("categories") or []) if isinstance(c, dict) and c.get("id")}
    close_raw = season.get("picks_close")
    close = publication._parse_instant(close_raw) if isinstance(close_raw, str) and "T" in close_raw else None

    valid: list[dict[str, Any]] = []
    seen_slots: set[tuple[str, str]] = set()
    for i, entry in enumerate(raw):
        if not isinstance(entry, dict):
            problems.append(f"seasons/{sid}/season.json pick_corrections[{i}]: must be an object")
            continue
        pid = entry.get("participant_id")
        qid = entry.get("question_id")
        where = f"seasons/{sid}/season.json pick_corrections[{i}] ({_label(pid)}.{_label(qid)})"
        entry_problems: list[str] = []

        if not isinstance(pid, str) or pid not in roster:
            entry_problems.append("participant_id is not on the season roster")
        cat = cats.get(qid) if isinstance(qid, str) else None
        if cat is None:
            entry_problems.append("question_id is not a category in season.json")
        if isinstance(pid, str) and isinstance(qid, str):
            slot = (pid, qid)
            if slot in seen_slots:
                entry_problems.append("duplicate pick_corrections entry for this participant and question")
            seen_slots.add(slot)

        is_ranking = bool(cat and cat.get("type") == "ranking")
        for key in ("original_value", "corrected_value"):
            if key not in entry:
                entry_problems.append(f"{key} is required")
            elif not _pick_shape_ok(entry[key], is_ranking):
                entry_problems.append(f"{key} must be a non-empty valid pick value")
        if (
            "original_value" in entry
            and "corrected_value" in entry
            and entry["original_value"] == entry["corrected_value"]
        ):
            entry_problems.append("original_value and corrected_value are equal, so nothing changed")
        if cat is not None and "corrected_value" in entry and _pick_shape_ok(entry["corrected_value"], is_ranking):
            if not _normalized_value_ok(cat, entry["corrected_value"]):
                entry_problems.append("corrected_value does not parse cleanly for this category")

        for key in ("approved_by", "reason"):
            if not isinstance(entry.get(key), str) or not entry[key].strip():
                entry_problems.append(f"{key} is required")

        approved_at = _utc_instant(entry.get("approved_at"))
        if approved_at is None:
            entry_problems.append("approved_at must be an ISO-8601 UTC instant (Z or +00:00)")
        elif close is not None and approved_at < close:
            entry_problems.append("approved_at precedes picks_close")

        if entry_problems:
            problems.extend(f"{where}: {p}" for p in entry_problems)
        else:
            valid.append(entry)

    return valid, problems


def apply_pick_corrections(
    season: dict[str, Any],
    picks: dict[str, dict[str, Any]],
    *,
    withdrawn_slots: list[dict[str, Any]] | None = None,
    now: dt.datetime | None = None,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, str]]]:
    """Apply validated post-reveal pick corrections to exported D1 picks.

    Fails closed if any correction is malformed, targets a withdrawn slot, or
    does not match the exported D1 original_value exactly. Returns
    `(updated_picks, applied_metadata)` with no raw pick values in metadata or errors.
    """
    valid, problems = validate_pick_corrections(season, now=now)
    if problems:
        raise PickCorrectionError("Invalid pick_corrections: " + "; ".join(problems[:10]))
    if not valid:
        return copy.deepcopy(picks), []

    withdrawn = {
        (slot.get("participant_id"), slot.get("question_id"))
        for slot in (withdrawn_slots or [])
        if isinstance(slot, dict)
    }
    updated = copy.deepcopy(picks)
    applied: list[dict[str, str]] = []
    sid = _label(season.get("id"))

    for entry in valid:
        pid = entry["participant_id"]
        qid = entry["question_id"]
        if (pid, qid) in withdrawn:
            raise PickCorrectionError(
                f"Cannot apply pick correction for {sid} ({pid}.{qid}): slot is withdrawn in D1."
            )
        p_row = updated.get(pid)
        if not isinstance(p_row, dict) or _is_empty_pick(p_row.get(qid)):
            raise PickCorrectionError(
                f"Cannot apply pick correction for {sid} ({pid}.{qid}): no original D1 pick present."
            )
        if p_row.get(qid) != entry["original_value"]:
            raise PickCorrectionError(
                f"Cannot apply pick correction for {sid} ({pid}.{qid}): exported D1 pick does not match recorded original_value."
            )
        p_row[qid] = copy.deepcopy(entry["corrected_value"])
        applied.append({
            "participant_id": pid,
            "question_id": qid,
            "approved_by": entry["approved_by"].strip(),
            "approved_at": entry["approved_at"].strip(),
        })

    return updated, applied


def check_repository(root: Path = glcore.ROOT, season_id: str | None = None) -> tuple[int, list[str]]:
    """Offline check: every season's pick_corrections is valid and reflected in picks.json."""
    seasons_dir = root / "seasons"
    paths = ([seasons_dir / season_id / "season.json"] if season_id
             else sorted(seasons_dir.glob("*/season.json")))
    problems: list[str] = []
    entries = 0
    for path in paths:
        season = glcore.load_json(path)
        if not isinstance(season, dict):
            problems.append(f"{path.relative_to(root).as_posix()}: not found or invalid JSON")
            continue
        valid, found = validate_pick_corrections(season)
        entries += len(season.get("pick_corrections") or []) if isinstance(season.get("pick_corrections"), list) else 0
        problems.extend(found)
        if not valid:
            continue
        picks_path = path.parent / "picks.json"
        picks = glcore.load_json(picks_path)
        if not isinstance(picks, dict):
            problems.append(f"{picks_path.relative_to(root).as_posix()}: missing or invalid picks.json for season with pick_corrections")
            continue
        rel_picks = picks_path.relative_to(root).as_posix()
        for i, entry in enumerate(valid):
            pid, qid = entry["participant_id"], entry["question_id"]
            actual = (picks.get(pid) or {}).get(qid) if isinstance(picks.get(pid), dict) else None
            if actual != entry["corrected_value"]:
                problems.append(
                    f"{rel_picks}: {pid}.{qid} does not match recorded pick_corrections[{i}] corrected_value"
                )
    return entries, problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate post-reveal pick_corrections offline.")
    ap.add_argument("--check", action="store_true", required=True, help="Validate every season (or --season)")
    ap.add_argument("--season", help="Optional single season ID (e.g. GL27)")
    ap.add_argument("--root", type=Path, default=glcore.ROOT, help="Repository root")
    args = ap.parse_args(argv)

    entries, problems = check_repository(args.root, args.season)
    for problem in problems:
        print(f"ERROR {problem}", file=sys.stderr)
    if problems:
        return 1
    noun = "entry" if entries == 1 else "entries"
    print(f"pick_corrections ok: {entries} {noun}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
