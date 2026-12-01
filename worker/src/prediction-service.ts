import {
  type AuthenticatedActor,
  isVerifiedLocalTestRuntime,
  requireAuthenticatedActor,
} from "./auth.js";
import { computeAuditEventHash, computeRequestFingerprint } from "./canonical-hash.js";
import { MutationError } from "./errors.js";
import type {
  ActorRole,
  AuditActionType,
  Clock,
  CompetitionLifecycleState,
  EffectivePredictionRecord,
  IdGenerator,
  MutationReceipt,
  MutationResult,
  PredictionActionKind,
  PredictionAnswer,
  PredictionVersionRecord,
  QuestionType,
  RedactedActivityEvent,
} from "./types.js";
import {
  parseQuestionConfig,
  validateAndCanonicalizeAnswer,
  validateExpectedVersion,
  validateIdempotencyKey,
  validateIsoUtcMillisTimestamp,
  validateRequiredNonEmptyText,
  validateScopedId,
} from "./validation.js";

export interface SubmitOrReviseCommand {
  readonly competitionId: string;
  readonly participantId: string;
  readonly questionId: string;
  readonly expectedVersion: number;
  readonly answer: PredictionAnswer;
  readonly idempotencyKey: string;
}

export interface WithdrawPredictionCommand {
  readonly competitionId: string;
  readonly participantId: string;
  readonly questionId: string;
  readonly expectedVersion: number;
  readonly idempotencyKey: string;
}

export interface AdminRepairPredictionCommand {
  readonly competitionId: string;
  readonly participantId: string;
  readonly questionId: string;
  readonly expectedVersion: number;
  readonly answer: PredictionAnswer | null;
  readonly reason: string;
  readonly evidenceRef: string;
  readonly idempotencyKey: string;
}

export interface AuditedPredictionServiceOptions {
  readonly db: D1Database;
  readonly environment: string;
  readonly clock?: Clock;
  readonly idGenerator?: IdGenerator;
  readonly maxAuditChainRetries?: number;
}

interface RawCompetitionRow {
  readonly id: string;
  readonly lifecycle_state: CompetitionLifecycleState;
  readonly opens_at: string;
  readonly exclusive_cutoff_at: string;
  readonly audit_head_seq: number;
  readonly audit_head_event_id: string | null;
  readonly audit_head_hash: string;
}

interface RawParticipantRow {
  readonly participant_id: string;
  readonly roster_role: "participant" | "admin";
}

interface RawQuestionRow {
  readonly question_id: string;
  readonly question_type: QuestionType;
  readonly config_json: string;
  readonly question_cutoff_at: string | null;
}

interface RawEffectiveStateRow {
  readonly current_version_number: number;
  readonly current_version_id: string;
  readonly original_version_id: string;
  readonly value_json: string;
}

interface RawIdempotencyLookupRow {
  readonly request_id: string;
  readonly request_fingerprint: string;
  readonly action_kind: PredictionActionKind;
  readonly participant_id: string;
  readonly question_id: string;
  readonly resulting_version_id: string;
  readonly resulting_version_number: number;
  readonly audit_event_id: string;
  readonly recorded_at: string;
  readonly previous_version_id: string | null;
  readonly previous_version_number: number;
  readonly sequence_number: number;
  readonly event_hash: string;
  readonly original_version_id: string;
}

interface NormalizedMutationIntent {
  readonly competitionId: string;
  readonly participantId: string;
  readonly questionId: string;
  readonly expectedVersion: number;
  readonly requestedKind: "submit_or_revise" | "withdraw" | "admin_repair";
  readonly rawAnswer: unknown;
  readonly reason: string | null;
  readonly evidenceRef: string | null;
  readonly idempotencyKey: string;
}

const DEFAULT_CLOCK: Clock = {
  nowIsoUtc(): string {
    return new Date().toISOString();
  },
};

const DEFAULT_ID_GENERATOR: IdGenerator = {
  nextId(prefix: string): string {
    return `${prefix}_${crypto.randomUUID()}`;
  },
};

const DEFAULT_MAX_AUDIT_CHAIN_RETRIES = 24;
const MAX_ALLOWED_AUDIT_CHAIN_RETRIES = 64;

export class AuditedPredictionService {
  private readonly db: D1Database;
  private readonly allowSyntheticLocalActor: boolean;
  private readonly clock: Clock;
  private readonly idGenerator: IdGenerator;
  private readonly maxAuditChainRetries: number;

