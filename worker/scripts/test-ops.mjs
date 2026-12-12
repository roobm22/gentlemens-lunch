#!/usr/bin/env node
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { verifyCompetitionAuditChain } from "./_audit-chain.mjs";
import { assertProductionWriteAuthorized, executeSqlScript } from "./_db-cli.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const WORKER_DIR = path.resolve(__dirname, "..");
const REPO_ROOT = path.resolve(WORKER_DIR, "..");

function runNode(scriptRelPath, args, envExtra = {}) {
  return execFileSync(process.execPath, [path.join(WORKER_DIR, scriptRelPath), ...args], {
    cwd: WORKER_DIR,
    encoding: "utf8",
    env: { ...process.env, ...envExtra },
  });
}

function runNodeExpectFailure(scriptRelPath, args, envExtra = {}) {
  try {
    runNode(scriptRelPath, args, envExtra);
  } catch (err) {
    return `${err.stdout ?? ""}\n${err.stderr ?? ""}\n${err.message}`;
  }
  throw new Error(`Expected ${scriptRelPath} ${args.join(" ")} to fail, but it succeeded.`);
}

function canonicalJson(value) {
  if (value === null) return "null";
  if (typeof value === "boolean") return value ? "true" : "false";
  if (typeof value === "number") return JSON.stringify(Object.is(value, -0) ? 0 : value);
  if (typeof value === "string") return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(",")}]`;
  const keys = Object.keys(value).sort();
  return `{${keys
    .filter((k) => value[k] !== undefined)
    .map((k) => `${JSON.stringify(k)}:${canonicalJson(value[k])}`)
    .join(",")}}`;
}

function sha256(str) {
  return crypto.createHash("sha256").update(str).digest("hex");
}

function sqliteJson(dbPath, sql) {
  const out = execFileSync("sqlite3", ["-json", dbPath, sql], { encoding: "utf8" }).trim();
  return out ? JSON.parse(out) : [];
}

// Writes one prediction the way the website does (participant actor, no reason). The default
// level is the pre-0008 'self_selected'; pass { assurance: "invitation_link" } for a post-0008 write.
// With { orphan: true } it records only the audit event and head, as a partially applied write
// would leave them (no prediction version, no effective pointer).
function nativeWrite(dbPath, comp, pid, qid, value, ts, { orphan = false, assurance = "self_selected" } = {}) {
  const q = (v) => (v === null || v === undefined ? "NULL" : `'${String(v).replace(/'/g, "''")}'`);
  const [head] = sqliteJson(
    dbPath,
    `SELECT audit_head_seq AS seq, audit_head_event_id AS eid, audit_head_hash AS hash FROM competitions WHERE id = ${q(comp)};`,
  );
  const [eff] = sqliteJson(
    dbPath,
    `SELECT ep.current_version_number AS n, ep.current_version_id AS vid, pv.value_json AS v
     FROM effective_predictions ep JOIN prediction_versions pv ON pv.id = ep.current_version_id
     WHERE ep.competition_id = ${q(comp)} AND ep.participant_id = ${q(pid)} AND ep.question_id = ${q(qid)};`,
  );
  const prevN = eff ? eff.n : 0;
  const newN = prevN + 1;
  const kind = prevN ? "revise" : "submit";
  const actionType = prevN ? "prediction.revised" : "prediction.submitted";
  const valueJson = canonicalJson(value);
  const suffix = crypto.randomUUID();
  const evt = `evt_native_${suffix}`;
  const pv = `pv_native_${suffix}`;
  const req = `req_native_${suffix}`;
  const seq = head.seq + 1;
  const hash = sha256(
    canonicalJson({
      domain: "gentlemens-lunch.audit-event.v1",
      schemaVersion: 1,
      id: evt,
      competitionId: comp,
      sequenceNumber: seq,
      actionType,
      actorId: pid,
      actorRole: "participant",
      identityAssurance: assurance,
      participantId: pid,
      questionId: qid,
      serverTimestamp: ts,
      previousVersionId: eff ? eff.vid : null,
      newVersionId: pv,
      previousVersionNumber: prevN,
      newVersionNumber: newN,
      beforeValueJson: eff ? eff.v : null,
      afterValueJson: valueJson,
      reason: null,
      evidenceRef: null,
      requestId: req,
      idempotencyKey: null,
      previousEventId: head.eid,
      previousEventHash: head.hash,
    }),
  );
  const effectiveSql = eff
    ? `UPDATE effective_predictions SET current_version_number = ${newN}, current_version_id = ${q(pv)}, last_audit_event_id = ${q(evt)}, updated_at = ${q(ts)}
       WHERE competition_id = ${q(comp)} AND participant_id = ${q(pid)} AND question_id = ${q(qid)};`
    : `INSERT INTO effective_predictions (competition_id, participant_id, question_id, current_version_number, current_version_id,
         original_version_id, last_audit_event_id, updated_at)
       VALUES (${q(comp)}, ${q(pid)}, ${q(qid)}, 1, ${q(pv)}, ${q(pv)}, ${q(evt)}, ${q(ts)});`;
  const versionSql = orphan
    ? ""
    : `INSERT INTO prediction_versions (id, competition_id, participant_id, question_id, version_number, action_kind, value_json,
  previous_version_id, audit_event_id, created_at, created_by_actor_id, created_by_role, identity_assurance, request_id)
VALUES (${q(pv)}, ${q(comp)}, ${q(pid)}, ${q(qid)}, ${newN}, ${q(kind)}, ${q(valueJson)}, ${q(eff ? eff.vid : null)}, ${q(evt)},
  ${q(ts)}, ${q(pid)}, 'participant', ${q(assurance)}, ${q(req)});
${effectiveSql}`;
  execFileSync("sqlite3", ["-bail", dbPath], {
    encoding: "utf8",
    input: `PRAGMA foreign_keys=ON;
BEGIN IMMEDIATE;
INSERT INTO audit_events (id, schema_version, competition_id, sequence_number, action_type, actor_id, actor_role,
  identity_assurance, participant_id, question_id, server_timestamp, previous_version_id, new_version_id,
  previous_version_number, new_version_number, before_value_json, after_value_json, reason, evidence_ref,
  request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash)
VALUES (${q(evt)}, 1, ${q(comp)}, ${seq}, ${q(actionType)}, ${q(pid)}, 'participant', ${q(assurance)}, ${q(pid)}, ${q(qid)},
  ${q(ts)}, ${q(eff ? eff.vid : null)}, ${q(pv)}, ${prevN}, ${newN}, ${q(eff ? eff.v : null)}, ${q(valueJson)}, NULL, NULL,
  ${q(req)}, NULL, ${q(head.eid)}, ${q(head.hash)}, ${q(hash)});
UPDATE competitions SET audit_head_seq = ${seq}, audit_head_event_id = ${q(evt)}, audit_head_hash = ${q(hash)} WHERE id = ${q(comp)};
${versionSql}
COMMIT;
`,
  });
}

