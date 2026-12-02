"""Shared privacy, integrity, allowlist, and source-loading utilities for
Gentlemen's Lunch public backups and historical standings snapshots.

Design principles:
- Explicit allowlists for every exported record and field.
- Fail closed whenever public-data eligibility cannot be established.
- Never trust generated website JSON blindly; re-validate and scan every payload.
- Enforce GL21 Category 15 privacy redaction and zero email/credential leakage.
- Zero external dependencies beyond the Python 3.12+ standard library and glcore.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import re
import subprocess
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import glcore

SCHEMA_VERSION = "1.0.0"
REFERENCE_TZ = ZoneInfo("America/New_York")

ARCHIVE_DIR = glcore.ROOT / "archive"
HISTORICAL_DATA_DIR = ARCHIVE_DIR / "historical-data"
HISTORICAL_SOURCES_DIR = ARCHIVE_DIR / "historical-sources"
MONTHLY_BACKUPS_DIR = ARCHIVE_DIR / "monthly-backups"
WEEKLY_SNAPSHOTS_DIR = ARCHIVE_DIR / "weekly-snapshots"
FINAL_SNAPSHOTS_DIR = ARCHIVE_DIR / "final-snapshots"
BACKUP_HEALTH_PATH = ARCHIVE_DIR / "backup-health.json"

# Explicit lifecycle allowlist for prediction reveal eligibility.
REVEALED_SEASON_STATUSES = frozenset({"live", "active", "revealed", "settling", "final"})
UNREVEALED_SEASON_STATUSES = frozenset({"planning", "picks_open", "draft", "open", "locked", "closed"})

# Explicit field allowlists.
ALLOWED_PLAYER_FIELDS = frozenset({"name", "role"})
ALLOWED_SEASON_FIELDS = frozenset({
    "id",
    "year",
    "title",
    "status",
    "picks_made_at",
    "picks_open",
    "picks_close",
    "reveals_at",
    "finalized_at",
    "settlement_date",
    "settlement_holiday",
    "players",
    "tiebreak",
    "defending_champion",
    "tiebreak_note",
    "settlement_note",
    "notes",
    "settlement",
})
ALLOWED_CATEGORY_FIELDS = frozenset({
    "id",
    "name",
    "question",
    "group",
    "type",
    "points",
    "date",
    "unit",
    "items",
    "choices",
    "live",
    "reference",
    "reference_text",
    "settles",
    "sheet_settles",
    "source",
    "cancelled",
})
ALLOWED_RESULT_FIELDS = frozenset({
    "status",
    "winner",
    "runner_up",
    "answer",
    "value",
    "order",
    "caps",
    "date",
    "score",
    "source",
    "note",
    "cancelled",
})
ALLOWED_PRICE_FIELDS = frozenset({
    "as_of",
    "source",
    "latest",
    "market_caps",
    "start",
})
ALLOWED_HISTORY_FIELDS = frozenset({"season", "champions", "points", "note"})
ALLOWED_HISTORICAL_ARCHIVE_FIELDS = frozenset({
    "schema_version",
    "id",
    "year",
    "title",
    "edition",
    "venue",
    "picks_close",
    "settlement_date",
    "completeness",
    "provenance",
    "source_documents",
    "players",
    "historical_display_names",
    "official_champions",
    "official_winning_points",
    "champion_confirmation_status",
    "champion_notes",
    "roster_note",
    "intermediate_standings_recorded",
    "known_categories_from_emails",
    "scoring_rules_historical",
    "official_recorded_standings",
    "official_recorded_standings_note",
    "official_milestone_standings_2017_06_13",
    "official_milestone_standings_2019_10_31",
    "preliminary_2022_11_22_standings",
    "legacy_recorded_standings",
    "legacy_unscored_players",
    "independent_verification",
    "withdrawn_dnp_players",
    "withdrawn_dnp_note",
    "categories",
})
ALLOWED_HISTORICAL_CATEGORY_FIELDS = frozenset({
    "id",
    "sort_order",
    "name",
    "question",
    "group",
    "type",
    "points",
    "date",
    "unit",
    "source_label",
    "cancelled",
    "result",
    "picks",
    "official_recorded_scores",
    "legacy_recorded_scores",
    "independent_verified_scores",
    "independent_verified_scores_dense_tie_sensitivity",
    "notes",
})
ALLOWED_MANIFEST_FILE_FIELDS = frozenset({
    "season",
    "year",
    "original_filename",
    "archived_path",
    "format",
    "document_role",
    "source_date",
    "submission_deadline_noted",
    "pages",
    "bytes",
    "sha256",
    "byte_for_byte_verified",
})

# Privacy scanning rules.
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
FORBIDDEN_KEY_NAMES = frozenset({
    "email",
    "emails",
    "email_address",
    "email_addresses",
    "password",
    "passwd",
    "api_key",
    "api_token",
    "secret",
    "secrets",
    "private_key",
    "backup_key",
    "hmac_key",
    "hmac_signature",
    "edit_url",
    "edit_link",
    "response_edit_url",
    "audit_hash",
    "event_hash",
    "prev_event_hash",
    "payload_hash",
    "idempotency_key",
    "prediction_versions",
    "raw_email",
    "raw_emails",
    "venmo",
    "phone",
    "phone_number",
    "home_address",
    "cloudflare_api_token",
    "session_token",
    "access_code",
})
SENSITIVE_VALUE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email_address", EMAIL_RE),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("google_form_edit_link", re.compile(r"docs\.google\.com/forms/[^\s]*edit2=", re.IGNORECASE)),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._-]{20,}\b")),
    ("stripe_or_secret_key", re.compile(r"\bsk_(?:live|test)_[A-Za-z0-9]{16,}\b")),
)


class PrivacyViolationError(ValueError):
    """Raised when private, unrevealed, redacted, or forbidden data is detected."""


class IntegrityError(ValueError):
    """Raised when checksum, schema, or historical consistency checks fail."""


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def format_iso_utc(ts: dt.datetime) -> str:
    return ts.astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def format_iso_et(ts: dt.datetime) -> str:
    return ts.astimezone(REFERENCE_TZ).isoformat(timespec="seconds")


def parse_iso_timestamp(raw: str | None) -> dt.datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=dt.timezone.utc)
    return parsed


def canonical_json_bytes(data: Any) -> bytes:
    """Deterministic UTF-8 canonical JSON bytes with strict finite-number enforcement."""
    text = json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return text.encode("utf-8")


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha256_canonical_json(data: Any) -> str:
    return sha256_bytes(canonical_json_bytes(data))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def write_strict_json(path: Path, data: Any) -> int:
    """Serialize strict JSON (no NaN/Infinity), write atomically-ish, and return byte length."""
    text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    encoded = text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with open(tmp_path, "wb") as f:
        f.write(encoded)
    tmp_path.replace(path)
    return len(encoded)


def git_head_sha(root: Path) -> str | None:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=str(root),
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return out or None
    except Exception:
        return None


def filter_allowlist(obj: dict[str, Any], allowed_keys: frozenset[str]) -> dict[str, Any]:
    """Return a shallow copy containing strictly allowlisted keys."""
    return {k: v for k, v in obj.items() if k in allowed_keys}


def assert_public_payload_safe(payload: Any, context: str = "payload") -> None:
    """Recursively scan a candidate public JSON structure and fail closed on any
    private field, email address, credential pattern, or non-finite float.

    Never includes the matched sensitive value in the raised error message.
    """
    def _walk(node: Any, path: str) -> None:
        if node is None or isinstance(node, bool):
            return
        if isinstance(node, int):
            return
        if isinstance(node, float):
            if not math.isfinite(node):
                raise IntegrityError(f"{context}: non-finite number at {path}")
            return
        if isinstance(node, str):
            for label, pattern in SENSITIVE_VALUE_PATTERNS:
                if pattern.search(node):
                    raise PrivacyViolationError(
                        f"{context}: forbidden {label} detected at {path} (value redacted)"
                    )
            return
        if isinstance(node, list):
            for idx, item in enumerate(node):
                _walk(item, f"{path}[{idx}]")
            return
        if isinstance(node, dict):
            for key, val in node.items():
                if not isinstance(key, str):
                    raise IntegrityError(f"{context}: non-string key at {path}")
                key_lower = key.strip().lower()
                if key_lower in FORBIDDEN_KEY_NAMES:
                    raise PrivacyViolationError(
                        f"{context}: forbidden private key '{key}' at {path}.{key}"
                    )
                for label, pattern in SENSITIVE_VALUE_PATTERNS:
                    if pattern.search(key):
                        raise PrivacyViolationError(
                            f"{context}: forbidden {label} in key at {path}"
                        )
                _walk(val, f"{path}.{key}")
            return
        raise IntegrityError(f"{context}: unsupported JSON type {type(node).__name__} at {path}")

    _walk(payload, "$")


def has_any_non_null_pick(picks: dict[str, Any] | None) -> bool:
    if not picks:
        return False
    for player_picks in picks.values():
        if not isinstance(player_picks, dict):
            continue
        for value in player_picks.values():
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                continue
            if isinstance(value, list) and len(value) == 0:
                continue
            return True
    return False


def evaluate_reveal_eligibility(
    season: dict[str, Any],
    picks: dict[str, Any] | None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Determine whether predictions for a season are eligible for public export.

    Fails closed:
    - Only statuses in REVEALED_SEASON_STATUSES may expose predictions.
    - Explicit `picks_revealed: false` or a future `reveals_at` blocks reveal.
    - If a season is NOT eligible for reveal AND any non-null pick exists in the
      source data, raises PrivacyViolationError without printing any pick value.
    """
    now = now or utc_now()
    season_id = str(season.get("id", "unknown"))
    status = str(season.get("status") or "").strip().lower()
    explicit_flag = season.get("picks_revealed")
    reveals_at_raw = season.get("reveals_at")
    reveals_at = parse_iso_timestamp(reveals_at_raw) if reveals_at_raw else None

    eligible = False
    reason = ""

    if explicit_flag is False:
        eligible = False
        reason = "Explicit picks_revealed=false flag prevents public prediction export."
    elif status in UNREVEALED_SEASON_STATUSES:
        eligible = False
        reason = f"Season status '{status}' is pre-reveal; predictions are withheld."
    elif status in REVEALED_SEASON_STATUSES:
        if reveals_at is not None and now < reveals_at:
            eligible = False
            reason = f"Season reveals_at ({reveals_at_raw}) has not been reached."
        else:
            eligible = True
            reason = f"Season status '{status}' permits public export of revealed predictions."
    else:
        eligible = False
        reason = f"Unrecognized season status '{status}'; failing closed on prediction visibility."

    if not eligible and has_any_non_null_pick(picks):
        raise PrivacyViolationError(
            f"PRIVACY_VIOLATION: unrevealed predictions detected for season '{season_id}' "
            f"(status='{status}'); refusing public export or derived standings calculation."
        )

    return {
        "eligible": eligible,
        "status": status or "unknown",
        "reason": reason,
        "reveals_at": reveals_at_raw,
    }


