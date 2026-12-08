import { sha256Hex } from "./canonical-hash.js";
import { listEligibleCommunicationRecipients } from "./communications.js";
import {
  buildResendPayload, createInvitationEmail, INVITATION_WORDINGS, InvitationDeliveryError, sendResendInvitation,
} from "./invitation-email.mjs";
import { digestInvitationToken } from "./invitations.js";
import type { AuditedPredictionService } from "./prediction-service.js";
import type { Env } from "./types.js";
import { validateScopedId } from "./validation.js";

const encoder = new TextEncoder();
const SECRET = /^[A-Za-z0-9_-]{43}$/;
const SAFE_RETRY_MS = 22 * 60 * 60 * 1000;
const SITE_ORIGIN = "https://molinagentlemen.us";
const UNRECONCILED_GL27_CUTOFF = "2026-12-05T04:59:00.000Z";
/** Reissues allowed per contestant and competition, after the first invitation. */
export const MAX_INVITATION_REISSUES = 3;
const REASON = /^[^@\p{Cc}\p{Cf}\p{Zl}\p{Zp}]{4,280}$/u;

interface DeliveryRecord {
  readonly invitation_id: string;
  readonly first_attempt_at: string;
  readonly payload_digest: string;
  readonly provider_id: string | null;
  readonly revoked_at: string | null;
}

