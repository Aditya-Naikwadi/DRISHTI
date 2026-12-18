-- DRISHTI GIS Dashboard Extension (PostgreSQL 17 + PostGIS)
-- Additive migration extending the isolated 'pilot' schema.

SET search_path TO pilot, public;

ALTER TABLE incidents ADD COLUMN IF NOT EXISTS hazard_type TEXT NOT NULL DEFAULT 'flood';
ALTER TABLE source_observations ADD COLUMN IF NOT EXISTS hazard_type TEXT NOT NULL DEFAULT 'flood';
ALTER TABLE model_runs ADD COLUMN IF NOT EXISTS hazard_type TEXT NOT NULL DEFAULT 'flood';
ALTER TABLE model_runs ADD COLUMN IF NOT EXISTS checksum_sha256 TEXT;
ALTER TABLE model_runs ADD COLUMN IF NOT EXISTS input_contract_json TEXT;

ALTER TABLE road_edges ADD COLUMN IF NOT EXISTS height_m DOUBLE PRECISION;
ALTER TABLE road_edges ADD COLUMN IF NOT EXISTS bridge_deck_elev_m DOUBLE PRECISION;
ALTER TABLE road_edges ADD COLUMN IF NOT EXISTS is_bridge BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE road_edges ADD COLUMN IF NOT EXISTS is_tunnel BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE road_edges ADD COLUMN IF NOT EXISTS is_embankment BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE road_edges ADD COLUMN IF NOT EXISTS risk_band INTEGER CHECK (risk_band IS NULL OR risk_band >= 0);

ALTER TABLE road_observations ADD COLUMN IF NOT EXISTS affected_direction TEXT;
ALTER TABLE road_observations ADD COLUMN IF NOT EXISTS vehicle_class TEXT;
ALTER TABLE road_observations ADD COLUMN IF NOT EXISTS location_accuracy_m DOUBLE PRECISION;

