# Local Website and Mobile Testing Guide

Run the full Gentlemen’s Lunch website (`site/`), local Cloudflare Worker (`worker/`), disposable local D1 SQLite database, and real Python scoring (`scripts/glcore.py`) on your Mac and test it from your iPhone over the same trusted Wi-Fi network — with zero staging/production access, no public tunnel, and no extra domain.

## 1. One-Command Startup

From the repository root (or inside `worker/`):

```sh
npm run dev:local-phone
```

What it does automatically:
- Initializes a disposable, gitignored local D1 SQLite store under `.local-phone-state/d1/` (never touching staging or production Cloudflare credentials).
- Applies migrations `0001`–`0003`, imports the sanitized historical archive (`GL16`–`GL26`), seeds a synthetic 9-contestant / 23-question `GL27` competition using synthetic `@gl-synth.example` addresses only, and opens `GL27` for submissions.
- Preserves your synthetic submissions across restarts unless you explicitly run a confirmed reset.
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

## 3. Manual Testing Checklist (Mac + iPhone)

1. **Startup & Mobile Layout:** Open the printed iPhone URL on Safari over the same Wi-Fi. Confirm zero horizontal scrolling, readable cards, and tapping inputs does not auto-zoom the page.
2. **Full 23-Question Submission:** Select a contestant (e.g. Mike), fill out all 23 GL27 predictions (dropdowns, text, numbers, date, pills, and Mag 7 ranking chips/dropdowns/swap/undo), tap **Review predictions**, and submit. Confirm the confirmation ID and timestamp appear.
3. **Inspect & Audit:** Run `npm run local-phone:inspect -- --player mike` and `npm run local-phone:audit`. Confirm all 23 picks are stored and the SHA-256 chain passes.
4. **Unsaved Draft Guard:** Start entering picks for another contestant and try switching contestant, tab, or reloading — confirm the unsaved-draft warning protects against accidental loss.
5. **Single-Question Revision:** Wait ~3 seconds, tap **Revise specific picks**, update `S&P 500` only, submit, and run `npm run local-phone:history -- --player mike --question sp500`. Confirm v1 + v2 appear and all other 22 picks remain unchanged.
6. **Pre-Reveal Confidentiality:** Confirm selecting a contestant never displays previously submitted picks, and `GET /api/competitions/GL27/predictions` returns `403 PREDICTIONS_HIDDEN`.
7. **Network Failure & Retry:** On the Review screen, toggle iPhone Airplane Mode on, tap **Submit predictions**, confirm the friendly offline error keeps all answers intact, disable Airplane Mode, and tap **Retry submission** cleanly without duplicates.
8. **Deadline Enforcement:** Run `npm run local-phone:expire`, refresh, and confirm the UI shows submissions closed (or an in-flight submit receives the clear deadline-passed error). Run `npm run local-phone:open` to reopen.
9. **Reveal, Standings & Markets:** Run `npm run local-phone:reveal` and refresh Safari. Confirm revealed picks, live market cards, and Locked-in vs Projected standings render via real `glcore.py`.
10. **Final Settlement & Backups:** Run `npm run local-phone:settle`, refresh Safari to verify final standings/champion, and verify the local weekly snapshot + monthly backup output under `.local-phone-state/snapshots/`.
11. **Historical Navigation (`GL16`–`GL26`):** Switch across `GL16` (founding partial archive), `GL21` (privacy-redacted Category 15), and `GL23`–`GL26` in the season picker and **History** tab.
12. **Restart Persistence & Reset:** Stop with `Ctrl+C`, restart `npm run dev:local-phone`, verify synthetic picks survive, then stop and run `npm run local-phone:reset -- --confirm` to wipe cleanly.

## 4. Security Boundaries

- **Strict `local_dev` LAN isolation:** Private RFC-1918 origins (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`) are accepted by `worker/src/api.ts` **only** when `ENVIRONMENT` is `local_dev` or `local_test` and explicitly listed in `ALLOWED_ORIGINS`. Wildcard `*` is always ignored, and private LAN origins are stripped in `staging` and `production`.
- **Production `?api=` lockdown:** `site/submissions.js` ignores `?api=` on `molinagentlemen.us` and every public host. The query parameter is honored **only** when the page itself is served from loopback or an RFC-1918 private LAN IP and targets an `http://` loopback or RFC-1918 private LAN address.
- **No public exposure:** Never expose local test ports through tunnels, port forwarding, Tailscale Funnel, or public DNS.

## 5. Troubleshooting iPhone Connectivity

- **macOS Firewall blocking incoming connections:** Open **System Settings → Network → Firewall**. If the firewall is enabled, click **Options…** and ensure `node` (and `workerd` if prompted) is allowed to receive incoming connections — or temporarily allow when prompted on first launch.
- **Wi-Fi Client / AP Isolation:** Guest Wi-Fi networks and some mesh routers enable *AP Isolation* / *Client Isolation*, blocking device-to-device traffic on the same SSID. Connect both Mac and iPhone to your primary trusted home Wi-Fi (not a Guest SSID), and confirm both show IP addresses in the same subnet (for example `192.168.0.x`).
- **Multiple Network Interfaces (Wi-Fi + Ethernet):** If your Mac has both Ethernet (`en0`) and Wi-Fi (`en1`), `dev:local-phone` prints alternate detected LAN IPs. Re-run with `npm run dev:local-phone -- --lan-ip <ip>` to bind CORS to the subnet your iPhone is on.
- **DHCP IP changed:** Your Mac’s local IP can change after reconnecting Wi-Fi. Always use the exact iPhone URL printed by `npm run dev:local-phone` (or `npm run local-phone:status`).
