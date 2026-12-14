"""Inspect the complete GitHub Pages artifact before it is committed or deployed.

  python scripts/check_publication.py            # checks site/ against seasons/
  python scripts/check_publication.py --site DIR  # checks another built copy

Fails (exit 1) without printing any prediction value when:
  * site/ holds a file outside the expected public set;
  * any text file contains an email address, credential, edit link or private
    invitation link;
  * a season payload exposes picks, awards, distances or ranking errors while
    publication is blocked (publication.py), or disagrees with its canonical
    seasons/<ID>/season.json status and reveal record;
  * a projections file exists for an unrevealed season or without permission to
    publish derived values, carries raw market data or the provider's name
    without permission, or a probability snapshot is tracked by Git;
  * the tracked repository contains a private prediction export;
  * a season after GL26 has a "final" result without a valid certification, the site shows a
    question as final or proposed without one, or history.json names a champion for a season
    whose questions are not all certified or cancelled.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import certification
import glcore
import sources
from public_archive_lib import (
    SENSITIVE_VALUE_PATTERNS,
    IntegrityError,
    PrivacyViolationError,
    assert_public_payload_safe,
)
from publication import has_predictions, publication_eligibility

ALLOWED_SITE_FILES = (
    re.compile(r"^(index\.html|app\.js|config\.js|submissions\.js|style\.css|CNAME|\.nojekyll)$"),
    re.compile(r"^data/index\.json$"),
    re.compile(r"^data/GL\d{2}\.json$"),
    re.compile(r"^data/GL\d{2}-inputs\.json$"),
    re.compile(r"^data/prices-GL\d{2}\.json$"),
    re.compile(r"^data/GL\d{2}-projections\.json$"),  # further checked by check_projections
    re.compile(r"^sheets/GL\d{2}\.(html|pdf)$"),
)
IGNORED_LOCAL_FILES = {".DS_Store"}
TEXT_SUFFIXES = {".html", ".js", ".css", ".json", ""}
PUBLIC_REVEAL_FIELDS = ("status", "picks_close", "reveals_at", "picks_revealed", "reveal_authorization")


def _fail(errors: list[str], message: str) -> None:
    errors.append(message)


def check_site_files(site: Path, errors: list[str]) -> list[Path]:
    files = []
    for path in sorted(site.rglob("*")):
        rel = path.relative_to(site).as_posix()
        if path.is_symlink():
            # upload-pages-artifact dereferences links, so a link could publish anything.
            _fail(errors, f"symbolic link in Pages artifact: site/{rel}")
            continue
        if not path.is_file():
            continue
        if path.name in IGNORED_LOCAL_FILES:
            continue
        if not any(rx.match(rel) for rx in ALLOWED_SITE_FILES):
            _fail(errors, f"unexpected file in Pages artifact: site/{rel}")
            continue
        files.append(path)
    return files


def check_text_content(site: Path, files: list[Path], errors: list[str]) -> None:
    for path in files:
        if path.suffix not in TEXT_SUFFIXES:
            continue
        text = path.read_text(encoding="utf-8")
        for label, pattern in SENSITIVE_VALUE_PATTERNS:
            if pattern.search(text):
                _fail(errors, f"site/{path.relative_to(site).as_posix()}: contains {label} (value withheld)")


def _season_exposes_predictions(payload: dict[str, Any]) -> list[str]:
    leaks = []
    for cat in payload.get("categories") or []:
        cid = cat.get("id", "?")
        if any(v not in (None, "", []) for v in (cat.get("picks") or {}).values()):
            leaks.append(f"{cid}: picks")
        if any(v not in (None, "", []) for v in (cat.get("pick_labels") or {}).values()):
            leaks.append(f"{cid}: pick_labels")
        if any(v for v in (cat.get("points_awarded") or {}).values()):
            leaks.append(f"{cid}: points_awarded")
        if any(d for d in (cat.get("detail") or {}).values()):
            leaks.append(f"{cid}: detail")
    for key in ("standings_current", "standings_projected"):
        if any(row.get("points") for row in payload.get(key) or []):
            leaks.append(key)
    for key in ("tiebreak", "tiebreak_projected"):
        if payload.get(key):
            leaks.append(key)
    if payload.get("projection_fallback") is not None:
        leaks.append("projection_fallback")
    if (payload.get("season") or {}).get("pick_corrections"):
        leaks.append("season.pick_corrections")
    return leaks


def _all_keys(node: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(node, dict):
        for k, v in node.items():
            keys.add(str(k).lower())
            keys |= _all_keys(v)
    elif isinstance(node, list):
        for v in node:
            keys |= _all_keys(v)
    return keys


def check_auxiliary_files(site: Path, root: Path, errors: list[str]) -> None:
    """Input directories carry options, never per-contestant data; sheets are the reviewed blanks."""
    players = {str(p).lower() for p in (glcore.load_json(root / "players.json") or {}) if not str(p).startswith("_")}
    for path in sorted((site / "data").glob("GL*-inputs.json")):
        keyed = _all_keys(json.loads(path.read_text(encoding="utf-8"))) & players
        if keyed:
            _fail(errors, f"site/data/{path.name} has per-contestant keys ({len(keyed)}); inputs hold options only")
    for path in sorted((site / "data").glob("prices-GL*.json")):
        source = root / "seasons" / path.stem.removeprefix("prices-") / "prices.json"
        if not source.is_file() or source.read_bytes() != path.read_bytes():
            _fail(errors, f"site/data/{path.name} does not match its season's prices.json")
    for path in sorted((site / "sheets").glob("GL*.*")):
        source = root / "forms" / path.stem / f"picks_sheet{path.suffix}"
        if not source.is_file() or source.read_bytes() != path.read_bytes():
            _fail(errors, f"site/sheets/{path.name} does not match its reviewed source forms/{path.stem}/")


def check_season_payloads(site: Path, root: Path, errors: list[str]) -> dict[str, dict[str, Any]]:
    index = glcore.load_json(root / "seasons" / "index.json") or {}
    decisions: dict[str, dict[str, Any]] = {}
    for sid in index.get("seasons") or []:
        canonical = glcore.load_json(root / "seasons" / sid / "season.json")
        payload_path = site / "data" / f"{sid}.json"
        payload = glcore.load_json(payload_path)
        if not isinstance(canonical, dict):
            _fail(errors, f"seasons/{sid}/season.json missing or invalid")
            continue
        if not isinstance(payload, dict):
            _fail(errors, f"site/data/{sid}.json missing; the build did not run")
            continue
        site_season = payload.get("season") or {}
        for field in PUBLIC_REVEAL_FIELDS:
            if site_season.get(field) != canonical.get(field):
                _fail(errors, f"site/data/{sid}.json season.{field} disagrees with seasons/{sid}/season.json")
        decision = publication_eligibility(canonical)
        decisions[sid] = decision
        if not decision["eligible"]:
            leaks = _season_exposes_predictions(payload)
            if leaks:
                _fail(errors, f"site/data/{sid}.json exposes prediction data while publication is blocked "
                              f"({decision['reason']}): {', '.join(leaks[:5])}")
    for path in sorted((site / "data").glob("*.json")):
        try:
            assert_public_payload_safe(json.loads(path.read_text(encoding="utf-8")), f"site/data/{path.name}")
        except (PrivacyViolationError, IntegrityError) as exc:
            _fail(errors, str(exc))
    return decisions


# Keys that would carry a provider's own data rather than values derived from it.
RAW_MARKET_KEYS = frozenset({"probability", "probabilities", "midpoint", "bid", "ask", "last_price", "odds",
                             "market_id", "ticker", "volume", "open_interest", "quotes"})
# Generated files that hold provider-derived data and must never be committed.
UNTRACKABLE = ("seasons/*/probability_snapshot.json", "site/data/*-projections.json")


def check_projections(site: Path, root: Path, files: list[Path], errors: list[str]) -> None:
    """Projections are published only with permission and only after the reveal, and a provider is
    named on the site only with permission to name it. Messages never include a value."""
    try:
        registry = sources.load_registry(root / sources.REGISTRY_NAME)
    except sources.RegistryError:
        registry = {}  # no registry means no permission
    provider = (registry.get("probability") or {}).get("provider")
    uses = sources.data_use(registry, provider)

    present = {p.name.removesuffix("-projections.json"): p for p in (site / "data").glob("*-projections.json")}
    for sid, path in sorted(present.items()):
        where = f"site/data/{path.name}"
        season = glcore.load_json(root / "seasons" / sid / "season.json")
        if not isinstance(season, dict) or not publication_eligibility(season)["eligible"]:
            _fail(errors, f"{where}: projections for a season whose predictions are not publishable")
        if not uses["publish_derived"]:
            _fail(errors, f"{where}: publishing derived values is not authorized (data_use.publish_derived)")
        if not uses["publish_raw"] and _all_keys(json.loads(path.read_text(encoding="utf-8"))) & RAW_MARKET_KEYS:
            _fail(errors, f"{where}: raw market data is not authorized (data_use.publish_raw)")

    index = glcore.load_json(root / "seasons" / "index.json") or {}
    for sid in index.get("seasons") or []:
        payload = glcore.load_json(site / "data" / f"{sid}.json") or {}
        advertised = payload.get("projections_file")
        expected = f"data/{sid}-projections.json" if sid in present else None
        if advertised != expected:
            _fail(errors, f"site/data/{sid}.json projections_file does not match the files present")
        fallback = payload.get("projection_fallback")
        if fallback is not None:
            if _all_keys(fallback) & RAW_MARKET_KEYS:
                _fail(errors, f"site/data/{sid}.json projection_fallback contains raw market data")
            has_market = isinstance(fallback, dict) and any(
                isinstance(row, dict) and row.get("source") == "market_odds"
                for entry in (fallback.get("players") or []) if isinstance(entry, dict)
                for row in (entry.get("questions") or [])
            )
            if has_market:
                _fail(errors, f"site/data/{sid}.json projection_fallback must not contain market_odds rows")

    for pid, entry in (registry.get("providers") or {}).items():
        if "data_use" not in entry or sources.data_use(registry, pid)["name_attribution"]:
            continue
        for path in files:
            if path.suffix in TEXT_SUFFIXES and pid.casefold() in path.read_text(encoding="utf-8").casefold():
                _fail(errors, f"site/{path.relative_to(site).as_posix()}: names a provider without "
                              "permission (data_use.name_attribution)")


def check_certification(site: Path, root: Path, errors: list[str]) -> None:
    """Nothing is official without a certification (certification.py)."""
    certifiers = certification.load_certifiers()
    errors.extend(certification.repository_problems(root, certifiers))

    def certified(sid: str) -> set[str]:
        results = glcore.load_json(root / "seasons" / sid / "results.json") or {}
        return {q for q, e in results.items() if certification.is_final(e)
                and not certification.certification_problems(e.get("certification"), certifiers)}

    index = glcore.load_json(root / "seasons" / "index.json") or {}
    for sid in index.get("seasons") or []:
        if not certification.needs_certification(sid):
            continue
        ruled = certified(sid)
        for cat in (glcore.load_json(site / "data" / f"{sid}.json") or {}).get("categories") or []:
            status = str(cat.get("status") or "").strip().lower()
            if status == "proposed" or (status == "final" and cat.get("id") not in ruled):
                _fail(errors, f"site/data/{sid}.json shows '{cat.get('id')}' as {status} without a "
                              "certified result")

    for entry in glcore.load_json(root / "history.json") or []:
        sid = str(entry.get("season"))
        if not certification.needs_certification(sid) or not entry.get("champions"):
            continue
        season = glcore.load_json(root / "seasons" / sid / "season.json") or {}
        results = glcore.load_json(root / "seasons" / sid / "results.json") or {}
        ruled = certified(sid)
        open_questions = [c["id"] for c in season.get("categories") or []
                          if c["id"] not in ruled and glcore.suspended_status(c, results.get(c["id"])) != "cancelled"]
        if open_questions or not season.get("categories"):
            _fail(errors, f"history.json names a champion for {sid}, but not every question is certified "
                          f"or cancelled ({len(open_questions)} open)")


PRIVATE_EXPORT_MARKERS = (
    re.compile(r'"export_mode"\s*:\s*"private-provisional"'),
    re.compile(r'"public_export_allowed"\s*:\s*false'),
)


def check_tracked_repository(root: Path, errors: list[str]) -> None:
    """No private D1 export, unpublishable picks file or provider data file may be tracked."""
    try:
        tracked = subprocess.run(
            ["git", "ls-files", "-z", "--", "*.json"], cwd=root, capture_output=True, check=True
        ).stdout.decode("utf-8").split("\0")
    except (OSError, subprocess.CalledProcessError):
        _fail(errors, "could not list tracked files (git unavailable)")
        return
    for rel in filter(None, tracked):
        if any(Path(rel).match(pattern) for pattern in UNTRACKABLE):
            _fail(errors, f"tracked file {rel} holds provider data and must not be committed")
        if "node_modules/" in rel:
            continue
        path = root / rel
        if not path.is_file() or path.stat().st_size > 5_000_000:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if any(rx.search(text) for rx in PRIVATE_EXPORT_MARKERS):
            _fail(errors, f"tracked file {rel} looks like a private prediction export")
    for season_dir in sorted((root / "seasons").glob("GL*")):
        season_cfg = glcore.load_json(season_dir / "season.json") or {}
        decision = publication_eligibility(season_cfg)
        if not decision["eligible"] and season_cfg.get("pick_corrections"):
            _fail(errors, f"{season_dir.name}/season.json holds pick_corrections but publication is blocked "
                          f"({decision['reason']})")
        picks = glcore.load_json(season_dir / "picks.json")
        if picks is None:
            continue
        if not decision["eligible"] and has_predictions(picks):
            _fail(errors, f"{season_dir.name}/picks.json holds predictions but publication is blocked "
                          f"({decision['reason']})")


def run(site: Path, root: Path, check_repo: bool = True) -> dict[str, Any]:
    errors: list[str] = []
    files = check_site_files(site, errors)
    check_text_content(site, files, errors)
    decisions = check_season_payloads(site, root, errors)
    check_auxiliary_files(site, root, errors)
    check_projections(site, root, files, errors)
    check_certification(site, root, errors)
    if check_repo:
        check_tracked_repository(root, errors)
    return {
        "ok": not errors,
        "errors": errors,
        "files_checked": len(files),
        "seasons": {sid: {"eligible": d["eligible"], "status": d["status"]} for sid, d in decisions.items()},
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--site", type=Path, default=glcore.ROOT / "site")
    ap.add_argument("--root", type=Path, default=glcore.ROOT)
    ap.add_argument("--no-repo-scan", action="store_true", help="Skip the tracked-file scan")
    args = ap.parse_args(argv)
    result = run(args.site, args.root, check_repo=not args.no_repo_scan)
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
