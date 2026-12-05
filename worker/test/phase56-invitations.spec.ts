import { applyD1Migrations, env, reset } from "cloudflare:test";
import { beforeEach, describe, expect, it } from "vitest";
import {
  AuditedPredictionService,
  type Clock,
  handleWorkerRequest,
  verifyCompetitionAuditChain,
} from "../src/index.js";
import { digestInvitationToken } from "../src/invitations.js";
import { seedSyntheticCompetition } from "./helpers.js";

class ManualClock implements Clock {
  public constructor(private currentIso: string) {}
  public nowIsoUtc(): string {
    return this.currentIso;
  }
  public setIsoUtc(nextIso: string): void {
    this.currentIso = nextIso;
  }
}

const COMP_ID = "SYNTH-INVITE-GL27";
const OTHER_COMP_ID = "SYNTH-INVITE-OTHER";
const JACK_TOKEN = "J".repeat(20) + "a1_-".repeat(5) + "xyz";
const BOB_TOKEN = "B".repeat(20) + "b2_-".repeat(5) + "xyz";
const EXPIRED_TOKEN = "E".repeat(20) + "c3_-".repeat(5) + "xyz";
const REVOKED_TOKEN = "R".repeat(20) + "d4_-".repeat(5) + "xyz";
const OTHER_COMP_TOKEN = "O".repeat(20) + "e5_-".repeat(5) + "xyz";
const ORIGIN = "http://127.0.0.1:8000";

function call(
  service: AuditedPredictionService,
  method: string,
  path: string,
  body?: unknown,
  headers: Record<string, string> = {},
): Promise<Response> {
  return handleWorkerRequest(
    new Request(`https://api.molinagentlemen.us${path}`, {
      method,
      headers: {
        Origin: ORIGIN,
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
        ...headers,
      },
      ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
    }),
    {
      ...(env as unknown as { DB: D1Database }),
      ENVIRONMENT: "local_test",
      ALLOWED_ORIGINS: ORIGIN,
    },
    service,
  );
}

async function insertInvitation(
  id: string,
  competitionId: string,
  participantId: string,
  token: string,
  expiresAt: string,
  revokedAt: string | null = null,
): Promise<void> {
  await env.DB.prepare(
    `INSERT INTO participant_invitations
       (id, competition_id, participant_id, token_digest, created_at, expires_at, revoked_at)
     VALUES (?, ?, ?, ?, '2026-11-26T00:00:00.000Z', ?, NULL)`,
  )
    .bind(id, competitionId, participantId, await digestInvitationToken(token), expiresAt)
    .run();
  if (revokedAt) {
    await env.DB.prepare(`UPDATE participant_invitations SET revoked_at = ? WHERE id = ?`)
      .bind(revokedAt, id)
      .run();
  }
}

