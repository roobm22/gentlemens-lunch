# Gentlemen’s Lunch — Worker & D1 Backend

Cloudflare Worker and D1 database package implementing versioned competition storage (`#23`), atomic hash-linked audited prediction mutations (`#24`), and explicit isolated Cloudflare D1 environments (`local_dev`, `staging`, and `production`).

> **Deployment status:** No Worker is publicly deployed or routed (`workers_dev: false`, `preview_urls: false`, no routes), all HTTP write methods fail closed (`401`), and `gentlemens-lunch-production` remains intentionally empty pending staging acceptance and maintainer authorization (`#21`, `#33`). Do not commit Cloudflare API tokens, `.dev.vars*`, secrets, or unreleased competition picks.

## Local Verification

From the repository root (requires Node.js 20, 22, or 24+ and npm):

```sh
cd worker
npm ci
npm run check
```

`npm run check` runs:

1. `npm run typecheck` — `tsc --noEmit` in strict TypeScript mode.
2. `npm run test` — Vitest inside Cloudflare’s local `workerd` runtime (`@cloudflare/vitest-plugin`), applying `migrations/0001_audited_foundation.sql` to an isolated local D1 SQLite instance and verifying submissions, revisions, withdrawals, evidenced admin repairs, idempotent retries, concurrency conflicts, batch rollbacks, immutability triggers, deadline cutoffs, hash-chain verification, and Wrangler environment isolation.

To apply migrations manually to a local disposable Wrangler D1 SQLite database (default top-level `local_dev` target):

```sh
cd worker
CI=1 npx wrangler d1 migrations apply gentlemens-lunch-local-synth --local
```

## Explicit Remote Environments

Top-level Wrangler defaults target the disposable local placeholder database (`gentlemens-lunch-local-synth`). Remote D1 operations require an explicit environment flag (`--env staging` or `--env production`), `--remote`, and authenticated maintainer Wrangler credentials (`npx wrangler login`):

```sh
# Inspect staging migration state (read-only)
npx wrangler d1 migrations list gentlemens-lunch-staging --remote --env staging

# Apply approved migrations to staging only
npx wrangler d1 migrations apply gentlemens-lunch-staging --remote --env staging

# Inspect production migration state (read-only; do not migrate production without maintainer sign-off)
npx wrangler d1 migrations list gentlemens-lunch-production --remote --env production
```

GitHub Actions (`.github/workflows/worker-ci.yml`) runs read-only local checks (`npm ci`, `typecheck`, `test`, disposable local migration validation, and offline `--dry-run` bundle builds) on pull requests and `main` without Cloudflare credentials, remote migrations, or automatic deployment.

See [docs/workers-d1-architecture.md](../docs/workers-d1-architecture.md) for transaction semantics and capacity modeling, and [docs/d1-operations.md](../docs/d1-operations.md) for provisioned D1 identifiers, Time Travel, off-account backup/recovery procedures, external audit checkpoints, and go-live prerequisites.
