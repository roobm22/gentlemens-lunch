import { applyD1Migrations, env, reset } from "cloudflare:test";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuditedPredictionService, handleWorkerRequest } from "../src/index.js";
import { digestInvitationToken } from "../src/invitations.js";
import { seedSyntheticCompetition } from "./helpers.js";

// GL-12: an explicitly authorized reissue replaces a lost or disclosed invitation.
const ROUTE = "https://api.molinagentlemen.us/api/operator/invitations";
const ID = "SYNTH-REISSUE-GL27";
const CUTOFF = "2026-12-05T05:00:00.000Z";
const AUTH = "A".repeat(43);
const RECIPIENT = "contestant@example.com";
const OTHER = "neighbour@example.com";
const REASON = "Contestant reported the original link was forwarded";
let time: string;
let service: AuditedPredictionService;
let receipts: number;
const tokens: string[] = [];
const keys: string[] = [];
const errorBodies: string[] = [];

const production = () => ({
  DB: env.DB,
  ENVIRONMENT: "production",
  INVITATION_EMAIL_ENABLED: "true",
  INVITATION_OPERATOR_TOKEN: AUTH,
  INVITATION_TOKEN_SECRET: "B".repeat(43),
  RESEND_API_KEY: "re_test_fake_key_for_mocks",
});

async function call(action: string, data: Record<string, unknown> = {}) {
  const response = await handleWorkerRequest(new Request(ROUTE, {
    method: "POST",
    headers: { Authorization: `Bearer ${AUTH}`, "Content-Type": "application/json" },
    body: JSON.stringify({ action, competitionId: ID, participantId: "contestant", ...data }),
  }), production(), service);
  const body = await response.text();
  if (response.status >= 400) errorBodies.push(body);
  return { status: response.status, body: JSON.parse(body) as Record<string, any> };
}

const resolve = (token: string) => handleWorkerRequest(new Request("https://api.molinagentlemen.us/api/invitations/resolve", {
  method: "POST", headers: { "X-GL-Invitation": token },
}), production(), service);

const accept = vi.fn(async (_url: string, init: RequestInit) => {
  keys.push(new Headers(init.headers).get("Idempotency-Key") ?? "");
  tokens.push(JSON.parse(String(init.body)).text.match(/#invite\/[^/]+\/([\w-]{43})/)[1]);
  receipts += 1;
  return Response.json({ id: `246237db-117d-4629-a87e-e45cacf9${String(1000 + receipts)}` });
});

async function preview() {
  const { body } = await call("preview");
  return body as { cutoff: string; approvedPreview: string; currentInvitationId: string | null;
    reissue: { replaces: string; approvedReissue: string } | null };
}

async function sendFirst() {
  const { cutoff, approvedPreview } = await preview();
  const sent = await call("send", { expectedCutoff: cutoff, approvedPreview });
  expect(sent.status).toBe(200);
  return (await preview()).currentInvitationId!;
}

async function reissueArgs() {
  const { cutoff, reissue } = await preview();
  return { expectedCutoff: cutoff, approvedPreview: reissue!.approvedReissue,
    replacesInvitationId: reissue!.replaces, reason: REASON };
}

// A transient failure that the sender does not retry internally (Retry-After beyond its limit).
const busy = () => vi.fn<typeof fetch>(async () => new Response(null, { status: 429, headers: { "Retry-After": "5" } }));

const write = (token: string | null, key: string, answer: string) =>
  handleWorkerRequest(new Request(`https://api.molinagentlemen.us/api/competitions/${ID}/predictions`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(token ? { "X-GL-Invitation": token } : {}) },
    body: JSON.stringify({ participantId: "contestant", questionId: "q1", answer: { kind: "text", value: answer },
      idempotencyKey: key }),
  }), production(), service);

const count = (table: string) => env.DB.prepare(`SELECT count(*) AS total FROM ${table}`).first<number>("total");

