"""Shared test fixtures: suites assert pre-reveal behavior against an isolated copy
whose GL27 is reset to its pre-reveal state, so the real reveal does not break CI."""
from __future__ import annotations

import json
from pathlib import Path

REVEAL_FIELDS = ("reveals_at", "reveal_authorization", "picks_revealed", "historical", "pick_corrections")


def reset_season_to_prereveal(root: Path, season_id: str = "GL27") -> None:
    sdir = root / "seasons" / season_id
    season = json.loads((sdir / "season.json").read_text(encoding="utf-8"))
    season["status"] = "planning"
    for key in REVEAL_FIELDS:
        season.pop(key, None)
    (sdir / "season.json").write_text(json.dumps(season, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (sdir / "picks.json").unlink(missing_ok=True)

    site_path = root / "site" / "data" / f"{season_id}.json"
    if not site_path.exists():
        return
    payload = json.loads(site_path.read_text(encoding="utf-8"))
    payload["season"]["status"] = "planning"
    for key in REVEAL_FIELDS:
        payload["season"].pop(key, None)
    for cat in payload.get("categories") or []:
        cat["picks"] = {p: None for p in cat.get("picks") or {}}
        cat["points_awarded"] = {p: 0 for p in cat.get("points_awarded") or {}}
        cat["detail"] = {}
    for key in ("standings_current", "standings_projected"):
        for row in payload.get(key) or []:
            row["points"], row["rank"] = 0, 1
    payload["tiebreak"] = payload["tiebreak_projected"] = None
    payload.pop("projection_fallback", None)
    site_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


CERTIFICATION = {"certified_by": "robert", "certified_at": "2027-12-23T20:00:00Z",
                 "source": "synthetic test source", "effective": "2027-12-23",
                 "rule_interpretation": None, "corrections": []}


def certify(results: dict) -> dict:
    """A copy of synthetic results with every official entry (final, cancelled, postponed) certified."""
    return {q: ({**e, "certification": dict(CERTIFICATION)}
                if e.get("status") in ("final", "cancelled", "postponed") else dict(e))
            for q, e in results.items()}
