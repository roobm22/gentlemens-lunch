import { env } from "cloudflare:test";
import { describe, expect, it } from "vitest";
import {
  AuditedPredictionService,
  MutationError,
  verifyCompetitionAuditChain,
} from "../src/index.js";
import {
  createSyntheticLocalActor,
  seedSyntheticCompetition,
} from "./helpers.js";

function createMutableClock(initialIso: string) {
  let current = initialIso;
  return {
    nowIsoUtc: () => current,
    set: (nextIso: string) => {
      current = nextIso;
    },
  };
}

const COMP_BASE = {
  year: 2027,
  title: "Synthetic GL27 Manual Entry",
  lifecycleState: "open" as const,
  opensAt: "2026-11-26T00:00:00.000Z",
  exclusiveCutoffAt: "2026-12-09T05:00:00.000Z",
  createdAt: "2026-11-26T00:00:00.000Z",
  participants: [
    { participantId: "robert", displayName: "Robert", rosterRole: "admin" as const },
    { participantId: "jack", displayName: "Jack", rosterRole: "admin" as const },
    { participantId: "alice", displayName: "Alice", rosterRole: "participant" as const },
    { participantId: "inactive_player", displayName: "Inactive", isActive: false },
  ],
  questions: [
    {
      questionId: "cfp",
      prompt: "College Football Playoff",
      questionType: "winner_runnerup" as const,
      sortOrder: 1,
    },
    {
      questionId: "sp500",
      prompt: "S&P 500",
      questionType: "closest" as const,
      config: { unit: "index" as const },
      sortOrder: 2,
    },
    {
      questionId: "mag7",
      prompt: "Mag 7",
      questionType: "ranking" as const,
      config: { items: ["AAPL", "AMZN", "GOOG", "META", "MSFT", "NVDA", "TSLA"] },
      sortOrder: 3,
    },
    {
      questionId: "mlb_opening",
      prompt: "MLB Opening Day",
      questionType: "closest" as const,
      config: { unit: "date" as const },
      sortOrder: 4,
    },
  ],
};

