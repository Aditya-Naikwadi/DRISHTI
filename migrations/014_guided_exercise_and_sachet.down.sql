-- Rollback DRISHTI PS24 migration 014
SET search_path TO pilot, public;

DROP TABLE IF EXISTS reservation_replacement_proposals;
DROP TABLE IF EXISTS sachet_alerts;
DROP TABLE IF EXISTS exercise_latency_marks;
DROP TABLE IF EXISTS exercise_decisions;
DROP TABLE IF EXISTS exercise_events;
DROP TABLE IF EXISTS exercise_runs;
DELETE FROM schema_migrations WHERE version = '014_guided_exercise_and_sachet';