beforeEach(async () => {
  await reset();
  await applyD1Migrations(env.DB, env.TEST_MIGRATIONS);
  time = "2026-12-01T15:00:00.000Z";
  receipts = 0;
  tokens.length = 0;
  keys.length = 0;
  errorBodies.length = 0;
  accept.mockClear();
  service = new AuditedPredictionService({
    db: env.DB, environment: "production", clock: { nowIsoUtc: () => time },
  });
  await seedSyntheticCompetition(env.DB, {
    competitionId: ID, year: 2027, title: "Synthetic reissue test", lifecycleState: "open",
    opensAt: "2026-11-27T15:00:00.000Z", createdAt: "2026-11-27T15:00:00.000Z",
    exclusiveCutoffAt: CUTOFF,
    questions: [{ questionId: "q1", prompt: "Synthetic question", questionType: "exact",
      config: { choices: ["Yes", "No"] }, sortOrder: 1 }],
    participants: [
      { participantId: "contestant", displayName: "Test Guest", email: RECIPIENT },
      { participantId: "neighbour", displayName: "Other Guest", email: OTHER },
    ],
  });
  vi.stubGlobal("fetch", accept);
});

afterEach(() => {
  for (const body of errorBodies) {
    expect(body).not.toContain(RECIPIENT);
    expect(body).not.toContain("example.com");
  }
  vi.unstubAllGlobals();
});

