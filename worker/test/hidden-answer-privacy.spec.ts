/**
 * Issue #3: hidden answers stay private across the public API and operator tracking.
 *
 * Each scenario seeds the same synthetic roster and questions, submits a different
 * synthetic answer set through the real HTTP write path, and records every public
 * (unauthenticated or non-owner) response in each hidden lifecycle state. The two
 * recordings must be identical: status, headers and body. Operator participation
 * tracking must return only submission status and counts.
 *
 * All participants, addresses and answers are synthetic.
 */
import { applyD1Migrations, env, reset } from "cloudflare:test";
import { describe, expect, it } from "vitest";
import runbookRaw from "../../docs/operations-runbook.md?raw";
import {
  AuditedPredictionService,
  handleWorkerRequest,
  listMissingPredictionRecipients,
} from "../src/index.js";
import type { PredictionAnswer } from "../src/types.js";
import {
  ensureSyntheticInvitation, INVITATION_HEADER_NAME, type SeedQuestionInput, seedSyntheticCompetition,
} from "./helpers.js";

const COMP = "GL27"; // the runbook's monitoring query names GL27; this D1 is disposable and synthetic
const OPENS_AT = "2026-11-26T12:00:00.000Z";
const CUTOFF = "2026-12-05T04:59:00.000Z";
const REVEALS_AT = "2026-12-06T18:00:00.000Z";
const OPERATOR_AUTH = "O".repeat(43);

const PARTICIPANTS = [
  { participantId: "alpha", displayName: "Synthetic Alpha", email: "alpha.hidden@example.com", rosterRole: "admin" as const },
  { participantId: "bravo", displayName: "Synthetic Bravo", email: "bravo.hidden@example.com" },
  { participantId: "charlie", displayName: "Synthetic Charlie", email: "charlie.hidden@example.com" },
  { participantId: "delta", displayName: "Synthetic Delta", email: "delta.hidden@example.com" },
];

const QUESTIONS: SeedQuestionInput[] = [
  { questionId: "coin", prompt: "Synthetic coin toss", questionType: "exact",
    config: { choices: ["Synthetic Heads", "Synthetic Tails"], points: 1 }, sortOrder: 1 },
  { questionId: "final", prompt: "Synthetic final winner", questionType: "winner_runnerup",
    config: { choices: ["Synthetic Owls", "Synthetic Foxes", "Synthetic Wolves"], points: [5, 3] }, sortOrder: 2 },
  { questionId: "index", prompt: "Synthetic index close", questionType: "closest",
    config: { unit: "index", points: [5, 3, 1] }, sortOrder: 3 },
  { questionId: "opening", prompt: "Synthetic opening day", questionType: "closest",
    config: { unit: "date", points: [5, 3, 1] }, sortOrder: 4 },
  { questionId: "rank", prompt: "Synthetic ranking", questionType: "ranking",
    config: { items: ["R1", "R2", "R3", "R4"], points: [5, 3, 1] }, sortOrder: 5 },
];

type AnswerSet = Record<string, Record<string, PredictionAnswer>>;

/** Same participants and questions answered in both sets; only the values differ. */
const ANSWER_SETS: Record<"A" | "B", AnswerSet> = {
  A: {
    alpha: {
      coin: { kind: "text", value: "Synthetic Heads" },
      final: { kind: "text", value: "Synthetic Owls" },
      index: { kind: "number", value: 13579.25 },
      opening: { kind: "date", value: "2027-03-11" },
      rank: { kind: "ranking", order: ["R4", "R3", "R2", "R1"] },
    },
    bravo: {
      coin: { kind: "text", value: "Synthetic Tails" },
      index: { kind: "number", value: 24680.5 },
      opening: { kind: "date", value: "2027-03-12" },
    },
    charlie: {
      final: { kind: "text", value: "Synthetic Foxes" },
      index: { kind: "number", value: 97531.75 },
    },
  },
  B: {
    alpha: {
      coin: { kind: "text", value: "Synthetic Tails" },
      final: { kind: "text", value: "Synthetic Wolves" },
      index: { kind: "number", value: 86420.125 },
      opening: { kind: "date", value: "2027-04-21" },
      rank: { kind: "ranking", order: ["R2", "R4", "R1", "R3"] },
    },
    bravo: {
      coin: { kind: "text", value: "Synthetic Heads" },
      index: { kind: "number", value: 11223.375 },
      opening: { kind: "date", value: "2027-04-22" },
    },
    charlie: {
      final: { kind: "text", value: "Synthetic Owls" },
      index: { kind: "number", value: 44556.625 },
    },
  },
};

