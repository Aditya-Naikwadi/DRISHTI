-- Reversible rollback for 001_pilot_schema.sql
-- Removes only the dedicated pilot schema; preserves any pre-existing tables in public.

SET search_path TO pilot, public;

DROP TABLE IF EXISTS delivery_events CASCADE;
DROP TABLE IF EXISTS outbox_events CASCADE;
DROP TABLE IF EXISTS audit_logs CASCADE;
DROP TABLE IF EXISTS model_runs CASCADE;
DROP TABLE IF EXISTS worker_jobs CASCADE;
DROP TABLE IF EXISTS source_observations CASCADE;
DROP TABLE IF EXISTS route_versions CASCADE;
DROP TABLE IF EXISTS road_observations CASCADE;
DROP TABLE IF EXISTS road_edges CASCADE;
DROP TABLE IF EXISTS road_nodes CASCADE;
DROP TABLE IF EXISTS stock_movements CASCADE;
DROP TABLE IF EXISTS reservations CASCADE;
DROP TABLE IF EXISTS resource_requests CASCADE;
DROP TABLE IF EXISTS inventories CASCADE;
DROP TABLE IF EXISTS depots CASCADE;
DROP TABLE IF EXISTS assignments CASCADE;
DROP TABLE IF EXISTS mission_requirements CASCADE;
DROP TABLE IF EXISTS report_links CASCADE;
DROP TABLE IF EXISTS missions CASCADE;
DROP TABLE IF EXISTS sites CASCADE;
DROP TABLE IF EXISTS teams CASCADE;
DROP TABLE IF EXISTS citizen_reports CASCADE;
DROP TABLE IF EXISTS incident_memberships CASCADE;
DROP TABLE IF EXISTS incidents CASCADE;
DROP TABLE IF EXISTS sessions CASCADE;
DROP TABLE IF EXISTS users CASCADE;
DROP TABLE IF EXISTS schema_migrations CASCADE;
DROP SCHEMA IF EXISTS pilot CASCADE;