describe("Phase 5.6 private participant invitation links", () => {
  let clock: ManualClock;
  let service: AuditedPredictionService;

  beforeEach(async () => {
    await reset();
    await applyD1Migrations(env.DB, env.TEST_MIGRATIONS);
    clock = new ManualClock("2026-12-01T18:00:00.000Z");
    service = new AuditedPredictionService({
      db: env.DB,
      environment: "local_test",
      clock,
      rapidDuplicateWindowMs: 3000,
    });
    const base = {
      year: 2027,
      lifecycleState: "open" as const,
      opensAt: "2026-11-26T12:00:00.000Z",
      exclusiveCutoffAt: "2026-12-05T05:00:00.000Z",
      revealsAt: "2026-12-05T18:00:00.000Z",
      settlementDate: "2027-12-23",
      createdAt: "2026-11-26T00:00:00.000Z",
      questions: [
        { questionId: "sp500", prompt: "S&P 500 close", questionType: "closest" as const, config: { unit: "index" as const }, sortOrder: 1 },
        { questionId: "scotus", prompt: "Vacancy?", questionType: "exact" as const, config: { choices: ["Yes", "No"] }, sortOrder: 2 },
      ],
    };
    await seedSyntheticCompetition(env.DB, {
      ...base,
      competitionId: COMP_ID,
      title: "Synthetic Invite GL27",
      participants: [
        { participantId: "jack", displayName: "Jack", email: "jack.inv@gl-synth.example" },
        { participantId: "bob", displayName: "Bob", email: "bob.inv@gl-synth.example" },
      ],
    });
    await seedSyntheticCompetition(env.DB, {
      ...base,
      competitionId: OTHER_COMP_ID,
      title: "Synthetic Other",
      participants: [{ participantId: "jack", displayName: "Jack", email: "jack.inv@gl-synth.example" }],
    });
    await insertInvitation("inv-jack", COMP_ID, "jack", JACK_TOKEN, "2026-12-06T05:00:00.000Z");
    await insertInvitation("inv-bob", COMP_ID, "bob", BOB_TOKEN, "2026-12-06T05:00:00.000Z");
    await insertInvitation("inv-exp", COMP_ID, "jack", EXPIRED_TOKEN, "2026-11-30T00:00:00.000Z");
    await insertInvitation("inv-rev", COMP_ID, "jack", REVOKED_TOKEN, "2026-12-06T05:00:00.000Z", "2026-11-29T00:00:00.000Z");
    await insertInvitation("inv-other", OTHER_COMP_ID, "jack", OTHER_COMP_TOKEN, "2026-12-06T05:00:00.000Z");
  });

  it("stores only token digests and blocks edits other than a single revocation", async () => {
    const rows = await env.DB.prepare(`SELECT token_digest FROM participant_invitations`).all<{ token_digest: string }>();
    const serialized = JSON.stringify(rows.results);
    expect(serialized).not.toContain(JACK_TOKEN);
    expect(rows.results.every((r) => /^[0-9a-f]{64}$/.test(r.token_digest))).toBe(true);

    await expect(
      env.DB.prepare(`UPDATE participant_invitations SET participant_id = 'bob' WHERE id = 'inv-jack'`).run(),
    ).rejects.toThrow(/IMMUTABLE_INVITATION/);
    await expect(
      env.DB.prepare(`UPDATE participant_invitations SET revoked_at = NULL WHERE id = 'inv-rev'`).run(),
    ).rejects.toThrow(/IMMUTABLE_INVITATION/);
  });

  it("resolves a valid invitation to its own contestant and own saved picks only", async () => {
    const jackSave = await call(service, "POST", `/api/competitions/${COMP_ID}/submissions`, {
      participantId: "jack",
      idempotencyKey: "jack-batch-1",
      submissions: [{ questionId: "sp500", answer: { kind: "number", value: 6400 } }],
    }, { "X-GL-Invitation": JACK_TOKEN });
    expect(jackSave.status).toBe(201);

    clock.setIsoUtc("2026-12-01T18:00:05.000Z");
    const bobSave = await call(service, "POST", `/api/competitions/${COMP_ID}/predictions`, {
      participantId: "bob",
      questionId: "scotus",
      answer: { kind: "text", value: "Yes" },
      idempotencyKey: "bob-scotus-1",
    }, { "X-GL-Invitation": BOB_TOKEN });
    expect(bobSave.status).toBe(201);

    const res = await call(service, "POST", "/api/invitations/resolve", undefined, { "X-GL-Invitation": JACK_TOKEN });
    expect(res.status).toBe(200);
    expect(res.headers.get("Referrer-Policy")).toBe("no-referrer");
    const text = await res.text();
    expect(text).not.toContain(JACK_TOKEN);
    expect(text).not.toContain("@");
    const json = JSON.parse(text) as {
      invitation: { competitionId: string; participantId: string; displayName: string };
      predictions: Array<{ questionId: string; answer: unknown }>;
    };
    expect(json.invitation).toMatchObject({ competitionId: COMP_ID, participantId: "jack", displayName: "Jack" });
    expect(json.predictions).toEqual([
      expect.objectContaining({ questionId: "sp500", answer: { kind: "number", value: 6400 } }),
    ]);

    // Name selection alone still never returns hidden picks.
    const hidden = await call(service, "GET", `/api/competitions/${COMP_ID}/predictions?participantId=jack`);
    expect(hidden.status).toBe(403);
  });

  it("rejects malformed, unknown, expired, and revoked invitations without echoing the token", async () => {
    const cases: Array<[string, number, string]> = [
      ["short", 401, "INVITATION_INVALID"],
      ["Z".repeat(43), 401, "INVITATION_INVALID"],
      [EXPIRED_TOKEN, 401, "INVITATION_EXPIRED"],
      [REVOKED_TOKEN, 401, "INVITATION_INVALID"],
      ["12345", 401, "INVITATION_INVALID"],
    ];
    for (const [token, status, code] of cases) {
      const res = await call(service, "POST", "/api/invitations/resolve", undefined, { "X-GL-Invitation": token });
      expect(res.status).toBe(status);
      const text = await res.text();
      expect(JSON.parse(text).error).toBe(code);
      if (typeof token === "string") expect(text).not.toContain(token);
    }
  });

  it("prevents cross-participant and cross-competition use of an invitation", async () => {
    const asBob = await call(service, "POST", `/api/competitions/${COMP_ID}/predictions`, {
      participantId: "bob",
      questionId: "sp500",
      answer: { kind: "number", value: 1 },
      idempotencyKey: "jack-token-as-bob",
    }, { "X-GL-Invitation": JACK_TOKEN });
    expect(asBob.status).toBe(403);
    expect(((await asBob.json()) as { error: string }).error).toBe("INVITATION_MISMATCH");

    const otherComp = await call(service, "POST", `/api/competitions/${COMP_ID}/predictions`, {
      participantId: "jack",
      questionId: "sp500",
      answer: { kind: "number", value: 1 },
      idempotencyKey: "other-comp-token",
    }, { "X-GL-Invitation": OTHER_COMP_TOKEN });
    expect(otherComp.status).toBe(403);

    const expired = await call(service, "POST", `/api/competitions/${COMP_ID}/submissions`, {
      participantId: "jack",
      idempotencyKey: "expired-batch",
      submissions: [{ questionId: "sp500", answer: { kind: "number", value: 1 } }],
    }, { "X-GL-Invitation": EXPIRED_TOKEN });
    expect(expired.status).toBe(401);

    const count = await env.DB.prepare(`SELECT COUNT(*) AS n FROM prediction_versions`).first<{ n: number }>();
    expect(count?.n).toBe(0);
  });

  it("keeps server deadline enforcement and never writes tokens into audit payloads", async () => {
    const ok = await call(service, "POST", `/api/competitions/${COMP_ID}/submissions`, {
      participantId: "jack",
      idempotencyKey: "jack-full",
      submissions: [
        { questionId: "sp500", answer: { kind: "number", value: 6400 } },
        { questionId: "scotus", answer: { kind: "text", value: "No" } },
      ],
    }, { "X-GL-Invitation": JACK_TOKEN });
    expect(ok.status).toBe(201);

    clock.setIsoUtc("2026-12-05T05:00:00.000Z");
    const late = await call(service, "POST", `/api/competitions/${COMP_ID}/predictions`, {
      participantId: "jack",
      questionId: "sp500",
      answer: { kind: "number", value: 6500 },
      idempotencyKey: "jack-late",
    }, { "X-GL-Invitation": JACK_TOKEN });
    expect(late.status).toBe(409);
    expect(((await late.json()) as { error: string }).error).toBe("DEADLINE_PASSED");

    const audit = await env.DB.prepare(`SELECT * FROM audit_events`).all();
    const dump = JSON.stringify(audit.results);
    expect(dump).not.toContain(JACK_TOKEN);
    expect(dump).not.toContain(await digestInvitationToken(JACK_TOKEN));
    const chain = await verifyCompetitionAuditChain(env.DB, COMP_ID);
    expect(chain.valid).toBe(true);
  });
});
