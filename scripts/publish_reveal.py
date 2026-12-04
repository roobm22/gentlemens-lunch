"""Turn an authorized D1 reveal into canonical public season inputs (GL-03).

After the commissioner authorizes the reveal and D1 is in a revealed lifecycle
state, export the public-reveal scoring input to a path OUTSIDE this repository
and run:

  python scripts/publish_reveal.py --season GL27 \\
      --d1-export ~/gl-private/GL27-public-reveal.json \\
      --approved-by "Robert" --approved-at 2026-12-09T15:00:00Z

The command

  1. refuses an export inside the repository, a non-public export, a reveal time
     in the future and an approval before the cutoff;
  2. records status "revealed", reveals_at and reveal_authorization in
     seasons/<ID>/season.json;
  3. validates the export through the D1 scoring bridge (publication check,
     rule drift, roster, withdrawn picks, answer normalization, determinism);
  4. writes the revealed effective picks to seasons/<ID>/picks.json;
  5. first writes both files into a scratch copy and re-scores them through the
     website scorer (glcore) and the archive scorer, failing unless they match
     the bridge exactly; only then (and never with --dry-run) writes the real
     files, restoring the originals if a write fails.

The site build, daily refresh, weekly snapshot and monthly backup all read
these two files, so later builds keep the published picks and standings.
Commit them on a branch and merge through a reviewed PR. `--dry-run` performs
every check without writing.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

import d1_scoring_bridge as bridge
import glcore
import public_archive_lib as pal
from publication import publication_eligibility


class RevealError(ValueError):
    pass


def _utc(raw: str, label: str) -> dt.datetime:
    text = raw.strip()
    parsed = dt.datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)
    if parsed.tzinfo is None:
        raise RevealError(f"{label} must include a timezone (e.g. ...Z).")
    return parsed.astimezone(dt.timezone.utc)


def _iso(ts: dt.datetime) -> str:
    return ts.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _insert_after(d: dict[str, Any], after: str, items: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in d.items():
        if k in items:
            continue
        out[k] = v
        if k == after:
            out.update(items)
    for k, v in items.items():
        out.setdefault(k, v)
    return out


def _award_table(categories: list[dict[str, Any]]) -> dict[str, Any]:
    return {c["id"]: {"status": c["status"], "points": c["points_awarded"]} for c in categories}


def prepare_reveal(
    root: Path,
    season_id: str,
    d1_export: dict[str, Any],
    approved_by: str,
    approved_at: dt.datetime,
    now: dt.datetime,
    reveals_at: dt.datetime | None = None,
) -> dict[str, Any]:
    season_path = root / "seasons" / season_id / "season.json"
    season = glcore.load_json(season_path)
    if not isinstance(season, dict):
        raise RevealError(f"seasons/{season_id}/season.json not found")
    if season.get("status") == "final":
        raise RevealError(f"{season_id} is final; its published record is not rewritten.")
    if not approved_by.strip():
        raise RevealError("--approved-by is required")
    comp = d1_export.get("competition") or {}
    if comp.get("id") != season_id:
        raise RevealError(f"Export is for '{comp.get('id')}', not '{season_id}'.")
    if comp.get("lifecycle_state") not in ("revealed", "settling"):
        raise RevealError("D1 lifecycle_state must be 'revealed' or 'settling' before publication.")

    reveal_ts = reveals_at or (_utc(comp["reveals_at"], "D1 reveals_at") if comp.get("reveals_at") else None)
    if reveal_ts is None:
        raise RevealError("No reveal time: D1 reveals_at is empty; pass --reveals-at.")
    if approved_at > now:
        raise RevealError("--approved-at is in the future.")

    candidate = _insert_after(
        copy.deepcopy(season),
        "picks_close",
        {
            "reveals_at": _iso(reveal_ts),
            "reveal_authorization": {
                "approved_by": approved_by.strip(),
                "approved_at": _iso(approved_at),
                "scope": "season",
                "source_effective_set_sha256": d1_export.get("effective_set_sha256"),
                "source_exported_at": d1_export.get("exported_at"),
            },
        },
    )
    candidate["status"] = "revealed"
    decision = publication_eligibility(candidate, now)
    if not decision["eligible"]:
        raise RevealError(f"Reveal is not publishable yet: {decision['reason']}")

    results = glcore.load_json(root / "seasons" / season_id / "results.json", {}) or {}
    prices = glcore.load_json(root / "seasons" / season_id / "prices.json")
    bridged = bridge.run_bridge(
        d1_export, season_config=candidate, results_override=results,
        prices_override=prices, as_of=now, root=root,
    )
    picks = {
        pid: {qid: v for qid, v in sorted(row.items()) if v not in (None, "")}
        for pid, row in sorted(bridged["phase4_export"]["competitions"][0]["revealed_predictions"].items())
    }
    picks = {pid: row for pid, row in picks.items() if row}
    return {"season": candidate, "picks": picks, "bridged": bridged, "decision": decision}


def verify_canonical_parity(root: Path, season_id: str, bridged: dict[str, Any], now: dt.datetime) -> dict[str, Any]:
    """Website scorer, archive scorer and bridge must agree on every award and standing."""
    saved = glcore.ROOT, glcore.SEASONS
    glcore.ROOT, glcore.SEASONS = root, root / "seasons"
    try:
        site_scored = glcore.score_season(season_id)
        bundle = pal.load_public_data_bundle(root=root, now=now)
    finally:
        glcore.ROOT, glcore.SEASONS = saved
    entry = bundle["seasons"][season_id]
    if not entry["reveal_eligibility"]["eligible"]:
        raise RevealError("Archive loader does not consider the canonical season publishable.")
    archive_scored = pal.score_season_from_inputs(entry["raw_season"], entry["picks"], entry["results"], entry["prices"])
    ref = bridged["scored"]
    for label, scored in (("website", site_scored), ("archive", archive_scored)):
        if _award_table(scored["categories"]) != _award_table(ref["categories"]):
            raise RevealError(f"{label} scorer awards differ from the bridge for {season_id}.")
        for key in ("standings_current", "standings_projected", "champions"):
            if scored[key] != ref[key]:
                raise RevealError(f"{label} scorer {key} differs from the bridge for {season_id}.")
    return {"categories": len(ref["categories"]), "players": len(ref["season"]["players"]),
            "standings_projected": ref["standings_projected"]}


STAGE_PATHS = ("players.json", "aliases.json", "history.json", "seasons",
               "archive/historical-data", "archive/historical-sources")


def write_reveal(root: Path, season_id: str, prepared: dict[str, Any]) -> None:
    """Write both canonical files, restoring the originals if either write fails."""
    sdir = root / "seasons" / season_id
    targets = {sdir / "season.json": prepared["season"], sdir / "picks.json": prepared["picks"]}
    originals = {path: (path.read_bytes() if path.exists() else None) for path in targets}
    try:
        for path, data in targets.items():
            glcore.save_json(path, data)
    except BaseException:
        for path, raw in originals.items():
            if raw is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(raw)
        raise


def verify_staged(root: Path, season_id: str, prepared: dict[str, Any], now: dt.datetime) -> dict[str, Any]:
    """Write the reveal into a scratch copy and check three-way parity there first."""
    with tempfile.TemporaryDirectory(prefix="gl-reveal-stage-") as td:
        staged = Path(td)
        for rel in STAGE_PATHS:
            src = root / rel
            if src.is_dir():
                shutil.copytree(src, staged / rel)
            elif src.exists():
                (staged / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, staged / rel)
        write_reveal(staged, season_id, prepared)
        return verify_canonical_parity(staged, season_id, prepared["bridged"], now)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Publish an authorized D1 reveal into canonical season inputs.")
    ap.add_argument("--season", required=True)
    ap.add_argument("--d1-export", type=Path, required=True, help="public-reveal export stored OUTSIDE the repo")
    ap.add_argument("--approved-by", required=True)
    ap.add_argument("--approved-at", required=True, help="UTC ISO time of the commissioner's authorization")
    ap.add_argument("--reveals-at", default=None, help="Override when D1 reveals_at is empty (UTC ISO)")
    ap.add_argument("--root", type=Path, default=glcore.ROOT)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    root = args.root.resolve()
    export_path = args.d1_export.expanduser().resolve()
    if export_path.is_relative_to(root):
        raise RevealError("The D1 export must be stored outside the repository checkout.")
    export = glcore.load_json(export_path)
    if not isinstance(export, dict):
        raise RevealError(f"Export not found: {export_path}")
    now = dt.datetime.now(dt.timezone.utc)
    prepared = prepare_reveal(
        root, args.season, export, args.approved_by, _utc(args.approved_at, "--approved-at"), now,
        _utc(args.reveals_at, "--reveals-at") if args.reveals_at else None,
    )
    summary: dict[str, Any] = {"season": args.season, "dry_run": args.dry_run,
                               "decision": prepared["decision"]["reason"],
                               "players_with_picks": len(prepared["picks"])}
    summary["parity"] = verify_staged(root, args.season, prepared, now)
    if not args.dry_run:
        write_reveal(root, args.season, prepared)
        summary["next"] = ("Run scripts/build.py and scripts/check_publication.py, review the diff, "
                           "then commit seasons/<ID>/season.json and picks.json on a branch for PR review.")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RevealError, pal.PrivacyViolationError, pal.IntegrityError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
