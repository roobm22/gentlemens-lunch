# Maintainer review, November 2026

> [!NOTE]
> **Historical record of the November 28, 2026 maintainer review.** Its live sections moved in December 2026: scoring inputs, the 2026 record, historical coverage and the scoring checks to [scoring and rules](../scoring-and-rules.md); publishing, recovery and review to the [operations runbook](../operations-runbook.md#publishing-and-recovery). Nothing below is a current instruction.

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

> **Historical (superseded).** GL27 picks are taken on the website. Current procedures for intake, deadline, lock, reveal, invitations, release and recovery are in the [operations runbook](../operations-runbook.md). Google Forms was retired on 2026-12-04 by maintainer decision; the website is the sole submission method. Historical Form records and evidence are retained outside the repo and were not reconciled into D1.

Before the website existed, GL27 intake was planned on a separately hosted form, with a generator-built script, an offline response importer and a manual closing trigger. That tooling has been removed from the repository and nothing in this section is a current instruction. The season file stores the approved exclusive cutoff, and the Worker enforces it.

**Publication boundary (historical note; superseded by the [publication gate](../publication-and-reveal.md)).** At the November 28 review GL27 has no tracked picks file and all 184 answer slots in its public JSON are null. The scorer reads picks for every indexed season, and the builder writes the category’s full per-player picks, points and scoring detail even in planning or open status. A synthetic answer confirmed this path. Preview mode skips flag reporting and hides the Picks and Standings views. Its Schedule tab can still show named scorers when an answer earns points. A raw export committed to a public branch is already public before Actions runs. The build also copies printable sheets verbatim, preserves other files already in `site/`, and can print invalid picks in non-preview build logs. [Scorer](../../scripts/glcore.py) · [Builder](../../scripts/build.py) · [Schedule rendering](../../site/app.js) · [Current preview payload](../../site/data/GL27.json)

### 2027 launch-readiness checklist

Jack approved submissions through **Tuesday, December 8, 2026 at 11:59 p.m. Eastern**. The exclusive cutoff is Wednesday, December 9 at 00:00:00 Eastern (`2026-12-09T05:00:00Z`). [Season](../../seasons/GL27/season.json)

- [ ] In a synthetic rehearsal accept 11:59:59 p.m. Eastern on December 8 and reject midnight under the general rule. Review any separately authorized earlier question deadlines.
- [ ] Name the release approver and record the authorized scope and time. Rehearse a synthetic submission through approved release. Check outgoing Git content before committing and inspect site data, build logs and the complete Pages artifact for unreleased answers.
- [ ] Have **both maintainers** review the final accepted submission counts by player and question, including exclusions, before publishing picks.

## Build history notes (Phases 3.5 and 5)

**Phase 3.5 archive recovery & definitive scoring audit (`GL16`–`GL26`).** Nineteen privacy-cleared primary source documents (`GL17`–`GL20`, `GL22`–`GL26` rules templates, compiled pick sheets, and official standings workbooks) are archived byte-for-byte in [`archive/historical-sources/`](../../archive/historical-sources/) (outside `site/`; the 3 raw `GL21` binaries are withheld offline for non-contestant personal privacy with checksums in `MANIFEST.json`), paired with structured JSON records for all 11 seasons (`GL16`–`GL26`) in [`archive/historical-data/`](../../archive/historical-data/) and the definitive forensic audit in [Historical Archive Reconciliation](historical-archive-reconciliation.md). With maintainer authorization, `history.json` records all 11 confirmed champions (`GL16`–`GL26`) with `GL22`'s official final runner-up note (`Carlos 39, Pablo 35`); `seasons/GL23`–`GL27` remain unchanged (`GL23` Biden Approval `0.46` independently verified against Rasmussen Reports `22-Dec-23`).

- **Phase 5 native submissions, historical site, & D1 scoring bridge:**
  - Updated GL27 roster to all **9** approved contestants (added `mike` in [`players.json`](../../players.json) and [`seasons/GL27/season.json`](../../seasons/GL27/season.json)); verified `~/.config/gentlemens-lunch/gl27-roster.private.json` via offline dry-run with zero email exposure.
  - Preserved `picks_close: "2026-12-04T23:59:00-05:00"` and untouched `forms/GL27/*`; documented the 1-minute Dec 4 cutoff discrepancy (`23:59:00-05:00` vs exclusive `00:00:00-05:00` / `2026-12-05T05:00:00Z`) and MLB `12/1/2026` CBA expiration in [Production Activation Runbook](production-activation-runbook.md).
  - Integrated `GL16`–`GL22` historical archives (plus `GL23`–`GL26` reconciliation notes) into the existing year selector (`site/app.js`, `scripts/build.py`) with `GL21` Cat 15 privacy redaction, `GL18` withdrawn Max handling, `GL20` cancellations, and Issue #19 race protection.
  - Added [`site/config.js`](../../site/config.js) (`apiBaseUrl: null` until maintainer authorization) and [`site/submissions.js`](../../site/submissions.js), `worker/scripts/export-scoring-input.mjs`, `scripts/d1_scoring_bridge.py` (`#32`), and `worker/scripts/import-google-forms-csv.mjs` (`#33`, since removed), plus `WORKFLOW_REF` fixes in `monthly-public-backup.yml` and `weekly-standings-snapshot.yml` (re-run manually on `main` post-merge).

- **Decisions before live production cutover (`#21`, `#22`, `#32`, `#33`, `#2`):** See [Production Activation Runbook](production-activation-runbook.md).
