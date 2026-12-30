# Data sources and observations

Where market values and event results come from, how one observed value is described, and when it counts as stale. Part of [Phase 6](archive/phase6-data-automation-plan.md). Settlement rules stay in `seasons/<ID>/season.json`; nothing here changes how a question is scored. Running the refresh: [operations runbook](operations-runbook.md#market-data-refresh).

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
| `events` | non-price question | the event calendar and its result source; [fields](#event-calendar) |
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
- an event with an unknown `format` or `date_status`, an instant whose offset does not match its time zone, or a `confirmed` date without `date_source_url`
- an event date that differs from the category’s `date` without a `season_date_note`
- a retrieval source whose provider is not marked `automated_use: permitted`, or is a prediction-market provider

## Instrument audit

GL27. Every price comes from Yahoo Finance through yfinance and is interim: results are typed into `results.json` from the official source. Times are Eastern.

| Instrument (feed symbol) | Unit | Market hours | Settles on (12/23/2027) |
| --- | --- | --- | --- |
| S&P 500 (`^GSPC`) | index points | NYSE 9:30–4:00 on trading days | Official 4:00 pm close (Yahoo Finance or WSJ) |
| Gold (`GC=F`) | USD per troy ounce | CME Globex, Sun 6 pm–Fri 5 pm with a daily 5–6 pm break | MarketWatch `GC00` daily close: COMEX settlement, about 1:30 pm |
| Crude oil (`CL=F`) | USD per barrel | CME Globex, as gold | MarketWatch `CL00` daily close: NYMEX WTI settlement, about 2:30 pm |
| Bitcoin (`BTC-USD`) | USD | always | MarketWatch `BTCUSD` daily close at 4:00 pm; if unavailable or not taken at 4:00 pm, Coinbase BTC-USD at 4:00 pm (Robert, ruled 2026-12-12; [settled](open-rule-interpretations.md#settled-elsewhere)). The feed’s series is not that one |
| `AAPL`, `SPCX`, `ANT`, `NVDA` | USD | NYSE/Nasdaq regular session | Official Nasdaq close; after-hours does not count. Splits and listing changes: [ruled 2026-12-29](open-rule-interpretations.md#settled-elsewhere) |
| Magnificent 7 market caps | USD | NYSE/Nasdaq | companiesmarketcap.com at the close, cross-checked with Yahoo (companiesmarketcap.com decides if they differ); Alphabet counts all share classes |
| Fed funds upper bound | percent | published around FOMC meetings | The range in effect at 4:00 pm, per federalreserve.gov. The result is entered by hand and certified; the interim value comes from the daily check below |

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
| [federalreserve.gov](https://www.federalreserve.gov/disclaimer.htm) | Fed funds upper bound | **Used** (interim value; never the result) | “Unless otherwise indicated” the Board’s information is public domain and may be copied and distributed; cite the Board |
| [Coinbase](https://www.coinbase.com/legal/market_data) | Bitcoin | Not used; terms **unverified** | The page refused an automated read; a search summary says it restricts redistributing and displaying market data. One exchange’s price is also not the aggregate quote or MarketWatch `BTCUSD` |
| [CoinGecko](https://www.coingecko.com/en/api_terms) | Bitcoin | Not used; terms **unverified** | The page refused an automated read; storage rights for the free plan not confirmed |
| [Twelve Data](https://twelvedata.com/terms) | Stocks, indices | Not used | External display needs a paid redistribution add-on |
| [Alpha Vantage](https://www.alphavantage.co/terms_of_service/) | Stocks, commodities, crypto | Not used; **unverified** | An individual license to use the platform; no express right to store or publish the data |
| [EIA](https://www.eia.gov/about/copyrights_reuse.php) | WTI spot | Informational only; not wired up | Public domain, but spot rather than front-month futures, published late; EIA’s futures prices end April 5, 2024 |

No free source was found for COMEX front-month gold. No market adapter needs an API key today (the [sports sources](#result-sources-and-terms) do). One that does is skipped when its environment variable is absent.

The fed funds check reads the Board’s [open market operations table](https://www.federalreserve.gov/monetarypolicy/openmarket.htm) once per Eastern day, and again after 2 pm on a decision day and through the next day. Since PR #100 (2026-12-12) its latest value drives the site’s “today” value, the Markets card and projected standings (`observations.rate_references`); the `reference` and `reference_text` in `season.json` are only a fallback for when no check exists. The result stays manual and certified in `results.json`. A difference from the `season.json` fallback raises a flag. On 2026-12-12 the check showed 4.25% (range 4.00–4.25%, effective 2026-12-10).

### Settlement sources

`official_providers` and `official_provider` follow the wording in the season file (`settles` and `settlement`). `cross_check_providers` records a named second source. Where the season names none (GL27 `scotus`), the entry is empty and `unresolved`. For sports questions the season says “official result from the league or event organizer, confirmed with a second source”. `secondary_provider` records a second source to read; it is informational and never settles a question.

Corporate actions are never adjusted automatically: apply [Robert’s ruling](open-rule-interpretations.md#settled-elsewhere) by hand. What stays open is in [open rule interpretations](open-rule-interpretations.md#needs-a-ruling).

### Unverified facts

`"unverified"` means a fact was not confirmed from the provider’s own pages. Terms were reviewed on the `terms_checked_on` date and can change.

- **The interim Yahoo Finance feed.** yfinance’s README says it is not affiliated with Yahoo and the API is for personal use; Yahoo’s terms prohibit automated collection without express prior permission. On 2026-12-09 the maintainer reviewed and accepted this risk for interim display ([operations log](operations-log.md)); settlement still comes from official sources.
- **CME Globex hours and holidays.** cmegroup.com refused an automated read. The hours and the full closures (New Year’s Day, Good Friday, Christmas) come from secondary sources; holiday early halts are left out.
- **Nasdaq’s calendar** is taken to match NYSE’s.
- The terms of `collegefootballplayoff.com`, `masters.com` and `rydercup.com`, which could not be read.
- The sports adapters’ response handling, which follows each provider’s published schema. No request with an API key has been made ([details](#what-is-not-verified)).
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

## Sports events

Every GL27 question that is not a market value has a calendar entry in `events`. Nothing here settles a question: results are certified by Robert in `seasons/<ID>/results.json` ([candidate and certified results](candidate-results.md)).

### Event calendar

| Field | Content |
| --- | --- |
| `season`, `category_id` | the pool question |
| `sport`, `competition`, `competition_season`, `event_id` | league or tournament, its season label as the source writes it, and a stable event id (the coin flip shares the Super Bowl’s) |
| `format` | `single_game`, `series`, `tournament`, `match`, `ceremony`, or `window` (a question open over a period) |
| `expected_completion_date`, `timezone`, `expected_completion`, `starts_at` | the event’s date and expected finish, as instants with that zone’s offset |
| `date_status`, `date_source_url`, `date_note` | `confirmed`, `tentative` or `unconfirmed`, with the organizer page it rests on |
| `season_date_note` | required when the date differs from the category’s `date`; `season.json` is not edited |
| `official_provider`, `official_result_url`, `secondary_provider` | where a person reads the result |
| `settlement_ref` | the question’s wording in `season.json`; rules are not copied |
| `result_source_status`, `retrieval` | `manual`, or `candidate_retrieval` with `provider`, `adapter` and an optional `names` table |
| `freshness` | overdue 24 hours after expected completion |

Current status and the last successful source check are run-time data, in `event_status.json` (below).

GL27 dates, checked 2026-12-05. Finish times are estimates unless a start time is published; all are Eastern unless noted.

| Question | Date | Status | Source |
| --- | --- | --- | --- |
| `cfp` | 2027-01-25, 7:30 pm kickoff | confirmed | [CFP](https://collegefootballplayoff.com/news/2026/4/7/lv-april-newsconf) |
| `super_bowl`, `sb_coin_flip` | 2027-02-14, 6:30 pm kickoff | confirmed | [NFL](https://www.nfl.com/news/nfl-unveils-official-lineup-of-super-bowl-lxi-events-across-los-angeles) |
| `mlb_opening` | 2027-03-24 (scheduled first game; a labor stoppage could move it) | confirmed | [MLB](https://www.mlb.com/news/mlb-2027-schedule-released) |
| `march_madness` | 2027-04-05 | confirmed | [NCAA](https://www.ncaa.com/mens-final-four/future-info) |
| `masters` | 2027-04-11 | confirmed | [The R&A and Augusta National](https://www.randa.org/en/articles/qualification-criteria-joint-announcement-by-augusta-national-golf-club-and-the-r-a) (5–11 April) |
| `ucl` | **2027-06-05** (Madrid); `season.json` says 05-29 | confirmed, “subject to change” | [UEFA](https://www.uefa.com/uefachampionsleague/news/02a6-20d57cfcd03e-407c22a7f465-1000--2026-27-champions-league-teams-dates-draws-format-final/) |
| `nba` | 2027-06-17 (`season.json` estimate) | **unconfirmed** | [NBA key dates](https://www.nba.com/news/key-dates) give no Finals date |
| `stanley_cup` | **2027-06-19**, the last possible day; `season.json` says 06-15 | tentative | [NHL dates of interest](https://media.nhl.com/site/vasset/public/attachments/2026/09/20001/Dates%20of%20Interest%202026-27.pdf) |
| `wimbledon` | 2027-07-11 (London) | confirmed | [Wimbledon](https://www.wimbledon.com/en_GB/the_championships/dates) |
| `ryder_cup` | 2027-09-17 to 09-19 (Ireland) | confirmed | [Ryder Cup](https://www.rydercup.com/news-media/dates-announced-for-the-2027-ryder-cup) |
| `world_series` | 2027-10-31 (`season.json` estimate) | **unconfirmed** | [MLB](https://www.mlb.com/news/mlb-2027-schedule-released) gives no postseason dates |
| `scotus` | window ends 2027-12-23 | confirmed | the question’s own wording in `season.json` |

Robert should confirm the `ucl` date. Update an entry in a reviewed PR when an organizer publishes or moves a date.

### Result sources and terms

Reviewed 2026-12-05 from each provider’s own pages. A summary of terms is not permission.

**Official sources: none is read by software.**

| Organizer or site | Verdict for automated retrieval |
| --- | --- |
| [MLB](https://www.mlb.com/official-information/terms-of-use), Stats API included | not permitted: no automated scripts; the [API notice](http://gdx.mlb.com/components/copyright.txt) allows only individual, non-commercial, non-bulk use |
| [NHL](https://www.nhl.com/info/terms-of-service), public web API included | not permitted: no unauthorized spidering, scraping or automated compilation |
| [NFL](https://www.nfl.com/legal/terms/) | not permitted: no systematic retrieval to build a database without consent |
| [NBA](https://www.nba.com/termsofuse) | not permitted: no republication without written permission |
| [NCAA](https://www.ncaa.com/tos) | not permitted: no reproduction or publication beyond the terms |
| [UEFA](https://www.uefa.com/termsconditions/) | not permitted: no systematic collection, robots or scripts |
| [Wimbledon](https://www.wimbledon.com/en_GB/terms_of_use) | not permitted: extracts for personal, non-commercial use only |
| [ESPN](https://disneytermsofuse.com/english/), undocumented API included | not permitted: no automated access or extraction |
| College Football Playoff, Masters, Ryder Cup | **unverified**: terms could not be read, so not used |

**Third parties whose terms permit it.** Each needs a free key that a maintainer registers, which accepts the provider’s terms. None is official.

| Provider | Questions | Terms and limits |
| --- | --- | --- |
| [CollegeFootballData / CollegeBasketballData](https://collegefootballdata.com/terms) (`CFBD_API_KEY`) | `cfp`, `march_madness` | storing and displaying reasonable portions allowed; no raw feed; 1,000 calls a month shared |
| [BALLDONTLIE](https://www.balldontlie.io/terms.html) (`BALLDONTLIE_API_KEY`) | `super_bowl`, `nba`, `world_series`, `mlb_opening` | any lawful use; not the sole basis to settle a wager; free tier: NFL, NBA and MLB games, 5 requests a minute |
| [football-data.org](https://www.football-data.org/client/register) (`FOOTBALL_DATA_API_KEY`) | `ucl` | free tier includes the Champions League; attribution required (shown with any report); the key may not be in the repository; **after cancelling, its data may no longer be referred to** |

**Manual** (only due and overdue dates are tracked): `sb_coin_flip`, `masters`, `stanley_cup` (BALLDONTLIE’s NHL games are paid), `wimbledon`, `ryder_cup`, `scotus`. Any other question is also manual while its key is not configured.

### `event_status.json`

`seasons/<ID>/event_status.json` is public and written only by [`sports_results.py`](../scripts/sports_results.py). Per event: `category_id`, `state`, `last_attempt_at`, `last_success_at`, `last_error` (never a key, request or response), `notes`, `candidate`, `flags`. `python3 scripts/sports_results.py --check` refuses unknown fields and states.

| `state` | Meaning |
| --- | --- |
| `scheduled` | not started, or nothing reported yet |
| `in_progress` | under way; an undecided series with games played |
| `preliminary` | a score without a final status (delayed or suspended) |
| `completed` | reported over, but there is no usable candidate: a tie, an unrecognized name or contradictory data |
| `final_available` | a validated candidate is waiting for Robert |
| `corrected` | the source changed an earlier final report; the earlier values are kept in `conflicts` |
| `disputed` | sources disagree, or a final report was withdrawn |
| `postponed`, `cancelled` | as reported by the source |
| `unavailable` | the first reads failed or found no matching event |
| `awaiting_certification` | an event with no source whose confirmed date has passed |

“Officially certified” is never stored. It means `results.json` has `"status": "final"` for the question, with its [certification](candidate-results.md#how-robert-certifies), and the job then leaves the question alone, as it does for a question ruled `cancelled` or `postponed` there.

A failed read keeps the last state, candidate and last successful check.

**Candidate fields:** `competition_id`, `question_id`, `event_id`; `winner`, `runner_up`, `answer` or `value`, with `date`, `score` and `source` as in `results.json`; `scoring` (the question’s points and the answer each would reward; no contestant is scored); `source_url`, `provider`; `observed_at`, `retrieved_at`; `event_status`, `evidence`; `validation`, `conflicts`, `ambiguities`, `requires_manual_review`.

**A candidate is `valid` only if** the game is reported final (never from a live or partial score); it belongs to the registered season and competition stage and is dated within 45 days of the expected date; a series has four wins between exactly two teams; the winner and runner-up (or the date) the question type needs are present and differ; and each name resolves exactly, through the registry’s `names` table, the question’s `choices` or the alias files, ignoring case and accents. Nothing is matched approximately. A prediction-market provider is never accepted. Otherwise it is `needs_review` (an unrecognized name, an awarded match) or `invalid`.

**`requires_manual_review`** is also set for: a free-text question whose reported team name is not in the public ballot options (`site/data/<ID>-inputs.json`) — when both teams match known ballot options, a spelling reminder is kept in `ambiguities` without blocking candidate proposal — players tied for 2nd, a date that differs from the registry, a correction or conflict, and every `unresolved` note on the event, including open rule interpretations. A tied game produces no winner at all.

**Flags:** `awaiting_certification`, `manual_review`, `result_due` (expected finish passed, no usable candidate), `overdue` (24 hours after it), `postponed`, `cancelled`, `corrected`, `disputed`.

**How often a source is read:** not until 3 days before the expected finish (14 for a series or tournament); then about daily; from the expected finish on every refresh run until a candidate is valid; daily afterwards to catch corrections, and daily again if nothing is final a week later. Each request has a 15-second limit and is tried at most three times.

**Projections.** The build turns the stored state into the projection’s event-state map: a finished or reported event counts as `completed`, so its prices are no longer shown as a forecast and it reads “awaiting official result”. When `event_status.json` has no entry yet for a registered event, `projection_states()` uses the event’s `expected_completion` timestamp (`scheduled` before it, `completed` at or after it) so registry date updates prevent premature forecast cutoffs. A “not over yet” report is believed only until the expected finish. Points still come only from certified results.

### What is not verified

- No response from CollegeFootballData, CollegeBasketballData, BALLDONTLIE or football-data.org has been seen: no key is registered. Parsers and fixtures follow their published schemas.
- The values `tournament` contains for the NCAA tournament; BALLDONTLIE’s season labels (assumed to be the starting year) and its conference and league values; whether its `dates[]` filter means local or UTC dates; football-data.org’s team names for UEFA clubs.
- The `names` tables for `gl27_cfp` and `gl27_ucl` are pre-seeded from documented CFBD/UEFA spellings against `GL27-inputs.json`, while other choice questions (`march_madness`, `super_bowl`, `stanley_cup`, `nba`, `mlb_opening`) are mostly empty or rely on aliases. Expect the first live candidate for an unmapped team to need a check.

## `prices.json`

`latest`, `market_caps`, `as_of`, `retrieved_at`, `refresh` and `start` keep their meaning; scoring reads only `latest` and `market_caps`. Added:

| Field | Content |
| --- | --- |
| `observations.<series>.<symbol>` | `observed_at` (provider’s quote time, or null), `provider`, `role` (`primary` or `backup`). When the feed gives a price without quote metadata, the last daily bar is used and dated at the start of its day |
| `rate_checks.<instrument>` | the fed funds observation behind the interim value (never the result): `value`, `retrieved_at` (last successful check), `effective_date`, `range_lower`, source |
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
| `retrieval` | automated read-only retrieval | **on** (authorized 2026-12-09) | [`fetch_probabilities.py`](../scripts/fetch_probabilities.py) enforces GET-only `api.elections.kalshi.com/trade-api/v2/markets` and refuses trading endpoints |
| `store_history` | keeping observations | **off** (ephemeral runner snapshot only) | no table, migration or Git commit exists; tracked snapshot files fail the publication check |
| `publish_derived` | showing expected points and projected standings | **on** (authorized 2026-12-09) | built ephemerally into the Pages deploy artifact after the write-back manifest; never committed to Git |
| `publish_raw` | showing probabilities or prices | **off** | no code emits them; the check refuses raw-market keys in a projections file |
| `name_attribution` | naming the provider on the site | **on** (authorized 2026-12-09) | `source_label: "Kalshi"` is written to the ephemeral projections payload |

The Kalshi authorization reference is the [operations log](operations-log.md) entry of 2026-12-09. Tests pin `store_history` and `publish_raw` to `false` and enforce GET-only market reads with zero trading or picks access.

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

**Rough mode (opt-in per question, authorized by Robert, 2026-12-09).** A question with `rough_estimate` in its [market mapping](#market-mapping) may be read with looser limits after the strict rules fail for thinness ([when and how](expected-points.md#rough-estimates-for-thin-markets)). Thresholds live in the mapping entry, not in `data_sources.json`:

| Limit | Strict | Rough (`wimbledon`) |
| --- | --- | --- |
| Largest bid/ask spread for a pick’s own market | `max_spread` 0.05 | `rough_estimate.max_spread` 0.30 |
| Midpoint sum per place | `event_sum_per_place` 0.90–1.20, every unsettled market at its midpoint | `rough_estimate.event_sum_band` 0.80–1.60, a bid of 0 counting as 0 |
| Bid | may be 0 | must be above 0 for a pick |
| Liquidity floor | volume or open interest 100 | the same (not loosened) |

The probability is the bid/ask midpoint, so a long shot with bid 0 and ask 0.02 is 0.01. Age runs from `updated_time`, or from `retrieved_at` when the provider gives none; older than `stale_after_hours` (3) the value is still used and marked `stale`. A market that fails has **no value, never 0** (rough mode counts a bid-0 market as 0 in the event’s sum only, and gives it no value of its own).

**Settlement.** A settled `no` is exactly 0 (`eliminated_per_market`) and a settled `yes` exactly 1 (`settled_yes_per_market`). Both are labelled as coming from market settlement, are not official results and never change one. Their age runs from `retrieved_at` only: a settlement does not grow old, but a snapshot does.

**One event** (all outcomes of one question tier). Two things are judged separately:

- **Can the set be normalized?** Every mapped outcome needs a midpoint or a yes/no settlement, with retrievals within `observation_window_minutes` (60) of each other. A missing, closed, expired, unreadable or inconsistent quote, one without an ask, or a settlement without a result makes the set **incomplete**: no outcome in it gets a value, settled ones included, and it is never normalized.
- **Can one outcome be used?** An outcome with a midpoint that fails only the spread or liquidity rule still counts in the sum below, but has no value of its own: a pick on it is unavailable and the rest of the event stays usable.

Settled outcomes stay at exactly 0 or 1 and each `yes` fills one of the event’s places (1 for a winner or one conference champion, 2 for finalists). The sum band applies **to the unsettled part only**: unsettled midpoints must sum to within `event_sum_per_place` (0.90–1.20) times the places **left**. Only then are they rescaled: `p = midpoint × places left ÷ sum`. The observed midpoint is kept beside the normalized value. More `yes` results than places, too few left to fill them, an outcome still priced after every place is filled, or a normalized value over 1 is `inconsistent`. With both finalists settled `yes` and every other outcome `no`, the set is complete.

Because unusable midpoints are counted, a poor quote (say bid 0, ask 0.05 on a contender) still moves the other normalized values, within the limits of the sum band.

**Runner-up** = P(reaches the final) − P(wins), from normalized values of one finalist set (`reaches_final`), or two conference-champion sets (`wins_conference`) that must both pass. More negative than `runner_up_tolerance` (0.02) is `inconsistent`; a smaller negative becomes 0 and is flagged `clipped_minor_inconsistency`. The two sources must share an observation window. When no usable finalist or conference market exists, three labelled approximations are supported ([expected points](expected-points.md#runner-up-approximation-formulas)): `reaches_final_four` ($\sqrt{P(\text{win}) P(\text{region})} - P(\text{win})$), `knockout_rounds` ($P(\text{win})^{(k-1)/k} - P(\text{win})$ for $k \ge 2$), and `equal_to_win` ($P(\text{runner-up, including ties for 2nd}) = P(\text{win})$ for stroke-play golf `second_place_with_ties`).

**Expected points** combine every unsettled question into one unified Projected total (authorized by Robert, 2026-12-09): `winner_runnerup` [w, r] gives w × P(win) + r × P(runner-up); `exact` p gives p × P(answer) (folding any `folds_into` market outcome such as Ryder Cup `Tie` → `Europe`); closest and ranking questions and unmapped as-if-today props (`scotus`) reuse `glcore`’s interim awards; and the coin flip (`sb_coin_flip`) uses 50/50 (`0.5 × points`).

| Contestant’s state on a question | Counts |
| --- | --- |
| `settled`, `cancelled` | the scorer’s actual points; no estimate |
| `awaiting_certification` (event over or its date passed, an uncertified result, the winner or answer event has a market settled `yes`, or the pick’s market is closed or settled without a result) | nothing, and no estimate |
| `full` | expected points (included in totals; tagged with `source`: `market_odds`, `todays_value`, or `fixed_odds`) |
| `partial` (winner tier only, when a finalist/conference market is unavailable) | a labelled lower bound (`≥pts`), outside totals |
| `unavailable`, with the cause | 0 (`no_odds`), without blocking ranking |
| `no_pick`, `withdrawn` | a certain 0 |

A pick whose market settled `no` gets an exact 0 for that tier; the row says it uses a market settlement. Where the runner-up tier is unavailable it stays `partial` (lower bound outside totals). A settled `yes` in a finalist or conference set means that outcome reaches the final (probability 1) and the question stays open until the winner market settles.

An event-state map (`scheduled`, `in_progress`, `completed`) may be supplied; without one, a question counts as over once its `date` has passed in Eastern time. Projected total = certified points + expected points across every `full` unsettled question for that contestant, rounded half-up to a whole number on Standings and ranked with `glcore.apply_tiebreak`. Questions with no usable market odds yet (or winner-only lower bounds) contribute 0 and do not block ranking.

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

- `rough_estimate` (optional, only on a mapped question): exactly `max_spread` (between 0 and 1) and `event_sum_band` (`[low, high]` around 1). It opts the winner or answer tier in to [rough estimates](expected-points.md#rough-estimates-for-thin-markets); runner-up market sources stay strict. A malformed block fails the check and, in a build, disables rough mode only.
- `coverage`: `full`, `winner_only`, `not_yet`, `blocked` or `excluded`. The last three need a `reason` and carry no markets.
- `verified` is set by a reviewer. Only verified entries produce estimates.
- `exact` questions use an `answer` tier with outcome `is_answer`. An outcome row on an `answer` tier may set `"folds_into": "<primary answer>"` when a third market outcome settles for one of the pool’s choices (e.g. Ryder Cup `Tie` → `Europe`). `wins_conference` sources come in pairs; `reaches_final_four` is a single 4-place set; and `runner_up` may alternatively specify `{"rule": "loses_final", "method": "knockout_rounds", "rounds": k}` ($k \ge 2$) or `{"rule": "second_place_with_ties", "method": "equal_to_win"}`.
- Rejected: an unmapped choice; an answer outside the choices (unless `folds_into` a primary answer); a market mapped twice; one choice with two markets; another season, event or year; `settles` differing from the season file; a finalist-market runner-up rule other than `loses_final` (or a method/rule mismatch); runner-up sources that do not cover the winner outcomes exactly.
- Names match only as the scorer matches them (case, accents, spacing, `aliases.json`, category `aliases`). A pick matching no market or more than one is excluded and flagged, never guessed.

The GL27 mapping (`seasons/GL27/market_map.json`) covers 17 Kalshi events (516 markets), all `full`: `cfp`, `super_bowl`, `nba`, `stanley_cup` (direct finalist/conference runner-up), `ryder_cup` (`KXPGARYDER-RC27` with `Tie` folded into `Europe`), `march_madness` (`KXMARMAD-27`, $k=6$), `ucl` (`KXUCL-27`, $k=4$), `world_series` (`KXMLB-27`, $k=4$ until 2027 AL/NL pennant markets are listed), `wimbledon` (`KXATP-27WIM`, $k=7$; opted in to a rough estimate while the market is thin), and `masters` (`KXPGATOUR-MAST27`, `equal_to_win`). `sb_coin_flip`, `scotus`, and `mlb_opening` stay `excluded` from market mapping and use 50/50 or as-if-today scoring.

## Probability snapshot

The Pages deploy workflow fetches `seasons/<ID>/probability_snapshot.json` ephemerally via [`fetch_probabilities.py`](../scripts/fetch_probabilities.py) (GET-only `/markets`, after the Git write-back manifest), builds `site/data/<ID>-projections.json`, and never commits either file. Git ignores both and `check_publication.py` fails if either is tracked. [`kalshi_adapter.py`](../scripts/kalshi_adapter.py) converts each market object to a neutral quote:

| Provider `status` | Neutral status | `result` read |
| --- | --- | --- |
| `active`, `open` | `open` | none expected |
| `closed`, `disputed` | `closed` | no |
| `determined`, `amended`, `finalized`, `settled` | `settled` | `yes` or `no`; anything else (empty, scalar, void) is `null` |
| anything else | `inactive` (not usable) | no |

A bid of 0 stays 0 and an ask of 1 means no ask. An unreadable bid also drops the ask, so it is not mistaken for 0. A wrong bid field name would read every bid as 0; confirm the names before any use.
