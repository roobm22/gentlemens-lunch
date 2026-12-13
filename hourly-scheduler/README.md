# Gentlemen’s Lunch — Isolated Hourly Price Scheduler Worker

Standalone Cloudflare Scheduled Worker (`gentlemens-lunch-hourly-scheduler`) that triggers hourly market price refreshes on `.github/workflows/refresh-and-deploy.yml` (`mode: hourly`) so hourly updates do not depend on GitHub Actions’ best-effort `schedule` trigger ([#102](https://github.com/roobm22/gentlemens-lunch/issues/102)).

## Isolation and safety guarantees

- **Zero submission or database access:** No D1 bindings, no KV/R2 bindings, no Resend or invitation secrets, no public routes, `workers_dev: false`, `preview_urls: false`.
- **Hourly never commits:** Dispatches only `{"ref":"main","inputs":{"mode":"hourly"}}`. `refresh-and-deploy.yml` double-gates hourly dispatches so the `commit` job is always skipped and only the ephemeral GitHub Pages artifact deploys.
- **Execution-time kill switch:** Deleting or changing repository variable `PHASE6_HOURLY_PRICES` stops hourly runs immediately at workflow execution time (jobs are skipped in an isolated `pages-hourly-off` concurrency group).
- **Duplicate-run prevention:** Before dispatching, verifies `default_branch == "main"` and inspects recent `main` runs; skips if any run is already active (`queued`, `in_progress`, `waiting`, `requested`, `pending`) or if a non-skipped/non-cancelled `schedule`/`workflow_dispatch` run started within `MIN_DISPATCH_INTERVAL_MINUTES` (45 minutes).
- **Least-privilege credential:** Requires a single Cloudflare Worker secret `GITHUB_DISPATCH_TOKEN` — a fine-grained GitHub PAT restricted exclusively to `roobm22/gentlemens-lunch` with **Actions: Read and write** (plus GitHub’s automatic **Metadata: Read-only**). Never store credentials in Git or `wrangler.jsonc`.

## Local verification

From the repository root (zero extra npm dependencies; uses Node 22’s built-in test runner and `worker/`’s installed Wrangler):

```sh
node --test hourly-scheduler/test/index.test.mjs
(cd worker && npx wrangler deploy --dry-run --config ../hourly-scheduler/wrangler.jsonc --outdir "$(mktemp -d)")
```

## Operator deployment & rollback

See [docs/hourly-price-scheduler.md](../docs/hourly-price-scheduler.md) for credential creation, deployment, verification, and disable/rollback commands.
