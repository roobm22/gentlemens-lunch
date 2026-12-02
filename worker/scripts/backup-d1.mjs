#!/usr/bin/env node
// Optional manual operator utility for ad-hoc encrypted D1/SQLite snapshots.
// Phase 4 approved backup strategy uses Cloudflare D1 Time Travel (complete DB recovery)
// plus automated GitHub Actions monthly public backups and weekly standings snapshots.
// No daily schedule, Mac mini runner, private backup repo, or external witness is required.
import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";
import {
  BACKUP_AAD,
  BACKUP_MAGIC,
  WORKER_DIR,
  canonicalJson,
  isPathInsideRepo,
  loadSymmetricKey,
  nowIsoUtcMillis,
  parseCliArgs,
  querySqlRows,
  wranglerBin,
} from "./_db-cli.mjs";

const VALID_REASONS = new Set([
  "daily",
  "pre-migration",
  "pre-reveal",
  "pre-maintenance",
  "manual",
]);
const PROTECTED_REASONS = new Set(["pre-migration", "pre-reveal", "pre-maintenance"]);

function defaultBackupOutDir(source, envName) {
  const home = os.homedir();
  const scope = source === "sqlite" ? "sqlite-local" : `d1-${envName}`;
  return path.join(home, ".local", "share", "gentlemens-lunch-backups", scope);
}

function readStatusFile(statusPath) {
  if (!fs.existsSync(statusPath)) {
    return { consecutiveFailures: 0 };
  }
  try {
    return JSON.parse(fs.readFileSync(statusPath, "utf8"));
  } catch {
    return { consecutiveFailures: 0 };
  }
}

function writeStatusFile(statusPath, data) {
  fs.writeFileSync(statusPath, `${JSON.stringify(data, null, 2)}\n`, {
    encoding: "utf8",
    mode: 0o600,
  });
}

function checkBackupHealth(outDir, maxAgeHours) {
  const statusPath = path.join(outDir, "backup-status.json");
  if (!fs.existsSync(statusPath)) {
    throw new Error(`HEALTH_CHECK_FAILED: missing '${statusPath}'.`);
  }
  const status = JSON.parse(fs.readFileSync(statusPath, "utf8"));
  if ((status.consecutiveFailures ?? 0) > 0 || !status.lastSuccessAt) {
    throw new Error(
      `HEALTH_CHECK_FAILED: backup pipeline reports failure (${status.lastError ?? "unknown"}).`,
    );
  }
  const ageMs = Date.now() - Date.parse(status.lastSuccessAt);
  const ageHours = ageMs / (1000 * 60 * 60);
  if (!Number.isFinite(ageHours) || ageHours > maxAgeHours) {
    throw new Error(
      `HEALTH_CHECK_FAILED: latest successful backup is ${ageHours.toFixed(1)}h old (max ${maxAgeHours}h).`,
    );
  }
  return {
    healthy: true,
    statusPath,
    lastBackupId: status.lastBackupId,
    lastSuccessAt: status.lastSuccessAt,
    ageHours: Number(ageHours.toFixed(3)),
    maxAgeHours,
  };
}

function findLocalD1SqliteInPersistDir(persistTo) {
  const d1Dir = path.join(persistTo, "v3", "d1", "miniflare-D1DatabaseObject");
  if (!fs.existsSync(d1Dir)) {
    throw new Error(`Local D1 persist directory not found at '${d1Dir}'.`);
  }
  const files = fs
    .readdirSync(d1Dir)
    .filter((f) => f.endsWith(".sqlite") && f !== "metadata.sqlite");
  if (files.length !== 1) {
    throw new Error(`Expected 1 SQLite DB in '${d1Dir}', found ${files.length}.`);
  }
  return path.join(d1Dir, files[0]);
}

