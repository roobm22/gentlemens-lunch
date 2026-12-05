"""Load and check the data source registry, data_sources.json.

  python3 scripts/sources.py --check

Exits 1 with one line per problem. Reads only the registry, seasons/index.json
and each season.json: no picks, no results, no network. Field meanings are in
docs/data-sources.md. season.json stays authoritative: price and market-cap
categories are matched to instruments by their "live" settings, and nothing here
changes a settlement rule.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import glcore
import probabilities

REGISTRY_NAME = "data_sources.json"
UNVERIFIED = "unverified"

ASSET_CLASSES = ("equity", "index", "commodity_future", "crypto", "policy_rate", "market_cap")
ROLES = ("primary", "backup", "backup_candidate")
# not_permitted: terms reviewed and they do not allow our use. unverified: terms not confirmed.
STATUSES = ("active", "candidate", "disabled_pending_authorization", "manual_reference", "not_permitted", "unverified")
# What a provider's written permission lets us do with its data. Absent or false means no.
DATA_USES = ("retrieval", "store_history", "publish_derived", "publish_raw", "name_attribution")
DISABLED = "disabled_pending_authorization"
# substitute: may replace a failed primary. informational_only: may be shown or cross-checked, never
# replaces it. not_used: recorded decision only; never requested.
COMPATIBILITY = ("substitute", "informational_only", "not_used")
CALENDARS = ("nyse", "cme_globex_energy", "cme_globex_metals", "crypto_24x7", "fomc_publication")
AUTH_TYPES = ("none", "free_api_key")
UNITS = ("index_points", "usd", "usd_per_troy_ounce", "usd_per_barrel", "percent")
REFRESH_TARGETS = ("hourly_during_sessions", "hourly", "daily_and_after_fomc")
FRESHNESS_BASES = ("trading_hours", "hours", "business_days", "hours_after_expected_completion")
# manual: only the due and overdue dates are tracked. candidate_retrieval: sports_results.py may
# read a listed third-party source for a candidate that a person still has to certify.
RESULT_SOURCE_STATUSES = ("manual", "candidate_retrieval")
DATE_STATUSES = ("confirmed", "tentative", "unconfirmed")
# window: a question open over a period (no single event).
EVENT_FORMATS = ("single_game", "series", "tournament", "match", "ceremony", "window")
AUTOMATED_USES = ("permitted", "not_permitted", "unverified")
# The adapters in sports_providers.py (a test keeps the two lists equal).
SPORTS_ADAPTERS = ("cfbd_title_game", "cbbd_title_game", "bdl_super_bowl", "bdl_nba_finals",
                   "bdl_world_series", "bdl_first_game", "football_data_final")
# season.json category unit -> registry units that can score it
CATEGORY_UNITS = {"index": ("index_points",), "usd": ("usd", "usd_per_troy_ounce", "usd_per_barrel"),
                  "rate": ("percent",)}

TOP_FIELDS = ({"schema_version", "seasons", "providers", "instruments", "events", "calendars"},
              {"_comment", "terms_checked_on", "anomaly", "fomc_decision_dates", "backup_research",
               "probability"})
PROVIDER_FIELDS = ({"name", "url", "authentication", "rate_limit", "terms_summary", "terms_url", "status"},
                   {"interim_only", "label", "data_use", "automated_use", "attribution"})
INSTRUMENT_FIELDS = ({"symbol", "asset_class", "unit", "sources", "observation", "timezone", "calendar",
                      "refresh_target", "freshness", "settlement"}, {"season_categories", "unresolved", "provider_name"})
SOURCE_FIELDS = ({"provider", "id", "role", "unit"},
                 {"conversion_note", "settlement_eligible", "compatibility", "note"})
SETTLEMENT_FIELDS = ({"official_providers", "instant", "interim_only"},
                     {"cross_check_providers", "settlement_eligible"})
EVENT_FIELDS = ({"season", "category_id", "official_provider", "official_result_url", "secondary_provider",
                 "sport", "competition", "competition_season", "event_id", "format", "timezone",
                 "expected_completion_date", "expected_completion", "date_status", "settlement_ref",
                 "result_source_status", "freshness"},
                {"unresolved", "starts_at", "date_source_url", "date_note", "season_date_note", "retrieval"})
RETRIEVAL_FIELDS = ({"provider", "adapter"}, {"params", "names"})
FRESHNESS_FIELDS = ({"max_age", "basis"}, set())
CALENDAR_FIELDS = ({"timezone", "open", "close", "holidays", "source_url", "verified"},
                   {"opens_previous_day", "early_closes", "close_tolerance_minutes"})
CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$|^24:00$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Required keys whose value may be null or empty. An empty official source also needs an "unresolved" note.
NULLABLE = ("symbol", "official_provider", "official_providers", "official_result_url", "secondary_provider")

SECRET_KEY = re.compile(r"key|token|secret|passw|credential|bearer|cookie|^authorization$", re.I)
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9]*(_[A-Z0-9]+)+$")
SECRET_IN_URL = re.compile(r"[?&](api_?key|key|token|access_token|secret)=[^&\s{<]+|://[^/\s]+:[^/\s]+@", re.I)
# Shapes of credentials pasted into any text field (FRED keys are 32 hex characters).
SECRET_VALUE = re.compile(r"\b[0-9a-fA-F]{32,}\b|\b(sk|rk|re)[-_][A-Za-z0-9_-]{16,}|\bgh[pousr]_[A-Za-z0-9]{20,}"
                          r"|\bAKIA[0-9A-Z]{16}\b|(?i:\bbearer\s+[A-Za-z0-9._~+/-]{16,})|-----BEGIN [A-Z ]*PRIVATE KEY")


class RegistryError(ValueError):
    """The source registry cannot be used."""


def load_registry(path: Path | None = None) -> dict[str, Any]:
    """Parse the registry, refusing repeated keys (plain JSON parsing would silently keep the last)."""
    path = path or glcore.ROOT / REGISTRY_NAME

    def unique(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise RegistryError(f"{path.name}: duplicate id or field '{key}'")
            out[key] = value
        return out

    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    except FileNotFoundError:
        raise RegistryError(f"{path.name} not found") from None
    except json.JSONDecodeError as exc:
        raise RegistryError(f"{path.name}: invalid JSON at line {exc.lineno}") from None
    if not isinstance(data, dict):
        raise RegistryError(f"{path.name}: expected a JSON object")
    return data


def data_use(registry: dict[str, Any] | None, provider_id: Any) -> dict[str, bool]:
    """The uses a provider's data may be put to. Fails closed: a missing registry, provider or flag,
    anything but a literal true, or a provider still disabled pending authorization all mean no."""
    provider = ((registry or {}).get("providers") or {}).get(provider_id) or {}
    flags = provider.get("data_use") or {}
    enabled = provider.get("status") != DISABLED
    return {use: enabled and flags.get(use) is True for use in DATA_USES}


def series_of(instrument: dict[str, Any]) -> str:
    """The prices.json group that holds an instrument's values."""
    return "market_caps" if instrument.get("asset_class") == "market_cap" else "latest"


