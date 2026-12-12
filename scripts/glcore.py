"""Gentlemen's Lunch core: load season data and score it.

Data lives in seasons/<ID>/:
  season.json   categories, dates, players
  picks.json    {player_id: {category_id: pick}}
  results.json  {category_id: {...}}  curated outcomes (status "final", "live", "proposed",
                "cancelled" or "postponed"; the last two score nothing, not even interim prices.
                A "proposed" entry is read as if it were absent. A "final" entry of a season after
                GL26 must be certified: certification.py)
  prices.json   auto-fetched market data (latest + start), optional

Scoring types (see CLAUDE.md §4):
  winner_runnerup  5 for the champion, 3 for the runner-up
  exact            fixed points for the right answer (coin flip, elections, props)
  closest          |pick - value|, dense rank of distinct distances -> 5/3/1
                   (unit "date": distance in days, e.g. MLB Opening Day;
                    unit "rate": percentage points, so "4.00%" == 4.0)
  ranking         sum of |guessed position - true position|, lowest wins -> 5/3/1
"""
from __future__ import annotations

import datetime as dt
import difflib
import json
import math
import re
import unicodedata
from pathlib import Path

import certification

ROOT = Path(__file__).resolve().parent.parent
SEASONS = ROOT / "seasons"


def load_json(path: Path, default=None):
    if not path.exists():
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def json_text(data) -> str:
    """The repository's JSON layout, as save_json writes it. NaN and Infinity are not JSON (a browser
    cannot parse them), so a non-finite number raises ValueError instead of reaching a file."""
    return json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(json_text(data))


# ---------------------------------------------------------------- matching
#
# Free-text answers are compared through match_key(): full-width ASCII and ideographic spaces
# folded to plain ASCII (ＯＫＣ == OKC), accents removed (Åberg == Aberg), typographic
# quotes/dashes folded to ASCII, runs of whitespace collapsed, and case folded. No other Unicode
# compatibility folding is applied, so superscripts, subscripts, fractions and Roman numerals stay distinct
# ('10²' != '102'). Nothing else is guessed: different words never match unless an alias says so.
# Aliases come from aliases.json (global) and from an optional per-category "aliases" map in
# season.json ({"Canonical": ["variant", ...]}), which is consulted first so a context-dependent
# name ("Real", "Inter", "D") can be scoped to one question.

class AliasConflictError(ValueError):
    """One spelling maps to two different canonical answers."""


_PUNCT_EQUIV = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201b": "'", "\u2032": "'",
    "\u201c": '"', "\u201d": '"', "\u201f": '"', "\u2033": '"',
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2212": "-",
})
_WHITESPACE = re.compile(r"\s+")
# Full-width ASCII forms (U+FF01-U+FF5E) and the ideographic space are the only compatibility
# characters folded; NFKC would also fold superscripts and fractions into plain digits.
_WIDTH_EQUIV = {cp: cp - 0xFEE0 for cp in range(0xFF01, 0xFF5F)}
_WIDTH_EQUIV[0x3000] = ord(" ")
_WIDTH_EQUIV[0xFE6A] = ord("%")  # small percent sign


def fold_width(value) -> str:
    """Plain ASCII for full-width ASCII characters (as typed with an East Asian keyboard)."""
    return str(value).translate(_WIDTH_EQUIV)


def match_key(value) -> str:
    """Comparison key for a free-text answer (see the matching notes above)."""
    s = unicodedata.normalize("NFC", fold_width(value)).translate(_PUNCT_EQUIV)
    s = "".join(ch for ch in unicodedata.normalize("NFD", s) if not unicodedata.combining(ch))
    return _WHITESPACE.sub(" ", s).strip().casefold()


