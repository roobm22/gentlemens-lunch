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

export type QuestionType = "winner_runnerup" | "exact" | "closest" | "ranking";
export type ClosestUnit = "usd" | "index" | "rate" | "date";

export interface QuestionConfig {
  readonly choices?: readonly string[];
  readonly unit?: ClosestUnit;
  readonly items?: readonly string[];
  readonly points?: number | readonly number[];
}

export type PredictionAnswer =
  | { readonly kind: "text"; readonly value: string }
  | { readonly kind: "number"; readonly value: number }
  | { readonly kind: "date"; readonly value: string }
  | { readonly kind: "ranking"; readonly order: readonly string[] };

export type PredictionActionKind = "submit" | "revise" | "withdraw" | "admin_repair";

export type AuditActionType =
  | "prediction.submitted"
  | "prediction.revised"
  | "prediction.withdrawn"
  | "prediction.admin_repaired"
  | "competition.lifecycle_changed";

export interface CompetitionRecord {
  readonly id: string;
  readonly year: number;
  readonly title: string;
  readonly lifecycleState: CompetitionLifecycleState;
  readonly opensAt: string;
  readonly exclusiveCutoffAt: string;
  readonly auditHeadSeq: number;
  readonly auditHeadEventId: string | null;
  readonly auditHeadHash: string;
  readonly createdAt: string;
  readonly updatedAt: string;
}

export interface ParticipantRecord {
  readonly competitionId: string;
  readonly participantId: string;
  readonly displayName: string;
  readonly rosterRole: RosterRole;
  readonly createdAt: string;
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

export interface Clock {
  nowIsoUtc(): string;
}

export interface IdGenerator {
  nextId(prefix: string): string;
}

export interface Env {
  readonly DB: D1Database;
  readonly ENVIRONMENT?: string;
}
