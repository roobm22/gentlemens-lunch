import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import {
  REPO_ROOT,
  WORKER_DIR,
  canonicalJson,
  executeSqlScript,
  nowIsoUtcMillis,
  querySqlRows,
  sqlLiteral,
} from "./_db-cli.mjs";

export const DEFAULT_STATE_DIR = path.join(REPO_ROOT, ".local-phone-state");
export const REVIEW_STATE_DIR = path.join(REPO_ROOT, ".review-state");
export const WRANGLER_CLI = path.join(WORKER_DIR, "node_modules", "wrangler", "bin", "wrangler.js");
export const DEFAULT_WEB_PORT = 8000;
export const DEFAULT_API_PORT = 8788;
export const LOCAL_D1_BINDING = "gentlemens-lunch-local-synth";
export const LOCAL_COMPETITION_ID = "GL27";
export const SYNTHETIC_ROSTER_PATH = path.join(
  WORKER_DIR,
  "test",
  "fixtures",
  "synthetic-gl27-roster.json",
);

const EXCLUDED_IFACE_PREFIXES = [
  "lo",
  "utun",
  "awdl",
  "llw",
  "bridge",
  "docker",
  "veth",
  "virbr",
  "tailscale",
  "anpi",
  "ap",
  "gif",
  "stf",
];

const CLOUDFLARE_SECRET_ENV_KEYS = [
  "CLOUDFLARE_API_TOKEN",
  "CLOUDFLARE_ACCOUNT_ID",
  "CLOUDFLARE_EMAIL",
  "CLOUDFLARE_API_KEY",
  "CF_API_TOKEN",
  "CF_ACCOUNT_ID",
  "WRANGLER_API_TOKEN",
];

export function isPrivateLanIpv4(hostname) {
  if (typeof hostname !== "string") return false;
  const parts = hostname.split(".");
  if (parts.length !== 4) return false;
  const octets = [];
  for (const part of parts) {
    if (!/^(?:0|[1-9]\d{0,2})$/.test(part)) return false;
    const value = Number(part);
    if (!Number.isInteger(value) || value < 0 || value > 255) return false;
    octets.push(value);
  }
  const [a, b] = octets;
  if (a === 10) return true;
  if (a === 172 && b >= 16 && b <= 31) return true;
  if (a === 192 && b === 168) return true;
  return false;
}

export function assertStrictlyLocalOnly(rawArgv) {
  const tokens = Array.isArray(rawArgv) ? rawArgv : [];
  for (let i = 0; i < tokens.length; i += 1) {
    const token = String(tokens[i] ?? "");
    const lower = token.toLowerCase();
    if (lower === "--remote" || lower.startsWith("--remote=")) {
      throw new Error(
        "REFUSED: local-phone commands are strictly local-only and never accept --remote.",
      );
    }
    if (
      lower === "--account-id" ||
      lower.startsWith("--account-id=") ||
      lower === "--database-id" ||
      lower.startsWith("--database-id=")
    ) {
      throw new Error(
        "REFUSED: local-phone commands never accept remote Cloudflare account or database IDs.",
      );
    }
    if (lower === "--target" || lower === "--env") {
      const value = String(tokens[i + 1] ?? "").toLowerCase();
      if (value !== "local" && value !== "local_dev") {
        throw new Error(
          `REFUSED: local-phone commands cannot target '${value || "(missing)"}' (staging and production are strictly blocked).`,
        );
      }
    }
    if (lower.startsWith("--target=") || lower.startsWith("--env=")) {
      const value = lower.slice(lower.indexOf("=") + 1);
      if (value !== "local" && value !== "local_dev") {
        throw new Error(
          `REFUSED: local-phone commands cannot target '${value || "(missing)"}' (staging and production are strictly blocked).`,
        );
      }
    }
    if (
      lower.includes("gentlemens-lunch-staging") ||
      lower.includes("gentlemens-lunch-production")
    ) {
      throw new Error(
        "REFUSED: local-phone commands cannot reference staging or production D1 databases.",
      );
    }
  }
}

export function sanitizedLocalChildEnv(extraEnv = {}) {
  const next = { ...process.env };
  for (const key of CLOUDFLARE_SECRET_ENV_KEYS) {
    delete next[key];
  }
  return {
    ...next,
    WRANGLER_SEND_METRICS: "false",
    ...extraEnv,
  };
}