def _live_needs(cat: dict[str, Any]) -> list[tuple[str, str]] | None:
    """(series, symbol) pairs a category's "live" setting reads; None for an unknown kind."""
    live = cat.get("live") or {}
    kind = live.get("kind")
    if kind == "price":
        return [("latest", live.get("symbol"))]
    if kind == "rank_by_market_cap":
        return [("market_caps", t) for t in cat.get("items") or []]
    if kind == "market_cap_over_under":
        return [("market_caps", live.get("ticker"))]
    if kind == "top_market_cap":
        return [("market_caps", t) for t in live.get("names") or {}]
    return None


def season_mapping(registry: dict[str, Any], season: dict[str, Any]) -> tuple[dict[str, list[str]], list[str]]:
    """({category_id: [instrument or event ids]}, problems) for one season."""
    sid = season.get("id")
    instruments = registry.get("instruments") or {}
    events = registry.get("events") or {}
    by_symbol = {(series_of(i), i["symbol"]): iid for iid, i in instruments.items()
                 if isinstance(i.get("symbol"), str)}
    mapping: dict[str, list[str]] = {}
    errors: list[str] = []
    for cat in season.get("categories") or []:
        cid = cat.get("id")
        where = f"{sid} category '{cid}'"
        explicit = [iid for iid, i in instruments.items() if isinstance(i.get("season_categories"), list)
                    and f"{sid}/{cid}" in i["season_categories"]]
        explicit += [eid for eid, e in events.items() if (e.get("season"), e.get("category_id")) == (sid, cid)]
        if (cat.get("live") or {}).get("kind") is not None:
            needs = _live_needs(cat)
            if not needs:
                errors.append(f"{where}: unsupported live settings; teach sources.py before registering it")
                continue
            found = []
            for series, symbol in needs:
                if (series, symbol) in by_symbol:
                    found.append(by_symbol[(series, symbol)])
                else:
                    errors.append(f"{where}: no registry instrument for {series} '{symbol}'")
            if explicit:
                errors.append(f"{where}: live category is also mapped by {', '.join(explicit)}")
        else:
            found = explicit
            if len(found) != 1:
                errors.append(f"{where}: needs exactly one registry entry, found {len(found)}")
        mapping[cid] = found
    return mapping, errors


