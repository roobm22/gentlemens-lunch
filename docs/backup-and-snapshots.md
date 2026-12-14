# Automatic Backups, Recovery & Historical Standings Snapshots

This runbook documents the Phase 4 cloud-only, zero-cost backup and snapshot system for Gentlemen’s Lunch (`roobm22/gentlemens-lunch`).

- **Operating cost:** **$0/month** (Cloudflare Workers/D1 Free plan + GitHub Actions on a public repository).
- **Dependencies removed:** No Mac mini or local computer dependency, no private backup repository, no external cloud storage provider, and no mandatory daily encrypted D1 dumps or external witness service.
- **Website & scoring untouched:** `site/` design, historical year selector, and `scripts/glcore.py` scoring/tiebreak rules remain authoritative and unchanged.

---

## 1. Cloudflare D1 Time Travel (Complete Database Recovery)

Cloudflare D1 Time Travel provides built-in point-in-time recovery for the complete D1 database (including private `users.email`, pre-reveal predictions, prediction version history, and the internal SHA-256 `audit_events` chain).

### Verified Availability (Checked 2026-12-01)

| Database | Environment | Database ID | Region | Current State | Time Travel Verified |
| --- | --- | --- | --- | --- | --- |
| `gentlemens-lunch-staging` | `--env staging` | `17d7d2ac-6d90-4466-af3a-a522494f3b5f` | `WNAM` | 14 tables (synthetic data only) | Yes (`wrangler d1 time-travel info` returned live bookmark) |
| `gentlemens-lunch-production` | `--env production` | `dc30a1d0-0fc1-4b2d-a914-f42ad972600d` | `WNAM` | Empty (`0` user tables, `0` migrations) | Yes (`wrangler d1 time-travel info` returned live bookmark) |

### Free Plan Retention & Recovery Limitations

- **Retention window:** **7 days** on the Cloudflare Free plan (1-minute granularity; 30 days on Workers Paid).
- **Private data window:** Private records (`users.email`, unrevealed pre-deadline predictions, prediction version history, and internal audit events) are recoverable **only within the 7-day Time Travel window**. The maintainer accepts this limit; independent off-account backups of private data are no longer required.
- **Public records:** All approved public competition data, historical records (`GL16`–`GL26`), finalized seasons, and weekly standings progressions are preserved **indefinitely** in Git (`archive/`).
- **Operational constraints:**
  - `wrangler d1 time-travel restore` overwrites the target database **in-place** and cancels in-flight queries.
  - Cloudflare returns the pre-restore bookmark so a restore can be undone if needed.
  - Rate limit: **10 restores per 10 minutes** per database.
  - Shared provider trust boundary (Cloudflare account).

### Identifying Available Recovery Points

```sh
cd worker
# Current bookmark (run immediately before any migration or production write)
npx wrangler d1 time-travel info gentlemens-lunch-production --env production

# Bookmark at or just before a specific UTC timestamp (RFC3339 or Unix seconds)
npx wrangler d1 time-travel info gentlemens-lunch-production --env production \
  --timestamp="2026-12-04T23:55:00Z"
```

