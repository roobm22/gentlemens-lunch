"""Automatic season update emails: schedule, content, optional commentary, preview and send.

    python scripts/email_updates.py schedule [--season GL27]
    python scripts/email_updates.py draft --date 2026-12-31 [--kind monthly] [--data PATH|URL] [--no-commentary]
    python scripts/email_updates.py run preview|send [--date YYYY-MM-DD] [--dry-run]

The schedule (docs/email-updates.md): the picks email the day after the reveal, one update on the
last day of every month, then the final stretch (two weeks, one week, three days and one day
before settlement; fewer when the leader is basically a lock, one more when it's tight), and the
final results once every category is final.

`run preview` (morning) emails a due update to the preview list only and records it in
updates/<season>/. `run send` (evening) sends exactly the previewed text to the family, unless an
open GitHub issue carries the `hold-update` label. Facts come from the published site data, so
the email matches the website. Commentary is optional: Claude writes a few lines only when the
facts hold a real storyline (uncontested points, a whiff, a lead change, a lone pick about to
pay off, a tight race), and any line that cites a number not in the facts is dropped.

No addresses live in this repository: recipients, the preview list and the reply-to address come
from GitHub secrets, and nothing here prints them.
"""
from __future__ import annotations

import argparse
import calendar
import html
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPDATES = ROOT / "updates"
SITE_URL = "https://molinagentlemen.us/"
SENDER = "Gentlemen’s Lunch <commissioner@molinagentlemen.us>"  # same as worker/src/invitation-email.mjs
MODEL = "claude-opus-5-5"
HOLD_LABEL = "hold-update"
DEFAULTS = {"lock_margin": 8, "tight_margin": 3, "skip": [], "extra": [], "confirmed": None}

SUBJECTS = {
    "picks": "The Picks Are In",
    "monthly": "{month} Update",
    "two_weeks": "Two Weeks to Go",
    "one_week": "One Week to Go",
    "three_days": "Three Days to Go",
    "tight": "Down to the Wire",
    "eve": "It All Settles Tomorrow",
    "final": "{season} Final Results",
}
STRETCH = {"two_weeks": 14, "one_week": 7, "three_days": 3, "tight": 2, "eve": 1}
LOCK_SKIPS = {"two_weeks", "three_days", "tight", "eve"}  # a lock keeps one_week and final
INTROS = {
    "picks": "The picks are in and posted on the site.",
    "monthly": "Here's where things stand.",
    "two_weeks": "Two weeks until everything settles.",
    "one_week": "One week to go.",
    "three_days": "Three days left.",
    "tight": "It's close. Here's where things stand.",
    "eve": "It all settles tomorrow at the 4:00 pm ET close.",
    "final": "The books are closed.",
}


# ---------- data ----------

def active_season() -> str:
    return json.loads((ROOT / "seasons" / "index.json").read_text(encoding="utf-8"))["active"]


