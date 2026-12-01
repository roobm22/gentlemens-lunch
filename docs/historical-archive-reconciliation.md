# Historical Archive Recovery & Definitive Scoring Audit (`GL16`–`GL26`)

> **Scope & Authority Notice:** This document presents the Phase 3.5 historical email recovery, primary-source archival preservation, and definitive scoring audit covering every Gentlemen’s Lunch contest from the inaugural **1st Annual (`GL16`, 2016)** through the **11th Annual (`GL26`, 2026)**.
>
> - **Official records preserved separately:** Original official champions, contemporaneous standings, retroactive legacy `family-bets` import values, and independent scoring verification are stored and labeled separately so official history is never silently overwritten.
> - **Authorized `history.json` update & untouched season inputs:** With explicit maintainer authorization, `history.json` (and `site/data/index.json` Hall of Champions) now records all 11 confirmed champions (`GL16`–`GL26`) and corrects `GL22`'s runner-up note to the official final standings (`Carlos 39, Pablo 35`). Official `seasons/GL23`–`GL27`, `forms/`, and `scripts/glcore.py` remain untouched.
> - **Public-repository privacy boundary:** Every branch of this GitHub repository is public even when excluded from GitHub Pages. Zero raw emails, email addresses, private headers, credentials, edit links, Venmo payment identifiers, personal travel/family files, or non-contestant personal medical details are committed. The 3 raw `GL21` binary source documents are withheld offline for non-contestant privacy, and `GL21` Category 15 is redacted in `archive/historical-data/GL21.json` while preserving all official and verified point totals.

---

## 1. Executive Summary & 11-Season Master Table (`GL16`–`GL26`)

All **11 seasons (`GL16`–`GL26`)** now have **confirmed official champions** backed by contemporaneous emails, original Word/PDF documents, and/or official Excel standings workbooks.

| Season | Year | Edition | Players | Official Champion (Confirmed Primary Source) | Official Pts | Independent Verified Champion & Pts | Legacy `family-bets` Lead | Audit Outcome |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **GL16** | 2016 | 1st Annual | 6 (`carlos, bob, pablo, robert, tony, jose`) | **Carlos Molina** (`GL17` Welcome DOCX: *"landslide victory"*) | Unknown (`null`) | **Carlos Molina** *(partial archive)* | Not present | Earliest contest confirmed; Feb 19 intermediate standings recovered; full pick sheets unavailable. |
| **GL17** | 2017 | 2nd Annual | 8 *(+Jack, +Max)* | **Pablo Molina** (`2017-11-25` email + `GL18` Welcome/PDF header) | **27** | **Pablo Molina (27)** | Pablo 27 | Official & verified champion agree. Jun 13 checkpoint matches 100%; prior discrepancies were `family-bets` import bugs, not Pablo. |
| **GL18** | 2018 | 3rd Annual | 7 active *(Max = DNP)* | **Bob Heaps** (`2018-11-21` email + `GL19` Welcome DOCX) | **36** | **Bob Heaps (33)** *(35 w/ 80°F)* | Bob 33 | Official & verified champion agree. Max formally withdrew (`2018-02-05` ruling). 2 subtle non-champion-changing errors found (Gold & Aug temp). |
| **GL19** | 2019 | 4th Annual | 8 | **Pablo Molina** (`2019-12-23` email + `2019-12-27` payout) | **31** | **Pablo Molina (31)** | Bob/Max 30–30 *(buggy)* | **100% EXACT MATCH — ZERO commissioner errors across all 20 questions / 160 picks!** Earlier Bob/Max tie was caused entirely by 4 `family-bets` import bugs (GE `$6.94` vs actual **`$11.16`**, Masters T2, aliases). |
| **GL20** | 2020 | 5th Annual | 8 | **Pablo Molina** (`2020-11-27` payout + `2021-01-10` launch email) | **26** *(23 excl. Senate)* | **Pablo Molina (26)** *(23 excl. Senate)* | Pablo 25 | Official & verified champion agree under every Senate scenario. Robert's emailed `$385` Boeing pick confirmed accepted; 1 non-champion-changing Oil error (`Bob 1 -> Max 1`). |
| **GL21** | 2021 | 6th Annual | 8 | **Jack Heaps** (`2021-12-26` email + `GP Standings 2021.xlsx`) | **37** | **Jack Heaps (34)** | Jack 37 | Official & verified champion agree. 12/23/2021 holiday settlement recovered; 4 workbook cell errors found (incl. Q15 col shift `Max -> Jack`). |
| **GL22** | 2022 | 7th Annual | 8 | **Jack Heaps** (`2022-11-26` email + `GP Standings 2022.xlsx` + `history.json`) | **40** | **Jack Heaps (40)** | Jack 40 | All 208 original picks recovered! 207/208 cells match; 1 workbook omission (Q16 Olympic Hockey: Tony `+2` -> 29). `history.json` `"Pablo and Carlos 37"` traced to preliminary Nov 22 workbook. |
| **GL23** | 2023 | 8th Annual | 8 | **Robert Molina** (`2023-12-23` email + `GL Final Standings 2023.xlsx` + `history.json`) | **40** | **Robert Molina (40)** | Robert 40 | 23/24 categories match `seasons/GL23/*`; 1 Biden Approval discrepancy (`Bob 28 / Tony 27` in final workbook vs `Tony 31 / Bob 24` in repo). |
| **GL24** | 2024 | 9th Annual | 8 | **Jack Heaps** (`2024-11-29` email + `GL Standings 2024.xlsx` + `history.json`) | **52** | **Jack Heaps (52)** | Jack 52 | **100% exact match** between recovered final workbook and `seasons/GL24/*` + `site/data/GL24.json` (cosmetic `NYT`/`UBER` label note only). |
| **GL25** | 2025 | 10th Annual | 8 | **Bob Heaps** (`2025-12-24` final email + `history.json`) | **32** | **Bob Heaps (32)** | Bob 31 *(legacy)* | **100% exact match** between Dec 24 email and `seasons/GL25/*`; Dec 16 snapshot workbook matches `scripts/glcore.py` on **168/168 cells**. |
| **GL26** | 2026 | 11th Annual | 8 | **Bob Heaps** (45–45 defending-champion tiebreak over Pablo; `seasons/GL26/*` + `history.json`) | **45** | **Bob Heaps (45)** | Audit PDF Bob 45 | **100% exact match** with `seasons/GL26/*`; Nov 26 emails preserve the Bitcoin 4pm (`$60,180`) vs 11:59pm (`$60,890`) vote history. |

