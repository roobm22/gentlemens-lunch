#!/usr/bin/env node
// Optional manual operator utility for verifying/decrypting ad-hoc encrypted D1 backups
// created by backup-d1.mjs. Not required for automated Phase 4 operations.
import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";
import {
  BACKUP_AAD,
  BACKUP_MAGIC,
  canonicalJson,
  loadSymmetricKey,
  parseCliArgs,
  querySqlRows,
} from "./_db-cli.mjs";

function sha256Hex(strOrBuf) {
  return crypto.createHash("sha256").update(strOrBuf).digest("hex");
}

function computeAuditEventHash(row) {
  const payload = {
    domain: "gentlemens-lunch.audit-event.v1",
    schemaVersion: row.schema_version,
    id: row.id,
    competitionId: row.competition_id,
    sequenceNumber: row.sequence_number,
    actionType: row.action_type,
    actorId: row.actor_id,
    actorRole: row.actor_role,
    participantId: row.participant_id,
    questionId: row.question_id,
    serverTimestamp: row.server_timestamp,
    previousVersionId: row.previous_version_id,
    newVersionId: row.new_version_id,
    previousVersionNumber: row.previous_version_number,
    newVersionNumber: row.new_version_number,
    beforeValueJson: row.before_value_json,
    afterValueJson: row.after_value_json,
    reason: row.reason,
    evidenceRef: row.evidence_ref,
    requestId: row.request_id,
    idempotencyKey: row.idempotency_key,
    previousEventId: row.previous_event_id,
    previousEventHash: row.previous_event_hash,
  };
  if (row.identity_assurance && row.identity_assurance !== "legacy_unclassified") {
    payload.identityAssurance = row.identity_assurance;
  }
  return sha256Hex(canonicalJson(payload));
}

