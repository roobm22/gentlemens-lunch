"""Load and check seasons/<ID>/market_map.json, the reviewed question -> market mapping.

  python3 scripts/market_map.py --check

Format and rules: docs/data-sources.md#market-mapping. Nothing is matched by similarity:
every definition is an explicit field, and an answer is compared with a question's choices
through the scorer's own alias rules (glcore.same). Reads only season.json and the mapping,
never a prediction, and uses no network.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import glcore
import probabilities

FILE_NAME = "market_map.json"
# full: every scoring tier has a market. winner_only: no usable runner-up source yet.
# not_yet: no market listed yet. blocked: waits for a ruling. excluded: not mapped at all.
COVERAGE = ("full", "winner_only", "not_yet", "blocked", "excluded")
MAPPABLE = ("full", "winner_only")
TOP_TIER = {"winner_runnerup": "winner", "exact": "answer"}
TOP_OUTCOME = {"winner_runnerup": "wins_event", "exact": "is_answer"}
# A runner-up source: how many places it fills, and how many such sources are needed.
FINALIST_SOURCES = {"reaches_final": (2, 1), "wins_conference": (1, 2), "reaches_final_four": (4, 1)}
RUNNER_UP_RULE = "loses_final"  # the only rule that P(final) - P(win) can express
RUNNER_UP_STROKE_PLAY_RULE = "second_place_with_ties"
RUNNER_UP_MODELS = {
    "knockout_rounds": RUNNER_UP_RULE,
    "equal_to_win": RUNNER_UP_STROKE_PLAY_RULE,
}

TOP_FIELDS = {"schema_version", "season", "questions"}
ENTRY_FIELDS = {"coverage", "verified", "reason", "event", "settles", "winner", "answer", "runner_up",
                "rough_estimate"}
TIER_FIELDS = {"outcome", "event", "markets"}


@dataclass(frozen=True)
class Problem:
    question: str | None   # category id; None for the whole file
    tier: str | None       # "winner", "answer", "runner_up" or "rough_estimate"; None for the whole question
    state: str             # the probabilities state the affected tier takes
    message: str

    def __str__(self) -> str:
        where = ".".join(x for x in (self.question, self.tier) if x) or FILE_NAME
        return f"{where}: {self.message}"


def load(path: Path) -> dict[str, Any] | None:
    """The mapping file, or None when there is none. ValueError when it cannot be read."""
    def unique(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError(f"{path.name}: repeated key '{key}'")
            out[key] = value
        return out

    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path.name}: invalid JSON at line {exc.lineno}") from None
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: expected a JSON object")
    return data


def markets_of(tier: dict[str, Any]) -> dict[str, str]:
    """answer -> market id for a tier that passed validation (includes folded outcomes)."""
    return {row["answer"]: row["market_id"] for row in tier["markets"]}


def primary_answers(tier: dict[str, Any]) -> list[str]:
    """The primary (non-folded) answers in a tier."""
    return [row["answer"] for row in tier["markets"] if "folds_into" not in row]


def folded_into(tier: dict[str, Any]) -> dict[str, list[str]]:
    """Map primary answer -> list of outcome keys that fold into it (e.g. {'Europe': ['Tie']})."""
    out: dict[str, list[str]] = {}
    for row in tier["markets"]:
        target = row.get("folds_into")
        if target:
            out.setdefault(target, []).append(row["answer"])
    return out


def matching_answers(cat: dict, value: Any, answers) -> list[str]:
    """The mapped answers that are the same answer as `value` under the scorer's rules."""
    return [a for a in answers if glcore.same(value, a, cat)]


def validate(mapping: Any, season: dict[str, Any]) -> list[Problem]:
    problems: list[Problem] = []

    def add(question, tier, state, message):
        problems.append(Problem(question, tier, state, message))

    bad = probabilities.INCOMPATIBLE_DEFINITION
    if not isinstance(mapping, dict) or not isinstance(mapping.get("questions"), dict):
        add(None, None, bad, "expected an object with 'questions'")
        return problems
    for name in sorted(set(mapping) - TOP_FIELDS - {"_comment"}):
        add(None, None, bad, f"unknown field '{name}'")
    if mapping.get("schema_version") != 1:
        add(None, None, bad, "schema_version must be 1")
    if mapping.get("season") != season.get("id"):
        add(None, None, bad, f"season is {mapping.get('season')!r}, not {season.get('id')!r}")

    categories = {c["id"]: c for c in season.get("categories") or []}
    used: dict[str, list[tuple[str, str]]] = {}  # market id -> where it is mapped
    for cid, entry in mapping["questions"].items():
        if cid not in categories:
            add(cid, None, bad, "the season has no such question")
        elif not isinstance(entry, dict):
            add(cid, None, bad, "expected an object")
        else:
            _check_entry(cid, entry, categories[cid], used, add)
    for market_id, places in used.items():
        if len(places) > 1:
            for question, tier in sorted(set(places)):
                add(question, tier, probabilities.AMBIGUOUS_MAPPING, f"market '{market_id}' is mapped twice")
    return problems


