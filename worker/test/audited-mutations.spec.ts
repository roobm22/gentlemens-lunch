import { applyD1Migrations, env, reset, SELF } from "cloudflare:test";
import { beforeEach, describe, expect, it } from "vitest";
import {
  AuditedPredictionService,
  type Clock,
  MutationError,
  verifyCompetitionAuditChain,
} from "../src/index.js";
import {
  createFaultInjectingDb,
  createSyntheticLocalActor,
  type FaultBatchStage,
  seedSyntheticCompetition,
} from "./helpers.js";

class ManualClock implements Clock {
  private currentIso: string;

  public constructor(initialIso: string) {
    this.currentIso = initialIso;
  }

  public nowIsoUtc(): string {
    return this.currentIso;
  }

  public setIsoUtc(nextIso: string): void {
    this.currentIso = nextIso;
  }
}

const COMP_ID = "SYNTH-GL27";
// Exclusive midnight ET on Dec 5, 2026 = 05:00:00.000Z (includes all of 11:59 PM ET on Dec 4).
const OPENS_AT = "2026-11-26T12:00:00.000Z";
const EXCLUSIVE_CUTOFF_AT = "2026-12-05T05:00:00.000Z";
const EARLY_QUESTION_CUTOFF_AT = "2026-12-02T00:00:00.000Z";

async function seedDefaultSyntheticFixture(db: D1Database): Promise<void> {
  await seedSyntheticCompetition(db, {
    competitionId: COMP_ID,
    year: 2027,
    title: "Synthetic Gentlemen's Lunch 2027 Test Fixture",
    lifecycleState: "open",
    opensAt: OPENS_AT,
    exclusiveCutoffAt: EXCLUSIVE_CUTOFF_AT,
    createdAt: "2026-11-26T00:00:00.000Z",
    participants: [
      { participantId: "robert", displayName: "Robert", rosterRole: "admin" },
      { participantId: "jack", displayName: "Jack", rosterRole: "admin" },
      { participantId: "bob", displayName: "Bob", rosterRole: "participant" },
      { participantId: "pablo", displayName: "Pablo", rosterRole: "participant" },
    ],
    questions: [
      {
        questionId: "super_bowl",
        prompt: "Synthetic Super Bowl winner",
        questionType: "winner_runnerup",
        config: {
          choices: ["Buffalo Bills", "Detroit Lions", "Kansas City Chiefs"],
          points: [5, 3],
        },
        sortOrder: 1,
      },
      {
        questionId: "sp500",
        prompt: "Synthetic S&P 500 close",
        questionType: "closest",
        config: { unit: "index", points: [5, 3, 1] },
        sortOrder: 2,
      },
      {
        questionId: "mlb_opening",
        prompt: "Synthetic Opening Day date",
        questionType: "closest",
        config: { unit: "date", points: [5, 3, 1] },
        questionCutoffAt: EARLY_QUESTION_CUTOFF_AT,
        sortOrder: 3,
      },
      {
        questionId: "mag7",
        prompt: "Synthetic Mag 7 ranking",
        questionType: "ranking",
        config: {
          items: ["AAPL", "AMZN", "GOOG", "META", "MSFT", "NVDA", "TSLA"],
          points: [5, 3, 1],
        },
        sortOrder: 4,
      },
    ],
  });
}

async function countRows(db: D1Database, table: string): Promise<number> {
  const row = await db
    .prepare(`SELECT COUNT(*) AS count FROM ${table}`)
    .first<{ readonly count: number }>();
  return row?.count ?? 0;
}

async function expectErrorCode(
  promise: Promise<unknown>,
  expectedCode: MutationError["code"],
): Promise<MutationError> {
  try {
    await promise;
  } catch (err) {
    expect(err).toBeInstanceOf(MutationError);
    const mutationErr = err as MutationError;
    expect(mutationErr.code).toBe(expectedCode);
    return mutationErr;
  }
  throw new Error(`Expected promise to reject with MutationError('${expectedCode}'), but it resolved.`);
}

