import { applyD1Migrations, env, reset, SELF } from "cloudflare:test";
import { beforeEach, describe, expect, it } from "vitest";
import * as workerEntrypoint from "../src/index.js";
import {
  AuditedPredictionService,
  type Clock,
  canonicalJson,
  computeAuditEventHash,
  MutationError,
  verifyCompetitionAuditChain,
} from "../src/index.js";
import wranglerConfigRaw from "../wrangler.jsonc?raw";
import {
  createFaultInjectingDb,
  createSyntheticLocalActor,
  seedSyntheticCompetition,
} from "./helpers.js";

class ManualClock implements Clock {
  public constructor(private currentIso: string) {}
  public nowIsoUtc(): string {
    return this.currentIso;
  }
  public setIsoUtc(nextIso: string): void {
    this.currentIso = nextIso;
  }
}

const COMP_ID = "SYNTH-AUDIT-GL27";
const OPENS_AT = "2026-11-26T12:00:00.000Z";
const EXCLUSIVE_CUTOFF_AT = "2026-12-05T05:00:00.000Z";

async function seedFullEightPlayerFixture(db: D1Database, competitionId = COMP_ID): Promise<void> {
  await seedSyntheticCompetition(db, {
    competitionId,
    year: 2027,
    title: "Synthetic Audit Fixture",
    lifecycleState: "open",
    opensAt: OPENS_AT,
    exclusiveCutoffAt: EXCLUSIVE_CUTOFF_AT,
    createdAt: "2026-11-26T00:00:00.000Z",
    participants: [
      { participantId: "robert", displayName: "Robert", rosterRole: "admin" },
      { participantId: "jack", displayName: "Jack", rosterRole: "admin" },
      { participantId: "carlos", displayName: "Carlos", rosterRole: "participant" },
      { participantId: "bob", displayName: "Bob", rosterRole: "participant" },
      { participantId: "pablo", displayName: "Pablo", rosterRole: "participant" },
      { participantId: "max", displayName: "Max", rosterRole: "participant" },
      { participantId: "tony", displayName: "Tony", rosterRole: "participant" },
      { participantId: "jose", displayName: "Jose", rosterRole: "participant" },
    ],
    questions: [
      {
        questionId: "sb_coin_flip",
        prompt: "Synthetic Super Bowl coin toss",
        questionType: "exact",
        config: { choices: ["Heads", "Tails"], points: 1 },
        sortOrder: 1,
      },
      {
        questionId: "super_bowl",
        prompt: "Synthetic Super Bowl winner",
        questionType: "winner_runnerup",
        config: {
          choices: ["Buffalo Bills", "Detroit Lions", "Kansas City Chiefs"],
          points: [5, 3],
        },
        sortOrder: 2,
      },
      {
        questionId: "sp500",
        prompt: "Synthetic S&P 500 close",
        questionType: "closest",
        config: { unit: "index", points: [5, 3, 1] },
        sortOrder: 3,
      },
      {
        questionId: "mlb_opening",
        prompt: "Synthetic MLB Opening Day",
        questionType: "closest",
        config: { unit: "date", points: [5, 3, 1] },
        sortOrder: 4,
      },
      {
        questionId: "mag7",
        prompt: "Synthetic Mag 7 ranking",
        questionType: "ranking",
        config: {
          items: ["AAPL", "AMZN", "GOOG", "META", "MSFT", "NVDA", "TSLA"],
          points: [5, 3, 1],
        },
        sortOrder: 5,
      },
    ],
  });
}

