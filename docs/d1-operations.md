# Cloudflare D1 Operations, Recovery, and Go-Live Safeguards

This runbook documents the provisioned Cloudflare D1 databases, Cloudflare D1 Time Travel recovery (`#29`), private roster/history import procedures, optional manual recovery tools, and remaining prerequisites before production activation (`#21`, `#22`, `#33`). For automated monthly public backups and weekly standings snapshots, see [`docs/backup-and-snapshots.md`](backup-and-snapshots.md).

> [!IMPORTANT]
> The live public website (`site/` on GitHub Pages), Python scoring (`scripts/glcore.py`), historical records, and current GL27 Google Forms intake remain unchanged and authoritative. No Cloudflare Worker is publicly routed, `/api/admin/*` is disabled (`403`), and `gentlemens-lunch-production` remains intentionally empty pending maintainer authorization.

---

## 1. Provisioned D1 Inventory and Isolation

Both remote D1 databases are provisioned on the Cloudflare Free plan (region `WNAM`) under Jack’s Cloudflare account (`jackheaps98`).

| Wrangler environment | Worker name | `ENVIRONMENT` var | D1 binding | Database name | Database ID | Current state |
| --- | --- | --- | --- | --- | --- | --- |
| Top-level default (`--env=""`) | `gentlemens-lunch-worker-local` | `local_dev` | `DB` | `gentlemens-lunch-local-synth` | `00000000-0000-0000-0000-000000000000` | Disposable local SQLite only |
| Vitest Miniflare (`vitest.config.ts`) | `gentlemens-lunch-worker-local` | `local_test` (+ `TEST_MIGRATIONS`) | `DB` | `gentlemens-lunch-local-synth` | In-memory / isolated test store | Automated regression & adversarial suite (`23` tests) |
| `--env staging` | `gentlemens-lunch-worker-staging` | `staging` | `DB` | `gentlemens-lunch-staging` | `17d7d2ac-6d90-4466-af3a-a522494f3b5f` | `0001` & `0002` applied; synthetic data only (`SYNTH-STAGE-SMOKE-2026` + backfill) |
| `--env production` | `gentlemens-lunch-worker-production` | `production` | `DB` | `gentlemens-lunch-production` | `dc30a1d0-0fc1-4b2d-a914-f42ad972600d` | **Provisioned empty** (`0` user tables, `0` migrations applied) |

### Isolation guardrails

- **No implicit remote target:** Unqualified Wrangler commands target local placeholder SQLite (`local_dev`). Remote commands require `--env staging` or `--env production` plus `--remote`.
- **Staging real-email block:** `worker/scripts/import-roster.mjs` rejects any non-`.example`/`.test`/`.invalid` email whenever `--target staging` is used.
- **Production write lock:** `import-roster.mjs` and `migrate-history.mjs` refuse `--target production` unless `--confirm-production` AND a pre-change recovery point are supplied: either `--time-travel-bookmark <bookmark>` (captured via `wrangler d1 time-travel info gentlemens-lunch-production --env production`) or an optional SHA-256-verified `--backup-manifest <path>`.
- **No secrets or remote writes in CI:** [`.github/workflows/worker-ci.yml`](../.github/workflows/worker-ci.yml) runs read-only (`contents: read`) with zero Cloudflare credentials.

---

## 2. Private Roster & Email Import Procedure

Real participant email addresses must **never** be committed to Git, SQL migrations, fixtures, PR descriptions, GitHub issues, or logs.

1. Keep the private roster JSON in an outside-repository protected file (`chmod 700` dir, `chmod 600` file), e.g., `~/.config/gentlemens-lunch/gl27-roster.private.json`:
   ```json
   {
     "competitionId": "GL27",
     "contestants": [
       {
         "userId": "robert",
         "displayName": "Robert",
         "fullName": "Robert Molina",
         "email": "<private-email>",
         "rosterRole": "admin",
         "returningFromHistory": true,
         "isActive": true,
         "emailOptIn": true
       }
     ]
   }
   ```
2. Validate first in `--dry-run --verify-history` mode (checks email syntax, uniqueness, no silent identity merge, and historical presence for returning players vs. absence for new contestants like `mike`, without printing any email addresses):
   ```sh
   cd worker
   npm run import:roster -- \
     --file ~/.config/gentlemens-lunch/gl27-roster.private.json \
     --target local \
     --dry-run --verify-history --ensure-competition
   ```
3. Only after maintainer authorization and recording a pre-change Time Travel bookmark (or optional manual encrypted backup), execute `--apply` (pass `--confirm-production --time-travel-bookmark <bookmark>` when targeting production). Re-running `--apply` is idempotent and supports private email updates without duplicating `users` rows.

---

## 3. Historical Archive Migration & Reconciliation