  public constructor(options: AuditedPredictionServiceOptions) {
    const retries = options.maxAuditChainRetries ?? DEFAULT_MAX_AUDIT_CHAIN_RETRIES;
    if (!Number.isInteger(retries) || retries < 0 || retries > MAX_ALLOWED_AUDIT_CHAIN_RETRIES) {
      throw new MutationError(
        "INVALID_INPUT",
        `maxAuditChainRetries must be an integer between 0 and ${MAX_ALLOWED_AUDIT_CHAIN_RETRIES}.`,
      );
    }

    this.db = options.db;
    this.allowSyntheticLocalActor =
      options.environment === "local_test" && isVerifiedLocalTestRuntime();
    this.clock = options.clock ?? DEFAULT_CLOCK;
    this.idGenerator = options.idGenerator ?? DEFAULT_ID_GENERATOR;
    this.maxAuditChainRetries = retries;
  }

  public async submitOrRevisePrediction(
    actorCandidate: unknown,
    command: SubmitOrReviseCommand,
  ): Promise<MutationResult> {
    const competitionId = validateScopedId(command.competitionId, "competitionId");
    const actor = requireAuthenticatedActor(actorCandidate, competitionId, {
      allowSyntheticLocalActor: this.allowSyntheticLocalActor,
    });
    const participantId = validateScopedId(command.participantId, "participantId");

    if (actor.role !== "participant" || actor.actorId !== participantId) {
      throw new MutationError(
        "UNAUTHORIZED",
        "Participants may only submit or revise their own predictions.",
      );
    }

    return this.executeAuditedMutation(actor, {
      competitionId,
      participantId,
      questionId: validateScopedId(command.questionId, "questionId"),
      expectedVersion: validateExpectedVersion(command.expectedVersion),
      requestedKind: "submit_or_revise",
      rawAnswer: command.answer,
      reason: null,
      evidenceRef: null,
      idempotencyKey: validateIdempotencyKey(command.idempotencyKey),
    });
  }

  public async withdrawPrediction(
    actorCandidate: unknown,
    command: WithdrawPredictionCommand,
  ): Promise<MutationResult> {
    const competitionId = validateScopedId(command.competitionId, "competitionId");
    const actor = requireAuthenticatedActor(actorCandidate, competitionId, {
      allowSyntheticLocalActor: this.allowSyntheticLocalActor,
    });
    const participantId = validateScopedId(command.participantId, "participantId");

    if (actor.role !== "participant" || actor.actorId !== participantId) {
      throw new MutationError(
        "UNAUTHORIZED",
        "Participants may only withdraw their own predictions.",
      );
    }

    const expectedVersion = validateExpectedVersion(command.expectedVersion);
    if (expectedVersion < 1) {
      throw new MutationError(
        "INVALID_INPUT",
        "Withdrawal requires an existing submitted version (expectedVersion >= 1).",
      );
    }

    return this.executeAuditedMutation(actor, {
      competitionId,
      participantId,
      questionId: validateScopedId(command.questionId, "questionId"),
      expectedVersion,
      requestedKind: "withdraw",
      rawAnswer: null,
      reason: null,
      evidenceRef: null,
      idempotencyKey: validateIdempotencyKey(command.idempotencyKey),
    });
  }

  public async adminRepairPrediction(
    actorCandidate: unknown,
    command: AdminRepairPredictionCommand,
  ): Promise<MutationResult> {
    const competitionId = validateScopedId(command.competitionId, "competitionId");
    const actor = requireAuthenticatedActor(actorCandidate, competitionId, {
      allowSyntheticLocalActor: this.allowSyntheticLocalActor,
    });

    if (actor.role !== "admin") {
      throw new MutationError(
        "UNAUTHORIZED",
        "Only an authenticated administrator may perform an evidenced prediction repair.",
      );
    }

    const participantId = validateScopedId(command.participantId, "participantId");
    if (actor.actorId === participantId) {
      throw new MutationError(
        "UNAUTHORIZED",
        "Administrators may not self-repair their own predictions; peer administrator execution is required.",
      );
    }

    const expectedVersion = validateExpectedVersion(command.expectedVersion);
    if (expectedVersion < 1) {
      throw new MutationError(
        "INVALID_INPUT",
        "Administrator repair requires an existing authentic submission (expectedVersion >= 1); cannot fabricate a new post-deadline initial pick.",
      );
    }

    const reason = validateRequiredNonEmptyText(command.reason, "reason", 500);
    const evidenceRef = validateRequiredNonEmptyText(command.evidenceRef, "evidenceRef", 256);

    return this.executeAuditedMutation(actor, {
      competitionId,
      participantId,
      questionId: validateScopedId(command.questionId, "questionId"),
      expectedVersion,
      requestedKind: "admin_repair",
      rawAnswer: command.answer,
      reason,
      evidenceRef,
      idempotencyKey: validateIdempotencyKey(command.idempotencyKey),
    });
  }

