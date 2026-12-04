#!/usr/bin/env node
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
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

// Writes one prediction the way the website does (participant actor, self_selected, no reason).
// With { orphan: true } it records only the audit event and head, as a partially applied write
// would leave them (no prediction version, no effective pointer).
function nativeWrite(dbPath, comp, pid, qid, value, ts, { orphan = false } = {}) {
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
      identityAssurance: "self_selected",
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
  ${q(ts)}, ${q(pid)}, 'participant', 'self_selected', ${q(req)});
${effectiveSql}`;
  execFileSync("sqlite3", ["-bail", dbPath], {
    encoding: "utf8",
    input: `PRAGMA foreign_keys=ON;
BEGIN IMMEDIATE;
INSERT INTO audit_events (id, schema_version, competition_id, sequence_number, action_type, actor_id, actor_role,
  identity_assurance, participant_id, question_id, server_timestamp, previous_version_id, new_version_id,
  previous_version_number, new_version_number, before_value_json, after_value_json, reason, evidence_ref,
  request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash)
VALUES (${q(evt)}, 1, ${q(comp)}, ${seq}, ${q(actionType)}, ${q(pid)}, 'participant', 'self_selected', ${q(pid)}, ${q(qid)},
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
    const checkpointText = fs.readFileSync(path.join(backupDir, "checkpoints.jsonl"), "utf8");
    assert(!checkpointText.includes("6450"));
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

    // 6. Google Forms CSV cutover importer & D1 scoring export boundary checks
    const csvCompId = "SYNTH-CSV-GL27";
    runNode("scripts/import-roster.mjs", [
      "--file",
      synthFixturePath,
      "--competition",
      csvCompId,
      "--season-source",
      "GL27",
      "--sqlite",
      dbPath,
      "--apply",
      "--verify-history",
      "--ensure-competition",
    ]);

    const formMap = JSON.parse(
      fs.readFileSync(path.join(REPO_ROOT, "forms/GL27/form_map.json"), "utf8"),
    );
    const csvHeaders = ["Timestamp"];
    for (const [title, mapping] of Object.entries(formMap)) {
      if (typeof mapping === "string") {
        csvHeaders.push(title);
      } else if (mapping && typeof mapping === "object" && Array.isArray(mapping.grid_rows)) {
        for (const r of mapping.grid_rows) {
          csvHeaders.push(`${title} [${r}]`);
        }
      }
    }
    const csvEscape = (v) => {
      const s = String(v ?? "");
      return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const buildCsvRow = (tsStr, playerName, sp500Val, overrides = {}) => {
      const vals = [tsStr];
      const byQid = {
        _player: playerName,
        cfp: "Ohio State",
        super_bowl: "Buffalo Bills",
        sb_coin_flip: "Heads",
        march_madness: "Duke",
        masters: "Scottie Scheffler",
        ucl: "Real Madrid",
        stanley_cup: "Colorado Avalanche",
        nba: "Oklahoma City Thunder",
        wimbledon: "Carlos Alcaraz",
        ryder_cup: "Europe",
        world_series: "Los Angeles Dodgers",
        sp500: sp500Val,
        gold: "$3,750",
        oil: "79.50",
        bitcoin: "$95,000",
        aapl: "$365.25",
        spcx: "$145",
        ant: "$120.50",
        nvda: "$165",
        fed_rate: "3.75%",
        mlb_opening: "3/25/2027",
        scotus: "No",
        ...overrides,
      };
      const mag7Order = ["AAPL", "NVDA", "MSFT", "GOOG", "AMZN", "TSLA", "META"];
      for (const [, mapping] of Object.entries(formMap)) {
        if (typeof mapping === "string") {
          vals.push(byQid[mapping]);
        } else if (mapping && typeof mapping.grid_rows === "object") {
          for (let i = 0; i < mapping.grid_rows.length; i += 1) {
            vals.push(mag7Order[i]);
          }
        }
      }
      return vals.map(csvEscape).join(",");
    };

    const csvPath = path.join(tmpDir, "forms-responses.csv");
    fs.writeFileSync(
      csvPath,
      [
        csvHeaders.map(csvEscape).join(","),
        buildCsvRow("11/28/2026 14:00:00", "Mike", "7,400"),
        buildCsvRow("12/08/2026 23:59:59", "Mike", "7,525"),
        buildCsvRow("12/09/2026 00:00:00", "Bob", "7,100"),
      ].join("\n"),
      { mode: 0o600 },
    );

    const directCsvPath = path.join(tmpDir, "direct-forms-responses.csv");
    fs.writeFileSync(directCsvPath, [
      csvHeaders.map(csvEscape).join(","),
      buildCsvRow("2026/12/03 12:00:00 am GMT+5:30", "Mike", "7,525"),
      buildCsvRow("2026/12/02 11:59:59 pm GMT+5:30", "Mike", "7,400"),
    ].join("\n"), { mode: 0o600 });
    const directImport = JSON.parse(runNode("scripts/import-google-forms-csv.mjs", [
      "--csv", directCsvPath,
      "--competition", csvCompId,
      "--form-map", path.join(REPO_ROOT, "forms/GL27/form_map.json"),
      "--sqlite", dbPath,
    ]));
    assert.equal(directImport.duplicateRowsCollapsed, 1);
    assert.equal(directImport.participants[0].acceptedTimestamp, "2026-12-02T18:30:00.000Z");

    const insideRepoCsvErr = runNodeExpectFailure("scripts/import-google-forms-csv.mjs", [
      "--csv",
      path.join(REPO_ROOT, "forms/GL27/form_map.json"),
      "--competition",
      csvCompId,
      "--sqlite",
      dbPath,
    ]);
    assert(insideRepoCsvErr.includes("PRIVACY_VIOLATION"));

    const csvImportStdout = runNode("scripts/import-google-forms-csv.mjs", [
      "--csv",
      csvPath,
      "--competition",
      csvCompId,
      "--form-map",
      path.join(REPO_ROOT, "forms/GL27/form_map.json"),
      "--sqlite",
      dbPath,
      "--apply",
      "--operator",
      "ops-test",
    ]);
    assert(!csvImportStdout.includes("7525"), "CSV importer stdout must never leak picks");
    const csvImport1 = JSON.parse(csvImportStdout);
    assert.equal(csvImport1.acceptedParticipantsCount, 1);
    assert.equal(csvImport1.duplicateRowsCollapsed, 1);
    assert.equal(csvImport1.skippedPostCutoffCount, 1);
    assert.equal(csvImport1.mutationsPlanned, 23);

    const csvImport2 = JSON.parse(
      runNode("scripts/import-google-forms-csv.mjs", [
        "--csv",
        csvPath,
        "--competition",
        csvCompId,
        "--form-map",
        path.join(REPO_ROOT, "forms/GL27/form_map.json"),
        "--sqlite",
        dbPath,
        "--apply",
        "--operator",
        "ops-test",
      ]),
    );
    assert.equal(csvImport2.mutationsPlanned, 0);
    assert.equal(csvImport2.unchangedSkipped, 23);

    // Pre-reveal public export must fail closed; private provisional must fail inside repo
    const hiddenExportErr = runNodeExpectFailure("scripts/export-scoring-input.mjs", [
      "--competition",
      csvCompId,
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
      csvCompId,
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
        csvCompId,
        "--mode",
        "private-provisional",
        "--sqlite",
        dbPath,
        "--out",
        privExportPath,
      ]),
    );
    assert.equal(privExportMeta.publicExportAllowed, false);
    assert.equal(privExportMeta.coverage.active_prediction_count, 23);
    const privExport = JSON.parse(fs.readFileSync(privExportPath, "utf8"));
    assert.equal(privExport.picks.mike.sp500, 7525);
    assert.equal(privExport.picks.mike.mlb_opening, "2027-03-25");
    assert.equal(privExport.picks.bob.sp500, null);

    // 7. Forms import never overrides website predictions, keeps provenance, and refuses unclear input
    const formMapPath = path.join(REPO_ROOT, "forms/GL27/form_map.json");
    const writeCsv = (name, rows) => {
      const file = path.join(tmpDir, name);
      fs.writeFileSync(file, [csvHeaders.map(csvEscape).join(","), ...rows].join("\n"), { mode: 0o600 });
      return file;
    };
    const importArgs = (csv, comp, extra) => [
      "--csv", csv, "--competition", comp, "--form-map", formMapPath, "--sqlite", dbPath, ...extra,
    ];
    const applyArgs = ["--apply", "--operator", "ops-test"];
    const versionCount = (comp, where = "1=1") =>
      sqliteJson(dbPath, `SELECT count(*) AS n FROM prediction_versions WHERE competition_id = '${comp}' AND ${where};`)[0].n;
    const auditHead = (comp) =>
      sqliteJson(dbPath, `SELECT audit_head_seq AS seq, audit_head_hash AS hash FROM competitions WHERE id = '${comp}';`)[0];
    const ensureComp = (comp) =>
      runNode("scripts/import-roster.mjs", [
        "--file", synthFixturePath, "--competition", comp, "--season-source", "GL27",
        "--sqlite", dbPath, "--apply", "--verify-history", "--ensure-competition",
      ]);

    const safeComp = "SYNTH-CSV-SAFE";
    ensureComp(safeComp);
    nativeWrite(dbPath, safeComp, "mike", "sp500", { kind: "number", value: 7777 }, "2026-12-01T15:00:00.000Z");
    nativeWrite(dbPath, safeComp, "tony", "sp500", { kind: "number", value: 7400 }, "2026-12-01T15:05:00.000Z");

    // 7a. An older Forms answer vs a website prediction: whole import refused, nothing written
    const conflictCsv = writeCsv("conflict.csv", [
      buildCsvRow("11/28/2026 14:00:00", "Mike", "7,400"),
      buildCsvRow("11/29/2026 10:00:00", "Bob", "7,100"),
      buildCsvRow("11/28/2026 15:00:00", "Tony", "7,400"),
    ]);
    const headBefore = auditHead(safeComp);
    for (const extra of [[], applyArgs]) {
      const out = runNodeExpectFailure("scripts/import-google-forms-csv.mjs", importArgs(conflictCsv, safeComp, extra));
      assert(out.includes("FORMS_IMPORT_CONFLICT"), out);
      assert(out.includes('"reason": "native_prediction_exists"'), out);
      assert(out.includes('"participantId": "mike"') && out.includes('"questionId": "sp500"'), out);
      assert(!out.includes('"participantId": "tony"'), "a matching website answer is not a conflict");
      assert(!out.includes("7777") && !out.includes("7400") && !out.includes("7100"), "conflict report must not leak picks");
    }
    assert.deepEqual(auditHead(safeComp), headBefore);
    assert.equal(versionCount(safeComp), 2, "refused import must not write any version");

    // 7b. Without the conflicting row the import applies with Forms provenance and original timestamps
    const cleanCsv = writeCsv("clean.csv", [
      buildCsvRow("11/29/2026 10:00:00", "Bob", "7,100"),
      buildCsvRow("11/28/2026 15:00:00", "Tony", "7,400"),
    ]);
    const cleanImport = JSON.parse(runNode("scripts/import-google-forms-csv.mjs", importArgs(cleanCsv, safeComp, applyArgs)));
    assert.equal(cleanImport.mutationsPlanned, 45);
    assert.equal(cleanImport.unchangedSkipped, 1); // tony/sp500 already matches the website answer
    assert.equal(cleanImport.provenance.reason, "google_forms_import");
    assert.equal(cleanImport.provenance.operator, "ops-test");
    const bobEvents = sqliteJson(
      dbPath,
      `SELECT actor_role, identity_assurance, reason, evidence_ref, server_timestamp FROM audit_events
       WHERE competition_id = '${safeComp}' AND participant_id = 'bob';`,
    );
    assert.equal(bobEvents.length, 23);
    for (const e of bobEvents) {
      assert.equal(e.identity_assurance, "historical_import");
      assert.notEqual(e.identity_assurance, "self_selected");
      assert.equal(e.reason, "google_forms_import");
      assert.equal(e.server_timestamp, "2026-11-29T15:00:00.000Z");
      assert(e.evidence_ref.startsWith("google_forms_csv;sha256="), e.evidence_ref);
      assert(e.evidence_ref.includes(";forms_submitted_at=2026-11-29T15:00:00.000Z;"), e.evidence_ref);
      assert(/;imported_at=\d{4}-\d{2}-\d{2}T[^;]+Z;operator=ops-test$/.test(e.evidence_ref), e.evidence_ref);
    }
    const bobReceipts = sqliteJson(
      dbPath,
      `SELECT DISTINCT recorded_at FROM idempotency_records WHERE competition_id = '${safeComp}' AND participant_id = 'bob';`,
    );
    assert.equal(bobReceipts.length, 1);
    assert.notEqual(bobReceipts[0].recorded_at, "2026-11-29T15:00:00.000Z", "receipt records the import time");
    assert.equal(versionCount(safeComp, "participant_id = 'tony' AND question_id = 'sp500'"), 1);
    assert.equal(versionCount(safeComp, "participant_id = 'mike'"), 1);

    // 7c. Re-running the same export is idempotent, even after a later website revision
    nativeWrite(dbPath, safeComp, "bob", "gold", { kind: "number", value: 4000 }, "2026-12-02T12:00:00.000Z");
    const versionsAfterNative = versionCount(safeComp);
    for (let i = 0; i < 2; i += 1) {
      const again = JSON.parse(runNode("scripts/import-google-forms-csv.mjs", importArgs(cleanCsv, safeComp, applyArgs)));
      assert.equal(again.mutationsPlanned, 0);
      assert.equal(again.alreadyImportedSkipped, 45);
    }
    assert.equal(versionCount(safeComp), versionsAfterNative);
    const bobGold = sqliteJson(
      dbPath,
      `SELECT pv.value_json AS v FROM effective_predictions ep JOIN prediction_versions pv ON pv.id = ep.current_version_id
       WHERE ep.competition_id = '${safeComp}' AND ep.participant_id = 'bob' AND ep.question_id = 'gold';`,
    )[0].v;
    assert.equal(bobGold, canonicalJson({ kind: "number", value: 4000 }), "website revision stays effective");

    // 7d. An older Forms response than the one already imported is a conflict, not a revision
    const olderOut = runNodeExpectFailure(
      "scripts/import-google-forms-csv.mjs",
      importArgs(writeCsv("older.csv", [buildCsvRow("11/28/2026 09:00:00", "Bob", "7,050")]), safeComp, applyArgs),
    );
    assert(olderOut.includes('"reason": "older_than_imported_forms_response"'), olderOut);
    assert.equal(versionCount(safeComp), versionsAfterNative);

    // 7e. A newer Forms response revises imported answers and keeps the earlier version
    const newerImport = JSON.parse(
      runNode(
        "scripts/import-google-forms-csv.mjs",
        importArgs(writeCsv("newer.csv", [buildCsvRow("12/03/2026 08:00:00", "Tony", "7,400", { oil: "81.25" })]), safeComp, applyArgs),
      ),
    );
    // oil is revised; the 21 other imported answers are reconfirmed at the newer Forms time;
    // sp500 matches the website answer and is left alone.
    assert.equal(newerImport.mutationsPlanned, 22);
    assert.equal(newerImport.participants[0].revisedCount, 1);
    assert.equal(newerImport.participants[0].reconfirmedCount, 21);
    assert.equal(newerImport.reconfirmedCount, 21);
    assert.equal(versionCount(safeComp, "participant_id = 'tony' AND question_id = 'oil'"), 2);
    assert.equal(versionCount(safeComp, "participant_id = 'tony' AND question_id = 'sp500'"), 1);

    // 7f. Unclear identity or chronology fails before anything is written
    const ambigComp = "SYNTH-CSV-AMBIG";
    ensureComp(ambigComp);
    execFileSync("sqlite3", [dbPath, `UPDATE participants SET display_name = 'mike' WHERE competition_id = '${ambigComp}' AND participant_id = 'bob';`]);
    const ambigOut = runNodeExpectFailure(
      "scripts/import-google-forms-csv.mjs",
      importArgs(writeCsv("ambig.csv", [buildCsvRow("11/28/2026 14:00:00", "Mike", "7,400")]), ambigComp, applyArgs),
    );
    assert(ambigOut.includes("is ambiguous (matches bob, mike)"), ambigOut);
    const sameTsOut = runNodeExpectFailure(
      "scripts/import-google-forms-csv.mjs",
      importArgs(
        writeCsv("same-ts.csv", [
          buildCsvRow("11/30/2026 10:00:00", "Jack", "7,400"),
          buildCsvRow("11/30/2026 10:00:00", "Jack", "7,500"),
        ]),
        ambigComp,
        applyArgs,
      ),
    );
    assert(sameTsOut.includes("share timestamp"), sameTsOut);
    const dstOut = runNodeExpectFailure(
      "scripts/import-google-forms-csv.mjs",
      importArgs(writeCsv("dst.csv", [buildCsvRow("11/01/2026 01:30:00", "Jack", "7,400")]), ambigComp, applyArgs),
    );
    assert(dstOut.includes("is ambiguous (repeated by a daylight-saving change)"), dstOut);
    const noOperatorOut = runNodeExpectFailure(
      "scripts/import-google-forms-csv.mjs",
      importArgs(writeCsv("no-op.csv", [buildCsvRow("11/30/2026 10:00:00", "Jack", "7,400")]), ambigComp, ["--apply"]),
    );
    assert(noOperatorOut.includes("--apply requires --operator"), noOperatorOut);
    assert.equal(versionCount(ambigComp), 0);
    const identicalDupes = JSON.parse(
      runNode(
        "scripts/import-google-forms-csv.mjs",
        importArgs(
          writeCsv("dupes.csv", [
            buildCsvRow("11/30/2026 10:00:00", "Jack", "7,400"),
            buildCsvRow("11/30/2026 10:00:00", "Jack", "7,400"),
          ]),
          ambigComp,
          [],
        ),
      ),
    );
    assert.equal(identicalDupes.duplicateRowsCollapsed, 1);

    // 7h. A stale export never becomes effective: A (Nov 29), then A again (Dec 3), then B (Dec 1)
    const staleComp = "SYNTH-CSV-STALE";
    ensureComp(staleComp);
    const effValue = (comp, pid, qid) =>
      sqliteJson(
        dbPath,
        `SELECT pv.value_json AS v FROM effective_predictions ep JOIN prediction_versions pv ON pv.id = ep.current_version_id
         WHERE ep.competition_id = '${comp}' AND ep.participant_id = '${pid}' AND ep.question_id = '${qid}';`,
      )[0]?.v;
    const exportNov29 = writeCsv("stale-nov29.csv", [buildCsvRow("11/29/2026 10:00:00", "Jack", "7,400")]);
    const exportDec03 = writeCsv("stale-dec03.csv", [buildCsvRow("12/03/2026 10:00:00", "Jack", "7,400")]);
    const exportDec01 = writeCsv("stale-dec01.csv", [buildCsvRow("12/01/2026 10:00:00", "Jack", "7,999")]);
    const firstA = JSON.parse(runNode("scripts/import-google-forms-csv.mjs", importArgs(exportNov29, staleComp, applyArgs)));
    assert.equal(firstA.mutationsPlanned, 23);
    const secondA = JSON.parse(runNode("scripts/import-google-forms-csv.mjs", importArgs(exportDec03, staleComp, applyArgs)));
    assert.equal(secondA.mutationsPlanned, 23, "a newer response with the same answers is recorded");
    assert.equal(secondA.reconfirmedCount, 23);
    assert.equal(effValue(staleComp, "jack", "sp500"), canonicalJson({ kind: "number", value: 7400 }));
    const reconfirmEvents = sqliteJson(
      dbPath,
      `SELECT action_type, before_value_json AS b, after_value_json AS a, reason, identity_assurance AS ia
       FROM audit_events WHERE competition_id = '${staleComp}' AND server_timestamp = '2026-12-03T15:00:00.000Z';`,
    );
    assert.equal(reconfirmEvents.length, 23);
    for (const e of reconfirmEvents) {
      assert.equal(e.action_type, "prediction.revised");
      assert.equal(e.b, e.a, "a reconfirmation keeps the answer");
      assert.equal(e.reason, "google_forms_import");
      assert.equal(e.ia, "historical_import");
    }
    const staleVersions = versionCount(staleComp);
    for (const csv of [exportDec03, exportNov29]) {
      const replay = JSON.parse(runNode("scripts/import-google-forms-csv.mjs", importArgs(csv, staleComp, applyArgs)));
      assert.equal(replay.mutationsPlanned, 0, "replaying an imported export writes nothing");
      assert.equal(replay.alreadyImportedSkipped, 23);
    }
    for (const extra of [[], applyArgs]) {
      const staleOut = runNodeExpectFailure("scripts/import-google-forms-csv.mjs", importArgs(exportDec01, staleComp, extra));
      assert(staleOut.includes("FORMS_IMPORT_CONFLICT"), staleOut);
      assert(staleOut.includes('"reason": "older_than_imported_forms_response"'), staleOut);
      assert(staleOut.includes('"latestImportedAt": "2026-12-03T15:00:00.000Z"'), staleOut);
      assert(!staleOut.includes("7999") && !staleOut.includes("7,999"), "conflict report must not leak picks");
    }
    assert.equal(versionCount(staleComp), staleVersions);
    assert.equal(effValue(staleComp, "jack", "sp500"), canonicalJson({ kind: "number", value: 7400 }));

    // 7i. ISO timestamps: real calendar fields, explicit offsets, and --tz (not the host zone) otherwise
    const isoImport = (name, ts, tz, extra = []) =>
      importArgs(writeCsv(name, [buildCsvRow(ts, "Jack", "7,400")]), ambigComp, extra);
    for (const hostTz of ["UTC", "America/New_York"]) {
      const env = { TZ: hostTz };
      const run = (name, ts) => JSON.parse(runNode("scripts/import-google-forms-csv.mjs", isoImport(name, ts), env));
      const fail = (name, ts) => runNodeExpectFailure("scripts/import-google-forms-csv.mjs", isoImport(name, ts), env);
      const nov31 = fail("iso-nov31.csv", "2026-11-31T10:00:00-05:00");
      assert(nov31.includes("CSV row 2, Timestamp: TIMESTAMP_INVALID"), nov31);
      const nov31Utc = fail("iso-nov31z.csv", "2026-11-31T10:00:00Z");
      assert(nov31Utc.includes("TIMESTAMP_INVALID"), nov31Utc);
      const badClock = fail("iso-2460.csv", "2026-11-30T24:00:00Z");
      assert(badClock.includes("TIMESTAMP_INVALID"), badClock);
      const fallBack = fail("iso-fallback.csv", "2026-11-01T01:30:00");
      assert(fallBack.includes("TIMESTAMP_AMBIGUOUS_DST") && fallBack.includes("is ambiguous"), fallBack);
      const springForward = fail("iso-spring.csv", "2026-03-08T02:30:00");
      assert(springForward.includes("TIMESTAMP_SKIPPED_BY_DST"), springForward);
      // 00:15 Eastern on Dec 9 is after the midnight-Eastern cutoff, whatever the host zone.
      const afterCutoff = run("iso-after-cutoff.csv", "2026-12-09T00:15:00");
      assert.equal(afterCutoff.acceptedParticipantsCount, 0, hostTz);
      assert.equal(afterCutoff.skippedPostCutoffCount, 1, hostTz);
      const beforeCutoff = run("iso-before-cutoff.csv", "2026-12-08T23:15:00");
      assert.equal(beforeCutoff.participants[0].acceptedTimestamp, "2026-12-09T04:15:00.000Z", hostTz);
      const withOffset = run("iso-offset.csv", "2026-11-30T10:00:00.25+05:30");
      assert.equal(withOffset.participants[0].acceptedTimestamp, "2026-11-30T04:30:00.250Z", hostTz);
      const zulu = run("iso-zulu.csv", "2026-11-30T10:00:00Z");
      assert.equal(zulu.participants[0].acceptedTimestamp, "2026-11-30T10:00:00.000Z", hostTz);
    }
    assert.equal(versionCount(ambigComp), 0);

    // 7j. No error or report repeats an answer or another raw CSV cell, in a dry run or an apply
    const secretCases = [
      { code: "ANSWER_NOT_A_CHOICE", secret: "Zq Secret Squad 4417", row: () => buildCsvRow("11/30/2026 10:00:00", "Jack", "7,400", { super_bowl: "Zq Secret Squad 4417" }) },
      { code: "ANSWER_NOT_A_CHOICE", secret: "Maybe-Zq-4418", row: () => buildCsvRow("11/30/2026 10:00:00", "Jack", "7,400", { scotus: "Maybe-Zq-4418" }) },
      { code: "ANSWER_INVALID_DATE", secret: "Zq-Opening-4419", row: () => buildCsvRow("11/30/2026 10:00:00", "Jack", "7,400", { mlb_opening: "Zq-Opening-4419" }) },
      { code: "ANSWER_INVALID_DATE", secret: "2/30/2027", row: () => buildCsvRow("11/30/2026 10:00:00", "Jack", "7,400", { mlb_opening: "2/30/2027" }) },
      { code: "ANSWER_NOT_A_NUMBER", secret: "Zq-Num-4420", row: () => buildCsvRow("11/30/2026 10:00:00", "Jack", "Zq-Num-4420") },
      { code: "CONTESTANT_UNKNOWN", secret: "Zq Person 4421", row: () => buildCsvRow("11/30/2026 10:00:00", "Zq Person 4421", "7,400") },
      { code: "TIMESTAMP_UNSUPPORTED", secret: "Zq-Time-4422", row: () => buildCsvRow("Zq-Time-4422", "Jack", "7,400") },
    ];
    for (const { code, secret, row } of secretCases) {
      const csv = writeCsv("secret.csv", [row()]);
      for (const extra of [[], applyArgs]) {
        const out = runNodeExpectFailure("scripts/import-google-forms-csv.mjs", importArgs(csv, ambigComp, extra));
        assert(out.includes(code), out);
        assert(out.includes("CSV row 2"), out);
        assert(!out.includes(secret), `importer output repeated a synthetic secret: ${secret}`);
      }
    }
    // A batch the database refuses is reported by its guard code, not by the failing SQL.
    const lockedComp = "SYNTH-CSV-LOCKED";
    ensureComp(lockedComp);
    execFileSync("sqlite3", [dbPath, `UPDATE competitions SET lifecycle_state = 'locked' WHERE id = '${lockedComp}';`]);
    const lockedOut = runNodeExpectFailure(
      "scripts/import-google-forms-csv.mjs",
      importArgs(writeCsv("locked.csv", [buildCsvRow("11/30/2026 10:00:00", "Jack", "7,400", { cfp: "Zq Secret College 4423" })]), lockedComp, applyArgs),
    );
    assert(lockedOut.includes("APPLY_FAILED") && lockedOut.includes("COMPETITION_NOT_OPEN"), lockedOut);
    assert(!lockedOut.includes("Zq Secret College 4423"), "a refused batch must not echo its SQL");
    assert.equal(versionCount(lockedComp), 0);
    assert.equal(versionCount(ambigComp), 0);

    // 7g. Imported and website events form one valid audit chain (hashes, provenance pairs, heads)
    const afterFormsBackup = JSON.parse(
      runNode(
        "scripts/pre-migration-backup.mjs",
        ["--source", "sqlite", "--sqlite", dbPath, "--out-dir", path.join(tmpDir, "backups-after-forms")],
        backupEnv,
      ),
    );
    assert.equal(afterFormsBackup.restoreVerification.verified, true);

    // 7k. A competition whose chain holds an orphan event (a partial earlier apply) is refused
    const orphanComp = "SYNTH-CSV-ORPHAN";
    ensureComp(orphanComp);
    nativeWrite(dbPath, orphanComp, "jack", "sp500", { kind: "number", value: 7400 }, "2026-11-29T15:00:00.000Z", { orphan: true });
    const orphanHead = auditHead(orphanComp);
    const orphanCsv = writeCsv("orphan.csv", [buildCsvRow("11/30/2026 10:00:00", "Jack", "7,400")]);
    for (const extra of [[], applyArgs]) {
      const out = runNodeExpectFailure("scripts/import-google-forms-csv.mjs", importArgs(orphanCsv, orphanComp, extra));
      assert(out.includes("AUDIT_CHAIN_INCONSISTENT"), out);
      assert(out.includes("Missing prediction_versions row"), out);
      assert(!out.includes("7400"), "chain report must not leak picks");
    }
    assert.deepEqual(auditHead(orphanComp), orphanHead);
    assert.equal(versionCount(orphanComp), 0);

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
          "google_forms_csv_cutover_import_and_scoring_export",
          "google_forms_import_native_conflicts_provenance_and_idempotency",
          "google_forms_import_stale_export_iso_timestamps_privacy_and_chain_guard",
        ],
      }) + "\n",
    );
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
}

main();
