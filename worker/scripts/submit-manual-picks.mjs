#!/usr/bin/env node
/**
 * Audited operator CLI for recording approved manual / off-site predictions
 * (for example, a contestant's paper ballot approved by the commissioner).
 *
 *   node scripts/submit-manual-picks.mjs \
 *     --file ~/.config/gentlemens-lunch/<season>-<player>-manual-picks.private.json \
 *     --actor <admin-id> \
 *     [--sqlite <path> | --target local|staging|production] \
 *     [--apply] [--confirm-production --time-travel-bookmark <bookmark>]
 *
 * Dry run by default. Enforces:
 *   - Input file MUST reside outside the Git repository (private picks never enter Git).
 *   - Migration 0007_operator_manual_entry.sql must be applied.
 *   - Competition must be non-historical and in 'open' or 'locked' state (never 'revealed', 'settling', 'final', or 'draft').
 *   - Actor must be an active enrolled 'admin' and MUST NOT equal target participantId.
 *   - Target participant must be active and enrolled in the competition.
 *   - Every answer is validated and canonicalized identically to worker/src/validation.ts.
 *   - Fails closed if any target question already has a committed prediction for this contestant.
 *   - Writes audit_events + competition head + prediction_versions + effective_predictions + idempotency_records
 *     atomically with action_kind='admin_submit', action_type='prediction.admin_submitted',
 *     actor_role='admin', identity_assurance='verified_operator', and verifies the audit chain.
 *   - Never prints answer values or email addresses to stdout or stderr.
 */
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { computeAuditEventHash, verifyCompetitionAuditChain } from "./_audit-chain.mjs";
import {
  assertProductionWriteAuthorized,
  canonicalJson,
  executeSqlScript,
  extractEmailLikeStrings,
  isPathInsideRepo,
  nowIsoUtcMillis,
  parseCliArgs,
  querySqlRows,
  resolveTargetConfig,
  sqlLiteral,
  validateScopedId,
} from "./_db-cli.mjs";

const IDEMPOTENCY_KEY_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;
const ISO_DATE_PATTERN = /^(\d{4})-(\d{2})-(\d{2})$/;
const MAX_NUMERIC_PREDICTION_ABS = 1e12;
const MAX_BATCH_SUBMISSIONS = 100;

const FORBIDDEN_SECRET_PATTERNS = [
  "claim_code",
  "claimcode",
  "session_secret",
  "sessionsecret",
  "session_token",
  "sessiontoken",
  "private_key",
  "privatekey",
  "password",
  "bearer ",
  "set-cookie",
  "cookie:",
  "authorization:",
];

function sha256Hex(text) {
  return crypto.createHash("sha256").update(text, "utf8").digest("hex");
}

function assertNoSecretOrEmail(value, label) {
  if (value === null || value === undefined) return;
  if (typeof value === "string") {
    const lowered = value.toLowerCase();
    for (const forbidden of FORBIDDEN_SECRET_PATTERNS) {
      if (lowered.includes(forbidden)) {
        throw new Error(`SECRET_MATERIAL_FORBIDDEN: '${label}' contains a forbidden credential or session marker.`);
      }
    }
    if (extractEmailLikeStrings(value).length > 0) {
      throw new Error(`INVALID_INPUT: '${label}' must not contain an email address.`);
    }
    return;
  }
  if (Array.isArray(value)) {
    for (const item of value) assertNoSecretOrEmail(item, label);
    return;
  }
  if (typeof value === "object") {
    for (const [k, v] of Object.entries(value)) {
      assertNoSecretOrEmail(k, label);
      assertNoSecretOrEmail(v, label);
    }
  }
}

function validateRequiredText(raw, fieldName, minLen, maxLen) {
  if (typeof raw !== "string") {
    throw new Error(`INVALID_INPUT: '${fieldName}' must be a non-empty string.`);
  }
  const trimmed = raw.trim();
  if (trimmed.length < minLen || trimmed.length > maxLen) {
    throw new Error(`INVALID_INPUT: '${fieldName}' must be between ${minLen} and ${maxLen} characters.`);
  }
  assertNoSecretOrEmail(trimmed, fieldName);
  return trimmed;
}

