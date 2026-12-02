# Private invitation email operations

Phase 5.7 uses Resend Free for one transactional email type, sent as **Gentlemen’s Lunch <commissioner@molinagentlemen.us>**. The reviewed HTML and plain text use the same template for the local preview and Worker. The Worker uses Resend’s HTTPS API with a sending-only key. The sending address is unmonitored and uses no personal Reply-To. The Google Form and public site configuration remain in effect.

## Domain setup and approval

1. Account authorization is pending. When available, authorize Codex in the browser with `codex mcp login resend` after configuring `codex mcp add resend --url https://mcp.resend.com/mcp`. If OAuth cannot be completed through MCP, use Resend’s dashboard or run `npx resend-cli@latest login` in your own terminal. Keep sign-in and API keys out of chat. See [Resend setup](https://resend.com/setup.md).
2. Confirm the Free account and inspect its domains first. Use `molinagentlemen.us` for sending, with receiving off. For a new domain, the default `send` return path and US East region are suitable if the record inventory agrees. Keep open and click tracking off. If the domain is already registered, inspect its configuration and any other senders before changing shared settings.
3. Collect the provider-generated DKIM and return-path records and compare them against the authoritative zone. On Dec 2, 2026, the zone delegated to Cloudflare (`bingo.ns.cloudflare.com` and `kyrie.ns.cloudflare.com`); `www` was a CNAME to `roobm22.github.io`. The root returned no published MX or SPF TXT answer. The standard `send`, `resend._domainkey`, and `_dmarc` names had no records in the DNS lookup. Recheck immediately before changes, as these observations can drift.
4. Obtain approval for the exact Cloudflare record names, values, and priorities. Expect DKIM under `_domainkey` and SPF plus bounce-handling MX at the return path, using only the account-generated values. Keep root MX, web routes, and unrelated records as configured. If DMARC still has no record and the owner confirms the sending inventory, propose TXT `_dmarc.molinagentlemen.us` with `v=DMARC1; p=none` as a first policy to avoid interrupting other mail. Choose a reporting address later only if the owner wants and can monitor one. Preserve any existing policy found during the recheck.
5. Verify the domain in Resend and confirm SPF, DKIM and tracking settings. Keep DNS-only records unproxied where applicable. Create a **Sending access** key restricted to `molinagentlemen.us`. Use a separate key for each authorized environment. [Cloudflare DNS guide](https://resend.com/docs/guides/dns/cloudflare) · [API keys](https://resend.com/docs/dashboard/api-keys/introduction) · [Tracking](https://resend.com/docs/dashboard/domains/tracking)

## Preview and one local test

Robert can run `npm run review:invite -- --player jack` for simulated delivery without external credentials. Open the printed private preview file. Its link works while the local server is running, and over the same trusted Wi-Fi when review starts with `--lan`.

For a real test, wait for verified DNS, tracking disabled, and Jack’s explicit approval of the generated preview. Keep the test key in the owner-only `~/.config/gentlemens-lunch/resend-invitations.key` (mode 600), and use the existing owner-only `gl27-roster.private.json` for Jack’s address. Keep the protected roster out of the app and test database. From the repository root:

```sh
npm run dev:local-phone
# In another terminal
npm run local-phone:invite -- --player jack
# Open the printed HTML preview and confirm it opens the synthetic LAN ballot.
# After explicit send approval, replace INVITATION_ID with the printed ID.
npm run local-phone:invite -- --player jack --send-test --id INVITATION_ID --confirm
```

The command checks the approved preview against the running local service, cutoff and stored invitation digest. It records the attempt before contacting Resend and returns only a provider ID. Check that ID in the Resend dashboard for acceptance and delivery, then confirm inbox receipt and open the link on the same Wi-Fi. An uncertain result requires checking Resend before taking any further action. The local review commands always simulate delivery.

## Future production operator use

Follow the [production activation runbook](production-activation-runbook.md), including explicit approval, verified HTTPS frontend/API and the private roster. GL27’s checked-in cutoff and generated Form trigger close at **11:59 p.m. Eastern on Dec 4, 2026** while the intended exclusive cutoff is **midnight Eastern on Dec 5**. The invitation operator reads D1’s actual competition window and blocks sends at the known unreconciled GL27 timestamp. Reconcile the cutoff and check earlier question closes before enabling invitations.

After authorization, store `RESEND_API_KEY`, `INVITATION_TOKEN_SECRET`, and `INVITATION_OPERATOR_TOKEN` as Cloudflare Worker secrets. Use distinct cryptographically random 32-byte base64url secrets for token derivation and operator access. Protect the invitation-token secret with the same controls as the private database, and restrict Resend dashboard access because the provider processes the email body. Apply the delivery-ledger migration under the approved recovery plan. Set `INVITATION_EMAIL_ENABLED=true` only in authorized production, after verifying domain settings and the proposed `https://api.molinagentlemen.us` API origin. Keep that flag absent for staging, reviews and local work. The operator works from any authorized computer with network access, Node and the owner-only operator key file at `~/.config/gentlemens-lunch/invitation-operator.key`.

```sh
npm run invitations:operator -- preview --competition GL27 --player CONTESTANT_ID
npm run invitations:operator -- send --competition GL27 --player CONTESTANT_ID --confirm
npm run invitations:operator -- revoke --competition GL27 --player CONTESTANT_ID --confirm
```

Preview first. The preview contains an inert example link and the current D1 cutoff. Review the HTML before confirming an individual send. The operator accepts only authenticated HTTPS CLI writes and excludes the recipient address and live token from its responses. The same payload and provider idempotency key are retained on retries. The durable ledger allows one invitation delivery per contestant and season, independent of the [provider’s 24-hour deduplication window](https://resend.com/docs/dashboard/emails/idempotency-keys). After 22 hours without a receipt, or if the payload changes before receipt, reconcile in Resend before any manual follow-up. For a hard rejection such as HTTP 403, correct the provider setup and retry the same approval within the safe window. If the recipient or message must change, confirm in Resend that no request was accepted or remains in flight. With explicit authorization and a recovery point, revoke the old invitation, record the evidence, and have the Cloudflare operator remove only that unaccepted delivery claim. Keep the revoked invitation; a new preview and approval will create a new invitation ID and a different token. If acceptance remains uncertain, keep the claim in place and resolve the case with the maintainer. Preserve delivery records across restore; check Resend for later sends before re-enabling mail after recovery.

When the Phase 5 PR is retired, remove its branch from the stacked PR CI trigger.
