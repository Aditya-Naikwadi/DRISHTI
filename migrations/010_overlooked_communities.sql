-- DRISHTI Potentially Overlooked Communities (6-Input Evidence Engine)
-- PostgreSQL 17 + PostGIS (with GiST indexes) & SQLite test harness compatible.

SET search_path TO pilot, public;

CREATE TABLE IF NOT EXISTS flood_raster_layers (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    record_id TEXT NOT NULL,
    data_mode TEXT NOT NULL CHECK (data_mode IN ('exercise', 'replay', 'live')),
    observed_at TIMESTAMPTZ NOT NULL,
    imported_at TIMESTAMPTZ NOT NULL,
    valid_until TIMESTAMPTZ,
    provenance TEXT NOT NULL,
    crs TEXT NOT NULL,
    band INTEGER NOT NULL DEFAULT 1,
    class_map_json TEXT NOT NULL,
    nodata_value DOUBLE PRECISION,
    is_context_only BOOLEAN NOT NULL DEFAULT FALSE,
    review_status TEXT NOT NULL DEFAULT 'reviewed' CHECK (review_status IN ('reviewed', 'confirmed', 'unreviewed', 'withdrawn', 'expired')),
    file_path_private TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    bbox_geojson TEXT NOT NULL,
    geom geometry(Polygon, 4326) NOT NULL,
    UNIQUE (incident_id, source, record_id)
);
CREATE INDEX IF NOT EXISTS idx_flood_raster_inc ON flood_raster_layers(incident_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_flood_raster_geom ON flood_raster_layers USING GIST(geom);

CREATE TABLE IF NOT EXISTS settlement_features (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    community_id TEXT NOT NULL,
    name TEXT NOT NULL,
    population_total INTEGER CHECK (population_total IS NULL OR population_total >= 0),
    source TEXT NOT NULL,
    reference_year INTEGER,
    representative_point BOOLEAN NOT NULL DEFAULT FALSE,
    data_mode TEXT NOT NULL CHECK (data_mode IN ('exercise', 'replay', 'live')),
    observed_at TIMESTAMPTZ NOT NULL,
    imported_at TIMESTAMPTZ NOT NULL,
    valid_until TIMESTAMPTZ,
    provenance TEXT NOT NULL,
    geometry_geojson TEXT NOT NULL,
    geom geometry(Geometry, 4326) NOT NULL,
    UNIQUE (incident_id, community_id)
);
CREATE INDEX IF NOT EXISTS idx_settlement_inc ON settlement_features(incident_id, community_id);
CREATE INDEX IF NOT EXISTS idx_settlement_geom ON settlement_features USING GIST(geom);

CREATE TABLE IF NOT EXISTS overlooked_sos_reports (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    event_id TEXT NOT NULL,
    community_id TEXT,
    ambiguous_match BOOLEAN NOT NULL DEFAULT FALSE,
    conflict_quarantined BOOLEAN NOT NULL DEFAULT FALSE,
    conflict_reason TEXT,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'acknowledged', 'resolved', 'cancelled')),
    data_mode TEXT NOT NULL CHECK (data_mode IN ('exercise', 'replay', 'live')),
    observed_at TIMESTAMPTZ NOT NULL,
    imported_at TIMESTAMPTZ NOT NULL,
    provenance TEXT NOT NULL,
    latitude DOUBLE PRECISION,
    longitude DOUBLE PRECISION,
    geometry_geojson TEXT,
    geom geometry(Geometry, 4326),
    UNIQUE (incident_id, source, event_id)
);
CREATE INDEX IF NOT EXISTS idx_ov_sos_inc ON overlooked_sos_reports(incident_id, status, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_ov_sos_geom ON overlooked_sos_reports USING GIST(geom);

CREATE TABLE IF NOT EXISTS overlooked_team_observations (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    record_id TEXT NOT NULL,
    community_id TEXT NOT NULL,
    team_id TEXT NOT NULL,
    verified_status TEXT NOT NULL CHECK (verified_status IN ('verified', 'unverified', 'disputed')),
    scope TEXT NOT NULL CHECK (scope IN ('community_wide', 'single_household', 'passing_vehicle', 'road_check')),
    outcome TEXT NOT NULL CHECK (outcome IN ('contact_confirmed', 'needs_help', 'unable_to_reach', 'unverified')),
    notes TEXT,
    data_mode TEXT NOT NULL CHECK (data_mode IN ('exercise', 'replay', 'live')),
    observed_at TIMESTAMPTZ NOT NULL,
    imported_at TIMESTAMPTZ NOT NULL,
    valid_until TIMESTAMPTZ,
    provenance TEXT NOT NULL,
    latitude DOUBLE PRECISION,
    longitude DOUBLE PRECISION,
    geom geometry(Point, 4326),
    UNIQUE (incident_id, source, record_id)
);
CREATE INDEX IF NOT EXISTS idx_ov_team_inc ON overlooked_team_observations(incident_id, community_id, observed_at DESC);

CREATE TABLE IF NOT EXISTS overlooked_comms_status (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    record_id TEXT NOT NULL,
    community_id TEXT NOT NULL,
    local_connectivity TEXT NOT NULL CHECK (local_connectivity IN ('available', 'limited', 'outage', 'unknown')),
    feed_health TEXT NOT NULL CHECK (feed_health IN ('healthy', 'degraded', 'failed', 'incomplete', 'stale', 'unknown')),
    heartbeat_at TIMESTAMPTZ,
    coverage_window_ok BOOLEAN NOT NULL DEFAULT TRUE,
    data_mode TEXT NOT NULL CHECK (data_mode IN ('exercise', 'replay', 'live')),
    observed_at TIMESTAMPTZ NOT NULL,
    imported_at TIMESTAMPTZ NOT NULL,
    valid_until TIMESTAMPTZ,
    provenance TEXT NOT NULL,
    UNIQUE (incident_id, source, record_id)
);
CREATE INDEX IF NOT EXISTS idx_ov_comms_inc ON overlooked_comms_status(incident_id, community_id, observed_at DESC);

CREATE TABLE IF NOT EXISTS overlooked_evacuations (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    record_id TEXT NOT NULL,
    community_id TEXT NOT NULL,
    scope TEXT NOT NULL CHECK (scope IN ('community_wide', 'partial', 'unknown')),
    status TEXT NOT NULL CHECK (status IN ('complete', 'partial', 'none', 'conflicting')),
    recorded_count INTEGER CHECK (recorded_count IS NULL OR recorded_count >= 0),
    verified BOOLEAN NOT NULL DEFAULT FALSE,
    data_mode TEXT NOT NULL CHECK (data_mode IN ('exercise', 'replay', 'live')),
    observed_at TIMESTAMPTZ NOT NULL,
    imported_at TIMESTAMPTZ NOT NULL,
    valid_until TIMESTAMPTZ,
    provenance TEXT NOT NULL,
    UNIQUE (incident_id, source, record_id)
);
CREATE INDEX IF NOT EXISTS idx_ov_evac_inc ON overlooked_evacuations(incident_id, community_id, observed_at DESC);

CREATE TABLE IF NOT EXISTS overlooked_tasks (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    community_id TEXT NOT NULL,
    task_type TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'completed', 'cancelled')),
    reason TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ov_tasks_inc ON overlooked_tasks(incident_id, community_id, status);

