# Maintainer backlog

Reviewed against `4fb42b6` on November 28, 2026. Each item distinguishes source evidence from a decision or a live setting to verify. [Review evidence](archive/maintainer-review-2026-11.md) · [Recovery procedure](operations-runbook.md#publishing-and-recovery)

**Status, December 5, 2026.** Phase 5 (website submissions, history, D1 bridge) and the [audit remediation](archive/audit-remediation.md) engineering are complete. Items below were written before that work; read their status lines. Still open include [#15](https://github.com/roobm22/gentlemens-lunch/issues/15), [#61](https://github.com/roobm22/gentlemens-lunch/issues/61), Robert’s recovery rehearsal, branch protection ([#13](https://github.com/roobm22/gentlemens-lunch/issues/13)) and the [Phase 6 decisions](phase6-data-automation-plan.md#outstanding-external-decisions).

## P0 · Protect GL27 picks through release

**Status (audit remediation PR 1).** A single fail-closed publication check, a complete-artifact inspection, pinned refresh dependencies, a gated three-job Pages workflow, rule-drift detection and a synthetic reveal rehearsal are implemented. [Publication gate and reveal procedure](publication-and-reveal.md). Remaining: name the release approver and rehearse the reveal with the maintainers before GL27 is revealed.

**Status update (December 9, 2026).** GL27 was revealed with commissioner authorization (`reveal_authorization` in [season.json](../seasons/GL27/season.json)) and is now the default season in `seasons/index.json`. The "Confirmed gap" below describes the pre-reveal state and is kept for the record. GL27 market start prices (`prices_start_date`) are not recorded yet, so the Markets tab shows no start price or percent change until they are; that is an open operations item, not part of this change. A trial `fetch_prices.py GL27 --start 2026-12-08` returned no BTC-USD close for that date, so it was not committed: `start` is preserved as-is once written, and a partial record would leave Bitcoin without a baseline. Record it only once every symbol has a close.

**Confirmed gap.** The public GL27 payload has 184 null answer slots today. Adding accepted picks to the usual season input would place them in Git and then in generated category data, even while the page shows a preview. Printable sheets and stray files under `site/` also enter the Pages artifact. [Scorer](../scripts/glcore.py) · [Builder](../scripts/build.py) · [Ignore rules](../.gitignore)

**Work and completion.** Keep raw responses, revisions and edit links outside the checkout throughout the season. Before the first public commit, review only the explicitly released subset. Check staged paths and content locally before committing to any public branch. Run the same privacy check in CI before any bot commit, artifact upload or deployment. In a clean scratch build, allow only expected files and public fields. Cover direct picks, derived awards or distances, named scorers on the preview Schedule tab, exports, worksheets and stale files. A synthetic hidden answer must fail without printing it or uploading anything. A blank preview must pass. A documented release must admit only its approved scope. A remote PR check alone would run after a public disclosure.

**Decision.** The repository does not designate an approver for pick release. Agree who can authorize release, whether it is by season or question, and when. Record approver, date/time, scope and the approved public input revision in a reviewed PR or decision note. Form closure alone carries no publication authority.

## P0 · Verify the submission process

**Status (December 2026).** GL27 intake is native on the website; the deadline is enforced by the Worker. Google Forms was retired on 2026-12-04 by maintainer decision; the website is the sole submission method. Historical Form records and evidence are retained outside the repo and were not reconciled into D1. Since 2026-12-04 website picks need the contestant’s private invitation link (no name selection); production needs migration `0006` and a Worker release first ([procedure](operations-runbook.md#enforce-mandatory-invitation-links)). A distinct `identity_assurance` value, `invitation_link`, for link-authenticated writes is implemented by migration `0008_invitation_link_assurance.sql` (issue #63). It is **not applied in production**, which still stores link writes as `self_selected`. Applying it needs maintainer approval, a Time Travel bookmark, a submissions pause and no reveal in progress ([procedure](operations-runbook.md#apply-migration-0008-invitation-link-assurance)).

**Decision and completion.** In a synthetic rehearsal, cover ambiguous, late and withdrawn entries against the exclusive cutoff. Record the verification date and decisions without response data. Both maintainers must review final accepted counts before release.

## P0 · Preserve and reconcile the official 2026 record

**Evidence.** GL26 is final. Rebuilding reproduces its 26 award breakdowns, Bob and Pablo’s 45-point totals and Bob’s recorded title. Lunch already tests historical champions and their winning points. That test omits per-question awards, other players’ totals and historical years without detailed inputs. Molina’s reported Bob/45 reference requires an authorized final record for a full comparison. [Recorded ruling](../history.json) · [Standings and awards](../site/data/GL26.json) · [Tests](../scripts/tests/test_scoring.py)

**Work and completion.** Preserve a versioned, read-only baseline of the approved GL26 results, 26 × 8 awards, standings, tie rule and commissioner’s decision, anchored to a reviewed Git revision. Independently compare any authorized Molina summary by category and total, starting with Bitcoin’s timing and ranking-question ties. Record agreements, differences, missing evidence and their effect. Keep any recalculation or amendment dated and separate so that an ordinary scorer edit cannot silently rewrite history.

**Decision.** Maintainers identify the authoritative evidence and who may approve an amendment. Until then, retain the published Lunch ruling and label the cross-project reconciliation incomplete.

**Status (December 9, 2026).** A revision-anchored GL26 baseline (208 awards, eight totals and ranks, and the title) and its release-check test were approved by Robert on 2026-12-12 in PR #93 ([baseline notes](scoring-and-rules.md#frozen-award-baseline-approved-2026-12-12)). The Molina comparison is still open.

## P0 · Make scoring tests self-contained

**Confirmed gap.** The existing script imports `openpyxl` and opens a private GL25 workbook before its seven portable checks. Its history test compares champions and winning points only for seasons with detailed inputs. [Tests](../scripts/tests/test_scoring.py) · [Python scorer](../scripts/glcore.py)

**Completion.** Run the existing Python scoring engine against versioned, public-safe JSON fixtures from a clean checkout, offline, with no private files, credentials or Excel dependency. Keep the private workbook comparison as an optional historical check. Cover these cases in the native suite.

- Winner/runner-up and exact answers, including aliases, invalid and missing predictions.
- Closest numbers and dates, equal distances, complete and invalid rankings, and equal ranking errors. Assert each player’s award and the next distinct tier.
- Overall points and skipped ranks, a defending champion in a first-place tie, a tie without the defender, the co-champions override and a zero-point tie.
- Historical examples and the frozen, maintainer-authorized GL26 baseline above. Compare all 208 awards by question and player, including zeroes, and all eight final totals, ranks and the title. Any unexpected difference fails the suite.

**Decision.** Record which revision the maintainers authorize as the baseline. Keep expected values independent of the scorer under test. A normal test run must never regenerate its own baseline. An approved correction needs its own decision and versioned record.

## P0 · Gate publication with GitHub Actions

**Status (audit remediation).** Implemented: `scripts/release-checks.sh` gates commit and deployment; PR validation runs the same suites and artifact inspection as separate read-only CI steps; partial quote refreshes keep the last valid observations with per-symbol retrieval times.

**Confirmed gap.** The current workflow builds and deploys without running scoring tests, historical-integrity checks or privacy checks. It tolerates fetch failures, and individual quote failures can produce partial snapshots. [Workflow](../.github/workflows/refresh-and-deploy.yml) · [Fetcher](../scripts/fetch_prices.py)

**Required design for implementation.** Use one shared validation command locally and in GitHub Actions. The minimum release checks are the native scoring suite, JSON structure and player/question references, completeness of final outcomes, frozen historical awards and standings, prediction privacy, and a clean site build. Inspect the complete publication directory for unexpected files, private picks or revealing derived data. Protect inputs before the first public Git commit. PR checks can only catch what has already reached GitHub.

| Path | Required behavior |
| --- | --- |
| Pull request | Run every check on the proposed revision with read-only access. No production deployment or write permissions. |
| Main branch | Validate the exact application and data revision. Publish only the artifact produced and checked by that successful run. Any failed required check blocks deployment. |
| Scheduled refresh | Fetch into a temporary candidate snapshot. Check required symbols, values and freshness, then run all release checks against the refreshed inputs and complete generated site. Finish validation before any automated commit, artifact upload or deployment. Apply the same gate to manual refreshes. |

**Decision and completion.** Define expected quote coverage and freshness for each season. On a partial or failed fetch, retain the last valid snapshot, report the failure and stop publication. Demonstrate that an altered official award, synthetic private pick, unexpected artifact or missing required quote blocks the relevant path. Rehearse a revert locally and verify the resulting release as described in the [recovery procedure](operations-runbook.md#publishing-and-recovery).

## P1 · Keep two-maintainer collaboration practical

**Observed settings.** The public repository belongs to `roobm22`. GitHub confirmed collaborator write access for `jackheaps98` on November 28, 2026. It reported `main` unprotected and no effective rules from the branch-rules endpoint. Pages reported workflow deployment. The workflow requests write access for its refresh. Effective token policies, environment restrictions and installed integrations were unverified.

**Decision and completion.** Review the proposed [review and merge process](operations-runbook.md#review-and-merge). Confirm the effective rules in GitHub after implementation and verify the next authorized bot update.

## P1 · Keep one authoritative question definition

**Evidence.** The printable-sheet generator reads each season’s `season.json`, and the Worker takes its question definitions from the same file. Deadline wording also appears in the site. [Generator](../scripts/make_forms.py) · [Site](../site/app.js)

**Completion.** Keep season JSON authoritative. Derive or validate the printable sheets, Worker question definitions and public site against the same stable question IDs, wording, answer choices, scoring type and points, deadlines, settlement rules, market symbols and units. Check ranking row order. Reject duplicate IDs and missing or ambiguous mappings before scoring. Use the existing Python and JSON tooling.

**Decision.** Assign a maintainer to review generated materials and approve any change to a question definition after responses open.

## P1 · Reconcile historical coverage year by year

**Evidence and risk.** Lunch records the 2022 champion and detailed 2023–26 seasons. Molina has year-specific archive coverage back to 2017. An original award, a recovered outcome and a recomputed leader can have different evidentiary support. [Lunch history](../history.json) · [Coverage comparison](scoring-and-rules.md#historical-coverage) · [Phase 3.5 archive reconciliation](archive/historical-archive-reconciliation.md)

**Decision and completion.** Completed in Phase 3.5: archived 19 privacy-cleared primary source documents (`GL17`–`GL20`, `GL22`–`GL26`; 3 raw `GL21` binaries withheld offline for non-contestant privacy with SHA-256 provenance in `MANIFEST.json`), expanded canonical `history.json` to all 11 confirmed champions (`GL16`–`GL26`) with `GL22`'s corrected final runner-up note (`Carlos 39, Pablo 35`), preserved original official totals while recording independently verified non-champion-changing corrections separately, independently verified `GL23` Biden Approval (`0.46` = Rasmussen `22-Dec-23` Total Approve `46%`; proven swap in hardcoded Dec 23 workbook), and migrated `GL16`–`GL26` into D1 (`0003_historical_founding_seasons.sql` + `migrate-history.mjs`). Official `seasons/GL23`–`GL27` remain unchanged. The GL16 website entry requires complete founding records. [GL16 website coverage](scoring-and-rules.md#historical-coverage).

## P2 · Reduce repeat maintenance

**Phase 6 (approved for implementation; PRs open for independent verification).** Market and sports data automation in five PRs, including stable rebuilds (#20) and the remaining market-data criteria (#9): [plan](phase6-data-automation-plan.md). PR 6.1 addresses the re-stamping of unchanged seasons (#20): a data file’s `generated_at` changes only with its content.

**Proposed follow-up (not yet an issue).** Certification does not cover the D1 `historical_*` rows served by the Worker results API; see the [known limit](phase6-data-automation-plan.md#known-limit-and-proposed-follow-up).

**GL27 Wimbledon rough estimate (follow-up).** `wimbledon` is opted in to a [rough estimate](expected-points.md#rough-estimates-for-thin-markets) (Robert, 2026-12-09) because `KXATP-27WIM` is barely traded this far from July 2027. Strict values take over automatically once the market passes the strict rules. Review it once Wimbledon trades normally (for example after the 2027 Australian and French Opens): confirm the strict values are in use, then remove `rough_estimate` from `seasons/GL27/market_map.json`. If a picked player’s spread goes over 0.30 or their bid drops to 0 before then, the question falls back to the strict result for everyone, which excludes it while the strict sum check still fails.

**GL27 Kalshi runner-up market upgrades (follow-up).**
- **World Series (`world_series`):** Kalshi currently lists only 2026 pennant events (`KXMLBAL-26` / `KXMLBNL-26`); 2027 pennant events do not exist yet, so `world_series` uses the 4-round `knockout_rounds` estimate for now. When `KXMLBAL-27` and `KXMLBNL-27` list, switch `world_series` `runner_up` in `seasons/GL27/market_map.json` to two `wins_conference` sources using $P(\text{win pennant}) - P(\text{win World Series})$, matching `super_bowl`, `nba`, and `stanley_cup`.
- **Masters and Wimbledon (`masters`, `wimbledon`):** If Kalshi lists a 2027 top-2 market for the Masters or a finalist market for men’s Wimbledon (and quotes pass normalization), replace the `equal_to_win` / `knockout_rounds` runner-up estimates with direct market odds.