# ---------------------------------------------------------------- validation

def _fields(node: Any, spec: tuple[set, set], where: str, errors: list[str]) -> bool:
    if not isinstance(node, dict):
        errors.append(f"{where}: expected an object")
        return False
    required, optional = spec
    missing = sorted(k for k in required if k not in node or
                     (k not in NULLABLE and node[k] in (None, "", [], {})))
    if missing:
        errors.append(f"{where}: missing required field(s): {', '.join(missing)}")
    unknown = sorted(set(node) - required - optional)
    if unknown:
        errors.append(f"{where}: unknown field(s): {', '.join(unknown)}")
    return not missing


def _enum(value: Any, allowed: tuple, where: str, errors: list[str]) -> None:
    if value not in allowed:
        errors.append(f"{where}: {value!r} is not one of {', '.join(allowed)}")


def _secrets(node: Any, where: str, errors: list[str]) -> None:
    """No credential may be committed. Messages name the field and never print the value."""
    if isinstance(node, dict):
        for key, value in node.items():
            here = f"{where}.{key}" if where else str(key)
            if SECRET_KEY.search(str(key)) and value not in (None, "") and not (
                    isinstance(value, str) and ENV_NAME.match(value)):
                errors.append(f"{here}: looks like a secret value; only an environment variable NAME is allowed")
            else:
                _secrets(value, here, errors)
    elif isinstance(node, list):
        for i, value in enumerate(node):
            _secrets(value, f"{where}[{i}]", errors)
    elif isinstance(node, str) and SECRET_IN_URL.search(node):
        errors.append(f"{where}: contains a credential in a URL")
    elif isinstance(node, str) and SECRET_VALUE.search(node):
        errors.append(f"{where}: contains text shaped like a credential")


def _strings(node: dict, field: str, where: str, errors: list[str]) -> list[str]:
    """An optional list of strings; anything else is reported and read as empty."""
    value = node.get(field)
    if value is None:
        return []
    if isinstance(value, list) and all(isinstance(v, str) and v for v in value):
        return value
    errors.append(f"{where}.{field}: must be a list of non-empty strings")
    return []


def _official_ref(pid: Any, providers: dict, where: str, errors: list[str]) -> None:
    """A source that may settle a question. An interim-only feed never qualifies."""
    if _provider_ref(pid, providers, where, errors).get("interim_only"):
        errors.append(f"{where}: interim-only feed '{pid}' cannot be a settlement source")


