# Hourly price scheduler (Cloudflare Cron + GitHub Actions)

GitHub Actions `schedule` triggers are best-effort and frequently delayed or dropped on low-traffic repositories ([#102](https://github.com/roobm22/gentlemens-lunch/issues/102)). To deliver reliable hourly price updates without risking submission infrastructure or committing 24 times a day, Gentlemen’s Lunch splits the daily and hourly triggers:

| Trigger | Where | Mode | Commits to `main`? | Deploys Pages? | Kill switch |
| --- | --- | --- | --- | --- | --- |
| Daily at `21:30 UTC` | `.github/workflows/refresh-and-deploy.yml` (`schedule`) | Daily | Yes (`prices.json`, `site/data/`) | Yes | Standard workflow |
| Manual dispatch | Actions → **Refresh prices and deploy site** (`mode` defaults to `daily`) | `daily` (or `hourly`) | Yes for `daily`; **never** for `hourly` | Yes (from `main` only) | `PHASE6_HOURLY_PRICES` for `hourly` |
| Hourly at `:17` | Isolated Cloudflare Worker [`hourly-scheduler/`](../hourly-scheduler/) | `hourly` (`workflow_dispatch`) | **Never** | Yes (when `PHASE6_HOURLY_PRICES == 'true'`) | Delete `PHASE6_HOURLY_PRICES` (instant) or delete/remove cron on Worker |

## Safety and isolation design

1. **Workflow-level safeguards (`.github/workflows/refresh-and-deploy.yml`):**
   - `workflow_dispatch` accepts an optional choice input `mode` (`daily` default, `hourly` option).
   - **Kill switch at execution:** When `inputs.mode == 'hourly'` and repository variable `PHASE6_HOURLY_PRICES != 'true'`, the run enters the separate `pages-hourly-off` concurrency group (so it never displaces a real run) and skips `build`, `commit`, and `deploy`.
   - **No commits on hourly dispatches:** Both the `writeback` step and the `commit` job (and write-back artifact upload) explicitly exclude `inputs.mode == 'hourly'`, so an hourly dispatch can never push a commit to `main` even when flags or stale-commit thresholds fire.
   - **Daily schedule preserved, no duplicate hourly cron:** GitHub’s native `30 21 * * *` daily cron stays active; the duplicate best-effort GitHub `17 * * * *` cron is removed so GitHub cannot fire delayed duplicates alongside the Cloudflare cron.
   - **Default branch gate:** `commit` and `deploy` require `github.ref == 'refs/heads/main'`. Feature-branch dispatches run read-only checks only.

2. **Isolated Cloudflare Scheduled Worker (`hourly-scheduler/`):**
   - Separate Worker script `gentlemens-lunch-hourly-scheduler` on the Cloudflare Workers Free plan (no paid services, no DNS changes).
   - `workers_dev: false`, `preview_urls: false`, **no routes**, **no D1/KV/R2 bindings**, **no Resend or invitation secrets**. HTTP `fetch()` returns `404` (`Cache-Control: no-store`).
   - Enforces `GITHUB_REF == "main"` and `DISPATCH_MODE == "hourly"` in code, verifies `GET /repos/roobm22/gentlemens-lunch` returns `default_branch == "main"`, refuses `3xx` redirects (`redirect: "manual"`), and fails closed with sanitized error logs (never printing tokens).
   - Checks `GET /repos/roobm22/gentlemens-lunch/actions/workflows/refresh-and-deploy.yml/runs?branch=main&per_page=10` before dispatching: skips if any run is active (`queued`, `in_progress`, `waiting`, `requested`, `pending`) or if a non-skipped/non-cancelled `schedule`/`workflow_dispatch` run started within `MIN_DISPATCH_INTERVAL_MINUTES` (45 minutes).

## Required least-privilege credential

Create a **fine-grained GitHub personal access token** (not a classic PAT, and never a token with `repo`, `contents`, or `workflow` write scopes):

- **Resource owner:** `roobm22` (or collaborator access to `roobm22/gentlemens-lunch`)
- **Repository access:** Only select repositories → `roobm22/gentlemens-lunch`
- **Repository permissions:**
  - **Actions:** Read and write
  - **Metadata:** Read-only (automatically required by GitHub; used to verify `default_branch == "main"`)
  - All other permissions: **No access**
- **Expiration:** Choose a bounded expiry (for example 90–365 days) and rotate before expiry.

Store it only as a Cloudflare Worker secret on `gentlemens-lunch-hourly-scheduler` (never in Git, `wrangler.jsonc`, logs, or command arguments):

```sh
# From worker/ (using the repository's installed Wrangler)
npx wrangler secret put GITHUB_DISPATCH_TOKEN --config ../hourly-scheduler/wrangler.jsonc < /path/to/private-token-file
```

## Deploy, verify, and disable

Commands run from `worker/` after the workflow PR is merged to `main` and maintainer approval is recorded:

1. **Confirm Cloudflare account and dry-run bundle:**
   ```sh
   npx wrangler whoami
   npx wrangler deploy --dry-run --config ../hourly-scheduler/wrangler.jsonc --outdir "$(mktemp -d)"
   ```
2. **Deploy the isolated Worker and set `GITHUB_DISPATCH_TOKEN`:**
   ```sh
   npx wrangler deploy --config ../hourly-scheduler/wrangler.jsonc --tag "$(git rev-parse --short HEAD)" --message "Hourly price scheduler (#102)"
   npx wrangler secret put GITHUB_DISPATCH_TOKEN --config ../hourly-scheduler/wrangler.jsonc
   ```
3. **Verify:**
   - Confirm `wrangler deployments list --config ../hourly-scheduler/wrangler.jsonc` shows the deployed version and `17 * * * *` cron trigger.
   - Verify an hourly dispatch (`gh workflow run refresh-and-deploy.yml --ref main -f mode=hourly`) completes with `build: success`, `commit: skipped`, `deploy: success`, and zero new commits on `main`.
   - Record the deployment and verification in [operations-log.md](operations-log.md).

4. **Disable or roll back:**
   - **Immediate stop (seconds):** delete repository variable `PHASE6_HOURLY_PRICES` (Settings → Secrets and variables → Actions → Variables). Hourly dispatches immediately skip every job without touching Cloudflare.
   - **Full Worker removal:** `npx wrangler delete --config ../hourly-scheduler/wrangler.jsonc` (does not affect `gentlemens-lunch-worker-production` or D1) and revoke the fine-grained PAT in GitHub.