def sanitize_players(raw_players: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Allowlist public contestant display records from players.json."""
    out: dict[str, dict[str, Any]] = {}
    for pid, info in raw_players.items():
        if str(pid).startswith("_"):
            continue
        if not isinstance(info, dict):
            raise IntegrityError(f"Invalid player entry for '{pid}'")
        extra_keys = set(info.keys()) - ALLOWED_PLAYER_FIELDS
        for ek in extra_keys:
            if ek.lower() in FORBIDDEN_KEY_NAMES:
                raise PrivacyViolationError(
                    f"Forbidden private field '{ek}' present on player '{pid}'"
                )
        clean = filter_allowlist(info, ALLOWED_PLAYER_FIELDS)
        if "name" not in clean or not isinstance(clean["name"], str) or not clean["name"].strip():
            raise IntegrityError(f"Missing public display name for player '{pid}'")
        out[pid] = clean
    assert_public_payload_safe(out, "players")
    return out


def sanitize_aliases(raw_aliases: dict[str, Any]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for canonical, variants in raw_aliases.items():
        if str(canonical).startswith("_"):
            continue
        if not isinstance(variants, list):
            raise IntegrityError(f"Invalid aliases list for '{canonical}'")
        out[str(canonical)] = [str(v) for v in variants]
    assert_public_payload_safe(out, "aliases")
    return out


def sanitize_history(raw_history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entry in raw_history:
        if not isinstance(entry, dict):
            raise IntegrityError("Invalid entry in history.json")
        clean = filter_allowlist(entry, ALLOWED_HISTORY_FIELDS)
        if not clean.get("season") or not isinstance(clean.get("champions"), list):
            raise IntegrityError("Malformed champion record in history.json")
        out.append(clean)
    assert_public_payload_safe(out, "history")
    return out


def sanitize_season_metadata(raw_season: dict[str, Any]) -> dict[str, Any]:
    clean = filter_allowlist(raw_season, ALLOWED_SEASON_FIELDS)
    assert_public_payload_safe(clean, f"season:{raw_season.get('id', 'unknown')}")
    return clean


def sanitize_categories(raw_categories: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = [filter_allowlist(cat, ALLOWED_CATEGORY_FIELDS) for cat in raw_categories]
    assert_public_payload_safe(out, "categories")
    return out


def sanitize_results(raw_results: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not raw_results:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for cid, res in raw_results.items():
        if not isinstance(res, dict):
            continue
        out[cid] = filter_allowlist(res, ALLOWED_RESULT_FIELDS)
    assert_public_payload_safe(out, "results")
    return out


def sanitize_prices(raw_prices: dict[str, Any] | None) -> dict[str, Any] | None:
    if not raw_prices:
        return None
    clean = filter_allowlist(raw_prices, ALLOWED_PRICE_FIELDS)
    assert_public_payload_safe(clean, "prices")
    return clean


def sanitize_revealed_picks(
    season: dict[str, Any],
    raw_picks: dict[str, Any] | None,
    reveal_info: dict[str, Any],
) -> dict[str, dict[str, Any]] | None:
    """Allowlist revealed picks strictly for listed players and categories."""
    if not reveal_info["eligible"]:
        if has_any_non_null_pick(raw_picks):
            raise PrivacyViolationError(
                f"PRIVACY_VIOLATION: attempted to sanitize unrevealed picks for '{season.get('id')}'"
            )
        return None
    if raw_picks is None:
        return {}
    player_ids = list(season.get("players", []))
    cat_ids = [c["id"] for c in season.get("categories", [])]
    out: dict[str, dict[str, Any]] = {}
    for pid in player_ids:
        p_raw = raw_picks.get(pid) or {}
        out[pid] = {cid: p_raw.get(cid) for cid in cat_ids}
    assert_public_payload_safe(out, f"picks:{season.get('id', 'unknown')}")
    return out


def verify_gl21_redaction(gl21_data: dict[str, Any], root: Path | None = None) -> None:
    """Enforce GL21 Category 15 privacy redaction and verify no raw GL21 binaries exist."""
    categories = gl21_data.get("categories")
    if not isinstance(categories, list) or not categories:
        raise IntegrityError("GL21 archive is missing categories list.")

    cat15 = None
    for cat in categories:
        if cat.get("id") == "family_milestone_date_redacted" or cat.get("sort_order") == 15:
            cat15 = cat
            break
    if cat15 is None:
        raise IntegrityError("GL21 Category 15 redacted entry is missing.")

    if cat15.get("id") != "family_milestone_date_redacted":
        raise PrivacyViolationError(
            "GL21 Category 15 must retain redacted id 'family_milestone_date_redacted'."
        )

    result = cat15.get("result") or {}
    if result.get("value_redacted_for_privacy") is not True:
        raise PrivacyViolationError("GL21 Category 15 must have result.value_redacted_for_privacy=true.")
    if "value" in result and result["value"] is not None:
        raise PrivacyViolationError("GL21 Category 15 must not contain a public outcome value.")

    picks = cat15.get("picks") or {}
    for pid, p_entry in picks.items():
        if not isinstance(p_entry, dict):
            raise PrivacyViolationError(f"GL21 Category 15 malformed pick entry for '{pid}'.")
        if p_entry.get("raw") is not None or p_entry.get("normalized") is not None:
            raise PrivacyViolationError(
                f"GL21 Category 15 pick for '{pid}' must remain redacted (raw/normalized=null)."
            )

    if root is not None:
        gl21_sources_dir = root / "archive" / "historical-sources" / "GL21"
        if gl21_sources_dir.exists() and any(gl21_sources_dir.iterdir()):
            raise PrivacyViolationError(
                "GL21 raw source documents must remain withheld from archive/historical-sources/GL21/."
            )


def sanitize_historical_archive_season(
    season_id: str,
    raw_data: dict[str, Any],
    root: Path | None = None,
) -> dict[str, Any]:
    """Allowlist and verify a GL16-GL22 historical archive JSON record."""
    clean = filter_allowlist(raw_data, ALLOWED_HISTORICAL_ARCHIVE_FIELDS)
    if "categories" in clean and isinstance(clean["categories"], list):
        clean["categories"] = [
            filter_allowlist(cat, ALLOWED_HISTORICAL_CATEGORY_FIELDS)
            for cat in clean["categories"]
        ]
    if season_id == "GL21":
        verify_gl21_redaction(clean, root=root)
    assert_public_payload_safe(clean, f"historical:{season_id}")
    return clean


def load_and_verify_historical_source_references(root: Path) -> dict[str, Any]:
    """Reference the 19 privacy-cleared historical documents by path and SHA-256
    without duplicating their binary contents. Verifies each file on disk.
    """
    manifest_path = root / "archive" / "historical-sources" / "MANIFEST.json"
    if not manifest_path.exists():
        raise IntegrityError("Missing archive/historical-sources/MANIFEST.json")
    manifest = glcore.load_json(manifest_path)

    # Confirm GL21 raw sources directory is absent or empty.
    gl21_sources_dir = root / "archive" / "historical-sources" / "GL21"
    if gl21_sources_dir.exists() and any(gl21_sources_dir.iterdir()):
        raise PrivacyViolationError("Withheld GL21 source files detected in public repository.")

    references: list[dict[str, Any]] = []
    checksum_map: dict[str, str] = {}
    for entry in manifest.get("files", []):
        rel_path = entry["archived_path"]
        if "/GL21/" in rel_path or rel_path.startswith("archive/historical-sources/GL21"):
            raise PrivacyViolationError(
                "Withheld GL21 source document cannot be referenced as a public archived file."
            )
        abs_path = root / rel_path
        if not abs_path.exists():
            raise IntegrityError(f"Referenced historical source document missing: {rel_path}")
        actual_sha = sha256_file(abs_path)
        expected_sha = entry["sha256"]
        if actual_sha != expected_sha:
            raise IntegrityError(
                f"SHA-256 mismatch for historical source document {rel_path}"
            )
        actual_bytes = abs_path.stat().st_size
        if actual_bytes != entry["bytes"]:
            raise IntegrityError(
                f"Byte size mismatch for historical source document {rel_path}"
            )
        clean_ref = filter_allowlist(entry, ALLOWED_MANIFEST_FILE_FIELDS)
        references.append(clean_ref)
        checksum_map[rel_path] = actual_sha

    withheld = manifest.get("withheld_for_privacy") or []
    result = {
        "manifest_path": "archive/historical-sources/MANIFEST.json",
        "manifest_sha256": sha256_file(manifest_path),
        "verified_document_count": len(references),
        "withheld_for_privacy_count": len(withheld),
        "withheld_for_privacy_seasons": sorted({w.get("season", "") for w in withheld if w.get("season")}),
        "documents": references,
        "checksums_by_path": checksum_map,
    }
    assert_public_payload_safe(result, "historical_source_references")
    return result


def verify_all_11_champions(history: list[dict[str, Any]]) -> dict[str, Any]:
    """Confirm all 11 founding-through-GL26 champions (GL16-GL26) are intact."""
    expected_seasons = [f"GL{yr}" for yr in range(16, 27)]
    by_season = {h["season"]: h for h in history}
    missing = [s for s in expected_seasons if s not in by_season]
    if missing:
        raise IntegrityError(f"Missing confirmed historical champions for seasons: {missing}")
    for s in expected_seasons:
        champs = by_season[s].get("champions") or []
        if not champs:
            raise IntegrityError(f"Empty champions list for confirmed historical season {s}")
    return {
        "verified": True,
        "season_count": len(expected_seasons),
        "seasons": expected_seasons,
    }


def load_public_data_bundle(
    root: Path = glcore.ROOT,
    d1_public_export_path: Path | None = None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Load allowlisted public competition data from the repository, optionally
    layering future public-only D1 competition records when available.

    Empty-database protection: if a D1 public export is absent or empty
    (0 competitions / 0 historical records), valid repository historical and
    season records are preserved untouched and never replaced or cleared.
    """
    now = now or utc_now()
    seasons_dir = root / "seasons"
    index = glcore.load_json(seasons_dir / "index.json")
    if not index or not isinstance(index.get("seasons"), list):
        raise IntegrityError("Missing or invalid seasons/index.json")

    players = sanitize_players(glcore.load_json(root / "players.json") or {})
    aliases = sanitize_aliases(glcore.load_json(root / "aliases.json") or {})
    history = sanitize_history(glcore.load_json(root / "history.json") or [])
    champions_check = verify_all_11_champions(history)

    # Load indexed seasons (GL23-GL27+).
    seasons_data: dict[str, dict[str, Any]] = {}
    for sid in index["seasons"]:
        sdir = seasons_dir / sid
        raw_season = glcore.load_json(sdir / "season.json")
        if not raw_season:
            raise IntegrityError(f"Missing seasons/{sid}/season.json")
        raw_picks = glcore.load_json(sdir / "picks.json")
        raw_results = glcore.load_json(sdir / "results.json")
        raw_prices = glcore.load_json(sdir / "prices.json")
        site_json = glcore.load_json(root / "site" / "data" / f"{sid}.json")

        # Fail closed if unrevealed season contains non-null picks in either
        # seasons/<ID>/picks.json or generated site/data/<ID>.json!
        reveal_info = evaluate_reveal_eligibility(raw_season, raw_picks, now=now)
        if not reveal_info["eligible"] and isinstance(site_json, dict):
            for cat in site_json.get("categories") or []:
                cat_picks = cat.get("picks") or {}
                if any(v not in (None, "") for v in cat_picks.values()):
                    raise PrivacyViolationError(
                        f"PRIVACY_VIOLATION: generated site/data/{sid}.json contains "
                        f"non-null picks for unrevealed season '{sid}'."
                    )

        seasons_data[sid] = {
            "raw_season": raw_season,
            "season": sanitize_season_metadata(raw_season),
            "categories": sanitize_categories(raw_season.get("categories") or []),
            "reveal_eligibility": reveal_info,
            "picks": sanitize_revealed_picks(raw_season, raw_picks, reveal_info),
            "results": sanitize_results(raw_results),
            "prices": sanitize_prices(raw_prices),
            "site_generated_at": (site_json or {}).get("generated_at"),
        }

    # Load historical archive GL16-GL22 + reconciliation.
    hist_index_path = root / "archive" / "historical-data" / "index.json"
    hist_index = glcore.load_json(hist_index_path)
    if not hist_index:
        raise IntegrityError("Missing archive/historical-data/index.json")
    assert_public_payload_safe(hist_index, "historical_archive_index")

    historical_seasons: dict[str, dict[str, Any]] = {}
    for entry in hist_index.get("seasons", []):
        if entry.get("source_type") in ("historical_founding_json", "historical_archive_json"):
            sid = entry["id"]
            data_path = root / entry["data_path"]
            if not data_path.exists():
                raise IntegrityError(f"Missing historical archive file: {entry['data_path']}")
            raw_hist = glcore.load_json(data_path)
            historical_seasons[sid] = sanitize_historical_archive_season(sid, raw_hist, root=root)

    reconciliation_path = root / hist_index.get(
        "reconciliation_path",
        "archive/historical-data/reconciliation-GL23-GL26.json",
    )
    reconciliation = glcore.load_json(reconciliation_path)
    if not reconciliation:
        raise IntegrityError("Missing archive/historical-data/reconciliation-GL23-GL26.json")
    assert_public_payload_safe(reconciliation, "historical_reconciliation")

    source_refs = load_and_verify_historical_source_references(root)

    # Optional future public-D1 adapter (read-only allowlisted public export).
    merged_index = {**index, "seasons": list(index["seasons"])}
    d1_meta: dict[str, Any] = {
        "mode": "repository_public_files",
        "d1_status": "not_configured_production_empty",
        "d1_records_merged": 0,
        "fallback_used": False,
        "note": (
            "Using authoritative public repository files. Production D1 is empty/unactivated; "
            "pass --d1-public-export <path> after production activation to merge public D1 records."
        ),
    }

    if d1_public_export_path is not None:
        d1_payload = glcore.load_json(d1_public_export_path)
        if not isinstance(d1_payload, dict):
            raise IntegrityError("D1 public export must be a JSON object.")
        # Always scan incoming D1 export before touching anything.
        assert_public_payload_safe(d1_payload, "d1_public_export")
        d1_competitions = d1_payload.get("competitions") or []
        if not isinstance(d1_competitions, list) or len(d1_competitions) == 0:
            # Empty D1 must NEVER replace or drop valid repository/historical records!
            d1_meta = {
                "mode": "repository_public_files_with_empty_d1_guard",
                "d1_status": "empty_database_preserved_repo_records",
                "d1_records_merged": 0,
                "fallback_used": True,
                "note": (
                    "D1 public export contained 0 competitions; preserved all authoritative "
                    "repository and historical records without loss."
                ),
            }
        else:
            merged_count = 0
            for comp in d1_competitions:
                cid = comp.get("id")
                if not cid:
                    raise IntegrityError("D1 public export competition missing 'id'")
                # Never overwrite canonical final historical seasons from D1 export.
                if cid in seasons_data and seasons_data[cid]["season"].get("status") == "final":
                    continue
                if cid in historical_seasons:
                    continue

                for p_entry in comp.get("participants") or []:
                    if isinstance(p_entry, dict) and p_entry.get("id"):
                        pid = str(p_entry["id"])
                        dname = str(p_entry.get("display_name") or p_entry.get("name") or pid).strip()
                        if pid not in players and dname:
                            players[pid] = {"name": dname}
                assert_public_payload_safe(players, "players_with_d1")

                existing_repo = seasons_data.get(cid)
                d1_season = {
                    **filter_allowlist(comp, ALLOWED_SEASON_FIELDS),
                    "categories": sanitize_categories(comp.get("categories") or []),
                }
                if existing_repo:
                    repo_raw = existing_repo["raw_season"]
                    for k, v in filter_allowlist(repo_raw, ALLOWED_SEASON_FIELDS).items():
                        if k not in d1_season or d1_season[k] is None:
                            d1_season[k] = v
                    repo_cats_by_id = {c["id"]: c for c in repo_raw.get("categories") or []}
                    if not d1_season["categories"]:
                        d1_season["categories"] = sanitize_categories(repo_raw.get("categories") or [])
                    else:
                        enriched = []
                        for c in d1_season["categories"]:
                            rc = repo_cats_by_id.get(c["id"]) or {}
                            merged_cat = {**rc, **c}
                            enriched.append(merged_cat)
                        d1_season["categories"] = sanitize_categories(enriched)

                d1_picks = comp.get("revealed_predictions")
                reveal_info = evaluate_reveal_eligibility(d1_season, d1_picks, now=now)
                d1_results = sanitize_results(comp.get("results"))
                if not d1_results and existing_repo:
                    d1_results = existing_repo["results"]
                d1_prices = sanitize_prices(comp.get("prices"))
                if d1_prices is None and existing_repo:
                    d1_prices = existing_repo["prices"]

                seasons_data[cid] = {
                    "raw_season": d1_season,
                    "season": sanitize_season_metadata(d1_season),
                    "categories": d1_season["categories"],
                    "reveal_eligibility": reveal_info,
                    "picks": sanitize_revealed_picks(d1_season, d1_picks, reveal_info),
                    "results": d1_results,
                    "prices": d1_prices,
                    "site_generated_at": comp.get("updated_at") or (existing_repo or {}).get("site_generated_at"),
                }
                if cid not in merged_index["seasons"]:
                    merged_index["seasons"].insert(0, cid)
                merged_count += 1
            d1_meta = {
                "mode": "d1_public_export_merged_with_repo_history",
                "d1_status": "active_public_export",
                "d1_records_merged": merged_count,
                "fallback_used": False,
                "d1_exported_at": d1_payload.get("exported_at"),
            }

    return {
        "index": merged_index,
        "players": players,
        "aliases": aliases,
        "history": history,
        "champions_check": champions_check,
        "seasons": seasons_data,
        "historical_index": hist_index,
        "historical_seasons": historical_seasons,
        "reconciliation": reconciliation,
        "source_references": source_refs,
        "source_meta": d1_meta,
    }


def score_season_from_inputs(
    raw_season: dict[str, Any],
    picks: dict[str, Any] | None,
    results: dict[str, Any] | None,
    prices: dict[str, Any] | None,
) -> dict[str, Any]:
    """Score a season using glcore's exact scoring and tie-breaking logic,
    taking explicit in-memory inputs (supports synthetic tests, recovery checks,
    and future D1 data without mutating disk).

    Also ensures explicitly cancelled or postponed categories never accrue
    interim live market points.
    """
    players = list(raw_season["players"])
    picks = picks or {}
    results = results or {}

    cats_out = []
    current = {p: 0 for p in players}
    projected = {p: 0 for p in players}

    for cat in raw_season["categories"]:
        res = results.get(cat["id"])
        res_status = str((res or {}).get("status") or "").strip().lower()
        is_cancelled = bool(cat.get("cancelled")) or res_status == "cancelled"
        is_postponed = res_status == "postponed"

        if is_cancelled:
            sc = {
                "status": "cancelled",
                "points": {p: 0 for p in players},
                "detail": {},
                "result": {k: v for k, v in (res or {}).items() if k in ("winner", "runner_up", "answer", "value", "order")},
            }
        elif is_postponed:
            sc = {
                "status": "postponed",
                "points": {p: 0 for p in players},
                "detail": {},
                "result": {k: v for k, v in (res or {}).items() if k in ("winner", "runner_up", "answer", "value", "order")},
            }
        else:
            sc = glcore.score_category(cat, players, picks, res, prices)

        for p in players:
            projected[p] += sc["points"][p]
            if sc["status"] == "final":
                current[p] += sc["points"][p]

        cats_out.append({
            **cat,
            "status": sc["status"],
            "result": sc["result"],
            "points_awarded": sc["points"],
            "detail": sc["detail"],
            "picks": {p: (picks.get(p) or {}).get(cat["id"]) for p in players},
            "result_meta": {
                k: v for k, v in (res or {}).items()
                if k in ("date", "source", "note", "score")
            },
        })

    def ranked(totals: dict[str, int | float]) -> list[dict[str, Any]]:
        order = sorted(players, key=lambda p: -totals[p])
        rows: list[dict[str, Any]] = []
        last = None
        rank = 0
        for i, p in enumerate(order):
            if totals[p] != last:
                rank, last = i + 1, totals[p]
            rows.append({"player": p, "points": totals[p], "rank": rank})
        return rows

    standings_current, champions, tiebreak = glcore.apply_tiebreak(raw_season, ranked(current))
    standings_projected, projected_leaders, tiebreak_projected = glcore.apply_tiebreak(
        raw_season, ranked(projected)
    )
    return {
        "season": raw_season,
        "categories": cats_out,
        "current": current,
        "projected": projected,
        "standings_current": standings_current,
        "standings_projected": standings_projected,
        "champions": champions,
        "projected_leaders": projected_leaders,
        "tiebreak": tiebreak,
        "tiebreak_projected": tiebreak_projected,
        "prices": prices,
    }


def load_backup_health(health_path: Path = BACKUP_HEALTH_PATH) -> dict[str, Any]:
    if health_path.exists():
        data = glcore.load_json(health_path)
        if isinstance(data, dict):
            return data
    return {
        "schema_version": SCHEMA_VERSION,
        "monthly_backup": None,
        "weekly_snapshot": None,
        "final_snapshots": {"preserved_seasons": [], "last_verified_at": None},
        "historical_champions_count": 11,
        "last_updated_at": None,
    }


def save_backup_health(health_data: dict[str, Any], health_path: Path = BACKUP_HEALTH_PATH) -> None:
    assert_public_payload_safe(health_data, "backup_health")
    write_strict_json(health_path, health_data)
