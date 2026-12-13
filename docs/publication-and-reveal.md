# Publishing GL picks after the reveal

Predictions stay private until the commissioner authorizes the reveal. Locking at the deadline is automatic in the Worker; **publishing is a separate, explicit decision**. This page covers the publication gate, the reveal procedure and HTTPS enforcement.

## The publication gate

[`scripts/publication.py`](../scripts/publication.py) is the single eligibility check used by the site build, the archive loader (weekly snapshot, monthly backup, final snapshot), the D1 scoring bridge and the reveal publisher. It fails closed:

| Season state | Predictions publishable? |
| --- | --- |
| `planning`, `picks_open`, `draft`, `open` | No. Submissions may be open. |
| `locked`, `closed` | No. Locked but not revealed. |
| Missing or unrecognized status | No. |
| `picks_revealed: false`, or any non-boolean value | No, whatever the status. |
| `reveals_at` in the future | No, whatever the status. |
| `revealed`, `settling`, `live`, `active`, or `final` | Only with a valid `picks_close` and `reveals_at` (`picks_close` ≤ `reveals_at` ≤ now) and a `reveal_authorization` with `approved_by` and `approved_at` (`picks_close` ≤ `approved_at` ≤ now). |
| `final` historical season | Yes, when D1 marks it historical or `history.json` records its champion (GL16–GL26). |

If predictions exist while publication is blocked, the build stops without printing a pick. Unpublished season payloads also omit per-contestant scoring detail.

[`scripts/check_publication.py`](../scripts/check_publication.py) then inspects the complete `site/` artifact: only expected files, no email addresses, credentials, Form edit links or private invitation links, no prediction data for a blocked season, the same `status`/reveal record as `seasons/<ID>/season.json`, no tracked private export or unpublishable `picks.json` in Git, and no official result or champion without a [certification](candidate-results.md). [`scripts/release-checks.sh`](../scripts/release-checks.sh) runs it with the scoring, gate and archive suites. The Pages workflow runs these checks before it commits or deploys anything; a failure stops the release. Only `main` writes back or deploys: the build job pins every refreshed file by SHA-256, the commit job copies exactly those files. If `main` moved after the build, it skips both the write-back and that deploy (the next run regenerates); any other push failure fails the run.

Projections follow the same gate. A contestant’s expected points together with market prices would reveal their pick, so `expected_points.py` refuses any unrevealed season, with no override, and `check_publication.py` refuses a projections file for one. Projections are also off for lack of permission ([expected points](expected-points.md)).

