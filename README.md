# Gentlemen’s Lunch

Gentlemen’s Lunch tracks a family prediction pool in sports, markets and current events. The public site shows the questions, released picks, standings, settlement rules and Hall of Champions. [Visit the site](https://molinagentlemen.us).

## Where to make a change

| File or directory | What it supplies |
| --- | --- |
| [seasons/index.json](seasons/index.json) | Seasons to build and the default season to display. Each season has its own status. |
| [seasons/](seasons/) | Each season’s `season.json` defines the roster, categories, dates and scoring. Optional `picks.json` holds released picks by player and category, `results.json` holds curated outcomes, and `prices.json` holds market snapshots. |
| [data_sources.json](data_sources.json) | Where each open season’s market values and results come from, with market calendars and flag limits, checked by `scripts/sources.py`. [Data sources](docs/data-sources.md) · [Phase 6 plan (archived)](docs/archive/phase6-data-automation-plan.md) |
| [scripts/sports_results.py](scripts/sports_results.py), `seasons/<ID>/event_status.json` | Event dates, due and overdue results and **candidate** results from third-party sources, off until enabled. Never a result. [Candidate and certified results](docs/candidate-results.md) |
| [certifiers.json](certifiers.json), [scripts/certification.py](scripts/certification.py), [scripts/propose_results.py](scripts/propose_results.py), [scripts/ops_status.py](scripts/ops_status.py) | Who may certify; the rule that a `final` result from GL27 on is certified; proposed-result pull requests and the operations report, both off until enabled. [Certification](docs/candidate-results.md) · [Operations status](docs/operations-runbook.md#operations-status) |
| [scripts/expected_points.py](scripts/expected_points.py), [scripts/probabilities.py](scripts/probabilities.py), `seasons/<ID>/market_map.json` | Post-reveal unified expected points combining prediction-market odds (ephemeral deploy-time build), today’s values, and 50/50 coin-flip odds. [Expected points](docs/expected-points.md) |
| [players.json](players.json), [aliases.json](aliases.json), [history.json](history.json) | Display names, accepted answer spellings and the curated list of past champions (`GL16`–`GL26`). Detailed season standings are calculated separately. |
| [scripts/glcore.py](scripts/glcore.py), [scripts/build.py](scripts/build.py), [scripts/d1_scoring_bridge.py](scripts/d1_scoring_bridge.py) | `glcore.py` is the authoritative scorer; `build.py` builds `GL17`–`GL27` site JSON (`GL17`–`GL22` from [archive/historical-data/](archive/historical-data/)) into [site/data/](site/data/), and `d1_scoring_bridge.py` bridges revealed D1 exports into `glcore.py` and Phase 4 archives (`#32`). |
| [site/](site/) | GitHub Pages serves this directory. `config.js`, `submissions.js`, and `app.js` render standings/history (`GL17`–`GL27`; `GL27` is the default season in [seasons/index.json](seasons/index.json)) and native GL27 website submissions (`https://api.molinagentlemen.us`). |
| [archive/](archive/) | Privacy-cleared historical records (`GL16`–`GL26`), permanent finalized-season snapshots, automated monthly public backups, and weekly standings snapshots. Excluded from GitHub Pages. [Backup & snapshot guide](docs/backup-and-snapshots.md). |

GL16’s confirmed champion is recorded in the canonical history. The website omits GL16 from its season selector and Hall of Champions while the founding archive lacks complete picks, results and final standings. Old GL16 links open the requested tab on the active season. [Historical coverage](docs/scoring-and-rules.md#historical-coverage).

Current standings count only certified final categories. Projected standings add expected points across every unsettled question — prediction-market odds for sports (with runner-up from finalist/conference markets or a documented knockout-round model), `glcore`’s as-if-today awards for closest/ranking questions and unmapped props, and 50/50 for the Super Bowl coin flip (a thinly traded market on an opted-in question, currently Wimbledon, is used as a labelled rough estimate) — rounded to whole numbers on Standings and shown to one decimal on Picks (falling back to today’s values plus coin flip with a visible label whenever market odds are unavailable). Winner/runner-up and exact matches use the question’s points (a 14–14 Ryder Cup tie settles as Europe, holder of the Cup; Robert, 2026-12-09). Closest guesses use absolute distance, and rankings use the sum of position errors. Tied distances or ranking errors share a tier and the next distinct error gets the next tier. Overall point totals use shared ranks with places skipped. A first-place points tie follows the [tie rule](docs/scoring-and-rules.md#the-2026-record). [Scoring details and the GL26 ruling](docs/scoring-and-rules.md#the-2026-record) · [Expected points](docs/expected-points.md). Cancelled or postponed questions score nothing, rates are compared in percentage points, and answers match ignoring case, accents and spacing or through listed aliases. [Scoring inputs](docs/scoring-and-rules.md#scoring-inputs) · [Open rule interpretations](docs/open-rule-interpretations.md)

## Try the proposed ballot

Run `npm run review` from the repository root to start an independent review copy with synthetic GL27 data. The [review guide](REVIEW_GUIDE.md) covers setup, private email previews, and testing on your phone.

## Local build and checks

From the repository root on macOS or Linux, use Python 3.12 as in Actions. Building reads the checked-in data offline and updates the local generated files.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python scripts/build.py
bash scripts/release-checks.sh
git diff --check
```

`release-checks.sh` runs the portable scoring tests, the comparison with the approved frozen GL26 award baseline, the [input data contract](docs/data-contract.md) check, the publication gate and synthetic reveal rehearsal, a check that two different hidden answer sets produce identical public output, the offline market-data and workflow tests, the synthetic expected-points and event-result tests, the certification, proposal, monitoring and workflow safety tests (which use Ruby’s YAML parser, and are skipped locally without Ruby), the rule-amendment record, intake-freeze and post-reveal pick-correction checks, an end-to-end walk of one synthetic season, the archive suite (including a restore from a synthetic backup) and a full inspection of `site/`. The Pages workflow runs the same command before it commits or deploys. [Publication gate and reveal procedure](docs/publication-and-reveal.md)

The release checks run again on every refresh, so they must pass with any later data. A test must never expect a live price, sent email, archive file or today’s date: use a fixture. `python scripts/rehearse_data_changes.py` runs the release checks on a temporary copy with synthetic later data, and the [Data rehearsal](.github/workflows/data-rehearsal.yml) workflow does so 60 days ahead on every pull request and every Monday.

To preview, run `python -m http.server 8000 --bind 127.0.0.1 --directory site` and open `http://127.0.0.1:8000/`. For full local website + Worker + iPhone testing over trusted Wi-Fi (with disposable local D1 and synthetic GL27 data), run `npm run dev:local-phone` with optional private invitation previews and a separately approved Resend test email. See the [local website & mobile testing guide](docs/local-mobile-testing.md). Inspect generated diffs before staging. Each file in `site/data/` carries `generated_at`, the time its content last changed: rebuilding unchanged inputs leaves every file byte-identical, and the build lists the data files it rewrote. The website footer shows this as “Data last changed”, separately from the time of the market prices.

Run the Worker, frontend, local-phone, and D1-to-Python checks for Phases 5 through 5.7 from the repository root.

```sh
(cd worker && npm run typecheck && npm run test && npm run test:ops && npm run test:frontend && npm run test:local-phone)
python3 -m unittest discover -s scripts/tests -p "test_scoring_integrity.py" -v
python3 -m unittest discover -s scripts/tests -p "test_backups_*.py" -v
python3 -m unittest discover -s scripts/tests -p "test_phase5_*.py" -v
```

The existing scoring script also needs a test-only package. Its first test compares the scorer with the archived GL25 workbook (`archive/historical-sources/GL25/GL Standings 2025.xlsx`), and CI runs it.

```sh
python -m pip install openpyxl
python scripts/tests/test_scoring.py
```

[Scoring checks](docs/scoring-and-rules.md#running-the-scoring-checks).

## Submissions and publishing

GL27 website submissions closed at the exclusive cutoff (2026-12-09 00:00 Eastern), and the commissioner-authorized reveal published the picks on 2026-12-09. `GL27` is now the default (active) season and shows revealed picks, zero locked-in points and projected standings; `GL26` and earlier seasons stay in the season selector. Intake used the Worker at `https://api.molinagentlemen.us`. To pause or roll back intake, follow the [operations runbook](docs/operations-runbook.md#pause-or-roll-back-submissions): the server-side pause comes first, and the frontend change alone is not enough. Keep private rosters, response exports, and unreleased picks outside the public checkout. [Activation record](docs/archive/production-activation-runbook.md).

Picks can only be saved from a contestant’s own private invitation link (decision of 2026-12-04): the Worker rejects every prediction write without a valid link for that contestant, and the Picks tab shows no ballot without one. A lost or exposed link is replaced by a maintainer reissue ([invitation reissue procedure](docs/operations-runbook.md#reissue-a-lost-or-disclosed-invitation)). Link enforcement and migration `0006` have been live in production since 2026-12-05 ([operations log](docs/operations-log.md)).

A maintainer push or merged PR to `main` triggers a build and Pages deployment of `site/`. The daily 21:30 UTC workflow also requests interim Yahoo Finance prices with pinned dependencies, rebuilds, and runs the release checks and a rule-drift comparison with the live API. Only after they pass does a separate job commit refreshed data to `main` and another deploy Pages. Its default fetch skips final seasons. Hourly refresh mode (`PHASE6_HOURLY_PRICES=true` since 2026-12-12 22:25 UTC) runs via non-committing `mode=hourly` workflow dispatch (manual or via the isolated [hourly price scheduler](docs/hourly-price-scheduler.md) once deployed); [market data refresh](docs/operations-runbook.md#market-data-refresh) covers it, the flags and outages. Candidate sports results are read only once a maintainer sets `PHASE6_SPORTS_RESULTS` ([sports and event results](docs/operations-runbook.md#sports-and-event-results)). From GL27 on, a `final` result must be [certified](docs/candidate-results.md). Feature pushes and PRs do not start this workflow. Predictions are published only through the [reveal procedure](docs/publication-and-reveal.md). [Workflow](.github/workflows/refresh-and-deploy.yml) · [Release and recovery](docs/operations-runbook.md#publishing-and-recovery).

Run the season from the [operations runbook](docs/operations-runbook.md) (lifecycle, invitations, pause and rollback, releases, recovery) and record actions in the [operations log](docs/operations-log.md). Installed dependencies, upgrades and security reviews are recorded in [dependencies](docs/dependencies.md). See also [scoring and rules](docs/scoring-and-rules.md), the [prioritized backlog](docs/TODO.md), the [docs index](docs/README.md) and [contributor instructions](AGENTS.md). Finished phase records, including the December 2026 [audit remediation](docs/archive/audit-remediation.md), are in [`docs/archive/`](docs/archive/). Writing for contestants follows the [editorial guide](docs/editorial/STYLE_GUIDE.md).
