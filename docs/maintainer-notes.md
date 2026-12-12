# Maintainer notes

The review on November 28, 2026 used Gentlemen’s Lunch `4fb42b6` on `main` and Molina v2 `85f7271`. Evidence came from tracked source, tests and local scoring. GitHub settings observed separately are identified below. Production competition data and live Form responses were outside the review.

## What to carry forward

| Workflow | Molina v2 implementation | Practical equivalent for Gentlemen’s Lunch |
| --- | --- | --- |
| Create a season | An authenticated administrator drafts a competition, reviews its roster and publishes question and scoring definitions. | Review changes to the season index, roster, question IDs, deadlines and points together in a PR before using the Form. |
| Identify an entrant and preserve an entry | A one-time, competition-scoped claim establishes an accountless participant session. Server-side submissions, revisions and withdrawals append a history with receipts, ownership checks and retry protection. | Confirm a roster selection through a known family contact. Preserve the original response privately and record which revision was accepted. |
| Close and reveal | The server checks the earlier of the question deadline and annual cutoff before accepting a mutation. Reveal has its own clock and exposes only the effective answer. Imported 2026 picks use an explicit release decision. | Record the exact closing instant and any earlier question closes. Reconcile timestamps privately, then publish only the approved questions or season. |
| Retrieve and certify outcomes | A worker or manual entry supplies evidence. Administrator certification and settlement produce the awards counted in official standings. Corrections preserve the earlier record and the decision. | Use market updates for projections. Review the result, source, time, units and points before changing an outcome to final. Preserve original rulings and subsequent amendments. |
| Finalize and archive | Annual finalization checks settlement completeness and records a snapshot. The public archive distinguishes supported champions, reconstructed totals and partial years. | Keep the curated Hall of Champions. Preserve a reviewed final scorecard and identify the evidence behind each historical season. |
| Recover a release | The application and worker use explicit migrations, encrypted database backups, checksums, isolated restore verification and a previous application version for rollback. | Use the reviewed Git revision of the static inputs and site, a rebuild and a revert PR. Arrange a separate private recovery copy for Forms responses. |

For a maintainer with the Molina checkout, the implementation can be traced through `competition-admin.ts`, `participant-service.ts`, `submission-service.ts`, `results-service.ts` and `annual-finalization.ts` in `src/application/`. Domain awards and standings, the imported finalization reader, public archive readers, submission/concurrency tests and recovery tests cover the distinct paths. The early `ARCHITECTURE.md` describes an invitation-only homepage and future annual certification. The homepage, finalization services and production operations code implement those later phases. No part of this handoff requires running Molina.

## Taking GL27 submissions

> **Historical (superseded).** GL27 picks are taken on the website. Current procedures for intake, deadline, lock, reveal, invitations, release and recovery are in the [operations runbook](operations-runbook.md). Google Forms was retired on 2026-12-04 by maintainer decision; the website is the sole submission method. Historical Form records and evidence are retained outside the repo and were not reconciled into D1.

Before the website existed, GL27 intake was planned on a separately hosted form, with a generator-built script, an offline response importer and a manual closing trigger. That tooling has been removed from the repository and nothing in this section is a current instruction. The season file stores the approved exclusive cutoff, and the Worker enforces it.

**Publication boundary (historical note; superseded by the [publication gate](publication-and-reveal.md)).** At the November 28 review GL27 has no tracked picks file and all 184 answer slots in its public JSON are null. The scorer reads picks for every indexed season, and the builder writes the category’s full per-player picks, points and scoring detail even in planning or open status. A synthetic answer confirmed this path. Preview mode skips flag reporting and hides the Picks and Standings views. Its Schedule tab can still show named scorers when an answer earns points. A raw export committed to a public branch is already public before Actions runs. The build also copies printable sheets verbatim, preserves other files already in `site/`, and can print invalid picks in non-preview build logs. [Scorer](../scripts/glcore.py) · [Builder](../scripts/build.py) · [Schedule rendering](../site/app.js) · [Current preview payload](../site/data/GL27.json)

### 2027 launch-readiness checklist

Jack approved submissions through **Tuesday, December 8, 2026 at 11:59 p.m. Eastern**. The exclusive cutoff is Wednesday, December 9 at 00:00:00 Eastern (`2026-12-09T05:00:00Z`). [Season](../seasons/GL27/season.json)