export function getLocalPhonePaths(stateDirOverride) {
  const rawRoot =
    stateDirOverride || process.env.GL_LOCAL_PHONE_STATE_DIR || DEFAULT_STATE_DIR;
  const stateDir = path.resolve(rawRoot);
  return {
    stateDir,
    d1Dir: path.join(stateDir, "d1"),
    overlayDir: path.join(stateDir, "overlay"),
    overlayDataDir: path.join(stateDir, "overlay", "data"),
    snapshotsDir: path.join(stateDir, "snapshots"),
    tmpDir: path.join(stateDir, "tmp"),
    invitationsDir: path.join(stateDir, "invitations"),
    runtimeFile: path.join(stateDir, "runtime.json"),
  };
}

export function detectMacLanIps(interfacesOverride) {
  const ifaces = interfacesOverride ?? os.networkInterfaces();
  const candidates = [];
  for (const [name, entries] of Object.entries(ifaces)) {
    if (!Array.isArray(entries)) continue;
    const lowerName = name.toLowerCase();
    if (EXCLUDED_IFACE_PREFIXES.some((prefix) => lowerName.startsWith(prefix))) {
      continue;
    }
    for (const entry of entries) {
      if (!entry || entry.internal) continue;
      const family = typeof entry.family === "number" ? entry.family : String(entry.family);
      if (family !== "IPv4" && family !== 4) continue;
      if (!isPrivateLanIpv4(entry.address)) continue;
      candidates.push({
        interface: name,
        address: entry.address,
        priority:
          name === "en0" ? 0 : name === "en1" ? 1 : name.startsWith("en") ? 2 : 3,
      });
    }
  }
  candidates.sort((a, b) => {
    if (a.priority !== b.priority) return a.priority - b.priority;
    return a.interface.localeCompare(b.interface);
  });
  return candidates;
}

export function resolveLanIp(requestedIp, interfacesOverride) {
  if (requestedIp) {
    const trimmed = String(requestedIp).trim();
    if (!isPrivateLanIpv4(trimmed)) {
      throw new Error(
        `Invalid --lan-ip '${trimmed}': must be a private RFC-1918 IPv4 address (10.x.x.x, 172.16-31.x.x, or 192.168.x.x).`,
      );
    }
    return {
      selected: { interface: "override", address: trimmed, priority: -1 },
      all: detectMacLanIps(interfacesOverride),
    };
  }
  const all = detectMacLanIps(interfacesOverride);
  return {
    selected: all[0] ?? null,
    all,
  };
}

export function isPortAvailable(port, host = "0.0.0.0") {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.unref();
    server.once("error", () => resolve(false));
    server.once("listening", () => {
      server.close(() => resolve(true));
    });
    server.listen(port, host);
  });
}

export async function findAvailablePort(preferredPort, host = "0.0.0.0", maxTries = 25) {
  for (let offset = 0; offset < maxTries; offset += 1) {
    const port = preferredPort + offset;
    if (await isPortAvailable(port, host)) {
      return port;
    }
  }
  throw new Error(
    `Could not find an available TCP port starting at ${preferredPort} on ${host}.`,
  );
}

/** Domain-separated digest the Worker stores for an invitation token (see `src/invitations.ts`). */
export function digestLocalInvitationToken(token) {
  return crypto.createHash("sha256").update(`gentlemens-lunch.invitation.v1:${token}`).digest("hex");
}

/**
 * Mints a synthetic invitation in the disposable local database and returns its raw
 * token. Every participant write now requires one, so the reviewer tooling and the
 * local-phone test use this instead of name selection. Only a digest is stored.
 */
export function createLocalInvitation(sqlitePath, participantId, expiresAt, competitionId = LOCAL_COMPETITION_ID) {
  const id = `invite-${crypto.randomUUID()}`;
  const token = crypto.randomBytes(32).toString("base64url");
  executeSqlScript({ target: "sqlite", sqlitePath }, [
    `INSERT INTO participant_invitations (id, competition_id, participant_id, token_digest, created_at, expires_at)
     VALUES (${[id, competitionId, participantId, digestLocalInvitationToken(token), new Date().toISOString(), expiresAt].map(sqlLiteral).join(", ")});`,
  ]);
  return { id, token };
}

export function findMiniflareSqlitePath(d1Dir) {
  const objectDir = path.join(d1Dir, "v3", "d1", "miniflare-D1DatabaseObject");
  if (!fs.existsSync(objectDir)) return null;
  const files = fs
    .readdirSync(objectDir)
    .filter((name) => name.endsWith(".sqlite") && name !== "metadata.sqlite")
    .sort();
  if (files.length === 0) return null;
  return path.join(objectDir, files[0]);
}

