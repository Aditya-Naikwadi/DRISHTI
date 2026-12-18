-- DRISHTI Silent Zone Detection and Dynamic Rescue Replanning (PostgreSQL 17 + PostGIS)
-- Additive migration extending the isolated 'pilot' schema.

SET search_path TO pilot, public;

CREATE TABLE IF NOT EXISTS communities (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    population_estimate INTEGER CHECK (population_estimate IS NULL OR population_estimate >= 0),
    latitude DOUBLE PRECISION NOT NULL,
    longitude DOUBLE PRECISION NOT NULL,
    geom geometry(Point, 4326),
    boundary_geojson TEXT,
    reporting_coverage_ok BOOLEAN NOT NULL DEFAULT TRUE,
    comms_status TEXT NOT NULL DEFAULT 'available' CHECK (comms_status IN ('available', 'degraded', 'unavailable', 'unknown')),
    last_reporting_at TIMESTAMPTZ,
    last_contact_verified_at TIMESTAMPTZ,
    contact_verified_by TEXT REFERENCES users(id),
    contact_notes TEXT,
    classification TEXT NOT NULL DEFAULT 'MONITORING' CHECK (classification IN (
        'SOS RECEIVED', 'CHECK CONTACT', 'REPORTING UNAVAILABLE', 'EXPOSURE UNKNOWN', 'MONITORING'
    )),
    exposed BOOLEAN NOT NULL DEFAULT FALSE,
    road_accessible BOOLEAN,
    sos_count INTEGER NOT NULL DEFAULT 0,
    why_flagged TEXT,
    verification_task_id TEXT,
    is_demo BOOLEAN NOT NULL DEFAULT FALSE,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_communities_incident ON communities(incident_id, classification);
CREATE INDEX IF NOT EXISTS idx_communities_geom ON communities USING GIST(geom);

CREATE TABLE IF NOT EXISTS drishti_events (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    event_key TEXT NOT NULL UNIQUE,
    event_type TEXT NOT NULL CHECK (event_type IN (
        'new_sos', 'silent_community', 'road_closure', 'bridge_closure',
        'flood_expansion', 'team_unavailable', 'resource_shortage',
        'warning_updated', 'field_condition', 'contact_verified', 'demo_reset'
    )),
    payload_json TEXT NOT NULL,
    triggered_replan_version INTEGER,
    is_demo BOOLEAN NOT NULL DEFAULT FALSE,
    actor_id TEXT REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_drishti_events_inc ON drishti_events(incident_id, created_at DESC);

CREATE TABLE IF NOT EXISTS rescue_plans (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    version_num INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('proposed', 'approved', 'rejected', 'superseded')),
    trigger_event_id TEXT REFERENCES drishti_events(id) ON DELETE SET NULL,
    replan_reason TEXT NOT NULL,
    previous_version_num INTEGER,
    plan_snapshot_json TEXT NOT NULL,
    diff_summary_json TEXT NOT NULL,
    approved_by TEXT REFERENCES users(id),
    approved_at TIMESTAMPTZ,
    decision_notes TEXT,
    is_demo BOOLEAN NOT NULL DEFAULT FALSE,
    created_by TEXT REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (incident_id, version_num)
);
CREATE INDEX IF NOT EXISTS idx_rescue_plans_inc ON rescue_plans(incident_id, version_num DESC);