function validateIdempotencyKey(raw) {
  if (typeof raw !== "string" || !IDEMPOTENCY_KEY_PATTERN.test(raw)) {
    throw new Error("INVALID_INPUT: 'idempotencyKey' must be 1-128 safe ASCII token characters.");
  }
  assertNoSecretOrEmail(raw, "idempotencyKey");
  return raw;
}

function isValidCalendarDate(isoDate) {
  const match = ISO_DATE_PATTERN.exec(isoDate);
  if (!match) return false;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (month < 1 || month > 12 || day < 1 || day > 31) return false;
  const utc = new Date(Date.UTC(year, month - 1, day));
  return utc.getUTCFullYear() === year && utc.getUTCMonth() === month - 1 && utc.getUTCDate() === day;
}

export function validateAndCanonicalizeAnswer(questionType, config, rawAnswer, questionId) {
  assertNoSecretOrEmail(rawAnswer, `answer(${questionId})`);
  if (typeof rawAnswer !== "object" || rawAnswer === null || Array.isArray(rawAnswer)) {
    throw new Error(`INVALID_INPUT: answer for '${questionId}' must be a typed object.`);
  }
  const allowedKeys = rawAnswer.kind === "ranking" ? ["kind", "order"] : ["kind", "value"];
  for (const key of Object.keys(rawAnswer)) {
    if (!allowedKeys.includes(key)) {
      throw new Error(`INVALID_INPUT: unexpected property '${key}' in answer for '${questionId}'.`);
    }
  }
  switch (questionType) {
    case "winner_runnerup":
    case "exact": {
      if (rawAnswer.kind !== "text" || typeof rawAnswer.value !== "string") {
        throw new Error(`INVALID_INPUT: question '${questionId}' (${questionType}) requires a text answer.`);
      }
      const trimmed = rawAnswer.value.trim();
      if (trimmed.length === 0 || trimmed.length > 200) {
        throw new Error(`INVALID_INPUT: text answer for '${questionId}' must be 1-200 characters.`);
      }
      let normalizedValue = trimmed;
      if (Array.isArray(config.choices) && config.choices.length > 0) {
        const matched = config.choices.find((c) => c.toLowerCase() === trimmed.toLowerCase());
        if (!matched) {
          throw new Error(`INVALID_INPUT: submitted choice for '${questionId}' is not among allowed options.`);
        }
        normalizedValue = matched;
      }
      const answer = { kind: "text", value: normalizedValue };
      return { answer, canonicalValueJson: canonicalJson(answer) };
    }
    case "closest": {
      if (config.unit === "date") {
        if (rawAnswer.kind !== "date" || typeof rawAnswer.value !== "string") {
          throw new Error(`INVALID_INPUT: date question '${questionId}' requires a 'date' answer.`);
        }
        const trimmed = rawAnswer.value.trim();
        if (!isValidCalendarDate(trimmed)) {
          throw new Error(`INVALID_INPUT: date answer for '${questionId}' must be a valid YYYY-MM-DD calendar date.`);
        }
        const answer = { kind: "date", value: trimmed };
        return { answer, canonicalValueJson: canonicalJson(answer) };
      }
      if (
        rawAnswer.kind !== "number" ||
        typeof rawAnswer.value !== "number" ||
        !Number.isFinite(rawAnswer.value) ||
        Math.abs(rawAnswer.value) > MAX_NUMERIC_PREDICTION_ABS
      ) {
        throw new Error(`INVALID_INPUT: numeric question '${questionId}' requires a finite number within bounds.`);
      }
      const normalizedNumber = Object.is(rawAnswer.value, -0) ? 0 : rawAnswer.value;
      const answer = { kind: "number", value: normalizedNumber };
      return { answer, canonicalValueJson: canonicalJson(answer) };
    }
    case "ranking": {
      if (rawAnswer.kind !== "ranking" || !Array.isArray(rawAnswer.order)) {
        throw new Error(`INVALID_INPUT: ranking question '${questionId}' requires an ordered list of items.`);
      }
      const expectedItems = config.items;
      if (!Array.isArray(expectedItems) || expectedItems.length === 0) {
        throw new Error(`INVALID_INPUT: ranking question '${questionId}' is missing configured items.`);
      }
      if (rawAnswer.order.length !== expectedItems.length) {
        throw new Error(`INVALID_INPUT: ranking answer for '${questionId}' must include every configured item once.`);
      }
      const canonicalByLower = new Map(expectedItems.map((item) => [item.toLowerCase(), item]));
      const seen = new Set();
      const normalizedOrder = [];
      for (const rawItem of rawAnswer.order) {
        if (typeof rawItem !== "string") {
          throw new Error(`INVALID_INPUT: ranking entries for '${questionId}' must be strings.`);
        }
        const canonical = canonicalByLower.get(rawItem.trim().toLowerCase());
        if (!canonical || seen.has(canonical)) {
          throw new Error(`INVALID_INPUT: ranking answer for '${questionId}' must be an exact permutation of configured items.`);
        }
        seen.add(canonical);
        normalizedOrder.push(canonical);
      }
      const answer = { kind: "ranking", order: normalizedOrder };
      return { answer, canonicalValueJson: canonicalJson(answer) };
    }
    default:
      throw new Error(`INVALID_INPUT: unsupported question type '${questionType}' for '${questionId}'.`);
  }
}