**Confirmed Championship Tally (`GL16`–`GL26`, 11 seasons):**
- **Pablo Molina (3):** `GL17`, `GL19`, `GL20`
- **Bob Heaps (3):** `GL18`, `GL25`, `GL26`
- **Jack Heaps (3):** `GL21`, `GL22`, `GL24`
- **Carlos Molina (1):** `GL16`
- **Robert Molina (1):** `GL23`

---

## 2. Historical Scoring-Rule Evolution (`2016`–`2026`)

Historical seasons were audited using the **contemporaneous rules in force for each season**, rather than retroactively forcing modern rules onto earlier years:

| Era | Seasons | Closest-Numeric Tie Rule | Evidence |
| --- | --- | --- | --- |
| **Founding & Pablo Era I** | `GL16`–`GL19` | **Standard competition ranking** (`1, 2, 2 -> skip 3`; `1, 1, 1 -> skip 2 & 3`) | Explicitly stated in Pablo’s `2018-09-07` email (*"Robert (79.9) picks up 5 points and since Carlos and Bob (81) tied for 2nd place, I am awarding them each 3 points"*, awarding 0 to 4th-placed Pablo at `81.7`). |
| **Transition & Robert Era** | `GL20`–`GL26` | **Dense tier ranking** (`1, 1 -> 5, 5`; next distinct distance -> `3`; next -> `1`) | Confirmed in Pablo’s `2020-11-24` tally (`DJIA: Jose/Carlos 5, Robert 3, Bob 1`; `Apple: Pablo/Anthony 5, Bob 3, Jack 1`; `Bitcoin: Max 5, Jack 3, Carlos/Pablo 1`) and carried through Robert’s `GL21`–`GL26` workbooks and `scripts/glcore.py`. |
| **Overall Season Tiebreak** | `GL26` onward | **Defending champion retains title** on tied nonzero first place (opt-out `co_champions` available) | Codified in `seasons/GL26/season.json` and Commissioner’s `2026-11-28` ruling (Bob 45 over Pablo 45). |

---

## 3. Intensive Forensic Audit: `GL19` (4th Annual, 2019)

### 3.1 Verdict
- **Official Announced Champion:** **Pablo Molina — 31 points** (confirmed by Pablo’s `2019-10-31` pre-market email, `2019-12-23` final market-close email, and `2019-12-27` $20 winner Venmo payout).
- **Independently Verified Champion (all 20 questions × 160 predictions):** **Pablo Molina — 31 points**.
- **Commissioner Scoring Errors Found:** **0 (zero)**. Pablo scored every single one of the 20 categories and 160 predictions accurately under 2019 rules.

### 3.2 Complete Standings Reconciliation (`GL19`)

