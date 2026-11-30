import { MutationError } from "./errors.js";
import type { MutatingActorRole } from "./types.js";
import { validateScopedId } from "./validation.js";

const AUTHENTICATED_ACTOR_BRAND: unique symbol = Symbol("AuthenticatedActorBrand");

/**
 * Branded actor representation so application services cannot be invoked with
 * unverified plain objects or raw roster selections.
 *
 * Phase 1 provides only `createSyntheticLocalActor` for isolated local D1 tests.
 * Phase 2 (#4, #22) will issue branded actors exclusively from verified HttpOnly
 * participant sessions and administrator identity verification.
 */
export interface AuthenticatedActor {
  readonly [AUTHENTICATED_ACTOR_BRAND]: true;
  readonly actorId: string;
  readonly role: MutatingActorRole;
  readonly competitionId: string;
  readonly authMode: "synthetic_local_only";
}

export interface SyntheticActorInput {
  readonly actorId: string;
  readonly role: MutatingActorRole;
  readonly competitionId: string;
  readonly environment: string;
}

export function createSyntheticLocalActor(input: SyntheticActorInput): AuthenticatedActor {
  if (input.environment !== "local_test") {
    throw new MutationError(
      "UNAUTHENTICATED",
      "Synthetic local actor is restricted to local_test environment and cannot be used for live authentication.",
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
  });
}

export function requireAuthenticatedActor(
  candidate: unknown,
  expectedCompetitionId: string,
): AuthenticatedActor {
  if (
    typeof candidate !== "object" ||
    candidate === null ||
    !(AUTHENTICATED_ACTOR_BRAND in candidate) ||
    (candidate as Record<symbol, unknown>)[AUTHENTICATED_ACTOR_BRAND] !== true
  ) {
    throw new MutationError(
      "UNAUTHENTICATED",
      "Mutation requires a verified authenticated actor context.",
    );
  }

  const actor = candidate as AuthenticatedActor;
  if (actor.competitionId !== expectedCompetitionId) {
    throw new MutationError(
      "UNAUTHORIZED",
      "Actor session is bound to a different competition.",
    );
  }

  return actor;
}
