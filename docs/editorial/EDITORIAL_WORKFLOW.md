# Editorial workflow

Every article goes through five stages: research, planning, writing, an independent copy edit and an independent fact check. The stages apply to people and agents alike; agents start from the [`gl-editorial` skill](../../.agents/skills/gl-editorial/SKILL.md).

The writer may be an agent. The copy editor and the fact checker must not be the writer. For agents, that means a fresh session or subagent that receives the draft, this folder and the records, but not the writer’s notes or reasoning. A different tool (for example Codex reviewing a Claude draft) or a person also qualifies.

## Where the work lives

Keep every working file in `drafts/` at the repository root, which Git ignores. A draft can contain unverified claims and unflattering lines, and it has not been approved, so it never goes in a commit, a pull request, a log or a deployment.

```text
drafts/<season>/<yyyy-mm>-<piece>/
  research.md     stage 1
  plan.md         stage 2
  draft.md        stage 3 (revised in place)
  copyedit.md     stage 4 notes
  factcheck.md    stage 5 claims ledger
  final.md        the approved text
```

For example, `drafts/GL27/2027-02-recap/`. This system does not create a public archive of articles. Committing a published article to the repository would need a maintainer decision.

## Sources of truth

Facts come from these records, on an up-to-date `main` (run `git pull` and, if inputs changed, `python scripts/build.py`).

