-- Migration 0002: Simplified Competition Backend (Phase 3)
-- Adds permanent user identities, links annual competition memberships to users,
-- records identity provenance (`identity_assurance`) on audited mutations,
-- adds competition reveal/historical metadata, and stores immutable historical archives.
-- Preserves all 0001_audited_foundation.sql tables, triggers, and existing staging rows.
-- Note: Avoids long GLOB/LIKE patterns (>50 bytes) for Cloudflare D1 compatibility.

CREATE TABLE users (
  id TEXT PRIMARY KEY CHECK (length(trim(id)) > 0 AND length(id) <= 64),
  display_name TEXT NOT NULL CHECK (length(trim(display_name)) > 0 AND length(display_name) <= 120),
  full_name TEXT CHECK (
    full_name IS NULL OR (length(trim(full_name)) > 0 AND length(full_name) <= 120)
  ),
  email TEXT CHECK (
    email IS NULL
    OR (
      length(email) >= 5
      AND length(email) <= 254
      AND email = lower(trim(email))
      AND instr(email, '@') > 1
      AND instr(email, ' ') = 0
      AND instr(email, char(9)) = 0
      AND instr(email, char(10)) = 0
      AND instr(email, char(13)) = 0
      AND instr(email, '..') = 0
      AND instr(substr(email, instr(email, '@') + 1), '.') > 1
      AND instr(substr(email, instr(email, '@') + 1), '@') = 0
      AND substr(email, length(email), 1) != '.'
    )
  ),
  email_opt_in INTEGER NOT NULL DEFAULT 1 CHECK (email_opt_in IN (0, 1)),
  is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
  created_at TEXT NOT NULL CHECK (
    length(created_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', created_at) = created_at
  ),
  updated_at TEXT NOT NULL CHECK (
    length(updated_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', updated_at) = updated_at
  )
) STRICT;

CREATE UNIQUE INDEX idx_users_email_unique
  ON users(email)
  WHERE email IS NOT NULL;

-- Link annual competition membership (`participants`) to permanent `users` records.
ALTER TABLE participants
  ADD COLUMN user_id TEXT REFERENCES users(id) ON DELETE RESTRICT;

CREATE UNIQUE INDEX idx_participants_competition_user
  ON participants(competition_id, user_id)
  WHERE user_id IS NOT NULL;

CREATE INDEX idx_participants_user_id
  ON participants(user_id);

-- Backfill permanent users for any rows inserted under Migration 0001 (e.g., staging smoke fixture).
INSERT OR IGNORE INTO users (
  id, display_name, full_name, email, email_opt_in, is_active, created_at, updated_at
)
SELECT
  participant_id,
  MIN(display_name),
  NULL,
  NULL,
  1,
  1,
  MIN(created_at),
  MIN(created_at)
FROM participants
GROUP BY participant_id;

UPDATE participants
SET user_id = participant_id
WHERE user_id IS NULL;

CREATE TRIGGER trg_participants_require_user
BEFORE INSERT ON participants
BEGIN
  SELECT CASE
    WHEN NEW.user_id IS NULL OR length(trim(NEW.user_id)) = 0
      THEN RAISE(ABORT, 'MISSING_USER_ID: participants row must reference an existing permanent users.id')
    WHEN NOT EXISTS (SELECT 1 FROM users u WHERE u.id = NEW.user_id)
      THEN RAISE(ABORT, 'UNKNOWN_USER_ID: participants.user_id does not exist in users')
  END;
END;

CREATE TRIGGER trg_participants_no_clear_user
BEFORE UPDATE ON participants
BEGIN
  SELECT CASE
    WHEN NEW.user_id IS NULL OR length(trim(NEW.user_id)) = 0
      THEN RAISE(ABORT, 'MISSING_USER_ID: participants.user_id cannot be cleared')
    WHEN NEW.user_id != OLD.user_id AND NOT EXISTS (SELECT 1 FROM users u WHERE u.id = NEW.user_id)
      THEN RAISE(ABORT, 'UNKNOWN_USER_ID: participants.user_id does not exist in users')
  END;
END;

-- Competition reveal instant and historical metadata.
ALTER TABLE competitions
  ADD COLUMN reveals_at TEXT CHECK (
    reveals_at IS NULL
    OR (length(reveals_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', reveals_at) = reveals_at)
  );

ALTER TABLE competitions
  ADD COLUMN settlement_date TEXT CHECK (
    settlement_date IS NULL
    OR (length(settlement_date) = 10 AND strftime('%Y-%m-%d', settlement_date) = settlement_date)
  );

ALTER TABLE competitions
  ADD COLUMN scoring_rules_json TEXT NOT NULL DEFAULT '{}' CHECK (
    json_valid(scoring_rules_json) AND json_type(scoring_rules_json) = 'object'
  );

ALTER TABLE competitions
  ADD COLUMN is_historical INTEGER NOT NULL DEFAULT 0 CHECK (is_historical IN (0, 1));

-- Identity assurance provenance on audit_events and prediction_versions.
-- Existing 0001 rows inherit 'legacy_unclassified'; all new writes must declare an explicit level.
ALTER TABLE audit_events
  ADD COLUMN identity_assurance TEXT NOT NULL DEFAULT 'legacy_unclassified' CHECK (
    identity_assurance IN (
      'self_selected',
      'verified_operator',
      'synthetic_local_test',
      'historical_import',
      'legacy_unclassified'
    )
  );

ALTER TABLE prediction_versions
  ADD COLUMN identity_assurance TEXT NOT NULL DEFAULT 'legacy_unclassified' CHECK (
    identity_assurance IN (
      'self_selected',
      'verified_operator',
      'synthetic_local_test',
      'historical_import',
      'legacy_unclassified'
    )
  );

CREATE TRIGGER trg_audit_events_validate_identity_assurance
BEFORE INSERT ON audit_events
BEGIN
  SELECT CASE
    WHEN NEW.identity_assurance = 'legacy_unclassified'
      THEN RAISE(ABORT, 'INVALID_IDENTITY_ASSURANCE: new audit_events require explicit identity_assurance')
    WHEN NEW.actor_role = 'participant'
      AND NEW.identity_assurance NOT IN ('self_selected', 'synthetic_local_test', 'historical_import')
      THEN RAISE(ABORT, 'INVALID_IDENTITY_ASSURANCE: participant actor cannot claim verified_operator assurance')
    WHEN NEW.actor_role = 'admin'
      AND NEW.identity_assurance NOT IN ('verified_operator', 'synthetic_local_test')
      THEN RAISE(ABORT, 'INVALID_IDENTITY_ASSURANCE: admin actor requires verified_operator or synthetic_local_test assurance')
    WHEN NEW.actor_role = 'system'
      AND NEW.identity_assurance NOT IN ('verified_operator', 'historical_import')
      THEN RAISE(ABORT, 'INVALID_IDENTITY_ASSURANCE: system actor requires verified_operator or historical_import assurance')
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
    WHEN NEW.created_by_role = 'participant' AND (
      SELECT is_historical FROM competitions WHERE id = NEW.competition_id
    ) != 0 THEN RAISE(ABORT, 'HISTORICAL_COMPETITION_READ_ONLY: participant mutations prohibited on historical competitions')
    WHEN NEW.created_by_role = 'participant' AND COALESCE(
      (
        SELECT u.is_active
        FROM participants p
        JOIN users u ON u.id = p.user_id
        WHERE p.competition_id = NEW.competition_id
          AND p.participant_id = NEW.participant_id
      ),
      0
    ) != 1 THEN RAISE(ABORT, 'INACTIVE_USER: participant user account is inactive')
  END;
END;

-- Immutable historical competition preservation tables.
CREATE TABLE historical_predictions (
  competition_id TEXT NOT NULL,
  participant_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  question_id TEXT NOT NULL,
  raw_pick_json TEXT NOT NULL CHECK (json_valid(raw_pick_json)),
  normalized_answer_json TEXT CHECK (
    normalized_answer_json IS NULL OR json_valid(normalized_answer_json)
  ),
  points_awarded REAL NOT NULL DEFAULT 0,
  scoring_detail_json TEXT NOT NULL DEFAULT '{}' CHECK (
    json_valid(scoring_detail_json) AND json_type(scoring_detail_json) = 'object'
  ),
  source_ref TEXT NOT NULL CHECK (length(trim(source_ref)) > 0),
  imported_at TEXT NOT NULL CHECK (
    length(imported_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', imported_at) = imported_at
  ),
  PRIMARY KEY (competition_id, participant_id, question_id),
  FOREIGN KEY (competition_id, participant_id) REFERENCES participants(competition_id, participant_id) ON DELETE RESTRICT,
  FOREIGN KEY (competition_id, question_id) REFERENCES questions(competition_id, question_id) ON DELETE RESTRICT,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT
) STRICT;

CREATE INDEX idx_historical_predictions_user
  ON historical_predictions(user_id, competition_id);

CREATE TABLE historical_results (
  competition_id TEXT NOT NULL,
  question_id TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('final', 'partial', 'unavailable')),
  result_json TEXT NOT NULL CHECK (
    json_valid(result_json) AND json_type(result_json) = 'object'
  ),
  source_ref TEXT NOT NULL CHECK (length(trim(source_ref)) > 0),
  imported_at TEXT NOT NULL CHECK (
    length(imported_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', imported_at) = imported_at
  ),
  PRIMARY KEY (competition_id, question_id),
  FOREIGN KEY (competition_id, question_id) REFERENCES questions(competition_id, question_id) ON DELETE RESTRICT
) STRICT;

CREATE TABLE historical_standings (
  competition_id TEXT NOT NULL,
  participant_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  display_name TEXT NOT NULL CHECK (length(trim(display_name)) > 0),
  final_rank INTEGER NOT NULL CHECK (final_rank >= 1),
  total_points REAL NOT NULL,
  is_champion INTEGER NOT NULL CHECK (is_champion IN (0, 1)),
  tiebreak_note TEXT,
  provenance TEXT NOT NULL CHECK (
    provenance IN ('full_season_record', 'champion_summary_only', 'partial_archive')
  ),
  source_ref TEXT NOT NULL CHECK (length(trim(source_ref)) > 0),
  imported_at TEXT NOT NULL CHECK (
    length(imported_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', imported_at) = imported_at
  ),
  PRIMARY KEY (competition_id, participant_id),
  FOREIGN KEY (competition_id, participant_id) REFERENCES participants(competition_id, participant_id) ON DELETE RESTRICT,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT
) STRICT;

CREATE INDEX idx_historical_standings_user
  ON historical_standings(user_id, competition_id);

CREATE TABLE historical_champions (
  competition_id TEXT NOT NULL,
  year INTEGER NOT NULL CHECK (year >= 2017 AND year <= 2100),
  user_id TEXT,
  participant_id TEXT NOT NULL CHECK (length(trim(participant_id)) > 0 AND length(participant_id) <= 64),
  display_name TEXT NOT NULL CHECK (length(trim(display_name)) > 0),
  winning_points REAL NOT NULL,
  note TEXT,
  provenance TEXT NOT NULL CHECK (
    provenance IN ('full_season_record', 'champion_summary_only', 'partial_archive')
  ),
  source_ref TEXT NOT NULL CHECK (length(trim(source_ref)) > 0),
  imported_at TEXT NOT NULL CHECK (
    length(imported_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', imported_at) = imported_at
  ),
  PRIMARY KEY (competition_id, participant_id),
  FOREIGN KEY (competition_id) REFERENCES competitions(id) ON DELETE RESTRICT,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT
) STRICT;

CREATE TABLE answer_aliases (
  normalized_alias TEXT PRIMARY KEY CHECK (
    length(trim(normalized_alias)) > 0 AND normalized_alias = lower(trim(normalized_alias))
  ),
  canonical_value TEXT NOT NULL CHECK (length(trim(canonical_value)) > 0),
  alias_value TEXT NOT NULL CHECK (length(trim(alias_value)) > 0),
  source_ref TEXT NOT NULL CHECK (length(trim(source_ref)) > 0),
  imported_at TEXT NOT NULL CHECK (
    length(imported_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', imported_at) = imported_at
  )
) STRICT;

-- Immutability triggers on historical records (prevent silent updates or deletions).
CREATE TRIGGER trg_historical_predictions_no_update
BEFORE UPDATE ON historical_predictions
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_HISTORICAL_RECORD: historical_predictions cannot be updated');
END;

CREATE TRIGGER trg_historical_predictions_no_delete
BEFORE DELETE ON historical_predictions
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_HISTORICAL_RECORD: historical_predictions cannot be deleted');
END;

CREATE TRIGGER trg_historical_results_no_update
BEFORE UPDATE ON historical_results
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_HISTORICAL_RECORD: historical_results cannot be updated');
END;

CREATE TRIGGER trg_historical_results_no_delete
BEFORE DELETE ON historical_results
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_HISTORICAL_RECORD: historical_results cannot be deleted');
END;

CREATE TRIGGER trg_historical_standings_no_update
BEFORE UPDATE ON historical_standings
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_HISTORICAL_RECORD: historical_standings cannot be updated');
END;

CREATE TRIGGER trg_historical_standings_no_delete
BEFORE DELETE ON historical_standings
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_HISTORICAL_RECORD: historical_standings cannot be deleted');
END;

CREATE TRIGGER trg_historical_champions_no_update
BEFORE UPDATE ON historical_champions
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_HISTORICAL_RECORD: historical_champions cannot be updated');
END;

CREATE TRIGGER trg_historical_champions_no_delete
BEFORE DELETE ON historical_champions
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_HISTORICAL_RECORD: historical_champions cannot be deleted');
END;
