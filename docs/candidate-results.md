# Candidate and certified results

For Robert, and for whoever reviews a proposal. The short version: **the site can report a result and a job can propose one, but only a certified result counts, and only you certify.**

## The four states

| State | Where | Who puts it there | On the site | Points |
| --- | --- | --- | --- | --- |
| 1. Candidate | `seasons/<ID>/event_status.json` | an automated read of a third-party source | Schedule tab: “Reported, awaiting Robert’s certification” | none |
| 2. Proposed | `results.json`, `"status": "proposed"` | the [proposal job](#reviewing-a-proposal) | read as if the entry were absent | none, official or projected |
| 3. Reviewed | the pull request | Jack or Robert reviews | nothing changes | none |
| 4. Certified | `results.json`, `"status": "final"` with a `certification` block | Robert | “Official result” | scored |

A review is not certification, and merging a proposal is not certification.

**The certification rule.** In every season after GL26 (starting with GL27), every official ruling in `results.json` (`"final"`, `"cancelled"` or `"postponed"`) must carry a valid `certification` block naming a certifier listed in [`certifiers.json`](../certifiers.json). Only `"proposed"` may appear without one; `"live"`, omitted or unknown statuses are refused. Without valid certification, the build, the release checks, the weekly snapshot, the monthly backup, the final snapshot and the D1 bridge all stop with `UNCERTIFIED_RESULT`. GL16–GL26 keep their records as they are. `certifiers.json` lists `robert` as GitHub account `roobm22` (confirmed with Robert on 2026-12-09).

## When a result is due

1. Open the official source (the “official result” address in the [event calendar](data-sources.md#event-calendar); for the coin flip, the broadcast). The season requires sports results to be confirmed with a second source.
2. Check the candidate or proposal, if there is one, against it: winner, runner-up, score, date and spelling. Read any “manual review” note first. Where there is none, work from the official source alone.
3. Resolve anything open before recording: [open rule interpretations](open-rule-interpretations.md) (that page also lists the settled cases: a Ryder Cup tie, a cancelled event, an overseas opener, a conditional Supreme Court announcement). Everyone tied for 2nd at the Masters counts.
4. [Certify](#how-robert-certifies).

## Reviewing a proposal

Once enabled ([gate](operations-runbook.md#automation-gates)), a daily job opens one pull request per question, from the branch `results/<season>/<question>`, for a candidate that is final, valid and needs no judgment, and requests Robert’s review ([how he hears](#how-robert-hears-about-a-result)). Questions with free-text names or any open note are never proposed: they appear under “manual review” in [Operations status](operations-runbook.md#operations-status) and are certified by hand.

Jack or Robert:

1. Open the pull request. Check the answer, event date and spelling against the **authoritative source** linked in it, not the third-party one.
2. Read the quoted scoring rule and the list of ambiguities and outstanding rulings.
3. Check that the diff only adds or changes that question, with `"status": "proposed"`.
4. Comment what you checked. Then either leave it for Robert to certify on the branch (preferred), merge it as a record that scores nothing, or close it if it is wrong. A closed proposal is not reopened with the same evidence.

What the job does later:

- Same evidence: nothing.
- Changed evidence: the same branch and pull request are updated, and Robert’s review is requested again so he is notified of the change. If a person has edited `results.json` on the branch, it is left alone.
- Corrected, disputed or retracted report: if an unmodified bot pull request is still open, the job marks its title `[HOLD — SUPERSEDED]` and closes it so an outdated proposal is not certified by mistake. If a person already edited the branch, the pull request is left open and flagged for review.
- Delete the branch after merging or closing (or turn on **Settings → General → Automatically delete head branches**). A leftover branch is never reset; the run says to delete it.
- Two open proposals can conflict with each other once one merges. Close the conflicted one, delete its branch and run the job again.
- **Checks do not start by themselves** on a pull request opened by GitHub Actions: GitHub does not run workflows for events made with `GITHUB_TOKEN`. Certifying directly on the proposal branch (recommended) triggers all checks on Robert’s push; if you want to merge an unedited proposal PR while required checks are enforced, close and reopen the PR (or push an empty commit) so CI runs.

## How Robert hears about a result

Nobody has to remember to tell Robert. GitHub notifies the account in [`certifiers.json`](../certifiers.json) (`roobm22`) in two ways, each behind its own [gate](operations-runbook.md#automation-gates):

| When | What GitHub sends | Gate |
| --- | --- | --- |
| A clean result is proposed, or its evidence changes | A **review request** on the proposal pull request. It opens with “For Robert: check the answer below against <official source>, then certify it.” | `PHASE6_RESULT_PROPOSALS` |
| A result first needs him: pending certification, manual review, conflicting reports or overdue | One **@mention** in a comment on the “Operations status” issue, listing what is new | `PHASE6_MONITORING` |

A clean result can therefore notify him twice: the review request in the evening (22:45 UTC) and a reminder mention from the next [Operations status](operations-runbook.md#operations-status) run (every 3 hours). A result that needs judgment never gets a pull request, so the mention is its only notification. Overdue results are mentioned even with the result jobs off.

Neither job sends email itself. Whether a notification reaches Robert’s inbox or phone depends on **his own GitHub settings**, which nobody else can see or check:

- **Email:** **Settings → Notifications**: “Participating, @mentions and custom” has **Email** ticked. Without it, they appear only in his inbox on github.com.
- **Phone:** the GitHub Mobile app, signed in as `roobm22`, with notifications allowed by the phone and, in the app’s notification settings, review requests and direct mentions on. Its **working hours** setting holds pushes outside the hours he picks; proposals arrive in the evening.

Not verified on this repository: the first real proposal or mention is the test. Ask Robert to confirm it arrived.

## How Robert certifies

Do this yourself, signed in as the account in `certifiers.json`.

1. Check the official source ([above](#when-a-result-is-due)).
2. In GitHub, open `seasons/<ID>/results.json` for editing: on the proposal’s branch if there is a proposal (**Files changed → ⋯ → Edit file**), otherwise on `main` (**Edit this file**). If the season has no `results.json` yet, create it.
3. Write the entry like this. Delete a proposal’s `proposal`, `evidence`, `observed_at`, `retrieved_at` and `source_url` lines.

   ```json
   "nba": {
     "status": "final",
     "winner": "…",
     "runner_up": "…",
     "date": "2027-06-18",
     "score": "4-2",
     "source": "nba.com",
     "certification": {
       "certified_by": "robert",
       "certified_at": "2027-06-19T15:00:00Z",
       "source": "the official page you checked",
       "effective": "2027-06-18",
       "rule_interpretation": null,
       "corrections": []
     }
   }
   ```

   | Field | Meaning |
   | --- | --- |
   | `certified_by` | your id in `certifiers.json` |
   | `certified_at` | when you certify, with a time zone |
   | `source` | the official source **you** checked, not the third party |
   | `effective` | the date or instant the result took effect |
   | `rule_interpretation` | the ruling you applied, in words, or `null` |
   | `corrections` | `[]` until something is [corrected](#correcting-a-certified-result) |

   Other types use `"answer"` (exact), `"value"` (closest) or `"order"` (ranking) in place of winner and runner-up.
4. Commit: on a proposal’s branch, **Commit changes** to that branch, then **Approve** the pull request (**Files changed → Review changes → Approve**): the check needs your approval of the latest commit there, because GitHub Actions opened it. From `main`, choose **Create a new branch and start a pull request**: you are its author, which satisfies the certification check. GitHub does not let you approve your own pull request, so once code-owner review is required, ask Jack (the second code owner of `results.json`) to review and approve it. Jack’s approval is not certification.
5. Wait for **Worker & D1 CI** and **Result certification** to pass, then merge. The deployment rebuilds the site; the question shows “Official result” and its points, and any expected points for it disappear.
6. Settle a rule question in `season.json` as well if the ruling changes wording ([rule drift](publication-and-reveal.md#rule-configuration-drift)).

Cancelled or postponed questions use `"status": "cancelled"` or `"postponed"` and score nothing; after GL26 they also require a `certification` block (so no one can cancel or postpone a question without Robert’s certification).

## Correcting a certified result

Never overwrite. Change the value and **append** to `corrections` what it was, why and when:

```json
"winner": "the right team",
"certification": {
  "…": "unchanged",
  "corrections": [
    {"at": "2027-06-20T09:00:00Z", "by": "robert", "reason": "Why it was wrong",
     "previous": {"winner": "the team recorded before"}}
  ]
}
```

- `previous` holds the old value of every result field you change (`status`, `winner`, `runner_up`, `answer`, `value`, `order`, `caps`, `date`, `score`, `source`).
- If you change a certification field (such as `source`), record the old one as `previous.certification.source`.
- Earlier entries stay as they are. A certified result is never deleted; to withdraw one, set `cancelled` or `postponed`, keep the block and append a correction.
- Open a pull request and certify it as above. Note it in the [operations log](operations-log.md).

The pull request check enforces these; a direct push is not checked for them. A champion is added to `history.json` only after every question is certified or cancelled (the release check refuses otherwise). Historical results (GL16–GL26) are outside this mechanism and still need explicit authorization ([AGENTS.md](../AGENTS.md)).

## What the gate does and does not prevent

**Today `main` has no branch protection ([#13](https://github.com/roobm22/gentlemens-lunch/issues/13)), so the pull request check and CODEOWNERS are advisory.**

Prevented now, whatever the settings:

- A `"final"`, `"cancelled"` or `"postponed"` result without a well-formed certification — or an unallowed post-GL26 status such as `"live"` — being scored, deployed, snapshotted or backed up. After a bad direct push the deployment fails and the previous site stays up.
- A `"proposed"` entry being scored or shown.
- The automation certifying, merging or writing a result to `main`.
- D1 data or a `--results` file adding or changing an official result in anything written to `archive/`, `site/` or `seasons/`. A local rehearsal writing elsewhere still needs the certification block.

**Not** prevented now:

- Anyone with write access, or any tool or token acting for them, typing `"certified_by": "robert"` and pushing it to `main`, or merging over a failed check. **The block is a record, not a signature.**
- Editing `certifiers.json`, the check or its workflow directly on `main`.
- Overwriting a certified value by direct push without a correction.

**Code owners** ([`CODEOWNERS`](../.github/CODEOWNERS)). `seasons/*/results.json` has two, `@roobm22` and `@jackheaps98`, because nobody can approve their own pull request: without the second owner a certification Robert opens could never get code-owner review. `certifiers.json`, `history.json`, `CODEOWNERS`, `.github/workflows/`, the certification check, its scripts, `scripts/glcore.py`, `scripts/check_publication.py`, `scripts/public_archive_lib.py`, `scripts/d1_scoring_bridge.py` and `scripts/release-checks.sh` stay with `@roobm22` alone. Being a code owner does not let anyone certify: [`certification_check.py`](../scripts/certification_check.py) reads only `certifiers.json`, and requires Robert’s account to have either approved the latest commit or opened the pull request with every commit authored by Robert (or verified GitHub `web-flow` authored by Robert).

To make it binding, the repository owner adds a rule for `main` (**Settings → Rules → Rulesets**):

1. Require a pull request before merging, with one approval, **Dismiss stale approvals** and **Require review from Code Owners**.
2. Require the status checks **Result certification** (pinned to GitHub Actions), **Validate Python scoring, public backups & weekly snapshots** and **Validate Worker, D1 tests & local migrations**. **Result certification** is essential: with two code owners on `results.json`, code-owner review alone no longer means Robert saw the change.
3. Block force pushes and deletion, and leave the bypass list as small as possible.
4. **Required:** **Require approval of the most recent reviewable push**, so whoever pushed last cannot also be the approver. Alongside `certification_check.py` verifying PR commit authorship, this closes the pushed-commit loophole. On a proposal branch where Robert made the last commit, Jack approves for the rule and Robert still approves for the check.

With this rule, a change to the gate itself (`certifiers.json`, `CODEOWNERS`, workflows, scoring/publication scripts or `history.json`) must be **opened by someone else and approved by Robert**. If Robert opens it, no code owner can approve it.

Even then:

- The refresh, snapshot and backup workflows push to `main`. GitHub Rulesets do **not** allow the built-in `GITHUB_TOKEN` as a pull-request bypass actor; once `#13` is enabled, automated `main` writers need a dedicated GitHub App (installed on this repo and added to the Ruleset bypass list) whose credentials are scoped to a `main`-only GitHub Environment. Keep feature-branch dry runs on read-only jobs (`contents: read`, `persist-credentials: false`).
- “Allow GitHub Actions to create and approve pull requests” (needed for proposals) lets a workflow’s approval count toward the required approval. It never satisfies the certification check.
- `@jackheaps98` needs write access for the second-owner line to count (confirmed November 28, 2026). None of this ruleset behavior has been tried on this repository.
- A failed check from before your approval may need **Re-run jobs**. Not verified.
- The owner can change or remove the rule.

**D1.** The Worker’s `historical_results`, `historical_standings` and `historical_champions` tables are written only by the history import (GL16–GL26). The Worker would serve whatever they hold for a `final` competition at `/api/competitions/<ID>/results` (and `worker/scripts/export-scoring-input.mjs` exports `historical_results`); the website does not call that endpoint today, and guarding it for post-GL26 seasons requires a separate authorized Worker deployment before GL27 finalization. Adding native rows would take manual SQL on production, which no script here does and which this gate cannot see. Anything a D1 export carries into the Python pipeline is subject to the certification rules above.

## Before the first event

- Confirmed on 2026-12-09: `roobm22` is Robert’s account (`certifiers.json`).
- Champions League (`2027-06-05`) and Stanley Cup (`2027-06-19`) season dates were updated in PR #78 (merged, `f588226`).
- The NBA Finals and World Series dates are not announced; the Stanley Cup date shown is the latest possible day.
- No source has been read live yet. Treat the first candidate with particular care.
