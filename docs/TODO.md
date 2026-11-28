# Maintainer backlog

Reviewed against `4fb42b6` on November 28, 2026. Each item distinguishes source evidence from a decision or a live setting to verify. Start with the four P0 items. [Implementation evidence and recovery procedure](maintainer-notes.md)

## P0 · Protect GL27 picks through release

**Confirmed gap.** The public GL27 payload has 184 null answer slots today. Adding accepted picks to the usual season input would place them in Git and then in generated category data, even while the page shows a preview. Printable sheets and stray files under `site/` also enter the Pages artifact. [Scorer](../scripts/glcore.py) · [Builder](../scripts/build.py) · [Ignore rules](../.gitignore)

**Work and completion.** Keep raw responses, revisions and edit links outside the checkout throughout the season. Before the first public commit, review only the explicitly released subset. Add a small local pre-commit/pre-push check for the outgoing paths and content, plus the same check in CI before any bot commit, artifact upload or deployment. In a clean scratch build, allow only expected files and public fields. Cover direct picks, derived awards or distances, named scorers on the preview Schedule tab, exports, worksheets and stale files. A synthetic hidden answer must fail without printing it or uploading anything. A blank preview must pass. A documented release must admit only its approved scope. A remote PR check alone would run after a public disclosure.

**Decision.** The repository does not designate an approver for pick release. Agree who can authorize release, whether it is by season or question, and when. Record approver, date/time, scope and the approved public input revision in a reviewed PR or decision note. Form closure alone carries no publication authority.

## P0 · Verify the submission process

**Live settings to verify.** Compare the actual Form and linked Sheet privately with the [generated script](../forms/GL27/build_form.gs). Check when the Form actually opens, how the responder link is distributed, the active close trigger, roster, required fields, sign-in/email settings, response editing, timezone, response timestamps and edit behavior, sheet owners/editors/viewers and any public-summary access. Confirm privately who can recover the original response record. Record findings and verification date without links to responses or management screens.

**Policy to decide.** The selected name is self-reported, edits are enabled, and the repo provides no duplicate, late-entry, withdrawal or correction policy. Agree on roster confirmation, first versus latest valid response, how to handle an uncertain identity, and which timestamp governs each edit. Specify the exact Eastern cutoff (the script targets 11:59:00 p.m.), equality at that instant, any earlier question close, and how to resolve a delayed or failed trigger.

**Completion.** Use synthetic on-time, duplicate, edited, withdrawn, ambiguous and late examples to rehearse a private reconciliation. Preserve original entries, timestamps and the reason for each accepted or rejected revision. Verify one accepted record per player and question using the [column map](../forms/GL27/form_map.json), including the ranking grid. Have the second maintainer check roster, counts and totals before the approved release. A manual review is sufficient at this scale.

## P0 · Preserve and reconcile the official 2026 record

**Evidence.** GL26 is final. Rebuilding reproduces its 26 award breakdowns, Bob and Pablo’s 45-point totals and Bob’s recorded title. Lunch already tests historical champions and their winning points. That test omits per-question awards, other players’ totals and historical years without detailed inputs. Molina’s reported Bob/45 reference requires an authorized final record for a full comparison. [Recorded ruling](../history.json) · [Standings and awards](../site/data/GL26.json) · [Tests](../scripts/tests/test_scoring.py)

**Work and completion.** Preserve a versioned, read-only baseline of the approved GL26 results, 26 × 8 awards, standings, tie rule and commissioner’s decision, anchored to a reviewed Git revision. Independently compare any authorized Molina summary by category and total, starting with Bitcoin’s timing and ranking-question ties. Record agreements, differences, missing evidence and their effect. Keep any recalculation or amendment dated and separate so that an ordinary scorer edit cannot silently rewrite history.

**Decision.** Maintainers identify the authoritative evidence and who may approve an amendment. Until then, retain the published Lunch ruling and label the cross-project reconciliation incomplete.

## P0 · Validate every publication and rehearse a revert

**Confirmed gap.** Main pushes, scheduled refreshes and manual runs can deploy without running the existing scoring tests or checking data, protected picks, historical awards or the complete artifact. The builder’s flag report is advisory. A refresh can finish with missing quotes. [Workflow](../.github/workflows/refresh-and-deploy.yml) · [Fetcher](../scripts/fetch_prices.py)

**Work and completion.** Share one inexpensive validation step across all three paths, before the refresh can write to Git or upload to Pages. Check the public scoring tests, required data and valid player/category IDs, complete final results, recorded champions/awards, freshness and coverage, and the actual files in a clean build. Include the GL27 release check above. Demonstrate that a bad historical award, an unexpected artifact and a synthetic private pick each block publication and that a valid refresh still succeeds. Rehearse a revert against local inputs and record the good source revision, deployment run and post-deploy checks. [Recovery procedure](maintainer-notes.md#publishing-and-recovery)

**Decision.** Agree when a stale or partial quote should retain the last good value, warn or stop a publish. Keep the private workbook comparison with its authorized maintainer.

## P1 · Keep two-maintainer collaboration practical

**Observed settings.** The public repository belongs to `roobm22`. On the review date, GitHub reported read-only access for `jackheaps98`, `main` unprotected and no effective rules from the branch-rules endpoint. Pages reported workflow deployment. The workflow requests write access for its refresh. Effective token policies, environment restrictions and installed integrations were unverified.

**Decision and completion.** If approved, the owner grants collaborator write access to `jackheaps98` and verifies both maintainers can push a feature branch and open a PR. Recommend a small `main` ruleset that blocks force pushes and restricts deletion. Keep normal review and merge practical for both maintainers. Consider the scheduled bot’s ordinary push separately from human access. Verify its next authorized run on existing permissions before adding any requirement that would block automation. Document the confirmed settings.

## P1 · Reconcile historical coverage year by year

**Evidence and risk.** Lunch records the 2022 champion and detailed 2023–26 seasons. Molina has year-specific archive coverage back to 2017. An original award, a recovered outcome and a recomputed leader can have different evidentiary support. [Lunch history](../history.json) · [Coverage comparison](maintainer-notes.md#historical-coverage)

**Decision and completion.** Agree what may be publicly cited. Build a small year-by-year table with surviving source, confirmed champion, original points, reconstruction and outstanding discrepancies. Retain established champions and original records, label partial years, and require separate approval for corrections. Completion is an accounted-for entry for each year 2017–26, including unknowns.

## P2 · Reduce repeat maintenance

| Evidence and problem | Completion | Decision |
| --- | --- | --- |
| The full scoring script imports an undeclared test dependency and opens a private workbook first. A public checkout stops before seven portable checks. | Add a selectable public-only mode to the existing test runner. Keep the private parity test separately runnable. | Choose the smallest change to the existing runner. |
| The generator and site repeat scoring and deadline language. The generator’s description mentions a Forms importer that the repo does not supply. A changed question title can invalidate the column map. | Check the season, worksheet, Form script, map and site against the same IDs, cutoff and tie rules after a question edit. Correct the importer description when the import process is agreed. | Decide who reviews the yearly materials. |
| The builder timestamps every season and the index. Routine refresh commits can obscure meaningful changes to final-season output. | Make meaningful award or data changes easy to spot in a review, and demonstrate a refresh of GL27 preserves historical content. | Choose a small semantic comparison or change how build timestamps are written. |
