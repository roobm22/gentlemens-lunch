import {
  type AuthenticatedActor,
  isVerifiedLocalTestRuntime,
  type ParticipantSubmissionActor,
  requireAuthenticatedActor,
  requireParticipantSubmissionActor,
  type SelfSelectedParticipantActor,
} from "./auth.js";
import {
  canonicalJson,
  computeAuditEventHash,
  computeRequestFingerprint,
  sha256Hex,
} from "./canonical-hash.js";
import { MutationError } from "./errors.js";
import type {
  ActorRole,
  AuditActionType,
  Clock,
  CompetitionLifecycleState,
  EffectivePredictionRecord,
  HistoricalProvenance,
  IdentityAssurance,
  IdGenerator,
  MutatingActorRole,
  MutationReceipt,
  MutationResult,
  PredictionActionKind,
  PredictionAnswer,
  PredictionVersionRecord,
  PublicBatchSubmissionResult,
  PublicCompetitionDetail,
  PublicCompetitionSummary,
  PublicHistoricalChampionEntry,
  PublicHistoricalResultEntry,
  PublicHistoricalResultsResponse,
  PublicHistoricalStandingEntry,
  PublicQuestionSummary,
  PublicRevealedPredictionEntry,
  PublicRevealedPredictionsResponse,
  PublicRosterEntry,
  PublicSingleSubmissionResult,
  PublicSubmissionConfirmation,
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

export interface AdminSubmitPredictionCommand {
  readonly competitionId: string;
  readonly participantId: string;
  readonly questionId: string;
  readonly answer: PredictionAnswer;
  readonly reason: string;
  readonly evidenceRef: string;
  readonly idempotencyKey: string;
}

export interface SelfSelectedSubmitCommand {
  readonly competitionId: string;
  readonly participantId: string;
  readonly questionId: string;
  readonly expectedVersion?: number;
  readonly answer: PredictionAnswer;
  readonly idempotencyKey: string;
}

export interface SelfSelectedBatchItem {
  readonly questionId: string;
  readonly answer: PredictionAnswer;
}

export interface SelfSelectedBatchCommand {
  readonly competitionId: string;
  readonly participantId: string;
  readonly idempotencyKey: string;
  readonly submissions: readonly SelfSelectedBatchItem[];
}

export interface SelfSelectedWithdrawCommand {
  readonly competitionId: string;
  readonly participantId: string;
  readonly questionId: string;
  readonly expectedVersion?: number;
  readonly idempotencyKey: string;
}

export interface AuditedPredictionServiceOptions {
  readonly db: D1Database;
  readonly environment: string;
  readonly clock?: Clock;
  readonly idGenerator?: IdGenerator;
  readonly maxAuditChainRetries?: number;
  readonly rapidDuplicateWindowMs?: number;
}

interface RawCompetitionRow {
  readonly id: string;
  readonly year: number;
  readonly title: string;
  readonly lifecycle_state: CompetitionLifecycleState;
  readonly opens_at: string;
  readonly exclusive_cutoff_at: string;
  readonly reveals_at: string | null;
  readonly settlement_date: string | null;
  readonly is_historical: number;
  readonly audit_head_seq: number;
  readonly audit_head_event_id: string | null;
  readonly audit_head_hash: string;
}

interface RawParticipantRow {
  readonly participant_id: string;
  readonly user_id: string;
  readonly display_name: string;
  readonly roster_role: "participant" | "admin";
  readonly is_active: number;
}

interface RawQuestionRow {
  readonly question_id: string;
  readonly prompt: string;
  readonly question_type: QuestionType;
  readonly config_json: string;
  readonly question_cutoff_at: string | null;
  readonly sort_order: number;
}

interface RawEffectiveStateRow {
  readonly question_id: string;
  readonly current_version_number: number;
  readonly current_version_id: string;
  readonly original_version_id: string;
  readonly value_json: string;
  readonly created_at: string;
}

interface RawIdempotencyLookupRow {
  readonly idempotency_key: string;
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
  readonly identity_assurance: IdentityAssurance;
  readonly original_version_id: string;
}

interface NormalizedMutationIntent {
  readonly competitionId: string;
  readonly participantId: string;
  readonly questionId: string;
  readonly expectedVersion: number | null;
  readonly requestedKind: "submit_or_revise" | "withdraw" | "admin_repair" | "admin_submit";
  readonly rawAnswer: unknown;
  readonly reason: string | null;
  readonly evidenceRef: string | null;
  readonly idempotencyKey: string;
  readonly enforceRapidDuplicateGuard: boolean;
}

interface PreparedMutationParams {
  readonly competitionId: string;
  readonly actorId: string;
  readonly actorRole: MutatingActorRole;
  readonly identityAssurance: IdentityAssurance;
  readonly participantId: string;
  readonly questionId: string;
  readonly actionKind: PredictionActionKind;
  readonly actionType: AuditActionType;
  readonly serverTimestamp: string;
  readonly expectedVersion: number;
  readonly previousVersionId: string | null;
  readonly beforeValueJson: string | null;
  readonly canonicalValueJson: string;
  readonly originalVersionId: string;
  readonly reason: string | null;
  readonly evidenceRef: string | null;
  readonly idempotencyKey: string;
  readonly requestFingerprint: string;
  readonly auditHeadSeq: number;
  readonly auditHeadEventId: string | null;
  readonly auditHeadHash: string;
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
const DEFAULT_RAPID_DUPLICATE_WINDOW_MS = 3000;
const MAX_RAPID_DUPLICATE_WINDOW_MS = 60_000;
const MAX_BATCH_SUBMISSIONS = 100;

export function isCompetitionRevealed(
  competition: {
    readonly lifecycle_state: CompetitionLifecycleState;
    readonly reveals_at: string | null;
  },
  nowIso: string,
): boolean {
  if (
    competition.lifecycle_state !== "revealed" &&
    competition.lifecycle_state !== "settling" &&
    competition.lifecycle_state !== "final"
  ) {
    return false;
  }
  if (competition.reveals_at !== null && nowIso < competition.reveals_at) {
    return false;
  }
  return true;
}

export function effectiveQuestionCutoff(
  competitionCutoffAt: string,
  questionCutoffAt: string | null,
): string {
  return questionCutoffAt !== null && questionCutoffAt < competitionCutoffAt
    ? questionCutoffAt
    : competitionCutoffAt;
}

export function toPublicConfirmation(receipt: MutationReceipt): PublicSubmissionConfirmation {
  return {
    confirmationId: receipt.requestId,
    competitionId: receipt.competitionId,
    participantId: receipt.participantId,
    questionId: receipt.questionId,
    operation: receipt.actionKind === "withdraw" ? "withdrawn" : "recorded",
    serverTimestamp: receipt.serverTimestamp,
    idempotencyKey: receipt.idempotencyKey,
  };
}

export class AuditedPredictionService {
  private readonly db: D1Database;
  private readonly allowSyntheticLocalActor: boolean;
  private readonly clock: Clock;
  private readonly idGenerator: IdGenerator;
  private readonly maxAuditChainRetries: number;
  private readonly rapidDuplicateWindowMs: number;

  public constructor(options: AuditedPredictionServiceOptions) {
    const retries = options.maxAuditChainRetries ?? DEFAULT_MAX_AUDIT_CHAIN_RETRIES;
    if (!Number.isInteger(retries) || retries < 0 || retries > MAX_ALLOWED_AUDIT_CHAIN_RETRIES) {
      throw new MutationError(
        "INVALID_INPUT",
        `maxAuditChainRetries must be an integer between 0 and ${MAX_ALLOWED_AUDIT_CHAIN_RETRIES}.`,
      );
    }

    const rapidWindow =
      options.rapidDuplicateWindowMs ?? DEFAULT_RAPID_DUPLICATE_WINDOW_MS;
    if (
      !Number.isInteger(rapidWindow) ||
      rapidWindow < 0 ||
      rapidWindow > MAX_RAPID_DUPLICATE_WINDOW_MS
    ) {
      throw new MutationError(
        "INVALID_INPUT",
        `rapidDuplicateWindowMs must be an integer between 0 and ${MAX_RAPID_DUPLICATE_WINDOW_MS}.`,
      );
    }

    this.db = options.db;
    this.allowSyntheticLocalActor =
      options.environment === "local_test" && isVerifiedLocalTestRuntime();
    this.clock = options.clock ?? DEFAULT_CLOCK;
    this.idGenerator = options.idGenerator ?? DEFAULT_ID_GENERATOR;
    this.maxAuditChainRetries = retries;
    this.rapidDuplicateWindowMs = rapidWindow;
  }

  public nowIsoUtc(): string {
    return validateIsoUtcMillisTimestamp(this.clock.nowIsoUtc(), "serverTimestamp");
  }

  // ---------------------------------------------------------------------------
  // Authenticated / test-harness prediction commands (preserved from PR #34)
  // ---------------------------------------------------------------------------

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
      enforceRapidDuplicateGuard: false,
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
      enforceRapidDuplicateGuard: false,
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
      enforceRapidDuplicateGuard: false,
    });
  }

  public async adminSubmitPrediction(
    actorCandidate: unknown,
    command: AdminSubmitPredictionCommand,
  ): Promise<MutationResult> {
    const competitionId = validateScopedId(command.competitionId, "competitionId");
    const actor = requireAuthenticatedActor(actorCandidate, competitionId, {
      allowSyntheticLocalActor: this.allowSyntheticLocalActor,
    });

    if (actor.role !== "admin") {
      throw new MutationError(
        "UNAUTHORIZED",
        "Only an authenticated administrator may perform a manual prediction entry.",
      );
    }

    const participantId = validateScopedId(command.participantId, "participantId");
    if (actor.actorId === participantId) {
      throw new MutationError(
        "UNAUTHORIZED",
        "Administrators may not manually enter their own predictions; peer administrator execution is required.",
      );
    }

    const reason = validateRequiredNonEmptyText(command.reason, "reason", 500);
    const evidenceRef = validateRequiredNonEmptyText(command.evidenceRef, "evidenceRef", 256);

    return this.executeAuditedMutation(actor, {
      competitionId,
      participantId,
      questionId: validateScopedId(command.questionId, "questionId"),
      expectedVersion: 0,
      requestedKind: "admin_submit",
      rawAnswer: command.answer,
      reason,
      evidenceRef,
      idempotencyKey: validateIdempotencyKey(command.idempotencyKey),
      enforceRapidDuplicateGuard: false,
    });
  }

  // ---------------------------------------------------------------------------
  // Simplified trust-based self-selected submission commands (Phase 3)
  // ---------------------------------------------------------------------------

  public async submitSelfSelectedPrediction(
    actorCandidate: SelfSelectedParticipantActor | ParticipantSubmissionActor,
    command: SelfSelectedSubmitCommand,
  ): Promise<PublicSingleSubmissionResult> {
    const competitionId = validateScopedId(command.competitionId, "competitionId");
    const actor = requireParticipantSubmissionActor(actorCandidate, competitionId, {
      allowSyntheticLocalActor: this.allowSyntheticLocalActor,
    });
    const participantId = validateScopedId(command.participantId, "participantId");
    if (actor.role !== "participant" || actor.actorId !== participantId) {
      throw new MutationError(
        "UNAUTHORIZED",
        "Participant identity does not match target participant.",
      );
    }

    const expectedVersion =
      command.expectedVersion !== undefined
        ? validateExpectedVersion(command.expectedVersion)
        : null;

    const result = await this.executeAuditedMutation(actor, {
      competitionId,
      participantId,
      questionId: validateScopedId(command.questionId, "questionId"),
      expectedVersion,
      requestedKind: "submit_or_revise",
      rawAnswer: command.answer,
      reason: null,
      evidenceRef: null,
      idempotencyKey: validateIdempotencyKey(command.idempotencyKey),
      enforceRapidDuplicateGuard: true,
    });

    return {
      status: result.status,
      confirmation: toPublicConfirmation(result.receipt),
    };
  }

  public async withdrawSelfSelectedPrediction(
    actorCandidate: SelfSelectedParticipantActor | ParticipantSubmissionActor,
    command: SelfSelectedWithdrawCommand,
  ): Promise<PublicSingleSubmissionResult> {
    const competitionId = validateScopedId(command.competitionId, "competitionId");
    const actor = requireParticipantSubmissionActor(actorCandidate, competitionId, {
      allowSyntheticLocalActor: this.allowSyntheticLocalActor,
    });
    const participantId = validateScopedId(command.participantId, "participantId");
    if (actor.role !== "participant" || actor.actorId !== participantId) {
      throw new MutationError(
        "UNAUTHORIZED",
        "Participant identity does not match target participant.",
      );
    }

    let expectedVersion: number | null = null;
    if (command.expectedVersion !== undefined) {
      expectedVersion = validateExpectedVersion(command.expectedVersion);
      if (expectedVersion < 1) {
        throw new MutationError(
          "INVALID_INPUT",
          "Withdrawal requires an existing submitted version (expectedVersion >= 1).",
        );
      }
    }

    const result = await this.executeAuditedMutation(actor, {
      competitionId,
      participantId,
      questionId: validateScopedId(command.questionId, "questionId"),
      expectedVersion,
      requestedKind: "withdraw",
      rawAnswer: null,
      reason: null,
      evidenceRef: null,
      idempotencyKey: validateIdempotencyKey(command.idempotencyKey),
      enforceRapidDuplicateGuard: true,
    });

    return {
      status: result.status,
      confirmation: toPublicConfirmation(result.receipt),
    };
  }

  public async submitSelfSelectedBatch(
    actorCandidate: SelfSelectedParticipantActor | ParticipantSubmissionActor,
    command: SelfSelectedBatchCommand,
  ): Promise<PublicBatchSubmissionResult> {
    const competitionId = validateScopedId(command.competitionId, "competitionId");
    const actor = requireParticipantSubmissionActor(actorCandidate, competitionId, {
      allowSyntheticLocalActor: this.allowSyntheticLocalActor,
    });
    const participantId = validateScopedId(command.participantId, "participantId");
    if (actor.role !== "participant" || actor.actorId !== participantId) {
      throw new MutationError(
        "UNAUTHORIZED",
        "Participant identity does not match target participant.",
      );
    }

    const batchIdempotencyKey = validateIdempotencyKey(command.idempotencyKey);
    if (!Array.isArray(command.submissions) || command.submissions.length === 0) {
      throw new MutationError(
        "INVALID_INPUT",
        "Batch submission requires at least one question prediction.",
      );
    }
    if (command.submissions.length > MAX_BATCH_SUBMISSIONS) {
      throw new MutationError(
        "INVALID_INPUT",
        `Batch submission exceeds maximum of ${MAX_BATCH_SUBMISSIONS} items.`,
      );
    }

    const seenQuestions = new Set<string>();
    const requestedItems: Array<{ readonly questionId: string; readonly rawAnswer: unknown }> = [];
    for (const rawItem of command.submissions) {
      if (typeof rawItem !== "object" || rawItem === null || Array.isArray(rawItem)) {
        throw new MutationError("INVALID_INPUT", "Each batch submission item must be an object.");
      }
      const questionId = validateScopedId(rawItem.questionId, "questionId");
      if (seenQuestions.has(questionId)) {
        throw new MutationError(
          "INVALID_INPUT",
          `Duplicate question '${questionId}' in batch submission.`,
        );
      }
      seenQuestions.add(questionId);
      requestedItems.push({ questionId, rawAnswer: rawItem.answer });
    }

    const [, questionsResult] = await Promise.all([
      this.requireEnrolledParticipant(actor.actorId, competitionId, false),
      this.db
        .prepare(
          `SELECT question_id, prompt, question_type, config_json, question_cutoff_at, sort_order
           FROM questions
           WHERE competition_id = ?`,
        )
        .bind(competitionId)
        .all<RawQuestionRow>(),
    ]);

    const questionMap = new Map<string, RawQuestionRow>();
    for (const q of questionsResult.results) {
      questionMap.set(q.question_id, q);
    }

    interface CanonicalBatchItem {
      readonly questionId: string;
      readonly questionCutoffAt: string | null;
      readonly canonicalValueJson: string;
      readonly itemIdempotencyKey: string;
      requestFingerprint: string;
    }

    const batchKeyDigest = (
      await sha256Hex(
        canonicalJson({
          domain: "gentlemens-lunch.batch-key.v1",
          competitionId,
          actorId: actor.actorId,
          idempotencyKey: batchIdempotencyKey,
        }),
      )
    ).slice(0, 24);
    const keyRangeStart = `b:${batchKeyDigest}:`;
    const keyRangeEnd = `b:${batchKeyDigest};`;

    const normalizedItems: CanonicalBatchItem[] = [];
    for (const item of requestedItems) {
      const question = questionMap.get(item.questionId);
      if (!question) {
        throw new MutationError(
          "NOT_FOUND",
          `Question '${item.questionId}' does not exist in competition '${competitionId}'.`,
        );
      }
      const config = parseQuestionConfig(question.config_json);
      const { canonicalValueJson } = validateAndCanonicalizeAnswer(
        question.question_type,
        config,
        item.rawAnswer,
      );
      normalizedItems.push({
        questionId: item.questionId,
        questionCutoffAt: question.question_cutoff_at,
        canonicalValueJson,
        itemIdempotencyKey: `b:${batchKeyDigest}:${item.questionId}`,
        requestFingerprint: "",
      });
    }

    const batchDigest = await sha256Hex(
      canonicalJson(
        normalizedItems
          .map((item) => [item.questionId, item.canonicalValueJson] as const)
          .sort(([qa], [qb]) => qa.localeCompare(qb)),
      ),
    );

    for (const item of normalizedItems) {
      item.requestFingerprint = await computeRequestFingerprint({
        competitionId,
        actorId: actor.actorId,
        actorRole: actor.role,
        participantId,
        questionId: item.questionId,
        actionKind: "submit_or_revise",
        expectedVersion: null,
        canonicalValueJson: item.canonicalValueJson,
        reason: null,
        evidenceRef: null,
        batchDigest,
      });
    }

    const existingBatch = await this.checkExistingBatchIdempotency(
      competitionId,
      actor.actorId,
      keyRangeStart,
      keyRangeEnd,
      normalizedItems,
    );
    if (existingBatch) {
      return {
        status: "replayed",
        competitionId,
        participantId,
        idempotencyKey: batchIdempotencyKey,
        serverTimestamp: existingBatch[0]!.serverTimestamp,
        confirmations: existingBatch.map(toPublicConfirmation),
      };
    }

    for (let attempt = 0; attempt <= this.maxAuditChainRetries; attempt += 1) {
      const serverTimestamp = this.nowIsoUtc();
      const [competition, effectiveResult] = await Promise.all([
        this.loadCompetitionRow(competitionId),
        this.db
          .prepare(
            `SELECT
               ep.question_id,
               ep.current_version_number,
               ep.current_version_id,
               ep.original_version_id,
               pv.value_json,
               pv.created_at
             FROM effective_predictions ep
             JOIN prediction_versions pv ON pv.id = ep.current_version_id
             WHERE ep.competition_id = ?
               AND ep.participant_id = ?`,
          )
          .bind(competitionId, participantId)
          .all<RawEffectiveStateRow>(),
      ]);

      if (!competition) {
        throw new MutationError("NOT_FOUND", `Competition '${competitionId}' does not exist.`);
      }
      this.assertParticipantWindowOpen(competition, serverTimestamp);

      const effectiveByQuestion = new Map<string, RawEffectiveStateRow>();
      for (const eff of effectiveResult.results) {
        effectiveByQuestion.set(eff.question_id, eff);
      }

      for (const item of normalizedItems) {
        const cutoff = effectiveQuestionCutoff(
          competition.exclusive_cutoff_at,
          item.questionCutoffAt,
        );
        if (serverTimestamp >= cutoff) {
          throw new MutationError(
            "DEADLINE_PASSED",
            "Submission rejected because a question cutoff instant has passed.",
          );
        }
        const existing = effectiveByQuestion.get(item.questionId);
        if (existing) {
          this.assertRapidDuplicateCooldown(existing.created_at, serverTimestamp);
        }
      }

      let headSeq = competition.audit_head_seq;
      let headEventId = competition.audit_head_event_id;
      let headHash = competition.audit_head_hash;
      const statements: D1PreparedStatement[] = [];
      const receipts: MutationReceipt[] = [];

      for (const item of normalizedItems) {
        const existing = effectiveByQuestion.get(item.questionId);
        const expectedVersion = existing ? existing.current_version_number : 0;
        const actionKind: PredictionActionKind = expectedVersion === 0 ? "submit" : "revise";
        const built = await this.buildAuditedMutationStatements({
          competitionId,
          actorId: actor.actorId,
          actorRole: "participant",
          identityAssurance: actor.identityAssurance,
          participantId,
          questionId: item.questionId,
          actionKind,
          actionType: mapActionKindToAuditType(actionKind),
          serverTimestamp,
          expectedVersion,
          previousVersionId: existing ? existing.current_version_id : null,
          beforeValueJson: existing ? existing.value_json : null,
          canonicalValueJson: item.canonicalValueJson,
          originalVersionId: existing ? existing.original_version_id : "",
          reason: null,
          evidenceRef: null,
          idempotencyKey: item.itemIdempotencyKey,
          requestFingerprint: item.requestFingerprint,
          auditHeadSeq: headSeq,
          auditHeadEventId: headEventId,
          auditHeadHash: headHash,
        });

        statements.push(...built.statements);
        receipts.push(built.receipt);
        headSeq = built.nextAuditHeadSeq;
        headEventId = built.nextAuditHeadEventId;
        headHash = built.nextAuditHeadHash;
      }

      let batchResults: D1Result[];
      try {
        batchResults = await this.db.batch(statements);
      } catch (err) {
        const concurrentReplay = await this.checkExistingBatchIdempotency(
          competitionId,
          actor.actorId,
          keyRangeStart,
          keyRangeEnd,
          normalizedItems,
        );
        if (concurrentReplay) {
          return {
            status: "replayed",
            competitionId,
            participantId,
            idempotencyKey: batchIdempotencyKey,
            serverTimestamp: concurrentReplay[0]!.serverTimestamp,
            confirmations: concurrentReplay.map(toPublicConfirmation),
          };
        }

        const classified = classifyDatabaseError(err);
        if (classified.code === "AUDIT_CHAIN_CONFLICT" && attempt < this.maxAuditChainRetries) {
          await sleepWithJitter();
          continue;
        }
        throw classified;
      }

      this.assertBatchChanges(batchResults, statements.length);

      return {
        status: "committed",
        competitionId,
        participantId,
        idempotencyKey: batchIdempotencyKey,
        serverTimestamp,
        confirmations: receipts.map(toPublicConfirmation),
      };
    }

    throw new MutationError(
      "AUDIT_CHAIN_CONFLICT",
      "Could not commit batch submission after bounded audit-chain contention retries; please retry.",
    );
  }

  // ---------------------------------------------------------------------------
  // Authenticated privileged read queries (preserved + reveal_at hardened)
  // ---------------------------------------------------------------------------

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
           created_at, created_by_actor_id, created_by_role, identity_assurance, request_id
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
        readonly identity_assurance: IdentityAssurance;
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
      identityAssurance: row.identity_assurance,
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

    await this.requireEnrolledParticipant(actor.actorId, competitionId, true);

    const result = await this.db
      .prepare(
        `SELECT
           competition_id, sequence_number, action_type,
           actor_id, actor_role, identity_assurance, participant_id, question_id,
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
        readonly identity_assurance: IdentityAssurance;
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
      identityAssurance: row.identity_assurance,
      participantId: row.participant_id,
      questionId: row.question_id,
      serverTimestamp: row.server_timestamp,
      previousVersionNumber: row.previous_version_number,
      newVersionNumber: row.new_version_number,
    }));
  }

  // ---------------------------------------------------------------------------
  // Public competition & post-reveal read queries (no private emails/secrets)
  // ---------------------------------------------------------------------------

  public async listPublicCompetitions(): Promise<readonly PublicCompetitionSummary[]> {
    const nowIso = this.nowIsoUtc();
    const result = await this.db
      .prepare(
        `SELECT
           id, year, title, lifecycle_state, opens_at, exclusive_cutoff_at,
           reveals_at, settlement_date, is_historical,
           audit_head_seq, audit_head_event_id, audit_head_hash
         FROM competitions
         WHERE lifecycle_state != 'draft'
         ORDER BY year DESC, id ASC`,
      )
      .all<RawCompetitionRow>();

    return result.results.map((row) => this.toPublicCompetitionSummary(row, nowIso));
  }

  public async getPublicCompetitionDetail(
    competitionIdRaw: string,
  ): Promise<PublicCompetitionDetail> {
    const competitionId = validateScopedId(competitionIdRaw, "competitionId");
    const nowIso = this.nowIsoUtc();
    const competition = await this.loadCompetitionRow(competitionId);
    if (!competition || competition.lifecycle_state === "draft") {
      throw new MutationError("NOT_FOUND", "Competition not found.");
    }

    const [rosterResult, questionsResult] = await Promise.all([
      this.db
        .prepare(
          `SELECT p.participant_id, p.display_name
           FROM participants p
           JOIN users u ON u.id = p.user_id
           WHERE p.competition_id = ?
             AND (? = 1 OR u.is_active = 1)
           ORDER BY p.display_name ASC, p.participant_id ASC`,
        )
        .bind(competitionId, competition.is_historical)
        .all<{ readonly participant_id: string; readonly display_name: string }>(),
      this.db
        .prepare(
          `SELECT question_id, prompt, question_type, config_json, question_cutoff_at, sort_order
           FROM questions
           WHERE competition_id = ?
           ORDER BY sort_order ASC, question_id ASC`,
        )
        .bind(competitionId)
        .all<RawQuestionRow>(),
    ]);

    const summary = this.toPublicCompetitionSummary(competition, nowIso);
    const roster: PublicRosterEntry[] = rosterResult.results.map((r) => ({
      participantId: r.participant_id,
      displayName: r.display_name,
    }));

    const questions: PublicQuestionSummary[] = questionsResult.results.map((q) => {
      const effectiveCutoffAt = effectiveQuestionCutoff(
        competition.exclusive_cutoff_at,
        q.question_cutoff_at,
      );
      return {
        questionId: q.question_id,
        prompt: q.prompt,
        questionType: q.question_type,
        config: parseQuestionConfig(q.config_json),
        questionCutoffAt: q.question_cutoff_at,
        effectiveCutoffAt,
        acceptingSubmissions: summary.acceptingSubmissions && nowIso < effectiveCutoffAt,
        sortOrder: q.sort_order,
      };
    });

    return {
      competition: summary,
      roster,
      questions,
    };
  }

  public async listPublicRevealedPredictions(
    competitionIdRaw: string,
    participantFilterRaw?: string | null,
  ): Promise<PublicRevealedPredictionsResponse> {
    const competitionId = validateScopedId(competitionIdRaw, "competitionId");
    const nowIso = this.nowIsoUtc();
    const competition = await this.loadCompetitionRow(competitionId);
    if (!competition || competition.lifecycle_state === "draft") {
      throw new MutationError("NOT_FOUND", "Competition not found.");
    }

    // Enforce reveal boundary BEFORE inspecting any optional participant filter.
    if (!isCompetitionRevealed(competition, nowIso)) {
      throw new MutationError(
        "PREDICTIONS_HIDDEN",
        "Predictions remain hidden until the configured reveal time.",
      );
    }

    const filterParticipantId =
      participantFilterRaw !== undefined && participantFilterRaw !== null
        ? validateScopedId(participantFilterRaw, "participantId")
        : null;

    if (competition.is_historical === 1) {
      const sql = filterParticipantId
        ? `SELECT hp.participant_id, p.display_name, hp.question_id, hp.raw_pick_json, hp.normalized_answer_json, hp.points_awarded
           FROM historical_predictions hp
           JOIN participants p ON p.competition_id = hp.competition_id AND p.participant_id = hp.participant_id
           JOIN questions q ON q.competition_id = hp.competition_id AND q.question_id = hp.question_id
           WHERE hp.competition_id = ? AND hp.participant_id = ?
           ORDER BY q.sort_order ASC, hp.question_id ASC`
        : `SELECT hp.participant_id, p.display_name, hp.question_id, hp.raw_pick_json, hp.normalized_answer_json, hp.points_awarded
           FROM historical_predictions hp
           JOIN participants p ON p.competition_id = hp.competition_id AND p.participant_id = hp.participant_id
           JOIN questions q ON q.competition_id = hp.competition_id AND q.question_id = hp.question_id
           WHERE hp.competition_id = ?
           ORDER BY p.display_name ASC, q.sort_order ASC, hp.question_id ASC`;
      const stmt = filterParticipantId
        ? this.db.prepare(sql).bind(competitionId, filterParticipantId)
        : this.db.prepare(sql).bind(competitionId);

      const rows = await stmt.all<{
        readonly participant_id: string;
        readonly display_name: string;
        readonly question_id: string;
        readonly raw_pick_json: string;
        readonly normalized_answer_json: string | null;
        readonly points_awarded: number;
      }>();

      const predictions: PublicRevealedPredictionEntry[] = rows.results.map((r) => ({
        participantId: r.participant_id,
        displayName: r.display_name,
        questionId: r.question_id,
        answer: r.normalized_answer_json
          ? (JSON.parse(r.normalized_answer_json) as PredictionAnswer)
          : null,
        rawPick: JSON.parse(r.raw_pick_json),
        pointsAwarded: r.points_awarded,
      }));

      return {
        competitionId,
        revealed: true,
        isHistorical: true,
        predictions,
      };
    }

    const sql = filterParticipantId
      ? `SELECT ep.participant_id, p.display_name, ep.question_id, pv.value_json
         FROM effective_predictions ep
         JOIN prediction_versions pv ON pv.id = ep.current_version_id
         JOIN participants p ON p.competition_id = ep.competition_id AND p.participant_id = ep.participant_id
         JOIN questions q ON q.competition_id = ep.competition_id AND q.question_id = ep.question_id
         WHERE ep.competition_id = ? AND ep.participant_id = ? AND pv.value_json != 'null'
         ORDER BY q.sort_order ASC, ep.question_id ASC`
      : `SELECT ep.participant_id, p.display_name, ep.question_id, pv.value_json
         FROM effective_predictions ep
         JOIN prediction_versions pv ON pv.id = ep.current_version_id
         JOIN participants p ON p.competition_id = ep.competition_id AND p.participant_id = ep.participant_id
         JOIN questions q ON q.competition_id = ep.competition_id AND q.question_id = ep.question_id
         WHERE ep.competition_id = ? AND pv.value_json != 'null'
         ORDER BY p.display_name ASC, q.sort_order ASC, ep.question_id ASC`;
    const stmt = filterParticipantId
      ? this.db.prepare(sql).bind(competitionId, filterParticipantId)
      : this.db.prepare(sql).bind(competitionId);

    const rows = await stmt.all<{
      readonly participant_id: string;
      readonly display_name: string;
      readonly question_id: string;
      readonly value_json: string;
    }>();

    const predictions: PublicRevealedPredictionEntry[] = rows.results.map((r) => ({
      participantId: r.participant_id,
      displayName: r.display_name,
      questionId: r.question_id,
      answer: JSON.parse(r.value_json) as PredictionAnswer,
    }));

    return {
      competitionId,
      revealed: true,
      isHistorical: false,
      predictions,
    };
  }

  public async getPublicHistoricalResults(
    competitionIdRaw: string,
  ): Promise<PublicHistoricalResultsResponse> {
    const competitionId = validateScopedId(competitionIdRaw, "competitionId");
    const nowIso = this.nowIsoUtc();
    const competition = await this.loadCompetitionRow(competitionId);
    if (!competition || competition.lifecycle_state === "draft") {
      throw new MutationError("NOT_FOUND", "Competition not found.");
    }
    if (!isCompetitionRevealed(competition, nowIso)) {
      throw new MutationError(
        "PREDICTIONS_HIDDEN",
        "Competition results remain hidden until reveal.",
      );
    }
    if (competition.is_historical !== 1 && competition.lifecycle_state !== "final") {
      throw new MutationError(
        "NOT_FOUND",
        "Historical results are not available for this competition.",
      );
    }

    const [championsRes, standingsRes, resultsRes] = await Promise.all([
      this.db
        .prepare(
          `SELECT participant_id, display_name, winning_points, note, provenance
           FROM historical_champions
           WHERE competition_id = ?
           ORDER BY participant_id ASC`,
        )
        .bind(competitionId)
        .all<{
          readonly participant_id: string;
          readonly display_name: string;
          readonly winning_points: number;
          readonly note: string | null;
          readonly provenance: HistoricalProvenance;
        }>(),
      this.db
        .prepare(
          `SELECT participant_id, display_name, final_rank, total_points, is_champion, tiebreak_note, provenance
           FROM historical_standings
           WHERE competition_id = ?
           ORDER BY final_rank ASC, is_champion DESC, display_name ASC`,
        )
        .bind(competitionId)
        .all<{
          readonly participant_id: string;
          readonly display_name: string;
          readonly final_rank: number;
          readonly total_points: number;
          readonly is_champion: number;
          readonly tiebreak_note: string | null;
          readonly provenance: HistoricalProvenance;
        }>(),
      this.db
        .prepare(
          `SELECT hr.question_id, hr.status, hr.result_json
           FROM historical_results hr
           JOIN questions q ON q.competition_id = hr.competition_id AND q.question_id = hr.question_id
           WHERE hr.competition_id = ?
           ORDER BY q.sort_order ASC, hr.question_id ASC`,
        )
        .bind(competitionId)
        .all<{
          readonly question_id: string;
          readonly status: "final" | "partial" | "unavailable";
          readonly result_json: string;
        }>(),
    ]);

    const champions: PublicHistoricalChampionEntry[] = championsRes.results.map((c) => ({
      participantId: c.participant_id,
      displayName: c.display_name,
      winningPoints: c.winning_points,
      note: c.note,
      provenance: c.provenance,
    }));

    const standings: PublicHistoricalStandingEntry[] = standingsRes.results.map((s) => ({
      participantId: s.participant_id,
      displayName: s.display_name,
      finalRank: s.final_rank,
      totalPoints: s.total_points,
      isChampion: s.is_champion === 1,
      tiebreakNote: s.tiebreak_note,
      provenance: s.provenance,
    }));

    const results: PublicHistoricalResultEntry[] = resultsRes.results.map((r) => ({
      questionId: r.question_id,
      status: r.status,
      result: JSON.parse(r.result_json) as Record<string, unknown>,
    }));

    return {
      competitionId: competition.id,
      year: competition.year,
      title: competition.title,
      champions,
      standings,
      results,
    };
  }

  // ---------------------------------------------------------------------------
  // Private internal execution & validation helpers
  // ---------------------------------------------------------------------------

  private toPublicCompetitionSummary(
    row: RawCompetitionRow,
    nowIso: string,
  ): PublicCompetitionSummary {
    const acceptingSubmissions =
      row.is_historical === 0 &&
      row.lifecycle_state === "open" &&
      nowIso >= row.opens_at &&
      nowIso < row.exclusive_cutoff_at;
    return {
      id: row.id,
      year: row.year,
      title: row.title,
      lifecycleState: row.lifecycle_state,
      opensAt: row.opens_at,
      exclusiveCutoffAt: row.exclusive_cutoff_at,
      revealsAt: row.reveals_at,
      settlementDate: row.settlement_date,
      isHistorical: row.is_historical === 1,
      acceptingSubmissions,
      predictionsRevealed: isCompetitionRevealed(row, nowIso),
    };
  }

  private async loadCompetitionRow(competitionId: string): Promise<RawCompetitionRow | null> {
    return this.db
      .prepare(
        `SELECT
           id, year, title, lifecycle_state, opens_at, exclusive_cutoff_at,
           reveals_at, settlement_date, is_historical,
           audit_head_seq, audit_head_event_id, audit_head_hash
         FROM competitions
         WHERE id = ?`,
      )
      .bind(competitionId)
      .first<RawCompetitionRow>();
  }

  private async requireEnrolledParticipant(
    actorId: string,
    competitionId: string,
    requireAdminRole: boolean,
  ): Promise<RawParticipantRow> {
    const membership = await this.db
      .prepare(
        `SELECT
           p.participant_id,
           p.user_id,
           p.display_name,
           p.roster_role,
           u.is_active
         FROM participants p
         JOIN users u ON u.id = p.user_id
         WHERE p.competition_id = ? AND p.participant_id = ?`,
      )
      .bind(competitionId, actorId)
      .first<RawParticipantRow>();

    if (!membership) {
      throw new MutationError(
        "UNAUTHORIZED",
        "Actor is not enrolled in this competition.",
      );
    }
    if (membership.is_active !== 1) {
      throw new MutationError(
        "UNAUTHORIZED",
        "Participant user record is inactive for this competition.",
      );
    }
    if (requireAdminRole && membership.roster_role !== "admin") {
      throw new MutationError(
        "UNAUTHORIZED",
        "Actor does not hold administrator privileges in this competition.",
      );
    }
    return membership;
  }

  private async assertCanReadParticipantPredictions(
    actor: AuthenticatedActor,
    competitionId: string,
    participantId: string,
  ): Promise<void> {
    await this.requireEnrolledParticipant(actor.actorId, competitionId, false);

    if (actor.actorId === participantId) {
      return;
    }

    const competition = await this.loadCompetitionRow(competitionId);
    if (!competition) {
      throw new MutationError("NOT_FOUND", `Competition '${competitionId}' not found.`);
    }

    if (!isCompetitionRevealed(competition, this.nowIsoUtc())) {
      throw new MutationError(
        "UNAUTHORIZED",
        "Hidden predictions cannot be read by other participants or unrevealed views before authorized reveal.",
      );
    }
  }

  private assertParticipantWindowOpen(
    competition: RawCompetitionRow,
    serverTimestamp: string,
  ): void {
    if (competition.is_historical === 1) {
      throw new MutationError(
        "COMPETITION_NOT_OPEN",
        `Historical competition '${competition.id}' is read-only.`,
      );
    }
    if (competition.lifecycle_state !== "open") {
      throw new MutationError(
        "COMPETITION_NOT_OPEN",
        `Competition '${competition.id}' is in '${competition.lifecycle_state}' state and is not accepting ordinary submissions.`,
      );
    }
    if (serverTimestamp < competition.opens_at) {
      throw new MutationError(
        "COMPETITION_NOT_OPEN",
        "Competition submission window has not opened yet.",
      );
    }
    if (serverTimestamp >= competition.exclusive_cutoff_at) {
      throw new MutationError(
        "DEADLINE_PASSED",
        "Submission rejected because the exclusive cutoff instant has passed.",
      );
    }
  }

  private assertRapidDuplicateCooldown(
    lastCreatedAt: string,
    serverTimestamp: string,
  ): void {
    if (this.rapidDuplicateWindowMs <= 0) {
      return;
    }
    const deltaMs = Date.parse(serverTimestamp) - Date.parse(lastCreatedAt);
    if (deltaMs >= 0 && deltaMs < this.rapidDuplicateWindowMs) {
      throw new MutationError(
        "RAPID_DUPLICATE_SUBMISSION",
        "A submission was just recorded for this question; please wait a moment before submitting again.",
      );
    }
  }

  private async executeAuditedMutation(
    actor: ParticipantSubmissionActor,
    intent: NormalizedMutationIntent,
  ): Promise<MutationResult> {
    const [, targetParticipant, question] = await Promise.all([
      this.requireEnrolledParticipant(actor.actorId, intent.competitionId, actor.role === "admin"),
      this.db
        .prepare(
          `SELECT p.participant_id, p.user_id, p.display_name, p.roster_role, u.is_active
           FROM participants p
           JOIN users u ON u.id = p.user_id
           WHERE p.competition_id = ? AND p.participant_id = ?`,
        )
        .bind(intent.competitionId, intent.participantId)
        .first<RawParticipantRow>(),
      this.db
        .prepare(
          `SELECT question_id, prompt, question_type, config_json, question_cutoff_at, sort_order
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
    if ((actor.role === "participant" || intent.requestedKind === "admin_submit") && targetParticipant.is_active !== 1) {
      throw new MutationError("UNAUTHORIZED", "Participant account is inactive.");
    }
    if (!question) {
      throw new MutationError(
        "NOT_FOUND",
        `Question '${intent.questionId}' does not exist in competition '${intent.competitionId}'.`,
      );
    }

    const fingerprintActionKind: PredictionActionKind | "submit_or_revise" =
      intent.requestedKind === "withdraw"
        ? "withdraw"
        : intent.requestedKind === "admin_repair"
          ? "admin_repair"
          : intent.requestedKind === "admin_submit"
            ? "admin_submit"
            : intent.expectedVersion === null
              ? "submit_or_revise"
              : intent.expectedVersion === 0
                ? "submit"
                : "revise";

    const questionConfig = parseQuestionConfig(question.config_json);
    const canonicalValueJson =
      intent.requestedKind === "withdraw" ||
      (intent.requestedKind === "admin_repair" && intent.rawAnswer === null)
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
      actionKind: fingerprintActionKind,
      expectedVersion: intent.expectedVersion,
      canonicalValueJson,
      reason: intent.reason,
      evidenceRef: intent.evidenceRef,
    });

    const existingReplay = await this.checkExistingIdempotencyRecord(
      intent.competitionId,
      actor.actorId,
      intent.idempotencyKey,
      requestFingerprint,
    );
    if (existingReplay) {
      return { status: "replayed", receipt: existingReplay };
    }

    for (let attempt = 0; attempt <= this.maxAuditChainRetries; attempt += 1) {
      const serverTimestamp = this.nowIsoUtc();

      const [competition, currentEffective] = await Promise.all([
        this.loadCompetitionRow(intent.competitionId),
        this.db
          .prepare(
            `SELECT
               ep.question_id,
               ep.current_version_number,
               ep.current_version_id,
               ep.original_version_id,
               pv.value_json,
               pv.created_at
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
        this.assertParticipantWindowOpen(competition, serverTimestamp);
        const effectiveCutoff = effectiveQuestionCutoff(
          competition.exclusive_cutoff_at,
          question.question_cutoff_at,
        );
        if (serverTimestamp >= effectiveCutoff) {
          throw new MutationError(
            "DEADLINE_PASSED",
            "Submission rejected because the exclusive cutoff instant has passed.",
          );
        }
      } else if (intent.requestedKind === "admin_submit") {
        if (competition.is_historical === 1) {
          throw new MutationError(
            "COMPETITION_NOT_OPEN",
            `Historical competition '${competition.id}' is read-only.`,
          );
        }
        if (competition.lifecycle_state !== "open" && competition.lifecycle_state !== "locked") {
          throw new MutationError(
            "COMPETITION_NOT_OPEN",
            `Manual prediction entry is permitted only while competition is 'open' or 'locked' (current state: '${competition.lifecycle_state}').`,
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

      if (intent.enforceRapidDuplicateGuard && currentEffective) {
        this.assertRapidDuplicateCooldown(currentEffective.created_at, serverTimestamp);
      }

      const currentVersionNumber = currentEffective ? currentEffective.current_version_number : 0;
      const expectedVersion =
        intent.expectedVersion !== null ? intent.expectedVersion : currentVersionNumber;

      if (currentVersionNumber !== expectedVersion) {
        throw new MutationError(
          "STALE_VERSION",
          `Expected version ${expectedVersion}, but current committed version is ${currentVersionNumber}.`,
        );
      }

      if (
        intent.requestedKind === "withdraw" &&
        intent.expectedVersion === null &&
        (!currentEffective || currentEffective.value_json === "null")
      ) {
        throw new MutationError(
          "NO_SUBMISSION_TO_WITHDRAW",
          "No active prediction exists to withdraw for this question.",
        );
      }

      const resolvedActionKind: PredictionActionKind =
        intent.requestedKind === "withdraw"
          ? "withdraw"
          : intent.requestedKind === "admin_repair"
            ? "admin_repair"
            : intent.requestedKind === "admin_submit"
              ? "admin_submit"
              : expectedVersion === 0
                ? "submit"
                : "revise";

      const built = await this.buildAuditedMutationStatements({
        competitionId: intent.competitionId,
        actorId: actor.actorId,
        actorRole: actor.role,
        identityAssurance: actor.identityAssurance,
        participantId: intent.participantId,
        questionId: intent.questionId,
        actionKind: resolvedActionKind,
        actionType: mapActionKindToAuditType(resolvedActionKind),
        serverTimestamp,
        expectedVersion,
        previousVersionId: currentEffective ? currentEffective.current_version_id : null,
        beforeValueJson: currentEffective ? currentEffective.value_json : null,
        canonicalValueJson,
        originalVersionId: currentEffective ? currentEffective.original_version_id : "",
        reason: intent.reason,
        evidenceRef: intent.evidenceRef,
        idempotencyKey: intent.idempotencyKey,
        requestFingerprint,
        auditHeadSeq: competition.audit_head_seq,
        auditHeadEventId: competition.audit_head_event_id,
        auditHeadHash: competition.audit_head_hash,
      });

      let batchResults: D1Result[];
      try {
        batchResults = await this.db.batch(built.statements);
      } catch (err) {
        const concurrentReplay = await this.checkExistingIdempotencyRecord(
          intent.competitionId,
          actor.actorId,
          intent.idempotencyKey,
          requestFingerprint,
        );
        if (concurrentReplay) {
          return { status: "replayed", receipt: concurrentReplay };
        }

        const classified = classifyDatabaseError(err);
        if (classified.code === "AUDIT_CHAIN_CONFLICT" && attempt < this.maxAuditChainRetries) {
          await sleepWithJitter();
          continue;
        }
        throw classified;
      }

      this.assertBatchChanges(batchResults, built.statements.length);

      return {
        status: "committed",
        receipt: built.receipt,
      };
    }

    throw new MutationError(
      "AUDIT_CHAIN_CONFLICT",
      "Could not commit mutation after bounded audit-chain contention retries; please retry.",
    );
  }

  private async buildAuditedMutationStatements(params: PreparedMutationParams): Promise<{
    readonly statements: D1PreparedStatement[];
    readonly receipt: MutationReceipt;
    readonly nextAuditHeadSeq: number;
    readonly nextAuditHeadEventId: string;
    readonly nextAuditHeadHash: string;
  }> {
    const newVersionNumber = params.expectedVersion + 1;
    const newVersionId = this.idGenerator.nextId("pv");
    const auditEventId = this.idGenerator.nextId("evt");
    const requestId = this.idGenerator.nextId("req");
    const originalVersionId =
      params.expectedVersion === 0 ? newVersionId : params.originalVersionId;
    const nextSequenceNumber = params.auditHeadSeq + 1;

    const eventHash = await computeAuditEventHash({
      schemaVersion: 1,
      id: auditEventId,
      competitionId: params.competitionId,
      sequenceNumber: nextSequenceNumber,
      actionType: params.actionType,
      actorId: params.actorId,
      actorRole: params.actorRole,
      identityAssurance: params.identityAssurance,
      participantId: params.participantId,
      questionId: params.questionId,
      serverTimestamp: params.serverTimestamp,
      previousVersionId: params.previousVersionId,
      newVersionId,
      previousVersionNumber: params.expectedVersion,
      newVersionNumber,
      beforeValueJson: params.beforeValueJson,
      afterValueJson: params.canonicalValueJson,
      reason: params.reason,
      evidenceRef: params.evidenceRef,
      requestId,
      idempotencyKey: params.idempotencyKey,
      previousEventId: params.auditHeadEventId,
      previousEventHash: params.auditHeadHash,
    });

    const statements: D1PreparedStatement[] = [
      this.db
        .prepare(
          `INSERT INTO audit_events (
             id, schema_version, competition_id, sequence_number, action_type,
             actor_id, actor_role, identity_assurance, participant_id, question_id,
             server_timestamp, previous_version_id, new_version_id,
             previous_version_number, new_version_number,
             before_value_json, after_value_json, reason, evidence_ref,
             request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash
           ) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
        )
        .bind(
          auditEventId,
          params.competitionId,
          nextSequenceNumber,
          params.actionType,
          params.actorId,
          params.actorRole,
          params.identityAssurance,
          params.participantId,
          params.questionId,
          params.serverTimestamp,
          params.previousVersionId,
          newVersionId,
          params.expectedVersion,
          newVersionNumber,
          params.beforeValueJson,
          params.canonicalValueJson,
          params.reason,
          params.evidenceRef,
          requestId,
          params.idempotencyKey,
          params.auditHeadEventId,
          params.auditHeadHash,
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
          params.serverTimestamp,
          params.competitionId,
        ),
      this.db
        .prepare(
          `INSERT INTO prediction_versions (
             id, competition_id, participant_id, question_id, version_number,
             action_kind, value_json, previous_version_id, audit_event_id,
             created_at, created_by_actor_id, created_by_role, identity_assurance, request_id
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
        )
        .bind(
          newVersionId,
          params.competitionId,
          params.participantId,
          params.questionId,
          newVersionNumber,
          params.actionKind,
          params.canonicalValueJson,
          params.previousVersionId,
          auditEventId,
          params.serverTimestamp,
          params.actorId,
          params.actorRole,
          params.identityAssurance,
          requestId,
        ),
      params.expectedVersion === 0
        ? this.db
            .prepare(
              `INSERT INTO effective_predictions (
                 competition_id, participant_id, question_id,
                 current_version_number, current_version_id, original_version_id,
                 last_audit_event_id, updated_at
               ) VALUES (?, ?, ?, 1, ?, ?, ?, ?)`,
            )
            .bind(
              params.competitionId,
              params.participantId,
              params.questionId,
              newVersionId,
              originalVersionId,
              auditEventId,
              params.serverTimestamp,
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
              params.serverTimestamp,
              params.competitionId,
              params.participantId,
              params.questionId,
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
          params.competitionId,
          params.actorId,
          params.idempotencyKey,
          requestId,
          params.requestFingerprint,
          params.actionKind,
          params.participantId,
          params.questionId,
          newVersionId,
          newVersionNumber,
          auditEventId,
          params.serverTimestamp,
        ),
    ];

    return {
      statements,
      nextAuditHeadSeq: nextSequenceNumber,
      nextAuditHeadEventId: auditEventId,
      nextAuditHeadHash: eventHash,
      receipt: {
        competitionId: params.competitionId,
        participantId: params.participantId,
        questionId: params.questionId,
        actionKind: params.actionKind,
        identityAssurance: params.identityAssurance,
        versionId: newVersionId,
        versionNumber: newVersionNumber,
        previousVersionId: params.previousVersionId,
        previousVersionNumber: params.expectedVersion,
        originalVersionId,
        auditEventId,
        auditSequenceNumber: nextSequenceNumber,
        auditEventHash: eventHash,
        requestId,
        idempotencyKey: params.idempotencyKey,
        serverTimestamp: params.serverTimestamp,
      },
    };
  }

  private assertBatchChanges(batchResults: D1Result[], expectedStatements: number): void {
    if (batchResults.length !== expectedStatements) {
      throw new MutationError(
        "TRANSACTION_ABORTED",
        `Unexpected D1 batch result count (${batchResults.length}, expected ${expectedStatements}).`,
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
           ir.idempotency_key,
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
           ae.identity_assurance,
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

    return mapIdempotencyRowToReceipt(competitionId, existing);
  }

  private async checkExistingBatchIdempotency(
    competitionId: string,
    actorId: string,
    keyRangeStart: string,
    keyRangeEnd: string,
    items: readonly {
      readonly itemIdempotencyKey: string;
      readonly requestFingerprint: string;
    }[],
  ): Promise<readonly MutationReceipt[] | null> {
    const existingRows = await this.db
      .prepare(
        `SELECT
           ir.idempotency_key,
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
           ae.identity_assurance,
           ep.original_version_id
         FROM idempotency_records ir
         JOIN audit_events ae ON ae.id = ir.audit_event_id
         JOIN effective_predictions ep
           ON ep.competition_id = ir.competition_id
          AND ep.participant_id = ir.participant_id
          AND ep.question_id = ir.question_id
         WHERE ir.competition_id = ?
           AND ir.actor_id = ?
           AND ir.idempotency_key >= ?
           AND ir.idempotency_key < ?`,
      )
      .bind(competitionId, actorId, keyRangeStart, keyRangeEnd)
      .all<RawIdempotencyLookupRow>();

    if (existingRows.results.length === 0) {
      return null;
    }

    if (existingRows.results.length !== items.length) {
      throw new MutationError(
        "IDEMPOTENCY_CONFLICT",
        "Batch idempotency key has already been used for a different set of questions.",
      );
    }

    const byKey = new Map<string, RawIdempotencyLookupRow>();
    for (const row of existingRows.results) {
      byKey.set(row.idempotency_key, row);
    }

    const receipts: MutationReceipt[] = [];
    for (const item of items) {
      const match = byKey.get(item.itemIdempotencyKey);
      if (!match || match.request_fingerprint !== item.requestFingerprint) {
        throw new MutationError(
          "IDEMPOTENCY_CONFLICT",
          "Batch idempotency key has already been used for a different submission payload.",
        );
      }
      receipts.push(mapIdempotencyRowToReceipt(competitionId, match));
    }

    return receipts;
  }
}

function mapIdempotencyRowToReceipt(
  competitionId: string,
  row: RawIdempotencyLookupRow,
): MutationReceipt {
  return {
    competitionId,
    participantId: row.participant_id,
    questionId: row.question_id,
    actionKind: row.action_kind,
    identityAssurance: row.identity_assurance,
    versionId: row.resulting_version_id,
    versionNumber: row.resulting_version_number,
    previousVersionId: row.previous_version_id,
    previousVersionNumber: row.previous_version_number,
    originalVersionId: row.original_version_id,
    auditEventId: row.audit_event_id,
    auditSequenceNumber: row.sequence_number,
    auditEventHash: row.event_hash,
    requestId: row.request_id,
    idempotencyKey: row.idempotency_key,
    serverTimestamp: row.recorded_at,
  };
}

async function sleepWithJitter(): Promise<void> {
  const randomWord = crypto.getRandomValues(new Uint32Array(1))[0] ?? 0;
  const backoffMs = 1 + (randomWord % 6);
  await new Promise<void>((resolve) => setTimeout(resolve, backoffMs));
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
    case "admin_submit":
      return "prediction.admin_submitted";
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

  if (
    rawMessage.includes("COMPETITION_NOT_OPEN") ||
    rawMessage.includes("BEFORE_OPENING_TIME") ||
    rawMessage.includes("HISTORICAL_COMPETITION_READ_ONLY")
  ) {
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

  if (rawMessage.includes("UNAUTHORIZED_ACTOR") || rawMessage.includes("INACTIVE_USER")) {
    return new MutationError(
      "UNAUTHORIZED",
      "Actor lacks active authorization in this competition; transaction rolled back.",
    );
  }

  if (
    rawMessage.includes("IMMUTABLE_RECORD") ||
    rawMessage.includes("IMMUTABLE_ORIGINAL_REFERENCE") ||
    rawMessage.includes("IMMUTABLE_HISTORICAL_RECORD") ||
    rawMessage.includes("FORBIDDEN_DELETE")
  ) {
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