describe("authorized invitation reissue", () => {
  it("replaces the current invitation, keeps history, and accepts only the new link", async () => {
    const firstId = await sendFirst();
    expect((await resolve(tokens[0]!)).status).toBe(200);

    const args = await reissueArgs();
    expect(args.replacesInvitationId).toBe(firstId);
    const reissued = await call("reissue", args);
    expect(reissued.status).toBe(200);
    const { id, invitationId, status } = reissued.body;
    expect(status).toBe("accepted");
    expect(invitationId).toMatch(/^mail-[a-f0-9-]{36}$/);
    expect(invitationId).not.toBe(firstId);
    expect(keys).toEqual([`invitation/${firstId}`, `invitation/${invitationId}`]);
    expect(tokens[1]).not.toBe(tokens[0]);

    expect((await resolve(tokens[0]!)).status).toBe(401);
    const fresh = await resolve(tokens[1]!);
    expect(fresh.status).toBe(200);
    expect((await fresh.json<{ invitation: Record<string, string> }>()).invitation)
      .toMatchObject({ competitionId: ID, participantId: "contestant", expiresAt: CUTOFF });

    const invitations = (await env.DB.prepare(
      "SELECT id, participant_id, token_digest, revoked_at FROM participant_invitations ORDER BY created_at, id",
    ).all<{ id: string; participant_id: string; token_digest: string; revoked_at: string | null }>()).results;
    expect(invitations).toHaveLength(2);
    const byId = new Map(invitations.map((row) => [row.id, row]));
    expect(byId.get(firstId)).toMatchObject({ participant_id: "contestant", revoked_at: time,
      token_digest: await digestInvitationToken(tokens[0]!) });
    expect(byId.get(invitationId)).toMatchObject({ participant_id: "contestant", revoked_at: null,
      token_digest: await digestInvitationToken(tokens[1]!) });
    expect(await count("invitation_deliveries")).toBe(1);
    const ledger = await env.DB.prepare("SELECT * FROM invitation_reissues").all();
    expect(ledger.results).toEqual([expect.objectContaining({
      invitation_id: invitationId, replaces_invitation_id: firstId, competition_id: ID,
      participant_id: "contestant", reason: REASON, created_at: time, first_attempt_at: time, provider_id: id,
    })]);
    const stored = JSON.stringify(ledger.results) + JSON.stringify(invitations);
    for (const secret of [...tokens, RECIPIENT]) expect(stored).not.toContain(secret);

    // Controlled repeats: the same reissue returns the same receipt; send never resends.
    expect((await call("reissue", args)).body).toEqual({ status: "accepted", id, invitationId });
    const { cutoff, approvedPreview } = await preview();
    expect((await call("send", { expectedCutoff: cutoff, approvedPreview })).body)
      .toEqual({ status: "accepted", id });
    expect(accept).toHaveBeenCalledTimes(2);
    expect((await preview()).currentInvitationId).toBe(invitationId);

    // Revoke follows the chain to the new invitation.
    expect((await call("revoke")).body).toEqual({ status: "revoked", invitationId });
    expect((await call("revoke")).body).toEqual({ status: "already_revoked", invitationId });
    expect((await resolve(tokens[1]!)).status).toBe(401);
    expect((await call("reissue", args)).status).toBe(409);
    expect(accept).toHaveBeenCalledTimes(2);
  });

  it("is the lost-link recovery path: the replaced link cannot write, the new link can, and saved picks survive", async () => {
    await sendFirst();
    expect((await write(tokens[0]!, "before-reissue", "Yes")).status).toBe(201);
    expect((await write(null, "tokenless", "No")).status).toBe(401);

    expect((await call("reissue", await reissueArgs())).status).toBe(200);

    time = "2026-12-01T15:00:10.000Z";
    const old = await write(tokens[0]!, "old-link", "No");
    expect(old.status).toBe(401);
    expect(((await old.json()) as { error: string }).error).toBe("INVITATION_INVALID");

    const fresh = await resolve(tokens[1]!);
    expect((await fresh.json<{ predictions: Array<{ answer: { value: string } }> }>()).predictions)
      .toEqual([expect.objectContaining({ answer: { kind: "text", value: "Yes" } })]);
    expect((await write(tokens[1]!, "new-link-revise", "No")).status).toBe(201);
    expect(await count("prediction_versions")).toBe(2);
  });

  it("refuses stale, mismatched, or unapproved reissues", async () => {
    const firstId = await sendFirst();
    const args = await reissueArgs();
    const { approvedPreview } = await preview();
    expect((await call("reissue", { ...args, replacesInvitationId: "mail-not-current" })).status).toBe(409);
    expect((await call("reissue", { ...args, approvedPreview })).body)
      .toEqual({ error: "The preview changed. Review it again before sending." });
    expect((await call("reissue", { ...args, expectedCutoff: "wrong" })).status).toBe(409);
    for (const reason of ["", "n/a", "Sent to contestant@example.com", "Line one\nline two", ` ${REASON}`]) {
      expect((await call("reissue", { ...args, reason })).status).toBe(400);
    }
    expect(errorBodies.join("")).not.toContain("contestant@example.com");
    expect(accept).toHaveBeenCalledTimes(1);

    const second = await call("reissue", args);
    expect(second.status).toBe(200);
    const next = await reissueArgs();
    expect(next.replacesInvitationId).toBe(second.body.invitationId);
    // Naming the already replaced first invitation is a retry of that reissue: it returns the
    // same receipt and never creates another replacement.
    expect((await call("reissue", { ...next, replacesInvitationId: firstId })).body).toEqual(second.body);
    const third = await call("reissue", next);
    expect(third.status).toBe(200);
    expect((await call("reissue", args)).body).toEqual({ error: "The replacement invitation was revoked." });
    expect(await count("invitation_reissues")).toBe(2);
    expect(await count("participant_invitations")).toBe(3);
    expect(accept).toHaveBeenCalledTimes(3);
  });

  it("reissues after an earlier revocation and keeps its original revocation time", async () => {
    const firstId = await sendFirst();
    expect((await call("revoke")).body).toEqual({ status: "revoked", invitationId: firstId });
    const revokedAt = time;
    time = "2026-12-01T16:00:00.000Z";
    const reissued = await call("reissue", await reissueArgs());
    expect(reissued.status).toBe(200);
    expect(await env.DB.prepare("SELECT revoked_at FROM participant_invitations WHERE id = ?")
      .bind(firstId).first("revoked_at")).toBe(revokedAt);
    expect((await resolve(tokens[0]!)).status).toBe(401);
    expect((await resolve(tokens[1]!)).status).toBe(200);
  });

  it("creates one replacement when operators reissue concurrently", async () => {
    await sendFirst();
    const args = await reissueArgs();
    const responses = await Promise.all([call("reissue", args), call("reissue", args)]);
    expect(responses.some((response) => response.status === 200)).toBe(true);
    expect(responses.every((response) => [200, 409].includes(response.status))).toBe(true);
    expect(await count("invitation_reissues")).toBe(1);
    expect(await count("participant_invitations")).toBe(2);
    expect(new Set(keys.slice(1)).size).toBe(1);
  });

  it("does not reissue an invitation for a different contestant", async () => {
    const firstId = await sendFirst();
    const args = await reissueArgs();
    const other = await handleWorkerRequest(new Request(ROUTE, {
      method: "POST",
      headers: { Authorization: `Bearer ${AUTH}`, "Content-Type": "application/json" },
      body: JSON.stringify({ action: "reissue", competitionId: ID, participantId: "neighbour", ...args }),
    }), production(), service);
    expect(other.status).toBe(404);
    expect(await other.text()).not.toContain(OTHER);
    await expect(env.DB.prepare(`INSERT INTO participant_invitations
      (id, competition_id, participant_id, token_digest, created_at, expires_at)
      VALUES ('mail-neighbour', ?, 'neighbour', ?, ?, ?)`).bind(ID, "c".repeat(64), time, CUTOFF).run()).resolves.toBeDefined();
    await expect(env.DB.prepare(`INSERT INTO invitation_reissues (invitation_id, replaces_invitation_id,
      competition_id, participant_id, reason, created_at, payload_digest, first_attempt_at)
      VALUES ('mail-neighbour', ?, ?, 'neighbour', 'test', ?, ?, ?)`)
      .bind(firstId, ID, time, "d".repeat(64), time).run()).rejects.toThrow(/INVALID_REISSUE/);
  });

  it("caps reissues per contestant and competition", async () => {
    await sendFirst();
    for (let index = 0; index < 3; index += 1) {
      expect((await call("reissue", await reissueArgs())).status).toBe(200);
    }
    const capped = await call("reissue", await reissueArgs());
    expect(capped.body).toEqual({ error: "The reissue limit for this contestant has been reached." });
    expect(await count("invitation_reissues")).toBe(3);
    expect(await count("participant_invitations")).toBe(4);
    expect(accept).toHaveBeenCalledTimes(4);
    expect((await resolve(tokens[3]!)).status).toBe(200);
    for (const token of tokens.slice(0, 3)) expect((await resolve(token)).status).toBe(401);
  });

  it("refuses a reissue after the submission cutoff", async () => {
    await sendFirst();
    const args = await reissueArgs();
    time = CUTOFF;
    expect((await call("reissue", args)).body).toEqual({ error: "Submissions are closed." });
    expect(await count("invitation_reissues")).toBe(0);
    expect(accept).toHaveBeenCalledTimes(1);
  });

  it("requires a receipt for the current invitation and retries a pending reissue safely", async () => {
    const { cutoff, approvedPreview } = await preview();
    vi.stubGlobal("fetch", busy());
    expect((await call("send", { expectedCutoff: cutoff, approvedPreview })).status).toBe(503);
    const pending = await preview();
    expect(pending.reissue).toBeNull();
    // Without a receipt, an approval cannot be produced, and a forged one is refused.
    const forged = await call("reissue", { expectedCutoff: cutoff, approvedPreview: "0".repeat(64),
      replacesInvitationId: pending.currentInvitationId, reason: REASON });
    expect(forged.body).toEqual({ error: "The current invitation has no provider receipt. Reconcile it in Resend first." });

    vi.stubGlobal("fetch", accept);
    expect((await call("send", { expectedCutoff: cutoff, approvedPreview })).status).toBe(200);
    const args = await reissueArgs();
    const flaky = busy();
    vi.stubGlobal("fetch", flaky);
    expect((await call("reissue", args)).status).toBe(503);
    const waiting = await preview();
    expect(waiting.reissue?.replaces).toBe(args.replacesInvitationId);
    expect((await call("send", { expectedCutoff: cutoff, approvedPreview })).status).toBe(409);
    expect((await call("reissue", { ...args, replacesInvitationId: waiting.currentInvitationId })).status).toBe(409);

    vi.stubGlobal("fetch", accept);
    const retried = await call("reissue", args);
    expect(retried.status).toBe(200);
    expect(retried.body.invitationId).toBe(waiting.currentInvitationId);
    const flakyKeys = flaky.mock.calls.map(([, init]) => new Headers(init?.headers).get("Idempotency-Key"));
    expect(flakyKeys.every((key) => key === `invitation/${retried.body.invitationId}`)).toBe(true);
    expect(keys.at(-1)).toBe(`invitation/${retried.body.invitationId}`);
    expect(await count("invitation_reissues")).toBe(1);

    // After the safe window, an unaccepted reissue needs reconciliation instead of a resend.
    const next = await reissueArgs();
    vi.stubGlobal("fetch", flaky);
    expect((await call("reissue", next)).status).toBe(503);
    time = "2026-12-02T14:00:00.000Z";
    vi.stubGlobal("fetch", accept);
    expect((await call("reissue", next)).body).toEqual({ error: "Delivery needs manual reconciliation in Resend." });
  });

  it("keeps the reissue ledger append-only and receipt-only", async () => {
    await sendFirst();
    await call("reissue", await reissueArgs());
    await expect(env.DB.prepare("DELETE FROM invitation_reissues").run()).rejects.toThrow(/IMMUTABLE_REISSUE/);
    await expect(env.DB.prepare("UPDATE invitation_reissues SET reason = 'edited'").run())
      .rejects.toThrow(/IMMUTABLE_REISSUE/);
    await expect(env.DB.prepare("UPDATE invitation_reissues SET provider_id = NULL").run())
      .rejects.toThrow(/IMMUTABLE_REISSUE/);
    await expect(env.DB.prepare("UPDATE participant_invitations SET revoked_at = NULL").run())
      .rejects.toThrow(/IMMUTABLE_INVITATION/);
  });

  it("keeps preview, send, and revoke working before migration 0006 is applied", async () => {
    await env.DB.prepare("DROP TABLE invitation_reissues").run();
    const firstId = await sendFirst();
    expect((await preview()).reissue).toBeNull();
    const reissue = await call("reissue", { replacesInvitationId: firstId, reason: REASON });
    expect(reissue.body).toEqual({ error: "Invitation reissue is unavailable until migration 0006 is applied." });
    expect((await call("revoke")).body).toEqual({ status: "revoked", invitationId: firstId });
    expect((await resolve(tokens[0]!)).status).toBe(401);
  });
});

