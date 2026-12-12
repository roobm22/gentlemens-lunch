import { env as workerRuntimeEnv } from "cloudflare:workers";
import { MutationError } from "./errors.js";
import type { IdentityAssurance, MutatingActorRole } from "./types.js";
import { validateScopedId } from "./validation.js";

const AUTHENTICATED_ACTOR_BRAND: unique symbol = Symbol("AuthenticatedActorBrand");
const SELF_SELECTED_ACTOR_BRAND: unique symbol = Symbol("SelfSelectedParticipantActorBrand");

/**
 * Checks the trusted Workers runtime bindings (never caller-supplied input)
 * to confirm code is executing inside the isolated Vitest Miniflare harness.
 */
export function isVerifiedLocalTestRuntime(): boolean {
  try {
    const runtimeRecord = workerRuntimeEnv as unknown as Record<string, unknown>;
    return (
      runtimeRecord.ENVIRONMENT === "local_test" &&
      Array.isArray(runtimeRecord.TEST_MIGRATIONS)
    );
  } catch {
    return false;
  }
}

/**
 * Branded authenticated actor representation (verified local test harness or
 * verified Cloudflare operator) for privileged reads and evidenced repairs.
 */
export interface AuthenticatedActor {
  readonly [AUTHENTICATED_ACTOR_BRAND]: true;
  readonly actorId: string;
  readonly role: MutatingActorRole;
  readonly competitionId: string;
  readonly authMode: "synthetic_local_only" | "verified_operator";
  readonly identityAssurance: Extract<
    IdentityAssurance,
    "synthetic_local_test" | "verified_operator"
  >;
}

/**
 * Branded participant identity for public prediction writes. Since 2026-12-04 the
 * HTTP layer builds it only after resolving the contestant's own private
 * invitation token (`api.ts`), never from a name the caller typed, and records
 * `identityAssurance = "invitation_link"` (migration 0008, issue #63). Rows written
 * earlier keep `"self_selected"`. The type keeps its historical name.
 * Possession of the link is not an independently verified identity, so the actor
 * still marks `isAuthenticated: false` and can NEVER be used for private reads,
 * submission history, or administrative actions.
 */
export interface SelfSelectedParticipantActor {
  readonly [SELF_SELECTED_ACTOR_BRAND]: true;
  readonly actorId: string;
  readonly role: "participant";
  readonly competitionId: string;
  readonly authMode: "trust_self_selected";
  readonly identityAssurance: "invitation_link";
  readonly isAuthenticated: false;
}

export type ParticipantSubmissionActor = AuthenticatedActor | SelfSelectedParticipantActor;

export interface SyntheticActorInput {
  readonly actorId: string;
  readonly role: MutatingActorRole;
  readonly competitionId: string;
  readonly environment: string;
}

export interface SelfSelectedParticipantInput {
  readonly participantId: string;
  readonly competitionId: string;
}

/**
 * Creates the participant actor for public prediction submissions and
 * withdrawals. Callers on the public HTTP path must derive the input from a
 * resolved invitation (see `requireInvitationForWrite` in `api.ts`). The actor
 * grants ZERO read access to hidden answers or historical records.
 */
export function createSelfSelectedParticipantActor(
  input: SelfSelectedParticipantInput,
): SelfSelectedParticipantActor {
  const actorId = validateScopedId(input.participantId, "participantId");
  const competitionId = validateScopedId(input.competitionId, "competitionId");
  return Object.freeze({
    [SELF_SELECTED_ACTOR_BRAND]: true as const,
    actorId,
    role: "participant" as const,
    competitionId,
    authMode: "trust_self_selected" as const,
    identityAssurance: "invitation_link" as const,
    isAuthenticated: false as const,
  });
}

/**
 * Internal test-harness helper consumed exclusively by `worker/test/helpers.ts`.
 * Never re-exported from `worker/src/index.ts`.
 */
export function mintSyntheticLocalActorForTestHarness(
  input: SyntheticActorInput,
): AuthenticatedActor {
  if (!isVerifiedLocalTestRuntime() || input.environment !== "local_test") {
    throw new MutationError(
      "UNAUTHENTICATED",
      "Synthetic local actors are restricted to the verified local_test runtime and cannot be used for staging or production authentication.",
    );
  }

  const actorId = validateScopedId(input.actorId, "actorId");
  const competitionId = validateScopedId(input.competitionId, "competitionId");
  if (input.role !== "participant" && input.role !== "admin") {
    throw new MutationError("INVALID_INPUT", "Invalid actor role.");
  }

  return Object.freeze({
    [AUTHENTICATED_ACTOR_BRAND]: true as const,
    actorId,
    role: input.role,
    competitionId,
    authMode: "synthetic_local_only" as const,
    identityAssurance: "synthetic_local_test" as const,
  });
}

export function isAuthenticatedActor(candidate: unknown): candidate is AuthenticatedActor {
  return (
    typeof candidate === "object" &&
    candidate !== null &&
    AUTHENTICATED_ACTOR_BRAND in candidate &&
    (candidate as Record<symbol, unknown>)[AUTHENTICATED_ACTOR_BRAND] === true
  );
}

export function isSelfSelectedParticipantActor(
  candidate: unknown,
): candidate is SelfSelectedParticipantActor {
  return (
    typeof candidate === "object" &&
    candidate !== null &&
    SELF_SELECTED_ACTOR_BRAND in candidate &&
    (candidate as Record<symbol, unknown>)[SELF_SELECTED_ACTOR_BRAND] === true
  );
}

export function requireAuthenticatedActor(
  candidate: unknown,
  expectedCompetitionId: string,
  options: { readonly allowSyntheticLocalActor: boolean },
): AuthenticatedActor {
  if (!isAuthenticatedActor(candidate)) {
    throw new MutationError(
      "UNAUTHENTICATED",
      "Operation requires a verified authenticated actor context.",
    );
  }

  if (candidate.authMode === "synthetic_local_only" && !options.allowSyntheticLocalActor) {
    throw new MutationError(
      "UNAUTHENTICATED",
      "Synthetic test actors are forbidden outside the isolated local_test runtime.",
    );
  }

  if (candidate.competitionId !== expectedCompetitionId) {
    throw new MutationError(
      "UNAUTHORIZED",
      "Actor session is bound to a different competition.",
    );
  }

  return candidate;
}

export function requireParticipantSubmissionActor(
  candidate: unknown,
  expectedCompetitionId: string,
  options: { readonly allowSyntheticLocalActor: boolean },
): ParticipantSubmissionActor {
  if (isSelfSelectedParticipantActor(candidate)) {
    if (candidate.competitionId !== expectedCompetitionId) {
      throw new MutationError(
        "UNAUTHORIZED",
        "Self-selected participant identity is bound to a different competition.",
      );
    }
    return candidate;
  }

  return requireAuthenticatedActor(candidate, expectedCompetitionId, options);
}
