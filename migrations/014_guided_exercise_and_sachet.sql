-- DRISHTI PS24: Guided Exercise (Kalyan-Titwala 10-beat), SACHET CAP/RSS alerts, Latency Marks, and Counterfactual Replacements
SET search_path TO pilot, public;

CREATE TABLE IF NOT EXISTS exercise_runs (
    id TEXT PRIMARY KEY,
    incident_id TEXT REFERENCES incidents(id) ON DELETE SET NULL,
    scenario_id TEXT NOT NULL,
    scenario_version TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('guided_exercise', 'manual_comparison')),
    branch TEXT NOT NULL DEFAULT 'detour' CHECK (branch IN ('detour', 'no_route')),
    play_state TEXT NOT NULL DEFAULT 'ready' CHECK (play_state IN ('ready', 'running', 'paused', 'waiting_human', 'completed')),
    current_beat INTEGER NOT NULL DEFAULT 0 CHECK (current_beat >= 0 AND current_beat <= 10),
    pending_gate_key TEXT,
    parent_run_id TEXT REFERENCES exercise_runs(id) ON DELETE SET NULL,
    graph_version INTEGER NOT NULL DEFAULT 1,
    inventory_version INTEGER NOT NULL DEFAULT 1,
    evidence_version INTEGER NOT NULL DEFAULT 1,
    proposal_version INTEGER NOT NULL DEFAULT 1,
    scenario_time_utc TIMESTAMPTZ NOT NULL,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    state_json TEXT NOT NULL DEFAULT '{}',
    is_exercise BOOLEAN NOT NULL DEFAULT TRUE,
    created_by TEXT REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_exercise_runs_created
    ON exercise_runs(created_at DESC);

CREATE TABLE IF NOT EXISTS exercise_events (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES exercise_runs(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    beat INTEGER NOT NULL DEFAULT 0,
    event_type TEXT NOT NULL,
    actor_user_id TEXT,
    actor_role TEXT,
    observed_at TIMESTAMPTZ,
    scenario_time TIMESTAMPTZ NOT NULL,
    received_at TIMESTAMPTZ NOT NULL,
    elapsed_ms DOUBLE PRECISION NOT NULL DEFAULT 0,
    summary TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    UNIQUE (run_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_exercise_events_run
    ON exercise_events(run_id, seq ASC);

CREATE TABLE IF NOT EXISTS exercise_decisions (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES exercise_runs(id) ON DELETE CASCADE,
    gate_key TEXT NOT NULL,
    proposal_version INTEGER NOT NULL,
    graph_version INTEGER NOT NULL,
    inventory_version INTEGER NOT NULL,
    evidence_version INTEGER NOT NULL,
    actor_user_id TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('approve', 'edit', 'reject', 'defer')),
    rationale TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    decided_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_exercise_decisions_run
    ON exercise_decisions(run_id, decided_at DESC);

CREATE TABLE IF NOT EXISTS exercise_latency_marks (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES exercise_runs(id) ON DELETE CASCADE,
    metric_name TEXT NOT NULL,
    correlation_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    client_role TEXT,
    t_utc TIMESTAMPTZ NOT NULL,
    duration_ms DOUBLE PRECISION,
    details_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_exercise_latency_run
    ON exercise_latency_marks(run_id, metric_name, correlation_id);

CREATE TABLE IF NOT EXISTS sachet_alerts (
    id TEXT PRIMARY KEY,
    identifier TEXT NOT NULL,
    sender TEXT,
    msg_type TEXT NOT NULL DEFAULT 'Alert',
    status TEXT NOT NULL DEFAULT 'Actual',
    scope TEXT,
    sent_at TIMESTAMPTZ,
    effective_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    references_text TEXT,
    area_desc TEXT,
    geometry_geojson TEXT,
    original_headline TEXT,
    original_description TEXT,
    instruction TEXT,
    language TEXT,
    severity TEXT,
    certainty TEXT,
    urgency TEXT,
    payload_hash TEXT NOT NULL,
    source_url TEXT,
    is_exercise BOOLEAN NOT NULL DEFAULT FALSE,
    received_at TIMESTAMPTZ NOT NULL,
    UNIQUE (identifier, payload_hash)
);

CREATE INDEX IF NOT EXISTS idx_sachet_alerts_received
    ON sachet_alerts(received_at DESC);

CREATE TABLE IF NOT EXISTS reservation_replacement_proposals (
    id TEXT PRIMARY KEY,
    run_id TEXT REFERENCES exercise_runs(id) ON DELETE CASCADE,
    incident_id TEXT REFERENCES incidents(id) ON DELETE CASCADE,
    proposal_version INTEGER NOT NULL,
    inventory_version INTEGER NOT NULL,
    graph_version INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'deferred', 'superseded')),
    total_stock INTEGER NOT NULL,
    old_allocation_json TEXT NOT NULL,
    proposed_allocation_json TEXT NOT NULL,
    credit_from_unissued INTEGER NOT NULL DEFAULT 0,
    unmet_demand_json TEXT NOT NULL DEFAULT '{}',
    solver_meta_json TEXT NOT NULL DEFAULT '{}',
    decided_by TEXT,
    decided_role TEXT,
    decision_rationale TEXT,
    decided_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL
);
