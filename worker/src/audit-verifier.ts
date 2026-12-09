import { computeAuditEventHash } from "./canonical-hash.js";
import { MutationError } from "./errors.js";
import type {
  ActorRole,
  AuditActionType,
  IdentityAssurance,
  MutatingActorRole,
  PredictionActionKind,
} from "./types.js";
import { validateScopedId } from "./validation.js";

export interface ExternalAuditCheckpoint {
  readonly competitionId: string;
  readonly sequenceNumber: number;
  readonly eventHash: string;
}

export interface AuditChainVerificationResult {
  readonly valid: boolean;
  readonly competitionId: string;
  readonly eventCount: number;
  readonly headSequenceNumber: number;
  readonly headEventHash: string;
  readonly errors: readonly string[];
}

interface RawCompetitionHeadRow {
  readonly id: string;
  readonly audit_head_seq: number;
  readonly audit_head_event_id: string | null;
  readonly audit_head_hash: string;
}

interface RawAuditEventRow {
  readonly id: string;
  readonly schema_version: number;
  readonly competition_id: string;
  readonly sequence_number: number;
  readonly action_type: AuditActionType;
  readonly actor_id: string;
  readonly actor_role: ActorRole;
  readonly identity_assurance: IdentityAssurance;
  readonly participant_id: string | null;
  readonly question_id: string | null;
  readonly server_timestamp: string;
  readonly previous_version_id: string | null;
  readonly new_version_id: string | null;
  readonly previous_version_number: number | null;
  readonly new_version_number: number | null;
  readonly before_value_json: string | null;
  readonly after_value_json: string | null;
  readonly reason: string | null;
  readonly evidence_ref: string | null;
  readonly request_id: string;
  readonly idempotency_key: string | null;
  readonly previous_event_id: string | null;
  readonly previous_event_hash: string;
  readonly event_hash: string;
}

interface RawPredictionVersionRow {
  readonly id: string;
  readonly competition_id: string;
  readonly participant_id: string;
  readonly question_id: string;
  readonly version_number: number;
  readonly action_kind: PredictionActionKind;
  readonly value_json: string;
  readonly previous_version_id: string | null;
  readonly audit_event_id: string;
  readonly created_at: string;
  readonly created_by_actor_id: string;
  readonly created_by_role: MutatingActorRole;
  readonly identity_assurance: IdentityAssurance;
  readonly request_id: string;
}

interface RawEffectiveRow {
  readonly competition_id: string;
  readonly participant_id: string;
  readonly question_id: string;
  readonly current_version_number: number;
  readonly current_version_id: string;
  readonly original_version_id: string;
  readonly last_audit_event_id: string;
}

const EXPECTED_ACTION_KIND_BY_EVENT: Readonly<
  Record<
    Exclude<AuditActionType, "competition.lifecycle_changed">,
    PredictionActionKind
  >
> = {
  "prediction.submitted": "submit",
  "prediction.revised": "revise",
  "prediction.withdrawn": "withdraw",
  "prediction.admin_repaired": "admin_repair",
  "prediction.admin_submitted": "admin_submit",
};

function isValidRoleAssurancePair(role: ActorRole, assurance: IdentityAssurance): boolean {
  if (assurance === "legacy_unclassified") {
    return true;
  }
  switch (role) {
    case "participant":
      // `self_selected` stays valid: rows written before migration 0008 (and by any
      // Worker released before it) keep that value and are verified unchanged.
      return (
        assurance === "self_selected" ||
        assurance === "invitation_link" ||
        assurance === "synthetic_local_test" ||
        assurance === "historical_import"
      );
    case "admin":
      return assurance === "verified_operator" || assurance === "synthetic_local_test";
    case "system":
      return assurance === "verified_operator" || assurance === "historical_import";
  }
}