describe("Audited operator manual entry (migration 0007 / admin_submit)", () => {
  it("records audited version-1 admin_submit picks in open and post-cutoff locked states and allows subsequent participant revision", async () => {
    const compId = "SYNTH-MAN-01";
    await seedSyntheticCompetition(env.DB, { ...COMP_BASE, competitionId: compId });

    const clock = createMutableClock("2026-12-08T23:00:00.000Z");
    const service = new AuditedPredictionService({
      db: env.DB,
      environment: "local_test",
      clock,
    });

    const jackAdmin = createSyntheticLocalActor({
      actorId: "jack",
      role: "admin",
      competitionId: compId,
      environment: "local_test",
    });
    const aliceParticipant = createSyntheticLocalActor({
      actorId: "alice",
      role: "participant",
      competitionId: compId,
      environment: "local_test",
    });

    // 1. Open state manual entry
    const res1 = await service.adminSubmitPrediction(jackAdmin, {
      competitionId: compId,
      participantId: "alice",
      questionId: "cfp",
      answer: { kind: "text", value: "Synthetic State" },
      reason: "Synthetic paper ballot approved by commissioner",
      evidenceRef: "approved-by:SyntheticCommissioner;paper-ballot:2026-12-01",
      idempotencyKey: "manual-cfp-1",
    });
    expect(res1.status).toBe("committed");
    expect(res1.receipt.actionKind).toBe("admin_submit");
    expect(res1.receipt.versionNumber).toBe(1);
    expect(res1.receipt.previousVersionNumber).toBe(0);

    // 2. Idempotent replay returns identical receipt without duplicating
    const replay = await service.adminSubmitPrediction(jackAdmin, {
      competitionId: compId,
      participantId: "alice",
      questionId: "cfp",
      answer: { kind: "text", value: "Synthetic State" },
      reason: "Synthetic paper ballot approved by commissioner",
      evidenceRef: "approved-by:SyntheticCommissioner;paper-ballot:2026-12-01",
      idempotencyKey: "manual-cfp-1",
    });
    expect(replay.status).toBe("replayed");
    expect(replay.receipt.versionId).toBe(res1.receipt.versionId);

    // 3. Contestant can still revise their own manually entered pick before cutoff
    clock.set("2026-12-08T23:30:00.000Z");
    const rev = await service.submitOrRevisePrediction(aliceParticipant, {
      competitionId: compId,
      participantId: "alice",
      questionId: "cfp",
      expectedVersion: 1,
      answer: { kind: "text", value: "Synthetic Tech" },
      idempotencyKey: "alice-rev-1",
    });
    expect(rev.status).toBe("committed");
    expect(rev.receipt.versionNumber).toBe(2);
    expect(rev.receipt.actionKind).toBe("revise");

    // 4. After cutoff in 'locked' state, admin_submit is still permitted for unanswered questions
    await env.DB.prepare("UPDATE competitions SET lifecycle_state = 'locked' WHERE id = ?")
      .bind(compId)
      .run();
    clock.set("2026-12-09T06:00:00.000Z");

    const resLocked = await service.adminSubmitPrediction(jackAdmin, {
      competitionId: compId,
      participantId: "alice",
      questionId: "mag7",
      answer: { kind: "ranking", order: ["AAPL", "AMZN", "GOOG", "META", "MSFT", "NVDA", "TSLA"] },
      reason: "Approved pre-cutoff synthetic ballot entered after lock",
      evidenceRef: "approved-by:SyntheticCommissioner;paper-ballot:2026-12-01",
      idempotencyKey: "manual-mag7-1",
    });
    expect(resLocked.status).toBe("committed");
    expect(resLocked.receipt.actionKind).toBe("admin_submit");
    expect(resLocked.receipt.versionNumber).toBe(1);

    // 5. Audit chain verifies cleanly
    const verification = await verifyCompetitionAuditChain(env.DB, compId);
    expect(verification.valid).toBe(true);
    expect(verification.errors).toEqual([]);
    expect(verification.eventCount).toBe(3);

    // 6. After reveal, public revealed predictions include both entries
    await env.DB.prepare(
      "UPDATE competitions SET lifecycle_state = 'revealed', reveals_at = '2026-12-09T07:00:00.000Z' WHERE id = ?",
    )
      .bind(compId)
      .run();
    clock.set("2026-12-09T08:00:00.000Z");

    const revealed = await service.listPublicRevealedPredictions(compId, "alice");
    expect(revealed.predictions).toHaveLength(2);
    expect(revealed.predictions.find((p) => p.questionId === "mag7")?.answer).toEqual({
      kind: "ranking",
      order: ["AAPL", "AMZN", "GOOG", "META", "MSFT", "NVDA", "TSLA"],
    });
  });

  it("enforces security boundaries: rejects self-entry, non-admin, existing v1, inactive target, and revealed/final/draft/historical states", async () => {
    const compId = "SYNTH-MAN-02";
    await seedSyntheticCompetition(env.DB, { ...COMP_BASE, competitionId: compId });

    const clock = createMutableClock("2026-12-08T23:00:00.000Z");
    const service = new AuditedPredictionService({
      db: env.DB,
      environment: "local_test",
      clock,
    });

    const jackAdmin = createSyntheticLocalActor({
      actorId: "jack",
      role: "admin",
      competitionId: compId,
      environment: "local_test",
    });
    const aliceParticipant = createSyntheticLocalActor({
      actorId: "alice",
      role: "participant",
      competitionId: compId,
      environment: "local_test",
    });

    // Reject self-entry by admin
    await expect(
      service.adminSubmitPrediction(jackAdmin, {
        competitionId: compId,
        participantId: "jack",
        questionId: "sp500",
        answer: { kind: "number", value: 5555 },
        reason: "Self entry attempt",
        evidenceRef: "ref-1",
        idempotencyKey: "self-1",
      }),
    ).rejects.toThrow(MutationError);

    // Reject non-admin actor
    await expect(
      service.adminSubmitPrediction(aliceParticipant, {
        competitionId: compId,
        participantId: "jack",
        questionId: "sp500",
        answer: { kind: "number", value: 5555 },
        reason: "Non-admin attempt",
        evidenceRef: "ref-2",
        idempotencyKey: "nonadmin-1",
      }),
    ).rejects.toThrow(MutationError);

    // Reject inactive target participant
    await expect(
      service.adminSubmitPrediction(jackAdmin, {
        competitionId: compId,
        participantId: "inactive_player",
        questionId: "sp500",
        answer: { kind: "number", value: 5555 },
        reason: "Inactive target",
        evidenceRef: "ref-3",
        idempotencyKey: "inactive-1",
      }),
    ).rejects.toThrow(MutationError);

    // Reject overwriting an existing v1 prediction
    await service.submitOrRevisePrediction(aliceParticipant, {
      competitionId: compId,
      participantId: "alice",
      questionId: "sp500",
      expectedVersion: 0,
      answer: { kind: "number", value: 6000 },
      idempotencyKey: "alice-sp500-1",
    });
    await expect(
      service.adminSubmitPrediction(jackAdmin, {
        competitionId: compId,
        participantId: "alice",
        questionId: "sp500",
        answer: { kind: "number", value: 6100 },
        reason: "Duplicate attempt",
        evidenceRef: "ref-4",
        idempotencyKey: "dup-1",
      }),
    ).rejects.toMatchObject({ code: "STALE_VERSION" });

    // Reject in 'revealed', 'settling', 'final', and 'draft' states
    for (const blockedState of ["revealed", "settling", "final", "draft"] as const) {
      await env.DB.prepare("UPDATE competitions SET lifecycle_state = ? WHERE id = ?")
        .bind(blockedState, compId)
        .run();
      await expect(
        service.adminSubmitPrediction(jackAdmin, {
          competitionId: compId,
          participantId: "alice",
          questionId: "mlb_opening",
          answer: { kind: "date", value: "2027-04-01" },
          reason: `Blocked in ${blockedState}`,
          evidenceRef: "ref-state",
          idempotencyKey: `state-${blockedState}`,
        }),
      ).rejects.toMatchObject({ code: "COMPETITION_NOT_OPEN" });
    }

    const verification = await verifyCompetitionAuditChain(env.DB, compId);
    expect(verification.valid).toBe(true);
    expect(verification.eventCount).toBe(1);
  });
});
