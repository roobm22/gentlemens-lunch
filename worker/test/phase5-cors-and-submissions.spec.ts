import { applyD1Migrations, env, reset } from "cloudflare:test";
import { beforeEach, describe, expect, it } from "vitest";
import gl27SeasonRaw from "../../seasons/GL27/season.json";
import {
  AuditedPredictionService,
  type Clock,
  handleWorkerRequest,
  verifyCompetitionAuditChain,
} from "../src/index.js";
import type { QuestionType } from "../src/types.js";
import { seedSyntheticCompetition, type SeedQuestionInput, withSyntheticInvitation } from "./helpers.js";

class ManualClock implements Clock {
  public constructor(private currentIso: string) {}
  public nowIsoUtc(): string {
    return this.currentIso;
  }
  public setIsoUtc(nextIso: string): void {
    this.currentIso = nextIso;
  }
}

const COMP_ID = "SYNTH-GL27-FULL";
const OPENS_AT = "2026-11-26T12:00:00.000Z";
const EXCLUSIVE_CUTOFF_AT = "2026-12-05T04:59:00.000Z";
const REVEALS_AT = "2026-12-05T18:00:00.000Z";

const SYNTH_NINE = [
  { participantId: "robert", displayName: "Robert", email: "robert.p5@gl-synth.example", rosterRole: "admin" as const },
  { participantId: "jack", displayName: "Jack", email: "jack.p5@gl-synth.example", rosterRole: "admin" as const },
  { participantId: "carlos", displayName: "Carlos", email: "carlos.p5@gl-synth.example" },
  { participantId: "bob", displayName: "Bob", email: "bob.p5@gl-synth.example" },
  { participantId: "pablo", displayName: "Pablo", email: "pablo.p5@gl-synth.example" },
  { participantId: "max", displayName: "Max", email: "max.p5@gl-synth.example" },
  { participantId: "tony", displayName: "Tony", email: "tony.p5@gl-synth.example" },
  { participantId: "jose", displayName: "Jose", email: "jose.p5@gl-synth.example" },
  { participantId: "mike", displayName: "Mike", email: "mike.p5@gl-synth.example" },
];

function buildGl27Questions(): SeedQuestionInput[] {
  return gl27SeasonRaw.categories.map((cat, idx) => {
    const config: Record<string, unknown> = {
      name: cat.name,
      group: cat.group,
      points: cat.points,
      settles: cat.settles,
      date: cat.date,
    };
    if ("choices" in cat && Array.isArray(cat.choices)) config.choices = cat.choices;
    if ("unit" in cat && cat.unit) config.unit = cat.unit;
    if ("items" in cat && Array.isArray(cat.items)) config.items = cat.items;
    if ("reference" in cat && cat.reference !== undefined) config.reference = cat.reference;
    if ("reference_text" in cat && cat.reference_text) config.referenceText = cat.reference_text;
    if ("live" in cat && cat.live) config.live = cat.live;
    return {
      questionId: cat.id,
      prompt: cat.question,
      questionType: cat.type as QuestionType,
      config,
      sortOrder: idx + 1,
    };
  });
}

async function callWithOrigin(
  method: string,
  path: string,
  service: AuditedPredictionService,
  origin?: string,
  body?: unknown,
  extraHeaders?: Record<string, string>,
): Promise<Response> {
  const headers: Record<string, string> = {
    ...(origin !== undefined ? { Origin: origin } : {}),
    ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
    ...(await withSyntheticInvitation(env.DB, method, path, body, extraHeaders)),
  };
  return handleWorkerRequest(
    new Request(`https://api.molinagentlemen.us${path}`, {
      method,
      headers,
      ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
    }),
    {
      ...(env as unknown as { DB: D1Database }),
      ENVIRONMENT: "local_test",
      ALLOWED_ORIGINS: "https://molinagentlemen.us,http://127.0.0.1:8000",
    },
    service,
  );
}

