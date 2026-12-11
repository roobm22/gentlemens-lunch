import { applyD1Migrations, env, reset, SELF } from "cloudflare:test";
import { beforeEach, describe, expect, it } from "vitest";
import {
  AuditedPredictionService,
  type Clock,
  computeAuditEventHash,
  createSelfSelectedParticipantActor,
  DisabledPhase3EmailAdapter,
  handleWorkerRequest,
  listEligibleCommunicationRecipients,
  listMissingPredictionRecipients,
  MutationError,
  verifyCompetitionAuditChain,
} from "../src/index.js";
import {
  createSyntheticLocalActor,
  ensureSyntheticInvitation,
  seedSyntheticCompetition,
  withSyntheticInvitation,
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

const COMP_ID = "SYNTH-PHASE3-GL27";
const OPENS_AT = "2026-11-26T12:00:00.000Z";
const EXCLUSIVE_CUTOFF_AT = "2026-12-05T05:00:00.000Z";
const EARLY_Q_CUTOFF_AT = "2026-12-02T00:00:00.000Z";
const REVEALS_AT = "2026-12-05T18:00:00.000Z";

const GL27_SYNTH_PARTICIPANTS = [
  { participantId: "robert", displayName: "Robert", email: "robert.p3@gl-synth.example", rosterRole: "admin" as const },
  { participantId: "jack", displayName: "Jack", email: "jack.p3@gl-synth.example", rosterRole: "admin" as const },
  { participantId: "tony", displayName: "Tony", email: "tony.p3@gl-synth.example" },
  { participantId: "max", displayName: "Max", email: "max.p3@gl-synth.example" },
  { participantId: "jose", displayName: "Jose", email: "jose.p3@gl-synth.example" },
  { participantId: "pablo", displayName: "Pablo", email: "pablo.p3@gl-synth.example" },
  { participantId: "carlos", displayName: "Carlos", email: "carlos.p3@gl-synth.example" },
  { participantId: "bob", displayName: "Bob", email: "bob.p3@gl-synth.example" },
  { participantId: "mike", displayName: "Mike", email: "mike.p3@gl-synth.example" },
];

async function seedPhase3Fixture(db: D1Database): Promise<void> {
  await seedSyntheticCompetition(db, {
    competitionId: COMP_ID,
    year: 2027,
    title: "Synthetic GL27 Simplified Backend",
    lifecycleState: "open",
    opensAt: OPENS_AT,
    exclusiveCutoffAt: EXCLUSIVE_CUTOFF_AT,
    revealsAt: REVEALS_AT,
    settlementDate: "2027-12-23",
    createdAt: "2026-11-26T00:00:00.000Z",
    participants: GL27_SYNTH_PARTICIPANTS,
    questions: [
      {
        questionId: "super_bowl",
        prompt: "Super Bowl LXI winner",
        questionType: "winner_runnerup",
        config: {
          group: "Sports",
          choices: ["Buffalo Bills", "Detroit Lions", "Kansas City Chiefs"],
          points: [5, 3],
        },
        sortOrder: 1,
      },
      {
        questionId: "sb_coin_flip",
        prompt: "Super Bowl coin toss",
        questionType: "exact",
        config: { group: "Sports", choices: ["Heads", "Tails"], points: 1 },
        sortOrder: 2,
      },
      {
        questionId: "sp500",
        prompt: "S&P 500 close",
        questionType: "closest",
        config: { group: "Markets", unit: "index", points: [5, 3, 1] },
        sortOrder: 3,
      },
      {
        questionId: "aapl",
        prompt: "Apple stock price",
        questionType: "closest",
        config: { group: "Markets", unit: "usd", points: [5, 3, 1] },
        sortOrder: 4,
      },
      {
        questionId: "fed_rate",
        prompt: "Fed funds upper bound",
        questionType: "closest",
        config: { group: "Markets", unit: "rate", points: [5, 3, 1] },
        sortOrder: 5,
      },
      {
        questionId: "approval",
        prompt: "Approval rating",
        questionType: "closest",
        config: { group: "Politics", unit: "pct", points: [5, 3, 1] },
        sortOrder: 6,
      },
      {
        questionId: "mlb_opening",
        prompt: "MLB Opening Day date",
        questionType: "closest",
        config: { group: "Props", unit: "date", points: [5, 3, 1] },
        questionCutoffAt: EARLY_Q_CUTOFF_AT,
        sortOrder: 7,
      },
      {
        questionId: "mag7",
        prompt: "Mag 7 market cap ranking",
        questionType: "ranking",
        config: {
          group: "Markets",
          items: ["AAPL", "AMZN", "GOOG", "META", "MSFT", "NVDA", "TSLA"],
          points: [5, 3, 1],
        },
        sortOrder: 8,
      },
    ],
  });
}

async function callWorker(
  method: string,
  path: string,
  service: AuditedPredictionService,
  body?: unknown,
  headers?: Record<string, string>,
): Promise<Response> {
  const init: RequestInit = {
    method,
    headers: {
      ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      ...(await withSyntheticInvitation(env.DB, method, path, body, headers)),
    },
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
  };
  return handleWorkerRequest(
    new Request(`https://example.local${path}`, init),
    env as unknown as { DB: D1Database; ENVIRONMENT: string },
    service,
  );
}

describe("Phase 3 Simplified Competition Backend", () => {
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
      rapidDuplicateWindowMs: 3000,
    });
    await seedPhase3Fixture(env.DB);
  });

  it("maintains permanent user uniqueness across seasons, allows skipped years, enforces unique emails, and blocks inactive users", async () => {
    // Seed a prior competition where 'mike' is NOT enrolled and 'bob' IS enrolled, plus another where 'bob' skips
    await seedSyntheticCompetition(env.DB, {
      competitionId: "SYNTH-GL25",
      year: 2025,
      title: "Synthetic GL25",
      lifecycleState: "final",
      opensAt: "2024-11-26T12:00:00.000Z",
      exclusiveCutoffAt: "2024-12-27T05:00:00.000Z",
      isHistorical: true,
      createdAt: "2024-11-26T00:00:00.000Z",
      participants: [
        { participantId: "bob", displayName: "Bob", email: "bob.p3@gl-synth.example" },
      ],
      questions: [],
    });

    await seedSyntheticCompetition(env.DB, {
      competitionId: "SYNTH-GL26",
      year: 2026,
      title: "Synthetic GL26 (Bob skipped)",
      lifecycleState: "final",
      opensAt: "2025-11-26T12:00:00.000Z",
      exclusiveCutoffAt: "2025-12-05T05:00:00.000Z",
      isHistorical: true,
      createdAt: "2025-11-26T00:00:00.000Z",
      participants: [
        { participantId: "robert", displayName: "Robert", email: "robert.p3@gl-synth.example" },
      ],
      questions: [],
    });

    // Single permanent user record for Bob across GL25 and GL27; zero memberships for Mike before GL27
    const userCount = await env.DB
      .prepare(`SELECT COUNT(*) AS c FROM users WHERE id = 'bob'`)
      .first<{ c: number }>();
    expect(userCount?.c).toBe(1);

    const mikeCompetitions = await env.DB
      .prepare(`SELECT competition_id FROM participants WHERE user_id = 'mike'`)
      .all<{ competition_id: string }>();
    expect(mikeCompetitions.results.map((r) => r.competition_id)).toEqual([COMP_ID]);

    // Email uniqueness without silent merge + nullable emails allowed for multiple unknown-email users
    await expect(
      env.DB.prepare(
        `INSERT INTO users (id, display_name, email, created_at, updated_at)
         VALUES ('dup_bob', 'Dup Bob', 'bob.p3@gl-synth.example', '2026-11-30T18:00:00.000Z', '2026-11-30T18:00:00.000Z')`,
      ).run(),
    ).rejects.toThrow(/UNIQUE constraint failed/);

    await env.DB.batch([
      env.DB.prepare(
        `INSERT INTO users (id, display_name, email, created_at, updated_at)
         VALUES ('no_email_1', 'Guest 1', NULL, '2026-11-30T18:00:00.000Z', '2026-11-30T18:00:00.000Z')`,
      ),
      env.DB.prepare(
        `INSERT INTO users (id, display_name, email, created_at, updated_at)
         VALUES ('no_email_2', 'Guest 2', NULL, '2026-11-30T18:00:00.000Z', '2026-11-30T18:00:00.000Z')`,
      ),
    ]);

    // Deactivating a user blocks self-selected HTTP submissions and omits them from active GL27 roster
    await env.DB.prepare(`UPDATE users SET is_active = 0 WHERE id = 'mike'`).run();
    const detailRes = await callWorker("GET", `/api/competitions/${COMP_ID}`, service);
    expect(detailRes.status).toBe(200);
    const detailBody = (await detailRes.json()) as {
      roster: Array<{ participantId: string; displayName: string }>;
    };
    expect(detailBody.roster.some((r) => r.participantId === "mike")).toBe(false);

    const inactiveSubmit = await callWorker(
      "POST",
      `/api/competitions/${COMP_ID}/predictions`,
      service,
      {
        participantId: "mike",
        questionId: "sp500",
        answer: { kind: "number", value: 6500 },
        idempotencyKey: "mike-inactive-submit",
      },
    );
    // The deactivated contestant's invitation no longer resolves, so the write never reaches the service.
    expect(inactiveSubmit.status).toBe(401);
    expect(await inactiveSubmit.json()).toMatchObject({ error: "INVITATION_INVALID" });

    // Submitting against historical competition is rejected
    const histRes = await callWorker(
      "POST",
      `/api/competitions/SYNTH-GL25/predictions`,
      service,
      {
        participantId: "bob",
        questionId: "sp500",
        answer: { kind: "number", value: 5000 },
        idempotencyKey: "hist-write-blocked",
      },
    );
    expect(histRes.status).toBe(404); // question doesn't exist, or if it exists -> COMPETITION_NOT_OPEN
  });

  it("serves public competition/roster/questions without leaking emails and supports all GL prediction types, batch submissions, revisions, and withdrawals", async () => {
    const listRes = await callWorker("GET", "/api/competitions", service);
    expect(listRes.status).toBe(200);
    const listBody = (await listRes.json()) as { competitions: Array<{ id: string }> };
    expect(listBody.competitions.map((c) => c.id)).toContain(COMP_ID);

    const detailRes = await callWorker("GET", `/api/competitions/${COMP_ID}`, service);
    expect(detailRes.status).toBe(200);
    const detailText = await detailRes.text();
    expect(detailText).not.toContain("@gl-synth.example");
    expect(detailText).not.toContain("email");
    const detail = JSON.parse(detailText) as {
      roster: Array<{ participantId: string; displayName: string }>;
      questions: Array<{ questionId: string }>;
    };
    expect(detail.roster).toHaveLength(9);
    expect(detail.roster.map((r) => r.participantId)).toContain("mike");
    expect(detail.roster.every((r) => Object.keys(r).sort().join(",") === "displayName,participantId")).toBe(true);
    expect(detail.questions).toHaveLength(8);

    // Full-sheet replacement submission for Mike covering all GL question types
    const batchRes = await callWorker(
      "POST",
      `/api/competitions/${COMP_ID}/submissions`,
      service,
      {
        participantId: "mike",
        idempotencyKey: "mike-initial-sheet-1",
        submissions: [
          { questionId: "super_bowl", answer: { kind: "text", value: "buffalo bills" } },
          { questionId: "sb_coin_flip", answer: { kind: "text", value: "Heads" } },
          { questionId: "sp500", answer: { kind: "number", value: 6525.5 } },
          { questionId: "aapl", answer: { kind: "number", value: 245.25 } },
          { questionId: "fed_rate", answer: { kind: "number", value: 3.75 } },
          { questionId: "approval", answer: { kind: "number", value: 0.48 } },
          { questionId: "mlb_opening", answer: { kind: "date", value: "2027-03-25" } },
          {
            questionId: "mag7",
            answer: {
              kind: "ranking",
              order: ["NVDA", "AAPL", "MSFT", "GOOG", "AMZN", "META", "TSLA"],
            },
          },
        ],
      },
    );
    expect(batchRes.status).toBe(201);
    const batchBody = (await batchRes.json()) as {
      status: string;
      confirmations: Array<Record<string, unknown>>;
    };
    expect(batchBody.status).toBe("committed");
    expect(batchBody.confirmations).toHaveLength(8);
    // Confirmation omits audit hash, version number, and values
    for (const c of batchBody.confirmations) {
      expect(Object.keys(c).sort()).toEqual([
        "competitionId",
        "confirmationId",
        "idempotencyKey",
        "operation",
        "participantId",
        "questionId",
        "serverTimestamp",
      ]);
      expect("auditEventHash" in c).toBe(false);
      expect("versionNumber" in c).toBe(false);
    }

    // Retry identical batch with same idempotencyKey -> replays cleanly with 0 new rows
    const batchRetry = await callWorker(
      "POST",
      `/api/competitions/${COMP_ID}/submissions`,
      service,
      {
        participantId: "mike",
        idempotencyKey: "mike-initial-sheet-1",
        submissions: [
          { questionId: "super_bowl", answer: { kind: "text", value: "Buffalo Bills" } },
          { questionId: "sb_coin_flip", answer: { kind: "text", value: "Heads" } },
          { questionId: "sp500", answer: { kind: "number", value: 6525.5 } },
          { questionId: "aapl", answer: { kind: "number", value: 245.25 } },
          { questionId: "fed_rate", answer: { kind: "number", value: 3.75 } },
          { questionId: "approval", answer: { kind: "number", value: 0.48 } },
          { questionId: "mlb_opening", answer: { kind: "date", value: "2027-03-25" } },
          {
            questionId: "mag7",
            answer: {
              kind: "ranking",
              order: ["NVDA", "AAPL", "MSFT", "GOOG", "AMZN", "META", "TSLA"],
            },
          },
        ],
      },
    );
    expect(batchRetry.status).toBe(200);
    expect(await batchRetry.json()).toMatchObject({ status: "replayed" });

    // Reusing batch key with fewer questions or modified answer fails with 409 IDEMPOTENCY_CONFLICT
    const batchConflict = await callWorker(
      "POST",
      `/api/competitions/${COMP_ID}/submissions`,
      service,
      {
        participantId: "mike",
        idempotencyKey: "mike-initial-sheet-1",
        submissions: [{ questionId: "sp500", answer: { kind: "number", value: 6525.5 } }],
      },
    );
    expect(batchConflict.status).toBe(409);

    // Advance past rapid-duplicate window -> intentional identical-value revision creates v2 without deleting v1!
    clock.setIsoUtc("2026-11-30T18:05:00.000Z");
    const sameValRevise = await callWorker(
      "POST",
      `/api/competitions/${COMP_ID}/predictions`,
      service,
      {
        participantId: "mike",
        questionId: "sp500",
        answer: { kind: "number", value: 6525.5 },
        idempotencyKey: "mike-intentional-resubmit",
      },
    );
    expect(sameValRevise.status).toBe(201);

    // Advance clock -> withdraw -> withdraw again (409) -> re-submit before deadline
    clock.setIsoUtc("2026-11-30T18:10:00.000Z");
    const withdrawRes = await callWorker(
      "POST",
      `/api/competitions/${COMP_ID}/predictions/withdraw`,
      service,
      {
        participantId: "mike",
        questionId: "sp500",
        idempotencyKey: "mike-withdraw-sp500",
      },
    );
    expect(withdrawRes.status).toBe(201);
    expect(await withdrawRes.json()).toMatchObject({
      status: "committed",
      confirmation: { operation: "withdrawn" },
    });

    clock.setIsoUtc("2026-11-30T18:15:00.000Z");
    const doubleWithdraw = await callWorker(
      "POST",
      `/api/competitions/${COMP_ID}/predictions/withdraw`,
      service,
      {
        participantId: "mike",
        questionId: "sp500",
        idempotencyKey: "mike-withdraw-sp500-again",
      },
    );
    expect(doubleWithdraw.status).toBe(409);
    expect(await doubleWithdraw.json()).toMatchObject({ error: "NO_SUBMISSION_TO_WITHDRAW" });

    const resubmitRes = await callWorker(
      "POST",
      `/api/competitions/${COMP_ID}/predictions`,
      service,
      {
        participantId: "mike",
        questionId: "sp500",
        answer: { kind: "number", value: 6700 },
        idempotencyKey: "mike-resubmit-sp500",
      },
    );
    expect(resubmitRes.status).toBe(201);

    // Authenticated test actor verifies all 4 versions of Mike's sp500 exist in audit history with identity_assurance='invitation_link'
    const mikeTestActor = createSyntheticLocalActor({
      actorId: "mike",
      role: "participant",
      competitionId: COMP_ID,
      environment: "local_test",
    });
    const history = await service.listPredictionVersions(mikeTestActor, COMP_ID, "mike", "sp500");
    expect(history.map((v) => v.versionNumber)).toEqual([1, 2, 3, 4]);
    expect(history.map((v) => v.actionKind)).toEqual(["submit", "revise", "withdraw", "revise"]);
    expect(history.every((v) => v.identityAssurance === "invitation_link")).toBe(true);

    const chain = await verifyCompetitionAuditChain(env.DB, COMP_ID);
    expect(chain.valid).toBe(true);
    expect(chain.eventCount).toBe(11);
  });

  it("blocks rapid double-clicks (value-independent), supports Idempotency-Key header, handles 9 concurrent contestants, and preserves atomic batch rollback", async () => {
    // 1. Submit via Idempotency-Key header
    const first = await callWorker(
      "POST",
      `/api/competitions/${COMP_ID}/predictions`,
      service,
      {
        participantId: "tony",
        questionId: "sp500",
        answer: { kind: "number", value: 6300 },
      },
      { "Idempotency-Key": "tony-hdr-1" },
    );
    expect(first.status).toBe(201);

    // Same header key replays cleanly even 500ms later
    clock.setIsoUtc("2026-11-30T18:00:00.500Z");
    const replay = await callWorker(
      "POST",
      `/api/competitions/${COMP_ID}/predictions`,
      service,
      {
        participantId: "tony",
        questionId: "sp500",
        answer: { kind: "number", value: 6300 },
      },
      { "Idempotency-Key": "tony-hdr-1" },
    );
    expect(replay.status).toBe(200);
    expect(await replay.json()).toMatchObject({ status: "replayed" });

    // Double-click with DIFFERENT idempotency key 1 second later is blocked with 429 regardless of answer value!
    clock.setIsoUtc("2026-11-30T18:00:01.000Z");
    const doubleClick = await callWorker(
      "POST",
      `/api/competitions/${COMP_ID}/predictions`,
      service,
      {
        participantId: "tony",
        questionId: "sp500",
        answer: { kind: "number", value: 9999 },
        idempotencyKey: "tony-double-click-2",
      },
    );
    expect(doubleClick.status).toBe(429);
    expect(await doubleClick.json()).toMatchObject({ error: "RAPID_DUPLICATE_SUBMISSION" });

    // Conflicting Idempotency-Key header vs body is rejected
    const headerMismatch = await callWorker(
      "POST",
      `/api/competitions/${COMP_ID}/predictions`,
      service,
      {
        participantId: "tony",
        questionId: "aapl",
        answer: { kind: "number", value: 250 },
        idempotencyKey: "body-key",
      },
      { "Idempotency-Key": "header-key" },
    );
    expect(headerMismatch.status).toBe(400);

    // Batch atomicity: if second item fails per-question cutoff, first item is NOT committed!
    clock.setIsoUtc(EARLY_Q_CUTOFF_AT); // 2026-12-02T00:00:00.000Z (sp500 open, mlb_opening closed)
    const partialFailBatch = await callWorker(
      "POST",
      `/api/competitions/${COMP_ID}/submissions`,
      service,
      {
        participantId: "bob",
        idempotencyKey: "bob-batch-cutoff-fail",
        submissions: [
          { questionId: "sp500", answer: { kind: "number", value: 6200 } },
          { questionId: "mlb_opening", answer: { kind: "date", value: "2027-03-26" } },
        ],
      },
    );
    expect(partialFailBatch.status).toBe(409);
    const bobVersions = await env.DB
      .prepare(`SELECT COUNT(*) AS c FROM prediction_versions WHERE participant_id = 'bob'`)
      .first<{ c: number }>();
    expect(bobVersions?.c).toBe(0);

    // Concurrent submissions across all 9 GL27 contestants
    clock.setIsoUtc("2026-11-30T18:05:00.000Z");
    const parallelResponses = await Promise.all(
      GL27_SYNTH_PARTICIPANTS.map((p, idx) =>
        callWorker("POST", `/api/competitions/${COMP_ID}/predictions`, service, {
          participantId: p.participantId,
          questionId: "aapl",
          answer: { kind: "number", value: 200 + idx },
          idempotencyKey: `parallel-9-${p.participantId}`,
        }),
      ),
    );
    expect(parallelResponses.every((r) => r.status === 201)).toBe(true);

    const chain = await verifyCompetitionAuditChain(env.DB, COMP_ID);
    expect(chain.valid).toBe(true);
    expect(chain.eventCount).toBe(10); // 1 tony sp500 + 9 aapl
  });

  it("enforces hidden pre-reveal privacy, blocks SelfSelectedParticipantActor from private reads/admin repairs, strips emails, and reveals only effective answers after reveal time", async () => {
    // Bob submits sp500 and super_bowl, then withdraws super_bowl
    await callWorker("POST", `/api/competitions/${COMP_ID}/predictions`, service, {
      participantId: "bob",
      questionId: "sp500",
      answer: { kind: "number", value: 6410 },
      idempotencyKey: "bob-sp500-1",
    });
    await callWorker("POST", `/api/competitions/${COMP_ID}/predictions`, service, {
      participantId: "bob",
      questionId: "super_bowl",
      answer: { kind: "text", value: "Detroit Lions" },
      idempotencyKey: "bob-sb-1",
    });
    clock.setIsoUtc("2026-11-30T18:05:00.000Z");
    await callWorker("POST", `/api/competitions/${COMP_ID}/predictions/withdraw`, service, {
      participantId: "bob",
      questionId: "super_bowl",
      idempotencyKey: "bob-sb-withdraw",
    });

    // SelfSelectedParticipantActor CANNOT read hidden predictions or history or redacted events or repair
    const selfBob = createSelfSelectedParticipantActor({
      participantId: "bob",
      competitionId: COMP_ID,
    });
    await expect(
      service.getEffectivePrediction(selfBob, COMP_ID, "bob", "sp500"),
    ).rejects.toMatchObject({ code: "UNAUTHENTICATED" });
    await expect(
      service.listPredictionVersions(selfBob, COMP_ID, "bob", "sp500"),
    ).rejects.toMatchObject({ code: "UNAUTHENTICATED" });
    await expect(
      service.listRedactedActivityEvents(selfBob, COMP_ID),
    ).rejects.toMatchObject({ code: "UNAUTHENTICATED" });
    await expect(
      service.adminRepairPrediction(selfBob, {
        competitionId: COMP_ID,
        participantId: "mike",
        questionId: "sp500",
        expectedVersion: 0,
        answer: { kind: "number", value: 6000 },
        reason: "Unauthorized attempt",
        evidenceRef: "ev:none",
        idempotencyKey: "self-repair-blocked",
      }),
    ).rejects.toMatchObject({ code: "UNAUTHENTICATED" });

    // Public GET /predictions returns 403 PREDICTIONS_HIDDEN while open AND even when lifecycle='revealed' before reveals_at
    const hiddenOpen = await callWorker(
      "GET",
      `/api/competitions/${COMP_ID}/predictions?participantId=bob`,
      service,
    );
    expect(hiddenOpen.status).toBe(403);
    expect(await hiddenOpen.json()).toMatchObject({ error: "PREDICTIONS_HIDDEN" });

    await env.DB.prepare(`UPDATE competitions SET lifecycle_state = 'revealed' WHERE id = ?`)
      .bind(COMP_ID)
      .run();
    clock.setIsoUtc("2026-12-05T17:59:59.999Z");
    const hiddenBeforeRevealAt = await callWorker(
      "GET",
      `/api/competitions/${COMP_ID}/predictions`,
      service,
    );
    expect(hiddenBeforeRevealAt.status).toBe(403);

    // Reject email strings embedded inside prediction answers & reject admin HTTP endpoints
    const emailInAnswer = await callWorker(
      "POST",
      `/api/competitions/${COMP_ID}/predictions`,
      service,
      {
        participantId: "bob",
        questionId: "super_bowl",
        answer: { kind: "text", value: "leak@gl-synth.example" },
        idempotencyKey: "bob-email-answer",
      },
    );
    expect(emailInAnswer.status).toBe(400);
    expect(await emailInAnswer.text()).not.toContain("leak@gl-synth.example");

    const adminHttpGet = await SELF.fetch("https://example.local/api/admin/activity");
    expect(adminHttpGet.status).toBe(403);

    const bobToken = (await ensureSyntheticInvitation(env.DB, COMP_ID, "bob"))!;
    const badContentType = await callWorker(
      "POST",
      `/api/competitions/${COMP_ID}/predictions`,
      service,
      "plain",
      { "Content-Type": "text/plain", "X-GL-Invitation": bobToken },
    );
    expect(badContentType.status).toBe(415);

    // Without a token the request is refused before its body is read.
    const tokenlessBadContentType = await callWorker(
      "POST",
      `/api/competitions/${COMP_ID}/predictions`,
      service,
      "plain",
      { "Content-Type": "text/plain" },
    );
    expect(tokenlessBadContentType.status).toBe(401);

    const oversized = await handleWorkerRequest(
      new Request(`https://example.local/api/competitions/${COMP_ID}/predictions`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-GL-Invitation": bobToken },
        body: JSON.stringify({ pad: "x".repeat(70 * 1024) }),
      }),
      env as unknown as { DB: D1Database; ENVIRONMENT: string },
      service,
    );
    expect(oversized.status).toBe(413);

    // At reveals_at, GET /predictions exposes ONLY Bob's non-withdrawn effective answer (never Detroit Lions or emails)
    clock.setIsoUtc(REVEALS_AT);
    const revealedRes = await callWorker(
      "GET",
      `/api/competitions/${COMP_ID}/predictions`,
      service,
    );
    expect(revealedRes.status).toBe(200);
    const revealedText = await revealedRes.text();
    expect(revealedText).not.toContain("@gl-synth.example");
    expect(revealedText).not.toContain("Detroit Lions");
    const revealedBody = JSON.parse(revealedText) as {
      predictions: Array<{ participantId: string; questionId: string; answer: unknown }>;
    };
    expect(revealedBody.predictions).toEqual([
      {
        participantId: "bob",
        displayName: "Bob",
        questionId: "sp500",
        answer: { kind: "number", value: 6410 },
      },
    ]);
  });

  it("enforces identity_assurance constraints in DB triggers and prepares private communication recipients without sending", async () => {
    // 1. DB triggers reject admin claiming 'self_selected' and participant claiming 'verified_operator'
    const evtHashAdminBad = await computeAuditEventHash({
      schemaVersion: 1,
      id: "evt_bad_assurance_1",
      competitionId: COMP_ID,
      sequenceNumber: 1,
      actionType: "prediction.admin_repaired",
      actorId: "robert",
      actorRole: "admin",
      identityAssurance: "self_selected",
      participantId: "bob",
      questionId: "sp500",
      serverTimestamp: "2026-11-30T18:00:00.000Z",
      previousVersionId: null,
      newVersionId: "pv_bad_1",
      previousVersionNumber: 0,
      newVersionNumber: 1,
      beforeValueJson: null,
      afterValueJson: '{"kind":"number","value":6100}',
      reason: "Test",
      evidenceRef: "ev:test",
      requestId: "req_bad_1",
      idempotencyKey: "idem_bad_1",
      previousEventId: null,
      previousEventHash: "GENESIS",
    });

    await expect(
      env.DB.prepare(
        `INSERT INTO audit_events (
           id, schema_version, competition_id, sequence_number, action_type,
           actor_id, actor_role, identity_assurance, participant_id, question_id,
           server_timestamp, previous_version_id, new_version_id,
           previous_version_number, new_version_number,
           before_value_json, after_value_json, reason, evidence_ref,
           request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash
         ) VALUES (
           'evt_bad_assurance_1', 1, ?, 1, 'prediction.admin_repaired',
           'robert', 'admin', 'self_selected', 'bob', 'sp500',
           '2026-11-30T18:00:00.000Z', NULL, 'pv_bad_1', 0, 1,
           NULL, '{"kind":"number","value":6100}', 'Test', 'ev:test',
           'req_bad_1', 'idem_bad_1', NULL, 'GENESIS', ?
         )`,
      )
        .bind(COMP_ID, evtHashAdminBad)
        .run(),
    ).rejects.toThrow(/INVALID_IDENTITY_ASSURANCE/);

    const evtHashPartBad = await computeAuditEventHash({
      schemaVersion: 1,
      id: "evt_bad_assurance_2",
      competitionId: COMP_ID,
      sequenceNumber: 1,
      actionType: "prediction.submitted",
      actorId: "bob",
      actorRole: "participant",
      identityAssurance: "verified_operator",
      participantId: "bob",
      questionId: "sp500",
      serverTimestamp: "2026-11-30T18:00:00.000Z",
      previousVersionId: null,
      newVersionId: "pv_bad_2",
      previousVersionNumber: 0,
      newVersionNumber: 1,
      beforeValueJson: null,
      afterValueJson: '{"kind":"number","value":6100}',
      reason: null,
      evidenceRef: null,
      requestId: "req_bad_2",
      idempotencyKey: "idem_bad_2",
      previousEventId: null,
      previousEventHash: "GENESIS",
    });

    await expect(
      env.DB.prepare(
        `INSERT INTO audit_events (
           id, schema_version, competition_id, sequence_number, action_type,
           actor_id, actor_role, identity_assurance, participant_id, question_id,
           server_timestamp, previous_version_id, new_version_id,
           previous_version_number, new_version_number,
           before_value_json, after_value_json, reason, evidence_ref,
           request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash
         ) VALUES (
           'evt_bad_assurance_2', 1, ?, 1, 'prediction.submitted',
           'bob', 'participant', 'verified_operator', 'bob', 'sp500',
           '2026-11-30T18:00:00.000Z', NULL, 'pv_bad_2', 0, 1,
           NULL, '{"kind":"number","value":6100}', NULL, NULL,
           'req_bad_2', 'idem_bad_2', NULL, 'GENESIS', ?
         )`,
      )
        .bind(COMP_ID, evtHashPartBad)
        .run(),
    ).rejects.toThrow(/INVALID_IDENTITY_ASSURANCE/);

    // 2. Communications readiness: opted-in recipients & missing-prediction detection + disabled adapter
    await env.DB.prepare(`UPDATE users SET email_opt_in = 0 WHERE id = 'carlos'`).run();
    await callWorker("POST", `/api/competitions/${COMP_ID}/predictions`, service, {
      participantId: "mike",
      questionId: "sp500",
      answer: { kind: "number", value: 6550 },
      idempotencyKey: "mike-comm-check",
    });

    const recipients = await listEligibleCommunicationRecipients(env.DB, COMP_ID);
    expect(recipients).toHaveLength(8); // 9 minus opted-out carlos
    expect(recipients.some((r) => r.participantId === "carlos")).toBe(false);

    const missing = await listMissingPredictionRecipients(env.DB, COMP_ID);
    const mikeMissing = missing.find((m) => m.recipient.participantId === "mike");
    expect(mikeMissing?.submittedQuestionCount).toBe(1);
    expect(mikeMissing?.totalQuestionCount).toBe(8);
    expect(mikeMissing?.missingQuestionIds).not.toContain("sp500");

    const adapter = new DisabledPhase3EmailAdapter();
    await expect(
      adapter.send({
        eventType: "reminder.missing_predictions",
        competitionId: COMP_ID,
        recipients,
        subject: "Reminder",
        bodyText: "Test",
      }),
    ).rejects.toThrow(/disabled in Phase 3/);
  });
});
