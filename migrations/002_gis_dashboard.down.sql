-- Reversible rollback for 002_gis_dashboard.sql

SET search_path TO pilot, public;

DROP TABLE IF EXISTS historical_replays CASCADE;
DROP TABLE IF EXISTS weather_forecasts CASCADE;
DROP TABLE IF EXISTS tile_jobs CASCADE;
DROP TABLE IF EXISTS grid_cells CASCADE;
DROP TABLE IF EXISTS water_analyses CASCADE;
DROP TABLE IF EXISTS sentinel_scenes CASCADE;
