# Maintainer backlog

Open work only, reviewed on 2026-12-12. Finished work is recorded in the [operations log](operations-log.md) and [`docs/archive/`](archive/); the November review that started this list is in [archive/maintainer-review-2026-11.md](archive/maintainer-review-2026-11.md).

**Done since the last review:** GL27 revealed with Robert’s authorization (2026-12-09) and made the default season; starting prices recorded (2026-12-12, 12/8 closes, Bitcoin at 4:00 pm ET); migration `0006` and link enforcement live in production (2026-12-05); the publication gate, release checks and synthetic reveal rehearsal; the native scoring suite (`test_scoring_integrity.py`), the frozen GL26 award baseline (PR #93) and the GL25 workbook test on the archived copy; the input data contract in the release checks; Phase 6 (#67–#71, #79) merged, with hourly prices on since 2026-12-12; `roobm22` confirmed as certifier (2026-12-09); the historical archive reconciliation (GL16–GL26).

## P0 · Production and setup steps

- **Migration `0008` and a Worker release (Jack).** PR #96 (invitation-link assurance, issue #63) was merged on 2026-12-12. Production still needs the migration and the matching Worker release, in that order ([procedure](operations-runbook.md#apply-migration-0008-invitation-link-assurance)); until `0008` is applied, a Worker released from `main` refuses participant writes. Record both in the [operations log](operations-log.md).
- **Season update emails.** Built and merged (PR #98) but off ([setup](email-updates.md#settings)). Still needed: `EMAIL_RESEND_API_KEY` (asked of Jack in [#99](https://github.com/roobm22/gentlemens-lunch/issues/99)), `EMAIL_RECIPIENTS` (waiting on Mike’s address), optionally `ANTHROPIC_API_KEY`; then set `EMAIL_UPDATES_PREVIEW` and `EMAIL_UPDATES_SEND`. The first monthly email is due 2026-12-31.
- **Confirm the first hourly price run** (enabled 2026-12-12 22:25 UTC) and note it in the operations log ([verify step](operations-runbook.md#enable-or-disable-hourly-refresh)).
- **First scheduled runs after remediation** ([#61](https://github.com/roobm22/gentlemens-lunch/issues/61)): confirm the daily refresh, weekly snapshot and monthly backup.

## P0 · Rulings Robert owes

- The open [GL27 rule interpretations](open-rule-interpretations.md#needs-a-ruling): exceptional cancellations, corporate actions, Fed funds timing, no 2027 MLB season, the market-cap ranking source, and a conditional Supreme Court retirement. Each needs a ruling before its question settles.
- The official source for `scotus` ([data sources](data-sources.md#settlement-sources)).

## P1 · Recovery and repository settings

- **Recovery rehearsal** ([#15](https://github.com/roobm22/gentlemens-lunch/issues/15)): rehearse staging, a migration, monitoring and a rollback for Pages, the Worker and D1, including a revert verified as in the [recovery procedure](operations-runbook.md#publishing-and-recovery). Robert’s Cloudflare access as second operator is not granted or rehearsed.
- **Branch protection** ([#13](https://github.com/roobm22/gentlemens-lunch/issues/13)): protect `main` while keeping the bot’s price, snapshot and backup pushes; this also makes the certification check binding. Then confirm the effective rules and the next bot update.
- **Email consent before any new roster import** ([#62](https://github.com/roobm22/gentlemens-lunch/issues/62)).
- **HSTS** for the domain ([#64](https://github.com/roobm22/gentlemens-lunch/issues/64)), a zone-owner decision.

## P1 · Records and definitions

- **Molina comparison** ([#5](https://github.com/roobm22/gentlemens-lunch/issues/5)): the GL26 baseline is frozen, but the comparison with the separate Molina record (Bitcoin instant, ranking-question ties, title rule) needs evidence approved for review. Until then the published Lunch ruling stands ([details](scoring-and-rules.md#the-2026-record)).
- **One authoritative question definition** ([#7](https://github.com/roobm22/gentlemens-lunch/issues/7)): `season.json` feeds the printable sheet, the Worker and the site, and the rule-drift check (`rule_config.py`) and input contract cover D1 against `season.json`. Stable choice and ranking IDs are [assessed, not built](publication-and-reveal.md#stable-choice-and-ranking-ids-assessment-not-built).
- **Close or narrow finished issues.** Several open GitHub issues describe work that has since merged (for example #3, #6, #9–#12, #16, #20, #65). Review each against `main` and close it or narrow it to what is left.

## P2 · Follow-ups

- **Certification and D1 history.** Certification does not cover the D1 `historical_*` rows served by the Worker results API; see the [known limit](phase6-data-automation-plan.md#known-limit-and-proposed-follow-up). Needs a Worker release before GL27 is finalized if that endpoint is ever used.
- **Automated sports candidates and proposals** stay off (`PHASE6_SPORTS_RESULTS`, `PHASE6_RESULT_PROPOSALS`, `PHASE6_MONITORING`). Turning them on needs the provider key and terms decisions in the [Phase 6 plan](phase6-data-automation-plan.md#optional-secrets).
- **Fed funds fallback.** The site follows the federalreserve.gov check since PR #100; `season.json`’s GL27 `reference` (4.00) is only a fallback and raises a disagreement flag until updated.
- **GL27 Wimbledon rough estimate.** `wimbledon` is opted in to a [rough estimate](expected-points.md#rough-estimates-for-thin-markets) (Robert, 2026-12-09) because `KXATP-27WIM` is barely traded this far from July 2027. Strict values take over automatically once the market passes the strict rules. Review it once Wimbledon trades normally (for example after the 2027 Australian and French Opens): confirm the strict values are in use, then remove `rough_estimate` from `seasons/GL27/market_map.json`. If a picked player’s spread goes over 0.30 or their bid drops to 0 before then, the question falls back to the strict result for everyone, which excludes it while the strict sum check still fails.
- **GL27 Kalshi runner-up market upgrades.**
  - **World Series (`world_series`):** Kalshi lists only 2026 pennant events (`KXMLBAL-26` / `KXMLBNL-26`), so `world_series` uses the 4-round `knockout_rounds` estimate. When `KXMLBAL-27` and `KXMLBNL-27` list, switch `world_series` `runner_up` in `seasons/GL27/market_map.json` to two `wins_conference` sources using $P(\text{win pennant}) - P(\text{win World Series})$, matching `super_bowl`, `nba` and `stanley_cup`.
  - **Masters and Wimbledon (`masters`, `wimbledon`):** if Kalshi lists a 2027 top-2 market for the Masters or a finalist market for men’s Wimbledon (and quotes pass normalization), replace the `equal_to_win` / `knockout_rounds` runner-up estimates with direct market odds.
- **Kalshi storage permission.** Storing observation history and showing raw probabilities are not permitted; nothing needs them today ([outstanding requirements](phase6-data-automation-plan.md#outstanding-authorization-requirements)).
