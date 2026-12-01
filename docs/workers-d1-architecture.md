# Workers and D1 Audited Foundation

This document records the technical verification, transaction design, capacity envelope, and open maintainer decisions for the native Gentlemen’s Lunch backend (`#21`, `#22`, `#23`, `#24`).

The implementation in [`worker/`](../worker/) establishes the audited D1 schema, local `workerd` test suite, isolated Cloudflare D1 databases (`gentlemens-lunch-staging` and `gentlemens-lunch-production`), and read-only CI protection. **No Worker is publicly deployed or routed**, HTTP write endpoints remain fail-closed (`401`), and `gentlemens-lunch-production` remains intentionally empty pending staging acceptance and maintainer sign-off. It does not alter the GitHub Pages site, Python scoring (`scripts/glcore.py`), historical records, or the current GL27 intake workflow. See [`docs/d1-operations.md`](d1-operations.md) for provisioned database identifiers, backup/Time Travel/recovery procedures, external audit checkpoint requirements, and live go-live prerequisites.

---

## 1. Architecture Summary

| Component | Selected Approach | Current Status |
| --- | --- | --- |
| Public website | Static HTML/CSS/JS on GitHub Pages (`site/`) | Live and unchanged |
| Official scoring | Existing Python engine (`scripts/glcore.py`) | Authoritative and unchanged |
| Native write API | Cloudflare Worker in strict TypeScript (`worker/`) | Undeployed (`workers_dev: false`, no routes); HTTP writes fail closed (`401`) |
| Competition database | Cloudflare D1 (SQLite) with versioned SQL migrations | `gentlemens-lunch-staging` migrated (`0001`) & synthetic smoke-tested; `gentlemens-lunch-production` provisioned empty |
| CI validation | Read-only GitHub Actions workflow (`.github/workflows/worker-ci.yml`) | Runs `npm ci`, `tsc`, `workerd` D1 tests, local migration check & offline dry-runs (no remote deploy/migrations) |
| Participant identity | One-time claim code exchanged for an `HttpOnly` `Secure` session (`#4`) | Planned for next phase (synthetic auth blocked outside verified `local_test`) |
| Audit history | Append-only, per-competition SHA-256 hash-linked `audit_events` | Implemented in D1; external witness checkpoints & off-account backups tracked in `#28`, `#29` |

---

## 2. Verified Cloudflare D1 Transaction and Constraint Semantics

### Batch atomicity vs. zero-row conditional updates

1. **Interactive transactions are unavailable:** Cloudflare D1 executes over stateless Worker bindings and does not expose multi-round-trip `BEGIN` / `COMMIT` interactive transactions.
2. **`db.batch([...])` is a single SQLite transaction:** D1 executes all prepared statements in `db.batch([...])` sequentially inside an implicit transaction. Any SQLite error (`UNIQUE`, `FOREIGN KEY`, `CHECK`, or trigger `RAISE(ABORT, ...)`) aborts execution and rolls back every earlier statement in the batch.
3. **Zero-row `UPDATE` trap:** A conditional `UPDATE ... WHERE current_version_number = ?` matching zero rows is **not** a SQLite error (`meta.changes === 0`), so later statements in the same batch would still commit if unguarded.
4. **Database-enforced abort design (immediate constraints only):** Migration [`0001_audited_foundation.sql`](../worker/migrations/0001_audited_foundation.sql) orders the 5-statement batch as `audit_events` -> `competitions` head -> `prediction_versions` -> `effective_predictions` -> `idempotency_records`, using strictly **immediate** foreign keys and `BEFORE INSERT`/`BEFORE UPDATE` `RAISE(ABORT, ...)` triggers:
   - `trg_audit_events_validate_chain` and `trg_competitions_validate_audit_head` enforce contiguous per-competition `sequence_number` (`audit_head_seq + 1`) and predecessor hash matching.
   - `prediction_versions.audit_event_id` declares an immediate `FOREIGN KEY` to `audit_events(id)` and `trg_prediction_versions_validate_insert` cross-checks `competitions.audit_head_event_id`, exact equality across `audit_events` (`after_value_json`, predecessor `before_value_json`, `actor_id`, `actor_role`, `server_timestamp`, `action_type`, `request_id`, `previous_version_id`, `new_version_id`, `new_version_number`), `effective_predictions`, `competitions.lifecycle_state` (`'open'` for participants; neither `'draft'` nor `'final'` for admin repairs), active admin `roster_role`, `opens_at`, `exclusive_cutoff_at`, and `questions.question_cutoff_at`, raising `RAISE(ABORT, ...)` on any mismatch.
   - `trg_effective_predictions_validate_insert` and `trg_effective_predictions_validate_update` verify that `original_version_id` never changes, `current_version_number` increments by `1`, `competitions.audit_head_event_id = NEW.last_audit_event_id`, and `last_audit_event_id` matches the newly inserted `audit_events` row.
   - `BEFORE UPDATE` and `BEFORE DELETE` triggers reject ordinary mutations or deletions on `prediction_versions`, `audit_events`, and `idempotency_records`, and reject `DELETE` on `effective_predictions` (withdrawals and evidenced withdrawal repairs append a new version).
   - Post-batch `meta.changes === 1` checks execute outside `db.batch`'s idempotency-replay `catch` block so an anomalous driver row count is never misreported as a replay.
   - Transient `AUDIT_CHAIN_CONFLICT` contention during parallel submissions uses bounded retries (default `24`) with `1–6 ms` CSPRNG jitter so all 8 participants can commit simultaneously without unbounded loops.
