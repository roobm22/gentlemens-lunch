# Local Website and Mobile Testing Guide

Run the full Gentlemen’s Lunch website (`site/`), local Cloudflare Worker (`worker/`), disposable local D1 SQLite database, and real Python scoring (`scripts/glcore.py`) on your Mac and test it from your iPhone over the same trusted Wi-Fi network — with zero staging/production access, no public tunnel, and no extra domain.

## 1. One-Command Startup

From the repository root (or inside `worker/`):

```sh
npm run dev:local-phone
```

What it does automatically:
- Initializes a disposable, gitignored local D1 SQLite store under `.local-phone-state/d1/` (never touching staging or production Cloudflare credentials).
- Applies all local migrations, imports the sanitized historical archive (`GL16`–`GL26`), seeds a synthetic 9-contestant / 23-question `GL27` competition using synthetic `@gl-synth.example` addresses only, and opens `GL27` for submissions.
- Applies pending migrations to an existing local database on restart and preserves your synthetic submissions unless you explicitly run a confirmed reset.
- Detects your Mac’s active private RFC-1918 LAN IP (e.g. `192.168.x.x` on `en0`, skipping Tailscale/VPN `utun*` interfaces), binds both servers to `0.0.0.0`, and configures exact `ALLOWED_ORIGINS` (zero wildcard `*`).
- Prints the exact Mac URL and iPhone URL to open in Safari.
- Stops both the static website and local Worker cleanly on `Ctrl+C` (or `npm run local-phone:stop`).

Optional flags (pass after `--` with npm):
- `--lan-ip <private-ipv4>` — override the auto-detected RFC-1918 Wi-Fi IP (e.g. `npm run dev:local-phone -- --lan-ip 192.168.0.83`).
- `--web-port <port>` — override the default static site port (`8000`).
- `--api-port <port>` — override the default local Worker port (`8788`).

## 2. Local Testing Controls

Run these in a second terminal while `npm run dev:local-phone` is running (all commands strictly refuse `--target staging`, `--target production`, `--remote`, and Cloudflare credentials):

| Command | Purpose |
| --- | --- |
| `npm run dev:local-phone` | Start website + local Worker + disposable local D1 |
| `npm run local-phone:stop` | Stop both local services cleanly (preserves synthetic picks) |
| `npm run local-phone:status` | Show running status, URLs, GL27 lifecycle state, and pick counts |
| `npm run local-phone:inspect` | Inspect active submitted synthetic predictions (optional `-- --player mike`) |
| `npm run local-phone:history` | Inspect full prediction revision history (optional `-- --player mike --question sp500`) |
| `npm run local-phone:invite -- --player jack` | Create a reusable synthetic invitation and save a private email preview. **Required to enter picks as any contestant** |
| `npm run local-phone:invite -- --player jack --send-test --id INVITATION_ID --confirm` | After explicit approval, deliver the reviewed local preview to Jack through Resend |
| `npm run local-phone:revoke -- --id <invitation-id>` | Revoke a local invitation using the printed ID and remove its preview |
| `npm run local-phone:withdrawn` | Inspect withdrawn predictions |
| `npm run local-phone:audit` | Verify full SHA-256 `audit_events` hash-chain integrity |
| `npm run local-phone:open` | Reopen GL27 submission window and clear local reveal overlay |
| `npm run local-phone:expire` | Simulate an expired submission deadline (`409 DEADLINE_PASSED`; add `-- --lock` to lock state) |
| `npm run local-phone:reveal` | Simulate post-deadline reveal + generate local `GL27.json` overlay via `scripts/glcore.py` |
| `npm run local-phone:settle` | Simulate full 23-question settlement + generate and verify local weekly snapshot & monthly backup (add `-- --partial` for partial mid-season results) |
| `npm run local-phone:backups` | Re-run and verify local weekly snapshot & monthly backup under `.local-phone-state/snapshots/` |
| `npm run local-phone:reset -- --confirm` | Stop first, then wipe and reseed the disposable local database (refuses without `--confirm`) |

> [!NOTE]
> `reveal` and `settle` write local-only files into `.local-phone-state/overlay/data/` and `.local-phone-state/snapshots/`. Tracked files in `site/data/` and `archive/` are never modified.

## 3. Private Invitation Email

Picks can only be entered through a contestant’s private invitation link, as in production. Opening the Picks tab without one shows a message to open the private link from the invitation email, and the Worker refuses any write that lacks a valid link (`401 INVITATION_REQUIRED`). Create one synthetic invitation per contestant you want to test.