| Rank | Player | Oct 31 Email (13 Events) | Oct 31 Independent | Dec 23 Markets (7 Events) | Official Final (`2019-12-23`) | Independent Verified Final | Retroactive `family-bets` (Erroneous) | Delta (`family-bets` vs Official) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | **Pablo** | 21 | 21 | +10 *(Gold 5, GE 5)* | **31** | **31** | 26 | **-5** *(GE bug)* |
| T-2 | **Bob** | 14 | 14 | +16 *(DJIA 5, Oil 5, BTC 3, AMZN 3)* | **30** | **30** | 30 | 0 |
| T-2 | **Max** | 25 | 25 | +5 *(AMZN 5)* | **30** | **30** | 30 | 0 *(-3 Masters, +3 GE cancelled out!)* |
| 4 | **Robert** | 20 | 20 | +5 *(AAPL 3, Gold 1, Oil 1)* | **25** | **25** | 23 | -2 *(-3 Masters, +1 GE)* |
| 5 | **Carlos** | 11 | 11 | +13 *(DJIA 3, Gold 3, Oil 3, GE 3, AAPL 1)* | **24** | **24** | 18 | -6 *(-3 Harper alias, -3 GE)* |
| 6 | **Tony (Anthony)** | 14 | 14 | +5 *(AAPL 5)* | **19** | **19** | 14 | -5 *(-5 NBA alias)* |
| 7 | **Jose** | 13 | 13 | +5 *(BTC 5)* | **18** | **18** | 18 | 0 |
| 8 | **Jack** | 11 | 11 | +4 *(DJIA 1, BTC 1, GE 1, AMZN 1)* | **15** | **15** | 19 | +4 *(+4 GE bug)* |

### 3.3 Why Earlier Recovery (`family-bets`) Showed a Bogus Bob–Max 30–30 Tie
The earlier Phase 3.5 baseline inherited four retroactive import bugs from `family-bets/instance/2019_import.json`:

1. **GE Stock Price (`2019-12-23`) — Split/Spinoff Adjustment Corruption (`-5` Pablo, `-3` Carlos, `+4` Jack, `+3` Max, `+1` Robert):**
   - `family-bets` imported GE as **`$6.94`**, which is a retroactively adjusted Yahoo Finance number divided by 8 after GE’s August 2021 **1-for-8 reverse stock split** and subsequent **GE HealthCare (`GEHC`)** and **GE Vernova (`GEV`)** spinoffs.
   - **Verified Actual As-Traded NYSE Close on Dec 23, 2019: `$11.16`** — independently confirmed by:
     1. Pablo’s contemporaneous `2019-12-23` email listing `GE 11.16` (`Pablo 5, Carlos 3, Jack 1`);
     2. General Electric’s 2020 SEC proxy filing confirming `$11.16` unadjusted year-end close; and
     3. Market data parity showing identical adjusted closes (`$53.87`) on both Dec 23 and Dec 31, 2019 (`$11.16 × 8 × ~0.781 [GEHC] × ~0.774 [GEV] ≈ $53.97`).
   - Against `$11.16`: **Pablo `$12`** (`$0.84` off) = **5 pts**, **Carlos `$14`** (`$2.84` off) = **3 pts**, **Jack `$7.50`** (`$3.66` off, edging Jose `$15` at `$3.84` off by `$0.18`) = **1 pt**.
2. **2019 Masters Runner-Up Tie (T2) Omitted (`-3` Max, `-3` Robert):**
   - Tiger Woods won at `-13`; **Dustin Johnson (Max), Brooks Koepka (Robert), and Xander Schauffele tied for 2nd at `-12`**.
   - Pablo’s `2019-10-16` and `2019-10-31` emails confirm Max and Robert both received `3` runner-up points. `family-bets` listed only `Xander Schauffele`, robbing Max of 3 points (which coincidentally cancelled Max’s bogus `+3` on GE, masking the error at `30`) and Robert of 3 points.
3. **Alias Misses (`-3` Carlos on Bryce Harper, `-5` Anthony on NBA Finals):**
   - Pablo properly credited Carlos’s shorthand `PHILLI` (`+3`) and Anthony’s `Raptors` (`+5`). `family-bets` scored both as `0`.
4. **Crude Oil Transcription Typo:**
   - `family-bets` transcribed Jack’s `$51.20` as `5120` (no points impact against `$60.52`–`$60.68`).

### 3.4 Question-by-Question Verification (`GL19`, All 20 Categories)

