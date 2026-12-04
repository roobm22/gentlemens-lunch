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

1. The season sets eight roster entries, 23 questions, an opening date and one closing timestamp. The preview offers blank worksheets. The Python generator builds the Form script and a title-to-category map, including ranking grid rows. There is no website submission endpoint. [Season](../seasons/GL27/season.json) · [Generator](../scripts/make_forms.py) · [Form map](../forms/GL27/form_map.json)
2. Running the Apps Script creates a new Form that stores its own responses. All questions, including the name dropdown, are required. The script enables edit links, hides the “respond again” link and attempts to disable login, email collection and one-response limits. Those calls can fail silently. Verify responder link distribution and access to responses privately. [Form builder](../forms/GL27/build_form.gs)
3. The close handler stops accepting responses for the Form ID saved by the builder. Rebuilding the Form replaces that ID. The site has no timestamp acceptance check, per-question closure or scheduled reveal. The season and generated trigger currently target the wrong minute for GL27.
4. The cutover importer uses an offline CSV downloaded from the Form and a column map to identify questions and contestants. It is **on hold**: native website submissions are live, and the import waits for both maintainers’ authorization after the Form owner confirms the legacy Form is closed and reports its response count. It refuses ambiguous contestants or timestamps and never replaces a website prediction. Keep the original file and the acceptance decisions private. [Production activation runbook](production-activation-runbook.md#4-safe-google-forms-transition-plan-33)

**Publication boundary.** At this revision GL27 has no tracked picks file and all 184 answer slots in its public JSON are null. The scorer reads picks for every indexed season, and the builder writes the category’s full per-player picks, points and scoring detail even in planning or open status. A synthetic answer confirmed this path. Preview mode skips flag reporting and hides the Picks and Standings views. Its Schedule tab can still show named scorers when an answer earns points. A raw export committed to a public branch is already public before Actions runs. The build also copies printable sheets verbatim, preserves other files already in `site/`, and can print invalid picks in non-preview build logs. [Scorer](../scripts/glcore.py) · [Builder](../scripts/build.py) · [Schedule rendering](../site/app.js) · [Current preview payload](../site/data/GL27.json)

### 2027 launch-readiness checklist

Jack approved submissions through **Tuesday, December 8, 2026 at 11:59 p.m. Eastern**. The exclusive cutoff is Wednesday, December 9 at 00:00:00 Eastern (`2026-12-09T05:00:00Z`). [Season](../seasons/GL27/season.json) · [Generated trigger](../forms/GL27/build_form.gs)

- [ ] Update the existing live Form description and Supreme Court vacancy help text to match the new date. In the original Apps Script project, sign in as the account that installed `closeForm`. Verify the existing `FORM_ID` and replace only that trigger with one scheduled for `2026-12-09T05:00:00Z`. Verify the existing responder link, active trigger and timezone. Retain the exclusive cutoff when checking timestamps if the trigger runs late. [Google Apps Script trigger guide](https://developers.google.com/apps-script/guides/triggers/installable)
- [ ] In a synthetic rehearsal accept 11:59:59 p.m. Eastern on December 8 and reject midnight under the general rule. Review any separately authorized earlier question deadlines.
- [ ] Verify sign-in settings, roster and required fields. Agree how to confirm participant identity, which duplicate or edit counts, and how to handle late changes or withdrawals. Check what timestamps the response export preserves for submissions and edits.
- [ ] Verify Form ownership, editor access and response summary sharing. Preserve original responses, revisions and acceptance decisions privately with a recoverable copy.
- [ ] Name the release approver and record the authorized scope and time. Rehearse a synthetic submission through approved release. Check outgoing Git content before committing and inspect site data, build logs and the complete Pages artifact for unreleased answers.
- [ ] Have **both maintainers** review the final accepted submission counts by player and question, including exclusions, before publishing picks.

#### Reschedule the existing GL27 closing trigger

1. Sign in at [My Triggers](https://script.google.com/home/triggers) as the Google account that installed `closeForm`. Open the original GL27 Apps Script project from that trigger. Confirm its `FORM_ID` points to the existing live form.
2. Update the deadline and Supreme Court vacancy help text in the existing form. In its Apps Script editor, add this one-time helper and run only `rescheduleGl27Close`.

   ```js
   function rescheduleGl27Close() {
     const old = ScriptApp.getProjectTriggers().filter(trigger =>
       trigger.getHandlerFunction() === 'closeForm' &&
       trigger.getTriggerSource() === ScriptApp.TriggerSource.CLOCK
     );
     if (old.length !== 1) throw new Error('Expected one existing GL27 closing trigger.');
     ScriptApp.newTrigger('closeForm').timeBased()
       .at(new Date('2026-12-09T05:00:00Z')).create();
     ScriptApp.deleteTrigger(old[0]);
   }
   ```

3. Confirm exactly one `closeForm` clock trigger remains and the existing responder link still accepts responses. Remove the temporary helper from the script editor. Keep the existing Form and its responses. [Google Apps Script trigger guide](https://developers.google.com/apps-script/guides/triggers/installable)

## The 2026 record

GL26 is **final**. Its position as the index’s default season still selects it on page load. All 26 outcomes have final status, a date and a source. Rebuilding the eight-player standings reproduces the checked-in awards and both current and projected totals. The published ranking is Bob 45, Pablo 45, Max 44, Tony 38, Carlos 37, Jose 35, Jack 29 and Robert 22. Total awarded points are 295. The Hall of Champions names Bob and cites the November 28 commissioner’s ruling. [Outcomes](../seasons/GL26/results.json) · [Award breakdown and rankings](../site/data/GL26.json) · [Champion record](../history.json)

Three rules explain how the points and title coexist.

- **Question awards.** Lunch assigns the configured tiers to distinct distances or ranking errors (rounded to nine decimal places). A tie for best with tiers 5/3/1 can award 5, 5, 3, 1. Molina supports both dense and skipped-position awards. Its imported 2026 tie decision has a specific scope, and its finalized 2027 numeric/ranking definitions select dense tiers.
- **Season standings.** Both scorers give equal totals a shared rank and skip occupied positions, e.g. 1, 1, 3, before any Lunch title decision.
- **The jacket.** Under the Lunch standing rule, the defending champion keeps first place if among the tied nonzero leaders. Other tied leaders receive rank two without losing points. Otherwise first is shared. A season can opt out with `co_champions`. The rule skips zero-point ties. GL26 identifies Bob as the defender. The scorer can also obtain the sole previous champion from history. [Season ruling](../seasons/GL26/season.json) · [Scoring and title logic](../scripts/glcore.py) · [Tests](../scripts/tests/test_scoring.py)

The last reported Molina official result also names Bob Heaps at 45. Its source reads the original finalization and any applied correction from an audit record held outside Git. The checkout cannot independently verify that snapshot, its full standings or a later correction. The matching winner and total do not settle item-level differences. Compare the Bitcoin settlement instant (Lunch’s GL26 ruling specifies 11:59 p.m. Eastern), ranking-question tie awards and title decision against authorized evidence. Keep any proposed replay separate from the recorded result.

## Scoring inputs

One function, `glcore.score_season_data`, scores every season for the site build, projected standings, weekly and monthly snapshots, final archives and the D1 bridge. [Scorer](../scripts/glcore.py) · [Tests](../scripts/tests/test_scoring_integrity.py)

- **Cancelled or postponed.** A result with `"status": "cancelled"` or `"postponed"`, or a category with `"cancelled": true`, awards nothing to anyone, including interim market values.
- **Units.** Closest answers are compared by the question’s unit. `rate` (GL27 `fed_rate`) is percentage points: `4.00%`, `4.00`, `4` and `4%` all mean 4.0. `pct` keeps the GL23/GL25 fraction convention (`0.46`, and `46%` means 0.46). `date` counts days. Other units are plain numbers, as before. A curated result that does not parse, a `rate` outside 0–25 or above 0 but below 0.1 (a likely fraction), or a `pct` outside 0–1 stops the build instead of mis-scoring.
- **Matching answers.** Winner and exact answers match when they are identical after Unicode normalization and ignoring case, accents (Åberg = Aberg), spacing and typographic quotes or dashes. Otherwise an alias must list the spelling. `aliases.json` holds global aliases, and the build fails if one spelling maps to two answers. For a name whose meaning depends on the question, add `"aliases": {"Canonical": ["variant"]}` to that category in `season.json`. The category’s aliases take precedence over the global ones there. Raw picks are kept as submitted.
- **Review flags.** For final and live questions in revealed seasons, `build.py` prints “Robert to rule” for a winner or exact pick that matches nothing and either falls outside the question’s choices or closely resembles the result. These picks score nothing until Robert rules and an alias is added. Plainly different answers are not flagged. Preview seasons are not flagged, so hidden picks are never printed.

Unresolved settlement wording for GL27 is listed in [Open rule interpretations](open-rule-interpretations.md) for Robert to decide.

## Historical coverage

Lunch records official champions for GL16–GL26. The website shows GL17–GL26 and a GL27 preview. The detailed GL23–GL26 seasons reproduce their recorded champions and winning points. Molina’s archive implementation covers 2017–26. Releases through 2025 have year-specific evidence and coverage. Some years retain only original scorebook points, with outcomes later reconstructed from other sources. A reconstructed lead alone does not establish the jacket winner. For example, Lunch records its 2025 champion at 32 points. Molina’s archive reconstructs a lead one point lower and identifies the original final standings as unavailable. The 2026 archive uses its finalization record. For each year, compare the source, original awarded points and confirmed champion separately. Mark missing rows or disputed results explicitly and publish only cleared evidence. [Season index](../seasons/index.json) · [Canonical champions](../history.json)

**Phase 3.5 archive recovery & definitive scoring audit (`GL16`–`GL26`).** Nineteen privacy-cleared primary source documents (`GL17`–`GL20`, `GL22`–`GL26` rules templates, compiled pick sheets, and official standings workbooks) are archived byte-for-byte in [`archive/historical-sources/`](../archive/historical-sources/) (outside `site/`; the 3 raw `GL21` binaries are withheld offline for non-contestant personal privacy with checksums in `MANIFEST.json`), paired with structured JSON records for all 11 seasons (`GL16`–`GL26`) in [`archive/historical-data/`](../archive/historical-data/) and the definitive forensic audit in [Historical Archive Reconciliation](historical-archive-reconciliation.md). With maintainer authorization, `history.json` records all 11 confirmed champions (`GL16`–`GL26`) with `GL22`'s official final runner-up note (`Carlos 39, Pablo 35`); `seasons/GL23`–`GL27` remain unchanged (`GL23` Biden Approval `0.46` independently verified against Rasmussen Reports `22-Dec-23`).

**GL16 website coverage.** The founding season is omitted from the website while its archive lacks complete picks, results and final standings. The build removes any stale `site/data/GL16.json` and omits GL16 from both season navigation and the Hall of Champions. A legacy GL16 link opens its requested tab on the active season. The canonical champion is Carlos Molina, with an unrecovered winning total. The archived source, backups and D1 retain that record. If full records are recovered, review and approve them before updating the archive's completeness fields. [Founding archive](../archive/historical-data/GL16.json) · [Canonical champions](../history.json) · [Build](../scripts/build.py).

- **Phase 5 native submissions, historical site, & D1 scoring bridge:**
  - Updated GL27 roster to all **9** approved contestants (added `mike` in [`players.json`](../players.json) and [`seasons/GL27/season.json`](../seasons/GL27/season.json)); verified `~/.config/gentlemens-lunch/gl27-roster.private.json` via offline dry-run with zero email exposure.
  - Preserved `picks_close: "2026-12-04T23:59:00-05:00"` and untouched `forms/GL27/*`; documented the 1-minute Dec 4 cutoff discrepancy (`23:59:00-05:00` vs exclusive `00:00:00-05:00` / `2026-12-05T05:00:00Z`) and MLB `12/1/2026` CBA expiration in [Production Activation Runbook](production-activation-runbook.md).
  - Integrated `GL16`–`GL22` historical archives (plus `GL23`–`GL26` reconciliation notes) into the existing year selector (`site/app.js`, `scripts/build.py`) with `GL21` Cat 15 privacy redaction, `GL18` withdrawn Max handling, `GL20` cancellations, and Issue #19 race protection.
  - Added [`site/config.js`](../site/config.js) (`apiBaseUrl: null` until maintainer authorization) and [`site/submissions.js`](../site/submissions.js), `worker/scripts/export-scoring-input.mjs`, `scripts/d1_scoring_bridge.py` (`#32`), and `worker/scripts/import-google-forms-csv.mjs` (`#33`), plus `WORKFLOW_REF` fixes in `monthly-public-backup.yml` and `weekly-standings-snapshot.yml` (re-run manually on `main` post-merge).

- **Decisions before live production cutover (`#21`, `#22`, `#32`, `#33`, `#2`):** See [Production Activation Runbook](production-activation-runbook.md).

## Publishing and recovery

There is one [Actions workflow](../.github/workflows/refresh-and-deploy.yml). GitHub reported it active and Pages configured for workflow deployment at review time.

| Event | Effect of the checked-in workflow |
| --- | --- |
| Push to a feature branch | No run. |
| Open a PR or push an update to it | No PR or PR-target trigger. Neither event starts this workflow or a downstream workflow. |
| Maintainer push or merged PR to `main`, including docs only | Install requirements on Python 3.12, build from committed inputs, upload all of `site/` as the Pages artifact and deploy. This path skips the price fetch and Git write-back. |
| Daily at 21:30 UTC | On the default branch, fetch interim prices, build, stage `seasons` and `site/data`, commit if changed, push, upload and deploy in the same run. |
| Manual dispatch | Refresh, build, commit/push and attempt Pages deployment from the selected ref. This is a publishing operation. Effective branch and environment permissions apply. |

The refresh publishes in its own run. A push using the standard `GITHUB_TOKEN` does not start another push workflow. [GitHub token behavior](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow#triggering-a-workflow-from-a-workflow)

The fetch step tolerates failure. Individual quote lookups can also fail and leave a partial snapshot with a new timestamp. The no-argument fetch skips final seasons and refreshes the non-final default season and planning/open previews. The build timestamps alone can produce a generated diff. The workflow requests contents, Pages and identity-token write permissions. An ordinary feature push or PR has no tracked route to publish JSON, change standings, invoke Google services, deploy Pages or write to `main`. External integrations and environment restrictions were not established. [Fetcher](../scripts/fetch_prices.py) · [GitHub event reference](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows)

**Verify a publish.** Identify the run for the intended source commit. For a refresh, also check its bot commit and the price coverage. Confirm both the build/upload and Pages deployment succeeded. Open the Pages deployment URL and inspect the index, season payloads and printable sheets directly. Check GL26 totals and title against the approved record and confirm planning-season JSON contains only authorized public information. The current workflow does not run the scoring suite, data/schema validation, release checks, historical comparisons or final artifact inspection.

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

The public checks cover dense tiers, rankings, market-cap thresholds, date distances, the defending champion rule, recorded champions and aliases. A comparison with every final GL26 award is still an open item. [Prioritized work](TODO.md)
