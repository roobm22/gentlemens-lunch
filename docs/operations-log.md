# Operations log

Append one row per production lifecycle change, Worker release or secret change, recovery and other operator decision. Use the record `lifecycle.mjs` prints. No addresses, tokens, picks or private file paths. [Runbook](operations-runbook.md)

## Releases

| When (UTC) | Worker version | Source | Git commit | Rollback target | Notes |
| --- | --- | --- | --- | --- | --- |
| 2026-12-03 04:29 | `bafa9ab2-a74f-4b6b-9e36-2727b3c6e3d6` | Upload | `744c4fa` (Worker code identical to `faf568d`) | none | First production code upload, untagged. **Verified 2026-12-04**: the live bundle matched a local `wrangler deploy --dry-run --env production` build of `744c4fa`/`faf568d` line for line. |
| 2026-12-03 04:48 | `d8e629f4…`, `bfa74f84…`, `d47a3b48…`, `9301196d-b9ce-4e25-831a-2f6e73238a39` | Secret changes | same code | previous version | Four secret updates; `9301196d` is the current version. |

**Merged but not live (as of 2026-12-04, `main` at `d09857a`):** PR #50’s Worker changes (`b8658fc`, `0112834`: roster display names in mailboxes and shared-announcement recipients) are on `main` but not deployed; the live bundle differs from `dec0a91` in those files. The audit-remediation Worker changes (HTTPS guard, submission pause, invitation reissue with migration `0006`, email safeguards) were landed on `main` by PR #56 and are also undeployed. Pages deployed from `d09857a` on 2026-12-04 (build and deploy jobs succeeded; read-only checks showed the site, GL27 data with no public picks, the open API with the 2026-12-09T05:00Z cutoff, and hidden predictions all unchanged). Release each one with a tag as described in the runbook.

## Lifecycle and decisions

| When (UTC) | Competition | Change | Approved by | Reason | Recovery bookmark | Verified |
| --- | --- | --- | --- | --- | --- | --- |
| 2026-12-02 | GL27 | activated `open`, cutoff `2026-12-09T05:00:00.000Z`, `reveals_at` null | Jack | GL27 native intake ([activation runbook](production-activation-runbook.md)) | recorded at activation | public API metadata |
