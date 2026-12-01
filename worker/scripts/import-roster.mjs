#!/usr/bin/env node
import fs from "node:fs";
import path from "node:path";
import {
  REPO_ROOT,
  assertProductionWriteAuthorized,
  executeSqlScript,
  isSyntheticEmail,
  nowIsoUtcMillis,
  parseCliArgs,
  querySqlRows,
  resolveTargetConfig,
  sqlLiteral,
  validateAndNormalizeEmail,
  validateScopedId,
} from "./_db-cli.mjs";

function loadJson(filePath) {
  return JSON.parse(fs.readFileSync(filePath, "utf8"));
}

function loadHistoryVerificationData() {
  const playersRaw = loadJson(path.join(REPO_ROOT, "players.json"));
  const historicalPlayers = new Set(
    Object.keys(playersRaw).filter((k) => !k.startsWith("_")),
  );
  const seasonAppearances = new Map();
  const archiveIndexPath = path.join(REPO_ROOT, "archive", "historical-data", "index.json");
  if (fs.existsSync(archiveIndexPath)) {
    const archIdx = loadJson(archiveIndexPath);
    for (const entry of archIdx.seasons ?? []) {
      const seasonPath =
        entry.source_type === "historical_archive_json" ||
        entry.source_type === "historical_founding_json"
          ? path.join(REPO_ROOT, entry.data_path)
          : path.join(REPO_ROOT, "seasons", entry.id, "season.json");
      if (!fs.existsSync(seasonPath)) continue;
      const season = loadJson(seasonPath);
      for (const playerId of season.players ?? []) {
        let list = seasonAppearances.get(playerId);
        if (!list) {
          list = [];
          seasonAppearances.set(playerId, list);
        }
        list.push(entry.id);
      }
    }
  } else {
    for (const seasonId of ["GL23", "GL24", "GL25", "GL26"]) {
      const seasonPath = path.join(REPO_ROOT, "seasons", seasonId, "season.json");
      if (!fs.existsSync(seasonPath)) {
        continue;
      }
      const season = loadJson(seasonPath);
      for (const playerId of season.players ?? []) {
        let list = seasonAppearances.get(playerId);
        if (!list) {
          list = [];
          seasonAppearances.set(playerId, list);
        }
        list.push(seasonId);
      }
    }
  }
  const historyList = loadJson(path.join(REPO_ROOT, "history.json"));
  const historyChampions = new Set();
  for (const entry of historyList) {
    for (const c of entry.champions ?? []) {
      historyChampions.add(c);
    }
  }
  return { historicalPlayers, seasonAppearances, historyChampions };
}

