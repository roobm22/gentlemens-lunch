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
import { verifyCompetitionAuditChain } from "./_audit-chain.mjs";

function sha256Hex(strOrBuf) {
  return crypto.createHash("sha256").update(strOrBuf).digest("hex");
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
      chainErrors.push(...verifyCompetitionAuditChain(sqliteTarget, c.id, headByComp.get(c.id)));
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
