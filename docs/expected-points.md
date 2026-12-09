# Expected points

**Status: built and tested on synthetic data only. Not shown for any season**, because the written permission needed to use and publish market data does not cover it yet ([what is outstanding](phase6-data-automation-plan.md#outstanding-authorization-requirements)).

## For contestants

A projection answers “what are my open sports and event picks worth on average right now?” It is **not a score**: points are awarded only from certified results, and the Standings table stays the official record. When enabled for a revealed season, expected points appear in two places without adding another navigation tab: a **Market odds ›** button inside the Standings leader card (opening the full Market odds outlook sheet with ranked totals and expandable per-player breakdowns), and compact `~pts` / `≥pts` chips next to unsettled picks on the Picks tab (with a short legend line that opens the same sheet).

- **Expected points are points times chance.** On a question worth 5 for the winner and 3 for the runner-up, a pick with a 23% chance to win and a 14% chance to finish second is worth 5 × 0.23 + 3 × 0.14 = 1.57 points. You will actually get 5, 3 or 0.
- **Chances come from prediction-market prices.** A market price is one estimate, not a fact.
- **Totals compare like with like.** Only questions where every contestant’s pick has complete data are added up. The page says how many that is, and shows no ranking when there are too few.
- **Missing is not zero.** A question without a usable price is listed as such and left out of everyone’s total. Where only the winner price exists, you see “at least” that much, outside the total.
- **A knocked-out pick is zero, as far as the market says.** When the market has settled against your pick, it is worth 0 in the projection and the page says it relies on a market settlement. That is not an official result.
- **No pick is zero**, and so is a withdrawn contestant.
- **Once an event is over**, or the market has settled on a winner, it shows “Awaiting official result” until the result is certified.
- **Nothing appears before the reveal**, because your expected points would give away your pick.

## For maintainers

[`expected_points.py`](../scripts/expected_points.py) does the arithmetic and uses the one scorer for certified results; it never writes results, standings or archives. Rules and thresholds: [market probabilities](data-sources.md#market-probabilities). Enabling and disabling: [operations runbook](operations-runbook.md#expected-points-disabled).

**Authorization note.** Derived values can sometimes be inverted to recover raw probabilities: a winner-only lower bound divided by its points, a yes/no question’s value divided by its points, or a total that rests on one question. Permission to publish derived values (`publish_derived`) may therefore effectively disclose raw probabilities. This is an [open question for the maintainers to put to Kalshi](phase6-data-automation-plan.md#outstanding-authorization-requirements) before that flag is turned on; the code’s gating does not address it.
