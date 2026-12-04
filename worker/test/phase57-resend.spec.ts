import { applyD1Migrations, env, reset } from "cloudflare:test";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { sha256Hex } from "../src/canonical-hash.js";
import { AuditedPredictionService, handleWorkerRequest } from "../src/index.js";
import {
  buildAnnouncementPayload, buildResendPayload, createInvitationEmail, formatRecipientMailbox,
  listApprovedAnnouncementRecipients, sendResendInvitation,
} from "../src/invitation-email.mjs";
import { digestInvitationToken } from "../src/invitations.js";
import { seedSyntheticCompetition } from "./helpers.js";

const ROUTE = "https://api.molinagentlemen.us/api/operator/invitations";
const ID = "SYNTH-MAIL-GL27";
const CUTOFF = "2026-12-05T05:00:00.000Z";
const PROVIDER_ID = "246237db-117d-4629-a87e-e45cacf91111";
const AUTH = "A".repeat(43);
const RECIPIENT = "contestant@example.com";
let time: string;
let service: AuditedPredictionService;

const production = () => ({
  DB: env.DB,
  ENVIRONMENT: "production",
  INVITATION_EMAIL_ENABLED: "true",
  INVITATION_OPERATOR_TOKEN: AUTH,
  INVITATION_TOKEN_SECRET: "B".repeat(43),
  RESEND_API_KEY: "re_test_fake_key_for_mocks",
});

const call = (action: string, data = {}, config = production(), headers: Record<string, string> = {}) =>
  handleWorkerRequest(new Request(ROUTE, {
    method: "POST",
    headers: { Authorization: `Bearer ${AUTH}`, "Content-Type": "application/json", ...headers },
    body: JSON.stringify({ action, competitionId: ID, participantId: "contestant", ...data }),
  }), config, service);

beforeEach(async () => {
  await reset();
  await applyD1Migrations(env.DB, env.TEST_MIGRATIONS);
  time = "2026-12-01T15:00:00.000Z";
  service = new AuditedPredictionService({
    db: env.DB, environment: "production", clock: { nowIsoUtc: () => time },
  });
  await seedSyntheticCompetition(env.DB, {
    competitionId: ID, year: 2027, title: "Synthetic invitation test", lifecycleState: "open",
    opensAt: "2026-11-27T15:00:00.000Z", createdAt: "2026-11-27T15:00:00.000Z",
    exclusiveCutoffAt: CUTOFF, questions: [],
    participants: [{ participantId: "contestant", displayName: "Test & <Guest>", email: RECIPIENT }],
  });
  vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("Unmocked external fetch"))));
});

afterEach(() => vi.unstubAllGlobals());

