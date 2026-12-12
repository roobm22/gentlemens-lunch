# Public Competition Archive

This directory holds privacy-cleared, versioned public records for Gentlemen’s Lunch. Every file here is committed to a public GitHub repository and is **excluded from GitHub Pages** (`site/`). Zero private email addresses, unrevealed predictions, edit links, credentials, or private audit internals may ever be stored here.

## Directory Layout

| Path | Contents | Automation / Cadence |
| --- | --- | --- |
| `archive/historical-data/` | Canonical historical archive (`GL16`–`GL22`) and `GL23`–`GL26` reconciliation notes established in Phase 3.5. `GL21` Category 15 is redacted for non-contestant personal privacy. | Immutable historical archive |
| `archive/historical-sources/` | 19 privacy-cleared primary source documents (`GL17`–`GL20`, `GL22`–`GL26`) with byte-for-byte SHA-256 `MANIFEST.json`. Never duplicated by monthly backups. | Immutable source archive |
| `archive/final-snapshots/<SEASON>.json` | Permanent public snapshots of officially finalized competitions (`GL23`–`GL26`, and future finalized seasons), preserving revealed predictions, outcomes, per-question scores, tiebreak rulings, official champions, and separate reconciliation notes. | Created on finalization / detected by `monthly-public-backup.yml` (never overwrites existing snapshots) |
| `archive/monthly-backups/YYYY/MM/` | Monthly public competition data bundle (`backup.json` + SHA-256 `manifest.json`), referencing `archive/historical-sources/` by path and checksum without duplicating binaries. | `.github/workflows/monthly-public-backup.yml` (1st of month, 03:00 `America/New_York` + manual dispatch) |
| `archive/weekly-snapshots/<SEASON>/YYYY-MM-DD.json` | Weekly current and expected standings snapshots with week-over-week rank/points deltas, question-level actual vs. projected context, freshness warnings, and SHA-256 integrity hashes. | `.github/workflows/weekly-standings-snapshot.yml` (Sunday 20:00 `America/New_York` + manual dispatch) |
| `archive/backup-health.json` | Latest successful monthly backup and weekly snapshot timestamps, hashes, and health metadata. | Updated automatically when a new backup or snapshot is committed |

See [`docs/backup-and-snapshots.md`](../docs/backup-and-snapshots.md) and [`docs/archive/d1-operations.md`](../docs/archive/d1-operations.md) for Cloudflare D1 Time Travel recovery instructions, schedule details, and privacy controls.
