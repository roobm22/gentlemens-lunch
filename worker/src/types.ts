export type RuntimeEnvironment = "local_test" | "local_dev" | "staging" | "production";

export type CompetitionLifecycleState =
  | "draft"
  | "open"
  | "locked"
  | "revealed"
  | "settling"
  | "final";

export type ActorRole = "participant" | "admin" | "system";
export type RosterRole = "participant" | "admin";
export type MutatingActorRole = "participant" | "admin";

export type IdentityAssurance =
  | "self_selected"
  | "invitation_link"
  | "verified_operator"
  | "synthetic_local_test"
  | "historical_import"
  | "legacy_unclassified";

export type QuestionType = "winner_runnerup" | "exact" | "closest" | "ranking";
export type ClosestUnit = "usd" | "index" | "rate" | "pct" | "date";

export interface QuestionConfig {
  readonly name?: string;
  readonly group?: string;
  readonly choices?: readonly string[];
  readonly unit?: ClosestUnit;
  readonly items?: readonly string[];
  readonly points?: number | readonly number[];
  readonly settles?: string;
  readonly reference?: number;
  readonly referenceText?: string;
  readonly date?: string;
  readonly live?: Readonly<Record<string, unknown>>;
  /** Question-scoped answer aliases for scoring: canonical answer -> accepted variants. */
  readonly aliases?: Readonly<Record<string, readonly string[]>>;
}

export type PredictionAnswer =
  | { readonly kind: "text"; readonly value: string }
  | { readonly kind: "number"; readonly value: number }
  | { readonly kind: "date"; readonly value: string }
  | { readonly kind: "ranking"; readonly order: readonly string[] };

export type PredictionActionKind =
  | "submit"
  | "revise"
  | "withdraw"
  | "admin_repair"
  | "admin_submit";

export type AuditActionType =
  | "prediction.submitted"
  | "prediction.revised"
  | "prediction.withdrawn"
  | "prediction.admin_repaired"
  | "prediction.admin_submitted"
  | "competition.lifecycle_changed";

export interface UserRecord {
  readonly id: string;
  readonly displayName: string;
  readonly fullName: string | null;
  readonly email: string | null;
  readonly emailOptIn: boolean;
  readonly isActive: boolean;
  readonly createdAt: string;
  readonly updatedAt: string;
}

export interface CompetitionRecord {
  readonly id: string;
  readonly year: number;
  readonly title: string;
  readonly lifecycleState: CompetitionLifecycleState;
  readonly opensAt: string;
  readonly exclusiveCutoffAt: string;
  readonly revealsAt: string | null;
  readonly settlementDate: string | null;
  readonly scoringRulesJson: string;
  readonly isHistorical: boolean;
  readonly auditHeadSeq: number;
  readonly auditHeadEventId: string | null;
  readonly auditHeadHash: string;
  readonly createdAt: string;
  readonly updatedAt: string;
}

export interface ParticipantRecord {
  readonly competitionId: string;
  readonly participantId: string;
  readonly userId: string;
  readonly displayName: string;
  readonly rosterRole: RosterRole;
  readonly createdAt: string;
}

export interface PublicRosterEntry {
  readonly participantId: string;
  readonly displayName: string;
}

export interface QuestionRecord {
  readonly competitionId: string;
  readonly questionId: string;
  readonly prompt: string;
  readonly questionType: QuestionType;
  readonly config: QuestionConfig;
  readonly questionCutoffAt: string | null;
  readonly sortOrder: number;
  readonly createdAt: string;
}

export interface PredictionVersionRecord {
  readonly id: string;
  readonly competitionId: string;
  readonly participantId: string;
  readonly questionId: string;
  readonly versionNumber: number;
  readonly actionKind: PredictionActionKind;
  readonly answer: PredictionAnswer | null;
  readonly valueJson: string;
  readonly previousVersionId: string | null;
  readonly auditEventId: string;
  readonly createdAt: string;
  readonly createdByActorId: string;
  readonly createdByRole: MutatingActorRole;
  readonly identityAssurance: IdentityAssurance;
  readonly requestId: string;
}

export interface EffectivePredictionRecord {
  readonly competitionId: string;
  readonly participantId: string;
  readonly questionId: string;
  readonly currentVersionNumber: number;
  readonly currentVersionId: string;
  readonly originalVersionId: string;
  readonly lastAuditEventId: string;
  readonly updatedAt: string;
  readonly currentAnswer: PredictionAnswer | null;
  readonly currentActionKind: PredictionActionKind;
}

export interface AuditEventRecord {
  readonly id: string;
  readonly schemaVersion: 1;
  readonly competitionId: string;
  readonly sequenceNumber: number;
  readonly actionType: AuditActionType;
  readonly actorId: string;
  readonly actorRole: ActorRole;
  readonly identityAssurance: IdentityAssurance;
  readonly participantId: string | null;
  readonly questionId: string | null;
  readonly serverTimestamp: string;
  readonly previousVersionId: string | null;
  readonly newVersionId: string | null;
  readonly previousVersionNumber: number | null;
  readonly newVersionNumber: number | null;
  readonly beforeValueJson: string | null;
  readonly afterValueJson: string | null;
  readonly reason: string | null;
  readonly evidenceRef: string | null;
  readonly requestId: string;
  readonly idempotencyKey: string | null;
  readonly previousEventId: string | null;
  readonly previousEventHash: string;
  readonly eventHash: string;
}

