# GL28 question ideas

Draft, 2026-12-09. This is an idea bank for GL28 (the 2028 season), not a question list. Nothing here is approved: Robert decides the final questions, and they go into `seasons/GL28/season.json` in a reviewed PR. The build and the Worker ignore this file.

## How to use this doc

- **Assumed timing (following GL27):** picks open at Thanksgiving 2027 (Thu Nov 25) and close at midnight ET at the end of Tue Dec 7, 2027.
- **Settlement:** 12/23/2028 is a Saturday, so the proposed settlement day is **Fri 12/22/2028**, the last full trading day before Christmas.
- **Size:** GL23–GL27 ran 21–26 questions. A 2028 list can easily reach 30+, so the ideas below need cutting.
- **Event dates** are from memory (approximate) and need checking before any wording is final.

| Scoring type the engine supports today | Points | Used for |
| --- | --- | --- |
| `winner_runnerup` | 5 / 3 | Championships with a final |
| `exact` | 3 (coin flip 1) | Yes/No, party, person, team |
| `closest` | 5 / 3 / 1 | Prices, rates, counts, dates (`usd`, `index`, `pct`, `rate`, `date`) |
| `ranking` | 5 / 3 / 1 | Ordered lists such as the Mag 7 |

Legend used below: **Staple** = asked most years · **Returning** = asked before, occasionally · **New** = never asked · **Wild** = deliberately out there.

## Core staples

These 15 questions appear in almost every season since GL23, plus two recent additions (`mag7`, `fed_rate`). Keeping them gives GL28 continuity with the history page and the projection model.

| ID | Question | Type | Status | Note |
| --- | --- | --- | --- | --- |
| `cfp` | College Football Playoff champion (Jan 2028) | winner/runner-up | Staple | |
| `super_bowl` | Super Bowl LXII (Feb 2028) | winner/runner-up | Staple | |
| `sb_coin_flip` | Super Bowl LXII opening toss | exact (1) | Staple | Keep GL27's no-overtime-toss wording |
| `march_madness` | 2028 NCAA men's tournament | winner/runner-up | Staple | |
| `masters` | 2028 Masters | winner/runner-up | Staple | |
| `ucl` | 2028 Champions League | winner/runner-up | Staple | |
| `stanley_cup` | 2028 Stanley Cup | winner/runner-up | Staple | |
| `nba` | 2028 NBA championship | winner/runner-up | Staple | |
| `wimbledon` | 2028 Wimbledon men's singles | winner/runner-up | Staple | Thin market early; may need GL27's rough estimate again |
| `world_series` | 2028 World Series | winner/runner-up | Staple | |
| `sp500` | S&P 500 close | closest | Staple | |
| `gold` | Gold (GC00) close | closest | Staple | |
| `oil` | Crude oil (CL00) close | closest | Staple | |
| `bitcoin` | Bitcoin price | closest | Staple | Fix the source and instant (see lessons) |
| `aapl` | Apple close | closest | Staple | Asked every year since GL23 |
| `mag7` | Rank the Magnificent 7 by market cap | ranking | Returning | GL26, GL27 |
| `fed_rate` | Fed funds upper bound | closest | Returning | New in GL27 |

**Possible staple swaps:**

- Women's Wimbledon or the US Open instead of men's Wimbledon, for a change.
- The US Open golf or The Open instead of the Masters (both were asked in GL23).
- Rotate `aapl` out after six years and replace it with a stock nobody has a feel for.

## 2028 big events

2028 has three once-in-four-years events: a presidential election (Tue Nov 7), the LA Summer Olympics (about Jul 14–30) and Euro 2028 in the UK and Ireland (about Jun–Jul). GL24, the last presidential year, asked four election questions; 2028 could carry twice that.

### Presidential election