Keep the server running on trusted Wi-Fi. Run this command to generate a private preview.

```sh
npm run local-phone:invite -- --player jack
```

Open the printed preview file on your Mac. To test the same link on your iPhone, use a private channel such as AirDrop to send the URL to yourself. The preview file is owner-only and stored beneath the gitignored local state directory. The command only prints the file path and invitation ID.

The preview is simulated by default. A maintainer can send one separately approved test to Jack through a verified Resend domain. Follow the [invitation operations guide](operations-runbook.md#invitation-email) for setup and the test procedure. Open **Make Your Picks** on the same trusted Wi-Fi as the local server. The preview expires if the test cutoff, address, or ports change; create a new preview if needed. Use the original invitation to return after reloading or closing the page. The browser keeps the invitation in memory for the open page and removes the credential from the address bar.

The link grants access to the named contestant’s picks to anyone who holds it. There is no name selection and no way to switch contestants. Each invitation expires at the local submission cutoff and may be revoked earlier. The local runner uses HTTP on trusted Wi-Fi with synthetic picks.

## 4. Manual Testing Checklist (Mac + iPhone)

1. **Startup & Mobile Layout:** Open the printed iPhone URL on Safari over the same Wi-Fi. Confirm zero horizontal scrolling, all six section tabs visible in two rows of three, readable question rows, and tapping inputs does not auto-zoom the page.
2. **Full 23-Question Submission:** Create an invitation for a contestant (`npm run local-phone:invite -- --player mike`), open its preview link, fill out all 23 GL27 predictions (searchable teams, fixed choices, names, decimals, date, and the Mag 7 ranking tiles), tap **Review picks**, then **Save picks**. Check that the MLB field opens the native date picker and the market and Fed fields open a decimal keypad. Confirm the confirmation ID and timestamp appear.
3. **Inspect & Audit:** Run `npm run local-phone:inspect -- --player mike` and `npm run local-phone:audit`. Confirm all 23 picks are stored and the SHA-256 chain passes.
4. **Unsaved Draft Guard:** Start entering picks, visit Rules, and return to Picks to find the draft still in place. Confirm reloading prompts before discarding it. Open the Picks tab with no invitation and confirm there is no contestant picker, no entry form and no **Change** control, only the private-link message.
5. **Single-Question Revision:** Wait ~3 seconds, tap **Edit picks**, update `S&P 500` only, submit, and run `npm run local-phone:history -- --player mike --question sp500`. Confirm v1 + v2 appear and all other 22 picks remain unchanged.
6. **Private Invitation & Confidentiality:** Open Jack’s preview or email link and confirm the form opens with Jack selected and locked. Save and reopen the same link to verify prefill. Clear a saved answer and change a different answer, then confirm the cleared answer is retained. Without an invitation the ballot stays closed and a tokenless write is refused, and `GET /api/competitions/GL27/predictions` returns `403 PREDICTIONS_HIDDEN` before reveal. Revoke the invitation and reopen it to verify refusal.
7. **Network Failure & Retry:** On the Review screen, toggle iPhone Airplane Mode on, tap **Save picks**, confirm the friendly offline error keeps all answers intact, disable Airplane Mode, and tap **Retry submission** cleanly without duplicates.
8. **Deadline Enforcement:** Run `npm run local-phone:expire`, refresh, and confirm the UI shows submissions closed (or an in-flight submit receives the clear deadline-passed error). Run `npm run local-phone:open` to reopen.
9. **Reveal, Standings & Markets:** Run `npm run local-phone:reveal` and refresh Safari. Confirm revealed picks, live market cards, and Locked-in vs Projected standings render via real `glcore.py`.
10. **Final Settlement & Backups:** Run `npm run local-phone:settle`, refresh Safari to verify final standings/champion, and verify the local weekly snapshot + monthly backup output under `.local-phone-state/snapshots/`.
11. **Historical navigation.** Switch across `GL17`, `GL21` (privacy-redacted Category 15), and `GL23`–`GL26` in the season picker and **History** tab. Confirm GL16 is absent from the picker and both History lists. Open `#history/GL16` and confirm it opens History for the active season.
12. **Restart Persistence & Reset:** Stop with `Ctrl+C`, restart `npm run dev:local-phone`, verify synthetic picks survive, then stop and run `npm run local-phone:reset -- --confirm` to wipe cleanly.

## 5. Security Boundaries

- **Strict `local_dev` LAN isolation:** Private RFC-1918 origins (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`) are accepted by `worker/src/api.ts` **only** when `ENVIRONMENT` is `local_dev` or `local_test` and explicitly listed in `ALLOWED_ORIGINS`. Wildcard `*` is always ignored, and private LAN origins are stripped in `staging` and `production`.
- **Production `?api=` lockdown:** `site/submissions.js` ignores `?api=` on `molinagentlemen.us` and every public host. The query parameter is honored **only** when the page itself is served from loopback or an RFC-1918 private LAN IP and targets an `http://` loopback or RFC-1918 private LAN address.
- **No public exposure:** Never expose local test ports through tunnels, port forwarding, Tailscale Funnel, or public DNS.

## 6. Troubleshooting iPhone Connectivity

- **macOS Firewall blocking incoming connections:** Open **System Settings → Network → Firewall**. If the firewall is enabled, click **Options…** and ensure `node` (and `workerd` if prompted) is allowed to receive incoming connections — or temporarily allow when prompted on first launch.
- **Wi-Fi Client / AP Isolation:** Guest Wi-Fi networks and some mesh routers enable *AP Isolation* / *Client Isolation*, blocking device-to-device traffic on the same SSID. Connect both Mac and iPhone to your primary trusted home Wi-Fi (not a Guest SSID), and confirm both show IP addresses in the same subnet (for example `192.168.0.x`).
- **Multiple Network Interfaces (Wi-Fi + Ethernet):** If your Mac has both Ethernet (`en0`) and Wi-Fi (`en1`), `dev:local-phone` prints alternate detected LAN IPs. Re-run with `npm run dev:local-phone -- --lan-ip <ip>` to bind CORS to the subnet your iPhone is on.
- **DHCP IP changed:** Your Mac’s local IP can change after reconnecting Wi-Fi. Always use the exact iPhone URL printed by `npm run dev:local-phone` (or `npm run local-phone:status`).

## 7. GL27 Entry Controls

Nine sports questions use searchable selection dialogs that close immediately after a selection. Search recognizes first/last names, diacritics, and common team abbreviations. Use the arrow keys to move between matches, or press Enter from the search field to select a single match. Open your private invitation link to start. The link fixes the contestant, and there is no control to switch contestants. NFL, NBA, NHL and MLB reuse the competition’s established choices. UEFA uses all 36 league-phase clubs. CFP and March Madness use the current NCAA standings directories with a school-name write-in because both tournament fields are selected after the submission cutoff. The Masters and Men’s Wimbledon use ranked Top 40 player lists — from the [Official World Golf Ranking (OWGR)](https://www.owgr.com/ranking) (Nov 29, 2026) and [PIF ATP Singles Rankings](https://www.atptour.com/en/rankings/singles) (Nov 30, 2026) — sorted by world ranking with an **Other player…** option at the bottom so legitimate picks outside the top 40 are always allowed. [CFP bracket and selection schedule](https://collegefootballplayoff.com/sports/2026/8/9/bracket-place-holder?v=1) · [NCAA FBS standings](https://www.ncaa.com/standings/football/fbs) · [NCAA Division I men’s standings](https://www.ncaa.com/standings/basketball-men/d1) · [UEFA league-phase clubs](https://www.uefa.com/uefachampionsleague/news/02a8-2171a88881a0-c70193b972c6-1000--meet-the-2026-27-champions-league-league-phase-teams/)

In the college football and March Madness selectors, search by school name, team nickname, or both. Picks are saved under the established school name. The nickname snapshot uses ESPN’s college team directories. [College football](https://site.api.espn.com/apis/site/v2/sports/football/college-football/teams?limit=1000&groups=80) · [Men’s college basketball](https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/teams?limit=1000&groups=50)

Each question row includes a **Details** toggle that expands a compact structured breakdown (**Prediction**, **Scoring** award tiers, **Settlement**, and **Official source**) without shifting the **Details** control. The MLB opening date uses a native calendar. Nine forecasts use decimal entry: financial prices and the S&P 500 display a `$` inside the input field (e.g. `$6,500.00` across entry, saved picks, review, and confirmation while preserving the underlying numeric index value for settlement and scoring), and the Fed target upper bound stays in percentage points (enter `4.25` for 4.25%). Oil and Fed rate also offer a sign button for phone keyboards that omit the minus key. Three questions have two-option buttons. The Magnificent Seven starts from the dated market-cap snapshot. Drag a handle, use the move buttons, or focus a move button and press an arrow key. A deliberate move selects the new order. To keep the starting order, choose **Use this order**. Reopening a private invitation restores any saved order. The public option directory lives in [GL27-inputs.json](../site/data/GL27-inputs.json). Official form wording, deadlines and scoring continue to come from the competition configuration.
