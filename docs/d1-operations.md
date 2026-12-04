# Cloudflare D1 Operations, Recovery, and Go-Live Safeguards

> [!NOTE]
> **Historical build notes.** The current procedures for lifecycle, release, rollback and recovery are in the [operations runbook](operations-runbook.md).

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
| `--env staging` | `gentlemens-lunch-worker-staging` | `staging` | `DB` | `gentlemens-lunch-staging` | `17d7d2ac-6d90-4466-af3a-a522494f3b5f` | `0001`–`0003` applied; full `GL16`–`GL26` history + synthetic Phase 5 lifecycle rehearsal (`SYNTH-STAGE-GL27-*`) verified |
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
   Every contestant must set `emailOptIn` explicitly to `true` or `false`. The importer rejects a missing or non-boolean value with `EMAIL_CONSENT_REQUIRED` and never treats an absent field as consent.
2. Validate first in `--dry-run --verify-history` mode (checks email syntax, uniqueness, explicit email consent, no silent identity merge, and historical presence for returning players vs. absence for new contestants like `mike`, without printing any email addresses):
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

- **Recorded coverage:** `GL16` founding archive (`carlos`, partial emails) + `GL17`–`GL26` full season records (`1` founding season, `10` full competitions, `218` questions, `1,744` original raw + canonical picks, `218` official results, `79` standings rows, `10` `GL17`–`GL26` champions + `1` `GL16` champion).
- **Known gaps (reported explicitly, never fabricated):** `GL16` lacks full pick sheets and final winning point total (`official_winning_points: null`); `GL18` preserves Max Molina’s 4 blanks (`withdrawn/DNP`); `GL20` preserves 3 COVID cancellations; `GL21` Category 15 date/picks remain redacted for privacy; `GL23`/`GL26` lack exact open/close timestamps; `GL24`/`GL25` store date-only `picks_close`.

### Phase 5 Scoring Export, Bridge, Google Forms Cutover & Staging Rehearsal

- **Allowlisted D1 scoring export (`#32`):** `cd worker && npm run export:scoring -- --competition <ID> --mode public-reveal --target <local|staging|production> --out <path>` fails closed before reveal (`PREDICTIONS_HIDDEN`), excludes withdrawn predictions, and strips emails/audit hashes.
- **Python scoring bridge (`#32`):** `python3 scripts/d1_scoring_bridge.py --d1-export <path> --out-site-json <path> --out-phase4-export <path>` validates normalization and coverage, scores deterministically through `scripts/glcore.py`, verifies award parity (`--verify-parity`), and feeds `monthly_backup.py`, `weekly_snapshot.py`, and `final_snapshot.py` via `--d1-public-export`.
- **Google Forms CSV cutover (`#33`, on hold):** `cd worker && npm run import:forms-csv -- --csv <outside-repo-csv> --competition GL27 --form-map ../forms/GL27/form_map.json` dry-runs an offline Forms export; `--apply --operator <id>` writes it. It refuses the whole file on ambiguous contestants or timestamps and on any slot that already has a website prediction or a newer imported answer, records Forms provenance (`historical_import`, `google_forms_import`, CSV hash, Forms and import times) and skips exact re-imports. [Runbook](production-activation-runbook.md#4-safe-google-forms-transition-plan-33)
- **Standalone SQLite writes are all-or-nothing:** with `--sqlite <path>`, the scripts run each write batch through `sqlite3 -bail` inside one transaction, so a failing statement rolls back the whole batch. Local Wrangler D1 (`--target local`) already rolled back a failing `--file` batch and is unchanged.
- **Staging rehearsal (`#15`):** `cd worker && node scripts/rehearse-staging.mjs` runs the synthetic 12-step lifecycle rehearsal against `gentlemens-lunch-staging` + local `workerd` while asserting `gentlemens-lunch-production` remains untouched (`0` migrations).
- **Production roster cutoff override:** `import-roster.mjs` uses `seasons/GL27/season.json` (`2026-12-09T05:00:00.000Z`) when creating the competition. Verify any existing competition record separately. Pass `--exclusive-cutoff <ISO>` only after explicit maintainer approval. See [`docs/production-activation-runbook.md`](production-activation-runbook.md).
- **Local Mac & iPhone testing (`local_dev` only):** Run `npm run dev:local-phone` from the repo root to launch the static site, local Worker, and disposable `.local-phone-state/` D1 store with synthetic GL27 data and CLI controls (`local-phone:invite`, `revoke`, `inspect`, `history`, `withdrawn`, `audit`, `open`, `expire`, `reveal`, `settle`, `reset -- --confirm`). See [`docs/local-mobile-testing.md`](local-mobile-testing.md).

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