  public async getEffectivePrediction(
    actorCandidate: unknown,
    competitionIdRaw: string,
    participantIdRaw: string,
    questionIdRaw: string,
  ): Promise<EffectivePredictionRecord | null> {
    const competitionId = validateScopedId(competitionIdRaw, "competitionId");
    const actor = requireAuthenticatedActor(actorCandidate, competitionId, {
      allowSyntheticLocalActor: this.allowSyntheticLocalActor,
    });
    const participantId = validateScopedId(participantIdRaw, "participantId");
    const questionId = validateScopedId(questionIdRaw, "questionId");

    await this.assertCanReadParticipantPredictions(actor, competitionId, participantId);

    const row = await this.db
      .prepare(
        `SELECT
           ep.competition_id,
           ep.participant_id,
           ep.question_id,
           ep.current_version_number,
           ep.current_version_id,
           ep.original_version_id,
           ep.last_audit_event_id,
           ep.updated_at,
           pv.value_json,
           pv.action_kind
         FROM effective_predictions ep
         JOIN prediction_versions pv ON pv.id = ep.current_version_id
         WHERE ep.competition_id = ?
           AND ep.participant_id = ?
           AND ep.question_id = ?`,
      )
      .bind(competitionId, participantId, questionId)
      .first<{
        readonly competition_id: string;
        readonly participant_id: string;
        readonly question_id: string;
        readonly current_version_number: number;
        readonly current_version_id: string;
        readonly original_version_id: string;
        readonly last_audit_event_id: string;
        readonly updated_at: string;
        readonly value_json: string;
        readonly action_kind: PredictionActionKind;
      }>();

    if (!row) {
      return null;
    }

    return {
      competitionId: row.competition_id,
      participantId: row.participant_id,
      questionId: row.question_id,
      currentVersionNumber: row.current_version_number,
      currentVersionId: row.current_version_id,
      originalVersionId: row.original_version_id,
      lastAuditEventId: row.last_audit_event_id,
      updatedAt: row.updated_at,
      currentAnswer: JSON.parse(row.value_json) as PredictionAnswer | null,
      currentActionKind: row.action_kind,
    };
  }

  public async listPredictionVersions(
    actorCandidate: unknown,
    competitionIdRaw: string,
    participantIdRaw: string,
    questionIdRaw: string,
  ): Promise<readonly PredictionVersionRecord[]> {
    const competitionId = validateScopedId(competitionIdRaw, "competitionId");
    const actor = requireAuthenticatedActor(actorCandidate, competitionId, {
      allowSyntheticLocalActor: this.allowSyntheticLocalActor,
    });
    const participantId = validateScopedId(participantIdRaw, "participantId");
    const questionId = validateScopedId(questionIdRaw, "questionId");

    await this.assertCanReadParticipantPredictions(actor, competitionId, participantId);

    const result = await this.db
      .prepare(
        `SELECT
           id, competition_id, participant_id, question_id, version_number,
           action_kind, value_json, previous_version_id, audit_event_id,
           created_at, created_by_actor_id, created_by_role, request_id
         FROM prediction_versions
         WHERE competition_id = ?
           AND participant_id = ?
           AND question_id = ?
         ORDER BY version_number ASC`,
      )
      .bind(competitionId, participantId, questionId)
      .all<{
        readonly id: string;
        readonly competition_id: string;
        readonly participant_id: string;
        readonly question_id: string;
        readonly version_number: number;
        readonly action_kind: PredictionActionKind;
        readonly value_json: string;
        readonly previous_version_id: string | null;
        readonly audit_event_id: string;
        readonly created_at: string;
        readonly created_by_actor_id: string;
        readonly created_by_role: "participant" | "admin";
        readonly request_id: string;
      }>();

    return result.results.map((row) => ({
      id: row.id,
      competitionId: row.competition_id,
      participantId: row.participant_id,
      questionId: row.question_id,
      versionNumber: row.version_number,
      actionKind: row.action_kind,
      answer: JSON.parse(row.value_json) as PredictionAnswer | null,
      valueJson: row.value_json,
      previousVersionId: row.previous_version_id,
      auditEventId: row.audit_event_id,
      createdAt: row.created_at,
      createdByActorId: row.created_by_actor_id,
      createdByRole: row.created_by_role,
      requestId: row.request_id,
    }));
  }