| # | Category | Verified Actual Outcome (2019) | Official (`2019-12-23`) & Independent Awards (100% Match) |
| --- | --- | --- | --- |
| 1 | Super Bowl LIII | New England Patriots def. Los Angeles Rams | Bob 3, Jose 3, Max 3, Robert 3 *(all picked Rams RU)* |
| 2 | Groundhog Day | No shadow | Jack 3, Max 3, Tony 3 |
| 3 | Bryce Harper Team | Philadelphia Phillies | Carlos 3 (`PHILLI`), Robert 3 |
| 4 | Manny Machado Team | San Diego Padres | *(none)* |
| 5 | March Madness | Virginia def. Texas Tech | *(none)* |
| 6 | Masters | Tiger Woods (`-13`); **T2:** Dustin Johnson, Brooks Koepka, Xander Schauffele (`-12`) | Pablo 5; Max 3 (DJ), Robert 3 (Koepka) |
| 7 | US Open Golf | Gary Woodland; RU Brooks Koepka | Bob 3, Max 3, Pablo 3 |
| 8 | Stanley Cup | St. Louis Blues def. Boston Bruins | *(none)* |
| 9 | NBA Finals | Toronto Raptors def. Golden State Warriors | Jose 5, Tony 5 (`Raptors`); Bob 3, Carlos 3, Jack 3, Max 3, Pablo 3, Robert 3 |
| 10 | Men’s Wimbledon | Novak Djokovic def. Roger Federer | Bob 5, Carlos 5, Jack 5, Jose 5, Pablo 5, Robert 5; Tony 3 |
| 11 | British Open | Shane Lowry; RU Tommy Fleetwood | *(none)* |
| 12 | UEFA Champions League | Liverpool def. Tottenham | Max 5 |
| 13 | World Series | Washington Nationals def. Houston Astros | Max 5, Pablo 5; Robert 3, Tony 3 |
| 14 | DJIA (12/23/2019) | `28,551.53` (Pablo cited `28,551`) | Bob 5 (`28,100`), Carlos 3 (`27,000`), Jack 1 (`26,955`) |
| 15 | COMEX Gold (12/23/2019) | `$1,488.70` (Pablo cited `1,489`) | Pablo 5 (`$1,400`), Carlos 3 (`$1,350`), Robert 1 (`$1,330`) |
| 16 | Crude Oil (12/23/2019) | `$60.52` / `$60.68` (Pablo cited `60.68`) | Bob 5 (`$60.20`), Carlos 3 (`$60`), Robert 1 (`$62`) |
| 17 | Bitcoin (12/23/2019) | `$7,355.63` / `$7,337.63` (Pablo cited `7,337.63`) | Jose 5 (`$7,500`), Bob 3 (`$6,999`), Jack 1 (`$5,500`) |
| 18 | Amazon (12/23/2019) | `$1,793.00` *(pre-20:1 split)* | Max 5 (`$1,800`), Bob 3 (`$1,825`), Jack 1 (`$1,850`) |
| 19 | Apple (12/23/2019) | `$284.00` / `$284.15` *(pre-4:1 split)* | Tony 5 (`$235`), Robert 3 (`$225`), Carlos 1 (`$215`) |
| 20 | General Electric (12/23/2019) | **`$11.16`** *(actual unadjusted NYSE close)* | **Pablo 5 (`$12`), Carlos 3 (`$14`), Jack 1 (`$7.50`)** |

*(Exact per-player awards for all 20 categories are stored machine-verifiably in [`archive/historical-data/GL19.json`](../archive/historical-data/GL19.json).)*

---

## 4. Season-by-Season Audits (`GL16`–`GL18`, `GL20`–`GL26`)

