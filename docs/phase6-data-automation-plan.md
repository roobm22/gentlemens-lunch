# Phase 6 plan: market and sports data automation

**Status: proposed, not approved.** No Phase 6 code is written until the maintainer approves this plan. Robert remains the authority for official results; automation only proposes values and never marks a question final.

## Where we are

- **Markets.** `scripts/fetch_prices.py` pulls interim quotes from Yahoo Finance (yfinance) once a day at 21:30 UTC (`refresh-and-deploy.yml`). Since GL-11 (#53) it keeps the last valid quote per symbol, records per-symbol `retrieved_at` and refresh status, and uses the oldest observation as `as_of`. Final settlement values are typed into `seasons/<ID>/results.json` by hand after checking the official source.
- **Sports and events.** 13 of GL27's 23 questions (`winner_runnerup` and `exact` types: CFP, Super Bowl, coin flip, March Madness, Masters, UCL, Stanley Cup, NBA, Wimbledon, Ryder Cup, World Series, SCOTUS) are entered by hand in `results.json`. Nothing tracks when an event is due, so a result can sit unrecorded.
- **Other closest-value questions.** Fed funds rate and MLB Opening Day are entered by hand. Bitcoin settles on MarketWatch at 4:00 pm ET but is tracked from Yahoo's `BTC-USD`, whose daily close is a different instant. No feed detects corporate actions or listing changes for `aapl`, `spcx`, `ant` and `nvda` (open interpretation 4).
- **Known gaps (open issues).** #9 criteria 2–3 (coverage below threshold marks a projection unavailable; interim quotes never promote a result to final), #20 (unchanged seasons are re-stamped by every build), #11 (missing required quote should fail closed), #10 (versioned price-snapshot contract).

## Goals

1. Every market question shows a fresh, sourced interim value, or says clearly that it is stale or unavailable.
2. Every sports and event question has a known due date, and the operator is told when a result is due or overdue.
3. Proposed final values arrive as a reviewable pull request with their source, never as a direct write to `main`.
4. Routine refreshes change only files whose data changed.

## Non-goals

- Automatic certification or awarding of points (stays with Robert, #12).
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
| 6.6 | Proposed results PRs | For events with a reliable free structured source, a scheduled job drafts a `results.json` change on a branch with the source link and retrieval time, and opens a PR for Robert or Jack to review. Free-text and ambiguous outcomes are flagged "Robert to rule", never auto-filled. | #12 (input side) |
| 6.7 | Monitoring | Refresh status and staleness surfaced in one place (workflow summary plus the existing Markets tab note); a failed or partial refresh raises the alert path agreed in #15. | #15 |

## Sequencing

1. **6.1 and 6.4 first.** They are small, reduce review noise immediately, and every later step depends on the source inventory.
2. **6.2 and 6.3** next. They make the market data fail closed and close #9.
3. **6.5**, which is low-risk and useful from the first event (CFP, January 2027).
4. **6.6 and 6.7** last, once the calendar has run for a few events.

Each workstream is one focused PR with tests. Proposed sizes: 6.1 S, 6.2 M, 6.3 S, 6.4 S, 6.5 S, 6.6 M, 6.7 S.

## Safety and privacy rules

- Jobs read public data only. No job reads predictions, D1 private tables or contestant details.
- Jobs that change results write to a branch and open a PR; only price files keep the existing checksummed write-back to `main`.
- Hidden picks stay hidden: the publication gate (#3, GL-02) runs unchanged on every build.
- Credentials: none expected. If a fallback source needs a free API key, it is stored as a repository secret scoped to the one job, after maintainer approval.

## Testing

- Offline fixtures for each provider adapter (recorded public responses, no network in CI).
- Staleness, partial-coverage and provider-outage cases.
- Byte-stability test: two builds with unchanged data produce identical closed-season files.
- The existing scoring regression and publication-gate suites stay green.

## Decisions needed before implementation

1. Approve this plan and the sequencing.
2. Fallback providers per asset class, and whether any free API key is acceptable.
3. Staleness thresholds (proposal: equities and commodities 3 trading days, Bitcoin 2 days, fed funds 7 days).
4. Robert's rulings on the Bitcoin source and instant and on corporate actions or listing changes ([open rule interpretations](open-rule-interpretations.md)); 6.2 should alert on splits, ticker changes or delistings rather than adjust anything.
5. Who reviews proposed results PRs (Robert, Jack, or either).
