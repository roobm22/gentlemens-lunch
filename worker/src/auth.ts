import { env as workerRuntimeEnv } from "cloudflare:workers";
import { MutationError } from "./errors.js";
import type { MutatingActorRole } from "./types.js";
import { validateScopedId } from "./validation.js";

const AUTHENTICATED_ACTOR_BRAND: unique symbol = Symbol("AuthenticatedActorBrand");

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
 * Branded actor representation so application services cannot be invoked with
 * unverified plain objects or raw roster selections.
 *
 * Phase 1 provides only local test actors via `worker/test/helpers.ts`.
 * Phase 2 (#4, #22) will issue `"verified_session"` actors exclusively from
 * verified HttpOnly participant sessions and administrator identity verification.
 */
export interface AuthenticatedActor {
  readonly [AUTHENTICATED_ACTOR_BRAND]: true;
  readonly actorId: string;
  readonly role: MutatingActorRole;
  readonly competitionId: string;
  readonly authMode: "synthetic_local_only" | "verified_session";
}

export interface SyntheticActorInput {
  readonly actorId: string;
  readonly role: MutatingActorRole;
  readonly competitionId: string;
  readonly environment: string;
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
  });
}

export function requireAuthenticatedActor(
  candidate: unknown,
  expectedCompetitionId: string,
  options: { readonly allowSyntheticLocalActor: boolean },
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
  if (actor.authMode === "synthetic_local_only" && !options.allowSyntheticLocalActor) {
    throw new MutationError(
      "UNAUTHENTICATED",
      "Synthetic test actors are forbidden outside the isolated local_test runtime.",
    );
  }

  if (actor.competitionId !== expectedCompetitionId) {
    throw new MutationError(
      "UNAUTHORIZED",
      "Actor session is bound to a different competition.",
    );
  }

  return actor;
}
