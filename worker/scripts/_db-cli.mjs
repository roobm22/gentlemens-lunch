import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
export const WORKER_DIR = path.resolve(__dirname, "..");
export const REPO_ROOT = path.resolve(WORKER_DIR, "..");

const SCOPED_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const EMAIL_PATTERN =
  /^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/;

export function parseCliArgs(argv) {
  const flags = new Map();
  const positionals = [];
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i];
    if (!token.startsWith("--")) {
      positionals.push(token);
      continue;
    }
    const eqIndex = token.indexOf("=");
    if (eqIndex !== -1) {
      flags.set(token.slice(2, eqIndex), token.slice(eqIndex + 1));
    } else {
      const key = token.slice(2);
      const next = argv[i + 1];
      if (next !== undefined && !next.startsWith("--")) {
        flags.set(key, next);
        i += 1;
      } else {
        flags.set(key, "true");
      }
    }
  }
  return { flags, positionals };
}

export function validateScopedId(raw, fieldName) {
  if (typeof raw !== "string" || !SCOPED_ID_PATTERN.test(raw)) {
    throw new Error(
      `Invalid '${fieldName}'; expected 1-64 alphanumeric, underscore, or hyphen characters.`,
    );
  }
  return raw;
}

export function validateAndNormalizeEmail(raw) {
  if (typeof raw !== "string") {
    throw new Error("Invalid email: expected string.");
  }
  const normalized = raw.trim().toLowerCase();
  if (normalized.length < 5 || normalized.length > 254) {
    throw new Error("Invalid email address length.");
  }
  if (/[\s\u0000-\u001f\u007f]/.test(normalized) || !EMAIL_PATTERN.test(normalized)) {
    throw new Error("Invalid email address format.");
  }
  const atIndex = normalized.indexOf("@");
  const local = normalized.slice(0, atIndex);
  const domain = normalized.slice(atIndex + 1);
  if (
    local.length === 0 ||
    local.length > 64 ||
    local.startsWith(".") ||
    local.endsWith(".") ||
    local.includes("..") ||
    domain.length > 253
  ) {
    throw new Error("Invalid email address format.");
  }
  const lastDot = domain.lastIndexOf(".");
  if (lastDot < 1 || domain.length - lastDot - 1 < 2) {
    throw new Error("Invalid email address domain.");
  }
  return normalized;
}

export function isSyntheticEmail(normalizedEmail) {
  return (
    normalizedEmail.endsWith(".example") ||
    normalizedEmail.endsWith(".test") ||
    normalizedEmail.endsWith(".invalid")
  );
}

export function sqlLiteral(value) {
  if (value === null || value === undefined) {
    return "NULL";
  }
  if (typeof value === "number") {
    if (!Number.isFinite(value)) {
      throw new Error("Cannot serialize non-finite number to SQL literal.");
    }
    return String(Object.is(value, -0) ? 0 : value);
  }
  if (typeof value === "boolean") {
    return value ? "1" : "0";
  }
  return `'${String(value).replace(/'/g, "''")}'`;
}

export function nowIsoUtcMillis() {
  return new Date().toISOString();
}

export function wranglerBin() {
  const localBin = path.join(WORKER_DIR, "node_modules", ".bin", "wrangler");
  return fs.existsSync(localBin) ? localBin : "npx";
}

export function resolveTargetConfig(flags) {
  const sqlitePath = flags.get("sqlite");
  const target = flags.get("target") ?? (sqlitePath ? "sqlite" : "local");
  if (!["sqlite", "local", "staging", "production"].includes(target)) {
    throw new Error(`Unsupported target '${target}'. Expected sqlite, local, staging, or production.`);
  }
  if (target === "sqlite" && !sqlitePath) {
    throw new Error("Target 'sqlite' requires --sqlite <path>.");
  }
  return {
    target,
    sqlitePath: sqlitePath ? path.resolve(sqlitePath) : null,
    persistTo: flags.get("persist-to") ? path.resolve(flags.get("persist-to")) : null,
  };
}

