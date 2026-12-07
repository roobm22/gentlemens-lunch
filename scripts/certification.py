"""Which results are official (docs/candidate-results.md#how-robert-certifies).

  python3 scripts/certification.py --check   # validate every seasons/<ID>/results.json

A question's result moves through four states: candidate (event_status.json), proposed
(results.json "status": "proposed", never scored), reviewed (the pull request, which certifies
nothing) and certified (results.json "status": "final" with a "certification" block naming a
certifier from certifiers.json). Seasons settled before this rule existed (GL16-GL26) keep their
records as they are; every other season ID needs the block, so an unknown ID fails closed.

This module checks files. Who actually wrote the block is checked on the pull request
(certification_check.py). No picks are read and no network is used.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CERTIFIERS_PATH = ROOT / "certifiers.json"
GRANDFATHERED = frozenset(f"GL{year}" for year in range(16, 27))

# What a certified entry says happened. Changing any of these later is a correction.
RESULT_FIELDS = ("status", "winner", "runner_up", "answer", "value", "order", "caps", "date", "score", "source")
CERTIFICATION_FIELDS = ("certified_by", "certified_at", "source", "effective", "rule_interpretation")
OFFICIAL_STATUSES = frozenset({"final", "cancelled", "postponed"})
ALLOWED_POST_GL26_STATUSES = frozenset({"proposed", *OFFICIAL_STATUSES})
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
PUBLICATION_DIRS = ("archive", "site", "seasons")


class CertificationError(ValueError):
    """A result is presented as official without a valid certification."""


def status_of(entry: Any) -> str:
    return str((entry or {}).get("status") or "").strip().lower() if isinstance(entry, dict) else ""


def is_final(entry: Any) -> bool:
    return status_of(entry) == "final"


def is_official(entry: Any) -> bool:
    return status_of(entry) in OFFICIAL_STATUSES


def is_proposed(entry: Any) -> bool:
    return status_of(entry) == "proposed"


def needs_certification(season_id: Any) -> bool:
    return str(season_id) not in GRANDFATHERED


def parse_certifiers(data: Any) -> dict[str, dict]:
    """{certifier id: {"github": login, ...}}. Anything malformed is left out."""
    if not isinstance(data, dict):
        return {}
    return {cid: info for cid, info in data.items()
            if not cid.startswith("_") and isinstance(info, dict) and str(info.get("github") or "").strip()}


def load_certifiers(path: Path | None = None) -> dict[str, dict]:
    """The configured certifiers; none (so nothing can be certified) when the file is unusable."""
    try:
        return parse_certifiers(json.loads((path or CERTIFIERS_PATH).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def _instant(text: Any) -> dt.datetime | None:
    try:
        parsed = dt.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if isinstance(text, str) and "T" in text and parsed.tzinfo else None


def _date_or_instant(text: Any) -> bool:
    if isinstance(text, str) and DATE.match(text):
        try:
            dt.date.fromisoformat(text)
            return True
        except ValueError:
            return False
    return _instant(text) is not None


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def certification_problems(block: Any, certifiers: dict[str, dict]) -> list[str]:
    if not isinstance(block, dict):
        return ["has no certification block"]
    found = []
    if not isinstance(block.get("certified_by"), str) or block["certified_by"] not in certifiers:
        found.append("certification.certified_by is not a certifier listed in certifiers.json")
    if _instant(block.get("certified_at")) is None:
        found.append("certification.certified_at must be a time with a zone, like 2027-06-19T15:00:00Z")
    if not _text(block.get("source")):
        found.append("certification.source must name the official source checked")
    if not _date_or_instant(block.get("effective")):
        found.append("certification.effective must be a date or a time with a zone")
    if "rule_interpretation" not in block or not (block["rule_interpretation"] is None
                                                  or _text(block["rule_interpretation"])):
        found.append("certification.rule_interpretation must be text or null")
    corrections = block.get("corrections")
    if not isinstance(corrections, list):
        found.append("certification.corrections must be a list (empty until something is corrected)")
    else:
        for i, item in enumerate(corrections):
            if not (isinstance(item, dict) and isinstance(item.get("previous"), dict) and item["previous"]
                    and _text(item.get("reason")) and _instant(item.get("at"))):
                found.append(f"certification.corrections[{i}] needs previous, reason and at")
    return found


def result_problems(season_id: Any, results: Any, certifiers: dict[str, dict] | None = None) -> list[str]:
    """Why a season's results cannot be treated as official. Empty for grandfathered seasons."""
    if not needs_certification(season_id) or not results:
        return []
    if not isinstance(results, dict):
        return [f"{season_id} results: expected an object"]
    certifiers = load_certifiers() if certifiers is None else certifiers
    found = []
    for question, entry in results.items():
        if not isinstance(entry, dict):
            found.append(f"{season_id} {question}: expected an object")
            continue
        status = status_of(entry)
        if status not in ALLOWED_POST_GL26_STATUSES:
            shown = repr(status) if status else "(missing)"
            found.append(
                f"{season_id} {question}: status {shown} is not allowed after GL26 "
                "(use proposed, final, cancelled or postponed)")
            continue
        if status in OFFICIAL_STATUSES:
            found += [f"{season_id} {question}: {problem}"
                      for problem in certification_problems(entry.get("certification"), certifiers)]
    return found


