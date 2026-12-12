# Working on Gentlemen’s Lunch

Use a feature branch and a pull request. A direct push to `main` requires specific maintainer authorization. Start with the [README](README.md), inspect the code, data, callers and existing tests for the workflow you plan to change, and keep the diff focused.

- Keep the site static, the scoring readable and the JSON easy to review. Introduce dependencies or infrastructure only for a demonstrated need.
- Run the relevant [existing checks](README.md#local-build-and-checks). Inspect generated files, logs and the complete staged diff before publishing. State which checks passed or were unavailable.
- Preserve original predictions, historical awards and commissioner decisions. Describe a proposed recalculation separately, with the evidence and affected entries.
- Keep credentials, edit links, private response data, raw exports and unreleased picks out of Git, generated JSON, printable sheets, logs and deployment artifacts. Every branch of this repository is public.
- Label assumptions, unverified settings and unresolved policy decisions. Refer to the [operations runbook](docs/operations-runbook.md), [scoring and rules](docs/scoring-and-rules.md) and [backlog](docs/TODO.md) for the current boundaries. Run `bash scripts/release-checks.sh` after `python scripts/build.py` before publishing.

## Documentation in the same PR

Update the relevant docs for changes to user workflows, submissions, participant access, deadlines, pick publication, scoring, ties, historical results, input/output formats, build commands, Actions, release or rollback. If the change has no documentation impact, say so in the PR description.

## Writing for contestants

Previews, recaps, reviews, championship announcements and other messages to contestants follow the [editorial style guide](docs/editorial/STYLE_GUIDE.md) and its five-stage [workflow](docs/editorial/EDITORIAL_WORKFLOW.md). Agents load the `gl-editorial` skill from `.agents/skills/` (Codex, Antigravity) or `.claude/skills/` (Claude Code). Drafts stay in the ignored `drafts/` directory.

## Decisions that need explicit maintainer authorization

Obtain authorization before changing official results or historical champions, access to private responses, publication policy, hosting or DNS, repository access or production credentials, or before publishing unreleased predictions. Record the authorized scope and decision without including private evidence in the public PR.
