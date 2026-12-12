# Input data contract (v1)

`python3 scripts/validate_inputs.py` checks the hand-maintained data files against this contract. `release-checks.sh` runs it before every commit or deployment. Each problem names the file, ID and JSON path. Messages never include a pick or result value. [Validator](../scripts/validate_inputs.py) · [Tests](../scripts/tests/test_validate_inputs.py)

**Status: in use (release checks).** Version 1 records the rules that every checked-in season already meets. Maintainers have not yet agreed which fields are mandatory at each stage ([#10](https://github.com/roobm22/gentlemens-lunch/issues/10)). Changing a rule means changing `CONTRACT_VERSION`, this page and the tests in the same pull request.

## Every file

- Strict JSON. `NaN`, `Infinity`, `-Infinity` and duplicate object keys are rejected. A duplicate key (two `"jack"` entries in `picks.json`) would otherwise silently keep the last one.
- Every number is finite, including values that overflow, such as `1e999`.
- The generated `site/data/*.json` files get the same strict parse. Browsers cannot read `NaN` or `Infinity`.

## Shared files

| File | Rules |
| --- | --- |
| `players.json` | Player IDs are lowercase letters, digits and `_`. Each player has a `name`. Keys starting with `_` are notes. |
| `history.json` | A list with one entry per season. Each `season` is like `GL26` and appears once. `champions` lists known player IDs. `points` is a whole number. |
| `seasons/index.json` | `seasons` lists distinct IDs, each with a `seasons/<ID>/season.json`. `active` is one of them. Every `seasons/*/season.json` folder is listed. |

## Each listed season

**`season.json`**
- `id` matches the folder, `year` is a whole number, and `status` is a known stage: `planning`, `picks_open`, `draft`, `open`, `locked`, `closed`, `revealed`, `settling`, `live`, `active` or `final`.
- `players` lists distinct IDs from `players.json`.
- Each category has a distinct `id` and a `name`. Its `type` is `winner_runnerup`, `exact`, `closest` or `ranking`. Points are whole numbers, two of them for `winner_runnerup`; `exact` may use a single number.
- Only `closest` questions take a `unit`: `usd`, `index`, `pct`, `rate` or `date`. A `ranking` lists two or more distinct `items`. Any `choices` are distinct text.

**`picks.json`**
- Required from the reveal on, with an entry for every roster player. Before the reveal it may hold only empty values: predictions must not be committed.
- Player and category IDs must exist. A pick is text, a number, `null`, or (for a ranking) a list of names. Booleans and objects are rejected.
- Picks are original predictions, so only their shape is checked. A well-formed pick that cannot score, such as an incomplete ranking or a number written in words, still earns nothing and appears in the build's review list. It is never rewritten.

**`results.json`**
- Required once the season is `final`. A final season needs an official result (`final`, `cancelled` or `postponed`) for every category.
- Category IDs must exist. `status` is `final`, `live`, `pending`, `proposed`, `cancelled` or `postponed`.
- Every official result has a `source` and a valid `date`.
- A `final` result also has its outcome:

  | Type | Outcome |
  | --- | --- |
  | `winner_runnerup` | `winner` and `runner_up` (a name or a list of names) |
  | `exact` | `answer` (text or a number) |
  | `closest` | `value` valid for its unit; see [Scoring inputs](scoring-and-rules.md#scoring-inputs) |
  | `ranking` | `order` listing exactly the category's `items`, once each |

- Certification of seasons after GL26 is checked separately by `certification.py --check`.

**`prices.json`** (optional): strict JSON and finite numbers. Quote freshness and retention are the market refresh's job.

## Documented legacy exceptions

| Where | Exception | Why |
| --- | --- | --- |
| `history.json`, `GL16` | `points` is `null` | The founding season's winning total was never recovered ([GL16 website coverage](scoring-and-rules.md#historical-coverage)). |

No other exception is needed: GL23–GL27 meet every rule above. The GL17–GL22 archives are built from `archive/historical-data/` and checked by the archive tooling (`public_archive_lib.py`). Their generated `site/data` files still get the strict parse here.

## Not covered yet

Separate, versioned schemas for Worker commands, D1 scorer snapshots, public projections and the market and event files (`market_map.json`, `event_status.json`), which have their own `--check` commands. These remain open under #10.