function exportSourceSql(source, envName, sqlitePath, persistTo, outSqlPath) {
  if (source === "sqlite") {
    const dumpSql = execFileSync("sqlite3", [sqlitePath, ".dump"], {
      encoding: "utf8",
      maxBuffer: 64 * 1024 * 1024,
    });
    fs.writeFileSync(outSqlPath, dumpSql, { encoding: "utf8", mode: 0o600 });
    return { timeTravel: null };
  }

  if (envName === "local" && persistTo) {
    const localSqlite = findLocalD1SqliteInPersistDir(persistTo);
    const dumpSql = execFileSync("sqlite3", [localSqlite, ".dump"], {
      encoding: "utf8",
      maxBuffer: 64 * 1024 * 1024,
    });
    fs.writeFileSync(outSqlPath, dumpSql, { encoding: "utf8", mode: 0o600 });
    return { timeTravel: null };
  }

  const bin = wranglerBin();
  const prefixArgs = bin === "npx" ? ["wrangler"] : [];
  let dbName;
  let envArgs;
  if (envName === "local") {
    dbName = "gentlemens-lunch-local-synth";
    envArgs = ["--local"];
  } else if (envName === "staging") {
    dbName = "gentlemens-lunch-staging";
    envArgs = ["--remote", "--env", "staging"];
  } else if (envName === "production") {
    dbName = "gentlemens-lunch-production";
    envArgs = ["--remote", "--env", "production"];
  } else {
    throw new Error(`Unsupported D1 env '${envName}'.`);
  }

  let timeTravel = null;
  if (envName === "staging" || envName === "production") {
    try {
      const ttOut = execFileSync(
        bin,
        [...prefixArgs, "d1", "time-travel", "info", dbName, ...envArgs, "--json"],
        {
          cwd: WORKER_DIR,
          encoding: "utf8",
          env: { ...process.env, WRANGLER_SEND_METRICS: "false" },
          stdio: ["ignore", "pipe", "pipe"],
        },
      );
      timeTravel = JSON.parse(ttOut);
    } catch {
      timeTravel = { captured: false };
    }
  }

  execFileSync(
    bin,
    [...prefixArgs, "d1", "export", dbName, ...envArgs, "--output", outSqlPath],
    {
      cwd: WORKER_DIR,
      encoding: "utf8",
      env: { ...process.env, WRANGLER_SEND_METRICS: "false" },
      stdio: ["ignore", "pipe", "pipe"],
      maxBuffer: 64 * 1024 * 1024,
    },
  );

  return { timeTravel };
}

function appendCheckpointIfConfigured({
  outDir,
  sourceLabel,
  backupId,
  ciphertextSha256,
  timestamp,
  targetConfig,
}) {
  if (!process.env.GL_CHECKPOINT_HMAC_KEY_FILE && !process.env.GL_CHECKPOINT_HMAC_KEY) {
    return null;
  }
  const hmacKey = loadSymmetricKey(
    "GL_CHECKPOINT_HMAC_KEY_FILE",
    "GL_CHECKPOINT_HMAC_KEY",
    "checkpoint HMAC key",
  );
  const checkpointFile = path.join(outDir, "checkpoints.jsonl");
  let prevSeq = 0;
  let prevChainHash = "GENESIS";
  if (fs.existsSync(checkpointFile)) {
    const lines = fs
      .readFileSync(checkpointFile, "utf8")
      .split("\n")
      .map((l) => l.trim())
      .filter(Boolean);
    if (lines.length > 0) {
      const last = JSON.parse(lines[lines.length - 1]);
      prevSeq = last.checkpointSeq;
      prevChainHash = last.chainHash;
    }
  }

  const rows = querySqlRows(
    targetConfig,
    `SELECT id, audit_head_seq, audit_head_hash FROM competitions WHERE audit_head_seq > 0 ORDER BY id ASC;`,
  );
  const competitionHeads = rows.map((r) => ({
    competitionId: r.id,
    sequenceNumber: r.audit_head_seq,
    eventHash: r.audit_head_hash,
  }));

  const core = {
    schemaVersion: 1,
    checkpointSeq: prevSeq + 1,
    timestamp,
    source: sourceLabel,
    backupId,
    ciphertextSha256,
    competitionHeads,
    previousChainHash: prevChainHash,
  };
  const chainHash = crypto
    .createHash("sha256")
    .update(canonicalJson(core))
    .digest("hex");
  const hmacSha256 = crypto
    .createHmac("sha256", hmacKey)
    .update(chainHash)
    .digest("hex");

  const record = { ...core, chainHash, hmacSha256 };
  fs.appendFileSync(checkpointFile, `${JSON.stringify(record)}\n`, {
    encoding: "utf8",
    mode: 0o600,
  });
  return { checkpointFile, checkpointSeq: record.checkpointSeq, chainHash };
}

