# Operations log

Append one row per production lifecycle change, Worker release or secret change, recovery and other operator decision. Use the record `lifecycle.mjs` prints. No addresses, tokens, picks or private file paths. [Runbook](operations-runbook.md)

## Releases

| When (UTC) | Worker version | Source | Git commit | Rollback target | Notes |
| --- | --- | --- | --- | --- | --- |
| 2026-12-03 04:29 | `bafa9ab2-a74f-4b6b-9e36-2727b3c6e3d6` | Upload | `744c4fa` (Worker code identical to `faf568d`) | none | First production code upload, untagged. **Verified 2026-12-04**: the live bundle matched a local `wrangler deploy --dry-run --env production` build of `744c4fa`/`faf568d` line for line. |
| 2026-12-03 04:48 | `d8e629f4…`, `bfa74f84…`, `d47a3b48…`, `9301196d-b9ce-4e25-831a-2f6e73238a39` | Secret changes | same code | previous version | Four secret updates; `9301196d` is the current version. |
| 2026-12-05 03:08 | `cdf70ad7-38b8-4a3a-a1b4-6de5bd57d139` | Upload, tag `e94b0c1` | `e94b0c1` (PR #58, includes #50, #51, #56) | `9301196d-b9ce-4e25-831a-2f6e73238a39` | Mandatory invitation links (Robert approved 2026-12-04), HTTPS guard, pause switch, reissue, email safeguards, display names. Verified: tokenless writes `401 INVITATION_REQUIRED` on all three routes, bad token `401 INVITATION_INVALID`, HTTP API GET `308`, HTTP API POST `403 HTTPS_REQUIRED`, predictions read `403`, preflight allows `X-GL-Invitation`. Counts unchanged (55 effective, 55 versions, 55 audit events, 9 active invitations, 9 deliveries). |
| 2026-12-05 03:08 | `c8feee97-82e7-4682-aad7-cb7bb3a692c9`, `42a2a36c-b184-4a43-85e4-04dc2349dbf9` | Secret changes | `e94b0c1` | `cdf70ad7…` | Pause-switch check: `SUBMISSIONS_PAUSED=true` (competition reported paused and not accepting), then `false`. Paused for under a minute; no writes were in flight (last write 2026-12-04 00:26 UTC). `42a2a36c` is the current version. |

**Live as of 2026-12-05 03:08 UTC:** all Worker changes on `main` through `e94b0c1` (PR #50, #51, #56, #58). Migration `0006` applied. **Not done:** zone-level Always Use HTTPS (the site still answers plain HTTP with `200`; the operator token has zone read only).

**Update 2026-12-05:** zone owner enabled Always Use HTTPS. Verified: `http://molinagentlemen.us` → `301` HTTPS, `http://www.` → `302` `https://molinagentlemen.us/`, `http://api.…/health` → `301` HTTPS (the edge now redirects before the Worker guard runs); certificate `CN=molinagentlemen.us` (SANs include `api.`) valid to 2027-03-03; site, `/health`, `/api/competitions`, CORS preflight and invitation resolution (`401 INVITATION_INVALID` for a bad link) respond normally. Google Forms retired by maintainer decision; no production write, pause or email.

## Lifecycle and decisions

| When (UTC) | Competition | Change | Approved by | Reason | Recovery bookmark | Verified |
| --- | --- | --- | --- | --- | --- | --- |
| 2026-12-02 | GL27 | activated `open`, cutoff `2026-12-09T05:00:00.000Z`, `reveals_at` null | Jack | GL27 native intake ([activation runbook](production-activation-runbook.md)) | recorded at activation | public API metadata |
| 2026-12-04 | GL27 | participant writes require the contestant’s own private invitation link; name selection removed (supersedes the Phase 3 decision) | Robert | anyone could submit for another contestant | n/a | live checks in Releases |
| 2026-12-04 | GL27 | Kalshi data use (Phase 6 Gate 0): maintainer confirmed the written authorization comes from Kalshi staff. It explicitly permits only hourly read-only retrieval. It states no permission to store history, publish derived expected points or projected standings, publish raw probabilities, or name Kalshi, and no attribution, retention or rate conditions | Maintainer | [Phase 6.3](phase6-data-automation-plan.md#63-kalshi-sports-probabilities-and-expected-points) is limited to provider-independent calculations with synthetic tests; storage, live retrieval wiring and publication stay disabled | n/a | maintainer confirmation; the document is kept outside Git |
| 2026-12-05 03:05 | GL27 | migration `0006_invitation_reissue.sql` applied (additive) | Jack, under Robert’s approval | lost-link recovery for mandatory invitations | `0000002e-00000000-00005138-2215738941c0d38c9393216988fe9fbf` | `migrations list` clean; schema present; counts unchanged |
