-- Rollback for 008_silent_zones_and_replans.sql
SET search_path TO pilot, public;

DROP TABLE IF EXISTS rescue_plans;
DROP TABLE IF EXISTS drishti_events;
DROP TABLE IF EXISTS communities;
