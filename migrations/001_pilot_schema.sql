-- DRISHTI Pilot Schema (PostgreSQL 17 + PostGIS)
-- Isolated inside the dedicated 'pilot' schema so legacy exercise tables are never modified.

CREATE EXTENSION IF NOT EXISTS postgis;
CREATE SCHEMA IF NOT EXISTS pilot;
SET search_path TO pilot, public;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'command', 'rescue', 'resources')),
    password_hash TEXT NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    csrf_token TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL,
    last_seen_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);

CREATE TABLE IF NOT EXISTS incidents (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'monitoring', 'closed')),
    severity TEXT NOT NULL CHECK (severity IN ('critical', 'high', 'medium', 'low')),
    area_name TEXT NOT NULL,
    center_lat DOUBLE PRECISION,
    center_lon DOUBLE PRECISION,
    geom geometry(Point, 4326),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_incidents_status ON incidents(status);
CREATE INDEX IF NOT EXISTS idx_incidents_geom ON incidents USING GIST(geom);

CREATE TABLE IF NOT EXISTS incident_memberships (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('command', 'rescue', 'resources', 'observer')),
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (incident_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_memberships_user ON incident_memberships(user_id);

CREATE TABLE IF NOT EXISTS citizen_reports (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    tracking_hash TEXT NOT NULL UNIQUE,
    incident_id TEXT REFERENCES incidents(id) ON DELETE SET NULL,
    help_type TEXT NOT NULL CHECK (help_type IN ('evacuation', 'medical', 'supplies', 'road_hazard', 'other')),
    message TEXT NOT NULL,
    headcount INTEGER CHECK (headcount IS NULL OR headcount >= 0),
    danger_reported BOOLEAN NOT NULL DEFAULT FALSE,
    contact_pref TEXT,
    location_mode TEXT NOT NULL CHECK (location_mode IN ('gps', 'pin', 'landmark', 'unknown')),
    landmark TEXT,
    latitude DOUBLE PRECISION,
    longitude DOUBLE PRECISION,
    accuracy_m DOUBLE PRECISION CHECK (accuracy_m IS NULL OR accuracy_m >= 0),
    observed_at TIMESTAMPTZ,
    geom geometry(Point, 4326),
    status TEXT NOT NULL CHECK (status IN ('received', 'reviewed', 'linked', 'resolved', 'archived')),
    ai_label TEXT,
    ai_confidence DOUBLE PRECISION,
    ai_reason TEXT,
    ai_model_version TEXT,
    human_label TEXT,
    review_rationale TEXT,
    reviewed_by TEXT REFERENCES users(id),
    reviewed_at TIMESTAMPTZ,
    received_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ,
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_reports_status_time ON citizen_reports(status, received_at DESC);
CREATE INDEX IF NOT EXISTS idx_reports_incident ON citizen_reports(incident_id);
CREATE INDEX IF NOT EXISTS idx_reports_geom ON citizen_reports USING GIST(geom);

CREATE TABLE IF NOT EXISTS teams (
    id TEXT PRIMARY KEY,
    incident_id TEXT REFERENCES incidents(id) ON DELETE CASCADE,
    user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    role_type TEXT NOT NULL,
    vehicle_type TEXT NOT NULL,
    capacity INTEGER NOT NULL CHECK (capacity >= 1),
    status TEXT NOT NULL CHECK (status IN ('available', 'assigned', 'en_route', 'on_site', 'offline')),
    last_lat DOUBLE PRECISION,
    last_lon DOUBLE PRECISION,
    last_accuracy_m DOUBLE PRECISION,
    last_fix_at TIMESTAMPTZ,
    sharing_consent BOOLEAN NOT NULL DEFAULT FALSE,
    geom geometry(Point, 4326),
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_teams_incident ON teams(incident_id);
CREATE INDEX IF NOT EXISTS idx_teams_user ON teams(user_id);
CREATE INDEX IF NOT EXISTS idx_teams_geom ON teams USING GIST(geom);

CREATE TABLE IF NOT EXISTS sites (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    site_type TEXT NOT NULL CHECK (site_type IN ('pickup', 'shelter', 'depot', 'camp')),
    capacity INTEGER CHECK (capacity IS NULL OR capacity >= 0),
    latitude DOUBLE PRECISION,
    longitude DOUBLE PRECISION,
    geom geometry(Point, 4326),
    verified_at TIMESTAMPTZ,
    verified_by TEXT REFERENCES users(id),
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sites_incident ON sites(incident_id);
CREATE INDEX IF NOT EXISTS idx_sites_geom ON sites USING GIST(geom);

CREATE TABLE IF NOT EXISTS missions (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    site_id TEXT REFERENCES sites(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    location_name TEXT NOT NULL,
    urgency TEXT NOT NULL CHECK (urgency IN ('critical', 'high', 'medium', 'low')),
    verified_headcount INTEGER CHECK (verified_headcount IS NULL OR verified_headcount >= 0),
    reported_headcount INTEGER CHECK (reported_headcount IS NULL OR reported_headcount >= 0),
    required_vehicle TEXT NOT NULL DEFAULT 'any',
    latitude DOUBLE PRECISION,
    longitude DOUBLE PRECISION,
    geom geometry(Point, 4326),
    status TEXT NOT NULL CHECK (status IN ('pending_checks', 'ready', 'approved', 'assigned', 'in_progress', 'held', 'completed', 'cancelled')),
    active_route_id TEXT,
    rationale TEXT,
    approved_by TEXT REFERENCES users(id),
    approved_at TIMESTAMPTZ,
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_missions_incident_status ON missions(incident_id, status);
CREATE INDEX IF NOT EXISTS idx_missions_geom ON missions USING GIST(geom);

CREATE TABLE IF NOT EXISTS report_links (
    id TEXT PRIMARY KEY,
    report_id TEXT NOT NULL REFERENCES citizen_reports(id) ON DELETE CASCADE,
    mission_id TEXT REFERENCES missions(id) ON DELETE CASCADE,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    link_type TEXT NOT NULL CHECK (link_type IN ('primary', 'duplicate', 'related')),
    rationale TEXT NOT NULL,
    linked_by TEXT NOT NULL REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (report_id, mission_id)
);
CREATE INDEX IF NOT EXISTS idx_report_links_mission ON report_links(mission_id);
CREATE INDEX IF NOT EXISTS idx_report_links_report ON report_links(report_id);

CREATE TABLE IF NOT EXISTS mission_requirements (
    id TEXT PRIMARY KEY,
    mission_id TEXT NOT NULL REFERENCES missions(id) ON DELETE CASCADE,
    check_key TEXT NOT NULL,
    check_type TEXT NOT NULL CHECK (check_type IN ('road_segment', 'vehicle_access', 'shelter', 'team_capability', 'stock', 'field_check')),
    description TEXT NOT NULL,
    edge_id TEXT,
    site_id TEXT REFERENCES sites(id) ON DELETE SET NULL,
    status TEXT NOT NULL CHECK (status IN ('unknown', 'confirmed', 'denied', 'expired', 'unanswered')),
    requested_from_team_id TEXT REFERENCES teams(id) ON DELETE SET NULL,
    verified_by TEXT REFERENCES users(id),
    verified_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    notes TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    UNIQUE (mission_id, check_key)
);
CREATE INDEX IF NOT EXISTS idx_mission_req_status ON mission_requirements(mission_id, status);

CREATE TABLE IF NOT EXISTS assignments (
    id TEXT PRIMARY KEY,
    mission_id TEXT NOT NULL REFERENCES missions(id) ON DELETE CASCADE,
    team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('pending_ack', 'accepted', 'declined', 'held', 'reassess_requested', 'completed', 'cancelled')),
    route_version_id TEXT,
    assigned_by TEXT NOT NULL REFERENCES users(id),
    assigned_at TIMESTAMPTZ NOT NULL,
    acknowledged_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    notes TEXT,
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_assignments_team ON assignments(team_id, status);
CREATE INDEX IF NOT EXISTS idx_assignments_mission ON assignments(mission_id);

CREATE TABLE IF NOT EXISTS depots (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    latitude DOUBLE PRECISION,
    longitude DOUBLE PRECISION,
    geom geometry(Point, 4326),
    created_by TEXT REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL,
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_depots_incident ON depots(incident_id);
CREATE INDEX IF NOT EXISTS idx_depots_geom ON depots USING GIST(geom);

CREATE TABLE IF NOT EXISTS inventories (
    id TEXT PRIMARY KEY,
    depot_id TEXT NOT NULL REFERENCES depots(id) ON DELETE CASCADE,
    item_name TEXT NOT NULL,
    unit TEXT NOT NULL,
    quantity INTEGER CHECK (quantity IS NULL OR quantity >= 0),
    reserved_qty INTEGER NOT NULL DEFAULT 0 CHECK (reserved_qty >= 0),
    issued_qty INTEGER NOT NULL DEFAULT 0 CHECK (issued_qty >= 0),
    expiry_date DATE,
    handling_req TEXT,
    counted_at TIMESTAMPTZ,
    updated_by TEXT REFERENCES users(id),
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_inventories_depot ON inventories(depot_id);

CREATE TABLE IF NOT EXISTS resource_requests (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    site_id TEXT REFERENCES sites(id) ON DELETE SET NULL,
    site_name TEXT NOT NULL,
    item_name TEXT NOT NULL,
    unit TEXT NOT NULL,
    requested_qty INTEGER CHECK (requested_qty IS NULL OR requested_qty >= 0),
    urgency TEXT NOT NULL CHECK (urgency IN ('critical', 'high', 'medium', 'low')),
    status TEXT NOT NULL CHECK (status IN ('open', 'partially_allocated', 'fulfilled', 'blocked')),
    required_edge_id TEXT,
    destination_lat DOUBLE PRECISION,
    destination_lon DOUBLE PRECISION,
    created_by TEXT REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL,
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_resource_requests_incident ON resource_requests(incident_id, status);

CREATE TABLE IF NOT EXISTS reservations (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    request_id TEXT NOT NULL REFERENCES resource_requests(id) ON DELETE CASCADE,
    inventory_id TEXT NOT NULL REFERENCES inventories(id) ON DELETE CASCADE,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    status TEXT NOT NULL CHECK (status IN ('reserved', 'released', 'issued', 'delivered')),
    route_version_id TEXT,
    reserved_by TEXT NOT NULL REFERENCES users(id),
    reserved_at TIMESTAMPTZ NOT NULL,
    released_at TIMESTAMPTZ,
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_reservations_incident ON reservations(incident_id, status);
CREATE INDEX IF NOT EXISTS idx_reservations_inventory ON reservations(inventory_id);

CREATE TABLE IF NOT EXISTS stock_movements (
    id TEXT PRIMARY KEY,
    inventory_id TEXT NOT NULL REFERENCES inventories(id) ON DELETE CASCADE,
    reservation_id TEXT REFERENCES reservations(id) ON DELETE SET NULL,
    movement_type TEXT NOT NULL CHECK (movement_type IN ('receipt', 'reserve', 'release', 'issue', 'deliver', 'reconcile')),
    quantity_delta INTEGER NOT NULL,
    reason TEXT NOT NULL,
    actor_id TEXT REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_stock_movements_inv ON stock_movements(inventory_id, created_at DESC);

CREATE TABLE IF NOT EXISTS road_nodes (
    id TEXT PRIMARY KEY,
    external_node_id TEXT NOT NULL,
    latitude DOUBLE PRECISION NOT NULL,
    longitude DOUBLE PRECISION NOT NULL,
    geom geometry(Point, 4326) NOT NULL,
    source_obs_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_road_nodes_ext ON road_nodes(external_node_id);
CREATE INDEX IF NOT EXISTS idx_road_nodes_geom ON road_nodes USING GIST(geom);

CREATE TABLE IF NOT EXISTS road_edges (
    id TEXT PRIMARY KEY,
    external_way_id TEXT NOT NULL,
    from_node_id TEXT NOT NULL REFERENCES road_nodes(id) ON DELETE CASCADE,
    to_node_id TEXT NOT NULL REFERENCES road_nodes(id) ON DELETE CASCADE,
    name TEXT,
    highway_type TEXT NOT NULL,
    oneway BOOLEAN NOT NULL DEFAULT FALSE,
    max_weight_kg INTEGER,
    max_width_m DOUBLE PRECISION,
    length_m DOUBLE PRECISION NOT NULL,
    travel_minutes DOUBLE PRECISION,
    weight_source TEXT,
    turn_restrictions TEXT,
    geom geometry(LineString, 4326) NOT NULL,
    source_obs_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_road_edges_nodes ON road_edges(from_node_id, to_node_id);
CREATE INDEX IF NOT EXISTS idx_road_edges_geom ON road_edges USING GIST(geom);

CREATE TABLE IF NOT EXISTS road_observations (
    id TEXT PRIMARY KEY,
    edge_id TEXT REFERENCES road_edges(id) ON DELETE SET NULL,
    incident_id TEXT REFERENCES incidents(id) ON DELETE SET NULL,
    status TEXT NOT NULL CHECK (status IN ('passable', 'obstructed', 'closed', 'flooded', 'inspection_required')),
    confidence TEXT NOT NULL CHECK (confidence IN ('reported', 'confirmed', 'disputed', 'expired')),
    vehicle_limit TEXT,
    latitude DOUBLE PRECISION,
    longitude DOUBLE PRECISION,
    geom geometry(Point, 4326),
    observed_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ,
    notes TEXT,
    reported_by TEXT REFERENCES users(id),
    verified_by TEXT REFERENCES users(id),
    verified_at TIMESTAMPTZ,
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_road_obs_edge_time ON road_observations(edge_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_road_obs_geom ON road_observations USING GIST(geom);

CREATE TABLE IF NOT EXISTS route_versions (
    id TEXT PRIMARY KEY,
    mission_id TEXT NOT NULL REFERENCES missions(id) ON DELETE CASCADE,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    version_num INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('valid', 'invalidated', 'superseded')),
    edge_ids_json TEXT NOT NULL,
    node_path_json TEXT NOT NULL,
    geometry_geojson TEXT NOT NULL,
    distance_m DOUBLE PRECISION NOT NULL,
    estimated_minutes DOUBLE PRECISION,
    weight_source TEXT,
    safety_note TEXT NOT NULL,
    invalidated_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    geom geometry(LineString, 4326)
);
CREATE INDEX IF NOT EXISTS idx_route_versions_mission ON route_versions(mission_id, version_num DESC);
CREATE INDEX IF NOT EXISTS idx_route_versions_geom ON route_versions USING GIST(geom);

CREATE TABLE IF NOT EXISTS source_observations (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL CHECK (provider IN ('imd', 'sentinel1', 'osm', 'manual_import')),
    source_record_id TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    observation_type TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok', 'stale', 'unavailable', 'coverage_unknown')),
    observed_at TIMESTAMPTZ,
    valid_until TIMESTAMPTZ,
    fetched_at TIMESTAMPTZ NOT NULL,
    coverage_bbox TEXT,
    geom geometry(Geometry, 4326),
    unit TEXT,
    quality_flag TEXT,
    payload_json TEXT NOT NULL,
    error_message TEXT,
    UNIQUE (provider, source_record_id, record_hash)
);
CREATE INDEX IF NOT EXISTS idx_source_obs_provider_time ON source_observations(provider, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_source_obs_geom ON source_observations USING GIST(geom);

CREATE TABLE IF NOT EXISTS worker_jobs (
    id TEXT PRIMARY KEY,
    job_key TEXT NOT NULL UNIQUE,
    provider TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('idle', 'running', 'succeeded', 'failed', 'disabled')),
    locked_by TEXT,
    locked_until TIMESTAMPTZ,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_run_at TIMESTAMPTZ NOT NULL,
    last_error TEXT,
    cursor_json TEXT,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS model_runs (
    id TEXT PRIMARY KEY,
    version TEXT NOT NULL UNIQUE,
    model_path TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('candidate', 'active', 'archived', 'rejected')),
    trained_at TIMESTAMPTZ NOT NULL,
    sample_count INTEGER NOT NULL,
    metrics_json TEXT NOT NULL,
    approved_by TEXT REFERENCES users(id),
    approved_at TIMESTAMPTZ,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id TEXT PRIMARY KEY,
    actor_user_id TEXT REFERENCES users(id),
    actor_role TEXT NOT NULL,
    incident_id TEXT REFERENCES incidents(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    rationale TEXT,
    details_json TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_logs_time ON audit_logs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_logs_incident ON audit_logs(incident_id, created_at DESC);

CREATE TABLE IF NOT EXISTS outbox_events (
    id BIGSERIAL PRIMARY KEY,
    event_uid TEXT NOT NULL UNIQUE,
    event_type TEXT NOT NULL,
    scope_type TEXT NOT NULL CHECK (scope_type IN ('staff', 'incident', 'team', 'citizen')),
    scope_id TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    entity_version INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    delivered_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_outbox_scope ON outbox_events(scope_type, scope_id, id);

CREATE TABLE IF NOT EXISTS delivery_events (
    id TEXT PRIMARY KEY,
    outbox_event_id BIGINT NOT NULL REFERENCES outbox_events(id) ON DELETE CASCADE,
    recipient_type TEXT NOT NULL,
    recipient_id TEXT NOT NULL,
    delivered_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_delivery_outbox ON delivery_events(outbox_event_id);