| Idea | Type | Status | Note |
| --- | --- | --- | --- |
| Democratic presidential nominee | exact (3) | New | Open field; GL24 only asked the GOP side |
| Republican presidential nominee | exact (3) | Returning | GL24 |
| Democratic VP nominee | exact (3) | New | |
| Republican VP nominee | exact (3) | Returning | GL24 |
| President-elect | exact (3) | Returning | GL24 |
| Winner's electoral votes | closest | New | Spreads points instead of all-or-nothing |
| Popular-vote margin, winner minus runner-up (pp) | closest (`rate`) | New | Settle on certified totals or AP on a fixed date |
| Senate majority | exact (3) | Returning | GL24, GL26 |
| House majority | exact (3) | Returning | GL26 |
| Number of states that flip party vs 2024 | closest | New | |
| Iowa caucus or New Hampshire primary winner (GOP) | exact | New | Settles in Jan–Feb, adds early action |
| Date the Democratic nominee clinches (AP delegate count) | closest (`date`) | New | |
| AP calls the race by 6:00 am ET the next morning | exact Yes/No | New | |
| Turnout as % of voting-eligible population | closest (`rate`) | Wild | |
| Third-party share of the popular vote | closest (`rate`) | Wild | |
| Number of general-election debates held | closest | Wild | 0 is a real answer |

### LA 2028 Olympics

