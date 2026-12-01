import { validateScopedId } from "./validation.js";

/**
 * Future participant email notification types supported by the private user model.
 * Email communication is strictly decoupled from authentication and disabled in Phase 3.
 */
export type CommunicationEventType =
  | "competition.invitation"
  | "submission.confirmation"
  | "reminder.missing_predictions"
  | "reminder.upcoming_deadline"
  | "competition.predictions_revealed"
  | "competition.standings_updated"
  | "competition.final_results"
  | "competition.winner_announced";

export interface CommunicationRecipient {
  readonly userId: string;
  readonly participantId: string;
  readonly displayName: string;
  readonly email: string;
}

export interface MissingPredictionSummary {
  readonly recipient: CommunicationRecipient;
  readonly competitionId: string;
  readonly missingQuestionIds: readonly string[];
  readonly submittedQuestionCount: number;
  readonly totalQuestionCount: number;
}

export interface CommunicationDispatchRequest {
  readonly eventType: CommunicationEventType;
  readonly competitionId: string;
  readonly recipients: readonly CommunicationRecipient[];
  readonly subject: string;
  readonly bodyText: string;
}

export interface CommunicationDispatchResult {
  readonly deliveredCount: number;
  readonly skippedCount: number;
  readonly transport: string;
}

export interface EmailDeliveryAdapter {
  readonly transportName: string;
  send(request: CommunicationDispatchRequest): Promise<CommunicationDispatchResult>;
}

/**
 * Phase 3 safe no-send stub. Ensures no accidental emails can be sent before
 * maintainer communication rules and free/existing transport are approved.
 */
export class DisabledPhase3EmailAdapter implements EmailDeliveryAdapter {
  public readonly transportName = "disabled-phase3";

  public async send(_request: CommunicationDispatchRequest): Promise<CommunicationDispatchResult> {
    throw new Error(
      "Email sending is disabled in Phase 3; configure an approved operator transport before dispatching notifications.",
    );
  }
}

interface RawRecipientRow {
  readonly user_id: string;
  readonly participant_id: string;
  readonly display_name: string;
  readonly email: string;
}

/**
 * Internal operator helper: lists active, opted-in participants with a private
 * email address for an annual competition. Never expose this on public HTTP routes.
 */
export async function listEligibleCommunicationRecipients(
  db: D1Database,
  rawCompetitionId: string,
): Promise<readonly CommunicationRecipient[]> {
  const competitionId = validateScopedId(rawCompetitionId, "competitionId");
  const result = await db
    .prepare(
      `SELECT
         u.id AS user_id,
         p.participant_id AS participant_id,
         p.display_name AS display_name,
         u.email AS email
       FROM participants p
       JOIN users u ON u.id = p.user_id
       WHERE p.competition_id = ?
         AND u.is_active = 1
         AND u.email_opt_in = 1
         AND u.email IS NOT NULL
       ORDER BY p.display_name ASC, p.participant_id ASC`,
    )
    .bind(competitionId)
    .all<RawRecipientRow>();

  return result.results.map((row) => ({
    userId: row.user_id,
    participantId: row.participant_id,
    displayName: row.display_name,
    email: row.email,
  }));
}

/**
 * Internal operator helper: determines which active opted-in participants still
 * lack an effective non-withdrawn prediction for one or more questions.
 */
export async function listMissingPredictionRecipients(
  db: D1Database,
  rawCompetitionId: string,
): Promise<readonly MissingPredictionSummary[]> {
  const competitionId = validateScopedId(rawCompetitionId, "competitionId");

  const [recipients, questionsResult, effectiveResult] = await Promise.all([
    listEligibleCommunicationRecipients(db, competitionId),
    db
      .prepare(
        `SELECT question_id
         FROM questions
         WHERE competition_id = ?
         ORDER BY sort_order ASC, question_id ASC`,
      )
      .bind(competitionId)
      .all<{ readonly question_id: string }>(),
    db
      .prepare(
        `SELECT ep.participant_id, ep.question_id
         FROM effective_predictions ep
         JOIN prediction_versions pv ON pv.id = ep.current_version_id
         WHERE ep.competition_id = ?
           AND pv.value_json != 'null'`,
      )
      .bind(competitionId)
      .all<{ readonly participant_id: string; readonly question_id: string }>(),
  ]);

  const allQuestionIds = questionsResult.results.map((row) => row.question_id);
  const submittedByParticipant = new Map<string, Set<string>>();
  for (const row of effectiveResult.results) {
    let set = submittedByParticipant.get(row.participant_id);
    if (!set) {
      set = new Set<string>();
      submittedByParticipant.set(row.participant_id, set);
    }
    set.add(row.question_id);
  }

  return recipients.map((recipient) => {
    const submitted = submittedByParticipant.get(recipient.participantId) ?? new Set<string>();
    const missingQuestionIds = allQuestionIds.filter((qid) => !submitted.has(qid));
    return {
      recipient,
      competitionId,
      missingQuestionIds,
      submittedQuestionCount: allQuestionIds.length - missingQuestionIds.length,
      totalQuestionCount: allQuestionIds.length,
    };
  });
}