5. **Empirically verified `workerd` D1 engine constraints:**
   - `DEFERRABLE INITIALLY DEFERRED` foreign key violations fail at Durable Object implicit commit time rather than during statement execution, causing `workerd` D1 to trip `broken.inputGateBroken` (`internal error`) instead of returning a clean SQLite constraint error. Using an acyclic immediate-FK statement order avoids deferred constraints entirely.
   - `workerd` enforces `SQLITE_LIMIT_LIKE_PATTERN_LENGTH = 50`. Timestamp constraints therefore use `length(col) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', col) = col` (canonical millisecond UTC `YYYY-MM-DDTHH:MM:SS.SSSZ`), and SHA-256 hex checks use `length(col) = 64 AND trim(col, '0123456789abcdef') = ''`.

---

## 3. Family-Scale Capacity and Cost Envelope (`#21`)

Illustrative annual workload for Gentlemen’s Lunch:

- **Participants & questions:** 8 entrants × 23 questions = 184 active slots.
- **Revisions:** Assuming 10 saved/submitted versions per slot = **1,840 mutations/year**.
- **D1 row writes per accepted mutation:** 5 rows (`prediction_versions`, `audit_events`, `competitions` head update, `effective_predictions`, `idempotency_records`) = **~9,200 row writes/year**, plus claim/session writes, outcome certifications, and checkpoint outbox writes (**< 25,000 writes/year total**, or < 5,000 writes even if all 8 participants revise every question 10 times on deadline night).
- **Storage footprint:** 1,840 versions + 1,840 audit events at ~1 KB combined per mutation ≈ **2–5 MB/year** including indexes.
- **Comparison with Cloudflare Free limits:**
  - Workers Free: 100,000 requests/day, 10 ms CPU time per invocation. (Web Crypto SHA-256 over a < 1 KB canonical JSON envelope takes < 0.2 ms CPU.)
  - D1 Free: 5,000,000 rows read/day, 100,000 rows written/day, 5 GB total storage.
  - **Assessment:** Family competition traffic is > 10× below daily Free-tier burst limits and > 1,000× below storage limits, subject to verifying account-wide sharing on the maintainer’s Cloudflare account before provisioning. Paid Workers starts at $5/month if higher CPU or account limits are ever needed.

---

## 4. Tamper-Evidence Threat Model and Privacy Boundaries (`#24`, `#28`, `#3`)

- **What D1 triggers and hash links guarantee:** Every accepted mutation through `AuditedPredictionService` records a canonical SHA-256 `event_hash` chained to `previous_event_hash` (`GENESIS` -> `1..N`), binds `original_version_id` permanently to version `1`, binds every `prediction_versions` row 1-to-1 to its `audit_events` row, and blocks accidental `UPDATE`/`DELETE` statements in normal application code. `verifyCompetitionAuditChain` verifies contiguous sequences, `schema_version = 1`, SHA-256 digests, full 1-to-1 equality across `audit_events` and `prediction_versions`, and full replay equivalence against `effective_predictions`.
- **What D1 alone does NOT guarantee:** A database audit table is **not tamper-proof**. A privileged Cloudflare account administrator can drop SQLite triggers, rewrite rows, and recompute in-database hashes. Detecting privileged database rewrites or silent truncation requires exporting signed/anchored checkpoints (`sequence_number`, `event_hash`, timestamp) to an independently retained witness store (`#28`) alongside encrypted off-account backups (`#29`).
- **Authentication & runtime isolation:**
  - `wrangler.jsonc` defaults `ENVIRONMENT` to `"local_dev"`, while `"local_test"` is injected exclusively in `vitest.config.ts` alongside `TEST_MIGRATIONS`.
  - `AuditedPredictionService` checks trusted runtime bindings (`cloudflare:workers`) and rejects `synthetic_local_only` actors whenever the runtime is outside verified `local_test` mode. `worker/src/index.ts` exports no synthetic actor minting or seeding helpers.