def build_alias_map(raw: dict | None, context: str = "aliases.json") -> dict[str, str]:
    """match_key(spelling) -> canonical. Raises AliasConflictError when one spelling would
    resolve to two different canonical answers."""
    out: dict[str, str] = {}
    for canonical, variants in (raw or {}).items():
        if str(canonical).startswith("_"):
            continue
        if not isinstance(variants, list):
            raise AliasConflictError(f"{context}: variants for '{canonical}' must be a list")
        for spelling in [canonical, *variants]:
            key = match_key(spelling)
            if not key:
                raise AliasConflictError(f"{context}: empty spelling listed for '{canonical}'")
            prev = out.get(key)
            if prev is not None and prev != canonical:
                raise AliasConflictError(
                    f"{context}: '{spelling}' maps to both '{prev}' and '{canonical}'")
            out[key] = canonical
    return out


def _load_aliases() -> dict:
    return build_alias_map(load_json(ROOT / "aliases.json", {}) or {}, "aliases.json")


ALIASES = _load_aliases()
_SCOPED_ALIAS_CACHE: dict[str, dict[str, str]] = {}


def category_aliases(cat: dict | None) -> dict[str, str]:
    """The question-specific alias map from a category's optional "aliases" field."""
    raw = (cat or {}).get("aliases")
    if not raw:
        return {}
    cache_key = json.dumps([cat.get("id"), raw], sort_keys=True, ensure_ascii=False)
    if cache_key not in _SCOPED_ALIAS_CACHE:
        _SCOPED_ALIAS_CACHE[cache_key] = build_alias_map(raw, f"category '{cat.get('id')}' aliases")
    return _SCOPED_ALIAS_CACHE[cache_key]


def canon(value, cat: dict | None = None) -> str | None:
    """Canonical form of a free-text answer: the category's aliases first, then aliases.json."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    key = match_key(s)
    scoped = category_aliases(cat)
    if key in scoped:
        return scoped[key]
    return ALIASES.get(key, s)


def same(a, b, cat: dict | None = None) -> bool:
    ca, cb = canon(a, cat), canon(b, cat)
    return ca is not None and cb is not None and match_key(ca) == match_key(cb)


def recognized_answer(cat: dict, value, result: dict | None = None) -> bool:
    """True when a free-text pick equals the result, one of the category's choices, or a
    spelling listed in aliases.json / the category's aliases. Used to flag picks for review."""
    if value in (None, ""):
        return True
    candidates = [*(cat.get("choices") or []), *_result_answers(result)]
    if any(same(value, c, cat) for c in candidates):
        return True
    key = match_key(value)
    return key in category_aliases(cat) or key in ALIASES


def _result_answers(result: dict | None) -> list:
    result = result or {}
    runner = result.get("runner_up")
    out = [result.get("winner"), result.get("answer")]
    out += runner if isinstance(runner, list) else [runner]
    return [x for x in out if x not in (None, "")]


def _near_spelling(a, b) -> bool:
    ka, kb = match_key(canon(a) or a), match_key(canon(b) or b)
    if difflib.SequenceMatcher(None, ka, kb).ratio() >= 0.75:
        return True
    words = lambda k: {w for w in k.replace("-", " ").split() if len(w) >= 4}
    return bool(words(ka) & words(kb))


def answer_review_reason(cat: dict, value, result: dict | None) -> str | None:
    """Why a winner/exact pick needs a commissioner ruling, or None. A pick needs review when it
    matches no result, choice or alias AND either the question has a fixed choice list or the pick
    is a near spelling of the result (it may be the right answer spelled differently). Plainly
    different answers ("Duke" when UConn won) are not flagged. The scorer never awards these;
    add an alias (global or the category's "aliases") only after Robert rules."""
    if cat.get("type") not in ("winner_runnerup", "exact") or recognized_answer(cat, value, result):
        return None
    if cat.get("choices"):
        return "is not one of the question's choices"
    if any(_near_spelling(value, r) for r in _result_answers(result)):
        return "is close to the result but matches no listed spelling"
    return None