Two tests show that hidden answers cannot change public output (issue #3). Each runs the same synthetic roster and questions twice, with two different synthetic answer sets:

- [`test_hidden_answer_equivalence.py`](../scripts/tests/test_hidden_answer_equivalence.py) seeds a locked, disposable D1 and compares every public step: the refused public export, the refused reveal, the refused build when picks are committed early, every byte of the built `site/` (with a fixed build clock, so `generated_at` matches), `check_publication.py` and the weekly snapshot. All must be identical, and no hidden value may appear.
- [`hidden-answer-privacy.spec.ts`](../worker/test/hidden-answer-privacy.spec.ts) submits each set through the real invitation write path and records every unauthenticated or non-owner Worker response (status, headers and body) while open, after the cutoff, locked, and revealed before `reveals_at`. The recordings must be identical. A control checks that the owner's own link and the post-reveal predictions do differ, so a leak would be visible. The same spec checks that operator participation tracking (`listMissingPredictionRecipients` and the runbook's [submission monitoring query](operations-runbook.md#monitor-submissions)) returns only participants, question IDs and counts.

## Rule configuration drift

[`scripts/rule_config.py`](../scripts/rule_config.py) compares D1 (or the public API) with `season.json` for every rule-bearing field: question IDs, types, prompts, points, choices, units, ranking items, question-scoped answer aliases, settlement text, market sources, question cutoffs, roster and competition cutoff. The D1 bridge refuses drift, and the Pages workflow checks the live API on every run (an unreachable API only warns). Native seasons must have an exact, timezone-qualified cutoff and their market sources stored in D1.

### Rule amendments: the change record

A change approved after intake closes must be recorded in `season.json` with the exact normalized values the comparison prints, so it covers that change and no later edit. Each entry is the change record for that edit:

```json
"rule_amendments": [
  {"question_id": "fed_rate", "field": "settles", "approved_by": "Robert",
   "approved_at": "2027-03-01T15:00:00Z", "reason": "Why the change was approved",
   "impact": "Which questions, picks and points the change can affect",
   "season_value": "<printed season value>", "d1_value": "<printed D1 value>"}
]
```

| Field | Rule |
|---|---|
| `question_id` | A category ID in this `season.json`, or `"*"` for the season-level `players` and `picks_close`. An `id` amendment (a question added or removed) may name a question that exists only in D1. |
| `field` | One the comparison checks: `id`, `type`, `prompt`, `points`, `choices`, `unit`, `items`, `aliases`, `settles`, `live`, `question_cutoff_at` (or `players`, `picks_close` with `"*"`). |
| `approved_by` | Non-empty. Not checked against a roster (see below). |
| `approved_at` | ISO-8601 UTC instant (`Z` or `+00:00`), at or after the season’s exact `picks_close`. |
| `reason`, `impact` | Non-empty text. `impact` says which questions, picks and points the change can affect. Before reveal, describe the effect without naming anyone’s pick. |
| `season_value`, `d1_value` | The printed old (D1) and new (`season.json`) values; they must differ. |

**No definition changes during intake.** An amendment fails while the season’s `status` is `planning`, `draft`, `picks_open` or `open`, and when its `approved_at` precedes `picks_close`. Before intake opens, change `season.json` and D1 together so there is nothing to amend. The check reads the approval time the maintainer records; it cannot see a matching edit made to both sources during intake. Only a Worker-side freeze could, which is not built.

A malformed entry authorizes nothing and fails the check, with a message naming the season, entry, question and field (never a value). `python3 scripts/rule_config.py --check` validates every season offline and runs in [`release-checks.sh`](../scripts/release-checks.sh); the live and bridge comparisons apply the same validation, even when the API is unreachable.

**Grandfathered entries.** The GL27 Ryder Cup ruling (`ryder_cup`, `settles`, approved 2026-12-09) predates these rules. It has no `impact`, and its `approved_at` (`2026-12-09T00:00:00Z`, the ruling date at midnight UTC) is five hours before GL27’s exact close. `GRANDFATHERED` in `rule_config.py` exempts that one entry, keyed by season, question, field and `approved_at`, from those two rules only. Each exemption is also bound to a SHA-256 fingerprint of the approved record (every field except `impact`), so an entry under the same key with different values, approver or reason, or a second copy of it, gets no exemption. The approved record is unchanged; a maintainer may add `impact` to it later. The GL27 Bitcoin source and instant ruling (`bitcoin`, `settles`, approved 2026-12-12) was recorded after the close but also without `impact`; it is exempt from the `impact` rule only and still must follow the close.

**Open decision: who may approve.** `approved_by` is not constrained to [`certifiers.json`](../certifiers.json), which lists who may certify results, a different authority. The runbook names Robert as the commissioner who approves amendments; a maintainer may decide to enforce a roster.

Run it by hand at activation and before settlement: `python3 scripts/rule_config.py --api https://api.molinagentlemen.us`.

### Post-reveal pick corrections across D1 re-exports

When the commissioner rules on a revealed typo outside D1 (keeping the original D1 submission record intact), record the approved correction in `seasons/<ID>/season.json` under `pick_corrections` (`scripts/pick_corrections.py`):

```json
"pick_corrections": [
  {
    "participant_id": "pablo",
    "question_id": "mlb_opening",
    "original_value": "2026-05-07",
    "corrected_value": "2027-05-07",
    "approved_by": "Robert",
    "approved_at": "2026-12-12T00:00:00Z",
    "reason": "Commissioner ruling ..."
  }
]
```

- **Post-reveal only:** `pick_corrections` is forbidden before publication is eligible (`build.py`, `public_archive_lib.py`, `check_publication.py` and `pick_corrections.py` all fail closed without printing pick values).
- **Exact original match:** `d1_scoring_bridge.py` (and `publish_reveal.py`, which calls it) applies a recorded correction only when the exported D1 pick equals `original_value` and the slot is not withdrawn or missing. A mismatch fails closed rather than silently overwriting D1 data.
- **Offline check:** `python3 scripts/pick_corrections.py --check` runs in `release-checks.sh` and verifies that every entry is valid and reflected in `seasons/<ID>/picks.json`, so future re-exports or edits cannot silently revert an approved ruling. GL27 carries Robert’s 2026-12-12 MLB Opening Day year corrections (`pablo` `2026-05-07` → `2027-05-07`, `robert` `2026-06-10` → `2027-06-10`) while D1 retains the original submitted text.

### Stable choice and ranking IDs (assessment, not built)

Today a stored answer is the choice text itself. D1 `questions` keeps `choices` and `items` as plain strings in `config_json`, with no definition revision. `prediction_versions.value_json` holds `{"kind": "text", "value": "<choice>"}` or `{"kind": "ranking", "order": ["<item>", …]}`; the Worker (`worker/src/validation.ts`) canonicalizes to the configured spelling, and `site/submissions.js` submits the same text. The submission confirmation names the question but not the answer or a definition version. So a wording change to a choice or ranking item leaves earlier answers pointing at text that no longer matches, and the rule-drift check plus the intake freeze are what prevent that today.

Stable IDs would need a D1 migration (choice and item IDs in each question’s definition, and a definition revision pinned on each prediction version), a Worker change to accept and store IDs and to reject a definition edit after opening, matching changes to `site/submissions.js` and the export used by scoring, and a receipt that records the definition revision. Existing GL27 answers would keep their text and need a reviewed mapping. None of this is in place.

## Reveal procedure

1. **Authorize.** The commissioner approves the reveal time and scope (whole season). Record who and when.
2. **Reveal in D1.** With production authorization, record a Time Travel bookmark ([Backup and recovery](operations-runbook.md#backup-and-recovery)), then from `worker/` move the competition from `locked` to `revealed` (dry run without `--apply`):

   ```sh
   node scripts/lifecycle.mjs --competition <ID> --to revealed --reveals-at <UTC ms timestamp, e.g. 2026-12-09T05:44:00.000Z> \
     --approved-by "Robert" --reason "Commissioner-authorized reveal" \
     --target production --apply --confirm-production --time-travel-bookmark <bookmark>
   ```

   `--reveals-at` must not precede the cutoff. Paste the printed record into the [operations log](operations-log.md).
3. **Export outside the checkout.** `cd worker && npm run export:scoring -- --competition <ID> --mode public-reveal --target production --out ~/gl-private/<ID>-public-reveal.json`. The export refuses unless D1 is revealed with a non-null `reveals_at` that has passed and is not before the cutoff.
4. **Write canonical inputs.** From the repository root, on a new branch:

   ```sh
   python3 scripts/publish_reveal.py --season <ID> \
     --d1-export ~/gl-private/<ID>-public-reveal.json \
     --approved-by "Robert" --approved-at <UTC timestamp, e.g. 2026-12-09T05:44:00Z> --dry-run
   ```

   Drop `--dry-run` once it passes. Both modes first check three-way parity in a scratch copy; only the real run then writes the two files (restoring them if a write fails). The command refuses an export inside the repository, a private export, drift, a future reveal and an approval before the cutoff. It writes `status: "revealed"`, `reveals_at` and `reveal_authorization` to `seasons/<ID>/season.json` and the revealed picks to `seasons/<ID>/picks.json`, then requires the website scorer, archive scorer and D1 bridge to agree on every award and standing.
5. **Check and merge.** Run `python3 scripts/build.py && bash scripts/release-checks.sh`, inspect the diff, and open a PR with only the two season files and generated site data. Merging deploys. Because the daily build, weekly snapshot and monthly backup read the same two files, later runs keep the picks and standings.
6. **Verify.** Confirm the deployed `data/<ID>.json` shows the picks and that the next daily run leaves them unchanged.
7. **Make the season the default.** Set `"active"` in `seasons/index.json` to the revealed season (done for GL27 on 2026-12-09) so the homepage, Standings, Picks, Schedule and Markets open on it. Earlier seasons remain in the selector. `site/app.js` treats `revealed` like `active` and `settling`; update `scripts/tests/test_phase5_scoring_and_history.py` and `worker/scripts/test-frontend.mjs`, which assert the default season.

Test suites assert pre-reveal behavior against an isolated copy whose GL27 is reset to its pre-reveal state (`scripts/tests/_fixtures.py`), so committing the real reveal does not break CI. `scripts/tests/test_publication_gate.py` rehearses the reveal on synthetic data: locked and future reveals are refused, drift is refused, the authorized reveal survives two builds and the weekly snapshot matches the website.

## HTTPS enforcement (GL-16)

**Observed December 4, 2026 (read-only):** `molinagentlemen.us` and `api.molinagentlemen.us` are proxied by Cloudflare and answer plain HTTP with `200` and no redirect. `www` redirects to `https://molinagentlemen.us/`. No HSTS header is sent. TLS 1.1 is still accepted. One Google Trust Services certificate covers the apex, `api` and `*.api`, valid until March 3, 2027. GitHub Pages reports `https_enforced: false`. The maintainer's Cloudflare token can read but not change zone settings, and the GitHub account lacks repository admin, so the zone owner or repository owner applies these changes.

**Prepared changes, in order. Each needs approval before it is applied:**

1. **Cloudflare → SSL/TLS → Overview.** Confirm the encryption mode is still *Full*, as recorded at activation ([activation runbook](archive/production-activation-runbook.md)). Keep it there: the GitHub Pages origin has no valid certificate for the custom domain, so *Full (strict)* and Pages “Enforce HTTPS” must wait until Pages issues one. Never pair *Flexible* with Pages “Enforce HTTPS” (redirect loop).
2. **Cloudflare → SSL/TLS → Edge Certificates → Always Use HTTPS: On.** One zone setting redirects HTTP to HTTPS for the apex, `www` and `api`. Email DNS records for Resend are not proxied and are unaffected. Invitation links already use HTTPS, and URL fragments such as `#invite/...` are never sent to the server.
3. **Deploy the Worker change in this PR** (approved Worker release). The production and staging Worker redirects plain-HTTP `GET`/`HEAD` with `308` and refuses other plain-HTTP methods with `403 HTTPS_REQUIRED`, independent of zone settings.
4. **Optional hardening:** Minimum TLS version 1.2.
5. **HSTS: defer.** If adopted later, start on the apex only with a short `max-age`, without `includeSubDomains` or preload, after confirming every subdomain serves HTTPS.

**Verify after each step:**

```sh
curl -sI http://molinagentlemen.us/ | head -3         # expect 301 to https://molinagentlemen.us/
curl -sI http://www.molinagentlemen.us/ | head -3     # expect a redirect to https
curl -sI http://api.molinagentlemen.us/health | head -3   # expect 301 (zone) or 308 (Worker)
curl -s https://api.molinagentlemen.us/health          # expect {"status":"ok",...}
```

Then open the site and one synthetic or already-delivered invitation link over HTTPS and confirm the ballot loads. **Rollback:** turn “Always Use HTTPS” off; roll the Worker back to its previous version (`npx wrangler rollback --env production`).
