import {
  type AuthenticatedActor,
  mintSyntheticLocalActorForTestHarness,
  type SyntheticActorInput,
} from "../src/auth.js";

export {
  seedSyntheticCompetition,
  type SeedParticipantInput,
  type SeedQuestionInput,
  type SeedSyntheticCompetitionInput,
} from "./seed.js";

export function createSyntheticLocalActor(input: SyntheticActorInput): AuthenticatedActor {
  return mintSyntheticLocalActorForTestHarness(input);
}

export type FaultBatchStage =
  | "insert_audit_event"
  | "advance_competition_audit_head"
  | "insert_prediction_version"
  | "upsert_effective_prediction"
  | "insert_idempotency_record";

const STAGE_INDEX: Record<FaultBatchStage, number> = {
  insert_audit_event: 0,
  advance_competition_audit_head: 1,
  insert_prediction_version: 2,
  upsert_effective_prediction: 3,
  insert_idempotency_record: 4,
};

export interface FaultInjectionOptions {
  readonly failStage?: FaultBatchStage;
  readonly omitStage?: FaultBatchStage;
  readonly zeroRowStage?: FaultBatchStage;
  readonly zeroReportedChangesStage?: FaultBatchStage;
}

/**
 * Test-only D1Database proxy for simulating statement failures, omitted statements,
 * zero-row UPDATEs, or unexpected `meta.changes` driver behavior without embedding
 * fault-injection hooks into production service code.
 */
export function createFaultInjectingDb(
  baseDb: D1Database,
  options: FaultInjectionOptions,
): D1Database {
  return {
    prepare: (query: string) => baseDb.prepare(query),
    dump: () => baseDb.dump(),
    exec: (query: string) => baseDb.exec(query),
    withSession: (constraintOrBookmark?: string) => baseDb.withSession(constraintOrBookmark),
    batch: async <T = unknown>(statements: D1PreparedStatement[]) => {
      let nextStatements = [...statements];

      if (options.failStage !== undefined) {
        const idx = STAGE_INDEX[options.failStage];
        if (idx < nextStatements.length) {
          nextStatements[idx] = baseDb.prepare(
            "INSERT INTO nonexistent_fault_table (id) VALUES ('boom')",
          );
        }
      }

      if (options.zeroRowStage !== undefined) {
        const idx = STAGE_INDEX[options.zeroRowStage];
        if (idx < nextStatements.length) {
          nextStatements[idx] = baseDb.prepare(
            "UPDATE competitions SET updated_at = '2026-11-30T18:00:00.000Z' WHERE id = 'NO_MATCH'",
          );
        }
      }

      if (options.omitStage !== undefined) {
        const idx = STAGE_INDEX[options.omitStage];
        nextStatements = nextStatements.filter((_, stmtIdx) => stmtIdx !== idx);
      }

      const results = await baseDb.batch<T>(nextStatements);

      if (options.zeroReportedChangesStage !== undefined) {
        const idx = STAGE_INDEX[options.zeroReportedChangesStage];
        return results.map((res, resIdx) =>
          resIdx === idx
            ? {
                ...res,
                meta: {
                  ...res.meta,
                  changes: 0,
                },
              }
            : res,
        );
      }

      return results;
    },
  };
}

/**
 * Synthetic private invitations for HTTP write tests. Every public participant
 * write now requires the contestant's own invitation token, so tests mint a
 * deterministic synthetic one per contestant instead of relying on name selection.
 */
export const INVITATION_HEADER_NAME = "X-GL-Invitation";

export async function syntheticInvitationToken(
  competitionId: string,
  participantId: string,
  generation = 1,
): Promise<string> {
  const digest = new Uint8Array(
    await crypto.subtle.digest(
      "SHA-256",
      new TextEncoder().encode(`synthetic-test-invitation:${competitionId}:${participantId}:${generation}`),
    ),
  );
  return btoa(String.fromCharCode(...digest))
    .replaceAll("+", "-")
    .replaceAll("/", "_")
    .replace(/=+$/, "");
}

/** Inserts (idempotently) a synthetic invitation and returns its raw token, or null when the contestant is not on the roster. */
export async function ensureSyntheticInvitation(
  db: D1Database,
  competitionId: string,
  participantId: string,
  options: { readonly generation?: number; readonly expiresAt?: string } = {},
): Promise<string | null> {
  const generation = options.generation ?? 1;
  const token = await syntheticInvitationToken(competitionId, participantId, generation);
  const digestBytes = new Uint8Array(
    await crypto.subtle.digest(
      "SHA-256",
      new TextEncoder().encode(`gentlemens-lunch.invitation.v1:${token}`),
    ),
  );
  const tokenDigest = Array.from(digestBytes, (b) => b.toString(16).padStart(2, "0")).join("");
  try {
    await db
      .prepare(
        `INSERT OR IGNORE INTO participant_invitations
           (id, competition_id, participant_id, token_digest, created_at, expires_at)
         VALUES (?, ?, ?, ?, '2026-11-26T00:00:00.000Z', ?)`,
      )
      .bind(
        `synthetic-inv-${competitionId}-${participantId}-${generation}`.slice(0, 96),
        competitionId,
        participantId,
        tokenDigest,
        options.expiresAt ?? "2099-01-01T00:00:00.000Z",
      )
      .run();
  } catch {
    return null;
  }
  return token;
}

const PARTICIPANT_WRITE_PATH = /^\/api\/competitions\/([^/]+)\/(?:predictions|submissions|predictions\/withdraw)$/;

/**
 * Adds the synthetic invitation header to a participant write unless the caller
 * supplied an `X-GL-Invitation` header (even an empty one, to test the tokenless case).
 */
export async function withSyntheticInvitation(
  db: D1Database,
  method: string,
  path: string,
  body: unknown,
  headers: Record<string, string> | undefined,
): Promise<Record<string, string>> {
  const out = { ...(headers ?? {}) };
  if (Object.keys(out).some((k) => k.toLowerCase() === INVITATION_HEADER_NAME.toLowerCase())) {
    return out;
  }
  const match = PARTICIPANT_WRITE_PATH.exec(path.split("?")[0] ?? "");
  const participantId =
    body !== null && typeof body === "object" ? (body as { participantId?: unknown }).participantId : undefined;
  if (method === "POST" && match && typeof participantId === "string") {
    const token = await ensureSyntheticInvitation(db, decodeURIComponent(match[1]!), participantId);
    if (token !== null) out[INVITATION_HEADER_NAME] = token;
  }
  return out;
}