The step-by-step recovery procedure (pausing intake, current and target bookmarks, listing later submissions and delivery records with `recovery-diff.mjs`, reconciliation and verification before reopening) is in the [operations runbook](operations-runbook.md#backup-and-recovery).

### Restoring the Complete Database

> [!CAUTION]
> `time-travel restore` is a destructive in-place operation. Record the current bookmark first (returned automatically by restore as well) and obtain maintainer authorization before restoring `gentlemens-lunch-production`.

```sh
cd worker
# Restore to a recorded bookmark
npx wrangler d1 time-travel restore gentlemens-lunch-production --env production \
  --bookmark="<BOOKMARK>"

# Or restore to a specific point-in-time timestamp within the last 7 days
npx wrangler d1 time-travel restore gentlemens-lunch-production --env production \
  --timestamp="2026-12-04T23:55:00Z"
```

After restoring:
1. Record the undo bookmark printed by Wrangler.
2. Verify internal audit-chain integrity and expected row counts.
3. For staging rehearsals, substitute `gentlemens-lunch-staging --env staging`.

---

## 2. Monthly Public Data Backups

- **Workflow:** [`.github/workflows/monthly-public-backup.yml`](../.github/workflows/monthly-public-backup.yml)
- **Script:** [`scripts/monthly_backup.py`](../scripts/monthly_backup.py)
- **Schedule:** `0 3 1 * *` with `timezone: "America/New_York"` (3:00 AM Eastern on the 1st of every month; avoids DST 02:00 transitions) + `workflow_dispatch` manual trigger (`period`, `dry_run`, `force`).
- **Storage path:** `archive/monthly-backups/YYYY/MM/` (`backup.json` + `manifest.json`).
- **Contents:** Allowlisted competition metadata, public display names, annual memberships, questions & scoring rules, revealed predictions (strictly post-reveal), results with their certification blocks, market prices with their provenance, current & expected standings, all 11 official champions (`GL16`–`GL26`), `GL16`–`GL22` historical archive records, `GL23`–`GL26` reconciliation notes, record counts, source timestamps, completeness status, and SHA-256 checksums.
- **No binary duplication:** The 19 privacy-cleared original documents in `archive/historical-sources/` are verified against `MANIFEST.json` and referenced by path and SHA-256 checksum rather than copied each month.
- **D1 readiness & empty-DB protection:** Uses authoritative public repository files today (zero Cloudflare credentials in Actions). Supports `--d1-public-export <path>` after production activation without rewriting the pipeline; an empty D1 export never overwrites or removes canonical historical records.
- **Idempotency & permanence:** Existing `YYYY/MM/` backups are preserved indefinitely and verified rather than silently overwritten.

### Local Commands

```sh
python3 scripts/monthly_backup.py --dry-run
python3 scripts/monthly_backup.py --verify
```

---

## 3. Weekly Standings & Expected Standings Snapshots

- **Workflow:** [`.github/workflows/weekly-standings-snapshot.yml`](../.github/workflows/weekly-standings-snapshot.yml)
- **Script:** [`scripts/weekly_snapshot.py`](../scripts/weekly_snapshot.py)
- **Schedule:** `0 20 * * 0` with `timezone: "America/New_York"` (every Sunday at 8:00 PM Eastern — tracks EST/EDT automatically via GitHub Actions native IANA timezone support and runs 2.5–3.5 hours after Sunday’s 21:30 UTC `refresh-and-deploy.yml`). Also supports `workflow_dispatch` (`season`, `period_date`, `dry_run`, `force`).
- **Storage path:** `archive/weekly-snapshots/<SEASON>/YYYY-MM-DD.json` (e.g., `archive/weekly-snapshots/GL27/2026-12-06.json`).
- **Scoring parity:** Reuses `scripts/glcore.py` directly (dense-tier closest/ranking scoring, defending-champion tiebreak, exact current and expected standings methodology).
- **Captured context:**
  - Competition metadata, completed/live/unresolved/postponed/cancelled question counts, last update timestamps, data freshness warnings, and explicit completeness limitations. Market freshness uses the oldest per-symbol observation in `prices.json`; a partial or failed refresh marks the snapshot `partial` and names the symbols that kept earlier values.
  - Current standings (rank, points, actual points per completed question, rank/points deltas vs. previous valid comparable snapshot).
  - Expected standings (expected rank, expected points, projected points per question, expected rank/points deltas).
  - Question-level context cleanly separating `actual_outcome`/`actual_participant_points` (final only) from `projected_outcome`/`projected_participant_points` (live interim), plus market prices/caps, observation timestamps, and source references.
  - `week_over_week_summary` identifying leader changes, newly finalized questions, and questions driving expected standings swings to support Robert’s standings writeups.
- **Unrevealed / missing data:** Never fabricates scores or substitutes `0` for missing or unrevealed data; marks standings `available: false` (`null` values) with an explicit limitation note.

### Local Commands

```sh
python3 scripts/weekly_snapshot.py --dry-run
python3 scripts/weekly_snapshot.py --verify
```

---

## 4. Final Competition Snapshots

- **Script:** [`scripts/final_snapshot.py`](../scripts/final_snapshot.py)
- **Storage path:** `archive/final-snapshots/<SEASON>.json` (`GL23`–`GL26` preserved; future finalized seasons captured automatically by `monthly_backup.py` or manually via `python3 scripts/final_snapshot.py --season <ID>`).
- **Safeguards:** Never auto-finalizes a season or alters official results; cross-checks champions and winning points against `history.json`, preserves historical reconciliation notes separately, and verifies full public-record recovery.

---

## 5. Privacy Controls & GitHub Actions Behavior

- **Explicit allowlists & fail-closed checks (`scripts/public_archive_lib.py`):** Every backup and snapshot is constructed from explicit field allowlists and scanned recursively for emails, credentials, edit links, private keys, audit hashes, and non-finite numbers before writing or committing.
- **Reveal eligibility:** The shared [publication gate](publication-and-reveal.md#the-publication-gate) applies. Seasons with pre-reveal, locked, unknown or withheld status, a future `reveals_at`, or a revealed status without a complete reveal record fail closed (`PrivacyViolationError`, without printing any pick value) if any non-null pick appears in `seasons/<ID>/picks.json` or `site/data/<ID>.json`.
- **GL21 privacy redaction:** Enforces Category 15 redaction (`family_milestone_date_redacted`, `value_redacted_for_privacy: true`, null guesses, and absence of `archive/historical-sources/GL21/`).
- **No unnecessary website deployments:** [`.github/workflows/refresh-and-deploy.yml`](../.github/workflows/refresh-and-deploy.yml) ignores pushes touching only `archive/**`, `docs/**`, `worker/**`, or the backup/CI workflow files. Standard `GITHUB_TOKEN` bot pushes also do not re-trigger `push` workflows.
- **Concurrency & retry safety:** Both backup workflows share concurrency group `archive-write-${{ github.ref }}` (`cancel-in-progress: false`), so they never run at once. Each checks out the **current** branch tip with full history when it starts (not the commit that queued it), then pushes with up to three rebase retries; a conflicting rebase is aborted cleanly and the run fails for a re-run.
- **GitHub 60-day inactivity limit (public repositories):** GitHub automatically disables `on: schedule` workflows if a public repository has no repository activity for 60 days. No artificial keepalive commits are added (and keepalive commits are not guaranteed to override GitHub policy). Check the Actions tab periodically during quiet months and re-enable scheduled workflows if GitHub pauses them.
- **Backup health record:** Successful runs update `archive/backup-health.json` with latest timestamps, periods, paths, and SHA-256 checksums.

---

## 6. Phase 6 data

Custody, schedules and retention are unchanged: the same three scripts write the same files under `archive/`. [`test_backups_phase6_recovery.py`](../scripts/tests/test_backups_phase6_recovery.py) archives a synthetic season, restores it from the monthly backup alone and rebuilds it.

| File or data | Weekly snapshot | Monthly backup | Final snapshot | Why |
| --- | --- | --- | --- | --- |
| Certification blocks in `results.json` | Not copied | **Included** (`results`) | **Included** (`official_outcomes`) | The record of who certified. All three refuse to run on an uncertified `"final"`; the weekly file records standings, not the result record |
| `"proposed"` entries in `results.json` | Excluded | Excluded | Excluded | Not a result. A restore must not bring one back |
| `seasons/<ID>/prices.json`, including `observations`, `rate_checks`, `flags` | Values used per question | **Included** (`market_prices`) | Not included (outcomes are certified values) | The provenance fields are needed to rebuild the Markets tab |
| `site/data/prices-<ID>.json` | Excluded | Excluded | Excluded | Byte copy of `prices.json`; the build writes it again |
| `seasons/<ID>/event_status.json` | Excluded | Excluded | Excluded | Third-party candidates, never a result; football-data.org’s terms require removing its candidates if it is dropped, which a permanent archive could not do. The next result check rebuilds it |
| `seasons/<ID>/market_map.json` | Excluded | Excluded | Excluded | Reviewed configuration of a disabled feature, in Git |
| `data_sources.json` | Excluded | Excluded | Excluded | Configuration, in Git. The monthly manifest records the commit (`git_head_sha`) |
| `certifiers.json` | Excluded | Excluded | Excluded | The trust list comes from the repository, so an archive cannot vouch for itself. Never remove an entry an archive names |
| `probability_snapshot.json`, `*-projections.json` | Excluded | Excluded | Excluded | Provider data without permission to store it. Ignored by Git and refused by the release check |

**Restoring public records.** Git is the first source: every file above except the last row is committed. A monthly backup is the fallback for `season.json`, `picks.json`, `results.json`, `prices.json`, `players.json`, `aliases.json` and `history.json`; it holds allowlisted fields only (a season’s `rule_amendments`, for example, is not among them), so compare with Git history where possible. Then:

1. Take `data_sources.json`, `certifiers.json` and any `market_map.json` from Git. Without the certifier list the restored results are refused.
2. Run `python3 scripts/build.py` and `bash scripts/release-checks.sh`. Proposed results stay absent; an open proposal pull request is still only a proposal.
3. Expect the Schedule tab to show events as scheduled, without candidates, until `event_status.json` is restored from Git or the result check runs again.

**D1.** Phase 6 adds no migration, table or Worker code, and does not touch submissions, so [Time Travel](#1-cloudflare-d1-time-travel-complete-database-recovery) and the [restore procedure](operations-runbook.md#backup-and-recovery) are unchanged, including listing and reconciling submissions newer than the restore point. None of the files above is stored in D1. If Kalshi storage is ever authorized, it changes this section: see the [storage design](archive/phase6-data-automation-plan.md#proposed-storage-design-blocked-on-authorization).
