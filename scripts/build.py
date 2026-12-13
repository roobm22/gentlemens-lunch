"""Score every season and write the website's data files.

  python scripts/build.py

Writes site/data/index.json and site/data/<ID>.json, plus site/data/prices-<ID>.json (a copy of
the price file of a season that is not final). Never reads private/.
A registered sports or event question also gets its calendar and any reported candidate result
from seasons/<ID>/event_status.json. A candidate is never scored: results come from results.json.
site/data/<ID>-projections.json is written only when expected_points.site_projection allows it
(written permission, a revealed season and a probability snapshot) and removed otherwise.
A file's "generated_at" is when its content last changed: unchanged data leaves
the file byte-identical, so a rebuild of the same inputs changes nothing.
Prints a flag report (picks that could not be scored) for Robert to review.
"""
from __future__ import annotations

import datetime as dt
import json
import shutil
from pathlib import Path

from glcore import (
    ROOT, SEASONS, answer_review_reason, canon, closest_number, json_text, load_json, match_key,
    TIEBREAK_DEFAULT, save_json, score_season,
)
from make_forms import today_values
import event_status
import expected_points
import observations
import sources
from public_archive_lib import (
    PrivacyViolationError,
    assert_public_payload_safe,
    sanitize_historical_archive_season,
)
from publication import PREVIEW_STATUSES, assert_predictions_publishable

PREVIEW = tuple(sorted(PREVIEW_STATUSES))  # statuses the site renders as a preview

SITE_DATA = ROOT / "site" / "data"
COLLEGE_MASCOT_CATEGORIES = frozenset({"cfp", "march_madness"})


def load_college_display_config(
    sid: str,
    site_data: Path = SITE_DATA,
) -> tuple[dict[str, tuple[str, str]], dict[str, str]]:
    """Normalized (nicknames, display_overrides) from site/data/<ID>-inputs.json, if present."""
    inputs = load_json(site_data / f"{sid}-inputs.json")
    if not isinstance(inputs, dict):
        return {}, {}
    raw_nicknames = inputs.get("collegeTeamNicknames")
    raw_overrides = inputs.get("collegeTeamDisplayOverrides")
    nicknames = {
        match_key(school): (school, nickname)
        for school, nickname in (raw_nicknames.items() if isinstance(raw_nicknames, dict) else ())
        if isinstance(school, str) and isinstance(nickname, str) and nickname.strip()
    }
    overrides = {
        match_key(school): label
        for school, label in (raw_overrides.items() if isinstance(raw_overrides, dict) else ())
        if isinstance(school, str) and isinstance(label, str) and label.strip()
    }
    return nicknames, overrides


def college_display_label(
    raw_value,
    cat: dict,
    nicknames: dict[str, tuple[str, str]],
    overrides: dict[str, str],
) -> str | None:
    """Canonicalize a college team pick or result and format it as 'School Mascot'."""
    canonical = canon(raw_value, cat)
    if canonical is None:
        return None
    key = match_key(canonical)
    if key in overrides:
        return overrides[key]
    if key in nicknames:
        school, nickname = nicknames[key]
        return f"{school} {nickname}"
    return canonical


def _result_text_values(entry: dict | None) -> list[str]:
    if not isinstance(entry, dict):
        return []
    out: list[str] = []
    for field in ("winner", "runner_up", "answer"):
        val = entry.get(field)
        items = val if isinstance(val, list) else [val]
        for item in items:
            if isinstance(item, str) and item.strip():
                out.append(item)
    return out


def add_pick_labels(sid: str, scored: dict, site_data: Path = SITE_DATA) -> None:
    """Attach display-only school+mascot labels for college categories. Never changes picks or scores."""
    nicknames, overrides = load_college_display_config(sid, site_data=site_data)
    if not nicknames and not overrides:
        return
    for cat in scored["categories"]:
        if cat.get("id") not in COLLEGE_MASCOT_CATEGORIES:
            continue
        raw_values: set[str] = {
            v for v in (cat.get("picks") or {}).values() if isinstance(v, str) and v.strip()
        }
        raw_values.update(_result_text_values(cat.get("result")))
        raw_values.update(_result_text_values((cat.get("event") or {}).get("candidate")))
        labels = {}
        for raw in sorted(raw_values):
            label = college_display_label(raw, cat, nicknames, overrides)
            if label is not None:
                labels[raw] = label
        if labels:
            cat["pick_labels"] = labels


def _content(payload: dict) -> str:
    """Everything except the build time, as it would read back from disk."""
    plain = json.loads(json_text(payload))
    plain.pop("generated_at", None)
    return json.dumps(plain, sort_keys=True)


