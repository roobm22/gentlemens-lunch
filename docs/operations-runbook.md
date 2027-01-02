# Operations runbook

This is the **current, authoritative** procedure for running a Gentlemen’s Lunch season. Robert: [start here](#start-here-running-the-seasons-data). Older phase documents in [`docs/archive/`](archive/) (for example [production activation](archive/production-activation-runbook.md) and [D1 operations](archive/d1-operations.md)) are historical records of how the system was built; where they disagree, this page wins. Record every lifecycle change, release and recovery in the [operations log](operations-log.md).

Commands run from `worker/` unless shown otherwise. Production commands need the named approval **before** they run. Private files (rosters, exports, database copies, keys) stay outside the checkout in `~/.config/gentlemens-lunch/` or another private folder.

## Who does what

| Role | Holder | Notes |
| --- | --- | --- |
| Commissioner | Robert | Approves rules, reveal, settlement rulings and amendments, and [certifies results](candidate-results.md#how-robert-certifies) (account `roobm22` in [`certifiers.json`](../certifiers.json), confirmed 2026-12-09). Owns the GitHub repository. |
| Operator | Jack | Owns the Cloudflare account (Worker, D1, zone) and Resend. Runs production commands after approval. Reviews proposed results; second code owner of `results.json`, which does not let Jack certify. |
| Second operator | Robert (not yet verified) | Robert’s Cloudflare access has not been granted or rehearsed. Do not grant or change it without both maintainers’ authorization. |

## Start here: running the season’s data

**Only a result Robert certifies scores points.** Every Phase 6 automation is off until a repository variable is set (hourly prices have been on since 2026-12-12 22:25 UTC; the others are off), and none of it certifies, merges or writes a result to `main`. Kalshi odds are read only to estimate [projected standings](expected-points.md), never to score. Python commands in this section run from the repository root.

### Routine

| When | Do |
| --- | --- |
| Weekly, and after any failed run | Read the [Operations status](#operations-status) issue, or run `python3 scripts/ops_status.py`. Clear “Action needed” |
| After each event | Read the official source and [certify](#settle-and-score), whether or not anything was proposed |
| A proposed-result pull request opens | [Review it](candidate-results.md#reviewing-a-proposal), then certify or close it |
| Before a question settles | Rule on any [open interpretation](open-rule-interpretations.md) that touches it |
| Before each reveal, settlement and final | [Reveal procedure](publication-and-reveal.md#reveal-procedure); `bash scripts/release-checks.sh` |
| Each new season | Register every question in [`data_sources.json`](../data_sources.json), extend the market calendars and FOMC dates, add event dates with their sources, re-read the [provider terms](data-sources.md#result-sources-and-terms), confirm the certifier, then [activate](#activate-a-season) |

### How it works

| Topic | In short | Detail |
| --- | --- | --- |
| Data-source configuration | [`data_sources.json`](../data_sources.json), edited in a reviewed PR and checked by `python3 scripts/sources.py --check`. It holds secret **names**, never keys | [Registry](data-sources.md#registry) |
| Refresh schedule | Prices daily at 21:30 UTC (`schedule`); hourly via `mode=hourly` dispatch (`PHASE6_HOURLY_PRICES` on since 2026-12-12 22:25 UTC; isolated Cloudflare cron in PR #106 awaits token/deploy) | [Market data refresh](#market-data-refresh) · [Hourly scheduler](hourly-price-scheduler.md) |
| Freshness | Stale after 2 trading hours (stocks, indices, commodities), 2 hours (Bitcoin), 2 business days (fed funds check). A result is overdue 24 hours after its expected finish. A closed market is not stale | [Freshness](data-sources.md#freshness) |
| Backup price providers | **None is registered**: no free source’s terms clearly allow storing and showing a price. Yahoo is used, then the last valid value. A substitute needs a reviewed registry entry with the same unit and acceptable terms | [Backup providers](data-sources.md#backup-providers) |
| Provider failures and recovery | The last valid value or report is kept and badged; nothing becomes zero. Deployment continues | [Feed down](#when-the-feed-is-down) · [Result read failures](#read-failures) |
| Sports schedule and retrieval | A calendar covers all 13 event questions. Seven can be read from third parties once a key is registered; six are manual | [Sports and event results](#sports-and-event-results) · [Calendar](data-sources.md#event-calendar) |
| Candidate validation | Only a final, unambiguous report from the right season and stage is `valid`. Anything doubtful needs a person | [Candidate rules](data-sources.md#event_statusjson) |
| Proposed results and certification | A job may open a PR marked `"proposed"`, which scores nothing. Robert writes `"final"` with a certification block | [Candidate and certified results](candidate-results.md) |
| Official scoring | One scorer ([`glcore.py`](../scripts/glcore.py)) over `results.json`. A `"final"` entry without certification stops builds, deployments and archives | [Settle and score](#settle-and-score) · [Scoring inputs](scoring-and-rules.md#scoring-inputs) |
| Projected standings and expected points | Active for GL27 since 2026-12-09. **Projected** = certified points + expected points on every unsettled question (market odds for sports, today’s values for markets, 50/50 for the coin flip). Shown in the Standings leader card’s Market odds sheet and as `~pts` chips on Picks, only after the reveal. Not official | [Expected points](expected-points.md) · [Turn off](#disable-and-delete) |
| Market mapping and partial coverage | `market_map.json` names which market is which answer; only reviewed entries count. A winner-only question shows a lower bound outside every total; players are ranked only on 3 or more questions complete for everyone | [Market mapping](data-sources.md#market-mapping) · [Probabilities](data-sources.md#market-probabilities) |
| Kalshi restrictions | Written permission (2026-12-09, superseding 2026-12-04) covers read-only retrieval, derived expected points and projected standings, and naming Kalshi. Storing history and showing raw probabilities stay off; snapshots are built at deploy time and never committed | [Operations log](operations-log.md) · [Expected points](#expected-points) |
| Monitoring | One rolling GitHub issue. Editing it notifies nobody, so look. A result that needs Robert @mentions him in a comment | [Operations status](#operations-status) · [How Robert hears](candidate-results.md#how-robert-hears-about-a-result) |
| Deployment and rollback | A merge to `main` deploys the site; a revert PR undoes it. The Worker is released separately | [Deploy and roll back](#deploy-and-roll-back) |
| Backup and recovery | D1 Time Travel (7 days) for private data; Git and `archive/` for public records | [Backup and recovery](#backup-and-recovery) · [What is archived](backup-and-snapshots.md#6-phase-6-data) |

### Turn something off

Variables are under **Settings → Secrets and variables → Actions → Variables**. Record each change in the [operations log](operations-log.md).

| To stop | Do | Left to clean up |
| --- | --- | --- |
| Hourly prices | Delete `PHASE6_HOURLY_PRICES` | Nothing; the daily refresh continues ([note](#enable-or-disable-hourly-refresh)) |
| Candidate results | Delete `PHASE6_SPORTS_RESULTS` | Stored candidates stay on the site until [removed](#disable) |
| Result proposals | Delete `PHASE6_RESULT_PROPOSALS` | Close open `results/…` PRs and delete their branches |
| Operations status | Delete `PHASE6_MONITORING` | Close the issue |
| One sports provider | Delete its secret and `retrieval` entries | [football-data.org also requires removing its data](#disable) |
| Anything using Kalshi | In `data_sources.json` set every Kalshi `data_use` flag to `false` and `status` to `disabled_pending_authorization` (today `retrieval`, `publish_derived` and `name_attribution` are `true`) | [Disable and delete](#disable-and-delete) |
| Pick submissions | [Pause](#pause-or-roll-back-submissions) | |

## Lifecycle at a glance

| Step | Automatic or explicit | How |
| --- | --- | --- |
| Activation | Explicit | [Activate a season](#activate-a-season) |
| Accepting picks | Automatic between `opens_at` and the exclusive cutoff, **only from a contestant’s private invitation link** | The Worker refuses every write without a valid link for that contestant and refuses writes at and after `exclusive_cutoff_at`, even while the competition is still `open`. |
| Lock | Explicit, after the cutoff | `lifecycle.mjs --to locked` records that intake is over. The deadline is already enforced without it. |
| Reveal | **Explicit commissioner decision** | Never automatic. Locking or passing the deadline publishes nothing. [Reveal and publish](publication-and-reveal.md#reveal-procedure) |
| Settlement and scoring | Explicit per question | [Settle results](#settle-and-score) |
| Final | Explicit | `lifecycle.mjs --to final` after every question settles and the champion is recorded in `history.json` |

## Activate a season

1. Review `seasons/<ID>/season.json` in a PR: roster, questions, units, points, settlement text, `picks_close` as an exact instant such as `2026-12-09T00:00:00-05:00`. In the same PR, register every question in [`data_sources.json`](../data_sources.json) and list the season under its `seasons`; the release checks fail for an indexed season that is not `final` and not registered ([data sources](data-sources.md)). Extend the market `calendars` and FOMC dates to cover the whole season, and commit the season’s first `prices.json` and its built `site/data/prices-<ID>.json` (the workflow refuses to write back an untracked file).
2. Private roster file: every contestant needs an explicit `emailOptIn` (`true` or `false`). The importer refuses a missing value. Before any import, confirm privately that each value is the contestant’s own choice; never put addresses in Git, logs or issues. Any manual email (an invitation, a reissue or an announcement) needs its own maintainer approval and an operations-log row without recipient details.
3. Record a recovery point: `npx wrangler d1 time-travel info gentlemens-lunch-production --env production`.
4. Import (approval required): `node scripts/import-roster.mjs --file ~/.config/gentlemens-lunch/<ID>-roster.private.json --target production --ensure-competition --apply --confirm-production --time-travel-bookmark <bookmark>`.
5. Verify the configuration matches: `python3 ../scripts/rule_config.py --season <ID> --api https://api.molinagentlemen.us` must report zero drift.
6. Send invitations one contestant at a time after approval ([invitation email](#invitation-email)). Since 2026-12-04 a contestant cannot save picks without their own link, so every contestant needs a sent invitation before the cutoff.

## Monitor submissions

Use metadata only; never read answer values before the reveal. The query returns each contestant’s count of saved picks and nothing else; `worker/test/hidden-answer-privacy.spec.ts` runs it exactly as written here.

```sh
npx wrangler d1 execute gentlemens-lunch-production --env production --remote --command \
  "SELECT e.participant_id, count(*) AS answered FROM effective_predictions e
   JOIN prediction_versions v ON v.id = e.current_version_id
   WHERE e.competition_id = 'GL27' AND v.action_kind != 'withdraw' GROUP BY e.participant_id;"
```

Check delivery status in the Resend dashboard (accepted/delivered/bounced) without opening message bodies. A contestant without a working link cannot submit, so a lost or exposed link is a priority: handle it by [reissue](#reissue-a-lost-or-disclosed-invitation), which needs migration `0006` in production.

## Record approved manual picks

When a contestant submits picks off-site (for example, on paper) and the commissioner explicitly approves recording them, use the audited operator CLI (`scripts/submit-manual-picks.mjs`). It requires migration `0007_operator_manual_entry.sql` in production and records each initial pick with `action_kind = 'admin_submit'`, `action_type = 'prediction.admin_submitted'`, `actor_role = 'admin'`, `identity_assurance = 'verified_operator'`, `reason`, and `evidence_ref`.

**Rules and boundaries:**
- Only an active enrolled administrator other than the target contestant may run manual entry (no self-entry).
- Permitted only while the competition is `open` or `locked` (never `draft`, `revealed`, `settling`, `final`, or historical). Works after the cutoff while `locked` if the commissioner approved an off-site ballot.
- Initial entries only (version 1): the tool refuses to overwrite any question where the contestant already has a committed prediction.
- Keep the private JSON ballot file outside the Git repository (e.g., `~/.config/gentlemens-lunch/<season>-<player>-manual-picks.private.json`, mode `600`). The tool rejects any file inside the checkout and never prints answer values.

**First-time migration (`0007`):** Before applying `0007_operator_manual_entry.sql` to production (approval required), pause submissions (`SUBMISSIONS_PAUSED=true`), capture a Time Travel bookmark, review `npx wrangler d1 migrations list gentlemens-lunch-production --remote --env production`, apply `0007`, verify the monitoring counts are unchanged, and resume (`SUBMISSIONS_PAUSED=false`).

**Submit a manual ballot (from `worker/`):**

1. Dry-run and validate all answers against D1 question definitions (writes nothing):
   ```sh
   node scripts/submit-manual-picks.mjs \
     --file ~/.config/gentlemens-lunch/<season>-<player>-manual-picks.private.json \
     --actor jack \
     --target production
   ```
2. Record a pre-change Time Travel bookmark (`npx wrangler d1 time-travel info gentlemens-lunch-production --env production`), then apply (approval required):
   ```sh
   node scripts/submit-manual-picks.mjs \
     --file ~/.config/gentlemens-lunch/<season>-<player>-manual-picks.private.json \
     --actor jack \
     --target production --apply --confirm-production \
     --time-travel-bookmark <bookmark>
   ```
3. Verify the contestant’s answer count with the [monitoring query](#monitor-submissions) above and append the metadata-only record to the [operations log](operations-log.md).

## Lock after the deadline

```sh
node scripts/lifecycle.mjs --competition GL27 --to locked --approved-by "Robert" --reason "Deadline passed" \
  --target production --apply --confirm-production --time-travel-bookmark <bookmark>
```

Paste the printed record into the [operations log](operations-log.md). The tool never moves a deadline. Reopening (`--to open`) is refused after the cutoff.

## Pause or roll back submissions

Use this for an incident while intake is open (a bad release, suspected abuse or a data problem).

1. **Server-side stop (preferred).** Once the Worker includes the pause switch (audit PR 3), run `npx wrangler secret put SUBMISSIONS_PAUSED --env production` and enter `true`. Every write, including from stale cached pages, gets `503 SUBMISSIONS_PAUSED` (this check comes before the invitation check, so a paused Worker answers the same with or without a link). The ballot shows “Online picks are paused”. Reads keep working. Resume by setting `false`.
2. **Immediate stop with the currently deployed Worker:** `lifecycle.mjs --to locked` (before the cutoff, reopen later with `--to open`). The ballot then shows “Submissions closed”.
3. **Frontend rollback (secondary):** set `apiBaseUrl: null` in `site/config.js` through a PR. Newly loaded pages show “Online picks are temporarily unavailable”; pages already open keep calling the API, so always pair this with step 1 or 2.
4. **Bad Pages release:** revert the PR; the workflow rebuilds and redeploys. Asset URLs carry content hashes, so browsers fetch the reverted code on the next load.
5. **Bad Worker release:** `npx wrangler rollback <previous-version-id> --env production --message "<reason>"`, using the rollback ID recorded in the operations log. If the target version predates the pause switch (anything before the audit-remediation release), lock first with `lifecycle.mjs --to locked`. Rolling back to such a version would otherwise drop the pause.

## Enforce mandatory invitation links

Decision of 2026-12-04: every prediction write needs the contestant’s own private invitation link. Until the Worker with that rule is released, the live Worker still accepts tokenless writes (name selection), so the exposure continues until step 6. This is a documented procedure for the maintainer to run **with approval**; none of it is run by a pull request. **Done for GL27:** `0006` was applied and the enforcing Worker released on 2026-12-05 ([operations log](operations-log.md)). Kept for reference.

**Requirements.**

- **Migration `0006_invitation_reissue.sql` must be applied to production before the Worker that enforces links is released.** With links mandatory, reissue is the only recovery for a lost or exposed link. Without `0006` the operator’s `reissue` action returns HTTP 503, and a contestant who lost their link could not be helped. `0006` is additive (one new table and its triggers) and the older Worker ignores it, so applying it first is safe for the live Worker.
- Every contestant needs a sent invitation. The first-send path (`preview`, `send`) works without `0006`. Links issued before enforcement keep working afterwards, so send the invitations first and contestants never face a gap.
- The Worker, the migration and the Pages site ship in this order. Merging to `main` deploys Pages, and the new site shows no ballot without a link. Release the Worker right after the merge so stale cached pages stop writing as soon as possible.

Commands run from `worker/` on the operator’s computer. Time Travel rewinds the whole database, so the bookmark is for disaster recovery only (see [Backup and recovery](#backup-and-recovery)); the migration itself is additive.

1. **Recovery point.** Record the bookmark before touching the schema and write it into the [operations log](operations-log.md).

   ```sh
   npx wrangler d1 time-travel info gentlemens-lunch-production --env production
   ```

2. **Review the pending migrations.** Only `0006_invitation_reissue.sql` should be listed. Stop if anything else is pending.

   ```sh
   npx wrangler d1 migrations list gentlemens-lunch-production --remote --env production
   ```

3. **Apply `0006`** (approval required; `CI=1` skips the interactive prompt after the list above was reviewed).

   ```sh
   CI=1 npx wrangler d1 migrations apply gentlemens-lunch-production --remote --env production
   npx wrangler d1 migrations list gentlemens-lunch-production --remote --env production
   ```

   The list must now report no pending migrations. Confirm the schema without reading any private rows:

   ```sh
   npx wrangler d1 execute gentlemens-lunch-production --env production --remote --command \
     "SELECT name FROM sqlite_master WHERE name LIKE '%invitation_reissue%' ORDER BY name;"
   ```

   Expect the table `invitation_reissues`, its index and three `trg_invitation_reissue_*` triggers. If the apply fails, do not retry blindly: Wrangler applies each migration file atomically, so check the list again to see what was recorded, and restore to the step 1 bookmark only if the database is damaged.

4. **Send invitations** to every contestant ([invitation email](#invitation-email)), one at a time, after approval. Confirm each receipt in Resend. First-time `send` works on the currently live Worker. `reissue` does not: the live Worker predates it, so reissue a lost link only after step 6.

5. **Merge the PR** that enforces links, and record the merge commit (`git rev-parse --short HEAD`). Pages deploys automatically.

6. **Release the Worker** following [Release the Worker](#release-the-worker) from that commit (approval required), recording the rollback target first.

7. **Verify enforcement.** This request is refused before its body is read, so it writes nothing:

   ```sh
   curl -s -w '\n%{http_code}\n' -X POST https://api.molinagentlemen.us/api/competitions/GL27/predictions \
     -H 'Origin: https://molinagentlemen.us' -H 'Content-Type: application/json' -d '{}'
   ```

   Expect HTTP `401` with `"error":"INVITATION_REQUIRED"`. Then check `curl -s https://api.molinagentlemen.us/health`, open `https://molinagentlemen.us/#picks/GL27` and confirm the ballot says a private link is needed, and have one contestant confirm that their link still opens their ballot. Reissue any lost links now (`reissue` needs this release and `0006`). Compare the pick counts with the [monitoring query](#monitor-submissions) from before the release: existing picks must be unchanged.

8. **Log it.** Record the migration bookmark, the Worker version ID, tag and rollback ID, and the decision date in the [operations log](operations-log.md).

**Rollback.** The Worker rolls back with `npx wrangler rollback <previous-version-id> --env production --message "<reason>"`. That also restores name selection, so it needs the maintainer’s explicit approval and should only be used for an outage; follow step 5 of [Pause or roll back submissions](#pause-or-roll-back-submissions) if the target predates the pause switch. `0006` stays applied (it is additive and unused by older code). Roll back the site with a revert PR. Existing predictions, the audit chain, deadlines, scoring and reveal logic are untouched by either release.

**Questions that need the maintainer.** Whether to send or reissue invitations before the merge (recommended, so no contestant ever loses access), and which contestants have already received a link. An invitation expires at the cutoff `2026-12-09T05:00:00.000Z`, so a contestant who writes after the cutoff gets `401 INVITATION_EXPIRED` rather than `409 DEADLINE_PASSED`.

## Apply migration 0008 (invitation-link assurance)

**Status: applied and released in production on 2026-12-13 22:42–22:43 UTC** (PR #96, issue #63; `0008_invitation_link_assurance.sql` applied cleanly with pre-apply Time Travel bookmark and verified schema/counts; Worker released from verified `main` commit `fb753e7` as `c26af6e8` and resumed as `860ed01d`, [operations log](operations-log.md)). Kept below for reference. Migration `0008_invitation_link_assurance.sql` adds the `identity_assurance` level `invitation_link`, which the Worker records on every participant write made with a private invitation link.

**What it changes.** SQLite cannot alter a `CHECK` constraint in place, so `0008` repeats the table rebuild that `0007` performed in production on 2026-12-09, with the same statements in the same order. It snapshots `audit_events`, `prediction_versions`, `effective_predictions` and `idempotency_records`, recreates them with `invitation_link` added to the two `identity_assurance` `CHECK` lists, copies every row back unchanged and recreates the 4 indexes and all 14 triggers. The only trigger change is that `trg_audit_events_validate_identity_assurance` also accepts `invitation_link` for `participant` actors. Admin and system actors still cannot use it. Existing rows keep their recorded level (`self_selected`, `verified_operator`, `historical_import`) and their event hashes, so the audit chain verifies unchanged. `self_selected` stays valid, so a Worker released before this change can still write.

**Order.** Apply the migration **before** releasing the Worker that records `invitation_link`. A Worker released first refuses every participant write with `500 TRANSACTION_ABORTED` and stores nothing. No data is harmed, but no contestant can save picks until the migration is applied. Apply it while no intake is open, ideally before the next season opens, so that season's writes all carry the new level.

**Pre-apply checklist** (all required):

- [ ] **Maintainer approval** for this migration and the Worker release, recorded with the date in the [operations log](operations-log.md).
- [ ] **Not during a reveal window.** No competition is between its cutoff and a completed reveal, and no lifecycle, reveal, settlement or manual-entry operation is running.
- [ ] **Paused.** Run `npx wrangler secret put SUBMISSIONS_PAUSED --env production` and enter `true` ([Pause or roll back submissions](#pause-or-roll-back-submissions)), even if intake is closed. Do not run the invitation operator until you resume.
- [ ] **Time Travel bookmark** recorded in the operations log: `npx wrangler d1 time-travel info gentlemens-lunch-production --env production`.
- [ ] **Only `0008` pending:** `npx wrangler d1 migrations list gentlemens-lunch-production --remote --env production`. Stop if anything else is listed.
- [ ] **Before counts saved** from the verification queries below (metadata only).

Commands run from `worker/` on the operator’s computer.

1. **Save the before counts.** Run all three queries and keep the output:

   ```sh
   npx wrangler d1 execute gentlemens-lunch-production --env production --remote --command \
     "SELECT 'audit_events' AS t, count(*) AS n FROM audit_events
      UNION ALL SELECT 'prediction_versions', count(*) FROM prediction_versions
      UNION ALL SELECT 'effective_predictions', count(*) FROM effective_predictions
      UNION ALL SELECT 'idempotency_records', count(*) FROM idempotency_records;"
   npx wrangler d1 execute gentlemens-lunch-production --env production --remote --command \
     "SELECT actor_role, identity_assurance, count(*) AS n FROM audit_events GROUP BY 1, 2 ORDER BY 1, 2;"
   npx wrangler d1 execute gentlemens-lunch-production --env production --remote --command \
     "SELECT c.id, c.audit_head_seq,
        (SELECT count(*) FROM audit_events a WHERE a.competition_id = c.id) AS events,
        (SELECT a.event_hash = c.audit_head_hash FROM audit_events a WHERE a.id = c.audit_head_event_id) AS head_matches,
        (SELECT count(*) FROM audit_events a JOIN audit_events p ON p.id = a.previous_event_id
          WHERE a.competition_id = c.id AND a.previous_event_hash != p.event_hash) AS broken_links
      FROM competitions c WHERE c.audit_head_seq > 0 ORDER BY c.id;"
   ```

2. **Apply `0008`** (approval required; `CI=1` skips the interactive prompt after the list above was reviewed):

   ```sh
   CI=1 npx wrangler d1 migrations apply gentlemens-lunch-production --remote --env production
   npx wrangler d1 migrations list gentlemens-lunch-production --remote --env production
   ```

   Wrangler applies the file atomically. If it fails, do not retry blindly. Check the list to see what was recorded, and restore to the bookmark only if the database is damaged.

3. **Verify** (metadata only):

   ```sh
   npx wrangler d1 execute gentlemens-lunch-production --env production --remote --command \
     "SELECT name, instr(sql, 'invitation_link') > 0 AS widened FROM sqlite_master
      WHERE name IN ('audit_events', 'prediction_versions', 'trg_audit_events_validate_identity_assurance') ORDER BY name;"
   npx wrangler d1 execute gentlemens-lunch-production --env production --remote --command \
     "SELECT type, count(*) AS n FROM sqlite_master
      WHERE tbl_name IN ('audit_events', 'prediction_versions', 'effective_predictions', 'idempotency_records')
        AND name NOT LIKE 'sqlite_%' GROUP BY type ORDER BY type;"
   npx wrangler d1 execute gentlemens-lunch-production --env production --remote --command \
     "SELECT count(*) AS leftovers FROM sqlite_master WHERE name LIKE '_mig0008_%';"
   npx wrangler d1 execute gentlemens-lunch-production --env production --remote --command "PRAGMA foreign_key_check;"
   ```

   Expect:
   - `migrations list` reports nothing pending.
   - `widened = 1` for all three objects.
   - `index 4`, `table 4` and `trigger 13` on the rebuilt tables. The fourteenth trigger, `trg_competitions_validate_audit_head`, is on `competitions`.
   - `leftovers = 0` and an empty `foreign_key_check`.
   - The three step 1 queries return **exactly** the same output as before, with `head_matches = 1` and `broken_links = 0`.

   For a full cryptographic check of every event hash, export and verify a copy with `backup-d1.mjs` and `restore-verify.mjs` ([Backup and recovery](#backup-and-recovery)); that needs the backup key and approval.

4. **Release the Worker** from the merged commit following [Release the Worker](#release-the-worker) (approval required), recording the rollback target first.

5. **Resume** with `SUBMISSIONS_PAUSED=false`. The first participant write after the release can be confirmed without reading values: `SELECT identity_assurance, count(*) FROM prediction_versions WHERE created_at > '<release time>' AND created_by_role = 'participant' GROUP BY 1;` should show only `invitation_link` (operator manual entries keep `verified_operator` and are excluded).

6. **Log it.** Record the approval, the bookmark, the before and after counts, the Worker version ID, tag and rollback ID in the [operations log](operations-log.md).

**Rollback.**
- **Worker:** roll back as usual (`npx wrangler rollback <previous-version-id> --env production --message "<reason>"`). The older Worker writes `self_selected`, which `0008` still accepts, so the schema stays in place.
- **Schema:** there is no down migration, and `0008` stays applied. Removing `invitation_link` again would need another rebuild and would fail once any row uses it.
- **Failed or damaging apply:** if the apply damages the database, restore to the checklist bookmark ([Backup and recovery](#backup-and-recovery)). This rewinds the whole database, which is why intake is paused first. `0008` changes no stored prediction, audit event, deadline or score.

## Invitation email

Private invitations are sent one contestant at a time through Resend as **Gentlemen’s Lunch <commissioner@molinagentlemen.us>**, an unmonitored address with no personal Reply-To. Commands run from the repository root. Replace `<ID>` with the season, for example `GL28`.

### Send, revoke and reconcile


The Worker uses manual redirect handling for the Resend request. A redirect response is a permanent failure, so the Worker can never forward the API key to a redirect target. [Cloudflare redirect compatibility](https://developers.cloudflare.com/workers/configuration/compatibility-flags/#fetch-redirect-error-mode)

Production sending was set up for GL27 (domain verified in Resend, secrets stored); its history is in the [invitation setup archive](archive/invitation-email-setup.md). The operator blocks sends after D1’s competition cutoff, so confirm the season’s `picks_close` is live in D1 before inviting.

Configuration (done for GL27; repeat only to rotate a key or rebuild an environment): after authorization, store `RESEND_API_KEY`, `INVITATION_TOKEN_SECRET`, and `INVITATION_OPERATOR_TOKEN` as Cloudflare Worker secrets. Use distinct cryptographically random 32-byte base64url secrets for token derivation and operator access. Protect the invitation-token secret with the same controls as the private database, and restrict Resend dashboard access because the provider processes the email body. Apply the delivery-ledger migration under the approved recovery plan. Set `INVITATION_EMAIL_ENABLED=true` only in authorized production, after verifying domain settings and the proposed `https://api.molinagentlemen.us` API origin. Keep that flag absent for staging, reviews and local work. The operator works from any authorized computer with network access, Node and the owner-only operator key file at `~/.config/gentlemens-lunch/invitation-operator.key`.

```sh
npm run invitations:operator -- preview --competition <ID> --player CONTESTANT_ID
npm run invitations:operator -- send --competition <ID> --player CONTESTANT_ID --confirm
npm run invitations:operator -- revoke --competition <ID> --player CONTESTANT_ID --confirm
```

Preview first. The preview contains an inert example link and the current D1 cutoff. Review the HTML before confirming an individual send. The operator accepts only authenticated HTTPS CLI writes and excludes the recipient address and live token from its responses. The same payload and provider idempotency key are retained on retries. The durable ledger allows one first invitation delivery per contestant and season, independent of the [provider’s 24-hour deduplication window](https://resend.com/docs/dashboard/emails/idempotency-keys). After 22 hours without a receipt, or if the payload changes before receipt, reconcile in Resend before any manual follow-up. For a hard rejection such as HTTP 403, correct the provider setup and retry the same approval within the safe window. If the recipient or message must change, confirm in Resend that no request was accepted or remains in flight. With explicit authorization and a recovery point, revoke the old invitation, record the evidence, and have the Cloudflare operator remove only that unaccepted delivery claim. Keep the revoked invitation; a new preview and approval will create a new invitation ID and a different token. If acceptance remains uncertain, keep the claim in place and resolve the case with the maintainer. Preserve delivery records across restore; check Resend for later sends before re-enabling mail after recovery.

The invitation `To` uses the current competition roster’s `displayName` and the existing verified address. The approval covers the formatted mailbox, and the delivery digest covers the exact provider request. Generate a fresh preview for approvals created before recipient names were added. If a previous attempt used a bare address and has no recorded provider receipt, use the reconciliation procedure above. The operator blocks a retry with changed request bytes.

### Reissue a lost or disclosed invitation


Since 2026-12-04 the private link is the **only** way to save, revise or withdraw picks: there is no name-selection fallback, and a contestant without a working link sees a message to open their invitation email or contact the commissioner. A reissue is therefore the recovery path for a lost or exposed link. Use it when a contestant lost an accepted invitation or its link was disclosed to someone else, and only with explicit maintainer authorization for that contestant. A reissue sends a new invitation with a new invitation ID and token and revokes the one it replaces. A contestant who never received a first invitation, or whose first send has no receipt, needs `send` or the Resend reconciliation below, not a reissue.

A reissue needs migration `0006_invitation_reissue.sql`. **Apply `0006` to production before the Worker release that enforces mandatory links**, with separate maintainer approval and a recovery point. The exact commands, including the Time Travel bookmark, are in [Enforce mandatory invitation links](#enforce-mandatory-invitation-links). Until `0006` is applied, preview, send and revoke keep working and reissue returns HTTP 503, which would leave a contestant who lost their link unable to submit.

```sh
# If the link was disclosed, revoke it at once; the reissue can follow later.
npm run invitations:operator -- revoke --competition <ID> --player CONTESTANT_ID --confirm
# Fresh preview: prints the current invitation and the ID a reissue may replace.
npm run invitations:operator -- preview --competition <ID> --player CONTESTANT_ID
npm run invitations:operator -- reissue --competition <ID> --player CONTESTANT_ID \
  --replaces CURRENT_INVITATION_ID --reason "Contestant reported a forwarded link" --confirm
```

- **Reminder wording.** Add `--reminder` to the preview (`preview --competition <ID> --player CONTESTANT_ID --reminder`) to preview the reissue with reminder wording: subject “Gentlemen’s Lunch — Reminder: submit your <year> picks”, a reminder to submit using the link, a note that saved picks are still there, and that the new link replaces the earlier one. The reissue then sends whichever wording was previewed; the approval and any retry are bound to it. The reminder wording is only for a reissue, so a first `send` always uses the standard invitation. Using a reissue as a deadline reminder needs explicit maintainer authorization, like any reissue, and uses one of the contestant’s three reissues.
- `--replaces` must name the current invitation shown by that preview, and the reissue must use the approval from it. A stale ID, an older approval or a send approval is refused, so two operators cannot both replace the same invitation.
- The reason is stored privately in D1 with the reissue record. Keep it to one line of 4–280 characters, with no addresses or private evidence.
- The current invitation must have a Resend receipt. Without one, reconcile it first as described above. At most three reissues are allowed per contestant and competition. Reissue stops at the submission cutoff.
- Retrying the same command returns the same receipt; a retry without a receipt resends the same request with key `invitation/NEW_INVITATION_ID` inside the 22-hour safe window. A later `send` returns the current receipt and never resends a replaced invitation. `revoke` revokes the current (newest) invitation.
- Each invitation expires at the submission cutoff, so a link used after the cutoff reports an expired invitation (`401`) rather than a passed deadline (`409`).

Verify that the command printed the email ID and new invitation ID, that Resend shows the email as delivered, and that the contestant confirms the new link opens their ballot. If they still have the old link, it now reports an invalid invitation. The old invitation and its delivery record stay in D1; only their revocation time is set. Reissue records cannot be edited or deleted. A reissue that stays without a receipt past the safe window blocks further reissues for that contestant; resolve it with the maintainer after checking Resend.

### Group announcements


For a shared announcement, prepare the approved list from active, opted-in contestants in the protected roster. Pair each current `displayName` with the verified `email`. Use the reviewed announcement text and public website link. Keep the two message types separate: a private invitation link goes only in its one-person invitation, and a shared announcement contains only the approved shared `To` list and no invitation link.

`buildAnnouncementPayload` enforces both rules against the parsed protected roster. Every recipient must be an active contestant with `emailOptIn: true` in the roster for the named competition, use that roster `displayName`, and appear once. It refuses unknown, opted-out, inactive, duplicate or renamed recipients, and a roster for a different competition. It also refuses a subject, text or HTML body that contains an `#invite/` link (including URL- or HTML-encoded forms), the `X-GL-Invitation` header name, or a mixed-case 43-character value shaped like an invitation token. Errors identify recipients by position, not address. `listApprovedAnnouncementRecipients(roster, competitionId)` returns every eligible recipient. One-person invitations keep using `buildResendPayload` and are unchanged.

Every recipient sees the whole `To` list, so each named contestant’s address is disclosed to the other recipients. Approve the list on that basis. The sender is unmonitored: **Reply** goes only to that address and reaches nobody, while **Reply All** goes to every other contestant on the list. State this when the wording and recipients are approved.

```js
// Import path relative to the repository root. `roster` is the parsed protected roster JSON.
import { buildAnnouncementPayload } from "./worker/src/invitation-email.mjs";

const payload = buildAnnouncementPayload(announcement, approvedRecipients, { roster, competitionId: "GL27" });
```

Before dispatch, record the following privately, outside Git and generated files:

- A stable, unique announcement key, such as `announcement/GL27/<name>`. Use it as the Resend `Idempotency-Key` and never reuse it for a different announcement.
- The exact approved payload bytes, the approved recipient list and the payload’s SHA-256 fingerprint.
- The attempt time, written before the request leaves.

Send once through the authorized Resend client, such as the existing `sendResendInvitation({ apiKey, payload, idempotencyKey })`. Record the returned provider ID as the receipt. Once a receipt is recorded, the announcement is sent; do not retry it. If the outcome is ambiguous, such as a timeout, network failure or server error without a receipt, reconcile privately in the Resend dashboard before any other action. Retry only if Resend shows no accepted email, within Resend’s 24-hour deduplication window, using the recorded payload bytes and the same key. Use the 22-hour margin from the recorded attempt time, as for invitations. After that margin, the key may no longer prevent a duplicate. Do not retry blindly; confirm in Resend that no request was accepted or remains in flight, and resolve the case with the maintainer before any new approval. [Resend send API](https://resend.com/docs/api-reference/emails/send-email) · [Idempotency keys](https://resend.com/docs/dashboard/emails/idempotency-keys)

## Season update emails

The monthly and stretch emails to the players run from `.github/workflows/email-updates.yml`. As of 2026-12-14 17:11 UTC, all four required secrets (`EMAIL_PREVIEW_TO`, `EMAIL_REPLY_TO`, `EMAIL_RECIPIENTS`, `EMAIL_RESEND_API_KEY`) are populated and `EMAIL_UPDATES_PREVIEW` is `true` (previews to Robert and Jack each morning an email is due); family-wide sending (`EMAIL_UPDATES_SEND`) remains off (`unset`). Once `EMAIL_UPDATES_SEND` is also `true`, the previewed email goes to the family that evening unless someone opens a `hold-update` issue. Setup, settings and how to turn it off: [Season update emails](email-updates.md). The yearly order of operations: [Season cycle](season-cycle.md).

## Market data refresh

[Workflow](../.github/workflows/refresh-and-deploy.yml) · [Hourly price scheduler](hourly-price-scheduler.md) · [Sources, freshness and file format](data-sources.md)

| Mode | When | What a run does |
| --- | --- | --- |
| Daily (default) | 21:30 UTC (`schedule`) or manual dispatch (`mode=daily`) | Fetch, build, check, commit refreshed data to `main`, deploy |
| Hourly (on since 2026-12-12 22:25 UTC) | `workflow_dispatch` with `mode=hourly` (manual or via [isolated Cloudflare cron Worker](hourly-price-scheduler.md) at `:17`) | Fetch, build, check, deploy without committing to `main`; skips every job unless `PHASE6_HOURLY_PRICES == 'true'`. The 21:30 UTC daily run still commits daily |

A manual dispatch from `main` defaults to `daily` (fetches, commits and deploys); choosing `mode=hourly` fetches, checks and deploys without committing when `PHASE6_HOURLY_PRICES` is `true`. From any other branch it only validates.

### Enable or disable hourly refresh

Enabling is a maintainer decision. Before it: review Yahoo Finance’s terms ([unverified facts](data-sources.md#unverified-facts)), since hourly mode raises the request volume roughly twenty-fourfold, and confirm one daily run has succeeded since the Phase 6.2 merge.

1. **Enable:** repository **Settings → Secrets and variables → Actions → Variables**, add `PHASE6_HOURLY_PRICES` with the value `true`. Record it in the [operations log](operations-log.md).
2. **Verify** after a `mode=hourly` dispatch: all jobs succeed, the commit job is skipped, and the deployed `data/prices-<ID>.json` has a new `refresh.attempted_at` with `schedule` `hourly`.
3. **Disable:** delete the variable or set any other value. Hourly dispatches then enter `pages-hourly-off` with every job skipped. The next push or daily run deploys what is on `main`; the site says “once a day” again after the next daily run.

While hourly mode is on, `main` can be up to a day behind the site. Each run starts from the newest observation of `main` and the deployed snapshot, symbol by symbol, and a push deploy restores that newer data without fetching. So an edit to `prices.json` on `main` does not replace a newer deployed value: to discard a published value, disable hourly mode first, then merge the correction.

### Scheduled run reliability and hourly scheduler

**Observed behavior (2026-12-13, read-only run history):** GitHub Actions `schedule` triggers are best-effort and frequently delayed or dropped on low-traffic repositories. In the ~23.75 hours after `PHASE6_HOURLY_PRICES=true` was enabled on 2026-12-12 22:25 UTC, only **2 of 24** scheduled slots ran: hourly run `49078799408` (2026-12-13 06:51 UTC) and daily run `49091496520` (2026-12-13 09:14 UTC, 11h 44m after its 21:30 UTC cron). Over 2026-12-05 through 2026-12-13, scheduled refresh runs fired only 1–2 times per day and typically 5–14 hours late; `weekly-standings-snapshot.yml` (2026-12-07, run `47788846285`) and `email-updates.yml` (2026-12-13, run `49095009668`) showed the same 10–14 hour lag.

**Implemented remedy (PR #106, merged 2026-12-13 as `60ada6c` — [Hourly price scheduler](hourly-price-scheduler.md)):**

1. **Workflow dispatch mode (`refresh-and-deploy.yml`) — live & verified:** `workflow_dispatch` accepts an optional `mode` input (`daily` default, `hourly` non-committing and gated on `vars.PHASE6_HOURLY_PRICES == 'true'`), and GitHub’s duplicate best-effort `17 * * * *` cron was removed while keeping the `30 21 * * *` daily cron. Manual `mode=hourly` dispatch was verified on 2026-12-13 (run `49175244009`: `build: success`, `commit: skipped`, `deploy: success`, zero new commits on `main`).
2. **Isolated Cloudflare Worker Cron Trigger (`hourly-scheduler/`) — merged, awaiting token & deploy:** Standalone Worker `gentlemens-lunch-hourly-scheduler` (no D1 binding, no Resend or invitation secrets, no public HTTP routes; `fetch()` returns `404`). Autonomous hourly scheduling awaits provisioning a restricted fine-grained GitHub PAT (`Actions: Read and write`, `Metadata: Read-only` on `roobm22/gentlemens-lunch` only) as `GITHUB_DISPATCH_TOKEN` and deploying `hourly-scheduler/` with maintainer approval.

### Reading a run

The run summary lists each instrument’s availability, freshness, times and source, then the flags. Stale and unavailable values and flags also appear as warnings. They never fail the run (Robert, 2026-12-29): blocking the deploy would freeze everything else on the site over one old price. [Operations status](#operations-status) reports a value that is missing or over 72 hours old. A market-cap question shows no interim answer until every listed company has a market cap.

### Flags

A flag asks a person to look. Nothing is adjusted and no result is set. Flags are in `prices.json` and the run summary.

| `type` | Meaning | What to do |
| --- | --- | --- |
| `stock_split` | The feed reports a split since picks opened | Tell Robert, and adjust the picks by the split ratio before the question settles ([ruling](open-rule-interpretations.md#settled-elsewhere)). Interim projections compare the post-split price with pre-split picks. Stays while the feed reports it |
| `missing_symbol` | No quote for 24 hours (or ever) while other symbols answered | Check for delisting or a new ticker. A change of symbol needs a reviewed season and registry edit |
| `possible_ticker_change` | The feed answers with another symbol or company name | Confirm the listing. If it is only a renaming, update `provider_name` |
| `no_recent_quote` | The newest quote is over 5 days old | As for `missing_symbol` |
| `unusual_move` | Beyond the asset class’s limit since the last valid value; shown for 24 hours | Compare with a second source. A real move needs no action |
| `source_disagreement` | A second source differs by more than 2% | Compare with the official source |
| `reference_disagreement` | federalreserve.gov differs from the season’s fallback fed funds reference | None urgent: the site’s “today” value and projections already follow the Fed’s check (`observations.rate_references`). Update the fallback `reference` and `reference_text` when convenient. Operations status lists it as information only |

Thresholds are in `anomaly` in [`data_sources.json`](../data_sources.json).

### When the feed is down

- The site keeps every last valid value, and each turns Stale on its own time. Nothing needs to be done for a short outage.
- A run during a total outage records `refresh.status` `failed`. It still deploys.
- If it lasts more than a day, check whether yfinance needs an update (see [`requirements.txt`](../requirements.txt)) and whether Yahoo changed or blocked access. Do not type prices into `latest` as a substitute without recording the source and time.
- A failed fed funds check turns Stale after two business days. Read the Board’s page; if its layout changed, the parser in [`providers.py`](../scripts/providers.py) needs a fix.
- Settlement does not depend on any of this: enter results from the official source ([settle and score](#settle-and-score)).

If GitHub disabled the schedules after inactivity, re-enable the workflow under **Actions**.

### Scheduler limits

Checked on GitHub’s documentation on 2026-12-05. **GitHub cron is best effort: “hourly” is a target, not a guarantee.**

| Limit | Value | Source |
| --- | --- | --- |
| Actions minutes | Standard hosted runners are free for public repositories. (Private repositories on the Free plan would draw on included usage.) | [Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions) |
| Delayed or dropped runs | Scheduled runs can be delayed under load, notably at the start of an hour, and some queued jobs dropped | [`schedule` event](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule) |
| Inactivity | In a public repository, schedules are disabled after 60 days without repository activity. During low-activity stretches (for example July–September 2027, when no GL27 sports event settles between Wimbledon and the Ryder Cup) verify under **Actions** that scheduled workflows remain active | same page |
| Default branch only; shortest interval | 5 minutes | same page |
| Concurrent jobs | 20 on the Free plan | [Actions limits](https://docs.github.com/en/actions/reference/limits) |
| Pages deployments | The soft limit of 10 builds per hour does not apply to a custom Actions workflow; other rate limits “may apply” and are not published | [Pages limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits) |
| Pages size and bandwidth | 1 GB site; 100 GB a month, soft | same page |

One run at a time: the `pages` concurrency group keeps at most one run waiting, and a newer one replaces it. An hourly run could therefore replace a waiting daily run, which would postpone that day’s commit by a day.

**Cloudflare Worker Cron (implemented separately in PR #106, awaiting token & deploy):** The Free plan allows 5 cron triggers per account, 10 ms of CPU per invocation and 100,000 requests a day ([limits](https://developers.cloudflare.com/workers/platform/limits/)). Rather than adding a GitHub credential to the submissions Worker, PR #106 (`60ada6c`) isolates the cron trigger in a standalone Worker ([`hourly-scheduler/`](../hourly-scheduler/), [Hourly price scheduler](hourly-price-scheduler.md)) with no D1 bindings, no routes, and only a restricted Actions-only fine-grained PAT (`GITHUB_DISPATCH_TOKEN`) once provisioned and deployed. Cron changes take up to 15 minutes to apply.

## Sports and event results

[Candidate and certified results](candidate-results.md) · [Calendar, sources and states](data-sources.md#sports-events)

A step in the refresh workflow reads candidate results and flags what is due. **It is off until a maintainer sets `PHASE6_SPORTS_RESULTS`.** The calendar on the Schedule tab works without it.

### Enable

A maintainer decision, taken outside the PR that added the code.

1. Review the [terms verdicts](data-sources.md#result-sources-and-terms). Registering a key accepts that provider’s terms.
2. Register the free keys you want and add each under **Settings → Secrets and variables → Actions → Secrets**: `CFBD_API_KEY`, `BALLDONTLIE_API_KEY`, `FOOTBALL_DATA_API_KEY`. An event whose key is missing stays manual. Never commit a key.
3. Under **Variables**, add `PHASE6_SPORTS_RESULTS` with the value `true`. Record it in the [operations log](operations-log.md).
4. Dispatch the workflow from `main` and read the run summary, “Sports and event results”. Events far from their date are not read yet.
5. At the first real read of each provider (CFP: January 2027), compare the candidate with the official result and check the run for `last read failed` warnings: [the response handling is unverified](data-sources.md#what-is-not-verified).

The step runs as often as the refresh does: daily at 21:30 UTC, or also hourly if `PHASE6_HOURLY_PRICES` is on. A late-night final is therefore normally picked up the next afternoon unless hourly mode is on. An hourly run commits only when an event’s state, candidate or flags changed.

The step writes `seasons/<ID>/event_status.json` and nothing else. The workflow’s write-back refuses any change to `results.json` or `picks.json`. A failed step does not block the deployment.

### What a flag means and what to do

| Flag | Do |
| --- | --- |
| `result_due` | The event should be over. Read the official source |
| `overdue` | 24 hours on with no usable candidate. Read the official source; if the event moved, update the registry date in a reviewed PR |
| `awaiting_certification` | Robert checks the candidate against the official source and, if right, [certifies it](candidate-results.md#how-robert-certifies) |
| `manual_review` | Read the detail before certifying: a spelling, a tie, a moved date or an open interpretation |
| `postponed`, `cancelled` | Confirm with the organizer. Robert decides whether `results.json` records `"status": "postponed"` or `"cancelled"` ; either way nobody scores ([ruling](open-rule-interpretations.md#settled-elsewhere)) |
| `corrected`, `disputed` | Check the official source; certify only what it shows |

Flags appear as warnings and in the run summary. This job creates no issue or message; due, overdue and disputed results also appear in [Operations status](#operations-status) once that is enabled.

### Read failures

`last_error` and a warning name the provider and the failure; the last good observation stays. Check the key, the provider’s status and quota. Settlement never depends on the job.

### Disable

1. Delete `PHASE6_SPORTS_RESULTS` or set any other value. No source is read from the next run.
2. To remove a wrong candidate from the site, replace that event’s entry in `event_status.json` (or set `"events": {}`) in a reviewed PR. While the job is on, the next read would restore what the source says.
3. To drop a provider, also delete its secret and its `retrieval` entries. For football-data.org, remove its candidates from the site as its terms require.

## Automation gates

Four repository variables, all **off unless set to exactly `true`**, under **Settings → Secrets and variables → Actions → Variables**. Setting or deleting one is a maintainer decision; record it in the [operations log](operations-log.md). Each job also runs only from `main`.

| Variable | Turns on | Before enabling | To disable |
| --- | --- | --- | --- |
| `PHASE6_HOURLY_PRICES` | [hourly prices](#market-data-refresh) | see that section | delete it |
| `PHASE6_SPORTS_RESULTS` | [candidate results](#sports-and-event-results) | see that section | delete it |
| `PHASE6_RESULT_PROPOSALS` | daily [proposal pull requests](candidate-results.md#reviewing-a-proposal) (22:45 UTC) | `PHASE6_SPORTS_RESULTS` on; **Settings → Actions → General → Allow GitHub Actions to create and approve pull requests**; read [what that permits](candidate-results.md#what-the-gate-does-and-does-not-prevent); preferably **Automatically delete head branches** | delete it, then close open `results/…` pull requests and delete their branches |
| `PHASE6_MONITORING` | the [Operations status](#operations-status) report (every 3 hours) | nothing | delete it, then close the issue |

After enabling, dispatch the workflow from `main` (**Actions → Propose results** or **Operations status → Run workflow**) and read its summary. To see what would be proposed without enabling anything: `python3 scripts/propose_results.py --dry-run`.

The [certification check](candidate-results.md#what-the-gate-does-and-does-not-prevent) has no variable: it runs on every pull request, and branch protection decides whether it blocks.

## Repair a submission after the cutoff

A repair restores what a contestant actually submitted before the cutoff. It is never a way to enter or change a pick late. No tool does this; build one only if a real case comes up.

- **Evidence first:** the original receipt or revision, private evidence of the value before the cutoff, and the reason. Without them, there is no repair.
- **Keep the history:** append the repair with who approved it and the server’s time. Never backdate, overwrite or delete the original record or cutoff.
- **After the reveal,** Robert rules on it and it is recorded as a separate [pick correction](publication-and-reveal.md#post-reveal-pick-corrections-across-d1-re-exports), as with the two 2027 Opening Day typos.

## Operations status

[`ops_status.py`](../scripts/ops_status.py) writes one report to the run summary and keeps **one issue titled “Operations status”**. Run it by hand with `python3 scripts/ops_status.py` (data only, no network). In Actions it also reads recent runs and checks that the live site has projections, which are built at deploy time and never committed.

- **Action needed:** a person has something to do. **For information:** routine state, such as values stale between daily runs, a partial refresh, a result due within 24 hours, disabled integrations and repository size.
- The issue is opened the first time something needs action, **rewritten only when the set of actions changes**, and **automatically closed once all actions clear** so the next incident reopens it and sends a fresh GitHub notification to watchers. Pinning is attempted once; pin it by hand if the run says so.
- GitHub notifies watchers when the issue is opened or reopened and when someone comments, not when its text is edited. So each new action that appears **while the issue is open gets one comment**; one that clears and comes back is new again. #15 still has no named responder.
- **Results that need Robert** (pending certification, manual review, conflicting reports, overdue) are the exception: the first time each one appears, the job posts a comment that @mentions every certifier in [`certifiers.json`](../certifiers.json). A new comment notifies even while the issue stays open. The issue body records which ones were mentioned (`notified=` marker), so each is mentioned once; one that clears and comes back is mentioned again. Comments about operator actions (rate limits, source down, failed workflows, data size) mention nobody. [What Robert receives](candidate-results.md#how-robert-hears-about-a-result)
- The job sends no email itself: GitHub delivers the mention by its own notification settings. No contestant is contacted.

| Action | Do |
| --- | --- |
| Refresh failed, silent or value old; a market flag | [Market data refresh](#market-data-refresh) |
| Result overdue, conflicting or needing manual review | Read the official source, then [certify](candidate-results.md#how-robert-certifies) |
| Pending certification | Review the proposal; Robert certifies |
| Rate limit or source down | Check the key, quota and provider status ([read failures](#read-failures)) |
| Workflow failed or disabled | Read the run; re-run or re-enable it under **Actions**. While “Refresh, build and deploy” fails, nothing on the site updates, and market odds disappear 24 hours after the last deploy |
| Data rehearsal failed | A release check depends on live data or today’s date and will stop deployments later. Give that test a fixture ([README](../README.md#local-build-and-checks)) |
| Uncertified result | Fix `results.json`: nothing deploys until then |
| Data size | Review what grew before changing retention |

Limits: it reads `main`, so in hourly price mode it can lag the deployed values; it judges the last 30 runs of each workflow; and GitHub disables schedules, this one included, after 60 days without repository activity. A failure to read GitHub fails the run and leaves the issue unchanged.

## Expected points

**Active for GL27 since 2026-12-09** under Kalshi’s written authorization (recorded in the [operations log](operations-log.md)): read-only retrieval, derived expected points and projected standings, and attribution. Kalshi snapshots and `site/data/<ID>-projections.json` are built at Pages deploy time and never committed. How the numbers are made: [expected points](expected-points.md) and [market probabilities](data-sources.md#market-probabilities).

### Set up a new season

1. Confirm the provider’s field names, status and result values and terms against its current documentation ([assumed mapping](data-sources.md#probability-snapshot)), and that the written authorization still covers the new season.
2. Complete `seasons/<ID>/market_map.json` from the provider’s full outcome lists, check each definition against `settles`, and mark reviewed entries `verified: true`. A thinly traded market can opt in to a [rough estimate](expected-points.md#rough-estimates-for-thin-markets) only with Robert’s approval.
3. Run `python3 scripts/build.py` and `bash scripts/release-checks.sh`. Projections appear only for a **revealed** season with `publish_derived` on and a snapshot with at least one usable price.

Raw probabilities have no display code; `publish_raw` alone shows nothing.

### When projections expire

Because `site/data/<ID>-projections.json` is built ephemerally after [`release-checks.sh`](../scripts/release-checks.sh) passes and expires 24 hours after its quotes are fetched, any failed `build` job in [`refresh-and-deploy.yml`](../.github/workflows/refresh-and-deploy.yml) lasting more than 24 hours leaves the live site on the **Projected (market odds unavailable)** fallback until a green deploy runs on `main`. Check the failed workflow step first (never bypass `release-checks.sh`), fix the root cause on a feature branch, merge to `main`, and verify the deploy run or trigger a manual `Refresh prices and deploy site` dispatch. Release-check tests must use synthetic fixtures rather than asserting mutable live-season state (prices, interim standings or unsettled categories) so routine market moves or settlements cannot block refreshes.

### Disable and delete

1. Set every `data_use` flag to `false` and the `status` to `disabled_pending_authorization`. Merge. The next build removes the projections file (hiding the Market odds button, sheet and Picks chips), and the release check fails if one remains.
2. Disable any retrieval schedule and confirm it no longer runs.
3. Deploy, then confirm `data/<ID>-projections.json` returns 404 on the live site. A browser may hold a copy until it reloads.
4. Delete stored observations and any snapshot files, following the retention conditions of the permission. If D1 storage exists by then, deletion also has to cover exports, backups and the Time Travel window.
5. Check that no snapshot or projections file reached Git (`git log --all -- 'seasons/*/probability_snapshot.json' 'site/data/*-projections.json'` should be empty).
6. Record what was disabled and deleted in the [operations log](operations-log.md).

## Settle and score

1. Enter each outcome in `seasons/<ID>/results.json` with `status`, `date` and `source` after checking the official source. From GL27 on, a `"final"` entry also needs Robert’s [certification block](candidate-results.md#how-robert-certifies), or the build stops with `UNCERTIFIED_RESULT`. A [candidate or proposal](candidate-results.md) is a starting point, never the source. Cancelled or postponed questions use `"status": "cancelled"` / `"postponed"` and score zero everywhere. To change a certified value, [append a correction](candidate-results.md#correcting-a-certified-result).
2. Resolve any [open rule interpretation](open-rule-interpretations.md) with Robert before its question settles. Rule changes need a recorded [`rule_amendments` entry](publication-and-reveal.md#rule-amendments-the-change-record) with `approved_by`, `approved_at`, `reason`, `impact` and the old and new values. Definitions are frozen during intake: an amendment approved before `picks_close`, or recorded while the season is open, fails the release checks.
3. Run `python3 scripts/build.py` from the repository root. Robert rules on every “FLAGS for Robert” line; add an alias only after his ruling.
4. Run `bash scripts/release-checks.sh`, review the diff and merge.

## Deploy and roll back

**Site.** Merging to `main` builds, runs [`release-checks.sh`](../scripts/release-checks.sh) and deploys `site/` to GitHub Pages ([workflow](../.github/workflows/refresh-and-deploy.yml)); merges touching only docs, `archive/`, `worker/` or some workflow files do not. A failed check stops the release and the previous site stays up. Verify that every job succeeded and open the site.

**Roll back** with a revert PR for the bad merge; it deploys the same way. A manual workflow dispatch fetches new data, so it does not reproduce an old release. In hourly mode, [disable hourly refresh](#enable-or-disable-hourly-refresh) before reverting a price. A rollback cannot unpublish what Git history or a download already holds. Details: [publishing and recovery](#publishing-and-recovery).

**Worker.** Released and rolled back separately: [below](#release-the-worker) and [Pause or roll back submissions](#pause-or-roll-back-submissions).

### Publishing and recovery

The [Pages workflow](../.github/workflows/refresh-and-deploy.yml) has three jobs with separate permissions. `build` (read-only, no persisted Git credentials) installs the pinned [requirements](../requirements.txt), fetches prices on scheduled and manual runs, builds, runs [`release-checks.sh`](../scripts/release-checks.sh) and the live rule-drift comparison, and uploads the Pages artifact. `commit` (contents write, scheduled and manual runs only) copies the checked data files and pushes the bot commit. `deploy` (Pages and identity token) runs only after both succeed or the commit is skipped. A failed check stops the release before any commit or deployment. What each part installs, and how to upgrade and review it: [dependencies and security review](dependencies.md).

| Event | Effect |
| --- | --- |
| Push to a feature branch or PR | No Pages run. [Worker & D1 CI](../.github/workflows/worker-ci.yml) runs the tests, the publication gate and an artifact inspection read-only. |
| Maintainer push or merged PR to `main` | Build from committed inputs, check, deploy. No price fetch or write-back. In hourly mode, first restore newer prices from the deployed site. |
| Daily at 21:30 UTC or manual dispatch (`mode=daily`) | Fetch, build, check, commit refreshed `seasons/*/prices.json` and `site/data`, deploy. Manual daily dispatch is a publishing operation. |
| Hourly dispatch (`mode=hourly`), only when `PHASE6_HOURLY_PRICES` is `true` | Fetch, build, check, deploy without committing to `main` (manual or via [isolated Cloudflare cron](hourly-price-scheduler.md)). Otherwise every job is skipped. |

In `site/data/`, `generated_at` is the time a file’s content last changed, not the time of the last build or deployment. A rebuild of unchanged inputs writes nothing, so a refresh commit contains only the files whose data changed, and the build log lists them. Market retrieval times (`prices_as_of`) are data and change with the prices. To check when the site was deployed, use the workflow run.

A push using the standard `GITHUB_TOKEN` does not start another push workflow. [GitHub token behavior](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow#triggering-a-workflow-from-a-workflow)

**Verify a publish.** Identify the run for the intended source commit and confirm all three jobs. For a refresh, check its bot commit and price coverage. Open the deployed index, season payloads and printable sheets. Check GL26 totals and title against the approved record.

**Recover a bad publish.** Find the last good deployment and its commit. Compare intervening main and bot commits to identify the bad inputs or site files. Prepare a focused revert on a feature branch, preserve subsequent valid changes, rebuild and inspect the complete output. A reviewed revert merged to `main` takes the ordinary deployment path. Verify the resulting run, payloads and standings again. Manual dispatch fetches new data and is unsuitable for reproducing an old deployment. A site rollback cannot retract public Git history or downloaded artifacts. For a disclosure, alert the maintainers privately and review exposed copies, logs and artifacts separately.

## Review and merge

- **GitHub Actions** runs the deterministic release checks (`scripts/release-checks.sh`). A failed required check prevents publication. PR validation needs read access only.
- **AI review** is optional advisory feedback. CodeRabbit or another compatible reviewer may be evaluated later. Deterministic tests and maintainer approval remain required independently of AI feedback.
- **Human maintainers.** The owner and authorized collaborator review the PR diff, validation results and any decision affecting the competition before merge. Changes to official scores, champions, deadlines, submission acceptance or prediction release require explicit maintainer authorization recorded with the change.
- **Recommended main ruleset.** Block force pushes and restrict branch deletion. Once CI exists, consider requiring its successful checks for merge. Verify that the scheduled workflow can still perform its authorized, validated updates with limited permissions. Record active protections only after checking GitHub.

## Release the Worker

Every production Worker release ties a Cloudflare version to a Git commit.

1. Merge the change to `main`. Note the commit: `git rev-parse --short HEAD`.
2. From a clean checkout of that commit: `npm ci && npm run typecheck && npm run test`.
   Then confirm no migration is pending: `npx wrangler d1 migrations list gentlemens-lunch-production --remote --env production`. If one is listed, **stop**: apply it first through its own approved procedure (for `0008`, [Apply migration 0008](#apply-migration-0008-invitation-link-assurance)). From the merge of `0008` onward, a Worker released before it is applied refuses every participant write.
3. Record the current version as the rollback target: `npx wrangler deployments list --env production | head -20`.
4. Deploy (approval required): `npx wrangler deploy --env production --tag "$(git rev-parse --short HEAD)" --message "<PR number and summary>"`.
5. Verify `curl -s https://api.molinagentlemen.us/health` and that `npx wrangler versions list --env production` shows the new tag. Record the version ID, tag and rollback ID in the operations log.
6. Secrets are changed with `wrangler secret put`, which creates a new version from the current code; log it as a secret change.

The [operations log](operations-log.md#releases) records the verified current state.

## Backup and recovery

**What exists.** Cloudflare D1 Time Travel restores the whole production database to any minute in the last **7 days** (Free plan). This is the only copy of private data (addresses, unrevealed picks, version history, audit chain). Monthly public backups and weekly snapshots in `archive/` keep public records indefinitely. **Accepted risk:** an error noticed after 7 days, or loss of the Cloudflare account, leaves no independent private copy. Robert and Jack accepted this in Phase 4; reconfirm it each season and agree the tolerable loss and downtime.

**Optional improvement (needs approval; not implemented).** Before the reveal and at settlement, the operator can make an encrypted export with `backup-d1.mjs` and keep it in a second private place both maintainers control. This changes custody, so it needs both maintainers’ agreement.

**Restore procedure (approval required for every production step):**

Prerequisites: a 32-byte backup key in a private file (`export GL_BACKUP_KEY_FILE=~/.config/gentlemens-lunch/backup.key`, mode `600`) and an owner-only folder for decrypted copies (`mkdir -m 700 ~/gl-private`).

1. **Freeze.** Turn on `SUBMISSIONS_PAUSED` ([above](#pause-or-roll-back-submissions)). This stops prediction writes and private-link resolution. Do not run the invitation operator (send, revoke or reissue) until step 9. Note the time.
2. **Pre-restore copy.** Run `node scripts/backup-d1.mjs --env production --reason pre-maintenance`, then `node scripts/restore-verify.mjs --manifest <manifest> --keep-restored-db ~/gl-private/pre-restore.sqlite`. Continue only if verification succeeds.
3. **Choose the target.** Find the bookmark just before the damage: `npx wrangler d1 time-travel info gentlemens-lunch-production --env production --timestamp=<UTC time>`.
4. **Restore.** Run `npx wrangler d1 time-travel restore gentlemens-lunch-production --env production --bookmark=<target>`. Record the **previous bookmark the restore prints**. That is the undo point, because it includes everything up to the restore. Log the target and previous bookmarks.
5. **List what was dropped.** Export and decrypt the restored database the same way to `~/gl-private/restored.sqlite`, then run `node scripts/recovery-diff.mjs --before ~/gl-private/pre-restore.sqlite --after ~/gl-private/restored.sqlite`. Omit `--competition` so every competition is covered.
6. **Re-revoke first.** For every invitation in `revocationsLostAfterRestore`, set `revoked_at` again: `UPDATE participant_invitations SET revoked_at = '<original revoked_at>' WHERE id = '<id>' AND revoked_at IS NULL;`. Run it through `wrangler d1 execute --remote` after approval. Then confirm the query `SELECT id FROM participant_invitations WHERE id IN (<ids>) AND revoked_at IS NULL` returns nothing. Restore any reissue chain that the restore dropped (`invitation_reissues`) the same way, or reissue again after resuming.
7. **Reconcile.**
   - **Later valid submissions.** Before the cutoff, ask those contestants to resubmit. After the cutoff, use an evidenced repair only with maintainer approval ([rules](#repair-a-submission-after-the-cutoff)).
   - **Delivery receipts.** Compare with Resend metadata and record missing receipts.
   - **Undo.** If the restore was wrong, restore to the previous bookmark from step 4.
8. **Verify before resuming.**
   - Audit chain: run `restore-verify.mjs` on a fresh export.
   - Contestant and question counts.
   - The rule-drift check.
   - The step 6 revocation query.
   - The public API health.
9. **Resume.** Set `SUBMISSIONS_PAUSED` to `false`. Check that a revoked synthetic or known-revoked link is refused, then log the recovery.

Rehearse with synthetic data only: `npm run test:ops` covers the restore diff, lifecycle tool and encrypted export/verify drills.