/**
 * Verifies hash-chain continuity, schema versions, identity provenance consistency,
 * 1-to-1 correspondence and exact equality between `audit_events` and `prediction_versions`,
 * competition head consistency, replay projection against `effective_predictions`,
 * and optional external checkpoint anchoring.
 *
 * Security boundary note: In-database hash links and SQLite triggers catch
 * application bugs and uncoordinated row edits, NOT a privileged database
 * operator who disables triggers and rewrites the chain. Detecting privileged
 * database rewrites requires passing an independently retained `checkpoint` (#28).
 */
export async function verifyCompetitionAuditChain(
  db: D1Database,
  rawCompetitionId: string,
  options?: { readonly checkpoint?: ExternalAuditCheckpoint },
): Promise<AuditChainVerificationResult> {
  const competitionId = validateScopedId(rawCompetitionId, "competitionId");
  const errors: string[] = [];

  const competition = await db
    .prepare(
      `SELECT id, audit_head_seq, audit_head_event_id, audit_head_hash
       FROM competitions
       WHERE id = ?`,
    )
    .bind(competitionId)
    .first<RawCompetitionHeadRow>();

  if (!competition) {
    throw new MutationError("NOT_FOUND", `Competition '${competitionId}' not found.`);
  }

  const [eventsResult, versionsResult, effectiveResult] = await Promise.all([
    db
      .prepare(
        `SELECT
           id, schema_version, competition_id, sequence_number, action_type,
           actor_id, actor_role, identity_assurance, participant_id, question_id,
           server_timestamp, previous_version_id, new_version_id,
           previous_version_number, new_version_number,
           before_value_json, after_value_json, reason, evidence_ref,
           request_id, idempotency_key, previous_event_id, previous_event_hash, event_hash
         FROM audit_events
         WHERE competition_id = ?
         ORDER BY sequence_number ASC`,
      )
      .bind(competitionId)
      .all<RawAuditEventRow>(),
    db
      .prepare(
        `SELECT
           id, competition_id, participant_id, question_id, version_number,
           action_kind, value_json, previous_version_id, audit_event_id,
           created_at, created_by_actor_id, created_by_role, identity_assurance, request_id
         FROM prediction_versions
         WHERE competition_id = ?
         ORDER BY version_number ASC`,
      )
      .bind(competitionId)
      .all<RawPredictionVersionRow>(),
    db
      .prepare(
        `SELECT
           competition_id, participant_id, question_id,
           current_version_number, current_version_id, original_version_id, last_audit_event_id
         FROM effective_predictions
         WHERE competition_id = ?`,
      )
      .bind(competitionId)
      .all<RawEffectiveRow>(),
  ]);

  const events = eventsResult.results;
  const predictionVersions = versionsResult.results;
  const versionsById = new Map<string, RawPredictionVersionRow>();
  for (const pv of predictionVersions) {
    versionsById.set(pv.id, pv);
  }

  interface ReplayedPointer {
    currentVersionNumber: number;
    currentVersionId: string;
    originalVersionId: string;
    lastAuditEventId: string;
    latestValueJson: string;
  }
  const replayedByTarget = new Map<string, ReplayedPointer>();
  const matchedVersionIds = new Set<string>();
  let predictionAuditEventsCount = 0;

  let expectedSeq = 1;
  let expectedPrevId: string | null = null;
  let expectedPrevHash = "GENESIS";

  for (const row of events) {
    if (row.schema_version !== 1) {
      errors.push(
        `Unsupported audit event schema_version '${row.schema_version}' at sequence ${row.sequence_number} (event '${row.id}'); expected 1.`,
      );
    }
    if (!isValidRoleAssurancePair(row.actor_role, row.identity_assurance)) {
      errors.push(
        `Invalid actor_role/identity_assurance combination ('${row.actor_role}' / '${row.identity_assurance}') at sequence ${row.sequence_number} (event '${row.id}').`,
      );
    }
    if (row.sequence_number !== expectedSeq) {
      errors.push(
        `Sequence gap or duplicate at event '${row.id}': expected sequence ${expectedSeq}, found ${row.sequence_number}.`,
      );
    }
    if (row.previous_event_id !== expectedPrevId) {
      errors.push(
        `Predecessor ID mismatch at sequence ${row.sequence_number}: expected '${expectedPrevId ?? "null"}', found '${row.previous_event_id ?? "null"}'.`,
      );
    }
    if (row.previous_event_hash !== expectedPrevHash) {
      errors.push(
        `Predecessor hash mismatch at sequence ${row.sequence_number}: expected '${expectedPrevHash}', found '${row.previous_event_hash}'.`,
      );
    }

    const recomputedHash = await computeAuditEventHash({
      schemaVersion: 1,
      id: row.id,
      competitionId: row.competition_id,
      sequenceNumber: row.sequence_number,
      actionType: row.action_type,
      actorId: row.actor_id,
      actorRole: row.actor_role,
      identityAssurance: row.identity_assurance,
      participantId: row.participant_id,
      questionId: row.question_id,
      serverTimestamp: row.server_timestamp,
      previousVersionId: row.previous_version_id,
      newVersionId: row.new_version_id,
      previousVersionNumber: row.previous_version_number,
      newVersionNumber: row.new_version_number,
      beforeValueJson: row.before_value_json,
      afterValueJson: row.after_value_json,
      reason: row.reason,
      evidenceRef: row.evidence_ref,
      requestId: row.request_id,
      idempotencyKey: row.idempotency_key,
      previousEventId: row.previous_event_id,
      previousEventHash: row.previous_event_hash,
    });

    if (recomputedHash !== row.event_hash) {
      errors.push(
        `Event hash digest mismatch at sequence ${row.sequence_number} (event '${row.id}').`,
      );
    }

    if (row.action_type.startsWith("prediction.")) {
      predictionAuditEventsCount += 1;

      if (
        !row.participant_id ||
        !row.question_id ||
        !row.new_version_id ||
        row.new_version_number === null ||
        row.previous_version_number === null ||
        row.after_value_json === null
      ) {
        errors.push(`Incomplete prediction event metadata at sequence ${row.sequence_number}.`);
      } else {
        const pv = versionsById.get(row.new_version_id);
        if (!pv) {
          errors.push(
            `Missing prediction_versions row '${row.new_version_id}' referenced by audit event '${row.id}' (sequence ${row.sequence_number}).`,
          );
        } else {
          matchedVersionIds.add(pv.id);

          const expectedActionKind =
            EXPECTED_ACTION_KIND_BY_EVENT[
              row.action_type as Exclude<AuditActionType, "competition.lifecycle_changed">
            ];

          if (
            pv.audit_event_id !== row.id ||
            pv.competition_id !== row.competition_id ||
            pv.participant_id !== row.participant_id ||
            pv.question_id !== row.question_id ||
            pv.version_number !== row.new_version_number ||
            pv.previous_version_id !== row.previous_version_id ||
            pv.value_json !== row.after_value_json ||
            pv.created_at !== row.server_timestamp ||
            pv.created_by_actor_id !== row.actor_id ||
            pv.created_by_role !== row.actor_role ||
            pv.identity_assurance !== row.identity_assurance ||
            pv.request_id !== row.request_id ||
            pv.action_kind !== expectedActionKind
          ) {
            errors.push(
              `Prediction version '${pv.id}' diverges from audit event '${row.id}' (sequence ${row.sequence_number}).`,
            );
          }

          if (pv.previous_version_id !== null) {
            const prevPv = versionsById.get(pv.previous_version_id);
            if (!prevPv || prevPv.value_json !== row.before_value_json) {
              errors.push(
                `Predecessor prediction version '${pv.previous_version_id}' does not match before_value_json on audit event '${row.id}'.`,
              );
            }
          }
        }

        const key = `${row.participant_id}:${row.question_id}`;
        const existing = replayedByTarget.get(key);
        if (!existing) {
          if (row.previous_version_number !== 0 || row.new_version_number !== 1) {
            errors.push(
              `First prediction event for '${key}' at sequence ${row.sequence_number} did not start at 0 -> 1.`,
            );
          }
          replayedByTarget.set(key, {
            currentVersionNumber: row.new_version_number,
            currentVersionId: row.new_version_id,
            originalVersionId: row.new_version_id,
            lastAuditEventId: row.id,
            latestValueJson: row.after_value_json,
          });
        } else {
          if (
            row.previous_version_number !== existing.currentVersionNumber ||
            row.new_version_number !== existing.currentVersionNumber + 1 ||
            row.previous_version_id !== existing.currentVersionId ||
            row.before_value_json !== existing.latestValueJson
          ) {
            errors.push(
              `Prediction version chain discontinuity for '${key}' at sequence ${row.sequence_number}.`,
            );
          }
          existing.currentVersionNumber = row.new_version_number;
          existing.currentVersionId = row.new_version_id;
          existing.lastAuditEventId = row.id;
          existing.latestValueJson = row.after_value_json;
        }
      }
    }

    expectedSeq = row.sequence_number + 1;
    expectedPrevId = row.id;
    expectedPrevHash = row.event_hash;
  }

  if (predictionVersions.length !== predictionAuditEventsCount) {
    errors.push(
      `Prediction version count (${predictionVersions.length}) does not match prediction audit event count (${predictionAuditEventsCount}).`,
    );
  }

  for (const pv of predictionVersions) {
    if (!matchedVersionIds.has(pv.id)) {
      errors.push(
        `Orphan or unlinked prediction_versions row '${pv.id}' has no matching prediction audit event.`,
      );
    }
  }

  const lastEvent = events.length > 0 ? events[events.length - 1] : undefined;
  const expectedHeadSeq = lastEvent ? lastEvent.sequence_number : 0;
  const expectedHeadEventId = lastEvent ? lastEvent.id : null;
  const expectedHeadHash = lastEvent ? lastEvent.event_hash : "GENESIS";

  if (
    competition.audit_head_seq !== expectedHeadSeq ||
    competition.audit_head_event_id !== expectedHeadEventId ||
    competition.audit_head_hash !== expectedHeadHash
  ) {
    errors.push(
      `Competition audit head (${competition.audit_head_seq}, '${competition.audit_head_hash}') does not match tail event (${expectedHeadSeq}, '${expectedHeadHash}').`,
    );
  }

  if (effectiveResult.results.length !== replayedByTarget.size) {
    errors.push(
      `Effective prediction count (${effectiveResult.results.length}) does not match replayed audit target count (${replayedByTarget.size}).`,
    );
  }

  for (const eff of effectiveResult.results) {
    const key = `${eff.participant_id}:${eff.question_id}`;
    const replayed = replayedByTarget.get(key);
    if (!replayed) {
      errors.push(`Effective prediction '${key}' has no corresponding audit history.`);
      continue;
    }
    if (
      eff.current_version_number !== replayed.currentVersionNumber ||
      eff.current_version_id !== replayed.currentVersionId ||
      eff.original_version_id !== replayed.originalVersionId ||
      eff.last_audit_event_id !== replayed.lastAuditEventId
    ) {
      errors.push(
        `Effective prediction '${key}' diverges from replayed audit history.`,
      );
    }
  }

  if (options?.checkpoint) {
    const cp = options.checkpoint;
    if (cp.competitionId !== competitionId) {
      errors.push(
        `Checkpoint competition '${cp.competitionId}' does not match verified competition '${competitionId}'.`,
      );
    } else if (cp.sequenceNumber > events.length || cp.sequenceNumber < 1) {
      errors.push(
        `Audit chain truncated or missing checkpoint sequence ${cp.sequenceNumber} (chain has ${events.length} events).`,
      );
    } else {
      const anchored = events.find((e) => e.sequence_number === cp.sequenceNumber);
      if (!anchored || anchored.event_hash !== cp.eventHash) {
        errors.push(
          `Checkpoint mismatch at sequence ${cp.sequenceNumber}: database hash does not match external witness digest.`,
        );
      }
    }
  }

  return {
    valid: errors.length === 0,
    competitionId,
    eventCount: events.length,
    headSequenceNumber: competition.audit_head_seq,
    headEventHash: competition.audit_head_hash,
    errors,
  };
}
