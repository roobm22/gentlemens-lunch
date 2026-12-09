# Operations runbook

This is the **current, authoritative** procedure for running a Gentlemen’s Lunch season. Robert: [start here](#start-here-running-the-seasons-data). Older phase documents ([production activation](production-activation-runbook.md), [D1 operations](d1-operations.md)) are historical records of how the system was built; where they disagree, this page wins. Record every lifecycle change, release and recovery in the [operations log](operations-log.md).

Commands run from `worker/` unless shown otherwise. Production commands need the named approval **before** they run. Private files (rosters, exports, database copies, keys) stay outside the checkout in `~/.config/gentlemens-lunch/` or another private folder.

## Who does what

| Role | Holder | Notes |
| --- | --- | --- |
| Commissioner | Robert | Approves rules, reveal, settlement rulings and amendments, and [certifies results](candidate-results.md#how-robert-certifies) (account in [`certifiers.json`](../certifiers.json), **to be confirmed**). Owns the GitHub repository. |
| Operator | Jack | Owns the Cloudflare account (Worker, D1, zone) and Resend. Runs production commands after approval. Reviews proposed results; second code owner of `results.json`, which does not let Jack certify. |
| Second operator | Robert (not yet verified) | Robert’s Cloudflare access has not been granted or rehearsed. Do not grant or change it without both maintainers’ authorization. |

## Start here: running the season’s data

**Only a result Robert certifies scores points.** Every Phase 6 automation is off until a repository variable is set, none of it certifies, merges or writes a result to `main`, and nothing uses Kalshi. Python commands in this section run from the repository root.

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
| Refresh schedule | Prices daily at 21:30 UTC; also hourly at :17 only when enabled. GitHub may delay or drop a run | [Market data refresh](#market-data-refresh) |
| Freshness | Stale after 2 trading hours (stocks, indices, commodities), 2 hours (Bitcoin), 2 business days (fed funds check). A result is overdue 24 hours after its expected finish. A closed market is not stale | [Freshness](data-sources.md#freshness) |
| Backup price providers | **None is registered**: no free source’s terms clearly allow storing and showing a price. Yahoo is used, then the last valid value. A substitute needs a reviewed registry entry with the same unit and acceptable terms | [Backup providers](data-sources.md#backup-providers) |
| Provider failures and recovery | The last valid value or report is kept and badged; nothing becomes zero. Deployment continues | [Feed down](#when-the-feed-is-down) · [Result read failures](#read-failures) |
| Sports schedule and retrieval | A calendar covers all 13 event questions. Seven can be read from third parties once a key is registered; six are manual | [Sports and event results](#sports-and-event-results) · [Calendar](data-sources.md#event-calendar) |
| Candidate validation | Only a final, unambiguous report from the right season and stage is `valid`. Anything doubtful needs a person | [Candidate rules](data-sources.md#event_statusjson) |
| Proposed results and certification | A job may open a PR marked `"proposed"`, which scores nothing. Robert writes `"final"` with a certification block | [Candidate and certified results](candidate-results.md) |
| Official scoring | One scorer ([`glcore.py`](../scripts/glcore.py)) over `results.json`. A `"final"` entry without certification stops builds, deployments and archives | [Settle and score](#settle-and-score) · [Scoring inputs](maintainer-notes.md#scoring-inputs) |
| Projected standings | On the site, “projected” standings add what the scorer would award on today’s market values (and any result marked `"live"`). They are not official | [README](../README.md#where-to-make-a-change) |
| Expected points (disabled) | Dormant Market odds sheet (in the Standings leader card) and inline `~pts` / `≥pts` Picks chips (no extra tab): points × chance, e.g. 5 × 0.23 + 3 × 0.14 = 1.57. Only after the reveal | [Plain explanation](expected-points.md) |
| Market mapping and partial coverage | `market_map.json` names which market is which answer; only reviewed entries count. A winner-only question shows a lower bound outside every total; players are ranked only on 3 or more questions complete for everyone | [Market mapping](data-sources.md#market-mapping) · [Probabilities](data-sources.md#market-probabilities) |
| Kalshi restrictions | Written permission covers **hourly read-only retrieval only**. Storing, publishing anything derived, showing probabilities and naming Kalshi on the site are not covered, and nothing built retrieves | [Gate 0](phase6-data-automation-plan.md#gate-0-authorization-to-use-the-data) · [To enable or delete](#expected-points-disabled) |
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
| Anything using Kalshi | In `data_sources.json` keep `retrieval`, `store_history`, `publish_derived`, `publish_raw` and `name_attribution` `false` and `status` `disabled_pending_authorization` (today’s state) | If ever enabled: [disable and delete](#disable-and-delete) |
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
2. Private roster file: every contestant needs an explicit `emailOptIn` (`true` or `false`). The importer refuses a missing value.
3. Record a recovery point: `npx wrangler d1 time-travel info gentlemens-lunch-production --env production`.
4. Import (approval required): `node scripts/import-roster.mjs --file ~/.config/gentlemens-lunch/<ID>-roster.private.json --target production --ensure-competition --apply --confirm-production --time-travel-bookmark <bookmark>`.
5. Verify the configuration matches: `python3 ../scripts/rule_config.py --season <ID> --api https://api.molinagentlemen.us` must report zero drift.
6. Send invitations one contestant at a time after approval ([invitation email](invitation-email.md)). Since 2026-12-04 a contestant cannot save picks without their own link, so every contestant needs a sent invitation before the cutoff.

## Monitor submissions

Use metadata only; never read answer values before the reveal.

```sh
npx wrangler d1 execute gentlemens-lunch-production --env production --remote --command \
  "SELECT participant_id, count(*) AS answered FROM effective_predictions e
   JOIN prediction_versions v ON v.id = e.current_version_id
   WHERE e.competition_id = 'GL27' AND v.action_kind != 'withdraw' GROUP BY participant_id;"
```

Check delivery status in the Resend dashboard (accepted/delivered/bounced) without opening message bodies. A contestant without a working link cannot submit, so a lost or exposed link is a priority: handle it by [reissue](invitation-email.md#reissue-a-lost-or-disclosed-invitation), which needs migration `0006` in production.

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

Decision of 2026-12-04: every prediction write needs the contestant’s own private invitation link. Until the Worker with that rule is released, the live Worker still accepts tokenless writes (name selection), so the exposure continues until step 6. This is a documented procedure for the maintainer to run **with approval**. Nothing here has been run, and none of it is run by a pull request.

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

4. **Send invitations** to every contestant ([invitation email](invitation-email.md)), one at a time, after approval. Confirm each receipt in Resend. First-time `send` works on the currently live Worker. `reissue` does not: the live Worker predates it, so reissue a lost link only after step 6.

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

**Status: not applied in production.** Migration `0008_invitation_link_assurance.sql` (issue #63) adds the `identity_assurance` level `invitation_link`, which the Worker records on every participant write made with a private invitation link. Until it is applied and that Worker is released, production keeps storing link writes as `self_selected`. This is a documented procedure for the maintainer to run **with approval**. A pull request runs none of it.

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

5. **Resume** with `SUBMISSIONS_PAUSED=false`. The first participant write after the release can be confirmed without reading values: `SELECT identity_assurance, count(*) FROM prediction_versions WHERE created_at > '<release time>' GROUP BY 1;` should show only `invitation_link`.

6. **Log it.** Record the approval, the bookmark, the before and after counts, the Worker version ID, tag and rollback ID in the [operations log](operations-log.md).

**Rollback.**
- **Worker:** roll back as usual (`npx wrangler rollback <previous-version-id> --env production --message "<reason>"`). The older Worker writes `self_selected`, which `0008` still accepts, so the schema stays in place.
- **Schema:** there is no down migration, and `0008` stays applied. Removing `invitation_link` again would need another rebuild and would fail once any row uses it.
- **Failed or damaging apply:** if the apply damages the database, restore to the checklist bookmark ([Backup and recovery](#backup-and-recovery)). This rewinds the whole database, which is why intake is paused first. `0008` changes no stored prediction, audit event, deadline or score.

## Market data refresh

[Workflow](../.github/workflows/refresh-and-deploy.yml) · [Sources, freshness and file format](data-sources.md)

| Mode | When | What a scheduled run does |
| --- | --- | --- |
| Daily (default) | 21:30 UTC | Fetch, build, check, commit refreshed data to `main`, deploy |
| Hourly (off until enabled) | also at 17 minutes past each hour | Fetch, build, check, deploy. Commits only when it raised a new flag; the 21:30 run still commits daily |

A manual dispatch from `main` fetches, commits and deploys in either mode. From any other branch it only validates.

### Enable or disable hourly refresh

Enabling is a maintainer decision. Before it: review Yahoo Finance’s terms ([unverified facts](data-sources.md#unverified-facts)), since hourly mode raises the request volume roughly twenty-fourfold, and confirm one daily run has succeeded since the Phase 6.2 merge.

1. **Enable:** repository **Settings → Secrets and variables → Actions → Variables**, add `PHASE6_HOURLY_PRICES` with the value `true`. Record it in the [operations log](operations-log.md).
2. **Verify** after the next run at `:17`: all jobs succeed, the commit job is skipped, and the deployed `data/prices-<ID>.json` has a new `refresh.attempted_at` with `schedule` `hourly`.
3. **Disable:** delete the variable or set any other value. Hourly runs then appear in Actions with every job skipped. The next push or daily run deploys what is on `main`; the site says “once a day” again after the next daily run.

While hourly mode is on, `main` can be up to a day behind the site. Each run starts from the newest observation of `main` and the deployed snapshot, symbol by symbol, and a push deploy restores that newer data without fetching. So an edit to `prices.json` on `main` does not replace a newer deployed value: to discard a published value, disable hourly mode first, then merge the correction.

### Reading a run

The run summary lists each instrument’s availability, freshness, times and source, then the flags. Stale and unavailable values and flags also appear as warnings. They never fail the run.

### Flags

A flag asks a person to look. Nothing is adjusted and no result is set. Flags are in `prices.json` and the run summary.

| `type` | Meaning | What to do |
| --- | --- | --- |
| `stock_split` | The feed reports a split since picks opened | Tell Robert ([open interpretation 4](open-rule-interpretations.md)) before the question settles. Interim projections compare the post-split price with pre-split picks. Stays while the feed reports it |
| `missing_symbol` | No quote for 24 hours (or ever) while other symbols answered | Check for delisting or a new ticker. A change of symbol needs a reviewed season and registry edit |
| `possible_ticker_change` | The feed answers with another symbol or company name | Confirm the listing. If it is only a renaming, update `provider_name` |
| `no_recent_quote` | The newest quote is over 5 days old | As for `missing_symbol` |
| `unusual_move` | Beyond the asset class’s limit since the last valid value; shown for 24 hours | Compare with a second source. A real move needs no action |
| `source_disagreement` | A second source differs by more than 2% | Compare with the official source |
| `reference_disagreement` | federalreserve.gov differs from the season’s fed funds reference | If the Fed moved, update `reference` and `reference_text` in a reviewed PR |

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

**Alternative considered, not built: Cloudflare Worker Cron.** The Free plan allows 5 cron triggers per account, 10 ms of CPU per invocation and 100,000 requests a day ([limits](https://developers.cloudflare.com/workers/platform/limits/)). A Worker cannot run the Python fetcher, so it would need a second implementation, or only trigger this workflow with a GitHub token stored in Cloudflare: a new credential with write access to Actions, tied to the Worker that takes submissions. Cron changes there take up to 15 minutes to apply; its punctuality was not compared. Revisit only if missed GitHub runs prove to matter.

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
| `postponed`, `cancelled` | Confirm with the organizer. Robert decides whether `results.json` records `"status": "postponed"` or `"cancelled"` ([open interpretation 3](open-rule-interpretations.md)) |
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
| `PHASE6_MONITORING` | the daily [Operations status](#operations-status) report (13:15 UTC) | nothing | delete it, then close the issue |

After enabling, dispatch the workflow from `main` (**Actions → Propose results** or **Operations status → Run workflow**) and read its summary. To see what would be proposed without enabling anything: `python3 scripts/propose_results.py --dry-run`.

The [certification check](candidate-results.md#what-the-gate-does-and-does-not-prevent) has no variable: it runs on every pull request, and branch protection decides whether it blocks.

## Operations status

[`ops_status.py`](../scripts/ops_status.py) writes one report to the run summary and keeps **one issue titled “Operations status”**. Run it by hand with `python3 scripts/ops_status.py` (data only, no network).

- **Action needed:** a person has something to do. **For information:** routine state, such as values stale between daily runs, a partial refresh, a result due within 24 hours, disabled integrations and repository size.
- The issue is opened the first time something needs action, **rewritten only when the set of actions changes**, and **automatically closed once all actions clear** so the next incident reopens it and sends a fresh GitHub notification to watchers. Pinning is attempted once; pin it by hand if the run says so.
- GitHub notifies watchers when the issue is opened or reopened, not when its body text is edited while open. Check it, or watch the workflow, as part of the routine; #15 still has no named responder.
- **Results that need Robert** (pending certification, manual review, conflicting reports, overdue) are the exception: the first time each one appears, the job posts a comment that @mentions every certifier in [`certifiers.json`](../certifiers.json). A new comment notifies even while the issue stays open. The issue body records which ones were mentioned (`notified=` marker), so each is mentioned once; one that clears and comes back is mentioned again. Operator actions (rate limits, source down, failed workflows, data size) mention nobody. [What Robert receives](candidate-results.md#how-robert-hears-about-a-result)
- The job sends no email itself: GitHub delivers the mention by its own notification settings. No contestant is contacted.

| Action | Do |
| --- | --- |
| Refresh failed, silent or value old; a market flag | [Market data refresh](#market-data-refresh) |
| Result overdue, conflicting or needing manual review | Read the official source, then [certify](candidate-results.md#how-robert-certifies) |
| Pending certification | Review the proposal; Robert certifies |
| Rate limit or source down | Check the key, quota and provider status ([read failures](#read-failures)) |
| Workflow failed or disabled | Read the run; re-run or re-enable it under **Actions** |
| Uncertified result | Fix `results.json`: nothing deploys until then |
| Data size | Review what grew before changing retention |

Limits: it reads `main`, so in hourly price mode it can lag the deployed values; it judges the last 30 runs of each workflow; and GitHub disables schedules, this one included, after 60 days without repository activity. A failure to read GitHub fails the run and leaves the issue unchanged.

## Expected points (disabled)

No season shows projections and nothing retrieves market probabilities. The code is described in [market probabilities](data-sources.md#market-probabilities).

### Enable, only after new written authorization

1. Get the [outstanding permissions](phase6-data-automation-plan.md#outstanding-authorization-requirements) in writing, including an answer on whether derived values may be published when they can disclose probabilities. Keep the document out of Git; record the covered uses and any conditions in the [operations log](operations-log.md).
2. Build what is still missing in a reviewed PR: the retrieval job, storage if permitted ([proposed design](phase6-data-automation-plan.md#proposed-storage-design-blocked-on-authorization)), and a way to put the latest snapshot into the build without committing it. **Today no step produces a snapshot.**
3. Confirm the provider’s field names, status and result values and terms against its current documentation ([assumed mapping](data-sources.md#probability-snapshot)).
4. Complete `seasons/<ID>/market_map.json` from the provider’s full outcome lists, check each definition against `settles`, and mark reviewed entries `verified: true`.
5. In `data_sources.json`, change the provider’s `status` to `active` and set only the covered `data_use` flags, updating `reference`. In the same PR update the tests that keep the feature off (`test_sources.py`, `test_kalshi_disabled.py`, and the draft checks in `test_market_map.py`).
6. Run `python3 scripts/build.py` and `bash scripts/release-checks.sh`. Projections appear only for a **revealed** season with `publish_derived` on and a snapshot with at least one usable price.

Raw probabilities have no display code; `publish_raw` alone shows nothing. The projections file is ignored by Git, but `data/<ID>.json` (committed by the refresh write-back) would then name it, so decide in step 2 how a run without a snapshot should behave: today it removes both.

### Disable and delete

1. Set every `data_use` flag to `false` and the `status` to `disabled_pending_authorization`. Merge. The next build removes the projections file (hiding the Market odds button, sheet and Picks chips), and the release check fails if one remains.
2. Disable any retrieval schedule and confirm it no longer runs.
3. Deploy, then confirm `data/<ID>-projections.json` returns 404 on the live site. A browser may hold a copy until it reloads.
4. Delete stored observations and any snapshot files, following the retention conditions of the permission. If D1 storage exists by then, deletion also has to cover exports, backups and the Time Travel window.
5. Check that no snapshot or projections file reached Git (`git log --all -- 'seasons/*/probability_snapshot.json' 'site/data/*-projections.json'` should be empty).
6. Record what was disabled and deleted in the [operations log](operations-log.md).

## Settle and score

1. Enter each outcome in `seasons/<ID>/results.json` with `status`, `date` and `source` after checking the official source. From GL27 on, a `"final"` entry also needs Robert’s [certification block](candidate-results.md#how-robert-certifies), or the build stops with `UNCERTIFIED_RESULT`. A [candidate or proposal](candidate-results.md) is a starting point, never the source. Cancelled or postponed questions use `"status": "cancelled"` / `"postponed"` and score zero everywhere. To change a certified value, [append a correction](candidate-results.md#correcting-a-certified-result).
2. Resolve any [open rule interpretation](open-rule-interpretations.md) with Robert before its question settles. Rule changes need a recorded `rule_amendments` entry.
3. Run `python3 scripts/build.py` from the repository root. Robert rules on every “FLAGS for Robert” line; add an alias only after his ruling.
4. Run `bash scripts/release-checks.sh`, review the diff and merge.

## Deploy and roll back

**Site.** Merging to `main` builds, runs [`release-checks.sh`](../scripts/release-checks.sh) and deploys `site/` to GitHub Pages ([workflow](../.github/workflows/refresh-and-deploy.yml)); merges touching only docs, `archive/`, `worker/` or some workflow files do not. A failed check stops the release and the previous site stays up. Verify that every job succeeded and open the site.

**Roll back** with a revert PR for the bad merge; it deploys the same way. A manual workflow dispatch fetches new data, so it does not reproduce an old release. In hourly mode, [disable hourly refresh](#enable-or-disable-hourly-refresh) before reverting a price. A rollback cannot unpublish what Git history or a download already holds. [Publishing and recovery](maintainer-notes.md#publishing-and-recovery)

**Worker.** Released and rolled back separately: [below](#release-the-worker) and [Pause or roll back submissions](#pause-or-roll-back-submissions).

## Release the Worker

Every production Worker release ties a Cloudflare version to a Git commit.

1. Merge the change to `main`. Note the commit: `git rev-parse --short HEAD`.
2. From a clean checkout of that commit: `npm ci && npm run typecheck && npm run test`.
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
   - **Later valid submissions.** Before the cutoff, ask those contestants to resubmit. After the cutoff, use an evidenced repair only with maintainer approval.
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