describe("Audited D1 Prediction Foundation", () => {
  let clock: ManualClock;
  let service: AuditedPredictionService;

  beforeEach(async () => {
    await reset();
    await applyD1Migrations(env.DB, env.TEST_MIGRATIONS);

    clock = new ManualClock("2026-11-30T18:00:00.000Z");
    service = new AuditedPredictionService({
      db: env.DB,
      environment: "local_test",
      clock,
    });
    await seedDefaultSyntheticFixture(env.DB);
  });

  it("applies versioned D1 migrations idempotently without losing committed records", async () => {
    const bob = createSyntheticLocalActor({
      actorId: "bob",
      role: "participant",
      competitionId: COMP_ID,
      environment: "local_test",
    });

    await service.submitOrRevisePrediction(bob, {
      competitionId: COMP_ID,
      participantId: "bob",
      questionId: "sp500",
      expectedVersion: 0,
      answer: { kind: "number", value: 6150 },
      idempotencyKey: "migration-idem-test",
    });

    // Re-running applyD1Migrations on an already migrated DB is a safe no-op
    await applyD1Migrations(env.DB, env.TEST_MIGRATIONS);
    expect(await countRows(env.DB, "prediction_versions")).toBe(1);
    expect(await countRows(env.DB, "audit_events")).toBe(1);
  });

  it("commits initial submission, versioned revisions, withdrawal, and admin repair with intact original history and hash chain", async () => {
    const bob = createSyntheticLocalActor({
      actorId: "bob",
      role: "participant",
      competitionId: COMP_ID,
      environment: "local_test",
    });
    const robertAdmin = createSyntheticLocalActor({
      actorId: "robert",
      role: "admin",
      competitionId: COMP_ID,
      environment: "local_test",
    });

    // 1. Initial submission (v1)
    const v1Result = await service.submitOrRevisePrediction(bob, {
      competitionId: COMP_ID,
      participantId: "bob",
      questionId: "super_bowl",
      expectedVersion: 0,
      answer: { kind: "text", value: "buffalo bills" }, // Normalized to canonical choice casing
      idempotencyKey: "bob-sb-v1",
    });

    expect(v1Result.status).toBe("committed");
    expect(v1Result.receipt.versionNumber).toBe(1);
    expect(v1Result.receipt.previousVersionNumber).toBe(0);
    expect(v1Result.receipt.previousVersionId).toBeNull();
    expect(v1Result.receipt.originalVersionId).toBe(v1Result.receipt.versionId);
    expect(v1Result.receipt.auditSequenceNumber).toBe(1);
    expect(v1Result.receipt.serverTimestamp).toBe("2026-11-30T18:00:00.000Z");

    // 2. Versioned revision (v2) at a later server instant
    clock.setIsoUtc("2026-12-01T14:30:00.000Z");
    const v2Result = await service.submitOrRevisePrediction(bob, {
      competitionId: COMP_ID,
      participantId: "bob",
      questionId: "super_bowl",
      expectedVersion: 1,
      answer: { kind: "text", value: "Detroit Lions" },
      idempotencyKey: "bob-sb-v2",
    });

    expect(v2Result.status).toBe("committed");
    expect(v2Result.receipt.versionNumber).toBe(2);
    expect(v2Result.receipt.previousVersionNumber).toBe(1);
    expect(v2Result.receipt.previousVersionId).toBe(v1Result.receipt.versionId);
    expect(v2Result.receipt.originalVersionId).toBe(v1Result.receipt.versionId);
    expect(v2Result.receipt.auditSequenceNumber).toBe(2);
    expect(v2Result.receipt.serverTimestamp).toBe("2026-12-01T14:30:00.000Z");

    // 3. Withdrawal creates v3 without deleting v1 or v2
    clock.setIsoUtc("2026-12-02T09:15:00.000Z");
    const v3Result = await service.withdrawPrediction(bob, {
      competitionId: COMP_ID,
      participantId: "bob",
      questionId: "super_bowl",
      expectedVersion: 2,
      idempotencyKey: "bob-sb-v3-withdraw",
    });

    expect(v3Result.receipt.versionNumber).toBe(3);
    expect(v3Result.receipt.actionKind).toBe("withdraw");
    expect(v3Result.receipt.originalVersionId).toBe(v1Result.receipt.versionId);

    const effectiveAfterWithdraw = await service.getEffectivePrediction(
      bob,
      COMP_ID,
      "bob",
      "super_bowl",
    );
    expect(effectiveAfterWithdraw?.currentVersionNumber).toBe(3);
    expect(effectiveAfterWithdraw?.currentAnswer).toBeNull();
    expect(effectiveAfterWithdraw?.originalVersionId).toBe(v1Result.receipt.versionId);

    // 4. Evidenced post-deadline administrator repair creates v4 and preserves v1..v3
    clock.setIsoUtc("2026-12-05T15:00:00.000Z");
    await env.DB.prepare(`UPDATE competitions SET lifecycle_state = 'locked' WHERE id = ?`)
      .bind(COMP_ID)
      .run();

    const v4Repair = await service.adminRepairPrediction(robertAdmin, {
      competitionId: COMP_ID,
      participantId: "bob",
      questionId: "super_bowl",
      expectedVersion: 3,
      answer: { kind: "text", value: "Detroit Lions" },
      reason: "Participant accidentally clicked withdraw before cutoff; confirmed via archived receipt.",
      evidenceRef: "evidence:gl27:receipt-msg-20261202-01",
      idempotencyKey: "admin-repair-bob-sb-v4",
    });

    expect(v4Repair.receipt.versionNumber).toBe(4);
    expect(v4Repair.receipt.actionKind).toBe("admin_repair");
    expect(v4Repair.receipt.originalVersionId).toBe(v1Result.receipt.versionId);

    // Inspect complete version history: v1..v4 all intact and recoverable!
    const history = await service.listPredictionVersions(bob, COMP_ID, "bob", "super_bowl");
    expect(history).toHaveLength(4);
    expect(history[0]?.answer).toEqual({ kind: "text", value: "Buffalo Bills" });
    expect(history[1]?.answer).toEqual({ kind: "text", value: "Detroit Lions" });
    expect(history[2]?.answer).toBeNull();
    expect(history[3]?.answer).toEqual({ kind: "text", value: "Detroit Lions" });
    expect(history[3]?.createdByRole).toBe("admin");
    expect(history[3]?.createdByActorId).toBe("robert");

    // 5. Evidenced post-deadline withdrawal repair (v5) preserves v1..v4
    const v5WithdrawRepair = await service.adminRepairPrediction(robertAdmin, {
      competitionId: COMP_ID,
      participantId: "bob",
      questionId: "super_bowl",
      expectedVersion: 4,
      answer: null,
      reason: "Confirmed pre-cutoff withdrawal authorization per email archive.",
      evidenceRef: "evidence:gl27:withdraw-msg-20261203-02",
      idempotencyKey: "admin-repair-bob-sb-v5-withdraw",
    });
    expect(v5WithdrawRepair.receipt.versionNumber).toBe(5);
    expect(v5WithdrawRepair.receipt.actionKind).toBe("admin_repair");
    expect(v5WithdrawRepair.receipt.originalVersionId).toBe(v1Result.receipt.versionId);

    const effectiveAfterWithdrawRepair = await service.getEffectivePrediction(
      bob,
      COMP_ID,
      "bob",
      "super_bowl",
    );
    expect(effectiveAfterWithdrawRepair?.currentVersionNumber).toBe(5);
    expect(effectiveAfterWithdrawRepair?.currentAnswer).toBeNull();

    // Verify full hash-linked audit chain and replay projection
    const verification = await verifyCompetitionAuditChain(env.DB, COMP_ID, {
      checkpoint: {
        competitionId: COMP_ID,
        sequenceNumber: 5,
        eventHash: v5WithdrawRepair.receipt.auditEventHash,
      },
    });
    expect(verification.valid).toBe(true);
    expect(verification.eventCount).toBe(5);
    expect(verification.errors).toEqual([]);
  });

  it("supports numeric, calendar date, and full-permutation ranking predictions", async () => {
    const pablo = createSyntheticLocalActor({
      actorId: "pablo",
      role: "participant",
      competitionId: COMP_ID,
      environment: "local_test",
    });

    await service.submitOrRevisePrediction(pablo, {
      competitionId: COMP_ID,
      participantId: "pablo",
      questionId: "sp500",
      expectedVersion: 0,
      answer: { kind: "number", value: 6425.75 },
      idempotencyKey: "pablo-sp500-1",
    });

    await service.submitOrRevisePrediction(pablo, {
      competitionId: COMP_ID,
      participantId: "pablo",
      questionId: "mlb_opening",
      expectedVersion: 0,
      answer: { kind: "date", value: "2027-03-25" },
      idempotencyKey: "pablo-mlb-1",
    });

    await service.submitOrRevisePrediction(pablo, {
      competitionId: COMP_ID,
      participantId: "pablo",
      questionId: "mag7",
      expectedVersion: 0,
      answer: {
        kind: "ranking",
        order: ["nvda", "aapl", "msft", "goog", "amzn", "meta", "tsla"],
      },
      idempotencyKey: "pablo-mag7-1",
    });

    const mag7Effective = await service.getEffectivePrediction(pablo, COMP_ID, "pablo", "mag7");
    expect(mag7Effective?.currentAnswer).toEqual({
      kind: "ranking",
      order: ["NVDA", "AAPL", "MSFT", "GOOG", "AMZN", "META", "TSLA"],
    });

    const chain = await verifyCompetitionAuditChain(env.DB, COMP_ID);
    expect(chain.valid).toBe(true);
    expect(chain.eventCount).toBe(3);
  });

  it("rejects stale expectedVersion writes with zero orphan versions, audit events, or receipts", async () => {
    const bob = createSyntheticLocalActor({
      actorId: "bob",
      role: "participant",
      competitionId: COMP_ID,
      environment: "local_test",
    });

    // Reject expectedVersion > 0 when no submission exists yet
    await expectErrorCode(
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 2,
        answer: { kind: "number", value: 6100 },
        idempotencyKey: "stale-before-v1",
      }),
      "STALE_VERSION",
    );
    expect(await countRows(env.DB, "prediction_versions")).toBe(0);
    expect(await countRows(env.DB, "audit_events")).toBe(0);

    // Commit v1 and v2
    const v1 = await service.submitOrRevisePrediction(bob, {
      competitionId: COMP_ID,
      participantId: "bob",
      questionId: "sp500",
      expectedVersion: 0,
      answer: { kind: "number", value: 6100 },
      idempotencyKey: "bob-sp500-v1",
    });
    await service.submitOrRevisePrediction(bob, {
      competitionId: COMP_ID,
      participantId: "bob",
      questionId: "sp500",
      expectedVersion: 1,
      answer: { kind: "number", value: 6200 },
      idempotencyKey: "bob-sp500-v2",
    });

    // Stale duplicate initial submit (expectedVersion: 0) and stale revision (expectedVersion: 1)
    await expectErrorCode(
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 0,
        answer: { kind: "number", value: 6300 },
        idempotencyKey: "bob-sp500-stale-0",
      }),
      "STALE_VERSION",
    );
    await expectErrorCode(
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 1,
        answer: { kind: "number", value: 6300 },
        idempotencyKey: "bob-sp500-stale-1",
      }),
      "STALE_VERSION",
    );

    // Prove stale SQLite batch trigger aborts even if pre-checks are bypassed via raw SQL batch:
    // insert a valid audit event referencing real v1 and advance head, then try inserting stale v2 -> rolls back all 3!
    await expect(
      env.DB.batch([
        env.DB.prepare(
          `INSERT INTO audit_events (
             id, schema_version, competition_id, sequence_number, action_type,
             actor_id, actor_role, identity_assurance, participant_id, question_id, server_timestamp,
             previous_version_id, new_version_id, previous_version_number, new_version_number,
             before_value_json, after_value_json, reason, evidence_ref,
             request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash
           )
           SELECT
             'evt_stale_raw', 1, id, audit_head_seq + 1, 'prediction.revised',
             'bob', 'participant', 'synthetic_local_test', 'bob', 'sp500', '2026-11-30T18:00:00.000Z',
             ?, 'pv_stale_raw', 1, 2,
             '{"kind":"number","value":6100}', '{"kind":"number","value":9999}', NULL, NULL,
             'req_stale_raw', 'idem_stale_raw', audit_head_event_id, audit_head_hash, ?
           FROM competitions WHERE id = ?`,
        ).bind(v1.receipt.versionId, "a".repeat(64), COMP_ID),
        env.DB.prepare(
          `UPDATE competitions
           SET audit_head_seq = audit_head_seq + 1,
               audit_head_event_id = 'evt_stale_raw',
               audit_head_hash = ?,
               updated_at = '2026-11-30T18:00:00.000Z'
           WHERE id = ?`,
        ).bind("a".repeat(64), COMP_ID),
        env.DB.prepare(
          `INSERT INTO prediction_versions (
             id, competition_id, participant_id, question_id, version_number,
             action_kind, value_json, previous_version_id, audit_event_id,
             created_at, created_by_actor_id, created_by_role, identity_assurance, request_id
           ) VALUES ('pv_stale_raw', ?, 'bob', 'sp500', 2, 'revise', '{"kind":"number","value":9999}', ?, 'evt_stale_raw', '2026-11-30T18:00:00.000Z', 'bob', 'participant', 'synthetic_local_test', 'req_stale_raw')`,
        ).bind(COMP_ID, v1.receipt.versionId),
      ]),
    ).rejects.toThrow(/STALE_VERSION/);

    expect(await countRows(env.DB, "prediction_versions")).toBe(2);
    expect(await countRows(env.DB, "audit_events")).toBe(2);
    expect(await countRows(env.DB, "idempotency_records")).toBe(2);

    const chain = await verifyCompetitionAuditChain(env.DB, COMP_ID);
    expect(chain.valid).toBe(true);
  });

  it("handles concurrent conflicting edits on the same prediction and concurrent non-conflicting writes across participants", async () => {
    const bob = createSyntheticLocalActor({
      actorId: "bob",
      role: "participant",
      competitionId: COMP_ID,
      environment: "local_test",
    });
    const pablo = createSyntheticLocalActor({
      actorId: "pablo",
      role: "participant",
      competitionId: COMP_ID,
      environment: "local_test",
    });

    await service.submitOrRevisePrediction(bob, {
      competitionId: COMP_ID,
      participantId: "bob",
      questionId: "sp500",
      expectedVersion: 0,
      answer: { kind: "number", value: 6000 },
      idempotencyKey: "bob-init",
    });

    // Race two conflicting edits from expectedVersion: 1 with different answers & keys
    const conflictingOutcomes = await Promise.allSettled([
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 1,
        answer: { kind: "number", value: 6111 },
        idempotencyKey: "bob-race-a",
      }),
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 1,
        answer: { kind: "number", value: 6222 },
        idempotencyKey: "bob-race-b",
      }),
    ]);

    const fulfilled = conflictingOutcomes.filter((r) => r.status === "fulfilled");
    const rejected = conflictingOutcomes.filter((r) => r.status === "rejected");
    expect(fulfilled).toHaveLength(1);
    expect(rejected).toHaveLength(1);
    expect((rejected[0] as PromiseRejectedResult).reason).toBeInstanceOf(MutationError);
    expect(((rejected[0] as PromiseRejectedResult).reason as MutationError).code).toBe(
      "STALE_VERSION",
    );

    // Race non-conflicting submissions across different participants/questions simultaneously
    const parallelIndependent = await Promise.all([
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "super_bowl",
        expectedVersion: 0,
        answer: { kind: "text", value: "Buffalo Bills" },
        idempotencyKey: "bob-sb-parallel",
      }),
      service.submitOrRevisePrediction(pablo, {
        competitionId: COMP_ID,
        participantId: "pablo",
        questionId: "super_bowl",
        expectedVersion: 0,
        answer: { kind: "text", value: "Kansas City Chiefs" },
        idempotencyKey: "pablo-sb-parallel",
      }),
      service.submitOrRevisePrediction(pablo, {
        competitionId: COMP_ID,
        participantId: "pablo",
        questionId: "sp500",
        expectedVersion: 0,
        answer: { kind: "number", value: 6500 },
        idempotencyKey: "pablo-sp500-parallel",
      }),
    ]);

    expect(parallelIndependent.every((r) => r.status === "committed")).toBe(true);

    // Total committed events: 1 (bob init) + 1 (winning bob race) + 3 (parallel) = 5 contiguous events!
    expect(await countRows(env.DB, "prediction_versions")).toBe(5);
    expect(await countRows(env.DB, "audit_events")).toBe(5);

    const chain = await verifyCompetitionAuditChain(env.DB, COMP_ID);
    expect(chain.valid).toBe(true);
    expect(chain.eventCount).toBe(5);
  });

  it("returns original committed receipt on idempotent retries and rejects key reuse with mismatched payload", async () => {
    const bob = createSyntheticLocalActor({
      actorId: "bob",
      role: "participant",
      competitionId: COMP_ID,
      environment: "local_test",
    });

    // Simultaneous duplicate retry race with identical key and payload
    const [r1, r2] = await Promise.all([
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 0,
        answer: { kind: "number", value: 6350 },
        idempotencyKey: "bob-idem-key-1",
      }),
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 0,
        answer: { kind: "number", value: 6350 },
        idempotencyKey: "bob-idem-key-1",
      }),
    ]);

    expect(r1.receipt).toEqual(r2.receipt);
    expect([r1.status, r2.status].sort()).toEqual(["committed", "replayed"]);
    expect(await countRows(env.DB, "prediction_versions")).toBe(1);
    expect(await countRows(env.DB, "audit_events")).toBe(1);

    // Advance to v2, then replay v1's idempotency key later -> still returns v1's original receipt!
    clock.setIsoUtc("2026-12-01T10:00:00.000Z");
    await service.submitOrRevisePrediction(bob, {
      competitionId: COMP_ID,
      participantId: "bob",
      questionId: "sp500",
      expectedVersion: 1,
      answer: { kind: "number", value: 6400 },
      idempotencyKey: "bob-idem-key-2",
    });

    clock.setIsoUtc("2026-12-02T10:00:00.000Z");
    const lateReplay = await service.submitOrRevisePrediction(bob, {
      competitionId: COMP_ID,
      participantId: "bob",
      questionId: "sp500",
      expectedVersion: 0,
      answer: { kind: "number", value: 6350 },
      idempotencyKey: "bob-idem-key-1",
    });
    expect(lateReplay.status).toBe("replayed");
    expect(lateReplay.receipt).toEqual(r1.receipt);
    expect(await countRows(env.DB, "prediction_versions")).toBe(2);

    // Reusing key with a different value or expectedVersion must fail with IDEMPOTENCY_CONFLICT
    await expectErrorCode(
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 0,
        answer: { kind: "number", value: 9999 },
        idempotencyKey: "bob-idem-key-1",
      }),
      "IDEMPOTENCY_CONFLICT",
    );
    await expectErrorCode(
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 2,
        answer: { kind: "number", value: 6350 },
        idempotencyKey: "bob-idem-key-1",
      }),
      "IDEMPOTENCY_CONFLICT",
    );
  });

  it("rolls back the entire D1 batch atomically when any stage fails or when an audit event is missing", async () => {
    const bob = createSyntheticLocalActor({
      actorId: "bob",
      role: "participant",
      competitionId: COMP_ID,
      environment: "local_test",
    });

    const stagesToFail: readonly FaultBatchStage[] = [
      "insert_audit_event",
      "advance_competition_audit_head",
      "insert_prediction_version",
      "upsert_effective_prediction",
      "insert_idempotency_record",
    ];

    for (const failingStage of stagesToFail) {
      const faultyService = new AuditedPredictionService({
        db: createFaultInjectingDb(env.DB, { failStage: failingStage }),
        environment: "local_test",
        clock,
        maxAuditChainRetries: 0,
      });

      await expectErrorCode(
        faultyService.submitOrRevisePrediction(bob, {
          competitionId: COMP_ID,
          participantId: "bob",
          questionId: "super_bowl",
          expectedVersion: 0,
          answer: { kind: "text", value: "Buffalo Bills" },
          idempotencyKey: `fault-${failingStage}`,
        }),
        "TRANSACTION_ABORTED",
      );

      // Every single table must remain completely untouched after rollback!
      expect(await countRows(env.DB, "prediction_versions")).toBe(0);
      expect(await countRows(env.DB, "audit_events")).toBe(0);
      expect(await countRows(env.DB, "effective_predictions")).toBe(0);
      expect(await countRows(env.DB, "idempotency_records")).toBe(0);
    }

    // Prove missing audit event is impossible: omitting insert_audit_event aborts the transaction!
    const missingAuditService = new AuditedPredictionService({
      db: createFaultInjectingDb(env.DB, { omitStage: "insert_audit_event" }),
      environment: "local_test",
      clock,
      maxAuditChainRetries: 0,
    });

    await expectErrorCode(
      missingAuditService.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "super_bowl",
        expectedVersion: 0,
        answer: { kind: "text", value: "Buffalo Bills" },
        idempotencyKey: "missing-audit-attempt",
      }),
      "TRANSACTION_ABORTED",
    );
    expect(await countRows(env.DB, "prediction_versions")).toBe(0);

    // Also prove standalone raw SQL INSERT into prediction_versions without audit_events is synchronously rejected!
    await expect(
      env.DB.prepare(
        `INSERT INTO prediction_versions (
           id, competition_id, participant_id, question_id, version_number,
           action_kind, value_json, previous_version_id, audit_event_id,
           created_at, created_by_actor_id, created_by_role, identity_assurance, request_id
         ) VALUES (
           'pv_orphan', ?, 'bob', 'super_bowl', 1,
           'submit', '{"kind":"text","value":"Buffalo Bills"}', NULL, 'evt_missing',
           '2026-11-30T18:00:00.000Z', 'bob', 'participant', 'synthetic_local_test', 'req_orphan'
         )`,
      )
        .bind(COMP_ID)
        .run(),
    ).rejects.toThrow(/MISSING_OR_MISMATCHED_AUDIT_EVENT|MISMATCHED_IDENTITY_ASSURANCE|FOREIGN KEY constraint failed/);

    expect(await countRows(env.DB, "prediction_versions")).toBe(0);
  });

  it("blocks direct UPDATE and DELETE against immutable prediction versions, audit events, and receipts, and detects checkpoint divergence", async () => {
    const bob = createSyntheticLocalActor({
      actorId: "bob",
      role: "participant",
      competitionId: COMP_ID,
      environment: "local_test",
    });

    const committed = await service.submitOrRevisePrediction(bob, {
      competitionId: COMP_ID,
      participantId: "bob",
      questionId: "super_bowl",
      expectedVersion: 0,
      answer: { kind: "text", value: "Buffalo Bills" },
      idempotencyKey: "bob-immutable-check",
    });

    // Attempts to overwrite or delete prediction_versions
    await expect(
      env.DB.prepare(
        `UPDATE prediction_versions SET value_json = '{"kind":"text","value":"Detroit Lions"}' WHERE id = ?`,
      )
        .bind(committed.receipt.versionId)
        .run(),
    ).rejects.toThrow(/IMMUTABLE_RECORD/);

    await expect(
      env.DB.prepare(`DELETE FROM prediction_versions WHERE id = ?`)
        .bind(committed.receipt.versionId)
        .run(),
    ).rejects.toThrow(/IMMUTABLE_RECORD/);

    // Attempts to overwrite or delete audit_events
    await expect(
      env.DB.prepare(
        `UPDATE audit_events SET after_value_json = '{"kind":"text","value":"Detroit Lions"}' WHERE id = ?`,
      )
        .bind(committed.receipt.auditEventId)
        .run(),
    ).rejects.toThrow(/IMMUTABLE_RECORD/);

    await expect(
      env.DB.prepare(`DELETE FROM audit_events WHERE id = ?`)
        .bind(committed.receipt.auditEventId)
        .run(),
    ).rejects.toThrow(/IMMUTABLE_RECORD/);

    // Attempts to delete effective_predictions or mutate idempotency_records
    await expect(
      env.DB.prepare(`DELETE FROM effective_predictions WHERE competition_id = ?`)
        .bind(COMP_ID)
        .run(),
    ).rejects.toThrow(/FORBIDDEN_DELETE/);

    await expect(
      env.DB.prepare(`DELETE FROM idempotency_records WHERE competition_id = ?`)
        .bind(COMP_ID)
        .run(),
    ).rejects.toThrow(/IMMUTABLE_RECORD/);

    // External checkpoint verification catches mismatched or truncated witness digest
    const mismatchedCheckpoint = await verifyCompetitionAuditChain(env.DB, COMP_ID, {
      checkpoint: {
        competitionId: COMP_ID,
        sequenceNumber: 1,
        eventHash: "0".repeat(64),
      },
    });
    expect(mismatchedCheckpoint.valid).toBe(false);
    expect(mismatchedCheckpoint.errors.some((e) => e.includes("Checkpoint mismatch"))).toBe(true);
  });

  it("enforces authentication boundaries, participant self-ownership, pre-reveal privacy, GL27 exclusive cutoff, and input/secret validation", async () => {
    const bob = createSyntheticLocalActor({
      actorId: "bob",
      role: "participant",
      competitionId: COMP_ID,
      environment: "local_test",
    });
    const pablo = createSyntheticLocalActor({
      actorId: "pablo",
      role: "participant",
      competitionId: COMP_ID,
      environment: "local_test",
    });
    const robertAdmin = createSyntheticLocalActor({
      actorId: "robert",
      role: "admin",
      competitionId: COMP_ID,
      environment: "local_test",
    });

    // 1. Worker HTTP surface reports Phase 3 status and rejects unrecognized/admin writes
    const healthRes = await SELF.fetch("https://example.local/health");
    expect(healthRes.status).toBe(200);
    expect(healthRes.headers.get("Cache-Control")).toContain("no-store");
    expect(await healthRes.json()).toMatchObject({
      status: "ok",
      phase: "phase-3-simplified",
      publicSubmissionsEnabled: true,
      adminApiEnabled: false,
    });

    const unauthPost = await SELF.fetch("https://example.local/api/predictions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ participantId: "bob", answer: "Buffalo Bills" }),
    });
    expect(unauthPost.status).toBe(401);

    // 2. Synthetic actor cannot be minted outside local_test, and unbranded objects are rejected
    expect(() =>
      createSyntheticLocalActor({
        actorId: "bob",
        role: "participant",
        competitionId: COMP_ID,
        environment: "production",
      }),
    ).toThrow(MutationError);

    await expectErrorCode(
      service.submitOrRevisePrediction(
        { actorId: "bob", role: "participant", competitionId: COMP_ID }, // Forged unbranded object
        {
          competitionId: COMP_ID,
          participantId: "bob",
          questionId: "sp500",
          expectedVersion: 0,
          answer: { kind: "number", value: 6000 },
          idempotencyKey: "forged-actor",
        },
      ),
      "UNAUTHENTICATED",
    );

    // 3. Cross-participant mutation & pre-reveal read isolation
    await expectErrorCode(
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "pablo",
        questionId: "sp500",
        expectedVersion: 0,
        answer: { kind: "number", value: 6000 },
        idempotencyKey: "cross-write",
      }),
      "UNAUTHORIZED",
    );

    await service.submitOrRevisePrediction(pablo, {
      competitionId: COMP_ID,
      participantId: "pablo",
      questionId: "sp500",
      expectedVersion: 0,
      answer: { kind: "number", value: 6789 },
      idempotencyKey: "pablo-private-pick",
    });

    // Bob cannot read Pablo's hidden pick while competition is 'open'
    const readDenial = await expectErrorCode(
      service.getEffectivePrediction(bob, COMP_ID, "pablo", "sp500"),
      "UNAUTHORIZED",
    );
    expect(readDenial.message).not.toContain("6789");

    // Admin redacted activity view exposes only operational metadata and omits hashes/values/secrets
    const redactedEvents = await service.listRedactedActivityEvents(robertAdmin, COMP_ID);
    expect(redactedEvents).toHaveLength(1);
    expect("afterValueJson" in (redactedEvents[0] ?? {})).toBe(false);
    expect("eventHash" in (redactedEvents[0] ?? {})).toBe(false);
    expect("idempotencyKey" in (redactedEvents[0] ?? {})).toBe(false);
    expect(JSON.stringify(redactedEvents)).not.toContain("6789");

    // Non-admin cannot call adminRepairPrediction or listRedactedActivityEvents
    await expectErrorCode(
      service.listRedactedActivityEvents(bob, COMP_ID),
      "UNAUTHORIZED",
    );
    await expectErrorCode(
      service.adminRepairPrediction(bob, {
        competitionId: COMP_ID,
        participantId: "pablo",
        questionId: "sp500",
        expectedVersion: 1,
        answer: { kind: "number", value: 6800 },
        reason: "Attempted unauthorized repair",
        evidenceRef: "ev:1",
        idempotencyKey: "unauth-repair",
      }),
      "UNAUTHORIZED",
    );

    // Admin cannot fabricate an initial submission (expectedVersion: 0) or omit reason/evidence
    await expectErrorCode(
      service.adminRepairPrediction(robertAdmin, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 0,
        answer: { kind: "number", value: 6000 },
        reason: "Cannot invent missing submission",
        evidenceRef: "ev:2",
        idempotencyKey: "admin-fabricate",
      }),
      "INVALID_INPUT",
    );
    await expectErrorCode(
      service.adminRepairPrediction(robertAdmin, {
        competitionId: COMP_ID,
        participantId: "pablo",
        questionId: "sp500",
        expectedVersion: 1,
        answer: { kind: "number", value: 6800 },
        reason: "   ",
        evidenceRef: "ev:3",
        idempotencyKey: "admin-blank-reason",
      }),
      "INVALID_INPUT",
    );

    // 4. Exclusive cutoff boundary (Dec 4 23:59:59.999 ET accepted; Dec 5 00:00:00.000 ET rejected)
    clock.setIsoUtc("2026-12-05T04:59:59.999Z");
    const lastMillisecondCommit = await service.submitOrRevisePrediction(bob, {
      competitionId: COMP_ID,
      participantId: "bob",
      questionId: "sp500",
      expectedVersion: 0,
      answer: { kind: "number", value: 6123 },
      idempotencyKey: "bob-last-ms",
    });
    expect(lastMillisecondCommit.status).toBe("committed");

    // Per-question cutoff (2026-12-02T00:00:00.000Z) already passed at 2026-12-05T04:59:59.999Z
    await expectErrorCode(
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "mlb_opening",
        expectedVersion: 0,
        answer: { kind: "date", value: "2027-03-24" },
        idempotencyKey: "bob-late-question",
      }),
      "DEADLINE_PASSED",
    );

    // Exact general cutoff instant 2026-12-05T05:00:00.000Z is exclusive -> rejected!
    clock.setIsoUtc("2026-12-05T05:00:00.000Z");
    await expectErrorCode(
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 1,
        answer: { kind: "number", value: 6124 },
        idempotencyKey: "bob-at-midnight",
      }),
      "DEADLINE_PASSED",
    );

    // 5. Invalid identifiers, malformed answers, and secret-material rejection
    clock.setIsoUtc("2026-11-30T18:00:00.000Z");
    await expectErrorCode(
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "../bad_id",
        expectedVersion: 0,
        answer: { kind: "text", value: "Buffalo Bills" },
        idempotencyKey: "bad-question-id",
      }),
      "INVALID_INPUT",
    );
    await expectErrorCode(
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "nonexistent_question",
        expectedVersion: 0,
        answer: { kind: "text", value: "Buffalo Bills" },
        idempotencyKey: "unknown-question",
      }),
      "NOT_FOUND",
    );
    await expectErrorCode(
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 1,
        answer: { kind: "number", value: Number.NaN },
        idempotencyKey: "nan-value",
      }),
      "INVALID_INPUT",
    );
    await expectErrorCode(
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "mlb_opening",
        expectedVersion: 0,
        answer: { kind: "date", value: "2027-02-29" }, // 2027 is not a leap year
        idempotencyKey: "invalid-leap-date",
      }),
      "INVALID_INPUT",
    );
    await expectErrorCode(
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "mag7",
        expectedVersion: 0,
        answer: { kind: "ranking", order: ["AAPL", "AAPL", "GOOG", "META", "MSFT", "NVDA", "TSLA"] },
        idempotencyKey: "dup-ranking",
      }),
      "INVALID_INPUT",
    );
    await expectErrorCode(
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "super_bowl",
        expectedVersion: 0,
        answer: { kind: "text", value: "claim_code=secret123" },
        idempotencyKey: "secret-in-answer",
      }),
      "SECRET_MATERIAL_FORBIDDEN",
    );
  });
});