describe("protected Resend operator", () => {
  it("fails closed in local mode, without enablement or operator credentials, and from a browser", async () => {
    expect((await call("preview", {}, { ...production(), ENVIRONMENT: "local_dev" })).status).toBe(404);
    expect((await call("preview", {}, { ...production(), INVITATION_EMAIL_ENABLED: "false" })).status).toBe(404);
    expect((await call("preview", {}, production(), { Authorization: "Bearer wrong" })).status).toBe(404);
    expect((await call("preview", {}, production(), { Origin: "https://molinagentlemen.us" })).status).toBe(404);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("previews without a message or token, sends once, replays safely, and revokes", async () => {
    await env.DB.prepare("UPDATE users SET display_name = 'Account Name', full_name = 'Private Full Name' WHERE id = 'contestant'").run();
    const response = await call("preview");
    expect(response.status).toBe(200);
    const { cutoff, approvedPreview, email } = await response.json<{
      cutoff: string; approvedPreview: string; email: { html: string; text: string };
    }>();
    expect(cutoff).toBe(CUTOFF);
    expect(email.html).toContain("Test &amp; &lt;Guest&gt;");
    expect(email.html).toContain("preview-only");
    expect(email.text).toContain("midnight Eastern time (ET) at the end of Friday, December 4, 2026");
    expect(JSON.stringify(email)).not.toContain(RECIPIENT);
    expect(fetch).not.toHaveBeenCalled();
    expect(await env.DB.prepare("SELECT count(*) FROM participant_invitations").first<number>("count(*)")).toBe(0);

    const sendArgs = { expectedCutoff: cutoff, approvedPreview };
    expect((await call("send", { ...sendArgs, expectedCutoff: "wrong" })).status).toBe(409);
    expect((await call("send", { ...sendArgs, approvedPreview: "wrong" })).status).toBe(409);
    let token = "";
    const mockedFetch = vi.fn(async (url: string, init: RequestInit) => {
      expect(url).toBe("https://api.resend.com/emails");
      const headers = new Headers(init.headers);
      expect(headers.get("Idempotency-Key")).toMatch(/^invitation\/mail-[a-f0-9-]{36}$/);
      const payload = JSON.parse(String(init.body));
      expect(payload.from).toBe("Gentlemen’s Lunch <commissioner@molinagentlemen.us>");
      expect(payload.to).toEqual(['"Test & <Guest>" <contestant@example.com>']);
      expect(payload.cc).toBeUndefined();
      expect(payload.bcc).toBeUndefined();
      expect(payload.reply_to).toBeUndefined();
      expect(JSON.stringify(payload)).not.toMatch(/Account Name|Private Full Name/);
      expect(payload.html).not.toMatch(/<img|<script/i);
      token = payload.text.match(/https:\/\/molinagentlemen\.us\/#invite\/[^/]+\/([\w-]{43})/)[1];
      return Response.json({ id: PROVIDER_ID });
    });
    vi.stubGlobal("fetch", mockedFetch);
    expect(await (await call("send", sendArgs)).json()).toEqual({ status: "accepted", id: PROVIDER_ID });
    expect(await (await call("send", sendArgs)).json()).toEqual({ status: "accepted", id: PROVIDER_ID });
    expect(mockedFetch).toHaveBeenCalledTimes(1);
    expect(await env.DB.prepare("SELECT token_digest FROM participant_invitations").first("token_digest"))
      .toBe(await digestInvitationToken(token));
    await expect(env.DB.prepare("UPDATE invitation_deliveries SET provider_id = NULL").run())
      .rejects.toThrow(/IMMUTABLE_DELIVERY/);

    const resolve = () => handleWorkerRequest(new Request("https://api.molinagentlemen.us/api/invitations/resolve", {
      method: "POST", headers: { "X-GL-Invitation": token },
    }), production(), service);
    expect((await resolve()).status).toBe(200);
    expect((await resolve()).status).toBe(200);
    expect((await call("revoke")).status).toBe(200);
    expect((await resolve()).status).toBe(401);
    expect((await call("send", sendArgs)).status).toBe(409);
  });

  it("rejects changed content and accepts an identical operator retry inside the safe window", async () => {
    const getApproval = async () => {
      const { cutoff, approvedPreview } = await (await call("preview")).json<{
        cutoff: string; approvedPreview: string;
      }>();
      return { expectedCutoff: cutoff, approvedPreview };
    };
    const args = await getApproval();
    const mock = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(new Response(null, { status: 429, headers: { "Retry-After": "5" } }))
      .mockResolvedValueOnce(Response.json({ id: PROVIDER_ID }));
    vi.stubGlobal("fetch", mock);
    expect((await call("send", args)).status).toBe(503);
    await env.DB.prepare("UPDATE participants SET display_name = 'Updated Name' WHERE participant_id = 'contestant'").run();
    expect(await (await call("send", args)).json()).toEqual({ error: "The preview changed. Review it again before sending." });
    expect(await (await call("send", await getApproval())).json()).toEqual({ error: "Delivery needs manual reconciliation in Resend." });
    await env.DB.prepare("UPDATE participants SET display_name = 'Test & <Guest>' WHERE participant_id = 'contestant'").run();
    await env.DB.prepare("UPDATE users SET email = 'alternate@example.com' WHERE id = 'contestant'").run();
    expect((await call("send", await getApproval())).status).toBe(409);
    expect(mock).toHaveBeenCalledTimes(1);
    await env.DB.prepare("UPDATE users SET email = ? WHERE id = 'contestant'").bind(RECIPIENT).run();
    expect((await call("send", args)).status).toBe(200);
    expect(mock).toHaveBeenCalledTimes(2);
    expect(mock.mock.calls[0]?.[1]?.body).toBe(mock.mock.calls[1]?.[1]?.body);
    expect(new Headers(mock.mock.calls[0]?.[1]?.headers).get("Idempotency-Key"))
      .toBe(new Headers(mock.mock.calls[1]?.[1]?.headers).get("Idempotency-Key"));
  });

  it("rejects invalid roster mailbox details before preview or delivery", async () => {
    await env.DB.prepare("UPDATE participants SET display_name = ? WHERE participant_id = 'contestant'")
      .bind("Test\r\nBcc: another@example.com").run();
    for (const action of ["preview", "send"]) {
      const response = await call(action);
      expect(response.status).toBe(409);
      expect(await response.json()).toEqual({ error: "The roster recipient has invalid mailbox details." });
    }
    expect(fetch).not.toHaveBeenCalled();
    expect(await env.DB.prepare("SELECT count(*) AS total FROM invitation_deliveries").first("total")).toBe(0);
  });

  it("requires reconciliation for a prior bare-address delivery without a receipt", async () => {
    const { cutoff, approvedPreview } = await (await call("preview")).json<{
      cutoff: string; approvedPreview: string;
    }>();
    const args = { expectedCutoff: cutoff, approvedPreview };
    const mock = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 403 }));
    vi.stubGlobal("fetch", mock);
    expect((await call("send", args)).status).toBe(502);

    // Model a persisted claim from the old builder for this same invitation.
    const legacy = JSON.parse(String(mock.mock.calls[0]?.[1]?.body));
    legacy.to = [RECIPIENT];
    const legacyDigest = await sha256Hex(JSON.stringify(legacy));
    const id = await env.DB.prepare("SELECT invitation_id FROM invitation_deliveries").first<string>("invitation_id");
    await env.DB.batch([
      env.DB.prepare("DELETE FROM invitation_deliveries WHERE invitation_id = ?").bind(id),
      env.DB.prepare(`INSERT INTO invitation_deliveries
        (competition_id, participant_id, invitation_id, payload_digest, first_attempt_at)
        VALUES (?, 'contestant', ?, ?, ?)`).bind(ID, id, legacyDigest, time),
    ]);
    expect(await (await call("send", args)).json()).toEqual({ error: "Delivery needs manual reconciliation in Resend." });
    expect(mock).toHaveBeenCalledTimes(1);
  });

  it("shares one persisted delivery and provider idempotency key across concurrent operators", async () => {
    const { cutoff, approvedPreview } = await (await call("preview")).json<{
      cutoff: string; approvedPreview: string;
    }>();
    const args = { expectedCutoff: cutoff, approvedPreview };
    const mock = vi.fn<typeof fetch>(async () => Response.json({ id: PROVIDER_ID }));
    vi.stubGlobal("fetch", mock);
    const responses = await Promise.all([call("send", args), call("send", args)]);
    expect(responses.some((response) => response.status === 200)).toBe(true);
    expect(responses.every((response) => [200, 409].includes(response.status))).toBe(true);
    expect(await env.DB.prepare("SELECT count(*) AS total FROM participant_invitations").first("total")).toBe(1);
    expect(await env.DB.prepare("SELECT count(*) AS total FROM invitation_deliveries").first("total")).toBe(1);
    const keys = new Set(mock.mock.calls.map(([, options]) => new Headers(options?.headers).get("Idempotency-Key")));
    expect(keys.size).toBe(1);
    expect(keys.has(null)).toBe(false);
  });

  it("does not automatically retry permanent failures or resume an aged unresolved delivery", async () => {
    const { cutoff, approvedPreview } = await (await call("preview")).json<{
      cutoff: string; approvedPreview: string;
    }>();
    const args = { expectedCutoff: cutoff, approvedPreview };
    const mock = vi.fn(async () => new Response("sensitive provider error", { status: 400 }));
    vi.stubGlobal("fetch", mock);
    const initial = await call("send", args);
    expect(initial.status).toBe(502);
    expect(await initial.text()).not.toContain("sensitive provider error");
    expect(mock).toHaveBeenCalledTimes(1);
    time = "2026-12-02T15:00:00.000Z";
    expect((await call("send", args)).status).toBe(409);
    expect(mock).toHaveBeenCalledTimes(1);
  });
});