### 4.1 `GL16` (1st Annual, 2016) — Newly Confirmed Founding Contest
- **Primary Evidence:** 4 dated 2016 emails (`2016-02-02`, `2016-02-19`, `2016-11-18`, `2016-11-23`) plus [`Welcome to the 2nd annual Molina Gentleman's Luncheon.docx`](../archive/historical-sources/GL17/Welcome%20to%20the%202nd%20annual%20Molina%20Gentleman's%20Luncheon.docx).
- **Founding Roster (6 players):** Carlos, Bob, Pablo, Robert, Tony, Jose (`Jack` and `Max` joined in `GL17`).
- **Official Champion:** **Carlos Molina** (*"landslide victory in the 1st annual contest"*). Exact final point total and individual pick sheets were not recovered and are stored as `null` / `partial_archive` (never fabricated).
- **Intermediate Standings (`2016-02-19`):** Carlos 11, Pablo 6, Bob 5, Robert 4, Jose 3, Tony 1 (after 2 end-of-2015 market closes [18 pts], Super Bowl 50 [Carlos/Jose +3 on Panthers RU], and Groundhog Day [Pablo/Robert +3 on No shadow]).

### 4.2 `GL17` (2nd Annual, 2017)
- **Official Champion:** **Pablo Molina — 27 points** (`2017-11-25` official email + `GL18` Welcome DOCX/PDF header).
- **Checkpoint Verification (`2017-06-13` email):** Pablo 22, Bob 19, Jack 17, Robert 14, Tony 13, Jose 11, Carlos 10, Max 10 — **100% match** across all 10 resolved categories through June 13! This proves Pablo properly scored Max (`Patriots` +5), Jose (`Penguins` +5), and all 8 players on NBA Finals; all previously observed gaps were retroactive `family-bets` import bugs.
- **Remaining 4 Events:** US Open Golf (`Brooks Koepka` -> Pablo `+5 = 27`), Wimbledon (`0`), World Series (`0`), August 2017 DCA Mean Temp (NOAA NCEI verified **`77.4°F`** -> Jose/Robert/Max tied at `80°F` for 1st = 5 each). Standard competition ranking gives Pablo **27**, Bob 19, Robert 19, Jack 17, Jose 16, Max 15, Tony 13, Carlos 10; dense-tier sensitivity gives Bob 22 and Jack 18. Pablo wins cleanly under both.
- **Minor Notes:** On `2016-12-30` Gold (`$1,152`), Anthony wrote `12,030`; Pablo noted the typo and awarded 3rd place (`1` pt) to Robert (`1,205`). On Snowfall (`3.4"`), Pablo read Jack’s `9.5` as `9.6` (still 1st, 5 pts).

### 4.3 `GL18` (3rd Annual, 2018)
- **Official Champion:** **Bob Heaps — 36 points** (`2018-11-21` email + `GL19` Welcome DOCX).
- **Official Standings (`2018-11-21`):** Bob 36, Robert 31, Jack 27, Tony 22, Carlos 17, Pablo 16, Jose 14; **Max Molina = DNP**.
- **Max Molina Withdrawal Ruling (`2018-02-05`):** Pablo formally documented that Max withdrew after submitting an incomplete sheet (4 blanks: DJIA, Gold, Crude Oil, Best Picture): *"Max would have been tied for 1st place with 6 points, but he indicated that he is sitting out this year. He had started with an incomplete sheet, so he is indicating that he never formally decided to participate."* Max’s PDF sheet is preserved with `withdrawn_dnp_players: ["max"]` (hypothetical score if counted: `24` pts).
- **Two Confirmed Subtle Non-Champion-Changing Scoring Errors:**
  1. **COMEX Gold (`2018-11-21`):** Pablo cited `$1,226.50` (COMEX settlement `$1,225.80`), awarding Jose (`$1,200`) 5 and Jack (`$1,295`) 3, but gave 3rd place (`1` pt) to **Bob (`$1,305.01`, diff `$78.51`/`$79.21`)** instead of **Anthony (`$1,148.30`, diff `$78.20`/`$77.50`)** — Anthony beat Bob by `$0.31` even on Pablo’s own price (`Bob -1 -> 35`, `Tony +1 -> 23`).
  2. **August 2018 DCA Mean Temp:** Pablo cited rounded `80°F` (Robert `79.9` = 5, Bob/Carlos `81` = 3 each, 3rd skipped). Official NOAA NCEI mean temp was **`79.3°F`**, giving **Jose (`78`, diff `1.3`)** solo 2nd (`3` pts) and Bob/Carlos (`81`, diff `1.7`) tied for 3rd (`1` pt each) -> `Bob 33, Robert 31, Jack 27, Tony 23, Jose 17, Pablo 16, Carlos 15`.
- **Verified Verdict:** **Bob Heaps still wins `GL18` cleanly** (`35` or `33` vs Robert `31`).

### 4.4 `GL20` (5th Annual, 2020)
- **Official Champion:** **Pablo Molina — 26 points** *(23 excluding Senate)*, confirmed by `2020-11-27` $20 payout, Robert’s `2021-01-10` GL21 launch email (*"Pablo was able to secure another victory"*), and Pablo’s `2024-10-29` email.
- **Key Recoveries:**
  - **Robert’s Boeing (`$385`):** The Dec 26 `Welcome` revision added Boeing over the Dec 24 draft; Robert’s page-6 sheet came from the Dec 24 draft, and on `2019-12-31` Robert emailed asking to add `BA $385`, which Pablo accepted (awarding Robert 3 pts in his `2020-11-24` tally). `family-bets` had entered `0`.
  - **COVID-19 Cancellations (`2020-10-06`):** March Madness, Wimbledon, and British Open officially cancelled (`0` pts).
  - **Dense-Tier Tie Rule Adopted (`2020-11-24`):** Confirmed on DJIA, Apple, and Bitcoin.
- **Confirmed Error & Sensitivity:**
  - **Crude Oil (`$45.71`):** Pablo’s `2020-11-24` tally gave 3rd (`1` pt) to Bob (`$56.20`) instead of **Max (`$55.00`, closer)** (`Bob 19 -> 18`, `Max 12 -> 13`).
  - **2020 U.S. Senate Majority Caveat:** On Nov 25, 2020, Republicans led `50–48` ahead of the Jan 5, 2021 Georgia runoffs won by Democrats (`50–50` + VP tiebreak). **Pablo Molina wins cleanly under all three scenarios:** Senate=R (`Pablo 26, Robert 24, Carlos 21`), Senate excluded (`Pablo 23, Robert 21, Carlos 18`), Senate=D (`Pablo 23, Robert 21, Carlos 18, Jose 18`).

### 4.5 `GL21` (6th Annual, 2021)
- **Official Champion:** **Jack Heaps — 37 points** (`2021-12-26` email + offline `GP Standings 2021.xlsx`: Jack 37, Robert 32, Carlos 26, Bob 24, Jose 24, Pablo 24, Max 22, Tony 21). All 192 cells in `GP Standings 2021.xlsx` match `legacy_recorded_scores` 100%.
- **Privacy Redaction (Public Repository):** Because Category 15 referenced a non-contestant family member's personal medical milestone, the 3 raw `GL21` binary files (`Welcome to the 6th annual...docx`, `Gentlemen's Luncheon 2021 Picks.docx`, and `GP Standings 2021.xlsx`) are **withheld from public Git** (checksums recorded in `archive/historical-sources/MANIFEST.json` under `withheld_for_privacy`), and Category 15's prompt, outcome date, and individual guesses are redacted in `archive/historical-data/GL21.json` (`family_milestone_date_redacted`) so the private date cannot be triangulated publicly. All 24 category scores and all 184 other original `GL21` predictions are preserved intact.
- **Settlement Date Recovered (`2021-12-23`):** Because Dec 24, 2021 was the observed Christmas Eve market holiday, rows 32–40 of `GP Standings 2021.xlsx` explicitly record `12/23 Price` closes (`NASDAQ 15653`, `DJIA 35950`, `Gold 1811`, `Oil 73.79`, `BTC 49038`, `TSLA 1067`, `AAPL 175`, `PTON 37.15`, `MRNA 253`).
- **Four Confirmed Workbook Errors (none changes Jack’s championship):**
  1. **Category 15 Redacted Personal Milestone Date (Row 17 — Column Shift Bug):** Robert’s `2021-04-19` scoring email explicitly confirmed Carlos `5`, **Max `3`**, Bob `1`, Jack `0`. In `GP Standings 2021.xlsx`, `3` was entered in column `G` (Jack) instead of column `F` (Max) -> **Jack `37 -> 34`, Max `22 -> 25`**.
  2. **Q17 DJIA (Row 19):** Lookup cell `W33` says `Jose/Carlos ($33,000)`, but Row 19 gave `3` to Jose (`E19`) and left Carlos (`D19`) blank -> **Carlos `26 -> 29`**.
  3. **Q21 Tesla (Row 23):** Lookup cell `Y37` says `Anthony/Robert ($1,000)`, but Row 23 gave `1` to Robert (`I23`) and left Tony (`J23`) blank -> **Tony `21 -> 22`**.
  4. **Q22 Apple (Row 24):** Lookup cell `Y38` says `Jose/Bob/Anthony ($150/$150/$200 vs $175)`, yet Row 24 left Bob (`K24`) blank. Against AAPL’s exact unadjusted 12/23/2021 close (**`$176.28`**), Anthony (`$200`, diff `$23.72`) was solo 3rd ahead of Jose/Bob (`$150`, diff `$26.28`) -> **Jose `24 -> 23`** (or under rounded `$175`, Bob `24 -> 25`).
- **Verified Verdict:** **Jack Heaps still wins `GL21` cleanly (`34` vs Robert `32`, Carlos `29`, Max `25`, Bob `24`, Pablo `24`, Jose `23`, Tony `22`)**.

### 4.6 `GL22` (7th Annual, 2022) — All 208 Original Predictions Recovered
- **Official Champion:** **Jack Heaps — 40 points** (`2022-11-26` championship email announcing the first *"Burgundy Jacket"* + [`GP Standings 2022.xlsx`](../archive/historical-sources/GL22/GP%20Standings%202022.xlsx) + `history.json`).
- **Full Picks Recovery (208/208):** Recovered from [`Gentlemen's Luncheon 2022 Picks.docx`](../archive/historical-sources/GL22/Gentlemen's%20Luncheon%202022%20Picks.docx) (6 Word tables for Robert, Bob, Pablo, Jose, Max, Carlos + 2 visually transcribed embedded table screenshots for Jack and Anthony; Pablo updated Q16 Olympic hockey from `Russia` on Jan 4 to `Russia, Finland, Sweden` by May 17).
- **Resolution & Correction of `history.json` Note (`Carlos 39, Pablo 35`):** The earlier note (`"Pablo and Carlos 37"`) was traced to the preliminary pre-settlement workbook [`GP Standings 2022 (2022-11-22 preliminary).xlsx`](../archive/historical-sources/GL22/GP%20Standings%202022%20(2022-11-22%20preliminary).xlsx) circulated one day before the Nov 23 close. With maintainer authorization, `history.json` has been updated to the official final Nov 26 standings: **Jack 40, Carlos 39, Pablo 35** (Tony 27, Bob 25, Robert 25, Max 24, Jose 16).
- **Independent Audit (207/208 Cells Match):** Confirmed 3:1 TSLA pre-split basis (`3 × $183.20 = $549.60`), 4:1 GME pre-split basis (`4 × $26.70 = $106.80`), and CDC COVID ≥1 dose (`80.6%`). **One confirmed workbook omission:** on **Q16 Winter Olympics Ice Hockey (`4 gold Finland / 2 silver ROC-Russia / 1 bronze Slovakia`)**, Anthony’s sheet clearly picked **`Canada, USA, Russia`**, matching Carlos, Jack, and Jose who received `2` pts, but cell `J18` was left blank (`0`) -> **Tony `27 -> 29`** (still 4th; **Jack still wins at `40`**).

