# Dependencies and security review

What the project installs, where it runs, and how to upgrade and review it. Data providers (Yahoo Finance, Kalshi, sports APIs) are services, not installed code: see [data sources](data-sources.md).

## Inventory

| Area | Runs in | What is installed | How it is pinned |
| --- | --- | --- | --- |
| Site (`site/`) | Visitors' browsers | Nothing third-party. The page loads only its own `app.js`, `submissions.js`, `config.js` and `style.css`, and an inline icon. `check_publication.py` rejects any other file in the Pages artifact. | Not applicable |
| Site build, scoring and release checks | Actions `build` job (Python 3.12), maintainers' machines | Python standard library only | Not applicable |
| Scheduled price refresh | Actions `build` job | `yfinance` and its 21 dependencies, used only by `scripts/providers.py` | Exact versions in [`requirements.txt`](../requirements.txt) |
| GL25 workbook check | Worker & D1 CI, maintainers' machines | `openpyxl` and `et_xmlfile` (`scripts/tests/test_scoring.py`, which reads the archived `archive/historical-sources/GL25/GL Standings 2025.xlsx`) | Exact versions (`openpyxl==3.1.5`, `et_xmlfile==2.0.0`) in the `pip install` step of [`worker-ci.yml`](../.github/workflows/worker-ci.yml); `release-checks.sh` skips the workbook test without `openpyxl` |
| Workflow safety tests | Actions runners, maintainers' machines | The system Ruby's YAML parser (skipped locally without Ruby) | Runner image |
| Worker runtime (`worker/src`) | Cloudflare | Nothing. The code imports only Cloudflare's built-in `cloudflare:workers`. | Not applicable |
| Worker tooling | Worker CI (Node 22), operators' machines | 6 direct dev dependencies, 207 packages in total: `wrangler` 4.171.0, `vitest` 4.1.12, `@cloudflare/vitest-plugin` 1.10.3, `@cloudflare/workers-types` 5.20261202.1, `typescript` 5.9.3, `@types/node` 22.20.7 | Exact versions in [`worker/package-lock.json`](../worker/package-lock.json); CI installs with `npm ci` |
| Repository scripts (`package.json`) | Maintainers' machines | Nothing: shortcuts to the Worker scripts | Not applicable |
| GitHub Actions | Actions runners | GitHub's own `checkout@v4`, `setup-python@v5`, `setup-node@v4`, `upload-artifact@v4`, `download-artifact@v4`, `upload-pages-artifact@v3` and `deploy-pages@v4` | Major-version tags (see [known gaps](#known-gaps)) |

Three locked npm packages run install scripts: `esbuild` and `workerd` (Wrangler's bundler and local runtime) and `fsevents` (macOS file watching). A new entry in that list deserves a look during review.

**Credentials.** Every workflow starts with `permissions: {}` and grants write access per job. Only the jobs that commit or deploy receive it, and only on `main`. `test_workflow_safety.py` enforces this in the release checks. The Pages site receives no credentials. Worker secrets are set with `wrangler secret put` and never stored in Git. [Publishing and recovery](operations-runbook.md#publishing-and-recovery)

## Routine upgrade

Make each upgrade a separate pull request, so its lockfile or pin diff is easy to review.

**Python price-refresh dependencies**
1. In a fresh virtual environment, run `pip install yfinance`.
2. Run `scripts/fetch_prices.py` in a scratch copy of the repository and confirm the quotes look right.
3. Replace the pins in `requirements.txt` with `pip freeze`, and update the verification note at the top of that file.
4. Confirm that every pin has a CPython 3.12 manylinux wheel, which is what the Actions runner uses.
5. Run `pip-audit -r requirements.txt`, then `python3 scripts/build.py` and `bash scripts/release-checks.sh`.

**Worker tooling**
1. In `worker/`, run `npm outdated` and read the release notes for any major version, especially Wrangler's.
2. Update `package.json`, then run `npm install` to refresh the lockfile. Check that the lockfile diff names only the packages you expected.
3. Run `npm audit` and the Worker suites: `npm run typecheck && npm run test && npm run test:ops && npm run test:frontend && npm run test:local-phone`.
4. A tooling upgrade does not change the deployed Worker by itself. Releasing a Worker still follows the [operations runbook](operations-runbook.md) and its approvals.

**GitHub Actions.** Bump the major tag in every workflow together, read the action's release notes, and let the workflow safety tests and CI pass.

## Security review

**When.** Before each season's picks open, when GitHub or npm reports an advisory for a listed package, and every three months in between. The three-month cadence is a proposal, not an agreed rule.

**Steps**
1. Run `npm audit --package-lock-only` in `worker/`.
2. Run `pip-audit -r requirements.txt` from a throwaway virtual environment.
3. Compare the inventory above with the manifests, the install-script list and the `uses:` lines in `.github/workflows/`. Update this page if anything changed.
4. Confirm that `bash scripts/release-checks.sh` passes. It covers the site file allowlist and workflow permissions.
5. Record the result below. Fix an advisory with an upgrade pull request. If it cannot be fixed yet, record why it does not affect this project.

| Date | Python (`requirements.txt`) | Worker tooling (`package-lock.json`) | Notes |
| --- | --- | --- | --- |
| 2026-12-09 | `pip-audit` 2.10.1: no known vulnerabilities in 22 pins | `npm audit`: 0 vulnerabilities in 207 packages | Pins resolved on Python 3.14 locally. Python 3.12 is exercised by every Actions build. Inventory created (#16). |

## Known gaps

These are open decisions, not settled policy.

- **Actions are pinned by tag, not commit SHA.** A moved tag would change the code that runs with deploy permission. Pinning to full SHAs, with Dependabot to propose updates, would close this.
- **No automated update or alert configuration in the repository.** There is no `.github/dependabot.yml`. Whether Dependabot alerts are enabled is a repository setting that this review did not verify.
- **`openpyxl` is pinned only in the CI step, not in `requirements.txt`.** It is used only by the GL25 workbook test.
