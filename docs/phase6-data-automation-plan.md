# Phase 6 plan: market and sports data automation

**Status: proposed, not approved.** No Phase 6 code is written until the maintainer approves this plan. Robert remains the authority for official results. Automation only proposes values or projections; it never marks a question final or awards points.

Revised 2026-12-05 to add read-only Kalshi expected points (workstream 6.8).

## Where we are

- **Markets.** `scripts/fetch_prices.py` pulls interim quotes from Yahoo Finance (yfinance) once a day at 21:30 UTC (`refresh-and-deploy.yml`). Since GL-11 (#53) it keeps the last valid quote per symbol, records per-symbol `retrieved_at` and refresh status, and uses the oldest observation as `as_of`. Final settlement values are typed into `seasons/<ID>/results.json` by hand after checking the official source.
- **Sports and events.** 13 of GL27's 23 questions (`winner_runnerup` and `exact` types: CFP, Super Bowl, coin flip, March Madness, Masters, UCL, Stanley Cup, NBA, Wimbledon, Ryder Cup, World Series, SCOTUS) are entered by hand in `results.json`. Nothing tracks when an event is due, so a result can sit unrecorded. The site shows no forward-looking projection.
- **Other closest-value questions.** Fed funds rate and MLB Opening Day are entered by hand. Bitcoin settles on MarketWatch at 4:00 pm ET but is tracked from Yahoo's `BTC-USD`, whose daily close is a different instant. No feed detects corporate actions or listing changes for `aapl`, `spcx`, `ant` and `nvda` (open interpretation 4).
- **Known gaps (open issues).** #9 criteria 2–3 (coverage below threshold marks a projection unavailable; interim quotes never promote a result to final), #20 (unchanged seasons are re-stamped by every build), #11 (missing required quote should fail closed), #10 (versioned price-snapshot contract).

## Goals

1. Every market question shows a fresh, sourced interim value, or says clearly that it is stale or unavailable.
2. Every sports and event question has a known due date, and the operator is told when a result is due or overdue.
3. Proposed final values arrive as a reviewable pull request with their source, never as a direct write to `main`.
4. Routine refreshes change only files whose data changed.
5. After the reveal, contestants see a clearly separate **projected** standings table based on market-implied probabilities, next to the unchanged official standings.

## Non-goals

- Automatic certification or awarding of points (stays with Robert, #12).
- Any trading, order, account or portfolio functionality. The Kalshi integration is read-only.
- Paid data subscriptions, new hosting, or new infrastructure without a demonstrated need.
- Changing any GL27 question, deadline, scoring rule or existing prediction.
- Scraping sites whose terms forbid it.

## Workstreams

| # | Workstream | Deliverable | Closes or advances |
| --- | --- | --- | --- |
| 6.1 | Source inventory | A `data_sources` block per question in `season.json` (or a sidecar file): provider, symbol or event ID, settlement source, settlement instant, fallback. Validated by `rule_config.py`. | #9, #10, #7 |
| 6.2 | Market feed hardening | Provider adapter interface with yfinance as primary and one free fallback per asset class (e.g. FRED for the fed funds target, a public crypto index for Bitcoin). Per-symbol staleness thresholds; a required symbol past its threshold fails the release check (fail closed) while the site keeps showing the last good value labelled stale. | #9, #11 |
| 6.3 | Coverage and projection rules | Top-market projection (`mag7` ranking) marked unavailable below a coverage threshold; optional versus required symbols defined; interim quotes can never set `final`. | #9 criteria 2–3 |
| 6.4 | Stable rebuilds | `generated_at` only changes when a season's computed content changes; closed seasons and the index stay byte-identical across routine refreshes. | #20 |
| 6.5 | Sports and event calendar | A schedule of due dates for each event question; a daily job opens or updates one "results due" issue listing overdue items (no values, no picks). | new |
| 6.6 | Proposed results PRs | For events with a reliable free structured source, a scheduled job drafts a `results.json` change on a branch with the source link and retrieval time, and opens a PR for review. Free-text and ambiguous outcomes are flagged "Robert to rule", never auto-filled. Kalshi settlement is **not** a source for this. | #12 (input side) |
| 6.7 | Monitoring | Refresh status and staleness surfaced in one place (workflow summary plus the existing Markets tab note); a failed or partial refresh raises the alert path agreed in #15. | #15 |
| 6.8 | Kalshi expected points | Read-only hourly probabilities for GL27 sports questions, probability-weighted expected points under the existing scoring rules, and a separate projected standings view after the reveal. Details below. | new (#65) |

## 6.8 Kalshi expected points

### Gate 0: confirm the data-use authorization (blocks all 6.8 work)

Kalshi's public [Developer Agreement](https://kalshi-public-docs.s3.amazonaws.com/Kalshi-Developer-Agreement.pdf) (v1.1, the copy linked from Kalshi's API docs) says that using the API, including the public unauthenticated endpoints, accepts the agreement, and that:

- API use is "expressly limited to facilitating a member's own trading" (§3);
- collecting, caching, aggregating or storing API data is prohibited except for one's own trading, and the data may not be shared with third parties "in any manner without prior written authorization from Kalshi" (§3.1);
- access for "benchmarking or competitive purposes" is prohibited (§3.5);
- API users must be Kalshi members (§4.1.1);
- public statements or materials relating to Kalshi or its marks need Kalshi's prior written approval (§6.4);
- Kalshi may change the agreement, rate limits or the API, or end access, at any time (§2, §5, §8).

The maintainer reports written consent to use Kalshi data for expected points. **The repository maintainers have not yet reviewed that consent**, so this plan treats it as unverified. Before any 6.8 code is merged, a maintainer confirms privately (no copy of the consent in Git) that it:

1. comes from KalshiEx LLC (or an authorized Kalshi representative), in writing, and is not superseded;
2. covers **automated hourly retrieval** and **storing** observation history;
3. covers **public display** on molinagentlemen.us of derived values (expected points, projected standings) and, separately, of raw probabilities;
4. covers keeping data in a **public** repository, or confirms raw observations must stay out of Git (this plan assumes they stay out);
5. covers using the **Kalshi name** for source attribution on the site;
6. states any required attribution text, disclaimer, retention limit, rate limit, or member/API-key requirement, and its duration and revocation terms.

Record the outcome (date, scope, who verified, no private text) in `docs/operations-log.md`. If any point is not covered, the dependent feature is cut, not worked around. If the authorization is revoked, the job is disabled and observations are deleted as required.

### API and limits (researched 2026-12-05)

- **Endpoints:** public market data needs no key: `GET /trade-api/v2/series`, `/events?series_ticker=…&with_nested_markets=true`, `/markets?event_ticker=…` on `https://external-api.kalshi.com` (the older `api.elections.kalshi.com` host also serves it). Markets expose `yes_bid_dollars`, `yes_ask_dollars`, `last_price_dollars`, `volume_fp`, `volume_24h_fp`, `open_interest_fp`, `status`, `updated_time`, `rules_primary` and `yes_sub_title`.
- **Limits:** authenticated reads use a token bucket (Basic tier 200 tokens/s, most requests 10 tokens). Unauthenticated requests have separate, unpublished limits. Kalshi requires exponential backoff on `429` and bounded retries (§4.3).
- **Planned load:** about 15 event requests per hour (one per mapped event, nested markets). That is far below any limit. No WebSocket, orderbook or authenticated endpoint is needed unless the authorization requires a member key.

### Market coverage for GL27 sports questions (checked 2026-12-05)

Expected points under the existing rules: `winner_runnerup` is 5 × P(pick wins) + 3 × P(pick is runner-up); `exact` is points × P(pick is the answer).

| Question | Rule | Winner market | Runner-up source | Liquidity today | Verdict |
| --- | --- | --- | --- | --- | --- |
| `super_bowl` | 5 / 3 | `KXSB-27` | `KXNFLAFCCHAMP-27`, `KXNFLNFCCHAMP-27` (finalist = conference champion) | High; spreads 1–2¢ | **Supported** (both tiers) |
| `nba` | 5 / 3 | `KXNBA-27` | `KXNBAEAST-27`, `KXNBAWEST-27` | High | **Supported** |
| `stanley_cup` | 5 / 3 | `KXNHL-27` | `KXNHLEAST-27`, `KXNHLWEST-27` | Winner high; conference moderate, 1¢ spreads | **Supported** |
| `cfp` | 5 / 3 | `KXNCAAF-27` | `KXNCAAFFINALIST-27` (P(final) − P(win)) | Winner high; finalist moderate | **Supported**; free-text picks need reviewed name mapping |
| `march_madness` | 5 / 3 | `KXMARMAD-27` | `KXMARMADROUND-27T2` (title-game qualifiers) | Winner high; title-game market thin (spreads 5–8¢, prices inconsistent) | **Winner tier only for now**; runner-up unavailable until liquidity checks pass |
| `world_series` | 5 / 3 | `KXMLB-27` | AL/NL pennant series exist (`KXMLBAL`, `KXMLBNL`) but no 2027 event is open | Winner moderate | **Winner tier only** until pennant markets open |
| `ucl` | 5 / 3 | `KXUCL-27` | No finalist market found | Moderate | **Winner tier only**; free-text picks |
| `masters` | 5 / 3 | `KXMASTERS` (no 2027 event yet) | No exact-second-place market; ties for 2nd all count | — | **Not yet**; winner tier only once listed |
| `wimbledon` | 5 / 3 | `KXWMENSINGLES` / `KXWIMMEN` (no 2027 event yet) | Finalist market not seen | — | **Not yet** |
| `ryder_cup` | 3 | `KXPGARYDER-RC27` (USA / Europe / tie) | n/a | Thin (4–5¢ spreads) | **Blocked** on Robert's tie ruling (open interpretation 2); then P(Europe) includes the tie if the holder retains |
| `sb_coin_flip` | 1 | none | n/a | — | **Not a market question.** Optional fixed 50% "fair coin" assumption, labelled as an assumption, if approved |
| `scotus` | 3 | none matching (only confirmation-count markets through 2029) | n/a | — | **Excluded** (no equivalent market) |
| `mlb_opening` | 5 / 3 / 1 closest | `KXMLBOPENINGDAY-27` date ladder | n/a | Very thin (22–26¢ spreads) | **Excluded** for now; would need a full distribution and every contestant's pick |

Market and financial questions (`sp500`, `gold`, etc.) stay on the existing price feed and are out of scope for 6.8.

### How a probability is accepted

For each mapped market, at each hourly observation:

1. **Price.** Use the bid/ask midpoint when both sides exist and the spread is at most the threshold (proposal 5¢). Otherwise the market is **low-liquidity** and has no usable probability. The last trade price is stored but not used as a fallback.
2. **Event coverage.** A winner event is usable only if every GL27 choice (or every revealed free-text pick) maps to exactly one market, and the sum of midpoints falls within a sanity band (proposal 0.90–1.20). Midpoints are then normalized to sum to 1. Finalist events normalize to 2.
3. **Runner-up.** P(runner-up) = P(finalist) − P(win). A negative result beyond a tolerance (proposal 2 points) marks the tier **inconsistent**; a small negative is clipped to 0.
4. **Staleness.** An observation older than 3 hours is **stale**. After 24 hours without a fresh observation the question drops out of projections.
5. **Event state.** When a market is closed, determined or settled, or the event date has passed, Kalshi data for that question stops being used. The question shows "awaiting official result" until Robert's certified result is in `results.json`.

Any failure makes that question, tier or pick **unavailable**. Unavailable is a distinct state, never 0.

### Expected points (computed only after the reveal)

For each contestant and question:

- **Settled question** (certified in `results.json`): actual points from the existing scorer. Expected remaining = 0. Kalshi is ignored.
- **Unsettled, all tiers available:** expected remaining = Σ tier points × P(tier). Example: a Super Bowl pick with P(win) 0.23 and P(runner-up) 0.14 is 5 × 0.23 + 3 × 0.14 = 1.57.
- **Unsettled, some tiers unavailable** (e.g. World Series runner-up): the question is **partial**. Its winner-tier value is shown as a labelled lower bound but is **excluded** from the projected total.
- **Unavailable, excluded, unmapped or ambiguous pick:** excluded from the projected total and listed.

Per contestant the view shows **Actual points** (official, from the existing scorer), **Expected remaining**, **Projected total** = actual + expected remaining, and **Coverage** (e.g. "7 of 13 unsettled questions"), plus the oldest observation time used. Because exclusions are listed rather than imputed, contestants with different coverage are flagged as not directly comparable.

A Python reference implementation lives next to the scorer (`glcore.py`), with a matching JavaScript implementation for the site and parity tests on shared fixtures.

### Privacy: no leakage of unrevealed picks

A contestant's expected points, together with public market prices, would reveal their pick. Therefore:

- No per-contestant projection, total, rank, coverage count or aggregate is computed for publication, logged or cached until the season is **revealed** under the existing publication gate (#3, GL-02). The gate is extended to refuse any projection artifact for an unrevealed season.
- The probability job never reads predictions or any D1 participant table. It only stores market observations.
- Projections are computed client-side from the already-public revealed picks in `data/GL27.json` and the public probability snapshot, or by the build after the reveal. The Worker never joins probabilities with predictions.
- Before the reveal the site may show market probabilities per team (no contestant data), if the authorization allows public display of raw probabilities.

### Architecture (proposed)

- **Fetcher:** a Cloudflare Worker Cron Trigger on the existing Worker, hourly, read-only GETs to the public API with backoff, a bounded retry count and a descriptive User-Agent with no personal data. No API key unless the authorization requires one; if it does, it is a Worker secret.
- **Storage:** an additive D1 table `market_probability_observations` (source, series, event and market tickers, mapped question and choice, bid, ask, last price, volume, open interest, Kalshi `updated_time`, `observed_at`, HTTP status, acceptance state and reason). It has no foreign key to predictions or participants. Retention: hourly rows for 30 days, then one row per market per day, within whatever retention the authorization allows. Raw observations are not committed to Git.
- **Publication:** a public read endpoint, `GET /api/competitions/GL27/market-probabilities`, returns accepted per-question, per-choice probabilities with `observed_at`, source and state. It returns no picks. The site's new **Projections** view is separate from the official standings, labelled "Projection from Kalshi market prices: not official; points are awarded only from certified results", and shows the coverage and timestamps.
- **Mapping:** a reviewed file `seasons/GL27/kalshi_map.json` maps question → event tickers (winner, finalist) and choice or canonical name → market ticker. Changes go through a PR. A validator checks that each market's `rules_primary` matches the GL27 settlement wording (same season and event), every choice maps once, and no market maps twice. Free-text picks map through the existing alias rules only. An unmatched or ambiguous pick is excluded and flagged, never guessed.
- **Alternative** if a Worker cron is not wanted: an hourly GitHub Action deploying the probability snapshot without committing. This costs about 24 Pages deploys a day and keeps no history, so it is not recommended.

### Acceptance criteria (6.8)

- [ ] Gate 0 recorded in the operations log with every listed scope point confirmed. Features not covered are removed from scope.
- [ ] Read-only: the code contains no order, portfolio or authenticated-trading call, and a test fails if any non-GET or trading path is added.
- [ ] Hourly fetch with exponential backoff and bounded retries. A failure leaves the previous observation in place, marked stale on schedule.
- [ ] Every stored and published probability carries `observed_at`, Kalshi `updated_time`, the source (`kalshi`) and the market ticker.
- [ ] Missing market, low liquidity, stale, inconsistent, ambiguous mapping and closed or settled markets each produce a distinct "unavailable" state with a reason. Tests prove none of them contributes 0 to a projection.
- [ ] Expected points match hand-computed fixtures for 5/3 and exact questions, including partial (lower-bound, excluded) and settled questions.
- [ ] Python and JavaScript implementations agree on shared fixtures.
- [ ] Projected standings render separately from the official standings and never change official points, `results.json`, the scorer output or any archive.
- [ ] The publication gate refuses projection artifacts for an unrevealed season. A test with two different synthetic hidden pick sets shows byte-identical public output before the reveal.
- [ ] The probability job and endpoint read no prediction or participant data (enforced by test).
- [ ] The mapping validator rejects unmapped choices, duplicate markets and settlement-wording mismatches.
- [ ] Docs: the operations runbook covers disabling the job and deleting observations, and the source attribution text matches the authorization.

### Delivery steps (6.8)

1. Gate 0 (maintainer, no code).
2. Mapping file and validator, plus the Python expected-points reference with fixtures (no network).
3. D1 migration, Worker cron fetcher and public probability endpoint (staging first; production migration and release need the usual approval and Time Travel bookmark).
4. Projections view on the site and the publication-gate extension. Enabled for GL27 only after the reveal.
5. Monitoring hook into 6.7.

## Sequencing

1. **6.1 and 6.4 first.** They are small, reduce review noise immediately, and every later step depends on the source inventory.
2. **Gate 0 for 6.8** in parallel (maintainer action only).
3. **6.8 steps 2–4**, aiming to be ready soon after the GL27 reveal and before the CFP final (January 2027).
4. **6.2 and 6.3**, which make the market data fail closed and close #9.
5. **6.5**, then **6.6 and 6.7** once the calendar has run for a few events.

Each workstream is one focused PR with tests. Proposed sizes: 6.1 S, 6.2 M, 6.3 S, 6.4 S, 6.5 S, 6.6 M, 6.7 S, 6.8 L (about four PRs).

## Safety and privacy rules

- Jobs read public data only. No job reads predictions, private D1 tables or contestant details.
- Jobs that change results write to a branch and open a PR. Only price files keep the existing checksummed write-back to `main`.
- Hidden picks stay hidden: the publication gate (#3, GL-02) runs unchanged on every build and is extended to projections.
- No market probability is ever used to certify a result or award points.
- Credentials: none expected. A key needed by a fallback source or by the Kalshi authorization is stored as a secret scoped to the one job, after maintainer approval.

## Testing

- Offline fixtures for each provider adapter, including recorded Kalshi event payloads, with no network in CI.
- Staleness, partial-coverage, low-liquidity, inconsistent-tier, ambiguous-mapping and provider-outage cases.
- Byte-stability test: two builds with unchanged data produce identical closed-season files.
- The existing scoring regression and publication-gate suites stay green.

## Decisions needed before implementation

1. Approve this plan and the sequencing.
2. Fallback providers per asset class, and whether any free API key is acceptable.
3. Staleness thresholds for prices (proposal: equities and commodities 3 trading days, Bitcoin 2 days, fed funds 7 days).
4. Robert's rulings on the Bitcoin source and instant and on corporate actions or listing changes ([open rule interpretations](open-rule-interpretations.md)); 6.2 should alert on splits, ticker changes or delistings rather than adjust anything.
5. Who reviews proposed results PRs (Robert, Jack, or either).
6. **Kalshi Gate 0:** a maintainer reviews the written consent against the six scope points above.
7. **Kalshi thresholds:** maximum spread (5¢), sum-of-midpoints band (0.90–1.20), staleness (3 h stale, 24 h dropped), runner-up tolerance (2 points).
8. **Partial questions:** show the winner-tier lower bound (excluded from the total), or hide partial questions entirely.
9. **Coin flip:** include a labelled fixed 50% assumption, or exclude it.
10. **Fetcher:** Worker Cron Trigger with D1 history (recommended), or an hourly GitHub Action without history.
11. **Pre-reveal display:** show per-team market probabilities before the reveal, or nothing until the reveal.