def _read_json(source: str) -> dict:
    if re.match(r"https?://", source):
        req = urllib.request.Request(source, headers={"User-Agent": "gl-email-updates", "Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    return json.loads(Path(source).read_text(encoding="utf-8"))


def load_data(season: str, source: str | None = None, now: datetime | None = None) -> dict:
    """The site's season data, with standings_projected set to what the site's Projected column
    shows: the projections file (market odds, today's values, 50/50 coin flip) while it is ranked
    and unexpired, else the site's fallback projection, else the as-if-today numbers."""
    source = source or f"{SITE_URL}data/{season}.json"
    data = _read_json(source)
    return with_site_projection(data, source, now)


def with_site_projection(data: dict, source: str, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    players = {r["player"] for r in data.get("standings_projected") or []}
    rows, label = None, "as_if_today"
    rel = data.get("projections_file")
    if rel and data.get("season", {}).get("status") != "final":
        name = rel.rsplit("/", 1)[-1]  # the projections file sits beside the season data file
        target = (source.rsplit("/", 1)[0] + "/" + name if re.match(r"https?://", source)
                  else str(Path(source).with_name(name)))
        try:
            proj = _read_json(target)
            expires = proj.get("expires_after")
            fresh = not expires or datetime.fromisoformat(expires.replace("Z", "+00:00")) > now
            if proj.get("ranked") and fresh:
                rows, label = proj.get("players"), "site_projection"
        except (OSError, ValueError, urllib.error.URLError) as exc:
            print(f"WARNING projections file unavailable ({exc}); using the fallback", file=sys.stderr)
    if not rows and (data.get("projection_fallback") or {}).get("players"):
        rows, label = data["projection_fallback"]["players"], "site_fallback"
    if rows and {r.get("player") for r in rows} == players:
        data = {**data, "standings_projected": [{"player": r["player"], "points": r["projected_rounded"]}
                                                for r in rows]}
    else:
        label = "as_if_today"
    data["projection_source"] = label
    return data


def config(season: str) -> dict:
    path = UPDATES / season / "config.json"
    cfg = dict(DEFAULTS)
    if path.exists():
        cfg.update(json.loads(path.read_text(encoding="utf-8")))
    return cfg


def records(season: str) -> list[dict]:
    folder = UPDATES / season
    return sorted((json.loads(p.read_text(encoding="utf-8")) for p in folder.glob("20*.json")),
                  key=lambda r: (r["date"], r["kind"])) if folder.exists() else []


def record_path(season: str, rec: dict) -> Path:
    return UPDATES / season / f"{rec['date']}-{rec['kind']}.json"


def save(season: str, rec: dict) -> None:
    path = record_path(season, rec)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def top(c: dict) -> int:
    pts = c.get("points") or 0
    return max(pts) if isinstance(pts, list) else int(pts)


def d(value: str) -> date:
    return date.fromisoformat(str(value)[:10])


# ---------- schedule ----------

def planned(season: dict, cfg: dict) -> list[dict]:
    """Every possible update date; conditional kinds are decided on the day (see due())."""
    settle = d(season["settlement_date"])
    opened = season.get("reveals_at") or season.get("picks_close")
    reveal = d(opened) if opened else settle - timedelta(days=350)
    plan = [{"date": reveal + timedelta(days=1), "kind": "picks"}]
    stretch = {k: settle - timedelta(days=n) for k, n in STRETCH.items()}
    first_stretch = min(stretch.values())
    y, m = reveal.year, reveal.month
    while True:
        last = date(y, m, calendar.monthrange(y, m)[1])
        if last >= first_stretch - timedelta(days=5):
            break
        if last > reveal + timedelta(days=5):
            plan.append({"date": last, "kind": "monthly"})
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    plan += [{"date": day, "kind": kind} for kind, day in stretch.items()]
    plan.append({"date": settle + timedelta(days=1), "kind": "final"})
    plan += [{"date": d(e["date"]), "kind": e["kind"]} for e in cfg.get("extra", [])]
    skip = {str(s) for s in cfg.get("skip", [])}
    return sorted((p for p in plan if str(p["date"]) not in skip), key=lambda p: p["date"])


def race(data: dict, cfg: dict) -> dict:
    """Projected lead, and whether the leader is basically a lock or it's tight."""
    proj = sorted(data["standings_projected"], key=lambda r: -r["points"])
    cur = {r["player"]: r["points"] for r in data["standings_current"]}
    open_max = sum(top(c) for c in data["categories"] if c["status"] != "final")
    leader, second = proj[0], proj[1]
    gap = leader["points"] - second["points"]
    best_current = max(cur.values())
    leaders = [p for p in cur if cur[p] == best_current]
    clinched = (best_current > 0 and len(leaders) == 1
                and all(best_current > cur[p] + open_max for p in cur if p not in leaders))
    return {"leader": leader["player"], "second": second["player"], "gap": gap,
            "lock": clinched or gap >= cfg["lock_margin"], "tight": gap <= cfg["tight_margin"]}


def due(today: date, data: dict, cfg: dict, done: list[dict]) -> dict | None:
    """The update to preview today, if any. A missed preview is caught up for a day or two, unless a newer one is due."""
    season = data["season"]
    sent = {(r["date"], r["kind"]) for r in done}
    finals = [r for r in done if r["kind"] == "final"]
    r = race(data, cfg)
    for p in reversed(planned(season, cfg)):  # the newest due update wins over a missed older one
        kind, day = p["kind"], p["date"]
        if (str(day), kind) in sent:
            continue
        if kind == "final":
            settled = all(c["status"] == "final" for c in data["categories"])
            if settled and not finals and day <= today <= day + timedelta(days=14):
                return {"date": str(today), "kind": "final"}
            continue
        catch_up = 2 if kind in ("monthly", "picks") else 1
        if not (day <= today <= day + timedelta(days=catch_up)):
            continue
        if kind == "picks" and season.get("status") not in ("revealed", "active", "live"):
            continue
        if kind in LOCK_SKIPS and r["lock"]:
            continue
        if kind == "tight" and not r["tight"]:
            continue
        return {"date": str(day), "kind": kind}
    return None


# ---------- facts ----------

def names(data: dict) -> dict:
    return {p["id"]: p["name"] for p in data["players"]}


def nice(day: date | str) -> str:
    day = d(day)
    return f"{calendar.month_abbr[day.month]} {day.day}"


def result_text(c: dict) -> str:
    res = c.get("result") or {}
    if c["type"] == "winner_runnerup":
        ru = res.get("runner_up")
        ru = " / ".join(ru) if isinstance(ru, list) else ru
        return f"{res.get('winner')} won" + (f", {ru} runner-up" if ru else "")
    if "value" in res:
        v = res["value"]
        return f"settled at {v:,.2f}" if isinstance(v, (int, float)) else f"settled at {v}"
    if "answer" in res:
        return str(res["answer"])
    if "order" in res:
        return "final order: " + " > ".join(res["order"])
    return "final"


def grouped_picks(c: dict, who: dict) -> list[tuple[str, list[str]]]:
    groups: dict[str, list[str]] = {}
    for pid, pick in (c.get("picks") or {}).items():
        if pick in (None, ""):
            continue
        key = " > ".join(pick) if isinstance(pick, list) else str(pick)
        groups.setdefault(key, []).append(who.get(pid, pid))
    return sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))


def change(c: dict) -> float | None:
    m = c.get("market") or {}
    start, latest = m.get("start"), m.get("latest")
    if isinstance(start, (int, float)) and isinstance(latest, (int, float)) and start:
        return (latest / start - 1) * 100
    return None


def build_facts(data: dict, kind: str, today: date, last: dict | None, next_day: date | None) -> dict:
    who = names(data)
    season = data["season"]
    settle = d(season["settlement_date"])
    cats = data["categories"]
    before = set((last or {}).get("facts", {}).get("settled_ids", []))
    settled, whiffs, uncontested = [], [], []
    for c in cats:
        if c["status"] != "final" or c["id"] in before:
            continue
        pts = {p: v for p, v in c["points_awarded"].items() if v}
        best_pts = top(c)
        winners = [p for p, v in pts.items() if v == best_pts]
        entry = {"id": c["id"], "name": c["name"], "result": result_text(c),
                 "points": [[who[p], v] for p, v in sorted(pts.items(), key=lambda kv: -kv[1])]}
        settled.append(entry)
        if not pts:
            whiffs.append(c["name"])
        elif len(winners) == 1 and c["type"] in ("winner_runnerup", "exact") and best_pts >= 3:
            uncontested.append({"player": who[winners[0]], "category": c["name"], "points": best_pts})
    horizon = max(today + timedelta(days=35), (next_day or today) + timedelta(days=7))
    upcoming, lone = [], []
    for c in sorted(cats, key=lambda c: c["date"]):
        day = d(c["date"])
        if c["status"] == "final" or day == settle or not (today < day <= horizon):
            continue
        groups = grouped_picks(c, who)
        upcoming.append({"date": nice(day), "name": c["name"], "picks": groups})
        lone += [{"player": ppl[0], "pick": pick, "category": c["name"], "date": nice(day)}
                 for pick, ppl in groups if len(ppl) == 1 and (day - today).days <= 21]
    waiting = [c["name"] for c in cats if c["status"] != "final" and d(c["date"]) <= today]
    year_end = [c for c in cats if c["status"] != "final" and d(c["date"]) == settle]
    markets = []
    for c in year_end:
        pts = c["points_awarded"]
        best = max(pts.values() or [0])
        markets.append({"name": c["name"], "today": (data.get("today") or {}).get(c["id"]),
                        "change": None if change(c) is None else round(change(c), 1),
                        "leading": [who[p] for p, v in pts.items() if best and v == best]})
    cur = {r["player"]: r["points"] for r in data["standings_current"]}
    prev = {r["player"]: r["points"] for r in (last or {}).get("facts", {}).get("standings_projected_raw", [])}
    standings = [{"name": who[r["player"]], "current": cur.get(r["player"], 0), "projected": r["points"],
                  "move": (r["points"] - prev[r["player"]]) if r["player"] in prev else None}
                 for r in sorted(data["standings_projected"], key=lambda r: (-r["points"], who[r["player"]]))]
    r = race(data, DEFAULTS | {"lock_margin": 10**9, "tight_margin": -1})
    prev_leader = (last or {}).get("facts", {}).get("projected_leader")
    picks_notes = []
    if kind == "picks":
        for c in cats:
            groups = grouped_picks(c, who)
            if len(groups) == 1 and len(groups[0][1]) == len(who):
                picks_notes.append(f"Everyone picked {groups[0][0]} for {c['name']}")
            picks_notes += [f"Only {ppl[0]} picked {pick} for {c['name']}" for pick, ppl in groups
                            if len(ppl) == 1 and c["type"] in ("winner_runnerup", "exact")]
    return {
        "season": season["id"], "kind": kind, "date": str(today), "settles": str(settle),
        "days_to_settle": (settle - today).days,
        "settled": settled, "whiffs": whiffs, "uncontested": uncontested, "waiting": waiting,
        "upcoming": upcoming, "lone_picks": lone, "markets": markets,
        "markets_since": data.get("prices_start_date"), "standings": standings,
        "projected_leader": who[r["leader"]], "previous_leader": prev_leader,
        "leader_gap": r["gap"], "second": who[r["second"]], "picks_notes": picks_notes[:12],
        "settled_ids": sorted(before | {c["id"] for c in cats if c["status"] == "final"}),
        "standings_projected_raw": data["standings_projected"],
        "champion": champion_line(data) if kind == "final" else None,
    }


def champion_line(data: dict) -> str:
    who = names(data)
    pts = {r["player"]: r["points"] for r in data["standings_current"]}
    champs = [who[c] for c in data.get("champions") or []]
    tb = data.get("tiebreak") or {}
    if tb.get("holder") and len(tb.get("tied", [])) > 1:
        others = [who[p] for p in tb["tied"] if p != tb["holder"]]
        how = {"defending_champion": "as the defending champion",
               "most_first_places": "on the most first-place finishes",
               "coin_flip": "on the coin flip"}.get(tb.get("rule"), "on the tiebreak")
        split = " and split the pot" if data["season"].get("tiebreak", "split_pot") == "split_pot" else ""
        return (f"{who[tb['holder']]} and {', '.join(others)} tied at {tb['points']}{split}; "
                f"{who[tb['holder']]} takes the burgundy jacket {how}.")
    if len(champs) == 1:
        return f"Your champion: {champs[0]}, with {pts[data['champions'][0]]} points."
    return f"{' and '.join(champs)} are tied for first; a coin flip at the lunch decides the burgundy jacket."


def storylines(f: dict) -> list[str]:
    lines = [f"Uncontested: {u['player']} was the only one to pick the winner of {u['category']} ({u['points']} pts)"
             for u in f["uncontested"]]
    lines += [f"Whiff: nobody scored on {w}" for w in f["whiffs"]]
    if f["previous_leader"] and f["previous_leader"] != f["projected_leader"]:
        lines.append(f"Lead change: {f['projected_leader']} now leads the projection (was {f['previous_leader']})")
    lines += [f"Lone pick: only {x['player']} has {x['pick']} for {x['category']} ({x['date']})"
              for x in f["lone_picks"][:3]]
    if f["kind"] in STRETCH and f["leader_gap"] <= 3:
        lines.append(f"Tight race: {f['projected_leader']} leads {f['second']} by {f['leader_gap']} projected points")
    lines += [f"Big move: {m['name']} {m['change']:+.1f}% since picks" for m in f["markets"]
              if m["change"] is not None and abs(m["change"]) >= 25]
    if f["kind"] == "picks":
        lines += f["picks_notes"][:6]
    return lines


# ---------- commentary ----------

STYLE = """You write a few lines of commentary for the Gentlemen's Lunch, a Molina family prediction
pool, in the commissioner Robert's voice. His voice: casual, dry, a little ribbing, never mean.
He likes short asides in parentheses ("(traitor)" for someone who picked a rival team, "whomp
whomp" when everyone misses, "don't want to hear it"), points out uncontested points and who
everyone whiffed on, and lays out comeback scenarios when the race is close. Very occasionally a
Spanish dicho such as "Mas sabe el diablo por viejo que por diablo".

Rules:
- Use only the facts and storylines given. Never invent a result, number, pick or person.
- Write 1 to 3 sentences of plain text: no greeting, no sign-off, no lists, no markdown, no emoji.
- Use first names exactly as given.
- Only write if a storyline is genuinely worth a line. If nothing is, reply with exactly: NONE"""


def commentary_ok(text: str, f: dict) -> bool:
    if not text or len(text) > 700 or re.search(r"https?://|@|\n\s*[-*]", text):
        return False
    number = re.compile(r"\d[\d,.]*\d|\d")
    known = {n.replace(",", "") for n in number.findall(json.dumps(f, ensure_ascii=False))}
    return all(n.replace(",", "").rstrip(".") in known for n in number.findall(text))


def write_commentary(f: dict, lines: list[str]) -> str | None:
    if not lines or not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    import anthropic  # only the workflow installs it; release checks never call the API

    facts = {k: v for k, v in f.items() if k not in ("settled_ids", "standings_projected_raw")}
    prompt = ("Storylines:\n" + "\n".join(f"- {s}" for s in lines) +
              "\n\nFacts (JSON):\n" + json.dumps(facts, ensure_ascii=False))
    try:
        resp = anthropic.Anthropic().beta.messages.create(
            model=MODEL, max_tokens=4000, system=STYLE, output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            messages=[{"role": "user", "content": prompt}])
    except (anthropic.APIStatusError, anthropic.APIConnectionError, TypeError) as exc:
        print(f"commentary skipped: {type(exc).__name__}", file=sys.stderr)
        return None
    if resp.stop_reason != "end_turn":
        return None
    text = " ".join(b.text for b in resp.content if b.type == "text").strip()
    if text.upper().startswith("NONE") or not commentary_ok(text, f):
        return None
    return text


# ---------- rendering ----------

def subject(f: dict) -> str:
    month = calendar.month_name[d(f["date"]).month]
    return "Gents Lunch — " + SUBJECTS[f["kind"]].format(month=month, season=f["season"])


def sections(f: dict) -> list[tuple[str, list[str]]]:
    out = []
    if f["kind"] == "picks" and f["picks_notes"]:
        out.append(("A few things that jump out", f["picks_notes"]))
    if f["settled"]:
        out.append(("Settled since the last update", [
            f"{s['name']}: {s['result']}. " +
            (", ".join(f"{n} {p}" for n, p in s["points"]) if s["points"] else "Nobody scored.")
            for s in f["settled"]]))
    elif f["kind"] not in ("picks", "final"):
        out.append(("Settled since the last update", ["Nothing new."]))
    if f["waiting"] and f["kind"] != "final":
        out.append(("Waiting on the official result", f["waiting"]))
    if f["upcoming"] and f["kind"] not in ("final",):
        out.append(("Coming up", [
            f"{u['date']} · {u['name']}: " + "; ".join(f"{pick} ({', '.join(ppl)})" for pick, ppl in u["picks"])
            for u in f["upcoming"]]))
    if f["markets"] and f["kind"] != "picks":
        since = f" (change since {nice(f['markets_since'])})" if f["markets_since"] else ""
        out.append(("Markets and year-end questions" + since, [
            f"{m['name']}: {m['today'] or '—'}" +
            (f" ({m['change']:+.1f}%)" if m["change"] is not None else "") +
            (f" · leading: {', '.join(m['leading'])}" if m["leading"] and len(m["leading"]) < 4 else "")
            for m in f["markets"]]))
    return out


def standings_rows(f: dict) -> list[str]:
    final = f["kind"] == "final"
    return [f"{s['name']}: {s['current']}" if final else
            f"{s['name']}: {s['current']} now, {s['projected']} projected" +
            (f" ({s['move']:+d})" if s["move"] else "")
            for s in f["standings"]]


def render(f: dict, commentary: str | None) -> tuple[str, str, str]:
    intro = INTROS[f["kind"]]
    link = f"Standings, picks and odds: {SITE_URL}"
    head = "Final standings" if f["kind"] == "final" else "Standings (current points, then projected)"
    if f.get("champion"):
        intro = f"{intro} {f['champion']}"
    text = ["Gentlemen,", "", intro, link, ""]
    if commentary:
        text += [commentary, ""]
    for title, rows in sections(f) + [(head, standings_rows(f))]:
        text += [title.upper()] + [f"- {r}" for r in rows] + [""]
    text += [link, "", "— Robert", "",
             "(Sent automatically from the Gentlemen's Lunch site. Replies go to Robert.)"]
    e = html.escape
    a = f'<a href="{SITE_URL}">{SITE_URL.rstrip("/").split("//")[1]}</a>'
    parts = [f"<p>Gentlemen,</p><p>{e(intro)}<br>Standings, picks and odds: {a}</p>"]
    if commentary:
        parts.append(f"<p>{e(commentary)}</p>")
    for title, rows in sections(f) + [(head, standings_rows(f))]:
        parts.append(f"<p><b>{e(title)}</b></p><ul>" + "".join(f"<li>{e(r)}</li>" for r in rows) + "</ul>")
    parts.append(f"<p>{a}</p><p>— Robert</p><p style=\"color:#777;font-size:12px\">"
                 "Sent automatically from the Gentlemen's Lunch site. Replies go to Robert.</p>")
    body = "<div style=\"font-family:Georgia,serif;font-size:15px;line-height:1.45\">" + "".join(parts) + "</div>"
    return subject(f), "\n".join(text).rstrip() + "\n", body


def compose(data: dict, kind: str, today: date, season: str, with_commentary: bool = True) -> dict:
    done = [r for r in records(season) if r.get("status") == "sent"]
    last = done[-1] if done else None
    upcoming = [p["date"] for p in planned(data["season"], config(season)) if p["date"] > today]
    f = build_facts(data, kind, today, last, upcoming[0] if upcoming else None)
    lines = storylines(f)
    comment = write_commentary(f, lines) if with_commentary else None
    subj, text, body = render(f, comment)
    keep = {k: f[k] for k in ("settled_ids", "standings_projected_raw", "projected_leader", "leader_gap")}
    return {"season": season, "date": str(today), "kind": kind, "subject": subj, "text": text,
            "html": body, "commentary": comment, "storylines": lines, "facts": keep}


# ---------- sending ----------

def mailboxes(var: str) -> list[str]:
    raw = json.loads(os.environ[var])
    return [f"{x['name']} <{x['email']}>" if isinstance(x, dict) else str(x) for x in raw]


def send_email(to: list[str], subj: str, text: str, body: str, key: str) -> str:
    payload = {"from": SENDER, "to": to, "subject": subj, "text": text, "html": body}
    if os.environ.get("EMAIL_REPLY_TO"):
        payload["reply_to"] = mailboxes("EMAIL_REPLY_TO")
    req = urllib.request.Request(
        "https://api.resend.com/emails", data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Authorization": f"Bearer {os.environ['EMAIL_RESEND_API_KEY']}",
                 "Content-Type": "application/json", "Idempotency-Key": key,
                 "User-Agent": "gl-email-updates"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8")).get("id", "")


def held() -> bool:
    out = subprocess.run(["gh", "issue", "list", "--label", HOLD_LABEL, "--state", "open", "--json", "number"],
                         capture_output=True, text=True, check=True)
    return bool(json.loads(out.stdout or "[]"))


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(phase: str, today: date, season: str, dry: bool, source: str | None) -> int:
    cfg = config(season)
    if phase == "preview":
        data = load_data(season, source)
        item = due(today, data, cfg, records(season))
        if not item:
            print(f"{today}: no update due")
            return 0
        rec = compose(data, item["kind"], d(item["date"]) if item["kind"] != "final" else today, season)
        rec["date"], rec["status"] = item["date"], "previewed"
        hold_link = (f"https://github.com/roobm22/gentlemens-lunch/issues/new?labels={HOLD_LABEL}"
                     f"&title=Hold+the+{rec['date']}+update")
        note = ("PREVIEW — this goes to the family at about 6 pm ET today"
                + ("" if cfg.get("confirmed") else " (not yet: the season's email schedule isn't confirmed)")
                + f". To stop it, open this link and submit the issue: {hold_link}\n\n")
        print(f"{rec['date']} {rec['kind']}: {rec['subject']} | commentary: {'yes' if rec['commentary'] else 'no'}")
        if dry:
            print(rec["text"])
            return 0
        rec["preview_id"] = send_email(mailboxes("EMAIL_PREVIEW_TO"), "[Preview] " + rec["subject"],
                                       note + rec["text"],
                                       f"<p><b>{html.escape(note.strip())}</b></p>" + rec["html"],
                                       f"gl-update/{season}/{rec['date']}-{rec['kind']}/preview")
        rec["previewed_at"] = now()
        save(season, rec)
        return 0
    sendable = ("previewed", "held") if os.environ.get("MANUAL_RUN") == "true" else ("previewed",)
    pending = [r for r in records(season) if r.get("status") in sendable
               and d(r["date"]) <= today <= d(r["date"]) + timedelta(days=2)]
    if not pending:
        print(f"{today}: nothing previewed to send")
        return 0
    rec = pending[-1]
    if not cfg.get("confirmed"):
        print("schedule not confirmed for this season; preview only")
        return 0
    if os.environ.get("EMAIL_UPDATES_SEND") != "true":
        print("family sending is off (EMAIL_UPDATES_SEND); preview only")
        return 0
    if held():
        rec["status"], rec["held_at"] = "held", now()
        print(f"{rec['date']} {rec['kind']}: held")
        if not dry:
            save(season, rec)
        return 0
    if dry:
        print(f"would send {rec['date']} {rec['kind']}: {rec['subject']}")
        return 0
    rec["send_id"] = send_email(mailboxes("EMAIL_RECIPIENTS"), rec["subject"], rec["text"], rec["html"],
                                f"gl-update/{season}/{rec['date']}-{rec['kind']}/send")
    rec["status"], rec["sent_at"] = "sent", now()
    save(season, rec)
    print(f"{rec['date']} {rec['kind']}: sent")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=["schedule", "draft", "run"])
    ap.add_argument("phase", nargs="?", choices=["preview", "send"])
    ap.add_argument("--season")
    ap.add_argument("--date", help="today, YYYY-MM-DD (default: today in Eastern time)")
    ap.add_argument("--kind")
    ap.add_argument("--data", help="site data file or URL (default: the live site)")
    ap.add_argument("--no-commentary", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    season = args.season or active_season()
    eastern = datetime.now(timezone.utc) - timedelta(hours=5)
    today = d(args.date) if args.date else eastern.date()
    if args.command == "schedule":
        data = load_data(season, args.data)
        cfg = config(season)
        for p in planned(data["season"], cfg):
            cond = {"picks": "after the reveal", "final": "once every category is final",
                    "tight": "only if the top two are within "
                             f"{cfg['tight_margin']} projected points"}.get(p["kind"], "")
            if p["kind"] in LOCK_SKIPS - {"tight"}:
                cond = f"skipped if the leader is up {cfg['lock_margin']}+ projected points"
            print(f"{p['date']}  {p['date'].strftime('%a')}  {p['kind']:<10} {cond}")
        print(f"confirmed: {cfg.get('confirmed') or 'not yet'}")
        return 0
    if args.command == "draft":
        data = load_data(season, args.data)
        kind = args.kind or (due(today, data, config(season), []) or {}).get("kind") or "monthly"
        rec = compose(data, kind, today, season, with_commentary=not args.no_commentary)
        print(rec["subject"], "", rec["text"], sep="\n")
        if rec["storylines"]:
            print("storylines:", *rec["storylines"], sep="\n  ")
        return 0
    if not args.phase:
        ap.error("run needs preview or send")
    return run(args.phase, today, season, args.dry_run, args.data)


if __name__ == "__main__":
    sys.exit(main())
