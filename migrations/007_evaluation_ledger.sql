-- DRISHTI Cross-Module Evaluation, On-Site Arrival Tracking, and Shadow Baseline Ledger
-- Additive migration extending the isolated 'pilot' schema.

SET search_path TO pilot, public;

ALTER TABLE assignments ADD COLUMN IF NOT EXISTS arrived_at TIMESTAMPTZ;
ALTER TABLE assignments ADD COLUMN IF NOT EXISTS arrived_confirmed_by TEXT;

CREATE TABLE IF NOT EXISTS evaluation_runs (
    id TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    tab_mode TEXT NOT NULL CHECK (tab_mode IN ('live_operational', 'shadow_baseline', 'historical_replay')),
    cutoff_at TIMESTAMPTZ NOT NULL,
    cohort_json TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    baseline_metrics_json TEXT,
    paired_diffs_json TEXT,
    gate_checks_json TEXT,
    created_by TEXT REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_evaluation_runs_inc ON evaluation_runs(incident_id, created_at DESC);