export function assertVerifiedBackupManifest(manifestPath) {
  if (!manifestPath) {
    throw new Error(
      "Production writes require --backup-manifest <path> pointing to a verified pre-change backup.",
    );
  }
  const absManifest = path.resolve(manifestPath);
  if (!fs.existsSync(absManifest)) {
    throw new Error(`Backup manifest not found at '${absManifest}'.`);
  }
  const manifest = JSON.parse(fs.readFileSync(absManifest, "utf8"));
  if (
    typeof manifest !== "object" ||
    manifest === null ||
    typeof manifest.ciphertextPath !== "string" ||
    typeof manifest.ciphertextSha256 !== "string" ||
    typeof manifest.plaintextSha256 !== "string"
  ) {
    throw new Error("Invalid backup manifest structure.");
  }
  const absCipher = path.isAbsolute(manifest.ciphertextPath)
    ? manifest.ciphertextPath
    : path.resolve(path.dirname(absManifest), manifest.ciphertextPath);
  if (!fs.existsSync(absCipher)) {
    throw new Error("Referenced encrypted backup archive does not exist.");
  }
  const actualSha = crypto
    .createHash("sha256")
    .update(fs.readFileSync(absCipher))
    .digest("hex");
  if (actualSha !== manifest.ciphertextSha256) {
    throw new Error("Backup manifest SHA-256 verification failed.");
  }
  return manifest;
}

const TIME_TRAVEL_BOOKMARK_PATTERN = /^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{8,32}){2,4}$/;

export function assertValidTimeTravelBookmark(bookmark) {
  if (typeof bookmark !== "string" || !TIME_TRAVEL_BOOKMARK_PATTERN.test(bookmark.trim())) {
    throw new Error(
      "Invalid --time-travel-bookmark value; capture a valid bookmark with " +
        "'wrangler d1 time-travel info gentlemens-lunch-production --env production'.",
    );
  }
  return bookmark.trim();
}

export function assertProductionWriteAuthorized(flags, targetConfig) {
  if (targetConfig.target !== "production") {
    return;
  }
  if (flags.get("confirm-production") !== "true") {
    throw new Error(
      "Refusing write against 'production' without explicit --confirm-production flag.",
    );
  }
  const bookmark = flags.get("time-travel-bookmark");
  const manifestPath = flags.get("backup-manifest");
  if (!bookmark && !manifestPath) {
    throw new Error(
      "Production writes require a pre-change recovery point: pass --time-travel-bookmark <bookmark> " +
        "(captured via 'wrangler d1 time-travel info gentlemens-lunch-production --env production') " +
        "or an optional SHA-256-verified --backup-manifest <path>.",
    );
  }
  if (bookmark) {
    assertValidTimeTravelBookmark(bookmark);
  }
  if (manifestPath) {
    assertVerifiedBackupManifest(manifestPath);
  }
}

function buildWranglerD1Args(targetConfig, extraArgs) {
  const base = [];
  const bin = wranglerBin();
  if (bin === "npx") {
    base.push("wrangler");
  }
  if (targetConfig.target === "local") {
    base.push("d1", "execute", "gentlemens-lunch-local-synth", "--local");
    if (targetConfig.persistTo) {
      base.push("--persist-to", targetConfig.persistTo);
    }
  } else if (targetConfig.target === "staging") {
    base.push("d1", "execute", "gentlemens-lunch-staging", "--remote", "--env", "staging");
  } else if (targetConfig.target === "production") {
    base.push("d1", "execute", "gentlemens-lunch-production", "--remote", "--env", "production");
  } else {
    throw new Error(`Invalid Wrangler target: ${targetConfig.target}`);
  }
  return { bin, args: [...base, ...extraArgs] };
}

