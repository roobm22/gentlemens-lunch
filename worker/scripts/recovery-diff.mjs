#!/usr/bin/env node
/**
 * List what a D1 Time Travel restore would drop (GL-17), as metadata only.
 *
 *   node scripts/recovery-diff.mjs --before <pre-restore.sqlite> --after <restored.sqlite> [--competition GL27]
 *
 * Both inputs are plain SQLite copies made with `restore-verify.mjs --keep-restored-db`
 * from encrypted `backup-d1.mjs` exports, kept OUTSIDE the repository. The report lists
 * prediction versions, audit events, invitations and delivery receipts present before the
 * restore but missing after it, so the operator can reconcile later valid submissions and
 * delivery records before reopening intake. `revocationsLostAfterRestore` lists links that
 * were revoked before the restore but are active again; revoke them again before resuming.
 * It never prints prediction values, addresses, tokens or digests.
 */
import fs from "node:fs";
import path from "node:path";
import { isPathInsideRepo, parseCliArgs, querySqlRows, sqlLiteral, validateScopedId } from "./_db-cli.mjs";

const TABLES = {
  prediction_versions: {
    key: "id",
    columns: "id, participant_id, question_id, version_number, action_kind, created_at, identity_assurance",
  },
  audit_events: { key: "id", columns: "id, sequence_number, action_type, participant_id, question_id, server_timestamp" },
  participant_invitations: { key: "id", columns: "id, participant_id, created_at, expires_at, revoked_at" },
  invitation_deliveries: {
    key: "invitation_id",
    columns: "invitation_id, participant_id, first_attempt_at, provider_id IS NOT NULL AS has_provider_receipt",
  },
  invitation_reissues: {
    key: "invitation_id",
    columns: "invitation_id, participant_id, replaces_invitation_id, first_attempt_at, provider_id IS NOT NULL AS has_provider_receipt",
  },
};

function tableExists(target, table) {
  return querySqlRows(target, `SELECT name FROM sqlite_master WHERE type = 'table' AND name = ${sqlLiteral(table)};`).length > 0;
}

export function recoveryDiff(beforePath, afterPath, competitionId) {
  const before = { target: "sqlite", sqlitePath: beforePath };
  const after = { target: "sqlite", sqlitePath: afterPath };
  const where = competitionId ? `WHERE competition_id = ${sqlLiteral(competitionId)}` : "";
  const report = { competitionId: competitionId ?? null, missingAfterRestore: {}, changedAfterRestore: {} };
  for (const [table, spec] of Object.entries(TABLES)) {
    if (!tableExists(before, table)) continue;
    const rows = (target) => (tableExists(target, table)
      ? querySqlRows(target, `SELECT ${spec.columns} FROM ${table} ${where} ORDER BY 1;`)
      : []);
    const afterRows = new Map(rows(after).map((r) => [r[spec.key], r]));
    const missing = [];
    const changed = [];
    for (const row of rows(before)) {
      const other = afterRows.get(row[spec.key]);
      if (!other) missing.push(row);
      else if (JSON.stringify(other) !== JSON.stringify(row)) changed.push({ before: row, after: other });
    }
    report.missingAfterRestore[table] = missing;
    if (changed.length) report.changedAfterRestore[table] = changed;
  }
  // A restore must never reactivate a link that had been revoked (or replaced by a reissue).
  const revocationsLost = [
    ...(report.changedAfterRestore.participant_invitations ?? [])
      .filter((c) => c.before.revoked_at && !c.after.revoked_at)
      .map((c) => ({ id: c.before.id, participant_id: c.before.participant_id, revoked_at: c.before.revoked_at })),
  ];
  report.revocationsLostAfterRestore = revocationsLost;
  report.summary = Object.fromEntries(
    Object.entries(report.missingAfterRestore).map(([t, rows]) => [t, rows.length]),
  );
  report.summary.revocationsLostAfterRestore = revocationsLost.length;
  return report;
}

function main() {
  const { flags } = parseCliArgs(process.argv.slice(2));
  const beforePath = flags.get("before");
  const afterPath = flags.get("after");
  if (!beforePath || !afterPath) throw new Error("Usage: recovery-diff.mjs --before <sqlite> --after <sqlite> [--competition <ID>]");
  for (const p of [beforePath, afterPath]) {
    if (!fs.existsSync(p)) throw new Error(`Not found: ${p}`);
    if (isPathInsideRepo(p)) throw new Error(`Private database copies must stay outside the repository: ${p}`);
  }
  const competitionId = flags.get("competition") ? validateScopedId(flags.get("competition"), "competition") : undefined;
  const report = recoveryDiff(path.resolve(beforePath), path.resolve(afterPath), competitionId);
  process.stdout.write(`${JSON.stringify(report, null, 2)}\n`);
}

if (import.meta.url === `file://${process.argv[1]}`) {
  try {
    main();
  } catch (err) {
    process.stderr.write(`recovery-diff error: ${err instanceof Error ? err.message : String(err)}\n`);
    process.exit(1);
  }
}