  /**
   * Returns only operational activity metadata required for pre-reveal administrative
   * monitoring. Intentionally omits hashes, previous hashes, internal record UUIDs,
   * request IDs, idempotency keys, reason, and evidence references so entrant-admins
   * cannot mount preimage searches to recover hidden predictions before reveal (#3).
   */
  public async listRedactedActivityEvents(
    actorCandidate: unknown,
    competitionIdRaw: string,
  ): Promise<readonly RedactedActivityEvent[]> {
    const competitionId = validateScopedId(competitionIdRaw, "competitionId");
    const actor = requireAuthenticatedActor(actorCandidate, competitionId, {
      allowSyntheticLocalActor: this.allowSyntheticLocalActor,
    });
    if (actor.role !== "admin") {
      throw new MutationError(
        "UNAUTHORIZED",
        "Competition-wide activity history requires administrator authorization.",
      );
    }

    await this.requireEnrolledActor(actor, competitionId, true);

    const result = await this.db
      .prepare(
        `SELECT
           competition_id, sequence_number, action_type,
           actor_id, actor_role, participant_id, question_id,
           server_timestamp, previous_version_number, new_version_number
         FROM audit_events
         WHERE competition_id = ?
         ORDER BY sequence_number ASC`,
      )
      .bind(competitionId)
      .all<{
        readonly competition_id: string;
        readonly sequence_number: number;
        readonly action_type: AuditActionType;
        readonly actor_id: string;
        readonly actor_role: ActorRole;
        readonly participant_id: string | null;
        readonly question_id: string | null;
        readonly server_timestamp: string;
        readonly previous_version_number: number | null;
        readonly new_version_number: number | null;
      }>();

    return result.results.map((row) => ({
      competitionId: row.competition_id,
      sequenceNumber: row.sequence_number,
      actionType: row.action_type,
      actorId: row.actor_id,
      actorRole: row.actor_role,
      participantId: row.participant_id,
      questionId: row.question_id,
      serverTimestamp: row.server_timestamp,
      previousVersionNumber: row.previous_version_number,
      newVersionNumber: row.new_version_number,
    }));
  }

  private async requireEnrolledActor(
    actor: AuthenticatedActor,
    competitionId: string,
    requireAdminRole: boolean,
  ): Promise<RawParticipantRow> {
    const actorMembership = await this.db
      .prepare(
        `SELECT participant_id, roster_role
         FROM participants
         WHERE competition_id = ? AND participant_id = ?`,
      )
      .bind(competitionId, actor.actorId)
      .first<RawParticipantRow>();

    if (!actorMembership) {
      throw new MutationError(
        "UNAUTHORIZED",
        "Authenticated actor is not enrolled in this competition.",
      );
    }
    if ((actor.role === "admin" || requireAdminRole) && actorMembership.roster_role !== "admin") {
      throw new MutationError(
        "UNAUTHORIZED",
        "Authenticated actor does not hold administrator privileges in this competition.",
      );
    }
    return actorMembership;
  }

  private async assertCanReadParticipantPredictions(
    actor: AuthenticatedActor,
    competitionId: string,
    participantId: string,
  ): Promise<void> {
    await this.requireEnrolledActor(actor, competitionId, false);

    if (actor.actorId === participantId) {
      return;
    }

    const competition = await this.db
      .prepare(`SELECT lifecycle_state FROM competitions WHERE id = ?`)
      .bind(competitionId)
      .first<{ readonly lifecycle_state: CompetitionLifecycleState }>();

    if (!competition) {
      throw new MutationError("NOT_FOUND", `Competition '${competitionId}' not found.`);
    }

    const revealedStates: readonly CompetitionLifecycleState[] = [
      "revealed",
      "settling",
      "final",
    ];
    if (!revealedStates.includes(competition.lifecycle_state)) {
      throw new MutationError(
        "UNAUTHORIZED",
        "Hidden predictions cannot be read by other participants or unrevealed views before authorized reveal.",
      );
    }
  }