/** Values that appear nowhere in public configuration, so any occurrence is a leak. */
function hiddenMarkers(set: AnswerSet): string[] {
  const out: string[] = [];
  for (const answers of Object.values(set)) {
    for (const answer of Object.values(answers)) {
      if (answer.kind === "number") out.push(String(answer.value));
      if (answer.kind === "date") out.push(answer.value);
      if (answer.kind === "ranking") out.push(JSON.stringify(answer.order), answer.order.join(","));
    }
  }
  return out;
}

interface Captured {
  readonly label: string;
  readonly status: number;
  readonly headers: readonly (readonly [string, string])[];
  readonly body: string;
}

async function capture(label: string, response: Response): Promise<Captured> {
  return {
    label,
    status: response.status,
    headers: [...response.headers.entries()].sort(([a], [b]) => a.localeCompare(b)),
    body: await response.text(),
  };
}

function workerEnv(overrides: Record<string, string> = {}) {
  return {
    ...(env as unknown as { DB: D1Database }),
    ENVIRONMENT: "local_test",
    ALLOWED_ORIGINS: "https://molinagentlemen.us",
    ...overrides,
  };
}

function request(method: string, path: string, headers: Record<string, string> = {}, body?: unknown): Request {
  return new Request(`https://api.molinagentlemen.us${path}`, {
    method,
    headers: { ...(body !== undefined ? { "Content-Type": "application/json" } : {}), ...headers },
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
  });
}

/** Every route a member of the public, or a contestant acting on someone else's picks, can reach. */
async function publicMatrix(service: AuditedPredictionService, bravoToken: string): Promise<Captured[]> {
  const base = `/api/competitions/${COMP}`;
  const origin = { Origin: "https://molinagentlemen.us" };
  const probe = { kind: "text", value: "Synthetic Heads" };
  const cases: Array<[string, Request]> = [
    ["health", request("GET", "/health")],
    ["list", request("GET", "/api/competitions", origin)],
    ["detail", request("GET", base, origin)],
    ["predictions", request("GET", `${base}/predictions`, origin)],
    ["predictions?participantId", request("GET", `${base}/predictions?participantId=alpha`, origin)],
    ["results", request("GET", `${base}/results`, origin)],
    ["unknown subpath", request("GET", `${base}/predictions/alpha`, origin)],
    ["admin api", request("GET", `/api/admin/competitions/${COMP}/predictions`, origin)],
    ["preflight", request("OPTIONS", `${base}/submissions`, origin)],
    ["resolve without token", request("POST", "/api/invitations/resolve", origin)],
    ["resolve with unknown token", request("POST", "/api/invitations/resolve",
      { ...origin, [INVITATION_HEADER_NAME]: "A".repeat(43) })],
    ["write without token", request("POST", `${base}/predictions`, { ...origin, [INVITATION_HEADER_NAME]: "" },
      { participantId: "alpha", questionId: "coin", answer: probe, idempotencyKey: "probe-anon" })],
    ["write as another contestant", request("POST", `${base}/predictions`,
      { ...origin, [INVITATION_HEADER_NAME]: bravoToken },
      { participantId: "alpha", questionId: "coin", answer: probe, idempotencyKey: "probe-peer" })],
    ["batch as another contestant", request("POST", `${base}/submissions`,
      { ...origin, [INVITATION_HEADER_NAME]: bravoToken },
      { participantId: "alpha", idempotencyKey: "probe-peer-batch", submissions: [{ questionId: "coin", answer: probe }] })],
    ["withdraw as another contestant", request("POST", `${base}/predictions/withdraw`,
      { ...origin, [INVITATION_HEADER_NAME]: bravoToken },
      { participantId: "alpha", questionId: "coin", expectedVersion: 1, idempotencyKey: "probe-peer-withdraw" })],
    ["operator route without credentials", request("POST", "/api/operator/invitations", {},
      { action: "preview", competitionId: COMP, participantId: "alpha" })],
  ];
  const out: Captured[] = [];
  for (const [label, req] of cases) {
    out.push(await capture(label, await handleWorkerRequest(req, workerEnv(), service)));
  }
  return out;
}

