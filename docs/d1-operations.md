# Cloudflare D1 Operations, Recovery, and Go-Live Safeguards

This runbook documents the provisioned Cloudflare D1 databases, Time Travel and encrypted backup requirements (`#29`), external audit checkpoint requirements (`#28`), recovery drill procedures, and the remaining gates required before accepting any real participant submissions (`#21`, `#22`, `#33`).

> [!IMPORTANT]
> The live public website (`site/` on GitHub Pages), Python scoring (`scripts/glcore.py`), historical records, and current GL27 Google Forms intake remain unchanged and authoritative. No Cloudflare Worker is publicly routed, no public write endpoints are exposed, and `gentlemens-lunch-production` remains intentionally empty pending staging acceptance and maintainer sign-off.

---

## 1. Provisioned D1 Inventory and Isolation

Both remote D1 databases were provisioned on the Cloudflare Free plan (no paid upgrades authorized) in region `WNAM` under maintainer collaborator Jack’s Cloudflare account (`jackheaps98`).

| Wrangler environment | Worker name | `ENVIRONMENT` var | D1 binding | Database name | Database ID | Current state |
| --- | --- | --- | --- | --- | --- | --- |
| Top-level default (`--env=""`) | `gentlemens-lunch-worker-local` | `local_dev` | `DB` | `gentlemens-lunch-local-synth` | `00000000-0000-0000-0000-000000000000` | Disposable local SQLite only |
| Vitest Miniflare (`vitest.config.ts`) | `gentlemens-lunch-worker-local` | `local_test` (+ `TEST_MIGRATIONS`) | `DB` | `gentlemens-lunch-local-synth` | In-memory / isolated test store | Automated regression & adversarial suite only |
| `--env staging` | `gentlemens-lunch-worker-staging` | `staging` | `DB` | `gentlemens-lunch-staging` | `17d7d2ac-6d90-4466-af3a-a522494f3b5f` | `0001_audited_foundation.sql` applied; synthetic smoke-tested only |
| `--env production` | `gentlemens-lunch-worker-production` | `production` | `DB` | `gentlemens-lunch-production` | `dc30a1d0-0fc1-4b2d-a914-f42ad972600d` | **Provisioned empty** (`0` tables, `0` migrations applied) |

### Isolation guardrails

- **No implicit remote target:** Running Wrangler without `--env` uses the local placeholder database (`00000000-0000-0000-0000-000000000000`) and `ENVIRONMENT = "local_dev"`. Targeting staging or production always requires an explicit `--env staging` or `--env production` flag plus `--remote`.
- **No public routes or preview URLs:** `workers_dev` and `preview_urls` are explicitly set to `false` across top-level, `staging`, and `production`, and no `routes` or custom domains are configured.
- **No remote synthetic authentication:** `AuditedPredictionService` and `mintSyntheticLocalActorForTestHarness` verify `cloudflare:workers` runtime bindings (`ENVIRONMENT === "local_test"` and `TEST_MIGRATIONS`). Neither `staging` nor `production` can satisfy those runtime checks, and `worker/src/index.ts` fails closed (`401`) on all HTTP write methods.
- **No secrets or automated remote mutations in CI:** [`.github/workflows/worker-ci.yml`](../.github/workflows/worker-ci.yml) runs with `contents: read` only and executes strictly local dependency installation, TypeScript checks, `workerd` D1 tests, disposable local migration validation, and offline `--dry-run` bundle checks. It holds no Cloudflare API tokens and never runs remote migrations or deployments.
- **Open ownership note (`#21`):** Both databases currently live in Jack’s Cloudflare account (`jackheaps98`). Before production go-live, Robert (`roobm22`) and Jack (`jackheaps98`) should confirm long-term account custody and shared administrative access/recovery so no single maintainer is a single point of failure.

---

## 2. Cloudflare D1 Time Travel (Bounded In-Account Recovery)

Cloudflare D1 Time Travel provides point-in-time bookmarks at one-minute granularity:

- **Retention window (vendor documented; verify live billing tier before go-live):** **7 days** on the Workers/D1 Free plan; **30 days** on the Workers Paid plan.
- **Inspect current bookmark (read-only):**
  ```sh
  cd worker
  npx wrangler d1 time-travel info gentlemens-lunch-staging --env staging
  ```
- **Restore to a bookmark or ISO-8601 UTC timestamp (destructive to post-bookmark writes):**
  ```sh
  npx wrangler d1 time-travel restore gentlemens-lunch-staging --env staging --bookmark="<bookmark>"
  ```
