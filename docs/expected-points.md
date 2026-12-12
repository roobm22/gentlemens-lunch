# Expected points and unified projected standings

**Status: active for GL27** (authorized by Robert, 2026-12-09; Kalshi read-only retrieval, derived publication, and attribution authorized 2026-12-09). Kalshi snapshots and `site/data/*-projections.json` are built ephemerally at Pages deploy time and are never committed to Git.

## One projected number

Standings’ **Projected** column and the **Projected standings breakdown** sheet (opened from the **Market odds ›** button in the leader card) show the **same number** for every player:

$$\text{Projected} = \text{Locked-in certified points} + \sum_{\text{unsettled questions}} \text{expected points}$$

- **Standings and sheet totals** are rounded half-up to whole numbers. Ranks, shared ranks, the leader card, and the defending-champion tiebreak (`glcore.apply_tiebreak`) all use those same rounded whole numbers.
- **Picks tab and per-player breakdown** show each unsettled pick’s expected points to **one decimal** (e.g., `~2.7`, `~0.5`, `~5.0`, `~0.0`), with a visible **Expected points** column header above the chip column. Settled picks keep their awarded-points badge (`+5`, `+3`, `+1`, `–`).
- **Not official.** Points are awarded only from certified results in `results.json`.
- **Fallback when market odds are unavailable** (local builds, Kalshi outage, or expired data): Standings and Picks render the build-time `projection_fallback` precomputed in Python (`site/data/<ID>.json`) from locked-in certified points plus the non-market parts (today’s values for markets/props and 50/50 for the coin flip), visibly labelled **Projected (market odds unavailable)**. Live/expired market odds are never silently mixed, and the frontend performs no scoring of its own.

## Per-question method (GL27)