function verifyRestoredAuditChain(sqliteTarget, competitionId, externalHead) {
  const errors = [];
  const comp = querySqlRows(
    sqliteTarget,
    `SELECT id, audit_head_seq, audit_head_event_id, audit_head_hash FROM competitions WHERE id = '${competitionId.replace(/'/g, "''")}';`,
  )[0];
  if (!comp) {
    return [`Competition '${competitionId}' missing in restored DB.`];
  }

  const events = querySqlRows(
    sqliteTarget,
    `SELECT * FROM audit_events WHERE competition_id = '${competitionId.replace(/'/g, "''")}' ORDER BY sequence_number ASC;`,
  );
  const versions = querySqlRows(
    sqliteTarget,
    `SELECT * FROM prediction_versions WHERE competition_id = '${competitionId.replace(/'/g, "''")}' ORDER BY version_number ASC;`,
  );
  const effective = querySqlRows(
    sqliteTarget,
    `SELECT * FROM effective_predictions WHERE competition_id = '${competitionId.replace(/'/g, "''")}';`,
  );

  const versionsById = new Map(versions.map((v) => [v.id, v]));
  const matchedVersionIds = new Set();
  const replayed = new Map();
  let predEventCount = 0;

  let expectedSeq = 1;
  let expectedPrevId = null;
  let expectedPrevHash = "GENESIS";

  for (const row of events) {
    if (row.schema_version !== 1) errors.push(`Unsupported schema_version at seq ${row.sequence_number}`);
    if (row.sequence_number !== expectedSeq) errors.push(`Sequence gap at '${row.id}'`);
    if (row.previous_event_id !== expectedPrevId) errors.push(`Prev event ID mismatch at seq ${row.sequence_number}`);
    if (row.previous_event_hash !== expectedPrevHash) errors.push(`Prev hash mismatch at seq ${row.sequence_number}`);
    if (computeAuditEventHash(row) !== row.event_hash) errors.push(`Event hash mismatch at seq ${row.sequence_number}`);

    if (String(row.action_type).startsWith("prediction.")) {
      predEventCount += 1;
      const pv = versionsById.get(row.new_version_id);
      if (!pv) {
        errors.push(`Missing prediction_versions row '${row.new_version_id}'`);
      } else {
        matchedVersionIds.add(pv.id);
        if (
          pv.audit_event_id !== row.id ||
          pv.value_json !== row.after_value_json ||
          pv.identity_assurance !== row.identity_assurance
        ) {
          errors.push(`prediction_versions '${pv.id}' diverges from audit_events '${row.id}'`);
        }
      }
      const key = `${row.participant_id}:${row.question_id}`;
      const existing = replayed.get(key);
      if (!existing) {
        replayed.set(key, {
          currentVersionNumber: row.new_version_number,
          currentVersionId: row.new_version_id,
          originalVersionId: row.new_version_id,
          lastAuditEventId: row.id,
        });
      } else {
        existing.currentVersionNumber = row.new_version_number;
        existing.currentVersionId = row.new_version_id;
        existing.lastAuditEventId = row.id;
      }
    }

    expectedSeq = row.sequence_number + 1;
    expectedPrevId = row.id;
    expectedPrevHash = row.event_hash;
  }

  if (versions.length !== predEventCount || matchedVersionIds.size !== versions.length) {
    errors.push(`prediction_versions count mismatch in '${competitionId}'`);
  }

  const last = events[events.length - 1];
  const expHeadSeq = last ? last.sequence_number : 0;
  const expHeadId = last ? last.id : null;
  const expHeadHash = last ? last.event_hash : "GENESIS";
  if (
    comp.audit_head_seq !== expHeadSeq ||
    comp.audit_head_event_id !== expHeadId ||
    comp.audit_head_hash !== expHeadHash
  ) {
    errors.push(`Competition audit head mismatch in '${competitionId}'`);
  }

  if (effective.length !== replayed.size) {
    errors.push(`Effective predictions count mismatch in '${competitionId}'`);
  }
  for (const eff of effective) {
    const rep = replayed.get(`${eff.participant_id}:${eff.question_id}`);
    if (
      !rep ||
      eff.current_version_number !== rep.currentVersionNumber ||
      eff.current_version_id !== rep.currentVersionId ||
      eff.original_version_id !== rep.originalVersionId ||
      eff.last_audit_event_id !== rep.lastAuditEventId
    ) {
      errors.push(`Effective prediction divergence for '${eff.participant_id}:${eff.question_id}'`);
    }
  }

  if (externalHead) {
    if (externalHead.sequenceNumber > events.length) {
      errors.push(
        `Checkpoint truncation in '${competitionId}': external seq ${externalHead.sequenceNumber} > restored ${events.length}.`,
      );
    } else {
      const anchored = events.find((e) => e.sequence_number === externalHead.sequenceNumber);
      if (!anchored || anchored.event_hash !== externalHead.eventHash) {
        errors.push(`External checkpoint mismatch for '${competitionId}' at seq ${externalHead.sequenceNumber}.`);
      }
    }
  }

  return errors;
}

function verifyCheckpointLedger(checkpointFile, backupId) {
  const lines = fs
    .readFileSync(checkpointFile, "utf8")
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);
  if (lines.length === 0) {
    throw new Error(`Checkpoint file '${checkpointFile}' is empty.`);
  }

  let hmacKey = null;
  if (process.env.GL_CHECKPOINT_HMAC_KEY_FILE || process.env.GL_CHECKPOINT_HMAC_KEY) {
    hmacKey = loadSymmetricKey(
      "GL_CHECKPOINT_HMAC_KEY_FILE",
      "GL_CHECKPOINT_HMAC_KEY",
      "checkpoint HMAC key",
    );
  }

  let expectedSeq = 1;
  let expectedPrevHash = "GENESIS";
  let matchedRecord = null;
  for (const line of lines) {
    const rec = JSON.parse(line);
    if (rec.checkpointSeq !== expectedSeq || rec.previousChainHash !== expectedPrevHash) {
      throw new Error(`Checkpoint ledger chain discontinuity at seq ${rec.checkpointSeq}.`);
    }
    const { chainHash, hmacSha256, ...core } = rec;
    if (sha256Hex(canonicalJson(core)) !== chainHash) {
      throw new Error(`Checkpoint chainHash mismatch at seq ${rec.checkpointSeq}.`);
    }
    if (hmacKey) {
      const expectedHmac = crypto.createHmac("sha256", hmacKey).update(chainHash).digest("hex");
      if (expectedHmac !== hmacSha256) {
        throw new Error(`Checkpoint HMAC signature mismatch at seq ${rec.checkpointSeq}.`);
      }
    }
    if (rec.backupId === backupId) {
      matchedRecord = rec;
    }
    expectedSeq += 1;
    expectedPrevHash = chainHash;
  }

  return { totalEntries: lines.length, matchedRecord: matchedRecord ?? JSON.parse(lines[lines.length - 1]) };
}