function buildEnsureCompetitionStatements(competitionId, now) {
  const seasonPath = path.join(REPO_ROOT, "seasons", competitionId, "season.json");
  if (fs.existsSync(seasonPath)) {
    const season = loadJson(seasonPath);
    const opensAt = season.picks_open
      ? `${season.picks_open}T12:00:00.000Z`
      : `${season.year - 1}-11-26T12:00:00.000Z`;
    let exclusiveCutoffAt = `${season.year - 1}-12-05T05:00:00.000Z`;
    if (typeof season.picks_close === "string" && season.picks_close.length > 0) {
      const parsed = new Date(season.picks_close);
      if (!Number.isNaN(parsed.getTime())) {
        // Note: preserves GL27 exclusive midnight ET if configured, else uses ISO UTC
        exclusiveCutoffAt =
          competitionId === "GL27" && season.picks_close === "2026-12-04T23:59:00-05:00"
            ? "2026-12-05T05:00:00.000Z"
            : parsed.toISOString();
      }
    }
    const statements = [
      `INSERT OR IGNORE INTO competitions (
        id, year, title, lifecycle_state, opens_at, exclusive_cutoff_at,
        reveals_at, settlement_date, scoring_rules_json, is_historical,
        audit_head_seq, audit_head_event_id, audit_head_hash, created_at, updated_at
      ) VALUES (
        ${sqlLiteral(competitionId)},
        ${sqlLiteral(season.year)},
        ${sqlLiteral(season.title ?? competitionId)},
        'open',
        ${sqlLiteral(opensAt)},
        ${sqlLiteral(exclusiveCutoffAt)},
        NULL,
        ${sqlLiteral(season.settlement_date ?? null)},
        ${sqlLiteral(JSON.stringify({ source: `seasons/${competitionId}/season.json` }))},
        0,
        0,
        NULL,
        'GENESIS',
        ${sqlLiteral(now)},
        ${sqlLiteral(now)}
      );`,
    ];
    const cats = Array.isArray(season.categories) ? season.categories : [];
    for (let idx = 0; idx < cats.length; idx += 1) {
      const cat = cats[idx];
      const cfg = {};
      if (cat.name) cfg.name = cat.name;
      if (cat.group) cfg.group = cat.group;
      if (Array.isArray(cat.choices)) cfg.choices = cat.choices;
      if (cat.unit) cfg.unit = cat.unit;
      if (Array.isArray(cat.items)) cfg.items = cat.items;
      if (cat.points !== undefined) cfg.points = cat.points;
      if (cat.settles) cfg.settles = cat.settles;
      if (cat.reference_text) cfg.referenceText = cat.reference_text;
      if (cat.date) cfg.date = cat.date;
      statements.push(
        `INSERT OR IGNORE INTO questions (
          competition_id, question_id, prompt, question_type, config_json,
          question_cutoff_at, sort_order, created_at
        ) VALUES (
          ${sqlLiteral(competitionId)},
          ${sqlLiteral(cat.id)},
          ${sqlLiteral(cat.question ?? cat.name ?? cat.id)},
          ${sqlLiteral(cat.type)},
          ${sqlLiteral(JSON.stringify(cfg))},
          NULL,
          ${idx + 1},
          ${sqlLiteral(now)}
        );`,
      );
    }
    return statements;
  }

  return [
    `INSERT OR IGNORE INTO competitions (
      id, year, title, lifecycle_state, opens_at, exclusive_cutoff_at,
      reveals_at, settlement_date, scoring_rules_json, is_historical,
      audit_head_seq, audit_head_event_id, audit_head_hash, created_at, updated_at
    ) VALUES (
      ${sqlLiteral(competitionId)},
      2027,
      ${sqlLiteral(`Competition ${competitionId}`)},
      'open',
      '2026-11-26T12:00:00.000Z',
      '2026-12-05T05:00:00.000Z',
      NULL,
      '2027-12-23',
      '{}',
      0,
      0,
      NULL,
      'GENESIS',
      ${sqlLiteral(now)},
      ${sqlLiteral(now)}
    );`,
  ];
}

