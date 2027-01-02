"""Run the release checks against the data this repository will hold later.

  python3 scripts/rehearse_data_changes.py                  # prepare a copy and run the checks
  python3 scripts/rehearse_data_changes.py --prepare DIR    # only prepare the copy, to look around

The release checks run again on every scheduled refresh, with nobody watching. A test that expects
today's prices, today's sent emails or today's archive files passes in its pull request and then
stops every deployment once an automation writes the next file (2027-01-01). So each pull request
also runs the checks on a temporary copy in which the automations have already written:

- refreshed prices, every one of them well away from today's
- the next season update emails, recorded as sent
- a year of weekly snapshots and monthly backups, from the real scripts
- certified results for the sports questions (a commissioner's change, but it blocks the same way)

Everything is synthetic, nothing leaves the temporary copy, and no network is used.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SYNTHETIC = "synthetic data rehearsal"


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def run(root: Path, *args: str) -> None:
    done = subprocess.run(args, cwd=root, capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"{' '.join(args)} failed in the rehearsal copy:\n{done.stdout[-3000:]}{done.stderr[-3000:]}")


def commit(root: Path, message: str) -> None:
    run(root, "git", "add", "-A")
    run(root, "git", "-c", "user.name=rehearsal", "-c", "user.email=rehearsal@example.invalid",
        "commit", "-q", "-m", message)


def copy_checkout(target: Path) -> None:
    """The files Git would publish, as they are in the working tree, in a repository of their own."""
    listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                            cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8").split("\0")
    for name in filter(None, listed):
        if (ROOT / name).is_file():
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, target / name)
    run(target, "git", "init", "-q")
    commit(target, "Copy of the checkout")


def move_prices(path: Path) -> dict:
    """Every price 20 to 60% away from today's, alternately up and down."""
    prices = read(path)
    for series in ("latest", "market_caps"):
        for i, (symbol, value) in enumerate(sorted((prices.get(series) or {}).items())):
            factor = 1 + (0.2 + 0.05 * i) * (1 if i % 2 else -1)
            prices[series][symbol] = round(value * factor, 2) if series == "latest" else int(value * factor)
    write(path, prices)
    return prices


def month_ends(day: dt.date, count: int) -> list[dt.date]:
    out, first = [], day.replace(day=1)
    for _ in range(count):
        first = (first + dt.timedelta(days=32)).replace(day=1)
        out.append(first - dt.timedelta(days=1))
    return out


def sent_emails(root: Path, season: dict, prices: dict, days: list[dt.date]) -> None:
    """The records `email_updates.py run send` leaves, with prices unlike the current ones."""
    symbols = {c["id"]: c["live"]["symbol"] for c in season["categories"] if (c.get("live") or {}).get("symbol")}
    for i, day in enumerate(days, 1):
        write(root / "updates" / season["id"] / f"{day}-monthly.json", {
            "season": season["id"], "date": str(day), "kind": "monthly", "status": "sent",
            "subject": SYNTHETIC, "text": SYNTHETIC, "html": SYNTHETIC, "commentary": SYNTHETIC,
            "written": None, "storylines": [],
            "facts": {"settled_ids": [], "projected_leader": "Nobody", "leader_gap": 0,
                      "standings_projected_raw": [{"player": p, "points": i} for p in season["players"]],
                      "prices": {cid: round(prices["latest"][s] * (1 + 0.1 * i), 2)
                                 for cid, s in symbols.items() if s in prices.get("latest", {})}}})


def certified_results(root: Path, season: dict) -> None:
    """Certified results for every sports question, each won by something somebody picked."""
    certifier = next(k for k in read(root / "certifiers.json") if not k.startswith("_"))
    picks = read(root / "seasons" / season["id"] / "picks.json")
    path = root / "seasons" / season["id"] / "results.json"
    results = read(path) if path.exists() else {}
    for c in season["categories"]:
        if c["id"] in results or c["group"] != "Sports":
            continue
        picked = sorted({p[c["id"]] for p in picks.values() if p.get(c["id"])})
        outcome = ({"winner": picked[0], "runner_up": picked[1] if len(picked) > 1 else "Synthetic runner-up"}
                   if c["type"] == "winner_runnerup" else {"answer": picked[0]})
        results[c["id"]] = {
            "status": "final", **outcome, "date": c["date"], "source": SYNTHETIC,
            "certification": {"certified_by": certifier, "certified_at": f"{c['date']}T23:00:00Z",
                              "source": SYNTHETIC, "effective": c["date"],
                              "rule_interpretation": None, "corrections": []}}
    write(path, results)


def prepare(target: Path) -> None:
    copy_checkout(target)
    season_id = read(target / "seasons" / "index.json")["active"]
    season = read(target / "seasons" / season_id / "season.json")
    prices_path = target / "seasons" / season_id / "prices.json"
    if prices_path.exists() and (target / "seasons" / season_id / "picks.json").exists():
        ends = month_ends(dt.date.today(), 12)
        sent_emails(target, season, move_prices(prices_path), ends[:3])
        certified_results(target, season)
        run(target, sys.executable, "scripts/build.py")
        sunday = dt.date.today() + dt.timedelta(days=6 - dt.date.today().weekday())
        for week in range(1, 9):
            run(target, sys.executable, "scripts/weekly_snapshot.py", "--season", season_id,
                "--period-date", str(sunday + dt.timedelta(weeks=week)))
        for day in ends:
            run(target, sys.executable, "scripts/monthly_backup.py", "--period", f"{day:%Y-%m}", "--force")
    else:
        print(f"{season_id} has no revealed picks or prices yet; rehearsing with the current data")
    run(target, sys.executable, "scripts/build.py")
    commit(target, "Synthetic later data")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--prepare", type=Path, metavar="DIR", help="write the copy to this new directory and stop")
    args = ap.parse_args()
    if args.prepare:
        args.prepare.mkdir(parents=True)
        prepare(args.prepare)
        print(f"prepared {args.prepare}")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        prepare(Path(tmp))
        code = subprocess.run(["bash", "scripts/release-checks.sh"], cwd=tmp).returncode
    if code:
        print("\nThe release checks failed on later data. If they pass on the checkout itself, a test above "
              "depends on live data (prices, sent emails, archives, results) or on today's date: "
              "give it a fixture.", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
