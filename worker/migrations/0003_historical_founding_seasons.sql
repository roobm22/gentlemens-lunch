-- Migration 0003: Immutable storage for pre-2017 founding historical competitions (GL16 / 2016).
-- Purely additive: preserves 0001_audited_foundation.sql and 0002_simplified_competition_backend.sql
-- unmodified. Needed because 0001 enforces competitions.year >= 2017 with ON DELETE RESTRICT across
-- child tables and 0002 enforces historical_champions.winning_points NOT NULL, whereas GL16 (2016)
-- is a confirmed partial historical season whose exact final winning point total was not recovered.

CREATE TABLE historical_founding_seasons (
  competition_id TEXT PRIMARY KEY CHECK (length(trim(competition_id)) > 0 AND length(competition_id) <= 64),
  year INTEGER NOT NULL CHECK (year >= 2015 AND year < 2017),
  edition TEXT NOT NULL CHECK (length(trim(edition)) > 0),
  title TEXT NOT NULL CHECK (length(trim(title)) > 0),
  official_champion_user_id TEXT NOT NULL,
  official_champion_display_name TEXT NOT NULL CHECK (length(trim(official_champion_display_name)) > 0),
  winning_points REAL,
  participant_ids_json TEXT NOT NULL CHECK (
    json_valid(participant_ids_json) AND json_type(participant_ids_json) = 'array'
  ),
  intermediate_standings_json TEXT CHECK (
    intermediate_standings_json IS NULL
    OR (json_valid(intermediate_standings_json) AND json_type(intermediate_standings_json) = 'object')
  ),
  known_categories_json TEXT NOT NULL DEFAULT '[]' CHECK (
    json_valid(known_categories_json) AND json_type(known_categories_json) = 'array'
  ),
  metadata_json TEXT NOT NULL DEFAULT '{}' CHECK (
    json_valid(metadata_json) AND json_type(metadata_json) = 'object'
  ),
  provenance TEXT NOT NULL CHECK (
    provenance IN ('full_season_record', 'champion_summary_only', 'partial_archive')
  ),
  source_ref TEXT NOT NULL CHECK (length(trim(source_ref)) > 0),
  imported_at TEXT NOT NULL CHECK (
    length(imported_at) = 24 AND strftime('%Y-%m-%dT%H:%M:%fZ', imported_at) = imported_at
  ),
  FOREIGN KEY (official_champion_user_id) REFERENCES users(id) ON DELETE RESTRICT
) STRICT;

CREATE TRIGGER trg_historical_founding_seasons_no_update
BEFORE UPDATE ON historical_founding_seasons
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_HISTORICAL_RECORD: historical_founding_seasons cannot be updated');
END;

CREATE TRIGGER trg_historical_founding_seasons_no_delete
BEFORE DELETE ON historical_founding_seasons
BEGIN
  SELECT RAISE(ABORT, 'IMMUTABLE_HISTORICAL_RECORD: historical_founding_seasons cannot be deleted');
END;
