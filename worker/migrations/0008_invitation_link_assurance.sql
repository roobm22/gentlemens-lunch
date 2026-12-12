-- Migration 0008: Distinct identity assurance level for invitation-link writes (issue #63).
-- Adds 'invitation_link' to the identity_assurance CHECK constraints on audit_events and
-- prediction_versions and to the participant branch of trg_audit_events_validate_identity_assurance.
-- 'self_selected' stays valid, so existing rows keep their recorded value and a Worker that still
-- writes 'self_selected' keeps working; nothing is reinterpreted or backfilled.
--
-- SQLite cannot ALTER a CHECK constraint in place and D1 does not permit writable_schema, so this
-- repeats the 0007 rebuild (applied in production on 2026-12-09) with the same statements in the
-- same order. Rows are copied verbatim (every column, including event_hash and previous_event_hash)
-- from staging snapshots, so the audit hash chain verifies unchanged. The UPDATE in step 3 only
-- breaks the audit_events <-> prediction_versions RESTRICT cycle on the old table, which is dropped
-- immediately afterwards; restored rows come from the snapshot taken in step 1. Indexes and all
-- triggers on the four rebuilt tables (and trg_competitions_validate_audit_head) are recreated.
-- Uses PRAGMA defer_foreign_keys = ON inside the migration transaction, as 0007 does.

PRAGMA defer_foreign_keys = ON;

-- 1. Snapshot all existing rows verbatim into unconstrained staging tables.
CREATE TABLE _mig0008_audit_events AS SELECT * FROM audit_events;
CREATE TABLE _mig0008_prediction_versions AS SELECT * FROM prediction_versions;
CREATE TABLE _mig0008_effective_predictions AS SELECT * FROM effective_predictions;
CREATE TABLE _mig0008_idempotency_records AS SELECT * FROM idempotency_records;

-- 2. Drop triggers that guard or reference the rebuilt tables during this transaction.
DROP TRIGGER trg_competitions_validate_audit_head;
DROP TRIGGER trg_effective_predictions_validate_insert;
DROP TRIGGER trg_effective_predictions_validate_update;
DROP TRIGGER trg_effective_predictions_no_delete;
DROP TRIGGER trg_idempotency_records_no_update;
DROP TRIGGER trg_idempotency_records_no_delete;
DROP TRIGGER trg_prediction_versions_no_update;
DROP TRIGGER trg_prediction_versions_no_delete;
DROP TRIGGER trg_prediction_versions_validate_insert;
DROP TRIGGER trg_prediction_versions_validate_phase3;
DROP TRIGGER trg_audit_events_no_update;
DROP TRIGGER trg_audit_events_no_delete;
DROP TRIGGER trg_audit_events_validate_chain;
DROP TRIGGER trg_audit_events_validate_identity_assurance;

-- 3. Drop old tables in child-before-parent order after breaking the mutual
--    audit_events.previous_version_id -> prediction_versions.id ON DELETE RESTRICT cycle.
DROP TABLE effective_predictions;
DROP TABLE idempotency_records;
UPDATE audit_events
SET action_type = 'competition.lifecycle_changed',
    previous_version_id = NULL,
    previous_version_number = NULL,
    new_version_id = NULL,
    new_version_number = NULL,
    before_value_json = NULL,
    after_value_json = NULL
WHERE previous_version_id IS NOT NULL;
DROP TABLE prediction_versions;
DROP TABLE audit_events;

-- 4. Recreate the four tables. Only change: the identity_assurance CHECK lists on audit_events
--    and prediction_versions gain 'invitation_link'. Every other definition is identical to 0007.
CREATE TABLE audit_events (
  id TEXT PRIMARY KEY CHECK (length(trim(id)) > 0 AND length(id) <= 96),
  schema_version INTEGER NOT NULL DEFAULT 1 CHECK (schema_version = 1),
  competition_id TEXT NOT NULL,
  sequence_number INTEGER NOT NULL CHECK (sequence_number >= 1),
  action_type TEXT NOT NULL CHECK (
    action_type IN (
      'prediction.submitted',
      'prediction.revised',
      'prediction.withdrawn',
      'prediction.admin_repaired',
      'prediction.admin_submitted',
      'competition.lifecycle_changed'
    )
  ),
  actor_id TEXT NOT NULL CHECK (length(trim(actor_id)) > 0 AND length(actor_id) <= 64),
  actor_role TEXT NOT NULL CHECK (actor_role IN ('participant', 'admin', 'system')),
  participant_id TEXT,
  question_id TEXT,
  server_timestamp TEXT NOT NULL CHECK (
    length(server_timestamp) = 24
    AND strftime('%Y-%m-%dT%H:%M:%fZ', server_timestamp) = server_timestamp
  ),
  previous_version_id TEXT,
  new_version_id TEXT,
  previous_version_number INTEGER CHECK (previous_version_number IS NULL OR previous_version_number >= 0),
  new_version_number INTEGER CHECK (new_version_number IS NULL OR new_version_number >= 1),
  before_value_json TEXT CHECK (before_value_json IS NULL OR json_valid(before_value_json)),
  after_value_json TEXT CHECK (after_value_json IS NULL OR json_valid(after_value_json)),
  reason TEXT,
  evidence_ref TEXT,
  request_id TEXT NOT NULL CHECK (length(trim(request_id)) > 0 AND length(request_id) <= 96),
  idempotency_key TEXT CHECK (idempotency_key IS NULL OR (length(trim(idempotency_key)) > 0 AND length(idempotency_key) <= 128)),
  previous_event_id TEXT,
  previous_event_hash TEXT NOT NULL,
  event_hash TEXT NOT NULL CHECK (
    length(event_hash) = 64 AND trim(event_hash, '0123456789abcdef') = ''
  ),
  identity_assurance TEXT NOT NULL DEFAULT 'legacy_unclassified' CHECK (
    identity_assurance IN (
      'self_selected',
      'invitation_link',
      'verified_operator',
      'synthetic_local_test',
      'historical_import',
      'legacy_unclassified'
    )
  ),
  UNIQUE (competition_id, sequence_number),
  UNIQUE (competition_id, event_hash),
  CHECK (
    (sequence_number = 1 AND previous_event_id IS NULL AND previous_event_hash = 'GENESIS')
    OR (
      sequence_number > 1
      AND previous_event_id IS NOT NULL
      AND length(previous_event_hash) = 64
      AND trim(previous_event_hash, '0123456789abcdef') = ''
    )
  ),
  CHECK (
    action_type NOT LIKE 'prediction.%'
    OR (
      participant_id IS NOT NULL
      AND question_id IS NOT NULL
      AND new_version_id IS NOT NULL
      AND previous_version_number IS NOT NULL
      AND new_version_number IS NOT NULL
      AND new_version_number = previous_version_number + 1
      AND (
        (previous_version_number = 0 AND previous_version_id IS NULL AND before_value_json IS NULL)
        OR (previous_version_number >= 1 AND previous_version_id IS NOT NULL AND before_value_json IS NOT NULL)
      )
      AND after_value_json IS NOT NULL
    )
  ),
  CHECK (
    action_type != 'prediction.admin_repaired'
    OR (
      actor_role = 'admin'
      AND actor_id != participant_id
      AND previous_version_number >= 1
      AND length(trim(COALESCE(reason, ''))) > 0
      AND length(trim(COALESCE(evidence_ref, ''))) > 0
    )
  ),
  CHECK (
    action_type != 'prediction.admin_submitted'
    OR (
      actor_role = 'admin'
      AND actor_id != participant_id
      AND previous_version_number = 0
      AND new_version_number = 1
      AND after_value_json != 'null'
      AND length(trim(COALESCE(reason, ''))) > 0
      AND length(trim(COALESCE(evidence_ref, ''))) > 0
    )
  ),
  CHECK (
    instr(lower(COALESCE(before_value_json, '')), 'claim_code') = 0
    AND instr(lower(COALESCE(before_value_json, '')), 'claimcode') = 0
    AND instr(lower(COALESCE(before_value_json, '')), 'session_secret') = 0
    AND instr(lower(COALESCE(before_value_json, '')), 'sessionsecret') = 0
    AND instr(lower(COALESCE(before_value_json, '')), 'session_token') = 0
    AND instr(lower(COALESCE(before_value_json, '')), 'sessiontoken') = 0
    AND instr(lower(COALESCE(before_value_json, '')), 'private_key') = 0
    AND instr(lower(COALESCE(before_value_json, '')), 'password') = 0
    AND instr(lower(COALESCE(after_value_json, '')), 'claim_code') = 0
    AND instr(lower(COALESCE(after_value_json, '')), 'claimcode') = 0
    AND instr(lower(COALESCE(after_value_json, '')), 'session_secret') = 0
    AND instr(lower(COALESCE(after_value_json, '')), 'sessionsecret') = 0
    AND instr(lower(COALESCE(after_value_json, '')), 'session_token') = 0
    AND instr(lower(COALESCE(after_value_json, '')), 'sessiontoken') = 0
    AND instr(lower(COALESCE(after_value_json, '')), 'private_key') = 0
    AND instr(lower(COALESCE(after_value_json, '')), 'password') = 0
    AND instr(lower(COALESCE(reason, '')), 'claim_code') = 0
    AND instr(lower(COALESCE(reason, '')), 'session_secret') = 0
    AND instr(lower(COALESCE(reason, '')), 'session_token') = 0
    AND instr(lower(COALESCE(evidence_ref, '')), 'claim_code') = 0
    AND instr(lower(COALESCE(evidence_ref, '')), 'session_secret') = 0
    AND instr(lower(COALESCE(evidence_ref, '')), 'session_token') = 0
  ),
  FOREIGN KEY (competition_id) REFERENCES competitions(id) ON DELETE RESTRICT,
  FOREIGN KEY (previous_version_id) REFERENCES prediction_versions(id) ON DELETE RESTRICT,
  FOREIGN KEY (previous_event_id) REFERENCES audit_events(id) ON DELETE RESTRICT
) STRICT;

CREATE TABLE prediction_versions (
  id TEXT PRIMARY KEY CHECK (length(trim(id)) > 0 AND length(id) <= 96),
  competition_id TEXT NOT NULL,
  participant_id TEXT NOT NULL,
  question_id TEXT NOT NULL,
  version_number INTEGER NOT NULL CHECK (version_number >= 1),
  action_kind TEXT NOT NULL CHECK (
    action_kind IN ('submit', 'revise', 'withdraw', 'admin_repair', 'admin_submit')
  ),
  value_json TEXT NOT NULL CHECK (
    json_valid(value_json)
    AND instr(lower(value_json), 'claim_code') = 0
    AND instr(lower(value_json), 'claimcode') = 0
    AND instr(lower(value_json), 'session_secret') = 0
    AND instr(lower(value_json), 'sessionsecret') = 0
    AND instr(lower(value_json), 'session_token') = 0
    AND instr(lower(value_json), 'sessiontoken') = 0
    AND instr(lower(value_json), 'private_key') = 0
    AND instr(lower(value_json), 'password') = 0
  ),
  previous_version_id TEXT,
  audit_event_id TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL CHECK (
    length(created_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', created_at) = created_at
  ),
  created_by_actor_id TEXT NOT NULL CHECK (length(trim(created_by_actor_id)) > 0),
  created_by_role TEXT NOT NULL CHECK (created_by_role IN ('participant', 'admin')),
  request_id TEXT NOT NULL CHECK (length(trim(request_id)) > 0 AND length(request_id) <= 96),
  identity_assurance TEXT NOT NULL DEFAULT 'legacy_unclassified' CHECK (
    identity_assurance IN (
      'self_selected',
      'invitation_link',
      'verified_operator',
      'synthetic_local_test',
      'historical_import',
      'legacy_unclassified'
    )
  ),
  UNIQUE (competition_id, participant_id, question_id, version_number),
  UNIQUE (competition_id, participant_id, question_id, id),
  CHECK (
    (version_number = 1 AND previous_version_id IS NULL AND action_kind IN ('submit', 'admin_submit'))
    OR (version_number > 1 AND previous_version_id IS NOT NULL AND action_kind IN ('revise', 'withdraw', 'admin_repair'))
  ),
  CHECK (
    (action_kind = 'withdraw' AND value_json = 'null')
    OR (action_kind IN ('submit', 'revise', 'admin_submit') AND value_json != 'null')
    OR (action_kind = 'admin_repair')
  ),
  CHECK (
    (action_kind IN ('admin_repair', 'admin_submit') AND created_by_role = 'admin' AND created_by_actor_id != participant_id)
    OR (action_kind NOT IN ('admin_repair', 'admin_submit') AND created_by_role = 'participant' AND created_by_actor_id = participant_id)
  ),
  FOREIGN KEY (competition_id, participant_id) REFERENCES participants(competition_id, participant_id) ON DELETE RESTRICT,
  FOREIGN KEY (competition_id, question_id) REFERENCES questions(competition_id, question_id) ON DELETE RESTRICT,
  FOREIGN KEY (previous_version_id) REFERENCES prediction_versions(id) ON DELETE RESTRICT,
  FOREIGN KEY (audit_event_id) REFERENCES audit_events(id) ON DELETE RESTRICT
) STRICT;

CREATE TABLE effective_predictions (
  competition_id TEXT NOT NULL,
  participant_id TEXT NOT NULL,
  question_id TEXT NOT NULL,
  current_version_number INTEGER NOT NULL CHECK (current_version_number >= 1),
  current_version_id TEXT NOT NULL,
  original_version_id TEXT NOT NULL,
  last_audit_event_id TEXT NOT NULL UNIQUE,
  updated_at TEXT NOT NULL CHECK (
    length(updated_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', updated_at) = updated_at
  ),
  PRIMARY KEY (competition_id, participant_id, question_id),
  FOREIGN KEY (competition_id, participant_id, question_id, current_version_id)
    REFERENCES prediction_versions(competition_id, participant_id, question_id, id) ON DELETE RESTRICT,
  FOREIGN KEY (competition_id, participant_id, question_id, original_version_id)
    REFERENCES prediction_versions(competition_id, participant_id, question_id, id) ON DELETE RESTRICT,
  FOREIGN KEY (last_audit_event_id) REFERENCES audit_events(id) ON DELETE RESTRICT
) STRICT;

CREATE TABLE idempotency_records (
  competition_id TEXT NOT NULL,
  actor_id TEXT NOT NULL CHECK (length(trim(actor_id)) > 0 AND length(actor_id) <= 64),
  idempotency_key TEXT NOT NULL CHECK (length(trim(idempotency_key)) > 0 AND length(idempotency_key) <= 128),
  request_id TEXT NOT NULL CHECK (length(trim(request_id)) > 0 AND length(request_id) <= 96),
  request_fingerprint TEXT NOT NULL CHECK (
    length(request_fingerprint) = 64 AND trim(request_fingerprint, '0123456789abcdef') = ''
  ),
  action_kind TEXT NOT NULL CHECK (
    action_kind IN ('submit', 'revise', 'withdraw', 'admin_repair', 'admin_submit')
  ),
  participant_id TEXT NOT NULL,
  question_id TEXT NOT NULL,
  resulting_version_id TEXT NOT NULL UNIQUE,
  resulting_version_number INTEGER NOT NULL CHECK (resulting_version_number >= 1),
  audit_event_id TEXT NOT NULL UNIQUE,
  recorded_at TEXT NOT NULL CHECK (
    length(recorded_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', recorded_at) = recorded_at
  ),
  PRIMARY KEY (competition_id, actor_id, idempotency_key),
  UNIQUE (competition_id, actor_id, request_id),
  FOREIGN KEY (competition_id, participant_id) REFERENCES participants(competition_id, participant_id) ON DELETE RESTRICT,
  FOREIGN KEY (competition_id, question_id) REFERENCES questions(competition_id, question_id) ON DELETE RESTRICT,
  FOREIGN KEY (resulting_version_id) REFERENCES prediction_versions(id) ON DELETE RESTRICT,
  FOREIGN KEY (audit_event_id) REFERENCES audit_events(id) ON DELETE RESTRICT
) STRICT;

-- 5. Restore all rows verbatim from staging snapshots (ordered cleanly).
INSERT INTO audit_events (
  id, schema_version, competition_id, sequence_number, action_type,
  actor_id, actor_role, participant_id, question_id, server_timestamp,
  previous_version_id, new_version_id, previous_version_number, new_version_number,
  before_value_json, after_value_json, reason, evidence_ref, request_id,
  idempotency_key, previous_event_id, previous_event_hash, event_hash, identity_assurance
)
SELECT
  id, schema_version, competition_id, sequence_number, action_type,
  actor_id, actor_role, participant_id, question_id, server_timestamp,
  previous_version_id, new_version_id, previous_version_number, new_version_number,
  before_value_json, after_value_json, reason, evidence_ref, request_id,
  idempotency_key, previous_event_id, previous_event_hash, event_hash, identity_assurance
FROM _mig0008_audit_events
ORDER BY competition_id ASC, sequence_number ASC;

INSERT INTO prediction_versions (
  id, competition_id, participant_id, question_id, version_number,
  action_kind, value_json, previous_version_id, audit_event_id,
  created_at, created_by_actor_id, created_by_role, request_id, identity_assurance
)
SELECT
  id, competition_id, participant_id, question_id, version_number,
  action_kind, value_json, previous_version_id, audit_event_id,
  created_at, created_by_actor_id, created_by_role, request_id, identity_assurance
FROM _mig0008_prediction_versions
ORDER BY competition_id ASC, version_number ASC;

INSERT INTO effective_predictions (
  competition_id, participant_id, question_id,
  current_version_number, current_version_id, original_version_id,
  last_audit_event_id, updated_at
)
SELECT
  competition_id, participant_id, question_id,
  current_version_number, current_version_id, original_version_id,
  last_audit_event_id, updated_at
FROM _mig0008_effective_predictions;

INSERT INTO idempotency_records (
  competition_id, actor_id, idempotency_key, request_id,
  request_fingerprint, action_kind, participant_id, question_id,
  resulting_version_id, resulting_version_number, audit_event_id, recorded_at
)
SELECT
  competition_id, actor_id, idempotency_key, request_id,
  request_fingerprint, action_kind, participant_id, question_id,
  resulting_version_id, resulting_version_number, audit_event_id, recorded_at
FROM _mig0008_idempotency_records;

-- 6. Drop staging snapshots.
DROP TABLE _mig0008_idempotency_records;
DROP TABLE _mig0008_effective_predictions;
DROP TABLE _mig0008_prediction_versions;
DROP TABLE _mig0008_audit_events;

-- 7. Recreate indexes.
CREATE INDEX idx_prediction_versions_lookup
  ON prediction_versions(competition_id, participant_id, question_id, version_number);

CREATE INDEX idx_effective_predictions_competition_question
  ON effective_predictions(competition_id, question_id);

CREATE INDEX idx_audit_events_competition_seq
  ON audit_events(competition_id, sequence_number);

CREATE INDEX idx_audit_events_target
  ON audit_events(competition_id, participant_id, question_id, sequence_number);

-- 8. Recreate all triggers exactly as 0007 left them. Only change: the participant branch of
--    trg_audit_events_validate_identity_assurance also accepts 'invitation_link'.
CREATE TRIGGER trg_prediction_versions_no_update
BEFORE UPDATE ON prediction_versions
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_RECORD: prediction_versions cannot be updated');
END;

CREATE TRIGGER trg_prediction_versions_no_delete
BEFORE DELETE ON prediction_versions
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_RECORD: prediction_versions cannot be deleted');
END;

CREATE TRIGGER trg_prediction_versions_validate_insert
BEFORE INSERT ON prediction_versions
BEGIN
  SELECT CASE
    WHEN NOT EXISTS (
      SELECT 1 FROM audit_events ae
      WHERE ae.id = NEW.audit_event_id
        AND ae.schema_version = 1
        AND ae.competition_id = NEW.competition_id
        AND ae.participant_id = NEW.participant_id
        AND ae.question_id = NEW.question_id
        AND ae.actor_id = NEW.created_by_actor_id
        AND ae.actor_role = NEW.created_by_role
        AND ae.server_timestamp = NEW.created_at
        AND ae.request_id = NEW.request_id
        AND ae.new_version_id = NEW.id
        AND ae.new_version_number = NEW.version_number
        AND ae.previous_version_number = NEW.version_number - 1
        AND COALESCE(ae.previous_version_id, '') = COALESCE(NEW.previous_version_id, '')
        AND ae.after_value_json = NEW.value_json
        AND (
          (NEW.action_kind = 'submit' AND ae.action_type = 'prediction.submitted')
          OR (NEW.action_kind = 'revise' AND ae.action_type = 'prediction.revised')
          OR (NEW.action_kind = 'withdraw' AND ae.action_type = 'prediction.withdrawn')
          OR (NEW.action_kind = 'admin_repair' AND ae.action_type = 'prediction.admin_repaired')
          OR (NEW.action_kind = 'admin_submit' AND ae.action_type = 'prediction.admin_submitted')
        )
        AND (
          (NEW.version_number = 1 AND ae.previous_version_id IS NULL AND ae.before_value_json IS NULL)
          OR (
            NEW.version_number > 1
            AND ae.previous_version_id IS NOT NULL
            AND ae.before_value_json = (
              SELECT pv.value_json FROM prediction_versions pv
              WHERE pv.id = NEW.previous_version_id
                AND pv.competition_id = NEW.competition_id
                AND pv.participant_id = NEW.participant_id
                AND pv.question_id = NEW.question_id
                AND pv.version_number = NEW.version_number - 1
            )
          )
        )
    ) THEN RAISE(ABORT, 'MISSING_OR_MISMATCHED_AUDIT_EVENT: prediction_versions row must exactly match its audit_events record')
    WHEN NOT EXISTS (
      SELECT 1 FROM competitions c
      JOIN audit_events ae ON ae.id = NEW.audit_event_id
      WHERE c.id = NEW.competition_id
        AND c.audit_head_event_id = NEW.audit_event_id
        AND c.audit_head_seq = ae.sequence_number
        AND c.audit_head_hash = ae.event_hash
    ) THEN RAISE(ABORT, 'AUDIT_HEAD_NOT_ADVANCED: competition audit head must advance to matching audit_event_id')
    WHEN NEW.version_number = 1 AND EXISTS (
      SELECT 1 FROM effective_predictions
      WHERE competition_id = NEW.competition_id
        AND participant_id = NEW.participant_id
        AND question_id = NEW.question_id
    ) THEN RAISE(ABORT, 'STALE_VERSION: initial submission rejected because an effective prediction already exists')
    WHEN NEW.version_number > 1 AND NOT EXISTS (
      SELECT 1 FROM effective_predictions
      WHERE competition_id = NEW.competition_id
        AND participant_id = NEW.participant_id
        AND question_id = NEW.question_id
        AND current_version_number = NEW.version_number - 1
        AND current_version_id = NEW.previous_version_id
    ) THEN RAISE(ABORT, 'STALE_VERSION: expected predecessor version does not match current effective prediction')
    WHEN NEW.created_by_role = 'participant' AND (
      SELECT lifecycle_state FROM competitions WHERE id = NEW.competition_id
    ) != 'open' THEN RAISE(ABORT, 'COMPETITION_NOT_OPEN: participant mutations require open competition state')
    WHEN NEW.created_by_role = 'participant' AND NEW.created_at < (
      SELECT opens_at FROM competitions WHERE id = NEW.competition_id
    ) THEN RAISE(ABORT, 'BEFORE_OPENING_TIME: competition is not yet open for submissions')
    WHEN NEW.created_by_role = 'participant' AND NEW.created_at >= (
      SELECT exclusive_cutoff_at FROM competitions WHERE id = NEW.competition_id
    ) THEN RAISE(ABORT, 'DEADLINE_PASSED: competition exclusive cutoff has passed')
    WHEN NEW.created_by_role = 'participant'
      AND (
        SELECT question_cutoff_at FROM questions
        WHERE competition_id = NEW.competition_id AND question_id = NEW.question_id
      ) IS NOT NULL
      AND NEW.created_at >= (
        SELECT question_cutoff_at FROM questions
        WHERE competition_id = NEW.competition_id AND question_id = NEW.question_id
      )
    THEN RAISE(ABORT, 'QUESTION_DEADLINE_PASSED: question exclusive cutoff has passed')
    WHEN NEW.action_kind = 'admin_repair' AND (
      SELECT lifecycle_state FROM competitions WHERE id = NEW.competition_id
    ) IN ('draft', 'final')
    THEN RAISE(ABORT, 'COMPETITION_NOT_OPEN: administrator repair is prohibited in draft or final state')
    WHEN NEW.action_kind = 'admin_submit' AND (
      SELECT lifecycle_state FROM competitions WHERE id = NEW.competition_id
    ) NOT IN ('open', 'locked')
    THEN RAISE(ABORT, 'COMPETITION_NOT_OPEN: administrator manual entry is permitted only while competition is open or locked')
    WHEN NEW.created_by_role = 'admin' AND COALESCE(
      (
        SELECT roster_role FROM participants
        WHERE competition_id = NEW.competition_id
          AND participant_id = NEW.created_by_actor_id
      ),
      ''
    ) != 'admin'
    THEN RAISE(ABORT, 'UNAUTHORIZED_ACTOR: administrator mutation requires an enrolled admin actor')
  END;
END;

CREATE TRIGGER trg_prediction_versions_validate_phase3
BEFORE INSERT ON prediction_versions
BEGIN
  SELECT CASE
    WHEN NEW.identity_assurance = 'legacy_unclassified'
      THEN RAISE(ABORT, 'INVALID_IDENTITY_ASSURANCE: new prediction_versions require explicit identity_assurance')
    WHEN NEW.identity_assurance != (
      SELECT ae.identity_assurance FROM audit_events ae WHERE ae.id = NEW.audit_event_id
    ) THEN RAISE(ABORT, 'MISMATCHED_IDENTITY_ASSURANCE: prediction_versions.identity_assurance must match audit_events')
    WHEN (NEW.created_by_role = 'participant' OR NEW.action_kind = 'admin_submit') AND (
      SELECT is_historical FROM competitions WHERE id = NEW.competition_id
    ) != 0 THEN RAISE(ABORT, 'HISTORICAL_COMPETITION_READ_ONLY: mutations prohibited on historical competitions')
    WHEN (NEW.created_by_role = 'participant' OR NEW.action_kind = 'admin_submit') AND COALESCE(
      (
        SELECT u.is_active
        FROM participants p
        JOIN users u ON u.id = p.user_id
        WHERE p.competition_id = NEW.competition_id
          AND p.participant_id = NEW.participant_id
      ),
      0
    ) != 1 THEN RAISE(ABORT, 'INACTIVE_USER: participant user account is inactive')
    WHEN NEW.created_by_role = 'admin' AND COALESCE(
      (
        SELECT u.is_active
        FROM participants p
        JOIN users u ON u.id = p.user_id
        WHERE p.competition_id = NEW.competition_id
          AND p.participant_id = NEW.created_by_actor_id
      ),
      0
    ) != 1 THEN RAISE(ABORT, 'INACTIVE_USER: administrator user account is inactive')
  END;
END;

CREATE TRIGGER trg_audit_events_no_update
BEFORE UPDATE ON audit_events
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_RECORD: audit_events cannot be updated');
END;

CREATE TRIGGER trg_audit_events_no_delete
BEFORE DELETE ON audit_events
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_RECORD: audit_events cannot be deleted');
END;

CREATE TRIGGER trg_audit_events_validate_chain
BEFORE INSERT ON audit_events
BEGIN
  SELECT CASE
    WHEN NEW.sequence_number != (
      SELECT audit_head_seq + 1 FROM competitions WHERE id = NEW.competition_id
    ) THEN RAISE(ABORT, 'AUDIT_CHAIN_CONFLICT: sequence_number does not match competition head + 1')
    WHEN NEW.previous_event_hash != (
      SELECT audit_head_hash FROM competitions WHERE id = NEW.competition_id
    ) THEN RAISE(ABORT, 'AUDIT_CHAIN_CONFLICT: previous_event_hash does not match competition head hash')
    WHEN NOT (
      (
        (SELECT audit_head_event_id FROM competitions WHERE id = NEW.competition_id) IS NULL
        AND NEW.previous_event_id IS NULL
      )
      OR (
        (SELECT audit_head_event_id FROM competitions WHERE id = NEW.competition_id) = NEW.previous_event_id
      )
    ) THEN RAISE(ABORT, 'AUDIT_CHAIN_CONFLICT: previous_event_id does not match competition head event')
  END;
END;

CREATE TRIGGER trg_audit_events_validate_identity_assurance
BEFORE INSERT ON audit_events
BEGIN
  SELECT CASE
    WHEN NEW.identity_assurance = 'legacy_unclassified'
      THEN RAISE(ABORT, 'INVALID_IDENTITY_ASSURANCE: new audit_events require explicit identity_assurance')
    WHEN NEW.actor_role = 'participant'
      AND NEW.identity_assurance NOT IN ('self_selected', 'invitation_link', 'synthetic_local_test', 'historical_import')
      THEN RAISE(ABORT, 'INVALID_IDENTITY_ASSURANCE: participant actor cannot claim verified_operator assurance')
    WHEN NEW.actor_role = 'admin'
      AND NEW.identity_assurance NOT IN ('verified_operator', 'synthetic_local_test')
      THEN RAISE(ABORT, 'INVALID_IDENTITY_ASSURANCE: admin actor requires verified_operator or synthetic_local_test assurance')
    WHEN NEW.actor_role = 'system'
      AND NEW.identity_assurance NOT IN ('verified_operator', 'historical_import')
      THEN RAISE(ABORT, 'INVALID_IDENTITY_ASSURANCE: system actor requires verified_operator or historical_import assurance')
  END;
END;

CREATE TRIGGER trg_competitions_validate_audit_head
BEFORE UPDATE ON competitions
BEGIN
  SELECT CASE
    WHEN NEW.audit_head_seq < OLD.audit_head_seq
      THEN RAISE(ABORT, 'AUDIT_HEAD_REGRESSION: competition audit_head_seq cannot decrease')
    WHEN NEW.audit_head_seq != OLD.audit_head_seq AND NEW.audit_head_seq != OLD.audit_head_seq + 1
      THEN RAISE(ABORT, 'AUDIT_HEAD_SKIP: competition audit_head_seq must advance by 1')
    WHEN NEW.audit_head_seq = OLD.audit_head_seq + 1 AND NOT EXISTS (
      SELECT 1 FROM audit_events
      WHERE id = NEW.audit_head_event_id
        AND competition_id = NEW.id
        AND sequence_number = NEW.audit_head_seq
        AND event_hash = NEW.audit_head_hash
        AND previous_event_hash = OLD.audit_head_hash
    ) THEN RAISE(ABORT, 'AUDIT_HEAD_MISMATCH: updated competition head does not match inserted audit event')
    WHEN NEW.audit_head_seq = OLD.audit_head_seq AND (
      NEW.audit_head_hash != OLD.audit_head_hash
      OR COALESCE(NEW.audit_head_event_id, '') != COALESCE(OLD.audit_head_event_id, '')
    ) THEN RAISE(ABORT, 'AUDIT_HEAD_MUTATION: audit head hash/event cannot change without advancing sequence')
  END;
END;

CREATE TRIGGER trg_effective_predictions_validate_insert
BEFORE INSERT ON effective_predictions
BEGIN
  SELECT CASE
    WHEN NEW.current_version_number != 1 OR NEW.original_version_id != NEW.current_version_id
      THEN RAISE(ABORT, 'INVALID_EFFECTIVE_INSERT: initial effective prediction must point to version 1 as original')
    WHEN (SELECT audit_head_event_id FROM competitions WHERE id = NEW.competition_id) != NEW.last_audit_event_id
      THEN RAISE(ABORT, 'AUDIT_HEAD_NOT_ADVANCED: effective_predictions requires matching competition audit head')
    WHEN NOT EXISTS (
      SELECT 1 FROM audit_events
      WHERE id = NEW.last_audit_event_id
        AND competition_id = NEW.competition_id
        AND participant_id = NEW.participant_id
        AND question_id = NEW.question_id
        AND new_version_id = NEW.current_version_id
        AND new_version_number = 1
    ) THEN RAISE(ABORT, 'MISSING_MATCHING_AUDIT_EVENT: effective prediction insert lacks matching audit event')
  END;
END;

CREATE TRIGGER trg_effective_predictions_validate_update
BEFORE UPDATE ON effective_predictions
BEGIN
  SELECT CASE
    WHEN NEW.original_version_id != OLD.original_version_id
      THEN RAISE(ABORT, 'IMMUTABLE_ORIGINAL_REFERENCE: original_version_id cannot be modified')
    WHEN NEW.current_version_number != OLD.current_version_number + 1
      THEN RAISE(ABORT, 'STALE_VERSION: effective prediction version must advance by 1')
    WHEN (SELECT audit_head_event_id FROM competitions WHERE id = NEW.competition_id) != NEW.last_audit_event_id
      THEN RAISE(ABORT, 'AUDIT_HEAD_NOT_ADVANCED: effective_predictions requires matching competition audit head')
    WHEN NOT EXISTS (
      SELECT 1 FROM audit_events
      WHERE id = NEW.last_audit_event_id
        AND competition_id = NEW.competition_id
        AND participant_id = NEW.participant_id
        AND question_id = NEW.question_id
        AND previous_version_id = OLD.current_version_id
        AND new_version_id = NEW.current_version_id
        AND previous_version_number = OLD.current_version_number
        AND new_version_number = NEW.current_version_number
    ) THEN RAISE(ABORT, 'MISSING_MATCHING_AUDIT_EVENT: effective prediction update lacks matching audit event')
  END;
END;

CREATE TRIGGER trg_effective_predictions_no_delete
BEFORE DELETE ON effective_predictions
BEGIN
  SELECT RAISE(ABORT, 'FORBIDDEN_DELETE: effective_predictions cannot be deleted; record a withdrawal version');
END;

CREATE TRIGGER trg_idempotency_records_no_update
BEFORE UPDATE ON idempotency_records
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_RECORD: idempotency_records cannot be updated');
END;

CREATE TRIGGER trg_idempotency_records_no_delete
BEFORE DELETE ON idempotency_records
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_RECORD: idempotency_records cannot be deleted');
END;
