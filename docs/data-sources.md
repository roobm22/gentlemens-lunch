# Data sources and observations

Where market values and event results come from, how one observed value is described, and when it counts as stale. Part of [Phase 6](phase6-data-automation-plan.md). Settlement rules stay in `seasons/<ID>/season.json`; nothing here changes how a question is scored. Running the refresh: [operations runbook](operations-runbook.md#market-data-refresh).

## Registry

[`data_sources.json`](../data_sources.json) is reviewed by hand in a PR. Check it with:

```sh
python3 scripts/sources.py --check
```

[`release-checks.sh`](../scripts/release-checks.sh) and PR CI run the same check. It reads the registry, `seasons/index.json` and each `season.json`; it reads no picks or results and uses no network.

| Section | One entry per | Main fields |
| --- | --- | --- |
| `providers` | organization or feed | `url`, `authentication` (`none`, or `free_api_key` with the secret’s **name**), `rate_limit`, `terms_summary`, `terms_url`, `status` (`active`, `candidate`, `manual_reference`, `not_permitted`, `unverified`, `disabled_pending_authorization`), `interim_only`, `label` (short name shown on the site) |
| `instruments` | market value | `symbol` (the `prices.json` key), `asset_class`, `unit`, `sources` (exactly one `primary`, plus `backup`s), `observation`, `timezone`, `calendar`, `refresh_target`, `freshness`, `settlement`, `provider_name` (expected company name), `unresolved` |
| `events` | non-price question | `season`, `category_id`, `official_provider`, `expected_completion_date` (the category’s `date`), `result_source_status`, `freshness`, `unresolved` |
| `calendars` | market calendar | open and close times, holidays, early closes, `source_url`, `verified`, and the covered date range |
| `fomc_decision_dates` | | second day of each 2026–2027 FOMC meeting |
| `probability` | | the provider and thresholds for [market probabilities](#market-probabilities) |
| `anomaly` | | flag thresholds |
| `backup_research` | provider considered | `covers`, `verdict`, `reason` |

A provider may carry [`data_use`](#data-use-permissions), the uses its written permission covers.

`seasons` lists the seasons the registry must cover; every season that is not `final` has to be listed. Price and market-cap categories are matched to instruments by their `live` settings, other categories by `season_categories` or an event entry.

A `backup` source carries a `compatibility` verdict:

- `substitute`: same unit and the same measured quantity, from an `active` provider. Only this may replace a failed primary.
- `informational_only`: may be shown or cross-checked; never replaces the primary value.
- `not_used`: the decision is recorded and the source is never requested.

### What the checker rejects

- an unknown provider, or use of a provider that is disabled pending authorization
- a repeated key or id, or two entries for the same symbol or category
- a missing or unknown field, or a value outside its allowed list
- an instrument without exactly one primary source
- a backup without a verdict; a provider that is `not_permitted` or `unverified` used for anything but `not_used`
- a substitute in another unit, or from a provider that is not `active`
- an interim-only feed marked settlement-eligible or named as a settlement or cross-check source
- anything shaped like a credential (only secret and environment variable names belong here)
- a category in a covered season with no entry
- a backup in a different unit from the primary without a `conversion_note`
- an empty settlement source without an `unresolved` note
- a calendar that is missing, or has a malformed time or date
- a `data_use` block without all five flags and a `reference`, or with any flag on while the provider is `disabled_pending_authorization`
- a `probability` block with a missing, unknown or out-of-range setting, or a provider without `data_use`

## Instrument audit

GL27. Every price comes from Yahoo Finance through yfinance and is interim: results are typed into `results.json` from the official source. Times are Eastern.

| Instrument (feed symbol) | Unit | Market hours | Settles on (12/23/2027) |
| --- | --- | --- | --- |
| S&P 500 (`^GSPC`) | index points | NYSE 9:30–4:00 on trading days | Official 4:00 pm close (Yahoo Finance or WSJ) |
| Gold (`GC=F`) | USD per troy ounce | CME Globex, Sun 6 pm–Fri 5 pm with a daily 5–6 pm break | MarketWatch `GC00` daily close: COMEX settlement, about 1:30 pm |
| Crude oil (`CL=F`) | USD per barrel | CME Globex, as gold | MarketWatch `CL00` daily close: NYMEX WTI settlement, about 2:30 pm |
| Bitcoin (`BTC-USD`) | USD | always | MarketWatch `BTCUSD` at 4:00 pm. The feed’s series is not that one ([open interpretation 1](open-rule-interpretations.md)) |
| `AAPL`, `SPCX`, `ANT`, `NVDA` | USD | NYSE/Nasdaq regular session | Official Nasdaq close; after-hours does not count ([open interpretation 4](open-rule-interpretations.md)) |
| Magnificent 7 market caps | USD | NYSE/Nasdaq | companiesmarketcap.com at the close, cross-checked with Yahoo; Alphabet counts all share classes |
| Fed funds upper bound | percent | published around FOMC meetings | The range in effect at 4:00 pm, per federalreserve.gov. Entered by hand |

On 2026-12-05 the feed named `ANT` “Anthropic, PBC Class A Common Stock” and `SPCX` “Space Exploration Technologies Corp.”, both listed on Nasdaq. That is the feed’s own metadata, not an exchange confirmation. A market cap’s time is the time of the share price it is built on; the date of the share count is not given.

**Earlier seasons.** GL23–GL26 tracked `^GSPC`, `GC=F`, `CL=F`, `BTC-USD`, single stocks (`DIS`, `AAPL`, `DKNG`, `COIN`, `META`, `PFE`, `COST`, `UBER`, `NVDA`, `TGT`, `TSLA`, `CMG`, `UNH`, `NFLX`, `BA`), a top-market-cap question (GL24, GL25) and the Magnificent 7 ranking (GL26) on the same feed. GL17–GL22 asked for DJIA or Nasdaq closes, COMEX gold, crude oil, Bitcoin, single stocks and the largest US market cap; their records are static and nothing is fetched for them. GL26 settled Bitcoin at 11:59 pm by ruling.

### What happens when a value cannot be fetched

1. The primary is tried up to three times (1 s, then 3 s apart; each history request is limited to 15 s).
2. Then any `substitute`. There is none today.
3. Then the last valid value is kept with its original times, listed under `refresh.retained`, and the refresh is `partial` or `failed`. A value is never replaced by 0, null or an empty record. A value never retrieved stays absent and is listed under `refresh.missing`.

A quote is rejected when it is not a positive finite number or is not in US dollars. A quote observed more than 10 minutes before the stored one does not replace it. The fed funds check keeps its last result and its last successful check time.

## Backup providers

Reviewed 2026-12-05. **No free backup for a market price has terms that clearly allow storing the value in this public repository and showing it on the site**, so every market instrument has a primary and the last valid value only.

| Provider | Would cover | Verdict | Evidence |
| --- | --- | --- | --- |
| [FRED](https://fred.stlouisfed.org/legal/) (API and `fredgraph.csv`) | `DFEDTARU`, S&P 500 close, WTI spot | Not used | The terms prohibit storing, caching or archiving FRED content and putting it in a database or archive, and prohibit scraping. The S&P 500 series is also third-party copyright, and spot WTI is not the futures contract |
| [federalreserve.gov](https://www.federalreserve.gov/disclaimer.htm) | Fed funds upper bound | **Used** (informational) | “Unless otherwise indicated” the Board’s information is public domain and may be copied and distributed; cite the Board |
| [Coinbase](https://www.coinbase.com/legal/market_data) | Bitcoin | Not used; terms **unverified** | The page refused an automated read; a search summary says it restricts redistributing and displaying market data. One exchange’s price is also not the aggregate quote or MarketWatch `BTCUSD` |
| [CoinGecko](https://www.coingecko.com/en/api_terms) | Bitcoin | Not used; terms **unverified** | The page refused an automated read; storage rights for the free plan not confirmed |
| [Twelve Data](https://twelvedata.com/terms) | Stocks, indices | Not used | External display needs a paid redistribution add-on |
| [Alpha Vantage](https://www.alphavantage.co/terms_of_service/) | Stocks, commodities, crypto | Not used; **unverified** | An individual license to use the platform; no express right to store or publish the data |
| [EIA](https://www.eia.gov/about/copyrights_reuse.php) | WTI spot | Informational only; not wired up | Public domain, but spot rather than front-month futures, published late; EIA’s futures prices end April 5, 2024 |

No free source was found for COMEX front-month gold. No adapter needs an API key today. One that does is skipped when its environment variable is absent.

The fed funds check reads the Board’s [open market operations table](https://www.federalreserve.gov/monetarypolicy/openmarket.htm) once per Eastern day, and again after 2 pm on a decision day and through the next day. It is informational: `season.json` keeps the manual reference and `results.json` the result. A difference from the reference raises a flag.

### Settlement sources

`official_providers` and `official_provider` follow the wording in the season file (`settles` and `settlement`). `cross_check_providers` records a named second source. Where the season names none (GL27 `scotus`), the entry is empty and `unresolved`. For sports questions the season says “official result from the league or event organizer, confirmed with a second source”; the second source is not recorded here.

These stay open for Robert: the source of the Bitcoin 4:00 pm ET price, corporate actions and listing changes (never adjusted automatically), and the other [open rule interpretations](open-rule-interpretations.md).

### Unverified facts

`"unverified"` means a fact was not confirmed from the provider’s own pages. Terms were reviewed on the `terms_checked_on` date and can change.

- **The interim Yahoo Finance feed.** yfinance’s README says it is not affiliated with Yahoo and the API is for personal use; Yahoo’s terms prohibit automated collection without express prior permission. This needs a maintainer’s decision, and **before enabling hourly refresh in particular**, which multiplies the requests.
- **CME Globex hours and holidays.** cmegroup.com refused an automated read. The hours and the full closures (New Year’s Day, Good Friday, Christmas) come from secondary sources; holiday early halts are left out.
- **Nasdaq’s calendar** is taken to match NYSE’s.
- The home page addresses of the event organizers (other than `rydercup.com`, which the season names) and their terms.
- Whether the feed’s `GOOG` market cap includes every share class.

A summary of terms is not permission.

## Freshness

Approved defaults, recorded per instrument in `freshness` and changeable there:

| Data | Stale after |
| --- | --- |
| Stocks and indices | 2 trading hours |
| Commodities | 2 applicable trading hours |
| Bitcoin | 2 hours |
| Fed funds rate | 2 business days without a successful check |
| Sports and event results | overdue 24 hours after expected completion (Phase 6.4) |

Rules ([`market_hours.py`](../scripts/market_hours.py), [`observations.py`](../scripts/observations.py)):

- Age counts only time the market is open (weekdays less holidays; shortened on early closes; Globex’s daily break excluded). Bitcoin counts wall-clock time. The fed funds check counts federal business days.
- Age runs from `observed_at`. For trading-hours instruments, a missing `observed_at` (for example from a snapshot written before quote times were recorded, or a provider omitting quote time) leaves freshness `unknown` rather than treating retrieval as trade time. Wall-clock (`hours`) and `business_days` rules fall back to `retrieved_at`, and the reason says so.
- A value observed at or after the last session close (within `close_tolerance_minutes`, 5) is `closed_market` until the next open, never `stale`.
- An unchanged value is not stale. A successful request that returns an old quote is.
- Outside the calendars’ coverage (2026–2027 now) the answer is `unknown`, and the site shows `Age unknown` (or `Time unknown` when `observed_at` is absent). Extend `calendars` before 2028 and for each new season.

The thresholds assume hourly refresh. With the daily refresh only, most values read Stale for much of each day, which is accurate.

The build does not compute a state: it records `stale_after`, `closed_from` and `closed_until` for each value, and the Markets tab compares them with the viewer’s clock. Rebuilding unchanged inputs therefore changes nothing. On each Markets card, freshness appears as an inline status button (a subtle green dot when fresh, or a status pill for closed, stale, unknown, or unavailable; the Magnificent 7 card shows one summary status for the worst state among the seven) so cards add no vertical height; selecting the button opens an overlay popover with quote and fetch times, source, backup/retained notes, per-company details for Magnificent 7, and a plain-English reason when the quote time or market hours are unknown.

## `prices.json`

`latest`, `market_caps`, `as_of`, `retrieved_at`, `refresh` and `start` keep their meaning; scoring reads only `latest` and `market_caps`. Added:

| Field | Content |
| --- | --- |
| `observations.<series>.<symbol>` | `observed_at` (provider’s quote time, or null), `provider`, `role` (`primary` or `backup`). When the feed gives a price without quote metadata, the last daily bar is used and dated at the start of its day |
| `rate_checks.<instrument>` | the informational fed funds observation: `value`, `retrieved_at` (last successful check), `effective_date`, `range_lower`, source |
| `flags` | things for a person to review ([meanings](operations-runbook.md#flags)) |
| `refresh.schedule` | `daily` or `hourly`, which sets the wording on the site |

No history is kept in the file. The build copies the price file of a season that is not final to `site/data/prices-<ID>.json`, the baseline for hourly runs.

## Observations

[`observations.py`](../scripts/observations.py) describes one value, and `from_prices()` derives observations from `prices.json`.

| Field | Meaning |
| --- | --- |
| `value`, `unit` | the number, or `null` when there is nothing usable (never `0` as a stand-in) |
| `source`, `role` | provider id and its identifier; `primary` or `backup` |
| `observed_at` | when the provider says the value was true; `null` when unknown |
| `retrieved_at` | when it was last retrieved successfully |
| `freshness` | `fresh`, `stale`, `closed_market` or `unknown` |
| `availability` | `available`, `retained` (last valid value kept after a failed refresh) or `unavailable` |
| `validation` | `valid`, `invalid` or `flagged` (needs a person) |
| `reason` | warning or error text |

Retrieval time is not observation time: fetching an old quote today does not make it new.

## Data use permissions

`providers.<id>.data_use` records what written permission covers, one explicit flag per use, plus a `reference` to the non-sensitive decision record. The document itself stays out of Git. Code reads the flags through `sources.data_use()`, which answers **no** for a missing registry, provider or flag, for anything but a literal `true`, and for every flag while the provider is `disabled_pending_authorization`.

| Flag | Allows | Kalshi today | Enforced by |
| --- | --- | --- | --- |
| `retrieval` | automated read-only retrieval | **off**. Permitted hourly, but nothing is built to use it | there is no HTTP client; tests fail on a provider API URL or any wiring |
| `store_history` | keeping observations | off (not covered) | no table, migration or job exists; tracked snapshot files fail the publication check |
| `publish_derived` | showing expected points and projected standings | off (not covered) | the build writes no projections file; the publication check refuses one |
| `publish_raw` | showing probabilities or prices | off (not covered) | no code emits them; the check refuses raw-market keys in a projections file |
| `name_attribution` | naming the provider on the site | off (not covered) | no `source_label` is written; the check refuses the name in any `site/` text file |

The Kalshi reference is the [operations log](operations-log.md) entry of 2026-12-04. A test pins all five to `false`, so turning one on takes a reviewed edit to the registry **and** to that test.

## Market probabilities

Provider-neutral rules in [`probabilities.py`](../scripts/probabilities.py), used by [`expected_points.py`](../scripts/expected_points.py) ([plain explanation](expected-points.md)). Everything is tested on synthetic quotes only. Thresholds are in `probability` in [`data_sources.json`](../data_sources.json); they are defaults, **not evidence that a price is an accurate probability**, and the liquidity floors have not been tuned on real data.

A quote is: `market_id`, `outcome`, `bid`, `ask`, `last_price`, `volume`, `open_interest`, `status`, `updated_time` (provider’s), `retrieved_at`, `result` (`"yes"`, `"no"` or `null`). Prices are on a 0–1 scale.

**One market**, in this order:

| Rule | Setting | Otherwise |
| --- | --- | --- |
| exactly one quote for the market | | `missing_market`, `ambiguous_mapping` |
| status `open`, `active` or `settled` | | `closed_market` (closed but unsettled: never read as 0 or 1) |
| a settled market has `result` `yes` or `no` | | `settled_market` |
| readable times, not in the future; no `result` on an open market | 10 minutes of clock skew | `inconsistent` |
| not older than the expiry limit | `expire_after_hours` 24 | `expired` |
| an ask below 1 (a missing bid is 0; the last price is never a substitute) | | `low_liquidity` |
| 0 ≤ bid ≤ ask, ask above 0 | | `inconsistent` |
| ask − bid within the limit | `max_spread` 0.05 | `wide_spread`, midpoint kept |
| volume **or** open interest at the floor; unknown does not pass | `min_volume` 100, `min_open_interest` 100 | `low_liquidity`, midpoint kept |

The probability is the bid/ask midpoint, so a long shot with bid 0 and ask 0.02 is 0.01. Age runs from `updated_time`, or from `retrieved_at` when the provider gives none; older than `stale_after_hours` (3) the value is still used and marked `stale`. A market that fails has **no value, never 0**.

**Settlement.** A settled `no` is exactly 0 (`eliminated_per_market`) and a settled `yes` exactly 1 (`settled_yes_per_market`). Both are labelled as coming from market settlement, are not official results and never change one. Their age runs from `retrieved_at` only: a settlement does not grow old, but a snapshot does.

**One event** (all outcomes of one question tier). Two things are judged separately:

- **Can the set be normalized?** Every mapped outcome needs a midpoint or a yes/no settlement, with retrievals within `observation_window_minutes` (60) of each other. A missing, closed, expired, unreadable or inconsistent quote, one without an ask, or a settlement without a result makes the set **incomplete**: no outcome in it gets a value, settled ones included, and it is never normalized.
- **Can one outcome be used?** An outcome with a midpoint that fails only the spread or liquidity rule still counts in the sum below, but has no value of its own: a pick on it is unavailable and the rest of the event stays usable.

Settled outcomes stay at exactly 0 or 1 and each `yes` fills one of the event’s places (1 for a winner or one conference champion, 2 for finalists). The sum band applies **to the unsettled part only**: unsettled midpoints must sum to within `event_sum_per_place` (0.90–1.20) times the places **left**. Only then are they rescaled: `p = midpoint × places left ÷ sum`. The observed midpoint is kept beside the normalized value. More `yes` results than places, too few left to fill them, an outcome still priced after every place is filled, or a normalized value over 1 is `inconsistent`. With both finalists settled `yes` and every other outcome `no`, the set is complete.

Because unusable midpoints are counted, a poor quote (say bid 0, ask 0.05 on a contender) still moves the other normalized values, within the limits of the sum band.

**Runner-up** = P(reaches the final) − P(wins), from normalized values of one finalist set, or two conference-champion sets that must both pass. More negative than `runner_up_tolerance` (0.02) is `inconsistent`; a smaller negative becomes 0 and is flagged `clipped_minor_inconsistency`. The two sources must share an observation window.

**Expected points** use the question’s own `points`: `winner_runnerup` [w, r] gives w × P(win) + r × P(runner-up); `exact` p gives p × P(answer). Other types are excluded.

| Contestant’s state on a question | Counts |
| --- | --- |
| `settled`, `cancelled` | the scorer’s actual points; no estimate |
| `awaiting_certification` (event over or its date passed, an uncertified result, the winner or answer event has a market settled `yes`, or the pick’s market is closed or settled without a result) | nothing, and no estimate |
| `full` | expected points |
| `partial` (winner tier only) | a labelled lower bound, never in a total |
| `unavailable`, with the cause | nothing |
| `no_pick`, `withdrawn` | a certain 0 |

A pick whose market settled `no` gets an exact 0 for that tier. It is not unavailable and stays in the common set; the row says it uses a market settlement. Where the runner-up tier is unavailable it is still only `partial`. A settled `yes` in a finalist or conference set means that outcome reaches the final (probability 1) and the question stays open until the winner market settles.

An event-state map (`scheduled`, `in_progress`, `completed`) may be supplied; without one, a question counts as over once its `date` has passed in Eastern time. The **common set** is the open questions on which every contestant is `full` or a certain 0, with at least one `full`. Projected total = certified points + expected points over that set. Contestants are ranked only when the set has `min_comparable_questions` (3) or more.

## Market mapping

`seasons/<ID>/market_map.json` says which market stands for which answer. Check it with `python3 scripts/market_map.py --check` (also in the release checks). It must be built from the provider’s **complete** outcome list for an event, never from picks.

```json
{
  "schema_version": 1,
  "season": "GL99",
  "questions": {
    "cup": {
      "coverage": "full",
      "verified": true,
      "event": {"id": "synthetic-cup", "year": 2027},
      "settles": "<the question's settles text, verbatim>",
      "winner": {"outcome": "wins_event", "event": {"id": "synthetic-cup", "year": 2027},
                 "markets": [{"answer": "Ants", "market_id": "SYN-WIN-ANTS"}]},
      "runner_up": {"rule": "loses_final", "sources": [
        {"outcome": "reaches_final", "event": {"id": "synthetic-cup", "year": 2027},
         "markets": [{"answer": "Ants", "market_id": "SYN-FINAL-ANTS"}]}]}
    }
  }
}
```

- `coverage`: `full`, `winner_only`, `not_yet`, `blocked` or `excluded`. The last three need a `reason` and carry no markets.
- `verified` is set by a reviewer. Only verified entries produce estimates.
- `exact` questions use an `answer` tier with outcome `is_answer`. `wins_conference` sources come in pairs.
- Rejected: an unmapped choice; an answer outside the choices; a market mapped twice; one choice with two markets; another season, event or year; `settles` differing from the season file; a runner-up rule other than `loses_final` (a golf “2nd place with ties” cannot be derived); runner-up sources that do not cover the winner outcomes exactly.
- Names match only as the scorer matches them (case, accents, spacing, `aliases.json`, category `aliases`). A pick matching no market or more than one is excluded and flagged, never guessed.

The GL27 file is a **draft**: coverage classes only, nothing verified, no market identifiers.

## Probability snapshot

The build reads `seasons/<ID>/probability_snapshot.json`: `{"season": "<ID>", "quotes": [<quote>, …]}`. **Nothing produces it**, Git ignores it and the publication check fails if one is tracked. [`kalshi_adapter.py`](../scripts/kalshi_adapter.py) can convert one market object to a quote; nothing calls it. Its field names, statuses and results are **unconfirmed**:

| Provider `status` | Neutral status | `result` read |
| --- | --- | --- |
| `active`, `open` | `open` | none expected |
| `closed`, `disputed` | `closed` | no |
| `determined`, `amended`, `finalized`, `settled` | `settled` | `yes` or `no`; anything else (empty, scalar, void) is `null` |
| anything else | `inactive` (not usable) | no |

A bid of 0 stays 0 and an ask of 1 means no ask. An unreadable bid also drops the ask, so it is not mistaken for 0. A wrong bid field name would read every bid as 0; confirm the names before any use.