def _freshness(node: Any, where: str, errors: list[str]) -> None:
    if not _fields(node, FRESHNESS_FIELDS, where, errors):
        return
    _enum(node["basis"], FRESHNESS_BASES, f"{where}.basis", errors)
    age = node["max_age"]
    if isinstance(age, bool) or not isinstance(age, (int, float)) or age <= 0:
        errors.append(f"{where}.max_age: must be a positive number")


def _provider_ref(pid: Any, providers: dict, where: str, errors: list[str]) -> dict:
    provider = providers.get(pid) if isinstance(pid, str) else None
    if not isinstance(provider, dict):
        errors.append(f"{where}: unknown provider '{pid}'")
        return {}
    if provider.get("status") == DISABLED:
        errors.append(f"{where}: provider '{pid}' is disabled pending authorization")
    return provider


def _check_provider(pid: str, provider: Any, errors: list[str]) -> None:
    where = f"providers.{pid}"
    if not _fields(provider, PROVIDER_FIELDS, where, errors):
        return
    _enum(provider["status"], STATUSES, f"{where}.status", errors)
    for field in ("url", "terms_url"):
        value = provider[field]
        if not (str(value).startswith("https://") or (field == "terms_url" and value == UNVERIFIED)):
            errors.append(f"{where}.{field}: must be an https URL")
    if "data_use" in provider:
        _check_data_use(provider, f"{where}.data_use", errors)
    if "automated_use" in provider:
        _enum(provider["automated_use"], AUTOMATED_USES, f"{where}.automated_use", errors)
    auth = provider["authentication"]
    if not isinstance(auth, dict):
        errors.append(f"{where}.authentication: expected an object")
        return
    _enum(auth.get("type"), AUTH_TYPES, f"{where}.authentication.type", errors)
    allowed = {"type", "secret_name"} if auth.get("type") == "free_api_key" else {"type"}
    if set(auth) - allowed:
        errors.append(f"{where}.authentication: unknown field(s): {', '.join(sorted(set(auth) - allowed))}")
    if auth.get("type") == "free_api_key" and not ENV_NAME.match(str(auth.get("secret_name") or "")):
        errors.append(f"{where}.authentication.secret_name: name the environment variable or secret")


def _check_data_use(provider: dict, where: str, errors: list[str]) -> None:
    """Every use is spelled out, and none is on while the provider is disabled."""
    node = provider["data_use"]
    if not _fields(node, (set(DATA_USES) | {"reference"}, set()), where, errors):
        return
    for use in DATA_USES:
        if not isinstance(node[use], bool):
            errors.append(f"{where}.{use}: must be true or false")
        elif node[use] and provider.get("status") == DISABLED:
            errors.append(f"{where}.{use}: cannot be true while the provider is {DISABLED}")


def _check_probability(block: Any, providers: dict, errors: list[str]) -> None:
    errors.extend(f"probability{problem}" for problem in probabilities.settings_problems(block))
    pid = block.get("provider") if isinstance(block, dict) else None
    if not isinstance(providers.get(pid) if isinstance(pid, str) else None, dict):
        errors.append(f"probability.provider: unknown provider '{pid}'")
    elif "data_use" not in providers[pid]:
        errors.append(f"probability.provider: '{pid}' needs a data_use block")


