# Review Gentlemen’s Lunch on your computer

Robert, start from `main` (the current release) or, to review an open pull request, from that PR’s branch. Give the PR link or `main` to your coding agent and ask it to follow this guide. Work through one acceptance stage at a time, with a chance to give feedback before moving on. The review copy has public GL16–GL26 history and a synthetic GL27 ballot. Its picks and deadlines are disposable and local to your computer.

## A. Independent PR review

Read the complete PR against `main` and inspect the relevant callers and tests. Cover the static site and Worker/D1 architecture, permanent contestant IDs and mandatory private invitation links (no name selection), private invitation scope and confidentiality, version history and audit integrity, question validation and scoring, historical compatibility, backup and restore, Resend and credential handling, and production safeguards. Trace the browser-to-D1 submission and revision flows and the D1-to-Python scoring export. Review the complete set of 23 questions and the ranked selectors and aliases without repeating the prior responsive audit unless there is evidence of a defect.

Use earlier reports as context. Verify the behavior yourself and report each confirmed defect with severity, evidence and a file and line reference. Keep optional future improvements distinct from defects. Start with the branch and merge-base diff in section B. The README lists the existing local checks. [Repository overview and checks](README.md#local-build-and-checks)

## B. Local startup

Install Git, Node.js 22 (22.12 or newer) or 24 LTS (includes npm), Python 3.10 or newer with system time-zone data, and the SQLite 3.38+ command-line tool (`sqlite3`). Check them with:

```sh
git --version
node --version
python3 --version
sqlite3 --version
```

On macOS with Homebrew, an older SQLite can be replaced on your PATH with `brew install sqlite` and `export PATH="$(brew --prefix sqlite)/bin:$PATH"`. On Ubuntu, use `sudo apt install git python3 sqlite3 tzdata` and obtain Node LTS from its official downloads. Fresh-checkout startup has been verified on macOS and the Ubuntu GitHub Actions runner. Windows WSL2 is unverified. On a machine without a supported desktop opener, paste the printed Local URL into your browser. [Node.js downloads](https://nodejs.org/en/download)

```sh
git clone https://github.com/roobm22/gentlemens-lunch.git
cd gentlemens-lunch
# Optional: review an open PR instead of main (replace 53 with the PR number)
git fetch origin pull/53/head:review-pr && git checkout review-pr && git diff origin/main...HEAD
npm run review
```

The first launch installs locked dependencies, checks prerequisites, applies local migrations, and starts the static site and Worker. It loads public history, nine synthetic contestants and all 23 GL27 questions. Use the browser it opens or the printed **Local URL**. State is kept in the gitignored `.review-state/` folder. The default listener is localhost. Your own database and picks survive a stop and restart. No Cloudflare credentials, shared databases, private email archives, private roster, or access to Jack’s Mac is required.

For tablet or phone review, stop the runner with **Ctrl+C**, then run `npm run review -- --lan`. Open the printed **iPhone URL** from a device on your own trusted Wi-Fi. Allow local connections if the OS firewall prompts. Generate mobile invitation links after switching to LAN mode so they use your computer’s current address and ports. Leave the runner open while testing. Section G covers stopping, restarting and confirmed reset.

## C. Interactive acceptance testing

Have your agent pause after each stage to record what you observed and any feedback.

1. **Navigate.** Try GL27 and the GL17–GL26 season picker. GL16 is intentionally absent from the picker and the Hall of Champions while its founding archive is partial; open an old GL16 link such as `#history/GL16` and confirm it falls back to the same tab on the active season. Open **History** and check a complete season such as GL26. Visit **Standings**, **Schedule & Results**, **Markets**, and **Rules**. Expect the selected season’s public scores, dates, market information and rules. Unavailable historical detail should stay explicitly unavailable.
2. **Enter picks.** First open GL27 **Picks** without a link and confirm it offers no contestant picker and no entry fields, only the private-link message. Then generate a synthetic invitation (section D, `npm run review:invite -- --player robert`) and open its link. Try a searchable sports-team selector, a binary choice, and an expanded **Details** panel. Search the Wimbledon and Masters ranked lists and try **Other player…**. Enter a dollar forecast and Fed percentage, reorder the Magnificent Seven by drag handle and move buttons, and choose an MLB opening date. Check that selections and displayed units carry through to review.
3. **Submit.** Save a partial ballot, then fill a complete 23-question ballot in a separate synthetic scenario. Check the review screen, confirmation and an in-session revision. Reloading the page without the link must not offer a ballot. Use section E for private retrieval.
4. **Check physical devices.** Try a desktop window, a tablet and a phone where available. In Safari, check the decimal keyboard, a single S&P 500 dollar sign, native MLB date picker and touchscreen ranking controls. Check readability, scrolling and the selected ranking in portrait and landscape. Record which devices and browsers you actually tested.

## D. Simulated and real invitation email

First generate a simulated email with the runner open:

```sh
npm run review:invite -- --player robert
```

Open the printed HTML preview privately. Check the sender identity, simulated cutoff, recipient greeting and **Make Your Picks** link. The default command only creates a file and never contacts Resend.

A real test is optional and requires your separate approval of the exact preview and your confirmation of the destination. With the account owner’s authorization, sign into the existing Resend team. Confirm that `molinagentlemen.us` is verified, open and click tracking are off, and the sender is **Gentlemen’s Lunch <commissioner@molinagentlemen.us>**. Have the team issue a fresh **Sending access** key restricted to that domain for your local test. Use the Resend dashboard or its authorized CLI. If you lack team access, record the blocker and finish the simulated test. Jack’s existing key and roster are unnecessary. [Resend API key settings](https://resend.com/docs/dashboard/api-keys/introduction) · [Domain tracking settings](https://resend.com/docs/dashboard/domains/tracking)

Store the new key and your own email address locally, one value per file. Create the files with owner-only permissions and fill them using your local editor or your agent’s secure secret-entry mechanism. Keep both values out of chat, Git, terminal output and logs.

```sh
umask 077
mkdir -p ~/.config/gentlemens-lunch
touch ~/.config/gentlemens-lunch/review-resend-invitations.key
touch ~/.config/gentlemens-lunch/review-resend-recipient.txt
chmod 600 ~/.config/gentlemens-lunch/review-resend-invitations.key \
  ~/.config/gentlemens-lunch/review-resend-recipient.txt
```

The local contestant stays synthetic. The send command reads your real address only from the owner-only recipient file and uses no CC or BCC. Start LAN mode as described in section B, generate a fresh preview, and verify the private link loads your own local ballot. Confirm the recipient aloud or privately with your agent. Only after you explicitly approve the preview and this single send, replace `INVITATION_ID` with its printed ID:

```sh
npm run review:invite -- --player robert --id INVITATION_ID --send-test --confirm
```

Check the returned Resend ID in the authorized team’s email log and confirm delivery and inbox receipt. Send exactly one test to your own address. If acceptance is uncertain, check Resend before taking any further action. The reviewer records one delivery attempt per checkout and preserves the marker across database resets. A private LAN link requires the same network and a running local server.

## E. Private invitation acceptance and backend evidence

1. Receive the email or use the simulated preview. Click **Make Your Picks**. Confirm Robert is selected and the identity is locked.
2. Save sample picks. Close the site, reopen the original link in a fresh browser page, and compare the saved values. Revise one or two choices and confirm unchanged choices remain saved. Make a note of the sample inputs so you can compare them against the database.
3. Have your agent inspect the actual local database via these commands. Check values, UTC timestamps, initial and revised versions and the immutable audit chain:

   ```sh
   npm run review:ctl -- inspect --player robert
   npm run review:ctl -- history --player robert
   npm run review:ctl -- audit
   ```

4. Compare the stored and reopened values and confirm one effective row per answered question, previous versions and audit events for revisions, and the Robert / GL27 scope. Review the private resolution and public reveal controls. Direct retrieval without the invite must fail before reveal, and the bearer link must remain scoped to the synthetic contestant. Avoid printing private links or credentials in review evidence.

## F. Competition lifecycle and recovery

Use the review checkout and refresh after changing state. Save picks before proceeding.

| Command | Expected result |
| --- | --- |
| `npm run review:ctl -- status` | Local URL, test deadline and saved-pick count |
| `npm run review:ctl -- expire` | Attempts after the simulated deadline are refused |
| `npm run review:ctl -- expire --lock` | The test ballot is locked |
| `npm run review:ctl -- reveal` | Test picks become visible |
| `npm run review:ctl -- settle --partial` | Interim results and projected standings appear |
| `npm run review:ctl -- settle` | Final scoring, standings and a test champion appear |
| `npm run review:ctl -- backups` | The runner verifies local backup and snapshot output under `.review-state/snapshots/` |
| `npm run review:ctl -- open` | Test ballot opens again and the result overlay is cleared |

Check local encrypted backup and restore verification with `npm --prefix worker run test:ops`. That suite uses disposable fixtures. The public backup checks and remote Time Travel procedures are documented separately. Review those procedures without executing a shared restore. [Backup and snapshot operations](docs/backup-and-snapshots.md)

## G. Cleanup

Revoke each test invitation with `npm run review:revoke -- --id INVITATION_ID`. Reopen the original link while the server is running and confirm it cannot retrieve picks. Stop with **Ctrl+C** or `npm run review:ctl -- stop`. Start again with `npm run review` to preserve your picks.

For a clean slate, stop the runner, obtain explicit confirmation, then run `npm run review:ctl -- reset --confirm`. That resets only this checkout’s test database, previews, overlays and backup files. It preserves the reviewer’s real-email attempt marker. Manage the key through the team’s normal process once the test is complete.

## H. Independent review report

Report your overall assessment and severity-ranked findings with evidence and file and line references. Include verified behavior, test commands and results, security and data integrity, whether an approved email was delivered, physical acceptance devices, remaining defects, optional future improvements and remaining production gates. Label checks you could not perform. End with one recommendation:

- **APPROVE**
- **APPROVE WITH MINOR CHANGES**
- **REQUEST CHANGES**

## I. Reviewer restrictions

Review and test with disposable local data. Code edits, merging, production activation, shared database writes, DNS changes and sending to other contestants require separate explicit authorization. The optional test in section D covers one message to your own address only and requires your explicit preview and send approval. Keep the live Google Form, competition deadlines, historical results and production credentials out of the test workflow.