def _check_entry(cid: str, entry: dict, cat: dict, used: dict, add) -> None:
    bad = probabilities.INCOMPATIBLE_DEFINITION
    for name in sorted(set(entry) - ENTRY_FIELDS):
        add(cid, None, bad, f"unknown field '{name}'")
    coverage = entry.get("coverage")
    if coverage not in COVERAGE:
        add(cid, None, bad, f"coverage must be one of {', '.join(COVERAGE)}")
        return
    if not isinstance(entry.get("verified"), bool):
        add(cid, None, bad, "verified must be true or false")
    tiers = [t for t in ("winner", "answer", "runner_up") if t in entry]
    if coverage not in MAPPABLE:
        if tiers or entry.get("verified") or "rough_estimate" in entry:
            add(cid, None, bad, f"a '{coverage}' question carries no markets and cannot be verified")
        if not entry.get("reason"):
            add(cid, None, bad, f"explain why the question is '{coverage}' in 'reason'")
        return
    ctype = cat.get("type")
    if ctype not in TOP_TIER:
        add(cid, None, bad, f"question type '{ctype}' has no expected-points rule")
        return
    if "rough_estimate" in entry:  # its own tier: a bad block disables rough mode, not the question
        for problem in probabilities.rough_settings_problems(entry["rough_estimate"]):
            add(cid, "rough_estimate", bad, f"rough_estimate: {problem}")
    if coverage == "winner_only" and (ctype != "winner_runnerup" or "runner_up" in entry):
        add(cid, None, bad, "winner_only is a winner_runnerup question without a runner_up tier")
    top = TOP_TIER[ctype]
    if set(tiers) - {top, "runner_up"} or (ctype == "exact" and "runner_up" in entry):
        add(cid, None, bad, f"a '{ctype}' question takes the '{top}' tier"
                            + (" and runner_up" if ctype == "winner_runnerup" else " only"))
    if not tiers:
        if entry.get("verified"):
            add(cid, None, bad, "verified without any markets")
        return  # a draft row: coverage class only

    if entry.get("settles") != cat.get("settles"):
        add(cid, None, bad, "'settles' differs from the question's settlement wording; review the mapping again")
    event = entry.get("event")
    year = str(cat.get("date") or "")[:4]
    if not (isinstance(event, dict) and set(event) == {"id", "year"} and event.get("id")):
        add(cid, None, bad, "'event' needs an id and a year")
        return
    if str(event.get("year")) != year:
        add(cid, None, bad, f"event year {event.get('year')} differs from the question's year {year}")

    if top not in entry:
        add(cid, top, probabilities.MISSING_MARKET, f"no '{top}' tier")
        return
    answers = _check_tier(cid, top, entry[top], TOP_OUTCOME[ctype], event, cat, used, add)
    if cat.get("choices"):
        unmapped = [c for c in cat["choices"] if not matching_answers(cat, c, answers)]
        if unmapped:
            add(cid, top, probabilities.MISSING_MARKET, f"unmapped choices: {', '.join(unmapped)}")
    if coverage == "full" and ctype == "winner_runnerup":
        _check_runner_up(cid, entry.get("runner_up"), answers, event, cat, used, add)


def _check_tier(cid: str, tier_name: str, tier: Any, outcome: str | None, event: dict, cat: dict,
                used: dict, add) -> list[str]:
    """Check one outcome set and return its answers."""
    bad = probabilities.INCOMPATIBLE_DEFINITION
    ambiguous = probabilities.AMBIGUOUS_MAPPING
    if not isinstance(tier, dict) or set(tier) != TIER_FIELDS or not isinstance(tier["markets"], list):
        add(cid, tier_name, bad, f"needs exactly these fields: {', '.join(sorted(TIER_FIELDS))}")
        return []
    if outcome is not None and tier["outcome"] != outcome:
        add(cid, tier_name, bad, f"outcome must be '{outcome}', not {tier['outcome']!r}")
    if tier["event"] != event:
        add(cid, tier_name, bad, "its event differs from the question's event")
    answers: list[str] = []
    primary: list[str] = []
    folded_rows: list[tuple[str, str]] = []
    for row in tier["markets"]:
        allowed = {"answer", "market_id"} | ({"folds_into"} if tier_name == "answer" else set())
        if not (isinstance(row, dict) and {"answer", "market_id"} <= set(row) <= allowed
                and all(isinstance(v, str) and v for v in row.values())):
            add(cid, tier_name, ambiguous, "every market row needs an answer and a market_id")
            continue
        answer = row["answer"]
        target = row.get("folds_into")
        if matching_answers(cat, answer, answers):
            add(cid, tier_name, ambiguous, f"'{answer}' is mapped to two markets")
        elif target is not None:
            folded_rows.append((answer, target))
        else:
            if cat.get("choices") and len(matching_answers(cat, answer, cat["choices"])) != 1:
                add(cid, tier_name, ambiguous, f"'{answer}' is not one of the question's choices")
            primary.append(answer)
        answers.append(answer)
        used.setdefault(row["market_id"], []).append((cid, tier_name))
    for answer, target in folded_rows:
        if glcore.same(answer, target, cat) or len(matching_answers(cat, target, primary)) != 1:
            add(cid, tier_name, bad, f"'{answer}' folds_into '{target}', which is not a primary mapped answer")
    if not primary:
        add(cid, tier_name, probabilities.MISSING_MARKET, "no markets")
    return primary