function main() {
  const { flags } = parseCliArgs(process.argv.slice(2));
  const rawFile = flags.get("file");
  if (!rawFile) {
    throw new Error("Missing required --file <path> argument.");
  }

  const apply = flags.get("apply") === "true";
  const dryRun = flags.get("dry-run") === "true" || !apply;
  const verifyHistory = flags.get("verify-history") === "true";
  const ensureCompetition = flags.get("ensure-competition") === "true";
  const targetConfig = resolveTargetConfig(flags);

  if (apply) {
    assertProductionWriteAuthorized(flags, targetConfig);
  }

  const rosterData = loadJson(path.resolve(rawFile));
  const competitionId = validateScopedId(
    flags.get("competition") ?? rosterData.competitionId ?? "GL27",
    "competitionId",
  );

  if (!Array.isArray(rosterData.contestants) || rosterData.contestants.length === 0) {
    throw new Error("Roster file must include a non-empty 'contestants' array.");
  }

  const history = verifyHistory ? loadHistoryVerificationData() : null;
  const seenUserIds = new Set();
  const seenEmailsInFile = new Map();
  const normalizedContestants = [];

  for (const rawEntry of rosterData.contestants) {
    const userId = validateScopedId(rawEntry.userId, "userId");
    if (seenUserIds.has(userId)) {
      throw new Error(`Duplicate userId '${userId}' in roster input.`);
    }
    seenUserIds.add(userId);

    const displayName =
      typeof rawEntry.displayName === "string" ? rawEntry.displayName.trim() : "";
    if (!displayName || displayName.length > 120) {
      throw new Error(`Invalid displayName for user '${userId}'.`);
    }

    const fullName =
      rawEntry.fullName === null || rawEntry.fullName === undefined
        ? null
        : typeof rawEntry.fullName === "string" && rawEntry.fullName.trim().length > 0
          ? rawEntry.fullName.trim()
          : null;
    if (fullName && fullName.length > 120) {
      throw new Error(`fullName too long for user '${userId}'.`);
    }

    const rosterRole = rawEntry.rosterRole ?? "participant";
    if (rosterRole !== "participant" && rosterRole !== "admin") {
      throw new Error(`Invalid rosterRole '${rosterRole}' for user '${userId}'.`);
    }

    const isActive = rawEntry.isActive !== false;
    const emailOptIn = rawEntry.emailOptIn !== false;
    const returningFromHistory = rawEntry.returningFromHistory !== false;

    let normalizedEmail = null;
    if (rawEntry.email !== null && rawEntry.email !== undefined) {
      normalizedEmail = validateAndNormalizeEmail(rawEntry.email);
      if (targetConfig.target === "staging" && !isSyntheticEmail(normalizedEmail)) {
        throw new Error(
          `STAGING_PRIVACY_VIOLATION: user '${userId}' contains a non-synthetic email address; staging accepts only .example/.test/.invalid domains.`,
        );
      }
      const priorOwner = seenEmailsInFile.get(normalizedEmail);
      if (priorOwner) {
        throw new Error(
          `EMAIL_CONFLICT: duplicate normalized email shared between '${priorOwner}' and '${userId}' in roster file; refusing silent merge.`,
        );
      }
      seenEmailsInFile.set(normalizedEmail, userId);
    }

    let historySeasons = [];
    if (history) {
      const existsInPlayers = history.historicalPlayers.has(userId);
      historySeasons = history.seasonAppearances.get(userId) ?? [];
      if (returningFromHistory) {
        if (!existsInPlayers || historySeasons.length === 0) {
          throw new Error(
            `HISTORY_VERIFICATION_FAILED: returning contestant '${userId}' was not found in historical records (players.json / GL23-GL26).`,
          );
        }
      } else {
        if (existsInPlayers || historySeasons.length > 0 || history.historyChampions.has(userId)) {
          throw new Error(
            `HISTORY_VERIFICATION_FAILED: new contestant '${userId}' unexpectedly appears in historical records.`,
          );
        }
      }
    }

    normalizedContestants.push({
      userId,
      displayName,
      fullName,
      email: normalizedEmail,
      rosterRole,
      isActive,
      emailOptIn,
      returningFromHistory,
      historySeasons,
    });
  }

  const existingUsers = querySqlRows(
    targetConfig,
    `SELECT id, display_name, full_name, email, email_opt_in, is_active FROM users;`,
  );
  const existingUsersById = new Map();
  const existingUsersByEmail = new Map();
  for (const row of existingUsers) {
    existingUsersById.set(row.id, row);
    if (typeof row.email === "string" && row.email.length > 0) {
      existingUsersByEmail.set(row.email.trim().toLowerCase(), row.id);
    }
  }

  const existingCompetitions = querySqlRows(
    targetConfig,
    `SELECT id, is_historical FROM competitions WHERE id = ${sqlLiteral(competitionId)};`,
  );
  const competitionExists = existingCompetitions.length > 0;
  if (competitionExists && existingCompetitions[0].is_historical === 1) {
    throw new Error(
      `HISTORICAL_COMPETITION_READ_ONLY: refusing roster import into historical competition '${competitionId}'.`,
    );
  }

  const existingParticipants = querySqlRows(
    targetConfig,
    `SELECT participant_id, user_id, display_name, roster_role FROM participants WHERE competition_id = ${sqlLiteral(competitionId)};`,
  );
  const existingParticipantsById = new Map();
  const existingParticipantsByUserId = new Map();
  for (const p of existingParticipants) {
    existingParticipantsById.set(p.participant_id, p);
    if (p.user_id) {
      existingParticipantsByUserId.set(p.user_id, p);
    }
  }

  const now = nowIsoUtcMillis();
  const sqlStatements = [];

  if (!competitionExists) {
    if (ensureCompetition) {
      sqlStatements.push(...buildEnsureCompetitionStatements(competitionId, now));
    } else if (!dryRun) {
      throw new Error(
        `Competition '${competitionId}' does not exist in target DB; re-run with --ensure-competition or create the competition first.`,
      );
    }
  }

  const reportEntries = [];
  for (const entry of normalizedContestants) {
    if (entry.email !== null) {
      const ownerId = existingUsersByEmail.get(entry.email);
      if (ownerId && ownerId !== entry.userId) {
        throw new Error(
          `EMAIL_CONFLICT: email for user '${entry.userId}' is already assigned to existing user '${ownerId}'; refusing silent identity merge.`,
        );
      }
    }

    const existingUser = existingUsersById.get(entry.userId);
    let userAction = "unchanged";
    let emailChanged = false;

    if (!existingUser) {
      userAction = "create";
      emailChanged = entry.email !== null;
      sqlStatements.push(
        `INSERT INTO users (
          id, display_name, full_name, email, email_opt_in, is_active, created_at, updated_at
        ) VALUES (
          ${sqlLiteral(entry.userId)},
          ${sqlLiteral(entry.displayName)},
          ${sqlLiteral(entry.fullName)},
          ${sqlLiteral(entry.email)},
          ${sqlLiteral(entry.emailOptIn)},
          ${sqlLiteral(entry.isActive)},
          ${sqlLiteral(now)},
          ${sqlLiteral(now)}
        );`,
      );
    } else {
      const existingEmailNorm = existingUser.email
        ? String(existingUser.email).trim().toLowerCase()
        : null;
      emailChanged = existingEmailNorm !== entry.email;
      const needsUpdate =
        existingUser.display_name !== entry.displayName ||
        (existingUser.full_name ?? null) !== entry.fullName ||
        emailChanged ||
        Boolean(existingUser.email_opt_in) !== entry.emailOptIn ||
        Boolean(existingUser.is_active) !== entry.isActive;

      if (needsUpdate) {
        userAction = "update";
        sqlStatements.push(
          `UPDATE users
           SET display_name = ${sqlLiteral(entry.displayName)},
               full_name = ${sqlLiteral(entry.fullName)},
               email = ${sqlLiteral(entry.email)},
               email_opt_in = ${sqlLiteral(entry.emailOptIn)},
               is_active = ${sqlLiteral(entry.isActive)},
               updated_at = ${sqlLiteral(now)}
           WHERE id = ${sqlLiteral(entry.userId)};`,
        );
      }
    }

    const existingMembershipByParticipant = existingParticipantsById.get(entry.userId);
    const existingMembershipByUser = existingParticipantsByUserId.get(entry.userId);
    if (
      existingMembershipByUser &&
      existingMembershipByUser.participant_id !== entry.userId
    ) {
      throw new Error(
        `MEMBERSHIP_CONFLICT: user '${entry.userId}' is already enrolled in '${competitionId}' under participant '${existingMembershipByUser.participant_id}'.`,
      );
    }

    let membershipAction = "unchanged";
    if (!existingMembershipByParticipant) {
      membershipAction = "enroll";
      sqlStatements.push(
        `INSERT INTO participants (
          competition_id, participant_id, user_id, display_name, roster_role, created_at
        ) VALUES (
          ${sqlLiteral(competitionId)},
          ${sqlLiteral(entry.userId)},
          ${sqlLiteral(entry.userId)},
          ${sqlLiteral(entry.displayName)},
          ${sqlLiteral(entry.rosterRole)},
          ${sqlLiteral(now)}
        );`,
      );
    } else {
      if (
        existingMembershipByParticipant.user_id &&
        existingMembershipByParticipant.user_id !== entry.userId
      ) {
        throw new Error(
          `MEMBERSHIP_CONFLICT: participant '${entry.userId}' in '${competitionId}' is linked to user '${existingMembershipByParticipant.user_id}'.`,
        );
      }
      if (
        existingMembershipByParticipant.display_name !== entry.displayName ||
        existingMembershipByParticipant.roster_role !== entry.rosterRole ||
        !existingMembershipByParticipant.user_id
      ) {
        membershipAction = "update";
        sqlStatements.push(
          `UPDATE participants
           SET user_id = ${sqlLiteral(entry.userId)},
               display_name = ${sqlLiteral(entry.displayName)},
               roster_role = ${sqlLiteral(entry.rosterRole)}
           WHERE competition_id = ${sqlLiteral(competitionId)}
             AND participant_id = ${sqlLiteral(entry.userId)};`,
        );
      }
    }

    reportEntries.push({
      userId: entry.userId,
      displayName: entry.displayName,
      rosterRole: entry.rosterRole,
      returningFromHistory: entry.returningFromHistory,
      verifiedHistorySeasons: entry.historySeasons,
      hasEmail: entry.email !== null,
      emailChanged,
      userAction,
      membershipAction,
    });
  }

  if (!dryRun) {
    executeSqlScript(targetConfig, sqlStatements);
  }

  // Privacy invariant: NEVER output email addresses or domains in stdout.
  const summary = {
    mode: dryRun ? "dry-run" : "applied",
    target: targetConfig.target,
    competitionId,
    competitionExistsInDb: competitionExists,
    ensureCompetition,
    historyVerified: verifyHistory,
    totalContestants: reportEntries.length,
    statementsPlanned: sqlStatements.length,
    contestants: reportEntries,
  };
  process.stdout.write(`${JSON.stringify(summary, null, 2)}\n`);
}

try {
  main();
} catch (err) {
  const message = err instanceof Error ? err.message : String(err);
  process.stderr.write(`import-roster error: ${message}\n`);
  process.exit(1);
}
