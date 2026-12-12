"""Check the repository's data files against the input contract (docs/data-contract.md).

  python3 scripts/validate_inputs.py              # checks this repository
  python3 scripts/validate_inputs.py --root DIR   # checks another copy

Covers players.json, history.json, seasons/index.json and each listed season's season.json,
picks.json, results.json and prices.json, plus a strict parse of the generated site/data/*.json.
Exits 1 on any violation. Messages name files, IDs and JSON paths only, never a pick or result value.

Picks are original predictions: only their structure is checked here. A pick that is well formed but
cannot score (an incomplete ranking, a number written as words) still earns nothing and is listed for
review by the build. Curated results get the full checks.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

import glcore
import publication

CONTRACT_VERSION = 1

SEASON_ID = re.compile(r"^GL\d{2}$")
PLAYER_ID = re.compile(r"^[a-z][a-z0-9_]*$")
CATEGORY_ID = re.compile(r"^[a-z0-9][a-z0-9_]*$")

SEASON_STATUSES = publication.UNREVEALED_STATUSES | publication.REVEALED_STATUSES
CATEGORY_TYPES = frozenset({"winner_runnerup", "exact", "closest", "ranking"})
UNITS = frozenset({"usd", "index", "pct", "rate", "date"})
RESULT_STATUSES = frozenset({"final", "live", "pending", "proposed", "cancelled", "postponed"})
OFFICIAL_STATUSES = frozenset({"final", "cancelled", "postponed"})
# Documented legacy exceptions (docs/data-contract.md). Keep this list short and explicit.
# GL16: the founding season's winning total was never recovered (docs/maintainer-notes.md, "GL16 website coverage").
UNRECOVERED_HISTORY_POINTS = frozenset({"GL16"})

OUTCOME_FIELDS = {"winner_runnerup": ("winner", "runner_up"), "exact": ("answer",),
                  "closest": ("value",), "ranking": ("order",)}


class _Strict(ValueError):
    pass


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict:
    seen: dict[str, Any] = {}
    for key, value in pairs:
        if key in seen:
            raise _Strict(f"duplicate key '{key}'")
        seen[key] = value
    return seen


def _reject_constant(token: str):
    raise _Strict(f"{token} is not JSON")


class Checker:
    def __init__(self, root: Path):
        self.root = root
        self.errors: list[str] = []
        self.players: set[str] = set()

    # ------------------------------------------------------------ helpers
    def fail(self, rel: str, message: str) -> None:
        self.errors.append(f"{rel}: {message}")

    def load(self, rel: str, required: bool = True) -> Any:
        """Strict JSON (no NaN/Infinity, no duplicate keys) with every number finite."""
        path = self.root / rel
        if not path.exists():
            if required:
                self.fail(rel, "file is missing")
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"),
                              object_pairs_hook=_no_duplicates, parse_constant=_reject_constant)
        except _Strict as exc:
            self.fail(rel, f"not strict JSON: {exc}")
            return None
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            where = f"line {exc.lineno}" if isinstance(exc, json.JSONDecodeError) else "encoding"
            self.fail(rel, f"not valid JSON ({where})")
            return None
        self._finite(rel, data, "")
        return data

    def _finite(self, rel: str, node: Any, path: str) -> None:
        if isinstance(node, float) and not math.isfinite(node):
            self.fail(rel, f"{path or '(top level)'}: not a finite number")
        elif isinstance(node, dict):
            for key, value in node.items():
                self._finite(rel, value, f"{path}.{key}" if path else str(key))
        elif isinstance(node, list):
            for i, value in enumerate(node):
                self._finite(rel, value, f"{path}[{i}]")

    @staticmethod
    def _text(value: Any) -> bool:
        return isinstance(value, str) and bool(value.strip())

    # ------------------------------------------------------------ shared files
    def check_players(self) -> None:
        rel = "players.json"
        data = self.load(rel)
        if not isinstance(data, dict):
            if data is not None:
                self.fail(rel, "must be an object of player IDs")
            return
        for pid, entry in data.items():
            if pid.startswith("_"):
                continue
            if not PLAYER_ID.match(pid):
                self.fail(rel, f"player ID '{pid}' is not lowercase letters, digits and _")
            if not isinstance(entry, dict) or not self._text(entry.get("name")):
                self.fail(rel, f"{pid}: needs a 'name'")
            self.players.add(pid)

    def check_history(self) -> None:
        rel = "history.json"
        data = self.load(rel)
        if data is None:
            return
        if not isinstance(data, list):
            self.fail(rel, "must be a list of champion records")
            return
        seen: set[str] = set()
        for i, entry in enumerate(data):
            sid = entry.get("season") if isinstance(entry, dict) else None
            where = f"[{i}] {sid}" if sid else f"[{i}]"
            if not isinstance(sid, str) or not SEASON_ID.match(sid):
                self.fail(rel, f"{where}: needs a season ID like GL26")
                continue
            if sid in seen:
                self.fail(rel, f"season '{sid}' is listed twice")
            seen.add(sid)
            champions = entry.get("champions")
            if not isinstance(champions, list) or not champions:
                self.fail(rel, f"{where}: needs a non-empty 'champions' list")
            else:
                for pid in champions:
                    if pid not in self.players:
                        self.fail(rel, f"{where}: unknown player '{pid}'")
            points = entry.get("points")
            if points is None and sid in UNRECOVERED_HISTORY_POINTS:
                continue
            if isinstance(points, bool) or not isinstance(points, int) or points < 0:
                self.fail(rel, f"{where}: 'points' must be a whole number")

    def check_index(self) -> list[str]:
        rel = "seasons/index.json"
        data = self.load(rel)
        if not isinstance(data, dict):
            if data is not None:
                self.fail(rel, "must be an object with 'active' and 'seasons'")
            return []
        seasons = data.get("seasons")
        if not isinstance(seasons, list) or not seasons:
            self.fail(rel, "needs a non-empty 'seasons' list")
            return []
        listed: list[str] = []
        for sid in seasons:
            if not isinstance(sid, str) or not SEASON_ID.match(sid):
                self.fail(rel, f"season ID {sid!r} is not like GL26")
            elif sid in listed:
                self.fail(rel, f"season '{sid}' is listed twice")
            else:
                listed.append(sid)
        active = data.get("active")
        if active not in listed:
            self.fail(rel, f"active season '{active}' is not in 'seasons'")
        for path in sorted((self.root / "seasons").glob("*/season.json")):
            if path.parent.name not in listed:
                self.fail(f"seasons/{path.parent.name}/season.json", "season is not listed in seasons/index.json")
        return listed

    # ------------------------------------------------------------ one season
    def check_season(self, sid: str) -> None:
        base = f"seasons/{sid}"
        rel = f"{base}/season.json"
        season = self.load(rel)
        if not isinstance(season, dict):
            if season is not None:
                self.fail(rel, "must be an object")
            return
        if season.get("id") != sid:
            self.fail(rel, f"id '{season.get('id')}' does not match its folder {sid}")
        year = season.get("year")
        if isinstance(year, bool) or not isinstance(year, int):
            self.fail(rel, "'year' must be a whole number")
        status = season.get("status")
        if status not in SEASON_STATUSES:
            self.fail(rel, f"status '{status}' is not one of {', '.join(sorted(SEASON_STATUSES))}")
        roster = self._roster(rel, season.get("players"))
        cats = self._categories(rel, season.get("categories"))

        picks = self.load(f"{base}/picks.json", required=False)
        if status in publication.REVEALED_STATUSES and picks is None and not (self.root / base / "picks.json").exists():
            self.fail(f"{base}/picks.json", "file is missing for a revealed season")
        if picks is not None:
            self._picks(f"{base}/picks.json", picks, roster, cats, status)

        results = self.load(f"{base}/results.json", required=False)
        if status == publication.FINAL_STATUS and results is None and not (self.root / base / "results.json").exists():
            self.fail(f"{base}/results.json", "file is missing for a final season")
        if results is not None:
            self._results(f"{base}/results.json", results, cats, status)

        self.load(f"{base}/prices.json", required=False)  # strict JSON and finite numbers only

    def _roster(self, rel: str, players: Any) -> list[str]:
        if not isinstance(players, list) or not players:
            self.fail(rel, "needs a non-empty 'players' list")
            return []
        roster: list[str] = []
        for pid in players:
            if pid in roster:
                self.fail(rel, f"player '{pid}' is listed twice")
            elif pid not in self.players:
                self.fail(rel, f"unknown player '{pid}' (not in players.json)")
            else:
                roster.append(pid)
        return roster

    def _categories(self, rel: str, categories: Any) -> dict[str, dict]:
        if not isinstance(categories, list) or not categories:
            self.fail(rel, "needs a non-empty 'categories' list")
            return {}
        cats: dict[str, dict] = {}
        for i, cat in enumerate(categories):
            cid = cat.get("id") if isinstance(cat, dict) else None
            if not isinstance(cid, str) or not CATEGORY_ID.match(cid):
                self.fail(rel, f"categories[{i}]: needs an ID of lowercase letters, digits and _")
                continue
            if cid in cats:
                self.fail(rel, f"category '{cid}' is listed twice")
                continue
            cats[cid] = cat
            if not self._text(cat.get("name")):
                self.fail(rel, f"{cid}: needs a 'name'")
            ctype = cat.get("type")
            if ctype not in CATEGORY_TYPES:
                self.fail(rel, f"{cid}: type '{ctype}' is not one of {', '.join(sorted(CATEGORY_TYPES))}")
            self._points(rel, cid, ctype, cat.get("points"))
            unit = cat.get("unit")
            if unit is not None and (ctype != "closest" or unit not in UNITS):
                self.fail(rel, f"{cid}: unit '{unit}' is not one of {', '.join(sorted(UNITS))} on a closest question")
            if ctype == "ranking":
                items = cat.get("items")
                keys = [str(i).strip().upper() for i in items] if isinstance(items, list) else []
                if (len(keys) < 2 or not all(isinstance(i, str) and i.strip() for i in items)
                        or len(set(keys)) != len(keys)):
                    self.fail(rel, f"{cid}: items must be two or more distinct names")
            choices = cat.get("choices")
            if choices is not None and (not isinstance(choices, list) or not choices
                                        or not all(self._text(c) for c in choices)
                                        or len({glcore.match_key(c) for c in choices}) != len(choices)):
                self.fail(rel, f"{cid}: choices must be distinct non-empty text")
        return cats

    def _points(self, rel: str, cid: str, ctype: Any, points: Any) -> None:
        def whole(n: Any) -> bool:
            return isinstance(n, int) and not isinstance(n, bool) and n >= 0
        if ctype == "exact" and whole(points):
            return
        ok = isinstance(points, list) and points and all(whole(p) for p in points)
        if ok and ctype == "winner_runnerup":
            ok = len(points) == 2
        if not ok:
            self.fail(rel, f"{cid}: points must be whole numbers (two for winner_runnerup)")

    def _picks(self, rel: str, picks: Any, roster: list[str], cats: dict[str, dict], status: Any) -> None:
        if not isinstance(picks, dict):
            self.fail(rel, "must be an object of player IDs")
            return
        if status in publication.UNREVEALED_STATUSES and publication.has_predictions(picks):
            self.fail(rel, "holds predictions before the reveal; they must not be committed")
        for pid, entry in picks.items():
            if pid not in roster:
                self.fail(rel, f"unknown player '{pid}' (not on the season roster)")
                continue
            if not isinstance(entry, dict):
                self.fail(rel, f"{pid}: must be an object of category IDs")
                continue
            for cid, value in entry.items():
                cat = cats.get(cid)
                if cat is None:
                    self.fail(rel, f"{pid}: unknown category '{cid}'")
                    continue
                kind = self._pick_kind(value, cat.get("type") == "ranking")
                if kind:
                    self.fail(rel, f"{pid}.{cid}: {kind} is not a valid pick")
        if status in publication.REVEALED_STATUSES:
            for pid in roster:
                if pid not in picks:
                    self.fail(rel, f"no picks for player '{pid}' on the roster")

    @staticmethod
    def _pick_kind(value: Any, ranking: bool) -> str | None:
        """None for an acceptable JSON shape, else what the value is (never the value itself)."""
        if value is None or isinstance(value, str):
            return None
        if isinstance(value, bool):
            return "a boolean"
        if isinstance(value, (int, float)):
            return None
        if isinstance(value, list):
            return None if ranking and all(isinstance(v, str) for v in value) else "a list"
        return "an object"

    def _results(self, rel: str, results: Any, cats: dict[str, dict], season_status: Any) -> None:
        if not isinstance(results, dict):
            self.fail(rel, "must be an object of category IDs")
            return
        for cid, entry in results.items():
            cat = cats.get(cid)
            if cat is None:
                self.fail(rel, f"unknown category '{cid}'")
                continue
            if not isinstance(entry, dict):
                self.fail(rel, f"{cid}: must be an object")
                continue
            status = entry.get("status", "pending")
            if status not in RESULT_STATUSES:
                self.fail(rel, f"{cid}: status '{status}' is not one of {', '.join(sorted(RESULT_STATUSES))}")
                continue
            if status in OFFICIAL_STATUSES:
                for field in ("date", "source"):
                    if not self._text(entry.get(field)):
                        self.fail(rel, f"{cid}: needs '{field}'")
                if self._text(entry.get("date")) and glcore.to_date(entry["date"]) is None:
                    self.fail(rel, f"{cid}: date is not a valid date")
            if status == "final":
                self._outcome(rel, cid, cat, entry)
        if season_status == publication.FINAL_STATUS:
            for cid in cats:
                if (results.get(cid) or {}).get("status") not in OFFICIAL_STATUSES:
                    self.fail(rel, f"final season has no official result for '{cid}'")

    def _outcome(self, rel: str, cid: str, cat: dict, entry: dict) -> None:
        ctype = cat.get("type")
        for field in OUTCOME_FIELDS.get(ctype, ()):
            value = entry.get(field)
            if value is None or value == "" or value == []:
                self.fail(rel, f"{cid}: final result needs '{field}'")
                return
        if ctype == "winner_runnerup":
            runner = entry["runner_up"]
            names = [entry["winner"], *(runner if isinstance(runner, list) else [runner])]
            if not all(self._text(n) for n in names):
                self.fail(rel, f"{cid}: winner and runner_up must be names")
        elif ctype == "exact":
            answer = entry["answer"]
            if isinstance(answer, bool) or not isinstance(answer, (str, int, float)):
                self.fail(rel, f"{cid}: answer must be text or a number")
        elif ctype == "closest":
            unit = cat.get("unit")
            try:
                glcore.validate_closest_result(cat, entry["value"])
            except glcore.ResultValidationError:
                valid = glcore.closest_number(entry["value"], unit) is not None
                self.fail(rel, f"{cid}: value is {'out of range for' if valid else 'not a valid'} {unit or 'number'}")
        elif ctype == "ranking":
            order = entry["order"]
            keys = [str(o).strip().upper() for o in order] if isinstance(order, list) else []
            items = sorted(str(i).strip().upper() for i in cat.get("items") or [])
            if sorted(keys) != items or len(set(keys)) != len(keys):
                self.fail(rel, f"{cid}: order must list exactly the category's items, once each")

    # ------------------------------------------------------------ generated files
    def check_generated(self) -> None:
        data_dir = self.root / "site" / "data"
        for path in sorted(data_dir.glob("*.json")) if data_dir.is_dir() else []:
            self.load(path.relative_to(self.root).as_posix())


def validate(root: Path) -> list[str]:
    checker = Checker(root)
    checker.check_players()
    checker.check_history()
    for sid in checker.check_index():
        checker.check_season(sid)
    checker.check_generated()
    return checker.errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=glcore.ROOT)
    args = ap.parse_args(argv)
    errors = validate(args.root)
    for message in errors:
        print(f"contract v{CONTRACT_VERSION}: {message}", file=sys.stderr)
    print(f"Input contract v{CONTRACT_VERSION}: {'OK' if not errors else f'{len(errors)} problem(s)'}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
