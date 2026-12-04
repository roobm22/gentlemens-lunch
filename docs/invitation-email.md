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

The temporary verification access and invitation-sending credentials were removed after the single live test was delivered. Google Forms continues to collect official GL27 responses.

## Future production operator use

The Worker uses manual redirect handling for the Resend request. A redirect response is a permanent failure, so the Worker can never forward the API key to a redirect target. [Cloudflare redirect compatibility](https://developers.cloudflare.com/workers/configuration/compatibility-flags/#fetch-redirect-error-mode)

Follow the [production activation runbook](production-activation-runbook.md), including explicit approval, verified HTTPS frontend/API and the private roster. GL27 accepts picks through **Tuesday, December 8, 2026 at 11:59 p.m. Eastern**. The exclusive cutoff is `2026-12-09T05:00:00.000Z`. Verify the live intake uses that instant before enabling invitations. The operator reads D1’s actual competition window and blocks sends at the previously checked-in December 4 cutoff.

After authorization, store `RESEND_API_KEY`, `INVITATION_TOKEN_SECRET`, and `INVITATION_OPERATOR_TOKEN` as Cloudflare Worker secrets. Use distinct cryptographically random 32-byte base64url secrets for token derivation and operator access. Protect the invitation-token secret with the same controls as the private database, and restrict Resend dashboard access because the provider processes the email body. Apply the delivery-ledger migration under the approved recovery plan. Set `INVITATION_EMAIL_ENABLED=true` only in authorized production, after verifying domain settings and the proposed `https://api.molinagentlemen.us` API origin. Keep that flag absent for staging, reviews and local work. The operator works from any authorized computer with network access, Node and the owner-only operator key file at `~/.config/gentlemens-lunch/invitation-operator.key`.

```sh
npm run invitations:operator -- preview --competition GL27 --player CONTESTANT_ID
npm run invitations:operator -- send --competition GL27 --player CONTESTANT_ID --confirm
npm run invitations:operator -- revoke --competition GL27 --player CONTESTANT_ID --confirm
```

Preview first. The preview contains an inert example link and the current D1 cutoff. Review the HTML before confirming an individual send. The operator accepts only authenticated HTTPS CLI writes and excludes the recipient address and live token from its responses. The same payload and provider idempotency key are retained on retries. The durable ledger allows one invitation delivery per contestant and season, independent of the [provider’s 24-hour deduplication window](https://resend.com/docs/dashboard/emails/idempotency-keys). After 22 hours without a receipt, or if the payload changes before receipt, reconcile in Resend before any manual follow-up. For a hard rejection such as HTTP 403, correct the provider setup and retry the same approval within the safe window. If the recipient or message must change, confirm in Resend that no request was accepted or remains in flight. With explicit authorization and a recovery point, revoke the old invitation, record the evidence, and have the Cloudflare operator remove only that unaccepted delivery claim. Keep the revoked invitation; a new preview and approval will create a new invitation ID and a different token. If acceptance remains uncertain, keep the claim in place and resolve the case with the maintainer. Preserve delivery records across restore; check Resend for later sends before re-enabling mail after recovery.

The invitation `To` uses the current competition roster’s `displayName` and the existing verified address. The approval covers the formatted mailbox, and the delivery digest covers the exact provider request. Generate a fresh preview for approvals created before recipient names were added. If a previous attempt used a bare address and has no recorded provider receipt, use the reconciliation procedure above. The operator blocks a retry with changed request bytes.

## Group announcements

Use the same payload builder for a separately approved group announcement. In a private operator script, prepare `approvedRecipients` from the current competition roster. Include active, opted-in recipients approved for the announcement, pairing each roster `displayName` with that person’s verified `email`. Prepare the reviewed `subject`, `text` and `html` as `announcement`. Keep the roster and resulting payloads in the private operator environment.

```js
// Import path shown relative to the repository root.
import { buildResendPayload } from "./worker/src/invitation-email.mjs";

const payloads = approvedRecipients.map((recipient) => buildResendPayload(announcement, recipient));
```

This prepares one Resend request body per recipient, each with a single named `To` mailbox. Review the recipient list and payloads privately. With the authorized Resend API client, submit each approved payload as a separate `POST /emails` request with its own idempotency key. Keep the same request and key for a retry, and reconcile uncertain acceptance in Resend first. Use a common announcement without personal invitation links. [Resend send API](https://resend.com/docs/api-reference/emails/send-email)
