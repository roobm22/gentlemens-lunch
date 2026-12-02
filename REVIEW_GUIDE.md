# Review Gentlemen’s Lunch on your computer

Robert, this copy lets you try the new ballot and revisit the public results from GL16 through GL26. GL27 in this copy uses sample contestants, test picks, and a simulated deadline. You can submit, revise, reveal, and score picks here without changing the live competition or Google Form.

## Start the site

You need Git, [Node.js 22 or 24 LTS](https://nodejs.org/en/download) (includes npm), [Python 3.10 or later](https://www.python.org/downloads/), and the SQLite 3.38+ command-line tool (`sqlite3`). On a Mac, check those tools with `git --version`, `node --version`, `python3 --version`, and `sqlite3 --version`. If SQLite is missing or too old and you use Homebrew, run `brew install sqlite` and `export PATH="$(brew --prefix sqlite)/bin:$PATH"`. On Ubuntu, install missing tools with `sudo apt install git python3 sqlite3 tzdata` and get Node LTS from the link above. The launcher targets macOS and Linux. On Windows, try Ubuntu 24.04 in WSL2; open the printed Local URL manually if the browser does not start. WSL2 and physical-device behavior are pending verification.

Open Terminal and paste these commands:

```sh
git clone --branch feat/phase-5.5-local-mobile-testing https://github.com/roobm22/gentlemens-lunch.git
cd gentlemens-lunch
npm run review
```

After the review branch is merged and retired, clone the default branch by omitting `--branch feat/phase-5.5-local-mobile-testing`.

The first run downloads the project’s locked dependencies and loads the demo data. Leave Terminal open. Open the printed **Local URL** if the browser does not open. Later, start again with `npm run review` from the same folder to keep your test submissions. To pick up PR updates, stop the site, then run `git pull --ff-only` before restarting.

For a phone or tablet, stop the site with **Ctrl+C** and run `npm run review -- --lan`. Open the printed **iPhone URL** on the same trusted Wi-Fi. If macOS asks, allow local connections. Leave the server running while you test.

## Try the ballot

1. Use the season picker and **History** to revisit GL16–GL26. Try GL16’s partial founding record and a complete season such as GL26. Return to GL27 **Picks**.
2. Choose a sample contestant. Try a searchable team picker, the Heads/Tails buttons, and a **Details** panel. Read the scoring tiers, settlement rule, and official source.
3. Open both the Masters and Wimbledon ranked player lists. Search by name, select a ranked player, then try **Other player…** with a name outside the list.
4. Drag a Magnificent Seven tile by its handle, or use the move buttons. Enter an S&P 500 or other dollar forecast and a Fed percentage. Set the MLB opening date with the date picker.
5. Leave some answers blank, choose **Review picks**, and **Save picks**. Check the confirmation and saved answers. Use **Edit picks** to change one answer and save again.
6. In a second Terminal window in the same folder, run `npm run review:invite -- --player jack`. Open the printed HTML file. This is the simulated email. Follow its private link, save at least one pick, then reopen the same link to retrieve and revise it. Choosing a name from the normal ballot opens an empty form. For a phone, generate the preview while the LAN server is running and transfer it privately over the same Wi-Fi. To test revocation, run `npm run review:revoke -- --id INVITATION_ID` with the printed ID and reopen the link.

### Check on an iPhone and iPad

- In Safari, check that decimal fields show an appropriate iOS keyboard and the S&P 500 amount has one dollar sign.
- Tap the MLB date field and select a date with the native Safari picker. Check the date again on the review screen.
- Drag a Magnificent Seven tile by touch, scroll the ballot, and confirm the saved order. Check readability in portrait and landscape and compare with desktop.

## Change the test competition

Run each command in a second Terminal window in the same folder. Refresh the page after lifecycle changes. Try these in order after you have saved some predictions.

| Command | What to look for |
| --- | --- |
| `npm run review:ctl -- status` | Open state, test deadline, and saved-pick count |
| `npm run review:ctl -- inspect` | Current test answers |
| `npm run review:ctl -- expire` | The deadline passes and the ballot stops accepting picks |
| `npm run review:ctl -- expire --lock` | Picks are locked |
| `npm run review:ctl -- reveal` | Test picks become visible |
| `npm run review:ctl -- settle --partial` | Interim results and projected standings |
| `npm run review:ctl -- settle` | Final test scores, standings, and a test champion |
| `npm run review:ctl -- backups` | Rebuild and verify test backups under `.review-state/snapshots/` |
| `npm run review:ctl -- open` | Reopen the test ballot and hide the test results overlay |

Stop with **Ctrl+C** or `npm run review:ctl -- stop`. To start over, stop first, then run `npm run review:ctl -- reset --confirm`. This deletes demo picks, invitation previews, and backups. The site uses published historical records and keeps your trial data under `.review-state/` on your computer. It needs no Cloudflare login, email account, or private files.
