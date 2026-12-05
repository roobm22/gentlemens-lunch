# Data sources and observations

Where market values and event results come from, and how one observed value is described. Part of [Phase 6](phase6-data-automation-plan.md). Settlement rules stay in `seasons/<ID>/season.json`; nothing here changes how a question is scored. Nothing here fetches data yet: the daily price refresh is still [`fetch_prices.py`](../scripts/fetch_prices.py).

## Registry

[`data_sources.json`](../data_sources.json) is reviewed by hand in a PR. Check it with:

```sh
python3 scripts/sources.py --check
```

[`release-checks.sh`](../scripts/release-checks.sh) and PR CI run the same check. It reads the registry, `seasons/index.json` and each `season.json`; it reads no picks or results and uses no network.

| Section | One entry per | Main fields |
| --- | --- | --- |
| `providers` | organization or feed | `url`, `authentication` (`none`, or `free_api_key` with the secret’s **name**), `rate_limit`, `terms_summary`, `terms_url`, `status` (`active`, `candidate`, `manual_reference`, `disabled_pending_authorization`), `interim_only` |
| `instruments` | market value | `symbol` (the `prices.json` key), `asset_class`, `unit`, `sources` (exactly one `primary`, plus `backup_candidate`s), `observation`, `timezone`, `calendar`, `refresh_target`, `freshness`, `settlement`, `unresolved` |
| `events` | non-price question | `season`, `category_id`, `official_provider`, `expected_completion_date` (the category’s `date`), `result_source_status`, `freshness`, `unresolved` |

`seasons` lists the seasons the registry must cover; every season that is not `final` has to be listed. Price and market-cap categories are matched to instruments by their `live` settings, other categories by `season_categories` or an event entry.

### What the checker rejects

- an unknown provider, or use of a provider that is disabled pending authorization
- a repeated key or id, or two entries for the same symbol or category
- a missing or unknown field, or a value outside its allowed list
- an instrument without exactly one primary source
- an interim-only feed marked settlement-eligible or named as a settlement or cross-check source
- anything shaped like a credential (only secret and environment variable names belong here)
- a category in a covered season with no entry
- a backup in a different unit from the primary without a `conversion_note`
- an empty settlement source without an `unresolved` note

### Settlement sources

`official_providers` and `official_provider` follow the wording in the season file (`settles` and `settlement`). `cross_check_providers` records a named second source. Where the season names none (GL27 `scotus`), the entry is empty and `unresolved`. For sports questions the season says “official result from the league or event organizer, confirmed with a second source”; the second source is not recorded here.

These stay open for Robert: the source of the Bitcoin 4:00 pm ET price, corporate actions and listing changes (never adjusted automatically), and the other [open rule interpretations](open-rule-interpretations.md).

### Unverified facts

`"unverified"` means a fact was not confirmed from the provider’s own pages. Terms were reviewed on the `terms_checked_on` date and can change. The home page addresses of the event organizers (other than `rydercup.com`, which the season names) have not been checked, and neither have their terms. Whether the interim feed’s `ANT` and `SPCX` symbols are the intended shares is unverified, as is whether its `GOOG` market cap includes every share class.

A summary of terms is not permission. The interim Yahoo Finance feed in use today needs a maintainer’s review of its terms.

## Freshness thresholds

Approved defaults, recorded per entry:

| Data | Stale after |
| --- | --- |
| Stocks and indices | 2 trading hours |
| Commodities | 2 applicable trading hours |
| Bitcoin | 2 hours |
| Fed funds rate | 2 business days without a successful check |
| Sports and event results | overdue 24 hours after expected completion |

Only the wall-clock Bitcoin threshold is evaluated today. Trading-hour and business-day thresholds need market calendars (Phase 6.2); until then those values report `unknown`. Result tracking comes in Phase 6.4.

## Observations

[`observations.py`](../scripts/observations.py) describes one value, and `from_prices()` derives observations from the existing `prices.json` without changing that file’s format.

| Field | Meaning |
| --- | --- |
| `value`, `unit` | the number, or `null` when there is nothing usable (never `0` as a stand-in) |
| `source`, `role` | provider id and its identifier; `primary` or `backup` |
| `observed_at` | when the provider says the value was true; `null` when unknown, which is always the case for today’s feed |
| `retrieved_at` | when it was last retrieved successfully |
| `freshness` | `fresh`, `stale`, `closed_market` or `unknown` |
| `availability` | `available`, `retained` (last valid value kept after a failed refresh) or `unavailable` |
| `validation` | `valid`, `invalid` or `flagged` (needs a person) |
| `reason` | warning or error text |

Retrieval time is not observation time: fetching an old quote today does not make it new.
