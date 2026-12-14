# Documentation

Start with the [operations runbook](operations-runbook.md): it is the authoritative procedure, and it wins wherever another page disagrees. Everything in [`archive/`](archive/) is a finished record kept for history, not an instruction.

## Current

| Document | Read it for |
| --- | --- |
| [Operations runbook](operations-runbook.md) | Running a season: activation, invitations, submissions, refreshes, results, settlement, deploy, rollback, backup and recovery |
| [Season cycle](season-cycle.md) | The yearly checklist: close the books, open the next season, confirm the email schedule |
| [Season update emails](email-updates.md) | The automatic "picks are in", monthly, stretch and final emails: schedule, preview and hold, settings, setup status |
| [Operations log](operations-log.md) | The dated record of every production change and maintainer decision |
| [Scoring and rules](scoring-and-rules.md) | How picks score, units and aliases, the tie rules, the frozen GL26 baseline, historical coverage, the public scoring checks |
| [Open rule interpretations](open-rule-interpretations.md) | GL27 settlement wording waiting for Robert’s ruling (read by `propose_results.py`) |
| [Candidate and certified results](candidate-results.md) | How a result is proposed, reviewed and certified by Robert |
| [Data sources](data-sources.md) | Where prices, odds and results come from, freshness, market mapping |
| [Hourly price scheduler](hourly-price-scheduler.md) | Safe `mode=hourly` workflow dispatch and the isolated Cloudflare cron Worker (`hourly-scheduler/`) |
| [Input data contract](data-contract.md) | What `validate_inputs.py` checks in the season and history files before every release |
| [Dependencies](dependencies.md) | Installed dependencies, upgrades and the security review |
| [Expected points](expected-points.md) | How projected standings are estimated |
| [Publication and reveal](publication-and-reveal.md) | Keeping picks private until the commissioner authorizes the reveal |
| [Backup and snapshots](backup-and-snapshots.md) | Monthly backups, weekly snapshots and what each archive holds |
| [Workers and D1 architecture](workers-d1-architecture.md) | Design of the submission backend and its privacy boundaries |
| [Local and mobile testing](local-mobile-testing.md) | Running the site, Worker and D1 locally, including on an iPhone |
| [Review guide](../REVIEW_GUIDE.md) (repository root) | `npm run review`: an independent review copy with synthetic GL27 data, private email previews and phone testing |
| [Editorial guide](editorial/STYLE_GUIDE.md) | Writing for contestants: style, patterns and the editorial workflow; for one-off pieces, not the automatic emails |
| [Backlog](TODO.md) | Prioritized open work |

## Archive

| Document | Records |
| --- | --- |
| [Maintainer review, November 2026](archive/maintainer-review-2026-11.md) | The Molina comparison and the pre-website GL27 intake plan |
| [Audit remediation](archive/audit-remediation.md) | The December 2026 audit and its four remediation PRs |
| [Production activation runbook](archive/production-activation-runbook.md) | How GL27 production was activated |
| [D1 operations](archive/d1-operations.md) | Original D1 build and recovery notes |
| [Invitation email setup](archive/invitation-email-setup.md) | Phase 5.7 Resend domain setup and first tests |
| [Historical archive reconciliation](archive/historical-archive-reconciliation.md) | The Phase 3.5 recovery and audit of GL16–GL26 records |
| [Phase 6 data automation plan](archive/phase6-data-automation-plan.md) | Phase 6 design, release settings, repository variables and outstanding external decisions |
