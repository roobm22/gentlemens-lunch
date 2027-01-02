"""One synthetic season, GL99, with every Phase 6 data file, in a temporary copy of the checkout.

Used by the end-to-end and recovery suites. The copy holds no GL27 data at all, its registry
covers only GL99, and only the copy turns any permission on. Every "now" is passed in or made
far enough ahead that the suites do not depend on today's date. Nothing here is real.
"""
from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import io
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _probability_fixtures import category, entry, market_id, quote, quotes, season, TEAMS  # noqa: E402
from test_market_data import Feed  # noqa: E402
from test_projection_publication import COPIED_DIRS, COPIED_FILES, REPO_ROOT, ProjectionCase  # noqa: E402
from test_sports_results import Fake, cfbd  # noqa: E402

import certification  # noqa: E402
import fetch_prices  # noqa: E402
import sources  # noqa: E402
import sports_results  # noqa: E402
from providers import Quote  # noqa: E402

UTC = dt.timezone.utc
CERTIFIER = "synthetic"
CERTIFIERS = {CERTIFIER: {"github": "synthetic-certifier"}}
# Wednesday 2027-03-03. The New York close is 21:00 UTC.
CLOSE = dt.datetime(2027, 3, 3, 21, 0, tzinfo=UTC)
AFTER_EVENT = dt.datetime(2099, 6, 2, 6, 0, tzinfo=UTC)  # three hours after the synthetic final
EVENT_DAY = "2099-06-01"
SHIELD = {"Ants": 0.30, "Bees": 0.30, "Cats": 0.30, "Dogs": 0.10}
PICKS = {
    "p1": {"cup": "Ants", "shield": "Cats", "prop": "Yes", "index": "5000"},
    "p2": {"cup": "Bees", "shield": "Ants", "prop": "No", "index": "5100"},
    "p3": {"cup": "Cats", "shield": "Bees", "prop": "No", "index": "4000"},
}
HISTORICAL = ("seasons/GL23", "seasons/GL24", "seasons/GL25", "seasons/GL26", "archive/historical-data",
              "archive/final-snapshots", "history.json")


def categories() -> list[dict]:
    return [
        category("cup", date=EVENT_DAY, choices=list(TEAMS)),
        category("shield", date=EVENT_DAY, choices=list(TEAMS)),  # only a winner market
        category("prop", "exact", 3, date=EVENT_DAY, choices=["Yes", "No"]),
        {"id": "index", "name": "Index", "question": "Synthetic index close?", "group": "Markets",
         "type": "closest", "points": [5, 3, 1], "date": EVENT_DAY, "unit": "index",
         "live": {"kind": "price", "symbol": "^GSPC"}, "settles": "Synthetic official close."},
    ]


def market_mapping(cfg: dict) -> dict:
    cats = {c["id"]: c for c in cfg["categories"]}
    return {"schema_version": 1, "season": cfg["id"], "questions": {
        "cup": entry(cats["cup"]),
        "shield": entry(cats["shield"], "winner_only", kind="SHIELD"),
        "prop": entry(cats["prop"], answers=("Yes", "No"), kind="PROP")}}


def event(cid: str, retrieval: bool = False) -> dict:
    out = {
        "season": "GL99", "category_id": cid, "official_provider": "cfp",
        "official_result_url": "https://example.test/league", "secondary_provider": None, "sport": "synthetic",
        "competition": "Synthetic League", "competition_season": "2098", "event_id": f"synthetic-{cid}",
        "format": "single_game", "timezone": "America/New_York", "expected_completion_date": EVENT_DAY,
        "expected_completion": f"{EVENT_DAY}T23:00:00-04:00", "date_status": "tentative",
        "settlement_ref": f"seasons/GL99/season.json#{cid}.settles",
        "result_source_status": "candidate_retrieval" if retrieval else "manual",
        "freshness": {"max_age": 24, "basis": "hours_after_expected_completion"}, "unresolved": [],
    }
    if retrieval:
        out["retrieval"] = [{"provider": "college_football_data", "adapter": "cfbd_title_game"}]
    return out


