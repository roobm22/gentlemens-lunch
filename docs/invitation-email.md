# Private invitation email operations

Phase 5.7 uses Resend Free for one transactional email type, sent as **Gentlemen’s Lunch <commissioner@molinagentlemen.us>**. The reviewed HTML and plain text use the same template for the local preview and Worker. The Worker uses Resend’s HTTPS API with a sending-only key. The sending address is unmonitored and uses no personal Reply-To. The Google Form and public site configuration remain in effect.

## Domain setup and approval

The sending domain was verified in Resend on December 2, 2026, with receiving and open and click tracking disabled. Resend delivered one approved local test. Robert’s independent reviewer workflow uses a separate credential and recipient file. [Reviewer guide](../REVIEW_GUIDE.md#d-simulated-and-real-invitation-email)

1. For an authorized operator setting up access, sign in to the existing Resend team via its dashboard, authorized CLI or OAuth integration. Keep sign-in and API keys out of chat. See [Resend setup](https://resend.com/setup.md).
2. Confirm the Free account and inspect its domains first. Use `molinagentlemen.us` for sending, with receiving off. For a new domain, the default `send` return path and US East region are suitable if the record inventory agrees. Keep open and click tracking off. If the domain is already registered, inspect its configuration and any other senders before changing shared settings.
3. Collect the provider-generated DKIM and return-path records and compare them against the authoritative zone. On Dec 2, 2026, the zone delegated to Cloudflare (`bingo.ns.cloudflare.com` and `kyrie.ns.cloudflare.com`); `www` was a CNAME to `roobm22.github.io`. The root returned no published MX or SPF TXT answer. The standard `send`, `resend._domainkey`, and `_dmarc` names had no records in the DNS lookup. Recheck immediately before changes, as these observations can drift.
4. Obtain approval for the exact Cloudflare record names, values, and priorities. Expect DKIM under `_domainkey` and SPF plus bounce-handling MX at the return path, using only the account-generated values. Keep root MX, web routes, and unrelated records as configured. If DMARC still has no record and the owner confirms the sending inventory, propose TXT `_dmarc.molinagentlemen.us` with `v=DMARC1; p=none` as a first policy to avoid interrupting other mail. Choose a reporting address later only if the owner wants and can monitor one. Preserve any existing policy found during the recheck.
5. Verify the domain in Resend and confirm SPF, DKIM and tracking settings. Keep DNS-only records unproxied where applicable. Create a **Sending access** key restricted to `molinagentlemen.us`. Use a separate key for each authorized environment. [Cloudflare DNS guide](https://resend.com/docs/guides/dns/cloudflare) · [API keys](https://resend.com/docs/dashboard/api-keys/introduction) · [Tracking](https://resend.com/docs/dashboard/domains/tracking)

## Preview and one local test

Robert’s simulated and separately approved real-email instructions are in [the reviewer guide](../REVIEW_GUIDE.md#d-simulated-and-real-invitation-email). The following procedure is for Jack’s maintainer environment.

For a real test, wait for verified DNS, tracking disabled, and Jack’s explicit approval of the generated preview. Keep the test key in the owner-only `~/.config/gentlemens-lunch/resend-invitations.key` (mode 600), and use the existing owner-only `gl27-roster.private.json` for Jack’s address. Keep the protected roster out of the app and test database. From the repository root:

```sh
npm run dev:local-phone
# In another terminal
npm run local-phone:invite -- --player jack
# Open the printed HTML preview and confirm it opens the synthetic LAN ballot.
# After explicit send approval, replace INVITATION_ID with the printed ID.
npm run local-phone:invite -- --player jack --send-test --id INVITATION_ID --confirm
```

The command checks the approved preview against the running local service, cutoff and stored invitation digest. It records the attempt before contacting Resend and returns only a provider ID. Check that ID in the Resend dashboard for acceptance and delivery, then confirm inbox receipt and open the link on the same Wi-Fi. An uncertain result requires checking Resend before taking any further action.

The maintainer’s test addresses the message using Jack’s protected roster `displayName` and verified address. The independent review copy uses the synthetic contestant’s display name and the reviewer’s separately confirmed address.

## Isolated online iPhone test

The approved test uses `https://acceptance.molinagentlemen.us`, a dedicated Cloudflare Worker, and a separate D1 database. Open **Make Your Picks** from the invitation in Safari. If Cloudflare Access asks for a login code, sign in with the recipient address and reopen the original button if Safari lands on the home page. Submit test picks, reopen the original invitation, and revise a pick. The test records stay in the isolated database. The test route works over cellular data.

The temporary verification access and invitation-sending credentials were removed after the single live test was delivered. Google Forms was retired on 2026-12-04 by maintainer decision; the website is the sole submission method. Historical Form records and evidence are retained outside the repo and were not reconciled into D1.

## Future production operator use

The Worker uses manual redirect handling for the Resend request. A redirect response is a permanent failure, so the Worker can never forward the API key to a redirect target. [Cloudflare redirect compatibility](https://developers.cloudflare.com/workers/configuration/compatibility-flags/#fetch-redirect-error-mode)

Follow the [production activation runbook](production-activation-runbook.md), including explicit approval, verified HTTPS frontend/API and the private roster. GL27 accepts picks through **Tuesday, December 8, 2026 at 11:59 p.m. Eastern**. The exclusive cutoff is `2026-12-09T05:00:00.000Z`. Verify the live intake uses that instant before enabling invitations. The operator reads D1’s actual competition window and blocks sends at the previously checked-in December 4 cutoff.

After authorization, store `RESEND_API_KEY`, `INVITATION_TOKEN_SECRET`, and `INVITATION_OPERATOR_TOKEN` as Cloudflare Worker secrets. Use distinct cryptographically random 32-byte base64url secrets for token derivation and operator access. Protect the invitation-token secret with the same controls as the private database, and restrict Resend dashboard access because the provider processes the email body. Apply the delivery-ledger migration under the approved recovery plan. Set `INVITATION_EMAIL_ENABLED=true` only in authorized production, after verifying domain settings and the proposed `https://api.molinagentlemen.us` API origin. Keep that flag absent for staging, reviews and local work. The operator works from any authorized computer with network access, Node and the owner-only operator key file at `~/.config/gentlemens-lunch/invitation-operator.key`.

```sh
npm run invitations:operator -- preview --competition GL27 --player CONTESTANT_ID
npm run invitations:operator -- send --competition GL27 --player CONTESTANT_ID --confirm
npm run invitations:operator -- revoke --competition GL27 --player CONTESTANT_ID --confirm
```

Preview first. The preview contains an inert example link and the current D1 cutoff. Review the HTML before confirming an individual send. The operator accepts only authenticated HTTPS CLI writes and excludes the recipient address and live token from its responses. The same payload and provider idempotency key are retained on retries. The durable ledger allows one first invitation delivery per contestant and season, independent of the [provider’s 24-hour deduplication window](https://resend.com/docs/dashboard/emails/idempotency-keys). After 22 hours without a receipt, or if the payload changes before receipt, reconcile in Resend before any manual follow-up. For a hard rejection such as HTTP 403, correct the provider setup and retry the same approval within the safe window. If the recipient or message must change, confirm in Resend that no request was accepted or remains in flight. With explicit authorization and a recovery point, revoke the old invitation, record the evidence, and have the Cloudflare operator remove only that unaccepted delivery claim. Keep the revoked invitation; a new preview and approval will create a new invitation ID and a different token. If acceptance remains uncertain, keep the claim in place and resolve the case with the maintainer. Preserve delivery records across restore; check Resend for later sends before re-enabling mail after recovery.

The invitation `To` uses the current competition roster’s `displayName` and the existing verified address. The approval covers the formatted mailbox, and the delivery digest covers the exact provider request. Generate a fresh preview for approvals created before recipient names were added. If a previous attempt used a bare address and has no recorded provider receipt, use the reconciliation procedure above. The operator blocks a retry with changed request bytes.

## Reissue a lost or disclosed invitation

Since 2026-12-04 the private link is the **only** way to save, revise or withdraw picks: there is no name-selection fallback, and a contestant without a working link sees a message to open their invitation email or contact the commissioner. A reissue is therefore the recovery path for a lost or exposed link. Use it when a contestant lost an accepted invitation or its link was disclosed to someone else, and only with explicit maintainer authorization for that contestant. A reissue sends a new invitation with a new invitation ID and token and revokes the one it replaces. A contestant who never received a first invitation, or whose first send has no receipt, needs `send` or the Resend reconciliation below, not a reissue.

A reissue needs migration `0006_invitation_reissue.sql`. **Apply `0006` to production before the Worker release that enforces mandatory links**, with separate maintainer approval and a recovery point. The exact commands, including the Time Travel bookmark, are in [Enforce mandatory invitation links](operations-runbook.md#enforce-mandatory-invitation-links). Until `0006` is applied, preview, send and revoke keep working and reissue returns HTTP 503, which would leave a contestant who lost their link unable to submit.

```sh
# If the link was disclosed, revoke it at once; the reissue can follow later.
npm run invitations:operator -- revoke --competition GL27 --player CONTESTANT_ID --confirm
# Fresh preview: prints the current invitation and the ID a reissue may replace.
npm run invitations:operator -- preview --competition GL27 --player CONTESTANT_ID
npm run invitations:operator -- reissue --competition GL27 --player CONTESTANT_ID \
  --replaces CURRENT_INVITATION_ID --reason "Contestant reported a forwarded link" --confirm
```

- **Reminder wording.** Add `--reminder` to the preview (`preview --competition GL27 --player CONTESTANT_ID --reminder`) to preview the reissue with reminder wording: subject “Gentlemen’s Lunch — Reminder: submit your <year> picks”, a reminder to submit using the link, a note that saved picks are still there, and that the new link replaces the earlier one. The reissue then sends whichever wording was previewed; the approval and any retry are bound to it. The reminder wording is only for a reissue, so a first `send` always uses the standard invitation. Using a reissue as a deadline reminder needs explicit maintainer authorization, like any reissue, and uses one of the contestant’s three reissues.
- `--replaces` must name the current invitation shown by that preview, and the reissue must use the approval from it. A stale ID, an older approval or a send approval is refused, so two operators cannot both replace the same invitation.
- The reason is stored privately in D1 with the reissue record. Keep it to one line of 4–280 characters, with no addresses or private evidence.
- The current invitation must have a Resend receipt. Without one, reconcile it first as described above. At most three reissues are allowed per contestant and competition. Reissue stops at the submission cutoff.
- Retrying the same command returns the same receipt; a retry without a receipt resends the same request with key `invitation/NEW_INVITATION_ID` inside the 22-hour safe window. A later `send` returns the current receipt and never resends a replaced invitation. `revoke` revokes the current (newest) invitation.
- Each invitation expires at the submission cutoff, so a link used after the cutoff reports an expired invitation (`401`) rather than a passed deadline (`409`).

Verify that the command printed the email ID and new invitation ID, that Resend shows the email as delivered, and that the contestant confirms the new link opens their ballot. If they still have the old link, it now reports an invalid invitation. The old invitation and its delivery record stay in D1; only their revocation time is set. Reissue records cannot be edited or deleted. A reissue that stays without a receipt past the safe window blocks further reissues for that contestant; resolve it with the maintainer after checking Resend.

## Group announcements

For a shared announcement, prepare the approved list from active, opted-in contestants in the protected roster. Pair each current `displayName` with the verified `email`. Use the reviewed announcement text and public website link. Keep the two message types separate: a private invitation link goes only in its one-person invitation, and a shared announcement contains only the approved shared `To` list and no invitation link.

`buildAnnouncementPayload` enforces both rules against the parsed protected roster. Every recipient must be an active contestant with `emailOptIn: true` in the roster for the named competition, use that roster `displayName`, and appear once. It refuses unknown, opted-out, inactive, duplicate or renamed recipients, and a roster for a different competition. It also refuses a subject, text or HTML body that contains an `#invite/` link (including URL- or HTML-encoded forms), the `X-GL-Invitation` header name, or a mixed-case 43-character value shaped like an invitation token. Errors identify recipients by position, not address. `listApprovedAnnouncementRecipients(roster, competitionId)` returns every eligible recipient. One-person invitations keep using `buildResendPayload` and are unchanged.

Every recipient sees the whole `To` list, so each named contestant’s address is disclosed to the other recipients. Approve the list on that basis. The sender is unmonitored: **Reply** goes only to that address and reaches nobody, while **Reply All** goes to every other contestant on the list. State this when the wording and recipients are approved.

```js
// Import path relative to the repository root. `roster` is the parsed protected roster JSON.
import { buildAnnouncementPayload } from "./worker/src/invitation-email.mjs";

const payload = buildAnnouncementPayload(announcement, approvedRecipients, { roster, competitionId: "GL27" });
```

Before dispatch, record the following privately, outside Git and generated files:

- A stable, unique announcement key, such as `announcement/GL27/<name>`. Use it as the Resend `Idempotency-Key` and never reuse it for a different announcement.
- The exact approved payload bytes, the approved recipient list and the payload’s SHA-256 fingerprint.
- The attempt time, written before the request leaves.

Send once through the authorized Resend client, such as the existing `sendResendInvitation({ apiKey, payload, idempotencyKey })`. Record the returned provider ID as the receipt. Once a receipt is recorded, the announcement is sent; do not retry it. If the outcome is ambiguous, such as a timeout, network failure or server error without a receipt, reconcile privately in the Resend dashboard before any other action. Retry only if Resend shows no accepted email, within Resend’s 24-hour deduplication window, using the recorded payload bytes and the same key. Use the 22-hour margin from the recorded attempt time, as for invitations. After that margin, the key may no longer prevent a duplicate. Do not retry blindly; confirm in Resend that no request was accepted or remains in flight, and resolve the case with the maintainer before any new approval. [Resend send API](https://resend.com/docs/api-reference/emails/send-email) · [Idempotency keys](https://resend.com/docs/dashboard/emails/idempotency-keys)