# ---------------------------------------------------------------- numbers
#
# Closest-question values are canonicalized by the category's unit:
#   date   days (ordinal); "3/24/2027", "2027-03-24" and "March 24, 2027" are the same day
#   rate   percentage points: "4.00%", "4.00", 4 and "4%" all mean 4.0 (GL27 fed_rate); full-width
#          digits and "％" are read as ASCII. A bare result below 0.1 is refused as a likely
#          fraction, but a result written with "%" ("0.05%") is unambiguous percentage points
#   pct    a fraction, as GL23/GL25 approval store it: 0.46; a trailing "%" divides by 100
#   other  plain numbers ("$" and "," ignored); unchanged from earlier seasons
# Curated results are validated before scoring (validate_closest_result); a result that does not
# parse, or a rate/pct outside its range, raises ResultValidationError instead of mis-scoring.

class ResultValidationError(ValueError):
    """A curated result cannot be scored safely for its question's unit."""


RATE_RESULT_RANGE = (0.0, 25.0)   # percentage points
RATE_FRACTION_LIMIT = 0.1         # a positive rate below this looks like a fraction (0.04 for 4%)
PCT_RESULT_RANGE = (0.0, 1.0)     # fraction


def _finite(n: float) -> float | None:
    return n if math.isfinite(n) else None


