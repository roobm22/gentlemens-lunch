import { applyD1Migrations, env, reset } from "cloudflare:test";
import { beforeEach, describe, expect, it } from "vitest";
import {
  AuditedPredictionService,
  type Clock,
  canonicalJson,
  computeAuditEventHash,
  handleWorkerRequest,
  verifyCompetitionAuditChain,
} from "../src/index.js";
import { createSyntheticLocalActor, ensureSyntheticInvitation } from "./helpers.js";
import { seedSyntheticCompetition } from "./seed.js";

/**
 * Issue #63 / migration 0008: invitation-link writes record `identity_assurance =
 * 'invitation_link'`. These tests build a database at 0007 with rows already
 * written as `self_selected` (as production holds them), apply 0008, and check that
 * every existing row survives verbatim and that one audit chain spans both levels.
 * Synthetic data only.
 */
class ManualClock implements Clock {
  public constructor(private currentIso: string) {}
  public nowIsoUtc(): string {
    return this.currentIso;
  }
  public setIsoUtc(nextIso: string): void {
    this.currentIso = nextIso;
  }
}

const COMP_ID = "SYNTH-ASSURANCE-GL27";
const ORIGIN = "http://127.0.0.1:8000";
const MIGRATION_0008 = "0008_invitation_link_assurance.sql";
const PRE_0008 = env.TEST_MIGRATIONS.filter((m) => m.name !== MIGRATION_0008);
const REBUILT_TABLES = ["audit_events", "prediction_versions", "effective_predictions", "idempotency_records"];

function post(
  service: AuditedPredictionService,
  token: string,
  body: Record<string, unknown>,
): Promise<Response> {
  return handleWorkerRequest(
    new Request(`https://api.molinagentlemen.us/api/competitions/${COMP_ID}/predictions`, {
      method: "POST",
      headers: { Origin: ORIGIN, "Content-Type": "application/json", "X-GL-Invitation": token },
      body: JSON.stringify(body),
    }),
    {
      ...(env as unknown as { DB: D1Database }),
      ENVIRONMENT: "local_test",
      ALLOWED_ORIGINS: ORIGIN,
    } as never,
    service,
  );
}

/**
 * Writes one participant prediction the way the pre-0008 Worker did
 * (`identity_assurance = 'self_selected'`), with a correct event hash, head
 * advance, version, effective pointer and idempotency record.
 */
