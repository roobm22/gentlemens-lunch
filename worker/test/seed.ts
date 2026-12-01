import { canonicalJson } from "../src/canonical-hash.js";
import type {
  CompetitionLifecycleState,
  QuestionConfig,
  QuestionType,
  RosterRole,
} from "../src/types.js";
import { validateIsoUtcMillisTimestamp, validateScopedId } from "../src/validation.js";

export interface SeedParticipantInput {
  readonly participantId: string;
  readonly userId?: string;
  readonly displayName: string;
  readonly fullName?: string | null;
  readonly email?: string | null;
  readonly emailOptIn?: boolean;
  readonly isActive?: boolean;
  readonly rosterRole?: RosterRole;
}

export interface SeedQuestionInput {
  readonly questionId: string;
  readonly prompt: string;
  readonly questionType: QuestionType;
  readonly config?: QuestionConfig;
  readonly questionCutoffAt?: string | null;
  readonly sortOrder: number;
}

export interface SeedSyntheticCompetitionInput {
  readonly competitionId: string;
  readonly year: number;
  readonly title: string;
  readonly lifecycleState: CompetitionLifecycleState;
  readonly opensAt: string;
  readonly exclusiveCutoffAt: string;
  readonly revealsAt?: string | null;
  readonly settlementDate?: string | null;
  readonly isHistorical?: boolean;
  readonly createdAt: string;
  readonly participants: readonly SeedParticipantInput[];
  readonly questions: readonly SeedQuestionInput[];
}

/**
 * Seeds a synthetic competition, permanent user links, roster, and question set
 * inside a single D1 batch for local development and tests.
 * Never load real participant emails or unreleased live competition picks here.
 */
export async function seedSyntheticCompetition(
  db: D1Database,
  input: SeedSyntheticCompetitionInput,
): Promise<void> {
  const competitionId = validateScopedId(input.competitionId, "competitionId");
  const opensAt = validateIsoUtcMillisTimestamp(input.opensAt, "opensAt");
  const exclusiveCutoffAt = validateIsoUtcMillisTimestamp(
    input.exclusiveCutoffAt,
    "exclusiveCutoffAt",
  );
  const revealsAt =
    input.revealsAt !== undefined && input.revealsAt !== null
      ? validateIsoUtcMillisTimestamp(input.revealsAt, "revealsAt")
      : null;
  const createdAt = validateIsoUtcMillisTimestamp(input.createdAt, "createdAt");

  const statements: D1PreparedStatement[] = [
    db
      .prepare(
        `INSERT INTO competitions (
           id, year, title, lifecycle_state, opens_at, exclusive_cutoff_at,
           reveals_at, settlement_date, scoring_rules_json, is_historical,
           audit_head_seq, audit_head_event_id, audit_head_hash, created_at, updated_at
         ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, 0, NULL, 'GENESIS', ?, ?)`,
      )
      .bind(
        competitionId,
        input.year,
        input.title.trim(),
        input.lifecycleState,
        opensAt,
        exclusiveCutoffAt,
        revealsAt,
        input.settlementDate ?? null,
        input.isHistorical ? 1 : 0,
        createdAt,
        createdAt,
      ),
  ];

  for (const participant of input.participants) {
    const participantId = validateScopedId(participant.participantId, "participantId");
    const userId = validateScopedId(participant.userId ?? participantId, "userId");
    const role: RosterRole = participant.rosterRole ?? "participant";
    const email = participant.email ? participant.email.trim().toLowerCase() : null;

    statements.push(
      db
        .prepare(
          `INSERT OR IGNORE INTO users (
             id, display_name, full_name, email, email_opt_in, is_active, created_at, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
        )
        .bind(
          userId,
          participant.displayName.trim(),
          participant.fullName ?? null,
          email,
          participant.emailOptIn === false ? 0 : 1,
          participant.isActive === false ? 0 : 1,
          createdAt,
          createdAt,
        ),
    );

    statements.push(
      db
        .prepare(
          `INSERT INTO participants (
             competition_id, participant_id, user_id, display_name, roster_role, created_at
           ) VALUES (?, ?, ?, ?, ?, ?)`,
        )
        .bind(
          competitionId,
          participantId,
          userId,
          participant.displayName.trim(),
          role,
          createdAt,
        ),
    );
  }

  for (const question of input.questions) {
    const questionId = validateScopedId(question.questionId, "questionId");
    const cutoff =
      question.questionCutoffAt !== undefined && question.questionCutoffAt !== null
        ? validateIsoUtcMillisTimestamp(question.questionCutoffAt, "questionCutoffAt")
        : null;
    const configJson = canonicalJson(question.config ?? {});
    statements.push(
      db
        .prepare(
          `INSERT INTO questions (
             competition_id, question_id, prompt, question_type, config_json,
             question_cutoff_at, sort_order, created_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
        )
        .bind(
          competitionId,
          questionId,
          question.prompt.trim(),
          question.questionType,
          configJson,
          cutoff,
          question.sortOrder,
          createdAt,
        ),
    );
  }

  await db.batch(statements);
}
