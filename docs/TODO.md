# Maintainer backlog

Open work only, reviewed on 2026-12-13. Finished work is recorded in the [operations log](operations-log.md) and [`docs/archive/`](archive/); the November review that started this list is in [archive/maintainer-review-2026-11.md](archive/maintainer-review-2026-11.md).

**Done since the last review:** GL27 revealed with Robert’s authorization (2026-12-09) and made the default season; starting prices recorded (2026-12-12, 12/8 closes, Bitcoin at 4:00 pm ET); migration `0006` and link enforcement live in production (2026-12-05); the publication gate, release checks and synthetic reveal rehearsal; the native scoring suite (`test_scoring_integrity.py`), the frozen GL26 award baseline (PR #93) and the GL25 workbook test on the archived copy; the input data contract in the release checks; Phase 6 (#67–#71, #79) merged, with hourly prices on since 2026-12-12; `roobm22` confirmed as certifier (2026-12-09); the historical archive reconciliation (GL16–GL26).

## P0 · Production and setup steps

- **Migration `0008` and a Worker release (Jack).** PR #96 (invitation-link assurance, issue #63) was merged on 2026-12-12 and **verified not applied / not released on 2026-12-13** (only `0008` pending in production D1; `sqlite_master` `widened = 0`; live Worker is still `3fb33c92` over tag `27b8ac1`, PR #72). Production still needs the migration and the matching Worker release, in that order, with explicit maintainer approval ([procedure](operations-runbook.md#apply-migration-0008-invitation-link-assurance)); until `0008` is applied, a Worker released from `main` refuses participant writes. Safe to schedule while intake is closed, before GL28 opens. Record both in the [operations log](operations-log.md).
- **Season update emails ([#99](https://github.com/roobm22/gentlemens-lunch/issues/99)).** Built and merged (PR #98), GL27 schedule confirmed by Robert (2026-12-12), `EMAIL_PREVIEW_TO` and `EMAIL_REPLY_TO` set, offline tests (15/15) and `--dry-run` verified (2026-12-13). Still off (`EMAIL_UPDATES_PREVIEW` and `EMAIL_UPDATES_SEND` unset). Private prerequisites before turning on:
  1. Sending-only Resend API key for `molinagentlemen.us` → `EMAIL_RESEND_API_KEY` (Jack/Robert off-GitHub; never in a public thread).
  2. Opted-in family list → `EMAIL_RECIPIENTS` (needs Mike’s email address and verified email consent per [#62](https://github.com/roobm22/gentlemens-lunch/issues/62), shared privately).
  3. Optional `ANTHROPIC_API_KEY` for commentary (falls back cleanly without it).
  4. Enable `EMAIL_UPDATES_PREVIEW=true` first, verify a dry-run/preview, then enable `EMAIL_UPDATES_SEND=true`. Note: `email-updates.yml` experiences GitHub cron lag (observed ~11h late on 2026-12-13 run `49095009668`), mitigated by its built-in 1–2 day catch-up window. The first monthly email is due 2026-12-31.
- **Hourly price refresh reliability ([#102](https://github.com/roobm22/gentlemens-lunch/issues/102)).** First hourly run (`49078799408`, 2026-12-13 06:51 UTC) and daily run (`49091496520`, 2026-12-13 09:14 UTC) succeeded and are logged in [operations-log.md](operations-log.md), but GitHub only fired 2 of 24 expected scheduled slots in ~24 hours. Decide whether to accept best-effort cadence or authorize the [external-clock remedy](operations-runbook.md#scheduled-run-reliability-and-proposed-external-clock-remedy) (`mode` dispatch input + isolated cron Worker + fine-grained Actions-only PAT).
- **First scheduled runs after remediation ([#61](https://github.com/roobm22/gentlemens-lunch/issues/61)).** Daily refresh (`49091496520`, commit `fb753e7`) and weekly snapshot (`47788846285`, 2026-12-07) are confirmed; monthly public backup (1st, 03:00 UTC; next due 2027-01-01) remains pending.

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
- **Close or narrow finished issues (reviewed 2026-12-13; maintainer action needed to close/edit on GitHub):**
  - **Ready to close:** `#20` (confirmed in production by `fb753e7` / run `49091496520`, touching only GL27 files and leaving GL17–GL26 untouched), `#65` (live Kalshi expected points verified in production after PR #79 and unified in PR #83/#84; only optional visual sign-off noted).
  - **Narrow rather than close:** `#5` (GL26 baseline merged in #93, but Molina cross-project comparison awaits approved evidence), `#9` (retention/freshness merged in #68 and confirmed on scheduled runs, but two open decisions remain: failing release checks on stale quotes and top-market-cap coverage threshold), `#12` (certification gate live and `roobm22` confirmed, but branch protection #13 and the D1 `historical_*` Worker guard before GL27 finalization remain), `#61` (daily refresh and weekly snapshot confirmed; monthly backup on 1st at 03:00 UTC still pending).
  - Also review `#3`, `#6`, `#10`, `#11`, `#16`, `#17`, `#19` (addressed once the season-switch race PR merges), and `#63` (keep open until migration `0008` and Worker release ship).

## P2 · Follow-ups

- **Certification and D1 history.** Certification does not cover the D1 `historical_*` rows served by the Worker results API; see the [known limit](archive/phase6-data-automation-plan.md#known-limit-and-proposed-follow-up). Needs a Worker release before GL27 is finalized if that endpoint is ever used.
- **Automated sports candidates and proposals** stay off (`PHASE6_SPORTS_RESULTS`, `PHASE6_RESULT_PROPOSALS`, `PHASE6_MONITORING`). Turning them on needs the provider key and terms decisions in the [Phase 6 plan](archive/phase6-data-automation-plan.md#optional-secrets).
- **Fed funds fallback.** The site follows the federalreserve.gov check since PR #100; `season.json`’s GL27 `reference` (4.00) is only a fallback and raises a disagreement flag until updated.
- **GL27 Wimbledon rough estimate.** `wimbledon` is opted in to a [rough estimate](expected-points.md#rough-estimates-for-thin-markets) (Robert, 2026-12-09) because `KXATP-27WIM` is barely traded this far from July 2027. Strict values take over automatically once the market passes the strict rules. Review it once Wimbledon trades normally (for example after the 2027 Australian and French Opens): confirm the strict values are in use, then remove `rough_estimate` from `seasons/GL27/market_map.json`. If a picked player’s spread goes over 0.30 or their bid drops to 0 before then, the question falls back to the strict result for everyone, which excludes it while the strict sum check still fails.
- **GL27 Kalshi runner-up market upgrades.**
  - **World Series (`world_series`):** Kalshi lists only 2026 pennant events (`KXMLBAL-26` / `KXMLBNL-26`), so `world_series` uses the 4-round `knockout_rounds` estimate. When `KXMLBAL-27` and `KXMLBNL-27` list, switch `world_series` `runner_up` in `seasons/GL27/market_map.json` to two `wins_conference` sources using $P(\text{win pennant}) - P(\text{win World Series})$, matching `super_bowl`, `nba` and `stanley_cup`.
  - **Masters and Wimbledon (`masters`, `wimbledon`):** if Kalshi lists a 2027 top-2 market for the Masters or a finalist market for men’s Wimbledon (and quotes pass normalization), replace the `equal_to_win` / `knockout_rounds` runner-up estimates with direct market odds.
- **Kalshi storage permission.** Storing observation history and showing raw probabilities are not permitted; nothing needs them today ([outstanding requirements](archive/phase6-data-automation-plan.md#outstanding-authorization-requirements)).