def write_site_data(path: Path, payload: dict) -> bool:
    """Save a data file, giving it a new "generated_at" only when its content changed.
    Returns False when the file was already correct and was left alone."""
    try:
        text = path.read_text(encoding="utf-8")
        previous = json.loads(text)
        stamp = previous["generated_at"]
    except (OSError, ValueError, KeyError, TypeError):
        text = previous = stamp = None  # missing or unreadable: write it fresh
    if previous is not None and _content(previous) == _content(payload):
        payload = {**payload, "generated_at": stamp}
        if json_text(payload) == text:
            return False
    save_json(path, payload)
    return True


def copy_if_changed(source: Path, target: Path) -> None:
    if not target.is_file() or target.read_bytes() != source.read_bytes():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)


def category_market_info(cat: dict, prices: dict | None) -> dict:
    live = cat.get("live") or {}
    if live.get("kind") != "price" or not prices:
        return {}
    sym = live["symbol"]
    return {
        "symbol": sym,
        "start": (prices.get("start") or {}).get("values", {}).get(sym),
        "latest": (prices.get("latest") or {}).get(sym),
    }


def add_observations(registry: dict, season: dict, scored: dict) -> None:
    """Per-instrument source, times and staleness instants for the Markets tab."""
    prices = scored["prices"]
    derived = observations.from_prices(registry, season, prices)
    mapping, _ = sources.season_mapping(registry, season)
    for cat in scored["categories"]:
        iids = [i for i in mapping.get(cat["id"]) or [] if i in registry["instruments"]]
        if not iids:
            continue
        views = [observations.site_view(registry, derived.get(i), registry["instruments"][i]) for i in iids]
        kind = (cat.get("live") or {}).get("kind")
        if kind == "price":
            cat["market"]["observation"] = views[0]
        elif kind:
            cat["market"]["quotes"] = [
                {"symbol": registry["instruments"][i]["symbol"],
                 "value": (derived.get(i) or {}).get("value"), **view}
                for i, view in zip(iids, views)]
        else:  # a policy rate: an informational check beside the manual reference
            check = ((prices or {}).get("rate_checks") or {}).get(iids[0]) or {}
            cat["market"]["reference_check"] = {
                **views[0], "value": check.get("value"), "effective_date": check.get("effective_date")}


def add_events(registry: dict, sid: str, scored: dict) -> None:
    """Calendar, reported state and any candidate for the Schedule tab. Display only: the scores,
    statuses and standings were computed before this, from results.json."""
    events = event_status.season_events(registry, sid)
    if not events:
        return
    try:
        stored = event_status.load(SEASONS / sid, sid, registry)
    except ValueError as exc:  # the release check refuses it; the site still builds
        print(f"WARNING {sid} event status ignored: {exc}")
        stored = event_status.empty(sid)
    by_category = {e["category_id"]: (eid, e) for eid, e in events.items()}
    for cat in scored["categories"]:
        if cat["id"] in by_category:
            eid, event = by_category[cat["id"]]
            cat["event"] = event_status.site_event(registry, event, stored["events"].get(eid))


def write_projection(sid: str, season: dict, registry: dict | None, revealed: bool, now: str) -> str | None:
    """Write or remove a season's projections file. Returns the path the season data advertises."""
    target = SITE_DATA / f"{sid}-projections.json"
    projection = (expected_points.site_projection(SEASONS / sid, season, registry,
                                                  dt.datetime.now(dt.timezone.utc)) if revealed else None)
    if projection is None:
        target.unlink(missing_ok=True)
        return None
    payload = {"generated_at": now, **projection}
    assert_public_payload_safe(payload, f"site_data:{sid}-projections")
    write_site_data(target, payload)
    return f"data/{sid}-projections.json"


def flags_for(scored: dict, players: dict) -> list[str]:
    out = []
    for c in scored["categories"]:
        for pid, pick in c["picks"].items():
            name = players.get(pid, {}).get("name", pid)
            if pick in (None, ""):
                out.append(f"{scored['season']['id']} {c['id']}: no pick for {name}")
            elif c["type"] == "closest" and closest_number(pick, c.get("unit")) is None:
                kind = "date" if c.get("unit") == "date" else "number"
                out.append(f"{scored['season']['id']} {c['id']}: {name}'s pick '{pick}' is not a {kind}")
            elif c["type"] == "ranking" and "error" in c["detail"].get(pid, {}):
                out.append(f"{scored['season']['id']} {c['id']}: {name}'s ranking '{pick}' is incomplete")
            elif c["status"] in ("final", "live") and (why := answer_review_reason(c, pick, c["result"])):
                out.append(f"{scored['season']['id']} {c['id']}: {name}'s pick '{pick}' {why}; Robert to rule")
    return out


