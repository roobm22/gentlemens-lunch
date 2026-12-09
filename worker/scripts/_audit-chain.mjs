// Read-only audit-chain verification shared by restore-verify and the Forms importer.
// Replays one competition's audit events and checks sequence, hash links, event hashes, the
// prediction_versions each prediction event created, the competition head and every
// effective_predictions pointer. Returns a list of problems (ids and positions only, never values).
import crypto from "node:crypto";
import { canonicalJson, querySqlRows } from "./_db-cli.mjs";

const EXPECTED_ACTION_KIND = {
  "prediction.submitted": "submit",
  "prediction.revised": "revise",
  "prediction.withdrawn": "withdraw",
  "prediction.admin_repaired": "admin_repair",
  "prediction.admin_submitted": "admin_submit",
};

function sha256Hex(strOrBuf) {
  return crypto.createHash("sha256").update(strOrBuf).digest("hex");
}

export function computeAuditEventHash(row) {
  const payload = {
    domain: "gentlemens-lunch.audit-event.v1",
    schemaVersion: row.schema_version,
    id: row.id,
    competitionId: row.competition_id,
    sequenceNumber: row.sequence_number,
    actionType: row.action_type,
    actorId: row.actor_id,
    actorRole: row.actor_role,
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
  };
  if (row.identity_assurance && row.identity_assurance !== "legacy_unclassified") {
    payload.identityAssurance = row.identity_assurance;
  }
  return sha256Hex(canonicalJson(payload));
}

export function verifyCompetitionAuditChain(targetConfig, competitionId, externalHead = null) {
  const errors = [];
  const comp = querySqlRows(
    targetConfig,
    `SELECT id, audit_head_seq, audit_head_event_id, audit_head_hash FROM competitions WHERE id = '${competitionId.replace(/'/g, "''")}';`,
  )[0];
  if (!comp) {
    return [`Competition '${competitionId}' missing in restored DB.`];
  }

  const events = querySqlRows(
    targetConfig,
    `SELECT * FROM audit_events WHERE competition_id = '${competitionId.replace(/'/g, "''")}' ORDER BY sequence_number ASC;`,
  );
  const versions = querySqlRows(
    targetConfig,
    `SELECT * FROM prediction_versions WHERE competition_id = '${competitionId.replace(/'/g, "''")}' ORDER BY version_number ASC;`,
  );
  const effective = querySqlRows(
    targetConfig,
    `SELECT * FROM effective_predictions WHERE competition_id = '${competitionId.replace(/'/g, "''")}';`,
  );

  const versionsById = new Map(versions.map((v) => [v.id, v]));
  const matchedVersionIds = new Set();
  const replayed = new Map();
  let predEventCount = 0;

  let expectedSeq = 1;
  let expectedPrevId = null;
  let expectedPrevHash = "GENESIS";

  for (const row of events) {
    if (row.schema_version !== 1) errors.push(`Unsupported schema_version at seq ${row.sequence_number}`);
    if (row.sequence_number !== expectedSeq) errors.push(`Sequence gap at '${row.id}'`);
    if (row.previous_event_id !== expectedPrevId) errors.push(`Prev event ID mismatch at seq ${row.sequence_number}`);
    if (row.previous_event_hash !== expectedPrevHash) errors.push(`Prev hash mismatch at seq ${row.sequence_number}`);
    if (computeAuditEventHash(row) !== row.event_hash) errors.push(`Event hash mismatch at seq ${row.sequence_number}`);

    if (String(row.action_type).startsWith("prediction.")) {
      predEventCount += 1;
      const pv = versionsById.get(row.new_version_id);
      if (!pv) {
        errors.push(`Missing prediction_versions row '${row.new_version_id}'`);
      } else {
        matchedVersionIds.add(pv.id);
        const expectedKind = EXPECTED_ACTION_KIND[row.action_type];
        if (
          pv.audit_event_id !== row.id ||
          pv.value_json !== row.after_value_json ||
          pv.identity_assurance !== row.identity_assurance ||
          (expectedKind && pv.action_kind !== expectedKind)
        ) {
          errors.push(`prediction_versions '${pv.id}' diverges from audit_events '${row.id}'`);
        }
      }
      const key = `${row.participant_id}:${row.question_id}`;
      const existing = replayed.get(key);
      if (!existing) {
        replayed.set(key, {
          currentVersionNumber: row.new_version_number,
          currentVersionId: row.new_version_id,
          originalVersionId: row.new_version_id,
          lastAuditEventId: row.id,
        });
      } else {
        existing.currentVersionNumber = row.new_version_number;
        existing.currentVersionId = row.new_version_id;
        existing.lastAuditEventId = row.id;
      }
    }

    expectedSeq = row.sequence_number + 1;
    expectedPrevId = row.id;
    expectedPrevHash = row.event_hash;
  }

  if (versions.length !== predEventCount || matchedVersionIds.size !== versions.length) {
    errors.push(`prediction_versions count mismatch in '${competitionId}'`);
  }

  const last = events[events.length - 1];
  const expHeadSeq = last ? last.sequence_number : 0;
  const expHeadId = last ? last.id : null;
  const expHeadHash = last ? last.event_hash : "GENESIS";
  if (
    comp.audit_head_seq !== expHeadSeq ||
    comp.audit_head_event_id !== expHeadId ||
    comp.audit_head_hash !== expHeadHash
  ) {
    errors.push(`Competition audit head mismatch in '${competitionId}'`);
  }

  if (effective.length !== replayed.size) {
    errors.push(`Effective predictions count mismatch in '${competitionId}'`);
  }
  for (const eff of effective) {
    const rep = replayed.get(`${eff.participant_id}:${eff.question_id}`);
    if (
      !rep ||
      eff.current_version_number !== rep.currentVersionNumber ||
      eff.current_version_id !== rep.currentVersionId ||
      eff.original_version_id !== rep.originalVersionId ||
      eff.last_audit_event_id !== rep.lastAuditEventId
    ) {
      errors.push(`Effective prediction divergence for '${eff.participant_id}:${eff.question_id}'`);
    }
  }

  if (externalHead) {
    if (externalHead.sequenceNumber > events.length) {
      errors.push(
        `Checkpoint truncation in '${competitionId}': external seq ${externalHead.sequenceNumber} > restored ${events.length}.`,
      );
    } else {
      const anchored = events.find((e) => e.sequence_number === externalHead.sequenceNumber);
      if (!anchored || anchored.event_hash !== externalHead.eventHash) {
        errors.push(`External checkpoint mismatch for '${competitionId}' at seq ${externalHead.sequenceNumber}.`);
      }
    }
  }

  return errors;
}