/** Runs the operator's documented "Monitor submissions" query exactly as written in the runbook. */
async function runbookMonitoringRows(): Promise<Record<string, unknown>[]> {
  const section = runbookRaw.split("## Monitor submissions")[1]?.split("\n## ")[0] ?? "";
  const sql = /--command \\\s*\n\s*"([\s\S]*?)"\n/.exec(section)?.[1];
  if (!sql) throw new Error("The runbook's monitoring query was not found.");
  return (await env.DB.prepare(sql).all<Record<string, unknown>>()).results;
}

interface ScenarioResult {
  readonly states: Record<string, Captured[]>;
  readonly ownerResolve: string;
  readonly revealedPredictions: string;
  readonly missing: string;
  readonly monitoring: Record<string, unknown>[];
  readonly operatorPreview: Captured;
}

async function runScenario(set: AnswerSet): Promise<ScenarioResult> {
  await reset();
  await applyD1Migrations(env.DB, env.TEST_MIGRATIONS);
  let now = "2026-12-01T18:00:00.000Z";
  const service = new AuditedPredictionService({
    db: env.DB, environment: "local_test", clock: { nowIsoUtc: () => now }, rapidDuplicateWindowMs: 0,
  });
  await seedSyntheticCompetition(env.DB, {
    competitionId: COMP, year: 2027, title: "Synthetic hidden-answer equivalence", lifecycleState: "open",
    opensAt: OPENS_AT, exclusiveCutoffAt: CUTOFF, revealsAt: REVEALS_AT, createdAt: "2026-11-26T00:00:00.000Z",
    participants: PARTICIPANTS, questions: QUESTIONS,
  });
  const tokens: Record<string, string> = {};
  for (const { participantId } of PARTICIPANTS) {
    tokens[participantId] = (await ensureSyntheticInvitation(env.DB, COMP, participantId))!;
  }

  // Submit through the real participant write path, then withdraw one of charlie's picks.
  for (const [participantId, answers] of Object.entries(set)) {
    const res = await handleWorkerRequest(request("POST", `/api/competitions/${COMP}/submissions`,
      { [INVITATION_HEADER_NAME]: tokens[participantId]! },
      { participantId, idempotencyKey: `batch-${participantId}`,
        submissions: Object.entries(answers).map(([questionId, answer]) => ({ questionId, answer })) }),
    workerEnv(), service);
    expect(res.status, `${participantId} batch`).toBe(201);
  }
  const withdraw = await handleWorkerRequest(request("POST", `/api/competitions/${COMP}/predictions/withdraw`,
    { [INVITATION_HEADER_NAME]: tokens.charlie! },
    { participantId: "charlie", questionId: "index", expectedVersion: 1, idempotencyKey: "withdraw-charlie" }),
  workerEnv(), service);
  expect(withdraw.status).toBe(201);
  now = "2026-12-01T19:00:00.000Z";

  // Operator tracking and the operator preview, while submissions are open.
  const missing = JSON.stringify(await listMissingPredictionRecipients(env.DB, COMP));
  const monitoring = await runbookMonitoringRows();
  const operatorPreview = await capture("operator preview", await handleWorkerRequest(
    request("POST", "/api/operator/invitations", { Authorization: `Bearer ${OPERATOR_AUTH}` },
      { action: "preview", competitionId: COMP, participantId: "alpha" }),
    workerEnv({ ENVIRONMENT: "production", INVITATION_EMAIL_ENABLED: "true", INVITATION_OPERATOR_TOKEN: OPERATOR_AUTH }),
    service));

  const ownerResolve = await (await handleWorkerRequest(request("POST", "/api/invitations/resolve",
    { [INVITATION_HEADER_NAME]: tokens.alpha! }), workerEnv(), service)).text();

  const setState = (state: string) =>
    env.DB.prepare("UPDATE competitions SET lifecycle_state = ? WHERE id = ?").bind(state, COMP).run();
  const states: Record<string, Captured[]> = {};
  states["open, before the cutoff"] = await publicMatrix(service, tokens.bravo!);
  now = "2026-12-05T06:00:00.000Z";
  states["open, after the cutoff"] = await publicMatrix(service, tokens.bravo!);
  await setState("locked");
  states["locked"] = await publicMatrix(service, tokens.bravo!);
  await setState("revealed");
  now = "2026-12-06T17:59:59.999Z";
  states["revealed, before reveals_at"] = await publicMatrix(service, tokens.bravo!);

  // Control: after the reveal the same request does expose the answers, so the matrix can see a leak.
  now = REVEALS_AT;
  const revealedPredictions = await (await handleWorkerRequest(
    request("GET", `/api/competitions/${COMP}/predictions`), workerEnv(), service)).text();

  return { states, ownerResolve, revealedPredictions, missing, monitoring, operatorPreview };
}