function localMigrationsAreCurrent(sqlitePath) {
  if (!sqlitePath) return false;
  try {
    const applied = new Set(querySqlRows(
      { target: "sqlite", sqlitePath },
      "SELECT name FROM d1_migrations;",
    ).map(({ name }) => name));
    return fs.readdirSync(path.join(WORKER_DIR, "migrations"))
      .filter((name) => name.endsWith(".sql"))
      .every((name) => applied.has(name));
  } catch {
    return false;
  }
}

function runWranglerLocalMigrations(d1Dir) {
  fs.mkdirSync(d1Dir, { recursive: true });
  execFileSync(
    process.execPath,
    [
      WRANGLER_CLI,
      "d1",
      "migrations",
      "apply",
      LOCAL_D1_BINDING,
      "--local",
      "--persist-to",
      d1Dir,
    ],
    {
      cwd: WORKER_DIR,
      env: sanitizedLocalChildEnv({ CI: "1" }),
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
    },
  );
}

function runWorkerNodeScript(scriptName, args) {
  const scriptPath = path.join(WORKER_DIR, "scripts", scriptName);
  return execFileSync(process.execPath, [scriptPath, ...args], {
    cwd: WORKER_DIR,
    env: sanitizedLocalChildEnv(),
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
  });
}

function isLocalPhoneDbSeeded(sqlitePath) {
  if (!sqlitePath || !fs.existsSync(sqlitePath)) return false;
  try {
    const tables = querySqlRows(
      { target: "sqlite", sqlitePath },
      "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'competitions';",
    );
    if (tables.length === 0) return false;
    const comps = querySqlRows(
      { target: "sqlite", sqlitePath },
      `SELECT id FROM competitions WHERE id IN (${sqlLiteral(LOCAL_COMPETITION_ID)}, 'GL17', 'GL26');`,
    );
    const founding = querySqlRows(
      { target: "sqlite", sqlitePath },
      `SELECT competition_id FROM historical_founding_seasons WHERE competition_id = 'GL16';`,
    );
    return comps.length >= 3 && founding.length >= 1;
  } catch {
    return false;
  }
}

export function setCompetitionWindow(sqlitePath, mode, options = {}) {
  const nowMs = Date.now();
  const nowIso = new Date(nowMs).toISOString();
  const pastOpen = new Date(nowMs - 24 * 60 * 60 * 1000).toISOString();
  const futureCutoff = new Date(nowMs + 7 * 24 * 60 * 60 * 1000).toISOString();
  const futureReveal = new Date(nowMs + 7 * 24 * 60 * 60 * 1000 + 60 * 60 * 1000).toISOString();
  const pastCutoff = new Date(nowMs - 60 * 60 * 1000).toISOString();
  const pastReveal = new Date(nowMs - 30 * 60 * 1000).toISOString();

  let lifecycleState = "open";
  let opensAt = pastOpen;
  let cutoffAt = futureCutoff;
  let revealsAt = futureReveal;

  if (mode === "open") {
    lifecycleState = "open";
    opensAt = pastOpen;
    cutoffAt = futureCutoff;
    revealsAt = futureReveal;
  } else if (mode === "expired") {
    lifecycleState = options.lock ? "locked" : "open";
    opensAt = pastOpen;
    cutoffAt = pastCutoff;
    revealsAt = futureReveal;
  } else if (mode === "revealed") {
    lifecycleState = "revealed";
    opensAt = pastOpen;
    cutoffAt = pastCutoff;
    revealsAt = pastReveal;
  } else if (mode === "settling") {
    lifecycleState = "settling";
    opensAt = pastOpen;
    cutoffAt = pastCutoff;
    revealsAt = pastReveal;
  } else if (mode === "final") {
    lifecycleState = "final";
    opensAt = pastOpen;
    cutoffAt = pastCutoff;
    revealsAt = pastReveal;
  } else {
    throw new Error(`Unsupported competition window mode '${mode}'.`);
  }

  executeSqlScript(
    { target: "sqlite", sqlitePath },
    [
      `UPDATE competitions
       SET lifecycle_state = ${sqlLiteral(lifecycleState)},
           opens_at = ${sqlLiteral(opensAt)},
           exclusive_cutoff_at = ${sqlLiteral(cutoffAt)},
           reveals_at = ${sqlLiteral(revealsAt)},
           updated_at = ${sqlLiteral(nowIso)}
       WHERE id = ${sqlLiteral(LOCAL_COMPETITION_ID)};`,
    ],
  );

  return {
    competitionId: LOCAL_COMPETITION_ID,
    lifecycleState,
    opensAt,
    exclusiveCutoffAt: cutoffAt,
    revealsAt,
    updatedAt: nowIso,
  };
}

