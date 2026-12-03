-- Migration 0004: Private participant invitation links (Phase 5.6)
-- Each invitation is scoped to exactly one participant in one competition.
-- Only a SHA-256 digest of the random token is stored; the raw token never
-- reaches D1, audit payloads, or logs. Invitations can expire and be revoked.
-- Possession of a link establishes possession of the link only, not verified identity.

CREATE TABLE participant_invitations (
  id TEXT PRIMARY KEY CHECK (length(trim(id)) > 0 AND length(id) <= 96),
  competition_id TEXT NOT NULL,
  participant_id TEXT NOT NULL,
  token_digest TEXT NOT NULL UNIQUE CHECK (
    length(token_digest) = 64 AND trim(token_digest, '0123456789abcdef') = ''
  ),
  created_at TEXT NOT NULL CHECK (
    length(created_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', created_at) = created_at
  ),
  expires_at TEXT NOT NULL CHECK (
    length(expires_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', expires_at) = expires_at
  ),
  revoked_at TEXT CHECK (
    revoked_at IS NULL
    OR (length(revoked_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', revoked_at) = revoked_at)
  ),
  CHECK (expires_at > created_at),
  FOREIGN KEY (competition_id, participant_id)
    REFERENCES participants(competition_id, participant_id) ON DELETE RESTRICT
) STRICT;

CREATE INDEX idx_participant_invitations_participant
  ON participant_invitations(competition_id, participant_id);

-- Only revocation may change an invitation, and only once.
CREATE TRIGGER trg_participant_invitations_limited_update
BEFORE UPDATE ON participant_invitations
BEGIN
  SELECT CASE
    WHEN NEW.id != OLD.id
      OR NEW.competition_id != OLD.competition_id
      OR NEW.participant_id != OLD.participant_id
      OR NEW.token_digest != OLD.token_digest
      OR NEW.created_at != OLD.created_at
      OR NEW.expires_at != OLD.expires_at
      THEN RAISE(ABORT, 'IMMUTABLE_INVITATION: only revoked_at may be set')
    WHEN OLD.revoked_at IS NOT NULL
      THEN RAISE(ABORT, 'IMMUTABLE_INVITATION: invitation already revoked')
    WHEN NEW.revoked_at IS NULL
      THEN RAISE(ABORT, 'IMMUTABLE_INVITATION: revocation cannot be cleared')
  END;
END;
