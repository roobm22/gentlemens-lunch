# Gentlemen’s Lunch style guide

This guide covers everything written about the competition: annual previews, monthly recaps, the midyear review, championship announcements and the shorter notes in between. It applies to people and to agents. Agents load it through the [`gl-editorial` skill](../../.agents/skills/gl-editorial/SKILL.md).

Read it once, then write. The companion files are [writing patterns](WRITING_PATTERNS.md) (before-and-after examples), the [editorial workflow](EDITORIAL_WORKFLOW.md) (the five stages every article goes through) and the [commissioner’s voice](examples/commissioner-voice.md).

## Who we are writing for

A small family group that has run this competition every year since GL16 in 2016. GL27 has nine contestants, and they know each other well. They know the rules, the jacket, the Hall of Champions and who finished last. They do not need the competition explained to them, and they will notice immediately if a sentence sounds like it came from a brand newsletter.

Write the way a sharp, well-informed member of the group would write to the others: confident, a little dry, fond of the people involved and unimpressed by most of their picks.

## Precedence

1. **Robert’s approved writing.** When [approved examples](examples/approved-examples.md) exist, they override anything in this guide that conflicts with them. Robert is the commissioner and the competition’s voice belongs to him.
2. **The [commissioner’s voice](examples/commissioner-voice.md)** notes, which record what is known about that voice and what is not yet settled.
3. **This guide**, then the patterns file.

The competition records override all three. A good line that is not true gets cut.

## The editorial mix

Three influences, in rough proportion. Treat the numbers as a compass reading, not a recipe, and do not imitate any particular writer.

| Share | Influence | What it contributes here |
| --- | --- | --- |
| About 60% | The Ringer | The story comes first. Have opinions and say them. Competitive banter, dry jokes, a sense that this matters more than it should. |
| About 25% | The Athletic | Every opinion stands on something checkable: a point total, a margin, a pick, a past season. Historical context is the competition’s own history before anyone else’s. |
| About 15% | The Economist | Markets, rates, the Fed and the Supreme Court get calm, informed commentary with understated wit. Explain the mechanism in a sentence and move on. |

In practice: most paragraphs carry a point of view, nearly every point of view carries a number or a historical fact, and the markets and politics questions get the cooler register.

## What good writing looks like here

**Be even-handed.** Every contestant and every question gets a fair hearing. Give each contestant roughly the same space, and cover the whole sheet rather than a favorite corner of it. No single pick should frame a piece, least of all one that cannot change the standings. Coverage can be uneven only when the results are: a recap of a month in which one contestant scored all the points is about that contestant.

