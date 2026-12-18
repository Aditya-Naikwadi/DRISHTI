-- DRISHTI Risk & Damage Assessment Extension (PostgreSQL 17 + PostGIS)
-- Additive migration extending the isolated 'pilot' schema.

SET search_path TO pilot, public;

CREATE TABLE IF NOT EXISTS hazard_features (
    id TEXT PRIMARY KEY,
    incident_id TEXT REFERENCES incidents(id) ON DELETE CASCADE,
    hazard_type TEXT NOT NULL DEFAULT 'flood',
    source_type TEXT NOT NULL CHECK (source_type IN (
        'citizen_report', 'water_analysis', 'imd_warning', 'imd_observation', 'manual_polygon', 'inspection_point'
    )),
    source_id TEXT NOT NULL,
    source_hash TEXT NOT NULL,
    classification TEXT NOT NULL CHECK (classification IN (
        'reported', 'measured', 'derived', 'model_estimate', 'proposed', 'human_confirmed'
    )),
    method TEXT NOT NULL,
    method_version TEXT NOT NULL,
    crs TEXT NOT NULL DEFAULT 'EPSG:4326',
    resolution_m DOUBLE PRECISION,
    unit TEXT NOT NULL,
    quality_summary_json TEXT,
    observed_at TIMESTAMPTZ NOT NULL,
    valid_until TIMESTAMPTZ,
    review_status TEXT NOT NULL CHECK (review_status IN (
        'proposed', 'reviewed', 'confirmed', 'rejected', 'disputed', 'superseded'
    )),
    reviewed_by TEXT REFERENCES users(id),
    reviewed_at TIMESTAMPTZ,
    review_rationale TEXT,
    supersedes_id TEXT REFERENCES hazard_features(id) ON DELETE SET NULL,
    geometry_geojson TEXT NOT NULL,
    geom geometry(Geometry, 4326) NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    created_by TEXT REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hazard_features_inc ON hazard_features(incident_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_hazard_features_status ON hazard_features(review_status, hazard_type);
CREATE INDEX IF NOT EXISTS idx_hazard_features_geom ON hazard_features USING GIST(geom);

CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    external_asset_id TEXT NOT NULL,
    asset_type TEXT NOT NULL CHECK (asset_type IN (
        'building', 'hospital', 'school', 'shelter', 'depot', 'bridge', 'road_segment', 'settlement'
    )),
    name TEXT NOT NULL,
    occupancy_status TEXT NOT NULL DEFAULT 'unknown' CHECK (occupancy_status IN ('occupied', 'evacuated', 'closed', 'unknown')),
    criticality TEXT NOT NULL DEFAULT 'standard' CHECK (criticality IN ('critical', 'high', 'standard')),
    population_estimate INTEGER CHECK (population_estimate IS NULL OR population_estimate >= 0),
    pop_method TEXT,
    pop_date TEXT,
    pop_uncertainty TEXT,
    source_id TEXT NOT NULL,
    geometry_geojson TEXT NOT NULL,
    geom geometry(Geometry, 4326) NOT NULL,
    verified_by TEXT REFERENCES users(id),
    verified_at TIMESTAMPTZ,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (incident_id, external_asset_id)
);
CREATE INDEX IF NOT EXISTS idx_assets_incident ON assets(incident_id, asset_type);
CREATE INDEX IF NOT EXISTS idx_assets_geom ON assets USING GIST(geom);

CREATE TABLE IF NOT EXISTS risk_policies (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    version_tag TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft', 'active', 'archived')),
    rules_json TEXT NOT NULL,
    approved_by TEXT REFERENCES users(id),
    approved_at TIMESTAMPTZ,
    created_by TEXT REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (name, version_tag)
);

CREATE TABLE IF NOT EXISTS assessments (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL DEFAULT 1,
    time_start TIMESTAMPTZ NOT NULL,
    time_end TIMESTAMPTZ NOT NULL,
    area_bbox_json TEXT NOT NULL,
    area_geom geometry(Geometry, 4326) NOT NULL,
    method TEXT NOT NULL,
    method_version TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed', 'superseded')),
    classification TEXT NOT NULL CHECK (classification IN (
        'reported', 'measured', 'derived', 'model_estimate', 'proposed', 'human_confirmed'
    )),
    covered_km2 DOUBLE PRECISION DEFAULT 0,
    unknown_km2 DOUBLE PRECISION DEFAULT 0,
    new_water_km2 DOUBLE PRECISION,
    persistent_water_km2 DOUBLE PRECISION DEFAULT 0,
    coverage_pct DOUBLE PRECISION,
    new_water_pct_of_valid DOUBLE PRECISION,
    input_ids_json TEXT NOT NULL,
    input_versions_json TEXT NOT NULL,
    missing_inputs_json TEXT NOT NULL,
    conflicts_json TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    policy_id TEXT REFERENCES risk_policies(id) ON DELETE SET NULL,
    policy_flags_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    reviewer_history_json TEXT NOT NULL,
    computed_at TIMESTAMPTZ,
    created_by TEXT REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL,
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_assessments_inc_rev ON assessments(incident_id, revision DESC);
CREATE INDEX IF NOT EXISTS idx_assessments_geom ON assessments USING GIST(area_geom);

CREATE TABLE IF NOT EXISTS asset_intersections (
    id TEXT PRIMARY KEY,
    assessment_id TEXT NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
    hazard_feature_id TEXT REFERENCES hazard_features(id) ON DELETE SET NULL,
    exposure_kind TEXT NOT NULL,
    road_length_km DOUBLE PRECISION,
    classification TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (assessment_id, asset_id, exposure_kind)
);
CREATE INDEX IF NOT EXISTS idx_asset_int_assessment ON asset_intersections(assessment_id);

CREATE TABLE IF NOT EXISTS field_inspections (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
    observed_condition TEXT NOT NULL CHECK (observed_condition IN (
        'reported_damage', 'inspected_no_damage', 'verified_partial_damage', 'verified_destruction', 'disputed', 'uninspected'
    )),
    damage_type TEXT NOT NULL,
    affected_qty DOUBLE PRECISION CHECK (affected_qty IS NULL OR affected_qty >= 0),
    unit TEXT NOT NULL,
    service_interruption TEXT NOT NULL DEFAULT 'unknown' CHECK (service_interruption IN (
        'none', 'partial', 'full_outage', 'unknown'
    )),
    assessor_id TEXT NOT NULL REFERENCES users(id),
    observed_at TIMESTAMPTZ NOT NULL,
    evidence_notes TEXT NOT NULL,
    evidence_ref TEXT,
    verification_status TEXT NOT NULL CHECK (verification_status IN (
        'pending', 'verified', 'disputed', 'superseded'
    )),
    reviewed_by TEXT REFERENCES users(id),
    reviewed_at TIMESTAMPTZ,
    review_rationale TEXT,
    supersedes_id TEXT REFERENCES field_inspections(id) ON DELETE SET NULL,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inspections_asset ON field_inspections(asset_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_inspections_inc ON field_inspections(incident_id, verification_status);

CREATE TABLE IF NOT EXISTS assessment_jobs (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    assessment_id TEXT REFERENCES assessments(id) ON DELETE CASCADE,
    job_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed', 'superseded')),
    created_by TEXT REFERENCES users(id),
    queued_at TIMESTAMPTZ NOT NULL,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    error_message TEXT,
    timings_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_assessment_jobs_status ON assessment_jobs(status, queued_at ASC);