function main() {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "gl-ops-test-"), { mode: 0o700 });
  const dbPath = path.join(tmpDir, "ops-test.sqlite");
  const backupDir = path.join(tmpDir, "backups");
  const keyFile = path.join(tmpDir, "backup.key");
  const wrongKeyFile = path.join(tmpDir, "wrong.key");
  const hmacKeyFile = path.join(tmpDir, "checkpoint.hmac.key");

  try {
    fs.writeFileSync(keyFile, crypto.randomBytes(32).toString("hex"), { mode: 0o600 });
    fs.writeFileSync(wrongKeyFile, crypto.randomBytes(32).toString("hex"), { mode: 0o600 });
    fs.writeFileSync(hmacKeyFile, crypto.randomBytes(32).toString("hex"), { mode: 0o600 });

    const m1 = fs.readFileSync(path.join(WORKER_DIR, "migrations/0001_audited_foundation.sql"), "utf8");
    const m2 = fs.readFileSync(
      path.join(WORKER_DIR, "migrations/0002_simplified_competition_backend.sql"),
      "utf8",
    );
    const m3 = fs.readFileSync(
      path.join(WORKER_DIR, "migrations/0003_historical_founding_seasons.sql"),
      "utf8",
    );
    execFileSync("sqlite3", [dbPath], { input: `${m1}\n${m2}\n${m3}\n`, encoding: "utf8" });

    // 0. Standalone SQLite batches are all-or-nothing: a failure in the middle leaves the original state
    const atomicDbPath = path.join(tmpDir, "atomic-batch.sqlite");
    execFileSync("sqlite3", [atomicDbPath, "CREATE TABLE t (v INTEGER NOT NULL CHECK (v > 0)) STRICT; INSERT INTO t VALUES (10);"]);
    const atomicTarget = { target: "sqlite", sqlitePath: atomicDbPath, persistTo: null };
    assert.throws(() =>
      executeSqlScript(atomicTarget, [
        "INSERT INTO t VALUES (1);",
        "INSERT INTO t VALUES (-2);",
        "INSERT INTO t VALUES (3);",
      ]),
    );
    const atomicRows = execFileSync("sqlite3", [atomicDbPath, "SELECT group_concat(v) FROM t;"], { encoding: "utf8" }).trim();
    assert.equal(atomicRows, "10", "failed SQLite batch must not commit statements before or after the failure");
    executeSqlScript(atomicTarget, ["INSERT INTO t VALUES (1);", "INSERT INTO t VALUES (3);"]);
    assert.equal(
      execFileSync("sqlite3", [atomicDbPath, "SELECT group_concat(v) FROM t ORDER BY v;"], { encoding: "utf8" }).trim(),
      "10,1,3",
    );

    // 0b. Lifecycle transitions (GL-08, GL-13): validated, conditional, recorded; production guarded
    const lifeDbPath = path.join(tmpDir, "lifecycle.sqlite");
    const inviteMigrations = ["0004_participant_invitations.sql", "0005_invitation_delivery.sql", "0006_invitation_reissue.sql"]
      .map((name) => fs.readFileSync(path.join(WORKER_DIR, "migrations", name), "utf8")).join("\n");
    execFileSync("sqlite3", [lifeDbPath], { input: `${m1}\n${m2}\n${m3}\n${inviteMigrations}\n`, encoding: "utf8" });
    runNode("scripts/import-roster.mjs", [
      "--sqlite", lifeDbPath, "--competition", "SYNTH-LIFE", "--season-source", "GL27",
      "--file", path.join(WORKER_DIR, "test/fixtures/synthetic-gl27-roster.json"),
      "--title", "Synthetic lifecycle", "--ensure-competition", "--apply",
    ]);
    const lifeSql = (sql) => execFileSync("sqlite3", [lifeDbPath, sql], { encoding: "utf8" }).trim();
    const life = (args) => JSON.parse(runNode("scripts/lifecycle.mjs", ["--sqlite", lifeDbPath, "--competition", "SYNTH-LIFE", ...args]));
    const lifeFail = (args) => runNodeExpectFailure("scripts/lifecycle.mjs", ["--sqlite", lifeDbPath, "--competition", "SYNTH-LIFE", ...args]);
    const who = ["--approved-by", "Synthetic Commissioner", "--reason", "synthetic test"];
    lifeSql("UPDATE competitions SET exclusive_cutoff_at = '2099-01-01T05:00:00.000Z' WHERE id = 'SYNTH-LIFE';");
    const dry = life(["--to", "locked", ...who]);
    assert.equal(dry.mode, "dry-run");
    assert.equal(lifeSql("SELECT lifecycle_state FROM competitions WHERE id = 'SYNTH-LIFE';"), "open");
    assert.match(lifeFail(["--to", "locked", "--reason", "x", "--apply"]), /approved-by is required/);
    assert.equal(life(["--to", "locked", ...who, "--apply"]).verified.lifecycleState, "locked");
    assert.match(lifeFail(["--to", "revealed", "--reveals-at", "2099-01-02T00:00:00.000Z", ...who, "--apply"]), /before the cutoff/);
    assert.equal(life(["--to", "open", ...who, "--apply"]).verified.lifecycleState, "open");
    assert.match(lifeFail(["--to", "revealed", ...who, "--apply"]), /not allowed/);
    life(["--to", "locked", ...who, "--apply"]);
    lifeSql("UPDATE competitions SET opens_at = '1999-12-01T00:00:00.000Z', exclusive_cutoff_at = '2000-01-01T05:00:00.000Z' WHERE id = 'SYNTH-LIFE';");
    assert.match(lifeFail(["--to", "open", ...who, "--apply"]), /Cannot reopen after the cutoff/);
    assert.match(lifeFail(["--to", "revealed", ...who, "--apply"]), /reveals-at must be/);
    assert.match(lifeFail(["--to", "revealed", "--reveals-at", "2000-02-31T00:00:00.000Z", ...who, "--apply"]), /reveals-at must be/);
    assert.match(lifeFail(["--to", "revealed", "--reveals-at", "1999-01-01T00:00:00.000Z", ...who, "--apply"]), /precedes the cutoff/);
    const revealed = life(["--to", "revealed", "--reveals-at", "2000-01-02T00:00:00.000Z", ...who, "--apply"]);
    assert.equal(revealed.verified.lifecycleState, "revealed");
    assert.equal(revealed.verified.revealsAt, "2000-01-02T00:00:00.000Z");
    assert.equal(revealed.record.transition, "locked -> revealed");
    assert.match(
      runNodeExpectFailure("scripts/lifecycle.mjs", ["--target", "production", "--competition", "GL27", "--to", "locked", ...who, "--apply"]),
      /confirm-production/,
    );

    // 0c. Recovery rehearsal (GL-17): a "restore" to an earlier copy is diffed against the
    // pre-restore copy, listing later submissions and invitation records as metadata only.
    const beforeRestore = path.join(tmpDir, "pre-restore.sqlite");
    const restored = path.join(tmpDir, "restored.sqlite");
    lifeSql("INSERT INTO participant_invitations (id, competition_id, participant_id, token_digest, created_at, expires_at) VALUES ('inv_old', 'SYNTH-LIFE', 'jack', '" + "c".repeat(64) + "', '2026-11-30T00:00:00.000Z', '2099-01-01T05:00:00.000Z');");
    fs.copyFileSync(lifeDbPath, restored); // recovery point: before the later activity below
    lifeSql("UPDATE participant_invitations SET revoked_at = '2026-12-02T13:00:00.000Z' WHERE id = 'inv_old';");
    lifeSql("UPDATE competitions SET lifecycle_state = 'open', reveals_at = NULL, opens_at = '2026-01-01T00:00:00.000Z', exclusive_cutoff_at = '2099-01-01T05:00:00.000Z' WHERE id = 'SYNTH-LIFE';");
    const later = execFileSync("sqlite3", [lifeDbPath, "SELECT audit_head_seq, audit_head_event_id, audit_head_hash FROM competitions WHERE id = 'SYNTH-LIFE';"], { encoding: "utf8" }).trim().split("|");
    const laterHash = "b".repeat(64);
    execFileSync("sqlite3", [lifeDbPath], { encoding: "utf8", input: `
      PRAGMA foreign_keys = ON;
      INSERT INTO audit_events (id, schema_version, competition_id, sequence_number, action_type, actor_id, actor_role, identity_assurance, participant_id, question_id, server_timestamp, previous_version_id, new_version_id, previous_version_number, new_version_number, before_value_json, after_value_json, request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash)
        VALUES ('ev_later', 1, 'SYNTH-LIFE', ${Number(later[0]) + 1}, 'prediction.submitted', 'jack', 'participant', 'self_selected', 'jack', 'cfp', '2026-12-02T12:00:00.000Z', NULL, 'pv_later', 0, 1, NULL, '{"kind":"text","value":"Synthetic secret pick"}', 'req_later', 'idem_later', ${later[1] ? `'${later[1]}'` : "NULL"}, '${later[2]}', '${laterHash}');
      UPDATE competitions SET audit_head_seq = ${Number(later[0]) + 1}, audit_head_event_id = 'ev_later', audit_head_hash = '${laterHash}' WHERE id = 'SYNTH-LIFE';
      INSERT INTO prediction_versions (id, competition_id, participant_id, question_id, version_number, action_kind, value_json, previous_version_id, audit_event_id, created_at, created_by_actor_id, created_by_role, identity_assurance, request_id)
        VALUES ('pv_later', 'SYNTH-LIFE', 'jack', 'cfp', 1, 'submit', '{"kind":"text","value":"Synthetic secret pick"}', NULL, 'ev_later', '2026-12-02T12:00:00.000Z', 'jack', 'participant', 'self_selected', 'req_later');
    ` });
    fs.copyFileSync(lifeDbPath, beforeRestore);
    const diffOut = runNode("scripts/recovery-diff.mjs", ["--before", beforeRestore, "--after", restored, "--competition", "SYNTH-LIFE"]);
    const diff = JSON.parse(diffOut);
    assert.equal(diff.summary.prediction_versions, 1);
    assert.equal(diff.summary.audit_events, 1);
    assert.equal(diff.missingAfterRestore.prediction_versions[0].participant_id, "jack");
    assert.deepEqual(diff.revocationsLostAfterRestore.map((r) => r.id), ["inv_old"]);
    assert.equal(diff.summary.revocationsLostAfterRestore, 1);
    assert(!diffOut.includes("Synthetic secret pick"), "recovery diff must not print prediction values");
    assert.match(
      runNodeExpectFailure("scripts/recovery-diff.mjs", ["--before", path.join(WORKER_DIR, "package.json"), "--after", restored]),
      /outside the repository/,
    );

    // 1. Historical migration (GL16-GL26): preview, apply, idempotency, reconcile, and immutability triggers
    const previewOut = JSON.parse(
      runNode("scripts/migrate-history.mjs", ["--sqlite", dbPath, "--preview"]),
    );
    assert.equal(previewOut.mode, "preview");
    assert.equal(previewOut.permanentUsersCount, 8);
    assert.equal(previewOut.foundingSeasons.length, 1);
    assert.equal(previewOut.foundingSeasons[0].competitionId, "GL16");
    assert.equal(previewOut.foundingSeasons[0].champions[0].participantId, "carlos");
    assert.equal(previewOut.foundingSeasons[0].champions[0].winningPoints, null);
    assert.equal(previewOut.seasons.length, 10);
    assert.equal(previewOut.plannedInserts.foundingSeasons, 1);
    assert.equal(previewOut.plannedInserts.competitions, 10);
    assert.equal(previewOut.plannedInserts.participants, 80);
    assert.equal(previewOut.plannedInserts.questions, 218);
    assert.equal(previewOut.plannedInserts.historicalResults, 218);
    assert.equal(previewOut.plannedInserts.historicalPredictions, 1744);
    assert.equal(previewOut.plannedInserts.historicalStandings, 79);
    assert.equal(previewOut.plannedInserts.historicalChampions, 10);
    assert(previewOut.unresolvedFindings.some((f) => f.scope.includes("GL16")));
    assert(previewOut.unresolvedFindings.some((f) => f.scope.includes("GL18")));
    assert(previewOut.unresolvedFindings.some((f) => f.scope.includes("GL19")));

    const apply1Out = JSON.parse(
      runNode("scripts/migrate-history.mjs", ["--sqlite", dbPath, "--apply"]),
    );
    assert.equal(apply1Out.mode, "applied");
    assert.equal(apply1Out.reconciliation.reconciled, true);
    assert.equal(apply1Out.reconciliation.foundingSeasons.length, 1);
    assert.equal(apply1Out.reconciliation.seasons.length, 10);

    // Spot-check definitively confirmed champions and GL22 recovered picks in SQLite
    const gl19Champ = execFileSync("sqlite3", [
      dbPath,
      `SELECT participant_id, winning_points FROM historical_champions WHERE competition_id = 'GL19';`,
    ], { encoding: "utf8" }).trim();
    assert.equal(gl19Champ, "pablo|31.0");
    const gl18Champ = execFileSync("sqlite3", [
      dbPath,
      `SELECT participant_id, winning_points FROM historical_champions WHERE competition_id = 'GL18';`,
    ], { encoding: "utf8" }).trim();
    assert.equal(gl18Champ, "bob|36.0");
    const gl22NonNull = execFileSync("sqlite3", [
      dbPath,
      `SELECT COUNT(*) FROM historical_predictions WHERE competition_id = 'GL22' AND raw_pick_json != 'null';`,
    ], { encoding: "utf8" }).trim();
    assert.equal(gl22NonNull, "208");
    const gl21Cat15 = execFileSync("sqlite3", [
      dbPath,
      `SELECT question_id, prompt FROM questions WHERE competition_id = 'GL21' AND sort_order = 15;`,
    ], { encoding: "utf8" }).trim();
    assert.equal(
      gl21Cat15,
      "family_milestone_date_redacted|Redacted personal milestone date (non-contestant family member; details withheld from public Git)",
      "GL21 Category 15 must remain privacy-redacted",
    );
    assert.equal(
      fs.existsSync(path.join(REPO_ROOT, "archive/historical-sources/GL21")),
      false,
      "Raw GL21 source binaries must remain withheld from public Git",
    );
    const gl21RedactedPicks = execFileSync("sqlite3", [
      dbPath,
      `SELECT COUNT(*) FROM historical_predictions WHERE competition_id = 'GL21' AND question_id = 'family_milestone_date_redacted' AND raw_pick_json = 'null';`,
    ], { encoding: "utf8" }).trim();
    assert.equal(gl21RedactedPicks, "8");

    const apply2Out = JSON.parse(
      runNode("scripts/migrate-history.mjs", ["--sqlite", dbPath, "--apply"]),
    );
    assert.equal(apply2Out.statementsExecuted, 0, "Historical migration must be idempotent");

    const reconcileOut = JSON.parse(
      runNode("scripts/migrate-history.mjs", ["--sqlite", dbPath, "--reconcile"]),
    );
    assert.equal(reconcileOut.reconciled, true);

    // Immutability triggers must prevent silent modification/deletion of historical tables (GL16-GL26)
    assert.throws(() => {
      execFileSync("sqlite3", [
        dbPath,
        `UPDATE historical_founding_seasons SET winning_points = 99 WHERE competition_id = 'GL16';`,
      ]);
    }, /IMMUTABLE_HISTORICAL_RECORD/);
    assert.throws(() => {
      execFileSync("sqlite3", [
        dbPath,
        `DELETE FROM historical_founding_seasons WHERE competition_id = 'GL16';`,
      ]);
    }, /IMMUTABLE_HISTORICAL_RECORD/);
    assert.throws(() => {
      execFileSync("sqlite3", [
        dbPath,
        `UPDATE historical_standings SET total_points = 999 WHERE competition_id = 'GL26' AND participant_id = 'robert';`,
      ]);
    }, /IMMUTABLE_HISTORICAL_RECORD/);
    assert.throws(() => {
      execFileSync("sqlite3", [
        dbPath,
        `UPDATE historical_predictions SET points_awarded = 99 WHERE competition_id = 'GL17' AND participant_id = 'pablo' AND question_id = 'djia';`,
      ]);
    }, /IMMUTABLE_HISTORICAL_RECORD/);
    assert.throws(() => {
      execFileSync("sqlite3", [
        dbPath,
        `DELETE FROM historical_champions WHERE competition_id = 'GL17';`,
      ]);
    }, /IMMUTABLE_HISTORICAL_RECORD/);
    assert.throws(() => {
      execFileSync("sqlite3", [
        dbPath,
        `DELETE FROM historical_champions WHERE competition_id = 'GL26';`,
      ]);
    }, /IMMUTABLE_HISTORICAL_RECORD/);

    // 2. Synthetic GL27 roster import: dry-run, apply, idempotency, email update, conflict rejection, privacy
    const synthFixturePath = path.join(
      WORKER_DIR,
      "test/fixtures/synthetic-gl27-roster.json",
    );
    const dryRunStdout = runNode("scripts/import-roster.mjs", [
      "--file",
      synthFixturePath,
      "--sqlite",
      dbPath,
      "--dry-run",
      "--verify-history",
      "--ensure-competition",
    ]);
    assert.equal(dryRunStdout.includes("@gl-synth.example"), false, "Stdout must never leak emails");
    const dryRunParsed = JSON.parse(dryRunStdout);
    assert.equal(dryRunParsed.totalContestants, 9);
    assert.equal(dryRunParsed.contestants.find((c) => c.userId === "mike").returningFromHistory, false);

    const import1 = JSON.parse(
      runNode("scripts/import-roster.mjs", [
        "--file",
        synthFixturePath,
        "--sqlite",
        dbPath,
        "--apply",
        "--verify-history",
        "--ensure-competition",
      ]),
    );
    assert.equal(import1.mode, "applied");

    const import2 = JSON.parse(
      runNode("scripts/import-roster.mjs", [
        "--file",
        synthFixturePath,
        "--sqlite",
        dbPath,
        "--apply",
        "--verify-history",
      ]),
    );
    assert.equal(import2.statementsPlanned, 0, "Re-importing unchanged roster must be a no-op");

    // Private email update for Mike without creating duplicate user
    const updatedFixturePath = path.join(tmpDir, "roster-email-update.json");
    const baseFixture = JSON.parse(fs.readFileSync(synthFixturePath, "utf8"));
    baseFixture.contestants = baseFixture.contestants.map((c) =>
      c.userId === "mike" ? { ...c, email: "mike.updated@gl-synth.example" } : c,
    );
    fs.writeFileSync(updatedFixturePath, JSON.stringify(baseFixture), { mode: 0o600 });
    const emailUpdateRes = JSON.parse(
      runNode("scripts/import-roster.mjs", [
        "--file",
        updatedFixturePath,
        "--sqlite",
        dbPath,
        "--apply",
      ]),
    );
    assert.equal(
      emailUpdateRes.contestants.find((c) => c.userId === "mike").userAction,
      "update",
    );

    // Email conflict across two different user IDs must abort (no silent merge) & never echo email
    const conflictFixturePath = path.join(tmpDir, "roster-email-conflict.json");
    baseFixture.contestants = baseFixture.contestants.map((c) =>
      c.userId === "bob" ? { ...c, email: "mike.updated@gl-synth.example" } : c,
    );
    fs.writeFileSync(conflictFixturePath, JSON.stringify(baseFixture), { mode: 0o600 });
    const conflictErr = runNodeExpectFailure("scripts/import-roster.mjs", [
      "--file",
      conflictFixturePath,
      "--sqlite",
      dbPath,
      "--dry-run",
    ]);
    assert(conflictErr.includes("EMAIL_CONFLICT"));
    assert(!conflictErr.includes("mike.updated@gl-synth.example"));

    // Staging target rejects non-synthetic domain
    const nonSynthFixture = path.join(tmpDir, "roster-non-synth.json");
    baseFixture.contestants = [
      { userId: "bob", displayName: "Bob", email: "bob@real-domain.org", emailOptIn: true },
    ];
    fs.writeFileSync(nonSynthFixture, JSON.stringify(baseFixture), { mode: 0o600 });
    const stagingErr = runNodeExpectFailure("scripts/import-roster.mjs", [
      "--file",
      nonSynthFixture,
      "--target",
      "staging",
      "--dry-run",
    ]);
    assert(stagingErr.includes("STAGING_PRIVACY_VIOLATION"));
    assert(!stagingErr.includes("bob@real-domain.org"));

    // Email consent must be explicit: a missing or non-boolean emailOptIn is rejected before any write
    for (const [label, consent] of [["missing", undefined], ["string", "yes"], ["null", null]]) {
      const consentFixture = path.join(tmpDir, `roster-consent-${label}.json`);
      const contestants = JSON.parse(fs.readFileSync(synthFixturePath, "utf8")).contestants.map((c) =>
        c.userId === "carlos" ? { ...c, emailOptIn: consent } : c,
      );
      fs.writeFileSync(consentFixture, JSON.stringify({ competitionId: "SYNTH-GL27", contestants }), {
        mode: 0o600,
      });
      const consentErr = runNodeExpectFailure("scripts/import-roster.mjs", [
        "--file",
        consentFixture,
        "--sqlite",
        dbPath,
        "--apply",
      ]);
      assert(consentErr.includes("EMAIL_CONSENT_REQUIRED"), `${label} consent must be rejected`);
      assert(consentErr.includes("'carlos'"));
      assert(!consentErr.includes("@gl-synth.example"));
    }
    const explicitOptOutFixture = path.join(tmpDir, "roster-consent-false.json");
    const optOutContestants = JSON.parse(fs.readFileSync(synthFixturePath, "utf8")).contestants.map(
      (c) => (c.userId === "carlos" ? { ...c, emailOptIn: false } : c),
    );
    fs.writeFileSync(
      explicitOptOutFixture,
      JSON.stringify({ competitionId: "SYNTH-GL27", contestants: optOutContestants }),
      { mode: 0o600 },
    );
    const optOutDryRun = JSON.parse(
      runNode("scripts/import-roster.mjs", ["--file", explicitOptOutFixture, "--sqlite", dbPath, "--dry-run"]),
    );
    assert.equal(optOutDryRun.contestants.find((c) => c.userId === "carlos").userAction, "update");

    // 3. Seed one synthetic audited prediction chain event into SYNTH-GL27 and verify encrypted backup + restore + checkpoints
    const ts = "2026-11-30T18:00:00.000Z";
    const valueJson = canonicalJson({ kind: "number", value: 6450 });
    const evtHash = sha256(
      canonicalJson({
        domain: "gentlemens-lunch.audit-event.v1",
        schemaVersion: 1,
        id: "evt_ops_1",
        competitionId: "SYNTH-GL27",
        sequenceNumber: 1,
        actionType: "prediction.submitted",
        actorId: "mike",
        actorRole: "participant",
        identityAssurance: "self_selected",
        participantId: "mike",
        questionId: "sp500",
        serverTimestamp: ts,
        previousVersionId: null,
        newVersionId: "pv_ops_1",
        previousVersionNumber: 0,
        newVersionNumber: 1,
        beforeValueJson: null,
        afterValueJson: valueJson,
        reason: null,
        evidenceRef: null,
        requestId: "req_ops_1",
        idempotencyKey: "idem_ops_1",
        previousEventId: null,
        previousEventHash: "GENESIS",
      }),
    );

    execFileSync("sqlite3", [
      dbPath,
      `BEGIN IMMEDIATE;
       INSERT INTO questions (competition_id, question_id, prompt, question_type, config_json, question_cutoff_at, sort_order, created_at)
       VALUES ('SYNTH-GL27', 'sp500', 'S&P 500 close', 'closest', '{"unit":"index","points":[5,3,1]}', NULL, 1, '${ts}');
       INSERT INTO audit_events (
         id, schema_version, competition_id, sequence_number, action_type,
         actor_id, actor_role, identity_assurance, participant_id, question_id, server_timestamp,
         previous_version_id, new_version_id, previous_version_number, new_version_number,
         before_value_json, after_value_json, reason, evidence_ref,
         request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash
       ) VALUES (
         'evt_ops_1', 1, 'SYNTH-GL27', 1, 'prediction.submitted',
         'mike', 'participant', 'self_selected', 'mike', 'sp500', '${ts}',
         NULL, 'pv_ops_1', 0, 1,
         NULL, '${valueJson}', NULL, NULL,
         'req_ops_1', 'idem_ops_1', NULL, 'GENESIS', '${evtHash}'
       );
       UPDATE competitions SET audit_head_seq = 1, audit_head_event_id = 'evt_ops_1', audit_head_hash = '${evtHash}', updated_at = '${ts}'
       WHERE id = 'SYNTH-GL27';
       INSERT INTO prediction_versions (
         id, competition_id, participant_id, question_id, version_number,
         action_kind, value_json, previous_version_id, audit_event_id,
         created_at, created_by_actor_id, created_by_role, identity_assurance, request_id
       ) VALUES (
         'pv_ops_1', 'SYNTH-GL27', 'mike', 'sp500', 1,
         'submit', '${valueJson}', NULL, 'evt_ops_1',
         '${ts}', 'mike', 'participant', 'self_selected', 'req_ops_1'
       );
       INSERT INTO effective_predictions (
         competition_id, participant_id, question_id,
         current_version_number, current_version_id, original_version_id,
         last_audit_event_id, updated_at
       ) VALUES (
         'SYNTH-GL27', 'mike', 'sp500', 1, 'pv_ops_1', 'pv_ops_1', 'evt_ops_1', '${ts}'
       );
       INSERT INTO idempotency_records (
         competition_id, actor_id, idempotency_key, request_id, request_fingerprint,
         action_kind, participant_id, question_id,
         resulting_version_id, resulting_version_number, audit_event_id, recorded_at
       ) VALUES (
         'SYNTH-GL27', 'mike', 'idem_ops_1', 'req_ops_1', '${"a".repeat(64)}',
         'submit', 'mike', 'sp500', 'pv_ops_1', 1, 'evt_ops_1', '${ts}'
       );
       COMMIT;`,
    ]);

    const backupEnv = {
      GL_BACKUP_KEY_FILE: keyFile,
      GL_CHECKPOINT_HMAC_KEY_FILE: hmacKeyFile,
    };

    // Refuses storing backups inside repo
    const insideRepoErr = runNodeExpectFailure(
      "scripts/backup-d1.mjs",
      [
        "--source",
        "sqlite",
        "--sqlite",
        dbPath,
        "--out-dir",
        path.join(REPO_ROOT, "worker", "bad-backups"),
      ],
      backupEnv,
    );
    assert(insideRepoErr.includes("PRIVACY_VIOLATION"));

    const preMigOut = JSON.parse(
      runNode(
        "scripts/pre-migration-backup.mjs",
        ["--source", "sqlite", "--sqlite", dbPath, "--out-dir", backupDir],
        backupEnv,
      ),
    );
    assert.equal(preMigOut.preMigrationVerified, true);
    assert.equal(preMigOut.restoreVerification.verified, true);
    assert.equal(preMigOut.restoreVerification.checkpointVerified, true);
    assert.equal(preMigOut.restoreVerification.counts.historicalPredictions, 1744);
    assert.equal(preMigOut.restoreVerification.counts.predictionVersions, 1);

    // Ensure checkpoint JSONL leaks zero prediction values or emails
    // Strip 64-char hex digests (SHA-256 / HMAC) so random hex never collides with "6450".
    const checkpointText = fs.readFileSync(path.join(backupDir, "checkpoints.jsonl"), "utf8");
    const checkpointWithoutHashes = checkpointText.replace(/[0-9a-f]{64}/gi, "<hash>");
    assert(!checkpointWithoutHashes.includes("6450"));
    assert(!checkpointText.includes("@gl-synth.example"));

    // Wrong decryption key must fail restore verification
    const wrongKeyErr = runNodeExpectFailure(
      "scripts/restore-verify.mjs",
      ["--manifest", preMigOut.backup.manifestPath],
      { GL_BACKUP_KEY_FILE: wrongKeyFile, GL_CHECKPOINT_HMAC_KEY_FILE: hmacKeyFile },
    );
    assert(wrongKeyErr.includes("restore-verify error"));

    // Tampered ciphertext must fail SHA-256 check
    const cipherBytes = fs.readFileSync(preMigOut.backup.ciphertextPath);
    const tamperedPath = path.join(tmpDir, "tampered.sql.gz.enc");
    const tamperedBytes = Buffer.from(cipherBytes);
    tamperedBytes[tamperedBytes.length - 1] ^= 0xff;
    fs.writeFileSync(tamperedPath, tamperedBytes);
    const tamperedManifestPath = path.join(tmpDir, "tampered.manifest.json");
    const tamperedManifest = JSON.parse(fs.readFileSync(preMigOut.backup.manifestPath, "utf8"));
    tamperedManifest.ciphertextPath = tamperedPath;
    fs.writeFileSync(tamperedManifestPath, JSON.stringify(tamperedManifest));
    const tamperErr = runNodeExpectFailure(
      "scripts/restore-verify.mjs",
      ["--manifest", tamperedManifestPath],
      backupEnv,
    );
    assert(tamperErr.includes("BACKUP_INTEGRITY_ERROR"));

    // Health check passes now, and fails when consecutiveFailures > 0
    const healthOk = JSON.parse(
      runNode("scripts/backup-d1.mjs", [
        "--check-health",
        "--out-dir",
        backupDir,
        "--max-age-hours",
        "1",
      ]),
    );
    assert.equal(healthOk.healthy, true);

    const statusPath = path.join(backupDir, "backup-status.json");
    const brokenStatus = JSON.parse(fs.readFileSync(statusPath, "utf8"));
    brokenStatus.consecutiveFailures = 1;
    brokenStatus.lastError = "Simulated backup failure";
    fs.writeFileSync(statusPath, JSON.stringify(brokenStatus));
    const healthFail = runNodeExpectFailure("scripts/backup-d1.mjs", [
      "--check-health",
      "--out-dir",
      backupDir,
    ]);
    assert(healthFail.includes("HEALTH_CHECK_FAILED"));

    // Retention pruning keeps pre-migration snapshot even across daily prune
    const dailyOut = JSON.parse(
      runNode(
        "scripts/backup-d1.mjs",
        [
          "--source",
          "sqlite",
          "--sqlite",
          dbPath,
          "--reason",
          "daily",
          "--out-dir",
          backupDir,
          "--prune",
        ],
        backupEnv,
      ),
    );
    assert.equal(dailyOut.status, "ok");
    assert(fs.existsSync(preMigOut.backup.manifestPath), "pre-migration backup must never be pruned");

    // 5. Phase 4 production write gate: accepts Cloudflare D1 Time Travel bookmark OR optional backup manifest
    const prodTarget = { target: "production", sqlitePath: null, persistTo: null };
    assert.throws(
      () => assertProductionWriteAuthorized(new Map(), prodTarget),
      /--confirm-production/,
    );
    assert.throws(
      () => assertProductionWriteAuthorized(new Map([["confirm-production", "true"]]), prodTarget),
      /--time-travel-bookmark/,
    );
    assert.throws(
      () =>
        assertProductionWriteAuthorized(
          new Map([
            ["confirm-production", "true"],
            ["time-travel-bookmark", "not-a-valid-bookmark"],
          ]),
          prodTarget,
        ),
      /Invalid --time-travel-bookmark/,
    );
    assert.doesNotThrow(() =>
      assertProductionWriteAuthorized(
        new Map([
          ["confirm-production", "true"],
          ["time-travel-bookmark", "00000004-00000000-00005135-a8d49620154614b131abb5f182f34c2b"],
        ]),
        prodTarget,
      ),
    );
    assert.doesNotThrow(() =>
      assertProductionWriteAuthorized(
        new Map([
          ["confirm-production", "true"],
          ["backup-manifest", preMigOut.backup.manifestPath],
        ]),
        prodTarget,
      ),
    );

    // 6. D1 scoring export boundary checks (synthetic website-style predictions)
    const exportCompId = "SYNTH-EXPORT-GL27";
    runNode("scripts/import-roster.mjs", [
      "--file",
      synthFixturePath,
      "--competition",
      exportCompId,
      "--season-source",
      "GL27",
      "--sqlite",
      dbPath,
      "--apply",
      "--verify-history",
      "--ensure-competition",
    ]);


    nativeWrite(dbPath, exportCompId, "mike", "sp500", { kind: "number", value: 7525 }, "2026-12-02T18:30:00.000Z");
    nativeWrite(dbPath, exportCompId, "mike", "mlb_opening", { kind: "date", value: "2027-03-25" }, "2026-12-02T18:31:00.000Z");

    // Pre-reveal public export must fail closed; private provisional must fail inside repo
    const hiddenExportErr = runNodeExpectFailure("scripts/export-scoring-input.mjs", [
      "--competition",
      exportCompId,
      "--mode",
      "public-reveal",
      "--sqlite",
      dbPath,
      "--out",
      path.join(tmpDir, "blocked-export.json"),
    ]);
    assert(hiddenExportErr.includes("PREDICTIONS_HIDDEN"));

    const privInsideRepoErr = runNodeExpectFailure("scripts/export-scoring-input.mjs", [
      "--competition",
      exportCompId,
      "--mode",
      "private-provisional",
      "--sqlite",
      dbPath,
      "--out",
      path.join(REPO_ROOT, "worker/bad-export.json"),
    ]);
    assert(privInsideRepoErr.includes("PRIVACY_VIOLATION"));

    const privExportPath = path.join(tmpDir, "private-provisional.json");
    const privExportMeta = JSON.parse(
      runNode("scripts/export-scoring-input.mjs", [
        "--competition",
        exportCompId,
        "--mode",
        "private-provisional",
        "--sqlite",
        dbPath,
        "--out",
        privExportPath,
      ]),
    );
    assert.equal(privExportMeta.publicExportAllowed, false);
    assert.equal(privExportMeta.coverage.active_prediction_count, 2);
    const privExport = JSON.parse(fs.readFileSync(privExportPath, "utf8"));
    assert.equal(privExport.picks.mike.sp500, 7525);
    assert.equal(privExport.picks.mike.mlb_opening, "2027-03-25");
    assert.equal(privExport.picks.bob.sp500, null);

    // 10. Migration 0007 upgrade on a populated DB (including a v2 revision!) + audited operator manual entry CLI
    nativeWrite(dbPath, exportCompId, "mike", "sp500", { kind: "number", value: 7600 }, "2026-12-02T18:32:00.000Z");
    const remainingMigrations = [
      "0004_participant_invitations.sql",
      "0005_invitation_delivery.sql",
      "0006_invitation_reissue.sql",
      "0007_operator_manual_entry.sql",
    ]
      .map((name) => fs.readFileSync(path.join(WORKER_DIR, "migrations", name), "utf8"))
      .join("\n");
    execFileSync("sqlite3", ["-bail", dbPath], {
      input: `PRAGMA foreign_keys=ON;\nBEGIN IMMEDIATE;\n${remainingMigrations}\nCOMMIT;\n`,
      encoding: "utf8",
    });
    const fkErrors = execFileSync("sqlite3", [dbPath, "PRAGMA foreign_key_check;"], { encoding: "utf8" }).trim();
    assert.equal(fkErrors, "", "migration 0007 must leave zero foreign key errors");
    assert.deepEqual(
      verifyCompetitionAuditChain({ target: "sqlite", sqlitePath: dbPath }, exportCompId),
      [],
      "migration 0007 must preserve existing audit chain and predictions verbatim",
    );

    const manualFile = path.join(tmpDir, "bob-manual-picks.private.json");
    const manualPayload = {
      competitionId: exportCompId,
      participantId: "bob",
      approvedBy: "Synthetic Commissioner",
      reason: "Paper ballot entered on behalf of Bob per commissioner approval",
      evidenceRef: "approved-by:SyntheticCommissioner;source:paper-ballot-2026-12-08",
      idempotencyKey: "manual-synth-bob-v1",
      submissions: [
        { questionId: "cfp", answer: { kind: "text", value: "Synthetic State" } },
        { questionId: "super_bowl", answer: { kind: "text", value: "Arizona Cardinals" } },
        { questionId: "sp500", answer: { kind: "number", value: 5555 } },
        { questionId: "mag7", answer: { kind: "ranking", order: ["AAPL", "AMZN", "GOOG", "META", "MSFT", "NVDA", "TSLA"] } },
        { questionId: "mlb_opening", answer: { kind: "date", value: "2027-04-01" } },
        { questionId: "scotus", answer: { kind: "text", value: "No" } },
      ],
    };
    fs.writeFileSync(manualFile, JSON.stringify(manualPayload, null, 2), { mode: 0o600 });

    // Reject file inside repo
    const badManualInRepo = path.join(REPO_ROOT, "worker/bad-manual.json");
    const inRepoErr = runNodeExpectFailure("scripts/submit-manual-picks.mjs", [
      "--file", badManualInRepo, "--actor", "jack", "--sqlite", dbPath,
    ]);
    assert(inRepoErr.includes("PRIVACY_VIOLATION"));

    // Reject self-entry and non-admin actor
    const selfErr = runNodeExpectFailure("scripts/submit-manual-picks.mjs", [
      "--file", manualFile, "--actor", "bob", "--sqlite", dbPath,
    ]);
    assert(selfErr.includes("UNAUTHORIZED"));
    const nonAdminErr = runNodeExpectFailure("scripts/submit-manual-picks.mjs", [
      "--file", manualFile, "--actor", "mike", "--sqlite", dbPath,
    ]);
    assert(nonAdminErr.includes("UNAUTHORIZED"));

    // Dry-run succeeds without writing and never leaks pick values
    const manualDryRaw = runNode("scripts/submit-manual-picks.mjs", [
      "--file", manualFile, "--actor", "jack", "--sqlite", dbPath,
    ]);
    assert(!manualDryRaw.includes("Synthetic State") && !manualDryRaw.includes("5555"));
    const manualDry = JSON.parse(manualDryRaw);
    assert.equal(manualDry.mode, "dry-run");
    assert.equal(manualDry.record.questionCount, 6);

    // Move competition to locked (post-cutoff) and apply manual entry
    execFileSync("sqlite3", [
      dbPath,
      `UPDATE competitions SET lifecycle_state = 'locked' WHERE id = '${exportCompId}';`,
    ]);
    const manualApplied = JSON.parse(
      runNode("scripts/submit-manual-picks.mjs", [
        "--file", manualFile, "--actor", "jack", "--sqlite", dbPath, "--apply",
      ]),
    );
    assert.equal(manualApplied.mode, "applied");
    assert.equal(manualApplied.verified.auditChainValid, true);
    assert.equal(manualApplied.verified.participantEffectiveCount, 6);

    // Idempotent replay succeeds cleanly without duplicating
    const manualReplay = JSON.parse(
      runNode("scripts/submit-manual-picks.mjs", [
        "--file", manualFile, "--actor", "jack", "--sqlite", dbPath, "--apply",
      ]),
    );
    assert.equal(manualReplay.mode, "replayed");

    // Reject overwriting existing prediction with a new idempotency key
    const manualDupErr = runNodeExpectFailure("scripts/submit-manual-picks.mjs", [
      "--file", manualFile, "--actor", "jack", "--idempotency-key", "manual-synth-bob-v2", "--sqlite", dbPath, "--apply",
    ]);
    assert(manualDupErr.includes("EXISTING_PREDICTION"));

    // Verify private-provisional export includes Bob's manually entered picks verbatim
    const privExportAfterPath = path.join(tmpDir, "private-provisional-after-manual.json");
    runNode("scripts/export-scoring-input.mjs", [
      "--competition", exportCompId, "--mode", "private-provisional", "--sqlite", dbPath, "--out", privExportAfterPath,
    ]);
    const privExportAfter = JSON.parse(fs.readFileSync(privExportAfterPath, "utf8"));
    assert.equal(privExportAfter.picks.bob.cfp, "Synthetic State");
    assert.equal(privExportAfter.picks.bob.sp500, 5555);
    assert.equal(privExportAfter.picks.bob.mag7, "AAPL,AMZN,GOOG,META,MSFT,NVDA,TSLA");
    assert.equal(privExportAfter.picks.bob.mlb_opening, "2027-04-01");
    assert.equal(privExportAfter.picks.mike.sp500, 7600);

    // 11. Migration 0008 (issue #63) on the populated DB: self_selected, verified_operator and
    // historical rows survive verbatim; the chain then continues with invitation_link writes.
    const rebuiltTables = ["audit_events", "prediction_versions", "effective_predictions", "idempotency_records", "competitions"];
    const snapshot0008 = () =>
      Object.fromEntries(
        rebuiltTables.map((table) => {
          const cols = sqliteJson(dbPath, `SELECT name FROM pragma_table_info('${table}') ORDER BY cid;`).map((c) => c.name);
          const select = cols.map((c) => `${c}, typeof(${c}) AS ${c}__type`).join(", ");
          return [table, sqliteJson(dbPath, `SELECT ${select} FROM ${table} ORDER BY ${cols.slice(0, 3).join(", ")};`)];
        }),
      );
    const schema0008 = () =>
      sqliteJson(dbPath, "SELECT type, name, tbl_name FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name;");
    const levelsBefore = sqliteJson(dbPath, "SELECT identity_assurance AS level, count(*) AS n FROM audit_events GROUP BY 1 ORDER BY 1;");
    assert(levelsBefore.some((r) => r.level === "self_selected"), "fixture must hold pre-0008 self_selected rows");
    assert(levelsBefore.some((r) => r.level === "verified_operator"), "fixture must hold operator rows");
    const rowsBefore0008 = snapshot0008();
    const schemaBefore0008 = schema0008();
    execFileSync("sqlite3", ["-bail", dbPath], {
      input: `PRAGMA foreign_keys=ON;\nBEGIN IMMEDIATE;\n${fs.readFileSync(path.join(WORKER_DIR, "migrations", "0008_invitation_link_assurance.sql"), "utf8")}\nCOMMIT;\n`,
      encoding: "utf8",
    });
    assert.deepEqual(snapshot0008(), rowsBefore0008, "migration 0008 must copy every row byte-for-byte");
    assert.deepEqual(schema0008(), schemaBefore0008, "migration 0008 must recreate the same tables, indexes and triggers");
    assert.equal(execFileSync("sqlite3", [dbPath, "PRAGMA foreign_key_check;"], { encoding: "utf8" }).trim(), "");
    assert.equal(execFileSync("sqlite3", [dbPath, "PRAGMA integrity_check;"], { encoding: "utf8" }).trim(), "ok");
    for (const comp of sqliteJson(dbPath, "SELECT id FROM competitions ORDER BY id;")) {
      assert.deepEqual(
        verifyCompetitionAuditChain({ target: "sqlite", sqlitePath: dbPath }, comp.id),
        [],
        `migration 0008 must leave the ${comp.id} audit chain verifiable`,
      );
    }
    execFileSync("sqlite3", [dbPath, `UPDATE competitions SET lifecycle_state = 'open' WHERE id = '${exportCompId}';`]);
    nativeWrite(dbPath, exportCompId, "mike", "sp500", { kind: "number", value: 7700 }, "2026-12-02T18:40:00.000Z", {
      assurance: "invitation_link",
    });
    nativeWrite(dbPath, exportCompId, "bob", "sp500", { kind: "number", value: 5600 }, "2026-12-02T18:41:00.000Z", {
      assurance: "invitation_link",
    });
    assert.deepEqual(
      verifyCompetitionAuditChain({ target: "sqlite", sqlitePath: dbPath }, exportCompId),
      [],
      "one chain must span self_selected, verified_operator and invitation_link writes",
    );
    assert.deepEqual(
      sqliteJson(
        dbPath,
        `SELECT pv.identity_assurance AS level FROM prediction_versions pv WHERE pv.competition_id = '${exportCompId}'
         AND pv.participant_id = 'mike' AND pv.question_id = 'sp500' ORDER BY pv.version_number;`,
      ).map((r) => r.level).slice(-2),
      ["self_selected", "invitation_link"],
    );
    // A Worker released before 0008 (rollback target) can still write self_selected after it.
    nativeWrite(dbPath, exportCompId, "mike", "sp500", { kind: "number", value: 7800 }, "2026-12-02T18:42:00.000Z");
    assert.deepEqual(verifyCompetitionAuditChain({ target: "sqlite", sqlitePath: dbPath }, exportCompId), []);
    // The trigger still refuses the new level for operator actors.
    assert.throws(() =>
      execFileSync("sqlite3", ["-bail", dbPath], {
        encoding: "utf8",
        stdio: "pipe",
        input: `INSERT INTO audit_events (id, schema_version, competition_id, sequence_number, action_type, actor_id, actor_role,
  identity_assurance, server_timestamp, request_id, previous_event_id, previous_event_hash, event_hash)
SELECT 'evt_admin_link', 1, id, audit_head_seq + 1, 'competition.lifecycle_changed', 'jack', 'admin', 'invitation_link',
  '2026-12-02T18:43:00.000Z', 'req_admin_link', audit_head_event_id, audit_head_hash, '${"d".repeat(64)}'
FROM competitions WHERE id = '${exportCompId}';`,
      }),
    /INVALID_IDENTITY_ASSURANCE/);
    const linkExportPath = path.join(tmpDir, "private-provisional-after-0008.json");
    runNode("scripts/export-scoring-input.mjs", [
      "--competition", exportCompId, "--mode", "private-provisional", "--sqlite", dbPath, "--out", linkExportPath,
    ]);
    const linkExport = JSON.parse(fs.readFileSync(linkExportPath, "utf8"));
    assert.equal(linkExport.picks.mike.sp500, 7800);
    assert.equal(linkExport.picks.bob.sp500, 5600);

    process.stdout.write(
      JSON.stringify({
        ok: true,
        checks: [
          "sqlite_batch_atomic_on_mid_failure",
          "lifecycle_transitions_validated_and_guarded",
          "recovery_diff_lists_later_records_without_values",
          "historical_migration_and_reconciliation",
          "historical_immutability_triggers",
          "roster_import_idempotency_and_email_updates",
          "email_conflict_and_staging_privacy_guard",
          "explicit_email_consent_required",
          "encrypted_backup_hmac_checkpoint_and_restore_verify",
          "tamper_and_wrong_key_detection",
          "health_check_and_retention_pruning",
          "production_time_travel_and_manifest_gate",
          "d1_scoring_export_boundary",
          "migration_0007_and_operator_manual_entry_cli",
          "migration_0008_invitation_link_assurance",
        ],
      }) + "\n",
    );
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
}

main();
