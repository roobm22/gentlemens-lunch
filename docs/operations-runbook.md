# Operations runbook

This is the **current, authoritative** procedure for running a Gentlemen’s Lunch season. Older phase documents ([production activation](production-activation-runbook.md), [D1 operations](d1-operations.md)) are historical records of how the system was built; where they disagree, this page wins. Record every lifecycle change, release and recovery in the [operations log](operations-log.md).

Commands run from `worker/` unless shown otherwise. Production commands need the named approval **before** they run. Private files (rosters, exports, database copies, keys) stay outside the checkout in `~/.config/gentlemens-lunch/` or another private folder.

## Who does what

| Role | Holder | Notes |
| --- | --- | --- |
| Commissioner | Robert | Approves rules, reveal, settlement rulings and amendments. Owns the GitHub repository. |
| Operator | Jack | Owns the Cloudflare account (Worker, D1, zone) and Resend. Runs production commands after approval. |
| Second operator | Robert (not yet verified) | Robert’s Cloudflare access has not been granted or rehearsed. Do not grant or change it without both maintainers’ authorization. |

## Lifecycle at a glance

| Step | Automatic or explicit | How |
| --- | --- | --- |
| Activation | Explicit | [Activate a season](#activate-a-season) |
| Accepting picks | Automatic between `opens_at` and the exclusive cutoff | The Worker refuses writes at and after `exclusive_cutoff_at`, even while the competition is still `open`. |
| Lock | Explicit, after the cutoff | `lifecycle.mjs --to locked` records that intake is over. The deadline is already enforced without it. |
| Reveal | **Explicit commissioner decision** | Never automatic. Locking or passing the deadline publishes nothing. [Reveal and publish](publication-and-reveal.md#reveal-procedure) |
| Settlement and scoring | Explicit per question | [Settle results](#settle-and-score) |
| Final | Explicit | `lifecycle.mjs --to final` after every question settles and the champion is recorded in `history.json` |

## Activate a season

1. Review `seasons/<ID>/season.json` in a PR: roster, questions, units, points, settlement text, `picks_close` as an exact instant such as `2026-12-09T00:00:00-05:00`.
2. Private roster file: every contestant needs an explicit `emailOptIn` (`true` or `false`). The importer refuses a missing value.
3. Record a recovery point: `npx wrangler d1 time-travel info gentlemens-lunch-production --env production`.
4. Import (approval required): `node scripts/import-roster.mjs --file ~/.config/gentlemens-lunch/<ID>-roster.private.json --target production --ensure-competition --apply --confirm-production --time-travel-bookmark <bookmark>`.
5. Verify the configuration matches: `python3 ../scripts/rule_config.py --season <ID> --api https://api.molinagentlemen.us` must report zero drift.
6. Send invitations one contestant at a time after approval ([invitation email](invitation-email.md)).

## Monitor submissions

Use metadata only; never read answer values before the reveal.

```sh
npx wrangler d1 execute gentlemens-lunch-production --env production --remote --command \
  "SELECT participant_id, count(*) AS answered FROM effective_predictions e
   JOIN prediction_versions v ON v.id = e.current_version_id
   WHERE e.competition_id = 'GL27' AND v.action_kind != 'withdraw' GROUP BY participant_id;"
```

Check delivery status in the Resend dashboard (accepted/delivered/bounced) without opening message bodies. A lost or exposed link is handled by [reissue](invitation-email.md#reissue-a-lost-or-disclosed-invitation).

## Lock after the deadline

```sh
node scripts/lifecycle.mjs --competition GL27 --to locked --approved-by "Robert" --reason "Deadline passed" \
  --target production --apply --confirm-production --time-travel-bookmark <bookmark>
```

Paste the printed record into the [operations log](operations-log.md). The tool never moves a deadline. Reopening (`--to open`) is refused after the cutoff.

## Pause or roll back submissions

Use this for an incident while intake is open (a bad release, suspected abuse or a data problem).

1. **Server-side stop (preferred).** Once the Worker includes the pause switch (audit PR 3), run `npx wrangler secret put SUBMISSIONS_PAUSED --env production` and enter `true`. Every write, including from stale cached pages, gets `503 SUBMISSIONS_PAUSED`. The ballot shows “Online picks are paused”. Reads keep working. Resume by setting `false`.
2. **Immediate stop with the currently deployed Worker:** `lifecycle.mjs --to locked` (before the cutoff, reopen later with `--to open`). The ballot then shows “Submissions closed”.
3. **Frontend rollback (secondary):** set `apiBaseUrl: null` in `site/config.js` through a PR. Newly loaded pages show “Online picks are temporarily unavailable”; pages already open keep calling the API, so always pair this with step 1 or 2.
4. **Bad Pages release:** revert the PR; the workflow rebuilds and redeploys. Asset URLs carry content hashes, so browsers fetch the reverted code on the next load.
5. **Bad Worker release:** `npx wrangler rollback <previous-version-id> --env production --message "<reason>"`, using the rollback ID recorded in the operations log. If the target version predates the pause switch (anything before the audit-remediation release), lock first with `lifecycle.mjs --to locked`. Rolling back to such a version would otherwise drop the pause.

## Settle and score

1. Enter each outcome in `seasons/<ID>/results.json` with `status`, `date` and `source` after checking the official source. Cancelled or postponed questions use `"status": "cancelled"` / `"postponed"` and score zero everywhere.
2. Resolve any [open rule interpretation](open-rule-interpretations.md) with Robert before its question settles. Rule changes need a recorded `rule_amendments` entry.
3. Run `python3 scripts/build.py` from the repository root. Robert rules on every “FLAGS for Robert” line; add an alias only after his ruling.
4. Run `bash scripts/release-checks.sh`, review the diff and merge.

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