def _check_instrument(iid: str, inst: Any, providers: dict, errors: list[str]) -> None:
    where = f"instruments.{iid}"
    if not _fields(inst, INSTRUMENT_FIELDS, where, errors):
        return
    _enum(inst["asset_class"], ASSET_CLASSES, f"{where}.asset_class", errors)
    _enum(inst["unit"], UNITS, f"{where}.unit", errors)
    _enum(inst["calendar"], CALENDARS, f"{where}.calendar", errors)
    _enum(inst["refresh_target"], REFRESH_TARGETS, f"{where}.refresh_target", errors)
    _freshness(inst["freshness"], f"{where}.freshness", errors)
    if inst["symbol"] is not None and not (isinstance(inst["symbol"], str) and inst["symbol"]):
        errors.append(f"{where}.symbol: must be a non-empty string or null")
    if not inst["symbol"] and not _strings(inst, "season_categories", where, errors):
        errors.append(f"{where}: needs a symbol or season_categories")
    unresolved = _strings(inst, "unresolved", where, errors)

    settlement = inst["settlement"]
    interim = None
    if _fields(settlement, SETTLEMENT_FIELDS, f"{where}.settlement", errors):
        interim = settlement["interim_only"]
        if not isinstance(interim, bool):
            errors.append(f"{where}.settlement.interim_only: must be true or false")
        if interim and settlement.get("settlement_eligible"):
            errors.append(f"{where}.settlement: an interim-only feed cannot be settlement-eligible")
        official = _strings(settlement, "official_providers", f"{where}.settlement", errors)
        for pid in official:
            _official_ref(pid, providers, f"{where}.settlement.official_providers", errors)
        for pid in _strings(settlement, "cross_check_providers", f"{where}.settlement", errors):
            _official_ref(pid, providers, f"{where}.settlement.cross_check_providers", errors)
        if settlement["official_providers"] in (None, []) and not unresolved:
            errors.append(f"{where}.settlement.official_providers: empty, so explain it in 'unresolved'")

    sources = inst["sources"] if isinstance(inst["sources"], list) else []
    valid = [s for i, s in enumerate(sources) if _fields(s, SOURCE_FIELDS, f"{where}.sources[{i}]", errors)]
    primaries = [s for s in valid if s["role"] == "primary"]
    if len(primaries) != 1:
        errors.append(f"{where}: needs exactly one primary source, found {len(primaries)}")
    seen = set()
    for source in valid:
        here = f"{where}.sources[{source['provider']}]"
        if not isinstance(source["provider"], str):
            errors.append(f"{here}: provider must be a provider id")
            continue
        _enum(source["role"], ROLES, f"{here}.role", errors)
        _enum(source["unit"], UNITS, f"{here}.unit", errors)
        provider = _provider_ref(source["provider"], providers, here, errors)
        if source["provider"] in seen:
            errors.append(f"{here}: duplicate source for this instrument")
        seen.add(source["provider"])
        _check_compatibility(source, inst, provider, here, errors)
        if source.get("settlement_eligible") and (interim or provider.get("interim_only")):
            errors.append(f"{here}: an interim-only feed cannot be settlement-eligible")
        if source["role"] == "primary" and source["unit"] != inst["unit"]:
            errors.append(f"{here}: primary unit '{source['unit']}' differs from instrument unit '{inst['unit']}'")
        elif primaries and source["unit"] != primaries[0]["unit"] and not source.get("conversion_note"):
            errors.append(f"{here}: unit '{source['unit']}' differs from the primary; add a conversion_note")


def _check_compatibility(source: dict, inst: dict, provider: dict, where: str, errors: list[str]) -> None:
    """A backup says whether it may stand in for the primary; only a verified, matching one may."""
    compatibility = source.get("compatibility")
    if source["role"] != "backup":
        if compatibility is not None:
            errors.append(f"{where}.compatibility: only a backup source has one")
        return
    _enum(compatibility, COMPATIBILITY, f"{where}.compatibility", errors)
    status = provider.get("status")
    if status in ("not_permitted", "unverified") and compatibility != "not_used":
        errors.append(f"{where}: provider status '{status}' allows only compatibility 'not_used'")
    if compatibility == "substitute":
        if status != "active":
            errors.append(f"{where}: a substitute needs an active provider")
        if source["unit"] != inst["unit"]:
            errors.append(f"{where}: a substitute must use the instrument unit '{inst['unit']}'")