describe("Phase 5 CORS, Origin Protection & Full 23-Question GL27 Submissions", () => {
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
    await seedSyntheticCompetition(env.DB, {
      competitionId: COMP_ID,
      year: 2027,
      title: "Synthetic Full GL27",
      lifecycleState: "open",
      opensAt: OPENS_AT,
      exclusiveCutoffAt: EXCLUSIVE_CUTOFF_AT,
      revealsAt: REVEALS_AT,
      settlementDate: "2027-12-23",
      createdAt: "2026-11-26T00:00:00.000Z",
      participants: SYNTH_NINE,
      questions: buildGl27Questions(),
    });
  });

  it("enforces strict allowlisted CORS preflight and rejects cross-origin writes from disallowed origins", async () => {
    const allowedPreflight = await callWithOrigin(
      "OPTIONS",
      `/api/competitions/${COMP_ID}/submissions`,
      service,
      "https://molinagentlemen.us",
    );
    expect(allowedPreflight.status).toBe(204);
    expect(allowedPreflight.headers.get("Access-Control-Allow-Origin")).toBe("https://molinagentlemen.us");
    expect(allowedPreflight.headers.get("Vary")).toBe("Origin");
    expect(allowedPreflight.headers.get("Access-Control-Allow-Headers")).toContain("Idempotency-Key");

    const evilPreflight = await callWithOrigin(
      "OPTIONS",
      `/api/competitions/${COMP_ID}/submissions`,
      service,
      "https://evil.example",
    );
    expect(evilPreflight.status).toBe(403);
    expect(evilPreflight.headers.get("Access-Control-Allow-Origin")).toBeNull();
    expect(await evilPreflight.json()).toMatchObject({ error: "FORBIDDEN_ORIGIN" });

    const nullPreflight = await callWithOrigin(
      "OPTIONS",
      `/api/competitions/${COMP_ID}/submissions`,
      service,
      "null",
    );
    expect(nullPreflight.status).toBe(403);

    const evilGet = await callWithOrigin("GET", `/api/competitions/${COMP_ID}`, service, "https://evil.example");
    expect(evilGet.status).toBe(200);
    expect(evilGet.headers.get("Access-Control-Allow-Origin")).toBeNull();
    expect(evilGet.headers.get("Vary")).toBe("Origin");

    const evilPost = await callWithOrigin(
      "POST",
      `/api/competitions/${COMP_ID}/predictions`,
      service,
      "https://evil.example",
      {
        participantId: "mike",
        questionId: "sp500",
        answer: { kind: "number", value: 7300 },
        idempotencyKey: "evil-origin-write",
      },
    );
    expect(evilPost.status).toBe(403);
    expect(await evilPost.json()).toMatchObject({ error: "FORBIDDEN_ORIGIN" });

    const count = await env.DB
      .prepare(`SELECT COUNT(*) AS c FROM prediction_versions WHERE competition_id = ?`)
      .bind(COMP_ID)
      .first<{ c: number }>();
    expect(count?.c).toBe(0);
  });

  it("supports all 23 GL27 prediction types, atomic full-sheet submission, unrelated preservation on revision, duplicate guards, and cutoff enforcement", async () => {
    const fullSheet = [
      { questionId: "cfp", answer: { kind: "text", value: "Ohio State" } },
      { questionId: "super_bowl", answer: { kind: "text", value: "Buffalo Bills" } },
      { questionId: "sb_coin_flip", answer: { kind: "text", value: "Heads" } },
      { questionId: "march_madness", answer: { kind: "text", value: "Duke" } },
      { questionId: "masters", answer: { kind: "text", value: "Scottie Scheffler" } },
      { questionId: "ucl", answer: { kind: "text", value: "Real Madrid" } },
      { questionId: "stanley_cup", answer: { kind: "text", value: "Colorado Avalanche" } },
      { questionId: "nba", answer: { kind: "text", value: "Oklahoma City Thunder" } },
      { questionId: "wimbledon", answer: { kind: "text", value: "Carlos Alcaraz" } },
      { questionId: "ryder_cup", answer: { kind: "text", value: "Europe" } },
      { questionId: "world_series", answer: { kind: "text", value: "Los Angeles Dodgers" } },
      { questionId: "sp500", answer: { kind: "number", value: 7450 } },
      { questionId: "gold", answer: { kind: "number", value: 3750 } },
      { questionId: "oil", answer: { kind: "number", value: 79.5 } },
      { questionId: "bitcoin", answer: { kind: "number", value: 95000 } },
      { questionId: "aapl", answer: { kind: "number", value: 365.25 } },
      { questionId: "spcx", answer: { kind: "number", value: 145 } },
      { questionId: "ant", answer: { kind: "number", value: 120.5 } },
      { questionId: "nvda", answer: { kind: "number", value: 165 } },
      {
        questionId: "mag7",
        answer: { kind: "ranking", order: ["AAPL", "NVDA", "MSFT", "GOOG", "AMZN", "TSLA", "META"] },
      },
      { questionId: "fed_rate", answer: { kind: "number", value: 3.75 } },
      { questionId: "mlb_opening", answer: { kind: "date", value: "2027-03-25" } },
      { questionId: "scotus", answer: { kind: "text", value: "No" } },
    ];
    expect(fullSheet).toHaveLength(23);

    const submitRes = await callWithOrigin(
      "POST",
      `/api/competitions/${COMP_ID}/submissions`,
      service,
      "https://molinagentlemen.us",
      {
        participantId: "mike",
        idempotencyKey: "mike-gl27-sheet-1",
        submissions: fullSheet,
      },
      { "Idempotency-Key": "mike-gl27-sheet-1" },
    );
    expect(submitRes.status).toBe(201);
    expect(submitRes.headers.get("Access-Control-Allow-Origin")).toBe("https://molinagentlemen.us");
    const submitJson = (await submitRes.json()) as { status: string; confirmations: unknown[] };
    expect(submitJson.status).toBe("committed");
    expect(submitJson.confirmations).toHaveLength(23);

    // Retry with identical key -> 200 replayed
    const retryRes = await callWithOrigin(
      "POST",
      `/api/competitions/${COMP_ID}/submissions`,
      service,
      "https://molinagentlemen.us",
      {
        participantId: "mike",
        idempotencyKey: "mike-gl27-sheet-1",
        submissions: fullSheet,
      },
    );
    expect(retryRes.status).toBe(200);
    expect(await retryRes.json()).toMatchObject({ status: "replayed" });

    // Rapid duplicate within 3s with new key -> 429
    clock.setIsoUtc("2026-12-01T18:00:01.000Z");
    const rapidRes = await callWithOrigin(
      "POST",
      `/api/competitions/${COMP_ID}/predictions`,
      service,
      "https://molinagentlemen.us",
      {
        participantId: "mike",
        questionId: "sp500",
        answer: { kind: "number", value: 7500 },
        idempotencyKey: "mike-rapid-double-click",
      },
    );
    expect(rapidRes.status).toBe(429);
    expect(await rapidRes.json()).toMatchObject({ error: "RAPID_DUPLICATE_SUBMISSION" });

    // Intentional single-question revision after cooldown preserves all other 22 picks
    clock.setIsoUtc("2026-12-01T18:01:00.000Z");
    const reviseRes = await callWithOrigin(
      "POST",
      `/api/competitions/${COMP_ID}/predictions`,
      service,
      "https://molinagentlemen.us",
      {
        participantId: "mike",
        questionId: "sp500",
        answer: { kind: "number", value: 7525 },
        idempotencyKey: "mike-revise-sp500-v2",
      },
    );
    expect(reviseRes.status).toBe(201);

    // Pre-reveal GET /predictions returns 403 even with ?participantId=mike
    const preReveal = await callWithOrigin(
      "GET",
      `/api/competitions/${COMP_ID}/predictions?participantId=mike`,
      service,
      "https://molinagentlemen.us",
    );
    expect(preReveal.status).toBe(403);
    expect(await preReveal.json()).toMatchObject({ error: "PREDICTIONS_HIDDEN" });

    // Cutoff enforcement: at exclusive cutoff instant -> 409 DEADLINE_PASSED
    clock.setIsoUtc(EXCLUSIVE_CUTOFF_AT);
    const lateRes = await callWithOrigin(
      "POST",
      `/api/competitions/${COMP_ID}/predictions`,
      service,
      "https://molinagentlemen.us",
      {
        participantId: "mike",
        questionId: "gold",
        answer: { kind: "number", value: 3800 },
        idempotencyKey: "mike-late-attempt",
      },
    );
    expect(lateRes.status).toBe(409);
    expect(await lateRes.json()).toMatchObject({ error: "DEADLINE_PASSED" });

    // After reveal -> all 23 effective answers preserved, sp500 has revised value 7525
    await env.DB.prepare(`UPDATE competitions SET lifecycle_state = 'revealed' WHERE id = ?`)
      .bind(COMP_ID)
      .run();
    clock.setIsoUtc(REVEALS_AT);
    const revealedRes = await callWithOrigin(
      "GET",
      `/api/competitions/${COMP_ID}/predictions?participantId=mike`,
      service,
      "https://molinagentlemen.us",
    );
    expect(revealedRes.status).toBe(200);
    const revealedJson = (await revealedRes.json()) as {
      predictions: Array<{ questionId: string; answer: { kind: string; value?: unknown } }>;
    };
    expect(revealedJson.predictions).toHaveLength(23);
    const sp500 = revealedJson.predictions.find((p) => p.questionId === "sp500");
    expect(sp500?.answer).toEqual({ kind: "number", value: 7525 });
    const mlb = revealedJson.predictions.find((p) => p.questionId === "mlb_opening");
    expect(mlb?.answer).toEqual({ kind: "date", value: "2027-03-25" });

    const chain = await verifyCompetitionAuditChain(env.DB, COMP_ID);
    expect(chain.valid).toBe(true);
    expect(chain.eventCount).toBe(24);
  });

  it("allows explicit RFC-1918 LAN origins only in local_dev/local_test and strips them in staging/production", async () => {
    const lanOrigin = "http://192.168.1.42:8000";

    const localAllowed = await handleWorkerRequest(
      new Request(`https://api.molinagentlemen.us/api/competitions/${COMP_ID}`, {
        method: "OPTIONS",
        headers: { Origin: lanOrigin },
      }),
      {
        ...(env as unknown as { DB: D1Database }),
        ENVIRONMENT: "local_dev",
        ALLOWED_ORIGINS: `http://127.0.0.1:8000,${lanOrigin},*`,
      },
      service,
    );
    expect(localAllowed.status).toBe(204);
    expect(localAllowed.headers.get("Access-Control-Allow-Origin")).toBe(lanOrigin);

    const unlistedLan = await handleWorkerRequest(
      new Request(`https://api.molinagentlemen.us/api/competitions/${COMP_ID}`, {
        method: "OPTIONS",
        headers: { Origin: "http://192.168.1.99:8000" },
      }),
      {
        ...(env as unknown as { DB: D1Database }),
        ENVIRONMENT: "local_dev",
        ALLOWED_ORIGINS: `http://127.0.0.1:8000,${lanOrigin},*`,
      },
      service,
    );
    expect(unlistedLan.status).toBe(403);
    expect(unlistedLan.headers.get("Access-Control-Allow-Origin")).toBeNull();

    const prodStripped = await handleWorkerRequest(
      new Request(`https://api.molinagentlemen.us/api/competitions/${COMP_ID}`, {
        method: "OPTIONS",
        headers: { Origin: lanOrigin },
      }),
      {
        ...(env as unknown as { DB: D1Database }),
        ENVIRONMENT: "production",
        ALLOWED_ORIGINS: `https://molinagentlemen.us,${lanOrigin},http://127.0.0.1:8000`,
      },
      service,
    );
    expect(prodStripped.status).toBe(403);
    expect(prodStripped.headers.get("Access-Control-Allow-Origin")).toBeNull();

    const stagingStripped = await handleWorkerRequest(
      new Request(`https://api.molinagentlemen.us/api/competitions/${COMP_ID}`, {
        method: "OPTIONS",
        headers: { Origin: lanOrigin },
      }),
      {
        ...(env as unknown as { DB: D1Database }),
        ENVIRONMENT: "staging",
        ALLOWED_ORIGINS: `https://molinagentlemen.us,${lanOrigin}`,
      },
      service,
    );
    expect(stagingStripped.status).toBe(403);
    expect(stagingStripped.headers.get("Access-Control-Allow-Origin")).toBeNull();
  });
});