def _build_historical_archive_payload(
    entry: dict,
    players: dict,
    generated_at: str,
) -> tuple[dict, dict] | None:
    sid = entry["id"]
    raw_hist = load_json(ROOT / entry["data_path"])
    clean_hist = sanitize_historical_archive_season(sid, raw_hist, root=ROOT)
    if sid == "GL16":
        completeness = clean_hist.get("completeness") or {}
        if (
            any(completeness.get(field) != "complete" for field in ("picks", "results", "standings"))
            or not clean_hist.get("categories")
            or not clean_hist.get("official_recorded_standings")
        ):
            return None
    hnames = clean_hist.get("historical_display_names") or {}
    players_out = [
        {
            "id": pid,
            **players.get(pid, {"name": pid}),
            **({"historical_name": hnames[pid]} if hnames.get(pid) else {}),
        }
        for pid in clean_hist.get("players") or []
    ]

    withdrawn_set = set(clean_hist.get("withdrawn_dnp_players") or [])
    categories_out = []
    for cat in clean_hist.get("categories") or []:
        raw_res = dict(cat.get("result") or {})
        is_cancelled = bool(cat.get("cancelled")) or raw_res.get("status") == "cancelled"
        cat_status = "cancelled" if is_cancelled else raw_res.get("status", "final")
        is_redacted = bool(raw_res.get("value_redacted_for_privacy"))

        official_scores = cat.get("official_recorded_scores") or {}
        cat_picks = cat.get("picks") or {}
        picks_map = {}
        detail_map = {}
        points_awarded = {}
        for pid in clean_hist.get("players") or []:
            if is_redacted:
                picks_map[pid] = None
                detail_map[pid] = {"redacted": True}
            else:
                p_entry = cat_picks.get(pid)
                picks_map[pid] = p_entry.get("raw") if isinstance(p_entry, dict) else p_entry
                if pid in withdrawn_set:
                    detail_map[pid] = {"withdrawn": True}
            pts_val = official_scores.get(pid)
            points_awarded[pid] = (
                0 if (pts_val is None or pid in withdrawn_set or is_cancelled) else pts_val
            )

        clean_result = {}
        for k in (
            "winner",
            "runner_up",
            "answer",
            "order",
            "gold",
            "silver",
            "bronze",
            "value_redacted_for_privacy",
            "note",
        ):
            if k in raw_res:
                clean_result[k] = raw_res[k]
        if not is_redacted and "value" in raw_res:
            clean_result["value"] = raw_res["value"]

        cat_out = {
            "id": cat["id"],
            "name": cat.get("name", cat["id"]),
            "question": cat.get("question", cat.get("name", cat["id"])),
            "group": cat.get("group", "General"),
            "type": cat["type"],
            "points": cat.get("points"),
            "date": cat.get("date"),
            "unit": cat.get("unit"),
            "cancelled": is_cancelled,
            "status": cat_status,
            "result": clean_result,
            "points_awarded": points_awarded,
            "detail": detail_map,
            "picks": picks_map,
            "result_meta": {
                k: v for k, v in raw_res.items() if k in ("date", "source", "note", "score")
            },
            "market": {},
        }
        if cat.get("notes"):
            cat_out["notes"] = cat["notes"]
        categories_out.append(cat_out)

    standings = clean_hist.get("official_recorded_standings") or []
    indep = clean_hist.get("independent_verification") or {}
    reconciliation = {
        "status": indep.get("status"),
        "scoring_rule_applied": indep.get("scoring_rule_applied"),
        "champion_verified": indep.get("champion_verified"),
        "winning_points_verified": indep.get("winning_points_verified"),
        "standings": indep.get("standings") or [],
        "discrepancies": indep.get("discrepancies") or [],
        "commissioner_notes": indep.get("commissioner_notes") or [],
        "official_standings_note": clean_hist.get("official_recorded_standings_note"),
    }

    out = {
        "generated_at": generated_at,
        "season": {
            "id": clean_hist["id"],
            "year": clean_hist["year"],
            "title": clean_hist["title"],
            "status": "final",
            "edition": clean_hist.get("edition"),
            "venue": clean_hist.get("venue"),
            "picks_close": clean_hist.get("picks_close"),
            "settlement_date": clean_hist.get("settlement_date"),
            "players": clean_hist.get("players") or [],
            "archive_mode": "historical_archive",
            "completeness": clean_hist.get("completeness") or {},
            "provenance": clean_hist.get("provenance"),
            "champion_notes": clean_hist.get("champion_notes"),
            "scoring_rules_historical": clean_hist.get("scoring_rules_historical"),
            "withdrawn_dnp_players": clean_hist.get("withdrawn_dnp_players") or [],
            "withdrawn_dnp_note": clean_hist.get("withdrawn_dnp_note"),
            "settlement_note": clean_hist.get("champion_notes"),
            "source_documents": clean_hist.get("source_documents") or [],
        },
        "players": players_out,
        "categories": categories_out,
        "standings_current": standings,
        "standings_projected": standings,
        "champions": clean_hist.get("official_champions") or [],
        "tiebreak": None,
        "tiebreak_projected": None,
        "prices_as_of": None,
        "prices_start_date": None,
        "market_caps": {},
        "today": {},
        "historical_reconciliation": reconciliation,
    }
    meta = {
        "id": sid,
        "title": clean_hist.get("title", sid),
        "status": "final",
        "settlement_date": clean_hist.get("settlement_date"),
        "archive_mode": "historical_archive",
    }
    assert_public_payload_safe(out, f"site_data:{sid}")
    return out, meta