### 4.7 `GL23`–`GL26` Workbook & Email Reconciliation
- **`GL23` (Biden Approval Independently Verified & Workbook Swap Proven):**
  - [`GL Final Standings 2023.xlsx`](../archive/historical-sources/GL23/GL%20Final%20Standings%202023.xlsx) (`2023-12-23`) matches `seasons/GL23/*` on **23/24 categories** and confirms champion **Robert Molina (40)**.
  - **Independent Verification of Row 15 (`Joe Biden Approval Rating 12/22/2023 — Rasmussen Reports: Biden Approval Index History "Total Approve"`):**
    1. **Authoritative Source:** Rasmussen Reports’ `Biden Approval Index History` for **`22-Dec-23`** officially reported **Total Approve = `46%` (`0.46`)** (Total Disapprove 53%, Strongly Approve 26%, Strongly Disapprove 44%, Index `-18`).
    2. **Commissioner’s Own Forecast Sheet:** Robert’s `2023-12-21` `GL_Standings_2023.xlsx` (`Forecast!C18`) ALSO recorded **`0.46`**, awarding **`Tony 5 (0.47, diff 0.01), Pablo 3 (0.49, diff 0.03), Bob 1 (0.42, diff 0.04)`**.
    3. **Mathematical Proof of Hardcoded Swap on Dec 23:** All 8 picks were `Tony 0.47`, `Pablo 0.49`, `Bob 0.42`, `Robert 0.401`, `Jose 0.40`, `Jack 0.53`, `Carlos 0.38`, `Max 0.38`. Because **Tony (`0.47`) lies strictly between Bob (`0.42`) and Pablo (`0.49`)**, **no real number $x \in [0,1]$ can make Bob closest, Pablo 2nd closest, and Tony 3rd closest** (if $|x - 0.42| \le |x - 0.49|$, then $x \le 0.455$, forcing $|x - 0.47| < |x - 0.49|$ so Tony strictly beats Pablo). Therefore, Row 15 in the hardcoded `2023-12-23 GL Final Standings 2023.xlsx` (`G15=5` Bob, `H15=3` Pablo, `J15=1` Tony -> `Bob 28, Tony 27`) was a 1-cell Bob/Tony transcription swap when copying from `Forecast` (`G4=1, H4=3, J4=5`).
    4. **Disposition:** `seasons/GL23/results.json` (`0.46` -> `Tony 31, Bob 24`) is **independently verified accurate** and left unmodified; the contemporaneous `2023-12-23` email/workbook totals (`Bob 28, Tony 27`) are preserved separately in `archive/historical-data/reconciliation-GL23-GL26.json`. Champion **Robert Molina (40)** is unchanged in both.