it("rejects a provider redirect without forwarding credentials or retrying it", async () => {
  const mock = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, {
    status: 307, headers: { Location: "https://example.invalid/" },
  }));
  await expect(sendResendInvitation({
    apiKey: "re_fake", payload: "{}", idempotencyKey: "synthetic-redirect", fetchEmail: mock,
  })).rejects.toMatchObject({ message: "Resend returned HTTP 307.", retryable: false });
  expect(mock).toHaveBeenCalledTimes(1);
  expect(mock.mock.calls[0]?.[1]?.redirect).toBe("manual");
});

it("retries a transient provider failure with an identical request and token-free diagnostics", async () => {
  const payload = buildResendPayload(createInvitationEmail({
    name: "Preview", cutoff: CUTOFF, year: 2027, link: "https://example.invalid/",
    localTest: true,
  }), { displayName: "Preview", email: RECIPIENT });
  expect(JSON.parse(payload).to).toEqual(['"Preview" <contestant@example.com>']);
  const mock = vi.fn<typeof fetch>()
    .mockRejectedValueOnce(new Error("private request context"))
    .mockResolvedValueOnce(new Response(null, { status: 429, headers: { "Retry-After": "0" } }))
    .mockResolvedValueOnce(Response.json({ id: PROVIDER_ID }));
  await expect(sendResendInvitation({
    apiKey: "re_fake", payload, idempotencyKey: "synthetic-repeat", fetchEmail: mock,
  })).resolves.toBe(PROVIDER_ID);
  expect(mock).toHaveBeenCalledTimes(3);
  for (const [url, options] of mock.mock.calls) {
    expect(url).toBe("https://api.resend.com/emails");
    expect(options?.body).toBe(payload);
    expect(new Headers(options?.headers).get("Idempotency-Key")).toBe("synthetic-repeat");
  }
});