export function clearLocalOverlay(paths) {
  fs.rmSync(paths.overlayDir, { recursive: true, force: true });
}

export function ensureLocalPhoneDb(paths, options = {}) {
  const forceReset = options.forceReset === true;
  if (forceReset) {
    fs.rmSync(paths.d1Dir, { recursive: true, force: true });
    fs.rmSync(paths.overlayDir, { recursive: true, force: true });
    fs.rmSync(paths.snapshotsDir, { recursive: true, force: true });
    fs.rmSync(paths.tmpDir, { recursive: true, force: true });
    fs.rmSync(paths.invitationsDir, { recursive: true, force: true });
  }

  fs.mkdirSync(paths.stateDir, { recursive: true });
  let sqlitePath = findMiniflareSqlitePath(paths.d1Dir);
  if (!localMigrationsAreCurrent(sqlitePath)) {
    runWranglerLocalMigrations(paths.d1Dir);
    sqlitePath = findMiniflareSqlitePath(paths.d1Dir);
  }
  if (!forceReset && isLocalPhoneDbSeeded(sqlitePath)) {
    return {
      sqlitePath,
      initializedNow: false,
    };
  }

  if (!sqlitePath) {
    throw new Error(
      `Local D1 SQLite database was not created inside ${paths.d1Dir}.`,
    );
  }

  runWorkerNodeScript("migrate-history.mjs", ["--sqlite", sqlitePath, "--apply"]);
  runWorkerNodeScript("import-roster.mjs", [
    "--sqlite",
    sqlitePath,
    "--competition",
    LOCAL_COMPETITION_ID,
    "--season-source",
    LOCAL_COMPETITION_ID,
    "--file",
    SYNTHETIC_ROSTER_PATH,
    "--ensure-competition",
    "--verify-history",
    "--apply",
  ]);
  setCompetitionWindow(sqlitePath, "open");
  clearLocalOverlay(paths);

  return {
    sqlitePath,
    initializedNow: true,
  };
}

export function getCompetitionOverview(sqlitePath, competitionId = LOCAL_COMPETITION_ID) {
  const target = { target: "sqlite", sqlitePath };
  const compRows = querySqlRows(
    target,
    `SELECT id, year, title, lifecycle_state, opens_at, exclusive_cutoff_at, reveals_at,
            audit_head_seq, audit_head_hash, audit_head_event_id
     FROM competitions WHERE id = ${sqlLiteral(competitionId)};`,
  );
  if (compRows.length === 0) {
    throw new Error(`Competition '${competitionId}' was not found in local SQLite database.`);
  }
  const counts = querySqlRows(
    target,
    `SELECT
       (SELECT COUNT(*) FROM competitions) AS competition_count,
       (SELECT COUNT(*) FROM participants WHERE competition_id = ${sqlLiteral(competitionId)}) AS active_participants,
       (SELECT COUNT(*) FROM questions WHERE competition_id = ${sqlLiteral(competitionId)}) AS question_count,
       (SELECT COUNT(*) FROM effective_predictions ep JOIN prediction_versions pv ON pv.id = ep.current_version_id WHERE ep.competition_id = ${sqlLiteral(competitionId)} AND pv.action_kind != 'withdraw') AS active_predictions,
       (SELECT COUNT(*) FROM prediction_versions WHERE competition_id = ${sqlLiteral(competitionId)}) AS total_versions,
       (SELECT COUNT(*) FROM prediction_versions WHERE competition_id = ${sqlLiteral(competitionId)} AND action_kind = 'withdraw') AS withdrawn_versions,
       (SELECT COUNT(DISTINCT ep.participant_id) FROM effective_predictions ep JOIN prediction_versions pv ON pv.id = ep.current_version_id WHERE ep.competition_id = ${sqlLiteral(competitionId)} AND pv.action_kind != 'withdraw') AS participants_with_picks,
       (SELECT COUNT(*) FROM audit_events WHERE competition_id = ${sqlLiteral(competitionId)}) AS audit_event_count;`,
  )[0];
  return {
    competition: compRows[0],
    counts,
  };
}