export interface RedactedActivityEvent {
  readonly competitionId: string;
  readonly sequenceNumber: number;
  readonly actionType: AuditActionType;
  readonly actorId: string;
  readonly actorRole: ActorRole;
  readonly identityAssurance: IdentityAssurance;
  readonly participantId: string | null;
  readonly questionId: string | null;
  readonly serverTimestamp: string;
  readonly previousVersionNumber: number | null;
  readonly newVersionNumber: number | null;
}

export interface MutationReceipt {
  readonly competitionId: string;
  readonly participantId: string;
  readonly questionId: string;
  readonly actionKind: PredictionActionKind;
  readonly identityAssurance: IdentityAssurance;
  readonly versionId: string;
  readonly versionNumber: number;
  readonly previousVersionId: string | null;
  readonly previousVersionNumber: number;
  readonly originalVersionId: string;
  readonly auditEventId: string;
  readonly auditSequenceNumber: number;
  readonly auditEventHash: string;
  readonly requestId: string;
  readonly idempotencyKey: string;
  readonly serverTimestamp: string;
}

export interface MutationResult {
  readonly status: "committed" | "replayed";
  readonly receipt: MutationReceipt;
}

export interface PublicSubmissionConfirmation {
  readonly confirmationId: string;
  readonly competitionId: string;
  readonly participantId: string;
  readonly questionId: string;
  readonly operation: "recorded" | "withdrawn";
  readonly serverTimestamp: string;
  readonly idempotencyKey: string;
}

export interface PublicSingleSubmissionResult {
  readonly status: "committed" | "replayed";
  readonly confirmation: PublicSubmissionConfirmation;
}

export interface PublicBatchSubmissionResult {
  readonly status: "committed" | "replayed";
  readonly competitionId: string;
  readonly participantId: string;
  readonly idempotencyKey: string;
  readonly serverTimestamp: string;
  readonly confirmations: readonly PublicSubmissionConfirmation[];
}

export interface PublicCompetitionSummary {
  readonly id: string;
  readonly year: number;
  readonly title: string;
  readonly lifecycleState: CompetitionLifecycleState;
  readonly opensAt: string;
  readonly exclusiveCutoffAt: string;
  readonly revealsAt: string | null;
  readonly settlementDate: string | null;
  readonly isHistorical: boolean;
  readonly acceptingSubmissions: boolean;
  readonly predictionsRevealed: boolean;
  /** Present and true only while the SUBMISSIONS_PAUSED incident stop is active. */
  readonly submissionsPaused?: boolean;
}

export interface PublicQuestionSummary {
  readonly questionId: string;
  readonly prompt: string;
  readonly questionType: QuestionType;
  readonly config: QuestionConfig;
  readonly questionCutoffAt: string | null;
  readonly effectiveCutoffAt: string;
  readonly acceptingSubmissions: boolean;
  readonly sortOrder: number;
}

export interface PublicCompetitionDetail {
  readonly competition: PublicCompetitionSummary;
  readonly roster: readonly PublicRosterEntry[];
  readonly questions: readonly PublicQuestionSummary[];
}

export interface PublicRevealedPredictionEntry {
  readonly participantId: string;
  readonly displayName: string;
  readonly questionId: string;
  readonly answer: PredictionAnswer | null;
  readonly rawPick?: unknown;
  readonly pointsAwarded?: number;
}

export interface PublicRevealedPredictionsResponse {
  readonly competitionId: string;
  readonly revealed: true;
  readonly isHistorical: boolean;
  readonly predictions: readonly PublicRevealedPredictionEntry[];
}

export type HistoricalProvenance =
  | "full_season_record"
  | "champion_summary_only"
  | "partial_archive";

export interface PublicHistoricalStandingEntry {
  readonly participantId: string;
  readonly displayName: string;
  readonly finalRank: number;
  readonly totalPoints: number;
  readonly isChampion: boolean;
  readonly tiebreakNote: string | null;
  readonly provenance: HistoricalProvenance;
}

export interface PublicHistoricalChampionEntry {
  readonly participantId: string;
  readonly displayName: string;
  readonly winningPoints: number;
  readonly note: string | null;
  readonly provenance: HistoricalProvenance;
}

export interface PublicHistoricalResultEntry {
  readonly questionId: string;
  readonly status: "final" | "partial" | "unavailable";
  readonly result: Record<string, unknown>;
}

export interface PublicHistoricalResultsResponse {
  readonly competitionId: string;
  readonly year: number;
  readonly title: string;
  readonly champions: readonly PublicHistoricalChampionEntry[];
  readonly standings: readonly PublicHistoricalStandingEntry[];
  readonly results: readonly PublicHistoricalResultEntry[];
}

export interface Clock {
  nowIsoUtc(): string;
}

export interface IdGenerator {
  nextId(prefix: string): string;
}

export interface Env {
  readonly DB: D1Database;
  readonly ENVIRONMENT?: string;
  readonly ALLOWED_ORIGINS?: string;
  readonly INVITATION_EMAIL_ENABLED?: string;
  readonly INVITATION_OPERATOR_TOKEN?: string;
  readonly INVITATION_TOKEN_SECRET?: string;
  readonly RESEND_API_KEY?: string;
  /** "true" pauses every public prediction write (incident stop; see docs/operations-runbook.md). */
  readonly SUBMISSIONS_PAUSED?: string;
}