describe("Security Audit — Regression Suite", () => {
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
    await seedFullEightPlayerFixture(env.DB);
  });

  it("H-1: rejects any mismatch between prediction_versions and audit_events on insert and detects altered versions or schema_version in verifyCompetitionAuditChain", async () => {
    const auditValueJson = canonicalJson({ kind: "text", value: "Buffalo Bills" });
    const divergentStoredValueJson = canonicalJson({ kind: "text", value: "Kansas City Chiefs" });
    const ts = "2026-11-30T18:00:00.000Z";

    const buildMismatchBatch = async (overrides: {
      pvValueJson?: string;
      pvActorId?: string;
      pvActorRole?: "participant" | "admin";
      pvTimestamp?: string;
      pvActionKind?: "submit" | "revise" | "withdraw" | "admin_repair";
      pvRequestId?: string;
      pvPreviousVersionId?: string | null;
      pvVersionNumber?: number;
    }): Promise<void> => {
      const evtHash = await computeAuditEventHash({
        schemaVersion: 1,
        id: "evt_mismatch",
        competitionId: COMP_ID,
        sequenceNumber: 1,
        actionType: "prediction.submitted",
        actorId: "bob",
        actorRole: "participant",
        identityAssurance: "synthetic_local_test",
        participantId: "bob",
        questionId: "super_bowl",
        serverTimestamp: ts,
        previousVersionId: null,
        newVersionId: "pv_mismatch",
        previousVersionNumber: 0,
        newVersionNumber: 1,
        beforeValueJson: null,
        afterValueJson: auditValueJson,
        reason: null,
        evidenceRef: null,
        requestId: "req_mismatch",
        idempotencyKey: "idem_mismatch",
        previousEventId: null,
        previousEventHash: "GENESIS",
      });

      await env.DB.batch([
        env.DB.prepare(
          `INSERT INTO audit_events (
             id, schema_version, competition_id, sequence_number, action_type,
             actor_id, actor_role, identity_assurance, participant_id, question_id, server_timestamp,
             previous_version_id, new_version_id, previous_version_number, new_version_number,
             before_value_json, after_value_json, reason, evidence_ref,
             request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash
           ) VALUES (
             'evt_mismatch', 1, ?, 1, 'prediction.submitted',
             'bob', 'participant', 'synthetic_local_test', 'bob', 'super_bowl', ?,
             NULL, 'pv_mismatch', 0, 1,
             NULL, ?, NULL, NULL,
             'req_mismatch', 'idem_mismatch', NULL, 'GENESIS', ?
           )`,
        ).bind(COMP_ID, ts, auditValueJson, evtHash),
        env.DB.prepare(
          `UPDATE competitions
           SET audit_head_seq = 1, audit_head_event_id = 'evt_mismatch', audit_head_hash = ?, updated_at = ?
           WHERE id = ?`,
        ).bind(evtHash, ts, COMP_ID),
        env.DB.prepare(
          `INSERT INTO prediction_versions (
             id, competition_id, participant_id, question_id, version_number,
             action_kind, value_json, previous_version_id, audit_event_id,
             created_at, created_by_actor_id, created_by_role, identity_assurance, request_id
           ) VALUES (
             'pv_mismatch', ?, 'bob', 'super_bowl', ?,
             ?, ?, ?, 'evt_mismatch',
             ?, ?, ?, 'synthetic_local_test', ?
           )`,
        ).bind(
          COMP_ID,
          overrides.pvVersionNumber ?? 1,
          overrides.pvActionKind ?? "submit",
          overrides.pvValueJson ?? auditValueJson,
          overrides.pvPreviousVersionId ?? null,
          overrides.pvTimestamp ?? ts,
          overrides.pvActorId ?? "bob",
          overrides.pvActorRole ?? "participant",
          overrides.pvRequestId ?? "req_mismatch",
        ),
      ]);
    };

    // Every divergence axis must fail SQLite trigger and roll back all 3 statements:
    await expect(buildMismatchBatch({ pvValueJson: divergentStoredValueJson })).rejects.toThrow(
      /MISSING_OR_MISMATCHED_AUDIT_EVENT/,
    );
    await expect(buildMismatchBatch({ pvActorId: "pablo" })).rejects.toThrow(
      /MISSING_OR_MISMATCHED_AUDIT_EVENT|CHECK constraint failed/,
    );
    await expect(buildMismatchBatch({ pvTimestamp: "2026-11-30T18:00:01.000Z" })).rejects.toThrow(
      /MISSING_OR_MISMATCHED_AUDIT_EVENT/,
    );
    await expect(buildMismatchBatch({ pvRequestId: "req_different" })).rejects.toThrow(
      /MISSING_OR_MISMATCHED_AUDIT_EVENT/,
    );
    await expect(buildMismatchBatch({ pvActionKind: "revise", pvVersionNumber: 2 })).rejects.toThrow(
      /CHECK constraint failed|MISSING_OR_MISMATCHED_AUDIT_EVENT/,
    );

    const versionCount = await env.DB.prepare(`SELECT COUNT(*) AS count FROM prediction_versions`).first<{ count: number }>();
    const auditCount = await env.DB.prepare(`SELECT COUNT(*) AS count FROM audit_events`).first<{ count: number }>();
    expect(versionCount?.count).toBe(0);
    expect(auditCount?.count).toBe(0);

    // Now test the verifier against a privileged tamper where trigger protection is bypassed:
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
      idempotencyKey: "bob-valid-before-tamper",
    });

    // Simulate privileged DB operator dropping immutability trigger and tampering prediction_versions.value_json
    await env.DB.exec(`DROP TRIGGER trg_prediction_versions_no_update;`);
    await env.DB.prepare(`UPDATE prediction_versions SET value_json = ? WHERE id = ?`)
      .bind(divergentStoredValueJson, committed.receipt.versionId)
      .run();

    // Even when external checkpoint matches audit_events, verifyCompetitionAuditChain MUST detect altered prediction_versions!
    const afterValueTamper = await verifyCompetitionAuditChain(env.DB, COMP_ID, {
      checkpoint: {
        competitionId: COMP_ID,
        sequenceNumber: 1,
        eventHash: committed.receipt.auditEventHash,
      },
    });
    expect(afterValueTamper.valid).toBe(false);
    expect(afterValueTamper.errors.some((e) => e.includes("diverges from audit event"))).toBe(true);

    // Restore valid value_json and confirm clean verification passes:
    await env.DB.prepare(`UPDATE prediction_versions SET value_json = ? WHERE id = ?`)
      .bind(auditValueJson, committed.receipt.versionId)
      .run();
    const cleanAgain = await verifyCompetitionAuditChain(env.DB, COMP_ID);
    expect(cleanAgain.valid).toBe(true);

    // Explicitly verify schema_version !== 1 is detected as an error:
    const alteredSchemaDb: D1Database = {
      prepare: (query: string) => {
        const stmt = env.DB.prepare(query);
        if (query.includes("FROM audit_events")) {
          const origBind = stmt.bind.bind(stmt);
          stmt.bind = (...values: unknown[]) => {
            const bound = origBind(...values);
            const origAll = bound.all.bind(bound);
            bound.all = async <T = unknown>() => {
              const res = await origAll<Record<string, unknown>>();
              return {
                ...res,
                results: res.results.map((r) => ({ ...r, schema_version: 2 })) as T[],
              };
            };
            return bound;
          };
        }
        return stmt;
      },
      batch: <T = unknown>(stmts: D1PreparedStatement[]) => env.DB.batch<T>(stmts),
      dump: () => env.DB.dump(),
      exec: (q: string) => env.DB.exec(q),
      withSession: (c?: string) => env.DB.withSession(c),
    };
    const badSchemaResult = await verifyCompetitionAuditChain(alteredSchemaDb, COMP_ID);
    expect(badSchemaResult.valid).toBe(false);
    expect(badSchemaResult.errors.some((e) => e.includes("schema_version"))).toBe(true);
  });

  it("H-2: listRedactedActivityEvents omits hashes, UUIDs, request/idempotency IDs, and private metadata so hidden binary, team, date, and ranking answers cannot be reconstructed", async () => {
    const COMP_A = "SYNTH-H2-A";
    const COMP_B = "SYNTH-H2-B";
    await seedFullEightPlayerFixture(env.DB, COMP_A);
    await seedFullEightPlayerFixture(env.DB, COMP_B);

    const pabloA = createSyntheticLocalActor({
      actorId: "pablo",
      role: "participant",
      competitionId: COMP_A,
      environment: "local_test",
    });
    const adminA = createSyntheticLocalActor({
      actorId: "robert",
      role: "admin",
      competitionId: COMP_A,
      environment: "local_test",
    });
    const pabloB = createSyntheticLocalActor({
      actorId: "pablo",
      role: "participant",
      competitionId: COMP_B,
      environment: "local_test",
    });
    const adminB = createSyntheticLocalActor({
      actorId: "robert",
      role: "admin",
      competitionId: COMP_B,
      environment: "local_test",
    });

    // Submit opposite hidden picks across binary, team, date, and 7-item ranking with revealing idempotencyKeys:
    await service.submitOrRevisePrediction(pabloA, {
      competitionId: COMP_A,
      participantId: "pablo",
      questionId: "sb_coin_flip",
      expectedVersion: 0,
      answer: { kind: "text", value: "Heads" },
      idempotencyKey: "pablo-heads-binary-pick",
    });
    await service.submitOrRevisePrediction(pabloA, {
      competitionId: COMP_A,
      participantId: "pablo",
      questionId: "super_bowl",
      expectedVersion: 0,
      answer: { kind: "text", value: "Kansas City Chiefs" },
      idempotencyKey: "pablo-chiefs-team-pick",
    });
    await service.submitOrRevisePrediction(pabloA, {
      competitionId: COMP_A,
      participantId: "pablo",
      questionId: "mlb_opening",
      expectedVersion: 0,
      answer: { kind: "date", value: "2027-03-24" },
      idempotencyKey: "pablo-mar24-date-pick",
    });
    await service.submitOrRevisePrediction(pabloA, {
      competitionId: COMP_A,
      participantId: "pablo",
      questionId: "mag7",
      expectedVersion: 0,
      answer: {
        kind: "ranking",
        order: ["AAPL", "AMZN", "GOOG", "META", "MSFT", "NVDA", "TSLA"],
      },
      idempotencyKey: "pablo-mag7-alpha-order",
    });

    await service.submitOrRevisePrediction(pabloB, {
      competitionId: COMP_B,
      participantId: "pablo",
      questionId: "sb_coin_flip",
      expectedVersion: 0,
      answer: { kind: "text", value: "Tails" },
      idempotencyKey: "pablo-tails-binary-pick",
    });
    await service.submitOrRevisePrediction(pabloB, {
      competitionId: COMP_B,
      participantId: "pablo",
      questionId: "super_bowl",
      expectedVersion: 0,
      answer: { kind: "text", value: "Buffalo Bills" },
      idempotencyKey: "pablo-bills-team-pick",
    });
    await service.submitOrRevisePrediction(pabloB, {
      competitionId: COMP_B,
      participantId: "pablo",
      questionId: "mlb_opening",
      expectedVersion: 0,
      answer: { kind: "date", value: "2027-04-01" },
      idempotencyKey: "pablo-apr01-date-pick",
    });
    await service.submitOrRevisePrediction(pabloB, {
      competitionId: COMP_B,
      participantId: "pablo",
      questionId: "mag7",
      expectedVersion: 0,
      answer: {
        kind: "ranking",
        order: ["TSLA", "NVDA", "MSFT", "META", "GOOG", "AMZN", "AAPL"],
      },
      idempotencyKey: "pablo-mag7-reverse-order",
    });

    const eventsA = await service.listRedactedActivityEvents(adminA, COMP_A);
    const eventsB = await service.listRedactedActivityEvents(adminB, COMP_B);
    expect(eventsA).toHaveLength(4);
    expect(eventsB).toHaveLength(4);

    const allowedKeys = new Set([
      "competitionId",
      "sequenceNumber",
      "actionType",
      "actorId",
      "actorRole",
      "identityAssurance",
      "participantId",
      "questionId",
      "serverTimestamp",
      "previousVersionNumber",
      "newVersionNumber",
    ]);

    for (const evt of [...eventsA, ...eventsB]) {
      expect(new Set(Object.keys(evt))).toEqual(allowedKeys);
      expect("eventHash" in evt).toBe(false);
      expect("previousEventHash" in evt).toBe(false);
      expect("id" in evt).toBe(false);
      expect("previousEventId" in evt).toBe(false);
      expect("previousVersionId" in evt).toBe(false);
      expect("newVersionId" in evt).toBe(false);
      expect("requestId" in evt).toBe(false);
      expect("idempotencyKey" in evt).toBe(false);
      expect("reason" in evt).toBe(false);
      expect("evidenceRef" in evt).toBe(false);
      expect("beforeValueJson" in evt).toBe(false);
      expect("afterValueJson" in evt).toBe(false);
      expect("schemaVersion" in evt).toBe(false);
    }

    // Zero distinguishing preimage or plaintext leaked between opposite answers:
    const normalize = (list: typeof eventsA) => list.map(({ competitionId: _cid, ...rest }) => rest);
    expect(normalize(eventsA)).toEqual(normalize(eventsB));
  });

  it("H-3: rejects synthetic_local_only actors in production, staging, and local_dev services and keeps test/seed helpers out of the Worker entrypoint", async () => {
    // 1. Entrypoint must not export test actor minting or synthetic seeding helpers
    expect("createSyntheticLocalActor" in workerEntrypoint).toBe(false);
    expect("mintSyntheticLocalActorForTestHarness" in workerEntrypoint).toBe(false);
    expect("seedSyntheticCompetition" in workerEntrypoint).toBe(false);

    // 2. wrangler.jsonc must not configure ENVIRONMENT=local_test
    expect(wranglerConfigRaw).toContain('"ENVIRONMENT": "local_dev"');
    expect(wranglerConfigRaw).not.toContain('"local_test"');

    // 3. Synthetic actor cannot be minted with non-local_test environments
    for (const badEnv of ["production", "staging", "local_dev", ""]) {
      expect(() =>
        createSyntheticLocalActor({
          actorId: "bob",
          role: "participant",
          competitionId: COMP_ID,
          environment: badEnv,
        }),
      ).toThrow(MutationError);
    }

    // 4. Even a valid synthetic test actor must be rejected by non-local_test services
    const syntheticBob = createSyntheticLocalActor({
      actorId: "bob",
      role: "participant",
      competitionId: COMP_ID,
      environment: "local_test",
    });
    const syntheticRobertAdmin = createSyntheticLocalActor({
      actorId: "robert",
      role: "admin",
      competitionId: COMP_ID,
      environment: "local_test",
    });

    for (const deployedEnv of ["production", "staging", "local_dev"]) {
      const nonTestService = new AuditedPredictionService({
        db: env.DB,
        environment: deployedEnv,
        clock,
      });

      await expect(
        nonTestService.submitOrRevisePrediction(syntheticBob, {
          competitionId: COMP_ID,
          participantId: "bob",
          questionId: "sp500",
          expectedVersion: 0,
          answer: { kind: "number", value: 6500 },
          idempotencyKey: `synth-in-${deployedEnv}`,
        }),
      ).rejects.toMatchObject({ code: "UNAUTHENTICATED" });

      await expect(
        nonTestService.withdrawPrediction(syntheticBob, {
          competitionId: COMP_ID,
          participantId: "bob",
          questionId: "sp500",
          expectedVersion: 1,
          idempotencyKey: `synth-withdraw-${deployedEnv}`,
        }),
      ).rejects.toMatchObject({ code: "UNAUTHENTICATED" });

      await expect(
        nonTestService.adminRepairPrediction(syntheticRobertAdmin, {
          competitionId: COMP_ID,
          participantId: "bob",
          questionId: "sp500",
          expectedVersion: 1,
          answer: { kind: "number", value: 6500 },
          reason: "Should fail auth check",
          evidenceRef: "ev:test",
          idempotencyKey: `synth-repair-${deployedEnv}`,
        }),
      ).rejects.toMatchObject({ code: "UNAUTHENTICATED" });

      await expect(
        nonTestService.getEffectivePrediction(syntheticBob, COMP_ID, "bob", "sp500"),
      ).rejects.toMatchObject({ code: "UNAUTHENTICATED" });

      await expect(
        nonTestService.listPredictionVersions(syntheticBob, COMP_ID, "bob", "sp500"),
      ).rejects.toMatchObject({ code: "UNAUTHENTICATED" });

      await expect(
        nonTestService.listRedactedActivityEvents(syntheticRobertAdmin, COMP_ID),
      ).rejects.toMatchObject({ code: "UNAUTHENTICATED" });
    }

    // 5. Public HTTP surface fails closed on unrecognized writes and disables admin endpoints
    const writeResponse = await SELF.fetch("https://example.local/api/submit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    expect(writeResponse.status).toBe(401);

    const adminResponse = await SELF.fetch("https://example.local/api/admin/repair", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    expect(adminResponse.status).toBe(403);
    expect(await adminResponse.json()).toMatchObject({ error: "ADMIN_API_DISABLED" });
  });

  it("M-2 / L-1 / L-2: enforces non-self-repair, SQL draft/final lifecycle blocks, authorization note allowance, withdrawal repairs, and config_json object checks", async () => {
    const robertParticipant = createSyntheticLocalActor({
      actorId: "robert",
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
    const jackAdmin = createSyntheticLocalActor({
      actorId: "jack",
      role: "admin",
      competitionId: COMP_ID,
      environment: "local_test",
    });

    const v1 = await service.submitOrRevisePrediction(robertParticipant, {
      competitionId: COMP_ID,
      participantId: "robert",
      questionId: "super_bowl",
      expectedVersion: 0,
      answer: { kind: "text", value: "Buffalo Bills" },
      idempotencyKey: "robert-v1",
    });

    // Move competition to 'settling' after cutoff:
    clock.setIsoUtc("2027-02-15T12:00:00.000Z");
    await env.DB.prepare(`UPDATE competitions SET lifecycle_state = 'settling' WHERE id = ?`)
      .bind(COMP_ID)
      .run();

    // 4a. Conservative fail-closed rule: entrant-admin CANNOT self-repair their own entry
    await expect(
      service.adminRepairPrediction(robertAdmin, {
        competitionId: COMP_ID,
        participantId: "robert",
        questionId: "super_bowl",
        expectedVersion: 1,
        answer: { kind: "text", value: "Kansas City Chiefs" },
        reason: "Self-repair attempt",
        evidenceRef: "ev:self-1",
        idempotencyKey: "robert-self-repair-blocked",
      }),
    ).rejects.toMatchObject({ code: "UNAUTHORIZED" });

    // 4b. Peer admin ('jack') repairing 'robert' with legitimate "authorization" prose succeeds (L-2),
    // while actual Authorization header leaks ("Authorization: Bearer ...") remain blocked!
    await expect(
      service.adminRepairPrediction(jackAdmin, {
        competitionId: COMP_ID,
        participantId: "robert",
        questionId: "super_bowl",
        expectedVersion: 1,
        answer: { kind: "text", value: "Kansas City Chiefs" },
        reason: "Authorization: Bearer leaked-secret-token",
        evidenceRef: "ev:2027-bad",
        idempotencyKey: "jack-leaked-header",
      }),
    ).rejects.toMatchObject({ code: "SECRET_MATERIAL_FORBIDDEN" });

    const peerRepair = await service.adminRepairPrediction(jackAdmin, {
      competitionId: COMP_ID,
      participantId: "robert",
      questionId: "super_bowl",
      expectedVersion: 1,
      answer: { kind: "text", value: "Kansas City Chiefs" },
      reason: "Approved per two-maintainer authorization note",
      evidenceRef: "ev:2027-01",
      idempotencyKey: "jack-peer-repair",
    });
    expect(peerRepair.status).toBe("committed");
    expect(peerRepair.receipt.versionNumber).toBe(2);

    // 4c. Evidenced post-deadline withdrawal repair (L-1) succeeds for peer admin without altering v1
    const withdrawRepair = await service.adminRepairPrediction(jackAdmin, {
      competitionId: COMP_ID,
      participantId: "robert",
      questionId: "super_bowl",
      expectedVersion: 2,
      answer: null,
      reason: "Confirmed pre-cutoff withdrawal authorization note",
      evidenceRef: "ev:2027-02",
      idempotencyKey: "jack-withdraw-repair",
    });
    expect(withdrawRepair.receipt.versionNumber).toBe(3);

    // 4d. Moving competition to 'final' (and 'draft') blocks admin_repair in BOTH service AND direct SQLite triggers!
    await env.DB.prepare(`UPDATE competitions SET lifecycle_state = 'final' WHERE id = ?`)
      .bind(COMP_ID)
      .run();

    await expect(
      service.adminRepairPrediction(jackAdmin, {
        competitionId: COMP_ID,
        participantId: "robert",
        questionId: "super_bowl",
        expectedVersion: 3,
        answer: { kind: "text", value: "Detroit Lions" },
        reason: "Attempted repair after final",
        evidenceRef: "ev:final",
        idempotencyKey: "jack-after-final",
      }),
    ).rejects.toMatchObject({ code: "COMPETITION_NOT_OPEN" });

    const tsFinal = "2027-12-26T00:00:00.000Z";
    const repairedJson = canonicalJson({ kind: "text", value: "Detroit Lions" });
    const compRow = await env.DB.prepare(
      `SELECT audit_head_seq, audit_head_event_id, audit_head_hash FROM competitions WHERE id = ?`,
    )
      .bind(COMP_ID)
      .first<{ audit_head_seq: number; audit_head_event_id: string; audit_head_hash: string }>();
    const nextSeq = (compRow?.audit_head_seq ?? 0) + 1;
    const hash4 = await computeAuditEventHash({
      schemaVersion: 1,
      id: "evt_final_admin",
      competitionId: COMP_ID,
      sequenceNumber: nextSeq,
      actionType: "prediction.admin_repaired",
      actorId: "jack",
      actorRole: "admin",
      identityAssurance: "synthetic_local_test",
      participantId: "robert",
      questionId: "super_bowl",
      serverTimestamp: tsFinal,
      previousVersionId: withdrawRepair.receipt.versionId,
      newVersionId: "pv_final_admin",
      previousVersionNumber: 3,
      newVersionNumber: 4,
      beforeValueJson: "null",
      afterValueJson: repairedJson,
      reason: "Post-final direct SQL batch",
      evidenceRef: "ev:final",
      requestId: "req_final_admin",
      idempotencyKey: "idem_final_admin",
      previousEventId: compRow!.audit_head_event_id,
      previousEventHash: compRow!.audit_head_hash,
    });

    await expect(
      env.DB.batch([
        env.DB.prepare(
          `INSERT INTO audit_events (
             id, schema_version, competition_id, sequence_number, action_type,
             actor_id, actor_role, identity_assurance, participant_id, question_id, server_timestamp,
             previous_version_id, new_version_id, previous_version_number, new_version_number,
             before_value_json, after_value_json, reason, evidence_ref,
             request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash
           ) VALUES (
             'evt_final_admin', 1, ?, ?, 'prediction.admin_repaired',
             'jack', 'admin', 'synthetic_local_test', 'robert', 'super_bowl', ?,
             ?, 'pv_final_admin', 3, 4,
             'null', ?, 'Post-final direct SQL batch', 'ev:final',
             'req_final_admin', 'idem_final_admin', ?, ?, ?
           )`,
        ).bind(
          COMP_ID,
          nextSeq,
          tsFinal,
          withdrawRepair.receipt.versionId,
          repairedJson,
          compRow!.audit_head_event_id,
          compRow!.audit_head_hash,
          hash4,
        ),
        env.DB.prepare(
          `UPDATE competitions SET audit_head_seq = ?, audit_head_event_id = 'evt_final_admin', audit_head_hash = ?, updated_at = ? WHERE id = ?`,
        ).bind(nextSeq, hash4, tsFinal, COMP_ID),
        env.DB.prepare(
          `INSERT INTO prediction_versions (
             id, competition_id, participant_id, question_id, version_number,
             action_kind, value_json, previous_version_id, audit_event_id,
             created_at, created_by_actor_id, created_by_role, identity_assurance, request_id
           ) VALUES (
             'pv_final_admin', ?, 'robert', 'super_bowl', 4,
             'admin_repair', ?, ?, 'evt_final_admin',
             ?, 'jack', 'admin', 'synthetic_local_test', 'req_final_admin'
           )`,
        ).bind(COMP_ID, repairedJson, withdrawRepair.receipt.versionId, tsFinal),
      ]),
    ).rejects.toThrow(/COMPETITION_NOT_OPEN/);

    // Original v1 and chain integrity remain completely intact:
    const afterFinal = await service.getEffectivePrediction(
      robertParticipant,
      COMP_ID,
      "robert",
      "super_bowl",
    );
    expect(afterFinal?.currentVersionNumber).toBe(3);
    expect(afterFinal?.originalVersionId).toBe(v1.receipt.versionId);

    // 4e. L-2: Non-object questions.config_json ('null', '[]') is rejected by SQLite CHECK
    for (const badConfigJson of ["null", "[]", '"string"', "123"]) {
      await expect(
        env.DB.prepare(
          `INSERT INTO questions (
             competition_id, question_id, prompt, question_type, config_json,
             question_cutoff_at, sort_order, created_at
           ) VALUES (?, 'bad_q', 'Bad config', 'exact', ?, NULL, 99, '2026-11-26T00:00:00.000Z')`,
        )
          .bind(COMP_ID, badConfigJson)
          .run(),
      ).rejects.toThrow(/CHECK constraint failed/);
    }
  });

  it("M-2: rechecks participant enrollment and current roster_role on all protected read methods", async () => {
    await env.DB.prepare(
      `UPDATE participants SET roster_role = 'participant' WHERE competition_id = ? AND participant_id = 'jack'`,
    )
      .bind(COMP_ID)
      .run();

    const jackStaleAdminSession = createSyntheticLocalActor({
      actorId: "jack",
      role: "admin",
      competitionId: COMP_ID,
      environment: "local_test",
    });
    const bob = createSyntheticLocalActor({
      actorId: "bob",
      role: "participant",
      competitionId: COMP_ID,
      environment: "local_test",
    });
    const outsider = createSyntheticLocalActor({
      actorId: "stranger",
      role: "participant",
      competitionId: COMP_ID,
      environment: "local_test",
    });

    await service.submitOrRevisePrediction(bob, {
      competitionId: COMP_ID,
      participantId: "bob",
      questionId: "sp500",
      expectedVersion: 0,
      answer: { kind: "number", value: 6100 },
      idempotencyKey: "bob-sp500",
    });

    await expect(
      service.adminRepairPrediction(jackStaleAdminSession, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 1,
        answer: { kind: "number", value: 6200 },
        reason: "Demoted admin write check",
        evidenceRef: "ev:demoted",
        idempotencyKey: "demoted-write",
      }),
    ).rejects.toMatchObject({ code: "UNAUTHORIZED" });

    await expect(
      service.listRedactedActivityEvents(jackStaleAdminSession, COMP_ID),
    ).rejects.toMatchObject({ code: "UNAUTHORIZED" });

    // Unenrolled actor cannot call self-reads or other reads either
    await expect(
      service.getEffectivePrediction(outsider, COMP_ID, "stranger", "sp500"),
    ).rejects.toMatchObject({ code: "UNAUTHORIZED" });
    await expect(
      service.listPredictionVersions(outsider, COMP_ID, "stranger", "sp500"),
    ).rejects.toMatchObject({ code: "UNAUTHORIZED" });
  });

  it("M-4: bounded retries with jitter commit all 8 simultaneous roster submissions and parallel question saves cleanly", async () => {
    const playerIds = ["robert", "jack", "carlos", "bob", "pablo", "max", "tony", "jose"];
    const actors = playerIds.map((id) =>
      createSyntheticLocalActor({
        actorId: id,
        role: "participant",
        competitionId: COMP_ID,
        environment: "local_test",
      }),
    );

    // Wave 1: all 8 participants submit to sp500 concurrently
    const wave1 = await Promise.all(
      actors.map((actor, idx) =>
        service.submitOrRevisePrediction(actor, {
          competitionId: COMP_ID,
          participantId: actor.actorId,
          questionId: "sp500",
          expectedVersion: 0,
          answer: { kind: "number", value: 6000 + idx * 10 },
          idempotencyKey: `parallel-8-sp500-${actor.actorId}`,
        }),
      ),
    );
    expect(wave1.every((r) => r.status === "committed")).toBe(true);

    // Wave 2: all 8 participants also submit to super_bowl concurrently
    const wave2 = await Promise.all(
      actors.map((actor) =>
        service.submitOrRevisePrediction(actor, {
          competitionId: COMP_ID,
          participantId: actor.actorId,
          questionId: "super_bowl",
          expectedVersion: 0,
          answer: { kind: "text", value: "Buffalo Bills" },
          idempotencyKey: `parallel-8-sb-${actor.actorId}`,
        }),
      ),
    );
    expect(wave2.every((r) => r.status === "committed")).toBe(true);

    const chain = await verifyCompetitionAuditChain(env.DB, COMP_ID);
    expect(chain.valid).toBe(true);
    expect(chain.eventCount).toBe(16);
  });

  it("M-1: aborts zero-row Stage 2 UPDATE via SQLite trigger and never swallows post-batch TRANSACTION_ABORTED as an idempotent replay", async () => {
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

    // 1. Real Stage 2 zero-row UPDATE is rejected inside SQLite by AUDIT_HEAD_NOT_ADVANCED and rolls back everything
    const zeroRowStage2Service = new AuditedPredictionService({
      db: createFaultInjectingDb(env.DB, { zeroRowStage: "advance_competition_audit_head" }),
      environment: "local_test",
      clock,
      maxAuditChainRetries: 0,
    });

    await expect(
      zeroRowStage2Service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 0,
        answer: { kind: "number", value: 6100 },
        idempotencyKey: "zero-row-stage2",
      }),
    ).rejects.toMatchObject({ code: "TRANSACTION_ABORTED" });

    const committedVersions = await env.DB
      .prepare(`SELECT COUNT(*) AS count FROM prediction_versions`)
      .first<{ count: number }>();
    const committedAudits = await env.DB
      .prepare(`SELECT COUNT(*) AS count FROM audit_events`)
      .first<{ count: number }>();
    expect(committedVersions?.count).toBe(0);
    expect(committedAudits?.count).toBe(0);

    // Subsequent writes by Pablo remain completely unblocked and healthy:
    const pabloWrite = await service.submitOrRevisePrediction(pablo, {
      competitionId: COMP_ID,
      participantId: "pablo",
      questionId: "sp500",
      expectedVersion: 0,
      answer: { kind: "number", value: 6200 },
      idempotencyKey: "pablo-unblocked",
    });
    expect(pabloWrite.status).toBe("committed");

    // 2. Post-batch changes !== 1 check throws TRANSACTION_ABORTED directly and is NEVER swallowed into { status: "replayed" }
    const anomalousChangesService = new AuditedPredictionService({
      db: createFaultInjectingDb(env.DB, {
        zeroReportedChangesStage: "advance_competition_audit_head",
      }),
      environment: "local_test",
      clock,
      maxAuditChainRetries: 0,
    });

    await expect(
      anomalousChangesService.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 0,
        answer: { kind: "number", value: 6300 },
        idempotencyKey: "bob-post-batch-check",
      }),
    ).rejects.toMatchObject({ code: "TRANSACTION_ABORTED" });
  });

  it("VERIFIED DEFENSES: foreign_keys PRAGMA, STRICT typing, opens_at boundary, post-cutoff idempotent replay, and tail-truncation detection hold", async () => {
    const fkRow = await env.DB.prepare(`PRAGMA foreign_keys`).first<{ foreign_keys: number }>();
    expect(fkRow?.foreign_keys).toBe(1);

    const bob = createSyntheticLocalActor({
      actorId: "bob",
      role: "participant",
      competitionId: COMP_ID,
      environment: "local_test",
    });

    clock.setIsoUtc("2026-11-26T11:59:59.999Z");
    await expect(
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 0,
        answer: { kind: "number", value: 6050 },
        idempotencyKey: "before-open",
      }),
    ).rejects.toMatchObject({ code: "COMPETITION_NOT_OPEN" });

    clock.setIsoUtc(OPENS_AT);
    const onOpen = await service.submitOrRevisePrediction(bob, {
      competitionId: COMP_ID,
      participantId: "bob",
      questionId: "sp500",
      expectedVersion: 0,
      answer: { kind: "number", value: 6050 },
      idempotencyKey: "exact-open",
    });
    expect(onOpen.status).toBe("committed");

    clock.setIsoUtc("2026-12-05T06:00:00.000Z");
    const postCutoffReplay = await service.submitOrRevisePrediction(bob, {
      competitionId: COMP_ID,
      participantId: "bob",
      questionId: "sp500",
      expectedVersion: 0,
      answer: { kind: "number", value: 6050 },
      idempotencyKey: "exact-open",
    });
    expect(postCutoffReplay.status).toBe("replayed");
    expect(postCutoffReplay.receipt).toEqual(onOpen.receipt);

    await expect(
      service.submitOrRevisePrediction(bob, {
        competitionId: COMP_ID,
        participantId: "bob",
        questionId: "sp500",
        expectedVersion: 0,
        answer: { kind: "number", value: 9999 },
        idempotencyKey: "exact-open",
      }),
    ).rejects.toMatchObject({ code: "IDEMPOTENCY_CONFLICT" });

    // External checkpoint beyond tail detects silent truncation
    const truncatedCheck = await verifyCompetitionAuditChain(env.DB, COMP_ID, {
      checkpoint: {
        competitionId: COMP_ID,
        sequenceNumber: 2,
        eventHash: "f".repeat(64),
      },
    });
    expect(truncatedCheck.valid).toBe(false);
    expect(truncatedCheck.errors.some((e) => e.includes("truncated"))).toBe(true);
  });

  it("Phase 2 infra: isolates local_dev, staging, and production Wrangler environments and D1 bindings with no local_test or public routes", () => {
    const parsed = JSON.parse(wranglerConfigRaw.replace(/^\s*\/\/.*$/gm, "")) as {
      name: string;
      workers_dev?: boolean;
      preview_urls?: boolean;
      routes?: unknown;
      vars?: Record<string, string>;
      d1_databases?: Array<{
        binding: string;
        database_name: string;
        database_id: string;
        migrations_dir: string;
      }>;
      env?: Record<
        string,
        {
          name?: string;
          workers_dev?: boolean;
          preview_urls?: boolean;
          routes?: unknown;
          vars?: Record<string, string>;
          d1_databases?: Array<{
            binding: string;
            database_name: string;
            database_id: string;
            migrations_dir: string;
          }>;
        }
      >;
    };

    const uuidRegex = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
    const placeholderUuid = "00000000-0000-0000-0000-000000000000";

    // Top-level default stays strictly local_dev with placeholder DB and no public routes
    expect(parsed.vars?.ENVIRONMENT).toBe("local_dev");
    expect(parsed.workers_dev).toBe(false);
    expect(parsed.preview_urls).toBe(false);
    expect(parsed.routes).toBeUndefined();
    expect(parsed.d1_databases).toHaveLength(1);
    expect(parsed.d1_databases?.[0]).toMatchObject({
      binding: "DB",
      database_name: "gentlemens-lunch-local-synth",
      database_id: placeholderUuid,
      migrations_dir: "migrations",
    });

    // Explicit isolated staging and production environments
    const staging = parsed.env?.staging;
    const production = parsed.env?.production;
    expect(staging).toBeDefined();
    expect(production).toBeDefined();

    expect(staging?.vars?.ENVIRONMENT).toBe("staging");
    expect(production?.vars?.ENVIRONMENT).toBe("production");
    expect(staging?.name).toBe("gentlemens-lunch-worker-staging");
    expect(production?.name).toBe("gentlemens-lunch-worker-production");
    expect(staging?.workers_dev).toBe(false);
    expect(staging?.preview_urls).toBe(false);
    expect(staging?.routes).toBeUndefined();
    expect(production?.workers_dev).toBe(false);
    expect(production?.preview_urls).toBe(false);
    expect(production?.routes).toEqual([
      {
        pattern: "api.molinagentlemen.us",
        custom_domain: true,
      },
    ]);

    const stagingDb = staging?.d1_databases?.[0];
    const prodDb = production?.d1_databases?.[0];
    expect(staging?.d1_databases).toHaveLength(1);
    expect(production?.d1_databases).toHaveLength(1);
    expect(stagingDb).toMatchObject({
      binding: "DB",
      database_name: "gentlemens-lunch-staging",
      migrations_dir: "migrations",
    });
    expect(prodDb).toMatchObject({
      binding: "DB",
      database_name: "gentlemens-lunch-production",
      migrations_dir: "migrations",
    });
    expect(stagingDb?.database_id).toMatch(uuidRegex);
    expect(prodDb?.database_id).toMatch(uuidRegex);
    expect(stagingDb?.database_id).not.toBe(placeholderUuid);
    expect(prodDb?.database_id).not.toBe(placeholderUuid);
    expect(stagingDb?.database_id).not.toBe(prodDb?.database_id);

    // No local_test override, API tokens, or credentials committed in wrangler.jsonc
    expect(wranglerConfigRaw).not.toContain("local_test");
    expect(wranglerConfigRaw).not.toMatch(/CLOUDFLARE_API_TOKEN|API_KEY|SECRET/i);
  });
});