class Phase6Case(ProjectionCase):
    """ProjectionCase's helpers (read, write, build, check, authorize) around a fuller season."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # The real monthly backups hold GL27 too, and their number and results change all season.
        skip = shutil.ignore_patterns("__pycache__", "GL27", "GL27*", "prices-GL27.json", "monthly-backups")
        for name in COPIED_DIRS:
            shutil.copytree(REPO_ROOT / name, self.root / name, ignore=skip)
        for name in COPIED_FILES:
            shutil.copy2(REPO_ROOT / name, self.root / name)
        index = self.read("seasons/index.json")
        index["seasons"] = [s for s in index["seasons"] if s != "GL27"] + ["GL99"]
        self.write("seasons/index.json", index)
        self.write("certifiers.json", CERTIFIERS)
        # The scripts run inside the copy read its certifiers.json; so must the modules run here.
        patcher = mock.patch.object(certification, "CERTIFIERS_PATH", self.root / "certifiers.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.set_registry()
        self.disable_kalshi()
        self.set_season()

    def set_season(self, picks_data=None, **changes):
        cfg = season(categories(), **changes)
        self.write("seasons/GL99/season.json", cfg)
        self.write("seasons/GL99/market_map.json", market_mapping(cfg))
        self.write("seasons/GL99/picks.json", PICKS if picks_data is None else picks_data)

    def set_registry(self):
        registry = self.read("data_sources.json")
        registry["seasons"] = ["GL99"]
        registry["providers"]["synthetic_backup"] = {
            "name": "Synthetic backup feed", "url": "https://example.test/feed", "authentication": {"type": "none"},
            "rate_limit": "unverified", "terms_summary": "Synthetic.", "terms_url": "unverified",
            "status": "active", "label": "Synthetic Backup"}
        index = registry["instruments"]["sp500_index"]
        index["sources"] = [*index["sources"], {"provider": "synthetic_backup", "id": "SYN", "role": "backup",
                                                "unit": "index_points", "compatibility": "substitute"}]
        registry["instruments"] = {"sp500_index": index}
        registry["events"] = {"gl99_cup": event("cup", retrieval=True), "gl99_shield": event("shield"),
                              "gl99_prop": event("prop")}
        self.write("data_sources.json", registry)

    # -- the season's data, made by the real modules
    def refresh_prices(self, now: dt.datetime, primary=None, backup=None) -> dict:
        path = self.root / "seasons" / "GL99" / "prices.json"
        previous = (self.read("seasons/GL99/prices.json") if path.exists()
                    else {"start": {"date": "2027-01-04", "values": {"^GSPC": 4800.0}}})
        adapters = {"yahoo_yfinance": primary or Feed(), "synthetic_backup": backup or Feed()}
        with contextlib.redirect_stderr(io.StringIO()):  # expected WARN lines
            prices = fetch_prices.refresh_data(
                sources.load_registry(self.root / "data_sources.json"), self.read("seasons/GL99/season.json"),
                previous, now, adapters, {}, "hourly", sleep=lambda _: None)
        self.write("seasons/GL99/prices.json", prices)
        return prices

    def refresh_from_backup(self, value: float = 5000.0, now: dt.datetime | None = None) -> dict:
        """The primary fails; the registered substitute answers with the closing or session value."""
        when = CLOSE if now is None else now
        return self.refresh_prices(now or (CLOSE + dt.timedelta(minutes=5)),
                                   backup=Feed(default=Quote(value, when, "USD")))

    def check_results(self, now: dt.datetime = AFTER_EVENT) -> dict:
        """One result check with a synthetic response: Ants 31, Bees 24."""
        answer = cfbd(31, 24, season_year=2098, start=f"{EVENT_DAY}T23:00:00Z", home="Ants", away="Bees")
        with contextlib.redirect_stdout(io.StringIO()):
            sports_results.run(self.root, now, {"CFBD_API_KEY": "synthetic-key"}, Fake(answer), lambda _: None)
        return self.read("seasons/GL99/event_status.json")

    def snapshot_probabilities(self):
        now = dt.datetime.now(UTC)  # the build judges quote age by the real clock
        rows = quotes(now=now) + [quote(market_id("SHIELD", a), p, now=now) for a, p in SHIELD.items()]
        self.write("seasons/GL99/probability_snapshot.json",
                   {"season": "GL99", "quotes": [dataclasses.asdict(q) for q in rows]})

    # -- running the copy's own scripts
    def script(self, name: str, *args: str, ok: bool = True) -> subprocess.CompletedProcess:
        done = subprocess.run([sys.executable, str(self.root / "scripts" / name), *args], capture_output=True,
                              text=True, cwd=self.root, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        if ok:
            self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        else:
            self.assertNotEqual(done.returncode, 0, f"{name} was expected to refuse")
        return done

    def site(self, sid: str = "GL99") -> dict:
        return self.read(f"site/data/{sid}.json")

    def question(self, cid: str) -> dict:
        return next(c for c in self.site()["categories"] if c["id"] == cid)

    def files(self, *relative: str) -> dict[str, bytes]:
        out = {}
        for rel in relative:
            base = self.root / rel
            for path in [base] if base.is_file() else sorted(base.rglob("*")):
                if path.is_file():
                    out[path.relative_to(self.root).as_posix()] = path.read_bytes()
        return out
