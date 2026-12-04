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
  const archiveIndexPath = path.join(REPO_ROOT, "archive", "historical-data", "index.json");
  let historicalPlayers;
  const seasonAppearances = new Map();
  if (fs.existsSync(archiveIndexPath)) {
    const archIdx = loadJson(archiveIndexPath);
    if (Array.isArray(archIdx.permanent_historical_users)) {
      historicalPlayers = new Set(archIdx.permanent_historical_users);
    } else {
      const playersRaw = loadJson(path.join(REPO_ROOT, "players.json"));
      const gl27Only = new Set(archIdx.gl27_only_users ?? ["mike"]);
      historicalPlayers = new Set(
        Object.keys(playersRaw).filter((k) => !k.startsWith("_") && !gl27Only.has(k)),
      );
    }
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
    const playersRaw = loadJson(path.join(REPO_ROOT, "players.json"));
    historicalPlayers = new Set(
      Object.keys(playersRaw).filter((k) => !k.startsWith("_") && k !== "mike"),
    );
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

function validateIsoUtcMillis(raw, fieldName) {
  if (typeof raw !== "string" || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(raw)) {
    throw new Error(
      `Invalid '${fieldName}'; expected canonical UTC timestamp YYYY-MM-DDTHH:MM:SS.SSSZ.`,
    );
  }
  const parsed = Date.parse(raw);
  if (Number.isNaN(parsed) || new Date(parsed).toISOString() !== raw) {
    throw new Error(`Invalid calendar instant in '${fieldName}'.`);
  }
  return raw;
}

function buildEnsureCompetitionStatements(
  competitionId,
  now,
  { seasonSource = competitionId, exclusiveCutoffOverride = null, titleOverride = null } = {},
) {
  const seasonPath = path.join(REPO_ROOT, "seasons", seasonSource, "season.json");
  if (fs.existsSync(seasonPath)) {
    const season = loadJson(seasonPath);
    const opensAt = season.picks_open
      ? `${season.picks_open}T12:00:00.000Z`
      : `${season.year - 1}-11-26T12:00:00.000Z`;
    let exclusiveCutoffAt = `${season.year - 1}-12-05T04:59:00.000Z`;
    let cutoffDiscrepancyNote = null;

    if (typeof season.picks_close === "string" && season.picks_close.length > 0) {
      const parsed = new Date(season.picks_close);
      if (!Number.isNaN(parsed.getTime())) {
        exclusiveCutoffAt = parsed.toISOString();
      }
      if (/T23:59:00([+-]\d{2}:\d{2}|Z)$/.test(season.picks_close)) {
        cutoffDiscrepancyNote =
          `Authoritative seasons/${seasonSource}/season.json sets picks_close='${season.picks_close}' ` +
          `(${exclusiveCutoffAt}), which is 1 minute earlier than exclusive midnight ET ` +
          `(2026-12-05T05:00:00.000Z). Preserved unmodified unless maintainer explicitly passes ` +
          `--exclusive-cutoff.`;
      }
    }

    if (exclusiveCutoffOverride) {
      exclusiveCutoffAt = validateIsoUtcMillis(exclusiveCutoffOverride, "exclusive-cutoff");
    }

    const compTitle =
      titleOverride ??
      (competitionId === seasonSource
        ? (season.title ?? competitionId)
        : `${season.title ?? seasonSource} (${competitionId})`);

    const statements = [
      `INSERT OR IGNORE INTO competitions (
        id, year, title, lifecycle_state, opens_at, exclusive_cutoff_at,
        reveals_at, settlement_date, scoring_rules_json, is_historical,
        audit_head_seq, audit_head_event_id, audit_head_hash, created_at, updated_at
      ) VALUES (
        ${sqlLiteral(competitionId)},
        ${sqlLiteral(season.year)},
        ${sqlLiteral(compTitle)},
        'open',
        ${sqlLiteral(opensAt)},
        ${sqlLiteral(exclusiveCutoffAt)},
        NULL,
        ${sqlLiteral(season.settlement_date ?? null)},
        ${sqlLiteral(JSON.stringify({ source: `seasons/${seasonSource}/season.json` }))},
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
      if (cat.reference !== undefined) cfg.reference = cat.reference;
      if (cat.reference_text) cfg.referenceText = cat.reference_text;
      if (cat.date) cfg.date = cat.date;
      if (cat.live && typeof cat.live === "object") cfg.live = cat.live;
      if (cat.aliases && typeof cat.aliases === "object" && !Array.isArray(cat.aliases)) cfg.aliases = cat.aliases;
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
    return {
      statements,
      questionCount: cats.length,
      exclusiveCutoffAt,
      cutoffDiscrepancyNote,
    };
  }

  const fallbackCutoff = exclusiveCutoffOverride
    ? validateIsoUtcMillis(exclusiveCutoffOverride, "exclusive-cutoff")
    : "2026-12-05T05:00:00.000Z";

  return {
    statements: [
      `INSERT OR IGNORE INTO competitions (
        id, year, title, lifecycle_state, opens_at, exclusive_cutoff_at,
        reveals_at, settlement_date, scoring_rules_json, is_historical,
        audit_head_seq, audit_head_event_id, audit_head_hash, created_at, updated_at
      ) VALUES (
        ${sqlLiteral(competitionId)},
        2027,
        ${sqlLiteral(titleOverride ?? `Competition ${competitionId}`)},
        'open',
        '2026-11-26T12:00:00.000Z',
        ${sqlLiteral(fallbackCutoff)},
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
    ],
    questionCount: 0,
    exclusiveCutoffAt: fallbackCutoff,
    cutoffDiscrepancyNote: null,
  };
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
  const seasonSource = flags.get("season-source")
    ? validateScopedId(flags.get("season-source"), "seasonSource")
    : competitionId;
  const exclusiveCutoffOverride = flags.get("exclusive-cutoff") ?? null;
  const titleOverride = flags.get("title") ?? null;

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
    // Email consent must be explicit; a missing or non-boolean value is never treated as consent.
    if (typeof rawEntry.emailOptIn !== "boolean") {
      throw new Error(
        `EMAIL_CONSENT_REQUIRED: user '${userId}' must set 'emailOptIn' to true or false.`,
      );
    }
    const emailOptIn = rawEntry.emailOptIn;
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
  let competitionSeedInfo = null;

  if (!competitionExists) {
    if (ensureCompetition) {
      competitionSeedInfo = buildEnsureCompetitionStatements(competitionId, now, {
        seasonSource,
        exclusiveCutoffOverride,
        titleOverride,
      });
      sqlStatements.push(...competitionSeedInfo.statements);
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
    seasonSource,
    competitionExistsInDb: competitionExists,
    ensureCompetition,
    questionsPlanned: competitionSeedInfo ? competitionSeedInfo.questionCount : 0,
    exclusiveCutoffAt: competitionSeedInfo ? competitionSeedInfo.exclusiveCutoffAt : null,
    cutoffDiscrepancyNote: competitionSeedInfo ? competitionSeedInfo.cutoffDiscrepancyNote : null,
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