export function verifyLocalAuditChain(sqlitePath, competitionId = LOCAL_COMPETITION_ID) {
  const target = { target: "sqlite", sqlitePath };
  const compRows = querySqlRows(
    target,
    `SELECT id, audit_head_seq, audit_head_hash, audit_head_event_id
     FROM competitions WHERE id = ${sqlLiteral(competitionId)};`,
  );
  if (compRows.length === 0) {
    return {
      valid: false,
      competitionId,
      eventCount: 0,
      failureReason: `Competition '${competitionId}' not found.`,
    };
  }
  const comp = compRows[0];
  const events = querySqlRows(
    target,
    `SELECT id, competition_id, sequence_number, action_type, actor_id, actor_role,
            identity_assurance, participant_id, question_id, server_timestamp,
            previous_version_id, new_version_id, previous_version_number, new_version_number,
            before_value_json, after_value_json, reason, evidence_ref, request_id,
            idempotency_key, previous_event_id, previous_event_hash, event_hash
     FROM audit_events
     WHERE competition_id = ${sqlLiteral(competitionId)}
     ORDER BY sequence_number ASC;`,
  );

  let expectedSeq = 1;
  let expectedPrevId = null;
  let expectedPrevHash = "GENESIS";

  for (const row of events) {
    if (Number(row.sequence_number) !== expectedSeq) {
      return {
        valid: false,
        competitionId,
        eventCount: events.length,
        failureReason: `Sequence gap at event '${row.id}': expected ${expectedSeq}, got ${row.sequence_number}.`,
      };
    }
    if ((row.previous_event_id ?? null) !== expectedPrevId) {
      return {
        valid: false,
        competitionId,
        eventCount: events.length,
        failureReason: `Broken previous_event_id at seq ${expectedSeq}.`,
      };
    }
    if (row.previous_event_hash !== expectedPrevHash) {
      return {
        valid: false,
        competitionId,
        eventCount: events.length,
        failureReason: `Broken previous_event_hash at seq ${expectedSeq}.`,
      };
    }

    const payload = {
      domain: "gentlemens-lunch.audit-event.v1",
      schemaVersion: 1,
      id: row.id,
      competitionId: row.competition_id,
      sequenceNumber: Number(row.sequence_number),
      actionType: row.action_type,
      actorId: row.actor_id,
      actorRole: row.actor_role,
      participantId: row.participant_id ?? null,
      questionId: row.question_id ?? null,
      serverTimestamp: row.server_timestamp,
      previousVersionId: row.previous_version_id ?? null,
      newVersionId: row.new_version_id ?? null,
      previousVersionNumber:
        row.previous_version_number === null || row.previous_version_number === undefined
          ? null
          : Number(row.previous_version_number),
      newVersionNumber:
        row.new_version_number === null || row.new_version_number === undefined
          ? null
          : Number(row.new_version_number),
      beforeValueJson: row.before_value_json ?? null,
      afterValueJson: row.after_value_json ?? null,
      reason: row.reason ?? null,
      evidenceRef: row.evidence_ref ?? null,
      requestId: row.request_id,
      idempotencyKey: row.idempotency_key ?? null,
      previousEventId: row.previous_event_id ?? null,
      previousEventHash: row.previous_event_hash,
    };
    if (row.identity_assurance && row.identity_assurance !== "legacy_unclassified") {
      payload.identityAssurance = row.identity_assurance;
    }

    const recomputed = crypto
      .createHash("sha256")
      .update(canonicalJson(payload), "utf8")
      .digest("hex");
    if (recomputed !== row.event_hash) {
      return {
        valid: false,
        competitionId,
        eventCount: events.length,
        failureReason: `SHA-256 hash mismatch at seq ${expectedSeq} (event '${row.id}').`,
      };
    }

    expectedPrevId = row.id;
    expectedPrevHash = row.event_hash;
    expectedSeq += 1;
  }

  const headSeq = Number(comp.audit_head_seq ?? 0);
  if (headSeq !== events.length) {
    return {
      valid: false,
      competitionId,
      eventCount: events.length,
      failureReason: `Competition audit_head_seq (${headSeq}) != audit_events count (${events.length}).`,
    };
  }
  if ((comp.audit_head_hash ?? "GENESIS") !== expectedPrevHash) {
    return {
      valid: false,
      competitionId,
      eventCount: events.length,
      failureReason: "Competition audit_head_hash does not match latest event hash.",
    };
  }
  if ((comp.audit_head_event_id ?? null) !== expectedPrevId) {
    return {
      valid: false,
      competitionId,
      eventCount: events.length,
      failureReason: "Competition audit_head_event_id does not match latest event id.",
    };
  }

  return {
    valid: true,
    competitionId,
    eventCount: events.length,
    headSequence: headSeq,
    headHash: expectedPrevHash,
  };
}