/** The current invitation: the chain member that no reissue has replaced. */
interface ChainHead extends DeliveryRecord {
  readonly replaces_invitation_id: string | null;
  readonly reissue_count: number;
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


const hex = (bytes: Uint8Array) => Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");

export async function runInvitationOperator(
  command: Record<string, unknown>,
  env: Env,
  service: AuditedPredictionService,
) {
  const { action } = command;
  if (action !== "preview" && action !== "send" && action !== "revoke" && action !== "reissue") {
    return error(400, "Choose preview, send, reissue, or revoke.");
  }
  const competitionId = validateScopedId(command.competitionId, "competitionId");
  const participantId = validateScopedId(command.participantId, "participantId");
  // The reminder wording is only for a reissue (and the preview that approves it); a
  // first invitation always uses the standard wording. The wording is part of the
  // previewed payload, so an approval and a retry are bound to it.
  const wording = INVITATION_WORDINGS.find((value) => value === (command.wording ?? "invitation"));
  if (!wording || (wording !== "invitation" && action !== "preview" && action !== "reissue")) {
    return error(400, "The reminder wording is only available for preview and reissue.");
  }
  let replacesId = "";
  let reason = "";
  if (action === "reissue") {
    replacesId = validateScopedId(command.replacesInvitationId, "replacesInvitationId");
    if (typeof command.reason !== "string" || !REASON.test(command.reason) || command.reason.trim() !== command.reason) {
      return error(400, "Give a one-line reason of 4-280 characters without addresses.");
    }
    reason = command.reason;
  }
  const db = env.DB;
  const now = service.nowIsoUtc();
  // Until migration 0006 is applied, the chain is just the first delivery and
  // reissue is unavailable; preview, send, and revoke keep working.
  const chainReady = await db.prepare(
    "SELECT 1 AS present FROM sqlite_master WHERE type = 'table' AND name = 'invitation_reissues'",
  ).first("present") === 1;
  const readHead = () => db.prepare(chainReady
    ? `WITH chain AS (
         SELECT invitation_id, first_attempt_at, payload_digest, provider_id, NULL AS replaces_invitation_id
         FROM invitation_deliveries WHERE competition_id = ?1 AND participant_id = ?2
         UNION ALL
         SELECT invitation_id, first_attempt_at, payload_digest, provider_id, replaces_invitation_id
         FROM invitation_reissues WHERE competition_id = ?1 AND participant_id = ?2)
       SELECT c.*, i.revoked_at, (SELECT count(*) FROM invitation_reissues
         WHERE competition_id = ?1 AND participant_id = ?2) AS reissue_count
       FROM chain c JOIN participant_invitations i ON i.id = c.invitation_id
       WHERE c.invitation_id NOT IN (SELECT replaces_invitation_id FROM invitation_reissues
         WHERE competition_id = ?1 AND participant_id = ?2)`
    : `SELECT d.invitation_id, d.first_attempt_at, d.payload_digest, d.provider_id,
         NULL AS replaces_invitation_id, i.revoked_at, 0 AS reissue_count
       FROM invitation_deliveries d JOIN participant_invitations i ON i.id = d.invitation_id
       WHERE d.competition_id = ?1 AND d.participant_id = ?2`,
  ).bind(competitionId, participantId).first<ChainHead>();
  const readReissue = () => db.prepare(
    `SELECT r.invitation_id, r.first_attempt_at, r.payload_digest, r.provider_id, i.revoked_at
     FROM invitation_reissues r JOIN participant_invitations i ON i.id = r.invitation_id
     WHERE r.competition_id = ? AND r.participant_id = ? AND r.replaces_invitation_id = ?`,
  ).bind(competitionId, participantId, replacesId).first<DeliveryRecord>();

  if (action === "revoke") {
    const prior = await readHead();
    if (!prior) return error(404, "Invitation not issued.");
    const update = await db.prepare("UPDATE participant_invitations SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL")
      .bind(now, prior.invitation_id).run();
    if ((update.meta?.changes ?? 0) !== 1) {
      // Either it was already revoked, or a concurrent reissue moved the chain on.
      const head = await readHead();
      if (head?.invitation_id === prior.invitation_id && prior.revoked_at) {
        return { status: 200, body: { status: "already_revoked", invitationId: prior.invitation_id } };
      }
      return error(409, "The current invitation changed while revoking. Preview again, then revoke.");
    }
    return { status: 200, body: { status: "revoked", invitationId: prior.invitation_id } };
  }
  if (action === "reissue" && !chainReady) {
    return error(503, "Invitation reissue is unavailable until migration 0006 is applied.");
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
  const preview = createInvitationEmail({ name: recipientName, cutoff, year, wording,
    link: `https://example.invalid/#invite/${competitionId}/preview-only` });
  let previewPayload: string;
  try {
    previewPayload = buildResendPayload(preview, recipient);
  } catch {
    return error(409, "The roster recipient has invalid mailbox details.");
  }
  const approve = async (domain: string, ...extra: string[]) => hex(await sign(env.INVITATION_OPERATOR_TOKEN!,
    `${domain}:${JSON.stringify([competitionId, participantId, previewPayload, ...extra])}`));
  const approvedPreview = await approve("gentlemens-lunch.approved-preview.v2");
  if (action === "preview") {
    const current = await readHead();
    // A reissue approval names the invitation it replaces: the accepted current
    // invitation, or the one a still-unaccepted reissue replaced (its retry).
    const replaces = !chainReady || !current ? null
      : current.provider_id ? current.invitation_id : current.replaces_invitation_id;
    const reissue = replaces === null ? null
      : { replaces, approvedReissue: await approve("gentlemens-lunch.approved-reissue.v1", replaces) };
    return { status: 200, body: {
      cutoff, wording, approvedPreview: wording === "invitation" ? approvedPreview : null,
      email: preview, currentInvitationId: current?.invitation_id ?? null, reissue,
    } };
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
  const expectedApproval = action === "reissue"
    ? await approve("gentlemens-lunch.approved-reissue.v1", replacesId) : approvedPreview;
  const changedPreview = () => error(409, "The preview changed. Review it again before sending.");
  const accepted = (id: string, invitationId: string) => ({ status: 200, body: action === "reissue"
    ? { status: "accepted", id, invitationId } : { status: "accepted", id } });

  // This yields a different 256-bit bearer credential for each invitation of a
  // competition and contestant and lets a retry reconstruct it without storing the raw link.
  const build = async (invitationId: string) => {
    const scope = JSON.stringify([competitionId, participantId]);
    const signature = await sign(tokenSecret, `gentlemens-lunch.mail-invitation.v1:${scope}:${invitationId}`);
    const token = btoa(String.fromCharCode(...signature)).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
    const email = createInvitationEmail({ name: recipientName, cutoff, year, wording,
      link: `${SITE_ORIGIN}/#invite/${competitionId}/${token}` });
    const payload = buildResendPayload(email, recipient);
    return { invitationId, tokenDigest: await digestInvitationToken(token), payload, payloadDigest: await sha256Hex(payload) };
  };
  const deliver = async (
    ledger: "invitation_deliveries" | "invitation_reissues",
    record: DeliveryRecord,
    message: Awaited<ReturnType<typeof build>>,
  ) => {
    if (record.payload_digest !== message.payloadDigest
      || Date.parse(now) - Date.parse(record.first_attempt_at) >= SAFE_RETRY_MS) {
      return error(409, "Delivery needs manual reconciliation in Resend.");
    }
    try {
      const id = await sendResendInvitation({
        apiKey, payload: message.payload, idempotencyKey: `invitation/${message.invitationId}`,
      });
      await db.prepare(`UPDATE ${ledger} SET provider_id = ? WHERE invitation_id = ? AND provider_id IS NULL`)
        .bind(id, message.invitationId).run();
      return accepted(id, message.invitationId);
    } catch (cause) {
      if (cause instanceof InvitationDeliveryError) {
        return error(cause.retryable ? 503 : 502, cause.message);
      }
      return error(503, "Delivery receipt unavailable. Check Resend before retrying.");
    }
  };
  // Matches only while the competition is open and the roster recipient is the approved one.
  const insertInvitation = (message: Awaited<ReturnType<typeof build>>, condition: string, ...binds: unknown[]) =>
    db.prepare(
      `INSERT INTO participant_invitations
       (id, competition_id, participant_id, token_digest, created_at, expires_at)
       SELECT ?, c.id, p.participant_id, ?, ?, c.exclusive_cutoff_at
       FROM competitions c JOIN participants p ON p.competition_id = c.id
       JOIN users u ON u.id = p.user_id
       WHERE c.id = ? AND p.participant_id = ? AND c.is_historical = 0
         AND c.lifecycle_state = 'open' AND c.opens_at <= ? AND c.exclusive_cutoff_at = ?
         AND c.exclusive_cutoff_at > ? AND u.is_active = 1 AND u.email_opt_in = 1
         AND u.email = ? AND p.display_name = ? AND ${condition}`,
    ).bind(message.invitationId, message.tokenDigest, now, competitionId, participantId,
      now, cutoff, now, recipient.email, recipientName, ...binds);

  if (action === "reissue") {
    const existing = await readReissue();
    if (existing) {
      // A retry of the same reissue: never a second replacement.
      if (existing.revoked_at) return error(409, "The replacement invitation was revoked.");
      if (existing.provider_id) return accepted(existing.provider_id, existing.invitation_id);
      if (command.approvedPreview !== expectedApproval) return changedPreview();
      return deliver("invitation_reissues", existing, await build(existing.invitation_id));
    }
    const current = await readHead();
    if (!current) return error(404, "Invitation not issued.");
    if (current.invitation_id !== replacesId) {
      return error(409, "The named invitation is not the current invitation. Preview again.");
    }
    if (!current.provider_id) {
      return error(409, "The current invitation has no provider receipt. Reconcile it in Resend first.");
    }
    if (current.reissue_count >= MAX_INVITATION_REISSUES) {
      return error(409, "The reissue limit for this contestant has been reached.");
    }
    if (command.approvedPreview !== expectedApproval) return changedPreview();
    const message = await build(`mail-${crypto.randomUUID()}`);
    try {
      // One transaction: the new invitation, its ledger row, then revocation of
      // the replaced invitation. The 0006 trigger rejects any replacement of a
      // non-current or unaccepted invitation.
      await db.batch([
        insertInvitation(message,
          `(SELECT count(*) FROM invitation_reissues r WHERE r.competition_id = c.id
             AND r.participant_id = p.participant_id) < ?
           AND NOT EXISTS (SELECT 1 FROM invitation_reissues r WHERE r.replaces_invitation_id = ?)`,
          MAX_INVITATION_REISSUES, replacesId),
        db.prepare(
          `INSERT INTO invitation_reissues (invitation_id, replaces_invitation_id, competition_id,
             participant_id, reason, created_at, payload_digest, first_attempt_at)
           SELECT id, ?, competition_id, participant_id, ?, ?, ?, ? FROM participant_invitations WHERE id = ?`,
        ).bind(replacesId, reason, now, message.payloadDigest, now, message.invitationId),
        db.prepare(
          `UPDATE participant_invitations SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL
             AND EXISTS (SELECT 1 FROM invitation_reissues WHERE invitation_id = ? AND replaces_invitation_id = ?)`,
        ).bind(now, replacesId, message.invitationId, replacesId),
      ]);
    } catch {
      // A concurrent change; the state read below decides the response.
    }
    const claimed = await readReissue();
    if (!claimed || claimed.revoked_at) return error(409, "Invitation unavailable.");
    if (claimed.provider_id) return accepted(claimed.provider_id, claimed.invitation_id);
    if (claimed.invitation_id !== message.invitationId) {
      return error(409, "Another operator started this reissue. Retry the same approval.");
    }
    return deliver("invitation_reissues", claimed, message);
  }

  const previous = await readHead();
  if (previous?.revoked_at) return error(409, "Invitation revoked.");
  if (previous?.provider_id) return accepted(previous.provider_id, previous.invitation_id);
  if (previous?.replaces_invitation_id) {
    return error(409, "A reissue is awaiting its receipt. Retry that reissue instead.");
  }
  if (command.approvedPreview !== approvedPreview) return changedPreview();
  const message = await build(previous?.invitation_id ?? `mail-${crypto.randomUUID()}`);
  if (!previous) {
    await db.batch([
      insertInvitation(message, `NOT EXISTS (SELECT 1 FROM invitation_deliveries d
        WHERE d.competition_id = c.id AND d.participant_id = p.participant_id)`),
      db.prepare(
        `INSERT INTO invitation_deliveries
         (competition_id, participant_id, invitation_id, payload_digest, first_attempt_at)
         SELECT competition_id, participant_id, id, ?, ? FROM participant_invitations WHERE id = ?
         ON CONFLICT(competition_id, participant_id) DO NOTHING`,
      ).bind(message.payloadDigest, now, message.invitationId),
    ]);
  }
  const delivery = await readHead();
  if (!delivery || delivery.revoked_at) return error(409, "Invitation unavailable.");
  if (delivery.provider_id) return accepted(delivery.provider_id, delivery.invitation_id);
  if (delivery.invitation_id !== message.invitationId) {
    return error(409, "Another operator started this delivery. Retry the same approval.");
  }
  return deliver("invitation_deliveries", delivery, message);
}