def require_certified(season_id: Any, results: Any, certifiers: dict[str, dict] | None = None) -> None:
    found = result_problems(season_id, results, certifiers)
    if found:
        raise CertificationError(
            "UNCERTIFIED_RESULT: a post-GL26 result is invalid or not certified, so nothing is scored or "
            "published (docs/candidate-results.md). " + "; ".join(found[:6]))


def correction_problems(before: Any, after: Any) -> list[str]:
    """Why a change to a certified entry is a silent overwrite. `before` is the entry as merged."""
    old = (before or {}).get("certification") if isinstance(before, dict) else None
    if not is_official(before) and not isinstance(old, dict):
        return []
    if after == before:
        return []
    if not isinstance(after, dict) or not isinstance(after.get("certification"), dict):
        return ["a certified result cannot be removed or lose its certification; correct it instead"]
    old = old if isinstance(old, dict) else {}
    new = after["certification"]
    earlier, now = old.get("corrections") or [], new.get("corrections") or []
    if now[:len(earlier)] != earlier:
        return ["earlier corrections were changed or removed"]
    changed = [f for f in RESULT_FIELDS if before.get(f) != after.get(f)]
    changed_block = [f for f in CERTIFICATION_FIELDS if old.get(f) != new.get(f)]
    if not changed and not changed_block:
        return []
    added = [item for item in now[len(earlier):] if isinstance(item, dict)]
    if not added or not all(_text(i.get("reason")) and _instant(i.get("at")) for i in added):
        return [f"changed {', '.join(changed + changed_block)} without appending a correction "
                "with previous, reason and at"]
    previous = [i.get("previous") or {} for i in added]
    missing = [f for f in changed
               if not any(f in p and p[f] == before.get(f) for p in previous)]
    missing += [f"certification.{f}" for f in changed_block
                if not any(f in (p.get("certification") or {}) and p["certification"][f] == old.get(f)
                           for p in previous)]
    return [f"the appended correction does not record the previous {', '.join(missing)}"] if missing else []


def publishes(root: Path, *outputs: Path | None) -> bool:
    """True when any output lands where the repository publishes from."""
    places = [base.resolve() / name for base in (root, ROOT) for name in PUBLICATION_DIRS]
    return any(Path(out).resolve().is_relative_to(place)
               for out in outputs if out is not None for place in places)


def _official(entry: dict) -> dict:
    return {k: entry.get(k) for k in (*RESULT_FIELDS, "certification")}


def require_canonical(season_id: str, results: dict | None, root: Path) -> None:
    """Results from outside the repository (a D1 export, a --results file) may not add, drop or
    change an official result: seasons/<ID>/results.json is the only place one is certified."""
    if not needs_certification(season_id):
        return
    path = root / "seasons" / str(season_id) / "results.json"
    canonical = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    ours = {q: _official(e) for q, e in canonical.items() if isinstance(e, dict) and not is_proposed(e)}
    theirs = {q: _official(e) for q, e in (results or {}).items() if isinstance(e, dict) and not is_proposed(e)}
    differ = sorted(q for q in set(ours) | set(theirs) if ours.get(q) != theirs.get(q))
    if differ:
        raise CertificationError(
            f"UNCERTIFIED_RESULT: official results for {season_id} come only from "
            f"seasons/{season_id}/results.json; these differ: {', '.join(differ[:8])}")


def repository_problems(root: Path, certifiers: dict[str, dict] | None = None) -> list[str]:
    """Every certification problem in the checked-in results, whether or not a season is indexed."""
    found = []
    for path in sorted((root / "seasons").glob("*/results.json")):
        sid = path.parent.name
        try:
            results = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            found.append(f"{sid} results.json is not valid JSON")
            continue
        found += result_problems(sid, results, certifiers)
    return found


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", required=True, help="validate every results.json")
    ap.add_argument("--root", type=Path, default=ROOT)
    args = ap.parse_args(argv)
    certifiers = load_certifiers()
    errors = repository_problems(args.root, certifiers)
    if not certifiers:
        errors.append("certifiers.json lists no certifier")
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if not errors:
        print("certification: ok")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
