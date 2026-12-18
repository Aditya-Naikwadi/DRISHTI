-- DRISHTI Routing, Road Constraints, and Turn-Aware Evidence Extension (PostgreSQL 17 + PostGIS)
-- Additive migration extending the isolated 'pilot' schema.

SET search_path TO pilot, public;

ALTER TABLE road_edges ADD COLUMN IF NOT EXISTS level INTEGER NOT NULL DEFAULT 0;
ALTER TABLE road_edges ADD COLUMN IF NOT EXISTS access_rule TEXT;
ALTER TABLE road_edges ADD COLUMN IF NOT EXISTS mode_allowed TEXT NOT NULL DEFAULT 'road';

ALTER TABLE road_observations ADD COLUMN IF NOT EXISTS authority TEXT;
ALTER TABLE road_observations ADD COLUMN IF NOT EXISTS mode TEXT NOT NULL DEFAULT 'road';
ALTER TABLE road_observations ADD COLUMN IF NOT EXISTS supersedes_id TEXT REFERENCES road_observations(id) ON DELETE SET NULL;

ALTER TABLE route_versions ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;
ALTER TABLE route_versions ADD COLUMN IF NOT EXISTS source_ages_json TEXT;
ALTER TABLE route_versions ADD COLUMN IF NOT EXISTS compute_ms DOUBLE PRECISION;
ALTER TABLE route_versions ADD COLUMN IF NOT EXISTS dependency_revisions_json TEXT;
ALTER TABLE route_versions ADD COLUMN IF NOT EXISTS turn_list_json TEXT;
ALTER TABLE route_versions ADD COLUMN IF NOT EXISTS closure_to_hold_ms DOUBLE PRECISION;

CREATE TABLE IF NOT EXISTS route_jobs (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    mission_id TEXT REFERENCES missions(id) ON DELETE CASCADE,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed', 'superseded')),
    created_by TEXT REFERENCES users(id),
    queued_at TIMESTAMPTZ NOT NULL,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    result_route_id TEXT,
    error_message TEXT
);
CREATE INDEX IF NOT EXISTS idx_route_jobs_status ON route_jobs(status, queued_at ASC);
