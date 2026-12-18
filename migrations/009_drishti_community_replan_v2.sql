-- DRISHTI Community Checks v2 & Plan Revision Tracking (PostgreSQL 17 + PostGIS)
-- Additive migration extending schema 'pilot'. Compatible with SQLite test harness.

SET search_path TO pilot, public;

ALTER TABLE communities ADD COLUMN IF NOT EXISTS external_community_id TEXT;
ALTER TABLE communities ADD COLUMN IF NOT EXISTS geometry_type TEXT NOT NULL DEFAULT 'Point';
ALTER TABLE communities ADD COLUMN IF NOT EXISTS representative_point BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE communities ADD COLUMN IF NOT EXISTS source_name TEXT;
ALTER TABLE communities ADD COLUMN IF NOT EXISTS observed_at TIMESTAMPTZ;
ALTER TABLE communities ADD COLUMN IF NOT EXISTS valid_until TIMESTAMPTZ;
ALTER TABLE communities ADD COLUMN IF NOT EXISTS last_report_observed_at TIMESTAMPTZ;
ALTER TABLE communities ADD COLUMN IF NOT EXISTS coverage_window_ok BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE communities ADD COLUMN IF NOT EXISTS original_flag TEXT;
ALTER TABLE communities ADD COLUMN IF NOT EXISTS state_label TEXT NOT NULL DEFAULT 'Monitoring';
ALTER TABLE communities ADD COLUMN IF NOT EXISTS external_sos_count INTEGER;
ALTER TABLE communities ADD COLUMN IF NOT EXISTS contact_source TEXT;

ALTER TABLE rescue_plans ADD COLUMN IF NOT EXISTS input_revision INTEGER NOT NULL DEFAULT 1;
ALTER TABLE rescue_plans ADD COLUMN IF NOT EXISTS supersedes_plan_id TEXT;

ALTER TABLE drishti_events ADD COLUMN IF NOT EXISTS sub_event_type TEXT;

CREATE TABLE IF NOT EXISTS incident_exercise_clocks (
    incident_id TEXT PRIMARY KEY REFERENCES incidents(id) ON DELETE CASCADE,
    controlled_now_utc TIMESTAMPTZ,
    exposure_started_utc TIMESTAMPTZ,
    input_revision INTEGER NOT NULL DEFAULT 1,
    silence_minutes INTEGER NOT NULL DEFAULT 30,
    heartbeat_freshness_minutes INTEGER NOT NULL DEFAULT 5,
    is_exercise BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMPTZ NOT NULL
);