function pruneOldBackups(outDir, retainDaily = 30, retainMonthly = 12) {
  const entries = fs
    .readdirSync(outDir)
    .filter((name) => name.endsWith(".manifest.json"))
    .map((name) => {
      const manifestPath = path.join(outDir, name);
      const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
      return { manifestPath, manifest };
    })
    .sort((a, b) => b.manifest.createdAt.localeCompare(a.manifest.createdAt));

  const keepPaths = new Set();
  let dailyKept = 0;
  const keptMonths = new Set();

  for (const item of entries) {
    if (PROTECTED_REASONS.has(item.manifest.reason)) {
      keepPaths.add(item.manifestPath);
      continue;
    }
    if (dailyKept < retainDaily) {
      keepPaths.add(item.manifestPath);
      dailyKept += 1;
    }
    const monthKey = String(item.manifest.createdAt).slice(0, 7);
    if (keptMonths.size < retainMonthly && !keptMonths.has(monthKey)) {
      keptMonths.add(monthKey);
      keepPaths.add(item.manifestPath);
    }
  }

  let prunedCount = 0;
  for (const item of entries) {
    if (keepPaths.has(item.manifestPath)) {
      continue;
    }
    const cipherPath = path.isAbsolute(item.manifest.ciphertextPath)
      ? item.manifest.ciphertextPath
      : path.resolve(outDir, item.manifest.ciphertextPath);
    for (const p of [cipherPath, item.manifestPath]) {
      if (fs.existsSync(p)) {
        fs.chmodSync(p, 0o600);
        fs.unlinkSync(p);
      }
    }
    prunedCount += 1;
  }
  return { prunedCount, retainedCount: keepPaths.size };
}