describe("GL-16 HTTPS-only deployed API", () => {
  const deployedEnv = (name: string) => ({
    ...(env as unknown as { DB: D1Database }),
    ENVIRONMENT: name,
    ALLOWED_ORIGINS: "https://molinagentlemen.us",
  });

  it("redirects plain-HTTP reads and refuses plain-HTTP writes in production and staging", async () => {
    for (const name of ["production", "staging"]) {
      const health = await handleWorkerRequest(
        new Request("http://api.molinagentlemen.us/health?x=1"),
        deployedEnv(name) as never,
      );
      expect(health.status).toBe(308);
      expect(health.headers.get("Location")).toBe("https://api.molinagentlemen.us/health?x=1");

      const head = await handleWorkerRequest(
        new Request("http://api.molinagentlemen.us/api/competitions", { method: "HEAD" }),
        deployedEnv(name) as never,
      );
      expect(head.status).toBe(308);

      const write = await handleWorkerRequest(
        new Request("http://api.molinagentlemen.us/api/competitions/GL27/submissions", {
          method: "POST",
          headers: { "Content-Type": "application/json", Origin: "https://molinagentlemen.us" },
          body: JSON.stringify({ participantId: "jack", submissions: [] }),
        }),
        deployedEnv(name) as never,
      );
      expect(write.status).toBe(403);
      expect(((await write.json()) as { error: string }).error).toBe("HTTPS_REQUIRED");
    }
  });

  it("serves HTTPS normally in production and leaves local HTTP development unchanged", async () => {
    const secure = await handleWorkerRequest(
      new Request("https://api.molinagentlemen.us/health"),
      deployedEnv("production") as never,
    );
    expect(secure.status).toBe(200);
    const local = await handleWorkerRequest(
      new Request("http://127.0.0.1:8787/health"),
      deployedEnv("local_dev") as never,
    );
    expect(local.status).toBe(200);
  });
});