- [ ] In a synthetic rehearsal accept 11:59:59 p.m. Eastern on December 8 and reject midnight under the general rule. Review any separately authorized earlier question deadlines.
- [ ] Name the release approver and record the authorized scope and time. Rehearse a synthetic submission through approved release. Check outgoing Git content before committing and inspect site data, build logs and the complete Pages artifact for unreleased answers.
- [ ] Have **both maintainers** review the final accepted submission counts by player and question, including exclusions, before publishing picks.

## The 2026 record

GL26 is **final**. Since the December 9, 2026 GL27 reveal, GL27 is the index’s default season and GL26 stays reachable in the season selector. All 26 outcomes have final status, a date and a source. Rebuilding the eight-player standings reproduces the checked-in awards and both current and projected totals. The published ranking is Bob 45, Pablo 45, Max 44, Tony 38, Carlos 37, Jose 35, Jack 29 and Robert 22. Total awarded points are 295. The Hall of Champions names Bob and cites the November 28 commissioner’s ruling. [Outcomes](../seasons/GL26/results.json) · [Award breakdown and rankings](../site/data/GL26.json) · [Champion record](../history.json)

Three rules explain how the points and title coexist.

- **Question awards.** Lunch assigns the configured tiers to distinct distances or ranking errors (rounded to nine decimal places). A tie for best with tiers 5/3/1 can award 5, 5, 3, 1. Molina supports both dense and skipped-position awards. Its imported 2026 tie decision has a specific scope, and its finalized 2027 numeric/ranking definitions select dense tiers.
- **Season standings.** Both scorers give equal totals a shared rank and skip occupied positions, e.g. 1, 1, 3, before any Lunch title decision.
- **The jacket.** Standing rule from GL27 (`split_pot`, the default; Robert, 2026-12-12): tied nonzero leaders split the pot, and one wins the jacket: the defending champion if tied; otherwise the most 5-point finishes in final categories; otherwise a coin flip at the lunch, recorded as `jacket_coin_flip` (winner's ID) in `season.json`. Until it is recorded the coin-flip players stay at rank one (`coin_flip_pending`). Other tied leaders receive rank two without losing points, and the Hall of Champions lists them with the champion. GL26 keeps the earlier `defending_champion` rule (the defender keeps first if tied, otherwise first is shared). A season can opt out with `co_champions`. Projections apply only the defending-champion step. The rule skips zero-point ties. GL26 identifies Bob as the defender. The scorer can also obtain the sole previous champion from history. [Season ruling](../seasons/GL26/season.json) · [Scoring and title logic](../scripts/glcore.py) · [Tests](../scripts/tests/test_scoring.py)

The last reported Molina official result also names Bob Heaps at 45. Its source reads the original finalization and any applied correction from an audit record held outside Git. The checkout cannot independently verify that snapshot, its full standings or a later correction. The matching winner and total do not settle item-level differences. Compare the Bitcoin settlement instant (Lunch’s GL26 ruling specifies 11:59 p.m. Eastern), ranking-question tie awards and title decision against authorized evidence. Keep any proposed replay separate from the recorded result.

### Frozen award baseline (approved 2026-12-12)

[`gl26_award_baseline.json`](../scripts/tests/fixtures/gl26_award_baseline.json) records every GL26 award by question and player, zeros included (26 × 8 = 208), the eight totals (295 in all), the eight final ranks (Bob 1, Pablo 2 under the title rule, then Max 3 to Robert 8), the champion (Bob) and a pointer to the 2026-11-28 ruling in `season.json` and `history.json`. It holds no predictions. It is anchored to commit `a1876854012806aa2ec90c3194ef7d0a6cd10b2a` and to the SHA-256 of `seasons/GL26/season.json`, `picks.json` and `results.json` at that commit. The values came from the scorer at that revision and match `site/data/GL26.json`, `archive/final-snapshots/GL26.json` and the published ranking above.

[`test_gl26_baseline.py`](../scripts/tests/test_gl26_baseline.py) runs in `release-checks.sh`. It scores GL26 with `glcore.score_season` and fails on any single changed award, total, rank or champion, and when the GL26 input hashes change. It also checks that changing one expected value fails. Tests never write the baseline. `python3 scripts/tests/test_gl26_baseline.py --write` is the only writer, and it refuses to replace the file without `--overwrite` or to run when the GL26 inputs differ from the checked-out commit.

**Approved.** Robert (commissioner) confirmed the published GL26 totals (Bob 45, Pablo 45, Max 44, Tony 38, Carlos 37, Jose 35, Jack 29, Robert 22) and the 2026-11-28 title ruling, and approved the baseline on 2026-12-12 in [PR #93](https://github.com/roobm22/gentlemens-lunch/pull/93). `status` is `approved` and `approval` records who, when and the PR; `test_marked_approved_and_anchored` checks it. The scorer's GL26 output must now match it exactly. An approved correction needs its own decision and a new versioned baseline. A test run never regenerates it.

**Not covered here.** The Molina comparison in #5 (criterion 2: the Bitcoin observation instant, ranking-question tie allocation and the title rule) needs evidence approved for review. The baseline neither settles nor changes it.

## Scoring inputs

One function, `glcore.score_season_data`, scores every season for the site build, projected standings, weekly and monthly snapshots, final archives and the D1 bridge. Before release, `validate_inputs.py` checks the season, picks, results and history files against the [input data contract](data-contract.md). [Scorer](../scripts/glcore.py) · [Tests](../scripts/tests/test_scoring_integrity.py)

- **Cancelled or postponed.** A result with `"status": "cancelled"` or `"postponed"`, or a category with `"cancelled": true`, awards nothing to anyone, including interim market values.
- **Units.** Closest answers are compared by the question’s unit. `rate` (GL27 `fed_rate`) is percentage points: `4.00%`, `4.00`, `4` and `4%` all mean 4.0, and full-width digits or `％` read as ASCII. `pct` keeps the GL23/GL25 fraction convention (`0.46`, and `46%` means 0.46). `date` counts days. A date must be a whole value in one supported form (`2027-03-26`, `3/26/2027`, `3/26/27`, `March 26, 2027`, `Mar 26 2027`): trailing text or a time (`2027-03-26T13:05`) is not a date. Other units are plain numbers, as before. Infinity, NaN (as numbers or text) and true/false are never numbers. A pick that does not parse earns nothing, does not move anyone else’s tier and is listed for review in the build report. The JSON writer refuses a non-finite number rather than writing `NaN` or `Infinity`, which browsers cannot read. A curated result that does not parse, a `rate` outside 0–25 or a bare value above 0 but below 0.1 (a likely fraction; `0.05%` with the sign is accepted as percentage points), or a `pct` outside 0–1 stops the build instead of mis-scoring.
- **Matching answers.** Winner and exact answers match when they are identical after ignoring case, accents (Åberg = Aberg), spacing, full-width letters and typographic quotes or dashes. Superscripts, fractions and other compatibility characters are not folded, so `10²` does not match `102`. Otherwise an alias must list the spelling. `aliases.json` holds global aliases, and the build fails if one spelling maps to two answers. For a name whose meaning depends on the question, add `"aliases": {"Canonical": ["variant"]}` to that category in `season.json`. The category’s aliases take precedence over the global ones there. Question aliases are a rule: `import-roster.mjs` stores them in the D1 question config, the scoring export carries them, and the rule-drift check requires D1 and `season.json` to agree. Raw picks are kept as submitted.
- **College display labels.** For seasons with `collegeTeamNicknames` in `site/data/<ID>-inputs.json` (starting with GL27), `build.py` emits display-only `pick_labels` on `cfp` and `march_madness` by canonicalizing each pick and result through `glcore.canon`, applying any explicit override in `collegeTeamDisplayOverrides` (e.g. `Miami (FL)` → `Miami Hurricanes`), and otherwise appending the mascot from `collegeTeamNicknames`; unknown schools or write-ins stay at their canonical name. Saved picks in `seasons/<ID>/picks.json`, scoring and historical seasons (`GL17`–`GL26`) are unchanged.
- **Review flags.** For final and live questions in revealed seasons, `build.py` prints “Robert to rule” for a winner or exact pick that matches nothing and either falls outside the question’s choices or closely resembles the result. These picks score nothing until Robert rules and an alias is added. Plainly different answers are not flagged. Preview seasons are not flagged, so hidden picks are never printed.

Unresolved settlement wording for GL27 is listed in [Open rule interpretations](open-rule-interpretations.md) for Robert to decide.

- **Certification.** Seasons after GL26 count a `"final"` result only with a certification block from a listed certifier; a `"proposed"` entry is read as absent. The scorer enforces it, so every path above does. [Rule, steps and limits](candidate-results.md).

## Historical coverage

Lunch records official champions for GL16–GL26. The website shows GL17–GL27; GL27 is the default season (revealed picks, no settled categories yet) and GL17–GL26 are the historical archive. The detailed GL23–GL26 seasons reproduce their recorded champions and winning points. Molina’s archive implementation covers 2017–26. Releases through 2025 have year-specific evidence and coverage. Some years retain only original scorebook points, with outcomes later reconstructed from other sources. A reconstructed lead alone does not establish the jacket winner. For example, Lunch records its 2025 champion at 32 points. Molina’s archive reconstructs a lead one point lower and identifies the original final standings as unavailable. The 2026 archive uses its finalization record. For each year, compare the source, original awarded points and confirmed champion separately. Mark missing rows or disputed results explicitly and publish only cleared evidence. [Season index](../seasons/index.json) · [Canonical champions](../history.json)

**Phase 3.5 archive recovery & definitive scoring audit (`GL16`–`GL26`).** Nineteen privacy-cleared primary source documents (`GL17`–`GL20`, `GL22`–`GL26` rules templates, compiled pick sheets, and official standings workbooks) are archived byte-for-byte in [`archive/historical-sources/`](../archive/historical-sources/) (outside `site/`; the 3 raw `GL21` binaries are withheld offline for non-contestant personal privacy with checksums in `MANIFEST.json`), paired with structured JSON records for all 11 seasons (`GL16`–`GL26`) in [`archive/historical-data/`](../archive/historical-data/) and the definitive forensic audit in [Historical Archive Reconciliation](historical-archive-reconciliation.md). With maintainer authorization, `history.json` records all 11 confirmed champions (`GL16`–`GL26`) with `GL22`'s official final runner-up note (`Carlos 39, Pablo 35`); `seasons/GL23`–`GL27` remain unchanged (`GL23` Biden Approval `0.46` independently verified against Rasmussen Reports `22-Dec-23`).

**GL16 website coverage.** The founding season is omitted from the website while its archive lacks complete picks, results and final standings. The build removes any stale `site/data/GL16.json` and omits GL16 from both season navigation and the Hall of Champions. A legacy GL16 link opens its requested tab on the active season. The canonical champion is Carlos Molina, with an unrecovered winning total. The archived source, backups and D1 retain that record. If full records are recovered, review and approve them before updating the archive's completeness fields. [Founding archive](../archive/historical-data/GL16.json) · [Canonical champions](../history.json) · [Build](../scripts/build.py).

- **Phase 5 native submissions, historical site, & D1 scoring bridge:**
  - Updated GL27 roster to all **9** approved contestants (added `mike` in [`players.json`](../players.json) and [`seasons/GL27/season.json`](../seasons/GL27/season.json)); verified `~/.config/gentlemens-lunch/gl27-roster.private.json` via offline dry-run with zero email exposure.
  - Preserved `picks_close: "2026-12-04T23:59:00-05:00"` and untouched `forms/GL27/*`; documented the 1-minute Dec 4 cutoff discrepancy (`23:59:00-05:00` vs exclusive `00:00:00-05:00` / `2026-12-05T05:00:00Z`) and MLB `12/1/2026` CBA expiration in [Production Activation Runbook](production-activation-runbook.md).
  - Integrated `GL16`–`GL22` historical archives (plus `GL23`–`GL26` reconciliation notes) into the existing year selector (`site/app.js`, `scripts/build.py`) with `GL21` Cat 15 privacy redaction, `GL18` withdrawn Max handling, `GL20` cancellations, and Issue #19 race protection.
  - Added [`site/config.js`](../site/config.js) (`apiBaseUrl: null` until maintainer authorization) and [`site/submissions.js`](../site/submissions.js), `worker/scripts/export-scoring-input.mjs`, `scripts/d1_scoring_bridge.py` (`#32`), and `worker/scripts/import-google-forms-csv.mjs` (`#33`, since removed), plus `WORKFLOW_REF` fixes in `monthly-public-backup.yml` and `weekly-standings-snapshot.yml` (re-run manually on `main` post-merge).

- **Decisions before live production cutover (`#21`, `#22`, `#32`, `#33`, `#2`):** See [Production Activation Runbook](production-activation-runbook.md).

## Publishing and recovery

The [Pages workflow](../.github/workflows/refresh-and-deploy.yml) has three jobs with separate permissions. `build` (read-only, no persisted Git credentials) installs the pinned [requirements](../requirements.txt), fetches prices on scheduled and manual runs, builds, runs [`release-checks.sh`](../scripts/release-checks.sh) and the live rule-drift comparison, and uploads the Pages artifact. `commit` (contents write, scheduled and manual runs only) copies the checked data files and pushes the bot commit. `deploy` (Pages and identity token) runs only after both succeed or the commit is skipped. A failed check stops the release before any commit or deployment. What each part installs, and how to upgrade and review it: [dependencies and security review](dependencies.md).

| Event | Effect |
| --- | --- |
| Push to a feature branch or PR | No Pages run. [Worker & D1 CI](../.github/workflows/worker-ci.yml) runs the tests, the publication gate and an artifact inspection read-only. |
| Maintainer push or merged PR to `main` | Build from committed inputs, check, deploy. No price fetch or write-back. In hourly mode, first restore newer prices from the deployed site. |
| Daily at 21:30 UTC or manual dispatch | Fetch, build, check, commit refreshed `seasons/*/prices.json` and `site/data`, deploy. Manual dispatch is a publishing operation. |
| Hourly at `:17`, only when `PHASE6_HOURLY_PRICES` is `true` | Fetch, build, check, deploy. Commit only for a new [flag](operations-runbook.md#flags). Otherwise every job is skipped. |

In `site/data/`, `generated_at` is the time a file’s content last changed, not the time of the last build or deployment. A rebuild of unchanged inputs writes nothing, so a refresh commit contains only the files whose data changed, and the build log lists them. Market retrieval times (`prices_as_of`) are data and change with the prices. To check when the site was deployed, use the workflow run.

A push using the standard `GITHUB_TOKEN` does not start another push workflow. [GitHub token behavior](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow#triggering-a-workflow-from-a-workflow)

**Verify a publish.** Identify the run for the intended source commit and confirm all three jobs. For a refresh, check its bot commit and price coverage. Open the deployed index, season payloads and printable sheets. Check GL26 totals and title against the approved record.

**Recover a bad publish.** Find the last good deployment and its commit. Compare intervening main and bot commits to identify the bad inputs or site files. Prepare a focused revert on a feature branch, preserve subsequent valid changes, rebuild and inspect the complete output. A reviewed revert merged to `main` takes the ordinary deployment path. Verify the resulting run, payloads and standings again. Manual dispatch fetches new data and is unsuitable for reproducing an old deployment. A site rollback cannot retract public Git history or downloaded artifacts. For a disclosure, alert the maintainers privately and review exposed copies, logs and artifacts separately.

## Review and merge

The following responsibilities describe the intended process once CI is implemented. The current workflow triggers are documented above.

- **GitHub Actions** must run the [deterministic release checks](TODO.md#p0--gate-publication-with-github-actions). A failed required check prevents publication. PR validation needs read access only.
- **AI review** is optional advisory feedback. CodeRabbit or another compatible reviewer may be evaluated later. Deterministic tests and maintainer approval remain required independently of AI feedback.
- **Human maintainers.** The owner and authorized collaborator review the PR diff, validation results and any decision affecting the competition before merge. Changes to official scores, champions, deadlines, submission acceptance or prediction release require explicit maintainer authorization recorded with the change.
- **Recommended main ruleset.** Block force pushes and restrict branch deletion. Once CI exists, consider requiring its successful checks for merge. Verify that the scheduled workflow can still perform its authorized, validated updates with limited permissions. Record active protections only after checking GitHub.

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

The public checks cover dense tiers, rankings, market-cap thresholds, date distances, the defending champion rule, recorded champions and aliases. Every final GL26 award, total, rank and the title are compared separately by `test_gl26_baseline.py` against the [frozen baseline](#frozen-award-baseline-approved-2026-12-12), approved by Robert on 2026-12-12. [Prioritized work](TODO.md)
