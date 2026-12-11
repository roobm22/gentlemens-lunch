# Scoring and rules

How the scorer turns picks and results into points, titles and history. Unresolved GL27 settlement wording is in [open rule interpretations](open-rule-interpretations.md); how projections are estimated is in [expected points](expected-points.md); how a result becomes official is in [candidate and certified results](candidate-results.md).

## Scoring inputs

One function, `glcore.score_season_data`, scores every season for the site build, projected standings, weekly and monthly snapshots, final archives and the D1 bridge. [Scorer](../scripts/glcore.py) · [Tests](../scripts/tests/test_scoring_integrity.py)

- **Cancelled or postponed.** A result with `"status": "cancelled"` or `"postponed"`, or a category with `"cancelled": true`, awards nothing to anyone, including interim market values.
- **Units.** Closest answers are compared by the question’s unit. `rate` (GL27 `fed_rate`) is percentage points: `4.00%`, `4.00`, `4` and `4%` all mean 4.0, and full-width digits or `％` read as ASCII. `pct` keeps the GL23/GL25 fraction convention (`0.46`, and `46%` means 0.46). `date` counts days. Other units are plain numbers, as before. A curated result that does not parse, a `rate` outside 0–25 or a bare value above 0 but below 0.1 (a likely fraction; `0.05%` with the sign is accepted as percentage points), or a `pct` outside 0–1 stops the build instead of mis-scoring.
- **Matching answers.** Winner and exact answers match when they are identical after ignoring case, accents (Åberg = Aberg), spacing, full-width letters and typographic quotes or dashes. Superscripts, fractions and other compatibility characters are not folded, so `10²` does not match `102`. Otherwise an alias must list the spelling. `aliases.json` holds global aliases, and the build fails if one spelling maps to two answers. For a name whose meaning depends on the question, add `"aliases": {"Canonical": ["variant"]}` to that category in `season.json`. The category’s aliases take precedence over the global ones there. Question aliases are a rule: `import-roster.mjs` stores them in the D1 question config, the scoring export carries them, and the rule-drift check requires D1 and `season.json` to agree. Raw picks are kept as submitted.
- **College display labels.** For seasons with `collegeTeamNicknames` in `site/data/<ID>-inputs.json` (starting with GL27), `build.py` emits display-only `pick_labels` on `cfp` and `march_madness` by canonicalizing each pick and result through `glcore.canon`, applying any explicit override in `collegeTeamDisplayOverrides` (e.g. `Miami (FL)` → `Miami Hurricanes`), and otherwise appending the mascot from `collegeTeamNicknames`; unknown schools or write-ins stay at their canonical name. Saved picks in `seasons/<ID>/picks.json`, scoring and historical seasons (`GL17`–`GL26`) are unchanged.
- **Review flags.** For final and live questions in revealed seasons, `build.py` prints “Robert to rule” for a winner or exact pick that matches nothing and either falls outside the question’s choices or closely resembles the result. These picks score nothing until Robert rules and an alias is added. Plainly different answers are not flagged. Preview seasons are not flagged, so hidden picks are never printed.
- **Certification.** Seasons after GL26 count a `"final"` result only with a certification block from a listed certifier; a `"proposed"` entry is read as absent. The scorer enforces it, so every path above does. [Rule, steps and limits](candidate-results.md).

## The 2026 record

GL26 is **final**. Since the December 9, 2026 GL27 reveal, GL27 is the index’s default season and GL26 stays reachable in the season selector. All 26 outcomes have final status, a date and a source. Rebuilding the eight-player standings reproduces the checked-in awards and both current and projected totals. The published ranking is Bob 45, Pablo 45, Max 44, Tony 38, Carlos 37, Jose 35, Jack 29 and Robert 22. Total awarded points are 295. The Hall of Champions names Bob and cites the November 28 commissioner’s ruling. [Outcomes](../seasons/GL26/results.json) · [Award breakdown and rankings](../site/data/GL26.json) · [Champion record](../history.json)

Three rules explain how the points and title coexist.

