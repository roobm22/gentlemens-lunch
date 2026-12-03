-- Persist one delivery per competition/contestant and the exact message
-- fingerprint. Provider idempotency complements this ledger for in-flight sends.
-- The ledger contains no raw links, contestant addresses, or email bodies.
CREATE TABLE invitation_deliveries (
  competition_id TEXT NOT NULL,
  participant_id TEXT NOT NULL,
  invitation_id TEXT NOT NULL UNIQUE REFERENCES participant_invitations(id) ON DELETE RESTRICT,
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
  PRIMARY KEY (competition_id, participant_id),
  FOREIGN KEY (competition_id, participant_id)
    REFERENCES participants(competition_id, participant_id) ON DELETE RESTRICT
) STRICT;

CREATE TRIGGER trg_invitation_delivery_receipt_only
BEFORE UPDATE ON invitation_deliveries
WHEN NEW.competition_id IS NOT OLD.competition_id
  OR NEW.participant_id IS NOT OLD.participant_id
  OR NEW.invitation_id IS NOT OLD.invitation_id
  OR NEW.first_attempt_at IS NOT OLD.first_attempt_at
  OR NEW.payload_digest IS NOT OLD.payload_digest
  OR OLD.provider_id IS NOT NULL
  OR NEW.provider_id IS NULL
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_DELIVERY: only the first provider receipt may be recorded');
END;