- **Privacy, redaction & conservative admin repair rules:**
  - Claim codes, session tokens, passwords, cookies, and private keys are rejected by both application validation (`assertNoSecretMaterial`) and SQLite `CHECK` constraints before reaching `prediction_versions` or `audit_events`.
  - Pre-reveal predictions are readable only by their enrolled authenticated participant owner (all protected reads re-verify `participants` enrollment and current `roster_role`).
  - `listRedactedActivityEvents` returns strictly operational fields (`competitionId`, `sequenceNumber`, `actionType`, `actorId`, `actorRole`, `participantId`, `questionId`, `serverTimestamp`, `previousVersionNumber`, `newVersionNumber`) and strips `eventHash`, `previousEventHash`, internal record UUIDs, `requestId`, `idempotencyKey`, `reason`, `evidenceRef`, `beforeValueJson`, and `afterValueJson` so entrant-admins cannot reconstruct hidden pre-reveal answers via hash preimage search (`#3`).
  - **Admin self-repair policy (`#30`, `#31`):** Until maintainers explicitly approve an alternative rule, `admin_repair` is fail-closed against self-repair (`actor_id != participant_id` enforced in both `AuditedPredictionService` and SQLite `CHECK` constraints) so Robert and Jack must execute evidenced repairs on each other’s entries rather than unilaterally altering their own picks. Both non-null value repairs and evidenced withdrawal repairs (`answer: null`) are supported without overwriting original versions.

---

## 5. Source of Truth and Open Maintainer Decisions

### Current source-of-truth boundary (`#23`, `#33`)

- Reviewed repository JSON (`seasons/`, `players.json`, `aliases.json`, `history.json`) and `scripts/glcore.py` remain the sole authoritative competition and scoring records today.
- `worker/` and `gentlemens-lunch-staging` operate exclusively on synthetic test fixtures (`SYNTH-GL27`, `SYNTH-STAGE-SMOKE-2026`), and `gentlemens-lunch-production` remains empty until the open decisions below and [`docs/d1-operations.md`](d1-operations.md) prerequisites are approved.

### Decisions requiring maintainer sign-off before live deployment

1. **Cloudflare account ownership and API origin (`#21`, `#22`):** Confirm shared maintainer custody of the Cloudflare account (Jack’s Cloudflare account (`jackheaps98`) currently holds `gentlemens-lunch-staging` and `gentlemens-lunch-production`) and approve a same-site custom domain (recommended: `api.molinagentlemen.us` so `Secure; HttpOnly; SameSite=Lax` host-only cookies work reliably on mobile Safari without third-party cookie blocking) vs. an alternative approved route. No DNS change is made in Phase 1 or Phase 2.
2. **Administrator authentication (`#21`, `#22`, `#30`):** Select Cloudflare Access JWT verification (issuer, audience, JWKS signature) vs. dedicated administrator claim/session credentials for Robert and Jack.
3. **Independent witness & backup custody (`#28`, `#29`):** Designate the off-Cloudflare retention target and key holder for audit checkpoints and encrypted D1 backups, plus acceptable RPO/checkpoint interval before accepting live native picks.
4. **D1-to-Python scoring boundary (`#32`):** Approve how revealed/locked effective revisions export to `scripts/glcore.py` without exposing hidden pre-reveal answers in public Git or GitHub Actions artifacts.
5. **GL27 intake go/no-go (`#2`, `#33`):** Keep GL27 on a single verified intake channel for December 4, 2026 (exclusive cutoff `2026-12-05T05:00:00.000Z`, i.e., December 5 at `00:00:00` Eastern) unless maintainers explicitly authorize and rehearse native cutover across all gates.