const ANNOUNCEMENT_ROSTER = {
  competitionId: "SYNTH-GL27",
  contestants: [
    { userId: "zoe", displayName: 'Zoë, "Captain" \\ West', fullName: "Unused Name", email: "zoe+pool@example.test", isActive: true, emailOptIn: true },
    { userId: "sam", displayName: "Sam (Jr.)", fullName: "Also Unused", email: "sam@example.test", isActive: true, emailOptIn: true },
    { userId: "quiet", displayName: "Quiet", email: "quiet@example.test", isActive: true, emailOptIn: false },
    { userId: "former", displayName: "Former", email: "former@example.test", isActive: false, emailOptIn: true },
    { userId: "unset", displayName: "Unset", email: "unset@example.test", isActive: true },
    { userId: "nomail", displayName: "No Mail", email: null, isActive: true, emailOptIn: true },
  ],
};
const APPROVAL = { roster: ANNOUNCEMENT_ROSTER, competitionId: "SYNTH-GL27" };
const ZOE = { displayName: 'Zoë, "Captain" \\ West', email: "zoe+pool@example.test" };
const SAM = { displayName: "Sam (Jr.)", email: "Sam@example.test" };
const ANNOUNCEMENT = {
  subject: "Pool update",
  text: "The schedule is available at https://molinagentlemen.us/#standings/GL27.",
  html: '<p>The schedule is <a href="https://molinagentlemen.us/#standings/GL27">available</a>.</p>',
};

