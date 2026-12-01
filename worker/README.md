# Gentlemen’s Lunch — Local Worker & D1 Foundation

Isolated local Cloudflare Worker and D1 database foundation implementing versioned competition storage (`#23`) and atomic, hash-linked audited prediction mutations (`#24`).

This package is **undeployed** and configured strictly with local synthetic bindings (`gentlemens-lunch-local-synth`). Do not add production Cloudflare account IDs, database IDs, secrets, or unreleased competition picks without maintainer approval (`#21`, `#33`).

## Local Verification

From the repository root (requires Node.js 20, 22, or 24+ and npm):

```sh
cd worker
npm ci
npm run check
```

`npm run check` runs:

1. `npm run typecheck` — `tsc --noEmit` in strict TypeScript mode.
2. `npm run test` — Vitest inside Cloudflare’s local `workerd` runtime (`@cloudflare/vitest-plugin`), applying `migrations/0001_audited_foundation.sql` to an isolated local D1 SQLite instance and verifying submissions, revisions, withdrawals, evidenced admin repairs, idempotent retries, concurrency conflicts, batch rollbacks, immutability triggers, deadline cutoffs, and hash-chain verification.

To apply migrations manually to a local disposable Wrangler D1 SQLite database:

```sh
cd worker
CI=1 npx wrangler d1 migrations apply gentlemens-lunch-local-synth --local
```

See [docs/workers-d1-architecture.md](../docs/workers-d1-architecture.md) for transaction semantics, capacity modeling, and open maintainer decisions.