ALTER TABLE route_versions ADD COLUMN IF NOT EXISTS mode TEXT NOT NULL DEFAULT 'road';
ALTER TABLE route_versions ADD COLUMN IF NOT EXISTS graph_version TEXT;
ALTER TABLE route_versions ADD COLUMN IF NOT EXISTS dependency_ids_json TEXT;
ALTER TABLE route_versions ADD COLUMN IF NOT EXISTS risk_band_worst INTEGER;
ALTER TABLE route_versions ADD COLUMN IF NOT EXISTS exposure_m DOUBLE PRECISION DEFAULT 0;
ALTER TABLE route_versions ADD COLUMN IF NOT EXISTS rank_label TEXT;
ALTER TABLE route_versions ADD COLUMN IF NOT EXISTS exclusions_json TEXT;
ALTER TABLE route_versions ADD COLUMN IF NOT EXISTS alternatives_json TEXT;
ALTER TABLE route_versions ADD COLUMN IF NOT EXISTS approved_by TEXT REFERENCES users(id);
ALTER TABLE route_versions ADD COLUMN IF NOT EXISTS approved_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS sentinel_scenes (
    id TEXT PRIMARY KEY,
    product_id TEXT NOT NULL UNIQUE,
    mission TEXT NOT NULL DEFAULT 'Sentinel-1',
    acquisition_time TIMESTAMPTZ NOT NULL,
    relative_orbit INTEGER,
    orbit_direction TEXT,
    instrument_mode TEXT,
    polarizations_json TEXT NOT NULL,
    footprint_geojson TEXT,
    geom geometry(Geometry, 4326),
    bbox_json TEXT,
    coverage_pct DOUBLE PRECISION,
    metadata_json TEXT NOT NULL,
    local_vv_path TEXT,
    local_vh_path TEXT,
    status TEXT NOT NULL CHECK (status IN ('cataloged', 'staged', 'failed')),
    fetched_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_s1_scenes_time ON sentinel_scenes(acquisition_time DESC);
CREATE INDEX IF NOT EXISTS idx_s1_scenes_geom ON sentinel_scenes USING GIST(geom);

CREATE TABLE IF NOT EXISTS water_analyses (
    id TEXT PRIMARY KEY,
    area_key TEXT NOT NULL,
    ref_scene_id TEXT REFERENCES sentinel_scenes(id) ON DELETE SET NULL,
    cur_scene_id TEXT REFERENCES sentinel_scenes(id) ON DELETE SET NULL,
    model_version TEXT NOT NULL,
    preprocessing_version TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'completed', 'failed')),
    method TEXT NOT NULL CHECK (method IN ('unet_vv_vh', 'experimental_vv_threshold')),
    is_experimental BOOLEAN NOT NULL DEFAULT FALSE,
    threshold_used DOUBLE PRECISION,
    valid_footprint_geojson TEXT,
    candidate_polygons_geojson TEXT,
    new_water_km2 DOUBLE PRECISION DEFAULT 0,
    persistent_water_km2 DOUBLE PRECISION DEFAULT 0,
    excluded_km2 DOUBLE PRECISION DEFAULT 0,
    uncertainty_summary TEXT,
    metrics_json TEXT,
    timings_json TEXT,
    raster_tile_dir TEXT,
    captured_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    geom geometry(Geometry, 4326),
    UNIQUE (area_key, ref_scene_id, cur_scene_id, model_version, preprocessing_version, method)
);
CREATE INDEX IF NOT EXISTS idx_water_analyses_status ON water_analyses(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_water_analyses_geom ON water_analyses USING GIST(geom);

CREATE TABLE IF NOT EXISTS grid_cells (
    id TEXT PRIMARY KEY,
    analysis_id TEXT NOT NULL REFERENCES water_analyses(id) ON DELETE CASCADE,
    cell_size_m INTEGER NOT NULL,
    row_idx INTEGER NOT NULL,
    col_idx INTEGER NOT NULL,
    valid_area_m2 DOUBLE PRECISION NOT NULL,
    new_water_area_m2 DOUBLE PRECISION NOT NULL,
    coverage_ratio DOUBLE PRECISION NOT NULL,
    new_water_share DOUBLE PRECISION,
    bin_label TEXT NOT NULL,
    color_hex TEXT,
    has_persistent_water BOOLEAN NOT NULL DEFAULT FALSE,
    confidence_flag TEXT NOT NULL,
    geometry_geojson TEXT NOT NULL,
    geom geometry(Polygon, 4326) NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_grid_cells_analysis ON grid_cells(analysis_id);
CREATE INDEX IF NOT EXISTS idx_grid_cells_geom ON grid_cells USING GIST(geom);

CREATE TABLE IF NOT EXISTS tile_jobs (
    id TEXT PRIMARY KEY,
    analysis_id TEXT REFERENCES water_analyses(id) ON DELETE CASCADE,
    tile_key TEXT NOT NULL,
    tile_path_vv TEXT NOT NULL,
    tile_path_vh TEXT,
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed')),
    queued_at TIMESTAMPTZ NOT NULL,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    timings_json TEXT,
    error_message TEXT,
    UNIQUE (analysis_id, tile_key)
);
CREATE INDEX IF NOT EXISTS idx_tile_jobs_status ON tile_jobs(status, queued_at ASC);

CREATE TABLE IF NOT EXISTS weather_forecasts (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL CHECK (provider IN ('imd', 'open_meteo', 'manual_import')),
    source_record_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('observation', 'forecast', 'nowcast', 'warning')),
    issued_at TIMESTAMPTZ NOT NULL,
    valid_from TIMESTAMPTZ NOT NULL,
    valid_until TIMESTAMPTZ NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL,
    area_name TEXT,
    payload_json TEXT NOT NULL,
    geom geometry(Geometry, 4326),
    UNIQUE (provider, source_record_id)
);
CREATE INDEX IF NOT EXISTS idx_weather_forecasts_valid ON weather_forecasts(kind, valid_until DESC);
CREATE INDEX IF NOT EXISTS idx_weather_forecasts_geom ON weather_forecasts USING GIST(geom);

CREATE TABLE IF NOT EXISTS historical_replays (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    hazard_type TEXT NOT NULL DEFAULT 'flood',
    description TEXT NOT NULL,
    frames_json TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);