def _is_date(value: Any) -> bool:
    if not (isinstance(value, str) and DAY.match(value)):
        return False
    try:
        dt.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _check_calendars(calendars: Any, instruments: dict, errors: list[str]) -> None:
    if not isinstance(calendars, dict):
        errors.append("calendars: expected an object")
        return
    coverage = calendars.get("coverage")
    if not (isinstance(coverage, dict) and _is_date(coverage.get("from")) and _is_date(coverage.get("to"))
            and coverage["from"] <= coverage["to"]):
        errors.append("calendars.coverage: needs 'from' and 'to' dates")
    for name in sorted({str(i.get("calendar")) for i in instruments.values()} - set(calendars)):
        errors.append(f"calendars: no entry for calendar '{name}'")
    for name, cal in calendars.items():
        where = f"calendars.{name}"
        if name == "coverage":
            continue
        _enum(name, CALENDARS, where, errors)
        if isinstance(cal, dict) and cal.get("always_open") is True:
            continue
        if not isinstance(cal, dict):
            errors.append(f"{where}: expected an object")
            continue
        required, optional = CALENDAR_FIELDS
        missing = sorted(required - set(cal))
        unknown = sorted(set(cal) - required - optional)
        if missing or unknown:
            errors.append(f"{where}: missing {missing} / unknown {unknown}")
            continue
        try:
            ZoneInfo(cal["timezone"])
        except (ZoneInfoNotFoundError, ValueError, TypeError):
            errors.append(f"{where}.timezone: unknown time zone")
        early = cal.get("early_closes") or {}
        clocks = [cal["open"], cal["close"], *(early.values() if isinstance(early, dict) else [None])]
        if not all(isinstance(c, str) and CLOCK.match(c) for c in clocks):
            errors.append(f"{where}: times must be HH:MM")
        days = [*(cal["holidays"] if isinstance(cal["holidays"], list) else [None]),
                *(early if isinstance(early, dict) else [None])]
        if not all(_is_date(d) for d in days):
            errors.append(f"{where}: holidays and early closes must be YYYY-MM-DD dates")
        if not str(cal["source_url"]).startswith("https://"):
            errors.append(f"{where}.source_url: must be an https URL")


def _check_event(eid: str, event: Any, providers: dict, errors: list[str], market_provider: Any = None) -> None:
    where = f"events.{eid}"
    if not _fields(event, EVENT_FIELDS, where, errors):
        return
    unresolved = _strings(event, "unresolved", where, errors)
    if event["official_provider"] is not None:
        _official_ref(event["official_provider"], providers, f"{where}.official_provider", errors)
    elif not unresolved:
        errors.append(f"{where}.official_provider: null, so explain it in 'unresolved'")
    if event["secondary_provider"] is not None:
        _provider_ref(event["secondary_provider"], providers, f"{where}.secondary_provider", errors)
    for field in ("season", "category_id", "expected_completion_date", "sport", "competition",
                  "competition_season", "event_id"):
        if not isinstance(event[field], str):
            errors.append(f"{where}.{field}: must be a string")
    _enum(event["format"], EVENT_FORMATS, f"{where}.format", errors)
    _enum(event["date_status"], DATE_STATUSES, f"{where}.date_status", errors)
    _enum(event["result_source_status"], RESULT_SOURCE_STATUSES, f"{where}.result_source_status", errors)
    _freshness(event["freshness"], f"{where}.freshness", errors)
    _check_event_times(event, where, errors)
    for field in ("date_source_url", "official_result_url"):
        if event.get(field) is not None and not str(event[field]).startswith("https://"):
            errors.append(f"{where}.{field}: must be an https URL")
    if event["date_status"] == "confirmed" and not event.get("date_source_url"):
        errors.append(f"{where}.date_source_url: a confirmed date needs its source")
    expected_ref = f"seasons/{event['season']}/season.json#{event['category_id']}.settles"
    if event["settlement_ref"] != expected_ref:
        errors.append(f"{where}.settlement_ref: must be {expected_ref}")
    _check_retrieval(event, providers, where, errors, market_provider)