def main():
    index = load_json(SEASONS / "index.json")
    players = {k: v for k, v in load_json(ROOT / "players.json").items() if not k.startswith("_")}
    history = load_json(ROOT / "history.json", []) or []
    reconciliation_doc = load_json(
        ROOT / "archive" / "historical-data" / "reconciliation-GL23-GL26.json", {}
    ) or {}
    reconciliation_by_season = reconciliation_doc.get("seasons") or {}
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes")

    seasons_meta, all_flags, written = [], [], []
    title_ties = {}  # final seasons whose title was decided by a tiebreak
    settlement_rules = None
    built_ids = []
    # The release checks require the registry; a scratch copy without it just gets no metadata.
    registry = sources.load_registry() if (ROOT / sources.REGISTRY_NAME).exists() else None
    for sid in index["seasons"]:
        # One authoritative publication check (publication.py) before anything is scored:
        # unrevealed, locked, unknown, withheld or inconsistent seasons must have no picks.
        raw_season = load_json(SEASONS / sid / "season.json")
        raw_picks = load_json(SEASONS / sid / "picks.json")
        reveal = assert_predictions_publishable(raw_season, raw_picks, context="site build")
        if not reveal["eligible"] and raw_season.get("pick_corrections"):
            raise PrivacyViolationError(
                f"Refusing site build: pick_corrections present in unpublished season '{sid}'."
            )
        scored = score_season(sid)
        season = scored["season"]
        for c in scored["categories"]:
            c["market"] = category_market_info(c, scored["prices"])
            if not reveal["eligible"]:
                if any(v not in (None, "") for v in (c.get("picks") or {}).values()):
                    raise PrivacyViolationError(
                        f"Refusing site build: non-null pick in unpublished payload for '{sid}'."
                    )
                c["detail"] = {}  # no per-contestant scoring detail before publication
        if registry:
            add_events(registry, sid, scored)
            if season.get("status") != "final":
                # The fed funds "today" value follows the latest federalreserve.gov check.
                refs = observations.rate_references(registry, raw_season, scored["prices"])
                for cats in (raw_season["categories"], season["categories"], scored["categories"]):
                    observations.apply_rate_references(cats, refs)
        if reveal["eligible"]:
            add_pick_labels(sid, scored)
        snapshot = SITE_DATA / f"prices-{sid}.json"
        if season.get("status") == "final" or scored["prices"] is None:
            snapshot.unlink(missing_ok=True)  # a final season's prices are frozen in <ID>.json
        else:
            if registry:
                add_observations(registry, season, scored)
            assert_public_payload_safe(scored["prices"], f"site_data:prices-{sid}")
            copy_if_changed(SEASONS / sid / "prices.json", snapshot)  # the hourly baseline
        out = {
            "generated_at": now,
            "season": {k: v for k, v in season.items() if k not in ("categories", "source_files")},
            "players": [{"id": p, **players.get(p, {"name": p})} for p in season["players"]],
            "categories": scored["categories"],
            "standings_current": scored["standings_current"],
            "standings_projected": scored["standings_projected"],
            "champions": scored["champions"],
            "tiebreak": scored["tiebreak"],
            "tiebreak_projected": scored["tiebreak_projected"],
            "prices_as_of": (scored["prices"] or {}).get("as_of"),
            "prices_start_date": ((scored["prices"] or {}).get("start") or {}).get("date"),
            "market_caps": (scored["prices"] or {}).get("market_caps") or {},
            "today": today_values(season, scored["prices"]),
        }
        if (scored["prices"] or {}).get("refresh"):  # partial-refresh notice for the Markets tab
            out["prices_refresh"] = scored["prices"]["refresh"]
        if sid in reconciliation_by_season:
            out["historical_reconciliation"] = reconciliation_by_season[sid]
        if reveal["eligible"] and season.get("status") != "final":
            out["projection_fallback"] = expected_points.site_fallback_projection(
                SEASONS / sid, raw_season, registry, dt.datetime.now(dt.timezone.utc)
            )
        projections = write_projection(sid, raw_season, registry, reveal["eligible"], now)
        if projections:
            out["projections_file"] = projections
        for ext, key in (("html", "sheet_url"), ("pdf", "sheet_pdf_url")):
            sheet = ROOT / "forms" / sid / f"picks_sheet.{ext}"
            if sheet.exists():  # printable sheet, linked from the next-season preview
                copy_if_changed(sheet, ROOT / "site" / "sheets" / f"{sid}.{ext}")
                out[key] = f"sheets/{sid}.{ext}"
        if settlement_rules is None and any(c.get("settles") for c in season["categories"]):
            # newest season with written settlement rules -> shown on the Rules tab
            settlement_rules = {
                "season": sid, "title": season.get("title", sid), "groups": season.get("settlement", {}),
                "categories": [{"name": c["name"], "group": c["group"], "settles": c["settles"]}
                               for c in season["categories"] if c.get("settles")],
            }
        assert_public_payload_safe(out, f"site_data:{sid}")
        if write_site_data(SITE_DATA / f"{sid}.json", out):
            written.append(f"{sid}.json")
        built_ids.append(sid)
        seasons_meta.append({"id": sid, "title": season.get("title", sid), "status": season.get("status"),
                             "settlement_date": season.get("settlement_date")})
        tb = scored["tiebreak"]
        if season.get("status") == "final" and tb and tb.get("holder"):
            # shown in the Hall of Champions (Robert, 2026-12-12)
            title_ties[sid] = {**tb, "pot_split": season.get("tiebreak", TIEBREAK_DEFAULT) == "split_pot"}
        if reveal["eligible"]:  # flags quote picks, so only for published seasons
            all_flags += flags_for(scored, players)

    # Add the historical archive seasons cleared for the website.
    archive_index = load_json(ROOT / "archive" / "historical-data" / "index.json", {}) or {}
    seen_ids = set(built_ids)
    for entry in reversed(archive_index.get("seasons") or []):
        sid = entry.get("id")
        if not sid or sid in seen_ids:
            continue
        if entry.get("source_type") not in ("historical_archive_json", "historical_founding_json"):
            continue
        payload = _build_historical_archive_payload(entry, players, now)
        if payload is None:
            continue
        out, meta = payload
        if write_site_data(SITE_DATA / f"{sid}.json", out):
            written.append(f"{sid}.json")
        built_ids.append(sid)
        seen_ids.add(sid)
        seasons_meta.append(meta)

    if "GL16" not in seen_ids:
        (SITE_DATA / "GL16.json").unlink(missing_ok=True)
        history = [entry for entry in history if entry["season"] != "GL16"]

    # A title decided by a tiebreak lists the other tied leaders too, while the champion stays the
    # jacket winner. Only when the scored tie agrees with history.json.
    for entry in history:
        tb = title_ties.get(entry["season"])
        if tb and entry.get("champions") == [tb["holder"]] and entry.get("points") == tb["points"]:
            entry["tied_with"] = [p for p in tb["tied"] if p != tb["holder"]]
            entry["jacket_rule"] = tb["rule"]
            entry["pot_split"] = tb["pot_split"]

    index_payload = {
        "generated_at": now, "active": index["active"], "seasons": seasons_meta,
        "players": players, "history": history, "settlement_rules": settlement_rules,
    }
    assert_public_payload_safe(index_payload, "site_data:index")
    if write_site_data(SITE_DATA / "index.json", index_payload):
        written.append("index.json")
    print(f"Built site data for {', '.join(built_ids)} -> {SITE_DATA.relative_to(ROOT)}")
    print(f"Data files rewritten: {', '.join(written) or 'none'}")
    if all_flags:
        print("\nFLAGS for Robert:")
        for f in all_flags:
            print("  -", f)


if __name__ == "__main__":
    main()