describe("GL-08 server-side submission stop", () => {
  it("pauses every write, reports the pause and leaves reads available", async () => {
    const clock = new ManualClock("2026-12-01T12:00:00.000Z");
    const service = new AuditedPredictionService({ db: env.DB, environment: "local_test", clock });
    await reset();
    await applyD1Migrations(env.DB, env.TEST_MIGRATIONS);
    await seedSyntheticCompetition(env.DB, {
      competitionId: "SYNTH-PAUSE",
      year: 2027,
      title: "Synthetic pause",
      lifecycleState: "open",
      settlementDate: "2027-12-23",
      createdAt: "2026-11-26T00:00:00.000Z",
      opensAt: OPENS_AT,
      exclusiveCutoffAt: EXCLUSIVE_CUTOFF_AT,
      revealsAt: REVEALS_AT,
      participants: SYNTH_NINE.slice(0, 2),
      questions: buildGl27Questions().slice(0, 2),
    });
    const paused = { ...(env as unknown as { DB: D1Database }), ENVIRONMENT: "local_test", SUBMISSIONS_PAUSED: "true" };
    const origin = { Origin: "http://127.0.0.1:8000" };

    const health = await handleWorkerRequest(new Request("http://127.0.0.1:8787/health"), paused as never, service);
    expect(((await health.json()) as { publicSubmissionsEnabled: boolean }).publicSubmissionsEnabled).toBe(false);

    const detail = await handleWorkerRequest(
      new Request("http://127.0.0.1:8787/api/competitions/SYNTH-PAUSE", { headers: origin }), paused as never, service);
    const body = (await detail.json()) as {
      competition: { acceptingSubmissions: boolean; submissionsPaused?: boolean };
      questions: Array<{ acceptingSubmissions: boolean }>;
    };
    expect(body.competition.submissionsPaused).toBe(true);
    expect(body.competition.acceptingSubmissions).toBe(false);
    expect(body.questions.every((q) => !q.acceptingSubmissions)).toBe(true);

    for (const route of ["submissions", "predictions", "predictions/withdraw"]) {
      const write = await handleWorkerRequest(
        new Request(`http://127.0.0.1:8787/api/competitions/SYNTH-PAUSE/${route}`, {
          method: "POST",
          headers: { ...origin, "Content-Type": "application/json", "Idempotency-Key": `pause-${route}-0001` },
          body: JSON.stringify({ participantId: "robert", questionId: "cfp", answer: { kind: "text", value: "X" },
            submissions: [{ questionId: "cfp", answer: { kind: "text", value: "X" } }] }),
        }),
        paused as never,
        service,
      );
      expect(write.status).toBe(503);
      expect(((await write.json()) as { error: string }).error).toBe("SUBMISSIONS_PAUSED");
    }
    const resolve = await handleWorkerRequest(
      new Request("http://127.0.0.1:8787/api/invitations/resolve", {
        method: "POST", headers: { ...origin, "X-GL-Invitation": "x".repeat(43) } }),
      paused as never, service);
    expect(resolve.status).toBe(503);
    const list = await handleWorkerRequest(
      new Request("http://127.0.0.1:8787/api/competitions", { headers: origin }), paused as never, service);
    const listed = (await list.json()) as { competitions: Array<{ acceptingSubmissions: boolean }> };
    expect(listed.competitions.every((c) => !c.acceptingSubmissions)).toBe(true);

    const rows = await env.DB.prepare(
      "SELECT count(*) AS n FROM prediction_versions WHERE competition_id = 'SYNTH-PAUSE'").first<{ n: number }>();
    expect(rows?.n).toBe(0);

    const live = { ...paused, SUBMISSIONS_PAUSED: "false" };
    const open = await handleWorkerRequest(
      new Request("http://127.0.0.1:8787/api/competitions/SYNTH-PAUSE", { headers: origin }), live as never, service);
    const openBody = (await open.json()) as { competition: { acceptingSubmissions: boolean; submissionsPaused?: boolean } };
    expect(openBody.competition.submissionsPaused).toBeUndefined();
    expect(openBody.competition.acceptingSubmissions).toBe(true);
  });
});