| Question(s) | Method | Source label | Formula / notes |
| --- | --- | --- | --- |
| `cfp` | Market odds (direct) | Market odds | $5 P(\text{win}) + 3 [P(\text{finalist}) - P(\text{win})]$ from `KXNCAAF-27` and `KXNCAAFFINALIST-27`. |
| `super_bowl`, `nba`, `stanley_cup` | Market odds (conference champions) | Market odds | $5 P(\text{win}) + 3 [P(\text{conference}) - P(\text{win})]$ from championship + both conference events (`KXSB-27` + AFC/NFC, `KXNBA-27` + East/West, `KXNHL-27` + East/West). |
| `world_series` | Market odds + knockout-round estimate | Market odds | `KXMLB-27` winner odds. 2027 AL/NL pennant markets (`KXMLBAL-27` / `KXMLBNL-27`) are not listed on Kalshi yet; uses 4-round postseason model $P(\text{final}) = P(\text{title})^{3/4}$, $P(\text{runner-up}) = P(\text{final}) - P(\text{title})$. Swaps to exact $P(\text{pennant}) - P(\text{title})$ once listed. |
| `march_madness` | Market odds + knockout-round estimate | Market odds | `KXMARMAD-27` winner odds. `KXMARMADROUND-27T2` and `KXMARMADROUND-27F4` omit 2 mapped teams and have unnormalized longshot midpoint sums (4.46 / 6.50); uses 6-round NCAA tournament model ($k=6$): $P(\text{final}) = P(\text{title})^{5/6}$, $P(\text{runner-up}) = P(\text{final}) - P(\text{title})$. (`reaches_final_four` $\sqrt{P(\text{title}) P(\text{region})} - P(\text{title})$ is also implemented for normalized Final Four sets.) |
| `ucl` | Market odds + knockout-round estimate | Market odds | `KXUCL-27` winner odds. `KXUCLROUND-27FINAL` is too wide/unnormalized (midpoint sum 4.97); uses 4-round knockout model ($k=4$: R16, QF, SF, Final): $P(\text{final}) = P(\text{title})^{3/4}$, $P(\text{runner-up}) = P(\text{final}) - P(\text{title})$. |
| `ryder_cup` | Market odds (tie folded into Europe) | Market odds | `KXPGARYDER-RC27` (USA, Europe, Tie). Per Robert’s ruling (2026-12-09), a tie settles as Europe: $P(\text{Europe pick}) = P(\text{Europe}) + P(\text{Tie})$, $P(\text{USA pick}) = P(\text{USA})$, multiplied by 3 points. |
| `masters` | Market odds + winner-odds runner-up estimate | Market odds | `KXPGATOUR-MAST27` winner odds. Because golf allows ties for 2nd and no 2027 top-2 market is listed, estimates $P(\text{runner-up, including ties for 2nd}) = P(\text{win})$ for the same golfer (`equal_to_win`), flagged `runner_up_estimated` and labelled “runner-up estimated from winner odds”. Included in totals. |
| `wimbledon` | Market odds (rough while thin) + knockout-round estimate | Rough estimate: thin market odds / Market odds | `KXATP-27WIM` winner odds with 7-round Grand Slam model ($k=7$: 128-player draw), flagged `runner_up_estimated`. The only question opted in to a [rough estimate](#rough-estimates-for-thin-markets), used while the market is too thin for the strict rules and labelled “Rough estimate: thin market odds” beside the runner-up note. Included in totals. |
| `sb_coin_flip` | Fixed fair odds | 50/50 | $0.5 \times 1 = 0.5$ points for every player with a pick. No market needed. |
| `sp500`, `gold`, `oil`, `bitcoin`, `aapl`, `spcx`, `ant`, `nvda`, `mag7` | As-if-today (`glcore`) | Today’s value | Interim 5/3/1 points `glcore` awards at today’s Yahoo Finance prices / market caps. No volatility model. |
| `fed_rate`, `mlb_opening` | As-if-today (`glcore`) | Today’s value | Interim 5/3/1 points `glcore` awards using today’s reference. For `fed_rate` that is the latest daily federalreserve.gov check (`observations.rate_references`, since PR #100 on 2026-12-12; 4.25% then), with `season.json`’s `reference` only as a fallback when no check exists. For `mlb_opening` it is the scheduled date `2027-03-24` in `season.json`. |
| `scotus` | As-if-today (`glcore`) | Today’s value | No Kalshi market matches “any justice dies, leaves, or announces retirement by 12/23/2027” (existing Kalshi events cover single justices or the full 2029 term). Uses today’s state (no vacancy): `"No"` = 3.0, `"Yes"` = 0.0. |

## Runner-up approximation formulas

Whenever a direct `reaches_final` or conference-champion pair (`wins_conference`) is unavailable or fails normalization, three provider-neutral approximations are supported and always labelled as estimates (`runner_up_estimated`) in the breakdown UI:

1. **From Final Four / region-winner odds (`reaches_final_four`):** assuming equal per-game win probability $s$ in the semifinal and final, $P(\text{title}) = P(\text{region}) \cdot s^2$ and $P(\text{final}) = P(\text{region}) \cdot s$, so:
   $$P(\text{final}) = \sqrt{P(\text{title}) \cdot P(\text{region})}, \qquad P(\text{runner-up}) = \sqrt{P(\text{title}) \cdot P(\text{region})} - P(\text{title})$$
2. **From remaining knockout rounds (`knockout_rounds` with $k \ge 2$):** assuming equal per-round win probability across $k$ knockout rounds, $P(\text{title}) = s^k$ and $P(\text{final}) = s^{k-1}$, so:
   $$P(\text{final}) = P(\text{title})^{(k-1)/k}, \qquad P(\text{runner-up}) = P(\text{title})^{(k-1)/k} - P(\text{title})$$
3. **Stroke-play golf equal-to-win (`equal_to_win` for `second_place_with_ties`):** with no top-2 market and ties for 2nd all counting as runner-up, estimates:
   $$P(\text{runner-up, including ties for 2nd}) = P(\text{win})$$
   Labelled “runner-up estimated from winner odds” in the UI.

## Rough estimates for thin markets

Authorized by Robert, 2026-12-09. A question may opt in, in `seasons/<ID>/market_map.json`, to be estimated from a market that is too thinly traded for the [strict rules](data-sources.md#market-probabilities). Only GL27 `wimbledon` opts in:

```json
"rough_estimate": {"max_spread": 0.30, "event_sum_band": [0.80, 1.60]}
```

**When.** The strict rules are always tried first. Rough values are used only when the strict rules leave some contestant’s pick without a price for one of these reasons: the pick’s market has too wide a spread (`wide_spread`) or too little trading (`low_liquidity`), a market in the event has no ask (`low_liquidity`), or the midpoints sum outside the strict band (`inconsistent`, this check only). It never overrides an expired, missing, ambiguously mapped, closed or unreadably settled market, quotes from different observation windows, or crossed or out-of-range quotes. Once the strict rules price every pick, the strict values are used again and the label disappears.

**Rule.** A market with a bid of 0 (nobody will pay anything) counts as 0; every other open market counts at its bid/ask midpoint. The sum of those midpoints must be within 0.80–1.60, and then:

$$P_i = \frac{\text{midpoint}_i \times \text{places}}{\sum \text{midpoints of markets with a bid above 0}}$$

(a winner has one place; settled outcomes stay at exactly 0 or 1 and each `yes` fills a place). A pick is usable only if its own market has a bid above 0, a spread of at most 0.30 and at least 100 in volume or open interest. **It is all picks or none:** if any contestant’s pick fails that bar or matches no market, or the sum is outside the band, the question is treated exactly as under the strict rules, so rough mode never estimates some pickers while leaving another at 0. A question never mixes rough and strict values.

The runner-up keeps its usual method (for Wimbledon, $P(\text{final}) = P(\text{title})^{6/7}$). Rows carry the flag `rough_estimate_thin_market` and the label “Rough estimate: thin market odds”, and count in totals and ranks. A rough estimate is less reliable than a market-odds one: with wide spreads the midpoint says little about the true chance.

## Market settlements, events in progress, and privacy

- **A knocked-out pick is zero, as far as the market says.** When a market settles `"no"`, its tier is exact `0` and labelled as using a market settlement (not an official result).
- **Once an event is over**, or a winner/answer market settles `"yes"` (including `"Tie"` on `ryder_cup`), the question shows **Awaiting official result** and carries no estimate until Robert certifies it.
- **No pick is zero**, and so is a withdrawn contestant.
- **Nothing appears before the reveal.** [`expected_points.py`](../scripts/expected_points.py) refuses any season not cleared by `publication.py`.

## For maintainers

[`expected_points.py`](../scripts/expected_points.py) computes both the unified deploy-time payload (`site/data/<ID>-projections.json`) and the build-time non-market `projection_fallback` embedded in `site/data/<ID>.json` using [`glcore.py`](../scripts/glcore.py) for certified results, as-if-today awards, and tiebreaks, and [`probabilities.py`](../scripts/probabilities.py) for normalized market odds. Committed `site/data/<ID>.json` keeps `glcore`’s interim `standings_projected` (zero Kalshi-derived values) for internal consumers (`weekly_snapshot.py`, `d1_scoring_bridge.py`, `check_publication.py`, `rule_config.py`). Rules and thresholds: [market probabilities](data-sources.md#market-probabilities).
