-- Migration 0006: Explicitly authorized invitation reissue (GL-12)
-- Additive only. invitation_deliveries keeps its single first delivery per
-- competition/contestant. Each authorized reissue appends one row here, keyed
-- by the new invitation and naming the invitation it replaces. Together they
-- form one linear chain per contestant: a replaced invitation must be the
-- current, provider-accepted head of that chain and can be replaced only once.
-- Rows hold no raw links, contestant addresses, or email bodies.
CREATE TABLE invitation_reissues (
  invitation_id TEXT PRIMARY KEY REFERENCES participant_invitations(id) ON DELETE RESTRICT,
  replaces_invitation_id TEXT NOT NULL UNIQUE
    REFERENCES participant_invitations(id) ON DELETE RESTRICT,
  competition_id TEXT NOT NULL,
  participant_id TEXT NOT NULL,
  reason TEXT NOT NULL CHECK (
    length(reason) BETWEEN 4 AND 280 AND trim(reason) = reason AND instr(reason, '@') = 0
  ),
  created_at TEXT NOT NULL CHECK (
    length(created_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', created_at) IS created_at
  ),
  payload_digest TEXT NOT NULL CHECK (
    length(payload_digest) = 64 AND trim(payload_digest, '0123456789abcdef') = ''
  ),
  first_attempt_at TEXT NOT NULL CHECK (
    length(first_attempt_at) = 24
    AND strftime('%Y-%m-%dT%H:%M:%fZ', first_attempt_at) IS first_attempt_at
  ),
  provider_id TEXT CHECK (
    provider_id IS NULL OR (length(provider_id) = 36 AND trim(lower(provider_id), '0123456789abcdef-') = '')
  ),
  CHECK (invitation_id != replaces_invitation_id),
  FOREIGN KEY (competition_id, participant_id)
    REFERENCES participants(competition_id, participant_id) ON DELETE RESTRICT
) STRICT;

CREATE INDEX idx_invitation_reissues_participant
  ON invitation_reissues(competition_id, participant_id);

-- Both invitations belong to this contestant; the replacement is new to the
-- chain; the replaced invitation is in the chain and has a provider receipt.
CREATE TRIGGER trg_invitation_reissue_chain
BEFORE INSERT ON invitation_reissues
WHEN NOT EXISTS (SELECT 1 FROM participant_invitations i WHERE i.id = NEW.invitation_id
    AND i.competition_id = NEW.competition_id AND i.participant_id = NEW.participant_id
    AND i.revoked_at IS NULL)
  OR NOT EXISTS (SELECT 1 FROM participant_invitations i WHERE i.id = NEW.replaces_invitation_id
    AND i.competition_id = NEW.competition_id AND i.participant_id = NEW.participant_id)
  OR EXISTS (SELECT 1 FROM invitation_deliveries d WHERE d.invitation_id = NEW.invitation_id)
  OR EXISTS (SELECT 1 FROM invitation_reissues r WHERE r.replaces_invitation_id = NEW.invitation_id)
  OR NOT (
    EXISTS (SELECT 1 FROM invitation_deliveries d
      WHERE d.invitation_id = NEW.replaces_invitation_id AND d.provider_id IS NOT NULL)
    OR EXISTS (SELECT 1 FROM invitation_reissues r
      WHERE r.invitation_id = NEW.replaces_invitation_id AND r.provider_id IS NOT NULL)
  )
BEGIN
  SELECT RAISE(ABORT, 'INVALID_REISSUE: replace only the accepted current invitation');
END;

CREATE TRIGGER trg_invitation_reissue_receipt_only
BEFORE UPDATE ON invitation_reissues
WHEN NEW.invitation_id IS NOT OLD.invitation_id
  OR NEW.replaces_invitation_id IS NOT OLD.replaces_invitation_id
  OR NEW.competition_id IS NOT OLD.competition_id
  OR NEW.participant_id IS NOT OLD.participant_id
  OR NEW.reason IS NOT OLD.reason
  OR NEW.created_at IS NOT OLD.created_at
  OR NEW.first_attempt_at IS NOT OLD.first_attempt_at
  OR NEW.payload_digest IS NOT OLD.payload_digest
  OR OLD.provider_id IS NOT NULL
  OR NEW.provider_id IS NULL
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_REISSUE: only the first provider receipt may be recorded');
END;

CREATE TRIGGER trg_invitation_reissue_append_only
BEFORE DELETE ON invitation_reissues
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_REISSUE: reissue history is append-only');
END;