- **Operational limits of Time Travel:**
  1. Time Travel is **time-bounded** (7 days on Free) and cannot satisfy multi-season or full-year historical retention.
  2. Time Travel shares the **same Cloudflare account trust boundary** as D1 itself. If the Cloudflare account is compromised, deleted, or modified by a privileged operator, Time Travel cannot provide independent evidence or recovery.
  3. Restoring a live database rewinds the entire database and can discard valid writes committed after the chosen bookmark. Always record the current bookmark and capture an offline export **before** executing any restore.

---

## 3. Encrypted Off-Account Backups (`#29`)

Before accepting real participant submissions, an automated off-account backup workflow must run independently of Cloudflare D1 Time Travel and outside this public Git repository:

1. **Logical SQL export cadence:**
   - **Daily** encrypted full export of `gentlemens-lunch-production` once active.
   - **Mandatory pre-change snapshots** immediately before:
     - every production schema migration (`wrangler d1 migrations apply ... --remote --env production`),
     - competition locking or official pick reveal,
     - annual finalization or evidenced admin repair batches.
   - **Export command (local maintainer / private runner only — never commit output):**
     ```sh
     cd worker
     npx wrangler d1 export gentlemens-lunch-production --remote --env production --output /private/secure-path/gl-prod-YYYYMMDDTHHMMSSZ.sql
     ```
2. **D1 export blocking limitation:**
   - Cloudflare D1 full exports lock/block database queries while the export executes. Schedule routine exports outside high-activity submission periods (never during the final hours before deadline night) and measure export duration on staging before go-live.
3. **Encryption, custody, and secret hygiene:**
   - Encrypt every backup file client-side (e.g., `age` or envelope AES-256-GCM / KMS) with a SHA-256 manifest checksum **before** uploading to private, versioned, object-lock/immutable off-account storage (separate from Cloudflare and never in Git or GitHub Actions artifacts).
   - Store decryption keys with documented two-maintainer recovery custody so neither Robert nor Jack is locked out if one maintainer is unavailable.
   - Never persist reusable credentials, session tokens, or claim codes in backups or audit exports (already enforced on `prediction_versions` and `audit_events` by schema `CHECK` constraints and application validation).
4. **Retention policy (requires maintainer sign-off before go-live):**
   - Agree exact numeric retention for daily pre-reveal/in-season backups, long-term archival retention of finalized season snapshots and submitted revision history, and explicit RPO/RTO targets.

---

## 4. Recovery and Restore Verification Drills (`#29`)

Before accepting real submissions — and quarterly or after any schema migration thereafter — maintainers must execute an isolated restore drill:

1. **Provision or reset an isolated restore-target database** (never overwrite live production during a drill; use a disposable local SQLite D1 store or an isolated non-production restore DB).
2. **Decrypt and verify checksums** of the chosen off-account backup archive using the documented key-recovery procedure.
3. **Import the backup into the isolated target** and inspect schema integrity:
   - Confirm `d1_migrations` history matches expected migrations.
   - Confirm expected tables, indexes, and all 12 immutability/validation triggers exist in `sqlite_master`.
4. **Verify audit chain and replay equivalence:**
   - Run `verifyCompetitionAuditChain` across every active and finalized competition in the restored database.
   - Confirm zero hash mismatches, zero missing/out-of-order `sequence_number` gaps, 1-to-1 equality between `prediction_versions` and `audit_events`, and exact replay equivalence against `effective_predictions`.
   - Reconcile the restored head (`sequence_number`, `event_hash`) against the **independently retained external audit checkpoint** (`#28`) to confirm zero silent truncation or rewrite.
5. **Credential invalidation after real disaster recovery:**
   - If a restore is ever promoted to serve live traffic, immediately invalidate/rotate active participant sessions, unredeemed claim codes, and administrative API/signing credentials so replayed or stale tokens cannot be reused.
6. **Record drill evidence** (date, backup timestamp, restored head sequence/hash, pass/fail checklist, elapsed RTO) without committing private prediction payloads or secrets into Git.

---

## 5. External Signed Audit Checkpoint Requirements (`#28`)

In-database SQLite triggers and SHA-256 hash chaining make `audit_events` tamper-evident against application bugs and ordinary SQL writes, but **not tamper-proof** against a privileged Cloudflare account operator who can drop triggers and rewrite both data and hashes.

Before accepting real participant submissions, implement and verify independent checkpoint anchoring:

- **Checkpoint payload (privacy-safe):** Anchor only `competition_id`, `sequence_number`, `event_hash`, `server_timestamp`, `schema_version`, and signing `key_id` + signature. Never include plaintext pre-reveal answers, private evidence text, or low-entropy answer hashes that could be brute-forced (`#3`).
- **Independent custody:** Store checkpoints in a write-once / append-only store controlled outside the Cloudflare Worker/D1 admin boundary (so a compromised Cloudflare account cannot silently erase or backdate historical checkpoints).
- **Signing & key rotation:** Sign checkpoints with a key whose public verification key is retained separately; define `key_id` rotation and revocation handling.
- **Unanchored window & failure behavior (maintainer decision required):**
  - Agree the maximum acceptable unanchored interval (RPO for tamper detection) and what happens when the external witness is unreachable (e.g., fail-closed on new submissions vs. bounded retry outbox with alert and explicit unanchored window disclosure).
- **Verification proof:** Demonstrate via automated tests that `verifyCompetitionAuditChain` detects (a) in-place row edits, (b) deleted/truncated tail events, (c) reordered events, and (d) a full self-consistent database rewrite whose head contradicts the external witness checkpoint.

---

## 6. Remaining Prerequisites Before Accepting Real Participant Submissions

### Completed in Phase 1 & Phase 2

- [x] Versioned D1 schema (`0001_audited_foundation.sql`) with `STRICT` tables, immutability triggers, deadline enforcement, and 1-to-1 `prediction_versions` <-> `audit_events` cross-checks (`#23`, `#24`).
- [x] Local `workerd` D1 test suite (18 tests covering atomic batches, idempotency, concurrency retries, hash-chain verification, redaction, and adversarial security cases).
- [x] Provisioned isolated remote D1 databases (`gentlemens-lunch-staging`, `gentlemens-lunch-production`) on the Free plan with explicit Wrangler environments and zero public routes.
- [x] Applied `0001_audited_foundation.sql` to `gentlemens-lunch-staging` and verified tables, indexes, triggers, migration history, Time Travel bookmark, and 12 synthetic constraint/immutability smoke tests while keeping `gentlemens-lunch-production` empty.
- [x] Added read-only GitHub Actions CI (`Worker & D1 CI`) validating dependencies, strict TypeScript, `workerd` D1 tests, local migrations, and offline Wrangler dry-runs.

### Still Required Before Live Go-Live

1. **Cloudflare ownership, API origin & cookie architecture (`#21`, `#22`):**
   - Confirm dual-maintainer Cloudflare account access/custody between Robert and Jack.
   - Approve the production API origin (recommended: same-site custom domain `api.molinagentlemen.us` for `Secure; HttpOnly; SameSite=Lax` cookies on mobile Safari) and authorize any DNS changes separately.
2. **Real authentication & authorization (`#4`, `#22`, `#30`):**
   - Implement one-time participant claim codes and verified `HttpOnly` `Secure` sessions (issuing `"verified_session"` actors).
   - Select and implement administrator authentication for Robert and Jack (Cloudflare Access JWT verification or dedicated admin credentials).
   - Confirm whether `admin_repair` remains strictly non-self-repair (`actor_id != participant_id`) or adopts another maintainer-approved policy (`#31`).
3. **Bounded Worker API & participant/admin UI (`#22`, `#25`, `#26`, `#27`, `#30`):**
   - Build authenticated draft/submit/revise/withdraw endpoints, receipt display, explicit reveal authorization separate from locking, and the small admin activity/results workspace.
   - Prove pre-reveal privacy across GitHub Pages, the Worker, and admin views (`#3`).
4. **Independent external witness & encrypted off-account backups (`#28`, `#29`):**
   - Provision independent checkpoint storage and off-account encrypted backup automation, agree numeric RPO/RTO and retention targets, and complete an isolated restore verification drill.
5. **Private D1-to-Python scoring boundary (`#32`):**
   - Implement and test the private export/import bridge from revealed/locked D1 effective predictions into `scripts/glcore.py` without leaking unreleased picks into Git or Actions artifacts.
6. **Staging acceptance, production migration authorization & GL27 cutover decision (`#2`, `#23`, `#33`):**
   - Deploy the authenticated Worker to `staging`, run a full synthetic rehearsal (including deadline boundary at `2026-12-05T05:00:00.000Z`, restore drill, and checkpoint check), obtain explicit maintainer sign-off before migrating `gentlemens-lunch-production`, and decide GL27 Google Forms fallback vs. native cutover separately.
