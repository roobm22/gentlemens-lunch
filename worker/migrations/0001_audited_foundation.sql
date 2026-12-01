-- Migration 0001: Audited D1 foundation for synthetic Gentlemen's Lunch competition records.
-- Enforces immutable prediction versions, append-only hash-linked audit events,
-- monotonic effective prediction pointers, and idempotency records.
-- Note: Avoids long GLOB/LIKE patterns because Cloudflare D1 enforces SQLITE_LIMIT_LIKE_PATTERN_LENGTH (50 bytes).

CREATE TABLE competitions (
  id TEXT PRIMARY KEY CHECK (length(trim(id)) > 0 AND length(id) <= 64),
  year INTEGER NOT NULL CHECK (year >= 2017 AND year <= 2100),
  title TEXT NOT NULL CHECK (length(trim(title)) > 0),
  lifecycle_state TEXT NOT NULL CHECK (
    lifecycle_state IN ('draft', 'open', 'locked', 'revealed', 'settling', 'final')
  ),
  opens_at TEXT NOT NULL CHECK (
    length(opens_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', opens_at) = opens_at
  ),
  exclusive_cutoff_at TEXT NOT NULL CHECK (
    length(exclusive_cutoff_at) = 24
    AND strftime('%Y-%m-%dT%H:%M:%fZ', exclusive_cutoff_at) = exclusive_cutoff_at
    AND exclusive_cutoff_at > opens_at
  ),
  audit_head_seq INTEGER NOT NULL DEFAULT 0 CHECK (audit_head_seq >= 0),
  audit_head_event_id TEXT,
  audit_head_hash TEXT NOT NULL DEFAULT 'GENESIS' CHECK (length(trim(audit_head_hash)) > 0),
  created_at TEXT NOT NULL CHECK (
    length(created_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', created_at) = created_at
  ),
  updated_at TEXT NOT NULL CHECK (
    length(updated_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', updated_at) = updated_at
  ),
  CHECK (
    (audit_head_seq = 0 AND audit_head_event_id IS NULL AND audit_head_hash = 'GENESIS')
    OR (
      audit_head_seq > 0
      AND audit_head_event_id IS NOT NULL
      AND length(audit_head_hash) = 64
      AND trim(audit_head_hash, '0123456789abcdef') = ''
    )
  )
) STRICT;

CREATE TABLE participants (
  competition_id TEXT NOT NULL,
  participant_id TEXT NOT NULL CHECK (length(trim(participant_id)) > 0 AND length(participant_id) <= 64),
  display_name TEXT NOT NULL CHECK (length(trim(display_name)) > 0),
  roster_role TEXT NOT NULL DEFAULT 'participant' CHECK (roster_role IN ('participant', 'admin')),
  created_at TEXT NOT NULL CHECK (
    length(created_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', created_at) = created_at
  ),
  PRIMARY KEY (competition_id, participant_id),
  FOREIGN KEY (competition_id) REFERENCES competitions(id) ON DELETE RESTRICT
) STRICT;

CREATE TABLE questions (
  competition_id TEXT NOT NULL,
  question_id TEXT NOT NULL CHECK (length(trim(question_id)) > 0 AND length(question_id) <= 64),
  prompt TEXT NOT NULL CHECK (length(trim(prompt)) > 0),
  question_type TEXT NOT NULL CHECK (
    question_type IN ('winner_runnerup', 'exact', 'closest', 'ranking')
  ),
  config_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(config_json) AND json_type(config_json) = 'object'),
  question_cutoff_at TEXT CHECK (
    question_cutoff_at IS NULL
    OR (
      length(question_cutoff_at) = 24
      AND strftime('%Y-%m-%dT%H:%M:%fZ', question_cutoff_at) = question_cutoff_at
    )
  ),
  sort_order INTEGER NOT NULL CHECK (sort_order >= 0),
  created_at TEXT NOT NULL CHECK (
    length(created_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', created_at) = created_at
  ),
  PRIMARY KEY (competition_id, question_id),
  FOREIGN KEY (competition_id) REFERENCES competitions(id) ON DELETE RESTRICT
) STRICT;

CREATE TABLE prediction_versions (
  id TEXT PRIMARY KEY CHECK (length(trim(id)) > 0 AND length(id) <= 96),
  competition_id TEXT NOT NULL,
  participant_id TEXT NOT NULL,
  question_id TEXT NOT NULL,
  version_number INTEGER NOT NULL CHECK (version_number >= 1),
  action_kind TEXT NOT NULL CHECK (action_kind IN ('submit', 'revise', 'withdraw', 'admin_repair')),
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
  UNIQUE (competition_id, participant_id, question_id, version_number),
  UNIQUE (competition_id, participant_id, question_id, id),
  CHECK (
    (version_number = 1 AND previous_version_id IS NULL AND action_kind = 'submit')
    OR (version_number > 1 AND previous_version_id IS NOT NULL AND action_kind IN ('revise', 'withdraw', 'admin_repair'))
  ),
  CHECK (
    (action_kind = 'withdraw' AND value_json = 'null')
    OR (action_kind IN ('submit', 'revise') AND value_json != 'null')
    OR (action_kind = 'admin_repair')
  ),
  CHECK (
    (action_kind = 'admin_repair' AND created_by_role = 'admin' AND created_by_actor_id != participant_id)
    OR (action_kind != 'admin_repair' AND created_by_role = 'participant' AND created_by_actor_id = participant_id)
  ),
  FOREIGN KEY (competition_id, participant_id) REFERENCES participants(competition_id, participant_id) ON DELETE RESTRICT,
  FOREIGN KEY (competition_id, question_id) REFERENCES questions(competition_id, question_id) ON DELETE RESTRICT,
  FOREIGN KEY (previous_version_id) REFERENCES prediction_versions(id) ON DELETE RESTRICT,
  FOREIGN KEY (audit_event_id) REFERENCES audit_events(id) ON DELETE RESTRICT
) STRICT;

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
  action_kind TEXT NOT NULL CHECK (action_kind IN ('submit', 'revise', 'withdraw', 'admin_repair')),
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

-- Indexes for participant ownership reads, effective lookups, deadline checks, and audit chain verification
CREATE INDEX idx_prediction_versions_lookup
  ON prediction_versions(competition_id, participant_id, question_id, version_number);

CREATE INDEX idx_effective_predictions_competition_question
  ON effective_predictions(competition_id, question_id);

CREATE INDEX idx_audit_events_competition_seq
  ON audit_events(competition_id, sequence_number);

CREATE INDEX idx_audit_events_target
  ON audit_events(competition_id, participant_id, question_id, sequence_number);

-- Trigger guards: immutability of prediction_versions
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

-- Trigger guards: atomic optimistic concurrency, lifecycle, and deadline checks on prediction_versions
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
    WHEN NEW.created_by_role = 'admin' AND (
      SELECT lifecycle_state FROM competitions WHERE id = NEW.competition_id
    ) IN ('draft', 'final')
    THEN RAISE(ABORT, 'COMPETITION_NOT_OPEN: administrator repair is prohibited in draft or final state')
    WHEN NEW.created_by_role = 'admin' AND COALESCE(
      (
        SELECT roster_role FROM participants
        WHERE competition_id = NEW.competition_id
          AND participant_id = NEW.created_by_actor_id
      ),
      ''
    ) != 'admin'
    THEN RAISE(ABORT, 'UNAUTHORIZED_ACTOR: administrator repair requires an enrolled admin actor')
  END;
END;

-- Trigger guards: immutability and contiguous predecessor enforcement on audit_events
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

-- Trigger guards: monotonic competition audit head advancement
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

-- Trigger guards: monotonic effective_predictions pointer and immutable original_version_id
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

-- Trigger guards: immutability of committed idempotency receipts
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