def _check_event_times(event: dict, where: str, errors: list[str]) -> None:
    """Instants carry the offset their time zone really has, and agree with the date."""
    try:
        zone = ZoneInfo(event["timezone"])
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        errors.append(f"{where}.timezone: unknown time zone")
        return
    for field in ("starts_at", "expected_completion"):
        if field not in event:
            continue
        try:
            instant = dt.datetime.fromisoformat(str(event[field]))
        except ValueError:
            instant = None
        if instant is None or instant.tzinfo is None:
            errors.append(f"{where}.{field}: must be an ISO instant with a UTC offset")
        elif instant.astimezone(zone).utcoffset() != instant.utcoffset():
            errors.append(f"{where}.{field}: offset does not match {event['timezone']} on that day")
        elif field == "expected_completion" and instant.date().isoformat() != event["expected_completion_date"]:
            errors.append(f"{where}.expected_completion: differs from expected_completion_date")
    if not _is_date(event["expected_completion_date"]):
        errors.append(f"{where}.expected_completion_date: must be a YYYY-MM-DD date")


def _check_retrieval(event: dict, providers: dict, where: str, errors: list[str], market_provider: Any) -> None:
    """Only a source whose terms permit automated use may be read, and never a prediction market."""
    entries = event.get("retrieval")
    wanted = event["result_source_status"] == "candidate_retrieval"
    if not wanted:
        if entries:
            errors.append(f"{where}.retrieval: a manual event reads no source")
        return
    if not isinstance(entries, list) or not entries:
        errors.append(f"{where}.retrieval: candidate_retrieval needs at least one source")
        return
    seen = set()
    for i, entry in enumerate(entries):
        here = f"{where}.retrieval[{i}]"
        if not _fields(entry, RETRIEVAL_FIELDS, here, errors):
            continue
        pid = entry["provider"]
        provider = _provider_ref(pid, providers, here, errors)
        _enum(entry["adapter"], SPORTS_ADAPTERS, f"{here}.adapter", errors)
        if provider and (provider.get("automated_use") != "permitted"
                         or provider.get("status") not in ("candidate", "active")):
            errors.append(f"{here}: provider '{pid}' does not permit automated use")
        if pid == market_provider or "data_use" in provider:
            errors.append(f"{here}: a prediction market is not a source of sporting results")
        if pid in seen:
            errors.append(f"{here}: duplicate source for this event")
        seen.add(pid)
        names = entry.get("names", {})
        if not (isinstance(names, dict) and all(isinstance(v, str) and v for v in names.values())):
            errors.append(f"{here}.names: must map a provider's spelling to the pool's name")


def _check_seasons(registry: dict, seasons: dict[str, dict], errors: list[str]) -> None:
    covered = registry["seasons"] if isinstance(registry["seasons"], list) else []
    instruments, events = registry["instruments"], registry["events"]
    for sid, season in seasons.items():
        if season.get("status") != "final" and sid not in covered:
            errors.append(f"seasons: {sid} is not final, so the registry must cover it")
    refs = [(f"events.{eid}", str(e.get("season")), e.get("category_id")) for eid, e in events.items()]
    refs += [(f"instruments.{iid}", *str(ref).partition("/")[::2])
             for iid, i in instruments.items() if isinstance(i.get("season_categories"), list)
             for ref in i["season_categories"]]
    for where, sid, cid in refs:
        cats = {c.get("id") for c in (seasons.get(sid) or {}).get("categories") or []}
        if sid not in covered or not isinstance(cid, str) or cid not in cats:
            errors.append(f"{where}: no covered season category '{sid}/{cid}'")

    for sid in covered:
        season = seasons.get(sid)
        if season is None:
            errors.append(f"seasons: {sid} is not in seasons/index.json")
            continue
        mapping, problems = season_mapping(registry, season)
        errors.extend(problems)
        for cat in season.get("categories") or []:
            for ref in mapping.get(cat.get("id")) or []:
                where = f"{sid} category '{cat.get('id')}' -> {ref}"
                if ref in events:
                    # season.json is not edited here: a different official date is kept and explained.
                    differs = events[ref].get("expected_completion_date") != cat.get("date")
                    if differs and not events[ref].get("season_date_note"):
                        errors.append(f"{where}: expected_completion_date differs from the category date; "
                                      "explain it in season_date_note")
                else:
                    unit, allowed = instruments[ref].get("unit"), CATEGORY_UNITS.get(cat.get("unit"))
                    if allowed and unit not in allowed:
                        errors.append(f"{where}: unit '{unit}' cannot score a '{cat.get('unit')}' category")


