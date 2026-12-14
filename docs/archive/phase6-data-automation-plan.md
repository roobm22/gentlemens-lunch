# Phase 6 plan: market and sports data automation (archived)

> **Archived planning record.** Phase 6 (#67–#71, #79) is implemented and merged into `main`. Current procedures live in the [operations runbook](../operations-runbook.md) and open items in the [backlog](../TODO.md). Kept for design history, release settings reference, and outstanding external decisions.

**Status: implemented.** The five pull requests (#67–#71) and the live Kalshi follow-up (#79) are merged into `main`. Robert remains the authority for official results. Automation only proposes values or projections: it never marks a question final or awards points.

This plan replaces the earlier workstream list (6.1–6.8) with five pull requests, each based on the one before. The read-only Kalshi work, proposed separately as workstream 6.8 ([#65](https://github.com/roobm22/gentlemens-lunch/issues/65)), is now PR 6.3.

## Where we started

Phase 5 engineering (website submissions, history, D1 bridge) and the [audit remediation](audit-remediation.md) are complete and in `main`. [#15](https://github.com/roobm22/gentlemens-lunch/issues/15), [#61](https://github.com/roobm22/gentlemens-lunch/issues/61) and Robert’s recovery rehearsal stay open.

As of 2026-12-04, before Phase 6:

- **Markets.** [`fetch_prices.py`](../../scripts/fetch_prices.py) pulls interim quotes from Yahoo Finance (yfinance) once a day at 21:30 UTC. Since GL-11 (#53) it keeps the last valid quote per symbol, records per-symbol `retrieved_at` and refresh status, and uses the oldest retrieval as `as_of`. Final settlement values are typed into `seasons/<ID>/results.json` by hand after checking the official source.
- **Sports and events.** 13 of GL27’s 23 questions (CFP, Super Bowl, coin flip, March Madness, Masters, UCL, Stanley Cup, NBA, Wimbledon, Ryder Cup, World Series, MLB Opening Day, SCOTUS) are entered by hand. Nothing tracks when an event is due.
- **Other questions.** The fed funds rate is entered by hand. Bitcoin settles on MarketWatch at 4:00 pm ET but is tracked from Yahoo’s `BTC-USD`, whose daily close is a different instant. No feed detects corporate actions or listing changes for `aapl`, `spcx`, `ant` and `nvda` (open interpretation “[Corporate actions](../open-rule-interpretations.md#needs-a-ruling)”).
- **Known gaps.** #9 criteria 2–3 (coverage below a threshold marks a projection unavailable; interim quotes never promote a result to final), #20 (every build re-stamped unchanged seasons), #11 (a missing required quote should fail closed), #10 (versioned price-snapshot contract).

## Goals

1. Every market question shows a fresh, sourced interim value, or says clearly that it is stale or unavailable.
2. Every sports and event question has a known due date, and the operator is told when a result is due or overdue.
3. Proposed final values arrive as a reviewable pull request with their source, never as a direct write to `main`.
4. Routine refreshes change only files whose data changed.
5. Where permission allows, contestants see a clearly separate **projected** standings view after the reveal, next to the unchanged official standings.

## Non-goals

- Automatic certification or awarding of points (stays with Robert, #12).
- Any trading, order, account or portfolio functionality.
- Paid data services, new hosting, or new infrastructure without a demonstrated need.
- Changing any GL27 question, deadline, scoring rule or existing prediction.
- Scraping sites whose terms forbid it.

## Approved defaults

| Topic | Default |
| --- | --- |
| Providers | Free providers preferred. A free API key is acceptable if the terms permit the use. No paid services. |
| Refresh | Stocks, indices and commodities hourly during their sessions; Bitcoin hourly, including weekends; fed funds checked daily and again after each FOMC decision. |
| Freshness | Stocks and indices stale after 2 trading hours; commodities after 2 applicable trading hours; Bitcoin after 2 hours; fed funds after 2 business days without a successful check; sports results overdue 24 hours after expected completion. |
| Failures | Keep the last valid observation. Record observation time separately from retrieval time. |
| Corporate actions | No automatic adjustment. Flag for Robert. |
| Bitcoin | The 4:00 pm ET requirement stays. Robert confirms its source. |
| Results | Jack or Robert may review proposed-result PRs. Robert certifies. |
| Kalshi | See [6.3](#63-kalshi-sports-probabilities-and-expected-points). |

## The five pull requests

| PR | Scope | Closes or advances |
| --- | --- | --- |
| 6.1 Data Sources and Deterministic Builds | [Source registry and observation model](../data-sources.md); unchanged site data stays byte-identical across builds. | #20; advances #9, #10, #7 |
| 6.2 Financial Data Reliability and Hourly Updates | Hourly refresh, backup providers, market calendars, per-instrument staleness, coverage rules. | #9, #11 |
| 6.3 Kalshi Sports Probabilities and Expected Points | Expected-points calculations with synthetic tests. Live data, storage and publication stay disabled. [Status](#implemented-and-disabled) | #65 (in part) |
| 6.4 Sports Event Calendar and Result Retrieval | Due dates for every event question; retrieval of results where a free source permits it. | new; advances #12 |
| 6.5 Proposed Results, Certification, Monitoring and Integrated Verification | Proposed-result PRs, certification hand-off, monitoring and an end-to-end check. | #12 (input side), #15 |

### 6.1 Data Sources and Deterministic Builds

- A reviewed [`data_sources.json`](../../data_sources.json) covering every GL27 question, checked by `scripts/sources.py` in the release checks.
- An observation model that derives value, source, times, freshness, availability and validation from today’s `prices.json`.
- A data file’s `generated_at` changes only when its content changes, so a GL27 price refresh leaves closed seasons untouched.
- No new fetching, no schedule change, no scoring change.

### 6.2 Financial Data Reliability and Hourly Updates

- yfinance stays primary. Backup research found **no free market-price source whose terms clearly allow storing and showing the data**; FRED forbids storing it, so the fed funds upper bound is checked on federalreserve.gov instead. The fallback chain accepts a substitute when one is registered ([data sources](../data-sources.md#backup-providers)).
- Per symbol: the provider’s observation time, source and role, apart from the retrieval time. Market calendars drive the trading-hour and business-day thresholds and the closed-market state. The Markets tab shows an inline status button on each card (with a popover for quote/fetch time, source, and freshness details, including per-company details on the Mag 7 card).
- Hourly refresh is built and **on** since 2026-12-12 22:25 UTC (`PHASE6_HOURLY_PRICES` = `true`; [runbook](../operations-runbook.md#market-data-refresh)).
- Splits, missing symbols, possible ticker changes, unusual moves and source disagreements are flagged, never adjusted.
- The market-cap ranking projection already needs all seven caps. Interim values never set `final`.

**Left out of this PR, for a maintainer to decide:**

- *A required value past its threshold failing the release check* (#9, #11). It would block every deployment, including code fixes, for as long as a feed is down, and with the daily schedule values are past their thresholds by design for part of each day. Stale and missing values are warnings in the run summary and badges on the site instead.
- *A coverage threshold for the top-market-cap projection* (#9). No open season asks that question; it needs a scorer change if one does again.

### 6.3 Kalshi Sports Probabilities and Expected Points

#### Gate 0: authorization to use the data

Kalshi’s [Developer Agreement](https://kalshi-public-docs.s3.amazonaws.com/Kalshi-Developer-Agreement.pdf) (v1.1, reviewed 2026-12-05) applies to the public unauthenticated endpoints as well. It limits API use to a member’s own trading (§3), prohibits storing or sharing API data without Kalshi’s prior written authorization (§3.1), prohibits benchmarking or competitive use (§3.5), requires API users to be members (§4.1.1), requires prior written approval for public statements or materials relating to Kalshi or its marks (§6.4), and may change or end access at any time (§2, §5, §8).

**Outcome.** On 2026-12-04 the maintainer confirmed that the written authorization comes from Kalshi staff ([operations log](../operations-log.md)). The document itself stays out of Git.

| Scope point | Covered |
| --- | --- |
| From Kalshi, in writing | Yes (Kalshi staff) |
| Automated hourly read-only retrieval | **Yes. This is the only use it explicitly permits.** |
| Storing observation history, in or out of a public repository | Not stated |
| Publicly showing derived expected points or projected standings | Not stated |
| Publicly showing raw probabilities | Not stated |
| Naming Kalshi as the source | Not stated |
| Attribution, retention or rate conditions | None stated |

**Consequence.** PR 6.3 is limited to provider-independent calculations with synthetic tests. Storage, live retrieval wiring and publication stay disabled until written permission covers them. The minimum clarification needed from Kalshi is permission to store observations, to publish derived values and to name the source. If the authorization is revoked, any dependent job is disabled and any stored observations are deleted as required.

#### Defaults

Configurable settings, not proof that a probability is accurate:

- hourly observations
- accept a market only when its bid/ask spread is at most 5¢
- stale after 3 hours; expired (dropped from projections) after 24 hours
- an event’s winner midpoints must sum to between 0.90 and 1.20
- runner-up tolerance of 2 points
- winner-only coverage is shown as a labelled lower bound and excluded from comparable totals
- the Super Bowl coin flip is excluded
- no odds are shown before the reveal
- no trading

#### API reference (for later; not wired up)

Researched 2026-12-05. Public market data needs no key: `GET /trade-api/v2/series`, `/events?series_ticker=…&with_nested_markets=true` and `/markets?event_ticker=…` on `https://external-api.kalshi.com`. Markets expose bid, ask and last prices, volume, open interest, `status`, `updated_time`, `rules_primary` and `yes_sub_title`. Unauthenticated limits are not published; `429` responses require exponential backoff and bounded retries (§4.3). Hourly load would be about 15 event requests.

#### Market coverage for GL27 sports questions

Researched 2026-12-05; liquidity and open events change. Expected points under the existing rules: `winner_runnerup` is 5 × P(pick wins) + 3 × P(pick is runner-up); `exact` is points × P(pick is the answer).

| Question | Rule | Winner market | Runner-up source | Liquidity then | Verdict |
| --- | --- | --- | --- | --- | --- |
| `super_bowl` | 5 / 3 | `KXSB-27` | `KXNFLAFCCHAMP-27`, `KXNFLNFCCHAMP-27` (finalist = conference champion) | High; spreads 1–2¢ | **Supported** (both tiers) |
| `nba` | 5 / 3 | `KXNBA-27` | `KXNBAEAST-27`, `KXNBAWEST-27` | High | **Supported** |
| `stanley_cup` | 5 / 3 | `KXNHL-27` | `KXNHLEAST-27`, `KXNHLWEST-27` | Winner high; conference moderate, 1¢ spreads | **Supported** |
| `cfp` | 5 / 3 | `KXNCAAF-27` | `KXNCAAFFINALIST-27` (P(final) − P(win)) | Winner high; finalist moderate | **Supported**; free-text picks need reviewed name mapping |
| `march_madness` | 5 / 3 | `KXMARMAD-27` | `KXMARMADROUND-27T2` (title-game qualifiers) | Winner high; title-game market thin (spreads 5–8¢, inconsistent) | **Winner tier only for now** |
| `world_series` | 5 / 3 | `KXMLB-27` | `KXMLBAL`, `KXMLBNL` pennant series; no 2027 event open | Winner moderate | **Winner tier only** until pennant markets open |
| `ucl` | 5 / 3 | `KXUCL-27` | No finalist market found | Moderate | **Winner tier only**; free-text picks |
| `masters` | 5 / 3 | `KXMASTERS` (no 2027 event yet) | No exact second-place market; ties for 2nd all count | — | **Not yet**; winner tier only once listed |
| `wimbledon` | 5 / 3 | `KXWMENSINGLES` / `KXWIMMEN` (no 2027 event yet) | No finalist market seen | — | **Not yet** |
| `ryder_cup` | 3 | `KXPGARYDER-RC27` (USA / Europe / tie) | n/a | Thin (4–5¢ spreads) | **Blocked** on Robert’s tie ruling at the time; ruled 2026-12-09 (a 14–14 tie settles as Europe) and since mapped |
| `sb_coin_flip` | 1 | none | n/a | — | **Excluded** (not a market question) |
| `scotus` | 3 | none matching | n/a | — | **Excluded** |
| `mlb_opening` | 5 / 3 / 1 closest | `KXMLBOPENINGDAY-27` date ladder | n/a | Very thin (22–26¢ spreads) | **Excluded** for now |

Market questions (`sp500`, `gold` and so on) stay on the price feed.

#### Acceptance rules

For each mapped market at each observation:

1. **Price.** Use the bid/ask midpoint when there is an ask below 1 (a missing bid counts as 0), the spread is within the limit and volume or open interest reaches a floor. Otherwise the market is **low-liquidity** or **wide-spread** and has no usable probability; the last trade price is not a fallback.
2. **Event coverage.** A winner event is usable only if every GL27 choice (or every revealed free-text pick) maps to exactly one market and the midpoints sum within the band. Midpoints are then normalized to sum to 1; finalist events to 2. An outcome with a midpoint that fails only the spread or liquidity rule counts toward the sum but has no value of its own; an outcome with no midpoint and no settlement makes the event incomplete, and an incomplete event is never normalized.
3. **Runner-up.** P(runner-up) = P(finalist) − P(win). A negative result beyond the tolerance marks the tier **inconsistent**; a smaller negative is clipped to 0.
4. **Age.** Past the stale limit an observation is **stale**; past the expiry limit the question drops out of projections.
5. **Event state and settlement.** A market settled or determined **no** is an exact 0, and in a finalist event **yes** is an exact 1; both are labelled as market settlement, not official. Once a winner or answer market settles yes, or the event date has passed, the question shows “awaiting official result” until a certified result is in `results.json`. A closed but unsettled market has no price: it is neither 0 nor 1.

Any failure makes that question, tier or pick **unavailable**, which is distinct from 0. Exact rules: [market probabilities](../data-sources.md#market-probabilities).

**Totals.** A settled question counts its actual points from the existing scorer and ignores market data. An unsettled question with every tier available contributes Σ tier points × probability (a Super Bowl pick with P(win) 0.23 and P(runner-up) 0.14 is 5 × 0.23 + 3 × 0.14 = 1.57). A question with only some tiers is **partial**: a labelled lower bound, excluded from the projected total. Unavailable, excluded, unmapped or ambiguous picks are excluded and listed. Each contestant’s view separates actual points, expected remaining, projected total, coverage and the oldest observation used, and contestants with different coverage are marked as not directly comparable. The calculation is in Python only ([`expected_points.py`](../../scripts/expected_points.py)), next to the scorer; the site displays its output and computes nothing. Any future JavaScript implementation must match it on shared fixtures.

A reviewed mapping file (question → event tickers, choice → market ticker) is validated against each market’s settlement wording: same season and event, every choice mapped once, no market mapped twice. Free-text picks map through the existing alias rules only, and an unmatched pick is excluded and flagged, never guessed. Market settlement is never a source for an official result.

#### Privacy rules

A contestant’s expected points, together with public market prices, would reveal their pick. Therefore:

- No per-contestant projection, total, rank, coverage count or aggregate is computed for publication, logged or cached until the season is **revealed** under the existing publication gate (#3, GL-02), and the gate refuses any projection artifact for an unrevealed season.
- A probability job never reads predictions or any participant table.
- Projections combine already-public revealed picks with public probability data. The Worker never joins probabilities with predictions.
- No odds are shown before the reveal.

#### Implemented and disabled

**Implemented**, with synthetic tests and no network call ([rules](../data-sources.md#market-probabilities)):

- provider-neutral quality rules, event normalization and runner-up derivation ([`probabilities.py`](../../scripts/probabilities.py))
- the mapping format and validator ([`market_map.py`](../../scripts/market_map.py)) and a GL27 draft with coverage classes only
- expected points, coverage, the common set and rank suppression ([`expected_points.py`](../../scripts/expected_points.py))
- the reveal gate on every contestant-level calculation, and publication checks for projections
- a build step and dormant Market odds UI (a Standings leader-card sheet and inline Picks chips, with no extra tab) ([plain explanation](../expected-points.md))
- a pure converter from one market object to a quote ([`kalshi_adapter.py`](../../scripts/kalshi_adapter.py)); its field names are unconfirmed

**Disabled or absent, and why:**

| Feature | State | Reason |
| --- | --- | --- |
| Live retrieval | no HTTP client, schedule or Worker cron; `retrieval` flag off | Permitted hourly, but without permission to store or publish there is nothing to do with the data, and this PR is limited to offline work by maintainer direction |
| Stored observations | no D1 table or migration; no snapshot is produced | Storage is not covered |
| Projections on the site | the build writes no file, so neither the Market odds sheet nor the Picks chips appear | Publishing derived values is not covered |
| Raw probabilities | no code displays them; no public endpoint | Not covered |
| Naming the source | no label; the release check refuses the name on the site | Not covered |
| GL27 choice-to-market rows | none; every entry `verified: false` | Needs authorized data. Whether market identifiers may sit in a public file is itself unanswered |

How each flag is enforced: [data use permissions](../data-sources.md#data-use-permissions). How to set up or remove: [operations runbook](../operations-runbook.md#expected-points).

Where the build differs from the rules above: stale values (past 3 hours) are still used, with a warning, until they expire at 24 hours. A market that is closed but not yet settled leaves its whole event incomplete, including picks already settled elsewhere in it, until it settles.

#### Outstanding authorization requirements

Needed from Kalshi, in writing, before the matching feature may be switched on:

1. **Storage.** Keeping observations: where, for how long, and whether in a public repository or its CI artifacts, backups and exports. Needed even for a single latest snapshot.
2. **Public display of derived values.** Per-contestant expected points and projected standings on a public site. State that this includes values on a single question (a winner-only lower bound or a yes/no question), from which the underlying probability can be worked out.
3. **Public display of raw probabilities** (optional; nothing is built to show them).
4. **Name attribution.** Naming Kalshi on the site or in public materials (Developer Agreement §6.4), including this public repository, which already names it in documentation.
5. **Terms.** Any retention or deletion, attribution, rate-limit, key or membership requirement (§4.1.1), and confirmation that this use is not treated as competitive or benchmarking use (§3.5).

**Open question for the maintainers to put to Kalshi: derived values can disclose raw probabilities.** Some published values can be worked backwards: a winner-only lower bound divided by its points is the winner probability; a yes/no or other single-tier (`exact`) value divided by its points is that answer’s probability; a total or expected-remaining figure that rests on one question is that question’s value; and a runner-up question’s expected value is a known combination of two probabilities, which comparing contestants or hours may separate. Settlement labels also show how a market settled. These values are normalized, not the quoted prices, but permission to publish derived values (`publish_derived`) may in effect disclose raw probabilities, which is a separate use (`publish_raw`, item 3). Ask whether permission for item 2 covers this, or whether item 3 or a restriction (rounding, minimum number of questions, no single-question values) is required. The build’s gating does not account for it.

#### Proposed storage design, blocked on authorization

Not built. No migration or cron exists.

- A read-only, GET-only hourly Cloudflare Worker cron over the mapped events, with exponential backoff and bounded retries. No order, portfolio, balance or authenticated call (enforced by test).
- A **separate D1 database** for observations (not a table beside submissions: a D1 binding can read the whole database), with one table, for example `market_observations` (`batch_id`, `market_id`, `bid`, `ask`, `last_price`, `volume`, `open_interest`, `status`, `provider_updated_at`, `retrieved_at`). The job gets no binding to the submissions database, so no query can join the two.
- Retention: the shortest the permission allows; as a starting proposal only the latest complete batch, deleting older rows in the same transaction that adds a new one. No history unless specifically permitted.
- Deletion on revocation: stop the cron, delete the rows or drop the table, remove published files, and cover D1 exports, backups and Time Travel, which can restore deleted rows for a limited window.
- Delivery to the build: the latest batch is written to the ignored `probability_snapshot.json` inside the CI run and never committed.
- Recovery: market data is disposable (the next run replaces it). It is **never** a reason to restore the submissions database, and with two databases a restore of one cannot rewind the other. Leave the market database out of `backup-d1.mjs` exports and the archives unless the permission allows copies. After any Time Travel restore of it, repeat any deletion the permission required, since a restore can bring deleted rows back.
- Production database, migration and release need the usual approval and a Time Travel bookmark.

### 6.4 Sports Event Calendar and Result Retrieval

- A calendar of expected completion dates for every event question, starting from the registry; a result is overdue 24 hours after expected completion.
- A scheduled job reports what is due or overdue (one issue, with no values and no picks).
- Retrieval of results only from sources whose terms permit it, recording the source link and retrieval time. Free-text and ambiguous outcomes are flagged “Robert to rule”.

**Built, and off until a maintainer enables it** ([details](../data-sources.md#sports-events), [runbook](../operations-runbook.md#sports-and-event-results)):

- the [event calendar](../data-sources.md#event-calendar) for all 13 event questions, with sources and date status
- the Schedule tab’s states and clearly labelled candidates
- candidate retrieval for seven questions from third-party APIs; the other six are manual
- candidates, flags and last checks in `seasons/<ID>/event_status.json`, behind `PHASE6_SPORTS_RESULTS`
- the event-state map for expected points

**Differs from the plan, or left:**

- No GitHub issue is opened. Due and overdue results appear as run warnings and in the summary; an alert path is 6.5 (#15). The workflow gains no new permission.
- No official league source permits automated retrieval, so every candidate comes from a third party and needs Robert’s check against the official source.
- No provider key is registered and no live response has been checked.
- For maintainers and Robert: whether to register the keys; the Champions League date (UEFA: 5 June; `season.json`: 29 May); the dates still unannounced (NBA Finals, World Series).

### 6.5 Proposed Results, Certification, Monitoring and Integrated Verification

- A job drafts a `results.json` change on a branch with its source and retrieval time and opens a PR. Jack or Robert may review it; Robert certifies. Nothing is written to `main` directly.
- Refresh status and staleness appear in one place (workflow summary and the Markets tab note), and failures raise the alert path agreed in #15.
- An end-to-end verification of the whole chain on synthetic data.

**Built; both new jobs are off until a maintainer enables them** ([gates](../operations-runbook.md#automation-gates), [certification](../candidate-results.md)):

- certification required for `"final"` results of seasons after GL26, on every path that can publish points, with a pull request check and CODEOWNERS
- `"proposed"` read as absent by the scorer and archives (before this, a proposed entry reached projected standings and the site)
- proposed-result pull requests behind `PHASE6_RESULT_PROPOSALS`
- the Operations status report and rolling issue behind `PHASE6_MONITORING`
- per-job write permissions and a workflow safety suite

**Differs from the plan, or left:**

- The alert path is one GitHub issue. #15 still needs a named responder, and editing the issue notifies nobody. Results that need Robert @mention him in a comment, and result pull requests request his review ([How Robert hears about a result](../candidate-results.md#how-robert-hears-about-a-result)).
- The pull request check is not binding until branch protection requires it (#13).
- Free-text questions and events with open notes are never proposed; they are certified by hand.

**Integrated verification, built:**

- one synthetic season through the whole chain ([`test_phase6_integration.py`](../../scripts/tests/test_phase6_integration.py)), with mocked providers; no live provider, GitHub or production system was used
- [backup and recovery compatibility](../backup-and-snapshots.md#6-phase-6-data); monthly backups now keep the price provenance fields
- the [runbook entry point](../operations-runbook.md#start-here-running-the-seasons-data) and the [release plan](#release-plan), which has not been executed

## Safety and privacy rules

- Jobs read public data only. No job reads predictions, private D1 tables or contestant details.
- Jobs that change results write to a branch and open a PR. Only price files keep the existing checksummed write-back to `main`.
- Hidden picks stay hidden: the publication gate (#3, GL-02) runs unchanged on every build and is extended to projections.
- No market probability is ever used to certify a result or award points.
- A needed API key is stored as a secret scoped to the one job, after maintainer approval. The registry records only its name.

## Testing

- Offline fixtures for each provider adapter, with no network in CI. Kalshi fixtures are synthetic.
- Staleness, partial-coverage, low-liquidity, inconsistent-tier, ambiguous-mapping and provider-outage cases.
- Byte-stability: two builds with unchanged data write nothing.
- The existing scoring regression and publication-gate suites stay green.

## Still open

- Robert: corporate actions and listing changes, the official source for `scotus`, and the other [open rule interpretations](../open-rule-interpretations.md). (The Bitcoin source was ruled 2026-12-12.)
- Kalshi: written permission for storage. Publication of derived values and naming were permitted on 2026-12-09 ([operations log](../operations-log.md)).
- The Yahoo Finance terms risk was accepted by the maintainer on 2026-12-09.

## Release plan

**Executed:** #67–#71 and #79 are merged; hourly prices were enabled on 2026-12-12; the other variables are unset. Kept as the reference for what remains. Merging, changing a setting, adding a secret or enabling a job each needs the maintainer’s authorization. Record each in the [operations log](../operations-log.md).

### Merge order and retargeting

Five stacked pull requests: [#67](https://github.com/roobm22/gentlemens-lunch/issues/67) (6.1, base `main`), [#68](https://github.com/roobm22/gentlemens-lunch/issues/68), [#69](https://github.com/roobm22/gentlemens-lunch/issues/69), [#70](https://github.com/roobm22/gentlemens-lunch/issues/70), then the 6.5 pull request on #70’s branch. [#66](https://github.com/roobm22/gentlemens-lunch/issues/66), an earlier revision of this plan, is not part of the stack and edits the same files: close it unmerged.

**Merge policy: create a merge commit.** Do not squash or rebase: that rewrites commits the next branch is built on, which then shows them again and can conflict. Merge bottom-up, and only into `main` (the audit lesson: #52–#54 were merged into stacked bases).

For #67, then #68, #69, #70 and 6.5:

1. Not for #67: change the base to `main`. Check that only that pull request’s commits remain.
2. Wait for CI on the retargeted pull request: both **Worker & D1 CI** jobs, and for 6.5 also **Result certification**. If `main` has moved (the daily refresh commits to it), merge `main` into the branch first. On a conflict in `prices.json` or `site/data/`, keep `main`’s `prices.json`, run `python3 scripts/build.py`, commit, and wait for CI again. Avoid straddling the 21:30 UTC refresh.
3. Merge with a merge commit.
4. Wait for **Refresh prices and deploy site** on `main` to pass (build and deploy; commit is skipped on a push). Run the [smoke tests](#production-smoke-tests). Confirm `git fetch && git merge-base --is-ancestor <PR head> origin/main`. Log the merge commit.
5. Keep the merged branch until the next pull request has been retargeted.

**Timing.** Submissions are open until `2026-12-09T05:00:00Z`, and every merge redeploys the page that holds the ballot (`site/app.js` changes; `submissions.js`, `config.js` and the Worker do not). Prefer merging after the cutoff. If before, check the ballot with an invitation link after each merge.

### What the release needs and does not need

| Item | State |
| --- | --- |
| Database migrations | **None** (`git diff origin/main..HEAD --stat -- worker/migrations` is empty) |
| Worker release | **None** (the same for `worker/src`; `worker/scripts` changes are local rehearsal tooling and tests; Wrangler config is unchanged) |
| Python dependencies | Unchanged |
| New secrets | None required |

**Takes effect on merge, with no variable:** the daily refresh runs the new fetcher (6.2); the new Markets and Schedule details; unchanged data files stay byte-identical; the certification rule for GL27 `"final"` results and the certification check on pull requests (6.5; GL27 has no results yet); price provenance in monthly backups; CODEOWNERS (advisory until branch protection).

### Optional secrets

Adding a key accepts that provider’s terms ([verdicts](../data-sources.md#result-sources-and-terms)): decide per provider. Without a key its events stay manual.

| Secret | Questions | Condition to accept |
| --- | --- | --- |
| `CFBD_API_KEY` | `cfp`, `march_madness` | no raw feed; may not be presented as official; shared monthly quota |
| `BALLDONTLIE_API_KEY` | `super_bowl`, `nba`, `world_series`, `mlb_opening` | not the sole basis to settle a wager |
| `FOOTBALL_DATA_API_KEY` | `ucl` | attribution; after cancelling, its data may no longer be referred to |

### Repository variables

All off by default; only the exact value `true` turns one on. Suggested order, each verified before the next ([gates](../operations-runbook.md#automation-gates)):

| Order | Variable | Prerequisites |
| --- | --- | --- |
| 1 | `PHASE6_MONITORING` | 6.5 merged. Gives visibility before anything else runs |
| 2 | `PHASE6_SPORTS_RESULTS` | the terms and key decisions above; check each provider’s first real read by hand |
| 3 | `PHASE6_RESULT_PROPOSALS` | sports results verified; certifier account confirmed; Actions allowed to create pull requests; branch protection preferably in place |
| 4 | `PHASE6_HOURLY_PRICES` | **the Yahoo Finance terms decision first**; one successful daily run since the merge (#61) |

### Repository settings

- **Actions may create pull requests** (Settings → Actions → General): needed only for proposals. Read [what it permits](../candidate-results.md#what-the-gate-does-and-does-not-prevent).
- **Automatically delete head branches:** preferred for proposals, but turn it on only after the five merges.
- **Branch protection** ([#13](https://github.com/roobm22/gentlemens-lunch/issues/13)): after the five merges, using the [settings list](../candidate-results.md#what-the-gate-does-and-does-not-prevent). The refresh, snapshot and backup workflows push to `main` and need a bypass; confirm their next scheduled runs succeed.

### Scheduled jobs and Pages

- Schedules run from `main` only. After the merges the daily refresh (21:30 UTC) runs the new code; the hourly (:17), proposal (22:45) and status (13:15) schedules appear as skipped runs until their variables are set. GitHub disables schedules after 60 days without repository activity.
- Pages publishes automatically on merge. No Pages, DNS or Cloudflare setting changes.

### Production smoke tests

After each merge; the last five apply once the matching part is in.

- [ ] Every job of the deployment run succeeded.
- [ ] `https://molinagentlemen.us/` loads on a phone and a computer, with no console errors.
- [ ] GL26 standings and title unchanged (Bob 45, Pablo 45; Bob holds the title). Hall of Champions unchanged.
- [ ] Before the GL27 reveal, no pick is public. This prints a count only, and must print `0`: `curl -s https://molinagentlemen.us/data/GL27.json | python3 -c "import json,sys; print(sum(v not in (None,'') for c in json.load(sys.stdin)['categories'] for v in c['picks'].values()))"`
- [ ] `curl -s -o /dev/null -w '%{http_code}' https://molinagentlemen.us/data/GL27-projections.json` prints `404`, and no Market odds button, sheet or Picks chips appear.
- [ ] `curl -s https://api.molinagentlemen.us/health` is healthy. Before the cutoff, one contestant’s own link still opens their ballot (submit nothing for the test).
- [ ] Markets tab: each quote shows source, time and a freshness badge.
- [ ] Schedule tab: event dates and states, and nothing marked “Official result”.
- [ ] After the next 21:30 UTC run: the commit job succeeded and changed only `prices.json` and `site/data/`; the deployed `data/prices-GL27.json` has a new `refresh.attempted_at`.
- [ ] After 6.5: a pull request shows **Result certification** passing.
- [ ] After each variable: dispatch that workflow from `main` and read its summary.

### Rollback

**Turn off first** (delete the variable), then revert merge commits **newest first** in a pull request (`git revert -m 1 <merge>`); merging it redeploys Pages. Never revert a part while a later one that depends on it remains. No database or Worker rollback is involved. These rollbacks have not been rehearsed.

| Part | Turn off | Also, before or after the revert |
| --- | --- | --- |
| 6.5 | `PHASE6_RESULT_PROPOSALS`, `PHASE6_MONITORING` | **First remove any `"proposed"` entry from `results.json`: the older scorer shows it in projected standings.** Close proposal pull requests and the status issue. Drop **Result certification** from required checks, or the revert waits for a check that no longer exists. Certification blocks can stay: the older scorer ignores them |
| 6.4 | `PHASE6_SPORTS_RESULTS` | Delete the secrets; remove football-data.org data as its terms require |
| 6.3 | nothing is on | none |
| 6.2 | `PHASE6_HOURLY_PRICES` | check the next daily run; the added `prices.json` fields remain |
| 6.1 | nothing is on | none |

### Outstanding external decisions

| Decision | Who | Holds up |
| --- | --- | --- |
| Kalshi written permission: storage, derived values (including what they disclose), raw values, naming | Maintainers, with Kalshi | **Partly resolved 2026-12-09:** read-only retrieval, derived values and naming permitted; storage and raw values still not ([list](#outstanding-authorization-requirements)) |
| API keys and acceptance of their terms | Maintainer | automated candidates |
| Yahoo Finance terms | Maintainers | **Resolved 2026-12-09:** risk accepted for interim display |
| Bitcoin 4:00 pm ET settlement source | Robert | **Resolved 2026-12-12:** MarketWatch daily close, Coinbase at 4:00 pm ET as fallback |
| Corporate actions and listing changes | Robert | settling `aapl`, `spcx`, `ant`, `nvda` |
| Ryder Cup tie | Robert | **Resolved 2026-12-09:** a 14–14 tie settles as Europe |
| Other [open rulings](../open-rule-interpretations.md) (cancellations, Fed timing, no MLB season, ranking source, Supreme Court conditional retirement) and the official `scotus` source | Robert | settling those questions |
| Champions League date (UEFA: 5 June; season file: 29 May) and Stanley Cup date (latest possible 19 June; season file: 15 June) | Robert | **Resolved 2026-12-09:** season file updated to 5 June and 19 June (PR #78) |
| Confirm `roobm22` is Robert’s account | Maintainers | **Resolved 2026-12-09** |
| Independent recovery and release rehearsal ([#15](https://github.com/roobm22/gentlemens-lunch/issues/15)) | Robert | closing #15 |
| Branch protection ([#13](https://github.com/roobm22/gentlemens-lunch/issues/13)) | Repository owner | the certification check being binding |
| Reveal approver ([#27](https://github.com/roobm22/gentlemens-lunch/issues/27)) | Maintainers | **Resolved 2026-12-09:** Robert authorized the GL27 reveal |
| HSTS ([#64](https://github.com/roobm22/gentlemens-lunch/issues/64)) | Zone owner | nothing in this release |
| Production migration approval | none needed | |
| Enabling scheduled jobs | Maintainer | each automation |
| Final merge and deployment authorization | Maintainer | the release |

### Known limit and proposed follow-up

The certification gate covers files, builds, archives and the scoring bridge. It does **not** cover the D1 `historical_*` rows that the Worker’s results API (`/api/competitions/<ID>/results`) serves. Repository tooling writes those only for GL16–GL26, and the website does not call that endpoint. **Proposed follow-up (no issue created):** have the Worker refuse to serve results for a season after GL26 that carry no certification. It needs a Worker release.