// The Python scorer refuses an uncertified "final" result (scripts/certification.py). These
// results are invented and stay in the local rehearsal folder; nothing here certifies anything.
export function certifySyntheticResults(results) {
  const certification = {
    certified_by: "robert",
    certified_at: "2027-12-23T20:00:00Z",
    source: "Synthetic local rehearsal (not a real certification)",
    effective: "2027-12-23",
    rule_interpretation: null,
    corrections: [],
  };
  return Object.fromEntries(
    Object.entries(results).map(([id, entry]) => [
      id,
      entry.status === "final" ? { ...entry, certification } : entry,
    ]),
  );
}

export function buildSyntheticGl27Scenario(mode) {
  const nowIso = nowIsoUtcMillis();
  const today = nowIso.slice(0, 10);

  const prices = {
    source: "local-phone-synthetic-feed",
    as_of: nowIso,
    start: {
      date: "2026-12-04",
      values: {
        "^GSPC": 6050.0,
        "GC=F": 2650.0,
        "CL=F": 69.5,
        "BTC-USD": 96500.0,
        AAPL: 242.0,
        SPCX: 350.0,
        ANT: 150.0,
        NVDA: 145.0,
        MSFT: 435.0,
        GOOG: 176.0,
        AMZN: 220.0,
        META: 610.0,
        TSLA: 370.0,
      },
    },
    latest: {
      as_of: nowIso,
      values: {
        "^GSPC": 6420.5,
        "GC=F": 2910.0,
        "CL=F": 72.4,
        "BTC-USD": 112500.0,
        AAPL: 268.0,
        SPCX: 415.0,
        ANT: 192.0,
        NVDA: 178.0,
        MSFT: 482.0,
        GOOG: 198.0,
        AMZN: 249.0,
        META: 675.0,
        TSLA: 355.0,
      },
    },
  };

  if (mode === "revealed") {
    return {
      prices,
      results: {
        cfp: { status: "final", winner: "Ohio State", runner_up: "Texas", date: "2027-01-25" },
        super_bowl: { status: "final", winner: "Buffalo Bills", runner_up: "Philadelphia Eagles", date: "2027-02-14" },
        sb_coin_flip: { status: "final", answer: "Heads", date: "2027-02-14" },
      },
    };
  }

  if (mode === "settling") {
    return {
      prices,
      results: {
        cfp: { status: "final", winner: "Ohio State", runner_up: "Texas", date: "2027-01-25" },
        super_bowl: { status: "final", winner: "Buffalo Bills", runner_up: "Philadelphia Eagles", date: "2027-02-14" },
        sb_coin_flip: { status: "final", answer: "Heads", date: "2027-02-14" },
        march_madness: { status: "final", winner: "Duke", runner_up: "Houston", date: "2027-04-05" },
        mlb_opening: { status: "final", value: "2027-03-25", date: "2027-03-25" },
        masters: { status: "final", winner: "Scottie Scheffler", runner_up: "Rory McIlroy", date: "2027-04-11" },
        ucl: { status: "final", winner: "Arsenal", runner_up: "Real Madrid", date: "2027-06-05" },
        stanley_cup: { status: "final", winner: "Colorado Avalanche", runner_up: "Florida Panthers", date: "2027-06-20" },
        nba: { status: "final", winner: "Oklahoma City Thunder", runner_up: "Boston Celtics", date: "2027-06-18" },
      },
    };
  }

  // mode === "final": complete synthetic settlement for all 23 GL27 questions
  return {
    prices,
    results: {
      cfp: { status: "final", winner: "Ohio State", runner_up: "Texas", date: "2027-01-25" },
      super_bowl: { status: "final", winner: "Buffalo Bills", runner_up: "Philadelphia Eagles", date: "2027-02-14" },
      sb_coin_flip: { status: "final", answer: "Heads", date: "2027-02-14" },
      march_madness: { status: "final", winner: "Duke", runner_up: "Houston", date: "2027-04-05" },
      masters: { status: "final", winner: "Scottie Scheffler", runner_up: "Rory McIlroy", date: "2027-04-11" },
      ucl: { status: "final", winner: "Arsenal", runner_up: "Real Madrid", date: "2027-06-05" },
      stanley_cup: { status: "final", winner: "Colorado Avalanche", runner_up: "Florida Panthers", date: "2027-06-20" },
      nba: { status: "final", winner: "Oklahoma City Thunder", runner_up: "Boston Celtics", date: "2027-06-18" },
      wimbledon: { status: "final", winner: "Carlos Alcaraz", runner_up: "Jannik Sinner", date: "2027-07-11" },
      ryder_cup: { status: "final", answer: "USA", date: "2027-09-26" },
      world_series: { status: "final", winner: "Los Angeles Dodgers", runner_up: "New York Yankees", date: "2027-10-31" },
      sp500: { status: "final", value: 6420.5, date: "2027-12-23" },
      gold: { status: "final", value: 2910.0, date: "2027-12-23" },
      oil: { status: "final", value: 72.4, date: "2027-12-23" },
      bitcoin: { status: "final", value: 112500.0, date: "2027-12-23" },
      aapl: { status: "final", value: 268.0, date: "2027-12-23" },
      spcx: { status: "final", value: 415.0, date: "2027-12-23" },
      ant: { status: "final", value: 192.0, date: "2027-12-23" },
      nvda: { status: "final", value: 178.0, date: "2027-12-23" },
      mag7: {
        status: "final",
        order: ["NVDA", "AMZN", "GOOG", "AAPL", "MSFT", "META", "TSLA"],
        caps: {
          NVDA: 4400000000000,
          AMZN: 3900000000000,
          GOOG: 3600000000000,
          AAPL: 3500000000000,
          MSFT: 3400000000000,
          META: 2100000000000,
          TSLA: 1450000000000,
        },
        date: "2027-12-23",
      },
      fed_rate: { status: "final", value: 4.0, date: "2027-12-23" },
      mlb_opening: { status: "final", value: "2027-03-25", date: "2027-03-25" },
      scotus: { status: "final", answer: "No", date: today },
    },
  };
}

