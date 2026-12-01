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