| Question | Authoritative record |
| --- | --- |
| Is the season revealed? | `season.status` in `site/data/<ID>.json`: only `revealed` or `final` seasons have publishable picks |
| What did each contestant pick? | `categories[].picks` in `site/data/<ID>.json`, which is what the public site shows |
| Questions, points, dates, settlement wording | `seasons/<ID>/season.json` (event dates are estimates until `event.date_status` is `confirmed`) |
| Results | `seasons/<ID>/results.json` and `categories[].status` in the site JSON. Only `final` is settled; from GL27 on, a final result must be [certified](../candidate-results.md) |
| Standings | `standings_current` (final categories only) and `standings_projected` (also counts interim awards such as live market prices) in `site/data/<ID>.json` |
| Prices | `today`, `prices_as_of` and `site/data/prices-<ID>.json`; always state the as-of date |
| Champions | [`history.json`](../../history.json) |
| Earlier seasons | `site/data/GL17.json` to `GL26.json`, [`archive/historical-data/`](../../archive/historical-data/), [`archive/final-snapshots/`](../../archive/final-snapshots/), [historical reconciliation](../archive/historical-archive-reconciliation.md) |
| Rulings and rule interpretations | [the 2026 record](../scoring-and-rules.md#the-2026-record), [open rule interpretations](../open-rule-interpretations.md), `notes` in `season.json` |
| Names | [`players.json`](../../players.json) |

Real-world facts the records do not hold (a team’s injury, a Fed meeting date) may come from a reputable public source. Record the URL and the date you read it in the ledger. Outside sources never decide what the competition has scored.

**Off limits, always:** anything under `private/`, `private-exports/` or `Old Example Files/`; D1 or Worker data; response exports; email archives and contact lists; Robert’s unapproved writing; submission status or picks for a season that has not been revealed; and raw market-implied probabilities, which are not published. Expected points and the Projected column have been [published on the site](../expected-points.md) since 2026-12-09: quote them only as the site shows them, labelled projected and dated, never as official. If a fact is only available from one of these, it does not go in the article.

## Stage 1: Research

Goal: know the competition well enough to find the story. Write `research.md`, with the source of every number next to it.

Collect at least:

- current and projected standings, and how each changed since the previous piece;
- which questions settled since the previous piece, who scored and who missed;
- the next events and dates, and who gains or loses depending on the result;
- pick distributions: consensus picks, lone picks, splits, unusual numbers on closest-guess questions;
- relevant history: past champions, margins, streaks, how earlier seasons looked at the same point.

This prints the basics for a revealed season:

```sh
python3 - GL27 <<'EOF'
import json, sys
from collections import Counter
season = sys.argv[1]
d = json.load(open(f"site/data/{season}.json"))
assert d["season"]["status"] in ("revealed", "final"), "picks not public: stop"
names = {p["id"]: p["name"] for p in d["players"]}
for key in ("standings_current", "standings_projected"):
    print(key, ", ".join(f'{names[r["player"]]} {r["points"]}' for r in d[key]))
for c in d["categories"]:
    picks = Counter(str(v) for v in c["picks"].values() if v is not None)
    print(f'\n{c["name"]} [{c["status"]}, {c["date"]}]')
    for pick, n in picks.most_common():
        who = [names[p] for p, v in c["picks"].items() if str(v) == pick]
        print(f"  {n} x {pick}: {', '.join(who)}")
EOF
```

Interpretation is the work, not the printout. Look for what surprised you.

## Stage 2: Planning and story selection

Goal: decide what the piece is about before writing it. Write `plan.md`, under a page:

- **Lead story:** one sentence. If it could describe any season, it is not the lead.
- **Two to four supporting stories,** each with the facts that carry it.
- **Balance check:** how much space each contestant and each question group gets. Fix any lopsidedness the results do not justify.
- **What is deliberately left out.** Most picks and most questions should be on this list.
- **Opening and ending ideas.**
- **Sensitive items:** anything that touches a person rather than a pick, and any fact you are unsure of.

Good stories usually involve tension or contrast: a lone pick that would swing the standings, a leader whose lead rests on interim points, a question the whole table got wrong, a contestant repeating a pattern from earlier seasons, a market that moved a long way since picks locked. A story that is only “everyone picked the same thing” needs a reason to matter.

## Stage 3: Writing

Goal: a complete draft in `draft.md` that follows the [style guide](STYLE_GUIDE.md), checked against [writing patterns](WRITING_PATTERNS.md) and the [commissioner’s voice](examples/commissioner-voice.md).

- Write from the plan. If a better story appears while writing, update the plan.
- Use only facts from `research.md`. A new fact goes into research first, with its source.
- Say “current” or “projected” whenever standings appear.
- Read the draft aloud, or as close to aloud as an agent gets: check sentence lengths, repeated words and the first and last lines.
- Mark anything uncertain with `[CHECK: …]` rather than guessing.

## Stage 4: Independent copy edit

Goal: make it read better without changing what it claims. The copy editor gets `draft.md`, this folder and nothing from the writer’s notes.

Check, in this order:

1. Does the opening earn the second sentence? Does the ending land, then stop?
2. Is there one clear story, or a list of everything? Is coverage even across contestants and questions, or does one pick or person dominate without a reason in the results?
3. The avoid list in the [style guide](STYLE_GUIDE.md#what-to-avoid): dashes, formulaic contrasts, forced threes, stock words, transitions, adjectives, manufactured excitement, explained jokes, excess formatting.
4. Rhythm: sentence and paragraph length, repeated words and sentence shapes.
5. Tone: every jab aimed at a pick or a result, nothing that only the writer would find funny, no invented motives or anecdotes.
6. Length against the style guide.

Record changes and reasons in `copyedit.md`, then edit `draft.md`. Do not add facts. If a sentence needs a fact to work, flag it for the writer. Do not sand off the voice: a jab, a fragment or an opinion that works stays.

## Stage 5: Independent fact check

Goal: every checkable claim matches the records. The fact checker gets the copy-edited draft and the records, and works from the records, not from `research.md`.

Build `factcheck.md` as a ledger with one row per claim:

| # | Claim as written | Record and field | Record says | Verdict |
| --- | --- | --- | --- | --- |
| 1 | “Bob won GL25 and GL26” | `history.json`, GL25 and GL26 `champions` | `bob`, `bob` | Verified |

Every claim gets a row:

- every number: points, margins, ranks, counts, prices, dates, distances;
- every pick attributed to a contestant, and every count of picks (“six of nine”);
- every result and its status (final, interim, certified);
- every historical reference, including superlatives and firsts (“nobody has ever”), which need the full record checked, not a sample;
- every statement about a rule or ruling;
- every outside fact, with URL and access date.

Verdicts are **Verified**, **Corrected** (give the corrected text) or **Cut** (no authoritative support). Also confirm that:

- the season is `revealed` or `final`, and nothing comes from an off-limits source;
- no sentence describes someone’s feelings, motives, habits, relationships or private life unless it comes from an [approved example](examples/approved-examples.md) or a public record;
- only display names appear, and no non-contestant is mentioned.

If a claim cannot be verified, it is cut or rewritten. There is no “probably right”.

## Approval and sending

After stage 5, the writer applies the corrections and saves `final.md`. A changed claim goes back through the fact check.

Robert approves and sends every piece written with this workflow himself; send nothing on his behalf. Whether to say that a piece was drafted with AI help is an open decision for Robert.

**Automatic emails are separate** (Robert, 2026-12-12). [`scripts/email_updates.py`](../email-updates.md) covers the routine messages: the “picks are in” note, month-end updates, stretch updates and the final results. They go out automatically from `commissioner@molinagentlemen.us` after a morning preview to Robert and Jack, with Reply-To Robert and Robert on the To list. They are short, signed “— Robert”, carry the site link, and open with a few lines researched and written by Claude for that email. That script has its own short voice prompt; this folder is the fuller reference. This workflow is for one-off pieces Robert sends himself: an annual preview beyond the automatic note, a midyear review, corrections and special announcements.

Corrections after sending follow the same five stages at the scale of the correction. A short, plain note is better than a clever one.

## Piece types

**Annual preview** (after the reveal). A short tour of the whole sheet: where the table agrees and splits, one line on each contestant’s picks, the history that applies this year and the first date that matters. No single pick or contestant frames the piece. Never written before the reveal.

**Monthly recap.** What settled, who moved, what is next. Short. Skip a month with nothing to say rather than padding it.

**Midyear review** (around the end of the sports calendar’s first half, typically June or July). Where everyone stands, current against projected, what remains for each contestant, and how this season compares with earlier ones at the same point.

**Championship announcement** (after settlement, once results are final and certified and the commissioner has confirmed the champion). The final standings, how it was won, the deciding questions, any tiebreak (from GL27: a points tie splits the pot, and the jacket goes to the defending champion, else the most 5-point finishes, else a coin flip at the lunch; GL26 used the defending-champion rule; [details](../scoring-and-rules.md#the-2026-record)), and the champion’s place in the Hall of Champions. Never announce a champion before that confirmation.

**Notices** (deadlines, reminders, corrections). Clarity first; the voice is optional. Operational details follow the [operations runbook](../operations-runbook.md).
