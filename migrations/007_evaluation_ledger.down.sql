-- Rollback for 007_evaluation_ledger.sql
SET search_path TO pilot, public;

DROP TABLE IF EXISTS evaluation_runs;

ALTER TABLE assignments DROP COLUMN IF EXISTS arrived_confirmed_by;
ALTER TABLE assignments DROP COLUMN IF EXISTS arrived_at;
