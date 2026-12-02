import { sha256Hex } from "./canonical-hash.js";
import { MutationError } from "./errors.js";
import type { PredictionAnswer } from "./types.js";
import { validateScopedId } from "./validation.js";

/**
 * Private participant invitation links (Phase 5.6).
 *
 * A token is 32 random bytes encoded as unpadded base64url (43 characters).
 * D1 stores only a domain-separated SHA-256 digest of the token. Possession of a valid, unexpired, unrevoked
 * token establishes possession of the link for exactly one participant in one
 * competition. It is not an independently verified identity.
 */
export const INVITATION_HEADER = "X-GL-Invitation";
const TOKEN_PATTERN = /^[A-Za-z0-9_-]{43}$/;

export interface ResolvedInvitation {
  readonly competitionId: string;
  readonly participantId: string;
  readonly displayName: string;
  readonly expiresAt: string;
}

export interface OwnPredictionEntry {
  readonly questionId: string;
  readonly answer: PredictionAnswer;
}

function isWellFormedInvitationToken(raw: unknown): raw is string {
  return typeof raw === "string" && TOKEN_PATTERN.test(raw);
}

export async function digestInvitationToken(token: string): Promise<string> {
  return sha256Hex(`gentlemens-lunch.invitation.v1:${token}`);
}

/**
 * Resolves a raw invitation token. Error messages never echo the token.
 */
export async function resolveInvitationToken(
  db: D1Database,
  rawToken: unknown,
  nowIso: string,
): Promise<ResolvedInvitation> {
  if (!isWellFormedInvitationToken(rawToken)) {
    throw new MutationError("INVITATION_INVALID", "This invitation link is not valid.");
  }
  const digest = await digestInvitationToken(rawToken);
  let row:
    | {
        readonly competition_id: string;
        readonly participant_id: string;
        readonly display_name: string;
        readonly expires_at: string;
        readonly revoked_at: string | null;
      }
    | null;
  try {
    row = await db
      .prepare(
        `SELECT i.competition_id, i.participant_id, p.display_name, i.expires_at, i.revoked_at
         FROM participant_invitations i
         JOIN participants p
           ON p.competition_id = i.competition_id AND p.participant_id = i.participant_id
         JOIN users u ON u.id = p.user_id
         WHERE i.token_digest = ? AND u.is_active = 1`,
      )
      .bind(digest)
      .first();
  } catch {
    // Invitation storage not migrated in this environment (for example, an
    // un-activated production database). Fail closed without detail.
    throw new MutationError("INVITATION_INVALID", "This invitation link is not valid.");
  }
  if (!row || row.revoked_at !== null) {
    throw new MutationError("INVITATION_INVALID", "This invitation link is not valid.");
  }
  if (nowIso >= row.expires_at) {
    throw new MutationError("INVITATION_EXPIRED", "This invitation link has expired.");
  }
  return {
    competitionId: row.competition_id,
    participantId: row.participant_id,
    displayName: row.display_name,
    expiresAt: row.expires_at,
  };
}

/**
 * Requires that a resolved invitation belongs to the requested competition and participant.
 */
export function assertInvitationScope(
  invitation: ResolvedInvitation,
  competitionId: string,
  participantId: string,
): void {
  if (invitation.competitionId !== competitionId || invitation.participantId !== participantId) {
    throw new MutationError(
      "INVITATION_MISMATCH",
      "This invitation link belongs to a different contestant or competition.",
    );
  }
}

/**
 * Lists the invitation holder's own current (non-withdrawn) predictions.
 * Callers must have resolved a valid invitation first; never call this from a
 * name-selection request.
 */
export async function listOwnCurrentPredictions(
  db: D1Database,
  invitation: ResolvedInvitation,
): Promise<readonly OwnPredictionEntry[]> {
  const competitionId = validateScopedId(invitation.competitionId, "competitionId");
  const participantId = validateScopedId(invitation.participantId, "participantId");
  const rows = await db
    .prepare(
      `SELECT ep.question_id, pv.value_json
       FROM effective_predictions ep
       JOIN prediction_versions pv ON pv.id = ep.current_version_id
       JOIN questions q ON q.competition_id = ep.competition_id AND q.question_id = ep.question_id
       WHERE ep.competition_id = ? AND ep.participant_id = ? AND pv.value_json != 'null'
       ORDER BY q.sort_order ASC, ep.question_id ASC`,
    )
    .bind(competitionId, participantId)
    .all<{
      readonly question_id: string;
      readonly value_json: string;
    }>();
  return rows.results.map((r) => ({
    questionId: r.question_id,
    answer: JSON.parse(r.value_json) as PredictionAnswer,
  }));
}
