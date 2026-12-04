# Production Activation Runbook & Google Forms Transition Plan

> [!NOTE]
> **Historical record (December 2026 activation).** For current procedures, see the [operations runbook](operations-runbook.md). This page records how GL27 was activated.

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

Gentlemen’s Lunch must **never** accept live GL27 picks on both Google Forms and the website concurrently. Native website submissions are live, so the legacy Form must stay closed.

> [!WARNING]
> **The Forms CSV import is on hold.** Do not run `import:forms-csv` against production until both maintainers authorize it in writing, the Form owner has completed the checks below, and a dry run reports no conflicts. The maintainers and their tools have no access to the Google account that owns the legacy Form. Only the Form owner can confirm its state, and nothing in this repository has verified it.

### 4.1 Form owner: confirm the legacy Form is closed and count its responses

These steps reveal no answers. Do not open the **Summary**, **Question** or **Individual** response views, the linked Sheet, or a CSV download for this check. Google’s menu labels change from time to time. If a label differs, stop and describe what you see instead of guessing.

1. **Responder view.** In a private or incognito browser window that is signed out of Google, open the GL27 responder link that was sent to contestants. A closed Form shows a message that it is no longer accepting responses. Take a screenshot of that message only. If the question page appears, the Form is still open: stop and tell the maintainers.
2. **Response count (editor).** Signed in as the owner, open the GL27 Form in the editor at [forms.google.com](https://forms.google.com). Stay on the **Questions** tab and read the number shown in the **Responses** tab label (for example “Responses 3”). Do not click the tab. Record the number and the time you read it.
3. **Optional script check.** In the Form’s original Apps Script project (the one that installed `closeForm`), add and run this temporary function, read the log, then delete the function. It prints a true/false flag and a count, never answers.

   ```js
   function gl27LegacyFormStatus() {
     const form = FormApp.openById(FORM_ID);
     Logger.log(JSON.stringify({
       acceptingResponses: form.isAcceptingResponses(),
       responseCount: form.getResponses().length,
     }));
   }
   ```

   `acceptingResponses` must be `false`. If it is `true`, close the Form with the existing `closeForm` handler (or turn off accepting responses in the editor) only after the maintainers approve, then repeat step 1.
4. **Report privately** to both maintainers: the closed-message screenshot, the response count, the time of each check, and whether any trigger or editor changes were made. Keep this report out of Git and public PRs.

If the count is zero, there is nothing to import. Keep the Form closed and leave the hold in place.

### 4.2 If maintainers authorize an import

1. **Export responses outside Git.** The Form owner downloads the responses (**More → Download responses (.csv)**) and saves the CSV outside the checkout with `chmod 600`. The importer refuses a CSV inside the repository. [Google Forms response export](https://support.google.com/docs/answer/139706)
2. **Dry run (no `--apply`):**
   ```sh
   cd worker
   npm run import:forms-csv -- \
     --csv ~/.config/gentlemens-lunch/gl27-responses.private.csv \
     --competition GL27 \
     --form-map ../forms/GL27/form_map.json \
     --tz America/New_York \
     --target production
   ```
   Neither the report nor any error message prints an answer, a contestant name as typed, or another raw CSV cell. A refused value is identified by CSV row, question ID and an error code (for example `CSV row 4, question 'scotus': ANSWER_NOT_A_CHOICE`), so open the CSV privately to see it. A batch the database refuses is reported by its guard code (`APPLY_FAILED (COMPETITION_NOT_OPEN)`), never by its SQL. Confirm `csvRowsProcessed` matches the owner’s count, and review the per-contestant timestamps, `duplicateRowsCollapsed` and `skippedPostCutoffCount`.
3. **Stop on any refusal.** The importer exits without writing anything when:
   - the competition’s audit chain does not verify (`AUDIT_CHAIN_INCONSISTENT`), for example an audit event left without its prediction version by an interrupted earlier apply. Repair the chain with the maintainers first; the importer never builds on it;
   - a name matches more than one roster entry (`CONTESTANT_AMBIGUOUS`), or matches none (`CONTESTANT_UNKNOWN`);
   - a timestamp cannot be parsed or is an impossible date or time (`TIMESTAMP_INVALID`, `TIMESTAMP_UNSUPPORTED`), or is a wall time without an offset that a daylight-saving change skipped or repeated in the `--tz` zone (`TIMESTAMP_SKIPPED_BY_DST`, `TIMESTAMP_AMBIGUOUS_DST`). This applies to ISO timestamps too: `2026-12-09T00:15:00` is read as `--tz` time whatever the computer’s zone, and one with `Z` or an offset is exact;
   - an answer is missing, is not one of the question’s choices, or is not a valid number, date or ranking (`ANSWER_*`, `RANKING_*`);
   - one contestant has two different responses with the same timestamp;
   - any slot already has a website prediction (`native_prediction_exists`) or an imported Forms response at least as new as the CSV row (`older_than_imported_forms_response`). Every accepted Forms response counts, including one that repeated the answer already held, so an older or stale export can never replace a later response. It reports every conflicting contestant, question and timestamp as `FORMS_IMPORT_CONFLICT` and exits with status 2. A website answer identical to the Forms answer is skipped, not a conflict.

   The importer never chooses between a Forms answer and a website answer. Reconcile each conflict with the contestant and both maintainers, and record the decision privately.
4. **Apply.** Capture a fresh Time Travel bookmark and rerun with `--apply --operator <your-id> --confirm-production --time-travel-bookmark "$BOOKMARK"`. Each imported answer becomes a new prediction version and audit event that:
   - keeps the original Forms submission time as its version time;
   - records `identity_assurance = 'historical_import'` (not `self_selected`) and `reason = 'google_forms_import'`. The schema requires the contestant as the actor of a submit or revise;
   - stores `evidence_ref` as `google_forms_csv;sha256=<CSV hash>;row=<n>;forms_submitted_at=<time>;imported_at=<time>;operator=<id>`, with the import time also on the idempotency receipt.

   Existing versions are never changed. A later Forms response for an imported slot adds a revision, so the earlier version remains in the history. When the later response repeats the same answer, the revision keeps the answer and records the newer Forms time (`reconfirmedCount`), which is what lets the importer refuse an older export afterwards.
5. **Re-running is safe.** Importing the same CSV, or any earlier export already imported, again writes nothing (`alreadyImportedSkipped`), even after a contestant has since revised the answer on the website. Versions written by the earlier importer, before this change, look like website predictions and are reported as conflicts rather than overwritten.

### Path B — Google Forms fallback

If maintainers ever make Google Forms authoritative again instead of the website, first revert [`site/config.js`](../site/config.js) to `apiBaseUrl: null` and lock GL27 in D1 (Section 6). Never reopen the Form while the website accepts picks.

---

## 5. Post-Activation Verification Checklist

- [ ] Load `https://molinagentlemen.us/#picks/GL27` on both desktop and mobile (`~390px`); confirm zero console errors and zero horizontal overflow.
- [ ] Open the Picks tab without a link and verify it shows only the private-link message (no contestant picker). Open a contestant’s private link and verify **zero** network requests to `GET /api/competitions/GL27/predictions` and **zero** previously submitted picks appear.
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
