import { sha256Hex } from "./canonical-hash.js";
import { listEligibleCommunicationRecipients } from "./communications.js";
import { buildResendPayload, createInvitationEmail, InvitationDeliveryError, sendResendInvitation } from "./invitation-email.mjs";
import { digestInvitationToken } from "./invitations.js";
import type { AuditedPredictionService } from "./prediction-service.js";
import type { Env } from "./types.js";
import { validateScopedId } from "./validation.js";

const encoder = new TextEncoder();
const SECRET = /^[A-Za-z0-9_-]{43}$/;
const SAFE_RETRY_MS = 22 * 60 * 60 * 1000;
const SITE_ORIGIN = "https://molinagentlemen.us";
const UNRECONCILED_GL27_CUTOFF = "2026-12-05T04:59:00.000Z";

interface DeliveryRecord {
  readonly invitation_id: string;
  readonly first_attempt_at: string;
  readonly payload_digest: string;
  readonly provider_id: string | null;
  readonly revoked_at: string | null;
}

const error = (status: number, message: string) => ({ status, body: { error: message } });

async function sign(secret: string, value: string): Promise<Uint8Array> {
  const key = await crypto.subtle.importKey("raw", encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await crypto.subtle.sign("HMAC", key, encoder.encode(value)));
}

export function allowsInvitationOperator(request: Request, env: Env): boolean {
  const expected = env.INVITATION_OPERATOR_TOKEN ?? "";
  const supplied = request.headers.get("Authorization")?.slice(7) ?? "";
  return env.ENVIRONMENT === "production" && env.INVITATION_EMAIL_ENABLED === "true"
    && request.method === "POST" && !request.headers.has("Origin")
    && new URL(request.url).protocol === "https:"
    && request.headers.get("Authorization")?.startsWith("Bearer ") === true
    && SECRET.test(expected) && SECRET.test(supplied)
    && crypto.subtle.timingSafeEqual(encoder.encode(expected), encoder.encode(supplied));
}