async function rawSelfSelectedWrite(
  participantId: string,
  questionId: string,
  value: unknown,
  timestamp: string,
): Promise<void> {
  const head = (await env.DB.prepare(
    `SELECT audit_head_seq AS seq, audit_head_event_id AS eid, audit_head_hash AS hash FROM competitions WHERE id = ?`,
  )
    .bind(COMP_ID)
    .first<{ seq: number; eid: string | null; hash: string }>())!;
  const current = await env.DB.prepare(
    `SELECT ep.current_version_number AS n, ep.current_version_id AS vid, pv.value_json AS v
     FROM effective_predictions ep JOIN prediction_versions pv ON pv.id = ep.current_version_id
     WHERE ep.competition_id = ? AND ep.participant_id = ? AND ep.question_id = ?`,
  )
    .bind(COMP_ID, participantId, questionId)
    .first<{ n: number; vid: string; v: string }>();
  const previousNumber = current?.n ?? 0;
  const newNumber = previousNumber + 1;
  const actionType = current ? "prediction.revised" : "prediction.submitted";
  const actionKind = current ? "revise" : "submit";
  const suffix = `${participantId}_${questionId}_${newNumber}`;
  const eventId = `evt_pre_${suffix}`;
  const versionId = `pv_pre_${suffix}`;
  const requestId = `req_pre_${suffix}`;
  const idempotencyKey = `idem_pre_${suffix}`;
  const valueJson = canonicalJson(value);
  const sequenceNumber = head.seq + 1;
  const eventHash = await computeAuditEventHash({
    schemaVersion: 1,
    id: eventId,
    competitionId: COMP_ID,
    sequenceNumber,
    actionType,
    actorId: participantId,
    actorRole: "participant",
    identityAssurance: "self_selected",
    participantId,
    questionId,
    serverTimestamp: timestamp,
    previousVersionId: current?.vid ?? null,
    newVersionId: versionId,
    previousVersionNumber: previousNumber,
    newVersionNumber: newNumber,
    beforeValueJson: current?.v ?? null,
    afterValueJson: valueJson,
    reason: null,
    evidenceRef: null,
    requestId,
    idempotencyKey,
    previousEventId: head.eid,
    previousEventHash: head.hash,
  });
  await env.DB.batch([
    env.DB.prepare(
      `INSERT INTO audit_events (
         id, schema_version, competition_id, sequence_number, action_type,
         actor_id, actor_role, identity_assurance, participant_id, question_id, server_timestamp,
         previous_version_id, new_version_id, previous_version_number, new_version_number,
         before_value_json, after_value_json, reason, evidence_ref,
         request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash
       ) VALUES (?, 1, ?, ?, ?, ?, 'participant', 'self_selected', ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?)`,
    ).bind(
      eventId, COMP_ID, sequenceNumber, actionType, participantId, participantId, questionId, timestamp,
      current?.vid ?? null, versionId, previousNumber, newNumber, current?.v ?? null, valueJson,
      requestId, idempotencyKey, head.eid, head.hash, eventHash,
    ),
    env.DB.prepare(
      `UPDATE competitions SET audit_head_seq = ?, audit_head_event_id = ?, audit_head_hash = ?, updated_at = ? WHERE id = ?`,
    ).bind(sequenceNumber, eventId, eventHash, timestamp, COMP_ID),
    env.DB.prepare(
      `INSERT INTO prediction_versions (
         id, competition_id, participant_id, question_id, version_number, action_kind, value_json,
         previous_version_id, audit_event_id, created_at, created_by_actor_id, created_by_role,
         identity_assurance, request_id
       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'participant', 'self_selected', ?)`,
    ).bind(
      versionId, COMP_ID, participantId, questionId, newNumber, actionKind, valueJson,
      current?.vid ?? null, eventId, timestamp, participantId, requestId,
    ),
    current
      ? env.DB.prepare(
          `UPDATE effective_predictions SET current_version_number = ?, current_version_id = ?, last_audit_event_id = ?, updated_at = ?
           WHERE competition_id = ? AND participant_id = ? AND question_id = ?`,
        ).bind(newNumber, versionId, eventId, timestamp, COMP_ID, participantId, questionId)
      : env.DB.prepare(
          `INSERT INTO effective_predictions (competition_id, participant_id, question_id, current_version_number,
             current_version_id, original_version_id, last_audit_event_id, updated_at)
           VALUES (?, ?, ?, 1, ?, ?, ?, ?)`,
        ).bind(COMP_ID, participantId, questionId, versionId, versionId, eventId, timestamp),
    env.DB.prepare(
      `INSERT INTO idempotency_records (competition_id, actor_id, idempotency_key, request_id, request_fingerprint,
         action_kind, participant_id, question_id, resulting_version_id, resulting_version_number, audit_event_id, recorded_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    ).bind(
      COMP_ID, participantId, idempotencyKey, requestId, "a".repeat(64), actionKind, participantId, questionId,
      versionId, newNumber, eventId, timestamp,
    ),
  ]);
}

/** Every column of every row (value and SQLite storage class), in a stable order. */
async function snapshotRows(): Promise<Record<string, unknown[]>> {
  const out: Record<string, unknown[]> = {};
  for (const table of [...REBUILT_TABLES, "competitions"]) {
    const columns = (await env.DB.prepare(`SELECT name FROM pragma_table_info(?) ORDER BY cid`).bind(table).all<{ name: string }>())
      .results.map((c) => c.name);
    const select = columns.map((c) => `${c}, typeof(${c}) AS ${c}__type`).join(", ");
    const rows = await env.DB.prepare(`SELECT ${select} FROM ${table} ORDER BY ${columns.slice(0, 3).join(", ")}`).all();
    out[table] = rows.results;
  }
  return out;
}

async function schemaObjects(): Promise<string[]> {
  const rows = await env.DB.prepare(
    `SELECT type || ':' || name AS entry FROM sqlite_schema
     WHERE name NOT LIKE 'sqlite_%' AND name NOT LIKE '_cf_%' AND name != 'd1_migrations'
     ORDER BY type, name`,
  ).all<{ entry: string }>();
  return rows.results.map((r) => r.entry);
}

describe("Invitation-link identity assurance (migration 0008)", () => {
  let clock: ManualClock;
  let service: AuditedPredictionService;
  let jackToken: string;
  let bobToken: string;

  beforeEach(async () => {
    await reset();
    expect(PRE_0008.length).toBe(env.TEST_MIGRATIONS.length - 1);
    await applyD1Migrations(env.DB, PRE_0008);
    clock = new ManualClock("2026-12-01T18:00:00.000Z");
    service = new AuditedPredictionService({ db: env.DB, environment: "local_test", clock, rapidDuplicateWindowMs: 0 });
    await seedSyntheticCompetition(env.DB, {
      competitionId: COMP_ID,
      year: 2027,
      title: "Synthetic Assurance GL27",
      lifecycleState: "open",
      opensAt: "2026-11-26T12:00:00.000Z",
      exclusiveCutoffAt: "2026-12-05T05:00:00.000Z",
      revealsAt: "2026-12-05T18:00:00.000Z",
      settlementDate: "2027-12-23",
      createdAt: "2026-11-26T00:00:00.000Z",
      participants: [
        { participantId: "jack", displayName: "Jack", email: "jack.assure@gl-synth.example" },
        { participantId: "bob", displayName: "Bob", email: "bob.assure@gl-synth.example" },
        { participantId: "rob", displayName: "Rob", email: "rob.assure@gl-synth.example", rosterRole: "admin" },
      ],
      questions: [
        { questionId: "sp500", prompt: "S&P 500 close", questionType: "closest", config: { unit: "index" }, sortOrder: 1 },
        { questionId: "gold", prompt: "Gold close", questionType: "closest", config: { unit: "usd" }, sortOrder: 2 },
      ],
    });
    jackToken = (await ensureSyntheticInvitation(env.DB, COMP_ID, "jack"))!;
    bobToken = (await ensureSyntheticInvitation(env.DB, COMP_ID, "bob"))!;
  });

  it("refuses a link write before 0008 is applied without storing anything (release order: migration first)", async () => {
    const res = await post(service, jackToken, {
      participantId: "jack", questionId: "sp500", answer: { kind: "number", value: 6400 }, idempotencyKey: "early",
    });
    expect(res.status).toBe(500);
    expect(((await res.json()) as { error: string }).error).toBe("TRANSACTION_ABORTED");
    const counts = await env.DB.prepare(
      `SELECT (SELECT count(*) FROM audit_events) AS a, (SELECT count(*) FROM prediction_versions) AS p,
              (SELECT audit_head_seq FROM competitions WHERE id = ?) AS seq`,
    ).bind(COMP_ID).first<{ a: number; p: number; seq: number }>();
    expect(counts).toEqual({ a: 0, p: 0, seq: 0 });
  });

  it("keeps pre-existing rows verbatim and verifies one chain across self_selected and invitation_link writes", async () => {
    // Before 0008: two self_selected writes (submit + revise), a self_selected submit for Bob,
    // and one synthetic_local_test write through the service.
    await rawSelfSelectedWrite("jack", "sp500", { kind: "number", value: 6100 }, "2026-12-01T18:00:00.000Z");
    await rawSelfSelectedWrite("jack", "sp500", { kind: "number", value: 6200 }, "2026-12-01T18:00:01.000Z");
    await rawSelfSelectedWrite("bob", "gold", { kind: "number", value: 2500 }, "2026-12-01T18:00:02.000Z");
    clock.setIsoUtc("2026-12-01T18:00:03.000Z");
    await service.submitOrRevisePrediction(
      createSyntheticLocalActor({ actorId: "bob", role: "participant", competitionId: COMP_ID, environment: "local_test" }),
      { competitionId: COMP_ID, participantId: "bob", questionId: "sp500", answer: { kind: "number", value: 6000 }, expectedVersion: 0, idempotencyKey: "bob-synth" },
    );
    const preChain = await verifyCompetitionAuditChain(env.DB, COMP_ID);
    expect(preChain.valid).toBe(true);
    expect(preChain.eventCount).toBe(4);

    const rowsBefore = await snapshotRows();
    const schemaBefore = await schemaObjects();

    await applyD1Migrations(env.DB, env.TEST_MIGRATIONS);
    const applied = await env.DB.prepare(`SELECT name FROM d1_migrations WHERE name = ?`).bind(MIGRATION_0008).first();
    expect(applied).not.toBeNull();

    // Same rows, same values, same storage classes; same tables, indexes and triggers; no staging leftovers.
    expect(await snapshotRows()).toEqual(rowsBefore);
    expect(await schemaObjects()).toEqual(schemaBefore);
    expect((await env.DB.prepare(`PRAGMA foreign_key_check`).all()).results).toEqual([]);
    const triggerSql = (await env.DB.prepare(
      `SELECT sql FROM sqlite_schema WHERE name = 'trg_audit_events_validate_identity_assurance'`,
    ).first<{ sql: string }>())!.sql;
    expect(triggerSql).toContain("'self_selected', 'invitation_link', 'synthetic_local_test', 'historical_import'");

    // After 0008: link writes through the Worker (a revision of a self_selected chain and a fresh submit).
    clock.setIsoUtc("2026-12-02T18:00:00.000Z");
    const revise = await post(service, jackToken, {
      participantId: "jack", questionId: "sp500", answer: { kind: "number", value: 6300 }, idempotencyKey: "jack-link-v3",
    });
    expect(revise.status).toBe(201);
    clock.setIsoUtc("2026-12-02T18:00:01.000Z");
    const submit = await post(service, bobToken, {
      participantId: "bob", questionId: "gold", answer: { kind: "number", value: 2600 }, idempotencyKey: "bob-link-gold-v2",
    });
    expect(submit.status).toBe(201);

    const levels = await env.DB.prepare(
      `SELECT ae.sequence_number AS seq, ae.identity_assurance AS ae_level, pv.identity_assurance AS pv_level
       FROM audit_events ae JOIN prediction_versions pv ON pv.audit_event_id = ae.id
       WHERE ae.competition_id = ? ORDER BY ae.sequence_number`,
    ).bind(COMP_ID).all<{ seq: number; ae_level: string; pv_level: string }>();
    expect(levels.results).toEqual([
      { seq: 1, ae_level: "self_selected", pv_level: "self_selected" },
      { seq: 2, ae_level: "self_selected", pv_level: "self_selected" },
      { seq: 3, ae_level: "self_selected", pv_level: "self_selected" },
      { seq: 4, ae_level: "synthetic_local_test", pv_level: "synthetic_local_test" },
      { seq: 5, ae_level: "invitation_link", pv_level: "invitation_link" },
      { seq: 6, ae_level: "invitation_link", pv_level: "invitation_link" },
    ]);

    const chain = await verifyCompetitionAuditChain(env.DB, COMP_ID);
    expect(chain.errors).toEqual([]);
    expect(chain.valid).toBe(true);
    expect(chain.eventCount).toBe(6);

    // A Worker released before 0008 (rollback target) still writes self_selected after it.
    await rawSelfSelectedWrite("jack", "gold", { kind: "number", value: 2400 }, "2026-12-02T18:00:02.000Z");
    expect((await verifyCompetitionAuditChain(env.DB, COMP_ID)).valid).toBe(true);
  });

  it("allows invitation_link only for participant actors and keeps versions matched to their audit event", async () => {
    await applyD1Migrations(env.DB, env.TEST_MIGRATIONS);
    const insertEvent = (id: string, role: string, actorId: string, level: string) =>
      env.DB.prepare(
        `INSERT INTO audit_events (
           id, schema_version, competition_id, sequence_number, action_type, actor_id, actor_role, identity_assurance,
           participant_id, question_id, server_timestamp, previous_version_id, new_version_id,
           previous_version_number, new_version_number, before_value_json, after_value_json, reason, evidence_ref,
           request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash
         )
         SELECT ?, 1, id, audit_head_seq + 1, 'competition.lifecycle_changed', ?, ?, ?,
           NULL, NULL, '2026-12-01T18:00:00.000Z', NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL,
           ?, NULL, audit_head_event_id, audit_head_hash, ?
         FROM competitions WHERE id = ?`,
      ).bind(id, actorId, role, level, `req_${id}`, "b".repeat(64), COMP_ID);

    await expect(insertEvent("evt_admin_link", "admin", "rob", "invitation_link").run()).rejects.toThrow(/INVALID_IDENTITY_ASSURANCE/);
    await expect(insertEvent("evt_system_link", "system", "system", "invitation_link").run()).rejects.toThrow(/INVALID_IDENTITY_ASSURANCE/);
    await expect(insertEvent("evt_part_operator", "participant", "jack", "verified_operator").run()).rejects.toThrow(/INVALID_IDENTITY_ASSURANCE/);
    // An unknown level is refused (by the trigger or the column CHECK, whichever SQLite evaluates first).
    await expect(insertEvent("evt_bogus", "participant", "jack", "invitation_token").run()).rejects.toThrow(
      /INVALID_IDENTITY_ASSURANCE|CHECK constraint failed/,
    );

    // A prediction version cannot claim a different level from its audit event.
    clock.setIsoUtc("2026-12-01T18:00:00.000Z");
    await rawSelfSelectedWrite("jack", "sp500", { kind: "number", value: 6100 }, "2026-12-01T18:00:00.000Z");
    const head = (await env.DB.prepare(`SELECT audit_head_seq AS seq, audit_head_event_id AS eid, audit_head_hash AS hash FROM competitions WHERE id = ?`)
      .bind(COMP_ID).first<{ seq: number; eid: string; hash: string }>())!;
    await expect(
      env.DB.batch([
        env.DB.prepare(
          `INSERT INTO audit_events (
             id, schema_version, competition_id, sequence_number, action_type, actor_id, actor_role, identity_assurance,
             participant_id, question_id, server_timestamp, previous_version_id, new_version_id,
             previous_version_number, new_version_number, before_value_json, after_value_json, reason, evidence_ref,
             request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash
           ) VALUES ('evt_mismatch', 1, ?, ?, 'prediction.submitted', 'bob', 'participant', 'invitation_link',
             'bob', 'sp500', '2026-12-01T18:00:05.000Z', NULL, 'pv_mismatch', 0, 1, NULL, '{"kind":"number","value":1}',
             NULL, NULL, 'req_mismatch', NULL, ?, ?, ?)`,
        ).bind(COMP_ID, head.seq + 1, head.eid, head.hash, "c".repeat(64)),
        env.DB.prepare(
          `UPDATE competitions SET audit_head_seq = ?, audit_head_event_id = 'evt_mismatch', audit_head_hash = ? WHERE id = ?`,
        ).bind(head.seq + 1, "c".repeat(64), COMP_ID),
        env.DB.prepare(
          `INSERT INTO prediction_versions (
             id, competition_id, participant_id, question_id, version_number, action_kind, value_json,
             previous_version_id, audit_event_id, created_at, created_by_actor_id, created_by_role, identity_assurance, request_id
           ) VALUES ('pv_mismatch', ?, 'bob', 'sp500', 1, 'submit', '{"kind":"number","value":1}', NULL, 'evt_mismatch',
             '2026-12-01T18:00:05.000Z', 'bob', 'participant', 'self_selected', 'req_mismatch')`,
        ).bind(COMP_ID),
      ]),
    ).rejects.toThrow(/MISMATCHED_IDENTITY_ASSURANCE/);
    expect((await verifyCompetitionAuditChain(env.DB, COMP_ID)).valid).toBe(true);
  });
});