CREATE TABLE IF NOT EXISTS overlooked_assessments (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    community_id TEXT NOT NULL,
    as_of_utc TIMESTAMPTZ NOT NULL,
    computed_at TIMESTAMPTZ NOT NULL,
    data_mode TEXT NOT NULL CHECK (data_mode IN ('exercise', 'replay', 'live')),
    state TEXT NOT NULL CHECK (state IN (
        'sos_received', 'exposure_unknown', 'below_demo_threshold',
        'evacuation_recorded', 'contact_verified', 'reporting_unavailable',
        'monitoring', 'check_contact', 'manual_review'
    )),
    exposure_state TEXT NOT NULL,
    reporting_state TEXT NOT NULL,
    comms_state TEXT NOT NULL,
    contact_state TEXT NOT NULL,
    evacuation_state TEXT NOT NULL,
    estimated_trapped INTEGER CHECK (estimated_trapped IS NULL),
    total_cells INTEGER,
    valid_cells INTEGER,
    flood_cells INTEGER,
    valid_coverage_pct DOUBLE PRECISION,
    flooded_fraction DOUBLE PRECISION,
    proximity_m DOUBLE PRECISION,
    raster_observation_age_min DOUBLE PRECISION,
    threshold_checks_json TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    card_text TEXT NOT NULL,
    next_action TEXT NOT NULL,
    task_id TEXT REFERENCES overlooked_tasks(id) ON DELETE SET NULL,
    UNIQUE (incident_id, community_id)
);
CREATE INDEX IF NOT EXISTS idx_ov_assess_inc ON overlooked_assessments(incident_id, state);
