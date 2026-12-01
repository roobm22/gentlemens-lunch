import {
  type AuditChainVerificationResult,
  type ExternalAuditCheckpoint,
  verifyCompetitionAuditChain,
} from "./audit-verifier.js";
import {
  type AuthenticatedActor,
  isVerifiedLocalTestRuntime,
  requireAuthenticatedActor,
} from "./auth.js";
import {
  type AuditEventHashInput,
  type RequestFingerprintInput,
  canonicalJson,
  computeAuditEventHash,
  computeRequestFingerprint,
  sha256Hex,
} from "./canonical-hash.js";
import { MutationError, type MutationErrorCode } from "./errors.js";
import {
  type AdminRepairPredictionCommand,
  AuditedPredictionService,
  type AuditedPredictionServiceOptions,
  type SubmitOrReviseCommand,
  type WithdrawPredictionCommand,
} from "./prediction-service.js";
import type {
  ActorRole,
  AuditActionType,
  AuditEventRecord,
  Clock,
  ClosestUnit,
  CompetitionLifecycleState,
  CompetitionRecord,
  EffectivePredictionRecord,
  Env,
  IdGenerator,
  MutatingActorRole,
  MutationReceipt,
  MutationResult,
  ParticipantRecord,
  PredictionActionKind,
  PredictionAnswer,
  PredictionVersionRecord,
  QuestionConfig,
  QuestionRecord,
  QuestionType,
  RedactedActivityEvent,
  RosterRole,
  RuntimeEnvironment,
} from "./types.js";
import {
  assertNoSecretMaterial,
  parseQuestionConfig,
  validateAndCanonicalizeAnswer,
  validateExpectedVersion,
  validateIdempotencyKey,
  validateIsoUtcMillisTimestamp,
  validateRequiredNonEmptyText,
  validateScopedId,
} from "./validation.js";

export {
  AuditedPredictionService,
  MutationError,
  assertNoSecretMaterial,
  canonicalJson,
  computeAuditEventHash,
  computeRequestFingerprint,
  isVerifiedLocalTestRuntime,
  parseQuestionConfig,
  requireAuthenticatedActor,
  sha256Hex,
  validateAndCanonicalizeAnswer,
  validateExpectedVersion,
  validateIdempotencyKey,
  validateIsoUtcMillisTimestamp,
  validateRequiredNonEmptyText,
  validateScopedId,
  verifyCompetitionAuditChain,
};

export type {
  ActorRole,
  AdminRepairPredictionCommand,
  AuditActionType,
  AuditChainVerificationResult,
  AuditEventHashInput,
  AuditEventRecord,
  AuditedPredictionServiceOptions,
  AuthenticatedActor,
  Clock,
  ClosestUnit,
  CompetitionLifecycleState,
  CompetitionRecord,
  EffectivePredictionRecord,
  Env,
  ExternalAuditCheckpoint,
  IdGenerator,
  MutatingActorRole,
  MutationErrorCode,
  MutationReceipt,
  MutationResult,
  ParticipantRecord,
  PredictionActionKind,
  PredictionAnswer,
  PredictionVersionRecord,
  QuestionConfig,
  QuestionRecord,
  QuestionType,
  RedactedActivityEvent,
  RequestFingerprintInput,
  RosterRole,
  RuntimeEnvironment,
  SubmitOrReviseCommand,
  WithdrawPredictionCommand,
};

const SECURITY_HEADERS: Record<string, string> = {
  "Content-Type": "application/json; charset=utf-8",
  "Cache-Control": "no-store, no-cache, must-revalidate, private",
  "Pragma": "no-cache",
  "X-Content-Type-Options": "nosniff",
};

function jsonResponse(status: number, body: Record<string, unknown>): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: SECURITY_HEADERS,
  });
}

/**
 * Phase 1 Cloudflare Worker entrypoint.
 *
 * Intentionally exposes NO unauthenticated or public write endpoints and does NOT
 * export synthetic actor or seeding helpers.
 * Authenticated participant claim/session routes and administrator routes
 * belong to Phase 2 (#4, #22) after origin/cookie review (#21).
 */
export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    if (env.ENVIRONMENT === "local_test" && !isVerifiedLocalTestRuntime()) {
      return jsonResponse(500, {
        error: "MISCONFIGURED_ENVIRONMENT",
        message: "local_test environment is prohibited outside the verified test harness.",
      });
    }

    const url = new URL(request.url);

    if (request.method === "GET" && url.pathname === "/health") {
      return jsonResponse(200, {
        status: "ok",
        service: "gentlemens-lunch-worker",
        phase: "foundation",
        publicWritesEnabled: false,
      });
    }

    if (
      request.method === "POST" ||
      request.method === "PUT" ||
      request.method === "PATCH" ||
      request.method === "DELETE"
    ) {
      return jsonResponse(401, {
        error: "UNAUTHENTICATED",
        message: "Public write endpoints are disabled; authenticated session required.",
      });
    }

    return jsonResponse(404, {
      error: "NOT_FOUND",
      message: "Route not found.",
    });
  },
} satisfies ExportedHandler<Env>;