- **Question awards.** Lunch assigns the configured tiers to distinct distances or ranking errors (rounded to nine decimal places). A tie for best with tiers 5/3/1 can award 5, 5, 3, 1. Molina supports both dense and skipped-position awards. Its imported 2026 tie decision has a specific scope, and its finalized 2027 numeric/ranking definitions select dense tiers.
- **Season standings.** Both scorers give equal totals a shared rank and skip occupied positions, e.g. 1, 1, 3, before any Lunch title decision.
- **The jacket.** Under the Lunch standing rule, the defending champion keeps first place if among the tied nonzero leaders. Other tied leaders receive rank two without losing points. Otherwise first is shared. A season can opt out with `co_champions`. The rule skips zero-point ties. GL26 identifies Bob as the defender. The scorer can also obtain the sole previous champion from history. [Season ruling](../seasons/GL26/season.json) · [Scoring and title logic](../scripts/glcore.py) · [Tests](../scripts/tests/test_scoring.py)

The last reported Molina official result also names Bob Heaps at 45. Its source reads the original finalization and any applied correction from an audit record held outside Git. The checkout cannot independently verify that snapshot, its full standings or a later correction. The matching winner and total do not settle item-level differences. Compare the Bitcoin settlement instant (Lunch’s GL26 ruling specifies 11:59 p.m. Eastern), ranking-question tie awards and title decision against authorized evidence. Keep any proposed replay separate from the recorded result.

## Historical coverage

Lunch records official champions for GL16–GL26. The website shows GL17–GL27; GL27 is the default season (revealed picks, no settled categories yet) and GL17–GL26 are the historical archive. The detailed GL23–GL26 seasons reproduce their recorded champions and winning points. Molina’s archive implementation covers 2017–26. Releases through 2025 have year-specific evidence and coverage. Some years retain only original scorebook points, with outcomes later reconstructed from other sources. A reconstructed lead alone does not establish the jacket winner. For example, Lunch records its 2025 champion at 32 points. Molina’s archive reconstructs a lead one point lower and identifies the original final standings as unavailable. The 2026 archive uses its finalization record. For each year, compare the source, original awarded points and confirmed champion separately. Mark missing rows or disputed results explicitly and publish only cleared evidence. [Season index](../seasons/index.json) · [Canonical champions](../history.json)

**Phase 3.5 archive recovery & definitive scoring audit (`GL16`–`GL26`).** Nineteen privacy-cleared primary source documents (`GL17`–`GL20`, `GL22`–`GL26` rules templates, compiled pick sheets, and official standings workbooks) are archived byte-for-byte in [`archive/historical-sources/`](../archive/historical-sources/) (outside `site/`; the 3 raw `GL21` binaries are withheld offline for non-contestant personal privacy with checksums in `MANIFEST.json`), paired with structured JSON records for all 11 seasons (`GL16`–`GL26`) in [`archive/historical-data/`](../archive/historical-data/) and the definitive forensic audit in [Historical Archive Reconciliation](archive/historical-archive-reconciliation.md). With maintainer authorization, `history.json` records all 11 confirmed champions (`GL16`–`GL26`) with `GL22`'s official final runner-up note (`Carlos 39, Pablo 35`); `seasons/GL23`–`GL27` remain unchanged (`GL23` Biden Approval `0.46` independently verified against Rasmussen Reports `22-Dec-23`).

**GL16 website coverage.** The founding season is omitted from the website while its archive lacks complete picks, results and final standings. The build removes any stale `site/data/GL16.json` and omits GL16 from both season navigation and the Hall of Champions. A legacy GL16 link opens its requested tab on the active season. The canonical champion is Carlos Molina, with an unrecovered winning total. The archived source, backups and D1 retain that record. If full records are recovered, review and approve them before updating the archive's completeness fields. [Founding archive](../archive/historical-data/GL16.json) · [Canonical champions](../history.json) · [Build](../scripts/build.py).

## Running the scoring checks without the workbook

In the activated environment from the [README](../README.md#local-build-and-checks), install `openpyxl` as shown there. The full script opens `Old Example Files/GL Standings 2025.xlsx` first. That ignored workbook stays with its authorized holder. Run the remaining tests from the repository root.

```sh
python - <<'PY'
from runpy import run_path

tests = run_path("scripts/tests/test_scoring.py")
for name, check in tests.items():
    if name.startswith("test_") and name != "test_gl25_workbook":
        check()
        print("ok", name)
PY
```

The public checks cover dense tiers, rankings, market-cap thresholds, date distances, the defending champion rule, recorded champions and aliases. A comparison with every final GL26 award is still an open item. [Prioritized work](TODO.md)