describe("reminder wording for a reissue", () => {
  const sentBodies = () => accept.mock.calls.map(([, init]) =>
    JSON.parse(String(init.body)) as { subject: string; text: string; html: string });

  async function reminderArgs() {
    const { body } = await call("preview", { wording: "reminder" });
    expect(body.wording).toBe("reminder");
    expect(body.approvedPreview).toBeNull();
    return { expectedCutoff: body.cutoff, approvedPreview: body.reissue.approvedReissue,
      replacesInvitationId: body.reissue.replaces, reason: REASON, wording: "reminder" };
  }

  it("previews and sends the reminder wording with a working new link and keeps saved picks", async () => {
    const firstId = await sendFirst();
    expect((await write(tokens[0]!, "saved-before-reminder", "Yes")).status).toBe(201);

    const { body } = await call("preview", { wording: "reminder" });
    expect(body.email.subject).toBe("Gentlemen’s Lunch — Reminder: submit your 2027 picks");
    expect(body.email.text).toContain("This is a reminder to submit your picks");
    expect(body.email.text).toContain("replaces the one in your earlier invitation");
    expect(body.email.html).toContain("Picks close at");

    const reissued = await call("reissue", await reminderArgs());
    expect(reissued.status).toBe(200);
    const [first, reminder] = sentBodies();
    expect(first!.subject).toBe("Gentlemen’s Lunch — Your 2027 invitation");
    expect(reminder!.subject).toBe("Gentlemen’s Lunch — Reminder: submit your 2027 picks");
    expect(reminder!.text).toContain("Any picks you’ve already saved are still there.");
    expect(reissued.body.invitationId).not.toBe(firstId);

    expect((await resolve(tokens[0]!)).status).toBe(401);
    const fresh = await resolve(tokens[1]!);
    expect(fresh.status).toBe(200);
    const resolved = await fresh.json<{ predictions: { questionId: string; answer: { value: string } }[] }>();
    expect(resolved.predictions).toEqual([{ questionId: "q1", answer: { kind: "text", value: "Yes" } }]);
  });

  it("binds the approval to the wording that was previewed", async () => {
    await sendFirst();
    const standard = await reissueArgs();
    // A standard-wording approval cannot send the reminder, and vice versa.
    expect((await call("reissue", { ...standard, wording: "reminder" })).status).toBe(409);
    const reminder = await reminderArgs();
    expect((await call("reissue", { ...reminder, wording: "invitation" })).status).toBe(409);
    expect(accept).toHaveBeenCalledTimes(1);
    expect(await count("invitation_reissues")).toBe(0);
    expect((await call("reissue", reminder)).status).toBe(200);
  });

  it("keeps first invitations on the standard wording and rejects unknown wording", async () => {
    const { body } = await call("preview", { wording: "reminder" });
    expect((await call("send", { expectedCutoff: body.cutoff, approvedPreview: "x", wording: "reminder" })).status)
      .toBe(400);
    expect((await call("preview", { wording: "urgent" })).status).toBe(400);
    expect((await call("revoke", { wording: "reminder" })).status).toBe(400);
    expect(accept).not.toHaveBeenCalled();
  });
});