it("builds one shared announcement with all approved named recipients", () => {
  expect(listApprovedAnnouncementRecipients(ANNOUNCEMENT_ROSTER, "SYNTH-GL27")).toEqual([ZOE, { ...SAM, email: "sam@example.test" }]);
  expect(JSON.parse(buildAnnouncementPayload(ANNOUNCEMENT, [ZOE, SAM], APPROVAL))).toEqual({
    from: "Gentlemen’s Lunch <commissioner@molinagentlemen.us>",
    to: ['"Zoë, \\"Captain\\" \\\\ West" <zoe+pool@example.test>', '"Sam (Jr.)" <sam@example.test>'],
    ...ANNOUNCEMENT,
  });
});

it.each([
  ["an unknown address", [ZOE, { displayName: "Guest", email: "guest@example.test" }], /^Announcement recipient 2 is not an approved roster recipient\.$/],
  ["an opted-out contestant", [{ displayName: "Quiet", email: "quiet@example.test" }], /^Announcement recipient 1 is not an approved/],
  ["an inactive contestant", [{ displayName: "Former", email: "former@example.test" }], /^Announcement recipient 1 is not an approved/],
  ["a contestant without explicit consent", [{ displayName: "Unset", email: "unset@example.test" }], /^Announcement recipient 1 is not an approved/],
  ["a duplicate address", [ZOE, SAM, { ...SAM, email: "SAM@example.test" }], /^Announcement recipient 3 is listed more than once\.$/],
  ["a changed display name", [{ ...ZOE, displayName: "Zoe" }], /^Announcement recipient 1 does not use the roster display name\.$/],
  ["an empty list", [], /^An announcement requires at least one recipient\.$/],
])("refuses an announcement to %s without echoing addresses", (_label, recipients, message) => {
  let failure: unknown;
  try {
    buildAnnouncementPayload(ANNOUNCEMENT, recipients, APPROVAL);
  } catch (error) {
    failure = error;
  }
  expect(failure).toBeInstanceOf(Error);
  expect((failure as Error).message).toMatch(message);
  expect((failure as Error).message).not.toMatch(/@|example\.test/);
});

it.each([
  ["a missing roster", undefined],
  ["a roster for another competition", { roster: { ...ANNOUNCEMENT_ROSTER, competitionId: "SYNTH-GL28" }, competitionId: "SYNTH-GL27" }],
  ["a roster with a repeated address", {
    roster: { ...ANNOUNCEMENT_ROSTER, contestants: [...ANNOUNCEMENT_ROSTER.contestants, { displayName: "Copy", email: "ZOE+pool@example.test", emailOptIn: true }] },
    competitionId: "SYNTH-GL27",
  }],
])("refuses an announcement checked against %s", (_label, approval) => {
  expect(() => buildAnnouncementPayload(ANNOUNCEMENT, [ZOE], approval as never)).toThrow(/protected roster/);
});

const SYNTHETIC_TOKEN = "Ab3dEf6hIj9lMn2pQr5tUv8xYz1bCd4fGh7jKl0nOp_";
it.each([
  ["a private link in the text", { text: "Pick here: https://molinagentlemen.us/#invite/GL27/preview-only" }],
  ["a private link in the HTML", { html: '<a href="https://molinagentlemen.us/#invite/GL27/x">Picks</a>' }],
  ["an encoded private link", { html: '<a href="https://molinagentlemen.us/%23invite%2FGL27">Picks</a>' }],
  ["an entity-encoded private link", { html: "<p>https://molinagentlemen.us/&#35;invite&#x2F;GL27</p>" }],
  ["a token-shaped value", { text: `Your code is ${SYNTHETIC_TOKEN}.` }],
  ["a token in the subject", { subject: `Update ${SYNTHETIC_TOKEN}` }],
  ["the invitation header", { text: "Send X-GL-Invitation with each request." }],
])("refuses a shared announcement containing %s", (_label, change) => {
  expect(SYNTHETIC_TOKEN).toMatch(/^[A-Za-z0-9_-]{43}$/);
  expect(() => buildAnnouncementPayload({ ...ANNOUNCEMENT, ...change }, [ZOE, SAM], APPROVAL))
    .toThrow(/^A shared announcement cannot contain a private invitation link or token\.$/);
});

