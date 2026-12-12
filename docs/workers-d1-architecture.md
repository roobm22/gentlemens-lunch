# Workers and D1 Simplified Competition Architecture

This document records the technical design, transaction invariants, privacy boundaries, and maintainer decisions for the Gentlemen’s Lunch native backend (`#21`, `#22`, `#23`, `#24`, `#25`, `#3`, `#28`, `#29`).

The implementation in [`worker/`](../worker/) delivers the Phase 3 simplified, trust-based competition backend on top of the PR #34/#35 audited D1 foundation. **Status (December 2026):** the production Worker is live at `api.molinagentlemen.us` and took GL27 picks; the static site, Python scoring (`scripts/glcore.py`) and certification stay as described in the README. Sections below record the original Phase 3 design, written before go-live; where they disagree with the [operations runbook](operations-runbook.md), the runbook wins.

> [!NOTE]
> **Phase 3 Product Decision (Supersedes `#4` and `#30`), itself superseded on 2026-12-04:** Phase 3 rejected participant registration, access codes, passwords, email logins and web admin portals, and let a contestant select their name from the public roster to write picks (`identity_assurance = 'self_selected'`). On **2026-12-04 the maintainer reversed the name-selection decision for writes** after finding that anyone could open the site, choose another contestant’s name and submit, revise or withdraw that contestant’s picks. **Every prediction write now requires the contestant’s own private invitation link** (see [Participant access](#participant-access-since-2026-12-04)). There are still no accounts, passwords or email logins: possession of the link is the credential. Participant access still grants **zero** read access to hidden pre-reveal answers or historical audit internals.

---

## 1. Architecture Summary

| Component | Selected Approach | Current Status |
| --- | --- | --- |
| Public website | Static HTML/CSS/JS on GitHub Pages (`site/`) | Live; `site/config.js` sets `apiBaseUrl` to `https://api.molinagentlemen.us` (status as of 2026-12-12) |
| Official scoring | Existing Python engine (`scripts/glcore.py` + `scripts/d1_scoring_bridge.py`) | Authoritative and unchanged; D1 bridge verified across `GL23`–`GL26` & synthetic `GL27` |
| Native Worker API | Cloudflare Worker in strict TypeScript (`worker/src/api.ts`) | Origin-allowlisted CORS; live in production at `api.molinagentlemen.us` since 2026-12-03 (releases in the [operations log](operations-log.md)) |
| Competition database | Cloudflare D1 (SQLite) with migrations in `worker/migrations/` | `gentlemens-lunch-production` holds the GL27 picks (revealed 2026-12-09); `0006` applied 2026-12-05, `0007` on 2026-12-09; `0008` [not yet recorded as applied](operations-runbook.md#apply-migration-0008-invitation-link-assurance) |
| CI validation | Read-only GitHub Actions workflow (`.github/workflows/worker-ci.yml`) | Runs `npm ci`, `tsc`, `workerd` D1 tests (`25`), `test:ops` (`9`), `test:frontend`, Python Phase 4/5 tests, local migrations & offline dry-runs |
| Permanent users & roster | `users` table linked to annual `participants.user_id` | Implemented in `0002`; repeatable private importer `worker/scripts/import-roster.mjs` |
| Participant access | Private invitation link (`X-GL-Invitation` token) required for every pre-deadline write; name selection removed | Enforced in `api.ts` (`requireInvitationForWrite`) before the body is read; token store in `invitations.ts` (`0004`–`0006`) |
| Privileged operations | Restricted to authorized repository and Cloudflare CLI operators | `/api/admin/*` disabled (`403 ADMIN_API_DISABLED`) on public HTTP Worker |
| Historical archive | Immutable `historical_*` tables + `answer_aliases` | Repeatable migration & reconciliation in `worker/scripts/migrate-history.mjs` (tested locally) |
| Audit & backups | Internal SHA-256 hash-linked `audit_events` + Cloudflare D1 Time Travel (7-day Free) + GitHub Actions public backups & weekly snapshots | Verified in Phase 4 (`docs/backup-and-snapshots.md`); optional manual encrypted export retained in `backup-d1.mjs` |

---

## 2. Trust Model and Identity Provenance (`identity_assurance`)

Every row in `audit_events` and `prediction_versions` records an explicit `identity_assurance` level enforced by column `CHECK` constraints and SQLite `BEFORE INSERT` triggers (`0002_simplified_competition_backend.sql`, rebuilt unchanged by `0007` and widened by `0008_invitation_link_assurance.sql`) and included in the canonical SHA-256 `event_hash`:

| Level | Meaning | Allowed `actor_role` |
| --- | --- | --- |
| `invitation_link` | Participant write made with the contestant’s own private invitation link. Recorded by the Worker on every participant write once migration `0008` is applied and that Worker is released (issue #63; **not applied in production yet**, see the [procedure](operations-runbook.md#apply-migration-0008-invitation-link-assurance)). Proves possession of the link, not an independently verified identity. | `participant` |
| `self_selected` | Earlier label for participant writes, kept valid and never rewritten. Before 2026-12-04 it meant the participant chose their name from the public roster. From 2026-12-04 until `0008` and the Worker that records `invitation_link` are both live in production, link-authenticated writes were still stored as `self_selected`, so rows from before and after 2026-12-04 cannot be told apart by this column (use the timestamp). A Worker version older than that release (a rollback target) still writes it. | `participant` |
| `verified_operator` | Authenticated Cloudflare/repository operator acting via privileged tooling. | `admin`, `system` |
| `synthetic_local_test` | Isolated Vitest Miniflare test harness actor (`ENVIRONMENT === "local_test"` + `TEST_MIGRATIONS`). Blocked outside `local_test`. | `participant`, `admin` |
| `historical_import` | Authoritative archive migration provenance. | `participant`, `system` |
| `legacy_unclassified` | Pre-`0002` staging smoke rows only (`BEFORE INSERT` triggers forbid this value on all new inserts). | Backfill only |

Key separation guarantees:
- **Participant actors cannot read private state:** the `SelfSelectedParticipantActor` that the HTTP layer builds after resolving an invitation is rejected (`401 UNAUTHENTICATED`) by `getEffectivePrediction`, `listPredictionVersions`, `listRedactedActivityEvents`, and `adminRepairPrediction`.
- **Emails stay strictly private:** Private emails reside in `users.email` (nullable, case-normalized unique) and are never returned by any public HTTP route, never recorded in `audit_events` or `prediction_versions` (blocked by `assertNoEmailMaterial`), and never emitted in importer logs.

---

## 3. Worker API Surface and Privacy Rules (`#22`, `#25`, `#3`)

| Method & Route | Purpose | Privacy / Enforcement |
| --- | --- | --- |
| `GET /health` | Service readiness status | Reports `publicSubmissionsEnabled: true`, `adminApiEnabled: false` |
| `GET /api/competitions` | List non-draft competitions | Excludes `draft`; shows window & reveal status |
| `GET /api/competitions/:id` | Competition metadata, active roster & questions | Roster exposes `{ participantId, displayName }` only; zero emails |
| `GET /api/competitions/:id/predictions` | Revealed predictions (optional `?participantId=`) | Returns `403 PREDICTIONS_HIDDEN` before `reveals_at`/reveal state; after reveal returns effective non-withdrawn picks only |
| `GET /api/competitions/:id/results` | Published historical results, standings & champions | Returns `403 PREDICTIONS_HIDDEN` before reveal |
| `POST /api/competitions/:id/predictions` | Single question submit or revision | Requires the contestant’s invitation token (`401 INVITATION_REQUIRED` without one). Enforces active user, open window, cutoffs, idempotency, 3s rapid-duplicate cooldown; returns opaque `PublicSubmissionConfirmation` (`req_*`) without version numbers or audit hashes |
| `POST /api/competitions/:id/submissions` | Atomic full-sheet replacement submission | Requires the invitation token. Validates all items upfront; commits all questions in one `db.batch(...)` or rolls back completely |
| `POST /api/competitions/:id/predictions/withdraw` | Pre-deadline prediction withdrawal | Requires the invitation token. Appends `'withdraw'` version; rejects if no active pick (`409 NO_SUBMISSION_TO_WITHDRAW`) |
| `POST /api/invitations/resolve` | Resolve a private link to its contestant and own saved picks | Token in `X-GL-Invitation`; frozen while `SUBMISSIONS_PAUSED` |
| `ALL /api/admin/*` | Disabled public admin surface | Always returns `403 ADMIN_API_DISABLED` |

All HTTP responses include strict origin-allowlisted CORS (`ALLOWED_ORIGINS` per environment, `Vary: Origin`, `403 FORBIDDEN_ORIGIN` on disallowed preflights and cross-origin writes), `Cache-Control: no-store, no-cache, must-revalidate, private`, `Pragma: no-cache`, and `X-Content-Type-Options: nosniff`. JSON bodies are capped at `64 KiB` (`413`) with strict `Content-Type: application/json` (`415`).

### Participant access since 2026-12-04

Maintainer decision of 2026-12-04: name selection no longer authorizes any write. The rules the Worker enforces for `POST …/predictions`, `…/submissions` and `…/predictions/withdraw` (and any future participant mutation) are:

1. **Order of checks.** CORS and origin, HTTPS (deployed environments) and the `SUBMISSIONS_PAUSED` stop (`503`) come first. Then the invitation token is resolved, **before the body is read**, so a request without a valid link learns nothing from content-type, size, validation, idempotency or deadline errors. Only after that does the body parse, the participant match, idempotency, the deadline and the audited write run.
2. **Token states.** A missing or blank `X-GL-Invitation` header is `401 INVITATION_REQUIRED`. A malformed, unknown, revoked or reissue-replaced token is `401 INVITATION_INVALID`. An expired token (invitations expire at the cutoff) is `401 INVITATION_EXPIRED`. A token for another competition, or a body `participantId` that differs from the token’s contestant, is `403 INVITATION_MISMATCH`. An invitation for a deactivated contestant does not resolve. Error bodies never contain a token or an address.
3. **The token decides who acts.** The audited actor is the invitation’s contestant, never a name the caller typed. The body’s `participantId` must equal it.
4. **No fallback.** No runtime (production, staging, `local_dev`, `local_test`) accepts a tokenless write. Local, review and rehearsal tooling mint synthetic invitations in their disposable databases. The `local_test` gate (`isVerifiedLocalTestRuntime`) still only governs synthetic actors used by direct service tests, which do not go through HTTP.
5. **Recovery.** A lost or exposed link is replaced with an operator [reissue](operations-runbook.md#reissue-a-lost-or-disclosed-invitation), which needs migration `0006`. Apply `0006` to production before releasing the Worker that enforces links ([operations runbook](operations-runbook.md#enforce-mandatory-invitation-links)).

Possession of a link establishes possession of the link, not an independently verified identity. Existing stored predictions, the audit chain, deadlines, scoring and reveal logic are unchanged.

---

## 4. Verified D1 Transaction and Duplicate Protection Semantics (`#24`, `#25`)

1. **Interactive transactions are unavailable:** D1 executes `db.batch([...])` as one implicit SQLite transaction; any constraint or trigger `RAISE(ABORT, ...)` rolls back the entire batch (both for single 5-statement mutations and `5 × N`-statement full-sheet submissions).
2. **Idempotent retries vs. rapid double-clicks vs. intentional revisions:**
   - Replaying the same `idempotencyKey` (body or `Idempotency-Key` header) with identical payload returns `200` `{ status: "replayed" }` with the original confirmation; reusing a key with a modified payload returns `409 IDEMPOTENCY_CONFLICT`.
   - Double-clicking with a new key within `rapidDuplicateWindowMs` (default `3000 ms`) of the last committed version for `(competitionId, participantId, questionId)` returns `429 RAPID_DUPLICATE_SUBMISSION` **without inspecting answer values** (zero hidden-answer oracle).
   - After the cooldown window, intentional revisions—even with an identical answer—append a new version in `prediction_versions` while preserving `original_version_id` and full withdrawal/revision history.
3. **Contention retries:** Concurrent writes across all 9 contestants retry `AUDIT_CHAIN_CONFLICT` up to 24 times with 1–6 ms CSPRNG jitter.

---

## 5. Historical Preservation and Communication Readiness (`#14`, Section 11)

- **Historical migration (`worker/scripts/migrate-history.mjs`):** Preserves `GL22` (champion summary: Jack, 40 pts) and `GL23`–`GL26` (96 questions, 768 original raw + canonical picks, 96 official results, 33 standings rows, 5 champions, 179 `answer_aliases`) in immutable `historical_*` tables (`BEFORE UPDATE`/`DELETE` triggers). Missing `2017–2021` records, partial `GL22` standings, and missing/date-only historical open/close timestamps are flagged explicitly rather than fabricated.
- **Future email communications (`worker/src/communications.ts`):** Defines typed notification events (invitations, confirmations, missing-prediction reminders, deadline reminders, reveals, standings, final results, winner announcements) and internal D1 recipient queries, strictly separated from authentication and disabled (`DisabledPhase3EmailAdapter`) in Phase 3.

---

## 6. Capacity Envelope (`#21`) and Go-Live Decisions (resolved at the GL27 activation)

- **Capacity:** Nine contestants × 23 questions × 10 versions ≈ 2,070 mutations/year (~10,350 D1 row writes/year plus historical archive ~1,200 rows) — comfortably within Cloudflare Workers/D1 Free limits (100k writes/day, 5M reads/day, 5 GB storage).
- **Decisions before live production cutover (`#21`, `#22`, `#32`, `#33`):**
  1. Confirm shared maintainer Cloudflare account custody (Robert + Jack) and approve API origin (`api.molinagentlemen.us` vs. alternative) before adding any DNS/Worker route.
  2. Run a manual `workflow_dispatch` verification of `monthly-public-backup.yml` and `weekly-standings-snapshot.yml` on `main`; rely on Cloudflare D1 Time Travel (7-day Free retention) for complete database recovery (`docs/backup-and-snapshots.md`).
  3. Approve the private D1-to-Python export path (`#32`) for post-reveal scoring into `scripts/glcore.py`.
  4. Decide separately when/whether to migrate `gentlemens-lunch-production` and connect the static frontend to the Worker API (`#33`).