function main() {
  const { flags } = parseCliArgs(process.argv.slice(2));
  const rawManifest = flags.get("manifest");
  if (!rawManifest) {
    throw new Error("Missing required --manifest <path>.");
  }

  const absManifest = path.resolve(rawManifest);
  const manifest = JSON.parse(fs.readFileSync(absManifest, "utf8"));
  const cipherPath = path.isAbsolute(manifest.ciphertextPath)
    ? manifest.ciphertextPath
    : path.resolve(path.dirname(absManifest), manifest.ciphertextPath);

  const archiveBuf = fs.readFileSync(cipherPath);
  const actualCipherSha = sha256Hex(archiveBuf);
  if (actualCipherSha !== manifest.ciphertextSha256) {
    throw new Error("BACKUP_INTEGRITY_ERROR: encrypted archive SHA-256 mismatch.");
  }

  if (archiveBuf.length < BACKUP_MAGIC.length + 12 + 16) {
    throw new Error("BACKUP_INTEGRITY_ERROR: encrypted archive truncated.");
  }
  const magic = archiveBuf.subarray(0, BACKUP_MAGIC.length);
  if (!magic.equals(BACKUP_MAGIC)) {
    throw new Error("BACKUP_INTEGRITY_ERROR: unrecognized encrypted archive header.");
  }

  const key = loadSymmetricKey(
    "GL_BACKUP_KEY_FILE",
    "GL_BACKUP_KEY",
    "backup decryption key",
  );
  const iv = archiveBuf.subarray(BACKUP_MAGIC.length, BACKUP_MAGIC.length + 12);
  const authTag = archiveBuf.subarray(BACKUP_MAGIC.length + 12, BACKUP_MAGIC.length + 28);
  const ciphertext = archiveBuf.subarray(BACKUP_MAGIC.length + 28);

  const decipher = crypto.createDecipheriv("aes-256-gcm", key, iv);
  decipher.setAAD(BACKUP_AAD);
  decipher.setAuthTag(authTag);
  const gzipped = Buffer.concat([decipher.update(ciphertext), decipher.final()]);
  const plaintextSqlBuf = zlib.gunzipSync(gzipped);
  const actualPlainSha = sha256Hex(plaintextSqlBuf);
  if (actualPlainSha !== manifest.plaintextSha256) {
    throw new Error("BACKUP_INTEGRITY_ERROR: decrypted SQL SHA-256 mismatch.");
  }

  const checkpointPathRaw =
    flags.get("checkpoint-file") ??
    (manifest.checkpoint?.checkpointFile
      ? path.resolve(path.dirname(absManifest), manifest.checkpoint.checkpointFile)
      : null);
  const checkpointSummary =
    checkpointPathRaw && fs.existsSync(checkpointPathRaw)
      ? verifyCheckpointLedger(path.resolve(checkpointPathRaw), manifest.backupId)
      : null;

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "gl-restore-"), { mode: 0o700 });
  const keepPath = flags.get("keep-restored-db") ? path.resolve(flags.get("keep-restored-db")) : null;
  const restoredDbPath = keepPath ?? path.join(tmpDir, "restored.sqlite");

  try {
    if (fs.existsSync(restoredDbPath)) {
      fs.unlinkSync(restoredDbPath);
    }
    execFileSync("sqlite3", [restoredDbPath], {
      input: plaintextSqlBuf.toString("utf8"),
      encoding: "utf8",
      maxBuffer: 64 * 1024 * 1024,
    });

    const sqliteTarget = { target: "sqlite", sqlitePath: restoredDbPath, persistTo: null };
    const schemaObjects = querySqlRows(
      sqliteTarget,
      `SELECT type, COUNT(*) AS total FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' AND name NOT LIKE '_cf_%' GROUP BY type;`,
    );
    const tables = new Set(
      querySqlRows(
        sqliteTarget,
        `SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '_cf_%';`,
      ).map((r) => r.name),
    );
    const migrations = tables.has("d1_migrations")
      ? querySqlRows(sqliteTarget, `SELECT name FROM d1_migrations ORDER BY id ASC;`).map(
          (r) => r.name,
        )
      : [];

    const foundationTables = [
      "competitions",
      "participants",
      "questions",
      "prediction_versions",
      "audit_events",
      "effective_predictions",
      "idempotency_records",
    ];
    const phase3Tables = [
      "users",
      "historical_predictions",
      "historical_results",
      "historical_standings",
      "historical_champions",
      "answer_aliases",
    ];
    const hasPhase3 =
      migrations.includes("0002_simplified_competition_backend.sql") || tables.has("users");
    const requiredTables = hasPhase3 ? [...foundationTables, ...phase3Tables] : foundationTables;
    for (const reqTable of requiredTables) {
      if (!tables.has(reqTable)) {
        throw new Error(`RESTORE_SCHEMA_ERROR: missing required table '${reqTable}'.`);
      }
    }

    const headByComp = new Map();
    if (checkpointSummary?.matchedRecord?.competitionHeads) {
      for (const h of checkpointSummary.matchedRecord.competitionHeads) {
        headByComp.set(h.competitionId, h);
      }
    }

    const competitions = querySqlRows(sqliteTarget, `SELECT id FROM competitions ORDER BY id ASC;`);
    const chainErrors = [];
    for (const c of competitions) {
      chainErrors.push(...verifyRestoredAuditChain(sqliteTarget, c.id, headByComp.get(c.id)));
    }
    for (const [cid, cpHead] of headByComp.entries()) {
      if (!competitions.some((c) => c.id === cid)) {
        chainErrors.push(`Competition '${cid}' from checkpoint seq ${cpHead.sequenceNumber} missing in restored DB.`);
      }
    }

    if (chainErrors.length > 0) {
      throw new Error(`RESTORE_AUDIT_ERROR: ${chainErrors.join("; ")}`);
    }

    const counts = {
      users: hasPhase3
        ? (querySqlRows(sqliteTarget, `SELECT COUNT(*) AS c FROM users;`)[0]?.c ?? 0)
        : 0,
      competitions: competitions.length,
      predictionVersions:
        querySqlRows(sqliteTarget, `SELECT COUNT(*) AS c FROM prediction_versions;`)[0]?.c ?? 0,
      effectivePredictions:
        querySqlRows(sqliteTarget, `SELECT COUNT(*) AS c FROM effective_predictions;`)[0]?.c ?? 0,
      auditEvents: querySqlRows(sqliteTarget, `SELECT COUNT(*) AS c FROM audit_events;`)[0]?.c ?? 0,
      historicalPredictions: hasPhase3
        ? (querySqlRows(sqliteTarget, `SELECT COUNT(*) AS c FROM historical_predictions;`)[0]?.c ??
          0)
        : 0,
    };

    process.stdout.write(
      `${JSON.stringify(
        {
          verified: true,
          backupId: manifest.backupId,
          migrations,
          schemaSummary: schemaObjects,
          counts,
          checkpointVerified: Boolean(checkpointSummary),
          restoredDbPath: keepPath ?? "(ephemeral-cleaned-up)",
        },
        null,
        2,
      )}\n`,
    );
  } finally {
    try {
      if (!keepPath && fs.existsSync(restoredDbPath)) {
        fs.unlinkSync(restoredDbPath);
      }
      fs.rmdirSync(tmpDir);
    } catch {
      // Ignore temp dir cleanup errors
    }
  }
}

try {
  main();
} catch (err) {
  const message = err instanceof Error ? err.message : String(err);
  process.stderr.write(`restore-verify error: ${message}\n`);
  process.exit(1);
}
