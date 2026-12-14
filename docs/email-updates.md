# Season update emails

Automatic emails to the players about the current season: what settled, what's coming up, the standings and the markets. They're built from the same data as the website and always link to it. Robert decided the design on 2026-12-12.

- **Script:** [`scripts/email_updates.py`](../scripts/email_updates.py)
- **Workflow:** [`.github/workflows/email-updates.yml`](../.github/workflows/email-updates.yml)
- **Tests:** [`scripts/tests/test_email_updates.py`](../scripts/tests/test_email_updates.py)
- **Records and settings:** `updates/<season>/`

**Status (2026-12-14): previews enabled; family-wide sending off.** `EMAIL_PREVIEW_TO`, `EMAIL_REPLY_TO`, `EMAIL_RECIPIENTS`, and `EMAIL_RESEND_API_KEY` are populated, the GL27 schedule is confirmed, and `EMAIL_UPDATES_PREVIEW` is `true` (set 2026-12-14 17:11 UTC). Family-wide sending (`EMAIL_UPDATES_SEND`) remains off (`unset`), and optional `ANTHROPIC_API_KEY` remains unset (commentary falls back cleanly without it). The first monthly email is due 2026-12-31.

**These emails and the editorial guide.** This script covers the routine messages: the "picks are in" note, month-end updates, stretch updates and the final results. Each is short, signed "— Robert", carries the site link, and adds commentary only when there's a real storyline; the script has its own short voice prompt for that. The [editorial system](editorial/EDITORIAL_WORKFLOW.md) (`docs/editorial/`) is the fuller voice and fact-checking reference, and it's for one-off pieces Robert sends himself: an annual preview beyond the automatic note, a midyear review, corrections and special announcements.

## The schedule

| When | Email |
| --- | --- |
| The day after the reveal | **The picks are in**: consensus picks and lone picks |
| Last day of every month, until the final stretch | **Monthly update** |
| 14, 7, 3 and 1 days before settlement | **Stretch updates** |
| 2 days before settlement | **Down to the wire**, only if the top two are within `tight_margin` projected points (default 3) |
| After settlement, once every category is final | **Final results**, with the champion and any tiebreak |

**When the leader is basically a lock** (a projected lead of `lock_margin` points or more, default 8, or a clinched title), only the one-week email and the final results go out in the stretch.

GitHub sometimes runs a schedule late or skips it. A missed monthly email is caught up for two days, and a missed stretch email for one day, unless a newer email is already due.

To see a season's dates:

```
python scripts/email_updates.py schedule
```

## What's in each email

- The site link, at the top and again at the bottom.
- **Settled since the last update:** each result, with who scored.
- **Waiting on the official result:** events that have finished but aren't certified yet.
- **Coming up:** events before the next email, with who picked what.
- **Markets and year-end questions:** today's value, the change since picks closed, and who's leading.
- **Standings:** current points and projected points, with the change in projected points since the last email. "Projected" is the site's Projected column ([expected points](expected-points.md): market odds, today's values and a 50/50 coin flip), read from `data/<season>-projections.json`. If that file is missing, expired or not ranked, the email uses the site's fallback projection (today's values and the coin flip), and failing that the as-if-today numbers.

### Commentary

Commentary is optional, and it's never forced. The script looks for storylines:

- uncontested points (the only one to pick the winner)
- a category everyone whiffed on
- a change of projected leader
- a lone pick on an event in the next three weeks
- a tight race in the stretch
- a market that moved 25% or more

Only when there's at least one does it ask Claude (`claude-opus-5-5`) for one to three sentences in Robert's voice. Claude may also answer `NONE`.

A line is dropped if it:

- cites a number that isn't in the facts,
- contains a link or an address, or
- runs past 700 characters.

If the API key is missing or the call fails, the email goes out without commentary. A quiet month has no storylines, so no API call is made.

## Preview, hold and send

1. **Morning, about 13:00 UTC:** if an email is due, a `[Preview]` copy goes to the preview list (Robert and Jack). It's saved as `updates/<season>/<date>-<kind>.json`. The preview says when it will go out and has a one-tap link that opens a `hold-update` issue.
2. **Evening, about 23:00 UTC:** the exact previewed text goes to the family. It doesn't go out if any of these is true:
   - an open issue carries the `hold-update` label (the record is marked `held`, and nothing is sent),
   - the season's schedule isn't confirmed (`confirmed` in `updates/<season>/config.json`),
   - `EMAIL_UPDATES_SEND` isn't `true`.

To send a held email later, close the hold issue. Then go to **Actions → Email updates → Run workflow**, pick `send`, enter the email's date and clear **dry run**. A manual run can send a held email; a scheduled run never does.

**Sending details:**

- **From:** `commissioner@molinagentlemen.us`, through Resend.
- **To:** every player on the recipient list. Robert is on it, and everyone sees the list, so Reply All reaches the group.
- **Reply-To:** Robert. The commissioner address has no inbox, so plain replies go to him.

Each email's Resend ID is recorded, and an idempotency key stops a duplicate send.

## Settings

| Where | Name | What |
| --- | --- | --- |
| Repository variable | `EMAIL_UPDATES_PREVIEW` | `true` turns the workflow on (previews only) |
| Repository variable | `EMAIL_UPDATES_SEND` | `true` also sends to the family |
| Secret | `EMAIL_RESEND_API_KEY` | A Resend **sending-only** key for `molinagentlemen.us` (from the Resend account owner) |
| Secret | `EMAIL_RECIPIENTS` | JSON list of `{"name", "email"}` for every opted-in player |
| Secret | `EMAIL_PREVIEW_TO` | JSON list for the preview (Robert and Jack) |
| Secret | `EMAIL_REPLY_TO` | JSON list with Robert's address |
| Secret | `ANTHROPIC_API_KEY` | For commentary; optional |
| `updates/<season>/config.json` | `lock_margin`, `tight_margin` | The lock and tight thresholds |
| `updates/<season>/config.json` | `skip`, `extra` | Dates to drop, or extra `{"date", "kind"}` emails |
| `updates/<season>/config.json` | `confirmed` | Who confirmed the schedule and when; family sending waits for it |

Addresses live only in GitHub secrets, never in the repository. The recipient list follows the roster's email consent: only players who agreed to email belong on it.

**Turn it off:** set `EMAIL_UPDATES_SEND` to anything else (previews continue), or `EMAIL_UPDATES_PREVIEW` to anything else (everything stops). Record either change in the [operations log](operations-log.md).

## Trying it without sending

- Print an email from the live site:
  ```
  python scripts/email_updates.py draft --date 2026-12-31 --kind monthly
  ```
  Add `--no-commentary` to skip the API.
- Rehearse a whole run (this records and sends nothing):
  ```
  python scripts/email_updates.py run preview --date 2026-12-31 --dry-run
  ```
- In GitHub: run the workflow by hand, with **dry run** on.