function main() {
  const { flags } = parseCliArgs(process.argv.slice(2));
  const source = flags.get("source") ?? (flags.has("sqlite") ? "sqlite" : "d1");
  const envName = flags.get("env") ?? "local";
  const sqlitePath = flags.get("sqlite") ? path.resolve(flags.get("sqlite")) : null;
  const persistTo = flags.get("persist-to") ? path.resolve(flags.get("persist-to")) : null;
  const reason = flags.get("reason") ?? "manual";
  const prune = flags.get("prune") === "true";
  const checkHealth = flags.get("check-health") === "true";

  const outDir = path.resolve(
    flags.get("out-dir") ?? defaultBackupOutDir(source, envName),
  );
  if (isPathInsideRepo(outDir)) {
    throw new Error(
      `PRIVACY_VIOLATION: backup directory '${outDir}' must reside outside the Git repository.`,
    );
  }

  if (checkHealth) {
    const maxAgeHours = Number(flags.get("max-age-hours") ?? "36");
    const result = checkBackupHealth(outDir, maxAgeHours);
    process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
    return;
  }

  if (!["sqlite", "d1"].includes(source)) {
    throw new Error(`Unsupported --source '${source}'. Expected sqlite or d1.`);
  }
  if (source === "sqlite" && !sqlitePath) {
    throw new Error("--source sqlite requires --sqlite <path>.");
  }
  if (!VALID_REASONS.has(reason)) {
    throw new Error(`Invalid --reason '${reason}'.`);
  }

  fs.mkdirSync(outDir, { recursive: true, mode: 0o700 });
  fs.chmodSync(outDir, 0o700);
  const statusPath = path.join(outDir, "backup-status.json");
  const prevStatus = readStatusFile(statusPath);

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "gl-bak-"), { mode: 0o700 });
  const tempSqlPath = path.join(tmpDir, "export.sql");

  try {
    const key = loadSymmetricKey(
      "GL_BACKUP_KEY_FILE",
      "GL_BACKUP_KEY",
      "backup encryption key",
    );
    const createdAt = nowIsoUtcMillis();
    const stamp = createdAt.replace(/[:.]/g, "").replace("T", "T");
    const sourceLabel = source === "sqlite" ? "sqlite-local" : `d1-${envName}`;
    const backupId = `gl-${sourceLabel}-${reason}-${stamp}`;

    const { timeTravel } = exportSourceSql(source, envName, sqlitePath, persistTo, tempSqlPath);
    const plaintextBuf = fs.readFileSync(tempSqlPath);
    const plaintextSha256 = crypto.createHash("sha256").update(plaintextBuf).digest("hex");
    const gzipped = zlib.gzipSync(plaintextBuf, { level: 9 });

    const iv = crypto.randomBytes(12);
    const cipher = crypto.createCipheriv("aes-256-gcm", key, iv);
    cipher.setAAD(BACKUP_AAD);
    const encryptedBody = Buffer.concat([cipher.update(gzipped), cipher.final()]);
    const authTag = cipher.getAuthTag();
    const archiveBuf = Buffer.concat([BACKUP_MAGIC, iv, authTag, encryptedBody]);
    const ciphertextSha256 = crypto.createHash("sha256").update(archiveBuf).digest("hex");

    const ciphertextFileName = `${backupId}.sql.gz.enc`;
    const ciphertextPath = path.join(outDir, ciphertextFileName);
    const manifestPath = path.join(outDir, `${backupId}.manifest.json`);

    fs.writeFileSync(ciphertextPath, archiveBuf, { mode: 0o400 });

    const targetConfig =
      source === "sqlite"
        ? { target: "sqlite", sqlitePath, persistTo: null }
        : { target: envName, sqlitePath: null, persistTo };
    const checkpointInfo = appendCheckpointIfConfigured({
      outDir,
      sourceLabel,
      backupId,
      ciphertextSha256,
      timestamp: createdAt,
      targetConfig,
    });

    const manifest = {
      schemaVersion: 1,
      backupId,
      createdAt,
      source: sourceLabel,
      reason,
      algorithm: "aes-256-gcm",
      compression: "gzip",
      ciphertextPath: ciphertextFileName,
      ciphertextBytes: archiveBuf.length,
      ciphertextSha256,
      plaintextBytes: plaintextBuf.length,
      plaintextSha256,
      retentionTier: PROTECTED_REASONS.has(reason) ? "indefinite" : "daily-30-monthly-12",
      timeTravelBookmark: timeTravel,
      checkpoint: checkpointInfo
        ? {
            checkpointFile: path.basename(checkpointInfo.checkpointFile),
            checkpointSeq: checkpointInfo.checkpointSeq,
            chainHash: checkpointInfo.chainHash,
          }
        : null,
    };

    fs.writeFileSync(manifestPath, `${JSON.stringify(manifest, null, 2)}\n`, {
      encoding: "utf8",
      mode: 0o400,
    });

    const pruneResult = prune ? pruneOldBackups(outDir) : { prunedCount: 0, retainedCount: null };

    writeStatusFile(statusPath, {
      lastSuccessAt: createdAt,
      lastBackupId: backupId,
      lastReason: reason,
      lastSource: sourceLabel,
      consecutiveFailures: 0,
      lastError: null,
    });

    process.stdout.write(
      `${JSON.stringify(
        {
          status: "ok",
          backupId,
          manifestPath,
          ciphertextPath,
          ciphertextSha256,
          plaintextSha256,
          checkpoint: checkpointInfo,
          pruned: pruneResult,
        },
        null,
        2,
      )}\n`,
    );
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    writeStatusFile(statusPath, {
      ...prevStatus,
      lastFailureAt: nowIsoUtcMillis(),
      lastError: message,
      consecutiveFailures: (prevStatus.consecutiveFailures ?? 0) + 1,
    });
    throw err;
  } finally {
    try {
      if (fs.existsSync(tempSqlPath)) {
        const size = fs.statSync(tempSqlPath).size;
        if (size > 0) {
          fs.writeFileSync(tempSqlPath, Buffer.alloc(size, 0));
        }
        fs.unlinkSync(tempSqlPath);
      }
      fs.rmdirSync(tmpDir);
    } catch {
      // Ignore cleanup errors on temp files
    }
  }
}

try {
  main();
} catch (err) {
  const message = err instanceof Error ? err.message : String(err);
  process.stderr.write(`backup-d1 error: ${message}\n`);
  process.exit(1);
}
