# Cloudflare D1 Operations, Recovery, and Go-Live Safeguards

This runbook documents the provisioned Cloudflare D1 databases, encrypted backup and isolated restore tooling (`#29`), external HMAC-signed audit checkpoints (`#28`), private roster/history import procedures, and remaining prerequisites before production activation (`#21`, `#22`, `#33`).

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
- **Production write lock:** `import-roster.mjs` and `migrate-history.mjs` refuse `--target production` unless both `--confirm-production` and a SHA-256-verified `--backup-manifest <path>` are supplied.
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
3. Only after maintainer authorization and verified pre-change backup, execute `--apply` (pass `--confirm-production --backup-manifest <path>` when targeting production). Re-running `--apply` is idempotent and supports private email updates without duplicating `users` rows.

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

## 4. Encrypted Off-Account Backups, Checkpoints & Restore Verification (`#28`, `#29`)

### Tooling status (Configured & Tested — Automated Schedule Not Yet Activated)

> [!NOTE]
> The backup, encryption, checkpointing, retention pruning, health-check, and restore-verification scripts are implemented and verified against local SQLite and `gentlemens-lunch-staging`, and a ready-to-activate macOS `launchd` template is provided at [`docs/ops/com.gentlemens-lunch.d1-backup.plist.template`](ops/com.gentlemens-lunch.plist.template). **Automated daily backups are NOT yet running** until the maintainer provisions keys, chooses the off-account storage path/replica, and loads the `launchd` job.

### How the pipeline works

1. **Encryption & Manifest (`worker/scripts/backup-d1.mjs`):**
   - Exports SQL (`wrangler d1 export --remote` for D1 or `sqlite3 .dump` for local SQLite) into an `0700` temp directory, captures Cloudflare Time Travel bookmark metadata (`wrangler d1 time-travel info`, supplementary only — 7-day Free retention, same account trust boundary), compresses with `gzip`, encrypts with `AES-256-GCM` (`GLD1ENC1` header + AAD), computes plaintext and ciphertext SHA-256 manifests, sets `0400` read-only permissions on `.sql.gz.enc` and `.manifest.json` outside the Git repo, and shreds/unlinks plaintext SQL in `finally`.
   - Encryption keys come strictly from `GL_BACKUP_KEY_FILE` or `GL_BACKUP_KEY` (32-byte hex or base64), never CLI flags.
2. **Independent Privacy-Safe Checkpoints (`#28`):**
   - When `GL_CHECKPOINT_HMAC_KEY_FILE` (or `GL_CHECKPOINT_HMAC_KEY`) is configured, appends a hash-chained, HMAC-SHA256-signed record to `<out-dir>/checkpoints.jsonl` containing only `competitionId`, `sequenceNumber`, `eventHash`, `backupId`, `ciphertextSha256`, and `timestamp` — zero prediction values, zero emails, zero secret tokens.
3. **Mandatory Pre-Migration / Pre-Change Gate (`worker/scripts/pre-migration-backup.mjs`):**
   - Captures a `pre-migration` encrypted backup and immediately runs `restore-verify.mjs` before allowing schema migrations or production imports:
   ```sh
   cd worker
   export GL_BACKUP_KEY_FILE=~/.config/gentlemens-lunch/backup.key
   export GL_CHECKPOINT_HMAC_KEY_FILE=~/.config/gentlemens-lunch/checkpoint.hmac.key
   npm run backup:pre-migration -- --source d1 --env staging --out-dir ~/backups/gentlemens-lunch-staging
   ```
4. **Isolated Restore & Chain Verification (`worker/scripts/restore-verify.mjs`):**
   - Verifies ciphertext SHA-256, authenticates/decrypts AES-256-GCM, verifies plaintext SHA-256, imports into an isolated temporary SQLite database, confirms `d1_migrations`, tables, indexes, and triggers, recomputes every `audit_events` SHA-256 hash and `effective_predictions` replay, and reconciles against `checkpoints.jsonl`.
5. **Retention Policy & Failure Detection:**
   - `--prune` retains 30 `daily` snapshots + 12 monthly snapshots while preserving all `pre-migration`, `pre-reveal`, and `pre-maintenance` snapshots indefinitely.
   - `backup-status.json` tracks `lastSuccessAt`, `lastFailureAt`, and `consecutiveFailures`; run `node scripts/backup-d1.mjs --check-health --out-dir <dir> --max-age-hours 36` to detect missed or failed backups.

### Evaluation of the Maintainer’s Always-Running Mac mini

The maintainer’s always-running Mac mini is **well-suited** as the primary off-Cloudflare backup runner and independent checkpoint holder for a family-scale D1 database (~2–5 MB/year), provided three hygiene controls are completed before production go-live:
1. Store encrypted archives in a dedicated backup directory outside the Git checkout (e.g., `~/Backups/gentlemens-lunch/`) replicated to an off-machine target (e.g., encrypted external volume, Backblaze B2/R2 in a separate account, or secondary cloud sync of **ciphertext + manifests only**).
2. Store `backup.key` and `checkpoint.hmac.key` with `chmod 600` in `~/.config/gentlemens-lunch/` AND deposit a copy of the recovery keys with the second maintainer (`roobm22` / `jackheaps98`) so a Mac mini hardware failure neither loses the keys nor blocks recovery.
3. Install and verify [`docs/ops/com.gentlemens-lunch.d1-backup.plist.template`](ops/com.gentlemens-lunch.plist.template) plus periodic `--check-health` monitoring (note: `wrangler d1 export` briefly blocks D1 queries while running, so the 03:15 AM local schedule avoids active submission hours).

---

## 5. Remaining Prerequisites Before Live Production Go-Live

1. **Maintainer authorization & production migration (`#23`, `#33`):** Confirm shared Cloudflare account custody (`roobm22` + `jackheaps98`), run `pre-migration-backup.mjs`, then apply `0001` and `0002` to `gentlemens-lunch-production`.
2. **Off-account backup activation (`#28`, `#29`):** Generate Mac mini `backup.key` + `checkpoint.hmac.key`, exchange dual-maintainer recovery copies, install the `launchd` plist, configure off-machine ciphertext replication, and confirm a passing `--check-health` + restore drill.
3. **Authorized private GL27 roster import:** Run `import-roster.mjs --file ~/.config/gentlemens-lunch/gl27-roster.private.json --target production --apply --verify-history --ensure-competition --confirm-production --backup-manifest <manifest>`.
4. **Worker deployment, API origin & frontend wiring (`#21`, `#22`, `#26`):** Approve `api.molinagentlemen.us` (or alternative route), deploy the Worker, and connect the static frontend (`site/`) in a separate phase.
5. **D1-to-Python scoring export (`#32`) & future email transport:** Approve the private post-reveal export into `scripts/glcore.py` and select a free/existing email transport before enabling notifications.