- **`GL24`:** [`GL Standings 2024.xlsx`](../archive/historical-sources/GL24/GL%20Standings%202024.xlsx) (`2024-11-29` `Habemus Victor` email) matches `seasons/GL24/*` and `site/data/GL24.json` **100%** (Jack 52, Bob 51, Max 50, Pablo 43, Jose 42, Carlos 26, Tony 26, Robert 25). Cosmetic note: workbook Standings row 27 says `New York Times Stock Price (NYT)` while Picks row 26 and all values are `UBER`.
- **`GL25`:** [`GL Standings 2025.xlsx`](../archive/historical-sources/GL25/GL%20Standings%202025.xlsx) (`2025-12-16` snapshot) matches `scripts/glcore.py` on **168/168 cells**, and the `2025-12-24` final email (`Bob 32, Jose 25, Carlos 24, Jack 23, Max 23, Pablo 20, Tony 20, Robert 7`) matches `seasons/GL25/*` and `site/data/GL25.json` **100%**.
- **`GL26`:** [`2026 Picks.docx`](../archive/historical-sources/GL26/2026%20Picks.docx) (`2026-01-02`, verified text-identical to `2026-11-26`) and the Thanksgiving debate emails preserve the Option A (4pm `$60,180`) vs Option B (11:59pm `$60,890`) Bitcoin ruling context; `seasons/GL26/*` and `history.json` (Bob 45 over Pablo 45 via defending-champion tiebreak) remain authoritative and untouched.