| Idea | Type | Status | Note |
| --- | --- | --- | --- |
| Men's basketball gold | winner/runner-up | New | Works like GL26 `olympic_hockey` |
| Women's basketball gold | winner/runner-up | New | USA has a long streak; good contrarian bait |
| Country with most gold medals | exact (3) | New | USA vs China; settle a tie in advance |
| Team USA gold medal count | closest | New | Home Games |
| Team USA total medal count | closest | New | |
| Men's 100 m gold medallist | exact | New | |
| Flag football gold (men's) | winner/runner-up | New | New Olympic sport in 2028 |
| Cricket (T20) gold, men's | winner/runner-up | Wild | Cricket's Olympic return |
| Men's soccer gold | winner/runner-up | New | |
| Number of swimming world records set at the Games | closest | Wild | |

### Euro 2028 and other events

| Idea | Type | Status | Note |
| --- | --- | --- | --- |
| Euro 2028 champion | winner/runner-up | Returning | GL24 asked the Euro |
| Euro 2028 Golden Boot | exact | New | |
| England's finish at Euro 2028 (group, R16, QF, SF, final, winner) | exact | Wild | Home tournament |
| Presidents Cup 2028 | exact (3) | New | Date and venue unverified |
| Solheim Cup 2028 | exact (3) | New | Unverified whether it falls in 2028 |
| F1 Drivers' Champion 2028 | exact or winner/runner-up | New | Settles late Nov or early Dec; check vs 12/22 |
| Kentucky Derby winner | exact | Wild | Horses unknown at pick time; pick a trainer or post position instead |
| No. 1 pick in the 2028 NFL Draft | exact | New | |
| Heisman Trophy 2028 | exact | New | Awarded mid-December, before settlement |
| US Open men's or women's singles | winner/runner-up | New | |
| Tour de France winner | exact | New | |

## Markets and economy

Past seasons used four to six rotating stocks alongside the staples. The engine also supports market-cap over/under questions (built for GL27's dropped Anthropic $2T idea).

### Rotating stocks

| Idea | Status | Note |
| --- | --- | --- |
| SpaceX (`spcx`) and Anthropic (`ant`) for a second year | Returning | Year-two IPO stocks; corporate-action rules matter |
| OpenAI, if it has listed by picks | New | Only if trading before picks open |
| Nvidia (`nvda`) | Returning | GL24, GL27 |
| Tesla, Coinbase, Netflix, Costco, Disney, Boeing | Returning | Each asked once or twice before |
| Palantir, MicroStrategy/Strategy, GameStop | Wild | High-volatility picks that spread the field |
| A stock each player nominates, everyone predicts all of them | Wild | Nine players, nine stocks; cap at 3–4 drawn by lot |

### Indexes, rates and the economy

| Idea | Type | Status | Note |
| --- | --- | --- | --- |
| Top US company by market cap | exact (3) | Returning | GL24, GL25 |
| First company to $10T market cap by 12/22/2028 (or none) | exact | Wild | Uses the market-cap engine |
| Nasdaq Composite or Dow close | closest | New | |
| Ethereum price | closest | New | Same source/instant issue as Bitcoin |
| 10-year Treasury yield | closest (`rate`) | New | |
| 30-year mortgage rate (Freddie Mac weekly) | closest (`rate`) | New | Weekly release; name the release date |
| November 2028 unemployment rate (BLS, released early Dec) | closest (`rate`) | New | |
| CPI year-over-year (November 2028 print) | closest (`rate`) | New | Release may fall after 12/22; check the BLS calendar |
| AAA national average gas price | closest | New | Daily, easy to settle |
| EUR/USD exchange rate | closest | New | |
| VIX close | closest | Wild | |
| Number of Fed rate cuts in 2028 | closest | New | Pairs with `fed_rate` |
| Biggest US IPO of 2028 by money raised | exact | Wild | Settlement source needed |
| S&P 500 calendar-year return to 12/22 (%) | closest (`rate`) | New | Alternative to the raw index level |

## Props, culture, tech and wild ideas

Props are where GL27 was thinnest (two questions). Each idea below settles before 12/22/2028 from a public source unless the note says otherwise.

### Super Bowl and sports props

| Idea | Type | Note |
| --- | --- | --- |
| Super Bowl LXII total points | closest | Simple, settles in February |
| Super Bowl MVP | exact | |
| National anthem length (seconds) | closest | Classic prop; name a timing source |
| Gatorade shower colour | exact | Needs a list of choices and a "none" option |
| Ohtani home runs in 2028 | closest | Or the MLB home-run leader's total |
| Number of MLB no-hitters in 2028 | closest | |
| First NFL head coach fired in the 2028 season | exact | Mirrors GL26's first Cabinet departure |
| NFL team with the best record on 12/22 | exact | |

### Politics and government beyond the election

| Idea | Type | Note |
| --- | --- | --- |
| Supreme Court vacancy by 12/22/2028 | exact Yes/No | Returning from GL27; fix the conditional-retirement wording |
| Number of Cabinet departures in 2028 | closest | Follows GL26's `cabinet_first_out` |
| Federal government shutdown in 2028 | exact Yes/No | |
| National debt on 12/22 (Treasury Debt to the Penny, $T) | closest | Daily public figure |

### Culture and media

| Idea | Type | Note |
| --- | --- | --- |
| Time Person of the Year 2028 | exact | Announced in early December |
| Highest-grossing domestic film of 2028 (Box Office Mojo on 12/22) | exact | |
| Oscars Best Picture (March 2028) | exact | Nominees unknown at picks; free-text answers |
| Grammy Album of the Year (Feb 2028) | exact | |
| Spotify Wrapped top global artist | exact | Released in early December |
| Billboard Hot 100 No. 1 in the chart week before settlement | exact | |
| Google Year in Search top US trending search | exact | |

### Tech and space

| Idea | Type | Note |
| --- | --- | --- |
| Artemis III crewed Moon landing by 12/22/2028 | exact Yes/No | |
| Starship first crewed flight by 12/22/2028 | exact Yes/No | |
| Number of SpaceX launches in 2028 | closest | Public launch logs |
| iPhone model number Apple announces in Sept 2028 | exact | Naming has changed before |
| Driverless robotaxi service open to the public in New York City | exact Yes/No | Needs a tight definition |

### Weather and the world

| Idea | Type | Note |
| --- | --- | --- |
| Atlantic named storms in the 2028 season | closest | Season ends Nov 30; NOAA count |
| Hottest year on record (NASA or NOAA) | exact Yes/No | Official verdict comes in January 2029, too late; use a proxy or drop it |
| US population clock on 12/22 (Census) | closest | Very wild, very checkable |

### Wild and meta ideas

| Idea | Type | Note |
| --- | --- | --- |
| Who wins GL27? | exact | GL27 settles 12/23/2027, after GL28 picks close; a bridge between seasons |
| GL27 champion's winning points | closest | Same timing |
| GL28 champion's winning points | closest | Self-referential; scored after everything else |
| Which GL28 question will the most players get right? | exact | Pick a question ID |
| Lowest score in GL28 (closest) | closest | Self-referential |
| A question written by the defending champion (GL27 winner) | any | Champion's privilege; Robert still approves the wording |
| One question each player writes, everyone answers | any | Nine questions, or draw three by lot |

## New formats and scoring mechanics

Only the first two ideas below run on today's scorer. The rest need a scorer change, tests, a docs update and Robert's approval before picks open, because a scoring rule cannot change once responses exist.

| Idea | How it works | Engine change? | Status |
| --- | --- | --- | --- |
| More ranking questions | Rank the Euro semi-finalists, the top 5 AI company valuations, or the four US league champions' regular-season records | No | Ready |
| Head-to-head "which is higher?" | e.g. Bitcoin vs gold % change, Apple vs Nvidia market cap; an `exact` with two choices | No | Ready |
| Joker / double-points question | Each player marks one question to score double, like a fantasy captain | Yes | New |
| Contrarian bonus | +1 if you are the only player with the right answer | Yes | New |
| Longshot weighting | Points scale with the Kalshi probability at picks close, so a correct 10% pick pays more than a 70% one | Yes, uses Phase 6 data | Wild |
| Exact-hit bonus on closest questions | +2 for nailing a date or a whole-dollar price exactly | Yes | New |
| Price Is Right rule | Closest without going over, on one or two questions only | Yes | Wild |
| Range answers | Give a low and high; score only if the result falls inside, more for a narrower range | Yes | Wild |
| Second-half window | A short July pick window for 3–4 questions settling after the Olympics | Yes; the Worker only supports earlier closes, not later opens | Wild |
| Mini bracket | Pick all four CFP semi-finalists or all eight Euro quarter-finalists, a point each | Yes | New |
| Negative points | Lose a point for a wrong Yes/No pick, to punish lazy defaults | Yes | Wild |

## Lessons from GL27 to apply up front

GL27 still has seven questions whose settlement wording needs a ruling from Robert ([open rule interpretations](../../docs/open-rule-interpretations.md)). Writing these rules into GL28 before picks open avoids repeating that.

1. **Cancellations, for the whole season:** an event that is cancelled, moved past 12/22/2028 or not completed voids the question for everyone.
2. **Corporate actions:** compare prices split-adjusted (the GL24 Nvidia ÷10 precedent). A delisting or acquisition voids the question. Name the exchange for IPO stocks.
3. **Bitcoin and other 24/7 assets:** name one source and one instant. GL26 used 11:59 pm ET and GL27 used 4:00 pm ET; neither matches the Yahoo series used for projections.
4. **Fed rate:** the upper bound *in effect* at 4:00 pm ET, without an "announced by" clause.
5. **Rankings:** name a single governing source, plus what happens when sources disagree.
6. **Ties settled in advance,** as with the Ryder Cup ruling: a contested or uncalled election on 12/22, a 50–50 Senate (VP's party?), tied Olympic gold counts, a joint Time Person of the Year.
7. **Date questions:** state the time zone and that an overseas event uses the Eastern date.
8. **Yes/No events:** say whether an announcement counts or only the event, and whether a conditional announcement counts.
9. **Projection support:** check every new question has a usable Kalshi market or a non-market fallback, so Projected standings work from day one. Thin markets (like GL27 Wimbledon) need the rough-estimate opt-in.
10. **One definition:** write every question once in `season.json`; the printable sheet and the Worker read from it.

## Open decisions and unverified facts

Robert decides the final list; the items below need his call before `season.json` is drafted.

- [ ] Target question count (GL23–GL27 ran 21–26; this doc lists well over 100 ideas)
- [ ] Settlement day: Fri 12/22/2028, or an earlier date like GL24's Thanksgiving settlement
- [ ] Picks window: Thanksgiving 2027 to midnight ET at the end of Dec 7, 2027
- [ ] How many election questions, and whether nominee questions stay if a nominee is clear by picks close
- [ ] Which rotating stocks, and whether SpaceX and Anthropic return
- [ ] Whether any scoring-format change is worth a scorer update for 2028
- [ ] Whether meta questions about GL27 or GL28 itself are allowed
- [ ] Rulings for the ten settlement lessons above

**Facts to verify before wording is final (all from memory):** Super Bowl LXII date and venue; Euro 2028 dates; LA 2028 dates and the flag-football and cricket formats; whether the Presidents Cup and Solheim Cup fall in 2028; Election Day (Nov 7, 2028); the BLS release dates for November CPI and jobs; the F1 season-end date.