describe("Issue #3: hidden answers do not change public or operator output", () => {
  it("returns identical public responses for two different hidden answer sets in every hidden state", async () => {
    const a = await runScenario(ANSWER_SETS.A);
    const b = await runScenario(ANSWER_SETS.B);

    // The two sets really differ where they are allowed to: the owner and, after reveal, the public.
    expect(a.ownerResolve).not.toBe(b.ownerResolve);
    expect(a.ownerResolve).toContain("13579.25");
    expect(a.revealedPredictions).not.toBe(b.revealedPredictions);
    expect(a.revealedPredictions).toContain("13579.25");

    expect(Object.keys(a.states)).toHaveLength(4);
    for (const [state, captured] of Object.entries(a.states)) {
      expect(captured, state).toEqual(b.states[state]);
      const predictions = captured.find((c) => c.label === "predictions")!;
      expect(predictions.status, state).toBe(403);
      expect(JSON.parse(predictions.body), state).toMatchObject({ error: "PREDICTIONS_HIDDEN" });
    }
    for (const [name, set, result] of [["A", ANSWER_SETS.A, a], ["B", ANSWER_SETS.B, b]] as const) {
      const everything = JSON.stringify(result.states);
      for (const marker of hiddenMarkers(set)) expect(everything, `${name}: ${marker}`).not.toContain(marker);
    }
  });

  it("operator participation tracking returns submission status and counts only", async () => {
    const a = await runScenario(ANSWER_SETS.A);
    const b = await runScenario(ANSWER_SETS.B);

    // listMissingPredictionRecipients: who still owes which question, and counts.
    expect(a.missing).toBe(b.missing);
    const summaries = JSON.parse(a.missing) as Array<Record<string, unknown>>;
    for (const summary of summaries) {
      expect(Object.keys(summary).sort()).toEqual(
        ["competitionId", "missingQuestionIds", "recipient", "submittedQuestionCount", "totalQuestionCount"]);
      expect(Object.keys(summary.recipient as object).sort()).toEqual(["displayName", "email", "participantId", "userId"]);
    }
    const counts = Object.fromEntries(summaries.map((s) => [
      (s.recipient as { participantId: string }).participantId, [s.submittedQuestionCount, s.totalQuestionCount]]));
    expect(counts).toEqual({ alpha: [5, 5], bravo: [3, 5], charlie: [1, 5], delta: [0, 5] });
    expect(summaries.find((s) => (s.recipient as { participantId: string }).participantId === "charlie")!
      .missingQuestionIds).toEqual(["coin", "index", "opening", "rank"]);

    // The runbook's "Monitor submissions" query: participant and count columns only, withdrawals excluded.
    expect(a.monitoring).toEqual(b.monitoring);
    for (const row of a.monitoring) expect(Object.keys(row).sort()).toEqual(["answered", "participant_id"]);
    expect(Object.fromEntries(a.monitoring.map((r) => [r.participant_id, r.answered])))
      .toEqual({ alpha: 5, bravo: 3, charlie: 1 });

    // The operator invitation preview carries no prediction data either.
    expect(a.operatorPreview.status).toBe(200);
    expect(a.operatorPreview).toEqual(b.operatorPreview);

    for (const [name, set, result] of [["A", ANSWER_SETS.A, a], ["B", ANSWER_SETS.B, b]] as const) {
      const operatorOutput = JSON.stringify([result.missing, result.monitoring, result.operatorPreview]);
      for (const marker of hiddenMarkers(set)) expect(operatorOutput, `${name}: ${marker}`).not.toContain(marker);
      for (const answers of Object.values(set)) {
        for (const answer of Object.values(answers)) {
          if (answer.kind === "text") expect(operatorOutput, `${name}: ${answer.value}`).not.toContain(answer.value);
        }
      }
    }
  });
});
