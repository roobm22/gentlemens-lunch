-- Persist one delivery per competition/contestant and the exact message
-- fingerprint. Provider idempotency complements this ledger for in-flight sends.
-- The ledger contains no raw links, contestant addresses, or email bodies.
CREATE TABLE invitation_deliveries (
  competition_id TEXT NOT NULL,
  participant_id TEXT NOT NULL,
  invitation_id TEXT NOT NULL UNIQUE REFERENCES participant_invitations(id),
  payload_digest TEXT NOT NULL CHECK (length(payload_digest) = 64),
  first_attempt_at TEXT NOT NULL,
  provider_id TEXT,
  PRIMARY KEY (competition_id, participant_id),
  FOREIGN KEY (competition_id, participant_id)
    REFERENCES participants(competition_id, participant_id) ON DELETE RESTRICT
) STRICT;
