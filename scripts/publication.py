"""Authoritative publication-eligibility check for Gentlemen's Lunch predictions.

Every path that can put contestant predictions (or anything derived from them)
into a public artifact calls `publication_eligibility` or
`assert_predictions_publishable`: the site build (`build.py`), the public
archive loader (`public_archive_lib.py`, used by the weekly snapshot, monthly
backup and final snapshot), the D1 scoring bridge and the reveal publisher
(`publish_reveal.py`).

The check fails closed. Predictions are publishable only when:

* the season status is `final`, or a revealed lifecycle status
  (`revealed`, `settling`, `live`, `active`) with a complete, consistent
  reveal record;
* `picks_revealed` is not explicitly `false`;
* `reveals_at`, when present, has passed.

A non-final revealed status additionally requires `picks_close` and
`reveals_at` as parseable instants with `picks_close <= reveals_at <= now`, and
a `reveal_authorization` with `approved_by` and `approved_at`. Unknown,
pre-reveal (`planning`, `picks_open`, `draft`, `open`), locked (`locked`,
`closed`) and inconsistent seasons are never publishable.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

PREVIEW_STATUSES = frozenset({"planning", "picks_open", "draft", "open"})
LOCKED_STATUSES = frozenset({"locked", "closed"})
UNREVEALED_STATUSES = PREVIEW_STATUSES | LOCKED_STATUSES
FINAL_STATUS = "final"
REVEALED_NONFINAL_STATUSES = frozenset({"revealed", "settling", "live", "active"})
REVEALED_STATUSES = REVEALED_NONFINAL_STATUSES | {FINAL_STATUS}


class PrivacyViolationError(ValueError):
    """Raised when private or unpublishable prediction data would reach a public artifact.

    Messages never include a prediction value.
    """


def _parse_instant(raw: Any) -> dt.datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        # A naive timestamp is ambiguous; refuse to guess a zone.
        return None
    return parsed.astimezone(dt.timezone.utc)


def has_predictions(picks: Any) -> bool:
    """True if any contestant has a non-empty prediction value."""
    if not isinstance(picks, dict):
        return False
    for player_picks in picks.values():
        if not isinstance(player_picks, dict):
            continue
        for value in player_picks.values():
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                continue
            if isinstance(value, (list, dict)) and len(value) == 0:
                continue
            return True
    return False


def publication_eligibility(season: dict[str, Any], now: dt.datetime | None = None) -> dict[str, Any]:
    """Decide whether a season's predictions may appear in public artifacts.

    Returns {"eligible", "status", "reason", "reveals_at"}. Never raises for an
    ineligible season; callers decide whether the presence of predictions is an
    error (see `assert_predictions_publishable`).
    """
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    if not isinstance(season, dict):
        return {"eligible": False, "status": "unknown", "reason": "Season configuration is missing.",
                "reveals_at": None}
    status = str(season.get("status") or "").strip().lower()
    reveals_raw = season.get("reveals_at")
    out = {"eligible": False, "status": status or "unknown", "reason": "", "reveals_at": reveals_raw}

    def blocked(reason: str) -> dict[str, Any]:
        out["reason"] = reason
        return out

    if season.get("picks_revealed") is False:
        return blocked("Predictions are explicitly withheld (picks_revealed=false).")
    if status in PREVIEW_STATUSES:
        return blocked(f"Season status '{status}' is pre-reveal; submissions may still be open.")
    if status in LOCKED_STATUSES:
        return blocked(f"Season status '{status}' is locked but not revealed.")
    if status not in REVEALED_STATUSES:
        return blocked(f"Unrecognized season status '{status or 'missing'}'; failing closed.")

    reveals_at = _parse_instant(reveals_raw) if reveals_raw not in (None, "") else None
    if reveals_raw not in (None, "") and reveals_at is None:
        return blocked("reveals_at is not a timezone-qualified ISO timestamp.")
    if reveals_at is not None and now < reveals_at:
        return blocked(f"reveals_at ({reveals_raw}) has not been reached.")

    if status == FINAL_STATUS:
        out["eligible"] = True
        out["reason"] = "Season is final."
        return out

    # Non-final revealed statuses need a complete, consistent reveal record.
    close_raw = season.get("picks_close")
    picks_close = _parse_instant(close_raw)
    if picks_close is None:
        return blocked("Revealed season has no valid picks_close; failing closed.")
    if now < picks_close:
        return blocked("Revealed status set while picks_close is in the future; configuration is inconsistent.")
    if reveals_at is None:
        return blocked("Revealed season has no reveals_at; failing closed.")
    if reveals_at < picks_close:
        return blocked("reveals_at precedes picks_close; configuration is inconsistent.")
    auth = season.get("reveal_authorization")
    if not isinstance(auth, dict) or not str(auth.get("approved_by") or "").strip():
        return blocked("Revealed season has no recorded reveal_authorization.approved_by.")
    approved_at = _parse_instant(auth.get("approved_at"))
    if approved_at is None:
        return blocked("reveal_authorization.approved_at is missing or invalid.")
    if approved_at < picks_close:
        return blocked("reveal_authorization.approved_at precedes picks_close.")
    out["eligible"] = True
    out["reason"] = f"Season status '{status}' with recorded reveal authorization."
    return out


def assert_predictions_publishable(
    season: dict[str, Any],
    picks: Any,
    now: dt.datetime | None = None,
    context: str = "publication",
) -> dict[str, Any]:
    """Return the eligibility decision; raise if predictions exist but are not publishable."""
    info = publication_eligibility(season, now)
    if not info["eligible"] and has_predictions(picks):
        sid = (season or {}).get("id", "unknown") if isinstance(season, dict) else "unknown"
        raise PrivacyViolationError(
            f"PRIVACY_VIOLATION: {context}: predictions present for season '{sid}' "
            f"(status='{info['status']}') but publication is blocked: {info['reason']}"
        )
    return info