it.each([
  ["a single-case token", { text: `Code: ${"a".repeat(20)}${"b".repeat(23)}` }],
  ["a digits-and-dashes token", { text: `Code: ${"0123456789-_".repeat(3)}0123456` }],
  ["a double-percent-encoded link", { text: "https://molinagentlemen.us/%2523invite%252FGL27%252Fx" }],
  ["an entity-encoded link", { html: "<a href='https://molinagentlemen.us/&#x23;invite&#47;GL27/x'>x</a>" }],
  ["a mixed entity and percent link", { html: "<p>molinagentlemen.us/&amp;#35;invite%2FGL27</p>" }],
])("refuses an announcement containing %s", (_label, change) => {
  expect(() => buildAnnouncementPayload({ ...ANNOUNCEMENT, ...change }, [ZOE, SAM], APPROVAL))
    .toThrow(/^A shared announcement cannot contain a private invitation link or token\.$/);
});

it("refuses a roster that lists one address on two rows, even if one row is opted out", () => {
  const roster = { ...ANNOUNCEMENT_ROSTER, contestants: [
    ...ANNOUNCEMENT_ROSTER.contestants,
    { userId: "zoe2", displayName: "Zoe Two", email: "ZOE+pool@example.test", isActive: true, emailOptIn: false },
  ] };
  expect(() => buildAnnouncementPayload(ANNOUNCEMENT, [ZOE], { roster, competitionId: "SYNTH-GL27" }))
    .toThrow(/^The protected roster lists an address more than once\.$/);
});

it("allows long public lowercase URL slugs in a shared announcement", () => {
  const text = "Field: https://www.uefa.com/news/meet-the-2026-27-champions-league-phase-teams-now";
  expect(JSON.parse(buildAnnouncementPayload({ ...ANNOUNCEMENT, text }, [SAM], APPROVAL)).text).toBe(text);
});

it("keeps the one-person invitation payload unchanged and outside announcement checks", () => {
  const email = createInvitationEmail({
    name: "Preview", cutoff: CUTOFF, year: 2027,
    link: `https://molinagentlemen.us/#invite/GL27/${SYNTHETIC_TOKEN}`,
  });
  const recipient = { displayName: "Preview", email: "preview@example.test" };
  expect(buildResendPayload(email, recipient)).toBe(JSON.stringify({
    from: "Gentlemen’s Lunch <commissioner@molinagentlemen.us>",
    to: ['"Preview" <preview@example.test>'],
    subject: email.subject,
    text: email.text,
    html: email.html,
  }));
  expect(() => buildAnnouncementPayload(email, [ZOE], APPROVAL)).toThrow(/private invitation link or token/);
});

it.each([
  { displayName: "Test\r\nBcc: second@example.com", email: RECIPIENT },
  { displayName: "Test\u2028Guest", email: RECIPIENT },
  { displayName: "\t", email: RECIPIENT },
  { displayName: "Test", email: "contestant@example.com\r\n" },
  { displayName: "Test", email: "contestant@example.com,second@example.com" },
  { displayName: "Test", email: "Other <contestant@example.com>" },
  { displayName: "Test", email: "contestant..extra@example.com" },
])("rejects malformed recipient mailboxes with private diagnostics", (recipient) => {
  expect(() => formatRecipientMailbox(recipient)).toThrow(/^Invalid recipient (display name|email address)\.$/);
});