export function querySqlRows(targetConfig, sql) {
  if (targetConfig.target === "sqlite") {
    const out = execFileSync("sqlite3", ["-json", targetConfig.sqlitePath, `PRAGMA foreign_keys=ON; ${sql}`], {
      encoding: "utf8",
      maxBuffer: 32 * 1024 * 1024,
    });
    const trimmed = out.trim();
    return trimmed ? JSON.parse(trimmed) : [];
  }

  const { bin, args } = buildWranglerD1Args(targetConfig, ["--json", "--command", sql]);
  const out = execFileSync(bin, args, {
    cwd: WORKER_DIR,
    encoding: "utf8",
    env: { ...process.env, WRANGLER_SEND_METRICS: "false" },
    maxBuffer: 32 * 1024 * 1024,
  });
  const parsed = JSON.parse(out);
  if (Array.isArray(parsed) && parsed.length > 0 && Array.isArray(parsed[0]?.results)) {
    return parsed[0].results;
  }
  return [];
}

export function executeSqlScript(targetConfig, statements) {
  if (statements.length === 0) {
    return;
  }
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "gl-sql-"), { mode: 0o700 });
  const sqlFile = path.join(tmpDir, "batch.sql");
  try {
    const body =
      targetConfig.target === "sqlite"
        ? `PRAGMA foreign_keys=ON;\nBEGIN IMMEDIATE;\n${statements.join("\n")}\nCOMMIT;\n`
        : `${statements.join("\n")}\n`;
    fs.writeFileSync(sqlFile, body, { encoding: "utf8", mode: 0o600 });

    if (targetConfig.target === "sqlite") {
      // -bail stops at the first failing statement, so COMMIT is never reached and the open
      // BEGIN IMMEDIATE transaction rolls back when sqlite3 exits. Without it sqlite3 keeps
      // going and commits the statements around the failure.
      // stderr is captured (and carried on the thrown error) rather than inherited, because a
      // sqlite3 error can quote the failing statement and its values.
      execFileSync("sqlite3", ["-bail", targetConfig.sqlitePath], {
        input: fs.readFileSync(sqlFile, "utf8"),
        encoding: "utf8",
        maxBuffer: 32 * 1024 * 1024,
        stdio: ["pipe", "pipe", "pipe"],
      });
      return;
    }

    const { bin, args } = buildWranglerD1Args(targetConfig, ["--yes", "--file", sqlFile]);
    execFileSync(bin, args, {
      cwd: WORKER_DIR,
      encoding: "utf8",
      env: { ...process.env, WRANGLER_SEND_METRICS: "false" },
      maxBuffer: 32 * 1024 * 1024,
      stdio: ["ignore", "pipe", "pipe"],
    });
  } finally {
    try {
      if (fs.existsSync(sqlFile)) {
        fs.unlinkSync(sqlFile);
      }
      fs.rmdirSync(tmpDir);
    } catch {
      // Ignore cleanup errors on temp files
    }
  }
}

export function isPathInsideRepo(candidatePath) {
  const absCandidate = path.resolve(candidatePath);
  const rel = path.relative(REPO_ROOT, absCandidate);
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

export function extractEmailLikeStrings(text) {
  const matches = text.match(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g);
  return matches ?? [];
}

export const BACKUP_MAGIC = Buffer.from("GLD1ENC1", "ascii");
export const BACKUP_AAD = Buffer.from("gentlemens-lunch.d1-backup.v1", "utf8");

export function loadSymmetricKey(fileEnvVar, rawEnvVar, label) {
  const filePath = process.env[fileEnvVar];
  let raw = "";
  if (filePath) {
    raw = fs.readFileSync(path.resolve(filePath), "utf8").trim();
  } else if (process.env[rawEnvVar]) {
    raw = process.env[rawEnvVar].trim();
  } else {
    throw new Error(
      `Missing ${label}: set ${fileEnvVar} or ${rawEnvVar} (never pass keys on the CLI).`,
    );
  }
  if (/^[0-9a-fA-F]{64}$/.test(raw)) {
    return Buffer.from(raw, "hex");
  }
  const decoded = Buffer.from(raw, "base64");
  if (decoded.length === 32) {
    return decoded;
  }
  throw new Error(`${label} must be 32 bytes encoded as 64 hex chars or 44-char base64.`);
}

export function canonicalJson(value) {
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