def to_number(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return _finite(float(value))
    s = fold_width(value).replace("$", "").replace(",", "").strip()
    pct = s.endswith("%")
    s = s.rstrip("%").strip()
    try:
        n = float(s)
    except ValueError:
        return None
    return _finite(n / 100 if pct else n)


def rate_number(value) -> float | None:
    """Percentage points for a unit "rate" value: "4.00%", "4.00", 4 and "4%" are all 4.0."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return _finite(float(value))
    s = fold_width(value).strip()
    if s.endswith("%"):
        s = s[:-1].strip()
    try:
        return _finite(float(s))
    except ValueError:
        return None


def has_explicit_percent(value) -> bool:
    """True for a text value written with a percent sign ("0.05%", "4.00％")."""
    return isinstance(value, str) and fold_width(value).strip().endswith("%")


DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y")


def to_date(value) -> dt.date | None:
    """Parse a date pick or result (ISO, M/D/YYYY, the format of historical records, or 'March 24, 2027').
    The whole value must match one format: '2027-03-24' with trailing text or a time is not a date."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    s = str(value).strip()
    for f in DATE_FORMATS:
        try:
            return dt.datetime.strptime(s, f).date()
        except ValueError:
            continue
    return None


def closest_number(value, unit=None) -> float | None:
    """Numeric value for a 'closest' pick or result, canonicalized by unit (see above)."""
    if unit == "date":
        d = to_date(value)
        return float(d.toordinal()) if d else None
    if unit == "rate":
        return rate_number(value)
    return to_number(value)


def validate_closest_result(cat: dict, raw):
    """Canonical number for a curated closest result, or None when there is no result yet.
    Raises ResultValidationError rather than letting a malformed result mis-score the question."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    unit = cat.get("unit")
    n = closest_number(raw, unit)
    where = f"result for '{cat.get('id')}' (unit {unit or 'number'})"
    if n is None:
        raise ResultValidationError(f"{where}: {raw!r} is not a valid value")
    if unit == "rate":
        lo, hi = RATE_RESULT_RANGE
        if not lo <= n <= hi:
            raise ResultValidationError(f"{where}: {raw!r} is outside {lo}-{hi} percentage points")
        # A bare 0.04 may be a fraction meant as 4%; "0.05%" says percentage points explicitly.
        if 0 < n < RATE_FRACTION_LIMIT and not has_explicit_percent(raw):
            raise ResultValidationError(
                f"{where}: {raw!r} looks like a fraction; enter percentage points (4.25 for 4.25%)")
    elif unit == "pct":
        lo, hi = PCT_RESULT_RANGE
        if not lo <= n <= hi:
            raise ResultValidationError(f"{where}: {raw!r} is outside {lo}-{hi} (pct is a fraction)")
    return n


def parse_order(value) -> list[str]:
    if isinstance(value, list):
        items = value
    else:
        items = str(value or "").replace(";", ",").split(",")
    return [str(i).strip().upper() for i in items if str(i).strip()]


def dense_tier_points(scores: dict, tiers: list[int], lower_is_better=True) -> dict:
    """Dense-rank distinct scores; tier i gets tiers[i]. Ties share a tier and the
    next distinct score gets the next tier (matches the GL25 Excel formulas)."""
    distinct = sorted({round(v, 9) for v in scores.values()}, reverse=not lower_is_better)
    rank = {v: i for i, v in enumerate(distinct)}
    out = {}
    for player, v in scores.items():
        r = rank[round(v, 9)]
        out[player] = tiers[r] if r < len(tiers) else 0
    return out


# ---------------------------------------------------------------- scoring

def live_value(cat: dict, prices: dict | None):
    """Current (not yet final) value for market-driven categories."""
    if not prices:
        return None
    live = cat.get("live") or {}
    kind = live.get("kind")
    latest = prices.get("latest", {})
    caps = prices.get("market_caps", {})
    if kind == "price":
        return latest.get(live["symbol"])
    if kind == "rank_by_market_cap" and caps:
        items = cat["items"]
        if all(t in caps for t in items):
            return sorted(items, key=lambda t: -caps[t])
    if kind == "market_cap_over_under" and live.get("ticker") in caps:
        return "Over" if caps[live["ticker"]] >= live["threshold"] else "Under"
    if kind == "top_market_cap" and caps:
        names = live.get("names", {})
        avail = {t: c for t, c in caps.items() if t in names}
        if avail:
            top = max(avail, key=avail.get)
            return names[top]
    return None


SUSPENDED_RESULT_KEYS = ("winner", "runner_up", "answer", "value", "order")


def suspended_status(cat: dict, result: dict | None) -> str | None:
    """'cancelled' or 'postponed' when the question must not score at all (not even interim
    market values), else None. The category flag "cancelled": true also cancels it."""
    status = str((result or {}).get("status") or "").strip().lower()
    if cat.get("cancelled") or status == "cancelled":
        return "cancelled"
    if status == "postponed":
        return "postponed"
    return None


def score_category(cat: dict, players: list[str], picks: dict, result: dict | None, prices: dict | None):
    """Return dict with status, display result, per-player points and detail."""
    ctype = cat["type"]
    pts_cfg = cat["points"]
    # A proposed result is not a result: no points, no projected points, nothing shown.
    result = {} if certification.is_proposed(result) else result or {}
    suspended = suspended_status(cat, result)
    if suspended:
        return {"status": suspended, "points": {p: 0 for p in players}, "detail": {},
                "result": {k: v for k, v in result.items() if k in SUSPENDED_RESULT_KEYS}}
    status = result.get("status", "pending")
    out = {"status": status, "points": {p: 0 for p in players}, "detail": {}}

    def pick_of(p):
        return (picks.get(p) or {}).get(cat["id"])

    if ctype == "winner_runnerup":
        winner, runner = result.get("winner"), result.get("runner_up")
        # runner_up may be a list when several players tie for 2nd (golf)
        runners = runner if isinstance(runner, list) else ([runner] if runner else [])
        if status == "final" or winner:
            for p in players:
                pk = pick_of(p)
                if same(pk, winner, cat):
                    out["points"][p] = pts_cfg[0]
                elif any(same(pk, r, cat) for r in runners):
                    out["points"][p] = pts_cfg[1]
        out["result"] = {"winner": winner, "runner_up": runner}

    elif ctype == "exact":
        answer = result.get("answer")
        if answer is None and status != "final":
            lv = live_value(cat, prices)
            if lv is not None:
                answer, status = lv, "live"
        if answer is not None:
            tie_winner = cat.get("tie_winner")
            resolved = tie_winner if (tie_winner and match_key(answer) in ("tie", "draw")) else answer
            for p in players:
                if same(pick_of(p), resolved, cat):
                    out["points"][p] = pts_cfg if isinstance(pts_cfg, int) else pts_cfg[0]
        out["result"] = {"answer": answer}

    elif ctype == "closest":
        unit = cat.get("unit")
        value = validate_closest_result(cat, result.get("value"))
        if value is None and status != "final":
            value = closest_number(live_value(cat, prices), unit)
            if value is not None:
                status = "live"
        if value is not None:
            dists = {}
            for p in players:
                n = closest_number(pick_of(p), unit)
                if n is not None:
                    dists[p] = abs(n - value)  # for dates: days early or late
                    out["detail"][p] = {"distance": dists[p]}
            for p, pts in dense_tier_points(dists, pts_cfg).items():
                out["points"][p] = pts
        if unit == "date" and value is not None:
            value = dt.date.fromordinal(int(value)).isoformat()
        out["result"] = {"value": value}

    elif ctype == "ranking":
        order = result.get("order")
        if not order and status != "final":
            order = live_value(cat, prices)
            if order:
                status = "live"
        if order:
            order = [o.upper() for o in order]
            true_pos = {t: i for i, t in enumerate(order)}
            scores = {}
            for p in players:
                guess = parse_order(pick_of(p))
                if sorted(guess) != sorted(order):
                    out["detail"][p] = {"error": "pick is not a full ordering of the list"}
                    continue
                s = sum(abs(i - true_pos[t]) for i, t in enumerate(guess))
                scores[p] = s
                out["detail"][p] = {"score": s}
            for p, pts in dense_tier_points(scores, pts_cfg).items():
                out["points"][p] = pts
        out["result"] = {"order": order}
    else:
        raise ValueError(f"unknown category type {ctype}")

    if status == "pending" and any(out["points"].values()):
        status = "live"
    out["status"] = status
    return out


def defending_champion(season: dict) -> str | None:
    """Who holds the burgundy jacket going into this season's settlement: the sole champion of the
    previous season in history.json (season.json "defending_champion" overrides)."""
    if season.get("defending_champion"):
        return season["defending_champion"]
    prev = f"GL{(season['year'] - 1) % 100:02d}"
    for h in load_json(ROOT / "history.json", []) or []:
        if h.get("season") == prev and len(h.get("champions", [])) == 1:
            return h["champions"][0]
    return None


TIEBREAK_DEFAULT = "split_pot"  # the rule for every season that doesn't name another one


def first_places(categories: list[dict], final_only: bool) -> dict[str, int]:
    """How many 5-point (first-place) finishes each player has, for the jacket tiebreak."""
    counts: dict[str, int] = {}
    for c in categories:
        if final_only and c.get("status") != "final":
            continue
        for p, pts in (c.get("points_awarded") or {}).items():
            counts[p] = counts.get(p, 0) + (1 if pts == 5 else 0)
    return counts


def _jacket_to(rows: list[dict], winners: list[str]) -> list[dict]:
    """Tied leaders outside `winners` drop to rank 2; winners are listed first."""
    rows = sorted(rows, key=lambda r: (r["rank"], r["player"] not in winners))  # stable
    return [{**r, "rank": 2} if r["rank"] == 1 and r["player"] not in winners else r for r in rows]


def apply_tiebreak(season: dict, rows: list[dict],
                   firsts: dict[str, int] | None = None) -> tuple[list[dict], list[str], dict | None]:
    """Ties for first. Returns (rows re-ranked, champions, tiebreak info or None).

    "split_pot" (the default; Robert, 2026-12-12, from GL27): tied leaders split the pot evenly,
    and one of them wins the burgundy jacket: the defending champion if he is in the tie; otherwise
    whoever has the most first-place (5-point) finishes (`firsts`); if that is tied too, a coin flip
    at the lunch, recorded as season.json "jacket_coin_flip" (the winner's ID). Until it is
    recorded the coin-flip players stay tied at rank 1.
    "defending_champion" (GL26's rule, Robert 2026-11-28): the defending champion keeps the title
    if tied; otherwise the tied players are Co-Champions. "co_champions": no tiebreak.
    A 0-0 "tie" before anything is scored isn't a tie for first."""
    mode = season.get("tiebreak", TIEBREAK_DEFAULT)
    top = [r["player"] for r in rows if r["rank"] == 1]
    if len(top) < 2 or not rows[0]["points"] or mode not in ("defending_champion", "split_pot"):
        return rows, top, None
    points = rows[0]["points"]
    holder = defending_champion(season)
    if holder in top:
        return _jacket_to(rows, [holder]), [holder], {
            "rule": "defending_champion", "holder": holder, "tied": top, "points": points}
    if mode == "defending_champion" or firsts is None:
        return rows, top, None  # Co-Champions, or a projection that can't count first places
    counts = {p: firsts.get(p, 0) for p in top}
    best = max(counts.values())
    leaders = [p for p in top if counts[p] == best]
    info = {"tied": top, "points": points, "first_places": counts}
    if len(leaders) == 1:
        return _jacket_to(rows, leaders), leaders, {**info, "rule": "most_first_places", "holder": leaders[0]}
    flip = season.get("jacket_coin_flip")
    if flip in leaders:
        return _jacket_to(rows, [flip]), [flip], {**info, "rule": "coin_flip", "holder": flip,
                                                    "coin_flip": leaders}
    return _jacket_to(rows, leaders), leaders, {**info, "rule": "coin_flip_pending", "holder": None,
                                                "coin_flip": leaders}


def score_season_data(season: dict, picks: dict | None, results: dict | None,
                      prices: dict | None) -> dict:
    """Score a season from in-memory inputs. The site build (score_season), the public archive,
    weekly/monthly/final snapshots and the D1 bridge all use this one function."""
    picks = picks or {}
    # Every scorer path comes through here, so an uncertified "final" stops all of them.
    certification.require_certified(season.get("id"), results)
    results = {k: v for k, v in (results or {}).items() if not certification.is_proposed(v)}
    players = list(season["players"])

    cats_out = []
    current = {p: 0 for p in players}
    projected = {p: 0 for p in players}
    for cat in season["categories"]:
        res = results.get(cat["id"])
        sc = score_category(cat, players, picks, res, prices)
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
            "result_meta": {k: v for k, v in (res or {}).items()
                            if k in ("date", "source", "note", "score")},
        })

    def ranked(totals):
        order = sorted(players, key=lambda p: -totals[p])
        rows, last, rank = [], None, 0
        for i, p in enumerate(order):
            if totals[p] != last:
                rank, last = i + 1, totals[p]
            rows.append({"player": p, "points": totals[p], "rank": rank})
        return rows

    standings_current, champions, tiebreak = apply_tiebreak(
        season, ranked(current), first_places(cats_out, final_only=True))
    standings_projected, projected_leaders, tiebreak_projected = apply_tiebreak(
        season, ranked(projected), first_places(cats_out, final_only=False))
    return {
        "season": season,
        "categories": cats_out,
        "current": current,
        "projected": projected,
        "standings_current": standings_current,
        "standings_projected": standings_projected,
        "champions": champions,  # leaders of standings_current (the champions once the season is final)
        "projected_leaders": projected_leaders,
        "tiebreak": tiebreak,
        "tiebreak_projected": tiebreak_projected,
        "prices": prices,
    }


def score_season(season_id: str) -> dict:
    d = SEASONS / season_id
    return score_season_data(load_json(d / "season.json"), load_json(d / "picks.json", {}),
                             load_json(d / "results.json", {}), load_json(d / "prices.json"))
