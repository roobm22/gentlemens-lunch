# The season cycle

One year of the Gentlemen's Lunch: close the books on the season ending at this Big holiday, open the next, and keep it running in between. This page is the checklist and its order. The detailed procedures are in the [operations runbook](operations-runbook.md), which governs wherever the two differ.

**Calendar** (from `season.json`):

- Even years settle at Big Thanksgiving and odd years at Big Christmas.
- Settlement is the last trading day before the holiday, at the 4:00 pm ET close.
- The next season's picks open by the holiday and close about a week after it.

**Roles:**

- **Robert** (commissioner) approves the categories, the rules, the results and the email schedule.
- **Jack** (maintainer) runs the production steps.
- **Claude** drafts, checks and keeps the docs current.

## About four weeks before the holiday: draft the next season

| Step | Who | Where |
| --- | --- | --- |
| Draft the categories from the menu and that year's event calendar. Propose 3–4 stocks, each with a one-line reason. | Claude drafts, Robert approves | `seasons/<next>/DRAFT_CATEGORIES.md` |
| Fix the settlement date and the picks cutoff | Robert | `season.json` |
| Write every category's `settles` text: source, time of day, what counts. After picks open, it changes only with a `rule_amendments` record. | Claude drafts, Robert approves | `season.json` |
| Register data sources and market mappings | Maintainer | [Activate a season](operations-runbook.md#activate-a-season) |

## About two weeks before: build and check

| Step | Who | Where |
| --- | --- | --- |
| Generate the printable sheet and PDF (one page) | Claude | `scripts/make_forms.py` |
| Confirm the roster, including each player's email consent | Robert | private roster |
| Add the new season to `nativeSubmissionSeasons` in `site/config.js` before picks open (and remove the old one once its picks close) | Maintainer | `site/config.js` |
| Rehearse the picks flow on a phone | Robert | [Local and mobile testing](local-mobile-testing.md) |

## Settlement day: close the books on the ending season

| Step | Who | Where |
| --- | --- | --- |
| Record the official closing values, with their sources, at 4:00 pm ET | Claude, Robert verifies | `results.json`, [Settle and score](operations-runbook.md#settle-and-score) |
| Certify every result | Robert (`roobm22`) | [How Robert certifies](candidate-results.md#how-robert-certifies) |
| Mark the season final, add the champion to `history.json`, freeze its prices | Claude, with Robert's OK | `season.json`, `history.json` |
| A tie for first follows the [tie rule](scoring-and-rules.md#the-2026-record); record a coin-flip winner as `jacket_coin_flip` | Robert | `season.json` |
| The **final results email** goes out automatically once every category is final (preview first) | Automatic | [Season update emails](email-updates.md) |

## The holiday and the lunch

| Step | Who |
| --- | --- |
| The next season's picks open (private invitation links); bring printed sheets to the lunch | Maintainer, Robert |
| Crown the champion: the burgundy jacket and $30 from each player | Robert |
| Agree any category changes, and update the season before picks close | Robert approves |

## Picks close: open the next season

| Step | Who | Where |
| --- | --- | --- |
| Lock intake, authorize the reveal, publish the picks | Maintainer, with Robert's authorization | [Publication and reveal](publication-and-reveal.md#reveal-procedure) |
| Make the new season the site default | Maintainer | `seasons/index.json` |
| Record the starting prices: the close on the last trading day before the cutoff (Bitcoin at 4:00 pm ET) | Claude | `prices.json` `start` |
| **Confirm the email schedule.** Review the dates (below) and adjust `skip`/`extra`. Robert confirms, and the confirmation is recorded in `confirmed` (who, date). | Claude proposes, Robert confirms | `updates/<new>/config.json` |
| The "picks are in" email goes out the day after the reveal | Automatic | [Season update emails](email-updates.md) |

Review the dates with:

```
python scripts/email_updates.py schedule --season <new>
```

## During the season

| What | Who |
| --- | --- |
| Prices refresh hourly and the site rescores | Automatic |
| As each event finishes, a result is proposed and Robert certifies it | Robert |
| Monthly update emails on the last day of each month; more often in the final two weeks (fewer if the leader is a lock) | Automatic, with Robert and Jack previewing |
| Rulings on unusual situations as they come up | Robert, recorded in [open rule interpretations](open-rule-interpretations.md) |
