# Gentlemen’s Lunch — Worker & D1 Backend

Cloudflare Worker and D1 backend package implementing permanent users, prediction submissions that require the contestant’s private invitation link (`#22`, `#25`; name selection removed 2026-12-04), immutable historical preservation, atomic SHA-256 hash-linked audit history (`#23`, `#24`), encrypted backups/checkpoints (`#28`, `#29`), and isolated `local_dev`, `staging`, and `production` environments.

> **Deployment status:** No Worker is publicly deployed or routed (`workers_dev: false`, `preview_urls: false`, no routes), `/api/admin/*` returns `403 ADMIN_API_DISABLED`, and `gentlemens-lunch-production` remains intentionally empty pending maintainer authorization (`#21`, `#33`). Do not commit real participant emails, Cloudflare API tokens, `.dev.vars*`, or unreleased competition picks.

## Local Verification

From the repository root (requires Node.js 20, 22, or 24+ and `sqlite3`):

```sh
cd worker
npm ci
npm run check
npm run test:ops
```

- `npm run check` runs `tsc --noEmit` and Vitest in Cloudflare’s local `workerd` runtime (`@cloudflare/vitest-plugin`), applying `0001_audited_foundation.sql` and `0002_simplified_competition_backend.sql` and running `23` tests across audited mutations, security/privacy boundaries, and Phase 3 HTTP API contracts.
- `npm run test:ops` verifies historical archive migration & reconciliation (`migrate-history.mjs`), synthetic GL27 roster import & conflict/staging guards (`import-roster.mjs`), and encrypted backups, HMAC checkpoints, tamper detection, health checks, and isolated restores (`backup-d1.mjs`, `pre-migration-backup.mjs`, `restore-verify.mjs`).

To apply migrations manually to a local disposable Wrangler D1 SQLite database (`local_dev`):

```sh
cd worker
CI=1 npx wrangler d1 migrations apply gentlemens-lunch-local-synth --local
```

## Operational CLI Commands

- **Private roster import (`import-roster.mjs`):**
  ```sh
  npm run import:roster -- --file ~/.config/gentlemens-lunch/gl27-roster.private.json --target local --dry-run --verify-history --ensure-competition
  ```
- **Historical migration & reconciliation (`migrate-history.mjs`):**
  ```sh
  npm run migrate:history -- --preview
  ```
- **Optional manual pre-migration encrypted backup + restore check (`pre-migration-backup.mjs`):**
  (Not required under the Phase 4 Time Travel + GitHub Actions backup strategy; retained as an optional manual operator utility.)
  ```sh
  GL_BACKUP_KEY_FILE=~/.config/gentlemens-lunch/backup.key \
  npm run backup:pre-migration -- --source d1 --env staging --out-dir ~/Backups/gentlemens-lunch-staging
  ```

See [docs/workers-d1-architecture.md](../docs/workers-d1-architecture.md) for the simplified trust model, API contract, and audit guarantees, [docs/backup-and-snapshots.md](../docs/backup-and-snapshots.md) for Cloudflare D1 Time Travel recovery and automated GitHub Actions backups/snapshots, and [docs/archive/d1-operations.md](../docs/archive/d1-operations.md) for D1 inventory and go-live prerequisites.