function computeRequestFingerprint(input) {
  const payload = {
    domain: "gentlemens-lunch.idempotency.v1",
    competitionId: input.competitionId,
    actorId: input.actorId,
    actorRole: input.actorRole,
    participantId: input.participantId,
    questionId: input.questionId,
    actionKind: input.actionKind,
    expectedVersion: input.expectedVersion,
    canonicalValueJson: input.canonicalValueJson,
    reason: input.reason,
    evidenceRef: input.evidenceRef,
  };
  if (input.batchDigest !== undefined) {
    payload.batchDigest = input.batchDigest;
  }
  return sha256Hex(canonicalJson(payload));
}

function main() {
  const { flags } = parseCliArgs(process.argv.slice(2));
  const rawFile = flags.get("file");
  const rawActor = flags.get("actor");
  if (!rawFile || !rawActor) {
    throw new Error(
      "Usage: submit-manual-picks.mjs --file <private-json-outside-repo> --actor <admin-id> " +
        "[--competition <ID>] [--player <ID>] [--approved-by <name>] [--reason <text>] " +
        "[--evidence-ref <ref>] [--idempotency-key <key>] [--apply] " +
        "[--sqlite <path> | --target local|staging|production] " +
        "[--confirm-production --time-travel-bookmark <bookmark>]",
    );
  }

  const absFile = path.resolve(rawFile);
  if (isPathInsideRepo(absFile)) {
    throw new Error(
      "PRIVACY_VIOLATION: manual picks file must reside outside the Git repository (for example, ~/.config/gentlemens-lunch/).",
    );
  }
  if (!fs.existsSync(absFile)) {
    throw new Error(`Manual picks file not found: '${absFile}'.`);
  }

  let payload;
  try {
    payload = JSON.parse(fs.readFileSync(absFile, "utf8"));
  } catch {
    throw new Error("INVALID_INPUT: manual picks file is not valid JSON.");
  }
  if (typeof payload !== "object" || payload === null || Array.isArray(payload)) {
    throw new Error("INVALID_INPUT: manual picks file must contain a JSON object.");
  }

  const competitionId = validateScopedId(flags.get("competition") ?? payload.competitionId, "competitionId");
  const participantId = validateScopedId(flags.get("player") ?? payload.participantId, "participantId");
  const actorId = validateScopedId(rawActor, "actor");
  if (actorId === participantId) {
    throw new Error(
      "UNAUTHORIZED: administrators may not manually enter their own predictions; peer administrator execution is required.",
    );
  }

  const approvedBy = validateRequiredText(flags.get("approved-by") ?? payload.approvedBy, "approvedBy", 1, 120);
  const reason = validateRequiredText(flags.get("reason") ?? payload.reason, "reason", 4, 500);
  const evidenceRef = validateRequiredText(flags.get("evidence-ref") ?? payload.evidenceRef, "evidenceRef", 1, 256);
  const batchIdempotencyKey = validateIdempotencyKey(flags.get("idempotency-key") ?? payload.idempotencyKey);

  if (!Array.isArray(payload.submissions) || payload.submissions.length === 0) {
    throw new Error("INVALID_INPUT: 'submissions' must be a non-empty array.");
  }
  if (payload.submissions.length > MAX_BATCH_SUBMISSIONS) {
    throw new Error(`INVALID_INPUT: 'submissions' exceeds maximum of ${MAX_BATCH_SUBMISSIONS} items.`);
  }

  const apply = flags.get("apply") === "true";
  const targetConfig = resolveTargetConfig(flags);
  if (apply) {
    assertProductionWriteAuthorized(flags, targetConfig);
  }

  // Ensure migration 0007 is present before inspecting or writing.
  const pvSchema = querySqlRows(
    targetConfig,
    "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'prediction_versions';",
  )[0];
  if (!pvSchema || !String(pvSchema.sql).includes("'admin_submit'")) {
    throw new Error(
      "MISSING_MIGRATION_0007: migration 0007_operator_manual_entry.sql must be applied before recording manual entries.",
    );
  }

  const comp = querySqlRows(
    targetConfig,
    `SELECT id, lifecycle_state, opens_at, exclusive_cutoff_at, reveals_at, is_historical,
            audit_head_seq, audit_head_event_id, audit_head_hash
     FROM competitions WHERE id = ${sqlLiteral(competitionId)};`,
  )[0];
  if (!comp) {
    throw new Error(`NOT_FOUND: competition '${competitionId}' does not exist.`);
  }
  if (comp.is_historical === 1) {
    throw new Error(`COMPETITION_NOT_OPEN: historical competition '${competitionId}' is read-only.`);
  }
  if (comp.lifecycle_state !== "open" && comp.lifecycle_state !== "locked") {
    throw new Error(
      `COMPETITION_NOT_OPEN: manual entry is permitted only in 'open' or 'locked' state (current: '${comp.lifecycle_state}').`,
    );
  }

  const actorRow = querySqlRows(
    targetConfig,
    `SELECT p.participant_id, p.roster_role, u.is_active
     FROM participants p JOIN users u ON u.id = p.user_id
     WHERE p.competition_id = ${sqlLiteral(competitionId)} AND p.participant_id = ${sqlLiteral(actorId)};`,
  )[0];
  if (!actorRow || actorRow.is_active !== 1 || actorRow.roster_role !== "admin") {
    throw new Error(
      `UNAUTHORIZED: actor '${actorId}' must be an active enrolled administrator in '${competitionId}'.`,
    );
  }

  const targetRow = querySqlRows(
    targetConfig,
    `SELECT p.participant_id, p.display_name, u.is_active
     FROM participants p JOIN users u ON u.id = p.user_id
     WHERE p.competition_id = ${sqlLiteral(competitionId)} AND p.participant_id = ${sqlLiteral(participantId)};`,
  )[0];
  if (!targetRow) {
    throw new Error(`NOT_FOUND: participant '${participantId}' is not enrolled in '${competitionId}'.`);
  }
  if (targetRow.is_active !== 1) {
    throw new Error(`UNAUTHORIZED: participant '${participantId}' account is inactive.`);
  }

  const questionRows = querySqlRows(
    targetConfig,
    `SELECT question_id, question_type, config_json, sort_order
     FROM questions
     WHERE competition_id = ${sqlLiteral(competitionId)}
     ORDER BY sort_order ASC, question_id ASC;`,
  );
  const questionMap = new Map(questionRows.map((q) => [q.question_id, q]));

  const seenQuestions = new Set();
  const normalizedItems = [];
  const batchKeyDigest = sha256Hex(
    canonicalJson({
      domain: "gentlemens-lunch.manual-batch-key.v1",
      competitionId,
      actorId,
      participantId,
      idempotencyKey: batchIdempotencyKey,
    }),
  ).slice(0, 24);

  for (const rawItem of payload.submissions) {
    if (typeof rawItem !== "object" || rawItem === null || Array.isArray(rawItem)) {
      throw new Error("INVALID_INPUT: each submission entry must be an object.");
    }
    const questionId = validateScopedId(rawItem.questionId, "questionId");
    if (seenQuestions.has(questionId)) {
      throw new Error(`INVALID_INPUT: duplicate question '${questionId}' in manual picks file.`);
    }
    seenQuestions.add(questionId);
    const q = questionMap.get(questionId);
    if (!q) {
      throw new Error(`NOT_FOUND: question '${questionId}' does not exist in '${competitionId}'.`);
    }
    const config = JSON.parse(q.config_json || "{}");
    const { canonicalValueJson } = validateAndCanonicalizeAnswer(
      q.question_type,
      config,
      rawItem.answer,
      questionId,
    );
    normalizedItems.push({
      questionId,
      sortOrder: q.sort_order,
      canonicalValueJson,
      itemIdempotencyKey: `m:${batchKeyDigest}:${questionId}`,
      requestFingerprint: "",
    });
  }

  normalizedItems.sort((a, b) => a.sortOrder - b.sortOrder || a.questionId.localeCompare(b.questionId));

  const batchDigest = sha256Hex(
    canonicalJson(
      normalizedItems
        .map((item) => [item.questionId, item.canonicalValueJson])
        .sort(([qa], [qb]) => qa.localeCompare(qb)),
    ),
  );

  for (const item of normalizedItems) {
    item.requestFingerprint = computeRequestFingerprint({
      competitionId,
      actorId,
      actorRole: "admin",
      participantId,
      questionId: item.questionId,
      actionKind: "admin_submit",
      expectedVersion: 0,
      canonicalValueJson: item.canonicalValueJson,
      reason,
      evidenceRef,
      batchDigest,
    });
  }

  // Check for existing idempotent replay first.
  const keyRangeStart = `m:${batchKeyDigest}:`;
  const keyRangeEnd = `m:${batchKeyDigest};`;
  const existingIdem = querySqlRows(
    targetConfig,
    `SELECT idempotency_key, request_fingerprint, participant_id, question_id, resulting_version_id, audit_event_id, recorded_at
     FROM idempotency_records
     WHERE competition_id = ${sqlLiteral(competitionId)}
       AND actor_id = ${sqlLiteral(actorId)}
       AND idempotency_key >= ${sqlLiteral(keyRangeStart)}
       AND idempotency_key < ${sqlLiteral(keyRangeEnd)};`,
  );
  if (existingIdem.length > 0) {
    if (existingIdem.length !== normalizedItems.length) {
      throw new Error("IDEMPOTENCY_CONFLICT: batch idempotencyKey was already used for a different set of questions.");
    }
    const byKey = new Map(existingIdem.map((r) => [r.idempotency_key, r]));
    for (const item of normalizedItems) {
      const match = byKey.get(item.itemIdempotencyKey);
      if (!match || match.request_fingerprint !== item.requestFingerprint) {
        throw new Error("IDEMPOTENCY_CONFLICT: batch idempotencyKey was already used for a different payload.");
      }
    }
    const record = {
      competitionId,
      participantId,
      actorId,
      approvedBy,
      reason,
      evidenceRef,
      idempotencyKey: batchIdempotencyKey,
      questionCount: normalizedItems.length,
      recordedAt: existingIdem[0].recorded_at,
      target: targetConfig.target,
    };
    process.stdout.write(`${JSON.stringify({ ok: true, mode: "replayed", record }, null, 2)}\n`);
    return;
  }

  // Fail closed if any target question already has an effective prediction for this contestant.
  const existingEff = querySqlRows(
    targetConfig,
    `SELECT question_id, current_version_number
     FROM effective_predictions
     WHERE competition_id = ${sqlLiteral(competitionId)}
       AND participant_id = ${sqlLiteral(participantId)};`,
  );
  const existingSet = new Set(existingEff.map((r) => r.question_id));
  const conflicts = normalizedItems.filter((item) => existingSet.has(item.questionId)).map((i) => i.questionId);
  if (conflicts.length > 0) {
    throw new Error(
      `EXISTING_PREDICTION: participant '${participantId}' already has committed predictions for question(s): ${conflicts.join(", ")}. Manual entry only creates initial (version 1) picks; use an evidenced admin repair to amend an existing pick.`,
    );
  }

  const missingCompetitionQuestions = questionRows
    .map((q) => q.question_id)
    .filter((qid) => !seenQuestions.has(qid));

  const now = nowIsoUtcMillis();
  const identityAssurance = "verified_operator";
  let headSeq = comp.audit_head_seq;
  let headEventId = comp.audit_head_event_id;
  let headHash = comp.audit_head_hash;
  const statements = [];

  for (const item of normalizedItems) {
    const newVersionId = `pv_${crypto.randomUUID()}`;
    const auditEventId = `evt_${crypto.randomUUID()}`;
    const requestId = `req_${crypto.randomUUID()}`;
    const nextSeq = headSeq + 1;

    const eventHash = computeAuditEventHash({
      schema_version: 1,
      id: auditEventId,
      competition_id: competitionId,
      sequence_number: nextSeq,
      action_type: "prediction.admin_submitted",
      actor_id: actorId,
      actor_role: "admin",
      identity_assurance: identityAssurance,
      participant_id: participantId,
      question_id: item.questionId,
      server_timestamp: now,
      previous_version_id: null,
      new_version_id: newVersionId,
      previous_version_number: 0,
      new_version_number: 1,
      before_value_json: null,
      after_value_json: item.canonicalValueJson,
      reason,
      evidence_ref: evidenceRef,
      request_id: requestId,
      idempotency_key: item.itemIdempotencyKey,
      previous_event_id: headEventId,
      previous_event_hash: headHash,
    });

    statements.push(
      `INSERT INTO audit_events (
         id, schema_version, competition_id, sequence_number, action_type,
         actor_id, actor_role, identity_assurance, participant_id, question_id,
         server_timestamp, previous_version_id, new_version_id,
         previous_version_number, new_version_number,
         before_value_json, after_value_json, reason, evidence_ref,
         request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash
       ) VALUES (
         ${sqlLiteral(auditEventId)}, 1, ${sqlLiteral(competitionId)}, ${nextSeq}, 'prediction.admin_submitted',
         ${sqlLiteral(actorId)}, 'admin', ${sqlLiteral(identityAssurance)}, ${sqlLiteral(participantId)}, ${sqlLiteral(item.questionId)},
         ${sqlLiteral(now)}, NULL, ${sqlLiteral(newVersionId)},
         0, 1,
         NULL, ${sqlLiteral(item.canonicalValueJson)}, ${sqlLiteral(reason)}, ${sqlLiteral(evidenceRef)},
         ${sqlLiteral(requestId)}, ${sqlLiteral(item.itemIdempotencyKey)}, ${sqlLiteral(headEventId)}, ${sqlLiteral(headHash)}, ${sqlLiteral(eventHash)}
       );`,
      `UPDATE competitions
       SET audit_head_seq = ${nextSeq},
           audit_head_event_id = ${sqlLiteral(auditEventId)},
           audit_head_hash = ${sqlLiteral(eventHash)},
           updated_at = ${sqlLiteral(now)}
       WHERE id = ${sqlLiteral(competitionId)};`,
      `INSERT INTO prediction_versions (
         id, competition_id, participant_id, question_id, version_number,
         action_kind, value_json, previous_version_id, audit_event_id,
         created_at, created_by_actor_id, created_by_role, identity_assurance, request_id
       ) VALUES (
         ${sqlLiteral(newVersionId)}, ${sqlLiteral(competitionId)}, ${sqlLiteral(participantId)}, ${sqlLiteral(item.questionId)}, 1,
         'admin_submit', ${sqlLiteral(item.canonicalValueJson)}, NULL, ${sqlLiteral(auditEventId)},
         ${sqlLiteral(now)}, ${sqlLiteral(actorId)}, 'admin', ${sqlLiteral(identityAssurance)}, ${sqlLiteral(requestId)}
       );`,
      `INSERT INTO effective_predictions (
         competition_id, participant_id, question_id,
         current_version_number, current_version_id, original_version_id,
         last_audit_event_id, updated_at
       ) VALUES (
         ${sqlLiteral(competitionId)}, ${sqlLiteral(participantId)}, ${sqlLiteral(item.questionId)},
         1, ${sqlLiteral(newVersionId)}, ${sqlLiteral(newVersionId)},
         ${sqlLiteral(auditEventId)}, ${sqlLiteral(now)}
       );`,
      `INSERT INTO idempotency_records (
         competition_id, actor_id, idempotency_key, request_id,
         request_fingerprint, action_kind, participant_id, question_id,
         resulting_version_id, resulting_version_number, audit_event_id, recorded_at
       ) VALUES (
         ${sqlLiteral(competitionId)}, ${sqlLiteral(actorId)}, ${sqlLiteral(item.itemIdempotencyKey)}, ${sqlLiteral(requestId)},
         ${sqlLiteral(item.requestFingerprint)}, 'admin_submit', ${sqlLiteral(participantId)}, ${sqlLiteral(item.questionId)},
         ${sqlLiteral(newVersionId)}, 1, ${sqlLiteral(auditEventId)}, ${sqlLiteral(now)}
       );`,
    );

    headSeq = nextSeq;
    headEventId = auditEventId;
    headHash = eventHash;
  }

  const record = {
    competitionId,
    competitionState: comp.lifecycle_state,
    participantId,
    actorId,
    approvedBy,
    reason,
    evidenceRef,
    idempotencyKey: batchIdempotencyKey,
    questionCount: normalizedItems.length,
    totalCompetitionQuestions: questionRows.length,
    missingCompetitionQuestions,
    existingParticipantCount: existingEff.length,
    at: now,
    target: targetConfig.target,
    recoveryBookmark: flags.get("time-travel-bookmark") ?? null,
    auditHeadSeqBefore: comp.audit_head_seq,
    auditHeadSeqAfter: headSeq,
  };

  if (!apply) {
    process.stdout.write(`${JSON.stringify({ ok: true, mode: "dry-run", record }, null, 2)}\n`);
    return;
  }

  executeSqlScript(targetConfig, statements);

  const afterComp = querySqlRows(
    targetConfig,
    `SELECT audit_head_seq, audit_head_event_id, audit_head_hash
     FROM competitions WHERE id = ${sqlLiteral(competitionId)};`,
  )[0];
  if (
    !afterComp ||
    afterComp.audit_head_seq !== headSeq ||
    afterComp.audit_head_event_id !== headEventId ||
    afterComp.audit_head_hash !== headHash
  ) {
    throw new Error("POST_WRITE_VERIFICATION_FAILED: competition audit head does not match committed batch.");
  }

  const afterEff = querySqlRows(
    targetConfig,
    `SELECT count(*) AS total FROM effective_predictions
     WHERE competition_id = ${sqlLiteral(competitionId)} AND participant_id = ${sqlLiteral(participantId)};`,
  )[0];
  const expectedCount = existingEff.length + normalizedItems.length;
  if ((afterEff?.total ?? 0) !== expectedCount) {
    throw new Error(
      `POST_WRITE_VERIFICATION_FAILED: expected ${expectedCount} effective predictions for '${participantId}', found ${afterEff?.total ?? 0}.`,
    );
  }

  // Full audit-chain replay is run automatically on local/sqlite targets (or when --verify-audit-chain
  // is explicitly requested), avoiding reading other contestants' unrevealed answers on remote production.
  let auditChainValid = null;
  if (targetConfig.target === "sqlite" || targetConfig.target === "local" || flags.get("verify-audit-chain") === "true") {
    const chainErrors = verifyCompetitionAuditChain(targetConfig, competitionId);
    if (chainErrors.length > 0) {
      throw new Error(`AUDIT_CHAIN_VERIFICATION_FAILED: ${chainErrors.join("; ")}`);
    }
    auditChainValid = true;
  }

  process.stdout.write(
    `${JSON.stringify(
      {
        ok: true,
        mode: "applied",
        record,
        verified: {
          auditHeadMatched: true,
          ...(auditChainValid !== null ? { auditChainValid } : {}),
          participantEffectiveCount: afterEff?.total ?? 0,
          auditHeadSeq: afterComp.audit_head_seq,
        },
      },
      null,
      2,
    )}\n`,
  );
}

if (import.meta.url === `file://${process.argv[1]}`) {
  try {
    main();
  } catch (err) {
    // Sanitize stderr: never dump raw SQL or pick payloads if sqlite3/wrangler errored.
    const msg = err instanceof Error ? err.message : String(err);
    const safeMsg = msg.includes("INSERT INTO") || msg.includes("VALUES (")
      ? "Database transaction failed and was rolled back (check audit chain contention or constraints)."
      : msg;
    process.stderr.write(`submit-manual-picks error: ${safeMsg}\n`);
    process.exit(1);
  }
}