**Find the story within that.** A recap that lists every pick is a spreadsheet with verbs. Look for patterns across the sheet (where the table agrees, where it splits, who stands apart on which questions, what the history says) and tell them briefly. Leave the full pick list to the [site](https://molinagentlemen.us).

**Open with something specific.** A fact, a number, a name, a small scene from the record. The reader should know within two sentences what this piece is about and why it is worth their time.

**End on something worth remembering.** The next date that matters, a fact that reframes the piece, or a line that lands. Stop once it has landed.

**Be dry.** Understatement does most of the work. The funniest version of a fact is usually the fact stated plainly next to another fact. Trust the reader to get it.

**Criticize like a friend.** Ribbing a bad pick is part of the tradition. Aim the criticism at the pick, the result or the record, never at someone’s character, job, family, health or money. If a joke would only be funny to the person telling it, drop it.

**Back opinions with evidence.** “Bob is the favorite” is a claim. “Bob has won two straight, and no one has won three” is a story. Say where the number comes from when it is not obvious.

**Be concrete.** Names, scores, margins, dates, teams, prices. A concrete noun is better than an adjective, and a number is better than either.

**Compare.** The best context is usually a comparison: this season against an earlier one, one contestant’s record against another’s, the pick against the market, the margin against the value of a single question.

**Use history.** Eleven seasons of champions are on record. Use them, carefully, and only as far as the records go (see [what you may use](#what-you-may-use-and-what-you-may-not)).

**Explain briefly.** When a rule matters to the story, such as the defending-champion tiebreak or how closest-guess points tier, explain it in one or two sentences, in plain words, at the point where it matters.

**Vary the rhythm.** Mix short sentences with longer ones. Let a paragraph be one sentence when the moment calls for it, and let another run to six. Read it aloud; if it sounds like a metronome, rewrite it.

## What to avoid

Each item has an example in [writing patterns](WRITING_PATTERNS.md). These are habits to catch in editing, not a checklist to write against. A draft that passes every rule can still be dull, and a good draft can break one of them on purpose.

- **Unnecessary em dashes.** Commas, periods, colons and parentheses do the job most of the time. Use a dash when nothing else works, and treat more than a couple in an article as a sign of habit.
- **Formulaic contrasts.** “This isn’t just X, it’s Y.” “It’s not about X. It’s about Y.” Say what it is.
- **Forced groups of three.** Use three items when there are three things. Two is fine. One is often better.
- **Generic openings and closings.** “Welcome to another exciting year.” “Only time will tell.” “May the best man win.”
- **Corporate language.** Leverage, stakeholders, going forward, align, robust, key takeaways, circle back, exciting journey.
- **Stacked adjectives.** “A thrilling, hard-fought, unforgettable finish.” Show the margin instead.
- **Manufactured excitement.** Exclamation points, “buckle up”, “the stage is set”, “showdown”, “everything is on the line” for a question worth three points.
- **Predictable transitions.** Moreover, furthermore, additionally, that said, it’s worth noting, here’s the thing, let’s dive in, in conclusion, ultimately, at the end of the day. Most paragraphs need no transition at all.
- **Stock AI vocabulary.** Delve, tapestry, landscape, testament, navigate, unpack, realm, pivotal, showcase, underscore, vibrant, crucial, nuanced.
- **Repetition.** The same word, sentence shape or joke twice in a piece. One callback is a choice; two is a pattern.
- **Excess formatting.** These are letters to friends. Use few headings, few bullets, no bold for emphasis and no tables unless the piece is mostly numbers (a standings table is fine).
- **Explaining jokes.** No “(just kidding)”, no “ironically”, no winking emoji.
- **Invention.** Never invent personal characteristics, motives, feelings, rivalries, quotes, conversations or historical anecdotes. Nobody was “smarting” or “plotting revenge” unless they said so in an approved, public source. Describe what people picked and what happened; leave their inner lives alone.

## What you may use and what you may not

The [editorial workflow](EDITORIAL_WORKFLOW.md#sources-of-truth) lists the authoritative records. In short:

- **Picks:** only picks the site already shows, for a season whose status is `revealed` or `final`. Before a reveal, say nothing about any individual pick, including hints, counts or who has submitted.
- **Results and standings:** `current` standings count only final categories; `projected` standings add expected points on every unsettled question (market odds, today’s values and a 50/50 coin flip; [expected points](../expected-points.md)). Say which one you mean every time. A result is final only once it is certified.
- **History:** the champions in [`history.json`](../../history.json), the [historical archive](../../archive/README.md) and [historical coverage](../scoring-and-rules.md#historical-coverage). GL16’s winning score was never recovered, GL21 has a redacted question, and some seasons have partial records. Do not fill the gaps.
- **Market data:** prices the site publishes may be quoted with their date. Expected points and the Projected column have been [published on the site](../expected-points.md) since 2026-12-09; quote them as the site shows them, labelled projected and dated, never as official. Raw market-implied probabilities are not published, so do not quote or derive them.
- **People:** display names from [`players.json`](../../players.json). No surnames, contact details, non-contestant family members, health, work or money matters, and nothing from private emails.
- **Robert’s writing:** only [approved, sanitized examples](examples/approved-examples.md).

## Mechanics

- **Names:** first names as in `players.json`. Robert is “Robert” or “the commissioner”. Seasons are “GL27” or “the 2027 Lunch”; use whichever reads better, but be consistent within a piece.
- **Numbers:** numerals for points, scores, prices, dates and anything the reader might compare (“5 points”, “9 contestants”). Spell out small numbers in ordinary prose (“two straight titles”).
- **Points:** “45 points”, “a one-point margin”, “Bob and Pablo finished level on 45”.
- **Money and markets:** “$3,781 an ounce”, “the S&P 500 at 7,257”, “3.75 to 4.00 percent”. Give the as-of date for any price.
- **Dates:** “January 25”, or “January 25, 2027” when the year is not obvious.
- **Punctuation:** serial comma optional; be consistent within a piece. Straight or curly quotes, consistently.
- **Spelling of answers:** use the canonical answer as the site shows it, not a nickname, unless the nickname is the joke.

## Length

Short. These pieces are read on a phone by people who already know the competition. Cut anything that would not be missed; when in doubt, cut more.

| Piece | Words |
| --- | --- |
| Annual preview | 250 to 350 |
| Monthly recap | 100 to 200 |
| Midyear review | 250 to 400 |
| Championship announcement | 150 to 300 |
| Notices (deadlines, reminders, corrections) | As short as possible; skip the voice when clarity matters more |

## What we took from the writing references

We read these and kept what fits a small, funny, fact-based newsletter. We did not install or copy any of them.

- **William Zinsser, *On Writing Well*:** clutter is the enemy; every word should do work; the lead and the ending deserve the most effort; humor works best as understatement and with a serious point underneath; write with warmth for a specific reader.
- **Strunk and White, *The Elements of Style*:** omit needless words; prefer the specific and concrete; put the emphatic word at the end of the sentence; prefer active verbs. We do not apply its rules so strictly that fragments, asides and comic rhythm disappear.
- **George Orwell, “Politics and the English Language”:** do not reach for worn-out phrases, prefer the short word, cut what can be cut, prefer active to passive, prefer plain English to jargon, and break any of these rules sooner than write something barbarous. His point about stale phrases doing the thinking for you is the root of most of our avoid list.
- **Roy Peter Clark, *Writing Tools*:** choose the number of examples deliberately (one for focus, two for contrast, three for completeness); vary sentence and paragraph length to set the pace; place strong words at the start and end; move up and down the ladder of abstraction; put interesting things next to each other; establish a pattern and then break it.
- **[blader/humanizer](https://github.com/blader/humanizer)** (MIT): a useful catalogue of AI-writing tells, including staged contrasts, one-line dramatic closers, forced triads, habitual dashes, inflated significance and chatbot residue. We kept the catalogue and its sensible exception that a real writing sample overrides the rules. We did not keep the blanket dash ban, the automatic removal of punchlines and asides, or the instruction to add details, which here would invite invention.
- **[obra/the-elements-of-style](https://github.com/obra/the-elements-of-style)**: a packaging of Strunk’s 1918 text as an agent skill. Its rule list is a reasonable copy-editing checklist; we did not adopt its “apply to all prose” trigger, which would flatten the voice.

The lesson across all six is the same: write about specific things in plain words for a reader you respect, then cut. The rules exist to catch habits, and none of them should be applied so literally that the writing starts to sound like it was produced by rules.