def _check_runner_up(cid: str, node: Any, winners: list[str], event: dict, cat: dict, used: dict, add) -> None:
    bad = probabilities.INCOMPATIBLE_DEFINITION
    if node is None:
        if winners:
            add(cid, "runner_up", probabilities.MISSING_MARKET, "full coverage needs a runner_up tier")
        return
    if not isinstance(node, dict):
        add(cid, "runner_up", bad, "needs 'rule' and either 'sources' or 'method'")
        return
    if "method" in node:
        method = node.get("method")
        if method not in RUNNER_UP_MODELS:
            add(cid, "runner_up", bad, f"runner_up method must be one of {', '.join(RUNNER_UP_MODELS)}")
            return
        expected_rule = RUNNER_UP_MODELS[method]
        if node.get("rule") != expected_rule:
            add(cid, "runner_up", bad, f"runner_up method '{method}' requires rule '{expected_rule}'")
        allowed = {"rule", "method", "note"} | ({"rounds"} if method == "knockout_rounds" else set())
        if set(node) - allowed:
            add(cid, "runner_up", bad, f"unknown runner_up field(s) for '{method}': {', '.join(sorted(set(node) - allowed))}")
            return
        if method == "knockout_rounds":
            rounds = node.get("rounds")
            if isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 2:
                add(cid, "runner_up", bad, "knockout_rounds needs an integer 'rounds' of 2 or more")
        if "note" in node and not (isinstance(node["note"], str) and node["note"].strip()):
            add(cid, "runner_up", bad, "runner_up 'note' must be a non-empty string")
        return
    if node.get("rule") != RUNNER_UP_RULE:
        add(cid, "runner_up", bad, f"only the '{RUNNER_UP_RULE}' rule can be derived from finalist markets")
    if not (set(node) <= {"rule", "sources", "note"} and "sources" in node
            and isinstance(node["sources"], list) and node["sources"]):
        add(cid, "runner_up", bad, "needs 'rule' and 'sources'")
        return
    kinds = [s.get("outcome") if isinstance(s, dict) else None for s in node["sources"]]
    kind = kinds[0]
    if not isinstance(kind, str) or kind not in FINALIST_SOURCES or kinds != [kind] * FINALIST_SOURCES[kind][1]:
        add(cid, "runner_up", bad,
            "sources must be one 'reaches_final' set, two 'wins_conference' sets, or one 'reaches_final_four' set")
        return
    covered: list[str] = []
    for source in node["sources"]:
        answers = _check_tier(cid, "runner_up", source, None, event, cat, used, add)
        if any(matching_answers(cat, a, covered) for a in answers):
            add(cid, "runner_up", probabilities.AMBIGUOUS_MAPPING, "an answer appears in two runner-up sources")
        covered += answers
    missing = [w for w in winners if len(matching_answers(cat, w, covered)) != 1]
    extra = [c for c in covered if len(matching_answers(cat, c, winners)) != 1]
    if missing or extra:
        add(cid, "runner_up", bad,
            f"runner-up sources must cover the winner outcomes exactly ({len(missing)} missing, {len(extra)} extra)")


def check(root: Path | None = None) -> list[str]:
    """Every problem in every indexed season's mapping, as readable lines."""
    root = root or glcore.ROOT
    errors: list[str] = []
    for sid in (glcore.load_json(root / "seasons" / "index.json") or {}).get("seasons") or []:
        try:
            mapping = load(root / "seasons" / sid / FILE_NAME)
        except ValueError as exc:
            errors.append(f"{sid}: {exc}")
            continue
        if mapping is not None:
            season = glcore.load_json(root / "seasons" / sid / "season.json") or {}
            errors += [f"{sid}: {problem}" for problem in validate(mapping, season)]
    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", required=True, help="validate every market mapping")
    ap.add_argument("--root", type=Path, default=glcore.ROOT)
    args = ap.parse_args(argv)
    errors = check(args.root)
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if errors:
        return 1
    print("market mappings: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
