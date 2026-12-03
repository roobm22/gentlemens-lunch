# Production Activation Runbook & Google Forms Transition Plan

This runbook documents the exact pre-cutover checks, maintainer authorizations, deployment steps, verification gates, rollback controls, and Google Forms transition plan (`#15`, `#21`, `#22`, `#33`, `#2`) before enabling live native website submissions for Gentlemen’s Lunch (`GL27`).

> [!IMPORTANT]
> **Live production status (Dec 2, 2026):** Maintainer authorized fresh production activation for `GL27`. Migrations `0001`–`0005`, the reconciled `GL16`–`GL26` historical archive, and the private 9-contestant `GL27` roster (`exclusive_cutoff_at: 2026-12-09T05:00:00.000Z`, `lifecycle_state: open`, `reveals_at: null`) are live in `gentlemens-lunch-production`. The production Worker is deployed to custom domain `api.molinagentlemen.us` (`workers_dev: false`, `preview_urls: false`), and `site/config.js` points to `https://api.molinagentlemen.us`. **No invitation emails have been sent yet** pending separate maintainer go-ahead. Close the legacy GL27 Google Form so only the native website accepts submissions.

---

## 1. Prerequisites & Explicit Maintainer Authorizations

Confirm each item below with both maintainers (`Robert` and `Jack`) before modifying `gentlemens-lunch-production` or routing public traffic:

1. **Cloudflare Zone Custody & HTTPS Enforcement (`#21`, `#22`):**
   - `gentlemens-lunch-production` D1 (`dc30a1d0-0fc1-4b2d-a914-f42ad972600d`) and `gentlemens-lunch-staging` (`17d7d2ac-6d90-4466-af3a-a522494f3b5f`) live under Jack’s Cloudflare account (`jackheaps98`).
   - `molinagentlemen.us` delegates DNS to Cloudflare nameservers (`bingo.ns.cloudflare.com`, `kyrie.ns.cloudflare.com`) and currently has no `api.molinagentlemen.us` record (`NXDOMAIN`), while GitHub Pages settings report `https_enforced: false` behind Cloudflare proxying.
   - Jack authorized the `www` certificate repair. The existing `www` CNAME to `roobm22.github.io` is proxied, and the Cloudflare Single Redirect for the exact `www.molinagentlemen.us` hostname returns `302` to `https://molinagentlemen.us`, preserving the path and query. The HTTPS redirect and final `200` were verified with certificate validation. The other DNS records were verified against the pre-change list.
   - The apex works over HTTPS through Cloudflare in `Full` mode. Direct connections to the GitHub Pages origin fail hostname verification, and Pages reports no certificate for the custom domain. Verify a valid GitHub Pages origin certificate before switching to `Full (strict)` or enabling Pages HTTPS enforcement. The Worker custom domain and production API remain separate deployment steps. [GitHub Pages certificate troubleshooting](https://docs.github.com/en/pages/getting-started-with-github-pages/securing-your-github-pages-site-with-https#troubleshooting-certificate-provisioning-certificate-not-yet-created-error)
2. **GL27 Submission Cutoff (`#2`):**
   - Jack approved the end of Tuesday, December 8, 2026 Eastern. [`seasons/GL27/season.json`](../seasons/GL27/season.json) stores the exclusive instant `2026-12-09T00:00:00-05:00` (`2026-12-09T05:00:00.000Z`).
   - [Align the existing live Google Form’s description and trigger](maintainer-notes.md#2027-launch-readiness-checklist) and verify its response destination. Check the exact D1 cutoff once the authorized roster import runs. Confirm any earlier question cutoffs and the separate reveal decision before publishing predictions.
3. **Private Contestant Roster Verification (`#3`):**
   - Verify `~/.config/gentlemens-lunch/gl27-roster.private.json` (`chmod 600`, outside Git) contains all **9** approved contestants (8 returning `GL16`–`GL26` players plus `mike` with `"returningFromHistory": false`) and verified private email addresses.
4. **Authoritative Intake Policy (`#33`):**
   - Confirm whether GL27 launches natively or transitions existing Google Form responses into D1. **Never operate Google Forms and the native website simultaneously as live authoritative intake systems.**
5. **Maintainer approval and staging rehearsal:**
   - Robert waived an additional independent review of PR #40. The staging recovery rehearsal verified an encrypted export restored to a disposable database, including migrations, prediction history and the audit checkpoint. Capture fresh Time Travel bookmarks before an approved production migration and verify recovery in the authorized environment.

---

## 2. Post-Merge Phase 4 Workflow Verification on `main`

During Phase 5 preflight, manual dispatches on `main` revealed that `monthly-public-backup.yml` and `weekly-standings-snapshot.yml` shadowed GitHub Actions’ reserved `GITHUB_REF_NAME` env var (`main` != `refs/heads/main`), causing manual runs to force `--dry-run`. This PR replaces `GITHUB_REF_NAME` checks with `WORKFLOW_REF` and sets explicit `America/New_York` manual capture behavior.

Immediately after this PR merges to `main`:

1. Manually dispatch **Monthly Public Competition Backup** (`dry_run: false`) on `main` and verify commit creation in `archive/monthly-backups/YYYY/MM/`, `archive/final-snapshots/`, and `archive/backup-health.json` with zero changes outside `archive/`.
2. Manually dispatch **Weekly Standings Snapshot** (`season: GL27`, `dry_run: false`) on `main` and verify a new manual-provenance file in `archive/weekly-snapshots/GL27/` using today’s `America/New_York` date.
3. Confirm `refresh-and-deploy.yml` was not triggered spuriously.

---

## 3. Production D1 & Worker Activation Steps

Perform these commands from `worker/` only after Section 1 authorizations are recorded:

### Step A — Confirm empty state & record initial Time Travel bookmark
```sh
cd worker
npx wrangler d1 migrations list gentlemens-lunch-production --remote --env production
npx wrangler d1 time-travel info gentlemens-lunch-production --env production
# Record BOOKMARK_PRE_MIGRATION securely in operator notes (outside Git)
```

### Step B — Apply the approved D1 schema migrations

Review the migration list for the approved release before applying it. Phase 5 includes `0004_participant_invitations.sql`. A release that includes Phase 5.7 also includes `0005_invitation_delivery.sql`.

```sh
CI=1 npx wrangler d1 migrations apply gentlemens-lunch-production --remote --env production
npx wrangler d1 migrations list gentlemens-lunch-production --remote --env production
```

### Step C — Import immutable historical archive (`GL16`–`GL26`)
```sh
npm run migrate:history -- --target production --preview
npm run migrate:history -- \
  --target production \
  --apply --reconcile \
  --confirm-production \
  --time-travel-bookmark "$BOOKMARK_PRE_MIGRATION"
```
Confirm `reconciled: true` for 1 founding season (`GL16`) and 10 full historical seasons (`GL17`–`GL26`).

### Step D — Dry-run & import private 9-contestant GL27 roster
```sh
npx wrangler d1 time-travel info gentlemens-lunch-production --env production
# Update BOOKMARK_PRE_ROSTER

npm run import:roster -- \
  --file ~/.config/gentlemens-lunch/gl27-roster.private.json \
  --target production \
  --season-source GL27 \
  --verify-history \
  --ensure-competition \
  --dry-run

npm run import:roster -- \
  --file ~/.config/gentlemens-lunch/gl27-roster.private.json \
  --target production \
  --season-source GL27 \
  --verify-history \
  --ensure-competition \
  --apply \
  --confirm-production \
  --time-travel-bookmark "$BOOKMARK_PRE_ROSTER"
```
Verify stdout reports `totalContestants: 9`, all 9 `hasEmail: true` (zero email strings printed), `questionsPlanned: 23`, and exact approved cutoff instant.

### Step E — Route & deploy production Worker (`api.molinagentlemen.us`)
In a separate approved go-live PR:
1. Bind Custom Domain `api.molinagentlemen.us` to `env.production` in `worker/wrangler.jsonc` (keeping `workers_dev: false`, `preview_urls: false`, and `ALLOWED_ORIGINS="https://molinagentlemen.us,https://www.molinagentlemen.us"`).
2. Deploy with `cd worker && npx wrangler deploy --env production`.
3. Verify endpoints before touching the website:
   - `GET https://api.molinagentlemen.us/health` -> `200`, `adminApiEnabled: false`
   - `GET https://api.molinagentlemen.us/api/competitions/GL27` -> `200`, 9 roster names, 23 questions, **zero** email addresses
   - `GET https://api.molinagentlemen.us/api/competitions/GL27/predictions` -> `403 PREDICTIONS_HIDDEN`
   - `POST https://api.molinagentlemen.us/api/admin/test` -> `403 ADMIN_API_DISABLED`
   - Preflight `OPTIONS` from `https://molinagentlemen.us` returns `Access-Control-Allow-Origin: https://molinagentlemen.us`; disallowed origins do not.

### Step F — Open submissions window & activate `site/config.js`
1. Transition `GL27` `lifecycle_state` to `'open'` with approved `opens_at`, `exclusive_cutoff_at`, and `reveals_at` UTC millisecond timestamps.
2. In the activation PR, update [`site/config.js`](../site/config.js):
   ```js
   window.GL_CONFIG = {
     apiBaseUrl: "https://api.molinagentlemen.us",
     nativeSubmissionSeasons: ["GL27"],
   };
   ```

---

## 4. Safe Google Forms Transition Plan (`#33`)

Gentlemen’s Lunch must **never** accept live GL27 picks on both Google Forms and the website concurrently. Choose exactly one path:

### Path A — Cutover from Google Forms to Native Website (with or without prior responses)
1. **Pause Form intake:** Temporarily turn off “Accepting responses” on the GL27 Google Form so no contestant writes while exporting.
2. **Export responses outside Git:** If there are GL27 responses, open the Form’s **Responses** tab and choose **More → Download responses (.csv)**. If the download is a ZIP file, extract the CSV. Save it outside the checkout (`chmod 600 ~/.config/gentlemens-lunch/gl27-responses.private.csv`). [Google Forms response export](https://support.google.com/docs/answer/139706)
3. **Dry-run CSV import:**
   ```sh
   cd worker
   npm run import:forms-csv -- \
     --csv ~/.config/gentlemens-lunch/gl27-responses.private.csv \
     --competition GL27 \
     --form-map ../forms/GL27/form_map.json \
     --tz America/New_York \
     --target production
   ```
   Confirm that the imported timestamps match the Form. The direct export includes its time offset. `--tz` applies to older `M/D/YYYY` timestamps without an offset. Review contestant counts, latest-response resolution, and missing questions. Confirm no email addresses appear in the output.
4. **Apply audited import to production D1:** Capture a fresh Time Travel bookmark and run with `--apply --confirm-production --time-travel-bookmark "$BOOKMARK"`. Each imported pick enters `prediction_versions` (`identity_assurance = 'historical_import'`) and `audit_events` cleanly, preserving pre-deadline revision capability through the native website.
5. **Permanently close the Google Form:** Update the Form closed message to direct contestants to `https://molinagentlemen.us/#picks/GL27`, retain the original CSV privately, open D1 (`lifecycle_state = 'open'`), and merge the `site/config.js` activation.

### Path B — Defer Native Cutover (Google Forms Fallback)
If maintainers decide to keep Google Forms authoritative for GL27:
- Leave [`site/config.js`](../site/config.js) at `apiBaseUrl: null` and keep `gentlemens-lunch-production` empty or unrouted.
- GitHub Pages serves `GL17`–`GL26` history and the `GL27` preview. Phase 4 backups and snapshots retain the canonical history, including GL16.

---

## 5. Post-Activation Verification Checklist

- [ ] Load `https://molinagentlemen.us/#picks/GL27` on both desktop and mobile (`~390px`); confirm zero console errors and zero horizontal overflow.
- [ ] Select a contestant name and verify **zero** network requests to `GET /api/competitions/GL27/predictions` and **zero** previously submitted picks appear.
- [ ] Verify all 9 roster names and all 23 GL27 questions (`Winner/Runner-Up`, `Exact`, `Closest`, `Mag 7 Ranking`, `Fed rate`, `MLB date`) display cleanly.
- [ ] Confirm `GET https://api.molinagentlemen.us/api/competitions/GL27/predictions` returns `403 PREDICTIONS_HIDDEN`.
- [ ] After deadline closes (`serverTimestamp >= exclusiveCutoffAt`), transition `lifecycle_state = 'locked'`, verify writes return `409`, then only on authorized reveal set `lifecycle_state = 'revealed'` and verify `export-scoring-input.mjs` + `scripts/d1_scoring_bridge.py` generate identical `glcore.py` standings for `site/data/GL27.json` and Phase 4 backups.

---

## 6. Instant Rollback & Recovery Procedure

1. **Immediate website submission disable:** Revert `apiBaseUrl` in [`site/config.js`](../site/config.js) back to `null` (reverts GitHub Pages to read-only static preview with no D1 loss).
2. **Freeze D1 mutations:** Run `UPDATE competitions SET lifecycle_state = 'locked' WHERE id = 'GL27';` against production D1 to reject all writes while investigating.
3. **Database point-in-time recovery (Cloudflare Free 7-day window):**
   ```sh
   npx wrangler d1 time-travel restore gentlemens-lunch-production --bookmark="<PRE_CHANGE_BOOKMARK>" --env production
   ```
4. **Public archive verification:** Run `python3 scripts/monthly_backup.py --verify`, `python3 scripts/weekly_snapshot.py --verify`, and `python3 scripts/final_snapshot.py --verify` to confirm public repository archives match official champions (`GL16`–`GL26`).

## Private invitation delivery

Complete the [invitation email operations](invitation-email.md) checks and obtain explicit authorization before activating Resend. Native submissions, Google Forms cutover and invitation delivery have separate approvals.