  private async executeAuditedMutation(
    actor: AuthenticatedActor,
    intent: NormalizedMutationIntent,
  ): Promise<MutationResult> {
    // Verify participant & question definitions first so canonical value & fingerprint are deterministic.
    const [, targetParticipant, question] = await Promise.all([
      this.requireEnrolledActor(actor, intent.competitionId, actor.role === "admin"),
      this.db
        .prepare(
          `SELECT participant_id, roster_role
           FROM participants
           WHERE competition_id = ? AND participant_id = ?`,
        )
        .bind(intent.competitionId, intent.participantId)
        .first<RawParticipantRow>(),
      this.db
        .prepare(
          `SELECT question_id, question_type, config_json, question_cutoff_at
           FROM questions
           WHERE competition_id = ? AND question_id = ?`,
        )
        .bind(intent.competitionId, intent.questionId)
        .first<RawQuestionRow>(),
    ]);

    if (!targetParticipant) {
      throw new MutationError(
        "NOT_FOUND",
        `Participant '${intent.participantId}' is not on the roster for competition '${intent.competitionId}'.`,
      );
    }
    if (!question) {
      throw new MutationError(
        "NOT_FOUND",
        `Question '${intent.questionId}' does not exist in competition '${intent.competitionId}'.`,
      );
    }

    const actionKind: PredictionActionKind =
      intent.requestedKind === "withdraw"
        ? "withdraw"
        : intent.requestedKind === "admin_repair"
          ? "admin_repair"
          : intent.expectedVersion === 0
            ? "submit"
            : "revise";

    const questionConfig = parseQuestionConfig(question.config_json);
    const canonicalValueJson =
      actionKind === "withdraw" || (actionKind === "admin_repair" && intent.rawAnswer === null)
        ? "null"
        : validateAndCanonicalizeAnswer(
            question.question_type,
            questionConfig,
            intent.rawAnswer,
          ).canonicalValueJson;

    const requestFingerprint = await computeRequestFingerprint({
      competitionId: intent.competitionId,
      actorId: actor.actorId,
      actorRole: actor.role,
      participantId: intent.participantId,
      questionId: intent.questionId,
      actionKind,
      expectedVersion: intent.expectedVersion,
      canonicalValueJson,
      reason: intent.reason,
      evidenceRef: intent.evidenceRef,
    });

    // Fast-path idempotency check before attempting a write.
    const existingReplay = await this.checkExistingIdempotencyRecord(
      intent.competitionId,
      actor.actorId,
      intent.idempotencyKey,
      requestFingerprint,
    );
    if (existingReplay) {
      return { status: "replayed", receipt: existingReplay };
    }

    const actionType = mapActionKindToAuditType(actionKind);

    for (let attempt = 0; attempt <= this.maxAuditChainRetries; attempt += 1) {
      const serverTimestamp = validateIsoUtcMillisTimestamp(
        this.clock.nowIsoUtc(),
        "serverTimestamp",
      );

      const [competition, currentEffective] = await Promise.all([
        this.db
          .prepare(
            `SELECT
               id, lifecycle_state, opens_at, exclusive_cutoff_at,
               audit_head_seq, audit_head_event_id, audit_head_hash
             FROM competitions
             WHERE id = ?`,
          )
          .bind(intent.competitionId)
          .first<RawCompetitionRow>(),
        this.db
          .prepare(
            `SELECT
               ep.current_version_number,
               ep.current_version_id,
               ep.original_version_id,
               pv.value_json
             FROM effective_predictions ep
             JOIN prediction_versions pv ON pv.id = ep.current_version_id
             WHERE ep.competition_id = ?
               AND ep.participant_id = ?
               AND ep.question_id = ?`,
          )
          .bind(intent.competitionId, intent.participantId, intent.questionId)
          .first<RawEffectiveStateRow>(),
      ]);

      if (!competition) {
        throw new MutationError(
          "NOT_FOUND",
          `Competition '${intent.competitionId}' does not exist.`,
        );
      }

      if (actor.role === "participant") {
        if (competition.lifecycle_state !== "open") {
          throw new MutationError(
            "COMPETITION_NOT_OPEN",
            `Competition '${intent.competitionId}' is in '${competition.lifecycle_state}' state and is not accepting ordinary submissions.`,
          );
        }
        if (serverTimestamp < competition.opens_at) {
          throw new MutationError(
            "COMPETITION_NOT_OPEN",
            "Competition submission window has not opened yet.",
          );
        }
        const effectiveCutoff =
          question.question_cutoff_at !== null &&
          question.question_cutoff_at < competition.exclusive_cutoff_at
            ? question.question_cutoff_at
            : competition.exclusive_cutoff_at;
        if (serverTimestamp >= effectiveCutoff) {
          throw new MutationError(
            "DEADLINE_PASSED",
            "Submission rejected because the exclusive cutoff instant has passed.",
          );
        }
      } else {
        if (competition.lifecycle_state === "draft" || competition.lifecycle_state === "final") {
          throw new MutationError(
            "COMPETITION_NOT_OPEN",
            `Direct prediction repair is prohibited while competition is '${competition.lifecycle_state}'.`,
          );
        }
      }

      const currentVersionNumber = currentEffective ? currentEffective.current_version_number : 0;
      if (currentVersionNumber !== intent.expectedVersion) {
        throw new MutationError(
          "STALE_VERSION",
          `Expected version ${intent.expectedVersion}, but current committed version is ${currentVersionNumber}.`,
        );
      }

      const newVersionNumber = intent.expectedVersion + 1;
      const newVersionId = this.idGenerator.nextId("pv");
      const auditEventId = this.idGenerator.nextId("evt");
      const requestId = this.idGenerator.nextId("req");
      const previousVersionId = currentEffective ? currentEffective.current_version_id : null;
      const beforeValueJson = currentEffective ? currentEffective.value_json : null;
      const originalVersionId = currentEffective ? currentEffective.original_version_id : newVersionId;
      const nextSequenceNumber = competition.audit_head_seq + 1;

      const eventHash = await computeAuditEventHash({
        schemaVersion: 1,
        id: auditEventId,
        competitionId: intent.competitionId,
        sequenceNumber: nextSequenceNumber,
        actionType,
        actorId: actor.actorId,
        actorRole: actor.role,
        participantId: intent.participantId,
        questionId: intent.questionId,
        serverTimestamp,
        previousVersionId,
        newVersionId,
        previousVersionNumber: intent.expectedVersion,
        newVersionNumber,
        beforeValueJson,
        afterValueJson: canonicalValueJson,
        reason: intent.reason,
        evidenceRef: intent.evidenceRef,
        requestId,
        idempotencyKey: intent.idempotencyKey,
        previousEventId: competition.audit_head_event_id,
        previousEventHash: competition.audit_head_hash,
      });

      const statements: D1PreparedStatement[] = [
        this.db
          .prepare(
            `INSERT INTO audit_events (
               id, schema_version, competition_id, sequence_number, action_type,
               actor_id, actor_role, participant_id, question_id, server_timestamp,
               previous_version_id, new_version_id, previous_version_number, new_version_number,
               before_value_json, after_value_json, reason, evidence_ref,
               request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash
             ) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
          )
          .bind(
            auditEventId,
            intent.competitionId,
            nextSequenceNumber,
            actionType,
            actor.actorId,
            actor.role,
            intent.participantId,
            intent.questionId,
            serverTimestamp,
            previousVersionId,
            newVersionId,
            intent.expectedVersion,
            newVersionNumber,
            beforeValueJson,
            canonicalValueJson,
            intent.reason,
            intent.evidenceRef,
            requestId,
            intent.idempotencyKey,
            competition.audit_head_event_id,
            competition.audit_head_hash,
            eventHash,
          ),
        this.db
          .prepare(
            `UPDATE competitions
             SET audit_head_seq = ?,
                 audit_head_event_id = ?,
                 audit_head_hash = ?,
                 updated_at = ?
             WHERE id = ?`,
          )
          .bind(
            nextSequenceNumber,
            auditEventId,
            eventHash,
            serverTimestamp,
            intent.competitionId,
          ),
        this.db
          .prepare(
            `INSERT INTO prediction_versions (
               id, competition_id, participant_id, question_id, version_number,
               action_kind, value_json, previous_version_id, audit_event_id,
               created_at, created_by_actor_id, created_by_role, request_id
             ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
          )
          .bind(
            newVersionId,
            intent.competitionId,
            intent.participantId,
            intent.questionId,
            newVersionNumber,
            actionKind,
            canonicalValueJson,
            previousVersionId,
            auditEventId,
            serverTimestamp,
            actor.actorId,
            actor.role,
            requestId,
          ),
        intent.expectedVersion === 0
          ? this.db
              .prepare(
                `INSERT INTO effective_predictions (
                   competition_id, participant_id, question_id,
                   current_version_number, current_version_id, original_version_id,
                   last_audit_event_id, updated_at
                 ) VALUES (?, ?, ?, 1, ?, ?, ?, ?)`,
              )
              .bind(
                intent.competitionId,
                intent.participantId,
                intent.questionId,
                newVersionId,
                originalVersionId,
                auditEventId,
                serverTimestamp,
              )
          : this.db
              .prepare(
                `UPDATE effective_predictions
                 SET current_version_number = ?,
                     current_version_id = ?,
                     last_audit_event_id = ?,
                     updated_at = ?
                 WHERE competition_id = ?
                   AND participant_id = ?
                   AND question_id = ?`,
              )
              .bind(
                newVersionNumber,
                newVersionId,
                auditEventId,
                serverTimestamp,
                intent.competitionId,
                intent.participantId,
                intent.questionId,
              ),
        this.db
          .prepare(
            `INSERT INTO idempotency_records (
               competition_id, actor_id, idempotency_key, request_id,
               request_fingerprint, action_kind, participant_id, question_id,
               resulting_version_id, resulting_version_number, audit_event_id, recorded_at
             ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
          )
          .bind(
            intent.competitionId,
            actor.actorId,
            intent.idempotencyKey,
            requestId,
            requestFingerprint,
            actionKind,
            intent.participantId,
            intent.questionId,
            newVersionId,
            newVersionNumber,
            auditEventId,
            serverTimestamp,
          ),
      ];

      let batchResults: D1Result[];
      try {
        batchResults = await this.db.batch(statements);
      } catch (err) {
        // 1. Check whether a concurrent identical request with the same idempotencyKey just won the race.
        const concurrentReplay = await this.checkExistingIdempotencyRecord(
          intent.competitionId,
          actor.actorId,
          intent.idempotencyKey,
          requestFingerprint,
        );
        if (concurrentReplay) {
          return { status: "replayed", receipt: concurrentReplay };
        }

        // 2. Classify SQLite / D1 rollback errors deterministically.
        const classified = classifyDatabaseError(err);

        // 3. Retry transient competition audit-head contention with bounded randomized backoff.
        if (classified.code === "AUDIT_CHAIN_CONFLICT" && attempt < this.maxAuditChainRetries) {
          const randomWord = crypto.getRandomValues(new Uint32Array(1))[0] ?? 0;
          const backoffMs = 1 + (randomWord % 6);
          await new Promise<void>((resolve) => setTimeout(resolve, backoffMs));
          continue;
        }

        throw classified;
      }

      // Post-commit consistency check outside db.batch() try/catch so an unexpected
      // row-count anomaly is never caught and misreported as an idempotent replay.
      if (batchResults.length !== statements.length) {
        throw new MutationError(
          "TRANSACTION_ABORTED",
          `Unexpected D1 batch result count (${batchResults.length}, expected ${statements.length}).`,
        );
      }
      for (let idx = 0; idx < batchResults.length; idx += 1) {
        const changes = batchResults[idx]?.meta.changes ?? 0;
        if (changes !== 1) {
          throw new MutationError(
            "TRANSACTION_ABORTED",
            `Unexpected affected row count (${changes}) at batch stage ${idx}.`,
          );
        }
      }

      return {
        status: "committed",
        receipt: {
          competitionId: intent.competitionId,
          participantId: intent.participantId,
          questionId: intent.questionId,
          actionKind,
          versionId: newVersionId,
          versionNumber: newVersionNumber,
          previousVersionId,
          previousVersionNumber: intent.expectedVersion,
          originalVersionId,
          auditEventId,
          auditSequenceNumber: nextSequenceNumber,
          auditEventHash: eventHash,
          requestId,
          idempotencyKey: intent.idempotencyKey,
          serverTimestamp,
        },
      };
    }

    throw new MutationError(
      "AUDIT_CHAIN_CONFLICT",
      "Could not commit mutation after bounded audit-chain contention retries; please retry.",
    );
  }

  private async checkExistingIdempotencyRecord(
    competitionId: string,
    actorId: string,
    idempotencyKey: string,
    expectedFingerprint: string,
  ): Promise<MutationReceipt | null> {
    const existing = await this.db
      .prepare(
        `SELECT
           ir.request_id,
           ir.request_fingerprint,
           ir.action_kind,
           ir.participant_id,
           ir.question_id,
           ir.resulting_version_id,
           ir.resulting_version_number,
           ir.audit_event_id,
           ir.recorded_at,
           ae.previous_version_id,
           ae.previous_version_number,
           ae.sequence_number,
           ae.event_hash,
           ep.original_version_id
         FROM idempotency_records ir
         JOIN audit_events ae ON ae.id = ir.audit_event_id
         JOIN effective_predictions ep
           ON ep.competition_id = ir.competition_id
          AND ep.participant_id = ir.participant_id
          AND ep.question_id = ir.question_id
         WHERE ir.competition_id = ?
           AND ir.actor_id = ?
           AND ir.idempotency_key = ?`,
      )
      .bind(competitionId, actorId, idempotencyKey)
      .first<RawIdempotencyLookupRow>();

    if (!existing) {
      return null;
    }

    if (existing.request_fingerprint !== expectedFingerprint) {
      throw new MutationError(
        "IDEMPOTENCY_CONFLICT",
        "Idempotency key has already been used for a different mutation payload or expected version.",
      );
    }

    return {
      competitionId,
      participantId: existing.participant_id,
      questionId: existing.question_id,
      actionKind: existing.action_kind,
      versionId: existing.resulting_version_id,
      versionNumber: existing.resulting_version_number,
      previousVersionId: existing.previous_version_id,
      previousVersionNumber: existing.previous_version_number,
      originalVersionId: existing.original_version_id,
      auditEventId: existing.audit_event_id,
      auditSequenceNumber: existing.sequence_number,
      auditEventHash: existing.event_hash,
      requestId: existing.request_id,
      idempotencyKey,
      serverTimestamp: existing.recorded_at,
    };
  }
}

function mapActionKindToAuditType(kind: PredictionActionKind): AuditActionType {
  switch (kind) {
    case "submit":
      return "prediction.submitted";
    case "revise":
      return "prediction.revised";
    case "withdraw":
      return "prediction.withdrawn";
    case "admin_repair":
      return "prediction.admin_repaired";
  }
}

function classifyDatabaseError(err: unknown): MutationError {
  if (err instanceof MutationError) {
    return err;
  }

  const rawMessage = err instanceof Error ? err.message : String(err);

  if (
    rawMessage.includes("STALE_VERSION") ||
    rawMessage.includes("prediction_versions.competition_id, prediction_versions.participant_id, prediction_versions.question_id, prediction_versions.version_number") ||
    rawMessage.includes("effective_predictions.competition_id, effective_predictions.participant_id, effective_predictions.question_id")
  ) {
    return new MutationError(
      "STALE_VERSION",
      "Prediction mutation aborted because the expected version is stale.",
    );
  }

  if (
    rawMessage.includes("AUDIT_CHAIN_CONFLICT") ||
    rawMessage.includes("audit_events.competition_id, audit_events.sequence_number")
  ) {
    return new MutationError(
      "AUDIT_CHAIN_CONFLICT",
      "Concurrent competition audit-chain update detected; transaction rolled back.",
    );
  }

  if (rawMessage.includes("COMPETITION_NOT_OPEN") || rawMessage.includes("BEFORE_OPENING_TIME")) {
    return new MutationError(
      "COMPETITION_NOT_OPEN",
      "Competition is not open for ordinary mutations; transaction rolled back.",
    );
  }

  if (rawMessage.includes("DEADLINE_PASSED") || rawMessage.includes("QUESTION_DEADLINE_PASSED")) {
    return new MutationError(
      "DEADLINE_PASSED",
      "Submission cutoff has passed; transaction rolled back.",
    );
  }

  if (rawMessage.includes("UNAUTHORIZED_ACTOR")) {
    return new MutationError(
      "UNAUTHORIZED",
      "Actor lacks active authorization in this competition; transaction rolled back.",
    );
  }

  if (rawMessage.includes("IMMUTABLE_RECORD") || rawMessage.includes("IMMUTABLE_ORIGINAL_REFERENCE") || rawMessage.includes("FORBIDDEN_DELETE")) {
    return new MutationError(
      "IMMUTABLE_RECORD",
      "Attempted modification of an immutable prediction or audit record was rejected.",
    );
  }

  if (
    rawMessage.includes("idempotency_records.competition_id, idempotency_records.actor_id, idempotency_records.request_id") ||
    rawMessage.includes("idempotency_records.request_id")
  ) {
    return new MutationError(
      "IDEMPOTENCY_CONFLICT",
      "Duplicate request identifier rejected; transaction rolled back.",
    );
  }

  return new MutationError(
    "TRANSACTION_ABORTED",
    "Database transaction failed an integrity check and was rolled back completely.",
  );
}
