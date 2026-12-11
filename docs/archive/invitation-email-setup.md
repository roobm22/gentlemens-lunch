# Invitation email setup (Phase 5.7)

> [!NOTE]
> **Historical record of the Phase 5.7 email setup (December 2026).** Current sending, reissue and announcement procedures are in the [operations runbook](../operations-runbook.md#invitation-email). Nothing below is a current instruction.

Phase 5.7 uses Resend Free for one transactional email type, sent as **Gentlemen’s Lunch <commissioner@molinagentlemen.us>**. The reviewed HTML and plain text use the same template for the local preview and Worker. The Worker uses Resend’s HTTPS API with a sending-only key. The sending address is unmonitored and uses no personal Reply-To. The Google Form and public site configuration remain in effect.

## Domain setup and approval

The sending domain was verified in Resend on December 2, 2026, with receiving and open and click tracking disabled. Resend delivered one approved local test. Robert’s independent reviewer workflow uses a separate credential and recipient file. [Reviewer guide](../../REVIEW_GUIDE.md#d-simulated-and-real-invitation-email)

1. For an authorized operator setting up access, sign in to the existing Resend team via its dashboard, authorized CLI or OAuth integration. Keep sign-in and API keys out of chat. See [Resend setup](https://resend.com/setup.md).
2. Confirm the Free account and inspect its domains first. Use `molinagentlemen.us` for sending, with receiving off. For a new domain, the default `send` return path and US East region are suitable if the record inventory agrees. Keep open and click tracking off. If the domain is already registered, inspect its configuration and any other senders before changing shared settings.
3. Collect the provider-generated DKIM and return-path records and compare them against the authoritative zone. On Dec 2, 2026, the zone delegated to Cloudflare (`bingo.ns.cloudflare.com` and `kyrie.ns.cloudflare.com`); `www` was a CNAME to `roobm22.github.io`. The root returned no published MX or SPF TXT answer. The standard `send`, `resend._domainkey`, and `_dmarc` names had no records in the DNS lookup. Recheck immediately before changes, as these observations can drift.
4. Obtain approval for the exact Cloudflare record names, values, and priorities. Expect DKIM under `_domainkey` and SPF plus bounce-handling MX at the return path, using only the account-generated values. Keep root MX, web routes, and unrelated records as configured. If DMARC still has no record and the owner confirms the sending inventory, propose TXT `_dmarc.molinagentlemen.us` with `v=DMARC1; p=none` as a first policy to avoid interrupting other mail. Choose a reporting address later only if the owner wants and can monitor one. Preserve any existing policy found during the recheck.
5. Verify the domain in Resend and confirm SPF, DKIM and tracking settings. Keep DNS-only records unproxied where applicable. Create a **Sending access** key restricted to `molinagentlemen.us`. Use a separate key for each authorized environment. [Cloudflare DNS guide](https://resend.com/docs/guides/dns/cloudflare) · [API keys](https://resend.com/docs/dashboard/api-keys/introduction) · [Tracking](https://resend.com/docs/dashboard/domains/tracking)

## Preview and one local test

Robert’s simulated and separately approved real-email instructions are in [the reviewer guide](../../REVIEW_GUIDE.md#d-simulated-and-real-invitation-email). The following procedure is for Jack’s maintainer environment.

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