`worker/scripts/migrate-history.mjs` imports the reviewed repository archive (`players.json`, `aliases.json`, `history.json`, `seasons/GL23..GL26/`, and `site/data/GL23..GL26.json`) into immutable `historical_*` tables without recalculating or overwriting official scores:

```sh
cd worker
npm run migrate:history -- --preview
npm run migrate:history -- --sqlite /path/to/local.sqlite --apply
npm run migrate:history -- --sqlite /path/to/local.sqlite --reconcile
```

- **Recorded coverage:** `GL22` champion summary (`jack`, 40 pts; `champion_summary_only`) + `GL23`–`GL26` full season records (96 questions, 768 picks, 96 official results, 33 standings rows, 5 champions, 179 aliases).
- **Known gaps (reported explicitly, never fabricated):** `2017–2021` absent in repository; `GL22` lacks individual picks/questions/ranks 2–8; `GL23`/`GL26` lack exact open/close timestamps; `GL24`/`GL25` store date-only `picks_close`; `GL26` cross-check against Molina v2 requires external snapshot custody.

---

## 4. Phase 4 Approved Backup & Recovery Strategy (`#28`, `#29`)

Phase 4 simplifies backup operations to a free, cloud-only model with **no Mac mini dependency, no daily encrypted off-account schedule, no private backup repository, and no mandatory external audit witness**:

1. **Cloudflare D1 Time Travel (complete database recovery):**
   - Verified active on both `gentlemens-lunch-staging` and `gentlemens-lunch-production` (Cloudflare Free plan: **7-day** point-in-time recovery window, 1-minute granularity).
   - Recovers the entire D1 database — including private emails, pre-reveal predictions, prediction version history, and internal SHA-256 `audit_events` — within the 7-day retention window.
   - Before any production schema migration or write, record the current bookmark (`npx wrangler d1 time-travel info gentlemens-lunch-production --env production`) and pass `--time-travel-bookmark <bookmark>`.
   - Full recovery commands and limitations are documented in [`docs/backup-and-snapshots.md`](backup-and-snapshots.md#1-cloudflare-d1-time-travel-complete-database-recovery).
2. **Automated Public Backups & Weekly Standings Snapshots (GitHub Actions):**
   - Monthly public backups (`archive/monthly-backups/YYYY/MM/`) and weekly Sunday evening standings snapshots (`archive/weekly-snapshots/<SEASON>/YYYY-MM-DD.json`) preserve all approved public competition records and historical progression indefinitely in GitHub at **$0/month**.
   - Permanent final competition snapshots (`archive/final-snapshots/<SEASON>.json`) preserve finalized seasons (`GL23`–`GL26` and future seasons) separately from reconciliation notes.
3. **Optional Manual Operator Utilities (Retained Without Ongoing Maintenance):**
   - `worker/scripts/backup-d1.mjs`, `worker/scripts/restore-verify.mjs`, and `worker/scripts/pre-migration-backup.mjs` remain available for ad-hoc manual encrypted SQLite/D1 exports and isolated audit-chain verification drills when an operator explicitly wants one.
   - The obsolete Phase 3 Mac mini `launchd` plist template (`com.gentlemens-lunch.d1-backup.plist.template`) has been removed, and external HMAC checkpoints (`checkpoints.jsonl`) are no longer operationally required.
   - Internal database integrity protections (append-only `audit_events` SHA-256 chain, `prediction_versions` immutability, submission validation, and database triggers) remain fully enforced.

---

## 5. Remaining Prerequisites Before Live Production Go-Live

1. **Maintainer authorization & production migration (`#23`, `#33`):** Confirm shared Cloudflare account custody (`roobm22` + `jackheaps98`), capture a pre-change Time Travel bookmark via `wrangler d1 time-travel info gentlemens-lunch-production --env production`, then apply `0001`, `0002`, and `0003` to `gentlemens-lunch-production`.
2. **Verify automated GitHub Actions backups on `main`:** After merging Phase 4, run manual `workflow_dispatch` checks for `monthly-public-backup.yml` and `weekly-standings-snapshot.yml` and confirm zero unintended Pages deployments.
3. **Authorized private GL27 roster import:** Run `import-roster.mjs --file ~/.config/gentlemens-lunch/gl27-roster.private.json --target production --apply --verify-history --ensure-competition --confirm-production --time-travel-bookmark <bookmark>`.
4. **Worker deployment, API origin & frontend wiring (`#21`, `#22`, `#26`):** Approve `api.molinagentlemen.us` (or alternative route), deploy the Worker, and connect the static frontend (`site/`) in a separate phase.
5. **D1-to-Python scoring export (`#32`) & future email transport:** Approve the post-reveal public export into `scripts/glcore.py` (and `monthly_backup.py --d1-public-export`) and select a free/existing email transport if/when notifications are enabled.