def validate(registry: dict[str, Any], seasons: dict[str, dict]) -> list[str]:
    """Every problem found, as readable lines. `seasons` holds each indexed season.json by id."""
    errors: list[str] = []
    _secrets(registry, "", errors)
    if not _fields(registry, TOP_FIELDS, "registry", errors):
        return errors
    sections = ("providers", "instruments", "events")
    for name in sections:
        if not isinstance(registry[name], dict) or not all(isinstance(v, dict) for v in registry[name].values()):
            errors.append(f"{name}: expected an object of objects keyed by id")
            return errors
    if registry["schema_version"] != 1:
        errors.append("schema_version: this checker reads version 1")
    providers, instruments, events = (registry[name] for name in sections)

    for iid in sorted(set(instruments) & set(events)):
        errors.append(f"duplicate id '{iid}' used by an instrument and an event")
    for pid, provider in providers.items():
        _check_provider(pid, provider, errors)
    symbols: dict[tuple, str] = {}
    for iid, inst in instruments.items():
        _check_instrument(iid, inst, providers, errors)
        if isinstance(inst.get("symbol"), str) and inst["symbol"]:
            key = (series_of(inst), inst["symbol"])
            if key in symbols:
                errors.append(f"instruments.{iid}: duplicate of {symbols[key]} ({key[0]} '{key[1]}')")
            symbols[key] = iid
    categories: dict[tuple, str] = {}
    for eid, event in events.items():
        _check_event(eid, event, providers, errors, (registry.get("probability") or {}).get("provider"))
        key = (str(event.get("season")), str(event.get("category_id")))
        if key in categories:
            errors.append(f"events.{eid}: duplicate of {categories[key]} ({key[0]}/{key[1]})")
        categories[key] = eid
    _check_calendars(registry["calendars"], instruments, errors)
    if "probability" in registry:
        _check_probability(registry["probability"], providers, errors)
    for i, entry in enumerate(registry.get("backup_research") or []):
        where = f"backup_research[{i}]"
        if not isinstance(entry, dict) or not all(entry.get(k) for k in ("provider", "covers", "verdict", "reason")):
            errors.append(f"{where}: needs provider, covers, verdict and reason")
            continue
        if entry["provider"] not in providers:
            errors.append(f"{where}: unknown provider '{entry['provider']}'")
        _enum(entry["verdict"], COMPATIBILITY, f"{where}.verdict", errors)
    _check_seasons(registry, seasons, errors)
    return errors


def check(root: Path | None = None) -> list[str]:
    root = root or glcore.ROOT
    try:
        registry = load_registry(root / REGISTRY_NAME)
    except RegistryError as exc:
        return [str(exc)]
    index = glcore.load_json(root / "seasons" / "index.json") or {}
    seasons = {sid: glcore.load_json(root / "seasons" / sid / "season.json") or {}
               for sid in index.get("seasons") or []}
    return validate(registry, seasons)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", required=True, help="validate the registry")
    ap.add_argument("--root", type=Path, default=glcore.ROOT)
    args = ap.parse_args(argv)
    errors = check(args.root)
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if errors:
        print(f"{REGISTRY_NAME}: {len(errors)} problem(s)", file=sys.stderr)
        return 1
    print(f"{REGISTRY_NAME}: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