export async function runInvitationOperator(
  command: Record<string, unknown>,
  env: Env,
  service: AuditedPredictionService,
) {
  if (command.action !== "preview" && command.action !== "send" && command.action !== "revoke") {
    return error(400, "Choose preview, send, or revoke.");
  }
  const competitionId = validateScopedId(command.competitionId, "competitionId");
  const participantId = validateScopedId(command.participantId, "participantId");
  const db = env.DB;
  const now = service.nowIsoUtc();
  const readDelivery = () => db.prepare(
    `SELECT d.invitation_id, d.first_attempt_at, d.payload_digest, d.provider_id, i.revoked_at
     FROM invitation_deliveries d JOIN participant_invitations i ON i.id = d.invitation_id
     WHERE d.competition_id = ? AND d.participant_id = ?`,
  ).bind(competitionId, participantId).first<DeliveryRecord>();

  if (command.action === "revoke") {
    const prior = await readDelivery();
    if (!prior) return error(404, "Invitation not issued.");
    await db.prepare("UPDATE participant_invitations SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL")
      .bind(now, prior.invitation_id).run();
    return { status: 200, body: { status: "revoked" } };
  }

  const { competition } = await service.getPublicCompetitionDetail(competitionId);
  const { exclusiveCutoffAt: cutoff, year } = competition;
  if (!competition.acceptingSubmissions) return error(409, "Submissions are closed.");
  const recipient = (await listEligibleCommunicationRecipients(db, competitionId))
    .find((row) => row.participantId === participantId);
  if (!recipient || /\.(example|test|invalid)$/i.test(recipient.email)) {
    return error(404, "No eligible delivery recipient.");
  }
  const recipientName = recipient.displayName;
  const preview = createInvitationEmail({ name: recipientName, cutoff, year,
    link: `https://example.invalid/#invite/${competitionId}/preview-only` });
  let previewPayload: string;
  try {
    previewPayload = buildResendPayload(preview, recipient);
  } catch {
    return error(409, "The roster recipient has invalid mailbox details.");
  }
  const previewSignature = await sign(env.INVITATION_OPERATOR_TOKEN!,
    `gentlemens-lunch.approved-preview.v2:${JSON.stringify([competitionId, participantId, previewPayload])}`);
  const approvedPreview = Array.from(previewSignature, (byte) => byte.toString(16).padStart(2, "0")).join("");
  if (command.action === "preview") {
    return { status: 200, body: { cutoff, approvedPreview, email: preview } };
  }

  if (competitionId === "GL27" && cutoff === UNRECONCILED_GL27_CUTOFF) {
    return error(409, "Reconcile the GL27 deadline before sending.");
  }
  if (command.expectedCutoff !== cutoff || !command.approvedPreview) {
    return error(409, "Confirm the exact cutoff and preview before sending.");
  }
  const apiKey = env.RESEND_API_KEY ?? "";
  const tokenSecret = env.INVITATION_TOKEN_SECRET ?? "";
  if (!/^re_[A-Za-z0-9_-]+$/.test(apiKey) || !SECRET.test(tokenSecret)
    || tokenSecret === env.INVITATION_OPERATOR_TOKEN) {
    return error(503, "Invitation sending is unavailable.");
  }
  const previous = await readDelivery();
  if (previous?.revoked_at) return error(409, "Invitation revoked.");
  if (previous?.provider_id) return { status: 200, body: { status: "accepted", id: previous.provider_id } };

  if (command.approvedPreview !== approvedPreview) {
    return error(409, "The preview changed. Review it again before sending.");
  }
  // This yields a different 256-bit bearer credential for each competition and
  // contestant and lets a retry reconstruct it without storing the raw link.
  const scope = JSON.stringify([competitionId, participantId]);
  const invitationId = previous?.invitation_id ?? `mail-${crypto.randomUUID()}`;
  const signature = await sign(tokenSecret, `gentlemens-lunch.mail-invitation.v1:${scope}:${invitationId}`);
  const token = btoa(String.fromCharCode(...signature)).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
  const email = createInvitationEmail({ name: recipientName, cutoff, year,
    link: `${SITE_ORIGIN}/#invite/${competitionId}/${token}` });
  const payload = buildResendPayload(email, recipient);
  const payloadDigest = await sha256Hex(payload);

  if (!previous) {
    await db.batch([
      db.prepare(
        `INSERT INTO participant_invitations
         (id, competition_id, participant_id, token_digest, created_at, expires_at)
         SELECT ?, c.id, p.participant_id, ?, ?, c.exclusive_cutoff_at
         FROM competitions c JOIN participants p ON p.competition_id = c.id
         JOIN users u ON u.id = p.user_id
         WHERE c.id = ? AND p.participant_id = ? AND c.is_historical = 0
           AND c.lifecycle_state = 'open' AND c.opens_at <= ? AND c.exclusive_cutoff_at = ?
           AND c.exclusive_cutoff_at > ? AND u.is_active = 1 AND u.email_opt_in = 1
           AND u.email = ? AND p.display_name = ?
           AND NOT EXISTS (SELECT 1 FROM invitation_deliveries d
             WHERE d.competition_id = c.id AND d.participant_id = p.participant_id)`,
      ).bind(invitationId, await digestInvitationToken(token), now, competitionId, participantId,
        now, cutoff, now, recipient.email, recipientName),
      db.prepare(
        `INSERT INTO invitation_deliveries
         (competition_id, participant_id, invitation_id, payload_digest, first_attempt_at)
         SELECT competition_id, participant_id, id, ?, ? FROM participant_invitations WHERE id = ?
         ON CONFLICT(competition_id, participant_id) DO NOTHING`,
      ).bind(payloadDigest, now, invitationId),
    ]);
  }
  const delivery = await readDelivery();
  if (!delivery || delivery.revoked_at) return error(409, "Invitation unavailable.");
  if (delivery.provider_id) return { status: 200, body: { status: "accepted", id: delivery.provider_id } };
  if (delivery.invitation_id !== invitationId) {
    return error(409, "Another operator started this delivery. Retry the same approval.");
  }
  if (delivery.payload_digest !== payloadDigest
    || Date.parse(now) - Date.parse(delivery.first_attempt_at) >= SAFE_RETRY_MS) {
    return error(409, "Delivery needs manual reconciliation in Resend.");
  }
  try {
    const id = await sendResendInvitation({ apiKey, payload, idempotencyKey: `invitation/${invitationId}` });
    await db.prepare("UPDATE invitation_deliveries SET provider_id = ? WHERE invitation_id = ? AND provider_id IS NULL")
      .bind(id, invitationId).run();
    return { status: 200, body: { status: "accepted", id } };
  } catch (cause) {
    if (cause instanceof InvitationDeliveryError) {
      return error(cause.retryable ? 503 : 502, cause.message);
    }
    return error(503, "Delivery receipt unavailable. Check Resend before retrying.");
  }
}