---

## 5. Archived Source Inventory, Privacy Vetting & D1 Storage

- **Archived Sources (`archive/historical-sources/`):** 19 byte-for-byte SHA-256-verified, privacy-cleared competition documents across `GL17`–`GL20` and `GL22`–`GL26`. Full checksums and privacy audits live in [`archive/historical-sources/MANIFEST.json`](../archive/historical-sources/MANIFEST.json).
- **Withheld & Excluded Material (50 of 69 unique email attachments + all raw emails):**
  - **3 `GL21` raw binary files withheld offline** (`Welcome to the 6th annual...docx`, `Gentlemen's Luncheon 2021 Picks.docx`, `GP Standings 2021.xlsx`): retained privately offline with SHA-256 checksums recorded under `withheld_for_privacy` in `MANIFEST.json` because Category 15 references a non-contestant family member's personal medical milestone in a public repository.
  - **47 excluded:** 7 unrelated personal/travel/schedule files, 40 superseded intermediate drafts/mid-year snapshots/single-player copies, plus all raw emails, email addresses, headers, and Venmo receipts.
- **D1 Historical Storage (`worker/migrations/0003_historical_founding_seasons.sql` + `worker/scripts/migrate-history.mjs`):**
  - `0001_audited_foundation.sql` and `0002_simplified_competition_backend.sql` remain **unmodified**.
  - Because `0001` enforces `competitions.year >= 2017` with `ON DELETE RESTRICT` across 6 child tables (making table drop/rebuild unsafe on populated D1 databases) and `0002` enforces `historical_champions.winning_points REAL NOT NULL` (whereas `GL16`’s exact final score is unrecovered and must not be fabricated), migration `0003_historical_founding_seasons.sql` adds a purely additive, immutable `historical_founding_seasons` table for `GL16` (`2016`), linked via foreign key to `users('carlos')`.
  - `GL17`–`GL26` load into `competitions`, `participants`, `questions`, `historical_predictions`, `historical_results`, `historical_standings`, and `historical_champions` with all 10 champions confirmed, all 208 `GL22` picks populated, `GL18` Max marked `withdrawn_dnp`, `GL21` Category 15 redacted for privacy, and independent verified scores stored separately inside `scoring_detail_json`.

---

## 6. Finalized Decisions & Remaining Audit Notes

- **Finalized in PR #37 (with maintainer authorization):**
  1. `history.json` (and `site/data/index.json`) expanded to include all 11 confirmed champions (`GL16`–`GL26`) while preserving all original official champions and contemporaneous winning scores.
  2. `GL22`'s `history.json` runner-up note corrected to the official final standings (`Carlos 39, Pablo 35`).
  3. All independently verified scoring corrections (`GL18`, `GL20`, `GL21`, `GL22`) retained separately in historical audit records without overwriting official totals.
  4. `GL23` Biden Approval (`0.46`) independently confirmed against Rasmussen Reports (`22-Dec-23` Total Approve = `46%`) and proven mathematically against the Dec 23 workbook swap; `seasons/GL23/results.json` left intact and the contemporaneous Dec 23 announcement (`Bob 28, Tony 27`) preserved in audit records.
  5. Final public-repository privacy review completed; 3 raw `GL21` binaries removed from Git (`archive/historical-sources/GL21/`) and Category 15 redacted in `archive/historical-data/GL21.json`. **Merge recommendation:** use **Squash and Merge** on PR #37 (and delete the feature branch afterward) so the earlier branch commits containing the 3 `GL21` binaries never enter `main`'s Git history.