export function syncLocalOverlayAndBackups(paths, sqlitePath, options = {}) {
  const mode = options.mode ?? "revealed";
  const runBackups = options.runBackups === true;

  fs.mkdirSync(paths.overlayDataDir, { recursive: true });
  fs.mkdirSync(paths.snapshotsDir, { recursive: true });
  fs.mkdirSync(paths.tmpDir, { recursive: true });

  const d1ExportPath = path.join(paths.tmpDir, "gl27-d1-scoring-export.json");
  const resultsPath = path.join(paths.tmpDir, `gl27-synth-results-${mode}.json`);
  const pricesPath = path.join(paths.tmpDir, `gl27-synth-prices-${mode}.json`);
  const overlaySeasonPath = path.join(paths.overlayDataDir, "GL27.json");
  const overlayIndexPath = path.join(paths.overlayDataDir, "index.json");
  const phase4ExportPath = path.join(paths.snapshotsDir, "gl27-phase4-public-export.json");

  const scenario = buildSyntheticGl27Scenario(mode);
  fs.writeFileSync(resultsPath, `${JSON.stringify(certifySyntheticResults(scenario.results), null, 2)}\n`, "utf8");
  fs.writeFileSync(pricesPath, `${JSON.stringify(scenario.prices, null, 2)}\n`, "utf8");

  runWorkerNodeScript("export-scoring-input.mjs", [
    "--sqlite",
    sqlitePath,
    "--competition",
    LOCAL_COMPETITION_ID,
    "--mode",
    "public-reveal",
    "--out",
    d1ExportPath,
  ]);

  // The local D1 runs a simulated deadline and reveal, so give the bridge a synthetic copy
  // of season.json that matches it (cutoff, reveal time and a synthetic reveal record);
  // the rule-drift and publication checks still apply to every other field.
  const exportedCompetition = JSON.parse(fs.readFileSync(d1ExportPath, "utf8")).competition ?? {};
  const syntheticSeason = JSON.parse(
    fs.readFileSync(path.join(REPO_ROOT, "seasons", "GL27", "season.json"), "utf8"),
  );
  // The local D1 is seeded from the current season text, so no committed amendment explains
  // drift here, and their approval times predate the simulated cutoff. Start with an empty
  // change record rather than carry real approvals into a synthetic timeline.
  syntheticSeason.rule_amendments = [];
  syntheticSeason.pick_corrections = [];
  syntheticSeason.picks_close = exportedCompetition.picks_close;
  syntheticSeason.reveals_at = exportedCompetition.reveals_at ?? exportedCompetition.picks_close;
  syntheticSeason.reveal_authorization = {
    approved_by: "Local synthetic rehearsal",
    approved_at: syntheticSeason.reveals_at,
    scope: "season",
  };
  const syntheticSeasonPath = path.join(paths.tmpDir, "gl27-synthetic-season.json");
  fs.writeFileSync(syntheticSeasonPath, `${JSON.stringify(syntheticSeason, null, 2)}\n`, "utf8");

  const bridgeStdout = execFileSync(
    "python3",
    [
      path.join(REPO_ROOT, "scripts", "d1_scoring_bridge.py"),
      "--d1-export",
      d1ExportPath,
      "--season-config",
      syntheticSeasonPath,
      "--results",
      resultsPath,
      "--prices",
      pricesPath,
      "--out-site-json",
      overlaySeasonPath,
      "--out-phase4-export",
      phase4ExportPath,
    ],
    {
      cwd: REPO_ROOT,
      env: sanitizedLocalChildEnv(),
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
    },
  );
  const bridgeSummary = JSON.parse(bridgeStdout);

  // Build local-only index.json overlay so site/app.js renders GL27 as active/final without touching tracked site/data/index.json.
  const baseIndex = JSON.parse(
    fs.readFileSync(path.join(REPO_ROOT, "site", "data", "index.json"), "utf8"),
  );
  const overlayStatus = mode === "final" ? "final" : "active";
  baseIndex.generated_at = nowIsoUtcMillis();
  baseIndex.active = LOCAL_COMPETITION_ID;
  baseIndex.seasons = (baseIndex.seasons || []).map((entry) =>
    entry.id === LOCAL_COMPETITION_ID ? { ...entry, status: overlayStatus } : entry,
  );
  fs.writeFileSync(overlayIndexPath, `${JSON.stringify(baseIndex, null, 2)}\n`, "utf8");

  let backups = null;
  if (runBackups) {
    const weeklyOutRoot = path.join(paths.snapshotsDir, "weekly");
    const monthlyOutRoot = path.join(paths.snapshotsDir, "monthly");
    const finalOutDir = path.join(paths.snapshotsDir, "final");
    const healthPath = path.join(paths.snapshotsDir, "backup-health.json");

    const weeklyOut = JSON.parse(
      execFileSync(
        "python3",
        [
          path.join(REPO_ROOT, "scripts", "weekly_snapshot.py"),
          "--season",
          LOCAL_COMPETITION_ID,
          "--provenance",
          "manual",
          "--d1-public-export",
          phase4ExportPath,
          "--out-root",
          weeklyOutRoot,
          "--health-path",
          healthPath,
          "--force",
        ],
        {
          cwd: REPO_ROOT,
          env: sanitizedLocalChildEnv(),
          encoding: "utf8",
          stdio: ["ignore", "pipe", "pipe"],
        },
      ),
    );
    const weeklyVerify = JSON.parse(
      execFileSync(
        "python3",
        [
          path.join(REPO_ROOT, "scripts", "weekly_snapshot.py"),
          "--verify",
          "--out-root",
          weeklyOutRoot,
        ],
        {
          cwd: REPO_ROOT,
          env: sanitizedLocalChildEnv(),
          encoding: "utf8",
          stdio: ["ignore", "pipe", "pipe"],
        },
      ),
    );

    const monthlyOut = JSON.parse(
      execFileSync(
        "python3",
        [
          path.join(REPO_ROOT, "scripts", "monthly_backup.py"),
          "--d1-public-export",
          phase4ExportPath,
          "--out-root",
          monthlyOutRoot,
          "--final-out-dir",
          finalOutDir,
          "--health-path",
          healthPath,
          "--force",
        ],
        {
          cwd: REPO_ROOT,
          env: sanitizedLocalChildEnv(),
          encoding: "utf8",
          stdio: ["ignore", "pipe", "pipe"],
        },
      ),
    );
    const monthlyVerify = JSON.parse(
      execFileSync(
        "python3",
        [
          path.join(REPO_ROOT, "scripts", "monthly_backup.py"),
          "--verify",
          "--out-root",
          monthlyOutRoot,
          "--final-out-dir",
          finalOutDir,
        ],
        {
          cwd: REPO_ROOT,
          env: sanitizedLocalChildEnv(),
          encoding: "utf8",
          stdio: ["ignore", "pipe", "pipe"],
        },
      ),
    );

    backups = {
      weekly: {
        snapshotPath: weeklyOut.snapshot_path,
        verifiedCount: weeklyVerify.verified_count,
        picksRevealed: weeklyOut.picks_revealed,
      },
      monthly: {
        backupDir: monthlyOut.backup_dir,
        monthlyVerified: monthlyVerify.monthly_backups_verified,
        finalVerified: monthlyVerify.final_snapshots_verified,
      },
      healthPath,
    };
  }

  return {
    mode,
    overlaySeasonPath,
    overlayIndexPath,
    phase4ExportPath,
    bridgeSummary,
    backups,
  };
}

export function readRuntimeState(paths) {
  if (!fs.existsSync(paths.runtimeFile)) return null;
  try {
    return JSON.parse(fs.readFileSync(paths.runtimeFile, "utf8"));
  } catch {
    return null;
  }
}

export function isProcessAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}
