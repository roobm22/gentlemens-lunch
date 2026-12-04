import { applyD1Migrations, env, reset } from "cloudflare:test";
import { beforeEach, describe, expect, it } from "vitest";
import {
  AuditedPredictionService,
  type Clock,
  handleWorkerRequest,
  verifyCompetitionAuditChain,
} from "../src/index.js";
import { digestInvitationToken } from "../src/invitations.js";
import { ensureSyntheticInvitation, seedSyntheticCompetition } from "./helpers.js";

/**
 * 2026-12-04 maintainer decision: every public participant write requires the
 * contestant's own private invitation link. Name selection no longer authorizes
 * anything. These tests pin that on each write route and each runtime.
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

const COMP_ID = "SYNTH-MANDATORY-GL27";
const OTHER_COMP_ID = "SYNTH-MANDATORY-OTHER";
const CUTOFF = "2026-12-05T05:00:00.000Z";
const ORIGIN = "http://127.0.0.1:8000";
const EXPIRED_TOKEN = "E".repeat(20) + "c3_-".repeat(5) + "xyz";
const REVOKED_TOKEN = "R".repeat(20) + "d4_-".repeat(5) + "xyz";
const REPLACED_TOKEN = "P".repeat(20) + "f6_-".repeat(5) + "xyz";
const REPLACEMENT_TOKEN = "N".repeat(20) + "g7_-".repeat(5) + "xyz";
const UNKNOWN_TOKEN = "U".repeat(20) + "h8_-".repeat(5) + "xyz";

type Route = "predictions" | "submissions" | "predictions/withdraw";
const ROUTES: readonly Route[] = ["predictions", "submissions", "predictions/withdraw"];

function bodyFor(route: Route, participantId: string, key: string): Record<string, unknown> {
  if (route === "submissions") {
    return {
      participantId,
      idempotencyKey: key,
      submissions: [{ questionId: "sp500", answer: { kind: "number", value: 6400 } }],
    };
  }
  if (route === "predictions") {
    return {
      participantId,
      questionId: "sp500",
      answer: { kind: "number", value: 6400 },
      idempotencyKey: key,
    };
  }
  return { participantId, questionId: "sp500", idempotencyKey: key };
}

function post(
  service: AuditedPredictionService,
  route: Route,
  body: unknown,
  headers: Record<string, string> = {},
  environment = "local_test",
  extraEnv: Record<string, string> = {},
): Promise<Response> {
  return handleWorkerRequest(
    new Request(`https://api.molinagentlemen.us/api/competitions/${COMP_ID}/${route}`, {
      method: "POST",
      headers: { Origin: ORIGIN, "Content-Type": "application/json", ...headers },
      body: JSON.stringify(body),
    }),
    {
      ...(env as unknown as { DB: D1Database }),
      ENVIRONMENT: environment,
      ALLOWED_ORIGINS: ORIGIN,
      ...extraEnv,
    } as never,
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
       (id, competition_id, participant_id, token_digest, created_at, expires_at)
     VALUES (?, ?, ?, ?, '2026-11-26T00:00:00.000Z', ?)`,
  )
    .bind(id, competitionId, participantId, await digestInvitationToken(token), expiresAt)
    .run();
  if (revokedAt) {
    await env.DB.prepare(`UPDATE participant_invitations SET revoked_at = ? WHERE id = ?`)
      .bind(revokedAt, id)
      .run();
  }
}

const countVersions = async () =>
  (await env.DB.prepare(`SELECT count(*) AS n FROM prediction_versions`).first<{ n: number }>())!.n;
const countAudit = async () =>
  (await env.DB.prepare(`SELECT count(*) AS n FROM audit_events`).first<{ n: number }>())!.n;

describe("Mandatory private invitation for every participant write", () => {
  let clock: ManualClock;
  let service: AuditedPredictionService;
  let jackToken: string;
  let bobToken: string;
  let otherCompToken: string;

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
      exclusiveCutoffAt: CUTOFF,
      revealsAt: "2026-12-05T18:00:00.000Z",
      settlementDate: "2027-12-23",
      createdAt: "2026-11-26T00:00:00.000Z",
      questions: [
        { questionId: "sp500", prompt: "S&P 500 close", questionType: "closest" as const, config: { unit: "index" as const }, sortOrder: 1 },
      ],
    };
    await seedSyntheticCompetition(env.DB, {
      ...base,
      competitionId: COMP_ID,
      title: "Synthetic Mandatory GL27",
      participants: [
        { participantId: "jack", displayName: "Jack", email: "jack.mand@gl-synth.example" },
        { participantId: "bob", displayName: "Bob", email: "bob.mand@gl-synth.example" },
      ],
    });
    await seedSyntheticCompetition(env.DB, {
      ...base,
      competitionId: OTHER_COMP_ID,
      title: "Synthetic Mandatory Other",
      participants: [{ participantId: "jack", displayName: "Jack", email: "jack.mand@gl-synth.example" }],
    });
    jackToken = (await ensureSyntheticInvitation(env.DB, COMP_ID, "jack"))!;
    bobToken = (await ensureSyntheticInvitation(env.DB, COMP_ID, "bob"))!;
    otherCompToken = (await ensureSyntheticInvitation(env.DB, OTHER_COMP_ID, "jack"))!;
    await insertInvitation("inv-expired", COMP_ID, "jack", EXPIRED_TOKEN, "2026-11-30T00:00:00.000Z");
    await insertInvitation("inv-revoked", COMP_ID, "jack", REVOKED_TOKEN, "2026-12-06T05:00:00.000Z", "2026-11-29T00:00:00.000Z");
  });

  it.each(ROUTES)("rejects a tokenless write on %s with 401 INVITATION_REQUIRED and stores nothing", async (route) => {
    const res = await post(service, route, bodyFor(route, "jack", `tokenless-${route.length}`));
    expect(res.status).toBe(401);
    const text = await res.text();
    expect(JSON.parse(text).error).toBe("INVITATION_REQUIRED");
    expect(text).not.toContain("@");
    expect(await countVersions()).toBe(0);
    expect(await countAudit()).toBe(0);
  });

  it.each(ROUTES)("treats a blank invitation header on %s as missing", async (route) => {
    for (const blank of ["", "   "]) {
      const res = await post(service, route, bodyFor(route, "jack", "blank-header"), { "X-GL-Invitation": blank });
      expect(res.status).toBe(401);
      expect(((await res.json()) as { error: string }).error).toBe("INVITATION_REQUIRED");
    }
    expect(await countVersions()).toBe(0);
  });

  it("never falls back to name selection in any runtime", async () => {
    for (const environment of ["production", "staging", "local_dev", "local_test"]) {
      const deployed = environment === "production" || environment === "staging";
      const origin = deployed ? "https://molinagentlemen.us" : ORIGIN;
      for (const route of ROUTES) {
        const res = await post(service, route, bodyFor(route, "jack", `env-${environment}`), { Origin: origin }, environment, {
          ALLOWED_ORIGINS: origin,
        });
        expect(res.status, `${environment} ${route}`).toBe(401);
        expect(((await res.json()) as { error: string }).error).toBe("INVITATION_REQUIRED");
      }
    }
    expect(await countVersions()).toBe(0);
  });

  it("checks the token before the body, the deadline and idempotency", async () => {
    // Malformed body, wrong content type and oversize payloads give no oracle without a token.
    const garbage = await handleWorkerRequest(
      new Request(`https://api.molinagentlemen.us/api/competitions/${COMP_ID}/submissions`, {
        method: "POST",
        headers: { Origin: ORIGIN, "Content-Type": "text/plain" },
        body: "x".repeat(70 * 1024),
      }),
      { ...(env as unknown as { DB: D1Database }), ENVIRONMENT: "local_test", ALLOWED_ORIGINS: ORIGIN } as never,
      service,
    );
    expect(garbage.status).toBe(401);

    // A valid write, then the same idempotent request replayed without a token is refused, not replayed.
    const first = await post(service, "submissions", bodyFor("submissions", "jack", "replay-1"), { "X-GL-Invitation": jackToken });
    expect(first.status).toBe(201);
    const replayWithoutToken = await post(service, "submissions", bodyFor("submissions", "jack", "replay-1"));
    expect(replayWithoutToken.status).toBe(401);
    const replayWithToken = await post(service, "submissions", bodyFor("submissions", "jack", "replay-1"), { "X-GL-Invitation": jackToken });
    expect(replayWithToken.status).toBe(200);

    // After the cutoff a tokenless request still reports the missing link, and writes stay blocked.
    clock.setIsoUtc("2026-12-05T05:00:00.000Z");
    const late = await post(service, "predictions", bodyFor("predictions", "jack", "late-no-token"));
    expect(late.status).toBe(401);
    const lateWithToken = await post(service, "predictions", bodyFor("predictions", "jack", "late-token"), { "X-GL-Invitation": jackToken });
    expect(lateWithToken.status).toBe(409);
    expect(((await lateWithToken.json()) as { error: string }).error).toBe("DEADLINE_PASSED");
    expect(await countVersions()).toBe(1);
  });

  it("keeps the submissions pause ahead of every write, with or without a token", async () => {
    for (const route of ROUTES) {
      for (const headers of [{}, { "X-GL-Invitation": jackToken }]) {
        const res = await post(service, route, bodyFor(route, "jack", "paused-1"), headers, "local_test", {
          SUBMISSIONS_PAUSED: "true",
        });
        expect(res.status).toBe(503);
        expect(((await res.json()) as { error: string }).error).toBe("SUBMISSIONS_PAUSED");
      }
    }
    expect(await countVersions()).toBe(0);
  });

  it.each(ROUTES)("rejects another contestant's token on %s with 403 INVITATION_MISMATCH", async (route) => {
    const res = await post(service, route, bodyFor(route, "bob", "jack-token-as-bob"), { "X-GL-Invitation": jackToken });
    expect(res.status).toBe(403);
    const text = await res.text();
    expect(JSON.parse(text).error).toBe("INVITATION_MISMATCH");
    expect(text).not.toContain(jackToken);
    expect(await countVersions()).toBe(0);
  });

  it.each(ROUTES)("rejects a token for another competition on %s", async (route) => {
    const res = await post(service, route, bodyFor(route, "jack", "other-competition"), { "X-GL-Invitation": otherCompToken });
    expect(res.status).toBe(403);
    expect(((await res.json()) as { error: string }).error).toBe("INVITATION_MISMATCH");
    expect(await countVersions()).toBe(0);
  });

  it("rejects expired, revoked, unknown and malformed tokens without echoing them", async () => {
    const cases: Array<[string, number, string]> = [
      [EXPIRED_TOKEN, 401, "INVITATION_EXPIRED"],
      [REVOKED_TOKEN, 401, "INVITATION_INVALID"],
      [UNKNOWN_TOKEN, 401, "INVITATION_INVALID"],
      ["short", 401, "INVITATION_INVALID"],
      ["Z".repeat(43) + "!", 401, "INVITATION_INVALID"],
    ];
    for (const route of ROUTES) {
      for (const [token, status, code] of cases) {
        const res = await post(service, route, bodyFor(route, "jack", "bad-token"), { "X-GL-Invitation": token });
        expect(res.status, `${route} ${code}`).toBe(status);
        const text = await res.text();
        expect(JSON.parse(text).error).toBe(code);
        expect(text).not.toContain(token);
      }
    }
    expect(await countVersions()).toBe(0);
  });

  it("rejects a token whose invitation expires at the cutoff once the cutoff passes", async () => {
    await insertInvitation("inv-at-cutoff", COMP_ID, "bob", "K".repeat(20) + "i9_-".repeat(5) + "xyz", CUTOFF);
    clock.setIsoUtc(CUTOFF);
    const res = await post(service, "predictions", bodyFor("predictions", "bob", "at-cutoff"), {
      "X-GL-Invitation": "K".repeat(20) + "i9_-".repeat(5) + "xyz",
    });
    expect(res.status).toBe(401);
    expect(((await res.json()) as { error: string }).error).toBe("INVITATION_EXPIRED");
    expect(await countVersions()).toBe(0);
  });

  it("accepts a valid token, then a revision and a withdrawal, on a verifiable audit chain", async () => {
    const headers = { "X-GL-Invitation": jackToken };
    const first = await post(service, "predictions", bodyFor("predictions", "jack", "jack-v1"), headers);
    expect(first.status).toBe(201);

    clock.setIsoUtc("2026-12-01T18:00:05.000Z");
    const revised = await post(service, "predictions", {
      participantId: "jack",
      questionId: "sp500",
      answer: { kind: "number", value: 6500 },
      idempotencyKey: "jack-v2",
    }, headers);
    expect(revised.status).toBe(201);

    clock.setIsoUtc("2026-12-01T18:00:10.000Z");
    const batch = await post(service, "submissions", bodyFor("submissions", "jack", "jack-batch"), headers);
    expect(batch.status).toBe(201);

    clock.setIsoUtc("2026-12-01T18:00:15.000Z");
    const withdrawn = await post(service, "predictions/withdraw", bodyFor("predictions/withdraw", "jack", "jack-wd"), headers);
    expect(withdrawn.status).toBe(201);

    const versions = await env.DB.prepare(
      `SELECT participant_id, action_kind, identity_assurance FROM prediction_versions ORDER BY version_number`,
    ).all<{ participant_id: string; action_kind: string; identity_assurance: string }>();
    expect(versions.results.map((v) => v.participant_id)).toEqual(["jack", "jack", "jack", "jack"]);
    // The stored label predates mandatory links; a distinct value needs a schema migration (follow-up).
    expect(new Set(versions.results.map((v) => v.identity_assurance))).toEqual(new Set(["self_selected"]));
    const chain = await verifyCompetitionAuditChain(env.DB, COMP_ID);
    expect(chain.valid).toBe(true);
    const dump = JSON.stringify((await env.DB.prepare(`SELECT * FROM audit_events`).all()).results);
    expect(dump).not.toContain(jackToken);
    expect(dump).not.toContain(await digestInvitationToken(jackToken));
  });

  it("records each write against the invitation's own contestant", async () => {
    const jack = await post(service, "predictions", bodyFor("predictions", "jack", "jack-only"), { "X-GL-Invitation": jackToken });
    expect(jack.status).toBe(201);
    clock.setIsoUtc("2026-12-01T18:00:05.000Z");
    const bob = await post(service, "predictions", bodyFor("predictions", "bob", "bob-only"), { "X-GL-Invitation": bobToken });
    expect(bob.status).toBe(201);
    const rows = await env.DB.prepare(
      `SELECT participant_id, count(*) AS n FROM prediction_versions GROUP BY participant_id ORDER BY participant_id`,
    ).all<{ participant_id: string; n: number }>();
    expect(rows.results).toEqual([
      { participant_id: "bob", n: 1 },
      { participant_id: "jack", n: 1 },
    ]);
  });

  it("stops a replaced invitation and accepts its replacement", async () => {
    await insertInvitation("inv-old", COMP_ID, "bob", REPLACED_TOKEN, "2026-12-06T05:00:00.000Z");
    const ok = await post(service, "predictions", bodyFor("predictions", "bob", "old-link-ok"), { "X-GL-Invitation": REPLACED_TOKEN });
    expect(ok.status).toBe(201);

    // A reissue creates the replacement and revokes the old link in one step.
    await insertInvitation("inv-new", COMP_ID, "bob", REPLACEMENT_TOKEN, "2026-12-06T05:00:00.000Z");
    await env.DB.prepare(`UPDATE participant_invitations SET revoked_at = ? WHERE id = 'inv-old'`)
      .bind("2026-12-01T18:00:03.000Z")
      .run();

    clock.setIsoUtc("2026-12-01T18:00:05.000Z");
    const oldLink = await post(service, "predictions", bodyFor("predictions", "bob", "old-link-after"), { "X-GL-Invitation": REPLACED_TOKEN });
    expect(oldLink.status).toBe(401);
    expect(((await oldLink.json()) as { error: string }).error).toBe("INVITATION_INVALID");
    const newLink = await post(service, "predictions", bodyFor("predictions", "bob", "new-link"), { "X-GL-Invitation": REPLACEMENT_TOKEN });
    expect(newLink.status).toBe(201);
    expect(await countVersions()).toBe(2);
  });

  it("refuses a deactivated contestant even with a once-valid link", async () => {
    await env.DB.prepare(`UPDATE users SET is_active = 0 WHERE id = 'bob'`).run();
    const res = await post(service, "predictions", bodyFor("predictions", "bob", "inactive"), { "X-GL-Invitation": bobToken });
    expect(res.status).toBe(401);
    expect(await countVersions()).toBe(0);
  });

  it("still rejects unknown write routes and leaves public reads open", async () => {
    const unknown = await handleWorkerRequest(
      new Request(`https://api.molinagentlemen.us/api/competitions/${COMP_ID}/admin-repair`, {
        method: "POST",
        headers: { Origin: ORIGIN, "Content-Type": "application/json", "X-GL-Invitation": jackToken },
        body: "{}",
      }),
      { ...(env as unknown as { DB: D1Database }), ENVIRONMENT: "local_test", ALLOWED_ORIGINS: ORIGIN } as never,
      service,
    );
    expect(unknown.status).toBe(401);
    expect(((await unknown.json()) as { error: string }).error).toBe("UNAUTHENTICATED");

    const detail = await handleWorkerRequest(
      new Request(`https://api.molinagentlemen.us/api/competitions/${COMP_ID}`, { headers: { Origin: ORIGIN } }),
      { ...(env as unknown as { DB: D1Database }), ENVIRONMENT: "local_test", ALLOWED_ORIGINS: ORIGIN } as never,
      service,
    );
    expect(detail.status).toBe(200);
  });
});
