---
name: gl-editorial
description: Use when writing, planning, copy editing or fact-checking any Gentlemen's Lunch communication - an annual preview, monthly recap, midyear review, championship announcement, standings update, correction or other message to contestants - or when asked to make competition writing sound less generic or less like AI.
---

# Gentlemen’s Lunch editorial

Competition writing for a small family group that has played since 2016. The aim is a dry, opinionated, evidence-based letter among friends, built around the best stories in the data, with every fact checked against the competition records.

## Read before starting

All paths are from the repository root.

1. `docs/editorial/STYLE_GUIDE.md`: voice, rules, sources and mechanics.
2. `docs/editorial/EDITORIAL_WORKFLOW.md`: the five stages, sources of truth, piece types.
3. `docs/editorial/WRITING_PATTERNS.md`: before-and-after examples.
4. `docs/editorial/examples/commissioner-voice.md` and `docs/editorial/examples/approved-examples.md`: Robert’s approved writing overrides the style guide.

## The five stages

| Stage | Who | Output in `drafts/<season>/<yyyy-mm>-<piece>/` |
| --- | --- | --- |
| 1. Research and data analysis | Writer | `research.md`, every number with its source |
| 2. Planning and story selection | Writer | `plan.md`: lead story, 2 to 4 supporting stories, what is left out |
| 3. Writing | Writer | `draft.md` |
| 4. Copy edit | **Not the writer** | `copyedit.md`, edits to `draft.md`, no new facts |
| 5. Fact check | **Not the writer** | `factcheck.md`, a ledger row for every claim |

`drafts/` is ignored by Git. Never commit, push, log or deploy a draft, a ledger or an article.

**Independence.** Stages 4 and 5 run in a fresh context that receives the draft, `docs/editorial/` and the records, but not the writer’s notes. Use a fresh subagent (Claude Code `Agent`; Codex `spawn_agent` with `fork_turns: "none"`; Antigravity `invoke_subagent`), a different tool, or a person. If none is available, stop after stage 3 and say that stages 4 and 5 are still required. Never mark your own draft as independently checked.

## Rules that do not bend

- **Picks:** only from `site/data/<ID>.json` for a season whose `season.status` is `revealed` or `final`. Before a reveal, say nothing about any pick or submission.
- **Standings:** say “current” (final categories only) or “projected” (adds expected points from market odds, today’s values and a 50/50 coin flip) every time. A result counts only when `final`, and from GL27 on only when certified.
- **People:** display names from `players.json` only. Never invent feelings, motives, habits, rivalries, quotes or anecdotes. Jokes target picks and results, not people’s lives.
- **Sources:** never use `private/`, `private-exports/`, D1 or Worker data, response exports, emails, contact lists, unapproved writing by Robert, or raw market-implied probabilities. Expected points and projected standings are on the site (since 2026-12-09, `docs/expected-points.md`); quote them only as the site shows them, labelled projected and dated.
- **Verification:** every number, pick, result, rule and historical reference is checked against the records in stage 5. Anything unverifiable is cut.
- **Sending:** nothing goes out without Robert’s approval. Do not send on his behalf. The routine "picks are in", month-end, stretch and final-results emails are automatic (`scripts/email_updates.py`, `docs/email-updates.md`); this skill is for one-off pieces Robert sends himself.

## While writing

Keep coverage even: every contestant gets roughly the same space and no single pick frames the piece. Find the patterns across the sheet; do not list every pick. Open with something specific, end on something worth remembering, keep jokes dry and unexplained, back opinions with numbers, and vary the rhythm. The avoid list in the style guide (dashes by habit, “not X but Y”, forced threes, stock AI words, transitions, corporate language, manufactured excitement, excess formatting) is for editing, not for writing against. A draft that obeys every rule and says nothing interesting has failed.

## Common mistakes

| Mistake | Fix |
| --- | --- |
| A recap that walks through every question | Choose the stories in stage 2; the site already lists every pick |
| One dramatic pick or one contestant framing the whole piece | Rebalance: comparable space for each contestant, the whole sheet covered |
| Projected points presented as real points | Name the standings table every time |
| “Nobody has ever…” checked against a few seasons | Check the whole record, or cut the superlative |
| A colorful detail about someone with no source | Cut it, or ask the maintainer whether it is public and approved |
| The writer fact-checking their own draft | Hand stage 5 to a fresh context |
| Writing a preview before the reveal | Wait for `revealed` |
